from __future__ import annotations

from pathlib import Path

from lisa_voice.actions import OpenUrlAction
from lisa_voice.commands import CommandParser
from lisa_voice.settings import (
    AppSettings,
    AssistantIdentitySettings,
    SettingsStore,
    SettingsStoreSettings,
)


def test_identity_defaults_support_dual_wake_mode() -> None:
    identity = AssistantIdentitySettings()
    wake_words = identity.resolve_active_wake_words()
    assert "Энигма" in wake_words
    assert "Лиса" in wake_words


def test_identity_mode_switch_filters_wake_words() -> None:
    identity = AssistantIdentitySettings(
        wake_names=["Энигма", "Лиса"],
        aliases=["Enigma", "Lisa"],
        pronunciation_variants=["Енигма", "Лисá"],
        active_wake_mode="lisa_only",
    )
    wake_words = identity.resolve_active_wake_words()
    lowered = {item.lower() for item in wake_words}
    assert any("лиса" in item for item in lowered)
    assert "энигма" not in lowered


def test_settings_store_loads_and_saves_app_settings(tmp_path: Path) -> None:
    settings_path = tmp_path / "settings.json"
    store = SettingsStore(SettingsStoreSettings(path=settings_path))

    loaded = store.load()
    assert isinstance(loaded, AppSettings)
    assert settings_path.exists()

    updated = AppSettings(
        version=loaded.version,
        assistant_identity=AssistantIdentitySettings(
            display_name="Лиса",
            wake_names=["Лиса"],
            aliases=["Лиса", "Lisa"],
            pronunciation_variants=["Лиса", "Лисá"],
            active_wake_mode="lisa_only",
        ),
        audio=loaded.audio,
        dialog=loaded.dialog,
        desktop=loaded.desktop,
    )
    store.save(updated)
    loaded_again = store.load()
    assert loaded_again.assistant_identity.display_name == "Лиса"
    assert loaded_again.assistant_identity.active_wake_mode == "lisa_only"


def test_command_parser_with_custom_wake_name() -> None:
    parser = CommandParser(wake_words=["энигма", "лиса"])
    match = parser.parse("лиса открой ютуб")
    assert match.wake_word_detected is True
    assert match.action == OpenUrlAction(title="YouTube", url="https://www.youtube.com")


def test_desktop_window_settings_defaults_and_persistence(tmp_path: Path) -> None:
    settings_path = tmp_path / "settings.json"
    store = SettingsStore(SettingsStoreSettings(path=settings_path))

    loaded = store.load()
    assert loaded.desktop.open_main_window_on_start is True
    assert loaded.desktop.minimize_to_tray_on_close is True
    assert loaded.desktop.remember_window_state is True
    assert loaded.desktop.last_open_tab == "dashboard"
    assert loaded.desktop.runtime_profile == "balanced"
    assert loaded.desktop.theme_mode == "auto"
    assert loaded.desktop.accent_color == "cyan"
    assert loaded.desktop.animation_level == "medium"
    assert loaded.desktop.reduce_motion is False
    assert loaded.desktop.ui_density == "comfortable"
    assert loaded.desktop.show_command_palette_hint is True
    assert loaded.desktop.contrast_mode == "normal"
    assert loaded.desktop.startup_view == "dashboard"
    assert loaded.desktop.show_setup_wizard_on_start is True
    assert loaded.desktop.show_live_mic_meter is True
    assert loaded.desktop.show_recent_actions is True
    assert loaded.desktop.bundle_font_family == "system-ui"

    updated = AppSettings(
        version=loaded.version,
        assistant_identity=loaded.assistant_identity,
        audio=loaded.audio,
        dialog=loaded.dialog,
        wake=loaded.wake,
        security=loaded.security,
        diagnostics=loaded.diagnostics,
        desktop=loaded.desktop.__class__(
            autostart_enabled=loaded.desktop.autostart_enabled,
            start_listening_on_launch=loaded.desktop.start_listening_on_launch,
            show_notifications=loaded.desktop.show_notifications,
            hotkey=loaded.desktop.hotkey,
            runtime_profile="quality",
            status_indicator_enabled=loaded.desktop.status_indicator_enabled,
            build_on_start=loaded.desktop.build_on_start,
            build_to_desktop=loaded.desktop.build_to_desktop,
            open_main_window_on_start=False,
            minimize_to_tray_on_close=False,
            remember_window_state=False,
            last_open_tab="logs",
            theme_mode="dark",
            accent_color="#00B7FF",
            animation_level="low",
            reduce_motion=True,
            ui_density="compact",
            show_command_palette_hint=False,
            contrast_mode="high",
            startup_view="logs",
            show_setup_wizard_on_start=False,
            show_live_mic_meter=False,
            show_recent_actions=False,
            bundle_font_family="Segoe UI",
        ),
    )
    store.save(updated)
    loaded_again = store.load()
    assert loaded_again.desktop.open_main_window_on_start is False
    assert loaded_again.desktop.minimize_to_tray_on_close is False
    assert loaded_again.desktop.remember_window_state is False
    assert loaded_again.desktop.last_open_tab == "logs"
    assert loaded_again.desktop.runtime_profile == "quality"
    assert loaded_again.desktop.theme_mode == "dark"
    assert loaded_again.desktop.accent_color == "#00B7FF"
    assert loaded_again.desktop.animation_level == "low"
    assert loaded_again.desktop.reduce_motion is True
    assert loaded_again.desktop.ui_density == "compact"
    assert loaded_again.desktop.show_command_palette_hint is False
    assert loaded_again.desktop.contrast_mode == "high"
    assert loaded_again.desktop.startup_view == "logs"
    assert loaded_again.desktop.show_setup_wizard_on_start is False
    assert loaded_again.desktop.show_live_mic_meter is False
    assert loaded_again.desktop.show_recent_actions is False
    assert loaded_again.desktop.bundle_font_family == "Segoe UI"
