#!/usr/bin/env python3
"""PreToolUse hook for Bash, in every session: stop or question the shell commands AGENTS.md rules out.

Blocks (exit 2, the reason on stderr, opening with the rule's name in brackets):
- a commit on main, or a push to main (an explicit refspec, or a bare push while on main);
- any force-push (--force*, -f, a +refspec), and a push of --all or --mirror;
- `gh pr merge --admin`, which would skip the required check;
- `gh pr merge --auto` while the land queue holds a live ticket (auto_merge_problem): beside other sessions merges
  go one at a time through `make land`. A queue that cannot be read blocks;
- in the main checkout of a repo that uses agent worktrees (it holds tools/agent/worktrees.py): any commit, and any
  `git switch`/`checkout` to a branch other than main. Restoring files (after `--`, or existing paths) passes;
- optional, the forbidden-text check: a commit, tag, note, PR, issue, comment, review or release whose command text
  or body file holds a forbidden word. Words are matched by fingerprint (FORBIDDEN_HELP), so the repo never spells
  them out. Configured but unreadable, it blocks;
- optional, the live lock: while its flag file is set (or CLAUDE_GUARD_LIVE=1, for tests; 0 clears it), what the
  config lists as reaching the live systems: programs, command patterns, make targets, and ssh to a listed host
  that touches what REMOTE_TOUCH names or opens a shell. An ssh target the text does not show (a variable, xargs'
  `{}`) counts as a listed host. A line the parser cannot split that names a listed host is blocked.

Asks first (permissionDecision "ask") for a command matching the config's `ask_patterns`, the outward-facing ones.

Every command the line runs counts, as shell_parse.py finds them: behind `$(...)`, backticks, xargs, find -exec, a
shell's -c text and wrappers such as env, timeout or sudo. `cd` and `git -C` are tracked so each git command is
judged in its own directory. Pushes and commits in another repo (a submodule, another clone) pass: its shared git folder is
compared with CLAUDE_PROJECT_DIR's, so the project's own worktrees count as the project.

Configuration: tools/agent/guard_config.json beside the repo's hooks (CLAUDE_GUARD_CONFIG names another file). A
missing file gives DEFAULTS, which turn the optional checks off; the keys are those of DEFAULTS.

This is a guardrail against mistakes, not a security boundary: it reads the command text, so a script that pushes
or publishes is not seen. It fails closed: an error inside the guard, or a config file that cannot be read, blocks
the command ("guard error").
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:        # loaded by path from edit_guard.py, subagent_guard.py and the tests
    sys.path.insert(0, HERE)
import shell_parse  # noqa: E402
from block_log import log_block  # noqa: E402
from shell_parse import SimpleCommand, base  # noqa: E402

ROOT = os.path.realpath(os.path.join(HERE, "..", ".."))
CONFIG_ENV = "CLAUDE_GUARD_CONFIG"
CONFIG_FILE = os.path.join(ROOT, "tools", "agent", "guard_config.json")
LIVE_ENV, LIVE_FLAG_ENV, QUEUE_ENV = "CLAUDE_GUARD_LIVE", "CLAUDE_GUARD_LIVE_FLAG", "CLAUDE_LAND_QUEUE"
# ssh remote text that touches services or opens a shell; the config's live_lock.remote_touch replaces it.
REMOTE_TOUCH = (r"\breboot\b|\bshutdown\b|\bsystemctl\b|\bservice\b|\bkill(all)?\b|\bpkill\b|\bdocker\b|\bpython"
                r"|(?<![.\w-])(ba|z|da|k)?sh\b|\bsudo\b|\brm\b")
DEFAULTS: dict[str, object] = {
    # [{"pattern": regex over the whole line, "reason": text}] (or plain regex strings): ask before these run.
    "ask_patterns": [],
    # A file of "<words> <sha256>" lines, relative to the repo root (FORBIDDEN_HELP); null turns the check off.
    "forbidden_fingerprints": None,
    "live_lock": {
        "flag_file": "~/.claude_env_live",   # set: the live systems are in use (CLAUDE_GUARD_LIVE_FLAG names another)
        "hosts": [],                          # ssh host names that reach the live systems
        "host_env": [],                       # environment variables whose values are such host names
        "programs": [],                       # program names (deploy or service scripts) that reach them
        "patterns": [],                       # regexes over one command's words, joined by spaces
        "make_targets": [],                   # make targets that reach them
        "remote_touch": REMOTE_TOUCH,
    },
    "subagent": {                             # subagent_guard.py: names blocked on top of its built-in ones
        "blocked_programs": [],               # program names (publish or deploy scripts)
        "blocked_prefixes": [],               # program name prefixes
        "blocked_make": [],                   # make target prefixes
        "ssh_read_only": True,                # false blocks every ssh by a subagent
    },
    "land_queue": {
        "dir": "/tmp/claude_env-land-queue",  # NNNNNN.json tickets (tools/agent/land_queue.py); CLAUDE_LAND_QUEUE names another
        "ceiling_s": 3 * 3600,                # a ticket older than this holds no place, though its PID lives
    },
}
FORBIDDEN_HELP = ("one line per forbidden word or phrase: its number of words, a space, and the sha256 of its "
                  "words lower-cased and joined by one space (python3 .claude/hooks/main_guard.py --fingerprint TEXT)")
NEW_WORKTREE = "python3 tools/agent/worktrees.py new <topic> (make wt TOPIC=<topic>)"
WORKTREE_TOOL = os.path.join("tools", "agent", "worktrees.py")
LAND = "make land PR=N"
GIT_VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--exec-path"}
GH_VALUE_OPTS = {"-R", "--repo"}    # gh options before the verbs that take the next word as their value
FILE_FLAGS = ("-F", "--file", "--body-file", "--notes-file")
SSH_VALUE_OPTS = {"-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-l", "-m", "-O", "-o", "-p", "-Q",
                  "-R", "-S", "-W", "-w"}
UNSHOWN = re.compile(r"[$`{}*?\[]")                # an ssh target the text does not spell out
NEW_BRANCH = {"-b", "-B", "-c", "-C", "--create", "--force-create", "--orphan"}


class ConfigError(ValueError):
    """The guard config file exists but cannot be read as a JSON object."""


@dataclass(frozen=True)
class Block:
    """A refusal: the rule it falls under (block_log's rule) and the message for the agent."""
    rule: str
    message: str

    def text(self) -> str:
        return f"Blocked ({self.rule}): {self.message}"


@dataclass(frozen=True)
class LiveFlag:
    """The live lock's flag file fields (key=value lines: by, since, reason)."""
    by: str = "?"
    since: str = ""
    reason: str = ""


# --- config -------------------------------------------------------------------------------------------------------

def load_config() -> dict:
    """DEFAULTS with the config file's keys laid over them (one level deep for the nested tables)."""
    path = os.environ.get(CONFIG_ENV) or CONFIG_FILE
    try:
        with open(path, encoding="utf-8") as f:
            loaded = json.load(f)
    except FileNotFoundError:
        loaded = {}
    except (OSError, ValueError) as err:
        raise ConfigError(f"{path}: {err}") from err
    if not isinstance(loaded, dict):
        raise ConfigError(f"{path}: not a JSON object")
    merged: dict = {}
    for key, default in DEFAULTS.items():
        value = loaded.get(key, default)
        merged[key] = {**default, **value} if isinstance(default, dict) and isinstance(value, dict) else value
    return merged


# --- git and gh words ---------------------------------------------------------------------------------------------

def git(cwd: str, *args: str) -> str:
    """git's output in `cwd`, or "" when git fails or cannot start."""
    try:
        done = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def git_call(words: Sequence[str]) -> tuple[str | None, str, list[str]] | None:
    """For a git command: (the -C folders joined, or None; the subcommand; its arguments). None for anything else."""
    if not words or base(words[0]) != "git":
        return None
    i, where = 1, None
    while i < len(words) and words[i].startswith("-"):
        if words[i] in GIT_VALUE_OPTS and i + 1 < len(words):
            if words[i] == "-C":
                where = os.path.join(where, words[i + 1]) if where else words[i + 1]
            i += 2
        else:
            i += 1
    return (where, words[i], list(words[i + 1:])) if i < len(words) else None


def gh_verbs(words: Sequence[str]) -> tuple[list[str], list[str]]:
    """For a gh command: (its first two verbs, the words after them); ([], []) for anything else."""
    if not words or base(words[0]) != "gh":
        return [], []
    rest, i, verbs = list(words[1:]), 0, []
    while i < len(rest) and len(verbs) < 2:
        if rest[i] in GH_VALUE_OPTS:
            i += 2
            continue
        if not rest[i].startswith("-"):
            verbs.append(rest[i])
        i += 1
    return verbs, rest[i:]


def commands_of(command: str) -> list[SimpleCommand]:
    """Every command the line runs; a line the parser cannot split is read by the rough split, quotes stripped."""
    try:
        return shell_parse.simple_commands(command)
    except shell_parse.TooDeep:
        raise
    except shell_parse.ParseError:
        return [SimpleCommand(tuple(w.strip("\"'") for w in c.words), c.assigned, c.stdin, c.from_input)
                for c in shell_parse.rough_commands(command)]


# --- the main checkout --------------------------------------------------------------------------------------------

def main_checkout(target: str) -> bool:
    """True when `target` is in the main checkout (not a worktree) of a repo using agent worktrees."""
    git_dir = git(target, "rev-parse", "--absolute-git-dir")
    common = git(target, "rev-parse", "--git-common-dir")  # relative to target on some gits
    if not git_dir or not common:
        return False
    common = os.path.join(target, common) if not os.path.isabs(common) else common
    if os.path.realpath(git_dir) != os.path.realpath(common):
        return False
    top = git(target, "rev-parse", "--show-toplevel")
    return bool(top) and os.path.exists(os.path.join(top, WORKTREE_TOOL))


def switch_problem(target: str, sub: str, args: Sequence[str]) -> str | None:
    """A git switch/checkout that would move the main checkout off main, or None. Allowed: main itself, and
    restoring files (after `--`, or names that are all existing paths)."""
    if "--" in args:
        return None
    if any(a in NEW_BRANCH or a == "--detach" for a in args):
        return "a new branch"
    names = [a for a in args if a == "-" or not a.startswith("-")]
    if not names or names == ["main"]:
        return None
    if sub == "checkout" and names[0] != "-" and all(os.path.exists(os.path.join(target, n)) for n in names):
        return None
    return f"a {sub} to {names[0]}"


def common_dir(target: str) -> str:
    """The repo's shared git folder, the same for its main checkout and every worktree; "" outside a repo."""
    common = git(target, "rev-parse", "--git-common-dir")
    return os.path.realpath(os.path.join(target, common)) if common else ""


def in_project(target: str, project: str) -> bool:
    """False when `target` is in a different repo from `project` (a submodule or another clone). A worktree of the
    project is the project: they share one git folder."""
    here = common_dir(target)
    return not (here and project and here != common_dir(project))


def on_main(target: str, branched: bool) -> bool:
    """True when `target` is on main and no earlier step of the line left it."""
    return not branched and git(target, "symbolic-ref", "--short", "HEAD") == "main"


def push_problem(target: str, args: Sequence[str], branched: bool, from_input: bool) -> str | None:
    """The rule a push breaks (force-push, push of every branch, push to main), or None. A push whose refs come
    from xargs' or find's input may name main, so it counts as a push to main."""
    if any(a.startswith("--force") or re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", a) for a in args):
        return "force-push"
    refs = [a for a in args if not a.startswith("-")][1:]
    if any(a.startswith("+") for a in refs):
        return "force-push"
    if any(a in ("--all", "--mirror") for a in args):
        return "push of every branch"
    if any(r.split(":")[-1] in ("main", "refs/heads/main") for r in refs):
        return "push to main"
    if from_input and (not refs or any("{}" in r for r in refs)):
        return "push to main"
    if on_main(target, branched) and (not refs or any(r.split(":")[-1] == "HEAD" for r in refs)):
        return "push to main"
    return None


def git_problem(call: tuple[str | None, str, list[str]], cmd: SimpleCommand, cwd: str, project: str,
                branched: bool) -> Block | None:
    where, sub, args = call
    target = os.path.join(cwd, where) if where else cwd
    if sub in ("commit", "switch", "checkout") and main_checkout(target):
        what = "a commit" if sub == "commit" else switch_problem(target, sub, args)
        if what:
            return Block("main checkout", f"{what} in the main checkout, which stays on main. Work in your own "
                                          f"worktree: {NEW_WORKTREE} (AGENTS.md).")
    if sub in ("push", "commit") and in_project(target, project):
        rule = push_problem(target, args, branched, cmd.from_input) if sub == "push" else \
            "commit on main" if on_main(target, branched) else None
        if rule:
            return Block(rule, "use a branch of your own and a PR (AGENTS.md).")
    return None


# --- forbidden text -----------------------------------------------------------------------------------------------

def fingerprint(text: str) -> tuple[int, str]:
    """(number of words, sha256) of `text` as the forbidden-text check compares it."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    return len(words), hashlib.sha256(" ".join(words).encode()).hexdigest()


def load_fingerprints(config: Mapping) -> set[tuple[int, str]] | None:
    """The configured fingerprints, or None when the check is off. Raises when it is on but cannot be read."""
    name = config.get("forbidden_fingerprints")
    if not name:
        return None
    with open(os.path.join(ROOT, str(name)), encoding="utf-8") as f:
        rows = [line.split() for line in f if line.strip() and not line.lstrip().startswith("#")]
    found = {(int(n), digest.lower()) for n, digest in rows}
    if not found or any(n < 1 for n, _digest in found):
        raise ValueError(f"{name} holds no fingerprints ({FORBIDDEN_HELP})")
    return found


def holds_forbidden(text: str, prints: set[tuple[int, str]]) -> bool:
    words = re.findall(r"[a-z0-9]+", text.lower())
    for n in {n for n, _digest in prints}:
        for i in range(len(words) - n + 1):
            if (n, hashlib.sha256(" ".join(words[i:i + n]).encode()).hexdigest()) in prints:
                return True
    return False


def publishes(words: Sequence[str]) -> bool:
    """A commit, tag, note, PR, issue, comment, review or release."""
    call = git_call(words)
    if call:
        return call[1] in ("commit", "tag") or (call[1] == "notes" and bool(set(call[2]) & {"add", "append", "edit"}))
    verbs, _rest = gh_verbs(words)
    return (verbs[:1] in (["pr"], ["issue"]) and verbs[1:] in (["create"], ["edit"], ["comment"], ["review"])) or \
        (verbs[:1] == ["release"] and verbs[1:] in (["create"], ["edit"]))


def file_values(words: Sequence[str]) -> Iterator[str]:
    """Values given to -F / --body-file style flags, as separate words, --flag=value or -Fvalue."""
    for i, word in enumerate(words):
        for flag in FILE_FLAGS:
            if word == flag and i + 1 < len(words):
                yield words[i + 1]
            elif flag.startswith("--") and word.startswith(flag + "="):
                yield word[len(flag) + 1:]
            elif flag == "-F" and word.startswith("-F") and len(word) > 2 and not word.startswith("--"):
                yield word[2:]


def forbidden_problem(command: str, words: Sequence[str], cwd: str, config: Mapping) -> Block | None:
    try:
        prints = load_fingerprints(config)
    except Exception as err:  # noqa: BLE001 - a check that cannot load blocks publishing
        return Block("forbidden text", f"the forbidden-text check could not load ({type(err).__name__}: {err}).")
    if prints is None:
        return None
    if holds_forbidden(command, prints):
        return Block("forbidden text", "the command text holds a forbidden word (tools/agent/guard_config.json, "
                                       "forbidden_fingerprints). Reword it.")
    for value in file_values(words):
        if value == "-":
            continue
        try:
            with open(os.path.join(cwd, os.path.expanduser(value)), encoding="utf-8", errors="ignore") as f:
                if holds_forbidden(f.read(), prints):
                    return Block("forbidden text", f"{value} holds a forbidden word. Reword it.")
        except OSError:
            pass
    return None


# --- the line's repo rules ----------------------------------------------------------------------------------------

def repo_problem(command: str, cwd: str, project: str, config: Mapping | None = None) -> Block | None:
    """The first command in `command` that breaks a repo rule: git, admin merge, forbidden text."""
    config = config if config is not None else load_config()
    branched = False  # an earlier step of this line left main
    for cmd in commands_of(command):
        words = cmd.words
        if not words:
            continue
        if base(words[0]) == "cd":
            target = words[1] if len(words) > 1 else "~"
            if target != "-":
                cwd = os.path.join(cwd, os.path.expanduser(target))
            continue
        call = git_call(words)
        if call and call[1] in ("checkout", "switch") and set(call[2]) & NEW_BRANCH:
            found = git_problem(call, cmd, cwd, project, branched)
            branched = True
        elif call:
            found = git_problem(call, cmd, cwd, project, branched)
        else:
            found = None
        verbs, rest = gh_verbs(words)
        if not found and verbs == ["pr", "merge"] and "--admin" in rest:
            found = Block("admin merge", "an admin merge skips the required check. That override is the owner's.")
        if not found and publishes(words):
            found = forbidden_problem(command, words, os.path.join(cwd, call[0]) if call and call[0] else cwd,
                                      config)
        if found:
            return found
    return None


# --- auto-merge beside the land queue -----------------------------------------------------------------------------

def auto_merge(cmd: SimpleCommand) -> bool:
    """True for `gh [-R REPO] pr merge ... --auto` (or `--auto=VALUE`, VALUE not false or 0)."""
    verbs, rest = gh_verbs(cmd.words)
    return verbs == ["pr", "merge"] and any(
        w == "--auto" or (w.startswith("--auto=") and w[7:].lower() not in ("false", "0")) for w in rest)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def live_tickets(config: Mapping) -> list[str]:
    """The land queue's tickets that hold their place: NNNNNN.json files (tools/agent/land_queue.py writes them) whose "pid" is alive and whose
    "since" (epoch seconds, optional) is within ceiling_s. A missing folder holds none; a ticket that cannot be
    read raises."""
    queue = config["land_queue"]
    folder = Path(os.environ.get(QUEUE_ENV) or str(queue["dir"]))
    if not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.glob("[0-9]*.json")):
        ticket = json.loads(path.read_text(encoding="utf-8"))
        since = ticket.get("since")
        if not alive(int(ticket["pid"])) or (since is not None and time.time() - float(since) > queue["ceiling_s"]):
            continue
        found.append(f"ticket {int(path.stem)} (PR #{ticket.get('pr', '?')}, {ticket.get('session', '?')})")
    return found


def auto_merge_problem(command: str, config: Mapping) -> Block | None:
    """Why a `gh pr merge --auto` in `command` must wait, or None: the land queue holds a live ticket."""
    if not any(auto_merge(c) for c in commands_of(command)):
        return None
    try:
        tickets = live_tickets(config)
    except Exception as err:  # noqa: BLE001 - a queue the guard cannot read blocks the auto-merge
        why = f"the land queue could not be read ({type(err).__name__}: {err})"
    else:
        if not tickets:
            return None
        why = f"the land queue holds {len(tickets)} live ticket(s): {'; '.join(tickets)}"
    return Block("auto-merge beside the land queue",
                 f"gh pr merge --auto while {why}. Beside other sessions merges go one at a time: use {LAND} "
                 "(.claude/skills/coordinate/).")


# --- the live lock ------------------------------------------------------------------------------------------------

def live_flag(config: Mapping) -> LiveFlag | None:
    """The live lock's flag when it is set, else None. A flag file that cannot be read counts as set."""
    forced = os.environ.get(LIVE_ENV)
    if forced in ("0", "1"):
        return LiveFlag(by="test") if forced == "1" else None
    path = os.path.expanduser(os.environ.get(LIVE_FLAG_ENV) or str(config["live_lock"]["flag_file"] or ""))
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return None
    except OSError:
        return LiveFlag(reason="the flag file cannot be read")
    fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    return LiveFlag(by=fields.get("by", "?"), since=fields.get("since", ""), reason=fields.get("reason", ""))


def live_hosts(lock: Mapping) -> frozenset[str]:
    names = [*lock["hosts"], *(os.environ.get(k, "") for k in lock["host_env"])]
    return frozenset(n.split("@")[-1].lower() for n in names if n)


def names_host(text: str, hosts: frozenset[str]) -> bool:
    """True when a listed host's name stands in `text` as a word of its own."""
    return any(re.search(r"(?<![\w.-])" + re.escape(h) + r"(?![\w-]|\.\w)", text, re.I) for h in hosts)


def ssh_problem(cmd: SimpleCommand, args: list[str], hosts: frozenset[str], touch: str, line: str) -> str | None:
    """An ssh command to a listed host that touches what `touch` names or opens a shell, or None."""
    i, target = 0, ""
    while i < len(args):
        if args[i] in SSH_VALUE_OPTS:
            i += 2
        elif args[i].startswith("-"):
            i += 1
        else:
            target = args[i]
            break
    host = re.sub(r"^ssh://|:\d+$", "", target).split("@")[-1].lower()
    unshown = (cmd.from_input and (not target or "{}" in target)) or bool(UNSHOWN.search(host))
    if not (unshown or host in hosts):
        return None
    where = target or "a host from xargs' input"
    remote = " ".join(args[i + 1:]) if target else ""
    if cmd.from_input and not remote:
        return f"an ssh command to {where} whose remote command comes from xargs' input"
    if not remote and not cmd.from_input:
        return f"an ssh shell on {where}"
    if re.search(touch, "\n".join((remote, cmd.stdin, line if cmd.from_input else "")), re.I):
        return f"an ssh command to {where} that touches the live system"
    return None


def live_control(cmd: SimpleCommand, lock: Mapping, hosts: frozenset[str], line: str) -> str | None:
    """What this command reaches on the live systems, as the config lists them, or None."""
    if not cmd.words:
        return None
    head, args = base(cmd.words[0]), list(cmd.words[1:])
    if head in lock["programs"]:
        return head
    joined = " ".join(cmd.words)
    pattern = next((p for p in lock["patterns"] if re.search(p, joined)), None)
    if pattern:
        return f"{joined[:80]} (live_lock pattern {pattern!r})"
    if head == "make" and set(args) & set(lock["make_targets"]):
        return f"make {' '.join(sorted(set(args) & set(lock['make_targets'])))}"
    if head == "ssh":
        return ssh_problem(cmd, args, hosts, lock["remote_touch"], line)
    if re.search(r"[$`]", cmd.words[0]):         # a program the text does not show may be ssh
        rest = " ".join(args)
        if names_host(rest, hosts) and re.search(lock["remote_touch"], rest, re.I):
            return f"{cmd.words[0]}, a program the guard cannot see, aimed at a listed host"
    return None


def live_problem(command: str, config: Mapping) -> Block | None:
    flag = live_flag(config)
    if flag is None:
        return None
    lock = config["live_lock"]
    hosts = live_hosts(lock)
    try:
        commands = shell_parse.simple_commands(command)
    except shell_parse.TooDeep:
        commands, what = [], "a command nested too deep for the guard to read"
    except shell_parse.ParseError as err:
        what = f"a command the guard cannot split ({err}) that names a listed host" if names_host(command, hosts) \
            else None
        commands = [] if what else shell_parse.rough_commands(command)
    else:
        what = None
    for cmd in commands:
        what = what or live_control(cmd, lock, hosts, command)
    if not what:
        return None
    since = f", since {flag.since}" if flag.since else ""
    reason = f": {flag.reason}" if flag.reason else ""
    return Block("live lock", f"{what} must wait: the live lock is set (by {flag.by}{since}{reason}). Ask the "
                              "owner, or wait for the lock to clear.")


# --- the hook -----------------------------------------------------------------------------------------------------

def ask_reason(command: str, config: Mapping) -> str | None:
    for entry in config["ask_patterns"]:
        pattern, reason = (entry, None) if isinstance(entry, str) else (entry["pattern"], entry.get("reason"))
        if re.search(pattern, command, re.S):
            return reason or f"This command matches the ask pattern {pattern!r} (tools/agent/guard_config.json)."
    return None


def judge(data: Mapping) -> tuple[Block | None, str | None]:
    """(the block, or None; the ask reason, or None) for one hook payload."""
    command = data.get("tool_input", {}).get("command", "") or ""
    cwd = data.get("cwd") or os.getcwd()
    project = os.environ.get("CLAUDE_PROJECT_DIR", cwd)
    config = load_config()
    found = repo_problem(command, cwd, project, config) or auto_merge_problem(command, config) or \
        live_problem(command, config)
    return found, None if found else ask_reason(command, config)


def main() -> int:
    if sys.argv[1:2] == ["--fingerprint"]:
        n, digest = fingerprint(" ".join(sys.argv[2:]))
        print(n, digest)
        return 0
    data: object = {}
    try:
        data = json.load(sys.stdin)
        found, ask = judge(data)
    except Exception as err:  # noqa: BLE001 - a broken guard blocks rather than waves the command through
        found, ask = Block("guard error", f"the guard failed ({type(err).__name__}: {err}). Fix "
                                          ".claude/hooks/main_guard.py or its config."), None
    if found:
        print(found.text(), file=sys.stderr)
        log_block(data, "main_guard", lambda: found.rule)
        return 2
    if ask:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                                 "permissionDecisionReason": ask}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
