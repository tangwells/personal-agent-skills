#!/usr/bin/env python3
"""Socratic tutoring state manager for `05_Study/` topics backed by `orca-ir-queue`.

Persists AI-readable Socratic mastery state (L0-L5 per H2 subskill) as one JSON
file per topic under `<stateDir>/socratic-state/` (default
`~/.local/state/orca-ir-queue/socratic-state/`), and manages scheduling state
strictly through the `orca-ir-queue` CLI (no direct Weave `.irdeck` I/O, no
Obsidian process locks, no plugin reloads, no `2099` graduation placeholder).

Semantic separation with `orca-ir-queue`:
- Normal learning progression (`init`, `triage`, `record`, `record-batch`,
  `set-priority`, `sync-h2`, `migrate-split`) uses `update` / `upsert` and
  NEVER increments `deferCount`.
- Explicit skips/defers (`record --skipped`, `record-batch` `skipped`) use
  `reschedule`, preserving `priority` and `status` while incrementing `deferCount`.
- Graduation (`graduate`, or graduated/evergreen re-exam completion) uses
  `done --reason graduated` (`status: "done", doneReason: "graduated",
  graduated: true`) instead of a `2099-01-01` placeholder date.
- `sync-h2` on a graduated or evergreen topic reactivates the queue item via
  `upsert` (`status: "active", doneReason: null, nextReviewAt: today+1d`)
  without resetting existing passed H2 progress or overriding business priority.

Commands:
- queue:             read-only unified rolling queue (study S2 + reading guides, dendrite every 3rd)
- due:               list active 05_Study items sorted by due-ness (excludes 雏形)
- pick:              read-only micro-batch picker (S2 main + dendrite, separate S3; optional --all)
- status:            show topic frontmatter, H2 claim chain, queue schedule and Socratic state
- init:              bootstrap socratic-state/<topicId>.json from H2 headings
- triage:            mark topic triaged, defer/undefer H2s, sync queue title
- record:            merge a session result and reschedule the queue item (decoupled priority)
- record-batch:      batch-record multiple topics with atomic single sync-batch
- graduate:          mark a topic done with reason=graduated (stage S4, 常青已毕业)
- sync-h2:           append newly added Markdown H2s (make-up exam on graduated topics)
- prune-stubs:       remove `状态: 雏形` study items from orca-ir-queue
- set-priority:      update the business priority of one topic (explicit or --auto)
- dedupe:            remove duplicate study items sharing the same sourcePath
- migrate-split:     migrate Socratic state and queue items according to a split manifest
- export-priorities: read-only v2 priority export for MN/Anki consumers
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_VAULT = (
    Path.home()
    / "Library"
    / "Mobile Documents"
    / "iCloud~md~obsidian"
    / "Documents"
    / "Obsidian"
)
DEFAULT_STATE_DIR_REL = Path(".local") / "state" / "orca-ir-queue"
SOCRATIC_STATE_SUBDIR = "socratic-state"
SOURCE_DECK_LABEL = "orca-ir-queue"
STUDY_REL = "05_Study"
PROJECT_REL = "04_Project"

DEFAULT_CLI_TIMEOUT = 30.0
DORMANT_YEAR = 2099
TERMINAL_QUEUE_STATUSES = {"done", "archived", "completed", "removed"}

SCHEMA_VERSION = 3
# Anki front-row unlock threshold (decoupled from Socratic L4/S3/graduation).
ANKI_RELEASE_MIN_LEVEL = 1

# Understanding-level scheduling is separated from business priority.
S2A_TITLE_PREFIX = "[新 · 待分拣]"
S3_INTERVAL_DAYS = 7
S3_TITLE_PREFIX = "[L4/5 · S3 待压测]"
GRADUATED_TITLE_PREFIX = "[L5/5 · 常青已毕业]"
SKIPPED_INTERVAL_DAYS = 2

OPEN_QUESTIONS_HEADING = "开放问题"

MARGINNOTE_NOTE_URL_RE = re.compile(
    r"marginnote4app://note/([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})"
)
FOOTNOTE_DEF_RE = re.compile(r"^\[\^([^\]]+)\]:\s*(.*)$")
INLINE_FOOTNOTE_RE = re.compile(r"\[\^([^\]]+)\](?!:)")


# ---------------------------------------------------------------------------
# Errors & orca-ir-queue CLI adapter
# ---------------------------------------------------------------------------


class OrcaIrQueueError(RuntimeError):
    """Structured error raised when invoking or parsing `orca-ir-queue` CLI."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


def resolve_state_dir(override: Optional[str] = None) -> Path:
    if override and str(override).strip():
        return Path(str(override).strip()).expanduser().resolve()
    from_env = os.environ.get("ORCA_IR_QUEUE_STATE_DIR")
    if from_env and from_env.strip():
        return Path(from_env.strip()).expanduser().resolve()
    return (Path.home() / DEFAULT_STATE_DIR_REL).resolve()


def resolve_socratic_state_dir(state_dir: Path) -> Path:
    return state_dir / SOCRATIC_STATE_SUBDIR


def socratic_state_path(state_dir: Path, topic_id: str) -> Path:
    """Return a contained path `<state_dir>/socratic-state/<topic_id>.json`."""
    tid = str(topic_id or "").strip()
    if not tid or "\x00" in tid or "/" in tid or "\\" in tid or tid in (".", ".."):
        raise ValueError(f"Invalid topic id for state path: `{topic_id!r}`")
    root = resolve_socratic_state_dir(state_dir)
    return safe_resolve_under(root, f"{tid}.json")


def resolve_orca_ir_queue_cmd() -> List[str]:
    """Resolve the `orca-ir-queue` CLI command according to documented precedence."""
    env_bin = (os.environ.get("ORCA_IR_QUEUE_BIN") or "").strip()
    if env_bin:
        expanded = str(Path(env_bin).expanduser())
        if expanded.lower().endswith(".js"):
            return ["node", expanded]
        return [expanded]

    home = Path.home()
    local_bin = home / ".local" / "bin" / "orca-ir-queue"
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        return [str(local_bin)]

    found = shutil.which("orca-ir-queue")
    if found:
        return [found]

    fallback_js = home / "Developer" / "orca-ir-queue" / "dist" / "cli.js"
    if fallback_js.is_file():
        return ["node", str(fallback_js)]

    raise OrcaIrQueueError(
        "ORCA_IR_QUEUE_NOT_FOUND",
        "Cannot locate `orca-ir-queue` CLI. Set ORCA_IR_QUEUE_BIN, install "
        "~/.local/bin/orca-ir-queue, add it to PATH, or build ~/Developer/orca-ir-queue/dist/cli.js.",
    )


def run_orca_cli(
    args: List[str],
    *,
    state_dir: Path,
    timeout: float = DEFAULT_CLI_TIMEOUT,
) -> Dict[str, Any]:
    """Invoke `orca-ir-queue` CLI with explicit timeout and structured error handling."""
    cmd = resolve_orca_ir_queue_cmd() + list(args)
    env = dict(os.environ)
    env["ORCA_IR_QUEUE_STATE_DIR"] = str(state_dir)
    try:
        res = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise OrcaIrQueueError(
            "CLI_TIMEOUT",
            f"orca-ir-queue timed out after {timeout}s for command `{args[0] if args else ''}`.",
        ) from exc
    except OSError as exc:
        raise OrcaIrQueueError(
            "CLI_OS_ERROR",
            f"Failed to execute orca-ir-queue ({cmd[0]}): {exc}",
        ) from exc

    stdout = (res.stdout or "").strip()
    stderr = (res.stderr or "").strip()

    if res.returncode != 0:
        err_code = f"CLI_EXIT_{res.returncode}"
        err_msg = stderr or stdout or f"exit code {res.returncode}"
        if stderr:
            try:
                parsed_err = json.loads(stderr)
                if isinstance(parsed_err, dict):
                    err_code = str(parsed_err.get("code") or err_code)
                    err_msg = str(parsed_err.get("error") or err_msg)
            except json.JSONDecodeError:
                pass
        raise OrcaIrQueueError(err_code, err_msg)

    if not stdout:
        return {"ok": True}
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise OrcaIrQueueError(
            "CLI_BAD_JSON",
            f"Invalid JSON returned by orca-ir-queue: {exc}",
        ) from exc
    if not isinstance(payload, dict):
        raise OrcaIrQueueError("CLI_BAD_JSON", "Expected JSON object from orca-ir-queue.")
    if payload.get("ok") is False:
        raise OrcaIrQueueError(
            str(payload.get("code") or "CLI_ERROR"),
            str(payload.get("error") or "orca-ir-queue returned ok=false"),
        )
    return payload


def run_orca_sync_batch(
    ops: List[Dict[str, Any]],
    *,
    state_dir: Path,
    dry_run: bool = False,
    timeout: float = DEFAULT_CLI_TIMEOUT,
) -> Dict[str, Any]:
    """Execute a transactional `sync-batch` operation list via a temporary spec file."""
    if not ops:
        return {"ok": True, "dryRun": dry_run, "results": []}
    with tempfile.TemporaryDirectory(prefix="socratic_ir_batch_") as tmp_dir:
        spec_path = Path(tmp_dir) / "batch-spec.json"
        atomic_write_json(spec_path, ops)
        cli_args = ["sync-batch", "--spec", str(spec_path)]
        if dry_run:
            cli_args.append("--dry-run")
        cli_args.append("--json")
        return run_orca_cli(cli_args, state_dir=state_dir, timeout=timeout)


def list_queue_items(
    state_dir: Path,
    *,
    source_kind: Optional[str] = None,
    status: str = "all",
    timeout: float = DEFAULT_CLI_TIMEOUT,
) -> List[Dict[str, Any]]:
    args = ["list", "--status", status]
    if source_kind:
        args.extend(["--source-kind", source_kind])
    args.append("--json")
    payload = run_orca_cli(args, state_dir=state_dir, timeout=timeout)
    items = payload.get("items")
    if not isinstance(items, list):
        raise OrcaIrQueueError("CLI_BAD_JSON", "Expected `items` list from orca-ir-queue list.")
    return items


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def today_date_key() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def parse_date_key(value: str) -> str:
    key = str(value or "").strip()
    try:
        datetime.strptime(key, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"Invalid date `{value}`; expected YYYY-MM-DD")
    return key


def date_key_add_days(date_key: str, days: int) -> str:
    dt = datetime.strptime(date_key, "%Y-%m-%d")
    return (dt + timedelta(days=int(days))).strftime("%Y-%m-%d")


def date_key_to_iso(date_key: str) -> str:
    """Convert YYYY-MM-DD (local day start) to strict UTC ISO."""
    try:
        dt = datetime.strptime(date_key.strip(), "%Y-%m-%d")
    except (ValueError, AttributeError):
        return utc_now_iso()
    aware = dt.astimezone().astimezone(timezone.utc)
    return aware.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def normalize_utc_iso(value: Any) -> Optional[str]:
    """Normalize a date-only or ISO timestamp into strict UTC ISO (`YYYY-MM-DDTHH:MM:SS.mmmZ`)."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            datetime.strptime(text, "%Y-%m-%d")
        except ValueError:
            return None
        return date_key_to_iso(text)
    norm = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    utc_dt = dt.astimezone(timezone.utc)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def iso_year(iso_value: Any) -> int:
    text = str(iso_value or "")
    try:
        return int(text[:4])
    except ValueError:
        return 0


def iso_to_local_date_key(iso_value: Any) -> Optional[str]:
    """Convert an ISO timestamp (e.g. UTC `...Z` or `+08:00`) to local `YYYY-MM-DD`, or None."""
    text = str(iso_value or "").strip()
    if not text:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return parse_date_key(text)
        except ValueError:
            return None
    try:
        norm = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        dt = datetime.fromisoformat(norm)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone().strftime("%Y-%m-%d")
    except ValueError:
        try:
            return parse_date_key(text[:10])
        except ValueError:
            return None


def is_review_due_on_date(next_review: Optional[str], today_key: str) -> bool:
    """Return True iff `next_review` falls on or before local calendar date `today_key`."""
    if not next_review:
        return False
    local_date = iso_to_local_date_key(next_review)
    if local_date is None:
        return False
    return local_date <= today_key


# ---------------------------------------------------------------------------
# JSON / file I/O
# ---------------------------------------------------------------------------


def load_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
    tmp_path = safe_resolve_under(path.parent, tmp_name)
    try:
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


# ---------------------------------------------------------------------------
# Path / markdown helpers
# ---------------------------------------------------------------------------


def safe_resolve_under(root: Path, rel_path: str | Path) -> Path:
    """Resolve `rel_path` strictly under `root`, rejecting absolute paths, `..`, and symlink escapes."""
    raw = str(rel_path if rel_path is not None else "")
    if not raw or "\x00" in raw:
        raise ValueError(f"Invalid relative path: `{rel_path!r}`")
    norm_raw = raw.replace("\\", "/")
    if norm_raw.startswith("/") or Path(raw).is_absolute():
        raise ValueError(f"Absolute path not allowed under `{root}`: `{rel_path}`")
    if re.match(r"^[A-Za-z]:", norm_raw):
        raise ValueError(f"Absolute drive path not allowed under `{root}`: `{rel_path}`")
    parts = [p for p in norm_raw.split("/") if p]
    if any(p == ".." for p in parts):
        raise ValueError(f"Path traversal (`..`) not allowed under `{root}`: `{rel_path}`")
    try:
        root_resolved = root.resolve()
        resolved = (root_resolved / norm_raw).resolve()
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"Failed to resolve path `{rel_path}` under `{root}`: {exc}") from exc
    if not resolved.is_relative_to(root_resolved):
        raise ValueError(f"Resolved path escapes root `{root_resolved}`: `{rel_path}`")
    return resolved


def normalize_rel_path(path_str: str, base_root: Path) -> str:
    raw = str(path_str if path_str is not None else "")
    if not raw or "\x00" in raw:
        raise ValueError(f"Invalid path: `{path_str!r}`")
    try:
        base_resolved = base_root.resolve()
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"Failed to resolve base root `{base_root}`: {exc}") from exc
    p = Path(raw)
    if p.is_absolute():
        try:
            p_resolved = p.resolve()
        except (OSError, RuntimeError) as exc:
            raise ValueError(f"Failed to resolve path `{path_str}`: {exc}") from exc
        if not p_resolved.is_relative_to(base_resolved):
            raise ValueError(f"Path `{path_str}` escapes base root `{base_resolved}`")
        return p_resolved.relative_to(base_resolved).as_posix()
    resolved = safe_resolve_under(base_resolved, raw)
    return resolved.relative_to(base_resolved).as_posix()


def resolve_topic_selector(selector: str, vault: Path) -> Tuple[str, str, Path]:
    """Resolve `S26Q4_026`, `S26Q4_026.md`, `05_Study/S26Q4_026.md` or an absolute path."""
    raw = str(selector or "").strip()
    if not raw:
        raise ValueError("Topic selector cannot be empty")
    as_path = Path(raw)
    if as_path.is_absolute():
        rel = normalize_rel_path(str(as_path), vault)
        if not rel.startswith(f"{STUDY_REL}/"):
            raise ValueError(f"Topic must live under `{STUDY_REL}/`; got `{rel}`")
        safe_path = safe_resolve_under(vault, rel)
        if not safe_path.is_file():
            raise FileNotFoundError(f"Target file not found: `{raw}`")
        return Path(rel).stem, rel, safe_path

    rel = raw.replace("\\", "/")
    if rel.startswith("./"):
        rel = rel[2:]
    if not rel.startswith(f"{STUDY_REL}/"):
        rel = f"{STUDY_REL}/{rel}"
    if not rel.endswith(".md"):
        rel = f"{rel}.md"
    abs_path = safe_resolve_under(vault, rel)
    norm_rel = abs_path.relative_to(vault.resolve()).as_posix()
    if not norm_rel.startswith(f"{STUDY_REL}/"):
        raise ValueError(f"Topic must live under `{STUDY_REL}/`; got `{norm_rel}`")
    if not abs_path.is_file():
        raise FileNotFoundError(f"Target file not found for `{selector}` at `{abs_path}`")
    return Path(norm_rel).stem, norm_rel, abs_path


def parse_frontmatter(text: str) -> Dict[str, Any]:
    """Minimal YAML frontmatter parser (scalars + `- ` lists), enough for 状态/tags/mn_roots/aliases."""
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", text, re.DOTALL)
    if not m:
        return {}
    result: Dict[str, Any] = {}
    current_key: Optional[str] = None
    for line in m.group(1).splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if line.startswith((" ", "\t")) or stripped.startswith("-"):
            if current_key is not None and stripped.startswith("-"):
                existing = result.get(current_key)
                if not isinstance(existing, list):
                    existing = []
                    result[current_key] = existing
                existing.append(stripped[1:].strip().strip("'\""))
            continue
        if ":" in line:
            key, value = line.split(":", 1)
            key = key.strip()
            value = value.strip().strip("'\"").strip()
            result[key] = value
            current_key = key
    return result


def parse_h1_title(text: str) -> Optional[str]:
    for line in text.splitlines():
        m = re.match(r"^#\s+(.+?)\s*$", line)
        if m:
            return m.group(1)
    return None


def parse_h2_claims(text: str) -> List[str]:
    """H2 headings, skipping `## 开放问题` and everything inside fenced code blocks."""
    claims: List[str] = []
    in_fence = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if not m:
            continue
        heading = m.group(1)
        if heading == OPEN_QUESTIONS_HEADING:
            continue
        claims.append(heading)
    return claims


def parse_h2_sections_with_notes(text: str) -> List[Dict[str, Any]]:
    """Parse every non-`## 开放问题` H2 section with its footnote-backed MN note UUIDs."""
    lines = text.splitlines()
    footnote_notes: Dict[str, List[str]] = {}
    current_def: Optional[str] = None
    in_fence = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            current_def = None
            continue
        if in_fence:
            continue
        m = FOOTNOTE_DEF_RE.match(line)
        if m:
            current_def = m.group(1).strip()
            labels = footnote_notes.setdefault(current_def, [])
            for u in MARGINNOTE_NOTE_URL_RE.finditer(m.group(2) or ""):
                uuid_value = u.group(1).upper()
                if uuid_value not in labels:
                    labels.append(uuid_value)
            continue
        if current_def is not None:
            if stripped and (line.startswith((" ", "\t")) or line.startswith(">")):
                labels = footnote_notes[current_def]
                for u in MARGINNOTE_NOTE_URL_RE.finditer(stripped):
                    uuid_value = u.group(1).upper()
                    if uuid_value not in labels:
                        labels.append(uuid_value)
            elif stripped:
                current_def = None

    sections: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    in_fence = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            if current is not None:
                current["body"].append(line)
            continue
        if not in_fence:
            m = re.match(r"^##\s+(.+?)\s*$", line)
            if m:
                heading = m.group(1)
                if heading == OPEN_QUESTIONS_HEADING:
                    current = None
                    continue
                current = {"id": f"SS{len(sections) + 1}", "h2": heading, "body": []}
                sections.append(current)
                continue
        if current is not None:
            current["body"].append(line)

    for section in sections:
        note_ids: List[str] = []
        in_fence = False
        for line in section.get("body", []):
            if line.strip().startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            for ref_m in INLINE_FOOTNOTE_RE.finditer(line):
                label = ref_m.group(1).strip()
                for uuid_value in footnote_notes.get(label, []):
                    if uuid_value not in note_ids:
                        note_ids.append(uuid_value)
        section["noteIds"] = note_ids
        section.pop("body", None)
    return sections


def extract_fm_list(fm: Dict[str, Any], key: str) -> List[str]:
    raw = fm.get(key) or []
    if isinstance(raw, str):
        raw = [raw]
    out: List[str] = []
    for item in raw:
        val = str(item).strip()
        if val and val not in out:
            out.append(val)
    return out


def extract_fm_tags(fm: Dict[str, Any]) -> List[str]:
    return extract_fm_list(fm, "tags")


# ---------------------------------------------------------------------------
# Business priority derivation (decoupled from L0-L5)
# ---------------------------------------------------------------------------


def collect_active_project_labels(vault: Path) -> List[str]:
    """Normalized project labels of active (`tags` contains `doing`) projects."""
    labels: List[str] = []
    try:
        project_dir = safe_resolve_under(vault, PROJECT_REL)
    except ValueError:
        return labels
    if not project_dir.is_dir():
        return labels
    for proj_file in sorted(project_dir.glob("*.md")):
        try:
            safe_proj = safe_resolve_under(vault, (Path(PROJECT_REL) / proj_file.name).as_posix())
            fm = parse_frontmatter(safe_proj.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        tags = extract_fm_tags(fm)
        if "doing" not in tags:
            continue
        for tag in tags:
            if tag.startswith("Project/") and tag not in labels:
                labels.append(tag)
        for alias in extract_fm_list(fm, "aliases"):
            if alias.startswith("#"):
                val = alias[1:].strip()
                if val and val not in labels:
                    labels.append(val)
    return labels


def derive_business_priority(vault: Path, fm: Dict[str, Any]) -> int:
    """Decoupled business priority: active doing project hit -> 8, Area -> 5, else 3."""
    tags = extract_fm_tags(fm)
    if "doing" in tags:
        return 8
    active_project_labels = collect_active_project_labels(vault)
    if any(t in active_project_labels for t in tags):
        return 8
    if any(t.startswith("Area/") for t in tags):
        return 5
    return 3


# ---------------------------------------------------------------------------
# Queue item helpers
# ---------------------------------------------------------------------------


def item_source_path(item: Dict[str, Any]) -> str:
    return str(item.get("sourcePath") or "").replace("\\", "/").strip()


def find_study_items_by_path(items: List[Dict[str, Any]], rel_path: str) -> List[Tuple[int, Dict[str, Any]]]:
    return [
        (i, it)
        for i, it in enumerate(items)
        if it.get("sourceKind") == "study" and item_source_path(it) == rel_path
    ]


def is_item_graduated(item: Optional[Dict[str, Any]], state: Optional[Dict[str, Any]] = None) -> bool:
    if state and bool(state.get("graduated")):
        return True
    if not item:
        return False
    if bool(item.get("graduated")):
        return True
    return str(item.get("status") or "") == "done" and str(item.get("doneReason") or "") == "graduated"


def item_is_better(
    cand: Dict[str, Any], cand_idx: int, best: Dict[str, Any], best_idx: int
) -> bool:
    """Keeper preference: lastReviewedAt > priority > earliest createdAt > first index."""
    lr_c = str(cand.get("lastReviewedAt") or "")
    lr_b = str(best.get("lastReviewedAt") or "")
    if lr_c != lr_b:
        return lr_c > lr_b
    pc = float(numeric_priority(cand.get("priority"), 0))
    pb = float(numeric_priority(best.get("priority"), 0))
    if pc != pb:
        return pc > pb
    cc = str(cand.get("createdAt") or "")
    cb = str(best.get("createdAt") or "")
    if cc != cb:
        return cc < cb
    return cand_idx < best_idx


def canonical_item_in_group(entries: List[Tuple[int, Dict[str, Any]]]) -> Dict[str, Any]:
    keeper_idx, keeper = entries[0]
    for cand_idx, cand in entries[1:]:
        if item_is_better(cand, cand_idx, keeper, keeper_idx):
            keeper, keeper_idx = cand, cand_idx
    return keeper


def numeric_priority(raw: Any, fallback: int) -> Any:
    """Return a guaranteed non-null finite numeric priority (int when whole, else float)."""
    if isinstance(raw, bool) or raw is None:
        return fallback
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float):
        if not math.isfinite(raw):
            return fallback
        return int(raw) if raw.is_integer() else raw
    try:
        val = float(raw)
        if not math.isfinite(val):
            return fallback
        return int(val) if val.is_integer() else val
    except (TypeError, ValueError):
        return fallback


def clamp_business_priority(raw: Any, fallback: int) -> int:
    """Normalize and clamp priority to integer in [1, 10] for cross-bot v2 contract."""
    val = numeric_priority(raw, fallback)
    try:
        rounded = int(round(float(val)))
    except (TypeError, ValueError, OverflowError):
        rounded = int(fallback)
    return max(1, min(10, rounded))


def queue_item_tags(fm: Dict[str, Any]) -> List[str]:
    return [t for t in extract_fm_tags(fm) if t.startswith(("Project/", "Area/"))]


# ---------------------------------------------------------------------------
# State schema (v3, backward compatible with v1/v2)
# ---------------------------------------------------------------------------


def new_subskill(subskill_id: str, h2: str) -> Dict[str, Any]:
    return {
        "id": subskill_id,
        "h2": h2,
        "level": 0,
        "independentChecks": 0,
        "unpromptedRecallPassed": False,
        "deferred": False,
        "readAt": None,
        "lastCheckedAt": None,
        "lastCheckedDate": None,
        "passedAt": None,
        "misconceptions": [],
        "nextProbe": "",
    }


def bootstrap_state(
    topic_id: str,
    rel_path: str,
    title: str,
    h2_claims: List[str],
    *,
    triaged: bool = False,
) -> Dict[str, Any]:
    subskills = [new_subskill(f"SS{i}", h2) for i, h2 in enumerate(h2_claims, start=1)]
    return {
        "schemaVersion": SCHEMA_VERSION,
        "topicId": topic_id,
        "relPath": rel_path,
        "title": title or topic_id,
        "stage": "S2",
        "subStage": "S2b" if triaged else "S2a",
        "triaged": bool(triaged),
        "overallLevel": 0,
        "overallPercent": 0,
        "graduated": False,
        "graduatedAt": None,
        "updatedAt": utc_now_iso(),
        "lastSessionAt": None,
        "nextFocus": [],
        "subskills": subskills,
        "mnFlashcardQueue": [],
        "history": [],
    }


def compute_sub_stage(
    subskills: List[Dict[str, Any]], *, triaged: bool, graduated: bool = False
) -> str:
    levels = [int(s.get("level") or 0) for s in subskills]
    if levels and min(levels) >= 4:
        return "S4" if graduated else "S3"
    return "S2b" if triaged else "S2a"


def ensure_state_v3_fields(state: Dict[str, Any]) -> Dict[str, Any]:
    """Migrate a v1/v2 state to v3 in memory while staying backward compatible."""
    state["schemaVersion"] = SCHEMA_VERSION
    state.setdefault("graduated", False)
    state.setdefault("graduatedAt", None)
    subskills = state.setdefault("subskills", [])
    has_progress = False
    for sub in subskills:
        if not isinstance(sub, dict):
            continue
        level = int(sub.get("level") or 0)
        if level > 0:
            has_progress = True
        sub.setdefault("deferred", False)
        sub["deferred"] = bool(sub.get("deferred"))
        if "passedAt" not in sub:
            sub["passedAt"] = (sub.get("lastCheckedAt") or state.get("updatedAt") or None) if level >= 4 else None
        if "readAt" not in sub:
            sub["readAt"] = (sub.get("lastCheckedAt") or state.get("updatedAt") or None) if level >= 1 else None
        elif sub.get("readAt") is None and level >= 1:
            sub["readAt"] = sub.get("lastCheckedAt") or state.get("updatedAt") or None
        if "lastCheckedDate" not in sub or sub.get("lastCheckedDate") is None:
            sub["lastCheckedDate"] = (
                iso_to_local_date_key(sub.get("lastCheckedAt"))
                if sub.get("lastCheckedAt")
                else None
            )
    if "triaged" not in state or state["triaged"] is None:
        state["triaged"] = bool(
            has_progress or bool(state.get("history")) or bool(state.get("graduated"))
        )
    else:
        state["triaged"] = bool(state["triaged"])
    state["subStage"] = compute_sub_stage(
        subskills,
        triaged=bool(state["triaged"]),
        graduated=bool(state.get("graduated")),
    )
    return state


def load_socratic_state(state_dir: Path, topic_id: str) -> Optional[Dict[str, Any]]:
    path = socratic_state_path(state_dir, topic_id)
    if not path.is_file():
        return None
    try:
        return ensure_state_v3_fields(load_json(path))
    except (json.JSONDecodeError, OSError):
        return None


def compute_overall(
    subskills: List[Dict[str, Any]], graduated: bool = False
) -> Tuple[int, int, str]:
    levels = [int(s.get("level") or 0) for s in subskills]
    if not levels:
        return 0, 0, "S2"
    overall_level = min(levels)
    overall_percent = round(sum(levels) / (len(levels) * 5) * 100)
    if overall_level <= 3:
        stage = "S2"
    elif graduated:
        stage = "S4"
    else:
        stage = "S3"
    return overall_level, overall_percent, stage


def compute_session_plan(
    subskills: List[Dict[str, Any]],
    *,
    graduated_flag: bool,
    triaged: bool = False,
    require_s3: bool = False,
    skipped: bool = False,
    focus_level: Optional[int] = None,
    upgraded_levels: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """Deterministic v3 stage/subStage/title/schedule plan; never touches business priority."""
    levels = [int(s.get("level") or 0) for s in subskills]
    read_count = sum(1 for lv in levels if lv >= 1)
    passed_count = sum(1 for lv in levels if lv >= 4)
    deferred_count = sum(
        1 for s in subskills if bool(s.get("deferred")) and int(s.get("level") or 0) < 4
    )
    total = len(levels)

    def s2_title_prefix(sub_stage: str) -> str:
        if sub_stage == "S2a":
            return S2A_TITLE_PREFIX
        suffix = f" · 延{deferred_count}" if deferred_count > 0 else ""
        return f"[S2 · 读{read_count}/{total} · 通{passed_count}/{total}{suffix}]"

    def s2_interval() -> int:
        if skipped:
            return SKIPPED_INTERVAL_DAYS
        if focus_level is not None:
            eff_level: Optional[int] = focus_level
        elif upgraded_levels:
            eff_level = max(upgraded_levels)
        else:
            eff_level = None
        if eff_level is not None and eff_level >= 3:
            return 2
        return 1

    if not levels:
        sub_stage = "S2b" if triaged else "S2a"
        return {
            "stage": "S2",
            "subStage": sub_stage,
            "intervalDays": SKIPPED_INTERVAL_DAYS if skipped else 1,
            "titlePrefix": s2_title_prefix(sub_stage),
            "titleLevel": 0,
            "dormant": False,
            "readCount": 0,
            "passedCount": 0,
            "deferredCount": 0,
            "totalH2s": 0,
        }

    below = [level for level in levels if level < 4]
    if below:
        sub_stage = "S2b" if triaged else "S2a"
        return {
            "stage": "S2",
            "subStage": sub_stage,
            "intervalDays": s2_interval(),
            "titlePrefix": s2_title_prefix(sub_stage),
            "titleLevel": 0 if sub_stage == "S2a" else (max(levels) if read_count > 0 else 0),
            "dormant": False,
            "readCount": read_count,
            "passedCount": passed_count,
            "deferredCount": deferred_count,
            "totalH2s": total,
        }

    if graduated_flag and not require_s3:
        return {
            "stage": "S4",
            "subStage": "S4",
            "intervalDays": 0,
            "titlePrefix": GRADUATED_TITLE_PREFIX,
            "titleLevel": 5,
            "dormant": True,
            "readCount": read_count,
            "passedCount": passed_count,
            "deferredCount": deferred_count,
            "totalH2s": total,
        }

    return {
        "stage": "S3",
        "subStage": "S3",
        "intervalDays": SKIPPED_INTERVAL_DAYS if skipped else S3_INTERVAL_DAYS,
        "titlePrefix": S3_TITLE_PREFIX,
        "titleLevel": 4,
        "dormant": False,
        "readCount": read_count,
        "passedCount": passed_count,
        "deferredCount": deferred_count,
        "totalH2s": total,
    }


def parse_token_list(raw: Any) -> List[str]:
    if raw is None:
        return []
    items: List[str] = []
    sources = raw if isinstance(raw, (list, tuple)) else [raw]
    for src in sources:
        for part in str(src).split(","):
            token = part.strip()
            if token and token not in items:
                items.append(token)
    return items


def resolve_subskill_target(subskills: List[Dict[str, Any]], token: str) -> Dict[str, Any]:
    wanted = str(token or "").strip()
    for sub in subskills:
        if str(sub.get("id") or "") == wanted:
            return sub
    for sub in subskills:
        if str(sub.get("h2") or "") == wanted:
            return sub
    available = ", ".join(f"{s.get('id')}({s.get('h2')})" for s in subskills)
    raise ValueError(
        f"Subskill `{wanted}` not found (expected id or exact H2 heading). Available: {available}"
    )


def apply_defer_changes(
    subskills: List[Dict[str, Any]],
    defer_tokens: List[str],
    undefer_tokens: List[str],
) -> Dict[str, List[str]]:
    defer_targets = [resolve_subskill_target(subskills, tok) for tok in defer_tokens]
    undefer_targets = [resolve_subskill_target(subskills, tok) for tok in undefer_tokens]
    defer_ids = {str(s["id"]) for s in defer_targets}
    undefer_ids = {str(s["id"]) for s in undefer_targets}
    overlap = sorted(defer_ids & undefer_ids)
    if overlap:
        raise ValueError(f"Subskill(s) cannot be both deferred and undeferred: {', '.join(overlap)}")
    deferred_changed: List[str] = []
    undeferred_changed: List[str] = []
    for sub in defer_targets:
        if not sub.get("deferred"):
            sub["deferred"] = True
            deferred_changed.append(str(sub["id"]))
    for sub in undefer_targets:
        if sub.get("deferred"):
            sub["deferred"] = False
            undeferred_changed.append(str(sub["id"]))
    return {"deferred": deferred_changed, "undeferred": undeferred_changed}


def validate_subskills(subskills: List[Dict[str, Any]]) -> None:
    seen: set = set()
    for item in subskills:
        sid = str(item.get("id") or "").strip()
        if not sid:
            raise ValueError("Every subskill must have a non-empty `id`")
        if sid in seen:
            raise ValueError(f"Duplicate subskill id `{sid}`")
        seen.add(sid)
        level = item.get("level")
        if not isinstance(level, int) or isinstance(level, bool):
            raise ValueError(f"Subskill `{sid}` level must be an integer, got `{level!r}`")
        if level < 0 or level > 5:
            raise ValueError(f"Subskill `{sid}` level must be 0..5, got `{level}`")
        checks = item.get("independentChecks", 0)
        if not isinstance(checks, int) or isinstance(checks, bool) or checks < 0:
            raise ValueError(f"Subskill `{sid}` independentChecks must be a non-negative integer")


def merge_incoming_state(
    base: Dict[str, Any],
    incoming: Dict[str, Any],
    now: str,
    *,
    today_date: Optional[str] = None,
    force_same_day: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Merge a full or partial session JSON onto the base state; return (state, diff)."""
    eff_today = parse_date_key(today_date) if today_date else today_date_key()
    diff: Dict[str, Any] = {}
    state = ensure_state_v3_fields(json.loads(json.dumps(base)))

    if incoming.get("title"):
        state["title"] = str(incoming["title"])
    for key in ("topicId", "relPath"):
        if incoming.get(key):
            state[key] = incoming[key]
    state["schemaVersion"] = SCHEMA_VERSION

    if "triaged" in incoming and incoming["triaged"] is not None:
        new_triaged = bool(incoming["triaged"])
        if state.get("triaged") != new_triaged:
            diff["triaged"] = [bool(state.get("triaged")), new_triaged]
        state["triaged"] = new_triaged

    check_keys = {
        "level",
        "independentChecks",
        "unpromptedRecallPassed",
        "lastCheckedAt",
        "lastCheckedDate",
        "misconceptions",
        "nextProbe",
    }

    if "subskills" in incoming:
        if not isinstance(incoming["subskills"], list):
            raise ValueError("`subskills` must be a list")
        by_id = {s.get("id"): s for s in state.setdefault("subskills", [])}
        new_ids: List[str] = []
        level_changes: Dict[str, List[Any]] = {}
        upgraded_levels: List[int] = []
        for raw in incoming["subskills"]:
            if not isinstance(raw, dict):
                raise ValueError("Each entry in `subskills` must be an object")
            sid = str(raw.get("id") or "").strip()
            if not sid:
                raise ValueError("Each `subskills` entry needs an `id`")
            target = by_id.get(sid)
            is_new = target is None
            if is_new:
                target = new_subskill(sid, str(raw.get("h2") or ""))
                by_id[sid] = target
                new_ids.append(sid)

            prev_level = int(target.get("level") or 0)
            prev_checks = int(target.get("independentChecks") or 0)
            prev_unprompted = bool(target.get("unpromptedRecallPassed"))
            prev_last_checked_at = target.get("lastCheckedAt")
            prev_last_checked_date = target.get("lastCheckedDate")

            if "level" in raw:
                new_level_raw = raw["level"]
                if not isinstance(new_level_raw, int) or isinstance(new_level_raw, bool):
                    raise ValueError(
                        f"Subskill `{sid}` level must be an integer, got `{new_level_raw!r}`"
                    )
                if new_level_raw < 0 or new_level_raw > 5:
                    raise ValueError(
                        f"Subskill `{sid}` level must be 0..5, got `{new_level_raw}`"
                    )
                eff_unprompted = bool(raw.get("unpromptedRecallPassed", prev_unprompted))
                if not force_same_day:
                    if prev_level == 0 and new_level_raw > 1:
                        raise ValueError(
                            f"Subskill `{sid}` first-read cap violated: cannot jump "
                            f"from L0 directly to L{new_level_raw} in one session "
                            f"(max allowed is L1; pass --force-same-day to override)."
                        )
                    if prev_level < 4 and new_level_raw >= 4:
                        if prev_last_checked_date is None or prev_last_checked_date >= eff_today:
                            raise ValueError(
                                f"Subskill `{sid}` cross-day L4 guard violated: "
                                f"cannot promote L{prev_level} -> L{new_level_raw} on `{eff_today}` "
                                f"(lastCheckedDate={prev_last_checked_date!r} must be strictly before "
                                f"`{eff_today}`; pass --force-same-day to override)."
                            )
                        if not eff_unprompted:
                            raise ValueError(
                                f"Subskill `{sid}` L4 guard violated: "
                                f"promoting L{prev_level} -> L{new_level_raw} requires "
                                f"`unpromptedRecallPassed=true` (pass --force-same-day to override)."
                            )

            for key in (
                "h2",
                "level",
                "independentChecks",
                "unpromptedRecallPassed",
                "lastCheckedAt",
                "lastCheckedDate",
                "misconceptions",
                "nextProbe",
                "passedAt",
                "readAt",
                "deferred",
            ):
                if key in raw:
                    if key == "level" and target.get("level") != raw[key]:
                        level_changes[sid] = [target.get("level"), raw[key]]
                    target[key] = raw[key]

            if "level" in raw:
                level = int(raw.get("level") or 0)
                if level > prev_level:
                    upgraded_levels.append(level)
                    target["deferred"] = False
                if level >= 1 and not target.get("readAt"):
                    target["readAt"] = now
                if level >= 4:
                    if not target.get("passedAt"):
                        target["passedAt"] = now
                else:
                    target["passedAt"] = None

            new_level = int(target.get("level") or 0)
            new_checks = int(target.get("independentChecks") or 0)
            new_unprompted = bool(target.get("unpromptedRecallPassed"))
            check_changed = (
                (is_new and (new_level > 0 or new_checks > 0 or new_unprompted))
                or (
                    not is_new
                    and (
                        new_level != prev_level
                        or new_checks != prev_checks
                        or new_unprompted != prev_unprompted
                    )
                )
            )
            new_at_raw = raw.get("lastCheckedAt")
            new_date_raw = raw.get("lastCheckedDate")
            new_at_nonempty = isinstance(new_at_raw, str) and bool(new_at_raw.strip())
            new_date_nonempty = isinstance(new_date_raw, str) and bool(new_date_raw.strip())
            has_new_at = (
                "lastCheckedAt" in raw and new_at_nonempty and new_at_raw != prev_last_checked_at
            )
            has_new_date = (
                "lastCheckedDate" in raw and new_date_nonempty and new_date_raw != prev_last_checked_date
            )

            if check_changed:
                if not has_new_at:
                    target["lastCheckedAt"] = now
                if not has_new_date:
                    target["lastCheckedDate"] = (
                        iso_to_local_date_key(new_at_raw) or eff_today
                        if has_new_at
                        else eff_today
                    )
            elif any(k in raw for k in check_keys):
                if has_new_at and ("lastCheckedDate" not in raw or not new_date_nonempty):
                    target["lastCheckedDate"] = iso_to_local_date_key(new_at_raw) or eff_today
                elif new_level > 0:
                    if "lastCheckedAt" not in raw or not new_at_nonempty:
                        target["lastCheckedAt"] = now
                    if "lastCheckedDate" not in raw or not new_date_nonempty:
                        target["lastCheckedDate"] = (
                            iso_to_local_date_key(new_at_raw) or eff_today
                            if new_at_nonempty
                            else eff_today
                        )

        if level_changes:
            diff["subskillLevels"] = level_changes
        if upgraded_levels:
            diff["upgradedLevels"] = upgraded_levels
        for sid in new_ids:
            if sid not in [s["id"] for s in state["subskills"]]:
                state["subskills"].append(by_id[sid])

    validate_subskills(state.get("subskills", []))

    if "nextFocus" in incoming:
        focus = incoming["nextFocus"]
        if not isinstance(focus, list) or not all(isinstance(x, str) for x in focus):
            raise ValueError("`nextFocus` must be a list of strings")
        diff["nextFocus"] = [state.get("nextFocus"), focus]
        state["nextFocus"] = list(focus)

    if "mnFlashcardQueue" in incoming:
        queue = incoming["mnFlashcardQueue"]
        if not isinstance(queue, list):
            raise ValueError("`mnFlashcardQueue` must be a list")
        merged: List[Dict[str, Any]] = []
        seen_keys: set = set()
        for item in list(queue) + list(state.get("mnFlashcardQueue") or []):
            key = (
                str(item.get("id"))
                if isinstance(item, dict) and item.get("id")
                else json.dumps(item, ensure_ascii=False, sort_keys=True)
            )
            if key in seen_keys:
                continue
            seen_keys.add(key)
            merged.append(item)
        diff["mnFlashcardQueue"] = [len(state.get("mnFlashcardQueue") or []), len(merged)]
        state["mnFlashcardQueue"] = merged

    if "historyEntry" in incoming:
        entry = incoming["historyEntry"]
        record = {"at": now, "entry": entry} if not isinstance(entry, dict) else {"at": now, **entry}
        state.setdefault("history", []).append(record)
        diff["historyAppended"] = 1

    before_overall = (state.get("overallLevel"), state.get("overallPercent"), state.get("stage"))
    overall_level, overall_percent, stage = compute_overall(
        state.get("subskills", []), graduated=bool(state.get("graduated"))
    )
    state["overallLevel"] = overall_level
    state["overallPercent"] = overall_percent
    state["stage"] = stage
    state["subStage"] = compute_sub_stage(
        state.get("subskills", []),
        triaged=bool(state.get("triaged")),
        graduated=bool(state.get("graduated")),
    )
    state["updatedAt"] = now
    state["lastSessionAt"] = now
    if before_overall != (overall_level, overall_percent, stage):
        diff["overall"] = [list(before_overall), [overall_level, overall_percent, stage]]
    return state, diff


def commit_state_and_queue(
    state_dir: Path,
    *,
    dry_run: bool,
    ops: List[Dict[str, Any]],
    state_writes: Optional[Dict[Path, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Commit `orca-ir-queue` ops FIRST (atomic), then atomically write `socratic-state` files."""
    writes = dict(state_writes or {})
    if dry_run:
        if ops:
            run_orca_sync_batch(ops, state_dir=state_dir, dry_run=True)
        return {
            "dryRun": True,
            "wouldWriteState": bool(writes),
            "wouldWriteStateCount": len(writes),
            "wouldRunOpsCount": len(ops),
            "changed": bool(ops or writes),
        }

    if ops:
        run_orca_sync_batch(ops, state_dir=state_dir, dry_run=False)

    for path, data in writes.items():
        atomic_write_json(path, data)

    return {
        "dryRun": False,
        "wroteState": bool(writes),
        "wroteStateCount": len(writes),
        "ranOpsCount": len(ops),
        "changed": bool(ops or writes),
    }


# ---------------------------------------------------------------------------
# Subcommand implementations
# ---------------------------------------------------------------------------


def cmd_due(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    items_raw = list_queue_items(state_dir, source_kind="study", status="all")
    as_of = parse_date_key(args.as_of or today_date_key())

    path_groups: Dict[str, List[Dict[str, Any]]] = {}
    for it in items_raw:
        src = item_source_path(it)
        if src:
            path_groups.setdefault(src, []).append(it)

    items: List[Dict[str, Any]] = []
    for it in items_raw:
        src = item_source_path(it)
        if not src.startswith(f"{STUDY_REL}/"):
            continue
        status = str(it.get("status") or "")
        next_review = it.get("nextReviewAt")
        dormant = iso_year(next_review) >= DORMANT_YEAR
        suspended = status == "suspended"
        terminal = status in TERMINAL_QUEUE_STATUSES
        if (dormant or terminal or suspended) and not args.include_dormant:
            continue
        is_due = (
            not dormant
            and not suspended
            and not terminal
            and is_review_due_on_date(next_review, as_of)
        )

        topic_id = Path(src).stem
        frontmatter_status = None
        h1 = None
        note_path = safe_resolve_under(vault, src)
        if note_path.is_file():
            text = note_path.read_text(encoding="utf-8")
            frontmatter_status = parse_frontmatter(text).get("状态")
            h1 = parse_h1_title(text)

        if frontmatter_status == "雏形":
            continue

        state = load_socratic_state(state_dir, topic_id)
        if state is not None:
            socratic = {
                "initialized": True,
                "file": normalize_rel_path(str(socratic_state_path(state_dir, topic_id)), state_dir),
                "overallLevel": state.get("overallLevel"),
                "overallPercent": state.get("overallPercent"),
                "stage": state.get("stage"),
                "subStage": state.get("subStage"),
                "triaged": bool(state.get("triaged")),
                "graduated": bool(state.get("graduated")),
            }
        else:
            socratic = {"initialized": False, "overallLevel": None}

        items.append(
            {
                "id": it.get("id"),
                "topicId": topic_id,
                "path": src,
                "status": status,
                "dormant": dormant,
                "priorityScore": it.get("priority"),
                "nextReviewAt": next_review,
                "deferCount": int(it.get("deferCount") or 0),
                "graduated": bool(it.get("graduated")),
                "doneReason": it.get("doneReason"),
                "isDue": is_due,
                "duplicate": len(path_groups.get(src, [])) > 1,
                "title": it.get("title"),
                "frontmatterStatus": frontmatter_status,
                "h1": h1,
                "socraticState": socratic,
            }
        )

    items.sort(key=lambda it: (not it["isDue"], -(float(numeric_priority(it["priorityScore"], 0))), str(it["nextReviewAt"] or "")))
    if args.limit is not None:
        items = items[: args.limit]

    duplicates = [
        {"path": src, "count": len(grp), "ids": [str(x.get("id")) for x in grp]}
        for src, grp in sorted(path_groups.items())
        if len(grp) > 1
    ]
    return {
        "vault": str(vault),
        "stateDir": str(state_dir),
        "sourceDeck": SOURCE_DECK_LABEL,
        "asOf": as_of,
        "count": len(items),
        "duplicates": duplicates,
        "items": items,
    }


def cmd_status(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, abs_path = resolve_topic_selector(args.topic, vault)
    text = abs_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    h1 = parse_h1_title(text) or topic_id
    h2_claims = parse_h2_claims(text)
    h2_sections = parse_h2_sections_with_notes(text)
    section_by_h2 = {s["h2"]: s for s in h2_sections}

    study_items = list_queue_items(state_dir, source_kind="study", status="all")
    matches = find_study_items_by_path(study_items, rel_path)
    queue_info: Dict[str, Any] = {
        "sourceDeck": SOURCE_DECK_LABEL,
        "present": len(matches) > 0,
        "matchCount": len(matches),
    }
    if matches:
        _, it = matches[0]
        queue_info.update(
            {
                "itemId": it.get("id"),
                "title": it.get("title"),
                "status": it.get("status"),
                "priority": it.get("priority"),
                "intervalDays": it.get("intervalDays"),
                "nextReviewAt": it.get("nextReviewAt"),
                "lastReviewedAt": it.get("lastReviewedAt"),
                "deferCount": int(it.get("deferCount") or 0),
                "graduated": bool(it.get("graduated")),
                "doneReason": it.get("doneReason"),
                "tags": it.get("tags") or [],
            }
        )

    sp = socratic_state_path(state_dir, topic_id)
    if sp.is_file():
        state_info: Dict[str, Any] = {
            "initialized": True,
            "file": str(sp),
            "data": ensure_state_v3_fields(load_json(sp)),
        }
    else:
        preview = bootstrap_state(topic_id, rel_path, h1, h2_claims)
        preview["updatedAt"] = None
        state_info = {"initialized": False, "synthesizedPreview": preview}

    return {
        "vault": str(vault),
        "stateDir": str(state_dir),
        "topicId": topic_id,
        "relPath": rel_path,
        "absolutePath": str(abs_path),
        "frontmatter": {
            "状态": fm.get("状态"),
            "tags": fm.get("tags"),
            "mn_roots": fm.get("mn_roots"),
        },
        "h1": h1,
        "h2Claims": [
            {"id": f"SS{i}", "h2": h2, "noteIds": section_by_h2.get(h2, {}).get("noteIds", [])}
            for i, h2 in enumerate(h2_claims, start=1)
        ],
        "queue": queue_info,
        "state": state_info,
    }


def collect_project_alias_map(vault: Path) -> Dict[str, str]:
    alias_map: Dict[str, str] = {}
    try:
        project_dir = safe_resolve_under(vault, PROJECT_REL)
    except ValueError:
        return alias_map
    if not project_dir.is_dir():
        return alias_map
    for proj_file in sorted(project_dir.glob("*.md")):
        stem = proj_file.stem
        canon = stem.lower()
        try:
            safe_proj = safe_resolve_under(vault, (Path(PROJECT_REL) / proj_file.name).as_posix())
            fm = parse_frontmatter(safe_proj.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            continue
        alias_map[canon] = canon
        for tag in extract_fm_tags(fm):
            if tag.startswith("Project/"):
                alias_map[tag.lower()] = canon
                alias_map[tag[len("Project/"):].strip().lower()] = canon
        for alias in extract_fm_list(fm, "aliases"):
            val = alias[1:].strip() if alias.startswith("#") else alias
            if val.startswith("Project/"):
                alias_map[val.lower()] = canon
                alias_map[val[len("Project/"):].strip().lower()] = canon
    return alias_map


def canonical_project_keys(tags: List[str], alias_map: Dict[str, str]) -> set:
    keys = set()
    for raw in tags:
        val = str(raw).strip()
        if not val:
            continue
        low = val.lower()
        if low in alias_map:
            keys.add(alias_map[low])
        elif val.startswith("Project/"):
            stripped = val[len("Project/"):].strip().lower()
            keys.add(alias_map.get(stripped, stripped))
        else:
            keys.add(low)
    return keys


def extract_block_excerpt(
    vault: Path,
    rel_path: str,
    block_id: Optional[str],
    *,
    max_lines: int = 6,
    max_chars: int = 500,
) -> str:
    if not rel_path or not block_id:
        return ""
    fp = safe_resolve_under(vault, rel_path)
    if not fp.is_file():
        return ""
    try:
        lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return ""
    bid = block_id.lstrip("^")
    pattern = re.compile(rf"(?:^|\s)\^{re.escape(bid)}(?:\s|$)")
    start_idx: Optional[int] = None
    for idx, line in enumerate(lines):
        if pattern.search(line):
            start_idx = idx
            break
    if start_idx is None:
        return ""
    collected = [lines[start_idx].rstrip()]
    for follow in lines[start_idx + 1 :]:
        if len(collected) >= max_lines:
            break
        if follow.startswith((" ", "\t")) and follow.strip():
            collected.append(follow.rstrip())
        else:
            break
    excerpt = "\n".join(collected)
    if len(excerpt) > max_chars:
        excerpt = excerpt[: max_chars - 1].rstrip() + "…"
    return excerpt


def collect_due_study_items(
    vault: Path, state_dir: Path, today: str
) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Read `study` items from `orca-ir-queue` and return `(source_label, s2_candidates, due_s3)`."""
    items_raw = list_queue_items(state_dir, source_kind="study", status="active")
    path_groups: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
    for i, it in enumerate(items_raw):
        src = item_source_path(it)
        if src.startswith(f"{STUDY_REL}/"):
            path_groups.setdefault(src, []).append((i, it))

    s2_candidates: List[Dict[str, Any]] = []
    due_s3: List[Dict[str, Any]] = []

    for rel_path, entries in sorted(path_groups.items()):
        it = canonical_item_in_group(entries)
        status = str(it.get("status") or "")
        next_review = it.get("nextReviewAt")
        if status != "active" or iso_year(next_review) >= DORMANT_YEAR:
            continue
        if not is_review_due_on_date(next_review, today):
            continue

        topic_id = Path(rel_path).stem
        note_path = safe_resolve_under(vault, rel_path)
        fm: Dict[str, Any] = {}
        h1 = topic_id
        h2_claims: List[str] = []
        if note_path.is_file():
            md_text = note_path.read_text(encoding="utf-8")
            fm = parse_frontmatter(md_text)
            h1 = parse_h1_title(md_text) or topic_id
            h2_claims = parse_h2_claims(md_text)

        if fm.get("状态") == "雏形":
            continue

        loaded_state = load_socratic_state(state_dir, topic_id)
        if loaded_state is not None:
            state = ensure_state_v3_fields(loaded_state)
            initialized = True
        else:
            state = bootstrap_state(topic_id, rel_path, h1, h2_claims)
            initialized = False

        if bool(state.get("graduated")) and state.get("subStage") == "S4":
            continue

        business_priority = clamp_business_priority(it.get("priority"), derive_business_priority(vault, fm))

        tags = extract_fm_tags(fm)
        project_tags = sorted(t for t in tags if t.startswith("Project/"))
        area_tags = sorted(t for t in tags if t.startswith("Area/"))

        subskills = state.get("subskills") or []
        read_count = sum(1 for s in subskills if int(s.get("level") or 0) >= 1)
        passed_count = sum(1 for s in subskills if int(s.get("level") or 0) >= 4)
        deferred_count = sum(
            1 for s in subskills if bool(s.get("deferred")) and int(s.get("level") or 0) < 4
        )
        total_h2s = len(subskills)

        item_base = {
            "topicId": topic_id,
            "path": rel_path,
            "pointId": it.get("id"),
            "title": h1,
            "queueTitle": it.get("title"),
            "businessPriority": business_priority,
            "nextReviewAt": next_review,
            "stage": state.get("stage"),
            "subStage": state.get("subStage"),
            "triaged": bool(state.get("triaged")),
            "initialized": initialized,
            "overallLevel": state.get("overallLevel"),
            "readCount": read_count,
            "passedCount": passed_count,
            "deferredCount": deferred_count,
            "totalH2s": total_h2s,
            "projectTags": project_tags,
            "areaTags": area_tags,
        }

        if state.get("subStage") == "S3":
            due_s3.append(item_base)
        else:
            rec = recommend_pick_action(state, today)
            s2_candidates.append({**item_base, **rec})

    sort_key = lambda it: (-it["businessPriority"], str(it["nextReviewAt"] or ""), it["topicId"])
    due_s3.sort(key=sort_key)
    s2_candidates.sort(key=sort_key)
    return SOURCE_DECK_LABEL, s2_candidates, due_s3


def collect_due_guide_items(vault: Path, state_dir: Path, today: str) -> List[Dict[str, Any]]:
    """Read active due `guide` items from `orca-ir-queue`."""
    raw_items = list_queue_items(state_dir, source_kind="guide", status="active")
    items: List[Dict[str, Any]] = []
    for it in raw_items:
        status = str(it.get("status") or "").strip().lower()
        if status != "active":
            continue
        next_review = it.get("nextReviewAt")
        if iso_year(next_review) >= DORMANT_YEAR:
            continue
        if not is_review_due_on_date(next_review, today):
            continue

        rel_path = item_source_path(it)
        fm: Dict[str, Any] = {}
        if rel_path:
            fp = safe_resolve_under(vault, rel_path)
            if fp.is_file():
                try:
                    fm = parse_frontmatter(fp.read_text(encoding="utf-8", errors="ignore"))
                except OSError:
                    fm = {}
        guide_status = str(fm.get("status") or "active").strip().lower()
        if guide_status in ("dormant", "archived"):
            continue

        point_id = str(it.get("id") or "")
        raw_bid = it.get("blockId")
        block_id = str(raw_bid).strip().lstrip("^") if isinstance(raw_bid, str) and raw_bid.strip() else None
        raw_kind = str(it.get("guidePointKind") or "").strip().lower()
        guide_point_kind = raw_kind if raw_kind in ("base", "snag") else (
            "snag" if "卡点" in str(it.get("title") or "") else "base"
        )
        default_prio = 7 if guide_point_kind == "snag" else 5
        business_priority = clamp_business_priority(it.get("priority"), default_prio)

        tags = extract_fm_tags(fm)
        project_tags = sorted(
            set(extract_fm_list(fm, "projects") + [t for t in tags if t.startswith("Project/")])
        )
        area_tags = sorted(
            set(extract_fm_list(fm, "areas") + [t for t in tags if t.startswith("Area/")])
        )
        title = str(it.get("title") or block_id or point_id)
        excerpt = extract_block_excerpt(vault, rel_path, block_id)
        item_id = block_id or point_id

        items.append(
            {
                "kind": "reading_guide",
                "deck": SOURCE_DECK_LABEL,
                "itemId": item_id,
                "pointId": point_id,
                "blockId": block_id,
                "path": rel_path,
                "title": title,
                "guidePointKind": guide_point_kind,
                "mode": "guide_snag" if guide_point_kind == "snag" else "guide_base",
                "businessPriority": business_priority,
                "nextReviewAt": next_review,
                "projectTags": project_tags,
                "areaTags": area_tags,
                "guideStatus": guide_status,
                "blockExcerpt": excerpt,
            }
        )

    items.sort(key=lambda it: (-it["businessPriority"], str(it["nextReviewAt"] or ""), it["itemId"]))
    return items


def interleave_rolling_queue(
    candidates: List[Dict[str, Any]],
    *,
    alias_map: Dict[str, str],
    id_field: str = "itemId",
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    pool = sorted(
        candidates,
        key=lambda it: (-it["businessPriority"], str(it["nextReviewAt"] or ""), str(it.get(id_field) or "")),
    )
    ordered: List[Dict[str, Any]] = []
    while pool and (limit is None or len(ordered) < limit):
        pos = len(ordered)
        if pos % 3 == 2:
            window = ordered[-2:]
            window_projects = set()
            window_areas = set()
            for w in window:
                window_projects.update(canonical_project_keys(w.get("projectTags") or [], alias_map))
                window_areas.update(w.get("areaTags") or [])

            def dendrite_key(cand: Dict[str, Any]) -> Tuple[int, int, int, str, str]:
                cand_projects = canonical_project_keys(cand.get("projectTags") or [], alias_map)
                cand_areas = set(cand.get("areaTags") or [])
                proj_overlap = 1 if (cand_projects & window_projects) else 0
                area_overlap = 1 if (cand_areas & window_areas) else 0
                return (
                    proj_overlap,
                    area_overlap,
                    -cand["businessPriority"],
                    str(cand["nextReviewAt"] or ""),
                    str(cand.get(id_field) or ""),
                )

            best_idx = min(range(len(pool)), key=lambda i: dendrite_key(pool[i]))
            chosen = pool.pop(best_idx)
            proj_overlap = bool(
                canonical_project_keys(chosen.get("projectTags") or [], alias_map) & window_projects
            )
            ordered.append(
                {**chosen, "slot": "dendrite", "dendriteFallback": proj_overlap, "order": pos + 1}
            )
        else:
            chosen = pool.pop(0)
            ordered.append(
                {**chosen, "slot": "main", "dendriteFallback": False, "order": pos + 1}
            )
    return ordered


def recommend_pick_action(state: Dict[str, Any], today_date: str) -> Dict[str, Any]:
    subskills = state.get("subskills") or []
    triaged = bool(state.get("triaged"))

    def brief(sub: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": sub.get("id"),
            "h2": sub.get("h2"),
            "level": int(sub.get("level") or 0),
            "deferred": bool(sub.get("deferred")),
            "lastCheckedDate": sub.get("lastCheckedDate"),
        }

    if not triaged:
        return {
            "mode": "triage_and_read",
            "focusSubskill": None,
            "allSubskills": [brief(s) for s in subskills],
        }

    probe_candidates: List[Tuple[Tuple[int, str, int], Dict[str, Any]]] = []
    for idx, sub in enumerate(subskills):
        level = int(sub.get("level") or 0)
        if bool(sub.get("deferred")) or not (1 <= level <= 3):
            continue
        lcd = sub.get("lastCheckedDate")
        if lcd is not None and str(lcd) >= today_date:
            continue
        probe_candidates.append(((-level, str(lcd or ""), idx), sub))
    if probe_candidates:
        probe_candidates.sort(key=lambda item: item[0])
        return {
            "mode": "closed_book_probe",
            "focusSubskill": brief(probe_candidates[0][1]),
            "allSubskills": None,
        }

    for sub in subskills:
        if not bool(sub.get("deferred")) and int(sub.get("level") or 0) == 0:
            return {"mode": "open_book_read", "focusSubskill": brief(sub), "allSubskills": None}

    for sub in subskills:
        if bool(sub.get("deferred")) and int(sub.get("level") or 0) < 4:
            return {"mode": "undefer_read", "focusSubskill": brief(sub), "allSubskills": None}

    return {"mode": "cooldown", "focusSubskill": None, "allSubskills": None}


def cmd_pick(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    pick_all = bool(getattr(args, "all", False))
    if not pick_all and args.count < 1:
        raise ValueError("--count must be >= 1")
    today = parse_date_key(args.today or today_date_key())
    deck_name, s2_candidates, due_s3 = collect_due_study_items(vault, state_dir, today)

    if pick_all:
        alias_map = collect_project_alias_map(vault)
        picked = interleave_rolling_queue(s2_candidates, alias_map=alias_map, id_field="topicId", limit=None)
        effective_count = len(picked)
    else:
        count = args.count
        effective_count = count
        picked = []
        if s2_candidates:
            main_count = max(1, count - 1) if count >= 2 else count
            for cand in s2_candidates[:main_count]:
                picked.append({**cand, "slot": "main", "dendriteFallback": False})
            remaining = s2_candidates[main_count:]
            if count >= 2 and len(picked) < count and remaining:
                selected_projects = {p for it in picked for p in it["projectTags"]}
                selected_areas = {a for it in picked for a in it["areaTags"]}

                def dendrite_key(cand: Dict[str, Any]) -> Tuple[int, int, int, str, str]:
                    proj_overlap = 1 if (set(cand["projectTags"]) & selected_projects) else 0
                    area_overlap = 1 if (set(cand["areaTags"]) & selected_areas) else 0
                    return (
                        proj_overlap,
                        area_overlap,
                        -cand["businessPriority"],
                        str(cand["nextReviewAt"] or ""),
                        cand["topicId"],
                    )

                remaining.sort(key=dendrite_key)
                chosen = remaining[0]
                proj_overlap = bool(set(chosen["projectTags"]) & selected_projects)
                picked.append({**chosen, "slot": "dendrite", "dendriteFallback": proj_overlap})

    return {
        "vault": str(vault),
        "stateDir": str(state_dir),
        "sourceDeck": deck_name,
        "today": today,
        "count": effective_count,
        "all": pick_all,
        "dueS2Count": len(s2_candidates),
        "dueS3Count": len(due_s3),
        "picked": picked,
        "dueS3": due_s3,
    }


def _normalize_exclude_token(token: Any) -> str:
    return str(token or "").strip().lstrip("^").lower()


def cmd_queue(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    today = parse_date_key(args.today or today_date_key())
    deck_filter = str(args.deck or "all").strip().lower()
    if deck_filter not in ("all", "study", "guide"):
        raise ValueError("--deck must be one of: all, study, guide")
    limit = args.limit
    if limit is not None and limit < 1:
        raise ValueError("--limit must be >= 1")

    exclude_tokens = {
        _normalize_exclude_token(t)
        for t in parse_token_list(args.exclude)
        if _normalize_exclude_token(t)
    }

    study_items: List[Dict[str, Any]] = []
    due_s3: List[Dict[str, Any]] = []
    if deck_filter in ("all", "study"):
        study_deck_name, raw_s2, due_s3 = collect_due_study_items(vault, state_dir, today)
        for it in raw_s2:
            study_items.append(
                {**it, "kind": "study_s2", "deck": study_deck_name, "itemId": it["topicId"]}
            )

    guide_items: List[Dict[str, Any]] = []
    if deck_filter in ("all", "guide"):
        guide_items = collect_due_guide_items(vault, state_dir, today)

    raw_pool = study_items + guide_items
    excluded_count = 0
    pool: List[Dict[str, Any]] = []
    for it in raw_pool:
        keys = {
            _normalize_exclude_token(it.get("itemId")),
            _normalize_exclude_token(it.get("topicId")),
            _normalize_exclude_token(it.get("blockId")),
            _normalize_exclude_token(it.get("pointId")),
        }
        keys.discard("")
        if exclude_tokens and (keys & exclude_tokens):
            excluded_count += 1
            continue
        pool.append(it)

    alias_map = collect_project_alias_map(vault)
    items = interleave_rolling_queue(pool, alias_map=alias_map, id_field="itemId", limit=limit)

    return {
        "vault": str(vault),
        "stateDir": str(state_dir),
        "today": today,
        "deckFilter": deck_filter,
        "totalDueCount": len(raw_pool),
        "dueStudyS2Count": len(study_items),
        "dueGuideCount": len(guide_items),
        "dueS3Count": len(due_s3),
        "excludedCount": excluded_count,
        "items": items,
        "dueS3": due_s3,
    }


def cmd_init(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, abs_path = resolve_topic_selector(args.topic, vault)
    text = abs_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    h1 = parse_h1_title(text) or topic_id
    h2_claims = parse_h2_claims(text)
    sp = socratic_state_path(state_dir, topic_id)
    existed = sp.is_file()
    if existed and not args.force:
        raise ValueError(f"State already initialized at `{sp}`; pass --force to overwrite.")

    triaged = bool(getattr(args, "triaged", False))
    state = bootstrap_state(topic_id, rel_path, h1, h2_claims, triaged=triaged)
    plan = compute_session_plan(state.get("subskills", []), graduated_flag=False, triaged=triaged)

    ops: List[Dict[str, Any]] = []
    point_update: Optional[Dict[str, Any]] = None
    created_point = False
    if args.sync_weave:
        study_items = list_queue_items(state_dir, source_kind="study", status="all")
        matches = find_study_items_by_path(study_items, rel_path)
        if len(matches) > 1:
            raise ValueError(
                f"Duplicate items in orca-ir-queue for `{rel_path}`: run `socratic_ir.py dedupe` first."
            )
        new_title = f"{plan['titlePrefix']} {topic_id} {state['title']}"
        next_review_at = date_key_to_iso(date_key_add_days(today_date_key(), plan["intervalDays"]))
        derived_prio = derive_business_priority(vault, fm)
        tags = queue_item_tags(fm)
        if matches:
            _, item = matches[0]
            eff_prio = numeric_priority(item.get("priority"), derived_prio)
            if str(item.get("status") or "") in ("suspended", "done"):
                ops.append({
                    "op": "resume",
                    "id": item["id"],
                    "due": date_key_add_days(today_date_key(), plan["intervalDays"]),
                })
            patch: Dict[str, Any] = {
                "title": new_title,
                "topicId": topic_id,
                "tags": tags,
                "nextReviewAt": next_review_at,
                "intervalDays": plan["intervalDays"],
                "graduated": False,
            }
            if item.get("priority") is None:
                patch["priority"] = derived_prio
            ops.append({"op": "update", "id": item["id"], "patch": patch})
            point_update = {
                "pointId": item.get("id"),
                "titleBefore": item.get("title"),
                "titleAfter": new_title,
                "priorityScore": eff_prio,
                "changes": [{"field": "title", "before": item.get("title"), "after": new_title}],
            }
        else:
            created_point = True
            ops.append({
                "op": "upsert",
                "input": {
                    "kind": "input",
                    "sourceKind": "study",
                    "sourceRoot": "vault",
                    "sourcePath": rel_path,
                    "topicId": topic_id,
                    "title": new_title,
                    "status": "active",
                    "priority": derived_prio,
                    "nextReviewAt": next_review_at,
                    "intervalDays": plan["intervalDays"],
                    "graduated": False,
                    "tags": tags,
                },
            })
            point_update = {
                "pointId": None,
                "titleBefore": "",
                "titleAfter": new_title,
                "priorityScore": derived_prio,
                "changes": [{"field": "created", "before": None, "after": new_title}],
            }

    commit = commit_state_and_queue(
        state_dir,
        dry_run=args.dry_run,
        ops=ops,
        state_writes={sp: state},
    )
    return {
        "topicId": topic_id,
        "relPath": rel_path,
        "action": "overwritten" if existed else "created",
        "stateFile": str(sp),
        "subskillCount": len(state["subskills"]),
        "triaged": bool(state["triaged"]),
        "subStage": state["subStage"],
        "syncWeave": bool(ops),
        "createdPoint": created_point,
        "pointUpdate": point_update,
        "commit": commit,
    }


def cmd_triage(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, abs_path = resolve_topic_selector(args.topic, vault)
    text = abs_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    h1 = parse_h1_title(text) or topic_id
    h2_claims = parse_h2_claims(text)

    study_items = list_queue_items(state_dir, source_kind="study", status="all")
    matches = find_study_items_by_path(study_items, rel_path)
    if not matches:
        raise ValueError(f"No queue item found in orca-ir-queue for `{rel_path}`.")
    if len(matches) > 1:
        raise ValueError(
            f"Duplicate items in orca-ir-queue for `{rel_path}`: run `socratic_ir.py dedupe` first."
        )
    _, item = matches[0]

    sp = socratic_state_path(state_dir, topic_id)
    bootstrapped = False
    if sp.is_file():
        state = ensure_state_v3_fields(load_json(sp))
    else:
        state = bootstrap_state(topic_id, rel_path, h1, h2_claims, triaged=True)
        bootstrapped = True

    defer_tokens = parse_token_list(args.defer)
    undefer_tokens = parse_token_list(args.undefer)
    defer_diff = apply_defer_changes(state.setdefault("subskills", []), defer_tokens, undefer_tokens)

    now = utc_now_iso()
    state["triaged"] = True
    state["topicId"] = topic_id
    state["relPath"] = rel_path
    if not state.get("title"):
        state["title"] = h1
    overall_level, overall_percent, stage = compute_overall(
        state["subskills"], graduated=bool(state.get("graduated"))
    )
    state["overallLevel"] = overall_level
    state["overallPercent"] = overall_percent
    state["stage"] = stage
    state["subStage"] = compute_sub_stage(
        state["subskills"], triaged=True, graduated=bool(state.get("graduated"))
    )
    state["updatedAt"] = now

    plan = compute_session_plan(
        state["subskills"], graduated_flag=bool(state.get("graduated")), triaged=True
    )
    new_title = f"{plan['titlePrefix']} {topic_id} {state['title']}"
    tags = queue_item_tags(fm)
    existing_status = str(item.get("status") or "active")
    existing_next = str(item.get("nextReviewAt") or "")
    activating_stockpile = (
        not bool(state.get("graduated"))
        and (existing_status in ("suspended", "done") or iso_year(existing_next) >= DORMANT_YEAR)
    )

    ops: List[Dict[str, Any]] = []
    patch: Dict[str, Any] = {"title": new_title, "topicId": topic_id, "tags": tags}
    if activating_stockpile:
        triage_interval = plan["intervalDays"]
        triage_due = date_key_add_days(today_date_key(), triage_interval)
        triage_next = date_key_to_iso(triage_due)
        ops.append({"op": "resume", "id": item["id"], "due": triage_due})
        patch["nextReviewAt"] = triage_next
        patch["intervalDays"] = triage_interval
    if item.get("priority") is None:
        patch["priority"] = derive_business_priority(vault, fm)
    # Triage uses `update` (NEVER `reschedule`) -> deferCount untouched.
    ops.append({"op": "update", "id": item["id"], "patch": patch})

    commit = commit_state_and_queue(
        state_dir,
        dry_run=args.dry_run,
        ops=ops,
        state_writes={sp: state},
    )
    return {
        "topicId": topic_id,
        "relPath": rel_path,
        "bootstrapped": bootstrapped,
        "triaged": True,
        "stage": state["stage"],
        "subStage": state["subStage"],
        "deferChanges": defer_diff,
        "deferredCount": plan["deferredCount"],
        "readCount": plan["readCount"],
        "passedCount": plan["passedCount"],
        "totalH2s": plan["totalH2s"],
        "stateFile": str(sp),
        "pointUpdate": {
            "pointId": item.get("id"),
            "titleBefore": item.get("title"),
            "titleAfter": new_title,
            "priorityScore": numeric_priority(item.get("priority"), derive_business_priority(vault, fm)),
        },
        "commit": commit,
    }


def prepare_record_mutation(
    vault: Path,
    state_dir: Path,
    study_items: List[Dict[str, Any]],
    topic_selector: str,
    entry: Dict[str, Any],
    *,
    today_date: str,
    force_same_day: bool,
    now: str,
    state_cache: Optional[Dict[Path, Dict[str, Any]]] = None,
    item_cache: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[Path, Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]:
    """Validate and prepare one record entry in memory; return (state_path, state, ops, report)."""
    topic_id, rel_path, abs_path = resolve_topic_selector(topic_selector, vault)
    text = abs_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    h1 = parse_h1_title(text) or topic_id
    h2_claims = parse_h2_claims(text)

    pick_first = bool(entry.get("pickFirst"))
    matches = find_study_items_by_path(study_items, rel_path)
    if not matches:
        raise ValueError(f"No queue item found in orca-ir-queue for `{rel_path}`.")
    if len(matches) > 1 and not pick_first:
        raise ValueError(
            f"Duplicate items in orca-ir-queue for `{rel_path}` "
            f"({len(matches)} matches). Run `socratic_ir.py dedupe` first, or pass --pick-first."
        )
    _, raw_item = matches[0]
    item_id = str(raw_item["id"])
    item = item_cache[item_id] if (item_cache is not None and item_id in item_cache) else copy.deepcopy(raw_item)

    sp = socratic_state_path(state_dir, topic_id)
    if state_cache is not None and sp in state_cache:
        base_state = ensure_state_v3_fields(json.loads(json.dumps(state_cache[sp])))
    elif sp.is_file():
        base_state = ensure_state_v3_fields(load_json(sp))
    else:
        base_state = bootstrap_state(topic_id, rel_path, h1, h2_claims)

    skipped = bool(entry.get("skipped"))
    defer_tokens = parse_token_list(entry.get("defer"))
    undefer_tokens = parse_token_list(entry.get("undefer"))
    focus_token = entry.get("focus")

    incoming: Dict[str, Any] = {}
    for key in ("title", "topicId", "relPath", "nextFocus", "mnFlashcardQueue", "historyEntry", "triaged"):
        if key in entry and entry[key] is not None:
            incoming[key] = entry[key]
    if not skipped and "subskills" in entry:
        incoming["subskills"] = entry["subskills"]
    if entry.get("summary") is not None and "historyEntry" not in incoming:
        hist: Dict[str, Any] = {"summary": str(entry["summary"])}
        if skipped:
            hist["skipped"] = True
        incoming["historyEntry"] = hist

    previously_deferred_ids = {
        str(s.get("id")) for s in base_state.get("subskills", []) if s.get("deferred")
    }
    state, state_diff = merge_incoming_state(
        base_state, incoming, now, today_date=today_date, force_same_day=force_same_day
    )

    defer_diff = apply_defer_changes(state.setdefault("subskills", []), defer_tokens, undefer_tokens)
    upgraded_ids = [
        str(sid)
        for sid, change in (state_diff.get("subskillLevels") or {}).items()
        if isinstance(change, list) and len(change) == 2 and int(change[1]) > int(change[0])
    ]
    upgraded_id_set = set(upgraded_ids)
    if upgraded_id_set:
        for sub in state["subskills"]:
            sid = str(sub.get("id"))
            if sid in upgraded_id_set and sub.get("deferred"):
                sub["deferred"] = False
                if sid in defer_diff["deferred"]:
                    defer_diff["deferred"].remove(sid)
                    if sid in previously_deferred_ids and sid not in defer_diff["undeferred"]:
                        defer_diff["undeferred"].append(sid)
                elif sid not in defer_diff["undeferred"]:
                    defer_diff["undeferred"].append(sid)
        defer_diff["deferred"] = [sid for sid in defer_diff["deferred"] if sid not in upgraded_id_set]
    if defer_diff["deferred"] or defer_diff["undeferred"]:
        state_diff["deferChanges"] = defer_diff

    focus_level: Optional[int] = None
    if focus_token is not None and str(focus_token).strip():
        focus_sub = resolve_subskill_target(state["subskills"], str(focus_token))
        focus_level = int(focus_sub.get("level") or 0)

    state["topicId"] = topic_id
    state["relPath"] = rel_path
    if not state.get("title"):
        state["title"] = h1

    graduated_flag = bool(state.get("graduated")) or fm.get("状态") == "常青"
    require_s3 = bool(entry.get("requireS3"))
    plan = compute_session_plan(
        state.get("subskills", []),
        graduated_flag=graduated_flag,
        triaged=bool(state.get("triaged")),
        require_s3=require_s3,
        skipped=skipped,
        focus_level=focus_level,
        upgraded_levels=state_diff.get("upgradedLevels") or [],
    )

    explicit_priority = entry.get("priority")
    if explicit_priority is not None:
        if not isinstance(explicit_priority, int) or isinstance(explicit_priority, bool):
            raise ValueError("--priority must be an integer between 1 and 10")
        if not 1 <= explicit_priority <= 10:
            raise ValueError("--priority must be between 1 and 10")

    derived_prio = derive_business_priority(vault, fm)
    old_title = str(item.get("title") or "")
    new_title = f"{plan['titlePrefix']} {topic_id} {state['title']}"
    tags = queue_item_tags(fm)
    ops: List[Dict[str, Any]] = []
    changes: List[Dict[str, Any]] = []
    if old_title != new_title:
        changes.append({"field": "title", "before": old_title, "after": new_title})

    if plan["dormant"]:
        interval_days = 0
        schedule_date = today_date
        next_review_at = str(item.get("nextReviewAt") or now)
        state["stage"] = "S4"
        state["subStage"] = "S4"
        if not state.get("graduated"):
            state["graduated"] = True
            state["graduatedAt"] = now
        patch: Dict[str, Any] = {
            "title": new_title,
            "intervalDays": 0,
            "graduated": True,
            "topicId": topic_id,
            "tags": tags,
        }
        if explicit_priority is not None:
            patch["priority"] = explicit_priority
            item["priority"] = explicit_priority
        elif item.get("priority") is None:
            patch["priority"] = derived_prio
            item["priority"] = derived_prio
        ops.append({"op": "update", "id": item_id, "patch": patch})
        ops.append({"op": "done", "id": item_id, "reason": "graduated"})
        item["status"] = "done"
        item["doneReason"] = "graduated"
        item["graduated"] = True
        item["intervalDays"] = 0
        changes.append({"field": "status", "before": raw_item.get("status"), "after": "done"})
        changes.append({"field": "doneReason", "before": raw_item.get("doneReason"), "after": "graduated"})
    elif skipped:
        interval_override = entry.get("intervalDays")
        interval_days = interval_override if interval_override is not None else plan["intervalDays"]
        if not isinstance(interval_days, int) or isinstance(interval_days, bool) or interval_days < 1:
            raise ValueError("--interval-days must be >= 1")
        schedule_date = parse_date_key(str(entry["scheduleDate"])) if entry.get("scheduleDate") else date_key_add_days(today_date, interval_days)
        next_review_at = schedule_date
        if str(item.get("status") or "") in ("suspended", "done"):
            ops.append({"op": "resume", "id": item_id, "due": schedule_date})
            item["status"] = "active"
            item["doneReason"] = None
        # Strict semantic separation: explicit skip calls `reschedule` -> increments deferCount, preserves priority & status.
        ops.append({
            "op": "reschedule",
            "id": item_id,
            "date": schedule_date,
            "reason": str(entry.get("summary") or "skipped"),
        })
        item["nextReviewAt"] = schedule_date
        item["intervalDays"] = interval_days
        item["deferCount"] = int(item.get("deferCount") or 0) + 1
        patch = {"title": new_title, "topicId": topic_id, "tags": tags}
        if explicit_priority is not None:
            patch["priority"] = explicit_priority
            item["priority"] = explicit_priority
        elif item.get("priority") is None:
            patch["priority"] = derived_prio
            item["priority"] = derived_prio
        ops.append({"op": "update", "id": item_id, "patch": patch})
        changes.append({"field": "nextReviewAt", "before": raw_item.get("nextReviewAt"), "after": schedule_date})
        changes.append({"field": "deferCount", "before": raw_item.get("deferCount", 0), "after": item["deferCount"]})
    else:
        interval_override = entry.get("intervalDays")
        interval_days = interval_override if interval_override is not None else plan["intervalDays"]
        if not isinstance(interval_days, int) or isinstance(interval_days, bool) or interval_days < 1:
            raise ValueError("--interval-days must be >= 1")
        schedule_date = parse_date_key(str(entry["scheduleDate"])) if entry.get("scheduleDate") else date_key_add_days(today_date, interval_days)
        next_review_at = date_key_to_iso(schedule_date)
        if str(item.get("status") or "") in ("suspended", "done"):
            ops.append({"op": "resume", "id": item_id, "due": schedule_date})
            item["status"] = "active"
            item["doneReason"] = None
        # Normal learning progression calls `update` ONLY -> NEVER increments deferCount.
        patch = {
            "title": new_title,
            "nextReviewAt": next_review_at,
            "intervalDays": interval_days,
            "lastReviewedAt": now,
            "topicId": topic_id,
            "tags": tags,
        }
        if explicit_priority is not None:
            patch["priority"] = explicit_priority
            item["priority"] = explicit_priority
        elif item.get("priority") is None:
            patch["priority"] = derived_prio
            item["priority"] = derived_prio
        ops.append({"op": "update", "id": item_id, "patch": patch})
        item["nextReviewAt"] = next_review_at
        item["intervalDays"] = interval_days
        changes.append({"field": "nextReviewAt", "before": raw_item.get("nextReviewAt"), "after": next_review_at})
        changes.append({"field": "intervalDays", "before": raw_item.get("intervalDays"), "after": interval_days})

    item["title"] = new_title
    state["stage"] = plan["stage"]
    state["subStage"] = plan["subStage"]
    state["updatedAt"] = now

    if state_cache is not None:
        state_cache[sp] = state
    if item_cache is not None:
        item_cache[item_id] = item

    eff_prio = numeric_priority(item.get("priority"), derived_prio)
    report = {
        "topicId": topic_id,
        "relPath": rel_path,
        "overallLevel": state["overallLevel"],
        "overallPercent": state["overallPercent"],
        "stage": state["stage"],
        "subStage": state["subStage"],
        "triaged": bool(state.get("triaged")),
        "skipped": skipped,
        "graduated": bool(state.get("graduated")),
        "graduatedAt": state.get("graduatedAt"),
        "readCount": plan["readCount"],
        "passedCount": plan["passedCount"],
        "deferredCount": plan["deferredCount"],
        "totalH2s": plan["totalH2s"],
        "dormant": plan["dormant"],
        "intervalDays": interval_days,
        "priorityScore": eff_prio,
        "scheduleDate": schedule_date,
        "nextReviewAt": next_review_at,
        "stateFile": str(sp),
        "stateDiff": state_diff,
        "pointUpdate": {
            "pointId": item_id,
            "titleBefore": old_title,
            "titleAfter": new_title,
            "priorityScore": eff_prio,
            "changes": changes,
        },
    }
    return sp, state, ops, report


def cmd_record(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    has_state_file = bool(args.state_file)
    has_cli_action = bool(args.skipped or args.triaged or args.defer or args.undefer)
    if not has_state_file and not has_cli_action:
        raise ValueError(
            "Provide --state-file/--input, or at least one of --skipped, --triaged, --defer, --undefer."
        )

    entry: Dict[str, Any] = {}
    if has_state_file:
        loaded = load_json(Path(args.state_file).expanduser())
        if not isinstance(loaded, dict):
            raise ValueError("--state-file must contain a JSON object")
        entry.update(loaded)

    if args.skipped:
        entry["skipped"] = True
    if args.triaged:
        entry["triaged"] = True
    if args.defer:
        entry["defer"] = parse_token_list(parse_token_list(entry.get("defer")) + parse_token_list(args.defer))
    if args.undefer:
        entry["undefer"] = parse_token_list(parse_token_list(entry.get("undefer")) + parse_token_list(args.undefer))
    if args.focus is not None:
        entry["focus"] = args.focus
    if args.priority is not None:
        entry["priority"] = args.priority
    if args.interval_days is not None:
        entry["intervalDays"] = args.interval_days
    if args.schedule_date is not None:
        entry["scheduleDate"] = args.schedule_date
    if args.require_s3:
        entry["requireS3"] = True
    if args.pick_first:
        entry["pickFirst"] = True

    study_items = list_queue_items(state_dir, source_kind="study", status="all")
    today = parse_date_key(args.today or today_date_key())
    now = utc_now_iso()
    sp, state, ops, report = prepare_record_mutation(
        vault,
        state_dir,
        study_items,
        args.topic,
        entry,
        today_date=today,
        force_same_day=bool(args.force_same_day),
        now=now,
    )
    commit = commit_state_and_queue(state_dir, dry_run=args.dry_run, ops=ops, state_writes={sp: state})
    report["commit"] = commit
    return report


def cmd_record_batch(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    payload = load_json(Path(args.input).expanduser())
    if not isinstance(payload, dict) or not isinstance(payload.get("entries"), list):
        raise ValueError("--input must be a JSON object with an `entries` array")
    entries = payload["entries"]
    if not entries:
        raise ValueError("`entries` must be non-empty")

    study_items = list_queue_items(state_dir, source_kind="study", status="all")
    today = parse_date_key(args.today or today_date_key())
    now = utc_now_iso()

    state_cache: Dict[Path, Dict[str, Any]] = {}
    item_cache: Dict[str, Dict[str, Any]] = {}
    all_ops: List[Dict[str, Any]] = []
    results: List[Dict[str, Any]] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ValueError(f"entries[{idx}] must be an object")
        topic_selector = str(entry.get("topic") or entry.get("topicId") or "").strip()
        if not topic_selector:
            raise ValueError(f"entries[{idx}] is missing `topic`")
        try:
            has_action = bool(
                entry.get("subskills")
                or entry.get("skipped")
                or entry.get("triaged")
                or parse_token_list(entry.get("defer"))
                or parse_token_list(entry.get("undefer"))
            )
            if not has_action:
                raise ValueError(
                    "Empty action entry: provide at least one of `subskills`, "
                    "`skipped`, `triaged`, `defer`, or `undefer`."
                )
            _, _, ops, rep = prepare_record_mutation(
                vault,
                state_dir,
                study_items,
                topic_selector,
                entry,
                today_date=today,
                force_same_day=bool(args.force_same_day),
                now=now,
                state_cache=state_cache,
                item_cache=item_cache,
            )
            all_ops.extend(ops)
        except Exception as exc:
            raise ValueError(f"Batch preflight failed at entries[{idx}] (`{topic_selector}`): {exc}") from exc
        results.append(rep)

    commit = commit_state_and_queue(
        state_dir, dry_run=args.dry_run, ops=all_ops, state_writes=state_cache
    )
    return {
        "today": today,
        "entryCount": len(results),
        "uniqueTopicCount": len(state_cache),
        "results": results,
        "commit": commit,
    }


def resolve_split_topic_selector(selector: str, vault: Path) -> Tuple[str, str, Path]:
    try:
        return resolve_topic_selector(selector, vault)
    except FileNotFoundError:
        pass
    raw = str(selector or "").strip().replace("\\", "/").lstrip("./")
    if raw.startswith(f"{STUDY_REL}/"):
        raw = raw[len(STUDY_REL) + 1 :]
    if raw.endswith(".md"):
        raw = raw[:-3]
    study_dir = safe_resolve_under(vault, STUDY_REL)
    if not study_dir.is_dir():
        raise FileNotFoundError(f"Study directory not found: `{study_dir}`")
    candidates = sorted(
        p for p in study_dir.glob("*.md") if p.stem == raw or p.stem.startswith(f"{raw} ")
    )
    if len(candidates) == 1:
        p = candidates[0]
        safe_p = safe_resolve_under(vault, (Path(STUDY_REL) / p.name).as_posix())
        rel = safe_p.relative_to(vault.resolve()).as_posix()
        if not rel.startswith(f"{STUDY_REL}/"):
            raise ValueError(f"Topic must live under `{STUDY_REL}/`; got `{rel}`")
        if not safe_p.is_file():
            raise FileNotFoundError(f"Target file not found for `{selector}` at `{safe_p}`")
        return safe_p.stem, rel, safe_p
    if len(candidates) > 1:
        names = ", ".join(p.stem for p in candidates)
        raise ValueError(f"Ambiguous topic prefix `{selector}`; matches: {names}")
    raise FileNotFoundError(f"Target file not found for `{selector}` under `{study_dir}`")


def validate_split_manifest(manifest: Any) -> Dict[str, Any]:
    if not isinstance(manifest, dict):
        raise ValueError("Split manifest must be a JSON object")
    schema_version = manifest.get("schemaVersion")
    if isinstance(schema_version, bool) or schema_version != 1:
        raise ValueError(f"Unsupported split manifest schemaVersion `{schema_version!r}`; expected 1")
    source_topic = str(manifest.get("sourceTopic") or "").strip()
    if not source_topic:
        raise ValueError("Split manifest missing non-empty `sourceTopic`")
    raw_targets = manifest.get("targetTopics")
    if not isinstance(raw_targets, list) or not raw_targets:
        raise ValueError("Split manifest `targetTopics` must be a non-empty list")
    target_topics: List[str] = []
    for t in raw_targets:
        ts = str(t or "").strip()
        if not ts:
            raise ValueError("Split manifest `targetTopics` contains an empty entry")
        if ts not in target_topics:
            target_topics.append(ts)

    raw_moves = manifest.get("h2Moves")
    if not isinstance(raw_moves, list):
        raise ValueError("Split manifest `h2Moves` must be a list")
    h2_moves: List[Dict[str, Any]] = []
    for idx, m in enumerate(raw_moves):
        if not isinstance(m, dict):
            raise ValueError(f"Split manifest h2Moves[{idx}] must be an object")
        from_topic = str(m.get("fromTopic") or "").strip()
        old_h2 = str(m.get("oldH2") or "").strip()
        to_topic = str(m.get("toTopic") or "").strip()
        new_h2 = str(m.get("newH2") or "").strip()
        if not from_topic or not old_h2 or not to_topic or not new_h2:
            raise ValueError(
                f"Split manifest h2Moves[{idx}] requires non-empty `fromTopic`, `oldH2`, `toTopic`, `newH2`"
            )
        rewritten_raw = m.get("rewritten", False)
        if not isinstance(rewritten_raw, bool):
            raise ValueError(f"Split manifest h2Moves[{idx}].rewritten must be a boolean, got `{rewritten_raw!r}`")
        h2_moves.append({
            "fromTopic": from_topic,
            "oldH2": old_h2,
            "toTopic": to_topic,
            "newH2": new_h2,
            "rewritten": rewritten_raw,
        })

    owner_approval_ref = manifest.get("ownerApprovalRef")
    if owner_approval_ref is not None and not isinstance(owner_approval_ref, str):
        raise ValueError("Split manifest `ownerApprovalRef` must be a string if provided")
    return {
        "schemaVersion": 1,
        "sourceTopic": source_topic,
        "targetTopics": target_topics,
        "h2Moves": h2_moves,
        "ownerApprovalRef": owner_approval_ref,
        "fileLinkOverrides": manifest.get("fileLinkOverrides") or [],
        "explicitlyDroppedMnIds": manifest.get("explicitlyDroppedMnIds") or [],
    }


def _find_existing_state_path(state_dir: Path, topic_id: str, raw_selector: Optional[str] = None) -> Optional[Path]:
    cand = socratic_state_path(state_dir, topic_id)
    if cand.is_file():
        return cand
    if raw_selector:
        raw_stem = str(raw_selector).strip().replace("\\", "/")
        if raw_stem.startswith(f"{STUDY_REL}/"):
            raw_stem = raw_stem[len(STUDY_REL) + 1 :]
        if raw_stem.endswith(".md"):
            raw_stem = raw_stem[:-3]
        if raw_stem and raw_stem != topic_id:
            alt = socratic_state_path(state_dir, raw_stem)
            if alt.is_file():
                return alt
    return None


def cmd_migrate_split(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    manifest_path = Path(args.manifest).expanduser()
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Split manifest not found: `{manifest_path}`")
    manifest = validate_split_manifest(load_json(manifest_path))

    today = parse_date_key(args.today or today_date_key())
    now = utc_now_iso()
    study_items = list_queue_items(state_dir, source_kind="study", status="all")
    warnings: List[str] = []

    raw_source = manifest["sourceTopic"]
    raw_targets = manifest["targetTopics"]

    alias_to_id: Dict[str, str] = {}
    target_ids: List[str] = []
    target_info: Dict[str, Dict[str, Any]] = {}
    for raw_t in raw_targets:
        tid, rel_path, abs_path = resolve_split_topic_selector(raw_t, vault)
        alias_to_id[raw_t] = tid
        alias_to_id[tid] = tid
        if tid not in target_info:
            md_text = abs_path.read_text(encoding="utf-8")
            target_info[tid] = {
                "topicId": tid,
                "relPath": rel_path,
                "absPath": abs_path,
                "fm": parse_frontmatter(md_text),
                "h1": parse_h1_title(md_text) or tid,
                "h2s": parse_h2_claims(md_text),
            }
            target_ids.append(tid)

    source_state_path: Optional[Path] = None
    if raw_source in alias_to_id:
        source_id = alias_to_id[raw_source]
        source_info = target_info[source_id]
        source_state_path = _find_existing_state_path(state_dir, source_id, raw_source)
    else:
        try:
            source_id, s_rel, s_abs = resolve_split_topic_selector(raw_source, vault)
            md_text = s_abs.read_text(encoding="utf-8")
            source_info = {
                "topicId": source_id,
                "relPath": s_rel,
                "absPath": s_abs,
                "fm": parse_frontmatter(md_text),
                "h1": parse_h1_title(md_text) or source_id,
                "h2s": parse_h2_claims(md_text),
            }
            source_state_path = _find_existing_state_path(state_dir, source_id, raw_source)
        except FileNotFoundError:
            source_state_path = _find_existing_state_path(state_dir, raw_source, raw_source)
            if source_state_path is None:
                raise
            loaded_src = load_json(source_state_path)
            source_id = str(loaded_src.get("topicId") or source_state_path.stem)
            source_info = {
                "topicId": source_id,
                "relPath": str(loaded_src.get("relPath") or f"{STUDY_REL}/{source_id}.md"),
                "absPath": None,
                "fm": {},
                "h1": str(loaded_src.get("title") or source_id),
                "h2s": [],
            }
    alias_to_id[raw_source] = source_id
    alias_to_id[source_id] = source_id

    def resolve_move_topic(selector: str, field_name: str, allowed_set: set) -> str:
        if selector in alias_to_id:
            resolved = alias_to_id[selector]
        else:
            resolved, _, _ = resolve_split_topic_selector(selector, vault)
            alias_to_id[selector] = resolved
            alias_to_id[resolved] = resolved
        if resolved not in allowed_set:
            raise ValueError(
                f"Split manifest h2Moves `{field_name}` topic `{selector}` (resolved `{resolved}`) "
                f"is not in {sorted(allowed_set)}"
            )
        return resolved

    known_from_ids = set(target_ids) | {source_id}
    target_id_set = set(target_ids)
    normalized_moves: List[Dict[str, Any]] = []
    for m in manifest["h2Moves"]:
        normalized_moves.append({
            "fromTopic": resolve_move_topic(m["fromTopic"], "fromTopic", known_from_ids),
            "oldH2": m["oldH2"],
            "toTopic": resolve_move_topic(m["toTopic"], "toTopic", target_id_set),
            "newH2": m["newH2"],
            "rewritten": m["rewritten"],
        })

    existing_states: Dict[str, Dict[str, Any]] = {}
    if source_state_path is not None and source_state_path.is_file():
        existing_states[source_id] = ensure_state_v3_fields(load_json(source_state_path))
    for tid in target_ids:
        if tid in existing_states:
            continue
        sp = _find_existing_state_path(state_dir, tid)
        if sp is not None and sp.is_file():
            existing_states[tid] = ensure_state_v3_fields(load_json(sp))

    source_had_state = source_id in existing_states
    source_matches = find_study_items_by_path(study_items, source_info["relPath"])
    source_priority: Optional[int] = None
    if source_matches:
        _, src_it = source_matches[0]
        if src_it.get("priority") is not None:
            source_priority = clamp_business_priority(src_it["priority"], derive_business_priority(vault, source_info.get("fm") or {}))
    if source_priority is None:
        source_priority = derive_business_priority(vault, source_info.get("fm") or {})

    existing_sub_by_h2: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for tid, st in existing_states.items():
        existing_sub_by_h2[tid] = {
            str(s.get("h2") or "").strip(): s
            for s in (st.get("subskills") or [])
            if isinstance(s, dict)
        }

    moved_out_by_topic: Dict[str, set] = {}
    preserved_move_by_target: Dict[str, Dict[str, Tuple[str, str, Dict[str, Any]]]] = {}
    rewritten_target_h2s: Dict[str, set] = {}
    if source_had_state:
        for m in normalized_moves:
            from_id, old_h2, to_id, new_h2 = m["fromTopic"], m["oldH2"], m["toTopic"], m["newH2"]
            moved_out_by_topic.setdefault(from_id, set()).add(old_h2)
            if m["rewritten"]:
                rewritten_target_h2s.setdefault(to_id, set()).add(new_h2)
                continue
            src_sub = existing_sub_by_h2.get(from_id, {}).get(old_h2)
            if src_sub is not None:
                preserved_move_by_target.setdefault(to_id, {})[new_h2] = (from_id, old_h2, src_sub)
            else:
                warnings.append(
                    f"h2Move from `{from_id}` `{old_h2}` -> `{to_id}` `{new_h2}` "
                    "not found in existing state; target H2 will initialize at L0."
                )
            if new_h2 not in target_info[to_id]["h2s"]:
                warnings.append(
                    f"h2Move target `{to_id}` `{new_h2}` not found among on-disk core H2s; skipped."
                )

    state_writes: Dict[Path, Dict[str, Any]] = {}
    ops: List[Dict[str, Any]] = []
    migrated_topics: List[Dict[str, Any]] = []
    total_preserved = 0
    total_rewritten_reset = 0
    total_initialized_l0 = 0

    for tid in target_ids:
        info = target_info[tid]
        rel_path, fm, h1, disk_h2s = info["relPath"], info["fm"], info["h1"], info["h2s"]
        had_own_state = tid in existing_states
        prev_state = existing_states.get(tid)
        target_state_path = socratic_state_path(state_dir, tid)

        new_subskills: List[Dict[str, Any]] = []
        old_id_to_new_id: Dict[str, str] = {}
        preserved_count = 0
        rewritten_reset_count = 0
        initialized_l0_count = 0
        moved_out_set = moved_out_by_topic.get(tid, set())
        preserved_moves = preserved_move_by_target.get(tid, {})
        rewritten_set = rewritten_target_h2s.get(tid, set())
        own_by_h2 = existing_sub_by_h2.get(tid, {})

        for idx, h2 in enumerate(disk_h2s, start=1):
            sid = f"SS{idx}"
            if source_had_state and h2 in rewritten_set:
                new_subskills.append(new_subskill(sid, h2))
                rewritten_reset_count += 1
            elif source_had_state and h2 in preserved_moves:
                from_id, _, orig_sub = preserved_moves[h2]
                moved_sub = copy.deepcopy(orig_sub)
                orig_id = str(orig_sub.get("id") or "")
                if from_id == tid and orig_id:
                    old_id_to_new_id[orig_id] = sid
                moved_sub["id"] = sid
                moved_sub["h2"] = h2
                moved_sub.setdefault("deferred", False)
                moved_sub["deferred"] = bool(moved_sub["deferred"])
                new_subskills.append(moved_sub)
                preserved_count += 1
            elif h2 in own_by_h2 and h2 not in moved_out_set:
                kept_sub = copy.deepcopy(own_by_h2[h2])
                orig_id = str(kept_sub.get("id") or "")
                if orig_id:
                    old_id_to_new_id[orig_id] = sid
                kept_sub["id"] = sid
                kept_sub["h2"] = h2
                kept_sub.setdefault("deferred", False)
                kept_sub["deferred"] = bool(kept_sub["deferred"])
                new_subskills.append(kept_sub)
                preserved_count += 1
            else:
                new_subskills.append(new_subskill(sid, h2))
                initialized_l0_count += 1

        if prev_state is not None:
            new_state = copy.deepcopy(prev_state)
            new_state["schemaVersion"] = SCHEMA_VERSION
            new_state["topicId"] = tid
            new_state["relPath"] = rel_path
            new_state["title"] = h1
            new_state["subskills"] = new_subskills
            valid_ids = {s["id"] for s in new_subskills}
            remapped_focus: List[str] = []
            for fid in (new_state.get("nextFocus") or []):
                mapped = old_id_to_new_id.get(fid)
                if mapped and mapped in valid_ids and mapped not in remapped_focus:
                    remapped_focus.append(mapped)
            new_state["nextFocus"] = remapped_focus
            new_state["triaged"] = bool(
                new_state.get("triaged") or any(int(s.get("level") or 0) > 0 for s in new_subskills)
            )
            action = "updated"
        else:
            has_progress = any(int(s.get("level") or 0) > 0 for s in new_subskills)
            new_state = bootstrap_state(tid, rel_path, h1, [], triaged=has_progress)
            new_state["subskills"] = new_subskills
            action = "created"

        hist_entry: Dict[str, Any] = {
            "at": now,
            "kind": "migrate-split",
            "sourceTopic": source_id,
            "sourceHadState": source_had_state,
            "preservedCount": preserved_count,
            "rewrittenResetCount": rewritten_reset_count,
            "initializedL0Count": initialized_l0_count,
        }
        if manifest.get("ownerApprovalRef"):
            hist_entry["ownerApprovalRef"] = manifest["ownerApprovalRef"]
        new_state.setdefault("history", []).append(hist_entry)

        graduated_flag = bool(new_state.get("graduated")) if had_own_state else False
        overall_level, overall_percent, stage = compute_overall(new_subskills, graduated=graduated_flag)
        new_state["overallLevel"] = overall_level
        new_state["overallPercent"] = overall_percent
        new_state["stage"] = stage
        new_state["subStage"] = compute_sub_stage(
            new_subskills, triaged=bool(new_state.get("triaged")), graduated=graduated_flag
        )
        new_state["updatedAt"] = now
        state_writes[target_state_path] = new_state

        matches = find_study_items_by_path(study_items, rel_path)
        if len(matches) > 1:
            raise ValueError(
                f"Duplicate items in orca-ir-queue for `{rel_path}`: run `socratic_ir.py dedupe` first."
            )
        existing_item = matches[0][1] if matches else None
        created_point = existing_item is None
        existing_prio = existing_item.get("priority") if existing_item else None
        derived_prio = derive_business_priority(vault, fm)

        if had_own_state and existing_prio is not None:
            target_prio_set: Optional[int] = None
            eff_prio = clamp_business_priority(existing_prio, derived_prio)
        elif source_had_state:
            target_prio_set = max(source_priority, derived_prio)
            eff_prio = target_prio_set
        else:
            target_prio_set = None if existing_prio is not None else derived_prio
            eff_prio = clamp_business_priority(existing_prio, derived_prio) if existing_prio is not None else derived_prio

        plan = compute_session_plan(
            new_subskills, graduated_flag=graduated_flag, triaged=bool(new_state.get("triaged"))
        )
        new_title = f"{plan['titlePrefix']} {tid} {h1}"
        tags = queue_item_tags(fm)

        existing_next = existing_item.get("nextReviewAt") if existing_item else None
        existing_status = str(existing_item.get("status") or "active") if existing_item else "active"
        existing_interval = existing_item.get("intervalDays") if existing_item else None
        existing_is_dormant = (
            existing_status in ("suspended", "done") or iso_year(existing_next) >= DORMANT_YEAR
        )

        if plan["dormant"]:
            interval_days = 0
            next_review_at = str(existing_next or now)
            if created_point:
                ops.append({
                    "op": "upsert",
                    "input": {
                        "kind": "input",
                        "sourceKind": "study",
                        "sourceRoot": "vault",
                        "sourcePath": rel_path,
                        "topicId": tid,
                        "title": new_title,
                        "status": "done",
                        "doneReason": "graduated",
                        "graduated": True,
                        "priority": eff_prio,
                        "nextReviewAt": next_review_at,
                        "intervalDays": 0,
                        "tags": tags,
                    },
                })
            else:
                patch = {"title": new_title, "intervalDays": 0, "graduated": True, "topicId": tid, "tags": tags}
                if target_prio_set is not None:
                    patch["priority"] = target_prio_set
                ops.append({"op": "update", "id": existing_item["id"], "patch": patch})
                ops.append({"op": "done", "id": existing_item["id"], "reason": "graduated"})
        else:
            if plan["stage"] == "S3":
                if (
                    not created_point
                    and prev_state is not None
                    and prev_state.get("stage") == "S3"
                    and not existing_is_dormant
                    and existing_next
                ):
                    interval_days = int(existing_interval or S3_INTERVAL_DAYS)
                    next_review_at = str(existing_next)
                    due_date = iso_to_local_date_key(next_review_at) or today
                else:
                    interval_days = S3_INTERVAL_DAYS
                    due_date = date_key_add_days(today, interval_days)
                    next_review_at = date_key_to_iso(due_date)
            else:
                if not created_point and not existing_is_dormant and existing_next:
                    interval_days = int(existing_interval or plan["intervalDays"])
                    next_review_at = str(existing_next)
                    due_date = iso_to_local_date_key(next_review_at) or today
                else:
                    interval_days = plan["intervalDays"]
                    due_date = date_key_add_days(today, interval_days)
                    next_review_at = date_key_to_iso(due_date)

            if created_point:
                ops.append({
                    "op": "upsert",
                    "input": {
                        "kind": "input",
                        "sourceKind": "study",
                        "sourceRoot": "vault",
                        "sourcePath": rel_path,
                        "topicId": tid,
                        "title": new_title,
                        "status": "active",
                        "priority": eff_prio,
                        "nextReviewAt": next_review_at,
                        "intervalDays": interval_days,
                        "graduated": False,
                        "tags": tags,
                    },
                })
            else:
                if existing_is_dormant:
                    ops.append({"op": "resume", "id": existing_item["id"], "due": due_date})
                patch = {
                    "title": new_title,
                    "nextReviewAt": next_review_at,
                    "intervalDays": interval_days,
                    "topicId": tid,
                    "tags": tags,
                }
                if target_prio_set is not None:
                    patch["priority"] = target_prio_set
                ops.append({"op": "update", "id": existing_item["id"], "patch": patch})

        total_preserved += preserved_count
        total_rewritten_reset += rewritten_reset_count
        total_initialized_l0 += initialized_l0_count
        migrated_topics.append({
            "topicId": tid,
            "relPath": rel_path,
            "stateFile": str(target_state_path),
            "action": action,
            "pointId": existing_item["id"] if existing_item else None,
            "createdPoint": created_point,
            "stage": new_state["stage"],
            "subStage": new_state["subStage"],
            "overallLevel": new_state["overallLevel"],
            "overallPercent": new_state["overallPercent"],
            "businessPriority": eff_prio,
            "intervalDays": interval_days,
            "nextReviewAt": next_review_at,
            "subskillCount": len(new_subskills),
            "preservedCount": preserved_count,
            "rewrittenResetCount": rewritten_reset_count,
            "initializedL0Count": initialized_l0_count,
            "totalResetToL0Count": rewritten_reset_count + initialized_l0_count,
        })

    commit = commit_state_and_queue(state_dir, dry_run=args.dry_run, ops=ops, state_writes=state_writes)
    return {
        "schemaVersion": 1,
        "sourceTopic": raw_source,
        "sourceResolvedId": source_id,
        "sourceHadState": source_had_state,
        "sourceBusinessPriority": source_priority,
        "ownerApprovalRef": manifest.get("ownerApprovalRef"),
        "today": today,
        "migratedTopics": migrated_topics,
        "totals": {
            "topicCount": len(migrated_topics),
            "preservedH2Count": total_preserved,
            "rewrittenResetH2Count": total_rewritten_reset,
            "initializedL0H2Count": total_initialized_l0,
            "resetToL0H2Count": total_rewritten_reset + total_initialized_l0,
        },
        "warnings": warnings,
        "commit": commit,
    }


def cmd_graduate(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, abs_path = resolve_topic_selector(args.topic, vault)
    fm = parse_frontmatter(abs_path.read_text(encoding="utf-8"))

    sp = socratic_state_path(state_dir, topic_id)
    if not sp.is_file():
        raise ValueError(
            f"Socratic state not initialized at `{sp}`; run `socratic_ir.py init --topic {topic_id}` first."
        )
    state = ensure_state_v3_fields(load_json(sp))
    subskills = state.get("subskills") or []
    if not subskills:
        raise ValueError(f"Topic `{topic_id}` has no subskills; cannot graduate.")
    for sub in subskills:
        level = int(sub.get("level") or 0)
        if level < 4:
            raise ValueError(
                f"Cannot graduate: `{sub.get('id')}` (`{sub.get('h2')}`) is at L{level} < 4."
            )

    study_items = list_queue_items(state_dir, source_kind="study", status="all")
    matches = find_study_items_by_path(study_items, rel_path)
    if not matches:
        raise ValueError(f"No queue item found in orca-ir-queue for `{rel_path}`.")
    if len(matches) > 1:
        raise ValueError(
            f"Duplicate items in orca-ir-queue for `{rel_path}`: run `socratic_ir.py dedupe` first."
        )
    _, item = matches[0]

    now = utc_now_iso()
    state["stage"] = "S4"
    state["subStage"] = "S4"
    state["triaged"] = True
    state["graduated"] = True
    state["graduatedAt"] = now
    state["updatedAt"] = now
    overall_level, overall_percent, _ = compute_overall(subskills, graduated=True)
    state["overallLevel"] = overall_level
    state["overallPercent"] = overall_percent

    new_title = f"{GRADUATED_TITLE_PREFIX} {topic_id} {state.get('title') or topic_id}"
    derived_prio = derive_business_priority(vault, fm)
    patch: Dict[str, Any] = {
        "title": new_title,
        "intervalDays": 0,
        "graduated": True,
        "topicId": topic_id,
        "tags": queue_item_tags(fm),
    }
    if item.get("priority") is None:
        patch["priority"] = derived_prio
    # Native graduation: update title & graduated, then done --reason graduated (NO 2099 placeholder).
    ops = [
        {"op": "update", "id": item["id"], "patch": patch},
        {"op": "done", "id": item["id"], "reason": "graduated"},
    ]

    commit = commit_state_and_queue(state_dir, dry_run=args.dry_run, ops=ops, state_writes={sp: state})
    return {
        "topicId": topic_id,
        "relPath": rel_path,
        "stage": state["stage"],
        "graduated": True,
        "graduatedAt": state["graduatedAt"],
        "overallLevel": state["overallLevel"],
        "overallPercent": state["overallPercent"],
        "stateFile": str(sp),
        "pointUpdate": {
            "pointId": item.get("id"),
            "titleBefore": item.get("title"),
            "titleAfter": new_title,
            "priorityScore": numeric_priority(item.get("priority"), derived_prio),
        },
        "commit": commit,
    }


def next_subskill_ids(existing: List[Dict[str, Any]], count: int) -> List[str]:
    max_n = 0
    for sub in existing:
        m = re.match(r"^SS(\d+)$", str(sub.get("id") or ""))
        if m:
            max_n = max(max_n, int(m.group(1)))
    return [f"SS{max_n + i + 1}" for i in range(count)]


def cmd_sync_h2(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, abs_path = resolve_topic_selector(args.topic, vault)
    text = abs_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)

    sp = socratic_state_path(state_dir, topic_id)
    if not sp.is_file():
        raise ValueError(
            f"Socratic state not initialized at `{sp}`; run `socratic_ir.py init --topic {topic_id}` first."
        )
    state = ensure_state_v3_fields(load_json(sp))
    subskills = state.get("subskills") or []
    existing_h2s = {s.get("h2") for s in subskills}
    sections = parse_h2_sections_with_notes(text)
    new_sections = [sec for sec in sections if sec["h2"] not in existing_h2s]

    if not new_sections:
        return {
            "topicId": topic_id,
            "relPath": rel_path,
            "changed": False,
            "addedCount": 0,
            "subskillCount": len(subskills),
            "pointUpdate": None,
            "commit": {"dryRun": False, "changed": False},
        }

    now = utc_now_iso()
    for sec, sid in zip(new_sections, next_subskill_ids(subskills, len(new_sections))):
        subskills.append(new_subskill(sid, sec["h2"]))
    state["subskills"] = subskills
    overall_level, overall_percent, stage = compute_overall(
        subskills, graduated=bool(state.get("graduated"))
    )
    state["overallLevel"] = overall_level
    state["overallPercent"] = overall_percent
    state["stage"] = stage
    state["subStage"] = compute_sub_stage(
        subskills, triaged=bool(state.get("triaged")), graduated=bool(state.get("graduated"))
    )
    state["updatedAt"] = now

    ops: List[Dict[str, Any]] = []
    point_update: Optional[Dict[str, Any]] = None
    graduated_flag = bool(state.get("graduated")) or fm.get("状态") == "常青"
    if graduated_flag:
        study_items = list_queue_items(state_dir, source_kind="study", status="all")
        matches = find_study_items_by_path(study_items, rel_path)
        if not matches:
            raise ValueError(
                f"No queue item found in orca-ir-queue for `{rel_path}`; "
                "cannot re-activate the graduated topic for the make-up exam."
            )
        if len(matches) > 1:
            raise ValueError(
                f"Duplicate items in orca-ir-queue for `{rel_path}`: run `socratic_ir.py dedupe` first."
            )
        _, item = matches[0]
        plan = compute_session_plan(
            subskills, graduated_flag=False, triaged=bool(state.get("triaged"))
        )
        new_title = f"{plan['titlePrefix']} {topic_id} {state.get('title') or topic_id}"
        next_review_at = date_key_to_iso(date_key_add_days(today_date_key(), 1))
        derived_prio = derive_business_priority(vault, fm)
        upsert_input: Dict[str, Any] = {
            "kind": "input",
            "sourceKind": "study",
            "sourceRoot": "vault",
            "sourcePath": rel_path,
            "topicId": topic_id,
            "title": new_title,
            "status": "active",
            "doneReason": None,
            "nextReviewAt": next_review_at,
            "intervalDays": 1,
            "tags": queue_item_tags(fm),
        }
        if item.get("priority") is None:
            upsert_input["priority"] = derived_prio
        # Reactivate via native `upsert` preserving existing priority and `graduated` flag.
        ops.append({"op": "upsert", "input": upsert_input})
        point_update = {
            "pointId": item.get("id"),
            "titleBefore": item.get("title"),
            "titleAfter": new_title,
            "priorityScore": numeric_priority(item.get("priority"), derived_prio),
        }

    commit = commit_state_and_queue(state_dir, dry_run=args.dry_run, ops=ops, state_writes={sp: state})
    return {
        "topicId": topic_id,
        "relPath": rel_path,
        "changed": True,
        "addedCount": len(new_sections),
        "addedH2s": [{"id": s["id"], "h2": s["h2"]} for s in subskills[-len(new_sections):]],
        "subskillCount": len(subskills),
        "stage": state["stage"],
        "graduated": bool(state.get("graduated")),
        "reactivatedWeave": bool(ops),
        "pointUpdate": point_update,
        "commit": commit,
    }


def cmd_prune_stubs(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    study_items = list_queue_items(state_dir, source_kind="study", status="all")
    removed: List[Dict[str, Any]] = []
    ops: List[Dict[str, Any]] = []
    for it in study_items:
        src = item_source_path(it)
        if not src:
            continue
        md_path = safe_resolve_under(vault, src)
        if not md_path.is_file():
            continue
        try:
            fm = parse_frontmatter(md_path.read_text(encoding="utf-8"))
        except OSError:
            continue
        if fm.get("状态") == "雏形":
            removed.append({"pointId": str(it.get("id")), "path": src})
            ops.append({"op": "remove", "id": it["id"]})

    commit = (
        commit_state_and_queue(state_dir, dry_run=args.dry_run, ops=ops)
        if (args.dry_run or ops)
        else {"dryRun": False, "changed": False}
    )
    return {
        "deck": SOURCE_DECK_LABEL,
        "removedCount": len(removed),
        "removed": removed,
        "remainingCount": len(study_items) - len(removed),
        "commit": commit,
    }


def cmd_set_priority(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, abs_path = resolve_topic_selector(args.topic, vault)
    fm = parse_frontmatter(abs_path.read_text(encoding="utf-8"))

    study_items = list_queue_items(state_dir, source_kind="study", status="all")
    matches = find_study_items_by_path(study_items, rel_path)
    if not matches:
        raise ValueError(f"No queue item found in orca-ir-queue for `{rel_path}`.")
    if len(matches) > 1:
        raise ValueError(
            f"Duplicate items in orca-ir-queue for `{rel_path}`: run `socratic_ir.py dedupe` first."
        )
    _, item = matches[0]

    new_priority = derive_business_priority(vault, fm) if args.auto else args.priority
    if not 1 <= new_priority <= 10:
        raise ValueError("--priority must be between 1 and 10")

    old_priority = item.get("priority")
    ops = [{"op": "update", "id": item["id"], "patch": {"priority": new_priority}}]
    commit = commit_state_and_queue(state_dir, dry_run=args.dry_run, ops=ops)
    return {
        "topicId": topic_id,
        "relPath": rel_path,
        "auto": bool(args.auto),
        "priorityBefore": old_priority,
        "priorityAfter": new_priority,
        "pointId": item.get("id"),
        "commit": commit,
    }


def cmd_dedupe(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    study_items = list_queue_items(state_dir, source_kind="study", status="all")
    groups: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
    for i, it in enumerate(study_items):
        src = item_source_path(it)
        if src:
            groups.setdefault(src, []).append((i, it))

    report: List[Dict[str, Any]] = []
    ops: List[Dict[str, Any]] = []
    for src, entries in sorted(groups.items()):
        if len(entries) < 2:
            continue
        keeper_idx, keeper = entries[0]
        for cand_idx, cand in entries[1:]:
            if item_is_better(cand, cand_idx, keeper, keeper_idx):
                keeper, keeper_idx = cand, cand_idx
        removed_ids = [str(it.get("id")) for idx, it in entries if idx != keeper_idx]
        for rid in removed_ids:
            ops.append({"op": "remove", "id": rid})
        report.append({
            "path": src,
            "count": len(entries),
            "keeperId": keeper.get("id"),
            "keeperIndex": keeper_idx,
            "removedIds": removed_ids,
        })

    commit = (
        commit_state_and_queue(state_dir, dry_run=args.dry_run, ops=ops)
        if (args.dry_run or ops)
        else {"dryRun": False, "changed": False}
    )
    return {
        "deck": SOURCE_DECK_LABEL,
        "groups": report,
        "removedCount": len(ops),
        "commit": commit,
    }


def _desc_str_key(value: str) -> Tuple[int, ...]:
    return tuple(-ord(ch) for ch in value)


def export_sort_key(topic: Dict[str, Any]) -> Tuple[Any, ...]:
    effective_ts = topic.get("latestReleasedAt") or topic.get("latestPassedAt")
    return (
        -(topic.get("businessPriority") or 0),
        effective_ts is None,
        _desc_str_key(effective_ts or ""),
        topic.get("nextReviewAt") or "",
        topic.get("topicId"),
    )


def cmd_export_priorities(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    """Read-only v2 export of 05_Study topic priorities for MN/Anki consumers."""
    study_items = list_queue_items(state_dir, source_kind="study", status="all")
    path_groups: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
    for i, it in enumerate(study_items):
        src = item_source_path(it)
        if src.startswith(f"{STUDY_REL}/"):
            path_groups.setdefault(src, []).append((i, it))

    topics: Dict[str, Dict[str, Any]] = {}
    for rel_path, entries in path_groups.items():
        topic_id = Path(rel_path).stem
        topics[topic_id] = {"item": canonical_item_in_group(entries), "relPath": rel_path}

    socratic_dir = resolve_socratic_state_dir(state_dir)
    if socratic_dir.is_dir():
        for state_file in sorted(socratic_dir.glob("*.json")):
            try:
                safe_state_file = safe_resolve_under(socratic_dir, state_file.name)
                state = ensure_state_v3_fields(load_json(safe_state_file))
            except (json.JSONDecodeError, OSError, ValueError):
                continue
            if not state.get("graduated"):
                continue
            topic_id = str(state.get("topicId") or state_file.stem)
            if topic_id in topics:
                continue
            topics[topic_id] = {
                "item": None,
                "state": state,
                "relPath": state.get("relPath") or f"{STUDY_REL}/{topic_id}.md",
            }

    active_topics: List[Dict[str, Any]] = []
    dormant_ids: List[str] = []
    for topic_id in sorted(topics):
        entry = topics[topic_id]
        item = entry.get("item")
        rel_path = entry.get("relPath") or (item_source_path(item) if item else f"{STUDY_REL}/{topic_id}.md")
        state = entry.get("state") or load_socratic_state(state_dir, topic_id)

        fm: Dict[str, Any] = {}
        md_text: Optional[str] = None
        h1: Optional[str] = None
        mn_roots: List[str] = []
        note_path = safe_resolve_under(vault, rel_path)
        if note_path.is_file():
            md_text = note_path.read_text(encoding="utf-8")
            fm = parse_frontmatter(md_text)
            h1 = parse_h1_title(md_text) or topic_id
            for root in extract_fm_list(fm, "mn_roots"):
                val = root.upper()
                if val and val not in mn_roots:
                    mn_roots.append(val)
        else:
            h1 = (state or {}).get("title") or topic_id

        if fm.get("状态") == "雏形":
            continue

        status = str((item or {}).get("status") or "")
        next_review = (item or {}).get("nextReviewAt")
        dormant = iso_year(next_review) >= DORMANT_YEAR
        suspended = status == "suspended"
        terminal = status in TERMINAL_QUEUE_STATUSES
        graduated = is_item_graduated(item, state)
        if (dormant or terminal or suspended) and not graduated:
            dormant_ids.append(topic_id)
            continue

        derived_prio = derive_business_priority(vault, fm)
        raw_prio = (item or {}).get("priority")
        business_priority = clamp_business_priority(raw_prio, derived_prio)
        # Cross-bot contract: priorityScore MUST be non-null finite numeric.
        priority_score = numeric_priority(raw_prio, business_priority)

        sections = parse_h2_sections_with_notes(md_text) if md_text else []
        section_by_id = {s["id"]: s for s in sections}
        section_by_h2 = {s["h2"]: s for s in sections}
        footnote_note_ids: List[str] = []
        for section in sections:
            for uuid_value in section.get("noteIds", []):
                if uuid_value not in footnote_note_ids:
                    footnote_note_ids.append(uuid_value)

        released_h2s: List[Dict[str, Any]] = []
        unreleased_h2s: List[Dict[str, Any]] = []
        released_note_ids: List[str] = []
        latest_released_at: Optional[str] = None
        latest_passed_at: Optional[str] = None
        overall_level: Optional[int] = None
        stage: Optional[str] = None
        if state is not None:
            overall_level = state.get("overallLevel")
            stage = state.get("stage")
            seen_h2s = set()
            seen_ids = set()
            for sub in state.get("subskills") or []:
                level = int(sub.get("level") or 0)
                deferred = bool(sub.get("deferred"))
                sub_id = str(sub.get("id") or "")
                sub_h2 = sub.get("h2") or ""
                seen_h2s.add(sub_h2)
                if sub_id:
                    seen_ids.add(sub_id)
                sec = section_by_h2.get(sub_h2) or section_by_id.get(sub_id) or {}
                note_ids = sec.get("noteIds", [])
                record = {
                    "id": sub.get("id"),
                    "h2": sub_h2,
                    "level": level,
                    "noteIds": list(note_ids),
                }
                if level >= ANKI_RELEASE_MIN_LEVEL and not deferred:
                    released_at = (
                        normalize_utc_iso(sub.get("readAt"))
                        or normalize_utc_iso(sub.get("passedAt"))
                        or normalize_utc_iso(sub.get("lastCheckedAt"))
                    )
                    passed_at = normalize_utc_iso(sub.get("passedAt")) if level >= 4 else None
                    record["releasedAt"] = released_at
                    record["passedAt"] = passed_at
                    released_h2s.append(record)
                    for uuid_value in note_ids:
                        if uuid_value not in released_note_ids:
                            released_note_ids.append(uuid_value)
                    if released_at and (latest_released_at is None or released_at > latest_released_at):
                        latest_released_at = released_at
                    if level >= 4 and passed_at and (latest_passed_at is None or passed_at > latest_passed_at):
                        latest_passed_at = passed_at
                else:
                    unreleased_h2s.append(record)
            for sec in sections:
                if sec["h2"] not in seen_h2s and sec["id"] not in seen_ids:
                    unreleased_h2s.append({
                        "id": sec["id"],
                        "h2": sec["h2"],
                        "level": 0,
                        "noteIds": list(sec.get("noteIds", [])),
                    })
        else:
            for sec in sections:
                unreleased_h2s.append({
                    "id": sec["id"],
                    "h2": sec["h2"],
                    "level": 0,
                    "noteIds": list(sec.get("noteIds", [])),
                })

        active_topics.append({
            "topicId": topic_id,
            "relPath": rel_path,
            "title": h1,
            "status": fm.get("状态"),
            "priorityScore": priority_score,
            "businessPriority": business_priority,
            "nextReviewAt": next_review,
            "intervalDays": (item or {}).get("intervalDays"),
            "overallLevel": overall_level,
            "stage": stage,
            "graduated": graduated,
            "latestReleasedAt": latest_released_at,
            "latestPassedAt": latest_passed_at,
            "releasedNoteIds": released_note_ids,
            "releasedH2s": released_h2s,
            "unreleasedH2s": unreleased_h2s,
            "mnRoots": mn_roots,
            "footnoteNoteIds": footnote_note_ids,
        })

    active_topics.sort(key=export_sort_key)
    dormant_ids = sorted(set(dormant_ids))
    return {
        "schemaVersion": 2,
        "releaseMinLevel": ANKI_RELEASE_MIN_LEVEL,
        "generatedAt": utc_now_iso(),
        "sourceDeck": SOURCE_DECK_LABEL,
        "activeTopics": active_topics,
        "dormantTopicIds": dormant_ids,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--vault", default=str(DEFAULT_VAULT), help="Obsidian vault root path.")
    common.add_argument("--state-dir", default=None, help="Override ORCA_IR_QUEUE_STATE_DIR.")
    common.add_argument("--json", action="store_true", help="Print machine-readable JSON.")

    write_common = argparse.ArgumentParser(add_help=False)
    write_common.add_argument("--vault", default=str(DEFAULT_VAULT), help="Obsidian vault root path.")
    write_common.add_argument("--state-dir", default=None, help="Override ORCA_IR_QUEUE_STATE_DIR.")
    write_common.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    write_common.add_argument("--dry-run", action="store_true")
    # Deprecated no-op flags retained for smooth backward compatibility with external callers.
    write_common.add_argument("--no-reload", action="store_true", help=argparse.SUPPRESS)
    write_common.add_argument("--force-offline", action="store_true", help=argparse.SUPPRESS)

    p = argparse.ArgumentParser(
        description="Socratic tutoring state + orca-ir-queue scheduling manager for 05_Study topics."
    )
    sub = p.add_subparsers(dest="command", required=True)

    p_due = sub.add_parser("due", parents=[common], help="List due 05_Study items.")
    p_due.add_argument("--include-dormant", action="store_true")
    p_due.add_argument("--as-of", help="Local date key YYYY-MM-DD (default: today).")
    p_due.add_argument("--limit", type=int, help="Cap the number of results.")

    p_queue = sub.add_parser(
        "queue",
        parents=[common],
        help="Read-only unified rolling queue (study + guide, dendrite every 3rd).",
    )
    p_queue.add_argument("--today", help="Local date key YYYY-MM-DD (default: today).")
    p_queue.add_argument("--deck", choices=("all", "study", "guide"), default="all", help="Filter source kind (default: all).")
    p_queue.add_argument("--exclude", action="append", help="Comma-separated IDs (itemId/topicId/blockId/pointId) to exclude.")
    p_queue.add_argument("--limit", type=int, help="Optional cap (default: return all due items).")

    p_pick = sub.add_parser("pick", parents=[common], help="Read-only micro-batch picker (S2 main + dendrite, separate S3).")
    p_pick.add_argument("--count", type=int, default=3, help="Max S2 topics to pick (default: 3).")
    p_pick.add_argument("--all", action="store_true", help="Return all due S2 topics with periodic dendrite interleaving.")
    p_pick.add_argument("--today", help="Local date key YYYY-MM-DD (default: today).")

    p_status = sub.add_parser("status", parents=[common], help="Inspect one topic.")
    p_status.add_argument("--topic", required=True, help="Topic id, filename, rel path, or absolute path.")

    p_init = sub.add_parser("init", parents=[write_common], help="Bootstrap Socratic state for a topic.")
    p_init.add_argument("--topic", required=True)
    p_init.add_argument("--force", action="store_true")
    p_init.add_argument("--triaged", action="store_true", help="Initialize with triaged=true (S2b).")
    p_init.add_argument("--sync-weave", action="store_true", help="Also upsert/update the initial schedule in orca-ir-queue.")

    p_triage = sub.add_parser("triage", parents=[write_common], help="Mark topic triaged, defer/undefer H2s, sync queue title.")
    p_triage.add_argument("--topic", required=True)
    p_triage.add_argument("--defer", action="append", help="Comma-separated subskill IDs or exact H2 headings to defer.")
    p_triage.add_argument("--undefer", action="append", help="Comma-separated subskill IDs or exact H2 headings to undefer.")

    p_record = sub.add_parser("record", parents=[write_common], help="Record a session and update/reschedule in orca-ir-queue.")
    p_record.add_argument("--topic", required=True)
    p_record.add_argument("--state-file", "--input", dest="state_file", help="Full state JSON or partial session update JSON.")
    p_record.add_argument("--skipped", action="store_true", help="Skip this session via reschedule (+2d, increments deferCount).")
    p_record.add_argument("--triaged", action="store_true", help="Mark topic triaged=true.")
    p_record.add_argument("--defer", action="append", help="Comma-separated subskill IDs or exact H2 headings to defer.")
    p_record.add_argument("--undefer", action="append", help="Comma-separated subskill IDs or exact H2 headings to undefer.")
    p_record.add_argument("--focus", help="Focus subskill ID or exact H2 heading for S2 interval ladder.")
    p_record.add_argument("--today", help="Local date key YYYY-MM-DD (default: today).")
    p_record.add_argument("--force-same-day", action="store_true", help="Bypass L0->L1 first-read cap and cross-day L4 guard.")
    p_record.add_argument("--schedule-date", help="Override next review date (YYYY-MM-DD).")
    p_record.add_argument("--interval-days", type=int)
    p_record.add_argument("--priority", type=int, help="Explicit business priority 1..10 (otherwise preserved/derived).")
    p_record.add_argument("--require-s3", action="store_true", help="Keep the one-shot S3 stress stage even for a graduated topic.")
    p_record.add_argument("--pick-first", action="store_true", help="Use the first item when duplicates exist.")

    p_batch = sub.add_parser("record-batch", parents=[write_common], help="Batch-record multiple topics (atomic sync-batch).")
    p_batch.add_argument("--input", required=True, help="JSON file containing {\"entries\": [...]}.")
    p_batch.add_argument("--today", help="Local date key YYYY-MM-DD (default: today).")
    p_batch.add_argument("--force-same-day", action="store_true", help="Bypass L0->L1 first-read cap and cross-day L4 guard.")

    p_graduate = sub.add_parser("graduate", parents=[write_common], help="Graduate a topic (done --reason graduated).")
    p_graduate.add_argument("--topic", required=True)

    p_sync = sub.add_parser("sync-h2", parents=[write_common], help="Append newly added Markdown H2s as L0 make-up subskills.")
    p_sync.add_argument("--topic", required=True)

    sub.add_parser("prune-stubs", parents=[write_common], help="Remove 状态: 雏形 study items from orca-ir-queue.")

    p_setp = sub.add_parser("set-priority", parents=[write_common], help="Update the business priority of one topic.")
    p_setp.add_argument("--topic", required=True)
    prio_group = p_setp.add_mutually_exclusive_group(required=True)
    prio_group.add_argument("--priority", type=int, help="Explicit business priority 1..10.")
    prio_group.add_argument("--auto", action="store_true", help="Reset to derive_business_priority().")

    sub.add_parser("dedupe", parents=[write_common], help="Remove duplicate study items sharing the same sourcePath.")

    p_split = sub.add_parser("migrate-split", parents=[write_common], help="Migrate Socratic state and queue items per split manifest.")
    p_split.add_argument("--manifest", required=True, help="Path to split-manifest.json.")
    p_split.add_argument("--today", help="Local date key YYYY-MM-DD (default: today).")

    p_exp = sub.add_parser("export-priorities", parents=[common], help="Read-only v2 export of 05_Study topic priorities.")
    p_exp.add_argument("--output", help="Optional caller-specified JSON output path.")
    return p


def format_due_markdown(rep: Dict[str, Any]) -> str:
    lines = [
        f"# Socratic IR due list (as of {rep['asOf']})",
        f"- `{rep['sourceDeck']}` active 05_Study items: `{rep['count']}`",
    ]
    for it in rep["items"]:
        mark = "DUE" if it["isDue"] else "queued"
        prio = it["priorityScore"] if it["priorityScore"] is not None else "-"
        soc = it["socraticState"]
        soc_txt = f"L{soc.get('overallLevel')}/{soc.get('stage')}" if soc.get("initialized") else "uninitialized"
        dup = " [DUP]" if it["duplicate"] else ""
        lines.append(
            f"- [{mark}][P{prio}] `{it['topicId']}` {it['title'] or ''} — {it['path']}"
            f" (next={it['nextReviewAt']}, 状态={it['frontmatterStatus']}, Socratic={soc_txt}){dup}"
        )
    if rep["duplicates"]:
        lines.append("- **Duplicate sourcePath groups (fix with `socratic_ir.py dedupe`)**:")
        for d in rep["duplicates"]:
            lines.append(f"  - `{d['path']}`: {', '.join(d['ids'])}")
    return "\n".join(lines)


def format_queue_markdown(rep: Dict[str, Any]) -> str:
    lines = [
        f"# 增量学习全排期滚动队列 (today={rep['today']}, deck={rep['deckFilter']})",
        f"- 到期总数: `{rep['totalDueCount']}` ｜ 课题 S2: `{rep['dueStudyS2Count']}` ｜ "
        f"阅读指引: `{rep['dueGuideCount']}` ｜ 已排除: `{rep['excludedCount']}` ｜ "
        f"到期 S3 提醒: `{rep['dueS3Count']}`",
        "",
        "## 有序滚动队列",
    ]
    if not rep["items"]:
        lines.append("- （当前无待推进到期项）")
    else:
        for it in rep["items"]:
            slot_lbl = "[主线]" if it["slot"] == "main" else ("[树突·顺延]" if it.get("dendriteFallback") else "[树突]")
            prio = f"P{it['businessPriority']}"
            order = it.get("order")
            if it["kind"] == "study_s2":
                progress = f"读{it['readCount']}/{it['totalH2s']} · 通{it['passedCount']}/{it['totalH2s']}"
                if it["deferredCount"]:
                    progress += f" · 延{it['deferredCount']}"
                focus = it.get("focusSubskill")
                focus_txt = f"{focus['id']}(L{focus['level']}): {focus['h2']}" if focus else "-"
                lines.append(
                    f"{order}. {slot_lbl}[{prio}][{it['deck']}] `{it['topicId']}` {it['title']} "
                    f"— {it['subStage']} ({progress}) ｜ 模式: `{it['mode']}` ｜ 焦点: {focus_txt}"
                )
            else:
                kind_lbl = "卡点" if it["guidePointKind"] == "snag" else "底座"
                lines.append(
                    f"{order}. {slot_lbl}[{prio}][{it['deck']}·{kind_lbl}] `{it['itemId']}` {it['title']} "
                    f"— 模式: `{it['mode']}` ｜ 来源: `{it['path']}`"
                )
                excerpt = str(it.get("blockExcerpt") or "").strip()
                if excerpt:
                    first_line = excerpt.splitlines()[0].strip()
                    if len(first_line) > 120:
                        first_line = first_line[:119] + "…"
                    lines.append(f"    - 摘录: {first_line}")
    lines.append("")
    lines.append("## 到期 S3 待压测提醒（不占滚动主队列）")
    if not rep["dueS3"]:
        lines.append("- （无到期 S3 课题）")
    else:
        for it in rep["dueS3"]:
            lines.append(
                f"- [P{it['businessPriority']}] `{it['topicId']}` {it['title']} "
                f"(通{it['passedCount']}/{it['totalH2s']}, next={it['nextReviewAt']})"
            )
    return "\n".join(lines)


def format_pick_markdown(rep: Dict[str, Any]) -> str:
    lines = [
        f"# Socratic IR 微批推荐 (today={rep['today']}, count={rep['count']})",
        f"- 来源: `{rep['sourceDeck']}` ｜ 到期 S2: `{rep['dueS2Count']}` ｜ 到期 S3: `{rep['dueS3Count']}`",
        "",
        "## 本轮推荐微批 (S2)",
    ]
    if not rep["picked"]:
        lines.append("- （无到期 S2 课题）")
    else:
        lines.append("| 槽位 | 优先级 | 课题 | 阶段 | 进度 | 模式 | 焦点 H2 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for it in rep["picked"]:
            slot = "主线" if it["slot"] == "main" else ("树突(顺延)" if it.get("dendriteFallback") else "树突保鲜")
            progress = f"读{it['readCount']}/{it['totalH2s']} · 通{it['passedCount']}/{it['totalH2s']}"
            if it["deferredCount"]:
                progress += f" · 延{it['deferredCount']}"
            focus = it.get("focusSubskill")
            focus_txt = f"{focus['id']} (L{focus['level']}): {focus['h2']}" if focus else "-"
            lines.append(
                f"| {slot} | P{it['businessPriority']} | `{it['topicId']}` {it['title']} "
                f"| {it['subStage']} | {progress} | `{it['mode']}` | {focus_txt} |"
            )
        for it in rep["picked"]:
            if it.get("allSubskills"):
                lines.append("")
                lines.append(f"### `{it['topicId']}` {it['title']} — 待分拣 H2 列表")
                for sub in it["allSubskills"]:
                    lines.append(f"- `{sub['id']}`: {sub['h2']}")
    lines.append("")
    lines.append("## 到期 S3 待压测（不占 S2 槽位）")
    if not rep["dueS3"]:
        lines.append("- （无到期 S3 课题）")
    else:
        for it in rep["dueS3"]:
            lines.append(
                f"- [P{it['businessPriority']}] `{it['topicId']}` {it['title']} "
                f"(通{it['passedCount']}/{it['totalH2s']}, next={it['nextReviewAt']})"
            )
    return "\n".join(lines)


def format_status_markdown(rep: Dict[str, Any]) -> str:
    fm = rep["frontmatter"]
    raw_tags = fm.get("tags") or []
    if isinstance(raw_tags, str):
        raw_tags = [raw_tags]
    raw_mn = fm.get("mn_roots") or []
    if isinstance(raw_mn, str):
        raw_mn = [raw_mn]
    tags = ", ".join(str(x) for x in raw_tags)
    mn = ", ".join(str(x) for x in raw_mn)
    lines = [
        f"# Socratic status: `{rep['topicId']}` {rep['h1']}",
        f"- 路径: `{rep['relPath']}`",
        f"- 状态: `{fm.get('状态')}` ｜ tags: `{tags}` ｜ mn_roots: `{mn}`",
        f"- H2 主张链 ({len(rep['h2Claims'])}):",
    ]
    for c in rep["h2Claims"]:
        lines.append(f"  - {c['id']}: {c['h2']}")
    q = rep["queue"]
    if q.get("present"):
        lines.append(
            f"- 队列项: `{q.get('itemId')}` (matches={q.get('matchCount')}) "
            f"status={q.get('status')} P{q.get('priority')} "
            f"interval={q.get('intervalDays')}d defer={q.get('deferCount')} next={q.get('nextReviewAt')}"
        )
    else:
        lines.append("- 队列项: 未在 `orca-ir-queue` 中发现")
    st = rep["state"]
    if st.get("initialized"):
        d = st["data"]
        subs = " ".join(f"{s['id']}:L{s.get('level', 0)}" for s in d.get("subskills", []))
        lines.append(
            f"- Socratic 状态: {st['file']} → stage={d.get('stage')} "
            f"overallLevel={d.get('overallLevel')} overallPercent={d.get('overallPercent')} "
            f"graduated={d.get('graduated')} ({subs})"
        )
    else:
        prev = st["synthesizedPreview"]
        lines.append(
            f"- Socratic 状态: 未初始化（预览 L0/S2，{len(prev.get('subskills', []))} 个 SS；"
            f"`socratic_ir.py init --topic {rep['topicId']}`）"
        )
    return "\n".join(lines)


def format_export_priorities_markdown(rep: Dict[str, Any]) -> str:
    lines = [
        f"# Socratic IR priority export v2 ({rep['generatedAt']})",
        f"- source deck: `{rep['sourceDeck']}`",
        f"- active topics: `{len(rep['activeTopics'])}`",
    ]
    for t in rep["activeTopics"]:
        level = f"L{t['overallLevel']}/{t['stage']}" if t["overallLevel"] is not None else "uninitialized"
        grad = " [毕业]" if t.get("graduated") else ""
        lines.append(
            f"- [P{t['businessPriority']}] `{t['topicId']}` {t['title']} — 状态={t['status']} "
            f"next={t['nextReviewAt']} ({level}){grad}"
        )
    if rep["dormantTopicIds"]:
        lines.append(f"- dormant: {', '.join(rep['dormantTopicIds'])}")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    vault = Path(args.vault).expanduser().resolve()
    state_dir = resolve_state_dir(getattr(args, "state_dir", None))
    try:
        if args.command == "due":
            rep = cmd_due(vault, state_dir, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else format_due_markdown(rep))
            return 0
        if args.command == "queue":
            rep = cmd_queue(vault, state_dir, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else format_queue_markdown(rep))
            return 0
        if args.command == "pick":
            rep = cmd_pick(vault, state_dir, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else format_pick_markdown(rep))
            return 0
        if args.command == "status":
            rep = cmd_status(vault, state_dir, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else format_status_markdown(rep))
            return 0
        if args.command == "init":
            rep = cmd_init(vault, state_dir, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "triage":
            rep = cmd_triage(vault, state_dir, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "record":
            rep = cmd_record(vault, state_dir, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "record-batch":
            rep = cmd_record_batch(vault, state_dir, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "graduate":
            rep = cmd_graduate(vault, state_dir, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "sync-h2":
            rep = cmd_sync_h2(vault, state_dir, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "prune-stubs":
            rep = cmd_prune_stubs(vault, state_dir, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "set-priority":
            rep = cmd_set_priority(vault, state_dir, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "dedupe":
            rep = cmd_dedupe(vault, state_dir, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "migrate-split":
            rep = cmd_migrate_split(vault, state_dir, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "export-priorities":
            rep = cmd_export_priorities(vault, state_dir, args)
            if getattr(args, "output", None):
                atomic_write_json(Path(args.output).expanduser(), rep)
            if args.json:
                print(json.dumps(rep, ensure_ascii=False, indent=2))
            else:
                print(format_export_priorities_markdown(rep))
            return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
