#!/usr/bin/env python3
"""Who works on what: one screen to read at the start of a session, so two agents do not work on top of each other.

    python3 tools/agent/orient.py              the full view (make orient): the merge queue's coordinator, claims,
                                               worktrees in progress, open PRs and any EXTRA lines
    python3 tools/agent/orient.py --short      the coordinator, claims and worktrees only; no network (the
                                               session-start hook)
    python3 tools/agent/orient.py claim PAGE   write this worktree's Claimed line under PAGE's Status line
    python3 tools/agent/orient.py unclaim PAGE [--branch B]   remove it (this branch's, or B's)
    python3 tools/agent/orient.py drop-stale   remove the Claimed lines whose worktree is gone (make land runs it)

A claim is one line directly under the `Status:` line of an active page in wiki/projects/:
    Claimed: <branch>, <absolute worktree path>, since YYYY-MM-DD HH:MM
An agent writes it in its own worktree when it starts and removes it in the commit that ends the work, so main
never carries one. Claims are read from every worktree's copy of wiki/projects/, committed or not. A claim whose
worktree is gone, or holds another branch, is STALE; a malformed or misplaced one is a problem. The merge queue's
holder is a `Coordinator: <session name>, since YYYY-MM-DD HH:MM` line in the same place, read from the main
checkout and from worktrees in progress or with changed pages (an idle worktree holds an older copy of main's
pages); a malformed one, or two holders, is a warning.

A worktree is in progress when it has commits not on origin/main or a running session holds its lock. The full
view fetches origin/main first; --short never fetches. A part that cannot be read prints one line saying so; only a
failure to read the worktrees stops the run (exit 2).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import worktrees as wt  # noqa: E402
from orient_pages import BRANCH, Claim, Coordinator, parse_page  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PROJECTS = Path("wiki/projects")
BASE = "origin/main"
TIMEOUT = 20
NET_TIMEOUT = 40
SHORT_LIMIT = 10
PR_LIMIT = 200
# A project's own lines for the full view: (label, command run in the repo); its first output line is shown.
EXTRA: tuple[tuple[str, tuple[str, ...]], ...] = ()
QUEUE_NOBODY = "Coordinator: nobody named; ask every session before merging (coordinate skill)"


class OrientError(Exception):
    """A failure that stops the run: the worktrees cannot be read, or a claim cannot be written."""


@dataclass
class Tree:
    path: str
    branch: str | None
    head: str
    lock: str  # "", "session running", "session ended", or "locked: <reason>"
    ahead: int | None = 0  # None when origin/main is not in the repo
    last: datetime | None = None


def run(cmd: list[str], cwd: str | Path, timeout: int = TIMEOUT) -> tuple[int | None, str, str]:
    """(exit code, stdout, stderr); exit code None when it could not start or timed out."""
    try:
        done = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})
    except subprocess.TimeoutExpired:
        return None, "", f"timed out after {timeout} s"
    except OSError as err:
        return None, "", str(err)
    return done.returncode, done.stdout, done.stderr


def git(*args: str, cwd: str | Path) -> str:
    code, out, err = run(["git", *args], cwd)
    if code != 0:
        raise OrientError(f"git {' '.join(args)} failed in {cwd}: {err.strip() or f'exit {code}'}")
    return out.strip()


def first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "no message")


def lock_state(t: wt.Worktree) -> str:
    if not t.locked:
        return ""
    if not wt.LOCK_PID.search(t.lock_reason):
        return f"locked: {t.lock_reason or 'no reason given'}"
    return "session ended" if wt.lock_session_gone(t.lock_reason) else "session running"


def read_trees(here: str | Path) -> list[Tree]:
    """Every worktree with its lock state, commits ahead of origin/main and last commit time."""
    try:
        raw = wt.worktrees(here)
    except wt.GitCommandError as err:
        raise OrientError(str(err)) from err
    main = raw[0].path
    known = run(["git", "rev-parse", "--verify", "--quiet", f"{BASE}^{{commit}}"], main)[0] == 0
    trees = []
    for t in raw:
        tree = Tree(t.path, t.branch, t.head, lock_state(t), None)
        if t.head and t.head.strip("0"):
            tree.last = datetime.fromtimestamp(int(git("log", "-1", "--format=%ct", t.head, cwd=main)))
            tree.ahead = int(git("rev-list", "--count", f"{BASE}..{t.head}", cwd=main)) if known else None
        trees.append(tree)
    return trees


def in_progress(trees: list[Tree]) -> list[Tree]:
    busy = [t for t in trees[1:] if t.ahead is None or t.ahead > 0 or t.lock == "session running"]
    return sorted(busy, key=lambda t: t.last or datetime.min, reverse=True)


def same_path(a: str, b: str) -> bool:
    return os.path.realpath(a) == os.path.realpath(b)


def short_path(path: str, main: str) -> str:
    try:
        rel = str(Path(path).relative_to(main))
        return "the main checkout" if rel == "." else rel
    except ValueError:
        return path


def pages(tree: Tree) -> list[tuple[Path, str | None]]:
    """(page, text or None when unreadable) for each page in the worktree's wiki/projects/; a page whose name
    starts with "_" (_TEMPLATE.md) is a template and is not read."""
    folder = Path(tree.path) / PROJECTS
    out: list[tuple[Path, str | None]] = []
    for path in sorted(folder.glob("[!_]*.md")) if folder.is_dir() else []:
        try:
            out.append((path, path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError):
            out.append((path, None))
    return out


def read_claims(trees: list[Tree]) -> tuple[list[tuple[Claim, str]], list[str]]:
    """Every claim in any worktree's pages, each once, with its state; and the problem lines."""
    main = trees[0].path
    claims: dict[tuple, Claim] = {}
    sources: dict[tuple, list[str]] = {}
    problems: dict[tuple, str] = {}
    for t in trees:
        for path, text in pages(t):
            if text is None:
                problems.setdefault((path.name, "read"), f"{path}: cannot read")
                continue
            page = parse_page(path.name, text)
            for c in page.claims:
                key = (c.page, c.branch, os.path.normpath(c.path), c.since)
                claims.setdefault(key, c)
                sources.setdefault(key, []).append(t.path)
            for no, msg in page.problems:
                problems.setdefault((path.name, no, msg),
                                    f"{PROJECTS / path.name}:{no} in {short_path(t.path, main)}: {msg}")
    out = [(c, claim_state(c, trees, sources[k])) for k, c in sorted(claims.items(), key=lambda kv: kv[1].since)]
    return out, list(problems.values())


def claim_state(c: Claim, trees: list[Tree], found_in: list[str]) -> str:
    tree = next((t for t in trees if same_path(t.path, c.path)), None)
    if tree is not None and tree.branch == c.branch:
        return tree.lock or "worktree present"
    why = "no worktree at that path" if tree is None else f"that worktree is on {tree.branch or 'a detached HEAD'}"
    where = short_path(found_in[0], trees[0].path) + (f" and {len(found_in) - 1} more" if len(found_in) > 1 else "")
    return f"STALE: {why}; remove the line in {where}"


def pages_changed(t: Tree) -> bool:
    code, out, _ = run(["git", "status", "--porcelain", "--", str(PROJECTS)], t.path)
    return code != 0 or bool(out.strip())


def queue_lines(trees: list[Tree]) -> list[str]:
    """The Coordinator line(s), or QUEUE_NOBODY, then a warning for each malformed one or for two holders."""
    live = trees[:1] + [t for t in trees[1:] if os.path.isdir(t.path) and
                        (t.ahead is None or t.ahead > 0 or t.lock == "session running" or pages_changed(t))]
    found: dict[tuple[str, str, str], Coordinator] = {}
    warnings: dict[tuple[str, int, str], str] = {}
    for t in live:
        for path, text in pages(t):
            if text is None:
                continue
            page = parse_page(path.name, text)
            for c in page.coordinators:
                found.setdefault((c.page, c.name, c.since), c)
            for no, msg in page.queue_problems:
                warnings.setdefault((path.name, no, msg), f"  warning: {PROJECTS / path.name}:{no} in "
                                                          f"{short_path(t.path, trees[0].path)}: {msg}")
    holders = sorted(found.values(), key=lambda c: (c.since, c.page))
    lines = [f"Coordinator: {c.name}, since {c.since} ({PROJECTS / c.page})" for c in holders] or [QUEUE_NOBODY]
    if len({c.name for c in holders}) > 1:
        lines.append("  warning: more than one coordinator named; one session holds the merge queue")
    return lines + list(warnings.values())


def open_prs(main: str) -> list[dict] | str:
    code, out, err = run(["gh", "pr", "list", "--state", "open", "--limit", str(PR_LIMIT),
                          "--json", "number,title,headRefName,isDraft"], main, NET_TIMEOUT)
    if code != 0:
        return f"gh pr list failed ({first_line(err or out)})"
    try:
        prs = json.loads(out or "[]")
    except ValueError:
        return "gh pr list printed something that is not JSON"
    if not isinstance(prs, list) or any(not isinstance(p, dict) or "number" not in p for p in prs):
        return "gh pr list printed an unexpected shape"
    return prs


def capped(lines: list[str], limit: int | None) -> list[str]:
    if limit is None or len(lines) <= limit:
        return lines
    return lines[:limit] + [f"  and {len(lines) - limit} more: make orient"]


def report(short: bool, here: str) -> list[str]:
    main = wt.worktrees(here)[0].path if Path(here).is_dir() else str(ROOT)
    out = []
    if not short:
        code, _, err = run(["git", "fetch", "--quiet", "origin", "main"], main, TIMEOUT)
        out.append(f"{BASE} fetched" if code == 0 else f"{BASE} NOT fetched ({first_line(err)}); counts use the local ref")
    trees = read_trees(here)
    limit = SHORT_LIMIT if short else None
    if any(t.ahead is None for t in trees):
        out.append(f"{BASE} not found; commits ahead unknown, so every worktree but the main checkout is listed")
    out += queue_lines(trees)
    claims, problems = read_claims(trees)
    out.append(f"Claims ({len(claims)})" + (":" if claims else ": none"))
    out += capped([f"  {c.page}: {c.branch}, {short_path(c.path, main)}, since {c.since} [{s}]" for c, s in claims],
                  limit)
    if problems:
        out.append(f"Claim problems ({len(problems)}):")
        out += capped(["  " + p for p in problems], limit)
    prs = [] if short else open_prs(main)
    by_branch = {p["headRefName"]: p["number"] for p in prs} if isinstance(prs, list) else {}
    busy = in_progress(trees)
    out.append(f"Worktrees in progress ({len(busy)}; commits not on {BASE}, or locked by a running session)"
               + (":" if busy else ": none"))
    for t in busy[: limit or len(busy)]:
        bits = [t.branch or "(detached)", "ahead unknown" if t.ahead is None else f"{t.ahead} ahead",
                f"last commit {t.last:%Y-%m-%d %H:%M}" if t.last else "no commit"]
        bits += [t.lock if t.lock.startswith("locked") else f"locked, {t.lock}"] if t.lock else []
        bits += [f"PR #{by_branch[t.branch]}"] if t.branch in by_branch else []
        bits.append(short_path(t.path, main) + (" (this session)" if same_path(t.path, here) else ""))
        out.append("  " + ", ".join(bits))
    if limit and len(busy) > limit:
        out.append(f"  and {len(busy) - limit} more: make orient")
    if short:
        return out
    if isinstance(prs, str):
        out.append(f"Open PRs: {prs}")
    else:
        out.append(f"Open PRs ({len(prs)})" + (":" if prs else ": none"))
        out += [f"  #{p['number']}{' (draft)' if p.get('isDraft') else ''} {p.get('headRefName', '?')}: "
                f"{p.get('title', '')}" for p in prs]
    for label, cmd in EXTRA:
        code, stdout, err = run(list(cmd), main, NET_TIMEOUT)
        out.append(f"{label}: {first_line(stdout) if code == 0 else f'cannot read ({first_line(err or stdout)})'}")
    return out


def resolve_page(arg: str, top: Path, cwd: str) -> Path:
    """PAGE as a path (from cwd) or a name in wiki/projects/; it must be a page in this worktree."""
    folder = (top / PROJECTS).resolve()
    if not arg.strip():
        raise OrientError("name a page in wiki/projects/")
    path = (Path(cwd) / arg).resolve() if "/" in arg else (folder / (arg if arg.endswith(".md") else f"{arg}.md"))
    if path.parent != folder or path.suffix != ".md":
        raise OrientError(f"{arg} is not a page in {top / PROJECTS}")
    if not path.is_file():
        raise OrientError(f"{path} does not exist")
    return path


def current_branch(top: Path) -> str:
    branch = git("branch", "--show-current", cwd=top)
    if not branch:
        raise OrientError("this worktree has a detached HEAD; claim from a branch")
    if branch == "main":
        raise OrientError("claims name a task branch, not main; work in a worktree (make wt)")
    if not BRANCH.match(branch):
        raise OrientError(f"branch {branch!r} cannot be written in a Claimed line")
    return branch


def claim(page_path: Path, branch: str, top: Path, now: datetime) -> str:
    text = page_path.read_text(encoding="utf-8")
    page = parse_page(page_path.name, text)
    if page.status_line is None:
        raise OrientError(f"{page_path} has no Status line to claim under")
    if page.status != "active":
        raise OrientError(f"{page_path} is {page.status}, not active; only active projects are claimed")
    if page.problems:
        raise OrientError(f"{page_path}:{page.problems[0][0]}: {page.problems[0][1]}; fix it first")
    if "," in str(top):
        raise OrientError(f"worktree path {top} holds a comma, which a Claimed line cannot carry")
    mine = [c for c in page.claims if c.branch == branch and same_path(c.path, str(top))]
    if mine:
        return f"{page_path.name} is already claimed by {branch} (line {mine[0].line})"
    lines = text.splitlines(keepends=True)
    under = [no for no, line in enumerate(lines[page.status_line:], page.status_line + 1)
             if line.startswith(("Claimed:", "Coordinator:", "Dashboard:"))]
    at = page.status_line  # 0-based index just after the Status line and the run of lines under it
    while at < len(lines) and at + 1 in under:
        at += 1
    entry = f"Claimed: {branch}, {top}, since {now:%Y-%m-%d %H:%M}\n"
    if at > 0 and not lines[at - 1].endswith("\n"):
        lines[at - 1] += "\n"
    lines.insert(at, entry)
    new = "".join(lines)
    after = parse_page(page_path.name, new)
    if after.problems or len(after.claims) != len(page.claims) + 1:
        raise OrientError(f"writing the claim would not leave one valid claim in {page_path}; nothing written")
    page_path.write_text(new, encoding="utf-8")
    return f"claimed {page_path.name}: {entry.strip()}"


def unclaim(page_path: Path, branch: str) -> str:
    text = page_path.read_text(encoding="utf-8")
    page = parse_page(page_path.name, text)
    drop = {c.line for c in page.claims if c.branch == branch}
    if not drop:
        raise OrientError(f"{page_path.name} has no claim by {branch}")
    new = "".join(line for no, line in enumerate(text.splitlines(keepends=True), 1) if no not in drop)
    page_path.write_text(new, encoding="utf-8")
    return f"unclaimed {page_path.name} ({len(drop)} line{'s' if len(drop) > 1 else ''} by {branch})"


def drop_stale(trees: list[Tree]) -> list[str]:
    """Remove each Claimed line whose worktree is gone from the worktree copies of its page, as unclaim writes: in
    the file, never a commit. A copy in the main checkout, or one whose committed page holds the line, needs a
    commit, so it gives an "action" line and stays."""
    out = []
    for c, state in read_claims(trees)[0]:
        if not state.startswith("STALE: no worktree"):
            continue
        line = f"Claimed: {c.branch}, {c.path}, since {c.since}"
        for t in trees:
            path = Path(t.path) / PROJECTS / c.page
            text = path.read_text(encoding="utf-8") if path.is_file() else ""
            if line not in text.splitlines():
                continue
            code, committed, _ = run(["git", "show", f"HEAD:{PROJECTS / c.page}"], t.path)
            if t is trees[0] or (code == 0 and line in committed.splitlines()):
                out.append(f"action: remove the stale claim line '{line}' from {path} and commit it")
                continue
            path.write_text("".join(x for x in text.splitlines(keepends=True) if x.rstrip("\n") != line),
                            encoding="utf-8")
            out.append(f"removed the stale claim line '{line}' from {path}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--short", action="store_true", help="coordinator, claims and worktrees only, no network")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("claim", help="write this worktree's Claimed line").add_argument("page")
    u = sub.add_parser("unclaim", help="remove a Claimed line from PAGE")
    u.add_argument("page")
    u.add_argument("--branch", help="whose claim to remove (default: this worktree's branch)")
    sub.add_parser("drop-stale", help="remove Claimed lines whose worktree is gone (make land runs it)")
    args = ap.parse_args(argv)
    cwd = os.getcwd()
    try:
        if args.cmd == "drop-stale":
            print("\n".join(drop_stale(read_trees(cwd))) or "no stale claim line")
            return 0
        if args.cmd in ("claim", "unclaim"):
            top = Path(git("rev-parse", "--show-toplevel", cwd=cwd))
            page = resolve_page(args.page, top, cwd)
            if args.cmd == "claim":
                print(claim(page, current_branch(top), top, datetime.now()))
            else:
                print(unclaim(page, args.branch or current_branch(top)))
            return 0
        print("\n".join(report(args.short, cwd)))
        return 0
    except (OrientError, wt.GitCommandError) as err:
        print(f"orient: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
