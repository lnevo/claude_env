#!/usr/bin/env python3
"""Merge origin/main into the current branch of an agent worktree, leaving any conflict for the agent to resolve.

    make sync-main                  fetch origin and merge origin/main; a clean merge commits
    make sync-main CONTINUE=1       stage the resolved files by name and commit the merge (--continue)
    make sync-main ABORT=1          give up the merge in progress (--abort)

Run in an agent worktree (under the main checkout's .claude/worktrees/), on any branch but main. The main checkout,
main itself and a detached HEAD are refused; a plain run also needs no merge in progress. Uncommitted edits stay in
the worktree: git merges around them, and refuses on its own (exit 2) when the merge would overwrite a changed file.

The merge is local, so the merge drivers in .gitattributes run (never update-branch or the web editor). On a
conflict the merge stays in place: each conflicted file is printed with the line ranges of its conflict hunks, or
git's reason when it has none (a file deleted on one side), and the run exits 1. Edit the files, then run
--continue: it refuses while a file still holds a `<<<<<<<` or `>>>>>>>` line, stages each conflicted file by name
(`git add`, or `git rm --cached` for one resolved by deleting it) and commits with git's merge message. Files
outside the conflict stay unstaged. It never pushes; `make ready` pushes after.

Exit codes: 0 done (merged, already up to date, continued or aborted), 1 conflicts left, 2 refused or failed.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ready import WORKTREES, ReadyError, git, git_paths, lines  # noqa: E402

UPSTREAM = "origin/main"
START = re.compile(r"<{7}(?: |$)")
END = re.compile(r">{7}(?: |$)")
UNMERGED = {"DD": "deleted on both sides", "AU": "added here", "UD": "deleted on main", "UA": "added on main",
            "DU": "deleted here", "AA": "added on both sides", "UU": "changed on both sides"}


class SyncError(ReadyError):
    """A refusal or a failed git call; the message says which."""


@dataclass(frozen=True)
class Conflict:
    path: str
    reason: str                         # git's two-letter status in words
    hunks: tuple[tuple[int, int], ...]  # 1-based first and last line of each conflict hunk


def check_place(repo: Path) -> tuple[Path, str]:
    """The worktree top and its branch, once `repo` is inside an agent worktree on a branch other than main."""
    git_dir = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-dir"))
    common = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    if git_dir == common:
        raise SyncError("this is the main checkout; run make sync-main in your agent worktree")
    top = Path(git(repo, "rev-parse", "--show-toplevel")).resolve()
    if top.parent != (common.parent / WORKTREES).resolve():
        raise SyncError(f"{top} is not an agent worktree under {common.parent / WORKTREES}")
    branch = git(top, "branch", "--show-current")
    if not branch:
        raise SyncError("HEAD is detached; check out your lane's branch first")
    if branch == "main":
        raise SyncError("the branch is main; make sync-main merges into a lane's branch only")
    return top, branch


def merging(top: Path) -> bool:
    return subprocess.run(["git", "rev-parse", "-q", "--verify", "MERGE_HEAD"], cwd=top,
                          capture_output=True).returncode == 0


def hunks(text: str) -> tuple[tuple[int, int], ...]:
    """The 1-based line ranges from each `<<<<<<<` line to its `>>>>>>>` line."""
    found, start = [], 0
    for number, line in enumerate(text.splitlines(), 1):
        if START.match(line) and not start:
            start = number
        elif END.match(line) and start:
            found.append((start, number))
            start = 0
    return tuple(found)


def has_markers(path: Path) -> bool:
    try:
        text = path.read_text(errors="replace")
    except (FileNotFoundError, IsADirectoryError):
        return False
    return any(START.match(line) or END.match(line) for line in text.splitlines())


def conflicts(top: Path) -> list[Conflict]:
    """The unmerged paths, from `git status --porcelain=v1 -z`."""
    found = []
    for entry in git_paths(top, "status", "--porcelain=v1", "--untracked-files=no"):
        code, path = entry[:2], entry[3:]
        if code not in UNMERGED or entry[2:3] != " ":
            continue
        file = top / path
        text = file.read_text(errors="replace") if file.is_file() else ""
        found.append(Conflict(path, UNMERGED[code], hunks(text)))
    return found


def describe(conflict: Conflict) -> str:
    if not conflict.hunks:
        return f"  {conflict.path}: {conflict.reason}, no conflict markers"
    ranges = ", ".join(f"{a}-{b}" for a, b in conflict.hunks)
    return f"  {conflict.path}: {conflict.reason}, {len(conflict.hunks)} hunk(s) at lines {ranges}"


def sync(top: Path, branch: str, say: Callable[[str], None]) -> int:
    if merging(top):
        raise SyncError("a merge is in progress; run make sync-main CONTINUE=1 or ABORT=1")
    git(top, "fetch", "-q", "origin")
    done = subprocess.run(["git", "merge", "--no-edit", UPSTREAM], cwd=top, capture_output=True, text=True)
    if done.returncode == 0:
        if "Already up to date" in done.stdout:
            say(f"{branch} already has {UPSTREAM}; nothing to merge")
        else:
            say(f"merged {UPSTREAM} into {branch}: {git(top, 'rev-parse', 'HEAD')}")
        return 0
    if merging(top) and conflicts(top):
        found = conflicts(top)
        say(f"merge of {UPSTREAM} stopped on {len(found)} conflicted file(s):")
        for conflict in found:
            say(describe(conflict))
        say("edit them, then run make sync-main CONTINUE=1 (or ABORT=1 to give up the merge)")
        return 1
    if merging(top):
        subprocess.run(["git", "merge", "--abort"], cwd=top, capture_output=True)
    raise SyncError(f"git merge {UPSTREAM} failed:\n{(done.stdout + done.stderr).strip()}")


def resume(top: Path, branch: str, say: Callable[[str], None]) -> int:
    if not merging(top):
        raise SyncError("no merge in progress; run make sync-main to start one")
    found = conflicts(top)
    left = [c for c in found if has_markers(top / c.path)]
    if left:
        say("conflict markers are still in:")
        for conflict in left:
            say(describe(conflict))
        return 1
    for conflict in found:
        if (top / conflict.path).exists():
            git(top, "add", "--", conflict.path)
        else:
            git(top, "rm", "-q", "--cached", "--", conflict.path)
        say(f"staged {conflict.path}")
    git(top, "commit", "--no-edit", "-q")
    say(f"merged {UPSTREAM} into {branch}: {git(top, 'rev-parse', 'HEAD')}")
    unstaged = lines(git(top, "status", "--porcelain", "--untracked-files=no"))
    if unstaged:
        say("left unstaged (not part of the conflict): " + ", ".join(e[3:] for e in unstaged))
    return 0


def abort(top: Path, branch: str, say: Callable[[str], None]) -> int:
    if not merging(top):
        raise SyncError("no merge in progress to abort")
    git(top, "merge", "--abort")
    say(f"merge aborted; {branch} is back at {git(top, 'rev-parse', 'HEAD')}")
    return 0


def main(argv: list[str] | None = None, repo: Path | None = None, say: Callable[[str], None] = print) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    step = parser.add_mutually_exclusive_group()
    step.add_argument("--continue", dest="resume", action="store_true", help="stage the resolved files and commit")
    step.add_argument("--abort", action="store_true", help="give up the merge in progress")
    args = parser.parse_args(argv)
    try:
        top, branch = check_place(repo or Path.cwd())
        action = resume if args.resume else abort if args.abort else sync
        return action(top, branch, say)
    except ReadyError as exc:
        print(f"make sync-main: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
