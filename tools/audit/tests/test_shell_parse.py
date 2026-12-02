"""shell_parse.py, which .claude/hooks/main_guard.py and .claude/hooks/subagent_guard.py read commands through,
finds every command a line runs. Command text is data here, never run."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from guards_case import ROOT  # noqa: E402

sys.path.insert(0, str(ROOT / ".claude/hooks"))
import shell_parse  # noqa: E402


def programs(text: str) -> list[tuple[str, ...]]:
    return [c.words for c in shell_parse.simple_commands(text) if c.words]


class SimpleCommands(unittest.TestCase):
    def test_separators_and_groups_split(self) -> None:
        self.assertEqual(programs("a 1; b && c || d | e & f\ng"),
                         [("a", "1"), ("b",), ("c",), ("d",), ("e",), ("f",), ("g",)])
        self.assertEqual(programs("(a; b) && { c; }"), [("a",), ("b",), ("c",)])
        self.assertEqual(programs("ls 2>&1 | head"), [("ls", "2>&1"), ("head",)])

    def test_quotes_keep_words_whole(self) -> None:
        self.assertEqual(programs("echo 'a; b' \"c | d\" e\\ f"), [("echo", "a; b", "c | d", "e f")])
        self.assertEqual(programs("echo a#; b"), [("echo", "a#"), ("b",)])     # '#' never hides text

    def test_substitutions_nested_and_in_double_quotes(self) -> None:
        self.assertIn(("x", "1"), programs("echo $(echo $(x 1))"))
        self.assertIn(("x", "1"), programs('echo "$(echo "$(x 1)")"'))
        self.assertIn(("x", "1"), programs("echo `echo \\`x 1\\``"))
        self.assertIn(("x", "1"), programs("diff <(x 1) b"))
        self.assertNotIn(("x", "1"), programs("echo '$(x 1)'"))                 # single quotes do not expand

    def test_sets_line_marks_top_level_assignments_only(self) -> None:
        def lasting(text: str) -> list[tuple[str, ...]]:
            return [tuple(c.assigned) or c.words for c in shell_parse.simple_commands(text) if c.sets_line]
        # C=3 runs only when the command before && succeeds, so it does not count
        self.assertEqual(lasting("A=1; export B=2 && C=3\nD=4; git log"), [("A",), ("export", "B=2"), ("D",)])
        for text in ("(A=1)", "{ A=1; }", "if x; then A=1; fi", "x && A=1", "x || A=1", "A=1 | x", "A=1 &",
                     "A=1 git log", "echo $(A=1)", "bash -c 'A=1'", "for i in 1; do A=1; done", "f() { A=1; }"):
            with self.subTest(text=text):
                self.assertEqual(lasting(text), [])
        self.assertEqual(lasting("if x; then :; fi; A=1"), [("A",)])

    def test_marks_say_where_a_dollar_came_from(self) -> None:
        line = "echo '$a' \\$b \"$c \\$d\" $e '`f`'"
        lit, quoted, tick = shell_parse.LITERAL_DOLLAR, shell_parse.QUOTED_DOLLAR, shell_parse.LITERAL_TICK
        self.assertEqual(shell_parse.simple_commands(line, marked=True)[0].words,
                         ("echo", lit + "a", lit + "b", f"{quoted}c {lit}d", "$e", f"{tick}f{tick}"))
        self.assertEqual(programs(line), [("echo", "$a", "$b", "$c $d", "$e", "`f`")])   # unmarked by default
        self.assertEqual(shell_parse.simple_commands("echo $'a'", marked=True)[0].words,
                         ("echo", shell_parse.ANSI_C + "a"))
        # a shell's -c text is read again, so its own quotes count, not the outer ones
        self.assertEqual(shell_parse.simple_commands("bash -c 'git $F'", marked=True)[0].words, ("git", "$F"))

    def test_wrappers_and_keywords_are_removed(self) -> None:
        for line in ("env -u A B=1 x 1", "nohup x 1", "time -p x 1", "timeout -k 5 -s KILL 10 x 1",
                     "sudo -u admin -g g x 1", "nice -n 5 x 1", "exec -a n x 1", "command x 1", "builtin x 1",
                     "stdbuf -o L x 1", "caffeinate -t 5 x 1", "uv run --with a x 1", "if x 1; then :; fi",
                     "while x 1; do :; done", "until x 1; do :; done", "! x 1", "{ x 1; }", "eval 'x 1'",
                     "watch -n 2 'x 1'", "bash -c 'x 1'", "sh -ec 'x 1'", "zsh -o err -c 'x 1'", "bash s.sh",
                     "for h in a; do x 1; done", "xargs -I {} -P 2 x 1", "find . -exec x 1 \\;"):
            with self.subTest(line=line):
                found = programs(line)
                want = ("s.sh",) if line == "bash s.sh" else ("x", "1")
                self.assertIn(want, found)

    def test_a_program_word_with_a_substitution_or_spaces_stays_a_program(self) -> None:
        cmds = shell_parse.simple_commands("$(git rev-parse --show-toplevel)/tools/check.sh -q")
        self.assertEqual([c.words for c in cmds],
                         [("git", "rev-parse", "--show-toplevel"), ("$(git rev-parse --show-toplevel)/tools/check.sh", "-q")])
        self.assertEqual(programs('"/Applications/My App/x" 1'), [("/Applications/My App/x", "1")])
        self.assertEqual(programs("'x 1' 2"), [("x 1", "2")])

    def test_leading_redirections_are_dropped(self) -> None:
        for line in ("2>/dev/null x 1", "2>&1 x 1", ">f x 1", "> f x 1", "<f x 1", "< f x 1", "&>f x 1",
                     "2>>log A=1 x 1", "env 2>/dev/null x 1"):
            with self.subTest(line=line):
                self.assertEqual(programs(line), [("x", "1")])

    def test_more_launchers_are_removed(self) -> None:
        for line in ("setsid -f x 1", "ionice -c 3 -n 7 x 1", "flock -w 5 /tmp/lock x 1", "flock -c 'x 1' /tmp/l",
                     "doas -u root x 1", "chronic x 1", "unbuffer -p x 1", "stdbuf -oL x 1", "caffeinate -i x 1"):
            with self.subTest(line=line):
                self.assertIn(("x", "1"), programs(line))
        self.assertEqual(programs("flock 9"), [])               # a lock on a descriptor runs nothing

    def test_assignments_and_input_words_are_marked(self) -> None:
        last = shell_parse.simple_commands("A=1 B='2 3' bash -c 'x'")[-1]
        self.assertEqual((last.words, dict(last.assigned)), (("x",), {"A": "1", "B": "2 3"}))
        only = shell_parse.simple_commands("HOSTS=--prod")[0]
        self.assertEqual((only.words, dict(only.assigned)), ((), {"HOSTS": "--prod"}))
        self.assertTrue(shell_parse.simple_commands("echo a | xargs -I{} x {}")[-1].from_input)
        self.assertTrue(shell_parse.simple_commands("find . -exec x {} +")[-1].from_input)
        self.assertFalse(shell_parse.simple_commands("x {}")[-1].from_input)

    def test_heredoc_bodies_are_input_not_commands(self) -> None:
        cmds = shell_parse.simple_commands("cat <<'EOF' | y\nit's x 1\nEOF\nz")
        self.assertEqual([c.words for c in cmds], [("cat",), ("y",), ("z",)])
        self.assertEqual(cmds[0].stdin, "it's x 1")
        self.assertIn(("x", "1"), programs("cat <<EOF\n$(x 1)\nEOF"))        # an unquoted body expands
        self.assertNotIn(("x", "1"), programs("cat <<'EOF'\n$(x 1)\nEOF"))
        self.assertIn(("x", "1"), programs("bash <<EOF\nx 1\nEOF"))           # a shell runs its body
        self.assertIn(("git", "commit", "-m"), [c.words[:3] for c in shell_parse.simple_commands(
            "git commit -m \"$(cat <<'EOF'\nit's done\nEOF\n)\"")])

    def test_unbalanced_lines_raise_and_the_rough_split_still_reads_them(self) -> None:
        for line in ("echo 'a", 'echo "a', "echo $(a", "echo `a", "echo $(a 'b)", "cat <<"):
            with self.subTest(line=line), self.assertRaises(shell_parse.ParseError):
                shell_parse.simple_commands(line)
        self.assertIn(("x", "1"), [c.words for c in shell_parse.rough_commands("echo 'a; x 1")])

    def test_deep_nesting_raises_too_deep(self) -> None:
        line = "x"
        for _ in range(shell_parse.MAX_DEPTH + 2):
            line = f"echo $({line})"
        self.assertRaises(shell_parse.TooDeep, shell_parse.simple_commands, line)

    def test_reread_text_is_marked_and_gets_no_loops(self) -> None:
        for text in ("for p in a; do bash -c 'x $p'; done", "for p in a; do eval 'x $p'; done",
                     "for p in a; do echo $(sh -c 'x $p'); done", "for p in a; do bash <<E\nx $p\nE\ndone"):
            with self.subTest(text=text):
                x = [c for c in shell_parse.simple_commands(text) if c.words[:1] == ("x",)]
                self.assertEqual([(c.reparsed, c.loops) for c in x], [(True, ())])
        self.assertFalse(any(c.sets_line for c in shell_parse.simple_commands("cd /x && F=1; git log")))

    def test_env_split_string_and_su_command_are_read_again(self) -> None:
        for text in ('env -S "git push"', "env --split-string='git push'", 'env -i -S"git push"',
                     'env -uX -S "git" push',
                     'su -c "git push"', "su root -c 'git push'", "su --command='git push' root", "su -lc 'git push'",
                     "for p in a; do su -c 'git push $p'; done"):
            with self.subTest(text=text):
                found = [c for c in shell_parse.simple_commands(text) if c.words[:2] == ("git", "push")]
                self.assertEqual([(c.reparsed, c.loops) for c in found], [(True, ())])
        self.assertEqual(programs("env A=1 git log"), [("git", "log")])
        self.assertEqual(programs("su root"), [("su", "root")])

    def test_loop_bodies_carry_their_loops(self) -> None:
        def loops(text: str) -> list[tuple[str, tuple]]:
            return [(c.words[0], c.loops) for c in shell_parse.simple_commands(text) if c.words]
        Loop = shell_parse.Loop
        self.assertEqual(loops("for p in a b; do x $p; done; y $p"),
                         [("x", (Loop("p", ("a", "b")),)), ("y", ())])
        self.assertEqual(loops("for a in 1; do for b in 2 3; do x; done; y; done"),
                         [("x", (Loop("a", ("1",)), Loop("b", ("2", "3")))), ("y", (Loop("a", ("1",)),))])
        self.assertEqual(loops("for p in a; do echo $(x $p); done"),
                         [("x", (Loop("p", ("a",)),)), ("echo", (Loop("p", ("a",)),))])
        self.assertEqual(loops("for p in a; do if t; then x; fi; done"),
                         [("t", (Loop("p", ("a",)),)), ("x", (Loop("p", ("a",)),))])
        for text in ("for p in *.py; do x; done", "for p in $(ls); do x; done", "for p in {a,b}; do x; done",
                     "for p in '$a'; do x; done", "for p in ~/a; do x; done", "for p in; do x; done",
                     "for p; do x; done", 'for p in "$a"; do x; done'):
            with self.subTest(text=text):
                self.assertEqual([c.loops for c in shell_parse.simple_commands(text) if c.words[:1] == ("x",)],
                                 [(Loop("p", None),)])
        # a loop's own header runs before its name is set; text in -c and a stray closer give no loops
        self.assertEqual(loops("for p in a; do for q in $(x); do :; done; done")[0], ("x", (Loop("p", ("a",)),)))
        self.assertEqual(loops("bash -c 'for p in a; do x; done'")[-1], ("x", ()))
        self.assertEqual(loops("done; for p in a; do x; done")[-1], ("x", ()))

    def test_spec_forms(self) -> None:
        """The acceptance forms, each hiding a git push."""
        for line in ("echo $(git push)", "echo `echo \\`git push\\``", "echo x | xargs git push",
                     "find . -exec git push \\;", "sh -c 'git push'", "timeout 5 git push", "env A=1 git push",
                     "sudo git push", "echo a # ; git push", "cat <<EOF\n$(git push)\nEOF"):
            with self.subTest(line=line):
                self.assertIn(("git", "push"), [c.words[:2] for c in shell_parse.simple_commands(line)])

    def test_zsh_modifiers_arch_and_trap_actions_are_unwrapped(self) -> None:
        for line in ("noglob git push", "nocorrect git push", "- git push", "arch -arm64 git push",
                     "arch -arch x86_64 -e A=1 git push", "trap 'git push' EXIT", "noglob - nocorrect git push"):
            with self.subTest(line=line):
                self.assertIn(("git", "push"), [c.words[:2] for c in shell_parse.simple_commands(line)])

    def test_a_herestring_starts_no_heredoc(self) -> None:
        self.assertEqual(programs("grep x <<< 'a b'; ls"), [("grep", "x", "<<<", "a b"), ("ls",)])
        self.assertIn(("git", "push"), programs("bash <<< 'git push'"))
        self.assertIn(("git", "push"), programs("echo $(cat <<< x; git push)"))
        self.assertEqual(shell_parse.operands(["-r", "x", "<<<", "a", "2>", "f"]), (["-r", "x"], ["a"], False))
        self.assertEqual(shell_parse.operands(["<", "f"]), ([], [], True))

    def test_zsh_equals_expansion_names_the_program(self) -> None:
        self.assertEqual(shell_parse.base("=git"), "git")       # zsh runs =git as the path of git
        self.assertEqual(shell_parse.base("/usr/bin/git"), "git")
        self.assertEqual(shell_parse.base("a=b"), "a=b")


if __name__ == "__main__":
    unittest.main()
