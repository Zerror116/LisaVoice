from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class SpeakerVerifierSettings:
    profile_path: Path = Path.home() / ".lisa_voice" / "speaker_profile.json"
    enabled: bool = False
    threshold: float = 0.82
    auto_enroll: bool = True


class SpeakerVerifier:
    """Lightweight speaker verification by spectral fingerprint similarity."""

    def __init__(self, settings: SpeakerVerifierSettings | None = None) -> None:
        self.settings = settings or SpeakerVerifierSettings()
        self.settings.profile_path.parent.mkdir(parents=True, exist_ok=True)

    def has_profile(self) -> bool:
        return self.settings.profile_path.exists()

    def enroll(self, pcm_bytes: bytes) -> bool:
        embedding = self._embedding_from_pcm(pcm_bytes)
        if embedding is None:
            return False
        self.settings.profile_path.write_text(
            json.dumps({"embedding": embedding.tolist()}, ensure_ascii=False),
            encoding="utf-8",
        )
        return True

    def verify(self, pcm_bytes: bytes) -> bool:
        if not self.settings.enabled:
            return True
        enrolled = self._read_embedding()
        if enrolled is None:
            if self.settings.auto_enroll:
                return self.enroll(pcm_bytes)
            return False
        current = self._embedding_from_pcm(pcm_bytes)
        if current is None:
            return False
        similarity = self._cosine_similarity(enrolled, current)
        return similarity >= self.settings.threshold

    def _read_embedding(self) -> np.ndarray | None:
        path = self.settings.profile_path
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        embedding = payload.get("embedding")
        if not isinstance(embedding, list):
            return None
        try:
            vector = np.array([float(x) for x in embedding], dtype=np.float32)
        except Exception:
            return None
        if vector.size == 0:
            return None
        return vector

    @staticmethod
    def _embedding_from_pcm(pcm_bytes: bytes) -> np.ndarray | None:
        samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
        if samples.size < 1024:
            return None
        samples = samples / 32768.0
        samples = samples - np.mean(samples)
        spectrum = np.abs(np.fft.rfft(samples))
        if spectrum.size < 64:
            return None
        features = spectrum[:128]
        norm = np.linalg.norm(features)
        if norm == 0:
            return None
        return (features / norm).astype(np.float32)

    @staticmethod
    def _cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
        min_len = min(a.size, b.size)
        if min_len == 0:
            return 0.0
        a_cut = a[:min_len]
        b_cut = b[:min_len]
        denom = float(np.linalg.norm(a_cut) * np.linalg.norm(b_cut))
        if denom == 0:
            return 0.0
        return float(np.dot(a_cut, b_cut) / denom)
