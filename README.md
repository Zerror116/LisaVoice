 # LisaVoice

Оффлайн голосовой ассистент на Python для macOS и Windows 11.

Что реализовано:

- активация по именам `Энигма`/`Лиса` с режимами `dual | enigma_only | lisa_only`
- оффлайн распознавание речи (`Vosk`, `Whisper`, `Hybrid`)
- оффлайн голосовой ответ ассистента
- звуковой отклик после wake word (`beep` "готова слушать")
- dedicated wake engine layer: `openWakeWord` (primary) + автоматический `STT fallback`
- runtime state machine: `sleep/wake_detected/listening/processing/responding`
- barge-in: прерывание TTS голосом (настраиваемо)
- desktop shell: tray app (Windows 11) / menu bar app (macOS) + окно настроек
- глобальная hotkey активация (через `pynput`, опционально)
- policy guard профили: `safe` / `full_access` + подтверждение рискованных действий
- централизованный config-center `~/.lisa_voice/settings.json` (identity/audio/dialog/wake/security/diagnostics/desktop)
- много команд для приложений, папок, сайтов и системных действий
- быстрые “операторские” команды в стиле JARVIS: курс валют, сводка новостей, свернуть все окна, открыть VS Code
- свободные вопросы после слова активации (математика, интернет-ответы, поиск в браузере)
- локальные заметки (добавить, прочитать, очистить)
- бытовые команды: время/дата, шутка, монетка, кубик
- базовый мультимедиа-контроль и управление громкостью
- AI Core v1: диалоговая память + tool-calling (ИИ может сам вызывать действия ассистента)
- reminders + scheduler (таймеры/расписания, persistent)
- персональные предпочтения и профиль производительности
- RAG по локальным файлам (поиск по документам в каталоге)
- интеграции: Home Assistant, MQTT, Telegram, email (через env-конфигурацию)
- plugin/skills система (`~/.lisa_voice/plugins/*.py`)
- action history + undo
- HTTP API + встроенный Web UI (`/`, `/command`, `/health`, `/metrics`)
- runtime health endpoint: `GET /runtime-health`
- API security: Bearer token / X-API-Key + rate limit per IP + scoped tokens (roles)
- backup/restore состояния ассистента (safe restore, manifest hashes, optional encryption)
- structured JSON logs с цепочкой целостности (hash chain + optional HMAC-signature)
- фоновый housekeeping (таймеры/расписания/auto-backup даже без голосовой активности)
- CI workflow (GitHub Actions) + systemd service template

## Что умеет проект (кратко)

- слушает голос и активируется по слову `Энигма`;
- понимает команды открытия (приложения, сайты, папки, Finder/Проводник);
- умеет запускать и произвольные приложения по имени (fallback custom launcher);
- открывает URL и поисковые запросы в браузере по умолчанию;
- отвечает на свободные вопросы (математика, веб-поиск, LLM-ответы);
- описывает экран (базово без ИИ и расширенно с AI Vision);
- хранит локальные заметки и историю диалога;
- умеет бытовые команды (время, дата, шутка, монетка, кубик);
- умеет медиа/громкость и системные команды (с подтверждением для опасных действий).
- умеет быстрые команды рабочего дня: `курс доллара`, `есть новости`, `сверни все окна`, `открой вс код`.

### Примеры команд “как в ролике”

- `Энигма, курс доллара`
- `Энигма, есть новости`
- `Энигма, сверни все окна`
- `Энигма, открой вс код`
- `Энигма, прибавь громкость`

## Принцип работы (за 1 минуту)

1. Микрофон пишет звук фразами с детектором тишины.
2. STT (`Vosk` / `Whisper` / `Hybrid`) превращает звук в текст.
3. Парсер команд проверяет слово активации и определяет интент.
4. Если это явная команда, `ActionExecutor` выполняет действие в ОС.
5. Если это свободный запрос, включается AI Core:
   - сначала локальные эвристики (например, математика),
   - затем LLM (если настроен),
   - при необходимости tool-calling (ИИ вызывает функции ассистента),
   - fallback на веб-поиск.
6. Результат озвучивается TTS (`say` на macOS, PowerShell TTS на Windows).
7. История диалога и заметки сохраняются локально.

## Быстрый старт (5 минут)

### macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev,stt_advanced,ai,security]'
python -m lisa_voice --download-model ru-small
python -m lisa_voice --stt-engine hybrid --whisper-model small
```

### Запуск как HTTP-сервис (мини-сервер)

```bash
python -m lisa_voice --http --http-host 0.0.0.0 --http-port 8765 --profile server --no-voice
```

Защищённый API (рекомендуется):

```bash
python -m lisa_voice --http --http-host 0.0.0.0 --http-port 8765 --profile server --no-voice --http-token "change-me" --http-rate-limit 120
```

Ротация токенов через файл:

```bash
python -m lisa_voice --http --http-port 8765 --http-token-file /etc/lisa_voice/tokens.txt
```

Scoped-токены (roles) прямо из CLI:

```bash
python -m lisa_voice --http --http-port 8765 --http-scoped-tokens "readonly=health,metrics;operator=command;admin=*"
```

После старта:

- Web UI: `http://<host>:8765/`
- API command: `POST /command`
- Health: `GET /health`
- Metrics: `GET /metrics`
- Auth header: `Authorization: Bearer <token>` или `X-API-Key: <token>`

### Windows 11 (PowerShell)

```powershell
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .[dev,stt_advanced,ai,security]
python -m lisa_voice --download-model ru-small
python -m lisa_voice --stt-engine hybrid --whisper-model small
```

## Установка

### macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
```

Максимальный режим понимания (Whisper + интернет-ИИ):

```bash
pip install -e '.[dev,stt_advanced,ai,security]'
# для desktop/hotkey/wake-engine:
pip install -e '.[desktop,wake]'
```

### Windows 11 (PowerShell)

```powershell
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .[dev]
```

Максимальный режим понимания (Whisper + интернет-ИИ):

```powershell
pip install -e .[dev,stt_advanced,ai,security]
# для desktop/hotkey/wake-engine:
pip install -e .[desktop,wake]
```

## Оффлайн модель распознавания

Скачать модель можно сразу из CLI:

```bash
python -m lisa_voice --download-model ru-small
```

По умолчанию модель кладётся в `./models`.

Если папка модели кастомная:

```bash
python -m lisa_voice --model-path /absolute/path/to/vosk-model-small-ru-0.22
```

Также можно использовать переменную окружения `LISA_VOSK_MODEL`.

## Запуск

Режим с микрофоном:

```bash
python -m lisa_voice
```

Desktop-режим (главное окно + вкладки + tray/menu bar):

```bash
python -m lisa_voice --desktop-window
```

Desktop c ручным выбором темы/цвета/анимаций:

```bash
python -m lisa_voice --desktop-window --theme auto --accent-color cyan --animation-level medium
```

Tray-only режим (без открытия главного окна):

```bash
python -m lisa_voice --tray-only
```

Headless/console режим:

```bash
python -m lisa_voice --headless
```

Уменьшить визуальные анимации (accessibility / слабый CPU):

```bash
python -m lisa_voice --desktop-window --reduce-motion --animation-level low
```

Собирать артефакт при каждом запуске и копировать на Рабочий стол:

```bash
python -m lisa_voice --desktop-window --build-on-start --build-to-desktop
```

Только сборка (без запуска ассистента):

```bash
python -m lisa_voice --build-only --build-to-desktop
```

В desktop-window режиме доступны: Dashboard, Voice, Commands, Files, Memory, Integrations, Security, Logs/Diagnostics + tray/menu bar быстрые действия.
Также доступна command palette (`Ctrl/Cmd+K`) для быстрого вызова действий и переключения вкладок.

Если `PySide6` не установлен:

```bash
pip install -e '.[desktop]'
```

Режим с лучшим качеством распознавания (гибрид Vosk + Whisper):

```bash
python -m lisa_voice --stt-engine hybrid --whisper-model small
```

Рекомендуемый режим для повседневного использования (быстро + стабильно):

```bash
python -m lisa_voice --desktop-window --profile balanced --wake-engine stt --followup-timeout 14 --save-settings
```

Если хочешь максимальную скорость на слабом CPU:

```bash
python -m lisa_voice --desktop-window --profile fast --wake-engine stt --followup-timeout 14 --save-settings
```

Режим “максимум понимания голоса”:

```bash
python -m lisa_voice --profile quality --followup-timeout 18
```

Если `faster-whisper` не установлен, профиль `quality` автоматически откатится на `hybrid/vosk`, и ассистент не упадёт.

Или в гибриде с более агрессивным Whisper-fallback:

```bash
python -m lisa_voice --stt-engine hybrid --whisper-model medium --whisper-vosk-threshold 0.9
```

Важно про wake engine:

- `openWakeWord` работает лучше всего с отдельными wake-моделями (`wake.model_dir`), иначе ассистент автоматически уходит в `STT fallback`.
- Для русского wake-слова (`Энигма`/`Лиса`) practical default сейчас: `--wake-engine stt`.

Режим только Whisper:

```bash
python -m lisa_voice --stt-engine whisper --whisper-model medium
```

Текстовый режим (для быстрых проверок):

```bash
python -m lisa_voice --text "Энигма, открой ютуб"
python -m lisa_voice --text "Энигма, открой папку загрузки"
```

Отключить озвучивание ответов:

```bash
python -m lisa_voice --no-voice
```

Отключить короткий сигнал после слова `Энигма`:

```bash
python -m lisa_voice --no-listening-cue
```

Если делаете паузу между `Энигма` и командой, увеличьте окно ожидания:

```bash
python -m lisa_voice --followup-timeout 18
```

Запуск API-сервера:

```bash
python -m lisa_voice --http --http-port 8765
```

HTTP с токеном и rate limit:

```bash
python -m lisa_voice --http --http-port 8765 --http-token "change-me" --http-rate-limit 120
```

Авто-backup по расписанию (ежедневно в 03:00, хранить 14 архивов):

```bash
python -m lisa_voice --auto-backup-hour 3 --backup-retention 14
```

Encrypted backup (AES-GCM, пароль через env):

```bash
export LISA_BACKUP_PASSPHRASE="very-strong-passphrase"
python -m lisa_voice --auto-backup-hour 3 --backup-retention 14
```

Профили производительности:

```bash
python -m lisa_voice --profile fast
python -m lisa_voice --profile balanced
python -m lisa_voice --profile quality
python -m lisa_voice --profile server
```

Включить простую верификацию голоса владельца:

```bash
python -m lisa_voice --speaker-verify
```

Для уровня ответов "как у ChatGPT" задайте ключ OpenAI:

```bash
export OPENAI_API_KEY="ваш_ключ"
python -m lisa_voice
```

## Имя ассистента и wake-режимы

По умолчанию:

- `display_name = "Энигма"`
- `wake_names = ["Энигма", "Лиса"]`
- `active_wake_mode = "dual"`

Быстрая настройка через CLI:

```bash
python -m lisa_voice --wake-mode dual --wake-names "Энигма,Лиса" --display-name "Энигма" --save-settings
python -m lisa_voice --wake-mode lisa_only --display-name "Лиса" --save-settings
python -m lisa_voice --wake-mode enigma_only --display-name "Энигма" --save-settings
```

## Packaging / Release

### Windows 11 (.exe)

```powershell
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
.\scripts\build_windows.ps1 -Python ".venv\Scripts\python.exe"
```

Результат: `dist\LisaVoice.exe`

Опционально installer (Inno Setup):

```powershell
.\scripts\build_windows.ps1 -Python ".venv\Scripts\python.exe" -WithInstaller
```

Результат installer: `dist\LisaVoiceInstaller.exe`

### macOS (.app + .dmg)

```bash
python3 -m venv .venv
source .venv/bin/activate
./scripts/build_macos.sh
```

Результат:
- `dist/LisaVoice.app`
- `dist/LisaVoice.dmg`

Codesign/notarization-ready flow:
- `APPLE_SIGN_IDENTITY` для `codesign`
- `APPLE_NOTARY_KEYCHAIN_PROFILE` для `notarytool`

### CI artifact builds

Workflow: `.github/workflows/build.yml`
- Windows artifact: `LisaVoice-windows`
- macOS artifact: `LisaVoice-macos`

Список аудио-устройств:

```bash
python -m lisa_voice --list-audio-devices
```

Сохранить выбранный микрофон в конфиг:

```bash
python -m lisa_voice --input-device-id 3 --save-settings
```

## Запуск через PyCharm

1. Откройте проект `/Users/zerror/PycharmProjects/LisaVoice` в PyCharm.
2. В `Settings -> Project -> Python Interpreter` выберите интерпретатор проекта:
   - macOS: `/Users/zerror/PycharmProjects/LisaVoice/.venv/bin/python`
   - Windows: `<project>\\.venv\\Scripts\\python.exe`
3. Установите зависимости в Terminal PyCharm:
   - базово: `pip install -e '.[dev]'`
   - desktop + advanced STT + AI: `pip install -e '.[dev,desktop,stt_advanced,ai,security]'`
4. Создайте Run Configuration:
   - `Run -> Edit Configurations -> + -> Python`
   - Script path: `/Users/zerror/PycharmProjects/LisaVoice/main.py`
   - Working directory: `/Users/zerror/PycharmProjects/LisaVoice`
   - Parameters (пример): `--desktop-window --profile balanced`
5. Нажмите Run. В desktop-режиме приложение уйдёт в tray/menu bar, настройки открываются через пункт `Настройки`.

Если на macOS при `--download-model` видите `SSL: CERTIFICATE_VERIFY_FAILED`, выполните:

```bash
/Applications/Python\ 3.13/Install\ Certificates.command
```

## AI Core v1 (как «мозг» ассистента)

Когда модель доступна (OpenAI API или OpenAI-compatible endpoint), свободные запросы после `Энигма` обрабатываются через LLM с tool-calling:

- открыть сайт/поиск/папку/приложение;
- получить время/дату;
- управлять заметками;
- описывать экран.
- ставить напоминания и расписания.
- вызывать интеграции (умный дом, Telegram, MQTT, email).
- искать по локальным документам (RAG).
- запускать плагины навыков.
- откатывать последние действия (undo).

Память диалога хранится локально:

- `~/.lisa_voice/chat_memory.jsonl`

Локальные заметки:

- `~/.lisa_voice/notes.json`

### Запуск с OpenAI API

```bash
export OPENAI_API_KEY="ваш_ключ"
python -m lisa_voice --ai-model gpt-4.1-mini
```

### Запуск с локальной моделью (Ollama)

Пример (OpenAI-compatible режим):

```bash
ollama serve
ollama pull qwen2.5:7b
python -m lisa_voice --ai-base-url http://127.0.0.1:11434/v1 --ai-model qwen2.5:7b --ai-api-key local
```

Можно использовать те же параметры в PyCharm Run Configuration.

## Интеграции и переменные окружения

### HTTP API security

- `LISA_HTTP_TOKEN=...` (если не передаёте `--http-token`)
- `LISA_HTTP_TOKENS=token1,token2` (несколько активных токенов)
- `LISA_HTTP_TOKEN_FILE=/path/to/tokens.txt` (токены из файла, ротация без рестарта)
- `LISA_HTTP_TOKENS_SCOPED=readonly=health,metrics;operator=command;admin=*`
- Формат строки в `LISA_HTTP_TOKEN_FILE`: `token` или `token|scope1,scope2`
- `LISA_AUTO_BACKUP_HOUR=3` (ежедневный backup в 03:00)
- `LISA_BACKUP_RETENTION=14` (сколько backup-файлов хранить)
- `LISA_BACKUP_PASSPHRASE=...` (включает encrypted backup `.zip.enc`)
- `LISA_LOG_SIGNING_KEY=...` (HMAC-подпись цепочки structured-логов)

### Home Assistant

- `LISA_HA_URL=http://homeassistant.local:8123`
- `LISA_HA_TOKEN=...`

### MQTT

- `LISA_MQTT_HOST=192.168.1.10`
- `LISA_MQTT_PORT=1883` (опционально)

### Telegram

- `LISA_TELEGRAM_BOT_TOKEN=...`
- `LISA_TELEGRAM_CHAT_ID=...`

### Email (IMAP)

- `LISA_IMAP_HOST=imap.gmail.com`
- `LISA_IMAP_USER=you@example.com`
- `LISA_IMAP_PASS=app_password`
- `LISA_IMAP_MAILBOX=INBOX` (опционально)

### RAG

- `LISA_RAG_ROOT=/path/to/your/docs`

### Дополнительные wake words

- `LISA_WAKE_WORDS=энигма,енigma,assistant`

## Логи и данные

- Структурные логи: `~/.lisa_voice/logs/events.jsonl`
- Память диалога: `~/.lisa_voice/chat_memory.jsonl`
- Заметки: `~/.lisa_voice/notes.json`
- История действий: `~/.lisa_voice/action_history.jsonl`
- Backup: `~/.lisa_voice/backups/*.zip`, `~/.lisa_voice/backups/*.zip.enc`

## Поддерживаемые команды

### Общий формат

- `Энигма, открой ...`
- `Энигма, найди ...`
- `Энигма, заблокируй экран`
- `Энигма, откроет хаб` (тоже сработает как GitHub)
- `Энигма, открой стим в браузере` (поиск запроса в браузере)
- `Энигма, стим в браузере` (тоже поиск в браузере)

Если сказать только `Энигма`, ассистент ждёт следующую фразу.

### Папки

- `Открой папку загрузки`
- `Открой рабочий стол`
- `Открой документы`
- `Открой картинки`
- `Открой музыку`
- `Открой видео`
- `Открой домашнюю папку`

### Системные файловые менеджеры

- `Открой Finder`
- `Открой Проводник`

### Приложения (macOS/Windows 11)

- браузер по умолчанию
- Google Chrome
- Microsoft Edge
- Firefox
- Safari (macOS)
- Terminal / PowerShell / CMD
- Настройки
- Калькулятор
- Заметки / Блокнот
- Календарь
- Почта
- Музыка
- Сообщения (macOS)
- App Store (macOS)
- Мониторинг системы (macOS)
- Диспетчер задач (Windows 11)
- Панель управления (Windows 11)
- Paint (Windows 11)
- Ножницы (Windows 11)
- TextEdit / Preview / Photos / Camera
- Steam

### Сайты

- YouTube, Google, Google Maps, Gmail, GitHub, Yandex
- VK, Telegram Web, WhatsApp Web, RuTube
- Wikipedia, ChatGPT, Google Drive, Google Docs
- Netflix, Spotify, Twitch, Reddit, Stack Overflow, X, LinkedIn
- прямой URL, например `Энигма, открой github.com`
- разговорный вариант домена, например `Энигма, открой гид хаб точка ком`
- фраза `в браузере` заставляет искать запрос в браузере, например `Энигма, открой steam в браузере`

### Поиск

- `Энигма, найди как настроить микрофон на mac`
- `Энигма, поищи windows 11 explorer hotkeys`

### Свободные вопросы

- `Энигма, сколько будет два плюс два`
- `Энигма, что такое Python`
- `Энигма, как исправить ошибку ssl в python`

Если ассистент не смог кратко ответить автоматически, он откроет результат поиска в браузере.

### Личные заметки

- `Энигма, запомни купить молоко`
- `Энигма, добавь заметку позвонить маме`
- `Энигма, покажи заметки`
- `Энигма, очисти заметки`

Заметки сохраняются локально в `~/.lisa_voice/notes.json`.

### Напоминания и расписания (через AI Core)

Примеры свободных фраз:

- `Энигма, напомни через 10 минут проверить почту`
- `Энигма, создай ежедневную задачу в 09:00 разминка`
- `Энигма, покажи мои напоминания`

### Бытовые команды

- `Энигма, который час`
- `Энигма, какое сегодня число`
- `Энигма, расскажи шутку`
- `Энигма, подбрось монетку`
- `Энигма, брось кубик`

### Громкость и медиа

- `Энигма, сделай громче`
- `Энигма, сделай тише`
- `Энигма, громкость 50`
- `Энигма, без звука`
- `Энигма, следующий трек`
- `Энигма, предыдущий трек`
- `Энигма, пауза`
- `Энигма, останови музыку`

Примечание по платформам:
- на Windows точный процент `громкость N` пока не поддерживается, работают `громче/тише/без звука`;
- медиа-команды на macOS направляются в приложение Music.

### Предпочтения и профили (через AI Core)

Примеры:

- `Энигма, запомни что мой любимый браузер Firefox`
- `Энигма, какие у меня предпочтения`
- `Энигма, поставь профиль quality`
- `Энигма, переключись на английский язык`

### Плагины навыков

Плагины лежат в `~/.lisa_voice/plugins/` и должны содержать функцию:

```python
def run(args: dict) -> str:
    return "ok"
```

После этого можно попросить ассистента запустить плагин через AI Core.

### Undo и история

Часть действий записывается в историю `~/.lisa_voice/action_history.jsonl` и может быть откатана командой через AI Core (`undo last action`).

### Backup / Restore

Примеры свободных фраз через AI Core:

- `Энигма, сделай backup состояния`
- `Энигма, покажи список backup`
- `Энигма, восстанови backup backup_20260325_210000.zip`

### Описание экрана

- `Энигма, что ты видишь на экране`
- `Энигма, опиши экран`

Без OpenAI API ключа ассистент описывает активное приложение/окно и URL активной вкладки браузера (если это Chrome/Edge/Safari).  
С OpenAI API ключом делается скриншот экрана и даётся более подробное описание содержимого.

### Системные действия

- `Энигма, заблокируй экран`
- `Энигма, усыпи компьютер`
- `Энигма, перезагрузи компьютер`
- `Энигма, выключи компьютер`

Для `сон`, `перезагрузка`, `выключение` требуется подтверждение:

- `подтверждаю` для выполнения
- `отмена` для отмены

## Тесты

```bash
pytest
```

## CI/CD и деплой

- CI workflow: `.github/workflows/ci.yml`
- Пример systemd unit: `deploy/systemd/lisa_voice.service`
# LisaVoice
