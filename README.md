# ASS2PGS — Cross-Platform ASS to HDMV PGS (`.sup`) Converter

Converts `.ass` (Advanced SubStation Alpha) subtitles into HDMV PGS (`.sup`) bitmap subtitles while preserving ASS styles, custom/MKV-embedded fonts, and vector graphics (`\p1+` Bezier drawings), with native support for non-standard cropped video resolutions (such as `1920x818` and `1920x888`).

Includes both:
- **Desktop GUI (`ass2pgs_app`)** built with **SlateFrame UI** — a compact, high-contrast dark/light Qt 6 Fusion interface evolved from the classic `subsync` desktop UI, running on **Windows, Linux, and macOS**.
- **Terminal CLI (`ass2pgs.py` / `ass2sup`)** with interactive defaults confirmation and batch progress dashboard.

---

## Why ASS2PGS Works, Why It's Fast & What It Upgrades

Earlier `ass2sup` / ASS-to-PGS workflows relied on legacy Java or `.NET` tools (`BDSup2Sub`), brittle text-only converters that broke on ASS signs/vectors, or bloated raw bitmaps that struggled with cropped non-16:9 canvases. **ASS2PGS** replaces that chain with a native **C `libass` (`ass2bdnxml`) + Python/Cython `SUPer`** pipeline:

### 1. Why It Works & Upgrade Over Previous `ass2sup` Iterations
- **Zero Java / Zero `.NET` native pipeline**: Renders subtitles directly through `libass` (`ass2bdnxml`) into BDN XML + RGBA PNGs and encodes Blu-ray HDMV PGS bitmaps via `SUPer` (`piliq` + `brulegfx` + `scenaristream`), avoiding `.NET`/Java runtime dependencies and `BDSup2Sub` palette/positioning artifacts.
- **Full styled ASS, custom fonts & `\p1+` vector graphics**: Preserves ASS styling, overrides, positioning, signs, `\p1+` Bezier vector drawings, and custom/companion-`.mkv` embedded `.ttf`/`.otf` fonts (`mkvmerge`/`mkvextract` + local `./fonts` merging).
- **Patched cropped-canvas & renderer safety**: Includes forked `ass2bdnxml` and `SUPer` patches for arbitrary cropped resolutions (such as `1920x818` and `1920x888`, parsed directly via `WIDTHxHEIGHT` without 16:9 aspect-ratio squishing) plus `render.c` zero-opacity / negative-coordinate bounds guards.
- **Minimal `.sup` size on styled subs & vectors (`compact` preset, default)**: `ass2pgs.py` (`preprocess_ass`) strips karaoke effect/templater layers, inline `\k`/`\kf`/`\ko` sweeps, micro-duration particle swarms (`<=0.35s` at `>=25 events/s`), and `\fad`/`\fade` transitions **while preserving styled dialogue, signs, and `\p1+` vector drawings intact**. Paired with `-z` frame downsampling, zero-dither 64-color `libimagequant` quantization (`max_colors=64`, `liq_quality=85`, `liq_dither=0`), and `SUPer` `--prefer-normal` (`-n -k`) RLE compression (`compression=65`), typical episodes stay around **~5 MB**.
- **Full karaoke & animation support (`quality` preset — larger files expected)**: Selecting `quality` disables karaoke/fade stripping (`skip_karaoke=False`, `strip_fades=False`, `downsample_base=0`) and raises the palette budget to `max_colors=192` (`liq_quality=92`, `liq_dither=15`, `compression=80`, `extra_acq=1`) so karaoke sweeps, `\fad`/`\fade` transitions, and frame-by-frame ASS effects render faithfully. **Note:** because HDMV PGS stores raster bitmaps per frame, **karaoke and per-frame animations will significantly bloat `.sup` file size** compared to `compact`.

### 2. Why It's Fast
- **Native C rasterization & quantization**: Subtitle rendering runs in compiled C (`ass2bdnxml` / `libass`), palette quantization runs in native C (`libimagequant` via `piliq`), and PGS RLE bit-packing runs in compiled Cython (`brulegfx`).
- **Multi-core encoding**: `SUPer` distributes epoch analysis and quantization across CPU cores via its worker pool (`-t` threads, `0 = auto`).
- **Pre-render frame reduction**: In default `compact` mode, stripping frame-heavy karaoke templates, particle swarms, and fades *before* rasterization avoids rendering and quantizing thousands of redundant frames.
- **Cached media & font inspection**: `ffprobe` video metadata probing and `.mkv` embedded font extraction are cached per video path across batch jobs.

---

## Why Python + PySide6 (SlateFrame UI)?

We chose **Python 3.12–3.14 (`>=3.12,<3.15`, 3.12 recommended) with PySide6 (Qt 6, automatic PyQt6 fallback)** instead of Rust for this GUI (and bundle standalone CLI & GUI releases with PyInstaller) because:
1. It matches the exact **SlateFrame UI** lineage used in sibling tools (`subsync`, `remux-video`), including `2px` crisp geometry, Dark/Light Fusion palettes, `PassThrough` fractional HiDPI scaling, live `90%–125%` UI Scale, and `video_suite.plugins` embedding.
2. It connects directly in-process to `ass2pgs.py` and the Python/Cython `SUPer` HDMV PGS encoder — no duplicate logic or IPC serialization layer.
3. Official prebuilt `PySide6` wheels and standalone release bundles cover **Windows**, **Linux**, and **macOS** (Apple Silicon & Intel) with **zero `.NET` dependency**.

---

## Standalone Releases (No Python or `.NET` Required)

Prebuilt **CLI** (`ass2pgs`) and **GUI** (`ass2pgs-gui` / `ASS2PGS.app`) archives are published separately on GitHub Releases for **Windows**, **Linux**, and **macOS**. They bundle `ass2bdnxml`, `libimagequant`, Qt 6, and `SUPer` together so end users do not need Python, MSYS2, or `.NET` installed.

---

## Requirements (From Source)

### 1. Python Packages (`requirements.txt` & `requirements-lock.txt`)
Python **3.12–3.14** (`>=3.12,<3.15`) is required (**3.12 recommended** for prebuilt wheels, `SUPer` compatibility, and `fork` multiprocessing stability). `requirements.txt` applies `-c requirements-lock.txt` so installs remain deterministic across OS and Python updates.

| Package | Purpose | Tier |
| :--- | :--- | :--- |
| `PySide6>=6.6.0,<6.13` | Cross-platform Qt 6 desktop GUI (`PyQt6` also works as automatic fallback) | **Required** (GUI) |
| `rich>=13.0.0,<16` | Interactive CLI panels & live progress dashboard | **Required** (CLI) |
| `SUPer` (bundled) | HDMV PGS encoder (`Pillow`, `numpy`, `opencv-python`, `pyopencl`, `SSIM-PIL`, `timecode`, `siphash24`, `psutil`, `scenaristream`, `piliq`, `brulegfx`, `tqdm`) | **Required** |
| `pytest>=8.0.0,<10` | Automated unit & offscreen Qt GUI test suite (`pip install -e ".[dev]"`) | Optional (dev) |
| `pyinstaller>=6.10.0,<7` | Building standalone CLI and GUI release bundles (`[dev]` extra) | Optional (dev) |

### 2. System Dependencies (Windows / Linux / macOS)

| Dependency | Purpose | Tier |
| :--- | :--- | :--- |
| `git` | Installing `SUPer`'s GitHub dependencies (`scenaristream`, `piliq`, `brulegfx`) | **Required** (install) |
| `libass`, `libpng`, `libimagequant` | Building & running native `ass2bdnxml` renderer and fast RGBA quantization | **Required** |
| `meson`, `ninja`, C compiler, `pkg-config` | Compiling `ass2bdnxml` from source | **Required** (to build) |
| `libgl1`, `libxcb-cursor0` *(Debian/Ubuntu)* | Runtime libraries for Qt 6 / OpenCV on minimal Linux installs | Recommended (Linux) |
| `ffmpeg` / `ffprobe` | Auto-probing reference video resolution, FPS, and BT color matrix | Recommended |
| `mkvtoolnix` (`mkvmerge`, `mkvextract`) | Extracting embedded `.ttf`/`.otf` fonts from companion `.mkv` files | Optional |
| `pngquant` | External fallback quantizer | Optional |

---

## Easy First-Time Install

### One-Command Setup & Update Recovery (Recommended)
```bash
# 1. Clone the repository (with submodules)
git clone --recurse-submodules <your-repo-url>
cd convert-ass-pgs

# 2. Run the cross-platform installer (creates .venv with pinned deps, builds/checks ass2bdnxml)
python install.py      # Windows
python3 install.py     # Linux / macOS

# Check .venv health or rebuild after a system Python/package update:
python3 install.py --check-venv
python3 install.py --repair
```

Or just launch the GUI or CLI script directly — `launch_gui.sh`, `launch_gui.bat`, and `ass2sup_batch.sh` validate `.venv` Python version bounds (`3.12–3.14`), `sys.prefix`, and core imports, automatically invoking `install.py --repair` if `.venv` is missing, dangling, or stale:

```bash
# Linux & macOS
chmod +x launch_gui.sh
./launch_gui.sh

# Windows (double-click or run in cmd/PowerShell)
launch_gui.bat
```

### System Package Commands by OS

**Linux**
```bash
# Arch / CachyOS
sudo pacman -S git libass libpng libimagequant meson ninja gcc pkgconf ffmpeg mkvtoolnix-cli pngquant

# Debian / Ubuntu
sudo apt install git libass-dev libpng-dev libimagequant-dev meson ninja-build build-essential pkg-config ffmpeg mkvtoolnix pngquant libgl1 libxcb-cursor0

# Fedora
sudo dnf install git libass-devel libpng-devel libimagequant-devel meson ninja-build gcc pkgconf-pkg-config ffmpeg mkvtoolnix pngquant
```

**macOS (Homebrew)**
```bash
brew install git python@3.12 libass libpng libimagequant meson ninja pkg-config ffmpeg mkvtoolnix pngquant
```

**Windows**
```powershell
# Git + Python 3.12 + media tools
winget install Git.Git Python.Python.3.12 Gyan.FFmpeg MoritzBunkus.MKVToolNix

# Build ass2bdnxml in MSYS2 UCRT64 shell (or place a prebuilt binary in bin\ass2bdnxml.exe)
pacman -S mingw-w64-ucrt-x86_64-{gcc,meson,ninja,pkgconf,libass,libpng,libimagequant}
meson setup ass2bdnxml/builddir ass2bdnxml && ninja -C ass2bdnxml/builddir
```

---

## Usage

### Desktop GUI (**SlateFrame UI**)
```bash
./launch_gui.sh          # Linux / macOS
launch_gui.bat           # Windows
python -m ass2pgs_app    # Directly via venv Python
```

Three compact modes in the top tab bar:
1. **Convert** — Drag & drop `.ass` files or folders, choose default (`<input_dir>/PGS`) or custom output, pick preset (`compact` / `quality`), optional manual Resolution/FPS overrides, optional Reference Video (with explicit purpose explanation), and live **Selected Default Settings Preview**. Clicking **Start Conversion** opens a quick confirmation dialog (press **Enter** to start, or **Back to Edit**).
2. **Queue & Log** — Per-file progress bars, `Canvas @ FPS`, status badges, elapsed time, output size, live conversion log, copy/clear controls, and one-click **Open Output Folder**.
3. **System & Setup** — Live dependency audit (`Python`, `Qt 6`, `ass2bdnxml`, `SUPer`, `libimagequant`, `ffprobe`, `MKVToolNix`), OS-specific install commands (`Linux` / `macOS` / `Windows`), **Re-check**, and **Build ass2bdnxml**.

Header controls:
- **`◐`** toggles Dark / Light mode (persisted in OS config directory).
- **`⚙ Options`** sets theme, **UI Scale** (`90%`, `100%`, `110%`, `125%`), default preset, SUPer threads (`0 = Auto`..`10`), max canvas width, confirmation dialog toggle, and optional binary overrides.

### CLI Usage (`ass2pgs.py` / `ass2sup`)
```bash
# Interactive mode (auto-detects .ass files in CWD, shows exact defaults panel)
python ass2pgs.py

# Non-interactive batch conversion to default ./PGS folder
python ass2pgs.py -y

# Custom resolution, FPS, reference video, fonts, max width, threads, or quality preset
python ass2pgs.py "/path/to/subs" -r "1920x818, 25" -y
python ass2pgs.py "/path/to/episode.ass" -p quality -o ./output_pgs --video "/path/to/ep.mkv" -f 23.976 --fonts ./fonts --max-width 1920 -t 4 -y
```

### Presets
| Preset | Behavior |
| :--- | :--- |
| **`[1] compact`** *(default)* | Skips karaoke effects (`fx`/templater/swarms & inline `\k` sweeps), strips `\fad`/`\fade` bloat, zero-dither 64-color RLE quantization & `--prefer-normal` for compact `.sup` files (~5 MB/episode). Preserves ASS styles, fonts, signs, and `\p1+` vector drawings. |
| **`[2] quality`** | Includes karaoke and all ASS effects (smooth fades, animations, 192-color palette budget). |

---

## Output Settings Priority & Purpose of Reference Video

Inbuilt `.ass` subtitle settings always take priority over the reference video:

| Setting | Priority Order |
| :--- | :--- |
| **Resolution** | Manual override (`-r`) > Inbuilt `.ass` (`LayoutRes` / `PlayRes`) > Reference video > Default (`1920x1080`) |
| **Frame Rate** | Manual override (`-f`) > Inbuilt `.ass` (`FPS` / `FrameRate` / `Video FPS`) > Reference video > Default (`25`) |
| **Color Matrix** | Reference video > Inbuilt `.ass` (`YCbCr Matrix`) > Default (`BT.709`) |

**Purpose of keeping a companion / reference video (`.mkv`, `.mp4`, etc.):**
1. **Fallback Resolution & FPS** when those headers are absent from the `.ass` file (especially FPS, which most `.ass` files omit).
2. **BT color matrix detection** (`BT.601`, `BT.709`, or `BT.2020`) for accurate PGS palette colors.
3. **Automatic `.mkv` embedded font extraction** (`.ttf`/`.otf`) so custom subtitle typography renders faithfully.

---

## Architecture (ICM Workspace)

See [AGENTS.md](AGENTS.md) and [CONTEXT.md](CONTEXT.md) for the full modular architecture and contracts:
- `ass2pgs_app/core/` — Qt-free paths, settings store, dependency checker, batch runner
- `ass2pgs_app/ui/` — **SlateFrame UI** Qt 6 Fusion interface (`docs/slateframe-ui.md`)
- `ass2pgs.py` — Shared ASS metadata/priority engine & CLI
- `tests/` — Automated core & offscreen Qt GUI tests

Run verification checks:
```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -v
QT_QPA_PLATFORM=offscreen .venv/bin/python -m ass2pgs_app --check
.venv/bin/python _tools/check_links.py
```

---

## Licenses

- This repository and bundled `SUPer`: **GPL-3.0-or-later** (see [LICENSE](LICENSE) and `ass2bdnxml/SUPer/LICENSE`).
- Bundled `ass2bdnxml`: permissive ISC-style license (see header in `ass2bdnxml/ass2bdnxml.c`).
