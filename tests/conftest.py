"""Shared pytest fixtures for offscreen Qt 6 and temporary ASS files."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from ass2pgs_app.core.settings import SettingsStore
from ass2pgs_app.ui.qt_compat import QApplication
from ass2pgs_app.ui.theme.styles import apply_theme


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _reset_theme_if_qapp():
    yield
    app = QApplication.instance()
    if isinstance(app, QApplication):
        apply_theme(app, mode="dark", scale_percent=100)
        app.processEvents()


@pytest.fixture
def tmp_settings(tmp_path: Path) -> SettingsStore:
    return SettingsStore(path=tmp_path / "settings.json")
