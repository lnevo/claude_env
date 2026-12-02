#!/usr/bin/env python3
"""Agent worktrees: one per task under .claude/worktrees/, removed once its PR is merged.

Every session works in its own worktree, never in the main checkout, so two sessions cannot switch a branch under
each other. The main checkout stays on main.

  worktrees.py new <topic> [--agent claude] [--project P --lane L]   make .claude/worktrees/<topic> on
                                              agent/<agent>/<topic> from origin/main, and log a `worktree` event
  worktrees.py sweep [--dry-run] [--keep DIR] [--budget S] [--landed BRANCH --land-pid PID]   remove merged
                                              worktrees

`new` sets core.hooksPath (HOOKS_PATH) and the git merge drivers (MERGE_DRIVERS), checks out the submodules the
checks need (CHECK_SUBMODULES; a fetch failure is reported and the worktree is still made), links the gitignored
mirrors (MIRRORS) from the main checkout and lists them in info/exclude. The three
tuples are empty in the template; a project fills them in. Its `worktree` event (tools/agent/events.py) ties the
branch, and so its PRs, to a wiki/projects page and a lane on the status portal.

`sweep` removes a worktree and its local branch only when all of these hold:
- GitHub shows a merged PR for its branch whose head is the worktree's commit or a descendant of it (one call for
  every merged PR, not one per worktree), so no local commit is lost;
- the merge is at least GRACE (30 minutes) old, so a session can finish in a worktree it just merged; --landed
  BRANCH (make land, once main's push run is green) skips that wait for BRANCH's worktree when it is unlocked and
  its commit is on origin/main; every other rule still holds; --land-pid names that land job, whose own process
  and ticket do not keep a worktree;
- it has no uncommitted or untracked changes, and no submodule holds unpushed commits, changes or a stash;
- it is not at or above a --keep directory;
- no live process or land ticket runs from it (worktree_busy.Busy);
- its lock, if any, no longer binds: Claude Code locks each agent worktree to its session's pid; the lock binds
  while that pid runs the same process, and once the session has exited and the worktree sat untouched for
  LOCK_IDLE (an hour), it may go.
A detached worktree is never swept. Remote branches are never touched. Each worktree gets one line: `removed ...`,
`waiting ...` (a later sweep removes it with no one acting) or `kept ... (<reason>)` (it needs a look). With
--budget, no removal starts once that many seconds were spent removing; the rest waits for the next sweep.
Runs from .claude/hooks/worktree_sweep.py at session start and after `gh pr merge`.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from worktree_busy import LOCK_PID, Busy, lock_session_gone  # noqa: E402,F401  (LOCK_PID: orient reads it here)

ROOT = Path(__file__).resolve().parents[2]
TOPIC = re.compile(r"[a-z0-9]+([-_][a-z0-9]+)*")
GRACE = timedelta(minutes=30)
LOCK_IDLE = timedelta(hours=1)
HOOKS_PATH = ".githooks"
MIRRORS: tuple[str, ...] = ()  # gitignored folders linked from the main checkout, e.g. ("media",)
CHECK_SUBMODULES: tuple[str, ...] = ()  # submodules tools/check.sh needs checked out
MERGE_DRIVERS: tuple[tuple[str, str], ...] = ()  # (driver name, command), set as merge.<name>.driver
PR_LIMIT = 1000
GIT_TIMEOUT = 60


class GitCommandError(RuntimeError):
    """A git command failed, could not run or timed out; the message names it, the folder and git's stderr."""


class WorktreeError(ValueError):
    """A worktree cannot be made as asked: a bad topic, or a folder already there."""


class Waiting(str):
    """Why a worktree is kept when a later sweep removes it without anyone acting; a plain str needs a look."""


@dataclass
class Worktree:
    path: str
    head: str
    branch: str | None  # None when detached
    locked: bool = False
    lock_reason: str = ""


def git(*args: str, cwd: str | Path | None = None) -> str:
    where = cwd or ROOT
    command = f"git {' '.join(args)}"
    try:
        done = subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True, timeout=GIT_TIMEOUT)
    except subprocess.TimeoutExpired as err:
        raise GitCommandError(f"{command} took over {GIT_TIMEOUT} s in {where}") from err
    except OSError as err:
        raise GitCommandError(f"{command} could not run in {where}: {err}") from err
    if done.returncode != 0:
        raise GitCommandError(f"{command} failed in {where}: {done.stderr.strip() or f'exit {done.returncode}'}")
    return done.stdout.strip()


def git_ok(*args: str, cwd: str | Path | None = None) -> bool:
    try:
        return subprocess.run(["git", "-C", str(cwd or ROOT), *args], capture_output=True,
                              timeout=GIT_TIMEOUT).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def worktrees(cwd: str | Path | None = None) -> list[Worktree]:
    """Every worktree of the repo; the first is the main checkout."""
    found, cur = [], None
    for line in git("worktree", "list", "--porcelain", cwd=cwd).splitlines() + [""]:
        if line.startswith("worktree "):
            cur = Worktree(line[9:], "", None)
        elif cur and line.startswith("HEAD "):
            cur.head = line[5:]
        elif cur and line.startswith("branch refs/heads/"):
            cur.branch = line[len("branch refs/heads/"):]
        elif cur and line.startswith("locked"):
            cur.locked, cur.lock_reason = True, line[len("locked"):].strip()
        elif not line and cur:
            found.append(cur)
            cur = None
    return found


def idle_since(path: str) -> datetime | None:
    """The latest change time of the worktree's own git files (HEAD, index), or None when unreadable."""
    try:
        gitdir = Path(path) / ".git"
        base = Path(gitdir.read_text().split("gitdir:", 1)[1].strip()) if gitdir.is_file() else gitdir
        stamps = [f.stat().st_mtime for f in (base / "HEAD", base / "index") if f.exists()]
        return datetime.fromtimestamp(max(stamps), timezone.utc) if stamps else None
    except (OSError, IndexError):
        return None


def lock_held(tree: Worktree, now: datetime | None = None) -> bool:
    """Whether the worktree's lock still binds: always while its session runs or the lock names no pid; once the
    session is gone, until nothing in the worktree changed for LOCK_IDLE."""
    if not tree.locked:
        return False
    if not lock_session_gone(tree.lock_reason):
        return True
    last = idle_since(tree.path)
    return last is None or (now or datetime.now(timezone.utc)) - last < LOCK_IDLE


def merged_by_branch(main: str, limit: int = PR_LIMIT) -> dict[str, list[dict]] | None:
    """Every merged PR on GitHub grouped by head branch, in one call; None when GitHub can't be asked."""
    try:
        done = subprocess.run(["gh", "pr", "list", "--state", "merged", "--limit", str(limit),
                               "--json", "headRefName,headRefOid,mergedAt"],
                              cwd=main, capture_output=True, text=True, timeout=60)
        if done.returncode != 0:
            return None
        grouped: dict[str, list[dict]] = {}
        for pr in json.loads(done.stdout or "[]"):
            grouped.setdefault(pr["headRefName"], []).append(pr)
        return grouped
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None


def merged_at(tree: Worktree, main: str, prs: list[dict]) -> datetime | None:
    """When the worktree's work merged: the latest merged PR whose head is its commit or a descendant of it."""
    if not tree.branch:
        return None
    times = [datetime.fromisoformat(pr["mergedAt"].replace("Z", "+00:00")) for pr in prs
             if pr["headRefOid"] == tree.head or git_ok("merge-base", "--is-ancestor", tree.head, pr["headRefOid"],
                                                       cwd=main)]
    return max(times) if times else None


def inside(path: str, keep: list[str]) -> bool:
    """Whether a --keep directory is this worktree or lies under it."""
    path = os.path.realpath(path)
    return any(k == path or k.startswith(path + os.sep) for k in map(os.path.realpath, keep))


def is_dirty(path: str) -> bool:
    if not os.path.isdir(path):
        return False
    try:
        return bool(git("--no-optional-locks", "status", "--porcelain", cwd=path))
    except GitCommandError:
        return True  # a checkout git cannot read may hold work


def submodule_risk(path: str) -> str | None:
    """Why removing this worktree could lose work in a checked-out submodule (changes, commits on no remote
    branch, a stash), or None."""
    try:
        listed = git("submodule", "foreach", "--quiet", "--recursive", 'echo "$displaypath"', cwd=path)
    except GitCommandError:
        return "submodule listing failed"
    for rel in listed.splitlines():
        sub = os.path.join(path, rel)
        try:
            if git("--no-optional-locks", "status", "--porcelain", cwd=sub):
                return f"changes in submodule {rel}"
            if git("rev-list", "-n1", "HEAD", "--branches", "--not", "--remotes", cwd=sub):
                return f"submodule {rel} has commits on no remote branch"
        except GitCommandError as err:
            return f"submodule {rel} is not a readable checkout: {err}"
        if git_ok("rev-parse", "-q", "--verify", "refs/stash", cwd=sub):
            return f"submodule {rel} has a stash"
    return None


def plan(trees: list[Worktree], merged, keep: list[str], dirty, now: datetime | None = None,
         busy=None, risk=None, landed=None) -> tuple[list[Worktree], list[tuple[Worktree, str]]]:
    """(to remove, kept with reason) for every worktree but the main checkout (trees[0]).

    `merged(tree)` is when its work merged, or None for open work (not listed). `dirty(path)`, `risk(path)` and
    `busy(path)` are asked in that order, only for a worktree that would otherwise go. `landed(tree)` is True for the
    worktree of a PR make land just merged with main green: it skips GRACE only."""
    now = now or datetime.now(timezone.utc)
    remove, kept = [], []
    for tree in trees[1:]:
        if not tree.branch:
            kept.append((tree, "detached; the sweep never removes a detached worktree"))
            continue
        when = merged(tree)
        if when is None:
            continue
        if lock_held(tree, now):
            kept.append((tree, Waiting("locked by a running session (or one that ended under an hour ago)")))
        elif inside(tree.path, keep):
            kept.append((tree, Waiting("in use by this session; a later sweep removes it")))
        elif now - when < GRACE and not (landed and landed(tree)):
            kept.append((tree, Waiting(f"merged under {int(GRACE.total_seconds() // 60)} minutes ago")))
        elif dirty(tree.path):
            kept.append((tree, "merged, but has uncommitted or untracked changes"))
        elif risk and (why := risk(tree.path)):
            kept.append((tree, f"merged, but {why}"))
        elif busy and (held := busy(tree.path)):
            kept.append((tree, Waiting(held)))
        else:
            remove.append(tree)
    return remove, kept


def remove_one(tree: Worktree, main: str) -> str | None:
    """Remove one planned worktree and its branch; None when done, else why it was kept."""
    if tree.locked:
        try:
            git("worktree", "unlock", tree.path, cwd=main)
        except GitCommandError as err:
            return f"unlock refused: {err}"
    try:
        git("worktree", "remove", tree.path, cwd=main)
    except GitCommandError as err:
        if "submodule" not in str(err) or is_dirty(tree.path) or submodule_risk(tree.path):
            if tree.locked:
                git_ok("worktree", "lock", "--reason", tree.lock_reason, tree.path, cwd=main)
            return f"git worktree remove refused: {err}"
        git("worktree", "remove", "--force", tree.path, cwd=main)  # only a checked-out, clean submodule refused it
    git_ok("worktree", "prune", cwd=main)
    if tree.branch and git_ok("rev-parse", "--verify", "-q", f"refs/heads/{tree.branch}", cwd=main):
        if git("rev-parse", f"refs/heads/{tree.branch}", cwd=main) == tree.head:
            git_ok("branch", "-D", tree.branch, cwd=main)
    return None


def sweep(dry_run: bool = False, keep: list[str] | None = None, budget: float | None = None,
          repo: str | Path | None = None, landed: str = "", land_pid: int = 0) -> list[str]:
    """Remove merged worktrees; return one line per worktree acted on or kept for a reason. `landed` names the
    branch make land just merged with main green (no GRACE wait for its unlocked worktree on origin/main)."""
    keep = keep or []
    trees = worktrees(repo)
    main = trees[0].path
    candidates = [t for t in trees[1:] if os.path.realpath(t.path) != os.path.realpath(main)]
    if not candidates:
        return []
    if not shutil.which("gh"):
        return ["worktree sweep skipped: gh is not installed"]
    git_ok("fetch", "-q", "origin", cwd=main)  # offline: the sweep uses the refs as last fetched
    by_branch = merged_by_branch(main)
    if by_branch is None:
        return ["worktree sweep skipped: GitHub could not list the merged PRs"]
    busy = Busy.scan(land_pid)
    remove, kept = plan(trees[:1] + candidates, lambda t: merged_at(t, main, by_branch.get(t.branch or "", [])),
                        keep, is_dirty, busy=busy.why, risk=submodule_risk,
                        landed=lambda t: bool(landed) and t.branch == landed and not t.locked
                        and git_ok("merge-base", "--is-ancestor", t.head, "origin/main", cwd=main))
    lines, spent = [], 0.0
    for i, tree in enumerate(remove):
        if dry_run:
            lines.append(f"would remove {tree.path} ({tree.branch})")
            continue
        if budget is not None and spent > budget:
            lines.append(f"left {len(remove) - i} merged worktree(s) for the next sweep (time budget {budget:g}s)")
            break
        began = time.monotonic()
        try:
            why = remove_one(tree, main)
        except GitCommandError as err:
            why = str(err)
        spent += time.monotonic() - began
        lines.append(f"kept {tree.path} ({tree.branch}): {why}" if why else f"removed {tree.path} ({tree.branch}, PR merged)")
    lines += [f"{'waiting' if isinstance(why, Waiting) else 'kept'} {t.path} ({t.branch or t.head[:8]}): {why}"
              for t, why in kept]
    return lines


def init_submodule(path: Path, rel: str) -> str:
    """Check out one submodule in the worktree; why it failed, or "" when it worked. Git never prompts."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes"}
    try:
        done = subprocess.run(["git", "-C", str(path), "submodule", "update", "--init", "-q", "--", rel],
                              capture_output=True, text=True, timeout=90, env=env)
    except (OSError, subprocess.SubprocessError) as err:
        return str(err)
    lines = done.stderr.strip().splitlines()
    return "" if done.returncode == 0 else (lines or ["git failed"])[-1]


def setup(path: Path, main: Path) -> list[str]:
    """Hooks path, merge drivers, submodules and mirrors for a new worktree; one warning each."""
    warnings = []
    if (path / HOOKS_PATH).is_dir():
        git("config", "core.hooksPath", HOOKS_PATH, cwd=path)
    for name, command in MERGE_DRIVERS:
        git("config", f"merge.{name}.driver", command, cwd=path)
    for rel in CHECK_SUBMODULES:
        if (problem := init_submodule(path, rel)):
            warnings.append(f"{rel} is not checked out ({problem}); run git submodule update --init {rel}")
    if MIRRORS:
        exclude = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=main)) / "info/exclude"
        have = exclude.read_text(encoding="utf-8").splitlines() if exclude.exists() else []
        missing = [f"/{rel}" for rel in MIRRORS if f"/{rel}" not in have]
        if missing:
            exclude.parent.mkdir(parents=True, exist_ok=True)
            with exclude.open("a", encoding="utf-8") as f:
                f.write("".join(f"{line}\n" for line in missing))
        for rel in MIRRORS:
            src, dst = main / rel, path / rel
            if src.exists() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.symlink_to(src)
    return warnings


def new(topic: str, agent: str = "claude", repo: str | Path | None = None) -> tuple[Path, list[str]]:
    """Make .claude/worktrees/<topic> on agent/<agent>/<topic> from origin/main; (its path, warnings)."""
    if not TOPIC.fullmatch(topic) or not TOPIC.fullmatch(agent):
        raise WorktreeError(f"topic and agent are lower-case words joined by - or _: {topic!r}, {agent!r}")
    main = Path(worktrees(repo)[0].path)
    path = main / ".claude" / "worktrees" / topic
    if path.exists():
        raise WorktreeError(f"{path} already exists")
    warnings = []
    try:
        git("fetch", "-q", "origin", "main", cwd=main)
    except GitCommandError as err:
        warnings.append(f"{err}; the worktree starts from origin/main as last fetched")
    git("worktree", "add", "-q", "-b", f"agent/{agent}/{topic}", str(path), "origin/main", cwd=main)
    return path, warnings + setup(path, main)


def record_new(topic: str, branch: str, project: str = "", lane: str = "") -> None:
    """The `worktree` event for the status portal: it maps the branch to its project and lane."""
    import events
    events.record("worktree", f"worktree {topic}", branch=branch, topic=topic, project=project, lane=lane)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_new = sub.add_parser("new", help="make a worktree for a task")
    p_new.add_argument("topic")
    p_new.add_argument("--agent", default="claude")
    p_new.add_argument("--project", default="", help="the wiki/projects page (no .md) this lane belongs to")
    p_new.add_argument("--lane", default="", help="the lane id shown on the status portal")
    p_sweep = sub.add_parser("sweep", help="remove worktrees whose PR is merged")
    p_sweep.add_argument("--dry-run", action="store_true")
    p_sweep.add_argument("--budget", type=float, help="seconds of removing after which no removal starts")
    p_sweep.add_argument("--keep", action="append", default=[], help="never remove the worktree holding this")
    p_sweep.add_argument("--landed", default="", help="the branch make land just merged, main green: no grace wait")
    p_sweep.add_argument("--land-pid", type=int, default=0, help="the land job running this sweep: it holds nothing")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "new":
            path, warnings = new(args.topic, args.agent)
            record_new(args.topic, f"agent/{args.agent}/{args.topic}", args.project, args.lane)
            for w in warnings:
                print(f"warning: {w}", file=sys.stderr)
            print(path)
        else:
            lines = sweep(args.dry_run, args.keep, args.budget, landed=args.landed, land_pid=args.land_pid)
            for line in lines or ["no merged worktrees"]:
                print(line)
    except (GitCommandError, WorktreeError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
