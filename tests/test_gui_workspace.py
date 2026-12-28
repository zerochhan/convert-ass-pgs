"""Offscreen Qt 6 tests for SlateFrame UI (`ass2pgs_app.ui`)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import ass2pgs
from ass2pgs_app.core.runner import BatchJobItem, ConversionConfig, build_effective_summary
from ass2pgs_app.core.settings import SettingsStore
from ass2pgs_app.plugin import Ass2PgsToolPlugin
from ass2pgs_app.ui.dialogs.confirm_dlg import ConfirmConversionDialog
from ass2pgs_app.ui.dialogs.options_dlg import OptionsDialog
from ass2pgs_app.ui.main_window import MainWindow
from ass2pgs_app.ui.qt_compat import QApplication
from ass2pgs_app.ui.theme.styles import apply_theme, current_theme_mode, current_ui_scale
from ass2pgs_app.ui.widgets.folder_bar import clean_path_text
from tests.helpers import make_ass_file


def test_main_window_modes_theme_and_scale(qapp: QApplication, tmp_settings: SettingsStore) -> None:
    win = MainWindow(settings=tmp_settings)
    ws = win.workspace
    assert "SlateFrame UI" in win.windowTitle()

    for idx in (0, 1, 2, 0):
        ws.switch_mode(idx)
        assert ws.stack.currentIndex() == idx
        assert ws.workspace_pane.property("activeMode") == str(idx)

    start_mode = current_theme_mode()
    ws.toggle_theme()
    assert current_theme_mode() != start_mode
    assert tmp_settings.get_setting("theme") == current_theme_mode()
    ws.toggle_theme()
    assert current_theme_mode() == start_mode

    apply_theme(qapp, mode="dark", scale_percent=125)
    assert current_ui_scale() == 125
    ws.apply_scale_metrics()
    win.close()
    win.deleteLater()
    qapp.processEvents()


def test_add_files_priority_override_and_purpose_text(
    qapp: QApplication, tmp_settings: SettingsStore, tmp_path: Path
) -> None:
    ass_p = make_ass_file(tmp_path / "[Group] Ep01.ass", "PlayResX: 1280\nPlayResY: 720\nFPS: 24")
    fake_vid = ass2pgs.VideoInfo(
        path=tmp_path / "[Group] Ep01.mkv",
        width=1920,
        height=818,
        fps_str="23.976",
        fps_float=24000 / 1001,
        bt_matrix=2020,
    )
    win = MainWindow(settings=tmp_settings)
    ws = win.workspace

    with patch.object(ass2pgs, "find_companion_video", return_value=fake_vid):
        added = ws.add_paths([ass_p])
        assert added == 1
        assert ws.files_table.rowCount() == 1
        assert ws.start_btn.isEnabled()
        assert "1280x720" in ws._eff_labels["resolution"].text()
        assert "ASS prioritized over video 1920x818" in ws._eff_labels["resolution"].text()
        assert "24 fps" in ws._eff_labels["fps"].text()
        assert "ASS prioritized over video 23.976 fps" in ws._eff_labels["fps"].text()
        assert str(tmp_path / "PGS") in ws._eff_labels["output"].text()
        purpose_txt = ws.video_purpose_banner.text()
        assert "Fallback" in purpose_txt and "embedded font" in purpose_txt

        # Invalid override displays inline feedback rather than stale resolution
        ws.res_edit.setText("1920x")
        assert "Invalid override" in ws._eff_labels["resolution"].text()

        # Valid overrides update live
        ws.res_edit.setText("1920x888")
        ws.fps_cb.setCurrentIndex(ws.fps_cb.findData("50"))
        assert "1920x888 (source: manual)" in ws._eff_labels["resolution"].text()
        assert "50 fps (source: manual)" in ws._eff_labels["fps"].text()

        # Check All/None toggles and Clear
        ws._set_all_enabled(False)
        assert not ws.start_btn.isEnabled()
        ws._set_all_enabled(True)
        assert ws.start_btn.isEnabled()
        ws.clear_files()
        assert ws.files_table.rowCount() == 0
    win.close()
    win.deleteLater()
    qapp.processEvents()


def test_dialogs_and_plugin_instantiate_safely(
    qapp: QApplication, tmp_settings: SettingsStore, tmp_path: Path
) -> None:
    opts = OptionsDialog(tmp_settings)
    vals = opts.values()
    assert vals["theme"] in ("dark", "light")
    assert vals["ui_scale"] in (90, 100, 110, 125)
    opts.close()
    opts.deleteLater()

    ass_p = make_ass_file(tmp_path / "A&B <Ep1>.ass", "PlayResX: 1920\nPlayResY: 1080")
    summary = build_effective_summary([BatchJobItem(ass_path=ass_p)], ConversionConfig())
    dlg = ConfirmConversionDialog(summary)
    assert dlg.start_btn.isDefault()
    dlg.close()
    dlg.deleteLater()
    qapp.processEvents()

    plugin = Ass2PgsToolPlugin()
    assert plugin.plugin_id == "ass2pgs"
    assert plugin.ui_style == "slateframe"


def test_queue_counters_and_system_tab(qapp: QApplication, tmp_settings: SettingsStore) -> None:
    win = MainWindow(settings=tmp_settings)
    ws = win.workspace

    ws.switch_mode(2)
    assert ws.deps_table.rowCount() >= 5
    ws._show_os_instructions("Windows")
    assert "winget" in ws.install_view.toPlainText()
    ws._show_os_instructions("macOS")
    assert "brew" in ws.install_view.toPlainText()
    ws._show_os_instructions("Linux")
    assert "pacman" in ws.install_view.toPlainText()
    assert not ws.cancel_btn.isEnabled()

    # Verify separate done/failed/cancelled counters
    ws._queue_total = 3
    ws._queue_succeeded = 0
    ws._queue_failed = 0
    ws._queue_cancelled = 0
    ws._queue_progress = {0: 0.0, 1: 0.0, 2: 0.0}
    ws._on_job_done(0, None, "Done", 1.2, 4.0, "1920x1080@24")
    ws._on_job_failed(1, "boom", 2.0)
    ws._on_job_cancelled(2, 1.0)
    txt = ws.completed_lbl.text()
    assert "Completed : 1/3" in txt
    assert "Failed: 1" in txt
    assert "Cancelled: 1" in txt

    # Verify clean_path_text handles quotes & file:// URIs
    assert clean_path_text('"/tmp/foo bar.ass"') == "/tmp/foo bar.ass"
    assert clean_path_text("FILE:///tmp/test.ass\nFILE:///tmp/other.ass") == "/tmp/test.ass"
    win.close()
    win.deleteLater()
    qapp.processEvents()
