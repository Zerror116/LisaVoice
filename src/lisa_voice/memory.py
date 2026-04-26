from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from threading import Lock


@dataclass(frozen=True)
class ConversationMemorySettings:
    path: Path = Path.home() / ".lisa_voice" / "chat_memory.jsonl"
    max_items: int = 200


class ConversationMemory:
    """Persistent short-term memory for chat turns."""

    def __init__(self, settings: ConversationMemorySettings | None = None) -> None:
        self.settings = settings or ConversationMemorySettings()
        self.settings.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()

    def append(self, *, role: str, content: str) -> None:
        text = content.strip()
        if not text:
            return
        with self._lock:
            with self.settings.path.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"role": role, "content": text}, ensure_ascii=False))
                file.write("\n")
            self._trim()

    def recent(self, limit: int) -> list[dict[str, str]]:
        if limit <= 0:
            return []
        with self._lock:
            return self._read_lines()[-limit:]

    def clear(self) -> None:
        with self._lock:
            self.settings.path.write_text("", encoding="utf-8")

    def _trim(self) -> None:
        lines = self._read_lines()
        if len(lines) <= self.settings.max_items:
            return
        trimmed = lines[-self.settings.max_items :]
        payload = "\n".join(json.dumps(line, ensure_ascii=False) for line in trimmed)
        if payload:
            payload += "\n"
        self.settings.path.write_text(payload, encoding="utf-8")

    def _read_lines(self) -> list[dict[str, str]]:
        path = self.settings.path
        if not path.exists():
            return []
        try:
            raw = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []

        items: list[dict[str, str]] = []
        for line in raw:
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict):
                continue
            role = str(payload.get("role", "")).strip()
            content = str(payload.get("content", "")).strip()
            if role not in {"user", "assistant"} or not content:
                continue
            items.append({"role": role, "content": content})
        return items
