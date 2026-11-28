# PR gates: the owner's decisions

The owner's decisions on the gates in [`merging.md`](merging.md), "No failed PRs". Add each new ruling here with its date.

- **Docs-only.** A PR is docs-only when every changed file is Markdown under `wiki/`, `docs/`, `.claude/skills/` or `.claude/agents/`, or `AGENTS.md`. `tools/ci/changed_kind.py` is the one rule, for `tools/check.sh` and CI alike. A docs-only PR runs only the quick docs checks and skips the full run. It still passes `make static` and the required CI.
- **The full run.** Anything else runs the full `./tools/check.sh` once per PR: through `make ready REMOTE=1` on a second machine when the project has one, else as GitHub's required check. A second run only confirms a fix.
- **Fewer PRs.** One branch per lane, and small related lanes batched into one PR, not a PR per step.
- **Process budget.** `tools/audit/check_process_budget.py` caps total skill words and process-code lines; a new skill, hook, agent, check step or ADR retires one. A PR that adds one without retiring one fails.
