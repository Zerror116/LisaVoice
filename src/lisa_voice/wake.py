from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import time
from typing import Protocol

import numpy as np

from lisa_voice.commands import CommandParser, normalize_text
from lisa_voice.settings import WakeEngineRuntimeSettings


@dataclass(frozen=True)
class WakeDetection:
    detected: bool
    source: str
    confidence: float = 0.0
    transcript: str | None = None


class WakeDetector(Protocol):
    requires_transcript: bool

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def poll_event(self, *, pcm_bytes: bytes, transcript: str | None = None) -> WakeDetection | None: ...


class SttWakeFallbackDetector:
    requires_transcript = True

    def __init__(self, parser: CommandParser) -> None:
        self._parser = parser
        self._wake_words = tuple(parser.wake_words)
        self._prefix_window = 3

    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None

    def poll_event(self, *, pcm_bytes: bytes, transcript: str | None = None) -> WakeDetection | None:
        del pcm_bytes
        if not transcript:
            return None
        normalized = normalize_text(transcript)
        if not self._has_wake_near_start(normalized):
            return None
        return WakeDetection(
            detected=True,
            source="stt_fallback",
            confidence=1.0,
            transcript=normalized,
        )

    def _has_wake_near_start(self, normalized: str) -> bool:
        tokens = [token for token in normalized.split() if token]
        if not tokens:
            return False
        for token in tokens[: self._prefix_window]:
            if self._is_wake_token(token):
                return True
        return False

    def _is_wake_token(self, token: str) -> bool:
        if token in self._wake_words:
            return True
        return any(
            self._first_char_compatible(token, wake_word) and self._distance_at_most_one(token, wake_word)
            for wake_word in self._wake_words
        )

    @staticmethod
    def _first_char_compatible(a: str, b: str) -> bool:
        if not a or not b:
            return False
        first_a = a[0]
        first_b = b[0]
        if first_a == first_b:
            return True
        return (first_a, first_b) in {("э", "е"), ("е", "э")}

    @staticmethod
    def _distance_at_most_one(a: str, b: str) -> bool:
        if a == b:
            return True
        if abs(len(a) - len(b)) > 1:
            return False
        if len(a) > len(b):
            a, b = b, a

        index_a = 0
        index_b = 0
        edits = 0
        while index_a < len(a) and index_b < len(b):
            if a[index_a] == b[index_b]:
                index_a += 1
                index_b += 1
                continue
            edits += 1
            if edits > 1:
                return False
            if len(a) == len(b):
                index_a += 1
            index_b += 1

        if index_b < len(b) or index_a < len(a):
            edits += 1
        return edits <= 1


class OpenWakeWordDetector:
    requires_transcript = False

    def __init__(
        self,
        *,
        settings: WakeEngineRuntimeSettings,
        parser: CommandParser,
        sample_rate: int,
    ) -> None:
        self.settings = settings
        self.parser = parser
        self.sample_rate = sample_rate
        self.threshold = max(0.05, min(0.99, float(settings.threshold)))
        self.cooldown_ms = max(250, int(settings.cooldown_ms))
        self._model = None
        self._last_detection_ts = 0.0

    def start(self) -> None:
        try:
            from openwakeword.model import Model
        except Exception as error:
            raise RuntimeError("openWakeWord недоступен. Установите: pip install openwakeword") from error

        model_dir = (self.settings.model_dir or "").strip()
        if not model_dir:
            raise RuntimeError("Для openWakeWord нужен путь wake-моделей (wake.model_dir).")

        root = Path(model_dir).expanduser().resolve()
        if not root.exists():
            raise RuntimeError(f"Папка wake-моделей не найдена: {root}")

        model_files: list[str] = []
        for suffix in ("*.onnx", "*.tflite"):
            for path in sorted(root.glob(suffix)):
                if path.is_file():
                    model_files.append(str(path))
        if not model_files:
            raise RuntimeError(f"В папке {root} нет wake-моделей (.onnx/.tflite).")

        self._model = Model(
            wakeword_models=model_files,
            inference_framework="onnx",
        )

    def stop(self) -> None:
        self._model = None

    def poll_event(self, *, pcm_bytes: bytes, transcript: str | None = None) -> WakeDetection | None:
        del transcript
        if self._model is None:
            return None
        if not pcm_bytes:
            return None

        now = time.monotonic()
        since_last_ms = (now - self._last_detection_ts) * 1000.0
        if since_last_ms < self.cooldown_ms:
            return None

        samples = np.frombuffer(pcm_bytes, dtype=np.int16)
        if samples.size == 0:
            return None

        # openWakeWord works better on short windows; split long phrase into chunks.
        chunk_size = max(1600, int(self.sample_rate * 0.2))
        max_score = 0.0
        best_label = ""
        for index in range(0, samples.size, chunk_size):
            chunk = samples[index : index + chunk_size]
            if chunk.size < int(self.sample_rate * 0.1):
                continue
            prediction = self._model.predict(chunk)
            if not isinstance(prediction, dict):
                continue
            for label, score_raw in prediction.items():
                try:
                    score = float(score_raw)
                except (TypeError, ValueError):
                    continue
                if score > max_score:
                    max_score = score
                    best_label = str(label)

        if max_score < self.threshold:
            return None

        self._last_detection_ts = now
        normalized_label = normalize_text(best_label.replace("_", " "))
        return WakeDetection(
            detected=True,
            source="openwakeword",
            confidence=max_score,
            transcript=normalized_label or None,
        )


def create_wake_detector(
    *,
    settings: WakeEngineRuntimeSettings,
    parser: CommandParser,
    sample_rate: int,
) -> WakeDetector:
    engine = (settings.engine or "openwakeword").strip().lower()
    if engine == "openwakeword":
        detector = OpenWakeWordDetector(settings=settings, parser=parser, sample_rate=sample_rate)
        try:
            detector.start()
            return detector
        except Exception:
            detector.stop()
    fallback = SttWakeFallbackDetector(parser=parser)
    fallback.start()
    return fallback
