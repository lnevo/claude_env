"""check_mypy: the pin, the strict folders from mypy.ini, batches by file name, and the baseline ratchet.

mypy itself is a fake python here: it answers `-m mypy --version` with a set version and prints the error lines
the test wrote for the files it is given, so the tests do not need mypy installed.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ratchet_helpers import RUFF_TOML, ROOT, fake_tool, git_repo, load, run_main  # noqa: E402

M = load(ROOT / "tools/audit/check_mypy.py", "check_mypy")

FAKE_PYTHON = r'''
import json
here = os.path.dirname(os.path.abspath(__file__))
if args[-1] == "--version":
    print("mypy " + open(os.path.join(here, "version")).read().strip()); sys.exit(0)
files = [a for a in args if a.endswith(".py")]
open(os.path.join(here, "batches.jsonl"), "a").write(json.dumps(files) + "\n")
errors = json.load(open(os.path.join(here, "errors.json")))
lines = [f"{f}:{i + 1}: error: bad  [misc]" for f in files for i in range(errors.get(f, 0))]
print("\n".join(lines))
sys.exit(1 if lines else 0)
'''
MYPY_INI = "[mypy]\nignore_missing_imports = True\n"
STRICT_INI = MYPY_INI + "[mypy-pkg.*]\ndisallow_untyped_defs = True\n[mypy-pkg.tests.*]\ndisallow_untyped_defs = False\n"


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.bin = self.tmp_path / "bin"
        self.python = fake_tool(self.bin / "python", FAKE_PYTHON)
        self.set_version("1.0")
        self.set_errors({})
        patcher = mock.patch.object(M, "interpreters", lambda root: [self.python])
        patcher.start()
        self.addCleanup(patcher.stop)

    def set_version(self, version: str) -> None:
        (self.bin / "version").write_text(version, encoding="utf-8")

    def set_errors(self, errors: dict[str, int]) -> None:
        (self.bin / "errors.json").write_text(json.dumps(errors), encoding="utf-8")

    def batches(self) -> list[list[str]]:
        path = self.bin / "batches.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def repo(self, files: dict[str, str], ini: str = MYPY_INI, baseline: dict[str, int] | None = None) -> Path:
        repo = git_repo(self.tmp_path, {"mypy.ini": ini, "ruff.toml": RUFF_TOML, "requirements.txt": "mypy==1.0\n",
                                        **files})
        path = repo / M.BASELINE
        path.parent.mkdir(parents=True, exist_ok=True)
        if baseline is not None:
            path.write_text(json.dumps(baseline), encoding="utf-8")
        return repo

    def check(self, repo: Path, *argv: str) -> tuple[int, str]:
        return run_main(M.main, list(argv), root=repo)


class Ratchet(Base):
    def test_a_rise_fails_and_a_new_file_with_errors_rises_from_zero(self) -> None:
        repo = self.repo({"a.py": "", "b.py": ""}, baseline={"a.py": 2})
        self.set_errors({"a.py": 3, "b.py": 1})
        code, out = self.check(repo)
        self.assertEqual(code, 1)
        self.assertIn("rose: a.py: 2 -> 3", out)
        self.assertIn("rose: b.py: 0 -> 1", out)

    def test_a_fall_passes_with_a_note_and_update_locks_it_in(self) -> None:
        repo = self.repo({"a.py": "", "b.py": ""}, baseline={"a.py": 2, "b.py": 1})
        self.set_errors({"a.py": 1})
        code, out = self.check(repo)
        self.assertEqual(code, 0)
        self.assertIn("2 file(s) below the baseline", out)
        self.assertEqual(self.check(repo, "--update")[0], 0)
        self.assertEqual(json.loads((repo / M.BASELINE).read_text()), {"a.py": 1})

    def test_update_refuses_while_any_count_is_higher(self) -> None:
        repo = self.repo({"a.py": "", "b.py": ""}, baseline={"a.py": 2})
        self.set_errors({"a.py": 1, "b.py": 1})
        code, out = self.check(repo, "--update")
        self.assertEqual(code, 1)
        self.assertIn("--update refused", out)
        self.assertEqual(json.loads((repo / M.BASELINE).read_text()), {"a.py": 2})

    def test_strict_folders_must_have_no_errors_and_their_basic_tests_use_the_baseline(self) -> None:
        repo = self.repo({"pkg/mod.py": "", "pkg/tests/test_mod.py": ""}, ini=STRICT_INI,
                         baseline={"pkg/mod.py": 5, "pkg/tests/test_mod.py": 1})
        self.set_errors({"pkg/mod.py": 1, "pkg/tests/test_mod.py": 1})
        code, out = self.check(repo)
        self.assertEqual(code, 1)
        self.assertIn("strict: pkg/mod.py: 1 error(s)", out)
        self.assertNotIn("test_mod", out)

    def test_no_baseline_fails_until_update_writes_the_first(self) -> None:
        repo = self.repo({"a.py": ""})
        self.set_errors({"a.py": 2})
        self.assertEqual(self.check(repo)[0], 1)
        self.assertEqual(self.check(repo, "--update")[0], 0)
        self.assertEqual(json.loads((repo / M.BASELINE).read_text()), {"a.py": 2})
        self.assertEqual(self.check(repo)[0], 0)


class Setup(Base):
    def test_another_mypy_version_exits_2(self) -> None:
        repo = self.repo({"a.py": ""}, baseline={})
        self.set_version("9.9")
        code, out = self.check(repo)
        self.assertEqual(code, 2)
        self.assertIn("mypy 1.0 (requirements.txt) not found", out)
        self.assertIn("has mypy 9.9", out)

    def test_no_pin_exits_2(self) -> None:
        repo = self.repo({"a.py": ""}, baseline={})
        (repo / "requirements.txt").write_text("ruff==1.0\n", encoding="utf-8")
        self.assertEqual(self.check(repo)[0], 2)

    def test_a_mypy_crash_exits_2(self) -> None:
        repo = self.repo({"a.py": ""}, baseline={})
        fake_tool(self.python, "print('mypy 1.0') if args[-1] == '--version' else sys.exit(2)")
        self.assertEqual(self.check(repo)[0], 2)


class Files(Base):
    def test_batches_never_hold_two_files_of_one_name(self) -> None:
        names = ["a/main.py", "b/main.py", "a/x.py", "c/main.py", "b/x.py"]
        self.assertEqual(M.batches(names), [["a/main.py", "a/x.py"], ["b/main.py", "b/x.py"], ["c/main.py"]])

    def test_a_run_uses_those_batches(self) -> None:
        repo = self.repo({"a/main.py": "", "b/main.py": "", "a/x.py": ""}, baseline={})
        self.assertEqual(self.check(repo)[0], 0)
        self.assertEqual(self.batches(), [["a/main.py", "a/x.py"], ["b/main.py"]])

    def test_excluded_folders_and_mypy_exclude_are_skipped(self) -> None:
        repo = self.repo({"a.py": "", "external/v.py": "", "gen/g.py": ""}, ini=MYPY_INI + "exclude = gen/\n")
        self.assertEqual(M.checked_files(repo), ["a.py"])

    def test_count_errors_ignores_notes(self) -> None:
        out = "a.py:1: error: x  [misc]\na.py:2:5: error: y\na.py:3: note: z\nb.py:1: error: w\n"
        self.assertEqual(M.count_errors(out), {"a.py": 2, "b.py": 1})

    def test_a_strict_section_must_name_a_folder(self) -> None:
        repo = self.repo({"a.py": ""}, ini=MYPY_INI + "[mypy-missing.*]\ndisallow_untyped_defs = True\n")
        with self.assertRaises(M.SetupError):
            M.strict_scope(repo)


class RepoFiles(unittest.TestCase):
    def test_the_committed_files_are_valid(self) -> None:
        self.assertIsNotNone(M.read_baseline(ROOT / M.BASELINE))
        M.strict_scope(ROOT)
        self.assertEqual(M.pinned_version(ROOT, "mypy").count("."), 2)


if __name__ == "__main__":
    unittest.main()
