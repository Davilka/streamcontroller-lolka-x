# Import StreamController modules
from src.backend.PluginManager.PluginBase import PluginBase
from src.backend.PluginManager.ActionHolder import ActionHolder
from src.backend.PluginManager.ActionInputSupport import ActionInputSupport
from src.backend.DeckManagement.InputIdentifier import Input

# Import python & gtk modules
import os
import json
import gi
from loguru import logger
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib

# Import local modules
from .lolka_client import LolkaIPCClient
from .actions.MuteAction.MuteAction import MuteAction
from .actions.DeafenAction.DeafenAction import DeafenAction
from .actions.TextChannelAction.TextChannelAction import TextChannelAction
from .actions.VoiceChannelAction.VoiceChannelAction import VoiceChannelAction
from .actions.PushToTalkAction.PushToTalkAction import PushToTalkAction
from .actions.NotificationAction.NotificationAction import NotificationAction
from .actions.ServerStatusAction.ServerStatusAction import ServerStatusAction
from .actions.InputModeAction.InputModeAction import InputModeAction
from .actions.SoundboardAction.SoundboardAction import SoundboardAction
from .actions.CallMixerAction.CallMixerAction import CallMixerAction


class LolkaXPlugin(PluginBase):
    def __init__(self):
        super().__init__()

        self.guild_icons_map = {}
        self._settings_group = None
        self._status_row = None
        self._connected = False

        # Local RPC client (Lolka X reserved app "Stream Deck", client_id 1001)
        self.lolka_client = LolkaIPCClient(client_id="1001")
        self.lolka_client.register_connection_callback(self._on_connection_change)
        self.lolka_client.start()

        # Register actions
        self.mute_action_holder = ActionHolder(
            plugin_base=self,
            action_core=MuteAction,
            action_id_suffix="MuteAction",
            action_name="Lolka X Mute",
            icon=Gtk.Image(file=os.path.join(self.PATH, "assets", "action-mute.png")),
            action_support={
                Input.Key: ActionInputSupport.SUPPORTED,
                Input.Dial: ActionInputSupport.UNTESTED,
                Input.Touchscreen: ActionInputSupport.UNTESTED
            }
        )
        self.add_action_holder(self.mute_action_holder)

        self.deafen_action_holder = ActionHolder(
            plugin_base=self,
            action_core=DeafenAction,
            action_id_suffix="DeafenAction",
            action_name="Lolka X Deafen",
            icon=Gtk.Image(file=os.path.join(self.PATH, "assets", "action-deafen.png")),
            action_support={
                Input.Key: ActionInputSupport.SUPPORTED,
                Input.Dial: ActionInputSupport.UNTESTED,
                Input.Touchscreen: ActionInputSupport.UNTESTED
            }
        )
        self.add_action_holder(self.deafen_action_holder)

        self.text_channel_action_holder = ActionHolder(
            plugin_base=self,
            action_core=TextChannelAction,
            action_id_suffix="TextChannelAction",
            action_name="Lolka X Text Channel",
            icon=Gtk.Image(file=os.path.join(self.PATH, "assets", "action-text-channel.png")),
            action_support={
                Input.Key: ActionInputSupport.SUPPORTED,
                Input.Dial: ActionInputSupport.UNTESTED,
                Input.Touchscreen: ActionInputSupport.UNTESTED
            }
        )
        self.add_action_holder(self.text_channel_action_holder)

        self.voice_channel_action_holder = ActionHolder(
            plugin_base=self,
            action_core=VoiceChannelAction,
            action_id_suffix="VoiceChannelAction",
            action_name="Lolka X Voice Channel",
            icon=Gtk.Image(file=os.path.join(self.PATH, "assets", "action-voice-channel.png")),
            action_support={
                Input.Key: ActionInputSupport.SUPPORTED,
                Input.Dial: ActionInputSupport.UNTESTED,
                Input.Touchscreen: ActionInputSupport.UNTESTED
            }
        )
        self.add_action_holder(self.voice_channel_action_holder)

        self.push_to_talk_action_holder = ActionHolder(
            plugin_base=self,
            action_core=PushToTalkAction,
            action_id_suffix="PushToTalkAction",
            action_name="Lolka X Push to Talk",
            icon=Gtk.Image(file=os.path.join(self.PATH, "assets", "action-push-to-talk.png")),
            action_support={
                Input.Key: ActionInputSupport.SUPPORTED,
                Input.Dial: ActionInputSupport.UNTESTED,
                Input.Touchscreen: ActionInputSupport.UNTESTED
            }
        )
        self.add_action_holder(self.push_to_talk_action_holder)

        self.notification_action_holder = ActionHolder(
            plugin_base=self,
            action_core=NotificationAction,
            action_id_suffix="NotificationAction",
            action_name="Lolka X Notifications",
            icon=Gtk.Image(file=os.path.join(self.PATH, "assets", "action-notification.png")),
            action_support={
                Input.Key: ActionInputSupport.SUPPORTED,
                Input.Dial: ActionInputSupport.UNTESTED,
                Input.Touchscreen: ActionInputSupport.UNTESTED
            }
        )
        self.add_action_holder(self.notification_action_holder)

        self.server_status_action_holder = ActionHolder(
            plugin_base=self,
            action_core=ServerStatusAction,
            action_id_suffix="ServerStatusAction",
            action_name="Lolka X Server Status",
            icon=Gtk.Image(file=os.path.join(self.PATH, "assets", "action-server-status.png")),
            action_support={
                Input.Key: ActionInputSupport.SUPPORTED,
                Input.Dial: ActionInputSupport.UNTESTED,
                Input.Touchscreen: ActionInputSupport.UNTESTED
            }
        )
        self.add_action_holder(self.server_status_action_holder)

        self.input_mode_action_holder = ActionHolder(
            plugin_base=self,
            action_core=InputModeAction,
            action_id_suffix="InputModeAction",
            action_name="Lolka X Input Mode",
            icon=Gtk.Image(file=os.path.join(self.PATH, "assets", "action-input-mode.png")),
            action_support={
                Input.Key: ActionInputSupport.SUPPORTED,
                Input.Dial: ActionInputSupport.UNTESTED,
                Input.Touchscreen: ActionInputSupport.UNTESTED
            }
        )
        self.add_action_holder(self.input_mode_action_holder)

        self.soundboard_action_holder = ActionHolder(
            plugin_base=self,
            action_core=SoundboardAction,
            action_id_suffix="SoundboardAction",
            action_name="Lolka X Soundboard",
            icon=Gtk.Image(file=os.path.join(self.PATH, "assets", "action-soundboard.png")),
            action_support={
                Input.Key: ActionInputSupport.SUPPORTED,
                Input.Dial: ActionInputSupport.UNTESTED,
                Input.Touchscreen: ActionInputSupport.UNTESTED
            }
        )
        self.add_action_holder(self.soundboard_action_holder)

        self.call_mixer_action_holder = ActionHolder(
            plugin_base=self,
            action_core=CallMixerAction,
            action_id_suffix="CallMixerAction",
            action_name="Lolka X Call Mixer",
            icon=Gtk.Image(file=os.path.join(self.PATH, "assets", "action-call-mixer.png")),
            action_support={
                Input.Key: ActionInputSupport.SUPPORTED,
                Input.Dial: ActionInputSupport.SUPPORTED,
                Input.Touchscreen: ActionInputSupport.SUPPORTED
            }
        )
        self.add_action_holder(self.call_mixer_action_holder)

        # Load manifest version dynamically
        plugin_ver = "1.0.0"
        try:
            manifest_path = os.path.join(self.PATH, "manifest.json")
            if os.path.exists(manifest_path):
                with open(manifest_path, "r", encoding="utf-8") as f:
                    manifest = json.load(f)
                    plugin_ver = manifest.get("version", plugin_ver)
        except Exception as e:
            logger.error(f"Error loading manifest version: {e}")

        # Register plugin
        self.register(
            plugin_name="Lolka X",
            github_repo="https://github.com/Davilka/streamcontroller-lolka-x",
            plugin_version=plugin_ver,
            app_version="1.5.0-beta.16"
        )

    def _on_connection_change(self, is_connected: bool):
        self._connected = bool(is_connected)
        if self._status_row is not None:
            GLib.idle_add(self._update_status_row, self._connected)

    def _update_status_row(self, is_connected: bool) -> bool:
        if self._status_row is not None:
            try:
                self._status_row.set_subtitle("Connected" if is_connected else "Disconnected")
            except Exception as e:
                logger.debug(f"Lolka X: could not update status row: {e}")
        return False

    def get_settings_area(self):
        if self._settings_group is not None:
            return self._settings_group

        group = Adw.PreferencesGroup(title="Lolka X")

        self._status_row = Adw.ActionRow(
            title="Status",
            subtitle="Connected" if self._connected else "Disconnected"
        )
        group.add(self._status_row)

        info_row = Adw.ActionRow(
            title="Connection",
            subtitle="Connects automatically to the running Lolka X client through its local RPC "
                     "(client_id 1001, Stream Deck app). No tokens required."
        )
        try:
            info_row.set_subtitle_lines(3)
        except Exception:
            pass
        group.add(info_row)

        self._settings_group = group
        return group

    def on_close(self):
        """Cleanup client threads on exit"""
        logger.info("Stopping Lolka X client background thread...")
        try:
            self.lolka_client.stop()
        except Exception as e:
            logger.error(f"Error stopping Lolka X client: {e}")

    def on_uninstall(self):
        try:
            self.lolka_client.stop()
        except Exception as e:
            logger.error(f"Error stopping Lolka X client: {e}")
        try:
            super().on_uninstall()
        except Exception as e:
            logger.error(f"Error in PluginBase.on_uninstall: {e}")

    def get_selector_icon(self) -> Gtk.Widget:
        icon_path = os.path.join(self.PATH, "assets", "icon.png")
        return Gtk.Image(file=icon_path)
