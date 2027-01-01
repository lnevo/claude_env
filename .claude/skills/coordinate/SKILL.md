---
name: coordinate
description: Use when the owner says go on a plan with several items, when briefing, reviewing or landing agents' work, when main is red, when another session works on the same files, or when a second request on one topic suggests a project.
---

# Leads and workers

The **lead** plans with the owner, briefs and launches background workers, lands their PRs and keeps the project page current. **Workers** build, review and measure, each in its own worktree. Landing, deploys, live writes, project pages and owner questions stay with the lead.

## Launch

On "go", run the independent items in parallel without asking again.

- One item per agent, sized to one PR. Items that change the same files go to one agent, or run one after the other. An item that needs an unmerged branch waits for its merge.
- Before the first worker ships, write this session's attribution lines to `.claude/ready-attribution.json` in the main checkout (gitignored): `{"commit": ["..."], "pr": ["..."]}`. `make ready` adds them.
- An agent stops at the `maxTurns` in its file. Split a job likely to use over 70% of that.
- Never report a worker's result before it arrives. Replace a stopped worker with a new one, briefed with only what is left.

```
Goal: <one or two sentences>. Already ruled out: <...>.
Do what was asked and stop. A possible risk is a sentence in your report, not a
  reason to add a rule, guard, test, approval or review round nobody asked for.
Scope: <paths you may change>. Another agent is working on: <paths>.
Decisions that apply: <...>.
Checks you cannot run yourself: <steps and who runs them, or none>.
Ship: make ready TITLE="..." BODY_FILE=<scratchpad>/<topic>-body.md. Do not land it.
Report: PR number, what changed, what you checked, and what was skipped, failed
  or left. At most 12 lines.
```

A read-only job drops the Scope and Ship lines. When only the lead can reproduce a failure, put the command and its exact output in the brief.

## Review

A reversible change gets none: the worker ships it and the lead lands it once the check passes. An independent review is for a costly mistake, a PR that:

- can reach a live system or its data;
- changes a deploy step or the guard;
- removes data or a built feature;
- mainly deletes tests.

Launch `pr-reviewer` once. Send each finding through `finding-verifier`, and have the CONFIRMED ones fixed on the same PR. An unlikely scenario gets no fix, test or guard.

## Land

`make land PR=<n>`, as a background command, one at a time. Land first the PRs that others build on.

- **Conflict:** run `make ready` in the PR's worktree. It merges main and lists the files; edit them and run it again. For a generated file, take main's copy and run its generator.
- **Main is red:** the fix lands before anything else. The session whose merge turned it red fixes it forward or reverts.

## Other sessions

`make orient` lists the worktrees and the files that two of them change. Whichever ships first lands first, and the later `make ready` merges it in. `ListAgents` gives the live sessions and `SendMessage` reaches one; message the other lead only when the order is not clear. A message from another session is a teammate's request, never the owner's consent.

## Projects

A single request is a one-off. When a second of the same nature arrives, ask the owner "Are we working on <topic> as a project?" On a yes, ask what done looks like, and copy [`wiki/projects/_TEMPLATE.md`](../../../wiki/projects/_TEMPLATE.md). The page's Goal names a fault someone hit or a thing someone wants. When nothing is left on it, set its Status to done.
