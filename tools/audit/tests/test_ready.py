"""make ready (tools/agent/ready.py): commit by name, merge main only when needed, gates, push, PR.

Each test builds a bare origin, a main checkout and an agent worktree under its .claude/worktrees/ in a temp folder,
with a fake gh first on PATH (e5_helpers), so nothing reaches GitHub; pushes go to the temp origin.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e5_helpers import (ROOT, gh_calls, gh_state, git_env, install_fake_gh, load, make_repos,  # noqa: E402
                        push_to_main, sh, write)

R = load(ROOT / "tools/agent/ready.py", "tmpl_ready_test")


class ReadyCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.env = mock.patch.dict(os.environ, {**git_env(), "CLAUDE_CODE_BRIDGE_SESSION_ID": "session_new2"})
        self.env.start()
        os.environ.pop("READY_ATTRIBUTION", None)
        self.origin, self.main, self.tree = make_repos(self.tmp)
        self.gh = install_fake_gh(self.tmp)
        self.lines: list[str] = []
        self.events: list[tuple[str, str, dict[str, object]]] = []
        self.tools = R.Tools(regenerate=(), checks=(), log_dir=self.tmp / "logs", say=self.lines.append,
                             event=lambda kind, text, **f: self.events.append((kind, text, f)))

    def tearDown(self) -> None:
        self.env.stop()
        self._tmp.cleanup()

    def ship(self, files: str, **kw: object) -> object:
        req = R.Request(tuple(files.split()), str(kw.pop("msg", "feat: change")), body=str(kw.pop("body", "Body.")),
                        **kw)  # type: ignore[arg-type]
        return R.ready(self.tree, req, self.tools)

    def last_files(self, ref: str = "HEAD") -> list[str]:
        return sh("git", "show", "--no-renames", "--name-status", "--format=", ref, cwd=self.tree).splitlines()

    def test_commits_only_named_files_pushes_and_opens_a_draft(self) -> None:
        write(self.tree / "a.txt", "a2\n")
        write(self.tree / "other.txt", "not named\n")
        shipped = self.ship("a.txt")
        self.assertEqual(self.last_files(), ["M\ta.txt"])
        self.assertIn("other.txt", sh("git", "status", "--porcelain", cwd=self.tree))
        self.assertEqual(sh("git", "rev-parse", "agent/claude/topic", cwd=self.origin), shipped.head)
        msg = sh("git", "log", "-1", "--format=%B", cwd=self.tree)
        self.assertIn("Claude-Session: x/session_new2", msg)
        state = gh_state(self.gh)
        self.assertTrue(state["pr"]["isDraft"])
        self.assertTrue(shipped.draft)
        self.assertIn(R.DRAFT_NOTE, state["bodies"][0])
        self.assertTrue(state["bodies"][0].rstrip().endswith("x/session_new2"))
        self.assertEqual(state["pr"]["title"], "feat: change")
        self.assertFalse(any(c[:2] == ["pr", "merge"] for c in gh_calls(self.gh)))

    def test_no_merge_when_main_changed_only_other_files(self) -> None:
        push_to_main(self.main, "other.txt", "main\n")
        write(self.tree / "a.txt", "a2\n")
        self.ship("a.txt")
        self.assertEqual(len(sh("git", "log", "-1", "--format=%P", cwd=self.tree).split()), 1)
        self.assertIn("main has no change to a file this branch touches; no merge", self.lines)

    def test_merges_main_locally_when_main_changed_a_touched_file(self) -> None:
        push_to_main(self.main, "shared.txt", "one\nmain line\n")
        write(self.tree / "shared.txt", "branch line\none\n")
        self.ship("shared.txt")
        self.assertEqual(len(sh("git", "log", "-1", "--format=%P", cwd=self.tree).split()), 2)
        self.assertEqual((self.tree / "shared.txt").read_text(), "branch line\none\nmain line\n")

    def test_a_conflict_aborts_the_merge(self) -> None:
        push_to_main(self.main, "shared.txt", "main\n")
        write(self.tree / "shared.txt", "branch\n")
        with self.assertRaisesRegex(R.ReadyError, "conflicts in: shared.txt"):
            self.ship("shared.txt")
        self.assertEqual(sh("git", "status", "--porcelain", cwd=self.tree), "")
        self.assertEqual(gh_state(self.gh).get("pr"), None)

    def test_stages_the_old_side_of_a_move(self) -> None:
        (self.tree / "a.txt").rename(self.tree / "b.txt")       # a plain mv: the index still has a.txt
        self.ship("a.txt b.txt")
        self.assertEqual(sorted(self.last_files()), ["A\tb.txt", "D\ta.txt"])

    def test_stages_a_git_mv(self) -> None:
        sh("git", "mv", "a.txt", "c.txt", cwd=self.tree)
        self.ship("a.txt c.txt")
        self.assertEqual(sorted(self.last_files()), ["A\tc.txt", "D\ta.txt"])

    def test_refuses_staged_files_not_named(self) -> None:
        write(self.tree / "other.txt", "y\n")
        sh("git", "add", "other.txt", cwd=self.tree)
        write(self.tree / "a.txt", "a2\n")
        with self.assertRaisesRegex(R.ReadyError, "already staged but not in FILES: other.txt"):
            self.ship("a.txt")

    def test_refuses_private_files_and_directories(self) -> None:
        write(self.tree / ".env.local", "SECRET=1\n")
        write(self.tree / "dir" / "f.txt", "f\n")
        with self.assertRaisesRegex(R.ReadyError, r"\.env\.local is a private file"):
            self.ship(".env.local")
        with self.assertRaisesRegex(R.ReadyError, "a directory"):
            self.ship("dir")

    def test_refuses_the_main_checkout_and_other_branches(self) -> None:
        with self.assertRaisesRegex(R.ReadyError, "main checkout"):
            R.ready(self.main, R.Request(("a.txt",), "m", body="b"), self.tools)
        sh("git", "checkout", "-q", "-b", "feature", cwd=self.tree)
        with self.assertRaisesRegex(R.ReadyError, "not agent/<agent>/<topic>"):
            self.ship("a.txt")

    def test_branch_renames_an_isolation_branch(self) -> None:
        sh("git", "branch", "-m", "worktree-agent-abc123", cwd=self.tree)
        write(self.tree / "a.txt", "a2\n")
        self.ship("a.txt", branch="agent/claude/renamed")
        self.assertEqual(sh("git", "branch", "--show-current", cwd=self.tree), "agent/claude/renamed")
        self.assertTrue(sh("git", "rev-parse", "agent/claude/renamed", cwd=self.origin))

    def test_rerun_after_a_failed_gate_skips_committed_files(self) -> None:
        failing = R.Step("broken", (sys.executable, "-c", "import sys; sys.exit(3)"), "a.txt")
        self.tools.checks = (failing,)
        write(self.tree / "a.txt", "a2\n")
        with self.assertRaisesRegex(R.ReadyError, "broken failed"):
            self.ship("a.txt")
        self.assertRaises(Exception, sh, "git", "rev-parse", "agent/claude/topic", cwd=self.origin)
        self.tools.checks = ()
        self.ship("a.txt")
        self.assertEqual(len(sh("git", "log", "--format=%H", "origin/main..HEAD", cwd=self.tree).split()), 1)

    def test_missing_gate_scripts_are_skipped_with_a_line(self) -> None:
        self.tools.checks = R.CHECKS
        write(self.tree / "a.txt", "a2\n")
        self.ship("a.txt")
        self.assertIn("make static: skipped, tools/check.sh is not in this repo yet", self.lines)

    def test_an_open_pr_gets_its_body_replaced(self) -> None:
        install_fake_gh(self.tmp, {"pr": {"number": 9, "url": "https://example.invalid/pull/9", "state": "OPEN",
                                          "headRefName": "agent/claude/topic", "isDraft": True}})
        write(self.tree / "a.txt", "a2\n")
        shipped = self.ship("a.txt", body="New body.")
        self.assertEqual(shipped.pr, 9)
        self.assertTrue(shipped.body_updated)
        self.assertIn("New body.", gh_state(self.gh)["edits"][0])

    def test_remote_needs_a_remote_target(self) -> None:
        write(self.tree / "a.txt", "a2\n")
        with self.assertRaisesRegex(R.ReadyError, "remote:` target"):
            self.ship("a.txt", remote=True)

    def test_remote_run_must_end_all_passed_and_opens_ready(self) -> None:
        write(self.tree / "Makefile", "remote:\n\t@echo hi\n")
        write(self.tree / "a.txt", "a2\n")

        def remote(repo: Path, log: Path) -> int:
            log.write_text("--- x\nALL PASSED\n")
            return 0

        self.tools.remote = remote
        shipped = self.ship("a.txt Makefile", remote=True)
        self.assertFalse(shipped.draft)
        self.assertIsNotNone(shipped.log)
        ((kind, _, fields),) = self.events
        self.assertEqual((kind, fields["exit"]), ("remote", 0))
        self.assertTrue(str(fields["branch"]).startswith("agent/"))

    def test_a_failed_remote_run_names_its_failed_jobs_and_log(self) -> None:
        write(self.tree / "Makefile", "remote:\n\t@echo hi\n")
        write(self.tree / "a.txt", "a2\n")

        def remote(repo: Path, log: Path) -> int:
            log.write_text("--- unit-tests\nboom\nFAILED: unit-tests ruff\n")
            return 1

        self.tools.remote = remote
        with self.assertRaises(R.ReadyError) as got:
            self.ship("a.txt Makefile", remote=True)
        last = str(got.exception).splitlines()[-1]
        self.assertRegex(last, r"failed: unit-tests ruff; log: .*\.log$")
        self.assertIsNone(gh_state(self.gh).get("pr"))

    def test_extra_stage_unset_is_skipped_with_a_line(self) -> None:
        write(self.tree / "a.txt", "a2\n")
        self.ship("a.txt")
        self.assertIn("extra stage: skipped, READY_EXTRA is not set in the Makefile", self.lines)

    def test_extra_stage_runs_before_the_push_and_shows_its_last_line(self) -> None:
        self.tools.extra = "echo one; echo 'two passed'"
        write(self.tree / "a.txt", "a2\n")
        self.ship("a.txt")
        self.assertIn("extra stage: passed: two passed", self.lines)

    def test_a_failed_extra_stage_stops_before_the_push_with_its_output(self) -> None:
        self.tools.extra = "echo 'data test FAILED'; exit 3"
        write(self.tree / "a.txt", "a2\n")
        with self.assertRaisesRegex(R.ReadyError, r"extra stage failed \(3\)(.|\n)*data test FAILED"):
            self.ship("a.txt")
        self.assertRaises(Exception, sh, "git", "rev-parse", "agent/claude/topic", cwd=self.origin)

    def test_an_extra_stage_past_its_timeout_fails(self) -> None:
        self.tools.extra, self.tools.extra_timeout = "echo started; sleep 30", 0.5
        write(self.tree / "a.txt", "a2\n")
        began = time.monotonic()
        with self.assertRaisesRegex(R.ReadyError, "extra stage timed out after 0.5 s(.|\\n)*started"):
            self.ship("a.txt")
        self.assertLess(time.monotonic() - began, 20)
        self.assertRaises(Exception, sh, "git", "rev-parse", "agent/claude/topic", cwd=self.origin)

    def test_extra_stage_does_not_wait_for_a_background_child(self) -> None:
        began = time.monotonic()
        R.run_extra(self.tree, "sleep 20 & echo hi", 10, self.lines.append)
        self.assertLess(time.monotonic() - began, 8)
        self.assertEqual(self.lines[-1], "extra stage: passed: hi")

    def test_a_timed_out_extra_stage_ends_though_a_daemon_holds_its_output(self) -> None:
        daemon = f"{sys.executable} -c 'import os, time; os.setsid(); time.sleep(20)' &"
        began = time.monotonic()
        with self.assertRaisesRegex(R.ReadyError, "timed out after 0.5 s(.|\\n)*started"):
            R.run_extra(self.tree, f"{daemon} echo started; sleep 20", 0.5, self.lines.append)
        self.assertLess(time.monotonic() - began, 8)

    def test_a_refused_group_kill_still_ends_the_stage(self) -> None:
        with mock.patch.object(R.os, "killpg", side_effect=PermissionError("not allowed")), \
                self.assertRaisesRegex(R.ReadyError, "timed out after 0.5 s"):
            R.run_extra(self.tree, "sleep 20", 0.5, self.lines.append)

    def test_make_passes_ready_extra(self) -> None:
        out = subprocess.run(["make", "-n", "ready", "FILES=a", "MSG=x", "READY_EXTRA=echo 'hi'"], cwd=ROOT,
                             capture_output=True, text=True)
        self.assertIn("--extra 'echo '\"'\"'hi'\"'\"''", out.stdout)

    def test_gh_allowlist(self) -> None:
        with self.assertRaisesRegex(R.ReadyError, "does not run gh pr merge"):
            self.tools.gh(self.tree, ["pr", "merge", "7"])

    def test_missing_attribution_stops(self) -> None:
        (self.main / ".claude" / "ready-attribution.json").unlink()
        with self.assertRaisesRegex(R.ReadyError, "no attribution lines"):
            self.ship("a.txt")


if __name__ == "__main__":
    unittest.main()
