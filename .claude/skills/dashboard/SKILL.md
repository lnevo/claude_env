---
name: dashboard
description: Use when coordinating more than one lane, agent or session, when the owner asks for status or an ETA, when a lane, PR or deploy changes state, before a /clear, or when a wave starts or ends.
---

# Wave dashboard

The owner follows a wave on one page, not in the chat. Whoever coordinates more than one lane publishes it at the start without being asked, and keeps every row true. Why: the owner kept asking for status.

Beside this file: [`index.html`](index.html), the page template (header, tiles, timeline, updates feed, lanes table, a Refresh button; opens in dark mode).

## Before you run it

- The page reads two datasets, `lanes` and `events`, which only `ArtifactData` writes. A writer without `ArtifactData` (a lane agent) sends its changes to the coordinator, who writes the row.
- Take every time from `date +%H:%M` on this machine, never from an agent's report, because agents' clocks drift.

## Set up (once per wave)

1. `Artifact` action `quickstart`, intent `other`. When the result says to start from the Dashboard type, publish with its `type_url` and a title.
2. One `ArtifactData` batch:
   - `dash/meta` with `{title}` (`Wave 3 Dashboard`);
   - datasets `lanes` and `events`, each with `source: {kind: "store", path: "data/<wave>/<name>"}`;
   - `files/index.html`, `{text}` from [`index.html`](index.html) with the header filled in: project name, wave, `data-wave-start` time and date, coordinator, wave page link.
3. Put the link on the wave's `wiki/projects/` page under `Coordinator:` as `Dashboard: <link>`, and give it to the owner once.

## Rows

One `lanes` doc per item the owner would ask about:

- every lane, id `L<n>`; a lane split in two keeps one row and lists both PRs;
- every PR another session sends to the queue, id `x<pr>` (the timeline's "Other sessions" filter), added when the session first tells you its plan;
- anything else with an ETA the owner waits on.

Fields: `lane` (the name shown), `short` (optional timeline label), `scope`, `status` (queued, running, remote, review, ci, merged, done, blocked or failed), `stage` (one line on now: head commit, check result, what it ships), `pr`, `eta` and `updated` (`HH:MM`), `order` (sort key). A queued or blocked row names what it waits on right now.

One `events` doc (`at` as `HH:MM`, `text`) per merge (with its merge commit), deploy, owner ruling, blocker and the end of the wave. Every write to an existing doc pins its current version; after a version mismatch, `list` the collection and retry with the version it shows.

## When to update

- The same turn a lane or PR starts, passes or fails its gates, opens a PR, is ready, merges, deploys, changes its ETA or is blocked.
- Before telling the owner anything, check each open row against GitHub (`gh pr view N --json state,mergeCommit,headRefOid`), because rows went stale when another session merged.
- Recheck every waiting row when a slot frees, a PR merges or a session starts or stops, and launch what the freed slot allows.
- Asked for status or an ETA, reply with the link and one line on the lanes running or blocked.

## Before a /clear and at the end

- Before a /clear, write the hand-off file (`coordinate` skill, [`handoff-notes.md`](../coordinate/handoff-notes.md), "Hand-over") with the dashboard link. The steward that takes over keeps the rows.
- At the end, write the final events, set each row to merged or done (or move it to a later wave with the reason), and set the wave page to `Status: done`.

## Later options

Report cards (scored categories with a master page that shows every card and every wave dashboard) and a sampler that charts machine load and session counts are not part of the template. Add them when the owner wants to track scores over time.

## Sources

`ArtifactData` (the dataset writes), [`index.html`](index.html), `wiki/projects/_TEMPLATE.md`.
