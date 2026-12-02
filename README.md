# claude_env

A starting repo for projects that agents work on. It brings the working rules, guard hooks, worktree workflow, close-out, multi-agent coordination and code-quality checks, with no project domain in them. A new project copies it and fills in the placeholders.

## What is in it

| Part | Where |
|------|-------|
| The rules every session loads (capped at 70 lines and 1,000 words) | [`AGENTS.md`](AGENTS.md) |
| The definition of done | [`.claude/commands/done.md`](.claude/commands/done.md) |
| Guard hooks: main checkout, pushes to `main`, force-push, `--admin`, subagent writes, worktree sweep | [`.claude/hooks/`](.claude/hooks/) |
| Subagents: `finding-verifier`, `repo-auditor`, `code-tracer`, `voice-reviewer`, `tool-fixer` | [`.claude/agents/`](.claude/agents/) |
| Skills: `coordinate`, `dashboard`, `whats-left` | [`.claude/skills/`](.claude/skills/) |
| Ship, land, sync and triage scripts | [`tools/agent/`](tools/agent/) |
| Every check, run the same way locally and in CI | `tools/check.sh` |
| CI's per-job table and failure annotations on the run page | [`tools/ci/job_summary.py`](tools/ci/job_summary.py) |
| The status portal: pages built from the event log, GitHub and the wiki, written locally; publishing optional | [`tools/status/`](tools/status/), `make portal` |
| Wiki: the Open work list, ADRs, project pages, not-pending | [`wiki/home.md`](wiki/home.md) |
| Cursor mirror (optional) | [`.cursor/`](.cursor/) |

`make` lists the shortcuts.

## How a change ships

1. `make wt TOPIC=<topic>` makes a worktree in `.claude/worktrees/<topic>/` on `agent/<agent>/<topic>`. The main checkout stays on `main`.
2. `make ready FILES="<files>" MSG="<message>" BODY_FILE=<file>` commits the named files, merges `origin/main` only when main changed a file the branch touches, runs the ratchets, `make static` and the project's extra stage (`READY_EXTRA` in the `Makefile`; skipped when empty), pushes and opens the PR. It never merges. It reads the commit and PR attribution lines from `.claude/ready-attribution.json` in the main checkout (gitignored): `{"commit": [lines], "pr": [lines]}`.
3. `/code-review medium`, then `make triage PR=N FINDINGS=<file>`: one read-only `finding-verifier` per finding, its defaults set by the session cap (`CLAUDE_SESSION_CAP`, else `SESSION_CAP` in `tools/agent/triage.py`). Only CONFIRMED findings are fixed.
4. `make land PR=N` takes a numbered ticket in the land queue and returns. A background job waits for the required `check` on the PR's head, merges one PR at a time with `--match-head-commit`, and watches main's push run. With main green, it removes the merged branch's worktree (when clean and unlocked) and the claim lines whose worktree is gone. A ticket follows a new head of its PR and keeps its place. `make land-status` shows the queue; `make land-wait PR=N` waits for the result.
5. A conflict with main is resolved in the lane's own worktree with `make sync-main`, so the merge drivers run. `CONTINUE=1` refuses a file that still has markers or is unchanged since the merge stopped; `KEEP=<path>` accepts one as the merge left it.

## Adopt it

1. Copy the template in, or start a new repo from it. Run `git config core.hooksPath .githooks` (`make wt` also sets it).
2. Copy `.claude/settings.local.example.json` to `.claude/settings.local.json`. It uses bypass mode and a short deny list; the hooks are the guardrails, and they run in every permission mode. A session launched with another mode overrides `defaultMode`, so if prompts come back, check the mode first.
3. Fill in the `<PLACEHOLDER>` lines in `AGENTS.md`, `.claude/commands/done.md`, `wiki/home.md` and `wiki/AGENTS_GIT.md`: verification, deploy, critical review paths, do-nots, the session cap (also `SESSION_CAP` in `tools/agent/triage.py`), the writing rules. Set `READY_EXTRA` in the `Makefile` to a command `make ready` runs before the push, such as the tests that read a changed data file.
4. Fill in `tools/agent/guard_config.json`: ask and block patterns, an optional forbidden-word fingerprint module, an optional live-lock flag and hosts, and `land_queue.dir` (`/tmp/<your-repo>-land-queue`, so two projects never share a queue; set the same folder in `main_guard.py`'s defaults). Then `WATCHED` and `CHECKS` in `.claude/hooks/check_after_edit.py`, and the worktree mirrors.
5. Set the strict folders in `mypy.ini`, then run each ratchet with `--update` once to write its first baseline.
6. Set the process budget's first caps from your own counts (`tools/audit/process_budget.json`, checked by `tools/audit/check_process_budget.py`). The cap on the words of the skill and agent descriptions, the only part of them every session loads, is fixed; the cap on process-code lines falls 10% each quarter. Hooks, agents and check steps are one in, one out; skills and ADRs are not, since a skill's body loads only when it is used and an ADR only when someone reads it. A skill only one folder's work needs goes in that folder's `.claude/skills/`, which loads once a session works there, so its description is not counted. A baseline from before this rule has a `skill-words` key: rename it to `description-words` with today's description count, and keep `start` and `process-lines`. `make skill-usage` counts each skill's loads from the session transcripts, for deciding a merge or retirement. This template's process-lines start count was reset once, after the template's build, on the owner's ruling (2026-11-28). A change ported from a parent project that goes over a cap raises that total's start count, and so its cap, by the change's own net amount, and its commit says so; the quarterly cut still applies (owner, 2026-12-02). After the ports the template's caps were set about 15% above its counts, so a project made from it has room to work (owner, 2026-12-02); a new project sets its own the same way.
7. Fill in the Open work list in `wiki/home.md` and write the next ADR (what the project is). ADR-001 (one Open work list) comes with the template.
8. Protect `main` on GitHub: require pull requests, require the `check` job, disallow bypassing (the rule binds admins), and block force-pushes and deletion. Leave "require branches to be up to date" off: with it on, every merge sends each queued PR back to merge main in and rerun CI, and `make land` refuses a PR that fell behind. Instead `make land` checks `check` on the PR head and watches main's own run after each merge, and a lane runs `make sync-main` only when GitHub shows a conflict.
9. Run `./tools/check.sh` and open a test PR to confirm that CI, the docs-only path, `make land` and the worktree sweep all work.

## Later options

These pay off in a larger repo. They are not in the template.

- **Report cards:** scored categories (project, code, data, agent experience) with a master page that shows every card and every wave dashboard, rescored at the end of each wave to catch slippage. They would add a tab to the status portal.
- **Check stamps:** traced stamps that skip check jobs whose inputs did not change.
- **A step manifest** that drives `tools/check.sh` from one file instead of a script.
- **A pipeline map** of every reader and writer of each file, with its own merge driver.
- **A data-readers rule:** one library reads each data file.
- **A remote runner:** `make remote CMD="./tools/check.sh"` runs the full check on a second machine against the pushed branch and saves the whole log locally; `make ready REMOTE=1` uses it as the gate.

## Home

A private GitHub repo until a real project has used it.
