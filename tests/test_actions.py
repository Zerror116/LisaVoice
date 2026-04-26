from pathlib import Path
import platform
import random
import subprocess
import webbrowser

from lisa_voice.actions import (
    AddNoteAction,
    ActionExecutor,
    AskAction,
    ClearNotesAction,
    DescribeScreenAction,
    FunAction,
    LaunchAppAction,
    ListNotesAction,
    MediaControlAction,
    OpenFileManagerAction,
    OpenFolderAction,
    OpenUrlAction,
    SystemAction,
    TimeInfoAction,
    VolumeAction,
    WebSearchAction,
)
from lisa_voice.notes import NoteStore, NoteStoreSettings


class FakeInternetAgent:
    def answer(self, query: str, *, tool_runner=None) -> str:
        del tool_runner
        return f"answer: {query}"


def test_open_finder_on_macos(monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(subprocess, "Popen", lambda args: calls.append(args))
    result = ActionExecutor().execute(OpenFileManagerAction())
    assert result.success is True
    assert calls == [["open", "-a", "Finder"]]


def test_open_explorer_on_windows(monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(subprocess, "Popen", lambda args: calls.append(args))
    result = ActionExecutor().execute(OpenFileManagerAction())
    assert result.success is True
    assert calls == [["explorer.exe"]]


def test_open_url_uses_default_browser(monkeypatch) -> None:
    opened_urls: list[tuple[str, int]] = []
    monkeypatch.setattr(webbrowser, "open", lambda url, new=0: opened_urls.append((url, new)) or True)
    result = ActionExecutor().execute(OpenUrlAction(title="YouTube", url="https://www.youtube.com"))
    assert result.success is True
    assert opened_urls == [("https://www.youtube.com", 2)]


def test_launch_windows_settings(monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(subprocess, "Popen", lambda args: calls.append(args))
    result = ActionExecutor().execute(LaunchAppAction(app_id="settings", title="настройки"))
    assert result.success is True
    assert calls == [["cmd", "/c", "start", "", "ms-settings:"]]


def test_launch_windows_vscode(monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(subprocess, "Popen", lambda args: calls.append(args))
    result = ActionExecutor().execute(LaunchAppAction(app_id="vscode", title="Visual Studio Code"))
    assert result.success is True
    assert calls == [["code"]]


def test_launch_windows_steam(monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(subprocess, "Popen", lambda args: calls.append(args))
    result = ActionExecutor().execute(LaunchAppAction(app_id="steam", title="Steam"))
    assert result.success is True
    assert calls == [["steam.exe"]]


def test_launch_custom_app_on_macos(monkeypatch) -> None:
    captured: list[list[str]] = []
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(ActionExecutor, "_run_command", staticmethod(lambda command: captured.append(command) or True))

    result = ActionExecutor().execute(LaunchAppAction(app_id="custom::дискорд", title="дискорд"))

    assert result.success is True
    assert captured == [["open", "-a", "дискорд"]]


def test_launch_macos_steam_falls_back_to_web_when_app_missing(monkeypatch) -> None:
    opened_urls: list[tuple[str, int]] = []
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(ActionExecutor, "_run_command", staticmethod(lambda command: False))
    monkeypatch.setattr(webbrowser, "open", lambda url, new=0: opened_urls.append((url, new)) or True)

    result = ActionExecutor().execute(LaunchAppAction(app_id="steam", title="Steam"))

    assert result.success is True
    assert opened_urls == [("https://store.steampowered.com", 2)]


def test_open_downloads_folder_on_macos(monkeypatch, tmp_path) -> None:
    calls: list[list[str]] = []
    (tmp_path / "Downloads").mkdir()

    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(subprocess, "Popen", lambda args: calls.append(args))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))

    result = ActionExecutor().execute(OpenFolderAction(folder_id="downloads", title="Загрузки"))
    assert result.success is True
    assert calls == [["open", str(tmp_path / "Downloads")]]


def test_system_lock_windows(monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(subprocess, "Popen", lambda args: calls.append(args))
    result = ActionExecutor().execute(SystemAction(command="lock", title="блокировка экрана"))
    assert result.success is True
    assert calls == [["rundll32.exe", "user32.dll,LockWorkStation"]]


def test_system_show_desktop_windows(monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(subprocess, "Popen", lambda args: calls.append(args))
    result = ActionExecutor().execute(SystemAction(command="show_desktop", title="рабочий стол"))
    assert result.success is True
    assert calls == [["powershell.exe", "-NoProfile", "-Command", "(New-Object -ComObject Shell.Application).MinimizeAll()"]]


def test_web_search_builds_google_url(monkeypatch) -> None:
    opened_urls: list[tuple[str, int]] = []
    monkeypatch.setattr(webbrowser, "open", lambda url, new=0: opened_urls.append((url, new)) or True)
    result = ActionExecutor().execute(WebSearchAction(query="как открыть finder"))
    assert result.success is True
    assert opened_urls == [("https://www.google.com/search?q=%D0%BA%D0%B0%D0%BA+%D0%BE%D1%82%D0%BA%D1%80%D1%8B%D1%82%D1%8C+finder", 2)]


def test_describe_screen_on_macos(monkeypatch) -> None:
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(
        ActionExecutor,
        "_run_capture",
        staticmethod(
            lambda command: {
                ('tell application "System Events" to get name of first process whose frontmost is true'): "Google Chrome",
                ('tell application "Google Chrome" to get URL of active tab of front window'): "https://store.steampowered.com",
            }.get(command[2], "Steam — Магазин"),
        ),
    )

    result = ActionExecutor().execute(DescribeScreenAction())
    assert result.success is True
    assert "Google Chrome" in result.message


def test_ask_action_uses_internet_agent() -> None:
    executor = ActionExecutor(internet_agent=FakeInternetAgent())
    result = executor.execute(AskAction(query="сколько будет 2+2"))
    assert result.success is True
    assert result.message == "answer: сколько будет 2+2"


def test_notes_actions_roundtrip(tmp_path) -> None:
    store = NoteStore(NoteStoreSettings(path=tmp_path / "notes.json"))
    executor = ActionExecutor(notes_store=store)

    add_result = executor.execute(AddNoteAction(text="купить молоко"))
    list_result = executor.execute(ListNotesAction())
    clear_result = executor.execute(ClearNotesAction())

    assert add_result.success is True
    assert "Всего заметок: 1" in add_result.message
    assert list_result.success is True
    assert "купить молоко" in list_result.message
    assert clear_result.success is True
    assert "Удалено заметок: 1" in clear_result.message


def test_time_info_action() -> None:
    executor = ActionExecutor()
    result = executor.execute(TimeInfoAction(mode="time"))
    assert result.success is True
    assert "Сейчас" in result.message


def test_fun_coin_action(monkeypatch) -> None:
    executor = ActionExecutor()
    monkeypatch.setattr(random, "choice", lambda values: "орел")
    result = executor.execute(FunAction(mode="coin"))
    assert result.success is True
    assert result.message == "Монетка: орел."


def test_volume_set_macos(monkeypatch) -> None:
    captured: list[list[str]] = []
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(ActionExecutor, "_run_command", staticmethod(lambda command: captured.append(command) or True))
    executor = ActionExecutor()

    result = executor.execute(VolumeAction(mode="set", level=35))

    assert result.success is True
    assert ["osascript", "-e", "set volume output volume 35"] in captured


def test_media_next_windows(monkeypatch) -> None:
    captured: list[list[str]] = []
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(ActionExecutor, "_run_command", staticmethod(lambda command: captured.append(command) or True))
    executor = ActionExecutor()

    result = executor.execute(MediaControlAction(mode="next"))

    assert result.success is True
    assert captured
