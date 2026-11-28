"""progress_prune: a done lane's file is archived; one a worktree, open PR, active page or claim uses is kept."""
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
spec = importlib.util.spec_from_file_location("tmpl_prune_test", ROOT / "tools/agent/progress_prune.py")
PR = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = PR
spec.loader.exec_module(PR)


def sh(*args: str, cwd: str) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class UnitTest(unittest.TestCase):
    def test_matches(self) -> None:
        self.assertTrue(PR.matches("billing", "billing-l3"))
        self.assertTrue(PR.matches("Billing", "billing"))
        self.assertFalse(PR.matches("bill", "billing"))
        self.assertFalse(PR.matches("", "x"))

    def test_kept_by_page(self) -> None:
        pages = PR.Pages({"billing"}, set())
        self.assertTrue(PR.kept_by_page("billing", pages, lambda: frozenset({"billing"})))
        self.assertTrue(PR.kept_by_page("billing-l3", pages, lambda: frozenset()))
        self.assertTrue(PR.kept_by_page("billing-l3", pages, lambda: None))  # GitHub cannot say: keep
        self.assertFalse(PR.kept_by_page("billing-l3", pages, lambda: frozenset({"billing-l3"})))
        self.assertFalse(PR.kept_by_page("other", pages, lambda: frozenset()))


class PruneTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = os.path.realpath(tmp.name)
        self.main = Path(d, "main")
        sh("git", "init", "-q", "-b", "main", str(self.main), cwd=d)
        sh("git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "--allow-empty",
           "-m", "init", cwd=str(self.main))
        Path(self.main, "wiki/projects").mkdir(parents=True)
        Path(self.main, "wiki/projects/billing.md").write_text("# B\n\nStatus: active\n")
        self.folder = self.main / PR.PROGRESS
        self.folder.mkdir(parents=True)
        bin_dir = Path(d, "bin")
        bin_dir.mkdir()
        Path(bin_dir, "gh").write_text('#!/bin/sh\ncase "$*" in *open*) cat "$GH_OPEN";; *) cat "$GH_MERGED";; esac\n')
        Path(bin_dir, "gh").chmod(0o755)
        self.open, self.merged = Path(d, "open.json"), Path(d, "merged.json")
        self.open.write_text(json.dumps([{"headRefName": "agent/claude/review-fix"}]))
        self.merged.write_text(json.dumps([{"headRefName": "agent/claude/billing-l1"}]))
        env = mock.patch.dict(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                                           "GH_OPEN": str(self.open), "GH_MERGED": str(self.merged)})
        env.start()
        self.addCleanup(env.stop)

    def progress(self, name: str, age: timedelta) -> Path:
        path = self.folder / name
        path.write_text("12:00 lane step 1/2\n")
        stamp = time.time() - age.total_seconds()
        os.utime(path, (stamp, stamp))
        return path

    def test_archives_only_done_files(self) -> None:
        old = timedelta(days=3)
        done = self.progress("old-lane.log", old)
        fresh = self.progress("new-lane.log", timedelta(hours=1))
        open_pr = self.progress("review-fix.log", old)
        page = self.progress("billing.md", old)
        lane_open = self.progress("billing-l2.log", old)
        lane_merged = self.progress("billing-l1.log", old)
        dash = self.progress("wave.dash.jsonl", timedelta(hours=30))
        lines = PR.prune(repo=self.main)
        self.assertEqual(sorted(Path(line.split()[1]).name for line in lines), ["billing-l1.log", "old-lane.log"])
        for kept in (fresh, open_pr, page, lane_open, dash):
            self.assertTrue(kept.exists(), kept)
        for gone in (done, lane_merged):
            self.assertFalse(gone.exists())
        day = datetime.fromtimestamp(time.time() - old.total_seconds(), timezone.utc).astimezone()
        self.assertTrue((self.folder / "archive" / f"{day:%Y-%m-%d}" / "old-lane.log").exists())

    def test_gh_failure_archives_nothing(self) -> None:
        self.progress("old-lane.log", timedelta(days=3))
        self.open.write_text("not json")
        with self.assertRaises(PR.PruneError):
            PR.prune(repo=self.main)
        self.assertTrue((self.folder / "old-lane.log").exists())

    def test_dry_run_and_nothing_old_makes_no_call(self) -> None:
        self.progress("old-lane.log", timedelta(days=3))
        self.assertTrue(PR.prune(dry_run=True, repo=self.main)[0].startswith("would archive"))
        self.assertTrue((self.folder / "old-lane.log").exists())
        (self.folder / "old-lane.log").unlink()
        self.open.write_text("not json")  # would raise if asked
        self.assertEqual(PR.prune(repo=self.main), [])


if __name__ == "__main__":
    unittest.main()
