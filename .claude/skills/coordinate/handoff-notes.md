# Hand-off notes: lanes, models, shipping and review

Detail for the `coordinate` skill. Not a skill.

## Split

- An item on a project page another branch has claimed (`make orient`), or in files a worktree in progress changes, waits or goes to that agent.
- Up to 5 agents, launched in one message, one item each. Items that edit the same files go to one agent, or run one after another.
- `isolation: "worktree"` branches from main, so an item that needs an unmerged branch waits for that merge.
- Each branch regenerates its own generated files. On a conflict in one, take main's copy and rerun the generator; never merge a generated file by hand.
- Check the machine's load (`uptime`) first. Heavy jobs (the full check, builds) run one or two at a time, because parallel ones can more than double each one's time.

## Model

Agents in `.claude/agents/` carry their own model. For others: `haiku` for read-only sweeps; `sonnet` for bounded edits, regenerations, review and verification; `opus`, passed explicitly, for logic, data models, refactors and tool code. Unnamed subagents default to Sonnet (`CLAUDE_CODE_SUBAGENT_MODEL` in `.claude/settings.json`). Effort per job: orchestration opus/medium; data-model refactors opus/high; bounded refactors opus/medium; small test or doc fixes sonnet/low; verification low.

## Ship

Before any lane runs `make ready`, the coordinator writes the attribution lines to `.claude/ready-attribution.json` in the main checkout. The file is gitignored. Copy the lines from the session's attribution reminder:

```json
{"commit": ["Co-Authored-By: <model> <noreply@anthropic.com>", "Claude-Session: <session url>"],
 "pr": ["<generated-with line>", "", "<session url>"]}
```

`$READY_ATTRIBUTION` may name another file. When `CLAUDE_CODE_BRIDGE_SESSION_ID` holds a session id, `make ready` puts it in place of every `session_<id>` in the lines, so a file left from another session still gives this session's trailer. Each run prints the session it used.

Every editing agent ships with `make ready`. `subagent_guard.py` lets it through and blocks every other git and gh write. A subagent pushes review fixes to its own open PR the same way: `BODY_FILE` then replaces the PR's description, and `MSG_FILE` takes a commit message of more than one line. A subagent cannot `git commit`, and its worktree goes when it ends with no commit, so `make ready` is its only checkpoint. A lane whose PR conflicts with main runs `make sync-main`, edits the files it lists, runs `make sync-main CONTINUE=1` (`ABORT=1` gives up), and pushes with `make ready`.

## While they run

Watch the progress folder with a Monitor that polls every `*.log` in it, tracks each file's line count and prefixes each new line with the file's topic. `tail -F *.log` misses files created after it starts. Watch the land queue's `events.log` (`make land-status` names the folder) the same way; each land job logs its end there.

A background agent's end-of-run text can be lost after its first hand-back, so the brief tells it to send its report with `SendMessage` too.

## Review

1. A code PR is reviewed once, by its own agent (`brief-reference.md`, "Review"). The main session checks only that each confirmed finding was fixed, and runs `/code-review low` only when the fixes went beyond the finding's own lines. If a forked `/code-review` returns nothing, review by hand and say so.
2. Verify findings with `make triage`: save them as a JSON list of `{file, line, summary, failure_scenario, severity}`, run `make triage PR=N FINDINGS=<file>`, and send only the `fix-brief.md` it prints to the lane. It runs one read-only `finding-verifier` per finding, at most 3 at once by default, within the session guide in `AGENTS.md`.
3. The lane fixes what is CONFIRMED and checks each PLAUSIBLE one against the code. A WRONG finding is never fixed. A "not verified" one is rerun or checked by hand. Performance and style wait unless trivial.
4. **Lander.** When a PR's own agent is done or gone, hand its review to one lander, so the findings, verdicts and CI logs never reach the coordinator's context. The lander is a `general-purpose` agent without worktree isolation (an agent type that always gets its own worktree cannot reach the PR's worktree), working in that worktree through `git -C` or absolute paths. It reviews and verifies as a lane does (`brief-reference.md`, "Review"; `make triage` stays the coordinator's, which the subagent guard enforces), fixes what is confirmed, pushes with `make ready`, waits for `check` on the head, fixes failures that are its PR's own, and merges main in only by the rule in [`merging.md`](merging.md). It stops and reports instead of fixing when a fix would change what the owner ruled. It never merges: its report is one line, `ready #N <head>` with "N findings, M confirmed, fixed: ...", or at most five lines on what blocked it, and the coordinator runs `make land PR=N`. A lander and its verifier are two sessions; run more than one lander at once only while the load allows (`AGENTS.md`, "Subagents").

## Merge order

Queue PRs that others build on first. Batch small related lanes into one PR, because each merge costs a CI cycle and a push run on main. Deploy once after the last merge.

## Hand-over

Before the owner clears the coordinating session, or when it leaves, write the queue to a hand-off file: the order, each PR's state and full head SHA, who owns which files, what waits on the owner, the portal link. Message every session the new coordinator's name and move the `Coordinator:` line. A background steward can take the deploys, the `make note` lines and the final report from that file. The new coordinator confirms with each session that it now gives the "go" before it gives one.

A coordinator delegates chores (merges of main, baseline sweeps, CI waits, merges) to background agents, and keeps decisions, review triage and deploys.
