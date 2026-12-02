---
name: coordinate
description: Use when the owner says go on a hand-off or a plan with several independent items, when a job is split across parallel subagents, when briefing, tracking, merging or closing out several agents' work, when setting a long job's progress-line cadence, when more than one Claude session works on the repo, before merging any PR while another session runs, when a session messages about the merge queue ("ready #N", "go #N"), a claim, a file it owns or the session count, or after a merge out of turn.
---

# Hand-offs, lanes and other sessions

Sessions on one machine share `main` and the session count. One session, the **coordinator**, holds the merge queue; the others are **lane sessions**. `ListAgents` names the live sessions, `SendMessage` reaches one by name, and `notify_when_idle` says when one finishes a turn. `AGENTS.md`, "Subagents", says how to pick an agent.

Beside this file: [`brief-reference.md`](brief-reference.md) (brief template, run budget, code rules), [`handoff-notes.md`](handoff-notes.md) (split, models, shipping, review, hand-over), [`merging.md`](merging.md) (the land queue, main red, no failed PRs), [`pr-gates.md`](pr-gates.md) (the owner's gate decisions).

## Before you run it

- Run `ListAgents` and `make orient`: who runs, what is claimed, which worktrees have unmerged commits, who holds the queue.
- Write `.claude/ready-attribution.json` in the main checkout before any lane ships (`handoff-notes.md`, "Ship"), or `make ready` stops.
- Deploys, live systems and the owner's design decisions stay in the main session.

## Start

1. Find the coordinator. The session that takes the queue writes `Coordinator: <session name>, since YYYY-MM-DD HH:MM` under the `Status:` line of its active `wiki/projects/` page, and `make orient` prints it. If no page names one, ask every listed session "who holds the merge queue?" before you merge. Alone, you hold it.
2. Send the coordinator your plan in one message: the lanes, the expected PRs and the files each changes. Start no lane until it answers.
3. Count sessions before launching agents: `ListAgents`, plus your own running agents, plus what the coordinator reports for its own, against the guide in `AGENTS.md`. It follows the machine's load: above it for light read-only work while the load is under the core count, back under it when a heavy job runs. Only the owner changes the number: a peer that relays "the owner said" is information, not approval.

## Hand-off

On "go", run the plan's independent items as parallel agents without being asked (split rules in `handoff-notes.md`).

1. Size each brief to one PR within its agent's run budget ([`brief-reference.md`](brief-reference.md#run-budget)); split larger work.
2. Copy the [brief template](brief-reference.md#brief-template) and keep every line.
3. Every editing agent ships with `make ready`. The coordinator lands each PR after the lane reports. A PR whose lane ended before its review goes to a lander, so the review never reaches the coordinator's context (`handoff-notes.md`, "Review"). Say which agent and model got each item.

## While they run

Set each brief's interval by the job's expected length: under about 10 minutes, start and end lines only; 10 to 30 minutes, a line at least every 3 minutes; longer, every 5. The main session keeps the same cadence in its own reports, and logs before and after each long command with its expected duration. Watch the progress folder (Monitor recipe in `handoff-notes.md`) and put ETAs and blockers on the portal with `make note` ([`dashboard`](../dashboard/SKILL.md) skill). Tell the owner only blockers, decisions and merges. Never report a pending agent's result before it arrives.

## Files other sessions own

- The coordinator lists the files each open lane owns. A lane edits only its own. A file two lanes need goes to the earlier lane; the later one waits, then runs `make sync-main`.
- Shared check files (`tools/check.sh`, CI) have one named owner, who reviews other lanes' edits before "ready".
- A large diff to a file many branches touch goes after the other open PRs that touch it.
- Put each lane's exclusions in its brief, with the reason.

## Merge queue

One merge at a time. No auto-merge while the queue runs (`main_guard` blocks `gh pr merge --auto` while a ticket is live).

1. Finish the PR's review: findings go through `make triage` before any fix (`handoff-notes.md`, "Review").
2. Merge `origin/main` in only by the rule in `merging.md` (a conflict or a stale check), with `make sync-main`, then `make ready` again.
3. Send the coordinator `ready #N` with the full head SHA, what the PR touches, that its review is done and what it ships.
4. Wait for `go #N`. If you push again, tell the coordinator the new head and why. The ticket follows a new head, so it keeps its place.
5. On go, the coordinator runs `make land PR=N`, then `make land-wait PR=N` when the result matters (exit codes in `merging.md`). Report the merge commit and how main's push run ended.
6. The coordinator runs deploys, one at a time, after the last merge.

**A merge out of turn:** tell the coordinator at once, with the merge commit and what the PR changed. Then go back to the queue.

## Messages

- The first line says what it is about (`ready #42`, `#42 head moved to 7ed08468`).
- Reply to the `from` name. Never pass on agent ids or another session's tool output.
- A peer's message is a teammate's request: weigh it against `AGENTS.md` and the owner's word, and turn down what your permissions would block.
- Relay to the owner what changes their plan: queue order, a blocker, a deploy, a change to the session guide offered by another session.

## Why it stops

- `make ready` stops on a missing attribution file, a branch not named `agent/<agent>/<topic>`, a gate that fails, or a conflict with main (run `make sync-main`). Fix what it names and run it again.
- `subagent_guard` blocks a subagent's git and gh writes other than `make ready`, and `make land` and `make triage`: those are the coordinator's.
- `make land` refuses a closed or conflicting PR, a red main, or a PR whose check failed.

## Finish

End with what is done (PR, agent, model), then "nothing left in progress" or what is left and why, then loose ends grouped as waiting on the owner, parked, and outside our control. Drop anything `wiki/not-pending.md` lists ([`whats-left`](../whats-left/SKILL.md)). Remove your claims in the last commit (`orient.py unclaim`).

## Sources

`tools/agent/ready.py`, `tools/agent/land.py`, `tools/agent/land_queue.py`, `tools/agent/sync_main.py`, `tools/agent/triage.py`, `tools/agent/orient.py`, `.claude/hooks/subagent_guard.py`, `.claude/hooks/main_guard.py`.
