from pathlib import Path
from types import SimpleNamespace

from lisa_voice.stt import (
    HybridSpeechRecognizer,
    OfflineSpeechRecognizerSettings,
    OfflineSpeechRecognizer,
    WhisperSpeechRecognizer,
)


class FakeVoskRecognizer:
    def __init__(self, text: str, confidence: float) -> None:
        self.text = text
        self.confidence = confidence

    def transcribe_with_confidence(self, pcm_bytes: bytes):
        del pcm_bytes
        return self.text, self.confidence


class FakeWhisperRecognizer:
    def __init__(self, text: str | None) -> None:
        self.text = text

    def transcribe(self, pcm_bytes: bytes):
        del pcm_bytes
        return self.text


def test_hybrid_prefers_whisper_when_wake_word_found_in_whisper() -> None:
    settings = OfflineSpeechRecognizerSettings(whisper_vosk_threshold=0.86)
    recognizer = HybridSpeechRecognizer(
        vosk_recognizer=FakeVoskRecognizer("алиса открой ютуб", 0.88),
        whisper_recognizer=FakeWhisperRecognizer("энигма открой ютуб"),
        settings=settings,
    )

    result = recognizer.transcribe(b"pcm")
    assert result == "энигма открой ютуб"


def test_hybrid_keeps_vosk_when_confident_and_wake_word_present() -> None:
    settings = OfflineSpeechRecognizerSettings(whisper_vosk_threshold=0.86)
    recognizer = HybridSpeechRecognizer(
        vosk_recognizer=FakeVoskRecognizer("энигма открой стим", 0.95),
        whisper_recognizer=FakeWhisperRecognizer("открой стим"),
        settings=settings,
    )

    result = recognizer.transcribe(b"pcm")
    assert result == "энигма открой стим"


def test_hybrid_runs_whisper_for_short_phrase() -> None:
    settings = OfflineSpeechRecognizerSettings(whisper_vosk_threshold=0.86)
    recognizer = HybridSpeechRecognizer(
        vosk_recognizer=FakeVoskRecognizer("энигма", 0.97),
        whisper_recognizer=FakeWhisperRecognizer("энигма открой github"),
        settings=settings,
    )

    result = recognizer.transcribe(b"pcm")
    assert result == "энигма открой github"


def test_offline_resolver_uses_discovered_model(monkeypatch, tmp_path: Path) -> None:
    model_dir = tmp_path / "vosk-model-small-ru-0.22"
    (model_dir / "am").mkdir(parents=True)
    monkeypatch.delenv("LISA_VOSK_MODEL", raising=False)
    monkeypatch.setattr("lisa_voice.stt.discover_downloaded_model", lambda preferred_language="ru": model_dir)

    resolved = OfflineSpeechRecognizer._resolve_model_path(None)
    assert resolved == model_dir


def test_whisper_disables_vad_filter_when_vad_asset_missing() -> None:
    class FakeModel:
        def __init__(self) -> None:
            self.calls: list[bool] = []

        def transcribe(self, samples, **kwargs):
            del samples
            self.calls.append(bool(kwargs.get("vad_filter")))
            if kwargs.get("vad_filter"):
                raise RuntimeError("NoSuchFile: silero_vad_v6.onnx missing")
            return [SimpleNamespace(text="Энигма открой ютуб")], None

    recognizer = WhisperSpeechRecognizer.__new__(WhisperSpeechRecognizer)
    recognizer.settings = OfflineSpeechRecognizerSettings()
    recognizer._model = FakeModel()
    recognizer._vad_filter_enabled = True

    result = recognizer.transcribe((b"\x00\x01") * 160)

    assert result == "энигма открой ютуб"
    assert recognizer._vad_filter_enabled is False
    assert recognizer._model.calls == [True, False]
