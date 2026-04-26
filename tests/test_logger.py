import json
from pathlib import Path

from lisa_voice.logger import JsonLogger, LoggerSettings


def test_json_logger_writes_file(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    logger = JsonLogger(LoggerSettings(path=path))
    logger.log("test_event", value=42)

    payload = path.read_text(encoding="utf-8")
    record = json.loads(payload.strip())
    assert record["event"] == "test_event"
    assert record["payload"]["value"] == 42
    assert "integrity" in record


def test_logger_integrity_verification_detects_tampering(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    logger = JsonLogger(LoggerSettings(path=path))
    logger.log("event_1", value=1)
    logger.log("event_2", value=2)

    valid, _ = logger.verify_integrity()
    assert valid is True

    lines = path.read_text(encoding="utf-8").splitlines()
    second = json.loads(lines[1])
    second["payload"]["value"] = 999
    lines[1] = json.dumps(second, ensure_ascii=False)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    valid_after_tamper, message = logger.verify_integrity()
    assert valid_after_tamper is False
    assert "digest" in message


def test_logger_signs_records_when_key_is_set(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    logger = JsonLogger(LoggerSettings(path=path, signing_key="secret"))
    logger.log("signed_event", value=10)

    record = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    integrity = record.get("integrity", {})
    assert "sig" in integrity
