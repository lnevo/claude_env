#!/usr/bin/env python3
"""The coordinator's half of shipping a PR: `make land PR=N` (the lane's half is `make ready`).

    land.py N [--squash] [--poll S] [--no-watch-main] [--watch]

`make land` takes a numbered ticket in the merge queue (tools/agent/land_queue.py), starts the steps below as a
detached background job writing to LOG_DIR/<N>-t<ticket>.log, prints the ticket and the log, and returns at once
(exit 0 means queued, not merged). The job writes its exit code to <N>-t<ticket>.result; `make land-wait PR=N`
waits for it, and `make land-status` shows the queue. `--watch` (WATCH=1) runs the steps in the foreground and exits
with their code. A PR that already has a live ticket is not queued again.

Steps, in order; the first problem stops the run with one line saying why. Steps 1 to 3 run while the ticket waits
behind others; 4 and 5 only at the head of the queue:

1. The PR is open, its base is main and GitHub reports no conflict. A conflict is fixed by merging origin/main into
   the branch locally (`make sync-main`), so the merge drivers in .gitattributes run.
2. Main is not red: the newest finished push run of WORKFLOW on main did not end failure, cancelled or timed_out.
3. The required check CHECK passes on the PR's head SHA: the run waits for a check run to exist, then to finish.
   While the ticket waits, for its check or its turn, the PR is read again every poll: closed or conflicting stops;
   a new head re-targets the ticket, which keeps its place, says "head moved from <old> to <new>", waits for the
   new head's check and merges that head. A draft (one `make ready` opened with GitHub's check as its gate) is
   marked ready (`gh pr ready N`) only once that check passed, just before the merge.
4. The head of the queue (LandQueue.wait_turn): one merge at a time, first come, first served. After a wait main is
   checked again. Then `gh pr merge N --merge --match-head-commit <head>` (`--squash` only when asked; never
   --admin). The ticket is held through the end of step 5.
5. Main's push run of WORKFLOW for the merge commit, found by its full 40-character SHA, is watched to the end and
   reported.
6. After the ticket is released and the result is written (make land-wait does not wait for it), a land that merged
   with main's push run watched green runs the housekeeping (HOUSEKEEPING, each for up to HOUSEKEEPING_TIMEOUT s,
   the scripts and their folder in the main checkout, since the landed worktree may go): `worktrees.py sweep
   --landed <branch> --land-pid <this job>`, which removes the merged branch's own worktree at once when it is
   unlocked, clean, idle and on origin/main (other merged worktrees keep the sweep's grace; this job's process
   and ticket hold nothing), then `orient.py drop-stale`, which removes the Claimed lines whose worktree is gone.
   Their lines go to the land log; nothing there changes the exit code.

The background job runs with its current folder in the main checkout, so it never holds the worktree `make land`
was started from; its ticket still names that worktree, which keeps it from other sweeps while the job runs.

Exit 0 when the PR merged and main's run passed, 1 when it stopped before the merge (nothing merged), 2 for a bad
call, 4 (MAIN_RED_EXIT) when it merged and main's run ended red, 5 (UNWATCHED_EXIT) when it merged but main's run
could not be watched to the end. Every gh call goes through Lander.gh, which the tests replace.

The end is also a status portal event (tools/agent/events.py): `merge` with its commit, else `land` with its exit.

Config: $LAND_CHECK names the required check (default "check"), $LAND_WORKFLOW the workflow file (default
"check.yml"); the queue and log folders are land_queue.py's."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from land_queue import (LOG_DIR, QUEUE_DIR, LandQueue, Ticket, append_event, event_line, log_path,  # noqa: E402
                        session_name, write_result)
from ready_rules import ReadyError, main_checkout  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CHECK = os.environ.get("LAND_CHECK") or "check"
WORKFLOW = os.environ.get("LAND_WORKFLOW") or "check.yml"
GH_TIMEOUT = 60
LANDED, JOB = "{branch}", "{pid}"     # replaced by the merged branch and this job's pid in a HOUSEKEEPING step
HOUSEKEEPING = (("tools/agent/worktrees.py", "sweep", "--landed", LANDED, "--land-pid", JOB),
                ("tools/agent/orient.py", "drop-stale"))
HOUSEKEEPING_TIMEOUT = 300  # seconds per housekeeping step
POLL = 15                   # seconds between polls
REGISTER_WAIT = 600         # seconds to wait for GitHub to register a check run or a push run
RUN_WAIT = 3600             # seconds to wait for a registered run to finish
MERGED_WAIT = 120           # seconds to wait for GitHub to report the merge commit
MAIN_RED_EXIT = 4
UNWATCHED_EXIT = 5
RED = {"failure", "cancelled", "timed_out"}
SHA = re.compile(r"[0-9a-f]{40}")
MAIN_RED_RULE = ("Main red: merge nothing else until main is green again. The PR that broke it fixes forward, or "
                 "one PR reverts it.")

Gh = Callable[[list[str]], str]


class LandError(Exception):
    """A reason to stop, said in one line."""


class Refused(LandError):
    """Stopped before the merge: nothing was merged."""


def run_gh(args: list[str]) -> str:
    """gh's stdout; LandError naming the call when it fails. No prompts."""
    cwd = ROOT if ROOT.is_dir() else Path.home()
    try:
        done = subprocess.run(["gh", *args], cwd=cwd, capture_output=True, text=True, timeout=GH_TIMEOUT,
                              stdin=subprocess.DEVNULL, env={**os.environ, "GH_PROMPT_DISABLED": "1"})
    except FileNotFoundError as e:
        raise LandError("gh (the GitHub CLI) is not installed") from e
    except (OSError, subprocess.SubprocessError) as e:
        raise LandError(f"gh {' '.join(args[:2])} could not run: {e}") from e
    if done.returncode != 0:
        tail = (done.stderr.strip().splitlines() or ["no message"])[-1]
        raise LandError(f"gh {' '.join(args[:2])} failed (exit {done.returncode}): {tail}")
    return done.stdout


def as_dict(value: object, what: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise LandError(f"{what} is not a JSON object")
    return value


def as_list(value: object, what: str) -> list[dict[str, object]]:
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        raise LandError(f"{what} is not a list of objects")
    return value


@dataclass(frozen=True)
class PullRequest:
    number: int
    state: str
    head: str
    branch: str
    base: str
    mergeable: str
    draft: bool = False
    merge_state: str = ""

    @classmethod
    def parse(cls, obj: dict[str, object], number: int) -> PullRequest:
        return cls(number=number, state=str(obj.get("state", "")), head=str(obj.get("headRefOid", "")),
                   branch=str(obj.get("headRefName", "")), base=str(obj.get("baseRefName", "")),
                   mergeable=str(obj.get("mergeable", "")), draft=obj.get("isDraft") is True, merge_state=str(obj.get("mergeStateStatus", "")))


class HeadMoved(LandError):
    """The PR has a new head while its ticket waits: the land re-targets `pr`, the PR as read again."""

    def __init__(self, pr: PullRequest) -> None:
        super().__init__(f"PR #{pr.number}'s head moved to {pr.head[:12]}")
        self.pr = pr


@dataclass(frozen=True)
class Run:
    """A check run or a workflow run: whether it finished and how."""
    id: int
    status: str
    conclusion: str | None
    url: str


@dataclass
class Lander:
    gh: Gh = run_gh
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    poll: float = POLL
    queue_dir: Path = QUEUE_DIR
    checkout: Path = ROOT
    log_dir: Path | None = None         # where events.log goes; None (the tests) writes none
    out: list[str] = field(default_factory=list)
    ticket_number: int | None = None
    merged_sha: str | None = None
    merged_branch: str = ""
    main_green: bool = False            # watch_main saw main's push run green
    housekeeping: Callable[[str], list[str]] | None = None    # step 6; main() sets it, the tests may
    _last_read: float | None = field(default=None, repr=False)
    _slug: str | None = field(default=None, repr=False)

    def say(self, line: str) -> None:
        print(line, flush=True)
        self.out.append(line)

    def event(self, pr: int, code: int | None, reason: str) -> None:
        if self.log_dir is None:
            return
        try:
            append_event(event_line(time.strftime("%Y-%m-%d %H:%M:%S"), self.ticket_number, pr, code, reason),
                         self.log_dir)
        except OSError as e:
            self.say(f"events.log not written: {e}")

    def gh_json(self, args: list[str], what: str) -> object:
        try:
            return json.loads(self.gh(args))
        except ValueError as e:
            raise LandError(f"{what} is not JSON: {e}") from e

    def slug(self) -> str:
        if self._slug is None:
            obj = as_dict(self.gh_json(["repo", "view", "--json", "nameWithOwner"], "the repository"), "the repo")
            self._slug = str(obj.get("nameWithOwner", ""))
            if "/" not in self._slug:
                raise LandError(f"gh repo view named no owner/name ({self._slug!r})")
        return self._slug

    # ------------------------------------------------------------ 1. the PR

    def read_pr(self, number: int) -> PullRequest:
        obj = self.gh_json(["pr", "view", str(number), "--json",
                            "state,headRefOid,headRefName,mergeable,baseRefName,isDraft,mergeStateStatus"], f"PR #{number}")
        return PullRequest.parse(as_dict(obj, f"PR #{number}"), number)

    def check_pr(self, pr: PullRequest) -> None:
        if pr.state != "OPEN":
            raise Refused(f"PR #{pr.number} is {pr.state or 'in no known state'}, not open")
        if pr.base != "main":
            raise Refused(f"PR #{pr.number} targets {pr.base!r}, not main")
        if pr.mergeable == "CONFLICTING" or pr.merge_state == "BEHIND":  # BEHIND: main requires up-to-date branches
            raise Refused(f"PR #{pr.number} {'conflicts with' if pr.mergeable == 'CONFLICTING' else 'is behind'} main: run make sync-main in {pr.branch}'s "
                          "worktree and push with make ready (never --admin, update-branch or the web editor: merge drivers run only in a local merge)")
        if not SHA.fullmatch(pr.head):
            raise Refused(f"PR #{pr.number} has no full head SHA ({pr.head!r})")

    # ------------------------------------------------------------ 2. main red

    def check_main(self) -> None:
        runs = as_list(self.gh_json(["run", "list", "--workflow", WORKFLOW, "--branch", "main", "--event", "push",
                                     "--limit", "20", "--json", "databaseId,status,conclusion,url,headSha"],
                                    "main's push runs"), "main's push runs")
        done = [r for r in runs if r.get("status") == "completed"]
        if not done:
            self.say(f"main: no finished push run of {WORKFLOW} yet; not red")
            return
        newest = max(done, key=lambda r: int(str(r.get("databaseId", 0))))
        conclusion = str(newest.get("conclusion") or "")
        self.say(f"main: newest finished push run {newest.get('databaseId')} ended {conclusion} ({newest.get('url')})")
        if conclusion in RED:
            raise Refused(f"main is red: no merges. {MAIN_RED_RULE}")

    # ------------------------------------------------------------ 3. the check on the head

    def head_guard(self, pr: PullRequest, *, every: float = 0) -> None:
        """Read the PR again (at most once per `every` seconds): Refused when it closed or conflicts, HeadMoved
        when its head is not `pr.head`."""
        if self._last_read is not None and self.clock() - self._last_read < every:
            return
        self._last_read = self.clock()
        now = self.read_pr(pr.number)
        self.check_pr(now)
        if now.head != pr.head:
            line = f"head moved from {pr.head[:12]} to {now.head[:12]}; waiting for its check"
            self.say(line)
            self.event(pr.number, None, line)
            raise HeadMoved(now)

    def turn_guard(self, pr: PullRequest) -> None:
        """head_guard while waiting for the turn: a gh read that fails is one line and is tried again next poll."""
        try:
            self.head_guard(pr, every=self.poll)
        except (Refused, HeadMoved):
            raise
        except LandError as e:
            self._last_read = None
            self.say(f"PR #{pr.number} not read again while waiting for its turn ({e}); trying again next poll")

    def check_run(self, sha: str) -> Run | None:
        data = as_dict(self.gh_json(["api", f"repos/{self.slug()}/commits/{sha}/check-runs?check_name={CHECK}"
                                            "&per_page=100"], f"the check runs of {sha[:12]}"), "the check runs")
        runs = [r for r in as_list(data.get("check_runs") or [], "check_runs")
                if r.get("name") == CHECK and r.get("head_sha") == sha]
        if not runs:
            return None
        newest = max(runs, key=lambda r: int(str(r.get("id", 0))))
        conclusion = newest.get("conclusion")
        return Run(int(str(newest["id"])), str(newest.get("status", "")),
                   None if conclusion is None else str(conclusion), str(newest.get("html_url", "")))

    def wait(self, what: str, fetch: Callable[[], Run | None], *, guard: Callable[[], None] = lambda: None) -> Run:
        """Poll `fetch` until a run exists (REGISTER_WAIT) and then until it completes (RUN_WAIT); `guard` runs
        before every poll and raises to stop."""
        start = self.clock()
        registered: float | None = None
        said = False
        while True:
            guard()
            found = fetch()
            if found is None:
                if self.clock() - start > REGISTER_WAIT:
                    raise LandError(f"no {what} registered after {REGISTER_WAIT} s")
                if not said:
                    self.say(f"waiting for GitHub to register the {what}")
                    said = True
            else:
                if registered is None:
                    registered = self.clock()
                    self.say(f"{what}: run {found.id} {found.status} {found.url}".rstrip())
                if found.status == "completed":
                    return found
                if self.clock() - registered > RUN_WAIT:
                    raise LandError(f"the {what} ({found.url or found.id}) did not finish in {RUN_WAIT} s")
            self.sleep(self.poll)

    def wait_check(self, pr: PullRequest) -> PullRequest:
        """Wait for CHECK to pass on the PR's head, following new heads; the PR whose head passed."""
        while True:
            try:
                current = pr
                found = self.wait(f"`{CHECK}` check on {pr.head[:12]}", lambda: self.check_run(current.head),
                                  guard=lambda: self.head_guard(current))
                self.head_guard(pr)         # a push during the last poll: its check is the one to wait for
            except HeadMoved as moved:
                pr = moved.pr
                continue
            if found.conclusion != "success":
                stays = " The PR stays a draft." if pr.draft else ""
                raise Refused(f"`{CHECK}` on {pr.head[:12]} ended {found.conclusion} ({found.url}): not merging."
                              f"{stays}")
            return pr

    # ------------------------------------------------------------ 4. merge

    def merge(self, pr: PullRequest, squash: bool) -> str:
        self.gh(["pr", "merge", str(pr.number), "--squash" if squash else "--merge", "--match-head-commit", pr.head])
        start = self.clock()
        while True:
            obj = as_dict(self.gh_json(["pr", "view", str(pr.number), "--json", "state,mergeCommit"],
                                       f"PR #{pr.number}"), f"PR #{pr.number}")
            commit = obj.get("mergeCommit")
            sha = str(commit.get("oid", "")) if isinstance(commit, dict) else ""
            if obj.get("state") == "MERGED" and SHA.fullmatch(sha):
                return sha
            if self.clock() - start > MERGED_WAIT:
                raise LandError(f"gh merged PR #{pr.number} but GitHub names no merge commit after {MERGED_WAIT} s")
            self.sleep(self.poll)

    # ------------------------------------------------------------ 5. main's push run

    def push_run(self, sha: str) -> Run | None:
        if not SHA.fullmatch(sha):
            raise LandError(f"main's push run is looked up by the full 40-character SHA, not {sha!r}")
        runs = as_list(self.gh_json(["run", "list", "--workflow", WORKFLOW, "--branch", "main", "--event", "push",
                                     "--commit", sha, "--json", "databaseId,status,conclusion,url,headSha"],
                                    "main's push runs"), "main's push runs")
        mine = [r for r in runs if r.get("headSha") == sha]
        if not mine:
            return None
        newest = max(mine, key=lambda r: int(str(r.get("databaseId", 0))))
        conclusion = newest.get("conclusion")
        return Run(int(str(newest["databaseId"])), str(newest.get("status", "")),
                   str(conclusion) if conclusion else None, str(newest.get("url", "")))

    def watch_main(self, sha: str) -> int:
        try:
            found = self.wait(f"push run of {WORKFLOW} on main for {sha[:12]}", lambda: self.push_run(sha))
        except LandError as e:
            self.say(f"main's push run not watched to the end: {e}. Watch it by hand: gh run list --workflow "
                     f"{WORKFLOW} --branch main --event push --commit {sha}")
            return UNWATCHED_EXIT
        if found.conclusion == "success":
            self.say(f"main's push run {found.id} passed ({found.url})")
            return 0
        self.say(f"main's push run {found.id} ended {found.conclusion} ({found.url}). {MAIN_RED_RULE}")
        return MAIN_RED_EXIT

    # ------------------------------------------------------------ all of it

    def land(self, number: int, *, squash: bool = False, watch_main: bool = True, ticket: Path | None = None) -> int:
        """Steps 1 to 5 for PR `number` under the ticket at `ticket` (one is taken here when None)."""
        queue = LandQueue(self.queue_dir, self.say, self.sleep)
        if ticket is None:
            other = queue.live(number)
            if other is not None:
                self.say(already_queued(other))
                return 0
            held: Ticket | None = queue.take(number, session_name(), self.checkout)
        else:
            try:
                held = queue.adopt(ticket)      # the job's own PID on its ticket first
            except OSError:
                held = None
        if held is None:
            self.say(f"STOP: the ticket {ticket} is not in the merge queue. Nothing was merged.")
            return 1
        self.ticket_number = held.number
        try:
            return self._queued(queue, held, number, squash, watch_main)
        finally:
            queue.release(held)

    def _queued(self, queue: LandQueue, ticket: Ticket, number: int, squash: bool, watch_main: bool) -> int:
        try:
            ticket = queue.update(ticket, state="waiting for its check")
            pr = self.read_pr(number)
            self.check_pr(pr)
            self.check_main()
            while True:
                pr = self.wait_check(pr)
                ticket = queue.update(ticket, state="check passed, waiting for its turn")
                current = pr
                try:
                    ticket, waited = queue.wait_turn(ticket, lambda: self.turn_guard(current))
                    break
                except HeadMoved as moved:      # the ticket keeps its place and waits for the new head's check
                    pr = moved.pr
                    ticket = queue.update(ticket, state="waiting for its check")
            if waited:
                self.check_main()               # main may have moved while another land merged
            ticket = queue.update(ticket, state="merging")
            if pr.draft:
                self.gh(["pr", "ready", str(pr.number)])
                self.say(f"PR #{pr.number} marked ready: `{CHECK}` passed on {pr.head[:12]}")
        except (LandError, OSError) as e:
            self.say(f"STOP: {str(e).rstrip('.')}. Nothing was merged.")
            return 1
        try:
            sha = self.merge(pr, squash)
        except LandError as e:
            self.say(f"STOP after the merge call: {e}. Check PR #{number} on GitHub before anything else.")
            return UNWATCHED_EXIT
        self.say(f"Merged #{number}: {sha}")
        self.merged_sha, self.merged_branch = sha, pr.branch
        try:
            queue.update(ticket, state="watching main's push run")
        except OSError as e:
            self.say(f"ticket state not written: {e}")
        code = self.watch_main(sha) if watch_main else 0
        self.main_green = watch_main and code == 0
        return code

    def after_merge(self) -> None:
        """Step 6: housekeeping once a merge happened with main watched green; a line per result, never a change
        to the exit code."""
        if not (self.main_green and self.merged_branch and self.housekeeping):
            return
        try:
            lines = self.housekeeping(self.merged_branch)
        except Exception as e:  # the merge stands
            lines = [f"housekeeping not run ({type(e).__name__}: {e})"]
        for line in lines:
            self.say(line)


def run_housekeeping(branch: str, root: Path = ROOT) -> list[str]:
    """Each HOUSEKEEPING step from the checkout `root`; its output lines, and a line for a step that failed."""
    out = [f"housekeeping after the merge of {branch}:"]
    fill = {LANDED: branch, JOB: str(os.getpid())}
    for script, *args in HOUSEKEEPING:
        argv = [sys.executable, str(root / script), *(fill.get(arg, arg) for arg in args)]
        try:
            done = subprocess.run(argv, cwd=root, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  timeout=HOUSEKEEPING_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as e:
            out.append(f"  {Path(script).name}: not run to the end ({e})")
            continue
        text = (done.stdout + done.stderr).strip()
        out += [f"  {line}" for line in text.splitlines()] or [f"  {Path(script).name}: no output"]
        if done.returncode != 0:
            out.append(f"  {Path(script).name} exited {done.returncode}")
    return out


def main_root(path: Path = ROOT) -> Path:
    """The main checkout of the repo `path` is in, or `path` itself when git cannot say."""
    try:
        return main_checkout(path)
    except (ReadyError, OSError):
        return path


def already_queued(ticket: Ticket, log_dir: Path = LOG_DIR) -> str:
    return (f"#{ticket.pr} is already in the merge queue as {ticket.label()}, {ticket.state}; log: "
            f"{log_path(ticket.pr or 0, ticket.number, log_dir)}. Nothing new was queued.")


MAIN_ENDS = {0: "main green", MAIN_RED_EXIT: "main red", UNWATCHED_EXIT: "main's run not watched to the end"}


def end_reason(out: Sequence[str], code: int) -> str:
    """The events.log reason: "merged <sha>, main green" (or red, or unwatched), else the last STOP line."""
    merged = next((line for line in reversed(out) if line.startswith("Merged #")), None)
    if merged is not None:
        return f"merged {merged.rsplit(' ', 1)[-1]}, {MAIN_ENDS.get(code, f'exit {code}')}"
    stop = next((line for line in reversed(out) if line.startswith("STOP")), None)
    return stop or (out[-1] if out else "no output")


def status_event(pr: int, code: int, reason: str) -> None:
    """The land job's end in the status portal's event log: `merge` with its commit, else `land` with its exit."""
    import events
    words = reason.split()
    if len(words) > 1 and words[0] == "merged":     # merged, whether main then went green or red
        events.record("merge", reason, pr=pr, commit=words[1].rstrip(","))
    else:
        events.record("land", reason, pr=pr, exit=code)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="land.py", description="Merge one PR through the queue: open, main not red, "
                                 "check passed on the head, its turn, merge with --match-head-commit, watch main.")
    ap.add_argument("pr", type=int, help="the PR number")
    ap.add_argument("--squash", action="store_true", help="squash-merge (the coordinator's choice only)")
    ap.add_argument("--poll", type=float, default=POLL, help=f"seconds between polls (default {POLL})")
    ap.add_argument("--no-watch-main", action="store_true", help="tests only: skip watching main's push run")
    ap.add_argument("--watch", action="store_true", help="run in the foreground to the end")
    ap.add_argument("--ticket", type=Path, help=argparse.SUPPRESS)     # the background job's ticket, from detach()
    return ap


def job_args(a: argparse.Namespace, ticket: Path) -> list[str]:
    args = [str(a.pr), "--watch", "--ticket", str(ticket), "--poll", str(a.poll)]
    return args + (["--squash"] if a.squash else []) + (["--no-watch-main"] if a.no_watch_main else [])


Spawn = Callable[..., "subprocess.Popen[bytes]"]


def detach(a: argparse.Namespace, queue_dir: Path = QUEUE_DIR, log_dir: Path = LOG_DIR,
           spawn: Spawn = subprocess.Popen, checkout: Path = ROOT) -> int:
    """Take a ticket, start the land as a background job in its own session, and return once the job has put its
    own PID on the ticket. Exit 0 means queued, not merged."""
    queue = LandQueue(queue_dir, print)
    other = queue.live(a.pr)
    if other is not None:
        print(already_queued(other, log_dir))
        return 0
    ticket = queue.take(a.pr, session_name(), checkout)
    log = log_path(a.pr, ticket.number, log_dir)
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as out:
            out.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} make land PR={a.pr}: ticket {ticket.number}\n")
            out.flush()
            job = spawn([sys.executable, str(Path(__file__).resolve()), *job_args(a, ticket.path)],
                        cwd=main_root(checkout), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                        start_new_session=True)
    except BaseException:
        queue.release(ticket)
        raise
    if not queue.wait_adopted(ticket, job.pid):
        print(f"the job (PID {job.pid}) has not taken ticket {ticket.number} yet; see {log}")
    print(f"queued #{a.pr} as ticket {ticket.number} (job PID {job.pid}); log: {log}. Exit 0 means queued, not "
          f"merged: make land-status shows the queue, make land-wait PR={a.pr} waits for the result.")
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        a = parser().parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    if not a.watch:
        return detach(a)
    root = main_root()
    lander = Lander(poll=a.poll, log_dir=LOG_DIR, housekeeping=lambda branch: run_housekeeping(branch, root))
    code = lander.land(a.pr, watch_main=not a.no_watch_main, squash=a.squash, ticket=a.ticket)
    if lander.ticket_number is not None:
        try:
            write_result(a.pr, lander.ticket_number, code)
        except OSError as e:
            print(f"result not written for make land-wait: {e}")
    reason = end_reason(lander.out, code)
    lander.event(a.pr, code, reason)
    status_event(a.pr, code, reason)
    print(f"land of #{a.pr} ended with exit {code}")
    lander.after_merge()
    return code


if __name__ == "__main__":
    sys.exit(main())
