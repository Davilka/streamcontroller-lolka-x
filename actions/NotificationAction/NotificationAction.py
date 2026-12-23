# Import StreamController modules
from src.backend.PluginManager.ActionBase import ActionBase

# Import python & gtk modules
import os
import subprocess
from loguru import logger
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib

class NotificationAction(ActionBase):
    # Lolka X RPC does not expose NOTIFICATION_CREATE / MESSAGE_CREATE (ERROR 4006).
    # The action stays registered for UI parity: it shows the Lolka X notification icon
    # with an explanatory label and opens lolka:// on tap.
    has_configuration = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.is_connected = False

        self.base_icon_path = os.path.join(self.plugin_base.PATH, "assets", "notifications_base.png")
        self.disconnected_icon_path = os.path.join(self.plugin_base.PATH, "assets", "notification_disconnected.png")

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
            logger.error(f"NotificationAction: Error setting image/label control: {e}")

        client = self.plugin_base.lolka_client
        client.register_connection_callback(self.on_connection_change)

        self.is_connected = bool(client.connected and client.authenticated)
        self.on_connection_change(self.is_connected)

    def on_connection_change(self, is_connected: bool):
        self.is_connected = bool(is_connected)
        if self.is_connected:
            logger.info("NotificationAction: Lolka X connected & authenticated.")
        else:
            logger.info("NotificationAction: Lolka X disconnected.")
        GLib.idle_add(self.update_display)

    def update_display(self):
        if self.is_connected:
            if os.path.exists(self.base_icon_path):
                self.set_media(media_path=self.base_icon_path, size=1.0)
            self.set_bottom_label("Unavailable", font_size=12)
        else:
            media_path = self.disconnected_icon_path
            if not os.path.exists(media_path):
                media_path = self.base_icon_path
            if os.path.exists(media_path):
                self.set_media(media_path=media_path, size=1.0)
            self.set_bottom_label("Disconnected", font_size=12)
        return False

    def on_key_down(self) -> None:
        logger.info("NotificationAction: Opening Lolka X")
        try:
            subprocess.Popen(["xdg-open", "lolka://"])
        except Exception as e:
            logger.error(f"NotificationAction launch error: {e}")

    def on_key_up(self) -> None:
        pass

    def get_config_rows(self) -> list:
        row = Adw.ActionRow(
            title="Lolka X Notifications",
            subtitle="Lolka X RPC does not provide notifications. Press to open Lolka X."
        )
        return [row]

    def on_remove(self) -> None:
        pass

    def on_disconnect(self) -> None:
        pass

    def on_removed_from_cache(self) -> None:
        pass
