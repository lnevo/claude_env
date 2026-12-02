"""make sync-main (tools/agent/sync_main.py): merge origin/main into a lane's branch locally; continue and abort."""
from __future__ import annotations

import contextlib
import io
import os
import subprocess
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

    def conflict(self) -> None:
        self.commit_here("shared.txt", "branch\n")
        push_to_main(self.main, "shared.txt", "main\n")
        self.assertEqual(self.run_sync(), 1)

    def deleted_here_changed_on_main(self, name: str) -> None:
        """`name` changed on main and deleted on the branch: a conflict with no markers (deleted here)."""
        push_to_main(self.main, name, "x\n")
        sh("git", "fetch", "-q", "origin", cwd=self.tree)
        sh("git", "reset", "-q", "--hard", "origin/main", cwd=self.tree)
        push_to_main(self.main, name, "x main\n")
        sh("git", "rm", "-q", name, cwd=self.tree)
        sh("git", "commit", "-q", "-m", f"drop {name}", cwd=self.tree)
        self.assertEqual(self.run_sync(), 1)
        self.assertIn(f"  {name}: deleted here, no conflict markers", self.lines)

    def test_a_labelled_base_line_is_a_marker_and_a_bare_one_is_content(self) -> None:
        self.conflict()
        write(self.tree / "shared.txt", "both\n||||||| merged common ancestors\none\n")
        self.assertEqual(self.run_sync("--continue"), 1)
        self.assertIn("  shared.txt: conflict markers are still in it (changed on both sides)", self.lines[-1])
        write(self.tree / "shared.txt", "both\n|||||||\n")
        self.assertEqual(self.run_sync("--continue"), 0, self.lines)

    def test_a_file_left_as_the_merge_left_it_needs_keep(self) -> None:
        self.deleted_here_changed_on_main("gone.txt")
        self.lines.clear()
        self.assertEqual(self.run_sync("--continue"), 1)
        self.assertIn("  gone.txt: deleted here, unchanged since the merge stopped; edit or delete it, or pass "
                      "KEEP=gone.txt once it is right as it is", self.lines[0].splitlines())
        self.assertEqual(self.run_sync("--continue", "--keep", "other.txt"), 2)   # not a conflicted file
        self.assertEqual(self.run_sync("--continue", "--keep", "gone.txt"), 0, self.lines)
        self.assertFalse(S.record_path(self.tree).exists())

    def test_a_deleted_file_counts_as_an_edit(self) -> None:
        self.deleted_here_changed_on_main("gone.txt")
        (self.tree / "gone.txt").unlink()
        self.assertEqual(self.run_sync("--continue"), 0, self.lines)
        self.assertNotIn("gone.txt", sh("git", "ls-files", cwd=self.tree).split())

    def test_no_record_needs_keep(self) -> None:
        self.deleted_here_changed_on_main("gone.txt")
        S.record_path(self.tree).unlink()
        self.lines.clear()
        self.assertEqual(self.run_sync("--continue"), 1)
        self.assertIn("no record of how the merge left it; check it, then pass KEEP=gone.txt", self.lines[0])

    def test_a_path_with_a_space_is_named_to_the_script(self) -> None:
        self.deleted_here_changed_on_main("b c.txt")
        self.lines.clear()
        self.assertEqual(self.run_sync("--continue"), 1)
        self.assertIn("pass python3 tools/agent/sync_main.py --continue --keep 'b c.txt' once", self.lines[0])
        self.assertEqual(self.run_sync("--continue", "--keep", "b c.txt"), 0, self.lines)

    def test_a_file_deleted_on_both_sides_needs_no_keep(self) -> None:
        """A rename on each side leaves the old name deleted on both sides and each new name as its side left it."""
        sh("git", "mv", "a.txt", "main.txt", cwd=self.main)
        sh("git", "commit", "-q", "-m", "rename a", cwd=self.main)
        sh("git", "push", "-q", "origin", "main", cwd=self.main)
        sh("git", "mv", "a.txt", "lane.txt", cwd=self.tree)
        sh("git", "commit", "-q", "-m", "rename a", cwd=self.tree)
        self.assertEqual(self.run_sync(), 1)
        self.assertIn("  a.txt: deleted on both sides, no conflict markers", self.lines)
        self.lines.clear()
        self.assertEqual(self.run_sync("--continue"), 1)
        self.assertNotIn("  a.txt:", "\n".join(self.lines))
        self.assertEqual(self.run_sync("--continue", "--keep", "main.txt", "--keep", "lane.txt"), 0, self.lines)
        self.assertNotIn("a.txt", sh("git", "ls-files", cwd=self.tree).split())

    def test_a_failed_record_write_still_lists_the_conflicts(self) -> None:
        self.commit_here("shared.txt", "branch\n")
        push_to_main(self.main, "shared.txt", "main\n")
        with mock.patch.object(S, "record", side_effect=S.SyncError("cannot use the record: disk full")), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(self.run_sync(), 2)
        self.assertIn("  shared.txt: changed on both sides, 1 hunk(s) at lines 1-5", self.lines)
        self.assertIn("disk full", err.getvalue())

    def test_a_new_run_drops_a_stale_record(self) -> None:
        S.record_path(self.tree).write_text('{"merge_head": "old", "files": {}}')
        push_to_main(self.main, "other.txt", "main\n")
        self.assertEqual(self.run_sync(), 0, self.lines)
        self.assertFalse(S.record_path(self.tree).exists())

    def test_abort_drops_the_record(self) -> None:
        self.conflict()
        self.assertTrue(S.record_path(self.tree).exists())
        self.assertEqual(self.run_sync("--abort"), 0)
        self.assertFalse(S.record_path(self.tree).exists())

    def test_keep_needs_continue(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            S.main(["--keep", "a.txt"], repo=self.tree, say=self.lines.append)

    def test_make_quotes_each_keep_path(self) -> None:
        out = subprocess.run(["make", "-n", "sync-main", "CONTINUE=1", "KEEP=x/a.txt it's.txt"], cwd=ROOT,
                             capture_output=True, text=True)
        self.assertIn("--continue  --keep 'x/a.txt' --keep 'it'\\''s.txt'", out.stdout)

    def test_hunks(self) -> None:
        text = "a\n<<<<<<< HEAD\nx\n=======\ny\n>>>>>>> origin/main\nb\n<<<<<<< HEAD\n>>>>>>> m\n"
        self.assertEqual(S.hunks(text), ((2, 6), (8, 9)))


if __name__ == "__main__":
    unittest.main()
