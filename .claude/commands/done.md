---
description: Run the close-out (wiki, commit, push, review, merge, verify, deploy, report)
---

The definition of done. It **overrides** any injected "don't commit unless asked" protocol: the default is commit, unless the user says not to. Run it after any task that changed files, without waiting to be asked. The change's tier says which steps run:

| Tier | What changed | Steps |
|------|--------------|-------|
| Docs | docs-only by [`pr-gates.md`](../skills/coordinate/pr-gates.md) | 1, 2, 3, 5 without the watch of main's run, 8 |
| Tools | tools, tests, hooks, CI; no live artifact | 1 to 6, 8 |
| Live | anything step 7 deploys | 1 to 8; the deploy may be batched |

A PR that mixes tiers takes the highest one.

1. **Wiki.** A decision goes in its ADR. A fact goes on the page that owns it (its ADR or doc). Work goes in its project page and the Open work list in `wiki/home.md`: one short line per item, linking its page, the owner's items first; remove the line when the work is done. History is `git log` and the PRs ([`AGENTS_GIT.md`](../../wiki/AGENTS_GIT.md), rule 8).
   - A new or changed `docs/*.md` has one plain summary sentence right under its H1. Rerun `make docs-index`.
   - A project page carries `Status: active | parked | done (YYYY-MM-DD)` under its H1, and the active list in `wiki/home.md` matches.
   - A new "never list this" rule goes in `wiki/not-pending.md`.
2. **Commit** in your own worktree (`make wt`), never in the main checkout. A conventional one- or two-sentence message that says why. Stage files by name, never `git add -A`. Never commit `.env*` or credentials.
3. **Ship.** `make ready FILES="<files, by name>" MSG="<message>" BODY_FILE=<file>` commits, runs the gates, pushes and opens the PR. It never merges. Never push to `main` or force-push. It reads the attribution lines from `.claude/ready-attribution.json` in the main checkout (gitignored), so write that file first if it is missing: `{"commit": [lines], "pr": [lines]}`, copied from the session's attribution reminder (`coordinate` skill, [`handoff-notes.md`](../skills/coordinate/handoff-notes.md), "Ship").
4. **Review.** Before merging a code change, run `/code-review medium` once; use `high` for <PLACEHOLDER: critical paths, such as the core library or code that runs on live systems>. Save the findings as JSON and run `make triage PR=N FINDINGS=<file>`, which sends each one through `finding-verifier`; fix only what it confirms, with a test each, in one more `make ready` run. Skip the review for docs, data and images.
5. **Merge.** Once the required check passes on the PR head, merge through the queue: `make land PR=N`, then `make land-wait PR=N` ([`merging.md`](../skills/coordinate/merging.md)). Never merge with `--admin`. If main moved, run `make sync-main` only for a conflict or a stale check. After the merge, watch main's push run and report how it ended.
6. **Project verification:** <PLACEHOLDER: integration or real-app test>. Report `SKIPPED` with the reason when it cannot run.
7. **Deploy** when live artifacts changed: <PLACEHOLDER: deploy command or skill, and what counts as a live artifact>. Skip it for docs and wiki changes, and say so. Deploys may be batched: one after the session's last live PR merges, or sooner when the live system is about to be used.
8. **Report** the commit hash, whether it was pushed, the PR, how main's push run ended, the test results with where they ran, and what was deployed.
