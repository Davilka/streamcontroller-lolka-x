# Changelog

## 1.0.0 — 2026-12-23

Первый выпуск: порт DiscordSC на Lolka X.

- `lolka_client.py`: транспорт Discord IPC (`<II`-фрейминг), поиск сокета Lolka X среди `discord-ipc-0..9`,
  авторизация через reserved app `client_id=1001` (`AUTHORIZE` → `AUTHENTICATE`), Flatpak-мост через `flatpak-spawn`,
  реконнект, подписки и 16 команд (`GET/SET_VOICE_SETTINGS`, `PUSH_TO_TALK`, `SELECT_*`, `GET_GUILDS/CHANNELS`,
  `GET_SELECTED_VOICE_CHANNEL`, `GET_SOUNDBOARD_SOUNDS/PLAY_SOUNDBOARD_SOUND`, `SET_USER_VOICE_SETTINGS`).
- 10 действий: Mute, Deafen, Input Mode, Push to Talk, Text Channel, Voice Channel, Soundboard, Server Status,
  Notifications, Call Mixer.
- Ограничения Lolka X RPC: Notifications — `Unavailable` (нет событий уведомлений), Server Status без счётчика
  непрочитанных (онлайн по голосовым каналам).
