"""Agent worktrees: `new` makes the branch and folder; the sweep removes only merged, clean, idle worktrees.

Temporary repos stand in for the project and a fake `gh` on PATH stands in for GitHub, so nothing here reaches
the network or the real worktrees.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


WT = load(ROOT / "tools/agent/worktrees.py", "tmpl_worktrees_test")
BUSY = sys.modules["worktree_busy"]
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


def sh(*args: str, cwd: str) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


class Project(unittest.TestCase):
    """A bare origin, a main checkout cloned from it, and a fake gh that prints $FAKE_GH_JSON's file."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        origin, self.main = f"{self.tmp}/origin.git", f"{self.tmp}/main"
        sh("git", "init", "-q", "--bare", "-b", "main", origin, cwd=self.tmp)
        sh("git", "clone", "-q", origin, self.main, cwd=self.tmp)
        for key, value in (("user.email", "t@example.invalid"), ("user.name", "t"), ("commit.gpgsign", "false")):
            sh("git", "config", key, value, cwd=self.main)
        Path(self.main, ".gitignore").write_text(".claude/worktrees/\n")
        sh("git", "add", ".gitignore", cwd=self.main)
        sh("git", "commit", "-q", "-m", "init", cwd=self.main)
        sh("git", "push", "-q", "origin", "main", cwd=self.main)
        bin_dir = Path(self.tmp, "bin")
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text('#!/bin/sh\ncat "$FAKE_GH_JSON"\n')
        gh.chmod(0o755)
        self.prs = Path(self.tmp, "prs.json")
        self.prs.write_text("[]")
        env = mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                                           "FAKE_GH_JSON": str(self.prs)})
        env.start()
        self.addCleanup(env.stop)

    def make(self, topic: str) -> tuple[str, str]:
        path, warnings = WT.new(topic, "claude", repo=self.main)
        self.assertEqual(warnings, [])
        Path(path, "f.txt").write_text(topic)
        sh("git", "add", "f.txt", cwd=str(path))
        sh("git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "-m", topic,
           cwd=str(path))
        return str(path), sh("git", "rev-parse", "HEAD", cwd=str(path))

    def merged(self, branch: str, head: str, ago: timedelta) -> None:
        prs = json.loads(self.prs.read_text())
        when = (datetime.now(timezone.utc) - ago).strftime("%Y-%m-%dT%H:%M:%SZ")
        prs.append({"headRefName": branch, "headRefOid": head, "mergedAt": when})
        self.prs.write_text(json.dumps(prs))


class NewTest(Project):
    def test_new_makes_folder_on_agent_branch(self) -> None:
        path, _ = self.make("fix-thing")
        self.assertEqual(path, f"{self.main}/.claude/worktrees/fix-thing")
        self.assertEqual(sh("git", "branch", "--show-current", cwd=path), "agent/claude/fix-thing")

    def test_bad_topic_and_existing_folder_refused(self) -> None:
        for bad in ("Fix", "a--b", "-a", "a/b", ""):
            with self.assertRaises(WT.WorktreeError):
                WT.new(bad, repo=self.main)
        self.make("once")
        with self.assertRaises(WT.WorktreeError):
            WT.new("once", repo=self.main)

    def test_new_sets_hooks_path_when_the_folder_exists(self) -> None:
        Path(self.main, ".githooks").mkdir()
        Path(self.main, ".githooks/pre-commit").write_text("#!/bin/sh\n")
        sh("git", "add", ".githooks", cwd=self.main)
        sh("git", "commit", "-q", "-m", "hooks", cwd=self.main)
        sh("git", "push", "-q", "origin", "main", cwd=self.main)
        path, _ = WT.new("hooked", repo=self.main)
        self.assertEqual(sh("git", "config", "core.hooksPath", cwd=str(path)), ".githooks")


class SweepTest(Project):
    def test_merged_and_old_is_removed_with_its_branch(self) -> None:
        path, head = self.make("done")
        self.merged("agent/claude/done", head, timedelta(hours=2))
        lines = WT.sweep(repo=self.main)
        self.assertTrue(any(line.startswith(f"removed {path}") for line in lines), lines)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(sh("git", "branch", "--list", "agent/claude/done", cwd=self.main), "")

    def test_grace_dirty_keep_and_no_pr_are_kept(self) -> None:
        fresh, h1 = self.make("fresh")
        self.merged("agent/claude/fresh", h1, timedelta(minutes=5))
        dirty, h2 = self.make("dirty")
        self.merged("agent/claude/dirty", h2, timedelta(hours=2))
        Path(dirty, "new.txt").write_text("x")
        mine, h3 = self.make("mine")
        self.merged("agent/claude/mine", h3, timedelta(hours=2))
        open_work, _ = self.make("open")
        lines = WT.sweep(keep=[mine + "/sub"], repo=self.main)
        for path in (fresh, dirty, mine, open_work):
            self.assertTrue(os.path.isdir(path), (path, lines))
        text = "\n".join(lines)
        self.assertIn(f"waiting {fresh} (agent/claude/fresh): merged under 30 minutes ago", text)
        self.assertIn(f"kept {dirty} (agent/claude/dirty): merged, but has uncommitted", text)
        self.assertIn(f"waiting {mine}", text)
        self.assertNotIn(open_work, text)

    def test_landed_skips_the_grace_only_for_its_branch_on_origin_main(self) -> None:
        landed, h1 = self.make("landed")
        self.merged("agent/claude/landed", h1, timedelta(minutes=1))
        sh("git", "merge", "-q", "--ff-only", "agent/claude/landed", cwd=self.main)
        sh("git", "push", "-q", "origin", "main", cwd=self.main)
        other, h2 = self.make("other")
        self.merged("agent/claude/other", h2, timedelta(minutes=1))
        lines = WT.sweep(repo=self.main, landed="agent/claude/landed")
        self.assertFalse(os.path.exists(landed), lines)
        self.assertTrue(os.path.isdir(other))
        self.assertIn(f"waiting {other} (agent/claude/other): merged under 30 minutes ago", "\n".join(lines))

    def test_landed_with_its_land_job_running_in_it(self) -> None:
        path, head = self.make("held")
        self.merged("agent/claude/held", head, timedelta(minutes=1))
        sh("git", "merge", "-q", "--ff-only", "agent/claude/held", cwd=self.main)
        sh("git", "push", "-q", "origin", "main", cwd=self.main)
        job = subprocess.Popen(["sleep", "60"], cwd=path)
        self.addCleanup(job.wait)
        self.addCleanup(job.kill)
        kept = WT.sweep(repo=self.main, landed="agent/claude/held")
        self.assertTrue(os.path.isdir(path), kept)          # any other process still keeps it
        lines = WT.sweep(repo=self.main, landed="agent/claude/held", land_pid=job.pid)
        self.assertFalse(os.path.exists(path), lines)

    def test_landed_keeps_the_grace_when_its_commit_is_not_on_origin_main(self) -> None:
        path, head = self.make("squashed")
        self.merged("agent/claude/squashed", head, timedelta(minutes=1))
        lines = WT.sweep(repo=self.main, landed="agent/claude/squashed")
        self.assertTrue(os.path.isdir(path), lines)

    def test_commits_after_the_merge_are_kept(self) -> None:
        path, head = self.make("more")
        self.merged("agent/claude/more", head, timedelta(hours=2))
        Path(path, "g.txt").write_text("later")
        sh("git", "add", "g.txt", cwd=path)
        sh("git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "-m", "later", cwd=path)
        WT.sweep(repo=self.main)
        self.assertTrue(os.path.isdir(path))

    def test_dry_run_removes_nothing(self) -> None:
        path, head = self.make("dry")
        self.merged("agent/claude/dry", head, timedelta(hours=2))
        self.assertEqual(WT.sweep(dry_run=True, repo=self.main), [f"would remove {path} (agent/claude/dry)"])
        self.assertTrue(os.path.isdir(path))

    def test_gh_failure_removes_nothing(self) -> None:
        path, head = self.make("offline")
        self.prs.write_text("not json")
        self.assertIn("skipped", WT.sweep(repo=self.main)[0])
        self.assertTrue(os.path.isdir(path))


def tree(path: str, branch: str | None = "agent/claude/x", **kw) -> object:
    return WT.Worktree(path, "abc", branch, **kw)


class PlanTest(unittest.TestCase):
    """plan() on its own, with merge times, dirt, locks and busy answers given."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.realpath(tmp.name)
        self.main = tree(self.dir + "/main", "main")

    def run_plan(self, t, ago=timedelta(hours=2), dirty=False, busy=None, now=None):
        return WT.plan([self.main, t], lambda _t: (now or NOW) - ago if ago is not None else None, [],
                       lambda _p: dirty, now=now or NOW, busy=busy)

    def test_rules(self) -> None:
        t = tree(self.dir + "/wt")
        self.assertEqual(self.run_plan(t), ([t], []))
        self.assertEqual(self.run_plan(t, ago=timedelta(minutes=29))[0], [])
        self.assertEqual(self.run_plan(t, dirty=True)[0], [])
        self.assertEqual(self.run_plan(t, ago=None), ([], []))  # no PR: open work, not listed
        self.assertEqual(self.run_plan(t, busy=lambda _p: "in use: land ticket 3 runs from it")[0], [])
        kept = WT.plan([self.main, t], lambda _t: NOW - timedelta(hours=2), [t.path + "/deep"], lambda _p: False,
                       now=NOW)
        self.assertEqual(kept[0], [])

    def test_landed_skips_only_the_grace(self) -> None:
        t = tree(self.dir + "/wt")
        for dirty, removed in ((False, [t]), (True, [])):
            got = WT.plan([self.main, t], lambda _t: NOW - timedelta(minutes=5), [], lambda _p, d=dirty: d, now=NOW,
                          landed=lambda _t: True)
            self.assertEqual(got[0], removed)

    def test_detached_is_never_swept(self) -> None:
        t = tree(self.dir + "/wt", None)
        remove, kept = self.run_plan(t)
        self.assertEqual(remove, [])
        self.assertIn("detached", kept[0][1])

    def test_live_lock_kept(self) -> None:
        t = tree(self.dir + "/wt", locked=True, lock_reason=f"claude agent agent-1 (pid {os.getpid()})")
        remove, kept = self.run_plan(t)
        self.assertEqual(remove, [])
        self.assertIn("locked", kept[0][1])

    def test_dead_lock_untouched_for_an_hour_removed(self) -> None:
        path = Path(self.dir, "wt")
        (path / ".git").mkdir(parents=True)
        for name in ("HEAD", "index"):
            (path / ".git" / name).write_text("x")
        t = tree(str(path), locked=True, lock_reason=f"claude agent agent-1 (pid {dead_pid()})")
        now = datetime.now(timezone.utc)
        self.assertEqual(self.run_plan(t, now=now)[0], [])  # touched just now: still kept
        old = time.time() - 2 * 3600
        for name in ("HEAD", "index"):
            os.utime(path / ".git" / name, (old, old))
        self.assertEqual(self.run_plan(t, now=now)[0], [t])


class BusyTest(unittest.TestCase):
    def test_process_and_ticket_keep_a_worktree(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            wt = os.path.realpath(d)
            busy = BUSY.Busy(lambda: ([(1, wt + "/src")], []), me=99)
            self.assertIn("process 1", busy.why(wt))
            busy = BUSY.Busy(lambda: ([], [("7", wt)]), me=99)
            self.assertIn("land ticket 7", busy.why(wt))
            self.assertIsNone(BUSY.Busy(lambda: ([(99, wt)], []), me=99).why(wt))  # the sweep itself
            self.assertIn("no process scan", BUSY.Busy(lambda: (None, []), me=99).why(wt))

    def test_the_land_job_that_runs_the_sweep_holds_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            wt = os.path.realpath(d)
            self.assertIsNone(BUSY.Busy(lambda: ([(55, wt)], []), me=99, land_pid=55).why(wt))
            self.assertIn("process 56", BUSY.Busy(lambda: ([(55, wt), (56, wt)], []), me=99, land_pid=55).why(wt))
            Path(d, "1.json").write_text(json.dumps({"checkout": "/x", "pid": os.getpid()}))
            self.assertEqual(BUSY.ticket_checkouts(Path(d), skip_pid=os.getpid()), [])

    def test_ticket_files(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            Path(d, "1.json").write_text(json.dumps({"checkout": "/x", "pid": os.getpid()}))
            Path(d, "2.json").write_text(json.dumps({"checkout": "/y", "pid": dead_pid()}))
            Path(d, "3.json").write_text("broken")
            self.assertEqual(BUSY.ticket_checkouts(Path(d)), [("1", "/x")])

    def test_lock_session_gone(self) -> None:
        self.assertFalse(BUSY.lock_session_gone("no pid here"))
        self.assertFalse(BUSY.lock_session_gone(f"pid {os.getpid()}"))
        self.assertTrue(BUSY.lock_session_gone(f"pid {dead_pid()}"))
        self.assertTrue(BUSY.lock_session_gone(f"pid {os.getpid()} start Mon Jan  1 00:00:00 2001"))


if __name__ == "__main__":
    unittest.main()
