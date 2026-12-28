"""Standalone SlateFrame UI QMainWindow wrapper & CLI entry point."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Optional

from ass2pgs_app.core.settings import SettingsStore
from ass2pgs_app.ui.qt_compat import (
    QApplication,
    QMainWindow,
    QMessageBox,
    configure_hidpi_environment,
)
from ass2pgs_app.ui.theme.styles import UI_NAME, apply_theme, clamp_window_to_screen
from ass2pgs_app.ui.workspace import Ass2PgsWorkspaceWidget


def _safe_scale(val) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return 100


class MainWindow(QMainWindow):
    """Thin cross-platform window hosting `Ass2PgsWorkspaceWidget`."""

    def __init__(
        self,
        settings: Optional[SettingsStore] = None,
        initial_paths: Optional[list[Path]] = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle(f"ASS2PGS — {UI_NAME}")
        self._geometry_clamped = False

        self.workspace = Ass2PgsWorkspaceWidget(
            settings=settings,
            apply_app_theme=False,
            parent=self,
        )
        self.setCentralWidget(self.workspace)
        clamp_window_to_screen(self, target_w=1180, target_h=740, min_w=920, min_h=600)

        if initial_paths:
            self.workspace.add_paths(initial_paths)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if not self._geometry_clamped:
            self._geometry_clamped = True
            clamp_window_to_screen(self, target_w=1180, target_h=740, min_w=920, min_h=600)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if self.workspace.is_busy():
            if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
                ans = QMessageBox.question(
                    self,
                    "Active Jobs Running",
                    "Subtitle conversion or build jobs are currently running. Cancel them and exit?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if ans != QMessageBox.StandardButton.Yes:
                    event.ignore()
                    return
            if not self.workspace.shutdown(timeout_ms=6000):
                event.ignore()
                return
        event.accept()


def _verify_runtime(settings: SettingsStore) -> int:
    """Verify required runtime dependencies and native `piliq`/`libimagequant` loading."""
    from ass2pgs_app.core.deps import inspect_dependencies
    from ass2pgs_app.core.paths import find_imagequant

    deps = inspect_dependencies(settings)
    missing_req = [d for d in deps if d.required and not d.ok]
    for dep in deps:
        tag = "OK" if dep.ok else ("FAIL" if dep.required else "WARN")
        print(f"[{tag}] {dep.name}: {dep.detail}", flush=True)

    liq_path = find_imagequant()
    piliq_ok = False
    piliq_detail = liq_path or "not found"
    try:
        from SUPer.optim import Quantizer

        piliq_ok = bool(Quantizer.init_piliq(qpath=liq_path))
        if piliq_ok and Quantizer._piliq is not None:
            piliq_detail = f"{Quantizer._piliq.lib_name} ({liq_path or 'auto'})"
    except Exception as exc:
        piliq_detail = f"error: {exc}"
        piliq_ok = False

    print(
        f"[{'OK' if piliq_ok else 'FAIL'}] piliq / libimagequant: {piliq_detail}",
        flush=True,
    )
    if missing_req or not piliq_ok:
        return 1
    return 0


def run_app(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ass2pgs-gui",
        description="ASS2PGS desktop GUI (SlateFrame UI) for Windows, Linux, and macOS.",
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        help="Optional .ass file(s) or directories to load on startup.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Instantiate the GUI, verify initialization, and exit 0 (smoke check).",
    )
    parser.add_argument(
        "--check-runtime",
        action="store_true",
        help="Instantiate the GUI, verify required runtime dependencies and libimagequant/piliq, and exit non-zero on failure.",
    )
    args = parser.parse_args(argv)

    configure_hidpi_environment()
    app = QApplication.instance()
    owns_app = app is None
    if app is None:
        app = QApplication(sys.argv[:1])
    app.setApplicationName("ASS2PGS")
    app.setOrganizationName("ASS2PGS")

    settings = SettingsStore()
    apply_theme(
        app,
        mode=str(settings.get_setting("theme", "dark")),
        scale_percent=_safe_scale(settings.get_setting("ui_scale", 100)),
    )

    init_paths = [Path(p) for p in args.inputs] if args.inputs else None
    window = MainWindow(settings=settings, initial_paths=init_paths)

    if args.check or args.check_runtime:
        window.show()
        app.processEvents()
        window.close()
        if args.check_runtime:
            return _verify_runtime(settings)
        return 0

    window.show()
    if owns_app:
        return int(app.exec())
    return 0
