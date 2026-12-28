# tests — Automated Verification Suite

One job: verify `ass2pgs_app/core/` logic, ASS priority rules, cancellation semantics, and **SlateFrame UI** offscreen behavior.

## Inputs
- Working (this run): temporary `.ass` fixtures created via `tmp_path`.
- Reference (every run): `../ass2pgs.py`, `../ass2pgs_app/`.

Do NOT load: user media folders inside unit tests (keep tests hermetic and fast).

## Process
1. `test_core_engine.py`: test ASS metadata priority, `SettingsStore`, `paths.py`, `deps.py`, and `runner.py`.
2. `test_gui_workspace.py`: instantiate `MainWindow`, toggle theme & UI scale, load `.ass` files, verify defaults preview, dialogs, modes, and cancellation under `QT_QPA_PLATFORM=offscreen`.

## Outputs
- Pytest pass/fail exit status.

## Check
```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -v
```
All tests pass with exit code `0`.
