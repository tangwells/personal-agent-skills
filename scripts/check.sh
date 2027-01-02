#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

SCRIPT_DIR="$(CDPATH="" cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(CDPATH="" cd -- "${SCRIPT_DIR}/.." && pwd -P)"
SCRIPT_PATH="${REPO_ROOT}/scripts/check.sh"

FAST=0
if [ "$#" -gt 0 ]; then
  case "$1" in
    --fast)
      if [ "$#" -ne 1 ]; then
        echo "usage: bash scripts/check.sh [--fast]" >&2
        exit 2
      fi
      FAST=1
      ;;
    -h|--help)
      if [ "$#" -ne 1 ]; then
        echo "usage: bash scripts/check.sh [--fast]" >&2
        exit 2
      fi
      echo "usage: bash scripts/check.sh [--fast]"
      exit 0
      ;;
    *)
      echo "usage: bash scripts/check.sh [--fast]" >&2
      exit 2
      ;;
  esac
fi

ENG_QA_DIR="${ENG_QA_DIR:-${HOME:-}/.config/engineering-qa}"
ENG_SANDBOX_BIN="${ENG_SANDBOX_BIN:-${ENG_QA_DIR}/eng_sandbox_run.py}"
if [ "$(uname -s)" = "Darwin" ] && [ "${ENG_SANDBOX_ACTIVE:-0}" != "1" ] && [ -f "$ENG_SANDBOX_BIN" ]; then
  if [ "${ENG_SANDBOX:-1}" = "0" ]; then
    echo "WARNING: ENG_SANDBOX=0 — bypassing local OS sandbox for scripts/check.sh" >&2
  else
    exec python3 "$ENG_SANDBOX_BIN" --workspace "$REPO_ROOT" --deny-network -- bash "$SCRIPT_PATH" "$@"
  fi
fi

cd "${REPO_ROOT}"

ENG_QUIET_BIN="${ENG_QUIET_BIN:-${ENG_QA_DIR}/quiet.sh}"
ENG_MAX_FILE_TOKENS_BIN="${ENG_MAX_FILE_TOKENS_BIN:-${ENG_QA_DIR}/eng_max_file_tokens.py}"
PASSED=0
FAILED=0
FIRST_FAILURE_STATUS=0
FAILED_LABELS=()

usable_file() {
  [ -f "$1" ] && [ -r "$1" ]
}

run_quiet() {
  if usable_file "$ENG_QUIET_BIN"; then
    bash "$ENG_QUIET_BIN" "$@"
  else
    "$@"
  fi
}

run_step() {
  local label="$1"
  shift
  if "$@"; then
    PASSED=$((PASSED + 1))
    printf '[OK] %s\n' "${label}"
  else
    local status=$?
    FAILED=$((FAILED + 1))
    FAILED_LABELS+=("${label}")
    if [ "${FIRST_FAILURE_STATUS}" -eq 0 ]; then
      FIRST_FAILURE_STATUS="${status}"
    fi
  fi
}

run_token_budget() {
  local tool="$1"
  local snapshot_script='
set -eu
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_PREFIX GIT_SUPER_PREFIX
repo="$1"
tool="$2"
tmp_root="$3"
work_dir="$(mktemp -d "${tmp_root%/}/agent-skills-token.XXXXXX")"
index_path="${work_dir}/index"
object_dir="${work_dir}/objects"
mkdir "${object_dir}"
cleanup() {
  rm -rf -- "${work_dir}"
}
trap cleanup EXIT
trap '\''exit 129'\'' HUP
trap '\''exit 130'\'' INT
trap '\''exit 143'\'' TERM
repo_object_dir="$(git -C "${repo}" rev-parse --path-format=absolute --git-common-dir)/objects"
export GIT_OBJECT_DIRECTORY="${object_dir}"
export GIT_ALTERNATE_OBJECT_DIRECTORIES="${repo_object_dir}"
base_commit=""
if git -C "${repo}" rev-parse --verify --quiet "refs/remotes/origin/main^{commit}" >/dev/null; then
  if ! base_commit="$(git -C "${repo}" merge-base "refs/remotes/origin/main" HEAD 2>/dev/null)"; then
    base_commit="$(git -C "${repo}" rev-parse --verify "refs/remotes/origin/main^{commit}")"
  fi
elif git -C "${repo}" rev-parse --verify --quiet "HEAD^{commit}" >/dev/null; then
  base_commit="$(git -C "${repo}" rev-parse --verify "HEAD^{commit}")"
fi
if [ -n "${base_commit}" ]; then
  GIT_INDEX_FILE="${index_path}" git -C "${repo}" read-tree "${base_commit}"
else
  empty_tree="$(git -C "${repo}" mktree </dev/null)"
  base_commit="$(git -C "${repo}" -c user.name=check.sh -c user.email=check@localhost commit-tree "${empty_tree}" -m token-baseline)"
  GIT_INDEX_FILE="${index_path}" git -C "${repo}" read-tree --empty
fi
GIT_INDEX_FILE="${index_path}" GIT_OPTIONAL_LOCKS=0 git -C "${repo}" add -A -- .
snapshot_tree="$(GIT_INDEX_FILE="${index_path}" git -C "${repo}" write-tree)"
snapshot_commit="$(git -C "${repo}" -c user.name=check.sh -c user.email=check@localhost commit-tree "${snapshot_tree}" -p "${base_commit}" -m token-snapshot)"
GIT_INDEX_FILE="${index_path}" GIT_OPTIONAL_LOCKS=0 python3 "${tool}" --repo "${repo}" --base "${base_commit}" --head "${snapshot_commit}" --mode auto
'
  if usable_file "$ENG_QUIET_BIN"; then
    bash "$ENG_QUIET_BIN" bash -c "${snapshot_script}" "token-budget" "${REPO_ROOT}" "${tool}" "${TMPDIR:-/tmp}"
  else
    bash -c "${snapshot_script}" "token-budget" "${REPO_ROOT}" "${tool}" "${TMPDIR:-/tmp}"
  fi
}

if [ "${FAST}" -eq 1 ]; then
  run_step "check_skills.py --ci --skip-tests" run_quiet python3 check_skills.py --ci --skip-tests
else
  run_step "check_skills.py --ci (local TZ)" run_quiet python3 check_skills.py --ci
  run_step "check_skills.py --ci (TZ=UTC)" run_quiet env TZ=UTC python3 check_skills.py --ci
  run_step "check_skills.py --ci (TZ=America/New_York)" run_quiet env TZ=America/New_York python3 check_skills.py --ci
fi

if usable_file "${ENG_MAX_FILE_TOKENS_BIN}"; then
  run_step "file token budget (auto)" run_token_budget "${ENG_MAX_FILE_TOKENS_BIN}"
fi

if [ "${FAST}" -eq 0 ]; then
  run_step "unittest test_check_skills.py" run_quiet python3 -m unittest test_check_skills.py
  run_step "unittest tests/test_team_rules_ssot.py" run_quiet python3 -m unittest tests/test_team_rules_ssot.py
  run_step "unittest tests/test_lean_audit_and_review_template.py" run_quiet python3 -B -m unittest tests/test_lean_audit_and_review_template.py
  run_step "unittest tests/test_check_factory.py" run_quiet python3 -B -m unittest tests/test_check_factory.py
fi

if [ "${FAILED}" -gt 0 ]; then
  {
    echo ""
    echo "Verification failed (${FAILED} failed, ${PASSED} passed):"
    for item in "${FAILED_LABELS[@]}"; do
      echo "  - ${item}"
    done
  } >&2
  exit "${FIRST_FAILURE_STATUS}"
fi
