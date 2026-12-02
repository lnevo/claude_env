#!/usr/bin/env python3
"""Triage a /code-review's findings: one headless, read-only finding-verifier per finding, then one fix brief.

    triage.py PR --findings FILE [--out DIR] [--jobs N] [--timeout S]

`make triage PR=N FINDINGS=<file>` is the coordinator's way to verify review findings: only CONFIRMED ones are fixed.
FILE holds the findings as a JSON list of {file, line, summary, failure_scenario, severity}. The run:

1. Reads the PR's head branch and full SHA (`gh pr view`), fetches that branch once, checks that the SHA is a commit
   here, and checks it out in a detached worktree in a temporary folder, removed when the run ends.
2. Writes each finding's prompt to DIR/prompt-NN.md and starts one headless `claude -p --agent <agent>` per finding,
   the prompt file on stdin and its cwd in that worktree: at most TRIAGE_JOBS at once, each with a timeout,
   --max-turns and --max-budget-usd. The only tools are Read, Grep and Glob: no Bash, so text from the PR cannot
   make a verifier write a file or run a command. Before each start it counts the `claude` processes on the
   machine, leaving out this run's own ancestors (the starting session), and waits while they are at or above the
   session cap less one, so the starting session, the others and the verifiers stay within the cap; a finding that
   waits longer than TRIAGE_MAX_WAIT seconds (default 1800) is not verified. Both defaults follow one setting, the
   session cap: CLAUDE_SESSION_CAP, else SESSION_CAP (keep it equal to the cap in AGENTS.md, "Subagents").
   TRIAGE_JOBS defaults to the cap less one, at most 3.
3. Writes to DIR (default ~/.cache/claude-triage/<PR>/): one JSON per finding (the finding, the verdict, the evidence
   text, cost and duration), summary.json, and fix-brief.md: CONFIRMED findings with evidence and fix, PLAUSIBLE ones
   marked "check against the code", WRONG ones with a one-line reason, the verifiers that errored or timed out as
   "not verified", and the total cost. It prints the brief's path and the counts.

Config: TRIAGE_AGENT names the verifier agent (default finding-verifier); TRIAGE_CLAUDE is the command that starts
Claude Code, split like a shell line (default `claude`).

Exit 0 when every finding got a verdict, 1 when one or more are not verified, 2 for a bad call or when the PR, the
fetch, the head SHA, the verifier worktree or the findings cannot be read. It starts Claude processes, so it is the
coordinator's, not a subagent's.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterator, Literal

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = Path.home() / ".cache" / "claude-triage"
SESSION_CAP = 8             # Claude sessions on this machine: the cap in AGENTS.md; $CLAUDE_SESSION_CAP overrides
MAX_JOBS = 3
DEFAULT_AGENT = "finding-verifier"
DEFAULT_TIMEOUT = 300
MAX_TURNS = 12
MAX_BUDGET_USD = 0.75
GH_TIMEOUT = 60
CAP_POLL = 15.0
DEFAULT_MAX_WAIT = 1800
KILL_GRACE = 10
# No Bash: the prompt holds finding text from the PR, and `git show --output=` or `git grep -O` would write or run.
VERIFIER_TOOLS = ["Read", "Grep", "Glob"]
Verdict = Literal["CONFIRMED", "PLAUSIBLE", "WRONG", "NOT VERIFIED"]
NOT_VERIFIED: Literal["NOT VERIFIED"] = "NOT VERIFIED"
VERDICTS: dict[str, Verdict] = {"CONFIRMED": "CONFIRMED", "PLAUSIBLE": "PLAUSIBLE", "WRONG": "WRONG"}
VERDICT_WORD = re.compile(r"\W*(CONFIRMED|PLAUSIBLE|WRONG)\b")  # matched at the start of the first line only


class TriageError(Exception):
    """A problem that stops the run before any verifier starts."""


@dataclass(frozen=True)
class Finding:
    file: str
    line: int | str
    summary: str
    failure_scenario: str = ""
    severity: str = ""


@dataclass(frozen=True)
class Head:
    branch: str
    sha: str


@dataclass
class Result:
    finding: Finding
    verdict: Verdict
    text: str = ""
    reason: str = ""
    cost_usd: float = 0.0
    duration_s: float = 0.0
    num_turns: int = 0


@dataclass(frozen=True)
class Run:
    """What one `claude -p` call returned: its exit code, stdout and stderr, or the timeout."""
    code: int
    out: str
    err: str
    timed_out: bool = False


def load_findings(data: object) -> list[Finding]:
    if not isinstance(data, list):
        raise TriageError("the findings must be a JSON list")
    found = []
    for i, item in enumerate(data, 1):
        if not isinstance(item, dict) or not item.get("file") or not item.get("summary"):
            raise TriageError(f"finding {i} needs at least file and summary")
        found.append(Finding(file=str(item["file"]), line=item.get("line", ""), summary=str(item["summary"]),
                             failure_scenario=str(item.get("failure_scenario", "")),
                             severity=str(item.get("severity", ""))))
    return found


def prompt_for(finding: Finding, head: Head) -> str:
    return (
        "Verify this one /code-review finding against the PR's code.\n"
        f"The working tree is the PR's head: branch {head.branch} at {head.sha}, checked out read-only. Read its "
        "files with Read, Grep and Glob; there is no shell. Submodules and gitignored files are not in it.\n\n"
        f"File: {finding.file}\nLine: {finding.line}\nSeverity: {finding.severity}\n"
        f"Summary: {finding.summary}\nFailure scenario: {finding.failure_scenario}\n\n"
        "Answer CONFIRMED, PLAUSIBLE or WRONG on the first line, then file:line evidence and the smallest fix.")


def claude_command(agent: str = "", claude: str = "") -> list[str]:
    """The headless verifier call; the prompt goes on stdin. TRIAGE_CLAUDE and TRIAGE_AGENT replace the defaults."""
    base = shlex.split(claude or os.environ.get("TRIAGE_CLAUDE") or "claude")
    return [*base, "-p", "--agent", agent or os.environ.get("TRIAGE_AGENT") or DEFAULT_AGENT,
            "--output-format", "json",
            "--permission-mode", "dontAsk", "--allowedTools", *VERIFIER_TOOLS, "--max-turns", str(MAX_TURNS),
            "--max-budget-usd", str(MAX_BUDGET_USD), "--no-session-persistence"]


def run_process(argv: list[str], timeout: float, cwd: Path = ROOT, prompt: Path | None = None) -> Run:
    """Run argv from cwd in its own process group; kill the whole group at the timeout, so a child holding the pipes
    open cannot keep the run waiting. macOS has no `timeout` command."""
    try:
        stdin = prompt.open(encoding="utf-8") if prompt is not None else None
    except OSError as exc:
        return Run(code=127, out="", err=f"could not read the prompt file {prompt}: {exc}")
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdin=stdin if stdin is not None else subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    except OSError as exc:
        return Run(code=127, out="", err=f"could not start {argv[0]}: {exc}")
    finally:
        if stdin is not None:
            stdin.close()
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            out, err = proc.communicate(timeout=KILL_GRACE)
        except subprocess.TimeoutExpired:
            out, err = "", ""
        return Run(code=proc.returncode if proc.returncode is not None else -9, out=out, err=err, timed_out=True)
    return Run(code=proc.returncode, out=out, err=err)


def first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


def parse_verdict(finding: Finding, run: Run, elapsed: float, timeout: float) -> Result:
    if run.timed_out:
        return Result(finding, NOT_VERIFIED, reason=f"timed out after {timeout:.0f} s", duration_s=elapsed)
    try:
        data = json.loads(run.out)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        tail = first_line(run.err) or first_line(run.out) or "no output"
        return Result(finding, NOT_VERIFIED, reason=f"exit {run.code}, no JSON result: {tail[:200]}",
                      duration_s=elapsed)
    text = str(data.get("result") or "")
    cost = float(data.get("total_cost_usd") or 0.0)
    turns = int(data.get("num_turns") or 0)
    duration = float(data.get("duration_ms") or elapsed * 1000) / 1000
    if data.get("is_error") or run.code != 0:
        reason = f"exit {run.code}, {data.get('subtype') or 'error'}: {first_line(text)[:200]}".rstrip(": ")
        return Result(finding, NOT_VERIFIED, text=text, reason=reason, cost_usd=cost, duration_s=duration,
                      num_turns=turns)
    match = VERDICT_WORD.match(first_line(text))
    if not match:
        return Result(finding, NOT_VERIFIED, text=text, reason="no verdict on the first line", cost_usd=cost,
                      duration_s=duration, num_turns=turns)
    return Result(finding, VERDICTS[match.group(1)], text=text, cost_usd=cost, duration_s=duration, num_turns=turns)


def verify(finding: Finding, head: Head, timeout: float, prompt_file: Path, tree: Path = ROOT,
           start: Callable[[list[str], float, Path, Path], Run] = run_process) -> Result:
    """One verifier: the prompt written to `prompt_file`, then the headless call with that file on stdin."""
    prompt_file.parent.mkdir(parents=True, exist_ok=True)
    prompt_file.write_text(prompt_for(finding, head), encoding="utf-8")
    began = time.monotonic()
    run = start(claude_command(), timeout, tree, prompt_file)
    return parse_verdict(finding, run, time.monotonic() - began, timeout)


def count_claude(ps_out: str, me: int) -> int:
    """From `ps -axo pid=,ppid=,comm=` output, the `claude` processes that are not `me` or one of its ancestors."""
    parent: dict[int, int] = {}
    names: dict[int, str] = {}
    for line in ps_out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            pid = int(parts[0])
            parent[pid], names[pid] = int(parts[1]), os.path.basename(parts[2].strip())
    mine: set[int] = set()
    pid = me
    while pid and pid not in mine:
        mine.add(pid)
        pid = parent.get(pid, 0)
    return sum(1 for pid, name in names.items() if name == "claude" and pid not in mine)


def running_claude() -> int:
    """How many `claude` processes run on this machine (sessions, subagent hosts and headless runs), leaving out
    the session that started this run."""
    try:
        out = subprocess.run(["ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return 0
    return count_claude(out, os.getpid())


class SessionCap:
    """Waits before each start while the count of Claude processes is at or above the cap, for at most max_wait
    seconds. The lock makes the check and the start one step, so two workers never both take the last place."""

    def __init__(self, cap: int, count: Callable[[], int] = running_claude,
                 sleep: Callable[[float], None] = time.sleep, poll: float = CAP_POLL, settle: float = 0.5,
                 max_wait: float = DEFAULT_MAX_WAIT, clock: Callable[[], float] = time.monotonic) -> None:
        self.cap, self.count, self.sleep, self.poll, self.settle = cap, count, sleep, poll, settle
        self.max_wait, self.clock = max_wait, clock
        self.lock = threading.Lock()

    def wait(self, label: str, since: float | None = None) -> bool:
        """True when a place is free; False once max_wait seconds have passed since `since` (default: now)."""
        began = self.clock() if since is None else since
        while True:
            now = self.count()
            if now < self.cap:
                return True
            if self.clock() - began >= self.max_wait:
                return False
            print(f"triage: {now} Claude processes running, cap {self.cap}; {label} waits", flush=True)
            self.sleep(self.poll)


def run_all(findings: list[Finding], work: Callable[[Finding], Result], jobs: int, cap: SessionCap) -> list[Result]:
    """Run work on each finding, at most `jobs` at once, each start held behind the session cap."""

    def one(index: int, finding: Finding) -> Result:
        label = f"finding {index} ({finding.file}:{finding.line})"
        since = cap.clock()  # time queued behind another worker's wait counts too
        with cap.lock:
            if not cap.wait(label, since):
                result = Result(finding, NOT_VERIFIED, reason=f"waited {cap.max_wait:.0f} s at the session cap of "
                                                              f"{cap.cap} Claude processes")
                print(f"triage: {label}: {result.verdict} - {result.reason}", flush=True)
                return result
            started = threading.Event()
            box: list[Result] = []

            def go() -> None:
                started.set()
                box.append(work(finding))

            thread = threading.Thread(target=go)
            thread.start()
            started.wait()
            time.sleep(cap.settle)  # give the process time to show in ps before the next count
        thread.join()
        result = box[0] if box else Result(finding, NOT_VERIFIED, reason="the verifier raised an error")
        print(f"triage: {label}: {result.verdict}{' - ' + result.reason if result.reason else ''}", flush=True)
        return result

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        return list(pool.map(lambda pair: one(*pair), enumerate(findings, 1)))


def evidence(result: Result) -> str:
    """The verdict text after its first line."""
    lines = result.text.strip().splitlines()
    return "\n".join(lines[1:]).strip() if lines else ""


def one_line_reason(result: Result) -> str:
    rest = first_line(evidence(result)) or first_line(result.text)
    return rest if len(rest) <= 240 else rest[:237] + "..."


def where(finding: Finding) -> str:
    return f"{finding.file}:{finding.line}" if str(finding.line) else finding.file


def brief(pr: int, head: Head, results: list[Result]) -> str:
    by: dict[str, list[Result]] = {v: [r for r in results if r.verdict == v]
                                   for v in ("CONFIRMED", "PLAUSIBLE", "WRONG", NOT_VERIFIED)}
    total = sum(r.cost_usd for r in results)
    out = [f"# Fix brief for PR #{pr}", "",
           f"Head {head.branch} at {head.sha}. {len(results)} findings: {len(by['CONFIRMED'])} confirmed, "
           f"{len(by['PLAUSIBLE'])} plausible, {len(by['WRONG'])} wrong, {len(by[NOT_VERIFIED])} not verified.", ""]
    out += ["## Confirmed: fix these", ""]
    for r in by["CONFIRMED"]:
        out += [f"### {where(r.finding)}: {r.finding.summary}", "", evidence(r) or "(no evidence text)", ""]
    if not by["CONFIRMED"]:
        out += ["None.", ""]
    out += ["## Plausible: check against the code", ""]
    for r in by["PLAUSIBLE"]:
        out += [f"### {where(r.finding)}: {r.finding.summary}", "", "Check against the code.", "",
                evidence(r) or "(no evidence text)", ""]
    if not by["PLAUSIBLE"]:
        out += ["None.", ""]
    out += ["## Wrong: no change", ""]
    out += [f"- {where(r.finding)}: {r.finding.summary} ({one_line_reason(r)})" for r in by["WRONG"]] or ["None."]
    out += ["", "## Not verified", ""]
    out += [f"- {where(r.finding)}: {r.finding.summary} ({r.reason})" for r in by[NOT_VERIFIED]] or ["None."]
    out += ["", f"Total cost: ${total:.2f}.", ""]
    return "\n".join(out)


def write_outputs(out_dir: Path, pr: int, head: Head, results: list[Result]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("finding-*.json"):
        old.unlink()
    for i, r in enumerate(results, 1):
        (out_dir / f"finding-{i:02d}.json").write_text(json.dumps(asdict(r), indent=1) + "\n")
    counts = {v: sum(1 for r in results if r.verdict == v) for v in ("CONFIRMED", "PLAUSIBLE", "WRONG", NOT_VERIFIED)}
    summary = {"pr": pr, "branch": head.branch, "sha": head.sha, "counts": counts,
               "total_cost_usd": round(sum(r.cost_usd for r in results), 4),
               "findings": [{"file": r.finding.file, "line": r.finding.line, "verdict": r.verdict,
                             "reason": r.reason, "cost_usd": r.cost_usd, "duration_s": r.duration_s}
                            for r in results]}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    path = out_dir / "fix-brief.md"
    path.write_text(brief(pr, head, results))
    return path


def pr_head(pr: int) -> Head:
    try:
        done = subprocess.run(["gh", "pr", "view", str(pr), "--json", "headRefName,headRefOid"], cwd=ROOT,
                              capture_output=True, text=True, timeout=GH_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as exc:
        raise TriageError(f"gh pr view {pr} failed: {exc}") from exc
    if done.returncode != 0:
        raise TriageError(f"gh pr view {pr} failed: {first_line(done.stderr)}")
    data = json.loads(done.stdout)
    return Head(branch=str(data["headRefName"]), sha=str(data["headRefOid"]))


def fetch(head: Head, repo: Path = ROOT) -> None:
    """Fetch the PR's branch and check that its head SHA is a commit here; TriageError when it is not."""
    try:
        done = subprocess.run(["git", "fetch", "origin", head.branch], cwd=repo, capture_output=True, text=True,
                              timeout=GH_TIMEOUT)
        if done.returncode != 0:
            raise TriageError(f"git fetch origin {head.branch} failed: {first_line(done.stderr)}")
        got = subprocess.run(["git", "rev-parse", f"origin/{head.branch}"], cwd=repo, capture_output=True,
                             text=True, timeout=GH_TIMEOUT).stdout.strip()
        known = subprocess.run(["git", "cat-file", "-e", f"{head.sha}^{{commit}}"], cwd=repo, capture_output=True,
                               text=True, timeout=GH_TIMEOUT).returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        raise TriageError(f"git fetch origin {head.branch} failed: {exc}") from exc
    if not known:
        raise TriageError(f"the PR's head {head.sha} is not a commit here after git fetch origin {head.branch}")
    if got != head.sha:
        print(f"triage: origin/{head.branch} is {got or 'missing'}, not the PR's head {head.sha}; the verifiers read "
              f"a worktree at {head.sha}", flush=True)


@contextmanager
def verifier_tree(sha: str, repo: Path = ROOT) -> Iterator[Path]:
    """A detached worktree of `repo` at `sha` in a temporary folder, removed (with `git worktree prune`) on exit."""
    parent = Path(tempfile.mkdtemp(prefix="claude-triage-"))
    tree = parent / "tree"
    try:
        done = subprocess.run(["git", "worktree", "add", "--detach", str(tree), sha], cwd=repo, capture_output=True,
                              text=True, timeout=GH_TIMEOUT)
        if done.returncode != 0:
            raise TriageError(f"git worktree add --detach at {sha} failed: {first_line(done.stderr)}")
        yield tree
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(tree)], cwd=repo, capture_output=True,
                       timeout=GH_TIMEOUT)
        shutil.rmtree(parent, ignore_errors=True)
        subprocess.run(["git", "worktree", "prune"], cwd=repo, capture_output=True, timeout=GH_TIMEOUT)


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def cap_defaults(sessions: int) -> tuple[int, int]:
    """(verifiers at once, the process count each start waits below) for a cap of `sessions` Claude sessions. The
    count leaves out the starting session, so it may reach the cap less one."""
    others = max(1, sessions - 1)
    return min(MAX_JOBS, others), others


def main(argv: list[str] | None = None, repo: Path = ROOT) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("pr", type=int)
    ap.add_argument("--findings", type=Path, required=True, help="the /code-review findings JSON")
    ap.add_argument("--out", type=Path, help="output folder (default ~/.cache/claude-triage/<PR>)")
    jobs, waits_below = cap_defaults(env_int("CLAUDE_SESSION_CAP", SESSION_CAP))
    ap.add_argument("--jobs", type=int, default=env_int("TRIAGE_JOBS", jobs))
    ap.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="seconds per verifier")
    args = ap.parse_args(argv)
    try:
        findings = load_findings(json.loads(args.findings.read_text()))
        head = pr_head(args.pr)
        fetch(head, repo)
    except (OSError, ValueError, KeyError, TypeError, TriageError) as exc:
        print(f"triage: {exc}", file=sys.stderr)
        return 2
    cap = SessionCap(waits_below, max_wait=env_int("TRIAGE_MAX_WAIT", DEFAULT_MAX_WAIT))
    out_dir = args.out or DEFAULT_OUT / str(args.pr)
    print(f"triage: PR #{args.pr}, {len(findings)} findings, {args.jobs} at once, head {head.sha}", flush=True)
    try:
        with verifier_tree(head.sha, repo) as tree:
            number = {id(f): i for i, f in enumerate(findings, 1)}
            results = run_all(findings, lambda f: verify(f, head, args.timeout,
                                                         out_dir / f"prompt-{number[id(f)]:02d}.md", tree),
                              args.jobs, cap)
    except TriageError as exc:
        print(f"triage: {exc}", file=sys.stderr)
        return 2
    path = write_outputs(out_dir, args.pr, head, results)
    counts = {v: sum(1 for r in results if r.verdict == v) for v in ("CONFIRMED", "PLAUSIBLE", "WRONG", NOT_VERIFIED)}
    print(f"triage: {path}")
    print("triage: " + ", ".join(f"{n} {v.lower()}" for v, n in counts.items())
          + f"; ${sum(r.cost_usd for r in results):.2f}")
    return 1 if counts[NOT_VERIFIED] else 0


if __name__ == "__main__":
    sys.exit(main())
