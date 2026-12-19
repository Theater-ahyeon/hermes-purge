#!/usr/bin/env python3
"""Fail if source/docs/tests contain a machine-specific absolute path.

Allowed: placeholders like ``C:\\Users\\<user>`` and relative paths.
Forbidden: concrete Windows user profiles, workspace roots, POSIX home paths.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules"}
SKIP_PREFIXES = ("pytest-cache-files-",)
PATTERNS = [
    re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+[A-Za-z0-9._-]+", re.I),
    re.compile(r"[A-Za-z]:[\\/]+AI[\\/]+Workspaces", re.I),
    re.compile(r"(?<![\w<])/(?:home|Users)/[A-Za-z0-9._-]+/"),
]
TEXT_SUFFIXES = {".py", ".md", ".yml", ".yaml", ".toml", ".json", ".txt", ".ps1", ".sh"}


def main() -> int:
    problems = []
    scanned = 0
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        try:
            rel_parts = path.relative_to(ROOT).parts
        except ValueError:
            continue
        if any(part in SKIP_DIRS or part.startswith(SKIP_PREFIXES) for part in rel_parts):
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        scanned += 1
        for lineno, line in enumerate(text.splitlines(), start=1):
            for pat in PATTERNS:
                m = pat.search(line)
                if m:
                    problems.append(f"{path.relative_to(ROOT)}:{lineno}: {m.group(0)}")
                    break
    if problems:
        for p in problems:
            print(f"check_no_hardcoded_paths: ERROR: {p}", file=sys.stderr)
        return 1
    print(f"check_no_hardcoded_paths: OK ({scanned} files scanned)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
