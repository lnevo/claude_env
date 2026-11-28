"""check_habits counts each habit per file, and the ratchet refuses a rise and notes a fall for --update."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ratchet_helpers import RUFF_TOML, ROOT, git_repo, load, put, run_main  # noqa: E402

H = load(ROOT / "tools/audit/check_habits.py", "check_habits")

LIB_EXIT = "import sys\n\ndef helper():\n    sys.exit('no')\n"
LIB_CLEAN = "def helper():\n    raise ValueError('no')\n"
APP = "import lib\n\ndef main():\n    lib.helper()\n\nif __name__ == '__main__':\n    raise SystemExit(main())\n"


def counts(text: str, rel: str = "tools/x.py", imported: bool = True) -> dict[str, int]:
    result: dict[str, int] = H.count_file(rel, text, imported)
    return result


class HabitCounts(unittest.TestCase):
    def test_lost_cause_only_when_the_error_text_is_kept(self) -> None:
        text = ("try:\n    f()\nexcept OSError as err:\n    raise ValueError(str(err)) from None\n"
                "try:\n    f()\nexcept OSError as e:\n    raise ValueError(f'bad {e.strerror}') from None\n"
                "try:\n    f()\nexcept KeyError:\n    raise ValueError('no key') from None\n"
                "try:\n    f()\nexcept OSError as err:\n    raise ValueError(str(err)) from err\n")
        self.assertEqual(counts(text), {"lost-cause": 2})

    def test_a_raise_in_nested_handlers_counts_once(self) -> None:
        text = ("try:\n    f()\nexcept OSError as err:\n    try:\n        g()\n    except KeyError as key:\n"
                "        raise ValueError(f'{err} {key}') from None\n")
        self.assertEqual(counts(text), {"lost-cause": 1})

    def test_dated_note_in_comments_and_strings(self) -> None:
        note = "(owner, " + "2026-11-25)"       # split, so this file holds no note of its own
        text = f'"""Kept {note}."""\nX = 1  # {note.title()}\n'
        self.assertEqual(counts(text), {"dated-note": 2})
        self.assertEqual(counts("X = 1  # owner said so in 2026\n"), {})

    def test_dated_note_in_a_file_that_does_not_parse(self) -> None:
        note = "owner " + "2026-11-25"
        self.assertEqual(counts(f"def (:\n# {note}\n"), {"dated-note": 1})

    def test_exit_outside_main_counts_only_in_imported_files(self) -> None:
        text = ("import sys\nif not sys.argv:\n    sys.exit(1)\n"
                "def helper():\n    raise SystemExit('no')\n"
                "def main():\n    sys.exit(2)\n"
                "if __name__ == '__main__':\n    raise SystemExit(main())\n")
        self.assertEqual(counts(text), {"import-exit": 2})
        self.assertEqual(counts(text, imported=False), {})

    def test_exec_and_globals_update(self) -> None:
        text = "exec(open('p').read())\nglobals().update({'a': 1})\nd = {}\nd.update(a=1)\n"
        self.assertEqual(counts(text), {"exec-parts": 2})

    def test_source_asserts_only_when_they_are_most_asserts_of_a_test(self) -> None:
        text = ("from pathlib import Path\nSRC = Path('tool.py').read_text()\n"
                "def test_a():\n    assert 'x' in SRC\n    assert 'y' not in SRC\n    assert 1 == 1\n")
        self.assertEqual(counts(text, rel="tests/test_tool.py"), {"source-asserts": 2})
        self.assertEqual(counts(text, rel="tools/tool_report.py"), {})
        behaviour = text + "def test_b():\n    assert f() == 1\n    assert g() == 2\n"
        self.assertEqual(counts(behaviour, rel="tests/test_tool.py"), {})

    def test_imported_stems_reads_imports_and_file_names(self) -> None:
        texts = {"a.py": "import os, json as j\nfrom pkg.mod import x\nload('tools/helper.py')\n"}
        self.assertEqual(H.imported_stems(texts), {"os", "json", "mod", "helper"})


class Ratchet(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)

    def repo(self, files: dict[str, str], baseline: dict[str, dict[str, int]] | None) -> tuple[Path, Path]:
        repo = git_repo(self.tmp_path, {"ruff.toml": RUFF_TOML, **files})
        path = self.tmp_path / "habits_baseline.json"
        if baseline is not None:
            path.write_text(json.dumps(baseline), encoding="utf-8")
        return repo, path

    def check(self, repo: Path, baseline: Path, *argv: str) -> tuple[int, str]:
        return run_main(H.main, list(argv), root=repo, baseline=baseline)

    def test_a_new_exit_in_an_imported_module_fails(self) -> None:
        repo, baseline = self.repo({"lib.py": LIB_CLEAN, "app.py": APP}, {})
        put(repo, {"lib.py": LIB_EXIT})
        code, out = self.check(repo, baseline)
        self.assertEqual(code, 1)
        self.assertIn("lib.py: import-exit 0 -> 1", out)

    def test_removing_an_old_exit_passes_with_a_note(self) -> None:
        repo, baseline = self.repo({"lib.py": LIB_EXIT, "app.py": APP}, {"lib.py": {"import-exit": 1}})
        put(repo, {"lib.py": LIB_CLEAN})
        code, out = self.check(repo, baseline)
        self.assertEqual(code, 0)
        self.assertIn("1 file(s) below the baseline", out)
        self.assertEqual(json.loads(baseline.read_text()), {"lib.py": {"import-exit": 1}})   # a check never writes

    def test_update_locks_in_a_fall(self) -> None:
        repo, baseline = self.repo({"lib.py": LIB_CLEAN, "app.py": APP}, {"lib.py": {"import-exit": 1}})
        self.assertEqual(self.check(repo, baseline, "--update")[0], 0)
        self.assertEqual(json.loads(baseline.read_text()), {})

    def test_update_refuses_while_any_count_is_higher(self) -> None:
        old = "exec('x = 1')\n"
        repo, baseline = self.repo({"lib.py": LIB_EXIT, "app.py": APP, "old.py": old + old},
                                   {"old.py": {"exec-parts": 3}})
        code, out = self.check(repo, baseline, "--update")
        self.assertEqual(code, 1)
        self.assertIn("refused", out)
        self.assertEqual(json.loads(baseline.read_text()), {"old.py": {"exec-parts": 3}})

    def test_a_new_untracked_file_with_a_habit_is_a_rise_from_zero(self) -> None:
        repo, baseline = self.repo({"app.py": "x = 1\n"}, {})
        put(repo, {"new.py": "exec('y = 2')\n"})
        code, out = self.check(repo, baseline)
        self.assertEqual(code, 1)
        self.assertIn("new.py: exec-parts 0 -> 1", out)

    def test_excluded_folders_are_not_read(self) -> None:
        repo, baseline = self.repo({"external/vendor.py": "exec('y = 2')\n"}, {})
        self.assertEqual(self.check(repo, baseline)[0], 0)

    def test_no_baseline_fails_until_update_writes_the_first(self) -> None:
        repo, baseline = self.repo({"old.py": "exec('x')\n"}, None)
        self.assertEqual(self.check(repo, baseline)[0], 1)
        self.assertEqual(self.check(repo, baseline, "--update")[0], 0)
        self.assertEqual(json.loads(baseline.read_text()), {"old.py": {"exec-parts": 1}})
        self.assertEqual(self.check(repo, baseline)[0], 0)

    def test_a_bad_baseline_fails(self) -> None:
        repo, baseline = self.repo({}, {"a.py": {"no-such-habit": 1}})
        code, out = self.check(repo, baseline)
        self.assertEqual(code, 1)
        self.assertIn("each count must be a habit", out)


class RepoBaseline(unittest.TestCase):
    def test_the_committed_baseline_is_valid(self) -> None:
        self.assertIsNotNone(H.read_baseline())


if __name__ == "__main__":
    unittest.main()
