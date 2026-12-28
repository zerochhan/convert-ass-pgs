"""Compact Folder/File path selector bar matching SlateFrame UI.

Layout:
    `[Label:] [DropLineEdit] [▾ Recents] [✕] [↻] [📁]`
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from ass2pgs_app.core.settings import SettingsStore
from ass2pgs_app.ui.qt_compat import (
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QStyle,
    QToolButton,
    QUrl,
    QWidget,
    Qt,
    Signal,
)


def clean_path_text(raw: str) -> str:
    """Strip quotes, decode file:// URIs (case-insensitive, first line), normalize & expand ~."""
    text = (raw or "").strip()
    if not text:
        return ""
    if "\n" in text or "\r" in text:
        text = next((line.strip() for line in text.splitlines() if line.strip()), "")
    if (text.startswith('"') and text.endswith('"')) or (text.startswith("'") and text.endswith("'")):
        text = text[1:-1].strip()
    if text.lower().startswith("file://"):
        local = QUrl(text).toLocalFile()
        if local:
            text = local
    return os.path.normpath(str(Path(text).expanduser()))


class DropLineEdit(QLineEdit):
    """Compact path QLineEdit supporting OS drag-and-drop."""

    pathDropped = Signal(str)

    def __init__(self, placeholder: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # type: ignore[override]
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if urls:
            local = urls[0].toLocalFile()
            if local:
                cleaned = clean_path_text(local)
                self.setText(cleaned)
                self.pathDropped.emit(cleaned)
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()
                return
        if event.mimeData().hasText():
            cleaned = clean_path_text(event.mimeData().text())
            if cleaned:
                self.setText(cleaned)
                self.pathDropped.emit(cleaned)
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()
                return
        super().dropEvent(event)


class FolderPickerBar(QWidget):
    """Single-row folder or file selector with optional Recents menu, Clear, Refresh, Browse."""

    pathChanged = Signal(str)
    refreshRequested = Signal()

    def __init__(
        self,
        label_text: str = "",
        placeholder: str = "",
        select_file: bool = False,
        allow_file_or_dir: bool = False,
        file_filter: str = "All Files (*)",
        show_clear: bool = True,
        show_refresh: bool = False,
        store: Optional[SettingsStore] = None,
        store_role: str = "general",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._select_file = select_file
        self._allow_file_or_dir = allow_file_or_dir
        self._file_filter = file_filter
        self._store = store
        self._store_role = store_role
        self._last_emitted: str = ""

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.label: Optional[QLabel] = None
        if label_text:
            self.label = QLabel(label_text)
            layout.addWidget(self.label)

        self.line_edit = DropLineEdit(placeholder=placeholder)
        self.line_edit.editingFinished.connect(self._emit_current_path)
        self.line_edit.pathDropped.connect(self._on_dropped_path)
        layout.addWidget(self.line_edit, 1)

        style = self.style()

        self.recent_btn: Optional[QToolButton] = None
        if store is not None:
            self.recent_btn = QToolButton()
            self.recent_btn.setText("▾")
            self.recent_btn.setToolTip("Recent & pinned folders")
            self.recent_btn.clicked.connect(self._open_recent_menu)
            layout.addWidget(self.recent_btn)

        if show_clear:
            self.clear_btn = QToolButton()
            self.clear_btn.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_DialogCloseButton))
            self.clear_btn.setToolTip("Clear path")
            self.clear_btn.clicked.connect(self.clear_path)
            layout.addWidget(self.clear_btn)

        if show_refresh:
            self.refresh_btn = QToolButton()
            self.refresh_btn.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_BrowserReload))
            self.refresh_btn.setToolTip("Reload")
            self.refresh_btn.clicked.connect(self.refreshRequested.emit)
            layout.addWidget(self.refresh_btn)

        self.browse_btn = QToolButton()
        self.browse_btn.setIcon(style.standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon))
        self.browse_btn.setToolTip("Browse")
        self.browse_btn.clicked.connect(self._browse)
        layout.addWidget(self.browse_btn)

    def path_text(self) -> str:
        return clean_path_text(self.line_edit.text())

    def path_obj(self) -> Optional[Path]:
        txt = self.path_text()
        return Path(txt) if txt else None

    def set_path(self, value: Path | str, emit: bool = False) -> None:
        norm = clean_path_text(str(value)) if value else ""
        self.line_edit.setText(norm)
        self._last_emitted = norm
        if emit:
            self.pathChanged.emit(norm)

    def set_enabled_all(self, enabled: bool) -> None:
        self.line_edit.setEnabled(enabled)
        self.browse_btn.setEnabled(enabled)
        if self.recent_btn is not None:
            self.recent_btn.setEnabled(enabled)
        if hasattr(self, "clear_btn"):
            self.clear_btn.setEnabled(enabled)
        if hasattr(self, "refresh_btn"):
            self.refresh_btn.setEnabled(enabled)

    def clear_path(self) -> None:
        self.line_edit.clear()
        self._last_emitted = ""
        self.pathChanged.emit("")

    def _emit_current_path(self) -> None:
        txt = self.path_text()
        if txt == self._last_emitted:
            return
        self._last_emitted = txt
        if self._store is not None and txt and Path(txt).exists():
            self._store.remember(self._store_role, txt)
        self.pathChanged.emit(txt)

    def _on_dropped_path(self, local: str) -> None:
        cleaned = clean_path_text(local)
        self.line_edit.setText(cleaned)
        self._last_emitted = cleaned
        if self._store is not None and cleaned and Path(cleaned).exists():
            self._store.remember(self._store_role, cleaned)
        self.pathChanged.emit(cleaned)

    def _open_recent_menu(self) -> None:
        if self._store is None or self.recent_btn is None:
            return
        menu = QMenu(self)
        pinned = self._store.pinned()
        recents = [p for p in self._store.recent(self._store_role) if p not in pinned]

        for p in pinned:
            act = menu.addAction(f"★  {p}")
            act.triggered.connect(lambda _c=False, folder=p: self._pick_recent(folder))
        if pinned and recents:
            menu.addSeparator()
        for p in recents:
            act = menu.addAction(p)
            act.triggered.connect(lambda _c=False, folder=p: self._pick_recent(folder))
        if not pinned and not recents:
            empty_act = menu.addAction("No recent folders yet")
            empty_act.setEnabled(False)
        else:
            last = self._store.recent(self._store_role)
            if last:
                menu.addSeparator()
                is_pin = self._store.is_pinned(last[0])
                lbl = f"Unpin '{Path(last[0]).name}'" if is_pin else f"Pin '{Path(last[0]).name}'"
                pin_act = menu.addAction(lbl)
                pin_act.triggered.connect(lambda _c=False, folder=last[0]: self._store.toggle_pin(folder))

        menu.exec(self.recent_btn.mapToGlobal(self.recent_btn.rect().bottomLeft()))

    def _pick_recent(self, folder: str) -> None:
        norm = clean_path_text(folder)
        if self._store is not None:
            self._store.remember(self._store_role, norm)
        if self._select_file:
            chosen, _ = QFileDialog.getOpenFileName(self, "Select File", norm, self._file_filter)
            if chosen:
                cn = clean_path_text(chosen)
                self.set_path(cn, emit=True)
        else:
            self.set_path(norm, emit=True)

    def _browse(self) -> None:
        cur = self.path_text()
        if cur:
            p_cur = Path(cur)
            start_dir = str(p_cur.parent if p_cur.is_file() else p_cur)
        elif self._store is not None:
            start_dir = self._store.last_dir(self._store_role)
        else:
            start_dir = str(Path.home())

        chosen = ""
        if self._allow_file_or_dir:
            menu = QMenu(self)
            act_file = menu.addAction("Select Video File…")
            act_dir = menu.addAction("Select Folder…")
            picked = menu.exec(self.browse_btn.mapToGlobal(self.browse_btn.rect().bottomLeft()))
            if picked is act_file:
                chosen, _ = QFileDialog.getOpenFileName(self, "Select Reference Video", start_dir, self._file_filter)
            elif picked is act_dir:
                chosen = QFileDialog.getExistingDirectory(self, "Select Reference Video Folder", start_dir)
        elif self._select_file:
            chosen, _ = QFileDialog.getOpenFileName(self, "Select File", start_dir, self._file_filter)
        else:
            chosen = QFileDialog.getExistingDirectory(self, "Select Folder", start_dir)

        if chosen:
            norm = clean_path_text(chosen)
            if self._store is not None:
                self._store.remember(self._store_role, norm)
            self.set_path(norm, emit=True)
