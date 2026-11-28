"""check_py_sizes: line limits by kind, rows as caps, the 90 percent warning, --update and --accept."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ratchet_helpers import RUFF_TOML, ROOT, git_repo, load, put, run_main  # noqa: E402

S = load(ROOT / "tools/audit/check_py_sizes.py", "check_py_sizes")


def lines(n: int) -> str:
    return "x = 1\n" * n


class Ratchet(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.sizes = self.tmp_path / "py_sizes.csv"

    def repo(self, files: dict[str, str], rows: dict[str, int]) -> Path:
        self.sizes.write_text(S.sizes_text(rows), encoding="utf-8")
        return git_repo(self.tmp_path, {"ruff.toml": RUFF_TOML, **files})

    def check(self, repo: Path, *argv: str) -> tuple[int, str]:
        return run_main(S.main, list(argv), root=repo, sizes_path=self.sizes)

    def rows(self) -> dict[str, int]:
        result: dict[str, int] = S.read_sizes(self.sizes)
        return result

    def test_limits_by_kind(self) -> None:
        repo = self.repo({"ok.py": lines(800), "ok.js": lines(800), "ok.sh": lines(500), "big.sh": lines(501)}, {})
        code, out = self.check(repo)
        self.assertEqual(code, 1)
        self.assertIn("big.sh: 501 lines, over 500 with no row", out)
        self.assertNotIn("ok.", out.split("problem(s)")[1])

    def test_a_new_untracked_file_over_its_limit_fails(self) -> None:
        repo = self.repo({}, {})
        put(repo, {"new.py": lines(801)})
        self.assertEqual(self.check(repo)[0], 1)

    def test_a_listed_file_may_not_pass_its_row(self) -> None:
        repo = self.repo({"big.py": lines(901)}, {"big.py": 900})
        code, out = self.check(repo)
        self.assertEqual(code, 1)
        self.assertIn("grew from 900 to 901", out)

    def test_a_shrink_passes_with_a_note_and_update_lowers_the_row(self) -> None:
        repo = self.repo({"big.py": lines(850), "gone_under.py": lines(700)}, {"big.py": 900, "gone_under.py": 820})
        code, out = self.check(repo)
        self.assertEqual(code, 0)
        self.assertIn("2 listed file(s) below their row or gone", out)
        self.assertEqual(self.check(repo, "--update")[0], 0)
        self.assertEqual(self.rows(), {"big.py": 850})

    def test_update_refuses_while_a_file_is_past_its_row(self) -> None:
        repo = self.repo({"big.py": lines(850), "grew.py": lines(950)}, {"big.py": 900, "grew.py": 900})
        code, out = self.check(repo, "--update")
        self.assertEqual(code, 1)
        self.assertIn("--update refused", out)
        self.assertEqual(self.rows(), {"big.py": 900, "grew.py": 900})

    def test_accept_raises_or_adds_a_row_by_name_only(self) -> None:
        repo = self.repo({"grew.py": lines(950), "new.py": lines(810)}, {"grew.py": 900})
        self.assertEqual(self.check(repo, "--update", "--accept", "grew.py")[0], 1)     # new.py is not accepted
        code, _ = self.check(repo, "--update", "--accept", "grew.py", "--accept", "new.py")
        self.assertEqual(code, 0)
        self.assertEqual(self.rows(), {"grew.py": 950, "new.py": 810})

    def test_accept_of_a_file_that_does_not_need_it_is_an_error(self) -> None:
        repo = self.repo({"small.py": lines(10)}, {})
        self.assertEqual(self.check(repo, "--update", "--accept", "small.py")[0], 2)
        self.assertEqual(self.check(repo, "--accept", "small.py")[0], 2)      # --accept needs --update

    def test_warning_at_90_percent_does_not_fail(self) -> None:
        repo = self.repo({"near.py": lines(720), "below.py": lines(719)}, {})
        code, out = self.check(repo)
        self.assertEqual(code, 0)
        self.assertIn("WARNING: near.py", out)
        self.assertNotIn("below.py", out)

    def test_excluded_folders_and_node_modules_are_skipped(self) -> None:
        repo = self.repo({"external/big.py": lines(900), "web/node_modules/big.js": lines(900)}, {})
        self.assertEqual(self.check(repo)[0], 0)

    def test_a_bad_row_is_an_error(self) -> None:
        repo = self.repo({}, {})
        self.sizes.write_text("path,lines\nsmall.py,10\n", encoding="utf-8")
        code, out = self.check(repo)
        self.assertEqual(code, 2)
        self.assertIn("not over 800", out)

    def test_count_lines_counts_a_last_line_with_no_newline(self) -> None:
        path = self.tmp_path / "f.py"
        path.write_text("a\nb", encoding="utf-8")
        self.assertEqual(S.count_lines(path), 2)


class RepoRows(unittest.TestCase):
    def test_the_committed_rows_are_valid(self) -> None:
        S.read_sizes()


if __name__ == "__main__":
    unittest.main()
