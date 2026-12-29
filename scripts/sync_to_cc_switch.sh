#!/bin/sh
set -eu

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CC_SKILLS="${CC_SWITCH_SKILLS_DIR:-$HOME/Library/Mobile Documents/com~apple~CloudDocs/CC Switch/skills}"
GUARD_SCRIPT="$REPO_ROOT/scripts/sync_guard.py"

DRY_RUN=0
SYNC_ALL=0
FORCE_OVERWRITE=0
ALLOW_DELETE=0
CREATE_MISSING=0

usage() {
  cat >&2 <<EOF
Usage: $0 [--dry-run] [--all] [--force-overwrite] [--allow-delete] [--create-missing] [skill ...]

Options:
  --dry-run          Run safety guard and preview rsync changes without writing
  --all              Sync all skills under skills/ and check_skills.py
  --force-overwrite  Allow overwriting files where target mtime > source commit ts
  --allow-delete     Pass --delete to rsync to remove files existing only in target
  --create-missing   Create target skill directories that do not yet exist
  -h, --help         Show this help message
EOF
}

validate_skill_name() {
  case "$1" in
    ""|-*|*/*|"."|".."|*"*"*|*"?"*|*"["*|*"]"*)
      echo "Error: invalid skill name '$1'." >&2
      usage
      exit 2
      ;;
  esac
}

# Collect options and positional skill arguments cleanly
SKILLS_SEP="$(printf '\037')"
SKILLS_LIST=""
SKILL_COUNT=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --all)
      SYNC_ALL=1
      shift
      ;;
    --force-overwrite)
      FORCE_OVERWRITE=1
      shift
      ;;
    --allow-delete)
      ALLOW_DELETE=1
      shift
      ;;
    --create-missing)
      CREATE_MISSING=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    --)
      shift
      break
      ;;
    -*)
      echo "Error: unknown option '$1'." >&2
      usage
      exit 2
      ;;
    *)
      validate_skill_name "$1"
      if [ "$SKILL_COUNT" -eq 0 ]; then
        SKILLS_LIST="$1"
      else
        SKILLS_LIST="${SKILLS_LIST}${SKILLS_SEP}${1}"
      fi
      SKILL_COUNT=$((SKILL_COUNT + 1))
      shift
      ;;
  esac
done

while [ "$#" -gt 0 ]; do
  validate_skill_name "$1"
  if [ "$SKILL_COUNT" -eq 0 ]; then
    SKILLS_LIST="$1"
  else
    SKILLS_LIST="${SKILLS_LIST}${SKILLS_SEP}${1}"
  fi
  SKILL_COUNT=$((SKILL_COUNT + 1))
  shift
done

if [ "$SYNC_ALL" -eq 1 ] && [ "$SKILL_COUNT" -gt 0 ]; then
  echo "Error: cannot combine --all with explicit skill names." >&2
  usage
  exit 2
fi

if [ "$SYNC_ALL" -eq 0 ] && [ "$SKILL_COUNT" -eq 0 ]; then
  if [ "$DRY_RUN" -eq 1 ]; then
    SYNC_ALL=1
  else
    echo "Error: refusing to run without explicit --all, --dry-run, or <skill> argument." >&2
    usage
    exit 2
  fi
fi

if [ ! -d "$CC_SKILLS" ]; then
  echo "Error: CC Switch skills directory not found: $CC_SKILLS" >&2
  exit 1
fi

if [ ! -f "$GUARD_SCRIPT" ]; then
  echo "Error: sync guard script not found: $GUARD_SCRIPT" >&2
  exit 1
fi

# Restore positional parameters to the parsed skill names without glob expansion
set --
if [ "$SKILL_COUNT" -gt 0 ]; then
  OLD_IFS="$IFS"
  IFS="$SKILLS_SEP"
  set -f
  # shellcheck disable=SC2086
  set -- $SKILLS_LIST
  set +f
  IFS="$OLD_IFS"
fi

for name in "$@"; do
  validate_skill_name "$name"
  if [ ! -d "$REPO_ROOT/skills/$name" ]; then
    echo "Error: skill not found in repo: $REPO_ROOT/skills/$name" >&2
    exit 1
  fi
done

# Run read-only preflight safety guard before any write or delete
GUARD_ALL=""
GUARD_FORCE=""
GUARD_DELETE=""
GUARD_CREATE=""
[ "$SYNC_ALL" -eq 1 ] && GUARD_ALL="--all"
[ "$FORCE_OVERWRITE" -eq 1 ] && GUARD_FORCE="--force-overwrite"
[ "$ALLOW_DELETE" -eq 1 ] && GUARD_DELETE="--allow-delete"
[ "$CREATE_MISSING" -eq 1 ] && GUARD_CREATE="--create-missing"

# shellcheck disable=SC2086
python3 "$GUARD_SCRIPT" \
  --repo-root "$REPO_ROOT" \
  --cc-dir "$CC_SKILLS" \
  $GUARD_ALL $GUARD_FORCE $GUARD_DELETE $GUARD_CREATE \
  "$@"

# Build rsync flags (only add --delete when --allow-delete is explicitly passed)
DELETE_FLAG=""
[ "$ALLOW_DELETE" -eq 1 ] && DELETE_FLAG="--delete"
DRY_FLAGS=""
[ "$DRY_RUN" -eq 1 ] && DRY_FLAGS="-n --itemize-changes"

count=0
sync_one() {
  skill_dir="$1"
  name="$(basename "$skill_dir")"
  dst_dir="$CC_SKILLS/$name"
  if [ "$DRY_RUN" -eq 0 ] && [ ! -d "$dst_dir" ]; then
    mkdir -p "$dst_dir"
  fi
  if [ ! -d "$dst_dir" ] && [ "$DRY_RUN" -eq 1 ]; then
    echo "[dry-run] Would create directory and sync $skill_dir -> $dst_dir"
    count=$((count + 1))
    return 0
  fi
  # shellcheck disable=SC2086
  rsync -a $DELETE_FLAG $DRY_FLAGS \
    --exclude='.DS_Store' \
    --exclude='__pycache__' \
    --exclude='*.pyc' \
    --exclude='*.pyo' \
    --exclude='*-state.json' \
    --exclude='*.bak' \
    --exclude='*.tmp' \
    --exclude='*.swp' \
    --exclude='Thumbs.db' \
    "$skill_dir/" "$dst_dir/"
  count=$((count + 1))
}

if [ "$SYNC_ALL" -eq 0 ]; then
  for name in "$@"; do
    sync_one "$REPO_ROOT/skills/$name"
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
    cp -p "$REPO_ROOT/check_skills.py" "$CC_SKILLS/check_skills.py"
    echo "Synced $count personal skills and check_skills.py -> $CC_SKILLS"
  fi
fi
