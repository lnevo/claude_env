#!/usr/bin/env python3
"""Fail if agent instructions point at a repo path that does not exist, the root AGENTS.md is over its cap, or a
wiki table cell runs too long.

    python3 tools/audit/check_agent_docs.py      exit 0 when clean, 1 with one FAIL line per problem

Three rules:
1. Paths. The files agents load first (PATTERNS: every AGENTS.md, everything under .claude/ and .cursor/, a
   folder's own .claude/skills/, wiki/home.md and wiki/AGENTS_GIT.md) may not name a missing path, so a move or a retirement cannot leave them
   stale. A relative Markdown link is read from the linking file's folder and must exist. A backticked token is
   read from the repo root and checked when it looks like a repo path (is_repo_path: it has a "/" and starts at a
   top-level folder git tracks or one of ROOTS); a gitignored path is fine, since a clean clone lacks it.
2. Size. The root AGENTS.md, which every session loads whole, may not pass MAX_ROOT_LINES lines or MAX_ROOT_WORDS
   words. Detail goes in a skill, /done or the AGENTS.md of the folder it applies to.
3. Table cells. A table cell in wiki/ or AGENTS.md over MAX_CELL_WORDS words fails, naming file, line and count
   (wiki/STATUS_LOG.md and wiki/archive/ hold history and are exempt). Long detail goes in a section below the
   table, linked from the cell. Code fences and HTML comments are not read; one left open is a problem.
"""
from __future__ import annotations

import posixpath
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Literal, NamedTuple

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/audit"))
from gitfiles import GitError, tracked_files  # noqa: E402

PATTERNS = ("**/AGENTS.md", ".claude/**", "**/.claude/skills/**", ".cursor/**", "wiki/home.md", "wiki/AGENTS_GIT.md")
# Top-level folders a backticked path may start at besides the ones git tracks now (so a path into a folder that
# is gone is still checked). A project adds its own.
ROOTS = ("tools", "wiki", "docs", ".claude", ".cursor", ".github", ".githooks")
LINK = re.compile(r"\]\(\s*(?:<(?P<angled>[^>#]*)[^>]*>|(?P<bare>[^)#\s]+))")
CODE = re.compile(r"`([^`\s]+)`")
HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
CLIMB = re.compile(r"^(?:\.\./|/)+")           # the leading "../" and "/" of a path out of the repo
NOT_A_PATH = re.compile(r"[<>*{}$|]")         # a placeholder, glob or variable, not one path
ROOT_DOC = "AGENTS.md"
MAX_ROOT_LINES = 70
MAX_ROOT_WORDS = 1000
MAX_CELL_WORDS = 80
CELL_GLOBS = ("wiki/**/*.md", "AGENTS.md")
CELL_EXEMPT_FILES = ("wiki/STATUS_LOG.md",)
CELL_EXEMPT_DIRS = ("wiki/archive/",)
FENCE = re.compile(r"^\s*(?P<run>`{3,}(?=[^`]*$)|~{3,})(?P<info>.*)$")   # a backtick fence has no backtick after it
BR = re.compile(r"<br\s*/?>", re.I)
DELIMITER_ROW = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")


class AgentDocsError(Exception):
    """A file could not be read or listed; the message names it."""


class Ref(NamedTuple):
    """One thing a doc points at. `target` is the repo-relative path it names, `..` and `./` resolved; None for a
    path that leaves the repo."""
    kind: Literal["link", "code"]
    raw: str
    target: str | None


class Cell(NamedTuple):
    line: int
    column: int
    words: int


def _tracked(root: Path, *patterns: str) -> list[str]:
    try:
        return tracked_files(root, *(f":(glob){g}" for g in patterns))
    except GitError as err:
        raise AgentDocsError(str(err)) from err


def _read(root: Path, rel: str) -> str:
    try:
        return (root / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        raise AgentDocsError(f"{rel}: cannot read: {err}") from err


def agent_files(root: Path) -> list[str]:
    """The tracked agent docs still in the working tree (one deleted but not yet staged has nothing to read)."""
    return [p for p in _tracked(root, *PATTERNS) if (root / p).is_file() and not (root / p).is_symlink()]


def top_folders(root: Path) -> set[str]:
    return {p.split("/", 1)[0] for p in _tracked(root) if "/" in p} | set(ROOTS)


def is_ignored(root: Path, path: str) -> bool:
    """Gitignored data is absent from a clean clone, so a missing path there is fine."""
    try:
        done = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", "--", path], timeout=60)
    except (OSError, subprocess.SubprocessError) as err:
        raise AgentDocsError(f"git check-ignore could not run in {root}: {err}") from err
    if done.returncode not in (0, 1):
        raise AgentDocsError(f"git check-ignore {path} failed in {root} (exit {done.returncode})")
    return done.returncode == 0


def is_repo_path(token: str, folders: set[str]) -> bool:
    return "/" in token and token.split("/")[0] in folders and not NOT_A_PATH.search(token)


def _normal(path: str) -> str | None:
    """The repo-relative form of a path written from the repo root, or None when it climbs out."""
    norm = posixpath.normpath(path)
    if PurePosixPath(norm).is_absolute() or norm.split("/")[0] == "..":
        return None
    return norm


def references(rel: str, text: str) -> list[Ref]:
    """What the doc at repo path `rel` points at, in reading order. HTML comments are not read. Links to a web
    address, mailto: or an anchor in the same page are left out."""
    text = HTML_COMMENT.sub("", text)
    here = PurePosixPath(rel).parent
    found = []
    for m in LINK.finditer(text):
        target = (m["angled"] if m["angled"] is not None else m["bare"]).strip()
        if not target or "://" in target or target.startswith("mailto:"):
            continue
        found.append(Ref("link", target, None if target.startswith("/") else _normal(str(here / target))))
    for token in CODE.findall(text):
        token = token.rstrip("/").removeprefix("./")
        if token:
            found.append(Ref("code", token, _normal(token)))
    return found


def path_problems(root: Path, rel: str, text: str, folders: set[str]) -> list[str]:
    found = []
    for ref in references(rel, text):
        if ref.kind == "link":
            if ref.target is None:
                found.append(f"{rel}: link {ref.raw} leaves the repo")
            elif not (root / ref.target).exists():
                found.append(f"{rel}: broken link {ref.raw}")
        elif ref.target is None:
            if is_repo_path(CLIMB.sub("", ref.raw), folders):
                found.append(f"{rel}: path {ref.raw} leaves the repo")
        elif is_repo_path(ref.target, folders) and not (root / ref.target).exists() \
                and not is_ignored(root, ref.target):
            found.append(f"{rel}: missing path {ref.target}")
    return found


def root_size(text: str) -> list[str]:
    lines, words = len(text.splitlines()), len(text.split())
    fix = "move detail to a skill, /done or a folder AGENTS.md"
    out = []
    if lines > MAX_ROOT_LINES:
        out.append(f"{ROOT_DOC}: {lines} lines, over {MAX_ROOT_LINES}; {fix}")
    if words > MAX_ROOT_WORDS:
        out.append(f"{ROOT_DOC}: {words} words, over {MAX_ROOT_WORDS}; {fix}")
    return out


def _code_span_end(line: str, i: int) -> int:
    """Where the backtick run at line[i] ends as code: past the closing run of the same length, or past the opening
    run alone when nothing closes it (then the backticks are plain text)."""
    n = 1
    while i + n < len(line) and line[i + n] == "`":
        n += 1
    j = i + n
    while j < len(line):
        if line[j] != "`":
            j += 1
            continue
        m = 1
        while j + m < len(line) and line[j + m] == "`":
            m += 1
        if m == n:
            return j + m
        j += m
    return i + n


def _without_comments(line: str, in_comment: bool) -> tuple[str, bool]:
    """`line` with HTML comments cut out (code spans are not read for them), and whether one is still open."""
    out: list[str] = []
    i = 0
    while i < len(line):
        if in_comment:
            end = line.find("-->", i)
            if end < 0:
                return "".join(out), True
            i, in_comment = end + 3, False
        elif line[i] == "`":
            end = _code_span_end(line, i)
            out.append(line[i:end])
            i = end
        elif line.startswith("<!--", i):
            in_comment = True
            i += 4
        else:
            out.append(line[i])
            i += 1
    return "".join(out), in_comment


def split_cells(row: str) -> list[str]:
    """The cells of one table row. A `|` splits unless written `\\|` or inside a code span; the row's outer pipes
    make no empty cells."""
    cells: list[str] = []
    cur: list[str] = []
    i = 0
    while i < len(row):
        ch = row[i]
        if ch == "\\" and row[i + 1:i + 2] == "|":
            cur.append("\\|")
            i += 2
        elif ch == "`":
            end = _code_span_end(row, i)
            cur.append(row[i:end])
            i = end
        elif ch == "|":
            cells.append("".join(cur))
            cur = []
            i += 1
        else:
            cur.append(ch)
            i += 1
    cells.append("".join(cur))
    body = row.strip()
    if body.startswith("|") and cells:
        cells = cells[1:]
    if body.endswith("|") and not body.endswith("\\|") and cells:
        cells = cells[:-1]
    return cells


def _prose_lines(rel: str, text: str) -> list[str]:
    """`text`'s lines with code fences and HTML comments blanked; AgentDocsError when one never closes."""
    clean: list[str] = []
    fence: tuple[str, int, int] | None = None   # (character, length, line it opened on)
    comment_from = 0                            # line a still-open comment began on, 0 when none
    for no, raw in enumerate(text.split("\n"), 1):
        if fence:
            m = FENCE.match(raw)
            if m and m["run"][0] == fence[0] and len(m["run"]) >= fence[1] and not m["info"].strip():
                fence = None
            clean.append("")
            continue
        was_open = bool(comment_from)
        line, open_now = _without_comments(raw, was_open)
        comment_from = (comment_from or no) if open_now else 0
        m = None if was_open else FENCE.match(line)
        if m:
            fence = (m["run"][0], len(m["run"]), no)
            line = ""
        clean.append(line)
    if fence:
        raise AgentDocsError(f"{rel}:{fence[2]}: code fence never closed")
    if comment_from:
        raise AgentDocsError(f"{rel}:{comment_from}: HTML comment never closed")
    return clean


def cell_word_counts(rel: str, text: str) -> list[Cell]:
    """Every table cell in the Markdown `text` of `rel`, 1-based. A table is a header row, a delimiter row
    (`|---|---|`) and the rows after it up to a line with no pipe."""
    clean = _prose_lines(rel, text)
    found = []
    no = 0
    while no < len(clean) - 1:
        head, delim = clean[no], clean[no + 1]
        if "|" in head and DELIMITER_ROW.match(delim) and len(split_cells(head)) == len(split_cells(delim)):
            row = no
            while row < len(clean) and clean[row].strip() and "|" in clean[row]:
                if row != no + 1:
                    for col, cell in enumerate(split_cells(clean[row]), 1):
                        found.append(Cell(row + 1, col, len(BR.sub(" ", cell).split())))
                row += 1
            no = row
        else:
            no += 1
    return found


def is_cell_exempt(rel: str) -> bool:
    norm = posixpath.normpath(rel)
    return norm in CELL_EXEMPT_FILES or norm.startswith(CELL_EXEMPT_DIRS)


def long_cells(rel: str, text: str) -> list[str]:
    if is_cell_exempt(rel):
        return []
    try:
        counted = cell_word_counts(rel, text)
    except AgentDocsError as err:     # one malformed page is a problem to list; the other files are still read
        return [str(err)]
    return [f"{rel}:{c.line}: table cell {c.column} has {c.words} words (limit {MAX_CELL_WORDS}); move the detail "
            f"to a section below the table and link it" for c in counted if c.words > MAX_CELL_WORDS]


def problems(root: Path) -> list[str]:
    folders = top_folders(root)
    found = [p for rel in agent_files(root) for p in path_problems(root, rel, _read(root, rel), folders)]
    cells = [p for p in _tracked(root, *CELL_GLOBS) if (root / p).is_file()]
    found += [p for rel in cells for p in long_cells(rel, _read(root, rel))]
    if not (root / ROOT_DOC).is_file():
        found.append(f"{ROOT_DOC}: missing at the repo root")
    else:
        found += root_size(_read(root, ROOT_DOC))
    return found


def main(root: Path = ROOT) -> int:
    try:
        found = problems(root)
    except AgentDocsError as err:
        print(f"FAIL {err}")
        return 1
    for line in found:
        print(f"FAIL {line}")
    if not found:
        print(f"OK: agent docs point at real paths; {ROOT_DOC} within {MAX_ROOT_LINES} lines and {MAX_ROOT_WORDS} "
              f"words; no wiki table cell over {MAX_CELL_WORDS} words")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
