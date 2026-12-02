#!/usr/bin/env python3
"""The process budget: a fixed cap on the descriptions every session loads, a cap on process code that falls each
quarter, and one in, one out for four kinds of process file.

    python3 tools/audit/check_process_budget.py            fail when a total is over its cap or a kind grew
    python3 tools/audit/check_process_budget.py --update   write the first baseline; refuses when one exists

Caps. tools/audit/process_budget.json holds a start date and a start count for each total:
- description-words: the words of the frontmatter `description` of every tracked top-level skill
  (.claude/skills/<name>/SKILL.md) and named agent (.claude/agents/<name>.md), the only text of them every session
  loads. A body loads only when used, and a folder's own skills (<folder>/.claude/skills/) load only once a session
  works in that folder, so neither is counted. This cap is fixed: it does not fall by quarter.
- process-lines: the lines of every tracked .py file under PROCESS_DIRS (tools/agent/, tools/audit/, tools/ci/ and
  .claude/hooks/), leaving out the files under a tests/ folder.
The process-lines cap on a day is start * 0.9^k, rounded down, where k is the number of full quarters since the start date (a
quarter ends on the same day of the month three months on, or the month's last day when it has no such day). A total
over its cap fails with the numbers and the date of the next cut. A total under its cap passes with a note. Days
are UTC dates, so runners in other time zones agree. A lane never lowers or raises the baseline: the cap falls by
date, and --update refuses once the file exists. Deleting the file and running --update again is the owner's call.

One in, one out. A PR that adds a hook (a .claude/hooks/*.py script that a hook command runs: one in .claude/settings.json, or in a named agent's frontmatter; a module the hooks only import is
not one), a named agent (.claude/agents/<name>.md), a check (a `run <name> ...` line of tools/check.sh) or an ADR
(wiki/decisions/ADR-<number>-*.md; the ADR-000 template is not one) retires or merges one of the same kind: no
kind's count may be higher than at the base. The base is the merge base with origin/main, or HEAD~ when there is
none (GitHub's pull request checkout: HEAD is the merge commit, HEAD~ the base branch). When neither resolves the
rule is skipped with a note, except under CI (GITHUB_ACTIONS set), where it fails: the workflow fetches the base. It
is also skipped when the base has no baseline file (the rule starts with the commit that adds it). The merge base
uses origin/main as last fetched; `make ready` fetches first. Skills are not one in, one out: a new skill costs
every session only its description, which the fixed cap holds.

From the old skill-words key: a baseline written before description-words fails to parse. Rename the key to
description-words and set its value to today's count (with it set to 1, the FAIL line names the count); keep
start and process-lines.
"""
from __future__ import annotations

import argparse
import calendar
import datetime as dt
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal, NamedTuple, get_args

ROOT = Path(__file__).resolve().parents[2]
BASELINE_REL = "tools/audit/process_budget.json"
CHECKS_REL = "tools/check.sh"
SETTINGS_REL = ".claude/settings.json"
PROCESS_DIRS = ("tools/agent", "tools/audit", "tools/ci", ".claude/hooks")
SCAN_GLOBS = (".claude/skills/*/SKILL.md", *(f"{d}/**/*.py" for d in PROCESS_DIRS), ".claude/agents/*.md",
              "wiki/decisions/ADR-*.md")
Total = Literal["description-words", "process-lines"]
TOTALS: tuple[str, ...] = get_args(Total)
Kind = Literal["hooks", "agents", "checks", "ADRs"]
KINDS: tuple[str, ...] = get_args(Kind)
FIXED_TOTALS = ("description-words",)         # caps that do not fall by quarter
DESCRIBED = re.compile(r"\.claude/skills/[^/]+/SKILL\.md|\.claude/agents/[^/]+\.md")
# a frontmatter `description:` value, with its indented continuation lines and blank lines between them (a YAML
# block); it ends at the next key or the end of the frontmatter
DESCRIPTION = re.compile(r"^description:[ \t]*(.*(?:\n(?:[ \t]+.*|[ \t]*(?=\n)))*)", re.M)
BLOCK_MARKER = re.compile(r"[>|][+-]?\d*[+-]?")    # a YAML block scalar's header: >, |-, >+, |2, >2- ...
PROCESS_LINES = re.compile(r"(?:" + "|".join(re.escape(d) for d in PROCESS_DIRS) + r")/.+\.py")
TESTS = re.compile(r"(?:.+/)?tests/.+")
HOOK_SCRIPT = re.compile(r"\.claude/hooks/[^/\s\"']+\.py")
FRONTMATTER = re.compile(r"\A---\n(.*?)\n---", re.S)
FRONT_COMMAND = re.compile(r"^\s*command:\s*(.+)$", re.M)
CHECK_STEP = re.compile(r"^[ \t]*run[ \t]+([A-Za-z0-9_.:-]+)(?=[ \t]|$)", re.M)
KIND_FILES: dict[str, re.Pattern[str]] = {
    "agents": re.compile(r"\.claude/agents/[^/]+\.md"),
    "ADRs": re.compile(r"wiki/decisions/ADR-(?!0+-)\d+-[^/]+\.md"),
}
KIND_PATHS = (".claude/hooks", ".claude/agents", "wiki/decisions", SETTINGS_REL, CHECKS_REL)
BASE_REFS = (("merge-base", "HEAD", "origin/main"), ("rev-parse", "--verify", "-q", "HEAD~"))
CUT_NUM, CUT_DEN = 9, 10            # each quarter's cap is 9/10 of the one before
QUARTER_MONTHS = 3


class BudgetError(Exception):
    """The files, git or the baseline cannot be read; the message names which and why."""


class GitFailed(BudgetError):
    """git ran and exited non-zero (an unknown ref, not a repository)."""


class Baseline(NamedTuple):
    start: dt.date
    counts: dict[str, int]


class Cap(NamedTuple):
    cap: int
    cuts: int               # full quarters since the start
    next_cap: int
    next_cut: dt.date


# --- git ----------------------------------------------------------------------------------------------------------

def git(root: Path, *args: str) -> str:
    """git's stdout in `root`. GitFailed when it exits non-zero, BudgetError when it cannot run."""
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as err:
        raise BudgetError(f"git could not run: {err}") from err
    if done.returncode != 0:
        raise GitFailed(f"git {' '.join(args)}: {done.stderr.strip() or f'exit {done.returncode}'}")
    return done.stdout


def git_names(root: Path, command: str, *args: str) -> list[str]:
    """The paths a git `command` (ls-files, ls-tree) prints with -z, one per NUL."""
    return [p for p in git(root, command, "-z", *args).split("\0") if p]


# --- the caps ---------------------------------------------------------------------------------------------------

def add_months(day: dt.date, months: int) -> dt.date:
    """`day` moved on by `months`, on the month's last day when it has no such day (31 Jan + 1 month = 28 or 29 Feb)."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return dt.date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def cap_on(start_count: int, start: dt.date, today: dt.date) -> Cap:
    """The cap on `today` for a total that started at `start_count` on `start`, and the next cut."""
    if today < start:
        raise BudgetError(f"{BASELINE_REL}: the start date {start} is after today ({today})")
    cuts = 0
    while add_months(start, QUARTER_MONTHS * (cuts + 1)) <= today:
        cuts += 1

    def after(k: int) -> int:
        return start_count * CUT_NUM ** k // CUT_DEN ** k      # whole numbers: no float rounding

    return Cap(after(cuts), cuts, after(cuts + 1), add_months(start, QUARTER_MONTHS * (cuts + 1)))


def read_baseline(path: Path) -> Baseline | None:
    """The committed start date and counts, or None when there is no baseline file yet."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as err:
        raise BudgetError(f"cannot read {path}: {err}") from err
    return parse_baseline(data, str(path))


def parse_baseline(data: object, where: str) -> Baseline:
    if not isinstance(data, dict) or set(data) != {"start", "counts"}:
        raise BudgetError(f"{where}: must be an object with exactly the keys start and counts")
    try:
        start = dt.date.fromisoformat(data["start"])
    except (TypeError, ValueError) as err:
        raise BudgetError(f"{where}: start must be a date as YYYY-MM-DD, not {data['start']!r}") from err
    counts = data["counts"]
    if (not isinstance(counts, dict) or set(counts) != set(TOTALS)
            or any(type(n) is not int or n < 1 for n in counts.values())):
        raise BudgetError(f"{where}: counts must hold exactly {', '.join(TOTALS)}, each a whole number above 0")
    return Baseline(start, dict(counts))


def baseline_text(baseline: Baseline) -> str:
    return json.dumps({"start": baseline.start.isoformat(), "counts": baseline.counts}, indent=1) + "\n"


# --- counting -----------------------------------------------------------------------------------------------------

def _read(root: Path, rel: str) -> str:
    try:
        return (root / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise BudgetError(f"cannot read {rel}: {err}") from err


def line_count(text: str) -> int:
    """Lines as wc -l and git count them: newlines, plus a last line with none (not str.splitlines, which also splits
    on form feeds and other separators)."""
    return text.count("\n") + (1 if text and not text.endswith("\n") else 0)


def present(root: Path, files: Iterable[str]) -> list[str]:
    """The tracked files that are in the checkout (one deleted but not yet staged is gone)."""
    return [rel for rel in files if (root / rel).is_file()]


def description_words(text: str) -> int:
    """The words of the frontmatter `description` (a YAML block header such as `>` or `|+` not counted); 0 with
    none."""
    front = FRONTMATTER.match(text)
    found = DESCRIPTION.search(front.group(1)) if front else None
    return len([w for w in found.group(1).split() if not BLOCK_MARKER.fullmatch(w)]) if found else 0


def totals(root: Path, files: Iterable[str]) -> dict[str, int]:
    """description-words and process-lines over `files` (repo-relative, as git lists them)."""
    out = dict.fromkeys(TOTALS, 0)
    for rel in present(root, files):
        if DESCRIBED.fullmatch(rel):
            out["description-words"] += description_words(_read(root, rel))
        elif PROCESS_LINES.fullmatch(rel) and not TESTS.fullmatch(rel):
            out["process-lines"] += line_count(_read(root, rel))
    return out


def kind_files(files: Iterable[str]) -> dict[str, set[str]]:
    """The files of each file kind among `files`; checks and hooks are counted from what names them (check_steps,
    hook_scripts)."""
    out: dict[str, set[str]] = {kind: set() for kind in KIND_FILES}
    for rel in files:
        for kind, pattern in KIND_FILES.items():
            if pattern.fullmatch(rel):
                out[kind].add(rel)
    return out


def settings_commands(text: str, where: str) -> list[str]:
    """The hook commands of a .claude/settings.json text: hooks -> event -> [{hooks: [{command}]}]."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as err:
        raise BudgetError(f"{where}: not JSON: {err}") from err
    events = data.get("hooks", {}) if isinstance(data, dict) else None
    if not isinstance(events, dict):
        raise BudgetError(f"{where}: hooks must be an object of event -> list of matchers")
    out = []
    for event, matchers in events.items():
        if not isinstance(matchers, list) or any(not isinstance(m, dict) or not isinstance(m.get("hooks", []), list)
                                                 for m in matchers):
            raise BudgetError(f"{where}: hooks.{event} must be a list of matchers, each with a list of hooks")
        for hook in (h for m in matchers for h in m.get("hooks", [])):
            if not isinstance(hook, dict) or not isinstance(hook.get("command", ""), str):
                raise BudgetError(f"{where}: hooks.{event}: each hook must be an object with a command string")
            out.append(hook.get("command", ""))
    return out


def frontmatter_commands(text: str) -> list[str]:
    """The `command:` values in a named agent's frontmatter (its hooks); [] when it has no frontmatter."""
    front = FRONTMATTER.match(text)
    return FRONT_COMMAND.findall(front.group(1)) if front else []


def hook_scripts(commands: Iterable[str], files: set[str]) -> set[str]:
    """The .claude/hooks/*.py scripts the hook commands run, among the tracked `files`."""
    return {m for command in commands for m in HOOK_SCRIPT.findall(command)} & files


def check_steps(text: str) -> set[str]:
    """The job names of tools/check.sh's `run <name> cmd...` lines (the `run()` definition is not one)."""
    return set(CHECK_STEP.findall(text))


def kinds_of(names: set[str], read: Callable[[str], str]) -> dict[str, set[str]]:
    """The members of each kind among the tracked `names`, reading check.sh, the settings and the agents with
    `read` (a path -> its text). A file that is not tracked adds no member."""
    kinds = kind_files(names)
    kinds["checks"] = check_steps(read(CHECKS_REL)) if CHECKS_REL in names else set()
    commands = settings_commands(read(SETTINGS_REL), SETTINGS_REL) if SETTINGS_REL in names else []
    for agent in sorted(kinds["agents"]):
        commands += frontmatter_commands(read(agent))
    kinds["hooks"] = hook_scripts(commands, names)
    return kinds


def scan(root: Path) -> tuple[dict[str, int], dict[str, set[str]]]:
    """(totals, the members of each kind) in the checkout at `root`."""
    files = git_names(root, "ls-files", "--", *(f":(glob){g}" for g in SCAN_GLOBS), SETTINGS_REL, CHECKS_REL)
    return totals(root, files), kinds_of(set(present(root, files)), lambda rel: _read(root, rel))


# --- the base -----------------------------------------------------------------------------------------------------

def find_base(root: Path) -> str | None:
    """The merge base with origin/main, else HEAD~; None when neither resolves. BudgetError when git cannot run."""
    for args in BASE_REFS:
        try:
            out = git(root, *args).split()
        except GitFailed:
            continue
        if out:
            return out[0]
    return None


def base_kinds(root: Path, base: str) -> dict[str, set[str]] | None:
    """The members of each kind at commit `base`; None when the base has no baseline file (the rule is not yet on)."""
    names = set(git_names(root, "ls-tree", "-r", "--name-only", base, "--", BASELINE_REL, *KIND_PATHS))
    if BASELINE_REL not in names:
        return None
    try:
        return kinds_of(names, lambda rel: git(root, "show", f"{base}:{rel}"))
    except BudgetError as err:
        raise BudgetError(f"at {base[:12]}: {err}") from err


def one_in_one_out(now: dict[str, set[str]], before: dict[str, set[str]], base: str) -> list[str]:
    """A FAIL line for each kind with more members than at the base, naming the new ones."""
    out = []
    for kind in KINDS:
        if len(now[kind]) > len(before[kind]):
            added = ", ".join(sorted(now[kind] - before[kind]))
            out.append(f"one in, one out: {kind} {len(before[kind])} -> {len(now[kind])} against {base[:12]} "
                       f"(new: {added}); retire or merge one of the same kind in this PR")
    return out


# --- main ---------------------------------------------------------------------------------------------------------

def cap_lines(now: dict[str, int], baseline: Baseline, today: dt.date) -> tuple[list[str], list[str]]:
    """(FAIL lines, OK lines) for the totals against their caps on `today`: fixed, or fallen by quarter."""
    fails, oks = [], []
    for total in TOTALS:
        start_count = baseline.counts[total]
        cap = cap_on(start_count, baseline.start, today)
        if total in FIXED_TOTALS:
            cap = Cap(start_count, 0, start_count, cap.next_cut)
            detail = f"cap {start_count} (fixed)"
        else:
            detail = (f"cap {cap.cap} ({start_count} on {baseline.start}, cut {cap.cuts} time(s)); "
                      f"the next cut, to {cap.next_cap}, lands on {cap.next_cut}")
        if now[total] > cap.cap:
            fails.append(f"{total}: {now[total]}, over the {detail}; trim or retire to get under it")
        else:
            oks.append(f"{total}: {now[total]}, {cap.cap - now[total]} under the {detail}")
    return fails, oks


def main(argv: list[str] | None = None, root: Path = ROOT, today: dt.date | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--update", action="store_true",
                    help="write the first baseline (today's counts, starting today); refuses when one exists")
    args = ap.parse_args(argv)
    today = today or dt.datetime.now(dt.timezone.utc).date()
    path = root / BASELINE_REL
    try:
        baseline = read_baseline(path)
        now, kinds = scan(root)
        if args.update:
            if baseline is not None:
                print(f"refused: {BASELINE_REL} exists; its caps fall by date, and lanes do not lower or raise it")
                return 1
            try:
                path.write_text(baseline_text(Baseline(today, now)), encoding="utf-8")
            except OSError as err:
                raise BudgetError(f"cannot write {BASELINE_REL}: {err}") from err
            print(f"wrote the first baseline, {BASELINE_REL}: " + ", ".join(f"{t} {now[t]}" for t in TOTALS))
            return 0
        if baseline is None:
            print(f"FAIL no baseline at {BASELINE_REL}: run {Path(__file__).name} --update once to write the first one")
            return 1
        fails, oks = cap_lines(now, baseline, today)
        base = find_base(root)
        before = base_kinds(root, base) if base else None
    except BudgetError as err:
        print(f"FAIL {err}")
        return 1
    if base is None and os.environ.get("GITHUB_ACTIONS"):
        fails.append("one in, one out: no merge base with origin/main and no HEAD~ under CI; the workflow must fetch "
                     "the base (fetch-depth 2)")
    elif base is None:
        oks.append("one in, one out skipped: no merge base with origin/main and no HEAD~")
    elif before is None:
        oks.append(f"one in, one out skipped: {base[:12]} has no {BASELINE_REL} (the rule starts with it)")
    else:
        fails += one_in_one_out(kinds, before, base)
        oks.append("one in, one out: " + ", ".join(f"{k} {len(before[k])} -> {len(kinds[k])}" for k in KINDS))
    for line in fails:
        print(f"FAIL {line}")
    for line in oks:
        print(line)
    if fails:
        return 1
    print("OK: the process budget holds")
    return 0


if __name__ == "__main__":
    sys.exit(main())
