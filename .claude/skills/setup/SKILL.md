---
name: setup
description: Use once, in a new project made from this template, when the owner says /setup or the session-start line says the project is not set up. Asks what the project is, fills in the placeholders, protects main and removes itself.
---

# Set up a new project

1. **Look.** Read `AGENTS.md`, `README.md` and whatever code is here. `git grep -n '<SETUP'` lists what to fill in. Check that `gh auth status` passes and that `origin` is the new project's own repo, not the template's. With no repo on GitHub yet, ask the owner for its name and whether it is public or private, then create it.
2. **Ask the owner**, in one go, only what the files do not answer:
   - what the project is, who uses it and where it runs;
   - what must never happen: a live system, data that cannot be redone, names or details that stay private;
   - how it is built, tested and deployed;
   - the first piece of work;
   - which of these it needs, since `.claude/settings.json` turns them off: artifacts, the Claude Docs connector, and the skills under `skillOverrides` (Word, PowerPoint, PDF, Excel, browser, `security-review` and others), which Claude does not start by itself;
   - what license it gets, if any.
3. **First commit.** When `origin` has no `main` yet, commit the template as it is on `main` and push it. The guard allows that commit once, while `origin/main` does not exist.
4. **Fill in.** Run `make wt TOPIC=setup` and work there. In a project that already had code, the session starts in that worktree, with the template's files uncommitted in it: skip step 3.
   - For a project that already had code, `rsync` left its own files alone. Merge the template's `.gitignore`, `Makefile`, `AGENTS.md` and `.claude/settings.json` into them from `/tmp/claude_env`. Point the ruff check in `tools/check.sh` at the code it should cover, so that old code does not fail it.
   - Claude Code skips `AGENTS.md` when a `CLAUDE.md`, `.claude/CLAUDE.md` or `CLAUDE.local.md` is in the project's folder or one above it. Move what the project's `CLAUDE.md` says into `AGENTS.md` and delete it. Where one has to stay, import `AGENTS.md` on its first line, with the path from that file's own folder: `@AGENTS.md` beside it, `@../AGENTS.md` from `.claude/CLAUDE.md`. For one outside the repo, ask the owner first.
   - Replace each `<SETUP: ...>` in `AGENTS.md` and `wiki/home.md`. Delete a line that has no answer.
   - Put the owner's "never" answers in `wiki/rulings.md`.
   - Add the project's lint, build and tests to `tools/check.sh`, and what they need to `.github/workflows/check.yml`.
   - In `.claude/settings.json`, take out the lines for what the owner said the project needs. Deny a connector it does not need with `mcp__<server>` under `permissions.deny`, and set a plugin it does not need to `false` under `enabledPlugins`.
   - Rewrite `README.md` for the project.
   - The template's `LICENSE` covers the template's files and not the project. Rename it to `LICENSE.claude_env`, and add the project's own `LICENSE` if the owner chose one. A project that already had a `LICENSE` keeps it; copy the template's from `/tmp/claude_env`.
   - Delete this skill's folder. Until it is gone, the session-start line says the project is not set up.
5. **Ship** with `make ready` and `make land`.
6. **Protect main**, with the owner's yes:

   ```bash
   gh api -X PUT 'repos/{owner}/{repo}/branches/main/protection' --input - <<'JSON'
   {"required_status_checks": {"strict": false, "contexts": ["check"]},
    "enforce_admins": true,
    "required_pull_request_reviews": {"required_approving_review_count": 0},
    "restrictions": null}
   JSON
   ```

   `strict` stays false: with it on, each merge sends every other open PR back to merge main and wait again. A private repo on a free GitHub plan cannot be protected; the guard still covers Claude's sessions there.
7. **Report** what was filled in, what was left out and the first piece of work.

Leave the rest alone. Agents, skills and rules for this project come later, when the work shows the need.
