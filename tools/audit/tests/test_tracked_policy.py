"""check_tracked_policy.py: private, ignored and symlinked files in a scratch repo, the git-failure path, and the
pre-commit hook stopping a commit."""
from __future__ import annotations

import importlib.util
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("tmpl_tracked_policy_test", ROOT / "tools/audit/check_tracked_policy.py")
assert spec and spec.loader
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)


def git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


class PolicyTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        git(self.root, "init", "-q")
        (self.root / "ok.py").write_text("x = 1\n")
        (self.root / ".env.example").write_text("A=\n")
        git(self.root, "add", "ok.py", ".env.example")

    def run_main(self) -> tuple[int, str]:
        out = io.StringIO()
        with redirect_stdout(out):
            code = P.main(self.root)
        return code, out.getvalue()

    def test_clean_repo_passes(self) -> None:
        self.assertEqual(self.run_main(), (0, "OK: nothing tracked that should not be\n"))

    def test_private_files_fail(self) -> None:
        for rel in (".env", "conf/.env.local", "k.pem", "credentials-x.json", "private/notes.txt"):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_text("s\n")
            git(self.root, "add", "-f", rel)
        found = P.problems(self.root)
        self.assertEqual(sorted(line.split(" (")[0] for line in found),
                         sorted(f"private file: {p}" for p in
                                (".env", "conf/.env.local", "k.pem", "credentials-x.json", "private/notes.txt")))

    def test_tracked_but_ignored_fails(self) -> None:
        (self.root / ".gitignore").write_text("build/\n")
        (self.root / "build").mkdir()
        (self.root / "build/out.txt").write_text("o\n")
        git(self.root, "add", ".gitignore")
        git(self.root, "add", "-f", "build/out.txt")
        self.assertEqual(P.problems(self.root), ["tracked but ignored: build/out.txt"])

    def test_symlink_fails(self) -> None:
        (self.root / "link.py").symlink_to("ok.py")
        git(self.root, "add", "link.py")
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("FAIL tracked symlink: link.py", out)

    def test_git_failure_is_a_fail_line(self) -> None:
        self.root = self.root / "gone"
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("FAIL git ls-files"), out)

    def test_pre_commit_hook_stops_a_private_file(self) -> None:
        repo = self.root / "repo"
        for rel in (".githooks/pre-commit", "tools/audit/check_tracked_policy.py", "tools/audit/gitfiles.py",
                    "tools/agent/ready_rules.py"):
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, repo / rel)
        git(repo, "init", "-q")
        git(repo, "config", "core.hooksPath", ".githooks")
        git(repo, "config", "user.email", "t@example.invalid")
        git(repo, "config", "user.name", "t")
        git(repo, "add", ".githooks", "tools")
        self.assertEqual(git(repo, "commit", "-q", "-m", "tools").returncode, 0)
        (repo / ".env").write_text("SECRET=1\n")
        git(repo, "add", "-f", ".env")
        done = git(repo, "commit", "-q", "-m", "oops")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("FAIL private file: .env", done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
