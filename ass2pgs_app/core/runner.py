"""Batch conversion config, job model, and cooperative-cancel execution wrapper."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import ass2pgs
from ass2pgs_app.core.paths import find_ass2bdnxml, find_ffprobe, get_python_executable


@dataclass
class ConversionConfig:
    output_dir: Optional[Path] = None
    use_default_output: bool = True
    preset_name: str = "compact"
    res_override: Optional[tuple[int, int]] = None
    fps_override: Optional[str] = None
    video_hint: Optional[Path] = None
    extra_fonts: Optional[Path] = None
    max_width: int = 1920
    threads: int = 0
    ass2bdnxml_override: Optional[Path] = None
    ffprobe_override: Optional[str] = None


@dataclass
class BatchJobItem:
    ass_path: Path
    enabled: bool = True
    target: Optional[ass2pgs.ResolvedTarget] = None
    status: str = "Ready"
    progress: float = 0.0
    elapsed: float = 0.0
    size_mb: Optional[float] = None
    output_sup: Optional[Path] = None
    error_msg: str = ""
    info_label: str = ""
    logs: list[str] = field(default_factory=list)


def resolve_output_dir(ass_path: Path, config: ConversionConfig) -> Path:
    """Return `<ass_dir>/PGS` when default output is enabled, else `config.output_dir`."""
    if config.use_default_output or config.output_dir is None:
        return ass_path.resolve().parent / "PGS"
    return Path(config.output_dir).resolve()


def resolve_job_target(ass_path: Path, config: ConversionConfig) -> ass2pgs.ResolvedTarget:
    """Resolve output canvas, FPS, and BT matrix following ASS-priority rules."""
    ffprobe_resolved = find_ffprobe(config.ffprobe_override or None)
    return ass2pgs.resolve_file_target(
        ass_path=ass_path.resolve(),
        res_override=config.res_override,
        fps_override=config.fps_override,
        video_hint=config.video_hint,
        max_width=config.max_width,
        ffprobe_bin=str(ffprobe_resolved) if ffprobe_resolved else (config.ffprobe_override or None),
    )


def build_effective_summary(
    jobs: list[BatchJobItem],
    config: ConversionConfig,
) -> dict[str, str]:
    """Build exact resolved defaults summary strings (with explicit video-ref purpose)."""
    active = [j for j in jobs if j.enabled] or jobs
    preset = ass2pgs.PRESETS.get(config.preset_name, ass2pgs.PRESETS["compact"])
    if not active:
        return {
            "files": "0 file(s)",
            "output": str(config.output_dir) if (not config.use_default_output and config.output_dir) else "<input_dir>/PGS (default)",
            "resolution": "—",
            "fps": "—",
            "color_matrix": "—",
            "video_ref": "None selected",
            "video_purpose": (
                "Fallback Res/FPS if absent in .ass, BT color matrix (601/709/2020), "
                "& MKV embedded font extraction. Inbuilt .ass Res/FPS always take priority."
            ),
            "preset": f"{preset.label} (karaoke: {'skipped' if preset.skip_karaoke else 'kept'}, fades: {'stripped' if preset.strip_fades else 'kept'}, max colors: {preset.max_colors}, dither: {preset.liq_dither})",
            "fonts": str(config.extra_fonts) if config.extra_fonts else "Auto (local fonts/ + MKV attachments)",
            "runtime": f"SUPer threads: {'auto' if config.threads == 0 else config.threads} · Max width: {config.max_width}px",
        }

    targets = [j.target or resolve_job_target(j.ass_path, config) for j in active]
    first = targets[0]

    # Output path summary
    out_dirs = {resolve_output_dir(j.ass_path, config) for j in active}
    if len(out_dirs) == 1:
        out_str = str(next(iter(out_dirs)))
        if config.use_default_output:
            out_str += " (default)"
    else:
        out_str = f"Per-file <input_dir>/PGS ({len(out_dirs)} folders)"

    # Resolution summary
    unique_res = {(t.canvas_w, t.canvas_h) for t in targets}
    if len(unique_res) == 1:
        res_str = f"{first.canvas_w}x{first.canvas_h} (source: {first.res_source})"
        if first.res_source.startswith("ASS ") and first.vid_info is not None:
            vw, vh = ass2pgs.normalize_canvas_dims(*first.vid_info.display_dims, max_width=config.max_width)
            if (vw, vh) != (first.canvas_w, first.canvas_h):
                res_str += f" — ASS prioritized over video {vw}x{vh}"
    else:
        res_str = f"Per-file (e.g. {first.canvas_w}x{first.canvas_h} via {first.res_source})"

    # FPS summary
    unique_fps = {t.fps_str for t in targets}
    if len(unique_fps) == 1:
        fps_str = f"{first.fps_str} fps (source: {first.fps_source})"
        if first.fps_source.startswith("ASS ") and first.vid_info is not None:
            if first.vid_info.fps_str != first.fps_str:
                fps_str += f" — ASS prioritized over video {first.vid_info.fps_str} fps"
    else:
        fps_str = f"Per-file (e.g. {first.fps_str} fps via {first.fps_source})"

    # Color matrix summary
    unique_bt = {t.bt_matrix for t in targets}
    if len(unique_bt) == 1:
        bt_str = f"BT.{first.bt_matrix} (source: {first.bt_source})"
    else:
        bt_str = f"Per-file (e.g. BT.{first.bt_matrix} via {first.bt_source})"

    # Video reference summary
    matched_vids: list[ass2pgs.VideoInfo] = []
    seen_paths: set[Path] = set()
    for t in targets:
        if t.vid_info is not None and t.vid_info.path not in seen_paths:
            seen_paths.add(t.vid_info.path)
            matched_vids.append(t.vid_info)
    if len(matched_vids) == 1:
        v = matched_vids[0]
        vw, vh = v.display_dims
        vid_str = f"{v.path.name} ({vw}x{vh}, {v.fps_str} fps, BT.{v.bt_matrix})"
    elif len(matched_vids) > 1:
        vid_str = f"{len(matched_vids)} companion video(s) auto-matched"
    elif config.video_hint is not None:
        vid_str = f"No matching video found in {config.video_hint}"
    else:
        vid_str = "None detected"

    return {
        "files": f"{len(active)} selected file(s)",
        "output": out_str,
        "resolution": res_str,
        "fps": fps_str,
        "color_matrix": bt_str,
        "video_ref": vid_str,
        "video_purpose": (
            "Fallback Res/FPS if absent in .ass, BT color matrix (601/709/2020), "
            "& MKV embedded font extraction. Inbuilt .ass Res/FPS always take priority."
        ),
        "preset": (
            f"{preset.label} — karaoke: {'skipped' if preset.skip_karaoke else 'kept'} · "
            f"fades: {'stripped' if preset.strip_fades else 'kept'} · "
            f"max colors: {preset.max_colors} · dither: {preset.liq_dither}"
        ),
        "fonts": (
            f"{config.extra_fonts} (+ local fonts/ & MKV attachments)"
            if config.extra_fonts
            else "Auto (local fonts/ folders + MKV embedded attachments)"
        ),
        "runtime": f"SUPer threads: {'auto' if config.threads == 0 else config.threads} · Max width: {config.max_width}px",
    }


def run_single_job(
    item: BatchJobItem,
    config: ConversionConfig,
    mkv_font_cache: dict[Path, Path],
    shared_temp_root: Path,
    progress_cb: Optional[Callable[[float, str, str], None]] = None,
    log_cb: Optional[Callable[[str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> tuple[Optional[Path], str, Optional[float], float, str]:
    """Convert one `BatchJobItem` using `ass2pgs.convert_single_ass` without mutating caller state.

    Returns `(out_sup, final_status, size_mb, elapsed, info_label)`.
    """
    ass_path = item.ass_path.resolve()
    if cancel_event is not None and cancel_event.is_set():
        raise ass2pgs.ConversionCancelledError(f"Cancelled: {ass_path.name}")

    ass2bdnxml_bin = find_ass2bdnxml(config.ass2bdnxml_override)
    ass2bdnxml_bin = ass2pgs.ensure_ass2bdnxml_binary(ass2bdnxml_bin or config.ass2bdnxml_override)

    super_python = str(get_python_executable())
    ffprobe_resolved = find_ffprobe(config.ffprobe_override or None)
    preset = ass2pgs.PRESETS.get(config.preset_name, ass2pgs.PRESETS["compact"])
    out_dir = resolve_output_dir(ass_path, config)

    state = ass2pgs.FileJobState(
        ass_path=ass_path,
        info_label=item.info_label,
    )

    def _refresh() -> None:
        if progress_cb is not None:
            progress_cb(state.progress, state.status, state.info_label)

    def _log(msg: str) -> None:
        if log_cb is not None:
            log_cb(msg)

    out_sup = ass2pgs.convert_single_ass(
        job=state,
        output_dir=out_dir,
        ass2bdnxml_bin=ass2bdnxml_bin,
        super_python=super_python,
        preset=preset,
        skip_karaoke=preset.skip_karaoke,
        res_override=config.res_override,
        fps_override=config.fps_override,
        video_hint=config.video_hint,
        extra_font_dir=config.extra_fonts,
        max_width=config.max_width,
        threads=config.threads,
        mkv_font_cache=mkv_font_cache,
        shared_temp_root=shared_temp_root,
        refresh_cb=_refresh,
        cancel_event=cancel_event,
        log_cb=_log,
        ffprobe_bin=str(ffprobe_resolved) if ffprobe_resolved else (config.ffprobe_override or None),
    )
    return out_sup, state.status, state.size_mb, state.elapsed, state.info_label
