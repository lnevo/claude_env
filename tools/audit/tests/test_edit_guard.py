"""The edit guard (.claude/hooks/edit_guard.py): an edit in the main checkout is blocked; a gitignored file, a
worktree file, a worktree's symlinked mirror and anything outside a repo that uses agent worktrees pass."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from guards_case import EDIT_GUARD, GIT_ONLY_PATH, git_repo  # noqa: E402


def edit(path: str, cwd: str, key: str = "file_path") -> subprocess.CompletedProcess:
    payload = json.dumps({"tool_name": "Edit", "tool_input": {key: path}, "cwd": cwd})
    return subprocess.run([sys.executable, str(EDIT_GUARD)], input=payload, capture_output=True, text=True,
                          env=dict(os.environ, PATH=GIT_ONLY_PATH))


class EditGuard(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = git_repo(self, worktrees=True)

    def test_a_main_checkout_file_is_blocked(self) -> None:
        for path, key in ((os.path.join(self.repo, "a.txt"), "file_path"), ("a.txt", "file_path"),
                          (os.path.join(self.repo, "new", "b.ipynb"), "notebook_path")):
            with self.subTest(path=path):
                done = edit(path, self.repo, key)
                self.assertEqual(done.returncode, 2)
                self.assertIn("Blocked (edit in the main checkout)", done.stderr)
                self.assertIn("make wt TOPIC=<topic>", done.stderr)

    def test_a_gitignored_file_passes(self) -> None:
        Path(self.repo, ".gitignore").write_text(".claude/settings.local.json\n", encoding="utf-8")
        self.assertEqual(edit(os.path.join(self.repo, ".claude", "settings.local.json"), self.repo).returncode, 0)

    def test_a_worktree_file_and_its_symlinked_mirror_pass(self) -> None:
        wt = os.path.join(self.repo, ".claude", "worktrees", "t")
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-q", "-b", "agent/claude/t", wt], check=True,
                       capture_output=True)
        self.assertEqual(edit(os.path.join(wt, "a.txt"), wt).returncode, 0)
        os.makedirs(os.path.join(self.repo, "media"))
        os.symlink(os.path.join(self.repo, "media"), os.path.join(wt, "media"))
        self.assertEqual(edit(os.path.join(wt, "media", "x.png"), wt).returncode, 0)

    def test_outside_a_repo_or_without_worktrees_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(edit(os.path.join(tmp, "x.txt"), tmp).returncode, 0)
        plain = git_repo(self)
        self.assertEqual(edit(os.path.join(plain, "a.txt"), plain).returncode, 0)

    def test_an_internal_error_fails_open(self) -> None:
        done = subprocess.run([sys.executable, str(EDIT_GUARD)], input="not json", capture_output=True, text=True)
        self.assertEqual(done.returncode, 0)
        self.assertIn("the edit passes", done.stderr)


if __name__ == "__main__":
    unittest.main()
