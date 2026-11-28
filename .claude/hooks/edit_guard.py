#!/usr/bin/env python3
"""PreToolUse hook for Edit|Write|MultiEdit|NotebookEdit: block edits in the main checkout (AGENTS.md).

The main checkout stays on main for pulls; another session's half-done edit there ends up in someone else's commit,
so agents edit in their own worktree. It finds the nearest `.git` above the path without following symlinks, so a
worktree's mirror links belong to the worktree. An edit passes in a worktree (where `.git` is a file), outside any
repo, in a repo that does not use agent worktrees (main_guard.main_checkout), and on a gitignored file (local
settings) in the main checkout. Every other edit in the main checkout is blocked with the `make wt` hint.

This is a guardrail against mistakes, not a security boundary: it reads the tool's file path only, so a shell
command that writes the file is not seen. It fails open: an error inside the guard lets the edit through, so a
broken guard never stops the repair of the guards themselves (main_guard.py fails closed).
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:        # loaded by path from the tests
    sys.path.insert(0, HERE)
from block_log import log_block  # noqa: E402

RULE = "edit in the main checkout"


def load_guard():
    """main_guard.py from this folder (its main_checkout and NEW_WORKTREE)."""
    import main_guard
    return main_guard


def lexical_top(path):
    """The checkout holding `path` as written, without following symlinks."""
    folder = os.path.dirname(path)
    while folder and folder != os.path.dirname(folder):
        if os.path.lexists(os.path.join(folder, ".git")):
            return folder
        folder = os.path.dirname(folder)
    return None


def problem(data):
    """The block message for one hook payload, or None."""
    tool_input = data.get("tool_input", {})
    path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    if not path:
        return None
    path = os.path.normpath(os.path.join(data.get("cwd") or os.getcwd(), os.path.expanduser(path)))
    top = lexical_top(path)
    if not top or not os.path.isdir(os.path.join(top, ".git")):
        return None  # outside a repo, or in a worktree (whose .git is a file)
    guard = load_guard()
    if not guard.main_checkout(top):
        return None
    rel = os.path.relpath(path, top)
    ignored = subprocess.run(["git", "-C", top, "check-ignore", "-q", "--no-index", rel],
                             capture_output=True).returncode == 0
    if ignored:
        return None
    return (f"Blocked ({RULE}): {path} is in the main checkout, which stays on main. Edit in your own worktree: "
            f"{guard.NEW_WORKTREE}, then work on the same path under .claude/worktrees/<topic>/ (AGENTS.md).")


def main():
    try:
        data = json.load(sys.stdin)
        found = problem(data)
    except Exception as err:  # noqa: BLE001 - fails open, as the module text says
        print(f"edit_guard: the guard failed ({type(err).__name__}: {err}); the edit passes.", file=sys.stderr)
        return 0
    if not found:
        return 0
    print(found, file=sys.stderr)
    log_block(data, "edit_guard", lambda: RULE)
    return 2


if __name__ == "__main__":
    sys.exit(main())
