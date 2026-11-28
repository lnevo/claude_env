"""The main guard (.claude/hooks/main_guard.py): commits and pushes to main, force-pushes, admin merges, the main
checkout, auto-merges beside the land queue, and the configured checks (ask patterns, forbidden text, live lock),
each found behind substitutions, wrappers, xargs, find -exec and shells. Command text is data here, never run: git
runs only in temporary repos and hosts end in example.invalid."""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from guards_case import MAIN_GUARD, git_repo, load, mock_env, run, write_config  # noqa: E402

GUARD = load(MAIN_GUARD, "t_main_guard_test")
HIDDEN = ("echo $({})", "echo `{}`", "true && {}", "sh -c '{}'", "bash -lc '{}'", "env A=1 {}", "timeout 5 {}",
          "sudo {}", "nice -n 5 {}", "(cd . && {})", "echo a # ; {}", "cat <<EOF\n$({})\nEOF")


def in_process(command: str, cwd: str) -> tuple[int, str]:
    """Run the guard's main() in this process on `command` as data; returns (exit code, stdout)."""
    out = io.StringIO()
    saved = sys.stdin
    sys.stdin = io.StringIO(json.dumps({"tool_input": {"command": command}, "cwd": cwd}))
    try:
        with mock_env(CLAUDE_PROJECT_DIR=cwd), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(io.StringIO()):
            code = GUARD.main()
    finally:
        sys.stdin = saved
    return code, out.getvalue()


class Case(unittest.TestCase):
    worktrees = False

    def setUp(self) -> None:
        self.repo = git_repo(self, worktrees=self.worktrees)

    def branch(self, name: str) -> None:
        subprocess.run(["git", "-C", self.repo, "checkout", "-q", "-b", name], check=True)

    def code(self, command: str, **env: str) -> int:
        return run(MAIN_GUARD, command, self.repo, **env).returncode

    def blocked(self, command: str, rule: str, **env: str) -> None:
        done = run(MAIN_GUARD, command, self.repo, **env)
        self.assertEqual(done.returncode, 2, f"{command!r} passed")
        self.assertIn(f"Blocked ({rule}):", done.stderr)


class Pushes(Case):
    def test_push_to_main_is_blocked(self) -> None:
        for command in ("git push origin main", "git push origin HEAD:main", "git push -u origin HEAD",
                        "git status && git push", "git push origin refs/heads/main"):
            with self.subTest(command=command):
                self.blocked(command, "push to main")

    def test_force_push_is_blocked_on_any_branch(self) -> None:
        self.branch("agent/claude/x")
        for command in ("git push --force origin HEAD", "git push --force-with-lease", "git push -fu origin HEAD",
                        "git push -f", "git push origin +HEAD"):
            with self.subTest(command=command):
                self.blocked(command, "force-push")
        self.blocked("git push --all origin", "push of every branch")
        self.blocked("git push --mirror origin", "push of every branch")

    def test_agent_branch_push_passes(self) -> None:
        self.branch("agent/claude/x")
        self.assertEqual(self.code("git push -u origin HEAD"), 0)
        self.assertEqual(self.code("git push origin agent/claude/x"), 0)

    def test_hidden_pushes_are_found(self) -> None:
        self.branch("agent/claude/x")
        for form in HIDDEN:
            for push in ("git push origin main", "git push --force origin x"):
                with self.subTest(command=form.format(push)):
                    self.assertEqual(self.code(form.format(push)), 2)
        for command in ("echo main | xargs git push origin", "echo main | xargs -I{} git push origin {}",
                        "find . -maxdepth 0 -exec git push origin main \\;"):
            with self.subTest(command=command):
                self.blocked(command, "push to main")

    def test_searching_for_a_push_passes(self) -> None:
        for command in ("grep -rn 'git push origin main' wiki", "echo 'git push --force'", "git log --grep=push"):
            with self.subTest(command=command):
                self.assertEqual(self.code(command), 0)

    def test_other_repo_keeps_its_own_rules(self) -> None:
        with tempfile.TemporaryDirectory() as other:
            subprocess.run(["git", "init", "-q", "-b", "main", other], check=True)
            self.assertEqual(self.code(f"git -C {other} push origin main"), 0)
            self.assertEqual(self.code(f"cd {other} && git push origin main"), 0)
            self.assertEqual(self.code(f"git -C {other} commit -m x"), 0)


class Commits(Case):
    def test_commit_on_main_is_blocked(self) -> None:
        self.blocked("git commit -m x", "commit on main")
        self.blocked("git add a.txt && git commit -q -m x", "commit on main")
        self.blocked("echo $(git commit -m x)", "commit on main")

    def test_commit_on_agent_branch_passes(self) -> None:
        self.branch("agent/claude/x")
        self.assertEqual(self.code("git commit -m x"), 0)

    def test_branching_first_in_one_command_passes(self) -> None:
        self.assertEqual(self.code("git checkout -b agent/claude/x && git commit -m x"), 0)
        self.assertEqual(self.code("git checkout -q -b agent/claude/x && git push -u origin HEAD"), 0)
        self.assertEqual(self.code("git switch -c agent/claude/x && git push -u origin HEAD"), 0)


class Merges(Case):
    def test_admin_merge_is_blocked(self) -> None:
        for command in ("gh pr merge 3 --merge --admin", "gh -R o/r pr merge 3 --admin", "timeout 9 gh pr merge --admin",
                        "echo $(gh pr merge 3 --squash --admin)"):
            with self.subTest(command=command):
                self.blocked(command, "admin merge")

    def test_plain_merge_passes_quietly(self) -> None:
        done = run(MAIN_GUARD, "gh pr merge 3 --merge", self.repo)
        self.assertEqual((done.returncode, done.stdout), (0, ""))


class MainCheckout(Case):
    worktrees = True

    def test_commit_and_branch_switch_are_blocked(self) -> None:
        subprocess.run(["git", "-C", self.repo, "branch", "other"], check=True)
        for command in ("git commit -m x", "git switch other", "git checkout other", "git checkout -b agent/x",
                        "git switch -c agent/x", "git checkout -", "sh -c 'git checkout other'"):
            with self.subTest(command=command):
                self.blocked(command, "main checkout")

    def test_restoring_files_and_main_pass(self) -> None:
        for command in ("git checkout -- a.txt", "git checkout a.txt", "git checkout main", "git switch main",
                        "git status"):
            with self.subTest(command=command):
                self.assertEqual(self.code(command), 0)

    def test_a_worktree_commit_passes(self) -> None:
        wt = os.path.join(self.repo, ".claude", "worktrees", "t")
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-q", "-b", "agent/claude/t", wt], check=True,
                       capture_output=True)
        self.assertEqual(self.code(f"cd {wt} && git commit -m x"), 0)
        self.assertEqual(self.code(f"git -C {wt} commit -m x"), 0)
        self.blocked(f"cd {wt} && git push origin main", "push to main")


class AutoMerge(Case):
    FORMS = ("gh pr merge 5 --merge --auto", "gh pr merge 5 --auto=true", "gh -R owner/repo pr merge 5 --auto",
             "git status && gh pr merge 5 --auto", "env GH_PROMPT_DISABLED=1 gh pr merge 5 --auto",
             "/opt/homebrew/bin/gh pr merge 5 --auto", "echo $(gh pr merge 5 --auto)")
    NOT_AUTO = ("gh pr merge 5 --merge", "gh pr merge 5 --auto=false", "gh pr merge 5 --disable-auto",
                "grep -n 'gh pr merge 5 --auto' x.md", "echo --auto")

    def setUp(self) -> None:
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.queue = Path(tmp.name)

    def ticket(self, number: int, pid: int, since: float | None = None) -> None:
        (self.queue / f"{number:06d}.ticket").write_text(json.dumps(
            {"pid": pid, "pr": 7, "session": "session-x", "since": since}), encoding="utf-8")

    def test_blocked_while_the_queue_holds_a_live_ticket(self) -> None:
        self.ticket(1, os.getpid())
        for command in self.FORMS:
            with self.subTest(command=command):
                done = run(MAIN_GUARD, command, self.repo, CLAUDE_LAND_QUEUE=str(self.queue))
                self.assertEqual(done.returncode, 2)
                self.assertIn("Blocked (auto-merge beside the land queue)", done.stderr)
                self.assertIn("ticket 1 (PR #7, session-x)", done.stderr)
        for command in self.NOT_AUTO:
            with self.subTest(command=command):
                self.assertEqual(self.code(command, CLAUDE_LAND_QUEUE=str(self.queue)), 0)

    def test_passes_with_no_live_ticket(self) -> None:
        self.assertEqual(self.code("gh pr merge 5 --auto", CLAUDE_LAND_QUEUE=str(self.queue)), 0)
        dead = int(subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True,
                                  text=True).stdout)
        self.ticket(1, dead)
        self.ticket(2, os.getpid(), since=1.0)       # alive, but past the ceiling
        self.assertEqual(self.code("gh pr merge 5 --auto", CLAUDE_LAND_QUEUE=str(self.queue)), 0)

    def test_a_queue_that_cannot_be_read_blocks(self) -> None:
        (self.queue / "000001.ticket").write_text("{not json", encoding="utf-8")
        done = run(MAIN_GUARD, "gh pr merge 5 --auto", self.repo, CLAUDE_LAND_QUEUE=str(self.queue))
        self.assertEqual(done.returncode, 2)
        self.assertIn("could not be read", done.stderr)


class Configured(Case):
    def test_defaults_ask_nothing(self) -> None:
        self.assertEqual(in_process("curl -X POST https://example.invalid/x", self.repo), (0, ""))

    def test_ask_patterns_ask(self) -> None:
        path = write_config(self, {"ask_patterns": [{"pattern": r"\bcurl\b.*-X\s*POST", "reason": "posts out"}]})
        with mock_env(CLAUDE_GUARD_CONFIG=path):
            code, out = in_process("curl -X POST https://example.invalid/x", self.repo)
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "ask")
            self.assertEqual(in_process("curl https://example.invalid/x", self.repo), (0, ""))

    def fingerprints(self, *phrases: str) -> str:
        """A config whose forbidden-text file lists `phrases` by fingerprint, under the repo root as the guard
        reads it (a path relative to ROOT is not needed: an absolute one joins as itself)."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        prints = os.path.join(tmp.name, "forbidden.txt")
        Path(prints).write_text("# test words\n" + "".join("%d %s\n" % GUARD.fingerprint(p) for p in phrases),
                                encoding="utf-8")
        return write_config(self, {"forbidden_fingerprints": prints})

    def test_forbidden_text_blocks_publishing_only(self) -> None:
        self.branch("agent/claude/x")
        config = self.fingerprints("Secret Words")
        body = os.path.join(self.repo, "body.md")
        Path(body).write_text("about the secret-words plan\n", encoding="utf-8")
        for command in ("git commit -m 'the SECRET words'", "gh pr create --title t --body 'secret words'",
                        f"gh pr create --title t --body-file {body}", "gh issue comment 3 -F body.md",
                        "git commit -F - <<'EOF'\nsecret\nwords\nEOF", "git tag -a v1 -m 'secret words'"):
            with self.subTest(command=command):
                self.blocked(command, "forbidden text", CLAUDE_GUARD_CONFIG=config)
        for command in ("git commit -m 'secret plan'", "grep -rn 'secret words' .", "echo secret words"):
            with self.subTest(command=command):
                self.assertEqual(self.code(command, CLAUDE_GUARD_CONFIG=config), 0)

    def test_a_forbidden_text_check_that_cannot_load_blocks(self) -> None:
        self.branch("agent/claude/x")
        config = write_config(self, {"forbidden_fingerprints": "/nonexistent/forbidden.txt"})
        done = run(MAIN_GUARD, "git commit -m x", self.repo, CLAUDE_GUARD_CONFIG=config)
        self.assertEqual(done.returncode, 2)
        self.assertIn("Blocked (forbidden text): the forbidden-text check could not load", done.stderr)
        self.assertEqual(self.code("git status", CLAUDE_GUARD_CONFIG=config), 0)

    def test_the_fingerprint_cli(self) -> None:
        done = subprocess.run([sys.executable, str(MAIN_GUARD), "--fingerprint", "Two  Words"], capture_output=True,
                              text=True)
        self.assertEqual(done.stdout.split(), [str(n) for n in [2]] + [GUARD.fingerprint("two words")[1]])


class LiveLock(Case):
    def config(self) -> str:
        return write_config(self, {"live_lock": {"hosts": ["box.example.invalid"], "programs": ["deploy_prod.sh"],
                                                 "patterns": [r"^kubectl apply\b"], "make_targets": ["deploy-prod"],
                                                 "host_env": ["T_LIVE_HOST"]}})

    def test_only_what_reaches_the_live_systems_waits(self) -> None:
        config = self.config()
        for command in ("./tools/deploy_prod.sh", "make deploy-prod", "kubectl apply -f x.yaml",
                        "ssh box.example.invalid sudo systemctl restart web", "ssh box.example.invalid",
                        "ssh admin@box.example.invalid reboot", "ssh other.example.invalid reboot",
                        "echo $(ssh box.example.invalid reboot)", "echo box.example.invalid | xargs ssh",
                        "echo h | xargs -I{} ssh {} reboot", "timeout 5 ssh box.example.invalid rm -rf x",
                        "H=box.example.invalid; ssh $H reboot", "ssh box.example.invalid 'unbalanced"):
            with self.subTest(command=command):
                self.blocked(command, "live lock", CLAUDE_GUARD_CONFIG=config, CLAUDE_GUARD_LIVE="1",
                             T_LIVE_HOST="other.example.invalid")
        for command in ("ssh box.example.invalid uptime", "ssh box.example.invalid cat /var/log/x", "make check",
                        "grep -rn deploy_prod.sh .", "kubectl get pods", "ssh elsewhere.example.invalid reboot"):
            with self.subTest(command=command):
                self.assertEqual(self.code(command, CLAUDE_GUARD_CONFIG=config, CLAUDE_GUARD_LIVE="1"), 0)

    def test_the_lock_is_off_unless_its_flag_is_set(self) -> None:
        config = self.config()
        self.assertEqual(self.code("make deploy-prod", CLAUDE_GUARD_CONFIG=config), 0)
        self.assertEqual(self.code("make deploy-prod", CLAUDE_GUARD_CONFIG=config, CLAUDE_GUARD_LIVE="0"), 0)
        with tempfile.TemporaryDirectory() as tmp:
            flag = os.path.join(tmp, "live")
            Path(flag).write_text("by=owner\nsince=09:00\nreason=demo\n", encoding="utf-8")
            done = run(MAIN_GUARD, "make deploy-prod", self.repo, CLAUDE_GUARD_CONFIG=config,
                       CLAUDE_GUARD_LIVE_FLAG=flag)
        self.assertEqual(done.returncode, 2)
        self.assertIn("by owner, since 09:00: demo", done.stderr)


class FailsClosed(unittest.TestCase):
    def test_a_config_that_cannot_be_read_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.json")
            Path(path).write_text("[1, 2]", encoding="utf-8")
            done = run(MAIN_GUARD, "ls", tmp, CLAUDE_GUARD_CONFIG=path)
        self.assertEqual(done.returncode, 2)
        self.assertIn("Blocked (guard error)", done.stderr)

    def test_an_internal_error_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(GUARD, "repo_problem", side_effect=KeyError("x")):
            code, _out = in_process("ls", tmp)
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
