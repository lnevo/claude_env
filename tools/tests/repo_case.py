"""A temporary project: a bare origin, a main checkout that holds this repo's tools, and one worktree."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def sh(*argv: str, cwd: Path) -> str:
    return subprocess.run(argv, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class RepoCase(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.repo = self.base / "project"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "CLAUDE"))}
        sh("git", "init", "-q", "--bare", "-b", "main", str(self.base / "origin.git"), cwd=self.base)
        sh("git", "init", "-q", "-b", "main", str(self.repo), cwd=self.base)
        for key, value in {"user.name": "Test", "user.email": "test@example.com", "commit.gpgsign": "false"}.items():
            sh("git", "config", key, value, cwd=self.repo)
        sh("git", "remote", "add", "origin", str(self.base / "origin.git"), cwd=self.repo)
        (self.repo / "tools").mkdir()
        shutil.copy(ROOT / "tools/ship.py", self.repo / "tools")
        (self.repo / "tools/check.sh").write_text("#!/bin/sh\nexit 0\n")
        (self.repo / "tools/check.sh").chmod(0o755)
        (self.repo / ".gitignore").write_text(".claude/worktrees/\nprivate/\n")
        (self.repo / "a.txt").write_text("one\n")

    def publish(self) -> None:
        sh("git", "add", "-A", cwd=self.repo)
        sh("git", "commit", "-qm", "start", cwd=self.repo)
        sh("git", "push", "-q", "-u", "origin", "main", cwd=self.repo)

    def worktree(self, topic: str) -> Path:
        folder = self.repo / ".claude/worktrees" / topic
        sh(
            "git",
            "worktree",
            "add",
            "-q",
            "--no-track",
            "-b",
            f"agent/{topic}",
            str(folder),
            "origin/main",
            cwd=self.repo,
        )
        return folder
