#!/usr/bin/env python3
"""Manager for orca-ir-queue guide reading points linked to Obsidian reading guides.

Supports:
- status: inspect guide reading points via orca-ir-queue, anchor existence, section, and active base WIP <= 1
- gen-id: generate one or more fresh IR-xxxxxxxx block IDs
- add-base: upsert a block-level cold-start base point (2.1/0.3; enforces per-guide active base WIP <= 1)
- add-snag: upsert a block-level daytime blocker point (2.2/4.3 or daily log)
- reschedule: defer an active block-level reading point by --days or --schedule-date (preserves priority/status, increments deferCount)
- done: mark a block-level reading point completed/archived (or --guide to archive all active points of a guide)
- sync-batch: pre-validate and apply done[] / reschedule[] / upsert[] via one atomic orca-ir-queue sync-batch call

Every add-base/add-snag/sync-batch upsert reads the target guide point line (read-only)
and passes an optional `sourceAnchor` (block > heading > snippet) into the sync-batch input.
add-base/add-snag refuse guides with `status: dormant|archived` unless --force is passed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import string
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scan_guides  # noqa: E402


DEFAULT_VAULT = (
    Path.home()
    / "Library"
    / "Mobile Documents"
    / "iCloud~md~obsidian"
    / "Documents"
    / "Obsidian"
)
GUIDES_REL = Path("07_Resource") / "Personal"

DEFAULT_BASE_PRIORITY = 5
DEFAULT_SNAG_PRIORITY = 7
CLI_TIMEOUT_SECONDS = 30

BASE36_CHARS = string.digits + string.ascii_lowercase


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


def generate_block_id(prefix: str = "IR-") -> str:
    return prefix + "".join(secrets.choice(BASE36_CHARS) for _ in range(8))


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
    except OSError as exc:
        raise ValueError(f"Failed to resolve path `{rel_path}` under `{root}`: {exc}") from exc
    if not resolved.is_relative_to(root_resolved):
        raise ValueError(f"Resolved path escapes vault root `{root_resolved}`: `{rel_path}`")
    return resolved


def normalize_rel_path(path_str: str, vault: Path) -> str:
    p = Path(path_str)
    try:
        vault_resolved = vault.resolve()
    except OSError as exc:
        raise ValueError(f"Failed to resolve vault root `{vault}`: {exc}") from exc
    if p.is_absolute():
        try:
            p_resolved = p.resolve()
        except OSError as exc:
            raise ValueError(f"Failed to resolve path `{path_str}`: {exc}") from exc
        if not p_resolved.is_relative_to(vault_resolved):
            raise ValueError(f"Path escapes vault root `{vault_resolved}`: `{path_str}`")
        return p_resolved.relative_to(vault_resolved).as_posix()
    resolved = safe_resolve_under(vault_resolved, path_str)
    return resolved.relative_to(vault_resolved).as_posix()


def resolve_guide_rel_path(target: str, vault: Path) -> str:
    """Resolve a filename, relative path, or substring inside 07_Resource/Personal (or vault)."""
    raw = str(target or "").strip()
    if not raw or "\x00" in raw:
        raise ValueError(f"Invalid guide selector: `{target!r}`")
    as_path = Path(raw)
    if as_path.is_absolute():
        rel_path = normalize_rel_path(str(as_path), vault)
        fp = safe_resolve_under(vault, rel_path)
        if fp.is_file():
            return rel_path
        raise FileNotFoundError(f"Target markdown file not found for `{target}` in vault `{vault}`")
    # Validate relative path strictly up-front to reject `..`, drive prefixes, and symlink escapes.
    candidate = safe_resolve_under(vault, raw)
    if candidate.is_file():
        return normalize_rel_path(str(candidate), vault)
    guides_dir = vault / GUIDES_REL
    if guides_dir.is_dir():
        direct_rel = (GUIDES_REL / raw).as_posix()
        direct = safe_resolve_under(vault, direct_rel)
        if direct.is_file():
            return normalize_rel_path(str(direct), vault)
        if not raw.endswith(".md"):
            md_rel = (GUIDES_REL / f"{raw}.md").as_posix()
            md_direct = safe_resolve_under(vault, md_rel)
            if md_direct.is_file():
                return normalize_rel_path(str(md_direct), vault)
        low = raw.lower()
        matches: List[Path] = []
        for p in sorted(guides_dir.glob("*.md")):
            if low in p.name.lower():
                try:
                    safe_resolve_under(vault, (GUIDES_REL / p.name).as_posix())
                except ValueError:
                    continue
                matches.append(p)
        if len(matches) == 1:
            return normalize_rel_path(str(matches[0]), vault)
        if len(matches) > 1:
            names = ", ".join(m.name for m in matches)
            raise ValueError(f"Ambiguous guide selector `{target}`; matches: {names}")
    raise FileNotFoundError(f"Target markdown file not found for `{target}` in vault `{vault}`")


def normalize_block_id(block_id: str) -> str:
    b = str(block_id or "").strip()
    if b.startswith("^"):
        b = b[1:]
    if not b:
        raise ValueError("Block ID cannot be empty")
    return b


def is_personal_guide_path(src_path: str) -> bool:
    """True when a (possibly absolute) path points inside 07_Resource/Personal."""
    parts = [p for p in src_path.replace("\\", "/").split("/") if p not in ("", ".")]
    return any(
        parts[i] == "07_Resource" and parts[i + 1] == "Personal"
        for i in range(len(parts) - 1)
    )


def read_guide_frontmatter_status(rel_path: str, vault: Path) -> str:
    """Read `status` (active|dormant|archived) from a guide's frontmatter; default active."""
    try:
        fp = safe_resolve_under(vault, rel_path)
    except (ValueError, OSError):
        return "active"
    if not fp.is_file():
        return "active"
    try:
        lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return "active"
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
    """Return the nearest H2/H3/H4 heading above a block anchor (None when not found)."""
    try:
        fp = safe_resolve_under(vault, rel_path)
    except (ValueError, OSError):
        return None
    if not fp.is_file():
        return None
    bid = block_id.lstrip("^")
    current: Optional[str] = None
    try:
        text = fp.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    for line in text.splitlines():
        m = re.match(r"^(#{2,4})\s+(.+?)\s*$", line)
        if m:
            current = m.group(2).strip()
            continue
        if re.search(rf"(?:^|\s)\^{re.escape(bid)}(?:\s|$)", line):
            return current
    return None


def verify_block_exists_in_file(vault: Path, rel_path: str, block_id: str) -> bool:
    try:
        fp = safe_resolve_under(vault, rel_path)
    except (ValueError, OSError):
        return False
    if not fp.is_file():
        return False
    try:
        text = fp.read_text(encoding="utf-8")
    except OSError:
        return False
    pattern = re.compile(rf"(?:^|\s)\^{re.escape(block_id)}(?:\s|$)", re.MULTILINE)
    return bool(pattern.search(text))


def extract_point_source_anchor(
    vault: Path,
    rel_path: str,
    block_id: str,
) -> Optional[Dict[str, str]]:
    """Read-only: derive `sourceAnchor` (block > heading > snippet) for a guide point line."""
    anchor = scan_guides.extract_source_anchor(vault, rel_path, block_id)
    return scan_guides.normalize_source_anchor(anchor)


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


def resolve_orca_cli_command() -> List[str]:
    """Resolve orca-ir-queue CLI command using documented precedence."""
    env_bin = str(os.environ.get("ORCA_IR_QUEUE_BIN") or "").strip()
    if env_bin:
        expanded = str(Path(env_bin).expanduser())
        if expanded.lower().endswith(".js"):
            return ["node", expanded]
        return [expanded]

    local_bin = Path.home() / ".local" / "bin" / "orca-ir-queue"
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        return [str(local_bin)]

    which_bin = shutil.which("orca-ir-queue")
    if which_bin:
        return [which_bin]

    fallback_js = Path.home() / "Developer" / "orca-ir-queue" / "dist" / "cli.js"
    if fallback_js.is_file():
        return ["node", str(fallback_js)]

    raise RuntimeError(
        "orca-ir-queue CLI not found. Set ORCA_IR_QUEUE_BIN, install ~/.local/bin/orca-ir-queue, "
        "add it to PATH, or build ~/Developer/orca-ir-queue/dist/cli.js."
    )


def _format_cli_error(stdout: str, stderr: str, returncode: int) -> str:
    raw = (stderr or stdout or "").strip()
    if raw:
        try:
            payload = json.loads(raw)
            if isinstance(payload, dict):
                code = payload.get("code")
                msg = payload.get("error") or payload.get("message")
                if code and msg:
                    return f"{code}: {msg}"
                if msg:
                    return str(msg)
        except json.JSONDecodeError:
            pass
        return raw
    return f"orca-ir-queue exited with status {returncode}"


def run_orca_cli(
    args: List[str],
    *,
    state_dir: Optional[str] = None,
    timeout: int = CLI_TIMEOUT_SECONDS,
) -> Dict[str, Any]:
    """Execute orca-ir-queue CLI with explicit timeout and return parsed JSON."""
    cmd = resolve_orca_cli_command() + list(args)
    env = os.environ.copy()
    if state_dir:
        env["ORCA_IR_QUEUE_STATE_DIR"] = str(Path(state_dir).expanduser())
    elif env.get("ORCA_IR_QUEUE_STATE_DIR"):
        env["ORCA_IR_QUEUE_STATE_DIR"] = str(Path(env["ORCA_IR_QUEUE_STATE_DIR"]).expanduser())
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"orca-ir-queue timed out after {timeout}s ({' '.join(args)})") from exc
    except OSError as exc:
        raise RuntimeError(f"Failed to execute orca-ir-queue ({' '.join(cmd)}): {exc}") from exc

    if res.returncode != 0:
        raise RuntimeError(_format_cli_error(res.stdout, res.stderr, res.returncode))

    out = (res.stdout or "").strip()
    if not out:
        return {"ok": True}
    try:
        data = json.loads(out)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"orca-ir-queue returned invalid JSON: {out[:200]}") from exc
    if isinstance(data, dict) and data.get("ok") is False:
        raise RuntimeError(_format_cli_error(out, res.stderr, res.returncode))
    return data if isinstance(data, dict) else {"ok": True, "data": data}


def _effective_state_dir(state_dir: Optional[str]) -> Optional[str]:
    if state_dir:
        return str(Path(state_dir).expanduser())
    env_dir = os.environ.get("ORCA_IR_QUEUE_STATE_DIR")
    return str(Path(env_dir).expanduser()) if env_dir else None


def _item_date_key(next_review_at: Any) -> Optional[str]:
    if not next_review_at:
        return None
    s = str(next_review_at).strip()
    return s[:10] if len(s) >= 10 else s


def get_status_report(vault: Path, state_dir: Optional[str] = None) -> Dict[str, Any]:
    data = run_orca_cli(
        ["list", "--source-kind", "guide", "--status", "all", "--json"],
        state_dir=state_dir,
    )
    items = data.get("items") or []
    dedicated_points: List[Dict[str, Any]] = []
    active_bases_by_guide: Dict[str, List[str]] = {}
    active_count = 0
    done_count = 0

    for it in items:
        src_path = str(it.get("sourcePath") or "")
        bid = str(it.get("blockId")).lstrip("^") if it.get("blockId") else None
        kind = str(it.get("guidePointKind") or "base").strip().lower()
        status = str(it.get("status") or "").strip().lower()
        active = status == "active"
        if active:
            active_count += 1
        elif status == "done":
            done_count += 1

        dedicated_points.append(
            {
                "id": it.get("id"),
                "kind": kind,
                "active": active,
                "status": status,
                "priority": it.get("priority"),
                "nextReviewAt": it.get("nextReviewAt"),
                "deferCount": it.get("deferCount", 0),
                "path": src_path,
                "blockId": bid,
                "title": it.get("title"),
                "blockExists": verify_block_exists_in_file(vault, src_path, bid) if (src_path and bid) else False,
                "section": find_block_section(src_path, bid, vault) if (src_path and bid) else None,
            }
        )
        if kind == "base" and active and src_path:
            active_bases_by_guide.setdefault(src_path, []).append(bid or str(it.get("id")))

    wip_violations = {k: v for k, v in active_bases_by_guide.items() if len(v) > 1}
    eff_state = _effective_state_dir(state_dir) or str(Path.home() / ".local" / "state" / "orca-ir-queue")
    return {
        "vault": str(vault),
        "backend": "orca-ir-queue",
        "stateDir": eff_state,
        "activeCount": active_count,
        "doneCount": done_count,
        "dedicatedPoints": dedicated_points,
        "activeBasesByGuide": active_bases_by_guide,
        "baseWipViolations": wip_violations,
    }


def format_status_markdown(rep: Dict[str, Any]) -> str:
    lines = [
        "# orca-ir-queue Guide Reading Points Status (ob-reading-guide)",
        f"- 后端: `{rep['backend']}` (`{rep['stateDir']}`)",
        f"- 阅读点数: 活跃 `{rep['activeCount']}` / 已完成 `{rep['doneCount']}` / 合计 `{len(rep['dedicatedPoints'])}`",
    ]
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


def _run_sync_batch_ops(
    ops: List[Dict[str, Any]],
    *,
    state_dir: Optional[str],
    dry_run: bool,
) -> Dict[str, Any]:
    """Execute one atomic `orca-ir-queue sync-batch` call with a temporary JSON spec."""
    tmp_spec_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", encoding="utf-8", delete=False
        ) as tf:
            json.dump(ops, tf, ensure_ascii=False, indent=2)
            tmp_spec_path = Path(tf.name)
        cli_args = ["sync-batch", "--spec", str(tmp_spec_path), "--json"]
        if dry_run:
            cli_args.append("--dry-run")
        return run_orca_cli(cli_args, state_dir=state_dir)
    finally:
        if tmp_spec_path and tmp_spec_path.exists():
            tmp_spec_path.unlink()


def _format_done_entry(item: Dict[str, Any], default_reason: str) -> Dict[str, Any]:
    return {
        "pointId": item.get("id"),
        "path": item.get("sourcePath"),
        "blockId": str(item.get("blockId")).lstrip("^") if item.get("blockId") else None,
        "title": item.get("title"),
        "doneReason": item.get("doneReason") or default_reason,
    }


def _format_reschedule_entry(item: Dict[str, Any], reason: Optional[str]) -> Dict[str, Any]:
    return {
        "pointId": item.get("id"),
        "path": item.get("sourcePath"),
        "blockId": str(item.get("blockId")).lstrip("^") if item.get("blockId") else None,
        "title": item.get("title"),
        "status": item.get("status"),
        "priority": item.get("priority"),
        "nextReviewAt": item.get("nextReviewAt"),
        "scheduleDate": _item_date_key(item.get("nextReviewAt")),
        "intervalDays": item.get("intervalDays"),
        "deferCount": item.get("deferCount", 0),
        "reason": item.get("rescheduleReason") or (str(reason).strip() if reason else None),
    }


def _validate_reschedule_when(
    days: Optional[int],
    schedule_date: Optional[str],
    today: Optional[str],
) -> Tuple[Optional[int], Optional[str]]:
    if days is not None and schedule_date is not None:
        raise ValueError("Specify either `days` or `scheduleDate`, not both.")
    if schedule_date is not None:
        return None, parse_date_key(schedule_date)
    eff_days = 2 if days is None else days
    if not isinstance(eff_days, int) or isinstance(eff_days, bool) or eff_days < 1:
        raise ValueError(f"--days must be a positive integer (>= 1); got `{eff_days!r}`")
    if today is not None:
        base_date = parse_date_key(today)
        return None, date_key_add_days(base_date, eff_days)
    return eff_days, None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Manage orca-ir-queue reading points for ob-reading-guide.")
    p.add_argument("--vault", default=str(DEFAULT_VAULT), help="Obsidian vault root path.")
    p.add_argument("--state-dir", default=None, help="Optional ORCA_IR_QUEUE_STATE_DIR override.")
    sub = p.add_subparsers(dest="command", required=True)

    p_st = sub.add_parser("status", help="Show guide reading-point status from orca-ir-queue.")
    p_st.add_argument("--json", action="store_true")

    p_ab = sub.add_parser("add-base", help="Add/update a cold-start base block reading point (enforces per-guide WIP=1).")
    p_ab.add_argument("--guide", required=True, help="Target reading guide filename, path, or keyword.")
    p_ab.add_argument("--block-id", required=True, help="Obsidian block ID (e.g., IR-xxxxxxxx).")
    p_ab.add_argument("--title", required=True, help="Reading point title.")
    p_ab.add_argument("--priority", type=int, default=DEFAULT_BASE_PRIORITY)
    p_ab.add_argument("--schedule-date", default=None, help="Optional due date YYYY-MM-DD.")
    p_ab.add_argument("--replace", action="store_true", help="Archive existing active base point for this guide first.")
    p_ab.add_argument("--skip-anchor-check", action="store_true", help="Skip checking if ^block-id already exists on disk.")
    p_ab.add_argument("--force", action="store_true", help="Allow adding points to a `status: dormant/archived` guide.")
    p_ab.add_argument("--dry-run", action="store_true")

    p_as = sub.add_parser("add-snag", help="Add/update a daytime blocker block reading point.")
    p_as.add_argument("--guide", required=True, help="Target guide (or daily log) filename, path, or keyword.")
    p_as.add_argument("--block-id", required=True, help="Obsidian block ID (e.g., IR-xxxxxxxx).")
    p_as.add_argument("--title", required=True, help="Reading point title.")
    p_as.add_argument("--priority", type=int, default=DEFAULT_SNAG_PRIORITY)
    p_as.add_argument("--schedule-date", default=None, help="Optional due date YYYY-MM-DD.")
    p_as.add_argument("--skip-anchor-check", action="store_true")
    p_as.add_argument("--force", action="store_true", help="Allow adding points to a `status: dormant/archived` guide.")
    p_as.add_argument("--dry-run", action="store_true")

    p_dn = sub.add_parser("done", help="Mark a block reading point completed/archived.")
    dn_group = p_dn.add_mutually_exclusive_group(required=True)
    dn_group.add_argument("--block-id", help="Obsidian block ID of the reading point.")
    dn_group.add_argument("--guide", help="Archive every active reading point of this guide (for dormant pausing).")
    p_dn.add_argument("--reason", choices=("completed", "archived"), default="completed")
    p_dn.add_argument("--no-reload", action="store_true", help="Accepted for backward compatibility; no-op.")
    p_dn.add_argument("--dry-run", action="store_true")

    p_rs = sub.add_parser("reschedule", help="Defer an active block reading point without changing priority or status.")
    p_rs.add_argument("--block-id", required=True, help="Obsidian block ID of the reading point.")
    rs_when = p_rs.add_mutually_exclusive_group()
    rs_when.add_argument("--days", type=int, help="Positive integer days to defer (default: 2).")
    rs_when.add_argument("--schedule-date", help="Explicit target date YYYY-MM-DD.")
    p_rs.add_argument("--today", default=None, help="Optional base local date YYYY-MM-DD for deterministic --days.")
    p_rs.add_argument("--reason", help="Optional note recorded in rescheduleReason.")
    p_rs.add_argument("--no-reload", action="store_true", help="Accepted for backward compatibility; no-op.")
    p_rs.add_argument("--dry-run", action="store_true")

    p_sb = sub.add_parser("sync-batch", help="Apply a JSON batch plan via one atomic orca-ir-queue sync-batch call.")
    p_sb.add_argument("--spec", required=True, help="Path to JSON batch specification.")
    p_sb.add_argument("--skip-anchor-check", action="store_true", help="Use during dry-run before markdown anchors are written.")
    p_sb.add_argument("--no-reload", action="store_true", help="Accepted for backward compatibility; no-op.")
    p_sb.add_argument("--dry-run", action="store_true")

    p_gid = sub.add_parser("gen-id", help="Generate one or more fresh IR-xxxxxxxx block IDs.")
    p_gid.add_argument("--count", type=int, default=1)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    vault = Path(args.vault).expanduser().resolve()
    state_dir = _effective_state_dir(args.state_dir)

    try:
        if args.command == "gen-id":
            for _ in range(max(1, args.count)):
                print(generate_block_id())
            return 0

        if args.command == "status":
            rep = get_status_report(vault, state_dir=state_dir)
            if args.json:
                print(json.dumps(rep, ensure_ascii=False, indent=2))
            else:
                print(format_status_markdown(rep))
            return 0

        if args.command in ("add-base", "add-snag"):
            rel_path = resolve_guide_rel_path(args.guide, vault)
            bid = normalize_block_id(args.block_id)
            kind = "base" if args.command == "add-base" else "snag"
            guide_status = assert_guide_activatable(rel_path, vault, force=bool(args.force))
            if not args.skip_anchor_check and not verify_block_exists_in_file(vault, rel_path, bid):
                raise ValueError(f"Block anchor `^{bid}` not found in `{rel_path}`")

            inp: Dict[str, Any] = {
                "kind": "input",
                "sourceKind": "guide",
                "sourceRoot": "vault",
                "sourcePath": rel_path,
                "blockId": bid,
                "guidePointKind": kind,
                "status": "active",
                "doneReason": None,
                "priority": int(args.priority),
                "title": str(args.title),
            }
            anchor = extract_point_source_anchor(vault, rel_path, bid)
            if anchor:
                inp["sourceAnchor"] = anchor
            if args.schedule_date:
                inp["nextReviewAt"] = parse_date_key(args.schedule_date)
            batch_ops = [
                {
                    "op": "upsert",
                    "input": inp,
                    "replaceActiveBase": bool(kind == "base" and getattr(args, "replace", False)),
                }
            ]
            batch_resp = _run_sync_batch_ops(batch_ops, state_dir=state_dir, dry_run=bool(args.dry_run))
            results = batch_resp.get("results") or []
            res_entry = results[0] if results else {}
            item = res_entry.get("item") or {}
            action = "updated" if res_entry.get("upserted") else "created"
            info: Dict[str, Any] = {
                "action": action,
                "pointId": item.get("id"),
                "kind": kind,
                "path": rel_path,
                "blockId": bid,
                "title": item.get("title", args.title),
                "priority": item.get("priority", int(args.priority)),
                "sourceAnchor": item.get("sourceAnchor", anchor),
                "archivedPreviousBase": list(res_entry.get("archivedBaseIds") or []),
                "guideStatus": guide_status,
            }
            section = find_block_section(rel_path, bid, vault)
            info["section"] = section
            if (
                is_personal_guide_path(rel_path)
                and section
                and not section_matches_kind(section, kind)
            ):
                expected = "2.1 冷启动底座 / 0.3 冷启动最小底座" if kind == "base" else "2.2 白天卡点队列 / 4.3 白天卡点捕获队列"
                info["sectionWarning"] = (
                    f"block `^{bid}` sits in section `{section}`; "
                    f"expected a {kind} section ({expected})"
                )
            print(
                json.dumps(
                    {
                        "result": info,
                        "commit": {"dryRun": bool(args.dry_run), "backend": "orca-ir-queue"},
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command == "done":
            cli_args = ["done", "--reason", args.reason, "--json"]
            if args.guide:
                rel_path = resolve_guide_rel_path(args.guide, vault)
                cli_args.extend(["--source-path", rel_path])
            else:
                bid = normalize_block_id(args.block_id)
                cli_args.extend(["--block-id", bid])
                rel_path = None
            if args.dry_run:
                cli_args.append("--dry-run")

            resp = run_orca_cli(cli_args, state_dir=state_dir)
            raw_items = resp.get("items")
            if raw_items is None:
                items = [resp["item"]] if resp.get("item") else []
            else:
                items = raw_items
            if args.guide:
                info: Dict[str, Any] = {
                    "completed": [_format_done_entry(it, args.reason) for it in items],
                    "path": rel_path,
                }
            else:
                info = {"completed": [_format_done_entry(it, args.reason) for it in items]}

            print(
                json.dumps(
                    {
                        "result": info,
                        "commit": {"dryRun": bool(args.dry_run), "backend": "orca-ir-queue"},
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command == "reschedule":
            bid = normalize_block_id(args.block_id)
            days_arg, date_arg = _validate_reschedule_when(args.days, args.schedule_date, args.today)
            cli_args = ["reschedule", "--block-id", bid, "--json"]
            if date_arg is not None:
                cli_args.extend(["--date", date_arg])
            else:
                cli_args.extend(["--days", str(days_arg)])
            if args.reason:
                cli_args.extend(["--reason", str(args.reason).strip()])
            if args.dry_run:
                cli_args.append("--dry-run")

            resp = run_orca_cli(cli_args, state_dir=state_dir)
            item = resp.get("item") or {}
            info = _format_reschedule_entry(item, args.reason)
            print(
                json.dumps(
                    {
                        "result": info,
                        "commit": {"dryRun": bool(args.dry_run), "backend": "orca-ir-queue"},
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.command == "sync-batch":
            spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
            if not isinstance(spec, dict):
                raise ValueError("sync-batch spec must be a JSON object")

            ops: List[Dict[str, Any]] = []
            op_meta: List[Tuple[str, Dict[str, Any]]] = []

            for item in spec.get("done", []):
                reason = str(item.get("reason") or "completed")
                if item.get("blockId"):
                    bid = normalize_block_id(item["blockId"])
                    ops.append({"op": "done", "blockId": bid, "reason": reason})
                elif item.get("guide"):
                    rel_path = resolve_guide_rel_path(item["guide"], vault)
                    ops.append({"op": "done", "sourcePath": rel_path, "reason": reason})
                else:
                    raise ValueError("Each done[] entry requires blockId or guide")
                op_meta.append(("done", {"reason": reason}))

            for item in spec.get("reschedule", []):
                bid = normalize_block_id(item["blockId"])
                days_arg, date_arg = _validate_reschedule_when(
                    item.get("days"),
                    item.get("scheduleDate"),
                    item.get("today"),
                )
                op_obj: Dict[str, Any] = {"op": "reschedule", "blockId": bid}
                if date_arg is not None:
                    op_obj["date"] = date_arg
                else:
                    op_obj["days"] = days_arg
                clean_reason = str(item.get("reason") or "").strip()
                if clean_reason:
                    op_obj["reason"] = clean_reason
                ops.append(op_obj)
                op_meta.append(("reschedule", {"reason": clean_reason or None}))

            for item in spec.get("upsert", []):
                rel_path = resolve_guide_rel_path(item["guide"], vault)
                kind = str(item.get("kind") or "").strip().lower()
                if kind not in ("base", "snag"):
                    raise ValueError(f"Invalid guide point kind `{kind}`; expected base or snag")
                bid = normalize_block_id(item["blockId"])
                guide_status = assert_guide_activatable(rel_path, vault, force=bool(item.get("force", False)))
                if not args.skip_anchor_check and not verify_block_exists_in_file(vault, rel_path, bid):
                    raise ValueError(f"Block anchor `^{bid}` not found in `{rel_path}`")
                default_prio = DEFAULT_BASE_PRIORITY if kind == "base" else DEFAULT_SNAG_PRIORITY
                inp: Dict[str, Any] = {
                    "kind": "input",
                    "sourceKind": "guide",
                    "sourceRoot": "vault",
                    "sourcePath": rel_path,
                    "blockId": bid,
                    "guidePointKind": kind,
                    "status": "active",
                    "doneReason": None,
                    "priority": int(item.get("priority", default_prio)),
                    "title": str(item["title"]),
                }
                if item.get("sourceAnchor") is not None:
                    anchor = scan_guides.normalize_source_anchor(item.get("sourceAnchor"))
                    if anchor is None:
                        raise ValueError(
                            "Invalid sourceAnchor; expected {kind: block|heading|snippet, value: <text>}"
                        )
                else:
                    anchor = extract_point_source_anchor(vault, rel_path, bid)
                if anchor:
                    inp["sourceAnchor"] = anchor
                if item.get("scheduleDate"):
                    inp["nextReviewAt"] = parse_date_key(item["scheduleDate"])
                ops.append(
                    {
                        "op": "upsert",
                        "input": inp,
                        "replaceActiveBase": bool(kind == "base" and item.get("replace", False)),
                    }
                )
                op_meta.append(
                    (
                        "upsert",
                        {
                            "guideStatus": guide_status,
                            "kind": kind,
                            "path": rel_path,
                            "blockId": bid,
                            "sourceAnchor": anchor,
                        },
                    )
                )

            if not ops:
                print(
                    json.dumps(
                        {
                            "completed": [],
                            "rescheduled": [],
                            "upserted": [],
                            "commit": {"dryRun": bool(args.dry_run), "backend": "orca-ir-queue", "opCount": 0},
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return 0

            resp = _run_sync_batch_ops(ops, state_dir=state_dir, dry_run=bool(args.dry_run))

            completions: List[Dict[str, Any]] = []
            rescheduled: List[Dict[str, Any]] = []
            upserts: List[Dict[str, Any]] = []
            for res_item, (tag, meta) in zip(resp.get("results") or [], op_meta):
                if tag == "done":
                    items = res_item.get("items") or ([res_item["item"]] if res_item.get("item") else [])
                    completions.append({"completed": [_format_done_entry(it, meta["reason"]) for it in items]})
                elif tag == "reschedule":
                    rescheduled.append(_format_reschedule_entry(res_item.get("item") or {}, meta["reason"]))
                elif tag == "upsert":
                    it = res_item.get("item") or {}
                    upserts.append(
                        {
                            "action": "updated" if res_item.get("upserted") else "created",
                            "pointId": it.get("id"),
                            "kind": meta["kind"],
                            "path": meta["path"],
                            "blockId": meta["blockId"],
                            "title": it.get("title"),
                            "priority": it.get("priority"),
                            "sourceAnchor": it.get("sourceAnchor", meta.get("sourceAnchor")),
                            "archivedPreviousBase": list(res_item.get("archivedBaseIds") or []),
                            "guideStatus": meta["guideStatus"],
                        }
                    )

            print(
                json.dumps(
                    {
                        "completed": completions,
                        "rescheduled": rescheduled,
                        "upserted": upserts,
                        "commit": {
                            "dryRun": bool(args.dry_run),
                            "backend": "orca-ir-queue",
                            "opCount": len(ops),
                        },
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
