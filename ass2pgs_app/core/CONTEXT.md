# ass2pgs_app/core — Qt-Free Application Core

One job: provide cross-platform paths, persistent settings, dependency diagnostics, and cooperative-cancel batch conversion orchestration without importing Qt.

## Inputs
- Working (this run): `.ass` file paths, optional reference video path, user `ConversionConfig`.
- Reference (every run): `../../ass2pgs.py` (metadata priority resolver, ASS preprocessor, `convert_single_ass`).

Do NOT load: any `PySide6`/`PyQt6` widget module inside `ass2pgs_app/core/`.

## Process
1. Resolve OS-specific config paths and binaries (`paths.py`).
2. Persist user theme, UI scale, preset, threads, overrides, and recent folders atomically (`settings.py`).
3. Audit required and optional runtime dependencies across Windows/Linux/macOS (`deps.py`).
4. Execute queued jobs sequentially with streaming progress/logs and cooperative cancellation (`runner.py`).

## Outputs
- Plain Python dataclasses (`DependencyStatus`, `ConversionConfig`, `BatchJobItem`) and `SettingsStore`.
- Output `.sup` files written to `<input_dir>/PGS/` by default or the chosen output directory.

## Check
```bash
.venv/bin/python -m pytest tests/test_core_engine.py -v
```
All tests pass with exit code `0`.
