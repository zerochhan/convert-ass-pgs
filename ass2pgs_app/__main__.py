"""Module entry point: `python -m ass2pgs_app`."""

from __future__ import annotations

import multiprocessing
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    multiprocessing.freeze_support()

    if getattr(sys, "frozen", False):
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w", encoding="utf-8", errors="replace")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w", encoding="utf-8", errors="replace")

    if len(sys.argv) >= 2 and sys.argv[1] == "--_super-cli":
        if not getattr(sys, "frozen", False):
            _super_dir = Path(__file__).resolve().parent.parent / "ass2bdnxml" / "SUPer"
            if _super_dir.is_dir() and str(_super_dir) not in sys.path:
                sys.path.insert(0, str(_super_dir))
        import supercli

        sys.exit(supercli.main(sys.argv[2:]))

    from ass2pgs_app.ui.main_window import run_app

    sys.exit(run_app())
