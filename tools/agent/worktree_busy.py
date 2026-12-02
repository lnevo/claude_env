"""What holds a worktree right now, for the worktree sweep (tools/agent/worktrees.py) and orient.

Two things keep a worktree, and no sweep removes it while either holds:

- **A live process** has its current folder at or under the worktree: one `lsof -d cwd` call for every process,
  or /proc/<pid>/cwd where there is no lsof. The sweep's own process does not count, nor the land job that
  started it (`land_pid`: worktrees.py sweep --land-pid, from make land's housekeeping). When no scan can be made,
  every worktree counts as busy, so a sweep that cannot look removes nothing.
- **A live land ticket** (tools/agent/land_queue.py) names the worktree as its checkout and its job's pid runs.
  Tickets are NNNNNN.json files in the queue folder with "checkout" and "pid" keys; one that cannot be read is skipped,
  and the process scan still sees its job.

**Session locks.** Claude Code locks each agent worktree with text naming its session's "pid N" (and often its
"start" time). The lock binds while that pid runs the same process; a reused pid (another start time) does not
count. lock_session_gone says whether the session has exited.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

LSOF_TIMEOUT = 20
LOCK_PID = re.compile(r"\bpid (\d{1,9})\b")
LOCK_START = re.compile(r"\bstart (\w{3} \w{3} +\d{1,2} \d{2}:\d{2}:\d{2} \d{4})\b")
PS_TIME = "%a %b %d %H:%M:%S %Y"


def queue_dir() -> Path | None:
    """The land queue's folder: land_queue.QUEUE_DIR when that module is there, else $CLAUDE_LAND_QUEUE, else None."""
    try:
        from land_queue import QUEUE_DIR  # type: ignore[import-not-found]
        return Path(QUEUE_DIR)
    except Exception:  # noqa: BLE001 - no queue module, or one that fails to load: fall back to the variable
        value = os.environ.get("CLAUDE_LAND_QUEUE")
        return Path(value) if value else None


def pid_running(pid: int) -> bool:
    """Whether a process with this id exists. Anything but a clear "no such process" counts as running."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (OSError, OverflowError, ValueError):
        return True
    return True


def process_start(pid: int) -> datetime | None:
    """When the process started (local time, as ps prints it), or None when ps cannot say."""
    try:
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=10)
        return datetime.strptime(" ".join(out.stdout.split()), PS_TIME)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def lock_session_gone(reason: str) -> bool:
    """Whether the lock text names a session that has exited: its pid runs no process, or one that started at
    another time than the lock records (local time or UTC). Text with no pid never counts as gone."""
    m = LOCK_PID.search(reason)
    if m is None:
        return False
    pid = int(m.group(1))
    if not pid_running(pid):
        return True
    s = LOCK_START.search(reason)
    if s is None:
        return False
    try:
        recorded = datetime.strptime(" ".join(s.group(1).split()), PS_TIME)
    except ValueError:
        return False
    started = process_start(pid)
    if started is None:
        return False
    started_utc = started.astimezone(timezone.utc).replace(tzinfo=None)
    return min(abs((t - recorded).total_seconds()) for t in (started, started_utc)) > 2


def parse_lsof(text: str) -> list[tuple[int, str]]:
    """(pid, folder) pairs from `lsof -Fpn` output: a p<pid> line, then n<name> lines for that process."""
    found, pid = [], None
    for line in text.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            pid = int(line[1:])
        elif line.startswith("n") and pid is not None:
            found.append((pid, line[1:]))
    return found


def process_cwds(proc: Path = Path("/proc")) -> list[tuple[int, str]] | None:
    """The current folder of every process this user can see; None when no scan could be made."""
    if shutil.which("lsof"):
        try:
            done = subprocess.run(["lsof", "-nP", "-w", "-a", "-d", "cwd", "-Fpn"], capture_output=True, text=True,
                                  timeout=LSOF_TIMEOUT)
            if done.stdout.strip():  # lsof exits 1 when one process could not be read; the rest are listed
                return parse_lsof(done.stdout)
        except (OSError, subprocess.SubprocessError):
            pass
    if proc.is_dir():
        found = []
        for entry in proc.iterdir():
            if entry.name.isdigit():
                try:
                    found.append((int(entry.name), os.readlink(entry / "cwd")))
                except OSError:
                    continue
        return found
    return None


def ticket_checkouts(folder: Path | None, skip_pid: int = 0) -> list[tuple[str, str]]:
    """(ticket name, checkout) for each land ticket whose job pid runs, but skip_pid's."""
    if folder is None or not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.glob("[0-9]*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            checkout, pid = str(data.get("checkout") or ""), int(data.get("pid") or 0)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        if checkout and pid > 0 and pid != skip_pid and pid_running(pid):
            found.append((path.stem, checkout))
    return found


def at_or_under(folder: str, tree: str) -> bool:
    folder, tree = os.path.realpath(folder), os.path.realpath(tree)
    return folder == tree or folder.startswith(tree + os.sep)


Scan = Callable[[], "tuple[list[tuple[int, str]] | None, list[tuple[str, str]]]"]


class Busy:
    """One scan of the processes and the land queue; `why(path)` says what holds a worktree, or None. The scan is
    made at the first `why` call (`scans` counts them), so a sweep with nothing to remove makes none."""

    def __init__(self, load: Scan, me: int | None = None, land_pid: int = 0) -> None:
        self.load: Scan | None = load
        self.cwds: list[tuple[int, str]] | None = None
        self.tickets: list[tuple[str, str]] = []
        self.me = os.getpid() if me is None else me
        self.land_pid = land_pid        # the land job that started this sweep: neither its process nor its ticket
        self.scans = 0

    @classmethod
    def scan(cls, land_pid: int = 0) -> Busy:
        return cls(lambda: (process_cwds(), ticket_checkouts(queue_dir(), land_pid)), land_pid=land_pid)

    def why(self, path: str) -> str | None:
        if self.load is not None:
            self.cwds, self.tickets = self.load()
            self.load = None
            self.scans += 1
        if self.cwds is None:
            return "in use for all the sweep knows: no process scan could be made (lsof or /proc)"
        pids = sorted({pid for pid, folder in self.cwds if pid not in (self.me, self.land_pid) and at_or_under(folder, path)})
        if pids:
            shown = ", ".join(str(p) for p in pids[:3]) + (f" and {len(pids) - 3} more" if len(pids) > 3 else "")
            return f"in use: process {shown} runs in it"
        names = [n for n, checkout in self.tickets if at_or_under(checkout, path)]
        return f"in use: land ticket {names[0]} runs from it" if names else None
