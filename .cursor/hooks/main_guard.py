#!/usr/bin/env python3
"""Cursor beforeShellExecution hook: the rules of the Claude Code guard, one rule set for two tools.

Loads .claude/hooks/main_guard.py, runs its main() in this process on the command text, and turns its answer into
Cursor's reply: exit 2 becomes deny, an "ask" becomes ask, anything else allows. Like the Claude guard it reads the
command text only and never runs it, so it is a guardrail against mistakes, not a security boundary. It fails
closed: a guard that cannot be loaded, or an error inside it, denies the command.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / ".claude/hooks/main_guard.py"


class GuardLoadError(Exception):
    """The Claude guard could not be loaded."""


def load_guard() -> ModuleType:
    spec = importlib.util.spec_from_file_location("claude_main_guard", GUARD)
    if spec is None or spec.loader is None:
        raise GuardLoadError(f"cannot load {GUARD}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def deny(why: str) -> dict[str, str]:
    return {"permission": "deny", "user_message": why, "agent_message": why}


def decide(data: dict[str, Any]) -> dict[str, str]:
    """Cursor's input ({command, cwd, workspace_roots}) in, Cursor's reply out."""
    cwd = data.get("cwd") or os.getcwd()
    project = os.environ.get("CURSOR_PROJECT_DIR") or (data.get("workspace_roots") or [str(ROOT)])[0]
    payload = json.dumps({"tool_input": {"command": data.get("command", "")}, "cwd": cwd})
    out, err = io.StringIO(), io.StringIO()
    saved_stdin, saved_env = sys.stdin, os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = project
    try:
        sys.stdin = io.StringIO(payload)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = load_guard().main()
    except Exception as exc:  # fail closed: any error in the guard denies
        return deny(f"[guard error] {type(exc).__name__}: {exc}")
    finally:
        sys.stdin = saved_stdin
        if saved_env is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = saved_env
    if code == 2:
        return deny(err.getvalue().strip() or "Blocked by the repo guard (AGENTS.md).")
    try:
        answer = json.loads(out.getvalue() or "{}").get("hookSpecificOutput", {})
    except json.JSONDecodeError:
        answer = {}
    if answer.get("permissionDecision") == "ask":
        why = answer.get("permissionDecisionReason", "")
        return {"permission": "ask", "user_message": why, "agent_message": why}
    return {"permission": "allow"}


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError as exc:
        print(json.dumps(deny(f"[guard error] unreadable hook input: {exc}")))
        return 0
    print(json.dumps(decide(data)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
