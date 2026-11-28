# claude_env: handoff for building an agent-ready project template

This file tells the person or agent who builds the `claude_env` template what to build. The template is a starting repo that any new project can copy. It brings the working rules, guard hooks, worktree workflow and close-out that proved themselves in an earlier project, without anything specific to that project.

**Leave out:** anything about one domain, such as layout hardware, host deploys, file syncing between machines, publishing pipelines, or names that must stay private. The template keeps the *mechanisms*, such as a deploy skill or a check that a private word never gets published. Each new project fills in its own values.

A working reference implementation is in `~/hart` on this Mac (paths given below). Read it for ideas, but don't copy its domain rules.

---

## 1. Principles the template has to keep

1. **One rule source.** `AGENTS.md` holds every rule. `CLAUDE.md`, Cursor rules, slash commands and agent definitions point at it and never repeat it. When a rule changes, it changes in one place.
2. **Chat is a scratchpad, and decisions live in the repo.** Facts and decisions go in `wiki/` (live status plus ADRs), never only in chat or in tool memory. Tool memory holds only personal preferences.
3. **Hooks enforce the rules, not the permission prompts.** The guard hooks run in every permission mode, so the owner can trust agents (bypass mode plus a short deny list) without losing the guardrails. To fix friction, extend a hook or the deny list. Don't add a long allow list.
4. **One worktree per task.** The main checkout stays on `main` for pulls. Every agent session works in `.claude/worktrees/<topic>/` on `agent/<agent>/<topic>`. Two sessions can never switch a branch under each other.
5. **Done means done.** After a change, the agent commits, pushes, opens a PR, merges it once checks pass, and reports, without being asked. The close-out in `AGENTS.md` overrides any default "don't commit unless asked" behaviour.
6. **The checks are the contract.** One `tools/check.sh` runs every check. CI runs the same script on every PR, and `main` is protected and requires it.
7. **Agent docs can't go stale quietly.** A check fails when an agent instruction file names a path that no longer exists.
8. **Guardrails, not a security boundary.** Every hook says in its docstring that it reads command text, which is easy to get around. They catch mistakes. They don't stop someone determined.

---

## 2. Repo layout to build

```
claude_env/
├── AGENTS.md                     # the one rule source (template with placeholders)
├── CLAUDE.md                     # one line: "Read AGENTS.md." (Claude Code loads this)
├── README.md                     # how to adopt the template in a new or existing repo
├── Makefile                      # `make` lists shortcuts; wt, wt-sweep, check, docs-index
├── .gitignore                    # includes .claude/worktrees/, .claude/settings.local.json, .env*, __pycache__
├── .githooks/pre-commit          # runs tools/audit/check_tracked_policy.py
├── .github/workflows/check.yml   # runs ./tools/check.sh on pull_request
├── .claude/
│   ├── settings.json             # hooks wiring (shared, committed)
│   ├── settings.local.example.json  # bypassPermissions + deny list, copied by hand
│   ├── hooks/
│   │   ├── main_guard.py         # PreToolUse Bash
│   │   ├── edit_guard.py         # PreToolUse Edit|Write|MultiEdit|NotebookEdit
│   │   ├── check_after_edit.py   # PostToolUse Edit|Write|MultiEdit (watched paths → quick checks)
│   │   ├── worktree_sweep.py     # SessionStart + PostToolUse Bash (after gh pr merge)
│   │   └── subagent_guard.py     # wired from agent frontmatter, not settings.json
│   ├── commands/done.md          # "/done": run the close-out in AGENTS.md, every step
│   ├── agents/
│   │   ├── repo-auditor.md       # read-only health audit
│   │   ├── code-tracer.md        # read-only "why does X behave like this"
│   │   └── _TEMPLATE.md          # skeleton for new project agents
│   └── skills/
│       └── _TEMPLATE/SKILL.md    # skeleton for project skills (deploy, pull, etc.)
├── .cursor/                      # optional mirror for Cursor users
│   ├── rules/close-out.mdc       # alwaysApply pointer to AGENTS.md
│   ├── commands/done.md
│   ├── hooks.json                # beforeShellExecution → hooks/main_guard.py
│   └── hooks/main_guard.py       # adapter that calls the Claude guard's rules
├── wiki/
│   ├── home.md                   # map of the wiki; agents read it first
│   ├── STATUS.md                 # live state, one screen, no history
│   ├── STATUS_LOG.md             # dated history moved out of STATUS
│   ├── WAITING_ON_HUMAN.md       # only items blocked on the owner
│   ├── AGENTS_GIT.md             # branches, worktrees, where instructions live, subagent rules
│   └── decisions/
│       ├── README.md             # ADR index table: number, subject, status
│       └── ADR-000-template.md
├── docs/
│   └── INDEX.md                  # generated by tools/build_docs_index.py
└── tools/
    ├── check.sh                  # every check; CI-safe; prints "--- name" per step
    ├── build_docs_index.py
    ├── agent/
    │   ├── worktrees.py          # new / sweep
    │   └── tests/test_worktrees.py
    └── audit/
        ├── check_agent_docs.py
        ├── check_tracked_policy.py
        ├── check_public_text.py  # optional: forbidden-word / personal-email scan
        └── tests/                # tests for every hook and audit script
```

---

## 3. Component specs

### 3.1 `AGENTS.md` (template)

Keep the same sections in the same order, with `<PLACEHOLDER>` where a project fills in its own values:

- **Header:** "Read `wiki/home.md` first. Chat is a scratchpad; decisions live in `wiki/`."
- **Commands table:** "Do | Command". Start with `make` (list shortcuts), `make wt TOPIC=<topic>` (start a task), `./tools/check.sh` (checks), and the docs index. Projects add their own rows, such as deploy, local preview and screenshots.
- **Definition of done**, which overrides the default "don't commit unless asked":
  1. **Wiki:** if a live decision or the project state changed, update `wiki/STATUS.md`, plus an ADR if it is a decision.
  2. **Commit** in your own worktree, never in the main checkout. Write a conventional message of one or two sentences that says *why*, not which files changed. Stage files by name, never `git add -A`. Never commit `.env*` or credentials.
  3. **Push** the branch (`git push -u origin HEAD`). Never push to `main`. An agent may merge its own PR once the required check passes, but never with `--admin`. Before merging a code change, run `/code-review medium` and fix what it confirms. Docs-only PRs skip the review. Merged worktrees are swept automatically.
  4. **Project-specific verification:** `<PLACEHOLDER: e.g. integration test, real-app smoke test>`. Report `SKIPPED` with the reason when it can't run.
  5. **Deploy** when live artifacts changed: `<PLACEHOLDER>`. Docs-only changes skip it, and the report says so.
  6. **Report:** commit hash, whether it was pushed, the PR, test results, and what was deployed.
- **Working on existing scripts:** leave a script safer in the same PR. For a small fix, add a test for the behaviour you changed. For a feature or repeated rework, also test the behaviour it depends on, then split the script if that helps, in a separate commit that changes no behaviour and only after the tests exist. Running a script or changing only its docs owes nothing. If the work relied on untested behaviour for something live, say so. Don't start a cleanup nobody asked for. If the safe version is bigger than the task, name it and let the owner decide. Find the biggest files with `git ls-files '*.py' | xargs wc -l | sort -rn`.
- **Subagents:** a table of tasks and agents, plus these rules:
  - Call an agent without being asked for one bounded job that would mean reading across many files, and say which one you used.
  - For broad work (several agents, a staged rebuild, or something the owner may want to steer), suggest it in one line and wait.
  - Stay in the main session for a handful of tool calls, and for deploys and live systems.
  - Agents that edit files run with `isolation: "worktree"`.
  - Use `general-purpose` only when nothing fits. If the same kind of job keeps landing there, propose a new agent.
- **Do not:** a project-specific list. Seed it with the general ones: never force-push, never push to `main`, never bypass hooks with `--no-verify` or `--admin`, and never patch vendored or third-party code without explicit confirmation.
- **Pointers:** links to the wiki, ADRs and `wiki/AGENTS_GIT.md`.

Style rules for `AGENTS.md` itself: short imperative bullets, and every rule has one home. Name each hook that enforces a rule so the agent knows a block is deliberate.

### 3.2 `.claude/hooks/main_guard.py` (PreToolUse, Bash)

Reference: `~/hart/.claude/hooks/main_guard.py` (keep the git parts; drop the JMRI, MQTT and private-name parts, or make them config-driven).

- Split the command on `&& || ; | newline` and track `cd` and `git -C` so each part is judged in the right directory.
- **Block (exit 2, reason on stderr):**
  - a commit on `main`; a push to `main` (explicit refspec, or a bare push while on `main`);
  - any force-push (`--force*`, `-f`, a `+refspec`), and `--all`/`--mirror`;
  - `gh pr merge --admin`;
  - in the main checkout of a repo that uses worktrees (detect it by the presence of `tools/agent/worktrees.py`): any commit, and any `git switch`/`checkout` to something other than `main`. Restoring files with `--` or existing paths is still allowed.
- **Ask** (`permissionDecision: "ask"`) for commands the project lists as outward-facing. The list comes from a small config, such as `tools/agent/guard_config.json` with `ask_patterns`, `block_patterns`, and `forbidden_words_check` (path to a fingerprint-checker module, optional).
- **Optional forbidden-text check:** block a commit, tag, PR, issue, comment or release whose text or `--body-file` contains a forbidden word. Use fingerprints so the word is never spelled out in the repo. **If the checker is configured but fails to load, block. Never let it through.**
- **Optional "app is running" lock:** block commands that write files a running app owns (configurable process regex + command list). An env var override exists for tests.
- Pushes from submodules or other repos pass. The guard applies only to its own project (compare `--show-toplevel` with `CLAUDE_PROJECT_DIR`).

### 3.3 `.claude/hooks/edit_guard.py` (PreToolUse, Edit/Write)

Reference: `~/hart/.claude/hooks/edit_guard.py`. Use it almost as it is.

- Resolve the target path, find the nearest `.git` *without following symlinks*, and allow the edit if it is in a worktree (where `.git` is a file) or outside any repo.
- In the main checkout, allow gitignored files (`git check-ignore -q --no-index`) and block everything else with the `make wt` hint.
- Reuse `main_guard.main_checkout()` so both hooks agree on what the main checkout is.

### 3.4 `tools/agent/worktrees.py` + `.claude/hooks/worktree_sweep.py`

Reference: `~/hart/tools/agent/worktrees.py` (218 lines). Generalize `MIRRORS` into a config list, empty by default.

- `new <topic> [--agent claude]`: validate the topic (`[a-z0-9]+([-_][a-z0-9]+)*`), `git fetch`, then create `.claude/worktrees/<topic>` on `agent/<agent>/<topic>` from `origin/main`. Optionally symlink gitignored mirrors (large media, venvs) from the main checkout, and add them to that worktree's `info/exclude`.
- `sweep [--dry-run] [--keep DIR]`: remove a worktree and its local branch only when **all** of these hold:
  - GitHub (`gh pr list --state merged --head <branch>`) shows a merged PR whose head is the worktree's commit or a descendant of it;
  - the merge is at least 30 minutes old (the grace period lets the merging session finish);
  - the worktree has no uncommitted or untracked changes;
  - it is not a `--keep` directory, meaning not the caller's own.

  Never touch remote branches. Print `removed …` / `kept … (<reason>)`.
- The `worktree_sweep.py` hook runs `sweep --keep <cwd> --keep <project>` at **SessionStart** and after any Bash command matching `gh pr merge`. It surfaces the result as `additionalContext`, **never blocks**, and exits 0 on any failure.

### 3.5 `.claude/hooks/check_after_edit.py` (PostToolUse, Edit/Write)

Reference: `~/hart/.claude/hooks/check_after_edit.py`.

- A `WATCHED` regex of high-value files and a `CHECKS` list of fast commands, both empty in the template. Projects fill them in.
- Run the checks in the checkout that holds the edited file (its worktree), not `CLAUDE_PROJECT_DIR`.
- Use a time budget of about 20 seconds. Skip what's left with a message rather than letting it time out, so a skip doesn't look like a failure.
- Exit 2 with the tail of each failing check's output so the agent sees it right away.
- Its docstring notes that edits made through Bash (sed, generators) bypass this hook, which is why `tools/check.sh` remains the gate.
- A test asserts that every entry in `CHECKS` is also in `tools/check.sh`.

### 3.6 `.claude/hooks/subagent_guard.py`

Reference: `~/hart/.claude/hooks/subagent_guard.py`. It is wired **from each agent's frontmatter** (`hooks: PreToolUse: Bash`), so the main session is unaffected.

- Block, at the start of each command segment: `git commit|push|merge|rebase|reset|stash|switch|checkout|restore|clean`, `ssh`, `scp`, `rsync`, `make deploy*`, and project-listed deploy or publish scripts.
- The message reads: "Blocked for subagents: … Report it to the main session instead."
- Matching where a command starts means `grep ssh` still works.

### 3.7 `.claude/settings.json` (committed) and `settings.local.example.json`

`settings.json` wires the hooks above with `"$CLAUDE_PROJECT_DIR/.claude/hooks/<name>.py"`, gives the sweep a 60-second timeout, and includes a small allow list of truly read-only commands only.

`settings.local.example.json`, which the owner copies to `settings.local.json` by hand:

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

The README explains the trade-off: hooks are the guardrails, and a session launched with a different mode (`--permission-mode`, Shift+Tab, or a launcher) overrides `defaultMode`. If prompts come back, check the mode first.

### 3.8 Subagents

Write the conventions into `wiki/AGENTS_GIT.md` and follow them in every agent file:

- Frontmatter: `name`, `description` (when to use it, in one sentence), `model` (Sonnet for mechanical or review work; keep logic, geometry and deploys on the main model), `maxTurns` (40–60), `disallowedTools` (`Edit, Write, NotebookEdit, Agent, Workflow` for read-only agents), and the `subagent_guard` hook.
- Body:
  - the first line states read-only or the edit scope;
  - "Read X first";
  - verify every claim against the repo, because a guess is not a finding;
  - a report format with a size cap (for example, at most 20 findings, worst first, with file:line, evidence and action; or under 200 words);
  - "Say what you did not check";
  - "The close-out belongs to the main session";
  - "At the turn limit, stop at a clean point and say what is left."
- The definition holds the standing rules, and the brief holds only the goal, the scope and what is already ruled out.
- Split jobs likely to pass 50 turns into stages. Run builders one at a time. `isolation: "worktree"` branches from `main`, so it only suits work that doesn't depend on unmerged changes.
- For long runs, the agent reports progress and estimates, and the main session keeps a running view for the owner.
- Add an agent only when a task recurs. Never add one for deploys or live systems.

Ship two generic agents (`repo-auditor` and `code-tracer`) plus `_TEMPLATE.md`.

### 3.9 Skills and commands

- `/done` (`.claude/commands/done.md`) says: "Run the definition of done in `AGENTS.md`, every step, then report as it says."
- `_TEMPLATE/SKILL.md` follows the pattern that worked:
  - a `description` that starts "Use when…" and lists the trigger situations and error messages;
  - a "Before you run it" section listing preconditions and do-nots;
  - numbered steps that call one real script (the skill never contains the logic);
  - a "Why it stops" section for each guard message;
  - a "Sources" section listing scripts and ADRs.

### 3.10 Wiki

- `home.md`: a table of areas and paths, plus a "Live status" link line. Keep it under 30 lines.
- `STATUS.md`: "Updated YYYY-MM-DD", a **Current state** section of bullets with one bold topic each, and an **Owed** section. It holds the present only. Dated history moves to `STATUS_LOG.md` as "Updated: date — what changed and why".
- `WAITING_ON_HUMAN.md` holds only what is blocked on the owner, plus future goals marked "not a gate".
- ADRs are named `ADR-NNN-slug.md` and have Context, Decision, Consequences, and Status (Accepted, Superseded by NNN). The README holds the index table. When an ADR is superseded, mark it instead of deleting it.
- New documents go in `docs/`, and the index script regenerates `docs/INDEX.md`.

### 3.11 Checks and CI

- `tools/check.sh`: `set -uo pipefail`, a `run name cmd…` helper that prints `--- name` and records failures, and a non-zero exit when any check failed. It skips steps that need local-only data when `CI` is set, and says so.
- It always includes:
  - `check_agent_docs.py`: Markdown links and backticked paths in `AGENTS.md`, `*/AGENTS.md`, `.claude/*`, `.cursor/*`, `wiki/home.md` and `wiki/AGENTS_GIT.md` must exist;
  - `check_tracked_policy.py`: no tracked `.env*`, keys or ignored files; also the pre-commit hook;
  - the unit tests for hooks and audits.
- `check.yml` runs on `pull_request` with `permissions: contents: read`, sets up Python and runs `./tools/check.sh`.
- In the README, explain how to set up branch protection on `main`: require PRs and the `check` job, and allow no force-push and no deletion.
- `.githooks/pre-commit`: enable it in a fresh clone with `git config core.hooksPath .githooks`. `make wt` can set it.

### 3.12 Tests (required before shipping)

Use `unittest` and feed each hook JSON on stdin. Cover:

- **`main_guard`:** commit and push on `main`; push with a `+refspec` or `-f`; `--admin` merge; checkout of a branch in the main checkout vs `checkout -- file`; `cd` into a worktree then commit (allowed); a compound command where an earlier `checkout -b` leaves `main`; forbidden-text check failing closed.
- **`edit_guard`:** main checkout file (blocked), gitignored file (allowed), worktree file (allowed), symlinked mirror inside a worktree (allowed).
- **`worktrees.plan()`:** merged and old (removed), merged inside the grace period (kept), dirty (kept), commits after the merge (kept), `--keep` (kept), no PR (kept).
- **`subagent_guard`:** blocks `git push`, allows `grep push`.
- **No side effects:** tests never push, publish, or call a real host. Use a git-only `PATH` and `example.invalid` hosts.

### 3.13 Cursor mirror (optional)

`.cursor/rules/close-out.mdc` is `alwaysApply: true` and points at `AGENTS.md`. It says the close-out overrides Cursor's default git protocol and describes running `make wt TOPIC=x AGENT=cursor` and opening that folder. `.cursor/hooks.json` runs a thin adapter that translates Cursor's hook payload and calls the same `main_guard` rules. Cursor has no `/code-review`, so Cursor agents leave the merge to the owner.

---

## 4. Working behaviours to write into AGENTS.md

These came from the owner's feedback over time, and they apply to any project:

- **Act when you have enough to act.** Don't re-ask decided questions or narrate options you won't take.
- **Report faithfully.** Give failing output verbatim, say `SKIPPED` with the reason, and don't hedge on verified results.
- **Ask before outward-facing or hard-to-undo actions** that the rules don't already authorize, such as deleting remote branches that aren't agent branches or publishing to external services. Approval in one context doesn't carry over to the next.
- **Writing for end users:** lead with what the reader can do, in plain words, overview first. Keep the technical record in a separate reference file.
- **Showing work for review:** open the real page or app for the owner. Screenshots are for the agent's own checks.
- **A tiny docs slip onto `main`** can stay. Still branch by default.
- **Don't list owner-started work as pending.** Some work starts only when the owner says so, such as intake of new material or parked side projects. Never show it as backlog.

---

## 5. README: how to adopt the template

1. Copy the template in, or start a new repo from it, then `git config core.hooksPath .githooks`.
2. Copy `.claude/settings.local.example.json` to `.claude/settings.local.json`. It is gitignored.
3. Fill in the `AGENTS.md` placeholders: verification step, deploy command, do-not list.
4. Fill in `check_after_edit.py` `WATCHED`/`CHECKS`, `guard_config.json`, and the worktree mirrors list, if any.
5. Write `wiki/STATUS.md` and ADR-001 (what the project is).
6. Protect `main` on GitHub and require the `check` job.
7. Run `./tools/check.sh` and open a test PR to confirm that CI, the merge and the sweep all work.

## 6. Build order and acceptance

1. Skeleton files, `AGENTS.md`, wiki, Makefile.
2. `worktrees.py` with tests, then the sweep hook.
3. `main_guard` with tests, then `edit_guard` and `subagent_guard`.
4. `check.sh`, audits, CI, pre-commit.
5. Agents, the skill template, `/done`, and the Cursor mirror.
6. README.

**Done when:**
- in a scratch GitHub repo made from the template, an agent session:
  - is blocked from editing and committing in the main checkout;
  - runs `make wt`, edits, commits, pushes and opens a PR, with CI green;
  - merges without `--admin`;
- the worktree is swept 30 minutes later;
- `git push --force` and `gh pr merge --admin` are both blocked;
- `check_agent_docs.py` fails after a referenced file is renamed.
