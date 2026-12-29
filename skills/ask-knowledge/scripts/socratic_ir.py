#!/usr/bin/env python3
"""Socratic tutoring state manager for `05_Study/` topics inside Weave Incremental Reading.

Persists AI-readable Socratic mastery state (L0-L5 per H2 subskill) as one JSON
file per topic under `01_附件/weave Incremental reading/socratic-state/`, and
updates the matching `chunk-entry` point inside `默认专题.irdeck` in place.
Mirrors the proven safety patterns of `ob-reading-guide/scripts/ir_points.py`:
timestamped backups under `.obsidian/plugins/weave-incremental-reading/backups/socratic-ir/`,
Obsidian CLI write-safety guard, atomic writes, and plugin reload.

v2 (backward compatible with v1 state fields):
- Business priority is fully decoupled from the L0-L5 understanding levels:
  `init`/`record`/`sync-h2` never overwrite an existing Weave `priorityScore` /
  `manualPriority` from L levels. Only an explicit `--priority` or
  `set-priority` updates it; points without any priority are initialised from
  `derive_business_priority()` (active `doing` project tags -> 8, `Area/*` -> 5,
  otherwise 3).
- Per-H2 footnote parsing maps inline `[^n]` refs to their
  `marginnote4app://note/<UUID>` definitions, strictly excluding `## 开放问题`.
- Stage/schedule logic: any H2 below L4 -> S2 (interval by min level); all H2
  >= L4 -> one-shot S3 `+7d` stress reminder; `graduate` parks the Weave point
  at 2099 (`suspended`, `[L5/5 · 常青已毕业]`) instead of the old `+30d` loop;
  new H2s on a graduated topic (`sync-h2`) trigger a make-up exam for the new
  H2 only and re-graduate directly once it passes.
- `prune-stubs` removes `状态: 雏形` chunk-entry points from `默认专题.irdeck`;
  `due` and `export-priorities` filter them out too.
- `export-priorities` now emits `schemaVersion: 2` with single-H2 release
  fields (`releasedH2s`, `releasedNoteIds`, `businessPriority`, `graduated`).

v3 (backward compatible with v1/v2 state files):
- State schemaVersion is 3 with `triaged`, `subStage` (`S2a|S2b|S3|S4`; root
  `stage` stays `S2|S3|S4`), and per-H2 `deferred`, `readAt`, `lastCheckedDate`.
- Full-pass mastery: ALL H2s (including deferred ones, excluding `## 开放问题`)
  must reach L4 before entering S3 (`+7d`).
- Cross-day L4 & L0->L1 first-read hard guards on `record` / `record-batch`
  (bypassable only with `--force-same-day`).
- New Weave title prefixes (`[新 · 待分拣]` for S2a, `[S2 · 读r/N · 通p/N]`
  with optional ` · 延d` for S2b) and focus-based interval ladder
  (`skipped +2d`, `S3 +7d`, `L1/L2 +1d`, `L3/new L4 +2d`, unchanged `+1d`).
  Business priority (`priorityScore` / `manualPriority`) is never overwritten.
- New commands: `pick` (read-only micro-batch), `triage` (bootstrap +
  defer/undefer + title sync), `record-batch` (all-or-nothing preflight +
  single backup + single plugin reload). Enhanced `record` with `--input` alias,
  `--skipped`, `--triaged`, `--defer`, `--undefer`, `--focus`, `--today`,
  `--force-same-day`.
- `export-priorities` keeps its `schemaVersion: 2` backward-compatible contract,
  adds top-level `releaseMinLevel: 1` (Anki front-row release decoupled from
  Socratic L4/S3/graduation), normalizes all exported timestamps to strict UTC
  ISO, and exposes `releasedAt` / `latestReleasedAt` while keeping `passedAt`
  strictly for `level >= 4`.

- v3.1 (full rolling interleaved queue):
  - New read-only `queue` command merges `默认专题.irdeck` (`05_Study/` S2) and
    `阅读指引精读.irdeck` (active due base/snag block points) into one rolling
    interleaved queue with no 3-item cap (dendrite slot every 3rd position:
    3, 6, 9...), separating `dueS3` reminders.
  - `pick` keeps 100% v3 backward compatibility and gains optional `--all`.
  - `export-priorities` keeps its `schemaVersion: 2` backward-compatible contract,
  adds top-level `releaseMinLevel: 1` (Anki front-row release decoupled from
  Socratic L4/S3/graduation), normalizes all exported timestamps to strict UTC
  ISO, and exposes `releasedAt` / `latestReleasedAt` while keeping `passedAt`
  strictly for `level >= 4`.

Commands:
- queue:          read-only unified rolling queue (study S2 + reading guides, dendrite every 3rd)
- due:            list active 05_Study points sorted by due-ness (excludes 雏形)
- pick:           read-only micro-batch picker (S2 main + dendrite, separate S3; optional --all)
- status:         show topic frontmatter, H2 claim chain, Weave schedule and Socratic state
- init:           bootstrap socratic-state/<topicId>.json from H2 headings
- triage:         mark topic triaged, defer/undefer H2s, sync Weave title
- record:         merge a session result and reschedule the Weave point (decoupled priority)
- record-batch:   batch-record multiple topics with atomic single backup & reload
- graduate:       park a topic at 2099 graduation (stage S4, `常青已毕业`)
- sync-h2:        append newly added Markdown H2s (make-up exam on graduated topics)
- prune-stubs:    remove `状态: 雏形` chunk-entry points and rebuild the index
- set-priority:   repair the business priority of one topic (explicit or --auto)
- dedupe:         remove duplicate chunk-entry points sharing the same source.path
- export-priorities: read-only v2 priority export for the MN/Anki side
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import subprocess
import sys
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
PLUGIN_REL = Path(".obsidian") / "plugins" / "weave-incremental-reading"
INDEX_JSON_REL = PLUGIN_REL / "cache" / "incremental-reading" / "point-files-index.json"
BACKUP_DIR_REL = PLUGIN_REL / "backups" / "socratic-ir"
WEAVE_DATA_REL = Path("01_附件") / "weave Incremental reading"
POINTS_DIR_REL = WEAVE_DATA_REL / "points"
STATE_DIR_REL = WEAVE_DATA_REL / "socratic-state"
DECK_FILENAME = "默认专题.irdeck"
GUIDE_DECK_FILENAME = "阅读指引精读.irdeck"
STUDY_REL = "05_Study"
PROJECT_REL = "04_Project"

# Verified against weave-incremental-reading/main.js (IRStateMachineV4 + V3
# public state mapping + i18n `states`): these are the enum values the plugin
# recognises for `schedule.status`; we never invent new ones.
VALID_WEAVE_STATUSES = {"new", "learning", "review", "suspended", "queued", "scheduled", "active"}
TERMINAL_WEAVE_STATUSES = {"done", "archived", "completed", "removed"}
DORMANT_YEAR = 2099
DORMANT_ISO = "2099-01-01T00:00:00.000Z"

SCHEMA_VERSION = 3
# Anki front-row unlock threshold (decoupled from Socratic L4/S3/graduation).
ANKI_RELEASE_MIN_LEVEL = 1

# Understanding-level scheduling is separated from business priority now.
S2A_TITLE_PREFIX = "[新 · 待分拣]"
S3_INTERVAL_DAYS = 7
S3_TITLE_PREFIX = "[L4/5 · S3 待压测]"
GRADUATED_TITLE_PREFIX = "[L5/5 · 常青已毕业]"
SKIPPED_INTERVAL_DAYS = 2

OPEN_QUESTIONS_HEADING = "开放问题"

UUID_RE = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
MARGINNOTE_NOTE_URL_RE = re.compile(
    r"marginnote4app://note/([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})"
)
FOOTNOTE_DEF_RE = re.compile(r"^\[\^([^\]]+)\]:\s*(.*)$")
INLINE_FOOTNOTE_RE = re.compile(r"\[\^([^\]]+)\](?!:)")


# ---------------------------------------------------------------------------
# Time helpers (mirrors ir_points.py)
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
    """Convert YYYY-MM-DD (local day start) to ISO UTC, as Weave IR does."""
    try:
        dt = datetime.strptime(date_key.strip(), "%Y-%m-%d")
    except (ValueError, AttributeError):
        return utc_now_iso()
    local_tz = datetime.now().astimezone().tzinfo
    aware = dt.replace(tzinfo=local_tz).astimezone(timezone.utc)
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
    """Return True iff `next_review` falls on or before local calendar date `today_key`.

    Equivalent to timestamp strictly `<` local midnight of `today_key + 1d`, and
    handles non-`Z` ISO offsets (e.g. `+08:00`) without lexicographic errors.
    """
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


def atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp_path, path)


def backup_files(vault: Path, files: List[Path], label: str) -> Optional[Path]:
    existing: List[Path] = []
    seen: set = set()
    for p in files:
        if not p.exists():
            continue
        key = str(p.resolve())
        if key in seen:
            continue
        seen.add(key)
        existing.append(p)
    if not existing:
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = vault / BACKUP_DIR_REL / f"{stamp}-{label}"
    dest.mkdir(parents=True, exist_ok=True)
    for src in existing:
        shutil.copy2(src, dest / src.name)
    return dest


# ---------------------------------------------------------------------------
# Obsidian / plugin safety helpers (mirrors ir_points.py)
# ---------------------------------------------------------------------------


def is_obsidian_running() -> bool:
    try:
        res = subprocess.run(
            ["pgrep", "-x", "Obsidian"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return res.returncode == 0
    except FileNotFoundError:
        return False


def check_obsidian_cli(vault_name: str) -> Tuple[bool, str]:
    cli = shutil.which("obsidian")
    if not cli:
        return False, "obsidian CLI not found in PATH"
    try:
        res = subprocess.run(
            [cli, f"vault={vault_name}", "version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        out = (res.stdout or res.stderr or "").strip()
        if res.returncode != 0 or out.startswith("Error:") or not out:
            return False, out or f"exit={res.returncode}"
        return True, out
    except Exception as exc:
        return False, str(exc)


def reload_weave_ir_plugin(vault_name: str) -> Tuple[bool, str]:
    cli = shutil.which("obsidian")
    if not cli:
        return False, "obsidian CLI not found in PATH"
    try:
        res = subprocess.run(
            [cli, f"vault={vault_name}", "plugin:reload", "id=weave-incremental-reading"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        out = (res.stdout or res.stderr or "").strip()
        if res.returncode != 0 or out.startswith("Error:"):
            return False, out or f"exit={res.returncode}"
        return True, out or "reloaded"
    except Exception as exc:
        return False, str(exc)


def check_write_safety(vault: Path, force_offline: bool = False) -> Tuple[bool, bool, str]:
    """Return (ok_to_write, should_reload_after, message)."""
    running = is_obsidian_running()
    if not running:
        return True, False, "Obsidian is not running; offline safe write."
    if force_offline:
        return True, False, "Obsidian is running; proceeding due to --force-offline."
    vault_name = vault.name
    cli_ok, cli_msg = check_obsidian_cli(vault_name)
    if not cli_ok:
        return (
            False,
            False,
            f"Blocked: Obsidian is running but `obsidian` CLI is unavailable ({cli_msg}). "
            "Close Obsidian or enable Obsidian CLI before modifying .irdeck files.",
        )
    return True, True, f"Obsidian running; CLI ready ({cli_msg}). Will reload plugin after write."


def rebuild_point_files_index(
    vault: Path, override_decks: Optional[Dict[Path, Dict[str, Any]]] = None
) -> Dict[str, Any]:
    points_dir = vault / POINTS_DIR_REL
    overrides = override_decks or {}
    all_paths = (
        sorted(set(list(points_dir.glob("*.irdeck")) + list(overrides.keys())))
        if points_dir.is_dir()
        else sorted(overrides.keys())
    )
    entries: List[Dict[str, Any]] = []
    for p in all_paths:
        data = overrides[p] if p in overrides else load_json(p)
        pts = data.get("points") or []
        rel_file = normalize_rel_path(str(p), vault)
        entries.append(
            {
                "topicId": data.get("topicId") or p.stem,
                "topicName": data.get("topicName") or p.stem,
                "file": rel_file,
                "pointCount": len(pts),
                "updatedAt": data.get("updatedAt") or utc_now_iso(),
                "pointIds": [str(x.get("id")) for x in pts if x.get("id")],
            }
        )
    return {
        "schemaVersion": 1,
        "updatedAt": utc_now_iso(),
        "files": entries,
    }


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
    root_resolved = root.resolve()
    resolved = (root_resolved / norm_raw).resolve()
    if not resolved.is_relative_to(root_resolved):
        raise ValueError(f"Resolved path escapes root `{root_resolved}`: `{rel_path}`")
    return resolved


def normalize_rel_path(path_str: str, vault: Path) -> str:
    p = Path(path_str)
    if p.is_absolute():
        try:
            return p.resolve().relative_to(vault.resolve()).as_posix()
        except ValueError:
            return p.as_posix()
    return str(path_str).replace("\\", "/").lstrip("/")


def resolve_topic_selector(selector: str, vault: Path) -> Tuple[str, str, Path]:
    """Resolve `S26Q4_026`, `S26Q4_026.md`, `05_Study/S26Q4_026.md` or an absolute path."""
    raw = str(selector or "").strip()
    if not raw:
        raise ValueError("Topic selector cannot be empty")
    as_path = Path(raw)
    if as_path.is_absolute():
        if not as_path.is_file():
            raise FileNotFoundError(f"Target file not found: `{raw}`")
        rel = normalize_rel_path(str(as_path), vault)
        if not rel.startswith(f"{STUDY_REL}/"):
            raise ValueError(f"Topic must live under `{STUDY_REL}/`; got `{rel}`")
        return Path(rel).stem, rel, as_path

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
    """Parse every non-`## 开放问题` H2 section with its footnote-backed MN note UUIDs.

    Footnote definitions are matched with `^[^label]: value` lines (indented
    continuation lines are supported) and scanned for `marginnote4app://note/`
    URLs. Inline references `[^label]` inside each H2 body are mapped to the
    UUIDs of their definitions. UUIDs are uppercased, deduplicated and kept in
    first-appearance order. References inside `## 开放问题` are strictly excluded.

    Returns `[{"id": "SS1", "h2": "...", "noteIds": ["UUID..."]}, ...]`.
    """
    lines = text.splitlines()

    # Pass 1: footnote definitions (label -> ordered UUID list). Fenced code
    # blocks are skipped so a code sample cannot forge a definition.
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

    # Pass 2: walk H2 sections, collecting body lines per section (stopping at
    # `## 开放问题`) and skipping headings inside fenced code blocks.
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

    # Pass 3: resolve inline references per section (fences excluded again).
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


# ---------------------------------------------------------------------------
# Business priority derivation (decoupled from L0-L5)
# ---------------------------------------------------------------------------


def collect_active_project_labels(vault: Path) -> List[str]:
    """Normalized project labels of active (`tags` contains `doing`) projects.

    Collects `Project/*` values from the project's own `tags` and strips the
    leading `#` from `aliases` entries such as `#Project/示例项目甲`,
    deduplicating while preserving first-seen order.
    """
    labels: List[str] = []
    project_dir = vault / PROJECT_REL
    if not project_dir.is_dir():
        return labels
    for proj_file in sorted(project_dir.glob("*.md")):
        try:
            fm = parse_frontmatter(proj_file.read_text(encoding="utf-8"))
        except OSError:
            continue
        tags = fm.get("tags") or []
        if isinstance(tags, str):
            tags = [tags]
        if "doing" not in [str(t).strip() for t in tags]:
            continue
        for tag in tags:
            value = str(tag).strip()
            if value.startswith("Project/"):
                if value not in labels:
                    labels.append(value)
        aliases = fm.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [aliases]
        for alias in aliases:
            value = str(alias).strip()
            if value.startswith("#"):
                value = value[1:].strip()
                if value and value not in labels:
                    labels.append(value)
    return labels


def derive_business_priority(vault: Path, fm: Dict[str, Any]) -> int:
    """Decoupled business priority: active doing project hit -> 8, Area -> 5, else 3."""
    tags = fm.get("tags") or []
    if isinstance(tags, str):
        tags = [tags]
    tags = [str(t).strip() for t in tags]
    if "doing" in tags:
        return 8
    active_project_labels = collect_active_project_labels(vault)
    if any(t in active_project_labels for t in tags):
        return 8
    if any(t.startswith("Area/") for t in tags):
        return 5
    return 3


# ---------------------------------------------------------------------------
# State schema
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
    subskills = [
        new_subskill(f"SS{i}", h2) for i, h2 in enumerate(h2_claims, start=1)
    ]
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
    """Return `S2a | S2b | S3 | S4` while root `stage` stays `S2 | S3 | S4`."""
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
            if level >= 4:
                sub["passedAt"] = sub.get("lastCheckedAt") or state.get("updatedAt") or None
            else:
                sub["passedAt"] = None
        if "readAt" not in sub:
            if level >= 1:
                sub["readAt"] = sub.get("lastCheckedAt") or state.get("updatedAt") or None
            else:
                sub["readAt"] = None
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
            has_progress
            or bool(state.get("history"))
            or bool(state.get("graduated"))
        )
    else:
        state["triaged"] = bool(state["triaged"])
    state["subStage"] = compute_sub_stage(
        subskills,
        triaged=bool(state["triaged"]),
        graduated=bool(state.get("graduated")),
    )
    return state


ensure_state_v2_fields = ensure_state_v3_fields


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
    """Deterministic v3 stage/subStage/title/schedule plan; never touches business priority.

    - All H2s (including deferred ones) must reach >= 4 to exit S2.
    - S2a (`triaged == False`): `[新 · 待分拣]`
    - S2b (`triaged == True`): `[S2 · 读{read}/{total} · 通{passed}/{total}( · 延{d})]`
    - S3 (all >= 4, not graduated): `[L4/5 · S3 待压测]`, `+7d` (unless skipped -> `+2d`)
    - S4 (all >= 4, graduated, not require_s3): `[L5/5 · 常青已毕业]`, 2099 dormant
    - S2 interval ladder:
      - `skipped == True`: `+2d`
      - focus level (`focus_level` if given, else max upgraded level):
        - 1 or 2 -> `+1d`
        - >= 3 (incl. newly L4 while other H2s remain < 4) -> `+2d`
        - no upgrade / 0 -> `+1d`
    """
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
    """Normalize comma-separated CLI strings or JSON lists into clean unique tokens."""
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


def resolve_subskill_target(
    subskills: List[Dict[str, Any]], token: str
) -> Dict[str, Any]:
    """Match a subskill by exact ID (e.g. `SS2`) or exact H2 heading text."""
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
    """Apply --defer / --undefer toggles by ID or exact H2 heading."""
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
    """Merge a full or partial session JSON onto the base state; return (state, diff).

    Enforces v3 rules unless `force_same_day=True`:
    - First read (prev_level == 0): max allowed new level is 1.
    - Promotion from < 4 to >= 4: requires `prev_lastCheckedDate < today_date`
      (strictly cross calendar day) AND `unpromptedRecallPassed == True`.
    - Already >= 4 staying >= 4 does not trigger the guard.
    - Upgrading a subskill automatically clears `deferred = False`.
    - `readAt` is stamped on the first session where level >= 1; `passedAt` on
      first >= 4 (cleared if dropped below 4); `lastCheckedDate` updated on check.
    """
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

            # Validate incoming level type/range before applying v3 guards.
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
                    # Upgrading auto-clears deferred unless caller explicitly kept it?
                    # Spec: if upgraded in this session, auto-set deferred=False.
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
                "lastCheckedAt" in raw
                and new_at_nonempty
                and new_at_raw != prev_last_checked_at
            )
            has_new_date = (
                "lastCheckedDate" in raw
                and new_date_nonempty
                and new_date_raw != prev_last_checked_date
            )

            if check_changed:
                if not has_new_at:
                    target["lastCheckedAt"] = now
                if not has_new_date:
                    if has_new_at:
                        target["lastCheckedDate"] = (
                            iso_to_local_date_key(new_at_raw) or eff_today
                        )
                    else:
                        target["lastCheckedDate"] = eff_today
            elif any(k in raw for k in check_keys):
                if has_new_at and (
                    "lastCheckedDate" not in raw or not new_date_nonempty
                ):
                    target["lastCheckedDate"] = (
                        iso_to_local_date_key(new_at_raw) or eff_today
                    )
                elif new_level > 0:
                    if "lastCheckedAt" not in raw or not new_at_nonempty:
                        target["lastCheckedAt"] = now
                    if "lastCheckedDate" not in raw or not new_date_nonempty:
                        if new_at_nonempty:
                            target["lastCheckedDate"] = (
                                iso_to_local_date_key(new_at_raw) or eff_today
                            )
                        else:
                            target["lastCheckedDate"] = eff_today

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


def build_notes_summary(state: Dict[str, Any], state_file_rel: str) -> str:
    subs = " ".join(
        f"{s['id']}:L{s.get('level', 0)}({s.get('independentChecks', 0)})"
        + ("[延]" if s.get("deferred") else "")
        for s in state.get("subskills", [])
    )
    focus = ",".join(state.get("nextFocus") or [])
    graduated = "1" if state.get("graduated") else "0"
    triaged = "1" if state.get("triaged") else "0"
    return (
        f"stage={state.get('stage')}\n"
        f"subStage={state.get('subStage')}\n"
        f"triaged={triaged}\n"
        f"overallLevel={state.get('overallLevel')}\n"
        f"overallPercent={state.get('overallPercent')}\n"
        f"graduated={graduated}\n"
        f"subskills={subs}\n"
        f"nextFocus={focus}\n"
        f"lastSessionAt={state.get('lastSessionAt') or '-'}\n"
        f"stateFile={state_file_rel}"
    )


# ---------------------------------------------------------------------------
# Deck helpers
# ---------------------------------------------------------------------------


def load_deck(vault: Path) -> Tuple[Path, Dict[str, Any]]:
    deck_path = vault / POINTS_DIR_REL / DECK_FILENAME
    if not deck_path.is_file():
        raise FileNotFoundError(f"Deck not found: `{deck_path}`")
    return deck_path, load_json(deck_path)


def point_source_path(point: Dict[str, Any]) -> str:
    return str((point.get("source") or {}).get("path") or "").replace("\\", "/").strip()


def find_points_by_path(deck: Dict[str, Any], rel_path: str) -> List[Tuple[int, Dict[str, Any]]]:
    return [
        (i, p)
        for i, p in enumerate(deck.get("points") or [])
        if (p.get("pointType") or "chunk-entry") == "chunk-entry"
        and point_source_path(p) == rel_path
    ]


def decide_schedule_status(current: Any, level: int) -> str:
    """L0 always stays `new`; otherwise preserve a verified status, never invent one."""
    if level == 0:
        return "new"
    if isinstance(current, str) and current.strip() in VALID_WEAVE_STATUSES:
        return current.strip()
    return "new"


def apply_point_update(
    point: Dict[str, Any],
    *,
    title_prefix: str,
    level: int,
    interval_days: int,
    priority_explicit: Optional[int],
    priority_derived: int,
    next_review_at: str,
    status: str,
    now: str,
    last_session_at: Optional[str],
    topic_id: str,
    title: str,
    state_file_rel: str,
    state: Dict[str, Any],
    preserve_schedule: bool = False,
) -> Dict[str, Any]:
    """Apply a stage/schedule update to one chunk-entry point; returns a field diff.

    Business priority is decoupled from L levels: an explicit `--priority` wins;
    otherwise an existing `priorityScore` / `manualPriority` is preserved
    untouched, and only points without any priority are initialised from the
    derived business priority (skipped when `preserve_schedule=True`).
    """
    new_title = f"{title_prefix} {topic_id} {title}"
    old_title = str((point.get("userData") or {}).get("title") or "")

    schedule = point.setdefault("schedule", {})
    old_schedule = json.loads(json.dumps(schedule))
    if not preserve_schedule:
        if priority_explicit is not None:
            schedule["priorityScore"] = priority_explicit
            schedule["manualPriority"] = priority_explicit
        elif schedule.get("priorityScore") is None and schedule.get("manualPriority") is None:
            schedule["priorityScore"] = priority_derived
            schedule["manualPriority"] = priority_derived
        schedule["nextReviewAt"] = next_review_at
        schedule["intervalDays"] = interval_days
        schedule["status"] = status
        if last_session_at is not None:
            schedule["lastReviewedAt"] = last_session_at
        schedule.setdefault("snoozeUntil", None)
        schedule.setdefault("doneReason", None)

    timestamps = point.setdefault("timestamps", {})
    timestamps["updatedAt"] = now
    timestamps["lastInteractionAt"] = now

    user_data = point.setdefault("userData", {})
    user_data["title"] = new_title

    meta = point.setdefault("metadata", {})
    had_pending_admission = "pendingFolderAdmission" in meta
    if had_pending_admission:
        meta.pop("pendingFolderAdmission", None)
    old_notes = meta.get("notes")
    meta["notes"] = build_notes_summary(state, state_file_rel)
    meta["pointTitle"] = new_title

    changes = []
    for key, old_val in old_schedule.items():
        if schedule.get(key) != old_val:
            changes.append({"field": f"schedule.{key}", "before": old_val, "after": schedule.get(key)})
    if old_title != new_title:
        changes.append({"field": "userData.title", "before": old_title, "after": new_title})
    if old_notes != meta["notes"]:
        changes.append({"field": "metadata.notes", "before": old_notes, "after": meta["notes"]})
    if had_pending_admission:
        changes.append({"field": "metadata.pendingFolderAdmission", "before": True, "after": None})
    return {
        "pointId": point.get("id"),
        "titleBefore": old_title,
        "titleAfter": new_title,
        "priorityScore": schedule.get("priorityScore") or schedule.get("manualPriority"),
        "changes": changes,
    }


def commit_changes(
    vault: Path,
    *,
    dry_run: bool,
    force_offline: bool,
    no_reload: bool,
    label: str,
    state_path: Optional[Path] = None,
    state_data: Optional[Dict[str, Any]] = None,
    state_writes: Optional[Dict[Path, Dict[str, Any]]] = None,
    modified_decks: Optional[Dict[Path, Dict[str, Any]]] = None,
    extra_backup_files: Optional[List[Path]] = None,
) -> Dict[str, Any]:
    decks = modified_decks or {}
    writes: Dict[Path, Dict[str, Any]] = dict(state_writes or {})
    if state_path is not None and state_data is not None:
        writes[state_path] = state_data
    if dry_run:
        return {
            "dryRun": True,
            "wouldWriteState": bool(writes),
            "wouldWriteStateCount": len(writes),
            "wouldWriteDecks": [p.name for p in decks.keys()],
            "reloaded": False,
        }

    ok, should_reload, safety_msg = check_write_safety(vault, force_offline=force_offline)
    if not ok:
        raise RuntimeError(safety_msg)

    files_to_backup: List[Path] = list(extra_backup_files or [])
    files_to_backup.extend(writes.keys())
    files_to_backup.extend(decks.keys())
    if decks:
        files_to_backup.append(vault / INDEX_JSON_REL)
    backup_dir = backup_files(vault, files_to_backup, label)

    for path, data in writes.items():
        atomic_write_json(path, data)

    for deck_path, deck_data in decks.items():
        deck_data["updatedAt"] = utc_now_iso()
        atomic_write_json(deck_path, deck_data)

    if decks:
        idx_data = rebuild_point_files_index(vault, override_decks=decks)
        atomic_write_json(vault / INDEX_JSON_REL, idx_data)

    reloaded = False
    reload_msg = "skipped (--no-reload)" if no_reload else "skipped (Obsidian not running)"
    if should_reload and not no_reload:
        reloaded, reload_msg = reload_weave_ir_plugin(vault.name)
        if not reloaded:
            raise RuntimeError(f"Files written (backup: {backup_dir}), but plugin reload failed: {reload_msg}")

    return {
        "dryRun": False,
        "backupDir": str(backup_dir) if backup_dir else None,
        "wroteState": bool(writes),
        "wroteStateCount": len(writes),
        "wroteDecks": [p.name for p in decks.keys()],
        "reloaded": reloaded,
        "reloadMessage": reload_msg,
        "safetyMessage": safety_msg,
    }


# ---------------------------------------------------------------------------
# Subcommand implementations
# ---------------------------------------------------------------------------


def cmd_due(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
    deck_path, deck = load_deck(vault)
    as_of = parse_date_key(args.as_of or today_date_key())

    path_groups: Dict[str, List[Dict[str, Any]]] = {}
    for pt in deck.get("points") or []:
        if (pt.get("pointType") or "chunk-entry") != "chunk-entry":
            continue
        src = point_source_path(pt)
        if src:
            path_groups.setdefault(src, []).append(pt)

    items: List[Dict[str, Any]] = []
    for pt in deck.get("points") or []:
        if (pt.get("pointType") or "chunk-entry") != "chunk-entry":
            continue
        src = point_source_path(pt)
        if not src.startswith(f"{STUDY_REL}/"):
            continue
        schedule = pt.get("schedule") or {}
        status = str(schedule.get("status") or "")
        next_review = schedule.get("nextReviewAt")
        dormant = iso_year(next_review) >= DORMANT_YEAR
        suspended = status == "suspended"
        terminal = status in TERMINAL_WEAVE_STATUSES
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

        # `雏形` stub cards never belong to the due queue, in either mode.
        if frontmatter_status == "雏形":
            continue

        state_path = safe_resolve_under(vault, f"{STATE_DIR_REL}/{topic_id}.json")
        if state_path.is_file():
            try:
                state = ensure_state_v3_fields(load_json(state_path))
                socratic = {
                    "initialized": True,
                    "file": normalize_rel_path(str(state_path), vault),
                    "overallLevel": state.get("overallLevel"),
                    "overallPercent": state.get("overallPercent"),
                    "stage": state.get("stage"),
                    "subStage": state.get("subStage"),
                    "triaged": bool(state.get("triaged")),
                    "graduated": bool(state.get("graduated")),
                }
            except (json.JSONDecodeError, OSError):
                socratic = {"initialized": False, "overallLevel": None}
        else:
            socratic = {"initialized": False, "overallLevel": None}

        items.append(
            {
                "id": pt.get("id"),
                "topicId": topic_id,
                "path": src,
                "status": status,
                "dormant": dormant,
                "priorityScore": schedule.get("priorityScore"),
                "nextReviewAt": next_review,
                "isDue": is_due,
                "duplicate": len(path_groups.get(src, [])) > 1,
                "title": (pt.get("userData") or {}).get("title") or (pt.get("metadata") or {}).get("pointTitle"),
                "frontmatterStatus": frontmatter_status,
                "h1": h1,
                "socraticState": socratic,
            }
        )

    items.sort(key=lambda it: (not it["isDue"], -(it["priorityScore"] or 0), str(it["nextReviewAt"] or "")))
    if args.limit is not None:
        items = items[: args.limit]

    duplicates = [
        {"path": src, "count": len(pts), "ids": [str(p.get("id")) for p in pts]}
        for src, pts in sorted(path_groups.items())
        if len(pts) > 1
    ]
    return {
        "vault": str(vault),
        "deckFile": deck_path.name,
        "asOf": as_of,
        "count": len(items),
        "duplicates": duplicates,
        "items": items,
    }


def cmd_status(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, abs_path = resolve_topic_selector(args.topic, vault)
    text = abs_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    h1 = parse_h1_title(text) or topic_id
    h2_claims = parse_h2_claims(text)
    h2_sections = parse_h2_sections_with_notes(text)
    section_by_h2 = {s["h2"]: s for s in h2_sections}

    deck_path, deck = load_deck(vault)
    matches = find_points_by_path(deck, rel_path)
    weave: Dict[str, Any] = {"deck": deck_path.name, "present": len(matches) > 0, "matchCount": len(matches)}
    if matches:
        _, point = matches[0]
        weave.update(
            {
                "pointId": point.get("id"),
                "title": (point.get("userData") or {}).get("title"),
                "schedule": point.get("schedule"),
                "timestamps": point.get("timestamps"),
            }
        )

    state_path = safe_resolve_under(vault, f"{STATE_DIR_REL}/{topic_id}.json")
    state_info: Dict[str, Any]
    if state_path.is_file():
        state_info = {
            "initialized": True,
            "file": normalize_rel_path(str(state_path), vault),
            "data": ensure_state_v3_fields(load_json(state_path)),
        }
    else:
        preview = bootstrap_state(topic_id, rel_path, h1, h2_claims)
        preview["updatedAt"] = None
        state_info = {"initialized": False, "synthesizedPreview": preview}

    return {
        "vault": str(vault),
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
        "weave": weave,
        "state": state_info,
    }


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


def collect_project_alias_map(vault: Path) -> Dict[str, str]:
    """Map project IDs and `Project/*` aliases (lowercased) to canonical project stems.

    Used purely for dendrite-slot overlap detection across `05_Study/` (which
    uses `Project/<name>` tags) and reading guides (which use `projects: [P99_Demo]`).
    """
    alias_map: Dict[str, str] = {}
    project_dir = vault / PROJECT_REL
    if not project_dir.is_dir():
        return alias_map
    for proj_file in sorted(project_dir.glob("*.md")):
        stem = proj_file.stem
        canon = stem.lower()
        alias_map[canon] = canon
        try:
            fm = parse_frontmatter(proj_file.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            continue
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


def extract_point_block_id(point: Dict[str, Any]) -> Optional[str]:
    meta = point.get("metadata") or {}
    obs_id = meta.get("obsidianBlockId")
    if isinstance(obs_id, str) and obs_id.strip():
        return obs_id.strip().lstrip("^")
    for field in ("resumeLink", "notes"):
        val = meta.get(field)
        if isinstance(val, str):
            m = re.search(r"#\^([A-Za-z0-9_-]+)", val)
            if m:
                return m.group(1)
    return None


def infer_guide_point_kind(point: Dict[str, Any]) -> str:
    meta = point.get("metadata") or {}
    explicit = str(meta.get("guidePointKind") or "").strip().lower()
    if explicit in ("base", "snag"):
        return explicit
    title = str((point.get("userData") or {}).get("title") or meta.get("pointTitle") or "")
    if "[卡点]" in title or "卡点" in title:
        return "snag"
    return "base"


def extract_block_excerpt(
    vault: Path,
    rel_path: str,
    block_id: Optional[str],
    *,
    max_lines: int = 6,
    max_chars: int = 500,
) -> str:
    """Extract the block line matching `^<block_id>` and its indented child lines."""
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
    vault: Path, today: str
) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Scan `默认专题.irdeck` and return `(deck_name, s2_candidates, due_s3)`."""
    deck_path, deck = load_deck(vault)
    path_groups: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
    for i, pt in enumerate(deck.get("points") or []):
        if (pt.get("pointType") or "chunk-entry") != "chunk-entry":
            continue
        src = point_source_path(pt)
        if src.startswith(f"{STUDY_REL}/"):
            path_groups.setdefault(src, []).append((i, pt))

    s2_candidates: List[Dict[str, Any]] = []
    due_s3: List[Dict[str, Any]] = []

    for rel_path, entries in sorted(path_groups.items()):
        pt = canonical_point_in_group(entries)
        schedule = pt.get("schedule") or {}
        status = str(schedule.get("status") or "")
        next_review = schedule.get("nextReviewAt")
        dormant = iso_year(next_review) >= DORMANT_YEAR
        terminal = status in TERMINAL_WEAVE_STATUSES
        if dormant or terminal or status == "suspended":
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

        loaded_state = load_socratic_state(vault, topic_id)
        if loaded_state is not None:
            state = ensure_state_v3_fields(loaded_state)
            initialized = True
        else:
            state = bootstrap_state(topic_id, rel_path, h1, h2_claims)
            initialized = False

        if bool(state.get("graduated")) and state.get("subStage") == "S4":
            continue

        business_priority = schedule.get("priorityScore")
        if business_priority is None:
            business_priority = schedule.get("manualPriority")
        if business_priority is None:
            business_priority = derive_business_priority(vault, fm)
        business_priority = int(business_priority)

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
            "pointId": pt.get("id"),
            "title": h1,
            "weaveTitle": (pt.get("userData") or {}).get("title"),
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
    return deck_path.name, s2_candidates, due_s3


def collect_due_guide_items(vault: Path, today: str) -> List[Dict[str, Any]]:
    """Scan `阅读指引精读.irdeck` (if present) for active due block-level reading points."""
    deck_path = vault / POINTS_DIR_REL / GUIDE_DECK_FILENAME
    if not deck_path.is_file():
        return []
    deck = load_json(deck_path)
    items: List[Dict[str, Any]] = []
    for pt in deck.get("points") or []:
        schedule = pt.get("schedule") or {}
        status = str(schedule.get("status") or "").strip().lower()
        if status in TERMINAL_WEAVE_STATUSES or status == "suspended":
            continue
        next_review = schedule.get("nextReviewAt")
        if iso_year(next_review) >= DORMANT_YEAR:
            continue
        if not is_review_due_on_date(next_review, today):
            continue

        rel_path = point_source_path(pt)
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

        point_id = str(pt.get("id") or "")
        block_id = extract_point_block_id(pt)
        guide_point_kind = infer_guide_point_kind(pt)

        raw_prio = schedule.get("priorityScore")
        if raw_prio is None:
            raw_prio = schedule.get("manualPriority")
        if raw_prio is None:
            business_priority = 7 if guide_point_kind == "snag" else 5
        else:
            business_priority = int(raw_prio)

        tags = extract_fm_tags(fm)
        project_tags = sorted(
            set(extract_fm_list(fm, "projects") + [t for t in tags if t.startswith("Project/")])
        )
        area_tags = sorted(
            set(extract_fm_list(fm, "areas") + [t for t in tags if t.startswith("Area/")])
        )

        meta = pt.get("metadata") or {}
        title = (
            (pt.get("userData") or {}).get("title")
            or meta.get("pointTitle")
            or block_id
            or point_id
        )
        excerpt = extract_block_excerpt(vault, rel_path, block_id)
        item_id = block_id or point_id

        items.append(
            {
                "kind": "reading_guide",
                "deck": GUIDE_DECK_FILENAME,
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
    """Order `candidates` into a rolling queue inserting a dendrite slot at indices 2, 5, 8..."""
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


def recommend_pick_action(
    state: Dict[str, Any], today_date: str
) -> Dict[str, Any]:
    """Deterministically choose mode & focus H2 for one picked S2 topic."""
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

    # Priority 2: non-deferred, 1 <= level <= 3, not yet checked today.
    probe_candidates: List[Tuple[Tuple[int, str, int], Dict[str, Any]]] = []
    for idx, sub in enumerate(subskills):
        level = int(sub.get("level") or 0)
        if bool(sub.get("deferred")):
            continue
        if not (1 <= level <= 3):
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

    # Priority 3: first non-deferred L0.
    for sub in subskills:
        if not bool(sub.get("deferred")) and int(sub.get("level") or 0) == 0:
            return {
                "mode": "open_book_read",
                "focusSubskill": brief(sub),
                "allSubskills": None,
            }

    # Priority 4: first deferred H2 with level < 4 (full-pass auto-undefer hint).
    for sub in subskills:
        if bool(sub.get("deferred")) and int(sub.get("level") or 0) < 4:
            return {
                "mode": "undefer_read",
                "focusSubskill": brief(sub),
                "allSubskills": None,
            }

    # Priority 5: all unpassed H2s were already checked today.
    return {
        "mode": "cooldown",
        "focusSubskill": None,
        "allSubskills": None,
    }


def cmd_pick(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
    """Read-only micro-batch picker: main S2 slots + dendrite slot + separate dueS3."""
    pick_all = bool(getattr(args, "all", False))
    if not pick_all and args.count < 1:
        raise ValueError("--count must be >= 1")
    today = parse_date_key(args.today or today_date_key())
    deck_name, s2_candidates, due_s3 = collect_due_study_items(vault, today)

    if pick_all:
        alias_map = collect_project_alias_map(vault)
        picked = interleave_rolling_queue(
            s2_candidates, alias_map=alias_map, id_field="topicId", limit=None
        )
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


def cmd_queue(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
    """Read-only unified rolling queue across 默认专题.irdeck and 阅读指引精读.irdeck."""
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
        study_deck_name, raw_s2, due_s3 = collect_due_study_items(vault, today)
        for it in raw_s2:
            study_items.append(
                {
                    **it,
                    "kind": "study_s2",
                    "deck": study_deck_name,
                    "itemId": it["topicId"],
                }
            )

    guide_items: List[Dict[str, Any]] = []
    if deck_filter in ("all", "guide"):
        guide_items = collect_due_guide_items(vault, today)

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


def cmd_init(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, abs_path = resolve_topic_selector(args.topic, vault)
    text = abs_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    h1 = parse_h1_title(text) or topic_id
    h2_claims = parse_h2_claims(text)
    state_path = safe_resolve_under(vault, f"{STATE_DIR_REL}/{topic_id}.json")
    existed = state_path.is_file()
    if existed and not args.force:
        raise ValueError(
            f"State already initialized at `{state_path}`; pass --force to overwrite."
        )

    triaged = bool(getattr(args, "triaged", False))
    state = bootstrap_state(topic_id, rel_path, h1, h2_claims, triaged=triaged)
    state_file_rel = normalize_rel_path(str(state_path), vault)
    plan = compute_session_plan(
        state.get("subskills", []), graduated_flag=False, triaged=triaged
    )

    modified_decks: Dict[Path, Dict[str, Any]] = {}
    point_update = None
    created_point = False
    if args.sync_weave:
        deck_path, deck = load_deck(vault)
        matches = find_points_by_path(deck, rel_path)
        if len(matches) > 1:
            raise ValueError(
                f"Duplicate points in `{DECK_FILENAME}` for `{rel_path}`: run `socratic_ir.py dedupe` first."
            )
        if matches:
            _, point = matches[0]
        else:
            point = make_chunk_entry_point(deck, topic_id, rel_path, state["updatedAt"])
            deck.setdefault("points", []).append(point)
            created_point = True
        next_review_at = date_key_to_iso(date_key_add_days(today_date_key(), plan["intervalDays"]))
        target_status = decide_schedule_status((point.get("schedule") or {}).get("status"), plan["titleLevel"])
        if target_status == "suspended":
            target_status = "new" if plan["titleLevel"] == 0 else "learning"
        point_update = apply_point_update(
            point,
            title_prefix=plan["titlePrefix"],
            level=plan["titleLevel"],
            interval_days=plan["intervalDays"],
            priority_explicit=None,
            priority_derived=derive_business_priority(vault, fm),
            next_review_at=next_review_at,
            status=target_status,
            now=state["updatedAt"],
            last_session_at=None,
            topic_id=topic_id,
            title=state["title"],
            state_file_rel=state_file_rel,
            state=state,
        )
        modified_decks[deck_path] = deck

    commit = commit_changes(
        vault,
        dry_run=args.dry_run,
        force_offline=args.force_offline,
        no_reload=args.no_reload,
        label="init",
        state_path=state_path,
        state_data=state,
        modified_decks=modified_decks or None,
    )
    return {
        "topicId": topic_id,
        "relPath": rel_path,
        "action": "overwritten" if existed else "created",
        "stateFile": state_file_rel,
        "subskillCount": len(state["subskills"]),
        "triaged": bool(state["triaged"]),
        "subStage": state["subStage"],
        "syncWeave": bool(modified_decks),
        "createdPoint": created_point,
        "pointUpdate": point_update,
        "commit": commit,
    }


def cmd_triage(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, abs_path = resolve_topic_selector(args.topic, vault)
    text = abs_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    h1 = parse_h1_title(text) or topic_id
    h2_claims = parse_h2_claims(text)

    deck_path, deck = load_deck(vault)
    matches = find_points_by_path(deck, rel_path)
    if not matches:
        raise ValueError(f"No chunk-entry point found in `{DECK_FILENAME}` for `{rel_path}`.")
    if len(matches) > 1:
        raise ValueError(
            f"Duplicate points in `{DECK_FILENAME}` for `{rel_path}`: run `socratic_ir.py dedupe` first."
        )
    _, point = matches[0]

    state_path = safe_resolve_under(vault, f"{STATE_DIR_REL}/{topic_id}.json")
    bootstrapped = False
    if state_path.is_file():
        state = ensure_state_v3_fields(load_json(state_path))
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
        state["subskills"],
        triaged=True,
        graduated=bool(state.get("graduated")),
    )
    state["updatedAt"] = now

    graduated_flag = bool(state.get("graduated"))
    plan = compute_session_plan(
        state["subskills"], graduated_flag=graduated_flag, triaged=True
    )
    state_file_rel = normalize_rel_path(str(state_path), vault)
    existing_sch = point.get("schedule") or {}
    existing_status = str(existing_sch.get("status") or "new")
    existing_next = str(existing_sch.get("nextReviewAt") or "")
    activating_stockpile = (
        not bool(state.get("graduated"))
        and (existing_status == "suspended" or iso_year(existing_next) >= DORMANT_YEAR)
    )
    if activating_stockpile:
        triage_interval = plan["intervalDays"]
        triage_next = date_key_to_iso(date_key_add_days(today_date_key(), triage_interval))
        triage_status = "new" if plan["titleLevel"] == 0 else "learning"
    else:
        triage_interval = int(existing_sch.get("intervalDays") or 1)
        triage_next = existing_next
        triage_status = existing_status
    point_update = apply_point_update(
        point,
        title_prefix=plan["titlePrefix"],
        level=plan["titleLevel"],
        interval_days=triage_interval,
        priority_explicit=None,
        priority_derived=derive_business_priority(vault, fm),
        next_review_at=triage_next,
        status=triage_status,
        now=now,
        last_session_at=None,
        topic_id=topic_id,
        title=state["title"],
        state_file_rel=state_file_rel,
        state=state,
        preserve_schedule=not activating_stockpile,
    )

    commit = commit_changes(
        vault,
        dry_run=args.dry_run,
        force_offline=args.force_offline,
        no_reload=args.no_reload,
        label="triage",
        state_path=state_path,
        state_data=state,
        modified_decks={deck_path: deck},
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
        "stateFile": state_file_rel,
        "pointUpdate": point_update,
        "commit": commit,
    }


def prepare_record_mutation(
    vault: Path,
    deck: Dict[str, Any],
    topic_selector: str,
    entry: Dict[str, Any],
    *,
    today_date: str,
    force_same_day: bool,
    now: str,
    state_cache: Optional[Dict[Path, Dict[str, Any]]] = None,
) -> Tuple[Path, Dict[str, Any], Dict[str, Any]]:
    """Validate and apply one record entry in memory; return (state_path, state, report)."""
    topic_id, rel_path, abs_path = resolve_topic_selector(topic_selector, vault)
    text = abs_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    h1 = parse_h1_title(text) or topic_id
    h2_claims = parse_h2_claims(text)

    pick_first = bool(entry.get("pickFirst"))
    matches = find_points_by_path(deck, rel_path)
    if not matches:
        raise ValueError(f"No chunk-entry point found in `{DECK_FILENAME}` for `{rel_path}`.")
    if len(matches) > 1 and not pick_first:
        raise ValueError(
            f"Duplicate points in `{DECK_FILENAME}` for `{rel_path}` "
            f"({len(matches)} matches). Run `socratic_ir.py dedupe` first, or pass --pick-first."
        )
    _, point = matches[0]

    state_path = safe_resolve_under(vault, f"{STATE_DIR_REL}/{topic_id}.json")
    if state_cache is not None and state_path in state_cache:
        base_state = ensure_state_v3_fields(json.loads(json.dumps(state_cache[state_path])))
    elif state_path.is_file():
        base_state = ensure_state_v3_fields(load_json(state_path))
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
        base_state,
        incoming,
        now,
        today_date=today_date,
        force_same_day=force_same_day,
    )

    defer_diff = apply_defer_changes(
        state.setdefault("subskills", []), defer_tokens, undefer_tokens
    )
    # Spec: any subskill upgraded in this session auto-clears `deferred` (upgrade wins).
    upgraded_ids: List[str] = []
    for sid, change in (state_diff.get("subskillLevels") or {}).items():
        if isinstance(change, list) and len(change) == 2 and int(change[1]) > int(change[0]):
            upgraded_ids.append(str(sid))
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
        defer_diff["deferred"] = [
            sid for sid in defer_diff["deferred"] if sid not in upgraded_id_set
        ]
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

    if plan["dormant"]:
        interval_days = 0
        next_review_at = DORMANT_ISO
        schedule_date = "2099-01-01"
        status = "suspended"
    else:
        interval_override = entry.get("intervalDays")
        interval_days = interval_override if interval_override is not None else plan["intervalDays"]
        if not isinstance(interval_days, int) or isinstance(interval_days, bool) or interval_days < 1:
            raise ValueError("--interval-days must be >= 1")
        if entry.get("scheduleDate"):
            schedule_date = parse_date_key(str(entry["scheduleDate"]))
        else:
            schedule_date = date_key_add_days(today_date, interval_days)
        next_review_at = date_key_to_iso(schedule_date)
        status = decide_schedule_status((point.get("schedule") or {}).get("status"), plan["titleLevel"])
        # A re-activated stage (e.g. --require-s3 after graduation) must not
        # stay suspended while scheduled for review again.
        if status == "suspended":
            status = "learning"

    state["stage"] = plan["stage"]
    state["subStage"] = plan["subStage"]
    if plan["dormant"] and not state.get("graduated"):
        state["graduated"] = True
        state["graduatedAt"] = now
    state["updatedAt"] = now

    state_file_rel = normalize_rel_path(str(state_path), vault)
    point_update = apply_point_update(
        point,
        title_prefix=plan["titlePrefix"],
        level=plan["titleLevel"],
        interval_days=interval_days,
        priority_explicit=explicit_priority,
        priority_derived=derive_business_priority(vault, fm),
        next_review_at=next_review_at,
        status=status,
        now=now,
        last_session_at=now,
        topic_id=topic_id,
        title=state["title"],
        state_file_rel=state_file_rel,
        state=state,
    )

    if state_cache is not None:
        state_cache[state_path] = state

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
        "priorityScore": point_update["priorityScore"],
        "scheduleDate": schedule_date,
        "nextReviewAt": next_review_at,
        "stateFile": state_file_rel,
        "stateDiff": state_diff,
        "pointUpdate": point_update,
    }
    return state_path, state, report


def cmd_record(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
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
        merged_defer = parse_token_list(entry.get("defer")) + parse_token_list(args.defer)
        entry["defer"] = parse_token_list(merged_defer)
    if args.undefer:
        merged_undefer = parse_token_list(entry.get("undefer")) + parse_token_list(args.undefer)
        entry["undefer"] = parse_token_list(merged_undefer)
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

    deck_path, deck = load_deck(vault)
    today = parse_date_key(args.today or today_date_key())
    now = utc_now_iso()
    state_path, state, report = prepare_record_mutation(
        vault,
        deck,
        args.topic,
        entry,
        today_date=today,
        force_same_day=bool(args.force_same_day),
        now=now,
    )

    commit = commit_changes(
        vault,
        dry_run=args.dry_run,
        force_offline=args.force_offline,
        no_reload=args.no_reload,
        label="record",
        state_path=state_path,
        state_data=state,
        modified_decks={deck_path: deck},
    )
    report["commit"] = commit
    return report


def cmd_record_batch(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
    payload = load_json(Path(args.input).expanduser())
    if not isinstance(payload, dict) or not isinstance(payload.get("entries"), list):
        raise ValueError("--input must be a JSON object with an `entries` array")
    entries = payload["entries"]
    if not entries:
        raise ValueError("`entries` must be non-empty")

    deck_path, deck = load_deck(vault)
    today = parse_date_key(args.today or today_date_key())
    now = utc_now_iso()

    # Phase 1: preflight & mutate everything in memory; zero writes if any entry fails.
    state_cache: Dict[Path, Dict[str, Any]] = {}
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
            _, _, rep = prepare_record_mutation(
                vault,
                deck,
                topic_selector,
                entry,
                today_date=today,
                force_same_day=bool(args.force_same_day),
                now=now,
                state_cache=state_cache,
            )
        except Exception as exc:
            raise ValueError(f"Batch preflight failed at entries[{idx}] (`{topic_selector}`): {exc}") from exc
        results.append(rep)

    # Phase 2: single backup + atomic write of all states, deck, index + single plugin reload.
    commit = commit_changes(
        vault,
        dry_run=args.dry_run,
        force_offline=args.force_offline,
        no_reload=args.no_reload,
        label="record-batch",
        state_writes=state_cache,
        modified_decks={deck_path: deck},
    )
    return {
        "today": today,
        "entryCount": len(results),
        "uniqueTopicCount": len(state_cache),
        "results": results,
        "commit": commit,
    }


def resolve_split_topic_selector(selector: str, vault: Path) -> Tuple[str, str, Path]:
    """Resolve exact path/stem OR unique prefix (e.g. `S26Q4_055` -> `S26Q4_055 某标题.md`)."""
    try:
        return resolve_topic_selector(selector, vault)
    except FileNotFoundError:
        pass
    raw = str(selector or "").strip().replace("\\", "/").lstrip("./")
    if raw.startswith(f"{STUDY_REL}/"):
        raw = raw[len(STUDY_REL) + 1 :]
    if raw.endswith(".md"):
        raw = raw[:-3]
    study_dir = vault / STUDY_REL
    if not study_dir.is_dir():
        raise FileNotFoundError(f"Study directory not found: `{study_dir}`")
    candidates = sorted(
        p for p in study_dir.glob("*.md")
        if p.stem == raw or p.stem.startswith(f"{raw} ")
    )
    if len(candidates) == 1:
        p = candidates[0]
        rel = normalize_rel_path(str(p), vault)
        return p.stem, rel, p
    if len(candidates) > 1:
        names = ", ".join(p.stem for p in candidates)
        raise ValueError(f"Ambiguous topic prefix `{selector}`; matches: {names}")
    raise FileNotFoundError(
        f"Target file not found for `{selector}` under `{study_dir}`"
    )


def validate_split_manifest(manifest: Any) -> Dict[str, Any]:
    if not isinstance(manifest, dict):
        raise ValueError("Split manifest must be a JSON object")
    schema_version = manifest.get("schemaVersion")
    if isinstance(schema_version, bool) or schema_version != 1:
        raise ValueError(
            f"Unsupported split manifest schemaVersion `{schema_version!r}`; expected 1"
        )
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
            raise ValueError(
                f"Split manifest h2Moves[{idx}].rewritten must be a boolean, got `{rewritten_raw!r}`"
            )
        h2_moves.append(
            {
                "fromTopic": from_topic,
                "oldH2": old_h2,
                "toTopic": to_topic,
                "newH2": new_h2,
                "rewritten": rewritten_raw,
            }
        )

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


def make_chunk_entry_point(
    deck: Dict[str, Any],
    topic_id: str,
    rel_path: str,
    now: str,
) -> Dict[str, Any]:
    """Create a fresh Weave `chunk-entry` point matching existing `.irdeck` schema."""
    deck_topic_id = str(deck.get("topicId") or "默认专题")
    point_id = f"chunk-{uuid.uuid4().hex[:12]}"
    return {
        "id": point_id,
        "pointType": "chunk-entry",
        "materialId": f"mat-{topic_id}",
        "source": {
            "id": f"mat-{topic_id}",
            "type": "markdown",
            "path": rel_path,
            "title": topic_id,
        },
        "timestamps": {
            "createdAt": now,
            "updatedAt": now,
            "lastInteractionAt": now,
        },
        "schedule": {
            "status": "new",
            "nextReviewAt": now,
            "lastReviewedAt": None,
            "intervalDays": 1,
            "snoozeUntil": None,
            "doneReason": None,
        },
        "relations": {
            "topicIds": [deck_topic_id],
            "parentPointId": None,
            "linkedCardIds": [],
            "linkedNotePaths": [],
        },
        "userData": {"title": topic_id, "tags": [], "isStarred": False},
        "stats": {
            "impressionCount": 0,
            "reviewCount": 0,
            "extractCount": 0,
            "cardCreatedCount": 0,
            "noteCreatedCount": 0,
            "totalReadingTimeMs": 0,
        },
        "metadata": {
            "sourceTitle": topic_id,
            "chunkFilePath": rel_path,
            "sourcePath": rel_path,
            "rawFilePath": rel_path,
            "externalDocument": True,
            "tagGroupId": "default",
            "provenanceRole": "root",
            "pointTitle": topic_id,
        },
    }


def _find_existing_state_path(vault: Path, topic_id: str, raw_selector: Optional[str] = None) -> Optional[Path]:
    state_root = vault / STATE_DIR_REL
    cand = safe_resolve_under(state_root, f"{topic_id}.json")
    if cand.is_file():
        return cand
    if raw_selector:
        raw_stem = str(raw_selector).strip().replace("\\", "/")
        if raw_stem.startswith(f"{STUDY_REL}/"):
            raw_stem = raw_stem[len(STUDY_REL) + 1 :]
        if raw_stem.endswith(".md"):
            raw_stem = raw_stem[:-3]
        if raw_stem and raw_stem != topic_id:
            alt = safe_resolve_under(state_root, f"{raw_stem}.json")
            if alt.is_file():
                return alt
    return None


def cmd_migrate_split(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
    manifest_path = Path(args.manifest).expanduser()
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Split manifest not found: `{manifest_path}`")
    manifest = validate_split_manifest(load_json(manifest_path))

    today = parse_date_key(args.today or today_date_key())
    now = utc_now_iso()
    deck_path, deck = load_deck(vault)
    warnings: List[str] = []

    raw_source = manifest["sourceTopic"]
    raw_targets = manifest["targetTopics"]

    # Resolve target topics (must all exist on disk in 05_Study/).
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

    # Resolve source topic (may be omitted from targetTopics if fully split out).
    source_info: Optional[Dict[str, Any]] = None
    source_state_path: Optional[Path] = None
    if raw_source in alias_to_id:
        source_id = alias_to_id[raw_source]
        source_info = target_info[source_id]
        source_state_path = _find_existing_state_path(vault, source_id, raw_source)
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
            source_state_path = _find_existing_state_path(vault, source_id, raw_source)
        except FileNotFoundError:
            source_state_path = _find_existing_state_path(vault, raw_source, raw_source)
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

    # Map every topic selector in h2Moves cleanly.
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
        from_id = resolve_move_topic(m["fromTopic"], "fromTopic", known_from_ids)
        to_id = resolve_move_topic(m["toTopic"], "toTopic", target_id_set)
        normalized_moves.append(
            {
                "fromTopic": from_id,
                "oldH2": m["oldH2"],
                "toTopic": to_id,
                "newH2": m["newH2"],
                "rewritten": m["rewritten"],
            }
        )

    # Load existing socratic states for source and any target that already has one.
    existing_states: Dict[str, Dict[str, Any]] = {}
    existing_state_paths: Dict[str, Path] = {}
    if source_state_path is not None and source_state_path.is_file():
        existing_states[source_id] = ensure_state_v3_fields(load_json(source_state_path))
        existing_state_paths[source_id] = source_state_path
    for tid in target_ids:
        if tid in existing_states:
            continue
        sp = _find_existing_state_path(vault, tid)
        if sp is not None and sp.is_file():
            existing_states[tid] = ensure_state_v3_fields(load_json(sp))
            existing_state_paths[tid] = sp

    source_had_state = source_id in existing_states

    # Determine sourceTopic businessPriority for inheritance.
    source_matches = find_points_by_path(deck, source_info["relPath"])
    source_priority: Optional[int] = None
    if source_matches:
        _, src_pt = source_matches[0]
        src_sch = src_pt.get("schedule") or {}
        raw_sp = src_sch.get("priorityScore")
        if raw_sp is None:
            raw_sp = src_sch.get("manualPriority")
        if raw_sp is not None:
            source_priority = int(raw_sp)
    if source_priority is None:
        source_priority = derive_business_priority(vault, source_info.get("fm") or {})

    # Pre-index existing subskills by (topic_id, exact h2).
    existing_sub_by_h2: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for tid, st in existing_states.items():
        existing_sub_by_h2[tid] = {
            str(s.get("h2") or "").strip(): s
            for s in (st.get("subskills") or [])
            if isinstance(s, dict)
        }

    # Index moves.
    moved_out_by_topic: Dict[str, set] = {}
    preserved_move_by_target: Dict[str, Dict[str, Tuple[str, str, Dict[str, Any]]]] = {}
    rewritten_target_h2s: Dict[str, set] = {}
    if source_had_state:
        for m in normalized_moves:
            from_id = m["fromTopic"]
            old_h2 = m["oldH2"]
            to_id = m["toTopic"]
            new_h2 = m["newH2"]
            moved_out_by_topic.setdefault(from_id, set()).add(old_h2)
            if m["rewritten"]:
                rewritten_target_h2s.setdefault(to_id, set()).add(new_h2)
                continue
            src_sub = existing_sub_by_h2.get(from_id, {}).get(old_h2)
            if src_sub is not None:
                preserved_move_by_target.setdefault(to_id, {})[new_h2] = (
                    from_id,
                    old_h2,
                    src_sub,
                )
            else:
                warnings.append(
                    f"h2Move from `{from_id}` `{old_h2}` -> `{to_id}` `{new_h2}` "
                    f"not found in existing state; target H2 will initialize at L0."
                )
            if new_h2 not in target_info[to_id]["h2s"]:
                warnings.append(
                    f"h2Move target `{to_id}` `{new_h2}` not found among on-disk core H2s; skipped."
                )

    state_writes: Dict[Path, Dict[str, Any]] = {}
    migrated_topics: List[Dict[str, Any]] = []
    total_preserved = 0
    total_rewritten_reset = 0
    total_initialized_l0 = 0

    for tid in target_ids:
        info = target_info[tid]
        rel_path = info["relPath"]
        fm = info["fm"]
        h1 = info["h1"]
        disk_h2s = info["h2s"]

        had_own_state = tid in existing_states
        prev_state = existing_states.get(tid)
        target_state_path = safe_resolve_under(vault, f"{STATE_DIR_REL}/{tid}.json")
        state_file_rel = normalize_rel_path(str(target_state_path), vault)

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
            # Keep triaged if already triaged or if any H2 has progress.
            new_state["triaged"] = bool(
                new_state.get("triaged")
                or any(int(s.get("level") or 0) > 0 for s in new_subskills)
            )
            action = "updated"
        else:
            has_progress = any(int(s.get("level") or 0) > 0 for s in new_subskills)
            new_state = bootstrap_state(
                tid, rel_path, h1, [], triaged=has_progress
            )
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

        # Compute overall / stage / subStage.
        graduated_flag = bool(new_state.get("graduated")) if had_own_state else False
        overall_level, overall_percent, stage = compute_overall(
            new_subskills, graduated=graduated_flag
        )
        new_state["overallLevel"] = overall_level
        new_state["overallPercent"] = overall_percent
        new_state["stage"] = stage
        new_state["subStage"] = compute_sub_stage(
            new_subskills,
            triaged=bool(new_state.get("triaged")),
            graduated=graduated_flag,
        )
        new_state["updatedAt"] = now
        state_writes[target_state_path] = new_state

        # Sync / create Weave chunk-entry point in 默认专题.irdeck.
        matches = find_points_by_path(deck, rel_path)
        if len(matches) > 1:
            raise ValueError(
                f"Duplicate points in `{DECK_FILENAME}` for `{rel_path}`: run `socratic_ir.py dedupe` first."
            )
        created_point = False
        if matches:
            _, point = matches[0]
        else:
            point = make_chunk_entry_point(deck, tid, rel_path, now)
            deck.setdefault("points", []).append(point)
            created_point = True

        existing_sch = point.get("schedule") or {}
        existing_prio = existing_sch.get("priorityScore")
        if existing_prio is None:
            existing_prio = existing_sch.get("manualPriority")
        derived_prio = derive_business_priority(vault, fm)

        if had_own_state and existing_prio is not None:
            # Preserve existing explicit businessPriority for topics that already had state.
            target_prio_explicit: Optional[int] = None
            eff_prio_derived = int(existing_prio)
        elif source_had_state:
            # Newly created target (or target without prior state): inherit source priority,
            # floored at its own tag-derived priority.
            target_prio_explicit = max(source_priority, derived_prio)
            eff_prio_derived = target_prio_explicit
        else:
            # Graceful degradation: no source state -> use target's own derived priority.
            target_prio_explicit = None if existing_prio is not None else derived_prio
            eff_prio_derived = derived_prio

        plan = compute_session_plan(
            new_subskills,
            graduated_flag=graduated_flag,
            triaged=bool(new_state.get("triaged")),
        )

        existing_next = existing_sch.get("nextReviewAt")
        existing_status = str(existing_sch.get("status") or "new")
        existing_interval = existing_sch.get("intervalDays")
        existing_is_dormant = (
            existing_status == "suspended" or iso_year(existing_next) >= DORMANT_YEAR
        )

        if plan["dormant"]:
            interval_days = 0
            next_review_at = DORMANT_ISO
            status = "suspended"
        elif plan["stage"] == "S3":
            if (
                not created_point
                and prev_state is not None
                and prev_state.get("stage") == "S3"
                and not existing_is_dormant
                and existing_next
            ):
                interval_days = int(existing_interval or S3_INTERVAL_DAYS)
                next_review_at = str(existing_next)
            else:
                interval_days = S3_INTERVAL_DAYS
                next_review_at = date_key_to_iso(date_key_add_days(today, interval_days))
            status = decide_schedule_status(existing_status, plan["titleLevel"])
            if status == "suspended":
                status = "learning"
        else:
            if not created_point and not existing_is_dormant and existing_next:
                interval_days = int(existing_interval or plan["intervalDays"])
                next_review_at = str(existing_next)
                status = decide_schedule_status(existing_status, plan["titleLevel"])
            else:
                interval_days = plan["intervalDays"]
                next_review_at = date_key_to_iso(date_key_add_days(today, interval_days))
                status = decide_schedule_status(existing_status, plan["titleLevel"])
                if status == "suspended":
                    status = "learning"

        point_update = apply_point_update(
            point,
            title_prefix=plan["titlePrefix"],
            level=plan["titleLevel"],
            interval_days=interval_days,
            priority_explicit=target_prio_explicit,
            priority_derived=eff_prio_derived,
            next_review_at=next_review_at,
            status=status,
            now=now,
            last_session_at=None,
            topic_id=tid,
            title=h1,
            state_file_rel=state_file_rel,
            state=new_state,
        )

        total_preserved += preserved_count
        total_rewritten_reset += rewritten_reset_count
        total_initialized_l0 += initialized_l0_count

        migrated_topics.append(
            {
                "topicId": tid,
                "relPath": rel_path,
                "stateFile": state_file_rel,
                "action": action,
                "pointId": point_update["pointId"],
                "createdPoint": created_point,
                "stage": new_state["stage"],
                "subStage": new_state["subStage"],
                "overallLevel": new_state["overallLevel"],
                "overallPercent": new_state["overallPercent"],
                "businessPriority": point_update["priorityScore"],
                "intervalDays": interval_days,
                "nextReviewAt": next_review_at,
                "subskillCount": len(new_subskills),
                "preservedCount": preserved_count,
                "rewrittenResetCount": rewritten_reset_count,
                "initializedL0Count": initialized_l0_count,
                "totalResetToL0Count": rewritten_reset_count + initialized_l0_count,
            }
        )

    extra_backups: List[Path] = []
    if source_state_path is not None and source_state_path.exists():
        extra_backups.append(source_state_path)

    commit = commit_changes(
        vault,
        dry_run=args.dry_run,
        force_offline=args.force_offline,
        no_reload=args.no_reload,
        label="migrate-split",
        state_writes=state_writes,
        modified_decks={deck_path: deck},
        extra_backup_files=extra_backups,
    )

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
        "backupDir": commit.get("backupDir"),
        "reloaded": commit.get("reloaded", False),
        "commit": commit,
    }


def cmd_graduate(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, abs_path = resolve_topic_selector(args.topic, vault)
    text = abs_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)

    state_path = safe_resolve_under(vault, f"{STATE_DIR_REL}/{topic_id}.json")
    if not state_path.is_file():
        raise ValueError(
            f"Socratic state not initialized at `{state_path}`; run `socratic_ir.py init --topic {topic_id}` first."
        )
    state = ensure_state_v3_fields(load_json(state_path))
    subskills = state.get("subskills") or []
    if not subskills:
        raise ValueError(f"Topic `{topic_id}` has no subskills; cannot graduate.")
    for sub in subskills:
        level = int(sub.get("level") or 0)
        if level < 4:
            raise ValueError(
                f"Cannot graduate: `{sub.get('id')}` (`{sub.get('h2')}`) is at L{level} < 4."
            )

    deck_path, deck = load_deck(vault)
    matches = find_points_by_path(deck, rel_path)
    if not matches:
        raise ValueError(f"No chunk-entry point found in `{DECK_FILENAME}` for `{rel_path}`.")
    if len(matches) > 1:
        raise ValueError(
            f"Duplicate points in `{DECK_FILENAME}` for `{rel_path}`: run `socratic_ir.py dedupe` first."
        )
    _, point = matches[0]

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

    state_file_rel = normalize_rel_path(str(state_path), vault)
    point_update = apply_point_update(
        point,
        title_prefix=GRADUATED_TITLE_PREFIX,
        level=5,
        interval_days=0,
        priority_explicit=None,
        priority_derived=derive_business_priority(vault, fm),
        next_review_at=DORMANT_ISO,
        status="suspended",
        now=now,
        last_session_at=None,
        topic_id=topic_id,
        title=state.get("title") or topic_id,
        state_file_rel=state_file_rel,
        state=state,
    )

    commit = commit_changes(
        vault,
        dry_run=args.dry_run,
        force_offline=args.force_offline,
        no_reload=args.no_reload,
        label="graduate",
        state_path=state_path,
        state_data=state,
        modified_decks={deck_path: deck},
    )
    return {
        "topicId": topic_id,
        "relPath": rel_path,
        "stage": state["stage"],
        "graduated": True,
        "graduatedAt": state["graduatedAt"],
        "overallLevel": state["overallLevel"],
        "overallPercent": state["overallPercent"],
        "stateFile": state_file_rel,
        "pointUpdate": point_update,
        "commit": commit,
    }


def next_subskill_ids(existing: List[Dict[str, Any]], count: int) -> List[str]:
    max_n = 0
    for sub in existing:
        m = re.match(r"^SS(\d+)$", str(sub.get("id") or ""))
        if m:
            max_n = max(max_n, int(m.group(1)))
    return [f"SS{max_n + i + 1}" for i in range(count)]


def cmd_sync_h2(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, abs_path = resolve_topic_selector(args.topic, vault)
    text = abs_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)

    state_path = safe_resolve_under(vault, f"{STATE_DIR_REL}/{topic_id}.json")
    if not state_path.is_file():
        raise ValueError(
            f"Socratic state not initialized at `{state_path}`; run `socratic_ir.py init --topic {topic_id}` first."
        )
    state = ensure_state_v3_fields(load_json(state_path))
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
            "commit": {"dryRun": False, "changed": False, "reloaded": False},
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
        subskills,
        triaged=bool(state.get("triaged")),
        graduated=bool(state.get("graduated")),
    )
    state["updatedAt"] = now

    modified_decks: Dict[Path, Dict[str, Any]] = {}
    point_update = None
    graduated_flag = bool(state.get("graduated")) or fm.get("状态") == "常青"
    if graduated_flag:
        deck_path, deck = load_deck(vault)
        matches = find_points_by_path(deck, rel_path)
        if not matches:
            raise ValueError(
                f"No chunk-entry point found in `{DECK_FILENAME}` for `{rel_path}`; "
                f"cannot re-activate the graduated topic for the make-up exam."
            )
        if len(matches) > 1:
            raise ValueError(
                f"Duplicate points in `{DECK_FILENAME}` for `{rel_path}`: run `socratic_ir.py dedupe` first."
            )
        _, point = matches[0]
        plan = compute_session_plan(
            subskills, graduated_flag=False, triaged=bool(state.get("triaged"))
        )
        next_review_at = date_key_to_iso(date_key_add_days(today_date_key(), 1))
        state_file_rel = normalize_rel_path(str(state_path), vault)
        point_update = apply_point_update(
            point,
            title_prefix=plan["titlePrefix"],
            level=plan["titleLevel"],
            interval_days=1,
            priority_explicit=None,
            priority_derived=derive_business_priority(vault, fm),
            next_review_at=next_review_at,
            status="learning",
            now=now,
            last_session_at=None,
            topic_id=topic_id,
            title=state.get("title") or topic_id,
            state_file_rel=state_file_rel,
            state=state,
        )
        modified_decks[deck_path] = deck

    commit = commit_changes(
        vault,
        dry_run=args.dry_run,
        force_offline=args.force_offline,
        no_reload=args.no_reload,
        label="sync-h2",
        state_path=state_path,
        state_data=state,
        modified_decks=modified_decks or None,
    )
    return {
        "topicId": topic_id,
        "relPath": rel_path,
        "changed": True,
        "addedCount": len(new_sections),
        "addedH2s": [{"id": s["id"], "h2": s["h2"]} for s in subskills[-len(new_sections):]],
        "subskillCount": len(subskills),
        "stage": state["stage"],
        "graduated": bool(state.get("graduated")),
        "reactivatedWeave": bool(modified_decks),
        "pointUpdate": point_update,
        "commit": commit,
    }


def cmd_prune_stubs(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
    deck_path, deck = load_deck(vault)
    removed: List[Dict[str, Any]] = []
    kept: List[Dict[str, Any]] = []
    for pt in deck.get("points") or []:
        is_chunk = (pt.get("pointType") or "chunk-entry") == "chunk-entry"
        src = point_source_path(pt)
        is_stub = False
        if is_chunk and src:
            md_path = safe_resolve_under(vault, src)
            if md_path.is_file():
                try:
                    fm = parse_frontmatter(md_path.read_text(encoding="utf-8"))
                except OSError:
                    fm = {}
                if fm.get("状态") == "雏形":
                    is_stub = True
        if is_stub:
            removed.append({"pointId": str(pt.get("id")), "path": src})
        else:
            kept.append(pt)
    deck["points"] = kept
    if args.dry_run or removed:
        commit = commit_changes(
            vault,
            dry_run=args.dry_run,
            force_offline=args.force_offline,
            no_reload=args.no_reload,
            label="prune-stubs",
            state_path=None,
            state_data=None,
            modified_decks={deck_path: deck},
        )
    else:
        commit = {"dryRun": False, "changed": False, "reloaded": False}
    return {
        "deck": deck_path.name,
        "removedCount": len(removed),
        "removed": removed,
        "remainingCount": len(kept),
        "commit": commit,
    }


def cmd_set_priority(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, abs_path = resolve_topic_selector(args.topic, vault)
    fm = parse_frontmatter(abs_path.read_text(encoding="utf-8"))

    deck_path, deck = load_deck(vault)
    matches = find_points_by_path(deck, rel_path)
    if not matches:
        raise ValueError(f"No chunk-entry point found in `{DECK_FILENAME}` for `{rel_path}`.")
    if len(matches) > 1:
        raise ValueError(
            f"Duplicate points in `{DECK_FILENAME}` for `{rel_path}`: run `socratic_ir.py dedupe` first."
        )
    _, point = matches[0]

    if args.auto:
        new_priority = derive_business_priority(vault, fm)
    else:
        new_priority = args.priority
    if not 1 <= new_priority <= 10:
        raise ValueError("--priority must be between 1 and 10")

    schedule = point.setdefault("schedule", {})
    old_priority = schedule.get("priorityScore")
    old_manual = schedule.get("manualPriority")
    schedule["priorityScore"] = new_priority
    schedule["manualPriority"] = new_priority
    point.setdefault("metadata", {}).pop("pendingFolderAdmission", None)
    timestamps = point.setdefault("timestamps", {})
    now = utc_now_iso()
    timestamps["updatedAt"] = now
    timestamps["lastInteractionAt"] = now

    commit = commit_changes(
        vault,
        dry_run=args.dry_run,
        force_offline=args.force_offline,
        no_reload=args.no_reload,
        label="set-priority",
        state_path=None,
        state_data=None,
        modified_decks={deck_path: deck},
    )
    return {
        "topicId": topic_id,
        "relPath": rel_path,
        "auto": bool(args.auto),
        "priorityBefore": old_priority,
        "manualPriorityBefore": old_manual,
        "priorityAfter": new_priority,
        "pointId": point.get("id"),
        "commit": commit,
    }


def point_is_better(
    cand: Dict[str, Any], cand_idx: int, best: Dict[str, Any], best_idx: int
) -> bool:
    """Keeper preference: reviewCount > manualPriority > earliest createdAt > first index."""

    def reviews(p: Dict[str, Any]) -> int:
        return int((p.get("stats") or {}).get("reviewCount") or 0)

    def priority(p: Dict[str, Any]) -> int:
        return int((p.get("schedule") or {}).get("manualPriority") or 0)

    def created(p: Dict[str, Any]) -> str:
        return str((p.get("timestamps") or {}).get("createdAt") or "")

    rc, rb = reviews(cand), reviews(best)
    if rc != rb:
        return rc > rb
    pc, pb = priority(cand), priority(best)
    if pc != pb:
        return pc > pb
    cc, cb = created(cand), created(best)
    if cc != cb:
        return cc < cb
    return cand_idx < best_idx


def cmd_dedupe(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
    deck_path, deck = load_deck(vault)
    groups: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
    for i, pt in enumerate(deck.get("points") or []):
        if (pt.get("pointType") or "chunk-entry") != "chunk-entry":
            continue
        src = point_source_path(pt)
        if src:
            groups.setdefault(src, []).append((i, pt))

    report: List[Dict[str, Any]] = []
    remove_indices: set = set()
    for src, entries in sorted(groups.items()):
        if len(entries) < 2:
            continue
        keeper_idx, keeper = entries[0]
        for cand_idx, cand in entries[1:]:
            if point_is_better(cand, cand_idx, keeper, keeper_idx):
                keeper, keeper_idx = cand, cand_idx
        removed_ids = [str(pt.get("id")) for idx, pt in entries if idx != keeper_idx]
        remove_indices.update(idx for idx, _ in entries if idx != keeper_idx)
        report.append(
            {
                "path": src,
                "count": len(entries),
                "keeperId": keeper.get("id"),
                "keeperIndex": keeper_idx,
                "removedIds": removed_ids,
            }
        )

    kept = [pt for i, pt in enumerate(deck.get("points") or []) if i not in remove_indices]
    deck["points"] = kept
    if args.dry_run or remove_indices:
        commit = commit_changes(
            vault,
            dry_run=args.dry_run,
            force_offline=args.force_offline,
            no_reload=args.no_reload,
            label="dedupe",
            state_path=None,
            state_data=None,
            modified_decks={deck_path: deck},
        )
    else:
        commit = {"dryRun": False, "changed": False, "reloaded": False}
    return {"deck": deck_path.name, "groups": report, "removedCount": len(remove_indices), "commit": commit}


def canonical_point_in_group(entries: List[Tuple[int, Dict[str, Any]]]) -> Dict[str, Any]:
    """Same deterministic keeper rule as `dedupe`."""
    keeper_idx, keeper = entries[0]
    for cand_idx, cand in entries[1:]:
        if point_is_better(cand, cand_idx, keeper, keeper_idx):
            keeper, keeper_idx = cand, cand_idx
    return keeper


def load_socratic_state(vault: Path, topic_id: str) -> Optional[Dict[str, Any]]:
    state_path = safe_resolve_under(vault, f"{STATE_DIR_REL}/{topic_id}.json")
    if not state_path.is_file():
        return None
    try:
        return ensure_state_v3_fields(load_json(state_path))
    except (json.JSONDecodeError, OSError):
        return None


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


def cmd_export_priorities(vault: Path, args: argparse.Namespace) -> Dict[str, Any]:
    """Read-only v2 export of 05_Study topic priorities for the MN/Anki side."""
    deck_path, deck = load_deck(vault)
    path_groups: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
    for i, pt in enumerate(deck.get("points") or []):
        if (pt.get("pointType") or "chunk-entry") != "chunk-entry":
            continue
        src = point_source_path(pt)
        if src.startswith(f"{STUDY_REL}/"):
            path_groups.setdefault(src, []).append((i, pt))

    topics: Dict[str, Dict[str, Any]] = {}
    for rel_path, entries in path_groups.items():
        topic_id = Path(rel_path).stem
        topics[topic_id] = {"point": canonical_point_in_group(entries), "relPath": rel_path}

    # Graduated topics stay exportable even though their Weave points are
    # parked at 2099: their L4+ H2 new cards must keep front-row Anki rights.
    state_dir = vault / STATE_DIR_REL
    if state_dir.is_dir():
        for state_file in sorted(state_dir.glob("*.json")):
            try:
                state = ensure_state_v3_fields(load_json(state_file))
            except (json.JSONDecodeError, OSError):
                continue
            if not state.get("graduated"):
                continue
            topic_id = str(state.get("topicId") or state_file.stem)
            if topic_id in topics:
                continue
            topics[topic_id] = {
                "point": None,
                "state": state,
                "relPath": state.get("relPath") or f"{STUDY_REL}/{topic_id}.md",
            }

    active_topics: List[Dict[str, Any]] = []
    dormant_ids: List[str] = []
    for topic_id in sorted(topics):
        entry = topics[topic_id]
        point = entry.get("point")
        rel_path = entry.get("relPath") or (point_source_path(point) if point else f"{STUDY_REL}/{topic_id}.md")
        state = entry.get("state") or load_socratic_state(vault, topic_id)

        fm: Dict[str, Any] = {}
        md_text: Optional[str] = None
        h1: Optional[str] = None
        mn_roots: List[str] = []
        note_path = safe_resolve_under(vault, rel_path)
        if note_path.is_file():
            md_text = note_path.read_text(encoding="utf-8")
            fm = parse_frontmatter(md_text)
            h1 = parse_h1_title(md_text) or topic_id
            raw_roots = fm.get("mn_roots") or []
            if isinstance(raw_roots, str):
                raw_roots = [raw_roots]
            for root in raw_roots:
                value = str(root).strip().upper()
                if value and value not in mn_roots:
                    mn_roots.append(value)
        else:
            h1 = (state or {}).get("title") or topic_id

        # `雏形` stub cards never enter the export (neither active nor dormant).
        if fm.get("状态") == "雏形":
            continue

        schedule = (point or {}).get("schedule") or {}
        status = str(schedule.get("status") or "")
        next_review = schedule.get("nextReviewAt")
        dormant = iso_year(next_review) >= DORMANT_YEAR
        suspended = status == "suspended"
        terminal = status in TERMINAL_WEAVE_STATUSES
        graduated = bool((state or {}).get("graduated"))
        if (dormant or terminal or suspended) and not graduated:
            dormant_ids.append(topic_id)
            continue

        business_priority = schedule.get("priorityScore")
        if business_priority is None:
            business_priority = schedule.get("manualPriority")
        if business_priority is None:
            business_priority = derive_business_priority(vault, fm)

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
                    unreleased_h2s.append(
                        {
                            "id": sec["id"],
                            "h2": sec["h2"],
                            "level": 0,
                            "noteIds": list(sec.get("noteIds", [])),
                        }
                    )
        else:
            for sec in sections:
                unreleased_h2s.append(
                    {
                        "id": sec["id"],
                        "h2": sec["h2"],
                        "level": 0,
                        "noteIds": list(sec.get("noteIds", [])),
                    }
                )

        active_topics.append(
            {
                "topicId": topic_id,
                "relPath": rel_path,
                "title": h1,
                "status": fm.get("状态"),
                "priorityScore": schedule.get("priorityScore"),
                "businessPriority": business_priority,
                "nextReviewAt": next_review,
                "intervalDays": schedule.get("intervalDays"),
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
            }
        )

    active_topics.sort(key=export_sort_key)
    dormant_ids = sorted(set(dormant_ids))
    return {
        "schemaVersion": 2,
        "releaseMinLevel": ANKI_RELEASE_MIN_LEVEL,
        "generatedAt": utc_now_iso(),
        "sourceDeck": deck_path.name,
        "activeTopics": active_topics,
        "dormantTopicIds": dormant_ids,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--vault", default=str(DEFAULT_VAULT), help="Obsidian vault root path.")
    common.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    write_common = argparse.ArgumentParser(add_help=False)
    write_common.add_argument("--vault", default=str(DEFAULT_VAULT), help="Obsidian vault root path.")
    write_common.add_argument("--json", action="store_true", help="Print machine-readable JSON (always on for this command).")
    write_common.add_argument("--dry-run", action="store_true")
    write_common.add_argument("--no-reload", action="store_true")
    write_common.add_argument("--force-offline", action="store_true")

    p = argparse.ArgumentParser(
        description="Socratic tutoring state + Weave scheduling manager for 05_Study topics (v3)."
    )
    sub = p.add_subparsers(dest="command", required=True)

    p_due = sub.add_parser("due", parents=[common], help="List due 05_Study points.")
    p_due.add_argument("--include-dormant", action="store_true")
    p_due.add_argument("--as-of", help="Local date key YYYY-MM-DD (default: today).")
    p_due.add_argument("--limit", type=int, help="Cap the number of results.")

    p_queue = sub.add_parser(
        "queue",
        parents=[common],
        help="Read-only unified rolling queue (默认专题.irdeck + 阅读指引精读.irdeck, dendrite every 3rd).",
    )
    p_queue.add_argument("--today", help="Local date key YYYY-MM-DD (default: today).")
    p_queue.add_argument("--deck", choices=("all", "study", "guide"), default="all", help="Filter source deck (default: all).")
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
    p_init.add_argument("--sync-weave", action="store_true", help="Also apply the initial schedule to the Weave point.")

    p_triage = sub.add_parser("triage", parents=[write_common], help="Mark topic triaged, defer/undefer H2s, sync Weave title.")
    p_triage.add_argument("--topic", required=True)
    p_triage.add_argument("--defer", action="append", help="Comma-separated subskill IDs or exact H2 headings to defer.")
    p_triage.add_argument("--undefer", action="append", help="Comma-separated subskill IDs or exact H2 headings to undefer.")

    p_record = sub.add_parser("record", parents=[write_common], help="Record a session and reschedule the Weave point.")
    p_record.add_argument("--topic", required=True)
    p_record.add_argument("--state-file", "--input", dest="state_file",
                          help="Full state JSON or partial session update JSON.")
    p_record.add_argument("--skipped", action="store_true",
                          help="Skip this session without changing H2 levels (+2d).")
    p_record.add_argument("--triaged", action="store_true", help="Mark topic triaged=true.")
    p_record.add_argument("--defer", action="append", help="Comma-separated subskill IDs or exact H2 headings to defer.")
    p_record.add_argument("--undefer", action="append", help="Comma-separated subskill IDs or exact H2 headings to undefer.")
    p_record.add_argument("--focus", help="Focus subskill ID or exact H2 heading for S2 interval ladder.")
    p_record.add_argument("--today", help="Local date key YYYY-MM-DD (default: today).")
    p_record.add_argument("--force-same-day", action="store_true",
                          help="Bypass L0->L1 first-read cap and cross-day L4 guard.")
    p_record.add_argument("--schedule-date", help="Override next review date (YYYY-MM-DD).")
    p_record.add_argument("--interval-days", type=int)
    p_record.add_argument("--priority", type=int, help="Explicit business priority 1..10 (otherwise preserved/derived).")
    p_record.add_argument("--require-s3", action="store_true",
                          help="Keep the one-shot S3 stress stage even for a graduated topic.")
    p_record.add_argument("--pick-first", action="store_true", help="Use the first point when duplicates exist.")

    p_batch = sub.add_parser("record-batch", parents=[write_common],
                             help="Batch-record multiple topics (all-or-nothing preflight + single backup & reload).")
    p_batch.add_argument("--input", required=True, help="JSON file containing {\"entries\": [...]}.")
    p_batch.add_argument("--today", help="Local date key YYYY-MM-DD (default: today).")
    p_batch.add_argument("--force-same-day", action="store_true",
                         help="Bypass L0->L1 first-read cap and cross-day L4 guard.")

    p_graduate = sub.add_parser("graduate", parents=[write_common],
                                help="Park a topic at 2099 graduation (stage S4, 常青已毕业).")
    p_graduate.add_argument("--topic", required=True)

    p_sync = sub.add_parser("sync-h2", parents=[write_common],
                            help="Append newly added Markdown H2s as L0 make-up subskills.")
    p_sync.add_argument("--topic", required=True)

    p_prune = sub.add_parser("prune-stubs", parents=[write_common],
                             help="Remove 状态: 雏形 chunk-entry points and rebuild the index.")

    p_setp = sub.add_parser("set-priority", parents=[write_common],
                            help="Repair the business priority of one topic.")
    p_setp.add_argument("--topic", required=True)
    prio_group = p_setp.add_mutually_exclusive_group(required=True)
    prio_group.add_argument("--priority", type=int, help="Explicit business priority 1..10.")
    prio_group.add_argument("--auto", action="store_true",
                            help="Reset to derive_business_priority().")

    p_ded = sub.add_parser("dedupe", parents=[write_common], help="Remove duplicate chunk-entry points.")

    p_split = sub.add_parser(
        "migrate-split",
        parents=[write_common],
        help="Migrate Socratic state and Weave points according to a split manifest.",
    )
    p_split.add_argument("--manifest", required=True, help="Path to split-manifest.json.")
    p_split.add_argument("--today", help="Local date key YYYY-MM-DD (default: today).")

    p_exp = sub.add_parser(
        "export-priorities",
        parents=[common],
        help="Read-only v2 export of 05_Study topic priorities for MN/Anki consumers.",
    )
    p_exp.add_argument("--output", help="Optional caller-specified JSON output path.")
    return p


def format_due_markdown(rep: Dict[str, Any]) -> str:
    lines = [
        f"# Socratic IR due list (as of {rep['asOf']})",
        f"- 默认专题.irdeck active 05_Study points: `{rep['count']}`",
    ]
    for it in rep["items"]:
        mark = "DUE" if it["isDue"] else "queued"
        prio = it["priorityScore"] if it["priorityScore"] is not None else "-"
        soc = it["socraticState"]
        if soc.get("initialized"):
            soc_txt = f"L{soc.get('overallLevel')}/{soc.get('stage')}"
        else:
            soc_txt = "uninitialized"
        dup = " [DUP]" if it["duplicate"] else ""
        lines.append(
            f"- [{mark}][P{prio}] `{it['topicId']}` {it['title'] or ''} — {it['path']}"
            f" (next={it['nextReviewAt']}, 状态={it['frontmatterStatus']}, Socratic={soc_txt}){dup}"
        )
    if rep["duplicates"]:
        lines.append("- **Duplicate source.path groups (fix with `socratic_ir.py dedupe`)**:")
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
            slot_lbl = "[主线]" if it["slot"] == "main" else (
                "[树突·顺延]" if it.get("dendriteFallback") else "[树突]"
            )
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
    wv = rep["weave"]
    if wv.get("present"):
        sch = wv.get("schedule") or {}
        lines.append(
            f"- Weave 点: `{wv.get('pointId')}` (matches={wv.get('matchCount')}) "
            f"status={sch.get('status')} P{sch.get('priorityScore')} "
            f"interval={sch.get('intervalDays')}d next={sch.get('nextReviewAt')}"
        )
    else:
        lines.append("- Weave 点: 未在 `默认专题.irdeck` 中发现")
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
    try:
        if args.command == "due":
            rep = cmd_due(vault, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else format_due_markdown(rep))
            return 0
        if args.command == "queue":
            rep = cmd_queue(vault, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else format_queue_markdown(rep))
            return 0
        if args.command == "pick":
            rep = cmd_pick(vault, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else format_pick_markdown(rep))
            return 0
        if args.command == "status":
            rep = cmd_status(vault, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else format_status_markdown(rep))
            return 0
        if args.command == "init":
            rep = cmd_init(vault, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "triage":
            rep = cmd_triage(vault, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "record":
            rep = cmd_record(vault, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "record-batch":
            rep = cmd_record_batch(vault, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "graduate":
            rep = cmd_graduate(vault, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "sync-h2":
            rep = cmd_sync_h2(vault, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "prune-stubs":
            rep = cmd_prune_stubs(vault, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "set-priority":
            rep = cmd_set_priority(vault, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "dedupe":
            rep = cmd_dedupe(vault, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "migrate-split":
            rep = cmd_migrate_split(vault, args)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0
        if args.command == "export-priorities":
            rep = cmd_export_priorities(vault, args)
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
