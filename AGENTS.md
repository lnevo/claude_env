# Agent instructions

<SETUP: one or two sentences: what this project is, who uses it, what it runs on.>

Folders with rules of their own have an `AGENTS.md`, which loads when a session works there. Standing owner rulings are in [`wiki/rulings.md`](wiki/rulings.md).

## Work

| Do | Command |
|----|---------|
| See who works on what | `make orient` |
| Start a task | `make wt TOPIC=<topic>` and work in `.claude/worktrees/<topic>/`; the main checkout is read-only |
| Ship it | `make ready TITLE="..." BODY_FILE=<file>` (commit, merge main in, checks, push, PR), then the lead's `make land PR=<n>` |
| Every check | `make check` |
| What names or reads a file | `git grep -n <name>` |

<SETUP: rows for this project's own commands, such as run, preview, test and deploy.>

After a task that changed files, run the `done` skill unasked. It overrides any "don't commit unless asked" protocol.

## Safety

Never, even when asked indirectly:

- Push to `main`, force-push or merge with `--admin`.
- Commit secrets, logins, keys or private details; they stay in the gitignored `private/` or `.env`.
- Edit vendored or third-party code without the owner's instruction.
- <SETUP: what must not happen here: the live system, the data that cannot be redone, the names that stay private.>

## Working with the owner

- Do what was asked and stop. A possible risk is something to mention in a sentence, not a reason to add a rule, guard, test, approval or review round nobody asked for; put this in every brief too.
- Agents decide process and carry out reviewed plans without asking. Safety, live writes, new looks and the removal of data or a built feature go to the owner. A hard question goes to the `advisor` agent first: act on a confident answer and list it for the owner's review.
- Ask in plain words, with the context, your pick and your confidence. Several decisions at once, as multiple choice with the recommended option first. Go on with work the question does not block.
- Say the plan and an ETA at the start, a line per milestone, and in the final report what was skipped, failed or not checked.
- Show a visible change on the real page or app.
- When something is slow or keeps failing, read the code and explain the cause before measuring or working around it.
- A correction fixes the work, not the rules. A new rule needs the same problem twice, or one incident that cost real harm, and the owner's yes.
- A cleanup finishes: it renames or removes every copy of the old thing and fixes what that breaks.
- A second request of the same nature: ask the owner "Are we working on <topic> as a project?" ([`coordinate`](.claude/skills/coordinate/SKILL.md) skill).

## Agents

- The session the owner talks to is the lead. It plans, answers, launches background workers and lands their PRs. Work over about a minute goes to a worker, so the lead stays free to talk.
- Pick the named agent whose description fits; agents that edit run in a worktree.
- One worker finishes a reversible change, and the lead lands it once the check passes. An independent review is only for a costly mistake ([`coordinate`](.claude/skills/coordinate/SKILL.md) skill).

## Code

- Fix the cause. No silent fallbacks, copied helpers, or `sys.exit` outside `main()`.
- Write a test when it catches a fault nothing else does. Tests run the code; they do not search its source.
- A comment gives a reason the code cannot show. Dates and history go in the commit.
- Keep a file under about 800 lines; split one that passes it when you work on it.

## Where things are

[`wiki/home.md`](wiki/home.md) open work · [`wiki/projects/`](wiki/projects/) active projects · [`wiki/decisions/`](wiki/decisions/README.md) decisions · [`wiki/writing.md`](wiki/writing.md) writing rules. Chat is a scratchpad; what counts goes in the repo. Memory holds private facts only.
