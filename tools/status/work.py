#!/usr/bin/env python3
"""The status portal's work data: projects, lanes, PRs, merges, deploys, host load and hook blocks, from logs.

Nothing here is typed by a coordinator. Sources:
  the event log         tools/agent/events.py (~/.cache/<repo>/events/*.jsonl)
  GitHub                `gh pr list` and `gh run list` for the repo the `origin` remote names
  wiki/projects/*.md    on origin/main: each project's title, Status line, Coordinator line and Claimed lines
  hook blocks           .claude/hooks/block_log.py's log

A branch belongs to a project lane when a `worktree` or `lane` event named them (make wt PROJECT= LANE=); its PRs
follow. A lane's state is its latest `lane` event, moved on by its PRs: an open PR is review, a merged one merged.

Usage: python3 tools/status/work.py OUT.json [--no-sample]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, NamedTuple, Optional

CODE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(CODE / "tools" / "agent"))
sys.path.insert(1, str(CODE / ".claude" / "hooks"))     # block_log.py: the hooks folder is no package
import events  # noqa: E402
from block_log import log_path as block_log_path  # noqa: E402
from land import WORKFLOW  # noqa: E402
from land_queue import repo_name  # noqa: E402

REPO = events.repo_path()    # the checkout git runs in; build.py sets it when it runs origin/main's code
SCHEMA = 1
DAYS = 14                    # how far back the page looks
SAMPLE_HOURS = 24            # host load chart
BLOCKS_SHOWN = 30
EVENTS_SHOWN = 200
DEPLOYS_SHOWN = 30
SAMPLES_SHOWN = 720          # per project page: thinned evenly when the project ran longer than 12 hours
PR_FIELDS = "number,title,state,headRefName,createdAt,mergedAt,closedAt,url,isDraft"
URL_REMOTE = re.compile(r"(?P<scheme>[a-z][a-z0-9+.-]*)://(?:[^@/]+@)?(?P<host>[^/:]+)(?::\d+)?/(?P<path>.+)")
SCP_REMOTE = re.compile(r"(?:[^@/:]+@)?(?P<host>[^/:]+):(?P<path>[^/].*)")    # git@host:owner/name.git
SLUG = re.compile(r"[^/\s]+/[^/\s]+")
GITHUB = "github.com"
Run = Callable[..., Any]


class Repo(NamedTuple):
    name: str                   # shown as the portal's title
    slug: str                   # owner/name on GitHub; '' when the remote is not a GitHub-style URL
    url: str                    # the repo's web page; '' with no slug
    host: str = GITHUB          # the GitHub host; any other is passed to gh as GH_HOST


@dataclass
class Lane:
    id: str
    status: str = "queued"
    text: str = ""
    branch: str = ""
    prs: list[int] = field(default_factory=list)
    eta: str = ""
    eta_at: str = ""                # the ETA as a full time: its next HH:MM after the note that gave it
    blocker: str = ""
    started: str = ""
    updated: str = ""


@dataclass
class Project:
    id: str
    title: str
    status: str                 # running | done | proposed, from the wiki Status line, else from project events
    page: str                   # the wiki page's path in the repo
    coordinator: str = ""
    claims: list[str] = field(default_factory=list)   # the page's Claimed: lines, as written
    started: str = ""
    ended: str = ""
    lanes: list[Lane] = field(default_factory=list)
    timeline: list[dict[str, Any]] = field(default_factory=list)
    samples: list[dict[str, Any]] = field(default_factory=list)   # host load over the project's span


def git(run: Run, *args: str) -> str:
    return str(run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True, timeout=20).stdout)


# ---- the repo ----

def parse_remote(url: str) -> Optional[tuple[str, str]]:
    """(host, owner/name) of a remote URL (scheme://[user@]host[:port]/o/r[.git] or [user@]host:o/r[.git]); None
    for a local path or file:// remote, or a path that is not two parts."""
    url = url.strip()
    m = URL_REMOTE.fullmatch(url)
    if m and m.group("scheme") == "file":
        return None
    m = m or (None if "://" in url else SCP_REMOTE.fullmatch(url))
    if not m:
        return None
    path = m.group("path").rstrip("/")
    path = path[:-4] if path.endswith(".git") else path
    return (m.group("host"), path) if SLUG.fullmatch(path) else None


def repo_info(run: Run = subprocess.run) -> Repo:
    """The repo the `origin` remote names; the name falls back to the main checkout's folder name."""
    try:
        got = parse_remote(git(run, "remote", "get-url", "origin"))
    except (OSError, subprocess.SubprocessError):
        got = None
    if not got:
        return Repo(repo_name(REPO), "", "")
    host, slug = got
    return Repo(slug.split("/")[1], slug, f"https://{host}/{slug}", host)


# ---- wiki pages ----

def wiki_status(text: str) -> tuple[str, str, str]:
    """(title, status, coordinator) of a wiki/projects page; status is running, done or the Status word itself."""
    title = next((ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ")), "")
    m = re.search(r"^Status:\s*(\w+)", text, re.M)
    word = (m.group(1).lower() if m else "")
    status = {"active": "running", "done": "done"}.get(word, word)
    c = re.search(r"^Coordinator:\s*(.+)$", text, re.M)
    return title, status, (c.group(1).strip() if c else "")


def wiki_pages(run: Run = subprocess.run) -> dict[str, str]:
    """{slug: page text} for wiki/projects/*.md on origin/main, the _TEMPLATE page left out; {} when git cannot answer."""
    try:
        names = git(run, "ls-tree", "--name-only", "origin/main", "wiki/projects/").split()
        return {Path(name).stem: git(run, "show", f"origin/main:{name}") for name in names
                if name.endswith(".md") and not Path(name).name.startswith("_")}
    except (OSError, subprocess.SubprocessError):
        return {}


# ---- GitHub ----

def gh(run: Run, repo: Repo, *args: str) -> Any:
    """One gh call for this repo, its JSON parsed; --repo only when the remote named one, GH_HOST off github.com."""
    cmd = ["gh", *args, *(["--repo", repo.slug] if repo.slug else [])]
    env = {**os.environ, "GH_HOST": repo.host} if repo.slug and repo.host != GITHUB else None
    return json.loads(run(cmd, capture_output=True, text=True, check=True, timeout=60, cwd=str(REPO), env=env).stdout)


def pull_requests(repo: Repo, run: Run = subprocess.run) -> Optional[list[dict[str, Any]]]:
    """Open and recent PRs, newest first; None when gh fails (the page then says GitHub was not read, and the
    reason goes to stderr, which cron keeps in its log)."""
    try:
        prs = gh(run, repo, "pr", "list", "--state", "all", "--limit", "100", "--json", PR_FIELDS)
        return prs if isinstance(prs, list) else None
    except subprocess.CalledProcessError as e:
        print(f"work: gh pr list exit {e.returncode}: {(e.stderr or '').strip()[:300]}", file=sys.stderr)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        print(f"work: gh pr list failed: {e}", file=sys.stderr)
    return None


def local(ts: Optional[str]) -> str:
    """A GitHub UTC time as local ISO with offset; '' for none."""
    if not ts:
        return ""
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().isoformat(timespec="seconds")


def main_ci(repo: Repo, run: Run = subprocess.run, now: Optional[datetime] = None) -> Optional[dict[str, Any]]:
    """Main's last push runs of the check workflow and today's commits on origin/main; None when GitHub cannot answer."""
    try:
        runs = gh(run, repo, "run", "list", "--workflow", WORKFLOW, "--branch", "main", "--event", "push",
                  "--limit", "10", "--json", "conclusion,status,createdAt,updatedAt,headSha,url")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if not isinstance(runs, list) or not runs:
        return None
    done = [r for r in runs if r.get("status") == "completed"]
    mins = sorted((datetime.fromisoformat(r["updatedAt"].replace("Z", "+00:00")) -
                   datetime.fromisoformat(r["createdAt"].replace("Z", "+00:00"))).total_seconds() / 60 for r in done)
    last = runs[0]
    midnight = (now or datetime.now().astimezone()).replace(hour=0, minute=0, second=0, microsecond=0)
    today: Optional[int]
    try:
        today = int(git(run, "rev-list", "--count", f"--since={midnight.isoformat()}", "origin/main").strip() or 0)
    except (OSError, subprocess.SubprocessError, ValueError):
        today = None
    return {"status": last.get("status"), "conclusion": last.get("conclusion"), "at": local(last.get("createdAt")),
            "sha": last.get("headSha", "")[:12], "url": last.get("url", ""),
            "median_min": round(mins[len(mins) // 2], 1) if mins else None, "commits_today": today}


# ---- projects and lanes ----

def build_projects(evs: list[dict[str, Any]], prs: list[dict[str, Any]], pages: dict[str, str]) -> list[Project]:
    """Every project with an event in `evs`, plus every page whose Status is active."""
    branch_lane: dict[str, tuple[str, str]] = {}
    for ev in evs:
        if ev["kind"] in ("worktree", "lane") and ev.get("project") and ev.get("branch"):
            branch_lane[ev["branch"]] = (ev["project"], ev.get("lane") or ev.get("topic") or ev["branch"])
    by_branch: dict[str, list[dict[str, Any]]] = {}
    for pr in prs:
        by_branch.setdefault(pr.get("headRefName", ""), []).append(pr)
    pr_branch = {pr["number"]: pr.get("headRefName", "") for pr in prs}

    projects: dict[str, Project] = {}

    def project(pid: str) -> Project:
        if pid not in projects:
            text = pages.get(pid, "")
            title, status, coord = wiki_status(text)
            claims = [m.strip() for m in re.findall(r"^Claimed:\s*(.+)$", text, re.M)]
            projects[pid] = Project(pid, title or pid, status or "running", f"wiki/projects/{pid}.md", coord, claims)
        return projects[pid]

    def lane(p: Project, lid: str) -> Lane:
        for ln in p.lanes:
            if ln.id == lid:
                return ln
        ln = Lane(lid)
        p.lanes.append(ln)
        return ln

    def owner(ev: dict[str, Any]) -> Optional[tuple[str, str]]:
        """(project, lane) an event belongs to: named in it, or through its branch or PR."""
        branch = ev.get("branch") or pr_branch.get(ev.get("pr", -1), "")
        by_branch_lane = branch_lane.get(branch)
        if ev.get("project"):           # no lane named: the branch's lane (make wt PROJECT= without LANE: its topic)
            same = by_branch_lane and by_branch_lane[0] == ev["project"]
            return ev["project"], ev.get("lane") or (by_branch_lane[1] if same and by_branch_lane else "")
        return by_branch_lane

    for ev in evs:
        own = owner(ev)
        if not own:
            continue
        p = project(own[0])
        p.timeline.append(ev)
        p.started = p.started or ev["at"]
        if ev["kind"] == "project":
            if ev.get("status") == "done":
                p.ended = ev["at"]
            if ev.get("status") and not wiki_status(pages.get(own[0], ""))[1]:   # the page's Status line wins
                p.status = "done" if ev["status"] == "done" else "running"
        if not own[1]:
            continue
        ln = lane(p, own[1])
        ln.started = ln.started or ev["at"]
        ln.updated = ev["at"]
        if ev["kind"] in ("lane", "worktree"):
            ln.status = ev.get("status") or ("running" if ev["kind"] == "worktree" else ln.status)
            if ln.status != "blocked":
                ln.blocker = ""             # a lane that moves on is no longer waiting
            ln.text = ev.get("text", ln.text)
            ln.branch = ev.get("branch", ln.branch)
        if ev["kind"] == "note":
            if "eta" in ev:
                ln.eta, ln.eta_at = ev["eta"], eta_at(ev["eta"], ev["at"])
            ln.blocker = ev.get("blocker", "") if "blocker" in ev else ln.blocker
            if ev.get("blocker"):
                ln.status = "blocked"

    for branch, (pid, lid) in branch_lane.items():
        ln = lane(project(pid), lid)
        branch_prs = sorted(by_branch.get(branch, []), key=lambda x: x["number"])
        for pr in branch_prs:
            if pr["number"] not in ln.prs:
                ln.prs.append(pr["number"])
            if pr["state"] == "MERGED":
                ln.updated = max(ln.updated, local(pr.get("mergedAt")))
        if ln.status in ("blocked", "failed", "done"):
            continue
        if any(pr["state"] == "OPEN" for pr in branch_prs):
            ln.status = "review"            # one PR still waits, whatever the others did
        elif any(pr["state"] == "MERGED" for pr in branch_prs):
            ln.status = "merged"

    for pid, text in pages.items():
        if wiki_status(text)[1] == "running":
            project(pid)
    for p in projects.values():
        p.timeline.sort(key=lambda e: ms(e["at"]))
        p.lanes.sort(key=lambda ln: ln.started or "~")
    return sorted(projects.values(), key=lambda p: (p.status != "running", -(ms(p.timeline[-1]["at"]) if p.timeline else 0)))


WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def eta_at(eta: str, given: str) -> str:
    """An ETA as a local ISO time, read at `given`, the time of the note that gave it; '' when it is no time.
      "HH:MM" or "HHMM"         the first such time no earlier than an hour before `given`: 00:15 noted at 22:44 is
                                tomorrow, 23:50 noted at 00:05 is the day before (15 minutes late)
      "Thu 14:00"               the first such weekday (three letters or the full name, any case) and time no earlier
                                than an hour before `given`, at most a week on: Tue 23:50 noted Wed 00:05 is that Tuesday
      "2026-12-03 14:00"        that day and time (also with a T), for any ETA further off
    Days are counted on the local clock, and the offset is the one in force on the ETA's day (a DST change between)."""
    text = str(eta or "").strip()
    base = datetime.fromisoformat(given).astimezone().replace(tzinfo=None)   # the local wall clock
    d = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[ T](\d{1,2}):?(\d{2})", text)
    if d:
        try:
            when = datetime.fromisoformat(f"{d.group(1)}T{int(d.group(2)):02d}:{d.group(3)}")
        except ValueError:
            return ""
        return when.astimezone().isoformat(timespec="seconds")
    m = re.fullmatch(r"(?:([A-Za-z]+)\s+)?(\d{1,2}):?(\d{2})", text)
    if not m or int(m.group(2)) > 23 or int(m.group(3)) > 59:
        return ""
    start = base - timedelta(hours=1)
    t = start.replace(hour=int(m.group(2)), minute=int(m.group(3)), second=0, microsecond=0)
    if m.group(1):
        word = m.group(1).lower()
        day = next((i for i, name in enumerate(WEEKDAYS) if word in (name, name[:3])), None)
        if day is None:
            return ""
        t += timedelta(days=(day - t.weekday()) % 7)
        if t < start:
            t += timedelta(days=7)
    elif t < start:
        t += timedelta(days=1)
    return t.astimezone().isoformat(timespec="seconds")


def ms(ts: str) -> float:
    return datetime.fromisoformat(ts).timestamp()


# ---- host load ----

def sample(run: Run = subprocess.run) -> dict[str, Any]:
    """This machine's 1-minute load and core count, and the Claude sessions and subagents running on it."""
    ps = run(["ps", "-axo", "comm"], capture_output=True, text=True, timeout=10).stdout.split("\n")
    out: dict[str, Any] = {"load1": round(os.getloadavg()[0], 2), "cpus": os.cpu_count(),
                           "sessions": sum(1 for c in ps if c.strip() == "claude")}
    tasks = Path(os.environ.get("CLAUDE_TASKS_ROOT") or f"/tmp/claude-{os.getuid()}")
    cutoff = datetime.now().timestamp() - 180
    try:
        out["subagents"] = sum(1 for f in tasks.glob("*/*/tasks/a*.output") if f.stat().st_mtime >= cutoff)
    except OSError:
        out["subagents"] = None
    return out


# ---- hook blocks ----

def hook_blocks(path: Optional[Path] = None, since: Optional[datetime] = None) -> list[dict[str, Any]]:
    path = path or Path(block_log_path())
    if not path.is_file():
        return []
    out = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            try:
                b = json.loads(line)
            except ValueError:
                continue
            if isinstance(b, dict) and b.get("at") and (since is None or ms(b["at"]) >= since.timestamp()):
                out.append({"at": b["at"], "hook": b.get("hook", ""), "rule": b.get("rule", "")})
    return out[-BLOCKS_SHOWN:][::-1]


# ---- the whole file ----

def project_samples(p: Project, samples: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """The samples from the project's first event to its end (now while it runs), thinned to SAMPLES_SHOWN."""
    if not p.timeline:
        return []
    a = ms(p.timeline[0]["at"])
    z = now.timestamp() if p.status == "running" else ms(p.ended or p.timeline[-1]["at"])
    inside = [s for s in samples if a <= ms(s["at"]) <= z]
    step = -(-len(inside) // SAMPLES_SHOWN) or 1
    return inside[::step]


def build(evs: list[dict[str, Any]], prs: Optional[list[dict[str, Any]]], pages: dict[str, str],
          blocks: list[dict[str, Any]], now: datetime, main: Optional[dict[str, Any]] = None,
          repo: Optional[Repo] = None) -> dict[str, Any]:
    since = (now - timedelta(days=DAYS)).date()
    sample_from = (now - timedelta(hours=SAMPLE_HOURS)).timestamp()   # compared as times: offsets differ across DST
    prs_ok = prs is not None
    prs = prs or []
    deploys = [e for e in evs if e["kind"] == "deploy"]
    samples = [e for e in evs if e["kind"] == "sample"]
    projects = build_projects([e for e in evs if e["kind"] != "sample"], prs, pages)
    for p in projects:
        p.samples = project_samples(p, samples, now)
    today = now.date().isoformat()
    merged = [{"number": p["number"], "title": p["title"], "branch": p["headRefName"], "at": local(p["mergedAt"]),
               "url": p["url"]} for p in prs if p["state"] == "MERGED" and local(p["mergedAt"])[:10] >= since.isoformat()]
    hosts = sorted({h for d in deploys for h in str(d.get("host", "")).split("+") if h})
    return {
        "schema": SCHEMA,
        "built": now.isoformat(timespec="seconds"),
        "repo": (repo or Repo("", "", ""))._asdict(),
        "github": prs_ok,
        "projects": [asdict(p) for p in projects],
        "open_prs": [{"number": p["number"], "title": p["title"], "branch": p["headRefName"], "draft": p.get("isDraft", False),
                      "at": local(p["createdAt"]), "url": p["url"]} for p in prs if p["state"] == "OPEN"],
        "merged": sorted(merged, key=lambda m: m["at"], reverse=True),
        "merged_today": sum(1 for m in merged if m["at"][:10] == today),
        "deploys": deploys[-DEPLOYS_SHOWN:][::-1],
        "last_deploy": {h: next(d for d in reversed(deploys) if h in str(d.get("host", "")).split("+")) for h in hosts},
        "samples": [e for e in samples if ms(e["at"]) >= sample_from],
        "blocks": blocks,
        "main": main,
        "events": [e for e in evs if e["kind"] != "sample"][-EVENTS_SHOWN:][::-1],
    }


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Write the status portal's work data.")
    ap.add_argument("out")
    ap.add_argument("--no-sample", action="store_true", help="do not take and log a host-load sample")
    args = ap.parse_args(argv)
    now = events.now()
    if not args.no_sample:
        try:
            events.append("sample", **sample())
        except OSError as e:
            print(f"work: sample not written: {e}", file=sys.stderr)
    since = (now - timedelta(days=DAYS)).date()
    repo = repo_info()
    data = build(list(events.read(since)), pull_requests(repo), wiki_pages(), hook_blocks(since=now - timedelta(days=1)),
                 now, main_ci(repo, now=now), repo)
    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
