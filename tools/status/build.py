#!/usr/bin/env python3
"""Build the status portal into one folder, serve it on this machine, and publish it when a command is configured.

  OUT/index.html, work/, shared/   the pages, from origin/main's tools/status/site/ (--from-checkout: this checkout)
  OUT/data/work.json               tools/status/work.py: projects, lanes, PRs, deploys, host load, hook blocks

OUT defaults to ~/.cache/<repo>/status-site/ (events.cache_root()), outside the repo. Each build writes a fresh
folder beside OUT and renames it into place, so a page deleted from the site goes, and neither the server nor the
publish step sees a half-built folder; OUT holds only what the build writes. origin/main is fetched at
most every FETCH_EVERY; a failed fetch builds from the last one.

The data code runs from origin/main too, like the pages: CODE_PATHS at origin/main's commit are extracted to
CODE_CACHE/<sha> and this script runs again from there ($CLAUDE_STATUS_REPO names this checkout for git), so the
pages and the data that feeds them are never from two commits and a cron job's checkout need not be pulled. When
that fails, this checkout's code builds and says so on stderr.

Publishing is optional. After a good build, $CLAUDE_PORTAL_PUBLISH, when set, runs as a bash command with
$PORTAL_OUT set to OUT, under a lock of its own (a publish still going skips this one). With it unset the build
stays local and says so once (the NOTED file). --from-checkout and --no-publish never publish.

Usage: python3 tools/status/build.py [OUT] [--from-checkout] [--no-sample] [--no-publish]
       python3 tools/status/build.py --serve [OUT] [--port 8765]      serve OUT on 127.0.0.1 only
"""
from __future__ import annotations

import argparse
import fcntl
import functools
import io
import os
import shutil
import subprocess
import sys
import tarfile
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

CODE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(CODE / "tools" / "status"))
sys.path.insert(0, str(CODE / "tools" / "agent"))
import events  # noqa: E402
import work  # noqa: E402

REPO = events.repo_path()
FETCH_EVERY = 10 * 60
SITE = "tools/status/site"
CODE_PATHS = ("tools/status", "tools/agent", ".claude/hooks/block_log.py")
CODE_CACHE = events.cache_root() / "status-code"
CODE_KEPT = 3
DEFAULT_OUT = events.cache_root() / "status-site"
PUBLISH_ENV = "CLAUDE_PORTAL_PUBLISH"
PUBLISH_LOCK = events.cache_root() / "portal-publish.lock"
NOTED = events.cache_root() / "portal-local-only.noted"
PORT = 8765


def git(*args: str, binary: bool = False) -> Any:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, check=True, timeout=60,
                          text=not binary).stdout


def fetch_if_due() -> None:
    """Fetch origin/main when the last fetch is older than FETCH_EVERY; a failure keeps the last one."""
    try:
        head = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").strip()) / "FETCH_HEAD"
        if head.exists() and time.time() - head.stat().st_mtime < FETCH_EVERY:
            return
        git("fetch", "--quiet", "origin", "main")
    except subprocess.SubprocessError as e:
        print(f"status build: fetch failed, building from the last fetch: {e}", file=sys.stderr)


def pages(out: Path, from_checkout: bool) -> None:
    if from_checkout:
        shutil.copytree(REPO / SITE, out, dirs_exist_ok=True)
        return
    tar = git("archive", "--format=tar", f"origin/main:{SITE}", binary=True)
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        t.extractall(out, filter="data")


def build(out: Path, from_checkout: bool = False, sample: bool = True) -> None:
    """Build the portal into a fresh folder beside `out` (the pages, then data/work.json) and swap it in."""
    if not from_checkout:
        fetch_if_due()
    out.parent.mkdir(parents=True, exist_ok=True)
    new = out.parent / f".{out.name}.new.{os.getpid()}"
    shutil.rmtree(new, ignore_errors=True)
    try:
        new.mkdir()
        pages(new, from_checkout)
        (new / "data").mkdir(exist_ok=True)
        work.main([str(new / "data" / "work.json")] + ([] if sample else ["--no-sample"]))
        swap(new, out)
    finally:
        shutil.rmtree(new, ignore_errors=True)


def swap(new: Path, out: Path) -> None:
    """Rename `new` to `out`; the old `out` is moved aside first and removed after."""
    old = out.parent / f".{out.name}.old.{os.getpid()}"
    if out.exists():
        os.rename(out, old)
    try:
        os.rename(new, out)
    except OSError:
        if old.exists() and not out.exists():
            os.rename(old, out)     # put the last good build back
        raise
    shutil.rmtree(old, ignore_errors=True)


def main_code() -> Optional[Path]:
    """origin/main's build.py, extracted once per commit into CODE_CACHE (the last CODE_KEPT kept); None when git fails."""
    try:
        sha = git("rev-parse", "origin/main").strip()
        dest = CODE_CACHE / sha
        if not dest.is_dir():
            tar = git("archive", "--format=tar", sha, *CODE_PATHS, binary=True)
            tmp = CODE_CACHE / f".{sha}.{os.getpid()}"
            with tarfile.open(fileobj=io.BytesIO(tar)) as t:
                t.extractall(tmp, filter="data")
            try:
                os.rename(tmp, dest)
            except OSError:                 # another build got there first
                shutil.rmtree(tmp, ignore_errors=True)
            old = sorted((p for p in CODE_CACHE.iterdir() if p.is_dir() and not p.name.startswith(".")),
                         key=lambda p: p.stat().st_mtime)
            for p in old[:-CODE_KEPT]:
                shutil.rmtree(p, ignore_errors=True)
        return dest / "tools" / "status" / "build.py"
    except (subprocess.SubprocessError, OSError, tarfile.TarError) as e:
        print(f"status build: origin/main's code not extracted, building with this checkout's: {e}", file=sys.stderr)
        return None


def publish(out: Path) -> int:
    """Run the publish command on `out` under PUBLISH_LOCK; with none configured, say once that the build is local."""
    cmd = os.environ.get(PUBLISH_ENV, "").strip()
    if not cmd:
        if not NOTED.exists():
            print(f"status build: built locally in {out}; nothing is published while {PUBLISH_ENV} is unset "
                  "(this note is shown once)", file=sys.stderr)
            NOTED.parent.mkdir(parents=True, exist_ok=True)
            NOTED.touch()
        return 0
    PUBLISH_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with PUBLISH_LOCK.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("status build: the last publish is still going; skipped this one", file=sys.stderr)
            return 0
        rc = subprocess.run(["bash", "-c", cmd], env={**os.environ, "PORTAL_OUT": str(out)}).returncode
    if rc:
        print(f"status build: the publish command exited {rc}", file=sys.stderr)
    return rc


def serve(out: Path, port: int) -> int:
    """Serve `out` on 127.0.0.1 only, until interrupted."""
    if not (out / "index.html").is_file():
        print(f"status build: nothing built in {out}; run make portal first", file=sys.stderr)
        return 1
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(out))
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    except OSError as e:
        print(f"status build: cannot serve on 127.0.0.1:{port}: {e}; pick another with PORT=", file=sys.stderr)
        return 1
    with httpd:
        print(f"serving {out} at http://127.0.0.1:{port}/ (Ctrl-C stops)", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Build, serve or publish the status portal.")
    ap.add_argument("out", type=Path, nargs="?", default=DEFAULT_OUT)
    ap.add_argument("--from-checkout", action="store_true", help="pages and code from this checkout; never publishes")
    ap.add_argument("--no-sample", action="store_true", help="do not take and log a host-load sample")
    ap.add_argument("--no-publish", action="store_true", help="build only, whatever the publish setting")
    ap.add_argument("--serve", action="store_true", help="serve OUT on 127.0.0.1 instead of building")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--this-code", action="store_true", help=argparse.SUPPRESS)   # set by the re-run from origin/main
    args = ap.parse_args(argv)
    out = args.out.expanduser().resolve()
    if args.serve:
        return serve(out, args.port)
    if not (args.from_checkout or args.this_code):
        fetch_if_due()
        code = main_code()
        if code and code.resolve() != Path(__file__).resolve():
            env = {**os.environ, events.REPO_ENV: str(REPO)}
            rc = subprocess.run([sys.executable, str(code), str(out), "--this-code", "--no-publish"] +
                                (["--no-sample"] if args.no_sample else []), env=env).returncode
            if rc == 0:
                return 0 if args.no_publish else publish(out)
            print(f"status build: origin/main's code exited {rc}; building with this checkout's, without a sample",
                  file=sys.stderr)
            args.no_sample = True           # the failed run may have logged this minute's sample already
    build(out, args.from_checkout, not args.no_sample)
    if args.from_checkout or args.no_publish:
        return 0
    return publish(out)


if __name__ == "__main__":
    sys.exit(main())
