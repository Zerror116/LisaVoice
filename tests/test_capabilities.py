from pathlib import Path
import zipfile

from lisa_voice.capabilities import CapabilityHub, CapabilityHubSettings


def test_preferences_roundtrip(tmp_path: Path) -> None:
    hub = CapabilityHub(CapabilityHubSettings(root=tmp_path))
    save = hub.set_preference("theme", "dark")
    read = hub.get_preference("theme")
    listed = hub.list_preferences()

    assert "Сохранила" in save
    assert "theme: dark" in read
    assert "theme: dark" in listed


def test_reminder_poll_due(tmp_path: Path) -> None:
    hub = CapabilityHub(CapabilityHubSettings(root=tmp_path))
    hub.add_reminder_in("проверка", 1)
    # Force reminder due by setting timestamp in storage directly.
    reminders = hub._read_json("reminders", [])
    reminders[0]["due_ts"] = 0.0
    hub._write_json("reminders", reminders)

    due = hub.poll_due_notifications()
    assert due
    assert "проверка" in due[0]


def test_local_calendar(tmp_path: Path) -> None:
    hub = CapabilityHub(CapabilityHubSettings(root=tmp_path))
    add = hub.add_calendar_event("созвон", "2026-03-25T21:00:00")
    listed = hub.list_calendar_events()

    assert "добавлено" in add.lower()
    assert "созвон" in listed


def test_backup_and_restore(tmp_path: Path) -> None:
    hub = CapabilityHub(CapabilityHubSettings(root=tmp_path))
    hub.set_preference("theme", "dark")
    backup_message = hub.create_backup("unit")

    backup_path = Path(backup_message.split(": ", 1)[1].strip())
    assert backup_path.exists()
    assert backup_path.suffix == ".zip"

    hub.set_preference("theme", "light")
    restore_message = hub.restore_backup(backup_path.name)
    assert "Restore выполнен" in restore_message
    assert "theme: dark" in hub.get_preference("theme")


def test_backup_restore_dry_run(tmp_path: Path) -> None:
    hub = CapabilityHub(CapabilityHubSettings(root=tmp_path))
    hub.set_preference("language", "ru")
    backup_message = hub.create_backup("dry")
    backup_name = Path(backup_message.split(": ", 1)[1].strip()).name

    dry_run = hub.restore_backup(backup_name, dry_run=True)
    assert "Dry-run restore" in dry_run
    assert "preferences.json" in dry_run


def test_backup_retention(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LISA_BACKUP_RETENTION", "2")
    hub = CapabilityHub(CapabilityHubSettings(root=tmp_path))
    hub.create_backup("b1")
    hub.create_backup("b2")
    hub.create_backup("b3")

    backups = sorted((tmp_path / "backups").glob("*.zip"))
    assert len(backups) == 2


def test_restore_rejects_zip_slip_archive(tmp_path: Path) -> None:
    hub = CapabilityHub(CapabilityHubSettings(root=tmp_path))
    archive_path = tmp_path / "backups" / "danger.zip"
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("../evil.txt", "bad")

    result = hub.restore_backup("danger.zip")

    assert "Ошибка restore" in result
    assert not (tmp_path.parent / "evil.txt").exists()


def test_encrypted_backup_roundtrip(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LISA_BACKUP_PASSPHRASE", "secret")
    hub = CapabilityHub(CapabilityHubSettings(root=tmp_path))
    monkeypatch.setattr(
        hub,
        "_encrypt_backup_bytes",
        lambda payload, *, passphrase: b"enc::" + payload,
    )
    monkeypatch.setattr(
        hub,
        "_decrypt_backup_bytes",
        lambda payload, *, passphrase: payload[5:] if payload.startswith(b"enc::") else payload,
    )

    hub.set_preference("theme", "dark")
    backup_message = hub.create_backup("secure")
    backup_path = Path(backup_message.split(": ", 1)[1].strip())
    assert backup_path.name.endswith(".zip.enc")

    hub.set_preference("theme", "light")
    restored = hub.restore_backup(backup_path.name)
    assert "Restore выполнен" in restored
    assert "theme: dark" in hub.get_preference("theme")


def test_telegram_retries(monkeypatch, tmp_path: Path) -> None:
    hub = CapabilityHub(CapabilityHubSettings(root=tmp_path))
    monkeypatch.setenv("LISA_TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("LISA_TELEGRAM_CHAT_ID", "123")

    class FakeResponse:
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code

    calls = {"count": 0}

    def fake_post(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            return FakeResponse(500)
        return FakeResponse(200)

    monkeypatch.setattr("lisa_voice.capabilities.requests.post", fake_post)
    result = hub.send_telegram_message("ping")

    assert calls["count"] >= 2
    assert "отправлено" in result.lower()
