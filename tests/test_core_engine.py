"""Unit tests for ASS priority rules and Qt-free `ass2pgs_app.core`."""

from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import patch

import pytest

import ass2pgs
from ass2pgs_app.core.deps import inspect_dependencies, platform_install_instructions
from ass2pgs_app.core.paths import find_ass2bdnxml, get_config_dir, get_project_root
from ass2pgs_app.core.runner import (
    BatchJobItem,
    ConversionConfig,
    build_effective_summary,
    resolve_output_dir,
    run_single_job,
)
from ass2pgs_app.core.settings import SettingsStore
from tests.helpers import make_ass_file


def test_ass_priority_over_video(tmp_path: Path) -> None:
    ass_p = make_ass_file(
        tmp_path / "[Test] Ep01.ass",
        "PlayResX: 1280\nPlayResY: 720\nFPS: 29.97\nTimer: 100.0000\nYCbCr Matrix: TV.601",
    )
    fake_vid = ass2pgs.VideoInfo(
        path=tmp_path / "[Test] Ep01.mkv",
        width=1920,
        height=818,
        fps_str="23.976",
        fps_float=24000 / 1001,
        bt_matrix=2020,
    )
    with patch.object(ass2pgs, "find_companion_video", return_value=fake_vid):
        t = ass2pgs.resolve_file_target(ass_p, None, None, None, 1920)
        assert (t.canvas_w, t.canvas_h) == (1280, 720)
        assert t.res_source == "ASS PlayRes"
        assert t.fps_str == "29.97"
        assert t.fps_source == "ASS FPS"
        assert t.bt_matrix == 2020
        assert "video:" in t.bt_source


def test_unknown_video_bt_falls_back_to_ass_ycbcr(tmp_path: Path) -> None:
    ass_p = make_ass_file(
        tmp_path / "ep_bt.ass",
        "PlayResX: 1920\nPlayResY: 1080\nYCbCr Matrix: TV.601",
    )
    fake_vid = ass2pgs.VideoInfo(
        path=tmp_path / "ep_bt.mkv",
        width=1920,
        height=1080,
        fps_str="24",
        fps_float=24.0,
        bt_matrix=None,
    )
    with patch.object(ass2pgs, "find_companion_video", return_value=fake_vid):
        t = ass2pgs.resolve_file_target(ass_p, None, None, None, 1920)
        assert t.bt_matrix == 601
        assert "ASS YCbCr" in t.bt_source


def test_layout_res_and_rational_fps(tmp_path: Path) -> None:
    ass_p = make_ass_file(
        tmp_path / "ep02.ass",
        "PlayResX: 1280\nPlayResY: 720\nLayoutResX: 1920\nLayoutResY: 1080\nFrameRate: 24000/1001",
    )
    with patch.object(ass2pgs, "find_companion_video", return_value=None):
        t = ass2pgs.resolve_file_target(ass_p, None, None, None, 1920)
        assert (t.canvas_w, t.canvas_h) == (1920, 1080)
        assert t.res_source == "ASS LayoutRes"
        assert t.fps_str == "23.976"
        assert t.fps_source == "ASS FrameRate"


def test_timer_ignored_and_video_fallback(tmp_path: Path) -> None:
    ass_p = make_ass_file(tmp_path / "ep03.ass", "PlayResX: 1280\nPlayResY: 720\nTimer: 100.0000")
    fake_vid = ass2pgs.VideoInfo(
        path=tmp_path / "ep03.mkv",
        width=1920,
        height=1080,
        fps_str="24",
        fps_float=24.0,
        bt_matrix=709,
    )
    with patch.object(ass2pgs, "find_companion_video", return_value=fake_vid):
        t = ass2pgs.resolve_file_target(ass_p, None, None, None, 1920)
        assert (t.canvas_w, t.canvas_h) == (1280, 720)
        assert t.fps_str == "24"
        assert "video:" in t.fps_source
    with patch.object(ass2pgs, "find_companion_video", return_value=None):
        t2 = ass2pgs.resolve_file_target(ass_p, None, None, None, 1920)
        assert t2.fps_str == "25"
        assert t2.fps_source == "default"


def test_rational_fps_override_and_ycbcr_fallback(tmp_path: Path) -> None:
    ass_p = make_ass_file(tmp_path / "ep04.ass", "PlayResX: 720\nPlayResY: 480\nYCbCr Matrix: TV.601")
    with patch.object(ass2pgs, "find_companion_video", return_value=None):
        t = ass2pgs.resolve_file_target(ass_p, (1920, 888), "24000/1001", None, 1920)
        assert (t.canvas_w, t.canvas_h) == (1920, 888)
        assert t.res_source == "manual"
        assert t.fps_str == "23.976"
        assert t.fps_source == "manual"
        assert t.bt_matrix == 601


def test_read_ass_text_bom_safety(tmp_path: Path) -> None:
    p_cp = tmp_path / "cp1252.ass"
    raw = "[Script Info]\nTitle: Café\n".encode("cp1252")
    assert len(raw) % 2 == 0 or True
    p_cp.write_bytes(raw)
    assert "Café" in ass2pgs.read_ass_text(p_cp)

    p_u16 = tmp_path / "utf16.ass"
    p_u16.write_bytes("[Script Info]\nTitle: 日本語\n".encode("utf-16"))
    assert "日本語" in ass2pgs.read_ass_text(p_u16)


def test_collect_ass_files_case_insensitive(tmp_path: Path) -> None:
    (tmp_path / "a.ass").write_text("", encoding="utf-8")
    (tmp_path / "b.ASS").write_text("", encoding="utf-8")
    (tmp_path / "c.srt").write_text("", encoding="utf-8")
    found = ass2pgs.collect_ass_files([tmp_path])
    assert {f.name for f in found} == {"a.ass", "b.ASS"}


def test_companion_video_boundary_matching(tmp_path: Path) -> None:
    (tmp_path / "Show - 1.mkv").write_bytes(b"")
    (tmp_path / "Show - 10.mkv").write_bytes(b"")
    ass_10 = make_ass_file(tmp_path / "Show - 10.eng.ass", "PlayResX: 1920\nPlayResY: 1080")
    probed_paths: list[Path] = []

    def fake_probe(vpath: Path, ffprobe_bin=None):
        probed_paths.append(vpath)
        return ass2pgs.VideoInfo(path=vpath, width=1920, height=1080, fps_str="24", fps_float=24.0)

    with patch.object(ass2pgs, "probe_video", side_effect=fake_probe):
        res = ass2pgs.find_companion_video(ass_10)
    assert res is not None and res.path.name == "Show - 10.mkv"


def test_settings_store_persistence_corrupt_and_recents(tmp_path: Path) -> None:
    cfg_path = tmp_path / "nested" / "settings.json"
    store = SettingsStore(path=cfg_path)
    store.set_setting("theme", "light")
    store.set_setting("ui_scale", 125)
    store.remember("input", tmp_path)
    assert store.toggle_pin(tmp_path) is True

    reloaded = SettingsStore(path=cfg_path)
    assert reloaded.get_setting("theme") == "light"
    assert reloaded.get_setting("ui_scale") == 125
    assert str(tmp_path) in reloaded.recent("input")
    assert reloaded.is_pinned(tmp_path) is True

    cfg_path.write_text("{corrupt json", encoding="utf-8")
    recovered = SettingsStore(path=cfg_path)
    assert recovered.get_setting("theme") == "dark"


def test_paths_and_deps_inspection(tmp_path: Path) -> None:
    assert (get_project_root() / "ass2pgs.py").is_file()
    assert get_config_dir("ass2pgs").name == "ass2pgs"

    fake_bin = tmp_path / "ass2bdnxml"
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    assert find_ass2bdnxml(custom_path=fake_bin) == fake_bin.resolve()

    deps = inspect_dependencies()
    assert len(deps) >= 5
    names = {d.name for d in deps}
    assert "Python" in names
    assert "SUPer PGS Encoder" in names
    instructions = platform_install_instructions()
    assert set(instructions.keys()) == {"Linux", "macOS", "Windows"}


def test_runner_default_output_and_summary(tmp_path: Path) -> None:
    ass_p = make_ass_file(tmp_path / "ep01.ass", "PlayResX: 1920\nPlayResY: 1080\nFPS: 24")
    cfg = ConversionConfig(use_default_output=True)
    assert resolve_output_dir(ass_p, cfg) == (tmp_path / "PGS").resolve()

    cfg_custom = ConversionConfig(use_default_output=False, output_dir=tmp_path / "custom")
    assert resolve_output_dir(ass_p, cfg_custom) == (tmp_path / "custom").resolve()

    fake_vid = ass2pgs.VideoInfo(
        path=tmp_path / "ep01.mkv",
        width=1920,
        height=818,
        fps_str="23.976",
        fps_float=24000 / 1001,
        bt_matrix=709,
    )
    with patch.object(ass2pgs, "find_companion_video", return_value=fake_vid):
        job = BatchJobItem(ass_path=ass_p)
        summary = build_effective_summary([job], cfg)
        assert "PGS" in summary["output"]
        assert "ASS prioritized over video 1920x818" in summary["resolution"]
        assert "ASS prioritized over video 23.976 fps" in summary["fps"]
        assert "Fallback Res/FPS" in summary["video_purpose"]
        assert "MKV embedded font extraction" in summary["video_purpose"]


def test_runner_cooperative_cancel_hermetic(tmp_path: Path) -> None:
    ass_p = make_ass_file(tmp_path / "ep_cancel.ass", "PlayResX: 1920\nPlayResY: 1080")
    cfg = ConversionConfig(use_default_output=True)
    job = BatchJobItem(ass_path=ass_p)
    ev = threading.Event()
    ev.set()
    with pytest.raises(ass2pgs.ConversionCancelledError):
        run_single_job(
            item=job,
            config=cfg,
            mkv_font_cache={},
            shared_temp_root=tmp_path,
            cancel_event=ev,
        )
