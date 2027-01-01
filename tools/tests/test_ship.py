"""make wt, ready and orient against a real git repo; a stand-in gh records what it was asked."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from repo_case import RepoCase, sh

GH = """#!/bin/sh
echo "$@" >> "$GH_LOG"
case "$2" in list) echo "[]" ;; create) echo "https://example.com/pull/1" ;; esac
"""


class Ship(RepoCase):
    def setUp(self) -> None:
        super().setUp()
        self.publish()
        fake = self.base / "bin"
        fake.mkdir()
        (fake / "gh").write_text(GH)
        (fake / "gh").chmod(0o755)
        self.log = self.base / "gh.log"
        self.env.update(PATH=f"{fake}:{self.env['PATH']}", GH_LOG=str(self.log))
        self.body = self.base / "body.md"
        self.body.write_text("What changed.\n")

    def ship(self, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        argv = [sys.executable, str(self.repo / "tools/ship.py"), *args]
        return subprocess.run(argv, cwd=cwd, env=self.env, capture_output=True, text=True)

    def ready(self, cwd: Path) -> subprocess.CompletedProcess[str]:
        return self.ship("ready", "--title", "Change a", "--body-file", str(self.body), cwd=cwd)

    def start(self, topic: str) -> Path:
        done = self.ship("wt", topic, cwd=self.repo)
        self.assertEqual(done.returncode, 0, done.stderr)
        return self.repo / ".claude/worktrees" / topic

    def test_ready_commits_pushes_and_opens_the_pr(self) -> None:
        work = self.start("one")
        (work / "a.txt").write_text("two\n")
        done = self.ready(work)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sh("git", "show", "origin/agent/one:a.txt", cwd=work), "two")
        self.assertIn("pr create --base main --head agent/one --title Change a", self.log.read_text())

    def test_a_failed_check_pushes_nothing(self) -> None:
        work = self.start("one")
        (work / "tools/check.sh").write_text("#!/bin/sh\nexit 1\n")
        self.assertEqual(self.ready(work).returncode, 1)
        self.assertEqual(sh("git", "branch", "-r", "--list", "origin/agent/*", cwd=work), "")

    def test_a_conflict_stops_until_its_markers_are_gone(self) -> None:
        work = self.start("one")
        (work / "a.txt").write_text("mine\n")
        (self.repo / "a.txt").write_text("theirs\n")
        sh("git", "commit", "-qam", "theirs", cwd=self.repo)
        sh("git", "push", "-q", cwd=self.repo)
        first = self.ready(work)
        self.assertEqual(first.returncode, 1)
        self.assertIn("a.txt", first.stderr)
        self.assertIn("conflict markers", self.ready(work).stderr)
        (work / "a.txt").write_text("both\n")
        done = self.ready(work)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sh("git", "show", "origin/agent/one:a.txt", cwd=work), "both")

    def tidy(self) -> str:
        code = "import ship; ship.tidy('agent/one')"
        folder = self.repo / "tools"
        done = subprocess.run([sys.executable, "-c", code], cwd=folder, env=self.env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def test_a_landed_worktree_goes_unless_it_holds_private_files(self) -> None:
        work = self.start("one")
        (work / "a.txt").write_text("two\n")
        self.ready(work)
        sh("git", "push", "-q", "origin", "origin/agent/one:main", cwd=self.repo)
        (work / "private").mkdir()
        (work / "private/key.txt").write_text("secret")
        self.assertIn("private/", self.tidy())
        self.assertTrue((work / "private/key.txt").exists())
        self.assertEqual((self.repo / "a.txt").read_text(), "two\n")
        (work / "private/key.txt").unlink()
        self.tidy()
        self.assertFalse(work.exists())
        self.assertEqual(sh("git", "branch", "-a", "--list", "*agent/one", cwd=self.repo), "")

    def test_land_waits_for_a_check_on_the_pushed_commit(self) -> None:
        work = self.start("one")
        old = sh("git", "rev-parse", "HEAD", cwd=work)
        (work / "a.txt").write_text("two\n")
        self.ready(work)
        new = sh("git", "rev-parse", "HEAD", cwd=work)
        view = self.base / "view.json"
        (self.base / "bin/gh").write_text(f'#!/bin/sh\ncat "{view}"\n')
        for head, checks, answer in ((old, [{"name": "check"}], ""), (new, [], ""), (new, [{"name": "check"}], new)):
            view.write_text(json.dumps({"headRefOid": head, "statusCheckRollup": checks}))
            code = "import ship; print(ship.checked_head('1', 'agent/one'))"
            argv = [sys.executable, "-c", code]
            done = subprocess.run(argv, cwd=self.repo / "tools", env=self.env, capture_output=True, text=True)
            self.assertEqual(done.stdout.strip(), answer, done.stderr)

    def test_orient_names_a_file_two_worktrees_change(self) -> None:
        for topic in ("one", "two"):
            (self.start(topic) / "a.txt").write_text(topic)
        done = self.ship("orient", "--quick", cwd=self.repo)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("both change a.txt: one, two", done.stdout)
