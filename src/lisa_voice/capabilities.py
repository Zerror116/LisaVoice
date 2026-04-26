from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import hashlib
import imaplib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time
from typing import Any
import uuid
from urllib.parse import quote_plus
import webbrowser
import zipfile

import requests

BACKUP_MANIFEST_NAME = "__lisa_manifest.json"
BACKUP_ENCRYPTION_MAGIC = b"LVBK1"


@dataclass(frozen=True)
class CapabilityHubSettings:
    root: Path = Path.home() / ".lisa_voice"
    reminders_file: str = "reminders.json"
    schedules_file: str = "schedules.json"
    preferences_file: str = "preferences.json"
    calendar_file: str = "calendar.json"
    housekeeping_file: str = "housekeeping.json"
    history_file: str = "action_history.jsonl"
    plugins_dir: str = "plugins"
    backups_dir: str = "backups"
    default_rag_root: str = "."
    max_history_items: int = 500
    max_backup_files: int = 20


class CapabilityHub:
    """Cross-feature capability layer: reminders, scheduler, preferences, integrations."""

    def __init__(self, settings: CapabilityHubSettings | None = None) -> None:
        self.settings = settings or CapabilityHubSettings()
        self.root = self.settings.root
        self.root.mkdir(parents=True, exist_ok=True)
        self.paths = {
            "reminders": self.root / self.settings.reminders_file,
            "schedules": self.root / self.settings.schedules_file,
            "preferences": self.root / self.settings.preferences_file,
            "calendar": self.root / self.settings.calendar_file,
            "housekeeping": self.root / self.settings.housekeeping_file,
            "history": self.root / self.settings.history_file,
        }
        self.plugins_dir = self.root / self.settings.plugins_dir
        self.plugins_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir = self.root / self.settings.backups_dir
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._metrics = {
            "commands_total": 0,
            "tool_calls_total": 0,
            "errors_total": 0,
            "reminders_fired_total": 0,
            "schedules_fired_total": 0,
        }
        self._started_at = time.time()

    def inc_metric(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self._metrics[name] = int(self._metrics.get(name, 0)) + amount

    def metrics_snapshot(self) -> dict[str, Any]:
        with self._lock:
            counters = dict(self._metrics)
        return {
            "uptime_sec": int(max(0.0, time.time() - self._started_at)),
            "counters": counters,
        }

    def health(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "time": datetime.now().isoformat(timespec="seconds"),
            "metrics": self.metrics_snapshot(),
            "paths": {name: str(path) for name, path in self.paths.items()},
        }

    def set_preference(self, key: str, value: str) -> str:
        key_clean = key.strip().lower()
        if not key_clean:
            return "Ключ предпочтения пустой."
        prefs = self._read_json("preferences", {})
        prefs[key_clean] = value.strip()
        self._write_json("preferences", prefs)
        self._record_history("set_preference", {"key": key_clean, "value": value}, {"action": "delete_pref", "key": key_clean})
        return f"Сохранила предпочтение '{key_clean}'."

    def delete_preference(self, key: str) -> str:
        key_clean = key.strip().lower()
        prefs = self._read_json("preferences", {})
        if key_clean not in prefs:
            return f"Предпочтение '{key_clean}' не найдено."
        value = str(prefs.pop(key_clean))
        self._write_json("preferences", prefs)
        self._record_history("delete_preference", {"key": key_clean}, {"action": "set_pref", "key": key_clean, "value": value})
        return f"Удалено предпочтение '{key_clean}'."

    def get_preference(self, key: str) -> str:
        key_clean = key.strip().lower()
        prefs = self._read_json("preferences", {})
        if key_clean not in prefs:
            return f"Предпочтение '{key_clean}' не найдено."
        return f"{key_clean}: {prefs[key_clean]}"

    def list_preferences(self) -> str:
        prefs = self._read_json("preferences", {})
        if not prefs:
            return "Предпочтения пока не заданы."
        parts = ["Ваши предпочтения:"]
        for index, (key, value) in enumerate(sorted(prefs.items()), start=1):
            parts.append(f"{index}. {key}: {value}.")
        return " ".join(parts)

    def set_language(self, lang: str) -> str:
        normalized = lang.strip().lower()
        aliases = {
            "русский": "ru",
            "russian": "ru",
            "ru": "ru",
            "english": "en",
            "английский": "en",
            "en": "en",
        }
        code = aliases.get(normalized)
        if code is None:
            return "Поддерживаются языки: ru, en."
        self.set_preference("language", code)
        return f"Язык ассистента установлен: {code}."

    def set_profile(self, profile: str) -> str:
        normalized = profile.strip().lower()
        if normalized not in {"fast", "balanced", "quality", "server"}:
            return "Профиль неизвестен. Доступно: fast, balanced, quality, server."
        self.set_preference("profile", normalized)
        return f"Профиль производительности: {normalized}."

    def add_reminder_in(self, text: str, seconds: int) -> str:
        seconds = max(1, int(seconds))
        return self._add_reminder(text=text, due_ts=time.time() + seconds)

    def add_reminder_at(self, text: str, at_iso: str) -> str:
        try:
            due_dt = datetime.fromisoformat(at_iso)
        except ValueError:
            return "Неверный формат даты. Используйте ISO, например 2026-03-25T21:30:00."
        return self._add_reminder(text=text, due_ts=due_dt.timestamp())

    def _add_reminder(self, *, text: str, due_ts: float) -> str:
        message = text.strip()
        if not message:
            return "Текст напоминания пустой."
        reminders = self._read_json("reminders", [])
        reminder_id = str(uuid.uuid4())
        reminders.append(
            {
                "id": reminder_id,
                "text": message,
                "due_ts": float(due_ts),
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
        )
        reminders.sort(key=lambda item: float(item.get("due_ts", 0.0)))
        self._write_json("reminders", reminders)
        self._record_history("add_reminder", {"id": reminder_id}, {"action": "delete_reminder", "id": reminder_id})
        due_human = datetime.fromtimestamp(due_ts).strftime("%d.%m %H:%M")
        return f"Напоминание создано ({reminder_id[:8]}), сработает в {due_human}."

    def list_reminders(self) -> str:
        reminders = self._read_json("reminders", [])
        if not reminders:
            return "Напоминаний нет."
        parts = [f"Напоминаний: {len(reminders)}."]
        for index, item in enumerate(reminders[:10], start=1):
            due_ts = float(item.get("due_ts", 0.0))
            due_human = datetime.fromtimestamp(due_ts).strftime("%d.%m %H:%M")
            text = str(item.get("text", "")).strip() or "без текста"
            parts.append(f"{index}. {due_human} - {text}.")
        if len(reminders) > 10:
            parts.append("Показала первые десять.")
        return " ".join(parts)

    def remove_reminder(self, reminder_id: str) -> str:
        reminders = self._read_json("reminders", [])
        filtered = [item for item in reminders if str(item.get("id", "")).strip() != reminder_id.strip()]
        if len(filtered) == len(reminders):
            return "Напоминание не найдено."
        self._write_json("reminders", filtered)
        return "Напоминание удалено."

    def add_schedule(self, text: str, hour: int, minute: int, days: list[int] | None = None) -> str:
        message = text.strip()
        if not message:
            return "Текст расписания пустой."
        hour = max(0, min(23, int(hour)))
        minute = max(0, min(59, int(minute)))
        day_values = sorted({max(0, min(6, int(day))) for day in (days or list(range(7)))})
        schedules = self._read_json("schedules", [])
        schedule_id = str(uuid.uuid4())
        schedules.append(
            {
                "id": schedule_id,
                "text": message,
                "hour": hour,
                "minute": minute,
                "days": day_values,
                "last_fired_key": "",
            }
        )
        self._write_json("schedules", schedules)
        self._record_history("add_schedule", {"id": schedule_id}, {"action": "delete_schedule", "id": schedule_id})
        return f"Расписание создано ({schedule_id[:8]}) на {hour:02d}:{minute:02d}."

    def list_schedules(self) -> str:
        schedules = self._read_json("schedules", [])
        if not schedules:
            return "Расписаний нет."
        day_map = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
        parts = [f"Расписаний: {len(schedules)}."]
        for index, item in enumerate(schedules[:10], start=1):
            days = [day_map[int(day)] for day in item.get("days", []) if 0 <= int(day) <= 6]
            parts.append(
                f"{index}. {int(item.get('hour', 0)):02d}:{int(item.get('minute', 0)):02d} "
                f"({','.join(days)}) - {item.get('text', '')}."
            )
        if len(schedules) > 10:
            parts.append("Показала первые десять.")
        return " ".join(parts)

    def remove_schedule(self, schedule_id: str) -> str:
        schedules = self._read_json("schedules", [])
        filtered = [item for item in schedules if str(item.get("id", "")).strip() != schedule_id.strip()]
        if len(filtered) == len(schedules):
            return "Расписание не найдено."
        self._write_json("schedules", filtered)
        return "Расписание удалено."

    def poll_due_notifications(self) -> list[str]:
        due_messages: list[str] = []
        now_ts = time.time()
        now_dt = datetime.now()

        reminders = self._read_json("reminders", [])
        future: list[dict[str, Any]] = []
        for item in reminders:
            due_ts = float(item.get("due_ts", 0.0))
            if due_ts <= now_ts:
                text = str(item.get("text", "")).strip()
                if text:
                    due_messages.append(f"Напоминание: {text}.")
                    self.inc_metric("reminders_fired_total")
            else:
                future.append(item)
        if len(future) != len(reminders):
            self._write_json("reminders", future)

        schedules = self._read_json("schedules", [])
        changed = False
        for item in schedules:
            hour = int(item.get("hour", -1))
            minute = int(item.get("minute", -1))
            days = [int(day) for day in item.get("days", [])]
            if now_dt.weekday() not in days:
                continue
            if hour != now_dt.hour or minute != now_dt.minute:
                continue
            fire_key = now_dt.strftime("%Y-%m-%d %H:%M")
            if str(item.get("last_fired_key", "")) == fire_key:
                continue
            item["last_fired_key"] = fire_key
            text = str(item.get("text", "")).strip()
            if text:
                due_messages.append(f"Запланированная задача: {text}.")
                self.inc_metric("schedules_fired_total")
            changed = True
        if changed:
            self._write_json("schedules", schedules)

        return due_messages

    def run_housekeeping(self) -> list[str]:
        messages = self.poll_due_notifications()
        auto_backup_message = self._auto_backup_if_due()
        if auto_backup_message:
            messages.append(auto_backup_message)
        return messages

    def add_calendar_event(self, title: str, at_iso: str, notes: str = "") -> str:
        title_clean = title.strip()
        if not title_clean:
            return "Название события пустое."
        try:
            datetime.fromisoformat(at_iso)
        except ValueError:
            return "Неверный формат даты события. Используйте ISO."
        events = self._read_json("calendar", [])
        event_id = str(uuid.uuid4())
        events.append({"id": event_id, "title": title_clean, "at": at_iso, "notes": notes.strip()})
        events.sort(key=lambda item: str(item.get("at", "")))
        self._write_json("calendar", events)
        self._record_history("add_calendar", {"id": event_id}, {"action": "delete_calendar", "id": event_id})
        return f"Событие добавлено ({event_id[:8]}): {title_clean}."

    def list_calendar_events(self) -> str:
        events = self._read_json("calendar", [])
        if not events:
            return "Событий в календаре нет."
        parts = [f"Событий: {len(events)}."]
        for index, item in enumerate(events[:10], start=1):
            parts.append(f"{index}. {item.get('at', '')} - {item.get('title', '')}.")
        if len(events) > 10:
            parts.append("Показала первые десять.")
        return " ".join(parts)

    def delete_calendar_event(self, event_id: str) -> str:
        events = self._read_json("calendar", [])
        filtered = [item for item in events if str(item.get("id", "")).strip() != event_id.strip()]
        if len(filtered) == len(events):
            return "Событие не найдено."
        self._write_json("calendar", filtered)
        return "Событие удалено."

    def fetch_email_headers(self, limit: int = 5) -> str:
        host = self._env("LISA_IMAP_HOST")
        user = self._env("LISA_IMAP_USER")
        password = self._env("LISA_IMAP_PASS")
        mailbox = self._env("LISA_IMAP_MAILBOX", "INBOX")
        if not host or not user or not password:
            return "Не настроены переменные LISA_IMAP_HOST/LISA_IMAP_USER/LISA_IMAP_PASS."

        try:
            with imaplib.IMAP4_SSL(host) as client:
                client.login(user, password)
                client.select(mailbox)
                status, data = client.search(None, "ALL")
                if status != "OK":
                    return "Не удалось получить список писем."
                ids = data[0].split()[-max(1, limit) :]
                if not ids:
                    return "Писем не найдено."
                parts = [f"Последние письма ({len(ids)}):"]
                for message_id in reversed(ids):
                    status, msg_data = client.fetch(message_id, "(BODY.PEEK[HEADER.FIELDS (SUBJECT FROM DATE)])")
                    if status != "OK" or not msg_data:
                        continue
                    raw = msg_data[0][1].decode(errors="ignore")
                    subject = self._extract_header(raw, "Subject")
                    sender = self._extract_header(raw, "From")
                    date = self._extract_header(raw, "Date")
                    parts.append(f"- {subject} | {sender} | {date}")
                return " ".join(parts)
        except Exception as error:
            self.inc_metric("errors_total")
            return f"Ошибка чтения почты: {error}"

    def send_telegram_message(self, text: str) -> str:
        token = self._env("LISA_TELEGRAM_BOT_TOKEN")
        chat_id = self._env("LISA_TELEGRAM_CHAT_ID")
        if not token or not chat_id:
            return "Не настроены LISA_TELEGRAM_BOT_TOKEN и LISA_TELEGRAM_CHAT_ID."
        try:
            response = self._http_post_with_retries(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json_payload={"chat_id": chat_id, "text": text},
            )
            if response is None:
                return "Telegram временно недоступен."
            if response.status_code >= 400:
                return f"Telegram ошибка: {response.status_code}."
            return "Сообщение отправлено в Telegram."
        except Exception as error:
            self.inc_metric("errors_total")
            return f"Ошибка Telegram: {error}"

    def home_assistant_service(
        self,
        *,
        domain: str,
        service: str,
        data: dict[str, Any] | None = None,
        base_url: str | None = None,
        token: str | None = None,
    ) -> str:
        url = (base_url or self._env("LISA_HA_URL", "")).rstrip("/")
        auth_token = token or self._env("LISA_HA_TOKEN")
        if not url or not auth_token:
            return "Не настроены LISA_HA_URL и LISA_HA_TOKEN."
        endpoint = f"{url}/api/services/{domain.strip()}/{service.strip()}"
        try:
            response = self._http_post_with_retries(
                endpoint,
                json_payload=data or {},
                headers={"Authorization": f"Bearer {auth_token}"},
            )
            if response is None:
                return "Home Assistant временно недоступен."
            if response.status_code >= 400:
                return f"Home Assistant ошибка: {response.status_code}."
            return "Команда Home Assistant выполнена."
        except Exception as error:
            self.inc_metric("errors_total")
            return f"Ошибка Home Assistant: {error}"

    def mqtt_publish(self, *, topic: str, payload: str) -> str:
        host = self._env("LISA_MQTT_HOST")
        if not host:
            return "Не задан LISA_MQTT_HOST."
        port = int(self._env("LISA_MQTT_PORT", "1883"))
        try:
            import paho.mqtt.publish as publish
        except Exception:
            return "Для MQTT установите paho-mqtt."
        try:
            publish.single(topic=topic, payload=payload, hostname=host, port=port)
            return f"MQTT отправлено в '{topic}'."
        except Exception as error:
            self.inc_metric("errors_total")
            return f"MQTT ошибка: {error}"

    def create_backup(self, name: str | None = None) -> str:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "backup")).strip("_") or "backup"
        passphrase = str(self._env("LISA_BACKUP_PASSPHRASE", "") or "").strip()
        encrypted = bool(passphrase)
        suffix = ".zip.enc" if encrypted else ".zip"
        backup_path = self.backups_dir / f"{safe_name}_{stamp}{suffix}"
        temp_zip = self.backups_dir / f".tmp_{uuid.uuid4().hex}.zip"

        try:
            manifest_files: dict[str, str] = {}
            with zipfile.ZipFile(temp_zip, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
                for path in self.root.rglob("*"):
                    if not path.is_file():
                        continue
                    if self.backups_dir in path.parents:
                        continue
                    if "__pycache__" in path.parts:
                        continue
                    if any(part.startswith(".restore_") for part in path.parts):
                        continue
                    relative = path.relative_to(self.root)
                    archive_name = self._archive_name(relative)
                    archive.write(path, arcname=archive_name)
                    manifest_files[archive_name] = self._sha256_file(path)

                manifest_payload = {
                    "format": "lisa_backup_v2",
                    "created_at": datetime.now().isoformat(timespec="seconds"),
                    "encrypted": encrypted,
                    "files": manifest_files,
                }
                archive.writestr(
                    BACKUP_MANIFEST_NAME,
                    json.dumps(manifest_payload, ensure_ascii=False, sort_keys=True),
                )

            if encrypted:
                encrypted_bytes = self._encrypt_backup_bytes(temp_zip.read_bytes(), passphrase=passphrase)
                backup_path.write_bytes(encrypted_bytes)
                temp_zip.unlink(missing_ok=True)
            else:
                temp_zip.replace(backup_path)
        except Exception as error:
            temp_zip.unlink(missing_ok=True)
            self.inc_metric("errors_total")
            return f"Ошибка создания backup: {error}"

        self._enforce_backup_retention()
        self._record_history("create_backup", {"path": str(backup_path)}, {"action": ""})
        if encrypted:
            return f"Backup создан (encrypted): {backup_path}"
        return f"Backup создан: {backup_path}"

    def list_backups(self) -> str:
        backups = sorted(self._iter_backup_files(), key=lambda path: path.stat().st_mtime)
        if not backups:
            return "Backup-файлы не найдены."
        parts = [f"Backup-файлов: {len(backups)}."]
        for index, path in enumerate(backups[-10:], start=1):
            parts.append(f"{index}. {path.name}.")
        return " ".join(parts)

    def restore_backup(self, backup_name: str, *, dry_run: bool = False) -> str:
        target = (self.backups_dir / backup_name).resolve()
        if not target.exists() or not self._is_backup_filename(target.name):
            return "Backup-файл не найден."
        if self.backups_dir not in target.parents:
            return "Некорректный путь backup."

        passphrase = str(self._env("LISA_BACKUP_PASSPHRASE", "") or "").strip()
        staging: Path | None = None
        try:
            archive_bytes = self._load_backup_archive_bytes(target, passphrase=passphrase)
            with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
                members = self._safe_archive_members(archive)
                manifest = self._read_backup_manifest(archive)
                file_names = [self._archive_name(relative) for _, relative in members]
                if dry_run:
                    preview = ", ".join(file_names[:10]) if file_names else "пустой архив"
                    encryption_label = "encrypted" if self._is_encrypted_backup(target) else "plain"
                    return (
                        f"Dry-run restore: {len(file_names)} файлов ({encryption_label}). "
                        f"Пример: {preview}"
                    )

                staging = self.root / f".restore_{uuid.uuid4().hex[:8]}"
                staging.mkdir(parents=True, exist_ok=True)
                staging_resolved = staging.resolve()
                for info, relative in members:
                    destination = (staging / relative).resolve()
                    if staging_resolved not in destination.parents and destination != staging_resolved:
                        raise ValueError("Недопустимый путь распаковки.")
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info, mode="r") as source, destination.open("wb") as output:
                        shutil.copyfileobj(source, output)
        except Exception as error:
            if staging is not None:
                shutil.rmtree(staging, ignore_errors=True)
            self.inc_metric("errors_total")
            return f"Ошибка restore: {error}"

        try:
            manifest_error = self._validate_manifest(staging, manifest)
            if manifest_error:
                raise ValueError(manifest_error)
            root_resolved = self.root.resolve()
            for path in staging.rglob("*"):
                if not path.is_file():
                    continue
                relative = path.relative_to(staging)
                destination = (self.root / relative).resolve()
                if root_resolved not in destination.parents and destination != root_resolved:
                    raise ValueError("Недопустимый путь назначения при restore.")
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, destination)
        except Exception as error:
            self.inc_metric("errors_total")
            return f"Ошибка restore: {error}"
        finally:
            if staging is not None:
                shutil.rmtree(staging, ignore_errors=True)
        self._record_history("restore_backup", {"path": str(target)}, {"action": ""})
        return f"Restore выполнен из {target.name}."

    def browser_action(
        self,
        *,
        action: str,
        url: str | None = None,
        query: str | None = None,
        selector: str | None = None,
        text: str | None = None,
    ) -> str:
        mode = action.strip().lower()
        if mode == "open" and url:
            opened = webbrowser.open(url, new=2)
            return "Открыла страницу в браузере." if opened else "Не удалось открыть браузер."
        if mode == "search" and query:
            opened = webbrowser.open(f"https://www.google.com/search?q={quote_plus(query)}", new=2)
            return "Открыла поиск в браузере." if opened else "Не удалось открыть поиск."

        try:
            from playwright.sync_api import sync_playwright
        except Exception:
            return "Для расширенного браузер-контроля установите playwright."

        target_url = url or self._env("LISA_BROWSER_URL", "https://www.google.com")
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page()
                page.goto(target_url, wait_until="domcontentloaded")
                if mode == "click" and selector:
                    page.click(selector, timeout=5000)
                    browser.close()
                    return f"Клик по {selector} выполнен."
                if mode == "type" and selector and text is not None:
                    page.fill(selector, text)
                    browser.close()
                    return f"Текст введён в {selector}."
                browser.close()
                return "Команда браузера выполнена."
        except Exception as error:
            self.inc_metric("errors_total")
            return f"Ошибка браузер-автоматизации: {error}"

    def ocr_image(self, image_path: str) -> str:
        path = Path(image_path).expanduser()
        if not path.exists():
            return "Файл изображения не найден."
        try:
            import pytesseract
            from PIL import Image
        except Exception:
            return "Для OCR установите pytesseract и Pillow."
        try:
            text = pytesseract.image_to_string(Image.open(path), lang="rus+eng")
        except Exception as error:
            self.inc_metric("errors_total")
            return f"OCR ошибка: {error}"
        cleaned = re.sub(r"\s+", " ", text).strip()
        if not cleaned:
            return "Текст на изображении не найден."
        return f"OCR: {cleaned[:500]}"

    def rag_search(self, query: str, root: str | None = None) -> str:
        query_clean = query.strip().lower()
        if not query_clean:
            return "Пустой запрос RAG."
        root_path = Path(root or self._env("LISA_RAG_ROOT", self.settings.default_rag_root)).expanduser().resolve()
        if not root_path.exists():
            return f"Папка RAG не найдена: {root_path}"

        tokens = [token for token in re.split(r"\W+", query_clean) if len(token) > 1]
        if not tokens:
            return "Слишком короткий запрос для RAG."

        candidates: list[tuple[float, Path, str]] = []
        for path in self._iter_rag_files(root_path):
            text = self._read_text_safe(path, limit_bytes=250_000)
            if not text:
                continue
            lower = text.lower()
            score = 0.0
            for token in tokens:
                count = lower.count(token)
                if count:
                    score += 1.0 + min(3.0, count * 0.2)
            if score == 0.0:
                continue
            snippet = self._best_snippet(text, tokens)
            candidates.append((score, path, snippet))

        if not candidates:
            return "По локальным документам совпадений не найдено."
        candidates.sort(key=lambda item: item[0], reverse=True)
        parts = ["Нашла в локальных файлах:"]
        for index, (_, path, snippet) in enumerate(candidates[:3], start=1):
            parts.append(f"{index}. {path}: {snippet}")
        return " ".join(parts)

    def list_plugins(self) -> str:
        plugins = sorted(path.stem for path in self.plugins_dir.glob("*.py") if path.is_file())
        if not plugins:
            return "Плагины не найдены."
        return "Плагины: " + ", ".join(plugins)

    def run_plugin(self, name: str, args: dict[str, Any] | None = None) -> str:
        plugin_name = name.strip()
        if not plugin_name:
            return "Имя плагина пустое."
        plugin_path = self.plugins_dir / f"{plugin_name}.py"
        if not plugin_path.exists():
            return f"Плагин '{plugin_name}' не найден."
        try:
            spec = importlib.util.spec_from_file_location(f"lisa_plugin_{plugin_name}", plugin_path)
            if spec is None or spec.loader is None:
                return "Не удалось загрузить плагин."
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            run_fn = getattr(module, "run", None)
            if run_fn is None or not callable(run_fn):
                return "Плагин не содержит функцию run(args)."
            result = run_fn(args or {})
            return str(result)
        except Exception as error:
            self.inc_metric("errors_total")
            return f"Ошибка плагина: {error}"

    def undo_last_action(self) -> str:
        path = self.paths["history"]
        if not path.exists():
            return "История действий пуста."
        lines = path.read_text(encoding="utf-8").splitlines()
        if not lines:
            return "История действий пуста."
        last = None
        while lines:
            raw = lines.pop()
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                continue
            last = payload
            break
        if last is None:
            return "Нет действий для отката."

        undo = last.get("undo", {})
        action = str(undo.get("action", "")).strip()
        result = "Откат для действия не поддерживается."
        if action == "delete_pref":
            key = str(undo.get("key", "")).strip()
            result = self.delete_preference(key)
        elif action == "set_pref":
            key = str(undo.get("key", "")).strip()
            value = str(undo.get("value", "")).strip()
            result = self.set_preference(key, value)
        elif action == "delete_reminder":
            reminder_id = str(undo.get("id", "")).strip()
            result = self.remove_reminder(reminder_id)
        elif action == "delete_schedule":
            schedule_id = str(undo.get("id", "")).strip()
            result = self.remove_schedule(schedule_id)
        elif action == "delete_calendar":
            event_id = str(undo.get("id", "")).strip()
            result = self.delete_calendar_event(event_id)

        path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        return f"Undo: {result}"

    def _record_history(self, action: str, payload: dict[str, Any], undo: dict[str, Any]) -> None:
        event = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "action": action,
            "payload": payload,
            "undo": undo,
        }
        with self.paths["history"].open("a", encoding="utf-8") as file:
            file.write(json.dumps(event, ensure_ascii=False))
            file.write("\n")
        self._trim_history()

    def _trim_history(self) -> None:
        path = self.paths["history"]
        if not path.exists():
            return
        lines = path.read_text(encoding="utf-8").splitlines()
        max_items = self.settings.max_history_items
        if len(lines) <= max_items:
            return
        trimmed = lines[-max_items:]
        path.write_text("\n".join(trimmed) + "\n", encoding="utf-8")

    def _read_json(self, name: str, default: Any) -> Any:
        path = self.paths[name]
        if not path.exists():
            return default
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return default
        if isinstance(default, dict) and isinstance(payload, dict):
            return payload
        if isinstance(default, list) and isinstance(payload, list):
            return payload
        return default

    def _write_json(self, name: str, value: Any) -> None:
        path = self.paths[name]
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def _env(key: str, default: str | None = None) -> str | None:
        import os

        value = os.environ.get(key)
        if value is None:
            return default
        return value

    @staticmethod
    def _extract_header(raw_headers: str, key: str) -> str:
        pattern = re.compile(rf"^{re.escape(key)}:\s*(.+)$", flags=re.IGNORECASE | re.MULTILINE)
        match = pattern.search(raw_headers)
        return match.group(1).strip() if match else "-"

    @staticmethod
    def _iter_rag_files(root: Path) -> list[Path]:
        allowed = {".txt", ".md", ".rst", ".log", ".json", ".yaml", ".yml", ".csv", ".py"}
        paths: list[Path] = []
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() not in allowed:
                continue
            if ".venv" in path.parts or "__pycache__" in path.parts or ".git" in path.parts:
                continue
            paths.append(path)
        return paths

    @staticmethod
    def _read_text_safe(path: Path, *, limit_bytes: int) -> str:
        try:
            data = path.read_bytes()[:limit_bytes]
        except OSError:
            return ""
        return data.decode("utf-8", errors="ignore")

    @staticmethod
    def _best_snippet(text: str, tokens: list[str]) -> str:
        lower = text.lower()
        best_index = -1
        for token in tokens:
            index = lower.find(token)
            if index != -1:
                best_index = index
                break
        if best_index == -1:
            snippet = text[:220]
        else:
            start = max(0, best_index - 80)
            end = min(len(text), best_index + 140)
            snippet = text[start:end]
        snippet = re.sub(r"\s+", " ", snippet).strip()
        return snippet[:240]

    @staticmethod
    def _archive_name(path: Path) -> str:
        return str(path).replace("\\", "/")

    @staticmethod
    def _is_backup_filename(name: str) -> bool:
        lowered = name.lower()
        return lowered.endswith(".zip") or lowered.endswith(".zip.enc")

    @staticmethod
    def _is_encrypted_backup(path: Path) -> bool:
        return path.name.lower().endswith(".zip.enc")

    def _iter_backup_files(self) -> list[Path]:
        backups: list[Path] = []
        for path in self.backups_dir.iterdir():
            if not path.is_file():
                continue
            if not self._is_backup_filename(path.name):
                continue
            backups.append(path)
        return backups

    @staticmethod
    def _normalize_archive_member(name: str) -> Path | None:
        normalized = str(name).replace("\\", "/")
        candidate = Path(normalized)
        if candidate.is_absolute():
            return None
        parts: list[str] = []
        for part in candidate.parts:
            if part in {"", "."}:
                continue
            if part == "..":
                return None
            if re.fullmatch(r"[a-zA-Z]:", part):
                return None
            parts.append(part)
        if not parts:
            return Path(".")
        return Path(*parts)

    def _safe_archive_members(self, archive: zipfile.ZipFile) -> list[tuple[zipfile.ZipInfo, Path]]:
        members: list[tuple[zipfile.ZipInfo, Path]] = []
        for info in archive.infolist():
            normalized = self._normalize_archive_member(info.filename)
            if normalized is None:
                raise ValueError(f"Недопустимый путь в backup: {info.filename}")
            if info.is_dir():
                continue
            if self._archive_name(normalized) == BACKUP_MANIFEST_NAME:
                continue
            members.append((info, normalized))
        return members

    def _read_backup_manifest(self, archive: zipfile.ZipFile) -> dict[str, str] | None:
        try:
            raw_manifest = archive.read(BACKUP_MANIFEST_NAME)
        except KeyError:
            return None

        try:
            payload = json.loads(raw_manifest.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("Manifest backup повреждён.") from error
        if not isinstance(payload, dict):
            raise ValueError("Manifest backup имеет неверный формат.")

        files_payload = payload.get("files")
        if not isinstance(files_payload, dict):
            raise ValueError("Manifest backup не содержит контрольных сумм файлов.")

        result: dict[str, str] = {}
        for raw_path, raw_digest in files_payload.items():
            if not isinstance(raw_path, str):
                raise ValueError("Manifest backup содержит некорректный путь.")
            normalized = self._normalize_archive_member(raw_path)
            if normalized is None or normalized == Path("."):
                raise ValueError("Manifest backup содержит небезопасный путь.")
            digest = str(raw_digest).strip().lower()
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("Manifest backup содержит некорректный hash.")
            result[self._archive_name(normalized)] = digest
        return result

    def _validate_manifest(self, staging_root: Path, manifest: dict[str, str] | None) -> str | None:
        if not manifest:
            return None
        staging_resolved = staging_root.resolve()
        for archive_name, expected_digest in manifest.items():
            normalized = self._normalize_archive_member(archive_name)
            if normalized is None or normalized == Path("."):
                return "Ошибка manifest: некорректный путь."
            file_path = (staging_root / normalized).resolve()
            if staging_resolved not in file_path.parents and file_path != staging_resolved:
                return "Ошибка manifest: путь вышел за пределы staging."
            if not file_path.exists() or not file_path.is_file():
                return f"Ошибка manifest: отсутствует файл {archive_name}."
            actual_digest = self._sha256_file(file_path)
            if actual_digest != expected_digest:
                return f"Ошибка manifest: повреждён файл {archive_name}."
        return None

    @staticmethod
    def _sha256_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as file:
            while True:
                chunk = file.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()

    def _load_backup_archive_bytes(self, backup_path: Path, *, passphrase: str) -> bytes:
        payload = backup_path.read_bytes()
        if self._is_encrypted_backup(backup_path):
            if not passphrase:
                raise ValueError("Для зашифрованного backup задайте LISA_BACKUP_PASSPHRASE.")
            return self._decrypt_backup_bytes(payload, passphrase=passphrase)
        return payload

    @staticmethod
    def _encrypt_backup_bytes(payload: bytes, *, passphrase: str) -> bytes:
        clean_passphrase = passphrase.strip()
        if not clean_passphrase:
            raise ValueError("Пароль для шифрования backup пустой.")
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except Exception as error:
            raise RuntimeError(
                "Для encrypted backup установите пакет cryptography (pip install 'lisa-voice[security]')."
            ) from error

        salt = os.urandom(16)
        nonce = os.urandom(12)
        iterations = 390_000
        key = hashlib.pbkdf2_hmac(
            "sha256",
            clean_passphrase.encode("utf-8"),
            salt,
            iterations,
            dklen=32,
        )
        encrypted = AESGCM(key).encrypt(nonce, payload, b"lisa-backup-v1")
        return BACKUP_ENCRYPTION_MAGIC + iterations.to_bytes(4, byteorder="big") + salt + nonce + encrypted

    @staticmethod
    def _decrypt_backup_bytes(payload: bytes, *, passphrase: str) -> bytes:
        clean_passphrase = passphrase.strip()
        if not clean_passphrase:
            raise ValueError("Пароль для расшифровки backup пустой.")
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except Exception as error:
            raise RuntimeError(
                "Для encrypted backup установите пакет cryptography (pip install 'lisa-voice[security]')."
            ) from error

        if not payload.startswith(BACKUP_ENCRYPTION_MAGIC):
            raise ValueError("Неизвестный формат encrypted backup.")
        offset = len(BACKUP_ENCRYPTION_MAGIC)
        if len(payload) < offset + 4 + 16 + 12 + 16:
            raise ValueError("Encrypted backup повреждён.")

        iterations = int.from_bytes(payload[offset : offset + 4], byteorder="big")
        offset += 4
        if iterations < 100_000:
            raise ValueError("Параметры encrypted backup некорректны.")
        salt = payload[offset : offset + 16]
        offset += 16
        nonce = payload[offset : offset + 12]
        offset += 12
        encrypted = payload[offset:]

        key = hashlib.pbkdf2_hmac(
            "sha256",
            clean_passphrase.encode("utf-8"),
            salt,
            iterations,
            dklen=32,
        )
        try:
            return AESGCM(key).decrypt(nonce, encrypted, b"lisa-backup-v1")
        except Exception as error:
            raise ValueError("Не удалось расшифровать backup (неверный пароль или повреждён файл).") from error

    def _auto_backup_if_due(self) -> str | None:
        hour_raw = self._env("LISA_AUTO_BACKUP_HOUR")
        if hour_raw is None or not str(hour_raw).strip():
            return None
        try:
            scheduled_hour = max(0, min(23, int(hour_raw)))
        except (TypeError, ValueError):
            return None

        now = datetime.now()
        if now.hour != scheduled_hour:
            return None

        state = self._read_json("housekeeping", {})
        if not isinstance(state, dict):
            state = {}
        day_key = now.strftime("%Y-%m-%d")
        if str(state.get("last_auto_backup_day", "")) == day_key:
            return None

        message = self.create_backup("auto")
        state["last_auto_backup_day"] = day_key
        self._write_json("housekeeping", state)
        return f"Авто-backup: {message}"

    def _enforce_backup_retention(self) -> None:
        retention_raw = self._env("LISA_BACKUP_RETENTION")
        if retention_raw and str(retention_raw).strip():
            try:
                retention = max(1, int(retention_raw))
            except (TypeError, ValueError):
                retention = self.settings.max_backup_files
        else:
            retention = self.settings.max_backup_files

        backups = sorted(self._iter_backup_files(), key=lambda path: path.stat().st_mtime)
        if len(backups) <= retention:
            return
        to_delete = backups[: len(backups) - retention]
        for path in to_delete:
            path.unlink(missing_ok=True)

    def _http_post_with_retries(
        self,
        url: str,
        *,
        json_payload: dict[str, Any],
        headers: dict[str, str] | None = None,
        timeout: float = 15.0,
        attempts: int = 3,
    ) -> requests.Response | None:
        for attempt in range(attempts):
            try:
                response = requests.post(url, json=json_payload, headers=headers, timeout=timeout)
            except Exception:
                response = None
            if response is not None and response.status_code < 500:
                return response
            if attempt + 1 < attempts:
                time.sleep(0.5 * (attempt + 1))
        return response
