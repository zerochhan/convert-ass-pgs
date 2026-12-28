"""Persistent JSON settings and role-keyed recent/pinned folder store."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Optional

from ass2pgs_app.core.paths import get_settings_path

DEFAULT_SETTINGS: dict[str, Any] = {
    "theme": "dark",
    "ui_scale": 100,
    "default_preset": "compact",
    "threads": 0,
    "max_width": 1920,
    "confirm_before_start": True,
    "ass2bdnxml_bin": "",
    "ffprobe_bin": "",
}


class SettingsStore:
    """Atomic JSON store for SlateFrame UI preferences and recent/pinned directories."""

    def __init__(self, path: Optional[Path] = None, max_recents: int = 10) -> None:
        self.path = Path(path) if path is not None else get_settings_path()
        self.max_recents = max(1, int(max_recents))
        self._data: dict[str, Any] = {
            "settings": dict(DEFAULT_SETTINGS),
            "recent_dirs": {},
            "pinned_dirs": [],
        }
        self.load()

    def load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        merged = dict(DEFAULT_SETTINGS)
        if isinstance(raw.get("settings"), dict):
            merged.update(raw["settings"])
        self._data["settings"] = merged
        recents = raw.get("recent_dirs")
        if isinstance(recents, dict):
            cleaned: dict[str, list[str]] = {}
            for role, items in recents.items():
                if isinstance(items, list):
                    cleaned[str(role)] = [str(x) for x in items if x][: self.max_recents]
            self._data["recent_dirs"] = cleaned
        pinned = raw.get("pinned_dirs")
        if isinstance(pinned, list):
            self._data["pinned_dirs"] = [str(x) for x in pinned if x]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._data, indent=2, ensure_ascii=False)
        fd, tmp_name = tempfile.mkstemp(prefix=".ass2pgs_cfg_", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def get_setting(self, key: str, default: Any = None) -> Any:
        return self._data["settings"].get(key, DEFAULT_SETTINGS.get(key, default))

    def set_setting(self, key: str, value: Any, autosave: bool = True) -> None:
        self._data["settings"][key] = value
        if autosave:
            self.save()

    def update_settings(self, values: dict[str, Any]) -> None:
        self._data["settings"].update(values)
        self.save()

    def remember(self, role: str, path_value: str | Path, autosave: bool = True) -> None:
        p = Path(str(path_value)).expanduser()
        folder = os.path.normpath(str(p.parent if p.is_file() else p))
        if not folder or folder == ".":
            return
        bucket: list[str] = list(self._data["recent_dirs"].get(role, []))
        bucket = [item for item in bucket if os.path.normpath(item) != folder]
        bucket.insert(0, folder)
        self._data["recent_dirs"][role] = bucket[: self.max_recents]
        if autosave:
            self.save()

    def recent(self, role: str) -> list[str]:
        return list(self._data["recent_dirs"].get(role, []))

    def last_dir(self, role: str) -> str:
        items = self.recent(role)
        for item in items:
            if Path(item).is_dir():
                return item
        return str(Path.home())

    def pinned(self) -> list[str]:
        return list(self._data["pinned_dirs"])

    def is_pinned(self, folder: str | Path) -> bool:
        norm = os.path.normpath(str(folder))
        return any(os.path.normpath(p) == norm for p in self._data["pinned_dirs"])

    def toggle_pin(self, folder: str | Path, autosave: bool = True) -> bool:
        s = os.path.normpath(str(folder))
        pins: list[str] = [os.path.normpath(p) for p in self._data["pinned_dirs"]]
        if s in pins:
            pins.remove(s)
            is_now_pinned = False
        else:
            pins.insert(0, s)
            is_now_pinned = True
        self._data["pinned_dirs"] = pins
        if autosave:
            self.save()
        return is_now_pinned
