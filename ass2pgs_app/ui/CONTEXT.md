# ass2pgs_app/ui — SlateFrame UI Desktop Interface

One job: implement the cross-platform Qt 6 Fusion desktop app (**SlateFrame UI**, renamed from the classic `subsync` dense style) on top of `ass2pgs_app/core/`.

## Inputs
- Working (this run): `BatchJobItem` list, `ConversionConfig`, user events.
- Reference (every run): `../../docs/slateframe-ui.md`, `../core/CONTEXT.md`.

Do NOT load: hardcoded hex colors inside view widgets (always read tokens from `theme/styles.py` or `self.palette()`).

## Process
1. Import Qt 6 classes strictly through `qt_compat.py` (`PySide6` primary, `PyQt6` fallback).
2. Apply **SlateFrame UI** palette, QSS, and proportional UI scale (`90%–125%`) via `theme/styles.py`.
3. Render 3 modes inside `#WorkspacePane`: `Convert`, `Queue & Log`, and `System & Setup`.
4. Show `ConfirmConversionDialog` before starting (unless disabled in Options) with exact resolved defaults and explicit reference-video purpose.
5. Run conversions inside `ConversionWorker(QThread)` with cooperative cancellation and live progress/log streaming.

## Outputs
- Interactive `Ass2PgsWorkspaceWidget`, standalone `MainWindow`, and `Ass2PgsToolPlugin`.

## Check
```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/test_gui_workspace.py -v
QT_QPA_PLATFORM=offscreen .venv/bin/python -m ass2pgs_app --check
```
Both exit `0` cleanly.
