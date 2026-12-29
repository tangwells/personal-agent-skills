#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

cd "${REPO_ROOT}"

PASSED=()
FAILED=()

run_step() {
  local label="$1"
  shift
  echo "==> ${label}"
  if "$@"; then
    PASSED+=("${label}")
  else
    FAILED+=("${label}")
  fi
}

run_step "check_skills.py --ci (local TZ)" python3 check_skills.py --ci
run_step "check_skills.py --ci (TZ=UTC)" env TZ=UTC python3 check_skills.py --ci
run_step "check_skills.py --ci (TZ=America/New_York)" env TZ=America/New_York python3 check_skills.py --ci
run_step "unittest test_check_skills.py" python3 -m unittest test_check_skills.py

if [[ ${#FAILED[@]} -gt 0 ]]; then
  {
    echo ""
    echo "Verification failed (${#FAILED[@]} failed, ${#PASSED[@]} passed):"
    for item in "${FAILED[@]}"; do
      echo "  - ${item}"
    done
  } >&2
  exit 1
fi

echo ""
echo "Summary: ${#PASSED[@]} passed, 0 failed."
