#!/usr/bin/env python3
"""Build wiki/STATUS.md from its entry files in wiki/status/.

    python3 tools/agent/status.py              (make status) write wiki/STATUS.md (gitignored)
    python3 tools/agent/status.py --out FILE   write the page to FILE instead
    python3 tools/agent/status.py --quiet      write it, print only problems (the session-start hook, `make wt`)
    python3 tools/agent/status.py --check      build in memory, write nothing; exit 1 on an entry over MAX_WORDS
                                               words, a stray file, a missing or repeated `order:` line, a doubled
                                               entry, or wiki/STATUS.md tracked by git (tools/check.sh)

Each entry is one file, wiki/status/<section>/<slug>.md: an `order: N` line (steps of 10 leave room between two
entries), then the bullet's text without its "- ", at most MAX_WORDS words. Its Markdown links are relative to the
entry file, so they work on GitHub; the build rebases them to wiki/. The sections are SECTIONS, in page order.

Why one file per entry: when every branch edited one STATUS.md, parallel branches conflicted on it. With one file
per entry, two branches that add entries never conflict, and two edits to one entry conflict for real. Dated
history goes to wiki/STATUS_LOG.md, which git merges with the union driver (.gitattributes).
"""
from __future__ import annotations

import argparse
import os
import posixpath
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]
MAX_WORDS = 60  # the detail goes to the linked page or ADR
ORDER = re.compile(r"order:\s*(-?\d+)\s*$")
PAGE_HEAD = ("# Live status\n\n"
             "Built from `wiki/status/` by `tools/agent/status.py`; edit the entry files, not this page. One or two "
             "lines per fact, with the owner and date and a link to the detail. History is in "
             "[`STATUS_LOG.md`](STATUS_LOG.md).\n")
SECTIONS = (  # (folder, heading); page order
    ("now", "Now"),
    ("current", "Current state"),
    ("owed", "Owed"),
    ("in-progress", "In progress"),
    ("future", "Future goals"),
)
# a Markdown link target: its path may hold one level of balanced parentheses, and a "title" may follow it
LINK = re.compile(r'(\]\()((?:[^()\s]|\([^()\s]*\))+)((?:\s+"[^"]*")?\))')
OPENING_WORDS = 8  # an entry with no bold lead is known by its first words


class Entry(NamedTuple):
    section: str
    path: Path
    text: str
    order: int


def rebase(text: str, src: str, dst: str) -> str:
    """Each relative Markdown link written from folder `src` rewritten to lead to the same file from `dst`. Web
    addresses, mailto:, absolute paths and same-page anchors stay as they are."""
    def one(m: re.Match[str]) -> str:
        target = m.group(2)
        if "://" in target or target.startswith(("#", "/", "mailto:")):
            return m.group(0)
        path, hash_, anchor = target.partition("#")
        new = posixpath.relpath(posixpath.normpath(posixpath.join(src, path)), dst)
        if path.endswith("/") and not new.endswith("/"):
            new += "/"
        return f"{m.group(1)}{new}{hash_}{anchor}{m.group(3)}"
    return LINK.sub(one, text)


def words(text: str) -> int:
    """Whitespace-separated tokens, a nested list's "-" markers left out."""
    return sum(1 for tok in text.split() if tok != "-")


def read_entry(section: str, p: Path, problems: list[str]) -> Entry | None:
    """The entry in file `p`, or None with the reason added to `problems`; an entry that breaks only a text rule
    is returned with its problems added."""
    rel = f"wiki/status/{section}/{p.name}"
    if p.is_dir() or p.suffix != ".md" or p.name == "README.md":
        problems.append(f"{rel}: not an entry (a section holds <slug>.md files only)")
        return None
    try:
        first, _, rest = p.read_text(encoding="utf-8").partition("\n")
    except (OSError, UnicodeDecodeError) as err:
        problems.append(f"{rel}: cannot read ({err})")
        return None
    m = ORDER.fullmatch(first.strip())
    if not m:
        problems.append(f"{rel}: an entry opens with an `order: N` line (its place in the section)")
        return None
    text = rest.strip("\n")
    if not text.strip():
        problems.append(f"{rel}: empty entry")
        return None
    if "\n\n" in text:
        problems.append(f"{rel}: a blank line inside an entry would break the list")
    if text.startswith("- "):
        problems.append(f"{rel}: the file holds the bullet's text; the build adds the \"- \"")
    if (n := words(text)) > MAX_WORDS:
        problems.append(f"{rel}: {n} words, over {MAX_WORDS}; move the detail to the linked page or ADR")
    return Entry(section, p, text, int(m.group(1)))


def read_entries(folder: Path) -> tuple[list[Entry], list[str]]:
    """Every entry in page order, and the problems found reading them."""
    if not folder.is_dir():
        return [], [f"{folder} is missing"]
    problems: list[str] = []
    known = {s[0] for s in SECTIONS}
    for p in sorted(folder.iterdir()):
        if not p.name.startswith(".") and p.name != "README.md" and not (p.is_dir() and p.name in known):
            problems.append(f"wiki/status/{p.name}: not a section ({', '.join(known)})")
    entries: list[Entry] = []
    for section, _heading in SECTIONS:
        d = folder / section
        found = [e for p in (sorted(d.iterdir()) if d.is_dir() else []) if not p.name.startswith(".")
                 if (e := read_entry(section, p, problems)) is not None]
        found.sort(key=lambda e: (e.order, e.path.name))
        for x, y in zip(found, found[1:]):
            if x.order == y.order:
                problems.append(f"wiki/status/{section}/: {x.path.name} and {y.path.name} have the same order: "
                                f"{x.order}; give one a number between its neighbours'")
        entries += found
    return entries, problems


def page(entries: list[Entry]) -> str:
    out = [PAGE_HEAD]
    for name, heading in SECTIONS:
        bullets = ["- " + rebase(e.text, f"wiki/status/{name}", "wiki") for e in entries if e.section == name]
        out.append(f"## {heading}\n" + ("\n" + "\n".join(bullets) + "\n" if bullets else ""))
    return "\n".join(out)


def duplicates(text: str) -> list[str]:
    """Entries the page holds twice: a repeated bullet line, two bullets with one bold lead ("- **Lead:**"), or two
    with no bold lead that open with the same OPENING_WORDS words."""
    seen: set[str] = set()
    out: list[str] = []
    for line in text.splitlines():
        if not line.startswith("- "):
            continue
        m = re.match(r"- \*\*([^*]+)\*\*", line)
        opening = re.findall(r"\w+", line[2:].lower())
        keys = [("line", line), ("lead", m.group(1)) if m else
                ("opening", " ".join(opening[:OPENING_WORDS]) if len(opening) >= OPENING_WORDS else "")]
        for kind, key in keys:
            if key and (kind, key) in seen:
                out.append({"line": "repeated line: ", "lead": "two entries for: ",
                            "opening": "two entries opening: "}[kind] + key[:90])
                break
            seen.add((kind, key))
    return out


def tracked_page(root: Path) -> bool:
    """True when git tracks wiki/STATUS.md (it is built and gitignored)."""
    try:
        return subprocess.run(["git", "-C", str(root), "ls-files", "--error-unmatch", "wiki/STATUS.md"],
                              capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def build(root: Path = ROOT) -> tuple[str, list[str], int]:
    """The page, every problem, and the number of entries."""
    entries, problems = read_entries(root / "wiki/status")
    text = page(entries)
    problems += [f"the built page has {d}" for d in duplicates(text)]
    if tracked_page(root):
        problems.append("wiki/STATUS.md is tracked: it is built; move its edit into an entry under wiki/status/ "
                        "and run git rm --cached wiki/STATUS.md")
    return text, problems, len(entries)


def write_atomic(path: Path, text: str) -> None:
    """Write via a temporary file and a rename, so a stopped build leaves the old page or the new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--check", action="store_true", help="build in memory, write nothing; exit 1 on a problem")
    ap.add_argument("--out", type=Path, help="write the page here instead of wiki/STATUS.md")
    ap.add_argument("--quiet", action="store_true", help="print only problems")
    args = ap.parse_args(argv)
    text, problems, n = build(root)
    if not args.check:
        out = args.out or root / "wiki/STATUS.md"
        if not out.exists() or out.read_text(encoding="utf-8") != text:
            write_atomic(out, text)
        if not args.quiet:
            print(f"wrote {out} from wiki/status/ ({n} entries)")
    if problems:
        print("wiki/status/ has problems:")
        print("\n".join(f"  {p}" for p in problems))
        return 1
    if args.check:
        print(f"STATUS entries ok ({n})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
