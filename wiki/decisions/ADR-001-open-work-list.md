# ADR-001: One Open work list, no status entries

- **Status:** Accepted
- **Date:** 2026-12-02
- **Deciders:** the owner

## Context

Status lived in one file per entry under `wiki/status/`, built into a gitignored `wiki/STATUS.md` by a script, with history in `wiki/STATUS_LOG.md` under git's union merge driver. In practice each entry either restated its ADR or doc, or held a fact that belonged on a page of its own. Reading what is left meant building a page from many files.

## Decision

- Open work is one list in `wiki/home.md`: one line per item, linking its project page or doc, the owner's items first. A line goes when its work is done.
- A decision goes in its ADR; a fact goes on the page that owns it.
- History lives in `git log` and the PRs. There is no status log.
- The status folder, its build script and tests, `make status`, the check step, the merge driver and the hook and `make wt` steps that built the page are removed.

## Consequences

One list is read in one place, with nothing to build. Two branches that edit the list at once can conflict on it; the list is short, so the conflict is resolved by hand in `make sync-main`.
