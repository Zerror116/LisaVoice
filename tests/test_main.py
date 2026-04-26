from __future__ import annotations

from lisa_voice.__main__ import _build_effective_settings, build_parser
from lisa_voice.settings import AppSettings


def test_build_parser_supports_desktop_window_modes() -> None:
    parser = build_parser()
    args = parser.parse_args(
        [
            "--desktop-window",
            "--tray-only",
            "--headless",
            "--theme",
            "dark",
            "--accent-color",
            "#00B7FF",
            "--animation-level",
            "medium",
            "--reduce-motion",
            "--contrast-mode",
            "high",
            "--startup-view",
            "logs",
            "--skip-setup-wizard",
        ]
    )
    assert args.desktop_window is True
    assert args.tray_only is True
    assert args.headless is True
    assert args.theme == "dark"
    assert args.accent_color == "#00B7FF"
    assert args.animation_level == "medium"
    assert args.reduce_motion is True
    assert args.contrast_mode == "high"
    assert args.startup_view == "logs"
    assert args.skip_setup_wizard is True


def test_build_parser_still_supports_legacy_desktop_flag() -> None:
    parser = build_parser()
    args = parser.parse_args(["--desktop"])
    assert args.desktop is True


def test_build_effective_settings_applies_desktop_appearance_overrides() -> None:
    parser = build_parser()
    args = parser.parse_args(
        [
            "--profile",
            "quality",
            "--theme",
            "light",
            "--accent-color",
            "#33AAFF",
            "--animation-level",
            "high",
            "--reduce-motion",
            "--contrast-mode",
            "high",
            "--startup-view",
            "voice",
            "--skip-setup-wizard",
        ]
    )
    updated = _build_effective_settings(AppSettings(), args)
    assert updated.desktop.runtime_profile == "quality"
    assert updated.desktop.theme_mode == "light"
    assert updated.desktop.accent_color == "#33AAFF"
    assert updated.desktop.animation_level == "high"
    assert updated.desktop.reduce_motion is True
    assert updated.desktop.contrast_mode == "high"
    assert updated.desktop.startup_view == "voice"
    assert updated.desktop.show_setup_wizard_on_start is False
