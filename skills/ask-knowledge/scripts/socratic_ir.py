#!/usr/bin/env python3
"""Topic-level Socratic learning state backed by ``orca-ir-queue``.

The script keeps only the minimum state needed to resume the original
``socratic-tutor`` flow: a stage, start/mastery/graduation timestamps, and one
plain-text ``save state`` block.  Queue scheduling stays in ``orca-ir-queue``;
normal progress uses ``update`` and explicit skips use ``reschedule``.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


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
OPEN_QUESTIONS_HEADING = "开放问题"

DEFAULT_CLI_TIMEOUT = 30.0
SCHEMA_VERSION = 4
STATE_SCHEMA_VERSION = 4
EXPORT_SCHEMA_VERSION = 2
ANKI_RELEASE_MIN_LEVEL = 1

STATE_V4_KEYS = (
    "schemaVersion",
    "topicId",
    "relPath",
    "title",
    "stage",
    "startedAt",
    "masteredAt",
    "graduated",
    "graduatedAt",
    "savedState",
    "updatedAt",
)
VALID_STAGES = {"S2", "S3", "S4"}
TERMINAL_QUEUE_STATUSES = {"done", "archived", "completed", "removed"}

TITLE_PENDING = "[待开练]"
TITLE_IN_PROGRESS = "[S2 · 进行中]"
TITLE_S3 = "[S3 · 待压测]"
TITLE_GRADUATED = "[常青已毕业]"

MARGINNOTE_NOTE_URL_RE = re.compile(
    r"marginnote4app://note/([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-"
    r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})"
)
FOOTNOTE_DEF_RE = re.compile(r"^\[\^([^\]]+)\]:\s*(.*)$")
INLINE_FOOTNOTE_RE = re.compile(r"\[\^([^\]]+)\](?!:)")


class OrcaIrQueueError(RuntimeError):
    """Structured error raised while invoking the queue CLI."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# Contained paths and atomic I/O
# ---------------------------------------------------------------------------


def safe_resolve_under(root: Path, rel_path: str | Path) -> Path:
    """Resolve a relative path strictly under ``root``.

    All lexical traversal and every filesystem-resolution failure (including
    Python 3.9's ``RuntimeError`` for symlink loops) fail closed as ValueError.
    """
    raw = str(rel_path if rel_path is not None else "")
    if not raw or not raw.strip() or "\x00" in raw:
        raise ValueError(f"Invalid relative path: `{rel_path!r}`")
    normalized = raw.replace("\\", "/")
    if normalized.startswith("/") or Path(raw).is_absolute() or re.match(r"^[A-Za-z]:", normalized):
        raise ValueError(f"Absolute path not allowed under `{root}`: `{rel_path}`")
    parts = [part for part in normalized.split("/") if part]
    if not parts or any(part == ".." for part in parts):
        raise ValueError(f"Path traversal (`..`) not allowed under `{root}`: `{rel_path}`")
    try:
        root_resolved = root.expanduser().resolve(strict=False)
        current = root_resolved
        seen_symlinks: set = set()
        for component in parts:
            current = current / component
            for _ in range(64):
                try:
                    info = os.lstat(current)
                except FileNotFoundError:
                    break
                if not stat.S_ISLNK(info.st_mode):
                    break
                identity = (info.st_dev, info.st_ino)
                if identity in seen_symlinks:
                    raise ValueError(f"Symlink loop detected under `{root}` at `{rel_path}`")
                seen_symlinks.add(identity)
                target = os.readlink(current)
                current = Path(target) if Path(target).is_absolute() else current.parent / target
            else:
                raise ValueError(f"Symlink loop detected under `{root}` at `{rel_path}`")
        resolved = (root_resolved / normalized).resolve(strict=False)
        resolved.relative_to(root_resolved)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(
            f"Resolved path `{rel_path}` escapes or cannot be resolved under `{root}`: {exc}"
        ) from exc
    return resolved


def resolve_external_path(raw: str | Path) -> Path:
    """Resolve a caller-owned path without applying a vault containment root."""
    text = str(raw if raw is not None else "").strip()
    if not text or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError(f"Invalid path: `{raw!r}`")
    try:
        return Path(text).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"Cannot resolve path `{raw!r}`: {exc}") from exc


def normalize_rel_path(path_str: str, base_root: Path) -> str:
    """Return a POSIX relative path; reject every absolute path outside root."""
    raw = str(path_str if path_str is not None else "")
    if not raw or not raw.strip() or "\x00" in raw:
        raise ValueError(f"Invalid path: `{path_str!r}`")
    candidate = Path(raw).expanduser()
    if candidate.is_absolute():
        expanded = candidate
    else:
        if raw.replace("\\", "/").startswith("/") or re.match(r"^[A-Za-z]:", raw):
            raise ValueError(f"Absolute path not allowed: `{path_str}`")
        try:
            base_resolved = base_root.expanduser().resolve(strict=False)
        except (OSError, RuntimeError) as exc:
            raise ValueError(f"Failed to resolve base root `{base_root}`: {exc}") from exc
        resolved = safe_resolve_under(base_resolved, raw)
        return resolved.relative_to(base_resolved).as_posix()
    anchor = Path(expanded.anchor or os.sep)
    relative = "/".join(expanded.parts[1:])
    resolved = safe_resolve_under(anchor, relative)
    try:
        base_resolved = base_root.expanduser().resolve(strict=False)
        return resolved.relative_to(base_resolved).as_posix()
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"Path `{path_str}` escapes base root `{base_root}`") from exc


def iter_safe_files(root: Path, rel_dir: str, suffix: str = "") -> List[str]:
    """List regular files without following directory-entry symlinks."""
    directory = safe_resolve_under(root, rel_dir)
    if not directory.is_dir():
        return []
    names: List[str] = []
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if suffix and not entry.name.endswith(suffix):
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                safe_file = safe_resolve_under(root, f"{rel_dir}/{entry.name}")
                if safe_file.parent == directory:
                    names.append(f"{rel_dir}/{entry.name}")
    except OSError as exc:
        raise ValueError(f"Cannot scan `{rel_dir}` under `{root}`: {exc}") from exc
    return sorted(names)


def resolve_state_dir(override: Optional[str] = None) -> Path:
    if override and str(override).strip():
        return resolve_external_path(str(override).strip())
    from_env = os.environ.get("ORCA_IR_QUEUE_STATE_DIR")
    if from_env and from_env.strip():
        return resolve_external_path(from_env.strip())
    return resolve_external_path(str(Path.home() / DEFAULT_STATE_DIR_REL))


def resolve_socratic_state_dir(state_dir: Path) -> Path:
    return safe_resolve_under(state_dir, SOCRATIC_STATE_SUBDIR)


def _valid_topic_id(topic_id: Any) -> str:
    raw = str(topic_id if topic_id is not None else "")
    value = raw.strip()
    if (
        not value
        or value != raw
        or value in (".", "..")
        or any(ch in value for ch in ("/", "\\", "\x00"))
        or any(ord(ch) < 32 or ord(ch) == 127 or (ch.isspace() and ch != " ") for ch in value)
    ):
        raise ValueError(f"Invalid topic id for state path: `{topic_id!r}`")
    return value


def socratic_state_path(state_dir: Path, topic_id: str) -> Path:
    topic = _valid_topic_id(topic_id)
    return safe_resolve_under(state_dir, f"{SOCRATIC_STATE_SUBDIR}/{topic}.json")


def atomic_write_json(path: Path, data: Any) -> None:
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = Path.cwd() / target
    parent = target.parent.resolve(strict=False)
    parent.mkdir(parents=True, exist_ok=True)
    tmp_name = f".{target.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
    temporary = safe_resolve_under(parent, tmp_name)
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, safe_resolve_under(parent, target.name))
    except Exception:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass
        raise


def load_json(path: Path) -> Dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read JSON `{path}`: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"JSON `{path}` must contain an object")
    return value


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def today_date_key() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def parse_date_key(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Invalid date `{value!r}`; expected YYYY-MM-DD")
    key = value.strip()
    try:
        parsed = datetime.strptime(key, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"Invalid date `{value}`; expected YYYY-MM-DD") from exc
    if parsed.strftime("%Y-%m-%d") != key:
        raise ValueError(f"Invalid date `{value}`; expected YYYY-MM-DD")
    return key


def date_key_add_days(date_key: str, days: int) -> str:
    parsed = datetime.strptime(parse_date_key(date_key), "%Y-%m-%d")
    return (parsed + timedelta(days=int(days))).strftime("%Y-%m-%d")


def date_key_to_iso(date_key: str) -> str:
    parsed = datetime.strptime(parse_date_key(date_key), "%Y-%m-%d")
    return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def normalize_utc_iso(value: Any) -> Optional[str]:
    if value is None or not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return date_key_to_iso(text)
        except ValueError:
            return None
    normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _strict_utc_timestamp(value: Any, field: str, *, nullable: bool) -> Optional[str]:
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"`{field}` must be a UTC ISO timestamp" + (" or null" if nullable else ""))
    text = value.strip()
    normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(f"`{field}` is not a valid ISO timestamp: {value!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError(f"`{field}` must use UTC: {value!r}")
    return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def iso_to_local_date_key(iso_value: Any) -> Optional[str]:
    if not isinstance(iso_value, str) or not iso_value.strip():
        return None
    text = iso_value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return parse_date_key(text)
        except ValueError:
            return None
    normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone().strftime("%Y-%m-%d")


def is_review_due_on_date(next_review: Optional[str], today_key: str) -> bool:
    local_date = iso_to_local_date_key(next_review)
    return local_date is not None and local_date <= parse_date_key(today_key)


# ---------------------------------------------------------------------------
# Markdown and business priority
# ---------------------------------------------------------------------------


def parse_frontmatter(text: str) -> Dict[str, Any]:
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?", text, re.DOTALL)
    if not match:
        return {}
    result: Dict[str, Any] = {}
    current_key: Optional[str] = None
    for line in match.group(1).splitlines():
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
            current_key = key.strip()
            result[current_key] = value.strip().strip("'\"").strip()
    return result


def parse_h1_title(text: str) -> Optional[str]:
    for line in text.splitlines():
        match = re.match(r"^#\s+(.+?)\s*$", line)
        if match:
            return match.group(1)
    return None


def parse_h2_claims(text: str) -> List[str]:
    claims: List[str] = []
    in_fence = False
    open_questions = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = re.match(r"^##\s+(.+?)\s*$", line)
        if not match:
            continue
        if match.group(1) == OPEN_QUESTIONS_HEADING:
            open_questions = True
            continue
        if open_questions:
            continue
        claims.append(match.group(1))
    return claims


def parse_h2_sections_with_notes(text: str) -> List[Dict[str, Any]]:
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
        match = FOOTNOTE_DEF_RE.match(line)
        if match:
            current_def = match.group(1).strip()
            labels = footnote_notes.setdefault(current_def, [])
            for url in MARGINNOTE_NOTE_URL_RE.finditer(match.group(2) or ""):
                note_id = url.group(1).upper()
                if note_id not in labels:
                    labels.append(note_id)
            continue
        if current_def is not None:
            if stripped and (line.startswith((" ", "\t")) or line.startswith(">")):
                labels = footnote_notes[current_def]
                for url in MARGINNOTE_NOTE_URL_RE.finditer(stripped):
                    note_id = url.group(1).upper()
                    if note_id not in labels:
                        labels.append(note_id)
            elif stripped:
                current_def = None

    sections: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    in_fence = False
    open_questions = False
    for line in lines:
        if line.strip().startswith("```"):
            in_fence = not in_fence
            if current is not None:
                current["body"].append(line)
            continue
        if not in_fence:
            match = re.match(r"^##\s+(.+?)\s*$", line)
            if match:
                heading = match.group(1)
                if heading == OPEN_QUESTIONS_HEADING:
                    current = None
                    open_questions = True
                    continue
                if open_questions:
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
        for line in section.pop("body"):
            if line.strip().startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            for reference in INLINE_FOOTNOTE_RE.finditer(line):
                for note_id in footnote_notes.get(reference.group(1).strip(), []):
                    if note_id not in note_ids:
                        note_ids.append(note_id)
        section["noteIds"] = note_ids
    return sections


def extract_fm_list(frontmatter: Dict[str, Any], key: str) -> List[str]:
    raw = frontmatter.get(key) or []
    values = raw if isinstance(raw, list) else [raw]
    result: List[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
    return result


def extract_fm_tags(frontmatter: Dict[str, Any]) -> List[str]:
    return extract_fm_list(frontmatter, "tags")


def collect_active_project_labels(vault: Path) -> List[str]:
    labels: List[str] = []
    for rel_path in iter_safe_files(vault, PROJECT_REL, ".md"):
        try:
            frontmatter = parse_frontmatter(safe_resolve_under(vault, rel_path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        tags = extract_fm_tags(frontmatter)
        if "doing" not in tags:
            continue
        for tag in tags:
            if tag.startswith("Project/") and tag not in labels:
                labels.append(tag)
        for alias in extract_fm_list(frontmatter, "aliases"):
            value = alias[1:].strip() if alias.startswith("#") else alias
            if value and value not in labels:
                labels.append(value)
    return labels


def derive_business_priority(vault: Path, frontmatter: Dict[str, Any]) -> int:
    tags = extract_fm_tags(frontmatter)
    if "doing" in tags:
        return 8
    if any(tag in collect_active_project_labels(vault) for tag in tags):
        return 8
    if any(tag.startswith("Area/") for tag in tags):
        return 5
    return 3


def numeric_priority(raw: Any, fallback: float) -> Any:
    if isinstance(raw, bool) or raw is None:
        return fallback
    if isinstance(raw, int):
        return raw
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return fallback
    if not math.isfinite(value):
        return fallback
    return int(value) if value.is_integer() else value


def clamp_business_priority(raw: Any, fallback: int) -> int:
    value = numeric_priority(raw, fallback)
    try:
        rounded = int(round(float(value)))
    except (TypeError, ValueError, OverflowError):
        rounded = int(fallback)
    return max(1, min(10, rounded))


def queue_item_tags(frontmatter: Dict[str, Any]) -> List[str]:
    return [tag for tag in extract_fm_tags(frontmatter) if tag.startswith(("Project/", "Area/"))]


# ---------------------------------------------------------------------------
# v4 state, v3 migration, and original-tutor save state
# ---------------------------------------------------------------------------


def _validate_rel_path_text(value: Any, field: str = "relPath") -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError(f"`{field}` must be a non-empty relative path")
    text = value.strip().replace("\\", "/")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise ValueError(f"`{field}` must be relative: {value!r}")
    if any(part == ".." for part in text.split("/")):
        raise ValueError(f"`{field}` must not contain traversal: {value!r}")
    return text


def validate_state_v4(raw: Any) -> Dict[str, Any]:
    """Validate and normalize one persisted v4 state object."""
    if not isinstance(raw, dict):
        raise ValueError("Socratic state must be a JSON object")
    missing = [key for key in STATE_V4_KEYS if key not in raw]
    extra = sorted(set(raw) - set(STATE_V4_KEYS))
    if missing:
        raise ValueError(f"v4 state is missing required field(s): {', '.join(missing)}")
    if extra:
        raise ValueError(f"v4 state contains legacy or unknown field(s): {', '.join(extra)}")
    version = raw.get("schemaVersion")
    if isinstance(version, bool) or not isinstance(version, int) or version != 4:
        raise ValueError(f"Unsupported state schemaVersion: {version!r}")
    topic_id = _valid_topic_id(raw.get("topicId"))
    rel_path = _validate_rel_path_text(raw.get("relPath"))
    title = raw.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("`title` must be a non-empty string")
    stage = raw.get("stage")
    if stage not in VALID_STAGES:
        raise ValueError(f"`stage` must be one of {sorted(VALID_STAGES)}")
    graduated = raw.get("graduated")
    if not isinstance(graduated, bool):
        raise ValueError("`graduated` must be a boolean")
    if graduated != (stage == "S4"):
        raise ValueError("`stage` S4 and `graduated` must agree")
    started_at = _strict_utc_timestamp(raw.get("startedAt"), "startedAt", nullable=True)
    mastered_at = _strict_utc_timestamp(raw.get("masteredAt"), "masteredAt", nullable=True)
    graduated_at = _strict_utc_timestamp(raw.get("graduatedAt"), "graduatedAt", nullable=True)
    if graduated_at is not None and not graduated:
        raise ValueError("non-graduated state cannot have graduatedAt")
    saved_state = raw.get("savedState")
    if saved_state is not None:
        if not isinstance(saved_state, str) or not saved_state.strip():
            raise ValueError("`savedState` must be non-empty plain text or null")
    updated_at = _strict_utc_timestamp(raw.get("updatedAt"), "updatedAt", nullable=False)
    return {
        "schemaVersion": 4,
        "topicId": topic_id,
        "relPath": rel_path,
        "title": title.strip(),
        "stage": stage,
        "startedAt": started_at,
        "masteredAt": mastered_at,
        "graduated": graduated,
        "graduatedAt": graduated_at,
        "savedState": saved_state,
        "updatedAt": updated_at,
    }


def _legacy_level(raw: Any) -> int:
    value = raw.get("level") if isinstance(raw, dict) else 0
    if isinstance(value, bool):
        return 0
    try:
        return max(0, min(5, int(value)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _legacy_notes(raw: Any) -> List[str]:
    if isinstance(raw, str):
        values = [raw]
    elif isinstance(raw, list):
        values = raw
    else:
        values = []
    result: List[str] = []
    for value in values:
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            text = str(value).strip()
            if text and text not in result:
                result.append(text)
    return result


def build_saved_state(raw: Dict[str, Any]) -> str:
    """Render v3 subskills as a compact block accepted by ``resume from:``."""
    title = str(raw.get("title") or raw.get("topicId") or "Untitled").strip()
    topic_id = str(raw.get("topicId") or "").strip()
    subskills = raw.get("subskills") if isinstance(raw.get("subskills"), list) else []
    lines = ["resume from:", f"Topic: {title}", f"Topic ID: {topic_id}", "Skill map:"]
    if not subskills:
        lines.append("- (none recorded)")
    for index, subskill in enumerate(subskills, start=1):
        if not isinstance(subskill, dict):
            continue
        sid = str(subskill.get("id") or f"SS{index}").strip()
        heading = str(subskill.get("h2") or sid).strip()
        level = _legacy_level(subskill)
        deferred = bool(subskill.get("deferred", False))
        lines.append(
            f"- {sid} | {heading} | L{level} | covered: {heading} | deferred: {str(deferred).lower()}"
        )
        misconceptions = _legacy_notes(subskill.get("misconceptions"))
        next_probe = subskill.get("nextProbe")
        probe_text = str(next_probe).strip() if isinstance(next_probe, str) else ""
        lines.append("  misconceptions: " + ("; ".join(misconceptions) if misconceptions else "(none recorded)"))
        lines.append("  next probe: " + (probe_text or "(not recorded)"))
    return "\n".join(lines) + "\n"


def convert_state_to_v4(raw: Any) -> Dict[str, Any]:
    """Convert a v1-v3 state into the minimal v4 shape in memory."""
    if not isinstance(raw, dict):
        raise ValueError("Legacy Socratic state must be a JSON object")
    version = raw.get("schemaVersion")
    if isinstance(version, bool) or not isinstance(version, int):
        raise ValueError("Legacy state requires an integer schemaVersion")
    if version == 4:
        return validate_state_v4(raw)
    if version not in (1, 2, 3):
        raise ValueError(f"Unsupported state schemaVersion: {version!r}")
    topic_id = _valid_topic_id(raw.get("topicId"))
    rel_path = _validate_rel_path_text(raw.get("relPath"))
    title = raw.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Legacy state `title` must be a non-empty string")
    graduated_raw = raw.get("graduated", False)
    if not isinstance(graduated_raw, bool):
        raise ValueError("Legacy state `graduated` must be a boolean")
    subskills_raw = raw.get("subskills", [])
    if not isinstance(subskills_raw, list):
        raise ValueError("Legacy state `subskills` must be a list")
    subskills = [item for item in subskills_raw if isinstance(item, dict)]

    levels = [_legacy_level(subskill) for subskill in subskills]
    old_stage = str(raw.get("stage") or "").upper()
    start_candidates: List[str] = []
    for key in ("startedAt", "lastSessionAt"):
        normalized = normalize_utc_iso(raw.get(key))
        if normalized is not None:
            start_candidates.append(normalized)
    for subskill in subskills:
        for key in ("readAt", "lastCheckedAt", "lastCheckedDate", "passedAt", "lastSessionAt"):
            normalized = normalize_utc_iso(subskill.get(key))
            if normalized is not None:
                start_candidates.append(normalized)
    if any(level >= 1 for level in levels) or old_stage in ("S3", "S4") or graduated_raw:
        normalized_updated = normalize_utc_iso(raw.get("updatedAt"))
        if normalized_updated is not None:
            start_candidates.append(normalized_updated)
    started_at = min(start_candidates) if start_candidates else None

    all_mastered = bool(levels) and all(level >= 4 for level in levels)
    if graduated_raw:
        stage = "S4"
    elif old_stage in ("S3", "S4") or all_mastered:
        stage = "S3"
    else:
        stage = "S2"

    passed_candidates: List[str] = []
    if stage in ("S3", "S4"):
        for subskill, level in zip(subskills, levels):
            if level < 4:
                continue
            for key in ("passedAt", "lastCheckedAt", "lastCheckedDate"):
                normalized = normalize_utc_iso(subskill.get(key))
                if normalized is not None:
                    passed_candidates.append(normalized)
    mastered_at = max(passed_candidates) if passed_candidates else None

    updated_at = normalize_utc_iso(raw.get("updatedAt"))
    if updated_at is None:
        updated_at = started_at or utc_now_iso()
    graduated_at = None
    if graduated_raw:
        graduated_at = (
            normalize_utc_iso(raw.get("graduatedAt"))
            or normalize_utc_iso(raw.get("updatedAt"))
            or started_at
            or updated_at
        )
    saved_state = raw.get("savedState")
    if not isinstance(saved_state, str) or not saved_state.strip():
        saved_state = build_saved_state(raw)
    return validate_state_v4(
        {
            "schemaVersion": 4,
            "topicId": topic_id,
            "relPath": rel_path,
            "title": title,
            "stage": stage,
            "startedAt": started_at,
            "masteredAt": mastered_at,
            "graduated": graduated_raw,
            "graduatedAt": graduated_at,
            "savedState": saved_state,
            "updatedAt": updated_at,
        }
    )


def state_title(state: Dict[str, Any]) -> str:
    title = str(state.get("title") or state.get("topicId") or "").strip()
    if state.get("stage") == "S4" or state.get("graduated"):
        return f"{TITLE_GRADUATED} {title}"
    if state.get("stage") == "S3":
        return f"{TITLE_S3} {title}"
    if state.get("startedAt"):
        return f"{TITLE_IN_PROGRESS} {title}"
    return f"{TITLE_PENDING} {title}"


def _read_state_for_display(state_dir: Path, topic_id: str) -> Optional[Tuple[Dict[str, Any], int]]:
    path = socratic_state_path(state_dir, topic_id)
    if not path.is_file():
        return None
    raw = load_json(path)
    version = raw.get("schemaVersion")
    state = validate_state_v4(raw) if version == 4 else convert_state_to_v4(raw)
    return state, int(version) if isinstance(version, int) and not isinstance(version, bool) else 0


def _read_persisted_v4(state_dir: Path, topic_id: str) -> Optional[Tuple[Path, Dict[str, Any]]]:
    path = socratic_state_path(state_dir, topic_id)
    if not path.is_file():
        return None
    raw = load_json(path)
    if raw.get("schemaVersion") != 4:
        raise ValueError(
            f"State `{path}` uses schema {raw.get('schemaVersion')!r}; run `socratic_ir.py migrate-state` first."
        )
    return path, validate_state_v4(raw)


# ---------------------------------------------------------------------------
# orca-ir-queue adapter and item helpers
# ---------------------------------------------------------------------------


def resolve_orca_ir_queue_cmd() -> List[str]:
    env_bin = (os.environ.get("ORCA_IR_QUEUE_BIN") or "").strip()
    if env_bin:
        expanded = str(Path(env_bin).expanduser())
        return ["node", expanded] if expanded.lower().endswith(".js") else [expanded]
    home = Path.home()
    local_bin = home / ".local" / "bin" / "orca-ir-queue"
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        return [str(local_bin)]
    found = shutil.which("orca-ir-queue")
    if found:
        return [found]
    fallback = home / "Developer" / "orca-ir-queue" / "dist" / "cli.js"
    if fallback.is_file():
        return ["node", str(fallback)]
    raise OrcaIrQueueError(
        "ORCA_IR_QUEUE_NOT_FOUND",
        "Cannot locate `orca-ir-queue` CLI. Set ORCA_IR_QUEUE_BIN or install it.",
    )


def run_orca_cli(
    args: List[str],
    *,
    state_dir: Path,
    timeout: float = DEFAULT_CLI_TIMEOUT,
) -> Dict[str, Any]:
    cmd = resolve_orca_ir_queue_cmd() + list(args)
    env = dict(os.environ)
    env["ORCA_IR_QUEUE_STATE_DIR"] = str(state_dir)
    try:
        result = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        command = args[0] if args else ""
        raise OrcaIrQueueError(
            "CLI_TIMEOUT",
            f"orca-ir-queue timed out after {timeout}s for command `{command}`.",
        ) from exc
    except OSError as exc:
        raise OrcaIrQueueError("CLI_OS_ERROR", f"Failed to execute orca-ir-queue: {exc}") from exc
    stdout = (result.stdout or "").strip()
    stderr = (result.stderr or "").strip()
    if result.returncode != 0:
        code = f"CLI_EXIT_{result.returncode}"
        message = stderr or stdout or f"exit code {result.returncode}"
        if stderr:
            try:
                parsed_error = json.loads(stderr)
                if isinstance(parsed_error, dict):
                    code = str(parsed_error.get("code") or code)
                    message = str(parsed_error.get("error") or message)
            except json.JSONDecodeError:
                pass
        raise OrcaIrQueueError(code, message)
    if not stdout:
        return {"ok": True}
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise OrcaIrQueueError("CLI_BAD_JSON", f"Invalid JSON returned by orca-ir-queue: {exc}") from exc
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
    if not ops:
        return {"ok": True, "dryRun": dry_run, "results": []}
    with tempfile.TemporaryDirectory(prefix="socratic_ir_batch_") as temporary:
        spec = safe_resolve_under(Path(temporary), "batch-spec.json")
        atomic_write_json(spec, ops)
        args = ["sync-batch", "--spec", str(spec)]
        if dry_run:
            args.append("--dry-run")
        args.append("--json")
        return run_orca_cli(args, state_dir=state_dir, timeout=timeout)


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
    return [item for item in items if isinstance(item, dict)]


def item_source_path(item: Dict[str, Any]) -> str:
    return str(item.get("sourcePath") or "").replace("\\", "/").strip()


def find_study_items_by_path(
    items: Sequence[Dict[str, Any]], rel_path: str
) -> List[Tuple[int, Dict[str, Any]]]:
    return [
        (index, item)
        for index, item in enumerate(items)
        if item.get("sourceKind") == "study" and item_source_path(item) == rel_path
    ]


def _item_preference_key(index: int, item: Dict[str, Any]) -> Tuple[Any, ...]:
    return (
        str(item.get("lastReviewedAt") or ""),
        float(numeric_priority(item.get("priority"), 0.0)),
        _desc_str_key(str(item.get("createdAt") or "")),
        -index,
    )


def canonical_item_in_group(entries: Sequence[Tuple[int, Dict[str, Any]]]) -> Dict[str, Any]:
    return max(entries, key=lambda pair: _item_preference_key(pair[0], pair[1]))[1]


def _strict_days(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 3650:
        raise ValueError("--days must be an integer between 1 and 3650")
    return value


def _single_study_item(
    state_dir: Path, rel_path: str
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    items = list_queue_items(state_dir, source_kind="study", status="all")
    matches = find_study_items_by_path(items, rel_path)
    if not matches:
        raise ValueError(f"No queue item found in orca-ir-queue for `{rel_path}`.")
    if len(matches) > 1:
        raise ValueError(
            f"Duplicate items in orca-ir-queue for `{rel_path}`: run `socratic_ir.py dedupe` first."
        )
    return matches[0][1], items


def commit_state_and_queue(
    state_dir: Path,
    *,
    dry_run: bool,
    ops: List[Dict[str, Any]],
    state_writes: Optional[Dict[Path, Dict[str, Any]]] = None,
    state_delete_topic_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    writes = dict(state_writes or {})
    delete_paths = [socratic_state_path(state_dir, topic) for topic in (state_delete_topic_ids or [])]
    existing_deletes = [path for path in delete_paths if path.is_file()]
    if dry_run:
        if ops:
            run_orca_sync_batch(ops, state_dir=state_dir, dry_run=True)
        return {
            "dryRun": True,
            "changed": bool(ops or writes or existing_deletes),
            "wouldWriteState": bool(writes),
            "wouldWriteStateCount": len(writes),
            "wroteState": False,
            "wroteStateCount": 0,
            "wouldDeleteStateCount": len(existing_deletes),
            "stateDeletedCount": 0,
            "wouldRunOpsCount": len(ops),
            "ranOpsCount": 0,
        }
    if ops:
        run_orca_sync_batch(ops, state_dir=state_dir, dry_run=False)
    for path, data in writes.items():
        atomic_write_json(path, data)
    deleted = 0
    for path in existing_deletes:
        path.unlink()
        deleted += 1
    return {
        "dryRun": False,
        "changed": bool(ops or writes or deleted),
        "wroteState": bool(writes),
        "wroteStateCount": len(writes),
        "stateDeletedCount": deleted,
        "ranOpsCount": len(ops),
    }


# ---------------------------------------------------------------------------
# Unified due queue
# ---------------------------------------------------------------------------


def queue_sort_key(item: Dict[str, Any]) -> Tuple[Any, ...]:
    return (
        -int(item.get("businessPriority") or 0),
        str(item.get("nextReviewAt") or ""),
        str(item.get("itemId") or ""),
    )


def _frontmatter_for_path(vault: Path, rel_path: str) -> Tuple[Path, str, Dict[str, Any], str]:
    safe_path = safe_resolve_under(vault, rel_path)
    if not safe_path.is_file():
        raise ValueError(f"Source file not found: `{rel_path}`")
    text = safe_path.read_text(encoding="utf-8")
    return safe_path, text, parse_frontmatter(text), parse_h1_title(text) or Path(rel_path).stem


def _collect_due(
    vault: Path,
    state_dir: Path,
    today: str,
    deck_filter: str,
) -> Dict[str, Any]:
    if deck_filter not in ("all", "study", "guide"):
        raise ValueError("--deck must be one of: all, study, guide")
    study_raw = (
        list_queue_items(state_dir, source_kind="study", status="all")
        if deck_filter in ("all", "study")
        else []
    )
    guide_raw = (
        list_queue_items(state_dir, source_kind="guide", status="all")
        if deck_filter in ("all", "guide")
        else []
    )
    raw_items = [("study", item) for item in study_raw] + [("guide", item) for item in guide_raw]
    path_counts: Dict[str, int] = {}
    for source_kind, item in raw_items:
        if source_kind != "study":
            continue
        if str(item.get("status") or "").strip().lower() != "active":
            continue
        source_path = item_source_path(item)
        if source_path:
            path_counts[source_path] = path_counts.get(source_path, 0) + 1

    items: List[Dict[str, Any]] = []
    due_s3: List[Dict[str, Any]] = []
    invalid: List[Dict[str, Any]] = []
    excluded = 0

    for listed_kind, queue_item in raw_items:
        source_path = item_source_path(queue_item)
        item_id = str(queue_item.get("id") or "")
        topic_id = (
            Path(source_path).stem
            if source_path.startswith(f"{STUDY_REL}/")
            else str(queue_item.get("topicId") or "") or None
        )
        base_invalid = {
            "sourceKind": listed_kind,
            "itemId": item_id or None,
            "topicId": topic_id,
            "path": source_path,
        }
        status = str(queue_item.get("status") or "").strip().lower()
        if status != "active":
            excluded += 1
            continue
        if not source_path:
            invalid.append({**base_invalid, "error": "missing sourcePath"})
            continue
        if listed_kind == "study" and not source_path.startswith(f"{STUDY_REL}/"):
            excluded += 1
            continue
        normalized_review = normalize_utc_iso(queue_item.get("nextReviewAt"))
        if normalized_review is None:
            invalid.append({**base_invalid, "error": "invalid or missing nextReviewAt"})
            continue
        if not is_review_due_on_date(normalized_review, today):
            continue
        try:
            _, text, frontmatter, h1 = _frontmatter_for_path(vault, source_path)
        except (OSError, UnicodeError, ValueError) as exc:
            invalid.append({**base_invalid, "error": str(exc)})
            continue

        if listed_kind == "study":
            if frontmatter.get("状态") == "雏形":
                excluded += 1
                continue
            try:
                state_info = _read_state_for_display(state_dir, str(topic_id))
            except (OSError, UnicodeError, ValueError) as exc:
                invalid.append({**base_invalid, "error": str(exc)})
                continue
            if state_info is None:
                state = {
                    "stage": "S2",
                    "startedAt": None,
                    "graduated": False,
                    "title": h1,
                }
            else:
                state, _ = state_info
            if state.get("graduated") or state.get("stage") == "S4":
                excluded += 1
                continue
            derived = derive_business_priority(vault, frontmatter)
            business_priority = clamp_business_priority(queue_item.get("priority"), derived)
            priority_score = numeric_priority(queue_item.get("priority"), business_priority)
            record = {
                "kind": "study",
                "sourceKind": "study",
                "deck": SOURCE_DECK_LABEL,
                "itemId": str(topic_id),
                "pointId": item_id,
                "topicId": str(topic_id),
                "path": source_path,
                "title": h1,
                "queueTitle": queue_item.get("title"),
                "status": status,
                "businessPriority": business_priority,
                "priorityScore": priority_score,
                "nextReviewAt": normalized_review,
                "deferCount": int(queue_item.get("deferCount") or 0),
                "stage": state.get("stage") or "S2",
                "started": bool(state.get("startedAt")),
                "startedAt": state.get("startedAt"),
                "graduated": bool(state.get("graduated")),
                "duplicate": path_counts.get(source_path, 0) > 1,
                "guidePointKind": None,
            }
            if record["stage"] == "S3":
                due_s3.append(record)
            else:
                items.append(record)
            continue

        guide_status = str(frontmatter.get("status") or "active").strip().lower()
        if guide_status in ("dormant", "archived"):
            excluded += 1
            continue
        raw_kind = str(queue_item.get("guidePointKind") or "").strip().lower()
        guide_point_kind = (
            raw_kind
            if raw_kind in ("base", "snag")
            else ("snag" if "卡点" in str(queue_item.get("title") or "") else "base")
        )
        derived = 7 if guide_point_kind == "snag" else 5
        business_priority = clamp_business_priority(queue_item.get("priority"), derived)
        priority_score = numeric_priority(queue_item.get("priority"), business_priority)
        raw_block = queue_item.get("blockId")
        block_id = (
            raw_block.strip().lstrip("^")
            if isinstance(raw_block, str) and raw_block.strip()
            else None
        )
        selector_id = block_id or item_id
        items.append(
            {
                "kind": "guide",
                "sourceKind": "guide",
                "deck": SOURCE_DECK_LABEL,
                "itemId": selector_id,
                "pointId": item_id,
                "blockId": block_id,
                "topicId": None,
                "path": source_path,
                "title": str(queue_item.get("title") or block_id or item_id),
                "queueTitle": queue_item.get("title"),
                "status": status,
                "businessPriority": business_priority,
                "priorityScore": priority_score,
                "nextReviewAt": normalized_review,
                "deferCount": int(queue_item.get("deferCount") or 0),
                "stage": None,
                "started": False,
                "startedAt": None,
                "graduated": False,
                "duplicate": False,
                "guidePointKind": guide_point_kind,
                "mode": "guide_snag" if guide_point_kind == "snag" else "guide_base",
            }
        )

    items.sort(key=queue_sort_key)
    due_s3.sort(key=queue_sort_key)
    duplicates = [
        {"path": path, "count": count}
        for path, count in sorted(path_counts.items())
        if count > 1
    ]
    return {
        "items": items,
        "dueS3": due_s3,
        "invalidItems": invalid,
        "excludedCount": excluded,
        "duplicates": duplicates,
    }


def _parse_token_list(raw: Any) -> List[str]:
    if raw is None:
        return []
    result: List[str] = []
    for source in raw if isinstance(raw, (list, tuple)) else [raw]:
        for token in str(source).split(","):
            value = token.strip().lstrip("^").lower()
            if value and value not in result:
                result.append(value)
    return result


def cmd_queue(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    today = parse_date_key(getattr(args, "today", None) or today_date_key())
    deck_filter = str(getattr(args, "deck", None) or "all").strip().lower()
    limit = getattr(args, "limit", None)
    if limit is not None and limit < 1:
        raise ValueError("--limit must be >= 1")
    collected = _collect_due(vault, state_dir, today, deck_filter)
    excluded_tokens = set(_parse_token_list(getattr(args, "exclude", None)))
    items: List[Dict[str, Any]] = []
    explicit_excluded = 0
    for item in collected["items"]:
        keys = {
            str(item.get(key) or "").strip().lstrip("^").lower()
            for key in ("itemId", "topicId", "blockId", "pointId")
        }
        keys.discard("")
        if excluded_tokens and keys & excluded_tokens:
            explicit_excluded += 1
            continue
        items.append(item)
    if limit is not None:
        items = items[:limit]
    excluded_count = collected["excludedCount"] + explicit_excluded
    return {
        "vault": str(vault),
        "stateDir": str(state_dir),
        "sourceDeck": SOURCE_DECK_LABEL,
        "today": today,
        "deckFilter": deck_filter,
        "count": len(items),
        "totalDueCount": len(items),
        "dueStudyCount": sum(1 for item in items if item["kind"] == "study"),
        "dueGuideCount": sum(1 for item in items if item["kind"] == "guide"),
        "dueS3Count": len(collected["dueS3"]),
        "excludedCount": excluded_count,
        "invalidCount": len(collected["invalidItems"]),
        "invalidItems": collected["invalidItems"],
        "duplicates": collected["duplicates"],
        "items": items,
        "dueS3": collected["dueS3"],
    }


def cmd_due(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    today = parse_date_key(getattr(args, "as_of", None) or getattr(args, "today", None) or today_date_key())
    return cmd_queue(vault, state_dir, args=argparse.Namespace(
        today=today,
        deck=getattr(args, "deck", "all"),
        exclude=getattr(args, "exclude", None),
        limit=getattr(args, "limit", None),
    ))


# ---------------------------------------------------------------------------
# Topic lifecycle
# ---------------------------------------------------------------------------


def _new_state(topic_id: str, rel_path: str, title: str, now: str) -> Dict[str, Any]:
    return validate_state_v4(
        {
            "schemaVersion": 4,
            "topicId": topic_id,
            "relPath": rel_path,
            "title": title,
            "stage": "S2",
            "startedAt": None,
            "masteredAt": None,
            "graduated": False,
            "graduatedAt": None,
            "savedState": None,
            "updatedAt": now,
        }
    )


def resolve_topic_selector(selector: str, vault: Path) -> Tuple[str, str, Path]:
    raw = str(selector or "").strip()
    if not raw or "\x00" in raw:
        raise ValueError("Topic selector cannot be empty")
    as_path = Path(raw).expanduser()
    if as_path.is_absolute():
        rel = normalize_rel_path(str(as_path), vault)
    else:
        relative = raw.replace("\\", "/")
        if relative.startswith("./"):
            relative = relative[2:]
        if not relative.startswith(f"{STUDY_REL}/"):
            relative = f"{STUDY_REL}/{relative}"
        if not relative.endswith(".md"):
            relative = f"{relative}.md"
        safe_path = safe_resolve_under(vault, relative)
        rel = normalize_rel_path(str(safe_path), vault)
    if not rel.startswith(f"{STUDY_REL}/"):
        raise ValueError(f"Topic must live under `{STUDY_REL}/`; got `{rel}`")
    safe_path = safe_resolve_under(vault, rel)
    if not safe_path.is_file():
        raise FileNotFoundError(f"Target file not found for `{selector}` at `{safe_path}`")
    return Path(rel).stem, rel, safe_path


def _topic_info(vault: Path, selector: str) -> Tuple[str, str, Path, str, Dict[str, Any], str]:
    topic_id, rel_path, safe_path = resolve_topic_selector(selector, vault)
    text = safe_path.read_text(encoding="utf-8")
    frontmatter = parse_frontmatter(text)
    title = parse_h1_title(text) or topic_id
    return topic_id, rel_path, safe_path, text, frontmatter, title


def cmd_init(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, _ = resolve_topic_selector(args.topic, vault)
    _, _, _, _, frontmatter, title = _topic_info(vault, args.topic)
    path = socratic_state_path(state_dir, topic_id)
    if path.is_file() and not getattr(args, "force", False):
        raise ValueError(f"Socratic state already exists at `{path}`; pass --force to overwrite.")
    now = utc_now_iso()
    state = _new_state(topic_id, rel_path, title, now)
    ops: List[Dict[str, Any]] = []
    if getattr(args, "sync_queue", False):
        today = parse_date_key(getattr(args, "today", None) or today_date_key())
        all_items = list_queue_items(state_dir, source_kind="study", status="all")
        matches = find_study_items_by_path(all_items, rel_path)
        if len(matches) > 1:
            raise ValueError(
                f"Duplicate items in orca-ir-queue for `{rel_path}`: run `socratic_ir.py dedupe` first."
            )
        desired_title = state_title(state)
        if matches:
            item = matches[0][1]
            if item.get("title") != desired_title:
                ops.append({"op": "update", "id": item["id"], "patch": {"title": desired_title}})
        else:
            priority = derive_business_priority(vault, frontmatter)
            due = date_key_to_iso(date_key_add_days(today, 1))
            ops.append(
                {
                    "op": "upsert",
                    "input": {
                        "kind": "input",
                        "sourceKind": "study",
                        "sourceRoot": "vault",
                        "sourcePath": rel_path,
                        "topicId": topic_id,
                        "title": desired_title,
                        "status": "active",
                        "priority": priority,
                        "nextReviewAt": due,
                        "intervalDays": 1,
                        "graduated": False,
                        "tags": queue_item_tags(frontmatter),
                    },
                }
            )
    commit = commit_state_and_queue(
        state_dir,
        dry_run=bool(getattr(args, "dry_run", False)),
        ops=ops,
        state_writes={path: state},
    )
    return {
        "topicId": topic_id,
        "relPath": rel_path,
        "state": state,
        "stateFile": str(path),
        "commit": commit,
    }


def cmd_status(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, abs_path, text, frontmatter, title = _topic_info(vault, args.topic)
    sections = parse_h2_sections_with_notes(text)
    study_items = list_queue_items(state_dir, source_kind="study", status="all")
    matches = find_study_items_by_path(study_items, rel_path)
    queue_info: Dict[str, Any] = {
        "sourceDeck": SOURCE_DECK_LABEL,
        "present": bool(matches),
        "matchCount": len(matches),
    }
    if matches:
        item = matches[0][1]
        queue_info.update(
            {
                "itemId": item.get("id"),
                "title": item.get("title"),
                "status": item.get("status"),
                "priority": item.get("priority"),
                "intervalDays": item.get("intervalDays"),
                "nextReviewAt": item.get("nextReviewAt"),
                "lastReviewedAt": item.get("lastReviewedAt"),
                "deferCount": int(item.get("deferCount") or 0),
                "graduated": bool(item.get("graduated")),
                "doneReason": item.get("doneReason"),
                "tags": item.get("tags") or [],
            }
        )
    info = _read_state_for_display(state_dir, topic_id)
    if info is None:
        preview = _new_state(topic_id, rel_path, title, utc_now_iso())
        preview["updatedAt"] = None
        state_info: Dict[str, Any] = {
            "initialized": False,
            "migratedFromVersion": None,
            "synthesizedPreview": preview,
        }
    else:
        state, version = info
        state_info = {
            "initialized": True,
            "migratedFromVersion": version,
            "file": str(socratic_state_path(state_dir, topic_id)),
            "data": state,
        }
    return {
        "vault": str(vault),
        "stateDir": str(state_dir),
        "topicId": topic_id,
        "relPath": rel_path,
        "absolutePath": str(abs_path),
        "frontmatter": {
            "状态": frontmatter.get("状态"),
            "tags": frontmatter.get("tags"),
            "mn_roots": frontmatter.get("mn_roots"),
        },
        "h1": title,
        "h2Claims": sections,
        "queue": queue_info,
        "state": state_info,
    }


def _read_saved_state_file(path_arg: str) -> str:
    path = resolve_external_path(path_arg)
    if not path.is_file():
        raise ValueError(f"Saved-state file not found: `{path}`")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"Cannot read saved-state file `{path}`: {exc}") from exc
    if not text.strip():
        raise ValueError(f"Saved-state file `{path}` is empty")
    return text


def cmd_record(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, _, _, frontmatter, title = _topic_info(vault, args.topic)
    persisted = _read_persisted_v4(state_dir, topic_id)
    now = utc_now_iso()
    if persisted is None:
        path = socratic_state_path(state_dir, topic_id)
        state = _new_state(topic_id, rel_path, title, now)
    else:
        path, state = persisted
    if state.get("graduated"):
        raise ValueError(f"Topic `{topic_id}` is already graduated; record does not reopen S4 topics.")
    if getattr(args, "skipped", False) and getattr(args, "mastered", False):
        raise ValueError("--skipped and --mastered are mutually exclusive")
    days_arg = getattr(args, "days", None)
    requested_days = _strict_days(days_arg) if days_arg is not None else None
    saved_text = (
        _read_saved_state_file(args.saved_state_file)
        if getattr(args, "saved_state_file", None)
        else None
    )
    today = parse_date_key(getattr(args, "today", None) or today_date_key())
    queue_item, _ = _single_study_item(state_dir, rel_path)
    queue_status = str(queue_item.get("status") or "").strip().lower()
    if queue_item.get("graduated") or queue_status in TERMINAL_QUEUE_STATUSES:
        raise ValueError(
            f"Topic `{topic_id}` has terminal/graduated queue status `{queue_status or 'graduated'}`; record does not reopen it."
        )
    state["title"] = title
    original_stage = state["stage"]
    started_at = state["startedAt"]
    mastered_at = state["masteredAt"]
    saved_state = state["savedState"]

    if getattr(args, "mastered", False):
        mode = "mastered"
        started_at = started_at or now
        mastered_at = mastered_at or now
        state["stage"] = "S3"
        if saved_text is not None:
            saved_state = saved_text
        days = requested_days or 7
        new_title = state_title({**state, "startedAt": started_at})
        due_date = date_key_to_iso(date_key_add_days(today, days))
        ops = [
            {
                "op": "update",
                "id": queue_item["id"],
                "patch": {
                    "title": new_title,
                    "nextReviewAt": due_date,
                    "intervalDays": days,
                    "topicId": topic_id,
                    "tags": queue_item_tags(frontmatter),
                },
            }
        ]
    elif getattr(args, "skipped", False):
        mode = "skipped"
        days = requested_days or 2
        ops = []
        if saved_text is not None:
            started_at = started_at or now
            saved_state = saved_text
            if original_stage != "S3":
                state["stage"] = "S2"
            new_title = state_title({**state, "startedAt": started_at})
            ops.append(
                {
                    "op": "update",
                    "id": queue_item["id"],
                    "patch": {
                        "title": new_title,
                        "topicId": topic_id,
                        "tags": queue_item_tags(frontmatter),
                    },
                }
            )
        else:
            new_title = state_title(state)
        ops.append(
            {
                "op": "reschedule",
                "id": queue_item["id"],
                "date": date_key_add_days(today, days),
                "reason": "socratic_ir:skipped",
            }
        )
        due_date = date_key_add_days(today, days)
    else:
        mode = "saved"
        started_at = started_at or now
        if saved_text is not None:
            saved_state = saved_text
        if original_stage != "S3":
            state["stage"] = "S2"
        days = requested_days or (7 if state["stage"] == "S3" else 2)
        new_title = state_title({**state, "startedAt": started_at})
        due_date = date_key_to_iso(date_key_add_days(today, days))
        ops = [
            {
                "op": "update",
                "id": queue_item["id"],
                "patch": {
                    "title": new_title,
                    "nextReviewAt": due_date,
                    "intervalDays": days,
                    "topicId": topic_id,
                    "tags": queue_item_tags(frontmatter),
                },
            }
        ]

    state.update(
        {
            "topicId": topic_id,
            "relPath": rel_path,
            "title": title,
            "startedAt": started_at,
            "masteredAt": mastered_at,
            "savedState": saved_state,
            "updatedAt": now,
            "graduated": False,
            "graduatedAt": None,
        }
    )
    state = validate_state_v4(state)
    commit = commit_state_and_queue(
        state_dir,
        dry_run=bool(getattr(args, "dry_run", False)),
        ops=ops,
        state_writes={path: state},
    )
    return {
        "topicId": topic_id,
        "mode": mode,
        "state": state,
        "schedule": {
            "nextReviewAt": due_date,
            "intervalDays": days,
            "usedReschedule": mode == "skipped",
        },
        "pointUpdate": {
            "pointId": queue_item["id"],
            "titleBefore": queue_item.get("title"),
            "titleAfter": new_title,
        },
        "commit": commit,
    }


def cmd_graduate(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, _, _, frontmatter, title = _topic_info(vault, args.topic)
    persisted = _read_persisted_v4(state_dir, topic_id)
    if persisted is None:
        raise ValueError(f"Socratic state not initialized for `{topic_id}`.")
    path, state = persisted
    if state.get("graduated"):
        raise ValueError(f"Topic `{topic_id}` is already graduated.")
    if state.get("stage") != "S3" or state.get("startedAt") is None:
        raise ValueError(
            f"Cannot graduate `{topic_id}` before S3 mastery and the required evergreen stress review."
        )
    queue_item, _ = _single_study_item(state_dir, rel_path)
    now = utc_now_iso()
    state.update(
        {
            "topicId": topic_id,
            "relPath": rel_path,
            "title": title,
            "stage": "S4",
            "graduated": True,
            "graduatedAt": now,
            "updatedAt": now,
        }
    )
    state = validate_state_v4(state)
    new_title = state_title(state)
    ops = [
        {
            "op": "update",
            "id": queue_item["id"],
            "patch": {
                "title": new_title,
                "intervalDays": 0,
                "graduated": True,
                "topicId": topic_id,
                "tags": queue_item_tags(frontmatter),
            },
        },
        {"op": "done", "id": queue_item["id"], "reason": "graduated"},
    ]
    commit = commit_state_and_queue(
        state_dir,
        dry_run=bool(getattr(args, "dry_run", False)),
        ops=ops,
        state_writes={path: state},
    )
    return {
        "topicId": topic_id,
        "relPath": rel_path,
        "stage": state["stage"],
        "graduated": True,
        "graduatedAt": state["graduatedAt"],
        "state": state,
        "pointUpdate": {
            "pointId": queue_item["id"],
            "titleBefore": queue_item.get("title"),
            "titleAfter": new_title,
        },
        "commit": commit,
    }


# ---------------------------------------------------------------------------
# Sibling queue maintenance
# ---------------------------------------------------------------------------


def cmd_set_priority(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    topic_id, rel_path, _, _, frontmatter, _ = _topic_info(vault, args.topic)
    new_priority = derive_business_priority(vault, frontmatter) if args.auto else args.priority
    if isinstance(new_priority, bool) or not isinstance(new_priority, int) or not 1 <= new_priority <= 10:
        raise ValueError("--priority must be between 1 and 10")
    queue_item, _ = _single_study_item(state_dir, rel_path)
    ops = [{"op": "update", "id": queue_item["id"], "patch": {"priority": new_priority}}]
    commit = commit_state_and_queue(
        state_dir,
        dry_run=bool(getattr(args, "dry_run", False)),
        ops=ops,
    )
    return {
        "topicId": topic_id,
        "relPath": rel_path,
        "auto": bool(args.auto),
        "priorityBefore": queue_item.get("priority"),
        "priorityAfter": new_priority,
        "pointId": queue_item["id"],
        "commit": commit,
    }


def cmd_prune_stubs(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    items = list_queue_items(state_dir, source_kind="study", status="all")
    removed: List[Dict[str, Any]] = []
    invalid: List[Dict[str, Any]] = []
    ops: List[Dict[str, Any]] = []
    delete_topics: List[str] = []
    for item in items:
        source_path = item_source_path(item)
        if not source_path.startswith(f"{STUDY_REL}/"):
            continue
        try:
            _, _, frontmatter, _ = _frontmatter_for_path(vault, source_path)
        except (OSError, UnicodeError, ValueError) as exc:
            invalid.append({"pointId": item.get("id"), "path": source_path, "error": str(exc)})
            continue
        if frontmatter.get("状态") != "雏形":
            continue
        topic_id = Path(source_path).stem
        removed.append({"pointId": str(item.get("id")), "path": source_path, "topicId": topic_id})
        ops.append({"op": "remove", "id": item.get("id")})
        try:
            if socratic_state_path(state_dir, topic_id).is_file():
                delete_topics.append(topic_id)
        except ValueError as exc:
            invalid.append({"pointId": item.get("id"), "path": source_path, "error": str(exc)})
    commit = commit_state_and_queue(
        state_dir,
        dry_run=bool(getattr(args, "dry_run", False)),
        ops=ops,
        state_delete_topic_ids=delete_topics,
    )
    return {
        "deck": SOURCE_DECK_LABEL,
        "removedCount": len(removed),
        "removed": removed,
        "remainingCount": len(items) - len(removed),
        "invalidCount": len(invalid),
        "invalidItems": invalid,
        "stateDeletedCount": commit.get("stateDeletedCount", 0),
        "commit": commit,
    }


def cmd_dedupe(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    del vault
    items = list_queue_items(state_dir, source_kind="study", status="all")
    groups: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
    for index, item in enumerate(items):
        source_path = item_source_path(item)
        if source_path:
            groups.setdefault(source_path, []).append((index, item))
    report: List[Dict[str, Any]] = []
    ops: List[Dict[str, Any]] = []
    for source_path, entries in sorted(groups.items()):
        if len(entries) < 2:
            continue
        keeper_index, keeper = max(
            entries, key=lambda pair: _item_preference_key(pair[0], pair[1])
        )
        removed_ids = [
            str(item.get("id"))
            for index, item in entries
            if index != keeper_index
        ]
        ops.extend({"op": "remove", "id": removed_id} for removed_id in removed_ids)
        report.append(
            {
                "path": source_path,
                "count": len(entries),
                "keeperId": keeper.get("id"),
                "keeperIndex": keeper_index,
                "removedIds": removed_ids,
            }
        )
    commit = commit_state_and_queue(
        state_dir,
        dry_run=bool(getattr(args, "dry_run", False)),
        ops=ops,
    )
    return {
        "deck": SOURCE_DECK_LABEL,
        "groups": report,
        "removedCount": len(ops),
        "commit": commit,
    }


# ---------------------------------------------------------------------------
# Idempotent v3 -> v4 migration
# ---------------------------------------------------------------------------


def cmd_migrate_state(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    del vault
    state_root = resolve_socratic_state_dir(state_dir)
    entries: List[Tuple[str, Path]] = []
    errors: List[Dict[str, Any]] = []
    if state_root.is_dir():
        try:
            with os.scandir(state_root) as scanned:
                for entry in scanned:
                    if not entry.name.endswith(".json"):
                        continue
                    topic_hint = entry.name[:-5]
                    if entry.is_symlink():
                        errors.append(
                            {
                                "topicId": topic_hint,
                                "file": entry.name,
                                "error": "refusing symlink state file",
                            }
                        )
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    try:
                        safe_path = safe_resolve_under(
                            state_dir, f"{SOCRATIC_STATE_SUBDIR}/{entry.name}"
                        )
                    except ValueError as exc:
                        errors.append({"topicId": topic_hint, "file": entry.name, "error": str(exc)})
                        continue
                    entries.append((topic_hint, safe_path))
        except OSError as exc:
            raise ValueError(f"Cannot scan Socratic state directory: {exc}") from exc
    entries.sort(key=lambda pair: pair[0])
    writes: Dict[Path, Dict[str, Any]] = {}
    converted: List[Tuple[str, Dict[str, Any], bool]] = []
    unchanged_count = 0
    for topic_hint, path in entries:
        try:
            raw = load_json(path)
            version = raw.get("schemaVersion")
            if version == 4:
                state = validate_state_v4(raw)
                already = True
            else:
                state = convert_state_to_v4(raw)
                already = False
            if state["topicId"] != topic_hint:
                raise ValueError("state filename/topicId mismatch")
            target = socratic_state_path(state_dir, state["topicId"])
            if not already:
                writes[target] = state
                converted.append((state["topicId"], state, False))
            else:
                unchanged_count += 1
                converted.append((state["topicId"], state, True))
        except (OSError, UnicodeError, ValueError) as exc:
            errors.append({"topicId": topic_hint, "file": path.name, "error": str(exc)})

    ops: List[Dict[str, Any]] = []
    queue_updated = 0
    queue_missing: List[str] = []
    if getattr(args, "sync_queue", False) and converted:
        items = list_queue_items(state_dir, source_kind="study", status="all")
        for topic_id, state, _ in converted:
            matches = find_study_items_by_path(items, state["relPath"])
            if not matches:
                queue_missing.append(topic_id)
                continue
            if len(matches) > 1:
                errors.append(
                    {
                        "topicId": topic_id,
                        "file": f"{topic_id}.json",
                        "error": "duplicate queue items for state relPath",
                    }
                )
                continue
            queue_item = matches[0][1]
            desired_title = state_title(state)
            if queue_item.get("title") != desired_title:
                ops.append(
                    {
                        "op": "update",
                        "id": queue_item["id"],
                        "patch": {"title": desired_title},
                    }
                )
                queue_updated += 1

    commit = commit_state_and_queue(
        state_dir,
        dry_run=bool(getattr(args, "dry_run", False)),
        ops=ops,
        state_writes=writes,
    )
    return {
        "scannedCount": len(entries),
        "migratedCount": len(writes),
        "unchangedCount": unchanged_count,
        "errorCount": len(errors),
        "errors": errors,
        "queueUpdatedCount": queue_updated,
        "queueMissingTopicIds": sorted(queue_missing),
        "commit": commit,
    }


# ---------------------------------------------------------------------------
# Lightweight split migration
# ---------------------------------------------------------------------------


def validate_split_manifest(manifest: Any) -> Dict[str, Any]:
    if not isinstance(manifest, dict):
        raise ValueError("Split manifest must be a JSON object")
    version = manifest.get("schemaVersion")
    if isinstance(version, bool) or version != 1:
        raise ValueError(f"Unsupported split manifest schemaVersion `{version!r}`; expected 1")
    source_topic = str(manifest.get("sourceTopic") or "").strip()
    if not source_topic:
        raise ValueError("Split manifest missing non-empty `sourceTopic`")
    raw_targets = manifest.get("targetTopics")
    if not isinstance(raw_targets, list) or not raw_targets:
        raise ValueError("Split manifest `targetTopics` must be a non-empty list")
    targets: List[str] = []
    for value in raw_targets:
        target = str(value or "").strip()
        if not target:
            raise ValueError("Split manifest `targetTopics` contains an empty entry")
        if target not in targets:
            targets.append(target)
    raw_moves = manifest.get("h2Moves", [])
    if not isinstance(raw_moves, list):
        raise ValueError("Split manifest `h2Moves` must be a list")
    owner = manifest.get("ownerApprovalRef")
    if owner is not None and not isinstance(owner, str):
        raise ValueError("Split manifest `ownerApprovalRef` must be a string")
    return {
        "schemaVersion": 1,
        "sourceTopic": source_topic,
        "targetTopics": targets,
        "h2Moves": raw_moves,
        "ownerApprovalRef": owner,
    }


def resolve_split_topic_selector(selector: str, vault: Path) -> Tuple[str, str, Path]:
    try:
        return resolve_topic_selector(selector, vault)
    except FileNotFoundError:
        pass
    raw_stripped = str(selector or "").strip()
    if not raw_stripped or "\x00" in raw_stripped:
        raise ValueError("Topic selector cannot be empty")
    raw = raw_stripped.replace("\\", "/")
    if (
        raw.startswith("/")
        or Path(raw_stripped).is_absolute()
        or re.match(r"^[A-Za-z]:", raw)
        or any(part == ".." for part in raw.split("/"))
    ):
        raise ValueError(f"Invalid split topic selector: `{selector}`")
    if raw.startswith("./"):
        raw = raw[2:]
    if raw.startswith(f"{STUDY_REL}/"):
        raw = raw[len(STUDY_REL) + 1 :]
    if raw.endswith(".md"):
        raw = raw[:-3]
    if not raw or raw in (".", "..") or "/" in raw:
        raise ValueError(f"Invalid split topic selector: `{selector}`")
    matches: List[Tuple[str, str, Path]] = []
    for rel_path in iter_safe_files(vault, STUDY_REL, ".md"):
        stem = Path(rel_path).stem
        if stem == raw or stem.startswith(f"{raw} "):
            safe = safe_resolve_under(vault, rel_path)
            matches.append((stem, rel_path, safe))
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ValueError(f"Ambiguous topic prefix `{selector}`")
    raise FileNotFoundError(f"Target file not found for `{selector}`")


def cmd_migrate_split(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    manifest_path = resolve_external_path(args.manifest)
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Split manifest not found: `{manifest_path}`")
    manifest = validate_split_manifest(load_json(manifest_path))
    today = parse_date_key(getattr(args, "today", None) or today_date_key())
    now = utc_now_iso()

    target_info: Dict[str, Dict[str, Any]] = {}
    aliases: Dict[str, str] = {}
    for raw_target in manifest["targetTopics"]:
        topic_id, rel_path, abs_path = resolve_split_topic_selector(raw_target, vault)
        aliases[raw_target] = topic_id
        aliases[topic_id] = topic_id
        if topic_id in target_info:
            continue
        text = abs_path.read_text(encoding="utf-8")
        target_info[topic_id] = {
            "topicId": topic_id,
            "relPath": rel_path,
            "frontmatter": parse_frontmatter(text),
            "title": parse_h1_title(text) or topic_id,
        }

    raw_source = manifest["sourceTopic"]
    if raw_source in aliases:
        source_id = aliases[raw_source]
        source_info = target_info[source_id]
    else:
        source_id, source_rel, source_abs = resolve_split_topic_selector(raw_source, vault)
        aliases[raw_source] = source_id
        aliases[source_id] = source_id
        source_text = source_abs.read_text(encoding="utf-8")
        source_info = {
            "topicId": source_id,
            "relPath": source_rel,
            "frontmatter": parse_frontmatter(source_text),
            "title": parse_h1_title(source_text) or source_id,
        }

    source_state_info = _read_state_for_display(state_dir, source_id)
    source_state = source_state_info[0] if source_state_info is not None else None
    queue_items = list_queue_items(state_dir, source_kind="study", status="all")
    source_matches = find_study_items_by_path(queue_items, source_info["relPath"])
    source_item = source_matches[0][1] if source_matches else None
    source_priority = clamp_business_priority(
        source_item.get("priority") if source_item else None,
        derive_business_priority(vault, source_info["frontmatter"]),
    )
    parent_started = (source_state.get("startedAt") or source_state.get("graduatedAt")) if source_state else None

    writes: Dict[Path, Dict[str, Any]] = {}
    ops: List[Dict[str, Any]] = []
    reports: List[Dict[str, Any]] = []
    for topic_id in [aliases[item] for item in manifest["targetTopics"]]:
        if topic_id in {row["topicId"] for row in reports}:
            continue
        info = target_info[topic_id]
        path = socratic_state_path(state_dir, topic_id)
        own_info = _read_state_for_display(state_dir, topic_id)
        inherited = False
        preserved_existing = own_info is not None
        if own_info is not None:
            own = own_info[0]
            own_started = own.get("startedAt")
            target_started = own_started
            if parent_started and (own_started is None or parent_started < own_started):
                target_started = parent_started
                inherited = True
            state = validate_state_v4(
                {
                    **own,
                    "topicId": topic_id,
                    "relPath": info["relPath"],
                    "title": info["title"],
                    "startedAt": target_started,
                    "updatedAt": now,
                }
            )
        else:
            target_started = parent_started
            inherited = parent_started is not None
            state = _new_state(topic_id, info["relPath"], info["title"], now)
            state["startedAt"] = target_started
            state = validate_state_v4(state)
        writes[path] = state

        matches = find_study_items_by_path(queue_items, info["relPath"])
        if len(matches) > 1:
            raise ValueError(f"Duplicate queue items for split target `{info['relPath']}`.")
        desired_title = state_title(state)
        queued = False
        if matches:
            queue_item = matches[0][1]
            if queue_item.get("title") != desired_title:
                ops.append(
                    {
                        "op": "update",
                        "id": queue_item["id"],
                        "patch": {
                            "title": desired_title,
                            "topicId": topic_id,
                            "tags": queue_item_tags(info["frontmatter"]),
                        },
                    }
                )
            else:
                ops.append(
                    {
                        "op": "update",
                        "id": queue_item["id"],
                        "patch": {
                            "topicId": topic_id,
                            "tags": queue_item_tags(info["frontmatter"]),
                        },
                    }
                )
            queued = True
        else:
            priority = source_priority if source_state is not None else derive_business_priority(vault, info["frontmatter"])
            due = date_key_to_iso(date_key_add_days(today, 2 if state["startedAt"] else 1))
            input_data: Dict[str, Any] = {
                "kind": "input",
                "sourceKind": "study",
                "sourceRoot": "vault",
                "sourcePath": info["relPath"],
                "topicId": topic_id,
                "title": desired_title,
                "status": "active",
                "priority": priority,
                "nextReviewAt": due,
                "intervalDays": 2 if state["startedAt"] else 1,
                "graduated": False,
                "tags": queue_item_tags(info["frontmatter"]),
            }
            if state["graduated"]:
                input_data.update(
                    {
                        "status": "done",
                        "doneReason": "graduated",
                        "graduated": True,
                        "intervalDays": 0,
                    }
                )
            ops.append({"op": "upsert", "input": input_data})
        reports.append(
            {
                "topicId": topic_id,
                "relPath": info["relPath"],
                "stateFile": str(path),
                "stage": state["stage"],
                "startedAt": state["startedAt"],
                "startedInherited": inherited,
                "preservedExistingState": preserved_existing,
                "queueItemCreated": not queued,
            }
        )

    commit = commit_state_and_queue(
        state_dir,
        dry_run=bool(getattr(args, "dry_run", False)),
        ops=ops,
        state_writes=writes,
    )
    return {
        "sourceTopic": raw_source,
        "sourceResolvedId": source_id,
        "sourceHadState": source_state is not None,
        "sourceBusinessPriority": source_priority,
        "ownerApprovalRef": manifest.get("ownerApprovalRef"),
        "today": today,
        "migratedTopics": reports,
        "totals": {
            "topicCount": len(reports),
            "stateWriteCount": len(writes),
            "queueOpCount": len(ops),
        },
        "commit": commit,
    }


# ---------------------------------------------------------------------------
# Schema-v2 release export for MN/Anki
# ---------------------------------------------------------------------------


def _desc_str_key(value: str) -> Tuple[int, ...]:
    return tuple(-ord(char) for char in value)


def export_sort_key(topic: Dict[str, Any]) -> Tuple[Any, ...]:
    effective = topic.get("latestReleasedAt") or topic.get("latestPassedAt")
    return (
        -int(topic.get("businessPriority") or 0),
        effective is None,
        _desc_str_key(str(effective or "")),
        str(topic.get("nextReviewAt") or ""),
        str(topic.get("topicId") or ""),
    )


def _load_state_preview(state_dir: Path, topic_id: str) -> Optional[Dict[str, Any]]:
    try:
        info = _read_state_for_display(state_dir, topic_id)
    except (OSError, UnicodeError, ValueError):
        return None
    return info[0] if info is not None else None


def _export_topic(
    vault: Path,
    topic_id: str,
    rel_path: str,
    queue_item: Optional[Dict[str, Any]],
) -> Tuple[str, Optional[Dict[str, Any]]]:
    try:
        _, text, frontmatter, h1 = _frontmatter_for_path(vault, rel_path)
    except (OSError, UnicodeError, ValueError):
        return "invalid", None
    if frontmatter.get("状态") == "雏形":
        return "stub", None
    # The state directory is supplied by the caller through a private key on the item.
    state_dir = queue_item.get("_stateDir") if isinstance(queue_item, dict) else None
    state = None
    if state_dir is not None:
        state = _load_state_preview(Path(state_dir), topic_id)
    graduated_from_queue = bool(
        queue_item
        and (
            queue_item.get("graduated")
            or (
                str(queue_item.get("status") or "") == "done"
                and str(queue_item.get("doneReason") or "") == "graduated"
            )
        )
    )
    graduated = bool((state or {}).get("graduated")) or graduated_from_queue
    fallback_graduated_at = None
    if graduated and queue_item:
        fallback_graduated_at = normalize_utc_iso(
            queue_item.get("updatedAt") or queue_item.get("lastReviewedAt")
        )
    if state is None:
        state = {
            "stage": "S4" if graduated else "S2",
            "startedAt": None,
            "masteredAt": None,
            "graduated": graduated,
            "graduatedAt": fallback_graduated_at,
        }
    elif graduated and state.get("stage") != "S4":
        state = {
            **state,
            "stage": "S4",
            "graduated": True,
            "graduatedAt": state.get("graduatedAt") or fallback_graduated_at,
        }
    elif graduated and not state.get("graduatedAt") and fallback_graduated_at:
        state = {**state, "graduatedAt": fallback_graduated_at}

    derived = derive_business_priority(vault, frontmatter)
    raw_priority = queue_item.get("priority") if queue_item else None
    business_priority = clamp_business_priority(raw_priority, derived)
    priority_score = numeric_priority(raw_priority, business_priority)
    sections = parse_h2_sections_with_notes(text)
    footnote_note_ids: List[str] = []
    for section in sections:
        for note_id in section.get("noteIds") or []:
            if note_id not in footnote_note_ids:
                footnote_note_ids.append(note_id)
    is_released = bool(normalize_utc_iso(state.get("startedAt")) or graduated)
    released_at = (
        normalize_utc_iso(state.get("startedAt"))
        or normalize_utc_iso(state.get("graduatedAt"))
        if is_released
        else None
    )
    passed_at = normalize_utc_iso(state.get("masteredAt"))
    released_h2s: List[Dict[str, Any]] = []
    unreleased_h2s: List[Dict[str, Any]] = []
    released_note_ids: List[str] = []
    for section in sections:
        record = {
            "id": section["id"],
            "h2": section["h2"],
            "level": ANKI_RELEASE_MIN_LEVEL if is_released else 0,
            "noteIds": list(section.get("noteIds") or []),
        }
        if is_released:
            record.update({"releasedAt": released_at, "passedAt": passed_at})
            released_h2s.append(record)
            for note_id in record["noteIds"]:
                if note_id not in released_note_ids:
                    released_note_ids.append(note_id)
        else:
            unreleased_h2s.append(record)
    mn_roots: List[str] = []
    for root in extract_fm_list(frontmatter, "mn_roots"):
        normalized = root.upper()
        if normalized not in mn_roots:
            mn_roots.append(normalized)
    stage = state.get("stage") or "S2"
    overall_level = 5 if stage == "S4" else (4 if stage == "S3" else 0)
    next_review = normalize_utc_iso(queue_item.get("nextReviewAt")) if queue_item else None
    topic = {
        "topicId": topic_id,
        "relPath": rel_path,
        "title": h1,
        "status": frontmatter.get("状态"),
        "priorityScore": priority_score,
        "businessPriority": business_priority,
        "nextReviewAt": next_review,
        "intervalDays": queue_item.get("intervalDays") if queue_item else None,
        "overallLevel": overall_level,
        "stage": stage,
        "graduated": bool(graduated),
        "latestReleasedAt": released_at,
        "latestPassedAt": passed_at,
        "releasedNoteIds": released_note_ids,
        "releasedH2s": released_h2s,
        "unreleasedH2s": unreleased_h2s,
        "mnRoots": mn_roots,
        "footnoteNoteIds": footnote_note_ids,
    }
    return "active", topic


def cmd_export_priorities(vault: Path, state_dir: Path, args: argparse.Namespace) -> Dict[str, Any]:
    study_items = list_queue_items(state_dir, source_kind="study", status="all")
    grouped: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
    for index, item in enumerate(study_items):
        source_path = item_source_path(item)
        if source_path.startswith(f"{STUDY_REL}/"):
            grouped.setdefault(source_path, []).append((index, item))
    queue_by_topic: Dict[str, Tuple[str, Optional[Dict[str, Any]]]] = {}
    for rel_path, entries in sorted(grouped.items()):
        topic_id = Path(rel_path).stem
        item = dict(canonical_item_in_group(entries))
        item["_stateDir"] = str(state_dir)
        queue_by_topic[topic_id] = (rel_path, item)

    state_root = resolve_socratic_state_dir(state_dir)
    state_files: List[Tuple[str, Path]] = []
    if state_root.is_dir():
        try:
            with os.scandir(state_root) as entries:
                for entry in entries:
                    if not entry.name.endswith(".json") or entry.is_symlink():
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    try:
                        state_files.append(
                            (
                                entry.name[:-5],
                                safe_resolve_under(
                                    state_dir, f"{SOCRATIC_STATE_SUBDIR}/{entry.name}"
                                ),
                            )
                        )
                    except ValueError:
                        continue
        except OSError as exc:
            raise ValueError(f"Cannot scan Socratic state directory: {exc}") from exc
    for topic_hint, state_path in sorted(state_files):
        if topic_hint in queue_by_topic:
            continue
        try:
            raw = load_json(state_path)
            version = raw.get("schemaVersion")
            state = validate_state_v4(raw) if version == 4 else convert_state_to_v4(raw)
        except (OSError, UnicodeError, ValueError):
            continue
        if state.get("graduated"):
            queue_by_topic[state["topicId"]] = (state["relPath"], None)

    topics: List[Dict[str, Any]] = []
    dormant_ids: List[str] = []
    # state_dir lookup is needed even when there is no queue row.
    for topic_id in sorted(queue_by_topic):
        rel_path, item = queue_by_topic[topic_id]
        if item is None:
            state = _load_state_preview(state_dir, topic_id)
            graduated = bool(state and state.get("graduated"))
            if not graduated:
                # Only state-only graduated topics become active without a queue row.
                continue
            item = {"_stateDir": str(state_dir)}
        status = str(item.get("status") or "").strip().lower()
        graduated_queue = bool(
            item.get("graduated")
            or (status == "done" and str(item.get("doneReason") or "") == "graduated")
        )
        graduated_state = bool((_load_state_preview(state_dir, topic_id) or {}).get("graduated"))
        graduated = graduated_queue or graduated_state
        if status != "active" and not graduated:
            dormant_ids.append(topic_id)
            continue
        outcome, topic = _export_topic(vault, topic_id, rel_path, item)
        if outcome == "active" and topic is not None:
            topics.append(topic)

    topics.sort(key=export_sort_key)
    return {
        "schemaVersion": EXPORT_SCHEMA_VERSION,
        "releaseMinLevel": ANKI_RELEASE_MIN_LEVEL,
        "generatedAt": utc_now_iso(),
        "sourceDeck": SOURCE_DECK_LABEL,
        "activeTopics": topics,
        "dormantTopicIds": sorted(set(dormant_ids)),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--vault", default=str(DEFAULT_VAULT))
    common.add_argument("--state-dir", default=None)
    common.add_argument("--json", action="store_true")

    write_common = argparse.ArgumentParser(add_help=False)
    write_common.add_argument("--vault", default=str(DEFAULT_VAULT))
    write_common.add_argument("--state-dir", default=None)
    write_common.add_argument("--json", action="store_true")
    write_common.add_argument("--dry-run", action="store_true")
    write_common.add_argument("--no-reload", action="store_true", help=argparse.SUPPRESS)
    write_common.add_argument("--force-offline", action="store_true", help=argparse.SUPPRESS)

    parser = argparse.ArgumentParser(
        description="Topic-level Socratic learning state and orca-ir-queue scheduling."
    )
    subcommands = parser.add_subparsers(dest="command", required=True)

    for name in ("queue", "due"):
        command = subcommands.add_parser(
            name,
            parents=[common],
            help="List due active study and guide items in pure priority/time/id order.",
        )
        command.add_argument("--today")
        if name == "due":
            command.add_argument("--as-of")
        command.add_argument("--deck", choices=("all", "study", "guide"), default="all")
        command.add_argument("--exclude", action="append")
        command.add_argument("--limit", type=int)

    status = subcommands.add_parser("status", parents=[common], help="Inspect one topic.")
    status.add_argument("--topic", required=True)

    init = subcommands.add_parser("init", parents=[write_common], help="Create unstarted v4 state.")
    init.add_argument("--topic", required=True)
    init.add_argument("--force", action="store_true")
    init.add_argument("--sync-queue", "--sync-weave", dest="sync_queue", action="store_true")
    init.add_argument("--today")

    record = subcommands.add_parser("record", parents=[write_common], help="Record a pause or final mastery.")
    record.add_argument("--topic", required=True)
    record.add_argument("--saved-state-file", "--state-file", dest="saved_state_file")
    record.add_argument("--mastered", action="store_true")
    record.add_argument("--skipped", action="store_true")
    record.add_argument("--days", type=int)
    record.add_argument("--today")

    graduate = subcommands.add_parser("graduate", parents=[write_common], help="Graduate an S3 topic.")
    graduate.add_argument("--topic", required=True)

    priority = subcommands.add_parser("set-priority", parents=[write_common], help="Set queue business priority.")
    priority.add_argument("--topic", required=True)
    group = priority.add_mutually_exclusive_group(required=True)
    group.add_argument("--priority", type=int)
    group.add_argument("--auto", action="store_true")

    subcommands.add_parser("prune-stubs", parents=[write_common], help="Remove 雏形 topic queue items.")
    subcommands.add_parser("dedupe", parents=[write_common], help="Remove duplicate study queue rows.")

    split = subcommands.add_parser("migrate-split", parents=[write_common], help="Migrate split children.")
    split.add_argument("--manifest", required=True)
    split.add_argument("--today")

    migration = subcommands.add_parser("migrate-state", parents=[write_common], help="Migrate v3 state to v4.")
    migration.add_argument("--sync-queue", action="store_true")

    export = subcommands.add_parser("export-priorities", parents=[common], help="Export schema-v2 release priorities.")
    export.add_argument("--output")
    return parser


def _format_report(report: Dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2)


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        vault = resolve_external_path(args.vault)
        state_dir = resolve_state_dir(getattr(args, "state_dir", None))
        if args.command in ("queue", "due"):
            report = cmd_due(vault, state_dir, args) if args.command == "due" else cmd_queue(vault, state_dir, args)
        elif args.command == "status":
            report = cmd_status(vault, state_dir, args)
        elif args.command == "init":
            report = cmd_init(vault, state_dir, args)
        elif args.command == "record":
            report = cmd_record(vault, state_dir, args)
        elif args.command == "graduate":
            report = cmd_graduate(vault, state_dir, args)
        elif args.command == "set-priority":
            report = cmd_set_priority(vault, state_dir, args)
        elif args.command == "prune-stubs":
            report = cmd_prune_stubs(vault, state_dir, args)
        elif args.command == "dedupe":
            report = cmd_dedupe(vault, state_dir, args)
        elif args.command == "migrate-split":
            report = cmd_migrate_split(vault, state_dir, args)
        elif args.command == "migrate-state":
            report = cmd_migrate_state(vault, state_dir, args)
        elif args.command == "export-priorities":
            report = cmd_export_priorities(vault, state_dir, args)
            if getattr(args, "output", None):
                output = resolve_external_path(args.output)
                atomic_write_json(output, report)
        else:
            raise ValueError(f"Unsupported command: {args.command}")
        if getattr(args, "json", False) or args.command in {
            "init",
            "record",
            "graduate",
            "set-priority",
            "prune-stubs",
            "dedupe",
            "migrate-split",
            "migrate-state",
        }:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(_format_report(report))
        return 0
    except (OrcaIrQueueError, ValueError, OSError, UnicodeError, KeyError) as exc:
        error = {"ok": False, "code": getattr(exc, "code", "ERROR"), "error": str(exc)}
        if getattr(args, "json", False):
            print(json.dumps(error, ensure_ascii=False))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
