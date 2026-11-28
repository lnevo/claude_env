# Live status, one file per entry

The status page is built from this folder. `make status` (`tools/agent/status.py`) writes `wiki/STATUS.md`, which is gitignored. `./tools/check.sh` builds it in memory with `--check`.

One file per entry means two branches that add entries never conflict, and two edits to one entry conflict for real.

## Sections

| Folder | Heading | What goes there |
|---|---|---|
| [`now/`](now/) | Now | What is active, waits on the owner or is blocked |
| [`current/`](current/) | Current state | How things are today, grouped by topic |
| [`owed/`](owed/) | Owed | Work owed, in the order it is to be done |
| [`in-progress/`](in-progress/) | In progress | Work under way that is not owed |
| [`future/`](future/) | Future goals | Goals with no date |

## An entry

- One file, `<section>/<slug>.md`.
- The first line is `order: N`, its place in the section. Use steps of 10; a new entry takes a free number between its neighbours'. Two entries in one section with the same number fail the check.
- Below that, at most 60 words: the fact, the owner and date, and a link to the detail. The check fails a longer one.
- Links are relative to the entry file.
- When an entry is removed or replaced, its old text goes to [`../STATUS_LOG.md`](../STATUS_LOG.md).
