from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from threading import Lock


@dataclass(frozen=True)
class NoteStoreSettings:
    path: Path = Path.home() / ".lisa_voice" / "notes.json"


class NoteStore:
    """Persistent local note storage for voice commands."""

    def __init__(self, settings: NoteStoreSettings | None = None) -> None:
        self.settings = settings or NoteStoreSettings()
        self._lock = Lock()
        self.settings.path.parent.mkdir(parents=True, exist_ok=True)

    def add(self, text: str) -> int:
        with self._lock:
            notes = self._load()
            notes.append(text)
            self._save(notes)
            return len(notes)

    def list_notes(self) -> list[str]:
        with self._lock:
            return self._load()

    def clear(self) -> int:
        with self._lock:
            notes = self._load()
            count = len(notes)
            self._save([])
            return count

    def _load(self) -> list[str]:
        path = self.settings.path
        if not path.exists():
            return []
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []
        if not isinstance(payload, list):
            return []
        notes: list[str] = []
        for item in payload:
            if isinstance(item, str) and item.strip():
                notes.append(item.strip())
        return notes

    def _save(self, notes: list[str]) -> None:
        self.settings.path.write_text(
            json.dumps(notes, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
