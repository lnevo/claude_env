"""The worktree sweep hook: it spots `gh pr merge`, never blocks, and puts orient's lines first."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
HOOK = ROOT / ".claude/hooks/worktree_sweep.py"
spec = importlib.util.spec_from_file_location("tmpl_sweep_hook", HOOK)
H = importlib.util.module_from_spec(spec)
spec.loader.exec_module(H)


def run_hook(stdin: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True, text=True, timeout=60,
                          env={**os.environ, **(env or {})})


class IsMergeTest(unittest.TestCase):
    def test_merge_commands(self) -> None:
        for cmd in ("gh pr merge 5", "cd x && gh pr merge 5 --squash", "GH_TOKEN=1 gh pr merge 5",
                    "env gh -R o/r pr merge 5", "gh --repo=o/r pr merge", "true; gh pr merge", "/usr/bin/gh pr merge"):
            self.assertTrue(H.is_merge(cmd), cmd)

    def test_not_merge(self) -> None:
        for cmd in ('grep "gh pr merge" log', "gh pr view 5", "echo gh pr merge", "gh pr list # merge", ""):
            self.assertFalse(H.is_merge(cmd), cmd)

    def test_unbalanced_quote_falls_back(self) -> None:
        self.assertTrue(H.is_merge("gh pr merge 5 'oops"))


class HookTest(unittest.TestCase):
    def test_never_blocks(self) -> None:
        for stdin in ("not json", "[]", json.dumps({"hook_event_name": "SessionStart", "cwd": "/nonexistent"})):
            done = run_hook(stdin, {"CLAUDE_PROJECT_DIR": "/nonexistent"})
            self.assertEqual(done.returncode, 0, done.stderr)

    def test_post_tool_use_without_merge_is_silent(self) -> None:
        done = run_hook(json.dumps({"hook_event_name": "PostToolUse", "tool_input": {"command": "ls"}}))
        self.assertEqual((done.returncode, done.stdout), (0, ""))

    def test_session_start_orders_orient_first_and_reports_failures(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            for script, body in ((H.ORIENT, 'print("Claims (0): none")'),
                                 (H.SWEEP, 'print("removed /x/y (agent/claude/y, PR merged)")'),
                                 (H.STATUS, 'import sys; print("bad entry"); sys.exit(1)'),
                                 (H.PRUNE, "")):
                Path(d, script).parent.mkdir(parents=True, exist_ok=True)
                Path(d, script).write_text(body + "\n")
            with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": d}):
                lines = H.run({"hook_event_name": "SessionStart", "cwd": d})
            self.assertEqual(lines[0], "Who works on what (make orient for PRs):")
            self.assertEqual(lines[1], "Claims (0): none")
            self.assertTrue(lines[2].startswith("Worktree sweep: removed 1, kept 0; details: "), lines)
            self.assertIn("removed /x/y", Path(d, H.LOG).read_text())
            self.assertTrue(any(line.startswith("wiki/STATUS.md: bad entry") for line in lines), lines)

    def test_timeout_is_one_line(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            Path(d, H.SWEEP).parent.mkdir(parents=True)
            Path(d, H.SWEEP).write_text("import time; time.sleep(5)\n")
            with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": d}), mock.patch.object(H, "TIMEOUT", 0.5):
                lines = H.run({"hook_event_name": "PostToolUse", "cwd": d, "tool_input": {"command": "gh pr merge 1"}})
            self.assertEqual(len(lines), 1)
            self.assertIn("was stopped", lines[0])

    def test_summary_names_worktrees_that_need_a_look(self) -> None:
        text = H.summary(["removed /a/one (b, PR merged)", "kept /a/two (b): merged, but dirty",
                          "waiting /a/three (b): merged under 30 minutes ago"], ["archived x to y"])
        self.assertEqual(text, "Worktree sweep: removed 1, kept 2 (1 need a look: two); progress files archived 1")


if __name__ == "__main__":
    unittest.main()
