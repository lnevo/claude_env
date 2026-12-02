"""make triage (tools/agent/triage.py): one read-only verifier per finding, then a fix brief.

A fake gh on PATH names the PR's head, a temp origin holds its branch, and a fake `claude` (TRIAGE_CLAUDE) reads its
prompt on stdin, records its call and answers in Claude Code's JSON shape. Nothing reaches the network.
"""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e5_helpers import ROOT, git_env, install_fake_gh, load, make_repos, sh, write  # noqa: E402

T = load(ROOT / "tools/agent/triage.py", "tmpl_triage_test")

FAKE_CLAUDE = r'''#!{python}
import json, os, subprocess, sys
prompt = sys.stdin.read()
head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as f:
    f.write(json.dumps({{"argv": sys.argv[1:], "head": head, "prompt": prompt}}) + "\n")
if "garbage" in prompt:
    print("not json"); sys.exit(1)
word = "CONFIRMED" if "real bug" in prompt else "WRONG"
print(json.dumps({{"result": word + "\nx.py:3 shows it\nfix: guard it", "total_cost_usd": 0.01, "num_turns": 2}}))
'''


class TriageCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.env = mock.patch.dict(os.environ, git_env())
        self.env.start()
        _, self.main, tree = make_repos(self.tmp)
        write(tree / "x.py", "print(1)\n")
        sh("git", "add", "x.py", cwd=tree)
        sh("git", "commit", "-q", "-m", "x", cwd=tree)
        sh("git", "push", "-q", "origin", "agent/claude/topic", cwd=tree)
        self.sha = sh("git", "rev-parse", "HEAD", cwd=tree)
        install_fake_gh(self.tmp, {"pr": {"headRefName": "agent/claude/topic", "headRefOid": self.sha}})
        claude = self.tmp / "fake-claude"
        claude.write_text(FAKE_CLAUDE.format(python=sys.executable))
        claude.chmod(claude.stat().st_mode | stat.S_IEXEC)
        self.log = self.tmp / "claude.jsonl"
        os.environ.update(TRIAGE_CLAUDE=str(claude), FAKE_CLAUDE_LOG=str(self.log), TRIAGE_AGENT="my-verifier",
                          CLAUDE_SESSION_CAP="1000")
        self.out = self.tmp / "out"

    def tearDown(self) -> None:
        self.env.stop()
        self._tmp.cleanup()

    def triage(self, findings: list[dict[str, object]]) -> int:
        path = self.tmp / "findings.json"
        path.write_text(json.dumps(findings))
        return T.main(["7", "--findings", str(path), "--out", str(self.out), "--jobs", "2"], repo=self.main)

    def calls(self) -> list[dict[str, object]]:
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_one_verifier_per_finding_and_a_fix_brief(self) -> None:
        code = self.triage([{"file": "x.py", "line": 3, "summary": "a real bug"},
                            {"file": "x.py", "line": 1, "summary": "a style nit"}])
        self.assertEqual(code, 0)
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        for call in calls:
            argv = call["argv"]
            self.assertEqual(call["head"], self.sha)            # it ran in a worktree at the PR's head
            self.assertEqual(argv[argv.index("--agent") + 1], "my-verifier")
            tools = argv[argv.index("--allowedTools") + 1:argv.index("--max-turns")]
            self.assertEqual(tools, ["Read", "Grep", "Glob"])
            self.assertIn("-p", argv)
        brief = (self.out / "fix-brief.md").read_text()
        self.assertIn("## Confirmed: fix these\n\n### x.py:3: a real bug", brief)
        self.assertIn("- x.py:1: a style nit (x.py:3 shows it)", brief)
        self.assertTrue((self.out / "prompt-01.md").read_text().startswith("Verify this one /code-review finding"))
        summary = json.loads((self.out / "summary.json").read_text())
        self.assertEqual(summary["counts"]["CONFIRMED"], 1)
        self.assertEqual(sh("git", "worktree", "list", "--porcelain", cwd=self.main).count("worktree "), 2)

    def test_an_unparsed_answer_is_not_verified(self) -> None:
        self.assertEqual(self.triage([{"file": "x.py", "summary": "garbage"}]), 1)
        self.assertIn("## Not verified\n\n- x.py: garbage (exit 1", (self.out / "fix-brief.md").read_text())

    def test_bad_findings_exit_2(self) -> None:
        self.assertEqual(self.triage([{"line": 1}]), 2)
        self.assertFalse(self.log.exists())

    def test_parse_verdict_needs_the_word_first(self) -> None:
        finding = T.Finding("f", 1, "s")
        run = T.Run(0, json.dumps({"result": "I think CONFIRMED"}), "")
        self.assertEqual(T.parse_verdict(finding, run, 1, 5).verdict, "NOT VERIFIED")
        run = T.Run(0, json.dumps({"result": "**PLAUSIBLE**: maybe"}), "")
        self.assertEqual(T.parse_verdict(finding, run, 1, 5).verdict, "PLAUSIBLE")
        self.assertEqual(T.parse_verdict(finding, T.Run(-9, "", "", True), 1, 5).verdict, "NOT VERIFIED")

    def test_count_claude_leaves_out_own_ancestors(self) -> None:
        ps = "1 0 launchd\n10 1 claude\n11 10 python3\n20 1 claude\n21 20 /usr/bin/claude\n"
        self.assertEqual(T.count_claude(ps, 11), 2)


class CapDefaults(unittest.TestCase):
    def test_defaults_follow_the_session_cap(self) -> None:
        # the starting session is left out of the count, so a cap of 3 sessions waits at 2 others plus verifiers
        self.assertEqual(T.cap_defaults(3), (2, 2))
        self.assertEqual(T.cap_defaults(T.SESSION_CAP), (min(T.MAX_JOBS, T.SESSION_CAP - 1), T.SESSION_CAP - 1))
        self.assertEqual(T.cap_defaults(1), (1, 1))
        for sessions in range(1, 12):
            jobs, waits_below = T.cap_defaults(sessions)
            self.assertLessEqual(jobs, waits_below)


if __name__ == "__main__":
    unittest.main()
