# Import StreamController modules
from src.backend.PluginManager.ActionBase import ActionBase

# Import python & gtk modules
import os
import io
import json
import time
import subprocess
import urllib.request
import threading
from typing import Dict, List, Any, Optional
from PIL import Image, ImageDraw, ImageFont
from loguru import logger
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib

try:
    from ...lolka_client import build_server_url, guild_icon_url
except Exception:
    def build_server_url(guild_id) -> str:
        return f"lolka://servers/{guild_id}"

    def guild_icon_url(guild: dict) -> str:
        return guild.get("icon_url") or ""

class ServerStatusAction(ActionBase):
    MAX_VOICE_CHANNELS = 20
    STATS_DEBOUNCE_SECONDS = 2.0
    STATS_TIMEOUT_SECONDS = 15.0
    POLL_INTERVAL_SECONDS = 10
    GUILD_ICONS_RETRY_SECONDS = 60.0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.guilds_map = []
        self._loading_guilds = False
        self.online_users_count = 0
        self._fetching_icons = set()
        self._fetching_guild_icons_for_icon = False
        self._guild_icons_last_request = 0.0
        self._icons_lock = threading.Lock()
        self._stats_lock = threading.Lock()
        self.server_online_map: Dict[str, int] = {}

        self.poll_timer_id = None
        self._fetching_stats = False
        self._fetch_generation = 0
        self._fetch_started = 0.0
        self._last_fetch_time = 0.0
        self._last_fetch_guild = ""
        self._fetch_timeout_timer: Optional[threading.Timer] = None

        self.cache_dir = os.path.join(self.plugin_base.PATH, "assets", "cache", "guild_icons")
        os.makedirs(self.cache_dir, exist_ok=True)

        self.render_cache_dir = os.path.join(self.plugin_base.PATH, "assets", "cache", "renders")
        os.makedirs(self.render_cache_dir, exist_ok=True)

        self.user_badge_path = os.path.join(self.plugin_base.PATH, "assets", "user_count_badge.png")
        self.state_file = os.path.join(self.plugin_base.PATH, "assets", "cache", "server_stats.json")
        self.load_persisted_state()

    def _get_settings(self) -> dict:
        try:
            settings = self.get_settings()
        except Exception:
            settings = None
        return settings if isinstance(settings, dict) else {}

    def _get_guild_id(self) -> str:
        settings = self._get_settings()
        return str(settings.get("guild_id") or "").strip()

    def _read_online_from_disk(self) -> Dict[str, int]:
        result: Dict[str, int] = {}
        try:
            if os.path.exists(self.state_file):
                with open(self.state_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    online = data.get("online", {})
                    if isinstance(online, dict):
                        for k, v in online.items():
                            try:
                                result[str(k)] = int(v or 0)
                            except (TypeError, ValueError):
                                continue
        except Exception as e:
            logger.warning(f"ServerStatusAction: ignoring unreadable state file: {e}")
        return result

    def load_persisted_state(self):
        try:
            online = self._read_online_from_disk()
            with self._stats_lock:
                self.server_online_map.update(online)
        except Exception as e:
            logger.error(f"ServerStatusAction error loading state: {e}")

    def save_persisted_state(self):
        tmp_path = None
        try:
            with self._stats_lock:
                snapshot = dict(self.server_online_map)

            # Merge with what other instances may have written (keep their guild ids)
            merged = self._read_online_from_disk()
            merged.update(snapshot)

            state_dir = os.path.dirname(self.state_file)
            if state_dir:
                os.makedirs(state_dir, exist_ok=True)
            tmp_path = f"{self.state_file}.tmp.{os.getpid()}.{threading.get_ident()}"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump({"online": merged}, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.state_file)
            tmp_path = None
        except Exception as e:
            logger.error(f"ServerStatusAction error saving state: {e}")
        finally:
            if tmp_path:
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

    def _get_saved_online(self, guild_id: str) -> int:
        with self._stats_lock:
            return int(self.server_online_map.get(guild_id, 0) or 0)

    def _is_generation_current(self, generation: int) -> bool:
        with self._stats_lock:
            return generation == self._fetch_generation

    def _cancel_fetch_timeout(self):
        with self._stats_lock:
            timer = self._fetch_timeout_timer
            self._fetch_timeout_timer = None
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass

    def _invalidate_fetch(self):
        with self._stats_lock:
            self._fetch_generation += 1
            self._fetching_stats = False
            timer = self._fetch_timeout_timer
            self._fetch_timeout_timer = None
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass

    def _is_connected(self) -> bool:
        client = self.plugin_base.lolka_client
        return bool(getattr(client, "connected", False) and getattr(client, "authenticated", False))

    def on_ready(self) -> None:
        try:
            state = self.get_state()
            if state is not None:
                apm = state.action_permission_manager
                own_index = self.get_own_action_index()
                if own_index is not None and own_index != -1:
                    if apm.get_image_control_index() is None or not self.get_is_multi_action():
                        if apm.get_image_control_index() != own_index:
                            apm.set_image_control_index(own_index, reload_pages=False, reload_self=False)
        except Exception as e:
            logger.error(f"ServerStatusAction: Error setting image control: {e}")

        client = self.plugin_base.lolka_client
        client.register_connection_callback(self.on_connection_change)

        self.on_connection_change(self._is_connected())
        self.start_poll_timer()

    def start_poll_timer(self):
        self.stop_poll_timer()
        self.poll_timer_id = GLib.timeout_add_seconds(self.POLL_INTERVAL_SECONDS, self.on_poll_tick)

    def stop_poll_timer(self):
        if getattr(self, "poll_timer_id", None) is not None:
            try:
                GLib.source_remove(self.poll_timer_id)
            except Exception:
                pass
            self.poll_timer_id = None

    def on_poll_tick(self) -> bool:
        if hasattr(self, "get_is_present") and not self.get_is_present():
            return True
        self.update_server_status()
        return True

    def _reset_guild_icons_fetch(self):
        with self._icons_lock:
            self._fetching_guild_icons_for_icon = False
            self._guild_icons_last_request = 0.0

    def on_connection_change(self, is_connected: bool):
        if not is_connected:
            self._invalidate_fetch()
            self._reset_guild_icons_fetch()
            GLib.idle_add(self._show_disconnected)
        else:
            GLib.idle_add(self._show_connected)

        if getattr(self, "guild_selector", None) is not None:
            GLib.idle_add(self.load_guilds)

    def _show_disconnected(self):
        media_path = os.path.join(self.plugin_base.PATH, "assets", "server_status_disconnected.png")
        if not os.path.exists(media_path):
            media_path = os.path.join(self.plugin_base.PATH, "assets", "server_status.png")
        if os.path.exists(media_path):
            self.set_media(media_path=media_path, size=1.0)
        self.set_bottom_label("Disconnected", font_size=12)
        return False

    def _show_connected(self):
        if not self._is_connected():
            return self._show_disconnected()
        self.set_bottom_label("")
        self.update_server_status()
        return False

    def update_server_status(self):
        guild_id = self._get_guild_id()

        # Restore saved stats for this guild from disk state
        if guild_id:
            self.online_users_count = self._get_saved_online(guild_id)

        if not self._is_connected():
            GLib.idle_add(self._show_disconnected)
            return

        if not guild_id:
            with self._stats_lock:
                self.online_users_count = 0
            GLib.idle_add(self.update_display)
            return

        GLib.idle_add(self.update_display)
        self.fetch_guild_stats(guild_id)

    def fetch_guild_stats(self, guild_id: str, force: bool = False):
        if not guild_id or not self._is_connected():
            return

        client = self.plugin_base.lolka_client
        now = time.monotonic()

        with self._stats_lock:
            if not force and self._last_fetch_guild == guild_id and (now - self._last_fetch_time) < self.STATS_DEBOUNCE_SECONDS:
                return
            if self._fetching_stats and self._last_fetch_guild == guild_id and (now - self._fetch_started) < self.STATS_TIMEOUT_SECONDS:
                return

            self._last_fetch_time = now
            self._last_fetch_guild = guild_id
            self._fetch_started = now
            self._fetching_stats = True
            self._fetch_generation += 1
            generation = self._fetch_generation
            old_timer = self._fetch_timeout_timer

        if old_timer is not None:
            try:
                old_timer.cancel()
            except Exception:
                pass

        def on_timeout():
            with self._stats_lock:
                if generation != self._fetch_generation:
                    return
                self._fetch_generation += 1
                self._fetching_stats = False
                if self._fetch_timeout_timer is timer:
                    self._fetch_timeout_timer = None
            logger.warning(f"ServerStatusAction: stats fetch timed out for {guild_id}")

        timer = threading.Timer(self.STATS_TIMEOUT_SECONDS, on_timeout)
        timer.daemon = True
        with self._stats_lock:
            self._fetch_timeout_timer = timer
        timer.start()

        def finish(total: int):
            timer_to_cancel = None
            with self._stats_lock:
                if generation != self._fetch_generation:
                    return
                self._fetching_stats = False
                self.online_users_count = total
                self.server_online_map[guild_id] = total
                timer_to_cancel = self._fetch_timeout_timer
                self._fetch_timeout_timer = None
            if timer_to_cancel is not None:
                try:
                    timer_to_cancel.cancel()
                except Exception:
                    pass
            self.save_persisted_state()
            GLib.idle_add(self.update_display)

        def on_channels(payload: dict):
            if not self._is_generation_current(generation):
                return
            if not isinstance(payload, dict) or payload.get("evt") == "ERROR":
                finish(0)
                return

            data = payload.get("data") or {}
            channels = (data.get("channels") or []) if isinstance(data, dict) else []
            voice_channels = [
                ch for ch in channels
                if isinstance(ch, dict) and ch.get("type") == 2 and ch.get("id")
            ]
            voice_channels.sort(key=self._channel_position)
            voice_ids = [ch.get("id") for ch in voice_channels[:self.MAX_VOICE_CHANNELS]]

            if not voice_ids:
                finish(0)
                return

            total = 0

            def fetch_next(index: int):
                if not self._is_generation_current(generation):
                    return
                if index >= len(voice_ids):
                    finish(total)
                    return

                def on_channel(ch_payload: dict):
                    nonlocal total
                    if not self._is_generation_current(generation):
                        return
                    if isinstance(ch_payload, dict) and ch_payload.get("evt") != "ERROR":
                        ch_data = ch_payload.get("data") or {}
                        if isinstance(ch_data, dict):
                            try:
                                total += len(ch_data.get("voice_states") or [])
                            except Exception:
                                pass
                    fetch_next(index + 1)

                try:
                    client.get_channel(str(voice_ids[index]), on_channel)
                except Exception as e:
                    logger.error(f"ServerStatusAction: GET_CHANNEL failed for {voice_ids[index]}: {e}")
                    fetch_next(index + 1)

            fetch_next(0)

        try:
            client.get_channels(guild_id, on_channels)
        except Exception as e:
            logger.error(f"ServerStatusAction: GET_CHANNELS failed for {guild_id}: {e}")
            finish(0)

    @staticmethod
    def _channel_position(channel: dict):
        pos = channel.get("position", 0)
        if isinstance(pos, (int, float)):
            return pos
        try:
            return int(pos)
        except (TypeError, ValueError):
            return 0

    def _store_guild_icons(self, guilds: list) -> bool:
        if not hasattr(self.plugin_base, "guild_icons_map") or not isinstance(getattr(self.plugin_base, "guild_icons_map", None), dict):
            self.plugin_base.guild_icons_map = {}
        changed = False
        for g in guilds:
            if not isinstance(g, dict):
                continue
            g_id = g.get("id")
            if not g_id:
                continue
            icon_url = guild_icon_url(g)
            if icon_url and self.plugin_base.guild_icons_map.get(g_id) != icon_url:
                self.plugin_base.guild_icons_map[g_id] = icon_url
                changed = True
        if changed:
            GLib.idle_add(self.update_display)
        return changed

    def _request_guilds_for_icon(self):
        if not self._is_connected():
            return

        now = time.monotonic()
        with self._icons_lock:
            if self._fetching_guild_icons_for_icon:
                return
            if self._guild_icons_last_request and (now - self._guild_icons_last_request) < self.GUILD_ICONS_RETRY_SECONDS:
                return
            self._fetching_guild_icons_for_icon = True
            self._guild_icons_last_request = now

        client = self.plugin_base.lolka_client

        def on_guilds_received(payload: dict):
            try:
                if isinstance(payload, dict) and payload.get("evt") != "ERROR":
                    data = payload.get("data") or {}
                    guilds = data.get("guilds", []) if isinstance(data, dict) else []
                    guilds = [g for g in guilds if isinstance(g, dict)]
                    if guilds:
                        self._store_guild_icons(guilds)
            except Exception as e:
                logger.error(f"ServerStatusAction: error handling GET_GUILDS for icon: {e}")
            finally:
                with self._icons_lock:
                    self._fetching_guild_icons_for_icon = False

        try:
            client.get_guilds(on_guilds_received)
        except Exception as e:
            logger.error(f"ServerStatusAction: GET_GUILDS failed while loading icon: {e}")
            with self._icons_lock:
                self._fetching_guild_icons_for_icon = False

    def get_or_fetch_server_icon(self, guild_id: str) -> Optional[str]:
        if not guild_id:
            return None

        cached_file = os.path.join(self.cache_dir, f"{guild_id}.png")
        if os.path.exists(cached_file):
            return cached_file

        icons_map = getattr(self.plugin_base, "guild_icons_map", {})
        icon_url = icons_map.get(guild_id) if isinstance(icons_map, dict) else None
        if not icon_url:
            self._request_guilds_for_icon()
            return None

        with self._icons_lock:
            if guild_id in self._fetching_icons:
                return None
            self._fetching_icons.add(guild_id)

        def download():
            tmp_path = None
            try:
                os.makedirs(self.cache_dir, exist_ok=True)
                req = urllib.request.Request(icon_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = resp.read()
                if not data:
                    raise ValueError("empty icon response")
                tmp_path = f"{cached_file}.tmp.{os.getpid()}.{threading.get_ident()}"
                try:
                    with Image.open(io.BytesIO(data)) as icon_img:
                        icon_img.convert("RGBA").save(tmp_path, "PNG")
                except Exception as pil_error:
                    logger.debug(f"ServerStatusAction: PIL icon conversion failed for {guild_id} ({pil_error}); storing raw bytes")
                    with open(tmp_path, "wb") as f:
                        f.write(data)
                with open(tmp_path, "rb+") as f:
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_path, cached_file)
                tmp_path = None
                logger.info(f"Downloaded server icon for {guild_id}")
                GLib.idle_add(self.update_display)
            except Exception as e:
                logger.error(f"Failed to download server icon for {guild_id}: {e}")
            finally:
                if tmp_path:
                    try:
                        os.remove(tmp_path)
                    except Exception:
                        pass
                with self._icons_lock:
                    self._fetching_icons.discard(guild_id)

        threading.Thread(target=download, daemon=True).start()
        return None

    @staticmethod
    def _load_font(size: int):
        font_candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/liberation-sans/LiberationSans-Bold.ttf",
        ]
        for font_path in font_candidates:
            if os.path.exists(font_path):
                try:
                    return ImageFont.truetype(font_path, size)
                except Exception:
                    pass
        return ImageFont.load_default()

    def update_display(self):
        if not self._is_connected():
            self._show_disconnected()
            return

        settings = self._get_settings()
        guild_id = str(settings.get("guild_id") or "").strip()
        use_server_icon = settings.get("use_server_icon", True)
        if use_server_icon is None:
            use_server_icon = True
        use_server_icon = bool(use_server_icon)

        self.set_bottom_label("")

        if not guild_id:
            base_default = os.path.join(self.plugin_base.PATH, "assets", "server_status.png")
            if os.path.exists(base_default):
                self.set_media(media_path=base_default, size=1.0)
            return

        with self._stats_lock:
            online_count = int(self.online_users_count)

        try:
            # Determine base image
            server_icon_file = self.get_or_fetch_server_icon(guild_id) if use_server_icon else None
            has_server_icon = bool(server_icon_file and os.path.exists(server_icon_file))

            icon_tag = "noicon"
            if has_server_icon:
                try:
                    icon_tag = f"icon{os.path.getmtime(server_icon_file):.6f}"
                except OSError:
                    icon_tag = "icon"

            render_key = f"server_status_{guild_id}_{online_count}_{use_server_icon}_{icon_tag}.png"
            rendered_path = os.path.join(self.render_cache_dir, render_key)

            if has_server_icon:
                base_img = Image.open(server_icon_file).convert("RGBA")
            else:
                default_file = os.path.join(self.plugin_base.PATH, "assets", "server_status.png")
                base_img = Image.open(default_file).convert("RGBA")

            w, h = base_img.size

            # Overlay provided User Count Badge image based on online_count threshold
            if online_count >= 1000:
                user_badge_file = os.path.join(self.plugin_base.PATH, "assets", "user_count_over_1000.png")
            elif online_count >= 100:
                user_badge_file = os.path.join(self.plugin_base.PATH, "assets", "user_count_over_100.png")
            else:
                user_badge_file = self.user_badge_path

            if os.path.exists(user_badge_file):
                badge_img = Image.open(user_badge_file).convert("RGBA")
                badge_h = int(h * 0.26)
                badge_w = int(badge_img.width * (badge_h / badge_img.height))
                badge_img = badge_img.resize((badge_w, badge_h), Image.Resampling.LANCZOS)

                bx1 = (w - badge_w) // 2
                by1 = h - badge_h - int(h * 0.05)

                base_img.paste(badge_img, (bx1, by1), badge_img)

                draw = ImageDraw.Draw(base_img)
                user_str = str(online_count)
                font_size = int(badge_h * 0.58)
                font = self._load_font(font_size)

                bbox = draw.textbbox((0, 0), user_str, font=font)
                tw = bbox[2] - bbox[0]
                th = bbox[3] - bbox[1]

                tx = bx1 + badge_w - int(badge_h * 0.35) - tw
                ty = by1 + (badge_h - th) / 2 - bbox[1]
                draw.text((tx, ty), user_str, fill=(255, 255, 255, 255), font=font)

            if not self._is_connected():
                self._show_disconnected()
                return

            base_img.save(rendered_path)
            self.set_media(media_path=rendered_path, size=1.0)

        except Exception as e:
            logger.error(f"ServerStatusAction render error: {e}")
            default_file = os.path.join(self.plugin_base.PATH, "assets", "server_status.png")
            if os.path.exists(default_file):
                self.set_media(media_path=default_file, size=1.0)

    def on_key_down(self) -> None:
        guild_id = self._get_guild_id()

        if guild_id:
            logger.info(f"ServerStatusAction: Opening server {guild_id}")
            try:
                subprocess.Popen(["xdg-open", build_server_url(guild_id)])
            except Exception as e:
                logger.error(f"ServerStatusAction launch error: {e}")

    def on_key_up(self) -> None:
        pass

    def get_config_rows(self) -> list:
        self.guild_model = Gtk.StringList()
        self.guild_selector = Adw.ComboRow(
            model=self.guild_model,
            title="Server"
        )
        self.guild_selector.connect("notify::selected-item", self.on_guild_changed)

        settings = self._get_settings()
        self.server_icon_switch = Adw.SwitchRow(
            title="Display Server Icon",
            subtitle="Show selected server icon as key background"
        )
        use_server_icon = settings.get("use_server_icon", True)
        if use_server_icon is None:
            use_server_icon = True
        self.server_icon_switch.set_active(bool(use_server_icon))
        self.server_icon_switch.connect("notify::active", self.on_server_icon_switch_changed)

        self.load_guilds()

        def on_destroy(widget):
            self.guild_selector = None
            self.server_icon_switch = None
            self.guild_model = None

        self.guild_selector.connect("destroy", on_destroy)
        return [self.guild_selector, self.server_icon_switch]

    def load_guilds(self):
        client = self.plugin_base.lolka_client
        if getattr(self, "guild_selector", None) is None:
            return

        if not self._is_connected():
            self.guilds_map = []
            self.guild_model = Gtk.StringList()
            self.guild_model.append("Lolka X disconnected")
            self.guild_selector.set_model(self.guild_model)
            self.guild_selector.set_sensitive(False)
            return

        def on_guilds_received(payload: dict):
            def update_ui():
                if getattr(self, "guild_selector", None) is None:
                    return
                self._loading_guilds = True
                try:
                    if not isinstance(payload, dict) or payload.get("evt") == "ERROR":
                        guilds = []
                    else:
                        data = payload.get("data") or {}
                        guilds = data.get("guilds", []) if isinstance(data, dict) else []
                    guilds = [g for g in guilds if isinstance(g, dict)]
                    self._store_guild_icons(guilds)
                    guilds_sorted = sorted(guilds, key=lambda g: str(g.get("name", "") or "").lower())
                    self.guilds_map = [("", "Select a Server...")] + [(g.get("id"), g.get("name")) for g in guilds_sorted]

                    self.guild_model = Gtk.StringList()
                    for _, name in self.guilds_map:
                        self.guild_model.append(str(name or ""))
                    self.guild_selector.set_model(self.guild_model)
                    self.guild_selector.set_sensitive(True)

                    saved_guild_id = str(self._get_settings().get("guild_id") or "")
                    selected_index = 0
                    if saved_guild_id:
                        for idx, (g_id, _) in enumerate(self.guilds_map):
                            if g_id == saved_guild_id:
                                selected_index = idx
                                break

                    self.guild_selector.set_selected(selected_index)
                finally:
                    self._loading_guilds = False

            GLib.idle_add(update_ui)

        try:
            client.get_guilds(on_guilds_received)
        except Exception as e:
            logger.error(f"ServerStatusAction: GET_GUILDS failed: {e}")

    def _refresh_after_settings_change(self):
        guild_id = self._get_guild_id()
        with self._stats_lock:
            self.online_users_count = int(self.server_online_map.get(guild_id, 0) or 0) if guild_id else 0

        if not self._is_connected():
            GLib.idle_add(self._show_disconnected)
            return

        self.set_bottom_label("")
        self.update_server_status()

    def on_guild_changed(self, combo, *args):
        if getattr(self, "_loading_guilds", False) or combo is None:
            return
        try:
            selected_index = combo.get_selected()
        except Exception:
            return
        if isinstance(selected_index, int) and 0 <= selected_index < len(self.guilds_map):
            guild_id, guild_name = self.guilds_map[selected_index]
            settings = self._get_settings()
            settings["guild_id"] = str(guild_id or "")
            settings["guild_name"] = str(guild_name or "")
            self.set_settings(settings)
            self._refresh_after_settings_change()

    def on_server_icon_switch_changed(self, switch, *args):
        if switch is None:
            return
        settings = self._get_settings()
        try:
            active = switch.get_active()
        except Exception:
            return
        settings["use_server_icon"] = bool(active)
        self.set_settings(settings)
        self._refresh_after_settings_change()

    def on_remove(self) -> None:
        self.stop_poll_timer()
        self._invalidate_fetch()
        self.save_persisted_state()

    def on_disconnect(self) -> None:
        self.stop_poll_timer()
        self._invalidate_fetch()

    def on_removed_from_cache(self) -> None:
        self.on_remove()

    def __del__(self):
        try:
            self.stop_poll_timer()
            self._cancel_fetch_timeout()
        except Exception:
            pass
