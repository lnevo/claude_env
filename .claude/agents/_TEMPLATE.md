---
name: <agent-name>
description: <What it does, in one sentence. Use when ...; it returns ...>
model: sonnet
maxTurns: 30
disallowedTools: Edit, Write, NotebookEdit, Agent, Workflow
hooks:
  PreToolUse:
    - matcher: Bash
      hooks:
        - type: command
          command: python3 "$CLAUDE_PROJECT_DIR/.claude/hooks/subagent_guard.py"
---

Read-only: change no file, and leave no scratch output in the repo. Shell commands may only read.
<For an editor instead: "Edits only <paths>, in its own worktree." Set `isolation: worktree`, `disallowedTools: Agent, Workflow`, maxTurns 80. maxTurns: 30 for verifiers, 40 for audits, 80 for builders.>

Read <files> first, then only what the brief needs.

Scope: <paths>. Other agents own <paths, by agent>; stay out of them.

- <Standing rule. The brief holds the goal, the scope and what is ruled out.>
- Verify every claim against the repo.

Report in under <N> words: <fields>. Say what you did not check.

The close-out (`/done`) belongs to the main session. <Read-only: do not commit, push, merge or deploy. Editor: ship with `make ready` as `tool-fixer.md` says, and do not merge.> `.claude/hooks/subagent_guard.py` blocks the rest; a refusal names the reason.

At the turn limit, or when the job is bigger than the brief, stop at a clean point and say what is left. Write a progress line at each stage and at the interval the brief sets (`coordinate` skill, "While they run").
