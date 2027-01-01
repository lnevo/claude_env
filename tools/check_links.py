#!/usr/bin/env python3
"""Fails on a relative link in a tracked Markdown file that leads to no file."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r"\]\((?!\w+:|#)([^)#\s]+)")
CODE = re.compile(r"^```.*?^```|`[^`\n]*`", re.S | re.M)


def broken(path: Path) -> list[str]:
    return [target for target in LINK.findall(CODE.sub("", path.read_text())) if not (path.parent / target).exists()]


def main() -> int:
    listed = subprocess.run(["git", "ls-files", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    found = [
        f"{name}: {link}" for name in listed.splitlines() if (ROOT / name).is_file() for link in broken(ROOT / name)
    ]
    print("\n".join(f"broken link in {line}" for line in found), end="\n" if found else "")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
