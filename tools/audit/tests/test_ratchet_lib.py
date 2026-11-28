"""ratchet_lib: the files git lists, path prefixes, ruff.toml's excluded folders, the pins and atomic writes."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ratchet_helpers import ROOT, git_repo, load, put  # noqa: E402

L = load(ROOT / "tools/audit/ratchet_lib.py", "ratchet_lib")


class Lib(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)

    def test_repo_files_lists_tracked_and_new_files_but_not_ignored_or_deleted(self) -> None:
        repo = git_repo(self.tmp_path, {".gitignore": "skip.py\n", "a.py": "", "gone.py": "", "b.sh": ""})
        put(repo, {"new.py": "", "skip.py": ""})
        (repo / "gone.py").unlink()
        self.assertEqual(L.repo_files(repo, ("**/*.py",)), ["a.py", "new.py"])

    def test_repo_files_outside_git_is_a_setup_error(self) -> None:
        with self.assertRaises(L.SetupError):
            L.repo_files(self.tmp_path, ("**/*.py",))

    def test_under_matches_whole_path_parts(self) -> None:
        self.assertTrue(L.under("external/x.py", ["external"]))
        self.assertTrue(L.under("a/b/c.py", ["a/b"]))
        self.assertFalse(L.under("externals/x.py", ["external"]))
        self.assertFalse(L.under("x/external/y.py", ["external"]))

    def test_excluded_dirs_reads_ruff_toml(self) -> None:
        (self.tmp_path / "ruff.toml").write_text('extend-exclude = ["external/", "archive"]\n', encoding="utf-8")
        self.assertEqual(L.excluded_dirs(self.tmp_path), ("external", "archive"))
        (self.tmp_path / "ruff.toml").write_text("extend-exclude = [", encoding="utf-8")
        with self.assertRaises(L.SetupError):
            L.excluded_dirs(self.tmp_path)
        (self.tmp_path / "ruff.toml").unlink()
        self.assertEqual(L.excluded_dirs(self.tmp_path), ())

    def test_pinned_version_wants_exactly_one_pin(self) -> None:
        req = self.tmp_path / "requirements.txt"
        req.write_text("# tools\nruff==0.1.0  # lint\nmypy==1.2.3\n", encoding="utf-8")
        self.assertEqual(L.pinned_version(self.tmp_path, "ruff"), "0.1.0")
        self.assertEqual(L.pinned_version(self.tmp_path, "mypy"), "1.2.3")
        req.write_text("ruff==0.1.0\nruff==0.2.0\n", encoding="utf-8")
        with self.assertRaises(L.SetupError):
            L.pinned_version(self.tmp_path, "ruff")
        with self.assertRaises(L.SetupError):
            L.pinned_version(self.tmp_path, "mypy")

    def test_write_atomic_replaces_the_file_and_leaves_no_temp(self) -> None:
        path = self.tmp_path / "out.json"
        path.write_text("old", encoding="utf-8")
        L.write_atomic(path, "new")
        self.assertEqual(path.read_text(encoding="utf-8"), "new")
        self.assertEqual([p.name for p in self.tmp_path.iterdir()], ["out.json"])

    def test_main_checkout_of_a_plain_repo_is_the_repo(self) -> None:
        repo = git_repo(self.tmp_path, {"a.py": ""})
        self.assertEqual(L.main_checkout(repo).resolve(), repo.resolve())


if __name__ == "__main__":
    unittest.main()
