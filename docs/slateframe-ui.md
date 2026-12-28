---
style_id: slateframe
title: SlateFrame UI — Dense Cross-Platform Qt 6 Fusion Design System
framework: qt6-fusion
bindings: [PySide6, PyQt6]
modes: [dark, light]
density: compact
target_resolutions: [1366x768, 1920x1080@100%, 1920x1080@125%, 2560x1440, 3840x2160]
origin: Classic dense desktop UI lineage from subsync (renamed SlateFrame UI)
status: active
---

# SlateFrame UI (`slateframe`)

Canonical Qt 6 Fusion desktop design system (formerly the classic `subsync` / `remux-fusion` style), named **SlateFrame UI** for cross-platform media utilities on Windows, Linux, and macOS. Inspired by MKVToolNix GUI ("The Darkness") in dark mode and MKV Muxing Batch GUI in light mode.

## Color Tokens (`QPalette`)

| Role | Dark (`"dark"`) | Light (`"light"`) | Usage |
|---|---|---|---|
| `Window` (`win`) | `#26292c` | `#f3f4f6` | Main window & panel backgrounds |
| `Base` (`base`) | `#181a1c` | `#ffffff` | Tables, lists, line edits, logs |
| `AlternateBase` (`alt`) | `#202326` | `#f8f9fb` | Alternating table rows & subtle bands |
| `WindowText` / `Text` (`text`) | `#e8eaed` | `#181a1c` | Primary foreground text |
| `Button` (`btn`) | `#31353a` | `#e5e7eb` | Unselected tabs, buttons, table headers |
| `Mid` (`mid`) | `#454a52` | `#c5c9d0` | Hairline borders & splitter handles |
| `Midlight` (`midlight`) | `#2b2f34` | `#e2e5ea` | Table gridlines |
| `Highlight` (`hi`) | `#1f5e8a` | `#2563eb` | Checked buttons, active selection, focus |
| `HighlightedText` (`hi_text`) | `#ffffff` | `#ffffff` | Text on `Highlight` surfaces |
| `Disabled Text` | `#767c85` | `#8b919a` | Disabled labels, inputs, buttons |
| `PlaceholderText` | `#868e99` | `#747b86` | Empty table viewport hints & placeholders |
| Progress Chunk | `#2980b9` | `#2980b9` | `QProgressBar::chunk` fill |

| `DangerBtn` hover | `#5a1d1d` bg / `#fca5a5` fg / `#c0392b` border | `#fee2e2` bg / `#b91c1c` fg / `#ef4444` border |
| `infoNoteBanner` | `#202428` bg / `#b8c1cc` fg / `#3f464e` border | `#eef2f7` bg / `#334155` fg / `#cbd5e1` border |

### Mode Accent Colors

| Mode Index | View | Dark Accent | Light Accent |
|---|---|---|---|
| `0` | Convert | `#1f5e8a` | `#2563eb` |
| `1` | Queue & Log | `#b45309` | `#b45309` |
| `2` | System & Setup | `#0f766e` | `#0f766e` |

### Source Badge Colors (`SOURCE_BADGE_COLORS`)

Crisp `12px` (DPI-scaled) bordered square icons (`#111111` 1px border, `Antialiasing = False`):
`("#2ecc71", "#3498db", "#e67e22", "#9b59b6", "#1abc9c", "#e74c3c", "#f1c40f", "#e84393")`

### Semantic Status Foreground Colors

| Status | Dark Mode | Light Mode |
|---|---|---|
| Ready | `#2ecc71` | `#15803d` |
| Queued | `#868e99` | `#64748b` |
| Filtering / Fonts / Analyzing | `#38bdf8` | `#0369a1` |
| Rendering / Encoding | `#f59e0b` | `#b45309` |
| Verifying / Writing | `#a78bfa` | `#6d28d9` |
| Done / Skipped | `#2ecc71` | `#15803d` |
| Cancelled | `#f39c12` | `#b45309` |
| Failed | `#ef4444` | `#b91c1c` |

## Geometry & Density Metrics (Base `100%` Scale)

- **Root workspace margins**: `6, 6, 6, 6` px; vertical spacing: `4` px.
- **Border radius**: `2px` everywhere (buttons, group boxes, inputs, progress bars); top mode tabs use `3px` top corners and flush `0px` bottom edge over `#WorkspacePane`.
- **Control min-height**: `22px` (`QPushButton`, `QToolButton`, `QLineEdit`, `QComboBox`, `QSpinBox`).
- **Table row height**: `23px` (`AlternatingRowColors(True)`, compact vertical header).
- **Progress bar**: `18px` height, centered text.
- **Splitter handle**: `3px`, colored `{mid}` (`{hi}` on hover).
- **Font**: System default Fusion font scaled proportionally by `ui_scale / 100.0` (never hardcode `font-family` or `font-size: NNpx` in QSS).

## Shell Blueprint

```text
QVBoxLayout (margins 6,6,6,6 | spacing 4)
├── Top Mode Bar (QHBoxLayout, spacing 4)
│   ├── Exclusive QButtonGroup: [Convert] [Queue & Log (N)] [System & Setup] (#ModeSwitchBtn)
│   ├── Stretch(1) + live status summary label
│   ├── [Start Conversion] (#PrimaryActionBtn)
│   ├── [◐] Dark/Light toggle (persisted)
│   └── [⚙ Options]
├── QFrame#WorkspacePane[activeMode="0|1|2"] -> QStackedWidget (stretch=1)
│   └── Multi-pane layouts use draggable QSplitter (NO nested QScrollArea around tables/splitters)
└── Bottom Persistent Progress Strip (QHBoxLayout, margins 2,2,2,0 | spacing 8)
    ├── "Total Progress:"
    ├── QProgressBar (stretch=1, 18px height)
    ├── [Cancel] (enabled during active jobs)
    └── "Completed : X/Y"
```

## HiDPI & Multi-Resolution Rules

1. Call `ass2pgs_app.ui.qt_compat.configure_hidpi_environment()` (`QT_ENABLE_HIGHDPI_SCALING=1` + `PassThrough` rounding) **before** creating `QApplication`.
2. Support live `ui_scale` (`90`, `100`, `110`, `125`) via `apply_theme(app, mode, scale_percent)`.
3. Clamp standalone window initial size (`1180×740`, min `920×600`) to `screen.availableGeometry()` (`<= 92% width × 90% height`).
4. Never call `setFixedWidth()` on text buttons.
5. Divide tables, panes, and logs with `QSplitter`, never nested `QScrollArea`s.
6. Custom `QPainter` code must read colors from `self.palette()` so Dark/Light switching updates immediately.
