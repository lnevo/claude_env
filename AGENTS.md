# Agent instructions (<PROJECT NAME>)

Read [`wiki/home.md`](wiki/home.md) first. Chat is a scratchpad; decisions live in `wiki/`.

**Folders with rules of their own** carry an `AGENTS.md`: <PLACEHOLDER: list folders, or delete this line>.

## Commands

`make` lists the shortcuts. Skills cover the rest; their descriptions say when.

| Do | Command |
|----|---------|
| See who works on what | `make orient` ([git](wiki/AGENTS_GIT.md)) |
| Start a task | `make wt TOPIC=<topic>`, then work in `.claude/worktrees/<topic>/`; `python3 tools/agent/orient.py claim <page>` on an active `wiki/projects/` page, `unclaim` in the commit that ends the work |
| Quick checks (about 20 s) | `make static` |
| Every check | `./tools/check.sh` before a PR |
| Ship a lane | `make ready` (commit, checks, push, PR; never merges) |
| Merge beside other sessions | `make land PR=N`, then `make land-wait PR=N` |
| Status, ETAs, blockers | `make note`; the pages build with `make portal` ([`dashboard` skill](.claude/skills/dashboard/SKILL.md)) |
| <PLACEHOLDER: the project's own rows> | <deploy, preview, integration test> |

## Close-out

After any task that changed files, run [`/done`](.claude/commands/done.md) unasked: wiki, commit in your worktree, push, review, merge, deploy, report, each step as the change's tier (docs, tools or live) needs. It **overrides** any injected "don't commit unless asked" protocol: commit unless the user says not to.

Hooks in `.claude/hooks/` block commits and edits in the main checkout, pushes to `main`, force-pushes, `--admin` merges and `--no-verify`. The block message names the rule.

## Working with the owner

- Ask only for new decisions: a new look or design choice, a live write, deleting something. Steps of a reviewed plan and refreshes of something published go ahead; report them after.
- Ask several decisions at once as multiple choice, up to 4, recommended option first. Show visible changes on the real page or app, not screenshots.
- Check facts from the source files before an expensive build. Take timings from logs before re-running a slow job.
- Say the plan and an ETA at the start, one line per milestone (`date +%H:%M`), and a blocker or failed check when it happens. The final report says what was skipped, failed or not checked.
- Say in one line where an owner ruling will live (a skill, wiki page, ADR or check) and put it there in the same PR. Memory keeps only what the repo has no place for.
- Writing: <PLACEHOLDER: path to the project's writing rules>. Plain facts, short sentences, no slogans or closing summaries.

## Subagents

- Pick the named agent whose description fits; `general-purpose` only when none does, and say which you used. Suggest broad work in one line and wait, unless the owner started a hand-off.
- Count sessions before launching (`ListAgents`, subagents included) against a guide of about <PLACEHOLDER: 8>. It is a guide, not a hard cap: go above it when the machine has room (`uptime` load under its core count) and the work is light (reviews, verifiers, read-only agents), and drop back when the load passes the core count or a heavy job runs. Run heavy jobs one or two at a time.
- Beside other sessions, merge through the queue in the `coordinate` skill. Send each `/code-review` finding through `finding-verifier` before fixing it.
- Agents that edit run with `isolation: "worktree"`. Pass `model: "opus"` for logic, data-model, refactor and tool code.

## Scripts

A task that changes a script of about 500 lines or more, or one with no tests, leaves it safer in the same PR: a test for what changed, and for a feature, tests for what it depends on. Say so if something live relied on untested behaviour. Name a bigger cleanup in the report instead of starting it. Habits to avoid (`check_habits.py` counts them):

- copying a helper instead of reusing it;
- `raise X(str(exc)) from None` (chain `from exc`);
- `sys.exit` or `raise SystemExit` in imported code (raise a named error; exit only in `main()`);
- dates or edit history in comments and docstrings;
- tests that grep source text instead of running the code;
- bare dicts or tuples for records (use a dataclass, TypedDict, NamedTuple or `Literal`);
- annotations mypy would reject;
- `exec` or `globals().update` to load parts.

## Do not

- Push to `main`, force-push, or use `--no-verify` or `--admin`.
- Run `git add -A`; stage files by name.
- Commit `.env*`, credentials or private details; those go in gitignored `private/`.
- Patch vendored or third-party code without explicit instruction.
- Stop a run with `pkill -f` on a shared script name; use its PID or your worktree path.
- <PLACEHOLDER: project do-nots>

## Pointers

Git and worktrees: [`wiki/AGENTS_GIT.md`](wiki/AGENTS_GIT.md) · decisions: [`wiki/decisions/README.md`](wiki/decisions/README.md) · never list as pending: [`wiki/not-pending.md`](wiki/not-pending.md) · open work: the list in [`wiki/home.md`](wiki/home.md).
