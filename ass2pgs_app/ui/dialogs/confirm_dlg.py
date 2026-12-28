"""Pre-conversion confirmation dialog showing exact defaults & video-reference purpose."""

from __future__ import annotations

from html import escape as html_escape

from ass2pgs_app.ui.qt_compat import (
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
    Qt,
)


class ConfirmConversionDialog(QDialog):
    """Shows exact selected settings before starting; Enter proceeds immediately."""

    def __init__(self, summary: dict[str, str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Confirm Conversion Settings")
        self.resize(620, 380)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        header = QLabel(
            "Review the exact resolved settings below. Press <b>Enter</b> to start conversion "
            "or choose <b>Back to Edit</b> to adjust any option."
        )
        header.setWordWrap(True)
        root.addWidget(header)

        box = QGroupBox("Selected Settings Summary")
        form = QFormLayout(box)
        form.setSpacing(6)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)

        rows = [
            ("Files:", summary.get("files", "—")),
            ("Output:", summary.get("output", "—")),
            ("Resolution:", summary.get("resolution", "—")),
            ("Frame Rate:", summary.get("fps", "—")),
            ("Color Matrix:", summary.get("color_matrix", "—")),
            ("Video Ref:", summary.get("video_ref", "—")),
            ("Preset:", summary.get("preset", "—")),
            ("Fonts:", summary.get("fonts", "—")),
            ("Runtime:", summary.get("runtime", "—")),
        ]
        for label_text, value_text in rows:
            val_lbl = QLabel(value_text)
            val_lbl.setTextFormat(Qt.TextFormat.PlainText)
            val_lbl.setWordWrap(True)
            val_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(QLabel(f"<b>{html_escape(label_text)}</b>"), val_lbl)

        root.addWidget(box)

        purpose_lbl = QLabel(
            f"<b>Purpose of Reference Video:</b> {html_escape(summary.get('video_purpose', ''))}"
        )
        purpose_lbl.setObjectName("infoNoteBanner")
        purpose_lbl.setWordWrap(True)
        root.addWidget(purpose_lbl)

        root.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        self.back_btn = QPushButton("Back to Edit")
        self.back_btn.clicked.connect(self.reject)
        btn_row.addWidget(self.back_btn)

        self.start_btn = QPushButton("Start Conversion")
        self.start_btn.setObjectName("PrimaryActionBtn")
        self.start_btn.setDefault(True)
        self.start_btn.setAutoDefault(True)
        self.start_btn.clicked.connect(self.accept)
        btn_row.addWidget(self.start_btn)

        root.addLayout(btn_row)
        self.start_btn.setFocus()
