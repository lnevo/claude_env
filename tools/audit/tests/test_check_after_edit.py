"""The after-edit hook (.claude/hooks/check_after_edit.py): which checks an edited file runs, its time budget and its
ruff pass. The checks are not started: a fake subprocess records each argv (git still runs, in temp repos)."""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from guards_case import ROOT, load  # noqa: E402

TESTS = "tools/audit/tests"
FAKE_RUFF = '''
class RuffSetupError(Exception):
    pass


class RuffError(Exception):
    pass


def run(root, files):
    with open(files[0], encoding="utf-8") as handle:
        text = handle.read()
    if "SETUP" in text:
        raise RuffSetupError("ruff 0.0 is not the pinned 0.1")
    if "BROKEN" in text:
        raise RuffError("ruff printed something unreadable")
    found = [f"{files[0]}:1:8: F401 unused import" for line in text.splitlines() if line == "import os"]
    return len(found), "\\n".join(found)
'''


class Case(unittest.TestCase):
    FILES = {
        f"{TESTS}/test_one.py": "import one\n",
        f"{TESTS}/test_many_a.py": "from many import thing\n",
        f"{TESTS}/test_lists.py": 'SCRIPTS = ["tools/agent/many.py"]\n',
        f"{TESTS}/test_other.py": "import many_more, someone\n",
        f"{TESTS}/helper.py": "import one, many, lonely\n",
        "tools/audit/check_ruff.py": FAKE_RUFF,
    }

    def setUp(self) -> None:
        self.after = load(ROOT / ".claude/hooks/check_after_edit.py", "claude_check_after_edit_test")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        subprocess.run(["git", "init", "-q", str(self.root)], check=True, capture_output=True)
        (self.root / ".gitignore").write_text("ignored/\n", encoding="utf-8")
        for rel, text in self.FILES.items():
            self.write(rel, text)
        self.ran: list[list[str]] = []
        self.codes: dict[str, int] = {}
        self.slow: set[str] = set()
        real_run = subprocess.run

        def run(argv, **kwargs):
            if argv[0] == "git":
                return real_run(argv, **kwargs)
            self.assertEqual(kwargs["cwd"], str(self.root))
            self.ran.append(argv)
            if argv[-1] in self.slow:
                raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
            code = self.codes.get(argv[-1], 0)
            return subprocess.CompletedProcess(argv, code, "", "boom" if code else "")

        self.after.subprocess = type("FakeSubprocess", (), {
            "run": staticmethod(run), "TimeoutExpired": subprocess.TimeoutExpired,
            "SubprocessError": subprocess.SubprocessError})

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def hook(self, path: Path | str) -> tuple[int, str, str]:
        saved, out, err = sys.stdin, io.StringIO(), io.StringIO()
        sys.stdin = io.StringIO(json.dumps({"tool_input": {"file_path": str(path)}}))
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                return self.after.main(), out.getvalue(), err.getvalue()
        finally:
            sys.stdin = saved

    def files_run(self) -> list[str]:
        """The test file each unit run names (its -p argument), in order."""
        return [argv[-1] for argv in self.ran if "-p" in argv]


class MatchingTests(Case):
    def test_matching_tests_finds_whole_word_matches_only(self) -> None:
        self.assertEqual(self.after.matching_tests(str(self.root), "tools/agent/many.py"),
                         [f"{TESTS}/test_lists.py", f"{TESTS}/test_many_a.py"])
        self.assertEqual(self.after.matching_tests(str(self.root), "tools/agent/one.py"), [f"{TESTS}/test_one.py"])
        self.assertEqual(self.after.matching_tests(str(self.root), "tools/agent/lonely.py"), [])   # only helper.py

    def test_a_script_runs_only_the_test_files_that_name_it(self) -> None:
        code, out, err = self.hook(self.write("tools/agent/many.py", "x = 1\n"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.files_run(), ["test_lists.py", "test_many_a.py"])
        self.assertIn("ran the 2 test file(s) that name many.py", err)
        self.assertIn("test_lists.py", json.loads(out)["hookSpecificOutput"]["additionalContext"])

    def test_a_script_no_test_names_runs_the_whole_unit_job_and_says_so(self) -> None:
        code, _out, err = self.hook(self.write("tools/agent/lonely.py", "x = 1\n"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.ran, [self.after.UNIT_ARGV])
        self.assertIn("no test file names lonely.py; ran the whole unit job instead", err)

    def test_an_edited_test_file_runs_itself(self) -> None:
        code, _out, err = self.hook(self.root / TESTS / "test_one.py")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.files_run(), ["test_one.py"])

    def test_a_failing_test_file_blocks_with_its_output(self) -> None:
        self.codes["test_one.py"] = 1
        code, _out, err = self.hook(self.write("tools/agent/one.py", "x = 1\n"))
        self.assertEqual(code, 2)
        self.assertIn("--- unit tools/audit/tests/test_one.py FAILED", err)
        self.assertIn("boom", err)

    def test_an_unreadable_test_file_stops_the_hook_with_a_reason(self) -> None:
        (self.root / TESTS / "test_bad.py").write_bytes(b"\xff\xfe")
        code, _out, err = self.hook(self.write("tools/agent/one.py", "x = 1\n"))
        self.assertEqual(code, 2)
        self.assertIn("Quick checks not run after editing one.py: cannot read tools/audit/tests/test_bad.py", err)

    def test_a_checkout_with_no_test_folder_says_so_and_does_not_block(self) -> None:
        for rel in self.FILES:
            if rel.startswith(TESTS):
                (self.root / rel).unlink()
        (self.root / TESTS).rmdir()
        code, _out, err = self.hook(self.write("tools/agent/one.py", "x = 1\n"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.ran, [])
        self.assertIn("no tests run for one.py", err)

    def test_a_file_that_is_neither_python_nor_watched_runs_nothing(self) -> None:
        self.assertEqual(self.hook(self.write("docs/a.md", "text\n")), (0, "", ""))
        self.assertEqual(self.ran, [])

    def test_a_watched_data_file_runs_the_checks(self) -> None:
        self.after.WATCHED = re.compile(r"(^|/)data/[^/]+\.csv$")
        self.after.CHECKS = [("data", ["python3", "tools/check_data.py"])]
        code, _out, err = self.hook(self.write("data/a.csv", "a,b\n"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.ran, [["python3", "tools/check_data.py"]])

    def test_every_check_is_a_job_of_check_sh(self) -> None:
        after = load(ROOT / ".claude/hooks/check_after_edit.py", "claude_check_after_edit_jobs")
        if not after.CHECKS:
            return
        text = (ROOT / "tools/check.sh").read_text(encoding="utf-8")
        for name, _argv in after.CHECKS:
            with self.subTest(check=name):
                self.assertRegex(text, rf"(?m)^\s*run\s+{re.escape(name)}\b")


class Budget(Case):
    def test_a_check_past_the_budget_is_not_run_not_failed_and_said_plainly(self) -> None:
        self.slow.add("test_one.py")
        code, out, err = self.hook(self.write("tools/agent/one.py", "x = 1\n"))
        self.assertEqual(code, 0, err)
        line = ("check_after_edit: unit tools/audit/tests/test_one.py: not run in the edit hook "
                "(over the 20 s budget; check.sh runs it)")
        self.assertIn(line, err.splitlines())
        self.assertIn(line, json.loads(out)["hookSpecificOutput"]["additionalContext"])

    def test_a_budget_used_up_names_each_check_left(self) -> None:
        self.after.BUDGET = self.after.MIN_LEFT - 1
        code, _out, err = self.hook(self.write("tools/agent/many.py", "x = 1\n"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.ran, [])
        self.assertEqual(sum("not run in the edit hook" in line for line in err.splitlines()), 2)

    def test_a_failure_still_fails_beside_a_check_past_the_budget(self) -> None:
        self.codes["test_lists.py"] = 1
        self.slow.add("test_many_a.py")
        code, _out, err = self.hook(self.write("tools/agent/many.py", "x = 1\n"))
        self.assertEqual(code, 2)
        self.assertIn("test_lists.py FAILED", err)
        self.assertIn("test_many_a.py: not run in the edit hook", err)


class Ruff(Case):
    def test_a_finding_blocks_with_ruffs_output(self) -> None:
        code, _out, err = self.hook(self.write("tools/agent/one.py", "import os\n"))
        self.assertEqual(code, 2)
        self.assertIn("--- ruff FAILED (1 pyflakes finding(s)", err)
        self.assertIn("one.py:1:8: F401", err)

    def test_ruff_that_cannot_run_says_so_on_one_line_and_does_not_block(self) -> None:
        code, _out, err = self.hook(self.write("tools/agent/lonely.py", "SETUP = 1\n"))
        self.assertEqual(code, 0, err)
        self.assertIn("check_after_edit: ruff not run on lonely.py: ruff 0.0 is not the pinned 0.1", err)

    def test_a_ruff_error_blocks(self) -> None:
        code, _out, err = self.hook(self.write("tools/agent/one.py", "BROKEN = 1\n"))
        self.assertEqual(code, 2)
        self.assertIn("ruff printed something unreadable", err)

    def test_a_checkout_without_the_check_script_says_so_and_does_not_block(self) -> None:
        (self.root / "tools/audit/check_ruff.py").unlink()
        code, _out, err = self.hook(self.write("tools/agent/one.py", "import os\n"))
        self.assertEqual(code, 0, err)
        self.assertIn("has no tools/audit/check_ruff.py", err)

    def test_a_broken_check_script_blocks(self) -> None:
        self.write("tools/audit/check_ruff.py", "def broken(:\n")
        code, _out, err = self.hook(self.write("tools/agent/one.py", "x = 1\n"))
        self.assertEqual(code, 2)
        self.assertIn("tools/audit/check_ruff.py did not load", err)

    def test_a_path_through_a_symlink_is_still_checked(self) -> None:
        self.write("tools/agent/one.py", "import os\n")
        with tempfile.TemporaryDirectory() as d:
            link = Path(d) / "link"
            link.symlink_to(self.root)
            code, _out, err = self.hook(link / "tools/agent/one.py")
        self.assertEqual(code, 2, err)
        self.assertIn("F401", err)

    def test_files_outside_a_checkout_or_ignored_are_not_checked(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            outside = Path(d) / "bad.py"
            outside.write_text("import os\n", encoding="utf-8")
            self.assertEqual(self.hook(outside), (0, "", ""))
        self.assertEqual(self.hook(self.write("ignored/bad.py", "import os\n")), (0, "", ""))
        self.assertEqual(self.ran, [])


if __name__ == "__main__":
    unittest.main()
