"""Shared helper functions for ASS2PGS tests."""

from __future__ import annotations

from pathlib import Path


def make_ass_file(path: Path, script_info: str, garbage: str = "") -> Path:
    parts = ["[Script Info]", script_info.strip()]
    if garbage:
        parts.extend(["", "[Aegisub Project Garbage]", garbage.strip()])
    parts.extend([
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,Hello SlateFrame",
    ])
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return path
