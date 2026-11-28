#!/usr/bin/env python3
"""Fail if git tracks something that should stay out of it: a private file, an ignored file or a symlink.

    python3 tools/audit/check_tracked_policy.py      exit 0 when clean, 1 with one FAIL line per problem

The private-file rule is make ready's (tools/agent/ready_rules.py private_reason: .env files, keys, credentials,
local settings, anything under a private/ folder), so a commit by hand meets the same rule as one by `make ready`.
A move can carry a file past a path-based ignore rule, so the names are checked wherever the file now sits, and
the ignore rules are checked too. It reads the index, so it also runs as the pre-commit hook
(.githooks/pre-commit) and stops a commit that would add such a file.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools/audit"), str(ROOT / "tools/agent")]
from gitfiles import GitError, git_paths, tracked_files  # noqa: E402
from ready_rules import private_reason  # noqa: E402

SYMLINK_MODE = "120000"


def problems(root: Path) -> list[str]:
    """Every tracked path under `root` that breaks the policy, as 'kind: path' lines. GitError when git fails."""
    found = [f"tracked but ignored: {p}" for p in git_paths(root, "ls-files", "-z", "-ci", "--exclude-standard")]
    for entry in git_paths(root, "ls-files", "-z", "-s"):
        meta, path = entry.split("\t", 1)
        if meta.split()[0] == SYMLINK_MODE:
            found.append(f"tracked symlink: {path}")
    for path in tracked_files(root):
        why = private_reason(path)
        if why:
            found.append(f"private file: {path} ({why})")
    return found


def main(root: Path = ROOT) -> int:
    try:
        found = problems(root)
    except GitError as err:
        print(f"FAIL {err}")
        return 1
    for line in found:
        print(f"FAIL {line}")
    if found:
        print("Untrack each with `git rm --cached <path>` and keep it in private/ or a gitignored file.")
    else:
        print("OK: nothing tracked that should not be")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
