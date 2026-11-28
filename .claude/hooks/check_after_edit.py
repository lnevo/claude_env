#!/usr/bin/env python3
"""After an edit, run the quick checks for the edited file in the checkout that holds it.

PostToolUse hook for Edit, Write and MultiEdit. A failing check exits 2 with the tail of its output on stderr,
which Claude sees. Edits made through Bash (sed, a generator script) do not pass through this hook and are not
caught: ./tools/check.sh stays the gate.

- Every edited .py file of the checkout gets pyflakes (ruff's F rules, ruff.toml) through tools/audit/check_ruff.py,
  check.sh's ruff job, on that one file. Findings block like a failed check. When ruff cannot run (not installed,
  another version than requirements.txt pins, no check_ruff.py yet) the hook says so on one line and does not block.
  A file outside the checkout, or one git ignores, is not checked.
- An edited script gets the test files under TEST_DIRS that name its module as a whole word (matching_tests), each
  well under a second. An edited test file runs itself. A script that no test file names gets the whole quick unit
  job (UNIT_JOB), and the hook says so.
- An edit to a file WATCHED matches (empty in the template: a project adds its data files) runs CHECKS, a list of
  (name, argv) that are also jobs of tools/check.sh (a test asserts each name is there).

The checks share a BUDGET of 20 s. A check left too little time, or one that runs past it, is not a failure: the
hook says "not run in the edit hook (over the 20 s budget; check.sh runs it)" on a line of its own, on stderr and in
Claude's context.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import time

# A project's data files whose edits run CHECKS, e.g. re.compile(r"(^|/)data/[^/]+\.csv$"). Matches nothing here.
WATCHED = re.compile(r"(?!)")
CHECKS: list[tuple[str, list[str]]] = []
# Folders whose test files are searched for the edited script's name; each is a unit job of tools/check.sh.
TEST_DIRS = ["tools/audit/tests"]
UNIT_JOB = "unit"
UNIT_ARGV = ["python3", "-m", "unittest", "discover", "-b", "-q", "-s", "tools/audit/tests"]
RUFF_CHECK = "tools/audit/check_ruff.py"
BUDGET = 20.0
MIN_LEFT = 5.0
OVER_BUDGET = "check_after_edit: {name}: not run in the edit hook (over the {budget:.0f} s budget; check.sh runs it)"
MODULE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class MatchError(Exception):
    """The test files could not be searched, so the hook cannot tell which ones match."""


def unit_file(test: str) -> tuple[str, list[str]]:
    """The (name, argv) that runs one test file, relative to the checkout."""
    folder, file = os.path.split(test)
    return f"unit {test}", ["python3", "-m", "unittest", "discover", "-b", "-q", "-s", folder, "-p", file]


def test_files(root: str) -> list[str]:
    """Every test*.py under TEST_DIRS in root, relative to it; [] when root has none of the folders."""
    out = []
    for folder in TEST_DIRS:
        full = os.path.join(root, folder)
        if os.path.isdir(full):
            out += [f"{folder}/{name}" for name in sorted(os.listdir(full))
                    if name.startswith("test") and name.endswith(".py")]
    return out


def matching_tests(root: str, script: str) -> list[str]:
    """The test files under TEST_DIRS that name the script's module (its file name without .py) as a whole word: an
    import, a path it loads, or a list of scripts it checks. No table to keep."""
    stem = os.path.splitext(os.path.basename(script))[0]
    if not MODULE.fullmatch(stem):
        raise MatchError(f"{os.path.basename(script)} is not a module name; cannot search the tests for it")
    word = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(stem) + r"(?![A-Za-z0-9_])")
    found = []
    for test in test_files(root):
        try:
            with open(os.path.join(root, test), encoding="utf-8") as handle:
                text = handle.read()
        except (OSError, UnicodeDecodeError) as err:
            raise MatchError(f"cannot read {test}: {err}") from err
        if word.search(text):
            found.append(test)
    return found


def checks_for(root: str, rel: str) -> tuple[list[tuple[str, list[str]]], str]:
    """(checks, note) for an edit to `rel`, a path relative to root."""
    checks = list(CHECKS) if WATCHED.search(rel) else []
    if not rel.endswith(".py"):
        return checks, ""
    name = os.path.basename(rel)
    if rel in test_files(root):
        return [unit_file(rel), *checks], ""
    if not test_files(root):
        return checks, f"no test files under {', '.join(TEST_DIRS)}; no tests run for {name}"
    tests = matching_tests(root, rel)
    if not tests:
        return [*checks, (UNIT_JOB, UNIT_ARGV)], f"no test file names {name}; ran the whole {UNIT_JOB} job instead"
    # The edited script's own tests go first so the time budget never skips them.
    return ([*map(unit_file, tests), *checks],
            f"ran the {len(tests)} test file(s) that name {name}: " + ", ".join(tests))


def ruff_problem(root: str, full: str) -> str:
    """pyflakes on the edited .py file: its findings as a failure text, or "" (clean or excluded by ruff.toml). When
    ruff cannot run, says why on stderr in one line and gives ""."""
    script = os.path.join(root, RUFF_CHECK)
    name = os.path.basename(full)
    if not os.path.isfile(script):
        print(f"check_after_edit: ruff not run on {name}: {root} has no {RUFF_CHECK}", file=sys.stderr)
        return ""
    try:
        spec = importlib.util.spec_from_file_location("claude_check_ruff", script)
        if spec is None or spec.loader is None:
            raise ImportError(f"no loader for {script}")
        ruff = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ruff)
    except (Exception, SystemExit) as err:  # a broken check script is a failure to see, not a reason to pass
        return f"--- ruff FAILED\n{RUFF_CHECK} did not load: {err!r}"
    try:
        count, out = ruff.run(root, [full])
    except ruff.RuffSetupError as err:
        print(f"check_after_edit: ruff not run on {name}: {err}", file=sys.stderr)
        return ""
    except ruff.RuffError as err:
        return f"--- ruff FAILED\n{err}"
    return f"--- ruff FAILED ({count} pyflakes finding(s); ruff.toml says what is ignored)\n{out}" if count else ""


def git_out(directory: str, *args: str) -> tuple[int, str]:
    try:
        done = subprocess.run(["git", "-C", directory, *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return -1, ""
    return done.returncode, done.stdout.strip()


def checkout_of(path: str) -> str:
    """The resolved top of the git checkout that holds `path`, or "" when none does or git ignores the file."""
    code, top = git_out(os.path.dirname(path), "rev-parse", "--show-toplevel")
    if code != 0 or not top:
        return ""
    top = os.path.realpath(top)
    if os.path.commonpath([top, path]) != top:
        return ""
    ignored, _ = git_out(top, "check-ignore", "-q", "--", path)
    return "" if ignored == 0 else top


def run_checks(root: str, checks: list[tuple[str, list[str]]]) -> tuple[list[str], list[str]]:
    """(failure texts, names not run for the budget) of `checks` run in root, in order, under BUDGET."""
    failed, not_run = [], []
    started = time.monotonic()
    for name, argv in checks:
        left = BUDGET - (time.monotonic() - started)
        if left < MIN_LEFT:  # too little time to finish
            not_run.append(name)
            continue
        t0 = time.monotonic()
        try:
            done = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=left)
            ok, out = done.returncode == 0, done.stdout + done.stderr
        except subprocess.TimeoutExpired:   # a slow run under load, not a failing check
            not_run.append(name)
            continue
        except OSError as err:
            ok, out = False, str(err)
        if not ok:
            failed.append(f"--- {name} FAILED ({time.monotonic() - t0:.1f}s)\n{out.strip()[-2000:]}")
    return failed, not_run


def main() -> int:
    data = json.load(sys.stdin)
    path = data.get("tool_input", {}).get("file_path", "") if isinstance(data, dict) else ""
    if not isinstance(path, str) or not path:
        return 0
    full = os.path.realpath(os.path.abspath(path))
    # The checkout that holds the edited file: agents edit in worktrees, and CLAUDE_PROJECT_DIR is the main checkout.
    root = checkout_of(full)
    if not root:
        return 0
    rel = os.path.relpath(full, root).replace(os.sep, "/")
    if not (rel.endswith(".py") or WATCHED.search(rel)):
        return 0
    name = os.path.basename(rel)
    failed = []
    if rel.endswith(".py"):
        problem = ruff_problem(root, full)
        if problem:
            failed.append(problem)
    try:
        checks, note = checks_for(root, rel)
    except MatchError as err:
        print(f"Quick checks not run after editing {name}: {err}. Run ./tools/check.sh.", file=sys.stderr)
        if failed:
            print("\n".join(failed), file=sys.stderr)
        return 2
    if note:
        print(f"check_after_edit: {note}.", file=sys.stderr)
    more, not_run = run_checks(root, checks)
    failed += more
    over = [OVER_BUDGET.format(name=n, budget=BUDGET) for n in not_run]
    if failed:
        print(f"Quick checks failed after editing {name}:\n" + "\n".join(failed + over), file=sys.stderr)
        return 2
    context = [line for line in (f"check_after_edit: {note}." if note else "", *over) if line]
    if over:
        print("\n".join(over), file=sys.stderr)
    if context:
        # exit 0 shows Claude no stderr: the lines go to its context as well, so a skip is never silent
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                                 "additionalContext": "\n".join(context)}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
