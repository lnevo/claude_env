"""What the four ratchets share: the repo root, the files they read, the folders no check reads, the pinned tools.

check_habits.py, check_mypy.py, check_py_sizes.py and check_ruff.py import this file from their own folder.
The folders no check reads are ruff.toml's extend-exclude list, so that list is kept in one place.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import tomllib
from collections.abc import Iterable, Sequence
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
RUFF_CONFIG = "ruff.toml"
REQUIREMENTS = "requirements.txt"


class SetupError(Exception):
    """A ratchet cannot run: git failed, a config file cannot be read, or a pin is missing."""


def repo_files(root: Path, globs: Sequence[str]) -> list[str]:
    """The files git lists under root that match globs: tracked, plus new files git does not ignore (so a new file
    is checked before it is staged). Repo-relative, sorted, only those that exist on disk."""
    argv = ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
            *(f":(glob){g}" for g in globs)]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as err:
        raise SetupError(f"git ls-files could not run in {root}: {err}") from err
    if done.returncode != 0:
        raise SetupError(f"git ls-files failed in {root}: {done.stderr.strip() or f'exit {done.returncode}'}")
    return sorted({p for p in done.stdout.split("\0") if p and (root / p).is_file()})


def under(path: str, prefixes: Iterable[str]) -> bool:
    """True when path is one of prefixes or inside one of them (whole path parts, so `ext` is not `external`)."""
    parts = PurePosixPath(path).parts
    return any(parts[:len(PurePosixPath(p).parts)] == PurePosixPath(p).parts for p in prefixes)


def excluded_dirs(root: Path) -> tuple[str, ...]:
    """ruff.toml's extend-exclude entries, the folders (from the repo root) no check reads; none without ruff.toml."""
    path = root / RUFF_CONFIG
    if not path.is_file():
        return ()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as err:
        raise SetupError(f"cannot read {path}: {err}") from err
    excludes = data.get("extend-exclude", [])
    if not isinstance(excludes, list):
        raise SetupError(f"{path}: extend-exclude must be a list")
    return tuple(str(e).rstrip("/") for e in excludes)


def pinned_version(root: Path, tool: str) -> str:
    """The version root's requirements.txt pins for tool (its one `tool==X` line)."""
    req = root / REQUIREMENTS
    try:
        text = req.read_text(encoding="utf-8")
    except OSError as err:
        raise SetupError(f"cannot read {req}: {err}") from err
    pin = re.compile(rf"{re.escape(tool)}==(\S+)")
    pins = [m.group(1) for line in text.splitlines() if (m := pin.fullmatch(line.split("#", 1)[0].strip()))]
    if len(pins) != 1:
        raise SetupError(f"{req} pins {tool} {len(pins)} times ({tool}==X), not once")
    return pins[0]


def main_checkout(root: Path) -> Path:
    """The main checkout of root's repo (a worktree has no .venv of its own); root when git cannot say."""
    try:
        done = subprocess.run(["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return root
    return Path(done.stdout.strip()).parent if done.returncode == 0 and done.stdout.strip() else root


def write_atomic(path: Path, text: str) -> None:
    """Write text to path through a temporary file in its folder, so a reader never sees half a file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
