"""The subagent guard (.claude/hooks/subagent_guard.py): every git and gh write by a subagent is blocked except make
ready and make sync-main, behind any wrapper, while searches for those words pass. Command text is data here, never
run; host names are fake. The config names the project's own publish and deploy scripts (CONFIG)."""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from guards_case import ROOT, SUBAGENT_GUARD, load, run  # noqa: E402

# What a project would list in tools/agent/guard_config.json: its deploy, publish and host scripts.
CONFIG = {"subagent": {"blocked_programs": ["sync_package.sh", "deploy_site.sh", "ship_prod.sh", "publish_bus.py"],
                       "blocked_prefixes": ["host_"], "blocked_make": ["ops-pull", "data-pull", "db-pull",
                                                                       "bus-clean"]}}
_SAVED = os.environ.get("CLAUDE_GUARD_CONFIG")


def setUpModule() -> None:
    import json
    import tempfile
    global _TMP
    _TMP = tempfile.TemporaryDirectory()
    path = os.path.join(_TMP.name, "guard_config.json")
    Path(path).write_text(json.dumps(CONFIG), encoding="utf-8")
    os.environ["CLAUDE_GUARD_CONFIG"] = path


def tearDownModule() -> None:
    if _SAVED is None:
        os.environ.pop("CLAUDE_GUARD_CONFIG", None)
    else:
        os.environ["CLAUDE_GUARD_CONFIG"] = _SAVED
    _TMP.cleanup()


class SubagentGuard(unittest.TestCase):
    def test_make_ready_is_the_one_way_to_ship(self) -> None:
        for command in ('make ready FILES="a.py b.md" MSG="fix(x): git commit wording"',
                        "make ready FILES=a.py MSG=m TITLE=t BODY_FILE=/tmp/body.md",
                        "make ready MSG='fix: deploy-prod docs' 2>&1",
                        "python3 tools/agent/ready.py --files a.py --msg 'fix: git push text'",
                        "python3 ./tools/agent/ready.py --help"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 0)
        for command in ("git commit -m x", "git add a.py", "git push -u origin HEAD", "gh pr create --fill",
                        "gh pr merge 5", "gh pr merge 5 --merge --auto", "make deploy-prod",
                        "make ready && git push origin main", "make ready; gh pr merge 5",
                        "make ready deploy-prod", "make ready redeploy", "make -C /tmp ready",
                        "make ready CMD=x", "make ready MAKEFLAGS=-n", "READY_ATTRIBUTION=/tmp/x make ready",
                        "env FOO=1 make ready", "make ready ready", "python3 tools/agent/ready.py --force",
                        "git push --force origin HEAD", "git push origin HEAD:main",
                        "./tools/ops/sync_package.sh --a --b"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)

    def test_make_sync_main_passes_in_its_own_forms_only(self) -> None:
        for command in ("make sync-main", "make sync-main CONTINUE=1", "make sync-main ABORT=1",
                        "python3 tools/agent/sync_main.py", "python3 tools/agent/sync_main.py --continue",
                        "python3 ./tools/agent/sync_main.py --abort", "make sync-main 2>&1",
                        "make sync-main && make ready FILES=a.py MSG=m"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 0)
        for command in ("git merge origin/main", "git fetch origin", "git merge --continue", "git merge --abort",
                        "make sync-main CONTINUE=1 ABORT=1", "make sync-main FOO=1", "make sync-main CONTINUE=yes",
                        "make -C /tmp sync-main", "make sync-main deploy-prod", "make sync-main sync-main",
                        "make sync-main ready", "GIT_DIR=/tmp/x make sync-main", "env A=1 make sync-main",
                        "python3 tools/agent/sync_main.py --continue --abort",
                        "python3 tools/agent/sync_main.py -X theirs", "python3 tools/agent/sync_main.py origin/x",
                        "make sync-main; git push origin HEAD"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)

    def test_make_ready_values_that_make_would_expand_are_blocked(self) -> None:
        for command in ("make ready FILES=x MSG='$(shell git push --force origin HEAD:main)'",
                        'make ready FILES=x MSG="$(shell ssh box true)"', "make ready FILES=x TITLE='${HOME}'",
                        "make ready FILES=x MSG='a' BODY='`id`'"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)
        for command in ("make ready FILES=x MSG='fix: costs $5' BRANCH=agent/claude/topic",):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 0)

    def test_review_fixes_on_an_open_pr_go_through_make_ready_only(self) -> None:
        # the new description and a commit message of more than one line go in files; ready.py runs gh pr edit
        for command in ("make ready FILES=a.py MSG_FILE=/tmp/msg.md BODY_FILE=/tmp/body.md",
                        "make ready FILES=a.py MSG=m BODY_FILE=/tmp/body.md REMOTE=1",
                        "python3 tools/agent/ready.py --files a.py --msg-file /tmp/msg.md --body-file /tmp/body.md",
                        "python3 tools/agent/ready.py --files a.py --msg m --remote"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 0)
        for command in ("gh pr edit 7 --body-file /tmp/body.md", "gh pr edit --body x",
                        "gh pr edit 7 --title x", "make ready BODY_FILE=/tmp/b.md && gh pr edit 7 --body-file b.md",
                        "make ready FILES=x MSG_FILE='$(shell gh pr edit 7)'", "make ready FILES=x MSG='a\nb'",
                        "make ready FILES=x TRAILERS=/tmp/t.json",
                        "python3 tools/agent/ready.py --msg-file m.md --gh-args edit"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)

    def test_heredoc_code_fed_to_an_interpreter_is_read(self) -> None:
        for command in ("python3 - <<'EOF'\nimport subprocess\nsubprocess.run(['git', 'push'])\nEOF",
                        "python3 <<EOF\nimport os\nos.system('./tools/ops/deploy_site.sh')\nEOF",
                        "node <<'JS'\nrequire('child_process').exec('ssh box.example.invalid reboot')\nJS"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)
        for command in ("python3 - <<'EOF'\nprint(open('a.txt').read())\nEOF",):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 0)

    def test_deploys_are_blocked_through_make(self) -> None:
        self.assertEqual(run(SUBAGENT_GUARD, "make deploy-site", str(ROOT)).returncode, 2)
        self.assertEqual(run(SUBAGENT_GUARD, "make check", str(ROOT)).returncode, 0)

    def test_make_land_is_blocked(self) -> None:  # it merges a PR
        for command in ("make land PR=12", "make land PR=12 SQUASH=1", "make -s land PR=12"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)
        self.assertEqual(run(SUBAGENT_GUARD, "grep -n land Makefile", str(ROOT)).returncode, 0)

    def test_land_py_run_directly_is_blocked(self) -> None:  # make land's script, called without make
        for command in ("python3 tools/agent/land.py 12", "tools/agent/land.py 12", "./tools/agent/land.py --pr 12",
                        "env python3 tools/agent/land.py 12", "cd tools/agent && python3 land.py 12"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)
        for command in ("grep -n merge tools/agent/land.py", "python3 -m unittest tools/audit/tests/test_land.py"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 0)

    def test_triage_is_blocked(self) -> None:  # it starts headless Claude processes
        for command in ("make triage PR=12 FINDINGS=/tmp/f.json", "make -s triage PR=12", "tools/agent/triage.py 12",
                        "python3 tools/agent/triage.py 12 --findings f.json", "cd tools/agent && python3 triage.py 1"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)
        for command in ("grep -n triage Makefile", "python3 -m unittest tools/audit/tests/test_triage.py"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 0)

    def test_reading_git_that_writes_or_runs_is_blocked(self) -> None:
        for command in ("git show --output=/tmp/x HEAD:README.md", "git show --output /tmp/x HEAD",
                        "git grep --open-files-in-pager=sh foo", "git grep -Osh foo", "git grep -O foo",
                        "git grep -iOsh foo", "git grep --open-files=sh foo", "git diff --ext-diff HEAD~1",
                        "git log -p --textconv", "git diff --outp=/tmp/x", "git -C . show --output=/tmp/x HEAD",
                        "git --exec-path=/tmp/bin log", "ssh -o BatchMode=yes box git log -Ofoo",
                        "ssh -o BatchMode=yes box git show --output /tmp/x HEAD"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)
        for command in ("git show HEAD:README.md", "git grep -n foo", "git grep --text foo", "git diff --stat HEAD~1",
                        "git log --oneline -5", "git diff --no-ext-diff --no-textconv", "git grep -- --output",
                        "git log -S needle", "grep -n -- --output tools/x.py"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 0)

    def test_configured_pulls_are_blocked(self) -> None:
        for command in ("make ops-pull", "make data-pull", "tools/ops/host_pull_ops.sh", "./tools/ops/host_pull_data.sh",
                        "bash tools/ops/host_pull_data.sh", "timeout 60 tools/ops/host_pull_data.sh"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)
        for command in ("grep -n data-pull Makefile", "sed -n 1,20p tools/ops/host_pull_data.sh"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 0)

    def test_ssh_that_only_reads_is_allowed(self) -> None:
        for command in (
            "ssh box tail -n 50 ~/logs/app.log",
            "ssh -p 2222 user@example.invalid cat /srv/stamp.txt",
            'ssh box "pgrep -fl app; sha256sum ~/data/app.db"',
            "ssh -o ConnectTimeout=5 box systemctl status nginx | head",
            "ssh box git -C ~/app log -1 --oneline",
            "ssh box git -C ~/app log -p -1",
            "grep -rn sshd docs",
            "ssh box cat ~/app/host_quit_app.sh",
            "ssh -p 2222 -o ConnectTimeout=5 box2 cat /srv/stamp.txt",
            "timeout 10 ssh box uptime",
            "make check && git log -1",
            "git log --oneline -3 # recent",
            "ssh box cat x 2>&1 | head",
            "ssh box tail -n 5 x 2>/dev/null",
            "tools/ops/deploy_status.sh --a --b",
            "python3 -m unittest tools.audit.tests.test_guards",
            "timeout 30 grep -rn deploy docs",
            "timeout 30 grep -rn 'git push' .",
            "time grep -r sync_package.sh .",
            "env FOO=1 grep -rn ssh .",
            "if grep -q 'make deploy' f; then echo y; fi",
            "timeout 60 grep -e if -e then -e else -e elif -e do -e while -e until src",
            'make status HOSTS="--a --b"',
            "gh pr view 5",
            "gh api repos/o/r/pulls",
            "git branch --list",
            "uv run pytest -q",
            "ssh box journalctl -u nginx -n 50",
        ):
            with self.subTest(command=command):
                done = run(SUBAGENT_GUARD, command, str(ROOT))
                self.assertEqual(done.returncode, 0, done.stderr)

    def test_ssh_that_writes_or_opens_a_shell_is_blocked(self) -> None:
        for command in (
            "ssh box",
            "ssh box rm -f /tmp/x",
            "ssh box 'cat a > /tmp/cmd.py'",
            "ssh box 'ls; touch x'",
            "ssh box find /tmp -delete",
            "ssh box sed -i s/a/b/ f",
            "ssh box systemctl restart nginx",
            "ssh -L 8080:localhost:80 box cat x",
            "ssh box 'echo $(reboot)'",
            "ssh box 'cat x | tee y'",
            "bash -c 'ssh box rm x'",
            "ls && ssh box reboot",
            "ssh box 'unbalanced",
            "scp a box:b",
            # found in review: comments, ssh options, writing programs and shell wrappers
            "echo a#; git push origin main",
            "ssh box 'cat x#; rm -rf y'",
            "ssh -o ProxyCommand='rm x' box cat y",
            "ssh -o LocalForward=8080:localhost:80 box cat x",
            "ssh -F cfg box cat x",
            "ssh box sed -n 'w /tmp/cmd.py' f",
            "ssh box sed s/x/y/e f",
            "ssh box git -C ~/app branch -D active",
            "ssh box git log --output=/tmp/cmd.py",
            "ssh box uniq a /tmp/cmd.py",
            "ssh box sort -uo /tmp/x a",
            "ssh -p 2222 box2 'echo (Remove-Item C:/x)'",
            "ssh -p 2222 box2 'echo $env:PATH'",
            "bash -lc 'git push'",
            "FOO='a b' git push",
            "python3 'tools/my dir/publish_bus.py'",
            # second review: env, wrappers, option values, cmd quoting, crashes, paths
            'ssh box "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.fsmonitor GIT_CONFIG_VALUE_0=reboot git status"',
            "ssh box \"GIT_PAGER='rm x' git -p log\"",
            "timeout 10 ssh box rm -rf x",
            "sudo ssh box reboot",
            "{ ssh box rm x; }",
            "(ssh box rm x)",
            "env A=1 ssh box rm x",
            "ssh box git --namespace log push",
            "ssh box systemctl -p status restart nginx",
            "ssh box git -C x -C log reset",
            "ssh box2 \"type 'a & del y'\"",
            "ssh -o '' box cat x",
            "ssh box /tmp/x/cat y",
            "git -C 'a b' commit",
            "timeout 5 git push",
            "sudo make deploy-prod",
            "./tools/ops/sync_package.sh --a --b",
            "./tools/ops/ship_prod.sh /tmp/stage",
            "bash tools/ops/ship_prod.sh /tmp/stage",
            "host_bus.cmd verbose",
            # third review: wrapper option values, conditions, interpreters, host scripts, follow
            "sudo -u admin git push",
            "timeout -s KILL 10 git push",
            "env -u X git push",
            "sudo -u admin ssh box rm x",
            "if git push; then :; fi",
            "while ssh box rm x; do :; done",
            "watch -n 2 'git push'",
            "xargs -I {} git push",
            "make redeploy COMMIT=abc HOSTS=--a",
            "./tools/ops/sync_package.sh abc --a",
            "tools/ops/host_quit_app.sh --for-deploy",
            "tools/ops/host_update.sh",
            "make ops-pull",
            "make db-pull",
            "bash -x tools/ops/sync_package.sh --a",
            "python3 -u publish_bus.py",
            "python3.11 publish_bus.py",
            "uv run tools/x/publish_bus.py",
            "dash -c 'git push'",
            'python3 -c "import os; os.system(\'ssh box reboot\')"',
            "ssh box tail -f /var/log/syslog",
            "ssh box docker logs --follow web",
            "ssh box git status",
            # fourth review: substitution, grouping, launchers, inline code, gh, find -exec, follow flags
            "(git push)",
            "echo $(git push)",
            "a=$(git push origin HEAD)",
            "echo `git push`",
            "uv run git push",
            "uv run make deploy-prod",
            'python3 -c "import os; os.popen(\'git push\')"',
            "perl -ne 'system(\"git push\")' x",
            "gh pr merge 5 --merge",
            "gh api -X DELETE repos/o/r/git/refs/heads/x",
            "git pull",
            "git branch -D main",
            "git worktree remove x",
            "find . -maxdepth 0 -exec git push \\;",
            "ssh box journalctl -xef",
            "ssh box tail -n5 -qf x",
            "ssh box docker logs --tail 5 -tf web",
            'ssh box "head x >/dev/null_evil"',
        ):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)

    def test_variables_set_in_the_line_are_checked_as_they_expand(self) -> None:
        for command in ('F="push origin"; git $F', "G=git; $G push", "F=push; git ${F}", "F=push; eval \"git $F\"",
                        "F=push; bash -c 'git $F'", "S=tools/ops/sync_package.sh; $S --a",
                        "A=push; B=$A; git $B", 'F="a b"; make ready FILES=$F MSG=m'):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)
        for command in ('F="a.py b.py"; mypy $F', "F=log; git $F --oneline", 'F="a b"; make ready FILES="$F" MSG=m',
                        "export F=log; git $F -1", "X=1; echo $X; git log"):
            with self.subTest(command=command):
                done = run(SUBAGENT_GUARD, command, str(ROOT))
                self.assertEqual(done.returncode, 0, done.stderr)

    def test_unresolved_expansions_in_guarded_commands_are_blocked(self) -> None:
        for command in ("git log $X", "git $(echo push)", "git `echo push`", "a=$(git rev-parse HEAD); git log $a",
                        "${G} push", "sudo $X", "find . -exec $X \\;", "$(echo /usr/bin/git) push", "$0 -c 'git push'",
                        "echo push; git $_", "F=push; git ${F:-log}", "python3 $F", "source $F", "make $T",
                        "F=log; read F; git $F", "F=log; for F in push; do git $F; done", "F=log; F=push; git $F",
                        "F='a;b'; git $F", "gh pr $X 5"):
            with self.subTest(command=command):
                done = run(SUBAGENT_GUARD, command, str(ROOT))
                self.assertEqual(done.returncode, 2)
        self.assertIn("cannot resolve", run(SUBAGENT_GUARD, "git log $X", str(ROOT)).stderr)

    def test_only_earlier_top_level_assignments_count(self) -> None:
        for command in ("git $F; F=log", "(F=log); git $F", "{ F=log; }; git $F", "if true; then F=log; fi; git $F",
                        "true && F=log; git $F", "false || F=log; git $F", "F=log | cat; git $F", "F=log & git $F",
                        "echo $(F=log); git $F", "bash -c 'F=log'; git $F"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)
        for command in ("F=log && git $F -1", "F=log\ngit $F -1", "(true); F=log; git $F -1"):
            with self.subTest(command=command):
                done = run(SUBAGENT_GUARD, command, str(ROOT))
                self.assertEqual(done.returncode, 0, done.stderr)

    def test_literal_for_loops_bind_each_word(self) -> None:
        guard = load(SUBAGENT_GUARD, "subagent_guard_loops")
        guard.configure(CONFIG)
        for command in (
            'for p in a.csv b.csv; do python3 tools/x/query.py node "$p"; done',
            'for t in a.py b.py; do python3 -m unittest -q "$t"; done', 'for n in 12 14; do gh pr view "$n"; done',
            "for a in log show; do for b in HEAD main; do git $a $b; done; done",
            'for p in x.py; do python3 -m unittest discover -s tools/audit/tests -p "$p"; done',     # -p sets nothing
            'cd /w; for q in alpha beta.csv; do echo "== $q"; python3 tools/x/query.py find "$q" 2>&1 | head -12; '
            'done; git ls-files -s vendor | head',
            'cd /w/tools/x; for t in test_a test_b; do echo "== $t"; python3 -m unittest tests.$t 2>&1 | tail -3; done',
            "cd /w; for n in 12 14; do gh pr view $n --json number,state -q '[.number,.state]|@tsv'; done",
            'cd /w; for p in docs/a.md docs/b.md; do echo "$p $(git log -1 --format=%ad --date=short -- $p)"; done',
            "for n in borders grid; do c=$(git grep -lw \"$n\" -- docs | wc -l | tr -d ' '); echo \"$n $c\"; done",
            "cd /w; F=tools/x/y.py; sed -n 12p $F; git show origin/main:$F | awk 'length($0)>120' | wc -l",
        ):
            with self.subTest(command=command):
                self.assertEqual(guard.problem(command), "")
        for command in (
            'for b in main x; do git push origin "$b"; done', "for s in log push; do git $s; done",
            "for a in log; do for b in show push; do git $b; done; done", "for p in log; do :; done; git $p",
            "for f in *.py; do git log -- $f; done", "for c in $(git log --format=%h); do git show $c; done",
            "for f in a/{b,c}; do git log -- $f; done", 'for f in "$X"; do git log $f; done',
            "for p in log; do p=push; git $p; done", "for p in log; do read p; git $p; done",
            "for p in log; do printf -vp push; git $p; done",
            "for p in log; do for p in push; do :; done; git $p; done",
            "bash -c 'for p in log; do git $p; done'", "for PATH in /tmp; do git log; done",
            "for p in log; do echo $(git $p push); done; for q in push; do echo $(git $q); done",
            # a nested shell, eval or watch reads its text again, without the loop's name
            "for p in status; do bash -c 'git $p push origin'; done",
            'for p in status; do bash -c "git \\$p push origin"; done',
            "for p in status; do eval 'git $p push origin'; done",
            "for p in status; do sh -c 'echo $(git $p push)'; done",
            "for p in status; do echo $(bash -c 'git $p push'); done",
        ):
            with self.subTest(command=command):
                self.assertNotEqual(guard.problem(command), "")
        words = " ".join(f"w{i}" for i in range(17))
        done = run(SUBAGENT_GUARD, f"for a in {words}; do for b in {words}; do git $a $b; done; done", str(ROOT))
        self.assertEqual(done.returncode, 2)
        self.assertIn("too many loop combinations", done.stderr)
        self.assertEqual(guard.block_rule(done.stderr), "unresolved expansion")

    def test_a_line_that_names_ifs_leaves_unquoted_expansions_unresolved(self) -> None:
        guard = load(SUBAGENT_GUARD, "subagent_guard_ifs")
        guard.configure(CONFIG)
        for command in ("IFS=x; for v in pushxorigin; do git $v; done", "for v in pushxorigin; do IFS=x; git $v; done",
                        "IFS=@; for v in push@origin; do git $v; done", "IFS=x; V=pushxorigin; git $V",
                        "V=pushxorigin; IFS=x git $V", "V=pushxorigin; export I\"\"FS=x; git $V",
                        "V=pushxorigin; bash -c 'IFS=x'; git $V"):
            with self.subTest(command=command):
                self.assertIn("cannot resolve", guard.problem(command))
        self.assertEqual(guard.problem('IFS=x; for v in a b; do python3 tools/x/query.py node "$v"; done'), "")
        self.assertEqual(guard.problem('IFS=x; V=log; git "$V" -1'), "")

    def test_names_a_builtin_or_zsh_may_change_stay_unresolved(self) -> None:
        guard = load(SUBAGENT_GUARD, "subagent_guard_implicit")
        guard.configure(CONFIG)
        for command in (
            'declare "$(printf I)FS=x"; c=.xpush; git -C $c', "x=I; export ${x}FS=x; c=.xpush; git -C $c",
            # read, select, mapfile and getopts set a name the line does not write out
            "REPLY=status; read <<< push; git $REPLY", "for REPLY in status; do read; git $REPLY; done <<< push",
            "REPLY=log; select x in a; do :; done; git $REPLY", "MAPFILE=log; mapfile <<< push; git $MAPFILE",
            "OPTARG=log; getopts a: x -a push; git $OPTARG", "p=log; read -r p <<< push; git $p",
            "p=log; mapfile p <<< push; git $p", "p=log; getopts ab p; git $p",
            # zsh reads a subscript or a modifier after a bare name
            "c=xpush; git $c[2,-1]", "c=push; git $c:s/p/p/", "c=x; git $c(e)", "for c in x; do git $c[1]; done",
        ):
            with self.subTest(command=command):
                self.assertIn("cannot resolve", guard.problem(command))
        for command in ("c=log; git ${c} -1", "declare F=log; git $F -1", "for c in log; do git ${c}; done"):
            with self.subTest(command=command):
                self.assertEqual(guard.problem(command), "")

    def test_builtins_spelled_with_quotes_still_set_their_names(self) -> None:
        guard = load(SUBAGENT_GUARD, "subagent_guard_spelled")
        guard.configure(CONFIG)
        for command in ('REPLY=log; re""ad <<< push; git $REPLY', "REPLY=log; re''ad <<< push; git $REPLY",
                        "REPLY=log; r\\ead <<< push; git $REPLY", 'MAPFILE=log; "mapfile" <<< push; git $MAPFILE',
                        "OPTARG=log; get''opts a: x -a push; git $OPTARG",
                        "REPLY=log; trap 're\"\"ad <<< push' DEBUG; git $REPLY",
                        # a name spelled with quotes is still the name it sets
                        'pp=log; read -r p""p <<< push; git $pp', "c=log; echo ${c::=push}; git $c"):
            with self.subTest(command=command):
                self.assertIn("cannot resolve", guard.problem(command))

    def test_regex_matches_set_their_match_names(self) -> None:
        guard = load(SUBAGENT_GUARD, "subagent_guard_rematch")
        guard.configure(CONFIG)
        for name in ("BASH_REMATCH", "MATCH", "match", "MBEGIN", "MEND", "mbegin", "mend"):
            with self.subTest(name=name):
                self.assertIn("cannot resolve", guard.problem(f"{name}=log; [[ push =~ p.* ]]; git ${name}"))
        for command in ("match=log; [[ push = (#b)(p*) ]]; git $match", "MATCH=log; pcre_match p.* push; git $MATCH"):
            with self.subTest(command=command):
                self.assertIn("cannot resolve", guard.problem(command))
        self.assertEqual(guard.problem("MATCH=log; git $MATCH -1"), "")

    def test_zsh_parameter_flags_are_unresolved(self) -> None:
        guard = load(SUBAGENT_GUARD, "subagent_guard_zsh_flags")
        guard.configure(CONFIG)
        for command in ("c=push; git $=c", "c=push; git $~c", "c=push; git $^c", "c=push; git $+c",
                        "c=push; git $#c", 'c=push; git "$=c"', "c=push; git ${=c}", "c=push; git $==c"):
            with self.subTest(command=command):
                self.assertIn("cannot resolve", guard.problem(command))
        self.assertEqual(guard.problem("git log --format='$=c'"), "")

    def test_a_name_the_line_does_not_write_out_may_set_any_name(self) -> None:
        guard = load(SUBAGENT_GUARD, "subagent_guard_computed")
        guard.configure(CONFIG)
        for command in (
            'read -r "$(printf I)FS" <<< x; c=.xpush; git -C $c', 'printf -v "$(printf I)FS" x; c=.xpush; git -C $c',
            'printf -v"$(printf I)FS" x; c=.xpush; git -C $c', 'mapfile -t "$(printf I)FS" <<< x; c=.xpush; git -C $c',
            'readarray "$(printf I)FS" <<< x; c=.xpush; git -C $c',
            'getopts a: "$(printf I)FS" -a x; c=.xpush; git -C $c', "x=I; let ${x}FS=1; c=.1push; git -C $c",
            # any name, not only IFS: quoted expansions stay unresolved too
            "c=log; read -r $'\\x63' <<< push; git \"$c\"", "c=log; printf -v $'\\x63' push; git \"$c\"",
            "c=log; declare -n r=$'\\x63'; r=push; git $c", "for c in log; do read -r $'\\x63' <<< push; git $c; done",
            # arithmetic sets a name a value spells
            "x=I; y=FS=7; v=$x$y; (( n, v )); c=.7push; git -C $c", "x=I; (( ${x}FS = 1 )); c=.1push; git -C $c",
            "x=I; y=FS=7; v=$x$y; [[ 1 -eq v ]]; c=.7push; git -C $c",
        ):
            with self.subTest(command=command):
                self.assertIn("cannot resolve", guard.problem(command))
        for command in ('read -r x <<< "$HOME"; F=log; git $F -1', "read -r x; F=log; git $F -1",
                        "printf '%s' \"$HOME\"; F=log; git $F -1", "mapfile -t lines < a.txt; F=log; git $F -1"):
            with self.subTest(command=command):
                self.assertEqual(guard.problem(command), "")

    def test_program_names_the_line_hides_are_blocked(self) -> None:
        guard = load(SUBAGENT_GUARD, "subagent_guard_hidden_program")
        guard.configure(CONFIG)
        for command in ("noglob git push", "nocorrect git push", "- git push", "=git push", "noglob =git push",
                        "arch -arm64 git push", "trap 'git push' EXIT; ls", "hash -p /usr/bin/git g; g push",
                        "hash g=/usr/bin/git; g push"):
            with self.subTest(command=command):
                self.assertNotEqual(guard.problem(command), "")
        self.assertEqual(guard.problem("hash -r; hash"), "")

    def test_review_false_positives_pass(self) -> None:
        guard = load(SUBAGENT_GUARD, "subagent_guard_review_fp")
        guard.configure(CONFIG)
        for command in ("command -v python3", "command -v node", "bash --version", "sh --version", "zsh --version",
                        "python3", "node", "f=a.py; git diff -- $f; echo ${HOME:-/tmp}",
                        "f=a.py; git diff -- $f; echo ${f:-none}", "d=tools; git -C $d log -1; [[ ${d:0:1} == t ]]",
                        "f=a.py; git diff -- $f; [ $? -eq 0 ] && echo ok", "f=a.py; git log -1 -- $f; echo ${arr[0]}",
                        "f=a.py; git log -1 -- $f; n=$((n+1))", 'f=a.py; make ready FILES="$f" MSG="fix: let it pass"',
                        "n=0; ((n++)); f=a.py; git diff -- $f", "f=a.py; git diff -- $f; source .venv/bin/activate",
                        "f=a.py; git diff -- $f; . ./env.sh"):
            with self.subTest(command=command):
                self.assertEqual(guard.problem(command), "")
        # after source, the names the commands after it use are unresolved
        for command in ("f=a.py; source ./env.sh; git diff -- $f", "for c in log; do source ./x.sh; git $c; done"):
            with self.subTest(command=command):
                self.assertIn("cannot resolve", guard.problem(command))

    def test_code_a_shell_reads_from_stdin_is_read_or_blocked(self) -> None:
        guard = load(SUBAGENT_GUARD, "subagent_guard_stdin_code")
        guard.configure(CONFIG)
        for command in ("bash <<< 'git push'", "zsh <<<'git push'", "python3 <<< 'import os; os.system(\"git push\")'",
                        "bash < <(printf 'g\\x69t push')", "bash <(printf 'g\\x69t push')",
                        "printf 'g\\151t push' | bash", "printf 'g\\151t push' | bash -",
                        "printf 'g\\151t push' | bash /dev/stdin", "printf 'g\\151t push' | zsh -s",
                        "printf x | python3", "c=log; source <(printf '\\x63=push'); git $c",
                        "printf x | python3 -u -", "printf x | python3 -I", "printf x | python3 -W ignore",
                        "printf x | perl -I lib", "printf x | ruby -I lib", "printf x | ruby -r json",
                        "printf x | node -r fs",
                        "printf 'git push' | sh -s -- a", ". /dev/stdin <<< 'ls'", "source -",
                        "printf 'git push' | xargs -0 bash -c",
                        "c=log; . ./env.sh; git $c"):
            with self.subTest(command=command):
                self.assertNotEqual(guard.problem(command), "")
        for command in ("bash <<EOF\nls\nEOF", "python3 - <<EOF\nprint(1)\nEOF", "python3 -V", "bash tools/check.sh",
                        "bash -c ls", "grep x <<< 'a<<b'", "diff <(git log -1) <(git log -2)",
                        "source .venv/bin/activate; python3 -m unittest"):
            with self.subTest(command=command):
                self.assertEqual(guard.problem(command), "")

    def test_common_read_only_lines_pass(self) -> None:
        guard = load(SUBAGENT_GUARD, "subagent_guard_read_only")
        guard.configure(CONFIG)
        for command in ("make orient", "git status", "git log --oneline", "git diff", "grep -rn read .",
                        "python3 tools/agent/orient.py", "gh pr diff 3", "for f in a b; do echo $f; done"):
            with self.subTest(command=command):
                self.assertEqual(guard.problem(command), "")

    def test_corpus_of_ordinary_lines_passes_and_bypasses_block(self) -> None:
        """guard_corpus.json: lines a subagent runs every day (each passed before the guard learned the bypasses),
        and lines that hide a git write. The write words are spelled pXsh and mXrge in the file."""
        guard = load(SUBAGENT_GUARD, "subagent_guard_corpus")
        guard.configure(CONFIG)
        corpus = json.loads((Path(__file__).resolve().parent / "guard_corpus.json").read_text(encoding="utf-8"))
        for key, blocks in (("pass", False), ("block", True)):
            for line in corpus[key]:
                command = line.replace("pXsh", "pu" + "sh").replace("mXrge", "mer" + "ge")
                with self.subTest(command=command):
                    self.assertEqual(bool(guard.problem(command)), blocks)

    def test_assignments_after_and_and_stay_unresolved(self) -> None:
        guard = load(SUBAGENT_GUARD, "subagent_guard_and")
        guard.configure(CONFIG)
        for command in ("cd /tmp; F=log; git $F -1", "F=log && git $F -1"):
            with self.subTest(command=command):
                self.assertEqual(guard.problem(command), "")
        # when the left side fails, F keeps what the shell's profile gave it, which the guard cannot see
        self.assertNotIn("CLAUDE_GUARD_PROFILE_F", os.environ)
        for command in ("false && CLAUDE_GUARD_PROFILE_F=x; git $CLAUDE_GUARD_PROFILE_F origin",
                        "cd /tmp && F=log; git $F -1", "cd /tmp && export F=log; git $F",
                        "true && F=a && G=b; git log $F$G", "cd /tmp && F=$(echo log); git $F",
                        "F=x git show origin/main:$F", "F=$(git ls-files | head -1); git diff -- $F",
                        "F=log; echo ${F:=push}; git $F"):
            with self.subTest(command=command):
                self.assertIn("cannot resolve", guard.problem(command))
        message = run(SUBAGENT_GUARD, "F=$(echo log); git $F", str(ROOT)).stderr
        self.assertIn("What passes", message)
        self.assertIn("for NAME in", message)
        self.assertIn("not after `&&`", message)

    def test_ansi_c_quoting_with_an_escape_is_blocked(self) -> None:
        for command in ("git $'\\x70ush' origin HEAD", "git $'\\160ush'", "$'\\x67it' push", "python3 $'\\x2e'"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)
        for command in ("git $'log' -1", "echo $'a\\tb'", "grep $'\\t' f"):
            with self.subTest(command=command):
                done = run(SUBAGENT_GUARD, command, str(ROOT))
                self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(run(SUBAGENT_GUARD, "git $'push'", str(ROOT)).returncode, 2)     # decoded, then checked

    def test_only_the_value_of_an_unquoted_expansion_splits(self) -> None:
        guard = load(SUBAGENT_GUARD, "t_subagent_guard_split")
        mark = guard.shell_parse.QUOTED_DOLLAR
        self.assertEqual(guard.expand_word("--grep=a$F", {"F": "x y"}), (["--grep=ax", "y"], []))
        self.assertEqual(guard.expand_word("$F", {"F": ""}), ([], []))
        self.assertEqual(guard.expand_word(f"a {mark}F", {"F": "x y"}), (["a x y"], []))

    def test_quoted_dollars_and_unguarded_commands_stay_allowed(self) -> None:
        for command in ("git log --grep='$F'", "grep -n '$HOME' x", 'grep "$HOME" x', 'grep -n "foo\\$" x',
                        "echo $HOME", "cd $HOME && git log", "git log --format='%H $x'", "$HOME/bin/python3 x.py",
                        "$(git rev-parse --show-toplevel)/tools/check.sh", "make ready FILES=x MSG='fix: costs $5'",
                        "rg -n 'git \\$X' tools", "sed -n '1,$p' f"):
            with self.subTest(command=command):
                done = run(SUBAGENT_GUARD, command, str(ROOT))
                self.assertEqual(done.returncode, 0, done.stderr)

    def test_git_config_that_runs_a_program_is_blocked(self) -> None:
        for command in ("git -c core.fsmonitor=x status", "git -c core.pager=less log", "git -c Core.SshCommand=x log",
                        "git -c core.editor=vi log", "git -c core.hooksPath=/tmp/h status",
                        "git -c diff.external=x diff",
                        "git -c diff.foo.textconv=x diff", "git -c filter.lfs.smudge=x status",
                        "git -c filter.a.clean=x status", "git -c filter.a.process=x status", "git -c alias.l=!sh log",
                        "git -c credential.helper=x log", "git -c sequence.editor=x log", "git -c core.pager log",
                        "git --config-env=core.editor=ED log", "git --config-env core.hooksPath=H status",
                        "git -C . -c core.fsmonitor=x log", "git -c include.path=/tmp/c log", "GIT_PAGER=x git -p log",
                        "export GIT_PAGER=x; git -p log", "GIT_CONFIG_COUNT=1 git log", "GIT_SSH_COMMAND=x; git log",
                        "git -c uploadpack.packObjectsHook=/tmp/x ls-remote origin",
                        "git -c protocol.ext.allow=always ls-remote ext::sh", "git -c difftool.x.cmd=y difftool",
                        "git -c core.worktree=/tmp status", "git -c", "git --config-env=protocol.allow=E log",
                        "PATH=./bin git log", "XDG_CONFIG_HOME=/x/cfg git log", "HOME=/tmp git log",
                        "LD_PRELOAD=/tmp/x.so git log", "DYLD_INSERT_LIBRARIES=/tmp/x git log",
                        "GIT_PROXY_COMMAND=x git log", "GIT_TEMPLATE_DIR=/tmp/t git log", "SSH_ASKPASS=x git log",
                        "GIT_SSH_COMMAND=x make ready FILES=a MSG=m",
                        "export GIT_SSH_COMMAND=x; make ready FILES=a MSG=m", "HOME=/tmp gh pr view 5",
                        "export PATH=./bin; python3 tools/agent/ready.py --help"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)
        for command in ("git -c user.name=x log", "git -c color.ui=never log --oneline", "FOO=1 git log",
                        "git -c core.quotepath=off status --short", "GIT_PAGER=x; ls",
                        "git -c advice.detachedHead=false log",
                        "git -c safe.directory=/x log", "git -c commit.gpgsign=false log", "PATH=./bin ls",
                        "make remote CMD=./tools/check.sh", "make ready FILES=a MSG=m", "git -C . log --oneline -3",
                        "git rev-parse --show-toplevel", "git status --porcelain", "git diff --name-only origin/main"):
            with self.subTest(command=command):
                done = run(SUBAGENT_GUARD, command, str(ROOT))
                self.assertEqual(done.returncode, 0, done.stderr)


class SubagentGuardThroughTheParser(unittest.TestCase):
    """Forms the shared parser added to the subagent guard."""

    def test_more_forms_are_blocked(self) -> None:
        for command in ("echo $(echo $(git push))", 'echo "$(git push)"', "bash <<EOF\ngit push\nEOF",
                        "time -p git push", "nice -n 5 git push", "echo x | xargs -n1 git push",
                        "echo $(make deploy-prod", "ssh box.example.invalid 'cat x", "2>&1 git push",
                        "2>/dev/null git push", "setsid git push", "flock /tmp/l git push", "doas git push"):
            with self.subTest(command=command):
                self.assertEqual(run(SUBAGENT_GUARD, command, str(ROOT)).returncode, 2)

    def test_heredoc_text_and_searches_pass(self) -> None:
        for command in ("cat > /tmp/notes.txt <<'EOF'\ngit push is the main session's\nEOF",
                        "grep -rn 'git push' docs", "echo ssh", "ssh box.example.invalid uptime",
                        "$(git rev-parse --show-toplevel)/tools/check.sh", '"/Applications/My App/x" --version'):
            with self.subTest(command=command):
                done = run(SUBAGENT_GUARD, command, str(ROOT))
                self.assertEqual(done.returncode, 0, done.stderr)


class SpecForms(unittest.TestCase):
    """The acceptance forms, the message, config switches and a guard that fails."""

    def test_acceptance_forms(self) -> None:
        for command in ("git push", "timeout 9 git push", "timeout 5 git push", "gh pr create --fill",
                        "gh release create v1", "gh api -X POST repos/o/r/issues", "git rebase main",
                        "git reset --hard", "git stash", "git clean -fd", "git restore a.py", "make deploy",
                        "sh -c 'git commit -m x'", "env A=1 git push", "sudo git push", "echo x | xargs git push",
                        "find . -exec git push \\;", "echo `git push`", "ssh box.example.invalid 'cat x > y'",
                        "ssh box.example.invalid cat $HOME/x"):
            with self.subTest(command=command):
                done = run(SUBAGENT_GUARD, command, str(ROOT))
                self.assertEqual(done.returncode, 2)
                self.assertRegex(done.stderr, r"^Blocked for subagents \([^)]+\): .*Report it to the main session")
        for command in ("grep push x", "grep -rn 'git push' .", "make ready FILES=a.py MSG=m",
                        "python3 tools/agent/ready.py --files a.py --msg m", "ssh box.example.invalid uptime"):
            with self.subTest(command=command):
                done = run(SUBAGENT_GUARD, command, str(ROOT))
                self.assertEqual(done.returncode, 0, done.stderr)

    def test_ssh_can_be_turned_off(self) -> None:
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.json")
            Path(path).write_text(json.dumps({"subagent": {"ssh_read_only": False}}), encoding="utf-8")
            done = run(SUBAGENT_GUARD, "ssh box.example.invalid uptime", str(ROOT), CLAUDE_GUARD_CONFIG=path)
        self.assertEqual(done.returncode, 2)
        self.assertIn("(ssh off)", done.stderr)

    def test_an_internal_error_blocks(self) -> None:
        for payload in ("not json", '{"tool_input": "not a mapping"}'):
            with self.subTest(payload=payload):
                import subprocess
                done = subprocess.run([sys.executable, str(SUBAGENT_GUARD)], input=payload, capture_output=True,
                                      text=True)
                self.assertEqual(done.returncode, 2)
                self.assertIn("(guard error)", done.stderr)

    def test_a_config_that_cannot_be_read_blocks(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.json")
            Path(path).write_text("{not json", encoding="utf-8")
            done = run(SUBAGENT_GUARD, "ls", str(ROOT), CLAUDE_GUARD_CONFIG=path)
        self.assertEqual(done.returncode, 2)
        self.assertIn("(guard error)", done.stderr)

    def test_the_guard_loads_in_process(self) -> None:
        guard = load(SUBAGENT_GUARD, "t_subagent_guard_load")
        self.assertEqual(guard.problem("ls"), "")
        self.assertIn("git push", guard.problem("timeout 5 git push"))


if __name__ == "__main__":
    unittest.main()
