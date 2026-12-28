#!/usr/bin/env python3
"""Cross-platform standalone release builder for ASS2PGS (CLI and GUI).

Builds/stages `ass2bdnxml` with its full non-system shared-library closure into
`bin/`, packages standalone `--onedir` CLI or GUI bundles via PyInstaller,
ad-hoc signs macOS bundles, verifies `bin/ass2bdnxml(.exe) --version` inside
the built bundle, and outputs separate platform archives.
"""

from __future__ import annotations

import argparse
import ctypes.util
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Iterable, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent

WINDOWS_SYSTEM_DLLS = {
    "advapi32.dll",
    "bcrypt.dll",
    "cfgmgr32.dll",
    "comctl32.dll",
    "comdlg32.dll",
    "crypt32.dll",
    "d3d11.dll",
    "dwmapi.dll",
    "dwrite.dll",
    "dxgi.dll",
    "gdi32.dll",
    "gdiplus.dll",
    "imm32.dll",
    "iphlpapi.dll",
    "kernel32.dll",
    "msvcrt.dll",
    "netapi32.dll",
    "ntdll.dll",
    "ole32.dll",
    "oleaut32.dll",
    "opengl32.dll",
    "glu32.dll",
    "psapi.dll",
    "rpcrt4.dll",
    "secur32.dll",
    "setupapi.dll",
    "shell32.dll",
    "shlwapi.dll",
    "ucrtbase.dll",
    "user32.dll",
    "userenv.dll",
    "usp10.dll",
    "uxtheme.dll",
    "version.dll",
    "winmm.dll",
    "ws2_32.dll",
}

LINUX_EXCLUDED_LIB_PREFIXES = (
    "linux-vdso",
    "ld-linux",
    "libc.so",
    "libm.so",
    "libpthread.so",
    "librt.so",
    "libdl.so",
    "libresolv.so",
    "libutil.so",
    "libnsl.so",
    "libstdc++.so",
    "libgcc_s.so",
)


def normalized_arch() -> str:
    machine = platform.machine().lower()
    if machine in ("arm64", "aarch64"):
        return "arm64"
    if machine in ("x86_64", "amd64", "x64"):
        return "x64"
    return machine


def archive_filename(target: str) -> str:
    arch = normalized_arch()
    if sys.platform == "win32":
        return f"ass2pgs-{target}-windows-{arch}.zip"
    if sys.platform == "darwin":
        return f"ass2pgs-{target}-macos-{arch}.tar.gz"
    return f"ass2pgs-{target}-linux-{arch}.tar.gz"


def _run(cmd: list[str], env: Optional[dict[str, str]] = None, cwd: Optional[Path] = None) -> None:
    print(f"+ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, env=env, cwd=str(cwd) if cwd else None, check=True)


def _capture(cmd: list[str], env: Optional[dict[str, str]] = None) -> str:
    res = subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return res.stdout


def _find_ucrt64_root() -> Optional[Path]:
    """Locate MSYS2 UCRT64 root dynamically across local and GitHub Actions Windows."""
    msys2_loc = os.environ.get("MSYS2_LOCATION", "").strip()
    if msys2_loc:
        cand = Path(msys2_loc) / "ucrt64"
        if cand.is_dir():
            return cand

    mingw_prefix = os.environ.get("MINGW_PREFIX", "").strip()
    if mingw_prefix:
        cand = Path(mingw_prefix)
        if cand.is_dir():
            return cand

    for tool in ("gcc", "objdump"):
        found = shutil.which(tool)
        if found:
            exe_p = Path(found).resolve()
            if exe_p.parent.name.lower() == "bin" and exe_p.parent.parent.name.lower() == "ucrt64":
                if exe_p.parent.parent.is_dir():
                    return exe_p.parent.parent

    fallback = Path(r"C:\msys64\ucrt64")
    if fallback.is_dir():
        return fallback
    return None


def _build_env() -> dict[str, str]:
    env = os.environ.copy()
    if sys.platform == "win32":
        py_dir = Path(sys.executable).resolve().parent
        py_scripts = py_dir / "Scripts"
        path_parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
        for p in reversed([str(py_dir), str(py_scripts)]):
            if Path(p).is_dir():
                path_parts = [x for x in path_parts if os.path.normcase(x) != os.path.normcase(p)]
                path_parts.insert(0, p)

        ucrt_root = _find_ucrt64_root()
        if ucrt_root is not None:
            ucrt_bin = ucrt_root / "bin"
            ucrt_pc = ucrt_root / "lib" / "pkgconfig"
            if ucrt_bin.is_dir():
                ucrt_bin_str = str(ucrt_bin)
                if not any(os.path.normcase(x) == os.path.normcase(ucrt_bin_str) for x in path_parts):
                    path_parts.append(ucrt_bin_str)
            if ucrt_pc.is_dir():
                existing_pc = env.get("PKG_CONFIG_PATH", "")
                env["PKG_CONFIG_PATH"] = f"{ucrt_pc}{os.pathsep}{existing_pc}" if existing_pc else str(ucrt_pc)
            ucrt_gcc = ucrt_bin / "gcc.exe"
            if ucrt_gcc.is_file() and env.get("CC", "gcc") == "gcc":
                env["CC"] = str(ucrt_gcc)
            ucrt_pkgcfg = ucrt_bin / "pkg-config.exe"
            if ucrt_pkgcfg.is_file():
                env.setdefault("PKG_CONFIG", str(ucrt_pkgcfg))
        env["PATH"] = os.pathsep.join(path_parts)
        env.setdefault("CC", "gcc")
    elif sys.platform == "darwin":
        extra = [p for p in ("/opt/homebrew/bin", "/usr/local/bin") if Path(p).is_dir()]
        if extra:
            env["PATH"] = os.pathsep.join([*extra, env.get("PATH", "")])
    return env


def _build_ass2bdnxml(build_dir: Path, env: dict[str, str]) -> Path:
    src_dir = REPO_ROOT / "ass2bdnxml"
    env_path = env.get("PATH", "")
    meson_bin = shutil.which("meson", path=env_path)
    ninja_bin = shutil.which("ninja", path=env_path) or "ninja"

    meson_prefix: list[str]
    if sys.platform == "win32":
        ucrt_root = _find_ucrt64_root()
        if meson_bin is None and ucrt_root is not None:
            msys_meson = ucrt_root / "bin" / "meson"
            if msys_meson.is_file():
                meson_bin = str(msys_meson)
        if meson_bin is None:
            meson_prefix = ["meson"]
        elif Path(meson_bin).suffix.lower() not in (".exe", ".cmd", ".bat"):
            msys_py = (ucrt_root / "bin" / "python.exe") if ucrt_root is not None else None
            if msys_py is not None and msys_py.is_file():
                meson_prefix = [str(msys_py), meson_bin]
            else:
                meson_prefix = [sys.executable, meson_bin]
        else:
            meson_prefix = [meson_bin]
    else:
        meson_prefix = [meson_bin or "meson"]

    setup_cmd = [*meson_prefix, "setup", str(build_dir), str(src_dir)]
    if sys.platform.startswith("linux"):
        setup_cmd.append("-Dc_link_args=-Wl,-rpath,$ORIGIN")
    _run(setup_cmd, env=env)
    _run([ninja_bin, "-C", str(build_dir)], env=env)
    exe_name = "ass2bdnxml.exe" if sys.platform == "win32" else "ass2bdnxml"
    built = build_dir / exe_name
    if not built.is_file():
        raise FileNotFoundError(f"Expected built binary missing: {built}")
    return built


def _is_windows_system_dll(dll_name: str) -> bool:
    low = dll_name.lower()
    if low in WINDOWS_SYSTEM_DLLS:
        return True
    if low.startswith(("api-ms-win-", "ext-ms-win-")):
        return True
    return False


def _windows_pe_imports(pe_path: Path, env: dict[str, str]) -> list[str]:
    objdump = shutil.which("objdump", path=env.get("PATH", ""))
    if not objdump and sys.platform == "win32":
        ucrt_root = _find_ucrt64_root()
        if ucrt_root is not None:
            cand = ucrt_root / "bin" / "objdump.exe"
            if cand.is_file():
                objdump = str(cand)
    if objdump:
        out = _capture([objdump, "-p", str(pe_path)], env=env)
        return re.findall(r"DLL Name:\s*([^\s]+)", out, flags=re.IGNORECASE)

    # Pure-Python PE fallback if objdump is unavailable
    import struct

    data = pe_path.read_bytes()
    if data[:2] != b"MZ":
        return []
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe_off : pe_off + 4] != b"PE\x00\x00":
        return []
    coff_off = pe_off + 4
    num_sections = struct.unpack_from("<H", data, coff_off + 2)[0]
    opt_size = struct.unpack_from("<H", data, coff_off + 16)[0]
    opt_off = coff_off + 20
    magic = struct.unpack_from("<H", data, opt_off)[0]
    dd_off = opt_off + (112 if magic == 0x20B else 96)
    import_rva, import_size = struct.unpack_from("<II", data, dd_off + 8)
    if not import_rva or not import_size:
        return []

    sections: list[tuple[int, int, int, int]] = []
    sec_off = opt_off + opt_size
    for i in range(num_sections):
        s_off = sec_off + i * 40
        vsize, vaddr, rsize, rptr = struct.unpack_from("<IIII", data, s_off + 8)
        sections.append((vaddr, max(vsize, rsize), rptr, rsize))

    def rva_to_off(rva: int) -> Optional[int]:
        for vaddr, span, rptr, rsize in sections:
            if vaddr <= rva < vaddr + span:
                off = rptr + (rva - vaddr)
                if off < len(data):
                    return off
        return None

    imp_off = rva_to_off(import_rva)
    if imp_off is None:
        return []
    names: list[str] = []
    idx = 0
    while True:
        entry_off = imp_off + idx * 20
        if entry_off + 20 > len(data):
            break
        orig_first, _ts, _fwd, name_rva, first_thunk = struct.unpack_from("<IIIII", data, entry_off)
        if orig_first == 0 and name_rva == 0 and first_thunk == 0:
            break
        name_off = rva_to_off(name_rva)
        if name_off is not None:
            end = data.find(b"\x00", name_off)
            if end != -1:
                names.append(data[name_off:end].decode("ascii", errors="ignore"))
        idx += 1
    return names


def _find_windows_dll(dll_name: str, search_dirs: list[Path]) -> Optional[Path]:
    low = dll_name.lower()
    for d in search_dirs:
        if not d.is_dir():
            continue
        direct = d / dll_name
        if direct.is_file():
            return direct
        for entry in d.iterdir():
            if entry.is_file() and entry.name.lower() == low:
                return entry
    return None


def _stage_windows(built_exe: Path, staging_bin: Path, env: dict[str, str]) -> None:
    staging_bin.mkdir(parents=True, exist_ok=True)
    staged_exe = staging_bin / "ass2bdnxml.exe"
    shutil.copy2(built_exe, staged_exe)

    search_dirs: list[Path] = []
    ucrt_root = _find_ucrt64_root()
    if ucrt_root is not None:
        ucrt_bin = ucrt_root / "bin"
        if ucrt_bin.is_dir():
            search_dirs.append(ucrt_bin)
    win_root = Path(os.environ.get("SystemRoot", r"C:\Windows")).resolve()
    for raw_p in env.get("PATH", "").split(os.pathsep):
        if not raw_p:
            continue
        p = Path(raw_p)
        try:
            if p.resolve().is_relative_to(win_root):
                continue
        except OSError:
            pass
        if p.is_dir() and p not in search_dirs:
            search_dirs.append(p)

    liq_src = _find_windows_dll("libimagequant.dll", search_dirs)
    if liq_src is None:
        raise FileNotFoundError("Could not locate libimagequant.dll in MSYS2 UCRT64 or PATH.")
    staged_liq = staging_bin / "libimagequant.dll"
    shutil.copy2(liq_src, staged_liq)

    queue: list[Path] = [staged_exe, staged_liq]
    visited: set[str] = {staged_exe.name.lower(), staged_liq.name.lower()}

    while queue:
        cur = queue.pop(0)
        for dep_name in _windows_pe_imports(cur, env):
            dep_low = dep_name.lower()
            if dep_low in visited or _is_windows_system_dll(dep_name):
                continue
            src = _find_windows_dll(dep_name, search_dirs)
            if src is None:
                continue
            dst = staging_bin / src.name
            if not dst.exists():
                shutil.copy2(src, dst)
            visited.add(dep_low)
            visited.add(src.name.lower())
            queue.append(dst)


def _is_linux_excluded_lib(name: str) -> bool:
    return any(name.startswith(pref) for pref in LINUX_EXCLUDED_LIB_PREFIXES)


def _linux_ldd_deps(binary: Path, env: dict[str, str]) -> list[tuple[str, Path]]:
    out = _capture(["ldd", str(binary)], env=env)
    deps: list[tuple[str, Path]] = []
    for line in out.splitlines():
        m = re.match(r"^\s*([^\s]+)\s+=>\s+(/[^\s]+)\s+\(", line)
        if m:
            deps.append((m.group(1), Path(m.group(2))))
    return deps


def _find_linux_imagequant(env: dict[str, str]) -> Optional[Path]:
    pkg_cfg = shutil.which("pkg-config", path=env.get("PATH", ""))
    cand_dirs: list[Path] = []
    if pkg_cfg:
        try:
            libdir = _capture([pkg_cfg, "--variable=libdir", "imagequant"], env=env).strip()
            if libdir:
                cand_dirs.append(Path(libdir))
        except subprocess.CalledProcessError:
            pass
    cand_dirs.extend([
        Path("/usr/lib"),
        Path("/usr/lib/x86_64-linux-gnu"),
        Path("/usr/lib/aarch64-linux-gnu"),
        Path("/usr/lib64"),
        Path("/usr/local/lib"),
    ])
    for d in cand_dirs:
        if not d.is_dir():
            continue
        for name in ("libimagequant.so", "libimagequant.so.0.4", "libimagequant.so.0"):
            p = d / name
            if p.is_file():
                return p.resolve()
        matches = sorted(d.glob("libimagequant.so*"))
        if matches:
            return matches[0].resolve()
    found = ctypes.util.find_library("imagequant")
    if found and Path(found).is_file():
        return Path(found).resolve()
    return None


def _stage_linux(built_exe: Path, staging_bin: Path, env: dict[str, str]) -> None:
    staging_bin.mkdir(parents=True, exist_ok=True)
    staged_exe = staging_bin / "ass2bdnxml"
    shutil.copy2(built_exe, staged_exe)
    staged_exe.chmod(0o755)

    copied: set[str] = set()
    to_scan: list[Path] = [staged_exe]
    while to_scan:
        cur = to_scan.pop(0)
        for soname, resolved in _linux_ldd_deps(cur, env):
            if _is_linux_excluded_lib(soname) or soname in copied:
                continue
            if not resolved.is_file():
                continue
            dst = staging_bin / soname
            shutil.copy2(resolved.resolve(), dst)
            dst.chmod(0o755)
            copied.add(soname)
            to_scan.append(dst)

    # Ensure exact `.so` suffix exists for `piliq`
    liq_exact = staging_bin / "libimagequant.so"
    if not liq_exact.exists():
        staged_liq_candidates = sorted(staging_bin.glob("libimagequant.so*"))
        if staged_liq_candidates:
            shutil.copy2(staged_liq_candidates[0], liq_exact)
        else:
            src_liq = _find_linux_imagequant(env)
            if src_liq is None:
                raise FileNotFoundError("Could not locate libimagequant.so* on Linux.")
            shutil.copy2(src_liq, liq_exact)
        liq_exact.chmod(0o755)
        for soname, resolved in _linux_ldd_deps(liq_exact, env):
            if _is_linux_excluded_lib(soname) or soname in copied or not resolved.is_file():
                continue
            dst = staging_bin / soname
            shutil.copy2(resolved.resolve(), dst)
            dst.chmod(0o755)
            copied.add(soname)

    patchelf = shutil.which("patchelf", path=env.get("PATH", ""))
    if not patchelf:
        raise FileNotFoundError("patchelf is required on Linux to set $ORIGIN rpath.")
    for item in staging_bin.iterdir():
        if item.is_file() and (item.name == "ass2bdnxml" or ".so" in item.name):
            _run([patchelf, "--set-rpath", "$ORIGIN", str(item)], env=env)


def _macos_otool_deps(binary: Path, env: dict[str, str]) -> list[str]:
    out = _capture(["otool", "-L", str(binary)], env=env)
    deps: list[str] = []
    for line in out.splitlines()[1:]:
        s = line.strip()
        if not s:
            continue
        dep = s.split(" (", 1)[0].strip()
        if dep:
            deps.append(dep)
    return deps


def _macos_rpaths(binary: Path, env: dict[str, str]) -> list[Path]:
    out = _capture(["otool", "-l", str(binary)], env=env)
    rpaths: list[Path] = []
    lines = out.splitlines()
    for idx, line in enumerate(lines):
        if "cmd LC_RPATH" in line:
            for sub in lines[idx : idx + 6]:
                m = re.search(r"path\s+(.+?)\s+\(offset", sub)
                if m:
                    rpaths.append(Path(m.group(1)))
    return rpaths


def _resolve_macos_dep(dep: str, owner_orig: Path, env: dict[str, str]) -> Optional[Path]:
    if dep.startswith(("/usr/lib/", "/System/")):
        return None
    if dep.startswith("@loader_path/"):
        rel = dep[len("@loader_path/") :]
        cand = (owner_orig.parent / rel).resolve()
        return cand if cand.is_file() else None
    if dep.startswith("@rpath/"):
        rel = dep[len("@rpath/") :]
        for rp in _macos_rpaths(owner_orig, env):
            cand = (rp / rel).resolve()
            if cand.is_file():
                return cand
        for base in (Path("/opt/homebrew/lib"), Path("/usr/local/lib")):
            cand = (base / rel).resolve()
            if cand.is_file():
                return cand
        for opt_root in (Path("/opt/homebrew/opt"), Path("/usr/local/opt")):
            if opt_root.is_dir():
                for cand in opt_root.glob(f"*/lib/{rel}"):
                    if cand.is_file():
                        return cand.resolve()
        return None
    p = Path(dep)
    return p.resolve() if p.is_file() else None


def _find_macos_imagequant(env: dict[str, str]) -> Optional[Path]:
    pkg_cfg = shutil.which("pkg-config", path=env.get("PATH", ""))
    cand_dirs: list[Path] = []
    if pkg_cfg:
        try:
            libdir = _capture([pkg_cfg, "--variable=libdir", "imagequant"], env=env).strip()
            if libdir:
                cand_dirs.append(Path(libdir))
        except subprocess.CalledProcessError:
            pass
    cand_dirs.extend([Path("/opt/homebrew/lib"), Path("/usr/local/lib")])
    for d in cand_dirs:
        for name in ("libimagequant.dylib", "libimagequant.0.dylib"):
            p = d / name
            if p.is_file():
                return p.resolve()
    return None


def _stage_macos(built_exe: Path, staging_bin: Path, env: dict[str, str]) -> None:
    staging_bin.mkdir(parents=True, exist_ok=True)
    staged_exe = staging_bin / "ass2bdnxml"
    shutil.copy2(built_exe, staged_exe)
    staged_exe.chmod(0o755)

    origin_map: dict[Path, Path] = {staged_exe: built_exe.resolve()}
    queue: list[Path] = [staged_exe]
    copied_names: set[str] = set()

    while queue:
        cur = queue.pop(0)
        owner_orig = origin_map[cur]
        for dep in _macos_otool_deps(cur, env):
            if dep.startswith(("/usr/lib/", "/System/")):
                continue
            dep_name = Path(dep).name
            if dep_name == cur.name:
                continue
            resolved = _resolve_macos_dep(dep, owner_orig, env)
            if resolved is None:
                continue
            if dep_name not in copied_names:
                dst = staging_bin / dep_name
                shutil.copy2(resolved, dst)
                dst.chmod(dst.stat().st_mode | stat.S_IWUSR | stat.S_IRUSR | stat.S_IXUSR)
                copied_names.add(dep_name)
                origin_map[dst] = resolved
                queue.append(dst)

    liq_exact = staging_bin / "libimagequant.dylib"
    if not liq_exact.exists():
        staged_liq = sorted(staging_bin.glob("libimagequant*.dylib"))
        if staged_liq:
            shutil.copy2(staged_liq[0], liq_exact)
        else:
            src_liq = _find_macos_imagequant(env)
            if src_liq is None:
                raise FileNotFoundError("Could not locate libimagequant.dylib on macOS.")
            shutil.copy2(src_liq, liq_exact)
        liq_exact.chmod(liq_exact.stat().st_mode | stat.S_IWUSR | stat.S_IRUSR | stat.S_IXUSR)

    staged_dylibs = [p for p in staging_bin.iterdir() if p.is_file() and p.suffix == ".dylib"]
    staged_names = {p.name for p in staged_dylibs}

    for dylib in staged_dylibs:
        _run(["install_name_tool", "-id", f"@loader_path/{dylib.name}", str(dylib)], env=env)

    for binary in [staged_exe, *staged_dylibs]:
        for dep in _macos_otool_deps(binary, env):
            if dep.startswith(("/usr/lib/", "/System/")):
                continue
            dep_name = Path(dep).name
            if dep_name in staged_names and dep != f"@loader_path/{dep_name}":
                _run(
                    ["install_name_tool", "-change", dep, f"@loader_path/{dep_name}", str(binary)],
                    env=env,
                )

    for binary in [*staged_dylibs, staged_exe]:
        _run(["codesign", "--force", "--sign", "-", str(binary)], env=env)


def stage_native_binaries(build_dir: Path, staging_bin: Path, env: dict[str, str]) -> Path:
    built_exe = _build_ass2bdnxml(build_dir, env)
    if sys.platform == "win32":
        _stage_windows(built_exe, staging_bin, env)
    elif sys.platform == "darwin":
        _stage_macos(built_exe, staging_bin, env)
    else:
        _stage_linux(built_exe, staging_bin, env)
    return staging_bin


def _is_macos_macho(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            magic = fh.read(4)
    except OSError:
        return False
    return magic in (
        b"\xfe\xed\xfa\xce",
        b"\xce\xfa\xed\xfe",
        b"\xfe\xed\xfa\xcf",
        b"\xcf\xfa\xed\xfe",
        b"\xca\xfe\xba\xbe",
        b"\xbe\xba\xfe\xca",
    )


def _sign_macos_bundle(bundle_path: Path, target: str, env: dict[str, str]) -> None:
    if target == "gui":
        _run(["codesign", "--force", "--deep", "--sign", "-", str(bundle_path)], env=env)
        _run(["codesign", "--verify", "--deep", "--strict", str(bundle_path)], env=env)
        return

    # Plain directory (CLI): sign all Mach-O libraries/executables bottom-up
    macho_files: list[Path] = []
    for p in sorted(bundle_path.rglob("*")):
        if p.is_file() and not p.is_symlink() and (p.suffix in (".dylib", ".so") or _is_macos_macho(p)):
            macho_files.append(p)
    # Sign libraries before executables
    libs = [p for p in macho_files if p.suffix in (".dylib", ".so")]
    exes = [p for p in macho_files if p not in libs]
    for p in [*libs, *exes]:
        _run(["codesign", "--force", "--sign", "-", str(p)], env=env)
    _run(["codesign", "--verify", "--strict", str(bundle_path / "ass2pgs")], env=env)


def _find_bundled_ass2bdnxml(bundle_path: Path) -> Path:
    exe_name = "ass2bdnxml.exe" if sys.platform == "win32" else "ass2bdnxml"
    candidates = [
        bundle_path / "bin" / exe_name,
        bundle_path / "_internal" / "bin" / exe_name,
        bundle_path / "Contents" / "Frameworks" / "bin" / exe_name,
        bundle_path / "Contents" / "Resources" / "bin" / exe_name,
        bundle_path / "Contents" / "MacOS" / "bin" / exe_name,
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    raise FileNotFoundError(f"Bundled {exe_name} not found inside {bundle_path}")


def _verify_bundled_ass2bdnxml(bundle_path: Path) -> None:
    a2b = _find_bundled_ass2bdnxml(bundle_path)
    clean_env = os.environ.copy()
    if sys.platform == "win32":
        sys_root = os.environ.get("SystemRoot", r"C:\Windows")
        clean_env["PATH"] = f"{sys_root}\\System32;{sys_root};{sys_root}\\System32\\Wbem"
    else:
        clean_env["PATH"] = "/usr/bin:/bin"
    _run([str(a2b), "--version"], env=clean_env)


def _run_pyinstaller(
    target: str,
    staging_bin: Path,
    pyi_dist: Path,
    pyi_work: Path,
    pyi_spec: Path,
    env: dict[str, str],
) -> Path:
    config_ini = REPO_ROOT / "ass2bdnxml" / "SUPer" / "config.ini"
    if not config_ini.is_file():
        raise FileNotFoundError(f"Missing SUPer config.ini: {config_ini}")

    super_root = REPO_ROOT / "ass2bdnxml" / "SUPer"
    cmd: list[str] = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--distpath",
        str(pyi_dist),
        "--workpath",
        str(pyi_work),
        "--specpath",
        str(pyi_spec),
        "--paths",
        str(REPO_ROOT),
        "--paths",
        str(super_root),
        "--add-data",
        f"{staging_bin}{os.pathsep}bin",
        "--add-data",
        f"{config_ini}{os.pathsep}.",
    ]

    for pkg in ("SUPer", "brule", "piliq", "scenaristream", "SSIM_PIL", "pyopencl"):
        cmd.extend(["--collect-all", pkg])
    cmd.extend(["--collect-submodules", "rich"])
    for mod in (
        "supercli",
        "cv2",
        "PIL",
        "PIL.Image",
        "numpy",
        "timecode",
        "siphash24",
        "psutil",
        "tqdm",
    ):
        cmd.extend(["--hidden-import", mod])

    if target == "cli":
        bundle_name = "ass2pgs"
        cmd.extend([
            "--name",
            bundle_name,
            "--console",
            "--exclude-module",
            "PySide6",
            "--exclude-module",
            "PyQt6",
            "--exclude-module",
            "shiboken6",
            "--exclude-module",
            "tkinter",
            str(REPO_ROOT / "ass2pgs.py"),
        ])
        _run(cmd, env=env, cwd=REPO_ROOT)
        bundle_path = pyi_dist / bundle_name
    else:
        bundle_name = "ASS2PGS" if sys.platform == "darwin" else "ass2pgs-gui"
        cmd.extend([
            "--name",
            bundle_name,
            "--windowed",
            "--collect-submodules",
            "ass2pgs_app",
            "--hidden-import",
            "ass2pgs",
            "--hidden-import",
            "PySide6.QtCore",
            "--hidden-import",
            "PySide6.QtGui",
            "--hidden-import",
            "PySide6.QtWidgets",
            "--exclude-module",
            "PyQt6",
            "--exclude-module",
            "tkinter",
            str(REPO_ROOT / "ass2pgs_app" / "__main__.py"),
        ])
        _run(cmd, env=env, cwd=REPO_ROOT)
        bundle_path = pyi_dist / ("ASS2PGS.app" if sys.platform == "darwin" else bundle_name)

    if not bundle_path.exists():
        raise FileNotFoundError(f"Expected PyInstaller bundle missing: {bundle_path}")

    if sys.platform == "darwin":
        _sign_macos_bundle(bundle_path, target=target, env=env)

    _verify_bundled_ass2bdnxml(bundle_path)
    return bundle_path


def _create_archive(bundle_path: Path, out_archive: Path) -> Path:
    out_archive.parent.mkdir(parents=True, exist_ok=True)
    if out_archive.exists():
        out_archive.unlink()

    if out_archive.suffix == ".zip":
        with zipfile.ZipFile(out_archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for item in sorted(bundle_path.rglob("*")):
                arcname = Path(bundle_path.name) / item.relative_to(bundle_path)
                if item.is_dir():
                    continue
                zf.write(item, arcname.as_posix())
    else:
        with tarfile.open(out_archive, "w:gz") as tf:
            tf.add(bundle_path, arcname=bundle_path.name)

    print(f"Created archive: {out_archive} ({out_archive.stat().st_size / (1024 * 1024):.2f} MB)", flush=True)
    return out_archive


def build_release(target: str, output_dir: Path, skip_archive: bool = False) -> Path:
    env = _build_env()
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=f"ass2pgs_rel_{target}_") as tmp_str:
        tmp_root = Path(tmp_str)
        a2b_build = tmp_root / "a2b_build"
        staging_bin = tmp_root / "staging_bin"
        pyi_dist = tmp_root / "dist"
        pyi_work = tmp_root / "work"
        pyi_spec = tmp_root / "spec"

        stage_native_binaries(a2b_build, staging_bin, env)
        bundle_path = _run_pyinstaller(
            target=target,
            staging_bin=staging_bin,
            pyi_dist=pyi_dist,
            pyi_work=pyi_work,
            pyi_spec=pyi_spec,
            env=env,
        )

        if skip_archive:
            dest_bundle = output_dir / bundle_path.name
            if dest_bundle.exists():
                shutil.rmtree(dest_bundle)
            shutil.copytree(bundle_path, dest_bundle, symlinks=True)
            return dest_bundle

        archive_path = output_dir / archive_filename(target)
        return _create_archive(bundle_path, archive_path)


def parse_args(argv: Optional[Iterable[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build standalone ASS2PGS CLI or GUI release bundle.")
    parser.add_argument(
        "--target",
        choices=("cli", "gui"),
        required=True,
        help="Target bundle to build: 'cli' or 'gui'.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("dist"),
        help="Directory to write packaged release archive (default: dist/).",
    )
    parser.add_argument(
        "--skip-archive",
        action="store_true",
        help="Copy unpacked bundle into output-dir instead of creating .zip/.tar.gz.",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Optional[Iterable[str]] = None) -> int:
    args = parse_args(argv)
    build_release(target=args.target, output_dir=args.output_dir, skip_archive=args.skip_archive)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
