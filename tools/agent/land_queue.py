#!/usr/bin/env python3
"""The merge queue behind `make land`: one merge at a time across sessions, first come, first served.

    land_queue.py status        (make land-status) every ticket: number, PR, session, state, PID and the last lines
                                of its log, then the last lines of events.log
    land_queue.py wait N        (make land-wait PR=N) wait for PR N's land job to end and exit with its code: 0 merged
                                and main green, 1 refused, 4 main red, 5 unwatched; 2 when there is no job or result

**Tickets.** Each `make land` takes a numbered ticket in QUEUE_DIR: a file NNNNNN.json holding
{"token", "pid", "pr", "session", "since", "state", "head_since", "checkout"}. `pid` is the land job's process and
`checkout` the worktree it runs from; the worktree sweep (tools/agent/worktree_busy.py) never removes a checkout a
live ticket names, and main_guard blocks `gh pr merge --auto` while a live ticket exists. A ticket is written whole
to a temporary name (not *.json) and linked to its number, so a reader never sees half a ticket. Numbers are
reserved in QUEUE_DIR/numbers/ with O_EXCL and never handed out twice. Each ticket carries its land's token: update
and release act only on a file that still carries it.

The lowest live ticket is the head of the queue and merges; the others wait behind it with no time limit while every
ticket ahead is alive, with a line every SAY_EVERY seconds. A ticket whose PID is gone, or which has been in the
queue for over CEILING seconds, is cleared with a line, only while its file still reads as it did when judged.

**Where.** QUEUE_DIR is $CLAUDE_LAND_QUEUE, else guard_config.json's land_queue.dir (tools/agent/guard_config.json,
or the file $CLAUDE_GUARD_CONFIG names; main_guard reads the same key), else /tmp/<repo>-land-queue. CEILING is
land_queue.ceiling_s from the same file (default 3 hours). Each land job writes <PR>-t<ticket>.log and
<PR>-t<ticket>.result in LOG_DIR ($CLAUDE_LAND_LOGS, else ~/.cache/claude-land/<queue folder name>), and appends one
line per head move and per end to LOG_DIR/events.log.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QUEUE_ENV, LOGS_ENV, CONFIG_ENV, SESSION_ENV = ("CLAUDE_LAND_QUEUE", "CLAUDE_LAND_LOGS", "CLAUDE_GUARD_CONFIG",
                                                "CLAUDE_SESSION_NAME")
SUFFIX = ".json"
SAY_EVERY = 60          # seconds between "waiting" lines
POLL = 5
LOG_TAIL = 3
EVENTS = "events.log"
EVENTS_TAIL = 10
RESERVED_KEEP = 50      # reserved-number files kept below the newest one
ADOPT_WAIT = 30         # seconds make land waits for its job to put its own PID on the ticket
ADOPT_POLL = 0.1
DEFAULT_CEILING = 3 * 3600

Say = Callable[[str], None]
Sleep = Callable[[float], None]
Clock = Callable[[], float]


def repo_name(root: Path = ROOT) -> str:
    """The main checkout's folder name, read from .git without running git (a worktree's .git file names it)."""
    dot_git = root / ".git"
    try:
        if dot_git.is_file():
            gitdir = Path(dot_git.read_text(encoding="utf-8").split("gitdir:", 1)[1].strip())
            return gitdir.parents[2].name if gitdir.parent.name == "worktrees" else root.name
    except (OSError, IndexError):
        pass
    return root.name


def queue_config(root: Path = ROOT) -> dict[str, object]:
    """guard_config.json's land_queue table; {} when the file is missing or unreadable."""
    path = Path(os.environ.get(CONFIG_ENV) or root / "tools" / "agent" / "guard_config.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    table = data.get("land_queue") if isinstance(data, dict) else None
    return table if isinstance(table, dict) else {}


_CONFIG = queue_config()
QUEUE_DIR = Path(os.environ.get(QUEUE_ENV) or str(_CONFIG.get("dir") or f"/tmp/{repo_name()}-land-queue"))
LOG_DIR = Path(os.environ.get(LOGS_ENV) or Path.home() / ".cache" / "claude-land" / QUEUE_DIR.name)
_ceiling = _CONFIG.get("ceiling_s")
CEILING = float(_ceiling) if isinstance(_ceiling, (int, float)) and not isinstance(_ceiling, bool) else DEFAULT_CEILING


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OverflowError, ValueError):
        return True         # another user's process exists; an odd value counts as alive (keep the place)
    return True


def session_name(holder: str = "") -> str:
    return (holder or os.environ.get(SESSION_ENV) or "unnamed").replace("\n", " ")


def log_path(pr: int, ticket: int, log_dir: Path = LOG_DIR) -> Path:
    return log_dir / f"{pr}-t{ticket}.log"


def result_path(pr: int, ticket: int, log_dir: Path = LOG_DIR) -> Path:
    return log_dir / f"{pr}-t{ticket}.result"


class NotOurs(OSError):
    """The ticket file is gone or carries another land's token: this handle may not write or remove it."""


@dataclass(frozen=True)
class Ticket:
    """One ticket file. `raw` is its text when read: a ticket is cleared only while it still reads the same."""
    number: int
    path: Path
    raw: str
    token: str
    pid: int | None
    pr: int | None
    session: str
    since: float | None
    state: str
    head_since: float | None
    checkout: str

    @classmethod
    def read(cls, path: Path) -> Ticket | None:
        """The ticket at `path`; None when it is gone. A file that is not a ticket's JSON has no PID: it is dead."""
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            return None
        try:
            obj = json.loads(raw)
        except ValueError:
            obj = None
        data = obj if isinstance(obj, dict) else {}

        def num(key: str) -> float | None:
            value = data.get(key)
            return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

        pid, pr = num("pid"), num("pr")
        return cls(number=int(path.name[:-len(SUFFIX)]), path=path, raw=raw, token=str(data.get("token", "")),
                   pid=None if pid is None else int(pid), pr=None if pr is None else int(pr),
                   session=str(data.get("session", "?")), since=num("since"), state=str(data.get("state", "?")),
                   head_since=num("head_since"), checkout=str(data.get("checkout") or ""))

    def fields(self) -> dict[str, object]:
        return {"token": self.token, "pid": self.pid, "pr": self.pr, "session": self.session, "since": self.since,
                "state": self.state, "head_since": self.head_since, "checkout": self.checkout}

    def label(self) -> str:
        return f"ticket {self.number} (PR #{self.pr}, {self.session}, PID {self.pid or '?'})"


@dataclass(frozen=True)
class Result:
    ticket: int
    code: int


def write_result(pr: int, ticket: int, code: int, log_dir: Path = LOG_DIR) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    tmp = log_dir / f".{pr}.result.{os.getpid()}"
    tmp.write_text(json.dumps({"ticket": ticket, "code": code, "at": time.time()}), encoding="utf-8")
    os.replace(tmp, result_path(pr, ticket, log_dir))


def read_result(pr: int, ticket: int, log_dir: Path = LOG_DIR) -> Result | None:
    try:
        data = json.loads(result_path(pr, ticket, log_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("code"), int) or data.get("ticket") != ticket:
        return None
    return Result(ticket, data["code"])


def ticket_files(pr: int, log_dir: Path, suffix: str) -> list[int]:
    prefix = f"{pr}-t"
    return [int(p.name[len(prefix):-len(suffix)]) for p in log_dir.glob(f"{prefix}*{suffix}")
            if p.name[len(prefix):-len(suffix)].isdigit()]


@dataclass
class LandQueue:
    root: Path
    say: Say
    sleep: Sleep = time.sleep
    wall: Clock = time.time
    alive: Callable[[int], bool] = pid_alive
    ceiling: float = CEILING
    _tmp: int = field(default=0, repr=False)

    @property
    def numbers(self) -> Path:
        return self.root / "numbers"

    def tickets(self) -> list[Ticket]:
        try:
            names = [p for p in self.root.iterdir() if p.name.endswith(SUFFIX) and p.name[:-len(SUFFIX)].isdigit()]
        except FileNotFoundError:
            return []
        found = [Ticket.read(p) for p in names]
        return sorted((t for t in found if t is not None), key=lambda t: t.number)

    def live(self, pr: int) -> Ticket | None:
        """The first ticket for `pr` that still holds its place."""
        return next((t for t in self.tickets() if t.pr == pr and not self.stale(t)), None)

    def _write_new(self, text: str) -> Path:
        self._tmp += 1
        tmp = self.root / f".new-{os.getpid()}-{time.time_ns()}-{self._tmp}"
        tmp.write_text(text, encoding="utf-8")
        return tmp

    def reserve(self) -> int:
        """A number no ticket ever had: one past the highest reserved, claimed by creating its file (O_EXCL)."""
        self.numbers.mkdir(parents=True, exist_ok=True)
        marks = [int(p.name) for p in self.numbers.iterdir() if p.name.isdigit()]
        number = max([*marks, *(t.number for t in self.tickets())], default=0) + 1
        while True:
            try:
                os.close(os.open(self.numbers / f"{number:06d}", os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            except FileExistsError:
                number += 1
                continue
            for old in marks:
                if old < number - RESERVED_KEEP:
                    (self.numbers / f"{old:06d}").unlink(missing_ok=True)
            return number

    def take(self, pr: int, session: str, checkout: Path, pid: int | None = None) -> Ticket:
        """A new ticket for PR `pr`, held by `pid` (default this process), naming `checkout` as the land's."""
        self.root.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"token": uuid.uuid4().hex, "pid": pid or os.getpid(), "pr": pr, "session": session,
                           "since": self.wall(), "state": "queued", "head_since": None,
                           "checkout": str(checkout)})
        tmp = self._write_new(text)
        try:
            target = self.root / f"{self.reserve():06d}{SUFFIX}"
            os.link(tmp, target)            # the whole file appears at once
        finally:
            tmp.unlink(missing_ok=True)
        ticket = Ticket.read(target)
        if ticket is None:
            raise NotOurs(f"the ticket {target} was removed as it was taken")
        return ticket

    def _ours(self, ticket: Ticket) -> Ticket:
        now = Ticket.read(ticket.path)
        if now is None or now.token != ticket.token:
            raise NotOurs(f"ticket {ticket.number} ({ticket.path}) is no longer this land's: it was cleared")
        return now

    def update(self, ticket: Ticket, **changes: object) -> Ticket:
        """The ticket rewritten whole with `changes`, only while it still carries this land's token."""
        self._ours(ticket)
        tmp = self._write_new(json.dumps({**ticket.fields(), **changes}))
        os.replace(tmp, ticket.path)
        return Ticket.read(ticket.path) or ticket

    def adopt(self, path: Path) -> Ticket | None:
        """The ticket at `path`, now naming this process: what a land job does first with its ticket."""
        ticket = Ticket.read(path)
        return None if ticket is None else self.update(ticket, pid=os.getpid(), state="started")

    def release(self, ticket: Ticket) -> None:
        try:
            self._ours(ticket)
        except NotOurs:
            return
        ticket.path.unlink(missing_ok=True)

    def stale(self, ticket: Ticket) -> str:
        """Why `ticket` no longer holds its place ("" when it does)."""
        if ticket.pid is None or not self.alive(ticket.pid):
            return "its PID is gone"
        for since, what in ((ticket.head_since, "the head"), (ticket.since, "in the queue")):
            if since is not None and self.wall() - since > self.ceiling:
                return f"its PID is alive but it has been {what} for over {int(self.ceiling // 60)} min"
        return ""

    def clear(self, ticket: Ticket, why: str) -> None:
        now = Ticket.read(ticket.path)
        if now is None or now.raw != ticket.raw:
            return
        aside = ticket.path.with_name(f".stale-{ticket.path.name}-{os.getpid()}")
        try:
            ticket.path.rename(aside)
        except OSError:
            return
        aside.unlink(missing_ok=True)
        self.say(f"skipped {ticket.label()} in the merge queue: {why}; cleared it")

    def ahead(self, mine: Ticket) -> list[Ticket]:
        """The live tickets ahead of `mine`, stale ones cleared on the way."""
        live = []
        for ticket in self.tickets():
            if ticket.number >= mine.number:
                break
            why = self.stale(ticket)
            if why:
                self.clear(ticket, why)
            else:
                live.append(ticket)
        return live

    def wait_turn(self, mine: Ticket, guard: Callable[[], None] = lambda: None) -> tuple[Ticket, bool]:
        """Return once `mine` is the head of the queue, and whether it waited. `guard` runs before every poll and
        raises to stop the wait (the PR closed, conflicts or has a new head)."""
        waited = 0.0
        while True:
            guard()
            ahead = self.ahead(mine)
            if not ahead:
                return self.update(mine, state="head", head_since=self.wall()), waited > 0
            if waited % SAY_EVERY == 0:
                self.say(f"{time.strftime('%H:%M')} waiting in the merge queue: place {len(ahead) + 1}, ticket "
                         f"{mine.number}; the head is {ahead[0].label()}, {ahead[0].state}")
            self.sleep(POLL)
            waited += POLL

    def wait_adopted(self, ticket: Ticket, pid: int, limit: float = ADOPT_WAIT) -> bool:
        waited = 0.0
        while waited <= limit:
            now = Ticket.read(ticket.path)
            if now is None or now.token != ticket.token or now.pid == pid:
                return True
            self.sleep(ADOPT_POLL)
            waited += ADOPT_POLL
        return False


def event_line(when: str, ticket: int | None, pr: int, code: int | None, reason: str) -> str:
    """"HH:MM:SS ticket T PR #N exit C: REASON" ("running" for a job that goes on); the reason is one line."""
    end = "running" if code is None else f"exit {code}"
    return f"{when} ticket {'?' if ticket is None else ticket} PR #{pr} {end}: " + " ".join(reason.split())


def append_event(line: str, log_dir: Path = LOG_DIR) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / EVENTS).open("a", encoding="utf-8") as out:
        out.write(line.rstrip("\n") + "\n")


def tail(path: Path, count: int = LOG_TAIL) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [line for line in text.splitlines() if line.strip()][-count:]


def status(queue: LandQueue, log_dir: Path = LOG_DIR) -> list[str]:
    """The lines `make land-status` prints."""
    tickets = queue.tickets()
    out = [f"merge queue {queue.root}: " + (f"{len(tickets)} ticket(s)" if tickets else "empty")]
    for t in tickets:
        alive = t.pid is not None and queue.alive(t.pid)
        age = "" if t.since is None else f", {int((queue.wall() - t.since) // 60)} min"
        out.append(f"  ticket {t.number}: PR #{t.pr}, {t.session}, {t.state}, PID {t.pid or '?'} "
                   f"{'alive' if alive else 'gone'}{age}")
        if t.pr is not None:
            out.extend(f"    {line}" for line in tail(log_path(t.pr, t.number, log_dir)))
    events = tail(log_dir / EVENTS, EVENTS_TAIL)
    if events:
        out.append(f"land events ({log_dir / EVENTS}, last {len(events)}):")
        out.extend(f"  {line}" for line in events)
    return out


def wait(queue: LandQueue, pr: int, log_dir: Path = LOG_DIR) -> int:
    """make land-wait: wait for PR `pr`'s land job to end and return its exit code; 2 when there is no job or
    result. Only the newest ticket known for the PR answers: an earlier ticket's result is not this land's."""
    seen = queue.live(pr)
    known = [*ticket_files(pr, log_dir, ".result"), *ticket_files(pr, log_dir, ".log"),
             *(t.number for t in queue.tickets() if t.pr == pr)]
    number = seen.number if seen is not None else max(known, default=None)
    if number is None:
        queue.say(f"no land of #{pr} is queued or has ended: run make land PR={pr}")
        return 2
    log = log_path(pr, number, log_dir)
    if seen is not None:
        queue.say(f"waiting for the land of #{pr} ({seen.label()}, {seen.state}); log: {log}")
        while queue.live(pr) is not None:
            queue.sleep(POLL)
    result = read_result(pr, number, log_dir)
    if result is None:
        queue.say(f"no result for ticket {number} of #{pr} in {result_path(pr, number, log_dir)}: see {log}")
        return 2
    queue.say(f"the land of #{pr} (ticket {number}) ended with exit {result.code}; log: {log}")
    return result.code


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="land_queue.py", description="make land's merge queue.")
    ap.add_argument("command", choices=["status", "wait"])
    ap.add_argument("pr", nargs="?", type=int, help="the PR, for wait")
    a = ap.parse_args(argv)
    queue = LandQueue(QUEUE_DIR, print)
    if a.command == "wait":
        if a.pr is None:
            ap.error("wait needs the PR number")
        return wait(queue, a.pr)
    for line in status(queue):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
