#!/usr/bin/env bash
# Every repo check. CI (.github/workflows/check.yml) runs this same script.
#
#   ./tools/check.sh                   every check, or the docs checks alone for a docs-only change (below)
#   FULL=1 ./tools/check.sh            every check, whatever changed
#   CHECK_ONLY=static ./tools/check.sh the static group (make static, about 20 s); CHECK_ONLY=docs the docs group
#
# Each check is one `run <name> <cmd...>` line under a `group` line naming the groups it belongs to ("static",
# "docs", "unit"). A full run runs every line; CHECK_ONLY=<group> runs that group's. Each job prints
# "--- <name>"; a failure does not stop the rest. A full run ends "ALL PASSED" or "FAILED: <names>"; a group run
# ends "<GROUP> CHECKS PASSED (not a full run)" or "FAILED: <names>". Exit 1 when any failed, 2 on a usage error.
#
# Docs-only path: off CI, without FULL=1 or CHECK_ONLY, tools/ci/changed_kind.py --git (the branch against its
# merge base with origin/main, plus staged, unstaged and untracked files; the rule CI uses) may say every changed
# path is Markdown docs. Then only the docs group runs, and the run never prints ALL PASSED.
# Local-only checks (run_local) are skipped under CI, with a line saying so.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 2

GROUPS_KNOWN=" static docs unit "
ONLY="${CHECK_ONLY:-}"
if [[ -n "$ONLY" && "$GROUPS_KNOWN" != *" $ONLY "* ]]; then
  echo "CHECK_ONLY=$ONLY: not a group; the groups are:$GROUPS_KNOWN" >&2
  exit 2
fi

if [[ -z "${CI:-}" && "${FULL:-}" != 1 && -z "$ONLY" ]]; then
  if verdict="$(python3 tools/ci/changed_kind.py --git 2>&1)"; then
    case "$verdict" in
      docs:*) ONLY=docs
              echo "Docs-only change (${verdict#docs: }): the docs checks only, not a full pass (FULL=1 runs everything)" ;;
      full:*) echo "Full checks: ${verdict#full: }" ;;
      unknown:*) echo "Full checks: cannot tell what changed, ${verdict#unknown: }" ;;
      *) echo "Full checks: tools/ci/changed_kind.py --git printed no verdict: $verdict" ;;
    esac
  else
    echo "Full checks: tools/ci/changed_kind.py --git failed: $verdict"
  fi
fi

failed=()
ran=0
GROUP=""
group() { GROUP=" $* "; }
wanted() { [[ -z "$ONLY" || "$GROUP" == *" $ONLY "* ]]; }
run() {
  local name="$1"
  shift
  wanted || return 0
  ran=$((ran + 1))
  echo "--- $name"
  "$@" || failed+=("$name")
}
# A check that needs this machine's setup, not the code: skipped under CI.
run_local() {
  local name="$1"
  wanted || return 0
  if [[ -n "${CI:-}" ]]; then
    echo "--- $name: skipped (CI is set; local-only check)"
    return 0
  fi
  run "$@"
}
hooks_path_set() {
  local got
  got="$(git config --get core.hooksPath || true)"
  [[ "$got" == .githooks ]] && return 0
  echo "core.hooksPath is '${got:-unset}', so the pre-commit hook is off: run make pre-commit"
  return 1
}

group static docs
run agent-docs python3 tools/audit/check_agent_docs.py
run tracked-policy python3 tools/audit/check_tracked_policy.py
run status python3 tools/agent/status.py --check
run process-budget python3 tools/audit/check_process_budget.py
run_local hooks-path hooks_path_set

# the ratchets need ruff and mypy, which CI installs only for a full run
group static
run "mypy ratchet" python3 tools/audit/check_mypy.py
run "habits ratchet" python3 tools/audit/check_habits.py
run "py sizes" python3 tools/audit/check_py_sizes.py
run ruff python3 tools/audit/check_ruff.py

group unit
run unit-tests python3 -m unittest discover -s tools/audit/tests -q

if (( ran == 0 )); then
  echo "FAILED: no check ran (CHECK_ONLY=$ONLY)"
  exit 1
fi
if (( ${#failed[@]} )); then
  echo "FAILED: ${failed[*]}"
  exit 1
fi
if [[ -n "$ONLY" ]]; then
  echo "$(tr '[:lower:]' '[:upper:]' <<<"$ONLY") CHECKS PASSED (the $ONLY group only, not a full run)"
else
  echo "ALL PASSED"
fi
