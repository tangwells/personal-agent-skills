#!/bin/sh
set -eu

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CC_SKILLS="${CC_SWITCH_SKILLS_DIR:-$HOME/Library/Mobile Documents/com~apple~CloudDocs/CC Switch/skills}"

DRY_RUN=0
if [ "${1:-}" = "--dry-run" ]; then
  DRY_RUN=1
elif [ "$#" -gt 0 ]; then
  echo "Usage: $0 [--dry-run]" >&2
  exit 2
fi

if [ ! -d "$CC_SKILLS" ]; then
  echo "Error: CC Switch skills directory not found: $CC_SKILLS" >&2
  exit 1
fi

RSYNC_FLAGS="-a --delete --exclude=.DS_Store --exclude=__pycache__ --exclude=*.pyc --exclude=*.pyo"
if [ "$DRY_RUN" -eq 1 ]; then
  RSYNC_FLAGS="$RSYNC_FLAGS -n --itemize-changes"
fi

count=0
for skill_dir in "$REPO_ROOT"/skills/*; do
  [ -d "$skill_dir" ] || continue
  name="$(basename "$skill_dir")"
  if [ "$DRY_RUN" -eq 0 ]; then
    mkdir -p "$CC_SKILLS/$name"
  fi
  # shellcheck disable=SC2086
  rsync $RSYNC_FLAGS "$skill_dir/" "$CC_SKILLS/$name/"
  count=$((count + 1))
done

if [ "$DRY_RUN" -eq 1 ]; then
  echo "[dry-run] Would copy $REPO_ROOT/check_skills.py -> $CC_SKILLS/check_skills.py"
  echo "[dry-run] Checked $count personal skills."
else
  cp "$REPO_ROOT/check_skills.py" "$CC_SKILLS/check_skills.py"
  echo "Synced $count personal skills and check_skills.py -> $CC_SKILLS"
fi
