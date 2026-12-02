"""check_process_budget: the description cap is fixed, the process-lines cap falls 10 percent each full quarter, and
no kind of process file but skills grows against the base (one in, one out)."""
from __future__ import annotations

import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("check_process_budget", ROOT / "tools/audit/check_process_budget.py")
assert _spec is not None and _spec.loader is not None
B = importlib.util.module_from_spec(_spec)
sys.modules["check_process_budget"] = B
_spec.loader.exec_module(B)

D = dt.date
START = D(2026, 11, 28)
STEP = "run {} python3 tools/audit/x.py\n"
CHECK_SH = "#!/usr/bin/env bash\nrun() {{ echo \"--- $1\"; }}\n{}echo done\n"
SETTINGS = '{{"hooks": {{"PreToolUse": [{{"matcher": "Bash", "hooks": [{{"type": "command", "command": {}}}]}}]}}}}'
AGENT = ("---\nname: a\nhooks:\n  PreToolUse:\n    - matcher: Bash\n      hooks:\n        - type: command\n"
         '          command: "$CLAUDE_PROJECT_DIR/.claude/hooks/{}"\n---\n\nBody.\n')


class CapTest(unittest.TestCase):
    def test_no_cut_before_the_first_full_quarter(self) -> None:
        self.assertEqual(B.cap_on(1000, START, START), B.Cap(1000, 0, 900, D(2027, 2, 28)))
        self.assertEqual(B.cap_on(1000, START, D(2027, 2, 27)).cap, 1000)

    def test_one_cut_per_full_quarter(self) -> None:
        self.assertEqual(B.cap_on(1000, START, D(2027, 2, 28)), B.Cap(900, 1, 810, D(2027, 5, 28)))
        self.assertEqual(B.cap_on(1000, START, D(2027, 11, 28)), B.Cap(656, 4, 590, D(2028, 2, 28)))

    def test_caps_are_whole_numbers_rounded_down(self) -> None:
        self.assertEqual(B.cap_on(12418, START, D(2027, 5, 28)).cap, 12418 * 81 // 100)

    def test_a_quarter_from_a_day_the_month_lacks_ends_on_its_last_day(self) -> None:
        start = D(2026, 11, 30)
        self.assertEqual(B.cap_on(100, start, D(2027, 2, 27)).next_cut, D(2027, 2, 28))
        self.assertEqual(B.cap_on(100, start, D(2027, 2, 28)).cuts, 1)
        self.assertEqual(B.cap_on(100, start, D(2027, 2, 28)).next_cut, D(2027, 5, 30))
        self.assertEqual(B.add_months(D(2028, 1, 31), 1), D(2028, 2, 29))
        self.assertEqual(B.add_months(D(2026, 12, 15), 3), D(2027, 3, 15))

    def test_a_start_after_today_is_an_error(self) -> None:
        with self.assertRaisesRegex(B.BudgetError, "after today"):
            B.cap_on(100, START, D(2026, 11, 27))

    def test_over_the_cap_fails_with_the_numbers_and_the_next_cut(self) -> None:
        base = B.Baseline(START, {"description-words": 1000, "process-lines": 500})
        fails, oks = B.cap_lines({"description-words": 901, "process-lines": 400}, base, D(2027, 3, 1))
        self.assertEqual(fails, [])
        self.assertEqual(oks, ["description-words: 901, 99 under the cap 1000 (fixed)",
                               "process-lines: 400, 50 under the cap 450 (500 on 2026-11-28, cut 1 time(s)); the next "
                               "cut, to 405, lands on 2027-05-28"])
        fails, _ = B.cap_lines({"description-words": 1001, "process-lines": 451}, base, D(2027, 3, 1))
        self.assertEqual(fails, ["description-words: 1001, over the cap 1000 (fixed); trim or retire to get under it",
                                 "process-lines: 451, over the cap 450 (500 on 2026-11-28, cut 1 time(s)); the next "
                                 "cut, to 405, lands on 2027-05-28; trim or retire to get under it"])


class BaselineTest(unittest.TestCase):
    def test_round_trip(self) -> None:
        base = B.Baseline(START, {"description-words": 3, "process-lines": 4})
        self.assertEqual(B.parse_baseline(json.loads(B.baseline_text(base)), "x"), base)

    def test_bad_baselines_name_the_problem(self) -> None:
        cases = [([], "exactly the keys"), ({"start": "2026-11-28"}, "exactly the keys"),
                 ({"start": "28/11/2026", "counts": {}}, "YYYY-MM-DD"),
                 ({"start": "2026-11-28", "counts": {"description-words": 1}}, "exactly description-words"),
                 ({"start": "2026-11-28", "counts": {"skill-words": 1, "process-lines": 1}}, "exactly description-words"),
                 ({"start": "2026-11-28", "counts": {"description-words": 1, "process-lines": 0}}, "above 0"),
                 ({"start": "2026-11-28", "counts": {"description-words": True, "process-lines": 2}}, "whole number")]
        for data, message in cases:
            with self.subTest(data=data), self.assertRaisesRegex(B.BudgetError, message):
                B.parse_baseline(data, "x")

    def test_a_missing_file_is_none_and_bad_json_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "b.json"
            self.assertIsNone(B.read_baseline(path))
            path.write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(B.BudgetError, "cannot read"):
                B.read_baseline(path)


class CountTest(unittest.TestCase):
    def test_totals_count_description_words_and_process_lines_without_tests(self) -> None:
        files = {".claude/skills/a/SKILL.md": "---\nname: a\ndescription: one two\n  three\n---\nbody not counted\n",
                 ".claude/agents/b.md": "---\ndescription: >\n  four\n---\n", ".claude/skills/a/ref.md": "not counted",
                 "tools/x/.claude/skills/c/SKILL.md": "---\ndescription: loads with its folder\n---\n",
                 ".claude/skills/a/page.html": "not counted at all",
                 "tools/ci/x.py": "a\nb\n", "tools/agent/y.py": "c", ".claude/hooks/z.py": "d\n\x0ce\n",
                 "tools/audit/tests/test_x.py": "t\nt\nt\n", "tools/audit/test_classes.py": "u\n",
                 "tools/other/w.py": "not process\n"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel, text in files.items():
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text(text, encoding="utf-8")
            got = B.totals(root, [*files, "tools/agent/deleted.py"])
        self.assertEqual(got, {"description-words": 4, "process-lines": 6})

    def test_a_block_description_counts_across_blank_lines_and_not_its_header(self) -> None:
        cases = {"---\ndescription: >\n  a b\n\n  c d\nname: x\n---\nbody words\n": 4,
                 "---\ndescription: |+\n  a\n\n\n  b\n---\n": 2, "---\ndescription: >2-\n  a b c\n---\n": 3,
                 "---\ndescription: >\n  a\n\nname: x\nmore: y z\n---\n": 1}
        for text, words in cases.items():
            with self.subTest(text=text):
                self.assertEqual(B.description_words(text), words)

    def test_no_frontmatter_or_no_description_counts_nothing(self) -> None:
        self.assertEqual([B.description_words(t) for t in ("description: x y\n", "---\nname: a\n---\n")], [0, 0])

    def test_line_count_matches_wc(self) -> None:
        self.assertEqual([B.line_count(t) for t in ("", "a", "a\n", "a\nb", "a\x0cb\n")], [0, 1, 1, 2, 1])

    def test_kind_files_leave_out_reference_files(self) -> None:
        got = B.kind_files([".claude/skills/a/SKILL.md", ".claude/skills/a/ref.md", ".claude/skills/a/b/SKILL.md",
                            ".claude/hooks/guard.py", ".claude/agents/a.md", "wiki/decisions/ADR-001-x.md",
                            "wiki/decisions/ADR-000-template.md", "wiki/decisions/README.md"])
        self.assertEqual(got, {"agents": {".claude/agents/a.md"},
                               "ADRs": {"wiki/decisions/ADR-001-x.md"}})

    def test_hooks_are_the_scripts_hook_commands_run(self) -> None:
        commands = B.settings_commands(SETTINGS.format('"$CLAUDE_PROJECT_DIR/.claude/hooks/guard.py"'), "x")
        commands += B.frontmatter_commands(AGENT.format("sub_guard.py") + "command: .claude/hooks/late.py\n")
        files = {".claude/hooks/guard.py", ".claude/hooks/sub_guard.py", ".claude/hooks/shell_parse.py",
                 ".claude/hooks/late.py"}
        self.assertEqual(B.hook_scripts(commands, files), {".claude/hooks/guard.py", ".claude/hooks/sub_guard.py"})
        self.assertEqual(B.hook_scripts([".claude/hooks/gone.py"], files), set())
        self.assertEqual(B.frontmatter_commands("no frontmatter\ncommand: .claude/hooks/guard.py\n"), [])

    def test_bad_settings_name_the_problem(self) -> None:
        cases = [("{", "not JSON"), ('{"hooks": []}', "hooks must be an object"),
                 ('{"hooks": {"PreToolUse": {}}}', "hooks.PreToolUse must be a list"),
                 ('{"hooks": {"PreToolUse": [{"hooks": [{"command": 1}]}]}}', "command string")]
        for text, message in cases:
            with self.subTest(text=text), self.assertRaisesRegex(B.BudgetError, message):
                B.settings_commands(text, "x")
        self.assertEqual(B.settings_commands("{}", "x"), [])

    def test_check_steps_are_the_run_lines(self) -> None:
        text = CHECK_SH.format(STEP.format("a") + "  run b-2 cmd\n" + "# run c\nrunner x\nrun\n" + STEP.format("a"))
        self.assertEqual(B.check_steps(text), {"a", "b-2"})


def kinds(**members: set[str]) -> dict[str, set[str]]:
    return {k: members.get(k, set()) for k in B.KINDS}


class OneInOneOutTest(unittest.TestCase):
    def test_a_new_member_fails_and_names_it(self) -> None:
        got = B.one_in_one_out(kinds(checks={"a", "b"}), kinds(checks={"a"}), "0123456789abcdef")
        self.assertEqual(got, ["one in, one out: checks 1 -> 2 against 0123456789ab (new: b); retire or merge one "
                               "of the same kind in this PR"])

    def test_one_in_one_out_and_falls_pass(self) -> None:
        self.assertEqual(B.one_in_one_out(kinds(agents={"n"}, hooks=set()), kinds(agents={"o"}, hooks={"h"}), "b"), [])


class RepoTest(unittest.TestCase):
    """main() on a temp git repo with no origin/main: the base is HEAD~."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "test")
        self.write(B.CHECKS_REL, CHECK_SH.format(STEP.format("a")))
        self.write(".claude/skills/a/SKILL.md", "---\ndescription: " + "w " * 10 + "\n---\n")
        self.write("tools/agent/x.py", "x = 1\n" * 10)

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def write(self, rel: str, text: str) -> None:
        (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.root / rel).write_text(text, encoding="utf-8")
        self.git("add", rel)

    def commit(self) -> None:
        self.git("commit", "-q", "-m", "c")

    def base(self) -> None:
        """Commit the files as the base, and an empty commit on it, so HEAD~ is the base."""
        self.commit()
        self.git("commit", "-q", "--allow-empty", "-m", "on the base")

    def baseline(self, words: int = 10, lines: int = 10) -> None:
        self.write(B.BASELINE_REL, B.baseline_text(B.Baseline(START, {"description-words": words, "process-lines": lines})))

    def run_main(self, *argv: str, today: dt.date = START, ci: bool = False) -> tuple[int, str]:
        """main() on the fixture repo, as on a laptop unless `ci`: GITHUB_ACTIONS comes from the test, never from the
        runner the tests run on."""
        out = io.StringIO()
        env = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTIONS"} | ({"GITHUB_ACTIONS": "true"} if ci else {})
        with contextlib.redirect_stdout(out), mock.patch.dict(os.environ, env, clear=True):
            code = B.main(list(argv), root=self.root, today=today)
        return code, out.getvalue()

    def test_update_writes_the_first_baseline_then_refuses(self) -> None:
        self.assertEqual(self.run_main()[0], 1)
        code, out = self.run_main("--update")
        self.assertEqual(code, 1)
        self.assertIn("FAIL cannot write tools/audit/process_budget.json", out)
        (self.root / "tools/audit").mkdir(parents=True)
        code, out = self.run_main("--update")
        self.assertEqual(code, 0, out)
        self.assertEqual(B.read_baseline(self.root / B.BASELINE_REL),
                         B.Baseline(START, {"description-words": 10, "process-lines": 10}))
        code, out = self.run_main("--update")
        self.assertEqual(code, 1)
        self.assertIn("refused", out)

    def test_the_rule_is_skipped_until_the_base_has_the_baseline(self) -> None:
        self.commit()
        self.baseline()
        self.write(".claude/skills/b/SKILL.md", "")
        self.write(B.CHECKS_REL, CHECK_SH.format(STEP.format("a") + STEP.format("process-budget")))
        self.commit()
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertIn("(the rule starts with it)", out)

    def test_a_new_skill_passes_within_the_description_cap_and_fails_over_it(self) -> None:
        self.baseline(words=12)
        self.base()
        self.write(".claude/skills/b/SKILL.md", "---\ndescription: two words\n---\n")
        self.write("tools/x/.claude/skills/c/SKILL.md", "---\ndescription: a folder skill is not counted\n---\n")
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertIn("description-words: 12, 0 under the cap 12 (fixed)", out)
        self.assertNotIn("skills", out.split("one in, one out:")[-1])
        self.write(".claude/skills/d/SKILL.md", "---\ndescription: one\n---\n")
        code, out = self.run_main()
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL description-words: 13, over the cap 12 (fixed)", out)

    def test_a_new_named_agent_fails_and_one_retired_with_it_passes(self) -> None:
        self.write(".claude/agents/a.md", "---\nname: a\n---\n")
        self.baseline()
        self.base()
        self.write(".claude/agents/b.md", "---\nname: b\n---\n")
        code, out = self.run_main()
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL one in, one out: agents 1 -> 2", out)
        self.assertIn("(new: .claude/agents/b.md)", out)
        self.git("rm", "-q", ".claude/agents/a.md")
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertIn("agents 1 -> 1", out)

    def test_a_helper_a_hook_imports_passes_and_a_registered_hook_fails(self) -> None:
        self.baseline(lines=1000)
        self.write(".claude/hooks/guard.py", "import helper\n")
        self.write(".claude/hooks/sub_guard.py", "x = 1\n")
        self.write(B.SETTINGS_REL, SETTINGS.format('".claude/hooks/guard.py"'))
        self.write(".claude/agents/a.md", AGENT.format("sub_guard.py"))
        self.base()
        self.write(".claude/hooks/helper.py", "y = 2\n")
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertIn("hooks 2 -> 2", out)
        self.write(".claude/hooks/new_guard.py", "z = 3\n")
        self.write(B.SETTINGS_REL, SETTINGS.format('".claude/hooks/guard.py"').replace(
            '"hooks": [', '"hooks": [{"type": "command", "command": ".claude/hooks/new_guard.py"}, '))
        code, out = self.run_main()
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL one in, one out: hooks 2 -> 3", out)
        self.assertIn("(new: .claude/hooks/new_guard.py)", out)

    def test_a_new_check_fails(self) -> None:
        self.baseline()
        self.base()
        self.write(B.CHECKS_REL, CHECK_SH.format(STEP.format("a") + STEP.format("b")))
        code, out = self.run_main()
        self.assertEqual(code, 1, out)
        self.assertIn("checks 1 -> 2", out)

    def test_over_a_cut_cap_fails_and_a_fall_passes(self) -> None:
        self.baseline(words=10, lines=10)
        self.base()
        code, out = self.run_main(today=D(2027, 3, 1), ci=True)
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL process-lines: 10, over the cap 9", out)
        self.assertIn("description-words: 10, 0 under the cap 10 (fixed)", out)
        self.assertIn("lands on 2027-05-28", out)
        self.write("tools/agent/x.py", "x = 1\n" * 3)
        code, out = self.run_main(today=D(2027, 3, 1))
        self.assertEqual(code, 0, out)
        self.assertIn("process-lines: 3, 6 under the cap 9", out)

    def test_a_bad_base_settings_file_fails_cleanly(self) -> None:
        self.baseline()
        self.write(B.SETTINGS_REL, "{")
        self.base()
        self.write(B.SETTINGS_REL, "{}")
        code, out = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("FAIL at ", out)
        self.assertIn(".claude/settings.json: not JSON", out)

    def test_no_check_sh_counts_no_checks_and_adding_it_with_one_step_fails(self) -> None:
        self.git("rm", "-q", "-f", B.CHECKS_REL)
        self.baseline()
        self.base()
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertIn("checks 0 -> 0", out)
        self.write(B.CHECKS_REL, CHECK_SH.format(STEP.format("a")))
        code, out = self.run_main()
        self.assertEqual(code, 1, out)
        self.assertIn("checks 0 -> 1", out)

    def test_no_base_is_a_note_locally_and_a_failure_under_ci(self) -> None:
        self.baseline()
        self.commit()
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertIn("one in, one out skipped", out)
        code, out = self.run_main(ci=True)
        self.assertEqual(code, 1, out)
        self.assertIn("FAIL one in, one out: no merge base", out)

    def test_git_that_cannot_run_is_a_budget_error(self) -> None:
        with mock.patch.object(B.subprocess, "run", side_effect=OSError("gone")):
            with self.assertRaisesRegex(B.BudgetError, "could not run"):
                B.find_base(self.root)

    def test_an_unknown_base_is_a_budget_error(self) -> None:
        self.commit()
        with self.assertRaisesRegex(B.BudgetError, "ls-tree"):
            B.base_kinds(self.root, "0" * 40)


class ThisRepoTest(unittest.TestCase):
    def test_the_registered_hooks_are_the_guards_the_sweep_and_the_edit_check(self) -> None:
        _totals, members = B.scan(ROOT)
        self.assertEqual({Path(p).name for p in members["hooks"]} - {"subagent_guard.py"},
                         {"main_guard.py", "edit_guard.py", "check_after_edit.py", "worktree_sweep.py"})


if __name__ == "__main__":
    unittest.main()
