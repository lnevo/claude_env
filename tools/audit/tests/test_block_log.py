"""The guard hooks' block log (.claude/hooks/block_log.py): main_guard.py, edit_guard.py and subagent_guard.py
append one line per refusal, naming the hook and the rule, when Claude Code started them (a session_id in the
payload). tools/agent/friction.py counts the lines. A failed log write never turns a block into an allow."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from guards_case import GIT_ONLY_PATH, ROOT, load, mock_env  # noqa: E402

HOOKS = ROOT / ".claude/hooks"
MAIN_GUARD = load(HOOKS / "main_guard.py", "t_main_guard_block_log_test")
SUBAGENT_GUARD = load(HOOKS / "subagent_guard.py", "t_subagent_guard_block_log_test")
BLOCK_LOG = load(HOOKS / "block_log.py", "t_block_log_test")


def sh(*args: str, cwd: str) -> None:
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


class LogCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = Path(self.tmp.name) / "hooks" / "blocks.jsonl"

    def hook(self, name: str, tool_input: dict, cwd: str, session: str | None = "s1", **env: str) -> int:
        payload: dict[str, object] = {"tool_input": tool_input, "cwd": cwd}
        if session:
            payload["session_id"] = session
        run_env = dict(os.environ, CLAUDE_PROJECT_DIR=cwd, PATH=GIT_ONLY_PATH, CLAUDE_BLOCK_LOG=str(self.log), **env)
        done = subprocess.run([sys.executable, str(HOOKS / name)], input=json.dumps(payload), capture_output=True,
                              text=True, env=run_env)
        return done.returncode

    def live_config(self) -> str:
        path = os.path.join(self.tmp.name, "guard_config.json")
        Path(path).write_text(json.dumps({"live_lock": {"programs": ["sync_package.sh"]}}), encoding="utf-8")
        return path

    def lines(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def rules(self) -> list[tuple[str, str]]:
        return [(row["hook"], row["rule"]) for row in self.lines()]


class Hooks(LogCase):
    def repo(self) -> str:
        """A main checkout of a repo that uses agent worktrees (it holds tools/agent/worktrees.py), on main."""
        top = os.path.join(self.tmp.name, "repo")
        os.makedirs(os.path.join(top, "tools", "agent"))
        Path(top, "tools", "agent", "worktrees.py").write_text("", encoding="utf-8")
        Path(top, "a.txt").write_text("a\n", encoding="utf-8")
        sh("git", "init", "-q", "-b", "main", cwd=top)
        sh("git", "add", ".", cwd=top)
        sh("git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x", cwd=top)
        return top

    def test_main_guard_logs_each_rule(self) -> None:
        top = self.repo()
        self.assertEqual(self.hook("main_guard.py", {"command": "git commit -m x"}, top), 2)
        self.assertEqual(self.hook("main_guard.py", {"command": "git push --force origin x"}, top), 2)
        self.assertEqual(self.hook("main_guard.py", {"command": "gh pr merge 5 --admin"}, self.tmp.name), 2)
        self.assertEqual(self.hook("main_guard.py", {"command": "./tools/ops/sync_package.sh --a"},
                                   self.tmp.name, CLAUDE_GUARD_LIVE="1", CLAUDE_GUARD_CONFIG=self.live_config()), 2)
        self.assertEqual(self.rules(), [("main_guard", "main checkout"), ("main_guard", "force-push"),
                                        ("main_guard", "admin merge"), ("main_guard", "live lock")])
        row = self.lines()[0]
        self.assertEqual(row["session"], "s1")
        self.assertIsNotNone(BLOCK_LOG.datetime.datetime.fromisoformat(row["at"]).tzinfo)

    def test_edit_guard_logs_an_edit_in_the_main_checkout(self) -> None:
        top = self.repo()
        self.assertEqual(self.hook("edit_guard.py", {"file_path": os.path.join(top, "a.txt")}, top), 2)
        self.assertEqual(self.rules(), [("edit_guard", "edit in the main checkout")])

    def test_subagent_guard_logs_the_blocked_program(self) -> None:
        cwd = self.tmp.name
        self.assertEqual(self.hook("subagent_guard.py", {"command": "scp a host:b"}, cwd), 2)
        self.assertEqual(self.hook("subagent_guard.py", {"command": "git -C x push origin y"}, cwd), 2)
        self.assertEqual(self.hook("subagent_guard.py", {"command": "make ready FOO=1"}, cwd), 2)
        self.assertEqual(self.rules(), [("subagent_guard", "blocked scp"), ("subagent_guard", "blocked git push"),
                                        ("subagent_guard", "make ready options")])

    def test_a_passing_command_logs_nothing(self) -> None:
        self.assertEqual(self.hook("main_guard.py", {"command": "git status"}, self.tmp.name), 0)
        self.assertEqual(self.hook("subagent_guard.py", {"command": "ls"}, self.tmp.name), 0)
        self.assertEqual(self.lines(), [])

    def test_no_session_id_logs_nothing(self) -> None:
        """A test's payload has no session_id: the guard tests leave the log alone."""
        self.assertEqual(self.hook("subagent_guard.py", {"command": "scp a host:b"}, self.tmp.name, session=None), 2)
        self.assertEqual(self.lines(), [])

    def test_a_log_that_cannot_be_written_keeps_the_block(self) -> None:
        Path(self.tmp.name, "hooks").write_text("a file where the folder goes", encoding="utf-8")
        self.assertEqual(self.hook("subagent_guard.py", {"command": "scp a host:b"}, self.tmp.name), 2)
        with mock_env(CLAUDE_BLOCK_LOG=str(self.log)):
            self.assertFalse(BLOCK_LOG.log_block({"session_id": "s"}, "h", lambda: "r"))

    def test_a_rule_that_raises_writes_nothing_and_raises_nothing(self) -> None:
        def broken() -> str:
            raise IndexError("x")
        with mock_env(CLAUDE_BLOCK_LOG=str(self.log)):
            self.assertFalse(BLOCK_LOG.log_block({"session_id": "s"}, "h", broken))
            self.assertFalse(BLOCK_LOG.log_block(["not", "a", "payload"], "h", lambda: "r"))
            self.assertTrue(BLOCK_LOG.log_block({"session_id": "s"}, "h", lambda: "r"))
        self.assertEqual(self.rules(), [("h", "r")])


class Rules(unittest.TestCase):
    def test_main_guard_blocks_carry_their_rule(self) -> None:
        with tempfile.TemporaryDirectory() as cwd:
            config = {**MAIN_GUARD.DEFAULTS, "forbidden_fingerprints": "/nonexistent/x.txt"}
            found = MAIN_GUARD.repo_problem("git commit -m x", cwd, cwd, config)
        self.assertEqual(found.rule if found else None, "forbidden text")
        self.assertTrue(found and found.text().startswith("Blocked (forbidden text): "))

    def test_subagent_guard_rule_names(self) -> None:
        rule = SUBAGENT_GUARD.block_rule
        self.assertEqual(rule(SUBAGENT_GUARD.problem("$X push")), "unresolved expansion")
        self.assertEqual(rule("the guard failed (ValueError('x'))"), "guard error")
        self.assertEqual(rule("gh pr merge 5"), "blocked gh pr")
        self.assertEqual(rule("make GOAL=1 deploy-prod"), "blocked make deploy-prod")
        self.assertEqual(rule("rsync 'unclosed"), "blocked rsync")
        self.assertEqual(rule(""), "blocked command")


if __name__ == "__main__":
    unittest.main()
