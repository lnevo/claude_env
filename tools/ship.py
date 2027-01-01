#!/usr/bin/env python3
"""Start, ship and land work: the scripts behind make wt, make ready, make land and make orient.

wt      a worktree for one topic, on its own branch from origin/main
ready   commit, merge main in, check, push, open or update the pull request; it never merges
land    wait for the pull request's check, merge it, watch main's run, remove the worktree
orient  who works on what: worktrees, files two of them change, open pull requests, active projects

Runs on Python 3.9, since the session-start hook may get macOS's own.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

MAIN = "origin/main"
CHECK_WAIT = 180  # seconds GitHub gets to start a run


class ShipError(Exception):
    """A step that stopped, with what to do next."""


def run(*argv: str, cwd: Path | None = None) -> str:
    done = subprocess.run(argv, cwd=cwd, capture_output=True, text=True)
    if done.returncode:
        raise ShipError(f"{' '.join(argv[:4])} failed:\n{(done.stderr or done.stdout).strip()}")
    return done.stdout.strip()


def passes(*argv: str, cwd: Path | None = None) -> bool:
    return subprocess.run(argv, cwd=cwd, capture_output=True).returncode == 0


def shown(*argv: str, cwd: Path | None = None) -> bool:
    """Runs with its output on the terminal; True when it passed."""
    sys.stdout.flush()
    return subprocess.run(argv, cwd=cwd).returncode == 0


def here() -> Path:
    return Path(run("git", "rev-parse", "--show-toplevel"))


def main_checkout() -> Path:
    return Path(run("git", "worktree", "list", "--porcelain").splitlines()[0].removeprefix("worktree "))


def worktrees() -> dict[Path, str]:
    """Each linked worktree and its branch ("" when detached)."""
    found = {}
    for block in run("git", "worktree", "list", "--porcelain").split("\n\n")[1:]:
        fields = dict(line.partition(" ")[::2] for line in block.splitlines())
        found[Path(fields["worktree"])] = fields.get("branch", "").removeprefix("refs/heads/")
    return found


def wt(topic: str) -> None:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", topic):
        raise ShipError("TOPIC is lower-case words joined by hyphens, such as TOPIC=login-form")
    folder = main_checkout() / ".claude" / "worktrees" / topic
    branch = f"agent/{topic}"
    if folder.exists():
        print(f"{folder} exists already, on {worktrees().get(folder, 'no branch')}. Work in it, or pick another topic.")
        return
    run("git", "fetch", "--quiet", "origin")
    if passes("git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"):
        run("git", "worktree", "add", str(folder), branch)
    else:
        run("git", "worktree", "add", "--no-track", "-b", branch, str(folder), MAIN)
    print(f"Work in {folder} (branch {branch})")


def attribution(kind: str) -> str:
    """The session's lines for a commit or a pull request, which the lead writes once (coordinate skill)."""
    path = main_checkout() / ".claude" / "ready-attribution.json"
    return "\n".join(json.loads(path.read_text()).get(kind, [])) if path.is_file() else ""


def unresolved(top: Path) -> list[str]:
    """Files of an unfinished merge that still hold conflict markers, or that one side deleted and nobody settled."""
    left = []
    for name in run("git", "diff", "--name-only", "--diff-filter=U", cwd=top).splitlines():
        path = top / name
        if path.is_file() and re.search(r"^(<{7} |>{7} )", path.read_text(errors="replace"), re.M):
            left.append(name)
    return left


def merge_main(top: Path) -> None:
    run("git", "fetch", "--quiet", "origin", cwd=top)
    if passes("git", "merge-base", "--is-ancestor", MAIN, "HEAD", cwd=top):
        return
    if not passes("git", "merge", "--no-edit", MAIN, cwd=top):
        names = run("git", "diff", "--name-only", "--diff-filter=U", cwd=top)
        raise ShipError(f"main conflicts with this branch in:\n{names}\nEdit those files, then run make ready again.")
    print("Merged main into the branch")


def commit(top: Path, title: str) -> None:
    left = unresolved(top)
    if left:
        raise ShipError("These files still hold conflict markers:\n" + "\n".join(left))
    run("git", "add", "--all", cwd=top)
    merging = passes("git", "rev-parse", "--verify", "--quiet", "MERGE_HEAD", cwd=top)
    if not merging and passes("git", "diff", "--cached", "--quiet", cwd=top):
        return
    if merging:
        run("git", "commit", "--no-edit", cwd=top)
    elif title:
        run("git", "commit", "-m", title, *(["-m", attribution("commit")] if attribution("commit") else []), cwd=top)
    else:
        raise ShipError('There are changes to commit: pass TITLE="..."')
    print("Committed:\n" + run("git", "show", "--first-parent", "--stat", "--format=%h %s", "HEAD", cwd=top))


def open_pr(branch: str) -> dict | None:
    found = json.loads(run("gh", "pr", "list", "--head", branch, "--state", "open", "--json", "number,url"))
    return found[0] if found else None


def ready(title: str, body_file: str) -> None:
    top = here()
    branch = run("git", "branch", "--show-current")
    if branch in ("", "main"):
        raise ShipError("make ready runs in a worktree on its own branch: make wt TOPIC=<topic>")
    body = None
    if body_file:
        path = Path(body_file).resolve()
        if top in path.parents and not passes("git", "check-ignore", "-q", str(path)):
            raise ShipError("Keep BODY_FILE outside the worktree, or it is committed with the work")
        body = path.read_text().strip()
    commit(top, title)
    merge_main(top)
    if not shown("tools/check.sh", cwd=top):
        raise ShipError("The checks failed, so nothing was pushed. Fix them and run make ready again.")
    run("git", "push", "--quiet", "--set-upstream", "origin", f"HEAD:refs/heads/{branch}")
    if body is not None and attribution("pr"):
        body += "\n\n" + attribution("pr")
    pr = open_pr(branch)
    if pr:
        if body is not None:  # the title names the whole pull request, so a fix's commit title does not replace it
            run("gh", "pr", "edit", str(pr["number"]), "--body", body)
        print(f"Updated {pr['url']}")
        return
    if not title or body is None:
        raise ShipError('Pushed. A new pull request needs TITLE="..." and BODY_FILE=<file>')
    print("Opened " + run("gh", "pr", "create", "--base", "main", "--head", branch, "--title", title, "--body", body))


def wait_for(what: str, ask):
    end = time.monotonic() + CHECK_WAIT
    while time.monotonic() < end:
        answer = ask()
        if answer:
            return answer
        time.sleep(5)
    raise ShipError(f"GitHub showed no {what} after {CHECK_WAIT} s. Is .github/workflows/check.yml on the branch?")


def checked_head(number: str, branch: str) -> str:
    """The pull request's newest commit, once it has a check.

    Just after a push GitHub may still answer with the commit before it, and that one's checks.
    """
    pushed = run("git", "ls-remote", "origin", f"refs/heads/{branch}").partition("\t")[0]
    pr = json.loads(run("gh", "pr", "view", number, "--json", "headRefOid,statusCheckRollup"))
    return pr["headRefOid"] if pr["statusCheckRollup"] and pr["headRefOid"] == pushed else ""


def land(number: str) -> None:
    pr = json.loads(run("gh", "pr", "view", number, "--json", "headRefName,state,title"))
    if pr["state"] == "OPEN":
        head = wait_for("check on the newest commit", lambda: checked_head(number, pr["headRefName"]))
        if not shown("gh", "pr", "checks", number, "--watch", "--fail-fast"):
            raise ShipError(
                f"The check failed on #{number}; nothing was merged. Fix it in its worktree, then make ready."
            )
        try:
            run("gh", "pr", "merge", number, "--merge", "--match-head-commit", head)
        except ShipError as exc:
            raise ShipError(
                f"{exc}\nFor a conflict with main, run make ready in the PR's worktree, then land it again."
            ) from exc
    elif pr["state"] != "MERGED":
        raise ShipError(f"#{number} is closed without a merge")
    print(f"Merged #{number}: {pr['title']}")
    tidy(pr["headRefName"])
    watch_main(number)


def tidy(branch: str) -> None:
    """Moves the main checkout up, then removes the merged branch and its worktree unless they hold something more."""
    root = main_checkout()
    run("git", "fetch", "--quiet", "--prune", "origin")
    if run("git", "branch", "--show-current", cwd=root) == "main":
        if not passes("git", "merge", "--ff-only", MAIN, cwd=root):
            print(f"{root} could not move up to {MAIN}; look at its git status")
    if passes("git", "merge-base", "--is-ancestor", f"refs/remotes/origin/{branch}", MAIN):
        run("git", "push", "--quiet", "origin", "--delete", branch)
    if not passes("git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"):
        return
    if not passes("git", "merge-base", "--is-ancestor", f"refs/heads/{branch}", MAIN):
        print(f"Kept the local branch {branch}: it has commits that are not on main")
        return
    for folder in [path for path, name in worktrees().items() if name == branch]:
        private = private_files(folder)
        if private:
            print(f"Kept {folder}: it holds private files git does not track: {', '.join(private)}")
            return
        if Path.cwd() == folder or folder in Path.cwd().parents:
            os.chdir(root)
        try:
            run("git", "worktree", "remove", str(folder), cwd=root)
        except ShipError as exc:
            print(f"Kept {folder}. {exc}")
            return
        print(f"Removed {folder}")
    run("git", "branch", "-D", branch, cwd=root)


def private_files(folder: Path) -> list[str]:
    """Ignored files someone wrote by hand. git worktree remove deletes ignored files without a word."""
    ignored = run(
        "git",
        "ls-files",
        "--others",
        "--ignored",
        "--exclude-standard",
        "--directory",
        "--no-empty-directory",
        cwd=folder,
    )
    return [name for name in ignored.splitlines() if re.match(r"(.*/)?(private/|\.env|credentials|[^/]+\.pem$)", name)]


def watch_main(number: str) -> None:
    sha = json.loads(run("gh", "pr", "view", number, "--json", "mergeCommit"))["mergeCommit"]["oid"]
    runs = wait_for(
        "run on main",
        lambda: json.loads(run("gh", "run", "list", "--commit", sha, "--branch", "main", "--json", "databaseId")),
    )
    for item in runs:
        if not shown("gh", "run", "watch", str(item["databaseId"]), "--exit-status", "--compact"):
            raise ShipError(f"#{number} is merged and main is RED. Fixing main comes before landing anything else.")
    print("main is green")


def orient(quick: bool) -> None:
    root = main_checkout()
    if not quick:
        run("git", "fetch", "--quiet", "origin")
    changed: dict[str, list[str]] = {}
    lines = []
    for folder, branch in worktrees().items():
        if not folder.is_dir():
            continue
        status = run("git", "status", "--porcelain", "--untracked-files=all", cwd=folder).splitlines()
        # run() strips the first line's leading space, so the path is what follows the status letters
        names = {line.strip().split(" ", 1)[-1].strip() for line in status}
        ahead = "0"
        if passes("git", "rev-parse", "--verify", "--quiet", MAIN):
            ahead = run("git", "rev-list", "--count", f"{MAIN}..HEAD", cwd=folder)
            names |= set(run("git", "diff", "--name-only", f"{MAIN}...HEAD", cwd=folder).splitlines())
        for name in names:
            changed.setdefault(name, []).append(folder.name)
        last = run("git", "log", "-1", "--format=%cr", cwd=folder)
        lines.append(f"  {folder.name} ({branch or 'detached'}): {ahead} commits, {len(status)} uncommitted, {last}")
    print("Worktrees:" if lines else "Worktrees: none")
    print("\n".join(lines), end="\n" if lines else "")
    for name, owners in sorted(changed.items()):
        if len(owners) > 1:
            print(f"  both change {name}: {', '.join(owners)}")
    pages = [
        p
        for p in sorted((root / "wiki/projects").glob("[!_]*.md"))
        if re.search(r"^Status: active", p.read_text(), re.M)
    ]
    print("Active projects: " + (", ".join(p.stem for p in pages) or "none"))
    if not quick:
        listing = "{{range .}}  #{{.number}} {{.title}} ({{.headRefName}})\n{{end}}"
        pulls = run("gh", "pr", "list", "--json", "number,title,headRefName", "--template", listing)
        print(f"Open pull requests:\n  {pulls}" if pulls else "Open pull requests: none")
    if (root / ".claude/skills/setup").is_dir():
        print("This project is not set up yet: run /setup")
    else:
        print("Start work with make wt TOPIC=<topic>; the main checkout is read-only")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    verbs = parser.add_subparsers(dest="verb", required=True)
    verbs.add_parser("wt").add_argument("topic")
    ready_args = verbs.add_parser("ready")
    ready_args.add_argument("--title", default="")
    ready_args.add_argument("--body-file", default="")
    verbs.add_parser("land").add_argument("number")
    verbs.add_parser("orient").add_argument("--quick", action="store_true")
    args = parser.parse_args()
    try:
        if args.verb == "wt":
            wt(args.topic)
        elif args.verb == "ready":
            ready(args.title, args.body_file)
        elif args.verb == "land":
            land(args.number)
        else:
            orient(args.quick)
    except ShipError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
