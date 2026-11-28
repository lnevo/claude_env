---
name: whats-left
description: Use when asked what is left, pending, next, or for a to-do or loose-ends list, and at the end of a hand-off.
---

# What's left

Build the list from the repo, never from memory. Why: closed or owner-started items kept coming back as to-dos.

## Before you run it

Tool memory is not a source. An item with no file or PR behind it is left out.

## Steps

1. Read `wiki/STATUS.md`. It is built from `wiki/status/` and not committed: run `make status` first if it is missing or older than the folder.
2. Read the active pages in `wiki/projects/` (files with `Status: active`). If none carries that line, use "Active projects" in `wiki/home.md`.
3. Run `gh pr list` for open PRs and `git worktree list` for work in progress.
4. Read `wiki/not-pending.md` and drop every item it excludes. Do not mention what you dropped.
5. Answer in five groups, one line per item, each with its source (file or PR number):
   - In progress
   - Next
   - Waiting on the owner
   - Future goals (only items the page allows there)
   - Scheduled later: items that cannot start before a set date. Give the date and sort by it. Once the date has come (`date +%F`), the item moves to Next.

List each item once. When an item has agent and owner parts, give it one line in the first group that fits and name both parts there.

When the owner gives a new "never list this" rule, add a row to `wiki/not-pending.md` in the same PR.

## Sources

`wiki/status/README.md`, `wiki/not-pending.md`, `tools/agent/status.py`.
