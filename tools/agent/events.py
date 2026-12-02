#!/usr/bin/env python3
"""The event log: one JSON line per thing that happened, read by the status portal (tools/status/).

Every tool that starts, ends or changes work appends here through `append` (Python) or this script (shell); nobody
types a time. One file per local day: ~/.cache/<repo>/events/YYYY-MM-DD.jsonl, where <repo> is the main checkout's
folder name ($CLAUDE_EVENTS_DIR names another folder; "off" writes nothing, for tests of the tools that log).

A line is {"at": ISO time with offset, "kind": KIND, "text": one line, ...fields}. Kinds and their usual fields:
  project   project, status (running | done), text          a project starts or ends
  lane      project, lane, status, text [pr, branch]        a lane starts, changes state or ends
  worktree  branch, topic [project, lane]                   make wt made a worktree (maps the branch to its lane)
  merge     pr, commit, text                                a PR merged through the land queue
  land      pr, exit, text                                  a land job ended without a merge
  deploy    host, exit, text [commit, branch]               a project's deploy script ended (the template has none)
  remote    branch, exit, text                              make ready REMOTE=1's remote check ended
  note      text [project, lane, eta, blocker]              make note: an ETA, a blocker, an owner ruling
  sample    load1, cpus, sessions, subagents                this machine's load, written by the status build

Shell: python3 tools/agent/events.py KIND "TEXT" [key=value ...]   (pr and exit must be integers; the rest stays text)
A note naming a lane names its project (or branch) too: a lane alone belongs to no project and would not show.
A deploy script logs its end with, for example:
  python3 tools/agent/events.py deploy "site deploy exit $code" host=site "exit=$code" "commit=$(git rev-parse HEAD)"
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
from land_queue import repo_name  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
EVENTS_ENV = "CLAUDE_EVENTS_DIR"
REPO_ENV = "CLAUDE_STATUS_REPO"     # the checkout git runs in, when this code runs from a copy (tools/status/build.py)
KINDS = ("project", "lane", "worktree", "merge", "land", "deploy", "remote", "note", "sample")
NUMBERS = ("pr", "exit")            # the only CLI fields stored as numbers: a lane id, sha or ETA of digits stays text


def repo_path() -> Path:
    return Path(os.environ.get(REPO_ENV) or ROOT)


def cache_root() -> Path:
    """~/.cache/<the main checkout's folder name>: the event log, the portal's default output and its code copies."""
    return Path.home() / ".cache" / repo_name(repo_path())


def events_dir() -> Path:
    return Path(os.environ.get(EVENTS_ENV) or cache_root() / "events")


def now() -> datetime:
    return datetime.now().astimezone().replace(microsecond=0)


def append(kind: str, text: str = "", *, at: datetime | None = None, folder: Path | None = None,
           **fields: Any) -> dict[str, Any]:
    """Append one event and return it. One write call per line, so lines from several processes never interleave."""
    if kind not in KINDS:
        raise ValueError(f"unknown event kind {kind!r}; one of {', '.join(KINDS)}")
    for key in NUMBERS:
        if key in fields and fields[key] is not None and (type(fields[key]) is not int):
            raise ValueError(f"{key} must be an integer, not {fields[key]!r}")
    when = at or now()
    event = {"at": when.isoformat(), "kind": kind, **({"text": text} if text else {}),
             **{k: v for k, v in fields.items() if v is not None and v != ""}}
    if folder is None and os.environ.get(EVENTS_ENV) == "off":
        return event
    folder = folder or events_dir()
    folder.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(event, ensure_ascii=False) + "\n").encode()
    fd = os.open(folder / f"{when.date().isoformat()}.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)
    return event


def record(kind: str, text: str, **fields: Any) -> None:
    """append() for a tool whose real work must not fail on the log: an error is one line on stderr."""
    try:
        append(kind, text, **fields)
    except OSError as e:
        print(f"events: {kind} event not written: {e}", file=sys.stderr)


def read(since: date, folder: Path | None = None) -> Iterator[dict[str, Any]]:
    """Every event from `since` (a day) on, in file order. A line that is not a JSON object is skipped."""
    folder = folder or events_dir()
    if not folder.is_dir():
        return
    for f in sorted(folder.glob("*.jsonl")):
        if f.stem < since.isoformat():
            continue
        with f.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict) and "at" in ev and "kind" in ev:
                    yield ev


def parse_value(key: str, raw: str) -> Any:
    """pr and exit as integers (ValueError for anything else), the rest as the text given."""
    if key in NUMBERS:
        if not raw.strip().lstrip("-").isdigit():
            raise ValueError(f"{key} must be an integer, not {raw!r}")
        return int(raw)
    return raw


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Append one event to the status portal's event log.")
    ap.add_argument("kind", choices=KINDS)
    ap.add_argument("text")
    ap.add_argument("fields", nargs="*", metavar="key=value")
    args = ap.parse_args(argv)
    fields: dict[str, Any] = {}
    for kv in args.fields:
        key, sep, raw = kv.partition("=")
        if not sep or not key:
            ap.error(f"not key=value: {kv!r}")
        try:
            fields[key] = parse_value(key, raw)
        except ValueError as e:
            ap.error(str(e))
    if args.kind == "note" and fields.get("lane") and not (fields.get("project") or fields.get("branch")):
        ap.error("a note with LANE needs PROJECT (the wiki/projects page) too, or the portal cannot place it")
    record(args.kind, args.text, **fields)   # the log is a record, never a reason for the calling tool to fail
    return 0


if __name__ == "__main__":
    sys.exit(main())
