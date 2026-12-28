"""Options dialog for SlateFrame UI (theme, UI scale, defaults, binary paths)."""

from __future__ import annotations

from typing import Any

from ass2pgs_app.core.paths import find_ass2bdnxml, find_ffprobe
from ass2pgs_app.core.settings import SettingsStore
from ass2pgs_app.ui.qt_compat import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from ass2pgs_app.ui.theme.styles import scaled_px


def _safe_int(val: Any, fallback: int) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return fallback


class OptionsDialog(QDialog):
    """Compact SlateFrame UI configuration dialog."""

    def __init__(self, store: SettingsStore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Options — SlateFrame UI")
        self.resize(scaled_px(520), scaled_px(390))
        self._store = store

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        # Appearance
        app_box = QGroupBox("Appearance (SlateFrame UI)")
        app_form = QFormLayout(app_box)
        app_form.setSpacing(6)

        self.theme_cb = QComboBox()
        self.theme_cb.addItem("Dark", "dark")
        self.theme_cb.addItem("Light", "light")
        t_idx = self.theme_cb.findData(str(store.get_setting("theme", "dark")).lower())
        if t_idx >= 0:
            self.theme_cb.setCurrentIndex(t_idx)
        app_form.addRow("Theme:", self.theme_cb)

        self.scale_cb = QComboBox()
        for pct in (90, 100, 110, 125):
            self.scale_cb.addItem(f"{pct}%", pct)
        cur_scale = _safe_int(store.get_setting("ui_scale", 100), 100)
        s_idx = self.scale_cb.findData(cur_scale)
        self.scale_cb.setCurrentIndex(s_idx if s_idx >= 0 else 1)
        app_form.addRow("UI Scale:", self.scale_cb)

        root.addWidget(app_box)

        # Conversion Defaults
        def_box = QGroupBox("Conversion Defaults")
        def_form = QFormLayout(def_box)
        def_form.setSpacing(6)

        self.preset_cb = QComboBox()
        self.preset_cb.addItem("compact — no karaoke, RLE compressed", "compact")
        self.preset_cb.addItem("quality — includes karaoke & all effects", "quality")
        p_idx = self.preset_cb.findData(str(store.get_setting("default_preset", "compact")))
        if p_idx >= 0:
            self.preset_cb.setCurrentIndex(p_idx)
        def_form.addRow("Default Preset:", self.preset_cb)

        self.threads_spin = QSpinBox()
        self.threads_spin.setRange(0, 10)
        self.threads_spin.setSpecialValueText("Auto (physical cores, max 10)")
        self.threads_spin.setValue(max(0, min(10, _safe_int(store.get_setting("threads", 0), 0))))
        def_form.addRow("SUPer Threads:", self.threads_spin)

        self.max_width_spin = QSpinBox()
        self.max_width_spin.setRange(720, 4096)
        self.max_width_spin.setSingleStep(160)
        self.max_width_spin.setSuffix(" px")
        self.max_width_spin.setValue(max(720, min(4096, _safe_int(store.get_setting("max_width", 1920), 1920))))
        def_form.addRow("Max Canvas Width:", self.max_width_spin)

        self.confirm_chk = QCheckBox("Show exact defaults confirmation dialog before starting conversion")
        self.confirm_chk.setChecked(bool(store.get_setting("confirm_before_start", True)))
        def_form.addRow("", self.confirm_chk)

        root.addWidget(def_box)

        # Binary overrides with live [✓]/[✗] badges
        bin_box = QGroupBox("Binary Overrides (Optional)")
        bin_form = QFormLayout(bin_box)
        bin_form.setSpacing(6)

        cur_a2b = str(store.get_setting("ass2bdnxml_bin", "") or "")
        self._a2b_label = QLabel()
        self.a2b_edit, a2b_row = self._make_bin_row(cur_a2b, "auto-detect", False)
        self.a2b_edit.textChanged.connect(self._update_bin_badges)
        bin_form.addRow(self._a2b_label, a2b_row)

        cur_fp = str(store.get_setting("ffprobe_bin", "") or "")
        self._fp_label = QLabel()
        self.fp_edit, fp_row = self._make_bin_row(cur_fp, "auto-detect", True)
        self.fp_edit.textChanged.connect(self._update_bin_badges)
        bin_form.addRow(self._fp_label, fp_row)
        self._update_bin_badges()

        root.addWidget(bin_box)
        root.addStretch(1)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

    def _update_bin_badges(self) -> None:
        a2b_found = find_ass2bdnxml(self.a2b_edit.text().strip() or None)
        self._a2b_label.setText(f"ass2bdnxml [{'✓' if a2b_found else '✗'}]:")
        self.a2b_edit.setPlaceholderText(str(a2b_found or "auto-detect"))

        fp_found = find_ffprobe(self.fp_edit.text().strip() or None)
        self._fp_label.setText(f"ffprobe [{'✓' if fp_found else '✗'}]:")
        self.fp_edit.setPlaceholderText(str(fp_found or "auto-detect"))

    def _make_bin_row(self, value: str, placeholder: str, is_ffprobe: bool) -> tuple[QLineEdit, QHBoxLayout]:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        edit = QLineEdit(value)
        edit.setPlaceholderText(placeholder)
        browse = QToolButton()
        browse.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon))
        browse.setToolTip("Browse executable")
        browse.clicked.connect(lambda: self._pick_binary(edit, is_ffprobe))
        row.addWidget(edit, 1)
        row.addWidget(browse)
        return edit, row

    def _pick_binary(self, target_edit: QLineEdit, is_ffprobe: bool) -> None:
        title = "Select ffprobe Executable" if is_ffprobe else "Select ass2bdnxml Executable"
        chosen, _ = QFileDialog.getOpenFileName(self, title, target_edit.text() or "")
        if chosen:
            target_edit.setText(chosen)

    def values(self) -> dict[str, Any]:
        return {
            "theme": str(self.theme_cb.currentData() or "dark"),
            "ui_scale": int(self.scale_cb.currentData() or 100),
            "default_preset": str(self.preset_cb.currentData() or "compact"),
            "threads": int(self.threads_spin.value()),
            "max_width": int(self.max_width_spin.value()),
            "confirm_before_start": bool(self.confirm_chk.isChecked()),
            "ass2bdnxml_bin": self.a2b_edit.text().strip(),
            "ffprobe_bin": self.fp_edit.text().strip(),
        }
