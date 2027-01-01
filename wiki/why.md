# Why the process is this small

This template comes from a project that ran up to 27 agents at once. Its process grew to 44,400 lines of code and 62,000 of tests, and was then cut back. These are the lessons the template keeps.

| What happened | What is here now |
|---------------|------------------|
| The guards refused 332 calls in a week, about 300 of them by process guards, and agents spent their time working around them | One guard file with six rules, for mistakes that cost other sessions their work |
| Reviews of a guard listed ways past it, and each became code | The guard catches honest mistakes, and branch protection holds main |
| Each risk turned into a rule, test or review round | A risk is a sentence in the report; a new rule needs a repeat and the owner's yes |
| Every code PR got an independent review | Only a costly mistake gets one |
| Findings were fixed before anyone checked them | `finding-verifier` checks each one first |
| Scores and budgets for the process itself took work of their own, and hid a fix for a week | None |
| A merge queue, land locks and up-to-date branches made PRs wait on each other | GitHub orders the merges, and `make land` watches main afterwards |
| Two sessions in one checkout committed to each other's branches | One worktree per task, and the main checkout is read-only |
| Relay sessions stood between the owner and the work | The session the owner talks to leads, and background workers build |
| Status logs and hand-off files went stale | State is read from git and GitHub; a page holds only what a person knows |
| Instructions grew until they were skimmed | A short `AGENTS.md`, and skills that load when used |

Add to the process when the work shows the need: an agent when a kind of job recurs, a skill when steps get explained twice, a folder's own `AGENTS.md` when its rules apply nowhere else.
