# claude_env: handoff for building an agent-ready project template (v2)

This file tells the person or agent who builds the `claude_env` template what to build. The template is a starting repo that any new project can copy. It brings the working rules, guard hooks, worktree workflow, close-out, multi-agent coordination and code-quality checks that proved themselves in an earlier project, without anything specific to that project.

v2 (2026-11-26) replaces v1 (2026-11-10, kept as `HANDOFF.v1.md`). Section 0 lists what changed.

**Leave out:** anything about one domain, such as layout hardware, host deploys, file syncing between machines, publishing pipelines, or names that must stay private. The template keeps the *mechanisms*, such as a deploy skill, a check that a private word never gets published, or a lock that holds while a live system is in use. Each new project fills in its own values. Section 8 lists what to leave out.

A working reference implementation is in `~/hart` on this Mac (paths given below). Read it for ideas, but don't copy its domain rules. Never copy a value from its `private/`, `.env.local`, tool memory or host notes.

---

## 0a. What changed since v2 (owner, 2026-11-28)

The reference repo moved on between v2 (2026-11-26) and the start of the build. The template's core takes these too (owner, 2026-11-28); read each in `~/hart` before building its part, and strip the domain as section 8 says.

- **Three skills, not four.** `handoff` was folded into `coordinate` (`~/hart/.claude/skills/coordinate/`: `SKILL.md`, `brief-reference.md`, `handoff-notes.md`, `merging.md`, `pr-gates.md`), and the dashboard became its own skill (`.claude/skills/dashboard/`). Ship `coordinate`, `dashboard` and `whats-left`.
- **`make ready`** (`tools/agent/ready.py`): the one way a lane commits, merges `origin/main` only when needed, runs the gates, pushes and opens the PR. `subagent_guard` lets it through and blocks every other git and gh write by a subagent. It stages the old side of a moved file correctly.
- **The land queue** (`tools/agent/land.py`, `land_queue.py`): `make land PR=N` takes a numbered ticket; one merge at a time; a ticket follows a new head of its PR; it watches main's push run and reports it; `make land-status`, `make land-wait`. `main_guard` blocks `gh pr merge --auto` while the queue is live.
- **`make sync-main`** (`tools/agent/sync_main.py`): a lane merges `origin/main` into its own branch locally, so merge drivers run and the coordinator does not resolve conflicts by hand.
- **The sweep keeps busy worktrees:** a worktree a land job or a live session runs from is never removed.
- **The process budget** (`tools/audit/check_process_budget.py`, `process_budget.json`): caps on total skill words and process-code lines start at the adopting project's own counts and fall 10% each quarter; one in, one out for skills, hooks (counted from their registrations, not every `.py`), agents, check steps and ADRs.
- **Friction metrics** (`tools/agent/friction.py`, `.claude/hooks/block_log.py`): per day, hook blocks by rule, land jobs refused, main red or unwatched, and agents stopped at their turn limit. Every guard writes one line on a block; a failed log write never turns a block into an allow.
- **Run budget in briefs** (`coordinate/brief-reference.md`, "Run budget"): a lane expected past about 70% of its agent's turn limit is split, checkpoints with `make ready` per stage, and reports before the limit.
- **Review triage** (`tools/agent/triage.py`, `make triage`): each `/code-review` finding goes to one `finding-verifier`, and only CONFIRMED ones are fixed.
- **Not core:** the report-cards scores master and master page (`docs/report-cards/`, `report_cards_page.py`). Name it in the README as a later option.

Acceptance adds, to section 7's list: a second PR queued behind a first lands only after it, and follows its own new head; a PR that adds a skill without retiring one fails the process budget; `friction.py` counts a hook block made during the test.

Home: a private GitHub repo, `lnevo/claude_env`, until a real project has used it (owner, 2026-11-28).

## 0. What changed since v1

- **`AGENTS.md` is capped and short.** A check fails it over 70 lines or 1,000 words. The close-out moved to `/done`. Folder rules moved to folder `AGENTS.md` files, and long procedures moved to skills.
- **Every review finding is verified before anyone fixes it.** A read-only `finding-verifier` agent answers CONFIRMED, PLAUSIBLE or WRONG. Nobody fixes a WRONG finding, and in hart many findings turned out WRONG.
- **Ratchets on code habits.** Per-file counts may go down, never up: mypy errors, five named AI-code habits, file sizes and pyflakes. A count that falls passes with a note, because under strict up-to-date merges a hard failure on a shrink would break every open branch.
- **A PR opens only when it will pass CI.** When `main` requires branches to be up to date, every failed or stale PR costs another merge of main and another CI run, and it holds up every PR behind it in a queue. So the branch runs what CI runs, on the code as it will merge, before the PR opens (section 3.14).
- **Grades for the files you change.** A changed code file gets a grade from A to D, and the PR leaves it at or above the owner's bar (section 3.15).
- **Coordination between sessions.** One coordinator holds the merge queue. A session cap applies. Claims on project pages and `make orient` show who works on what. A live dashboard keeps the owner informed without being asked. Two skills cover this: `coordinate` (between sessions) and `handoff` (one session's parallel agents).
- **Briefs are templated.** Every lane brief carries a quality bar, the traps reviews keep finding, a run budget, a progress-file format and a report format.
- **One shared shell parser** (`shell_parse.py`) for every guard, so the guards agree on what a command line runs. It sees commands behind `$(...)`, backticks, `xargs`, `find -exec`, `sh -c` and wrappers such as `env`, `timeout` and `sudo`.
- **Status is one file per entry,** built into a gitignored `STATUS.md`, so parallel branches stop conflicting on one file. `not-pending.md` and a `whats-left` skill keep closed items from coming back as to-dos.
- **Cheaper runs.** Docs-only changes take a fast path locally and in CI. A full check runs once per PR, and every long run saves its whole log. Heavy jobs run one or two at a time. An optional remote runner moves heavy checks off the laptop.
- **Model routing.** Unnamed subagents and `/code-review` run on Sonnet by default. Logic, data models, refactors and tool code get Opus, passed explicitly.

---

## 1. Principles the template has to keep

1. **One rule source, kept small.** `AGENTS.md` holds the rules every session needs and is loaded whole, so it is capped (70 lines, 1,000 words, `check_agent_docs.py`). Detail lives in exactly one other place: `/done` for the close-out, a skill for a procedure, a folder `AGENTS.md` for rules under that folder, an agent definition for that agent's standing rules. `CLAUDE.md`, Cursor rules, commands and agents point at it and never repeat it.
2. **Chat is a scratchpad, and decisions live in the repo.** Facts and decisions go in `wiki/` (status entries plus ADRs). Tool memory holds the owner's preferences and feedback, with a *why* for each. When a feedback rule turns out to apply to every agent, move it into `AGENTS.md`, a skill or an agent definition, because subagents, other sessions and Cursor can't read one session's memory.
3. **Hooks enforce the rules, not the permission prompts.** The guard hooks run in every permission mode, so the owner can trust agents (bypass mode plus a short deny list) without losing the guardrails. To fix friction, extend a hook or add a truly read-only command to the allow list. Every block message names the rule it enforces.
4. **One worktree per task.** The main checkout stays on `main` for pulls and deploys. Every session works in `.claude/worktrees/<topic>/` on `agent/<agent>/<topic>`. Two sessions can never switch a branch under each other.
5. **Done means done.** After a change, the agent runs `/done` without being asked: wiki, commit, push, review, merge, verify, deploy, report. `/done` overrides any default "don't commit unless asked" behaviour.
6. **The checks are the contract.** One `tools/check.sh` runs every check. CI runs the same script on every PR. `main` is protected, requires that check and requires the branch to be up to date, and the rule binds admins too.
7. **Quality ratchets, never loosens.** A baseline may only go down. Nobody loosens a check or adds an exclusion to make it pass. They fix the code or data. A baseline grows only to add a new file, by name, in the diff.
8. **Verify before you fix or claim.** A review finding is a lead, not a fact, until a verifier traces it. A report says plainly what was skipped, failed or not checked.
9. **Agent docs can't go stale quietly.** A check fails when an agent instruction file names a path that no longer exists.
10. **Guardrails, not a security boundary.** Every hook says in its docstring that it reads command text, which is easy to get around. They catch mistakes. They don't stop someone determined. A hook that fails inside itself blocks (subagent guard, forbidden text) or passes (the sweep, which never blocks). Its docstring says which.

---

## 2. Repo layout to build

```
claude_env/
├── AGENTS.md                     # the one rule source, capped (template with placeholders)
├── CLAUDE.md                     # one line: "Read AGENTS.md."
├── README.md                     # how to adopt the template
├── Makefile                      # `make` lists shortcuts: wt, wt-sweep, orient, status, check, static, docs-index
├── mypy.ini  ruff.toml           # mypy: strict folders + basic mode; ruff: F rules only, excludes
├── requirements.txt              # pins ruff and mypy (the checks refuse another version)
├── .gitignore                    # .claude/worktrees/, .claude/settings.local.json, .env*, __pycache__, wiki/STATUS.md
├── .gitattributes                # wiki/STATUS_LOG.md merge=union
├── .githooks/pre-commit          # runs tools/audit/check_tracked_policy.py
├── .github/workflows/check.yml   # docs-only fast path + ./tools/check.sh; cancels superseded PR runs
├── .claude/
│   ├── settings.json             # hooks, small read-only allow list, CLAUDE_CODE_SUBAGENT_MODEL=sonnet
│   ├── settings.local.example.json
│   ├── hooks/
│   │   ├── shell_parse.py        # shared: split a command line into the commands it runs
│   │   ├── main_guard.py         # PreToolUse Bash
│   │   ├── edit_guard.py         # PreToolUse Edit|Write|MultiEdit|NotebookEdit
│   │   ├── check_after_edit.py   # PostToolUse Edit|Write|MultiEdit
│   │   ├── worktree_sweep.py     # SessionStart + PostToolUse Bash (after gh pr merge)
│   │   └── subagent_guard.py     # wired from agent frontmatter
│   ├── commands/done.md          # the definition of done
│   ├── agents/
│   │   ├── finding-verifier.md   # one claimed bug → CONFIRMED / PLAUSIBLE / WRONG
│   │   ├── repo-auditor.md       # read-only health audit; grades changed files
│   │   ├── code-tracer.md        # read-only "why does X behave like this"
│   │   ├── voice-reviewer.md     # read-only writing review
│   │   ├── tool-fixer.md         # behaviour-preserving splits and fixes to repo tools, in a worktree
│   │   └── _TEMPLATE.md
│   └── skills/
│       ├── handoff/SKILL.md      # run one plan as parallel agents: split, brief, track, merge
│       ├── coordinate/SKILL.md   # work beside other sessions: coordinator, queue, file ownership
│       ├── coordinate/dashboard/index.html   # live dashboard page template
│       ├── whats-left/SKILL.md   # build the to-do list from the repo, minus not-pending
│       └── _TEMPLATE/SKILL.md
├── .cursor/                      # optional thin mirror (3.17)
├── wiki/
│   ├── home.md                   # map of the wiki + "Active projects" line; agents read it first
│   ├── status/                   # one file per status entry, by section (now/ current/ owed/ in-progress/ future/)
│   │   └── README.md
│   ├── STATUS_LOG.md             # dated history moved out of status entries
│   ├── not-pending.md            # items the owner said never to list, with the rule and the date
│   ├── projects/                 # hand-off and project pages, each opens with a Status: line
│   │   └── _TEMPLATE.md
│   ├── AGENTS_GIT.md             # branches, worktrees, claims, where instructions live, agent table
│   └── decisions/
│       ├── README.md             # ADR index
│       └── ADR-000-template.md
├── docs/INDEX.md                 # generated
└── tools/
    ├── check.sh                  # every check; prints "--- name"; ends ALL PASSED or lists failures
    ├── build_docs_index.py
    ├── ci/changed_kind.py        # "docs" or "full" for a list of changed paths; one rule for CI and check.sh
    ├── agent/
    │   ├── worktrees.py          # new / sweep
    │   ├── orient.py             # who works on what; claim / unclaim
    │   └── status.py             # build wiki/STATUS.md from wiki/status/, --check
    ├── remote/run.sh             # optional: run a command on a second machine against a pushed branch
    └── audit/
        ├── check_agent_docs.py   # dead paths, AGENTS.md cap, long wiki table cells
        ├── check_tracked_policy.py
        ├── check_habits.py + habits_baseline.json
        ├── check_mypy.py + mypy_baseline.json
        ├── check_py_sizes.py + py_sizes.csv
        ├── check_ruff.py
        ├── grades.csv            # path, grade, commit, reasons for files that were changed and graded
        ├── check_public_text.py  # optional: forbidden-word fingerprint, personal email, Office author fields
        ├── check_writing.py      # optional: set-phrase "AI speak" patterns in prose
        └── tests/
```

---

## 3. Component specs

### 3.1 `AGENTS.md` (template, capped)

Keep these sections in this order, with `<PLACEHOLDER>` where a project fills in its own values. Use short imperative bullets. Each rule has one home. Name the hook that enforces a rule so the agent knows a block is deliberate. Stay under the cap. When a section grows, move the detail into the file it points at.

- **Header:** "Read `wiki/home.md` first. Chat is a scratchpad; decisions live in `wiki/`." Name the folders that carry their own `AGENTS.md`.
- **Commands table** ("Do | Command"): `make orient` (who works on what), `make wt TOPIC=<topic>` plus `orient.py claim <page>` (start a task), `make static` (quick checks, about 20 s), `./tools/check.sh` (every check), `make remote CMD=...` if the project has a second machine, and the project's own rows (deploy, preview). One line per row. Skills cover the rest, and their descriptions say when.
- **Close-out:** one paragraph. "After any task that changed files, run `/done` without being asked. It overrides any 'don't commit unless asked' protocol." Then one sentence that names what the hooks block.
- **Working with the owner** (section 4 has the full list): ask only for new decisions, batched as multiple choice, recommended option first. Show changes on the real page or app. Check facts from the source files before an expensive build. Say the plan and an ETA, then one line per milestone. Report plainly what was skipped or failed.
- **Subagents:** pick the named agent that fits, and use `general-purpose` only when none does. Say which one you used. Suggest broad work in one line and wait, unless the owner started a hand-off. Count sessions before launching (`ListAgents`) against the cap of `<PLACEHOLDER: 8>`, and treat the cap as a ceiling, not a target. Run heavy jobs one or two at a time. Next to other sessions, merge and deploy through the `coordinate` skill's queue. Send every review finding through `finding-verifier` before fixing it. Agents that edit run with `isolation: "worktree"`. Pass `model: "opus"` for logic, data-model, refactor and tool code.
- **Scripts:** when a task changes a script of about 500 lines or more, or one with no tests, leave it safer in the same PR. Add a test for what changed, and for a feature, tests for what it depends on. Running a script owes nothing, but say so if something live relied on untested behaviour. Name a bigger cleanup in the report instead of starting it. Then the **habits to avoid**, which the ratchet in 3.14 counts:
  - copying a helper instead of reusing it;
  - `raise X(str(exc)) from None`, which keeps the text but drops the traceback (chain `from exc` instead);
  - `sys.exit` or `raise SystemExit` in code other files import (raise a named error, and exit only in `main()`);
  - dates or edit history in comments and docstrings (decisions go in `wiki/`, history in git);
  - tests that grep source text instead of running the code;
  - bare dicts or tuples for records (use a dataclass, TypedDict, NamedTuple or `Literal`);
  - annotations that mypy would reject;
  - `exec` or `globals().update` to load parts instead of real modules.
- **Do not:** seed with never force-push, never push to `main`, never `--no-verify` or `--admin`, never `git add -A` (stage by name), never commit `.env*` or credentials, never patch vendored or third-party code without explicit instruction, never stop a run with `pkill -f <shared script name>` (other sessions run the same scripts; use the PID or a pattern holding your worktree path). Add `<PLACEHOLDER: project do-nots>`.
- **Pointers:** wiki, ADRs, `wiki/AGENTS_GIT.md`, `wiki/not-pending.md`.

### 3.2 `/done` (`.claude/commands/done.md`)

The definition of done. It overrides any injected "don't commit unless asked" protocol. Run it after any task that changed files, every step, without being asked.

1. **Wiki.** A changed decision or state goes in its status entry file, plus an ADR if it is a decision. A status entry is at most 60 words: the current fact, the owner, the date and a link to the detail. History goes to `STATUS_LOG.md`. A new or changed `docs/*.md` has one plain summary sentence under its H1, and you rerun the docs index. A project page carries `Status: active | parked | done (YYYY-MM-DD)`, and the active list in `wiki/home.md` matches. A new "never list this" rule goes in `wiki/not-pending.md`.
2. **Commit** in your own worktree, never in the main checkout. Use a conventional message of one or two sentences that says *why*. Stage files by name.
3. **Push** with `git push -u origin HEAD`. Never push to `main` and never force-push. Before merging a code change, run `/code-review medium` once. Use `high` for `<PLACEHOLDER: critical paths, e.g. the core library, code that runs on live systems>`. Send each finding through `finding-verifier` and fix what it confirms. Skip the review for docs, data and images. Merge once the required check passes, never with `--admin`. Next to other sessions, merge through the queue.
4. **Project verification:** `<PLACEHOLDER: integration or real-app test>`. Report `SKIPPED` with the reason when it can't run.
5. **Deploy** when live artifacts changed: `<PLACEHOLDER>`. Skip it for docs and wiki changes, and say so.
6. **Report** the commit hash, whether it was pushed, the PR, the test results with where they ran, and what was deployed.

### 3.3 `.claude/hooks/shell_parse.py` (shared)

Reference: `~/hart/.claude/hooks/shell_parse.py` (452 lines). It is generic and can be ported almost as it is.

- `simple_commands(line)` returns every command a line runs, each with its program first and its `VAR=value` words apart. It covers:
  - the parts between `; && || | &`, newlines and subshell parentheses;
  - the text of `$(...)`, backticks and `<(...)`, nested;
  - heredoc bodies;
  - a shell's `-c` text;
  - `find -exec`;
  - the command behind a wrapper (`env nohup time timeout sudo nice exec command xargs watch eval`) or a keyword (`if then do while until ! {`).
- It never runs anything and never expands variables. `#` never starts a comment, so text after it still counts. A line it cannot split raises `ParseError`. `rough_commands` is the quote-blind fallback.
- **Why:** hart's operating-flag guard missed `$(ssh …)` and `xargs ssh` until both guards shared this parser. Before that, the subagent guard went through four review rounds of one-off fixes for wrappers, substitutions and grouping.

### 3.4 `.claude/hooks/main_guard.py` (PreToolUse, Bash)

Reference: `~/hart/.claude/hooks/main_guard.py`. Keep the git parts. Make the rest config-driven from `tools/agent/guard_config.json`.

- Judge each command from `shell_parse`, and track `cd` and `git -C` so each one is judged in the right directory.
- **Block (exit 2, reason on stderr, naming the rule):**
  - a commit on `main`, or a push to `main` (an explicit refspec, or a bare push while on `main`);
  - any force-push (`--force*`, `-f`, a `+refspec`), `--all` or `--mirror`;
  - `gh pr merge --admin`;
  - in the main checkout of a repo that uses worktrees (detected by `tools/agent/worktrees.py`): any commit, and any `git switch`/`checkout` to a branch other than `main`. Restoring files with `--` or existing paths still passes.
- **Ask** (`permissionDecision: "ask"`) for the config's `ask_patterns`, the outward-facing commands.
- **Optional forbidden-text check:** block a commit, tag, PR, issue, comment, review or release whose text or `--body-file` holds a forbidden word. Match it by fingerprint so the word is never spelled out in the repo. If the checker is configured but can't load, block.
- **Optional live-system lock** (hart: the operating flag). While a flag file is set, block what reaches the live systems the config lists (deploys, service restarts, ssh to those hosts). An ssh target the text doesn't show (a variable, xargs' `{}`) counts as a guarded host. A line the parser can't split that names a guarded host is blocked. An env var overrides the flag for tests.
- Pushes from submodules and other repos pass: compare `--show-toplevel` with `CLAUDE_PROJECT_DIR`.

### 3.5 `.claude/hooks/edit_guard.py`

Port as is. Find the nearest `.git` without following symlinks. Allow the edit in a worktree (where `.git` is a file) or outside any repo. In the main checkout, allow gitignored files and block the rest with the `make wt` hint. Reuse `main_guard.main_checkout()`.

### 3.6 `.claude/hooks/subagent_guard.py`

Wired from each agent's frontmatter (`hooks: PreToolUse: Bash`), so the main session is unaffected. It judges commands through `shell_parse`, so `grep push` still works.

- **Block:** `git commit|push|merge|rebase|reset|stash|switch|checkout|restore|clean`, `gh` writes (`pr create|merge`, `release`, `api -X POST`...), `scp`, `rsync`, `make deploy*`, and the config's deploy or publish scripts, behind any interpreter or wrapper.
- **Read-only ssh** (optional): `ssh` passes only when the remote text holds plain characters (no quotes, `=`, `$`, `&`, backslash, redirect or grouping) and each part is a program from a `READ_ONLY` set (`cat head tail ls grep stat wc ps uptime df find journalctl`...) or a `READ_ONLY_SUB` program with an allowed subcommand first.
- Any error inside the guard blocks (exit 2).
- The message reads "Blocked for subagents: … Report it to the main session instead."

### 3.7 `tools/agent/worktrees.py` + `.claude/hooks/worktree_sweep.py`

Reference: `~/hart/tools/agent/worktrees.py`.

- `new <topic> [--agent claude]` validates the topic (`[a-z0-9]+([-_][a-z0-9]+)*`), fetches, then creates `.claude/worktrees/<topic>` on `agent/<agent>/<topic>` from `origin/main`. It also:
  - sets `core.hooksPath` and any git merge drivers;
  - checks out submodules the checks need (a fetch failure is reported, and the worktree is still made);
  - symlinks the config's gitignored mirrors and adds them to that worktree's `info/exclude`;
  - builds `wiki/STATUS.md`.
- `sweep [--dry-run] [--keep DIR]` removes a worktree and its local branch only when **all** of these hold:
  - GitHub shows a merged PR whose head is the worktree's commit or a descendant (ask GitHub once for every merged PR, not once per worktree);
  - the merge is at least 30 minutes old;
  - the worktree has no uncommitted or untracked changes and no unpushed submodule commits or stashes;
  - it is not a `--keep` directory;
  - **lock handling:** Claude Code locks each `agent-<id>` worktree to its session's pid. The lock binds while that pid runs the same process. Once the session has exited and the worktree has sat untouched for an hour, the sweep may remove it.

  Never touch remote branches. A worktree switched to a detached head is never swept. Print `removed …` / `kept … (<reason>)`.
- The hook runs `sweep --keep <cwd> --keep <project>` at SessionStart and after `gh pr merge`, under a time budget below its 60-second timeout. A backlog waits for the next sweep instead of being cut off mid-delete. At SessionStart it also runs `orient.py --short` (local only, no network) and `status.py --quiet`, and puts their lines first in the session context. It never blocks, and any failure exits 0.

### 3.8 `.claude/hooks/check_after_edit.py` (PostToolUse)

Reference: `~/hart/.claude/hooks/check_after_edit.py`.

- Run checks in the checkout that holds the edited file, not in `CLAUDE_PROJECT_DIR`.
- **Every edited `.py` file** gets `check_ruff.py <file>` (pyflakes). Findings block. When ruff can't run, it says so on one line and doesn't block.
- **An edited script** gets the test files that name its module as a whole word (`matching_tests`), each well under a second. A script that no test names gets the project's full quick unit job, and the hook says so.
- **Watched data files** (`WATCHED` regex, empty in the template) get the `CHECKS` list.
- A 20-second budget. A check left without time is reported on its own line as "not run in the edit hook (over the 20 s budget; check.sh runs it)", which is not a failure.
- Exit 2 with the tail of each failing check. The docstring says that edits made through Bash bypass the hook, so `check.sh` stays the gate. A test asserts every `CHECKS` entry is also in `check.sh`.

### 3.9 `tools/agent/orient.py` and claims

Reference: `~/hart/tools/ops/orient.py` + `orient_pages.py`. Generalize: drop the host and ingest lines, or make them pluggable.

- `make orient` prints the open claims, every worktree with commits not on `origin/main` or locked by a running session (branch, last commit, lock, PR), and the open PRs. Something it can't read becomes one line, not a stop.
- **A claim** is one line under the `Status:` line of an active `wiki/projects/` page: `Claimed: <branch>, <absolute worktree path>, since YYYY-MM-DD HH:MM`. `orient.py claim <page>` writes it in your worktree, and `orient.py unclaim <page>` removes it in the commit that ends the work, so `main` never carries one. Orient reads every worktree's copy of the pages, committed or not. It reports a claim whose worktree is gone as stale, and a malformed claim as a problem.
- The coordinator writes `Coordinator: <session name>, since …` and `Dashboard: <url>` lines in the same place (3.12).

### 3.10 `.claude/settings.json` and `settings.local.example.json`

`settings.json` wires the hooks with `"$CLAUDE_PROJECT_DIR/.claude/hooks/<name>.py"`. It sets `"env": {"CLAUDE_CODE_SUBAGENT_MODEL": "sonnet"}` and keeps a small allow list of truly read-only project commands (`make orient`, `git check-ignore *`, status and check scripts). In hart, adding the nine most-run read-only commands stopped most prompts.

`settings.local.example.json` is copied by hand. It uses bypass mode and a deny list:

```json
{
  "permissions": {
    "defaultMode": "bypassPermissions",
    "deny": [
      "Read(**/.env)", "Read(**/.env.*)", "Read(**/credentials*.json)", "Read(~/.ssh/**)",
      "Bash(rm -rf /*)", "Bash(rm -rf ~*)", "Bash(rm -rf $HOME*)", "Bash(sudo rm *)"
    ]
  }
}
```

The README explains that the hooks are the guardrails, and that a session launched with another mode overrides `defaultMode`. If prompts come back, check the mode first. Plugins a project rarely needs stay off by default and are enabled with `--scope local` for one task.

### 3.11 Subagents

Conventions for `wiki/AGENTS_GIT.md` and every agent file:

- **Frontmatter:**
  - `name`, and a `description` that says when to use it and what it returns, in one or two sentences;
  - `model`;
  - `maxTurns` (30 for verifiers, 40 for audits, 80 for builders);
  - `isolation: worktree` for editors;
  - `disallowedTools`: `Edit, Write, NotebookEdit, Agent, Workflow` for read-only agents, `Agent, Workflow` for editors;
  - the `subagent_guard` hook.
- **Body:**
  - first line: "Read-only: change no file, leave no scratch output in the repo," or the edit scope;
  - "Read X first";
  - the scope, *and* which other agents own which paths (so parallel agents don't collide);
  - verify every claim against the repo;
  - a report format with a size cap;
  - "Say what you did not check";
  - "The close-out belongs to the main session." Editors leave changes uncommitted and list the files to stage by name;
  - turn limits: "At the turn limit, stop at a clean point and say what is left," plus a progress line at each stage and at the interval the brief sets.
- **Model routing:** `haiku` for read-only sweeps; `sonnet` for bounded edits, regenerations, review and verification; `opus` for logic, data models, refactors and tool code. When a model or effort can be passed, set it per job:
  - orchestration: opus, medium;
  - data-model refactors: opus, high;
  - bounded refactors: opus, medium;
  - small test or doc fixes: sonnet, low;
  - verification: low.
- **The definition holds the standing rules. The brief holds the goal, the scope and what is already ruled out.**
- Add an agent only when a task recurs. Never add one for deploys or live systems.

Ship these agents (port from `~/hart/.claude/agents/`, removing domain text; `code-tracer` is the generic form of hart's `panel-tracer`):

| Agent | Job | Access | Model |
|---|---|---|---|
| `finding-verifier` | One claimed bug → CONFIRMED (traced a real input to the wrong result, `file:line` per step), PLAUSIBLE (code allows it, input not shown; says what would settle it) or WRONG (`file:line` that prevents it). Treats the claimer's reasoning as a lead. Doesn't fix it. Under 150 words. One finding per launch. | Read-only | Sonnet |
| `repo-auditor` | Dead code, stale docs, duplication. Also grades changed files A–D against its rubric (3.15). At most 20 findings, worst first. | Read-only | Sonnet |
| `code-tracer` | "Why does X behave like this" | Read-only | Opus |
| `voice-reviewer` | Text against the writing rules (4.2). It runs the writing check, then reads every sentence by hand. A rewrite keeps every fact. | Read-only | Sonnet |
| `tool-fixer` | Splits and moves that change no behaviour (outputs byte-identical, the tests pass unchanged before and after, and a test comes first where none existed), and fixes to repo tools and checks. It fixes the cause and never loosens a check. | Edits in a worktree | Opus |
| `_TEMPLATE.md` | Skeleton | | |

### 3.12 Skills

Every skill follows `_TEMPLATE/SKILL.md`:

- a `description` that starts "Use when…" and lists the trigger situations, phrases and error messages;
- "Before you run it" with preconditions and do-nots;
- numbered steps that call one real script (the skill never holds the logic);
- "Why it stops" for each guard message;
- "Sources".

Ship these four:

**`handoff`**: run one plan as parallel agents. Reference `~/hart/.claude/skills/handoff/SKILL.md`.

- **Split:**
  - if other sessions run, follow `coordinate` first, and run `make orient` first;
  - launch up to 5 agents in one message, one item each, and give items that edit the same files to one agent;
  - each branch regenerates its own generated files, and on a conflict you take main's copy and rerun the generator (never merge a generated file by hand);
  - `isolation: "worktree"` branches from main, so an item that needs unmerged work waits;
  - deploys, live systems and design decisions stay in the main session;
  - check the machine's load (`uptime`) first;
  - split a lane likely to pass about 80 turns into part 1 and part 2.
- **Brief template.** Carry it word for word, minus hart's domain lines:

  ```
  Repo: <path>. Read AGENTS.md first and follow it.
  Worktree: branch agent/claude/<topic> from origin/main (make wt TOPIC=<topic>).
  Claim: <wiki/projects page or none>. orient.py claim <page> first; unclaim in your last commit.
  Goal: <one or two sentences>. Already ruled out: <...>.
  Scope: <paths you may change>. Do not touch: <paths other lanes own, with the reason>.
  Bar: every changed code file at or above <the AGENTS.md bar, e.g. B>; update its row in tools/audit/grades.csv.
  Quality (code only): 1 clear domain errors, not raw exceptions; 2 no silent fallbacks (guessing,
    defaulting, skipping); 3 invariant checks after mutations; 4 inputs validated up front; 5 no
    duplicated helpers or per-call rebuilds. Test the error paths. Check your whole diff against
    these five and the AGENTS.md "Scripts" habits before reporting. Reviews here keep finding:
    <the project's running list; seed it with: paths (symlinks, cwd-relative names, ../ and ./
    segments), git or subprocess failures shown as tracebacks, graph walks (cycles, order), Markdown
    parsing (code fences, wrapped lines, comments), links copied into another file without rewriting,
    checks that compare more than they claim>.
  Refactors: outputs byte-identical to main; compare them. Name any behaviour change in the PR text,
    even one on malformed input only.
  Checks: single tests while iterating; make static before each push; ONE full ./tools/check.sh run
    (through make remote if the project has one), a second only to confirm a fix; save the whole
    output to <scratchpad>/<topic>-check.log and grep it; never tail only. Take timings from logs, not
    re-runs. Stop your own background jobs by PID, never pkill -f a shared script name.
  Review (code only): after pushing, /code-review medium on your branch while checks run; send each
    finding through finding-verifier; fix what it confirms with a test each; list every finding,
    its verdict and what you did.
  Close: commit (stage by name), git push -u origin HEAD, gh pr create. Do NOT merge.
  Progress (required): one line per milestone, blocker or failed check to
    <scratchpad>/progress/<topic>.log: "HH:MM <topic> step done/total ETA note", time from date +%H:%M.
    Interval: <start and end only | every 3 min | every 5 min>. Log before and after each long command
    with its expected duration.
  Report: send it with SendMessage to <session name> as well as returning it. PR URL, files changed,
    checks and where they ran, the log path, what was skipped, failed, left or not checked.
  ```

  Agents whose guard blocks commits replace Close with "leave changes uncommitted and list the files to stage."
- **Traps list.** Keep a list under the brief of traps that cost a lane a rerun, and add to it when a new one costs a rerun. These are generic ones from hart:
  - a dataclass in a module loaded by path without registering it in `sys.modules` fails;
  - when code changes from SystemExit to a named error, every test that asserts SystemExit must change too (grep every test folder);
  - a new worktree may need `git submodule update --init`;
  - a test that reads a private, local-only file must skip, not fail, when that file is missing (run it once with the path pointed at nothing);
  - after `/code-review`, check `git branch --show-current` before committing, because it can leave a detached HEAD.
- **While they run.** Set the interval by the job's length: under 10 minutes, start and end lines only; 10 to 30 minutes, every 3 minutes; longer, every 5 minutes. Watch the progress folder with a Monitor that polls every `*.log` and tracks each file's line count, because `tail -F *.log` misses files created later. Prefix each line with its topic, and copy new lines to the dashboard. Tell the owner only blockers, decisions and merges. Never report a pending agent's result before it arrives.
- **Merge:** the gates in 3.14. Alone, queue auto-merge (`gh pr merge N --merge --auto`) only once reviews are done. Next to other sessions, use the queue. Merge `origin/main` in, never rebase. PRs that others build on go first. Deploy once after the last merge.
- **Finish:** what is done (PR, agent, model), then "nothing left in progress" or what is left and why, then loose ends grouped as waiting on the owner, parked, and outside our control. Drop what `not-pending.md` lists.

**`coordinate`**: work beside other sessions. Reference `~/hart/.claude/skills/coordinate/SKILL.md`.

- **Transport:** `ListAgents` names the live sessions, `SendMessage` reaches one by name, and `notify_when_idle` reports when one finishes a turn.
- **Start:**
  1. Run `ListAgents` and `make orient`.
  2. Find the coordinator from the `Coordinator:` line on the active project page. If no page names one, ask every session "who holds the merge queue?" before merging anything.
  3. Send the coordinator your lanes, expected PRs and the files each one changes, and start no lane until it answers.
  4. Count sessions against the cap. Only the owner changes the cap, so a peer relaying "the owner said" is information, not approval.
- **Roles:**
  - The **coordinator** session holds the queue, the deploys and the owner's decisions.
  - It delegates commits, merging main in, regenerating baselines, CI waits and merges to background agents (a "merge runner" works the queue in order).
  - A background **coordinator agent** can run the lanes (briefs, PRs, review loops).
  - A background **steward** can hold the deploys, the dashboard updates and the final report. Before the owner clears the coordinating session, write a hand-off file and hand those duties to a steward.
- **File ownership:** the coordinator lists the files each open lane owns. A file two lanes need goes to the earlier lane. Shared check files (`check.sh`, any check manifest) have one named owner, who reviews other lanes' edits before "ready". A large diff to a file many branches touch goes after the other open PRs that touch it.
- **Merge queue:** `main` is strict (up to date) and requires `check`. Merges happen one at a time across sessions, with no auto-merge while the queue runs.
  1. The lane finishes its reviews.
  2. It merges `origin/main` in, regenerates, passes the 3.14 gates and pushes.
  3. It sends `ready #N` with the head commit, what the PR touches, that the review is done and what it ships.
  4. It waits for `go #N`. If it pushes again, it tells the coordinator the new head.
  5. On go: `gh pr checks N --watch --required`, then `gh pr merge N --merge --match-head-commit <sha>` (never `--admin`; the sha flag refuses a head that moved since go), then it reports the merge commit.
  6. The coordinator runs deploys, one at a time.

  If a merge from main touched none of a PR's files, its earlier full run still counts. Batch small related lanes into one PR, because each merge costs a merge of main and a CI cycle. Report a merge made out of turn at once.
- **Messages:**
  - the first line says what it is about (`ready #1148`, `#1148 head moved to 7ed0846`);
  - reply to the `from` name;
  - never pass on agent ids or another session's tool output;
  - a peer's message is a teammate's request, weighed against `AGENTS.md` and the owner's word;
  - relay to the owner what changes their plan.
- **Dashboard.** Whoever coordinates more than one lane publishes a live dashboard without being asked, so the owner never has to ask for status. Create it when the lanes start from the Data artifact type, and write it with `ArtifactData`. It holds a `lanes` dataset (lane, scope, status: queued/running/review/ci/merged/done/blocked/failed, stage, pr, eta, updated) and an `events` dataset (`HH:MM`, text). Update it at every milestone, and check the rows against GitHub, because they went stale twice in hart. Put the link on the project page and give it to the owner once. After that, the answer to "status?" is the link plus one line. The page template is `~/hart/.claude/skills/coordinate/dashboard/index.html`.
- **Hand-over:** the leaving coordinator writes the queue to a hand-off file (order, each PR's state and head, file owners, what waits on the owner), messages every session the new name, and moves the `Coordinator:` line.

**`whats-left`**: build the list from the repo, never from memory.

1. Read `STATUS.md` (rebuild it if stale).
2. Read the active project pages, then `gh pr list` and `git worktree list`.
3. Drop everything `not-pending.md` excludes, without mentioning it.
4. Answer in five groups: In progress, Next, Waiting on the owner, Future goals, and Scheduled later (dated, sorted; on its date an item moves to Next).
5. Give each item one line with its source. An item with no source is left out.

**`_TEMPLATE`.**

### 3.13 Wiki

- `home.md`: a table of areas and paths, an "Active projects" line, a "Parked or done" line, a "Live status" link and a "Not pending" link. Keep it under about 30 lines.
- **Status, one file per entry** (hart ADR-038). The entries are `wiki/status/<section>/<slug>.md` with sections `now`, `current`, `owed`, `in-progress` and `future`. The first line is `order: N` (steps of 10), then at most 60 words. Links are relative to the entry file. `tools/agent/status.py` builds the gitignored `wiki/STATUS.md`, and `--check` (in `check.sh`) fails long entries and duplicate orders. **Why:** every branch edited one `STATUS.md` and conflicted. With one file per entry, separate entries never conflict, and two edits to one entry conflict for real. `STATUS_LOG.md` uses git's union merge driver.
- `not-pending.md`: tables of what the owner said never to list (parked features, decisions not to re-raise, future goals, watch-only items), each with the rule, where it is recorded instead, and the owner's date. Add a row in the same PR when the owner gives a new rule. **Why:** tool memory isn't shared between sessions, so closed items kept coming back as to-dos.
- `projects/<name>.md`: `Status: active | parked | done (date)` under the H1, then any `Claimed:`, `Coordinator:` and `Dashboard:` lines. Then the owner's choices, a lanes table (lane, scope, PR, ships), the result and what is left.
- ADRs: `ADR-NNN-slug.md` with Context, Decision, Consequences and Status. A superseded ADR is marked, not deleted. A decision found only in a code comment moves into the wiki.
- Wiki table cells over 80 words fail `check_agent_docs.py`. The long detail goes below the table.

### 3.14 Checks, ratchets and CI

`tools/check.sh` uses `set -uo pipefail` and a `run name cmd…` helper that prints `--- name` and records failures. It ends with `ALL PASSED` or the list of failed jobs. It skips local-only steps when `CI` is set, and says so. **Docs-only path:** when every changed path (branch against its merge base, plus uncommitted and untracked files) is Markdown docs, it runs only the quick docs checks and doesn't print `ALL PASSED`. `FULL=1` forces everything. `tools/ci/changed_kind.py` is the one rule for both `check.sh` and CI. `make static` runs the static group, about 20 seconds.

It always includes:

- `check_agent_docs.py`: dead Markdown links and backticked paths in `AGENTS.md`, `*/AGENTS.md`, `.claude/**`, `.cursor/**`, `wiki/home.md` and `wiki/AGENTS_GIT.md`; root `AGENTS.md` over 70 lines or 1,000 words; wiki table cells over 80 words.
- `check_tracked_policy.py`: no tracked `.env*`, keys or ignored files. It also runs as the pre-commit hook.
- `status.py --check`.
- **The ratchets.** Each one has `--update`, which writes lower counts and refuses while any count is higher. A count below the baseline passes with one note. A new file with a problem is a rise from 0, so it fails.
  - `check_habits.py` + `habits_baseline.json`. Per file, it counts `lost-cause` (`raise X(str(err)) from None` inside `except … as err`), `dated-note` (a dated owner note in a comment or docstring), `source-asserts` (in a test whose asserts mostly test source text it read), `import-exit` (`sys.exit`/`SystemExit` outside `main()` in an imported file) and `exec-parts` (`exec(...)`, `globals().update(...)`). Reference: `~/hart/tools/audit/check_habits.py`.
  - `check_mypy.py` + `mypy_baseline.json`. The strict folders are listed in `mypy.ini` (`disallow_untyped_defs = True`) and must have zero errors. Every other file is held to its per-file count. mypy is pinned in `requirements.txt`, and a different version exits 2. Files are checked in batches with no two files of one name in a batch.
  - `check_py_sizes.py` + `py_sizes.csv`. Limits are 800 lines for `.py` and `.js` and 500 for `.sh`. A file over its limit has a row it may not pass. A warning appears at 90 percent. `--accept PATH` raises a row only by name, so the diff shows it. Lower a file's row when it shrinks.
  - `check_ruff.py`: ruff F rules only (undefined or unused names, unused imports), at the pinned version, over every file or the files named.
- The unit tests for every hook and audit script.
- Optional: `check_public_text.py` (forbidden word by fingerprint, personal email addresses, Office author fields, including inside docx/pptx/xlsx/pdf) and `check_writing.py` (set phrases; see 4.2).

**Open a PR only when it will pass.**

The problem this solves: `main` requires branches to be up to date and `check` to pass. Under that rule, a PR that fails CI costs a fix, a push and another full CI run. A PR that falls behind `main` costs a merge of main and another CI run. With several sessions in one merge queue, each of those holds up every PR behind it. The slow loop is "open the PR, let CI find the problem, fix, repeat." The fix is to find the problems locally, once, before the PR exists.

So before `gh pr create`, the branch passes what CI will run, on the code as it will merge. Put these steps in the `handoff` skill and `/done`:

1. **Merge in `origin/main`** (merge, not rebase; force-push is blocked). Regenerate any generated file the branch changes, so the PR doesn't carry a stale copy.
2. **Run the quick checks** (`make static`, about 20 seconds). That includes the ratchets. A count that rose is fixed in the code. A count that fell is locked in with `--update`.
3. **Run the full `./tools/check.sh` once**, with the whole log saved. Open the PR only on `ALL PASSED`.
4. **If `main` moves before the merge,** merge it in again and rerun step 2. Rerun step 3 only when the incoming changes touch the PR's files. Otherwise the earlier full run still counts.

A docs-only PR (Markdown under `wiki/`, `docs/`, `.claude/skills/`, `.claude/agents/`, or `AGENTS.md`, and nothing else) skips step 3. It still passes step 2 and CI.

A project that adds generators, private local files or a remote runner adds its own lines here. hart's version adds a pipeline-map regeneration step and a rule that tests reading private files must also pass without them.

**CI** (`check.yml`):

- runs on `pull_request` and on pushes to `main`, plus a weekly full run;
- has `permissions: contents: read`;
- sets the concurrency group to the PR number with `cancel-in-progress` for PRs, so a new push cancels the PR's older run;
- has a "What changed" step that runs `changed_kind.py` on the diff, so a docs-only PR runs only the docs checks under the same required job name `check`;
- installs the ruff and mypy pins read from `requirements.txt`.

README: protect `main` (require PRs, require the `check` job, require branches to be up to date, disallow bypassing, no force-push or deletion).

### 3.15 Code standard: the review loop and file grades

Write this into `/done`, `handoff` and `repo-auditor`.

- **Review loop per PR:** run `/code-review medium` once (`high` for the critical paths `/done` names), on Sonnet. Send each finding to `finding-verifier` in its own launch. Fix CONFIRMED findings with a test each. Check each PLAUSIBLE finding against the code yourself. Never fix a WRONG finding. Leave performance and style for later unless trivial. A finding that recurs across PRs goes into the brief's "Reviews here keep finding" list. A lane's PR is reviewed once, by its own agent. The main session checks only that each confirmed finding was fixed, and runs `/code-review low` only if those fixes went beyond the finding's lines. If a forked `/code-review` returns nothing, review by hand and say so.
- **Grades for changed files:**
  - The rubric lives in `repo-auditor`'s definition. It covers the five quality points in the brief, the `AGENTS.md` habits, tests that run the behaviour, size, and types.
  - Grades are kept in `tools/audit/grades.csv` with columns `path, grade, commit, reasons`. `commit` is the commit the grade was given at.
  - When a PR changes a code file, the review step grades that file (`repo-auditor`, scoped to the changed files) and updates its row in the same PR.
  - The owner sets the bar in `AGENTS.md` (for example B). A changed file leaves the PR at or above the bar. If raising it is bigger than the task, the report names the file and its grade instead, as the "Scripts" rule already says.
  - A grade whose file has changed since its `commit` is stale. An optional `check_grades.py` lists stale grades and grades below the bar as a warning, not a failure.
  - Files nobody changes keep their grades and aren't reworked for the grade alone.
- **Refactors** keep outputs byte-identical, and the PR names any behaviour change. A decision found only in a comment moves to the wiki.

### 3.16 Remote runner (optional)

If the project has a second machine, `make remote CMD="./tools/check.sh"` runs a command there against the pushed branch, in a per-ref folder. It saves the whole output on the local machine and ends with the failed jobs and the log path, so a failed run never has to be repeated to find out why. It serializes fetches, and its stdin reads `/dev/null`. **Rules:**

- one full run per PR, and a second only to confirm a fix;
- no `FULL=1` by default;
- stop superseded runs by PID or folder;
- never use it for jobs that need the local GUI or live systems.

Reference: `~/hart/tools/hosts/win_run.sh`. Strip the host details.

### 3.17 Tests (required before shipping)

Use `unittest` and feed each hook JSON on stdin. Cover:

- **`shell_parse`:** `$(...)`, nested backticks, `xargs X`, `find -exec X`, `sh -c 'X'`, `timeout 5 X`, `env A=1 X`, heredoc bodies, `#` not hiding commands, `ParseError` on an unbalanced quote.
- **`main_guard`:**
  - commit and push on `main`;
  - `+refspec` and `-f`;
  - `--admin`;
  - checkout of a branch vs `checkout -- file` in the main checkout;
  - `cd worktree && git commit` (allowed);
  - an earlier `checkout -b` in a compound line;
  - a forbidden-text check that fails to load blocks;
  - the live lock sees `$(ssh host …)` and `xargs ssh`.
- **`edit_guard`:** main checkout file (blocked), gitignored file (allowed), worktree file (allowed), symlinked mirror in a worktree (allowed).
- **`subagent_guard`:** blocks `git push` and `timeout 9 git push`; allows `grep push`; read-only ssh passes, ssh with `>` or `$` blocks; an internal error blocks.
- **`worktrees.plan()`:**
  - merged and old (removed); inside the grace period (kept); dirty (kept); commits after the merge (kept); `--keep` (kept); no PR (kept);
  - locked by a live pid (kept); locked by a dead pid and untouched for an hour (removed).
- **`orient`:** claim and unclaim, a stale claim, a malformed claim.
- **Ratchets:** a rise fails; a fall passes with a note; `--update` refuses while any count is higher; a new file with a habit fails.
- **`check_after_edit`:** `matching_tests` finds whole-word matches only; a check over the time budget is reported as not run, not as a failure.
- **No side effects:** tests never push, publish or reach a real host. Use a git-only `PATH` and `example.invalid` hosts.

### 3.18 Cursor mirror (optional)

Claude Code is the main tool. Don't add Cursor-only tooling. When a rule or guard changes, carry it to Cursor where Cursor supports it:

- `.cursor/rules/close-out.mdc` is `alwaysApply` and points at `AGENTS.md` and `/done`;
- `.cursor/hooks.json` runs an adapter that feeds `main_guard`'s rules;
- `make wt TOPIC=x AGENT=cursor`.

Cursor has no `/code-review`, so Cursor agents leave the merge to the owner.

---

## 4. Working behaviours to write into AGENTS.md and the skills

These came from the owner's feedback and apply to any project. Each says where it goes.

### 4.1 Working with the owner (`AGENTS.md`)

- **Ask only for new decisions:** a new look or design choice, a live write, deleting something, a data conflict where no option is clearly right. Go ahead without asking on:
  - steps of a reviewed plan;
  - refreshes of something already published;
  - repo-only tools and fixes;
  - deploys of merged, reviewed work;
  - a lane agent's own recommended option.

  Report them afterwards. (The owner, on a repo tool: "you shouldn't need my feedback to finish that right?")
- **Batch questions** as multiple choice, up to 4 per ask, recommended option first. Collect every open question before building, then build on all the answers. Don't build, ask, build, ask.
- **When the owner picks an item that is their decision, review it with them before editing.** When they pick build work, build it.
- **Before a publish, merge or deploy of something owner-facing,** state the exact steps in chat and wait for a yes. Fetch `main` first, because another session may hold an approved version. An approval given in another session wins.
- **Show the real thing:** open the real page or app for the owner, or put a test build on the real host with a rollback, before the slow part (tests, reviews, PRs). Screenshots are for the agent's own checks.
- **Check facts from the source files** before an expensive build, and take timings from logs before re-running a slow job.
- **Progress:** say the plan and an ETA at the start, one line per milestone (time from `date +%H:%M`, because agents' clocks drift), and a blocker or failed check when it happens. The final report says plainly what was skipped, failed or not checked.
- **Don't list owner-started or closed work as pending.** `not-pending.md` holds the rules.
- **Branch cleanup means local branches** unless the owner names the remote. Ask before deleting any remote branch that isn't an `agent/` branch, and name each one. A merged branch can still be a tracked line of work.
- **Never put private details** (hosts, IPs, logins, paths of private services) in tracked files. They go in a gitignored `private/` folder.
- **A tiny docs slip onto `main`** can stay. Still branch by default.

### 4.2 Writing (`AGENTS.md` pointer to the project's writing rules; `voice-reviewer`)

The rules cover all writing for the owner, not only site pages: docs, slides, commit and PR text, tooltips and chat drafts.

- State plain facts: what the job was, what was done, what came out, numbers.
- Leave out: slogans, morals and closing summaries, pull-quote lines, metaphors used as explanation, colon reveals, punchy imperatives, speaking for the reader ("people mix these up"), abstract openers ("this topic has"), balanced pros and cons ("which is good, and it also…"), and the ", not X" contrast tail.
- Short UI text uses the fewest words that say what it is.
- End-user docs open with what the reader can do, with a short overview. The technical record goes in a separate reference file.
- Text the owner will submit somewhere reads at high-school level: first person, short paragraphs.
- When cutting filler, keep every fact or rule the sentence held.
- A set-phrase checker (`check_writing.py`) catches only fixed phrases. Read the rest by hand.

### 4.3 Running agents and long jobs (`handoff`, `coordinate`)

- **Heavy jobs run one or two at a time** per machine (full check, builds, remote runs). Running them in parallel can more than double each one's time. Parallel agents are still fine for reading, editing and focused tests.
- **Save the whole log of every long run** to a file and grep it for failures. Never pipe it through `tail` alone, because a failure whose log was cut costs a full rerun.
- **Delegate as coordinator.** When two or more PRs wait on chores, hand commits, merges of main, baseline regeneration, CI waits and merges to background agents, and run long waits with `run_in_background`. Keep decisions, review triage and deploys. (The owner: "I think you're doing too much yourself. Please background your tasks.")
- **A background agent's end-of-run text can be lost** after its first hand-back, so the brief tells it to also send its report with `SendMessage`. Stewards hand back every turn and wake on their own Monitor.
- **Timing comparisons on a shared machine** take turns with a lock in `/tmp` (a scratchpad lock is invisible to other sessions), wait for the load to drop, use a private cache, and report job counts beside times.

---

## 5. Lessons and the rules they produced

Each rule exists because the problem happened more than once. Keep the reason next to the rule wherever it lands.

| What kept happening | Rule | Where |
|---|---|---|
| A second session switched the branch under the first, and a commit landed on the wrong branch | One worktree per task; hooks block edits and commits in the main checkout | 3.4, 3.5 |
| Guards missed `$(ssh …)` and `xargs ssh`, and four review rounds patched the subagent guard piecemeal | One shared shell parser for every guard | 3.3 |
| Reviews flagged "bugs" that weren't real, and agents fixed them | Every finding goes through `finding-verifier`; WRONG is never fixed | 3.11, 3.15 |
| A forked `/code-review` returned nothing, twice | Review by hand and say so | 3.15 |
| Code reviews kept finding the same AI habits (copied helpers, `from None`, dated comments, source-grep tests, bare dicts) | Habits listed in `AGENTS.md`, counted by a ratchet | 3.1, 3.14 |
| A ratchet failed when a count fell, and broke every open branch under strict merges | A fall passes with a note; `--update` locks it in | 3.14 |
| A PR failed CI after it opened, which cost a fix, another merge of main and another CI run while the queue waited | Run what CI runs, on the merged code, before the PR opens | 3.14 |
| Merges from two sessions raced, and a merge landed out of turn | One coordinator, `ready`/`go`, `--match-head-commit` | 3.12 |
| Six remote runs for one stage; parallel heavy jobs doubled each one's time | One full run per PR; heavy jobs one or two at a time | 3.16, 4.3 |
| A failed remote run kept only its last 6 lines and had to be repeated (20 minutes) | Save the whole log, always | 3.16, 4.3 |
| The owner kept asking for status | A live dashboard from every multi-lane coordinator | 3.12 |
| The coordinator did every commit and merge itself and became the bottleneck | Delegate chores to background agents; keep decisions and deploys | 4.3 |
| Context filled while lanes were still running | A steward takes deploys and reporting before a clear, from a hand-off file | 3.12 |
| Every branch conflicted on `STATUS.md` | One file per status entry, built and gitignored | 3.13 |
| Closed or owner-started items kept coming back as to-dos | `not-pending.md` plus the `whats-left` skill | 3.12, 3.13 |
| Every session loaded a long `AGENTS.md` | Capped by a check; detail moves to `/done`, skills and folder files | 3.1 |
| Too many approval questions stalled the work | Ask only new decisions, batched, recommended first | 4.1 |
| An agent started editing an item the owner wanted to review first | Review owner-decision items before editing | 4.1 |
| A publish went out without the plan being shown, over another session's approved version | State the steps, fetch `main`, and wait for a yes | 4.1 |
| Lanes overran their turn limit | Split lanes likely to pass about 80 turns; progress lines; stop at a clean point | 3.11, 3.12 |
| `tail -F` missed progress files created later | A Monitor that polls the folder and counts lines | 3.12 |
| Dashboard rows went stale | Check rows against GitHub | 3.12 |
| Merged remote branches that were tracked lines of work were deleted | Ask before deleting any non-`agent/` remote branch | 4.1 |
| `pkill -f script.py` killed another session's run | Stop by PID or by your worktree path | 3.1 |
| A merged worktree with a submodule, or a dead session's locked worktree, was never swept, and 35 piled up | The sweep handles submodules and dead-session locks | 3.7 |
| The owner rejected AI-sounding prose repeatedly | The writing rules, a checker and a voice reviewer | 4.2 |

---

## 6. README: how to adopt the template

1. Copy the template in, or start a new repo from it. Run `git config core.hooksPath .githooks` (`make wt` also sets it).
2. Copy `.claude/settings.local.example.json` to `.claude/settings.local.json`.
3. Fill in the `AGENTS.md` and `/done` placeholders: verification, deploy, critical review paths, do-nots, session cap.
4. Fill in `guard_config.json` (ask and block patterns, an optional forbidden-word fingerprint module, an optional live-lock flag and hosts), `check_after_edit.py` `WATCHED`/`CHECKS`, and the worktree mirrors.
5. Set the strict folders in `mypy.ini`, then run each ratchet with `--update` once to write its first baseline.
6. Write the first status entries and ADR-001 (what the project is).
7. Protect `main` on GitHub: require the `check` job and up-to-date branches, and disallow bypassing.
8. Run `./tools/check.sh` and open a test PR to confirm that CI, the docs-only path, the merge and the sweep all work.

---

## 7. Build order and acceptance

1. Skeleton files, capped `AGENTS.md`, `/done`, wiki (status folder, not-pending, projects template), Makefile.
2. `shell_parse.py` with tests.
3. `worktrees.py` with tests, then the sweep hook. Then `orient.py` and `status.py`.
4. `main_guard`, `edit_guard` and `subagent_guard` on top of `shell_parse`, with tests.
5. `check.sh` with the docs-only path, the audits and ratchets, CI, pre-commit.
6. `check_after_edit` (ruff and matching tests).
7. The agents, the four skills, the dashboard template and the Cursor mirror.
8. README.

**Done when**, in a scratch GitHub repo made from the template:

- an agent session is blocked from editing and committing in the main checkout. It runs `make wt`, edits, commits, pushes and opens a PR with CI green, and merges without `--admin`;
- the worktree is swept 30 minutes later;
- `git push --force`, `gh pr merge --admin` and `echo $(git push origin main)` are all blocked;
- a subagent's `timeout 5 git push` is blocked, and its `grep push` passes;
- a docs-only PR takes the fast path in CI under the required `check`;
- a new `sys.exit` in an imported module fails `check_habits.py`, and removing an old one passes with a note;
- `check_agent_docs.py` fails after a referenced file is renamed, and when `AGENTS.md` passes 70 lines;
- two worktrees that each add a status entry merge without conflict.

---

## 8. Leave out

- **hart's domain:** JMRI, CATS, signal logic, MQTT, field turnouts, PanelPro, `tables.xml`, the operating flag's specific hosts, the ops, tables and roster pulls, STS, AnyRail, panel approvals and fingerprints, the Pi and Windows deploys, the website deploy, the name rules (P&CV/P&OV), the vendor-source folders, and the private name and its fingerprint module. Keep the mechanisms (the live lock, the forbidden-text check, the deploy skill pattern) as config.
- **Machinery too heavy for a starting template.** Mention these in the README as later options, with a pointer:
  - the traced check stamps that skip unchanged jobs (`tools/audit/check_stamps.py`, `traced.py`);
  - the step manifest that drives `check.sh` (`tools/pipeline/checks.toml`, ADR-037);
  - the pipeline map of every reader and writer of a file (`docs/pipeline-map/`, `pipeline_query.py`, its merge driver);
  - the data-readers rule (one library reads each data file, ADR-033).

  They pay off only in a repo with many generated outputs.
- **Anything private:** values from `private/`, `.env.local`, tool memory, host notes, network details, the owner's email.
