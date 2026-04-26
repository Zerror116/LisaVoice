from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import threading
import unicodedata
from typing import Literal


WakeMode = Literal["dual", "enigma_only", "lisa_only"]


def _normalize_name(value: str) -> str:
    text = unicodedata.normalize("NFKD", value).lower().strip()
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(text.split())


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        clean = str(value).strip()
        if not clean:
            continue
        key = _normalize_name(clean)
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(clean)
    return result


def _looks_like_enigma(value: str) -> bool:
    normalized = _normalize_name(value)
    return "энигм" in normalized or "енигм" in normalized or "enigma" in normalized


def _looks_like_lisa(value: str) -> bool:
    normalized = _normalize_name(value)
    return normalized.startswith("лиса") or normalized == "lisa" or " lisa " in f" {normalized} "


@dataclass(frozen=True)
class AssistantIdentitySettings:
    display_name: str = "Энигма"
    wake_names: list[str] | None = None
    aliases: list[str] | None = None
    pronunciation_variants: list[str] | None = None
    active_wake_mode: WakeMode = "dual"

    def __post_init__(self) -> None:
        default_wake = ["Энигма", "Лиса"]
        default_aliases = ["Энигма", "Енигма", "Лиса", "Лиса", "Лисá", "Enigma", "Lisa"]

        wake_names = _dedupe(list(self.wake_names or default_wake))
        aliases = _dedupe(list(self.aliases or default_aliases))
        variants = _dedupe(list(self.pronunciation_variants or default_aliases))
        mode: WakeMode = self.active_wake_mode if self.active_wake_mode in {"dual", "enigma_only", "lisa_only"} else "dual"
        if not wake_names:
            wake_names = default_wake
        if not aliases:
            aliases = wake_names
        if not variants:
            variants = aliases
        display_name = str(self.display_name).strip() or wake_names[0]

        object.__setattr__(self, "display_name", display_name)
        object.__setattr__(self, "wake_names", wake_names)
        object.__setattr__(self, "aliases", aliases)
        object.__setattr__(self, "pronunciation_variants", variants)
        object.__setattr__(self, "active_wake_mode", mode)

    def resolve_active_wake_words(self) -> tuple[str, ...]:
        pool = _dedupe([*(self.wake_names or []), *(self.aliases or []), *(self.pronunciation_variants or [])])

        if self.active_wake_mode == "dual":
            selected = pool
        elif self.active_wake_mode == "enigma_only":
            selected = [item for item in pool if _looks_like_enigma(item)]
            if not selected:
                selected = [item for item in pool if not _looks_like_lisa(item)]
        else:
            selected = [item for item in pool if _looks_like_lisa(item)]
            if not selected:
                selected = [item for item in pool if not _looks_like_enigma(item)]

        if not selected:
            selected = list(self.wake_names or ["Энигма"])

        env_extra = [
            item.strip()
            for item in os.environ.get("LISA_WAKE_WORDS", "").split(",")
            if item.strip()
        ]
        resolved = _dedupe([*selected, *env_extra])
        if self.active_wake_mode == "enigma_only":
            resolved = [item for item in resolved if _looks_like_enigma(item)]
        elif self.active_wake_mode == "lisa_only":
            resolved = [item for item in resolved if _looks_like_lisa(item)]
        if not resolved:
            resolved = selected
        return tuple(resolved)


@dataclass(frozen=True)
class AudioRuntimeSettings:
    input_device_id: int | None = None
    output_device_id: int | None = None
    silence_threshold: float = 0.02
    noise_gate_level: float = 0.007
    normalize_audio: bool = True
    target_rms: float = 0.08
    max_gain: float = 5.0


@dataclass(frozen=True)
class DialogRuntimeSettings:
    followup_timeout: float = 12.0
    listening_cue_enabled: bool = True
    voice_enabled: bool = True
    confirmation_timeout: float = 15.0
    barge_in_enabled: bool = True
    dialog_session_timeout: float = 25.0


@dataclass(frozen=True)
class WakeEngineRuntimeSettings:
    engine: str = "openwakeword"
    model_dir: str | None = None
    threshold: float = 0.5
    cooldown_ms: int = 1300


@dataclass(frozen=True)
class SecurityRuntimeSettings:
    policy_profile: str = "safe"
    confirm_shell_commands: bool = True
    confirm_file_destructive: bool = True
    allow_network_sensitive_actions: bool = False


@dataclass(frozen=True)
class DiagnosticsRuntimeSettings:
    verbose_runtime_events: bool = False


@dataclass(frozen=True)
class DesktopRuntimeSettings:
    autostart_enabled: bool = False
    start_listening_on_launch: bool = True
    show_notifications: bool = True
    hotkey: str = "ctrl+alt+space"
    runtime_profile: str = "balanced"
    status_indicator_enabled: bool = True
    build_on_start: bool = False
    build_to_desktop: bool = False
    open_main_window_on_start: bool = True
    minimize_to_tray_on_close: bool = True
    remember_window_state: bool = True
    last_open_tab: str = "dashboard"
    theme_mode: str = "auto"
    accent_color: str = "cyan"
    animation_level: str = "medium"
    reduce_motion: bool = False
    ui_density: str = "comfortable"
    show_command_palette_hint: bool = True
    contrast_mode: str = "normal"
    startup_view: str = "dashboard"
    show_setup_wizard_on_start: bool = True
    show_live_mic_meter: bool = True
    show_recent_actions: bool = True
    bundle_font_family: str = "system-ui"


@dataclass(frozen=True)
class AppSettings:
    version: int = 3
    assistant_identity: AssistantIdentitySettings = field(default_factory=AssistantIdentitySettings)
    audio: AudioRuntimeSettings = field(default_factory=AudioRuntimeSettings)
    dialog: DialogRuntimeSettings = field(default_factory=DialogRuntimeSettings)
    wake: WakeEngineRuntimeSettings = field(default_factory=WakeEngineRuntimeSettings)
    security: SecurityRuntimeSettings = field(default_factory=SecurityRuntimeSettings)
    diagnostics: DiagnosticsRuntimeSettings = field(default_factory=DiagnosticsRuntimeSettings)
    desktop: DesktopRuntimeSettings = field(default_factory=DesktopRuntimeSettings)

    @staticmethod
    def from_dict(payload: dict[str, object]) -> AppSettings:
        identity_payload = payload.get("assistant_identity")
        audio_payload = payload.get("audio")
        dialog_payload = payload.get("dialog")
        wake_payload = payload.get("wake")
        security_payload = payload.get("security")
        diagnostics_payload = payload.get("diagnostics")
        desktop_payload = payload.get("desktop")

        identity = AssistantIdentitySettings(**identity_payload) if isinstance(identity_payload, dict) else AssistantIdentitySettings()
        audio = AudioRuntimeSettings(**audio_payload) if isinstance(audio_payload, dict) else AudioRuntimeSettings()
        dialog = DialogRuntimeSettings(**dialog_payload) if isinstance(dialog_payload, dict) else DialogRuntimeSettings()
        wake = WakeEngineRuntimeSettings(**wake_payload) if isinstance(wake_payload, dict) else WakeEngineRuntimeSettings()
        security = SecurityRuntimeSettings(**security_payload) if isinstance(security_payload, dict) else SecurityRuntimeSettings()
        diagnostics = (
            DiagnosticsRuntimeSettings(**diagnostics_payload)
            if isinstance(diagnostics_payload, dict)
            else DiagnosticsRuntimeSettings()
        )
        desktop = DesktopRuntimeSettings(**desktop_payload) if isinstance(desktop_payload, dict) else DesktopRuntimeSettings()

        version_raw = payload.get("version", 1)
        try:
            version = int(version_raw)
        except (TypeError, ValueError):
            version = 1

        return AppSettings(
            version=max(3, version),
            assistant_identity=identity,
            audio=audio,
            dialog=dialog,
            wake=wake,
            security=security,
            diagnostics=diagnostics,
            desktop=desktop,
        )

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class SettingsStoreSettings:
    path: Path = Path.home() / ".lisa_voice" / "settings.json"


class SettingsStore:
    def __init__(self, settings: SettingsStoreSettings | None = None) -> None:
        self.settings = settings or SettingsStoreSettings()
        self.settings.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def load(self) -> AppSettings:
        with self._lock:
            raw = self._read_json()
            loaded = AppSettings.from_dict(raw if isinstance(raw, dict) else {})
            if raw != loaded.to_dict():
                self._write_json(loaded.to_dict())
            return loaded

    def save(self, app_settings: AppSettings) -> None:
        with self._lock:
            self._write_json(app_settings.to_dict())

    def update(self, mutator) -> AppSettings:
        with self._lock:
            current = AppSettings.from_dict(self._read_json())
            updated = mutator(current)
            if not isinstance(updated, AppSettings):
                raise TypeError("mutator must return AppSettings")
            self._write_json(updated.to_dict())
            return updated

    def _read_json(self) -> dict[str, object]:
        path = self.settings.path
        if not path.exists():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(payload, dict):
            return {}
        return payload

    def _write_json(self, payload: dict[str, object]) -> None:
        self.settings.path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
