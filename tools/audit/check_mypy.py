#!/usr/bin/env python3
"""mypy over the repo's Python: the strict folders with no errors, every other file held to a per-file baseline.

    python3 tools/audit/check_mypy.py            check; exit 1 when a strict folder has errors or a file's count rose
    python3 tools/audit/check_mypy.py --update   write the lower counts; refused while any count is higher
    python3 tools/audit/check_mypy.py --list     print the files the check runs mypy on

A count below the baseline passes with one note; --update locks the lower count in. A new file with errors is a rise
from 0, so it fails. With no baseline file, --update writes the first one.

mypy.ini holds the settings. Its `[mypy-<package>.*]` sections that set disallow_untyped_defs = True are the strict
folders, and the one list of them; a section that sets it to False keeps a folder inside a strict one in basic mode.
The files checked are the .py files git lists (tracked, and new ones it does not ignore), except the folders
ruff.toml's extend-exclude names and the paths mypy.ini's `exclude` matches.

mypy is pinned in requirements.txt and runs as `python -m mypy` from the main checkout's .venv, else from the python
running this script. Files are checked in batches with no two files of one name in a batch: scripts are not
packages, so mypy would call two `main.py` files the same module.

Exit 0 when clean, 1 with findings, 2 when mypy cannot run (missing, another version, no pin, a mypy crash).
"""
from __future__ import annotations

import argparse
import configparser
import json
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ratchet_lib import (ROOT, SetupError, excluded_dirs, main_checkout, pinned_version, repo_files, under,  # noqa: E402
                         write_atomic)

CONFIG = "mypy.ini"
BASELINE = "tools/audit/mypy_baseline.json"
STRICT_OPTION = "disallow_untyped_defs"
PACKAGE_SECTION = re.compile(r"mypy-(?P<package>\w+(?:\.\w+)*)\.\*")
VERSION = re.compile(r"mypy (\S+)")
ERROR = re.compile(r"(?P<path>[^:\n]+\.py):\d+(?::\d+)?: error: ")
TIMEOUT = 600


class MypyError(Exception):
    """mypy ran and stopped with an error of its own (exit 2, or output this check cannot read)."""


class BaselineError(Exception):
    """The baseline file cannot be read, or holds something other than {path: positive count}."""


@dataclass(frozen=True)
class StrictScope:
    """The folders mypy.ini holds to strict options, and the folders inside them it keeps in basic mode."""
    folders: tuple[str, ...]     # repo-relative, such as tools/agent
    basic: tuple[str, ...]       # inside a strict folder, such as tools/agent/tests

    def holds(self, path: str) -> bool:
        """True when path must have no errors: inside a strict folder and not inside a basic one."""
        return under(path, self.folders) and not under(path, self.basic)


@dataclass(frozen=True)
class Verdict:
    """The comparison of one run with the baseline."""
    strict: dict[str, int]                # files in a strict folder with errors (must be empty)
    rose: dict[str, tuple[int, int]]      # path -> (baseline, now), now above baseline; a new file has baseline 0
    fell: dict[str, tuple[int, int]]      # path -> (baseline, now), now below baseline (0 when clean or gone)

    @property
    def ok(self) -> bool:
        return not self.strict and not self.rose


def interpreters(root: Path) -> list[Path]:
    """Where mypy is looked for, in order: the main checkout's .venv python, then the python running this check."""
    return [main_checkout(root) / ".venv" / "bin" / "python", Path(sys.executable)]


def find_mypy(pin: str, places: Sequence[Path]) -> Path:
    """The first python of places whose `-m mypy` is version pin; SetupError naming what was found otherwise."""
    seen = []
    for python in places:
        if not python.is_file():
            continue
        try:
            done = subprocess.run([str(python), "-m", "mypy", "--version"], capture_output=True, text=True,
                                  timeout=60)
        except (OSError, subprocess.SubprocessError) as err:
            seen.append(f"{python} -m mypy could not run: {err}")
            continue
        m = VERSION.match(done.stdout.strip())
        if done.returncode != 0 or not m:
            seen.append(f"{python} has no mypy ({(done.stdout + done.stderr).strip()[:120]!r})")
        elif m.group(1) == pin:
            return python
        else:
            seen.append(f"{python} has mypy {m.group(1)}")
    where = "; ".join(seen) or "no python at " + " or ".join(str(p) for p in places)
    raise SetupError(f"mypy {pin} (requirements.txt) not found: {where}. "
                     f"Install it with: {places[0]} -m pip install -r requirements.txt")


def read_config(root: Path) -> configparser.ConfigParser:
    """root's mypy.ini, parsed; SetupError when it cannot be read or has no [mypy] section."""
    cfg = configparser.ConfigParser()
    try:
        with open(root / CONFIG, encoding="utf-8") as fh:
            cfg.read_file(fh)
    except (OSError, configparser.Error) as err:
        raise SetupError(f"cannot read {root / CONFIG}: {err}") from err
    if not cfg.has_section("mypy"):
        raise SetupError(f"{root / CONFIG} has no [mypy] section")
    return cfg


def mypy_exclude(root: Path) -> re.Pattern[str] | None:
    """mypy.ini's [mypy] exclude pattern, compiled; None when it sets none."""
    text = read_config(root).get("mypy", "exclude", fallback="").strip()
    try:
        return re.compile(text) if text else None
    except re.error as err:
        raise SetupError(f"{root / CONFIG}: exclude is not a regular expression: {err}") from err


def package_folder(root: Path, package: str, bases: Sequence[str]) -> str:
    """The repo-relative folder of a dotted package: under the first of bases (mypy_path) that has it, else root."""
    rel = package.replace(".", "/")
    for base in bases:
        if (root / base / rel).is_dir():
            return str(PurePosixPath(base, rel))
    if (root / rel).is_dir():
        return rel
    where = ", ".join([*bases, "the repo root"])
    raise SetupError(f"{root / CONFIG}: [mypy-{package}.*] names no folder (looked under {where})")


def strict_scope(root: Path) -> StrictScope:
    """The strict and basic folders mypy.ini's [mypy-<package>.*] sections name through disallow_untyped_defs."""
    cfg = read_config(root)
    bases = [b.strip() for b in re.split(r"[,:]", cfg.get("mypy", "mypy_path", fallback="")) if b.strip()]
    strict: list[str] = []
    basic: list[str] = []
    for section in cfg.sections():
        if section == "mypy" or not cfg.has_option(section, STRICT_OPTION):
            continue
        m = PACKAGE_SECTION.fullmatch(section)
        if not m:
            raise SetupError(f"{root / CONFIG}: [{section}] sets {STRICT_OPTION}; set it on a whole package "
                             f"([mypy-<package>.*]) so this check knows the folder")
        try:
            on = cfg.getboolean(section, STRICT_OPTION)
        except ValueError as err:
            raise SetupError(f"{root / CONFIG}: [{section}] {STRICT_OPTION}: {err}") from err
        (strict if on else basic).append(package_folder(root, m["package"], bases))
    return StrictScope(tuple(strict), tuple(basic))


def checked_files(root: Path) -> list[str]:
    """The .py files mypy checks, relative to root, sorted."""
    excludes = excluded_dirs(root)
    pattern = mypy_exclude(root)
    return [rel for rel in repo_files(root, ("**/*.py",))
            if not under(rel, excludes) and not (pattern and pattern.search(rel))]


def batches(names: Sequence[str]) -> list[list[str]]:
    """names split so no batch holds two files of one name; each file goes in the first batch without its name."""
    out: list[list[str]] = []
    seen: list[set[str]] = []
    for name in names:
        base = PurePosixPath(name).name
        for batch, bases in zip(out, seen):
            if base not in bases:
                batch.append(name)
                bases.add(base)
                break
        else:
            out.append([name])
            seen.append({base})
    return out


def count_errors(output: str) -> dict[str, int]:
    """Error lines per file in mypy's output (notes are not errors)."""
    counts: dict[str, int] = {}
    for line in output.splitlines():
        m = ERROR.match(line)
        if m:
            counts[m["path"]] = counts.get(m["path"], 0) + 1
    return counts


def run_batch(python: Path, root: Path, batch: Sequence[str]) -> dict[str, int]:
    """Error counts for one batch; MypyError when mypy stops on its own error or reports what it cannot parse."""
    argv = [str(python), "-m", "mypy", "--config-file", str(root / CONFIG), "--no-error-summary", *batch]
    try:
        done = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError) as err:
        raise MypyError(f"mypy could not run: {err}") from err
    out = (done.stdout + done.stderr).strip()
    if done.returncode not in (0, 1):
        raise MypyError(f"mypy stopped with exit {done.returncode}:\n{out[-4000:]}")
    counts = count_errors(done.stdout)
    if done.returncode == 1 and not counts:
        raise MypyError(f"mypy exited 1 but printed no error this check can read:\n{out[-4000:]}")
    return counts


def run(root: Path) -> dict[str, int]:
    """Error counts per file over every checked file."""
    python = find_mypy(pinned_version(root, "mypy"), interpreters(root))
    counts: dict[str, int] = {}
    for batch in batches(checked_files(root)):
        counts.update(run_batch(python, root, batch))
    return counts


def read_baseline(path: Path) -> dict[str, int] | None:
    """The committed {path: error count}; None when there is no baseline file yet."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise BaselineError(f"cannot read {path}: {err}") from err
    if not isinstance(data, dict) or not all(
            isinstance(k, str) and type(v) is int and v > 0 for k, v in data.items()):
        raise BaselineError(f"{path} must map each path to a positive error count")
    return data


def compare(now: Mapping[str, int], base: Mapping[str, int], scope: StrictScope) -> Verdict:
    """now against base: errors in strict folders, counts that rose (new files included) and counts that fell."""
    strict = {p: n for p, n in now.items() if scope.holds(p)}
    rest = {p: n for p, n in now.items() if p not in strict}
    rose = {p: (base.get(p, 0), n) for p, n in rest.items() if n > base.get(p, 0)}
    fell = {p: (b, rest.get(p, 0)) for p, b in base.items() if rest.get(p, 0) < b}
    return Verdict(strict, rose, fell)


def baseline_text(now: Mapping[str, int], scope: StrictScope) -> str:
    """The counts of files outside the strict folders, sorted, one file per line."""
    return json.dumps({p: now[p] for p in sorted(now) if not scope.holds(p)}, indent=1) + "\n"


def report(verdict: Verdict) -> list[str]:
    """The lines that explain a verdict."""
    lines = [f"  strict: {p}: {n} error(s); mypy.ini holds its folder to strict options, so it must have none"
             for p, n in sorted(verdict.strict.items())]
    lines += [f"  rose: {p}: {b} -> {n}" for p, (b, n) in sorted(verdict.rose.items())]
    return lines


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--update", action="store_true", help="write the lower counts; refused while a count is higher")
    mode.add_argument("--list", action="store_true", help="print the files checked and stop")
    args = ap.parse_args(argv)
    baseline = root / BASELINE
    try:
        if args.list:
            print("\n".join(checked_files(root)))
            return 0
        scope = strict_scope(root)
        base = read_baseline(baseline)
        now = run(root)
    except (SetupError, MypyError, BaselineError) as err:
        print(f"check_mypy: {err}", file=sys.stderr)
        return 2
    if base is None:
        if not args.update:
            print(f"check_mypy: FAIL no baseline at {BASELINE}: run --update once to write the first one")
            return 1
        write_atomic(baseline, baseline_text(now, scope))
        strict = compare(now, now, scope).strict
        for line in report(Verdict(strict, {}, {})):
            print(line)
        print(f"check_mypy: wrote the first baseline, {BASELINE}: {len(now) - len(strict)} file(s) with errors; "
              f"{len(strict)} strict file(s) with errors")
        return 1 if strict else 0
    verdict = compare(now, base, scope)
    if not verdict.ok:
        print("\n".join(report(verdict)))
        what = "--update refused" if args.update else "fix them (mypy.ini has the settings)"
        print(f"check_mypy: {len(verdict.strict)} strict file(s) with errors, {len(verdict.rose)} file(s) above "
              f"{BASELINE}; {what}")
        return 1
    if args.update:
        write_atomic(baseline, baseline_text(now, scope))
        print(f"check_mypy: wrote {BASELINE} ({len(verdict.fell)} count(s) lowered)")
        return 0
    if verdict.fell:
        # a note, not a failure: with strict up-to-date merges a fall on main would otherwise fail every open branch
        print(f"check_mypy: {len(verdict.fell)} file(s) below the baseline; `--update` locks them in")
    print(f"check_mypy: OK, strict folders clean, no file above its count in {BASELINE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
