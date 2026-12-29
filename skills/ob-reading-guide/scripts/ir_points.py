#!/usr/bin/env python3
"""Safe manager for Weave Incremental Reading (.irdeck) reading points linked to Obsidian reading guides.

Supports:
- status: inspect folder subscriptions, residual whole-guide points, and active base/snag points
- disable-personal-sub: remove 07_Resource/Personal from folderSubscription.rules
- cleanup-personal: remove whole-file 07_Resource/Personal points across all .irdeck files
- add-base: activate a single block-level cold-start base point (2.1/0.3; enforces per-guide active base WIP <= 1)
- add-snag: activate a block-level daytime blocker (2.2/4.3 or daily log) point
- done: mark a block-level reading point completed/archived in the dedicated deck (or --guide to archive all of a guide)
- reschedule: defer an active block-level reading point by --days or to --schedule-date (preserves priority & active status)
- sync-batch: atomically run subscription cleanup + point upserts/reschedules/completions with one backup and one reload

add-base/add-snag refuse guides with `status: dormant|archived` unless --force is passed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import string
import subprocess
import sys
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
DATA_JSON_REL = PLUGIN_REL / "data.json"
INDEX_JSON_REL = PLUGIN_REL / "cache" / "incremental-reading" / "point-files-index.json"
BACKUP_DIR_REL = PLUGIN_REL / "backups" / "ob-reading-guide"
POINTS_DIR_REL = Path("01_附件") / "weave Incremental reading" / "points"
GUIDES_REL = Path("07_Resource") / "Personal"

DEDICATED_DECK_ID = "deck-reading-guide"
DEDICATED_DECK_NAME = "阅读指引精读"
DEDICATED_DECK_FILENAME = f"{DEDICATED_DECK_NAME}.irdeck"

DEFAULT_BASE_PRIORITY = 5
DEFAULT_SNAG_PRIORITY = 7

BLOCK_ID_RE = re.compile(r"\^([A-Za-z0-9_-]+)\s*$")
BASE36_CHARS = string.digits + string.ascii_lowercase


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
    """Convert YYYY-MM-DD (local day start in Asia/Shanghai or UTC midnight) to ISO UTC."""
    try:
        dt = datetime.strptime(date_key.strip(), "%Y-%m-%d")
    except ValueError:
        return utc_now_iso()
    # Weave IR uses local midnight converted to UTC (e.g., 16:00:00.000Z for UTC+8)
    local_tz = datetime.now().astimezone().tzinfo
    aware = dt.replace(tzinfo=local_tz).astimezone(timezone.utc)
    return aware.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def generate_chunk_id() -> str:
    return "chunk-" + "".join(secrets.choice(BASE36_CHARS) for _ in range(12))


def generate_block_id(prefix: str = "IR-") -> str:
    return prefix + "".join(secrets.choice(BASE36_CHARS) for _ in range(8))


def make_material_id(rel_path: str) -> str:
    stem = Path(rel_path).stem.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", stem).strip("-")[:32] or "note"
    h = hashlib.md5(rel_path.encode("utf-8")).hexdigest()[:6]
    return f"vault-src-{slug}-{h}"


def normalize_rel_path(path_str: str, vault: Path) -> str:
    p = Path(path_str)
    if p.is_absolute():
        try:
            return p.resolve().relative_to(vault.resolve()).as_posix()
        except ValueError:
            return p.as_posix()
    return path_str.replace("\\", "/").lstrip("/")


def resolve_guide_rel_path(target: str, vault: Path) -> str:
    """Resolve a filename, relative path, or substring inside 07_Resource/Personal (or vault)."""
    raw = target.strip()
    as_path = Path(raw)
    if as_path.is_absolute() and as_path.exists():
        return normalize_rel_path(str(as_path), vault)
    candidate = vault / raw
    if candidate.is_file():
        return normalize_rel_path(raw, vault)
    guides_dir = vault / GUIDES_REL
    if guides_dir.is_dir():
        direct = guides_dir / raw
        if direct.is_file():
            return normalize_rel_path(str(direct), vault)
        if not raw.endswith(".md") and (guides_dir / f"{raw}.md").is_file():
            return normalize_rel_path(str(guides_dir / f"{raw}.md"), vault)
        low = raw.lower()
        matches = [p for p in sorted(guides_dir.glob("*.md")) if low in p.name.lower()]
        if len(matches) == 1:
            return normalize_rel_path(str(matches[0]), vault)
        if len(matches) > 1:
            names = ", ".join(m.name for m in matches)
            raise ValueError(f"Ambiguous guide selector `{target}`; matches: {names}")
    raise FileNotFoundError(f"Target markdown file not found for `{target}` in vault `{vault}`")


def normalize_block_id(block_id: str) -> str:
    b = block_id.strip()
    if b.startswith("^"):
        b = b[1:]
    if not b:
        raise ValueError("Block ID cannot be empty")
    return b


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


def is_personal_guide_path(src_path: str) -> bool:
    """True when a (possibly absolute) path points inside 07_Resource/Personal."""
    parts = [p for p in src_path.replace("\\", "/").split("/") if p not in ("", ".")]
    return any(
        parts[i] == "07_Resource" and parts[i + 1] == "Personal"
        for i in range(len(parts) - 1)
    )


def is_whole_personal_guide_point(point: Dict[str, Any]) -> bool:
    src_path = str((point.get("source") or {}).get("path") or "").strip()
    if not src_path or not is_personal_guide_path(src_path):
        return False
    return extract_point_block_id(point) is None


def read_guide_frontmatter_status(rel_path: str, vault: Path) -> str:
    """Read `status` (active|dormant|archived) from a guide's frontmatter; default active."""
    fp = vault / rel_path
    if not fp.is_file():
        return "active"
    lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()
    if not lines or lines[0].strip() != "---":
        return "active"
    for raw in lines[1:]:
        stripped = raw.strip()
        if stripped == "---":
            break
        m = re.match(r"^status\s*:\s*[\"']?([A-Za-z_-]+)", stripped)
        if m:
            val = m.group(1).strip().lower()
            return val if val in ("active", "dormant", "archived") else "active"
    return "active"


def find_block_section(rel_path: str, block_id: str, vault: Path) -> Optional[str]:
    """Return the nearest H2/H3 heading above a block anchor (None when not found)."""
    fp = vault / rel_path
    if not fp.is_file():
        return None
    bid = block_id.lstrip("^")
    current: Optional[str] = None
    for line in fp.read_text(encoding="utf-8", errors="ignore").splitlines():
        m = re.match(r"^(#{2,4})\s+(.+?)\s*$", line)
        if m:
            current = m.group(2).strip()
            continue
        if re.search(rf"(?:^|\s)\^{re.escape(bid)}(?:\s|$)", line):
            return current
    return None


def is_point_active(point: Dict[str, Any]) -> bool:
    status = str((point.get("schedule") or {}).get("status") or "").strip().lower()
    return status not in ("done", "removed", "archived", "completed")


def infer_point_kind(point: Dict[str, Any]) -> str:
    meta = point.get("metadata") or {}
    explicit = str(meta.get("guidePointKind") or "").strip().lower()
    if explicit in ("base", "snag"):
        return explicit
    title = str((point.get("userData") or {}).get("title") or meta.get("pointTitle") or "")
    if "[卡点]" in title or "卡点" in title:
        return "snag"
    return "base"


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
    existing = [p for p in files if p.exists()]
    if not existing:
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = vault / BACKUP_DIR_REL / f"{stamp}-{label}"
    dest.mkdir(parents=True, exist_ok=True)
    for src in existing:
        shutil.copy2(src, dest / src.name)
    return dest


def is_obsidian_running() -> bool:
    try:
        res = subprocess.run(
            ["pgrep", "-x", "Obsidian"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=False,
        )
        return res.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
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
            "Close Obsidian or enable Obsidian CLI before modifying .irdeck / data.json.",
        )
    return True, True, f"Obsidian running; CLI ready ({cli_msg}). Will reload plugin after write."


def build_empty_deck(deck_id: str, deck_name: str) -> Dict[str, Any]:
    now = utc_now_iso()
    return {
        "schemaVersion": 1,
        "topicId": deck_id,
        "topicName": deck_name,
        "updatedAt": now,
        "deck": {
            "description": "阅读指引冷启动底座（单指引 WIP=1）与白天工作卡点补读专用队列",
            "icon": "🧭",
            "color": "#2563eb",
            "settings": {
                "defaultPriority": DEFAULT_BASE_PRIORITY,
                "splitMode": "heading",
                "splitLevel": 2,
                "defaultIntervalFactor": 1.5,
                "interleaveMode": True,
            },
            "createdAt": now,
            "updatedAt": now,
            "archivedAt": None,
        },
        "tagGroups": {
            "default": {
                "id": "default",
                "name": "默认",
                "description": "未命中任何标签组的文档",
                "matchAnyTags": [],
                "matchPriority": 999,
                "createdAt": now,
                "updatedAt": now,
            }
        },
        "tagGroupProfiles": {
            "default": {
                "groupId": "default",
                "intervalFactorBase": 1.5,
                "initialIntervalMultiplier": 1,
                "sampleCount": 0,
                "updatedAt": now,
            }
        },
        "points": [],
    }


def build_block_reading_point(
    rel_path: str,
    block_id: str,
    title: str,
    kind: str,
    priority: int,
    schedule_date: str,
    deck_id: str = DEDICATED_DECK_ID,
    existing: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    now = utc_now_iso()
    source_stem = Path(rel_path).stem
    chunk_id = existing["id"] if existing else generate_chunk_id()
    material_id = existing["materialId"] if existing else make_material_id(rel_path)
    resume_link = f"[[{rel_path}#^{block_id}|{title}]]"
    next_review_at = date_key_to_iso(schedule_date)

    if existing:
        pt = json.loads(json.dumps(existing))
        pt["timestamps"]["updatedAt"] = now
        pt["schedule"]["priorityScore"] = priority
        pt["schedule"]["manualPriority"] = priority
        if not is_point_active(pt):
            pt["schedule"]["status"] = "new"
            pt["schedule"]["doneReason"] = None
            pt["schedule"]["nextReviewAt"] = next_review_at
        pt["relations"]["topicIds"] = [deck_id]
        pt["userData"]["title"] = title
        meta = pt.setdefault("metadata", {})
        meta.update(
            {
                "sourceTitle": source_stem,
                "chunkFilePath": rel_path,
                "sourcePath": rel_path,
                "sourceSequenceLocked": True,
                "sourceSequenceAnchorDateKey": schedule_date,
                "externalDocument": True,
                "provenanceRole": "extract",
                "pointTitle": title,
                "resumeLink": resume_link,
                "notes": resume_link,
                "obsidianBlockId": block_id,
                "tagGroupId": meta.get("tagGroupId", "default"),
                "rawFilePath": rel_path,
                "guidePointKind": kind,
            }
        )
        return pt

    return {
        "id": chunk_id,
        "pointType": "chunk-entry",
        "materialId": material_id,
        "source": {
            "id": material_id,
            "type": "markdown",
            "path": rel_path,
            "title": source_stem,
        },
        "timestamps": {
            "createdAt": now,
            "updatedAt": now,
            "lastInteractionAt": now,
        },
        "trace": {
            "locatorType": "markdown-chunk",
            "locator": {
                "chunkId": chunk_id,
                "sourceId": material_id,
                "chunkFilePath": rel_path,
                "sourcePath": rel_path,
            },
            "traceState": "verified",
            "traceConfidence": 0.95,
            "fallbackLocators": [],
            "lastVerifiedAt": now,
        },
        "parameterContext": {
            "materialClass": "reference-note",
            "scheduleProfileRef": "profile-reference-note",
            "classificationSource": "inherited-from-material",
            "isOverride": False,
        },
        "schedule": {
            "status": "new",
            "priorityScore": priority,
            "manualPriority": priority,
            "nextReviewAt": next_review_at,
            "lastReviewedAt": None,
            "intervalDays": 1,
            "snoozeUntil": None,
            "doneReason": None,
        },
        "relations": {
            "topicIds": [deck_id],
            "parentPointId": None,
            "linkedCardIds": [],
            "linkedNotePaths": [],
        },
        "userData": {
            "title": title,
            "tags": [],
            "isStarred": False,
        },
        "stats": {
            "impressionCount": 0,
            "reviewCount": 0,
            "extractCount": 0,
            "cardCreatedCount": 0,
            "noteCreatedCount": 0,
            "totalReadingTimeMs": 0,
        },
        "audit": {
            "createdBy": "ob-reading-guide",
            "origin": {
                "type": "ir-chunk",
                "id": chunk_id,
            },
        },
        "metadata": {
            "sourceTitle": source_stem,
            "chunkFilePath": rel_path,
            "sourcePath": rel_path,
            "sourceSequenceLocked": True,
            "sourceSequenceAnchorDateKey": schedule_date,
            "externalDocument": True,
            "provenanceRole": "extract",
            "pointTitle": title,
            "resumeLink": resume_link,
            "notes": resume_link,
            "obsidianBlockId": block_id,
            "tagGroupId": "default",
            "rawFilePath": rel_path,
            "guidePointKind": kind,
        },
    }


def load_all_decks(vault: Path) -> List[Tuple[Path, Dict[str, Any]]]:
    points_dir = vault / POINTS_DIR_REL
    if not points_dir.is_dir():
        return []
    result: List[Tuple[Path, Dict[str, Any]]] = []
    for p in sorted(points_dir.glob("*.irdeck")):
        result.append((p, load_json(p)))
    return result


def rebuild_point_files_index(vault: Path, override_decks: Optional[Dict[Path, Dict[str, Any]]] = None) -> Dict[str, Any]:
    points_dir = vault / POINTS_DIR_REL
    entries: List[Dict[str, Any]] = []
    seen_paths = set()
    overrides = override_decks or {}

    all_paths = sorted(set(list(points_dir.glob("*.irdeck")) + list(overrides.keys()))) if points_dir.is_dir() else sorted(overrides.keys())
    for p in all_paths:
        if p in seen_paths:
            continue
        seen_paths.add(p)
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


def verify_block_exists_in_file(vault: Path, rel_path: str, block_id: str) -> bool:
    fp = vault / rel_path
    if not fp.is_file():
        return False
    text = fp.read_text(encoding="utf-8")
    pattern = re.compile(rf"(?:^|\s)\^{re.escape(block_id)}(?:\s|$)", re.MULTILINE)
    return bool(pattern.search(text))


def get_status_report(vault: Path) -> Dict[str, Any]:
    data_path = vault / DATA_JSON_REL
    personal_sub_enabled = False
    folder_rules: List[Dict[str, Any]] = []
    if data_path.is_file():
        cfg = load_json(data_path)
        folder_rules = (cfg.get("incrementalReading") or {}).get("folderSubscription", {}).get("rules", [])
        for r in folder_rules:
            if str(r.get("folderPath") or "").strip().rstrip("/") == "07_Resource/Personal" and r.get("enabled", True):
                personal_sub_enabled = True

    whole_guide_residuals: List[Dict[str, Any]] = []
    dedicated_points: List[Dict[str, Any]] = []
    active_bases_by_guide: Dict[str, List[str]] = {}
    decks_summary: List[Dict[str, Any]] = []

    for deck_path, deck_data in load_all_decks(vault):
        pts = deck_data.get("points") or []
        decks_summary.append(
            {
                "file": deck_path.name,
                "topicId": deck_data.get("topicId"),
                "topicName": deck_data.get("topicName"),
                "pointCount": len(pts),
            }
        )
        is_dedicated = deck_path.name == DEDICATED_DECK_FILENAME or deck_data.get("topicId") == DEDICATED_DECK_ID
        for pt in pts:
            if is_whole_personal_guide_point(pt):
                whole_guide_residuals.append(
                    {
                        "deck": deck_path.name,
                        "id": pt.get("id"),
                        "path": (pt.get("source") or {}).get("path"),
                        "status": (pt.get("schedule") or {}).get("status"),
                    }
                )
            if is_dedicated:
                bid = extract_point_block_id(pt)
                kind = infer_point_kind(pt)
                active = is_point_active(pt)
                src_path = str((pt.get("source") or {}).get("path") or "")
                dedicated_points.append(
                    {
                        "id": pt.get("id"),
                        "kind": kind,
                        "active": active,
                        "status": (pt.get("schedule") or {}).get("status"),
                        "priority": (pt.get("schedule") or {}).get("manualPriority"),
                        "path": src_path,
                        "blockId": bid,
                        "title": (pt.get("userData") or {}).get("title") or (pt.get("metadata") or {}).get("pointTitle"),
                        "blockExists": verify_block_exists_in_file(vault, src_path, bid) if (src_path and bid) else False,
                        "section": find_block_section(src_path, bid, vault) if (src_path and bid) else None,
                    }
                )
                if kind == "base" and active and src_path:
                    active_bases_by_guide.setdefault(src_path, []).append(bid or str(pt.get("id")))

    wip_violations = {k: v for k, v in active_bases_by_guide.items() if len(v) > 1}
    return {
        "vault": str(vault),
        "personalFolderSubscriptionEnabled": personal_sub_enabled,
        "folderSubscriptionRules": [
            {"folderPath": r.get("folderPath"), "enabled": r.get("enabled", True), "deckId": r.get("deckId")}
            for r in folder_rules
        ],
        "decks": decks_summary,
        "wholeGuideResiduals": whole_guide_residuals,
        "dedicatedDeck": DEDICATED_DECK_FILENAME,
        "dedicatedPoints": dedicated_points,
        "activeBasesByGuide": active_bases_by_guide,
        "baseWipViolations": wip_violations,
    }


def format_status_markdown(rep: Dict[str, Any]) -> str:
    lines = [
        "# Weave Incremental Reading Status (ob-reading-guide)",
        f"- Personal 监听状态: `{'ENABLED (需清理)' if rep['personalFolderSubscriptionEnabled'] else 'DISABLED (合规)'}`",
        f"- 当前订阅目录: {', '.join(r['folderPath'] for r in rep['folderSubscriptionRules'] if r['enabled']) or '(无)'}",
        f"- 整篇指引残留阅读点: `{len(rep['wholeGuideResiduals'])}`",
    ]
    if rep["wholeGuideResiduals"]:
        for item in rep["wholeGuideResiduals"]:
            lines.append(f"  - [{item['deck']}] `{item['path']}` (`{item['id']}`, status={item['status']})")
    lines.append(f"- 专用专题 (`{rep['dedicatedDeck']}`) 阅读点数: `{len(rep['dedicatedPoints'])}`")
    for pt in rep["dedicatedPoints"]:
        mark = "ACTIVE" if pt["active"] else f"DONE({pt['status']})"
        anchor = f"^{pt['blockId']}" if pt["blockId"] else "(no-block)"
        ok_flag = "" if pt["blockExists"] else " [BROKEN ANCHOR]"
        lines.append(
            f"  - [{mark}][{pt['kind']}][P{pt['priority']}] {pt['title']} — `{pt['path']}` `{anchor}`{ok_flag}"
        )
    if rep["baseWipViolations"]:
        lines.append("- **单指引底座 WIP > 1 告警**:")
        for g, ids in rep["baseWipViolations"].items():
            lines.append(f"  - `{g}`: {ids}")
    return "\n".join(lines)


def commit_changes(
    vault: Path,
    dry_run: bool,
    force_offline: bool,
    label: str,
    new_data_json: Optional[Dict[str, Any]] = None,
    modified_decks: Optional[Dict[Path, Dict[str, Any]]] = None,
    no_reload: bool = False,
) -> Dict[str, Any]:
    decks = modified_decks or {}
    if dry_run:
        return {
            "dryRun": True,
            "wouldWriteDataJson": new_data_json is not None,
            "wouldWriteDecks": [p.name for p in decks.keys()],
            "reloaded": False,
        }

    ok, should_reload, safety_msg = check_write_safety(vault, force_offline=force_offline)
    if not ok:
        raise RuntimeError(safety_msg)

    files_to_backup: List[Path] = []
    if new_data_json is not None:
        files_to_backup.append(vault / DATA_JSON_REL)
    files_to_backup.extend(decks.keys())
    if decks:
        files_to_backup.append(vault / INDEX_JSON_REL)
    backup_dir = backup_files(vault, files_to_backup, label)

    if new_data_json is not None:
        atomic_write_json(vault / DATA_JSON_REL, new_data_json)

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
        "wroteDataJson": new_data_json is not None,
        "wroteDecks": [p.name for p in decks.keys()],
        "reloaded": reloaded,
        "reloadMessage": reload_msg,
        "safetyMessage": safety_msg,
    }


def load_or_init_dedicated_deck(vault: Path) -> Tuple[Path, Dict[str, Any]]:
    deck_path = vault / POINTS_DIR_REL / DEDICATED_DECK_FILENAME
    if deck_path.is_file():
        return deck_path, load_json(deck_path)
    return deck_path, build_empty_deck(DEDICATED_DECK_ID, DEDICATED_DECK_NAME)


def _is_unparented_point(point: Dict[str, Any]) -> bool:
    """True when a reading point has no parentPointId (Weave resurrects unparented done extracts)."""
    parent_id = str((point.get("relations") or {}).get("parentPointId") or "").strip()
    return not parent_id


def upsert_point_in_deck(
    vault: Path,
    deck_data: Dict[str, Any],
    rel_path: str,
    block_id: str,
    title: str,
    kind: str,
    priority: int,
    schedule_date: str,
    replace_active_base: bool = False,
    require_block_exists: bool = True,
) -> Dict[str, Any]:
    bid = normalize_block_id(block_id)
    if require_block_exists and not verify_block_exists_in_file(vault, rel_path, bid):
        raise ValueError(f"Block anchor `^{bid}` not found in `{rel_path}`")

    points: List[Dict[str, Any]] = deck_data.setdefault("points", [])
    existing_idx: Optional[int] = None
    archived_prev: List[str] = []

    for i, pt in enumerate(points):
        src = str((pt.get("source") or {}).get("path") or "")
        pt_bid = extract_point_block_id(pt)
        if src == rel_path and pt_bid == bid:
            existing_idx = i
            break

    if kind == "base":
        keep_points: List[Dict[str, Any]] = []
        for pt in points:
            src = str((pt.get("source") or {}).get("path") or "")
            pt_bid = extract_point_block_id(pt)
            if src == rel_path and infer_point_kind(pt) == "base" and is_point_active(pt) and pt_bid != bid:
                if not replace_active_base:
                    raise ValueError(
                        f"Per-guide base WIP=1 violation: `{rel_path}` already has active base point `^{pt_bid}`. "
                        "Complete it first or pass --replace."
                    )
                archived_prev.append(pt_bid or str(pt.get("id")))
                if _is_unparented_point(pt):
                    continue
                now = utc_now_iso()
                pt["schedule"]["status"] = "done"
                pt["schedule"]["doneReason"] = "archived"
                pt["schedule"]["lastReviewedAt"] = now
                pt["timestamps"]["updatedAt"] = now
            keep_points.append(pt)
        if len(keep_points) != len(points):
            points[:] = keep_points
            existing_idx = None
            for i, pt in enumerate(points):
                src = str((pt.get("source") or {}).get("path") or "")
                pt_bid = extract_point_block_id(pt)
                if src == rel_path and pt_bid == bid:
                    existing_idx = i
                    break

    if existing_idx is not None:
        updated = build_block_reading_point(
            rel_path, bid, title, kind, priority, schedule_date, existing=points[existing_idx]
        )
        points[existing_idx] = updated
        action = "updated"
        point_id = updated["id"]
    else:
        created = build_block_reading_point(rel_path, bid, title, kind, priority, schedule_date)
        points.append(created)
        action = "created"
        point_id = created["id"]

    return {
        "action": action,
        "pointId": point_id,
        "kind": kind,
        "path": rel_path,
        "blockId": bid,
        "title": title,
        "priority": priority,
        "archivedPreviousBase": archived_prev,
    }


def reschedule_point_in_deck(
    deck_data: Dict[str, Any],
    block_id: str,
    *,
    days: Optional[int] = None,
    schedule_date: Optional[str] = None,
    today: Optional[str] = None,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Defer an active reading point without changing priorityScore/manualPriority or status."""
    bid = normalize_block_id(block_id)
    if days is not None and schedule_date is not None:
        raise ValueError("Specify either `days` or `scheduleDate`, not both.")
    eff_today = parse_date_key(today or today_date_key())
    if schedule_date is not None:
        target_date = parse_date_key(schedule_date)
        delta_days = (
            datetime.strptime(target_date, "%Y-%m-%d")
            - datetime.strptime(eff_today, "%Y-%m-%d")
        ).days
        interval_days = max(1, int(delta_days))
    else:
        eff_days = 2 if days is None else days
        if not isinstance(eff_days, int) or isinstance(eff_days, bool) or eff_days < 1:
            raise ValueError(f"--days must be a positive integer (>= 1); got `{eff_days!r}`")
        interval_days = eff_days
        target_date = date_key_add_days(eff_today, interval_days)

    matched: List[Dict[str, Any]] = [
        pt for pt in (deck_data.get("points") or []) if extract_point_block_id(pt) == bid
    ]
    if not matched:
        raise ValueError(f"No reading point found with blockId `^{bid}` in `{DEDICATED_DECK_FILENAME}`")
    if len(matched) > 1:
        raise ValueError(f"Multiple reading points share blockId `^{bid}` in `{DEDICATED_DECK_FILENAME}`")
    pt = matched[0]
    if not is_point_active(pt):
        status = (pt.get("schedule") or {}).get("status")
        raise ValueError(
            f"Reading point `^{bid}` is not active (status={status!r}); cannot reschedule."
        )

    now = utc_now_iso()
    schedule = pt.setdefault("schedule", {})
    prev_next_review = schedule.get("nextReviewAt")
    next_review_at = date_key_to_iso(target_date)
    schedule["nextReviewAt"] = next_review_at
    schedule["lastReviewedAt"] = now
    schedule["intervalDays"] = interval_days
    timestamps = pt.setdefault("timestamps", {})
    timestamps["updatedAt"] = now

    clean_reason = str(reason or "").strip()
    if clean_reason:
        meta = pt.setdefault("metadata", {})
        meta["rescheduleReason"] = clean_reason

    return {
        "pointId": pt.get("id"),
        "path": (pt.get("source") or {}).get("path"),
        "blockId": bid,
        "title": (pt.get("userData") or {}).get("title"),
        "status": schedule.get("status"),
        "priorityScore": schedule.get("priorityScore"),
        "manualPriority": schedule.get("manualPriority"),
        "previousNextReviewAt": prev_next_review,
        "nextReviewAt": next_review_at,
        "scheduleDate": target_date,
        "intervalDays": interval_days,
        "reason": clean_reason or None,
    }


def mark_point_done_in_deck(deck_data: Dict[str, Any], block_id: str, reason: str = "completed") -> Dict[str, Any]:
    bid = normalize_block_id(block_id)
    now = utc_now_iso()
    matched: List[Dict[str, Any]] = []
    kept: List[Dict[str, Any]] = []
    for pt in deck_data.get("points") or []:
        if extract_point_block_id(pt) == bid:
            remove_unparented = _is_unparented_point(pt)
            if not remove_unparented:
                pt["schedule"]["status"] = "done"
                pt["schedule"]["doneReason"] = reason
                pt["schedule"]["lastReviewedAt"] = now
                pt["timestamps"]["updatedAt"] = now
                kept.append(pt)
            entry = {
                "pointId": pt.get("id"),
                "path": (pt.get("source") or {}).get("path"),
                "blockId": bid,
                "title": (pt.get("userData") or {}).get("title"),
                "doneReason": reason,
            }
            if remove_unparented:
                entry["removedUnparented"] = True
            matched.append(entry)
        else:
            kept.append(pt)
    if not matched:
        raise ValueError(f"No reading point found with blockId `^{bid}` in `{DEDICATED_DECK_FILENAME}`")
    deck_data["points"] = kept
    return {"completed": matched}


def mark_points_done_for_guide(
    deck_data: Dict[str, Any], rel_path: str, reason: str = "archived"
) -> Dict[str, Any]:
    """Archive every active reading point belonging to one guide (used for dormant pausing)."""
    now = utc_now_iso()
    matched: List[Dict[str, Any]] = []
    kept: List[Dict[str, Any]] = []
    for pt in deck_data.get("points") or []:
        src = str((pt.get("source") or {}).get("path") or "").strip()
        if src == rel_path and is_point_active(pt):
            remove_unparented = _is_unparented_point(pt)
            if not remove_unparented:
                pt["schedule"]["status"] = "done"
                pt["schedule"]["doneReason"] = reason
                pt["schedule"]["lastReviewedAt"] = now
                pt["timestamps"]["updatedAt"] = now
                kept.append(pt)
            entry = {
                "pointId": pt.get("id"),
                "path": src,
                "blockId": extract_point_block_id(pt),
                "title": (pt.get("userData") or {}).get("title"),
                "doneReason": reason,
            }
            if remove_unparented:
                entry["removedUnparented"] = True
            matched.append(entry)
        else:
            kept.append(pt)
    if not matched:
        raise ValueError(
            f"No active reading point found for guide `{rel_path}` in `{DEDICATED_DECK_FILENAME}`"
        )
    deck_data["points"] = kept
    return {"completed": matched, "path": rel_path}


def assert_guide_activatable(rel_path: str, vault: Path, force: bool = False) -> str:
    """Raise when a dormant/archived guide would receive new reading points."""
    status = read_guide_frontmatter_status(rel_path, vault)
    if status in ("dormant", "archived") and not force:
        raise ValueError(
            f"Guide `{rel_path}` has `status: {status}`; refusing to add reading points. "
            "Reactivate the guide (`status: active`) or pass --force."
        )
    return status


def section_matches_kind(section: Optional[str], kind: str) -> bool:
    if not section:
        return False
    if kind == "base":
        return ("2.1" in section or "0.3" in section) and ("底座" in section or "冷启动" in section)
    return "卡点" in section and ("2.2" in section or "4.3" in section)


def apply_disable_personal_sub(vault: Path) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    data_path = vault / DATA_JSON_REL
    cfg = load_json(data_path)
    sub = cfg.setdefault("incrementalReading", {}).setdefault("folderSubscription", {})
    rules = sub.get("rules") or []
    removed = [r for r in rules if str(r.get("folderPath") or "").strip().rstrip("/") == "07_Resource/Personal"]
    if not removed:
        return None, []
    sub["rules"] = [r for r in rules if str(r.get("folderPath") or "").strip().rstrip("/") != "07_Resource/Personal"]
    return cfg, removed


def apply_cleanup_personal(vault: Path) -> Tuple[Dict[Path, Dict[str, Any]], List[Dict[str, Any]]]:
    modified: Dict[Path, Dict[str, Any]] = {}
    removed_items: List[Dict[str, Any]] = []
    for deck_path, deck_data in load_all_decks(vault):
        pts = deck_data.get("points") or []
        kept: List[Dict[str, Any]] = []
        changed = False
        for pt in pts:
            if is_whole_personal_guide_point(pt):
                changed = True
                removed_items.append(
                    {
                        "deck": deck_path.name,
                        "id": pt.get("id"),
                        "path": (pt.get("source") or {}).get("path"),
                    }
                )
            else:
                kept.append(pt)
        if changed:
            deck_data["points"] = kept
            modified[deck_path] = deck_data
    return modified, removed_items


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Manage Weave Incremental Reading points for ob-reading-guide.")
    p.add_argument("--vault", default=str(DEFAULT_VAULT), help="Obsidian vault root path.")
    p.add_argument("--force-offline", action="store_true", help="Allow writes even if Obsidian is running without CLI.")
    sub = p.add_subparsers(dest="command", required=True)

    p_st = sub.add_parser("status", help="Show IR subscription and reading-point status.")
    p_st.add_argument("--json", action="store_true")

    p_dis = sub.add_parser("disable-personal-sub", help="Remove 07_Resource/Personal from folderSubscription.rules.")
    p_dis.add_argument("--dry-run", action="store_true")

    p_cln = sub.add_parser("cleanup-personal", help="Remove residual whole-file Personal guide points from all .irdeck files.")
    p_cln.add_argument("--dry-run", action="store_true")

    p_ab = sub.add_parser("add-base", help="Add/update a cold-start base block reading point (enforces per-guide WIP=1).")
    p_ab.add_argument("--guide", required=True, help="Target reading guide filename, path, or keyword.")
    p_ab.add_argument("--block-id", required=True, help="Obsidian block ID (e.g., IR-xxxxxxxx).")
    p_ab.add_argument("--title", required=True, help="Reading point title.")
    p_ab.add_argument("--priority", type=int, default=DEFAULT_BASE_PRIORITY)
    p_ab.add_argument("--schedule-date", default=today_date_key())
    p_ab.add_argument("--replace", action="store_true", help="Archive existing active base point for this guide first.")
    p_ab.add_argument("--skip-anchor-check", action="store_true", help="Skip checking if ^block-id already exists on disk.")
    p_ab.add_argument("--force", action="store_true", help="Allow adding points to a `status: dormant/archived` guide.")
    p_ab.add_argument("--dry-run", action="store_true")

    p_as = sub.add_parser("add-snag", help="Add/update a daytime blocker block reading point.")
    p_as.add_argument("--guide", required=True, help="Target guide (or daily log) filename, path, or keyword.")
    p_as.add_argument("--block-id", required=True, help="Obsidian block ID (e.g., IR-xxxxxxxx).")
    p_as.add_argument("--title", required=True, help="Reading point title.")
    p_as.add_argument("--priority", type=int, default=DEFAULT_SNAG_PRIORITY)
    p_as.add_argument("--schedule-date", default=today_date_key())
    p_as.add_argument("--skip-anchor-check", action="store_true")
    p_as.add_argument("--force", action="store_true", help="Allow adding points to a `status: dormant/archived` guide.")
    p_as.add_argument("--dry-run", action="store_true")

    p_dn = sub.add_parser("done", help="Mark a block reading point completed/archived.")
    dn_group = p_dn.add_mutually_exclusive_group(required=True)
    dn_group.add_argument("--block-id", help="Obsidian block ID of the reading point.")
    dn_group.add_argument("--guide", help="Archive every active reading point of this guide (for dormant pausing).")
    p_dn.add_argument("--reason", choices=("completed", "archived"), default="completed")
    p_dn.add_argument("--no-reload", action="store_true")
    p_dn.add_argument("--dry-run", action="store_true")

    p_rs = sub.add_parser("reschedule", help="Defer an active block reading point without changing priority or status.")
    p_rs.add_argument("--block-id", required=True, help="Obsidian block ID of the reading point.")
    rs_when = p_rs.add_mutually_exclusive_group()
    rs_when.add_argument("--days", type=int, help="Positive integer days to defer (default: 2).")
    rs_when.add_argument("--schedule-date", help="Explicit target date YYYY-MM-DD.")
    p_rs.add_argument("--today", default=today_date_key(), help="Base local date YYYY-MM-DD (default: today).")
    p_rs.add_argument("--reason", help="Optional note recorded in metadata.rescheduleReason.")
    p_rs.add_argument("--no-reload", action="store_true")
    p_rs.add_argument("--dry-run", action="store_true")

    p_sb = sub.add_parser("sync-batch", help="Apply a JSON batch plan in one backup and one plugin reload.")
    p_sb.add_argument("--spec", required=True, help="Path to JSON batch specification.")
    p_sb.add_argument("--skip-anchor-check", action="store_true", help="Use during dry-run before markdown anchors are written.")
    p_sb.add_argument("--no-reload", action="store_true")
    p_sb.add_argument("--dry-run", action="store_true")

    p_gid = sub.add_parser("gen-id", help="Generate one or more fresh IR-xxxxxxxx block IDs.")
    p_gid.add_argument("--count", type=int, default=1)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    vault = Path(args.vault).expanduser().resolve()

    try:
        if args.command == "gen-id":
            for _ in range(max(1, args.count)):
                print(generate_block_id())
            return 0

        if args.command == "status":
            rep = get_status_report(vault)
            if args.json:
                print(json.dumps(rep, ensure_ascii=False, indent=2))
            else:
                print(format_status_markdown(rep))
            return 0

        if args.command == "disable-personal-sub":
            new_cfg, removed = apply_disable_personal_sub(vault)
            if not removed:
                print(json.dumps({"changed": False, "message": "07_Resource/Personal is already removed."}, ensure_ascii=False, indent=2))
                return 0
            res = commit_changes(vault, args.dry_run, args.force_offline, "disable-personal-sub", new_data_json=new_cfg)
            print(json.dumps({"changed": True, "removedRules": removed, "commit": res}, ensure_ascii=False, indent=2))
            return 0

        if args.command == "cleanup-personal":
            modified, removed = apply_cleanup_personal(vault)
            ded_path, ded_data = load_or_init_dedicated_deck(vault)
            if not ded_path.exists():
                modified[ded_path] = ded_data
            res = commit_changes(vault, args.dry_run, args.force_offline, "cleanup-personal", modified_decks=modified)
            print(json.dumps({"removedWholeGuidePoints": removed, "dedicatedDeck": ded_path.name, "commit": res}, ensure_ascii=False, indent=2))
            return 0

        if args.command in ("add-base", "add-snag"):
            rel_path = resolve_guide_rel_path(args.guide, vault)
            ded_path, ded_data = load_or_init_dedicated_deck(vault)
            kind = "base" if args.command == "add-base" else "snag"
            guide_status = assert_guide_activatable(rel_path, vault, force=getattr(args, "force", False))
            info = upsert_point_in_deck(
                vault,
                ded_data,
                rel_path=rel_path,
                block_id=args.block_id,
                title=args.title,
                kind=kind,
                priority=args.priority,
                schedule_date=args.schedule_date,
                replace_active_base=getattr(args, "replace", False),
                require_block_exists=not args.skip_anchor_check,
            )
            info["guideStatus"] = guide_status
            section = find_block_section(rel_path, args.block_id, vault)
            info["section"] = section
            if (
                is_personal_guide_path(rel_path)
                and section
                and not section_matches_kind(section, kind)
            ):
                expected = "2.1 冷启动底座 / 0.3 冷启动最小底座" if kind == "base" else "2.2 白天卡点队列 / 4.3 白天卡点捕获队列"
                info["sectionWarning"] = (
                    f"block `^{args.block_id.lstrip('^')}` sits in section `{section}`; "
                    f"expected a {kind} section ({expected})"
                )
            res = commit_changes(vault, args.dry_run, args.force_offline, args.command, modified_decks={ded_path: ded_data})
            print(json.dumps({"result": info, "commit": res}, ensure_ascii=False, indent=2))
            return 0

        if args.command == "done":
            ded_path, ded_data = load_or_init_dedicated_deck(vault)
            if args.guide:
                rel_path = resolve_guide_rel_path(args.guide, vault)
                info = mark_points_done_for_guide(ded_data, rel_path, reason=args.reason)
            else:
                info = mark_point_done_in_deck(ded_data, args.block_id, reason=args.reason)
            res = commit_changes(
                vault,
                args.dry_run,
                args.force_offline,
                "done",
                modified_decks={ded_path: ded_data},
                no_reload=args.no_reload,
            )
            print(json.dumps({"result": info, "commit": res}, ensure_ascii=False, indent=2))
            return 0

        if args.command == "reschedule":
            ded_path, ded_data = load_or_init_dedicated_deck(vault)
            info = reschedule_point_in_deck(
                ded_data,
                args.block_id,
                days=args.days,
                schedule_date=args.schedule_date,
                today=args.today,
                reason=args.reason,
            )
            res = commit_changes(
                vault,
                args.dry_run,
                args.force_offline,
                "reschedule",
                modified_decks={ded_path: ded_data},
                no_reload=args.no_reload,
            )
            print(json.dumps({"result": info, "commit": res}, ensure_ascii=False, indent=2))
            return 0

        if args.command == "sync-batch":
            spec = load_json(Path(args.spec))
            new_cfg = None
            removed_rules: List[Dict[str, Any]] = []
            modified_decks: Dict[Path, Dict[str, Any]] = {}
            removed_points: List[Dict[str, Any]] = []
            upserts: List[Dict[str, Any]] = []
            completions: List[Dict[str, Any]] = []
            rescheduled: List[Dict[str, Any]] = []

            if spec.get("disablePersonalSub"):
                new_cfg, removed_rules = apply_disable_personal_sub(vault)

            if spec.get("cleanupPersonal"):
                modified_decks, removed_points = apply_cleanup_personal(vault)

            ded_path, ded_data = load_or_init_dedicated_deck(vault)
            if ded_path in modified_decks:
                ded_data = modified_decks[ded_path]
            deck_dirty = not ded_path.exists()

            for item in spec.get("done", []):
                completions.append(mark_point_done_in_deck(ded_data, item["blockId"], reason=item.get("reason", "completed")))
                deck_dirty = True

            for item in spec.get("reschedule", []):
                rescheduled.append(
                    reschedule_point_in_deck(
                        ded_data,
                        item["blockId"],
                        days=item.get("days"),
                        schedule_date=item.get("scheduleDate"),
                        today=item.get("today"),
                        reason=item.get("reason"),
                    )
                )
                deck_dirty = True

            for item in spec.get("upsert", []):
                rel_path = resolve_guide_rel_path(item["guide"], vault)
                kind = item["kind"]
                assert_guide_activatable(rel_path, vault, force=bool(item.get("force", False)))
                default_prio = DEFAULT_BASE_PRIORITY if kind == "base" else DEFAULT_SNAG_PRIORITY
                upserts.append(
                    upsert_point_in_deck(
                        vault,
                        ded_data,
                        rel_path=rel_path,
                        block_id=item["blockId"],
                        title=item["title"],
                        kind=kind,
                        priority=int(item.get("priority", default_prio)),
                        schedule_date=item.get("scheduleDate", today_date_key()),
                        replace_active_base=bool(item.get("replace", False)),
                        require_block_exists=not args.skip_anchor_check,
                    )
                )
                deck_dirty = True

            if deck_dirty:
                modified_decks[ded_path] = ded_data

            res = commit_changes(
                vault,
                args.dry_run,
                args.force_offline,
                "sync-batch",
                new_data_json=new_cfg,
                modified_decks=modified_decks,
                no_reload=args.no_reload,
            )
            print(
                json.dumps(
                    {
                        "removedSubscriptionRules": removed_rules,
                        "removedWholeGuidePoints": removed_points,
                        "completed": completions,
                        "rescheduled": rescheduled,
                        "upserted": upserts,
                        "commit": res,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
