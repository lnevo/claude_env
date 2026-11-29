#!/usr/bin/env python3
"""The run page's view of a tools/check.sh run in GitHub Actions: a table of its jobs and an annotation per failure.

    job_summary.py JOBS --wall SECONDS

JOBS is check.sh's job folder: results.tsv has a line "<name>\\t<passed|failed|skipped>\\t<seconds>" per job in run
order (seconds empty for a skipped job), and <n>.log the output of the job on line n, counted from 1. With
GITHUB_STEP_SUMMARY set, it appends a Markdown table to that file (failed jobs first, then passed, then skipped, then
the totals and the wall time) and prints one `::error title=check.sh job <name> failed::<lines>` per failed job: the
first lines of its log that name a failure, or its last lines. Without GITHUB_STEP_SUMMARY it does nothing. A summary
file it cannot write is said on stderr and the annotations still print. Unusable input exits 2 with the reason.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import NamedTuple

STATUSES = ("failed", "passed", "skipped")
# a line that names a failure (whole words: not error_count), unless it only counts none ("0 errors", "failures=0")
FAILURE = re.compile(r"\b(?:FAIL\w*|ERROR|Error|error|errors|Traceback)\b")
NO_FAILURE = re.compile(r"\b0 (?:errors?|failures?|failed)\b|\b(?:errors|failures|failed)=0\b", re.IGNORECASE)
MAX_LINES, MAX_CHARS = 3, 300


class SummaryInputError(Exception):
    """The job folder or its results file cannot be used."""


class Job(NamedTuple):
    name: str
    status: str
    seconds: int | None      # None for a skipped job
    log: str


def read_jobs(jobs: Path) -> list[Job]:
    try:
        lines = [line for line in (jobs / "results.tsv").read_text(encoding="utf-8").splitlines() if line]
        out = []
        for n, line in enumerate(lines, 1):
            name, status, secs = (line.split("\t") + ["", ""])[:3]
            if not name or status not in STATUSES or not (secs.isdigit() or status == "skipped"):
                raise SummaryInputError(f"results.tsv line {n} is not '<name>\\t<status>\\t<seconds>': {line!r}")
            log = (jobs / f"{n}.log").read_text(encoding="utf-8", errors="replace") if status == "failed" else ""
            out.append(Job(name, status, int(secs) if secs.isdigit() else None, log))
    except OSError as e:
        raise SummaryInputError(f"{jobs}: {e}") from e
    return out


def failure_lines(log: str) -> list[str]:
    """The first lines of a failed job's log that name a failure, else its last lines, each cut to MAX_CHARS."""
    own = [line.strip() for line in log.splitlines() if line.strip()]
    picked = [line for line in own if FAILURE.search(NO_FAILURE.sub("", line))] or own[-MAX_LINES:]
    return [line if len(line) <= MAX_CHARS else line[:MAX_CHARS - 3] + "..." for line in picked[:MAX_LINES]]


def escape_data(text: str) -> str:
    """A workflow command's message, as GitHub's toolkit escapes it (escapeData)."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def annotation(job: Job) -> str:
    title = escape_data(f"check.sh job {job.name} failed").replace(":", "%3A").replace(",", "%2C")   # escapeProperty
    return f"::error title={title}::{escape_data(chr(10).join(failure_lines(job.log) or ['(no output)']))}"


def summary(jobs: list[Job], wall: int) -> str:
    head = ", ".join(f"{sum(j.status == s for j in jobs)} {s}" for s in STATUSES)
    out = [f"### check.sh: {head}", "", "| Job | Result | Seconds |", "|---|---|---:|"]
    for j in sorted(jobs, key=lambda j: STATUSES.index(j.status)):
        result = f"**{j.status}**" if j.status == "failed" else j.status
        name = " ".join(j.name.split()).replace("|", "\\|")
        out.append(f"| {name} | {result} | {'' if j.seconds is None else j.seconds} |")
    summed = sum(j.seconds or 0 for j in jobs)
    out += ["", f"{len(jobs)} jobs: {head}; {summed} s of job time; wall time {wall} s ({wall // 60}:{wall % 60:02d})."]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("jobs", type=Path)
    ap.add_argument("--wall", type=int, required=True, help="check.sh's run time so far, in seconds")
    args = ap.parse_args(argv)
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if not target:
        return 0
    try:
        jobs = read_jobs(args.jobs)
    except SummaryInputError as e:
        print(f"job_summary.py: {e}", file=sys.stderr)
        return 2
    try:
        with open(target, "a", encoding="utf-8") as f:
            f.write(summary(jobs, args.wall))
    except OSError as e:
        print(f"job_summary.py: cannot write the step summary {target} ({e}); the annotations follow", file=sys.stderr)
    for j in jobs:
        if j.status == "failed":
            print(annotation(j))
    return 0


if __name__ == "__main__":
    sys.exit(main())
