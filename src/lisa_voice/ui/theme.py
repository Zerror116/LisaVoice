from __future__ import annotations

import platform
import re
from typing import Any


ACCENT_PRESETS: dict[str, str] = {
    "cyan": "#00B7FF",
    "blue": "#3B82F6",
    "teal": "#14B8A6",
    "green": "#22C55E",
    "orange": "#FB923C",
    "pink": "#EC4899",
    "red": "#EF4444",
    "violet": "#8B5CF6",
}


def normalize_theme_mode(value: str | None) -> str:
    raw = (value or "").strip().lower()
    if raw in {"auto", "light", "dark"}:
        return raw
    return "auto"


def normalize_animation_level(value: str | None) -> str:
    raw = (value or "").strip().lower()
    if raw in {"off", "low", "medium", "high"}:
        return raw
    return "medium"


def normalize_density(value: str | None) -> str:
    raw = (value or "").strip().lower()
    if raw in {"compact", "comfortable"}:
        return raw
    return "comfortable"


def normalize_contrast_mode(value: str | None) -> str:
    raw = (value or "").strip().lower()
    if raw in {"normal", "high"}:
        return raw
    return "normal"


def normalize_startup_view(value: str | None) -> str:
    raw = (value or "").strip().lower()
    if raw in {"dashboard", "voice", "logs"}:
        return raw
    return "dashboard"


def resolve_accent_color(value: str | None) -> str:
    raw = (value or "").strip()
    if not raw:
        return ACCENT_PRESETS["cyan"]
    lowered = raw.lower()
    if lowered in ACCENT_PRESETS:
        return ACCENT_PRESETS[lowered]
    if re.fullmatch(r"#([0-9a-fA-F]{6})", raw):
        return raw.upper()
    return ACCENT_PRESETS["cyan"]


def _alpha_hex(hex_color: str, alpha: str) -> str:
    return f"{hex_color}{alpha}"


def animation_duration(level: str, *, base_ms: int = 180, reduce_motion: bool = False) -> int:
    if reduce_motion:
        return 0
    normalized = normalize_animation_level(level)
    if normalized == "off":
        return 0
    if normalized == "low":
        return max(80, int(base_ms * 0.7))
    if normalized == "high":
        return max(220, int(base_ms * 1.4))
    return base_ms


def _preferred_font_candidates(requested_family: str | None) -> list[str]:
    raw = (requested_family or "").strip()
    if raw and raw.lower() not in {"system-ui", "system", "auto"}:
        return [raw]
    system_name = platform.system()
    if system_name == "Darwin":
        return ["SF Pro Text", "SF Pro Display", "Helvetica Neue", "Arial"]
    if system_name == "Windows":
        return ["Segoe UI Variable", "Segoe UI", "Arial"]
    return ["Noto Sans", "DejaVu Sans", "Arial"]


def apply_app_font(app: Any, requested_family: str | None) -> str:
    try:
        from PySide6.QtGui import QFontDatabase
    except Exception:
        candidates = _preferred_font_candidates(requested_family)
        return candidates[0] if candidates else "Sans Serif"

    database = QFontDatabase()
    available = {family.lower(): family for family in database.families()}
    selected = "Sans Serif"
    for candidate in _preferred_font_candidates(requested_family):
        match = available.get(candidate.lower())
        if match:
            selected = match
            break
    font = app.font()
    font.setFamily(selected)
    app.setFont(font)
    return selected


def build_ui_stylesheet(
    *,
    resolved_theme: str,
    accent: str,
    density: str,
    contrast_mode: str = "normal",
    font_family: str = "Sans Serif",
) -> str:
    is_dark = resolved_theme == "dark"
    high_contrast = normalize_contrast_mode(contrast_mode) == "high"
    background = "#0A1017" if is_dark else "#EEF3F8"
    background_alt = "#111923" if is_dark else "#F8FBFD"
    surface = "#121A24" if is_dark else "#FFFFFF"
    surface_alt = "#1A2431" if is_dark else "#F4F8FB"
    surface_strong = "#202B39" if is_dark else "#E7EEF6"
    border = "#344154" if is_dark else "#CFD9E5"
    text_primary = "#F1F5F9" if is_dark else "#0F172A"
    text_secondary = "#B4C2D2" if is_dark else "#516074"
    muted = "#8EA0B5" if is_dark else "#6B7A90"
    danger = "#EF4444"
    success = "#16A34A"
    warning = "#F59E0B"
    focus_ring = _alpha_hex(accent, "80" if high_contrast else "66")
    density_compact = normalize_density(density) == "compact"
    control_h = "32px" if density_compact else "38px"
    control_pad = "6px 10px" if density_compact else "8px 12px"
    card_pad = "10px" if density_compact else "14px"
    control_radius = "10px" if density_compact else "12px"
    border_width = "2px" if high_contrast else "1px"

    return f"""
    QWidget {{
        color: {text_primary};
        font-size: 13px;
        font-family: "{font_family}";
    }}
    QMainWindow, QWidget#ControlRoot {{
        background: {background};
    }}
    QWidget#ControlRoot {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {background}, stop:1 {background_alt});
    }}
    QLabel[class="muted"] {{
        color: {muted};
    }}
    QLabel[class="heroTitle"] {{
        font-size: 24px;
        font-weight: 700;
    }}
    QLabel[class="heroSubtitle"] {{
        color: {text_secondary};
        font-size: 14px;
    }}
    QLabel[class="sectionTitle"] {{
        font-size: 16px;
        font-weight: 700;
    }}
    QLabel#MetricValue {{
        font-size: 16px;
        font-weight: 700;
    }}
    QLabel[class="statusBadge"] {{
        background: {surface_alt};
        color: {text_secondary};
        border: {border_width} solid {border};
        border-radius: 999px;
        padding: 4px 10px;
        font-weight: 600;
    }}
    QLabel[class="statusBadge"][severity="good"] {{
        color: {success};
        border-color: {_alpha_hex(success, "66")};
    }}
    QLabel[class="statusBadge"][severity="warn"] {{
        color: {warning};
        border-color: {_alpha_hex(warning, "66")};
    }}
    QLabel[class="statusBadge"][severity="error"] {{
        color: {danger};
        border-color: {_alpha_hex(danger, "66")};
    }}
    QWidget[class="card"], QWidget[class="heroCard"] {{
        background: {surface};
        border: {border_width} solid {border};
        border-radius: 16px;
    }}
    QWidget[class="heroCard"] {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {_alpha_hex(accent, "2A")}, stop:1 {surface});
    }}
    QWidget[class="metricCard"] {{
        background: {surface_alt};
        border: {border_width} solid {border};
        border-radius: 14px;
        padding: {card_pad};
    }}
    QWidget[class="commandBar"], QWidget[class="statusStrip"] {{
        background: {surface};
        border: {border_width} solid {border};
        border-radius: 16px;
        padding: 8px;
    }}
    QListWidget {{
        background: {surface};
        border: {border_width} solid {border};
        border-radius: 16px;
        padding: 6px;
        outline: none;
    }}
    QListWidget::item {{
        border-radius: 10px;
        padding: 9px 12px;
        margin: 2px;
    }}
    QListWidget::item:selected {{
        background: {_alpha_hex(accent, "29")};
        color: {text_primary};
        border: {border_width} solid {_alpha_hex(accent, "66")};
    }}
    QListWidget::item:hover {{
        background: {_alpha_hex(accent, "16")};
    }}
    QLineEdit, QComboBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit, QProgressBar {{
        background: {surface};
        border: {border_width} solid {border};
        border-radius: {control_radius};
        padding: {control_pad};
        selection-background-color: {_alpha_hex(accent, "66")};
    }}
    QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus, QListWidget:focus, QPlainTextEdit:focus, QTextEdit:focus {{
        border: {border_width} solid {accent};
        background: {surface};
    }}
    QProgressBar {{
        min-height: 18px;
        text-align: center;
        color: {text_primary};
        background: {surface_alt};
    }}
    QProgressBar::chunk {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {accent}, stop:1 {_alpha_hex(accent, "CC")});
        border-radius: 8px;
    }}
    QMenu {{
        background: {surface};
        color: {text_primary};
        border: {border_width} solid {border};
        padding: 4px;
    }}
    QMenu::item {{
        border-radius: 10px;
        padding: 8px 12px;
        margin: 2px;
    }}
    QMenu::item:selected {{
        background: {_alpha_hex(accent, "22")};
    }}
    QPushButton {{
        min-height: {control_h};
        border-radius: {control_radius};
        padding: {control_pad};
        border: {border_width} solid {border};
        background: {surface};
    }}
    QPushButton:hover {{
        border: {border_width} solid {_alpha_hex(accent, "90")};
        background: {_alpha_hex(accent, "18")};
    }}
    QPushButton:pressed {{
        background: {_alpha_hex(accent, "30")};
    }}
    QPushButton:focus {{
        border: {border_width} solid {accent};
        outline: none;
    }}
    QPushButton[class="primary"] {{
        background: {accent};
        border: {border_width} solid {accent};
        color: #FFFFFF;
        font-weight: 700;
    }}
    QPushButton[class="primary"]:hover {{
        background: {_alpha_hex(accent, "E6")};
    }}
    QPushButton[class="powerToggle"] {{
        min-height: 48px;
        min-width: 240px;
        border-radius: 16px;
        padding: 12px 18px;
        font-size: 15px;
        font-weight: 800;
        color: #FFFFFF;
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {accent}, stop:1 {_alpha_hex(accent, "E6")});
        border: {border_width} solid {_alpha_hex(accent, "B8")};
    }}
    QPushButton[class="powerToggle"]:hover {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {_alpha_hex(accent, "F2")}, stop:1 {accent});
        border: {border_width} solid {accent};
    }}
    QPushButton[class="powerToggle"][active="true"] {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {_alpha_hex(danger, "DD")}, stop:1 {danger});
        border: {border_width} solid {_alpha_hex(danger, "CC")};
    }}
    QPushButton[class="powerToggle"][active="true"]:hover {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {_alpha_hex(danger, "F0")}, stop:1 {_alpha_hex(danger, "DD")});
        border: {border_width} solid {danger};
    }}
    QPushButton[class="secondary"] {{
        background: {surface};
        border: {border_width} solid {_alpha_hex(accent, "88")};
        color: {text_primary};
    }}
    QPushButton[class="ghost"] {{
        background: transparent;
        border: {border_width} solid transparent;
        color: {text_secondary};
    }}
    QPushButton[class="ghost"]:hover {{
        color: {text_primary};
        background: {_alpha_hex(accent, "18")};
        border: {border_width} solid {_alpha_hex(accent, "38")};
    }}
    QPushButton[class="danger"] {{
        background: {_alpha_hex(danger, "D9")};
        border: {border_width} solid {danger};
        color: #FFFFFF;
        font-weight: 700;
    }}
    QPushButton[class="danger"]:hover {{
        background: {_alpha_hex(danger, "EE")};
    }}
    QCheckBox {{
        spacing: 8px;
    }}
    QToolTip {{
        color: {text_primary};
        background: {surface};
        border: {border_width} solid {border};
        padding: 8px;
        border-radius: 8px;
    }}
    QWizard {{
        background: {background_alt};
    }}
    QWizard QWidget {{
        background: transparent;
    }}
    """
