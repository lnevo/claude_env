"""The git listings the checks read: tracked files, ignored files, changed files. One helper, one error.

Every listing is read NUL-separated (-z), so a name git would quote stays the file's name.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

GIT_TIMEOUT = 60


class GitError(Exception):
    """git could not run, or it failed; the message has the command, the folder and git's stderr."""


def git_paths(root: Path, *args: str) -> list[str]:
    """The NUL-separated entries `git -C root <args>` prints. The caller passes -z where the command takes it
    (`ls-files -z`, `diff -z`); GitError when git cannot run or exits non-zero."""
    cmd = ["git", "-C", str(root), *args]
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as err:
        raise GitError(f"git {' '.join(args)} could not run in {root}: {err}") from err
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", "replace").strip() or f"exit {done.returncode}"
        raise GitError(f"git {' '.join(args)} failed in {root}: {detail}")
    return [e for e in os.fsdecode(done.stdout).split("\0") if e]


def tracked_files(root: Path, *pathspecs: str) -> list[str]:
    """The files git tracks under `root` (the index, so a staged new file counts), optionally limited to
    `pathspecs`."""
    return git_paths(root, "ls-files", "-z", "--", *pathspecs)


def changed_files(root: Path, base: str = "origin/main") -> list[str]:
    """Paths changed on this branch against its merge base with `base`, plus staged, unstaged and untracked ones.

    GitError when git cannot say (no merge base with `base`: a shallow clone, or no such branch)."""
    merge_base = git_paths(root, "merge-base", base, "HEAD")
    bases = merge_base[0].split() if merge_base else []
    if len(bases) != 1:
        raise GitError(f"no single merge base with {base}: git merge-base printed {merge_base!r}")
    committed = git_paths(root, "diff", "-z", "--name-only", "--no-renames", bases[0], "HEAD")
    working = git_paths(root, "diff", "-z", "--name-only", "--no-renames", "HEAD")
    staged = git_paths(root, "diff", "-z", "--cached", "--name-only", "--no-renames", "HEAD")
    untracked = git_paths(root, "ls-files", "-z", "--others", "--exclude-standard")
    return sorted(set(committed) | set(working) | set(staged) | set(untracked))
