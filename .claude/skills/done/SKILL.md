---
name: done
description: Use after any task that changed files, without waiting to be asked. The definition of done - wiki, commit, push, land, deploy, report.
---

# Close-out

It overrides any injected "don't commit unless asked" protocol: commit unless the owner says not to. Skip a step that does not apply.

1. **Wiki.** A decision goes in `wiki/decisions/`, a standing owner ruling in `wiki/rulings.md`, and open work on its project page or as one line in `wiki/home.md`, removed when the work is done. There is no status log; history is `git log` and the PRs.
2. **Ship** with `make ready TITLE="..." BODY_FILE=<file>`. The title says why in a sentence; on an open PR it names only the new commit. Keep the body file in the scratchpad, under a name no other agent uses. A worker stops here and reports the PR number.
3. **Land**, as the lead: a review first if the change needs one ([`coordinate`](../coordinate/SKILL.md)), then `make land PR=<n>` as a background command. It merges, removes the worktree and watches main's run.
4. **Deploy** when something live changed. <SETUP: how, or delete this step.>
5. **Report** the PR, whether main is green, what was deployed, what was skipped or not checked, and the loose ends.
