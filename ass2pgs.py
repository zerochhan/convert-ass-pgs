#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
ASS to PGS (.sup) Subtitle Converter
====================================
Converts Advanced SubStation Alpha (.ass) subtitles into Blu-ray / MKV / MP4
compatible HDMV Presentation Graphic Stream (.sup) files using libass
(ass2bdnxml) + SUPer, while:
  - Preserving ASS styles, custom/MKV-embedded fonts, and vector drawings (\p1+)
  - Supporting non-standard cropped video resolutions (e.g. 1920x818, 1920x888)
    without aspect-ratio squishing or off-screen clipping
  - Offering two streamlined presets:
      [1] compact (default): skips karaoke & fade bloat with RLE compression
      [2] quality: includes karaoke and all ASS effects
  - Displaying real-time Rich progress tables and interactive defaults preview.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import Callable, Optional

__version__ = "2.0.0"


def _configure_utf8_stdio() -> None:
    """Ensure UTF-8 console codepage and stdio streams on Windows to avoid cp1252 crashes."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception:
            pass
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


if __name__ == "__main__":
    import multiprocessing as _mp

    _mp.freeze_support()
    _configure_utf8_stdio()
    if len(sys.argv) >= 2 and sys.argv[1] == "--_super-cli":
        if not getattr(sys, "frozen", False):
            _super_dir = Path(__file__).resolve().parent / "ass2bdnxml" / "SUPer"
            if _super_dir.is_dir() and str(_super_dir) not in sys.path:
                sys.path.insert(0, str(_super_dir))
        import supercli

        sys.exit(supercli.main(sys.argv[2:]))

_RICH_UI_DIR = next(
    (p / "_shared" / "rich-ui" for p in Path(__file__).resolve().parents if (p / "_shared" / "rich-ui" / "rich_ui.py").is_file()),
    Path.home() / "projects" / "_shared" / "rich-ui",
)
if _RICH_UI_DIR.is_dir() and str(_RICH_UI_DIR) not in sys.path:
    sys.path.insert(0, str(_RICH_UI_DIR))

try:
    import rich_ui as _rich_ui  # type: ignore[import-not-found]
    _rich_ui.ensure_rich(
        non_interactive=(
            "-y" in sys.argv
            or "--non-interactive" in sys.argv
            or sys.stdin is None
            or not sys.stdin.isatty()
        )
    )
    box, Console, Live, _escape, Panel, Table, Text = _rich_ui.get_rich_symbols()
except ImportError:
    class _FallbackRichUI:
        """Minimal standalone fallback when shared rich_ui module is absent (e.g. GitHub clone)."""

        @staticmethod
        def select(message: str, options, *, default=None, cancel_value=None, **_kwargs):
            print(f"\n{message}")
            default_idx = 0
            for i, opt in enumerate(options, 1):
                val, label, hint = (opt[0], opt[1], opt[2] if len(opt) > 2 else "")
                if val == default:
                    default_idx = i - 1
                mark = " (default)" if val == default else ""
                extra = f" — {hint}" if hint else ""
                print(f"  {i}. {label}{extra}{mark}")
            while True:
                try:
                    raw = input(f"Choice [1-{len(options)}, Enter={default_idx + 1}]: ").strip()
                except EOFError:
                    return options[default_idx][0]
                if not raw:
                    return options[default_idx][0]
                if raw.lower() in ("q", "quit", "cancel"):
                    if cancel_value is not None:
                        return cancel_value
                    raise KeyboardInterrupt
                if raw.isdigit():
                    idx = int(raw) - 1
                    if 0 <= idx < len(options):
                        return options[idx][0]
                for opt in options:
                    if str(opt[0]).lower() == raw.lower() or str(opt[1]).lower() == raw.lower():
                        return opt[0]
                print(f"  Invalid choice '{raw}'. Enter a number 1-{len(options)}.")

        @staticmethod
        def text(message: str, *, default: str = "", placeholder: str = "", allow_empty: bool = True, **_kwargs) -> str:
            hint = f" [{default}]" if default else (f" ({placeholder})" if placeholder else "")
            while True:
                try:
                    raw = input(f"{message}{hint}: ")
                except EOFError:
                    return default
                val = raw if raw != "" else default
                if not allow_empty and not val.strip():
                    print("  Value cannot be empty.")
                    continue
                return val

    _rich_ui = _FallbackRichUI()  # type: ignore[assignment]
    try:
        from rich import box  # type: ignore[import-not-found]
        from rich.console import Console  # type: ignore[import-not-found]
        from rich.live import Live  # type: ignore[import-not-found]
        from rich.markup import escape as _escape  # type: ignore[import-not-found]
        from rich.panel import Panel  # type: ignore[import-not-found]
        from rich.table import Table  # type: ignore[import-not-found]
        from rich.text import Text  # type: ignore[import-not-found]
    except ImportError:
        _RICH_STYLE_TAG_RE = re.compile(
            r"\[/?(?:bold|dim|italic|underline|cyan|bright_cyan|green|bright_green|"
            r"yellow|red|magenta|white|grey23|bright_black|color\(\d+\))"
            r"(?:\s+(?:bold|dim|italic|underline|cyan|bright_cyan|green|bright_green|"
            r"yellow|red|magenta|white|grey23|bright_black|color\(\d+\)))*\]"
        )

        def _strip_rich_tags(s: str) -> str:
            return _RICH_STYLE_TAG_RE.sub("", str(s)).replace("\\[", "[")

        class _BoxFallback:
            ROUNDED = None
            SIMPLE_HEAD = None

        class _TextFallback:
            def __init__(self, text: str = "", style: str = ""):
                self._parts: list[str] = [str(text)] if text else []

            def append(self, text: str, style: str = "") -> None:
                self._parts.append(str(text))

            def __str__(self) -> str:
                return "".join(self._parts)

        class _TableFallback:
            def __init__(self, *args, **kwargs):
                self.rows: list[tuple[str, ...]] = []

            def add_column(self, *args, **kwargs) -> None:
                pass

            def add_row(self, *vals) -> None:
                self.rows.append(tuple(_strip_rich_tags(str(v)) for v in vals))

            def __str__(self) -> str:
                return "\n".join("  ".join(r) for r in self.rows)

        class _PanelFallback:
            def __init__(self, renderable, title: str = "", **_kwargs):
                self.renderable = renderable
                self.title = _strip_rich_tags(title)

            def __str__(self) -> str:
                return f"=== {self.title} ===\n{self.renderable}\n"

        class _ConsoleFallback:
            def __init__(self, *args, **kwargs):
                self._file = kwargs.get("file")

            def print(self, *args, **_kwargs) -> None:
                if sys.stdout is None and self._file is None:
                    return
                try:
                    print(*[_strip_rich_tags(str(a)) for a in args], file=self._file)
                except Exception:
                    pass

        class _LiveFallback:
            def __init__(self, renderable=None, **_kwargs):
                self._last = ""

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def update(self, renderable) -> None:
                s = str(renderable)
                if s != self._last:
                    self._last = s
                    print(s, flush=True)

        box = _BoxFallback()
        Console = _ConsoleFallback
        Live = _LiveFallback
        _escape = lambda s: str(s).replace("[", "\\[")
        Panel = _PanelFallback
        Table = _TableFallback
        Text = _TextFallback

rich_ui = _rich_ui

try:
    import readline
    import glob as _glob

    def _path_completer(text: str, state: int) -> Optional[str]:
        expanded = os.path.expanduser(os.path.expandvars(text))
        matches = _glob.glob(expanded + "*")
        results = [m + (os.sep if os.path.isdir(m) else "") for m in matches]
        return results[state] if state < len(results) else None

    readline.set_completer_delims("\t\n;")
    readline.set_completer(_path_completer)
    if "libedit" in (readline.__doc__ or ""):
        readline.parse_and_bind("bind ^I rl_complete")
    else:
        readline.parse_and_bind("tab: complete")
except Exception:
    pass


PROJECT_DIR = Path(__file__).resolve().parent
ASS2BDNXML_DIR = PROJECT_DIR / "ass2bdnxml"
_A2B_EXE_NAME = "ass2bdnxml.exe" if sys.platform == "win32" else "ass2bdnxml"
ASS2BDNXML_BIN = ASS2BDNXML_DIR / "builddir" / _A2B_EXE_NAME
SUPER_CLI = ASS2BDNXML_DIR / "SUPer" / "supercli.py"
VENV_PYTHON = (
    PROJECT_DIR / ".venv" / "Scripts" / "python.exe"
    if sys.platform == "win32"
    else PROJECT_DIR / ".venv" / "bin" / "python"
)


class ConversionCancelledError(RuntimeError):
    """Raised when a subtitle conversion job is cooperatively cancelled."""


def _subprocess_kwargs(capture: bool = True, new_group: bool = False) -> dict:
    """Return platform-specific subprocess flags (no popup console on Windows; group kill support)."""
    kwargs: dict = {}
    if sys.platform == "win32":
        flags = 0
        if capture:
            flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if new_group:
            flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        if flags:
            kwargs["creationflags"] = flags
    elif new_group:
        kwargs["start_new_session"] = True
    return kwargs


def _terminate_process(proc: Optional[subprocess.Popen]) -> None:
    """Terminate a child subprocess and any descendants (e.g. SUPer multiprocessing workers)."""
    if proc is None or proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4.0,
                **_subprocess_kwargs(capture=True),
            )
        else:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGTERM)
            try:
                proc.wait(timeout=2.5)
            except subprocess.TimeoutExpired:
                os.killpg(pgid, signal.SIGKILL)
                proc.wait(timeout=2.0)
    except Exception:
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=1.5)
            except Exception:
                pass

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".m4v", ".webm", ".avi", ".ts", ".m2ts", ".mov"}
FONT_EXTENSIONS = {".ttf", ".otf", ".ttc", ".woff", ".woff2"}

# Displayed FPS options include both standard whole-number and NTSC fractional rates.
DISPLAY_FPS_OPTIONS = "23.976, 24, 25, 29.97, 30, 50, 59.94, 60"

# HDMV PGS native PCS frame rates (30 snaps cleanly to 29.97 / 30000/1001 per PGS spec).
VALID_PGS_FPS: list[tuple[str, float]] = [
    ("23.976", 24000 / 1001),
    ("24", 24.0),
    ("25", 25.0),
    ("29.97", 30000 / 1001),
    ("50", 50.0),
    ("59.94", 60000 / 1001),
    ("60", 60.0),
]

KARAOKE_EFFECT_EXACT = {
    "fx",
    "karaoke",
    "kara",
    "kfx",
    "pyonfx",
    "nyufx",
    "template",
    "code",
    "furigana",
}
KARAOKE_EFFECT_PREFIXES = ("fx ", "fx;", "fx:", "kara", "kfx", "template", "code")
KARAOKE_FX_STYLE_TOKENS = {
    "kfx",
    "kara_fx",
    "kara-fx",
    "karaokefx",
    "karaoke_fx",
    "karaoke-fx",
    "op_fx",
    "op-fx",
    "ed_fx",
    "ed-fx",
    "op_kfx",
    "ed_kfx",
    "pyonfx",
    "nyufx",
    "particles",
    "furigana",
}

LANGUAGE_MAP = {
    "en": "eng",
    "eng": "eng",
    "english": "eng",
    "zh": "zho",
    "chs": "zho",
    "cht": "zho",
    "chi": "zho",
    "zho": "zho",
    "cn": "zho",
    "ja": "jpn",
    "jp": "jpn",
    "jpn": "jpn",
    "ko": "kor",
    "kr": "kor",
    "kor": "kor",
    "es": "spa",
    "spa": "spa",
    "fr": "fra",
    "fra": "fra",
    "fre": "fra",
    "de": "deu",
    "ger": "deu",
    "deu": "deu",
    "pt": "por",
    "por": "por",
    "ru": "rus",
    "rus": "rus",
    "it": "ita",
    "ita": "ita",
    "ar": "ara",
    "ara": "ara",
    "id": "ind",
    "ind": "ind",
    "vi": "vie",
    "vie": "vie",
    "th": "tha",
    "tha": "tha",
}

TAG_BLOCK_RE = re.compile(r"\{([^}]*)\}")
KARAOKE_TAG_RE = re.compile(r"\\(?:k[fot]?|K)\s*-?\d+(?:\.\d+)?")
FADE_TAG_RE = re.compile(r"\\fade?\s*\([^)]*\)")

class _NullIO:
    encoding = "utf-8"

    def write(self, s: str) -> int:
        return len(s)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False


def _create_console():
    _configure_utf8_stdio()
    if sys.stdout is None or sys.stderr is None:
        try:
            return Console(file=_NullIO(), safe_box=True, legacy_windows=False)
        except TypeError:
            return Console(file=_NullIO())
    kwargs: dict = {"safe_box": True}
    if sys.platform == "win32":
        is_tty = False
        try:
            is_tty = bool(sys.stdout.isatty())
        except Exception:
            is_tty = False
        if not is_tty:
            kwargs["legacy_windows"] = False
    try:
        return Console(**kwargs)
    except TypeError:
        try:
            return Console()
        except Exception:
            return Console(file=_NullIO())
    except Exception:
        return Console(file=_NullIO())


def _safe_console_print(*args, **kwargs) -> None:
    try:
        console.print(*args, **kwargs)
    except Exception:
        pass


console = _create_console()


@dataclass
class VideoInfo:
    path: Path
    width: int
    height: int
    sar_num: int = 1
    sar_den: int = 1
    fps_str: str = "25"
    fps_float: float = 25.0
    bt_matrix: Optional[int] = None

    @property
    def display_dims(self) -> tuple[int, int]:
        w, h = self.width, self.height
        if self.sar_num > 0 and self.sar_den > 0 and self.sar_num != self.sar_den:
            w = int(round(w * self.sar_num / self.sar_den))
        return w, h


@dataclass
class AssMetadata:
    play_res_x: int = 0
    play_res_y: int = 0
    layout_res_x: int = 0
    layout_res_y: int = 0
    inbuilt_fps_str: Optional[str] = None
    inbuilt_fps_val: Optional[float] = None
    inbuilt_fps_key: Optional[str] = None
    ycbcr_matrix: Optional[int] = None
    ycbcr_raw: Optional[str] = None
    dialogue_count: int = 0
    karaoke_fx_count: int = 0
    inline_k_count: int = 0
    vector_count: int = 0
    fade_count: int = 0


@dataclass
class ResolvedTarget:
    canvas_w: int
    canvas_h: int
    res_source: str
    fps_str: str
    fps_val: float
    fps_source: str
    bt_matrix: int
    bt_source: str
    vid_info: Optional[VideoInfo]
    ass_meta: AssMetadata


@dataclass
class PreprocessStats:
    kept_events: int = 0
    skipped_karaoke_fx: int = 0
    skipped_swarm_events: int = 0
    stripped_k_lines: int = 0
    stripped_fades: int = 0


@dataclass
class CompressionPreset:
    name: str
    label: str
    description: str
    skip_karaoke: bool
    strip_fades: bool
    downsample_base: int
    quantizer: int
    liq_quality: int
    liq_dither: int
    liq_speed: int
    max_colors: int
    prefer_normal: bool
    compression: int
    acqrate: int
    extra_acq: int


PRESETS: dict[str, CompressionPreset] = {
    "compact": CompressionPreset(
        name="compact",
        label="[1] compact",
        description="No karaoke, skips fade bloat, RLE compressed (preserves styles & vectors)",
        skip_karaoke=True,
        strip_fades=True,
        downsample_base=1,
        quantizer=3,
        liq_quality=85,
        liq_dither=0,
        liq_speed=4,
        max_colors=64,
        prefer_normal=True,
        compression=65,
        acqrate=100,
        extra_acq=0,
    ),
    "quality": CompressionPreset(
        name="quality",
        label="[2] quality",
        description="Includes karaoke and all ASS effects (fades, animations, higher palette)",
        skip_karaoke=False,
        strip_fades=False,
        downsample_base=0,
        quantizer=3,
        liq_quality=92,
        liq_dither=15,
        liq_speed=4,
        max_colors=192,
        prefer_normal=True,
        compression=80,
        acqrate=100,
        extra_acq=1,
    ),
}


@dataclass
class FileJobState:
    ass_path: Path
    info_label: str
    progress: float = 0.0
    status: str = "Queued"
    state_kind: str = "queued"  # queued | processing | done | failed
    start_time: Optional[float] = None
    elapsed: float = 0.0
    size_mb: Optional[float] = None
    error_msg: str = ""


def clean_user_path(raw: str) -> Path:
    """Clean paths pasted/dragged into terminal (quotes, backslash-escaped spaces on POSIX, ~)."""
    s = raw.strip()
    if not s:
        return Path("")
    if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
        s = s[1:-1]
    elif os.name != "nt":
        try:
            parts = shlex.split(s, posix=True)
            if len(parts) == 1:
                s = parts[0]
        except ValueError:
            pass
    return Path(os.path.expandvars(os.path.expanduser(s))).resolve()


def snap_fps(fps_val: float) -> tuple[str, float]:
    """Snap any frame rate float (including whole numbers like 24, 25, 30, 60) to PGS FPS."""
    best_name, best_val = min(VALID_PGS_FPS, key=lambda item: abs(item[1] - fps_val))
    return best_name, best_val


def normalize_canvas_dims(width: int, height: int, max_width: int = 1920) -> tuple[int, int]:
    """
    Compute even-aligned PGS canvas dimensions that preserve exact display aspect ratio
    (e.g. 1920x818, 1920x888, 3840x1636 -> 1920x818) without exceeding PGS object buffers.
    """
    w, h = int(width), int(height)
    if w <= 0 or h <= 0:
        return 1920, 1080

    if w < 720 and h < 576:
        scale = min(1920.0 / w, 1080.0 / h)
        w = int(round(w * scale))
        h = int(round(h * scale))

    if max_width > 0 and w > max_width:
        scale = max_width / float(w)
        w = max_width
        h = int(round(h * scale))

    w = max(32, min(4096, w + (w % 2)))
    h = max(32, min(4096, h + (h % 2)))
    return w, h


def format_video_arg(width: int, height: int) -> str:
    if (width, height) == (1920, 1080):
        return "1080p"
    if (width, height) == (1280, 720):
        return "720p"
    return f"{width}x{height}"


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


def _register_frozen_dll_dirs() -> None:
    """Register bundled Windows DLL directories for ctypes/piliq before loading native libs."""
    if sys.platform == "win32" and getattr(sys, "frozen", False) and hasattr(os, "add_dll_directory"):
        for d in _frozen_bundle_dirs():
            if d.is_dir():
                try:
                    os.add_dll_directory(str(d))
                except OSError:
                    pass


def find_imagequant() -> Optional[str]:
    """Locate libimagequant shared library or pngquant binary across Windows/Linux/macOS."""
    import ctypes.util

    candidates: list[str] = []
    if getattr(sys, "frozen", False):
        _register_frozen_dll_dirs()
        for d in _frozen_bundle_dirs():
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
        "/usr/lib/libimagequant.so",
        "/usr/lib/libimagequant.so.0.4",
        "/usr/lib/libimagequant.so.0",
        "/usr/local/lib/libimagequant.so",
        "/usr/lib/x86_64-linux-gnu/libimagequant.so.0",
        "/usr/lib/aarch64-linux-gnu/libimagequant.so.0",
        "/usr/lib64/libimagequant.so.0",
        "/opt/homebrew/lib/libimagequant.dylib",
        "/opt/homebrew/lib/libimagequant.0.dylib",
        "/usr/local/lib/libimagequant.dylib",
        "/usr/local/lib/libimagequant.0.dylib",
        str(PROJECT_DIR / "bin" / "imagequant.dll"),
        str(PROJECT_DIR / "bin" / "libimagequant.dll"),
        r"C:\msys64\ucrt64\bin\libimagequant.dll",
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


def ensure_ass2bdnxml_binary(custom_bin: Optional[Path] = None) -> Path:
    """Verify ass2bdnxml runs cleanly across Windows/Linux/macOS; rebuild if toolchain is present."""
    candidates: list[Path] = []
    if custom_bin is not None:
        candidates.append(Path(custom_bin))
    if getattr(sys, "frozen", False):
        _register_frozen_dll_dirs()
        for d in _frozen_bundle_dirs():
            candidates.append(d / _A2B_EXE_NAME)
    candidates.extend([
        ASS2BDNXML_BIN,
        PROJECT_DIR / "bin" / _A2B_EXE_NAME,
    ])
    sys_bin = shutil.which("ass2bdnxml", path=_augmented_path())
    if sys_bin:
        candidates.append(Path(sys_bin))

    for cand in candidates:
        if cand.is_file():
            try:
                res = subprocess.run(
                    [str(cand), "--version"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    **_subprocess_kwargs(capture=True),
                )
                if res.returncode == 0:
                    return cand
            except OSError:
                continue

    if not getattr(sys, "frozen", False) and ASS2BDNXML_DIR.is_dir() and shutil.which("meson") and shutil.which("ninja"):
        _safe_console_print("[cyan][setup][/cyan] Building ass2bdnxml against current system libraries...")
        builddir = ASS2BDNXML_DIR / "builddir"
        if builddir.exists():
            rc = subprocess.run(
                ["meson", "setup", "--reconfigure", str(builddir), str(ASS2BDNXML_DIR)],
                **_subprocess_kwargs(capture=False),
            )
            if rc.returncode != 0:
                subprocess.run(
                    ["meson", "setup", "--wipe", str(builddir), str(ASS2BDNXML_DIR)],
                    check=True,
                    **_subprocess_kwargs(capture=False),
                )
        else:
            subprocess.run(
                ["meson", "setup", str(builddir), str(ASS2BDNXML_DIR)],
                check=True,
                **_subprocess_kwargs(capture=False),
            )
        subprocess.run(["ninja", "-C", str(builddir)], check=True, **_subprocess_kwargs(capture=False))
        if ASS2BDNXML_BIN.is_file():
            return ASS2BDNXML_BIN

    raise FileNotFoundError(
        "ass2bdnxml binary not found or failed to run. "
        "Run 'python install.py' or install libass + libpng + libimagequant + meson + ninja "
        "(see README.md for Windows/Linux/macOS instructions)."
    )


def get_super_python() -> str:
    if VENV_PYTHON.exists():
        return str(VENV_PYTHON)
    return sys.executable


@lru_cache(maxsize=128)
def _probe_video_cached(video_path_str: str, ffprobe_exe: str = "") -> Optional[VideoInfo]:
    """Probe video resolution, SAR, frame rate, and BT matrix via ffprobe (cached)."""
    video_path = Path(video_path_str)
    exe = ffprobe_exe or (shutil.which("ffprobe", path=_augmented_path()) or "")
    if not exe or not video_path.is_file():
        return None
    cmd = [
        exe,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height,sample_aspect_ratio,r_frame_rate,avg_frame_rate,color_space",
        "-of",
        "json",
        str(video_path),
    ]
    try:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
            **_subprocess_kwargs(capture=True),
        )
        data = json.loads(res.stdout)
        streams = data.get("streams", [])
        if not streams:
            return None
        st = streams[0]
        w = int(st.get("width", 0))
        h = int(st.get("height", 0))
        if w <= 0 or h <= 0:
            return None

        sar_num, sar_den = 1, 1
        sar_str = st.get("sample_aspect_ratio", "1:1") or "1:1"
        if ":" in sar_str:
            sn, sd = sar_str.split(":", 1)
            if sn.isdigit() and sd.isdigit() and int(sn) > 0 and int(sd) > 0:
                sar_num, sar_den = int(sn), int(sd)

        fps_float = 25.0
        for rate_key in ("r_frame_rate", "avg_frame_rate"):
            r_str = st.get(rate_key, "")
            if r_str and r_str != "0/0":
                try:
                    val = float(Fraction(r_str))
                    if 10.0 <= val <= 120.0:
                        fps_float = val
                        break
                except (ValueError, ZeroDivisionError):
                    pass
        fps_str, snapped_val = snap_fps(fps_float)

        cs = (st.get("color_space") or "").lower()
        bt: Optional[int]
        if "2020" in cs:
            bt = 2020
        elif "601" in cs or "170m" in cs or "470bg" in cs:
            bt = 601
        elif "709" in cs:
            bt = 709
        else:
            bt = None

        return VideoInfo(
            path=video_path,
            width=w,
            height=h,
            sar_num=sar_num,
            sar_den=sar_den,
            fps_str=fps_str,
            fps_float=snapped_val,
            bt_matrix=bt,
        )
    except Exception:
        return None


def probe_video(video_path: Path, ffprobe_bin: Optional[str | Path] = None) -> Optional[VideoInfo]:
    """Probe video resolution, SAR, frame rate, and BT matrix via ffprobe."""
    exe = ""
    if ffprobe_bin:
        fp = Path(str(ffprobe_bin)).expanduser()
        exe = str(fp) if fp.is_file() else (shutil.which(str(ffprobe_bin), path=_augmented_path()) or "")
    return _probe_video_cached(str(video_path.resolve()), exe)


def _strip_lang_suffix(stem: str) -> str:
    parts = stem.rsplit(".", 1)
    if len(parts) == 2 and parts[1].lower() in LANGUAGE_MAP:
        return parts[0]
    return stem


def _extract_episode_token(name: str) -> Optional[str]:
    m = re.search(r"(?:s\d+e|ep(?:isode)?\s*|-\s*|\b)(\d{1,4})\b", name, re.IGNORECASE)
    return m.group(1).lstrip("0") or "0" if m else None


def find_companion_video(
    ass_path: Path,
    video_hint: Optional[Path] = None,
    ffprobe_bin: Optional[str | Path] = None,
) -> Optional[VideoInfo]:
    """Match an .ass file to its companion video file to get fallback dimensions, FPS, BT & MKV fonts."""
    if video_hint is not None:
        if video_hint.is_file():
            return probe_video(video_hint, ffprobe_bin=ffprobe_bin)
        search_dirs = [video_hint]
    else:
        search_dirs = [ass_path.parent]

    candidates: list[Path] = []
    for d in search_dirs:
        if d.is_dir():
            candidates.extend(
                sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS)
            )
    if not candidates:
        return None

    ass_stem = ass_path.stem.lower()
    base_stem = _strip_lang_suffix(ass_path.stem).lower()

    # 1. Exact stem matches first
    for vid in candidates:
        vs = vid.stem.lower()
        if vs == ass_stem or vs == base_stem:
            info = probe_video(vid, ffprobe_bin=ffprobe_bin)
            if info:
                return info

    # 2. Boundary-safe prefix matches (longest first so "Show - 1" never steals "Show - 10")
    prefix_matches: list[Path] = []
    for vid in candidates:
        vs = vid.stem.lower()
        if ass_stem.startswith(vs) and (len(ass_stem) == len(vs) or not ass_stem[len(vs)].isalnum()):
            prefix_matches.append(vid)
        elif vs.startswith(base_stem) and (len(vs) == len(base_stem) or not vs[len(base_stem)].isalnum()):
            prefix_matches.append(vid)
    for vid in sorted(prefix_matches, key=lambda p: len(p.stem), reverse=True):
        info = probe_video(vid, ffprobe_bin=ffprobe_bin)
        if info:
            return info

    if len(candidates) == 1:
        return probe_video(candidates[0], ffprobe_bin=ffprobe_bin)

    ep_tok = _extract_episode_token(base_stem)
    if ep_tok is not None:
        ep_matches = [v for v in candidates if _extract_episode_token(v.stem) == ep_tok]
        if len(ep_matches) == 1:
            return probe_video(ep_matches[0], ffprobe_bin=ffprobe_bin)

    return None


def detect_language_code(ass_path: Path) -> str:
    parts = ass_path.stem.split(".")
    if len(parts) >= 2:
        code = LANGUAGE_MAP.get(parts[-1].lower())
        if code:
            return code
    return "und"


def read_ass_text(ass_path: Path) -> str:
    raw = ass_path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    for enc in ("utf-8", "gb18030", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_ass_time_sec(ts: str) -> float:
    try:
        h, m, s = ts.strip().split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    except Exception:
        return 0.0


def _is_karaoke_fx(effect_low: str, style_low: str, actor_low: str) -> bool:
    if effect_low in KARAOKE_EFFECT_EXACT or effect_low.startswith(KARAOKE_EFFECT_PREFIXES):
        return True
    norm_style = style_low.replace(" ", "_")
    norm_actor = actor_low.replace(" ", "_")
    return norm_style in KARAOKE_FX_STYLE_TOKENS or norm_actor in KARAOKE_FX_STYLE_TOKENS


def parse_fps_value(raw: str) -> Optional[tuple[str, float]]:
    """Parse float, int, or rational FPS strings (e.g. '23.976', '24000/1001', '25 fps')."""
    s = raw.strip().lower().removesuffix("fps").strip()
    if not s:
        return None
    try:
        val = float(Fraction(s)) if "/" in s else float(s)
        if 10.0 <= val <= 120.0:
            return snap_fps(val)
    except (ValueError, ZeroDivisionError):
        pass
    return None


ASS_FPS_HEADER_KEYS = {
    "fps",
    "framerate",
    "frame rate",
    "video fps",
    "video framerate",
    "video frame rate",
}


def inspect_ass(ass_path: Path) -> AssMetadata:
    """Quick scan of ASS inbuilt resolution, FPS, YCbCr matrix, and event statistics."""
    meta = AssMetadata()
    text = read_ass_text(ass_path)
    section = ""
    idx_effect = 8
    idx_style = 3
    idx_name = 4
    idx_text = 9

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line.lower()
            continue
        if section != "[events]":
            if section in ("", "[script info]", "[aegisub project garbage]"):
                if line.startswith((";", "!")):
                    continue
                if ":" in line:
                    raw_key, raw_val = line.split(":", 1)
                    key = raw_key.strip().lower()
                    val = raw_val.strip()
                    if key == "playresx" and val.isdigit() and int(val) > 0:
                        meta.play_res_x = int(val)
                    elif key == "playresy" and val.isdigit() and int(val) > 0:
                        meta.play_res_y = int(val)
                    elif key == "layoutresx" and val.isdigit() and int(val) > 0:
                        meta.layout_res_x = int(val)
                    elif key == "layoutresy" and val.isdigit() and int(val) > 0:
                        meta.layout_res_y = int(val)
                    elif key in ASS_FPS_HEADER_KEYS and meta.inbuilt_fps_str is None:
                        parsed = parse_fps_value(val)
                        if parsed is not None:
                            meta.inbuilt_fps_str, meta.inbuilt_fps_val = parsed
                            meta.inbuilt_fps_key = raw_key.strip()
                    elif key == "ycbcr matrix" and meta.ycbcr_matrix is None and val and val.lower() != "none":
                        vlow = val.lower()
                        if "2020" in vlow:
                            meta.ycbcr_matrix = 2020
                            meta.ycbcr_raw = val
                        elif any(tok in vlow for tok in ("601", "fcc", "240m")):
                            meta.ycbcr_matrix = 601
                            meta.ycbcr_raw = val
                        elif "709" in vlow:
                            meta.ycbcr_matrix = 709
                            meta.ycbcr_raw = val
        else:
            if line.lower().startswith("format:"):
                fmt_cols = [c.strip().lower() for c in line[7:].split(",")]
                if "effect" in fmt_cols:
                    idx_effect = fmt_cols.index("effect")
                if "style" in fmt_cols:
                    idx_style = fmt_cols.index("style")
                if "name" in fmt_cols:
                    idx_name = fmt_cols.index("name")
                if "text" in fmt_cols:
                    idx_text = fmt_cols.index("text")
            elif line.startswith("Dialogue:"):
                meta.dialogue_count += 1
                max_splits = max(idx_text, 9)
                parts = raw_line.split(":", 1)[1].split(",", max_splits)
                if len(parts) > idx_text:
                    eff = parts[idx_effect].strip().lower() if idx_effect < len(parts) else ""
                    st = parts[idx_style].strip().lower() if idx_style < len(parts) else ""
                    nm = parts[idx_name].strip().lower() if idx_name < len(parts) else ""
                    ev_text = parts[idx_text]
                    if _is_karaoke_fx(eff, st, nm):
                        meta.karaoke_fx_count += 1
                    else:
                        if KARAOKE_TAG_RE.search(ev_text):
                            meta.inline_k_count += 1
                        if re.search(r"\\p[1-9]", ev_text):
                            meta.vector_count += 1
                        if FADE_TAG_RE.search(ev_text):
                            meta.fade_count += 1
    return meta


def _clean_tag_block(text: str, strip_k: bool, strip_fades: bool) -> tuple[str, bool, bool]:
    had_k = False
    had_fade = False

    def repl(match: re.Match[str]) -> str:
        nonlocal had_k, had_fade
        block = match.group(1)
        if strip_k and KARAOKE_TAG_RE.search(block):
            block = KARAOKE_TAG_RE.sub("", block)
            had_k = True
        if strip_fades and FADE_TAG_RE.search(block):
            block = FADE_TAG_RE.sub("", block)
            had_fade = True
        return f"{{{block}}}" if block.strip() else ""

    cleaned = TAG_BLOCK_RE.sub(repl, text)
    return cleaned, had_k, had_fade


def preprocess_ass(
    src_ass: Path,
    dst_ass: Path,
    skip_karaoke: bool = True,
    strip_fades: bool = True,
) -> PreprocessStats:
    r"""
    Write a cleaned UTF-8 ASS copy to dst_ass:
      - In compact mode: drops karaoke 'fx'/templater/particle layers and inline \k sweeps,
        strips \fad/\fade bloat, and preserves all Styles, Fonts, Signs & Vector Drawings (\p1+).
      - In quality mode: preserves karaoke and all ASS effects untouched.
    """
    stats = PreprocessStats()
    content = read_ass_text(src_ass)
    lines = content.splitlines(keepends=True)

    in_events = False
    idx_start = 1
    idx_end = 2
    idx_style = 3
    idx_name = 4
    idx_effect = 8
    idx_text = 9
    max_splits = 9

    parsed_records: list[tuple[bool, float, float, str]] = []

    for raw_line in lines:
        stripped = raw_line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_events = stripped.lower() == "[events]"
            parsed_records.append((False, 0.0, 0.0, raw_line))
            continue

        if in_events and stripped.lower().startswith("format:"):
            fmt_cols = [c.strip().lower() for c in stripped[7:].split(",")]
            if "start" in fmt_cols:
                idx_start = fmt_cols.index("start")
            if "end" in fmt_cols:
                idx_end = fmt_cols.index("end")
            if "style" in fmt_cols:
                idx_style = fmt_cols.index("style")
            if "name" in fmt_cols:
                idx_name = fmt_cols.index("name")
            if "effect" in fmt_cols:
                idx_effect = fmt_cols.index("effect")
            if "text" in fmt_cols:
                idx_text = fmt_cols.index("text")
            max_splits = max(idx_text, len(fmt_cols) - 1)
            parsed_records.append((False, 0.0, 0.0, raw_line))
            continue

        if in_events and raw_line.startswith("Dialogue:"):
            line_ending = "\r\n" if raw_line.endswith("\r\n") else ("\n" if raw_line.endswith("\n") else "\n")
            body = raw_line[len("Dialogue:") :].rstrip("\r\n")
            parts = body.split(",", max_splits)
            if len(parts) <= idx_text:
                parsed_records.append((False, 0.0, 0.0, raw_line))
                continue

            eff_low = parts[idx_effect].strip().lower() if idx_effect < len(parts) else ""
            st_low = parts[idx_style].strip().lower() if idx_style < len(parts) else ""
            nm_low = parts[idx_name].strip().lower() if idx_name < len(parts) else ""

            if skip_karaoke and _is_karaoke_fx(eff_low, st_low, nm_low):
                stats.skipped_karaoke_fx += 1
                continue

            t_start = parse_ass_time_sec(parts[idx_start])
            t_end = parse_ass_time_sec(parts[idx_end])

            cleaned_txt, had_k, had_fade = _clean_tag_block(
                parts[idx_text],
                strip_k=skip_karaoke,
                strip_fades=strip_fades,
            )
            if had_k:
                stats.stripped_k_lines += 1
            if had_fade:
                stats.stripped_fades += 1

            parts[idx_text] = cleaned_txt
            rebuilt = "Dialogue:" + ",".join(parts) + line_ending
            is_micro = 0.0 <= (t_end - t_start) <= 0.35
            parsed_records.append((is_micro, t_start, t_end, rebuilt))
        else:
            parsed_records.append((False, 0.0, 0.0, raw_line))

    if skip_karaoke:
        bucket_counts: dict[int, int] = {}
        for is_micro, t_start, _, _ in parsed_records:
            if is_micro:
                b = int(t_start)
                bucket_counts[b] = bucket_counts.get(b, 0) + 1
        swarm_buckets = {b for b, cnt in bucket_counts.items() if cnt >= 25}
    else:
        swarm_buckets = set()

    final_lines: list[str] = []
    for is_micro, t_start, _, line_str in parsed_records:
        if is_micro and int(t_start) in swarm_buckets:
            stats.skipped_swarm_events += 1
            continue
        if line_str.startswith("Dialogue:"):
            stats.kept_events += 1
        final_lines.append(line_str)

    dst_ass.write_text("".join(final_lines), encoding="utf-8")
    return stats


def prepare_merged_font_dir(
    ass_path: Path,
    companion_video: Optional[VideoInfo],
    extra_font_dir: Optional[Path],
    temp_root: Path,
    mkv_font_cache: dict[Path, Path],
    job_workdir: Optional[Path] = None,
) -> Optional[Path]:
    """Gather custom fonts from ./fonts, <ass_dir>/fonts, --fonts, and companion MKV attachments."""
    candidate_dirs: list[Path] = []
    raw_font_dirs: list[Optional[Path]] = [
        extra_font_dir,
        ass_path.parent / "fonts",
        ass_path.parent / "Fonts",
        ass_path.parent / "Attachments",
        PROJECT_DIR / "fonts",
    ]
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        raw_font_dirs.append(exe_dir / "fonts")
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            raw_font_dirs.append(Path(meipass).resolve() / "fonts")

    for p in raw_font_dirs:
        if p and p.is_dir():
            candidate_dirs.append(p.resolve())

    spath = _augmented_path()
    mkvmerge_exe = shutil.which("mkvmerge", path=spath)
    mkvextract_exe = shutil.which("mkvextract", path=spath)
    if (
        companion_video
        and companion_video.path.suffix.lower() == ".mkv"
        and mkvmerge_exe
        and mkvextract_exe
    ):
        mkv_path = companion_video.path.resolve()
        if mkv_path not in mkv_font_cache:
            digest = hashlib.md5(str(mkv_path).encode("utf-8")).hexdigest()[:10]
            extract_dir = temp_root / f"mkv_fonts_{digest}"
            extract_dir.mkdir(parents=True, exist_ok=True)
            succeeded = False
            try:
                info_res = subprocess.run(
                    [mkvmerge_exe, "-J", str(mkv_path)],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                    check=True,
                    **_subprocess_kwargs(capture=True),
                )
                mkv_json = json.loads(info_res.stdout)
                specs: list[str] = []
                for att in mkv_json.get("attachments", []):
                    att_id = att.get("id")
                    raw_name = Path(att.get("file_name") or f"font_{att_id}.ttf").name
                    if raw_name in ("", ".", ".."):
                        raw_name = f"font_{att_id}.ttf"
                    ctype = (att.get("content_type") or "").lower()
                    if "font" in ctype or Path(raw_name).suffix.lower() in FONT_EXTENSIONS:
                        specs.append(f"{att_id}:{extract_dir / f'{att_id}_{raw_name}'}")
                if specs:
                    subprocess.run(
                        [mkvextract_exe, "attachments", str(mkv_path), *specs],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=60,
                        check=False,
                        **_subprocess_kwargs(capture=True),
                    )
                succeeded = True
            except Exception:
                succeeded = False
            if succeeded:
                mkv_font_cache[mkv_path] = extract_dir
        cached_dir = mkv_font_cache.get(mkv_path)
        if cached_dir is not None and cached_dir.is_dir() and any(cached_dir.iterdir()):
            candidate_dirs.append(cached_dir)

    font_files: list[Path] = []
    seen_dirs: set[Path] = set()
    for d in candidate_dirs:
        if d in seen_dirs:
            continue
        seen_dirs.add(d)
        for f in d.rglob("*"):
            if f.is_file() and f.suffix.lower() in FONT_EXTENSIONS:
                font_files.append(f)

    if not font_files:
        return None

    # Use per-job merged_fonts directory to prevent cross-job font pollution
    merged_dir = (job_workdir if job_workdir is not None else temp_root) / "merged_fonts"
    merged_dir.mkdir(parents=True, exist_ok=True)
    for idx, fpath in enumerate(font_files):
        link_path = merged_dir / f"{idx:03d}_{fpath.name}"
        if link_path.exists() or link_path.is_symlink():
            link_path.unlink(missing_ok=True)
        try:
            link_path.symlink_to(fpath)
        except OSError:
            shutil.copy2(fpath, link_path)
    return merged_dir


def parse_resolution_token(token: str) -> Optional[tuple[int, int]]:
    s = token.strip().lower()
    named = {
        "1080p": (1920, 1080),
        "1080i": (1920, 1080),
        "720p": (1280, 720),
        "576p": (720, 576),
        "480p": (720, 480),
        "2160p": (3840, 2160),
    }
    if s in named:
        return named[s]
    m = re.match(r"^(\d{2,4})\s*[xX:*]\s*(\d{2,4})$", s)
    if m:
        w, h = int(m.group(1)), int(m.group(2))
        if 32 <= w <= 7680 and 32 <= h <= 4320:
            return w, h
    return None


def parse_fps_token(token: str) -> Optional[str]:
    parsed = parse_fps_value(token)
    return parsed[0] if parsed is not None else None


def parse_res_fps_combined(
    raw: str,
) -> tuple[Optional[tuple[int, int]], Optional[str], Optional[Path], bool]:
    """
    Parse combined "WIDTHxHEIGHT, FPS" input (e.g. "1920x1080, 25", "1920x818, 23.976",
    "1920x888, 30", "1920x1080@25", "1920x818", "25", "auto", or a reference video/folder path).
    Returns (res_override, fps_override, video_hint, is_reset_auto).
    """
    s = raw.strip()
    if not s:
        return None, None, None, False
    if s.lower() == "auto":
        return None, None, None, True

    # Check if user entered an existing video file or folder path first
    cand_path = clean_user_path(s)
    if cand_path.exists():
        return None, None, cand_path, False

    # Split by comma, '@', or whitespace
    if "," in s:
        parts = [p.strip() for p in s.split(",", 1)]
    elif "@" in s:
        parts = [p.strip() for p in s.split("@", 1)]
    else:
        parts = s.split()

    res_out: Optional[tuple[int, int]] = None
    fps_out: Optional[str] = None

    if len(parts) == 2:
        res_out = parse_resolution_token(parts[0]) if parts[0] else None
        fps_out = parse_fps_token(parts[1]) if parts[1] else None
        if res_out is None and fps_out is None:
            raise ValueError(f"Could not parse '{raw}'. Expected format like '1920x1080, 25'.")
        return res_out, fps_out, None, False

    if len(parts) == 1:
        res_out = parse_resolution_token(parts[0])
        if res_out is not None:
            return res_out, None, None, False
        fps_out = parse_fps_token(parts[0])
        if fps_out is not None:
            return None, fps_out, None, False

    raise ValueError(f"Could not parse '{raw}'. Expected format like '1920x1080, 25' or a video path.")


def collect_ass_files(paths: list[Path]) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()
    for p in paths:
        p = p.resolve()
        if p.is_file() and p.suffix.lower() == ".ass":
            if p not in seen:
                seen.add(p)
                found.append(p)
        elif p.is_dir():
            for f in sorted(p.iterdir()):
                if f.is_file() and f.suffix.lower() == ".ass":
                    rf = f.resolve()
                    if rf not in seen:
                        seen.add(rf)
                        found.append(rf)
    return found


def resolve_file_target(
    ass_path: Path,
    res_override: Optional[tuple[int, int]],
    fps_override: Optional[str],
    video_hint: Optional[Path],
    max_width: int,
    ffprobe_bin: Optional[str | Path] = None,
) -> ResolvedTarget:
    """
    Resolve output settings with strict priority:
      - Resolution: manual override > ASS LayoutRes > ASS PlayRes > reference video > default (1920x1080)
      - FPS:        manual override > ASS inbuilt FPS > reference video > default (25)
      - BT Matrix:  reference video (when known) > ASS YCbCr Matrix > default (BT.709)
    """
    vid_info = find_companion_video(ass_path, video_hint, ffprobe_bin=ffprobe_bin)
    ass_meta = inspect_ass(ass_path)

    if res_override:
        canvas_w, canvas_h = normalize_canvas_dims(*res_override, max_width=0)
        res_source = "manual"
    elif ass_meta.layout_res_x > 0 and ass_meta.layout_res_y > 0:
        canvas_w, canvas_h = normalize_canvas_dims(ass_meta.layout_res_x, ass_meta.layout_res_y, max_width=max_width)
        res_source = "ASS LayoutRes"
    elif ass_meta.play_res_x > 0 and ass_meta.play_res_y > 0:
        canvas_w, canvas_h = normalize_canvas_dims(ass_meta.play_res_x, ass_meta.play_res_y, max_width=max_width)
        res_source = "ASS PlayRes"
    elif vid_info:
        canvas_w, canvas_h = normalize_canvas_dims(*vid_info.display_dims, max_width=max_width)
        res_source = f"video: {vid_info.path.name}"
    else:
        canvas_w, canvas_h = 1920, 1080
        res_source = "default"

    if fps_override:
        parsed_override = parse_fps_value(fps_override)
        if parsed_override is None:
            raise ValueError(f"Invalid FPS override '{fps_override}'. Supported: {DISPLAY_FPS_OPTIONS}")
        fps_str, fps_val = parsed_override
        fps_source = "manual"
    elif ass_meta.inbuilt_fps_str is not None and ass_meta.inbuilt_fps_val is not None:
        fps_str, fps_val = ass_meta.inbuilt_fps_str, ass_meta.inbuilt_fps_val
        fps_source = f"ASS {ass_meta.inbuilt_fps_key or 'FPS'}"
    elif vid_info:
        fps_str, fps_val = vid_info.fps_str, vid_info.fps_float
        fps_source = f"video: {vid_info.path.name}"
    else:
        fps_str, fps_val = "25", 25.0
        fps_source = "default"

    if vid_info and vid_info.bt_matrix is not None:
        bt_matrix = vid_info.bt_matrix
        bt_source = f"video: {vid_info.path.name}"
    elif ass_meta.ycbcr_matrix is not None:
        bt_matrix = ass_meta.ycbcr_matrix
        bt_source = f"ASS YCbCr ({ass_meta.ycbcr_raw})"
    else:
        bt_matrix = 709
        bt_source = "default"

    return ResolvedTarget(
        canvas_w=canvas_w,
        canvas_h=canvas_h,
        res_source=res_source,
        fps_str=fps_str,
        fps_val=fps_val,
        fps_source=fps_source,
        bt_matrix=bt_matrix,
        bt_source=bt_source,
        vid_info=vid_info,
        ass_meta=ass_meta,
    )


def render_defaults_panel(
    ass_files: list[Path],
    output_dir: Path,
    res_override: Optional[tuple[int, int]],
    fps_override: Optional[str],
    video_hint: Optional[Path],
    preset: CompressionPreset,
    extra_fonts: Optional[Path],
    max_width: int,
    threads: int,
) -> None:
    """Display exact resolved default settings, their sources, and video reference purpose."""
    targets = [
        resolve_file_target(f, res_override, fps_override, video_hint, max_width)
        for f in ass_files
    ]
    first = targets[0]

    # Resolution line
    unique_res = {(t.canvas_w, t.canvas_h) for t in targets}
    if len(unique_res) == 1:
        res_line = f"[yellow]{first.canvas_w}x{first.canvas_h}[/yellow] [dim](source: {_escape(first.res_source)})[/dim]"
        if first.res_source.startswith("ASS ") and first.vid_info is not None:
            vw, vh = normalize_canvas_dims(*first.vid_info.display_dims, max_width=max_width)
            if (vw, vh) != (first.canvas_w, first.canvas_h):
                res_line += f" [dim]— ASS prioritized over video {vw}x{vh}[/dim]"
    else:
        res_line = (
            f"[yellow]Per-file[/yellow] [dim](e.g. {first.canvas_w}x{first.canvas_h} "
            f"via {_escape(first.res_source)}; see Files)[/dim]"
        )

    # Frame rate line
    unique_fps = {t.fps_str for t in targets}
    if len(unique_fps) == 1:
        fps_line = f"[yellow]{first.fps_str} fps[/yellow] [dim](source: {_escape(first.fps_source)})[/dim]"
        if first.fps_source.startswith("ASS ") and first.vid_info is not None:
            if first.vid_info.fps_str != first.fps_str:
                fps_line += f" [dim]— ASS prioritized over video {first.vid_info.fps_str} fps[/dim]"
    else:
        fps_line = (
            f"[yellow]Per-file[/yellow] [dim](e.g. {first.fps_str} fps "
            f"via {_escape(first.fps_source)}; see Files)[/dim]"
        )

    # Color matrix line
    unique_bt = {t.bt_matrix for t in targets}
    if len(unique_bt) == 1:
        bt_line = f"[white]BT.{first.bt_matrix}[/white] [dim](source: {_escape(first.bt_source)})[/dim]"
    else:
        bt_line = f"[white]Per-file[/white] [dim](e.g. BT.{first.bt_matrix} via {_escape(first.bt_source)})[/dim]"

    # Video reference line + explicit purpose explanation
    matched_vids: list[VideoInfo] = []
    seen_vids: set[Path] = set()
    for t in targets:
        if t.vid_info is not None and t.vid_info.path not in seen_vids:
            seen_vids.add(t.vid_info.path)
            matched_vids.append(t.vid_info)

    if len(matched_vids) == 1:
        v = matched_vids[0]
        vw, vh = v.display_dims
        vid_label = f"[green]{_escape(v.path.name)}[/green] [dim]({vw}x{vh}, {v.fps_str} fps, BT.{v.bt_matrix})[/dim]"
    elif len(matched_vids) > 1:
        vid_label = f"[green]{len(matched_vids)} companion video(s) auto-matched[/green]"
    elif video_hint is not None:
        vid_label = f"[yellow]No matching video in {_escape(str(video_hint))}[/yellow]"
    else:
        vid_label = "[dim]None detected[/dim]"

    vid_purpose = (
        "[dim]Purpose: fallback Res/FPS if absent in .ass, BT color matrix, & MKV font extraction "
        "(inbuilt .ass Res/FPS always take priority)[/dim]"
    )
    vid_line = f"{vid_label}\n{vid_purpose}"

    # Preset + exact details
    karaoke_label = "skipped" if preset.skip_karaoke else "kept"
    fades_label = "stripped" if preset.strip_fades else "kept"
    preset_line = (
        f"[bold green]{_escape(preset.label)}[/bold green] — {_escape(preset.description)}\n"
        f"[dim]karaoke: {karaoke_label} · fades: {fades_label} · "
        f"max colors: {preset.max_colors} · dither: {preset.liq_dither}[/dim]"
    )

    # Fonts & threads
    if extra_fonts is not None:
        fonts_line = f"[green]{_escape(str(extra_fonts))}[/green] [dim](+ local fonts/ & MKV attachments)[/dim]"
    else:
        fonts_line = "[dim]Auto (local fonts/ folders + MKV embedded attachments)[/dim]"

    threads_label = "auto" if threads == 0 else str(threads)
    runtime_line = f"SUPer threads: [white]{threads_label}[/white] · Max width: [white]{max_width}px[/white]"

    cfg_table = Table(box=None, show_header=False, pad_edge=False, expand=True)
    cfg_table.add_column("Key", style="bold cyan", width=16)
    cfg_table.add_column("Value", style="white")

    input_dir = ass_files[0].parent
    cfg_table.add_row("Input", f"[green]{len(ass_files)} .ass file(s)[/green] in [dim]{_escape(str(input_dir))}[/dim]")
    cfg_table.add_row("Output", f"[green]{_escape(str(output_dir))}[/green]")
    cfg_table.add_row("Resolution", res_line)
    cfg_table.add_row("Frame Rate", fps_line)
    cfg_table.add_row("Color Matrix", bt_line)
    cfg_table.add_row("Video Ref", vid_line)
    cfg_table.add_row("Preset", preset_line)
    cfg_table.add_row("Fonts", fonts_line)
    cfg_table.add_row("Threads / Cap", runtime_line)

    preview_lines = []
    for idx, (f, t) in enumerate(zip(ass_files[:6], targets[:6]), 1):
        preview_lines.append(
            f"  [dim]{idx}.[/dim] [green]{_escape(f.name)}[/green]  [dim]({t.canvas_w}x{t.canvas_h} @ {t.fps_str})[/dim]"
        )
    if len(ass_files) > 6:
        preview_lines.append(f"  [dim]... and {len(ass_files) - 6} more file(s)[/dim]")
    cfg_table.add_row("Files", "\n".join(preview_lines))

    console.print()
    console.print(
        Panel(
            cfg_table,
            title="[bold cyan]ASS to PGS (.sup) — Selected Default Settings[/bold cyan]",
            border_style="bright_black",
            box=box.ROUNDED,
            padding=(1, 2),
        )
    )


def prompt_interactive(
    args: argparse.Namespace,
) -> tuple[list[Path], Path, Optional[tuple[int, int]], Optional[str], Optional[Path], str, Optional[Path]]:
    """
    Check CWD first for .ass files; show exact resolved default settings (with inbuilt
    ASS Res/FPS prioritized over reference video and explicit video-reference purpose)
    and let the user press Enter to proceed immediately or choose an option to edit.
    """
    cwd = Path.cwd()
    ass_files: list[Path] = []

    if args.inputs:
        ass_files = collect_ass_files([clean_user_path(p) for p in args.inputs])
    else:
        ass_files = collect_ass_files([cwd])
        if not ass_files:
            if args.non_interactive:
                sys.exit(f"Error: No .ass files found in current directory ({cwd}).")
            console.print(f"[yellow]No .ass files detected in current directory:[/yellow] {_escape(str(cwd))}")

    while not ass_files:
        raw_in = rich_ui.text(
            "Enter path to .ass file or directory containing .ass files",
            path_completion=True,
            allow_empty=False,
        ).strip()
        p = clean_user_path(raw_in)
        if not p.exists():
            console.print(f"  [red]Path does not exist:[/red] {_escape(str(p))}")
            continue
        ass_files = collect_ass_files([p])
        if not ass_files:
            console.print(f"  [red]No .ass files found in:[/red] {_escape(str(p))}")

    output_dir = Path(args.output).resolve() if args.output else (ass_files[0].parent / "PGS")
    res_override: Optional[tuple[int, int]] = None
    fps_override: Optional[str] = None
    video_hint: Optional[Path] = clean_user_path(args.video) if args.video else None
    preset_name: str = args.preset or "compact"
    extra_fonts: Optional[Path] = clean_user_path(args.fonts) if args.fonts else None

    if args.resolution:
        res_override, parsed_fps, parsed_vid, _ = parse_res_fps_combined(args.resolution)
        if parsed_fps and not args.fps:
            fps_override = parsed_fps
        if parsed_vid and not video_hint:
            video_hint = parsed_vid
    if args.fps:
        parsed_fps_arg = parse_fps_token(args.fps)
        if parsed_fps_arg is None:
            sys.exit(f"Error: Invalid --fps value '{args.fps}'. Supported: {DISPLAY_FPS_OPTIONS}")
        fps_override = parsed_fps_arg

    if args.non_interactive:
        return ass_files, output_dir, res_override, fps_override, video_hint, preset_name, extra_fonts

    while True:
        render_defaults_panel(
            ass_files=ass_files,
            output_dir=output_dir,
            res_override=res_override,
            fps_override=fps_override,
            video_hint=video_hint,
            preset=PRESETS[preset_name],
            extra_fonts=extra_fonts,
            max_width=args.max_width,
            threads=args.threads,
        )
        action = rich_ui.select(
            "Confirm settings (press Enter to proceed, or choose an option to edit)",
            [
                ("proceed", "Start conversion", "Press Enter to proceed with the settings shown above"),
                ("edit_res_fps", "Edit Resolution / FPS", "Override canvas size & FPS, or type 'auto' to reset"),
                ("edit_video", "Edit Video Reference", "Set/clear reference video (fallback Res/FPS, BT matrix, MKV fonts)"),
                ("edit_preset", "Edit Preset", "Switch between compact and quality"),
                ("edit_io", "Edit Input / Output / Fonts", "Change input .ass path, output dir, or extra fonts dir"),
                ("quit", "Quit", "Exit without converting"),
            ],
            default="proceed",
            cancel_value="quit",
        )
        if action == "proceed":
            return ass_files, output_dir, res_override, fps_override, video_hint, preset_name, extra_fonts
        if action == "quit":
            raise KeyboardInterrupt
        if action == "edit_res_fps":
            console.print(f"\n[dim]Supported FPS: {DISPLAY_FPS_OPTIONS}[/dim]")
            console.print("[dim]Priority: manual override > inbuilt .ass (LayoutRes/PlayRes/FPS) > reference video > default[/dim]")
            rf_ans = rich_ui.text(
                "Resolution, FPS (e.g. '1920x1080, 25', '1920x818, 24', 'auto', or video path)",
                placeholder="blank keeps current",
                path_completion=True,
                allow_empty=True,
            ).strip()
            if rf_ans:
                try:
                    new_res, new_fps, new_vid, reset_auto = parse_res_fps_combined(rf_ans)
                    if reset_auto:
                        res_override, fps_override = None, None
                    elif new_vid is not None:
                        video_hint = new_vid
                        res_override, fps_override = None, None
                    else:
                        if new_res is not None:
                            res_override = new_res
                        if new_fps is not None:
                            fps_override = new_fps
                except ValueError as exc:
                    console.print(f"  [red]{_escape(str(exc))}[/red]")
        elif action == "edit_video":
            console.print(
                "\n[dim]Purpose of video reference: fallback Res/FPS if absent in .ass, "
                "BT color matrix (601/709/2020), and MKV embedded font extraction.[/dim]"
            )
            console.print(
                "[dim]Note: inbuilt .ass Res/FPS still take priority over the video unless manually overridden.[/dim]"
            )
            vid_ans = rich_ui.text(
                "Reference video file/folder ('auto'/'clear' to reset)",
                default=str(video_hint) if video_hint else "",
                placeholder="blank keeps current",
                path_completion=True,
                allow_empty=True,
            ).strip()
            if vid_ans:
                if vid_ans.lower() in ("auto", "clear", "none"):
                    video_hint = None
                else:
                    cand = clean_user_path(vid_ans)
                    if cand.exists():
                        video_hint = cand
                    else:
                        console.print(f"  [red]Path does not exist:[/red] {_escape(str(cand))}")
        elif action == "edit_preset":
            preset_name = rich_ui.select(
                "Select preset",
                [
                    ("compact", "compact", PRESETS["compact"].description),
                    ("quality", "quality", PRESETS["quality"].description),
                ],
                default=preset_name,
                cancel_value=preset_name,
            )
        elif action == "edit_io":
            in_ans = rich_ui.text(
                "Input .ass file/folder",
                default=str(ass_files[0].parent),
                placeholder="blank keeps current",
                path_completion=True,
                allow_empty=True,
            ).strip()
            if in_ans:
                p = clean_user_path(in_ans)
                new_files = collect_ass_files([p]) if p.exists() else []
                if new_files:
                    old_default_out = ass_files[0].parent / "PGS"
                    ass_files = new_files
                    if output_dir == old_default_out:
                        output_dir = ass_files[0].parent / "PGS"
                else:
                    console.print(f"  [red]No .ass files found at '{_escape(str(p))}', keeping previous input.[/red]")

            out_ans = rich_ui.text(
                "Output directory",
                default=str(output_dir),
                placeholder="blank keeps current",
                path_completion=True,
                allow_empty=True,
            ).strip()
            if out_ans:
                output_dir = clean_user_path(out_ans)

            fonts_ans = rich_ui.text(
                "Extra fonts directory ('clear' to remove)",
                default=str(extra_fonts) if extra_fonts else "",
                placeholder="blank keeps current",
                path_completion=True,
                allow_empty=True,
            ).strip()
            if fonts_ans:
                if fonts_ans.lower() in ("clear", "none", "auto"):
                    extra_fonts = None
                else:
                    cand_fonts = clean_user_path(fonts_ans)
                    if cand_fonts.is_dir():
                        extra_fonts = cand_fonts
                    else:
                        console.print(f"  [red]Directory does not exist:[/red] {_escape(str(cand_fonts))}")


def _build_progress_bar(pct: float, state_kind: str, width: int = 16) -> Text:
    """Render a solid block progress bar matching the orange/green screenshot aesthetic."""
    clamped = max(0.0, min(100.0, pct))
    filled = int(round((clamped / 100.0) * width))
    empty = width - filled

    bar = Text()
    if state_kind == "done":
        bar.append("█" * width, style="bright_green")
    elif state_kind == "failed":
        bar.append("█" * max(1, filled), style="red")
        bar.append("█" * max(0, width - max(1, filled)), style="grey23")
    elif state_kind == "processing":
        bar.append("█" * filled, style="color(208)")
        bar.append("█" * empty, style="color(58)")
    else:
        bar.append("█" * width, style="grey23")

    bar.append(f" {int(round(clamped)):3d}%", style="white" if state_kind != "queued" else "dim")
    return bar


def build_progress_panel(jobs: list[FileJobState], max_visible: int = 12) -> Panel:
    """Build the Rich live dashboard panel showing file progress, status, and elapsed time."""
    done_cnt = sum(1 for j in jobs if j.state_kind in ("done", "failed"))
    total_cnt = len(jobs)

    table = Table(
        box=box.SIMPLE_HEAD,
        expand=True,
        show_edge=False,
        pad_edge=False,
        header_style="bold cyan",
        border_style="bright_black",
    )
    table.add_column("File", style="green", min_width=16, ratio=3, no_wrap=True, overflow="ellipsis")
    table.add_column("Canvas", style="green", width=12, no_wrap=True)
    table.add_column("Progress", width=22, no_wrap=True)
    table.add_column("Status", width=15, no_wrap=True)
    table.add_column("Time", style="magenta", width=7, justify="right", no_wrap=True)

    # Keep a clean rolling window if there are many files
    if len(jobs) <= max_visible:
        visible = jobs
    else:
        active_idx = next((i for i, j in enumerate(jobs) if j.state_kind == "processing"), len(jobs) - 1)
        start = max(0, active_idx - (max_visible // 2))
        end = min(len(jobs), start + max_visible)
        start = max(0, end - max_visible)
        visible = jobs[start:end]

    now = time.monotonic()
    for job in visible:
        elapsed = (now - job.start_time) if (job.state_kind == "processing" and job.start_time) else job.elapsed
        time_str = f"{elapsed:.1f}s" if (elapsed > 0 or job.state_kind != "queued") else "-"

        if job.state_kind == "done":
            status_text = Text(
                f"Done ({job.size_mb:.1f} MB)" if job.size_mb is not None else "Done",
                style="bright_green",
            )
        elif job.state_kind == "failed":
            status_text = Text("Failed", style="bold red")
        elif job.state_kind == "processing":
            status_text = Text(job.status, style="color(208)")
        else:
            status_text = Text("Queued", style="dim")

        table.add_row(
            job.ass_path.name,
            job.info_label,
            _build_progress_bar(job.progress, job.state_kind),
            status_text,
            time_str,
        )

    return Panel(
        table,
        title=f"[bold cyan]ASS to PGS Conversion ({done_cnt}/{total_cnt})[/bold cyan]",
        border_style="bright_black",
        box=box.ROUNDED,
        padding=(0, 1),
    )


def convert_single_ass(
    job: FileJobState,
    output_dir: Path,
    ass2bdnxml_bin: Path,
    super_python: str,
    preset: CompressionPreset,
    skip_karaoke: bool,
    res_override: Optional[tuple[int, int]],
    fps_override: Optional[str],
    video_hint: Optional[Path],
    extra_font_dir: Optional[Path],
    max_width: int,
    threads: int,
    mkv_font_cache: dict[Path, Path],
    shared_temp_root: Path,
    refresh_cb,
    cancel_event: Optional[threading.Event] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    ffprobe_bin: Optional[str | Path] = None,
) -> Optional[Path]:
    def _emit_log(msg: str) -> None:
        if log_cb is not None:
            log_cb(msg)

    def _check_cancel(active_proc: Optional[subprocess.Popen] = None) -> None:
        if cancel_event is not None and cancel_event.is_set():
            _terminate_process(active_proc)
            job.status = "Cancelled"
            job.state_kind = "failed"
            job.elapsed = (time.monotonic() - job.start_time) if job.start_time else 0.0
            refresh_cb()
            raise ConversionCancelledError(f"Cancelled: {job.ass_path.name}")

    job.start_time = time.monotonic()
    job.state_kind = "processing"
    job.status = "Filtering"
    job.progress = 2.0
    refresh_cb()
    _check_cancel()

    target = resolve_file_target(
        job.ass_path, res_override, fps_override, video_hint, max_width, ffprobe_bin=ffprobe_bin
    )
    canvas_w = target.canvas_w
    canvas_h = target.canvas_h
    fps_str = target.fps_str
    fps_val = target.fps_val
    bt_matrix = target.bt_matrix
    vid_info = target.vid_info
    lang_code = detect_language_code(job.ass_path)
    job.info_label = f"{canvas_w}x{canvas_h}@{fps_str}"
    vfmt_arg = format_video_arg(canvas_w, canvas_h)
    _emit_log(
        f"[{job.ass_path.name}] Resolved {canvas_w}x{canvas_h} ({target.res_source}), "
        f"{fps_str} fps ({target.fps_source}), BT.{bt_matrix} ({target.bt_source})"
    )

    out_sup = output_dir / f"{job.ass_path.stem}.sup"

    with tempfile.TemporaryDirectory(prefix="ass2pgs_") as tmp_str:
        workdir = Path(tmp_str)
        bdn_dir = workdir / "bdn"
        bdn_dir.mkdir(parents=True, exist_ok=True)

        cleaned_ass = workdir / "preprocessed.ass"
        prep_stats = preprocess_ass(
            src_ass=job.ass_path,
            dst_ass=cleaned_ass,
            skip_karaoke=skip_karaoke,
            strip_fades=preset.strip_fades,
        )
        _check_cancel()

        if prep_stats.kept_events == 0:
            job.status = "Skipped (empty)"
            job.progress = 100.0
            job.state_kind = "done"
            job.elapsed = time.monotonic() - job.start_time
            _emit_log(f"[{job.ass_path.name}] Skipped (no visible dialogue events after filtering)")
            refresh_cb()
            return None

        # Verify destination directory is writable BEFORE spending time rendering/encoding
        output_dir.mkdir(parents=True, exist_ok=True)
        probe_fd, probe_path = tempfile.mkstemp(prefix=".ass2pgs_write_", dir=str(output_dir))
        os.close(probe_fd)
        Path(probe_path).unlink(missing_ok=True)

        job.progress = 6.0
        job.status = "Fonts"
        refresh_cb()

        merged_fonts = prepare_merged_font_dir(
            ass_path=job.ass_path,
            companion_video=vid_info,
            extra_font_dir=extra_font_dir,
            temp_root=shared_temp_root,
            mkv_font_cache=mkv_font_cache,
            job_workdir=workdir,
        )
        _check_cancel()

        # Step 1: ASS -> BDN XML + RGBA PNGs via libass (temp log files avoid pipe deadlocks)
        job.status = "Rendering"
        job.progress = 10.0
        refresh_cb()

        downsample_steps = preset.downsample_base + (1 if fps_val >= 49.0 else 0)
        a2b_cmd = [
            str(ass2bdnxml_bin),
            str(cleaned_ass),
            "-f",
            fps_str,
            "-v",
            vfmt_arg,
            "-l",
            lang_code,
            "-t",
            job.ass_path.stem[:64],
        ]
        for _ in range(downsample_steps):
            a2b_cmd.append("-z")
        if merged_fonts is not None:
            a2b_cmd.extend(["-a", str(merged_fonts)])

        expected_events = max(1, prep_stats.kept_events)
        a2b_log_path = workdir / "ass2bdnxml.log"
        a2b_proc: Optional[subprocess.Popen] = None
        try:
            with open(a2b_log_path, "w", encoding="utf-8", errors="replace") as a2b_log_fh:
                a2b_proc = subprocess.Popen(
                    a2b_cmd,
                    cwd=str(bdn_dir),
                    stdin=subprocess.DEVNULL,
                    stdout=a2b_log_fh,
                    stderr=subprocess.STDOUT,
                    **_subprocess_kwargs(capture=True, new_group=True),
                )
                while a2b_proc.poll() is None:
                    _check_cancel(a2b_proc)
                    png_so_far = sum(
                        1 for e in os.scandir(bdn_dir) if e.name.endswith(".png")
                    )
                    frac = min(1.0, png_so_far / max(expected_events, 1))
                    job.progress = 10.0 + 25.0 * frac
                    refresh_cb()
                    time.sleep(0.35)
                a2b_ret = a2b_proc.wait()
        finally:
            if a2b_proc is not None and a2b_proc.poll() is None:
                _terminate_process(a2b_proc)

        _check_cancel()
        if a2b_ret == 2:
            job.status = "Skipped (empty)"
            job.progress = 100.0
            job.state_kind = "done"
            job.elapsed = time.monotonic() - job.start_time
            _emit_log(f"[{job.ass_path.name}] Skipped (ass2bdnxml reported no visible events)")
            refresh_cb()
            return None
        if a2b_ret != 0:
            err_txt = a2b_log_path.read_text(encoding="utf-8", errors="replace").strip() if a2b_log_path.is_file() else ""
            raise RuntimeError(f"ass2bdnxml failed (code {a2b_ret}): {err_txt[:240]}")

        bdn_xml = bdn_dir / "bdn.xml"
        job.progress = 38.0
        job.status = "Analyzing"
        refresh_cb()

        # Step 2: BDN XML + PNGs -> compressed HDMV PGS (.sup) via SUPer with non-blocking reader queue
        tmp_sup = workdir / "output.sup"
        super_args = [
            "-i",
            str(bdn_xml),
            "-q",
            str(preset.quantizer),
            "--liq-quality",
            str(preset.liq_quality),
            "--liq-dither",
            str(preset.liq_dither),
            "--liq-speed",
            str(preset.liq_speed),
            "--max-colors",
            str(preset.max_colors),
            "-c",
            str(preset.compression),
            "-a",
            str(preset.acqrate),
            "-e",
            str(preset.extra_acq),
            "--bt",
            str(bt_matrix),
            "--layout",
            "2",
            "-d",
            "-t",
            str(threads),
            "-y",
        ]
        if preset.prefer_normal:
            super_args.extend(["-n", "-k"])
        else:
            super_args.append("-n")
        super_args.append(str(tmp_sup))

        if getattr(sys, "frozen", False):
            super_cmd = [sys.executable, "--_super-cli", *super_args]
        else:
            super_cmd = [super_python, str(SUPER_CLI), *super_args]

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        total_epochs = 0
        done_epochs = 0
        last_lines: list[str] = []
        line_q: queue.Queue[Optional[str]] = queue.Queue()
        sup_proc: Optional[subprocess.Popen] = None
        reader_thread: Optional[threading.Thread] = None

        try:
            sup_proc = subprocess.Popen(
                super_cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                **_subprocess_kwargs(capture=True, new_group=True),
            )

            def _reader(stream) -> None:
                try:
                    for raw_line in stream:
                        line_q.put(raw_line)
                except Exception:
                    pass
                finally:
                    line_q.put(None)

            assert sup_proc.stdout is not None
            reader_thread = threading.Thread(target=_reader, args=(sup_proc.stdout,), daemon=True)
            reader_thread.start()

            eof_seen = False
            while not eof_seen:
                _check_cancel(sup_proc)
                try:
                    line = line_q.get(timeout=0.15)
                except queue.Empty:
                    if sup_proc.poll() is not None:
                        break
                    refresh_cb()
                    continue
                if line is None:
                    eof_seen = True
                    continue
                sline = line.strip()
                if sline:
                    last_lines.append(sline)
                    if len(last_lines) > 25:
                        last_lines.pop(0)
                    _emit_log(f"[{job.ass_path.name}] {sline}")

                m_id = re.search(r"Identified\s+(\d+)\s+epoch", sline)
                if m_id:
                    total_epochs = max(1, int(m_id.group(1)))
                    job.status = "Encoding"
                    job.progress = 42.0
                    refresh_cb()
                elif "Encoding epoch" in sline:
                    done_epochs += 1
                    if total_epochs > 0:
                        job.progress = 42.0 + 48.0 * min(1.0, done_epochs / total_epochs)
                    else:
                        job.progress = min(88.0, job.progress + 0.5)
                    job.status = "Encoding"
                    refresh_cb()
                elif "Checking stream consistency" in sline:
                    job.status = "Verifying"
                    job.progress = 94.0
                    refresh_cb()
                elif "Writing output file" in sline:
                    job.status = "Writing"
                    job.progress = 98.0
                    refresh_cb()

            sup_ret = sup_proc.wait()
        finally:
            if sup_proc is not None and sup_proc.poll() is None:
                _terminate_process(sup_proc)
            if reader_thread is not None:
                reader_thread.join(timeout=1.0)

        _check_cancel()
        if sup_ret != 0 or not tmp_sup.is_file():
            tail = " | ".join(last_lines[-4:])
            raise RuntimeError(f"SUPer failed (code {sup_ret}): {tail[:240]}")

        # Atomic destination move via staging temp file in output_dir (safe across filesystems)
        stage_fd, stage_name = tempfile.mkstemp(prefix=".ass2pgs_stage_", suffix=".sup", dir=str(output_dir))
        os.close(stage_fd)
        stage_path = Path(stage_name)
        try:
            shutil.copyfile(str(tmp_sup), str(stage_path))
            os.replace(str(stage_path), str(out_sup))
        except Exception:
            stage_path.unlink(missing_ok=True)
            raise

    job.elapsed = time.monotonic() - job.start_time
    job.size_mb = out_sup.stat().st_size / (1024 * 1024)
    job.progress = 100.0
    job.status = "Done"
    job.state_kind = "done"
    _emit_log(f"[{job.ass_path.name}] Done -> {out_sup} ({job.size_mb:.2f} MB in {job.elapsed:.1f}s)")
    refresh_cb()
    return out_sup


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ass2sup",
        description="Convert ASS subtitles to compressed HDMV PGS (.sup) preserving styles, fonts, and vector graphics.",
    )
    p.add_argument(
        "inputs",
        nargs="*",
        help="Input .ass file(s) or directory. If omitted, checks current working directory first.",
    )
    p.add_argument(
        "-o",
        "--output",
        type=str,
        default=None,
        help="Output directory for .sup files (default: <input_dir>/PGS)",
    )
    p.add_argument(
        "-r",
        "--resolution",
        type=str,
        default=None,
        help="Override resolution (or 'WIDTHxHEIGHT, FPS', e.g. '1920x818, 25', '1080p'). Priority: manual > inbuilt ASS > reference video > default",
    )
    p.add_argument(
        "--video",
        type=str,
        default=None,
        help="Reference video file/directory. Purpose: fallback Res/FPS if absent in .ass, BT color matrix (601/709/2020), and MKV embedded font extraction (inbuilt .ass Res/FPS take priority)",
    )
    p.add_argument(
        "-f",
        "--fps",
        type=str,
        default=None,
        help=f"Override frame rate [{DISPLAY_FPS_OPTIONS}]. Priority: manual > inbuilt ASS > reference video > default (25)",
    )
    p.add_argument(
        "-p",
        "--preset",
        choices=list(PRESETS.keys()),
        default="compact",
        help="Preset: compact (default — no karaoke, RLE compressed) or quality (includes karaoke & all effects)",
    )
    p.add_argument("--fonts", type=str, default=None, help="Additional directory containing custom .ttf/.otf fonts")
    p.add_argument(
        "--max-width",
        type=int,
        default=1920,
        help="Cap PGS canvas width while preserving exact aspect ratio (default: 1920; set 3840 for raw 4K)",
    )
    p.add_argument("-t", "--threads", type=int, default=0, help="Worker threads for SUPer [0 = auto]")
    p.add_argument(
        "-y",
        "--non-interactive",
        action="store_true",
        help="Run non-interactively using defaults / CWD detection without prompting",
    )
    p.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"ass2pgs {__version__}",
    )
    return p


def main() -> int:
    parser = build_arg_parser()
    args = parser.parse_args()

    if sys.stdin is None or not sys.stdin.isatty():
        args.non_interactive = True

    try:
        (
            ass_files,
            output_dir,
            res_override,
            fps_override,
            video_hint,
            preset_name,
            extra_fonts,
        ) = prompt_interactive(args)

        ass2bdnxml_bin = ensure_ass2bdnxml_binary()
        super_python = get_super_python()
        preset = PRESETS[preset_name]
        skip_karaoke = preset.skip_karaoke

        jobs: list[FileJobState] = []
        for f in ass_files:
            target = resolve_file_target(
                f, res_override, fps_override, video_hint, args.max_width
            )
            jobs.append(FileJobState(ass_path=f, info_label=f"{target.canvas_w}x{target.canvas_h}@{target.fps_str}"))

        t_batch_start = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="ass2pgs_fonts_") as shared_tmp:
            mkv_font_cache: dict[Path, Path] = {}
            with Live(
                build_progress_panel(jobs),
                console=console,
                refresh_per_second=10,
                transient=False,
            ) as live:
                def refresh():
                    try:
                        live.update(build_progress_panel(jobs))
                    except (UnicodeEncodeError, OSError):
                        pass

                for job in jobs:
                    try:
                        convert_single_ass(
                            job=job,
                            output_dir=output_dir,
                            ass2bdnxml_bin=ass2bdnxml_bin,
                            super_python=super_python,
                            preset=preset,
                            skip_karaoke=skip_karaoke,
                            res_override=res_override,
                            fps_override=fps_override,
                            video_hint=video_hint,
                            extra_font_dir=extra_fonts,
                            max_width=args.max_width,
                            threads=args.threads,
                            mkv_font_cache=mkv_font_cache,
                            shared_temp_root=Path(shared_tmp),
                            refresh_cb=refresh,
                        )
                    except Exception as exc:
                        job.elapsed = (time.monotonic() - job.start_time) if job.start_time else 0.0
                        job.state_kind = "failed"
                        job.status = "Failed"
                        job.error_msg = str(exc)
                        refresh()

        total_elapsed = time.monotonic() - t_batch_start
        succeeded = [j for j in jobs if j.state_kind == "done"]
        failed = [j for j in jobs if j.state_kind == "failed"]
        total_mb = sum(j.size_mb or 0.0 for j in succeeded)

        _safe_console_print(
            f"\n[bold green]Completed {len(succeeded)}/{len(jobs)} file(s)[/bold green] "
            f"({total_mb:.2f} MB total in {total_elapsed:.1f}s) -> [cyan]{output_dir}[/cyan]"
        )
        if failed:
            for fj in failed:
                _safe_console_print(f"  [red]Failed:[/red] {fj.ass_path.name} — {fj.error_msg}")
            return 1
        return 0
    except KeyboardInterrupt:
        _safe_console_print("\n[yellow]Aborted by user.[/yellow]")
        return 130


if __name__ == "__main__":
    sys.exit(main())
