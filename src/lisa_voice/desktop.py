from __future__ import annotations

from dataclasses import dataclass, replace
import json
import os
from queue import Empty, Queue
from pathlib import Path
import platform
import subprocess
import sys
import threading
import time
from typing import Any, Callable

from lisa_voice.assistant import AssistantSettings, LisaVoiceAssistant
from lisa_voice.audio import AudioDeviceManager
from lisa_voice.build_runtime import BuildResult, build_desktop_artifact, copy_artifact_to_desktop, detect_desktop_artifact
from lisa_voice.hotkeys import GlobalHotkeyManager
from lisa_voice.os_adapters import BaseAutostartAdapter, create_autostart_adapter
from lisa_voice.profiles import PROFILES, resolve_profile
from lisa_voice.settings import (
    AppSettings,
    AssistantIdentitySettings,
    AudioRuntimeSettings,
    DiagnosticsRuntimeSettings,
    DesktopRuntimeSettings,
    DialogRuntimeSettings,
    SecurityRuntimeSettings,
    SettingsStore,
    WakeEngineRuntimeSettings,
)
from lisa_voice.stt import ModelNotFoundError
from lisa_voice.tts import TtsSettings, VoiceResponder
from lisa_voice.ui import AudioLevelMonitor, CommandPaletteDialog, SetupWizardDialog
from lisa_voice.ui.dialogs import PaletteCommand
from lisa_voice.ui.theme import (
    ACCENT_PRESETS as _ACCENT_PRESETS,
    animation_duration as _animation_duration,
    apply_app_font,
    build_ui_stylesheet as _build_ui_stylesheet,
    normalize_animation_level as _normalize_animation_level,
    normalize_contrast_mode as _normalize_contrast_mode,
    normalize_density as _normalize_density,
    normalize_startup_view as _normalize_startup_view,
    normalize_theme_mode as _normalize_theme_mode,
    resolve_accent_color as _resolve_accent_color,
)


@dataclass(frozen=True)
class DesktopRuntimeOptions:
    model_path: Any | None = None
    profile_name: str = "balanced"
    stt_engine_override: str | None = None
    whisper_model_override: str | None = None
    whisper_model_path: Any | None = None
    whisper_device_override: str | None = None
    whisper_vosk_threshold: float = 0.86
    speaker_verification: bool = False

    def resolved_profile_name(self) -> str:
        return resolve_profile(self.profile_name).name

    def effective_stt_engine(self) -> str:
        return self.stt_engine_override or resolve_profile(self.profile_name).stt_engine

    def effective_whisper_model(self) -> str:
        return self.whisper_model_override or resolve_profile(self.profile_name).whisper_model

    def effective_whisper_device(self) -> str:
        return self.whisper_device_override or resolve_profile(self.profile_name).whisper_device


class AssistantRuntimeController:
    def __init__(self, settings_store: SettingsStore, options: DesktopRuntimeOptions) -> None:
        self.settings_store = settings_store
        self.options = options
        self._lock = threading.Lock()
        self._assistant: LisaVoiceAssistant | None = None
        self._thread: threading.Thread | None = None
        self._stop_event: threading.Event | None = None
        self.events: Queue[dict[str, Any]] = Queue()
        self._last_health_snapshot_ts = 0.0

    def is_running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def _emit_event(self, event_type: str, *, level: str = "info", message: str = "", **payload: Any) -> None:
        event = {
            "ts": time.time(),
            "type": event_type,
            "level": level,
            "message": message,
            "payload": payload,
        }
        self.events.put(event)

    def start(self, app_settings: AppSettings) -> bool:
        with self._lock:
            if self.is_running():
                return False
            stop_event = threading.Event()
            assistant = LisaVoiceAssistant(
                settings_store=self.settings_store,
                app_settings=app_settings,
                assistant_settings=AssistantSettings(
                    followup_timeout=app_settings.dialog.followup_timeout,
                    confirmation_timeout=app_settings.dialog.confirmation_timeout,
                    dialog_session_timeout=app_settings.dialog.dialog_session_timeout,
                ),
                model_path=self.options.model_path,
                stt_engine=self.options.effective_stt_engine(),
                whisper_model=self.options.effective_whisper_model(),
                whisper_model_path=self.options.whisper_model_path,
                whisper_device=self.options.effective_whisper_device(),
                whisper_vosk_threshold=self.options.whisper_vosk_threshold,
                listening_cue_enabled=app_settings.dialog.listening_cue_enabled,
                voice_enabled=app_settings.dialog.voice_enabled,
                speaker_verification=self.options.speaker_verification,
                state_callback=lambda state: self._emit_event(
                    "runtime_state_changed",
                    level="state",
                    message=state.value,
                    state=state.value,
                ),
                event_callback=self._on_assistant_event,
            )
            self._assistant = assistant
            self._stop_event = stop_event
            self._thread = threading.Thread(
                target=self._run_assistant,
                args=(assistant, stop_event),
                name="lisa-voice-runtime",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self) -> bool:
        with self._lock:
            if not self.is_running():
                return False
            stop_event = self._stop_event
            thread = self._thread
            if stop_event is not None:
                stop_event.set()
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)
        return True

    def arm_for_followup(self) -> bool:
        with self._lock:
            assistant = self._assistant
        if assistant is None:
            return False
        assistant.arm_for_followup(spoken_prompt="Жду команду.")
        return True

    def get_health(self) -> dict[str, object]:
        with self._lock:
            assistant = self._assistant
        if assistant is None:
            return {"state": "stopped"}
        return assistant.get_health()

    def emit_health_snapshot(self, *, min_interval_sec: float = 1.5) -> None:
        now = time.monotonic()
        if (now - self._last_health_snapshot_ts) < max(0.2, min_interval_sec):
            return
        self._last_health_snapshot_ts = now
        health = self.get_health()
        self._emit_event("health_snapshot", level="metrics", message="health_snapshot", **health)

    def _on_assistant_event(self, event_type: str, payload: dict[str, Any]) -> None:
        level = "info"
        if event_type in {"runtime_recovered", "action_failed"}:
            level = "warning"
        self._emit_event(
            event_type,
            level=level,
            message=event_type,
            **payload,
        )

    def _run_assistant(self, assistant: LisaVoiceAssistant, stop_event: threading.Event) -> None:
        self._emit_event("assistant_started", level="info", message="assistant_started")
        try:
            assistant.run(stop_event=stop_event)
        except ModelNotFoundError as error:
            self._emit_event("assistant_error", level="error", message=str(error), error=str(error))
        except Exception as error:
            payload = f"{type(error).__name__}: {error}"
            self._emit_event("assistant_error", level="error", message=payload, error=payload)
        finally:
            with self._lock:
                self._thread = None
                self._stop_event = None
                self._assistant = None
            self._emit_event("assistant_stopped", level="info", message="assistant_stopped")


def _parse_csv(raw: str) -> list[str] | None:
    values = [item.strip() for item in raw.split(",")]
    cleaned = [item for item in values if item]
    return cleaned or None


def _profile_label(value: str) -> str:
    mapping = {
        "fast": "Быстро",
        "balanced": "Стандартно",
        "quality": "Максимум качества",
        "server": "Для сервера",
    }
    return mapping.get(value, value)


def _wake_engine_label(value: str) -> str:
    mapping = {
        "openwakeword": "Точный режим",
        "stt": "По распознаванию речи",
    }
    return mapping.get(value, value)


def _runtime_icon_path() -> Path | None:
    candidates: list[Path] = []
    executable = Path(sys.executable).resolve()
    if executable.parent.name == "MacOS":
        candidates.append(executable.parents[1] / "Resources" / "icon-windowed.icns")
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "LisaVoice.icon.png")
    here = Path(__file__).resolve().parent
    candidates.append(here / "assets" / "LisaVoice.icon.png")
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


class SettingsDialog:
    def __init__(
        self,
        *,
        store: SettingsStore,
        settings: AppSettings,
        autostart_adapter: BaseAutostartAdapter,
    ) -> None:
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtWidgets import (
                QCheckBox,
                QComboBox,
                QDialog,
                QDoubleSpinBox,
                QFormLayout,
                QHBoxLayout,
                QLabel,
                QLineEdit,
                QMessageBox,
                QPushButton,
                QVBoxLayout,
            )
        except Exception as error:
            raise RuntimeError("Для desktop-режима установите PySide6: pip install PySide6") from error

        self._QDialog = QDialog
        self._QMessageBox = QMessageBox
        self._Qt = Qt
        self.accepted_code = QDialog.DialogCode.Accepted
        self.store = store
        self.settings = settings
        self.autostart_adapter = autostart_adapter
        self.saved_settings: AppSettings | None = None

        dialog = QDialog()
        dialog.setWindowTitle("Настройки LisaVoice")
        dialog.setMinimumWidth(620)
        self.dialog = dialog

        main_layout = QVBoxLayout(dialog)
        info = QLabel("Простые настройки ассистента. Если не уверены, оставьте значения по умолчанию.")
        info.setWordWrap(True)
        main_layout.addWidget(info)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        identity = settings.assistant_identity
        dialog_settings = settings.dialog
        audio_settings = settings.audio
        wake_settings = settings.wake
        security_settings = settings.security
        diagnostics_settings = settings.diagnostics
        desktop_settings = settings.desktop

        self.display_name = QLineEdit(identity.display_name)
        self.wake_names = QLineEdit(", ".join(identity.wake_names or []))
        self.aliases = QLineEdit(", ".join(identity.aliases or []))
        self.variants = QLineEdit(", ".join(identity.pronunciation_variants or []))
        self.hotkey = QLineEdit(desktop_settings.hotkey)
        self.runtime_profile = QComboBox()
        for key in PROFILES:
            self.runtime_profile.addItem(_profile_label(key), key)
        runtime_profile_index = self.runtime_profile.findData(desktop_settings.runtime_profile)
        if runtime_profile_index >= 0:
            self.runtime_profile.setCurrentIndex(runtime_profile_index)
        self.status_indicator_enabled = QCheckBox("Показывать индикатор состояния")
        self.status_indicator_enabled.setChecked(desktop_settings.status_indicator_enabled)

        self.wake_mode = QComboBox()
        self.wake_mode.addItem("Оба имени (dual)", "dual")
        self.wake_mode.addItem("Только Энигма", "enigma_only")
        self.wake_mode.addItem("Только Лиса", "lisa_only")
        mode_index = self.wake_mode.findData(identity.active_wake_mode)
        if mode_index >= 0:
            self.wake_mode.setCurrentIndex(mode_index)

        self.wake_engine = QComboBox()
        self.wake_engine.addItem("Точный режим", "openwakeword")
        self.wake_engine.addItem("По распознаванию речи", "stt")
        wake_engine_index = self.wake_engine.findData(wake_settings.engine)
        if wake_engine_index >= 0:
            self.wake_engine.setCurrentIndex(wake_engine_index)
        self.wake_model_dir = QLineEdit(wake_settings.model_dir or "")
        self.wake_threshold = QDoubleSpinBox()
        self.wake_threshold.setRange(0.05, 0.99)
        self.wake_threshold.setDecimals(2)
        self.wake_threshold.setSingleStep(0.01)
        self.wake_threshold.setValue(float(wake_settings.threshold))

        self.followup_timeout = QDoubleSpinBox()
        self.followup_timeout.setRange(3.0, 45.0)
        self.followup_timeout.setDecimals(1)
        self.followup_timeout.setSingleStep(0.5)
        self.followup_timeout.setValue(float(dialog_settings.followup_timeout))
        self.dialog_session_timeout = QDoubleSpinBox()
        self.dialog_session_timeout.setRange(5.0, 90.0)
        self.dialog_session_timeout.setDecimals(1)
        self.dialog_session_timeout.setSingleStep(0.5)
        self.dialog_session_timeout.setValue(float(dialog_settings.dialog_session_timeout))
        self.confirmation_timeout = QDoubleSpinBox()
        self.confirmation_timeout.setRange(3.0, 60.0)
        self.confirmation_timeout.setDecimals(1)
        self.confirmation_timeout.setSingleStep(0.5)
        self.confirmation_timeout.setValue(float(dialog_settings.confirmation_timeout))

        self.voice_enabled = QCheckBox("Озвучивать ответы")
        self.voice_enabled.setChecked(dialog_settings.voice_enabled)
        self.listening_cue_enabled = QCheckBox("Подавать сигнал готовности")
        self.listening_cue_enabled.setChecked(dialog_settings.listening_cue_enabled)
        self.barge_in_enabled = QCheckBox("Разрешить прерывать ответ голосом")
        self.barge_in_enabled.setChecked(dialog_settings.barge_in_enabled)

        self.start_on_launch = QCheckBox("Включать ассистента при запуске окна")
        self.start_on_launch.setChecked(desktop_settings.start_listening_on_launch)
        self.show_notifications = QCheckBox("Показывать уведомления")
        self.show_notifications.setChecked(desktop_settings.show_notifications)
        self.build_on_start = QCheckBox("Собирать приложение при каждом запуске")
        self.build_on_start.setChecked(desktop_settings.build_on_start)
        self.build_to_desktop = QCheckBox("После сборки копировать приложение на рабочий стол")
        self.build_to_desktop.setChecked(desktop_settings.build_to_desktop)
        self.open_main_window_on_start = QCheckBox("Показывать главное окно при старте")
        self.open_main_window_on_start.setChecked(desktop_settings.open_main_window_on_start)
        self.minimize_to_tray_on_close = QCheckBox("Сворачивать в трей вместо закрытия")
        self.minimize_to_tray_on_close.setChecked(desktop_settings.minimize_to_tray_on_close)
        self.remember_window_state = QCheckBox("Запоминать положение и размер окна")
        self.remember_window_state.setChecked(desktop_settings.remember_window_state)
        self.theme_mode = QComboBox()
        self.theme_mode.addItem("Как в системе", "auto")
        self.theme_mode.addItem("Светлая", "light")
        self.theme_mode.addItem("Тёмная", "dark")
        theme_index = self.theme_mode.findData(_normalize_theme_mode(desktop_settings.theme_mode))
        if theme_index >= 0:
            self.theme_mode.setCurrentIndex(theme_index)
        self.accent_color = QComboBox()
        for name, hex_value in _ACCENT_PRESETS.items():
            self.accent_color.addItem(f"{name} ({hex_value})", name)
        accent_value = (desktop_settings.accent_color or "").strip().lower()
        if accent_value in _ACCENT_PRESETS:
            accent_index = self.accent_color.findData(accent_value)
        else:
            accent_index = self.accent_color.findData("cyan")
        if accent_index >= 0:
            self.accent_color.setCurrentIndex(accent_index)
        self.animation_level = QComboBox()
        self.animation_level.addItem("Без анимации", "off")
        self.animation_level.addItem("Немного", "low")
        self.animation_level.addItem("Средне", "medium")
        self.animation_level.addItem("Плавно", "high")
        animation_index = self.animation_level.findData(_normalize_animation_level(desktop_settings.animation_level))
        if animation_index >= 0:
            self.animation_level.setCurrentIndex(animation_index)
        self.ui_density = QComboBox()
        self.ui_density.addItem("Комфортно", "comfortable")
        self.ui_density.addItem("Компактно", "compact")
        density_index = self.ui_density.findData(_normalize_density(desktop_settings.ui_density))
        if density_index >= 0:
            self.ui_density.setCurrentIndex(density_index)
        self.contrast_mode = QComboBox()
        self.contrast_mode.addItem("Обычный", "normal")
        self.contrast_mode.addItem("Повышенный", "high")
        contrast_index = self.contrast_mode.findData(_normalize_contrast_mode(desktop_settings.contrast_mode))
        if contrast_index >= 0:
            self.contrast_mode.setCurrentIndex(contrast_index)
        self.startup_view = QComboBox()
        self.startup_view.addItem("Главная", "dashboard")
        self.startup_view.addItem("Голос", "voice")
        self.startup_view.addItem("Журнал", "logs")
        startup_index = self.startup_view.findData(_normalize_startup_view(desktop_settings.startup_view))
        if startup_index >= 0:
            self.startup_view.setCurrentIndex(startup_index)
        self.bundle_font_family = QLineEdit(desktop_settings.bundle_font_family)
        self.reduce_motion = QCheckBox("Уменьшить анимацию")
        self.reduce_motion.setChecked(desktop_settings.reduce_motion)
        self.show_command_palette_hint = QCheckBox("Показывать подсказку быстрого поиска (Ctrl/Cmd+K)")
        self.show_command_palette_hint.setChecked(desktop_settings.show_command_palette_hint)
        self.show_setup_wizard = QCheckBox("Показать мастер настройки при следующем запуске")
        self.show_setup_wizard.setChecked(desktop_settings.show_setup_wizard_on_start)
        self.show_live_mic_meter = QCheckBox("Показывать индикатор микрофона")
        self.show_live_mic_meter.setChecked(desktop_settings.show_live_mic_meter)
        self.show_recent_actions = QCheckBox("Показывать недавние действия в быстром поиске")
        self.show_recent_actions.setChecked(desktop_settings.show_recent_actions)

        self.policy_profile = QComboBox()
        self.policy_profile.addItem("Обычный режим", "safe")
        self.policy_profile.addItem("Полный доступ", "full_access")
        profile_index = self.policy_profile.findData(security_settings.policy_profile)
        if profile_index >= 0:
            self.policy_profile.setCurrentIndex(profile_index)
        self.confirm_shell_commands = QCheckBox("Спрашивать подтверждение для команд терминала")
        self.confirm_shell_commands.setChecked(security_settings.confirm_shell_commands)
        self.confirm_file_destructive = QCheckBox("Спрашивать подтверждение для удаления и перезаписи файлов")
        self.confirm_file_destructive.setChecked(security_settings.confirm_file_destructive)
        self.allow_network_sensitive = QCheckBox("Разрешать чувствительные сетевые действия")
        self.allow_network_sensitive.setChecked(security_settings.allow_network_sensitive_actions)
        self.verbose_runtime_events = QCheckBox("Показывать подробные события")
        self.verbose_runtime_events.setChecked(diagnostics_settings.verbose_runtime_events)

        self.input_devices = QComboBox()
        self.output_devices = QComboBox()
        self._populate_device_combo(self.input_devices, is_input=True, selected_id=audio_settings.input_device_id)
        self._populate_device_combo(self.output_devices, is_input=False, selected_id=audio_settings.output_device_id)

        autostart_state = autostart_adapter.status()
        self.autostart_enabled = QCheckBox("Запускать вместе с системой")
        self.autostart_enabled.setEnabled(autostart_state.supported)
        self.autostart_enabled.setChecked(autostart_state.enabled or desktop_settings.autostart_enabled)
        if not autostart_state.supported:
            self.autostart_enabled.setToolTip("Для этой ОС автозапуск не реализован.")

        form.addRow("Имя ассистента:", self.display_name)
        form.addRow("Имена для отклика:", self.wake_names)
        form.addRow("Дополнительные имена:", self.aliases)
        form.addRow("Варианты произношения:", self.variants)
        form.addRow("Какое имя использовать:", self.wake_mode)
        form.addRow("Способ отклика:", self.wake_engine)
        form.addRow("Папка wake-модели:", self.wake_model_dir)
        form.addRow("Чувствительность отклика:", self.wake_threshold)
        form.addRow("Сколько ждать команду после имени:", self.followup_timeout)
        form.addRow("Сколько держать диалог активным:", self.dialog_session_timeout)
        form.addRow("Сколько ждать подтверждение:", self.confirmation_timeout)
        form.addRow("Микрофон:", self.input_devices)
        form.addRow("Динамики:", self.output_devices)
        form.addRow("Горячая клавиша:", self.hotkey)
        form.addRow("Режим работы:", self.runtime_profile)
        form.addRow("Режим безопасности:", self.policy_profile)
        form.addRow("", self.voice_enabled)
        form.addRow("", self.listening_cue_enabled)
        form.addRow("", self.barge_in_enabled)
        form.addRow("", self.confirm_shell_commands)
        form.addRow("", self.confirm_file_destructive)
        form.addRow("", self.allow_network_sensitive)
        form.addRow("", self.status_indicator_enabled)
        form.addRow("", self.verbose_runtime_events)
        form.addRow("", self.autostart_enabled)
        form.addRow("", self.start_on_launch)
        form.addRow("", self.show_notifications)
        form.addRow("", self.build_on_start)
        form.addRow("", self.build_to_desktop)
        form.addRow("", self.open_main_window_on_start)
        form.addRow("", self.minimize_to_tray_on_close)
        form.addRow("", self.remember_window_state)
        form.addRow("Тема:", self.theme_mode)
        form.addRow("Акцентный цвет:", self.accent_color)
        form.addRow("Анимация:", self.animation_level)
        form.addRow("Размер элементов:", self.ui_density)
        form.addRow("Контраст:", self.contrast_mode)
        form.addRow("Стартовая вкладка:", self.startup_view)
        form.addRow("Шрифт интерфейса:", self.bundle_font_family)
        form.addRow("", self.reduce_motion)
        form.addRow("", self.show_command_palette_hint)
        form.addRow("", self.show_setup_wizard)
        form.addRow("", self.show_live_mic_meter)
        form.addRow("", self.show_recent_actions)
        main_layout.addLayout(form)

        buttons_row = QHBoxLayout()
        self.test_cue_button = QPushButton("Тест сигнала")
        self.test_voice_button = QPushButton("Тест голоса")
        self.diagnostics_button = QPushButton("Диагностика")
        self.save_button = QPushButton("Сохранить")
        self.cancel_button = QPushButton("Отмена")
        buttons_row.addWidget(self.test_cue_button)
        buttons_row.addWidget(self.test_voice_button)
        buttons_row.addWidget(self.diagnostics_button)
        buttons_row.addStretch(1)
        buttons_row.addWidget(self.save_button)
        buttons_row.addWidget(self.cancel_button)
        main_layout.addLayout(buttons_row)

        self.test_cue_button.clicked.connect(self._test_cue)
        self.test_voice_button.clicked.connect(self._test_voice)
        self.diagnostics_button.clicked.connect(self._show_diagnostics)
        self.save_button.clicked.connect(self._on_save)
        self.cancel_button.clicked.connect(dialog.reject)

    def exec(self) -> int:
        return self.dialog.exec()

    def _populate_device_combo(self, combo, *, is_input: bool, selected_id: int | None) -> None:
        combo.clear()
        combo.addItem("Системное устройство по умолчанию", None)
        try:
            devices = AudioDeviceManager.list_input_devices() if is_input else AudioDeviceManager.list_output_devices()
        except Exception:
            devices = []

        for item in devices:
            raw_id = item.get("id")
            if not isinstance(raw_id, int):
                continue
            name = str(item.get("name", f"Device {raw_id}"))
            channels_key = "max_input_channels" if is_input else "max_output_channels"
            channels = int(item.get(channels_key, 0))
            combo.addItem(f"[{raw_id}] {name} ({channels} ch)", raw_id)

        if selected_id is None:
            combo.setCurrentIndex(0)
            return
        index = combo.findData(selected_id)
        combo.setCurrentIndex(index if index >= 0 else 0)

    def _test_cue(self) -> None:
        output_device_id = self.output_devices.currentData()
        responder = VoiceResponder(
            TtsSettings(
                output_device_id=output_device_id if isinstance(output_device_id, int) else None,
            )
        )
        responder.listening_cue()

    def _test_voice(self) -> None:
        output_device_id = self.output_devices.currentData()
        responder = VoiceResponder(
            TtsSettings(
                output_device_id=output_device_id if isinstance(output_device_id, int) else None,
            )
        )
        display_name = self.display_name.text().strip() or "Ассистент"
        responder.speak(f"{display_name} на связи. Это тест синтеза речи.")

    def _on_save(self) -> None:
        display_name = self.display_name.text().strip()
        wake_names = _parse_csv(self.wake_names.text())
        aliases = _parse_csv(self.aliases.text())
        variants = _parse_csv(self.variants.text())

        mode = str(self.wake_mode.currentData() or "dual")
        input_device_id = self.input_devices.currentData()
        output_device_id = self.output_devices.currentData()

        identity = AssistantIdentitySettings(
            display_name=display_name or self.settings.assistant_identity.display_name,
            wake_names=wake_names or self.settings.assistant_identity.wake_names,
            aliases=aliases or self.settings.assistant_identity.aliases,
            pronunciation_variants=variants or self.settings.assistant_identity.pronunciation_variants,
            active_wake_mode=mode,  # type: ignore[arg-type]
        )

        audio = AudioRuntimeSettings(
            input_device_id=input_device_id if isinstance(input_device_id, int) else None,
            output_device_id=output_device_id if isinstance(output_device_id, int) else None,
            silence_threshold=self.settings.audio.silence_threshold,
            noise_gate_level=self.settings.audio.noise_gate_level,
            normalize_audio=self.settings.audio.normalize_audio,
            target_rms=self.settings.audio.target_rms,
            max_gain=self.settings.audio.max_gain,
        )
        dialog_settings = DialogRuntimeSettings(
            followup_timeout=float(self.followup_timeout.value()),
            listening_cue_enabled=bool(self.listening_cue_enabled.isChecked()),
            voice_enabled=bool(self.voice_enabled.isChecked()),
            confirmation_timeout=float(self.confirmation_timeout.value()),
            barge_in_enabled=bool(self.barge_in_enabled.isChecked()),
            dialog_session_timeout=float(self.dialog_session_timeout.value()),
        )
        wake_settings = WakeEngineRuntimeSettings(
            engine=str(self.wake_engine.currentData() or "openwakeword"),
            model_dir=self.wake_model_dir.text().strip() or None,
            threshold=float(self.wake_threshold.value()),
            cooldown_ms=self.settings.wake.cooldown_ms,
        )
        security_settings = SecurityRuntimeSettings(
            policy_profile=str(self.policy_profile.currentData() or "safe"),
            confirm_shell_commands=bool(self.confirm_shell_commands.isChecked()),
            confirm_file_destructive=bool(self.confirm_file_destructive.isChecked()),
            allow_network_sensitive_actions=bool(self.allow_network_sensitive.isChecked()),
        )
        diagnostics_settings = DiagnosticsRuntimeSettings(
            verbose_runtime_events=bool(self.verbose_runtime_events.isChecked()),
        )
        desktop_settings = DesktopRuntimeSettings(
            autostart_enabled=bool(self.autostart_enabled.isChecked()),
            start_listening_on_launch=bool(self.start_on_launch.isChecked()),
            show_notifications=bool(self.show_notifications.isChecked()),
            hotkey=self.hotkey.text().strip() or self.settings.desktop.hotkey,
            runtime_profile=str(self.runtime_profile.currentData() or self.settings.desktop.runtime_profile),
            status_indicator_enabled=bool(self.status_indicator_enabled.isChecked()),
            build_on_start=bool(self.build_on_start.isChecked()),
            build_to_desktop=bool(self.build_to_desktop.isChecked()),
            open_main_window_on_start=bool(self.open_main_window_on_start.isChecked()),
            minimize_to_tray_on_close=bool(self.minimize_to_tray_on_close.isChecked()),
            remember_window_state=bool(self.remember_window_state.isChecked()),
            last_open_tab=self.settings.desktop.last_open_tab,
            theme_mode=str(self.theme_mode.currentData() or "auto"),
            accent_color=str(self.accent_color.currentData() or "cyan"),
            animation_level=str(self.animation_level.currentData() or "medium"),
            reduce_motion=bool(self.reduce_motion.isChecked()),
            ui_density=str(self.ui_density.currentData() or "comfortable"),
            show_command_palette_hint=bool(self.show_command_palette_hint.isChecked()),
            contrast_mode=str(self.contrast_mode.currentData() or "normal"),
            startup_view=str(self.startup_view.currentData() or "dashboard"),
            show_setup_wizard_on_start=bool(self.show_setup_wizard.isChecked()),
            show_live_mic_meter=bool(self.show_live_mic_meter.isChecked()),
            show_recent_actions=bool(self.show_recent_actions.isChecked()),
            bundle_font_family=self.bundle_font_family.text().strip() or "system-ui",
        )

        updated = AppSettings(
            version=self.settings.version,
            assistant_identity=identity,
            audio=audio,
            dialog=dialog_settings,
            wake=wake_settings,
            security=security_settings,
            diagnostics=diagnostics_settings,
            desktop=desktop_settings,
        )
        self.store.save(updated)

        if self.autostart_enabled.isEnabled():
            if desktop_settings.autostart_enabled:
                self.autostart_adapter.enable()
            else:
                self.autostart_adapter.disable()

        self.saved_settings = updated
        self.dialog.accept()

    def _show_diagnostics(self) -> None:
        permissions = self._collect_permissions_status()
        autostart = self.autostart_adapter.status()
        diagnostics = [
            "Диагностика:",
            f"- Микрофон: {permissions['microphone']}",
            f"- Доступ к управлению: {permissions['accessibility']}",
            f"- Автоматизация: {permissions['automation']}",
            f"- Автозапуск поддерживается: {autostart.supported}",
            f"- Автозапуск включён: {autostart.enabled}",
            f"- Горячая клавиша: {self.hotkey.text().strip() or 'не задана'}",
        ]
        self._QMessageBox.information(
            self.dialog,
            "Диагностика",
            "\n".join(diagnostics),
        )

    @staticmethod
    def _collect_permissions_status() -> dict[str, str]:
        status = {
            "microphone": "unknown",
            "accessibility": "unknown",
            "automation": "unknown",
        }
        try:
            devices = AudioDeviceManager.list_input_devices()
            status["microphone"] = "устройство найдено" if devices else "устройств нет"
        except Exception:
            status["microphone"] = "ошибка"

        try:
            import platform
            import subprocess

            if platform.system() == "Darwin":
                probe = subprocess.run(
                    ["osascript", "-e", 'tell application "System Events" to return "ok"'],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                state = "ok" if probe.returncode == 0 else "not granted"
                status["accessibility"] = state
                status["automation"] = state
            elif platform.system() == "Windows":
                status["accessibility"] = "n/a"
                status["automation"] = "n/a"
        except Exception:
            status["accessibility"] = "ошибка"
            status["automation"] = "ошибка"
        return status


class DesktopMainWindow:
    TAB_IDS = (
        "dashboard",
        "voice",
        "files",
        "memory",
        "security",
        "logs",
    )
    TAB_ICONS = {
        "dashboard": "◉",
        "voice": "🎙",
        "files": "📁",
        "memory": "🧠",
        "security": "🛡",
        "logs": "📜",
    }

    def __init__(self, shell: "DesktopShell") -> None:
        from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSequentialAnimationGroup, QSettings, QTimer, Qt
        from PySide6.QtGui import QKeySequence, QShortcut
        from PySide6.QtWidgets import (
            QCheckBox,
            QComboBox,
            QDoubleSpinBox,
            QFormLayout,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QListWidget,
            QListWidgetItem,
            QMainWindow,
            QMessageBox,
            QPlainTextEdit,
            QProgressBar,
            QPushButton,
            QGraphicsOpacityEffect,
            QSplitter,
            QStackedWidget,
            QVBoxLayout,
            QWidget,
        )

        self._Qt = Qt
        self._QMessageBox = QMessageBox
        self._QSettings = QSettings
        self._QTimer = QTimer
        self._QListWidgetItem = QListWidgetItem
        self._QKeySequence = QKeySequence
        self._QShortcut = QShortcut
        self._QProgressBar = QProgressBar
        self._QGraphicsOpacityEffect = QGraphicsOpacityEffect
        self._QPropertyAnimation = QPropertyAnimation
        self._QSequentialAnimationGroup = QSequentialAnimationGroup
        self._QEasingCurve = QEasingCurve
        self._active_animations: list[Any] = []
        self._toast_animation: Any | None = None
        self._selected_font_family = "Sans Serif"
        self._recent_palette_actions: list[str] = []
        self._last_health_snapshot: dict[str, Any] = {}
        self._last_build_message = "Сборка ещё не запускалась."
        self._last_build_artifact: Path | None = None
        self._last_desktop_copy: Path | None = None

        self.shell = shell
        self.audio_level_monitor = AudioLevelMonitor()
        self.window = QMainWindow()
        self.window.setWindowTitle("LisaVoice")
        self.window.resize(1180, 760)
        self.window.setMinimumSize(980, 640)
        self.window.closeEvent = self._on_close_event  # type: ignore[assignment]

        central = QWidget()
        central.setObjectName("ControlRoot")
        self.window.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(10, 10, 10, 10)
        root_layout.setSpacing(10)

        self.command_bar = QWidget()
        self.command_bar.setProperty("class", "commandBar")
        top_bar = QHBoxLayout(self.command_bar)
        top_bar.setContentsMargins(8, 8, 8, 8)
        top_bar.setSpacing(8)
        self.status_label = QLabel("Ассистент выключен")
        self.status_label.setMinimumWidth(300)
        self.status_label.setProperty("class", "muted")
        self.command_input = QLineEdit()
        self.command_input.setPlaceholderText("Быстрый поиск по действиям…  Ctrl/Cmd+K")
        self.command_input.returnPressed.connect(self._open_command_palette_from_bar)
        self.assistant_toggle_button = QPushButton("Включить ассистента")
        self.assistant_toggle_button.setProperty("class", "powerToggle")
        self.assistant_toggle_button.setProperty("active", "false")
        self.settings_button = QPushButton("Настройки")
        self.settings_button.setProperty("class", "ghost")
        self.diagnostics_button = QPushButton("Диагностика")
        self.diagnostics_button.setProperty("class", "ghost")
        self.command_palette_button = QPushButton("Быстрый поиск")
        self.command_palette_button.setProperty("class", "secondary")
        self.command_palette_button.clicked.connect(self.open_command_palette)
        top_bar.addWidget(self.status_label)
        top_bar.addWidget(self.command_input, 1)
        top_bar.addWidget(self.command_palette_button)
        top_bar.addStretch(1)
        top_bar.addWidget(self.assistant_toggle_button)
        top_bar.addWidget(self.settings_button)
        top_bar.addWidget(self.diagnostics_button)
        root_layout.addWidget(self.command_bar)

        self.status_strip = QWidget()
        self.status_strip.setProperty("class", "statusStrip")
        status_layout = QHBoxLayout(self.status_strip)
        status_layout.setContentsMargins(8, 8, 8, 8)
        status_layout.setSpacing(8)
        self.state_badge = QLabel("СОСТОЯНИЕ: выключен")
        self.state_badge.setProperty("class", "statusBadge")
        self.session_badge = QLabel("ДИАЛОГ: ожидание")
        self.session_badge.setProperty("class", "statusBadge")
        self.permissions_badge = QLabel("ДОСТУПЫ: проверить")
        self.permissions_badge.setProperty("class", "statusBadge")
        self.hotkey_badge = QLabel("ГОРЯЧАЯ КЛАВИША: готово")
        self.hotkey_badge.setProperty("class", "statusBadge")
        self.autostart_badge = QLabel("АВТОЗАПУСК: выкл")
        self.autostart_badge.setProperty("class", "statusBadge")
        self.profile_badge = QLabel("РЕЖИМ: стандартный")
        self.profile_badge.setProperty("class", "statusBadge")
        self.build_badge = QLabel("СБОРКА: ожидание")
        self.build_badge.setProperty("class", "statusBadge")
        for badge in (
            self.state_badge,
            self.session_badge,
            self.permissions_badge,
            self.hotkey_badge,
            self.autostart_badge,
            self.profile_badge,
            self.build_badge,
        ):
            status_layout.addWidget(badge)
        status_layout.addStretch(1)
        root_layout.addWidget(self.status_strip)

        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        root_layout.addWidget(splitter, 1)

        self.nav = QListWidget()
        self.nav.setMaximumWidth(260)
        self.nav.setMinimumWidth(200)
        splitter.addWidget(self.nav)

        self.stack = QStackedWidget()
        splitter.addWidget(self.stack)
        splitter.setStretchFactor(1, 1)

        self._page_indexes: dict[str, int] = {}
        self._setup_pages()
        self._build_menu_bar()
        self._bind_actions()
        self._bind_shortcuts()
        self._load_settings_into_controls()
        self._restore_window_state_if_needed()
        self._select_last_tab()
        self._apply_ui_style()
        self._create_toast_widget()
        self._ui_timer = QTimer(self.window)
        self._ui_timer.setInterval(160)
        self._ui_timer.timeout.connect(self._refresh_live_widgets)
        self._ui_timer.start()

    def show(self) -> None:
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def hide(self) -> None:
        self.window.hide()

    def is_visible(self) -> bool:
        return self.window.isVisible()

    def refresh_all(self) -> None:
        self._apply_ui_style()
        self.refresh_dashboard()
        self.refresh_files()
        self.refresh_memory()
        self.refresh_diagnostics()
        self._load_settings_into_controls()

    def handle_runtime_event(self, event: dict[str, Any]) -> None:
        level = str(event.get("level", "info"))
        event_type = str(event.get("type", ""))
        message = str(event.get("message", "")).strip()
        payload = event.get("payload", {})
        if not isinstance(payload, dict):
            payload = {}

        if event_type == "runtime_state_changed":
            state = str(payload.get("state", message or "stopped")).strip()
            self.status_label.setText(self._human_runtime_state(state))
            self.metric_state_value.setText(self._human_runtime_state_short(state))
            self._set_badge_state(
                self.state_badge,
                f"СОСТОЯНИЕ: {self._human_runtime_state_short(state)}",
                severity="good" if state in {"sleep", "listening"} else "warn",
            )
            self._set_badge_state(
                self.session_badge,
                f"ДИАЛОГ: {self._human_session_state(state)}",
                severity="good" if state == "listening" else "warn",
            )
        elif event_type == "wake_detected":
            transcript = str(payload.get("transcript", "")).strip()
            if transcript:
                self.last_transcript_value.setText(transcript)
            self._set_badge_state(self.session_badge, "ДИАЛОГ: услышала имя", severity="good")
        elif event_type == "transcript_partial":
            transcript = str(payload.get("transcript", "")).strip()
            if transcript:
                self.partial_transcript_value.setText(transcript)
        elif event_type == "transcript_final":
            transcript = str(payload.get("transcript", "")).strip()
            reply = str(payload.get("reply", "")).strip()
            if transcript:
                self.last_transcript_value.setText(transcript)
                self.partial_transcript_value.setText("-")
            if reply:
                self.last_reply_value.setText(reply)
        elif event_type == "action_started":
            action = str(payload.get("action", "")).strip()
            if action:
                self.last_action_value.setText(f"{action} (выполняется)")
                self._append_audit_line(f"{action} -> запущено")
        elif event_type == "action_executed":
            action = str(payload.get("action", "")).strip()
            outcome = "готово" if bool(payload.get("success", False)) else "ошибка"
            text = f"{action} ({outcome})"
            if action:
                self.last_action_value.setText(text)
                self._show_toast(f"{action}: {outcome}")
                self._append_audit_line(f"{action} -> {outcome}")
        elif event_type == "action_failed":
            action = str(payload.get("action", "")).strip()
            failure = str(payload.get("message", "")).strip()
            if action:
                self._append_audit_line(f"{action} -> ошибка ({failure or 'неизвестно'})")
        elif event_type == "guard_decision":
            action = str(payload.get("action", "")).strip()
            verdict = str(payload.get("verdict", "")).strip()
            reason = str(payload.get("reason", "")).strip()
            self._append_audit_line(f"{action} -> проверка безопасности: {verdict} ({reason or 'без причины'})")
        elif event_type == "tts_started":
            self._set_badge_state(self.session_badge, "ДИАЛОГ: отвечает", severity="warn")
        elif event_type == "tts_stopped":
            self._set_badge_state(self.session_badge, "ДИАЛОГ: ожидание", severity="good")
        elif event_type == "health_snapshot":
            self._last_health_snapshot = payload
        elif event_type == "build_started":
            self._last_build_message = "Сборка приложения выполняется..."
            self._set_badge_state(self.build_badge, "СБОРКА: идёт", severity="warn")
            self.refresh_files()
        elif event_type == "build_completed":
            self._last_build_message = str(payload.get("message", message or self._last_build_message))
            artifact = str(payload.get("artifact_path", "")).strip()
            desktop_copy = str(payload.get("desktop_path", "")).strip()
            self._last_build_artifact = Path(artifact) if artifact else self._last_build_artifact
            self._last_desktop_copy = Path(desktop_copy) if desktop_copy else self._last_desktop_copy
            self._set_badge_state(self.build_badge, "СБОРКА: готово", severity="good")
            self._show_toast("Сборка приложения завершена")
            self.refresh_files()
        elif event_type == "build_failed":
            self._last_build_message = str(payload.get("message", message or self._last_build_message))
            self._set_badge_state(self.build_badge, "СБОРКА: ошибка", severity="error")
        elif event_type == "assistant_started":
            self._show_toast("Ассистент запущен")
        elif event_type == "assistant_stopped":
            self._show_toast("Ассистент остановлен")

        ts = time.strftime("%H:%M:%S", time.localtime(float(event.get("ts", time.time()))))
        summary = message or event_type or "event"
        self.recent_events_list.insertItem(0, f"[{ts}] {level.upper()} {summary}")
        while self.recent_events_list.count() > 120:
            self.recent_events_list.takeItem(self.recent_events_list.count() - 1)

        self.logs_view.insertPlainText(json.dumps(event, ensure_ascii=False) + "\n")
        self.logs_view.ensureCursorVisible()
        self._refresh_live_widgets()

    def refresh_dashboard(self) -> None:
        health = self.shell.runtime.get_health()
        state = str(health.get("state", "stopped"))
        self.status_label.setText(self._human_runtime_state(state))
        self.health_label.setText(
            "Система: "
            f"состояние={self._human_runtime_state_short(state)}, циклы={health.get('loop_ticks', 0)}, "
            f"перезапуски={health.get('restarted_loops', 0)}"
        )
        running = self.shell.runtime.is_running()
        self._refresh_assistant_toggle(running)
        self.metric_state_value.setText(self._human_runtime_state_short(state))
        self.metric_profile_value.setText(_profile_label(self.shell.settings.desktop.runtime_profile))
        self.metric_ticks_value.setText(str(health.get("loop_ticks", 0)))
        self.metric_restarts_value.setText(str(health.get("restarted_loops", 0)))
        last_error = str(health.get("last_error", "") or "").strip()
        self.metric_error_value.setText(last_error if last_error else "нет")
        self._update_status_strip(health)

    def refresh_memory(self) -> None:
        entries = self._recent_request_history(limit=80)
        if not entries:
            self.memory_view.setPlainText("История запросов пока пуста.")
            return
        payload: list[str] = []
        for index, entry in enumerate(entries, start=1):
            payload.append(f"{index}. Вы: {entry['user']}")
            payload.append(f"   Энигма: {entry['assistant']}")
        self.memory_view.setPlainText("\n".join(payload))

    def refresh_integrations(self) -> None:
        plugins_dir = Path.home() / ".lisa_voice" / "plugins"
        plugins = []
        if plugins_dir.exists():
            for item in sorted(plugins_dir.iterdir()):
                if item.name.startswith("."):
                    continue
                plugins.append(item.name)
        integrations = [
            f"Plugins dir: {plugins_dir}",
            f"Plugins: {', '.join(plugins) if plugins else 'none'}",
            f"OpenAI base URL: {self._env_value('LISA_AI_BASE_URL')}",
            f"OpenAI model: {self._env_value('LISA_AI_MODEL')}",
            f"HTTP API token set: {'yes' if self._env_value('LISA_HTTP_TOKEN') != '-' else 'no'}",
        ]
        self.integrations_view.setPlainText("\n".join(integrations))

    def refresh_files(self) -> None:
        artifact = self.shell.detect_artifact()
        desktop_copy = self.shell.detect_desktop_copy()
        build_message = "Сборка выполняется..." if self.shell._build_thread is not None and self.shell._build_thread.is_alive() else self._last_build_message
        if self.shell._build_thread is None or not self.shell._build_thread.is_alive():
            if artifact is not None:
                if "не удалась" in build_message.lower() or "ошибка" in build_message.lower() or build_message == "Сборка ещё не запускалась.":
                    build_message = f"Готовое приложение найдено: {artifact}"
                self._set_badge_state(self.build_badge, "СБОРКА: готово", severity="good")
            else:
                self._set_badge_state(self.build_badge, "СБОРКА: ожидание", severity="warn")
        self.build_status_value.setText(build_message)
        self.artifact_path_value.setText(str(artifact) if artifact else "-")
        self.desktop_copy_value.setText(str(desktop_copy) if desktop_copy else "-")
        self._last_build_artifact = artifact or self._last_build_artifact
        self._last_desktop_copy = desktop_copy or self._last_desktop_copy
        self.reveal_artifact_button.setEnabled(artifact is not None)
        self.reveal_desktop_copy_button.setEnabled(desktop_copy is not None)

    def _append_audit_line(self, line: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        entry = f"[{stamp}] {line}"
        self.shell.append_audit(entry)
        if hasattr(self, "audit_view"):
            self.audit_view.setPlainText("\n".join(self.shell.audit_trail[-40:]))

    @staticmethod
    def _recent_request_history(limit: int = 60) -> list[dict[str, str]]:
        events_path = Path.home() / ".lisa_voice" / "logs" / "events.jsonl"
        if not events_path.exists():
            return []
        try:
            raw_lines = events_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []

        items: list[dict[str, str]] = []
        for raw in reversed(raw_lines):
            raw = raw.strip()
            if not raw:
                continue
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(record, dict):
                continue
            event = str(record.get("event", "")).strip()
            payload = record.get("payload", {})
            if not isinstance(payload, dict):
                continue
            transcript = ""
            reply = ""
            if event == "handled_transcript":
                transcript = str(payload.get("transcript", "")).strip()
                reply = str(payload.get("reply", "")).strip()
            elif event == "api_command":
                transcript = str(payload.get("text", "")).strip()
                reply = str(payload.get("reply", "")).strip()
            if not transcript or not reply:
                continue
            if reply == "ignored":
                continue
            items.append({"user": transcript, "assistant": reply})
            if len(items) >= limit:
                break
        items.reverse()
        return items

    def _remember_palette_action(self, title: str) -> None:
        normalized = title.strip()
        if not normalized:
            return
        self._recent_palette_actions = [item for item in self._recent_palette_actions if item != normalized]
        self._recent_palette_actions.insert(0, normalized)
        del self._recent_palette_actions[12:]

    def _set_badge_state(self, label, text: str, *, severity: str) -> None:
        label.setText(text)
        label.setProperty("severity", severity)
        label.style().unpolish(label)
        label.style().polish(label)

    def _refresh_assistant_toggle(self, running: bool) -> None:
        if running:
            self.assistant_toggle_button.setText("Выключить ассистента")
            self.assistant_toggle_button.setProperty("active", "true")
        else:
            self.assistant_toggle_button.setText("Включить ассистента")
            self.assistant_toggle_button.setProperty("active", "false")
        self.assistant_toggle_button.style().unpolish(self.assistant_toggle_button)
        self.assistant_toggle_button.style().polish(self.assistant_toggle_button)

    @staticmethod
    def _human_runtime_state(state: str) -> str:
        mapping = {
            "stopped": "Ассистент выключен",
            "sleep": "Ассистент ждёт имя",
            "wake_detected": "Ассистент ждёт команду",
            "listening": "Ассистент слушает",
            "processing": "Ассистент обрабатывает запрос",
            "responding": "Ассистент отвечает",
        }
        return mapping.get(state, f"Ассистент: {state}")

    @staticmethod
    def _human_runtime_state_short(state: str) -> str:
        mapping = {
            "stopped": "выключен",
            "sleep": "ждёт имя",
            "wake_detected": "ждёт команду",
            "listening": "слушает",
            "processing": "думает",
            "responding": "отвечает",
        }
        return mapping.get(state, state or "неизвестно")

    @staticmethod
    def _human_session_state(state: str) -> str:
        mapping = {
            "stopped": "выключено",
            "sleep": "ожидание",
            "wake_detected": "ждёт команду",
            "listening": "слушает",
            "processing": "обрабатывает",
            "responding": "отвечает",
        }
        return mapping.get(state, state or "ожидание")

    def _update_status_strip(self, health: dict[str, Any] | None = None) -> None:
        payload = health or self.shell.runtime.get_health()
        state = str(payload.get("state", "stopped"))
        self._set_badge_state(
            self.state_badge,
            f"СОСТОЯНИЕ: {self._human_runtime_state_short(state)}",
            severity="good" if state in {"sleep", "listening"} else ("warn" if state != "stopped" else "error"),
        )
        session_label = "ждёт команду" if state in {"wake_detected", "listening"} else self._human_session_state(state)
        self._set_badge_state(
            self.session_badge,
            f"ДИАЛОГ: {session_label}",
            severity="good" if state == "listening" else "warn",
        )
        hotkey_state = self.shell.hotkey_manager.status()
        self._set_badge_state(
            self.hotkey_badge,
            f"ГОРЯЧАЯ КЛАВИША: {self.shell.settings.desktop.hotkey}",
            severity="good" if "error" not in hotkey_state.message.lower() else "error",
        )
        self._set_badge_state(
            self.profile_badge,
            f"РЕЖИМ: {_profile_label(self.shell.settings.desktop.runtime_profile)}",
            severity="good",
        )
        if self.shell._build_thread is not None and self.shell._build_thread.is_alive():
            self._set_badge_state(self.build_badge, "СБОРКА: идёт", severity="warn")

    def _refresh_live_widgets(self) -> None:
        if hasattr(self, "mic_meter"):
            self.mic_meter.setValue(self.audio_level_monitor.level_percent())
            self.mic_peak_label.setText(f"Пик: {self.audio_level_monitor.peak_percent()}%")
            self.mic_status_label.setText(self.audio_level_monitor.status())
            running = self.audio_level_monitor.is_running()
            self.toggle_mic_monitor_button.setText("Остановить проверку микрофона" if running else "Проверить микрофон")
        self._update_status_strip(self._last_health_snapshot or None)

    def _toggle_mic_monitor(self) -> None:
        if self.audio_level_monitor.is_running():
            self.audio_level_monitor.stop()
            self._show_toast("Проверка микрофона остановлена")
            return
        selected = self.voice_input_devices.currentData()
        ok, message = self.audio_level_monitor.start(input_device_id=selected if isinstance(selected, int) else None)
        if not ok:
            self._QMessageBox.warning(self.window, "LisaVoice", f"Не удалось запустить проверку микрофона: {message}")
            return
        self._show_toast("Проверка микрофона запущена")

    def _reveal_artifact(self) -> None:
        artifact = self.shell.detect_artifact()
        if artifact is None:
            self._QMessageBox.information(self.window, "LisaVoice", "Сначала соберите приложение.")
            return
        self._reveal_path(artifact)

    def _reveal_desktop_copy(self) -> None:
        artifact = self.shell.detect_desktop_copy()
        if artifact is None:
            self._QMessageBox.information(self.window, "LisaVoice", "Копия на рабочем столе ещё не найдена.")
            return
        self._reveal_path(artifact)

    def refresh_diagnostics(self) -> None:
        permissions = SettingsDialog._collect_permissions_status()
        autostart = self.shell.autostart_adapter.status()
        hotkey = self.shell.hotkey_manager.status()
        health = self.shell.runtime.get_health()
        profile = resolve_profile(self.shell.settings.desktop.runtime_profile)
        self.diag_state_value.setText(self._human_runtime_state_short(str(health.get("state", "stopped"))))
        self.diag_profile_value.setText(_profile_label(profile.name))
        self.diag_ticks_value.setText(str(health.get("loop_ticks", 0)))
        self.diag_restarts_value.setText(str(health.get("restarted_loops", 0)))
        last_error = str(health.get("last_error", "") or "").strip()
        self.diag_error_value.setText(last_error if last_error else "нет")
        self.diag_permissions_value.setText(
            f"микрофон={permissions['microphone']}, управление={permissions['accessibility']}, автоматизация={permissions['automation']}"
        )
        diagnostics_lines = [
            f"Микрофон: {permissions['microphone']}",
            f"Доступ к управлению: {permissions['accessibility']}",
            f"Автоматизация: {permissions['automation']}",
            f"Автозапуск доступен/включён: {autostart.supported}/{autostart.enabled}",
            f"Горячая клавиша: {hotkey.message}",
            f"Режим работы: {_profile_label(profile.name)}",
            f"Движок распознавания: {self.shell.runtime_options.effective_stt_engine()}",
            f"Whisper модель/устройство: {self.shell.runtime_options.effective_whisper_model()}/{self.shell.runtime_options.effective_whisper_device()}",
            f"Состояние: {self._human_runtime_state_short(str(health.get('state', 'stopped')))}",
            f"Циклы: {health.get('loop_ticks', 0)}",
            f"Перезапуски: {health.get('restarted_loops', 0)}",
            f"Последняя ошибка: {health.get('last_error', '-')}",
            f"Последняя сборка: {self._last_build_message}",
        ]
        self.diagnostics_view.setPlainText("\n".join(diagnostics_lines))
        self.audit_view.setPlainText("\n".join(self.shell.audit_trail[-40:]) if self.shell.audit_trail else "(пока нет событий)")
        self._set_badge_state(
            self.permissions_badge,
            f"ДОСТУПЫ: микрофон={permissions['microphone']}",
            severity="good" if permissions["microphone"] == "устройство найдено" else "warn",
        )
        self._set_badge_state(
            self.autostart_badge,
            f"АВТОЗАПУСК: {'вкл' if autostart.enabled else 'выкл'}",
            severity="good" if autostart.enabled else "warn",
        )

    def persist_window_state(self) -> None:
        settings = self.shell.settings_store.load().desktop
        if not settings.remember_window_state:
            return
        qsettings = self._QSettings("LisaVoice", "ControlCenter")
        qsettings.setValue("geometry", self.window.saveGeometry())
        qsettings.setValue("windowState", self.window.saveState())

    def _apply_ui_style(self) -> None:
        desktop_settings = self.shell.settings_store.load().desktop
        resolved_theme = self._resolve_theme_mode()
        accent = _resolve_accent_color(desktop_settings.accent_color)
        density = _normalize_density(desktop_settings.ui_density)
        contrast = _normalize_contrast_mode(desktop_settings.contrast_mode)
        self._selected_font_family = apply_app_font(self.shell.app, desktop_settings.bundle_font_family)
        stylesheet = _build_ui_stylesheet(
            resolved_theme=resolved_theme,
            accent=accent,
            density=density,
            contrast_mode=contrast,
            font_family=self._selected_font_family,
        )
        self.shell.app.setStyleSheet(stylesheet)
        hint_visible = bool(desktop_settings.show_command_palette_hint)
        if hint_visible:
            self.command_palette_button.show()
        else:
            self.command_palette_button.hide()

    def _resolve_theme_mode(self) -> str:
        desktop_settings = self.shell.settings_store.load().desktop
        mode = _normalize_theme_mode(desktop_settings.theme_mode)
        if mode != "auto":
            return mode
        palette = self.shell.app.palette()
        try:
            lightness = int(palette.window().color().lightness())
        except Exception:
            return "light"
        return "dark" if lightness < 128 else "light"

    def _bind_shortcuts(self) -> None:
        self.command_shortcut_ctrl = self._QShortcut(self._QKeySequence("Ctrl+K"), self.window)
        self.command_shortcut_ctrl.activated.connect(self.open_command_palette)
        self.command_shortcut_meta = self._QShortcut(self._QKeySequence("Meta+K"), self.window)
        self.command_shortcut_meta.activated.connect(self.open_command_palette)

    def _create_toast_widget(self) -> None:
        from PySide6.QtWidgets import QLabel

        self.toast_label = QLabel(self.window)
        self.toast_label.setObjectName("ToastLabel")
        self.toast_label.setProperty("class", "card")
        self.toast_label.hide()
        self.toast_label.setWordWrap(True)
        self.toast_label.setMargin(10)

    def _show_toast(self, text: str) -> None:
        desktop_settings = self.shell.settings_store.load().desktop
        duration = _animation_duration(
            desktop_settings.animation_level,
            base_ms=180,
            reduce_motion=desktop_settings.reduce_motion,
        )
        self.toast_label.setText(text.strip() or "Готово")
        self.toast_label.adjustSize()
        x = max(16, self.window.width() - self.toast_label.width() - 24)
        y = 72
        self.toast_label.move(x, y)
        effect = self._QGraphicsOpacityEffect(self.toast_label)
        self.toast_label.setGraphicsEffect(effect)
        self.toast_label.show()

        if duration <= 0:
            self.toast_label.hide()
            self.toast_label.setGraphicsEffect(None)
            return

        fade_in = self._QPropertyAnimation(effect, b"opacity", self.toast_label)
        fade_in.setDuration(max(90, int(duration * 0.8)))
        fade_in.setStartValue(0.0)
        fade_in.setEndValue(1.0)
        fade_in.setEasingCurve(self._QEasingCurve.OutCubic)
        pause = self._QPropertyAnimation(effect, b"opacity", self.toast_label)
        pause.setDuration(max(280, int(duration * 3.4)))
        pause.setStartValue(1.0)
        pause.setEndValue(1.0)
        fade_out = self._QPropertyAnimation(effect, b"opacity", self.toast_label)
        fade_out.setDuration(max(120, int(duration)))
        fade_out.setStartValue(1.0)
        fade_out.setEndValue(0.0)
        fade_out.setEasingCurve(self._QEasingCurve.InCubic)
        seq = self._QSequentialAnimationGroup(self.toast_label)
        seq.addAnimation(fade_in)
        seq.addAnimation(pause)
        seq.addAnimation(fade_out)

        def _cleanup() -> None:
            self.toast_label.hide()
            self.toast_label.setGraphicsEffect(None)

        seq.finished.connect(_cleanup)
        self._toast_animation = seq
        seq.start()

    def _open_command_palette_from_bar(self) -> None:
        self.open_command_palette(initial_query=self.command_input.text().strip())

    def open_command_palette(self, initial_query: str = "") -> None:
        desktop_settings = self.shell.settings_store.load().desktop
        recent_titles = self._recent_palette_actions if desktop_settings.show_recent_actions else []
        dialog = CommandPaletteDialog(
            self.window,
            self._command_palette_actions(),
            initial_query=initial_query,
            recent_titles=recent_titles,
        )
        result = dialog.exec()
        self.command_input.clear()
        if result == dialog.dialog.DialogCode.Accepted:
            dialog.run_selected()
            if dialog.selected_title:
                self._remember_palette_action(dialog.selected_title)

    def _command_palette_actions(self) -> list[PaletteCommand]:
        return [
            PaletteCommand("Ассистент: Включить или выключить", self.shell.toggle_listening, "одна кнопка для запуска и остановки", True),
            PaletteCommand("Ассистент: Сразу слушать команду", self.shell.manual_activate, "подать сигнал и ждать фразу", True),
            PaletteCommand("Ассистент: Режим Быстро", lambda: self.shell.apply_runtime_profile("fast"), "минимальная задержка", False),
            PaletteCommand("Ассистент: Режим Стандартно", lambda: self.shell.apply_runtime_profile("balanced"), "обычный повседневный режим", True),
            PaletteCommand("Ассистент: Режим Максимум качества", lambda: self.shell.apply_runtime_profile("quality"), "лучшее распознавание", False),
            PaletteCommand("Ассистент: Режим Для сервера", lambda: self.shell.apply_runtime_profile("server"), "для постоянной работы", False),
            PaletteCommand("Ассистент: Открыть настройки", self.shell.open_settings, "голос, внешний вид и поведение", True),
            PaletteCommand("Ассистент: Открыть диагностику", self.shell.show_diagnostics, "состояние, логи и ошибки", False),
            PaletteCommand("Сборка: Пересобрать приложение", self.shell.trigger_build, "создать новое приложение", True),
            PaletteCommand("Сборка: Пересобрать и скопировать на рабочий стол", lambda: self.shell.trigger_build(copy_to_desktop=True), "приложение и копия на рабочем столе", False),
            PaletteCommand("Окно: Главная", lambda: self._activate_tab("dashboard"), "обзор состояния и последние действия", True),
            PaletteCommand("Окно: Голос", lambda: self._activate_tab("voice"), "микрофон, отклик и голос", True),
            PaletteCommand("Окно: Файлы", lambda: self._activate_tab("files"), "пути и сборка приложения", False),
            PaletteCommand("Окно: Память", lambda: self._activate_tab("memory"), "заметки и предпочтения", False),
            PaletteCommand("Окно: Безопасность", lambda: self._activate_tab("security"), "правила доступа и подтверждения", False),
            PaletteCommand("Окно: Журнал и диагностика", lambda: self._activate_tab("logs"), "события, аудит и состояние", False),
            PaletteCommand("Окно: Показать", self.shell.show_main_window, "открыть главное окно", False),
            PaletteCommand("Окно: Скрыть", self.shell.hide_main_window, "оставить только трей", False),
            PaletteCommand("Система: Выход", self.shell.quit_app, "закрыть приложение", False),
        ]

    def _activate_tab(self, tab_id: str) -> None:
        target = tab_id.strip().lower()
        if target not in self._page_indexes:
            return
        for row in range(self.nav.count()):
            item = self.nav.item(row)
            if item is None:
                continue
            current_id = str(item.data(self._Qt.ItemDataRole.UserRole) or "").strip().lower()
            if current_id == target:
                self.nav.setCurrentRow(row)
                return

    def _build_menu_bar(self) -> None:
        menu_bar = self.window.menuBar()

        file_menu = menu_bar.addMenu("Файл")
        show_action = file_menu.addAction("Показать окно")
        hide_action = file_menu.addAction("Скрыть окно")
        file_menu.addSeparator()
        quit_action = file_menu.addAction("Выход")

        assistant_menu = menu_bar.addMenu("Ассистент")
        start_action = assistant_menu.addAction("Запустить прослушивание")
        stop_action = assistant_menu.addAction("Остановить прослушивание")
        arm_action = assistant_menu.addAction("Ручная активация")
        rebuild_action = assistant_menu.addAction("Пересобрать приложение")
        rebuild_desktop_action = assistant_menu.addAction("Пересобрать + Desktop")

        view_menu = menu_bar.addMenu("Окно")
        command_palette_action = view_menu.addAction("Быстрый поиск")
        command_palette_action.setShortcuts([self._QKeySequence("Ctrl+K"), self._QKeySequence("Meta+K")])
        diagnostics_action = view_menu.addAction("Диагностика")
        refresh_action = view_menu.addAction("Обновить всё")

        help_menu = menu_bar.addMenu("Помощь")
        settings_action = help_menu.addAction("Настройки")

        show_action.triggered.connect(self.show)
        hide_action.triggered.connect(self.hide)
        quit_action.triggered.connect(self.shell.quit_app)
        start_action.triggered.connect(self.shell.start_listening)
        stop_action.triggered.connect(self.shell.stop_listening)
        arm_action.triggered.connect(self.shell.manual_activate)
        rebuild_action.triggered.connect(self.shell.trigger_build)
        rebuild_desktop_action.triggered.connect(lambda: self.shell.trigger_build(copy_to_desktop=True))
        command_palette_action.triggered.connect(self.open_command_palette)
        diagnostics_action.triggered.connect(self.shell.show_diagnostics)
        refresh_action.triggered.connect(self.refresh_all)
        settings_action.triggered.connect(self.shell.open_settings)

    def _bind_actions(self) -> None:
        self.assistant_toggle_button.clicked.connect(self.shell.toggle_listening)
        self.settings_button.clicked.connect(self.shell.open_settings)
        self.diagnostics_button.clicked.connect(self.shell.show_diagnostics)
        self.nav.currentRowChanged.connect(self._on_tab_changed)

        self.save_voice_button.clicked.connect(self._save_voice_settings)
        self.save_security_button.clicked.connect(self._save_security_settings)
        self.refresh_memory_button.clicked.connect(self.refresh_memory)
        self.refresh_diagnostics_button.clicked.connect(self.refresh_diagnostics)
        self.refresh_dashboard_button.clicked.connect(self.refresh_dashboard)
        self.open_logs_button.clicked.connect(lambda: self._open_path(Path.home() / ".lisa_voice" / "logs"))
        self.open_data_button.clicked.connect(lambda: self._open_path(Path.home() / ".lisa_voice"))
        self.open_desktop_button.clicked.connect(lambda: self._open_path(Path.home() / "Desktop"))
        self.open_custom_path_button.clicked.connect(self._open_custom_path)
        self.refresh_files_button.clicked.connect(self.refresh_files)
        self.rebuild_app_button.clicked.connect(self.shell.trigger_build)
        self.rebuild_app_to_desktop_button.clicked.connect(lambda: self.shell.trigger_build(copy_to_desktop=True))
        self.reveal_artifact_button.clicked.connect(self._reveal_artifact)
        self.reveal_desktop_copy_button.clicked.connect(self._reveal_desktop_copy)
        self.test_cue_button.clicked.connect(self._test_cue)
        self.test_tts_button.clicked.connect(self._test_tts)
        self.toggle_mic_monitor_button.clicked.connect(self._toggle_mic_monitor)

    def _setup_pages(self) -> None:
        self._add_page("dashboard", "Главная", self._build_dashboard_page())
        self._add_page("voice", "Голос", self._build_voice_page())
        self._add_page("files", "Файлы", self._build_files_page())
        self._add_page("memory", "Память", self._build_memory_page())
        self._add_page("security", "Безопасность", self._build_security_page())
        self._add_page("logs", "Журнал", self._build_logs_page())

    def _add_page(self, tab_id: str, title: str, widget: Any) -> None:
        prefix = self.TAB_ICONS.get(tab_id, "•")
        item = self._QListWidgetItem(f"{prefix}  {title}")
        item.setData(self._Qt.ItemDataRole.UserRole, tab_id)
        item.setToolTip(title)
        self.nav.addItem(item)
        index = self.stack.addWidget(widget)
        self._page_indexes[tab_id] = index

    def _build_dashboard_page(self):
        from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QListWidget, QPushButton, QVBoxLayout, QWidget

        page = QWidget()
        layout = QVBoxLayout(page)

        hero = QWidget()
        hero.setProperty("class", "heroCard")
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(16, 16, 16, 16)
        hero_title = QLabel("LisaVoice")
        hero_title.setProperty("class", "heroTitle")
        hero_subtitle = QLabel(
            "Локальный голосовой помощник для компьютера: ждёт имя, выполняет команды и помогает в работе."
        )
        hero_subtitle.setProperty("class", "heroSubtitle")
        hero_subtitle.setWordWrap(True)
        hero_layout.addWidget(hero_title)
        hero_layout.addWidget(hero_subtitle)
        layout.addWidget(hero)

        self.health_label = QLabel("Система: выключена")
        self.health_label.setProperty("class", "muted")
        self.partial_transcript_value = QLabel("-")
        self.last_transcript_value = QLabel("-")
        self.last_reply_value = QLabel("-")
        self.last_action_value = QLabel("-")
        self.recent_events_list = QListWidget()
        self.recent_events_list.setMinimumHeight(180)

        metrics = QWidget()
        metrics.setProperty("class", "card")
        metrics_layout = QGridLayout(metrics)
        metrics_layout.setContentsMargins(12, 12, 12, 12)
        metrics_layout.setHorizontalSpacing(10)
        metrics_layout.setVerticalSpacing(10)
        state_card, self.metric_state_value = self._create_metric_card("Состояние")
        profile_card, self.metric_profile_value = self._create_metric_card("Режим")
        ticks_card, self.metric_ticks_value = self._create_metric_card("Циклы")
        restarts_card, self.metric_restarts_value = self._create_metric_card("Перезапуски")
        err_card, self.metric_error_value = self._create_metric_card("Последняя ошибка")
        metrics_layout.addWidget(state_card, 0, 0)
        metrics_layout.addWidget(profile_card, 0, 1)
        metrics_layout.addWidget(ticks_card, 0, 2)
        metrics_layout.addWidget(restarts_card, 1, 0)
        metrics_layout.addWidget(err_card, 1, 1, 1, 2)
        layout.addWidget(metrics)

        layout.addWidget(self.health_label)
        layout.addWidget(QLabel("Что сейчас услышал ассистент:"))
        layout.addWidget(self.partial_transcript_value)
        layout.addWidget(QLabel("Последняя фраза:"))
        layout.addWidget(self.last_transcript_value)
        layout.addWidget(QLabel("Последний ответ:"))
        layout.addWidget(self.last_reply_value)
        layout.addWidget(QLabel("Последнее действие:"))
        layout.addWidget(self.last_action_value)
        layout.addWidget(QLabel("Последние события:"))
        layout.addWidget(self.recent_events_list, 1)

        actions = QHBoxLayout()
        self.refresh_dashboard_button = QPushButton("Обновить")
        self.refresh_dashboard_button.setProperty("class", "secondary")
        actions.addWidget(self.refresh_dashboard_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        return page

    def _create_metric_card(self, title: str) -> tuple[Any, Any]:
        from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

        card = QWidget()
        card.setProperty("class", "metricCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(2)
        title_label = QLabel(title)
        title_label.setProperty("class", "muted")
        value_label = QLabel("-")
        value_label.setObjectName("MetricValue")
        layout.addWidget(title_label)
        layout.addWidget(value_label)
        return card, value_label

    def _build_voice_page(self):
        from PySide6.QtWidgets import (
            QCheckBox,
            QComboBox,
            QDoubleSpinBox,
            QFormLayout,
            QHBoxLayout,
            QLabel,
            QProgressBar,
            QPushButton,
            QVBoxLayout,
            QWidget,
        )

        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()

        self.voice_input_devices = QComboBox()
        self.voice_output_devices = QComboBox()
        self.voice_runtime_profile = QComboBox()
        for key in PROFILES:
            self.voice_runtime_profile.addItem(_profile_label(key), key)
        self.voice_wake_mode = QComboBox()
        self.voice_wake_mode.addItem("Оба имени (dual)", "dual")
        self.voice_wake_mode.addItem("Только Энигма", "enigma_only")
        self.voice_wake_mode.addItem("Только Лиса", "lisa_only")
        self.voice_wake_engine = QComboBox()
        self.voice_wake_engine.addItem("Точный режим", "openwakeword")
        self.voice_wake_engine.addItem("По распознаванию речи", "stt")
        self.voice_wake_threshold = QDoubleSpinBox()
        self.voice_wake_threshold.setRange(0.05, 0.99)
        self.voice_wake_threshold.setSingleStep(0.01)
        self.voice_wake_threshold.setDecimals(2)
        self.voice_followup_timeout = QDoubleSpinBox()
        self.voice_followup_timeout.setRange(3.0, 45.0)
        self.voice_followup_timeout.setSingleStep(0.5)
        self.voice_followup_timeout.setDecimals(1)
        self.voice_enabled = QCheckBox("Озвучивать ответы")
        self.voice_listening_cue = QCheckBox("Подавать сигнал готовности")
        self.voice_barge_in = QCheckBox("Разрешить прерывать ответ голосом")

        form.addRow("Микрофон:", self.voice_input_devices)
        form.addRow("Динамики:", self.voice_output_devices)
        form.addRow("Режим работы:", self.voice_runtime_profile)
        form.addRow("Имя для отклика:", self.voice_wake_mode)
        form.addRow("Способ отклика:", self.voice_wake_engine)
        form.addRow("Чувствительность:", self.voice_wake_threshold)
        form.addRow("Сколько ждать команду после имени:", self.voice_followup_timeout)
        form.addRow("", self.voice_enabled)
        form.addRow("", self.voice_listening_cue)
        form.addRow("", self.voice_barge_in)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        self.test_cue_button = QPushButton("Проверить сигнал")
        self.test_cue_button.setProperty("class", "secondary")
        self.test_tts_button = QPushButton("Проверить голос")
        self.test_tts_button.setProperty("class", "secondary")
        self.toggle_mic_monitor_button = QPushButton("Проверить микрофон")
        self.toggle_mic_monitor_button.setProperty("class", "secondary")
        self.save_voice_button = QPushButton("Сохранить")
        self.save_voice_button.setProperty("class", "primary")
        buttons.addWidget(self.test_cue_button)
        buttons.addWidget(self.test_tts_button)
        buttons.addWidget(self.toggle_mic_monitor_button)
        buttons.addStretch(1)
        buttons.addWidget(self.save_voice_button)
        layout.addLayout(buttons)

        meter_card = QWidget()
        meter_card.setProperty("class", "card")
        meter_layout = QVBoxLayout(meter_card)
        meter_layout.setContentsMargins(14, 14, 14, 14)
        meter_title = QLabel("Проверка микрофона")
        meter_title.setProperty("class", "sectionTitle")
        meter_subtitle = QLabel("Посмотрите уровень звука и при необходимости измените чувствительность отклика.")
        meter_subtitle.setProperty("class", "muted")
        meter_subtitle.setWordWrap(True)
        self.mic_meter = QProgressBar()
        self.mic_meter.setRange(0, 100)
        self.mic_meter.setValue(0)
        self.mic_peak_label = QLabel("Пик: 0%")
        self.mic_peak_label.setProperty("class", "muted")
        self.mic_status_label = QLabel("Проверка микрофона не запущена")
        self.mic_status_label.setProperty("class", "muted")
        meter_layout.addWidget(meter_title)
        meter_layout.addWidget(meter_subtitle)
        meter_layout.addWidget(self.mic_meter)
        meter_layout.addWidget(self.mic_peak_label)
        meter_layout.addWidget(self.mic_status_label)
        layout.addWidget(meter_card)
        layout.addStretch(1)
        return page

    def _build_commands_page(self):
        from PySide6.QtWidgets import QLabel, QListWidget, QVBoxLayout, QWidget

        page = QWidget()
        layout = QVBoxLayout(page)
        examples = QListWidget()
        for command in [
            "Энигма, открой ютуб",
            "Лиса, открой github.com",
            "Энигма, открой стим",
            "Энигма, что ты видишь на экране",
            "Энигма, создай заметку купить молоко",
            "Энигма, курс доллара",
            "Энигма, найди погоду в Самаре",
            "Энигма, открой папку загрузки",
            "Энигма, выполни команду whoami",
        ]:
            examples.addItem(command)
        layout.addWidget(QLabel("Примеры голосовых команд:"))
        layout.addWidget(examples, 1)
        return page

    def _build_files_page(self):
        from PySide6.QtWidgets import (
            QFormLayout,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QPushButton,
            QVBoxLayout,
            QWidget,
        )

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Быстрый доступ к важным папкам:"))
        row1 = QHBoxLayout()
        self.open_logs_button = QPushButton("Открыть журнал")
        self.open_logs_button.setProperty("class", "secondary")
        self.open_data_button = QPushButton("Открыть папку ассистента")
        self.open_data_button.setProperty("class", "secondary")
        self.open_desktop_button = QPushButton("Открыть рабочий стол")
        self.open_desktop_button.setProperty("class", "secondary")
        row1.addWidget(self.open_logs_button)
        row1.addWidget(self.open_data_button)
        row1.addWidget(self.open_desktop_button)
        layout.addLayout(row1)

        row2 = QHBoxLayout()
        self.custom_path_input = QLineEdit()
        self.custom_path_input.setPlaceholderText("Введите путь и нажмите Открыть")
        self.open_custom_path_button = QPushButton("Открыть")
        self.open_custom_path_button.setProperty("class", "primary")
        row2.addWidget(self.custom_path_input, 1)
        row2.addWidget(self.open_custom_path_button)
        layout.addLayout(row2)

        release_card = QWidget()
        release_card.setProperty("class", "card")
        release_layout = QVBoxLayout(release_card)
        release_layout.setContentsMargins(14, 14, 14, 14)
        title = QLabel("Сборка приложения")
        title.setProperty("class", "sectionTitle")
        subtitle = QLabel("Соберите новое приложение, откройте готовый файл или положите копию на рабочий стол.")
        subtitle.setProperty("class", "muted")
        subtitle.setWordWrap(True)
        release_layout.addWidget(title)
        release_layout.addWidget(subtitle)
        release_form = QFormLayout()
        self.build_status_value = QLabel("Сборка ещё не запускалась.")
        self.build_status_value.setWordWrap(True)
        self.artifact_path_value = QLabel("-")
        self.artifact_path_value.setTextInteractionFlags(self._Qt.TextInteractionFlag.TextSelectableByMouse)
        self.desktop_copy_value = QLabel("-")
        self.desktop_copy_value.setTextInteractionFlags(self._Qt.TextInteractionFlag.TextSelectableByMouse)
        release_form.addRow("Статус:", self.build_status_value)
        release_form.addRow("Артефакт:", self.artifact_path_value)
        release_form.addRow("Копия на рабочем столе:", self.desktop_copy_value)
        release_layout.addLayout(release_form)
        release_buttons = QHBoxLayout()
        self.refresh_files_button = QPushButton("Обновить")
        self.refresh_files_button.setProperty("class", "secondary")
        self.rebuild_app_button = QPushButton("Пересобрать")
        self.rebuild_app_button.setProperty("class", "secondary")
        self.rebuild_app_to_desktop_button = QPushButton("Пересобрать и скопировать")
        self.rebuild_app_to_desktop_button.setProperty("class", "primary")
        self.reveal_artifact_button = QPushButton("Показать артефакт")
        self.reveal_artifact_button.setProperty("class", "secondary")
        self.reveal_desktop_copy_button = QPushButton("Показать копию на рабочем столе")
        self.reveal_desktop_copy_button.setProperty("class", "secondary")
        release_buttons.addWidget(self.refresh_files_button)
        release_buttons.addWidget(self.rebuild_app_button)
        release_buttons.addWidget(self.rebuild_app_to_desktop_button)
        release_buttons.addWidget(self.reveal_artifact_button)
        release_buttons.addWidget(self.reveal_desktop_copy_button)
        release_buttons.addStretch(1)
        release_layout.addLayout(release_buttons)
        layout.addWidget(release_card)
        layout.addStretch(1)
        return page

    def _build_memory_page(self):
        from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

        page = QWidget()
        layout = QVBoxLayout(page)
        self.memory_view = QPlainTextEdit()
        self.memory_view.setReadOnly(True)
        self.refresh_memory_button = QPushButton("Обновить")
        self.refresh_memory_button.setProperty("class", "secondary")
        row = QHBoxLayout()
        row.addWidget(self.refresh_memory_button)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addWidget(self.memory_view, 1)
        return page

    def _build_integrations_page(self):
        from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

        page = QWidget()
        layout = QVBoxLayout(page)
        self.integrations_view = QPlainTextEdit()
        self.integrations_view.setReadOnly(True)
        self.refresh_integrations_button = QPushButton("Обновить")
        self.refresh_integrations_button.setProperty("class", "secondary")
        row = QHBoxLayout()
        row.addWidget(self.refresh_integrations_button)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addWidget(self.integrations_view, 1)
        return page

    def _build_security_page(self):
        from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.security_profile = QComboBox()
        self.security_profile.addItem("Обычный режим", "safe")
        self.security_profile.addItem("Полный доступ", "full_access")
        self.security_confirm_shell = QCheckBox("Спрашивать подтверждение для команд терминала")
        self.security_confirm_files = QCheckBox("Спрашивать подтверждение для удаления и перезаписи файлов")
        self.security_allow_network = QCheckBox("Разрешать чувствительные сетевые действия")
        form.addRow("Режим безопасности:", self.security_profile)
        form.addRow("", self.security_confirm_shell)
        form.addRow("", self.security_confirm_files)
        form.addRow("", self.security_allow_network)
        layout.addLayout(form)
        row = QHBoxLayout()
        self.save_security_button = QPushButton("Сохранить")
        self.save_security_button.setProperty("class", "primary")
        row.addStretch(1)
        row.addWidget(self.save_security_button)
        layout.addLayout(row)
        layout.addStretch(1)
        return page

    def _build_logs_page(self):
        from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

        page = QWidget()
        layout = QVBoxLayout(page)
        cards = QWidget()
        cards.setProperty("class", "card")
        cards_layout = QGridLayout(cards)
        cards_layout.setContentsMargins(12, 12, 12, 12)
        cards_layout.setHorizontalSpacing(10)
        cards_layout.setVerticalSpacing(10)
        state_card, self.diag_state_value = self._create_metric_card("Состояние")
        profile_card, self.diag_profile_value = self._create_metric_card("Режим")
        ticks_card, self.diag_ticks_value = self._create_metric_card("Циклы")
        restarts_card, self.diag_restarts_value = self._create_metric_card("Перезапуски")
        err_card, self.diag_error_value = self._create_metric_card("Последняя ошибка")
        perm_card, self.diag_permissions_value = self._create_metric_card("Доступы")
        cards_layout.addWidget(state_card, 0, 0)
        cards_layout.addWidget(profile_card, 0, 1)
        cards_layout.addWidget(ticks_card, 0, 2)
        cards_layout.addWidget(restarts_card, 1, 0)
        cards_layout.addWidget(err_card, 1, 1)
        cards_layout.addWidget(perm_card, 1, 2)
        layout.addWidget(cards)

        self.diagnostics_view = QPlainTextEdit()
        self.diagnostics_view.setReadOnly(True)
        self.logs_view = QPlainTextEdit()
        self.logs_view.setReadOnly(True)
        self.refresh_diagnostics_button = QPushButton("Обновить")
        self.refresh_diagnostics_button.setProperty("class", "secondary")
        row = QHBoxLayout()
        row.addWidget(self.refresh_diagnostics_button)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addWidget(self.diagnostics_view, 1)
        self.audit_view = QPlainTextEdit()
        self.audit_view.setReadOnly(True)
        layout.addWidget(self.audit_view, 1)
        layout.addWidget(self.logs_view, 2)
        return page

    def _on_tab_changed(self, row: int) -> None:
        if row < 0:
            return
        item = self.nav.item(row)
        if item is None:
            return
        tab_id = str(item.data(self._Qt.ItemDataRole.UserRole) or "").strip()
        index = self._page_indexes.get(tab_id)
        if index is None:
            return
        self._switch_page_with_animation(index)
        self.shell.set_last_open_tab(tab_id)

    def _switch_page_with_animation(self, index: int) -> None:
        desktop_settings = self.shell.settings_store.load().desktop
        duration = _animation_duration(
            desktop_settings.animation_level,
            base_ms=170,
            reduce_motion=desktop_settings.reduce_motion,
        )
        self.stack.setCurrentIndex(index)
        if duration <= 0:
            return
        widget = self.stack.currentWidget()
        if widget is None:
            return
        effect = self._QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
        animation = self._QPropertyAnimation(effect, b"opacity", widget)
        animation.setDuration(duration)
        animation.setStartValue(0.35)
        animation.setEndValue(1.0)
        animation.setEasingCurve(self._QEasingCurve.OutCubic)

        def _cleanup() -> None:
            widget.setGraphicsEffect(None)
            if animation in self._active_animations:
                self._active_animations.remove(animation)

        animation.finished.connect(_cleanup)
        self._active_animations.append(animation)
        animation.start()

    def _select_last_tab(self) -> None:
        settings = self.shell.settings_store.load().desktop
        preferred_tab = _normalize_startup_view(settings.startup_view)
        if preferred_tab not in self._page_indexes:
            preferred_tab = "dashboard"
        index = self._page_indexes[preferred_tab]
        for row in range(self.nav.count()):
            item = self.nav.item(row)
            if item is None:
                continue
            if str(item.data(self._Qt.ItemDataRole.UserRole)) == preferred_tab:
                self.nav.setCurrentRow(row)
                break
        self.stack.setCurrentIndex(index)

    def _load_settings_into_controls(self) -> None:
        settings = self.shell.settings_store.load()
        audio = settings.audio
        dialog = settings.dialog
        wake = settings.wake
        identity = settings.assistant_identity
        security = settings.security

        self._populate_device_combo(self.voice_input_devices, is_input=True, selected_id=audio.input_device_id)
        self._populate_device_combo(self.voice_output_devices, is_input=False, selected_id=audio.output_device_id)
        profile_index = self.voice_runtime_profile.findData(settings.desktop.runtime_profile)
        if profile_index >= 0:
            self.voice_runtime_profile.setCurrentIndex(profile_index)
        wake_mode_index = self.voice_wake_mode.findData(identity.active_wake_mode)
        if wake_mode_index >= 0:
            self.voice_wake_mode.setCurrentIndex(wake_mode_index)
        wake_engine_index = self.voice_wake_engine.findData(wake.engine)
        if wake_engine_index >= 0:
            self.voice_wake_engine.setCurrentIndex(wake_engine_index)
        self.voice_wake_threshold.setValue(float(wake.threshold))
        self.voice_followup_timeout.setValue(float(dialog.followup_timeout))
        self.voice_enabled.setChecked(dialog.voice_enabled)
        self.voice_listening_cue.setChecked(dialog.listening_cue_enabled)
        self.voice_barge_in.setChecked(dialog.barge_in_enabled)
        self.mic_meter.setVisible(settings.desktop.show_live_mic_meter)
        self.mic_peak_label.setVisible(settings.desktop.show_live_mic_meter)
        self.mic_status_label.setVisible(settings.desktop.show_live_mic_meter)
        self.toggle_mic_monitor_button.setVisible(settings.desktop.show_live_mic_meter)

        profile_index = self.security_profile.findData(security.policy_profile)
        if profile_index >= 0:
            self.security_profile.setCurrentIndex(profile_index)
        self.security_confirm_shell.setChecked(security.confirm_shell_commands)
        self.security_confirm_files.setChecked(security.confirm_file_destructive)
        self.security_allow_network.setChecked(security.allow_network_sensitive_actions)

    def _save_voice_settings(self) -> None:
        current = self.shell.settings_store.load()
        input_device_id = self.voice_input_devices.currentData()
        output_device_id = self.voice_output_devices.currentData()
        runtime_profile = str(self.voice_runtime_profile.currentData() or current.desktop.runtime_profile)
        wake_mode = str(self.voice_wake_mode.currentData() or current.assistant_identity.active_wake_mode)
        wake_engine = str(self.voice_wake_engine.currentData() or current.wake.engine)

        updated = AppSettings(
            version=current.version,
            assistant_identity=AssistantIdentitySettings(
                display_name=current.assistant_identity.display_name,
                wake_names=current.assistant_identity.wake_names,
                aliases=current.assistant_identity.aliases,
                pronunciation_variants=current.assistant_identity.pronunciation_variants,
                active_wake_mode=wake_mode,  # type: ignore[arg-type]
            ),
            audio=AudioRuntimeSettings(
                input_device_id=input_device_id if isinstance(input_device_id, int) else None,
                output_device_id=output_device_id if isinstance(output_device_id, int) else None,
                silence_threshold=current.audio.silence_threshold,
                noise_gate_level=current.audio.noise_gate_level,
                normalize_audio=current.audio.normalize_audio,
                target_rms=current.audio.target_rms,
                max_gain=current.audio.max_gain,
            ),
            dialog=DialogRuntimeSettings(
                followup_timeout=float(self.voice_followup_timeout.value()),
                listening_cue_enabled=bool(self.voice_listening_cue.isChecked()),
                voice_enabled=bool(self.voice_enabled.isChecked()),
                confirmation_timeout=current.dialog.confirmation_timeout,
                barge_in_enabled=bool(self.voice_barge_in.isChecked()),
                dialog_session_timeout=current.dialog.dialog_session_timeout,
            ),
            wake=WakeEngineRuntimeSettings(
                engine=wake_engine,
                model_dir=current.wake.model_dir,
                threshold=float(self.voice_wake_threshold.value()),
                cooldown_ms=current.wake.cooldown_ms,
            ),
            security=current.security,
            diagnostics=current.diagnostics,
            desktop=replace(current.desktop, runtime_profile=runtime_profile),
        )
        self.shell.apply_settings(updated, show_notification=True)
        self._QMessageBox.information(self.window, "LisaVoice", "Настройки голоса сохранены.")

    def _save_security_settings(self) -> None:
        current = self.shell.settings_store.load()
        updated = AppSettings(
            version=current.version,
            assistant_identity=current.assistant_identity,
            audio=current.audio,
            dialog=current.dialog,
            wake=current.wake,
            security=SecurityRuntimeSettings(
                policy_profile=str(self.security_profile.currentData() or current.security.policy_profile),
                confirm_shell_commands=bool(self.security_confirm_shell.isChecked()),
                confirm_file_destructive=bool(self.security_confirm_files.isChecked()),
                allow_network_sensitive_actions=bool(self.security_allow_network.isChecked()),
            ),
            diagnostics=current.diagnostics,
            desktop=current.desktop,
        )
        self.shell.apply_settings(updated, show_notification=True)
        self._QMessageBox.information(self.window, "LisaVoice", "Настройки безопасности сохранены.")

    def _test_cue(self) -> None:
        output_device_id = self.voice_output_devices.currentData()
        responder = VoiceResponder(
            TtsSettings(output_device_id=output_device_id if isinstance(output_device_id, int) else None)
        )
        responder.listening_cue()

    def _test_tts(self) -> None:
        output_device_id = self.voice_output_devices.currentData()
        responder = VoiceResponder(
            TtsSettings(output_device_id=output_device_id if isinstance(output_device_id, int) else None)
        )
        responder.speak("LisaVoice на связи. Проверка голоса завершена.")

    def _open_custom_path(self) -> None:
        raw = self.custom_path_input.text().strip()
        if not raw:
            return
        self._open_path(Path(raw).expanduser())

    def _open_path(self, path: Path) -> None:
        target = path.expanduser()
        if not target.exists():
            self._QMessageBox.warning(self.window, "LisaVoice", f"Путь не найден: {target}")
            return
        system_name = platform.system()
        try:
            if system_name == "Darwin":
                subprocess.Popen(["open", str(target)])
            elif system_name == "Windows":
                subprocess.Popen(["explorer.exe", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
        except Exception as error:
            self._QMessageBox.critical(self.window, "LisaVoice", f"Не удалось открыть путь: {error}")

    def _reveal_path(self, path: Path) -> None:
        target = path.expanduser()
        if not target.exists():
            self._QMessageBox.warning(self.window, "LisaVoice", f"Путь не найден: {target}")
            return
        system_name = platform.system()
        try:
            if system_name == "Darwin":
                subprocess.Popen(["open", "-R", str(target)])
            elif system_name == "Windows":
                subprocess.Popen(["explorer.exe", "/select,", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target.parent if target.is_file() else target)])
        except Exception as error:
            self._QMessageBox.critical(self.window, "LisaVoice", f"Не удалось показать путь: {error}")

    def _populate_device_combo(self, combo, *, is_input: bool, selected_id: int | None) -> None:
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("Системное устройство по умолчанию", None)
        try:
            devices = AudioDeviceManager.list_input_devices() if is_input else AudioDeviceManager.list_output_devices()
        except Exception:
            devices = []
        for item in devices:
            raw_id = item.get("id")
            if not isinstance(raw_id, int):
                continue
            name = str(item.get("name", f"Device {raw_id}"))
            channels_key = "max_input_channels" if is_input else "max_output_channels"
            channels = int(item.get(channels_key, 0))
            combo.addItem(f"[{raw_id}] {name} ({channels} ch)", raw_id)
        if selected_id is None:
            combo.setCurrentIndex(0)
        else:
            index = combo.findData(selected_id)
            combo.setCurrentIndex(index if index >= 0 else 0)
        combo.blockSignals(False)

    def _restore_window_state_if_needed(self) -> None:
        settings = self.shell.settings_store.load().desktop
        if not settings.remember_window_state:
            return
        qsettings = self._QSettings("LisaVoice", "ControlCenter")
        geometry = qsettings.value("geometry")
        window_state = qsettings.value("windowState")
        if geometry is not None:
            self.window.restoreGeometry(geometry)
        if window_state is not None:
            self.window.restoreState(window_state)

    def _on_close_event(self, event) -> None:
        desktop_settings = self.shell.settings_store.load().desktop
        self.persist_window_state()
        if desktop_settings.minimize_to_tray_on_close:
            event.ignore()
            self.window.hide()
            if self.shell.settings.desktop.show_notifications:
                self.shell.tray.showMessage("LisaVoice", "Окно свернуто в трей.")
            return
        event.accept()
        self.shell.quit_app()

    @staticmethod
    def _read_json_preview(path: Path, label: str) -> str:
        if not path.exists():
            return f"[{label}] file not found: {path}"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as error:
            return f"[{label}] read error: {error}"
        formatted = json.dumps(payload, ensure_ascii=False, indent=2)
        if len(formatted) > 2500:
            formatted = formatted[:2500] + "\n...truncated..."
        return f"[{label}] {path}\n{formatted}"

    @staticmethod
    def _env_value(name: str) -> str:
        value = os.environ.get(name, "").strip()
        return value if value else "-"


class DesktopShell:
    def __init__(
        self,
        *,
        settings_store: SettingsStore,
        runtime_options: DesktopRuntimeOptions,
        app_settings: AppSettings | None = None,
        show_main_window: bool | None = None,
        tray_only: bool = False,
        skip_setup_wizard: bool = False,
    ) -> None:
        try:
            from PySide6.QtCore import QTimer
            from PySide6.QtGui import QAction, QIcon
            from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QStyle, QSystemTrayIcon
        except Exception as error:
            raise RuntimeError("Для desktop-режима установите PySide6: pip install PySide6") from error

        self.QApplication = QApplication
        self.QAction = QAction
        self.QMenu = QMenu
        self.QMessageBox = QMessageBox
        self.QStyle = QStyle
        self.QIcon = QIcon
        self.QSystemTrayIcon = QSystemTrayIcon
        self.QTimer = QTimer

        self.settings_store = settings_store
        if app_settings is not None:
            self.settings_store.save(app_settings)
            self.settings = app_settings
        else:
            self.settings = settings_store.load()
        self.runtime_options = replace(runtime_options, profile_name=self.settings.desktop.runtime_profile)
        self._show_main_window_override = show_main_window
        self._tray_only = tray_only
        self._skip_setup_wizard = skip_setup_wizard
        self.autostart_adapter = create_autostart_adapter(self.settings_store.settings.path)
        self.runtime = AssistantRuntimeController(settings_store=settings_store, options=self.runtime_options)
        self.hotkey_manager = GlobalHotkeyManager(self.settings.desktop.hotkey, self.manual_activate)
        self.current_state = "stopped"
        self.audit_trail: list[str] = []
        self._build_thread: threading.Thread | None = None
        self._last_build_result: BuildResult | None = None
        self.project_root = Path(__file__).resolve().parents[2]

        app = QApplication.instance() or QApplication(sys.argv)
        app.setQuitOnLastWindowClosed(False)
        self.app = app

        if not QSystemTrayIcon.isSystemTrayAvailable():
            raise RuntimeError("Системный tray/menu bar недоступен на этой системе.")

        runtime_icon_path = _runtime_icon_path()
        if runtime_icon_path is not None:
            icon = QIcon(str(runtime_icon_path))
        else:
            icon = app.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
        app.setWindowIcon(icon)
        tray = QSystemTrayIcon(icon, app)
        tray.setToolTip("LisaVoice")
        self.tray = tray

        menu = QMenu()
        self.status_action = QAction("Статус: остановлено", menu)
        self.status_action.setEnabled(False)
        menu.addAction(self.status_action)
        menu.addSeparator()
        self.show_window_action = QAction("Показать окно", menu)
        self.hide_window_action = QAction("Скрыть окно", menu)
        menu.addAction(self.show_window_action)
        menu.addAction(self.hide_window_action)
        menu.addSeparator()

        self.start_action = QAction("Запустить прослушивание", menu)
        self.stop_action = QAction("Остановить прослушивание", menu)
        self.manual_activate_action = QAction("Ручная активация (слушать команду)", menu)
        self.settings_action = QAction("Настройки", menu)
        self.diagnostics_action = QAction("Диагностика", menu)
        self.quit_action = QAction("Выход", menu)
        menu.addAction(self.start_action)
        menu.addAction(self.stop_action)
        menu.addAction(self.manual_activate_action)
        menu.addSeparator()
        menu.addAction(self.settings_action)
        menu.addAction(self.diagnostics_action)
        menu.addSeparator()
        menu.addAction(self.quit_action)
        tray.setContextMenu(menu)

        self.start_action.triggered.connect(self.start_listening)
        self.stop_action.triggered.connect(self.stop_listening)
        self.manual_activate_action.triggered.connect(self.manual_activate)
        self.settings_action.triggered.connect(self.open_settings)
        self.diagnostics_action.triggered.connect(self.show_diagnostics)
        self.quit_action.triggered.connect(self.quit_app)
        self.show_window_action.triggered.connect(self.show_main_window)
        self.hide_window_action.triggered.connect(self.hide_main_window)

        self.event_timer = QTimer()
        self.event_timer.setInterval(500)
        self.event_timer.timeout.connect(self._process_runtime_events)

        self.main_window = DesktopMainWindow(self)
        self.main_window.window.setWindowIcon(icon)
        self._update_menu_state()

    def _sync_runtime_options_from_settings(self) -> None:
        self.runtime_options = replace(self.runtime_options, profile_name=self.settings.desktop.runtime_profile)

    def run(self) -> int:
        self.tray.show()
        self.event_timer.start()
        hotkey_state = self.hotkey_manager.start()
        if self.settings.desktop.show_notifications and hotkey_state.message:
            self.tray.showMessage("LisaVoice", hotkey_state.message)

        if self.settings.desktop.show_setup_wizard_on_start and not self._skip_setup_wizard:
            wizard = SetupWizardDialog(
                parent=self.main_window.window,
                settings=self.settings_store.load(),
                autostart_supported=self.autostart_adapter.status().supported,
            )
            self.main_window._apply_ui_style()
            accepted = wizard.exec()
            if accepted == wizard.accepted_code and wizard.saved_settings is not None:
                self.apply_settings(wizard.saved_settings, show_notification=False)
                self.append_audit("setup wizard completed")

        if self.settings.desktop.start_listening_on_launch:
            self.start_listening()

        show_window = self.settings.desktop.open_main_window_on_start
        if self._show_main_window_override is not None:
            show_window = self._show_main_window_override
        if self._tray_only:
            show_window = False
        if show_window:
            self.main_window.show()
            self.main_window.refresh_all()

        return self.app.exec()

    def start_listening(self) -> None:
        self.settings = self.settings_store.load()
        started = self.runtime.start(self.settings)
        if started and self.settings.desktop.show_notifications:
            self.tray.showMessage("LisaVoice", "Прослушивание запущено.")
        self._update_menu_state()

    def toggle_listening(self) -> None:
        if self.runtime.is_running():
            self.stop_listening()
        else:
            self.manual_activate()

    def stop_listening(self) -> None:
        stopped = self.runtime.stop()
        if stopped and self.settings.desktop.show_notifications:
            self.tray.showMessage("LisaVoice", "Прослушивание остановлено.")
        self._update_menu_state()

    def manual_activate(self) -> None:
        if not self.runtime.is_running():
            self.start_listening()
        armed = self.runtime.arm_for_followup()
        if armed and self.settings.desktop.show_notifications:
            self.tray.showMessage("LisaVoice", "Жду команду.")
        self._update_menu_state()

    def show_main_window(self) -> None:
        self.main_window.show()
        self.main_window.refresh_all()

    def hide_main_window(self) -> None:
        self.main_window.hide()

    def open_settings(self) -> None:
        dialog = SettingsDialog(
            store=self.settings_store,
            settings=self.settings_store.load(),
            autostart_adapter=self.autostart_adapter,
        )
        accepted = dialog.exec()
        if accepted == dialog.accepted_code and dialog.saved_settings is not None:
            self.apply_settings(dialog.saved_settings, show_notification=True)

    def show_diagnostics(self) -> None:
        health = self.runtime.get_health()
        autostart = self.autostart_adapter.status()
        hotkey = self.hotkey_manager.status()
        profile = resolve_profile(self.settings.desktop.runtime_profile)
        log_tail = self._tail_log_events()
        payload = [
            f"Состояние: {self.main_window._human_runtime_state_short(str(health.get('state', 'stopped')))}",
            f"Режим работы: {_profile_label(profile.name)}",
            f"Движок распознавания: {self.runtime_options.effective_stt_engine()}",
            f"Whisper модель/устройство: {self.runtime_options.effective_whisper_model()}/{self.runtime_options.effective_whisper_device()}",
            f"Циклы: {health.get('loop_ticks', 0)}",
            f"Перезапуски: {health.get('restarted_loops', 0)}",
            f"Последняя ошибка: {health.get('last_error', '-')}",
            f"Автозапуск доступен/включён: {autostart.supported}/{autostart.enabled}",
            f"Горячая клавиша: {hotkey.message}",
            "",
            "Последние события:",
            *(log_tail or ["(пока нет событий)"]),
        ]
        self.QMessageBox.information(None, "Диагностика LisaVoice", "\n".join(payload))

    def append_audit(self, entry: str) -> None:
        self.audit_trail.append(entry)
        del self.audit_trail[:-120]

    def detect_artifact(self) -> Path | None:
        artifact = detect_desktop_artifact(project_root=self.project_root)
        if artifact is not None:
            return artifact
        if self._last_build_result is not None and self._last_build_result.artifact_path is not None:
            return self._last_build_result.artifact_path if self._last_build_result.artifact_path.exists() else None
        return None

    def detect_desktop_copy(self) -> Path | None:
        if self._last_build_result is not None and self._last_build_result.desktop_path is not None:
            if self._last_build_result.desktop_path.exists():
                return self._last_build_result.desktop_path
        artifact = self.detect_artifact()
        if artifact is None:
            return None
        desktop_candidate = Path.home() / "Desktop" / artifact.name
        return desktop_candidate if desktop_candidate.exists() else None

    def trigger_build(self, *, copy_to_desktop: bool = False) -> None:
        if self._build_thread is not None and self._build_thread.is_alive():
            if self.settings.desktop.show_notifications:
                self.tray.showMessage("LisaVoice", "Сборка уже выполняется.")
            return
        self.runtime.events.put(
            {
                "ts": time.time(),
                "type": "build_started",
                "level": "info",
                "message": "build_started",
                "payload": {"copy_to_desktop": copy_to_desktop},
            }
        )
        self.append_audit("build started")
        self._build_thread = threading.Thread(
            target=self._run_build_job,
            args=(copy_to_desktop,),
            name="lisa-build-runtime",
            daemon=True,
        )
        self._build_thread.start()

    def _run_build_job(self, copy_to_desktop: bool) -> None:
        result = build_desktop_artifact(
            project_root=self.project_root,
            copy_to_desktop=copy_to_desktop,
            python_bin=sys.executable,
        )
        self._last_build_result = result
        event_type = "build_completed" if result.ok else "build_failed"
        self.runtime.events.put(
            {
                "ts": time.time(),
                "type": event_type,
                "level": "info" if result.ok else "error",
                "message": result.message,
                "payload": {
                    "message": result.message,
                    "artifact_path": str(result.artifact_path) if result.artifact_path else "",
                    "desktop_path": str(result.desktop_path) if result.desktop_path else "",
                },
            }
        )
        self.append_audit(result.message)

    @staticmethod
    def _tail_log_events() -> list[str]:
        events_path = Path.home() / ".lisa_voice" / "logs" / "events.jsonl"
        if not events_path.exists():
            return []
        try:
            lines = events_path.read_text(encoding="utf-8").splitlines()[-10:]
        except OSError:
            return []
        result: list[str] = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                import json

                payload = json.loads(line)
            except Exception:
                continue
            event = str(payload.get("event", "")).strip()
            ts = str(payload.get("ts", "")).strip()
            if not event:
                continue
            result.append(f"{ts} {event}")
        return result

    def quit_app(self) -> None:
        self.main_window.persist_window_state()
        self.event_timer.stop()
        self.hotkey_manager.stop()
        self.runtime.stop()
        self.main_window.audio_level_monitor.stop()
        self.tray.hide()
        self.main_window.hide()
        self.app.quit()

    def apply_runtime_profile(self, profile_name: str) -> None:
        resolved = resolve_profile(profile_name)
        current = self.settings_store.load()
        if current.desktop.runtime_profile == resolved.name:
            if self.settings.desktop.show_notifications:
                self.tray.showMessage("LisaVoice", f"Режим уже активен: {_profile_label(resolved.name)}.")
            return
        updated = AppSettings(
            version=current.version,
            assistant_identity=current.assistant_identity,
            audio=current.audio,
            dialog=current.dialog,
            wake=current.wake,
            security=current.security,
            diagnostics=current.diagnostics,
            desktop=replace(current.desktop, runtime_profile=resolved.name),
        )
        self.apply_settings(updated, show_notification=True)
        self.append_audit(f"profile switched -> {resolved.name}")

    def apply_settings(self, app_settings: AppSettings, *, show_notification: bool = False) -> None:
        was_running = self.runtime.is_running()
        self.settings_store.save(app_settings)
        self.settings = app_settings
        self._sync_runtime_options_from_settings()

        self.hotkey_manager.stop()
        self.hotkey_manager = GlobalHotkeyManager(self.settings.desktop.hotkey, self.manual_activate)
        self.hotkey_manager.start()

        if self.autostart_adapter.status().supported:
            if self.settings.desktop.autostart_enabled:
                self.autostart_adapter.enable()
            else:
                self.autostart_adapter.disable()

        if was_running:
            self.runtime.stop()
            self.runtime.start(self.settings)

        self.main_window._apply_ui_style()
        self.main_window.refresh_all()
        if show_notification and self.settings.desktop.show_notifications:
            self.tray.showMessage("LisaVoice", "Настройки сохранены.")
        self._update_menu_state()

    def set_last_open_tab(self, tab_id: str) -> None:
        tab = tab_id.strip().lower()
        if tab not in DesktopMainWindow.TAB_IDS:
            return
        current = self.settings_store.load()
        if current.desktop.last_open_tab == tab:
            return
        updated = AppSettings(
            version=current.version,
            assistant_identity=current.assistant_identity,
            audio=current.audio,
            dialog=current.dialog,
            wake=current.wake,
            security=current.security,
            diagnostics=current.diagnostics,
            desktop=replace(current.desktop, last_open_tab=tab),
        )
        self.settings_store.save(updated)
        self.settings = updated

    def _update_menu_state(self) -> None:
        running = self.runtime.is_running()
        if running and self.current_state != "stopped":
            self.status_action.setText(f"Статус: {self.main_window._human_runtime_state_short(self.current_state)}")
        else:
            self.status_action.setText("Статус: слушает" if running else "Статус: выключено")
        self.start_action.setEnabled(not running)
        self.stop_action.setEnabled(running)
        self.manual_activate_action.setEnabled(True)
        self.show_window_action.setEnabled(not self.main_window.is_visible())
        self.hide_window_action.setEnabled(self.main_window.is_visible())
        self.main_window.refresh_dashboard()

    def _process_runtime_events(self) -> None:
        self.runtime.emit_health_snapshot()
        while True:
            try:
                event = self.runtime.events.get_nowait()
            except Empty:
                break
            level = str(event.get("level", "info"))
            message = str(event.get("message", ""))
            event_type = str(event.get("type", ""))
            payload = event.get("payload", {})
            if not isinstance(payload, dict):
                payload = {}

            self.main_window.handle_runtime_event(event)

            if level == "error":
                self.QMessageBox.critical(None, "LisaVoice Error", message or event_type)
                if self.settings.desktop.show_notifications:
                    self.tray.showMessage("LisaVoice Error", message or event_type)
            elif event_type == "runtime_state_changed":
                state = str(payload.get("state", message)).strip()
                if state:
                    self.current_state = state
                if self.settings.desktop.show_notifications and state in {"listening", "wake_detected"}:
                    self.tray.showMessage("LisaVoice", f"Состояние: {self.main_window._human_runtime_state_short(state)}")
            elif self.settings.desktop.show_notifications:
                if event_type == "assistant_started":
                    self.tray.showMessage("LisaVoice", "Ассистент включён и ждёт имя.")
                elif event_type == "assistant_stopped":
                    self.tray.showMessage("LisaVoice", "Ассистент остановлен.")
                elif event_type == "build_completed":
                    self.tray.showMessage("LisaVoice", "Сборка приложения завершена.")
            self._update_menu_state()


def run_desktop_shell(
    *,
    settings_store: SettingsStore,
    app_settings: AppSettings | None = None,
    model_path: Any | None = None,
    profile_name: str = "balanced",
    stt_engine_override: str | None = None,
    whisper_model_override: str | None = None,
    whisper_model_path: Any | None = None,
    whisper_device_override: str | None = None,
    whisper_vosk_threshold: float = 0.86,
    speaker_verification: bool = False,
    show_main_window: bool | None = None,
    tray_only: bool = False,
    skip_setup_wizard: bool = False,
) -> None:
    runtime_options = DesktopRuntimeOptions(
        model_path=model_path,
        profile_name=profile_name,
        stt_engine_override=stt_engine_override,
        whisper_model_override=whisper_model_override,
        whisper_model_path=whisper_model_path,
        whisper_device_override=whisper_device_override,
        whisper_vosk_threshold=whisper_vosk_threshold,
        speaker_verification=speaker_verification,
    )
    shell = DesktopShell(
        settings_store=settings_store,
        runtime_options=runtime_options,
        app_settings=app_settings,
        show_main_window=show_main_window,
        tray_only=tray_only,
        skip_setup_wizard=skip_setup_wizard,
    )
    exit_code = shell.run()
    if exit_code:
        raise SystemExit(exit_code)
