from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RuntimeProfile:
    name: str
    stt_engine: str
    whisper_model: str
    whisper_device: str
    ai_max_tokens: int


PROFILES: dict[str, RuntimeProfile] = {
    "fast": RuntimeProfile(
        name="fast",
        stt_engine="vosk",
        whisper_model="small",
        whisper_device="cpu",
        ai_max_tokens=160,
    ),
    "balanced": RuntimeProfile(
        name="balanced",
        stt_engine="hybrid",
        whisper_model="small",
        whisper_device="auto",
        ai_max_tokens=280,
    ),
    "quality": RuntimeProfile(
        name="quality",
        stt_engine="whisper",
        whisper_model="medium",
        whisper_device="auto",
        ai_max_tokens=420,
    ),
    "server": RuntimeProfile(
        name="server",
        stt_engine="hybrid",
        whisper_model="small",
        whisper_device="cpu",
        ai_max_tokens=280,
    ),
}


def resolve_profile(name: str | None) -> RuntimeProfile:
    if not name:
        return PROFILES["balanced"]
    return PROFILES.get(name.lower(), PROFILES["balanced"])
