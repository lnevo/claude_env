#!/usr/bin/env python3
"""How often each repo skill was loaded, from the session transcripts: the input to merging or retiring one.

    python3 tools/agent/skill_usage.py              the last 30 days (make skill-usage)
    python3 tools/agent/skill_usage.py --days 90

A load is a Skill tool call in an assistant message, or a /<name> command the user typed (a user line whose text
starts with the command tags; stored request copies and tool output that quote one are not loads). Lines dated
before the window are left out; a line with no date counts. The transcripts are the checkout's and its worktrees'
(friction.transcript_folders). The skills are the tracked SKILL.md files under a .claude/skills/ folder of the repo
(top-level ones and a folder's own). A folder skill may be called with its folder as a prefix (`tools/x:name`,
`tools:name`): the prefix is dropped only when it names a folder of the repo with skills of its own, so a plugin's
skill (`some-plugin:name`) keeps its full name and never counts as a repo skill. The window is the last DAYS days,
today included (--days 1 is today). A skill with no load is listed as such: going unused is no fault on its own.
Read-only.
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from friction import ROOT, local_day, transcript_files, transcript_folders  # noqa: E402

sys.path.insert(0, str(ROOT / "tools" / "audit"))
from gitfiles import GitError, tracked_files  # noqa: E402

DEFAULT_DAYS = 30
SKILL_PATHS = (":(glob).claude/skills/*/SKILL.md", ":(glob)**/.claude/skills/*/SKILL.md")
COMMAND = re.compile(r"<command-name>/?([\w:/.-]+)</command-name>")


def repo_skills(root: Path = ROOT) -> dict[str, str]:
    """Skill name -> its SKILL.md path, relative to `root`, for every tracked skill in the repo."""
    return {Path(rel).parent.name: rel for rel in sorted(set(tracked_files(root, *SKILL_PATHS)))}


def _since(row: dict[str, object], since: datetime.date | None) -> bool:
    """Whether a transcript row is on or after `since`; a row with no readable date counts."""
    stamp = row.get("timestamp")
    if since is None or not isinstance(stamp, str):
        return True
    try:
        return local_day(stamp) >= since.isoformat()
    except ValueError:
        return True


def skill_folders(skills: dict[str, str]) -> frozenset[str]:
    """The repo folders with skills of their own (`tools/x` for tools/x/.claude/skills/<name>/SKILL.md)."""
    return frozenset(str(Path(rel).parents[3]) for rel in skills.values() if Path(rel).parents[3] != Path("."))


def bare_name(name: str, folders: frozenset[str]) -> str:
    """`name` without a `<folder>:` prefix that names one of `folders`; any other name as it is."""
    prefix, sep, last = name.rpartition(":")
    return last if sep and prefix.strip("/") in folders else name


def window_start(days: int, today: datetime.date) -> datetime.date:
    """The first day of a window of `days` days that ends today (as friction.since_day counts)."""
    return today - datetime.timedelta(days=days - 1)


def loads(lines: Iterable[str], since: datetime.date | None = None,
          folders: frozenset[str] = frozenset()) -> Counter[str]:
    """Skill names loaded in transcript `lines` on or after `since`, a folder skill's `<folder>:` prefix dropped
    (bare_name)."""
    out: Counter[str] = Counter()
    for line in lines:
        if "Skill" not in line and "<command-name>" not in line:
            continue                    # most lines: no parse
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        message = row.get("message") if isinstance(row, dict) else None
        if not isinstance(message, dict) or not _since(row, since):
            continue
        content = message.get("content")
        if row.get("type") == "user" and isinstance(content, str) and content.lstrip().startswith("<command-"):
            out.update(bare_name(name, folders) for name in COMMAND.findall(content))
        elif row.get("type") == "assistant" and isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "tool_use" and part.get("name") == "Skill":
                    given = part.get("input")
                    skill = given.get("skill", "") if isinstance(given, dict) else ""
                    out[bare_name(str(skill), folders)] += 1
    return out


def report(skills: dict[str, str], counts: Counter[str], days: int) -> str:
    rows = sorted(skills, key=lambda name: (-counts[name], name))
    lines = [f"Skill loads in the last {days} days (Skill calls and typed commands):"]
    lines += [f"  {counts[name]:5d}  {name}  ({skills[name]})" for name in rows]
    unused = [name for name in rows if not counts[name]]
    lines.append(f"Not loaded: {', '.join(unused)}" if unused else "Every skill was loaded at least once.")
    return "\n".join(lines)


def main(argv: list[str] | None = None, folders: list[Path] | None = None, root: Path = ROOT) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS, help=f"how far back (default {DEFAULT_DAYS})")
    args = ap.parse_args(argv)
    if args.days < 1:
        ap.error("--days takes a whole number of 1 or more")
    try:
        skills = repo_skills(root)
    except GitError as err:
        print(f"skill_usage: {err}", file=sys.stderr)
        return 1
    since, folder_names = window_start(args.days, datetime.date.today()), skill_folders(skills)
    counts: Counter[str] = Counter()
    for folder in folders if folders is not None else transcript_folders():
        for path in transcript_files(folder, since):   # a missing folder holds none
            try:
                with path.open(encoding="utf-8", errors="replace") as handle:
                    counts += loads(handle, since, folder_names)
            except OSError:
                continue        # removed while the walk ran
    print(report(skills, counts, args.days))
    return 0


if __name__ == "__main__":
    sys.exit(main())
