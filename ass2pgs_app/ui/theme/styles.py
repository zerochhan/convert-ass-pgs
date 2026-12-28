"""SlateFrame UI — dense Dark & Light Qt 6 Fusion theme engine.

Implements every token defined in `docs/slateframe-ui.md` (evolved from the
classic `subsync` dense desktop UI), with live UI Scale (90%–125%), fractional
HiDPI rounding (`PassThrough`), and high-contrast status colors for both modes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

from ass2pgs_app.ui.qt_compat import (
    QApplication,
    QColor,
    QFont,
    QGuiApplication,
    QIcon,
    QPainter,
    QPalette,
    QPixmap,
    Qt,
    QWidget,
)

UI_NAME = "SlateFrame UI"
UI_ID = "slateframe"

SOURCE_BADGE_COLORS: Tuple[str, ...] = (
    "#2ecc71",  # Green
    "#3498db",  # Blue
    "#e67e22",  # Orange
    "#9b59b6",  # Purple
    "#1abc9c",  # Teal
    "#e74c3c",  # Red
    "#f1c40f",  # Yellow
    "#e84393",  # Pink
)

MODE_ACCENTS_DARK: Dict[str, str] = {
    "0": "#1f5e8a",  # Convert (WCAG AA >= 4.5:1 with #ffffff)
    "1": "#b45309",  # Queue & Log
    "2": "#0f766e",  # System & Setup
}

MODE_ACCENTS_LIGHT: Dict[str, str] = {
    "0": "#2563eb",  # Convert
    "1": "#b45309",  # Queue & Log
    "2": "#0f766e",  # System & Setup
}

_STATUS_COLORS_DARK: Dict[str, str] = {
    "Ready": "#2ecc71",
    "Queued": "#868e99",
    "Filtering": "#38bdf8",
    "Fonts": "#38bdf8",
    "Analyzing": "#38bdf8",
    "Rendering": "#f59e0b",
    "Encoding": "#f59e0b",
    "Verifying": "#a78bfa",
    "Writing": "#a78bfa",
    "Done": "#2ecc71",
    "Skipped (empty)": "#2ecc71",
    "Cancelled": "#f39c12",
    "Failed": "#ef4444",
}

_STATUS_COLORS_LIGHT: Dict[str, str] = {
    "Ready": "#15803d",
    "Queued": "#64748b",
    "Filtering": "#0369a1",
    "Fonts": "#0369a1",
    "Analyzing": "#0369a1",
    "Rendering": "#b45309",
    "Encoding": "#b45309",
    "Verifying": "#6d28d9",
    "Writing": "#6d28d9",
    "Done": "#15803d",
    "Skipped (empty)": "#15803d",
    "Cancelled": "#b45309",
    "Failed": "#b91c1c",
}


@dataclass(frozen=True)
class ThemePalette:
    mode: str
    win: str
    base: str
    alt: str
    text: str
    btn: str
    mid: str
    midlight: str
    hi: str
    hi_text: str
    disabled_text: str
    placeholder: str
    progress_chunk: str = "#2980b9"


DARK_PALETTE = ThemePalette(
    mode="dark",
    win="#26292c",
    base="#181a1c",
    alt="#202326",
    text="#e8eaed",
    btn="#31353a",
    mid="#454a52",
    midlight="#2b2f34",
    hi="#1f5e8a",
    hi_text="#ffffff",
    disabled_text="#767c85",
    placeholder="#868e99",
)

LIGHT_PALETTE = ThemePalette(
    mode="light",
    win="#f3f4f6",
    base="#ffffff",
    alt="#f8f9fb",
    text="#181a1c",
    btn="#e5e7eb",
    mid="#c5c9d0",
    midlight="#e2e5ea",
    hi="#2563eb",
    hi_text="#ffffff",
    disabled_text="#8b919a",
    placeholder="#747b86",
)

_BASE_FONT_PT: float | None = None
_BASE_FONT_FAMILY: str | None = None
_CURRENT_MODE: str = "dark"
_CURRENT_SCALE: int = 100


def current_theme_mode() -> str:
    return _CURRENT_MODE


def current_ui_scale() -> int:
    return _CURRENT_SCALE


def scaled_px(base_px: int, scale_percent: int | None = None) -> int:
    pct = _CURRENT_SCALE if scale_percent is None else scale_percent
    factor = max(0.8, min(1.6, (pct or 100) / 100.0))
    return max(1, round(base_px * factor))


def get_palette_spec(mode: str = "dark") -> ThemePalette:
    return LIGHT_PALETTE if (mode or "dark").lower() == "light" else DARK_PALETTE


def status_color_for_theme(status: str, mode: str | None = None) -> str:
    m = (mode or _CURRENT_MODE).lower()
    table = _STATUS_COLORS_LIGHT if m == "light" else _STATUS_COLORS_DARK
    if status in table:
        return table[status]
    if status.startswith("Done"):
        return table["Done"]
    if status.startswith("Skipped"):
        return table["Skipped (empty)"]
    if status.startswith("Fail"):
        return table["Failed"]
    if status.startswith("Cancel"):
        return table["Cancelled"]
    return get_palette_spec(m).text


def make_color_square_icon(hex_color: str, size: int = 12) -> QIcon:
    """Render a crisp 2D bordered square swatch icon matching SlateFrame UI."""
    s = max(8, int(size))
    pix = QPixmap(s, s)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.fillRect(1, 1, s - 2, s - 2, QColor(hex_color))
    painter.setPen(QColor("#111111"))
    painter.drawRect(0, 0, s - 1, s - 1)
    painter.end()
    return QIcon(pix)


def source_badge_icon(index: int, size: int | None = None) -> QIcon:
    color = SOURCE_BADGE_COLORS[index % len(SOURCE_BADGE_COLORS)]
    return make_color_square_icon(color, size=size or scaled_px(12))


def _build_qss(pal: ThemePalette, scale_percent: int = 100) -> str:
    factor = max(0.8, min(1.6, (scale_percent or 100) / 100.0))
    ctrl_h = max(20, round(22 * factor))
    prog_h = max(16, round(18 * factor))
    splitter_w = max(3, round(3 * factor))
    pad_v = max(2, round(3 * factor))
    pad_h = max(6, round(9 * factor))
    tab_v = max(3, round(4 * factor))
    tab_h = max(8, round(12 * factor))

    if pal.mode == "light":
        danger_bg = "#fee2e2"
        danger_fg = "#b91c1c"
        danger_bd = "#ef4444"
        note_bg = "#eef2f7"
        note_bd = "#cbd5e1"
        note_fg = "#334155"
    else:
        danger_bg = "#5a1d1d"
        danger_fg = "#fca5a5"
        danger_bd = "#c0392b"
        note_bg = "#202428"
        note_bd = "#3f464e"
        note_fg = "#b8c1cc"

    mode_accents = MODE_ACCENTS_LIGHT if pal.mode == "light" else MODE_ACCENTS_DARK
    mode_btn_css = "\n".join(
        f"""QPushButton#ModeSwitchBtn[modeIndex="{idx}"]:checked {{
    background-color: {accent};
    color: {pal.hi_text};
    border-color: {accent};
    border-bottom: none;
    font-weight: 600;
}}"""
        for idx, accent in mode_accents.items()
    )
    pane_css = "\n".join(
        f"""QFrame#WorkspacePane[activeMode="{idx}"] {{
    background-color: {pal.win};
    border: 1px solid {accent};
    border-top: 2px solid {accent};
    border-radius: 0px;
}}"""
        for idx, accent in mode_accents.items()
    )

    return f"""
QGroupBox {{
    border: 1px solid {pal.mid};
    border-radius: 2px;
    margin-top: {max(7, round(8 * factor))}px;
    padding-top: {max(5, round(6 * factor))}px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 8px;
    padding: 0 4px;
}}
QTableView, QTableWidget, QTreeView, QTreeWidget, QListWidget {{
    background-color: {pal.base};
    alternate-background-color: {pal.alt};
    gridline-color: {pal.midlight};
    selection-background-color: {pal.hi};
    selection-color: {pal.hi_text};
    border: 1px solid {pal.mid};
}}
QPlainTextEdit {{
    background-color: {pal.base};
    color: {pal.text};
    border: 1px solid {pal.mid};
    border-radius: 2px;
}}
QHeaderView::section {{
    padding: {pad_v}px 6px;
    border: none;
    border-right: 1px solid {pal.mid};
    border-bottom: 1px solid {pal.mid};
    background: {pal.btn};
    color: {pal.text};
    font-weight: 600;
}}
QLineEdit, QSpinBox {{
    padding: 2px 5px;
    min-height: {ctrl_h}px;
    border-radius: 2px;
    background-color: {pal.base};
    color: {pal.text};
    border: 1px solid {pal.mid};
}}
QComboBox {{
    combobox-popup: 0;
    padding: 2px 6px;
    min-height: {ctrl_h}px;
    color: {pal.text};
    background-color: {pal.base};
    border: 1px solid {pal.mid};
    border-radius: 2px;
}}
QComboBox QAbstractItemView {{
    background-color: {pal.base};
    color: {pal.text};
    selection-background-color: {pal.hi};
    selection-color: {pal.hi_text};
    border: 1px solid {pal.mid};
    outline: 0;
    padding: 2px;
}}
QComboBox QAbstractItemView::item {{
    min-height: {ctrl_h}px;
    padding: 2px 6px;
    color: {pal.text};
}}
QComboBox QAbstractItemView::item:selected {{
    background-color: {pal.hi};
    color: {pal.hi_text};
}}
QMenu {{
    background-color: {pal.win};
    color: {pal.text};
    border: 1px solid {pal.mid};
    padding: 3px;
}}
QMenu::item {{
    padding: 4px 18px;
    color: {pal.text};
}}
QMenu::item:selected {{
    background-color: {pal.hi};
    color: {pal.hi_text};
}}
QMenu::separator {{
    height: 1px;
    background: {pal.mid};
    margin: 3px 6px;
}}
QPushButton, QToolButton {{
    background-color: {pal.btn};
    color: {pal.text};
    border: 1px solid {pal.mid};
    padding: {pad_v}px {pad_h}px;
    min-height: {ctrl_h}px;
    border-radius: 2px;
}}
QPushButton:hover, QToolButton:hover {{
    border-color: {pal.hi};
}}
QPushButton:pressed, QToolButton:pressed {{
    background-color: {pal.midlight};
}}
QPushButton:disabled, QToolButton:disabled {{
    color: {pal.disabled_text};
    border-color: {pal.midlight};
}}
QPushButton#ModeSwitchBtn {{
    padding: {tab_v}px {max(10, round(14 * factor))}px;
    border: 1px solid {pal.mid};
    border-bottom: none;
    border-top-left-radius: 3px;
    border-top-right-radius: 3px;
    border-bottom-left-radius: 0px;
    border-bottom-right-radius: 0px;
    background-color: {pal.btn};
    color: {pal.text};
}}
QPushButton#ModeSwitchBtn:checked {{
    background-color: {pal.hi};
    color: {pal.hi_text};
    border-color: {pal.hi};
    font-weight: 600;
}}
{mode_btn_css}
QFrame#WorkspacePane {{
    background-color: {pal.win};
    border: 1px solid {pal.mid};
    border-top: 2px solid {pal.hi};
    border-radius: 0px;
}}
{pane_css}
QPushButton#PrimaryActionBtn {{
    background-color: {pal.hi};
    color: {pal.hi_text};
    border: 1px solid {pal.hi};
    border-radius: 2px;
    font-weight: 600;
    padding: {pad_v}px {max(10, round(12 * factor))}px;
}}
QPushButton#PrimaryActionBtn:disabled {{
    background-color: {pal.btn};
    color: {pal.disabled_text};
    border-color: {pal.mid};
}}
QPushButton#FilterChipBtn {{
    padding: 2px {max(7, round(9 * factor))}px;
    min-height: {max(18, ctrl_h - 2)}px;
    border: 1px solid {pal.mid};
    border-radius: 2px;
    background-color: {pal.btn};
    color: {pal.text};
}}
QPushButton#FilterChipBtn:checked {{
    background-color: {pal.hi};
    color: {pal.hi_text};
    border-color: {pal.hi};
    font-weight: 600;
}}
QPushButton#DangerBtn:hover {{
    background-color: {danger_bg};
    border-color: {danger_bd};
    color: {danger_fg};
}}
QLabel#infoNoteBanner {{
    background-color: {note_bg};
    color: {note_fg};
    border: 1px solid {note_bd};
    border-radius: 2px;
    padding: 4px 7px;
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
QLabel#statusSummaryLabel {{
    color: {pal.text};
}}
QProgressBar {{
    border: 1px solid {pal.mid};
    border-radius: 2px;
    text-align: center;
    min-height: {prog_h}px;
    max-height: {prog_h}px;
    background-color: {pal.base};
    color: {pal.text};
}}
QProgressBar::chunk {{
    background-color: {pal.hi};
}}
QSplitter::handle {{
    background: {pal.mid};
}}
QSplitter::handle:hover {{
    background: {pal.hi};
}}
QSplitter::handle:horizontal {{
    width: {splitter_w}px;
}}
QSplitter::handle:vertical {{
    height: {splitter_w}px;
}}
QToolTip {{
    background-color: {pal.win};
    color: {pal.text};
    border: 1px solid {pal.mid};
    padding: 3px 6px;
}}
"""


def apply_theme(app: QApplication, mode: str = "dark", scale_percent: int = 100) -> ThemePalette:
    """Apply SlateFrame UI Dark or Light Fusion palette and proportional scale to `app`."""
    global _BASE_FONT_PT, _BASE_FONT_FAMILY, _CURRENT_MODE, _CURRENT_SCALE

    app.setStyle("Fusion")
    if _BASE_FONT_PT is None:
        cur = app.font()
        pt = cur.pointSizeF()
        if pt <= 0:
            px = cur.pixelSize()
            pt = (px * 0.75) if px > 0 else 9.5
        _BASE_FONT_PT = pt
        _BASE_FONT_FAMILY = cur.family()

    _CURRENT_MODE = "light" if (mode or "dark").lower() == "light" else "dark"
    _CURRENT_SCALE = max(80, min(160, int(scale_percent or 100)))
    factor = _CURRENT_SCALE / 100.0

    scaled_font = QFont(_BASE_FONT_FAMILY) if _BASE_FONT_FAMILY else QFont()
    scaled_font.setPointSizeF(_BASE_FONT_PT * factor)
    app.setFont(scaled_font)

    spec = get_palette_spec(_CURRENT_MODE)
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(spec.win))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(spec.text))
    pal.setColor(QPalette.ColorRole.Base, QColor(spec.base))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(spec.alt))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(spec.win))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(spec.text))
    pal.setColor(QPalette.ColorRole.Text, QColor(spec.text))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(spec.placeholder))
    pal.setColor(QPalette.ColorRole.Button, QColor(spec.btn))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(spec.text))
    pal.setColor(QPalette.ColorRole.Mid, QColor(spec.mid))
    pal.setColor(QPalette.ColorRole.Midlight, QColor(spec.midlight))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(spec.hi))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(spec.hi_text))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(spec.disabled_text))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(spec.disabled_text))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(spec.disabled_text))

    app.setPalette(pal)
    app.setStyleSheet(_build_qss(spec, scale_percent=_CURRENT_SCALE))
    return spec


def clamp_window_to_screen(
    window: QWidget,
    target_w: int = 1180,
    target_h: int = 740,
    min_w: int = 920,
    min_h: int = 600,
) -> tuple[int, int]:
    """Clamp window initial & minimum sizes to the active screen's availableGeometry()."""
    screen = window.screen() or QGuiApplication.primaryScreen()
    if screen is None:
        window.setMinimumSize(min_w, min_h)
        window.resize(target_w, target_h)
        return target_w, target_h
    avail = screen.availableGeometry()
    eff_min_w = min(min_w, max(640, avail.width() - 24))
    eff_min_h = min(min_h, max(440, avail.height() - 24))
    eff_w = max(eff_min_w, min(target_w, int(avail.width() * 0.92)))
    eff_h = max(eff_min_h, min(target_h, int(avail.height() * 0.90)))
    window.setMinimumSize(eff_min_w, eff_min_h)
    window.resize(eff_w, eff_h)
    return eff_w, eff_h
