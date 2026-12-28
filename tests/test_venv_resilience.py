"""Hermetic resilience tests for Python version bounds, lockfiles, install.py, and launchers."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import install as installer
from ass2pgs_app.core import deps as core_deps

ROOT = Path(__file__).resolve().parent.parent


class _FakeVersionInfo(tuple):
    """Tuple subclass mimicking sys.version_info (.major, .minor, .micro, [:2])."""

    def __new__(cls, major: int, minor: int, micro: int = 0):
        return super().__new__(cls, (major, minor, micro, "final", 0))

    @property
    def major(self) -> int:
        return self[0]

    @property
    def minor(self) -> int:
        return self[1]

    @property
    def micro(self) -> int:
        return self[2]


def test_python_bounds_consistent_across_manifests() -> None:
    assert installer.MIN_PYTHON == core_deps.MIN_PYTHON == (3, 12)
    assert installer.MAX_PYTHON_EXCLUSIVE == core_deps.MAX_PYTHON_EXCLUSIVE == (3, 15)

    for v in ((3, 12), (3, 13), (3, 14)):
        assert installer.is_python_supported(v)
        assert core_deps.is_python_supported(v)
    for v in ((3, 10), (3, 11), (3, 15), (4, 0)):
        assert not installer.is_python_supported(v)
        assert not core_deps.is_python_supported(v)

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    proj = pyproject["project"]
    assert proj["requires-python"] == ">=3.12,<3.15"

    dep_map = {}
    for spec in proj["dependencies"]:
        for op in (">=", "<", "=="):
            if op in spec:
                pkg = spec.split(op, 1)[0].strip()
                dep_map[pkg] = spec
                break
    for expected_pkg in (
        "PySide6",
        "rich",
        "Pillow",
        "numpy",
        "opencv-python",
        "pyopencl",
        "SSIM-PIL",
        "timecode",
        "siphash24",
        "psutil",
    ):
        assert expected_pkg in dep_map
        assert "<" in dep_map[expected_pkg], f"Expected upper bound on {dep_map[expected_pkg]}"

    dev_deps = " ".join(proj["optional-dependencies"]["dev"])
    assert "pytest" in dev_deps
    assert "pyinstaller" in dev_deps

    req_lines = [
        ln.strip()
        for ln in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    assert "-c requirements-lock.txt" in req_lines

    lock_lines = [
        ln.strip()
        for ln in (ROOT / "requirements-lock.txt").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    locked_pkgs: dict[str, str] = {}
    for ln in lock_lines:
        assert "git+" not in ln and "file://" not in ln, f"Constraint file must only pin PyPI wheels: {ln}"
        assert "==" in ln, f"Lock line must be an exact == pin: {ln}"
        name, ver = ln.split("==", 1)
        locked_pkgs[name.strip().lower()] = ver.strip()

    for expected_locked in (
        "pyside6",
        "shiboken6",
        "rich",
        "pillow",
        "numpy",
        "opencv-python",
        "pyopencl",
        "ssim-pil",
        "timecode",
        "siphash24",
        "psutil",
        "tqdm",
        "cython",
        "brulegfx",
    ):
        assert expected_locked in locked_pkgs, f"Missing {expected_locked} in requirements-lock.txt"


def test_deps_inspect_enforces_python_bounds() -> None:
    with patch.object(core_deps.sys, "version_info", _FakeVersionInfo(3, 11, 9)):
        py_dep = next(d for d in core_deps.inspect_dependencies() if d.name == "Python")
        assert not py_dep.ok
        assert "3.12" in py_dep.install_hint

    with patch.object(core_deps.sys, "version_info", _FakeVersionInfo(3, 15, 0)):
        py_dep = next(d for d in core_deps.inspect_dependencies() if d.name == "Python")
        assert not py_dep.ok
        assert "3.12" in py_dep.detail

    with patch.object(core_deps.sys, "version_info", _FakeVersionInfo(3, 12, 16)):
        py_dep = next(d for d in core_deps.inspect_dependencies() if d.name == "Python")
        assert py_dep.ok

    with patch.object(core_deps.sys, "version_info", _FakeVersionInfo(3, 14, 2)):
        py_dep = next(d for d in core_deps.inspect_dependencies() if d.name == "Python")
        assert py_dep.ok

    instructions = core_deps.platform_install_instructions()
    for os_name, text in instructions.items():
        assert "3.12" in text, f"{os_name} instructions should reference Python 3.12-3.14"


def test_inspect_venv_health_detects_dangling_symlink_and_recreates(tmp_path: Path) -> None:
    venv_dir = tmp_path / ".venv"
    py_path = installer.venv_python(venv_dir)
    py_path.parent.mkdir(parents=True)
    stale_marker = venv_dir / "stale_marker.txt"
    stale_marker.write_text("old", encoding="utf-8")

    missing_target = tmp_path / "removed_python3.12"
    try:
        py_path.symlink_to(missing_target)
    except OSError as exc:
        pytest.skip(f"Symlink creation requires elevated privileges on this OS: {exc}")

    ok, msg = installer.inspect_venv_health(venv_dir, tmp_path, check_imports=False)
    assert not ok
    assert "dangling" in msg.lower()

    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(map(str, cmd)))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with (
        patch.object(installer, "pick_base_python", return_value=sys.executable),
        patch.object(installer.shutil, "which", return_value=None),
        patch.object(installer.subprocess, "run", side_effect=fake_run),
    ):
        returned_py = installer.ensure_venv(
            recreate_if_broken=True,
            venv_dir=venv_dir,
            root=tmp_path,
        )

    assert returned_py == py_path
    assert not stale_marker.exists(), "Stale .venv directory must be deleted before recreating"
    assert calls and calls[0][:3] == [sys.executable, "-m", "venv"]


def test_inspect_venv_health_rejects_moved_prefix_bad_version_broken_pip_and_imports(tmp_path: Path) -> None:
    # 1. Real interpreter inside a fake/moved venv triggers sys.prefix mismatch
    moved_venv = tmp_path / "moved_venv"
    moved_py = installer.venv_python(moved_venv)
    moved_py.parent.mkdir(parents=True)
    try:
        moved_py.symlink_to(Path(sys.executable))
    except OSError:
        shutil.copy2(sys.executable, moved_py)

    ok, msg = installer.inspect_venv_health(moved_venv, tmp_path, check_imports=False)
    assert not ok
    assert "sys.prefix mismatch" in msg

    # 2. Regular file placeholder for mocked subprocess checks
    venv_dir = tmp_path / ".venv"
    py = installer.venv_python(venv_dir)
    py.parent.mkdir(parents=True)
    py.write_text("#!/bin/sh\n", encoding="utf-8")

    # Unsupported Python version
    with patch.object(
        installer.subprocess,
        "run",
        return_value=SimpleNamespace(returncode=2, stdout="", stderr="unsupported python version 3.15"),
    ):
        ok, msg = installer.inspect_venv_health(venv_dir, tmp_path, check_imports=False)
        assert not ok
        assert "3.15" in msg

    # Broken pip
    def run_broken_pip(cmd, **kwargs):
        cmd_s = " ".join(map(str, cmd))
        if "-m pip --version" in cmd_s:
            return SimpleNamespace(returncode=1, stdout="", stderr="No module named pip")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with patch.object(installer.subprocess, "run", side_effect=run_broken_pip):
        ok, msg = installer.inspect_venv_health(venv_dir, tmp_path, check_imports=False)
        assert not ok
        assert "pip" in msg.lower()

    # Broken module import when check_imports=True, OK when check_imports=False
    def run_broken_import(cmd, **kwargs):
        cmd_s = " ".join(map(str, cmd))
        if "import rich" in cmd_s:
            return SimpleNamespace(returncode=1, stdout="", stderr="ModuleNotFoundError: No module named 'cv2'")
        return SimpleNamespace(returncode=0, stdout="pip 25.0.1", stderr="")

    with patch.object(installer.subprocess, "run", side_effect=run_broken_import):
        ok_no_imp, _ = installer.inspect_venv_health(venv_dir, tmp_path, check_imports=False)
        assert ok_no_imp
        ok_imp, msg_imp = installer.inspect_venv_health(venv_dir, tmp_path, check_imports=True)
        assert not ok_imp
        assert "cv2" in msg_imp


def test_ensure_venv_self_delete_guard(tmp_path: Path) -> None:
    venv_dir = tmp_path / ".venv"
    py = installer.venv_python(venv_dir)
    py.parent.mkdir(parents=True)
    py.write_text("", encoding="utf-8")
    marker = venv_dir / "keep_me.txt"
    marker.write_text("alive", encoding="utf-8")

    class _ReexecCalled(RuntimeError):
        pass

    with (
        patch.object(installer.sys, "executable", str(py)),
        patch.object(installer.sys, "prefix", str(venv_dir)),
    ):
        # Without any external Python, raises cleanly and never deletes .venv
        with patch.object(installer, "pick_base_python", side_effect=RuntimeError("no external python")):
            with pytest.raises(RuntimeError, match="no external python"):
                installer.ensure_venv(force_repair=True, venv_dir=venv_dir, root=tmp_path)
            assert marker.exists()

        # With an external Python available, delegates via _reexec_outside_venv before touching .venv
        with (
            patch.object(installer, "pick_base_python", return_value="/usr/bin/python3.12"),
            patch.object(installer, "_reexec_outside_venv", side_effect=_ReexecCalled("reexec")) as mock_reexec,
        ):
            with pytest.raises(_ReexecCalled):
                installer.ensure_venv(force_repair=True, venv_dir=venv_dir, root=tmp_path)
            mock_reexec.assert_called_once_with("/usr/bin/python3.12", ["--repair"])
            assert marker.exists()


def test_install_python_deps_uses_constraints_lockfile(tmp_path: Path) -> None:
    (tmp_path / "requirements.txt").write_text("-c requirements-lock.txt\nrich>=13,<16\n", encoding="utf-8")
    (tmp_path / "requirements-lock.txt").write_text("rich==15.0.0\n", encoding="utf-8")
    py = installer.venv_python(tmp_path / ".venv")

    pip_calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        pip_calls.append(list(map(str, cmd)))
        return SimpleNamespace(returncode=0)

    # pip branch
    with (
        patch.object(installer.shutil, "which", side_effect=lambda name: None if name == "uv" else "/usr/bin/git"),
        patch.object(installer.subprocess, "run", side_effect=fake_run),
    ):
        installer.install_python_deps(py, root=tmp_path)

    assert len(pip_calls) == 2
    assert pip_calls[1] == [
        str(py),
        "-m",
        "pip",
        "install",
        "-c",
        str(tmp_path / "requirements-lock.txt"),
        "-r",
        str(tmp_path / "requirements.txt"),
    ]

    # uv branch
    uv_calls: list[list[str]] = []

    def fake_uv_run(cmd, **kwargs):
        uv_calls.append(list(map(str, cmd)))
        return SimpleNamespace(returncode=0)

    with (
        patch.object(installer.shutil, "which", side_effect=lambda name: "/usr/bin/uv" if name == "uv" else "/usr/bin/git"),
        patch.object(installer.subprocess, "run", side_effect=fake_uv_run),
    ):
        installer.install_python_deps(py, root=tmp_path)

    assert len(uv_calls) == 2
    assert uv_calls[1] == [
        "/usr/bin/uv",
        "pip",
        "install",
        "--python",
        str(py),
        "-c",
        str(tmp_path / "requirements-lock.txt"),
        "-r",
        str(tmp_path / "requirements.txt"),
    ]


def test_pick_base_python_filters_versions_and_excludes_venv(tmp_path: Path) -> None:
    venv_dir = tmp_path / ".venv"
    venv_py = installer.venv_python(venv_dir)
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("", encoding="utf-8")

    ext_312 = tmp_path / "sys_bin" / "python3.12"
    ext_314 = tmp_path / "sys_bin" / "python3.14"
    ext_315 = tmp_path / "sys_bin" / "python3.15"
    ext_312.parent.mkdir(parents=True)
    for p in (ext_312, ext_314, ext_315):
        p.write_text("", encoding="utf-8")

    def fake_which(name: str):
        return {
            "python3.12": str(venv_py),  # inside venv -> must be excluded!
            "python3.13": None,
            "python3.14": str(ext_314),
            "python3": str(ext_315),
        }.get(name)

    def fake_probe(cmd: list[str]):
        exe = cmd[0]
        if exe == str(ext_314):
            return exe, (3, 14)
        if exe == str(ext_315):
            return exe, (3, 15)  # unsupported
        return None

    with (
        patch.object(installer.sys, "executable", str(venv_py)),
        patch.object(installer.shutil, "which", side_effect=fake_which),
        patch.object(installer, "_probe_python_cmd", side_effect=fake_probe),
    ):
        picked = installer.pick_base_python(exclude_dir=venv_dir)
        assert picked == str(ext_314)


def _write_exec(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell launcher end-to-end test")
def test_posix_launchers_recover_from_broken_imports_and_dangling_venv(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    shutil.copy2(ROOT / "launch_gui.sh", proj / "launch_gui.sh")
    shutil.copy2(ROOT / "ass2sup_batch.sh", proj / "ass2sup_batch.sh")
    (proj / "launch_gui.sh").chmod(0o755)
    (proj / "ass2sup_batch.sh").chmod(0o755)
    (proj / "ass2pgs.py").write_text("# stub\n", encoding="utf-8")

    # Stub ass2bdnxml so ass2sup_batch.sh does not attempt meson build
    _write_exec(proj / "bin" / "ass2bdnxml", "#!/usr/bin/env bash\nexit 0\n")

    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir()

    # Healthy fake venv python script template: writes invoked args when launched, succeeds on -c probe
    healthy_py_body = (
        "#!/usr/bin/env bash\n"
        "if [ \"${1:-}\" = \"-c\" ]; then\n"
        "    exit 0\n"
        "fi\n"
        "printf '%s\\n' \"$*\" >> \"$(dirname \"$0\")/../launched.log\"\n"
        "exit 0\n"
    )

    # Fake install.py executed by fake python3.12 during --repair
    (proj / "install.py").write_text(
        "REPAIR_FLAG\n",
        encoding="utf-8",
    )

    _write_exec(
        fake_bin / "python3.12",
        f"""#!/usr/bin/env bash
if [ "${{1:-}}" = "-c" ]; then
    exit 0
fi
if [ "${{2:-}}" = "--repair" ]; then
    rm -rf "{proj}/.venv"
    mkdir -p "{proj}/.venv/bin"
    cat <<'EOF' > "{proj}/.venv/bin/python"
{healthy_py_body}EOF
    chmod +x "{proj}/.venv/bin/python"
    echo "repaired" > "{proj}/repaired.flag"
    exit 0
fi
exit 1
""",
    )

    # Keep essential POSIX utilities on PATH plus fake_bin first
    test_env = os.environ.copy()
    test_env["PATH"] = f"{fake_bin}:/usr/bin:/bin"

    # Case 1: launch_gui.sh sees broken module import in .venv -> invokes install.py --repair -> launches
    _write_exec(
        proj / ".venv" / "bin" / "python",
        "#!/usr/bin/env bash\n"
        "if [ \"${1:-}\" = \"-c\" ]; then\n"
        "    echo 'ModuleNotFoundError: No module named SUPer' >&2\n"
        "    exit 1\n"
        "fi\n"
        "exit 1\n",
    )
    res_gui = subprocess.run(
        ["bash", str(proj / "launch_gui.sh"), "--check"],
        cwd=str(proj),
        env=test_env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert res_gui.returncode == 0, res_gui.stdout + res_gui.stderr
    assert (proj / "repaired.flag").is_file()
    assert "-m ass2pgs_app --check" in (proj / ".venv" / "launched.log").read_text(encoding="utf-8")

    # Case 2: ass2sup_batch.sh sees dangling .venv/bin/python symlink -> invokes install.py --repair -> runs ass2pgs.py
    (proj / "repaired.flag").unlink()
    (proj / ".venv" / "bin" / "python").unlink()
    (proj / ".venv" / "bin" / "python").symlink_to(tmp_path / "deleted_python3.12")

    res_cli = subprocess.run(
        ["bash", str(proj / "ass2sup_batch.sh"), "--version"],
        cwd=str(proj),
        env=test_env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert res_cli.returncode == 0, res_cli.stdout + res_cli.stderr
    assert (proj / "repaired.flag").is_file()
    assert f"{proj}/ass2pgs.py --version" in (proj / ".venv" / "launched.log").read_text(encoding="utf-8")

    # Case 3: Broken .venv and only unsupported python3 (3.15) on PATH -> fails clearly without looping
    (proj / ".venv" / "bin" / "python").unlink()
    bad_bin = tmp_path / "bad_bin"
    _write_exec(
        bad_bin / "python3",
        "#!/usr/bin/env bash\nexit 1\n",
    )
    for util in ("dirname", "readlink"):
        real_util = shutil.which(util)
        if real_util:
            (bad_bin / util).symlink_to(real_util)
    bad_env = os.environ.copy()
    bad_env["PATH"] = str(bad_bin)
    bash_exe = shutil.which("bash") or "/bin/bash"
    res_fail = subprocess.run(
        [bash_exe, str(proj / "launch_gui.sh")],
        cwd=str(proj),
        env=bad_env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert res_fail.returncode != 0
    assert "3.12-3.14" in res_fail.stderr


def test_launch_gui_bat_structure() -> None:
    bat = (ROOT / "launch_gui.bat").read_text(encoding="utf-8")
    assert "(3, 12) <= sys.version_info[:2] < (3, 15)" in bat
    assert "sys.prefix" in bat
    for mod in ("PySide6", "PyQt6", "SUPer", "brule", "piliq", "scenaristream", "PIL", "numpy", "cv2", "ass2pgs", "ass2pgs_app"):
        assert mod in bat
    assert "3.12 3.13 3.14" in bat
    assert "install.py\" --repair" in bat
