from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import platform
import plistlib
import sys


@dataclass(frozen=True)
class AutostartStatus:
    supported: bool
    enabled: bool
    details: str = ""


class BaseAutostartAdapter:
    def status(self) -> AutostartStatus:
        raise NotImplementedError

    def enable(self) -> AutostartStatus:
        raise NotImplementedError

    def disable(self) -> AutostartStatus:
        raise NotImplementedError


class UnsupportedAutostartAdapter(BaseAutostartAdapter):
    def status(self) -> AutostartStatus:
        return AutostartStatus(supported=False, enabled=False, details="Autostart is not supported for this OS.")

    def enable(self) -> AutostartStatus:
        return self.status()

    def disable(self) -> AutostartStatus:
        return self.status()


class MacOSAutostartAdapter(BaseAutostartAdapter):
    def __init__(self, settings_path: Path) -> None:
        self.settings_path = settings_path.expanduser().resolve()
        self.identifier = "com.lisavoice.assistant"
        self.launch_agents_dir = Path.home() / "Library" / "LaunchAgents"
        self.plist_path = self.launch_agents_dir / f"{self.identifier}.plist"

    def status(self) -> AutostartStatus:
        enabled = self.plist_path.exists()
        return AutostartStatus(supported=True, enabled=enabled, details=str(self.plist_path))

    def enable(self) -> AutostartStatus:
        self.launch_agents_dir.mkdir(parents=True, exist_ok=True)
        if getattr(sys, "frozen", False):
            program_arguments = [
                sys.executable,
                "--desktop-window",
                "--settings-path",
                str(self.settings_path),
            ]
        else:
            program_arguments = [
                sys.executable,
                "-m",
                "lisa_voice",
                "--desktop-window",
                "--settings-path",
                str(self.settings_path),
            ]
        payload = {
            "Label": self.identifier,
            "ProgramArguments": program_arguments,
            "RunAtLoad": True,
            "KeepAlive": False,
            "StandardOutPath": str(Path.home() / ".lisa_voice" / "autostart.out.log"),
            "StandardErrorPath": str(Path.home() / ".lisa_voice" / "autostart.err.log"),
        }
        with self.plist_path.open("wb") as handle:
            plistlib.dump(payload, handle)
        return self.status()

    def disable(self) -> AutostartStatus:
        try:
            self.plist_path.unlink()
        except FileNotFoundError:
            pass
        return self.status()


class WindowsAutostartAdapter(BaseAutostartAdapter):
    def __init__(self, settings_path: Path) -> None:
        self.settings_path = settings_path.expanduser().resolve()
        appdata = Path(os.environ.get("APPDATA", ""))
        self.startup_dir = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
        self.script_path = self.startup_dir / "LisaVoice-Autostart.cmd"

    def status(self) -> AutostartStatus:
        enabled = self.script_path.exists()
        return AutostartStatus(supported=True, enabled=enabled, details=str(self.script_path))

    def enable(self) -> AutostartStatus:
        self.startup_dir.mkdir(parents=True, exist_ok=True)
        if getattr(sys, "frozen", False):
            command = f"\"{sys.executable}\" --desktop-window --settings-path \"{self.settings_path}\""
        else:
            command = f"\"{sys.executable}\" -m lisa_voice --desktop-window --settings-path \"{self.settings_path}\""
        script = "@echo off\n" + command + "\n"
        self.script_path.write_text(script, encoding="utf-8")
        return self.status()

    def disable(self) -> AutostartStatus:
        try:
            self.script_path.unlink()
        except FileNotFoundError:
            pass
        return self.status()


def create_autostart_adapter(settings_path: Path) -> BaseAutostartAdapter:
    system_name = platform.system()
    if system_name == "Darwin":
        return MacOSAutostartAdapter(settings_path=settings_path)
    if system_name == "Windows":
        return WindowsAutostartAdapter(settings_path=settings_path)
    return UnsupportedAutostartAdapter()
