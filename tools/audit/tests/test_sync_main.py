"""make sync-main (tools/agent/sync_main.py): merge origin/main into a lane's branch locally; continue and abort."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e5_helpers import ROOT, git_env, load, make_repos, push_to_main, sh, write  # noqa: E402

S = load(ROOT / "tools/agent/sync_main.py", "tmpl_sync_main_test")


class SyncCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, git_env())
        self.env.start()
        self.origin, self.main, self.tree = make_repos(Path(self._tmp.name).resolve())
        self.lines: list[str] = []

    def tearDown(self) -> None:
        self.env.stop()
        self._tmp.cleanup()

    def run_sync(self, *args: str, repo: Path | None = None) -> int:
        return S.main(list(args), repo=repo or self.tree, say=self.lines.append)

    def commit_here(self, name: str, text: str) -> None:
        write(self.tree / name, text)
        sh("git", "add", name, cwd=self.tree)
        sh("git", "commit", "-q", "-m", f"branch changes {name}", cwd=self.tree)

    def test_clean_merge_commits(self) -> None:
        self.commit_here("a.txt", "branch\n")
        push_to_main(self.main, "other.txt", "main\n")
        self.assertEqual(self.run_sync(), 0)
        self.assertEqual(len(sh("git", "log", "-1", "--format=%P", cwd=self.tree).split()), 2)
        self.assertEqual((self.tree / "other.txt").read_text(), "main\n")

    def test_up_to_date(self) -> None:
        self.assertEqual(self.run_sync(), 0)
        self.assertIn("already has origin/main", self.lines[-1])

    def test_conflict_then_continue(self) -> None:
        self.commit_here("shared.txt", "branch\n")
        push_to_main(self.main, "shared.txt", "main\n")
        self.assertEqual(self.run_sync(), 1)
        self.assertIn("  shared.txt: changed on both sides, 1 hunk(s) at lines 1-5", self.lines)
        self.assertEqual(self.run_sync("--continue"), 1)      # markers still there
        write(self.tree / "shared.txt", "both\n")
        write(self.tree / "other.txt", "unrelated edit\n")
        self.assertEqual(self.run_sync("--continue"), 0)
        self.assertEqual(sh("git", "show", "HEAD:shared.txt", cwd=self.tree), "both")
        self.assertIn("other.txt", sh("git", "status", "--porcelain", cwd=self.tree))

    def test_conflict_then_abort(self) -> None:
        self.commit_here("shared.txt", "branch\n")
        before = sh("git", "rev-parse", "HEAD", cwd=self.tree)
        push_to_main(self.main, "shared.txt", "main\n")
        self.assertEqual(self.run_sync(), 1)
        self.assertEqual(self.run_sync("--abort"), 0)
        self.assertEqual(sh("git", "rev-parse", "HEAD", cwd=self.tree), before)
        self.assertEqual(self.run_sync("--abort"), 2)

    def test_a_merge_in_progress_refuses_a_plain_run(self) -> None:
        self.commit_here("shared.txt", "branch\n")
        push_to_main(self.main, "shared.txt", "main\n")
        self.assertEqual(self.run_sync(), 1)
        self.assertEqual(self.run_sync(), 2)

    def test_refuses_main_checkout_main_branch_and_detached(self) -> None:
        self.assertEqual(self.run_sync(repo=self.main), 2)
        sh("git", "checkout", "-q", "--detach", cwd=self.tree)
        self.assertEqual(self.run_sync(), 2)

    def test_hunks(self) -> None:
        text = "a\n<<<<<<< HEAD\nx\n=======\ny\n>>>>>>> origin/main\nb\n<<<<<<< HEAD\n>>>>>>> m\n"
        self.assertEqual(S.hunks(text), ((2, 6), (8, 9)))


if __name__ == "__main__":
    unittest.main()
