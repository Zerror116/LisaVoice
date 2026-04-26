import time

from lisa_voice.ui.audio_meter import AudioLevelMonitor


def test_audio_meter_reports_no_signal_when_stream_has_no_frames() -> None:
    monitor = AudioLevelMonitor()
    monitor._stream = object()
    monitor._started_at = time.monotonic() - 2.0
    monitor._frames_seen = 0

    assert "Нет сигнала" in monitor.status()


def test_audio_meter_prompts_user_to_speak_when_signal_is_too_low() -> None:
    monitor = AudioLevelMonitor()
    monitor._stream = object()
    monitor._started_at = time.monotonic() - 0.5
    monitor._last_frame_at = time.monotonic()
    monitor._frames_seen = 3
    monitor._peak = 0.0

    assert "Скажите что-нибудь" in monitor.status()
