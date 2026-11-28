#!/usr/bin/env python3
"""Pyflakes over the repo's Python: ruff's F rules (undefined and unused names, unused imports), as ruff.toml sets.

    python3 tools/audit/check_ruff.py            every .py file ruff.toml does not exclude
    python3 tools/audit/check_ruff.py FILE...    those files (the edit hook names the edited one)
    python3 tools/audit/check_ruff.py --pin      print requirements.txt's pin as ruff==X (CI installs it)

ruff.toml holds the rules, the excluded folders and any per-file ignores. There is no baseline: the count is held at
zero. Ruff is pinned in requirements.txt. The check runs the pinned version from the main checkout's .venv (where
`pip install -r requirements.txt` puts it), else beside the python running this script, else from PATH, and fails
when none holds that version: another version may report other findings.

Exit 0 when clean, 1 with findings, 2 when ruff cannot run (missing, another version, no pin, a ruff error).
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ratchet_lib import ROOT, SetupError, main_checkout, pinned_version  # noqa: E402

CONFIG = "ruff.toml"
VERSION = re.compile(r"ruff (\S+)")
FINDING = re.compile(r".+:\d+:\d+: ")
TIMEOUT = 120


class RuffError(Exception):
    """Ruff ran and stopped with an error of its own (exit 2: a bad config, an unreadable file)."""


def candidates(root: Path) -> list[Path]:
    """Where ruff is looked for, in order: the main checkout's .venv, beside this python, then PATH."""
    found = [main_checkout(root) / ".venv" / "bin" / "ruff", Path(sys.executable).parent / "ruff"]
    on_path = shutil.which("ruff")
    if on_path:
        found.append(Path(on_path))
    return found


def version_of(binary: Path) -> str:
    """`ruff --version`'s version of binary."""
    try:
        done = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as err:
        raise SetupError(f"{binary} --version could not run: {err}") from err
    m = VERSION.match(done.stdout.strip())
    if done.returncode != 0 or not m:
        raise SetupError(f"{binary} --version answered {done.returncode}: {(done.stdout + done.stderr).strip()!r}")
    return m.group(1)


def find_ruff(pin: str, places: list[Path]) -> Path:
    """The first of places that exists and is ruff `pin`; SetupError naming what was found otherwise."""
    seen = []
    for binary in places:
        if not binary.is_file():
            continue
        try:
            got = version_of(binary)
        except SetupError as err:
            seen.append(str(err))
            continue
        if got == pin:
            return binary
        seen.append(f"{binary} is {got}")
    where = "; ".join(seen) if seen else "not installed at " + " or ".join(str(p) for p in places)
    raise SetupError(f"ruff {pin} (requirements.txt) not found: {where}. "
                     f"Install it with: {places[0].parent / 'pip'} install -r requirements.txt")


def git_ignored(root: Path, files: list[str]) -> set[str]:
    """The files (absolute, resolved) inside root that git ignores there: ruff's whole-repo run skips them, so a file
    named alone is skipped too. Empty when root is not a git checkout."""
    inside = [f for f in files if os.path.commonpath([str(root), f]) == str(root)]
    if not inside or not (root / ".git").exists():
        return set()
    try:
        done = subprocess.run(["git", "-C", str(root), "check-ignore", "-z", "--stdin"], input="\0".join(inside),
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as err:
        raise SetupError(f"git check-ignore could not run in {root}: {err}") from err
    if done.returncode not in (0, 1):
        raise SetupError(f"git check-ignore in {root} answered {done.returncode}: {done.stderr.strip()}")
    return {p if os.path.isabs(p) else os.path.join(str(root), p) for p in done.stdout.split("\0") if p}


def run(root: Path, files: list[str] | None = None) -> tuple[int, str]:
    """(finding count, ruff's output) for files, or the whole of root when files is None. Each file must exist.
    Paths are resolved first (a symlinked or ../ path is the file it names), and files git ignores are not checked."""
    root = Path(os.path.realpath(root))
    config = root / CONFIG
    if not config.is_file():
        raise SetupError(f"no {CONFIG} in {root}")
    targets = [str(root)] if files is None else [os.path.realpath(f) for f in files]
    if not targets:
        raise ValueError("run() was given an empty file list: pass None for the whole repo")
    missing = [t for t in targets if not os.path.exists(t)]
    if missing:
        raise SetupError("no such file: " + ", ".join(missing))
    if files is not None:
        ignored = git_ignored(root, targets)
        targets = [t for t in targets if t not in ignored]
        if not targets:
            return 0, "every file named is ignored by git"
    ruff = find_ruff(pinned_version(root, "ruff"), candidates(root))
    argv = [str(ruff), "check", "--config", str(config), "--no-cache", "--output-format", "concise", *targets]
    try:
        done = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError) as err:
        raise SetupError(f"{ruff} could not run: {err}") from err
    out = (done.stdout + done.stderr).strip()
    if done.returncode == 0:
        return 0, out
    if done.returncode != 1:
        raise RuffError(f"ruff stopped with exit {done.returncode}:\n{out}")
    count = sum(1 for line in done.stdout.splitlines() if FINDING.match(line))
    if count == 0:      # exit 1 says it found something: output this check cannot read is not a pass
        raise RuffError(f"ruff exited 1 but printed no finding this check can read:\n{out}")
    return count, out


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("files", nargs="*", help="files to check (default: the whole repo)")
    ap.add_argument("--pin", action="store_true", help="print requirements.txt's pin as ruff==X and stop")
    args = ap.parse_args(argv)
    try:
        if args.pin:
            if args.files:
                ap.error("--pin takes no files")
            print(f"ruff=={pinned_version(root, 'ruff')}")
            return 0
        count, out = run(root, args.files or None)
    except (SetupError, RuffError) as err:
        print(f"check_ruff: {err}", file=sys.stderr)
        return 2
    if count:
        print(out)
        print(f"check_ruff: {count} pyflakes finding(s). Fix them; ruff.toml says what is ignored and why.")
        return 1
    print("check_ruff: OK, no pyflakes findings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
