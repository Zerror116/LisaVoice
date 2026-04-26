from __future__ import annotations

from lisa_voice.commands import CommandParser
from lisa_voice.settings import WakeEngineRuntimeSettings
from lisa_voice.wake import SttWakeFallbackDetector, create_wake_detector


def test_openwakeword_without_models_falls_back_to_stt_detector() -> None:
    parser = CommandParser(wake_words=["энигма", "лиса"])
    detector = create_wake_detector(
        settings=WakeEngineRuntimeSettings(
            engine="openwakeword",
            model_dir="/tmp/non-existent-lisa-wake-models",
            threshold=0.5,
            cooldown_ms=900,
        ),
        parser=parser,
        sample_rate=16_000,
    )
    assert isinstance(detector, SttWakeFallbackDetector)
    assert detector.requires_transcript is True


def test_stt_wake_detector_detects_wake_word() -> None:
    parser = CommandParser(wake_words=["энигма"])
    detector = SttWakeFallbackDetector(parser=parser)
    detection = detector.poll_event(pcm_bytes=b"", transcript="Энигма открой ютуб")
    assert detection is not None
    assert detection.detected is True
    assert detection.source == "stt_fallback"


def test_stt_wake_detector_ignores_wake_word_far_from_start() -> None:
    parser = CommandParser(wake_words=["энигма"])
    detector = SttWakeFallbackDetector(parser=parser)
    detection = detector.poll_event(
        pcm_bytes=b"",
        transcript="добрый вечер как дела энигма открой ютуб",
    )
    assert detection is None
