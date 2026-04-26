from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class HotkeyStatus:
    enabled: bool
    supported: bool
    message: str = ""


class GlobalHotkeyManager:
    def __init__(self, hotkey: str, callback: Callable[[], None]) -> None:
        self.hotkey = hotkey
        self.callback = callback
        self._listener = None
        self._status = HotkeyStatus(enabled=False, supported=False, message="not_started")

    def start(self) -> HotkeyStatus:
        try:
            from pynput import keyboard
        except Exception:
            self._status = HotkeyStatus(
                enabled=False,
                supported=False,
                message="Для глобальной hotkey установите pynput.",
            )
            return self._status

        try:
            mapping = {self._normalize_hotkey(self.hotkey): self.callback}
            self._listener = keyboard.GlobalHotKeys(mapping)
            self._listener.start()
            self._status = HotkeyStatus(
                enabled=True,
                supported=True,
                message=f"Глобальная hotkey активна: {self.hotkey}",
            )
            return self._status
        except Exception as error:
            self._status = HotkeyStatus(
                enabled=False,
                supported=True,
                message=f"Не удалось включить hotkey: {error}",
            )
            return self._status

    def stop(self) -> None:
        listener = self._listener
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass
        self._listener = None
        self._status = HotkeyStatus(enabled=False, supported=self._status.supported, message="stopped")

    def status(self) -> HotkeyStatus:
        return self._status

    @staticmethod
    def _normalize_hotkey(raw: str) -> str:
        value = (raw or "").strip().lower()
        if not value:
            return "<ctrl>+<alt>+space"
        tokens = [item.strip() for item in value.replace("+", " + ").split() if item.strip() and item != "+"]
        normalized: list[str] = []
        for token in tokens:
            if token in {"ctrl", "control"}:
                normalized.append("<ctrl>")
            elif token in {"alt", "option"}:
                normalized.append("<alt>")
            elif token in {"cmd", "command", "meta", "win", "windows"}:
                normalized.append("<cmd>")
            elif token in {"shift"}:
                normalized.append("<shift>")
            elif token == "space":
                normalized.append("space")
            else:
                normalized.append(token)
        return "+".join(normalized)

