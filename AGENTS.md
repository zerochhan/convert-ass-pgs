# ASS2PGS — Cross-Platform ASS to HDMV PGS Converter

Desktop GUI (`SlateFrame UI`, PySide6/PyQt6) and CLI (`ass2pgs.py`) converting `.ass` subtitles to compressed HDMV PGS (`.sup`) files on Windows, Linux, and macOS while preserving styles, fonts, and `\p1+` vector graphics.

## Routing Table

| Path | Role | Read when |
|---|---|---|
| `CONTEXT.md` | Root L1 architecture & pipeline contract | Onboarding or changing overall flow |
| `docs/slateframe-ui.md` | L3 factory spec for **SlateFrame UI** tokens, layout & HiDPI rules | Editing themes, colors, spacing, or widgets |
| `ass2pgs_app/core/CONTEXT.md` | L2 contract for Qt-free core (`paths`, `settings`, `deps`, `runner`) | Changing config, binary discovery, deps, or job execution |
| `ass2pgs_app/ui/CONTEXT.md` | L2 contract for **SlateFrame UI** views, dialogs, widgets & worker | Changing GUI layout, interactions, or theming |
| `ass2pgs.py` | Shared ASS preprocessor, metadata priority resolver, conversion engine & CLI | Changing subtitle parsing, priority rules, `ass2bdnxml`/`SUPer` invocation |
| `tests/CONTEXT.md` | L2 contract for automated unit & offscreen Qt tests | Adding or running tests |
| `_tools/check_links.py` | Verifies markdown links & backticked local paths resolve | Checking ICM integrity |
| `ass2pgs_app/plugin.py` | `video_suite.plugins` embeddable launcher entry point | Embedding inside a host suite |
| `ass2sup_batch.sh` | Self-healing POSIX launcher (symlinked to `~/.local/bin/ass2sup`) | Updating CLI launcher behavior |
| `install.py` | Cross-platform first-time setup wizard (Windows/Linux/macOS) | Updating dependencies or install flow |
| `ass2bdnxml/` | Native C `libass` renderer & bundled `SUPer` PGS encoder | Debugging rasterization or PGS encoding |

## Tool Pointers

- `CLAUDE.md` -> `@AGENTS.md`
- `GEMINI.md` -> `@./AGENTS.md`

## Run & Verify

- Install / setup: `python install.py`
- Launch GUI: `python -m ass2pgs_app` (or `./launch_gui.sh` / `launch_gui.bat`)
- Launch CLI: `python ass2pgs.py` (or `ass2sup`)
- Run tests (POSIX): `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -v`
- Smoke-check GUI (POSIX): `QT_QPA_PLATFORM=offscreen .venv/bin/python -m ass2pgs_app --check`
- Check ICM links: `.venv/bin/python _tools/check_links.py` (Windows: `.venv\Scripts\python.exe`)
