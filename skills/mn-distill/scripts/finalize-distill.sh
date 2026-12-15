#!/bin/bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: finalize-distill.sh --draft <review-draft.json> (--reply <review-reply.md> | --reply-text <text>) --ir-out <cards.json> [--receipt-out <write-receipt.json>] [--dry-run] [--deck-id <id>] [--inbox-note <id>] [--skip-review-deck] [--skip-inbox] [--skip-mark-orange]

One-shot post-review pipeline: runs apply-review-reply.py -> audit-candidates.rb -> write-atomic-cards.sh,
saves full write receipt to --receipt-out (if provided), and prints one compact JSON summary to stdout.
Exit codes: 0 = written & verified; 3 = empty keep; 10 = needs AI revision or blocked resolution; 1/2 = error.
EOF
}

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

draft_file=""
reply_file=""
reply_text=""
ir_out=""
receipt_out=""
declare -a write_args=()

while (($#)); do
  case "$1" in
    --draft)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      draft_file=$2
      shift 2
      ;;
    --reply)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      reply_file=$2
      shift 2
      ;;
    --reply-text)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      reply_text=$2
      shift 2
      ;;
    --ir-out)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      ir_out=$2
      shift 2
      ;;
    --receipt-out)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      receipt_out=$2
      shift 2
      ;;
    --dry-run|--skip-review-deck|--skip-inbox|--skip-mark-orange)
      write_args+=("$1")
      shift
      ;;
    --deck-id|--inbox-note|--inbox-study-set|--inbox-title)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      write_args+=("$1" "$2")
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      printf 'Unknown argument: %s\n' "$1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

[[ -n "$draft_file" && -n "$ir_out" ]] || { usage >&2; exit 2; }
[[ -n "$reply_file" || -n "$reply_text" ]] || { usage >&2; exit 2; }
command -v jq >/dev/null || { printf 'jq is required\n' >&2; exit 2; }

tmp_dir=$(mktemp -d "${TMPDIR:-/tmp}/mn-finalize.XXXXXX")
trap 'rm -rf -- "$tmp_dir"' EXIT

declare -a apply_cmd=(python3 "$SCRIPT_DIR/apply-review-reply.py" --draft "$draft_file" --out "$ir_out")
if [[ -n "$reply_file" ]]; then
  apply_cmd+=(--reply "$reply_file")
else
  apply_cmd+=(--reply-text "$reply_text")
fi

set +e
"${apply_cmd[@]}" > "$tmp_dir/apply.json" 2> "$tmp_dir/apply.err"
apply_rc=$?
set -e
if [[ "$apply_rc" -ne 0 ]]; then
  if [[ -s "$tmp_dir/apply.json" ]]; then
    cat "$tmp_dir/apply.json"
  else
    jq -n --arg err "$(cat "$tmp_dir/apply.err")" '{ok:false, stage:"apply-reply", message:$err}'
  fi
  exit "$apply_rc"
fi

set +e
ruby "$SCRIPT_DIR/audit-candidates.rb" --ir "$ir_out" > "$tmp_dir/audit.json" 2> "$tmp_dir/audit.err"
audit_rc=$?
set -e
if [[ "$audit_rc" -ne 0 ]]; then
  if [[ -s "$tmp_dir/audit.json" ]]; then
    jq '{ok:false, stage:"audit", issues:(.issues // []), warnings:(.warnings // []), groups:(.groups // null)}' "$tmp_dir/audit.json"
  else
    jq -n --arg err "$(cat "$tmp_dir/audit.err")" '{ok:false, stage:"audit", message:$err}'
  fi
  exit "$audit_rc"
fi

set +e
bash "$SCRIPT_DIR/write-atomic-cards.sh" --ir "$ir_out" ${write_args[@]+"${write_args[@]}"} > "$tmp_dir/write.json" 2> "$tmp_dir/write.err"
write_rc=$?
set -e

if [[ -n "$receipt_out" && -s "$tmp_dir/write.json" ]]; then
  mkdir -p "$(dirname "$receipt_out")"
  cp "$tmp_dir/write.json" "$receipt_out"
fi

if [[ "$write_rc" -ne 0 ]]; then
  if [[ -s "$tmp_dir/write.json" ]]; then
    jq --arg receiptOut "$receipt_out" '. + (if $receiptOut != "" then {receiptOut:$receiptOut} else {} end)' "$tmp_dir/write.json"
  else
    jq -n --arg err "$(cat "$tmp_dir/write.err")" '{ok:false, stage:"write", message:$err}'
  fi
  exit "$write_rc"
fi

jq -n \
  --slurpfile apply "$tmp_dir/apply.json" \
  --slurpfile audit "$tmp_dir/audit.json" \
  --slurpfile write "$tmp_dir/write.json" \
  --arg receiptOut "$receipt_out" \
  '
  ($apply[0]) as $ap
  | ($audit[0]) as $au
  | ($write[0]) as $wr
  | if ($wr.dryRun == true) then
      {
        ok: true,
        dryRun: true,
        sourceNoteId: $wr.sourceNoteId,
        createMode: ($wr.createMode // null),
        cardCount: $wr.cardCount,
        typeCounts: ($au.typeCounts // {}),
        deckSyncCount: $wr.deckSyncCount,
        treeOnlyCount: ($wr.treeOnlyCount // 0),
        frontSyncCount: $wr.frontCount,
        reviewDeck: ($wr.reviewDeck.title // null),
        inboxTarget: (if $wr.inboxTarget then "\($wr.inboxTarget.studySetTitle) / \($wr.inboxTarget.title)" else null end),
        sourceColorAction: ($wr.sourceColor.action // null)
      }
    elif ($wr.batch == true) then
      {
        ok: $wr.ok,
        verified: $wr.verified,
        batch: true,
        groupCount: ($wr.results | length),
        keptCount: $ap.keptCount,
        editedCount: ($ap.editedIds | length),
        typeCounts: ($au.typeCounts // {}),
        groups: [
          $wr.results[]
          | {
              sourceNoteId,
              createMode: (.createMode // null),
              cards: (.cards | length),
              verifiedCards: ([.verification[]? | select(.valid == true)] | length),
              deckCustom: ([.deckVerification[]? | select(.mode == "custom_text")] | length),
              deckAuto: ([.deckVerification[]? | select(.mode == "automatic")] | length),
              treeOnly: (.treeOnlyCount // 0),
              inboxVerified: ([.inboxVerification[]? | select(.valid == true)] | length),
              sourceColor: (.sourceColorTransition.action // null),
              snapshots: (.snapshots | length)
            }
        ]
      } + (if $receiptOut != "" then {receiptOut: $receiptOut} else {} end)
    else
      {
        ok: $wr.ok,
        verified: $wr.verified,
        sourceNoteId: $wr.sourceNoteId,
        createMode: ($wr.createMode // null),
        keptCount: $ap.keptCount,
        editedCount: ($ap.editedIds | length),
        typeCounts: ($au.typeCounts // {}),
        imageCardCount: ($au.imageCardCount // 0),
        verifiedCards: ([($wr.verification // [])[] | select(.valid == true)] | length),
        reviewDeck: ($wr.reviewDeck.title // null),
        deckVerified: ([($wr.deckVerification // [])[] | select(.valid == true)] | length),
        deckCustomCount: ([($wr.deckVerification // [])[] | select(.mode == "custom_text")] | length),
        deckAutoCount: ([($wr.deckVerification // [])[] | select(.mode == "automatic")] | length),
        treeOnlyCount: ($wr.treeOnlyCount // 0),
        inboxTarget: (if $wr.inboxTarget then "\($wr.inboxTarget.studySetTitle) / \($wr.inboxTarget.title)" else null end),
        inboxVerified: ([($wr.inboxVerification // [])[] | select(.valid == true)] | length),
        sourceColorTransition: (
          if $wr.sourceColorTransition then
            "\($wr.sourceColorTransition.action) (\($wr.sourceColorTransition.beforeColorIndex)->\($wr.sourceColorTransition.afterColorIndex), valid=\($wr.sourceColorTransition.valid))"
          else null end
        ),
        snapshotCount: (($wr.snapshots // []) | length)
      } + (if $receiptOut != "" then {receiptOut: $receiptOut} else {} end)
    end
  '
