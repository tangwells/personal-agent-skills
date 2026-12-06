#!/usr/bin/env python3
"""Read-only deterministic audit script for Obsidian multi-Area governance."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})$")
WIKILINK_RE = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]")
DECISION_LINE_RE = re.compile(r"^\s*-\s*(\d{4}-\d{2}-\d{2})\s*\|\s*([^|]+?)\s*\|\s*(.+?)\s*$")


def strip_quotes(val: str) -> str:
    val = val.strip()
    if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
        return val[1:-1].strip()
    return val


def parse_inline_list(val: str) -> List[str]:
    inner = val.strip()[1:-1].strip()
    if not inner:
        return []
    items: List[str] = []
    for part in inner.split(","):
        cleaned = strip_quotes(part)
        if cleaned:
            items.append(cleaned)
    return items


def parse_frontmatter(text: str) -> Tuple[Dict[str, Any], str]:
    """Parse YAML frontmatter using Python stdlib only."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text

    end_idx: Optional[int] = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, text

    fm_lines = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1 :])
    data: Dict[str, Any] = {}
    current_list_key: Optional[str] = None
    seen_list_keys: set = set()

    for raw in fm_lines:
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        if re.match(r"^\s*-\s+", raw) and current_list_key is not None:
            item = re.sub(r"^\s*-\s+", "", raw)
            item = strip_quotes(item)
            seen_list_keys.add(current_list_key)
            if item:
                data[current_list_key].append(item)
            continue

        if ":" in raw and not raw.startswith((" ", "\t")):
            key, rest = raw.split(":", 1)
            key = key.strip()
            rest = rest.strip()
            current_list_key = None
            if rest == "":
                # Could be empty scalar or start of a list; track seen_list_keys
                data[key] = []
                current_list_key = key
            elif rest.startswith("[") and rest.endswith("]"):
                data[key] = parse_inline_list(rest)
                seen_list_keys.add(key)
            else:
                data[key] = strip_quotes(rest)
        else:
            current_list_key = None

    # Normalize empty keys that had no list items and were not explicit [] to ""
    for k, v in list(data.items()):
        if v == [] and k not in seen_list_keys:
            data[k] = ""

    return data, body


def normalize_area_tag(tag: str) -> Optional[str]:
    t = strip_quotes(tag).lstrip("#")
    if t.startswith("Area/"):
        return t
    return None


def parse_date(val: Any) -> Optional[dt.date]:
    if not val or isinstance(val, list):
        return None
    m = DATE_RE.match(str(val).strip())
    if not m:
        return None
    try:
        return dt.date.fromisoformat(m.group(1))
    except ValueError:
        return None


def parse_int(val: Any, default: int) -> int:
    if val is None or val == "" or isinstance(val, list):
        return default
    try:
        return int(str(val).strip())
    except ValueError:
        return default


def extract_wikilink_stems(values: Any) -> List[str]:
    if not values:
        return []
    if isinstance(values, str):
        values = [values]
    stems: List[str] = []
    for item in values:
        for m in WIKILINK_RE.finditer(str(item)):
            target = m.group(1).strip()
            stem = Path(target).stem
            if stem:
                stems.append(stem)
    return stems


def quarter_label(d: dt.date) -> str:
    q = (d.month - 1) // 3 + 1
    return f"{d.year}Q{q}"


def parse_decision_log(body: str) -> List[Dict[str, Any]]:
    in_section = False
    entries: List[Dict[str, Any]] = []
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            in_section = stripped == "## 签核与决策日志"
            continue
        if in_section:
            m = DECISION_LINE_RE.match(line)
            if m:
                d = parse_date(m.group(1))
                if d:
                    entries.append({
                        "date": d.isoformat(),
                        "quarter": quarter_label(d),
                        "action": m.group(2).strip(),
                        "summary": m.group(3).strip(),
                    })
    return entries


def collect_area_pages(area_root: Path) -> Dict[str, Dict[str, Any]]:
    areas: Dict[str, Dict[str, Any]] = {}
    if not area_root.exists():
        return areas

    for md in sorted(area_root.rglob("*.md")):
        text = md.read_text(encoding="utf-8")
        fm, _ = parse_frontmatter(text)
        if fm.get("doc_type") == "baseline":
            continue
        area_id = str(fm.get("area_id") or md.stem).strip()
        status = str(fm.get("status") or "active").strip()
        if status in ("archived", "merged"):
            continue
        aliases = fm.get("aliases") if isinstance(fm.get("aliases"), list) else []
        tags = fm.get("tags") if isinstance(fm.get("tags"), list) else []
        area_tags = []
        for candidate in list(aliases) + list(tags):
            norm = normalize_area_tag(str(candidate))
            if norm and norm not in area_tags:
                area_tags.append(norm)
        if fm.get("type") == "area" or area_tags:
            areas[area_id] = {
                "area_id": area_id,
                "path": str(md),
                "area_tags": area_tags,
                "status": status,
            }
    return areas


def collect_baselines(area_root: Path, today: dt.date) -> List[Dict[str, Any]]:
    baselines: List[Dict[str, Any]] = []
    if not area_root.exists():
        return baselines

    for md in sorted(area_root.rglob("*.md")):
        text = md.read_text(encoding="utf-8")
        fm, body = parse_frontmatter(text)
        if fm.get("doc_type") != "baseline":
            continue
        status = str(fm.get("status") or "active").strip()
        if status in ("archived", "merged"):
            continue

        area_id = str(fm.get("area") or md.parent.name).strip()
        cycle = parse_int(fm.get("review_cycle_days"), 90)
        human_dt = parse_date(fm.get("human_verified_at"))
        ai_dt = parse_date(fm.get("ai_last_scanned_at"))

        days_since = (today - human_dt).days if human_dt else None
        if days_since is None:
            light = "yellow"
            reason = "缺少 human_verified_at"
        elif days_since >= cycle * 2:
            light = "red"
            reason = f"超期 {days_since} 天（≥ 2×{cycle} 天红灯阈值）"
        elif days_since >= cycle:
            light = "yellow"
            reason = f"超期 {days_since} 天（≥ {cycle} 天黄灯阈值）"
        else:
            light = "green"
            reason = "正常"

        pseudo_active = bool(ai_dt and (human_dt is None or ai_dt > human_dt))
        tags = fm.get("tags") if isinstance(fm.get("tags"), list) else []
        area_tags = [t for t in (normalize_area_tag(str(x)) for x in tags) if t]

        baselines.append({
            "stem": md.stem,
            "path": str(md),
            "area": area_id,
            "area_tags": area_tags,
            "baseline_kind": str(fm.get("baseline_kind") or "capability"),
            "status": status,
            "review_cycle_days": cycle,
            "human_verified_at": human_dt.isoformat() if human_dt else None,
            "ai_last_scanned_at": ai_dt.isoformat() if ai_dt else None,
            "days_since_human": days_since,
            "light": light,
            "reason": reason,
            "pseudo_active": pseudo_active,
            "depends_on": extract_wikilink_stems(fm.get("depends_on")),
            "decisions": parse_decision_log(body),
        })
    return baselines


def collect_writeback_issues(
    vault: Path,
    baselines: List[Dict[str, Any]],
    areas: Dict[str, Dict[str, Any]],
    today: dt.date,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    # Map Area/xxx tag -> max human_verified_at among active baselines
    tag_to_area_ids: Dict[str, List[str]] = {}
    for aid, info in areas.items():
        for t in info["area_tags"]:
            tag_to_area_ids.setdefault(t, []).append(aid)
    for b in baselines:
        for t in b["area_tags"]:
            if b["area"] not in tag_to_area_ids.get(t, []):
                tag_to_area_ids.setdefault(t, []).append(b["area"])

    area_max_verified: Dict[str, Optional[dt.date]] = {}
    for b in baselines:
        d = parse_date(b["human_verified_at"])
        if d:
            prev = area_max_verified.get(b["area"])
            if prev is None or d > prev:
                area_max_verified[b["area"]] = d

    issues: List[Dict[str, Any]] = []
    used_area_tags: set = set()

    # 1. Projects
    proj_dir = vault / "04_Project"
    if proj_dir.exists():
        for md in sorted(proj_dir.glob("*.md")):
            fm, _ = parse_frontmatter(md.read_text(encoding="utf-8"))
            tags = fm.get("tags") if isinstance(fm.get("tags"), list) else []
            norm_tags = [str(t).lstrip("#").strip() for t in tags]
            area_tags = [t for t in (normalize_area_tag(x) for x in norm_tags) if t]
            used_area_tags.update(area_tags)

            if "done" not in [t.lower() for t in norm_tags]:
                continue
            if str(fm.get("baseline_writeback") or "").strip().lower() in ("exempt", "done"):
                continue
            if not area_tags:
                continue

            close_dt = parse_date(fm.get("结束时间"))
            if not close_dt:
                issues.append({
                    "source_type": "project",
                    "id": md.stem,
                    "path": str(md),
                    "area_tags": area_tags,
                    "close_date": None,
                    "days_since_close": None,
                    "severity": "yellow",
                    "reason": "#done 项目缺少 结束时间，无法校验基线回写",
                })
                continue

            days_closed = (today - close_dt).days
            if days_closed <= 7:
                continue

            for t in area_tags:
                mapped_areas = tag_to_area_ids.get(t, [])
                if not mapped_areas:
                    continue
                for aid in mapped_areas:
                    max_v = area_max_verified.get(aid)
                    if max_v is None or max_v < close_dt:
                        issues.append({
                            "source_type": "project",
                            "id": md.stem,
                            "path": str(md),
                            "area": aid,
                            "area_tag": t,
                            "close_date": close_dt.isoformat(),
                            "days_since_close": days_closed,
                            "area_last_verified": max_v.isoformat() if max_v else None,
                            "severity": "red",
                            "reason": f"项目已结案 {days_closed} 天（{close_dt}），但 {aid} 基线签核停留在 {max_v or '无'}",
                        })

    # 2. Hypotheses
    hyp_dir = vault / "08_假设"
    if hyp_dir.exists():
        for md in sorted(hyp_dir.glob("*.md")):
            fm, _ = parse_frontmatter(md.read_text(encoding="utf-8"))
            tags = fm.get("tags") if isinstance(fm.get("tags"), list) else []
            area_tags = [t for t in (normalize_area_tag(str(x)) for x in tags) if t]
            used_area_tags.update(area_tags)

            state = str(fm.get("状态") or "").strip()
            if state not in ("成立", "被证伪"):
                continue
            if str(fm.get("baseline_writeback") or "").strip().lower() in ("exempt", "done"):
                continue
            if not area_tags:
                continue

            close_dt = parse_date(fm.get("更新"))
            if not close_dt:
                continue
            days_closed = (today - close_dt).days
            if days_closed <= 7:
                continue

            for t in area_tags:
                mapped_areas = tag_to_area_ids.get(t, [])
                for aid in mapped_areas:
                    max_v = area_max_verified.get(aid)
                    if max_v is None or max_v < close_dt:
                        issues.append({
                            "source_type": "hypothesis",
                            "id": md.stem,
                            "path": str(md),
                            "area": aid,
                            "area_tag": t,
                            "state": state,
                            "close_date": close_dt.isoformat(),
                            "days_since_close": days_closed,
                            "area_last_verified": max_v.isoformat() if max_v else None,
                            "severity": "red",
                            "reason": f"假设已「{state}」{days_closed} 天（{close_dt}），但 {aid} 基线签核停留在 {max_v or '无'}",
                        })

    # Also check 05_Study for orphan Area/* tags
    study_dir = vault / "05_Study"
    if study_dir.exists():
        for md in sorted(study_dir.glob("*.md")):
            fm, _ = parse_frontmatter(md.read_text(encoding="utf-8"))
            tags = fm.get("tags") if isinstance(fm.get("tags"), list) else []
            for x in tags:
                norm = normalize_area_tag(str(x))
                if norm:
                    used_area_tags.add(norm)

    orphan_tags = sorted(t for t in used_area_tags if t not in tag_to_area_ids)
    return issues, orphan_tags


def collect_cross_area_candidates(
    baselines: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    by_stem = {b["stem"]: b for b in baselines}
    candidates: List[Dict[str, Any]] = []
    broken: List[Dict[str, Any]] = []
    for down in baselines:
        down_dt = parse_date(down["human_verified_at"])
        for up_stem in down["depends_on"]:
            up = by_stem.get(up_stem)
            if not up:
                broken.append({
                    "downstream_area": down["area"],
                    "downstream_stem": down["stem"],
                    "downstream_path": down["path"],
                    "missing_upstream": up_stem,
                })
                continue
            up_dt = parse_date(up["human_verified_at"])
            if up_dt and (down_dt is None or up_dt > down_dt):
                candidates.append({
                    "upstream_area": up["area"],
                    "upstream_stem": up["stem"],
                    "upstream_path": up["path"],
                    "upstream_verified_at": up_dt.isoformat(),
                    "downstream_area": down["area"],
                    "downstream_stem": down["stem"],
                    "downstream_path": down["path"],
                    "downstream_verified_at": down_dt.isoformat() if down_dt else None,
                })
    return candidates, broken


def aggregate_quarterly_stats(
    areas: Dict[str, Dict[str, Any]],
    baselines: List[Dict[str, Any]],
    today: dt.date,
) -> List[Dict[str, Any]]:
    cutoff_90 = today - dt.timedelta(days=90)
    stats: Dict[str, Dict[str, Any]] = {}
    for aid in sorted(set(areas.keys()) | {b["area"] for b in baselines}):
        stats[aid] = {
            "area": aid,
            "decisions_90d": 0,
            "quarters": {},
            "latest_human_verified_at": None,
        }

    for b in baselines:
        aid = b["area"]
        v = b["human_verified_at"]
        if v and (stats[aid]["latest_human_verified_at"] is None or v > stats[aid]["latest_human_verified_at"]):
            stats[aid]["latest_human_verified_at"] = v
        for entry in b["decisions"]:
            d = parse_date(entry["date"])
            if not d:
                continue
            if d >= cutoff_90:
                stats[aid]["decisions_90d"] += 1
            q = entry["quarter"]
            stats[aid]["quarters"][q] = stats[aid]["quarters"].get(q, 0) + 1

    return [stats[k] for k in sorted(stats.keys())]


def run_audit(vault: Path, mode: str, today: dt.date) -> Dict[str, Any]:
    area_root = vault / "03_Area"
    areas = collect_area_pages(area_root)
    baselines = collect_baselines(area_root, today)

    areas_with_baselines = {b["area"] for b in baselines}
    missing_baseline_areas = sorted(aid for aid in areas if aid not in areas_with_baselines)

    writeback_issues, orphan_tags = collect_writeback_issues(vault, baselines, areas, today)
    cross_area_candidates, broken_depends_on = collect_cross_area_candidates(baselines)
    quarterly_stats = aggregate_quarterly_stats(areas, baselines, today)

    flagged_areas = set()
    staleness_alerts = []
    pseudo_active_alerts = []

    for b in baselines:
        if b["pseudo_active"]:
            pseudo_active_alerts.append(b)
            flagged_areas.add(b["area"])
        if b["light"] in ("yellow", "red"):
            staleness_alerts.append(b)
            if mode in ("monthly", "quarterly"):
                flagged_areas.add(b["area"])

    for w in writeback_issues:
        if w.get("area"):
            flagged_areas.add(w["area"])
    for c in cross_area_candidates:
        flagged_areas.add(c["downstream_area"])
    for br in broken_depends_on:
        flagged_areas.add(br["downstream_area"])
    for aid in missing_baseline_areas:
        flagged_areas.add(aid)

    all_area_ids = sorted(set(areas.keys()) | areas_with_baselines)
    green_areas = [aid for aid in all_area_ids if aid not in flagged_areas]

    return {
        "scan_date": today.isoformat(),
        "mode": mode,
        "total_areas": len(all_area_ids),
        "total_baselines": len(baselines),
        "green_areas": green_areas,
        "missing_baseline_areas": missing_baseline_areas,
        "orphan_area_tags": orphan_tags,
        "staleness_alerts": staleness_alerts,
        "pseudo_active_alerts": pseudo_active_alerts,
        "writeback_issues": writeback_issues,
        "cross_area_candidates": cross_area_candidates,
        "broken_depends_on": broken_depends_on,
        "quarterly_stats": quarterly_stats,
    }


def render_markdown(report: Dict[str, Any]) -> str:
    mode = report["mode"]
    scan_date = report["scan_date"]
    lines: List[str] = [
        f"### Area 巡检简报（{mode} · {scan_date}）",
        "",
    ]

    green = report["green_areas"]
    lines.append(f"- **🟢 绿灯静音**：{len(green)}/{report['total_areas']} 个领域基线正常（{', '.join(green) if green else '无'}）。")

    if report["missing_baseline_areas"]:
        lines.append(f"- **🟡 缺少活基线**：{', '.join(report['missing_baseline_areas'])}")
    if report["orphan_area_tags"]:
        lines.append(f"- **🟡 孤儿 Area 标签（无对应活跃 Area）**：{', '.join(report['orphan_area_tags'])}")

    if report["writeback_issues"]:
        lines.append("")
        lines.append("#### 🔴 结案未回写拦截")
        for w in report["writeback_issues"]:
            lines.append(f"- `{w['id']}`（{w['source_type']}）：{w['reason']}")

    if report["cross_area_candidates"]:
        lines.append("")
        lines.append("#### 🔀 跨 Area 联动候选（待 AI 语义复核）")
        for c in report["cross_area_candidates"]:
            lines.append(
                f"- `{c['upstream_stem']}`（{c['upstream_verified_at']}）→ `{c['downstream_stem']}`（{c['downstream_verified_at'] or '未签核'}）"
            )

    if report["broken_depends_on"]:
        lines.append("")
        lines.append("#### 🟡 跨 Area 依赖断链")
        for br in report["broken_depends_on"]:
            lines.append(
                f"- `{br['downstream_stem']}`（{br['downstream_area']}）依赖的 `{br['missing_upstream']}` 不存在或已归档"
            )

    if report["pseudo_active_alerts"]:
        lines.append("")
        lines.append("#### ⚠️ 伪活跃预警（AI 改动待人签核）")
        for b in report["pseudo_active_alerts"]:
            lines.append(
                f"- `{b['stem']}`（{b['area']}）：AI 改动日 `{b['ai_last_scanned_at']}` 晚于人类签核日 `{b['human_verified_at'] or '无'}`"
            )

    if mode in ("monthly", "quarterly") and report["staleness_alerts"]:
        lines.append("")
        lines.append("#### 🕒 超期与熔断清单")
        for b in report["staleness_alerts"]:
            badge = "🔴 红灯熔断" if b["light"] == "red" else "🟡 黄灯观察"
            lines.append(f"- {badge} `{b['stem']}`（{b['area']}）：{b['reason']}")

    if mode == "quarterly":
        lines.append("")
        lines.append("#### 📊 季度人类决策活跃度")
        lines.append("| 领域 | 近90天决策次数 | 最近签核日 | 季度分布 |")
        lines.append("| --- | --- | --- | --- |")
        for row in report["quarterly_stats"]:
            q_str = ", ".join(f"{k}:{v}" for k, v in sorted(row["quarters"].items())) or "—"
            lines.append(
                f"| {row['area']} | {row['decisions_90d']} | {row['latest_human_verified_at'] or '—'} | {q_str} |"
            )

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only Obsidian multi-Area audit")
    parser.add_argument("--vault", default=".", help="Path to Obsidian vault root")
    parser.add_argument("--mode", choices=["weekly", "monthly", "quarterly"], default="weekly")
    parser.add_argument("--today", default=None, help="Override today date (YYYY-MM-DD)")
    parser.add_argument("--json", action="store_true", help="Output raw JSON report")
    args = parser.parse_args()

    vault = Path(args.vault).expanduser().resolve()
    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()

    report = run_audit(vault, args.mode, today)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
