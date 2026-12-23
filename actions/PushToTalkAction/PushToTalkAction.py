# Import StreamController modules
from src.backend.PluginManager.ActionBase import ActionBase
from src.backend.DeckManagement.DeckController import DeckController
from src.backend.PageManagement.Page import Page
from src.backend.PluginManager.PluginBase import PluginBase

# Import python & gtk modules
import os
from loguru import logger
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib

class PushToTalkAction(ActionBase):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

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
            logger.error(f"PushToTalkAction: Error setting image control: {e}")

        # Register connection callbacks
        self.plugin_base.lolka_client.register_connection_callback(self.on_connection_change)
        self.on_connection_change(self.plugin_base.lolka_client.connected and self.plugin_base.lolka_client.authenticated)

    def on_connection_change(self, is_connected: bool):
        if not is_connected:
            media_path = os.path.join(self.plugin_base.PATH, "assets", "push_to_talk_disconnected.png")
            if os.path.exists(media_path):
                GLib.idle_add(lambda: self.set_media(media_path=media_path, size=1.0))
            self.set_bottom_label("Disconnected", font_size=12)
        else:
            self._show_icon("push_to_talk.png")
            self.set_bottom_label("Push To Talk", font_size=12)
            # Ensure mic is muted (PTT inactive) initially in PTT mode
            self.plugin_base.lolka_client.push_to_talk(False, callback=self._on_initial_ptt_result)

    def _show_icon(self, asset_name: str) -> None:
        media_path = os.path.join(self.plugin_base.PATH, "assets", asset_name)
        if os.path.exists(media_path):
            GLib.idle_add(lambda: self.set_media(media_path=media_path, size=1.0))

    def _on_initial_ptt_result(self, payload: dict):
        if isinstance(payload, dict) and payload.get("evt") == "ERROR":
            logger.warning(f"PushToTalkAction: PUSH_TO_TALK(False) on connect failed: {payload.get('data')}")

    def _on_key_down_result(self, payload: dict):
        if isinstance(payload, dict) and payload.get("evt") == "ERROR":
            logger.warning(f"PushToTalkAction: PUSH_TO_TALK(True) failed: {payload.get('data')}")
            # Restore idle icon since push-to-talk was not activated
            self._show_icon("push_to_talk.png")
            self.set_bottom_label("Push To Talk", font_size=12)

    def _on_key_up_result(self, payload: dict):
        if isinstance(payload, dict) and payload.get("evt") == "ERROR":
            logger.warning(f"PushToTalkAction: PUSH_TO_TALK(False) failed: {payload.get('data')}")
            # Restore talking icon since push-to-talk may still be active
            self._show_icon("push_to_talk_talking.png")
            self.set_bottom_label("Push To Talk", font_size=12)

    def on_key_down(self) -> None:
        if not self.plugin_base.lolka_client.connected or not self.plugin_base.lolka_client.authenticated:
            logger.warning("PushToTalkAction: Lolka X client not connected or authenticated.")
            return

        logger.info("PushToTalkAction: Key held down -> Activating push to talk")
        
        # Display green talking icon while speaking
        self._show_icon("push_to_talk_talking.png")

        # Activate push-to-talk while button is held down
        self.plugin_base.lolka_client.push_to_talk(True, callback=self._on_key_down_result)
        self.set_bottom_label("Push To Talk", font_size=12)

    def on_key_up(self) -> None:
        if not self.plugin_base.lolka_client.connected or not self.plugin_base.lolka_client.authenticated:
            return

        logger.info("PushToTalkAction: Key released -> Deactivating push to talk")
        
        # Restore blue idle PTT icon
        self._show_icon("push_to_talk.png")

        # Deactivate push-to-talk when button is released
        self.plugin_base.lolka_client.push_to_talk(False, callback=self._on_key_up_result)
        self.set_bottom_label("Push To Talk", font_size=12)

    def get_config_rows(self) -> list:
        row = Adw.ActionRow(
            title="Lolka X Push to Talk Action",
            subtitle="Mutes mic by default. Hold button down to unmute mic and speak."
        )
        return [row]
