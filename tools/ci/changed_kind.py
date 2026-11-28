#!/usr/bin/env python3
"""Say whether a change needs every check ("full") or only the quick docs checks ("docs"). The one rule for
tools/check.sh and CI (.github/workflows/check.yml).

    git diff -z --name-only A B | changed_kind.py -z [--why]
                                    print "docs" or "full" for the paths on stdin (CI); -z reads them
                                    NUL-separated, as git prints a name with odd bytes unquoted only with -z;
                                    without it, one path per line. --why adds the reason: "docs: <why>"
    changed_kind.py --git [--base origin/main]
                                    the same for this checkout (tools/check.sh): the branch against its merge
                                    base with --base, plus staged, unstaged and untracked files. Prints
                                    "docs: <why>", "full: <why>", or "unknown: <why>" when git cannot say what
                                    changed (no merge base: a shallow clone, no origin/main); the caller then
                                    runs every check

"docs" only when every path is Markdown prose that the docs checks cover (is_docs): a Markdown file at the repo
root or under DOCS_PREFIXES, except the agent rule files that are not the root AGENTS.md (CLAUDE.md and a
folder's AGENTS.md, which hold rules for code). Anything else, and an empty list, is "full".
Exit 0 with a verdict, 2 on a usage error.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "audit"))
from gitfiles import GitError, changed_files  # noqa: E402

DOCS_PREFIXES = ("wiki/", "docs/", ".claude/skills/", ".claude/agents/")
DOCS_SUFFIX = ".md"
ROOT_AGENTS = "AGENTS.md"               # docs: check_agent_docs.py, on the docs path, reads it
RULE_FILES = {"AGENTS.md", "CLAUDE.md"}  # elsewhere these are rules for the code beside them: full
SHOWN = 3                                # paths named in a full verdict's reason

Kind = Literal["docs", "full", "unknown"]


@dataclass(frozen=True)
class Verdict:
    kind: Kind
    why: str

    @property
    def line(self) -> str:
        return f"{self.kind}: {self.why}"


def plain(path: str) -> str | None:
    """The path as a plain repo path, or None: git quotes a path with odd bytes in double quotes, and an empty,
    "." or ".." segment could step out of the folders the rule names."""
    path = path.strip().removeprefix("./")
    if not path or path.startswith('"') or any(part in ("", ".", "..") for part in path.split("/")):
        return None
    return path


def is_docs(path: str) -> bool:
    p = plain(path)
    if p is None or not p.endswith(DOCS_SUFFIX):
        return False
    name = p.rsplit("/", 1)[-1]
    if name in RULE_FILES and p != ROOT_AGENTS:
        return False
    return "/" not in p or p.startswith(DOCS_PREFIXES)


def classify(paths: list[str]) -> Verdict:
    paths = [p for p in paths if p.strip()]
    if not paths:
        return Verdict("full", "no changed files listed")
    other = [p for p in paths if not is_docs(p)]
    if not other:
        return Verdict("docs", f"{len(paths)} Markdown doc file(s) only")
    more = f" and {len(other) - SHOWN} more" if len(other) > SHOWN else ""
    return Verdict("full", f"not docs: {', '.join(other[:SHOWN])}{more}")


def checkout_verdict(root: Path, base: str) -> Verdict:
    try:
        return classify(changed_files(root, base))
    except GitError as err:
        return Verdict("unknown", str(err))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--git", action="store_true", help="read this checkout's changes from git, not stdin")
    parser.add_argument("--base", help="with --git: the branch to diff against (default origin/main)")
    parser.add_argument("--why", action="store_true", help="without --git: print the verdict with its reason")
    parser.add_argument("-z", dest="nul", action="store_true", help="without --git: stdin is NUL-separated")
    args = parser.parse_args(argv)
    if args.base is not None and not args.git:
        parser.error("--base goes with --git")
    if args.git and (args.why or args.nul):
        parser.error("--why and -z go without --git")
    if args.base is not None and (not args.base.strip() or args.base.startswith("-")):
        parser.error(f"--base must name a branch or commit, not {args.base!r}")
    if args.git:
        print(checkout_verdict(ROOT, args.base or "origin/main").line)
        return 0
    text = sys.stdin.read()
    verdict = classify(text.split("\0") if args.nul else text.splitlines())
    print(verdict.line if args.why else verdict.kind)
    return 0


if __name__ == "__main__":
    sys.exit(main())
