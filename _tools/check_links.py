#!/usr/bin/env python3
"""Verify relative markdown links and backticked local paths in ICM docs."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
BACKTICK_PATH_RE = re.compile(r"`([A-Za-z0-9_.\-/]+(?:\.(?:md|py|sh|bat|ini|toml|txt|c|h)|/))`")
IGNORED_PREFIXES = ("http://", "https://", "mailto:", "#", "file://")
IGNORED_EXACT = {
    "output/",
    "fonts/",
    "bin/",
    "PGS/",
    "build/",
    "dist/",
    ".venv/",
    "ass2bdnxml/builddir/",
    "ass2bdnxml/SUPer/build/",
    "references/",
    "settings.json",
    "__pycache__/",
}


def find_contract_docs() -> list[Path]:
    docs: list[Path] = []
    for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "CONTEXT.md", "README.md"):
        p = ROOT / name
        if p.is_file():
            docs.append(p)
    for sub in ("docs", "ass2pgs_app", "tests"):
        base = ROOT / sub
        if base.is_dir():
            docs.extend(sorted(base.rglob("*.md")))
    return docs


def check_file(md_path: Path) -> list[str]:
    errors: list[str] = []
    text = md_path.read_text(encoding="utf-8")
    # Strip fenced code blocks before scanning
    cleaned = re.sub(r"```.*?```", "", text, flags=re.DOTALL)

    for m in MD_LINK_RE.finditer(cleaned):
        raw = m.group(1).strip().split("#", 1)[0]
        if not raw or raw.startswith(IGNORED_PREFIXES):
            continue
        target = (md_path.parent / raw).resolve()
        if not target.exists():
            errors.append(f"{md_path.relative_to(ROOT)}: broken link -> {raw}")

    if md_path.name in ("AGENTS.md", "CONTEXT.md"):
        for m in BACKTICK_PATH_RE.finditer(cleaned):
            raw = m.group(1).strip()
            if raw in IGNORED_EXACT or "*" in raw or "<" in raw or raw.startswith("~") or raw.startswith("/"):
                continue
            if "/" not in raw and not raw.endswith(".md"):
                continue
            # Check relative to doc parent first, then repo root
            if (md_path.parent / raw).exists() or (ROOT / raw).exists():
                continue
            errors.append(f"{md_path.relative_to(ROOT)}: missing path -> `{raw}`")

    return errors


def main() -> int:
    docs = find_contract_docs()
    all_errors: list[str] = []
    for doc in docs:
        all_errors.extend(check_file(doc))

    if all_errors:
        print("ICM link check FAILED:")
        for err in all_errors:
            print(f"  - {err}")
        return 1
    print(f"ICM link check passed ({len(docs)} file(s) scanned).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
