#!/bin/bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: preflight-note.sh [--note <noteId_or_url> ...] [--parent <parentNoteId_or_url> ...] [--inbox-note <noteId_or_url>] [--inbox-study-set <title>] [--inbox-title <title>] [--out <path>] [--compact]

Reads existing mn-bridge base/token and performs a read-only preflight check for
one or more MarginNote source cards (anchor, tree context & siblings, excerpts,
Reference/Section/Topic metadata, suspicious OCR chars, light-green/orange palette,
source card color, same-named review deck status, and target Inbox node). When
--parent is given, discovers all direct light-yellow (colorIndex=0) child cards
under the specified parent node(s). Prints one compact JSON report.
EOF
}

clean_note_id() {
  local cleaned=$1
  cleaned=${cleaned#marginnote4app://note/}
  cleaned=${cleaned%%[?#]*}
  cleaned=${cleaned%%/*}
  printf '%s' "$cleaned"
}

declare -a raw_notes=()
declare -a raw_parents=()
inbox_note_arg=""
inbox_study_set="知识树"
inbox_title="inbox"
out_path=""
compact_stdout=0
while (($#)); do
  case "$1" in
    --note)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      raw_notes+=("$2")
      shift 2
      ;;
    --parent)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      raw_parents+=("$2")
      shift 2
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
    --out)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      out_path=$2
      shift 2
      ;;
    --compact)
      compact_stdout=1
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

[[ ${#raw_notes[@]} -gt 0 || ${#raw_parents[@]} -gt 0 ]] || { usage >&2; exit 2; }
command -v curl >/dev/null || { printf 'curl is required\n' >&2; exit 2; }
command -v jq >/dev/null || { printf 'jq is required\n' >&2; exit 2; }

declare -a note_ids=()
for item in ${raw_notes[@]+"${raw_notes[@]}"}; do
  cleaned=$(clean_note_id "$item")
  [[ -n "$cleaned" ]] || continue
  note_ids+=("$cleaned")
done

declare -a parent_ids=()
for item in ${raw_parents[@]+"${raw_parents[@]}"}; do
  cleaned=$(clean_note_id "$item")
  [[ -n "$cleaned" ]] || continue
  parent_ids+=("$cleaned")
done

[[ ${#note_ids[@]} -gt 0 || ${#parent_ids[@]} -gt 0 ]] || { printf 'No valid note or parent IDs provided\n' >&2; exit 2; }

config_dir=${MN_BRIDGE_CONFIG_DIR:-"$HOME/.config/mn-bridge"}
base=$(tr -d '\r\n' < "$config_dir/base")
token=$(tr -d '\r\n' < "$config_dir/token")
base=${base%/}
[[ -n "$base" && -n "$token" ]] || { printf 'mn-bridge base/token is unavailable\n' >&2; exit 2; }

tmp_dir=$(mktemp -d "${TMPDIR:-/tmp}/mn-preflight.XXXXXX")
trap 'rm -rf -- "$tmp_dir"' EXIT

fail_json() {
  local message=$1
  local step=$2
  local http_code=${3:-}
  local response_file=${4:-}
  local error='{}'
  if [[ -n "$response_file" && -s "$response_file" ]]; then
    error=$(jq -c '.error // {code:"HTTP_ERROR",raw:.}' "$response_file" 2>/dev/null || printf '{}')
  fi
  jq -n \
    --arg message "$message" \
    --arg step "$step" \
    --arg httpCode "$http_code" \
    --argjson error "$error" \
    '{
      ok:false,
      failedStep:$step,
      message:$message,
      httpCode:(if $httpCode == "" then null else ($httpCode|tonumber) end),
      error:(if $error == {} then null else $error end)
    }'
  exit 1
}

http_call() {
  local step=$1
  local method=$2
  local path=$3
  local output=$4
  local body=${5:-}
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
  code=$(curl "${args[@]}") || fail_json "Network request failed" "$step" "" "$output"
  if [[ "$code" -lt 200 || "$code" -ge 300 ]]; then
    fail_json "MarginNote API rejected the request" "$step" "$code" "$output"
  fi
}

fetch_study_set_tree() {
  local tid=$1
  local out_file=$2
  printf '[]\n' > "$out_file"
  local cursor=""
  local page_num=0
  local tree_path encoded_cursor truncated next_cursor
  while ((page_num < 25)); do
    page_num=$((page_num + 1))
    tree_path="/study-sets/$tid/tree?limit=5000"
    if [[ -n "$cursor" ]]; then
      encoded_cursor=$(jq -rn --arg v "$cursor" '$v | @uri')
      tree_path="$tree_path&cursor=$encoded_cursor"
    fi
    http_call "read-tree" GET "$tree_path" "$tmp_dir/tree-page.json"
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

if [[ ${#parent_ids[@]} -gt 0 ]]; then
  jq -n --args '$ARGS.positional' "${parent_ids[@]}" > "$tmp_dir/parent-ids.json"
  jq '{noteIds: ., includeComments: false, includeParts: false}' "$tmp_dir/parent-ids.json" > "$tmp_dir/parent-batch-req.json"
  http_call "discover-parents" POST "/notes/batch-get" "$tmp_dir/parent-batch-res.json" "$tmp_dir/parent-batch-req.json"

  declare -a candidate_child_ids=()
  while IFS= read -r p_info; do
    [[ -n "$p_info" ]] || continue
    p_id=$(jq -r '.noteid' <<<"$p_info")
    p_tid=$(jq -r '.topicid // empty' <<<"$p_info")
    [[ -n "$p_tid" ]] || fail_json "Parent note not found or missing topicid: $p_id" "discover-children"
    if [[ ! -f "$tmp_dir/tree-nodes-$p_tid.json" ]]; then
      fetch_study_set_tree "$p_tid" "$tmp_dir/tree-nodes-$p_tid.json"
    fi
    while IFS= read -r cid; do
      [[ -n "$cid" ]] || continue
      candidate_child_ids+=("$cid")
    done < <(jq -r --arg pid "$p_id" '.[] | select(.parent == $pid) | .noteid' "$tmp_dir/tree-nodes-$p_tid.json")
  done < <(jq -c '.items[]? | select(.found == true)' "$tmp_dir/parent-batch-res.json")

  if [[ ${#candidate_child_ids[@]} -gt 0 ]]; then
    jq -n --args '$ARGS.positional' ${candidate_child_ids[@]+"${candidate_child_ids[@]}"} > "$tmp_dir/cand-child-ids.json"
    jq '{noteIds: ., includeComments: false, includeParts: false}' "$tmp_dir/cand-child-ids.json" > "$tmp_dir/cand-child-req.json"
    http_call "discover-children-colors" POST "/notes/batch-get" "$tmp_dir/cand-child-res.json" "$tmp_dir/cand-child-req.json"
    while IFS= read -r ly_id; do
      [[ -n "$ly_id" ]] || continue
      already=0
      for existing in ${note_ids[@]+"${note_ids[@]}"}; do
        if [[ "$existing" == "$ly_id" ]]; then
          already=1
          break
        fi
      done
      [[ "$already" -eq 0 ]] && note_ids+=("$ly_id")
    done < <(jq -r '.items[]? | select(.found == true and ((.hidden // false) | not) and ((.flashcard // false) | not) and ((.metadata.colorIndex // null) == 0)) | .noteid' "$tmp_dir/cand-child-res.json")
  fi

  [[ ${#note_ids[@]} -gt 0 ]] || fail_json "No light-yellow (colorIndex=0) child cards found under specified --parent" "discover-children"
fi

jq -n --args '$ARGS.positional' ${note_ids[@]+"${note_ids[@]}"} > "$tmp_dir/note-ids.json"
jq '{noteIds: ., includeComments: true, includeParts: true}' "$tmp_dir/note-ids.json" > "$tmp_dir/batch-req.json"
http_call "batch-get" POST "/notes/batch-get" "$tmp_dir/batch-res.json" "$tmp_dir/batch-req.json"

http_call "list-decks" GET "/decks" "$tmp_dir/decks.json"
http_call "list-study-sets" GET "/library/study-sets" "$tmp_dir/study-sets.json"

printf '{}\n' > "$tmp_dir/palettes-map.json"
printf '{}\n' > "$tmp_dir/trees-map.json"

while IFS= read -r topic_id; do
  [[ -n "$topic_id" ]] || continue

  http_call "read-palette" GET "/study-sets/$topic_id/note-palette" "$tmp_dir/palette-$topic_id.json"
  jq -s --arg tid "$topic_id" '.[0] * {($tid): .[1]}' \
    "$tmp_dir/palettes-map.json" "$tmp_dir/palette-$topic_id.json" \
    > "$tmp_dir/palettes-map.tmp" && mv "$tmp_dir/palettes-map.tmp" "$tmp_dir/palettes-map.json"

  if [[ ! -f "$tmp_dir/tree-nodes-$topic_id.json" ]]; then
    fetch_study_set_tree "$topic_id" "$tmp_dir/tree-nodes-$topic_id.json"
  fi

  jq -s --arg tid "$topic_id" '.[0] * {($tid): .[1]}' \
    "$tmp_dir/trees-map.json" "$tmp_dir/tree-nodes-$topic_id.json" \
    > "$tmp_dir/trees-map.tmp" && mv "$tmp_dir/trees-map.tmp" "$tmp_dir/trees-map.json"
done < <(jq -r '[.items[]? | select(.found == true and (.topicid // "") != "") | .topicid] | unique | .[]' "$tmp_dir/batch-res.json")

if [[ -n "$inbox_note_arg" ]]; then
  jq -n --arg id "$inbox_note_arg" '{noteIds: [$id], includeComments: false, includeParts: false}' > "$tmp_dir/inbox-req.json"
  http_call "read-inbox-note" POST "/notes/batch-get" "$tmp_dir/inbox-note-res.json" "$tmp_dir/inbox-req.json"
  jq -nc \
    --arg nid "$inbox_note_arg" \
    --slurpfile noteRes "$tmp_dir/inbox-note-res.json" \
    --slurpfile studySets "$tmp_dir/study-sets.json" \
    '
    ($noteRes[0].items[]? | select(.noteid == $nid)) as $item
    | if ($item != null and ($item.found // false) == true and (($item.hidden // false) | not) and (($item.flashcard // false) | not)) then
        ($item.topicid // null) as $tid
        | (($studySets[0].items // []) | map(select(.topicid == $tid))[0].title // null) as $stitle
        | {
            status: "unique",
            noteid: $item.noteid,
            topicid: $tid,
            studySetTitle: $stitle,
            title: ($item.title // $item.preview // ""),
            matchCount: 1
          }
      else
        {
          status: "missing",
          noteid: $nid,
          topicid: null,
          studySetTitle: null,
          title: null,
          matchCount: 0
        }
      end
    ' > "$tmp_dir/inbox-target.json"
else
  inbox_ss_matches=$(jq -c --arg title "$inbox_study_set" '[(.items // [])[] | select(.title == $title)]' "$tmp_dir/study-sets.json")
  inbox_ss_count=$(jq 'length' <<<"$inbox_ss_matches")
  if [[ "$inbox_ss_count" -eq 1 ]]; then
    inbox_tid=$(jq -r '.[0].topicid' <<<"$inbox_ss_matches")
    if [[ -f "$tmp_dir/tree-nodes-$inbox_tid.json" ]]; then
      cp "$tmp_dir/tree-nodes-$inbox_tid.json" "$tmp_dir/inbox-tree-nodes.json"
    else
      fetch_study_set_tree "$inbox_tid" "$tmp_dir/inbox-tree-nodes.json"
    fi
    jq -nc \
      --arg tid "$inbox_tid" \
      --arg ssTitle "$inbox_study_set" \
      --arg inboxTitle "$inbox_title" \
      --slurpfile nodes "$tmp_dir/inbox-tree-nodes.json" \
      '
      [
        $nodes[0][]?
        | select((.parent == null or .parent == "") and .title == $inboxTitle)
      ] as $matches
      | ($matches | length) as $cnt
      | if $cnt == 1 then
          {
            status: "unique",
            noteid: $matches[0].noteid,
            topicid: $tid,
            studySetTitle: $ssTitle,
            title: $matches[0].title,
            matchCount: 1
          }
        elif $cnt == 0 then
          {
            status: "missing",
            noteid: null,
            topicid: $tid,
            studySetTitle: $ssTitle,
            title: $inboxTitle,
            matchCount: 0
          }
        else
          {
            status: "duplicate",
            noteid: null,
            topicid: $tid,
            studySetTitle: $ssTitle,
            title: $inboxTitle,
            matchCount: $cnt
          }
        end
      ' > "$tmp_dir/inbox-target.json"
  elif [[ "$inbox_ss_count" -eq 0 ]]; then
    jq -nc --arg ssTitle "$inbox_study_set" --arg inboxTitle "$inbox_title" '
      {status:"missing", noteid:null, topicid:null, studySetTitle:$ssTitle, title:$inboxTitle, matchCount:0}
    ' > "$tmp_dir/inbox-target.json"
  else
    jq -nc --arg ssTitle "$inbox_study_set" --arg inboxTitle "$inbox_title" --argjson cnt "$inbox_ss_count" '
      {status:"duplicate", noteid:null, topicid:null, studySetTitle:$ssTitle, title:$inboxTitle, matchCount:$cnt}
    ' > "$tmp_dir/inbox-target.json"
  fi
fi

# Gather up to 2 before / 2 after siblings for all found notes (hydrates colorIndex & adjacent metadata)
jq -nc \
  --slurpfile ids "$tmp_dir/note-ids.json" \
  --slurpfile batch "$tmp_dir/batch-res.json" \
  --slurpfile trees "$tmp_dir/trees-map.json" \
  '
  [
    $ids[0][] as $nid
    | ($batch[0].items[]? | select(.noteid == $nid)) as $item
    | select($item != null and $item.found == true)
    | ($trees[0][$item.topicid] // []) as $nodes
    | ($nodes | map(select(.noteid == $nid))[0]) as $self
    | select($self != null)
    | [ $nodes[] | select((.parent // null) == ($self.parent // null)) ] as $peers
    | ($peers | map(.noteid) | index($nid)) as $idx
    | select($idx != null)
    | ($peers[(if $idx - 2 > 0 then $idx - 2 else 0 end):$idx] + $peers[($idx + 1):($idx + 3)])[]
    | .noteid
    | select(. != $nid)
  ] | unique
' > "$tmp_dir/sibling-ids.json"

sibling_count=$(jq 'length' "$tmp_dir/sibling-ids.json")
if ((sibling_count > 0)); then
  jq '{noteIds: ., includeComments: true}' "$tmp_dir/sibling-ids.json" > "$tmp_dir/sib-req.json"
  http_call "batch-get-siblings" POST "/notes/batch-get" "$tmp_dir/sib-res.json" "$tmp_dir/sib-req.json"
else
  printf '{"items":[]}\n' > "$tmp_dir/sib-res.json"
fi

jq -nc \
  --slurpfile ids "$tmp_dir/note-ids.json" \
  --slurpfile batch "$tmp_dir/batch-res.json" \
  --slurpfile palettes "$tmp_dir/palettes-map.json" \
  --slurpfile trees "$tmp_dir/trees-map.json" \
  --slurpfile decks "$tmp_dir/decks.json" \
  --slurpfile sibs "$tmp_dir/sib-res.json" \
  --slurpfile inbox "$tmp_dir/inbox-target.json" \
  '
  def has_ref: test("- \\*Reference\\*(：|:)");
  def has_sec: test("- \\*Section\\*(：|:)");
  def has_top: test("- \\*Topic\\*(：|:)");
  def is_complete_meta: has_ref and has_sec and has_top;
  def extract_ref:
    (capture("- \\*Reference\\*(?:：|:)\\s*(?<val>[^\\r\\n]+)").val // "") | gsub("^\\s+|\\s+$"; "");
  def extract_section:
    (capture("- \\*Section\\*(?:：|:)\\s*(?<val>[^\\r\\n]+)").val // "") | gsub("^\\s+|\\s+$"; "");
  def extract_years:
    [scan("(?:19|20)[0-9]{2}")] | unique;
  def extract_tokens:
    ascii_downcase | gsub("#[0-9]+\\s*$"; "") | [scan("[a-z]{3,}|[\\u4e00-\\u9fff]{2,}")] | unique;
  def scan_suspicious($texts):
    [
      $texts[]
      | .text as $t
      | ([$t | scan("昀|\uFFFD|[\uE000-\uF8FF]")] | unique)[] as $ch
      | {
          char: $ch,
          excerptIndex: .index,
          snippet: ($t | capture("(?<s>.{0,12}" + $ch + ".{0,12})").s // $ch)
        }
    ];
  def scan_formula_warnings($texts):
    [
      $texts[]
      | select((.isImageOcr // false) | not)
      | .index as $ex_idx
      | (.text // "") as $t
      | (
          [
            {kind: "reordered_math_ops", re: "(?<m>[∑∏∫∀∃][∈∉⊂⊃⊆⊇=≤≥≠]{2,}|[∈∉][=≤≥≠])"},
            {kind: "reversed_parens_token", re: "(?<m>\\)\\s*[A-Za-z]\\s*\\()"},
            {kind: "scattered_single_vars", re: "(?:^|[\\s=∈∑(])(?<m>(?:[b-hj-zB-HJ-Z]\\s+){3,}[A-Za-z])(?:$|[\\s),.;:])"}
          ][] as $pat
          | ($t | [match($pat.re; "g")] | .[0]?) as $hit
          | select($hit != null)
          | ($t[([($hit.offset - 8), 0] | max):($hit.offset + $hit.length + 8)]) as $snip
          | {
              excerptIndex: $ex_idx,
              kind: $pat.kind,
              snippet: $snip
            }
        )
    ];

  ($decks[0].items // $decks[0].decks // []) as $deck_list
  | ($sibs[0].items // []) as $sib_items
  | ($inbox[0] // {status:"missing",noteid:null,topicid:null,studySetTitle:null,title:null,matchCount:0}) as $inbox_target
  | [
      $ids[0][] as $nid
      | ($batch[0].items[]? | select(.noteid == $nid)) as $item
      | if ($item == null or ($item.found // false) != true) then
          {
            noteid: $nid,
            found: false,
            inboxTarget: $inbox_target,
            blockers: ["目标卡片未找到或不可读（noteid: \($nid)）"]
          }
        else
          ($item.topicid // "") as $tid
          | ($palettes[0][$tid] // {}) as $pal
          | ($pal.title // "") as $ss_title
          | (
              if ($pal | type) == "array" then $pal
              elif ($pal.colors? | type) == "array" then $pal.colors
              elif ($pal.palette? | type) == "array" then $pal.palette
              else [] end
            ) as $pal_colors
          | ($pal_colors | map(select(.colorIndex == 1))[0] // {}) as $c1
          | ($c1.baseColor.hex // "") as $c1_hex
          | ($c1_hex == "#BEFFBE") as $light_green_ok
          | ($pal_colors | map(select(.colorIndex == 8))[0] // {}) as $c8
          | ($c8.baseColor.hex // "") as $c8_hex
          | ($c8_hex == "#FF8000") as $orange_ok
          | ($light_green_ok and $orange_ok) as $palette_ok
          | ($item.metadata.colorIndex // null) as $src_ci
          | ($item.metadata.fillIndex // null) as $src_fi
          | (if $src_ci != null then (($pal_colors | map(select(.colorIndex == $src_ci))[0].baseColor.hex) // null) else null end) as $src_hex
          | (
              if ($src_ci != 0 and $src_ci != 8) then
                "来源卡当前颜色为 colorIndex=\($src_ci)，非浅黄色（0），蒸馏完成后默认不自动改橙"
              else null end
            ) as $source_color_warning
          | ($trees[0][$tid] // []) as $nodes
          | ($nodes | map(select(.noteid == $nid))[0]) as $self
          | (if $self and ($self.parent // "") != "" then ($nodes | map(select(.noteid == $self.parent))[0]) else null end) as $parent_node
          | (
              if $self then
                [ $nodes[] | select((.parent // null) == ($self.parent // null)) ] as $peers
                | ($peers | map(.noteid) | index($nid)) as $idx
                | if $idx != null then
                    ($peers[(if $idx - 2 > 0 then $idx - 2 else 0 end):$idx] | map(. as $s | {noteid: $s.noteid, title: $s.title, preview: $s.preview, colorIndex: (($sib_items | map(select(.noteid == $s.noteid))[0].metadata.colorIndex) // $s.metadata.colorIndex // null), position: "before"}))
                    + ($peers[($idx + 1):($idx + 3)] | map(. as $s | {noteid: $s.noteid, title: $s.title, preview: $s.preview, colorIndex: (($sib_items | map(select(.noteid == $s.noteid))[0].metadata.colorIndex) // $s.metadata.colorIndex // null), position: "after"}))
                  else [] end
              else [] end
            ) as $siblings
          | [ $item.parts[]? | select((.kind == "excerpt_image" or .kind == "image") and ((.noteid // "") != "")) | {noteid, index, contentId: (.contentId // null), width: (.width // null), height: (.height // null), ocrText: (.ocrText // "")} ] as $excerpt_images
          | [ $excerpt_images[] | .noteid ] as $img_ids
          | [ $item.texts[]? | select(.excerpt == true) | (.noteid // null) as $enid | {noteid, index, text} + (if ($enid != null and ($img_ids | index($enid) != null)) then {isImageOcr: true} else {} end) ] as $excerpts
          | [ $item.texts[]? | select(.excerpt == false) | {index, text} ] as $comments
          | ([ $comments[] | select(.text | has_ref) ][0].text // "") as $meta_text
          | ($meta_text != "") as $meta_found
          | ($meta_text | has_ref) as $has_ref
          | ($meta_text | has_sec) as $has_sec
          | ($meta_text | has_top) as $has_top
          | ($meta_found and $has_ref and $has_sec and $has_top) as $meta_complete
          | ($item.reference.sourceNotebook.title // "") as $src_nb
          | ($meta_text | extract_ref) as $ref_val
          | (
              if ($src_nb != "" and $ref_val != "") then
                ($ref_val | extract_years) as $ref_years
                | ($src_nb | extract_years) as $nb_years
                | ($ref_val | extract_tokens) as $ref_tokens
                | ($src_nb | extract_tokens) as $nb_tokens
                | (($ref_years | length) > 0 and ($nb_years | length) > 0 and (($ref_years - $nb_years) | length) == ($ref_years | length)) as $year_conflict
                | (($ref_tokens | length) > 0 and ($nb_tokens | length) > 0 and (($ref_tokens - $nb_tokens) | length) == ($ref_tokens | length)) as $token_conflict
                | (($year_conflict or $token_conflict) | not)
              else null end
            ) as $ref_matches_source
          | (if $meta_complete then null else (
              [
                $siblings[] as $s
                | ($sib_items[]? | select(.noteid == $s.noteid)) as $si
                | ([ $si.texts[]? | select(.excerpt == false and (.text | is_complete_meta)) ][0].text // empty) as $cand
                | select($cand != "")
                | {sourceNoteId: $s.noteid, position: $s.position, text: $cand}
              ][0] // null
            ) end) as $adj_meta
          | ($item.sourceAnchor // {}) as $anchor
          | ((($anchor.bookmd5 // "") != "") and ($anchor.page != null)) as $anchor_ok
          | (($anchor_ok | not) and (($anchor.hasExcerpt // false) | not) and (($excerpts | length) == 0) and ([$comments[] | select((.text | has_ref) | not)] | length > 0)) as $is_pure_mindmap
          | [ $deck_list[] | select($ss_title != "" and .title == $ss_title) ] as $matched_decks
          | ($matched_decks | length) as $deck_matches
          | (
              if $deck_matches == 1 then
                {status: "unique", deckId: $matched_decks[0].deckId, title: $matched_decks[0].title, matchCount: 1}
              elif $deck_matches == 0 then
                {status: "missing", deckId: null, title: $ss_title, matchCount: 0}
              else
                {status: "duplicate", deckId: null, title: $ss_title, matchCount: $deck_matches}
              end
            ) as $review_deck
          | scan_suspicious($excerpts) as $suspicious
          | scan_formula_warnings($excerpts) as $formula_warnings
          | ([
              (if (($anchor_ok | not) and ($is_pure_mindmap | not)) then "缺少可用文档页面锚点（bookmd5 或 page 缺失）" else empty end),
              (if ($meta_complete | not) then "缺少完整 Reference / Section / Topic 元数据评论" else empty end),
              (if $ref_matches_source == false then "*Reference*（\($ref_val)）与源文档笔记本（\($src_nb)）明显不一致，疑似放错子脑图，建议先核对/迁移源卡并更正元数据" else empty end),
              (if ($light_green_ok | not) then "色板 colorIndex=1 不是默认浅绿色 #BEFFBE（当前为 \($c1_hex)）" else empty end),
              (if ($orange_ok | not) then "色板 colorIndex=8 不是默认橙色 #FF8000（当前为 \($c8_hex)）" else empty end),
              (if $review_deck.status == "missing" then "学习集「\($ss_title)」缺少唯一同名复习卡组，全量入组需指定 --deck-id / reviewDeckId 或显式 --skip-review-deck" elif $review_deck.status == "duplicate" then "存在 \($deck_matches) 个同名复习卡组「\($ss_title)」，全量入组需指定 --deck-id / reviewDeckId 或显式 --skip-review-deck" else empty end),
              (if $inbox_target.status == "missing" then "无法定位目标 Inbox 节点（\($inbox_target.studySetTitle // "?") / \($inbox_target.title // "?")），挂载引用卡需指定 --inbox-note / inboxNoteId 或显式 --skip-inbox" elif $inbox_target.status == "duplicate" then "目标 Inbox 节点不唯一（匹配 \($inbox_target.matchCount) 项），挂载引用卡需指定 --inbox-note / inboxNoteId 或显式 --skip-inbox" else empty end)
            ]) as $blockers
          | (
              if $review_deck.status == "missing" then "学习集「\($ss_title)」缺少同名复习卡组，全量入组需用户指定 deckId 或显式跳过"
              elif $review_deck.status == "duplicate" then "存在 \($deck_matches) 个同名复习卡组「\($ss_title)」，全量入组需用户指定 deckId"
              else null end
            ) as $deck_warning
          | {
              noteid: $nid,
              found: true,
              topicid: $tid,
              studySetTitle: $ss_title,
              section: ($meta_text | extract_section),
              sourceAnchor: {
                bookmd5: ($anchor.bookmd5 // null),
                page: ($anchor.page // null),
                hasExcerpt: ($anchor.hasExcerpt // false)
              },
              anchorOk: $anchor_ok,
              isPureMindmapNote: $is_pure_mindmap,
              writeMode: (if $anchor_ok then "bundle" else "note_create" end),
              treeContext: {
                parentId: ($self.parent // null),
                parentTitle: (if $parent_node then ($parent_node.title // $parent_node.preview // "") else null end),
                depth: ($self.depth // null),
                childCount: ($self.childCount // null),
                siblings: $siblings
              },
              excerpts: $excerpts,
              excerptImages: $excerpt_images,
              comments: $comments,
              metadata: {
                found: $meta_found,
                hasReference: $has_ref,
                hasSection: $has_sec,
                hasTopic: $has_top,
                complete: $meta_complete,
                sourceNotebookTitle: (if $src_nb != "" then $src_nb else null end),
                referenceMatchesSource: $ref_matches_source,
                text: (if $meta_found then $meta_text else null end),
                adjacentCandidate: $adj_meta
              },
              suspiciousChars: $suspicious,
              formulaWarnings: $formula_warnings,
              palette: {
                colorIndex1Hex: $c1_hex,
                colorIndex8Hex: $c8_hex,
                lightGreenOk: $light_green_ok,
                orangeOk: $orange_ok,
                ok: $palette_ok
              },
              sourceColor: {
                colorIndex: $src_ci,
                fillIndex: $src_fi,
                hex: $src_hex,
                isLightYellow: ($src_ci == 0),
                isOrange: ($src_ci == 8)
              },
              sourceColorWarning: $source_color_warning,
              reviewDeck: $review_deck,
              reviewDeckWarning: $deck_warning,
              inboxTarget: $inbox_target,
              blockers: $blockers
            }
        end
    ] as $notes
  | {
      ok: true,
      noteCount: ($notes | length),
      notes: $notes,
      inboxTarget: $inbox_target,
      sameSectionBatchable: (
        ($notes | length) > 1
        and all($notes[]; .found == true)
        and ([$notes[] | .topicid] | unique | length) == 1
        and (
          (([$notes[] | .section | select(. != "")] | length) == ($notes | length)
           and ([$notes[] | .section] | unique | length) == 1)
          or
          (([$notes[] | .treeContext.parentId | select(. != null and . != "")] | length) == ($notes | length)
           and ([$notes[] | .treeContext.parentId] | unique | length) == 1)
        )
      )
    }
' > "$tmp_dir/preflight-out.json"

if [[ -n "$out_path" ]]; then
  mkdir -p "$(dirname "$out_path")"
  cp "$tmp_dir/preflight-out.json" "$out_path"
fi
if ((compact_stdout)); then
  jq '{
    ok,
    noteCount,
    sameSectionBatchable,
    notes: [
      .notes[]
      | if .found != true then {noteid, found: false, blockers}
        else
          ({
            noteid,
            studySetTitle,
            section,
            parentTitle: .treeContext.parentTitle,
            page: .sourceAnchor.page,
            writeMode,
            preflightOk: ((.blockers | length) == 0),
            sourceColor: (
              if .sourceColor.isLightYellow then "lightYellow(0)"
              elif .sourceColor.isOrange then "orange(8)"
              else ("colorIndex=" + (.sourceColor.colorIndex | tostring)) end
            ),
            texts: (
              if (.excerpts | length) > 0 then
                [.excerpts[] | if .isImageOcr == true then {index, isImageOcr: true} else {index, text} end]
              else
                (.metadata.text // "") as $mt
                | [.comments[] | select((.text // "") != "" and .text != $mt) | {index, text}]
              end
            )
          }
          + (if (.blockers | length) > 0 then {blockers} else {} end)
          + (if .sourceColorWarning != null then {sourceColorWarning} else {} end)
          + (if (.excerptImages | length) > 0 then {excerptImages: [.excerptImages[] | {noteid, width, height}]} else {} end)
          + (if (.suspiciousChars | length) > 0 then {suspiciousChars} else {} end)
          + (if (.formulaWarnings | length) > 0 then {formulaWarnings} else {} end)
          + (if .metadata.complete != true then {metadata: {complete: false, adjacentCandidate: .metadata.adjacentCandidate}} else {} end)
          + (if .reviewDeck.status != "unique" then {reviewDeck} else {} end)
          + (if .inboxTarget.status != "unique" then {inboxTarget} else {} end)
          + (
              [.treeContext.siblings[]? | select(.colorIndex == 0) | {noteid, preview}] as $ly
              | if ($ly | length) > 0 then {lightYellowSiblings: $ly} else {} end
            )
          )
        end
    ]
  }' "$tmp_dir/preflight-out.json"
else
  cat "$tmp_dir/preflight-out.json"
fi
