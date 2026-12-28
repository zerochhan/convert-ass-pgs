#!/usr/bin/env python3
"""Cross-platform installer and virtualenv health/repair tool for ASS2PGS.

Uses only Python standard library so anyone can run:
    python install.py
    python install.py --check-venv
    python install.py --repair
"""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional, Sequence

MIN_PYTHON: tuple[int, int] = (3, 12)
MAX_PYTHON_EXCLUSIVE: tuple[int, int] = (3, 15)
SUPPORTED_MINORS: tuple[int, ...] = (12, 13, 14)

ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
REQ_FILE = ROOT / "requirements.txt"
REQ_LOCK_FILE = ROOT / "requirements-lock.txt"
A2B_DIR = ROOT / "ass2bdnxml"
A2B_EXE_NAME = "ass2bdnxml.exe" if sys.platform == "win32" else "ass2bdnxml"
A2B_BIN = A2B_DIR / "builddir" / A2B_EXE_NAME

_IMPORT_PROBE_CODE = (
    "try:\n"
    "    import PySide6; qt = f'PySide6 {PySide6.__version__}'\n"
    "except ImportError:\n"
    "    import PyQt6; qt = 'PyQt6'\n"
    "import rich, PIL, numpy, cv2, piliq, brule, scenaristream, timecode, siphash24, psutil, SUPer, ass2pgs, ass2pgs_app\n"
    "print('Imports OK —', qt)"
)

_VENV_PROBE_CODE = (
    "import pathlib, sys\n"
    f"min_v = {MIN_PYTHON!r}\n"
    f"max_v = {MAX_PYTHON_EXCLUSIVE!r}\n"
    "ver = sys.version_info[:2]\n"
    "if not (min_v <= ver < max_v):\n"
    "    sys.stderr.write(f'unsupported python version {ver[0]}.{ver[1]} (need 3.12-3.14)\\n')\n"
    "    sys.exit(2)\n"
    "expected = pathlib.Path(sys.argv[1]).resolve()\n"
    "actual = pathlib.Path(sys.prefix).resolve()\n"
    "if actual != expected:\n"
    "    sys.stderr.write(f'sys.prefix mismatch: {actual} != {expected}\\n')\n"
    "    sys.exit(3)\n"
)


def is_python_supported(ver: tuple[int, int]) -> bool:
    """Return True if *ver* falls within [3.12, 3.15)."""
    return MIN_PYTHON <= ver[:2] < MAX_PYTHON_EXCLUSIVE


def venv_python(venv_dir: Path = VENV_DIR) -> Path:
    if sys.platform == "win32":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _is_path_inside(child: Path, parent: Path) -> bool:
    try:
        return child.resolve().is_relative_to(parent.resolve())
    except OSError:
        return False


def _probe_python_cmd(cmd: list[str]) -> Optional[tuple[str, tuple[int, int]]]:
    try:
        res = subprocess.run(
            [*cmd, "-c", "import sys; print(sys.executable); print(f'{sys.version_info[0]}.{sys.version_info[1]}')"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
    if len(lines) < 2:
        return None
    exe_path, ver_str = lines[0], lines[1]
    try:
        parts = ver_str.split(".", 1)
        ver = (int(parts[0]), int(parts[1]))
    except (ValueError, IndexError):
        return None
    if not is_python_supported(ver):
        return None
    if not Path(exe_path).exists():
        return None
    return exe_path, ver


def pick_base_python(exclude_dir: Optional[Path] = None) -> str:
    """Find a working Python 3.12-3.14 interpreter (preferring 3.12)."""
    candidates: list[list[str]] = []

    if is_python_supported(sys.version_info[:2]):
        candidates.append([sys.executable])

    if sys.platform == "win32" and shutil.which("py"):
        for minor in SUPPORTED_MINORS:
            candidates.append(["py", f"-3.{minor}"])

    for minor in SUPPORTED_MINORS:
        exe = shutil.which(f"python3.{minor}")
        if exe:
            candidates.append([exe])

    for fallback_name in ("python3", "python"):
        exe = shutil.which(fallback_name)
        if exe:
            candidates.append([exe])

    for cmd in candidates:
        raw_path = Path(cmd[0])
        if exclude_dir is not None and raw_path.is_absolute():
            # Reject symlinks/binaries located inside exclude_dir before even resolving
            if _is_path_inside(raw_path, exclude_dir) or raw_path.parent == exclude_dir / "bin" or raw_path.parent == exclude_dir / "Scripts":
                continue
        probed = _probe_python_cmd(cmd)
        if probed is None:
            continue
        exe_path, _ = probed
        if exclude_dir is not None and _is_path_inside(Path(exe_path), exclude_dir):
            continue
        return exe_path

    raise RuntimeError(
        "No supported Python interpreter (3.12–3.14, >=3.12,<3.15) found. "
        "Install Python 3.12 from python.org or your OS package manager."
    )


def inspect_venv_health(
    venv_dir: Path = VENV_DIR,
    root: Path = ROOT,
    check_imports: bool = True,
) -> tuple[bool, str]:
    """Verify virtualenv interpreter, prefix, pip, and optionally core module imports."""
    if not venv_dir.is_dir():
        return False, f"virtualenv directory missing: {venv_dir}"

    py = venv_python(venv_dir)
    if py.is_symlink() and not py.exists():
        return False, f"dangling python symlink in virtualenv: {py}"
    if not py.is_file():
        return False, f"virtualenv python missing or not a file: {py}"

    try:
        res = subprocess.run(
            [str(py), "-c", _VENV_PROBE_CODE, str(venv_dir)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"virtualenv python unrunnable: {exc}"

    if res.returncode != 0:
        detail = (res.stderr or res.stdout).strip() or f"exit code {res.returncode}"
        return False, detail

    try:
        pip_res = subprocess.run(
            [str(py), "-m", "pip", "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"pip unrunnable in virtualenv: {exc}"

    if pip_res.returncode != 0:
        detail = (pip_res.stderr or pip_res.stdout).strip() or f"exit code {pip_res.returncode}"
        return False, f"pip broken in virtualenv: {detail}"

    if check_imports:
        env = os.environ.copy()
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(root) if not existing_pp else f"{root}{os.pathsep}{existing_pp}"
        try:
            imp_res = subprocess.run(
                [str(py), "-c", _IMPORT_PROBE_CODE],
                cwd=str(root),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"import check failed to execute: {exc}"
        if imp_res.returncode != 0:
            detail = (imp_res.stderr or imp_res.stdout).strip() or f"exit code {imp_res.returncode}"
            return False, f"required imports failed: {detail}"

    return True, "ok"


def _reexec_outside_venv(external_py: str, extra_args: Sequence[str]) -> int:
    """Re-launch install.py using an interpreter outside the target virtualenv."""
    cmd = [external_py, str(Path(__file__).resolve()), *extra_args]
    print(f"[setup] Re-launching installer outside .venv via {external_py} ...")
    if sys.platform == "win32":
        rc = subprocess.call(cmd)
        raise SystemExit(rc)
    os.execv(external_py, cmd)
    return 0  # unreachable


def print_system_hints() -> None:
    try:
        sys.path.insert(0, str(ROOT))
        from ass2pgs_app.core.deps import platform_install_instructions

        hints = platform_install_instructions()
        key = "Windows" if sys.platform == "win32" else ("macOS" if sys.platform == "darwin" else "Linux")
        print(f"\n--- System package commands ({key}) ---")
        print(hints[key])
        print("-------------------------------------------------------------------------------\n")
    except Exception:
        print("\nSee README.md for Windows/Linux/macOS system dependency commands.\n")


def ensure_venv(
    recreate_if_broken: bool = True,
    force_repair: bool = False,
    venv_dir: Path = VENV_DIR,
    root: Path = ROOT,
) -> Path:
    py = venv_python(venv_dir)
    if venv_dir.exists() or venv_dir.is_symlink():
        if force_repair:
            needs_rebuild = True
            reason = "--repair requested"
        elif recreate_if_broken:
            healthy, reason = inspect_venv_health(venv_dir, root, check_imports=False)
            needs_rebuild = not healthy
        else:
            if py.is_file() and not (py.is_symlink() and not py.exists()):
                print(f"[setup] Using existing virtual environment: {venv_dir}")
                return py
            needs_rebuild = True
            reason = "virtualenv python missing"

        if not needs_rebuild:
            print(f"[setup] Using existing virtual environment: {venv_dir}")
            return py

        print(f"[setup] Rebuilding stale/broken .venv ({reason})...")
        running_from_target = (
            _is_path_inside(Path(sys.executable), venv_dir)
            or _is_path_inside(Path(sys.prefix), venv_dir)
        )
        if running_from_target:
            external_py = pick_base_python(exclude_dir=venv_dir)
            _reexec_outside_venv(external_py, ["--repair"])

        if venv_dir.is_symlink():
            venv_dir.unlink()
        else:
            shutil.rmtree(venv_dir)

    base_py = pick_base_python(exclude_dir=venv_dir)
    print(f"[setup] Creating .venv using {base_py} ...")
    uv = shutil.which("uv")
    if uv:
        subprocess.run([uv, "venv", "--seed", "--python", base_py, str(venv_dir)], check=True)
    else:
        subprocess.run([base_py, "-m", "venv", str(venv_dir)], check=True)
    return py


def install_python_deps(py: Path, root: Path = ROOT) -> None:
    print("[setup] Installing Python dependencies (PySide6, rich, SUPer)...")
    if not shutil.which("git"):
        print("[warn] 'git' not found on PATH — required to install SUPer's GitHub dependencies.")
    req_file = root / "requirements.txt"
    lock_file = root / "requirements-lock.txt"
    constraint_args = ["-c", str(lock_file)] if lock_file.is_file() else []

    uv = shutil.which("uv")
    if uv:
        subprocess.run([uv, "pip", "install", "--python", str(py), "setuptools", "wheel"], check=True)
        subprocess.run(
            [uv, "pip", "install", "--python", str(py), *constraint_args, "-r", str(req_file)],
            check=True,
        )
    else:
        subprocess.run([str(py), "-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel"], check=True)
        subprocess.run(
            [str(py), "-m", "pip", "install", *constraint_args, "-r", str(req_file)],
            check=True,
        )


def check_or_build_ass2bdnxml() -> bool:
    candidates = [A2B_BIN, ROOT / "bin" / A2B_EXE_NAME]
    which = shutil.which("ass2bdnxml")
    if which:
        candidates.append(Path(which))

    for cand in candidates:
        if cand.is_file():
            try:
                res = subprocess.run(
                    [str(cand), "--version"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=5,
                )
                if res.returncode == 0:
                    print(f"[setup] ass2bdnxml ready: {cand}")
                    return True
            except OSError:
                pass

    if A2B_DIR.is_dir() and shutil.which("meson") and shutil.which("ninja"):
        builddir = A2B_DIR / "builddir"
        print("[setup] Building ass2bdnxml via meson + ninja...")
        try:
            if builddir.exists():
                rc = subprocess.run(["meson", "setup", "--reconfigure", str(builddir), str(A2B_DIR)])
                if rc.returncode != 0:
                    print("[setup] --reconfigure failed; retrying with --wipe...")
                    subprocess.run(["meson", "setup", "--wipe", str(builddir), str(A2B_DIR)], check=True)
            else:
                subprocess.run(["meson", "setup", str(builddir), str(A2B_DIR)], check=True)
            subprocess.run(["ninja", "-C", str(builddir)], check=True)
            print(f"[setup] Built ass2bdnxml -> {A2B_BIN}")
            return True
        except subprocess.CalledProcessError as exc:
            print(f"[warn] ass2bdnxml build failed: {exc}")
            print_system_hints()
            return False

    print("[warn] ass2bdnxml binary not found and meson/ninja are not on PATH.")
    print_system_hints()
    return False


def verify_imports(py: Path, root: Path = ROOT) -> bool:
    print("[setup] Verifying core imports...")
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(root) if not existing_pp else f"{root}{os.pathsep}{existing_pp}"
    res = subprocess.run(
        [str(py), "-c", _IMPORT_PROBE_CODE],
        cwd=str(root),
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return res.returncode == 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="install.py",
        description="Cross-platform ASS2PGS virtualenv setup, health check, and recovery tool.",
    )
    parser.add_argument(
        "--check-venv",
        action="store_true",
        help="Check .venv interpreter, sys.prefix, pip, and core imports without modifying anything.",
    )
    parser.add_argument(
        "--repair",
        action="store_true",
        help="Force removal and recreation of .venv before reinstalling pinned dependencies.",
    )
    args = parser.parse_args(argv)

    if args.check_venv:
        ok, detail = inspect_venv_health(VENV_DIR, ROOT, check_imports=True)
        print(f"[check-venv] {'OK' if ok else 'FAILED'}: {detail}")
        return 0 if ok else 1

    print("=== ASS2PGS Setup & Virtualenv Recovery (SlateFrame UI) ===")
    try:
        pick_base_python(exclude_dir=VENV_DIR if args.repair else None)
    except RuntimeError as exc:
        print(f"[error] {exc}")
        return 1

    try:
        py = ensure_venv(recreate_if_broken=True, force_repair=args.repair)
        install_python_deps(py)
    except (subprocess.CalledProcessError, RuntimeError) as exc:
        print(f"[error] Python setup failed: {exc}")
        print_system_hints()
        return 1

    a2b_ok = check_or_build_ass2bdnxml()
    imports_ok = verify_imports(py)

    quoted_py = f'"{py}"' if sys.platform == "win32" else shlex.quote(str(py))
    print("\n=== Setup Summary ===")
    print(f"  Virtualenv:   {VENV_DIR}")
    print(f"  Python deps:  {'OK' if imports_ok else 'FAILED'}")
    print(f"  ass2bdnxml:   {'OK' if a2b_ok else 'MISSING (see hints above)'}")
    print("\nNext steps:")
    if sys.platform == "win32":
        print("  GUI:  launch_gui.bat")
    else:
        print("  GUI:  ./launch_gui.sh")
    print(f"  CLI:  {quoted_py} ass2pgs.py")
    if not imports_ok or not a2b_ok:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
