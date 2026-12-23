# Import StreamController modules
from src.backend.PluginManager.ActionBase import ActionBase
from src.backend.DeckManagement.DeckController import DeckController
from src.backend.PageManagement.Page import Page
from src.backend.PluginManager.PluginBase import PluginBase

# Import python & gtk modules
import os
import io
from loguru import logger
import threading
from typing import Optional
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib

try:
    from ...lolka_client import guild_icon_url
except ImportError:
    try:
        from lolka_client import guild_icon_url
    except ImportError:
        def guild_icon_url(guild: dict) -> str:
            return (guild or {}).get("icon_url") or ""

class VoiceChannelAction(ActionBase):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.guilds_map = []
        self.channels_map = []
        self.cached_channels_guild_id = None
        self._loading_guilds = False
        self._loading_channels = False
        self.current_channel_id = None
        self._fetching_icons = set()
        self._fetching_guild_icons = False
        self._guild_icons_fetch_done = False
        self._guild_icons_refresh_scheduled = False

    def update_labels(self):
        def _update():
            settings = self.get_settings() or {}
            guild_id = settings.get("guild_id", "")
            channel_id = settings.get("channel_id", "")

            def apply_labels():
                s = self.get_settings() or {}
                g_id = s.get("guild_id", "")
                c_id = s.get("channel_id", "")

                server_name = ""
                if g_id:
                    server_name = s.get("guild_name", "")
                    for id_, name in self.guilds_map:
                        if id_ == g_id:
                            server_name = name
                            break

                channel_name = ""
                if c_id:
                    channel_name = s.get("channel_name", "")
                    for id_, name in self.channels_map:
                        if id_ == c_id:
                            channel_name = name
                            break

                if (server_name and server_name != s.get("guild_name")) or (channel_name and channel_name != s.get("channel_name")):
                    if server_name:
                        s["guild_name"] = server_name
                    if channel_name:
                        s["channel_name"] = channel_name
                    self.set_settings(s)

                self.set_top_label(server_name)
                self.set_bottom_label(channel_name)

            if not self.plugin_base.lolka_client.connected or not self.plugin_base.lolka_client.authenticated:
                self.set_top_label("")
                self.set_bottom_label("Disconnected", font_size=12)
                return

            if not guild_id:
                apply_labels()
                return

            def fetch_channels_and_apply():
                if not self.channels_map or getattr(self, "cached_channels_guild_id", None) != guild_id:
                    def on_channels(payload: dict):
                        if payload.get("evt") == "ERROR":
                            logger.warning(f"VoiceChannelAction: GET_CHANNELS failed: {payload.get('data', {})}")
                            return
                        data = payload.get("data") or {}
                        if not isinstance(data, dict):
                            data = {}
                        channels = data.get("channels", [])
                        if not isinstance(channels, list):
                            channels = []
                        filtered = [c for c in channels if isinstance(c, dict) and c.get("type") == 2]
                        filtered_sorted = sorted(filtered, key=lambda c: str(c.get("name") or "").lower())
                        self.channels_map = [("", "Select a Channel...")] + [(c.get("id"), str(c.get("name") or "")) for c in filtered_sorted]
                        self.cached_channels_guild_id = guild_id
                        GLib.idle_add(apply_labels)

                    self.plugin_base.lolka_client.get_channels(guild_id, on_channels)
                else:
                    GLib.idle_add(apply_labels)

            if not self.guilds_map:
                def on_guilds(payload: dict):
                    if payload.get("evt") == "ERROR":
                        logger.warning(f"VoiceChannelAction: GET_GUILDS failed: {payload.get('data', {})}")
                        return
                    data = payload.get("data") or {}
                    if not isinstance(data, dict):
                        data = {}
                    guilds = data.get("guilds", [])
                    if not isinstance(guilds, list):
                        guilds = []
                    self._store_guild_icons(guilds)
                    guilds_sorted = sorted([g for g in guilds if isinstance(g, dict)], key=lambda g: str(g.get("name") or "").lower())
                    self.guilds_map = [("", "Select a Server...")] + [(g.get("id"), str(g.get("name") or "")) for g in guilds_sorted]
                    fetch_channels_and_apply()

                self.plugin_base.lolka_client.get_guilds(on_guilds)
            else:
                fetch_channels_and_apply()

        GLib.idle_add(_update)

    def on_ready(self) -> None:
        # Ensure we have image control so our icon is displayed by default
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
            logger.error(f"Error ensuring image control: {e}")

        # Register callbacks and event handlers
        client = self.plugin_base.lolka_client
        client.register_connection_callback(self.on_connection_change)
        client.register_event_handler("VOICE_CHANNEL_SELECT", self.on_voice_channel_select)

        # Initialize visual state based on current connection status
        self.on_connection_change(client.connected and client.authenticated)

    def on_connection_change(self, is_connected: bool):
        if not is_connected:
            self.current_channel_id = None
            self._fetching_guild_icons = False
            self._guild_icons_fetch_done = False
            self._guild_icons_refresh_scheduled = False
            media_path = os.path.join(self.plugin_base.PATH, "assets", "voice_channel_disconnected.png")
            if os.path.exists(media_path):
                GLib.idle_add(lambda: self.set_media(media_path=media_path, size=1.0))
        else:
            client = self.plugin_base.lolka_client
            client.get_selected_voice_channel(self.on_get_selected_voice_channel)
            client.subscribe("VOICE_CHANNEL_SELECT")
        
        self.update_labels()

        # If settings dropdowns exist, refresh their state
        if hasattr(self, "guild_selector") and self.guild_selector is not None:
            GLib.idle_add(self.load_guilds)

    def on_voice_channel_select(self, data):
        channel_id = None
        if isinstance(data, dict):
            channel_id = data.get("id") or data.get("channel_id")
        if channel_id is not None:
            channel_id = str(channel_id)
        self.update_channel_state(channel_id)

    def on_get_selected_voice_channel(self, payload: dict):
        if payload.get("evt") == "ERROR":
            logger.warning(f"VoiceChannelAction: GET_SELECTED_VOICE_CHANNEL failed: {payload.get('data', {})}")
            return
        data = payload.get("data")
        channel_id = None
        if isinstance(data, dict):
            channel_id = data.get("id") or data.get("channel_id")
        if channel_id is not None:
            channel_id = str(channel_id)
        self.update_channel_state(channel_id)

    def _store_guild_icons(self, guilds: list):
        if not hasattr(self.plugin_base, "guild_icons_map"):
            self.plugin_base.guild_icons_map = {}
        icons_map = self.plugin_base.guild_icons_map
        changed = False
        has_icon = False
        guilds_exist = False
        for g in guilds:
            if not isinstance(g, dict):
                continue
            g_id = g.get("id")
            if not g_id:
                continue
            guilds_exist = True
            icon_url = guild_icon_url(g)
            if icon_url:
                has_icon = True
                if icons_map.get(g_id) != icon_url:
                    icons_map[g_id] = icon_url
                    changed = True
            elif g_id in icons_map:
                del icons_map[g_id]
                changed = True
        if guilds_exist:
            self._guild_icons_fetch_done = True
        if changed or (has_icon and not self._guild_icons_refresh_scheduled):
            self._guild_icons_refresh_scheduled = True
            GLib.idle_add(lambda: self.update_channel_state(self.current_channel_id))

    def _validate_cached_server_icon(self, cached_file: str) -> bool:
        try:
            if os.path.getsize(cached_file) <= 0:
                raise ValueError("empty icon file")
            try:
                from PIL import Image
            except ImportError:
                return True
            with Image.open(cached_file) as img:
                img.load()
                if img.format != "PNG":
                    rgba = img.convert("RGBA")
                    tmp_file = f"{cached_file}.tmp.{os.getpid()}.{threading.get_ident()}"
                    try:
                        rgba.save(tmp_file, "PNG")
                        os.replace(tmp_file, cached_file)
                    except Exception:
                        try:
                            if os.path.exists(tmp_file):
                                os.remove(tmp_file)
                        except OSError:
                            pass
                        raise
            return True
        except Exception as e:
            logger.warning(f"Invalid cached server icon {cached_file}: {e}")
            try:
                os.remove(cached_file)
            except OSError:
                pass
            return False

    def _request_guild_icons(self):
        if getattr(self, "_fetching_guild_icons", False):
            return
        if getattr(self, "_guild_icons_fetch_done", False):
            return
        client = self.plugin_base.lolka_client
        if not client.connected or not client.authenticated:
            return
        self._fetching_guild_icons = True

        def on_guilds(payload: dict):
            self._fetching_guild_icons = False
            if payload.get("evt") == "ERROR":
                logger.warning(f"VoiceChannelAction: GET_GUILDS failed while resolving server icon: {payload.get('data', {})}")
                return
            data = payload.get("data") or {}
            if not isinstance(data, dict):
                data = {}
            guilds = data.get("guilds", [])
            if not isinstance(guilds, list):
                guilds = []
            self._store_guild_icons(guilds)

        if client.get_guilds(on_guilds) is None:
            self._fetching_guild_icons = False

    def get_or_fetch_server_icon(self, guild_id: str) -> Optional[str]:
        if not guild_id:
            return None

        cache_dir = os.path.join(self.plugin_base.PATH, "assets", "cache", "guild_icons")
        os.makedirs(cache_dir, exist_ok=True)
        cached_file = os.path.join(cache_dir, f"{guild_id}.png")

        if os.path.exists(cached_file):
            if self._validate_cached_server_icon(cached_file):
                return cached_file

        icons_map = getattr(self.plugin_base, "guild_icons_map", {})
        icon_url = icons_map.get(guild_id)
        if not icon_url:
            self._request_guild_icons()
            return None

        if not hasattr(self, "_fetching_icons"):
            self._fetching_icons = set()

        if guild_id not in self._fetching_icons:
            self._fetching_icons.add(guild_id)

            def download():
                tmp_file = f"{cached_file}.tmp.{os.getpid()}.{threading.get_ident()}"
                try:
                    import urllib.request
                    req = urllib.request.Request(icon_url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        data = resp.read()
                    if not data:
                        raise ValueError("empty icon response")
                    try:
                        from PIL import Image
                        with Image.open(io.BytesIO(data)) as img:
                            img.convert("RGBA").save(tmp_file, "PNG")
                    except Exception as pil_err:
                        logger.warning(f"Failed to convert server icon for guild {guild_id} to PNG, writing raw image: {pil_err}")
                        with open(tmp_file, "wb") as f:
                            f.write(data)
                    os.replace(tmp_file, cached_file)
                    logger.info(f"Downloaded server icon for guild {guild_id}")
                    GLib.idle_add(lambda: self.update_channel_state(self.current_channel_id))
                except Exception as e:
                    try:
                        if os.path.exists(tmp_file):
                            os.remove(tmp_file)
                    except OSError:
                        pass
                    logger.error(f"Failed to download server icon for guild {guild_id}: {e}")
                finally:
                    self._fetching_icons.discard(guild_id)

            threading.Thread(target=download, daemon=True).start()

        return None

    def update_channel_state(self, current_channel_id: Optional[str]):
        self.current_channel_id = current_channel_id
        settings = self.get_settings() or {}
        guild_id = str(settings.get("guild_id") or "").strip()
        target_channel_id = str(settings.get("channel_id") or "").strip()
        use_server_icon = settings.get("use_server_icon", False)

        client = self.plugin_base.lolka_client

        # Active state: ALWAYS display green active icon when connected to this voice channel
        if current_channel_id and target_channel_id and current_channel_id == target_channel_id:
            media_path = os.path.join(self.plugin_base.PATH, "assets", "voice_channel_active.png")
        elif not client.connected or not client.authenticated:
            media_path = os.path.join(self.plugin_base.PATH, "assets", "voice_channel_disconnected.png")
        elif use_server_icon and guild_id:
            server_icon = self.get_or_fetch_server_icon(guild_id)
            if server_icon and os.path.exists(server_icon):
                media_path = server_icon
            else:
                media_path = os.path.join(self.plugin_base.PATH, "assets", "voice_channel.png")
        else:
            media_path = os.path.join(self.plugin_base.PATH, "assets", "voice_channel.png")

        if media_path and os.path.exists(media_path):
            GLib.idle_add(lambda: self.set_media(media_path=media_path, size=1.0))

    def on_key_down(self) -> None:
        client = self.plugin_base.lolka_client
        if not client.connected or not client.authenticated:
            logger.warning("VoiceChannelAction: Lolka X client not connected or authenticated.")
            return
            
        settings = self.get_settings() or {}
        channel_id = str(settings.get("channel_id") or "").strip()

        if not channel_id:
            logger.warning("VoiceChannelAction: No Channel ID configured.")
            return

        def on_select_response(payload: dict):
            if payload.get("evt") == "ERROR":
                logger.warning(f"VoiceChannelAction: SELECT_VOICE_CHANNEL failed: {payload.get('data', {})}")

        # Standard behavior: Pressing active channel button leaves voice, pressing any other channel button switches to it
        if self.current_channel_id == channel_id:
            logger.info(f"VoiceChannelAction: Leaving voice channel {channel_id}")
            client.select_voice_channel(channel_id=None, callback=on_select_response)
        else:
            logger.info(f"VoiceChannelAction: Joining voice channel {channel_id}")
            client.select_voice_channel(channel_id=channel_id, force=True, callback=on_select_response)

    def on_key_up(self) -> None:
        pass

    def get_config_rows(self) -> list:
        self.guild_model = Gtk.StringList()
        self.guild_selector = Adw.ComboRow(
            model=self.guild_model,
            title="Server"
        )
        self.guild_selector.connect("notify::selected-item", self.on_guild_changed)

        self.channel_model = Gtk.StringList()
        self.channel_selector = Adw.ComboRow(
            model=self.channel_model,
            title="Channel"
        )
        self.channel_selector.connect("notify::selected-item", self.on_channel_changed)

        settings = self.get_settings() or {}

        self.server_icon_switch = Adw.SwitchRow(
            title="Display Server Icon",
            subtitle="Show Lolka X server icon when inactive"
        )
        self.server_icon_switch.set_active(settings.get("use_server_icon", False))
        self.server_icon_switch.connect("notify::active", self.on_server_icon_switch_changed)

        # Trigger initial loading / rendering of servers
        self.load_guilds()

        # Clean up references on widget destroy to prevent memory leaks/crashes
        def on_destroy(widget):
            self.guild_selector = None
            self.channel_selector = None
            self.server_icon_switch = None
            self.guild_model = None
            self.channel_model = None

        self.guild_selector.connect("destroy", on_destroy)

        return [self.guild_selector, self.channel_selector, self.server_icon_switch]

    def on_server_icon_switch_changed(self, switch, *args):
        settings = self.get_settings() or {}
        settings["use_server_icon"] = switch.get_active()
        self.set_settings(settings)
        self.update_channel_state(self.current_channel_id)

    def load_guilds(self):
        client = self.plugin_base.lolka_client
        if not hasattr(self, "guild_selector") or self.guild_selector is None:
            return

        if not client.connected or not client.authenticated:
            self.guilds_map = []
            self.guild_model = Gtk.StringList()
            self.guild_model.append("Lolka X disconnected")
            self.guild_selector.set_model(self.guild_model)
            self.guild_selector.set_sensitive(False)
            
            self.channels_map = []
            self.channel_model = Gtk.StringList()
            self.channel_model.append("Lolka X disconnected")
            if hasattr(self, "channel_selector") and self.channel_selector is not None:
                self.channel_selector.set_model(self.channel_model)
                self.channel_selector.set_sensitive(False)
            return

        # If cached guilds exist in memory, populate UI immediately without showing "Loading servers..."
        if self.guilds_map:
            self._loading_guilds = True
            try:
                self.guild_model = Gtk.StringList()
                for _, name in self.guilds_map:
                    self.guild_model.append(name)
                self.guild_selector.set_model(self.guild_model)
                self.guild_selector.set_sensitive(True)

                settings = self.get_settings() or {}
                saved_guild_id = settings.get("guild_id", "")
                selected_index = 0
                if saved_guild_id:
                    for idx, (g_id, _) in enumerate(self.guilds_map):
                        if g_id == saved_guild_id:
                            selected_index = idx
                            break

                self.guild_selector.set_selected(selected_index)
                if 0 < selected_index < len(self.guilds_map):
                    g_id = self.guilds_map[selected_index][0]
                    self.load_channels(g_id)
                else:
                    self.load_channels("")
            finally:
                self._loading_guilds = False
        else:
            self._loading_guilds = True
            self.guild_selector.set_sensitive(False)
            if hasattr(self, "channel_selector") and self.channel_selector is not None:
                self.channel_selector.set_sensitive(False)
            
            self.guild_model = Gtk.StringList()
            self.guild_model.append("Loading servers...")
            self.guild_selector.set_model(self.guild_model)

        def on_guilds_received(payload: dict):
            def update_ui():
                if not hasattr(self, "guild_selector") or self.guild_selector is None:
                    self._loading_guilds = False
                    return
                self._loading_guilds = True
                try:
                    if payload.get("evt") == "ERROR":
                        logger.warning(f"VoiceChannelAction: GET_GUILDS failed: {payload.get('data', {})}")
                        return
                    data = payload.get("data") or {}
                    if not isinstance(data, dict):
                        data = {}
                    guilds = data.get("guilds", [])
                    if not isinstance(guilds, list):
                        guilds = []
                    self._store_guild_icons(guilds)
                    guilds_sorted = sorted([g for g in guilds if isinstance(g, dict)], key=lambda g: str(g.get("name") or "").lower())
                    self.guilds_map = [("", "Select a Server...")] + [(g.get("id"), str(g.get("name") or "")) for g in guilds_sorted]
                    
                    self.guild_model = Gtk.StringList()
                    for _, name in self.guilds_map:
                        self.guild_model.append(name)
                    self.guild_selector.set_model(self.guild_model)
                    self.guild_selector.set_sensitive(True)

                    settings = self.get_settings() or {}
                    saved_guild_id = settings.get("guild_id", "")
                    
                    selected_index = 0
                    if saved_guild_id:
                        for idx, (g_id, _) in enumerate(self.guilds_map):
                            if g_id == saved_guild_id:
                                selected_index = idx
                                break

                    self.guild_selector.set_selected(selected_index)
                    if 0 < selected_index < len(self.guilds_map):
                        g_id = self.guilds_map[selected_index][0]
                        self.load_channels(g_id)
                    else:
                        self.load_channels("")
                finally:
                    self._loading_guilds = False

            GLib.idle_add(update_ui)

        if client.get_guilds(on_guilds_received) is None:
            self._loading_guilds = True
            try:
                if not self.guilds_map:
                    self.guild_model = Gtk.StringList()
                    self.guild_model.append("Lolka X disconnected")
                    self.guild_selector.set_model(self.guild_model)
                    self.guild_selector.set_sensitive(False)
                    if hasattr(self, "channel_selector") and self.channel_selector is not None:
                        self.channels_map = []
                        self.channel_model = Gtk.StringList()
                        self.channel_model.append("Lolka X disconnected")
                        self.channel_selector.set_model(self.channel_model)
                        self.channel_selector.set_sensitive(False)
            finally:
                self._loading_guilds = False

    def load_channels(self, guild_id: str):
        client = self.plugin_base.lolka_client
        if not hasattr(self, "channel_selector") or self.channel_selector is None:
            return

        if not guild_id:
            self._loading_channels = True
            try:
                self.channels_map = [("", "Select a Channel...")]
                self.channel_model = Gtk.StringList()
                self.channel_model.append("Select a Channel...")
                self.channel_selector.set_model(self.channel_model)
                self.channel_selector.set_selected(0)
                self.channel_selector.set_sensitive(False)
            finally:
                self._loading_channels = False
            return

        if not client.connected or not client.authenticated:
            return

        # If cached channels exist for THIS specific guild_id, populate UI immediately
        if self.channels_map and getattr(self, "cached_channels_guild_id", None) == guild_id:
            self._loading_channels = True
            try:
                self.channel_model = Gtk.StringList()
                for _, name in self.channels_map:
                    self.channel_model.append(name)
                self.channel_selector.set_model(self.channel_model)
                self.channel_selector.set_sensitive(True)

                settings = self.get_settings() or {}
                saved_channel_id = settings.get("channel_id", "")
                selected_index = 0
                if saved_channel_id:
                    for idx, (c_id, _) in enumerate(self.channels_map):
                        if c_id == saved_channel_id:
                            selected_index = idx
                            break

                self.channel_selector.set_selected(selected_index)
            finally:
                self._loading_channels = False
        else:
            self._loading_channels = True
            self.channel_selector.set_sensitive(False)
            
            self.channel_model = Gtk.StringList()
            self.channel_model.append("Loading channels...")
            self.channel_selector.set_model(self.channel_model)

        def on_channels_received(payload: dict):
            def update_ui():
                if not hasattr(self, "channel_selector") or self.channel_selector is None:
                    self._loading_channels = False
                    return
                self._loading_channels = True
                try:
                    if payload.get("evt") == "ERROR":
                        logger.warning(f"VoiceChannelAction: GET_CHANNELS failed: {payload.get('data', {})}")
                        return
                    data = payload.get("data") or {}
                    if not isinstance(data, dict):
                        data = {}
                    channels = data.get("channels", [])
                    if not isinstance(channels, list):
                        channels = []
                    
                    # Filter for voice channels (type 2 only; Lolka X has no type 13)
                    filtered = [c for c in channels if isinstance(c, dict) and c.get("type") == 2]
                    filtered_sorted = sorted(filtered, key=lambda c: str(c.get("name") or "").lower())
                    self.channels_map = [("", "Select a Channel...")] + [(c.get("id"), str(c.get("name") or "")) for c in filtered_sorted]
                    self.cached_channels_guild_id = guild_id
                    
                    self.channel_model = Gtk.StringList()
                    for _, name in self.channels_map:
                        self.channel_model.append(name)
                    self.channel_selector.set_model(self.channel_model)
                    self.channel_selector.set_sensitive(True)

                    settings = self.get_settings() or {}
                    saved_channel_id = settings.get("channel_id", "")
                    
                    selected_index = 0
                    if saved_channel_id:
                        for idx, (c_id, _) in enumerate(self.channels_map):
                            if c_id == saved_channel_id:
                                selected_index = idx
                                break

                    self.channel_selector.set_selected(selected_index)
                finally:
                    self._loading_channels = False

            GLib.idle_add(update_ui)

        if client.get_channels(guild_id, on_channels_received) is None:
            self._loading_channels = True
            try:
                self.channels_map = []
                self.channel_model = Gtk.StringList()
                self.channel_model.append("Lolka X disconnected")
                self.channel_selector.set_model(self.channel_model)
                self.channel_selector.set_selected(0)
                self.channel_selector.set_sensitive(False)
            finally:
                self._loading_channels = False

    def on_guild_changed(self, combo, *args):
        if getattr(self, "_loading_guilds", False):
            return
        selected_index = combo.get_selected()
        if 0 <= selected_index < len(self.guilds_map):
            guild_id, guild_name = self.guilds_map[selected_index]
            settings = self.get_settings() or {}
            if not guild_id:
                settings["guild_id"] = ""
                settings["guild_name"] = ""
                settings["channel_id"] = ""
                settings["channel_name"] = ""
                self.set_settings(settings)
                self.channels_map = [("", "Select a Channel...")]
                self.cached_channels_guild_id = None
                self.load_channels("")
            else:
                settings["guild_id"] = guild_id
                settings["guild_name"] = guild_name
                settings["channel_id"] = ""
                settings["channel_name"] = ""
                self.set_settings(settings)
                self.channels_map = []
                self.cached_channels_guild_id = None
                self.load_channels(guild_id)
            self.update_labels()

    def on_channel_changed(self, combo, *args):
        if getattr(self, "_loading_channels", False):
            return
        selected_index = combo.get_selected()
        if 0 <= selected_index < len(self.channels_map):
            channel_id, channel_name = self.channels_map[selected_index]
            settings = self.get_settings() or {}
            if not channel_id:
                settings["channel_id"] = ""
                settings["channel_name"] = ""
            else:
                settings["channel_id"] = channel_id
                settings["channel_name"] = channel_name
            self.set_settings(settings)
            self.update_channel_state(self.current_channel_id)
            self.update_labels()
