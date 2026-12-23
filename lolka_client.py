import os
import select
import socket
import stat
import struct
import json
import time
import uuid
import shutil
import subprocess
import threading
import weakref
from typing import Callable, Dict, List, Any, Optional

from loguru import logger

try:
    from gi.repository import GLib as _GLib
except Exception:
    _GLib = None


# --- URL helpers (single place to adjust Lolka X deep links) ---

def build_channel_url(guild_id, channel_id) -> str:
    if guild_id:
        return f"lolka://servers/{guild_id}/channels/{channel_id}"
    return f"lolka://me/channels/{channel_id}"


def build_dm_url(channel_id) -> str:
    if not channel_id:
        return "lolka://"
    return f"lolka://me/channels/{channel_id}"


def build_server_url(guild_id) -> str:
    if not guild_id:
        return "lolka://"
    return f"lolka://servers/{guild_id}"


def avatar_url(user) -> str:
    if not isinstance(user, dict):
        return ""
    avatar = user.get("avatar")
    if not avatar:
        return ""
    avatar = str(avatar)
    if avatar.startswith("http://") or avatar.startswith("https://"):
        return avatar
    return f"https://cdn.lolka.app/system/avatars/{avatar}.jpg?2"


def guild_icon_url(guild) -> str:
    if not isinstance(guild, dict):
        return ""
    return guild.get("icon_url") or ""


class SubprocessSocketWrapper:
    """Socket-like wrapper around a flatpak-spawn host bridge process.

    Reads go straight to the raw pipe fd (no buffered read-ahead), so a
    select()-based caller never loses already-read bytes and closing the
    bridge process reliably unblocks the reader.
    """

    def __init__(self, process: subprocess.Popen):
        self.process = process
        self._closed = False
        self._fd_in = process.stdout.fileno() if process.stdout is not None else None
        self._fd_out = process.stdin.fileno() if process.stdin is not None else None

    def fileno(self) -> int:
        return self._fd_in

    def sendall(self, data: bytes):
        if self._closed or self._fd_out is None:
            raise OSError("Flatpak bridge is closed")
        view = memoryview(data)
        while view:
            written = os.write(self._fd_out, view)
            if written <= 0:
                raise OSError("Flatpak bridge write failed")
            view = view[written:]

    def _wait_readable(self, timeout: float) -> bool:
        if self._closed or self._fd_in is None:
            return False
        try:
            reads, _, _ = select.select([self._fd_in], [], [], timeout)
        except (OSError, ValueError):
            return False
        return bool(reads)

    def readline(self, timeout: Optional[float] = None) -> Optional[bytes]:
        """Read one line from the bridge. Returns None on timeout, b'' on EOF."""
        deadline = None if timeout is None else time.monotonic() + timeout
        chunks = bytearray()
        while True:
            if deadline is None:
                wait = 0.2
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                wait = min(0.2, remaining)
            if not self._wait_readable(wait):
                if self._closed:
                    return b""
                if deadline is not None and time.monotonic() >= deadline:
                    return None
                continue
            if self._closed or self._fd_in is None:
                return b""
            try:
                byte = os.read(self._fd_in, 1)
            except OSError:
                return b""
            if not byte:
                return b""
            chunks += byte
            if byte == b"\n":
                return bytes(chunks)

    def recv(self, size: int) -> bytes:
        if self._closed or self._fd_in is None:
            return b""
        try:
            return os.read(self._fd_in, size)
        except OSError:
            return b""

    def close(self):
        self._closed = True
        try:
            if self.process.stdin is not None:
                self.process.stdin.close()
        except Exception:
            pass
        try:
            if self.process.poll() is None:
                self.process.terminate()
        except Exception:
            pass
        try:
            self.process.wait(timeout=0.3)
        except Exception:
            pass
        try:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait(timeout=0.3)
        except Exception:
            pass
        try:
            if self.process.stdout is not None:
                self.process.stdout.close()
        except Exception:
            pass
        try:
            if self.process.stderr is not None:
                self.process.stderr.close()
        except Exception:
            pass


class _StopRequested(Exception):
    """Raised inside the receive path when the client is stopping."""


class SafeCallback:
    def __init__(self, cb):
        if hasattr(cb, "__self__") and cb.__self__ is not None:
            self.target_ref = weakref.ref(cb.__self__)
            self.func = cb.__func__
            self.is_method = True
        else:
            self.target_ref = weakref.ref(cb)
            self.func = None
            self.is_method = False

    def __call__(self, *args, **kwargs):
        target = self.target_ref()
        if target is not None:
            if self.is_method:
                return self.func(target, *args, **kwargs)
            return target(*args, **kwargs)
        return None

    def is_alive(self) -> bool:
        return self.target_ref() is not None

    def matches(self, cb) -> bool:
        if self.is_method:
            if hasattr(cb, "__self__") and hasattr(cb, "__func__"):
                return self.target_ref() is cb.__self__ and self.func is cb.__func__
            return False
        return self.target_ref() is cb


_HANDSHAKE_TIMEOUT = 2.0
_READY_TIMEOUT = 3.0
_LOLKA_APP_NAME = "Lolka X"

# Bridge executed on the host via flatpak-spawn. It tries every candidate socket,
# performs the Lolka handshake, prints OK:<path> + READY:<json>, then pipes stdin <-> socket.
_BRIDGE_CODE = r"""
import json, os, socket, struct, sys, threading, time

client_id = sys.argv[1] if len(sys.argv) > 1 else "1001"

paths = []
for p in sys.argv[2:]:
    if p and p not in paths:
        paths.append(p)

env_path = os.environ.get("LOLKA_RPC")
if env_path and env_path not in paths:
    paths.append(env_path)

uid = os.getuid()
runtime_dir = os.environ.get("XDG_RUNTIME_DIR", "/run/user/%d" % uid)
base_dirs = [runtime_dir, "/run/user/%d" % uid, "/tmp"]
for i in range(10):
    for bd in base_dirs:
        p = os.path.join(bd, "discord-ipc-%d" % i)
        if p not in paths:
            paths.append(p)

sock = None
selected_path = None
ready_data = {}

for p in paths:
    s = None
    try:
        if not os.path.exists(p):
            continue
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(2.0)
        s.connect(p)
        hs = json.dumps({"v": 1, "client_id": client_id}).encode("utf-8")
        s.sendall(struct.pack("<II", 0, len(hs)) + hs)
        deadline = time.monotonic() + 2.0
        ok = False
        while time.monotonic() < deadline:
            hdr = b""
            while len(hdr) < 8:
                chunk = s.recv(8 - len(hdr))
                if not chunk:
                    raise ConnectionError("closed")
                hdr += chunk
            op, length = struct.unpack("<II", hdr)
            body = b""
            while len(body) < length:
                chunk = s.recv(length - len(body))
                if not chunk:
                    raise ConnectionError("closed")
                body += chunk
            if op == 2:
                raise ConnectionError("close op")
            try:
                msg = json.loads(body.decode("utf-8"))
            except Exception:
                raise ConnectionError("bad json")
            if msg.get("cmd") == "ERROR" or msg.get("evt") == "ERROR":
                raise ConnectionError("error response")
            if msg.get("cmd") == "DISPATCH" and msg.get("evt") == "READY":
                data = msg.get("data") or {}
                lolka = data.get("lolka") or {}
                if lolka.get("app") == "Lolka X":
                    ready_data = data
                    ok = True
                    break
                raise ConnectionError("not lolka")
        if not ok:
            raise TimeoutError("no ready")
        s.settimeout(None)
        sock = s
        selected_path = p
        break
    except Exception:
        try:
            if s is not None:
                s.close()
        except Exception:
            pass
        continue

if sock is None:
    sys.stdout.write("FAIL\n")
    sys.stdout.flush()
    sys.exit(1)

sys.stdout.write("OK:" + selected_path + "\n")
sys.stdout.write("READY:" + json.dumps(ready_data) + "\n")
sys.stdout.flush()

def pipe_in():
    try:
        while True:
            d = os.read(0, 65536)
            if not d:
                break
            sock.sendall(d)
    except Exception:
        pass
    try:
        sock.shutdown(socket.SHUT_WR)
    except Exception:
        pass

t = threading.Thread(target=pipe_in, daemon=True)
t.start()

def write_all(data):
    view = memoryview(data)
    while view:
        n = os.write(1, view)
        if n <= 0:
            raise OSError("write failed")
        view = view[n:]

try:
    while True:
        d = sock.recv(65536)
        if not d:
            break
        write_all(d)
except Exception:
    pass

try:
    sock.close()
except Exception:
    pass
"""


class LolkaIPCClient:
    def __init__(self, client_id: str = "1001"):
        self.client_id = client_id

        self.sock: Optional[Any] = None
        self.socket_path: Optional[str] = None
        self.connected = False
        self.authenticated = False

        self.callbacks: Dict[str, Callable[[Dict[str, Any]], None]] = {}
        self.event_handlers: Dict[str, List[SafeCallback]] = {}
        self.user_data: Dict[str, Any] = {}

        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._send_lock = threading.Lock()
        self._callbacks_lock = threading.Lock()
        self._handlers_lock = threading.Lock()
        self._connection_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._ready_event = threading.Event()

        self.on_connection_change_callbacks: List[SafeCallback] = []
        self._consecutive_failures = 0
        self._session_authenticated = False
        self._last_notified_status: bool = False

    # --- callback dispatch ---

    def _schedule_on_main(self, func: Callable[[], Any], what: str = "callback"):
        """Run func on the GLib main loop (if available), otherwise directly.

        Never blocks the receive thread and never lets exceptions escape.
        """
        def run():
            try:
                func()
            except Exception as e:
                logger.error(f"Error in Lolka X {what}: {e}")
            return False

        if _GLib is not None:
            try:
                _GLib.idle_add(run)
                return
            except Exception as e:
                logger.error(f"Lolka X: failed to schedule {what} on GLib main loop: {e}")
        run()

    # --- connection status callbacks ---

    def _prune_dead(self, callbacks: List[SafeCallback], what: str) -> List[SafeCallback]:
        alive: List[SafeCallback] = []
        for c in callbacks:
            if c.is_alive():
                alive.append(c)
            else:
                logger.warning(
                    f"Lolka X: dropping dead {what} (weakly referenced callable was garbage-collected; "
                    "keep a strong reference to it)."
                )
        return alive

    def register_connection_callback(self, cb: Callable[[bool], None]):
        if cb is None:
            return
        try:
            wrapped = SafeCallback(cb)
        except TypeError:
            logger.warning(f"Lolka X: connection callback {cb!r} cannot be weakly referenced and is ignored.")
            return
        with self._connection_lock:
            self.on_connection_change_callbacks = self._prune_dead(
                self.on_connection_change_callbacks, "connection callback")
            if not any(c.matches(cb) for c in self.on_connection_change_callbacks):
                self.on_connection_change_callbacks.append(wrapped)

    def _notify_connection_change(self, force: bool = False):
        status = bool(self.connected and self.authenticated)
        with self._connection_lock:
            if not force and self._last_notified_status == status:
                return
            self._last_notified_status = status
            callbacks = self._prune_dead(self.on_connection_change_callbacks, "connection callback")
            self.on_connection_change_callbacks = callbacks
        for cb in callbacks:
            self._schedule_on_main(lambda c=cb, s=status: c(s), "connection callback")

    # --- socket discovery ---

    def _is_socket(self, path: str) -> bool:
        try:
            st = os.stat(path)
            return stat.S_ISSOCK(st.st_mode)
        except OSError:
            return False

    def _candidate_socket_paths(self) -> List[str]:
        candidates: List[str] = []

        env_path = os.environ.get("LOLKA_RPC")
        if env_path:
            if env_path not in candidates:
                candidates.append(env_path)

        uid = os.getuid()
        runtime_dir = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{uid}")
        base_dirs: List[str] = []
        for d in (runtime_dir, f"/run/user/{uid}", "/tmp"):
            if d and d not in base_dirs:
                base_dirs.append(d)

        for i in range(10):
            for base_dir in base_dirs:
                path = os.path.join(base_dir, f"discord-ipc-{i}")
                if path not in candidates:
                    candidates.append(path)

        return [p for p in candidates if self._is_socket(p)]

    # --- lifecycle ---

    def start(self):
        if self._running:
            return
        old_thread = self._thread
        if old_thread is not None and old_thread.is_alive():
            logger.warning("Lolka X: previous client thread is still alive, waiting for it before restart.")
            old_thread.join(timeout=1.0)
            if old_thread.is_alive():
                logger.error("Lolka X: previous client thread did not exit; refusing to leak another thread.")
                return
        self._running = True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        self._stop_event.set()
        self._disconnect()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
            if thread.is_alive():
                logger.warning("Lolka X: client thread is still alive after stop() timeout.")
            else:
                self._thread = None
        elif thread is None:
            self._thread = None

    def _close_socket(self, sock):
        if sock is None:
            return
        if isinstance(sock, SubprocessSocketWrapper):
            sock.close()
            return
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass

    def _disconnect(self, sock=None):
        if sock is not None and self.sock is not sock:
            # Stale socket from an older session: close it without touching the new connection state.
            self._close_socket(sock)
            return
        target = self.sock if sock is None else sock
        self.sock = None
        self._close_socket(target)
        self.connected = False
        self.authenticated = False
        self._ready_event.clear()
        with self._callbacks_lock:
            self.callbacks.clear()
        self._notify_connection_change()

    def _get_retry_delay(self) -> float:
        if self._consecutive_failures < 30:
            return 1.0
        return 5.0

    # --- run loop ---

    def _run_loop(self):
        while self._running and not self._stop_event.is_set():
            if not self.client_id:
                logger.error("Lolka X client_id is not configured. Retrying in 5 seconds...")
                self._stop_event.wait(5.0)
                continue

            session_authenticated = False
            try:
                if not self.connected:
                    self._session_authenticated = False
                    connected = False
                    try:
                        connected = self._connect_direct()
                    except Exception as e:
                        logger.debug(f"Lolka X direct connection failed: {e}")
                    if not connected and self._is_flatpak():
                        connected = self._connect_flatpak_bridge()

                    if not connected:
                        self._disconnect()
                        self._consecutive_failures += 1
                        delay = self._get_retry_delay()
                        logger.debug(f"Lolka X IPC not available. Retrying in {delay} seconds...")
                        self._stop_event.wait(delay)
                        continue

                if not self._wait_ready(_READY_TIMEOUT):
                    logger.error("Lolka X IPC: no READY received after handshake.")
                    self._disconnect()
                    self._consecutive_failures += 1
                    self._stop_event.wait(self._get_retry_delay())
                    continue

                if not self._authorize():
                    self._disconnect()
                    self._consecutive_failures += 1
                    self._stop_event.wait(self._get_retry_delay())
                    continue

                # Authorize/Authenticate responses are handled inside the receive loop.
                self._recv_loop()
                session_authenticated = self._session_authenticated
            except Exception as e:
                logger.error(f"Exception in Lolka X client runtime: {e}")
                self._disconnect()

            if not self._running or self._stop_event.is_set():
                break

            if not session_authenticated:
                self._consecutive_failures += 1
            delay = self._get_retry_delay()
            logger.debug(f"Lolka X IPC disconnected. Reconnecting in {delay} seconds...")
            self._stop_event.wait(delay)

    # --- direct connection + handshake ---

    def _connect_direct(self) -> bool:
        for path in self._candidate_socket_paths():
            if not self._running or self._stop_event.is_set():
                return False
            sock = None
            try:
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(_HANDSHAKE_TIMEOUT)
                sock.connect(path)
                ready_data = self._handshake_socket(sock)
                if ready_data is None:
                    sock.close()
                    continue
                if self._stop_event.is_set():
                    sock.close()
                    return False
                sock.settimeout(None)
                self.sock = sock
                self.socket_path = path
                self._on_ready(ready_data)
                logger.info(f"Connected to Lolka X IPC socket: {path}")
                return True
            except Exception as e:
                logger.debug(f"Lolka X IPC candidate {path} failed: {e}")
                if sock is not None:
                    try:
                        sock.close()
                    except Exception:
                        pass
        return False

    def _handshake_socket(self, sock: socket.socket) -> Optional[Dict[str, Any]]:
        handshake = json.dumps({"v": 1, "client_id": self.client_id}).encode("utf-8")
        sock.sendall(struct.pack("<II", 0, len(handshake)) + handshake)
        deadline = time.monotonic() + _HANDSHAKE_TIMEOUT
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            sock.settimeout(remaining)
            header = self._recv_exact(sock, 8, deadline=deadline)
            if not header:
                return None
            op, length = struct.unpack("<II", header)
            if op == 2:
                return None
            body = self._recv_exact(sock, length, deadline=deadline) if length else b""
            if body is None:
                return None
            try:
                payload = json.loads(body.decode("utf-8"))
            except Exception:
                return None
            if payload.get("cmd") == "ERROR" or payload.get("evt") == "ERROR":
                logger.debug(f"Lolka X IPC: socket rejected, ERROR response: {payload.get('data')}")
                return None
            if payload.get("cmd") == "DISPATCH" and payload.get("evt") == "READY":
                data = payload.get("data") or {}
                lolka = data.get("lolka") or {}
                if isinstance(lolka, dict) and lolka.get("app") == _LOLKA_APP_NAME:
                    return data
                logger.debug(f"Lolka X IPC: socket rejected, READY from another app: {lolka.get('app')!r}")
                return None

    def _is_flatpak(self) -> bool:
        return os.path.exists("/.flatpak-info")

    def _connect_flatpak_bridge(self) -> bool:
        if shutil.which("flatpak-spawn") is None:
            logger.warning("Lolka X: flatpak-spawn not found, cannot use host bridge.")
            return False

        env_path = os.environ.get("LOLKA_RPC")
        candidates = self._candidate_socket_paths()
        if env_path and env_path not in candidates:
            candidates.insert(0, env_path)

        logger.debug("Lolka X: attempting connection via Flatpak host bridge...")
        try:
            cmd = (["flatpak-spawn", "--host", "--directory=/", "python3", "-c", _BRIDGE_CODE,
                    str(self.client_id)] + candidates)
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except Exception as e:
            logger.error(f"Lolka X: error starting Flatpak host bridge: {e}")
            return False

        wrapper = SubprocessSocketWrapper(proc)
        deadline = time.monotonic() + 8.0
        try:
            line = self._read_bridge_line(wrapper, deadline)
            if not line:
                err = b""
                try:
                    if proc.stderr is not None:
                        err = proc.stderr.read(4096)
                except Exception:
                    pass
                logger.debug(f"Lolka X: Flatpak bridge exited without result: {err.decode('utf-8', errors='replace').strip()}")
                wrapper.close()
                return False
            text = line.decode("utf-8", errors="replace").strip()
            if not text.startswith("OK:"):
                logger.debug(f"Lolka X: Flatpak bridge failed: {text!r}")
                wrapper.close()
                return False
            socket_path = text[3:]

            ready_data: Dict[str, Any] = {}
            ready_line = self._read_bridge_line(wrapper, deadline)
            if ready_line:
                ready_text = ready_line.decode("utf-8", errors="replace").strip()
                if ready_text.startswith("READY:"):
                    try:
                        ready_data = json.loads(ready_text[6:])
                    except Exception:
                        ready_data = {}

            if self._stop_event.is_set():
                wrapper.close()
                return False

            self.sock = wrapper
            self.socket_path = socket_path
            self._on_ready(ready_data)
            logger.info(f"Connected to Lolka X IPC via Flatpak host bridge: {socket_path}")
            return True
        except Exception as e:
            logger.error(f"Lolka X: error reading Flatpak bridge handshake: {e}")
            wrapper.close()
            return False

    def _read_bridge_line(self, wrapper: SubprocessSocketWrapper, deadline: float) -> Optional[bytes]:
        while not self._stop_event.is_set() and self._running:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            line = wrapper.readline(min(0.2, remaining))
            if line is not None:
                return line
        return None

    def _close_bridge_process(self, proc: subprocess.Popen):
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            proc.wait(timeout=0.3)
        except Exception:
            pass
        try:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=0.3)
        except Exception:
            pass
        for stream in (proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass

    def _on_ready(self, data: Dict[str, Any]):
        if not isinstance(data, dict):
            data = {}
        user = data.get("user")
        if isinstance(user, dict) and user:
            self.user_data = user
        self.connected = True
        self._ready_event.set()
        lolka = data.get("lolka") or {}
        version = lolka.get("version") if isinstance(lolka, dict) else None
        logger.info(f"Lolka X IPC READY received (app={lolka.get('app') if isinstance(lolka, dict) else None}, version={version}).")

    def _wait_ready(self, timeout: float) -> bool:
        if self._ready_event.wait(timeout):
            return True
        return False

    # --- authorization ---

    def _authorize(self) -> bool:
        if not self.client_id:
            logger.error("Lolka X client_id is not configured.")
            return False

        logger.info("Requesting Lolka X authorization code...")
        args = {
            "client_id": self.client_id,
            "scopes": ["rpc", "rpc.voice.read", "rpc.voice.write"],
            "response_type": "code",
        }

        def on_authorize_response(payload: Dict[str, Any]):
            if payload.get("evt") == "ERROR":
                data = payload.get("data") or {}
                message = data.get("message") if isinstance(data, dict) else data
                logger.error(f"Lolka X AUTHORIZE failed: {message}")
                self._disconnect()
                return
            data = payload.get("data") or {}
            code = data.get("code") if isinstance(data, dict) else None
            if not code:
                logger.error("Lolka X AUTHORIZE response has no code.")
                self._disconnect()
                return
            logger.debug("Lolka X authorization code received.")
            self._send_authenticate(code)

        nonce = self.send_command("AUTHORIZE", args=args, callback=on_authorize_response)
        return nonce is not None

    def _send_authenticate(self, code: str):
        logger.info("Authenticating with Lolka X...")

        def on_authenticate_response(payload: Dict[str, Any]):
            if payload.get("evt") == "ERROR":
                data = payload.get("data") or {}
                message = data.get("message") if isinstance(data, dict) else data
                logger.error(f"Lolka X AUTHENTICATE failed: {message}")
                self.authenticated = False
                self._disconnect()
                return
            data = payload.get("data") or {}
            user = data.get("user") if isinstance(data, dict) else None
            if isinstance(user, dict) and user:
                self.user_data = user
            self.authenticated = True
            self._session_authenticated = True
            self._consecutive_failures = 0
            logger.info("Authenticated with Lolka X.")
            self._notify_connection_change()

        self.send_command("AUTHENTICATE", args={"access_token": code}, callback=on_authenticate_response)

    # --- send / receive ---

    def _send_packet(self, op: int, payload: Dict[str, Any]) -> bool:
        sock = self.sock
        if sock is None:
            logger.debug("Lolka X: cannot send packet, socket not connected.")
            return False
        try:
            data = json.dumps(payload).encode("utf-8")
            packet = struct.pack("<II", op, len(data)) + data
        except Exception as e:
            logger.error(f"Lolka X: error encoding packet: {e}")
            return False
        try:
            with self._send_lock:
                sock.sendall(packet)
            return True
        except Exception as e:
            logger.error(f"Lolka X: error sending packet: {e}")
            self._disconnect(sock)
            return False

    def send_command(self, cmd: str, args: Optional[Dict[str, Any]] = None, evt: Optional[str] = None,
                     callback: Optional[Callable[[Dict[str, Any]], None]] = None) -> Optional[str]:
        if self.sock is None or not self.connected:
            logger.debug(f"Lolka X: not connected, dropping command {cmd}.")
            return None

        nonce = str(uuid.uuid4())
        payload: Dict[str, Any] = {"cmd": cmd, "nonce": nonce}
        if args is not None:
            payload["args"] = args
        if evt is not None:
            payload["evt"] = evt

        if callback is not None:
            with self._callbacks_lock:
                self.callbacks[nonce] = callback

        if not self._send_packet(1, payload):
            with self._callbacks_lock:
                self.callbacks.pop(nonce, None)
            return None
        return nonce

    def _recv_exact(self, sock, size: int, deadline: Optional[float] = None,
                    stop_check: Optional[Callable[[], bool]] = None) -> Optional[bytes]:
        data = b""
        while len(data) < size:
            if stop_check is not None and stop_check():
                raise _StopRequested()
            wait = 0.2
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                wait = min(wait, remaining)
            try:
                reads, _, _ = select.select([sock], [], [], wait)
            except (OSError, ValueError):
                return None
            if not reads:
                continue
            try:
                chunk = sock.recv(size - len(data))
            except (socket.timeout, BlockingIOError):
                continue
            except Exception:
                return None
            if not chunk:
                return None
            data += chunk
        return data

    def _recv_loop(self):
        sock = self.sock
        try:
            while self._running and self.connected and not self._stop_event.is_set() and self.sock is sock:
                if sock is None:
                    break
                header = self._recv_exact(
                    sock, 8,
                    stop_check=lambda: self._stop_event.is_set() or not self._running,
                )
                if not header:
                    logger.debug("Lolka X closed the IPC connection (empty header).")
                    break
                op, length = struct.unpack("<II", header)
                body = self._recv_exact(
                    sock, length,
                    stop_check=lambda: self._stop_event.is_set() or not self._running,
                ) if length else b""
                if body is None:
                    logger.debug("Lolka X closed the IPC connection (empty body).")
                    break
                try:
                    payload = json.loads(body.decode("utf-8"))
                except Exception as e:
                    logger.error(f"Lolka X: invalid JSON frame: {e}")
                    continue
                self._handle_payload(op, payload)
                if op == 2:
                    logger.warning("Lolka X: received close frame, dropping connection.")
                    break
        except _StopRequested:
            logger.debug("Lolka X receive loop stopped.")
        except Exception as e:
            logger.error(f"Lolka X receive loop error: {e}")
        finally:
            # Only disconnect our own socket, never a newer connection created by a reconnect.
            self._disconnect(sock)

    def _handle_payload(self, op: int, payload: Dict[str, Any]):
        if not isinstance(payload, dict):
            return
        logger.debug(f"Lolka X payload: op={op}, cmd={payload.get('cmd')}, evt={payload.get('evt')}")
        if op == 2:
            logger.error(f"Lolka X closed connection with payload: {payload}")

        cmd = payload.get("cmd")
        evt = payload.get("evt")
        nonce = payload.get("nonce")
        data = payload.get("data")

        if cmd == "DISPATCH" and evt == "READY":
            ready_data = data if isinstance(data, dict) else {}
            user = ready_data.get("user")
            if isinstance(user, dict) and user:
                self.user_data = user
            self.connected = True
            self._ready_event.set()

        if nonce:
            callback = None
            with self._callbacks_lock:
                callback = self.callbacks.pop(nonce, None)
            if callback is not None:
                self._schedule_on_main(lambda cb=callback, p=payload: cb(p), "nonce callback")

        if cmd == "DISPATCH" and evt:
            with self._handlers_lock:
                if evt in self.event_handlers:
                    handlers = self._prune_dead(self.event_handlers[evt], f"event handler for {evt}")
                    self.event_handlers[evt] = handlers
                else:
                    handlers = []
            payload_data = data if data is not None else {}
            for handler in handlers:
                self._schedule_on_main(lambda h=handler, d=payload_data: h(d), f"event handler for {evt}")

    # --- events / subscriptions ---

    def register_event_handler(self, event: str, handler: Callable[[Dict[str, Any]], None]):
        if handler is None:
            return
        try:
            wrapped = SafeCallback(handler)
        except TypeError:
            logger.warning(f"Lolka X: event handler {handler!r} for {event} cannot be weakly referenced and is ignored.")
            return
        with self._handlers_lock:
            if event not in self.event_handlers:
                self.event_handlers[event] = []
            self.event_handlers[event] = self._prune_dead(
                self.event_handlers[event], f"event handler for {event}")
            if not any(h.matches(handler) for h in self.event_handlers[event]):
                self.event_handlers[event].append(wrapped)

    def subscribe(self, event: str, args: Optional[Dict[str, Any]] = None,
                  callback: Optional[Callable[[Dict[str, Any]], None]] = None):
        if self.sock is None or not self.connected:
            logger.debug(f"Lolka X: not connected, cannot subscribe to {event}.")
            return None
        logger.debug(f"Subscribing to Lolka X event: {event} (args={args})")

        def on_sub_response(payload: Dict[str, Any]):
            if payload.get("evt") == "ERROR":
                logger.warning(f"Subscription to {event} failed: {payload.get('data')}")
            if callback is not None:
                callback(payload)

        return self.send_command("SUBSCRIBE", args=args, evt=event, callback=on_sub_response)

    def unsubscribe(self, event: str, args: Optional[Dict[str, Any]] = None,
                    callback: Optional[Callable[[Dict[str, Any]], None]] = None):
        if self.sock is None or not self.connected:
            logger.debug(f"Lolka X: not connected, cannot unsubscribe from {event}.")
            return None
        logger.debug(f"Unsubscribing from Lolka X event: {event} (args={args})")

        def on_unsub_response(payload: Dict[str, Any]):
            if payload.get("evt") == "ERROR":
                logger.warning(f"Unsubscription from {event} failed: {payload.get('data')}")
            if callback is not None:
                callback(payload)

        return self.send_command("UNSUBSCRIBE", args=args, evt=event, callback=on_unsub_response)

    # --- voice settings ---

    def get_voice_settings(self, callback: Callable[[Dict[str, Any]], None]):
        if self.sock is None or not self.connected:
            logger.debug("Lolka X: not connected, cannot get voice settings.")
            return None
        return self.send_command("GET_VOICE_SETTINGS", args={}, callback=callback)

    def set_voice_settings(self, mute: Optional[bool] = None, deaf: Optional[bool] = None,
                           mode_type: Optional[str] = None,
                           callback: Optional[Callable[[Dict[str, Any]], None]] = None):
        if self.sock is None or not self.connected:
            logger.debug("Lolka X: not connected, cannot set voice settings.")
            return None
        args: Dict[str, Any] = {}
        if mute is not None:
            args["mute"] = bool(mute)
        if deaf is not None:
            args["deaf"] = bool(deaf)
        if mode_type is not None:
            args["mode"] = {"type": mode_type}
        return self.send_command("SET_VOICE_SETTINGS", args=args, callback=callback)

    def set_voice_input_mode(self, mode_type: str, callback: Optional[Callable[[Dict[str, Any]], None]] = None):
        return self.set_voice_settings(mode_type=mode_type, callback=callback)

    def push_to_talk(self, active: bool, callback: Optional[Callable[[Dict[str, Any]], None]] = None):
        if self.sock is None or not self.connected:
            logger.debug("Lolka X: not connected, cannot push to talk.")
            return None
        return self.send_command("PUSH_TO_TALK", args={"active": bool(active)}, callback=callback)

    # --- channels ---

    def select_voice_channel(self, channel_id: Optional[str] = None, force: bool = True,
                             callback: Optional[Callable[[Dict[str, Any]], None]] = None):
        if self.sock is None or not self.connected:
            logger.debug("Lolka X: not connected, cannot select voice channel.")
            return None
        args: Dict[str, Any] = {
            "channel_id": str(channel_id) if channel_id is not None else None,
            "force": force,
        }
        return self.send_command("SELECT_VOICE_CHANNEL", args=args, callback=callback)

    def get_selected_voice_channel(self, callback: Callable[[Dict[str, Any]], None]):
        if self.sock is None or not self.connected:
            logger.debug("Lolka X: not connected, cannot get selected voice channel.")
            return None
        return self.send_command("GET_SELECTED_VOICE_CHANNEL", args={}, callback=callback)

    def select_text_channel(self, channel_id: str, callback: Optional[Callable[[Dict[str, Any]], None]] = None):
        if self.sock is None or not self.connected:
            logger.debug("Lolka X: not connected, cannot select text channel.")
            return None
        args = {"channel_id": str(channel_id) if channel_id is not None else None}
        return self.send_command("SELECT_TEXT_CHANNEL", args=args, callback=callback)

    def get_guilds(self, callback: Callable[[Dict[str, Any]], None]):
        if self.sock is None or not self.connected:
            logger.debug("Lolka X: not connected, cannot get guilds.")
            return None
        return self.send_command("GET_GUILDS", args={}, callback=callback)

    def get_channels(self, guild_id: str, callback: Callable[[Dict[str, Any]], None]):
        if self.sock is None or not self.connected:
            logger.debug("Lolka X: not connected, cannot get channels.")
            return None
        return self.send_command("GET_CHANNELS", args={"guild_id": str(guild_id)}, callback=callback)

    def get_channel(self, channel_id: str, callback: Callable[[Dict[str, Any]], None]):
        if self.sock is None or not self.connected:
            logger.debug("Lolka X: not connected, cannot get channel.")
            return None
        return self.send_command("GET_CHANNEL", args={"channel_id": str(channel_id)}, callback=callback)

    # --- soundboard ---

    def get_soundboard_sounds(self, callback: Optional[Callable[[Dict[str, Any]], None]] = None):
        if self.sock is None or not self.connected:
            logger.debug("Lolka X: not connected, cannot get soundboard sounds.")
            return None
        return self.send_command("GET_SOUNDBOARD_SOUNDS", args={}, callback=callback)

    def play_soundboard_sound(self, sound_id: str, guild_id: str = "0",
                              callback: Optional[Callable[[Dict[str, Any]], None]] = None):
        if self.sock is None or not self.connected:
            logger.debug("Lolka X: not connected, cannot play soundboard sound.")
            return None
        args = {
            "guild_id": str(guild_id),
            "sound_id": str(sound_id),
        }
        return self.send_command("PLAY_SOUNDBOARD_SOUND", args=args, callback=callback)

    # --- per-user voice settings (call mixer) ---

    def set_user_voice_settings(self, user_id: str, volume: Optional[int] = None,
                                mute: Optional[bool] = None, pan: Optional[Dict[str, float]] = None,
                                callback: Optional[Callable[[Dict[str, Any]], None]] = None):
        if self.sock is None or not self.connected:
            logger.debug("Lolka X: not connected, cannot set user voice settings.")
            return None
        args: Dict[str, Any] = {"user_id": str(user_id)}
        if volume is not None:
            args["volume"] = max(0, min(200, int(volume)))
        if mute is not None:
            args["mute"] = bool(mute)
        if pan is not None:
            args["pan"] = pan
        return self.send_command("SET_USER_VOICE_SETTINGS", args=args, callback=callback)
