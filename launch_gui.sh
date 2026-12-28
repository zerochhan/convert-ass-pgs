#!/usr/bin/env bash
set -euo pipefail

SOURCE="${BASH_SOURCE[0]}"
while [ -L "$SOURCE" ]; do
    DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
    SOURCE="$(readlink "$SOURCE")"
    [[ "$SOURCE" != /* ]] && SOURCE="$DIR/$SOURCE"
done
SCRIPT_DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"

VENV_DIR="$SCRIPT_DIR/.venv"
VENV_PY="$VENV_DIR/bin/python"

pick_supported_python() {
    local cand
    for cand in python3.12 python3.13 python3.14 python3; do
        if command -v "$cand" >/dev/null 2>&1; then
            if "$cand" -c "import sys; raise SystemExit(0 if (3, 12) <= sys.version_info[:2] < (3, 15) else 1)" >/dev/null 2>&1; then
                command -v "$cand"
                return 0
            fi
        fi
    done
    return 1
}

check_venv_health() {
    if [ ! -x "$VENV_PY" ]; then
        return 1
    fi
    PYTHONPATH="$SCRIPT_DIR${PYTHONPATH:+:$PYTHONPATH}" "$VENV_PY" -c "
import importlib.util, pathlib, sys
assert (3, 12) <= sys.version_info[:2] < (3, 15)
assert pathlib.Path(sys.prefix).resolve() == pathlib.Path(sys.argv[1]).resolve()
qt = 'PySide6' if importlib.util.find_spec('PySide6') else 'PyQt6'
for mod in (qt, 'SUPer', 'brule', 'piliq', 'scenaristream', 'PIL', 'numpy', 'cv2', 'ass2pgs', 'ass2pgs_app'):
    __import__(mod)
" "$VENV_DIR" >/dev/null 2>&1
}

if ! check_venv_health; then
    echo "[setup] .venv missing or unhealthy; running install.py --repair..."
    if ! PY_BIN="$(pick_supported_python)"; then
        echo "[error] No supported Python interpreter (3.12-3.14, >=3.12,<3.15) found on PATH." >&2
        exit 1
    fi
    "$PY_BIN" "$SCRIPT_DIR/install.py" --repair
    if ! check_venv_health; then
        echo "[error] .venv is still unhealthy after install.py --repair." >&2
        exit 1
    fi
fi

export PYTHONPATH="$SCRIPT_DIR${PYTHONPATH:+:$PYTHONPATH}"
exec "$VENV_PY" -m ass2pgs_app "$@"
