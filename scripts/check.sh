#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(CDPATH="" cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(CDPATH="" cd -- "${SCRIPT_DIR}/.." && pwd -P)"
SCRIPT_PATH="${REPO_ROOT}/scripts/check.sh"

ENG_SANDBOX_BIN="${ENG_SANDBOX_BIN:-${HOME:-}/.config/engineering-qa/eng_sandbox_run.py}"
if [ "$(uname -s)" = "Darwin" ] && [ "${ENG_SANDBOX_ACTIVE:-0}" != "1" ] && [ -f "$ENG_SANDBOX_BIN" ]; then
  if [ "${ENG_SANDBOX:-1}" = "0" ]; then
    echo "WARNING: ENG_SANDBOX=0 — bypassing local OS sandbox for scripts/check.sh" >&2
  else
    echo "[sandbox] wrapping scripts/check.sh via eng_sandbox_run.py (--deny-network)"
    exec python3 "$ENG_SANDBOX_BIN" --workspace "$REPO_ROOT" --deny-network -- bash "$SCRIPT_PATH" "$@"
  fi
fi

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
run_step "unittest tests/test_team_rules_ssot.py" python3 -m unittest tests/test_team_rules_ssot.py
run_step "unittest tests/test_lean_audit_and_review_template.py" python3 -B -m unittest tests/test_lean_audit_and_review_template.py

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
