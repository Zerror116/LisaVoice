from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from typing import Literal, Protocol

import numpy as np
from vosk import KaldiRecognizer, Model, SetLogLevel

from lisa_voice.model_manager import discover_downloaded_model


SetLogLevel(-1)

STTEngine = Literal["vosk", "whisper", "hybrid"]
DEFAULT_WAKE_WORDS = ("энигма", "енигма", "enigma", "лиса", "lisa")
COMMAND_HINT_WORDS = (
    "открой",
    "запусти",
    "включи",
    "найди",
    "поищи",
    "покажи",
    "откройте",
    "открывай",
    "экран",
    "файл",
    "папку",
    "браузер",
)


class SpeechRecognizer(Protocol):
    def transcribe(self, pcm_bytes: bytes) -> str | None: ...


class ModelNotFoundError(FileNotFoundError):
    pass


class WhisperUnavailableError(RuntimeError):
    pass


@dataclass(frozen=True)
class OfflineSpeechRecognizerSettings:
    sample_rate: int = 16_000
    model_path: Path | None = None
    stt_engine: STTEngine = "hybrid"
    whisper_model: str = "small"
    whisper_model_path: Path | None = None
    whisper_device: str = "auto"
    whisper_compute_type: str = "int8"
    whisper_vosk_threshold: float = 0.86
    hybrid_no_wake_margin: float = 0.10
    hybrid_short_phrase_tokens: int = 2
    hybrid_command_bias: bool = True
    whisper_initial_prompt: str = (
        "Голосовой ассистент. Обычная разговорная русская речь и короткие голосовые команды. "
        "Распознавай сказанные слова буквально, не придумывай команды и не подставляй названия сайтов или приложений."
    )


class OfflineSpeechRecognizer:
    """Vosk speech recognizer."""

    def __init__(self, settings: OfflineSpeechRecognizerSettings | None = None) -> None:
        self.settings = settings or OfflineSpeechRecognizerSettings()
        self.model_path = self._resolve_model_path(self.settings.model_path)
        self._model = Model(str(self.model_path))

    def transcribe(self, pcm_bytes: bytes) -> str | None:
        text, _ = self.transcribe_with_confidence(pcm_bytes)
        return text

    def transcribe_with_confidence(self, pcm_bytes: bytes) -> tuple[str | None, float]:
        recognizer = KaldiRecognizer(self._model, self.settings.sample_rate)
        recognizer.SetWords(True)
        recognizer.AcceptWaveform(pcm_bytes)
        result = json.loads(recognizer.FinalResult())
        text = str(result.get("text", "")).strip()

        words = result.get("result", [])
        confidences = [
            float(word.get("conf", 0.0))
            for word in words
            if isinstance(word, dict) and "conf" in word
        ]
        confidence = sum(confidences) / len(confidences) if confidences else 0.0
        return (text or None, confidence)

    @staticmethod
    def _resolve_model_path(explicit_path: Path | None) -> Path:
        if explicit_path is not None:
            path = explicit_path.expanduser().resolve()
            if path.exists():
                return path
            raise ModelNotFoundError(f"Папка модели не найдена: {path}")

        env_path = os.environ.get("LISA_VOSK_MODEL")
        if env_path:
            candidate = Path(env_path).expanduser().resolve()
            if candidate.exists():
                return candidate

        discovered = discover_downloaded_model(preferred_language="ru")
        if discovered is not None:
            return discovered

        raise ModelNotFoundError(
            "Vosk модель не найдена. Скачайте её командой: "
            "python -m lisa_voice --download-model ru-small"
        )


class WhisperSpeechRecognizer:
    """Whisper speech recognizer (faster-whisper)."""

    def __init__(self, settings: OfflineSpeechRecognizerSettings | None = None) -> None:
        self.settings = settings or OfflineSpeechRecognizerSettings()
        try:
            from faster_whisper import WhisperModel
        except Exception as error:
            raise WhisperUnavailableError(
                "Для режима Whisper установите пакет faster-whisper: pip install faster-whisper"
            ) from error

        model_ref = (
            str(self.settings.whisper_model_path.expanduser().resolve())
            if self.settings.whisper_model_path
            else self.settings.whisper_model
        )
        self._model = WhisperModel(
            model_ref,
            device=self.settings.whisper_device,
            compute_type=self.settings.whisper_compute_type,
        )
        self._vad_filter_enabled = True

    def transcribe(self, pcm_bytes: bytes) -> str | None:
        samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        if samples.size == 0:
            return None

        try:
            return self._transcribe_samples(samples, vad_filter=self._vad_filter_enabled)
        except Exception as error:
            if self._vad_filter_enabled and _is_missing_whisper_vad_asset(error):
                self._vad_filter_enabled = False
                return self._transcribe_samples(samples, vad_filter=False)
            raise

    def _transcribe_samples(self, samples: np.ndarray, *, vad_filter: bool) -> str | None:
        segments, _ = self._model.transcribe(
            samples,
            language="ru",
            beam_size=5,
            best_of=5,
            temperature=0.0,
            vad_filter=vad_filter,
            without_timestamps=True,
            condition_on_previous_text=False,
            initial_prompt=self.settings.whisper_initial_prompt,
        )
        text = " ".join(segment.text.strip() for segment in segments if segment.text).strip()
        return text.lower() if text else None


class HybridSpeechRecognizer:
    """Fast Vosk-first mode with Whisper fallback for harder phrases."""

    def __init__(
        self,
        vosk_recognizer: OfflineSpeechRecognizer,
        whisper_recognizer: WhisperSpeechRecognizer,
        settings: OfflineSpeechRecognizerSettings,
    ) -> None:
        self.vosk_recognizer = vosk_recognizer
        self.whisper_recognizer = whisper_recognizer
        self.threshold = settings.whisper_vosk_threshold
        self.no_wake_margin = max(0.0, float(settings.hybrid_no_wake_margin))
        self.short_phrase_tokens = max(1, int(settings.hybrid_short_phrase_tokens))
        self.command_bias = bool(settings.hybrid_command_bias)
        extra_wakes = tuple(
            value.strip().lower()
            for value in os.environ.get("LISA_WAKE_WORDS", "").split(",")
            if value.strip()
        )
        self.wake_words = tuple(dict.fromkeys((*DEFAULT_WAKE_WORDS, *extra_wakes)))

    def transcribe(self, pcm_bytes: bytes) -> str | None:
        vosk_text, confidence = self.vosk_recognizer.transcribe_with_confidence(pcm_bytes)
        if not vosk_text:
            try:
                return self.whisper_recognizer.transcribe(pcm_bytes)
            except Exception:
                return None

        if not self._should_run_whisper(vosk_text, confidence):
            return vosk_text

        try:
            whisper_text = self.whisper_recognizer.transcribe(pcm_bytes)
        except Exception:
            return vosk_text
        if not whisper_text:
            return vosk_text
        return self._select_best(vosk_text, whisper_text, confidence)

    def _should_run_whisper(self, vosk_text: str, confidence: float) -> bool:
        if confidence < self.threshold:
            return True

        token_count = len(_tokenize(vosk_text))
        if token_count <= self.short_phrase_tokens:
            return True

        if not _contains_any_token(vosk_text, self.wake_words) and confidence < (self.threshold + self.no_wake_margin):
            return True
        return False

    def _select_best(self, vosk_text: str, whisper_text: str, confidence: float) -> str:
        vosk_has_wake = _contains_any_token(vosk_text, self.wake_words)
        whisper_has_wake = _contains_any_token(whisper_text, self.wake_words)
        if whisper_has_wake and not vosk_has_wake:
            return whisper_text
        if vosk_has_wake and not whisper_has_wake and confidence >= self.threshold:
            return vosk_text

        if not self.command_bias:
            return whisper_text if confidence < (self.threshold + 0.1) else vosk_text

        vosk_score = _command_likeness_score(vosk_text, wake_words=self.wake_words)
        whisper_score = _command_likeness_score(whisper_text, wake_words=self.wake_words)
        if whisper_score > (vosk_score + 0.4):
            return whisper_text
        if vosk_score > (whisper_score + 0.4) and confidence >= self.threshold:
            return vosk_text

        if confidence >= self.threshold + 0.14 and len(_tokenize(vosk_text)) >= 3:
            return vosk_text
        if len(_tokenize(whisper_text)) >= len(_tokenize(vosk_text)):
            return whisper_text
        return vosk_text


def _tokenize(text: str) -> list[str]:
    return [token for token in re.split(r"\s+", text.strip().lower()) if token]


def _contains_any_token(text: str, options: tuple[str, ...]) -> bool:
    tokens = _tokenize(text)
    compact_tokens = {token.replace(" ", "") for token in tokens}
    for option in options:
        normalized = option.strip().lower()
        if not normalized:
            continue
        if normalized in tokens:
            return True
        if normalized.replace(" ", "") in compact_tokens:
            return True
        if any(
            _first_char_compatible(token, normalized) and _distance_at_most_one(token, normalized)
            for token in tokens
        ):
            return True
    return False


def _first_char_compatible(a: str, b: str) -> bool:
    if not a or not b:
        return False
    first_a = a[0]
    first_b = b[0]
    if first_a == first_b:
        return True
    return (first_a, first_b) in {("э", "е"), ("е", "э")}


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


def _command_likeness_score(text: str, *, wake_words: tuple[str, ...]) -> float:
    normalized = text.strip().lower()
    if not normalized:
        return 0.0

    tokens = _tokenize(normalized)
    score = min(1.0, len(tokens) * 0.12)
    if _contains_any_token(normalized, wake_words):
        score += 1.6
    for hint in COMMAND_HINT_WORDS:
        if hint in normalized:
            score += 0.45
    if "." in normalized or "точка" in normalized:
        score += 0.25
    return score


def _is_missing_whisper_vad_asset(error: Exception) -> bool:
    message = str(error).lower()
    return "silero_vad_v6.onnx" in message or ("no_suchfile" in message and "onnx" in message)


def create_speech_recognizer(settings: OfflineSpeechRecognizerSettings) -> SpeechRecognizer:
    engine = settings.stt_engine.lower()

    if engine == "vosk":
        return OfflineSpeechRecognizer(settings)
    if engine == "whisper":
        return WhisperSpeechRecognizer(settings)
    if engine == "hybrid":
        vosk_recognizer = OfflineSpeechRecognizer(settings)
        try:
            whisper_recognizer = WhisperSpeechRecognizer(settings)
        except WhisperUnavailableError:
            return vosk_recognizer
        return HybridSpeechRecognizer(
            vosk_recognizer=vosk_recognizer,
            whisper_recognizer=whisper_recognizer,
            settings=settings,
        )

    raise ValueError(f"Неизвестный STT-движок: {engine}")
