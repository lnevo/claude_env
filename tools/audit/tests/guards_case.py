"""Shared by the guard tests: the repo root, a PATH holding only git, a config and land queue of the tests' own,
and the helpers that load a hook or start one as Claude Code does. Not a test file: it holds no tests.

No test here pushes, publishes or reaches a real host: commands are data fed to the hooks, git runs only in
temporary repos, and host names end in example.invalid."""
from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HOOKS = ROOT / ".claude" / "hooks"
MAIN_GUARD = HOOKS / "main_guard.py"
EDIT_GUARD = HOOKS / "edit_guard.py"
SUBAGENT_GUARD = HOOKS / "subagent_guard.py"

_BIN = tempfile.TemporaryDirectory()
os.symlink(shutil.which("git") or "/usr/bin/git", os.path.join(_BIN.name, "git"))
GIT_ONLY_PATH = _BIN.name

# The hooks never see the project's real config, live-lock flag, land queue or block log during the tests.
os.environ["CLAUDE_GUARD_CONFIG"] = "/nonexistent/claude-guard-test-config.json"
os.environ["CLAUDE_GUARD_LIVE_FLAG"] = "/nonexistent/claude-guard-test-live-flag"
os.environ.pop("CLAUDE_GUARD_LIVE", None)
os.environ["CLAUDE_LAND_QUEUE"] = "/nonexistent/claude-guard-test-land-queue"
os.environ["CLAUDE_BLOCK_LOG"] = "/nonexistent/claude-guard-test-blocks.jsonl"


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module          # a dataclass looks its module up by name
    spec.loader.exec_module(module)
    return module


def run(hook: Path, command: str, cwd: str, **env: str) -> subprocess.CompletedProcess:
    """Start a hook as Claude Code does, with only git on PATH."""
    full = dict(os.environ, CLAUDE_PROJECT_DIR=cwd, PATH=GIT_ONLY_PATH, **env)
    payload = json.dumps({"tool_input": {"command": command}, "cwd": cwd})
    return subprocess.run([sys.executable, str(hook)], input=payload, capture_output=True, text=True, env=full)


def write_config(test, config: dict) -> str:
    """A guard config file of the test's own; returns its path."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    path = os.path.join(tmp.name, "guard_config.json")
    Path(path).write_text(json.dumps(config), encoding="utf-8")
    return path


def git_repo(test, worktrees: bool = False) -> str:
    """A repo on main with one commit; with `worktrees`, it holds tools/agent/worktrees.py (a main checkout)."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    repo = os.path.realpath(tmp.name)
    if worktrees:
        os.makedirs(os.path.join(repo, "tools", "agent"))
        Path(repo, "tools", "agent", "worktrees.py").write_text("", encoding="utf-8")
    Path(repo, "a.txt").write_text("a\n", encoding="utf-8")
    for args in (["init", "-q", "-b", "main"], ["add", "."],
                 ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x"]):
        subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True)
    return repo


@contextlib.contextmanager
def mock_env(**values: str):
    saved = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
