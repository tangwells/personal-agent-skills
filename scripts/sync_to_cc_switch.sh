#!/bin/sh
set -eu

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CC_SKILLS="${CC_SWITCH_SKILLS_DIR:-$HOME/Library/Mobile Documents/com~apple~CloudDocs/CC Switch/skills}"

DRY_RUN=0
if [ "${1:-}" = "--dry-run" ]; then
  DRY_RUN=1
  shift
elif [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  echo "Usage: $0 [--dry-run] [skill ...]" >&2
  exit 0
fi

if [ ! -d "$CC_SKILLS" ]; then
  echo "Error: CC Switch skills directory not found: $CC_SKILLS" >&2
  exit 1
fi

RSYNC_FLAGS="-a --delete --exclude=.DS_Store --exclude=__pycache__ --exclude=*.pyc --exclude=*.pyo --exclude=*-state.json"
if [ "$DRY_RUN" -eq 1 ]; then
  RSYNC_FLAGS="$RSYNC_FLAGS -n --itemize-changes"
fi

count=0
sync_one() {
  skill_dir="$1"
  name="$(basename "$skill_dir")"
  if [ "$DRY_RUN" -eq 0 ]; then
    mkdir -p "$CC_SKILLS/$name"
  fi
  # shellcheck disable=SC2086
  rsync $RSYNC_FLAGS "$skill_dir/" "$CC_SKILLS/$name/"
  if [ -d "$CC_SKILLS/$name" ]; then
    if [ "$DRY_RUN" -eq 1 ]; then
      find "$CC_SKILLS/$name" -name '*-state.json' -type f -exec printf '[dry-run] Would remove stale runtime state: %s\n' {} \;
    else
      find "$CC_SKILLS/$name" -name '*-state.json' -type f -delete
    fi
  fi
  count=$((count + 1))
}

if [ "$#" -gt 0 ]; then
  for name in "$@"; do
    case "$name" in
      -*|*/*)
        echo "Error: invalid skill name '$name'. Usage: $0 [--dry-run] [skill ...]" >&2
        exit 2
        ;;
    esac
    skill_dir="$REPO_ROOT/skills/$name"
    if [ ! -d "$skill_dir" ]; then
      echo "Error: skill not found in repo: $skill_dir" >&2
      exit 1
    fi
    sync_one "$skill_dir"
  done
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[dry-run] Checked $count targeted skill(s)."
  else
    echo "Synced $count targeted skill(s) -> $CC_SKILLS"
  fi
else
  for skill_dir in "$REPO_ROOT"/skills/*; do
    [ -d "$skill_dir" ] || continue
    sync_one "$skill_dir"
  done

  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[dry-run] Would copy $REPO_ROOT/check_skills.py -> $CC_SKILLS/check_skills.py"
    echo "[dry-run] Checked $count personal skills."
  else
    cp "$REPO_ROOT/check_skills.py" "$CC_SKILLS/check_skills.py"
    echo "Synced $count personal skills and check_skills.py -> $CC_SKILLS"
  fi
fi
