from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import os
import re

from lisa_voice.actions import (
    AddNoteAction,
    AskAction,
    BrowserAutomationAction,
    CancelAction,
    CopyPathAction,
    ClearNotesAction,
    ConfirmAction,
    DeletePathAction,
    DescribeScreenAction,
    FindPathAction,
    FunAction,
    HelpAction,
    LaunchAppAction,
    ListNotesAction,
    MediaControlAction,
    MovePathAction,
    OpenPathAction,
    OpenFileManagerAction,
    OpenFolderAction,
    OpenUrlAction,
    RunShellCommandAction,
    SystemAction,
    TimeInfoAction,
    VolumeAction,
    VoiceAction,
    WebSearchAction,
)


_EXTRA_WAKE_WORDS = tuple(
    word.strip().lower()
    for word in os.environ.get("LISA_WAKE_WORDS", "").split(",")
    if word.strip()
)
DEFAULT_WAKE_WORDS = ("энигма", "енигма", "enigma", "лиса", "lisa", *_EXTRA_WAKE_WORDS)
OPEN_VERBS = (
    "открой",
    "откроет",
    "откройте",
    "открыть",
    "открывай",
    "запусти",
    "запускай",
    "покажи",
    "включи",
    "включай",
    "вруби",
    "зайди",
    "перейди",
    "open",
    "launch",
    "start",
)
SEARCH_VERBS = ("найди", "поищи", "поиск", "search", "find")
HELP_WORDS = ("помощь", "help", "список команд", "что ты умеешь", "что ты можешь", "что ты", "команды")
SCREEN_QUERY_WORDS = (
    "что ты видишь на экране",
    "что на экране",
    "опиши экран",
    "опиши что на экране",
    "посмотри на экран",
    "что видишь на экране",
)
CONFIRM_WORDS = ("подтверждаю", "подтвердить", "confirm", "yes", "да")
CANCEL_WORDS = ("отмена", "отмена команды", "cancel", "stop", "нет", "стоп")
DIALOG_STOP_WORDS = ("хватит", "прекрати", "достаточно", "замолчи")
TIME_QUERY_WORDS = ("который час", "сколько времени", "текущее время", "what time")
DATE_QUERY_WORDS = (
    "какая сегодня дата",
    "какое сегодня число",
    "какой сегодня день",
    "сегодняшняя дата",
    "today date",
)
NEWS_QUERY_WORDS = (
    "есть новости",
    "какие новости",
    "новости сегодня",
    "что по новостям",
    "главные новости",
    "дай новости",
    "сводка новостей",
)
USD_RATE_WORDS = (
    "курс доллара",
    "доллар к рублю",
    "usd rub",
    "usd/rub",
    "сколько стоит доллар",
)
EUR_RATE_WORDS = (
    "курс евро",
    "евро к рублю",
    "eur rub",
    "eur/rub",
    "сколько стоит евро",
)
NOTE_ADD_PREFIXES = (
    "запомни ",
    "запиши ",
    "добавь заметку ",
    "создай заметку ",
    "добавь в заметки ",
)
NOTE_LIST_WORDS = ("покажи заметки", "прочитай заметки", "список заметок", "мои заметки", "какие заметки")
NOTE_CLEAR_WORDS = ("очисти заметки", "удали все заметки", "очистить заметки")
JOKE_WORDS = ("расскажи шутку", "пошути", "анекдот")
COIN_WORDS = ("подбрось монетку", "орел или решка", "брось монетку")
DICE_WORDS = ("брось кубик", "кинь кубик", "подбрось кубик")
MEDIA_NEXT_WORDS = ("следующий трек", "следующая песня", "дальше трек")
MEDIA_PREV_WORDS = ("предыдущий трек", "предыдущая песня", "назад трек")
MEDIA_STOP_WORDS = ("останови музыку", "останови воспроизведение", "стоп музыка")
MEDIA_PLAY_PAUSE_WORDS = (
    "поставь на паузу",
    "пауза",
    "продолжи музыку",
    "продолжить музыку",
    "воспроизведение пауза",
)
FILLER_WORDS = {
    "пожалуйста",
    "плиз",
    "please",
    "мне",
    "в",
    "браузере",
    "по",
    "умолчанию",
    "приложение",
    "приложения",
    "сайт",
    "сайта",
    "на",
}

FOLDER_HINT_WORDS = {
    "папка",
    "папку",
    "папке",
    "директорию",
    "директория",
    "folder",
    "directory",
}

STT_TEXT_REPLACEMENTS = (
    ("гид хаб", "github"),
    ("гидхаб", "github"),
    ("гит хаб", "github"),
    ("гитхаб", "github"),
    ("гет хаб", "github"),
    ("гетхаб", "github"),
    ("их ап", "github"),
    ("ихап", "github"),
    ("с тим", "стим"),
    ("с тем", "стим"),
    ("стимул", "стим"),
    ("стем", "стим"),
    ("ютуп", "ютуб"),
    ("ютюп", "ютуб"),
    ("вс код", "vscode"),
    ("вс-код", "vscode"),
    ("ви эс код", "vscode"),
    ("визуал студио код", "vscode"),
    ("гибхаб", "github"),
    ("гиб хаб", "github"),
    ("гит ап", "github"),
)

FILE_MANAGER_ALIASES = (
    "проводник",
    "explorer",
    "эксплорер",
    "finder",
    "файндер",
)

WEBSITE_ALIASES = {
    "YouTube": {
        "url": "https://www.youtube.com",
        "aliases": ("youtube", "you tube", "ютуб", "ютюб", "ютуп", "ютюп"),
    },
    "Google": {
        "url": "https://www.google.com",
        "aliases": ("google", "гугл"),
    },
    "Google Maps": {
        "url": "https://maps.google.com",
        "aliases": ("google maps", "гугл карты", "карты"),
    },
    "Gmail": {
        "url": "https://mail.google.com",
        "aliases": ("gmail", "джимейл", "почта gmail"),
    },
    "GitHub": {
        "url": "https://github.com",
        "aliases": ("github", "гитхаб", "гит хаб", "гибхаб", "гиб хаб", "хаб"),
    },
    "Yandex": {
        "url": "https://ya.ru",
        "aliases": ("yandex", "яндекс"),
    },
    "VK": {
        "url": "https://vk.com",
        "aliases": ("vk", "вк", "вконтакте"),
    },
    "Telegram Web": {
        "url": "https://web.telegram.org",
        "aliases": ("telegram", "телеграм", "telegram web"),
    },
    "WhatsApp Web": {
        "url": "https://web.whatsapp.com",
        "aliases": ("whatsapp", "ватсап", "вотсап"),
    },
    "RuTube": {
        "url": "https://rutube.ru",
        "aliases": ("rutube", "рутуб"),
    },
    "Wikipedia": {
        "url": "https://wikipedia.org",
        "aliases": ("wikipedia", "википедия"),
    },
    "ChatGPT": {
        "url": "https://chat.openai.com",
        "aliases": ("chatgpt", "чат gpt", "чат джпт"),
    },
    "Google Drive": {
        "url": "https://drive.google.com",
        "aliases": ("google drive", "гугл диск", "диск"),
    },
    "Google Docs": {
        "url": "https://docs.google.com",
        "aliases": ("google docs", "гугл доки", "документы гугл"),
    },
    "Netflix": {
        "url": "https://www.netflix.com",
        "aliases": ("netflix", "нетфликс"),
    },
    "Spotify": {
        "url": "https://open.spotify.com",
        "aliases": ("spotify", "спотифай"),
    },
    "Twitch": {
        "url": "https://www.twitch.tv",
        "aliases": ("twitch", "твич"),
    },
    "Reddit": {
        "url": "https://www.reddit.com",
        "aliases": ("reddit", "реддит"),
    },
    "Stack Overflow": {
        "url": "https://stackoverflow.com",
        "aliases": ("stack overflow", "стак оверфлоу"),
    },
    "X": {
        "url": "https://x.com",
        "aliases": ("x", "twitter", "твиттер"),
    },
    "LinkedIn": {
        "url": "https://www.linkedin.com",
        "aliases": ("linkedin", "линкедин"),
    },
}

APP_ALIASES = {
    "browser_default": {
        "title": "браузер",
        "aliases": ("браузер", "browser", "интернет"),
    },
    "chrome": {
        "title": "Google Chrome",
        "aliases": ("chrome", "хром", "гугл хром"),
    },
    "edge": {
        "title": "Microsoft Edge",
        "aliases": ("edge", "эдж", "microsoft edge"),
    },
    "firefox": {
        "title": "Firefox",
        "aliases": ("firefox", "фаерфокс"),
    },
    "safari": {
        "title": "Safari",
        "aliases": ("safari", "сафари"),
    },
    "terminal": {
        "title": "терминал",
        "aliases": ("терминал", "terminal", "консоль"),
    },
    "powershell": {
        "title": "PowerShell",
        "aliases": ("powershell", "пауэршелл", "повершелл"),
    },
    "cmd": {
        "title": "командную строку",
        "aliases": ("командная строка", "cmd"),
    },
    "settings": {
        "title": "настройки",
        "aliases": ("настройки", "параметры", "settings"),
    },
    "calculator": {
        "title": "калькулятор",
        "aliases": ("калькулятор", "calculator", "calc"),
    },
    "notes": {
        "title": "заметки",
        "aliases": ("заметки", "notes"),
    },
    "notepad": {
        "title": "блокнот",
        "aliases": ("блокнот", "notepad"),
    },
    "calendar": {
        "title": "календарь",
        "aliases": ("календарь", "calendar"),
    },
    "mail": {
        "title": "почту",
        "aliases": ("почта", "mail"),
    },
    "music": {
        "title": "музыку",
        "aliases": ("музыка", "music"),
    },
    "messages": {
        "title": "сообщения",
        "aliases": ("сообщения", "messages", "imessage"),
    },
    "app_store": {
        "title": "App Store",
        "aliases": ("app store", "эпп стор", "магазин приложений"),
    },
    "activity_monitor": {
        "title": "мониторинг системы",
        "aliases": ("мониторинг системы", "activity monitor"),
    },
    "task_manager": {
        "title": "диспетчер задач",
        "aliases": ("диспетчер задач", "task manager"),
    },
    "control_panel": {
        "title": "панель управления",
        "aliases": ("панель управления", "control panel"),
    },
    "vscode": {
        "title": "Visual Studio Code",
        "aliases": (
            "vscode",
            "vs code",
            "vs-code",
            "visual studio code",
            "вс код",
            "вс-код",
            "ви эс код",
            "код редактор",
        ),
    },
    "paint": {
        "title": "Paint",
        "aliases": ("paint", "паинт"),
    },
    "snipping_tool": {
        "title": "ножницы",
        "aliases": ("ножницы", "snipping tool", "инструмент ножницы"),
    },
    "textedit": {
        "title": "TextEdit",
        "aliases": ("textedit", "текстэдит"),
    },
    "preview": {
        "title": "Просмотр",
        "aliases": ("preview", "просмотр"),
    },
    "photos": {
        "title": "Фото",
        "aliases": ("фото", "photos"),
    },
    "camera": {
        "title": "камеру",
        "aliases": ("камера", "camera"),
    },
    "steam": {
        "title": "Steam",
        "aliases": ("steam", "стим", "с тим", "стимул", "стем"),
    },
}

FOLDER_ALIASES = {
    "desktop": {
        "title": "Рабочий стол",
        "aliases": ("рабочий стол", "desktop"),
    },
    "downloads": {
        "title": "Загрузки",
        "aliases": ("загрузки", "downloads", "download"),
    },
    "documents": {
        "title": "Документы",
        "aliases": ("документы", "documents"),
    },
    "pictures": {
        "title": "Изображения",
        "aliases": ("изображения", "картинки", "pictures", "photo"),
    },
    "music": {
        "title": "Музыка",
        "aliases": ("музыка", "music"),
    },
    "videos": {
        "title": "Видео",
        "aliases": ("видео", "videos", "movie"),
    },
    "home": {
        "title": "Домашняя папка",
        "aliases": ("домашняя папка", "home", "папка пользователя"),
    },
}

SYSTEM_ALIASES = {
    "lock": {
        "title": "блокировка экрана",
        "aliases": (
            "заблокируй экран",
            "заблокируй компьютер",
            "блокировка экрана",
            "lock screen",
            "lock computer",
        ),
    },
    "sleep": {
        "title": "режим сна",
        "aliases": ("усыпи компьютер", "режим сна", "sleep mode", "sleep computer"),
    },
    "restart": {
        "title": "перезагрузка компьютера",
        "aliases": (
            "перезагрузи компьютер",
            "перезагрузка компьютера",
            "перезагрузка",
            "restart computer",
            "restart pc",
        ),
    },
    "shutdown": {
        "title": "выключение компьютера",
        "aliases": (
            "выключи компьютер",
            "выключение компьютера",
            "заверши работу",
            "shutdown computer",
            "turn off computer",
        ),
    },
    "show_desktop": {
        "title": "рабочий стол",
        "aliases": (
            "сверни все окна",
            "сверни окна",
            "минимизируй все окна",
            "покажи рабочий стол",
            "show desktop",
            "minimize all windows",
        ),
    },
}

DANGEROUS_SYSTEM_COMMANDS = {"shutdown", "restart", "sleep"}
MIN_FUZZY_ALIAS_LENGTH = 4
FUZZY_ALIAS_THRESHOLD = 0.86


@dataclass(frozen=True)
class CommandMatch:
    action: VoiceAction | None
    wake_word_detected: bool = False
    needs_followup: bool = False


def normalize_text(text: str) -> str:
    text = text.lower().replace("ё", "е")
    text = re.sub(r"[^a-zа-я0-9./:\\_~ -]+", " ", text)
    text = re.sub(r"\s+", " ", text)
    text = text.strip()
    for source, destination in STT_TEXT_REPLACEMENTS:
        text = re.sub(rf"(^| ){re.escape(source)}($| )", f" {destination} ", text)
        text = re.sub(r"\s+", " ", text).strip()
    return text


class CommandParser:
    def __init__(self, wake_words: tuple[str, ...] | list[str] | None = None) -> None:
        self._wake_words: tuple[str, ...] = ()
        self.set_wake_words(wake_words)

    def set_wake_words(self, wake_words: tuple[str, ...] | list[str] | None) -> None:
        source = wake_words if wake_words else DEFAULT_WAKE_WORDS
        prepared: list[str] = []
        seen: set[str] = set()
        for value in source:
            normalized = normalize_text(str(value))
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            prepared.append(normalized)
        if not prepared:
            prepared = list(DEFAULT_WAKE_WORDS)
        self._wake_words = tuple(prepared)

    @property
    def wake_words(self) -> tuple[str, ...]:
        return self._wake_words

    def parse(self, transcript: str, *, armed: bool = False) -> CommandMatch:
        normalized = normalize_text(transcript)
        if not normalized:
            return CommandMatch(action=None)

        if self.is_confirmation_phrase(normalized):
            return CommandMatch(action=ConfirmAction())
        if self.is_cancellation_phrase(normalized):
            return CommandMatch(action=CancelAction())

        wake_word_detected = self._contains_wake_word(normalized)
        command_text = normalized

        if wake_word_detected:
            command_text = self._strip_first_wake_word(normalized).strip()
            if not command_text:
                return CommandMatch(action=None, wake_word_detected=True, needs_followup=True)
        elif not armed:
            return CommandMatch(action=None)

        parsed_action = self._parse_action(command_text)
        if parsed_action is None and command_text:
            fallback_action = self._fallback_to_query(command_text, wake_word_detected=wake_word_detected, armed=armed)
            if fallback_action is not None:
                parsed_action = fallback_action

        return CommandMatch(
            action=parsed_action,
            wake_word_detected=wake_word_detected,
        )

    def is_confirmation_phrase(self, text: str) -> bool:
        return any(self._contains_phrase(text, word) for word in CONFIRM_WORDS)

    def is_cancellation_phrase(self, text: str) -> bool:
        return any(self._contains_phrase(text, word) for word in (*CANCEL_WORDS, *DIALOG_STOP_WORDS))

    def is_dialog_stop_phrase(self, text: str) -> bool:
        normalized = normalize_text(text)
        return any(self._contains_phrase(normalized, word) for word in DIALOG_STOP_WORDS)

    def _parse_action(self, text: str) -> VoiceAction | None:
        if self._is_screen_query(text):
            return DescribeScreenAction()

        if any(self._contains_phrase(text, word) for word in HELP_WORDS):
            return HelpAction()

        briefing_action = self._match_briefing_action(text)
        if briefing_action is not None:
            return briefing_action

        note_action = self._match_note_action(text)
        if note_action is not None:
            return note_action

        time_info_action = self._match_time_info_action(text)
        if time_info_action is not None:
            return time_info_action

        fun_action = self._match_fun_action(text)
        if fun_action is not None:
            return fun_action

        volume_action = self._match_volume_action(text)
        if volume_action is not None:
            return volume_action

        media_action = self._match_media_action(text)
        if media_action is not None:
            return media_action

        file_action = self._match_file_action(text)
        if file_action is not None:
            return file_action

        shell_action = self._match_shell_action(text)
        if shell_action is not None:
            return shell_action

        browser_automation_action = self._match_browser_automation_action(text)
        if browser_automation_action is not None:
            return browser_automation_action

        system_action = self._match_system_action(text)
        if system_action is not None:
            return system_action

        search_action = self._match_search_action(text)
        if search_action is not None:
            return search_action

        if self._is_browser_query(text):
            browser_action = self._parse_browser_query(text)
            if browser_action is not None:
                return browser_action

        match = re.match(self._open_pattern(), text)
        if match:
            raw_target = normalize_text(match.group("target"))
            if self._is_browser_query(raw_target):
                browser_action = self._parse_browser_query(raw_target)
                if browser_action is not None:
                    return browser_action

            target = self._clean_target(raw_target)
            action = self._parse_target_action(target, allow_custom_app=True)
            if action is not None:
                return action

        # Also support short follow-up phrases after wake word, e.g. "ютуб".
        direct_target = self._clean_target(text)
        return self._parse_target_action(direct_target)

    def _fallback_to_query(self, text: str, *, wake_word_detected: bool, armed: bool) -> AskAction | None:
        if not (wake_word_detected or armed):
            return None
        query = normalize_text(text)
        if len(query) < 3:
            return None
        return AskAction(query=query)

    def _is_screen_query(self, text: str) -> bool:
        if any(self._contains_phrase(text, phrase) for phrase in SCREEN_QUERY_WORDS):
            return True
        return "экран" in text and any(word in text for word in ("видишь", "опиши", "посмотри"))

    def _is_browser_query(self, target: str) -> bool:
        return (
            self._contains_phrase(target, "в браузере")
            or self._contains_phrase(target, "в браузер")
            or self._contains_phrase(target, "в браузере по умолчанию")
        )

    def _parse_browser_query(self, raw_target: str) -> VoiceAction | None:
        query = self._strip_browser_words(raw_target)
        query = self._strip_leading_action_words(query)
        if not query:
            return LaunchAppAction(app_id="browser_default", title="браузер")

        normalized_query = self._normalize_spoken_url(query)

        site_action = self._match_website(normalized_query)
        if site_action is not None:
            return site_action

        direct_url = self._to_url(normalized_query)
        if direct_url is not None:
            return OpenUrlAction(title=normalized_query, url=direct_url)

        return WebSearchAction(query=normalized_query)

    def _match_website(self, target: str, *, strict: bool = False) -> OpenUrlAction | None:
        title = self._find_target_key(target, WEBSITE_ALIASES, fuzzy=True, strict=strict)
        if title is None:
            return None
        config = WEBSITE_ALIASES[title]
        return OpenUrlAction(title=title, url=config["url"])

    def _match_app_action(self, target: str, *, strict: bool = False) -> LaunchAppAction | None:
        app_id = self._find_target_key(target, APP_ALIASES, fuzzy=True, strict=strict)
        if app_id is None:
            return None
        config = APP_ALIASES[app_id]
        return LaunchAppAction(app_id=app_id, title=config["title"])

    def _match_folder_action(self, target: str, *, strict: bool = False) -> OpenFolderAction | None:
        folder_id = self._find_target_key(target, FOLDER_ALIASES, fuzzy=True, strict=strict)
        if folder_id is None:
            return None
        config = FOLDER_ALIASES[folder_id]
        return OpenFolderAction(folder_id=folder_id, title=config["title"])

    def _match_system_action(self, text: str) -> SystemAction | None:
        command_id = self._find_target_key(text, SYSTEM_ALIASES)
        if command_id is None:
            return None
        config = SYSTEM_ALIASES[command_id]
        return SystemAction(command=command_id, title=config["title"])

    def _match_search_action(self, text: str) -> WebSearchAction | None:
        search_verbs_pattern = "|".join(re.escape(word) for word in SEARCH_VERBS)
        open_pattern = self._open_pattern()

        direct_match = re.match(rf"^(?:{search_verbs_pattern})\s+(?P<query>.+)$", text)
        if direct_match:
            query = self._clean_search_query(direct_match.group("query"))
            if query:
                return WebSearchAction(query=query)

        open_match = re.match(open_pattern, text)
        if open_match:
            target = self._clean_target(open_match.group("target"))
            search_target_match = re.match(rf"^(?:{search_verbs_pattern})\s+(?P<query>.+)$", target)
            if search_target_match:
                query = self._clean_search_query(search_target_match.group("query"))
                if query:
                    return WebSearchAction(query=query)
        return None

    def _match_note_action(self, text: str) -> VoiceAction | None:
        if any(self._contains_phrase(text, phrase) for phrase in NOTE_LIST_WORDS):
            return ListNotesAction()
        if any(self._contains_phrase(text, phrase) for phrase in NOTE_CLEAR_WORDS):
            return ClearNotesAction()

        for prefix in NOTE_ADD_PREFIXES:
            if text.startswith(prefix):
                note_text = text[len(prefix) :].strip()
                if note_text:
                    return AddNoteAction(text=note_text)
                return None
        return None

    def _match_time_info_action(self, text: str) -> TimeInfoAction | None:
        if any(self._contains_phrase(text, phrase) for phrase in TIME_QUERY_WORDS):
            return TimeInfoAction(mode="time")
        if any(self._contains_phrase(text, phrase) for phrase in DATE_QUERY_WORDS):
            return TimeInfoAction(mode="date")
        return None

    def _match_briefing_action(self, text: str) -> AskAction | None:
        if any(self._contains_phrase(text, phrase) for phrase in USD_RATE_WORDS):
            return AskAction(query="Курс доллара к рублю на сегодня, кратко.")
        if any(self._contains_phrase(text, phrase) for phrase in EUR_RATE_WORDS):
            return AskAction(query="Курс евро к рублю на сегодня, кратко.")
        if any(self._contains_phrase(text, phrase) for phrase in NEWS_QUERY_WORDS):
            return AskAction(query="Дай краткую сводку главных новостей за сегодня.")
        return None

    def _match_fun_action(self, text: str) -> FunAction | None:
        if any(self._contains_phrase(text, phrase) for phrase in JOKE_WORDS):
            return FunAction(mode="joke")
        if any(self._contains_phrase(text, phrase) for phrase in COIN_WORDS):
            return FunAction(mode="coin")
        if any(self._contains_phrase(text, phrase) for phrase in DICE_WORDS):
            return FunAction(mode="dice")
        return None

    def _match_volume_action(self, text: str) -> VolumeAction | None:
        if (
            self._contains_phrase(text, "громче")
            or self._contains_phrase(text, "сделай громче")
            or self._contains_phrase(text, "увеличь громкость")
            or self._contains_phrase(text, "прибавь громкость")
        ):
            return VolumeAction(mode="up")
        if (
            self._contains_phrase(text, "тише")
            or self._contains_phrase(text, "сделай тише")
            or self._contains_phrase(text, "уменьши громкость")
            or self._contains_phrase(text, "убавь громкость")
        ):
            return VolumeAction(mode="down")
        if self._contains_phrase(text, "без звука") or self._contains_phrase(text, "выключи звук"):
            return VolumeAction(mode="mute")
        if self._contains_phrase(text, "включи звук"):
            return VolumeAction(mode="unmute")

        level_match = re.match(
            r"^(?:установи |сделай |поставь )?(?:громкость|volume)(?: на)? (?P<level>\d{1,3})(?: ?процентов?)?$",
            text,
        )
        if level_match:
            level = int(level_match.group("level"))
            level = max(0, min(100, level))
            return VolumeAction(mode="set", level=level)
        return None

    def _match_media_action(self, text: str) -> MediaControlAction | None:
        if any(self._contains_phrase(text, phrase) for phrase in MEDIA_NEXT_WORDS):
            return MediaControlAction(mode="next")
        if any(self._contains_phrase(text, phrase) for phrase in MEDIA_PREV_WORDS):
            return MediaControlAction(mode="previous")
        if any(self._contains_phrase(text, phrase) for phrase in MEDIA_STOP_WORDS):
            return MediaControlAction(mode="stop")
        if any(self._contains_phrase(text, phrase) for phrase in MEDIA_PLAY_PAUSE_WORDS):
            return MediaControlAction(mode="play_pause")
        return None

    def _match_file_action(self, text: str) -> VoiceAction | None:
        open_match = re.match(r"^(?:открой|open)\s+(?:файл|путь|path)\s+(?P<path>.+)$", text)
        if open_match:
            return OpenPathAction(path=open_match.group("path").strip())

        find_match = re.match(
            r"^(?:найди|поищи|find)\s+(?:файл|папку|folder|file|путь|path)\s+(?P<query>[a-zа-я0-9._ -]+?)"
            r"(?:\s+в\s+(?P<root>.+))?$",
            text,
        )
        if find_match:
            query = (find_match.group("query") or "").strip()
            root = (find_match.group("root") or "").strip() or None
            if query:
                return FindPathAction(query=query, root=root)

        copy_match = re.match(
            r"^(?:скопируй|copy)\s+(?P<src>.+?)\s+(?:в|to)\s+(?P<dst>.+)$",
            text,
        )
        if copy_match:
            source = copy_match.group("src").strip()
            destination = copy_match.group("dst").strip()
            if source and destination:
                return CopyPathAction(source=source, destination=destination)

        move_match = re.match(
            r"^(?:перемести|move)\s+(?P<src>.+?)\s+(?:в|to)\s+(?P<dst>.+)$",
            text,
        )
        if move_match:
            source = move_match.group("src").strip()
            destination = move_match.group("dst").strip()
            if source and destination:
                return MovePathAction(source=source, destination=destination)

        delete_match = re.match(
            r"^(?:удали|delete|remove)\s+(?:(?P<kind>файл|папку|folder|file)\s+)?(?P<path>.+)$",
            text,
        )
        if delete_match:
            target = delete_match.group("path").strip()
            kind = (delete_match.group("kind") or "").strip()
            recursive = kind in {"папку", "folder"}
            if target:
                return DeletePathAction(path=target, recursive=recursive)
        return None

    def _match_shell_action(self, text: str) -> RunShellCommandAction | None:
        shell_match = re.match(
            r"^(?:выполни команду|run shell|shell)\s+(?P<cmd>.+)$",
            text,
        )
        if shell_match:
            command = shell_match.group("cmd").strip()
            if command:
                return RunShellCommandAction(command=command)
        return None

    def _match_browser_automation_action(self, text: str) -> BrowserAutomationAction | None:
        search_match = re.match(
            r"^(?:браузер поиск|browser search)\s+(?P<query>.+)$",
            text,
        )
        if search_match:
            query = search_match.group("query").strip()
            if query:
                return BrowserAutomationAction(action="search", query=query)

        open_match = re.match(
            r"^(?:браузер открой|browser open)\s+(?P<url>.+)$",
            text,
        )
        if open_match:
            url = open_match.group("url").strip()
            if url:
                return BrowserAutomationAction(action="open", url=self._to_url(url) or url)
        return None

    def _parse_target_action(self, target: str, *, allow_custom_app: bool = False) -> VoiceAction | None:
        if not target:
            return None

        target = self._normalize_spoken_url(target)

        if self._matches_any_alias(target, FILE_MANAGER_ALIASES):
            return OpenFileManagerAction()

        if self._is_folder_request(target):
            folder_action = self._match_folder_action(self._strip_folder_hints(target), strict=True)
            if folder_action is not None:
                return folder_action

        app_action = self._match_app_action(target, strict=True)
        if app_action is not None:
            return app_action

        folder_action = self._match_folder_action(target, strict=True)
        if folder_action is not None:
            return folder_action

        site_action = self._match_website(target, strict=True)
        if site_action is not None:
            return site_action

        if target.startswith("сайт "):
            target = target.replace("сайт ", "", 1).strip()

        direct_url = self._to_url(target)
        if direct_url is not None:
            return OpenUrlAction(title=target, url=direct_url)

        if allow_custom_app and self._looks_like_custom_app_name(target):
            return LaunchAppAction(app_id=f"custom::{target}", title=target)

        return None

    @staticmethod
    def _open_pattern() -> str:
        verbs = "|".join(re.escape(verb) for verb in OPEN_VERBS)
        return rf"^(?:{verbs})\s+(?P<target>.+)$"

    @staticmethod
    def _clean_target(target: str) -> str:
        parts = [part for part in target.split() if part not in FILLER_WORDS]
        cleaned = " ".join(parts).strip()
        return normalize_text(cleaned)

    @staticmethod
    def _clean_search_query(query: str) -> str:
        query = query.replace("в интернете", " ").replace("в google", " ").replace("в гугле", " ")
        query = re.sub(r"\s+", " ", query)
        return query.strip()

    @staticmethod
    def _contains_phrase(text: str, phrase: str) -> bool:
        return re.search(rf"(^|[^a-zа-я0-9]){re.escape(phrase)}($|[^a-zа-я0-9])", text) is not None

    @staticmethod
    def _matches_any_alias(target: str, aliases: tuple[str, ...]) -> bool:
        for alias in aliases:
            if CommandParser._contains_phrase(target, alias):
                return True
        return False

    @staticmethod
    def _matches_strict_target_alias(target: str, alias: str) -> bool:
        clean_target = normalize_text(target)
        clean_alias = normalize_text(alias)
        if not clean_target or not clean_alias:
            return False
        if clean_target == clean_alias:
            return True
        target_tokens = [token for token in clean_target.split() if token]
        alias_tokens = [token for token in clean_alias.split() if token]
        if len(target_tokens) != len(alias_tokens):
            return False
        return target_tokens == alias_tokens

    @staticmethod
    def _find_target_key(
        target: str,
        mapping: dict[str, dict[str, str | tuple[str, ...]]],
        *,
        fuzzy: bool = False,
        strict: bool = False,
    ) -> str | None:
        target_tokens = normalize_text(target).split()
        strict_fuzzy_enabled = fuzzy and (not strict or len(target_tokens) <= 3)
        best_fuzzy_id: str | None = None
        best_fuzzy_score = 0.0

        for target_id, config in mapping.items():
            aliases = config["aliases"]
            if not isinstance(aliases, tuple):
                continue
            if strict and any(CommandParser._matches_strict_target_alias(target, alias) for alias in aliases):
                return target_id
            if not strict and CommandParser._matches_any_alias(target, aliases):
                return target_id
            if not strict_fuzzy_enabled:
                continue
            for alias in aliases:
                score = CommandParser._alias_similarity(target, alias)
                if score > best_fuzzy_score:
                    best_fuzzy_score = score
                    best_fuzzy_id = target_id

        if strict_fuzzy_enabled and best_fuzzy_id and best_fuzzy_score >= FUZZY_ALIAS_THRESHOLD:
            return best_fuzzy_id
        return None

    @staticmethod
    def _alias_similarity(target: str, alias: str) -> float:
        clean_target = normalize_text(target)
        clean_alias = normalize_text(alias)
        if clean_target == clean_alias:
            return 1.0

        alias_compact = clean_alias.replace(" ", "")
        target_compact = clean_target.replace(" ", "")
        if len(alias_compact) < MIN_FUZZY_ALIAS_LENGTH:
            return 0.0

        if alias_compact in target_compact or target_compact in alias_compact:
            return 0.97

        best_score = SequenceMatcher(None, clean_target, clean_alias).ratio()
        best_score = max(best_score, SequenceMatcher(None, target_compact, alias_compact).ratio())

        target_tokens = clean_target.split()
        alias_tokens = clean_alias.split()
        if not target_tokens or not alias_tokens:
            return best_score

        window_size_base = len(alias_tokens)
        for window_size in {window_size_base - 1, window_size_base, window_size_base + 1}:
            if window_size < 1 or window_size > len(target_tokens):
                continue
            for index in range(len(target_tokens) - window_size + 1):
                candidate = " ".join(target_tokens[index : index + window_size])
                score = SequenceMatcher(None, candidate, clean_alias).ratio()
                if score > best_score:
                    best_score = score

        return best_score

    @staticmethod
    def _to_url(target: str) -> str | None:
        if target.startswith(("http://", "https://")):
            return target
        if re.match(r"^[a-z0-9.-]+\.[a-z]{2,}(/[^\s]*)?$", target):
            return f"https://{target}"
        return None

    def _contains_wake_word(self, text: str) -> bool:
        return any(self._is_wake_token(token) for token in text.split())

    def _strip_first_wake_word(self, text: str) -> str:
        tokens = text.split()
        for index, token in enumerate(tokens):
            if self._is_wake_token(token):
                updated_tokens = tokens[:index] + tokens[index + 1 :]
                return normalize_text(" ".join(updated_tokens))
        return normalize_text(text)

    @staticmethod
    def _is_folder_request(text: str) -> bool:
        return any(CommandParser._contains_phrase(text, word) for word in FOLDER_HINT_WORDS)

    @staticmethod
    def _strip_folder_hints(text: str) -> str:
        parts = [part for part in text.split() if part not in FOLDER_HINT_WORDS]
        return " ".join(parts).strip()

    @staticmethod
    def _strip_browser_words(text: str) -> str:
        value = text
        patterns = (
            r"\bв браузере по умолчанию\b",
            r"\bв браузере\b",
            r"\bв браузер\b",
            r"\bбраузере\b",
            r"\bбраузер\b",
            r"\bпо умолчанию\b",
        )
        for pattern in patterns:
            value = re.sub(pattern, " ", value)
        value = re.sub(r"\s+", " ", value).strip()
        return value

    @staticmethod
    def _strip_leading_action_words(text: str) -> str:
        if not text:
            return text
        verbs = "|".join(re.escape(word) for word in OPEN_VERBS + SEARCH_VERBS)
        return re.sub(rf"^(?:{verbs})(?:\s+|$)", "", text).strip()

    @staticmethod
    def _normalize_spoken_url(text: str) -> str:
        value = text
        spoken_replacements = (
            ("точка ком", ".com"),
            ("точка ру", ".ru"),
            ("точка нет", ".net"),
            ("точка орг", ".org"),
            ("точка io", ".io"),
            ("точка ai", ".ai"),
            ("дот ком", ".com"),
            ("дот ру", ".ru"),
            ("слэш", "/"),
            ("slash", "/"),
        )
        for source, destination in spoken_replacements:
            value = re.sub(rf"(^| ){re.escape(source)}($| )", f" {destination} ", value)

        value = re.sub(r"\s+точка\s+", ".", value)
        value = re.sub(r"\s+точка", ".", value)
        value = re.sub(r"\s*\.\s*", ".", value)
        value = re.sub(r"\s*/\s*", "/", value)
        value = re.sub(r"\s+", " ", value).strip()

        if "." in value:
            value = value.replace(" ", "")
        return value

    def _looks_like_custom_app_name(self, target: str) -> bool:
        value = normalize_text(target)
        if not value or len(value) < 2 or len(value) > 48:
            return False
        if "?" in value:
            return False
        blocked_fragments = (
            "сколько",
            "почему",
            "зачем",
            "как ",
            "что ",
            "кто ",
            "когда ",
            "где ",
        )
        if any(fragment in value for fragment in blocked_fragments):
            return False
        return bool(re.search(r"[a-zа-я0-9]", value))

    def _is_wake_token(self, token: str) -> bool:
        if token in self._wake_words:
            return True
        return any(
            self._first_char_compatible(token, wake_word) and self._distance_at_most_one(token, wake_word)
            for wake_word in self._wake_words
        )

    @staticmethod
    def _first_char_compatible(a: str, b: str) -> bool:
        if not a or not b:
            return False
        first_a = a[0]
        first_b = b[0]
        if first_a == first_b:
            return True
        return (first_a, first_b) in {("э", "е"), ("е", "э")}

    @staticmethod
    def _distance_at_most_one(a: str, b: str) -> bool:
        if a == b:
            return True
        if abs(len(a) - len(b)) > 1:
            return False

        if len(a) > len(b):
            a, b = b, a

        index_a = 0
        index_b = 0
        edits = 0

        while index_a < len(a) and index_b < len(b):
            if a[index_a] == b[index_b]:
                index_a += 1
                index_b += 1
                continue

            edits += 1
            if edits > 1:
                return False

            if len(a) == len(b):
                index_a += 1
            index_b += 1

        if index_b < len(b) or index_a < len(a):
            edits += 1

        return edits <= 1
