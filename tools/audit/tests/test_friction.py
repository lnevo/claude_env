"""tools/agent/friction.py: per-day counts of hook blocks, land ends and turn-limit stops, from fixture logs, and a
block a guard hook writes during the test counted end to end."""
from __future__ import annotations

import contextlib
import datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools" / "agent"))
import friction  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guards_case as G  # noqa: E402

DAY1, DAY2 = datetime.date(2026, 11, 26), datetime.date(2026, 11, 27)


def noon(day: datetime.date) -> datetime.datetime:
    return datetime.datetime.combine(day, datetime.time(12)).astimezone()


def notification(task: str, agent: str, limit: int = 80) -> str:
    return (f"<task-notification>\n<task-id>{task}</task-id>\n<status>completed</status>\n"
            f'<summary>Agent "{agent}" stopped at its {limit}-turn limit (partial result; SendMessage to task-id '
            "to continue)</summary>\n</task-notification>")


def enqueue(task: str, agent: str, when: datetime.datetime) -> str:
    stamp = when.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return json.dumps({"type": "queue-operation", "operation": "enqueue", "timestamp": stamp,
                       "content": notification(task, agent)})


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.blocks = self.root / "blocks.jsonl"
        self.land = self.root / "land"
        self.transcripts = self.root / "projects"
        self.land.mkdir()
        (self.transcripts / "s1" / "subagents").mkdir(parents=True)
        self.blocks.write_text("\n".join([
            json.dumps({"at": noon(DAY1).isoformat(), "hook": "main_guard", "rule": "push to main", "session": "a"}),
            json.dumps({"at": noon(DAY1).isoformat(), "hook": "main_guard", "rule": "push to main", "session": "b"}),
            json.dumps({"at": noon(DAY2).isoformat(), "hook": "subagent_guard", "rule": "blocked scp"}),
            "not json",
            json.dumps({"at": "2026-11-27T10:00:00", "hook": "edit_guard", "rule": "r"}),     # no offset
            json.dumps({"at": noon(DAY2).isoformat(), "hook": "edit_guard", "rule": 5}),       # rule not text
        ]) + "\n", encoding="utf-8")
        for name, code, day in (("1-t1", 0, DAY1), ("2-t2", 1, DAY1), ("3-t3", 4, DAY2), ("4-t4", 5, DAY2),
                                ("5-t5", 0, DAY2)):
            (self.land / f"{name}.result").write_text(
                json.dumps({"ticket": 1, "code": code, "at": noon(day).timestamp()}), encoding="utf-8")
        (self.land / "6-t6.result").write_text('{"code": "x", "at": 1}', encoding="utf-8")
        stop = enqueue("t1", "L1 lane", noon(DAY1))
        parent = [stop, enqueue("t1", "L1 lane", noon(DAY2)), enqueue("t2", "L2 lane", noon(DAY2)),
                  json.dumps({"type": "user", "content": notification("t9", "copy in a message")}),
                  '{"broken": "-turn limit (partial']
        (self.transcripts / "s1.jsonl").write_text("\n".join(parent) + "\n", encoding="utf-8")
        (self.transcripts / "s1" / "subagents" / "agent-x.jsonl").write_text(stop + "\n", encoding="utf-8")

    def run_main(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = friction.main(["--blocks", str(self.blocks), "--land", str(self.land),
                                  "--transcripts", str(self.transcripts), *args])
        return code, out.getvalue(), err.getvalue()


class Counts(Fixture):
    def test_json_counts_per_day(self) -> None:
        code, out, _err = self.run_main("--since", DAY1.isoformat(), "--json")
        self.assertEqual(code, 0)
        got = json.loads(out)
        one, two = got["days"][DAY1.isoformat()], got["days"][DAY2.isoformat()]
        self.assertEqual((one["blocks"], one["lands"], one["refused"], one["turn_limits"]), (2, 2, 1, 1))
        self.assertEqual(one["blocks_by_rule"], {"main_guard: push to main": 2})
        self.assertEqual((two["blocks"], two["lands"], two["main_red"], two["unwatched"], two["turn_limits"]),
                         (1, 3, 1, 1, 2))
        self.assertEqual(two["stopped_agents"], ["L1 lane (80 turns)", "L2 lane (80 turns)"])
        self.assertEqual(got["unreadable"], {"blocks": 3, "lands": 1, "turn_limits": 1})
        self.assertIn("hand-resolved merge conflicts", got["not_counted"])
        self.assertEqual(got["sources"]["lands"], str(self.land))

    def test_every_day_from_since_has_a_row(self) -> None:
        events = [friction.Event(DAY1.isoformat(), "block", "x")]
        days = friction.tally(events, DAY1 - datetime.timedelta(days=1), DAY2)
        self.assertEqual(list(days), ["2026-11-25", "2026-11-26", "2026-11-27"])
        self.assertEqual(days["2026-11-25"]["blocks"], 0)

    def test_since_leaves_out_earlier_days(self) -> None:
        _code, out, _err = self.run_main("--since", DAY2.isoformat(), "--json")
        self.assertEqual(list(json.loads(out)["days"])[0], DAY2.isoformat())

    def test_table(self) -> None:
        code, out, _err = self.run_main("--since", DAY1.isoformat())
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0].split(), ["day", "blocks", "lands", "refused", "main", "red", "unwatched", "turn",
                                            "limits"])
        self.assertEqual(lines[1].split(), [DAY1.isoformat(), "2", "2", "1", "0", "0", "1"])
        self.assertIn(f"{DAY1.isoformat()} block    2  main_guard: push to main", lines)
        self.assertNotIn("L1 lane", out)
        self.assertIn("unreadable lines in blocks: 3", lines)
        _code, out, _err = self.run_main("--since", DAY1.isoformat(), "--agents")
        self.assertIn(f"{DAY2.isoformat()} turn limit  L2 lane (80 turns)", out.splitlines())

    def test_transcript_folders_take_the_checkout_and_its_worktrees(self) -> None:
        for name in ("-Users-x-proj", "-Users-x-proj--claude-worktrees-a1", "-Users-x-proj-external-other"):
            (self.root / name).mkdir()
        got = friction.transcript_folders(self.root, Path("/Users/x/proj"))
        self.assertEqual([p.name for p in got], ["-Users-x-proj", "-Users-x-proj--claude-worktrees-a1"])
        self.assertEqual(friction.main_checkout(Path("/Users/x/proj/.claude/worktrees/a1")), Path("/Users/x/proj"))
        self.assertEqual(friction.main_checkout(Path("/Users/x/proj")), Path("/Users/x/proj"))

    def test_old_transcripts_are_not_read(self) -> None:
        for path in self.transcripts.rglob("*.jsonl"):
            os.utime(path, (noon(DAY1).timestamp(),) * 2)
        source = friction.read_turn_limits([self.transcripts], DAY2)
        self.assertEqual(source.events, [])


class Errors(Fixture):
    def test_a_bad_since_exits_2(self) -> None:
        code, _out, err = self.run_main("--since", "yesterday")
        self.assertEqual(code, 2)
        self.assertIn("--since takes YYYY-MM-DD", err)

    def test_a_since_after_today_is_refused(self) -> None:
        with self.assertRaises(friction.FrictionError):
            friction.since_day("2026-12-01", DAY2)

    def test_a_transcript_that_cannot_be_opened_counts_as_unreadable(self) -> None:
        (self.transcripts / "dir.jsonl").mkdir()
        source = friction.read_turn_limits([self.transcripts], DAY1)
        self.assertEqual(source.unreadable, 2)      # the folder named .jsonl and the broken line
        self.assertEqual(len(source.events), 4)

    def test_a_missing_land_folder_counts_none_and_is_named(self) -> None:
        self.land = self.root / "gone"
        code, out, _err = self.run_main("--since", DAY1.isoformat(), "--json")
        self.assertEqual(code, 0)
        got = json.loads(out)
        self.assertEqual(got["missing"], [str(self.land)])
        self.assertEqual(got["days"][DAY1.isoformat()]["lands"], 0)
        _code, out, _err = self.run_main()
        self.assertIn(f"not found (counted as none): {self.land}", out.splitlines())

    def test_a_missing_block_log_counts_none(self) -> None:
        path = self.root / "none.jsonl"
        self.assertEqual(friction.read_blocks(path), friction.Source([], 0, (str(path),)))

    def test_a_block_log_that_cannot_be_read_exits_2(self) -> None:
        self.blocks.unlink()
        self.blocks.mkdir()
        code, _out, err = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn("cannot be read", err)

    def test_a_z_time_reads_as_utc(self) -> None:
        when = datetime.datetime(2026, 11, 27, 12, tzinfo=datetime.timezone.utc)
        self.assertEqual(friction.local_day("2026-11-27T12:00:00.000Z"), when.astimezone().date().isoformat())

    def test_a_missing_transcript_folder_counts_none_and_is_named(self) -> None:
        gone = self.root / "gone"
        source = friction.read_turn_limits([self.transcripts, gone], DAY1)
        self.assertEqual(source.missing, (str(gone),))
        self.assertEqual(len(source.events), 4)
        with self.assertRaises(friction.FrictionError):
            friction.read_turn_limits([], DAY1)

    def test_a_time_with_no_offset_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            friction.local_day("2026-11-27T10:00:00")


class HookBlockCounted(unittest.TestCase):
    """A block made by main_guard during the test, started as Claude Code starts it, shows up in friction's count."""

    def test_a_force_push_block_is_counted(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo, log = Path(tmp.name) / "repo", Path(tmp.name) / "blocks.jsonl"
        subprocess.run(["git", "init", "-q", "-b", "topic", str(repo)], check=True, capture_output=True)
        payload = json.dumps({"tool_input": {"command": "git push --force origin topic"}, "cwd": str(repo),
                              "session_id": "test-session"})
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(repo), PATH=G.GIT_ONLY_PATH, CLAUDE_BLOCK_LOG=str(log))
        done = subprocess.run([sys.executable, str(G.MAIN_GUARD)], input=payload, capture_output=True, text=True,
                              env=env)
        self.assertEqual(done.returncode, 2, done.stderr)
        out = io.StringIO()
        empty = Path(tmp.name) / "none"
        with contextlib.redirect_stdout(out):
            code = friction.main(["--json", "--blocks", str(log), "--land", str(empty), "--transcripts", str(empty)])
        self.assertEqual(code, 0)
        today = json.loads(out.getvalue())["days"][datetime.date.today().isoformat()]
        self.assertEqual(today["blocks"], 1)
        self.assertEqual(len(today["blocks_by_rule"]), 1)
        self.assertTrue(next(iter(today["blocks_by_rule"])).startswith("main_guard: "), today)


if __name__ == "__main__":
    unittest.main()
