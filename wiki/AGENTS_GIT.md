# Git and multi-agent conventions

## Repo

- GitHub: <PLACEHOLDER: owner/repo>. Single remote `origin`.
- `main` is protected: PRs and a passing `check` job are required, branches must be up to date, and the rule binds admins too.
- Secrets never commit: `.env*`, credentials, private keys.
- A fresh clone needs `git config core.hooksPath .githooks` (`make pre-commit`; `make wt` also sets it). The pre-commit hook runs `tools/audit/check_tracked_policy.py`.

## Branch naming

| Pattern | Use |
|---------|-----|
| `main` | Accepted, releasable state |
| `agent/<agent-id>/<short-topic>` | Parallel agent worktrees |
| `spike/<topic>` | Time-boxed unknowns |
| `human/<topic>` | Direct human edits |

## Rules

1. One behaviour per PR when practical.
2. Agents never push to `main`. It takes a change only through a PR whose `check` passed on its last commit.
3. Do not amend pushed commits.
4. Every agent works in its own worktree, `.claude/worktrees/<topic>/` (`make wt TOPIC=<topic>`, or `isolation: "worktree"` for a subagent). Never edit, commit or switch branches in the main checkout; hooks enforce it. `make wt-sweep` removes merged, clean worktrees, and the session-start hook runs it too. A worktree with uncommitted work, or one a live session or land job uses, is kept.
5. **Who works on what:** `make orient` prints the merge queue's coordinator, claims, worktrees in progress (commits not on `origin/main`, or locked by a running session) and open PRs. A claim is one line under the `Status:` line of an active `wiki/projects/` page: `Claimed: <branch>, <absolute worktree path>, since YYYY-MM-DD HH:MM`. `orient.py claim <page>` writes it and `unclaim` removes it in the commit that ends the work, so `main` never carries one.
6. **Ship and merge:** `make ready` opens the PR; its extra stage (`READY_EXTRA` in the `Makefile`) runs before the push. Beside other sessions, merge through the queue: `make land PR=N`, `make land-status`, `make land-wait PR=N`. After a merge with main green, the land job removes the merged branch's clean, unlocked worktree and drops claim lines whose worktree is gone. A lane merges `origin/main` into its own branch with `make sync-main` (`CONTINUE=1`, with `KEEP=<path>` for a conflicted file that is right as the merge left it).
7. **Close-out:** [`/done`](../.claude/commands/done.md).
8. Update `wiki/` when a decision changes. A decision goes in its ADR; work goes in its project page and the Open work list in `wiki/home.md`. There are no status entries and no status log ([ADR-001](decisions/ADR-001-open-work-list.md)): each entry either restated its ADR or doc or held a fact that belongs on a page, and one list is read in one place. History is `git log` and the PRs.

## Where agent instructions live

`AGENTS.md` is the one source of rules. Everything else points at it, so a rule changes in one place. `tools/audit/check_agent_docs.py` fails if these files name a path that no longer exists.

| What | Where | Holds |
|------|-------|-------|
| Rules for every tool | `AGENTS.md` | Commands, close-out, owner, subagents, do-nots; capped at 70 lines and 1,000 words |
| Close-out steps | `.claude/commands/done.md` | The definition of done |
| Scoped rules | `<folder>/AGENTS.md` | Only what applies under that folder |
| Procedures | `.claude/skills/<name>/SKILL.md` | One skill per procedure |
| Subagents | `.claude/agents/<name>.md` | Each agent's standing rules |
| Facts and decisions | `wiki/`, ADRs | Never in chat or tool memory |
| Tool memory | Per-machine, outside git | Preferences only. Anything every agent needs goes in `AGENTS.md` or an ADR |
