from __future__ import annotations

from dataclasses import dataclass
import platform
from typing import Any, Callable, Sequence

from lisa_voice.audio import AudioDeviceManager
from lisa_voice.settings import (
    AppSettings,
    AssistantIdentitySettings,
    AudioRuntimeSettings,
    DesktopRuntimeSettings,
    DialogRuntimeSettings,
    SecurityRuntimeSettings,
    WakeEngineRuntimeSettings,
)
from lisa_voice.ui.theme import ACCENT_PRESETS, normalize_theme_mode


def _profile_label(value: str) -> str:
    mapping = {
        "fast": "Быстро",
        "balanced": "Стандартно",
        "quality": "Максимум качества",
        "server": "Для сервера",
    }
    return mapping.get(value, value)


@dataclass(frozen=True)
class PaletteCommand:
    title: str
    handler: Callable[[], None]
    subtitle: str = ""
    pinned: bool = False


class CommandPaletteDialog:
    def __init__(
        self,
        parent: Any,
        commands: Sequence[PaletteCommand | tuple[str, Callable[[], None]]],
        *,
        initial_query: str = "",
        recent_titles: Sequence[str] | None = None,
    ) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout

        self._Qt = Qt
        self._QDialog = QDialog
        self._QListWidgetItem = QListWidgetItem
        self._commands = [self._normalize_command(item) for item in commands]
        self._recent_titles = [item.strip() for item in (recent_titles or []) if item.strip()]
        self._filtered: list[PaletteCommand] = list(self._commands)
        self._selected: PaletteCommand | None = None
        self.selected_title = ""

        dialog = QDialog(parent)
        dialog.setWindowTitle("Быстрый поиск")
        dialog.setModal(True)
        dialog.setMinimumWidth(640)
        dialog.setMinimumHeight(420)
        dialog.setObjectName("CommandPalette")
        self.dialog = dialog

        root = QVBoxLayout(dialog)
        label = QLabel("Быстрые действия и переходы")
        label.setProperty("class", "sectionTitle")
        subtitle = QLabel("Ctrl/Cmd+K, поиск по действию, вкладке, диагностике или сборке")
        subtitle.setProperty("class", "muted")
        root.addWidget(label)
        root.addWidget(subtitle)

        self.search = QLineEdit(initial_query)
        self.search.setPlaceholderText("например: настройки, голос, журнал, сборка...")
        root.addWidget(self.search)

        self.list = QListWidget()
        root.addWidget(self.list, 1)

        row = QHBoxLayout()
        self.cancel_button = QPushButton("Закрыть")
        self.cancel_button.setProperty("class", "ghost")
        self.run_button = QPushButton("Выполнить")
        self.run_button.setProperty("class", "primary")
        row.addStretch(1)
        row.addWidget(self.cancel_button)
        row.addWidget(self.run_button)
        root.addLayout(row)

        self.search.textChanged.connect(self._refilter)
        self.search.returnPressed.connect(self._run_current)
        self.list.itemDoubleClicked.connect(lambda _item: self._run_current())
        self.cancel_button.clicked.connect(dialog.reject)
        self.run_button.clicked.connect(self._run_current)

        self._refilter(self.search.text())
        self.search.selectAll()
        self.search.setFocus(self._Qt.FocusReason.ActiveWindowFocusReason)

    @staticmethod
    def _normalize_command(item: PaletteCommand | tuple[str, Callable[[], None]]) -> PaletteCommand:
        if isinstance(item, PaletteCommand):
            return item
        title, handler = item
        return PaletteCommand(title=title, handler=handler)

    def exec(self) -> int:
        return self.dialog.exec()

    def run_selected(self) -> None:
        if self._selected is not None:
            self.selected_title = self._selected.title
            self._selected.handler()

    def _refilter(self, query: str) -> None:
        normalized = query.strip().lower()
        if normalized:
            scored: list[tuple[int, PaletteCommand]] = []
            for command in self._commands:
                score = self._score(command, normalized)
                if score <= 0:
                    continue
                scored.append((score, command))
            scored.sort(key=lambda item: (-item[0], item[1].title.lower()))
            self._filtered = [command for _score, command in scored]
        else:
            recent_map = {title: index for index, title in enumerate(self._recent_titles)}

            def _default_key(command: PaletteCommand) -> tuple[int, int, str]:
                recent_index = recent_map.get(command.title, 10_000)
                return (
                    0 if command.pinned else 1,
                    recent_index,
                    command.title.lower(),
                )

            self._filtered = sorted(self._commands, key=_default_key)

        self.list.clear()
        for command in self._filtered:
            text = command.title
            if command.subtitle:
                text += f"  ·  {command.subtitle}"
            item = self._QListWidgetItem(text)
            item.setToolTip(command.subtitle or command.title)
            if command.pinned:
                item.setText(f"★ {text}")
            self.list.addItem(item)
        if self.list.count() > 0:
            self.list.setCurrentRow(0)

    @staticmethod
    def _score(command: PaletteCommand, query: str) -> int:
        title = command.title.lower()
        subtitle = command.subtitle.lower()
        haystack = f"{title} {subtitle}"
        if title == query:
            return 400
        if title.startswith(query):
            return 320
        if query in title:
            return 260
        if query in haystack:
            return 220
        parts = [part for part in query.split() if part]
        if parts and all(part in haystack for part in parts):
            return 160 + max(0, 30 - len(title))
        return 0

    def _run_current(self) -> None:
        row = self.list.currentRow()
        if row < 0 or row >= len(self._filtered):
            return
        self._selected = self._filtered[row]
        self.dialog.accept()


class SetupWizardDialog:
    def __init__(
        self,
        *,
        parent: Any,
        settings: AppSettings,
        autostart_supported: bool,
    ) -> None:
        from PySide6.QtWidgets import (
            QCheckBox,
            QComboBox,
            QDoubleSpinBox,
            QFormLayout,
            QLabel,
            QLineEdit,
            QVBoxLayout,
            QWizard,
            QWizardPage,
        )

        self._QWizard = QWizard
        self.saved_settings: AppSettings | None = None
        self.accepted_code = QWizard.DialogCode.Accepted
        self._settings = settings
        self._autostart_supported = autostart_supported

        wizard = QWizard(parent)
        wizard.setWindowTitle("Быстрая настройка LisaVoice")
        wizard.setWizardStyle(QWizard.WizardStyle.ModernStyle)
        wizard.setMinimumSize(760, 520)
        wizard.setOption(QWizard.WizardOption.NoBackButtonOnStartPage, True)
        wizard.setOption(QWizard.WizardOption.HaveHelpButton, False)
        self.dialog = wizard

        welcome_page = QWizardPage()
        welcome_page.setTitle("Добро пожаловать в LisaVoice")
        welcome_page.setSubTitle("Пара простых шагов перед первым запуском.")
        welcome_layout = QVBoxLayout(welcome_page)
        hero = QLabel("Локальный голосовой помощник для вашего компьютера")
        hero.setProperty("class", "heroTitle")
        copy = QLabel(
            "Мастер поможет выбрать микрофон, имя для отклика, внешний вид и базовые параметры. "
            "После этого приложение будет готово к работе."
        )
        copy.setWordWrap(True)
        copy.setProperty("class", "heroSubtitle")
        permissions = QLabel(self._permissions_copy())
        permissions.setWordWrap(True)
        permissions.setProperty("class", "muted")
        welcome_layout.addWidget(hero)
        welcome_layout.addWidget(copy)
        welcome_layout.addSpacing(8)
        welcome_layout.addWidget(permissions)
        welcome_layout.addStretch(1)

        audio_page = QWizardPage()
        audio_page.setTitle("Звук и горячая клавиша")
        audio_page.setSubTitle("Выберите микрофон, динамики и способ ручного запуска.")
        audio_layout = QFormLayout(audio_page)
        self.input_devices = QComboBox()
        self.output_devices = QComboBox()
        self.hotkey = QLineEdit(settings.desktop.hotkey)
        self.autostart_enabled = QCheckBox("Запускать вместе с системой")
        self.autostart_enabled.setEnabled(autostart_supported)
        self.autostart_enabled.setChecked(settings.desktop.autostart_enabled if autostart_supported else False)
        self._populate_device_combo(self.input_devices, is_input=True, selected_id=settings.audio.input_device_id)
        self._populate_device_combo(self.output_devices, is_input=False, selected_id=settings.audio.output_device_id)
        audio_layout.addRow("Микрофон:", self.input_devices)
        audio_layout.addRow("Устройство вывода:", self.output_devices)
        audio_layout.addRow("Горячая клавиша:", self.hotkey)
        audio_layout.addRow("", self.autostart_enabled)

        wake_page = QWizardPage()
        wake_page.setTitle("Имя и общение")
        wake_page.setSubTitle("Настройте, как ассистент откликается и разговаривает.")
        wake_layout = QFormLayout(wake_page)
        self.display_name = QLineEdit(settings.assistant_identity.display_name)
        self.wake_mode = QComboBox()
        self.wake_mode.addItem("Оба имени (dual)", "dual")
        self.wake_mode.addItem("Только Энигма", "enigma_only")
        self.wake_mode.addItem("Только Лиса", "lisa_only")
        wake_mode_index = self.wake_mode.findData(settings.assistant_identity.active_wake_mode)
        if wake_mode_index >= 0:
            self.wake_mode.setCurrentIndex(wake_mode_index)
        self.wake_engine = QComboBox()
        self.wake_engine.addItem("Точный режим", "openwakeword")
        self.wake_engine.addItem("По распознаванию речи", "stt")
        wake_engine_index = self.wake_engine.findData(settings.wake.engine)
        if wake_engine_index >= 0:
            self.wake_engine.setCurrentIndex(wake_engine_index)
        self.runtime_profile = QComboBox()
        for key in ("fast", "balanced", "quality", "server"):
            self.runtime_profile.addItem(_profile_label(key), key)
        runtime_profile_index = self.runtime_profile.findData(settings.desktop.runtime_profile)
        if runtime_profile_index >= 0:
            self.runtime_profile.setCurrentIndex(runtime_profile_index)
        self.wake_threshold = QDoubleSpinBox()
        self.wake_threshold.setRange(0.05, 0.99)
        self.wake_threshold.setDecimals(2)
        self.wake_threshold.setSingleStep(0.01)
        self.wake_threshold.setValue(float(settings.wake.threshold))
        self.voice_enabled = QCheckBox("Озвучивать ответы")
        self.voice_enabled.setChecked(settings.dialog.voice_enabled)
        self.listening_cue = QCheckBox("Подавать сигнал готовности")
        self.listening_cue.setChecked(settings.dialog.listening_cue_enabled)
        self.barge_in = QCheckBox("Разрешить прерывать ответ голосом")
        self.barge_in.setChecked(settings.dialog.barge_in_enabled)
        wake_layout.addRow("Имя ассистента:", self.display_name)
        wake_layout.addRow("Режим работы:", self.runtime_profile)
        wake_layout.addRow("Какое имя использовать:", self.wake_mode)
        wake_layout.addRow("Способ отклика:", self.wake_engine)
        wake_layout.addRow("Чувствительность:", self.wake_threshold)
        wake_layout.addRow("", self.voice_enabled)
        wake_layout.addRow("", self.listening_cue)
        wake_layout.addRow("", self.barge_in)

        experience_page = QWizardPage()
        experience_page.setTitle("Интерфейс и продуктивность")
        experience_page.setSubTitle("Финальные настройки внешнего вида и поведения окна.")
        experience_layout = QFormLayout(experience_page)
        self.theme_mode = QComboBox()
        self.theme_mode.addItem("Как в системе", "auto")
        self.theme_mode.addItem("Светлая", "light")
        self.theme_mode.addItem("Тёмная", "dark")
        theme_index = self.theme_mode.findData(normalize_theme_mode(settings.desktop.theme_mode))
        if theme_index >= 0:
            self.theme_mode.setCurrentIndex(theme_index)
        self.accent_color = QComboBox()
        for name, hex_value in ACCENT_PRESETS.items():
            self.accent_color.addItem(f"{name} ({hex_value})", name)
        accent_index = self.accent_color.findData((settings.desktop.accent_color or "cyan").strip().lower())
        if accent_index < 0:
            accent_index = self.accent_color.findData("cyan")
        if accent_index >= 0:
            self.accent_color.setCurrentIndex(accent_index)
        self.show_live_mic_meter = QCheckBox("Показывать индикатор микрофона")
        self.show_live_mic_meter.setChecked(settings.desktop.show_live_mic_meter)
        self.show_recent_actions = QCheckBox("Показывать недавние действия в быстром поиске")
        self.show_recent_actions.setChecked(settings.desktop.show_recent_actions)
        self.build_to_desktop = QCheckBox("После сборки копировать приложение на рабочий стол")
        self.build_to_desktop.setChecked(settings.desktop.build_to_desktop)
        self.open_main_window_on_start = QCheckBox("Открывать главное окно при старте")
        self.open_main_window_on_start.setChecked(settings.desktop.open_main_window_on_start)
        experience_layout.addRow("Тема:", self.theme_mode)
        experience_layout.addRow("Акцентный цвет:", self.accent_color)
        experience_layout.addRow("", self.show_live_mic_meter)
        experience_layout.addRow("", self.show_recent_actions)
        experience_layout.addRow("", self.build_to_desktop)
        experience_layout.addRow("", self.open_main_window_on_start)

        wizard.addPage(welcome_page)
        wizard.addPage(audio_page)
        wizard.addPage(wake_page)
        wizard.addPage(experience_page)
        wizard.accepted.connect(self._on_accept)

    def exec(self) -> int:
        return self.dialog.exec()

    def _on_accept(self) -> None:
        current = self._settings
        input_device_id = self.input_devices.currentData()
        output_device_id = self.output_devices.currentData()
        self.saved_settings = AppSettings(
            version=current.version,
            assistant_identity=AssistantIdentitySettings(
                display_name=self.display_name.text().strip() or current.assistant_identity.display_name,
                wake_names=current.assistant_identity.wake_names,
                aliases=current.assistant_identity.aliases,
                pronunciation_variants=current.assistant_identity.pronunciation_variants,
                active_wake_mode=str(self.wake_mode.currentData() or current.assistant_identity.active_wake_mode),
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
                followup_timeout=current.dialog.followup_timeout,
                listening_cue_enabled=bool(self.listening_cue.isChecked()),
                voice_enabled=bool(self.voice_enabled.isChecked()),
                confirmation_timeout=current.dialog.confirmation_timeout,
                barge_in_enabled=bool(self.barge_in.isChecked()),
                dialog_session_timeout=current.dialog.dialog_session_timeout,
            ),
            wake=WakeEngineRuntimeSettings(
                engine=str(self.wake_engine.currentData() or current.wake.engine),
                model_dir=current.wake.model_dir,
                threshold=float(self.wake_threshold.value()),
                cooldown_ms=current.wake.cooldown_ms,
            ),
            security=SecurityRuntimeSettings(
                policy_profile=current.security.policy_profile,
                confirm_shell_commands=current.security.confirm_shell_commands,
                confirm_file_destructive=current.security.confirm_file_destructive,
                allow_network_sensitive_actions=current.security.allow_network_sensitive_actions,
            ),
            diagnostics=current.diagnostics,
                desktop=DesktopRuntimeSettings(
                    autostart_enabled=bool(self.autostart_enabled.isChecked()) if self._autostart_supported else False,
                    start_listening_on_launch=current.desktop.start_listening_on_launch,
                    show_notifications=current.desktop.show_notifications,
                    hotkey=self.hotkey.text().strip() or current.desktop.hotkey,
                    runtime_profile=str(self.runtime_profile.currentData() or current.desktop.runtime_profile),
                    status_indicator_enabled=current.desktop.status_indicator_enabled,
                    build_on_start=current.desktop.build_on_start,
                build_to_desktop=bool(self.build_to_desktop.isChecked()),
                open_main_window_on_start=bool(self.open_main_window_on_start.isChecked()),
                minimize_to_tray_on_close=current.desktop.minimize_to_tray_on_close,
                remember_window_state=current.desktop.remember_window_state,
                last_open_tab=current.desktop.last_open_tab,
                theme_mode=str(self.theme_mode.currentData() or current.desktop.theme_mode),
                accent_color=str(self.accent_color.currentData() or current.desktop.accent_color),
                animation_level=current.desktop.animation_level,
                reduce_motion=current.desktop.reduce_motion,
                ui_density=current.desktop.ui_density,
                show_command_palette_hint=current.desktop.show_command_palette_hint,
                contrast_mode=current.desktop.contrast_mode,
                startup_view=current.desktop.startup_view,
                show_setup_wizard_on_start=False,
                show_live_mic_meter=bool(self.show_live_mic_meter.isChecked()),
                show_recent_actions=bool(self.show_recent_actions.isChecked()),
                bundle_font_family=current.desktop.bundle_font_family,
            ),
        )

    @staticmethod
    def _populate_device_combo(combo, *, is_input: bool, selected_id: int | None) -> None:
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

    @staticmethod
    def _permissions_copy() -> str:
        system_name = platform.system()
        if system_name == "Darwin":
            return (
                "macOS: приложению могут понадобиться разрешения на микрофон, управление системой и автоматизацию. "
                "Если голос или горячая клавиша не работают, откройте System Settings -> Privacy & Security."
            )
        if system_name == "Windows":
            return (
                "Windows 11: проверьте доступ к микрофону и разрешения фонового запуска, "
                "если горячая клавиша или голосовой режим не работают как ожидается."
            )
        return "Проверьте доступ к микрофону и системные разрешения, если голосовой режим не запускается."
