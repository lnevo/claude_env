"""The status portal: the event log (tools/agent/events.py), the work data (tools/status/work.py) and the build
(tools/status/build.py). Every event goes to a temporary folder; fakes answer git and gh, so nothing reads GitHub."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools" / "agent"))
sys.path.insert(0, str(ROOT / "tools" / "status"))
import build  # noqa: E402
import events  # noqa: E402
import land  # noqa: E402
import work  # noqa: E402
import worktrees  # noqa: E402

TZ = timezone(timedelta(hours=-5))
PROJECTS_JS = ROOT / "tools/status/site/work/projects.js"
JS_STUBS = ("global.window={};global.Portal={esc:s=>String(s??'').replace(/[&<>\"']/g,c=>'&#'+c.charCodeAt(0)+';'),"
            "short:String,hm:String,ms:Date.parse,when:String,REPO:'',out:()=>''};")


def at(hhmm: str, day: str = "2026-11-30") -> str:
    return datetime.fromisoformat(f"{day}T{hhmm}:00").replace(tzinfo=TZ).isoformat()


def new_york(test: unittest.TestCase) -> None:
    """Run `test` on New York's clock: ETAs are read on the host's local clock, and CI runs in UTC."""
    old = os.environ.get("TZ")
    os.environ["TZ"] = "America/New_York"
    time.tzset()

    def back() -> None:
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()
    test.addCleanup(back)


def temp_events(test: unittest.TestCase) -> Path:
    """A temporary event folder, named by CLAUDE_EVENTS_DIR for the test."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    patch = mock.patch.dict(os.environ, {events.EVENTS_ENV: tmp.name})
    patch.start()
    test.addCleanup(patch.stop)
    return Path(tmp.name)


def logged(folder: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for f in sorted(folder.glob("*.jsonl")) for line in f.read_text().splitlines()]


def node(script: str) -> Any:
    out = subprocess.run(["node", "-e", JS_STUBS + PROJECTS_JS.read_text() + ";" + script], capture_output=True,
                         text=True, check=True, env={**os.environ, "TZ": "America/New_York"}).stdout
    return json.loads(out)


class FakeRun:
    """Stands in for subprocess.run: answers git and gh from a table of (argument prefix, stdout)."""

    def __init__(self, answers: list[tuple[list[str], str]]) -> None:
        self.answers = answers
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        words = [w for w in cmd if w not in ("-C", str(work.REPO))]
        for prefix, out in self.answers:
            if words[:len(prefix)] == prefix:
                return subprocess.CompletedProcess(cmd, 0, out, "")
        raise subprocess.CalledProcessError(1, cmd, "", "no such answer")


class EventsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = temp_events(self)

    def test_append_writes_one_line_per_event_in_the_days_file(self) -> None:
        when = datetime(2026, 11, 30, 12, 0, tzinfo=TZ)
        events.append("note", "eta moved", at=when, lane="SP-4", eta="14:00", blocker="")
        events.append("merge", "merged abc", at=when + timedelta(minutes=1), pr=7, commit="abc")
        lines = (self.dir / "2026-11-30.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0]), {"at": "2026-11-30T12:00:00-05:00", "kind": "note", "text": "eta moved",
                                                "lane": "SP-4", "eta": "14:00"})

    def test_unknown_kind_is_refused_and_off_writes_nothing(self) -> None:
        with self.assertRaises(ValueError):
            events.append("gossip", "x")
        with mock.patch.dict(os.environ, {events.EVENTS_ENV: "off"}):
            self.assertEqual(events.append("note", "x")["kind"], "note")
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_read_skips_older_days_and_bad_lines(self) -> None:
        (self.dir / "2026-11-28.jsonl").write_text('{"at": "a", "kind": "note"}\n')
        (self.dir / "2026-11-30.jsonl").write_text('{"at": "b", "kind": "note"}\nnot json\n[1]\n{"kind": "note"}\n')
        self.assertEqual([e["at"] for e in events.read(date(2026, 11, 29))], ["b"])

    def test_a_pr_or_exit_that_is_no_integer_is_refused_and_nothing_written(self) -> None:
        for bad in ({"pr": "7\"><img src=x onerror=alert(1)>"}, {"exit": "0x"}, {"pr": True}):
            with self.assertRaises(ValueError):
                events.append("merge", "x", **bad)
        cli = subprocess.run([sys.executable, str(ROOT / "tools/agent/events.py"), "note", "x", "pr=7 onclick=1"],
                             capture_output=True, text=True)
        self.assertEqual(cli.returncode, 2)
        self.assertIn("pr must be an integer", cli.stderr)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_a_note_with_a_lane_but_no_project_is_refused(self) -> None:
        cli = subprocess.run([sys.executable, str(ROOT / "tools/agent/events.py"), "note", "x", "lane=L1", "eta=14:00"],
                             capture_output=True, text=True)
        self.assertEqual(cli.returncode, 2)
        self.assertIn("needs PROJECT", cli.stderr)
        self.assertEqual(list(self.dir.iterdir()), [])
        subprocess.run([sys.executable, str(ROOT / "tools/agent/events.py"), "note", "x", "lane=L1", "project=p"], check=True)
        self.assertEqual(len(logged(self.dir)), 1)

    def test_cli_keeps_text_as_text_and_pr_and_exit_as_numbers(self) -> None:
        subprocess.run([sys.executable, str(ROOT / "tools/agent/events.py"), "deploy", "site deploy exit 0", "host=site",
                        "pr=12", "exit=0", "commit=1234567", "lane=7", "eta=1430"], check=True)
        (ev,) = logged(self.dir)
        self.assertEqual((ev["kind"], ev["pr"], ev["exit"], ev["commit"], ev["lane"], ev["eta"]),
                         ("deploy", 12, 0, "1234567", "7", "1430"))

    def test_the_default_folder_is_under_the_main_checkouts_cache(self) -> None:
        with mock.patch.dict(os.environ, {events.EVENTS_ENV: ""}):
            got = events.events_dir()
        self.assertEqual(got.parent.parent, Path.home() / ".cache")
        self.assertEqual(got.name, "events")


class ToolEventsTest(unittest.TestCase):
    """make wt and make land write their events."""

    def setUp(self) -> None:
        self.dir = temp_events(self)

    def test_make_wt_names_the_branch_project_and_lane(self) -> None:
        worktrees.record_new("sp-4", "agent/claude/sp-4", "status-portal", "SP-4")
        worktrees.record_new("misc", "agent/claude/misc")
        self.assertEqual([(e["kind"], e["branch"], e.get("project"), e.get("lane")) for e in logged(self.dir)],
                         [("worktree", "agent/claude/sp-4", "status-portal", "SP-4"),
                          ("worktree", "agent/claude/misc", None, None)])

    def test_a_land_job_logs_a_merge_with_its_commit_else_a_land_with_its_exit(self) -> None:
        land.status_event(7, 0, land.end_reason(["Merged #7: abc123"], 0))
        land.status_event(8, land.MAIN_RED_EXIT, land.end_reason(["Merged #8: def456"], land.MAIN_RED_EXIT))
        land.status_event(9, 1, land.end_reason(["STOP: #9 is closed"], 1))
        got = [(e["kind"], e["pr"], e.get("commit"), e.get("exit")) for e in logged(self.dir)]
        self.assertEqual(got, [("merge", 7, "abc123", None), ("merge", 8, "def456", None), ("land", 9, None, 1)])


PAGE = ("# Status portal\n\nStatus: active\nClaimed: agent/claude/sp-4, /x/.claude/worktrees/sp-4, since 2026-11-30 12:00\n"
        "Coordinator: lead, since 2026-11-30 12:00\n")


def pr(number: int, branch: str, state: str, merged: str | None = None) -> dict[str, Any]:
    return {"number": number, "title": f"PR {number}", "state": state, "headRefName": branch,
            "createdAt": "2026-11-30T17:00:00Z", "mergedAt": merged, "closedAt": merged,
            "url": f"https://example.invalid/{number}", "isDraft": False}


class ProjectsTest(unittest.TestCase):
    def test_make_wt_with_project_and_no_lane_files_the_lane_under_its_topic(self) -> None:
        evs: list[dict[str, Any]] = [
            {"at": at("12:00"), "kind": "worktree", "branch": "agent/claude/fix", "topic": "fix", "project": "p"},
            {"at": at("12:10"), "kind": "note", "project": "p", "text": "Owner: ruling"},
            {"at": at("12:30"), "kind": "merge", "text": "merged abc", "pr": 9, "commit": "abc"},
            {"at": at("12:40"), "kind": "note", "lane": "L9", "eta": "14:00", "text": "old line, no project"}]
        (p,) = work.build_projects(evs, [pr(9, "agent/claude/fix", "MERGED", "2026-11-30T17:30:00Z")], {})
        (lane,) = p.lanes                                   # the project-wide note adds no lane; the old line is skipped
        self.assertEqual((lane.id, lane.status, lane.started, lane.prs), ("fix", "merged", at("12:00"), [9]))
        self.assertEqual(len(p.timeline), 3)

    def test_wiki_status_reads_title_status_and_coordinator(self) -> None:
        self.assertEqual(work.wiki_status(PAGE), ("Status portal", "running", "lead, since 2026-11-30 12:00"))
        self.assertEqual(work.wiki_status("# X\n\nStatus: done (2026-11-29)\n")[1], "done")

    def test_a_branch_named_by_make_wt_carries_its_prs_into_the_lane(self) -> None:
        evs: list[dict[str, Any]] = [{"at": at("12:00"), "kind": "worktree", "branch": "agent/claude/sp-4", "topic": "sp-4",
                "project": "status-portal", "lane": "SP-4"},
               {"at": at("12:30"), "kind": "merge", "text": "merged abc", "pr": 41, "commit": "abc"}]
        prs = [pr(41, "agent/claude/sp-4", "MERGED", "2026-11-30T17:30:00Z"), pr(42, "agent/claude/other", "OPEN")]
        (p,) = work.build_projects(evs, prs, {"status-portal": PAGE})
        self.assertEqual((p.title, p.status, p.coordinator), ("Status portal", "running", "lead, since 2026-11-30 12:00"))
        self.assertEqual(p.claims, ["agent/claude/sp-4, /x/.claude/worktrees/sp-4, since 2026-11-30 12:00"])
        (lane,) = p.lanes
        self.assertEqual((lane.id, lane.status, lane.prs, lane.branch), ("SP-4", "merged", [41], "agent/claude/sp-4"))
        self.assertEqual([e["kind"] for e in p.timeline], ["worktree", "merge"])   # the merge found its lane by its PR

    def test_an_open_pr_is_review_and_a_blocker_note_wins(self) -> None:
        evs = [{"at": at("12:00"), "kind": "worktree", "branch": "b1", "topic": "t", "project": "p", "lane": "L1"},
               {"at": at("12:00"), "kind": "worktree", "branch": "b2", "topic": "u", "project": "p", "lane": "L2"},
               {"at": at("12:10"), "kind": "note", "text": "waits", "project": "p", "lane": "L2", "blocker": "waits on owner"}]
        (p,) = work.build_projects(evs, [pr(1, "b1", "OPEN"), pr(2, "b2", "OPEN")], {})
        self.assertEqual({ln.id: ln.status for ln in p.lanes}, {"L1": "review", "L2": "blocked"})
        self.assertEqual(p.lanes[1].blocker, "waits on owner")

    def test_any_open_pr_keeps_the_lane_in_review(self) -> None:
        evs = [{"at": at("12:00"), "kind": "worktree", "branch": "b", "topic": "t", "project": "p", "lane": "L"}]
        (p,) = work.build_projects(evs, [pr(38, "b", "OPEN"), pr(40, "b", "MERGED", "2026-11-30T17:30:00Z")], {})
        self.assertEqual((p.lanes[0].status, p.lanes[0].prs), ("review", [38, 40]))

    def test_a_lane_that_moves_on_drops_its_blocker(self) -> None:
        evs = [{"at": at("12:00"), "kind": "lane", "project": "p", "lane": "L", "status": "running", "text": "go"},
               {"at": at("12:10"), "kind": "note", "project": "p", "lane": "L", "blocker": "waits on owner", "text": "wait"},
               {"at": at("12:20"), "kind": "lane", "project": "p", "lane": "L", "status": "done", "text": "done"}]
        (p,) = work.build_projects(evs, [], {})
        self.assertEqual((p.lanes[0].status, p.lanes[0].blocker), ("done", ""))

    def test_project_events_set_status_only_without_a_wiki_status(self) -> None:
        evs = [{"at": at("11:59"), "kind": "project", "project": "p", "status": "running", "text": "start"},
               {"at": at("13:00"), "kind": "project", "project": "p", "status": "done", "text": "end"}]
        (p,) = work.build_projects(evs, [], {})
        self.assertEqual((p.status, p.ended), ("done", at("13:00")))
        (q,) = work.build_projects(evs, [], {"p": PAGE})
        self.assertEqual(q.status, "running")       # the page says active; the page wins

    def test_active_pages_show_without_events_and_unowned_events_stay_global(self) -> None:
        evs = [{"at": at("12:00"), "kind": "deploy", "host": "site", "exit": 0, "text": "site deploy"}]
        projects = work.build_projects(evs, [], {"a": PAGE, "b": "# B\n\nStatus: done\n"})
        self.assertEqual([(p.id, p.timeline) for p in projects], [("a", [])])


class EtaTest(unittest.TestCase):
    def setUp(self) -> None:
        new_york(self)

    def test_an_eta_past_midnight_is_the_next_day_and_bad_etas_are_no_time(self) -> None:
        self.assertEqual(work.eta_at("00:15", at("22:44")), at("00:15", "2026-12-01"))
        self.assertEqual(work.eta_at("1430", at("12:00")), at("14:30"))
        self.assertEqual(work.eta_at("11:30", at("12:00")), at("11:30"))   # a little late is still today
        self.assertEqual((work.eta_at("soon", at("12:00")), work.eta_at("25:00", at("12:00"))), ("", ""))
        evs = [{"at": at("22:44"), "kind": "note", "project": "p", "lane": "L", "eta": "00:15", "text": "eta"}]
        (p,) = work.build_projects(evs, [], {})
        self.assertEqual((p.lanes[0].eta, p.lanes[0].eta_at), ("00:15", at("00:15", "2026-12-01")))

    def test_an_eta_up_to_an_hour_before_the_note_stays_on_its_day_across_midnight_and_a_week(self) -> None:
        self.assertEqual(work.eta_at("23:50", at("00:05", "2026-12-01")), at("23:50"))           # 15 min late
        self.assertEqual(work.eta_at("23:00", at("00:05", "2026-12-01")), at("23:00", "2026-12-01"))   # over an hour: tonight
        # 2026-11-30 is a Monday, 2026-12-02 a Wednesday
        self.assertEqual(work.eta_at("Tue 23:50", at("00:05", "2026-12-02")), at("23:50", "2026-12-01"))
        self.assertEqual(work.eta_at("Tue 22:00", at("00:05", "2026-12-02")), at("22:00", "2026-12-08"))
        self.assertEqual(work.eta_at("Mon 11:30", at("12:00")), at("11:30"))
        self.assertEqual(work.eta_at("Mon 10:30", at("12:00")), at("10:30", "2026-12-07"))

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_the_page_reads_etas_both_ways_as_work_py_does(self) -> None:
        cases = [("23:50", at("00:05", "2026-12-01")), ("23:00", at("00:05", "2026-12-01")), ("00:15", at("22:44")),
                 ("Tue 23:50", at("00:05", "2026-12-02")), ("Tue 22:00", at("00:05", "2026-12-02")),
                 ("Mon 10:30", at("12:00")), ("thursday 14:00", at("12:00"))]
        got = node(f"console.log(JSON.stringify({json.dumps(cases)}.map(([e,f])=>window.Work.etaAt(e,Date.parse(f)))))")
        want = [datetime.fromisoformat(work.eta_at(e, f)).timestamp() * 1000 for e, f in cases]
        self.assertEqual(got, want)

    def test_an_eta_can_name_a_weekday_or_a_date(self) -> None:
        # 2026-11-30 is a Monday
        self.assertEqual(work.eta_at("Thu 14:00", at("12:00")), at("14:00", "2026-12-03"))
        self.assertEqual(work.eta_at("mon 09:00", at("12:00")), at("09:00", "2026-12-07"))   # this Monday's has passed
        self.assertEqual(work.eta_at("MONDAY 11:30", at("12:00")), at("11:30"))
        self.assertEqual(work.eta_at("2026-12-05 08:15", at("12:00")), at("08:15", "2026-12-05"))
        self.assertEqual(work.eta_at("2026-12-05T0815", at("12:00")), at("08:15", "2026-12-05"))
        for bad in ("Xyz 14:00", "Satellite 10:00", "Thursdayish 14:00", "2026-13-05 08:15"):
            self.assertEqual(work.eta_at(bad, at("12:00")), "", bad)
        # across the spring change (2027-03-14): the ETA keeps its wall-clock time, in the new offset
        self.assertEqual(work.eta_at("Tue 14:00", "2027-03-11T12:00:00-05:00"), "2027-03-16T14:00:00-04:00")

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_the_page_places_an_eta_from_the_note_that_gave_it(self) -> None:
        p = {"status": "running", "timeline": [{"at": at("00:31"), "kind": "worktree"},
                                               {"at": at("22:44"), "kind": "note", "lane": "L", "eta": "00:15"}],
             "lanes": [{"id": "L", "status": "running", "eta": "00:15", "updated": at("22:50"), "prs": []}]}
        got = node(f"const p={json.dumps(p)},svg=window.Work.chronology(p,Date.parse('{at('23:55')}'));"
                   "console.log(JSON.stringify({svg,thu:new Date(window.Work.etaAt('thursday 14:00',"
                   "Date.parse('2026-11-30T12:00:00-05:00'))).toISOString(),bad:window.Work.etaAt('Satellite 10:00',0)}))")
        self.assertIn("ETA 00:15", got["svg"])
        self.assertIn(">2026-12-01<", got["svg"])                  # the axis runs past midnight to the ETA
        self.assertEqual((got["thu"], got["bad"]), ("2026-12-03T19:00:00.000Z", None))   # weekdays read as work.py does


@unittest.skipUnless(shutil.which("node"), "node not installed")
class PrLinkTest(unittest.TestCase):
    def test_only_a_positive_integer_renders_and_it_is_escaped(self) -> None:
        got = node("Portal.REPO='https://h.invalid/o/r\"x';console.log(JSON.stringify("
                   "[7,'12','7\"><img src=x onerror=alert(1)>',0,-3,'1.5',null].map(window.Work.prLink)))")
        self.assertEqual(got[0], '<a href="https://h.invalid/o/r&#34;x/pull/7">#7</a>')
        self.assertEqual(got[1], '<a href="https://h.invalid/o/r&#34;x/pull/12">#12</a>')
        self.assertEqual(got[2:], ["", "", "", "", ""])


@unittest.skipUnless(shutil.which("node"), "node not installed")
class TimelineGapsTest(unittest.TestCase):
    def test_the_timeline_cuts_idle_hours_out_of_its_axis(self) -> None:
        got = node("const h=3600e3,ts=[0,0.5*h,6*h,6.5*h,30*h],{X,segs,breaks}=window.Work.axis(ts,28,972);"
                   "console.log(JSON.stringify({n:segs.length,b:breaks.length,x:ts.map(t=>Math.round(X(t)))}))")
        self.assertEqual((got["n"], got["b"]), (3, 2))     # three runs, the 5.5 h and 23.5 h gaps cut
        self.assertEqual(got["x"], sorted(got["x"]))
        self.assertGreater(got["x"][1] - got["x"][0], 150)  # half an hour keeps real width on a 30-hour project

    def test_many_breaks_shrink_to_fit_and_name_the_real_gap(self) -> None:
        got = node("const h=3600e3,ts=[...Array(40).keys()].map(i=>i*3*h).concat([0.1*h]).sort((a,b)=>a-b),"
                   "{X,k}=window.Work.axis(ts,28,972),{breaks:b2}=window.Work.axis([10*h,(10+100/60)*h],28,972);"
                   "console.log(JSON.stringify({k,x:ts.map(X),gap:(b2[0].b-b2[0].a)/60e3}))")
        self.assertGreater(got["k"], 0)                     # 40 runs still fit the 944 px axis
        self.assertEqual(got["x"], sorted(got["x"]))
        self.assertTrue(28 <= min(got["x"]) and max(got["x"]) <= 972)
        self.assertAlmostEqual(got["gap"], 100)             # the break names the gap between the dots, not the padding


class GitAndGitHubTest(unittest.TestCase):
    RUNS = [{"conclusion": None, "status": "in_progress", "createdAt": "2026-11-30T19:20:00Z",
             "updatedAt": "2026-11-30T19:21:00Z", "headSha": "a" * 40, "url": "u1"},
            {"conclusion": "success", "status": "completed", "createdAt": "2026-11-30T19:00:00Z",
             "updatedAt": "2026-11-30T19:04:00Z", "headSha": "b" * 40, "url": "u2"},
            {"conclusion": "failure", "status": "completed", "createdAt": "2026-11-30T18:00:00Z",
             "updatedAt": "2026-11-30T18:10:00Z", "headSha": "c" * 40, "url": "u3"}]

    def test_remote_forms_local_paths_and_other_hosts(self) -> None:
        self.assertEqual(work.parse_remote("ssh://git@github.com:22/acme/widgets.git"), ("github.com", "acme/widgets"))
        self.assertEqual(work.parse_remote("git@git.example.com:acme/widgets.git"), ("git.example.com", "acme/widgets"))
        for local in ("../x/y", "/abs/path", "/abs/o/r.git", "file:///srv/o/r.git", "./o/r", "C:/o/r",
                      "https://github.com/acme"):
            self.assertIsNone(work.parse_remote(local), local)
        repo = work.repo_info(FakeRun([(["git", "remote", "get-url", "origin"], "https://git.example.com/acme/widgets\n")]))
        self.assertEqual(repo, work.Repo("widgets", "acme/widgets", "https://git.example.com/acme/widgets", "git.example.com"))
        envs: list[Any] = []

        def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
            envs.append(kw.get("env"))
            return subprocess.CompletedProcess(cmd, 0, "[]", "")
        work.pull_requests(repo, run)
        work.pull_requests(work.Repo("w", "acme/w", "https://github.com/acme/w"), run)
        self.assertEqual((envs[0]["GH_HOST"], envs[1]), ("git.example.com", None))

    def test_the_repo_comes_from_the_origin_remote(self) -> None:
        for url in ("git@github.com:acme/widgets.git", "https://github.com/acme/widgets", "ssh://git@github.com/acme/widgets.git/"):
            got = work.repo_info(FakeRun([(["git", "remote", "get-url", "origin"], url + "\n")]))
            self.assertEqual(got, work.Repo("widgets", "acme/widgets", "https://github.com/acme/widgets"), url)
        no_remote = work.repo_info(FakeRun([]))
        self.assertEqual((no_remote.slug, no_remote.url), ("", ""))
        self.assertTrue(no_remote.name)                     # the folder name

    def test_gh_reads_prs_and_runs_for_that_repo(self) -> None:
        repo = work.Repo("widgets", "acme/widgets", "https://github.com/acme/widgets")
        run = FakeRun([(["gh", "pr", "list"], json.dumps([pr(5, "x", "OPEN")])), (["gh", "run", "list"], json.dumps(self.RUNS)),
                       (["git", "rev-list"], "12\n")])
        self.assertEqual([p["number"] for p in work.pull_requests(repo, run) or []], [5])
        got = work.main_ci(repo, run, datetime(2026, 11, 30, 15, 0, tzinfo=TZ))
        assert got is not None
        self.assertEqual((got["status"], got["conclusion"], got["sha"], got["median_min"], got["commits_today"]),
                         ("in_progress", None, "a" * 12, 10.0, 12))
        gh_calls = [c for c in run.calls if c[0] == "gh"]
        self.assertTrue(all(c[-2:] == ["--repo", "acme/widgets"] for c in gh_calls))

    def test_github_down_is_none(self) -> None:
        repo = work.Repo("w", "", "")
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertIsNone(work.pull_requests(repo, FakeRun([])))
        self.assertIsNone(work.main_ci(repo, FakeRun([])))
        self.assertFalse(work.build([], None, {}, [], datetime(2026, 11, 30, tzinfo=TZ))["github"])

    def test_wiki_pages_come_from_origin_main_without_the_template(self) -> None:
        run = FakeRun([(["git", "ls-tree"], "wiki/projects/_TEMPLATE.md\nwiki/projects/a.md\nwiki/projects/notes.txt\n"),
                       (["git", "show", "origin/main:wiki/projects/a.md"], PAGE)])
        self.assertEqual(work.wiki_pages(run), {"a": PAGE})
        self.assertEqual(work.wiki_pages(FakeRun([])), {})


class WorkDataTest(unittest.TestCase):
    def test_build_summarises_prs_deploys_and_samples(self) -> None:
        now = datetime(2026, 11, 30, 13, 0, tzinfo=TZ)
        evs = [{"at": at("12:00"), "kind": "deploy", "host": "app+docs", "exit": 0, "text": "deploy"},
               {"at": at("12:05"), "kind": "deploy", "host": "site", "exit": 1, "text": "site"},
               {"at": at("12:59"), "kind": "sample", "load1": 2.0, "cpus": 8},
               {"at": at("10:00", "2026-11-29"), "kind": "sample", "load1": 1.0, "cpus": 8}]
        prs = [pr(5, "x", "OPEN"), pr(6, "y", "MERGED", "2026-11-30T17:10:00Z"), pr(7, "z", "MERGED", "2026-11-01T17:10:00Z")]
        d = work.build(evs, prs, {}, [], now, repo=work.Repo("widgets", "acme/widgets", "https://github.com/acme/widgets"))
        self.assertEqual((d["schema"], d["github"], d["repo"]["name"]), (work.SCHEMA, True, "widgets"))
        self.assertEqual([p["number"] for p in d["open_prs"]], [5])
        self.assertEqual([m["number"] for m in d["merged"]], [6])  # #7 is older than the page's 14 days
        self.assertEqual(d["merged_today"], 1)
        self.assertEqual({h: e["exit"] for h, e in d["last_deploy"].items()}, {"app": 0, "docs": 0, "site": 1})
        self.assertEqual(len(d["samples"]), 1)
        self.assertEqual([e["kind"] for e in d["events"]], ["deploy", "deploy"])  # samples stay out of the feed

    def test_samples_are_kept_by_time_across_offsets(self) -> None:
        now = datetime(2026, 11, 30, 13, 0, tzinfo=TZ)
        evs = [{"at": "2026-11-30T17:30:00+00:00", "kind": "sample", "load1": 1.0, "cpus": 8},   # 12:30 here
               {"at": "2026-11-29T13:30:00-04:00", "kind": "sample", "load1": 1.0, "cpus": 8}]   # yesterday: out
        self.assertEqual(len(work.build(evs, [], {}, [], now)["samples"]), 1)

    def test_project_samples_cover_the_projects_span_and_are_thinned(self) -> None:
        p = work.Project("p", "P", "done", "wiki/projects/p.md",
                         timeline=[{"at": at("12:00"), "kind": "note"}, {"at": at("13:00"), "kind": "note"}], ended=at("13:00"))
        samples = [{"at": at(f"{11 + i // 60:02d}:{i % 60:02d}"), "kind": "sample"} for i in range(180)]
        with mock.patch.object(work, "SAMPLES_SHOWN", 20):
            got = work.project_samples(p, samples, datetime(2026, 11, 30, 14, 0, tzinfo=TZ))
        self.assertLessEqual(len(got), 20)
        self.assertTrue(all(at("12:00") <= s["at"] <= at("13:00") for s in got))

    def test_hook_blocks_newest_first_since_a_time(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "blocks.jsonl"
            f.write_text('{"at": "2026-11-29T10:00:00-05:00", "hook": "h", "rule": "old"}\nbad\n'
                         '{"at": "2026-11-30T10:00:00-05:00", "hook": "h", "rule": "a"}\n'
                         '{"at": "2026-11-30T11:00:00-05:00", "hook": "h", "rule": "b"}\n')
            got = work.hook_blocks(f, since=datetime(2026, 11, 30, tzinfo=TZ))
        self.assertEqual([b["rule"] for b in got], ["b", "a"])

    def test_main_writes_work_json_and_logs_a_sample(self) -> None:
        folder = temp_events(self)
        repo = work.Repo("widgets", "", "")
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(work, "repo_info", return_value=repo), \
                mock.patch.object(work, "pull_requests", return_value=[]), \
                mock.patch.object(work, "main_ci", return_value=None), \
                mock.patch.object(work, "wiki_pages", return_value={"a": PAGE}), \
                mock.patch.object(work, "hook_blocks", return_value=[]), \
                mock.patch.object(work, "sample", return_value={"load1": 1.0, "cpus": 8, "sessions": 1, "subagents": 0}):
            out = Path(d) / "work.json"
            self.assertEqual(work.main([str(out)]), 0)
            data = json.loads(out.read_text())
        self.assertEqual(([p["id"] for p in data["projects"]], data["repo"]["name"], len(data["samples"])), (["a"], "widgets", 1))
        self.assertEqual([e["kind"] for e in logged(folder)], ["sample"])


class BuildTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for name, value in (("NOTED", self.tmp / "noted"), ("PUBLISH_LOCK", self.tmp / "publish.lock"),
                            ("CODE_CACHE", self.tmp / "code")):
            patch = mock.patch.object(build, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.err = io.StringIO()
        quiet = mock.patch("sys.stderr", self.err)
        quiet.start()
        self.addCleanup(quiet.stop)

    def test_a_build_replaces_out_whole_so_a_deleted_page_goes(self) -> None:
        out = self.tmp / "site"
        (out / "old").mkdir(parents=True)
        (out / "old" / "gone.html").write_text("stale")
        with mock.patch.object(build.work, "main", side_effect=lambda a: Path(a[0]).write_text("{}")):
            build.build(out, from_checkout=True, sample=False)
        self.assertFalse((out / "old").exists())
        self.assertTrue((out / "data" / "work.json").is_file())
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir() if p.name.startswith(".site")), [])  # no temp left
        with mock.patch.object(build.work, "main", side_effect=OSError("disk full")), self.assertRaises(OSError):
            build.build(out, from_checkout=True, sample=False)
        self.assertTrue((out / "data" / "work.json").is_file())     # a failed build leaves the last good one

    def test_a_local_build_writes_the_pages_and_the_data_into_out(self) -> None:
        out = self.tmp / "site"
        with mock.patch.object(build.work, "main", side_effect=lambda a: Path(a[0]).write_text("{}")) as data, \
                mock.patch.dict(os.environ, {build.PUBLISH_ENV: "touch \"$PORTAL_OUT/published\""}):
            self.assertEqual(build.main([str(out), "--from-checkout", "--no-sample"]), 0)
        for page in ("index.html", "work/index.html", "work/project.html", "shared/portal.js", "data/work.json"):
            self.assertTrue((out / page).is_file(), page)
        self.assertEqual(data.call_args.args[0][1:], ["--no-sample"])
        self.assertFalse((out / "published").exists())     # a preview from the checkout never publishes

    def test_the_publish_command_runs_on_out(self) -> None:
        out = self.tmp / "site"
        out.mkdir()
        with mock.patch.dict(os.environ, {build.PUBLISH_ENV: "echo \"$PORTAL_OUT\" > \"$PORTAL_OUT/published\""}):
            self.assertEqual(build.publish(out), 0)
            self.assertEqual((out / "published").read_text().strip(), str(out))
        with mock.patch.dict(os.environ, {build.PUBLISH_ENV: "exit 3"}):
            self.assertEqual(build.publish(out), 3)

    def test_with_no_publish_command_it_stays_local_and_says_so_once(self) -> None:
        with mock.patch.dict(os.environ, {build.PUBLISH_ENV: ""}):
            self.assertEqual(build.publish(self.tmp), 0)
            self.assertEqual(build.publish(self.tmp), 0)
        self.assertEqual(self.err.getvalue().count("built locally"), 1)

    def test_a_publish_still_going_skips_this_one(self) -> None:
        import fcntl
        build.PUBLISH_LOCK.touch()
        with build.PUBLISH_LOCK.open("a") as held, mock.patch.dict(os.environ, {build.PUBLISH_ENV: "exit 9"}):
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(build.publish(self.tmp), 0)
        self.assertIn("still going", self.err.getvalue())

    def test_the_build_runs_origin_mains_code_and_falls_back_to_its_own(self) -> None:
        tar = io.BytesIO()
        with tarfile.open(fileobj=tar, mode="w") as tf:
            body = b"# origin/main's build.py\n"
            info = tarfile.TarInfo("tools/status/build.py")
            info.size = len(body)
            tf.addfile(info, io.BytesIO(body))
        answers = {"rev-parse": "abc123\n", "archive": tar.getvalue()}
        out = self.tmp / "out"
        with mock.patch.object(build, "fetch_if_due"), \
                mock.patch.object(build, "git", side_effect=lambda *a, binary=False: answers[a[0]]), \
                mock.patch.object(build.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as rerun, \
                mock.patch.object(build, "publish", return_value=0) as publish, \
                mock.patch.object(build, "build") as local:
            self.assertEqual(build.main([str(out)]), 0)
            cmd = rerun.call_args.args[0]
            self.assertEqual(cmd[1], str(self.tmp / "code" / "abc123" / "tools" / "status" / "build.py"))
            self.assertEqual(cmd[3:5], ["--this-code", "--no-publish"])
            self.assertEqual(rerun.call_args.kwargs["env"][events.REPO_ENV], str(build.REPO))
            self.assertEqual(Path(cmd[1]).read_bytes(), body)          # origin/main's copy, extracted
            local.assert_not_called()
            publish.assert_called_once_with(out.resolve())             # the outer run publishes the good build
            rerun.return_value = subprocess.CompletedProcess([], 1)
            build.main([str(out)])
            self.assertEqual(local.call_args.args[2], False)           # main's code failed: no second sample


if __name__ == "__main__":
    unittest.main()
