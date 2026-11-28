"""changed_kind.py: the docs-only rule, the verdict from stdin and from a scratch git checkout, and usage errors."""
from __future__ import annotations

import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("tmpl_changed_kind_test", ROOT / "tools/ci/changed_kind.py")
assert spec and spec.loader
K = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = K     # dataclasses look the module up by name
spec.loader.exec_module(K)


def sh(*args: str, cwd: Path) -> None:
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


class RuleTest(unittest.TestCase):
    def test_docs_paths(self) -> None:
        for path in ("AGENTS.md", "README.md", "wiki/home.md", "wiki/status/now/x.md", "docs/a/b.md",
                     ".claude/skills/coordinate/SKILL.md", ".claude/agents/finding-verifier.md", "./wiki/x.md"):
            self.assertTrue(K.is_docs(path), path)

    def test_full_paths(self) -> None:
        for path in ("CLAUDE.md", "tools/AGENTS.md", "wiki/CLAUDE.md", ".claude/commands/done.md",
                     ".claude/hooks/x.md", "tools/x.md", "wiki/x.py", "Makefile", "", '"wiki/\\303.md"',
                     "wiki/../tools/x.md", "wiki//x.md"):
            self.assertFalse(K.is_docs(path), path)

    def test_classify(self) -> None:
        self.assertEqual(K.classify(["wiki/a.md", "AGENTS.md"]).kind, "docs")
        self.assertEqual(K.classify([]), K.Verdict("full", "no changed files listed"))
        v = K.classify(["wiki/a.md", "a.py", "b.py", "c.py", "d.py"])
        self.assertEqual(v.line, "full: not docs: a.py, b.py, c.py and 1 more")


class MainTest(unittest.TestCase):
    def main(self, argv: list[str], stdin: str = "") -> tuple[int, str]:
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(stdin)), redirect_stdout(out):
            code = K.main(argv)
        return code, out.getvalue().strip()

    def test_stdin_lines_and_nul(self) -> None:
        self.assertEqual(self.main([], "wiki/a.md\nAGENTS.md\n"), (0, "docs"))
        self.assertEqual(self.main(["-z"], "wiki/a b.md\0tools/x.py\0"), (0, "full"))
        self.assertEqual(self.main(["-z", "--why"], "wiki/a.md\0"), (0, "docs: 1 Markdown doc file(s) only"))
        self.assertEqual(self.main([], ""), (0, "full"))

    def test_usage_errors(self) -> None:
        for argv in (["--base", "main"], ["--git", "-z"], ["--git", "--why"], ["--git", "--base", "-x"],
                     ["--git", "--base", " "]):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
                K.main(argv)
            self.assertEqual(cm.exception.code, 2)


class GitTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        sh("git", "init", "-q", "-b", "main", cwd=self.root)
        sh("git", "config", "user.email", "t@example.invalid", cwd=self.root)
        sh("git", "config", "user.name", "t", cwd=self.root)
        (self.root / "a.py").write_text("x = 1\n")
        sh("git", "add", "a.py", cwd=self.root)
        sh("git", "commit", "-q", "-m", "base", cwd=self.root)
        sh("git", "checkout", "-q", "-b", "lane", cwd=self.root)

    def test_branch_with_docs_commit_and_untracked_doc(self) -> None:
        (self.root / "wiki").mkdir()
        (self.root / "wiki/a.md").write_text("a\n")
        sh("git", "add", "wiki/a.md", cwd=self.root)
        sh("git", "commit", "-q", "-m", "doc", cwd=self.root)
        (self.root / "wiki/b.md").write_text("b\n")
        self.assertEqual(K.checkout_verdict(self.root, "main"), K.Verdict("docs", "2 Markdown doc file(s) only"))

    def test_unstaged_code_change_is_full(self) -> None:
        (self.root / "a.py").write_text("x = 2\n")
        self.assertEqual(K.checkout_verdict(self.root, "main").line, "full: not docs: a.py")

    def test_staged_code_change_is_full(self) -> None:
        (self.root / "b.py").write_text("y = 1\n")
        sh("git", "add", "b.py", cwd=self.root)
        self.assertEqual(K.checkout_verdict(self.root, "main").kind, "full")

    def test_no_merge_base_is_unknown(self) -> None:
        v = K.checkout_verdict(self.root, "no-such-branch")
        self.assertEqual(v.kind, "unknown")
        self.assertIn("no-such-branch", v.why)


if __name__ == "__main__":
    unittest.main()
