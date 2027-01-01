.DEFAULT_GOAL := help
.PHONY: help orient wt ready land check

help:  ## List the shortcuts
	@awk -F':.*## ' '/^[a-z-]+:.*## /{printf "  make %-8s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

orient:  ## See who works on what
	@python3 tools/ship.py orient

wt:  ## Start a task in its own worktree: TOPIC=<topic>
	@python3 tools/ship.py wt "$$TOPIC"

ready:  ## Commit, check, push, open the PR: TITLE="..." BODY_FILE=<file>
	@python3 tools/ship.py ready --title "$$TITLE" --body-file "$$BODY_FILE"

land:  ## Merge a PR once its check passes: PR=<n>
	@python3 tools/ship.py land "$$PR"

check:  ## Every check, the same as GitHub runs
	@tools/check.sh
