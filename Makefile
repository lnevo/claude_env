# Shortcuts. Each target calls a script; `make` with no target lists them.
.DEFAULT_GOAL := help
.PHONY: help wt wt-sweep orient status check static pre-commit docs-index ready land land-status land-wait sync-main triage friction

help:  ## List the commands
	@grep -hE '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed -E 's/:.*## /\t/' | expand -t 16

wt:  ## Start a task in its own worktree: make wt TOPIC=short-topic [AGENT=claude]
	@test -n "$(TOPIC)" || { echo 'make wt: set TOPIC=short-topic' >&2; exit 2; }
	@python3 tools/agent/worktrees.py new $(TOPIC) --agent $(or $(AGENT),claude)

wt-sweep:  ## Remove agent worktrees whose PR is merged
	@python3 tools/agent/worktrees.py sweep

orient:  ## Who works on what: claims, worktrees in progress, open PRs, overlapping files
	@python3 tools/agent/orient.py

status:  ## Build wiki/STATUS.md (gitignored) from the entry files in wiki/status/
	@python3 tools/agent/status.py

check:  ## Run every repo check
	./tools/check.sh

static:  ## Quick local checks before a push (about 20 s): check.sh's static group
	@CHECK_ONLY=static ./tools/check.sh

pre-commit:  ## Turn on the pre-commit hook in this clone (core.hooksPath=.githooks; make wt does it too)
	@git config core.hooksPath .githooks && echo 'core.hooksPath=.githooks: the pre-commit hook runs check_tracked_policy.py'

docs-index:  ## Rebuild docs/INDEX.md
	@python3 tools/build_docs_index.py

ready:  ## Ship a lane from its worktree: make ready FILES="a b" MSG="..." | MSG_FILE=path [TITLE=...] [BODY=... | BODY_FILE=path] [BRANCH=agent/<a>/<topic>] [REMOTE=1]; commit, checks, push, PR; never merges
	@python3 tools/agent/ready.py --files '$(subst ','"'"',$(value FILES))' --msg '$(subst ','"'"',$(value MSG))' \
	  --msg-file '$(subst ','"'"',$(value MSG_FILE))' --title '$(subst ','"'"',$(value TITLE))' \
	  --body '$(subst ','"'"',$(value BODY))' --body-file '$(subst ','"'"',$(value BODY_FILE))' \
	  --branch '$(subst ','"'"',$(value BRANCH))' $(if $(filter 1 yes true,$(REMOTE)),--remote)

land:  ## Queue one PR to merge and return: make land PR=N [WATCH=1] [SQUASH=1]; then make land-wait PR=N
	@test -n "$(PR)" || { echo 'make land: set PR=N' >&2; exit 2; }
	@python3 tools/agent/land.py $(PR) $(if $(filter 1 yes true,$(WATCH)),--watch) $(if $(filter 1 yes true,$(SQUASH)),--squash)

land-status:  ## The merge queue: each ticket's PR, state and recent log lines
	@python3 tools/agent/land_queue.py status

land-wait:  ## Wait for make land PR=N's job to end; exits with its code
	@test -n "$(PR)" || { echo 'make land-wait: set PR=N' >&2; exit 2; }
	@python3 tools/agent/land_queue.py wait $(PR)

sync-main:  ## Merge origin/main into this worktree's branch: make sync-main [CONTINUE=1 | ABORT=1]
	@python3 tools/agent/sync_main.py $(if $(filter 1 yes true,$(CONTINUE)),--continue) $(if $(filter 1 yes true,$(ABORT)),--abort)

triage:  ## Verify /code-review findings: make triage PR=N FINDINGS=<json> [OUT=dir]
	@test -n '$(subst ','"'"',$(value PR))' -a -n '$(subst ','"'"',$(value FINDINGS))' || { echo 'make triage: set PR=N FINDINGS=<file>' >&2; exit 2; }
	@python3 tools/agent/triage.py '$(subst ','"'"',$(value PR))' --findings '$(subst ','"'"',$(value FINDINGS))' $(if $(value OUT),--out '$(subst ','"'"',$(value OUT))')

friction:  ## Per day: hook blocks by rule, land jobs refused, main red or unwatched, turn-limit stops: make friction [SINCE=YYYY-MM-DD] [JSON=1]
	@python3 tools/agent/friction.py $(if $(value SINCE),--since '$(subst ','"'"',$(value SINCE))') $(if $(filter 1 yes true,$(JSON)),--json)

.PHONY: skill-usage
skill-usage:  ## How often each repo skill was loaded, from the session transcripts: make skill-usage [DAYS=30]
	@python3 tools/agent/skill_usage.py $(if $(value DAYS),--days '$(subst ','"'"',$(value DAYS))')
