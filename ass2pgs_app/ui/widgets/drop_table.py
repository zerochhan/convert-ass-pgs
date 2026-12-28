"""Drag-and-drop compact QTableWidget matching SlateFrame UI."""

from __future__ import annotations

from pathlib import Path

from ass2pgs_app.ui.qt_compat import (
    QAbstractItemView,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QPainter,
    QTableWidget,
    QWidget,
    Qt,
    Signal,
)
from ass2pgs_app.ui.theme.styles import scaled_px


def _paint_empty_hint(widget: QTableWidget, text: str) -> None:
    """Draw centered, palette-aware dimmed hint text on an empty table viewport."""
    viewport = widget.viewport()
    painter = QPainter(viewport)
    color = widget.palette().placeholderText().color()
    painter.setPen(color)
    rect = viewport.rect().adjusted(16, 16, -16, -16)
    painter.drawText(
        rect,
        int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap),
        text,
    )
    painter.end()


def _extract_dropped_paths(event: QDropEvent) -> list[Path]:
    paths: list[Path] = []
    for url in event.mimeData().urls():
        local = url.toLocalFile()
        if local:
            paths.append(Path(local))
    return paths


class DropTableWidget(QTableWidget):
    """Compact alternating-row table accepting OS file/folder drops."""

    filesDropped = Signal(list)

    def __init__(
        self,
        rows: int = 0,
        cols: int = 0,
        parent: QWidget | None = None,
        selection_mode: QAbstractItemView.SelectionMode = QAbstractItemView.SelectionMode.ExtendedSelection,
    ) -> None:
        super().__init__(rows, cols, parent)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(selection_mode)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(scaled_px(23))
        self._empty_hint = ""

    def set_empty_hint(self, text: str) -> None:
        self._empty_hint = text
        self.viewport().update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        super().paintEvent(event)
        if self._empty_hint and self.rowCount() == 0:
            _paint_empty_hint(self, self._empty_hint)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # type: ignore[override]
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            paths = _extract_dropped_paths(event)
            if paths:
                self.filesDropped.emit(paths)
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()
                return
        super().dropEvent(event)
