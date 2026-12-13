#!/bin/bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage:
  fetch-pages.sh --note <noteId_or_url> [--before <N>] [--after <N>] [--text]
  fetch-pages.sh --book <bookmd5> --start <page> [--end <page>] [--text]

Reads existing mn-bridge base/token and fetches read-only PDF/document page
text via GET /documents/{bookmd5}/pages?start=&end=.
EOF
}

clean_note_id() {
  local cleaned=$1
  cleaned=${cleaned#marginnote4app://note/}
  cleaned=${cleaned%%[?#]*}
  cleaned=${cleaned%%/*}
  printf '%s' "$cleaned"
}

is_nonneg_int() {
  [[ $1 =~ ^[0-9]+$ ]]
}

is_pos_int() {
  [[ $1 =~ ^[1-9][0-9]*$ ]]
}

note_arg=""
book_arg=""
start_arg=""
end_arg=""
before_arg="0"
after_arg="0"
text_mode=0

while (($#)); do
  case "$1" in
    --note)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      note_arg=$(clean_note_id "$2")
      [[ -n "$note_arg" ]] || { printf 'Invalid --note value: %s\n' "$2" >&2; exit 2; }
      shift 2
      ;;
    --book)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      book_arg=$2
      shift 2
      ;;
    --start)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      start_arg=$2
      shift 2
      ;;
    --end)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      end_arg=$2
      shift 2
      ;;
    --before)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      before_arg=$2
      shift 2
      ;;
    --after)
      [[ $# -ge 2 ]] || { usage >&2; exit 2; }
      after_arg=$2
      shift 2
      ;;
    --text)
      text_mode=1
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

if [[ -n "$note_arg" && -n "$book_arg" ]]; then
  printf 'Cannot specify both --note and --book\n' >&2
  usage >&2
  exit 2
fi

if [[ -z "$note_arg" && -z "$book_arg" ]]; then
  printf 'Must specify either --note or --book\n' >&2
  usage >&2
  exit 2
fi

is_nonneg_int "$before_arg" || { printf '--before must be a non-negative integer\n' >&2; exit 2; }
is_nonneg_int "$after_arg" || { printf '--after must be a non-negative integer\n' >&2; exit 2; }

if [[ -n "$book_arg" ]]; then
  [[ -n "$start_arg" ]] || { printf '--book requires --start <page>\n' >&2; exit 2; }
  is_pos_int "$start_arg" || { printf '--start must be a positive integer\n' >&2; exit 2; }
  if [[ -z "$end_arg" ]]; then
    end_arg=$start_arg
  fi
  is_pos_int "$end_arg" || { printf '--end must be a positive integer\n' >&2; exit 2; }
  if ((end_arg < start_arg)); then
    printf '--end must be >= --start\n' >&2
    exit 2
  fi
fi

command -v curl >/dev/null || { printf 'curl is required\n' >&2; exit 2; }
command -v jq >/dev/null || { printf 'jq is required\n' >&2; exit 2; }

config_dir=${MN_BRIDGE_CONFIG_DIR:-"$HOME/.config/mn-bridge"}
base=$(tr -d '\r\n' < "$config_dir/base")
token=$(tr -d '\r\n' < "$config_dir/token")
base=${base%/}
[[ -n "$base" && -n "$token" ]] || { printf 'mn-bridge base/token is unavailable\n' >&2; exit 2; }

tmp_dir=$(mktemp -d "${TMPDIR:-/tmp}/mn-fetch-pages.XXXXXX")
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

anchor_page_json="null"
note_id_json="null"

if [[ -n "$note_arg" ]]; then
  jq -n --arg nid "$note_arg" '{noteIds: [$nid], includeComments: false, includeParts: false}' > "$tmp_dir/note-req.json"
  http_call "read-note-anchor" POST "/notes/batch-get" "$tmp_dir/note-res.json" "$tmp_dir/note-req.json"

  found=$(jq -r --arg nid "$note_arg" '(.items[]? | select(.noteid == $nid) | .found) // false' "$tmp_dir/note-res.json")
  [[ "$found" == "true" ]] || fail_json "Target note not found: $note_arg" "read-note-anchor"

  book_arg=$(jq -r --arg nid "$note_arg" '(.items[]? | select(.noteid == $nid) | .sourceAnchor.bookmd5) // empty' "$tmp_dir/note-res.json")
  anchor_page=$(jq -r --arg nid "$note_arg" '(.items[]? | select(.noteid == $nid) | .sourceAnchor.page) // empty' "$tmp_dir/note-res.json")
  if [[ -z "$book_arg" || -z "$anchor_page" ]] || ! is_pos_int "$anchor_page"; then
    fail_json "Target note is missing a valid sourceAnchor (bookmd5/page): $note_arg" "read-note-anchor"
  fi

  start_arg=$((anchor_page - before_arg))
  if ((start_arg < 1)); then
    start_arg=1
  fi
  end_arg=$((anchor_page + after_arg))
  anchor_page_json="$anchor_page"
  note_id_json=$(jq -Rn --arg v "$note_arg" '$v')
fi

encoded_book=$(jq -rn --arg v "$book_arg" '$v | @uri')
http_call "fetch-pages" GET "/documents/$encoded_book/pages?start=$start_arg&end=$end_arg" "$tmp_dir/pages-res.json"

if ((text_mode == 1)); then
  jq -r '(.pages // .items // [])[] | "=== Page \(.page) ===\n\(.text // "")\n"' "$tmp_dir/pages-res.json"
else
  jq -nc \
    --argjson noteid "$note_id_json" \
    --arg bookmd5 "$book_arg" \
    --argjson anchorPage "$anchor_page_json" \
    --argjson startPage "$start_arg" \
    --argjson endPage "$end_arg" \
    --slurpfile res "$tmp_dir/pages-res.json" \
    '
    ($res[0].pages // $res[0].items // []) as $pages
    | {
        ok: true,
        noteid: $noteid,
        bookmd5: $bookmd5,
        anchorPage: $anchorPage,
        startPage: $startPage,
        endPage: $endPage,
        pageCount: ($pages | length),
        pages: $pages
      }
    '
fi
