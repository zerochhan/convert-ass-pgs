"""Embeddable SlateFrame UI root workspace widget for ASS2PGS.

Layout:
- Top Mode Bar: [Convert] [Queue & Log (N)] [System & Setup] ... [Summary] [Start Conversion] [◐] [⚙ Options]
- QFrame#WorkspacePane[activeMode="0|1|2"] -> QStackedWidget (draggable QSplitters)
- Bottom Persistent Strip: Total Progress: [======] [Cancel] Completed : X/Y
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import threading
import time
from html import escape as html_escape
from pathlib import Path
from typing import Optional

import ass2pgs
from ass2pgs_app.core.deps import inspect_dependencies, platform_install_instructions
from ass2pgs_app.core.paths import get_project_root
from ass2pgs_app.core.runner import (
    BatchJobItem,
    ConversionConfig,
    build_effective_summary,
    resolve_job_target,
    resolve_output_dir,
    run_single_job,
)
from ass2pgs_app.core.settings import SettingsStore
from ass2pgs_app.ui.dialogs.confirm_dlg import ConfirmConversionDialog
from ass2pgs_app.ui.dialogs.options_dlg import OptionsDialog, _safe_int
from ass2pgs_app.ui.qt_compat import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColor,
    QComboBox,
    QDesktopServices,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QThread,
    QUrl,
    QVBoxLayout,
    QWidget,
    Qt,
    Signal,
)
from ass2pgs_app.ui.theme.styles import (
    apply_theme,
    current_theme_mode,
    current_ui_scale,
    scaled_px,
    source_badge_icon,
    status_color_for_theme,
)
from ass2pgs_app.ui.widgets.drop_table import DropTableWidget
from ass2pgs_app.ui.widgets.folder_bar import FolderPickerBar

COL_ENABLED, COL_FILE, COL_CANVAS, COL_FPS, COL_BT, COL_STATUS = range(6)
QCOL_FILE, QCOL_CANVAS, QCOL_PROGRESS, QCOL_STATUS, QCOL_TIME, QCOL_SIZE = range(6)
DCOL_NAME, DCOL_REQ, DCOL_STATUS, DCOL_DETAIL = range(4)


def _tooltip_plain(text: str) -> str:
    """Format dynamic text as pre-wrapped safe HTML so Qt never misparses `<tags>`."""
    return f"<span style='white-space:pre-wrap'>{html_escape(text)}</span>"


class _StatusColorDelegate(QStyledItemDelegate):
    """Paints semantic status text with high contrast when selected vs unselected."""

    def paint(self, painter, option, index) -> None:  # type: ignore[override]
        opt = option
        is_selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        if is_selected:
            opt.palette.setColor(opt.palette.ColorRole.Text, opt.palette.highlightedText().color())
        else:
            key = index.data(Qt.ItemDataRole.UserRole) or index.data(Qt.ItemDataRole.DisplayRole) or ""
            color_key = {"ok": "Done", "warn": "Cancelled", "err": "Failed"}.get(str(key), str(key))
            opt.palette.setColor(opt.palette.ColorRole.Text, QColor(status_color_for_theme(color_key)))
        super().paint(painter, opt, index)


class ConversionWorker(QThread):
    """Runs checked `.ass` conversion jobs sequentially using immutable snapshots."""

    job_started = Signal(int)
    job_progress = Signal(int, float, str, str)  # idx, pct, status, info_label
    job_log = Signal(str)
    job_done = Signal(int, object, str, float, float, str)  # idx, out_sup, status, size_mb, elapsed, info_label
    job_failed = Signal(int, str, float)  # idx, error, elapsed
    job_cancelled = Signal(int, float)  # idx, elapsed
    all_done = Signal()

    def __init__(
        self,
        snapshots: list[tuple[int, Path, str]],
        config: ConversionConfig,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.snapshots = snapshots
        self.config = config
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def run(self) -> None:
        mkv_font_cache: dict[Path, Path] = {}
        try:
            with tempfile.TemporaryDirectory(prefix="ass2pgs_gui_fonts_") as shared_tmp:
                shared_root = Path(shared_tmp)
                for idx, ass_path, info_label in self.snapshots:
                    if self._cancel_event.is_set():
                        self.job_cancelled.emit(idx, 0.0)
                        continue
                    self.job_started.emit(idx)
                    t0 = time.monotonic()
                    snap_item = BatchJobItem(ass_path=ass_path, info_label=info_label)
                    try:
                        out_sup, final_status, size_mb, elapsed, final_info = run_single_job(
                            item=snap_item,
                            config=self.config,
                            mkv_font_cache=mkv_font_cache,
                            shared_temp_root=shared_root,
                            progress_cb=lambda pct, status, info, i=idx: self.job_progress.emit(i, pct, status, info),
                            log_cb=self.job_log.emit,
                            cancel_event=self._cancel_event,
                        )
                        self.job_done.emit(
                            idx,
                            out_sup,
                            final_status,
                            float(size_mb) if size_mb is not None else -1.0,
                            float(elapsed or (time.monotonic() - t0)),
                            final_info,
                        )
                    except ass2pgs.ConversionCancelledError:
                        self.job_log.emit(f"[{ass_path.name}] Cancelled by user.")
                        self.job_cancelled.emit(idx, time.monotonic() - t0)
                    except Exception as exc:
                        elapsed = time.monotonic() - t0
                        self.job_log.emit(f"[{ass_path.name}] ERROR: {exc}")
                        self.job_failed.emit(idx, str(exc), elapsed)
        except Exception as exc:
            self.job_log.emit(f"[worker] FATAL: {exc}")
        finally:
            self.all_done.emit()


class BuildRendererWorker(QThread):
    """Runs meson + ninja build of `ass2bdnxml` off the UI thread with cooperative cancel."""

    build_log = Signal(str)
    build_finished = Signal(bool, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cancel_event = threading.Event()
        self._active_proc: Optional[subprocess.Popen] = None
        self._proc_lock = threading.Lock()

    def cancel(self) -> None:
        self._cancel_event.set()
        with self._proc_lock:
            proc = self._active_proc
        ass2pgs._terminate_process(proc)

    def _run_cmd(self, cmd: list[str]) -> int:
        self.build_log.emit(f"$ {' '.join(cmd)}")
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            **ass2pgs._subprocess_kwargs(capture=True, new_group=True),
        )
        with self._proc_lock:
            self._active_proc = proc
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if self._cancel_event.is_set():
                    ass2pgs._terminate_process(proc)
                    break
                self.build_log.emit(line.rstrip())
            return proc.wait()
        finally:
            with self._proc_lock:
                self._active_proc = None
            if proc.poll() is None:
                ass2pgs._terminate_process(proc)

    def run(self) -> None:
        root = get_project_root()
        a2b_dir = root / "ass2bdnxml"
        builddir = a2b_dir / "builddir"
        if not (shutil.which("meson") and shutil.which("ninja")):
            self.build_finished.emit(False, "meson and/or ninja not found on PATH.")
            return
        if not a2b_dir.is_dir():
            self.build_finished.emit(False, f"Source folder missing: {a2b_dir}")
            return
        try:
            if builddir.exists():
                rc = self._run_cmd(["meson", "setup", "--reconfigure", str(builddir), str(a2b_dir)])
                if self._cancel_event.is_set():
                    self.build_finished.emit(False, "Build cancelled.")
                    return
                if rc != 0:
                    self.build_log.emit("[build] --reconfigure failed; retrying with --wipe (relocated builddir?)...")
                    rc = self._run_cmd(["meson", "setup", "--wipe", str(builddir), str(a2b_dir)])
            else:
                rc = self._run_cmd(["meson", "setup", str(builddir), str(a2b_dir)])
            if self._cancel_event.is_set():
                self.build_finished.emit(False, "Build cancelled.")
                return
            if rc != 0:
                self.build_finished.emit(False, f"meson setup failed (exit {rc}).")
                return
            rc = self._run_cmd(["ninja", "-C", str(builddir)])
            if self._cancel_event.is_set():
                self.build_finished.emit(False, "Build cancelled.")
                return
            if rc != 0:
                self.build_finished.emit(False, f"ninja failed (exit {rc}).")
                return
            self.build_finished.emit(True, "ass2bdnxml built successfully.")
        except Exception as exc:
            self.build_finished.emit(False, str(exc))


class Ass2PgsWorkspaceWidget(QWidget):
    """Root SlateFrame UI workspace widget (standalone or embeddable plugin)."""

    def __init__(
        self,
        settings: Optional[SettingsStore] = None,
        apply_app_theme: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings = settings or SettingsStore()
        self.jobs: list[BatchJobItem] = []
        self._worker: Optional[ConversionWorker] = None
        self._build_worker: Optional[BuildRendererWorker] = None
        self._queue_index_map: dict[int, int] = {}
        self._queue_total: int = 0
        self._queue_succeeded: int = 0
        self._queue_failed: int = 0
        self._queue_cancelled: int = 0
        self._queue_progress: dict[int, float] = {}
        self._populating_table = False
        self._current_os_tab = (
            "Windows" if sys.platform == "win32" else ("macOS" if sys.platform == "darwin" else "Linux")
        )

        if apply_app_theme:
            app = QApplication.instance()
            if isinstance(app, QApplication):
                apply_theme(
                    app,
                    mode=str(self.settings.get_setting("theme", "dark")),
                    scale_percent=_safe_int(self.settings.get_setting("ui_scale", 100), 100),
                )

        self._build_ui()
        self.apply_scale_metrics()
        self._refresh_dependencies()
        self._update_effective_summary()
        self._update_action_states()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(4)

        # Top Mode Bar
        top_bar = QHBoxLayout()
        top_bar.setSpacing(4)

        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_buttons: list[QPushButton] = []
        for idx, text in enumerate(("Convert", "Queue & Log (0)", "System & Setup")):
            btn = QPushButton(text)
            btn.setObjectName("ModeSwitchBtn")
            btn.setProperty("modeIndex", str(idx))
            btn.setCheckable(True)
            if idx == 0:
                btn.setChecked(True)
            btn.clicked.connect(lambda _c=False, i=idx: self.switch_mode(i))
            self.mode_group.addButton(btn, idx)
            self.mode_buttons.append(btn)
            top_bar.addWidget(btn)

        top_bar.addStretch(1)

        self.status_summary_lbl = QLabel("No files loaded")
        self.status_summary_lbl.setObjectName("statusSummaryLabel")
        top_bar.addWidget(self.status_summary_lbl)

        self.start_btn = QPushButton("Start Conversion")
        self.start_btn.setObjectName("PrimaryActionBtn")
        self.start_btn.clicked.connect(self.start_conversion)
        top_bar.addWidget(self.start_btn)

        self.theme_btn = QPushButton("◐")
        self.theme_btn.setToolTip("Toggle Dark / Light theme (SlateFrame UI)")
        self.theme_btn.clicked.connect(self.toggle_theme)
        top_bar.addWidget(self.theme_btn)

        self.options_btn = QPushButton("⚙ Options")
        self.options_btn.clicked.connect(self.open_options)
        top_bar.addWidget(self.options_btn)

        root.addLayout(top_bar)

        # Central Workspace Pane
        self.workspace_pane = QFrame()
        self.workspace_pane.setObjectName("WorkspacePane")
        self.workspace_pane.setProperty("activeMode", "0")
        pane_layout = QVBoxLayout(self.workspace_pane)
        pane_layout.setContentsMargins(6, 6, 6, 6)
        pane_layout.setSpacing(4)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_convert_page())
        self.stack.addWidget(self._build_queue_page())
        self.stack.addWidget(self._build_system_page())
        pane_layout.addWidget(self.stack, 1)

        root.addWidget(self.workspace_pane, 1)

        # Bottom Persistent Progress Strip
        bottom_bar = QHBoxLayout()
        bottom_bar.setContentsMargins(2, 2, 2, 0)
        bottom_bar.setSpacing(8)

        bottom_bar.addWidget(QLabel("Total Progress:"))

        self.total_progress_bar = QProgressBar()
        self.total_progress_bar.setRange(0, 100)
        self.total_progress_bar.setValue(0)
        self.total_progress_bar.setFormat("%p%")
        bottom_bar.addWidget(self.total_progress_bar, 1)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("DangerBtn")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_conversion)
        bottom_bar.addWidget(self.cancel_btn)

        self.completed_lbl = QLabel("Completed : 0/0")
        bottom_bar.addWidget(self.completed_lbl)

        root.addLayout(bottom_bar)

    def _build_convert_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self._convert_splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left pane: Input/Output + subtitle table (never wrapped in QScrollArea)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(4)

        self.input_bar = FolderPickerBar(
            label_text="Input Folder:",
            placeholder="Drop or pick a folder containing .ass files…",
            show_clear=True,
            show_refresh=True,
            store=self.settings,
            store_role="input",
        )
        self.input_bar.pathChanged.connect(self._on_input_folder_changed)
        self.input_bar.refreshRequested.connect(self._reload_input_folder)
        ll.addWidget(self.input_bar)

        tb = QHBoxLayout()
        tb.setSpacing(4)
        self.add_files_btn = QPushButton("+ Files")
        self.add_files_btn.clicked.connect(self._pick_add_files)
        self.add_folder_btn = QPushButton("+ Folder")
        self.add_folder_btn.clicked.connect(self._pick_add_folder)
        self.remove_btn = QPushButton("Remove")
        self.remove_btn.clicked.connect(self._remove_selected_rows)
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setObjectName("DangerBtn")
        self.clear_btn.clicked.connect(self.clear_files)
        self.sel_all_btn = QPushButton("All")
        self.sel_all_btn.clicked.connect(lambda: self._set_all_enabled(True))
        self.sel_none_btn = QPushButton("None")
        self.sel_none_btn.clicked.connect(lambda: self._set_all_enabled(False))

        for b in (self.add_files_btn, self.add_folder_btn, self.remove_btn, self.clear_btn):
            tb.addWidget(b)
        tb.addStretch(1)
        tb.addWidget(self.sel_all_btn)
        tb.addWidget(self.sel_none_btn)
        ll.addLayout(tb)

        self.files_table = DropTableWidget(0, 6)
        self.files_table.setHorizontalHeaderLabels(["✓", "Subtitle File", "Canvas", "FPS", "BT", "Status"])
        self.files_table.set_empty_hint(
            "Drop .ass subtitle files or folders here\n"
            "(or use + Files / + Folder above)"
        )
        self.files_table.setItemDelegateForColumn(COL_STATUS, _StatusColorDelegate(self.files_table))
        hdr = self.files_table.horizontalHeader()
        hdr.setSectionResizeMode(COL_ENABLED, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(COL_FILE, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(COL_CANVAS, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(COL_FPS, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(COL_BT, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(COL_STATUS, QHeaderView.ResizeMode.Interactive)
        self.files_table.filesDropped.connect(self.add_paths)
        self.files_table.itemChanged.connect(self._on_file_item_changed)
        ll.addWidget(self.files_table, 1)

        out_box = QGroupBox("Output Destination")
        out_l = QVBoxLayout(out_box)
        out_l.setContentsMargins(6, 6, 6, 6)
        out_l.setSpacing(4)

        out_top = QHBoxLayout()
        out_top.setSpacing(8)
        self.default_out_chk = QCheckBox("Use default (<input_dir>/PGS)")
        self.default_out_chk.setChecked(True)
        self.default_out_chk.toggled.connect(self._on_default_out_toggled)
        out_top.addWidget(self.default_out_chk)
        out_top.addStretch(1)
        self.open_out_btn = QPushButton("Open Output")
        self.open_out_btn.clicked.connect(self.open_output_folder)
        out_top.addWidget(self.open_out_btn)
        out_l.addLayout(out_top)

        self.output_bar = FolderPickerBar(
            label_text="Folder:",
            placeholder="Default: <input_dir>/PGS",
            show_clear=True,
            store=self.settings,
            store_role="output",
        )
        self.output_bar.set_enabled_all(False)
        self.output_bar.pathChanged.connect(self._on_settings_changed)
        out_l.addWidget(self.output_bar)
        ll.addWidget(out_box)

        self._convert_splitter.addWidget(left)

        # Right pane: form-only panel inside frameless QScrollArea (safe at 1366x768 & 1080p@125%)
        right_inner = QWidget()
        rl = QVBoxLayout(right_inner)
        rl.setContentsMargins(2, 0, 2, 0)
        rl.setSpacing(6)

        set_box = QGroupBox("Output Settings")
        set_form = QFormLayout(set_box)
        set_form.setContentsMargins(6, 6, 6, 6)
        set_form.setSpacing(5)

        self.preset_cb = QComboBox()
        self.preset_cb.addItem("[1] compact — no karaoke, RLE compressed", "compact")
        self.preset_cb.addItem("[2] quality — karaoke & all effects", "quality")
        default_preset = str(self.settings.get_setting("default_preset", "compact"))
        pi = self.preset_cb.findData(default_preset)
        if pi >= 0:
            self.preset_cb.setCurrentIndex(pi)
        self.preset_cb.currentIndexChanged.connect(self._on_settings_changed)
        set_form.addRow("Preset:", self.preset_cb)

        self.res_edit = QLineEdit()
        self.res_edit.setPlaceholderText("Auto (ASS > Video > 1920x1080) e.g. 1920x818")
        self.res_edit.textChanged.connect(self._on_override_text_changed)
        set_form.addRow("Resolution:", self.res_edit)

        self.fps_cb = QComboBox()
        self.fps_cb.addItem("Auto (ASS > Video > 25)", "")
        for label in ("23.976", "24", "25", "29.97", "30", "50", "59.94", "60"):
            self.fps_cb.addItem(f"{label} fps", label)
        self.fps_cb.currentIndexChanged.connect(self._on_settings_changed)
        set_form.addRow("Frame Rate:", self.fps_cb)

        self.fonts_bar = FolderPickerBar(
            placeholder="Optional extra .ttf/.otf fonts folder",
            show_clear=True,
            store=self.settings,
            store_role="fonts",
        )
        self.fonts_bar.pathChanged.connect(self._on_settings_changed)
        set_form.addRow("Extra Fonts:", self.fonts_bar)

        prio_lbl = QLabel(
            "Priority: manual override > inbuilt .ass (LayoutRes/PlayRes/FPS) > reference video > default"
        )
        prio_lbl.setObjectName("statusSummaryLabel")
        prio_lbl.setWordWrap(True)
        set_form.addRow("", prio_lbl)

        rl.addWidget(set_box)

        # Reference Video group with EXPLICIT purpose statement
        vid_box = QGroupBox("Reference Video (Optional)")
        vid_l = QVBoxLayout(vid_box)
        vid_l.setContentsMargins(6, 6, 6, 6)
        vid_l.setSpacing(5)

        self.video_bar = FolderPickerBar(
            label_text="Video / Dir:",
            placeholder="Auto-match companion video in subtitle folder…",
            allow_file_or_dir=True,
            file_filter="Video Files (*.mkv *.mp4 *.m4v *.webm *.avi *.ts *.m2ts *.mov);;All Files (*)",
            show_clear=True,
            store=self.settings,
            store_role="video",
        )
        self.video_bar.pathChanged.connect(self._on_settings_changed)
        vid_l.addWidget(self.video_bar)

        self.video_purpose_banner = QLabel(
            "<b>Purpose of keeping a reference video:</b><br>"
            "1. Fallback <b>Resolution &amp; FPS</b> when absent from the .ass file.<br>"
            "2. <b>BT color matrix</b> detection (BT.601 / BT.709 / BT.2020).<br>"
            "3. Automatic <b>.mkv embedded font</b> extraction.<br>"
            "<i>Inbuilt .ass resolution &amp; FPS always take priority over the video.</i>"
        )
        self.video_purpose_banner.setObjectName("infoNoteBanner")
        self.video_purpose_banner.setWordWrap(True)
        vid_l.addWidget(self.video_purpose_banner)

        rl.addWidget(vid_box)

        # Live Effective Defaults Preview
        eff_box = QGroupBox("Selected Default Settings Preview")
        eff_form = QFormLayout(eff_box)
        eff_form.setContentsMargins(6, 6, 6, 6)
        eff_form.setSpacing(4)
        eff_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)

        self._eff_labels: dict[str, QLabel] = {}
        for key, title in (
            ("output", "Output:"),
            ("resolution", "Resolution:"),
            ("fps", "Frame Rate:"),
            ("color_matrix", "Color Matrix:"),
            ("video_ref", "Video Ref:"),
            ("preset", "Preset:"),
            ("fonts", "Fonts:"),
            ("runtime", "Runtime:"),
        ):
            lbl = QLabel("—")
            lbl.setTextFormat(Qt.TextFormat.PlainText)
            lbl.setWordWrap(True)
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self._eff_labels[key] = lbl
            eff_form.addRow(QLabel(f"<b>{title}</b>"), lbl)

        rl.addWidget(eff_box)
        rl.addStretch(1)

        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QFrame.Shape.NoFrame)
        right_scroll.setWidget(right_inner)

        self._convert_splitter.addWidget(right_scroll)
        self._convert_splitter.setStretchFactor(0, 6)
        self._convert_splitter.setStretchFactor(1, 5)

        layout.addWidget(self._convert_splitter, 1)
        return page

    def _build_queue_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self._queue_splitter = QSplitter(Qt.Orientation.Vertical)

        q_top = QWidget()
        ql = QVBoxLayout(q_top)
        ql.setContentsMargins(0, 0, 0, 0)
        ql.setSpacing(4)

        self.queue_table = QTableWidget(0, 6)
        self.queue_table.setHorizontalHeaderLabels(["Subtitle File", "Canvas @ FPS", "Progress", "Status", "Time", "Size"])
        self.queue_table.setAlternatingRowColors(True)
        self.queue_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.queue_table.verticalHeader().setVisible(False)
        self.queue_table.setItemDelegateForColumn(QCOL_STATUS, _StatusColorDelegate(self.queue_table))
        qh = self.queue_table.horizontalHeader()
        qh.setSectionResizeMode(QCOL_FILE, QHeaderView.ResizeMode.Stretch)
        qh.setSectionResizeMode(QCOL_CANVAS, QHeaderView.ResizeMode.ResizeToContents)
        qh.setSectionResizeMode(QCOL_PROGRESS, QHeaderView.ResizeMode.Interactive)
        qh.setSectionResizeMode(QCOL_STATUS, QHeaderView.ResizeMode.ResizeToContents)
        qh.setSectionResizeMode(QCOL_TIME, QHeaderView.ResizeMode.ResizeToContents)
        qh.setSectionResizeMode(QCOL_SIZE, QHeaderView.ResizeMode.ResizeToContents)
        ql.addWidget(self.queue_table, 1)

        self._queue_splitter.addWidget(q_top)

        log_box = QGroupBox("Conversion Log")
        log_l = QVBoxLayout(log_box)
        log_l.setContentsMargins(6, 6, 6, 6)
        log_l.setSpacing(4)

        log_tb = QHBoxLayout()
        log_tb.setSpacing(4)
        clear_log_btn = QPushButton("Clear Log")
        clear_log_btn.clicked.connect(lambda: self.log_view.clear())
        copy_log_btn = QPushButton("Copy Log")
        copy_log_btn.clicked.connect(self._copy_log)
        open_out_btn = QPushButton("Open Output Folder")
        open_out_btn.clicked.connect(self.open_output_folder)
        log_tb.addWidget(clear_log_btn)
        log_tb.addWidget(copy_log_btn)
        log_tb.addStretch(1)
        log_tb.addWidget(open_out_btn)
        log_l.addLayout(log_tb)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(4000)
        log_l.addWidget(self.log_view, 1)

        self._queue_splitter.addWidget(log_box)
        self._queue_splitter.setStretchFactor(0, 3)
        self._queue_splitter.setStretchFactor(1, 2)

        layout.addWidget(self._queue_splitter, 1)
        return page

    def _build_system_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self._system_splitter = QSplitter(Qt.Orientation.Vertical)

        dep_box = QGroupBox("System & Python Dependencies")
        dl = QVBoxLayout(dep_box)
        dl.setContentsMargins(6, 6, 6, 6)
        dl.setSpacing(4)

        dtb = QHBoxLayout()
        dtb.setSpacing(4)
        recheck_btn = QPushButton("Re-check")
        recheck_btn.clicked.connect(self._refresh_dependencies)
        self.build_a2b_btn = QPushButton("Build ass2bdnxml")
        self.build_a2b_btn.clicked.connect(self._start_build_ass2bdnxml)
        if getattr(sys, "frozen", False):
            self.build_a2b_btn.setEnabled(False)
            self.build_a2b_btn.setToolTip("Bundled in standalone build (source rebuild disabled)")
        dtb.addWidget(recheck_btn)
        dtb.addWidget(self.build_a2b_btn)
        dtb.addStretch(1)
        dl.addLayout(dtb)

        self.deps_table = QTableWidget(0, 4)
        self.deps_table.setHorizontalHeaderLabels(["Component", "Tier", "Status", "Detail / Install Hint"])
        self.deps_table.setAlternatingRowColors(True)
        self.deps_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.deps_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.deps_table.verticalHeader().setVisible(False)
        self.deps_table.setItemDelegateForColumn(DCOL_STATUS, _StatusColorDelegate(self.deps_table))
        dh = self.deps_table.horizontalHeader()
        dh.setSectionResizeMode(DCOL_NAME, QHeaderView.ResizeMode.ResizeToContents)
        dh.setSectionResizeMode(DCOL_REQ, QHeaderView.ResizeMode.ResizeToContents)
        dh.setSectionResizeMode(DCOL_STATUS, QHeaderView.ResizeMode.ResizeToContents)
        dh.setSectionResizeMode(DCOL_DETAIL, QHeaderView.ResizeMode.Stretch)
        dl.addWidget(self.deps_table, 1)

        self._system_splitter.addWidget(dep_box)

        inst_box = QGroupBox("Cross-Platform First-Time Install Commands")
        il = QVBoxLayout(inst_box)
        il.setContentsMargins(6, 6, 6, 6)
        il.setSpacing(4)

        chip_row = QHBoxLayout()
        chip_row.setSpacing(4)
        self._os_group = QButtonGroup(self)
        self._os_group.setExclusive(True)
        self._os_instructions = platform_install_instructions()
        for os_name in ("Linux", "macOS", "Windows"):
            chip = QPushButton(os_name)
            chip.setObjectName("FilterChipBtn")
            chip.setCheckable(True)
            chip.setChecked(os_name == self._current_os_tab)
            chip.clicked.connect(lambda _c=False, name=os_name: self._show_os_instructions(name))
            self._os_group.addButton(chip)
            chip_row.addWidget(chip)
        chip_row.addStretch(1)
        copy_cmd_btn = QPushButton("Copy Commands")
        copy_cmd_btn.clicked.connect(self._copy_install_commands)
        chip_row.addWidget(copy_cmd_btn)
        il.addLayout(chip_row)

        self.install_view = QPlainTextEdit()
        self.install_view.setReadOnly(True)
        il.addWidget(self.install_view, 1)
        self._show_os_instructions(self._current_os_tab)

        self._system_splitter.addWidget(inst_box)
        self._system_splitter.setStretchFactor(0, 3)
        self._system_splitter.setStretchFactor(1, 2)

        layout.addWidget(self._system_splitter, 1)
        return page

    # ------------------------------------------------------------------
    # Scaling, State & Config Helpers
    # ------------------------------------------------------------------

    def apply_scale_metrics(self) -> None:
        row_h = scaled_px(23)
        q_row_h = scaled_px(25)
        self.files_table.verticalHeader().setDefaultSectionSize(row_h)
        self.deps_table.verticalHeader().setDefaultSectionSize(row_h)
        self.queue_table.verticalHeader().setDefaultSectionSize(q_row_h)

        self.files_table.setColumnWidth(COL_CANVAS, scaled_px(130))
        self.files_table.setColumnWidth(COL_FPS, scaled_px(105))
        self.files_table.setColumnWidth(COL_STATUS, scaled_px(95))
        self.queue_table.setColumnWidth(QCOL_PROGRESS, scaled_px(150))

        self._convert_splitter.setSizes([scaled_px(640), scaled_px(460)])
        self._queue_splitter.setSizes([scaled_px(340), scaled_px(220)])
        self._system_splitter.setSizes([scaled_px(300), scaled_px(260)])

        for row in range(self.files_table.rowCount()):
            item = self.files_table.item(row, COL_FILE)
            if item is not None:
                item.setIcon(source_badge_icon(row))
        for qrow in range(self.queue_table.rowCount()):
            item = self.queue_table.item(qrow, QCOL_FILE)
            if item is not None:
                item.setIcon(source_badge_icon(qrow))

    def is_busy(self) -> bool:
        return (self._worker is not None and self._worker.isRunning()) or (
            self._build_worker is not None and self._build_worker.isRunning()
        )

    def shutdown(self, timeout_ms: int = 6000) -> bool:
        """Cooperatively cancel and wait for any active background worker threads."""
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            if not self._worker.wait(timeout_ms):
                return False
        if self._build_worker is not None and self._build_worker.isRunning():
            self._build_worker.cancel()
            if not self._build_worker.wait(timeout_ms):
                return False
        return True

    def current_config(self) -> ConversionConfig:
        res_override: Optional[tuple[int, int]] = None
        raw_res = self.res_edit.text().strip()
        if raw_res:
            parsed = ass2pgs.parse_resolution_token(raw_res)
            if parsed is not None:
                res_override = parsed

        fps_val = str(self.fps_cb.currentData() or "").strip() or None
        use_default = self.default_out_chk.isChecked()
        out_dir = self.output_bar.path_obj() if not use_default else None
        vid_hint = self.video_bar.path_obj()
        fonts_dir = self.fonts_bar.path_obj()
        a2b_custom_raw = str(self.settings.get_setting("ass2bdnxml_bin", "") or "").strip()
        fp_custom_raw = str(self.settings.get_setting("ffprobe_bin", "") or "").strip()

        return ConversionConfig(
            output_dir=out_dir,
            use_default_output=use_default,
            preset_name=str(self.preset_cb.currentData() or "compact"),
            res_override=res_override,
            fps_override=fps_val,
            video_hint=vid_hint,
            extra_fonts=fonts_dir,
            max_width=max(720, min(4096, _safe_int(self.settings.get_setting("max_width", 1920), 1920))),
            threads=max(0, min(10, _safe_int(self.settings.get_setting("threads", 0), 0))),
            ass2bdnxml_override=Path(a2b_custom_raw) if a2b_custom_raw else None,
            ffprobe_override=fp_custom_raw or None,
        )

    def switch_mode(self, idx: int) -> None:
        clamped = max(0, min(self.stack.count() - 1, idx))
        self.stack.setCurrentIndex(clamped)
        self.workspace_pane.setProperty("activeMode", str(clamped))
        self.workspace_pane.style().unpolish(self.workspace_pane)
        self.workspace_pane.style().polish(self.workspace_pane)
        if 0 <= clamped < len(self.mode_buttons):
            self.mode_buttons[clamped].setChecked(True)

    def toggle_theme(self) -> None:
        next_mode = "light" if current_theme_mode() == "dark" else "dark"
        self.settings.set_setting("theme", next_mode)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_theme(app, mode=next_mode, scale_percent=current_ui_scale())
        self.files_table.viewport().update()
        self.queue_table.viewport().update()
        self.deps_table.viewport().update()

    def open_options(self) -> None:
        if self.is_busy():
            QMessageBox.information(self, "Jobs Running", "Wait for active jobs to finish before editing options.")
            return
        old_default_preset = str(self.settings.get_setting("default_preset", "compact"))
        old_a2b = str(self.settings.get_setting("ass2bdnxml_bin", "") or "")
        old_fp = str(self.settings.get_setting("ffprobe_bin", "") or "")

        dlg = OptionsDialog(self.settings, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        vals = dlg.values()
        self.settings.update_settings(vals)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_theme(app, mode=vals["theme"], scale_percent=vals["ui_scale"])
        self.apply_scale_metrics()
        if vals["default_preset"] != old_default_preset:
            pi = self.preset_cb.findData(vals["default_preset"])
            if pi >= 0:
                self.preset_cb.setCurrentIndex(pi)
        self._re_resolve_all_targets()
        if vals["ass2bdnxml_bin"] != old_a2b or vals["ffprobe_bin"] != old_fp:
            self._refresh_dependencies()
        self.files_table.viewport().update()
        self.queue_table.viewport().update()
        self.deps_table.viewport().update()

    def _update_action_states(self) -> None:
        busy = self.is_busy()
        enabled_count = sum(1 for j in self.jobs if j.enabled)
        self.start_btn.setEnabled(not busy and enabled_count > 0)
        self.cancel_btn.setEnabled(busy)
        self.build_a2b_btn.setEnabled(not busy and not getattr(sys, "frozen", False))
        self.options_btn.setEnabled(not busy)
        for ctrl in (
            self.add_files_btn,
            self.add_folder_btn,
            self.remove_btn,
            self.clear_btn,
            self.sel_all_btn,
            self.sel_none_btn,
            self.preset_cb,
            self.res_edit,
            self.fps_cb,
            self.default_out_chk,
        ):
            ctrl.setEnabled(not busy)
        self.input_bar.set_enabled_all(not busy)
        self.output_bar.set_enabled_all(not busy and not self.default_out_chk.isChecked())
        self.video_bar.set_enabled_all(not busy)
        self.fonts_bar.set_enabled_all(not busy)

        if self.jobs:
            self.status_summary_lbl.setText(f"{enabled_count}/{len(self.jobs)} file(s) selected")
        else:
            self.status_summary_lbl.setText("No files loaded")

    # ------------------------------------------------------------------
    # Input File Management
    # ------------------------------------------------------------------

    def add_paths(self, paths: list[Path]) -> int:
        if self.is_busy():
            return 0
        found = ass2pgs.collect_ass_files([Path(p) for p in paths])
        if not found:
            return 0
        existing = {j.ass_path.resolve() for j in self.jobs}
        added = 0
        cfg = self.current_config()
        for f in found:
            rf = f.resolve()
            if rf in existing:
                continue
            try:
                target = resolve_job_target(rf, cfg)
            except OSError as exc:
                self._append_log(f"[{rf.name}] Skipped unreadable file: {exc}")
                continue
            existing.add(rf)
            self.jobs.append(
                BatchJobItem(
                    ass_path=rf,
                    enabled=True,
                    target=target,
                    status="Ready",
                    info_label=f"{target.canvas_w}x{target.canvas_h}@{target.fps_str}",
                )
            )
            added += 1
        if added > 0:
            self.settings.remember("input", found[0])
            if not self.input_bar.path_text():
                self.input_bar.set_path(found[0].parent, emit=False)
            self._rebuild_files_table()
            self._update_effective_summary()
            self._update_action_states()
        return added

    def clear_files(self) -> None:
        if self.is_busy():
            return
        self.jobs.clear()
        self._rebuild_files_table()
        self._update_effective_summary()
        self._update_action_states()

    def _on_input_folder_changed(self, path_str: str) -> None:
        if not path_str or self.is_busy():
            return
        p = Path(path_str)
        if p.exists():
            self.add_paths([p])

    def _reload_input_folder(self) -> None:
        if self.is_busy():
            return
        p = self.input_bar.path_obj()
        if p and p.is_dir():
            self.add_paths([p])
            self._re_resolve_all_targets()

    def _pick_add_files(self) -> None:
        if self.is_busy():
            return
        start = self.settings.last_dir("input")
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select ASS Subtitle Files",
            start,
            "ASS Subtitles (*.ass *.ASS);;All Files (*)",
        )
        if files:
            self.add_paths([Path(f) for f in files])

    def _pick_add_folder(self) -> None:
        if self.is_busy():
            return
        start = self.settings.last_dir("input")
        folder = QFileDialog.getExistingDirectory(self, "Select Folder Containing ASS Files", start)
        if folder:
            self.input_bar.set_path(folder, emit=False)
            self.add_paths([Path(folder)])

    def _remove_selected_rows(self) -> None:
        if self.is_busy():
            return
        rows = sorted({idx.row() for idx in self.files_table.selectedIndexes()}, reverse=True)
        if not rows:
            return
        for r in rows:
            if 0 <= r < len(self.jobs):
                self.jobs.pop(r)
        self._rebuild_files_table()
        self._update_effective_summary()
        self._update_action_states()

    def _set_all_enabled(self, enabled: bool) -> None:
        if self.is_busy():
            return
        for job in self.jobs:
            job.enabled = enabled
        self._update_files_table_inplace()
        self._update_effective_summary()
        self._update_action_states()

    def _on_file_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating_table or self.is_busy() or item.column() != COL_ENABLED:
            return
        row = item.row()
        if 0 <= row < len(self.jobs):
            self.jobs[row].enabled = item.checkState() == Qt.CheckState.Checked
            self._update_effective_summary()
            self._update_action_states()

    def _on_default_out_toggled(self, checked: bool) -> None:
        if self.is_busy():
            return
        self.output_bar.set_enabled_all(not checked)
        self._update_effective_summary()

    def _on_override_text_changed(self, _text: str) -> None:
        if self.is_busy():
            return
        raw = self.res_edit.text().strip()
        if not raw or ass2pgs.parse_resolution_token(raw) is not None:
            self._re_resolve_all_targets()
        else:
            self._eff_labels["resolution"].setText(f"Invalid override: '{raw}' (use e.g. 1920x818 or 1080p)")

    def _on_settings_changed(self, *_args) -> None:
        if self.is_busy():
            return
        self._re_resolve_all_targets()

    def _re_resolve_all_targets(self) -> None:
        if self.is_busy():
            return
        cfg = self.current_config()
        for job in self.jobs:
            try:
                job.target = resolve_job_target(job.ass_path, cfg)
                job.info_label = f"{job.target.canvas_w}x{job.target.canvas_h}@{job.target.fps_str}"
            except OSError as exc:
                job.status = "Failed"
                job.error_msg = str(exc)
        self._update_files_table_inplace()
        self._update_effective_summary()

    def _populate_file_row(self, row: int, job: BatchJobItem) -> None:
        chk_item = self.files_table.item(row, COL_ENABLED)
        if chk_item is None:
            chk_item = QTableWidgetItem()
            chk_item.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsUserCheckable
            )
            self.files_table.setItem(row, COL_ENABLED, chk_item)
        chk_item.setCheckState(Qt.CheckState.Checked if job.enabled else Qt.CheckState.Unchecked)

        name_item = self.files_table.item(row, COL_FILE)
        if name_item is None:
            name_item = QTableWidgetItem()
            self.files_table.setItem(row, COL_FILE, name_item)
        name_item.setText(job.ass_path.name)
        name_item.setIcon(source_badge_icon(row))
        name_item.setToolTip(_tooltip_plain(str(job.ass_path)))

        t = job.target
        canvas_txt = f"{t.canvas_w}x{t.canvas_h}" if t else "—"
        canvas_tip = f"{t.canvas_w}x{t.canvas_h} (source: {t.res_source})" if t else ""
        fps_txt = f"{t.fps_str}" if t else "—"
        fps_tip = f"{t.fps_str} fps (source: {t.fps_source})" if t else ""
        bt_txt = f"BT.{t.bt_matrix}" if t else "—"
        bt_tip = f"BT.{t.bt_matrix} (source: {t.bt_source})" if t else ""

        for col, txt, tip in (
            (COL_CANVAS, canvas_txt, canvas_tip),
            (COL_FPS, fps_txt, fps_tip),
            (COL_BT, bt_txt, bt_tip),
        ):
            cell = self.files_table.item(row, col)
            if cell is None:
                cell = QTableWidgetItem()
                self.files_table.setItem(row, col, cell)
            cell.setText(txt)
            cell.setToolTip(_tooltip_plain(tip) if tip else "")

        st_item = self.files_table.item(row, COL_STATUS)
        if st_item is None:
            st_item = QTableWidgetItem()
            self.files_table.setItem(row, COL_STATUS, st_item)
        st_item.setText(job.status)
        st_item.setData(Qt.ItemDataRole.UserRole, job.status)

    def _rebuild_files_table(self) -> None:
        self._populating_table = True
        try:
            self.files_table.setRowCount(len(self.jobs))
            for row, job in enumerate(self.jobs):
                self._populate_file_row(row, job)
        finally:
            self._populating_table = False

    def _update_files_table_inplace(self) -> None:
        if self.files_table.rowCount() != len(self.jobs):
            self._rebuild_files_table()
            return
        self._populating_table = True
        try:
            for row, job in enumerate(self.jobs):
                self._populate_file_row(row, job)
        finally:
            self._populating_table = False

    def _update_effective_summary(self) -> None:
        cfg = self.current_config()
        summary = build_effective_summary(self.jobs, cfg)
        for key, lbl in self._eff_labels.items():
            lbl.setText(summary.get(key, "—"))

    def open_output_folder(self) -> None:
        cfg = self.current_config()
        target_dir: Optional[Path] = None
        if not cfg.use_default_output and cfg.output_dir is not None:
            target_dir = cfg.output_dir
        elif self.jobs:
            target_dir = resolve_output_dir(self.jobs[0].ass_path, cfg)
        if target_dir is None:
            QMessageBox.information(self, "Output Folder", "Add at least one .ass file or select a custom output folder.")
            return
        if not target_dir.exists():
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                msg = QMessageBox(self)
                msg.setIcon(QMessageBox.Icon.Warning)
                msg.setWindowTitle("Cannot Open Output Folder")
                msg.setTextFormat(Qt.TextFormat.PlainText)
                msg.setText(f"Could not create directory:\n{target_dir}\n\n{exc}")
                msg.exec()
                return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target_dir)))

    # ------------------------------------------------------------------
    # Conversion Execution & Cancellation
    # ------------------------------------------------------------------

    def start_conversion(self, skip_confirm: bool = False) -> bool:
        if self.is_busy():
            return False
        raw_res = self.res_edit.text().strip()
        if raw_res and ass2pgs.parse_resolution_token(raw_res) is None:
            msg = QMessageBox(self)
            msg.setIcon(QMessageBox.Icon.Warning)
            msg.setWindowTitle("Invalid Resolution")
            msg.setTextFormat(Qt.TextFormat.PlainText)
            msg.setText(
                f"Could not parse resolution '{raw_res}'.\n"
                "Use e.g. '1920x1080', '1920x818', '720p', or leave blank for Auto."
            )
            msg.exec()
            return False

        indexed_jobs = [(i, j) for i, j in enumerate(self.jobs) if j.enabled]
        if not indexed_jobs:
            QMessageBox.information(self, "No Files Selected", "Select at least one .ass file to convert.")
            return False

        cfg = self.current_config()
        if not skip_confirm and bool(self.settings.get_setting("confirm_before_start", True)):
            summary = build_effective_summary(self.jobs, cfg)
            dlg = ConfirmConversionDialog(summary, self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return False

        self._prepare_queue_table(indexed_jobs)
        self.switch_mode(1)
        self._append_log(
            f"--- Starting batch of {len(indexed_jobs)} file(s) "
            f"[preset={cfg.preset_name}, threads={'auto' if cfg.threads == 0 else cfg.threads}] ---"
        )

        snapshots = [(i, j.ass_path, j.info_label) for i, j in indexed_jobs]
        worker = ConversionWorker(snapshots, cfg, parent=self)
        self._worker = worker
        worker.job_started.connect(self._on_job_started)
        worker.job_progress.connect(self._on_job_progress)
        worker.job_log.connect(self._append_log)
        worker.job_done.connect(self._on_job_done)
        worker.job_failed.connect(self._on_job_failed)
        worker.job_cancelled.connect(self._on_job_cancelled)
        worker.all_done.connect(self._on_all_done)
        worker.finished.connect(self._on_worker_finished)
        worker.finished.connect(worker.deleteLater)
        worker.start()
        self._update_action_states()
        return True

    def cancel_conversion(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self.cancel_btn.setEnabled(False)
            self._append_log("Cancellation requested — stopping active subprocess tree…")
        elif self._build_worker is not None and self._build_worker.isRunning():
            self._build_worker.cancel()
            self.cancel_btn.setEnabled(False)
            self._append_log("Build cancellation requested…")

    def _prepare_queue_table(self, indexed_jobs: list[tuple[int, BatchJobItem]]) -> None:
        self._queue_index_map.clear()
        self._queue_progress.clear()
        self._queue_total = len(indexed_jobs)
        self._queue_succeeded = 0
        self._queue_failed = 0
        self._queue_cancelled = 0
        self.queue_table.setRowCount(len(indexed_jobs))
        self.mode_buttons[1].setText(f"Queue & Log ({len(indexed_jobs)})")
        self.total_progress_bar.setValue(0)
        self.completed_lbl.setText(f"Completed : 0/{self._queue_total}")

        for qrow, (jidx, job) in enumerate(indexed_jobs):
            self._queue_index_map[jidx] = qrow
            self._queue_progress[jidx] = 0.0
            job.status = "Queued"
            job.progress = 0.0
            job.elapsed = 0.0
            job.size_mb = None
            job.error_msg = ""

            f_item = QTableWidgetItem(job.ass_path.name)
            f_item.setIcon(source_badge_icon(jidx))
            f_item.setToolTip(_tooltip_plain(str(job.ass_path)))
            self.queue_table.setItem(qrow, QCOL_FILE, f_item)
            self.queue_table.setItem(qrow, QCOL_CANVAS, QTableWidgetItem(job.info_label or "—"))

            pbar = QProgressBar()
            pbar.setRange(0, 100)
            pbar.setValue(0)
            self.queue_table.setCellWidget(qrow, QCOL_PROGRESS, pbar)

            st_item = QTableWidgetItem("Queued")
            st_item.setData(Qt.ItemDataRole.UserRole, "Queued")
            self.queue_table.setItem(qrow, QCOL_STATUS, st_item)
            self.queue_table.setItem(qrow, QCOL_TIME, QTableWidgetItem("—"))
            self.queue_table.setItem(qrow, QCOL_SIZE, QTableWidgetItem("—"))
            self._set_file_table_status(jidx, "Queued")

    def _set_file_table_status(self, jidx: int, status: str) -> None:
        item = self.files_table.item(jidx, COL_STATUS)
        if item is not None:
            item.setText(status)
            item.setData(Qt.ItemDataRole.UserRole, status)

    def _update_total_progress(self) -> None:
        if self._queue_total <= 0:
            self.total_progress_bar.setValue(0)
        else:
            avg = sum(self._queue_progress.values()) / self._queue_total
            self.total_progress_bar.setValue(int(round(max(0.0, min(100.0, avg)))))
        parts = [f"Completed : {self._queue_succeeded}/{self._queue_total}"]
        if self._queue_failed:
            parts.append(f"Failed: {self._queue_failed}")
        if self._queue_cancelled:
            parts.append(f"Cancelled: {self._queue_cancelled}")
        self.completed_lbl.setText(" · ".join(parts))

    def _on_job_started(self, jidx: int) -> None:
        self._on_job_progress(jidx, 2.0, "Filtering", self.jobs[jidx].info_label if 0 <= jidx < len(self.jobs) else "")

    def _on_job_progress(self, jidx: int, pct: float, status: str, info_label: str) -> None:
        if 0 <= jidx < len(self.jobs):
            self.jobs[jidx].progress = pct
            self.jobs[jidx].status = status
            if info_label:
                self.jobs[jidx].info_label = info_label
            self._set_file_table_status(jidx, status)
        self._queue_progress[jidx] = pct
        qrow = self._queue_index_map.get(jidx)
        if qrow is not None:
            pbar = self.queue_table.cellWidget(qrow, QCOL_PROGRESS)
            if isinstance(pbar, QProgressBar):
                pbar.setValue(int(round(max(0.0, min(100.0, pct)))))
            st_item = self.queue_table.item(qrow, QCOL_STATUS)
            if st_item is not None:
                st_item.setText(status)
                st_item.setData(Qt.ItemDataRole.UserRole, status)
            if info_label:
                c_item = self.queue_table.item(qrow, QCOL_CANVAS)
                if c_item is not None:
                    c_item.setText(info_label)
        self._update_total_progress()

    def _on_job_done(
        self,
        jidx: int,
        out_sup: object,
        final_status: str,
        size_mb: float,
        elapsed: float,
        info_label: str,
    ) -> None:
        self._queue_succeeded += 1
        status = final_status if final_status.startswith("Skipped") else "Done"
        if 0 <= jidx < len(self.jobs):
            self.jobs[jidx].output_sup = out_sup if isinstance(out_sup, Path) else None
            self.jobs[jidx].size_mb = size_mb if size_mb >= 0 else None
            self.jobs[jidx].elapsed = elapsed
        self._on_job_progress(jidx, 100.0, status, info_label)
        qrow = self._queue_index_map.get(jidx)
        if qrow is not None:
            self.queue_table.setItem(qrow, QCOL_TIME, QTableWidgetItem(f"{elapsed:.1f}s"))
            size_txt = f"{size_mb:.2f} MB" if size_mb >= 0 else "—"
            self.queue_table.setItem(qrow, QCOL_SIZE, QTableWidgetItem(size_txt))

    def _on_job_failed(self, jidx: int, error: str, elapsed: float) -> None:
        self._queue_failed += 1
        if 0 <= jidx < len(self.jobs):
            self.jobs[jidx].error_msg = error
            self.jobs[jidx].elapsed = elapsed
        self._on_job_progress(jidx, self._queue_progress.get(jidx, 0.0), "Failed", "")
        qrow = self._queue_index_map.get(jidx)
        if qrow is not None:
            self.queue_table.setItem(qrow, QCOL_TIME, QTableWidgetItem(f"{elapsed:.1f}s"))
            st_item = self.queue_table.item(qrow, QCOL_STATUS)
            if st_item is not None:
                st_item.setToolTip(_tooltip_plain(error))

    def _on_job_cancelled(self, jidx: int, elapsed: float) -> None:
        self._queue_cancelled += 1
        if 0 <= jidx < len(self.jobs):
            self.jobs[jidx].elapsed = elapsed
        self._on_job_progress(jidx, self._queue_progress.get(jidx, 0.0), "Cancelled", "")
        qrow = self._queue_index_map.get(jidx)
        if qrow is not None and elapsed > 0:
            self.queue_table.setItem(qrow, QCOL_TIME, QTableWidgetItem(f"{elapsed:.1f}s"))

    def _on_all_done(self) -> None:
        self._append_log(
            f"--- Batch finished: {self._queue_succeeded} done, "
            f"{self._queue_failed} failed, {self._queue_cancelled} cancelled "
            f"(of {self._queue_total}) ---"
        )

    def _on_worker_finished(self) -> None:
        self._worker = None
        self._update_action_states()

    def _append_log(self, line: str) -> None:
        self.log_view.appendPlainText(line)

    def _copy_log(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self.log_view.toPlainText())

    def _copy_install_commands(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self.install_view.toPlainText())

    # ------------------------------------------------------------------
    # System & Setup
    # ------------------------------------------------------------------

    def _refresh_dependencies(self) -> None:
        deps = inspect_dependencies(self.settings)
        self.deps_table.setRowCount(len(deps))
        for row, dep in enumerate(deps):
            self.deps_table.setItem(row, DCOL_NAME, QTableWidgetItem(dep.name))
            self.deps_table.setItem(row, DCOL_REQ, QTableWidgetItem("Required" if dep.required else "Optional"))
            st_txt = "OK" if dep.ok else ("Missing" if dep.required else "Not installed")
            st_key = "ok" if dep.ok else ("err" if dep.required else "warn")
            st_item = QTableWidgetItem(st_txt)
            st_item.setData(Qt.ItemDataRole.UserRole, st_key)
            self.deps_table.setItem(row, DCOL_STATUS, st_item)
            detail_txt = dep.detail if dep.ok else f"{dep.detail} — {dep.install_hint}"
            d_item = QTableWidgetItem(detail_txt)
            d_item.setToolTip(_tooltip_plain(detail_txt))
            self.deps_table.setItem(row, DCOL_DETAIL, d_item)

    def _show_os_instructions(self, os_name: str) -> None:
        self._current_os_tab = os_name
        self.install_view.setPlainText(self._os_instructions.get(os_name, ""))

    def _start_build_ass2bdnxml(self) -> None:
        if getattr(sys, "frozen", False) or self.is_busy():
            return
        self.switch_mode(1)
        self._append_log("--- Building ass2bdnxml ---")
        bworker = BuildRendererWorker(parent=self)
        self._build_worker = bworker
        bworker.build_log.connect(self._append_log)
        bworker.build_finished.connect(self._on_build_finished)
        bworker.finished.connect(self._on_build_worker_finished)
        bworker.finished.connect(bworker.deleteLater)
        bworker.start()
        self._update_action_states()

    def _on_build_finished(self, ok: bool, message: str) -> None:
        self._append_log(f"[build] {'SUCCESS' if ok else 'FAILED'}: {message}")
        self._refresh_dependencies()

    def _on_build_worker_finished(self) -> None:
        self._build_worker = None
        self._update_action_states()
