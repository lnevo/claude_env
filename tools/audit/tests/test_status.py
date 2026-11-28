"""status.py: wiki/STATUS.md from one file per entry, the 60-word cap, and two branches that add entries merging
without conflict."""
from __future__ import annotations

import importlib.util
import io
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "tools/agent/status.py"
spec = importlib.util.spec_from_file_location("tmpl_status_test", SCRIPT)
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)


def sh(*args: str, cwd: str) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def entry(root: Path, section: str, slug: str, order: int, text: str) -> Path:
    path = root / "wiki/status" / section / f"{slug}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"order: {order}\n{text}\n")
    return path


class BuildTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))

    def run_main(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with redirect_stdout(out):
            code = S.main(list(args), root=self.root)
        return code, out.getvalue()

    def test_page_in_section_and_order_with_links_rebased(self) -> None:
        entry(self.root, "now", "b", 20, "**Second:** see [ADR](../../decisions/ADR-001-x.md).")
        entry(self.root, "now", "a", 10, "**First:** [site](https://example.invalid/a).")
        entry(self.root, "future", "z", 10, "Later.")
        code, _ = self.run_main()
        self.assertEqual(code, 0)
        text = (self.root / "wiki/STATUS.md").read_text()
        self.assertLess(text.index("**First:**"), text.index("**Second:**"))
        self.assertLess(text.index("## Now"), text.index("## Future goals"))
        self.assertIn("[ADR](decisions/ADR-001-x.md)", text)
        self.assertIn("(https://example.invalid/a)", text)

    def test_check_enforces_the_word_cap(self) -> None:
        entry(self.root, "now", "ok", 10, " ".join(["word"] * S.MAX_WORDS))
        self.assertEqual(self.run_main("--check")[0], 0)
        entry(self.root, "now", "long", 20, " ".join(["word"] * (S.MAX_WORDS + 1)))
        code, out = self.run_main("--check")
        self.assertEqual(code, 1)
        self.assertIn("wiki/status/now/long.md: 61 words, over 60", out)
        self.assertFalse((self.root / "wiki/STATUS.md").exists())  # --check writes nothing

    def test_other_problems(self) -> None:
        entry(self.root, "now", "a", 10, "**One:** text.")
        entry(self.root, "now", "b", 10, "**Two:** text.")
        entry(self.root, "owed", "c", 10, "**One:** again.")
        (self.root / "wiki/status/now/no-order.md").write_text("text\n")
        (self.root / "wiki/status/now/dash.md").write_text("order: 30\n- bullet\n")
        (self.root / "wiki/status/stray").mkdir()
        code, out = self.run_main("--check")
        self.assertEqual(code, 1)
        for want in ("a.md and b.md have the same order: 10", "no-order.md: an entry opens with an `order: N`",
                     "dash.md: the file holds the bullet's text", "wiki/status/stray: not a section",
                     "two entries for: One:"):
            self.assertIn(want, out)

    def test_quiet_prints_nothing_when_all_is_well(self) -> None:
        entry(self.root, "now", "a", 10, "Fine.")
        self.assertEqual(self.run_main("--quiet"), (0, ""))


class MergeTest(unittest.TestCase):
    """Two worktrees each add a status entry; merging both into main has no conflict and the page has both."""

    def test_two_entries_merge_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            repo = os.path.realpath(d) + "/repo"
            sh("git", "init", "-q", "-b", "main", repo, cwd=d)
            for key, value in (("user.email", "t@example.invalid"), ("user.name", "t"), ("commit.gpgsign", "false")):
                sh("git", "config", key, value, cwd=repo)
            Path(repo, ".gitignore").write_text("wiki/STATUS.md\n.claude/worktrees/\n")
            Path(repo, ".gitattributes").write_text("wiki/STATUS_LOG.md merge=union\n")
            Path(repo, "wiki").mkdir()
            Path(repo, "wiki/STATUS_LOG.md").write_text("# Log\n")
            entry(Path(repo), "now", "base", 10, "**Base:** here.")
            sh("git", "add", ".", cwd=repo)
            sh("git", "commit", "-q", "-m", "init", cwd=repo)
            for topic, order in (("one", 20), ("two", 30)):
                wt = f"{repo}/.claude/worktrees/{topic}"
                sh("git", "worktree", "add", "-q", "-b", f"agent/claude/{topic}", wt, "main", cwd=repo)
                entry(Path(wt), "now", topic, order, f"**{topic.title()}:** added on its branch.")
                with open(f"{wt}/wiki/STATUS_LOG.md", "a") as f:
                    f.write(f"- {topic} landed\n")
                sh("git", "add", "wiki", cwd=wt)
                sh("git", "commit", "-q", "-m", topic, cwd=wt)
            sh("git", "merge", "-q", "--no-ff", "-m", "one", "agent/claude/one", cwd=repo)
            sh("git", "merge", "-q", "--no-ff", "-m", "two", "agent/claude/two", cwd=repo)  # raises on a conflict
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(S.main(["--quiet"], root=Path(repo)), 0, out.getvalue())
            page = Path(repo, "wiki/STATUS.md").read_text()
            for lead in ("**Base:**", "**One:**", "**Two:**"):
                self.assertIn(lead, page)
            log = Path(repo, "wiki/STATUS_LOG.md").read_text()
            self.assertIn("- one landed", log)
            self.assertIn("- two landed", log)
            self.assertEqual(sh("git", "status", "--porcelain", cwd=repo), "")  # the built page is ignored


if __name__ == "__main__":
    unittest.main()
