---
name: handoff
description: Use when the owner asks "are you done?", "what are you running?" or "ready to clear?", before /clear or /exit, at about 70% context, or when work is handed to or taken from another session.
---

# Hand-off and end of a session

The owner should never have to chase a session's leftovers.

## What is running

Answer from the state, not from memory: background shells and tasks, subagents, servers this session started, open PRs it holds and uncommitted work (`make orient`). Name each with what it waits for and its ETA. With nothing running, say "Ready to clear" in one line.

## Handing off

At about 70% context, or when asked, launch nothing new.

1. Write on the project page what only this session knows: decisions, what was learned, what is next in order, and what waits on the owner. Branches and PRs speak for themselves. Ship the page.
2. Put a standing owner ruling in `wiki/rulings.md`.
3. Let running workers finish, or name them and their worktrees on the page.
4. Stop what this session started, by its task id or PID.
5. Tell the owner it is ready to clear, and the line to start the next session with: `Take the hand-off in wiki/projects/<page>.md`.

## Taking over

Read the page, run `make orient`, and start the items that are ready without asking for a go, unless the page says to wait.
