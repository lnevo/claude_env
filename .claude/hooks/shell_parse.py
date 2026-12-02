"""Split a shell command line into the simple commands it would run, for the guards in this folder.

main_guard.py and subagent_guard.py both read commands through this module, so they see the same commands.
`simple_commands` finds every command a line runs: the parts between `;`, `&&`, `||`, `|`, `&`, newlines and
subshell parentheses; the text of `$(...)`, backticks and `<(...)`, nested too; heredoc bodies; a shell's `-c`
text; `find -exec`; and the command behind a wrapper (env, nohup, time, timeout, sudo, nice, exec, command,
xargs, watch, eval, trap, zsh's noglob and others in WRAPPERS and LINE_WRAPPERS) or a keyword (if, then, do,
while, until, `!`, `{`). Each command comes back with its program first and the VAR=value words in front of it apart.

It never runs anything and never expands variables. `#` never starts a comment, so text after it is read as
commands. A `case` pattern's `)` splits the line as a subshell's does, so the pattern word reads as a command of
its own. A line it cannot split (an unbalanced quote, `$(` or backtick) raises ParseError; `rough_commands` is the
fallback split, which ignores quotes.

It reads command text only, so it is a guardrail against mistakes, not a security boundary: a script
that runs git itself is not seen. It does not fail open or closed on its own; it raises, and each guard says
what a line it cannot read means (main_guard.py and subagent_guard.py fall back to `rough_commands`).

With `marked=True` the words keep where a `$` or backtick came from: LITERAL_DOLLAR and LITERAL_TICK stand for one
that is quoted or escaped (it expands nothing), QUOTED_DOLLAR for a `$` inside double quotes (it expands, but its
value is not split into words), and ANSI_C for the `$` of a `$'...'` word; a bare `$` is an expansion whose value
the shell splits. Without it the words hold plain `$` and backticks. A command gets `sets_line` when it sets
variables for the rest of the line: a part of the top-level sequence (after `;`, a newline or the start, before
`;`, `&&`, a newline or the end; outside parentheses, `{ }` and the bodies of if, while, until, for, case and
functions; block keywords count after `do`, `then`, `else` or `!` too) that holds only assignments, or starts with
one of SETTERS. A part after `&&` never gets it: when the left side fails, its names keep values the line does
not show.

A command in the body of `for NAME in WORDS; do ...; done`, or in a substitution there, carries the loop in
`loops` (outermost first): the name and the words, or None for the words when the list is empty or missing or a
word may expand (a `$` or backtick, quoted or not, a glob or brace character, a leading `~`). Loops count in the
line's own text only. A command from text a shell reads again (a shell's -c text or heredoc, eval, watch, parallel,
flock -c, env -S, su -c) gets `reparsed` and no `loops`, since that shell may not see the loop's name.
"""
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import NamedTuple

MAX_DEPTH = 8                       # nested substitutions, shells and wrappers
ROUGH_SPLIT = re.compile(r"&&|\|\||[;|\n]")
SEPARATORS = ";&|()\n"
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*", re.S)
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!", "{"}
CLOSERS = {"fi", "done", "esac", "}", "]]"}
LOOP_HEADS = {"for", "select", "case", "function"}      # their own part runs nothing; the body is its own part
BLOCK_OPENERS = {"if", "while", "until", "for", "select", "case", "function", "{"}
BLOCK_CLOSERS = {"fi", "done", "esac", "}"}
LEADERS = {"do", "then", "else", "elif", "!"}   # keywords that may lead a part before a block opener
SETTERS = {"export", "declare", "typeset", "local", "readonly"}     # builtins whose NAME=value words set variables
# Wrappers that run the rest of their words as a command, and their options that take the next word as a value.
WRAPPERS: dict[str, frozenset[str]] = {
    "env": frozenset({"-u", "--unset", "-C", "--chdir"}),
    "nohup": frozenset(),
    "time": frozenset({"-f", "--format", "-o", "--output"}),
    "timeout": frozenset({"-s", "--signal", "-k", "--kill-after"}),
    "sudo": frozenset({"-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t", "-U", "-T", "-R", "--user", "--group",
                       "--host", "--prompt", "--chdir", "--role", "--type", "--other-user", "--command-timeout",
                       "--chroot", "--close-from"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "exec": frozenset({"-a"}),
    "command": frozenset(),
    "builtin": frozenset(),
    "xargs": frozenset({"-I", "-L", "-n", "-P", "-s", "-d", "-E", "-a", "--arg-file", "--delimiter", "--max-args",
                        "--max-procs", "--max-chars", "--max-lines", "--process-slot-var"}),
    "stdbuf": frozenset({"-i", "-o", "-e"}),
    "setsid": frozenset(),
    "ionice": frozenset({"-c", "--class", "-n", "--classdata", "-p", "--pid", "-P", "--pgid", "-u", "--uid"}),
    "doas": frozenset({"-u", "-C"}),
    "chronic": frozenset(),
    "unbuffer": frozenset(),
    "caffeinate": frozenset({"-t", "-w"}),
    "uvx": frozenset({"--with", "--from", "--python", "-p", "--index", "--index-url"}),
    "npx": frozenset({"-p", "--package"}),
    "noglob": frozenset(), "nocorrect": frozenset(), "-": frozenset(),     # zsh's precommand modifiers
    "arch": frozenset({"-arch", "-d", "-e"}),                               # macOS: runs the program for an arch
}
# Wrappers whose words after the options are joined into one command line, as `sh -c` would read it.
LINE_WRAPPERS: dict[str, frozenset[str]] = {
    "watch": frozenset({"-n", "--interval"}),
    "eval": frozenset(),
    "parallel": frozenset({"-j", "--jobs", "-S", "--sshlogin", "-N", "-n", "-L", "-I", "--max-args"}),
    "trap": frozenset(),        # its action runs later (DEBUG: before each command); the signal names read as words
}
# Launchers that run a command after their subcommand: uv run, poetry run, pdm run, pipx run.
RUNNERS: dict[str, frozenset[str]] = {
    "uv": frozenset({"--with", "--with-requirements", "--python", "-p", "--project", "--directory", "--package",
                     "--extra", "--group", "--env-file", "--index", "--index-url", "-w"}),
    "poetry": frozenset(), "pdm": frozenset(), "pipx": frozenset({"--spec", "--python"}),
}
STDIN_PATHS = {"-", "/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"}      # a shell given one reads its stdin
FIND_EXEC = {"-exec", "-execdir", "-ok", "-okdir"}
FLOCK_VALUE = frozenset({"-w", "--timeout", "-E", "--conflict-exit-code"})
# A redirection word: its operator, then its target joined (2>/dev/null, 2>&1, <f) or in the next word (> f).
REDIRECT = re.compile(r"\d*(&>>?|>&|<&|>>|>\||<>|<<<|>|<)(.*)", re.S)
# Marks for `marked=True` (private-use characters). Text that a shell reads again (`sh -c`, eval) loses them first.
LITERAL_DOLLAR, LITERAL_TICK, QUOTED_DOLLAR, ANSI_C = "\ue000", "\ue001", "\ue002", "\ue003"
UNMARK = str.maketrans({LITERAL_DOLLAR: "$", LITERAL_TICK: "`", QUOTED_DOLLAR: "$", ANSI_C: "$"})
LITERAL = str.maketrans({"$": LITERAL_DOLLAR, "`": LITERAL_TICK})
LOOP_WORD = re.compile(r"(?!~)[^$`*?\[\]{}" + LITERAL_DOLLAR + LITERAL_TICK + QUOTED_DOLLAR + ANSI_C + "]+")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class ParseError(ValueError):
    """The line cannot be split: an unbalanced quote, `$(` or backtick."""


class TooDeep(ParseError):
    """Substitutions, shells or wrappers nest deeper than MAX_DEPTH."""


class Loop(NamedTuple):
    """A `for` loop around a command: its name, and its words, or None when one may expand."""
    name: str
    words: tuple[str, ...] | None


@dataclass(frozen=True)
class SimpleCommand:
    """One command a line runs. `words` starts with the program (empty for a line of assignments only);
    `assigned` holds the VAR=value words in front of it; `stdin` holds the heredoc bodies it reads;
    `from_input` is True when xargs or find adds words that the text does not show (such as `{}`); `sets_line` is
    True when its assignments last for the rest of the line; `loops` holds the `for` loops around it;
    `reparsed` is True for a command from text a shell reads again (see the module text); `input_unseen` is True
    when its stdin comes from a pipe, or for a shell with no script, from a `<` file or `<(...)`."""
    words: tuple[str, ...]
    assigned: Mapping[str, str] = field(default_factory=dict)
    stdin: str = ""
    from_input: bool = False
    sets_line: bool = False
    reparsed: bool = False
    loops: tuple[Loop, ...] = ()
    input_unseen: bool = False


def base(word: str) -> str:
    """The program name of a word that may be a path. A leading `=` goes: zsh runs `=git` as the path of git."""
    return re.split(r"[/\\]", word.removeprefix("="))[-1]


@dataclass
class _Part:
    words: list[str] = field(default_factory=list)
    stdin: list[str] = field(default_factory=list)
    before: str = ""        # the separators between the last part with words and this one
    level: int = 0          # how many parentheses are open where it starts
    after: str = ""         # for the line's last part with words: the separators after it (a trailing `&`)


@dataclass(frozen=True)
class _Heredoc:
    delimiter: str
    strip_tabs: bool
    expands: bool          # an unquoted delimiter: `$(...)` in the body runs
    part: _Part


def _skip_single(text: str, i: int) -> int:
    end = text.find("'", i + 1)
    if end < 0:
        raise ParseError("an unbalanced single quote")
    return end + 1


def _skip_backtick(text: str, i: int) -> int:
    j = i + 1
    while j < len(text):
        if text[j] == "\\":
            j += 2
        elif text[j] == "`":
            return j + 1
        else:
            j += 1
    raise ParseError("an unbalanced backtick")


def _skip_double(text: str, i: int) -> int:
    j = i + 1
    while j < len(text):
        c = text[j]
        if c == "\\":
            j += 2
        elif c == '"':
            return j + 1
        elif text.startswith("$(", j):
            j = _match_paren(text, j + 1) + 1
        elif c == "`":
            j = _skip_backtick(text, j)
        else:
            j += 1
    raise ParseError("an unbalanced double quote")


def _heredoc_op(text: str, i: int) -> tuple[str, bool, bool, int]:
    """At `<<` (not `<<<`): (delimiter, strip tabs, body expands, index after the delimiter)."""
    j = i + 2
    strip = j < len(text) and text[j] == "-"
    j += strip
    while j < len(text) and text[j] in " \t":
        j += 1
    start = j
    while j < len(text) and not text[j].isspace() and text[j] not in ";&|()<>":
        j = _skip_single(text, j) if text[j] == "'" else _skip_double(text, j) if text[j] == '"' else j + 1
    raw = text[start:j]
    delimiter = re.sub(r"['\"\\]", "", raw)
    if not delimiter:
        raise ParseError("a heredoc with no delimiter")
    return delimiter, strip, raw == delimiter, j


def _heredoc_body(text: str, i: int, delimiter: str, strip_tabs: bool) -> tuple[str, int]:
    """The body that starts at index `i` (after a newline) and the index after its closing line. A body with
    no closing line runs to the end, as bash reads it."""
    lines: list[str] = []
    j = i
    while j < len(text):
        end = text.find("\n", j)
        end = len(text) if end < 0 else end
        line = text[j:end]
        j = end + 1
        if (line.lstrip("\t") if strip_tabs else line) == delimiter:
            return "\n".join(lines), j
        lines.append(line)
    return "\n".join(lines), len(text)


def _match_paren(text: str, i: int) -> int:
    """The index of the `)` that closes the `(` at index `i`, past quotes, substitutions and heredocs."""
    level, j, pending = 1, i + 1, []
    while j < len(text):
        c = text[j]
        if c == "\\":
            j += 2
        elif c == "'":
            j = _skip_single(text, j)
        elif c == '"':
            j = _skip_double(text, j)
        elif c == "`":
            j = _skip_backtick(text, j)
        elif text.startswith("<<<", j):
            j += 3                                  # a herestring: its last `<` starts no heredoc
        elif text.startswith("<<", j):
            delimiter, strip, _expands, j = _heredoc_op(text, j)
            pending.append((delimiter, strip))
        elif c == "\n" and pending:
            j += 1
            for delimiter, strip in pending:
                _body, j = _heredoc_body(text, j, delimiter, strip)
            pending = []
        else:
            level += (c == "(") - (c == ")")
            if level == 0:
                return j
            j += 1
    raise ParseError("an unbalanced $(")


def _substitutions(text: str) -> list[str]:
    """The `$(...)` and backtick texts in a heredoc body that expands, as a double-quoted string holds them."""
    found, j = [], 0
    while j < len(text):
        if text[j] == "\\":
            j += 2
        elif text.startswith("$(", j):
            end = _match_paren(text, j + 1)
            found.append(text[j + 2:end])
            j = end + 1
        elif text[j] == "`":
            end = _skip_backtick(text, j)
            found.append(_unescape_backtick(text[j + 1:end - 1]))
            j = end
        else:
            j += 1
    return found


def _unescape_backtick(inner: str) -> str:
    return re.sub(r"\\([`\\$])", r"\1", inner)


class _Scanner:
    """One pass over a line: its parts (words and heredoc bodies) and the texts of its substitutions."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.parts: list[_Part] = [_Part()]
        self.subs: list[str] = []
        self.owners: list[_Part] = []      # the part each substitution stands in, by index in `subs`
        self.word: list[str] | None = None
        self.pending: list[_Heredoc] = []
        self.seps = ""
        self.level = 0

    def end_word(self) -> None:
        if self.word is not None:
            part = self.parts[-1]
            if not part.words:
                part.before, part.level, self.seps = self.seps, self.level, ""
            part.words.append("".join(self.word))
            self.word = None

    def separator(self, c: str) -> None:
        self.end_word()
        self.seps += c
        self.level += (c == "(") - (c == ")")
        self.parts.append(_Part())

    def add(self, chars: str) -> None:
        if self.word is None:
            self.word = []
        self.word.append(chars)

    def substitution(self, i: int, opener: int) -> int:
        """Record the substitution whose `(` is at `opener`; the word keeps its text. Returns the index after it."""
        end = _match_paren(self.text, opener)
        self.subs.append(self.text[opener + 1:end])
        self.owners.append(self.parts[-1])
        self.add(self.text[i:end + 1])
        return end + 1

    def double_quoted(self, i: int) -> int:
        j, chars = i + 1, []
        while True:
            if j >= len(self.text):
                raise ParseError("an unbalanced double quote")
            c = self.text[j]
            if c == "\\" and j + 1 < len(self.text) and self.text[j + 1] in '$`"\\\n':
                chars.append(self.text[j + 1].translate(LITERAL) if self.text[j + 1] != "\n" else "")
                j += 2
            elif c == '"':
                self.add("".join(chars))
                return j + 1
            elif self.text.startswith("$(", j):
                self.add("".join(chars))
                chars = []
                j = self.substitution(j, j + 1)
            elif c == "`":
                end = _skip_backtick(self.text, j)
                self.subs.append(_unescape_backtick(self.text[j + 1:end - 1]))
                self.owners.append(self.parts[-1])
                chars.append(self.text[j:end])
                j = end
            else:
                chars.append(QUOTED_DOLLAR if c == "$" else c)
                j += 1

    def newline(self, i: int) -> int:
        self.separator("\n")
        j = i + 1
        for doc in self.pending:
            body, j = _heredoc_body(self.text, j, doc.delimiter, doc.strip_tabs)
            doc.part.stdin.append(body)
            if doc.expands:
                found = _substitutions(body)
                self.subs.extend(found)
                self.owners.extend([doc.part] * len(found))
        self.pending = []
        return j

    def scan(self) -> tuple[list[_Part], list[str]]:
        text, i = self.text, 0
        while i < len(text):
            c = text[i]
            if c == "\\":
                if text[i + 1:i + 2] != "\n":
                    self.add(text[i + 1:i + 2].translate(LITERAL))
                i += 2
            elif c == "'":
                end = _skip_single(text, i)
                self.add(text[i + 1:end - 1].translate(LITERAL))
                i = end
            elif c == '"':
                i = self.double_quoted(i)
            elif c == "`":
                end = _skip_backtick(text, i)
                self.subs.append(_unescape_backtick(text[i + 1:end - 1]))
                self.owners.append(self.parts[-1])
                self.add(text[i:end])
                i = end
            elif text.startswith("$'", i):
                self.add(ANSI_C)        # $'...': the quoted text follows, with its backslash escapes undecoded
                i += 1
            elif text.startswith(("$(", "<(", ">("), i):
                i = self.substitution(i, i + 1)
            elif text.startswith("<<<", i):
                self.add("<<<")                 # a herestring: its last `<` starts no heredoc
                i += 3
            elif text.startswith("<<", i):
                self.end_word()
                delimiter, strip, expands, i = _heredoc_op(text, i)
                self.pending.append(_Heredoc(delimiter, strip, expands, self.parts[-1]))
            elif c == "\n":
                i = self.newline(i)
            elif c == "&" and (self.word and self.word[-1].endswith((">", "<")) or text[i + 1:i + 2] == ">"):
                self.add(c)             # 2>&1, >&2 and &> redirect; they do not end a command
                i += 1
            elif c in SEPARATORS:
                self.separator(c)
                i += 1
            elif c in " \t\r":
                self.end_word()
                i += 1
            else:
                self.add(c)
                i += 1
        self.end_word()
        kept = [p for p in self.parts if p.words or p.stdin]
        if kept:
            kept[-1].after = self.seps
        return kept, self.subs


def _option_words(words: list[str]) -> list[str]:
    """The option words at the start of `words`, up to the first other word or `--`."""
    found = []
    for word in words:
        if not word.startswith("-") or word in ("-", "--"):
            break
        found.append(word)
    return found


def _options(words: list[str], takes_value: frozenset[str]) -> list[str]:
    """`words` after a wrapper's options: a value option also drops its value; `--` ends the options."""
    while words and words[0].startswith("-") and words[0] != "-":
        opt = words.pop(0)
        if opt == "--":
            break
        if opt in takes_value and words:
            words.pop(0)
    return words


def _unwrap(words: list[str], assigned: dict[str, str], from_input: bool, stdin: str,
            depth: int, rough: bool) -> list[SimpleCommand]:
    """The commands one part runs: assignments split off, then keywords, wrappers and shells removed."""
    if depth > MAX_DEPTH:
        raise TooDeep("nested shells or wrappers")
    words = list(words)
    while words:                                     # assignments and redirections may stand before the program
        redirect = REDIRECT.fullmatch(words[0])
        if redirect:
            words = words[1:] if redirect.group(2) else words[2:]
        elif ASSIGNMENT.fullmatch(words[0]):
            name, value = words.pop(0).split("=", 1)
            assigned[name] = value
        else:
            break
    if not words:
        return [SimpleCommand((), assigned, stdin, from_input)]
    head = base(words[0])
    if head in KEYWORDS:
        return _unwrap(words[1:], assigned, from_input, stdin, depth, rough)
    if head in CLOSERS:
        return _unwrap(words[1:], assigned, from_input, stdin, depth, rough) if len(words) > 1 else []
    if head in LOOP_HEADS:
        return []
    inline = _env_text(words[1:]) if head == "env" else _su_text(words[1:]) if head == "su" else None
    if inline is not None:
        return _again(inline, depth, rough, from_input, assigned)
    if head == "command" and any(w in ("-v", "-V") for w in _option_words(words[1:])):
        return [SimpleCommand(tuple(words), assigned, stdin, from_input)]       # a lookup: it runs nothing
    if head in WRAPPERS:
        rest = _options(words[1:], WRAPPERS[head])
        if head == "timeout" and rest:
            rest = rest[1:]                          # the duration
        return _unwrap(rest, assigned, from_input or head == "xargs", stdin, depth + 1, rough)
    if head == "flock":
        return _flock(words[1:], assigned, from_input, stdin, depth, rough)
    if head in LINE_WRAPPERS:
        rest = _options(words[1:], LINE_WRAPPERS[head])
        rest = rest[:next((i for i, w in enumerate(rest) if w in (":::", "::::")), len(rest))]
        return _again(" ".join(rest), depth, rough, from_input or head == "parallel", assigned) if rest else []
    if head in RUNNERS and len(words) > 1:
        rest = _options(words[1:], RUNNERS[head])
        if rest[:1] == ["run"]:
            return _unwrap(_options(rest[1:], RUNNERS[head]), assigned, from_input, stdin, depth + 1, rough)
    if head in SHELLS:
        rest = words[1:]
        reads_stdin = exits = False
        while rest and rest[0].startswith(("-", "+")) and rest[0] not in ("-", "--"):
            opt = rest.pop(0)
            if opt in ("-o", "+o", "-O", "+O") and rest:
                rest.pop(0)
            elif opt.startswith("-") and not opt.startswith("--") and "c" in opt[1:]:
                inline = next((w for w in rest if not w.startswith("-")), "")
                if not inline:                       # xargs bash -c: the text comes from its input
                    return [SimpleCommand((words[0],), assigned, "", from_input, input_unseen=True)]
                return _again(inline, depth, rough, from_input, assigned)
            reads_stdin = reads_stdin or opt.startswith("-") and not opt.startswith("--") and "s" in opt[1:]
            exits = exits or opt in ("--version", "--help")
        rest = rest[1:] if rest[:1] == ["--"] else rest
        script, here, redirected = operands(rest)
        if script and script[0] not in STDIN_PATHS and not reads_stdin:
            return _unwrap(rest, assigned, from_input, stdin, depth + 1, rough)
        if exits and not script:
            return []                                # bash --version prints and runs nothing
        # A shell with no script or -c text (or with -s, whose words are its arguments) runs its stdin: a heredoc
        # body or herestring. Code from a pipe, a file or `<(...)` is not in the line: the command gets
        # input_unseen and no stdin, so a guard can tell it reads code it cannot see.
        code = "" if redirected else "\n".join(t for t in (stdin, *here) if t)
        return [SimpleCommand((words[0],), assigned, code, from_input, input_unseen=redirected),
                *(_again(code, depth, rough, from_input, assigned) if code else [])]
    found = [SimpleCommand(tuple(words), assigned, stdin, from_input)]
    if head == "find":
        for i, word in enumerate(words):
            if word in FIND_EXEC:
                inner = words[i + 1:]
                inner = inner[:next((k for k, w in enumerate(inner) if w in (";", "+", "\\;")), len(inner))]
                found += _unwrap(inner, {}, True, "", depth + 1, rough)
    return found


def operands(words: list[str]) -> tuple[list[str], list[str], bool]:
    """A command's words without its redirections: (the other words, the herestring texts, True when a `<`
    redirect, `<(...)` among them, feeds its stdin)."""
    kept: list[str] = []
    here: list[str] = []
    redirected = False
    words = list(words)
    while words:
        word = words.pop(0)
        redirect = REDIRECT.fullmatch(word)
        if redirect is None:
            kept.append(word)
            continue
        target = redirect.group(2) or (words.pop(0) if words else "")
        if redirect.group(1) == "<<<":
            here.append(target)
        elif redirect.group(1) in ("<", "<&", "<>"):
            redirected = True
    return kept, here, redirected


def _env_text(args: list[str]) -> str | None:
    """The text `env -S TEXT` (or --split-string) splits and runs, with the words after it; None without -S."""
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "--":
        opt = args[i]
        if opt in ("-S", "--split-string") or opt.startswith("--split-string="):
            return " ".join([*opt.split("=", 1)[1:], *args[i + 1:]])
        if not opt.startswith("--") and "S" in opt[1:]:
            return " ".join([opt[opt.index("S", 1) + 1:], *args[i + 1:]])
        i += 2 if opt in WRAPPERS["env"] else 1
    return None


def _su_text(args: list[str]) -> str | None:
    """The text `su ... -c TEXT` (or --command, --session-command) has a shell run; None without one."""
    for i, opt in enumerate(args):
        if opt in ("-c", "--command", "--session-command"):
            return args[i + 1] if i + 1 < len(args) else ""
        if opt.startswith(("--command=", "--session-command=")):
            return opt.split("=", 1)[1]
        if opt.startswith("-") and not opt.startswith("--") and "c" in opt[1:]:
            return opt[opt.index("c", 1) + 1:] or (args[i + 1] if i + 1 < len(args) else "")
    return None


def _flock(args: list[str], assigned: dict[str, str], from_input: bool, stdin: str,
           depth: int, rough: bool) -> list[SimpleCommand]:
    """flock's command: `flock [opts] FILE CMD...`, or the text of -c/--command, which a shell runs."""
    while args and args[0].startswith("-") and args[0] != "--":
        opt = args.pop(0)
        if opt in ("-c", "--command") and args:
            return _again(args[0], depth, rough, from_input, assigned)
        if opt in FLOCK_VALUE and args:
            args.pop(0)
    args = args[1:] if args[:1] == ["--"] else args
    return _unwrap(args[1:], assigned, from_input, stdin, depth + 1, rough) if len(args) > 1 else []


def _again(text: str, depth: int, rough: bool, from_input: bool, assigned: Mapping[str, str]) -> list[SimpleCommand]:
    """The commands of text a shell reads again, one level deeper, marked `reparsed`."""
    return [replace(c, reparsed=True) for c in _expand(text, depth + 1, rough, from_input, assigned)]


def _expand(text: str, depth: int, rough: bool, from_input: bool = False,
            assigned: Mapping[str, str] | None = None) -> list[SimpleCommand]:
    """The commands in `text`; each part starts with the `assigned` words of the command that holds the text."""
    if depth > MAX_DEPTH:
        raise TooDeep("nested substitutions or shells")
    text = text.translate(UNMARK)       # a shell reads this text again: its quotes count, not the outer ones
    scanner = _Scanner(text)
    if rough:
        parts = [_Part(words=p.split()) for p in re.split(r"[;&|()\n]", text)]
        subs = [m.group(1) or m.group(2) or "" for m in re.finditer(r"\$\(([^()]*)\)|`([^`]*)`", text)]
    else:
        parts, subs = scanner.scan()
    top = depth == 0 and not rough
    blocks: list[tuple[int, tuple[Loop, ...]]] = _blocks(parts) if top else [(0, ())] * len(parts)
    lasting = _lasting(parts, blocks) if top else set()
    found: list[SimpleCommand] = []
    index = {id(part): k for k, part in enumerate(parts)}
    for k, sub in enumerate(subs):
        loops = blocks[index[id(scanner.owners[k])]][1] if top and id(scanner.owners[k]) in index else ()
        found += [replace(c, loops=() if c.reparsed else loops + c.loops) for c in _expand(sub, depth + 1, rough)]
    for k, part in enumerate(parts):
        cmds = _unwrap(part.words, dict(assigned or {}), from_input, "\n".join(part.stdin), depth, rough)
        piped = rough or "|" in part.before.replace("||", "")
        found += [replace(c, loops=() if c.reparsed else blocks[k][1], sets_line=k in lasting,
                          input_unseen=c.input_unseen or piped) for c in cmds]
    return found


def _loop(words: list[str]) -> Loop | None:
    """The Loop a `for` header (from `for` on) starts, or None for a header with no name (`for ((...))`)."""
    name, listed = (words + [""])[1], words[3:] if words[2:3] == ["in"] else []
    literal = bool(listed) and all(LOOP_WORD.fullmatch(w) for w in listed)
    return Loop(name, tuple(listed) if literal else None) if NAME.fullmatch(name) else None


def _blocks(parts: list[_Part]) -> list[tuple[int, tuple[Loop, ...]]]:
    """For each part: how many blocks are open where its command starts, and the `for` loops among them. After a
    closer with no block open the count is -1 for the rest of the line and no loops count."""
    stack: list[Loop | None] = []
    found: list[tuple[int, tuple[Loop, ...]]] = []
    broken = False
    for part in parts:
        words, header = part.words, False
        for i, head in enumerate(map(base, words)):
            if head in BLOCK_CLOSERS:
                broken = broken or not stack
                stack = stack[:-1]
            elif head in BLOCK_OPENERS:
                stack.append(_loop(words[i:]) if head == "for" else None)
                header = head in ("for", "select")      # the header runs before the loop sets its name
                if head in LOOP_HEADS:
                    break                               # its header holds the rest of the part
            elif head not in LEADERS:
                break
        around = stack[:-1] if header else stack
        found.append((-1, ()) if broken else (len(stack), tuple(loop for loop in around if loop)))
    return found


def _lasting(parts: list[_Part], blocks: list[tuple[int, tuple[Loop, ...]]]) -> set[int]:
    """The indexes of the parts whose assignments last for the rest of the line (see the module text)."""
    found = set()
    for k, part in enumerate(parts):
        first = base(part.words[0]) if part.words else ""
        after = parts[k + 1].before if k + 1 < len(parts) else part.after
        open_before = blocks[k - 1][0] if k else 0
        if (open_before == 0 and blocks[k][0] == 0 and part.level == 0 and set(part.before) <= set(";\n)")
                and set(after.replace("&&", "", 1)) <= set(";\n)") and part.words
                and (first in SETTERS or all(ASSIGNMENT.fullmatch(w) for w in part.words))):
            found.add(k)
    return found


def _unmarked(cmd: SimpleCommand) -> SimpleCommand:
    return replace(cmd, words=tuple(w.translate(UNMARK) for w in cmd.words),
                   assigned={k: v.translate(UNMARK) for k, v in cmd.assigned.items()})


def simple_commands(text: str, marked: bool = False) -> list[SimpleCommand]:
    """Every command `text` runs, substitutions first. Raises ParseError when the line cannot be split, and
    TooDeep when it nests past MAX_DEPTH. `marked` keeps the marks on `$` and backticks (see the module text)."""
    found = _expand(text, 0, rough=False)
    return found if marked else [_unmarked(c) for c in found]


def rough_commands(text: str) -> list[SimpleCommand]:
    """The fallback for a line simple_commands cannot split: separators and words split with quotes ignored,
    and only innermost substitutions read. Raises TooDeep only."""
    return _expand(text, 0, rough=True)
