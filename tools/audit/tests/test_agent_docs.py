"""check_agent_docs.py: dead links and backticked paths, the root AGENTS.md cap, long wiki table cells, unclosed
fences and comments, in a scratch repo."""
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
spec = importlib.util.spec_from_file_location("tmpl_agent_docs_test", ROOT / "tools/audit/check_agent_docs.py")
assert spec and spec.loader
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)


class RepoCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.write("AGENTS.md", "# Rules\n\nRead [home](wiki/home.md) and `tools/x.py`.\n")
        self.write("wiki/home.md", "# Home\n")
        self.write("tools/x.py", "x = 1\n")

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        subprocess.run(["git", "-C", str(self.root), "add", rel], check=True)

    def run_main(self) -> tuple[int, str]:
        out = io.StringIO()
        with redirect_stdout(out):
            code = D.main(self.root)
        return code, out.getvalue()


class PathsTest(RepoCase):
    def test_clean_repo_passes(self) -> None:
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertTrue(out.startswith("OK:"))

    def test_broken_link_and_missing_path_fail(self) -> None:
        self.write("tools/AGENTS.md", "See [gone](../wiki/gone.md), `tools/gone.py` and [ok](x.py).\n")
        self.assertEqual(D.problems(self.root), ["tools/AGENTS.md: broken link ../wiki/gone.md",
                                                 "tools/AGENTS.md: missing path tools/gone.py"])

    def test_a_folder_skill_is_checked_like_a_top_level_one(self) -> None:
        self.write("tools/sub/.claude/skills/s/SKILL.md", "---\ndescription: d\n---\nRun `tools/gone.py`.\n")
        self.assertEqual(D.problems(self.root), ["tools/sub/.claude/skills/s/SKILL.md: missing path tools/gone.py"])

    def test_links_that_leave_the_repo(self) -> None:
        self.write(".claude/commands/done.md", "[x](../../../etc/passwd) and [y](/abs) and `../tools/x.py`\n")
        found = D.problems(self.root)
        self.assertIn(".claude/commands/done.md: link ../../../etc/passwd leaves the repo", found)
        self.assertIn(".claude/commands/done.md: link /abs leaves the repo", found)
        self.assertIn(".claude/commands/done.md: path ../tools/x.py leaves the repo", found)

    def test_not_checked(self) -> None:
        self.write(".gitignore", "private/\n")
        self.write("wiki/AGENTS_GIT.md", "[web](https://example.invalid/a) [m](mailto:a@example.invalid) "
                   "[top](#top) `tools/<name>.py` `tools/*.py` `$HOME/x` `other/x.py` `private/notes.md` "
                   "<!-- `tools/hidden.py` --> `x/y`\n")
        self.assertEqual(D.problems(self.root), [])

    def test_a_folder_git_no_longer_tracks_is_still_checked(self) -> None:
        self.write("AGENTS.md", "`docs/gone.md`\n")
        self.assertEqual(D.problems(self.root), ["AGENTS.md: missing path docs/gone.md"])

    def test_missing_root_agents(self) -> None:
        subprocess.run(["git", "-C", str(self.root), "rm", "-q", "-f", "AGENTS.md"], check=True)
        self.assertEqual(D.problems(self.root), ["AGENTS.md: missing at the repo root"])

    def test_git_failure_is_a_fail_line(self) -> None:
        self.root = self.root / "gone"
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("FAIL git ls-files"), out)


class SizeTest(RepoCase):
    def test_root_over_lines(self) -> None:
        self.write("AGENTS.md", "x\n" * (D.MAX_ROOT_LINES + 1))
        self.assertEqual(len(D.problems(self.root)), 1)
        self.assertIn("71 lines, over 70", D.problems(self.root)[0])

    def test_root_over_words(self) -> None:
        self.write("AGENTS.md", "word " * (D.MAX_ROOT_WORDS + 1))
        self.assertIn("1001 words, over 1000", D.problems(self.root)[0])

    def test_root_at_cap_passes(self) -> None:
        self.write("AGENTS.md", "x\n" * D.MAX_ROOT_LINES)
        self.assertEqual(D.problems(self.root), [])


class CellTest(RepoCase):
    def table(self, cell: str) -> str:
        return f"| A | B |\n|---|---|\n| short | {cell} |\n"

    def test_long_cell_fails_with_line_and_column(self) -> None:
        self.write("wiki/page.md", "# P\n\n" + self.table("w " * 81))
        self.assertEqual(D.problems(self.root), [
            "wiki/page.md:5: table cell 2 has 81 words (limit 80); move the detail to a section below the table "
            "and link it"])

    def test_cell_at_limit_and_exempt_history_pass(self) -> None:
        self.write("wiki/page.md", self.table("w " * 80))
        self.write("wiki/STATUS_LOG.md", self.table("w " * 200))
        self.write("wiki/archive/old.md", self.table("w " * 200))
        self.assertEqual(D.problems(self.root), [])

    def test_pipes_in_code_and_escaped_count_as_one_cell(self) -> None:
        self.assertEqual(D.split_cells("| `a|b` | c \\| d |"), [" `a|b` ", " c \\| d "])

    def test_tables_in_fences_and_comments_are_not_read(self) -> None:
        text = "```\n" + self.table("w " * 90) + "```\n<!--\n" + self.table("w " * 90) + "-->\n"
        self.assertEqual(D.cell_word_counts("wiki/x.md", text), [])

    def test_unclosed_fence_and_comment_are_problems(self) -> None:
        self.write("wiki/a.md", "x\n```\n| a |\n")
        self.write("wiki/b.md", "x\n<!-- open\n")
        found = D.problems(self.root)
        self.assertIn("wiki/a.md:2: code fence never closed", found)
        self.assertIn("wiki/b.md:2: HTML comment never closed", found)


if __name__ == "__main__":
    unittest.main()
