from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
import math
from queue import Empty, Queue
import threading
from typing import Any, Generator, Iterator

import numpy as np
import sounddevice as sd


@dataclass(frozen=True)
class AudioSettings:
    sample_rate: int = 16_000
    input_device_id: int | None = None
    output_device_id: int | None = None
    block_duration: float = 0.2
    silence_threshold: float = 0.02
    adaptive_silence: bool = True
    adaptive_silence_multiplier: float = 2.2
    silence_duration: float = 1.0
    preroll_duration: float = 0.3
    max_phrase_duration: float = 8.0
    noise_gate_level: float = 0.007
    normalize_audio: bool = True
    target_rms: float = 0.08
    max_gain: float = 5.0


class SpeechSegmentRecorder:
    """Collects microphone frames and yields voiced PCM segments."""

    def __init__(self, settings: AudioSettings | None = None) -> None:
        self.settings = settings or AudioSettings()
        self._frames: Queue[np.ndarray] = Queue()

    @contextmanager
    def open(self, *, stop_event: threading.Event | None = None) -> Generator[Iterator[bytes], None, None]:
        block_size = int(self.settings.sample_rate * self.settings.block_duration)
        with sd.InputStream(
            samplerate=self.settings.sample_rate,
            channels=1,
            dtype="float32",
            blocksize=block_size,
            device=self.settings.input_device_id,
            callback=self._on_audio,
        ):
            yield self.iter_segments(stop_event=stop_event)

    def _on_audio(self, indata, frames, time_info, status) -> None:
        del frames, time_info, status
        self._frames.put(indata.copy())

    def discard_buffer(self) -> None:
        while True:
            try:
                self._frames.get_nowait()
            except Empty:
                return

    def iter_segments(self, *, stop_event: threading.Event | None = None) -> Iterator[bytes]:
        max_preroll_blocks = max(
            1,
            math.ceil(self.settings.preroll_duration / self.settings.block_duration),
        )
        silence_blocks_needed = max(
            1,
            math.ceil(self.settings.silence_duration / self.settings.block_duration),
        )
        max_phrase_blocks = max(
            1,
            math.ceil(self.settings.max_phrase_duration / self.settings.block_duration),
        )

        preroll: deque[np.ndarray] = deque(maxlen=max_preroll_blocks)
        phrase_blocks: list[np.ndarray] = []
        silent_blocks = 0
        noise_floor = self.settings.silence_threshold * 0.5

        while True:
            if stop_event is not None and stop_event.is_set():
                return
            try:
                frame = self._frames.get(timeout=0.2)
            except Empty:
                continue
            cleaned_frame = self._apply_noise_gate(frame, self.settings.noise_gate_level)
            prepared_frame = self._normalize_frame(
                cleaned_frame,
                enabled=self.settings.normalize_audio,
                target_rms=self.settings.target_rms,
                max_gain=self.settings.max_gain,
            )
            level = self._calculate_level(prepared_frame)

            if self.settings.adaptive_silence:
                if not phrase_blocks:
                    noise_floor = (noise_floor * 0.95) + (level * 0.05)
                dynamic_threshold = max(
                    self.settings.silence_threshold,
                    noise_floor * self.settings.adaptive_silence_multiplier,
                )
            else:
                dynamic_threshold = self.settings.silence_threshold

            is_speech = level >= dynamic_threshold
            preroll.append(prepared_frame)

            if not phrase_blocks:
                if not is_speech:
                    continue
                phrase_blocks.extend(preroll)
                silent_blocks = 0
                continue

            phrase_blocks.append(prepared_frame)
            if is_speech:
                silent_blocks = 0
            else:
                silent_blocks += 1

            if silent_blocks >= silence_blocks_needed or len(phrase_blocks) >= max_phrase_blocks:
                yield self._to_pcm_bytes(phrase_blocks)
                phrase_blocks = []
                silent_blocks = 0
                preroll.clear()

    @staticmethod
    def _calculate_level(frame: np.ndarray) -> float:
        squared = np.square(frame, dtype=np.float32)
        mean = float(np.mean(squared))
        return float(np.sqrt(mean))

    @staticmethod
    def _to_pcm_bytes(frames: list[np.ndarray]) -> bytes:
        merged = np.concatenate(frames, axis=0).reshape(-1)
        clamped = np.clip(merged, -1.0, 1.0)
        return (clamped * 32767).astype(np.int16).tobytes()

    @staticmethod
    def _apply_noise_gate(frame: np.ndarray, threshold: float) -> np.ndarray:
        if threshold <= 0:
            return frame
        gated = frame.copy()
        gated[np.abs(gated) < threshold] = 0.0
        return gated

    @staticmethod
    def _normalize_frame(frame: np.ndarray, *, enabled: bool, target_rms: float, max_gain: float) -> np.ndarray:
        if not enabled:
            return frame
        safe_target = max(0.01, float(target_rms))
        safe_max_gain = max(1.0, float(max_gain))
        rms = SpeechSegmentRecorder._calculate_level(frame)
        if rms <= 1e-5:
            return frame
        gain = min(safe_max_gain, safe_target / rms)
        if gain <= 1.01:
            return frame
        amplified = frame * gain
        return np.clip(amplified, -1.0, 1.0).astype(np.float32)


class AudioDeviceManager:
    @staticmethod
    def _query_devices() -> list[dict[str, Any]]:
        devices = sd.query_devices()
        return list(devices)

    @staticmethod
    def list_input_devices() -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for index, device in enumerate(AudioDeviceManager._query_devices()):
            if int(device.get("max_input_channels", 0)) <= 0:
                continue
            entries.append(
                {
                    "id": index,
                    "name": str(device.get("name", f"Input {index}")),
                    "max_input_channels": int(device.get("max_input_channels", 0)),
                    "default_samplerate": float(device.get("default_samplerate", 0.0)),
                }
            )
        return entries

    @staticmethod
    def list_output_devices() -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for index, device in enumerate(AudioDeviceManager._query_devices()):
            if int(device.get("max_output_channels", 0)) <= 0:
                continue
            entries.append(
                {
                    "id": index,
                    "name": str(device.get("name", f"Output {index}")),
                    "max_output_channels": int(device.get("max_output_channels", 0)),
                    "default_samplerate": float(device.get("default_samplerate", 0.0)),
                }
            )
        return entries
