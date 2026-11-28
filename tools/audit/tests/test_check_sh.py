"""tools/check.sh: the run helper, the end line, CHECK_ONLY groups, the docs-only path, FULL=1 and CI's skips.

Runs the real script in a scratch repo whose checks are stubs, so each case sets which stub fails and what
changed_kind.py says."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
STUB = """import os, sys
name = os.path.basename(sys.argv[0])
sys.exit(1 if name in os.environ.get("STUB_FAIL", "").split() else 0)
"""
VERDICT_STUB = """import os
print(os.environ.get("STUB_VERDICT", "full: stub"))
"""
STUBS = ("tools/audit/check_agent_docs.py", "tools/audit/check_tracked_policy.py", "tools/agent/status.py",
         "tools/audit/check_mypy.py", "tools/audit/check_habits.py", "tools/audit/check_py_sizes.py",
         "tools/audit/check_ruff.py", "tools/audit/check_process_budget.py")


class CheckShTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "tools/ci").mkdir(parents=True)
        (self.root / "tools/agent").mkdir(parents=True)
        (self.root / "tools/audit/tests").mkdir(parents=True)
        shutil.copy(ROOT / "tools/check.sh", self.root / "tools/check.sh")
        for rel in STUBS:
            (self.root / rel).write_text(STUB)
        (self.root / "tools/ci/changed_kind.py").write_text(VERDICT_STUB)
        (self.root / "tools/audit/tests/test_stub.py").write_text(
            "import os, unittest\n\nclass T(unittest.TestCase):\n    def test(self):\n"
            "        self.assertNotIn('unit', os.environ.get('STUB_FAIL', ''))\n")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "core.hooksPath", ".githooks"], check=True)

    def check(self, **env: str) -> tuple[int, str]:
        base = {k: v for k, v in os.environ.items() if k not in ("CI", "FULL", "CHECK_ONLY")}
        done = subprocess.run(["bash", str(self.root / "tools/check.sh")], capture_output=True, text=True,
                              env={**base, **env}, timeout=120)
        return done.returncode, done.stderr + done.stdout   # stdout last: its end line is checked

    def test_full_run_passes_with_every_job(self) -> None:
        code, out = self.check()
        self.assertEqual(code, 0, out)
        for name in ("agent-docs", "tracked-policy", "status", "hooks-path", "unit-tests"):
            self.assertIn(f"--- {name}\n", out)
        self.assertTrue(out.rstrip().endswith("ALL PASSED"), out)

    def test_a_failure_is_listed_and_the_rest_still_run(self) -> None:
        code, out = self.check(STUB_FAIL="check_tracked_policy.py unit")
        self.assertEqual(code, 1)
        self.assertIn("--- status", out)
        self.assertIn("FAILED: tracked-policy unit-tests", out)
        self.assertNotIn("ALL PASSED", out)

    def test_docs_only_change_runs_the_docs_group_and_never_all_passed(self) -> None:
        code, out = self.check(STUB_VERDICT="docs: 2 Markdown doc file(s) only")
        self.assertEqual(code, 0, out)
        self.assertIn("Docs-only change", out)
        self.assertIn("--- agent-docs", out)
        self.assertNotIn("--- unit-tests", out)
        self.assertNotIn("ALL PASSED", out)
        self.assertIn("DOCS CHECKS PASSED", out)

    def test_full_1_runs_everything_on_a_docs_change(self) -> None:
        code, out = self.check(STUB_VERDICT="docs: x", FULL="1")
        self.assertEqual(code, 0, out)
        self.assertIn("--- unit-tests", out)
        self.assertTrue(out.rstrip().endswith("ALL PASSED"))

    def test_unknown_verdict_runs_everything_and_says_why(self) -> None:
        code, out = self.check(STUB_VERDICT="unknown: no merge base")
        self.assertEqual(code, 0, out)
        self.assertIn("cannot tell what changed, no merge base", out)
        self.assertIn("--- unit-tests", out)

    def test_ci_skips_local_only_steps_and_says_so(self) -> None:
        subprocess.run(["git", "-C", str(self.root), "config", "--unset", "core.hooksPath"], check=True)
        code, out = self.check(CI="true", STUB_VERDICT="docs: x")
        self.assertEqual(code, 0, out)
        self.assertIn("--- hooks-path: skipped (CI is set; local-only check)", out)
        self.assertIn("--- unit-tests", out)       # CI ignores the local docs-only rule
        self.assertTrue(out.rstrip().endswith("ALL PASSED"))

    def test_hooks_path_unset_fails_locally(self) -> None:
        subprocess.run(["git", "-C", str(self.root), "config", "--unset", "core.hooksPath"], check=True)
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("make pre-commit", out)
        self.assertIn("FAILED: hooks-path", out)

    def test_check_only_static_runs_the_static_group(self) -> None:
        code, out = self.check(CHECK_ONLY="static", STUB_VERDICT="docs: x")
        self.assertEqual(code, 0, out)
        self.assertNotIn("Docs-only change", out)
        self.assertNotIn("--- unit-tests", out)
        self.assertIn("STATIC CHECKS PASSED", out)
        self.assertNotIn("ALL PASSED", out)

    def test_check_only_unknown_group_is_a_usage_error(self) -> None:
        code, out = self.check(CHECK_ONLY="nope")
        self.assertEqual(code, 2)
        self.assertIn("CHECK_ONLY=nope: not a group", out)
        self.assertNotIn("--- ", out)


if __name__ == "__main__":
    unittest.main()
