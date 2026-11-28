"""The merge queue (tools/agent/land_queue.py): ticket numbers and format, staleness, make land-wait's codes, and
the two readers of its tickets (worktree_busy.py for the sweep, main_guard.py for auto-merge)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e5_helpers import ROOT, load  # noqa: E402

LQ = load(ROOT / "tools/agent/land_queue.py", "land_queue")
BUSY = load(ROOT / "tools/agent/worktree_busy.py", "tmpl_busy_lq_test")
GUARD = load(ROOT / ".claude/hooks/main_guard.py", "tmpl_main_guard_lq_test")


def dead_pid() -> int:
    return int(subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True,
                              text=True).stdout)


class QueueCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name) / "queue"
        self.logs = Path(self._tmp.name) / "logs"
        self.lines: list[str] = []
        self.q = LQ.LandQueue(self.dir, self.lines.append, sleep=lambda s: None)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_ticket_format(self) -> None:
        t = self.q.take(7, "sess", Path("/work/tree"))
        self.assertEqual(t.path.name, "000001.json")
        data = json.loads(t.path.read_text())
        self.assertEqual(data["pid"], os.getpid())
        self.assertEqual(data["checkout"], "/work/tree")
        self.assertEqual(data["pr"], 7)
        self.assertEqual(data["session"], "sess")
        self.assertIsInstance(data["since"], float)
        self.assertEqual(set(data), {"token", "pid", "pr", "session", "since", "state", "head_since", "checkout"})

    def test_numbers_are_never_reused(self) -> None:
        a = self.q.take(1, "s", Path("/a"))
        self.q.release(a)
        b = self.q.take(2, "s", Path("/b"))
        self.assertEqual((a.number, b.number), (1, 2))

    def test_dead_and_old_tickets_are_cleared_from_ahead(self) -> None:
        dead = self.q.take(1, "s", Path("/a"))
        self.q.update(dead, pid=dead_pid())
        old = self.q.take(2, "s", Path("/b"))
        self.q.update(old, since=1.0)
        mine = self.q.take(3, "s", Path("/c"))
        ticket, waited = self.q.wait_turn(mine)
        self.assertFalse(waited)
        self.assertEqual(ticket.state, "head")
        self.assertEqual([t.number for t in self.q.tickets()], [3])
        self.assertEqual(sum("cleared it" in line for line in self.lines), 2)

    def test_update_and_release_only_with_the_token(self) -> None:
        t = self.q.take(1, "s", Path("/a"))
        t.path.write_text(json.dumps({**t.fields(), "token": "other"}))
        with self.assertRaises(LQ.NotOurs):
            self.q.update(t, state="x")
        self.q.release(t)
        self.assertTrue(t.path.exists())

    def test_wait_returns_the_job_code(self) -> None:
        for code in (0, 1, 4, 5):
            with self.subTest(code=code):
                LQ.write_result(10 + code, 3, code, self.logs)
                self.assertEqual(LQ.wait(self.q, 10 + code, self.logs), code)

    def test_wait_without_a_job_or_result_is_2(self) -> None:
        self.assertEqual(LQ.wait(self.q, 99, self.logs), 2)
        LQ.write_result(98, 1, 0, self.logs)
        (self.logs / "98-t2.log").write_text("newer ticket, no result yet\n")
        self.assertEqual(LQ.wait(self.q, 98, self.logs), 2)      # an earlier ticket's result never answers

    def test_wait_waits_for_a_live_ticket(self) -> None:
        t = self.q.take(5, "s", Path("/a"))

        def finish(_: float) -> None:
            LQ.write_result(5, t.number, 4, self.logs)
            self.q.release(t)
        self.q.sleep = finish
        self.assertEqual(LQ.wait(self.q, 5, self.logs), 4)

    def test_status_lists_tickets_and_log_tail(self) -> None:
        t = self.q.take(5, "sess", Path("/a"))
        self.logs.mkdir()
        LQ.log_path(5, t.number, self.logs).write_text("one\ntwo\n")
        out = LQ.status(self.q, self.logs)
        self.assertIn("ticket 1: PR #5, sess, queued", out[1])
        self.assertEqual(out[-1].strip(), "two")

    def test_queue_dir_comes_from_the_env_then_guard_config(self) -> None:
        cfg = Path(self._tmp.name) / "g.json"
        cfg.write_text(json.dumps({"land_queue": {"dir": "/tmp/from-config", "ceiling_s": 60}}))
        with mock.patch.dict(os.environ, {"CLAUDE_GUARD_CONFIG": str(cfg)}):
            self.assertEqual(LQ.queue_config()["dir"], "/tmp/from-config")
        shipped = json.loads((ROOT / "tools/agent/guard_config.json").read_text())
        self.assertEqual(shipped["land_queue"]["dir"], GUARD.DEFAULTS["land_queue"]["dir"])

    def test_worktree_busy_reads_a_ticket_the_queue_wrote(self) -> None:
        self.q.take(7, "s", Path("/work/tree"))
        self.assertEqual(BUSY.ticket_checkouts(self.dir), [("000001", "/work/tree")])
        with mock.patch.dict(os.environ, {"CLAUDE_LAND_QUEUE": str(self.dir)}):
            sys.modules.pop("land_queue", None)
            found = BUSY.queue_dir()
        sys.modules["land_queue"] = LQ
        self.assertIsNotNone(found)

    def test_main_guard_reads_a_ticket_the_queue_wrote(self) -> None:
        config = {"land_queue": {"dir": str(self.dir), "ceiling_s": 3600}}
        with mock.patch.dict(os.environ, {"CLAUDE_LAND_QUEUE": ""}):
            self.assertEqual(GUARD.live_tickets(config), [])
            self.q.take(7, "sess", Path("/work/tree"))
            self.assertEqual(GUARD.live_tickets(config), ["ticket 1 (PR #7, sess)"])
            (self.dir / ".new-1-2-3").write_text("half")         # a ticket being written is not read
            (self.dir / "numbers").mkdir(exist_ok=True)
            self.assertEqual(len(GUARD.live_tickets(config)), 1)


if __name__ == "__main__":
    unittest.main()
