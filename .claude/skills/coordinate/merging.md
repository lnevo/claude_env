# Merging PRs: the mechanics

The one home for the merge rules, linked from the `coordinate` skill. Not a skill. Other docs mention `make land` in one line and link here.

## The land queue

The coordinator merges with `make land PR=N` (`tools/agent/land.py`), never with `--admin`. It takes a numbered ticket in the queue folder (`tools/agent/land_queue.py`), starts a background job and returns at once with the ticket and its log. Exit 0 means queued, not merged.

The job, in order:

1. The PR is open, based on main, with no conflict.
2. Main is not red.
3. The required `check` passes on the PR's head. While the ticket waits, the PR is read again each poll: closed or conflicting stops; a new head re-targets the ticket, which keeps its place and waits for the new head's check. So push a fix to a queued PR without requeuing it.
4. At the head of the queue, one merge at a time: `gh pr merge N --merge --match-head-commit <head>`. A draft is marked ready only once its check passed.
5. Main's push run for the merge commit is found by its full SHA and watched to the end.

`make land-status` lists the tickets and the last log lines. `make land-wait PR=N` waits and exits with the job's code: 0 merged and main green, 1 refused (nothing merged), 4 merged and main red, 5 merged but main's run not watched. `WATCH=1` runs in the foreground with the same codes. `SQUASH=1` squashes a PR whose history later commits rewrote.

Alone, with no live ticket, `gh pr merge N --merge --auto` is allowed once a PR's reviews are done.

## When main goes back in

A PR does not merge `origin/main` in just because main moved. It does so only when GitHub shows a conflict, or when its last `check` run is older than the latest change on main to a file the PR touches. Use `make sync-main` (a local merge, never a rebase; force-push is blocked), so the merge drivers in `.gitattributes` run. Regenerate what the branch owns, ship with `make ready`, and tell the coordinator why.

## Main red

While main's push run of `check` is red (failure, cancelled or timed out), the queue holder gives no "go" and nothing deploys. The PR that broke it fixes forward, or one PR reverts it.

## Baselines

Lanes do not lower ratchet baselines: a count that falls passes with a note. At the end of a wave the queue holder runs each ratchet with `--update` in one PR. A lane still adds a row for a new or moved file, by name.

## No failed PRs

A failed or stale PR costs a fix, a push and another CI run, and holds up every PR behind it. So a branch runs what CI runs, on the code as it will merge, before the PR opens. `make ready` (`tools/agent/ready.py`) does these in order and stops at the first failure:

1. Stage the named files and commit them with the attribution lines.
2. `git fetch`, then merge `origin/main` only when main changed a file the branch touches.
3. Regenerate the docs index when `docs/` changed. The ratchets without `--update`, then `make static`.
4. Push the branch to its own name.
5. The gate. With `REMOTE=1` and a `remote` target, the full `./tools/check.sh` runs there and must end `ALL PASSED`; the PR opens ready. Otherwise GitHub's `check` is the gate: the PR opens as a draft, and `make land` marks it ready once the check passes.

The owner's decisions on these gates are in [`pr-gates.md`](pr-gates.md).
