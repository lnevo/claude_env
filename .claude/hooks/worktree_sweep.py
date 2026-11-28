#!/usr/bin/env python3
"""Sweep merged agent worktrees at session start and after `gh pr merge`; at session start, orient and status too.

Wire it as a SessionStart hook and as a PostToolUse hook on Bash (timeout 60 s in .claude/settings.json).

- PostToolUse: runs only when a command in the Bash line is `gh pr merge ...` (is_merge: gh as the command word,
  after any VAR=value, env or command; words inside a quoted argument do not count).
- Both: runs `tools/agent/worktrees.py sweep --keep <cwd> --keep <project> --budget BUDGET` under TIMEOUT, so a
  long backlog waits for the next sweep instead of being cut off mid-delete. The session context gets one summary
  line; the full lines go to LOG (gitignored), which the summary names.
- SessionStart: beside the sweep, starts `tools/agent/orient.py --short` (local git and files only, no network),
  `tools/agent/status.py --quiet` (builds the gitignored wiki/STATUS.md) and `tools/agent/progress_prune.py`
  (archives done lanes' progress files). Orient's lines come first in the context.

It reads command text, which is easy to get around; it is a convenience, not a guard. It never blocks: any
failure is one line in the context, and the hook always exits 0.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

TIMEOUT = 45  # seconds for the whole sweep, under the hook's 60 s
BUDGET = TIMEOUT - 25  # no removal starts after this many seconds of removing
SIDE_TIMEOUT = 10  # orient and status, each; they run beside the sweep
PRUNE_TIMEOUT = 25  # the progress prune makes one GitHub call
SWEEP = "tools/agent/worktrees.py"
ORIENT = "tools/agent/orient.py"
STATUS = "tools/agent/status.py"
PRUNE = "tools/agent/progress_prune.py"
LOG = ".claude/logs/worktree-sweep.log"
SEPARATORS = ";&|()<>\n"
MERGE = re.compile(r"(^|[;&|\n]\s*)gh\s+pr\s+merge\b")  # fallback for a line shlex cannot split
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


def is_merge(command: str) -> bool:
    """True when one command in the line is `gh pr merge` (past any -R/--repo value)."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=SEPARATORS)
    lexer.whitespace = lexer.whitespace.replace("\n", "")
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        return bool(MERGE.search(command))
    words: list[str] = []
    for token in [*tokens, ";"]:
        if token and all(c in SEPARATORS for c in token):
            if gh_args(words)[:2] == ["pr", "merge"]:
                return True
            words = []
        else:
            words.append(token)
    return False


def gh_args(words: list[str]) -> list[str]:
    """The arguments of one command whose command word is gh, past -R/--repo; [] for any other command."""
    while words and (ASSIGNMENT.match(words[0]) or words[0] in ("env", "command")):
        words = words[1:]
    if not words or os.path.basename(words[0]) != "gh":
        return []
    args = words[1:]
    while args and (args[0] in ("-R", "--repo") or args[0].startswith("--repo=")):
        args = args[1:] if "=" in args[0] else args[2:]
    return args


class Job:
    """A script started in the background, or the line saying why it did not start."""

    def __init__(self, label: str, argv: list[str], cwd: str, timeout: float) -> None:
        self.label, self.timeout, self.began = label, timeout, time.monotonic()
        self.proc: subprocess.Popen[str] | None = None
        self.problem = ""
        try:
            self.proc = subprocess.Popen([sys.executable, *argv], cwd=cwd, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, text=True)
        except OSError as err:
            self.problem = f"{label} did not start ({err})"

    def result(self) -> tuple[list[str], str]:
        """(stdout lines, problem line or "") once it ends or its time runs out (counted from its start)."""
        if self.proc is None:
            return [], self.problem
        try:
            out, err = self.proc.communicate(timeout=max(0.1, self.timeout - (time.monotonic() - self.began)))
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.communicate()
            return [], f"{self.label} took over {self.timeout:g} s and was stopped"
        lines = [line for line in out.splitlines() if line.strip()]
        if self.proc.returncode != 0:
            errors = [line.strip() for line in err.splitlines() if line.strip()]
            return lines, f"{self.label} failed: {errors[-1] if errors else f'exit {self.proc.returncode}'}"
        return lines, ""


def start(project: str, script: str, args: list[str], cwd: str, label: str, timeout: float) -> Job | None:
    """The job, or None for a checkout without the script."""
    path = Path(project) / script
    return Job(label, [str(path), *args], cwd, timeout) if path.is_file() else None


def summary(swept: list[str], pruned: list[str]) -> str:
    """One line: removed and kept counts, naming the worktrees that need a look, and progress files archived."""
    def count(lines: list[str], word: str) -> int:
        return sum(1 for line in lines if line.startswith(word + " "))

    look = [os.path.basename(line.split(" ", 2)[1].rstrip(":")) for line in swept if line.startswith("kept ")]
    text = f"Worktree sweep: removed {count(swept, 'removed')}, kept {len(look) + count(swept, 'waiting')}"
    if look:
        text += f" ({len(look)} need a look: {', '.join(look)})"
    if count(swept, "left"):
        text += "; some left for the next sweep (make wt-sweep)"
    if pruned:
        text += f"; progress files archived {count(pruned, 'archived')}"
    return text


def report(swept: list[str], pruned: list[str], log: Path) -> list[str]:
    """The summary line naming `log` (which gets every line); nothing when both are quiet."""
    details = swept + pruned
    if not details:
        return []
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("".join(f"{line}\n" for line in [f"{datetime.now():%Y-%m-%d %H:%M:%S}", *details]),
                       encoding="utf-8")
        saved = f"details: {log}"
    except OSError as err:
        saved = f"details not saved ({err})"
    return [f"{summary(swept, pruned)}; {saved}"]


def run(data: dict) -> list[str]:
    event = data.get("hook_event_name", "")
    if event == "PostToolUse" and not is_merge(str((data.get("tool_input") or {}).get("command", ""))):
        return []
    cwd = data.get("cwd") or os.getcwd()
    cwd = cwd if os.path.isdir(cwd) else os.getcwd()
    project = os.environ.get("CLAUDE_PROJECT_DIR") or cwd
    session = event == "SessionStart"
    orient = start(project, ORIENT, ["--short"], cwd, "Orient", SIDE_TIMEOUT) if session else None
    status = start(cwd if (Path(cwd) / STATUS).is_file() else project, STATUS, ["--quiet"], cwd, "Status",
                   SIDE_TIMEOUT) if session else None
    prune = start(project, PRUNE, [], project, "Progress prune", PRUNE_TIMEOUT) if session else None
    sweep = start(project, SWEEP, ["sweep", "--keep", cwd, "--keep", project, "--budget", str(BUDGET)], project,
                  "Worktree sweep", TIMEOUT)
    context: list[str] = []
    problems: list[str] = []
    if orient is not None:
        lines, problem = orient.result()
        context += ["Who works on what (make orient for PRs):", *lines] if lines and not problem else []
        problems += [f"{problem}; run make orient"] if problem else []
    if status is not None:
        lines, problem = status.result()
        problems += [f"wiki/STATUS.md: {'; '.join(lines[-3:]) or problem}; run make status"] if problem else []
    swept, pruned = [], []
    if sweep is not None:
        lines, problem = sweep.result()
        swept = [line for line in lines if line.startswith(("removed", "kept", "waiting", "left"))]
        problems += [f"{problem}; run make wt-sweep"] if problem else []
    if prune is not None:
        lines, problem = prune.result()
        pruned = [line for line in lines if line.startswith(("archived", "left"))]
        problems += [problem] if problem else []
    return context + report(swept, pruned, Path(project) / LOG) + problems


def main() -> int:
    try:
        data = json.load(sys.stdin)
        event = data.get("hook_event_name", "")
        context = run(data) if isinstance(data, dict) else []
        if context and event in ("PostToolUse", "SessionStart"):
            print(json.dumps({"hookSpecificOutput": {"hookEventName": event,
                                                     "additionalContext": "\n".join(context)}}))
    except Exception:  # noqa: BLE001 - the sweep never blocks a session
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
