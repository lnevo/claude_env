# claude_env

A starting repo for projects built with Claude Code: working instructions, one guard, a worktree-to-PR workflow, a few agents and skills, and a small wiki. It has no project content of its own.

## Start a project

You need Claude Code 2.1.277 or newer, which reads `AGENTS.md`, and `git`, `make`, Python 3.9 or newer, and the [GitHub CLI](https://cli.github.com) signed in. `ruff` is optional on your machine; GitHub's check installs it.

```bash
gh repo create my-project --template lnevo/claude_env --private --clone
cd my-project
claude
```

"Use this template" on GitHub does the same as the first line; clone the repo it makes. Pass `--public` instead for a public project.

Then type `/setup`. Claude asks what the project is, fills in the placeholders, protects `main` and removes the setup skill.

For a project that already has code on GitHub, put the template in a worktree of that project. `rsync` skips files the project already has, and `/setup` merges those, a `CLAUDE.md` included.

```bash
git clone --depth 1 https://github.com/lnevo/claude_env.git /tmp/claude_env
cd my-project
git fetch origin
git worktree add --no-track -b agent/setup .claude/worktrees/setup origin/main
rsync -a --ignore-existing --exclude .git /tmp/claude_env/ .claude/worktrees/setup/
cd .claude/worktrees/setup
claude
```

## How work goes

1. You talk to one session, the lead. It plans, launches background workers and lands their work.
2. `make wt TOPIC=<topic>` gives each task its own worktree. The main checkout stays on `main`.
3. `make ready` commits, merges main in, runs the checks, pushes and opens the pull request.
4. `make land PR=<n>` waits for the check, merges, removes the worktree and watches main's run.

## What is in it

| Part | Where |
|------|-------|
| The instructions every session loads | [`AGENTS.md`](AGENTS.md) |
| The guard: pushes to main, force-pushes, admin merges, work in the main checkout, killing by name | [`.claude/hooks/guard.py`](.claude/hooks/guard.py) |
| Agents: `builder`, `pr-reviewer`, `finding-verifier`, `advisor`, `repo-auditor`, `voice-reviewer` | [`.claude/agents/`](.claude/agents/) |
| Skills: `setup`, `done`, `coordinate`, `handoff`, `whats-left` | [`.claude/skills/`](.claude/skills/) |
| Hooks, denied tools, and the seldom-used skills and connectors kept out of the starting context | [`.claude/settings.json`](.claude/settings.json) |
| The `make` commands | [`tools/ship.py`](tools/ship.py) |
| The checks, the same locally and on GitHub | [`tools/check.sh`](tools/check.sh) |
| Open work, projects, decisions, rulings, writing rules | [`wiki/home.md`](wiki/home.md) |
| The lessons behind the design | [`wiki/why.md`](wiki/why.md) |

The November 2026 version, with its merge queue, ratchets, budgets and status portal, is at the tag `v1`.

## License

[MIT](LICENSE).
