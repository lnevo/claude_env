"""tools/agent/skill_usage.py: skill loads counted from transcript lines, the tracked skills, the report, and main()
over a fixture transcript folder."""
from __future__ import annotations

import contextlib
import datetime
import io
import json
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools" / "agent"))
import skill_usage  # noqa: E402

NOW = datetime.datetime.now(datetime.timezone.utc).isoformat()


def skill_call(name: str, stamp: str = "2026-12-01T12:00:00Z") -> str:
    return json.dumps({"type": "assistant", "timestamp": stamp, "message": {"content": [
        {"type": "text", "text": "loading"}, {"type": "tool_use", "name": "Skill", "input": {"skill": name}}]}})


def typed(name: str) -> str:
    return json.dumps({"type": "user", "message": {"content": f"<command-name>/{name}</command-name>"}})


def tracked_repo(tmp: str, tracked: tuple[str, ...], untracked: tuple[str, ...] = ()) -> Path:
    root = Path(tmp)
    subprocess.run(["git", "-C", tmp, "init", "-q"], check=True)
    for rel in (*tracked, *untracked):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("x", encoding="utf-8")
    if tracked:
        subprocess.run(["git", "-C", tmp, "add", *tracked], check=True)
    return root


class LoadsTest(unittest.TestCase):
    def test_skill_calls_and_typed_commands_count_by_last_name_part(self) -> None:
        lines = [skill_call("coordinate"), skill_call("tools/x:folder-skill"), skill_call("coordinate"), typed("done"),
                 json.dumps({"type": "user", "message": {"content": "coordinate is a word, not a load"}}),
                 json.dumps({"type": "assistant", "message": {"content": [
                     {"type": "tool_use", "name": "Skill", "input": "not an object"}]}}),
                 '{"name":"Skill" not json']
        got = skill_usage.loads(lines, folders=frozenset({"tools/x"}))
        self.assertEqual(got, Counter({"coordinate": 2, "folder-skill": 1, "done": 1, "": 1}))

    def test_a_prefix_that_is_no_skill_folder_keeps_the_full_name(self) -> None:
        lines = [skill_call("anthropic-skills:docs"), typed("some-plugin:code-review"), skill_call("tools:x"),
                 skill_call("tools/y:z"), typed("tools/y:z")]
        got = skill_usage.loads(lines, folders=frozenset({"tools", "apps/web"}))
        self.assertEqual(got, Counter({"anthropic-skills:docs": 1, "some-plugin:code-review": 1, "x": 1,
                                       "tools/y:z": 2}))

    def test_skill_folders_are_the_folders_with_skills_of_their_own(self) -> None:
        skills = {"a": ".claude/skills/a/SKILL.md", "b": "tools/.claude/skills/b/SKILL.md",
                  "c": "apps/web/.claude/skills/c/SKILL.md"}
        self.assertEqual(skill_usage.skill_folders(skills), frozenset({"tools", "apps/web"}))

    def test_quoted_commands_are_not_loads(self) -> None:
        quoted = "<command-name>/done</command-name>"
        lines = [json.dumps({"type": "api-request-blob", "message": {"content": quoted}}),
                 json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "content": quoted}]}}),
                 json.dumps({"type": "user", "message": {"content": f"please run {quoted}"}}),
                 json.dumps({"type": "assistant", "message": {"content": [
                     {"type": "tool_use", "name": "Bash", "input": {"command": f"grep '{quoted}'"}}]}})]
        self.assertEqual(skill_usage.loads(lines), Counter())

    def test_lines_before_the_window_are_left_out_and_undated_ones_count(self) -> None:
        lines = [skill_call("coordinate", "2026-10-01T12:00:00Z"), skill_call("coordinate"), typed("done"),
                 skill_call("dashboard", "not a time"), skill_call("whats-left", "2026-12-01T12:00:00")]
        got = skill_usage.loads(lines, datetime.date(2026, 11, 1))
        self.assertEqual(got, Counter({"coordinate": 1, "done": 1, "dashboard": 1, "whats-left": 1}))


    def test_a_window_of_n_days_ends_today_and_holds_n_days(self) -> None:
        today = datetime.date(2026, 12, 2)
        self.assertEqual(skill_usage.window_start(30, today), datetime.date(2026, 11, 3))
        self.assertEqual(skill_usage.window_start(1, today), today)
        lines = [skill_call("a", "2026-11-03T12:00:00Z"), skill_call("b", "2026-11-02T12:00:00Z")]
        self.assertEqual(skill_usage.loads(lines, skill_usage.window_start(30, today)), Counter({"a": 1}))


class SkillsAndReportTest(unittest.TestCase):
    def test_repo_skills_are_the_tracked_ones_with_folder_skills(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = tracked_repo(tmp, (".claude/skills/coordinate/SKILL.md", "tools/x/.claude/skills/folder-skill/SKILL.md",
                                      ".claude/skills/coordinate/ref.md"),
                                untracked=(".claude/skills/untracked/SKILL.md",))
            self.assertEqual(skill_usage.repo_skills(root), {
                "coordinate": ".claude/skills/coordinate/SKILL.md",
                "folder-skill": "tools/x/.claude/skills/folder-skill/SKILL.md"})

    def test_report_sorts_by_loads_and_names_the_unused(self) -> None:
        out = skill_usage.report({"a": "pa", "b": "pb", "c": "pc"}, Counter({"b": 3, "a": 1}), 30)
        self.assertEqual(out.splitlines()[1:], ["      3  b  (pb)", "      1  a  (pa)", "      0  c  (pc)",
                                                "Not loaded: c"])
        self.assertTrue(skill_usage.report({"a": "pa"}, Counter({"a": 1}), 7).endswith("loaded at least once."))


class MainTest(unittest.TestCase):
    def test_main_counts_the_transcripts_in_the_folders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as logs:
            root = tracked_repo(tmp, (".claude/skills/coordinate/SKILL.md", ".claude/skills/dashboard/SKILL.md"))
            (Path(logs) / "sub").mkdir()
            (Path(logs) / "sub" / "s.jsonl").write_text(
                "\n".join([skill_call("coordinate", NOW), typed("coordinate"), skill_call("other", NOW)]) + "\n",
                encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = skill_usage.main(["--days", "7"], folders=[Path(logs), Path(logs) / "missing"], root=root)
        self.assertEqual(code, 0)
        self.assertEqual(out.getvalue().splitlines(), [
            "Skill loads in the last 7 days (Skill calls and typed commands):",
            "      2  coordinate  (.claude/skills/coordinate/SKILL.md)",
            "      0  dashboard  (.claude/skills/dashboard/SKILL.md)", "Not loaded: dashboard"])

    def test_days_below_one_is_refused(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
            skill_usage.main(["--days", "0"], folders=[])
        self.assertEqual(stop.exception.code, 2)

    def test_main_outside_a_repo_is_one_error_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = skill_usage.main([], folders=[], root=Path(tmp) / "nowhere")
        self.assertEqual(code, 1)
        self.assertIn("skill_usage: git ", err.getvalue())


if __name__ == "__main__":
    unittest.main()
