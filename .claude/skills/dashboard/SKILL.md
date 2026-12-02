---
name: dashboard
description: Use when coordinating more than one lane, agent or session, when the owner asks for status or an ETA, when a lane's ETA or blocker changes, or when the status portal needs setting up or looks wrong.
---

# The status portal

The owner follows the work on Home, Projects and one page per project. They build themselves from logs, so the coordinator types only what no tool knows. Why: hand-kept dashboards cost the coordinator too much.

## What a coordinator does

1. **Name each lane once, when its worktree starts:** `make wt TOPIC=<topic> PROJECT=<wiki/projects page, no .md> LANE=<id>`. That event ties the branch, and so its PRs, merges and remote runs, to the lane. A lane split in two is two worktrees with one `LANE`.
2. **Type only an ETA, a blocker or a ruling:** `make note PROJECT=<page> LANE=<id> ETA=23:40 TEXT="remote run started"` · `make note PROJECT=<page> LANE=<id> BLOCKED="waits on owner: colour" TEXT="blocked"` · `make note PROJECT=<page> TEXT="Owner: keep the old layout"`. A lane leaves `blocked` with its next lane event. `ETA=HH:MM` is the first such time from an hour before the note on (23:50 noted at 00:05 is 15 minutes late, not tomorrow); `ETA="Thu 14:00"` the first such Thursday by the same rule; `LANE` needs `PROJECT`; `ETA="2026-12-05 08:15"` that day. The timeline cuts out gaps over 90 minutes with no lane and labels each break.
3. **Start and end a project** by the page's `Status: active` / `Status: done`, or, with no `Status:` line, `python3 tools/agent/events.py project "Wave 3 started" project=<page> status=running`.
4. A step with no worktree, or a lane made without `PROJECT`: `python3 tools/agent/events.py lane "Review green" project=<page> lane=<id> status=review [branch=<branch>]`. Statuses: queued, running, remote, review, ci, merged, done, blocked, failed.
5. Asked for status or an ETA: build fresh (`python3 tools/status/build.py <scratchpad>/st --no-sample --no-publish`), read `data/work.json`, and reply with the link and one line on the lanes running or blocked.

The rest logs itself: `make wt`, `make land` (merge or land), `make ready REMOTE=1` (remote), the build (a load sample). Claims come from the pages' `Claimed:` lines, hook blocks from `.claude/hooks/block_log.py`'s log, PRs and main's `check` runs from GitHub for the repo `origin` names.

## The event log

`tools/agent/events.py` writes `~/.cache/<repo>/events/YYYY-MM-DD.jsonl`, one JSON line per event (`CLAUDE_EVENTS_DIR` names another folder; tests use a temp one). A project's deploy script logs its end as a `deploy` event; the docstring has the line. Never edit log lines by hand; fix the tool that wrote a wrong one.

## Build, serve, publish

- `make portal` builds into `~/.cache/<repo>/status-site/` (or `OUT=`); `make portal-serve` serves it on 127.0.0.1 only (`PORT=`, default 8765).
- The data code runs from origin/main, extracted to `~/.cache/<repo>/status-code/<sha>`, so pages and data share a commit and cron's checkout need not be pulled. A failure falls back to the checkout's code and says so.
- **Publishing is optional:** `CLAUDE_PORTAL_PUBLISH` holds a bash command run after a good build with `$PORTAL_OUT` set, under its own lock. Unset, the build stays local and says so once.
- Cron: `* * * * * cd /path/to/repo && CLAUDE_PORTAL_PUBLISH='rsync -a --delete "$PORTAL_OUT"/ host:status/' make portal >> /tmp/portal.log 2>&1`.
- Cron cannot open the macOS keychain, so `gh` needs its file login: the owner runs `gh auth token | gh auth login --with-token --insecure-storage`. Without it the pages say GitHub was not read.
- **A public host:** the pages show branches, PR titles, rulings and load. Put them behind a login and `noindex` first, and make the publish command refuse when the target asks for none.
- Change a page in `tools/status/site/`; preview with `--from-checkout --no-sample` into the scratchpad, then `--serve`.

## When a page is wrong or stale

- "Old data": the machine sleeps or the cron line stopped; check `crontab -l` and its log.
- A lane missing: add it (step 4). A wrong state: find the event in the day's file and fix the tool that wrote it.
