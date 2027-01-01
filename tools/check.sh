#!/usr/bin/env bash
# Every check, the same on a laptop and on GitHub. Add the project's own lint, build and tests at the end.
set -euo pipefail
cd "$(dirname "$0")/.."

if command -v ruff >/dev/null; then
    ruff check --quiet .
    ruff format --quiet --check .
elif [[ -n "${CI:-}" ]]; then
    echo "ruff is missing: requirements-dev.txt pins it" >&2
    exit 1
else
    echo "ruff is not installed here, so GitHub's check is the first to run it"
fi
python3 tools/check_links.py

# The test files do not depend on each other, so they run at the same time.
pids=()
for file in tools/tests/test_*.py; do
    python3 -m unittest discover -s tools/tests -p "${file##*/}" -b &
    pids+=($!)
done
failed=0
for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
[[ $failed -eq 0 ]] || exit 1
echo "checks passed"
