from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import platform
import random
import shutil
import subprocess
import tempfile
from typing import Literal
from urllib.parse import quote_plus
import webbrowser

from lisa_voice.capabilities import CapabilityHub
from lisa_voice.internet import InternetAgent
from lisa_voice.notes import NoteStore


@dataclass(frozen=True)
class OpenFileManagerAction:
    target_name: str = "file_manager"


@dataclass(frozen=True)
class OpenUrlAction:
    title: str
    url: str


@dataclass(frozen=True)
class LaunchAppAction:
    app_id: str
    title: str


@dataclass(frozen=True)
class OpenFolderAction:
    folder_id: str
    title: str


@dataclass(frozen=True)
class WebSearchAction:
    query: str


@dataclass(frozen=True)
class AskAction:
    query: str


@dataclass(frozen=True)
class DescribeScreenAction:
    pass


@dataclass(frozen=True)
class SystemAction:
    command: str
    title: str


@dataclass(frozen=True)
class HelpAction:
    pass


@dataclass(frozen=True)
class ConfirmAction:
    pass


@dataclass(frozen=True)
class CancelAction:
    pass


@dataclass(frozen=True)
class AddNoteAction:
    text: str


@dataclass(frozen=True)
class ListNotesAction:
    pass


@dataclass(frozen=True)
class ClearNotesAction:
    pass


@dataclass(frozen=True)
class TimeInfoAction:
    mode: Literal["time", "date"]


@dataclass(frozen=True)
class FunAction:
    mode: Literal["joke", "coin", "dice"]


@dataclass(frozen=True)
class VolumeAction:
    mode: Literal["up", "down", "mute", "unmute", "set"]
    level: int | None = None


@dataclass(frozen=True)
class MediaControlAction:
    mode: Literal["play_pause", "next", "previous", "stop"]


@dataclass(frozen=True)
class OpenPathAction:
    path: str


@dataclass(frozen=True)
class FindPathAction:
    query: str
    root: str | None = None


@dataclass(frozen=True)
class CopyPathAction:
    source: str
    destination: str
    overwrite: bool = False


@dataclass(frozen=True)
class MovePathAction:
    source: str
    destination: str
    overwrite: bool = False


@dataclass(frozen=True)
class DeletePathAction:
    path: str
    recursive: bool = False


@dataclass(frozen=True)
class RunShellCommandAction:
    command: str


@dataclass(frozen=True)
class BrowserAutomationAction:
    action: str
    url: str | None = None
    query: str | None = None
    selector: str | None = None
    text: str | None = None


VoiceAction = (
    OpenFileManagerAction
    | OpenUrlAction
    | LaunchAppAction
    | OpenFolderAction
    | WebSearchAction
    | AskAction
    | DescribeScreenAction
    | SystemAction
    | HelpAction
    | ConfirmAction
    | CancelAction
    | AddNoteAction
    | ListNotesAction
    | ClearNotesAction
    | TimeInfoAction
    | FunAction
    | VolumeAction
    | MediaControlAction
    | OpenPathAction
    | FindPathAction
    | CopyPathAction
    | MovePathAction
    | DeletePathAction
    | RunShellCommandAction
    | BrowserAutomationAction
)


def action_category(action: VoiceAction) -> str:
    if isinstance(action, SystemAction):
        return "system"
    if isinstance(action, (OpenFileManagerAction, LaunchAppAction)):
        return "apps"
    if isinstance(action, (OpenUrlAction, WebSearchAction)):
        return "web"
    if isinstance(action, OpenFolderAction):
        return "files"
    if isinstance(action, (OpenPathAction, FindPathAction, CopyPathAction, MovePathAction, DeletePathAction)):
        return "files"
    if isinstance(action, (AddNoteAction, ListNotesAction, ClearNotesAction)):
        return "notes"
    if isinstance(action, (MediaControlAction, VolumeAction)):
        return "media"
    if isinstance(action, RunShellCommandAction):
        return "system"
    if isinstance(action, BrowserAutomationAction):
        return "smart_actions"
    if isinstance(action, AskAction):
        return "llm_fallback"
    if isinstance(action, DescribeScreenAction):
        return "smart_actions"
    return "other"


@dataclass(frozen=True)
class ExecutionResult:
    success: bool
    message: str


class ActionExecutor:
    """Executes parsed voice commands on the current platform."""

    def __init__(
        self,
        internet_agent: InternetAgent | None = None,
        notes_store: NoteStore | None = None,
        capabilities: CapabilityHub | None = None,
    ) -> None:
        self.internet_agent = internet_agent or InternetAgent()
        self.notes_store = notes_store or NoteStore()
        self.capabilities = capabilities or CapabilityHub()

    def execute(self, action: VoiceAction) -> ExecutionResult:
        self.capabilities.inc_metric("commands_total")
        self.capabilities.inc_metric(f"commands_{action_category(action)}_total")
        if isinstance(action, OpenFileManagerAction):
            return self._open_file_manager()
        if isinstance(action, OpenUrlAction):
            return self._open_url(action.title, action.url)
        if isinstance(action, LaunchAppAction):
            return self._launch_app(action)
        if isinstance(action, OpenFolderAction):
            return self._open_folder(action)
        if isinstance(action, WebSearchAction):
            return self._search_web(action)
        if isinstance(action, AskAction):
            return self._ask_anything(action)
        if isinstance(action, DescribeScreenAction):
            return self._describe_screen()
        if isinstance(action, SystemAction):
            return self._run_system_command(action)
        if isinstance(action, AddNoteAction):
            return self._add_note(action)
        if isinstance(action, ListNotesAction):
            return self._list_notes()
        if isinstance(action, ClearNotesAction):
            return self._clear_notes()
        if isinstance(action, TimeInfoAction):
            return self._time_info(action)
        if isinstance(action, FunAction):
            return self._fun_action(action)
        if isinstance(action, VolumeAction):
            return self._volume_action(action)
        if isinstance(action, MediaControlAction):
            return self._media_control(action)
        if isinstance(action, OpenPathAction):
            return self._open_path(action)
        if isinstance(action, FindPathAction):
            return self._find_path(action)
        if isinstance(action, CopyPathAction):
            return self._copy_path(action)
        if isinstance(action, MovePathAction):
            return self._move_path(action)
        if isinstance(action, DeletePathAction):
            return self._delete_path(action)
        if isinstance(action, RunShellCommandAction):
            return self._run_shell_command(action)
        if isinstance(action, BrowserAutomationAction):
            return self._browser_automation_action(action)
        if isinstance(action, HelpAction):
            return ExecutionResult(
                True,
                (
                    "Доступно: открытие сайтов/приложений/папок, свободные вопросы, "
                    "поиск в интернете, описание экрана, заметки, дата/время, шутки, "
                    "монетка/кубик, громкость, медиа-контроль, блокировка, рабочий стол, сон, "
                    "перезагрузка, выключение."
                ),
            )
        if isinstance(action, (ConfirmAction, CancelAction)):
            return ExecutionResult(False, "Служебная команда.")
        return ExecutionResult(False, "Неизвестная команда.")

    def poll_due_notifications(self) -> list[str]:
        return self.capabilities.poll_due_notifications()

    def get_health(self) -> dict[str, object]:
        return self.capabilities.health()

    def get_metrics(self) -> dict[str, object]:
        return self.capabilities.metrics_snapshot()

    def run_housekeeping(self) -> list[str]:
        return self.capabilities.run_housekeeping()

    def _open_url(self, title: str, url: str) -> ExecutionResult:
        opened = webbrowser.open(url, new=2)
        if opened:
            return ExecutionResult(True, f"Открываю {title}.")
        return ExecutionResult(False, f"Не удалось открыть {title}.")

    def _open_file_manager(self) -> ExecutionResult:
        system_name = platform.system()

        if system_name == "Windows":
            subprocess.Popen(["explorer.exe"])
            return ExecutionResult(True, "Открываю Проводник.")

        if system_name == "Darwin":
            subprocess.Popen(["open", "-a", "Finder"])
            return ExecutionResult(True, "Открываю Finder.")

        return ExecutionResult(
            False,
            f"Текущая ОС {system_name} не поддерживается этой командой.",
        )

    def _launch_app(self, action: LaunchAppAction) -> ExecutionResult:
        system_name = platform.system()
        if action.app_id == "browser_default":
            return self._open_url("браузер", "about:blank")
        if action.app_id.startswith("custom::"):
            custom_name = action.app_id.split("::", 1)[1].strip()
            return self._launch_custom_app(custom_name, action.title)

        if system_name == "Darwin":
            return self._launch_macos_app(action)
        if system_name == "Windows":
            return self._launch_windows_app(action)
        return ExecutionResult(False, f"ОС {system_name} не поддерживается.")

    def _launch_custom_app(self, app_name: str, display_title: str) -> ExecutionResult:
        target_name = app_name.strip()
        if not target_name:
            return ExecutionResult(False, "Не указано имя приложения.")

        system_name = platform.system()
        if system_name == "Darwin":
            if self._run_command(["open", "-a", target_name]):
                return ExecutionResult(True, f"Открываю {display_title}.")
            return ExecutionResult(False, f"Не удалось открыть {display_title}.")

        if system_name == "Windows":
            attempts = [
                ["cmd", "/c", "start", "", target_name],
                ["powershell.exe", "-NoProfile", "-Command", f"Start-Process -FilePath '{target_name}'"],
            ]
            for command in attempts:
                if self._spawn(command):
                    return ExecutionResult(True, f"Открываю {display_title}.")
            return ExecutionResult(False, f"Не удалось открыть {display_title}.")

        return ExecutionResult(False, f"ОС {system_name} не поддерживается.")

    def _launch_macos_app(self, action: LaunchAppAction) -> ExecutionResult:
        commands: dict[str, list[str]] = {
            "chrome": ["open", "-a", "Google Chrome"],
            "safari": ["open", "-a", "Safari"],
            "firefox": ["open", "-a", "Firefox"],
            "terminal": ["open", "-a", "Terminal"],
            "settings": ["open", "x-apple.systempreferences:"],
            "calculator": ["open", "-a", "Calculator"],
            "notes": ["open", "-a", "Notes"],
            "calendar": ["open", "-a", "Calendar"],
            "mail": ["open", "-a", "Mail"],
            "music": ["open", "-a", "Music"],
            "messages": ["open", "-a", "Messages"],
            "app_store": ["open", "-a", "App Store"],
            "activity_monitor": ["open", "-a", "Activity Monitor"],
            "textedit": ["open", "-a", "TextEdit"],
            "preview": ["open", "-a", "Preview"],
            "photos": ["open", "-a", "Photos"],
            "camera": ["open", "-a", "Photo Booth"],
            "steam": ["open", "-a", "Steam"],
            "vscode": ["open", "-a", "Visual Studio Code"],
        }

        command = commands.get(action.app_id)
        if command is None:
            return ExecutionResult(False, f"Команда '{action.title}' не поддерживается на macOS.")
        if self._run_command(command):
            return ExecutionResult(True, f"Открываю {action.title}.")
        if action.app_id == "steam":
            return self._open_url("Steam Web", "https://store.steampowered.com")
        return ExecutionResult(False, f"Не удалось открыть {action.title}.")

    def _launch_windows_app(self, action: LaunchAppAction) -> ExecutionResult:
        commands: dict[str, list[list[str]]] = {
            "chrome": [["chrome.exe"], ["cmd", "/c", "start", "", "chrome"]],
            "edge": [["cmd", "/c", "start", "", "microsoft-edge:"]],
            "firefox": [["firefox.exe"]],
            "terminal": [["wt.exe"], ["powershell.exe"]],
            "powershell": [["powershell.exe"]],
            "cmd": [["cmd.exe"]],
            "settings": [["cmd", "/c", "start", "", "ms-settings:"]],
            "calculator": [["calc.exe"]],
            "notes": [["notepad.exe"]],
            "notepad": [["notepad.exe"]],
            "calendar": [["cmd", "/c", "start", "", "outlookcal:"]],
            "mail": [["cmd", "/c", "start", "", "mailto:"]],
            "music": [["cmd", "/c", "start", "", "mswindowsmusic:"]],
            "task_manager": [["taskmgr.exe"]],
            "control_panel": [["control.exe"]],
            "paint": [["mspaint.exe"]],
            "snipping_tool": [["SnippingTool.exe"], ["snippingtool.exe"]],
            "photos": [["cmd", "/c", "start", "", "ms-photos:"]],
            "camera": [["cmd", "/c", "start", "", "microsoft.windows.camera:"]],
            "steam": [["steam.exe"], ["cmd", "/c", "start", "", "steam://open/main"]],
            "vscode": [
                ["code"],
                ["cmd", "/c", "start", "", "code"],
                ["powershell.exe", "-NoProfile", "-Command", "Start-Process -FilePath 'code'"],
            ],
        }

        alternatives = commands.get(action.app_id)
        if alternatives is None:
            return ExecutionResult(False, f"Команда '{action.title}' не поддерживается на Windows 11.")
        for command in alternatives:
            if self._spawn(command):
                return ExecutionResult(True, f"Открываю {action.title}.")
        if action.app_id == "steam":
            return self._open_url("Steam Web", "https://store.steampowered.com")
        return ExecutionResult(False, f"Не удалось открыть {action.title}.")

    def _open_folder(self, action: OpenFolderAction) -> ExecutionResult:
        system_name = platform.system()
        path = self._resolve_folder_path(action.folder_id)
        if path is None:
            return ExecutionResult(False, f"Папка '{action.title}' не поддерживается.")
        if not path.exists():
            return ExecutionResult(False, f"Папка '{action.title}' не найдена.")

        if system_name == "Windows":
            if self._spawn(["explorer.exe", str(path)]):
                return ExecutionResult(True, f"Открываю папку {action.title}.")
            return ExecutionResult(False, f"Не удалось открыть папку {action.title}.")
        if system_name == "Darwin":
            if self._spawn(["open", str(path)]):
                return ExecutionResult(True, f"Открываю папку {action.title}.")
            return ExecutionResult(False, f"Не удалось открыть папку {action.title}.")
        return ExecutionResult(False, f"ОС {system_name} не поддерживается.")

    def _open_path(self, action: OpenPathAction) -> ExecutionResult:
        target = Path(action.path).expanduser()
        if not target.exists():
            return ExecutionResult(False, "Файл или папка не найдены.")
        system_name = platform.system()
        if system_name == "Windows":
            if self._spawn(["explorer.exe", str(target)]):
                return ExecutionResult(True, f"Открываю {target.name or str(target)}.")
            return ExecutionResult(False, "Не удалось открыть путь.")
        if system_name == "Darwin":
            if self._spawn(["open", str(target)]):
                return ExecutionResult(True, f"Открываю {target.name or str(target)}.")
            return ExecutionResult(False, "Не удалось открыть путь.")
        return ExecutionResult(False, f"ОС {system_name} не поддерживается.")

    def _find_path(self, action: FindPathAction) -> ExecutionResult:
        query = action.query.strip().lower()
        if not query:
            return ExecutionResult(False, "Пустой запрос поиска файла.")
        root = Path(action.root).expanduser().resolve() if action.root else Path.home().resolve()
        if not root.exists():
            return ExecutionResult(False, f"Папка поиска не найдена: {root}")
        matches: list[Path] = []
        for path in root.rglob("*"):
            if len(matches) >= 8:
                break
            try:
                name = path.name.lower()
            except Exception:
                continue
            if query in name:
                matches.append(path)
        if not matches:
            return ExecutionResult(False, "Совпадения не найдены.")
        lines = ["Найдено:"]
        for index, path in enumerate(matches, start=1):
            lines.append(f"{index}. {path}")
        return ExecutionResult(True, " ".join(lines))

    def _copy_path(self, action: CopyPathAction) -> ExecutionResult:
        source = Path(action.source).expanduser()
        destination = Path(action.destination).expanduser()
        if not source.exists():
            return ExecutionResult(False, "Источник не найден.")
        if destination.exists() and not action.overwrite:
            return ExecutionResult(False, "Файл назначения уже существует.")
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                if destination.exists() and action.overwrite:
                    shutil.rmtree(destination)
                shutil.copytree(source, destination)
            else:
                shutil.copy2(source, destination)
        except Exception as error:
            return ExecutionResult(False, f"Ошибка копирования: {error}")
        return ExecutionResult(True, "Копирование выполнено.")

    def _move_path(self, action: MovePathAction) -> ExecutionResult:
        source = Path(action.source).expanduser()
        destination = Path(action.destination).expanduser()
        if not source.exists():
            return ExecutionResult(False, "Источник не найден.")
        if destination.exists() and not action.overwrite:
            return ExecutionResult(False, "Файл назначения уже существует.")
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists() and action.overwrite:
                if destination.is_dir():
                    shutil.rmtree(destination)
                else:
                    destination.unlink()
            shutil.move(str(source), str(destination))
        except Exception as error:
            return ExecutionResult(False, f"Ошибка перемещения: {error}")
        return ExecutionResult(True, "Перемещение выполнено.")

    def _delete_path(self, action: DeletePathAction) -> ExecutionResult:
        target = Path(action.path).expanduser()
        if not target.exists():
            return ExecutionResult(False, "Путь для удаления не найден.")
        try:
            if target.is_dir():
                if not action.recursive:
                    return ExecutionResult(False, "Для папки нужен рекурсивный режим удаления.")
                shutil.rmtree(target)
            else:
                target.unlink()
        except Exception as error:
            return ExecutionResult(False, f"Ошибка удаления: {error}")
        return ExecutionResult(True, "Удаление выполнено.")

    def _run_shell_command(self, action: RunShellCommandAction) -> ExecutionResult:
        command = action.command.strip()
        if not command:
            return ExecutionResult(False, "Shell-команда пустая.")
        try:
            completed = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except Exception as error:
            return ExecutionResult(False, f"Shell ошибка: {error}")
        output = (completed.stdout or completed.stderr or "").strip()
        output = output[:420]
        if completed.returncode != 0:
            details = f" ({output})" if output else ""
            return ExecutionResult(False, f"Команда завершилась с кодом {completed.returncode}{details}")
        if output:
            return ExecutionResult(True, f"Команда выполнена: {output}")
        return ExecutionResult(True, "Команда выполнена.")

    def _browser_automation_action(self, action: BrowserAutomationAction) -> ExecutionResult:
        message = self.capabilities.browser_action(
            action=action.action,
            url=action.url,
            query=action.query,
            selector=action.selector,
            text=action.text,
        )
        success = not message.lower().startswith(("ошибка", "не удалось"))
        return ExecutionResult(success, message)

    def _search_web(self, action: WebSearchAction) -> ExecutionResult:
        query = action.query.strip()
        if not query:
            return ExecutionResult(False, "Запрос для поиска пустой.")
        url = f"https://www.google.com/search?q={quote_plus(query)}"
        return self._open_url(f"поиск: {query}", url)

    def _ask_anything(self, action: AskAction) -> ExecutionResult:
        query = action.query.strip()
        if not query:
            return ExecutionResult(False, "Вопрос пустой.")
        try:
            answer = self.internet_agent.answer(query, tool_runner=self._run_ai_tool)
        except Exception as error:
            return ExecutionResult(False, f"Ошибка интернет-запроса: {error}")
        if not answer:
            return ExecutionResult(False, "Не удалось получить ответ.")
        return ExecutionResult(True, answer)

    def _run_ai_tool(self, tool_name: str, arguments: dict[str, object]) -> str:
        name = tool_name.strip()
        self.capabilities.inc_metric("tool_calls_total")
        if name == "open_url":
            url = str(arguments.get("url", "")).strip()
            title = str(arguments.get("title", "")).strip() or "сайт"
            if not url:
                return "Ошибка: не передан url."
            return self.execute(OpenUrlAction(title=title, url=url)).message

        if name == "search_web":
            query = str(arguments.get("query", "")).strip()
            if not query:
                return "Ошибка: не передан query."
            return self.execute(WebSearchAction(query=query)).message

        if name == "open_file_manager":
            return self.execute(OpenFileManagerAction()).message

        if name == "launch_app":
            app_id = str(arguments.get("app_id", "")).strip().lower()
            if not app_id:
                return "Ошибка: не передан app_id."
            return self.execute(LaunchAppAction(app_id=app_id, title=app_id)).message

        if name == "open_folder":
            folder_id = str(arguments.get("folder_id", "")).strip().lower()
            if not folder_id:
                return "Ошибка: не передан folder_id."
            return self.execute(OpenFolderAction(folder_id=folder_id, title=folder_id)).message

        if name == "describe_screen":
            return self.execute(DescribeScreenAction()).message

        if name == "add_note":
            text = str(arguments.get("text", "")).strip()
            if not text:
                return "Ошибка: не передан text."
            return self.execute(AddNoteAction(text=text)).message

        if name == "list_notes":
            return self.execute(ListNotesAction()).message

        if name == "clear_notes":
            return self.execute(ClearNotesAction()).message

        if name == "get_time":
            return self.execute(TimeInfoAction(mode="time")).message

        if name == "get_date":
            return self.execute(TimeInfoAction(mode="date")).message

        if name == "set_preference":
            key = str(arguments.get("key", "")).strip()
            value = str(arguments.get("value", "")).strip()
            return self.capabilities.set_preference(key, value)

        if name == "get_preference":
            key = str(arguments.get("key", "")).strip()
            return self.capabilities.get_preference(key)

        if name == "list_preferences":
            return self.capabilities.list_preferences()

        if name == "set_language":
            lang = str(arguments.get("lang", "")).strip()
            message = self.capabilities.set_language(lang)
            normalized = lang.strip().lower()
            if normalized in {"ru", "русский", "russian"}:
                import os

                os.environ["LISA_ASSISTANT_LANG"] = "ru"
            elif normalized in {"en", "english", "английский"}:
                import os

                os.environ["LISA_ASSISTANT_LANG"] = "en"
            return message

        if name == "set_profile":
            profile = str(arguments.get("profile", "")).strip()
            return self.capabilities.set_profile(profile)

        if name == "create_reminder":
            text = str(arguments.get("text", "")).strip()
            seconds_value = arguments.get("seconds")
            at_iso = str(arguments.get("at_iso", "")).strip()
            if seconds_value is not None:
                try:
                    seconds = int(seconds_value)
                except (TypeError, ValueError):
                    return "seconds должен быть числом."
                return self.capabilities.add_reminder_in(text=text, seconds=seconds)
            if at_iso:
                return self.capabilities.add_reminder_at(text=text, at_iso=at_iso)
            return "Нужно указать seconds или at_iso."

        if name == "list_reminders":
            return self.capabilities.list_reminders()

        if name == "remove_reminder":
            reminder_id = str(arguments.get("id", "")).strip()
            return self.capabilities.remove_reminder(reminder_id)

        if name == "create_schedule":
            text = str(arguments.get("text", "")).strip()
            try:
                hour = int(arguments.get("hour", 0))
                minute = int(arguments.get("minute", 0))
            except (TypeError, ValueError):
                return "hour/minute должны быть числами."
            raw_days = arguments.get("days")
            days: list[int] | None = None
            if isinstance(raw_days, list):
                days = []
                for item in raw_days:
                    try:
                        days.append(int(item))
                    except (TypeError, ValueError):
                        continue
            return self.capabilities.add_schedule(text=text, hour=hour, minute=minute, days=days)

        if name == "list_schedules":
            return self.capabilities.list_schedules()

        if name == "remove_schedule":
            schedule_id = str(arguments.get("id", "")).strip()
            return self.capabilities.remove_schedule(schedule_id)

        if name == "calendar_add":
            title = str(arguments.get("title", "")).strip()
            at_iso = str(arguments.get("at_iso", "")).strip()
            notes = str(arguments.get("notes", "")).strip()
            return self.capabilities.add_calendar_event(title=title, at_iso=at_iso, notes=notes)

        if name == "calendar_list":
            return self.capabilities.list_calendar_events()

        if name == "calendar_delete":
            event_id = str(arguments.get("id", "")).strip()
            return self.capabilities.delete_calendar_event(event_id)

        if name == "email_fetch":
            limit_value = arguments.get("limit", 5)
            try:
                limit = int(limit_value)
            except (TypeError, ValueError):
                limit = 5
            return self.capabilities.fetch_email_headers(limit=max(1, min(20, limit)))

        if name == "telegram_send":
            text = str(arguments.get("text", "")).strip()
            return self.capabilities.send_telegram_message(text)

        if name == "home_assistant_service":
            domain = str(arguments.get("domain", "")).strip()
            service = str(arguments.get("service", "")).strip()
            data = arguments.get("data")
            payload = data if isinstance(data, dict) else {}
            return self.capabilities.home_assistant_service(domain=domain, service=service, data=payload)

        if name == "mqtt_publish":
            topic = str(arguments.get("topic", "")).strip()
            payload = str(arguments.get("payload", "")).strip()
            return self.capabilities.mqtt_publish(topic=topic, payload=payload)

        if name == "browser_automate":
            action = str(arguments.get("action", "")).strip()
            url = str(arguments.get("url", "")).strip() or None
            query = str(arguments.get("query", "")).strip() or None
            selector = str(arguments.get("selector", "")).strip() or None
            text = str(arguments.get("text", "")).strip() or None
            return self.execute(
                BrowserAutomationAction(
                    action=action,
                    url=url,
                    query=query,
                    selector=selector,
                    text=text,
                )
            ).message

        if name == "open_path":
            path = str(arguments.get("path", "")).strip()
            return self.execute(OpenPathAction(path=path)).message

        if name == "find_path":
            query = str(arguments.get("query", "")).strip()
            root = str(arguments.get("root", "")).strip() or None
            return self.execute(FindPathAction(query=query, root=root)).message

        if name == "copy_path":
            source = str(arguments.get("source", "")).strip()
            destination = str(arguments.get("destination", "")).strip()
            overwrite = bool(arguments.get("overwrite", False))
            return self.execute(
                CopyPathAction(source=source, destination=destination, overwrite=overwrite)
            ).message

        if name == "move_path":
            source = str(arguments.get("source", "")).strip()
            destination = str(arguments.get("destination", "")).strip()
            overwrite = bool(arguments.get("overwrite", False))
            return self.execute(
                MovePathAction(source=source, destination=destination, overwrite=overwrite)
            ).message

        if name == "delete_path":
            path = str(arguments.get("path", "")).strip()
            recursive = bool(arguments.get("recursive", False))
            return self.execute(DeletePathAction(path=path, recursive=recursive)).message

        if name == "run_shell_command":
            command = str(arguments.get("command", "")).strip()
            return self.execute(RunShellCommandAction(command=command)).message

        if name == "ocr_image":
            path = str(arguments.get("path", "")).strip()
            return self.capabilities.ocr_image(path)

        if name == "rag_search":
            query = str(arguments.get("query", "")).strip()
            root = str(arguments.get("root", "")).strip() or None
            return self.capabilities.rag_search(query=query, root=root)

        if name == "plugins_list":
            return self.capabilities.list_plugins()

        if name == "plugin_run":
            plugin_name = str(arguments.get("name", "")).strip()
            args = arguments.get("args")
            payload = args if isinstance(args, dict) else {}
            return self.capabilities.run_plugin(plugin_name, payload)

        if name == "undo_last_action":
            return self.capabilities.undo_last_action()

        if name == "get_health":
            health = self.capabilities.health()
            return f"health={health['status']}, uptime={health['metrics']['uptime_sec']}s"

        if name == "get_metrics":
            metrics = self.capabilities.metrics_snapshot()
            counters = metrics.get("counters", {})
            return (
                f"uptime={metrics.get('uptime_sec', 0)}s, "
                f"commands={counters.get('commands_total', 0)}, "
                f"tools={counters.get('tool_calls_total', 0)}, "
                f"errors={counters.get('errors_total', 0)}"
            )

        if name == "backup_state":
            label = str(arguments.get("label", "")).strip() or None
            return self.capabilities.create_backup(label)

        if name == "list_backups":
            return self.capabilities.list_backups()

        if name == "restore_backup":
            filename = str(arguments.get("filename", "")).strip()
            if not filename:
                return "Нужно передать filename."
            dry_run = bool(arguments.get("dry_run", False))
            return self.capabilities.restore_backup(filename, dry_run=dry_run)

        return f"Инструмент '{name}' не поддерживается."

    def _describe_screen(self) -> ExecutionResult:
        system_name = platform.system()
        if system_name == "Darwin":
            return self._describe_screen_macos()
        if system_name == "Windows":
            return self._describe_screen_windows()
        return ExecutionResult(False, f"Описание экрана не поддерживается на ОС {system_name}.")

    def _describe_screen_macos(self) -> ExecutionResult:
        front_app = self._run_capture(
            [
                "osascript",
                "-e",
                'tell application "System Events" to get name of first process whose frontmost is true',
            ],
        )
        if not front_app:
            return ExecutionResult(
                False,
                "Не удалось получить активное окно. Разрешите доступ для управления компьютером в настройках macOS.",
            )

        window_script = (
            'tell application "System Events"\n'
            f'tell process "{front_app}"\n'
            "if (count of windows) > 0 then\n"
            "get name of front window\n"
            "else\n"
            'return ""\n'
            "end if\n"
            "end tell\n"
            "end tell"
        )
        front_window = self._run_capture(["osascript", "-e", window_script]) or ""
        front_url = self._macos_browser_url(front_app)

        parts = [f"На экране сейчас активно приложение {front_app}."]
        if front_window:
            parts.append(f"Окно: {front_window}.")
        if front_url:
            parts.append(f"Открыта страница: {front_url}.")

        basic_description = " ".join(parts)
        vision_description = self._describe_screen_with_vision(context=basic_description, system_name="Darwin")
        if vision_description:
            return ExecutionResult(True, vision_description)
        return ExecutionResult(True, basic_description)

    def _describe_screen_windows(self) -> ExecutionResult:
        script = (
            "Add-Type -TypeDefinition @'\n"
            "using System;\n"
            "using System.Runtime.InteropServices;\n"
            "using System.Text;\n"
            "public class WinApi {\n"
            "  [DllImport(\"user32.dll\")] public static extern IntPtr GetForegroundWindow();\n"
            "  [DllImport(\"user32.dll\", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);\n"
            "  [DllImport(\"user32.dll\")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);\n"
            "}\n"
            "'@;\n"
            "$h=[WinApi]::GetForegroundWindow();\n"
            "$sb=New-Object System.Text.StringBuilder 1024;\n"
            "[void][WinApi]::GetWindowText($h,$sb,$sb.Capacity);\n"
            "$pid=0;\n"
            "[void][WinApi]::GetWindowThreadProcessId($h,[ref]$pid);\n"
            "$p=Get-Process -Id $pid -ErrorAction SilentlyContinue;\n"
            "\"$($p.ProcessName)||$($sb.ToString())\""
        )
        output = self._run_capture(["powershell.exe", "-NoProfile", "-Command", script])
        if not output:
            return ExecutionResult(False, "Не удалось получить активное окно Windows.")

        process_name, _, title = output.partition("||")
        basic_description = ""
        if title:
            basic_description = f"На экране активно окно '{title}' приложения {process_name}."
        elif process_name:
            basic_description = f"На экране активно приложение {process_name}."
        else:
            return ExecutionResult(False, "Не удалось описать экран.")

        vision_description = self._describe_screen_with_vision(context=basic_description, system_name="Windows")
        if vision_description:
            return ExecutionResult(True, vision_description)
        return ExecutionResult(True, basic_description)

    def _describe_screen_with_vision(self, *, context: str, system_name: str) -> str | None:
        screenshot_path = self._capture_screenshot(system_name=system_name)
        if screenshot_path is None:
            return None

        try:
            return self.internet_agent.describe_image(screenshot_path, context=context)
        finally:
            screenshot_path.unlink(missing_ok=True)

    def _capture_screenshot(self, *, system_name: str) -> Path | None:
        with tempfile.NamedTemporaryFile(prefix="lisa_screen_", suffix=".png", delete=False) as temp_file:
            screenshot_path = Path(temp_file.name)

        if system_name == "Darwin":
            if self._run_command(["screencapture", "-x", str(screenshot_path)]):
                return screenshot_path
            screenshot_path.unlink(missing_ok=True)
            return None

        if system_name == "Windows":
            escaped_path = str(screenshot_path).replace("'", "''")
            script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "Add-Type -AssemblyName System.Drawing; "
                "$bounds=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
                "$bmp=New-Object System.Drawing.Bitmap($bounds.Width,$bounds.Height); "
                "$g=[System.Drawing.Graphics]::FromImage($bmp); "
                "$g.CopyFromScreen($bounds.Location,[System.Drawing.Point]::Empty,$bounds.Size); "
                f"$bmp.Save('{escaped_path}',[System.Drawing.Imaging.ImageFormat]::Png); "
                "$g.Dispose(); $bmp.Dispose();"
            )
            if self._run_command(["powershell.exe", "-NoProfile", "-Command", script]):
                return screenshot_path
            screenshot_path.unlink(missing_ok=True)
            return None

        screenshot_path.unlink(missing_ok=True)
        return None

    def _run_system_command(self, action: SystemAction) -> ExecutionResult:
        system_name = platform.system()
        if system_name == "Darwin":
            commands: dict[str, list[str]] = {
                "lock": [
                    "/System/Library/CoreServices/Menu Extras/User.menu/Contents/Resources/CGSession",
                    "-suspend",
                ],
                "show_desktop": [
                    "osascript",
                    "-e",
                    'tell application "System Events" to set visible of every process whose visible is true and name is not "Finder" to false',
                ],
                "sleep": ["pmset", "sleepnow"],
                "restart": ["osascript", "-e", 'tell app "System Events" to restart'],
                "shutdown": ["osascript", "-e", 'tell app "System Events" to shut down'],
            }
        elif system_name == "Windows":
            commands = {
                "lock": ["rundll32.exe", "user32.dll,LockWorkStation"],
                "show_desktop": ["powershell.exe", "-NoProfile", "-Command", "(New-Object -ComObject Shell.Application).MinimizeAll()"],
                "sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
                "restart": ["shutdown", "/r", "/t", "0"],
                "shutdown": ["shutdown", "/s", "/t", "0"],
            }
        else:
            return ExecutionResult(False, f"ОС {system_name} не поддерживается.")

        command = commands.get(action.command)
        if command is None:
            return ExecutionResult(False, "Неизвестная системная команда.")
        if self._spawn(command):
            return ExecutionResult(True, f"Выполняю: {action.title}.")
        return ExecutionResult(False, f"Не удалось выполнить: {action.title}.")

    def _add_note(self, action: AddNoteAction) -> ExecutionResult:
        text = action.text.strip()
        if not text:
            return ExecutionResult(False, "Текст заметки пустой.")
        total = self.notes_store.add(text)
        return ExecutionResult(True, f"Записала заметку. Всего заметок: {total}.")

    def _list_notes(self) -> ExecutionResult:
        notes = self.notes_store.list_notes()
        if not notes:
            return ExecutionResult(True, "Заметок пока нет.")
        shown = notes[:5]
        parts = [f"У вас {len(notes)} заметок."]
        for index, note in enumerate(shown, start=1):
            parts.append(f"{index}. {note}.")
        if len(notes) > len(shown):
            parts.append("Показала первые пять.")
        return ExecutionResult(True, " ".join(parts))

    def _clear_notes(self) -> ExecutionResult:
        removed = self.notes_store.clear()
        if removed == 0:
            return ExecutionResult(True, "Список заметок уже пуст.")
        return ExecutionResult(True, f"Удалено заметок: {removed}.")

    def _time_info(self, action: TimeInfoAction) -> ExecutionResult:
        now = datetime.now()
        if action.mode == "time":
            return ExecutionResult(True, f"Сейчас {now.strftime('%H:%M')}.")
        date_text = now.strftime("%d.%m.%Y")
        weekday_map = {
            0: "понедельник",
            1: "вторник",
            2: "среда",
            3: "четверг",
            4: "пятница",
            5: "суббота",
            6: "воскресенье",
        }
        weekday = weekday_map[now.weekday()]
        return ExecutionResult(True, f"Сегодня {weekday}, {date_text}.")

    def _fun_action(self, action: FunAction) -> ExecutionResult:
        if action.mode == "coin":
            return ExecutionResult(True, f"Монетка: {random.choice(['орел', 'решка'])}.")
        if action.mode == "dice":
            return ExecutionResult(True, f"Кубик: {random.randint(1, 6)}.")
        jokes = [
            "Почему программист путает Хэллоуин и Рождество? Потому что OCT 31 равен DEC 25.",
            "Работает на моем компьютере - это тоже статус, но не гарантия.",
            "Бэкап не нужен ровно до того момента, пока он не нужен срочно.",
        ]
        return ExecutionResult(True, random.choice(jokes))

    def _volume_action(self, action: VolumeAction) -> ExecutionResult:
        system_name = platform.system()
        if system_name == "Darwin":
            return self._volume_action_macos(action)
        if system_name == "Windows":
            return self._volume_action_windows(action)
        return ExecutionResult(False, f"Управление громкостью не поддерживается на ОС {system_name}.")

    def _volume_action_macos(self, action: VolumeAction) -> ExecutionResult:
        if action.mode == "set":
            assert action.level is not None
            if self._run_command(["osascript", "-e", f"set volume output volume {action.level}"]):
                return ExecutionResult(True, f"Громкость установлена на {action.level} процентов.")
            return ExecutionResult(False, "Не удалось изменить громкость.")
        if action.mode == "mute":
            if self._run_command(["osascript", "-e", "set volume with output muted"]):
                return ExecutionResult(True, "Выключила звук.")
            return ExecutionResult(False, "Не удалось выключить звук.")
        if action.mode == "unmute":
            if self._run_command(["osascript", "-e", "set volume without output muted"]):
                return ExecutionResult(True, "Включила звук.")
            return ExecutionResult(False, "Не удалось включить звук.")

        current = self._run_capture(["osascript", "-e", "output volume of (get volume settings)"])
        if not current or not current.isdigit():
            return ExecutionResult(False, "Не удалось получить текущую громкость.")
        level = int(current)
        if action.mode == "up":
            level = min(100, level + 10)
        elif action.mode == "down":
            level = max(0, level - 10)
        if self._run_command(["osascript", "-e", f"set volume output volume {level}"]):
            return ExecutionResult(True, f"Громкость {level} процентов.")
        return ExecutionResult(False, "Не удалось изменить громкость.")

    def _volume_action_windows(self, action: VolumeAction) -> ExecutionResult:
        key_map = {
            "up": chr(175),
            "down": chr(174),
            "mute": chr(173),
            "unmute": chr(173),
        }
        if action.mode == "set":
            return ExecutionResult(
                False,
                "Точная установка процента громкости на Windows сейчас не поддерживается. "
                "Используйте: громче, тише, без звука.",
            )
        key = key_map.get(action.mode)
        if key is None:
            return ExecutionResult(False, "Неизвестная команда громкости.")
        script = (
            "$shell = New-Object -ComObject WScript.Shell; "
            f"$shell.SendKeys([char]{ord(key)});"
        )
        if not self._run_command(["powershell.exe", "-NoProfile", "-Command", script]):
            return ExecutionResult(False, "Не удалось изменить громкость.")
        if action.mode == "up":
            return ExecutionResult(True, "Сделала громче.")
        if action.mode == "down":
            return ExecutionResult(True, "Сделала тише.")
        if action.mode == "mute":
            return ExecutionResult(True, "Выключила звук.")
        return ExecutionResult(True, "Переключила звук.")

    def _media_control(self, action: MediaControlAction) -> ExecutionResult:
        system_name = platform.system()
        if system_name == "Darwin":
            return self._media_control_macos(action)
        if system_name == "Windows":
            return self._media_control_windows(action)
        return ExecutionResult(False, f"Медиа-контроль не поддерживается на ОС {system_name}.")

    def _media_control_macos(self, action: MediaControlAction) -> ExecutionResult:
        script_map = {
            "play_pause": 'tell application "Music" to playpause',
            "next": 'tell application "Music" to next track',
            "previous": 'tell application "Music" to previous track',
            "stop": 'tell application "Music" to stop',
        }
        script = script_map[action.mode]
        if self._run_command(["osascript", "-e", script]):
            messages = {
                "play_pause": "Переключила воспроизведение.",
                "next": "Переключила на следующий трек.",
                "previous": "Переключила на предыдущий трек.",
                "stop": "Остановила воспроизведение.",
            }
            return ExecutionResult(True, messages[action.mode])
        return ExecutionResult(False, "Не удалось выполнить медиа-команду.")

    def _media_control_windows(self, action: MediaControlAction) -> ExecutionResult:
        key_map = {
            "play_pause": chr(179),
            "next": chr(176),
            "previous": chr(177),
            "stop": chr(178),
        }
        key = key_map[action.mode]
        script = (
            "$shell = New-Object -ComObject WScript.Shell; "
            f"$shell.SendKeys([char]{ord(key)});"
        )
        if self._run_command(["powershell.exe", "-NoProfile", "-Command", script]):
            messages = {
                "play_pause": "Переключила воспроизведение.",
                "next": "Переключила на следующий трек.",
                "previous": "Переключила на предыдущий трек.",
                "stop": "Остановила воспроизведение.",
            }
            return ExecutionResult(True, messages[action.mode])
        return ExecutionResult(False, "Не удалось выполнить медиа-команду.")

    @staticmethod
    def _resolve_folder_path(folder_id: str) -> Path | None:
        home = Path.home()
        mapping = {
            "desktop": home / "Desktop",
            "downloads": home / "Downloads",
            "documents": home / "Documents",
            "pictures": home / "Pictures",
            "music": home / "Music",
            "videos": home / "Videos",
            "home": home,
        }
        return mapping.get(folder_id)

    @staticmethod
    def _spawn(command: list[str]) -> bool:
        try:
            subprocess.Popen(command)
            return True
        except OSError:
            return False

    @staticmethod
    def _run_command(command: list[str]) -> bool:
        try:
            completed = subprocess.run(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except OSError:
            return False
        return completed.returncode == 0

    @staticmethod
    def _run_capture(command: list[str]) -> str | None:
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError:
            return None
        if completed.returncode != 0:
            return None
        output = completed.stdout.strip()
        return output or None

    def _macos_browser_url(self, app_name: str) -> str | None:
        script_map = {
            "Google Chrome": 'tell application "Google Chrome" to get URL of active tab of front window',
            "Microsoft Edge": 'tell application "Microsoft Edge" to get URL of active tab of front window',
            "Safari": 'tell application "Safari" to get URL of front document',
        }
        script = script_map.get(app_name)
        if not script:
            return None
        return self._run_capture(["osascript", "-e", script])
