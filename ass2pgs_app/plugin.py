"""video_suite.plugins entry point for embedding ASS2PGS inside a host launcher."""

from __future__ import annotations


class Ass2PgsToolPlugin:
    """Embeddable tool plugin descriptor compatible with sibling suite launchers."""

    plugin_id = "ass2pgs"
    display_name = "ASS to PGS (.sup)"
    ui_style = "slateframe"

    def create_widget(self, parent=None):
        from ass2pgs_app.core.settings import SettingsStore
        from ass2pgs_app.ui.workspace import Ass2PgsWorkspaceWidget

        return Ass2PgsWorkspaceWidget(settings=SettingsStore(), apply_app_theme=False, parent=parent)
