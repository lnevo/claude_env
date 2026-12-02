"""orient: claim and unclaim, stale and malformed claims, and the Coordinator line that holds the merge queue.

A temporary origin, main checkout and worktree stand in for the project; --short makes no network call.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "tools/agent/orient.py"
spec = importlib.util.spec_from_file_location("tmpl_orient_test", SCRIPT)
O = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = O
spec.loader.exec_module(O)
P = sys.modules["orient_pages"]

PAGE = "# Billing\n\nStatus: active\n{extra}\nThe work.\n"


def sh(*args: str, cwd: str) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class ParsePageTest(unittest.TestCase):
    def test_valid_claim_coordinator_and_dashboard(self) -> None:
        page = P.parse_page("b.md", PAGE.format(extra="Coordinator: lead, since 2026-11-28 09:00\n"
                                                      "Dashboard: https://example.invalid/d\n"
                                                      "Claimed: agent/claude/b, /w/b, since 2026-11-28 10:00"))
        self.assertEqual((page.problems, page.queue_problems), ([], []))
        self.assertEqual([c.branch for c in page.claims], ["agent/claude/b"])
        self.assertEqual([(c.name, c.since) for c in page.coordinators], [("lead", "2026-11-28 09:00")])

    def test_malformed_and_misplaced(self) -> None:
        cases = {
            "Claimed: agent/claude/b /w/b since yesterday": "malformed Claimed line",
            "Claimed: agent/claude/b, w/b, since 2026-11-28 10:00": "not absolute",
            "Claimed: agent/claude/b, /w/b, since 2026-13-40 10:00": "not a real date",
            "- **Claimed:** agent/claude/b": "malformed Claimed line",
        }
        for line, want in cases.items():
            page = P.parse_page("b.md", PAGE.format(extra=line))
            self.assertIn(want, page.problems[0][1], line)
        page = P.parse_page("b.md", PAGE.format(extra="\nClaimed: agent/claude/b, /w/b, since 2026-11-28 10:00"))
        self.assertIn("not directly under", page.problems[0][1])
        page = P.parse_page("b.md", PAGE.replace("active", "parked").format(
            extra="Claimed: agent/claude/b, /w/b, since 2026-11-28 10:00"))
        self.assertIn("not active", page.problems[0][1])

    def test_malformed_coordinator(self) -> None:
        for line, want in (("Coordinator: lead since today", "malformed Coordinator line"),
                           ("Coordinator: lead, since 2026-11-28 25:00", "not a real date")):
            page = P.parse_page("b.md", PAGE.format(extra=line))
            self.assertEqual(page.coordinators, [])
            self.assertIn(want, page.queue_problems[0][1])

    def test_fenced_and_commented_lines_not_read(self) -> None:
        text = PAGE.format(extra="") + "```\nClaimed: x\n```\n<!-- Claimed: y -->\n"
        self.assertEqual(P.parse_page("b.md", text).problems, [])


class OrientRepoTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = os.path.realpath(tmp.name)
        sh("git", "init", "-q", "--bare", "-b", "main", f"{d}/origin.git", cwd=d)
        self.main = f"{d}/main"
        sh("git", "clone", "-q", f"{d}/origin.git", self.main, cwd=d)
        for key, value in (("user.email", "t@example.invalid"), ("user.name", "t"), ("commit.gpgsign", "false")):
            sh("git", "config", key, value, cwd=self.main)
        Path(self.main, "wiki/projects").mkdir(parents=True)
        Path(self.main, "wiki/projects/billing.md").write_text(PAGE.format(extra=""))
        Path(self.main, ".gitignore").write_text(".claude/worktrees/\n")
        sh("git", "add", ".", cwd=self.main)
        sh("git", "commit", "-q", "-m", "init", cwd=self.main)
        sh("git", "push", "-q", "origin", "main", cwd=self.main)
        self.wt = f"{self.main}/.claude/worktrees/billing"
        sh("git", "worktree", "add", "-q", "-b", "agent/claude/billing", self.wt, "origin/main", cwd=self.main)

    def cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.wt, capture_output=True, text=True,
                              timeout=60)

    def test_claim_then_unclaim(self) -> None:
        done = self.cli("claim", "billing")
        self.assertEqual(done.returncode, 0, done.stderr)
        text = Path(self.wt, "wiki/projects/billing.md").read_text()
        self.assertRegex(text, rf"Status: active\nClaimed: agent/claude/billing, {self.wt}, since \d{{4}}-")
        self.assertIn("already claimed", self.cli("claim", "billing").stdout)
        report = "\n".join(O.report(True, self.wt))
        self.assertIn("Claims (1):", report)
        self.assertIn("[worktree present]", report)
        done = self.cli("unclaim", "billing")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(Path(self.wt, "wiki/projects/billing.md").read_text(), PAGE.format(extra=""))
        self.assertEqual(self.cli("unclaim", "billing").returncode, 2)

    def test_claim_refused_on_main_and_inactive_page(self) -> None:
        done = subprocess.run([sys.executable, str(SCRIPT), "claim", "billing"], cwd=self.main, capture_output=True,
                              text=True)
        self.assertEqual(done.returncode, 2)
        self.assertIn("not main", done.stderr)
        page = Path(self.wt, "wiki/projects/billing.md")
        page.write_text(page.read_text().replace("active", "done (2026-11-27)"))
        self.assertIn("not active", self.cli("claim", "billing").stderr)

    def test_stale_and_malformed_claims_reported(self) -> None:
        Path(self.wt, "wiki/projects/billing.md").write_text(PAGE.format(
            extra="Claimed: agent/claude/gone, /nowhere/gone, since 2026-11-01 10:00"))
        Path(self.wt, "wiki/projects/other.md").write_text(PAGE.format(extra="Claimed: oops"))
        Path(self.wt, "wiki/projects/_TEMPLATE.md").write_text(PAGE.format(extra="Claimed: <branch>"))
        report = "\n".join(O.report(True, self.wt))
        self.assertIn("[STALE: no worktree at that path; remove the line in .claude/worktrees/billing]", report)
        self.assertIn("Claim problems (1):", report)
        self.assertIn("other.md:4 in .claude/worktrees/billing: malformed Claimed line", report)

    def test_drop_stale_removes_uncommitted_lines_and_names_committed_ones(self) -> None:
        gone = "Claimed: agent/claude/gone, /nowhere/gone, since 2026-11-01 10:00"
        live = f"Claimed: agent/claude/billing, {self.wt}, since 2026-11-01 10:00"
        Path(self.wt, "wiki/projects/billing.md").write_text(PAGE.format(extra=f"{gone}\n{live}"))
        Path(self.main, "wiki/projects/billing.md").write_text(PAGE.format(extra=gone))
        done = self.cli("drop-stale")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(f"removed the stale claim line '{gone}' from {self.wt}/wiki/projects/billing.md", done.stdout)
        self.assertIn(f"action: remove the stale claim line '{gone}' from {self.main}/", done.stdout)
        self.assertEqual(Path(self.wt, "wiki/projects/billing.md").read_text(), PAGE.format(extra=live))
        self.assertIn(gone, Path(self.main, "wiki/projects/billing.md").read_text())
        self.assertEqual(self.cli("drop-stale").stdout.count("removed"), 0)

    def test_drop_stale_keeps_a_committed_line(self) -> None:
        gone = "Claimed: agent/claude/gone, /nowhere/gone, since 2026-11-01 10:00"
        Path(self.wt, "wiki/projects/billing.md").write_text(PAGE.format(extra=gone))
        sh("git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-qam", "claim", cwd=self.wt)
        done = self.cli("drop-stale")
        self.assertIn("action: remove the stale claim line", done.stdout)
        self.assertIn(gone, Path(self.wt, "wiki/projects/billing.md").read_text())

    def test_coordinator_line_and_warnings(self) -> None:
        lines = O.report(True, self.wt)
        self.assertIn(O.QUEUE_NOBODY, lines)
        page = Path(self.wt, "wiki/projects/billing.md")
        page.write_text(PAGE.format(extra="Coordinator: lead-session, since 2026-11-28 09:00"))
        lines = O.report(True, self.wt)
        self.assertIn("Coordinator: lead-session, since 2026-11-28 09:00 (wiki/projects/billing.md)", lines)
        page.write_text(PAGE.format(extra="Coordinator: lead-session"))
        text = "\n".join(O.report(True, self.wt))
        self.assertIn("warning: wiki/projects/billing.md:4", text)
        self.assertIn("malformed Coordinator line", text)

    def test_worktree_with_commits_is_in_progress(self) -> None:
        self.assertIn("Worktrees in progress (0; commits not on origin/main, or locked by a running session): none",
                      O.report(True, self.wt))
        Path(self.wt, "x.txt").write_text("x")
        sh("git", "add", "x.txt", cwd=self.wt)
        sh("git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "-m", "x", cwd=self.wt)
        text = "\n".join(O.report(True, self.wt))
        self.assertIn("agent/claude/billing, 1 ahead", text)
        self.assertIn(".claude/worktrees/billing (this session)", text)


if __name__ == "__main__":
    unittest.main()
