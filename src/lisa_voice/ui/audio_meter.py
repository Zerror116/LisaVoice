from __future__ import annotations

import threading
import time
from typing import Any

import numpy as np
import sounddevice as sd


class AudioLevelMonitor:
    def __init__(self, *, sample_rate: int = 16_000, block_duration: float = 0.08) -> None:
        self.sample_rate = sample_rate
        self.block_duration = block_duration
        self._lock = threading.Lock()
        self._stream: Any | None = None
        self._level = 0.0
        self._peak = 0.0
        self._error = ""
        self._started_at = 0.0
        self._last_frame_at = 0.0
        self._frames_seen = 0

    def start(self, *, input_device_id: int | None = None) -> tuple[bool, str]:
        self.stop()
        block_size = max(256, int(self.sample_rate * self.block_duration))
        try:
            sd.check_input_settings(
                device=input_device_id,
                samplerate=self.sample_rate,
                channels=1,
                dtype="float32",
            )
            stream = sd.InputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="float32",
                blocksize=block_size,
                device=input_device_id,
                callback=self._on_audio,
            )
            stream.start()
        except Exception as error:
            with self._lock:
                self._stream = None
                self._error = f"{type(error).__name__}: {error}"
            return False, self._error

        with self._lock:
            self._stream = stream
            self._level = 0.0
            self._peak = 0.0
            self._error = ""
            self._started_at = time.monotonic()
            self._last_frame_at = 0.0
            self._frames_seen = 0
        return True, ""

    def stop(self) -> None:
        stream = None
        with self._lock:
            stream = self._stream
            self._stream = None
            self._level = 0.0
            self._peak = 0.0
            self._started_at = 0.0
            self._last_frame_at = 0.0
            self._frames_seen = 0
        if stream is None:
            return
        try:
            stream.stop()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass

    def is_running(self) -> bool:
        with self._lock:
            return self._stream is not None

    def level_percent(self) -> int:
        with self._lock:
            level = self._level
        return max(0, min(100, int(level * 100)))

    def peak_percent(self) -> int:
        with self._lock:
            peak = self._peak
        return max(0, min(100, int(peak * 100)))

    def status(self) -> str:
        with self._lock:
            if self._error:
                return self._error
            if self._stream is None:
                return "Проверка микрофона не запущена"
            started_at = self._started_at
            last_frame_at = self._last_frame_at
            frames_seen = self._frames_seen
            peak = self._peak
        if frames_seen == 0 and started_at > 0 and (time.monotonic() - started_at) > 1.2:
            return "Нет сигнала от микрофона. Проверьте доступ в macOS и выбранное устройство."
        if last_frame_at > 0 and (time.monotonic() - last_frame_at) > 1.5:
            return "Поток микрофона пропал. Проверьте доступ и выбранный микрофон."
        if peak < 0.01:
            return "Проверка микрофона идёт. Скажите что-нибудь."
        return "Проверка микрофона идёт"

    def _on_audio(self, indata, frames, time_info, status) -> None:
        del frames, time_info
        if status:
            with self._lock:
                self._error = str(status)
        frame = np.asarray(indata, dtype=np.float32).reshape(-1)
        if frame.size == 0:
            return
        rms = float(np.sqrt(np.mean(np.square(frame))))
        peak = float(np.max(np.abs(frame)))
        normalized_rms = min(1.0, rms * 8.0)
        normalized_peak = min(1.0, peak * 2.5)
        with self._lock:
            self._level = (self._level * 0.65) + (normalized_rms * 0.35)
            self._peak = max(normalized_peak, self._peak * 0.92)
            self._last_frame_at = time.monotonic()
            self._frames_seen += 1
