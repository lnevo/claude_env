"""check_ruff: the pinned version, findings and ruff's own errors, named files and the files git ignores.

ruff is a fake script here: it answers --version with a set version and prints the findings the test wrote, so the
tests do not need ruff installed.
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

R = load(ROOT / "tools/audit/check_ruff.py", "check_ruff")

FAKE_RUFF = r'''
import json
here = os.path.dirname(os.path.abspath(__file__))
if args == ["--version"]:
    print("ruff " + open(os.path.join(here, "version")).read().strip()); sys.exit(0)
open(os.path.join(here, "calls.jsonl"), "a").write(json.dumps(args) + "\n")
answer = json.load(open(os.path.join(here, "answer.json")))
print(answer["out"])
sys.exit(answer["code"])
'''


class Ruff(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.bin = self.tmp_path / "bin"
        self.ruff = fake_tool(self.bin / "ruff", FAKE_RUFF)
        self.set_version("1.0")
        self.answer(0, "All checks passed!")
        patcher = mock.patch.object(R, "candidates", lambda root: [self.ruff])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo = git_repo(self.tmp_path, {"ruff.toml": RUFF_TOML, "requirements.txt": "ruff==1.0\nmypy==2.0\n",
                                             ".gitignore": "ignored.py\n", "a.py": "x = 1\n"})
        (self.repo / "ignored.py").write_text("import os\n", encoding="utf-8")

    def set_version(self, version: str) -> None:
        (self.bin / "version").write_text(version, encoding="utf-8")

    def answer(self, code: int, out: str) -> None:
        (self.bin / "answer.json").write_text(json.dumps({"code": code, "out": out}), encoding="utf-8")

    def calls(self) -> list[list[str]]:
        path = self.bin / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def check(self, *argv: str) -> tuple[int, str]:
        return run_main(R.main, list(argv), root=self.repo)

    def test_clean_passes(self) -> None:
        self.assertEqual(self.check(), (0, "check_ruff: OK, no pyflakes findings\n"))
        self.assertIn("--config", self.calls()[0])

    def test_findings_fail_with_their_count(self) -> None:
        self.answer(1, "a.py:1:8: F401 `os` imported but unused\nb.py:2:1: F821 Undefined name `y`")
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("2 pyflakes finding(s)", out)

    def test_exit_1_with_no_readable_finding_exits_2(self) -> None:
        self.answer(1, "something odd")
        self.assertEqual(self.check()[0], 2)

    def test_a_ruff_error_exits_2(self) -> None:
        self.answer(2, "ruff failed: bad config")
        self.assertEqual(self.check()[0], 2)

    def test_another_version_exits_2(self) -> None:
        self.set_version("9.9")
        code, out = self.check()
        self.assertEqual(code, 2)
        self.assertIn("is 9.9", out)
        self.assertEqual(self.calls(), [])

    def test_named_files_skip_the_ones_git_ignores(self) -> None:
        self.check(str(self.repo / "a.py"), str(self.repo / "ignored.py"))
        self.assertTrue(self.calls()[0][-1].endswith("/a.py"))
        self.assertFalse(any(arg.endswith("ignored.py") for arg in self.calls()[0]))
        self.assertEqual(self.check(str(self.repo / "ignored.py"))[0], 0)
        self.assertEqual(len(self.calls()), 1)      # nothing left to check, so ruff was not run

    def test_a_missing_file_exits_2(self) -> None:
        self.assertEqual(self.check(str(self.repo / "nope.py"))[0], 2)

    def test_pin_prints_the_pin(self) -> None:
        self.assertEqual(self.check("--pin"), (0, "ruff==1.0\n"))


class RepoPin(unittest.TestCase):
    def test_the_repo_pins_ruff_once(self) -> None:
        self.assertEqual(R.pinned_version(ROOT, "ruff").count("."), 2)


if __name__ == "__main__":
    unittest.main()
