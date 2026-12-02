# Brief reference for lane agents

Read by an agent whose brief points here, and by the coordinator writing a brief. Not a skill.

## Quality (code only)

1. Clear domain errors, not raw exceptions.
2. No silent fallbacks (guessing, defaulting, skipping).
3. Invariant checks after mutations.
4. Inputs validated up front.
5. No duplicated helpers or per-call rebuilds.

Test the error paths. Check your whole diff against these five and the `AGENTS.md` "Scripts" habits before reporting. Reviews here keep finding: paths (symlinks, cwd-relative names, `../` and `./` segments), git or subprocess failures shown as tracebacks, graph walks (cycles, order), Markdown parsing (code fences, wrapped lines, comments), links copied into another file without rewriting, and checks that compare more than they claim. Add a finding that recurs across PRs to this list.

Refactors keep every output byte-identical to main; compare them. Name any behaviour change in the PR text, even one on malformed input only.

## Checks

Single tests while iterating. `make static` (about 20 s) before `make ready`, which runs the gates ([`merging.md`](merging.md), "No failed PRs"). One full `./tools/check.sh` per PR at most, a second only to confirm a fix. Save the whole output of every long run to a file and grep it for failures; never keep only the tail, because a cut log costs a full rerun. Take timings from logs, not re-runs. Stop your own background jobs by PID, never `pkill -f` a shared script name.

## Run budget

A subagent stops at its turn limit, `maxTurns` in its `.claude/agents/*.md` frontmatter (30 for verifiers, 40 for audits, 80 for builders). `tools/agent/friction.py` counts the agents stopped at their limit. Each brief estimates the lane's tool calls. A lane expected past about 70% of its agent's limit is split in two. The lane runs `make ready` at the end of each stage, so a stop loses one stage at most, and reports at about 90% of its limit with what is left.

A lane that runs a long build and also reviews its PR is two lanes: one builds and stops at `make ready`, then a lander runs the remaining checks and the review (`handoff-notes.md`, "Review"). The brief states each lane's estimate.

**Checks the lane cannot reach.** A brief names every step its own `make ready` depends on and either lets the lane run it or names who runs it first: for example, a generated file a check compares against, when the brief rules out the build that makes it.

## Review (code only)

After `make ready` opens the PR, run `/code-review medium` on it (`high` for the paths `/done` names). Send each finding through `finding-verifier`, fix what it confirms with a test each, and ship every fix in one more `make ready` run, since every push restarts the check. Report them as counts: N findings, M confirmed, fixed: what and where.

## Traps

Each cost a lane a rerun. Add a new one when it does.

- A dataclass in a module loaded by path without registering it in `sys.modules` fails: use a NamedTuple or TypedDict, or register the module.
- When code changes from SystemExit to a named error, every test that asserts SystemExit changes too (grep every test folder).
- A new worktree may need `git submodule update --init`; an isolation worktree gets no submodules.
- A test that reads a private, local-only file must skip, not fail, when the file is missing. Run it once with the path pointed at nothing.
- After `/code-review`, check `git branch --show-current` before shipping; it can leave a detached HEAD.

## Brief template

Write the attribution file first ([`handoff-notes.md`](handoff-notes.md), "Ship").

```
Repo: <path>. Read AGENTS.md first and follow it.
Worktree: your isolation worktree; its branch becomes agent/claude/<topic>
  when make ready gets BRANCH=agent/claude/<topic>.
Claim: <page in wiki/projects/, or none>. First, in your worktree:
  python3 tools/agent/orient.py claim <page>; in your last commit, orient.py unclaim <page>.
Goal: <one or two sentences>. Already ruled out: <...>.
Run budget: about <N> tool calls of this agent's <maxTurns>-turn limit (split the lane
  if N passes 70% of it). make ready after each stage; at about 90% of the limit, stop
  at a clean point and report what is left.
Scope: <paths you may change>. Do not touch: <paths other lanes own, with the reason>.
Checks this lane's make ready needs that it may not run itself: <steps, or none>
  (<who runs them, and when>).
Bar: every changed code file at or above <the AGENTS.md bar, e.g. B>.
Scratch: put your files (PR body, logs) only in <scratchpad>/<topic>/.
Code only: read .claude/skills/coordinate/brief-reference.md and check your whole
  diff against it before reporting.
Gates and close: finish with, in your worktree,
  make ready FILES="<files, by name>" MSG="<conventional message>" TITLE="<PR title>"
    BODY_FILE=<scratchpad>/<topic>/body.md BRANCH=agent/claude/<topic>
  If it stops, fix what it names and run it again. Do NOT merge.
Review fixes: ship them all in ONE make ready run.
Shell: write paths out; set variables at a line's start or after `;` (not `&&`, not
  `$(...)`), so the subagent guard can resolve them.
Progress (required): append one line per milestone, blocker or failed check to
  <scratchpad>/progress/<topic>.log, format "HH:MM <topic> step done/total ETA note"
  (time from date +%H:%M). Interval: <start and end only | every 3 min | every 5 min>;
  with no milestone, write "still on step X, why, new ETA". Log before and after a
  long command with its expected duration.
Report: send it with SendMessage to <session name> as well as returning it.
  PR number, full head SHA, files changed, checks and where they ran, the log path,
  what was skipped, failed, left or not checked. At most 12 lines; review findings
  as counts ("N findings, M confirmed, fixed: ..."), never their text; long output
  goes in a file named in the report.
```
