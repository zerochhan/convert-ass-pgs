#!/usr/bin/env bash
set -euo pipefail

# Resolve real script directory (follows symlinks cleanly so ~/.local/bin/ass2sup works anywhere)
SOURCE="${BASH_SOURCE[0]}"
while [ -L "$SOURCE" ]; do
    DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
    SOURCE="$(readlink "$SOURCE")"
    [[ "$SOURCE" != /* ]] && SOURCE="$DIR/$SOURCE"
done
SCRIPT_DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"

VENV_DIR="$SCRIPT_DIR/.venv"
VENV_PY="$VENV_DIR/bin/python"
A2B_DIR="$SCRIPT_DIR/ass2bdnxml"
A2B_BIN="$A2B_DIR/builddir/ass2bdnxml"
BUNDLED_A2B_BIN="$SCRIPT_DIR/bin/ass2bdnxml"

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
import pathlib, sys
assert (3, 12) <= sys.version_info[:2] < (3, 15)
assert pathlib.Path(sys.prefix).resolve() == pathlib.Path(sys.argv[1]).resolve()
for mod in ('rich', 'SUPer', 'brule', 'piliq', 'scenaristream', 'PIL', 'numpy', 'cv2', 'ass2pgs'):
    __import__(mod)
" "$VENV_DIR" >/dev/null 2>&1
}

has_ass2bdnxml() {
    if [ -x "$A2B_BIN" ] && "$A2B_BIN" --version >/dev/null 2>&1; then
        return 0
    fi
    if [ -x "$BUNDLED_A2B_BIN" ] && "$BUNDLED_A2B_BIN" --version >/dev/null 2>&1; then
        return 0
    fi
    if command -v ass2bdnxml >/dev/null 2>&1 && ass2bdnxml --version >/dev/null 2>&1; then
        return 0
    fi
    return 1
}

# 1. Auto-build ass2bdnxml if missing or broken after a system library upgrade
if ! has_ass2bdnxml; then
    echo "[setup] Building ass2bdnxml against system libass/libpng/libimagequant..."
    if [ -d "$A2B_DIR/builddir" ]; then
        meson setup --reconfigure "$A2B_DIR/builddir" "$A2B_DIR"
    else
        meson setup "$A2B_DIR/builddir" "$A2B_DIR"
    fi
    ninja -C "$A2B_DIR/builddir"
fi

# 2. Auto-bootstrap or repair Python virtual environment via install.py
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

# 3. Run ass2pgs.py in the caller's current working directory (enables automatic CWD .ass detection)
export PYTHONPATH="$SCRIPT_DIR${PYTHONPATH:+:$PYTHONPATH}"
exec "$VENV_PY" "$SCRIPT_DIR/ass2pgs.py" "$@"
