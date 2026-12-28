"""Cross-platform dependency diagnostics & install instructions."""

from __future__ import annotations

import importlib.util
import platform
import subprocess
import sys
from dataclasses import dataclass
from typing import Optional

from ass2pgs_app.core.paths import (
    find_ass2bdnxml,
    find_ffmpeg,
    find_ffprobe,
    find_imagequant,
    find_mkvtoolnix,
)
from ass2pgs_app.core.settings import SettingsStore

MIN_PYTHON: tuple[int, int] = (3, 12)
MAX_PYTHON_EXCLUSIVE: tuple[int, int] = (3, 15)


def is_python_supported(ver: Optional[tuple[int, int]] = None) -> bool:
    """Return True if *ver* (default: current runtime) is within [3.12, 3.15)."""
    v = sys.version_info[:2] if ver is None else ver[:2]
    return MIN_PYTHON <= v < MAX_PYTHON_EXCLUSIVE


@dataclass
class DependencyStatus:
    name: str
    required: bool
    ok: bool
    detail: str
    install_hint: str


def _has_module(mod_name: str) -> bool:
    return importlib.util.find_spec(mod_name) is not None


def _subprocess_kwargs() -> dict:
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def inspect_dependencies(settings: Optional[SettingsStore] = None) -> list[DependencyStatus]:
    """Audit Python, GUI binding, native renderer, SUPer encoder, and media tools."""
    results: list[DependencyStatus] = []

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_ok = is_python_supported(sys.version_info[:2])
    py_detail = f"{py_ver} ({platform.machine()})"
    if not py_ok:
        py_detail += " [unsupported: requires 3.12–3.14]"
    results.append(
        DependencyStatus(
            name="Python",
            required=True,
            ok=py_ok,
            detail=py_detail,
            install_hint="Install Python 3.12–3.14 (>=3.12,<3.15; 3.12 recommended) from python.org or your package manager.",
        )
    )

    qt_name = "PySide6" if _has_module("PySide6") else ("PyQt6" if _has_module("PyQt6") else "")
    results.append(
        DependencyStatus(
            name="Qt 6 GUI (PySide6 / PyQt6)",
            required=True,
            ok=bool(qt_name),
            detail=f"{qt_name} installed" if qt_name else "Not found",
            install_hint='pip install "PySide6>=6.6.0,<6.13"  (or run: python install.py)',
        )
    )

    custom_a2b = settings.get_setting("ass2bdnxml_bin", "") if settings else ""
    a2b_path = find_ass2bdnxml(custom_a2b or None)
    a2b_ok = False
    a2b_detail = "Not found"
    if a2b_path is not None:
        try:
            res = subprocess.run(
                [str(a2b_path), "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                **_subprocess_kwargs(),
            )
            a2b_ok = res.returncode == 0
            a2b_detail = f"{a2b_path}" if a2b_ok else f"Exit code {res.returncode} ({a2b_path})"
        except OSError as exc:
            a2b_detail = f"Unrunnable: {exc}"
    results.append(
        DependencyStatus(
            name="ass2bdnxml (libass renderer)",
            required=True,
            ok=a2b_ok,
            detail=a2b_detail,
            install_hint="Install libass, libpng, libimagequant, meson, ninja; then run: python install.py",
        )
    )

    super_mods = ("SUPer", "PIL", "numpy", "cv2", "piliq", "brule", "scenaristream")
    missing_super = [m for m in super_mods if not _has_module(m)]
    results.append(
        DependencyStatus(
            name="SUPer PGS Encoder",
            required=True,
            ok=not missing_super,
            detail="All modules ready" if not missing_super else f"Missing: {', '.join(missing_super)}",
            install_hint="python install.py --repair  (or pip install -r requirements.txt)",
        )
    )

    quant = find_imagequant()
    results.append(
        DependencyStatus(
            name="libimagequant / pngquant",
            required=False,
            ok=quant is not None,
            detail=quant if quant else "Not found (will fall back to built-in quantizer)",
            install_hint="Linux: libimagequant | macOS: brew install libimagequant pngquant | Win: pngquant / imagequant.dll",
        )
    )

    custom_fp = settings.get_setting("ffprobe_bin", "") if settings else ""
    fp = find_ffprobe(custom_fp or None)
    ff = find_ffmpeg()
    results.append(
        DependencyStatus(
            name="ffprobe / ffmpeg",
            required=False,
            ok=fp is not None,
            detail=(f"ffprobe: {fp}" + (f" | ffmpeg: ok" if ff else "")) if fp else "Not found (manual/ASS Res & FPS only)",
            install_hint="Linux: ffmpeg | macOS: brew install ffmpeg | Win: winget install Gyan.FFmpeg",
        )
    )

    mm, me = find_mkvtoolnix()
    results.append(
        DependencyStatus(
            name="MKVToolNix (font extract)",
            required=False,
            ok=bool(mm and me),
            detail=f"mkvmerge & mkvextract ready" if (mm and me) else "Not found (MKV font extraction disabled)",
            install_hint="Linux: mkvtoolnix-cli | macOS: brew install mkvtoolnix | Win: winget install MoritzBunkus.MKVToolNix",
        )
    )

    return results


def platform_install_instructions() -> dict[str, str]:
    """Return copy-paste setup instructions for Windows, Linux, and macOS (single source)."""
    return {
        "Linux": (
            "# Requires Python 3.12-3.14 (>=3.12,<3.15; 3.12 recommended)\n"
            "# Arch / CachyOS\n"
            "sudo pacman -S git libass libpng libimagequant meson ninja gcc pkgconf ffmpeg mkvtoolnix-cli pngquant\n\n"
            "# Debian / Ubuntu\n"
            "sudo apt install git libass-dev libpng-dev libimagequant-dev meson ninja-build build-essential pkg-config ffmpeg mkvtoolnix pngquant libgl1 libxcb-cursor0\n\n"
            "# Fedora\n"
            "sudo dnf install git libass-devel libpng-devel libimagequant-devel meson ninja-build gcc pkgconf-pkg-config ffmpeg mkvtoolnix pngquant\n\n"
            "# First-time Python & renderer setup (or --repair after Python updates)\n"
            "python3 install.py\n"
            "./launch_gui.sh"
        ),
        "macOS": (
            "# Homebrew (Apple Silicon & Intel — Python 3.12-3.14 supported)\n"
            "brew install git python@3.12 libass libpng libimagequant meson ninja pkg-config ffmpeg mkvtoolnix pngquant\n\n"
            "# First-time Python & renderer setup (or --repair after Python updates)\n"
            "python3 install.py\n"
            "./launch_gui.sh"
        ),
        "Windows": (
            "# 1. Install Git, Python 3.12-3.14 (>=3.12,<3.15) + media tools (winget)\n"
            "winget install Git.Git Python.Python.3.12 Gyan.FFmpeg MoritzBunkus.MKVToolNix\n\n"
            "# 2. Build ass2bdnxml (MSYS2 UCRT64 shell — optional if using prebuilt bin\\ass2bdnxml.exe)\n"
            "pacman -S mingw-w64-ucrt-x86_64-{gcc,meson,ninja,pkgconf,libass,libpng,libimagequant}\n"
            "meson setup ass2bdnxml/builddir ass2bdnxml && ninja -C ass2bdnxml/builddir\n\n"
            "# 3. First-time Python setup & launch (PowerShell / cmd)\n"
            "py -3.12 install.py\n"
            "launch_gui.bat"
        ),
    }
