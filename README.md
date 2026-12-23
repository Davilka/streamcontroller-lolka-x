# Lolka X для StreamController

Плагин управляет клиентом **Lolka X** (lolka.app) со StreamController: микрофон, наушники, push-to-talk,
режим ввода, уведомления, статус сервера, текстовые и голосовые каналы, саундборд и микшер звонка.

Функционально повторяет набор действий [DiscordSC](https://github.com/oparada1988/DiscordSC) (oparada1988, GPLv3),
но работает не с Discord, а с локальным RPC-сервером Lolka X.

## Как это работает

Lolka X поднимает локальный RPC, совместимый с Discord IPC:

- unix-сокет `$XDG_RUNTIME_DIR/discord-ipc-N` (порт `127.0.0.1:6472` — WebSocket с тем же протоколом);
- плагин перебирает `discord-ipc-0..9`, подключается к тому, кто отвечает `READY` с `lolka.app == "Lolka X"`
  (настоящий Discord, если запущен, пропускается);
- используется зарезервированное приложение Lolka X `client_id = "1001"` («Stream Deck»), без OAuth и токенов:
  `handshake → AUTHORIZE (response_type=code) → AUTHENTICATE (access_token = code)` — после этого доступны
  команды управления голосом/каналами и события;
- всё работает в процессе StreamController, отдельного backend-процесса нет.

Из Flatpak доступ к сокету хоста идёт через `flatpak-spawn --host` (как в DiscordSC), поэтому плагин работает
и в Flatpak-сборке StreamController без дополнительных override.

## Действия

| Действие | Что делает |
|---|---|
| Lolka X Mute | Переключает микрофон, показывает состояние (`mute`/`unmute`) |
| Lolka X Deafen | Переключает наушники (`deafen`/`undeafen`) |
| Lolka X Push to Talk | Удерживаемая кнопка: `PUSH_TO_TALK {active:true}` пока зажата, `false` при отпускании |
| Lolka X Input Mode | Переключает `PUSH_TO_TALK` ↔ `VOICE_ACTIVITY` и показывает режим |
| Lolka X Text Channel | Открывает выбранный текстовый канал (`SELECT_TEXT_CHANNEL`) |
| Lolka X Voice Channel | Вход/выход из голосового канала, подсветка активного |
| Lolka X Soundboard | Проигрывает выбранный звук саундборда в текущем голосовом канале |
| Lolka X Server Status | Иконка сервера и число участников в голосовых каналах; тап открывает сервер |
| Lolka X Notifications | Открывает Lolka X по тапу (см. ограничения) |
| Lolka X Call Mixer | Карточка участников звонка: громкость ±шаг, мьют, выбор участника, индикатор речи (Key/Dial/Touch) |

Настройки действий (сервер, канал, звук, шаг громкости и т. п.) задаются в панели действия, как в DiscordSC.

## Ограничения Lolka X RPC

- **Уведомления**: события `NOTIFICATION_CREATE` и `MESSAGE_CREATE` Lolka X не отдаёт через RPC
  (`Not authenticated or invalid scope`), поэтому действие Notifications показывает `Unavailable`
  и по нажатию просто открывает `lolka://`.
- **Статус сервера**: `GET_CHANNELS` не возвращает `unread_count`/`mention_count` и `voice_states`,
  поэтому счётчика непрочитанных нет; онлайн считается как сумма участников в голосовых каналах сервера
  (опрос раз в 10 с), а не через Discord widget API.
- **Выход из голосового канала**: Lolka X требует строковый `channel_id` в `SELECT_VOICE_CHANNEL`;
  если сервер не принимает `null` для выхода, кнопка останется в текущем канале (ошибка только логируется).
- Экран-шаринг, камера и `lolka.SET_USER_STATUS` в Lolka X есть, но в DiscordSC действий для них нет,
  поэтому в наборе их тоже нет.
- Контракт локального RPC недокументирован и может измениться с обновлением Lolka X (проверено на 2.0.76).

## Страница для стора

В `store-pages/` лежит готовая страница для магазина StreamController:

- `store-pages/lolka-x-deck.scpage` — экспорт из StreamController (10 действий, сетка 5×2: Mute, Deafen, Push to Talk, Input Mode, Notifications / Text Channel, Voice Channel, Soundboard, Server Status, Call Mixer);
- `store-pages/lolka-x-deck.manifest.json` — манифест страницы (`id: com_davilka_LolkaX_Deck`, `thumbnail: lolka-x-deck.png`, `deck: 2×5`);
- `store-pages/lolka-x-deck.png` — превью 1000×360 (генерируется `tools/make_page_thumbnail.py`).

Запись о странице — в `Pages.json` магазина (`StreamController-Store`).

## Установка

```bash
cp -r streamcontroller-lolka-x ~/.var/app/com.core447.StreamController/data/plugins/com_davilka_LolkaX
find ~/.var/app/com.core447.StreamController/data/plugins/com_davilka_LolkaX -name __pycache__ -type d -exec rm -rf {} +
```

Перезапустите StreamController. В логах (`~/.var/app/com.core447.StreamController/data/logs/logs.log`) не должно быть
`Error importing plugin` / `Error initializing plugin`.

Требования: StreamController ≥ 1.5.0-beta.16, Lolka X 2.0.76 (проверено), Python 3.13 (Flatpak).

Зависимостей, требующих `requirements.txt`, нет: используются только модули, встроенные в StreamController
(`Pillow`, `loguru`, `gi`) и стандартная библиотека Python.

Страницы: плагин учитывает кэширование страниц StreamController — действия не полагаются на устаревшее
состояние, а `on_ready()` заново запрашивает настройки/подписки; таймеры и подписки останавливаются в
`on_remove()`/`on_removed_from_cache()`/`on_disconnect()`.

## Происхождение

- Логика действий, функциональные глифы, рендеры и тексты портированы из **DiscordSC** © oparada1988
  (https://github.com/oparada1988/DiscordSC), лицензия GPLv3.
- Адаптация под Lolka X: замена транспорта и модели данных на локальный RPC Lolka X.
- Иконки перерисованы под Lolka X (маскот вместо логотипа Discord, фирменный розовый вместо blurple):
  скрипт `tools/generate_icons.py`, маска маскота `tools/lolka_mascot_mask.png`
  (из иконки приложения Lolka X, `tools/lolka_app_icon.png`).
- Лицензия плагина: GPL-3.0-only (см. `LICENSE`).
