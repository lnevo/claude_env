#!/usr/bin/env python3
"""Fail when a .py, .js or .sh file crosses its line limit, or a listed file grows past its row.

LIMITS gives each kind its limit: .py and .js 800 lines, .sh 500. A file at or under its limit passes. A file at 90
percent of its limit or more (WARN_SHARE: 720 lines for .py and .js, 450 for .sh) with no row gets a WARNING line,
which does not fail the check, so the guard speaks before the crossing.

Every file of those kinds that git lists (tracked, and new ones it does not ignore), outside the folders ruff.toml's
extend-exclude names and outside any node_modules folder, that is over its limit has a row in SIZES (path, lines).
The row is its cap: the file fails when it has more lines than its row. A file over its limit with no row fails. A
file below its row passes with one note, and `--update` lowers the row to it (or drops the row when the file is gone
or at or under its limit).

    python3 tools/audit/check_py_sizes.py            check (exit 1 on a problem, 2 when it cannot run)
    python3 tools/audit/check_py_sizes.py --update   lower the rows of files that shrank, drop the rows of files gone
                                                     or at or under their limit; refused while a file is past its row
    python3 tools/audit/check_py_sizes.py --update --accept PATH [--accept PATH ...]
                                                     also take PATH's current size as its row: growth, or a new
                                                     file over its limit, accepted by name, so the diff of SIZES
                                                     shows it

Lines are newlines, as `wc -l` counts them, plus a last line with no newline.
"""
from __future__ import annotations

import argparse
import csv
import io
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ratchet_lib import ROOT, SetupError, excluded_dirs, repo_files, under, write_atomic  # noqa: E402

SIZES = ROOT / "tools/audit/py_sizes.csv"
LIMITS = {".py": 800, ".js": 800, ".sh": 500}
HEADER = ("path", "lines")
WARN_SHARE = 0.9        # the share of its limit at which a file with no row gets a WARNING


class SizeError(Exception):
    """The check cannot run: git failed, or SIZES is not a valid list, or an --accept names the wrong file."""


class Problem(NamedTuple):
    path: str
    text: str


def kinds() -> str:
    return ", ".join(LIMITS)


def limit_of(path: str) -> int | None:
    """The line limit of `path`'s kind, or None for a kind the check does not cover."""
    return LIMITS.get(Path(path).suffix)


def line_limit(path: str) -> int:
    """The line limit of a path whose kind the check covers; SizeError for any other kind."""
    limit = limit_of(path)
    if limit is None:
        raise SizeError(f"{path}: not a {kinds()} file this check covers")
    return limit


def warn_at(limit: int) -> int:
    """The line count from which a file under `limit` with no row is warned about (720 of 800, 450 of 500)."""
    return int(limit * WARN_SHARE)


def in_scope(path: str, excluded: tuple[str, ...]) -> bool:
    """A kind LIMITS covers, outside the excluded folders and outside node_modules (an npm install's untracked
    vendor code, which .gitignore may not leave out)."""
    return (limit_of(path) is not None and not under(path, excluded)
            and "node_modules" not in path.split("/")[:-1])


def count_lines(path: Path) -> int:
    text = path.read_text(encoding="utf-8", errors="replace")
    return text.count("\n") + (1 if text and not text.endswith("\n") else 0)


def measure(root: Path = ROOT) -> dict[str, int]:
    """Lines of every in-scope file git lists that exists on disk."""
    try:
        excluded = excluded_dirs(root)
        files = repo_files(root, tuple(f"**/*{suffix}" for suffix in LIMITS))
    except SetupError as err:
        raise SizeError(str(err)) from err
    return {p: count_lines(root / p) for p in files if in_scope(p, excluded)}


def read_sizes(path: Path = SIZES) -> dict[str, int]:
    if not path.is_file():
        raise SizeError(f"{path} is missing (it holds the header {','.join(HEADER)} and one row per file over its "
                        f"limit)")
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))
    if not rows or tuple(rows[0]) != HEADER:
        raise SizeError(f"{path.name}: the first row must be {','.join(HEADER)}")
    sizes: dict[str, int] = {}
    for n, row in enumerate(rows[1:], start=2):
        if len(row) != 2 or not row[1].isdigit():
            raise SizeError(f"{path.name} row {n}: want path,lines with lines a whole number, got {row}")
        name, lines = row[0], int(row[1])
        if name in sizes:
            raise SizeError(f"{path.name} row {n}: {name} is listed twice")
        limit = line_limit(name)
        if lines <= limit:
            raise SizeError(f"{path.name} row {n}: {name} at {lines} lines is not over {limit}; take the row out")
        sizes[name] = lines
    return sizes


def problems(now: dict[str, int], sizes: dict[str, int]) -> list[Problem]:
    """Files over their limit with no row, and files past their row."""
    out = []
    for path, lines in sorted(now.items()):
        limit = line_limit(path)
        if lines <= limit:
            continue
        row = sizes.get(path)
        if row is None:
            out.append(Problem(path, f"{lines} lines, over {limit} with no row in {SIZES.name}: split it, or accept "
                                     f"it by name (--update --accept {path})"))
        elif lines > row:
            out.append(Problem(path, f"grew from {row} to {lines} lines, past its row: split it, or accept it by "
                                     f"name (--update --accept {path})"))
    return out


def slack(now: dict[str, int], sizes: dict[str, int]) -> list[str]:
    """The listed files whose row --update would lower or drop: shrunk, or gone. Not a failure."""
    return sorted(path for path in sizes if now.get(path, 0) < sizes[path])


def warnings(now: dict[str, int], sizes: dict[str, int]) -> list[Problem]:
    """The files at WARN_SHARE of their limit or more, not over it, with no row: they fail on the line that crosses."""
    out = []
    for path, lines in sorted(now.items()):
        limit = line_limit(path)
        if warn_at(limit) <= lines <= limit and path not in sizes:
            out.append(Problem(path, f"{lines} lines, at {lines * 100 // limit} percent of its {limit}-line limit; "
                                     f"over {limit} it fails without a row: split it first"))
    return out


def updated(now: dict[str, int], sizes: dict[str, int], accept: set[str]) -> dict[str, int]:
    """The new rows: each file over its limit at its current size when that is not above its row (a shrink lowers
    it), or when the file is in `accept` (growth or a new file, by name). Files gone or at their limit lose their
    row. A path in `accept` that does not need it is an error, so a typo is not ignored."""
    for path in sorted(accept):
        if path not in now:
            raise SizeError(f"--accept {path}: no {kinds()} file this check covers has that path")
        if now[path] <= line_limit(path):
            raise SizeError(f"--accept {path}: it is {now[path]} lines, not over {line_limit(path)}")
        if path in sizes and now[path] <= sizes[path]:
            raise SizeError(f"--accept {path}: it did not grow ({now[path]} lines, row {sizes[path]})")
    return {path: lines for path, lines in sorted(now.items())
            if lines > line_limit(path) and (path in accept or lines <= sizes.get(path, -1))}


def sizes_text(sizes: dict[str, int]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(HEADER)
    for name in sorted(sizes):
        w.writerow((name, sizes[name]))
    return buf.getvalue()


def limits_text() -> str:
    return ", ".join(f"{suffix} {limit}" for suffix, limit in LIMITS.items())


def main(argv: list[str] | None = None, root: Path = ROOT, sizes_path: Path = SIZES) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--update", action="store_true",
                    help="lower the rows of files that shrank and drop the rows of files gone or at their limit; "
                         "refused while a file is past its row, unless --accept names it")
    ap.add_argument("--accept", action="append", default=[], metavar="PATH",
                    help="with --update: take PATH's current size (growth or a new file), by name")
    args = ap.parse_args(argv)
    if args.accept and not args.update:
        print("check_py_sizes: --accept needs --update", file=sys.stderr)
        return 2
    try:
        now = measure(root)
        sizes = read_sizes(sizes_path)
        left = problems(now, sizes)
        if args.update:
            refused = [p for p in left if p.path not in args.accept]
            if refused:
                for p in refused:
                    print(f"  {p.path}: {p.text}")
                print(f"check_py_sizes: --update refused: {len(refused)} file(s) past their row; "
                      f"{sizes_path.name} is unchanged")
                return 1
            new = updated(now, sizes, set(args.accept))
            if new != sizes:
                write_atomic(sizes_path, sizes_text(new))
            print(f"check_py_sizes: {sizes_path.name} {'written' if new != sizes else 'already current'} "
                  f"({len(new)} file(s) over their limit)")
            sizes, left = new, problems(now, new)
    except SizeError as err:
        print(f"check_py_sizes: {err}", file=sys.stderr)
        return 2
    for w in warnings(now, sizes):
        print(f"check_py_sizes: WARNING: {w.path}: {w.text}")
    below = slack(now, sizes)
    if below:
        print(f"check_py_sizes: {len(below)} listed file(s) below their row or gone; `--update` lowers their rows")
    if left:
        print(f"check_py_sizes: {len(left)} problem(s) with files over their line limit ({limits_text()}):")
        for p in left:
            print(f"  {p.path}: {p.text}")
        return 1
    print(f"check_py_sizes: OK, no file past its line limit ({limits_text()}) or its row ({len(sizes)} listed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
