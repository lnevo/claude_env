"""tools/ci/job_summary.py and check.sh's CI view: in GitHub Actions the outer check.sh folds each job's log in a
::group:: between stop-commands lines, appends a table of its jobs to the step summary and annotates each failed job;
anywhere else, and in a check.sh nested inside it (CHECK_SH_CI), it prints what it printed before."""
from __future__ import annotations

import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools" / "ci"))
import job_summary  # noqa: E402

# its folder is on sys.path under discover
import test_check_sh  # noqa: E402

CI_VARS = ("CI", "FULL", "CHECK_ONLY", "GITHUB_ACTIONS", "GITHUB_STEP_SUMMARY", "CHECK_SH_CI")
JOBS = [("one", "passed", "ok\n", "4"),
        ("gone", "failed", "checking things\nFAILED: 2 rows differ\nrow 3\n", "7"),
        ("local", "skipped", "", ""),
        ("bad|name", "failed", "line a\nline b\n", "0")]


class HelperTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.summary = self.dir / "summary.md"

    def folder(self, jobs: list[tuple[str, str, str, str]]) -> None:
        for n, (_, _, log, _) in enumerate(jobs, 1):
            (self.dir / f"{n}.log").write_text(log, encoding="utf-8")
        (self.dir / "results.tsv").write_text("".join(f"{a}\t{b}\t{d}\n" for a, b, _, d in jobs), encoding="utf-8")

    def run_main(self, summary: str | None) -> tuple[int, str, str]:
        env = {k: v for k, v in os.environ.items() if k not in CI_VARS}
        if summary is not None:
            env["GITHUB_STEP_SUMMARY"] = summary
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            rc = job_summary.main([str(self.dir), "--wall", "125"])
        return rc, out.getvalue(), err.getvalue()

    def test_failed_jobs_get_an_annotation_and_rows_ahead_of_the_rest(self) -> None:
        self.folder(JOBS)
        rc, out, err = self.run_main(str(self.summary))
        self.assertEqual((0, ""), (rc, err))
        self.assertEqual(["::error title=check.sh job gone failed::FAILED: 2 rows differ",
                          "::error title=check.sh job bad|name failed::line a%0Aline b"], out.splitlines())
        md = self.summary.read_text(encoding="utf-8")
        rows = [line for line in md.splitlines() if line.startswith("| ") and not line.startswith("| Job")]
        self.assertEqual(["| gone | **failed** | 7 |", "| bad\\|name | **failed** | 0 |", "| one | passed | 4 |",
                          "| local | skipped |  |"], rows)
        self.assertIn("4 jobs: 2 failed, 1 passed, 1 skipped; 11 s of job time; wall time 125 s (2:05).", md)

    def test_the_summary_is_appended(self) -> None:
        self.folder(JOBS[:1])
        self.summary.write_text("earlier step\n", encoding="utf-8")
        self.run_main(str(self.summary))
        self.assertTrue(self.summary.read_text(encoding="utf-8").startswith("earlier step\n### check.sh: 0 failed"))

    def test_workflow_command_characters_are_escaped(self) -> None:
        job = job_summary.Job("a::b, c%", "failed", 1, "Error 100% done\r\nError ::stop:: here\n")
        self.assertEqual("::error title=check.sh job a%3A%3Ab%2C c%25 failed::Error 100%25 done%0AError ::stop:: here",
                         job_summary.annotation(job))
        self.assertEqual("x%0Dy%0Az%25", job_summary.escape_data("x\ry\nz%"))

    def test_counts_of_none_and_words_in_names_are_not_the_reason(self) -> None:
        log = "checked 12 files, 0 errors\nerror_count read\nRan 3 tests, failures=0\nFAILED: 2 rows differ\n"
        self.assertEqual(["FAILED: 2 rows differ"], job_summary.failure_lines(log))
        self.assertEqual(["3 errors, 0 failed"], job_summary.failure_lines("ok\n3 errors, 0 failed\n"))
        self.assertEqual(job_summary.MAX_CHARS, len(job_summary.failure_lines("Error " + "y" * 400)[0]))
        self.assertEqual("::error title=check.sh job x failed::(no output)",
                         job_summary.annotation(job_summary.Job("x", "failed", 1, "")))

    def test_no_step_summary_means_no_output(self) -> None:
        self.folder(JOBS)
        self.assertEqual((0, "", ""), self.run_main(None))
        self.assertEqual((0, "", ""), self.run_main(""))

    def test_an_unwritable_summary_is_said_and_the_annotations_still_print(self) -> None:
        self.folder(JOBS)
        rc, out, err = self.run_main(str(self.dir / "no-such-dir" / "summary.md"))
        self.assertEqual(0, rc)
        self.assertIn("cannot write the step summary", err)
        self.assertEqual(2, out.count("::error title="))

    def test_unusable_results_exit_2_with_the_reason(self) -> None:
        self.folder(JOBS[:1])
        (self.dir / "results.tsv").write_text("one\tmaybe\t3\n", encoding="utf-8")
        rc, out, err = self.run_main(str(self.summary))
        self.assertEqual((2, ""), (rc, out))
        self.assertIn("line 1 is not", err)
        (self.dir / "results.tsv").unlink()
        self.assertEqual(2, self.run_main(str(self.summary))[0])
        self.assertFalse(self.summary.exists())


FOLD = re.compile(r"(?m)^::group::(.+) \(\d+s, (passed|failed)\)\n--- \1\n::stop-commands::(\w+)\n")


class CheckShCiTest(unittest.TestCase):
    """The real check.sh in test_check_sh's scratch repo of stub checks, with this checkout's job_summary.py."""
    root: Path      # set by test_check_sh's setUp: the scratch repo
    setUp = test_check_sh.CheckShTest.setUp

    def check_ci(self, **env: str) -> tuple[subprocess.CompletedProcess[str], Path]:
        (self.root / "tools/ci/job_summary.py").write_text((ROOT / "tools/ci/job_summary.py").read_text())
        summary = self.root / "summary.md"
        base = {k: v for k, v in os.environ.items() if k not in CI_VARS}
        ci = {"CI": "true", "GITHUB_ACTIONS": "true", "GITHUB_STEP_SUMMARY": str(summary)}
        done = subprocess.run(["bash", str(self.root / "tools/check.sh")], capture_output=True, text=True,
                              env={**base, **ci, **env}, timeout=120)
        return done, summary

    def test_in_ci_each_job_is_folded_and_stopped_and_a_failure_annotated(self) -> None:
        done, summary = self.check_ci(STUB_FAIL="check_tracked_policy.py")
        out = done.stdout
        self.assertEqual(1, done.returncode, out + done.stderr)
        folds = FOLD.findall(out)
        self.assertEqual(["agent-docs", "tracked-policy", "process-budget"], [f[0] for f in folds][:3])
        self.assertEqual("failed", folds[1][1])
        tokens = {f[2] for f in folds}
        self.assertEqual(1, len(tokens), out)
        token = tokens.pop()
        self.assertGreaterEqual(len(token), 16)
        self.assertEqual(len(folds), out.count(f"\n::{token}::\n::endgroup::\n"))
        notes = [line for line in out.splitlines() if line.startswith("::error ")]
        self.assertEqual(["::error title=check.sh job tracked-policy failed::(no output)"], notes)
        self.assertEqual("FAILED: tracked-policy", out.splitlines()[-1])
        md = summary.read_text(encoding="utf-8")
        self.assertRegex(md, r"\| tracked-policy \| \*\*failed\*\* \| \d+ \|")
        self.assertIn("| hooks-path | skipped |  |", md)

    def test_a_job_line_that_looks_like_a_command_stays_inside_the_stop(self) -> None:
        raw = "::endgroup::\n::error::x\nno newline at the end"
        (self.root / "tools/audit/check_agent_docs.py").write_text(f"import sys\nsys.stdout.write({raw!r})\n")
        done, _ = self.check_ci()
        self.assertRegex(done.stdout, r"(?m)^::stop-commands::(\w+)\n" + re.escape(raw) + r"\n::\1::\n::endgroup::\n")
        self.assertNotEqual(FOLD.findall(done.stdout)[0][2], FOLD.findall(self.check_ci()[0].stdout)[0][2])

    def test_outside_ci_and_in_a_nested_run_there_is_no_ci_output(self) -> None:
        for env in ({"GITHUB_ACTIONS": ""}, {"CHECK_SH_CI": "1"}):
            with self.subTest(env=env):
                done, summary = self.check_ci(**env)
                self.assertEqual(0, done.returncode, done.stdout + done.stderr)
                self.assertNotIn("::", done.stdout)
                self.assertFalse(summary.exists())
                self.assertIn("--- agent-docs\n--- tracked-policy\n", done.stdout)

    def test_a_summary_it_cannot_write_does_not_change_the_verdict(self) -> None:
        done, _ = self.check_ci(GITHUB_STEP_SUMMARY=str(self.root / "no/dir/s.md"))
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertIn("cannot write the step summary", done.stderr)
        self.assertEqual("ALL PASSED", done.stdout.splitlines()[-1])


if __name__ == "__main__":
    unittest.main()
