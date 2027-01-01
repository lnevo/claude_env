"""The guard, run as Claude Code runs it: a payload on stdin, exit 2 to block."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from repo_case import ROOT, RepoCase


class Guard(RepoCase):
    def rule(self, tool: str, tool_input: dict, cwd: Path, **payload: str) -> str:
        """The rule that blocked the call, or an empty string when it may go on."""
        data = {"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd), **payload}
        done = subprocess.run(
            [sys.executable, str(ROOT / ".claude/hooks/guard.py")],
            input=json.dumps(data),
            capture_output=True,
            text=True,
            env={**self.env, "CLAUDE_PROJECT_DIR": str(self.repo)},
        )
        self.assertEqual(done.stdout, "", "the guard failed")
        self.assertEqual(done.returncode, 2 if done.stderr else 0, done.stderr)
        return done.stderr.partition("(")[2].partition(")")[0]

    def bash(self, command: str, cwd: Path, **payload: str) -> str:
        return self.rule("Bash", {"command": command}, cwd, **payload)

    def test_commands(self) -> None:
        self.publish()
        work = self.worktree("one")
        blocked = {
            "git push origin main": "push-to-main",
            "git push origin HEAD:main": "push-to-main",
            "git push -q origin agent/one:refs/heads/main": "push-to-main",
            "git push --all": "push-to-main",
            "git push -f": "force-push",
            "git push --force-with-lease origin HEAD": "force-push",
            "git push origin +agent/one": "force-push",
            f"cd {self.repo} && git push": "push-to-main",
            f"git -C {self.repo} commit -m x": "main-checkout",
            f"cd {self.repo} && git add a.txt && git commit -m 'a; b'": "main-checkout",
            f"cd {self.repo}\ngit switch agent/one": "main-checkout",
            f"(cd {self.base}); git -C {self.repo} commit -m x": "main-checkout",
            f"(cd {self.repo} && git commit -m x)": "main-checkout",
            f"cd {self.repo}; git checkout -b other": "main-checkout",
            "if true; then GH_DEBUG=1 gh pr merge 4 --admin; fi": "admin-merge",
            "killall python3": "kill-by-name",
            "pkill -f server.py": "kill-by-name",
            "pkill python3": "kill-by-name",
            "pkill -9 node": "kill-by-name",
        }
        for command, rule in blocked.items():
            with self.subTest(command):
                self.assertEqual(self.bash(command, work), rule)
        allowed = [
            "git push",
            f"cd {self.repo} && git push --tags",
            f"(cd {self.repo} && git pull) && git commit -m x",
            "git push -u origin HEAD",
            "git push origin HEAD:agent/main",
            "git commit -m 'git push origin main'",
            "git commit -F - <<'EOF'\nIt's how\ngit push --force\nworks\nEOF",
            "# don't push to main\ngit status",
            "git checkout main -- a.txt",
            f"cd {self.repo} && git checkout a.txt",
            f"cd {self.repo} && git pull",
            f"cd {self.base} && git push origin main",
            "gh pr merge 4 --merge",
            "make land PR=4",
            "pkill -P 123",
            "echo 'unbalanced",
        ]
        for command in allowed:
            with self.subTest(command):
                self.assertEqual(self.bash(command, work), "")

    def test_a_subagent_does_not_land(self) -> None:
        self.publish()
        for command in ("make land PR=4", "gh pr merge 4 --merge"):
            self.assertEqual(self.bash(command, self.repo, agent_id="a1"), "subagent-land")

    def test_edits(self) -> None:
        self.publish()
        work = self.worktree("one")
        for path, rule in {
            self.repo / "a.txt": "main-checkout",
            self.repo / "new/folder/b.txt": "main-checkout",
            self.repo / "private/notes.txt": "",
            work / "a.txt": "",
            self.base / "elsewhere.txt": "",
        }.items():
            with self.subTest(path):
                self.assertEqual(self.rule("Write", {"file_path": str(path)}, self.repo), rule)

    def test_a_new_project_may_make_its_first_commit(self) -> None:
        self.assertEqual(self.bash("git commit -m start && git push -u origin main", self.repo), "")
        self.assertEqual(self.rule("Edit", {"file_path": str(self.repo / "a.txt")}, self.repo), "")
