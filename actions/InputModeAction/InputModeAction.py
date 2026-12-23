# Import StreamController modules
from src.backend.PluginManager.ActionBase import ActionBase
from src.backend.DeckManagement.DeckController import DeckController
from src.backend.PageManagement.Page import Page
from src.backend.PluginManager.PluginBase import PluginBase

# Import python & gtk modules
import os
from typing import Dict, Any, Optional
from loguru import logger
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib

class InputModeAction(ActionBase):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.current_mode = "PUSH_TO_TALK"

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
                    if apm.get_label_control_index(2) is None or not self.get_is_multi_action():
                        if apm.get_label_control_index(2) != own_index:
                            apm.set_label_control_index(2, own_index, reload_pages=False, reload_self=False)
        except Exception as e:
            logger.error(f"InputModeAction: Error setting image control: {e}")

        # Register callbacks and event handlers
        client = self.plugin_base.lolka_client
        client.register_connection_callback(self.on_connection_change)
        client.register_event_handler("VOICE_SETTINGS_UPDATE", self.on_voice_settings_update)

        self.on_connection_change(client.connected and client.authenticated)

    def on_connection_change(self, is_connected: bool):
        if not is_connected:
            logger.info(f"InputModeAction: Lolka X disconnected. Setting disconnected media for mode {self.current_mode}.")
            if self.current_mode == "VOICE_ACTIVITY":
                media_path = os.path.join(self.plugin_base.PATH, "assets", "input_voice_activity_disconnected.png")
            else:
                media_path = os.path.join(self.plugin_base.PATH, "assets", "input_push_to_talk_disconnected.png")

            if os.path.exists(media_path):
                GLib.idle_add(lambda: self.set_media(media_path=media_path, size=1.0))
            self.set_bottom_label("Disconnected", font_size=12)
        else:
            logger.info("InputModeAction: Lolka X connected & authenticated. Fetching voice settings...")
            self.plugin_base.lolka_client.get_voice_settings(self.on_voice_settings)
            self.plugin_base.lolka_client.subscribe("VOICE_SETTINGS_UPDATE")

    def on_voice_settings_update(self, data: dict):
        self._apply_voice_settings(data)

    def on_voice_settings(self, payload: dict):
        if not isinstance(payload, dict):
            return
        if payload.get("evt") == "ERROR":
            logger.warning(f"InputModeAction: GET_VOICE_SETTINGS failed: {payload.get('data')}")
            return
        self._apply_voice_settings(payload.get("data"))

    def _apply_voice_settings(self, data) -> None:
        if not isinstance(data, dict):
            return
        mode_data = data.get("mode") or {}
        if not isinstance(mode_data, dict):
            return
        mode_type = mode_data.get("type", "PUSH_TO_TALK")
        self.update_mode_state(mode_type)

    def update_mode_state(self, mode_type: str):
        self.current_mode = mode_type
        is_connected = self.plugin_base.lolka_client.connected and self.plugin_base.lolka_client.authenticated

        if not is_connected:
            self.set_bottom_label("Disconnected", font_size=12)
            return

        if mode_type == "VOICE_ACTIVITY":
            label_text = "Voice Activity"
            media_path = os.path.join(self.plugin_base.PATH, "assets", "input_voice_activity.png")
        else:
            label_text = "Push To Talk"
            media_path = os.path.join(self.plugin_base.PATH, "assets", "input_push_to_talk.png")

        if os.path.exists(media_path):
            GLib.idle_add(lambda: self.set_media(media_path=media_path, size=1.0))

        self.set_bottom_label(label_text, font_size=12)

    def on_key_down(self) -> None:
        if not self.plugin_base.lolka_client.connected or not self.plugin_base.lolka_client.authenticated:
            logger.warning("InputModeAction: Lolka X client not connected.")
            return

        new_mode = "VOICE_ACTIVITY" if self.current_mode == "PUSH_TO_TALK" else "PUSH_TO_TALK"
        logger.info(f"InputModeAction: Changing Lolka X voice input setting to {new_mode}")
        self.plugin_base.lolka_client.set_voice_input_mode(new_mode)

    def on_key_up(self) -> None:
        pass

    def get_config_rows(self) -> list:
        row = Adw.ActionRow(
            title="Lolka X Input Mode Action",
            subtitle="Press key to toggle Lolka X voice input setting between Push to Talk and Voice Activity."
        )
        return [row]
