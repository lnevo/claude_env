#!/usr/bin/env python3
"""One JSONL line per command a guard hook refused, for tools/agent/friction.py.

main_guard.py, edit_guard.py and subagent_guard.py call log_block when they exit 2. The line goes to
~/.cache/claude_env/hooks/blocks.jsonl (CLAUDE_BLOCK_LOG names another file) and holds the local time with its
offset, the hook, the rule and the session id:

    {"at": "2026-11-28T12:40:01-05:00", "hook": "main_guard", "rule": "push to main", "session": "0d10..."}

Only a call that Claude Code started is logged: its payload carries a session_id, and a test's payload does not
unless the test means it to. Nothing that goes wrong here reaches the hook: the rule is worked out and the line
written inside one try, so a failure of either leaves the block standing (a failed log write never turns a block
into an allow). The file is appended to and never trimmed; one line is about 120 bytes.

This is bookkeeping for guardrails, not a security boundary or an audit trail: a hook that is bypassed logs nothing.
"""
from __future__ import annotations

import datetime
import json
import os
from collections.abc import Callable, Mapping

LOG_ENV = "CLAUDE_BLOCK_LOG"
DEFAULT_LOG = os.path.join("~", ".cache", "claude_env", "hooks", "blocks.jsonl")


def log_path() -> str:
    return os.path.expanduser(os.environ.get(LOG_ENV) or DEFAULT_LOG)


def log_block(payload: object, hook: str, rule: Callable[[], str]) -> bool:
    """Append the line for one block, naming it by `rule()`; True when it was written. A payload with no session_id
    writes nothing. Never raises: the hook returns 2 after it whatever happens here."""
    try:
        session = payload.get("session_id") if isinstance(payload, Mapping) else None
        if not session:
            return False
        line = {"at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                "hook": hook, "rule": rule(), "session": str(session)}
        path = log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
    except Exception:  # noqa: BLE001 - a broken log must never turn a block into an allow
        return False
    return True
