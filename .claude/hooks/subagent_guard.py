#!/usr/bin/env python3
"""PreToolUse hook for Bash, wired from each agent's frontmatter (`hooks: PreToolUse: Bash`), so the main session
is not affected: block a subagent's shell commands that write to git or GitHub, ship, deploy or publish.

It matches programs by name in each command the line runs, as shell_parse.py finds them (behind `$(...)`,
backticks, a shell's -c text, find -exec and wrappers such as timeout, sudo, env, xargs or if), so searching for
these names still works: `grep push` passes, `timeout 5 git push` does not.

Blocked: every git write (BLOCKED_GIT, GIT_WRITING), every gh write (GH_WRITING, `gh api` with a method or fields),
scp, rsync, `make deploy*`, `make land` and `make triage` (the coordinator's), and the programs, name prefixes and
make targets the config lists (tools/agent/guard_config.json: `subagent.blocked_programs`, `blocked_prefixes`,
`blocked_make`, and the live lock's `programs` and `make_targets`), behind any interpreter or wrapper.

`make ready` (tools/agent/ready.py) is how a subagent commits, pushes and opens its PR. It passes only with the
variables in READY_VARS (or, called directly, the options in READY_OPTIONS) and no assignments in front. The hook
reads the command line only, so the git and gh calls ready.py makes as its children are not checked here; ready.py
holds their rules. `make sync-main` (tools/agent/sync_main.py) is how a subagent merges origin/main into its own
branch; it passes only as `make sync-main`, with CONTINUE=1 or ABORT=1 at most, or as the script with `--continue`,
`--abort` or `--help`, and no assignments in front.

`ssh` is allowed when it only reads (`subagent.ssh_read_only`, on by default; off blocks every ssh). The remote
command may hold only plain characters (REMOTE_TEXT: no quotes, `=`, `$`, `&`, backslash, redirect or grouping), and
each part must be a bare program name from READ_ONLY, or one from READ_ONLY_SUB with its subcommand first.

An interpreter's code is read for what acts (inline_acts): its arguments and the heredoc bodies it reads on stdin.

Variables: a `$NAME` or `${NAME}` is replaced by the value a plain `NAME=value` earlier in the same line gives it
(an unquoted value is split into words), and the command is checked as it would run. Only an assignment in the
top-level sequence counts (shell_parse's `sets_line`), and only for the commands after it (not after `&&`: when
the left side fails the name keeps a value the line does not show). In the body of a `for` loop over literal
SAFE_VALUE words the name takes each word, but not in text a shell reads again (`bash -c`, eval). A command is
checked with every combination of its loop names' words (MAX_COMBINATIONS at most, past which it blocks), and any
one that blocks blocks the line. A name counts as resolved only when that assignment or `for` header is the one
place the line names it, and its value holds only SAFE_VALUE characters. Any other expansion is unresolved: it
blocks the command when it stands in the program word or in a command the guard reads the arguments of
(EXPANSION_GUARDED, the interpreters and the blocked programs). Quoted `'$x'` and escaped `\\$x` are plain text. In
a line that names IFS anywhere (it may change how a value splits), or whose `declare` or kin sets a name that is
not written out, every unquoted expansion is unresolved. A name the line uses as `$c[`, `$c:` or `$c(` (zsh reads a
subscript or modifier there) is unresolved, and so are REPLY, MAPFILE, OPTARG and OPTIND in a line that runs the
builtin that sets them (IMPLICIT).
`git -c key=value` and `--config-env` pass only with a key in GIT_SAFE_KEY. A line that sets one of
GIT_RUNNING_ENV and runs git, gh, make or ready.py is blocked.

This is a guardrail against mistakes, not a security boundary: it reads the command text, so a script that runs
git itself is not seen. It fails closed: any error inside the guard, its config among them, blocks the command
(exit 2). The message reads "Blocked for subagents: ... Report it to the main session instead."
"""
import dataclasses
import json
import os
import re
import shlex
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:        # loaded by path from the tests
    sys.path.insert(0, HERE)
import shell_parse  # noqa: E402
from block_log import log_block  # noqa: E402
from shell_parse import SimpleCommand, base  # noqa: E402

import main_guard  # noqa: E402  (load_config: tools/agent/guard_config.json)

# The built-in names; configure() adds the config's to them for each call.
BASE_PROGRAMS = frozenset({
    "scp", "rsync",
    "land.py",     # tools/agent/land.py merges a PR: the coordinator's, never a subagent's
    "triage.py",   # tools/agent/triage.py starts Claude processes: the coordinator's too
})
BASE_PREFIXES: tuple[str, ...] = ()
BASE_MAKE = ("deploy", "redeploy", "land", "triage")      # make targets that start with one of these
BLOCKED_PROGRAMS: set[str] = set(BASE_PROGRAMS)
BLOCKED_PREFIXES: tuple[str, ...] = BASE_PREFIXES
BLOCKED_MAKE: tuple[str, ...] = BASE_MAKE
SSH_READ_ONLY = True
BLOCKED_GIT = {"commit", "push", "pull", "merge", "rebase", "reset", "stash", "switch", "checkout", "restore",
               "clean", "cherry-pick", "revert", "am", "apply", "rm", "mv", "add", "fetch"}
GIT_WRITING = {"branch": {"-d", "-D", "-m", "-M", "-c", "-C", "--delete", "--move", "--copy", "-f", "--force"},
               "worktree": {"add", "remove", "move", "prune"}, "tag": {"-d", "--delete", "-a", "-s", "-f"},
               "submodule": {"update", "add", "deinit", "sync"}}
GH_WRITING = {"merge", "create", "close", "edit", "comment", "delete", "review", "reopen", "ready", "lock",
              "unlock", "rerun", "cancel", "run", "upload", "transfer", "archive", "fork", "sync"}
# make ready (tools/agent/ready.py): the one way a subagent commits, pushes and opens a PR. The guard sees only this
# command line; the git and gh calls the script makes are child processes it never sees, so ready.py holds their rules.
READY_SCRIPT = "tools/agent/ready.py"
READY_VARS = {"FILES", "MSG", "MSG_FILE", "TITLE", "BODY", "BODY_FILE", "BRANCH", "REMOTE"}
# make expands $(...) and ${...} (a $(shell ...) among them) in a command-line value before ready.py starts, where
# this hook never sees it; the Makefile reads the values with $(value V), and a value holding one is refused here too.
MAKE_EXPANSION = re.compile(r"\$[({]|`|\n")
READY_OPTIONS = {"--files", "--msg", "--msg-file", "--title", "--body", "--body-file", "--branch", "--remote",
                 "-h", "--help"}
# make sync-main (tools/agent/sync_main.py): the one way a subagent merges origin/main; its git calls are children too.
SYNC_SCRIPT = "tools/agent/sync_main.py"
SYNC_VARS = {"CONTINUE=1", "ABORT=1"}
SYNC_OPTIONS = {"--continue", "--abort", "-h", "--help"}
# The git config keys `-c` and `--config-env` may set: none names a program or a file. Matched on the lower-cased
# key. Every other key is blocked, since many (core.fsmonitor, alias.*, uploadpack.packobjectshook...) run a program.
GIT_SAFE_KEY = re.compile(r"user\.[a-z]+|color\..+|advice\..+|core\.(quotepath|autocrlf)|init\.defaultbranch"
                          r"|safe\.directory|commit\.gpgsign", re.S)
# Variables that make git (or what make and gh start) run a program, read another config, or load other code.
GIT_RUNNING_ENV = re.compile(r"GIT_CONFIG.*|GIT_(PAGER|EDITOR|SEQUENCE_EDITOR|SSH|SSH_COMMAND|EXTERNAL_DIFF|ASKPASS"
                             r"|EXEC_PATH|DIR|WORK_TREE|PROXY_COMMAND|TEMPLATE_DIR)|PAGER|EDITOR|VISUAL|HOME"
                             r"|XDG_CONFIG_HOME|PATH|LD_PRELOAD|LD_LIBRARY_PATH|DYLD_.*|SSH_ASKPASS", re.S)
RUNS_GIT = {"git", "gh", "make"}
GIT_VALUE_OPTIONS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}
SHELLS = shell_parse.SHELLS
INTERPRETER = re.compile(r"(ba|z|da|k)?sh|fish|python[\d.]*|node|perl|ruby")
# Local redirects that only send output to a descriptor or nowhere; removed outside quotes.
HARMLESS_REDIRECT = re.compile(r"(?<=\s)\d?>&\d(?=\s|$|[;|&])|(?<=\s)\d?>\s*/dev/null(?=\s|$|[;|&])")
FOLLOW = re.compile(r"-[A-Za-z0-9]*[fF][A-Za-z0-9]*|--follow.*|--retry")

# Variables (see the module text). The marks come from shell_parse.simple_commands(marked=True).
DOLLARS = "$" + shell_parse.QUOTED_DOLLAR
EXPANSION = re.compile(r"(?P<sigil>[" + DOLLARS + r"])(?:\{(?P<brace>[^}]*)\}|(?P<name>[A-Za-z_][A-Za-z0-9_]*)"
                       r"|[0-9@*#?!-]|[" + DOLLARS + "])")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
SAFE_VALUE = re.compile(r"[A-Za-z0-9_./,:=@%+~ \t-]*")
SETS_VARIABLES = shell_parse.SETTERS
# Builtins that set a variable the line does not name; a line that runs one leaves those names unresolved.
IMPLICIT = {"read": ("REPLY",), "select": ("REPLY",), "mapfile": ("MAPFILE",), "readarray": ("MAPFILE",),
            "getopts": ("OPTARG", "OPTIND")}
MAX_COMBINATIONS = 256      # value combinations one command is checked with
EXPANSION_GUARDED = {"git", "gh", "make", "ssh", "scp", "rsync", "source", "."}
REMOTE_TEXT = re.compile(r"[A-Za-z0-9_./~:,@+* \t;|-]+")
# Programs a subagent may run on a remote host. None of them can write a file or run another program.
READ_ONLY = {
    "cat", "head", "tail", "ls", "grep", "egrep", "fgrep", "stat", "wc", "cut",
    "sha256sum", "shasum", "md5sum", "cmp", "ps", "pgrep", "uptime", "df", "du", "free",
    "uname", "whoami", "id", "readlink", "realpath", "test", "true", "echo", "journalctl", "find",
}
# Programs that stay read-only only when one of these subcommands is their first argument.
READ_ONLY_SUB = {
    "systemctl": {"status", "is-active", "is-enabled", "list-units", "show"},
    "docker": {"ps", "logs", "inspect", "images"},
    "git": {"log", "show", "rev-parse"},  # not status: it can rewrite the index
}
# Options that make an allowed program write or run something (matched as a prefix). git's are checked by git_runs.
WRITING_OPTIONS = {
    "find": ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fls"),
    "journalctl": ("--vacuum", "--rotate", "--flush", "--setup-keys", "--update-catalog"),
}
# Reading git subcommands, here and over ssh, and the long options that make them write a file (--output) or run a
# program (-O / --open-files-in-pager, --ext-diff, --textconv, --exec-path). git takes a unique abbreviation of a
# long option, so a word that is the start of one of these (4 letters or more, --text excepted) counts too.
GIT_READING = {"show", "grep", "log", "diff", "rev-parse"}
GIT_RUNNING_LONG = ("output", "open-files-in-pager", "ext-diff", "textconv", "exec-path")
GIT_LONG_ALLOWED = {"text"}  # git grep/diff --text: an option of its own, not --textconv cut short
# ssh options: flags without a value, options with a value, and the -o keys allowed.
SSH_FLAGS = set("46qTnCv")
SSH_VALUE_OPTIONS = {"-p", "-l"}
SSH_O_KEYS = {"connecttimeout", "batchmode", "connectionattempts", "serveraliveinterval",
              "serveralivecountmax", "port", "user", "loglevel", "stricthostkeychecking"}


def git_subcommand(args: list[str]) -> str:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in GIT_VALUE_OPTIONS else 1
    return args[i] if i < len(args) else ""


def git_runs(args: list[str]) -> str:
    """For a reading git subcommand (GIT_READING), the first word of its arguments, global options included, that
    writes a file or runs a program, else ''. git grep takes bundled short options (`-iOsh`), so for grep any
    single-dash word holding O counts; for the others a word starting with -O."""
    sub = git_subcommand(args)
    if sub not in GIT_READING:
        return ""
    for word in args:
        if word == "--":
            break
        if word.startswith("--"):
            name = word[2:].split("=", 1)[0]
            if any(name.startswith(opt) or (len(name) >= 4 and name not in GIT_LONG_ALLOWED and opt.startswith(name))
                   for opt in GIT_RUNNING_LONG):
                return word
        elif word.startswith("-O") or (sub == "grep" and word.startswith("-") and "O" in word):
            return word
    return ""


def git_config_runs(args: list[str]) -> str:
    """The `-c key=value` or `--config-env` among git's global options whose key is not in GIT_SAFE_KEY, else ''."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        opt = args[i]
        if opt in ("-c", "--config-env"):
            setting = args[i + 1] if i + 1 < len(args) else ""
            if not GIT_SAFE_KEY.fullmatch(setting.split("=", 1)[0].strip().lower()):
                return f"{opt} {setting}".strip()
        elif opt.startswith("--config-env=") and \
                not GIT_SAFE_KEY.fullmatch(opt.split("=", 2)[1].strip().lower()):
            return opt
        i += 2 if opt in GIT_VALUE_OPTIONS else 1
    return ""


def blocked_name(word: str) -> bool:
    name = base(word)
    return name in BLOCKED_PROGRAMS or name.startswith(BLOCKED_PREFIXES)


def ready_call(program: str, args: list[str]) -> bool | None:
    """For `make ready ...` or `python3 tools/agent/ready.py ...`: True when allowed, False when it adds anything
    beyond READY_VARS or READY_OPTIONS (another target, a make flag, an option ready.py lacks). None for any other
    command."""
    if program == "make" and "ready" in args:
        rest = [a for a in args if a != "ready"]
        return args.count("ready") == 1 and all(a.split("=", 1)[0] in READY_VARS and "=" in a
                                                and not MAKE_EXPANSION.search(a.split("=", 1)[1]) for a in rest)
    if INTERPRETER.fullmatch(program) and program not in SHELLS and args[:1] and \
            os.path.normpath(args[0]) == READY_SCRIPT:
        return all(a.split("=", 1)[0] in READY_OPTIONS for a in args[1:] if a.startswith("-"))
    return None


def sync_call(program: str, args: list[str]) -> bool | None:
    """For `make sync-main ...` or `python3 tools/agent/sync_main.py ...`: True when it is one of the allowed forms
    (SYNC_VARS or SYNC_OPTIONS, one at most), False when it adds anything else. None for any other command."""
    if program == "make" and "sync-main" in args:
        rest = [a for a in args if a != "sync-main"]
        return args.count("sync-main") == 1 and len(rest) <= 1 and all(a in SYNC_VARS for a in rest)
    if INTERPRETER.fullmatch(program) and program not in SHELLS and args[:1] and \
            os.path.normpath(args[0]) == SYNC_SCRIPT:
        return len(args) <= 2 and all(a in SYNC_OPTIONS for a in args[1:])
    return None


def blocked_local(program: str, args: list[str]) -> bool:
    if blocked_name(program):
        return True
    if INTERPRETER.fullmatch(program) and any(blocked_name(a) for a in args):
        return True
    if program == "make" and any(a.startswith(BLOCKED_MAKE) for a in args):
        return True
    if program == "gh":
        if args[:1] == ["api"]:
            return any(a in ("-X", "--method", "-f", "-F", "--field", "--raw-field", "--input")
                       or a.startswith(("-X", "--method=")) for a in args)
        return any(a in GH_WRITING for a in args[:3])
    if program != "git":
        return False
    if git_config_runs(args):
        return True
    sub = git_subcommand(args)
    rest = args[args.index(sub) + 1:] if sub in args else []
    if git_runs(args):
        return True
    return sub in BLOCKED_GIT or bool(set(rest) & GIT_WRITING.get(sub, set()))


def remote_command(args: list[str]) -> tuple[str, str]:
    """From ssh's arguments, return (remote command, problem)."""
    args = list(args)
    while args and args[0].startswith("-"):
        opt = args.pop(0)
        if opt in SSH_VALUE_OPTIONS or opt == "-o":
            if not args:
                return "", f"{opt} needs a value"
            value = args.pop(0)
            key = (value.split("=", 1)[0].split() or [""])[0].lower()
            if opt == "-o" and key not in SSH_O_KEYS:
                return "", f"-o {value}"
        elif opt[:2] in SSH_VALUE_OPTIONS:  # -p2222
            continue
        elif not set(opt[1:]) <= SSH_FLAGS:
            return "", f"option {opt}"
    if len(args) < 2:
        return "", "no remote command"
    return " ".join(args[1:]), ""


def read_only_problem(remote: str) -> str:
    """'' when every command in the remote line only reads, else what is wrong."""
    if not REMOTE_TEXT.fullmatch(remote):
        return "only letters, digits, spaces and / . _ - ~ : , @ + * ; | are allowed"
    for part in re.split(r"[;|]", remote):
        words = part.split()
        if not words:
            continue
        program, args = words[0], words[1:]
        if program in READ_ONLY_SUB:
            rest = args[2:] if program == "git" and args[:1] == ["-C"] else args
            if not rest or rest[0] not in READ_ONLY_SUB[program]:
                return f"{program} {' '.join(rest[:1])}".strip()
        elif program not in READ_ONLY:
            return program
        if program in ("tail", "journalctl", "docker") and any(FOLLOW.fullmatch(w) for w in args):
            return f"{program} following output"
        if program == "git" and git_runs(args):
            return f"git {git_runs(args)}"
        for opt in WRITING_OPTIONS.get(program, ()):
            if any(w == opt or w.startswith(opt) for w in args):
                return f"{program} {opt}"
    return ""


def set_here(cmd: SimpleCommand) -> list[tuple[str, str]]:
    """The (name, value) pairs a command sets for the rest of the line: a command of assignments only, or
    `export NAME=value` and its kin. A bare `export NAME` gives NUL, a value that never resolves."""
    if not cmd.words:
        return list(cmd.assigned.items())
    if cmd.words[0] not in SETS_VARIABLES:
        return []
    return [(w.split("=", 1)[0], w.split("=", 1)[1] if "=" in w else "\0") for w in cmd.words[1:]
            if NAME.match(w)]


def named_once(command: str, name: str, options: bool = False) -> bool:
    """True when the line names `name` in one place only, not counting its `$NAME` and `${NAME}` expansions. A
    `${NAME:=x}` or an option cluster that ends in it (`printf -vNAME`) sets it, so the line names it twice. With
    `options`, an option word that is the name alone (`-p` for `p`) does not count: it sets nothing. A `$NAME[`,
    `$NAME:` or `$NAME(` (a zsh subscript or modifier), or a builtin in IMPLICIT that sets it, counts too."""
    plain = command.translate(shell_parse.UNMARK)
    if name == "_" or any(name in names and re.search(r"(?<![\w.-])" + builtin + r"(?![\w.-])", plain)
                          for builtin, names in IMPLICIT.items()):
        return False
    if re.search(r"\$\{" + name + r":?=|\$" + name + r"[\[:(]|(?<![\w-])-[A-Za-z]+" + name + r"(?!\w)", plain):
        return False
    before = r"(?<![\w${-])" if options else r"(?<![\w${])"
    return len(re.findall(before + name + r"(?!\w)", plain)) == 1


def settable(command: str, parsed: list[SimpleCommand]) -> set[str]:
    """The names the line sets once, by a plain assignment, and names nowhere else: `read F`, `for F in` or a
    second assignment leave a name out."""
    times: dict[str, int] = {}
    for cmd in parsed:
        for name, _value in set_here(cmd):
            times[name] = times.get(name, 0) + 1
    return {name for name, count in times.items() if count == 1 and named_once(command, name)}


def combinations(command: str, cmd: SimpleCommand, variables: dict[str, str]) -> list[dict[str, str]]:
    """`variables` once for each combination of the words of the `for` loops around `cmd` whose names it uses, each
    loop bound where its words are literal and SAFE_VALUE and its header is the one place the line names it; any
    other loop name is unresolved. [] past MAX_COMBINATIONS."""
    used = {match["name"] or match["brace"] for text in (*cmd.words, *cmd.assigned.values())
            for match in EXPANSION.finditer(text)}
    found = [dict(variables)]
    for name, words in cmd.loops:
        bound = words and named_once(command, name, options=True) and all(SAFE_VALUE.fullmatch(w) for w in words)
        found = [{**got, name: w} for got in found for w in words or ()] if bound and name in used else \
            [{k: v for k, v in got.items() if k != name} for got in found]
        if len(found) > MAX_COMBINATIONS:
            return []
    return found


def take_assignments(cmd: SimpleCommand, variables: dict[str, str], allowed: set[str]) -> None:
    """Add what a `sets_line` command sets to `variables`, each value resolved against those before it."""
    if not cmd.sets_line:
        return
    for name, value in set_here(cmd):
        words, unresolved = expand_word(value, variables, split=False)
        if name in allowed and not unresolved and SAFE_VALUE.fullmatch(words[0]):
            variables[name] = words[0]
        else:
            variables.pop(name, None)


def expand_word(word: str, variables: dict[str, str], split: bool = True, ifs: bool = False
                ) -> tuple[list[str], list[str]]:
    """A marked word with the `variables` put in: (the words it gives, unmarked; the expansions left unresolved).
    The value of an unquoted expansion is split at spaces, as the shell does; the text around it is not."""
    unresolved: list[str] = []
    if shell_parse.ANSI_C in word:
        if "\\" in word:            # $'\x70ush' is push: an escape the guard does not decode
            unresolved.append("$'...'")
        else:
            word = word.replace(shell_parse.ANSI_C, "")
    pieces: list[tuple[str, bool]] = []         # (text, split it)
    last = 0
    for match in EXPANSION.finditer(word):
        name = match["name"] or match["brace"]
        if name is not None and NAME.fullmatch(name) and name in variables and not (ifs and match["sigil"] == "$"):
            pieces += [(word[last:match.start()], False), (variables[name], split and match["sigil"] == "$")]
        else:
            unresolved.append(match[0].translate(shell_parse.UNMARK))
            pieces.append((word[last:match.end()], False))
        last = match.end()
    pieces.append((word[last:], False))
    if "$(" in word or "`" in word:
        unresolved.append("$(...)" if "$(" in word else "`...`")
    if not any(splits for _text, splits in pieces):
        return ["".join(text for text, _splits in pieces).translate(shell_parse.UNMARK)], unresolved
    words: list[str] = []
    current, started = "", False
    for text, splits in pieces:
        text = text.translate(shell_parse.UNMARK)
        fields = re.split(r"[ \t\n]+", text) if splits else [text]
        for k, part in enumerate(fields):
            if k and started:
                words.append(current)
                current, started = "", False
            current += part
            started = started or bool(part)
    if started:
        words.append(current)
    return words, unresolved


def expanded(cmd: SimpleCommand, variables: dict[str, str], ifs: bool = False) -> tuple[SimpleCommand, str]:
    """The command with the line's variables put in, and '' or why it is blocked: an unresolved expansion in its
    program word, or in a command whose arguments the guard reads."""
    words: list[str] = []
    unresolved: list[str] = []
    for i, word in enumerate(cmd.words):
        got, left = expand_word(word, variables, ifs=ifs)
        if left and i == 0:
            marks = shell_parse.QUOTED_DOLLAR + shell_parse.ANSI_C
            if "/" not in word or re.search(r"[$`()" + marks + "]", word.rsplit("/", 1)[1]):
                return cmd, f"a program name the guard cannot resolve ({left[0]}); write the command out"
            left = []                       # only the folder is unknown, as in $(git rev-parse --show-toplevel)/x.sh
        words += got
        unresolved += left
    assigned = {}
    for name, value in cmd.assigned.items():
        got, left = expand_word(value, variables, split=False)
        assigned[name] = got[0]
        unresolved += left
    done = dataclasses.replace(cmd, words=tuple(words), assigned=assigned)
    program = base(words[0]) if words else ""
    if unresolved and (program in EXPANSION_GUARDED or INTERPRETER.fullmatch(program) or blocked_name(program)):
        return done, (f"{unresolved[0]} is a value the guard cannot resolve in a {program} command: "
                      f"{shlex.join(words)}. {RESOLVES}")
    return done, ""


RESOLVES = ("What passes: the value written out; NAME=value at the start of the line or after `;` (not after "
            "`&&`); a `for NAME in` loop over written-out words. $(...), a glob or a loop name in `bash -c` blocks.")


def inline_acts() -> re.Pattern[str]:
    """What inline interpreter code must not name: ssh, process calls, git writes, make deploys, blocked programs."""
    return re.compile(r"\bssh\b|subprocess|os\.(system|popen|exec|spawn)|\bsystem\s*\(|\bexec\s*\(|"
                      r"git\s+(" + "|".join(sorted(BLOCKED_GIT)) + r")\b|make\s+(deploy|redeploy)|"
                      + r"(?<![\w.-])(" + "|".join(map(re.escape, sorted(BLOCKED_PROGRAMS))) + ")")


def configure(config: dict) -> None:
    """Add the config's blocked names to the built-in ones (main_guard.load_config)."""
    global BLOCKED_PROGRAMS, BLOCKED_PREFIXES, BLOCKED_MAKE, SSH_READ_ONLY
    sub = config.get("subagent") or {}
    live = config.get("live_lock") or {}
    BLOCKED_PROGRAMS = set(BASE_PROGRAMS) | set(sub.get("blocked_programs", ())) | set(live.get("programs", ()))
    BLOCKED_PREFIXES = BASE_PREFIXES + tuple(sub.get("blocked_prefixes", ()))
    BLOCKED_MAKE = BASE_MAKE + tuple(sub.get("blocked_make", ())) + tuple(live.get("make_targets", ()))
    SSH_READ_ONLY = bool(sub.get("ssh_read_only", True))


def check_command(cmd: SimpleCommand) -> str:
    """'' when one command (shell_parse.py has removed its wrappers) is allowed, else why not."""
    if not cmd.words:
        return ""
    words = list(cmd.words)
    program, args = base(words[0]), words[1:]
    allowed = ready_call(program, args)
    if allowed is not None:
        return "" if allowed and not cmd.assigned else f"make ready takes only {sorted(READY_VARS)}: {shlex.join(words)}"
    allowed = sync_call(program, args)
    if allowed is not None:
        return "" if allowed and not cmd.assigned else \
            f"make sync-main takes only one of {sorted(SYNC_VARS)}: {shlex.join(words)}"
    if INTERPRETER.fullmatch(program) and program not in SHELLS:  # inline code: refuse it if it names what acts
        code = " ".join([*args, cmd.stdin.translate(shell_parse.UNMARK)])     # `python3 - <<EOF` reads its stdin
        if inline_acts().search(code):
            return f"{program} code that runs a blocked command"
    if program == "ssh":
        if not SSH_READ_ONLY:
            return f"ssh is turned off for subagents (subagent.ssh_read_only): {shlex.join(words)}"
        remote, wrong = remote_command(args)
        wrong = wrong or read_only_problem(remote)
        return f"ssh is for read-only commands only ({wrong}): {shlex.join(words)}" if wrong else ""
    return shlex.join(words) if blocked_local(program, args) else ""


def strip_harmless_redirects(command: str) -> str:
    """Remove 2>&1 and >/dev/null where they stand outside quotes (they are local redirects)."""
    quoted, quote = [], None
    for ch in command:
        if quote:
            quote = None if ch == quote else quote
            quoted.append(True)
        else:
            quote = ch if ch in "'\"" else None
            quoted.append(bool(quote))
    kept, last = [], 0
    for match in HARMLESS_REDIRECT.finditer(command):
        if not any(quoted[match.start():match.end()]):
            kept.append(command[last:match.start()])
            last = match.end()
    kept.append(command[last:])
    return " ".join(kept)


def problem(command: str) -> str:
    """'' when a subagent may run `command`, else the message saying why not. A line shell_parse.py cannot
    split is read with its rough split, which ignores quotes."""
    configure(main_guard.load_config())
    command = strip_harmless_redirects(command)
    try:
        try:
            parsed = shell_parse.simple_commands(command, marked=True)
        except shell_parse.TooDeep:
            raise
        except shell_parse.ParseError:
            parsed = shell_parse.rough_commands(command)
    except shell_parse.TooDeep:
        return "nested shells"
    allowed = settable(command, parsed)
    ifs = "IFS" in command or any("IFS" in w for c in parsed for w in (*c.words, *c.assigned)) or any(
        not w.startswith("-") and not NAME.fullmatch(w.split("=", 1)[0])           # declare "$(printf I)FS=x"
        for c in parsed if c.words and c.words[0] in SETS_VARIABLES for w in c.words[1:])
    variables: dict[str, str] = {}
    runs_git, git_env = "", ""
    for marked in parsed:
        each = combinations(command, marked, variables)
        if not each:
            return f"too many loop combinations: the guard cannot resolve over {MAX_COMBINATIONS}; split the loop"
        for scope in each:
            cmd, found = expanded(marked, scope, ifs)
            found = found or check_command(cmd)
            if found:
                return found
            program = base(cmd.words[0]) if cmd.words else ""
            if program in RUNS_GIT or (cmd.words and (ready_call(program, list(cmd.words[1:])) is not None
                                                      or sync_call(program, list(cmd.words[1:])) is not None)):
                runs_git = runs_git or program
            names = list(cmd.assigned) + [name for name, _value in set_here(cmd)] + [lp.name for lp in cmd.loops]
            git_env = git_env or next((n for n in names if GIT_RUNNING_ENV.fullmatch(n)), "")
        take_assignments(marked, variables, allowed)
    if runs_git and git_env:
        return f"{git_env} set in a line that runs {runs_git} (git reads a program, config or code from it)"
    return ""


# The rule a refusal falls under in block_log's line, by a phrase problem()'s message holds.
BLOCK_RULES = (("make ready takes only", "make ready options"), ("make sync-main takes only", "make sync-main options"),
               ("code that runs a blocked command", "interpreter code"), ("ssh is for read-only", "ssh not read-only"), ("ssh is turned off", "ssh off"),
               ("nested shells", "nested shells"), ("the guard cannot resolve", "unresolved expansion"),
               (" set in a line that runs ", "git environment"), ("the guard failed", "guard error"))


def block_rule(found: str) -> str:
    """The BLOCK_RULES name of a problem() message. Any other message is the blocked command itself, named by its
    program and, for git, gh and make, the first word after it that is no option or assignment."""
    rule = next((name for phrase, name in BLOCK_RULES if phrase in found), None)
    if rule:
        return rule
    try:
        words = shlex.split(found)
    except ValueError:
        words = found.split()
    if not words:
        return "blocked command"
    program, args = base(words[0]), words[1:]
    if program == "git":
        sub = git_subcommand(args)
    elif program in ("gh", "make"):
        sub = next((a for a in args if not a.startswith("-") and "=" not in a), "")
    else:
        sub = ""
    return f"blocked {program} {sub}".rstrip()


def main() -> int:
    payload: object = {}
    try:
        loaded = json.load(sys.stdin)
        payload = loaded
        command = loaded.get("tool_input", {}).get("command", "")
        found = problem(command)
    except Exception as exc:  # a broken guard must block, not wave the command through
        found = f"the guard failed ({exc!r})"
    if found:
        try:
            rule = block_rule(found)
        except Exception:  # noqa: BLE001 - naming the rule must never turn a block into an allow
            rule = "blocked command"
        print(f"Blocked for subagents ({rule}): {found}. Report it to the main session instead.", file=sys.stderr)
        log_block(payload, "subagent_guard", lambda: rule)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
