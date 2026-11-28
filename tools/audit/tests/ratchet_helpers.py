"""Shared fixtures for the ratchet tests: a temporary git repo with given files, and a fake tool on disk.

Nothing here reaches the network or the real repo: each repo is `git init` in a temp folder, and a fake tool is a
small python script that prints what the test gives it.
"""
from __future__ import annotations

import contextlib
import io
import stat
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e5_helpers import ROOT, load, sh  # noqa: E402,F401

RUFF_TOML = 'extend-exclude = ["external"]\n[lint]\nselect = ["F"]\n'


def git_repo(tmp: Path, files: Mapping[str, str], track: bool = True) -> Path:
    """A git repo in tmp/repo holding files (path -> text), committed when track is set."""
    repo = tmp / "repo"
    repo.mkdir()
    sh("git", "init", "-q", cwd=repo)
    put(repo, files)
    if track and files:
        sh("git", "add", *files, cwd=repo)
        sh("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "files", cwd=repo)
    return repo


def put(repo: Path, files: Mapping[str, str]) -> None:
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def fake_tool(path: Path, body: str) -> Path:
    """An executable python script at path; body runs with `args` (sys.argv[1:]) and `os`, `sys` in scope."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\nimport os, sys\nargs = sys.argv[1:]\n{body}\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def run_main(main: Callable[..., int], *args: object, **kwargs: object) -> tuple[int, str]:
    """(exit code, stdout and stderr) of main(*args, **kwargs)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = main(*args, **kwargs)
    return code, out.getvalue()
