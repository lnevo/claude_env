#!/usr/bin/env python3
"""The one guard: stops the git and shell mistakes that cost other sessions their work.

It reads the PreToolUse payload of Bash and of the edit tools, and blocks with exit 2 and a line that says what to do
instead. RULES lists everything it blocks. It catches an honest mistake; a command disguised on purpose gets through,
and GitHub's branch protection is the real wall around main. A line it cannot parse, or its own failure, lets the
call go on.

Runs on Python 3.9, macOS's own.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys

RULES = {
    "push-to-main": ("A push to main skips the pull request and its check.", "make ready, then make land PR=<n>"),
    "force-push": ("A force-push can drop commits others have fetched.", "add a new commit and push that"),
    "admin-merge": ("An admin merge skips the required check.", "make land PR=<n>"),
    "main-checkout": (
        "The main checkout is shared and stays on main.",
        "make wt TOPIC=<topic>, and work in .claude/worktrees/<topic>/",
    ),
    "subagent-land": ("The lead session lands pull requests.", "report the PR number to the lead"),
    "kill-by-name": (
        "A name also stops other sessions' programs.",
        "kill <pid> (pgrep -fl <your worktree> lists yours)",
    ),
}
PREFIXES = {"sudo", "env", "command", "time", "nohup", "exec", "if", "then", "else", "do", "while", "until", "!", "{"}
SEPARATOR = re.compile(r"^[();<>|&\n]+$")
HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?^\s*\2[ \t]*$", re.S | re.M)
# git's own options that take a value, before the subcommand
GIT_VALUE_OPTIONS = {"-c", "--git-dir", "--work-tree", "--namespace"}
PUSH_VALUE_OPTIONS = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
# pkill limited to one parent, process group, session or pid file
PKILL_LIMIT = re.compile(r"-[PgsF]\d*|--(parent|pgroup|session|pidfile)(=.*)?")


def git(folder: str, *args: str) -> str:
    """git's answer, or an empty string where git fails."""
    done = subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True, timeout=10)
    return done.stdout.strip() if done.returncode == 0 else ""


def git_dirs(folder: str) -> tuple[str, str]:
    """(this checkout's git folder, the repo's shared one), or two empty strings outside a repo."""
    lines = git(folder, "rev-parse", "--absolute-git-dir", "--git-common-dir").splitlines()
    if len(lines) != 2:
        return "", ""
    return os.path.realpath(lines[0]), os.path.realpath(os.path.join(folder, lines[1]))


def in_project(folder: str) -> bool:
    shared = git_dirs(folder)[1]
    return bool(shared) and shared == git_dirs(os.environ.get("CLAUDE_PROJECT_DIR") or folder)[1]


def is_main_checkout(folder: str) -> bool:
    """The project's shared checkout. A new repo with no origin/main yet, and a cloud session's own clone, are not one."""
    own, shared = git_dirs(folder)
    if not own or own != shared or os.environ.get("CLAUDE_CODE_REMOTE") == "true" or not in_project(folder):
        return False
    return has_main(folder)


def has_main(folder: str) -> bool:
    """Whether the project is on GitHub yet; until then its first commit and push go straight to main."""
    return bool(git(folder, "rev-parse", "--verify", "--quiet", "origin/main"))


def commands(line: str) -> list[list[str]]:
    """The line's plain commands as word lists, and each parenthesis as a list of its own.

    Here-document bodies and comment lines are left out.
    """
    line = HEREDOC.sub(r"\3", line.replace("\\\n", " "))
    line = re.sub(r"^\s*#.*$", "", line, flags=re.M)
    lexer = shlex.shlex(line, posix=True, punctuation_chars="();<>|&\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    found: list[list[str]] = [[]]
    for word in lexer:
        if SEPARATOR.match(word):
            found += [[mark] for mark in word if mark in "()"]
            found.append([])
        else:
            found[-1].append(word)
    return [plain for plain in map(strip_prefixes, found) if plain]


def strip_prefixes(words: list[str]) -> list[str]:
    while words and (words[0] in PREFIXES or re.match(r"^\w+=", words[0])):
        words = words[1:]
    return words


def check_push(args: list[str], folder: str) -> str | None:
    refs = []
    skip = False
    for arg in args:
        if skip:
            skip = False
        elif arg in PUSH_VALUE_OPTIONS:
            skip = True
        elif arg.startswith("--force") or arg == "--mirror" or re.match(r"^-[a-z]*f", arg):
            return "force-push"
        elif arg in ("--all", "--branches"):
            return "push-to-main"
        elif not arg.startswith("-"):
            refs.append(arg)
    specs = refs[1:] or ([] if "--tags" in args else ["HEAD"])
    if any(spec.startswith("+") for spec in specs):
        return "force-push"
    for spec in specs:
        target = spec.split(":")[-1]
        if target in ("HEAD", "@"):
            target = git(folder, "branch", "--show-current")
        if target in ("main", "refs/heads/main") and has_main(folder):
            return "push-to-main"
    return None


def moves_off_main(verb: str, args: list[str], folder: str) -> bool:
    """Whether git switch or git checkout leaves main. Restoring files passes."""
    if "--" in args or "main" in args[:1]:
        return False
    if verb == "switch" or any(re.match(r"^(-[bB]|--orphan|--detach|-d$)", arg) for arg in args):
        return True
    names = [arg for arg in args if not arg.startswith("-")]
    if len(names) != 1 or os.path.exists(os.path.join(folder, names[0])):
        return False
    return any(git(folder, "rev-parse", "--verify", "--quiet", ref) for ref in (names[0], f"origin/{names[0]}"))


def check_git(args: list[str], folder: str) -> str | None:
    while args and args[0].startswith("-"):
        if args[0] == "-C" and len(args) > 1:
            folder = os.path.join(folder, os.path.expanduser(args[1]))
        args = args[2:] if args[0] == "-C" or args[0] in GIT_VALUE_OPTIONS else args[1:]
    if not args or not in_project(folder):
        return None
    verb, args = args[0], args[1:]
    if verb == "push":
        return check_push(args, folder)
    if verb == "commit" or (verb in ("switch", "checkout") and moves_off_main(verb, args, folder)):
        return "main-checkout" if is_main_checkout(folder) else None
    return None


def check_command(words: list[str], folder: str, subagent: bool) -> str | None:
    program, args = os.path.basename(words[0]), words[1:]
    if program == "git":
        return check_git(args, folder)
    if program == "gh" and args[:2] == ["pr", "merge"]:
        return "admin-merge" if "--admin" in args else "subagent-land" if subagent else None
    if program == "gh" and args[:2] == ["pr", "checkout"]:
        return "main-checkout" if is_main_checkout(folder) else None
    if program == "make" and "land" in args and subagent:
        return "subagent-land"
    if program == "killall" or (program == "pkill" and not any(PKILL_LIMIT.fullmatch(arg) for arg in args)):
        return "kill-by-name"
    return None


def check_bash(line: str, folder: str, subagent: bool) -> str | None:
    outer = []  # the folder outside each open parenthesis
    for words in commands(line):
        if words == ["("]:
            outer.append(folder)
            continue
        if words == [")"]:
            folder = outer.pop() if outer else folder
            continue
        if words[0] == "cd":
            folder = os.path.join(folder, os.path.expanduser(words[1] if len(words) > 1 else "~"))
            continue
        rule = check_command(words, folder, subagent)
        if rule:
            return rule
    return None


def check_edit(path: str, folder: str) -> str | None:
    """Blocks an edit of a file git tracks or would track in the main checkout. Ignored files pass."""
    real = os.path.realpath(os.path.join(folder, os.path.expanduser(path)))
    parent = os.path.dirname(real)
    while not os.path.isdir(parent):
        parent = os.path.dirname(parent)
    if not is_main_checkout(parent) or real.startswith(git_dirs(parent)[1] + os.sep):
        return None
    ignored = subprocess.run(["git", "-C", parent, "check-ignore", "-q", "--", real], capture_output=True, timeout=10)
    return None if ignored.returncode == 0 else "main-checkout"


def decide(data: dict) -> str | None:
    tool_input = data.get("tool_input") or {}
    folder = data.get("cwd") or os.getcwd()
    if data.get("tool_name") == "Bash":
        try:
            return check_bash(tool_input.get("command") or "", folder, bool(data.get("agent_id")))
        except ValueError:  # an unbalanced quote: bash will say so itself
            return None
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    return check_edit(path, folder) if path else None


def main() -> int:
    try:
        rule = decide(json.load(sys.stdin))
    except Exception as exc:  # noqa: BLE001 - a broken guard says so and stays out of the way
        print(json.dumps({"systemMessage": f"guard.py failed and checked nothing: {exc!r}"}))
        return 0
    if not rule:
        return 0
    why, instead = RULES[rule]
    print(f"BLOCKED ({rule}): {why}\nDo instead: {instead}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
