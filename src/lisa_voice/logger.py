from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import hmac
import json
import os
from pathlib import Path
import threading
from typing import Any


@dataclass(frozen=True)
class LoggerSettings:
    path: Path = Path.home() / ".lisa_voice" / "logs" / "events.jsonl"
    signing_key: str | None = None


class JsonLogger:
    """Thread-safe structured logger to JSONL file."""

    def __init__(self, settings: LoggerSettings | None = None) -> None:
        self.settings = settings or LoggerSettings()
        self.settings.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        env_signing_key = os.environ.get("LISA_LOG_SIGNING_KEY", "").strip()
        configured_key = (self.settings.signing_key or "").strip()
        active_key = configured_key or env_signing_key
        self._signing_key = active_key.encode("utf-8") if active_key else None
        self._last_digest = self._load_last_digest()

    def log(self, event: str, **payload: Any) -> None:
        with self._lock:
            base_record = {
                "ts": datetime.now().isoformat(timespec="seconds"),
                "event": event,
                "payload": payload,
            }
            integrity = self._build_integrity(base_record)
            record = dict(base_record)
            if integrity is not None:
                record["integrity"] = integrity
            line = json.dumps(record, ensure_ascii=False)
            try:
                with self.settings.path.open("a", encoding="utf-8") as file:
                    file.write(line)
                    file.write("\n")
                if integrity is not None:
                    self._last_digest = integrity["digest"]
            except OSError:
                return

    def verify_integrity(self) -> tuple[bool, str]:
        path = self.settings.path
        if not path.exists():
            return True, "log file отсутствует."

        previous_digest = ""
        with self._lock:
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                return False, "не удалось прочитать log file."

        for index, raw_line in enumerate(lines, start=1):
            if not raw_line.strip():
                continue
            try:
                record = json.loads(raw_line)
            except json.JSONDecodeError:
                return False, f"строка {index}: повреждён JSON."
            if not isinstance(record, dict):
                return False, f"строка {index}: неверный формат записи."

            integrity = record.get("integrity")
            if not isinstance(integrity, dict):
                return False, f"строка {index}: отсутствует integrity."
            digest = str(integrity.get("digest", "")).strip()
            prev = str(integrity.get("prev", "")).strip()
            if prev != previous_digest:
                return False, f"строка {index}: нарушена цепочка digest."

            payload = dict(record)
            payload.pop("integrity", None)
            expected_digest = self._compute_digest(payload, previous_digest)
            if digest != expected_digest:
                return False, f"строка {index}: digest не совпадает."

            if self._signing_key is not None:
                signature = str(integrity.get("sig", "")).strip()
                expected_sig = hmac.new(self._signing_key, digest.encode("utf-8"), hashlib.sha256).hexdigest()
                if not signature or not hmac.compare_digest(signature, expected_sig):
                    return False, f"строка {index}: подпись integrity недействительна."

            previous_digest = digest

        return True, "integrity ok."

    def _build_integrity(self, record: dict[str, Any]) -> dict[str, str]:
        digest = self._compute_digest(record, self._last_digest)
        payload: dict[str, str] = {
            "prev": self._last_digest,
            "digest": digest,
        }
        if self._signing_key is not None:
            payload["sig"] = hmac.new(self._signing_key, digest.encode("utf-8"), hashlib.sha256).hexdigest()
        return payload

    @staticmethod
    def _compute_digest(record: dict[str, Any], previous_digest: str) -> str:
        serialized = json.dumps(
            {"prev": previous_digest, "record": record},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def _load_last_digest(self) -> str:
        path = self.settings.path
        if not path.exists():
            return ""
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return ""
        for raw_line in reversed(lines[-200:]):
            try:
                payload = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict):
                continue
            integrity = payload.get("integrity")
            if not isinstance(integrity, dict):
                continue
            digest = str(integrity.get("digest", "")).strip()
            if digest:
                return digest
        return ""
