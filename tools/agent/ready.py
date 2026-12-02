#!/usr/bin/env python3
"""Ship a lane's work from its worktree: commit by name, merge main only when needed, check, push, PR.

    make ready FILES="a.py b.md" MSG="fix(x): what changed" | MSG_FILE=path [TITLE="..."]
               [BODY="..." | BODY_FILE=path] [BRANCH=agent/<agent>/<topic>] [REMOTE=1]

Run at the top of an agent worktree (under the main checkout's .claude/worktrees/) on an `agent/<agent>/<topic>`
branch. Each step stops the run with one message when it fails, and the same command runs again after a fix:

1. Refuse the main checkout, a worktree elsewhere, a subfolder, `main` and any branch not named agent/<a>/<topic>.
   BRANCH= first renames an isolation worktree's `worktree-agent-*` branch (a subagent cannot rename it itself).
   The PR title and body are checked before the long steps. BODY_FILE and MSG_FILE are .md or .txt files inside
   the worktree or the temp folders.
2. Stage the named FILES (never `git add -A`; no directories, no .env files, keys, credentials or local settings)
   and commit them with MSG and the attribution lines. The old side of a moved file (gone from disk, still in the
   index or already staged as a deletion) is staged as a deletion. A named file with no change that the branch
   already commits (a rerun after a later step failed) is skipped.
3. `git fetch origin`, then merge `origin/main` only when main changed a file the branch touches since the merge
   base. The merge is local, so the merge drivers in .gitattributes run. A conflict aborts the merge and stops:
   run `make sync-main` to resolve it.
4. Regenerate the docs index when the branch changes docs/, then the gates: the ratchets (check_mypy,
   check_habits, check_py_sizes, check_ruff, without --update) and `make static`. A gate whose script is not in
   the repo yet is skipped with a line saying so. Then the extra stage: the project's own command, READY_EXTRA in
   the Makefile (empty in the template: skipped with a line), run with `sh -c` at the worktree's top for up to
   EXTRA_TIMEOUT seconds. Its last output line is printed; a failure or a timeout stops the run before the push,
   with the last EXTRA_TAIL lines of its output. Use it for tests that a push should not wait for CI to catch,
   such as the unit tests that read a changed data file.
5. Commit the regenerated outputs that changed, by name; push HEAD to the branch's own name on origin (-u, never
   forced, never main).
6. The gate line. With REMOTE=1 and a `remote:` target in the Makefile, `make remote CMD=./tools/check.sh` runs,
   its whole output saved under LOG_DIR, and must end ALL PASSED; the PR then opens ready for review. Its end is a
   `remote` event on the status portal (tools/agent/events.py), with the branch and exit code; a failure's message
   names the failed jobs (check.sh's `FAILED:` line) and the log in its last line, and no PR opens. Without it,
   GitHub's required check is the gate and the PR opens as a draft, which `make land` marks ready once the check
   passed.
7. Open the PR with TITLE (default: MSG's first line) and BODY or BODY_FILE plus the attribution footer. When the
   branch's PR is open already, print it, and with BODY or BODY_FILE replace its description; the title stays.

It never merges: gh is called only for `pr view`, `pr create` and `pr edit <this branch's PR> --body-file`, and git
pushes only HEAD to the branch's own name. A subagent guard sees only the `make ready` command line, so this script
holds the rules its own git and gh calls need.

Attribution: the JSON file named by $READY_ATTRIBUTION, else .claude/ready-attribution.json in the main checkout
(gitignored; the coordinator writes it): {"commit": [lines], "pr": [lines]}. When $CLAUDE_CODE_BRIDGE_SESSION_ID
holds a session id, it replaces every session_<id> in those lines, so a file left from another session still gives
this session's trailer. The run prints which session it used and where it came from.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from events import record as record_event  # noqa: E402
from ready_rules import (NO_CHANGE, Attribution, ReadyError, file_problem,  # noqa: E402,F401
                         git, git_paths, lines, read_attribution, read_text_file, run)

BRANCH = re.compile(r"agent/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*")
ISOLATION_BRANCH = re.compile(r"worktree-agent-[A-Za-z0-9]+")    # the branch Claude Code gives an isolation worktree
LOG_DIR = Path(os.environ.get("READY_LOG_DIR") or Path(tempfile.gettempdir()) / "ready-logs")
WORKTREES = ".claude/worktrees"
PASS_LINE = "ALL PASSED"
DOCS_INDEX = "docs/INDEX.md"
GH_ALLOWED = {("pr", "view"), ("pr", "create"), ("pr", "edit")}
REMOTE_CMD = ("make", "remote", "CMD=./tools/check.sh")
EXTRA_TIMEOUT = 900         # seconds the extra stage (READY_EXTRA) may run
EXTRA_TAIL = 40             # its output lines shown when it fails
DRAFT_NOTE = ("GitHub's check is the gate: `make ready` ran no remote check, so this PR opened as a draft; "
              "`make land` marks it ready once `check` passed.")


@dataclass(frozen=True)
class Step:
    """One command the run makes. `needs` is the file that must exist for it to run (skipped with a line when
    missing); `outputs` are files it may rewrite, committed by name when they change."""
    name: str
    argv: tuple[str, ...]
    needs: str
    outputs: tuple[str, ...] = ()
    only_if_changed: str = ""       # run only when the branch changes a path under this prefix


REGENERATE = (
    Step("docs index", ("python3", "tools/build_docs_index.py"), "tools/build_docs_index.py", (DOCS_INDEX,),
         only_if_changed="docs/"),
)
CHECKS = (
    Step("mypy ratchet", ("python3", "tools/audit/check_mypy.py"), "tools/audit/check_mypy.py"),
    Step("habits ratchet", ("python3", "tools/audit/check_habits.py"), "tools/audit/check_habits.py"),
    Step("py sizes", ("python3", "tools/audit/check_py_sizes.py"), "tools/audit/check_py_sizes.py"),
    Step("ruff ratchet", ("python3", "tools/audit/check_ruff.py"), "tools/audit/check_ruff.py"),
    Step("make static", ("make", "static"), "tools/check.sh"),
)


@dataclass(frozen=True)
class Request:
    """What the lane asks for: the files to stage, the commit message, the PR title and body."""
    files: tuple[str, ...]
    msg: str
    title: str = ""
    body: str = ""
    branch: str = ""        # BRANCH=: renames an isolation worktree's worktree-agent-* branch
    remote: bool = False    # REMOTE=1: run the remote check before the PR opens


@dataclass(frozen=True)
class Shipped:
    pr: int
    url: str
    head: str
    log: Path | None
    gate: str
    draft: bool = False
    body_updated: bool = False


class PrView(NamedTuple):
    number: int
    url: str
    state: str
    head: str = ""          # headRefName
    draft: bool = False


GhRun = Callable[[Path, Sequence[str]], "subprocess.CompletedProcess[str]"]


def default_remote(repo: Path, log: Path) -> int:
    """REMOTE_CMD, its output streamed to the terminal and saved whole in `log`."""
    with log.open("w", encoding="utf-8") as out, subprocess.Popen(
            REMOTE_CMD, cwd=repo, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True) as proc:
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stdout.write(line)
            out.write(line)
        return proc.wait()


def default_gh(repo: Path, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["gh", *args], cwd=repo, capture_output=True, text=True,
                          env={**os.environ, "GH_PROMPT_DISABLED": "1"})


def say_line(text: str) -> None:
    print(text, flush=True)


@dataclass
class Tools:
    """The parts the tests replace: GitHub, the remote run, the steps and where logs go."""
    remote: Callable[[Path, Path], int] = default_remote
    event: Callable[..., None] = record_event
    gh_run: GhRun = default_gh
    regenerate: Sequence[Step] = REGENERATE
    checks: Sequence[Step] = CHECKS
    extra: str = ""                     # READY_EXTRA: the project's extra stage, a shell command
    extra_timeout: float = EXTRA_TIMEOUT
    log_dir: Path = LOG_DIR
    say: Callable[[str], None] = field(default=say_line)

    def gh(self, repo: Path, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        """gh for `pr view`, `pr create` and `pr edit <number> --body-file <file>` only."""
        if tuple(args[:2]) not in GH_ALLOWED:
            raise ReadyError(f"make ready does not run gh {shlex.join(args[:2])}")
        if tuple(args[:2]) == ("pr", "edit") and not (len(args) == 5 and args[2].isdigit()
                                                     and args[3] == "--body-file"):
            raise ReadyError(f"make ready runs gh pr edit only as `pr edit <number> --body-file <file>`: "
                             f"{shlex.join(args)}")
        return self.gh_run(repo, args)


def check_place(repo: Path, rename_to: str = "") -> str:
    """The branch name, once `repo` is the top of an agent worktree on an agent/<a>/<topic> branch."""
    git_dir = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-dir"))
    common = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    if git_dir == common:
        raise ReadyError("this is the main checkout; run make ready in your agent worktree")
    top = Path(git(repo, "rev-parse", "--show-toplevel")).resolve()
    if top != repo.resolve():
        raise ReadyError(f"run make ready at the top of the worktree ({top}), not in a subfolder")
    if top.parent != (common.parent / WORKTREES).resolve():
        raise ReadyError(f"{top} is not an agent worktree under {common.parent / WORKTREES}")
    current = git(repo, "branch", "--show-current")
    if rename_to and rename_to != current:
        if not ISOLATION_BRANCH.fullmatch(current):
            raise ReadyError(f"BRANCH= renames only an isolation worktree's worktree-agent-* branch, not {current}")
        check_branch(rename_to)
        if lines(git(repo, "branch", "--list", rename_to)) or lines(
                git(repo, "ls-remote", "--heads", "origin", rename_to)):
            raise ReadyError(f"branch {rename_to} already exists here or on origin; pick another BRANCH=")
        git(repo, "branch", "-m", rename_to)
        current = rename_to
    return check_branch(current)


def check_branch(branch: str) -> str:
    if branch == "main":
        raise ReadyError("the branch is main; make ready ships agent/<agent>/<topic> branches only")
    if not BRANCH.fullmatch(branch):
        hint = "; pass BRANCH=agent/<agent>/<topic> to rename it" if ISOLATION_BRANCH.fullmatch(branch) else ""
        raise ReadyError(f"branch {branch or '(detached)'} is not agent/<agent>/<topic>{hint}")
    return branch


def branch_files(repo: Path) -> set[str]:
    """The files the branch's commits change since its merge base with origin/main (empty when there is none)."""
    try:
        base = git(repo, "merge-base", "HEAD", "origin/main")
    except ReadyError:
        return set()
    return set(git_paths(repo, "diff", "--name-only", base, "HEAD"))


def commit(repo: Path, paths: Sequence[str], message: str, attribution: Attribution) -> None:
    """Stage `paths` by name and commit. A path gone from disk but still in the index is the old side of a move or
    a deletion: `git add` stages its removal. A path gone from both is a deletion already staged; it is left as is."""
    env = {**os.environ, "GIT_LITERAL_PATHSPECS": "1"}
    indexed = set(git_paths(repo, "ls-files", "--cached", "--", *paths)) if paths else set()
    to_add = [p for p in paths if (repo / p).exists() or os.path.normpath(p) in indexed]
    if to_add:
        run(repo, "git", "add", "--", *to_add, env=env)
    text = message.rstrip() + "\n\n" + "\n".join(attribution.commit) + "\n"
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write(text)
    try:
        git(repo, "commit", "-q", "-F", f.name)
    finally:
        os.unlink(f.name)


def stage_and_commit(repo: Path, req: Request, attribution: Attribution) -> None:
    named = {os.path.normpath(p) for p in req.files}
    extra = sorted(set(git_paths(repo, "diff", "--cached", "--name-only")) - named)
    if extra:
        raise ReadyError(f"already staged but not in FILES: {' '.join(extra)}; name them or unstage them")
    problems = {p: why for p in req.files if (why := file_problem(repo, p))}
    committed = branch_files(repo)
    problems = {p: why for p, why in problems.items() if not (why == NO_CHANGE and os.path.normpath(p) in committed)}
    if problems:
        raise ReadyError("FILES:\n  " + "\n  ".join(f"{p}: {why}" for p, why in problems.items()))
    named = {n for n in named if lines(git(repo, "status", "--porcelain", "--", n))}
    if not named:
        return
    if not req.msg.strip():
        raise ReadyError('MSG="..." is needed to commit FILES')
    commit(repo, sorted(named), req.msg, attribution)


def merge_main_if_needed(repo: Path, say: Callable[[str], None]) -> bool:
    """Merge origin/main when main changed a file this branch touches since the merge base; True when merged."""
    git(repo, "fetch", "-q", "origin")
    base = git(repo, "merge-base", "HEAD", "origin/main")
    on_main = set(git_paths(repo, "diff", "--name-only", base, "origin/main"))
    both = sorted(on_main & set(git_paths(repo, "diff", "--name-only", base, "HEAD")))
    if not both:
        say("main has no change to a file this branch touches; no merge")
        return False
    say(f"merging origin/main: main changed {', '.join(both[:5])}{' ...' if len(both) > 5 else ''}")
    done = subprocess.run(["git", "merge", "--no-edit", "origin/main"], cwd=repo, capture_output=True, text=True)
    if done.returncode != 0:
        conflicts = git_paths(repo, "diff", "--name-only", "--diff-filter=U")
        subprocess.run(["git", "merge", "--abort"], cwd=repo, capture_output=True)
        detail = f"; conflicts in: {' '.join(conflicts)}" if conflicts else f":\n{done.stdout}{done.stderr}"
        raise ReadyError("merging origin/main failed and was aborted" + detail + "; resolve with make sync-main")
    return True


def run_steps(repo: Path, steps: Sequence[Step], touched: set[str], say: Callable[[str], None]) -> list[str]:
    """Run each step whose script exists; the outputs of the ones that ran."""
    outputs: list[str] = []
    for step in steps:
        if step.only_if_changed and not any(p.startswith(step.only_if_changed) for p in touched):
            continue
        if not (repo / step.needs).exists():
            say(f"{step.name}: skipped, {step.needs} is not in this repo yet")
            continue
        say(f"{step.name}: {shlex.join(step.argv)}")
        done = subprocess.run(step.argv, cwd=repo, capture_output=True, text=True)
        if done.returncode != 0:
            tail = (done.stdout + done.stderr).strip()[-4000:]
            raise ReadyError(f"{step.name} failed ({done.returncode}):\n{tail}")
        outputs.extend(step.outputs)
    return outputs


def run_extra(repo: Path, command: str, timeout: float, say: Callable[[str], None]) -> None:
    """The extra stage: READY_EXTRA through `sh -c`; skipped with a line when unset."""
    if not command.strip():
        say("extra stage: skipped, READY_EXTRA is not set in the Makefile")
        return
    say(f"extra stage: {command} (READY_EXTRA, up to {timeout:g} s)")
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as log:
        proc = subprocess.Popen(["sh", "-c", command], cwd=repo, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code: int | None = proc.wait(timeout=timeout)     # the shell itself, not whatever it left running
        except subprocess.TimeoutExpired:
            code = None
            try:
                os.killpg(proc.pid, signal.SIGKILL)     # its whole process group
            except OSError:                             # gone already, or a group macOS will not signal
                proc.kill()
            proc.wait()
        log.seek(0)
        out = log.read().strip().splitlines()[-EXTRA_TAIL:]
    if code is None:
        raise ReadyError(f"extra stage timed out after {timeout:g} s: {command}\n" + "\n".join(out))
    if code != 0:
        raise ReadyError(f"extra stage failed ({code}): {command}\n" + "\n".join(out))
    say(f"extra stage: passed{': ' + out[-1] if out else ''}")


def push(repo: Path, branch: str) -> None:
    """HEAD to the branch's own name on origin; never main, never forced."""
    check_branch(branch)
    git(repo, "push", "-q", "-u", "origin", f"HEAD:refs/heads/{branch}")


def has_remote_target(repo: Path) -> bool:
    try:
        text = (repo / "Makefile").read_text(encoding="utf-8")
    except OSError:
        return False
    return re.search(r"^remote:", text, re.M) is not None


def remote_run(repo: Path, tools: Tools, branch: str, head: str) -> Path:
    tools.log_dir.mkdir(parents=True, exist_ok=True)
    log = tools.log_dir / f"{branch.replace('/', '-')}-{head[:12]}.log"
    tools.say(f"{time.strftime('%H:%M')} {shlex.join(REMOTE_CMD)} (log: {log})")
    code = tools.remote(repo, log)
    tools.event("remote", f"remote check exit {code}", branch=branch, exit=code)
    text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
    if code != 0 or PASS_LINE not in (line.strip() for line in text.splitlines()):
        failed = next((line.strip()[len("FAILED:"):].strip() for line in reversed(text.splitlines())
                       if line.startswith("FAILED:")), "")
        raise ReadyError(f"the remote run did not end {PASS_LINE} (exit {code}); failed: {failed or 'no job named'}; "
                         f"log: {log}")
    return log


def pr_view(repo: Path, tools: Tools, branch: str) -> PrView | None:
    view = tools.gh(repo, ["pr", "view", branch, "--json", "number,url,state,headRefName,isDraft"])
    if view.returncode != 0:
        return None
    try:
        data = json.loads(view.stdout)
        return PrView(int(data["number"]), str(data["url"]), str(data["state"]), str(data.get("headRefName", "")),
                      bool(data.get("isDraft", False)))
    except (ValueError, KeyError, TypeError) as exc:
        raise ReadyError(f"gh pr view gave no number, url and state: {view.stdout.strip()}") from exc


def open_pr_of(repo: Path, tools: Tools, branch: str) -> PrView | None:
    """The branch's open PR, or None. ReadyError when gh names a PR whose head is another branch."""
    found = pr_view(repo, tools, branch)
    if not (found and found.state == "OPEN"):
        return None
    if found.head and found.head != branch:
        raise ReadyError(f"gh pr view {branch} found PR #{found.number} for {found.head}; make ready leaves it alone")
    return found


def pr_body(req: Request, attribution: Attribution, draft: bool = False) -> str:
    if not req.body.strip():
        raise ReadyError('BODY="..." or BODY_FILE=path is needed to open the PR')
    body = req.body.rstrip() + "\n" + (f"\n{DRAFT_NOTE}\n" if draft else "")
    return body + "\n" + "\n".join(attribution.pr) + "\n"


def pr_title(req: Request) -> str:
    title = req.title.strip() or next(iter(req.msg.strip().splitlines()), "")
    if not title:
        raise ReadyError('TITLE="..." (or MSG) is needed to open the PR')
    return title


def gh_with_body(repo: Path, tools: Tools, body: str, args: Sequence[str],
                 after: Sequence[str] = ()) -> subprocess.CompletedProcess[str]:
    """gh `args` --body-file <a temp file holding body> `after`."""
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
        f.write(body)
    try:
        return tools.gh(repo, [*args, "--body-file", f.name, *after])
    finally:
        os.unlink(f.name)


def open_pr(repo: Path, tools: Tools, req: Request, branch: str, attribution: Attribution,
            draft: bool) -> tuple[int, str, bool]:
    """(number, url, whether an open PR's description was replaced)."""
    found = open_pr_of(repo, tools, branch)
    if found:
        tools.say(f"PR #{found.number} is already open: {found.url}")
        if not req.body.strip():
            return found.number, found.url, False
        done = gh_with_body(repo, tools, pr_body(req, attribution, found.draft), ["pr", "edit", str(found.number)])
        if done.returncode != 0:
            raise ReadyError(f"gh pr edit failed:\n{done.stdout}{done.stderr}")
        tools.say(f"PR #{found.number}: description replaced with BODY/BODY_FILE")
        return found.number, found.url, True
    made = gh_with_body(repo, tools, pr_body(req, attribution, draft),
                        ["pr", "create", "--base", "main", "--head", branch, "--title", pr_title(req)],
                        ["--draft"] if draft else [])
    if made.returncode != 0:
        raise ReadyError(f"gh pr create failed:\n{made.stdout}{made.stderr}")
    created = pr_view(repo, tools, branch)
    if not created:
        raise ReadyError("the PR was created but gh pr view cannot find it")
    return created.number, created.url, False


def choose_gate(repo: Path, req: Request) -> tuple[str, bool]:
    """(the gate's one line, whether the PR opens as a draft). The line starts "remote" when the remote run runs."""
    if req.remote:
        if not has_remote_target(repo):
            raise ReadyError("REMOTE=1 needs a `remote:` target in the Makefile (the optional remote runner)")
        return f"remote: REMOTE=1 runs {shlex.join(REMOTE_CMD)}", False
    return "GitHub gate: no remote run; the PR opens as a draft and make land marks it ready once `check` passed", True


def ready(repo: Path, req: Request, tools: Tools | None = None) -> Shipped:
    tools = tools or Tools()
    say = tools.say
    branch = check_place(repo, req.branch)
    attribution = read_attribution(repo)
    say(attribution.source)
    if not open_pr_of(repo, tools, branch):     # check the PR text before the long steps
        pr_title(req)
        pr_body(req, attribution)
    if req.remote and not has_remote_target(repo):
        choose_gate(repo, req)
    stage_and_commit(repo, req, attribution)
    merge_main_if_needed(repo, say)
    base = git(repo, "merge-base", "HEAD", "origin/main")
    touched = set(git_paths(repo, "diff", "--name-only", base, "HEAD"))
    if not touched:
        raise ReadyError("the branch has no change against origin/main; nothing to ship")
    outputs = run_steps(repo, tools.regenerate, touched, say)
    run_steps(repo, tools.checks, touched, say)
    run_extra(repo, tools.extra, tools.extra_timeout, say)
    changed = [p for p in dict.fromkeys(outputs) if lines(git(repo, "status", "--porcelain", "--", p))]
    if changed:
        commit(repo, changed, "chore: regenerate " + ", ".join(changed), attribution)
    dirty = lines(git(repo, "status", "--porcelain", "--untracked-files=no"))
    if dirty:
        say("left uncommitted (not in FILES): " + " ".join(d[3:] for d in dirty))
    push(repo, branch)
    head = git(repo, "rev-parse", "HEAD")
    gate, draft = choose_gate(repo, req)
    say(gate)
    log = remote_run(repo, tools, branch, head) if gate.startswith("remote") else None
    number, url, updated = open_pr(repo, tools, req, branch, attribution, draft)
    return Shipped(number, url, head, log, gate, draft, updated)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--files", default="", help="the files to stage, separated by spaces")
    parser.add_argument("--msg", default="", help="the commit message")
    parser.add_argument("--msg-file", default="", help="a .md or .txt file holding the commit message")
    parser.add_argument("--title", default="", help="the PR title (default: the first line of --msg)")
    parser.add_argument("--body", default="", help="the PR body")
    parser.add_argument("--body-file", default="", help="a .md or .txt file holding the PR body")
    parser.add_argument("--branch", default="", help="agent/<agent>/<topic>: rename an isolation worktree's branch")
    parser.add_argument("--remote", action="store_true", help="run the optional remote check first (REMOTE=1)")
    parser.add_argument("--extra", default="", help="the extra stage's shell command (READY_EXTRA in the Makefile)")
    args = parser.parse_args(argv)
    try:
        if args.msg and args.msg_file:
            raise ReadyError("give MSG or MSG_FILE, not both")
        if args.body and args.body_file:
            raise ReadyError("give BODY or BODY_FILE, not both")
        msg = read_text_file(Path.cwd(), args.msg_file, "MSG_FILE") if args.msg_file else args.msg
        body = read_text_file(Path.cwd(), args.body_file, "BODY_FILE") if args.body_file else args.body
        shipped = ready(Path.cwd(), Request(tuple(args.files.split()), msg, args.title, body, args.branch,
                                            args.remote), Tools(extra=args.extra))
    except (OSError, ReadyError) as exc:
        print(f"make ready: {exc}", file=sys.stderr)
        return 1
    print(f"PR #{shipped.pr} {shipped.url}{' (draft)' if shipped.draft else ''}"
          f"{' (description replaced)' if shipped.body_updated else ''}")
    print(f"head {shipped.head}")
    print(f"gate {shipped.gate}")
    print(f"remote log {shipped.log if shipped.log else '(none: no remote run)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
