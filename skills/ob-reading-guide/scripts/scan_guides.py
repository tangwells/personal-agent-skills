#!/usr/bin/env python3
"""Read-only index, search, and checklist extractor for Obsidian reading guides."""

from __future__ import annotations

import argparse
import json
import re
import sys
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
DEFAULT_GUIDES_REL = Path("07_Resource") / "Personal"

HEADING_RE = re.compile(r"^(#{2,4})\s+(.+?)\s*$")
CHECKBOX_RE = re.compile(r"^\s*(?:>\s*)*-\s*\[([ xX])\]\s*(.+?)\s*$")
MN_LINK_RE = re.compile(r"marginnote4app://note/[A-Za-z0-9-]+")
DATE_PREFIX_RE = re.compile(r"^\d{8}-")
TABLE_SEP_RE = re.compile(r"^\|\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$")
TOKEN_RE = re.compile(r"[A-Za-z0-9_+-]+|[\u4e00-\u9fff]+")


def strip_quotes(val: str) -> str:
    val = val.strip()
    if len(val) >= 2 and (
        (val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")
    ):
        return val[1:-1].strip()
    return val


def parse_frontmatter(text: str) -> Tuple[Dict[str, Any], str, int]:
    """Parse simple YAML frontmatter using stdlib only.

    Returns (metadata_dict, body_text, body_start_line_1based).
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text, 1

    end_idx: Optional[int] = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, text, 1

    meta: Dict[str, Any] = {}
    current_list_key: Optional[str] = None
    for raw in lines[1:end_idx]:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key is not None:
            meta.setdefault(current_list_key, []).append(strip_quotes(stripped[2:]))
            continue
        if ":" in raw:
            key, val = raw.split(":", 1)
            key = key.strip()
            val = val.strip()
            if not val:
                meta[key] = []
                current_list_key = key
            elif val.startswith("[") and val.endswith("]"):
                inner = val[1:-1].strip()
                meta[key] = (
                    [strip_quotes(p) for p in inner.split(",") if strip_quotes(p)]
                    if inner
                    else []
                )
                current_list_key = None
            else:
                meta[key] = strip_quotes(val)
                current_list_key = None

    body = "\n".join(lines[end_idx + 1 :])
    return meta, body, end_idx + 2


def split_table_row(line: str) -> List[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [cell.strip() for cell in s.split("|")]


def parse_sections(body: str, body_start_line: int) -> List[Dict[str, Any]]:
    """Split markdown body into H2/H3 sections with 1-based line numbers."""
    lines = body.splitlines()
    sections: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    in_code = False

    for offset, line in enumerate(lines):
        lineno = body_start_line + offset
        if line.strip().startswith("```"):
            in_code = not in_code
        if not in_code:
            m = HEADING_RE.match(line)
            if m:
                if current is not None:
                    current["end_line"] = lineno - 1
                    sections.append(current)
                current = {
                    "level": len(m.group(1)),
                    "title": m.group(2).strip(),
                    "start_line": lineno,
                    "end_line": lineno,
                    "lines": [],
                }
                continue
        if current is not None:
            current["lines"].append((lineno, line))

    if current is not None:
        current["end_line"] = body_start_line + len(lines) - 1
        sections.append(current)
    return sections


def extract_tables(section_lines: List[Tuple[int, str]]) -> List[Dict[str, Any]]:
    """Extract markdown tables from a section's (lineno, line) pairs."""
    tables: List[Dict[str, Any]] = []
    i = 0
    n = len(section_lines)
    while i + 1 < n:
        lineno, line = section_lines[i]
        _, next_line = section_lines[i + 1]
        if "|" in line and TABLE_SEP_RE.match(next_line.strip()):
            headers = split_table_row(line)
            rows: List[Dict[str, Any]] = []
            j = i + 2
            while j < n and "|" in section_lines[j][1] and section_lines[j][1].strip().startswith("|"):
                r_line_no, r_line = section_lines[j]
                cells = split_table_row(r_line)
                if any(c for c in cells):
                    rows.append({"line": r_line_no, "cells": cells})
                j += 1
            tables.append({"line": lineno, "headers": headers, "rows": rows})
            i = j
        else:
            i += 1
    return tables


def detect_format(meta: Dict[str, Any], sections: List[Dict[str, Any]]) -> str:
    fmt = str(meta.get("guide_format", "")).strip().lower()
    if fmt in ("architect", "legacy"):
        return fmt
    titles = " ".join(sec["title"] for sec in sections)
    markers = ("支柱一", "支柱二", "支柱三", "架构师认知地图", "卡点捕获队列", "黑盒验收")
    hits = sum(1 for m in markers if m in titles)
    return "architect" if hits >= 2 else "legacy"


def parse_guide(path: Path) -> Dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    meta, body, body_start_line = parse_frontmatter(text)
    sections = parse_sections(body, body_start_line)
    guide_format = detect_format(meta, sections)

    stem_title = DATE_PREFIX_RE.sub("", path.stem)
    title = str(meta.get("title") or stem_title)
    raw_aliases = meta.get("aliases", [])
    aliases = [raw_aliases] if isinstance(raw_aliases, str) else list(raw_aliases)

    done_boxes = 0
    total_boxes = 0
    for line in body.splitlines():
        m = CHECKBOX_RE.match(line)
        if m:
            total_boxes += 1
            if m.group(1).lower() == "x":
                done_boxes += 1

    mn_links = len(MN_LINK_RE.findall(body))

    routing_rows: List[Dict[str, Any]] = []
    pre_checklist: List[Dict[str, Any]] = []
    audit_checklist: List[Dict[str, Any]] = []
    open_snags: List[Dict[str, Any]] = []

    for sec in sections:
        stitle = sec["title"]
        if "支柱一" in stitle or "分类谱系" in stitle or "按需路由" in stitle:
            for tbl in extract_tables(sec["lines"]):
                for row in tbl["rows"]:
                    cells = row["cells"]
                    routing_rows.append(
                        {
                            "line": row["line"],
                            "symptom": cells[0] if len(cells) > 0 else "",
                            "variant": cells[1] if len(cells) > 1 else "",
                            "source": cells[2] if len(cells) > 2 else "",
                            "read_target": cells[3] if len(cells) > 3 else "",
                            "skip": cells[4] if len(cells) > 4 else "",
                        }
                    )
        if sec["level"] >= 3 and ("4.1" in stitle or "开工前" in stitle or "对齐清单" in stitle):
            for lineno, line in sec["lines"]:
                m = CHECKBOX_RE.match(line)
                if m:
                    pre_checklist.append(
                        {"line": lineno, "done": m.group(1).lower() == "x", "text": m.group(2)}
                    )
        if sec["level"] >= 3 and ("4.2" in stitle or "黑盒验收" in stitle or "交付前" in stitle):
            for lineno, line in sec["lines"]:
                m = CHECKBOX_RE.match(line)
                if m:
                    audit_checklist.append(
                        {"line": lineno, "done": m.group(1).lower() == "x", "text": m.group(2)}
                    )
        if sec["level"] >= 3 and ("4.3" in stitle or "卡点捕获" in stitle):
            for tbl in extract_tables(sec["lines"]):
                for row in tbl["rows"]:
                    cells = row["cells"]
                    first = cells[0].strip("* ") if cells else ""
                    if not first or first == "示例":
                        continue
                    snag_text = cells[1] if len(cells) > 1 else ""
                    conclusion = cells[3] if len(cells) > 3 else ""
                    if snag_text:
                        open_snags.append(
                            {
                                "line": row["line"],
                                "date": first,
                                "snag": snag_text,
                                "source": cells[2] if len(cells) > 2 else "",
                                "resolved": bool(conclusion.strip()),
                            }
                        )

    return {
        "file": path.name,
        "path": str(path),
        "title": title,
        "aliases": aliases,
        "weave_reading_id": str(meta.get("weave-reading-id", "")),
        "format": guide_format,
        "headings": [
            {"level": s["level"], "title": s["title"], "line": s["start_line"]}
            for s in sections
            if s["level"] <= 3
        ],
        "routing_rows": routing_rows,
        "pre_checklist": pre_checklist,
        "audit_checklist": audit_checklist,
        "open_snags": open_snags,
        "progress": {"done": done_boxes, "total": total_boxes, "mn_links": mn_links},
        "_sections": sections,
        "_text": text,
    }


def resolve_guides_dir(dir_arg: Optional[str], vault_arg: Optional[str]) -> Path:
    if dir_arg:
        return Path(dir_arg).expanduser().resolve()
    vault = Path(vault_arg).expanduser().resolve() if vault_arg else DEFAULT_VAULT
    return vault / DEFAULT_GUIDES_REL


def load_guides(guides_dir: Path) -> List[Dict[str, Any]]:
    if not guides_dir.is_dir():
        return []
    files = sorted(guides_dir.glob("*.md"), key=lambda p: p.name, reverse=True)
    return [parse_guide(p) for p in files]


def strip_private(guide: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in guide.items() if not k.startswith("_")}


def expand_query_terms(query: str) -> List[str]:
    """Extract lowercase search terms; split long CJK runs into bigrams too for recall."""
    raw_tokens = TOKEN_RE.findall(query.lower())
    terms: List[str] = []
    seen = set()

    def add(tok: str) -> None:
        if tok and tok not in seen:
            seen.add(tok)
            terms.append(tok)

    has_multi_char = any(len(t) >= 2 for t in raw_tokens)
    for tok in raw_tokens:
        is_cjk = bool(re.fullmatch(r"[\u4e00-\u9fff]+", tok))
        if not is_cjk and len(tok) == 1 and has_multi_char:
            continue
        add(tok)
        if is_cjk and len(tok) > 2:
            for i in range(len(tok) - 1):
                add(tok[i : i + 2])
    return terms


def search_guides(guides: List[Dict[str, Any]], query: str, top_k: int = 5) -> List[Dict[str, Any]]:
    terms = expand_query_terms(query)
    if not terms:
        return []

    results: List[Dict[str, Any]] = []
    for g in guides:
        score = 0.0
        matched_terms = set()
        title_blob = " ".join([g["title"], g["file"]] + g["aliases"]).lower()
        headings_blob = " ".join(h["title"] for h in g["headings"]).lower()

        for t in terms:
            weight = 1.0 if len(t) >= 2 else 0.4
            if t in title_blob:
                score += 4.0 * weight
                matched_terms.add(t)
            if t in headings_blob:
                score += 2.5 * weight
                matched_terms.add(t)

        matched_routing: List[Dict[str, Any]] = []
        for row in g["routing_rows"]:
            row_blob = " ".join(
                [row["symptom"], row["variant"], row["source"], row["read_target"]]
            ).lower()
            row_hits = [t for t in terms if t in row_blob]
            if row_hits:
                score += 3.0 * len(row_hits)
                matched_terms.update(row_hits)
                matched_routing.append(row)

        matched_lines: List[Dict[str, Any]] = []
        for idx, line in enumerate(g["_text"].splitlines(), 1):
            low = line.lower()
            hits = [t for t in terms if t in low]
            if hits:
                score += 0.5 * len(hits)
                matched_terms.update(hits)
                if len(matched_lines) < 8:
                    matched_lines.append({"line": idx, "text": line.strip()[:160]})

        if score > 0:
            results.append(
                {
                    "file": g["file"],
                    "path": g["path"],
                    "title": g["title"],
                    "format": g["format"],
                    "score": round(score, 2),
                    "matched_terms": sorted(matched_terms),
                    "matched_routing": matched_routing[:4],
                    "matched_lines": matched_lines,
                }
            )

    results.sort(key=lambda r: (-r["score"], r["file"]))
    return results[:top_k]


def find_target_guide(guides: List[Dict[str, Any]], target: str) -> Optional[Dict[str, Any]]:
    t_low = target.strip().lower()
    if not t_low:
        return None
    for g in guides:
        if g["path"].lower() == t_low or g["file"].lower() == t_low:
            return g
    for g in guides:
        candidates = [g["file"], g["title"]] + g["aliases"]
        if any(t_low in c.lower() for c in candidates):
            return g
    return None


def extract_section_text(guide: Dict[str, Any], kind: str) -> Dict[str, Any]:
    """Extract Section 4 subsections (pre / audit / snags / all) verbatim."""
    result: Dict[str, Any] = {
        "file": guide["file"],
        "path": guide["path"],
        "title": guide["title"],
        "format": guide["format"],
        "sections": [],
    }
    if guide["format"] != "architect":
        result["headings"] = guide["headings"]
        return result

    for sec in guide["_sections"]:
        if sec["level"] < 3:
            continue
        st = sec["title"]
        is_pre = "4.1" in st or "开工前" in st or "对齐清单" in st
        is_audit = "4.2" in st or "黑盒验收" in st or "交付前" in st
        is_snags = "4.3" in st or "卡点捕获" in st
        want = (
            (kind == "all" and (is_pre or is_audit or is_snags))
            or (kind == "pre" and is_pre)
            or (kind == "audit" and is_audit)
            or (kind == "snags" and is_snags)
        )
        if want:
            content = "\n".join(line for _, line in sec["lines"]).strip()
            result["sections"].append(
                {
                    "title": st,
                    "start_line": sec["start_line"],
                    "end_line": sec["end_line"],
                    "content": content,
                }
            )
    return result


def format_index_markdown(guides: List[Dict[str, Any]], guides_dir: Path) -> str:
    if not guides:
        return f"No reading guides found in `{guides_dir}`."
    lines = [f"# Reading Guides Index (`{guides_dir}`, total={len(guides)})", ""]
    for g in guides:
        tag = "[architect]" if g["format"] == "architect" else "[legacy]"
        prog = g["progress"]
        snags_open = sum(1 for s in g["open_snags"] if not s["resolved"])
        lines.append(
            f"- **{g['title']}** {tag} — `{g['file']}` "
            f"(checkboxes: {prog['done']}/{prog['total']}, MN links: {prog['mn_links']}, "
            f"routing rows: {len(g['routing_rows'])}, open snags: {snags_open})"
        )
        if g["aliases"]:
            lines.append(f"  - aliases: {', '.join(g['aliases'])}")
        h2s = [h["title"] for h in g["headings"] if h["level"] == 2]
        if h2s:
            lines.append(f"  - H2: {' | '.join(h2s)}")
        if g["routing_rows"]:
            symptoms = [r["symptom"] for r in g["routing_rows"][:5]]
            lines.append(f"  - 症状路由示例: {' ; '.join(symptoms)}")
    return "\n".join(lines)


def format_search_markdown(query: str, matches: List[Dict[str, Any]]) -> str:
    if not matches:
        return f"No matches found for query: `{query}`."
    lines = [f"# Search Results for `{query}` (hits={len(matches)})", ""]
    for m in matches:
        lines.append(
            f"## {m['title']} (`{m['file']}`, format={m['format']}, score={m['score']})"
        )
        lines.append(f"- path: `{m['path']}`")
        lines.append(f"- matched terms: {', '.join(m['matched_terms'])}")
        if m["matched_routing"]:
            lines.append("- **命中症状路由行**：")
            for r in m["matched_routing"]:
                lines.append(
                    f"  - L{r['line']}: {r['symptom']} → {r['variant']} "
                    f"[{r['source']}]｜只读: {r['read_target']}"
                )
        if m["matched_lines"]:
            lines.append("- **命中上下文片段**：")
            for item in m["matched_lines"][:5]:
                lines.append(f"  - L{item['line']}: {item['text']}")
        lines.append("")
    return "\n".join(lines).rstrip()


def format_checklist_markdown(data: Dict[str, Any]) -> str:
    lines = [f"# Checklist: {data['title']} (`{data['file']}`, format={data['format']})", ""]
    if data["format"] != "architect":
        lines.append("该指引目前为旧格式（legacy），尚未建立第 4 节架构师对齐与黑盒验收清单。")
        if data.get("headings"):
            lines.append("现有结构目录：")
            for h in data["headings"]:
                indent = "  " * max(0, h["level"] - 2)
                lines.append(f"{indent}- L{h['line']} {h['title']}")
        return "\n".join(lines)

    if not data["sections"]:
        lines.append("未找到匹配的清单小节。")
        return "\n".join(lines)

    for sec in data["sections"]:
        lines.append(f"## {sec['title']} (L{sec['start_line']}-L{sec['end_line']})")
        lines.append(sec["content"])
        lines.append("")
    return "\n".join(lines).rstrip()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Index, search, and extract checklists from Obsidian reading guides."
    )
    parser.add_argument("--dir", dest="guides_dir", help="Override guides directory path.")
    parser.add_argument("--vault", dest="vault_dir", help="Override Obsidian vault root path.")

    sub = parser.add_subparsers(dest="command", required=True)

    p_idx = sub.add_parser("index", help="List all reading guides with format and routing summary.")
    p_idx.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_search = sub.add_parser("search", help="Search reading guides by symptom, concept, or keyword.")
    p_search.add_argument("--query", "-q", required=True, help="Search query text.")
    p_search.add_argument("--top", type=int, default=5, help="Maximum guides to return.")
    p_search.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_chk = sub.add_parser("checklist", help="Extract Section 4 checklists from a target guide.")
    p_chk.add_argument("--target", "-t", required=True, help="Guide filename, path, title, or alias.")
    p_chk.add_argument(
        "--section",
        choices=("pre", "audit", "snags", "all"),
        default="all",
        help="Which subsection to extract.",
    )
    p_chk.add_argument("--json", action="store_true", help="Emit JSON output.")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    guides_dir = resolve_guides_dir(args.guides_dir, args.vault_dir)
    guides = load_guides(guides_dir)

    if args.command == "index":
        if args.json:
            payload = {
                "guides_dir": str(guides_dir),
                "count": len(guides),
                "guides": [strip_private(g) for g in guides],
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(format_index_markdown(guides, guides_dir))
        return 0

    if args.command == "search":
        matches = search_guides(guides, args.query, top_k=args.top)
        if args.json:
            print(json.dumps({"query": args.query, "matches": matches}, ensure_ascii=False, indent=2))
        else:
            print(format_search_markdown(args.query, matches))
        return 0

    if args.command == "checklist":
        target = find_target_guide(guides, args.target)
        if target is None:
            print(f"Error: reading guide not found matching `{args.target}` in `{guides_dir}`.", file=sys.stderr)
            return 1
        extracted = extract_section_text(target, args.section)
        if args.json:
            print(json.dumps(extracted, ensure_ascii=False, indent=2))
        else:
            print(format_checklist_markdown(extracted))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
