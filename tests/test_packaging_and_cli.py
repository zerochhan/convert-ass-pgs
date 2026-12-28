"""Black-box acceptance tests for CLI, frozen runtime contracts, packaging, and CI workflows."""

from __future__ import annotations

import importlib.util
import os
import struct
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import ass2pgs
from ass2pgs_app.core import paths as core_paths
from ass2pgs_app.core import runner as core_runner
from ass2pgs_app.core.deps import DependencyStatus
from ass2pgs_app.core.settings import SettingsStore
from ass2pgs_app.ui import main_window as ui_main_window
from ass2pgs_app.ui.main_window import MainWindow
from ass2pgs_app.ui.qt_compat import QApplication
from tests.helpers import make_ass_file

ROOT = Path(__file__).resolve().parent.parent


def _load_build_release():
    mod_path = ROOT / "packaging" / "build_release.py"
    spec = importlib.util.spec_from_file_location("ass2pgs_build_release", mod_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _isolated_gui_env(tmp_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["XDG_CONFIG_HOME"] = str(tmp_path / "xdg_config")
    env["APPDATA"] = str(tmp_path / "appdata")
    return env


def _build_minimal_pe64_with_imports(dll_names: list[str]) -> bytes:
    """Build a minimal 64-bit PE image with one .idata section importing *dll_names*."""
    dos_header = bytearray(0x80)
    dos_header[0:2] = b"MZ"
    struct.pack_into("<I", dos_header, 0x3C, 0x80)

    pe_sig = b"PE\x00\x00"
    coff = struct.pack("<HHIIIHH", 0x8664, 1, 0, 0, 0, 0xF0, 0x0022)

    imp_rva = 0x1000
    imp_file_off = 0x200
    # Build import descriptors + null terminator + ASCII DLL strings
    num_desc = len(dll_names) + 1
    names_rel_off = num_desc * 20
    desc_buf = bytearray(names_rel_off)
    str_buf = bytearray()
    for idx, dll in enumerate(dll_names):
        name_rva = imp_rva + names_rel_off + len(str_buf)
        struct.pack_into("<IIIII", desc_buf, idx * 20, 0, 0, 0, name_rva, 0)
        str_buf.extend(dll.encode("ascii") + b"\x00")
    section_data = bytes(desc_buf) + bytes(str_buf)
    imp_size = len(section_data)
    padded_section = section_data.ljust(0x200, b"\x00")

    opt = bytearray(0xF0)
    struct.pack_into("<H", opt, 0, 0x20B)  # PE32+
    struct.pack_into("<I", opt, 108, 16)    # NumberOfRvaAndSizes
    struct.pack_into("<II", opt, 112 + 8, imp_rva, imp_size)  # DataDirectory[1] = Import

    sec_hdr = bytearray(40)
    sec_hdr[0:8] = b".idata\x00\x00"
    struct.pack_into("<IIII", sec_hdr, 8, len(section_data), imp_rva, len(padded_section), imp_file_off)

    headers = bytes(dos_header) + pe_sig + coff + bytes(opt) + bytes(sec_hdr)
    assert len(headers) <= imp_file_off
    return headers.ljust(imp_file_off, b"\x00") + padded_section


# ---------------------------------------------------------------------------
# 1. CLI & --_super-cli entrypoints
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("args", "expected_sub"),
    [
        ([str(ROOT / "ass2pgs.py"), "--version"], "ass2pgs 2.0.0"),
        ([str(ROOT / "ass2pgs.py"), "--_super-cli", "--version"], ""),
        (["-m", "ass2pgs_app", "--_super-cli", "--version"], ""),
    ],
)
def test_cli_and_super_cli_entrypoints(args: list[str], expected_sub: str) -> None:
    res = subprocess.run(
        [sys.executable, *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    if expected_sub:
        assert expected_sub in (res.stdout + res.stderr)


# ---------------------------------------------------------------------------
# 2. GUI --check & --check-runtime
# ---------------------------------------------------------------------------


def test_gui_check_and_check_runtime_cli(tmp_path: Path) -> None:
    env = _isolated_gui_env(tmp_path)
    res_check = subprocess.run(
        [sys.executable, "-m", "ass2pgs_app", "--check"],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=25,
    )
    assert res_check.returncode == 0, res_check.stdout + res_check.stderr

    # Run live --check-runtime subprocess when native runtime deps are available on host
    if core_paths.find_ass2bdnxml() is not None and core_paths.find_imagequant() is not None:
        res_rt = subprocess.run(
            [sys.executable, "-m", "ass2pgs_app", "--check-runtime"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=25,
        )
        assert res_rt.returncode == 0, res_rt.stdout + res_rt.stderr
        assert "piliq / libimagequant" in res_rt.stdout


def test_verify_runtime_exit_codes(
    qapp: QApplication, tmp_settings: SettingsStore, capsys: pytest.CaptureFixture[str]
) -> None:
    ok_deps = [
        DependencyStatus(name="Python", required=True, ok=True, detail="3.12", install_hint=""),
        DependencyStatus(name="Qt 6 GUI", required=True, ok=True, detail="PySide6", install_hint=""),
        DependencyStatus(name="ass2bdnxml", required=True, ok=True, detail="ok", install_hint=""),
        DependencyStatus(name="SUPer PGS Encoder", required=True, ok=True, detail="ok", install_hint=""),
        DependencyStatus(name="ffprobe / ffmpeg", required=False, ok=False, detail="optional", install_hint=""),
    ]
    with (
        patch("ass2pgs_app.core.deps.inspect_dependencies", return_value=ok_deps),
        patch.object(core_paths, "find_imagequant", return_value="/mock/libimagequant.so"),
        patch("SUPer.optim.Quantizer.init_piliq", return_value=True),
    ):
        assert ui_main_window._verify_runtime(tmp_settings) == 0
        out = capsys.readouterr().out
        assert "[WARN] ffprobe / ffmpeg" in out
        assert "[OK] piliq / libimagequant" in out

    # Required dependency failure -> exit 1
    bad_req_deps = [
        DependencyStatus(name="ass2bdnxml", required=True, ok=False, detail="Not found", install_hint=""),
    ]
    with (
        patch("ass2pgs_app.core.deps.inspect_dependencies", return_value=bad_req_deps),
        patch.object(core_paths, "find_imagequant", return_value="/mock/libimagequant.so"),
        patch("SUPer.optim.Quantizer.init_piliq", return_value=True),
    ):
        assert ui_main_window._verify_runtime(tmp_settings) == 1
        assert "[FAIL] ass2bdnxml" in capsys.readouterr().out

    # piliq initialization failure -> exit 1
    with (
        patch("ass2pgs_app.core.deps.inspect_dependencies", return_value=ok_deps),
        patch.object(core_paths, "find_imagequant", return_value=None),
        patch("SUPer.optim.Quantizer.init_piliq", return_value=False),
    ):
        assert ui_main_window._verify_runtime(tmp_settings) == 1
        assert "[FAIL] piliq / libimagequant" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# 3. Frozen (sys.frozen / sys._MEIPASS) & windowed-mode contracts
# ---------------------------------------------------------------------------


def test_frozen_binary_imagequant_and_font_discovery(tmp_path: Path) -> None:
    exe_dir = tmp_path / "bundle"
    meipass_dir = tmp_path / "bundle" / "_internal"
    (exe_dir / "bin").mkdir(parents=True)
    (meipass_dir / "bin").mkdir(parents=True)
    (exe_dir / "fonts").mkdir(parents=True)
    (meipass_dir / "fonts").mkdir(parents=True)

    exe_name = "ass2bdnxml.exe" if sys.platform == "win32" else "ass2bdnxml"
    bundled_a2b = meipass_dir / "bin" / exe_name
    bundled_a2b.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    liq_name = (
        "libimagequant.dll"
        if sys.platform == "win32"
        else ("libimagequant.dylib" if sys.platform == "darwin" else "libimagequant.so")
    )
    bundled_liq = meipass_dir / "bin" / liq_name
    bundled_liq.write_bytes(b"fake-liq")

    (exe_dir / "fonts" / "FontExe.ttf").write_bytes(b"ttf")
    (meipass_dir / "fonts" / "FontInternal.otf").write_bytes(b"otf")
    (tmp_path / "sub").mkdir()
    ass_path = make_ass_file(tmp_path / "sub" / "ep.ass", "PlayResX: 1920\nPlayResY: 1080")

    fake_exe = exe_dir / ("ass2pgs.exe" if sys.platform == "win32" else "ass2pgs")
    fake_exe.write_bytes(b"")
    clean_root = tmp_path / "no_repo_root"
    clean_root.mkdir()

    with (
        patch.object(sys, "frozen", True, create=True),
        patch.object(sys, "_MEIPASS", str(meipass_dir), create=True),
        patch.object(sys, "executable", str(fake_exe)),
        patch.object(core_paths, "get_project_root", return_value=clean_root),
        patch.object(ass2pgs, "PROJECT_DIR", clean_root),
        patch.object(ass2pgs, "ASS2BDNXML_BIN", clean_root / "missing" / exe_name),
        patch.object(ass2pgs.shutil, "which", return_value=None),
    ):
        assert core_paths.find_ass2bdnxml() == bundled_a2b.resolve()
        assert core_paths.find_imagequant() == str(bundled_liq.resolve())

        with patch.object(ass2pgs.subprocess, "run") as mock_run:
            mock_run.return_value.returncode = 0
            assert ass2pgs.ensure_ass2bdnxml_binary() == bundled_a2b.resolve()

        work_dir = tmp_path / "work"
        work_dir.mkdir()
        merged = ass2pgs.prepare_merged_font_dir(
            ass_path=ass_path,
            companion_video=None,
            extra_font_dir=None,
            temp_root=tmp_path,
            mkv_font_cache={},
            job_workdir=work_dir,
        )
        assert merged is not None
        names = {p.name.split("_", 1)[1] for p in merged.iterdir()}
        assert names == {"FontExe.ttf", "FontInternal.otf"}


def test_windowed_none_streams_safety(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty_cwd = tmp_path / "empty_cwd"
    empty_cwd.mkdir()
    monkeypatch.chdir(empty_cwd)

    with (
        patch.object(sys, "stdout", None),
        patch.object(sys, "stderr", None),
        patch.object(sys, "stdin", None),
        patch.object(sys, "argv", ["ass2pgs.py"]),
    ):
        null_console = ass2pgs._create_console()
        with patch.object(ass2pgs, "console", null_console):
            ass2pgs._safe_console_print("safe message while stdout/stderr are None")
            with pytest.raises(SystemExit) as exc_info:
                ass2pgs.main()
            assert "No .ass files found" in str(exc_info.value)

    # Also verify `ass2pgs_app/__main__.py` frozen None stdout/stderr guard end-to-end
    probe_code = (
        "import runpy, sys\n"
        "sys.frozen = True\n"
        "sys.stdout = None\n"
        "sys.stderr = None\n"
        "sys.argv = ['ass2pgs_app', '--check']\n"
        "runpy.run_module('ass2pgs_app', run_name='__main__')\n"
    )
    res = subprocess.run(
        [sys.executable, "-c", probe_code],
        cwd=str(ROOT),
        env=_isolated_gui_env(tmp_path),
        capture_output=True,
        text=True,
        timeout=25,
    )
    assert res.returncode == 0, res.stdout + res.stderr


def test_workspace_disables_build_button_when_frozen(
    qapp: QApplication, tmp_settings: SettingsStore
) -> None:
    with patch.object(sys, "frozen", True, create=True):
        win = MainWindow(settings=tmp_settings)
        ws = win.workspace
        assert not ws.build_a2b_btn.isEnabled()
        ws._update_action_states()
        assert not ws.build_a2b_btn.isEnabled()
        win.close()
        win.deleteLater()
        qapp.processEvents()


def test_runner_passes_resolved_ffprobe(tmp_path: Path) -> None:
    ass_p = make_ass_file(tmp_path / "ep.ass", "PlayResX: 1920\nPlayResY: 1080")
    cfg = core_runner.ConversionConfig(ffprobe_override="custom-ffprobe")
    resolved_fp = tmp_path / "bin" / "ffprobe"

    with (
        patch.object(core_runner, "find_ffprobe", return_value=resolved_fp),
        patch.object(ass2pgs, "resolve_file_target") as mock_resolve,
    ):
        core_runner.resolve_job_target(ass_p, cfg)
        assert mock_resolve.call_args.kwargs["ffprobe_bin"] == str(resolved_fp)

    item = core_runner.BatchJobItem(ass_path=ass_p)
    fake_a2b = tmp_path / "ass2bdnxml"
    with (
        patch.object(core_runner, "find_ass2bdnxml", return_value=fake_a2b),
        patch.object(ass2pgs, "ensure_ass2bdnxml_binary", return_value=fake_a2b),
        patch.object(core_runner, "get_python_executable", return_value=Path(sys.executable)),
        patch.object(core_runner, "find_ffprobe", return_value=resolved_fp),
        patch.object(ass2pgs, "convert_single_ass", return_value=tmp_path / "PGS" / "ep.sup") as mock_conv,
    ):
        core_runner.run_single_job(
            item=item,
            config=cfg,
            mkv_font_cache={},
            shared_temp_root=tmp_path,
        )
        assert mock_conv.call_args.kwargs["ffprobe_bin"] == str(resolved_fp)


# ---------------------------------------------------------------------------
# 4. packaging/build_release.py & CI/Release workflows
# ---------------------------------------------------------------------------


def test_build_release_cli_help_and_archive_naming() -> None:
    br = _load_build_release()
    res = subprocess.run(
        [sys.executable, str(ROOT / "packaging" / "build_release.py"), "--help"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert "--target" in res.stdout and "cli" in res.stdout and "gui" in res.stdout

    cases = [
        ("win32", "AMD64", "ass2pgs-cli-windows-x64.zip", "ass2pgs-gui-windows-x64.zip"),
        ("darwin", "arm64", "ass2pgs-cli-macos-arm64.tar.gz", "ass2pgs-gui-macos-arm64.tar.gz"),
        ("darwin", "x86_64", "ass2pgs-cli-macos-x64.tar.gz", "ass2pgs-gui-macos-x64.tar.gz"),
        ("linux", "x86_64", "ass2pgs-cli-linux-x64.tar.gz", "ass2pgs-gui-linux-x64.tar.gz"),
        ("linux", "aarch64", "ass2pgs-cli-linux-arm64.tar.gz", "ass2pgs-gui-linux-arm64.tar.gz"),
    ]
    for plat, mach, exp_cli, exp_gui in cases:
        with (
            patch.object(br.sys, "platform", plat),
            patch.object(br.platform, "machine", return_value=mach),
        ):
            cli_name = br.archive_filename("cli")
            gui_name = br.archive_filename("gui")
            assert cli_name == exp_cli
            assert gui_name == exp_gui
            assert cli_name != gui_name


def test_build_release_pe_helpers(tmp_path: Path) -> None:
    br = _load_build_release()
    assert br._is_windows_system_dll("KERNEL32.dll")
    assert br._is_windows_system_dll("api-ms-win-crt-runtime-l1-1-0.dll")
    assert not br._is_windows_system_dll("libass-9.dll")
    assert not br._is_windows_system_dll("libimagequant.dll")

    non_pe = tmp_path / "plain.bin"
    non_pe.write_bytes(b"not-a-pe")
    assert br._windows_pe_imports(non_pe, {}) == []

    pe_file = tmp_path / "sample.exe"
    pe_file.write_bytes(_build_minimal_pe64_with_imports(["KERNEL32.dll", "libass-9.dll"]))
    with patch.object(br.shutil, "which", return_value=None):
        imports = br._windows_pe_imports(pe_file, {})
    assert imports == ["KERNEL32.dll", "libass-9.dll"]


@pytest.mark.parametrize("wf_name", ["ci.yml", "release.yml"])
def test_github_workflows_matrix_and_release_separation(wf_name: str) -> None:
    wf_text = (ROOT / ".github" / "workflows" / wf_name).read_text(encoding="utf-8")
    for token in (
        "ubuntu-latest",
        "windows-latest",
        "macos-latest",
        "msys2/setup-msys2",
        "patchelf",
        "packaging/build_release.py --target cli",
        "packaging/build_release.py --target gui",
        "ass2pgs-cli-",
        "ass2pgs-gui-",
        "--_super-cli --version",
        "--check",
        "--check-runtime",
        "mscoree.dll",
        "hostfxr.dll",
        "coreclr.dll",
    ):
        assert token in wf_text, f"Missing expected workflow token {token!r} in {wf_name}"
