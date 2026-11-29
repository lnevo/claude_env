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

# In GitHub Actions the outer check.sh folds each job's log in a ::group::, and at the end writes the run page's job
# table and one ::error annotation per failed job (tools/ci/job_summary.py). It exports CHECK_SH_CI, so a check.sh
# that a test runs inside it stays quiet. The runner trims leading spaces before it looks for "::", so indenting a log
# protects nothing: each log is printed between ::stop-commands::<token> and ::<token>::, and no line of it is a
# command. CI_STOP is that token, fresh each run and never in a job's environment; GitHub masks it as *** in the log.
CI_REPORT=0 CI_STOP= JOBS= ci_n=0     # ci_n: the results.tsv line, and <n>.log, of the latest job
if [[ "${GITHUB_ACTIONS:-}" == true && -z "${CHECK_SH_CI:-}" ]]; then
  CI_REPORT=1
  export CHECK_SH_CI=1
  CI_STOP="$(python3 -c 'import secrets; print(secrets.token_hex(16))')" && JOBS="$(mktemp -d)" || exit 2
  trap 'rm -rf "$JOBS"' EXIT
fi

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
  if (( ! CI_REPORT )); then
    echo "--- $name"
    "$@" || failed+=("$name")
    return 0
  fi
  ci_n=$((ci_n + 1))
  local log="$JOBS/$ci_n.log" start=$SECONDS status=passed took
  "$@" >"$log" 2>&1 || { status=failed; failed+=("$name"); }
  took=$((SECONDS - start))
  printf '%s\t%s\t%s\n' "$name" "$status" "$took" >>"$JOBS/results.tsv"
  echo "::group::${name//%/%25} (${took}s, $status)"
  echo "--- $name"
  echo "::stop-commands::$CI_STOP"
  cat "$log"
  [[ -z "$(tail -c 1 "$log")" ]] || echo    # the resume line must be a line of its own
  echo "::$CI_STOP::"
  echo "::endgroup::"
}
# A check that needs this machine's setup, not the code: skipped under CI.
run_local() {
  local name="$1"
  wanted || return 0
  if [[ -n "${CI:-}" ]]; then
    echo "--- $name: skipped (CI is set; local-only check)"
    (( ! CI_REPORT )) || { ci_n=$((ci_n + 1)); printf '%s\tskipped\t\n' "$name" >>"$JOBS/results.tsv"; }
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

# the run page's job table and annotations; a helper that fails costs only those, never the run's verdict
if (( CI_REPORT && ran > 0 )); then
  python3 tools/ci/job_summary.py "$JOBS" --wall "$SECONDS" ||
    echo "tools/ci/job_summary.py exited $?: no job table or annotations on the run page" >&2
fi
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
