#!/usr/bin/env python3
"""Archive the progress files of lanes that are done, from the main checkout's .claude/progress/ (gitignored).

    progress_prune.py [--dry-run]   move each done lane's file to .claude/progress/archive/<date of its last change>/

A progress file is a .md, .log or .dash.jsonl file directly in .claude/progress/ (the `coordinate` skill's lane
lines and dashboards); its topic is its name without that suffix. It is archived when it is untouched for STALE
(LONG_STALE for a dashboard or a name holding one of LONG_WORDS, which a later session reads back) and no name in
use matches its topic. The names in use are each worktree's folder name and branch (last part after /), each open
PR's head branch (last part), each active page in wiki/projects/ (in any checkout) and the branch of each claim on
one. A name matches a topic when they are equal or one is the other followed by "-" and more (the active page
billing keeps billing-l3.log). An active page stops keeping a lane's file once a merged PR's head branch ends in
the lane's topic; the merged PRs are read only when such a file is otherwise done.

Files are moved, not deleted, and archive/ is never pruned. A file whose archive name is taken stays, with one
line. When GitHub cannot list the open PRs nothing is archived, since a lane's PR may still be open. Prints one line
per file ("archived", "would archive", "left"). Runs from the session-start hook (.claude/hooks/worktree_sweep.py).
"""
from __future__ import annotations

import argparse
import functools
import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from orient_pages import parse_page  # noqa: E402
from worktrees import GitCommandError, worktrees  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PROGRESS = Path(".claude/progress")
ARCHIVE = "archive"
SUFFIXES = (".dash.jsonl", ".md", ".log")  # longest first: x.dash.jsonl is topic x
STALE = timedelta(days=1)
LONG_STALE = timedelta(days=2)
LONG_WORDS = ("handoff", "coordinator", "steward")
GH_TIMEOUT = 30
MERGED_LIMIT = 1000


class PruneError(RuntimeError):
    """The names in use cannot be read (git or gh failed), so no file is archived."""


@dataclass(frozen=True)
class ProgressFile:
    path: Path
    topic: str
    changed: datetime  # UTC


@dataclass
class Pages:
    active: set[str] = field(default_factory=set)  # active page names (file stem)
    claims: set[str] = field(default_factory=set)  # last part of each claim's branch on an active page


def progress_files(folder: Path) -> list[ProgressFile]:
    found = []
    for path in sorted(folder.iterdir()) if folder.is_dir() else []:
        suffix = next((s for s in SUFFIXES if path.name.endswith(s)), None)
        if suffix is None or not path.is_file() or path.name == suffix:
            continue
        found.append(ProgressFile(path, path.name[: -len(suffix)],
                                  datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)))
    return found


def last_part(branch: str) -> str:
    return branch.rsplit("/", 1)[-1]


def matches(name: str, topic: str) -> bool:
    name, topic = name.lower(), topic.lower()
    return bool(name) and (name == topic or topic.startswith(name + "-") or name.startswith(topic + "-"))


def stale_after(f: ProgressFile) -> timedelta:
    name = f.path.name.lower()
    return LONG_STALE if name.endswith(".dash.jsonl") or any(w in name for w in LONG_WORDS) else STALE


def done(files: list[ProgressFile], names: set[str], now: datetime) -> list[ProgressFile]:
    return [f for f in files if now - f.changed >= stale_after(f) and not any(matches(n, f.topic) for n in names)]


def active_pages(checkouts: list[Path]) -> Pages:
    found = Pages()
    for checkout in checkouts:
        folder = checkout / "wiki/projects"
        for path in sorted(folder.glob("[!_]*.md")) if folder.is_dir() else []:  # _TEMPLATE.md: no page
            try:
                page = parse_page(path.name, path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                continue  # a page another session is writing; the others still count
            if page.status == "active":
                found.active.add(path.stem)
                found.claims.update(last_part(c.branch) for c in page.claims)
    return found


def kept_by_page(topic: str, pages: Pages, merged: Callable[[], frozenset[str] | None]) -> bool:
    """Whether an active page keeps `topic`: it matches the page, and it is the page itself or a lane whose
    branch has not merged (`merged` gives the merged heads' last parts, lower case; None keeps the file)."""
    for page in pages.active:
        if not matches(page, topic):
            continue
        if topic.lower() == page.lower():
            return True
        heads = merged()
        if heads is None or topic.lower() not in heads:
            return True
    return False


def gh_heads(main: str, state: str, limit: int) -> list[str] | None:
    """The head branch of each PR in `state`, or None when gh cannot say."""
    try:
        done_ = subprocess.run(["gh", "pr", "list", "--state", state, "--limit", str(limit), "--json", "headRefName"],
                               cwd=main, capture_output=True, text=True, timeout=GH_TIMEOUT)
        prs = json.loads(done_.stdout or "[]") if done_.returncode == 0 else None
        return [str(p["headRefName"]) for p in prs] if isinstance(prs, list) else None
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None


def archive(files: list[ProgressFile], folder: Path, dry_run: bool) -> list[str]:
    lines = []
    for f in files:
        target = folder / ARCHIVE / f.changed.astimezone().strftime("%Y-%m-%d") / f.path.name
        if target.exists():
            lines.append(f"left {f.path}: {target} already exists")
        elif dry_run:
            lines.append(f"would archive {f.path} (untouched since {f.changed.astimezone():%Y-%m-%d %H:%M})")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(f.path, target)
            lines.append(f"archived {f.path} to {target.parent}")
    return lines


def prune(dry_run: bool = False, now: datetime | None = None, repo: Path = ROOT) -> list[str]:
    """Archive the done progress files of `repo`'s main checkout; one line per file."""
    try:
        trees = worktrees(repo)
    except GitCommandError as err:
        raise PruneError(str(err)) from err
    main = trees[0].path
    folder = Path(main) / PROGRESS
    now = now or datetime.now(timezone.utc)
    stale = done(progress_files(folder), set(), now)
    if not stale:  # nothing old enough: no GitHub call
        return []
    checkouts = [Path(t.path) for t in trees if os.path.isdir(t.path)]
    pages = active_pages(checkouts)
    opened = gh_heads(main, "open", 200)
    if opened is None:
        raise PruneError("gh could not list the open PRs")
    names = {p.name for p in checkouts[1:]} | {last_part(t.branch) for t in trees if t.branch}
    names |= pages.claims | {last_part(b) for b in opened}
    @functools.cache
    def merged() -> frozenset[str] | None:
        heads = gh_heads(main, "merged", MERGED_LIMIT)
        return None if heads is None else frozenset(last_part(h).lower() for h in heads)

    finished = [f for f in done(stale, names, now) if not kept_by_page(f.topic, pages, merged)]
    return archive(finished, folder, dry_run)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="name the files, move nothing")
    args = parser.parse_args(argv)
    try:
        lines = prune(args.dry_run)
    except PruneError as err:
        print(f"error: progress files not pruned: {err}", file=sys.stderr)
        return 1
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
