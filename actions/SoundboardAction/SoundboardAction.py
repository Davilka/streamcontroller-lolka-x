# Import StreamController modules
from src.backend.PluginManager.ActionBase import ActionBase
from src.backend.DeckManagement.DeckController import DeckController
from src.backend.PageManagement.Page import Page
from src.backend.PluginManager.PluginBase import PluginBase

# Import python & gtk modules
import os
import threading
import urllib.request
from loguru import logger
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib


class SoundboardAction(ActionBase):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.guilds_map = []
        self.sounds_map = []
        self._loading_sounds = False
        self.rpc_supported = True
        self.sounds_meta = {}
        self._metadata_hydrating = False

    def on_ready(self) -> None:
        # Ensure we have image and label control so our icon and label are displayed by default
        try:
            state = self.get_state()
            if state is not None:
                apm = state.action_permission_manager
                own_index = self.get_own_action_index()
                if own_index is not None and own_index != -1:
                    if apm.get_image_control_index() is None or not self.get_is_multi_action():
                        if apm.get_image_control_index() != own_index:
                            apm.set_image_control_index(own_index, reload_pages=False, reload_self=False)
                    if apm.get_label_control_index(2) is None or not self.get_is_multi_action():
                        if apm.get_label_control_index(2) != own_index:
                            apm.set_label_control_index(2, own_index, reload_pages=False, reload_self=False)
        except Exception as e:
            logger.error(f"SoundboardAction: Error setting image/label control: {e}")

        client = self.plugin_base.lolka_client
        client.register_connection_callback(self.on_connection_change)
        self.on_connection_change(client.connected and client.authenticated)

    def on_connection_change(self, is_connected: bool):
        if not is_connected:
            media_path = os.path.join(self.plugin_base.PATH, "assets", "soundboard_disconnected.png")
            if os.path.exists(media_path):
                GLib.idle_add(lambda: self.set_media(media_path=media_path, size=1.0))
            self.set_top_label("")
            self.set_bottom_label("Disconnected", font_size=12)
        else:
            media_path = os.path.join(self.plugin_base.PATH, "assets", "soundboard.png")
            if os.path.exists(media_path):
                GLib.idle_add(lambda: self.set_media(media_path=media_path, size=1.0))
            self.update_labels()
            self.update_sound_icon()
            self.hydrate_selected_sound_metadata()

        if hasattr(self, "sound_selector") and self.sound_selector is not None:
            GLib.idle_add(self.load_sounds)

    def update_labels(self):
        def _update():
            settings = self.get_settings() or {}
            sound_id = settings.get("sound_id", "")

            sound_name = ""
            if sound_id:
                sound_name = settings.get("sound_name", "")
                for id_, name in self.sounds_map:
                    if id_ == sound_id:
                        sound_name = name
                        break

            changed = False
            if sound_name and sound_name != settings.get("sound_name"):
                settings["sound_name"] = sound_name
                changed = True

            sound_meta = self.sounds_meta.get(sound_id) if sound_id else None
            if isinstance(sound_meta, dict):
                guild_id = str(sound_meta.get("guild_id") or "0").strip() or "0"
                guild_name = self._guild_display_name(guild_id)
                if settings.get("guild_id") != guild_id:
                    settings["guild_id"] = guild_id
                    changed = True
                if guild_name and settings.get("guild_name") != guild_name:
                    settings["guild_name"] = guild_name
                    changed = True

            if changed:
                self.set_settings(settings)

            if not self.plugin_base.lolka_client.connected or not self.plugin_base.lolka_client.authenticated:
                self.set_top_label("")
                self.set_bottom_label("Disconnected", font_size=12)
                return

            # Keep visual focus on the sound itself rather than the selected server
            self.set_top_label("")
            self.set_bottom_label(sound_name)

        GLib.idle_add(_update)

    def _guild_display_name(self, guild_id: str) -> str:
        guild_id = str(guild_id or "0").strip() or "0"
        if guild_id == "0":
            return "Default"
        for id_, name in self.guilds_map:
            if str(id_) == guild_id:
                return name or ""
        return ""

    def _combo_label(self, sound_id: str, sound_name: str) -> str:
        sound_meta = self.sounds_meta.get(sound_id, {})
        guild_id = str(sound_meta.get("guild_id") or "0").strip() or "0"
        if guild_id == "0":
            return sound_name
        guild_name = self._guild_display_name(guild_id)
        if guild_name:
            return f"{sound_name} — {guild_name}"
        return sound_name

    def _parse_guilds(self, guilds: list):
        parsed = []
        for guild in guilds:
            if not isinstance(guild, dict):
                continue
            g_id = guild.get("id")
            if not g_id:
                continue
            parsed.append((str(g_id), str(guild.get("name") or "")))
        parsed.sort(key=lambda g: str(g[1] or "").lower())
        self.guilds_map = parsed

    def _parse_sounds(self, sounds: list):
        self.sounds_meta = {}
        parsed = []
        for sound in sounds:
            if not isinstance(sound, dict):
                continue
            if sound.get("available") is False:
                continue
            sound_id = sound.get("sound_id") or sound.get("id")
            if not sound_id:
                continue
            sound_id_str = str(sound_id)
            sound_name = str(sound.get("name") or "Unnamed Sound")
            parsed.append((sound_id_str, sound_name))
            self.sounds_meta[sound_id_str] = sound

        parsed.sort(key=lambda s: str(s[1] or "").lower())
        self.sounds_map = [("", "Select a Sound...")] + parsed

    def _has_loaded_sounds(self) -> bool:
        return len(self.sounds_map) > 1 and self.sounds_map[0][0] == ""

    def _show_sounds_message(self, message: str):
        if not hasattr(self, "sound_selector") or self.sound_selector is None:
            return
        self._loading_sounds = True
        try:
            self.sounds_map = [("", message)]
            self.sound_model = Gtk.StringList()
            self.sound_model.append(message)
            self.sound_selector.set_model(self.sound_model)
            self.sound_selector.set_selected(0)
            self.sound_selector.set_sensitive(False)
        finally:
            self._loading_sounds = False

    def _render_sounds(self):
        if not hasattr(self, "sound_selector") or self.sound_selector is None:
            return

        self._loading_sounds = True
        try:
            self.sound_model = Gtk.StringList()
            for s_id, name in self.sounds_map:
                if not s_id:
                    self.sound_model.append(name)
                else:
                    self.sound_model.append(self._combo_label(s_id, name))
            self.sound_selector.set_model(self.sound_model)
            self.sound_selector.set_sensitive(True)

            settings = self.get_settings() or {}
            saved_sound_id = str(settings.get("sound_id") or "")

            selected_index = 0
            if saved_sound_id:
                for idx, (s_id, _) in enumerate(self.sounds_map):
                    if s_id == saved_sound_id:
                        selected_index = idx
                        break

            self.sound_selector.set_selected(selected_index)
        finally:
            self._loading_sounds = False

    def _unicode_emoji_to_twemoji_urls(self, emoji_text: str):
        if not emoji_text:
            return []

        raw_codepoints = [f"{ord(ch):x}" for ch in emoji_text]
        if not raw_codepoints:
            return []

        candidates = []
        # Twemoji strips the variation selector FE0F for most sequences.
        if len(raw_codepoints) > 1:
            stripped = [cp for cp in raw_codepoints if cp != "fe0f"]
            if stripped and stripped != raw_codepoints:
                candidates.append(stripped)
        candidates.append(raw_codepoints)

        urls = []
        for codepoints in candidates:
            codepoint_path = "-".join(codepoints)
            url = f"https://cdn.jsdelivr.net/gh/twitter/twemoji@14.0.2/assets/72x72/{codepoint_path}.png"
            if url not in urls:
                urls.append(url)
        return urls

    def get_or_fetch_sound_icon(self, sound_id: str, emoji_name: str = ""):
        if not sound_id or not emoji_name:
            return None

        icon_urls = self._unicode_emoji_to_twemoji_urls(emoji_name)
        if not icon_urls:
            return None

        cache_dir = os.path.join(self.plugin_base.PATH, "assets", "cache", "soundboard_icons")
        os.makedirs(cache_dir, exist_ok=True)
        cached_file = os.path.join(cache_dir, f"{sound_id}.png")

        if os.path.exists(cached_file):
            return cached_file

        if not hasattr(self, "_fetching_sound_icons"):
            self._fetching_sound_icons = set()
        if not hasattr(self, "_failed_sound_icons"):
            self._failed_sound_icons = {}

        # Remember failed downloads per emoji so we do not retry on every refresh.
        if self._failed_sound_icons.get(sound_id) == emoji_name:
            return None

        if sound_id not in self._fetching_sound_icons:
            self._fetching_sound_icons.add(sound_id)

            def download():
                tmp_file = f"{cached_file}.tmp.{os.getpid()}.{threading.get_ident()}"
                try:
                    downloaded = False
                    last_error = None
                    for icon_url in icon_urls:
                        try:
                            req = urllib.request.Request(icon_url, headers={"User-Agent": "Mozilla/5.0"})
                            with urllib.request.urlopen(req, timeout=5) as resp:
                                data = resp.read()
                            if not data:
                                continue
                            with open(tmp_file, "wb") as f:
                                f.write(data)
                            os.replace(tmp_file, cached_file)
                            downloaded = True
                            break
                        except Exception as e:
                            last_error = e
                            try:
                                if os.path.exists(tmp_file):
                                    os.remove(tmp_file)
                            except OSError:
                                pass

                    if downloaded:
                        self._failed_sound_icons.pop(sound_id, None)
                        logger.info(f"SoundboardAction: Downloaded icon for sound {sound_id}")
                        GLib.idle_add(self.update_sound_icon)
                    else:
                        self._failed_sound_icons[sound_id] = emoji_name
                        logger.error(f"SoundboardAction: Failed to download icon for sound {sound_id}: {last_error}")
                finally:
                    self._fetching_sound_icons.discard(sound_id)

            threading.Thread(target=download, daemon=True).start()

        return None

    def update_sound_icon(self):
        settings = self.get_settings() or {}
        sound_id = str(settings.get("sound_id") or "").strip()

        if not self.plugin_base.lolka_client.connected or not self.plugin_base.lolka_client.authenticated:
            media_path = os.path.join(self.plugin_base.PATH, "assets", "soundboard_disconnected.png")
            if os.path.exists(media_path):
                GLib.idle_add(lambda: self.set_media(media_path=media_path, size=1.0))
            return

        media_path = os.path.join(self.plugin_base.PATH, "assets", "soundboard.png")

        sound_meta = self.sounds_meta.get(sound_id, {})
        emoji_name = sound_meta.get("emoji_name") or ""
        if emoji_name:
            icon_path = self.get_or_fetch_sound_icon(sound_id, str(emoji_name))
            if icon_path and os.path.exists(icon_path):
                media_path = icon_path

        if os.path.exists(media_path):
            GLib.idle_add(lambda: self.set_media(media_path=media_path, size=1.0))

    def _extract_sounds_array(self, payload: dict):
        data = payload.get("data", {})
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return data.get("sounds") or data.get("soundboard_sounds") or data.get("items") or []
        return []

    def hydrate_selected_sound_metadata(self):
        if self._metadata_hydrating:
            return

        client = self.plugin_base.lolka_client
        if not client.connected or not client.authenticated:
            return

        settings = self.get_settings() or {}
        sound_id = str(settings.get("sound_id") or "").strip()

        if not sound_id:
            return

        if sound_id in self.sounds_meta:
            self.update_sound_icon()
            self.update_labels()
            return

        self._metadata_hydrating = True

        def on_sounds_received(payload: dict):
            def apply_metadata():
                try:
                    if payload.get("evt") == "ERROR":
                        logger.warning(f"SoundboardAction: Metadata hydration failed: {payload.get('data', {})}")
                        return

                    sounds = self._extract_sounds_array(payload)
                    self._parse_sounds(sounds)

                    self.update_labels()
                    self.update_sound_icon()
                finally:
                    self._metadata_hydrating = False

            GLib.idle_add(apply_metadata)

        if client.get_soundboard_sounds(callback=on_sounds_received) is None:
            self._metadata_hydrating = False

    def on_key_down(self) -> None:
        client = self.plugin_base.lolka_client
        if not client.connected or not client.authenticated:
            logger.warning("SoundboardAction: Lolka X client not connected or authenticated.")
            return

        settings = self.get_settings() or {}
        sound_id = str(settings.get("sound_id") or "").strip()

        if not sound_id:
            logger.warning("SoundboardAction: No sound configured.")
            return

        sound_meta = self.sounds_meta.get(sound_id, {})
        meta_guild_id = str(sound_meta.get("guild_id") or "").strip() if isinstance(sound_meta, dict) else ""
        guild_id = meta_guild_id or str(settings.get("guild_id") or "0").strip() or "0"

        def on_voice_channel(payload: dict):
            if payload.get("evt") == "ERROR":
                logger.warning(f"SoundboardAction: GET_SELECTED_VOICE_CHANNEL failed: {payload.get('data', {})}")
                return

            channel_data = payload.get("data")
            if not isinstance(channel_data, dict) or not channel_data.get("id"):
                logger.warning("SoundboardAction: You must be connected to a voice channel to play a sound.")
                self.set_bottom_label("Join Voice First", font_size=11)
                return

            def on_play_response(play_payload: dict):
                if play_payload.get("evt") == "ERROR":
                    err = play_payload.get("data") or {}
                    if isinstance(err, dict):
                        code = err.get("code")
                        message = err.get("message", "Unknown error")
                    else:
                        code = None
                        message = str(err)
                    logger.error(f"SoundboardAction: Failed to play soundboard sound (code={code}): {message}")

                    if "unknown" in str(message).lower() and "command" in str(message).lower():
                        self.rpc_supported = False
                        self.set_bottom_label("RPC Unsupported", font_size=11)
                    else:
                        self.set_bottom_label("Play Failed", font_size=11)
                    return

                logger.info(f"SoundboardAction: Played soundboard sound {sound_id}")
                self.update_labels()
                self.update_sound_icon()

            logger.info(f"SoundboardAction: Playing soundboard sound {sound_id} (guild_id={guild_id})")
            client.play_soundboard_sound(
                sound_id=sound_id,
                guild_id=guild_id,
                callback=on_play_response,
            )

        client.get_selected_voice_channel(on_voice_channel)

    def on_key_up(self) -> None:
        pass

    def get_config_rows(self) -> list:
        self.sound_model = Gtk.StringList()
        self.sound_selector = Adw.ComboRow(model=self.sound_model, title="Sound")
        self.sound_selector.connect("notify::selected-item", self.on_sound_changed)

        self.load_sounds()

        # Clean up references on widget destroy to prevent stale UI references
        def on_destroy(widget):
            self.sound_selector = None
            self.sound_model = None

        self.sound_selector.connect("destroy", on_destroy)

        return [self.sound_selector]

    def load_sounds(self):
        client = self.plugin_base.lolka_client
        if not hasattr(self, "sound_selector") or self.sound_selector is None:
            return

        if not client.connected or not client.authenticated:
            self._show_sounds_message("Lolka X disconnected")
            return

        if self._has_loaded_sounds():
            self._render_sounds()
            return

        self._loading_sounds = True
        self.sound_selector.set_sensitive(False)
        self.sound_model = Gtk.StringList()
        self.sound_model.append("Loading sounds...")
        self.sound_selector.set_model(self.sound_model)

        def on_guilds_received(payload: dict):
            if payload.get("evt") == "ERROR":
                logger.warning(f"SoundboardAction: GET_GUILDS failed: {payload.get('data', {})}")
            else:
                data = payload.get("data") or {}
                if isinstance(data, dict):
                    guilds = data.get("guilds", [])
                    if isinstance(guilds, list):
                        self._parse_guilds(guilds)

            def on_sounds_received(sounds_payload: dict):
                def update_ui():
                    if not hasattr(self, "sound_selector") or self.sound_selector is None:
                        self._loading_sounds = False
                        return

                    try:
                        if sounds_payload.get("evt") == "ERROR":
                            logger.warning(f"SoundboardAction: GET_SOUNDBOARD_SOUNDS failed: {sounds_payload.get('data', {})}")
                            self.rpc_supported = False
                            self._show_sounds_message("Soundboard unavailable")
                            return

                        data = sounds_payload.get("data")
                        if isinstance(data, dict) and data.get("code") and data.get("message"):
                            logger.warning(f"SoundboardAction: GET_SOUNDBOARD_SOUNDS returned error-like payload: {data}")
                            self._show_sounds_message("Soundboard unavailable")
                            return

                        sounds = self._extract_sounds_array(sounds_payload)
                        self._parse_sounds(sounds)

                        if not self._has_loaded_sounds():
                            logger.info("SoundboardAction: No available sounds returned")
                            self._show_sounds_message("No sounds available")
                            return

                        self._render_sounds()
                        self.update_labels()
                        self.update_sound_icon()
                    finally:
                        self._loading_sounds = False

                GLib.idle_add(update_ui)

            if client.get_soundboard_sounds(callback=on_sounds_received) is None:
                def on_send_failed():
                    self._loading_sounds = False
                    self._show_sounds_message("Soundboard unavailable")

                GLib.idle_add(on_send_failed)

        if client.get_guilds(on_guilds_received) is None:
            self._loading_sounds = False
            self._show_sounds_message("Soundboard unavailable")

    def on_sound_changed(self, combo, *args):
        if getattr(self, "_loading_sounds", False):
            return

        selected_index = combo.get_selected()
        if 0 <= selected_index < len(self.sounds_map):
            sound_id, sound_name = self.sounds_map[selected_index]
            if not sound_id and not self._has_loaded_sounds():
                # Service message row (disconnected/error/empty), do not touch settings.
                return
            settings = self.get_settings() or {}
            if not sound_id:
                settings["sound_id"] = ""
                settings["sound_name"] = ""
            else:
                settings["sound_id"] = sound_id
                settings["sound_name"] = sound_name
                sound_meta = self.sounds_meta.get(sound_id, {})
                guild_id = str(sound_meta.get("guild_id") or "0").strip() or "0"
                settings["guild_id"] = guild_id
                settings["guild_name"] = self._guild_display_name(guild_id)
            self.set_settings(settings)
            self.update_labels()
            self.update_sound_icon()
