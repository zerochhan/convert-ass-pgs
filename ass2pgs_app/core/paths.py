"""Qt-free cross-platform path resolution for Windows, Linux, and macOS."""

from __future__ import annotations

import ctypes.util
import os
import shutil
import sys
from pathlib import Path
from typing import Optional


def _augmented_path() -> str:
    """Include standard Homebrew / Windows install dirs missed by GUI launches."""
    base = os.environ.get("PATH", "")
    extras: list[str] = []
    if sys.platform == "darwin":
        extras.extend(["/opt/homebrew/bin", "/usr/local/bin"])
    elif sys.platform == "win32":
        extras.extend([
            r"C:\ffmpeg\bin",
            r"C:\Program Files\MKVToolNix",
            r"C:\Program Files (x86)\MKVToolNix",
            r"C:\msys64\ucrt64\bin",
        ])
    parts = [p for p in [base, *extras] if p]
    return os.pathsep.join(parts)


def _frozen_bundle_dirs() -> list[Path]:
    """Return candidate bundle directories when running inside a PyInstaller executable."""
    if not getattr(sys, "frozen", False):
        return []
    exe_dir = Path(sys.executable).resolve().parent
    dirs: list[Path] = [exe_dir / "bin", exe_dir]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        mp = Path(meipass).resolve()
        for d in (mp / "bin", mp):
            if d not in dirs:
                dirs.append(d)
    return dirs


def get_project_root() -> Path:
    """Return the repository root containing `ass2pgs.py` and `ass2bdnxml/`."""
    return Path(__file__).resolve().parents[2]


def get_config_dir(app_name: str = "ass2pgs") -> Path:
    """Return OS-standard per-user config directory (Windows/macOS/Linux)."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / app_name
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / app_name
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base_dir = Path(xdg) if xdg else (Path.home() / ".config")
    return base_dir / app_name


def get_settings_path() -> Path:
    return get_config_dir() / "settings.json"


def get_python_executable() -> Path:
    """Return project `.venv` python for the current platform, else current interpreter."""
    root = get_project_root()
    if sys.platform == "win32":
        candidates = [root / ".venv" / "Scripts" / "python.exe"]
    else:
        candidates = [root / ".venv" / "bin" / "python", root / ".venv" / "bin" / "python3"]
    for cand in candidates:
        if cand.is_file():
            return cand
    return Path(sys.executable)


def find_ass2bdnxml(custom_path: Optional[str | Path] = None) -> Optional[Path]:
    """Locate `ass2bdnxml` executable across custom override, repo build, local bin/, and PATH."""
    exe_name = "ass2bdnxml.exe" if sys.platform == "win32" else "ass2bdnxml"
    root = get_project_root()
    candidates: list[Path] = []
    if custom_path:
        candidates.append(Path(str(custom_path)).expanduser())
    if getattr(sys, "frozen", False):
        for d in _frozen_bundle_dirs():
            candidates.append(d / exe_name)
    candidates.extend([
        root / "ass2bdnxml" / "builddir" / exe_name,
        root / "bin" / exe_name,
    ])
    which = shutil.which("ass2bdnxml", path=_augmented_path())
    if which:
        candidates.append(Path(which))

    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def find_ffprobe(custom_path: Optional[str | Path] = None) -> Optional[Path]:
    """Locate `ffprobe` executable."""
    spath = _augmented_path()
    if custom_path:
        p = Path(str(custom_path)).expanduser()
        if p.is_file():
            return p.resolve()
        w = shutil.which(str(custom_path), path=spath)
        if w:
            return Path(w).resolve()
    w = shutil.which("ffprobe", path=spath)
    return Path(w).resolve() if w else None


def find_ffmpeg() -> Optional[Path]:
    w = shutil.which("ffmpeg", path=_augmented_path())
    return Path(w).resolve() if w else None


def find_mkvtoolnix() -> tuple[Optional[Path], Optional[Path]]:
    """Return `(mkvmerge_path, mkvextract_path)` if installed."""
    spath = _augmented_path()
    mm = shutil.which("mkvmerge", path=spath)
    me = shutil.which("mkvextract", path=spath)
    return (Path(mm).resolve() if mm else None, Path(me).resolve() if me else None)


def find_imagequant() -> Optional[str]:
    """Locate libimagequant shared library or pngquant binary across Windows/Linux/macOS."""
    root = get_project_root()
    candidates: list[str] = []
    if getattr(sys, "frozen", False):
        bundle_dirs = _frozen_bundle_dirs()
        if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
            for d in bundle_dirs:
                if d.is_dir():
                    try:
                        os.add_dll_directory(str(d))
                    except OSError:
                        pass
        for d in bundle_dirs:
            candidates.extend([
                str(d / "libimagequant.so"),
                str(d / "libimagequant.so.0.4"),
                str(d / "libimagequant.so.0"),
                str(d / "libimagequant.dylib"),
                str(d / "libimagequant.0.dylib"),
                str(d / "libimagequant.dll"),
                str(d / "imagequant.dll"),
            ])
    candidates.extend([
        # Linux
        "/usr/lib/libimagequant.so",
        "/usr/lib/libimagequant.so.0.4",
        "/usr/lib/libimagequant.so.0",
        "/usr/local/lib/libimagequant.so",
        "/usr/lib/x86_64-linux-gnu/libimagequant.so.0",
        "/usr/lib/aarch64-linux-gnu/libimagequant.so.0",
        "/usr/lib64/libimagequant.so.0",
        # macOS
        "/opt/homebrew/lib/libimagequant.dylib",
        "/opt/homebrew/lib/libimagequant.0.dylib",
        "/usr/local/lib/libimagequant.dylib",
        "/usr/local/lib/libimagequant.0.dylib",
        # Windows / repo bin / MSYS2
        str(root / "bin" / "imagequant.dll"),
        str(root / "bin" / "libimagequant.dll"),
        r"C:\msys64\ucrt64\bin\libimagequant.dll",
        # pngquant absolute locations
        "/usr/bin/pngquant",
        "/opt/homebrew/bin/pngquant",
        "/usr/local/bin/pngquant",
    ])
    for cand in candidates:
        if Path(cand).is_file():
            return cand
    found_lib = ctypes.util.find_library("imagequant")
    if found_lib:
        return found_lib
    spath = _augmented_path()
    for name in ("imagequant.dll", "libimagequant.dll", "pngquant"):
        found = shutil.which(name, path=spath)
        if found:
            return found
    return None
