# Lolka X plugin — внутренний контракт (для кодеров)

Плагин — порт `DiscordSC` (oparada1988, GPLv3) на локальный RPC Lolka X. Код эталона уже скопирован в репозиторий
`/home/deck/streamcontroller-lolka-x` (файлы `lolka_client.py`, `main.py`, `actions/<Name>Action/<Name>Action.py`,
ассеты в `assets/`). Задача каждого кодера — адаптировать свои файлы, не меняя чужие.

## 1. Транспорт и авторизация Lolka X (проверено на живом клиенте 2.0.76)

- Unix-сокет Discord IPC: `$XDG_RUNTIME_DIR/discord-ipc-N` (у нас Lolka слушает `discord-ipc-1`, настоящий Discord — `discord-ipc-0`).
  Перебирать N=0..9 и выбирать тот, где handshake с `client_id:"1001"` отвечает `cmd:"DISPATCH", evt:"READY"`
  с `data.lolka.app == "Lolka X"` (настоящий Discord на `client_id 1001` ответит иначе/ошибкой).
- Фрейм: `struct.pack("<II", opcode, len(json_bytes)) + json_bytes`; opcode 0 = handshake, 1 = frame, 2 = close.
- Handshake: `{"v": 1, "client_id": "1001"}` (`"1001"` — reserved app «Stream Deck», без consent-модалки; `"1002"` — «Stream Dock»).
  В ответ приходит `DISPATCH/READY` с `data.user`, `data.config` (`cdn_host: "cdn.lolka.app"`, `api_endpoint: "//lolka.app/api"`),
  `data.lolka` (`app`, `version`, `commands`, `events`).
- `AUTHORIZE`: `{"cmd":"AUTHORIZE","nonce":...,"args":{"client_id":"1001","scopes":["rpc","rpc.voice.read","rpc.voice.write"],"response_type":"code"}}`
  → `data.code` (строка, TTL 60 c). `response_type` обязателен и равен `"code"`.
- `AUTHENTICATE`: `{"cmd":"AUTHENTICATE","nonce":...,"args":{"access_token": <data.code из AUTHORIZE>}}`
  → `data {access_token, application, expires, scopes, user}`. Только после этого доступны control-команды
  (иначе `ERROR 4006 "Not authenticated or invalid scope"`).
  Итог: `connected` = сокет + READY; `authenticated` = успешный AUTHENTICATE; наружу отдаём `connected and authenticated`.

## 2. Команды (args / ответ)

| Команда | args | Ответ `data` / события |
|---|---|---|
| `GET_VOICE_SETTINGS` | `{}` | объект: `mute`, `deaf`, `mode{type:"PUSH_TO_TALK"\|"VOICE_ACTIVITY", auto_threshold, threshold, delay, shortcut}`, `input{device_id, volume, available_devices}`, `output{...}`, `automatic_gain_control`, `echo_cancellation`, `noise_suppression`, `qos`, `silence_warning`, `lolka{voice_mode:"always_on"\|"ptt"\|"voice_activation", input_volume_max, output_volume_max, mic_permission}` |
| `SET_VOICE_SETTINGS` | подмножество тех же ключей: `mute`(bool), `deaf`(bool), `input{...}`, `output{...}`, `mode{type,auto_threshold,threshold,delay,shortcut}`, булевы, `lolka{voice_mode}` | ответ-объект настроек + DISPATCH `VOICE_SETTINGS_UPDATE` (тот же объект) |
| `PUSH_TO_TALK` | `{active: bool}` | `data`; ничего не меняет в постоянных настройках |
| `SELECT_VOICE_CHANNEL` | `{channel_id: str, timeout?, force?, navigate?}` | событие `VOICE_CHANNEL_SELECT` |
| `GET_SELECTED_VOICE_CHANNEL` | `{}` | объект канала (`id`, `guild_id`, `name`, `type`, `voice_states:[{mute, nick, pan{left,right}, user{id,username,global_name,avatar,bot}, voice_state{deaf,mute,self_deaf,self_mute,suppress}, volume}]`) или `null` |
| `SELECT_TEXT_CHANNEL` | `{channel_id: str}` | `data` |
| `GET_GUILDS` | `{}` | `data.guilds: [{id, name, icon_url}]` (`icon_url` уже готовый URL или null) |
| `GET_CHANNELS` | `{guild_id: str}` | `data.channels: [{id, name, parent_id, position, type}]`; типы: 0 текст, 2 голос, 4 категория. **Нет** `voice_states`, `unread_count`, `mention_count`, `unread` |
| `GET_CHANNEL` | `{channel_id: str}` | полный объект канала с `voice_states` |
| `GET_SOUNDBOARD_SOUNDS` | `{}` (без `guild_id`!) | `data` — плоский массив `[{available, emoji_id, emoji_name, guild_id ("0" = дефолтный), name, sound_id, user_id, volume}]` |
| `PLAY_SOUNDBOARD_SOUND` | `{guild_id: str, sound_id: str}` | `data` |
| `SET_USER_VOICE_SETTINGS` | `{user_id: str, volume?: 0..200, mute?: bool, pan?: {left, right}}` | событие `VOICE_STATE_UPDATE` |

Ошибки: `payload = {"cmd": ..., "evt": "ERROR", "nonce": ..., "data": {"code": ..., "message": ...}}`.
Известные коды: 4000 invalid payload, 4001/4002 invalid command, 4003 invalid guild/channel id, 4006 not authenticated/scope, 4009 invalid token.

## 3. События (`SUBSCRIBE`)

Формат подписки: `{"cmd":"SUBSCRIBE","nonce":...,"evt":"<EVENT>"}`; для канальных событий добавлять `"args":{"channel_id":"<id>"}`.
`UNSUBSCRIBE` — аналогично.

| Событие | args | payload (DISPATCH `data`) |
|---|---|---|
| `VOICE_SETTINGS_UPDATE` | — | полный объект настроек, как `GET_VOICE_SETTINGS` |
| `VOICE_CHANNEL_SELECT` | — | объект канала или `null`; **брать `data.id` или `data.channel_id`** (на случай иной формы) |
| `VOICE_CONNECTION_STATUS` | — | `{status: "VOICE_CONNECTED"\|"VOICE_CONNECTING"\|"VOICE_DISCONNECTED"}` (защищённо) |
| `VOICE_STATE_CREATE/UPDATE/DELETE` | `{channel_id}` | элемент `voice_states` (`{user, voice_state, volume, mute, nick, pan}`) + возможно `channel_id`/`guild_id`; извлекать защищённо |
| `SPEAKING_START` / `SPEAKING_STOP` | `{channel_id}` | `{user_id}` или `{id}`; событие уже говорит «говорит/перестал» |
| `VIDEO_STATE_UPDATE`, `SCREENSHARE_STATE_UPDATE` | — | не используются действиями |
| `lolka.USER_STATUS_UPDATE` | — | не используется действиями |

**Недоступны принципиально** (ERROR 4006, маска 0): `NOTIFICATION_CREATE`, `MESSAGE_CREATE`.

## 4. API клиента `lolka_client.py` (класс `LolkaIPCClient`; имя на `plugin_base` — `lolka_client`)

Повторяет публичный API `DiscordIPCClient`, чтобы действия портировались минимально:
- поля: `connected: bool`, `authenticated: bool`, `user_data: dict`, `client_id: str = "1001"`, `run_in_flatpak: bool` (не нужен)
- `start()`, `stop()`
- `register_connection_callback(cb)` → `cb(bool)`, bool = `connected and authenticated` (вызывать через `GLib.idle_add`)
- `register_event_handler(evt, handler)` → `handler(data)`; `subscribe(evt, args=None, callback=None)`, `unsubscribe(evt, args=None, callback=None)`
- `get_voice_settings(cb)`
- `set_voice_settings(mute=None, deaf=None, mode_type=None, callback=None)` → `SET_VOICE_SETTINGS` с `{mute?, deaf?, mode:{type}}`
- `set_voice_input_mode(mode_type, callback=None)`
- `push_to_talk(active: bool, callback=None)` → `PUSH_TO_TALK {"active": active}`
- `select_voice_channel(channel_id=None, force=True, callback=None)` → `SELECT_VOICE_CHANNEL {"channel_id": channel_id, "force": force}` (None передавать как null — как это примет Lolka, см. ниже)
- `get_selected_voice_channel(cb)`; `select_text_channel(channel_id, callback=None)`
- `get_guilds(cb)`; `get_channels(guild_id, cb)`; `get_channel(channel_id, cb)`
- `get_soundboard_sounds(callback=None)` → `GET_SOUNDBOARD_SOUNDS {}` (ответ — список, не словарь!)
- `play_soundboard_sound(sound_id, guild_id="0", callback=None)` → `{"guild_id": str(guild_id), "sound_id": str(sound_id)}` (`guild_id "0"` для дефолтных звуков)
- `set_user_voice_settings(user_id, volume=None, mute=None, pan=None, callback=None)` → кламп `volume` 0..200
- callback любого `send_command` получает **весь payload** `{"cmd","data","evt","nonce"}`; для успеха `evt` отсутствует/`None`, данные в `payload["data"]`; ошибка — `payload["evt"] == "ERROR"`, `payload["data"] = {"code","message"}`.
- Хелперы (модульные функции в `lolka_client.py`, единая точка правки):
  - `build_channel_url(guild_id, channel_id)` → `"lolka://servers/{guild_id}/channels/{channel_id}"` (если guild_id задан) иначе `"lolka://me/channels/{channel_id}"` (DM);
  - `build_dm_url(channel_id)` → `"lolka://me/channels/{channel_id}"`; без channel_id → `"lolka://"`;
  - `build_server_url(guild_id)` → `"lolka://servers/{guild_id}"`;
  - `avatar_url(user: dict)` → если `user.get("avatar")` — `https://cdn.lolka.app/system/avatars/{avatar}.jpg?2`, иначе `""` (пусто → рисовать заглушку без аватара);
  - `guild_icon_url(guild)` → `guild.get("icon_url") or ""`.

Жизненный цикл клиента: фоновый поток; при подключении — handshake → ждать `READY` → `AUTHORIZE` → `AUTHENTICATE` → `authenticated=True` → `_notify_connection_change()`;
затем автоматически подписаться на `VOICE_SETTINGS_UPDATE`? Нет — подписываются действия (как в эталоне).
Реконнект с backoff (1 c, после 30 неудач 5 c). При обрыве — `connected=authenticated=False`, `callbacks.clear()`, notify.
`AUTHORIZE` и авторизация — внутри клиента (в эталоне этим занимался UI через OAuth; в Lolka кнопка/токены не нужны).
`stop()` — корректно закрыть сокет, остановить поток.

## 5. Адаптация действий (решения)

Правила общие:
- Везде `self.plugin_base.discord_client` → `self.plugin_base.lolka_client`.
- Тексты/подписи: `"Discord"` → `"Lolka X"`; `"Disconnected"` оставить как есть.
- Плагин больше не требует client_id/secret/OAuth — настройки плагина см. `main.py` (его делает кодер №1).
- `assets/cache/...` — как в эталоне (каталоги создавать при необходимости).
- Стиль/структура/права на иконки-подписи (`action_permission_manager`) — сохранить как в эталоне.
- Никаких новых внешних зависимостей (PIL, requests уже используются эталоном; PIL — `from PIL import Image, ImageDraw, ImageFont`).
- Кодировка `utf-8`, отступы 4 пробела. Python 3.13.
- Синтаксис проверять `python3 -m py_compile` своих файлов. Не запускать StreamController.

Специфика по действиям:
1. **MuteAction, DeafenAction** — без изменений логики (`GET_VOICE_SETTINGS` + `SUBSCRIBE VOICE_SETTINGS_UPDATE`, `set_voice_settings(mute/deaf=...)`). Поля `mute`/`deaf` top-level — совпадают.
2. **InputModeAction** — режим: `data["mode"]["type"]` (`PUSH_TO_TALK` / `VOICE_ACTIVITY`) — совпадает. `set_voice_input_mode`.
3. **PushToTalkAction** — как в эталоне, но вместо `set_voice_settings(mute=...)` использовать `self.plugin_base.lolka_client.push_to_talk(True/False)`. При online: `push_to_talk(False)` (эквивалент mute=True эталона). key down: иконка `push_to_talk_talking.png` + `push_to_talk(True)`; key up: `push_to_talk.png` + `push_to_talk(False)`. Подписку на `VOICE_SETTINGS_UPDATE` не добавлять.
4. **TextChannelAction** — `GET_GUILDS`, `GET_CHANNELS` (фильтр типов `0`; `5` в Lolka нет), `SELECT_TEXT_CHANNEL`. Настройки/подписи как в эталоне. Иконка сервера — по `icon_url` из `GET_GUILDS` (см. `guild_icon_url`).
5. **VoiceChannelAction** — `GET_GUILDS`, `GET_CHANNELS` (типы `2`; `13` в Lolka нет), `GET_SELECTED_VOICE_CHANNEL` (ответ — объект канала или null), `SUBSCRIPTION VOICE_CHANNEL_SELECT` (payload: брать `data.id` или `data.channel_id`; `None` → вышел), toggle join/leave: если текущий == выбранному → `select_voice_channel(None)`; иначе `select_voice_channel(channel_id, force=True)`. В Lolka `SELECT_VOICE_CHANNEL` требует строковый `channel_id`; если `None` вернёт ERROR — выставить label как есть (не падать), но передавать `None` как null.
6. **SoundboardAction** — `GET_SOUNDBOARD_SOUNDS` теперь без `guild_id` и возвращает плоский список. Настройки: `sound_id`, `sound_name`, `guild_id`, `guild_name` (у звука `guild_id:"0"` — дефолтный, имя guild можно показать как `"Default"`/`"Lolka X"`). Фильтровать `available != False`; сортировка по имени. На тап: `GET_SELECTED_VOICE_CHANNEL` (нужен не-null `id`) → `PLAY_SOUNDBOARD_SOUND {guild_id: <guild_id звука>, sound_id}` (не передавать `channel_id`). Ошибки: `"Join Voice First"`, `"Play Failed"`; `RPC Unsupported` можно оставить по тексту ошибки. Иконка: `emoji_name` (юникод) — twemoji как в эталоне; `emoji_id` — если нет известного URL, оставить `soundboard.png` (не ломать). В config: Combo «Sound» (список всех доступных звуков; можно с префиксом сервера), без Combo «Server» (или один список — на усмотрение кодера, главное работоспособность).
7. **NotificationAction** — `NOTIFICATION_CREATE`/`MESSAGE_CREATE` в Lolka недоступны. Действие оставить зарегистрированным (паритет UI): иконка `notifications_base.png`, нижняя подпись `"Unavailable"` (или `"Lolka X"`), на тап — открыть `lolka://` (`xdg-open`), hold — ничего. Без подписок на недоступные события (иначе лог ошибок), без обращения к несуществующим данным. Код рендера/персиста можно удалить; файл должен быть компактным и не падать.
8. **ServerStatusAction** — `GET_GUILDS`; счётчики непрочитанных недоступны (`GET_CHANNELS` без unread/mention) → не показывать pill непрочитанных; «online» считать как сумму `len(voice_states)` по голосовым каналам сервера (тип 2): `GET_CHANNELS` → для каждого voice-канала `GET_CHANNEL` (можно параллельно/последовательно, кэш, дебаунс на `VOICE_STATE_*`/`VOICE_CHANNEL_SELECT`; на больших серверах ограничить, напр. не более 20 каналов); отображать бейдж (`user_count_badge.png`/`..._over_100`/`..._over_1000` по порогам как в эталоне) и иконку сервера (кэш `assets/cache/guild_icons/{guild_id}.png`, скачивание по `icon_url`; если нет — `server_status.png`). На тап — открыть сервер: `xdg-open build_server_url(guild_id)` (или первый текстовый канал, если сервер-URL не подойдёт — решение кодера, главное централизованно). Подписки: `VOICE_STATE_CREATE/UPDATE/DELETE` без channel_id не подписать → подписываться на `VOICE_STATE_*` с `args={"channel_id": <voice channel id>}` по каналам сервера после `GET_CHANNELS` (или периодический опрос 5–10 c). Не ломаться при ошибках.
9. **CallMixerAction** — база: `GET_SELECTED_VOICE_CHANNEL` (объект или null; `voice_states`), события `VOICE_CHANNEL_SELECT`, `VOICE_STATE_CREATE/UPDATE/DELETE`, `SPEAKING_START/STOP` с `args={"channel_id": ...}` (подписка/отписка при смене канала как в эталоне; `UNSUBSCRIBE` тех же). `data["voice_states"]`-элементы имеют вид из §2. `process_voice_states`: брать `vs.user.id`, `vs.user.username`, `vs.user.global_name or vs.nick`, `vs.user.avatar` (avatar_url), `vs.volume`, `vs.mute` (если None — `vs.voice_state.self_mute`), исключать себя (`user_data.id`), ботов (`user.bot`), `voice_state.suppress`. `SPEAKING_START` → добавить `user_id`/`id` в `speaking_users`, `SPEAKING_STOP` → убрать. `change_volume` → `set_user_voice_settings(user_id, volume=...)`; `toggle_mute` → `set_user_voice_settings(user_id, mute=...)`. Остальной рендер/настройки/действия ввода (Dial/Touchscreen/Key) — как в эталоне. `GET_GUILDS` для config-списков; `GET_CHANNELS` для голосовых каналов (тип 2). Иконка сервера — `guild_icon_url`.
10. **`main.py`** — класс `PluginTemplate(PluginBase)` (переименовать в `LolkaXPlugin`): создаёт `LolkaIPCClient(client_id="1001")`, `start()`, регистрирует 10 `ActionHolder` с `action_id_suffix` как в эталоне (`MuteAction`, ...), `action_name` — заменить «Discord ...» на «Lolka X ...» (напр. `Lolka X Mute`, `Lolka X Deafen`, `Lolka X Text Channel`, `Lolka X Voice Channel`, `Lolka X Push to Talk`, `Lolka X Notifications`, `Lolka X Server Status`, `Lolka X Input Mode`, `Lolka X Soundboard`, `Lolka X Call Mixer`), иконки `assets/action-*.png`. `register(plugin_name="Lolka X", github_repo="https://github.com/Davilka/streamcontroller-lolka-x", plugin_version="1.0.0", app_version="1.5.0-beta.16")`. `get_settings_area()`: `Adw.PreferencesGroup("Lolka X")` со строкой статуса подключения (обновлять по connection callback через `GLib.idle_add`) и пояснением, что клиент подключается автоматически через локальный RPC Lolka X (client_id 1001). `on_close`/`on_uninstall` → `stop()`. `get_selector_icon` → `assets/icon.png`. `self.guild_icons_map = {}`.

## 6. Интеграция (оркестратор)

После кодинга: `python3 -m py_compile` всех файлов; копирование в
`~/.var/app/com.core447.StreamController/data/plugins/com_davilka_LolkaX/`; удалить `__pycache__`; перезапуск
`flatpak run com.core447.StreamController --close-running` (затем запустить приложение) и проверка `data/logs/logs.log`
на `Error importing plugin` / `Error initializing plugin`. Отдельного backend-процесса нет — всё в процессе StreamController.
