"""make land (tools/agent/land.py): one PR through the queue, a fake GitHub in place of gh.

The fake answers the gh calls Lander makes from a dict of PRs, check runs and push runs; sleeping advances a fake
clock, so waits run in no time. Queue tickets go to a temp folder.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e5_helpers import ROOT, git_env, load, make_repos  # noqa: E402

LQ = load(ROOT / "tools/agent/land_queue.py", "land_queue")
L = load(ROOT / "tools/agent/land.py", "tmpl_land_test")
SHA1, SHA2, MERGED = "1" * 40, "2" * 40, "a" * 40


class FakeGitHub:
    def __init__(self, head: str = SHA1, draft: bool = False) -> None:
        self.pr: dict[str, Any] = {"state": "OPEN", "headRefOid": head, "headRefName": "agent/claude/x",
                                   "baseRefName": "main", "mergeable": "MERGEABLE", "isDraft": draft}
        self.checks: dict[str, str] = {SHA1: "success", SHA2: "success"}     # sha -> conclusion
        self.main_runs: list[dict[str, Any]] = [{"databaseId": 1, "status": "completed", "conclusion": "success",
                                                 "url": "u", "headSha": "0" * 40}]
        self.push_conclusion: str | None = "success"     # None: main's push run never registers
        self.calls: list[list[str]] = []
        self.on_view: Callable[[int], None] = lambda n: None
        self.views = 0

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        if args[:2] == ["repo", "view"]:
            return json.dumps({"nameWithOwner": "o/r"})
        if args[:2] == ["pr", "view"]:
            if "mergeCommit" in args[-1]:
                return json.dumps({"state": "MERGED", "mergeCommit": {"oid": MERGED}})
            self.views += 1
            self.on_view(self.views)
            return json.dumps(self.pr)
        if args[0] == "api":
            sha = args[1].split("/commits/")[1].split("/")[0]
            return json.dumps({"check_runs": [{"id": 5, "name": "check", "head_sha": sha, "status": "completed",
                                               "conclusion": self.checks[sha], "html_url": "c"}]})
        if args[:2] == ["run", "list"]:
            if "--commit" not in args:
                return json.dumps(self.main_runs)
            sha = args[args.index("--commit") + 1]
            if self.push_conclusion is None:
                return "[]"
            return json.dumps([{"databaseId": 9, "status": "completed", "conclusion": self.push_conclusion,
                                "url": "p", "headSha": sha}])
        if args[:2] in (["pr", "merge"], ["pr", "ready"]):
            return ""
        raise AssertionError(f"unexpected gh call {args}")

    def merges(self) -> list[list[str]]:
        return [c for c in self.calls if c[:2] == ["pr", "merge"]]


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.hooks: list[Callable[[], None]] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.now += max(s, 1)
        for hook in list(self.hooks):
            hook()


class LandCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.queue = Path(self._tmp.name) / "queue"
        self.gh = FakeGitHub()
        self.clock = Clock()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def lander(self, gh: FakeGitHub | None = None) -> Any:
        return L.Lander(gh=gh or self.gh, sleep=self.clock.sleep, clock=self.clock, poll=1, queue_dir=self.queue,
                        checkout=Path(self._tmp.name))

    def test_merges_at_the_head_without_admin_and_watches_main_by_full_sha(self) -> None:
        lander = self.lander()
        self.assertEqual(lander.land(7), 0)
        self.assertEqual(self.gh.merges(), [["pr", "merge", "7", "--merge", "--match-head-commit", SHA1]])
        self.assertFalse(any("--admin" in c for c in self.gh.calls))
        push = [c for c in self.gh.calls if "--commit" in c]
        self.assertTrue(push and push[0][push[0].index("--commit") + 1] == MERGED)
        self.assertIn("main's push run 9 passed (p)", lander.out)
        self.assertEqual(list(self.queue.glob("*.json")), [])      # the ticket is released

    def test_a_failed_check_refuses(self) -> None:
        self.gh.checks[SHA1] = "failure"
        self.assertEqual(self.lander().land(7), 1)
        self.assertEqual(self.gh.merges(), [])

    def test_main_red_refuses(self) -> None:
        self.gh.main_runs[0]["conclusion"] = "failure"
        self.assertEqual(self.lander().land(7), 1)
        self.assertEqual(self.gh.merges(), [])

    def test_conflict_and_closed_refuse(self) -> None:
        self.gh.pr["mergeable"] = "CONFLICTING"
        self.assertEqual(self.lander().land(7), 1)
        self.gh.pr.update(mergeable="MERGEABLE", state="CLOSED")
        self.assertEqual(self.lander().land(7), 1)
        self.assertEqual(self.gh.merges(), [])

    def test_behind_main_refuses_before_any_merge_call(self) -> None:
        self.gh.pr["mergeStateStatus"] = "BEHIND"
        self.assertEqual(self.lander().land(7), 1)
        self.assertEqual(self.gh.merges(), [])
        self.gh.pr["mergeStateStatus"] = "CLEAN"
        self.assertEqual(self.lander().land(7), 0)

    def test_main_red_after_the_merge_exits_4(self) -> None:
        self.gh.push_conclusion = "failure"
        self.assertEqual(self.lander().land(7), L.MAIN_RED_EXIT)

    def test_unwatched_main_exits_5(self) -> None:
        self.gh.push_conclusion = None
        self.assertEqual(self.lander().land(7), L.UNWATCHED_EXIT)

    def test_a_draft_is_marked_ready_only_after_its_check(self) -> None:
        self.gh.pr["isDraft"] = True
        self.assertEqual(self.lander().land(7), 0)
        names = [c[:2] for c in self.gh.calls]
        self.assertLess(names.index(["pr", "ready"]), names.index(["pr", "merge"]))
        self.gh2 = FakeGitHub(draft=True)
        self.gh2.checks[SHA1] = "failure"
        self.assertEqual(self.lander(self.gh2).land(8), 1)
        self.assertNotIn(["pr", "ready", "8"], self.gh2.calls)

    def test_follows_a_new_head_while_waiting_for_its_check(self) -> None:
        def push_new_head(views: int) -> None:
            if views == 2:
                self.gh.pr["headRefOid"] = SHA2
        self.gh.on_view = push_new_head
        lander = self.lander()
        self.assertEqual(lander.land(7), 0)
        self.assertEqual(self.gh.merges()[0][-1], SHA2)
        self.assertTrue(any(line.startswith("head moved from 111111111111 to 222222222222") for line in lander.out))

    def test_second_pr_lands_after_the_first_and_follows_its_own_new_head(self) -> None:
        first = LQ.LandQueue(self.queue, print).take(5, "other session", Path("/x"))
        order: list[str] = []

        def release_first() -> None:          # the first land ends after a few polls
            if self.clock.now >= 10 and first.path.exists():
                order.append("first released")
                first.path.unlink()
        self.clock.hooks.append(release_first)

        def push_during_turn(views: int) -> None:
            if self.clock.now >= 3:
                self.gh.pr["headRefOid"] = SHA2
        self.gh.on_view = push_during_turn
        real = self.gh.__call__

        def gh(args: list[str]) -> str:
            if args[:2] == ["pr", "merge"]:
                order.append("second merged")
            return real(args)
        lander = L.Lander(gh=gh, sleep=self.clock.sleep, clock=self.clock, poll=1, queue_dir=self.queue)
        self.assertEqual(lander.land(7), 0)
        self.assertEqual(order, ["first released", "second merged"])
        self.assertEqual(self.gh.merges()[0][-1], SHA2)
        self.assertTrue(any("waiting in the merge queue: place 2" in line for line in lander.out))

    def test_one_ticket_per_pr(self) -> None:
        LQ.LandQueue(self.queue, print).take(7, "s", Path("/x"))
        lander = self.lander()
        self.assertEqual(lander.land(7), 0)
        self.assertIn("already in the merge queue", lander.out[-1])
        self.assertEqual(self.gh.merges(), [])

    def test_detach_queues_and_returns(self) -> None:
        log_dir = Path(self._tmp.name) / "logs"
        started: list[list[str]] = []

        class Job:
            pid = 4242

        def spawn(argv: list[str], **kw: Any) -> Job:
            started.append(argv)
            ticket = Path(argv[argv.index("--ticket") + 1])
            data = json.loads(ticket.read_text())
            ticket.write_text(json.dumps({**data, "pid": os.getpid()}))     # the job adopts its ticket
            return Job()
        args = argparse.Namespace(pr=7, poll=1.0, squash=False, no_watch_main=False)
        self.assertEqual(L.detach(args, self.queue, log_dir, spawn, Path(self._tmp.name)), 0)
        self.assertIn("--watch", started[0])
        self.assertEqual(len(list(self.queue.glob("*.json"))), 1)
        self.assertTrue((log_dir / "7-t1.log").exists())

    def test_detach_runs_the_job_from_the_main_checkout(self) -> None:
        with mock.patch.dict(os.environ, git_env()):
            _, main, tree = make_repos(Path(self._tmp.name).resolve())
        cwds: list[Path] = []

        class Job:
            pid = os.getpid()       # the pid the fake job puts on its ticket, so detach does not wait

        def spawn(argv: list[str], **kw: Any) -> Job:
            cwds.append(Path(kw["cwd"]))
            ticket = Path(argv[argv.index("--ticket") + 1])
            ticket.write_text(json.dumps({**json.loads(ticket.read_text()), "pid": os.getpid()}))
            return Job()
        args = argparse.Namespace(pr=7, poll=1.0, squash=False, no_watch_main=False)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(L.detach(args, self.queue, Path(self._tmp.name) / "logs", spawn, tree), 0)
        self.assertEqual([c.resolve() for c in cwds], [main.resolve()])
        (ticket,) = self.queue.glob("*.json")
        self.assertEqual(json.loads(ticket.read_text())["checkout"], str(tree))   # the ticket still keeps it
        self.assertEqual(L.main_root(Path(self._tmp.name)), Path(self._tmp.name))   # not a repo: itself

    def test_housekeeping_runs_only_after_a_merge_with_main_watched_green(self) -> None:
        got: list[str] = []

        def tidy(branch: str) -> list[str]:
            got.append(branch)
            return ["removed the worktree"]

        lander = self.lander()
        lander.housekeeping = tidy
        self.assertEqual(lander.land(7), 0)
        lander.after_merge()
        self.assertEqual(got, ["agent/claude/x"])
        self.assertIn("removed the worktree", lander.out)
        for setup, watch in ((lambda: setattr(self.gh, "push_conclusion", "failure"), True), (lambda: None, False)):
            setup()
            other = self.lander()
            other.housekeeping = tidy
            other.land(8, watch_main=watch)
            self.assertFalse(other.main_green)
            other.after_merge()
        self.assertEqual(got, ["agent/claude/x"], "main red or unwatched: no housekeeping")

    def test_a_failed_housekeeping_is_a_line(self) -> None:
        lander = self.lander()
        lander.housekeeping = lambda branch: 1 / 0
        self.assertEqual(lander.land(7), 0)
        lander.after_merge()
        self.assertIn("housekeeping not run (ZeroDivisionError", lander.out[-1])

    def test_run_housekeeping_passes_the_branch_and_reports_each_step(self) -> None:
        root = Path(self._tmp.name) / "repo"
        for script in ("tools/agent/worktrees.py", "tools/agent/orient.py"):
            (root / script).parent.mkdir(parents=True, exist_ok=True)
            (root / script).write_text("import sys\nprint(' '.join(sys.argv[1:]))\nsys.exit(len(sys.argv) - 2)\n")
        lines = L.run_housekeeping("agent/claude/x", root)
        self.assertEqual(lines, ["housekeeping after the merge of agent/claude/x:",
                                 f"  sweep --landed agent/claude/x --land-pid {os.getpid()}",
                                 "  worktrees.py exited 4", "  drop-stale"])

    def test_events_log_lines_carry_the_date(self) -> None:
        lander = self.lander()
        lander.log_dir = Path(self._tmp.name) / "logs"
        lander.event(7, 0, "merged abc, main green")
        line = (lander.log_dir / LQ.EVENTS).read_text().strip()
        self.assertRegex(line, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d ticket \? PR #7 exit 0: merged abc, main green$")

    def test_end_reason(self) -> None:
        self.assertEqual(L.end_reason(["Merged #7: abc"], 4), "merged abc, main red")
        self.assertEqual(L.end_reason(["x", "STOP: no. Nothing was merged."], 1), "STOP: no. Nothing was merged.")


if __name__ == "__main__":
    unittest.main()
