"""make ready's rules that need no step of the run: git helpers, which files may be committed, which text files
may hold the PR body or commit message, and the attribution lines (tools/agent/ready.py's docstring has the rules)."""
from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

ATTRIBUTION_ENV = "READY_ATTRIBUTION"
ATTRIBUTION_FILE = ".claude/ready-attribution.json"
BODY_SUFFIXES = (".md", ".txt")
FORBIDDEN_GLOBS = (".env", ".env.*", "*.pem", "*.key", "credentials*.json", "settings.local.json",
                   "ready-attribution.json")
ALLOWED_NAMES = {".env.example"}
FORBIDDEN_DIRS = ("private",)
SESSION_ENV = "CLAUDE_CODE_BRIDGE_SESSION_ID"      # Claude Code's claude.ai session, inherited by subagents
SESSION_ID = re.compile(r"session_[A-Za-z0-9]+")
NO_CHANGE = "no change to stage"


class ReadyError(Exception):
    """A step failed or a rule refused; the message says which and what to do."""


@dataclass(frozen=True)
class Attribution:
    commit: tuple[str, ...]
    pr: tuple[str, ...]
    source: str = ""        # one line: the session the lines name and where it came from


def run(repo: Path, *argv: str, env: dict[str, str] | None = None) -> str:
    """The command's stdout; a failure raises ReadyError with its output."""
    done = subprocess.run(argv, cwd=repo, capture_output=True, text=True, env=env)
    if done.returncode != 0:
        raise ReadyError(f"{shlex.join(argv)} failed ({done.returncode}):\n{(done.stdout + done.stderr).strip()}")
    return done.stdout


def git(repo: Path, *args: str) -> str:
    return run(repo, "git", *args).strip()


def lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line]


def git_paths(repo: Path, command: str, *args: str) -> list[str]:
    """The paths a git listing prints, read NUL-separated (-z), so a name git would quote stays the file's name."""
    return [p for p in run(repo, "git", command, "-z", *args).split("\0") if p]


def main_checkout(repo: Path) -> Path:
    return Path(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")).parent


def private_reason(norm: str) -> str:
    name = os.path.basename(norm)
    parts = norm.split("/")
    if name not in ALLOWED_NAMES and any(fnmatch.fnmatch(name, g) for g in FORBIDDEN_GLOBS):
        return f"{name} is a private file (env, key, credentials or local settings) and is never committed"
    if any(p in FORBIDDEN_DIRS for p in parts[:-1]):
        return "a file under a private/ folder is never committed"
    return ""


def file_problem(repo: Path, path: str) -> str:
    """'' when `path` may be staged by name, else why not."""
    norm = os.path.normpath(path)
    if os.path.isabs(path) or norm == ".." or norm.startswith("../"):
        return "outside the worktree"
    why = private_reason(norm)
    if why:
        return why
    if (repo / norm).is_dir():
        return "a directory; name its files"
    if not lines(git(repo, "status", "--porcelain", "--", norm)):
        return NO_CHANGE
    return ""


def read_text_file(repo: Path, path: str, what: str) -> str:
    """BODY_FILE or MSG_FILE: a .md or .txt file inside the worktree or the temp folders, never a private one."""
    resolved = Path(path).expanduser().resolve()
    roots = [repo.resolve(), *{Path(t).resolve() for t in (tempfile.gettempdir(), "/tmp")}]
    if not any(resolved.is_relative_to(r) for r in roots):
        raise ReadyError(f"{what} {path}: outside the worktree and the temp folders")
    if resolved.suffix not in BODY_SUFFIXES or private_reason(resolved.name):
        raise ReadyError(f"{what} {path}: it must be a {' or '.join(BODY_SUFFIXES)} file, never a private one")
    try:
        return resolved.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ReadyError(f"{what} {path}: cannot read: {exc}") from exc


def read_attribution(repo: Path) -> Attribution:
    path = Path(os.environ.get(ATTRIBUTION_ENV) or main_checkout(repo) / ATTRIBUTION_FILE)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReadyError(f"no attribution lines: {path} is missing or not JSON; the coordinator writes it "
                         f'({{"commit": [...], "pr": [...]}}) or sets {ATTRIBUTION_ENV}') from exc
    found: dict[str, tuple[str, ...]] = {}
    for key in ("commit", "pr"):
        value = data.get(key) if isinstance(data, dict) else None
        if not (isinstance(value, list) and value and all(isinstance(v, str) for v in value)):
            raise ReadyError(f"{path}: {key!r} must be a list of lines")
        found[key] = tuple(value)
    return with_session(Attribution(found["commit"], found["pr"]), path, os.environ.get(SESSION_ENV, ""))


def with_session(attribution: Attribution, path: Path, env_session: str) -> Attribution:
    """The lines with every session_<id> set to `env_session` when that is a session id."""
    named = sorted(set(SESSION_ID.findall("\n".join(attribution.commit + attribution.pr))))
    in_file = ", ".join(named) or "no session id"
    if not SESSION_ID.fullmatch(env_session):
        note = f"{SESSION_ENV} holds no session id" if env_session else f"{SESSION_ENV} is not set"
        return Attribution(attribution.commit, attribution.pr,
                           f"attribution: {in_file} from {path} ({note}; check it is this session's)")
    if named in ([env_session], []):
        return Attribution(attribution.commit, attribution.pr,
                           f"attribution: {in_file} from {path}, the session {SESSION_ENV} names")

    def fix(text: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(SESSION_ID.sub(env_session, line) for line in text)

    return Attribution(fix(attribution.commit), fix(attribution.pr),
                       f"attribution: {env_session} from {SESSION_ENV}; {path} names {in_file}, which is stale")
