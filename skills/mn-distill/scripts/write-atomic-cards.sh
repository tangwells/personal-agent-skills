#!/bin/bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: write-atomic-cards.sh --ir <cards.json> [--deck-id <deckId>] [--skip-review-deck] [--inbox-note <noteId_or_url>] [--inbox-study-set <title>] [--inbox-title <title>] [--skip-inbox] [--skip-mark-orange] [--dry-run]

IR:
  {
    "sourceNoteId": "...",
    "reviewDeckId": "optional deckId",
    "skipReviewDeck": false,
    "inboxNoteId": "optional target inbox noteId",
    "skipInbox": false,
    "markSourceOrange": true,
    "cards": [
      {"body": "...", "question": "optional custom flashcard front"}
    ]
  }

Reads the existing mn-bridge base/token, creates each body as a direct child of
the source excerpt, applies the standard atomic-card presentation, syncs all
created cards to the resolved review deck (custom front when question is
present, automatic mode otherwise), attaches reference copies under the target
Inbox node, transitions a light-yellow source excerpt (colorIndex=0) to orange
(colorIndex=8) as the final step, verifies every stage, and prints one compact
JSON receipt.
EOF
}

clean_note_id() {
  local cleaned=$1
  cleaned=${cleaned#marginnote4app://note/}
  cleaned=${cleaned%%[?#]*}
  cleaned=${cleaned%%/*}
  printf '%s' "$cleaned"
}

ir_file=""
deck_id_arg=""
skip_review_deck_arg=0
inbox_note_arg=""
inbox_study_set="知识树"
inbox_title="inbox"
skip_inbox_arg=0
skip_mark_orange_arg=0
dry_run=0
while (($#)); do
  case "$1" in
    --ir)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      ir_file=$2
      shift 2
      ;;
    --deck-id)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      deck_id_arg=$2
      shift 2
      ;;
    --skip-review-deck)
      skip_review_deck_arg=1
      shift
      ;;
    --inbox-note)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      inbox_note_arg=$(clean_note_id "$2")
      [[ -n "$inbox_note_arg" ]] || { printf 'Invalid --inbox-note value: %s\n' "$2" >&2; exit 2; }
      shift 2
      ;;
    --inbox-study-set)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      inbox_study_set=$2
      shift 2
      ;;
    --inbox-title)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      inbox_title=$2
      shift 2
      ;;
    --skip-inbox)
      skip_inbox_arg=1
      shift
      ;;
    --skip-mark-orange)
      skip_mark_orange_arg=1
      shift
      ;;
    --dry-run)
      dry_run=1
      shift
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

[[ -n "$ir_file" ]] || { usage >&2; exit 2; }
[[ -r "$ir_file" ]] || { printf 'IR is not readable: %s\n' "$ir_file" >&2; exit 2; }
command -v curl >/dev/null || { printf 'curl is required\n' >&2; exit 2; }
command -v jq >/dev/null || { printf 'jq is required\n' >&2; exit 2; }

config_dir=${MN_BRIDGE_CONFIG_DIR:-"$HOME/.config/mn-bridge"}
base=$(tr -d '\r\n' < "$config_dir/base")
token=$(tr -d '\r\n' < "$config_dir/token")
base=${base%/}
[[ -n "$base" && -n "$token" ]] || { printf 'mn-bridge base/token is unavailable\n' >&2; exit 2; }

tmp_dir=$(mktemp -d "${TMPDIR:-/tmp}/mn-atomic-cards.XXXXXX")
results_file="$tmp_dir/results.ndjson"
expected_file="$tmp_dir/expected.ndjson"
snapshots_file="$tmp_dir/snapshots.ndjson"
: > "$results_file"
: > "$expected_file"
: > "$snapshots_file"

active_step="validate"
active_note=""
active_bundle=""

cleanup() {
  if [[ ${MN_KEEP_TMP:-0} == "1" ]]; then
    printf 'Temporary files retained: %s\n' "$tmp_dir" >&2
  else
    rm -rf -- "$tmp_dir"
  fi
}
trap cleanup EXIT

if jq -e '(.groups | type) == "array"' "$ir_file" >/dev/null 2>&1; then
  group_count=$(jq '.groups | length' "$ir_file")
  (( group_count > 0 )) || {
    jq -n '{ok:false,batch:true,failedStep:"validate-batch",message:"groups array must not be empty"}'
    exit 1
  }
  declare -a fwd_args=()
  [[ -n "$deck_id_arg" ]] && fwd_args+=(--deck-id "$deck_id_arg")
  (( skip_review_deck_arg == 1 )) && fwd_args+=(--skip-review-deck)
  [[ -n "$inbox_note_arg" ]] && fwd_args+=(--inbox-note "$inbox_note_arg")
  [[ "$inbox_study_set" != "知识树" ]] && fwd_args+=(--inbox-study-set "$inbox_study_set")
  [[ "$inbox_title" != "inbox" ]] && fwd_args+=(--inbox-title "$inbox_title")
  (( skip_inbox_arg == 1 )) && fwd_args+=(--skip-inbox)
  (( skip_mark_orange_arg == 1 )) && fwd_args+=(--skip-mark-orange)
  (( dry_run == 1 )) && fwd_args+=(--dry-run)

  batch_results_file="$tmp_dir/batch-results.ndjson"
  : > "$batch_results_file"
  for ((g_idx = 0; g_idx < group_count; g_idx++)); do
    g_ir="$tmp_dir/group-$g_idx.json"
    g_out="$tmp_dir/group-$g_idx-out.json"
    jq --argjson idx "$g_idx" '
      . as $root
      | ($root.groups[$idx]) as $g
      | ({}
          + (if ($root | has("reviewDeckId")) and (($g | has("reviewDeckId")) | not) then {reviewDeckId: $root.reviewDeckId} else {} end)
          + (if ($root | has("skipReviewDeck")) and (($g | has("skipReviewDeck")) | not) then {skipReviewDeck: $root.skipReviewDeck} else {} end)
          + (if ($root | has("inboxNoteId")) and (($g | has("inboxNoteId")) | not) then {inboxNoteId: $root.inboxNoteId} else {} end)
          + (if ($root | has("skipInbox")) and (($g | has("skipInbox")) | not) then {skipInbox: $root.skipInbox} else {} end)
          + (if ($root | has("markSourceOrange")) and (($g | has("markSourceOrange")) | not) then {markSourceOrange: $root.markSourceOrange} else {} end)
        ) * $g
    ' "$ir_file" > "$g_ir"
    if ! bash "$0" --ir "$g_ir" ${fwd_args[@]+"${fwd_args[@]}"} > "$g_out"; then
      g_src=$(jq -r '.sourceNoteId // ""' "$g_ir" 2>/dev/null || true)
      jq -n \
        --argjson failedGroupIndex "$g_idx" \
        --arg failedSourceNoteId "$g_src" \
        --slurpfile completed "$batch_results_file" \
        --slurpfile failed "$g_out" \
        '{
          ok: false,
          verified: false,
          batch: true,
          failedGroupIndex: $failedGroupIndex,
          failedSourceNoteId: $failedSourceNoteId,
          completedGroups: $completed,
          failedReceipt: ($failed[0] // null)
        }'
      exit 1
    fi
    cat "$g_out" >> "$batch_results_file"
    printf '\n' >> "$batch_results_file"
  done

  jq -s \
    --argjson groupCount "$group_count" \
    '{
      ok: true,
      verified: true,
      batch: true,
      groupCount: $groupCount,
      results: .
    }' "$batch_results_file"
  exit 0
fi

compact_json() {
  jq -s '.' "$results_file"
}

compact_snapshots() {
  jq -s 'map(select(. != null and . != "")) | unique' "$snapshots_file"
}

fail_json() {
  local message=$1
  local http_code=${2:-}
  local response_file=${3:-}
  local error='{}'
  if [[ -n "$response_file" && -s "$response_file" ]]; then
    error=$(jq -c '.error // {code:"HTTP_ERROR",raw:.}' "$response_file" 2>/dev/null || printf '{}')
  fi
  jq -n \
    --arg message "$message" \
    --arg step "$active_step" \
    --arg noteid "$active_note" \
    --arg bundleId "$active_bundle" \
    --arg httpCode "$http_code" \
    --argjson error "$error" \
    --argjson partial "$(compact_json)" \
    --argjson snapshots "$(compact_snapshots)" \
    '{
      ok:false,
      verified:false,
      failedStep:$step,
      message:$message,
      noteid:(if $noteid == "" then null else $noteid end),
      bundleId:(if $bundleId == "" then null else $bundleId end),
      httpCode:(if $httpCode == "" then null else ($httpCode|tonumber) end),
      error:(if $error == {} then null else $error end),
      partialCards:$partial,
      snapshots:$snapshots
    }'
  exit 1
}

http_call() {
  local method=$1
  local path=$2
  local output=$3
  local body=${4:-}
  local code
  local -a args=(
    --silent
    --show-error
    --max-time 180
    -X "$method"
    "$base$path"
    -H "Authorization: Bearer $token"
    -o "$output"
    -w '%{http_code}'
  )
  if [[ -n "$body" ]]; then
    args+=(-H 'Content-Type: application/json' --data-binary "@$body")
  fi
  code=$(curl "${args[@]}") || fail_json "Network request failed" "" "$output"
  if [[ "$code" -lt 200 || "$code" -ge 300 ]]; then
    fail_json "MarginNote API rejected the request" "$code" "$output"
  fi
}

create_snapshot() {
  local target_id=$1
  local description=$2
  local req_file="$tmp_dir/snapshot-req-$$.json"
  local res_file="$tmp_dir/snapshot-res-$$.json"
  local list_file="$tmp_dir/snapshot-list-$$.json"
  local snap_id=""

  jq -n --arg desc "$description" '{description:$desc}' > "$req_file"
  http_call POST "/study-sets/$target_id/snapshots" "$res_file" "$req_file"
  snap_id=$(jq -r '.snapshotId // .snapshotID // .id // .versionId // empty' "$res_file")
  if [[ -z "$snap_id" ]]; then
    http_call GET "/study-sets/$target_id/snapshots" "$list_file"
    snap_id=$(jq -r '
      (.items // .snapshots // [])
      | sort_by(.createdAt // .timestamp // .date // "")
      | last
      | (.snapshotId // .snapshotID // .id // .versionId // empty)
    ' "$list_file")
  fi
  [[ -n "$snap_id" ]] || fail_json "Snapshot creation returned no snapshotId" "" "$res_file"
  printf '%s\n' "$(jq -cn --arg id "$snap_id" '$id')" >> "$snapshots_file"
}

fetch_tree_nodes() {
  local tid=$1
  local out_file=$2
  local root_id=${3:-}
  local fields=${4:-}
  printf '[]\n' > "$out_file"
  local cursor=""
  local page_num=0
  local tree_path encoded_root encoded_fields encoded_cursor truncated next_cursor
  while ((page_num < 25)); do
    page_num=$((page_num + 1))
    tree_path="/study-sets/$tid/tree?limit=5000"
    if [[ -n "$root_id" ]]; then
      encoded_root=$(jq -rn --arg v "$root_id" '$v | @uri')
      tree_path="$tree_path&root=$encoded_root"
    fi
    if [[ -n "$fields" ]]; then
      encoded_fields=$(jq -rn --arg v "$fields" '$v | @uri')
      tree_path="$tree_path&fields=$encoded_fields"
    fi
    if [[ -n "$cursor" ]]; then
      encoded_cursor=$(jq -rn --arg v "$cursor" '$v | @uri')
      tree_path="$tree_path&cursor=$encoded_cursor"
    fi
    http_call GET "$tree_path" "$tmp_dir/tree-page.json"
    jq -s '.[0] + (.[1].nodes // [])' \
      "$out_file" "$tmp_dir/tree-page.json" \
      > "$tmp_dir/tree-nodes.tmp" && mv "$tmp_dir/tree-nodes.tmp" "$out_file"

    truncated=$(jq -r '.truncated // false' "$tmp_dir/tree-page.json")
    next_cursor=$(jq -r '.nextCursor // empty' "$tmp_dir/tree-page.json")
    if [[ "$truncated" != "true" || -z "$next_cursor" ]]; then
      break
    fi
    cursor=$next_cursor
  done
}

jq -e '
  type == "object"
  and (.sourceNoteId | type == "string" and length > 0)
  and ((has("reviewDeckId") | not) or .reviewDeckId == null or (.reviewDeckId | type == "string" and length > 0))
  and ((has("skipReviewDeck") | not) or .skipReviewDeck == null or (.skipReviewDeck | type == "boolean"))
  and ((has("inboxNoteId") | not) or .inboxNoteId == null or (.inboxNoteId | type == "string" and length > 0))
  and ((has("skipInbox") | not) or .skipInbox == null or (.skipInbox | type == "boolean"))
  and ((has("markSourceOrange") | not) or .markSourceOrange == null or (.markSourceOrange | type == "boolean"))
  and (.cards | type == "array" and length >= 1 and length <= 20)
  and all(.cards[];
    (.body | type == "string" and length > 0)
    and (.body | test("(?m)^#\\s") | not)
    and ((has("question") | not) or .question == null or (
      (.question | type == "string" and length > 0)
      and (.question | test("(?m)^#\\s") | not)
    ))
    and ((has("imageNoteIds") | not) or .imageNoteIds == null or (
      (.imageNoteIds | type == "array")
      and all(.imageNoteIds[]; type == "string" and length > 0)
    ))
    and ((has("skipReviewDeck") | not) or .skipReviewDeck == null or (.skipReviewDeck | type == "boolean"))
  )
' "$ir_file" >/dev/null || fail_json "IR must contain sourceNoteId, optional reviewDeckId/skipReviewDeck/inboxNoteId/skipInbox/markSourceOrange, and 1–20 cards with non-empty bodies (and optional non-empty question/skipReviewDeck); lines must not start with Markdown headings."

source_note=$(clean_note_id "$(jq -r '.sourceNoteId' "$ir_file")")
[[ -n "$source_note" ]] || fail_json "Invalid sourceNoteId in IR"
card_count=$(jq '.cards | length' "$ir_file")
front_count=$(jq '[.cards[] | select(.skipReviewDeck != true and ((.question // "") | length > 0))] | length' "$ir_file")
unskipped_card_count=$(jq '[.cards[] | select(.skipReviewDeck != true)] | length' "$ir_file")

ir_skip_review_deck=$(jq -r 'if .skipReviewDeck == true then 1 else 0 end' "$ir_file")
ir_skip_inbox=$(jq -r 'if .skipInbox == true then 1 else 0 end' "$ir_file")
ir_mark_source_orange=$(jq -r 'if .markSourceOrange == false then 0 else 1 end' "$ir_file")

skip_review_deck=$((skip_review_deck_arg || ir_skip_review_deck))
skip_inbox=$((skip_inbox_arg || ir_skip_inbox))
if ((skip_mark_orange_arg == 1 || ir_mark_source_orange == 0)); then
  mark_source_orange=0
else
  mark_source_orange=1
fi

if ((skip_review_deck == 1 && front_count > 0)); then
  fail_json "Cannot skip review deck when IR contains cards with custom question fronts"
fi
if ((skip_review_deck == 1)); then
  deck_sync_count=0
else
  deck_sync_count=$unskipped_card_count
fi
tree_only_count=$((card_count - deck_sync_count))
effective_skip_review_deck=$((skip_review_deck == 1 || deck_sync_count == 0 ? 1 : 0))

active_note=$source_note
active_step="read-source"

jq -n --arg id "$source_note" '{noteIds:[$id]}' > "$tmp_dir/source-request.json"
http_call POST "/notes/batch-get" "$tmp_dir/source-response.json" "$tmp_dir/source-request.json"
jq -e '.items[0].found == true' "$tmp_dir/source-response.json" >/dev/null \
  || fail_json "Source card was not found" "" "$tmp_dir/source-response.json"

topic_id=$(jq -r '.items[0].topicid // empty' "$tmp_dir/source-response.json")
book_id=$(jq -r '.items[0].sourceAnchor.bookmd5 // empty' "$tmp_dir/source-response.json")
source_page=$(jq -r '.items[0].sourceAnchor.page // empty' "$tmp_dir/source-response.json")
source_color_index=$(jq -r '.items[0].metadata.colorIndex // -1' "$tmp_dir/source-response.json")
[[ -n "$topic_id" ]] \
  || fail_json "Source card needs topicid" "" "$tmp_dir/source-response.json"
if [[ -n "$book_id" && -n "$source_page" ]]; then
  create_mode="bundle"
else
  create_mode="note_create"
fi

active_step="read-parent-metadata"
http_call GET "/notes/$source_note/comments" "$tmp_dir/source-comments.json"
metadata_text=$(jq -r '
  [
    .comments[]?
    | select(.text | test("- \\*Reference\\*(：|:)"))
    | .text
  ][0] // empty
' "$tmp_dir/source-comments.json")
[[ -n "$metadata_text" ]] \
  || fail_json "No parent metadata comment containing Reference was found" "" "$tmp_dir/source-comments.json"

active_step="read-palette"
http_call GET "/study-sets/$topic_id/note-palette" "$tmp_dir/palette.json"
study_set_title=$(jq -r '.title // empty' "$tmp_dir/palette.json")
color_json=$(jq -c '
  (if type == "array" then .
   elif (.colors? | type) == "array" then .colors
   elif (.palette? | type) == "array" then .palette
   else [] end)
  | map(select(.colorIndex == 1))[0] // empty
' "$tmp_dir/palette.json")
[[ -n "$color_json" ]] || fail_json "Palette has no colorIndex=1" "" "$tmp_dir/palette.json"
color_source=$(jq -r '.source // "unknown"' <<<"$color_json")
color_hex=$(jq -r '.baseColor.hex // empty' <<<"$color_json")
if [[ "$color_hex" != "#BEFFBE" ]]; then
  fail_json "colorIndex=1 is no longer the default light green ($color_hex)"
fi

orange_hex=$(jq -r '
  (if type == "array" then .
   elif (.colors? | type) == "array" then .colors
   elif (.palette? | type) == "array" then .palette
   else [] end)
  | map(select(.colorIndex == 8))[0].baseColor.hex // empty
' "$tmp_dir/palette.json")
if ((mark_source_orange == 1 && source_color_index == 0)); then
  if [[ "$orange_hex" != "#FF8000" ]]; then
    fail_json "colorIndex=8 is no longer the default orange ($orange_hex)" "" "$tmp_dir/palette.json"
  fi
fi

deck_id=""
deck_title=""
if ((effective_skip_review_deck == 0)); then
  active_step="resolve-review-deck"
  http_call GET "/decks" "$tmp_dir/decks.json"
  ir_deck_id=$(jq -r '.reviewDeckId // empty' "$ir_file")
  explicit_deck_id=${deck_id_arg:-$ir_deck_id}

  if [[ -n "$explicit_deck_id" ]]; then
    matched_deck=$(jq -c --arg id "$explicit_deck_id" '
      (.items // .decks // []) | map(select(.deckId == $id))
    ' "$tmp_dir/decks.json")
    match_count=$(jq 'length' <<<"$matched_deck")
    [[ "$match_count" -eq 1 ]] \
      || fail_json "Specified review deck '$explicit_deck_id' was not found" "" "$tmp_dir/decks.json"
    deck_id=$(jq -r '.[0].deckId' <<<"$matched_deck")
    deck_title=$(jq -r '.[0].title // ""' <<<"$matched_deck")
  else
    [[ -n "$study_set_title" ]] \
      || fail_json "Study set has no title to resolve a same-named review deck; pass --deck-id, reviewDeckId, or --skip-review-deck"
    matched_decks=$(jq -c --arg title "$study_set_title" '
      (.items // .decks // []) | map(select(.title == $title))
    ' "$tmp_dir/decks.json")
    match_count=$(jq 'length' <<<"$matched_decks")
    if [[ "$match_count" -eq 0 ]]; then
      fail_json "No review deck named '$study_set_title' was found; pass --deck-id, reviewDeckId, or --skip-review-deck" "" "$tmp_dir/decks.json"
    elif [[ "$match_count" -gt 1 ]]; then
      fail_json "Multiple review decks named '$study_set_title' exist ($match_count); pass --deck-id, reviewDeckId, or --skip-review-deck" "" "$tmp_dir/decks.json"
    fi
    deck_id=$(jq -r '.[0].deckId' <<<"$matched_decks")
    deck_title=$(jq -r '.[0].title // ""' <<<"$matched_decks")
  fi
fi

inbox_note_id=""
inbox_topic_id=""
inbox_study_set_title=""
inbox_card_title=""
if ((skip_inbox == 0)); then
  active_step="resolve-inbox"
  http_call GET "/library/study-sets" "$tmp_dir/study-sets.json"
  ir_inbox_raw=$(jq -r '.inboxNoteId // empty' "$ir_file")
  ir_inbox_id=""
  if [[ -n "$ir_inbox_raw" ]]; then
    ir_inbox_id=$(clean_note_id "$ir_inbox_raw")
  fi
  explicit_inbox_id=${inbox_note_arg:-$ir_inbox_id}

  if [[ -n "$explicit_inbox_id" ]]; then
    inbox_note_id=$explicit_inbox_id
  else
    inbox_ss_matches=$(jq -c --arg title "$inbox_study_set" '[(.items // [])[] | select(.title == $title)]' "$tmp_dir/study-sets.json")
    inbox_ss_count=$(jq 'length' <<<"$inbox_ss_matches")
    if [[ "$inbox_ss_count" -eq 0 ]]; then
      fail_json "Inbox study set '$inbox_study_set' was not found; pass --inbox-note, inboxNoteId, or --skip-inbox" "" "$tmp_dir/study-sets.json"
    elif [[ "$inbox_ss_count" -gt 1 ]]; then
      fail_json "Multiple study sets named '$inbox_study_set' exist ($inbox_ss_count); pass --inbox-note, inboxNoteId, or --skip-inbox" "" "$tmp_dir/study-sets.json"
    fi
    resolved_ss_tid=$(jq -r '.[0].topicid' <<<"$inbox_ss_matches")
    fetch_tree_nodes "$resolved_ss_tid" "$tmp_dir/inbox-resolve-tree.json"
    inbox_matches=$(jq -c --arg title "$inbox_title" '
      [.[] | select((.parent == null or .parent == "") and .title == $title)]
    ' "$tmp_dir/inbox-resolve-tree.json")
    inbox_match_count=$(jq 'length' <<<"$inbox_matches")
    if [[ "$inbox_match_count" -eq 0 ]]; then
      fail_json "No top-level '$inbox_title' note found in '$inbox_study_set'; pass --inbox-note, inboxNoteId, or --skip-inbox" "" "$tmp_dir/inbox-resolve-tree.json"
    elif [[ "$inbox_match_count" -gt 1 ]]; then
      fail_json "Multiple top-level '$inbox_title' notes found in '$inbox_study_set' ($inbox_match_count); pass --inbox-note, inboxNoteId, or --skip-inbox" "" "$tmp_dir/inbox-resolve-tree.json"
    fi
    inbox_note_id=$(jq -r '.[0].noteid' <<<"$inbox_matches")
  fi

  jq -n --arg id "$inbox_note_id" '{noteIds:[$id], includeComments:false, includeParts:false}' > "$tmp_dir/inbox-check-req.json"
  http_call POST "/notes/batch-get" "$tmp_dir/inbox-check-res.json" "$tmp_dir/inbox-check-req.json"
  jq -e '.items[0].found == true and ((.items[0].hidden // false) | not) and ((.items[0].flashcard // false) | not)' "$tmp_dir/inbox-check-res.json" >/dev/null \
    || fail_json "Target Inbox note '$inbox_note_id' was not found or is hidden/flashcard" "" "$tmp_dir/inbox-check-res.json"

  inbox_topic_id=$(jq -r '.items[0].topicid // empty' "$tmp_dir/inbox-check-res.json")
  [[ -n "$inbox_topic_id" ]] || fail_json "Target Inbox note '$inbox_note_id' has no topicid" "" "$tmp_dir/inbox-check-res.json"
  inbox_card_title=$(jq -r '.items[0].title // .items[0].preview // ""' "$tmp_dir/inbox-check-res.json")
  inbox_study_set_title=$(jq -r --arg tid "$inbox_topic_id" '(.items // []) | map(select(.topicid == $tid))[0].title // ""' "$tmp_dir/study-sets.json")
fi

if ((mark_source_orange == 0)); then
  dry_source_action="skip"
  dry_source_target=$source_color_index
elif [[ "$source_color_index" -eq 8 ]]; then
  dry_source_action="already_orange"
  dry_source_target=8
elif [[ "$source_color_index" -eq 0 ]]; then
  dry_source_action="mark_orange"
  dry_source_target=8
else
  dry_source_action="skip_non_yellow"
  dry_source_target=$source_color_index
fi

if ((dry_run)); then
  jq -n \
    --arg sourceNoteId "$source_note" \
    --arg topicId "$topic_id" \
    --arg studySetTitle "$study_set_title" \
    --arg bookmd5 "$book_id" \
    --arg page "$source_page" \
    --arg createMode "$create_mode" \
    --argjson cardCount "$card_count" \
    --argjson deckSyncCount "$deck_sync_count" \
    --argjson treeOnlyCount "$tree_only_count" \
    --argjson frontCount "$front_count" \
    --argjson skipReviewDeck "$effective_skip_review_deck" \
    --argjson skipInbox "$skip_inbox" \
    --arg paletteSource "$color_source" \
    --arg colorHex "$color_hex" \
    --arg orangeHex "$orange_hex" \
    --arg deckId "$deck_id" \
    --arg deckTitle "$deck_title" \
    --arg inboxNoteId "$inbox_note_id" \
    --arg inboxTopicId "$inbox_topic_id" \
    --arg inboxStudySetTitle "$inbox_study_set_title" \
    --arg inboxTitle "$inbox_card_title" \
    --argjson currentCi "$source_color_index" \
    --argjson targetCi "$dry_source_target" \
    --arg srcAction "$dry_source_action" \
    '{
      ok:true,
      dryRun:true,
      verified:false,
      sourceNoteId:$sourceNoteId,
      topicId:$topicId,
      studySetTitle:$studySetTitle,
      bookmd5:(if $bookmd5 == "" then null else $bookmd5 end),
      page:(if $page == "" then null else ($page | tonumber) end),
      createMode:$createMode,
      cardCount:$cardCount,
      deckSyncCount:$deckSyncCount,
      treeOnlyCount:$treeOnlyCount,
      frontCount:$frontCount,
      presentation:{colorIndex:1,fillIndex:1,paletteSource:$paletteSource,colorHex:$colorHex,orangeHex:$orangeHex},
      parentMetadataFound:true,
      reviewDeck:(if $skipReviewDeck == 1 then null else {deckId:$deckId,title:$deckTitle} end),
      inboxTarget:(if $skipInbox == 1 then null else {noteid:$inboxNoteId,topicid:$inboxTopicId,studySetTitle:$inboxStudySetTitle,title:$inboxTitle} end),
      sourceColor:{currentColorIndex:$currentCi,targetColorIndex:$targetCi,action:$srcAction}
    }'
  exit 0
fi

if [[ "$create_mode" == "bundle" ]]; then
  index=0
  while IFS= read -r card_json; do
    index=$((index + 1))
    active_step="create-card-$index"
    active_note=""
    active_bundle=""

    jq -j '.body' <<<"$card_json" > "$tmp_dir/body.md"
    temp_title="原子卡临时标题-$index-$(date +%s)"
    bundle_title="当前摘录原子卡-$index"

    jq -n \
      --arg topicid "$topic_id" \
      --arg bookmd5 "$book_id" \
      --argjson page "$source_page" \
      --arg title "$bundle_title" \
      '{
        topicid:$topicid,
        bookmd5:$bookmd5,
        segments:[{startPage:$page,endPage:$page,title:$title}],
        preset:"exam-general",
        anchorMode:"page_text",
        title:$title,
        cardStyle:{defaultFillIndex:1},
        async:false
      }' > "$tmp_dir/prepare-request.json"

    http_call POST "/bundles/prepare" "$tmp_dir/prepare-response.json" "$tmp_dir/prepare-request.json"
    active_bundle=$(jq -r '.bundleId // empty' "$tmp_dir/prepare-response.json")
    [[ -n "$active_bundle" ]] || fail_json "prepare returned no bundleId" "" "$tmp_dir/prepare-response.json"

    {
      printf '# %s\n' "$temp_title"
      printf '[style: colorIndex=1 fillIndex=1]\n\n'
      cat "$tmp_dir/body.md"
      printf '\n'
    } > "$tmp_dir/result.md"

    jq -n \
      --arg targetParentNoteId "$source_note" \
      --rawfile resultMarkdown "$tmp_dir/result.md" \
      '{targetParentNoteId:$targetParentNoteId,resultMarkdown:$resultMarkdown}' \
      > "$tmp_dir/submit-request.json"

    active_step="import-card-$index"
    http_call POST "/bundles/$active_bundle/submit" "$tmp_dir/submit-response.json" "$tmp_dir/submit-request.json"
    note_id=$(jq -r '.rootNoteId // empty' "$tmp_dir/submit-response.json")
    actual_temp_title=$(jq -r '.receipt[0].title // empty' "$tmp_dir/submit-response.json")
    snapshot_id=$(jq -r '.preImportSnapshotId // empty' "$tmp_dir/submit-response.json")
    [[ -n "$note_id" ]] || fail_json "submit returned no rootNoteId" "" "$tmp_dir/submit-response.json"
    active_note=$note_id
    [[ -n "$actual_temp_title" ]] || fail_json "Imported card has no temporary title to clear" "" "$tmp_dir/submit-response.json"
    [[ -n "$snapshot_id" ]] && printf '%s\n' "$(jq -cn --arg id "$snapshot_id" '$id')" >> "$snapshots_file"

    title_prefix=$(jq -nr --arg value "$actual_temp_title" '$value[0:32]')
    image_urls_json=$(jq -c '
      [
        (.imageNoteIds // [])[]
        | sub("^marginnote4app://note/"; "")
        | split("?")[0]
        | split("#")[0]
        | split("/")[0]
        | select(length > 0)
        | "marginnote4app://note/" + .
      ]
      | reduce .[] as $u ([]; if index($u) == null then . + [$u] else . end)
    ' <<<"$card_json")
    image_count=$(jq 'length' <<<"$image_urls_json")

    active_step="finalize-card-$index"
    jq -n \
      --arg expectedPrefix "$title_prefix" \
      --arg comment "$metadata_text" \
      --argjson imageUrls "$image_urls_json" \
      '{
        ops: (
          [{op:"setTitle",text:"",expectedPrefix:$expectedPrefix}]
          + ($imageUrls | map({op:"appendComment",text:.}))
          + [{op:"appendComment",text:$comment}]
        ),
        confirm:true
      }' > "$tmp_dir/edit-request.json"
    http_call POST "/notes/$note_id/edits" "$tmp_dir/edit-response.json" "$tmp_dir/edit-request.json"

    jq -cn \
      --arg noteid "$note_id" \
      --arg body "$(jq -j '.body' <<<"$card_json")" \
      --arg question "$(jq -j '.question // ""' <<<"$card_json")" \
      --argjson imageCount "$image_count" \
      --argjson skipReviewDeck "$(jq -r 'if .skipReviewDeck == true then true else false end' <<<"$card_json")" \
      '{noteid:$noteid,body:$body,question:$question,imageCount:$imageCount,skipReviewDeck:$skipReviewDeck}' >> "$expected_file"
    jq -cn \
      --arg noteid "$note_id" \
      --argjson index "$index" \
      '{index:$index,noteid:$noteid,status:"created"}' >> "$results_file"
  done < <(jq -c '.cards[]' "$ir_file")
else
  active_step="snapshot-source-study-set"
  active_note=""
  active_bundle=""
  create_snapshot "$topic_id" "mn-distill 创建无页码原子卡前"

  active_step="create-cards-batch"
  jq \
    --arg topicid "$topic_id" \
    --arg parentNoteId "$source_note" \
    '{
      topicid:$topicid,
      cards:[
        .cards[]
        | {
            parentNoteId:$parentNoteId,
            text:.body,
            colorIndex:1,
            fillIndex:1
          }
      ],
      confirm:true
    }' "$ir_file" > "$tmp_dir/create-batch-request.json"
  http_call POST "/notes/create" "$tmp_dir/create-batch-response.json" "$tmp_dir/create-batch-request.json"

  created_count=$(jq '.created | length' "$tmp_dir/create-batch-response.json")
  [[ "$created_count" -eq "$card_count" ]] \
    || fail_json "notes/create returned $created_count cards, expected $card_count" "" "$tmp_dir/create-batch-response.json"

  index=0
  while IFS= read -r card_json; do
    index=$((index + 1))
    note_id=$(jq -r --argjson i "$((index - 1))" '.created[$i].noteid // empty' "$tmp_dir/create-batch-response.json")
    [[ -n "$note_id" ]] || fail_json "notes/create missing noteid for card $index" "" "$tmp_dir/create-batch-response.json"
    active_note=$note_id

    card_body=$(jq -j '.body' <<<"$card_json")
    body_prefix=$(jq -nr --arg value "$card_body" '$value[0:32]')

    active_step="format-card-$index"
    jq -n \
      --arg text "$card_body" \
      --arg expectedPrefix "$body_prefix" \
      '{text:$text, expectedPrefix:$expectedPrefix, markdown:true, confirm:true}' \
      > "$tmp_dir/text-format-request.json"
    http_call POST "/notes/$note_id/text" "$tmp_dir/text-format-response.json" "$tmp_dir/text-format-request.json"

    image_urls_json=$(jq -c '
      [
        (.imageNoteIds // [])[]
        | sub("^marginnote4app://note/"; "")
        | split("?")[0]
        | split("#")[0]
        | split("/")[0]
        | select(length > 0)
        | "marginnote4app://note/" + .
      ]
      | reduce .[] as $u ([]; if index($u) == null then . + [$u] else . end)
    ' <<<"$card_json")
    image_count=$(jq 'length' <<<"$image_urls_json")

    active_step="finalize-card-$index"
    while IFS= read -r img_url; do
      [[ -n "$img_url" ]] || continue
      jq -n --arg text "$img_url" '{text:$text, confirm:true}' > "$tmp_dir/comment-img-request.json"
      http_call POST "/notes/$note_id/comments" "$tmp_dir/comment-img-response.json" "$tmp_dir/comment-img-request.json"
    done < <(jq -r '.[]' <<<"$image_urls_json")

    jq -n --arg text "$metadata_text" '{text:$text, format:"markdown", confirm:true}' > "$tmp_dir/comment-meta-request.json"
    http_call POST "/notes/$note_id/comments" "$tmp_dir/comment-meta-response.json" "$tmp_dir/comment-meta-request.json"

    jq -cn \
      --arg noteid "$note_id" \
      --arg body "$card_body" \
      --arg question "$(jq -j '.question // ""' <<<"$card_json")" \
      --argjson imageCount "$image_count" \
      --argjson skipReviewDeck "$(jq -r 'if .skipReviewDeck == true then true else false end' <<<"$card_json")" \
      '{noteid:$noteid,body:$body,question:$question,imageCount:$imageCount,skipReviewDeck:$skipReviewDeck}' >> "$expected_file"
    jq -cn \
      --arg noteid "$note_id" \
      --argjson index "$index" \
      '{index:$index,noteid:$noteid,status:"created"}' >> "$results_file"
  done < <(jq -c '.cards[]' "$ir_file")
fi

active_step="verify"
active_note=""
jq -s '{noteIds:map(.noteid)}' "$expected_file" > "$tmp_dir/verify-batch-request.json"
http_call POST "/notes/batch-get" "$tmp_dir/verify-batch.json" "$tmp_dir/verify-batch-request.json"
http_call GET "/study-sets/$topic_id/tree?root=$source_note&fields=metadata&limit=5000" "$tmp_dir/verify-tree.json"

if ! verification=$(jq -nc \
  --arg sourceNoteId "$source_note" \
  --arg metadata "$metadata_text" \
  --slurpfile expected "$expected_file" \
  --slurpfile actual "$tmp_dir/verify-batch.json" \
  --slurpfile tree "$tmp_dir/verify-tree.json" \
  '
  [
    $expected[] as $e
    | ($actual[0].items[]? | select(.noteid == $e.noteid)) as $a
    | ($tree[0].nodes[]? | select(.noteid == $e.noteid)) as $t
    | [$a.texts[]? | select(.index != 0)] as $non_body
    | ([$non_body[] | select(.text == $metadata) | .index][0] // -1) as $meta_idx
    | ($e.imageCount // 0) as $img_cnt
    | {
        noteid:$e.noteid,
        checks:{
          found:($a.found == true),
          body:((($a.texts[0].text // "") | sub("\\n+$";"")) == (($e.body) | sub("\\n+$";""))),
          titleEmpty:($a.title == ""),
          lightGreen:($a.metadata.colorIndex == 1 and $a.metadata.fillIndex == 1),
          metadataComment:any($a.texts[]?; .text == $metadata),
          onlyMetadataComment:(if $img_cnt == 0 then (($non_body | length) == 1) else (($non_body | length) == (1 + $img_cnt)) end),
          imagesAboveMetadata:(if $img_cnt == 0 then true else ($meta_idx > 0 and (($non_body | length) == (1 + $img_cnt)) and all($non_body[] | select(.text != $metadata); .index < $meta_idx)) end),
          directChild:($t.parent == $sourceNoteId and $t.depth == 1),
          leaf:($t.childCount == 0)
        }
      }
    | .valid = (.checks | all(.[]; . == true))
  ]
' ); then
  fail_json "Verification query failed"
fi

[[ -n "$verification" ]] || fail_json "Verification query returned no results"

verified_count=$(jq '[.[] | select(.valid == true)] | length' <<<"$verification")
if [[ "$verified_count" -ne "$card_count" ]]; then
  jq -n \
    --argjson cards "$verification" \
    --argjson partial "$(compact_json)" \
    --argjson snapshots "$(compact_snapshots)" \
    '{
      ok:false,
      verified:false,
      failedStep:"verify",
      message:"One or more cards failed presentation or topology verification",
      verification:$cards,
      partialCards:$partial,
      snapshots:$snapshots
    }'
  exit 1
fi

deck_verification='[]'
if ((effective_skip_review_deck == 0)); then
  active_step="snapshot-review-deck"
  create_snapshot "$deck_id" "mn-distill 同步复习卡前"

  active_step="sync-review-deck"
  jq -s '
    {
      cards: [
        .[]
        | select(.skipReviewDeck != true)
        | if (.question // "") != "" then
            {sourceNoteId:.noteid, question:.question}
          else
            {sourceNoteId:.noteid}
          end
      ],
      confirm: true
    }
  ' "$expected_file" > "$tmp_dir/deck-add-request.json"
  http_call POST "/decks/$deck_id/cards" "$tmp_dir/deck-add-response.json" "$tmp_dir/deck-add-request.json"

  active_step="verify-review-deck"
  http_call GET "/decks/$deck_id/cards" "$tmp_dir/deck-cards.json"
  jq -nc \
    --slurpfile expected "$expected_file" \
    --slurpfile deck "$tmp_dir/deck-cards.json" \
    '
    {
      noteIds: [
        $expected[] | select(.skipReviewDeck != true) | . as $e
        | ($deck[0].items[]? | select(.sourceNoteId == $e.noteid) | .cardNoteId)
        | select(. != null and . != "")
      ] | unique
    }
  ' > "$tmp_dir/front-batch-request.json"

  front_note_ids_len=$(jq '.noteIds | length' "$tmp_dir/front-batch-request.json")
  if ((front_note_ids_len > 0)); then
    http_call POST "/notes/batch-get" "$tmp_dir/front-batch.json" "$tmp_dir/front-batch-request.json"
  else
    printf '{"items":[]}\n' > "$tmp_dir/front-batch.json"
  fi

  if ! deck_verification=$(jq -nc \
    --slurpfile expected "$expected_file" \
    --slurpfile deck "$tmp_dir/deck-cards.json" \
    --slurpfile fronts "$tmp_dir/front-batch.json" \
    '
    def norm: gsub("\r"; "") | sub("\\n+$"; "") | gsub("\\{\\{|\\}\\}|\\*\\*"; "");
    [
      $expected[] | select(.skipReviewDeck != true) | . as $e
      | ($deck[0].items[]? | select(.sourceNoteId == $e.noteid)) as $d
      | (if $d and ($d.cardNoteId // "") != "" then ($fronts[0].items[]? | select(.noteid == $d.cardNoteId)) else null end) as $f
      | (($e.question // "") != "") as $is_custom
      | ($e.question | norm) as $eq
      | (
          {
            inDeck:($d != null),
            sourceAlive:(($d.sourceAlive // false) == true),
            frontFound:(($f.found // false) == true)
          }
          + (if $is_custom then {
              questionMatch:(
                $f != null and (
                  any($f.texts[]?; ((.text // "") | norm) == $eq)
                  or ((($f.preview // "") | norm) == $eq)
                )
              )
            } else {} end)
        ) as $checks
      | {
          sourceNoteId:$e.noteid,
          cardNoteId:($d.cardNoteId // null),
          mode:(if $is_custom then "custom_text" else "automatic" end),
          checks:$checks,
          valid:($checks | all(.[]; . == true))
        }
    ]
  ' ); then
    fail_json "Review deck verification query failed"
  fi

  deck_verified_count=$(jq '[.[] | select(.valid == true)] | length' <<<"$deck_verification")
  if [[ "$deck_verified_count" -ne "$deck_sync_count" ]]; then
    jq -n \
      --argjson reviewDeck "$(jq -cn --arg deckId "$deck_id" --arg title "$deck_title" '{deckId:$deckId,title:$title}')" \
      --argjson verification "$verification" \
      --argjson deckVerification "$deck_verification" \
      --argjson partial "$(compact_json)" \
      --argjson snapshots "$(compact_snapshots)" \
      '{
        ok:false,
        verified:false,
        failedStep:"verify-review-deck",
        message:"One or more review cards failed deck verification",
        reviewDeck:$reviewDeck,
        verification:$verification,
        deckVerification:$deckVerification,
        partialCards:$partial,
        snapshots:$snapshots
      }'
    exit 1
  fi
fi

inbox_verification='[]'
if ((skip_inbox == 0)); then
  active_step="snapshot-inbox"
  create_snapshot "$inbox_topic_id" "mn-distill 挂载 Inbox 引用卡前"

  active_step="read-inbox-before"
  fetch_tree_nodes "$inbox_topic_id" "$tmp_dir/inbox-before.json" "$inbox_note_id" "metadata"

  active_step="copy-to-inbox"
  jq -s --arg target "$inbox_note_id" '
    {
      noteIds: [.[].noteid],
      targetParentNoteId: $target,
      mode: "reference",
      confirm: true
    }
  ' "$expected_file" > "$tmp_dir/inbox-copy-req.json"
  http_call POST "/notes/copy" "$tmp_dir/inbox-copy-res.json" "$tmp_dir/inbox-copy-req.json"
  jq -e '.persisted == true' "$tmp_dir/inbox-copy-res.json" >/dev/null \
    || fail_json "Copy to Inbox did not return persisted:true" "" "$tmp_dir/inbox-copy-res.json"

  active_step="verify-inbox"
  fetch_tree_nodes "$inbox_topic_id" "$tmp_dir/inbox-after.json" "$inbox_note_id" "metadata"
  jq -nc \
    --arg inboxId "$inbox_note_id" \
    --slurpfile before "$tmp_dir/inbox-before.json" \
    --slurpfile after "$tmp_dir/inbox-after.json" \
    '
    ([ $before[0][]? | select(.parent == $inboxId) | .noteid ]) as $before_ids
    | ([ $after[0][]? | select(.parent == $inboxId) | .noteid ]) as $after_ids
    | {noteIds: ($after_ids - $before_ids)}
    ' > "$tmp_dir/inbox-new-ids.json"

  inbox_new_len=$(jq '.noteIds | length' "$tmp_dir/inbox-new-ids.json")
  if ((inbox_new_len > 0)); then
    http_call POST "/notes/batch-get" "$tmp_dir/inbox-batch.json" "$tmp_dir/inbox-new-ids.json"
  else
    printf '{"items":[]}\n' > "$tmp_dir/inbox-batch.json"
  fi

  if ! inbox_verification=$(jq -nc \
    --arg inboxId "$inbox_note_id" \
    --slurpfile expected "$expected_file" \
    --slurpfile batch "$tmp_dir/inbox-batch.json" \
    --slurpfile after "$tmp_dir/inbox-after.json" \
    '
    [
      $expected[] as $e
      | ([
          $batch[0].items[]?
          | select(
              .found == true
              and (.reference.isReference // false) == true
              and .reference.sourceNoteId == $e.noteid
            )
        ][0] // null) as $r
      | (if $r != null then ($after[0][]? | select(.noteid == $r.noteid)) else null end) as $t
      | {
          sourceNoteId: $e.noteid,
          refNoteId: ($r.noteid // null),
          checks: {
            inInbox: ($t != null and $t.parent == $inboxId and $t.depth == 1),
            isReference: (($r.reference.isReference // false) == true),
            sourceMatch: (($r.reference.sourceNoteId // "") == $e.noteid),
            lightGreen: (($r.metadata.colorIndex // -1) == 1)
          }
        }
      | .valid = (.checks | all(.[]; . == true))
    ]
    ' ); then
    fail_json "Inbox reference verification query failed"
  fi

  inbox_verified_count=$(jq '[.[] | select(.valid == true)] | length' <<<"$inbox_verification")
  if [[ "$inbox_verified_count" -ne "$card_count" ]]; then
    jq -n \
      --argjson inboxTarget "$(jq -cn --arg noteid "$inbox_note_id" --arg topicid "$inbox_topic_id" --arg studySetTitle "$inbox_study_set_title" --arg title "$inbox_card_title" '{noteid:$noteid,topicid:$topicid,studySetTitle:$studySetTitle,title:$title}')" \
      --argjson verification "$verification" \
      --argjson deckVerification "$deck_verification" \
      --argjson inboxVerification "$inbox_verification" \
      --argjson partial "$(compact_json)" \
      --argjson snapshots "$(compact_snapshots)" \
      '{
        ok:false,
        verified:false,
        failedStep:"verify-inbox",
        message:"One or more Inbox reference cards failed verification",
        inboxTarget:$inboxTarget,
        verification:$verification,
        deckVerification:$deckVerification,
        inboxVerification:$inboxVerification,
        partialCards:$partial,
        snapshots:$snapshots
      }'
    exit 1
  fi
fi

if ((mark_source_orange == 0)); then
  source_color_transition=$(jq -nc --argjson ci "$source_color_index" '{action:"skipped",beforeColorIndex:$ci,afterColorIndex:$ci,valid:true}')
elif [[ "$source_color_index" -eq 8 ]]; then
  source_color_transition=$(jq -nc '{action:"already_orange",beforeColorIndex:8,afterColorIndex:8,valid:true}')
elif [[ "$source_color_index" -ne 0 ]]; then
  source_color_transition=$(jq -nc --argjson ci "$source_color_index" '{action:"skipped_non_yellow",beforeColorIndex:$ci,afterColorIndex:$ci,valid:true}')
else
  active_step="mark-source-orange"
  active_note=$source_note
  jq -n --arg id "$source_note" '{noteIds:[$id], patch:{colorIndex:8}, confirm:true}' > "$tmp_dir/orange-req.json"
  http_call POST "/notes/metadata" "$tmp_dir/orange-res.json" "$tmp_dir/orange-req.json"
  jq -e '.persisted == true' "$tmp_dir/orange-res.json" >/dev/null \
    || fail_json "Source card color transition did not return persisted:true" "" "$tmp_dir/orange-res.json"

  active_step="verify-source-orange"
  jq -n --arg id "$source_note" '{noteIds:[$id]}' > "$tmp_dir/orange-verify-req.json"
  http_call POST "/notes/batch-get" "$tmp_dir/orange-verify-res.json" "$tmp_dir/orange-verify-req.json"
  after_ci=$(jq -r '.items[0].metadata.colorIndex // -1' "$tmp_dir/orange-verify-res.json")
  if [[ "$after_ci" -ne 8 ]]; then
    jq -n \
      --arg sourceNoteId "$source_note" \
      --argjson afterCi "$after_ci" \
      --argjson verification "$verification" \
      --argjson deckVerification "$deck_verification" \
      --argjson inboxVerification "$inbox_verification" \
      --argjson partial "$(compact_json)" \
      --argjson snapshots "$(compact_snapshots)" \
      '{
        ok:false,
        verified:false,
        failedStep:"verify-source-orange",
        message:"Source card colorIndex did not verify as 8 after metadata patch",
        sourceColorTransition:{action:"marked_orange",beforeColorIndex:0,afterColorIndex:$afterCi,persisted:true,valid:false},
        verification:$verification,
        deckVerification:$deckVerification,
        inboxVerification:$inboxVerification,
        partialCards:$partial,
        snapshots:$snapshots
      }'
    exit 1
  fi
  source_color_transition=$(jq -nc '{action:"marked_orange",beforeColorIndex:0,afterColorIndex:8,persisted:true,valid:true}')
fi
active_note=""

jq -n \
  --arg sourceNoteId "$source_note" \
  --arg createMode "$create_mode" \
  --argjson skipReviewDeck "$effective_skip_review_deck" \
  --argjson deckSyncCount "$deck_sync_count" \
  --argjson treeOnlyCount "$tree_only_count" \
  --arg deckId "$deck_id" \
  --arg deckTitle "$deck_title" \
  --argjson skipInbox "$skip_inbox" \
  --arg inboxNoteId "$inbox_note_id" \
  --arg inboxTopicId "$inbox_topic_id" \
  --arg inboxStudySetTitle "$inbox_study_set_title" \
  --arg inboxTitle "$inbox_card_title" \
  --argjson cards "$(compact_json)" \
  --argjson verification "$verification" \
  --argjson deckVerification "$deck_verification" \
  --argjson inboxVerification "$inbox_verification" \
  --argjson sourceColorTransition "$source_color_transition" \
  --argjson snapshots "$(compact_snapshots)" \
  '{
    ok:true,
    verified:true,
    sourceNoteId:$sourceNoteId,
    createMode:$createMode,
    deckSyncCount:$deckSyncCount,
    treeOnlyCount:$treeOnlyCount,
    reviewDeck:(if $skipReviewDeck == 1 then null else {deckId:$deckId,title:$deckTitle} end),
    inboxTarget:(if $skipInbox == 1 then null else {noteid:$inboxNoteId,topicid:$inboxTopicId,studySetTitle:$inboxStudySetTitle,title:$inboxTitle} end),
    cards:$cards,
    verification:$verification,
    deckVerification:$deckVerification,
    inboxVerification:$inboxVerification,
    sourceColorTransition:$sourceColorTransition,
    snapshots:$snapshots
  }'
