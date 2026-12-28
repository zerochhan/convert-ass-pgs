# ASS2PGS Workspace Contract

One job: convert `.ass` subtitle files (batch or single) into compact, spec-compliant HDMV PGS (`.sup`) streams through either the cross-platform **SlateFrame UI** desktop app (`ass2pgs_app`) or the terminal CLI (`ass2pgs.py`).

## Architecture (Factory vs. Product)

- **Factory (stable across runs)**
  - `docs/slateframe-ui.md` — canonical **SlateFrame UI** design tokens, layout & scaling spec
  - `ass2pgs.py` — ASS metadata parser, priority engine, `ass2bdnxml` + `SUPer` orchestrator
  - `ass2pgs_app/core/` — Qt-free paths, persistent settings, dependency checks, batch runner
  - `ass2pgs_app/ui/` — **SlateFrame UI** desktop shell, dialogs, widgets, theme engine
  - `ass2bdnxml/` — C `libass` rasterizer & Python/Cython `SUPer` HDMV PGS encoder
- **Product (generated per run)**
  - `<input_dir>/PGS/*.sup` (default output) or user-selected output directory
  - User config at OS config dir (`~/.config/ass2pgs/settings.json`, `%APPDATA%/ass2pgs/settings.json`, or `~/Library/Application Support/ass2pgs/settings.json`)

## Pipeline Stages

1. **Discover & Resolve** — Collect `.ass` files, inspect inbuilt headers (`LayoutRes`, `PlayRes`, FPS keys, `YCbCr Matrix`), probe optional companion/reference video (`ffprobe`), apply strict priority:
   - Resolution: `manual > ASS LayoutRes > ASS PlayRes > reference video > 1920x1080`
   - Frame Rate: `manual > ASS inbuilt FPS > reference video > 25`
   - Color Matrix: `reference video > ASS YCbCr Matrix > BT.709`
2. **Preprocess & Fonts** — Apply preset (`compact` or `quality`), gather local `fonts/` and optional `.mkv` embedded font attachments.
3. **Rasterize (`ass2bdnxml`)** — Render `.ass` text, styles, and `\p1+` vector graphics to BDN XML + RGBA PNGs.
4. **Encode (`SUPer`)** — Quantize (libimagequant / pngquant / fallback) and RLE-encode into HDMV PGS `.sup` inside an isolated temp directory, then atomically move to the destination.

## Reference Video Purpose

A companion/reference video is optional and serves strictly three roles:
1. Fallback Resolution & FPS when absent in the `.ass` file.
2. BT color matrix detection (`BT.601`, `BT.709`, `BT.2020`).
3. Automatic `.mkv` embedded font extraction.

Inbuilt `.ass` resolution and FPS always take priority over the reference video unless manually overridden.

## Check

Run from repo root:
```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -v
QT_QPA_PLATFORM=offscreen .venv/bin/python -m ass2pgs_app --check
.venv/bin/python _tools/check_links.py
```
All three must exit `0`.
