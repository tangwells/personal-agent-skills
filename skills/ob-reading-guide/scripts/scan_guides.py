#!/usr/bin/env python3
"""Read-only index, search, and checklist extractor for Obsidian reading guides."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse


DEFAULT_VAULT = (
    Path.home()
    / "Library"
    / "Mobile Documents"
    / "iCloud~md~obsidian"
    / "Documents"
    / "Obsidian"
)
DEFAULT_GUIDES_REL = Path("07_Resource") / "Personal"
DEFAULT_CLIPS_REL = Path("07_Resource") / "Clips"

HEADING_RE = re.compile(r"^(#{2,4})\s+(.+?)\s*$")
CHECKBOX_RE = re.compile(r"^\s*(?:>\s*)*-\s*\[([ xX])\]\s*(.+?)\s*$")
TOP_BULLET_RE = re.compile(r"^-\s+(?!\[[ xX]\])(.+?)\s*$")
BLOCK_ID_RE = re.compile(r"\^([A-Za-z0-9_-]+)\s*$")
ANCHOR_LINE_END_BLOCK_RE = re.compile(r"(?:^|\s)\^([A-Za-z0-9-]+)\s*$")
ANCHOR_BLOCK_VALUE_RE = re.compile(r"^[A-Za-z0-9-]+$")
ANCHOR_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
ANCHOR_LIST_BULLET_RE = re.compile(r"^(?:[-*+]|\d+[.)])(?:\s+|$)")
ANCHOR_LIST_CHECKBOX_RE = re.compile(r"^\[([ xX])\](?:\s+|$)")
ANCHOR_KINDS = ("block", "heading", "snippet")
ANCHOR_SNIPPET_MAX_CHARS = 80
SNAG_LIST_RE = re.compile(
    r"^\s*-\s+\*\*(?P<date>[^｜|\*]+?)\s*[｜|]\s*(?P<status>待补读|已反哺|无需补读)\*\*\s*[：:]\s*(?P<body>.+?)\s*$"
)
MN_LINK_RE = re.compile(r"marginnote4app://note/[A-Za-z0-9-]+")
WIKILINK_RE = re.compile(r"(?<!!)\[\[([^\[\]\n]+)\]\]")
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
DATE_PREFIX_RE = re.compile(r"^\d{8}-")
TABLE_SEP_RE = re.compile(r"^\|\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$")
TOKEN_RE = re.compile(r"[A-Za-z0-9_+-]+|[\u4e00-\u9fff]+")

T1_DOMAIN_SUFFIXES = (
    "anthropic.com",
    "claude.dev",
    "claude.com",
    "antigravity.google",
    "deepmind.google",
    "openai.com",
    "arxiv.org",
    "acm.org",
    "ieee.org",
    "sciencedirect.com",
    "springer.com",
    "nature.com",
    "pragmaticengineer.com",
    "philschmid.de",
    "github.com",
)
T2_DOMAIN_SUFFIXES = (
    "zhuanlan.zhihu.com",
    "x.com",
    "twitter.com",
    "reddit.com",
    "substack.com",
    "medium.com",
    "sspai.com",
)
GENERIC_CLIP_HEADINGS = {"摘要", "正文", "概括", "概述", "关键要点"}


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
    """Split a markdown table row into cells without breaking on \\|, inline code, or [[wikilinks]]."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]

    cells: List[str] = []
    buf: List[str] = []
    in_code = False
    wikilink_depth = 0
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n and s[i + 1] == "|":
            buf.append("|")
            i += 2
            continue
        if ch == "`":
            in_code = not in_code
            buf.append(ch)
            i += 1
            continue
        if not in_code:
            if s[i : i + 2] == "[[":
                wikilink_depth += 1
                buf.append("[[")
                i += 2
                continue
            if s[i : i + 2] == "]]" and wikilink_depth > 0:
                wikilink_depth -= 1
                buf.append("]]")
                i += 2
                continue
            if ch == "|" and wikilink_depth == 0:
                cells.append("".join(buf).strip())
                buf = []
                i += 1
                continue
        buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    return cells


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
    if fmt == "bridge":
        return "bridge"
    if fmt in ("architect", "legacy"):
        return fmt
    titles = " ".join(sec["title"] for sec in sections)
    bridge_markers = ("2.1 冷启动底座", "2.2 白天卡点队列", "3. 症状", "4. 产出")
    if sum(1 for m in bridge_markers if m in titles) >= 2:
        return "bridge"
    markers = ("支柱一", "支柱二", "支柱三", "架构师认知地图", "卡点捕获队列", "黑盒验收")
    hits = sum(1 for m in markers if m in titles)
    return "architect" if hits >= 2 else "legacy"


def parse_status(meta: Dict[str, Any]) -> str:
    raw = str(meta.get("status") or "").strip().lower()
    return raw if raw in ("active", "dormant", "archived") else "active"


def parse_projects(meta: Dict[str, Any]) -> List[str]:
    raw = meta.get("projects", [])
    if isinstance(raw, str):
        return [raw.strip()] if raw.strip() else []
    return [str(p).strip() for p in raw if str(p).strip()]


def parse_guide(path: Path) -> Dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    meta, body, body_start_line = parse_frontmatter(text)
    sections = parse_sections(body, body_start_line)
    guide_format = detect_format(meta, sections)
    status = parse_status(meta)
    projects = parse_projects(meta)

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
    base_items: List[Dict[str, Any]] = []
    pre_checklist: List[Dict[str, Any]] = []
    audit_checklist: List[Dict[str, Any]] = []
    open_snags: List[Dict[str, Any]] = []
    asset_links: List[Dict[str, Any]] = []

    def extract_block_id(s: str) -> str:
        m_bid = BLOCK_ID_RE.search(s.strip())
        return m_bid.group(1) if m_bid else ""

    for sec in sections:
        stitle = sec["title"]
        if sec["level"] >= 3 and (
            ("0.3" in stitle or "冷启动" in stitle or "底座" in stitle)
            or ("2.1" in stitle and "底座" in stitle)
        ):
            for lineno, line in sec["lines"]:
                if not line.startswith("- "):
                    continue
                m_cb = CHECKBOX_RE.match(line)
                if m_cb:
                    raw_text = m_cb.group(2)
                    done_flag = m_cb.group(1).lower() == "x" or "✅" in raw_text or "已读" in raw_text
                    base_items.append(
                        {
                            "line": lineno,
                            "done": done_flag,
                            "block_id": extract_block_id(raw_text),
                            "text": BLOCK_ID_RE.sub("", raw_text).strip(),
                        }
                    )
                    continue
                m_bl = TOP_BULLET_RE.match(line)
                if m_bl:
                    raw_text = m_bl.group(1)
                    done_flag = "✅" in raw_text or "已读" in raw_text
                    base_items.append(
                        {
                            "line": lineno,
                            "done": done_flag,
                            "block_id": extract_block_id(raw_text),
                            "text": BLOCK_ID_RE.sub("", raw_text).strip(),
                        }
                    )
        if "支柱一" in stitle or "分类谱系" in stitle or "按需路由" in stitle:
            for tbl in extract_tables(sec["lines"]):
                for row in tbl["rows"]:
                    cells = row["cells"]
                    if guide_format == "bridge":
                        routing_rows.append(
                            {
                                "line": row["line"],
                                "symptom": cells[0] if len(cells) > 0 else "",
                                "variant": "",
                                "source": cells[1] if len(cells) > 1 else "",
                                "read_target": cells[2] if len(cells) > 2 else "",
                                "skip": cells[3] if len(cells) > 3 else "",
                            }
                        )
                        continue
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
        if sec["level"] >= 3 and (
            "4.3" in stitle
            or "卡点捕获" in stitle
            or ("2.2" in stitle and "卡点" in stitle)
        ):
            # Support new plain-list snag format first
            for lineno, line in sec["lines"]:
                if not line.startswith("- "):
                    continue
                m_sn = SNAG_LIST_RE.match(line)
                if not m_sn:
                    continue
                date_val = m_sn.group("date").strip("* ")
                if date_val == "示例":
                    continue
                status_val = m_sn.group("status").strip()
                raw_body = m_sn.group("body").strip()
                bid = extract_block_id(raw_body)
                clean_body = BLOCK_ID_RE.sub("", raw_body).strip()
                route_val = ""
                snag_val = clean_body
                if "｜路由：" in clean_body:
                    snag_val, route_val = clean_body.split("｜路由：", 1)
                elif "|路由:" in clean_body:
                    snag_val, route_val = clean_body.split("|路由:", 1)
                open_snags.append(
                    {
                        "line": lineno,
                        "date": date_val,
                        "status": status_val,
                        "snag": snag_val.strip(),
                        "source": route_val.strip(),
                        "block_id": bid,
                        "needs_ir": status_val == "待补读",
                        "resolved": status_val in ("已反哺", "无需补读"),
                    }
                )
            # Backward-compatible legacy table parsing
            for tbl in extract_tables(sec["lines"]):
                for row in tbl["rows"]:
                    cells = row["cells"]
                    first = cells[0].strip("* ") if cells else ""
                    if not first or first == "示例":
                        continue
                    snag_text = cells[1] if len(cells) > 1 else ""
                    conclusion = cells[3] if len(cells) > 3 else ""
                    if snag_text:
                        resolved_flag = bool(conclusion.strip()) and "待拆解" not in conclusion
                        open_snags.append(
                            {
                                "line": row["line"],
                                "date": first,
                                "status": "已反哺" if resolved_flag else "待补读",
                                "snag": snag_text,
                                "source": cells[2] if len(cells) > 2 else "",
                                "block_id": "",
                                "needs_ir": not resolved_flag,
                                "resolved": resolved_flag,
                            }
                        )

        if "4." in stitle and ("产出" in stitle or "资产" in stitle):
            in_code = False
            for lineno, line in sec["lines"]:
                if line.strip().startswith("```"):
                    in_code = not in_code
                    continue
                if in_code:
                    continue
                cleaned = INLINE_CODE_RE.sub("", line)
                for m in WIKILINK_RE.finditer(cleaned):
                    raw = m.group(1).strip()
                    target = raw.split("|", 1)[0].split("#", 1)[0].split("^", 1)[0].strip()
                    if not target or target.startswith("<"):
                        continue
                    asset_links.append({"line": lineno, "raw": raw, "target": target})

    # Fallback: legacy callout-based cold-start base items (> [!tip] 冷启动...)
    if not base_items:
        in_base_callout = False
        for idx, line in enumerate(body.splitlines(), body_start_line):
            stripped = line.strip()
            if stripped.startswith("> [!tip]") and ("冷启动" in stripped or "底座" in stripped):
                in_base_callout = True
                continue
            if in_base_callout:
                if not stripped.startswith(">"):
                    in_base_callout = False
                    continue
                m_cb = CHECKBOX_RE.match(line)
                if m_cb:
                    raw_text = m_cb.group(2)
                    base_items.append(
                        {
                            "line": idx,
                            "done": m_cb.group(1).lower() == "x" or "✅" in raw_text,
                            "block_id": extract_block_id(raw_text),
                            "text": BLOCK_ID_RE.sub("", raw_text).strip(),
                        }
                    )

    return {
        "file": path.name,
        "path": str(path),
        "title": title,
        "aliases": aliases,
        "format": guide_format,
        "status": status,
        "projects": projects,
        "headings": [
            {"level": s["level"], "title": s["title"], "line": s["start_line"]}
            for s in sections
            if s["level"] <= 3
        ],
        "base_items": base_items,
        "routing_rows": routing_rows,
        "pre_checklist": pre_checklist,
        "audit_checklist": audit_checklist,
        "open_snags": open_snags,
        "asset_links": asset_links,
        "asset_count": len(asset_links),
        "progress": {
            "done": done_boxes,
            "total": total_boxes,
            "base_done": sum(1 for b in base_items if b["done"]),
            "base_total": len(base_items),
            "mn_links": mn_links,
        },
        "_sections": sections,
        "_text": text,
    }


def resolve_vault_dir(dir_arg: Optional[str], vault_arg: Optional[str]) -> Path:
    if vault_arg:
        return Path(vault_arg).expanduser().resolve()
    if dir_arg:
        guides_path = Path(dir_arg).expanduser().resolve()
        if guides_path.name == "Personal" and guides_path.parent.name == "07_Resource":
            return guides_path.parent.parent
        return guides_path
    return DEFAULT_VAULT


def resolve_guides_dir(dir_arg: Optional[str], vault_arg: Optional[str]) -> Path:
    if dir_arg:
        return Path(dir_arg).expanduser().resolve()
    vault = Path(vault_arg).expanduser().resolve() if vault_arg else DEFAULT_VAULT
    return vault / DEFAULT_GUIDES_REL


def resolve_clips_dir(clips_dir_arg: Optional[str], vault_arg: Optional[str]) -> Path:
    if clips_dir_arg:
        return Path(clips_dir_arg).expanduser().resolve()
    vault = Path(vault_arg).expanduser().resolve() if vault_arg else DEFAULT_VAULT
    return vault / DEFAULT_CLIPS_REL


def classify_source_tier(source_url: str) -> Tuple[str, str]:
    """Return (tier, host) heuristic from a clip's source URL."""
    if not source_url:
        return "T3", ""
    parsed = urlparse(source_url.strip())
    host = (parsed.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return "T3", ""
    for suf in T1_DOMAIN_SUFFIXES:
        if host == suf or host.endswith("." + suf):
            return "T1", host
    for suf in T2_DOMAIN_SUFFIXES:
        if host == suf or host.endswith("." + suf):
            return "T2", host
    return "T3", host


def parse_clip(path: Path) -> Dict[str, Any]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    meta, body, body_start_line = parse_frontmatter(text)
    sections = parse_sections(body, body_start_line)

    stem_title = DATE_PREFIX_RE.sub("", path.stem)
    title = str(meta.get("title") or stem_title)
    source = str(meta.get("source") or "")
    published = str(meta.get("published") or meta.get("created") or "")
    raw_tags = meta.get("tags", [])
    if isinstance(raw_tags, list):
        tags = [str(t) for t in raw_tags if str(t).strip()]
    else:
        tags = [str(raw_tags)] if str(raw_tags).strip() else []
    tier, host = classify_source_tier(source)

    headings: List[str] = []
    for sec in sections:
        if sec["level"] <= 3:
            h_clean = sec["title"].strip()
            if h_clean and h_clean not in GENERIC_CLIP_HEADINGS:
                headings.append(h_clean[:90])
            if len(headings) >= 8:
                break

    return {
        "file": path.name,
        "stem": path.stem,
        "path": str(path),
        "title": title,
        "source": source,
        "host": host,
        "tier": tier,
        "published": published,
        "tags": tags,
        "bytes": path.stat().st_size,
        "headings": headings,
        "_body_head": body[:4000],
    }


def search_clips(
    clips_dir: Path, query: str = "", top_k: int = 20
) -> List[Dict[str, Any]]:
    if not clips_dir.is_dir():
        return []
    files = sorted(clips_dir.glob("*.md"), key=lambda p: p.name, reverse=True)
    clips = [parse_clip(p) for p in files]
    terms = expand_query_terms(query) if query.strip() else []
    tier_rank = {"T1": 0, "T2": 1, "T3": 2}

    if not terms:
        clips.sort(key=lambda c: (tier_rank.get(c["tier"], 3), c["file"]), reverse=False)
        return [{k: v for k, v in c.items() if not k.startswith("_")} for c in clips[:top_k]]

    results: List[Dict[str, Any]] = []
    for c in clips:
        score = 0.0
        matched: Set[str] = set()
        title_blob = " ".join([c["title"], c["file"], " ".join(c["tags"]), c["host"]]).lower()
        headings_blob = " ".join(c["headings"]).lower()
        body_blob = c["_body_head"].lower()

        for t in terms:
            weight = 1.0 if len(t) >= 2 else 0.4
            if t in title_blob:
                score += 4.0 * weight
                matched.add(t)
            if t in headings_blob:
                score += 2.0 * weight
                matched.add(t)
            if t in body_blob:
                score += 0.6 * weight
                matched.add(t)

        if score > 0:
            item = {k: v for k, v in c.items() if not k.startswith("_")}
            item["score"] = round(score, 2)
            item["matched_terms"] = sorted(matched)
            results.append(item)

    results.sort(key=lambda r: (-r["score"], tier_rank.get(r["tier"], 3), r["file"]))
    return results[:top_k]


def collect_vault_stems(vault_dir: Path) -> Set[str]:
    stems: Set[str] = set()
    if not vault_dir.is_dir():
        return stems
    for md in vault_dir.rglob("*.md"):
        stems.add(md.stem)
    return stems


def extract_wikilinks(body: str, body_start_line: int) -> List[Dict[str, Any]]:
    """Extract non-embed wikilinks outside fenced code blocks and inline code."""
    links: List[Dict[str, Any]] = []
    in_code = False
    for offset, line in enumerate(body.splitlines()):
        lineno = body_start_line + offset
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        cleaned = INLINE_CODE_RE.sub("", line)
        for m in WIKILINK_RE.finditer(cleaned):
            raw = m.group(1).strip()
            target = raw.split("|", 1)[0].split("#", 1)[0].split("^", 1)[0].strip()
            if not target or target.startswith("<"):
                continue
            links.append({"line": lineno, "raw": raw, "target": target})
    return links


def _normalize_note_target(raw_target: str) -> str:
    target = str(raw_target or "").strip().replace("\\", "/")
    while target.startswith("./"):
        target = target[2:]
    target = target.lstrip("/")
    if target.lower().endswith(".md"):
        target = target[:-3]
    return target


def _wikilink_targets_source(raw_target: str, source_path: str) -> bool:
    """True when a wikilink target refers to the same note as `source_path`."""
    if not str(raw_target or "").strip():
        # `[[#Heading]]` / `[[#^block-id]]` is an explicit self-reference.
        return bool(_normalize_note_target(source_path))
    target = _normalize_note_target(raw_target)
    if not target:
        return False
    source = _normalize_note_target(source_path).casefold()
    if not source:
        return False
    t = target.casefold()
    if t == source:
        return True
    if "/" not in t and t == source.rsplit("/", 1)[-1]:
        return True
    return source.endswith("/" + t)


def _strip_anchor_list_prefix(line: str) -> str:
    """Strip blockquote, list bullet, and checkbox prefixes from a raw markdown line."""
    text = str(line or "").lstrip()
    while text.startswith(">"):
        text = text[1:].lstrip()
    m_bullet = ANCHOR_LIST_BULLET_RE.match(text)
    if m_bullet:
        text = text[m_bullet.end() :]
    m_checkbox = ANCHOR_LIST_CHECKBOX_RE.match(text)
    if m_checkbox:
        text = text[m_checkbox.end() :]
    return text.strip()


def _snippet_from_anchor_line(line: str) -> str:
    body = _strip_anchor_list_prefix(line)
    if not body:
        return ""
    collapsed = re.sub(r"\s+", " ", body).strip()
    if len(collapsed) > ANCHOR_SNIPPET_MAX_CHARS:
        collapsed = collapsed[:ANCHOR_SNIPPET_MAX_CHARS].rstrip()
    return collapsed


def normalize_source_anchor(anchor: Any) -> Optional[Dict[str, str]]:
    """Validate and normalize `{kind, value}`; return None when not a usable anchor."""
    if not isinstance(anchor, dict):
        return None
    raw_kind = anchor.get("kind")
    raw_value = anchor.get("value")
    if not isinstance(raw_kind, str) or not isinstance(raw_value, str):
        return None
    kind = raw_kind.strip().lower()
    if kind not in ANCHOR_KINDS:
        return None
    if kind == "block":
        value = raw_value.strip()
        if not ANCHOR_BLOCK_VALUE_RE.fullmatch(value):
            return None
        return {"kind": kind, "value": value}
    if "\r" in raw_value or "\n" in raw_value:
        return None
    if kind == "heading":
        value = raw_value.strip()
        if not value:
            return None
        return {"kind": kind, "value": value}
    # kind == "snippet"
    value = re.sub(r"\s+", " ", raw_value).strip()
    if not value or len(value) > ANCHOR_SNIPPET_MAX_CHARS:
        return None
    return {"kind": kind, "value": value}


def _heading_anchor_text(line: str) -> Optional[str]:
    m = ANCHOR_HEADING_RE.match(str(line or ""))
    if not m:
        return None
    text = re.sub(r"\s+#+\s*$", "", m.group(2)).strip()
    return text or None


def extract_anchor_from_line(
    line: str,
    source_path: str,
    nearest_heading: Optional[str] = None,
) -> Optional[Dict[str, str]]:
    """Extract the highest-priority Obsidian anchor from one guide markdown line.

    Priority: line-end `^block-id` / same-source wikilink block ref (block) >
    same-source wikilink heading ref (heading) > list-stripped snippet >
    nearest heading above > None.
    """
    raw_line = str(line or "")

    # Priority 1a: trailing Obsidian block ID on the raw reading point line itself.
    m_end = ANCHOR_LINE_END_BLOCK_RE.search(raw_line)
    if m_end:
        return {"kind": "block", "value": m_end.group(1)}

    # Priority 1b / 2: same-source wikilink references (block refs win over headings).
    cleaned = INLINE_CODE_RE.sub("", raw_line)
    heading_ref: Optional[str] = None
    for m in WIKILINK_RE.finditer(cleaned):
        inner = m.group(1).strip()
        link_part = inner.split("|", 1)[0].rstrip("\\").strip()
        target, sep, fragment = link_part.partition("#")
        if not sep:
            continue
        frag = fragment.strip()
        if not frag or not _wikilink_targets_source(target, source_path):
            continue
        if frag.startswith("^"):
            bid = frag[1:].strip()
            if ANCHOR_BLOCK_VALUE_RE.fullmatch(bid):
                return {"kind": "block", "value": bid}
            continue
        if heading_ref is None:
            heading_ref = frag
    if heading_ref:
        return {"kind": "heading", "value": heading_ref}

    # Priority 3: snippet fallback from the original line.
    snippet = _snippet_from_anchor_line(raw_line)
    if snippet:
        return {"kind": "snippet", "value": snippet}

    # Empty after prefix stripping: fall back to the nearest heading above.
    heading = str(nearest_heading or "").strip()
    if heading:
        return {"kind": "heading", "value": heading}
    return None


def _body_lines_with_start(text: str) -> Tuple[List[str], int]:
    """Return full-text lines plus the 1-based first body line (skips YAML frontmatter)."""
    raw_text = str(text or "")
    _, _, body_start_line = parse_frontmatter(raw_text)
    return raw_text.splitlines(), max(1, int(body_start_line))


def find_nearest_heading_above(text: str, line_number: int) -> Optional[str]:
    """Return the nearest Markdown heading strictly above 1-based `line_number`."""
    lines, body_start = _body_lines_with_start(text)
    in_code = False
    heading: Optional[str] = None
    upper = min(max(0, int(line_number) - 1), len(lines))
    for idx in range(body_start - 1, upper):
        raw = lines[idx]
        stripped = raw.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_code = not in_code
            continue
        if in_code:
            continue
        parsed = _heading_anchor_text(raw)
        if parsed:
            heading = parsed
    return heading


def extract_anchor_for_line(
    text: str,
    source_path: str,
    line_number: int,
) -> Optional[Dict[str, str]]:
    """Extract the anchor for a 1-based `line_number` in a guide markdown document."""
    lines, body_start = _body_lines_with_start(text)
    if line_number < body_start or line_number > len(lines):
        return None
    raw_line = lines[line_number - 1]
    heading = find_nearest_heading_above(text, line_number)
    return extract_anchor_from_line(raw_line, source_path, heading)


def extract_anchor_for_block(
    text: str,
    source_path: str,
    block_id: str,
) -> Optional[Dict[str, str]]:
    """Locate the line defining `^block_id` in guide markdown and extract its anchor."""
    bid = str(block_id or "").strip().lstrip("^")
    if not bid:
        return None
    lines, body_start = _body_lines_with_start(text)
    definition_re = re.compile(rf"(?:^|\s)\^{re.escape(bid)}\s*$")
    in_code = False
    heading: Optional[str] = None
    for idx in range(body_start - 1, len(lines)):
        raw = lines[idx]
        stripped = raw.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_code = not in_code
            continue
        if in_code:
            continue
        parsed_heading = _heading_anchor_text(raw)
        if parsed_heading:
            heading = parsed_heading
        if definition_re.search(raw):
            return extract_anchor_from_line(raw, source_path, heading)
    return None


def extract_source_anchor(
    vault: Path,
    rel_path: str,
    block_id: str,
) -> Optional[Dict[str, str]]:
    """Read-only: extract the `sourceAnchor` for `^block_id` inside a vault markdown file."""
    try:
        fp = safe_resolve_under(vault, rel_path)
    except (ValueError, OSError):
        return None
    if not fp.is_file():
        return None
    try:
        text = fp.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    return extract_anchor_for_block(text, rel_path, block_id)


ORCA_CLI_TIMEOUT_SECONDS = 30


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


def _resolve_orca_cli_command() -> List[str]:
    import os

    env_bin = str(os.environ.get("ORCA_IR_QUEUE_BIN") or "").strip()
    if env_bin:
        expanded = str(Path(env_bin).expanduser())
        return ["node", expanded] if expanded.lower().endswith(".js") else [expanded]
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
        "orca-ir-queue CLI not found. Set ORCA_IR_QUEUE_BIN or install ~/.local/bin/orca-ir-queue."
    )


def _load_guide_queue_items() -> List[Dict[str, Any]]:
    import os

    cmd = _resolve_orca_cli_command() + ["list", "--source-kind", "guide", "--status", "all", "--json"]
    env = os.environ.copy()
    if env.get("ORCA_IR_QUEUE_STATE_DIR"):
        env["ORCA_IR_QUEUE_STATE_DIR"] = str(Path(env["ORCA_IR_QUEUE_STATE_DIR"]).expanduser())
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            env=env,
            timeout=ORCA_CLI_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"orca-ir-queue timed out after {ORCA_CLI_TIMEOUT_SECONDS}s") from exc
    except OSError as exc:
        raise RuntimeError(f"failed to execute orca-ir-queue: {exc}") from exc

    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip() or f"exit={res.returncode}"
        raise RuntimeError(detail)
    payload = json.loads((res.stdout or "").strip() or "{}")
    if isinstance(payload, dict) and payload.get("ok") is False:
        raise RuntimeError(str(payload.get("error") or payload.get("code") or "CLI error"))
    items = payload.get("items") if isinstance(payload, dict) else []
    return list(items or [])


def is_personal_guide_path(src_path: str) -> bool:
    """True when a (possibly absolute) path points inside 07_Resource/Personal."""
    parts = [p for p in src_path.replace("\\", "/").split("/") if p not in ("", ".")]
    return any(
        parts[i] == "07_Resource" and parts[i + 1] == "Personal"
        for i in range(len(parts) - 1)
    )


def verify_guides(
    guides: List[Dict[str, Any]],
    vault_dir: Path,
    check_ir: bool = True,
    single_target: bool = False,
) -> Dict[str, Any]:
    stems = collect_vault_stems(vault_dir)
    issues: List[Dict[str, Any]] = []
    checked_links = 0

    for g in guides:
        if g["format"] == "bridge":
            if g.get("status") == "active" and not g.get("projects"):
                issues.append(
                    {
                        "file": g["file"],
                        "line": 1,
                        "kind": "bridge_missing_projects",
                        "detail": "active bridge guide has empty frontmatter `projects` (must bind an upstream active project/problem)",
                    }
                )
        meta, body, body_start_line = parse_frontmatter(g["_text"])
        links = extract_wikilinks(body, body_start_line)
        checked_links += len(links)
        for lk in links:
            target_stem = lk["target"][:-3] if lk["target"].endswith(".md") else lk["target"]
            target_name = Path(target_stem).name
            if target_stem not in stems and target_name not in stems:
                issues.append(
                    {
                        "file": g["file"],
                        "line": lk["line"],
                        "kind": "broken_wikilink",
                        "detail": f"[[{lk['raw']}]] -> target `{lk['target']}` not found in vault",
                    }
                )
        if g["format"] == "architect":
            if not g["pre_checklist"]:
                issues.append(
                    {
                        "file": g["file"],
                        "line": 1,
                        "kind": "missing_pre_checklist",
                        "detail": "architect guide missing 4.1 pre-work checklist items",
                    }
                )
            if not g["audit_checklist"]:
                issues.append(
                    {
                        "file": g["file"],
                        "line": 1,
                        "kind": "missing_audit_checklist",
                        "detail": "architect guide missing 4.2 audit checklist items",
                    }
                )
            for row in g["routing_rows"]:
                if not row["read_target"]:
                    issues.append(
                        {
                            "file": g["file"],
                            "line": row["line"],
                            "kind": "malformed_routing_row",
                            "detail": f"routing row missing read_target column: `{row['symptom'][:40]}`",
                        }
                    )

    ir_checked = False
    if check_ir:
        ir_checked = True
        active_ir_by_file_block: Dict[Tuple[str, str], Dict[str, Any]] = {}
        active_bases_by_file: Dict[str, List[str]] = {}
        active_ir_by_file: Dict[str, List[Dict[str, Any]]] = {}
        selected_rel_paths = {f"07_Resource/Personal/{g['file']}" for g in guides}

        queue_items: Optional[List[Dict[str, Any]]] = None
        try:
            queue_items = _load_guide_queue_items()
        except Exception as exc:
            issues.append(
                {
                    "file": "orca-ir-queue",
                    "line": 1,
                    "kind": "ir_cli_error",
                    "detail": str(exc),
                }
            )

        if queue_items is not None:
            for item in queue_items:
                src_path = str(item.get("sourcePath") or "").strip()
                status = str(item.get("status") or "").strip().lower()
                if status != "active":
                    continue
                if single_target and src_path not in selected_rel_paths:
                    continue
                bid_raw = item.get("blockId")
                bid = str(bid_raw).strip().lstrip("^") if bid_raw else None
                kind = str(item.get("guidePointKind") or "base").strip().lower()
                item_id = item.get("id")
                active_ir_by_file.setdefault(src_path, []).append(
                    {"id": item_id, "kind": kind, "bid": bid}
                )
                try:
                    fp = safe_resolve_under(vault_dir, src_path)
                except (ValueError, OSError) as exc:
                    issues.append(
                        {
                            "file": src_path,
                            "line": 1,
                            "kind": "invalid_ir_path",
                            "detail": f"active IR point `{item_id}` has unsafe sourcePath outside vault: {exc}",
                        }
                    )
                    continue
                if bid:
                    active_ir_by_file_block[(src_path, bid)] = {"kind": kind, "item": item}
                    try:
                        file_text = fp.read_text(encoding="utf-8") if fp.is_file() else None
                    except OSError as exc:
                        issues.append(
                            {
                                "file": src_path,
                                "line": 1,
                                "kind": "invalid_ir_path",
                                "detail": f"active IR point `{item_id}` unreadable path: {exc}",
                            }
                        )
                        continue
                    if file_text is None or not re.search(rf"(?:^|\s)\^{re.escape(bid)}(?:\s|$)", file_text, re.MULTILINE):
                        issues.append(
                            {
                                "file": src_path,
                                "line": 1,
                                "kind": "dangling_ir_point",
                                "detail": f"active IR point `{item_id}` references missing block anchor `^{bid}`",
                            }
                        )
                if kind == "base" and src_path:
                    active_bases_by_file.setdefault(src_path, []).append(bid or str(item_id))

            for src_path, bids in active_bases_by_file.items():
                if len(bids) > 1:
                    issues.append(
                        {
                            "file": Path(src_path).name,
                            "line": 1,
                            "kind": "base_wip_exceeded",
                            "detail": f"guide has {len(bids)} active base reading points (max 1): {', '.join(bids)}",
                        }
                    )

            for g in guides:
                if g.get("status") not in ("dormant", "archived"):
                    continue
                rel_path = f"07_Resource/Personal/{g['file']}"
                pts = active_ir_by_file.get(rel_path) or []
                if pts:
                    ids = ", ".join(str(p["id"]) for p in pts)
                    issues.append(
                        {
                            "file": g["file"],
                            "line": 1,
                            "kind": "dormant_guide_active_ir",
                            "detail": f"guide `status: {g['status']}` still has {len(pts)} active reading point(s) in orca-ir-queue: {ids}",
                        }
                    )

            for g in guides:
                rel_path = f"07_Resource/Personal/{g['file']}"
                for b in g.get("base_items", []):
                    bid = b.get("block_id") or ""
                    if b["done"] and bid and (rel_path, bid) in active_ir_by_file_block:
                        issues.append(
                            {
                                "file": g["file"],
                                "line": b["line"],
                                "kind": "stale_active_ir_point",
                                "detail": f"completed base item `^{bid}` is still active in orca-ir-queue",
                            }
                        )
                for sn in g.get("open_snags", []):
                    bid = sn.get("block_id") or ""
                    if sn.get("needs_ir"):
                        if not bid or (rel_path, bid) not in active_ir_by_file_block:
                            issues.append(
                                {
                                    "file": g["file"],
                                    "line": sn["line"],
                                    "kind": "untracked_open_snag",
                                    "detail": f"待补读 snag missing active IR point in orca-ir-queue (`{sn['snag'][:40]}`)",
                                }
                            )
                    elif bid and (rel_path, bid) in active_ir_by_file_block:
                        issues.append(
                            {
                                "file": g["file"],
                                "line": sn["line"],
                                "kind": "stale_active_ir_point",
                                "detail": f"resolved snag `^{bid}` is still active in orca-ir-queue",
                            }
                        )

    return {
        "vault_dir": str(vault_dir),
        "guides_checked": len(guides),
        "wikilinks_checked": checked_links,
        "ir_checked": ir_checked,
        "issue_count": len(issues),
        "ok": len(issues) == 0,
        "issues": issues,
    }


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
    if guide["format"] == "bridge":
        result["asset_links"] = guide.get("asset_links", [])
        return result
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
        tag = f"[{g['format']}]"
        prog = g["progress"]
        snags_open = sum(1 for s in g["open_snags"] if not s["resolved"])
        base_str = f"base: {prog.get('base_done', 0)}/{prog.get('base_total', 0)}, " if prog.get("base_total", 0) else ""
        lines.append(
            f"- **{g['title']}** {tag} (status: {g['status']}) — `{g['file']}` "
            f"({base_str}checkboxes: {prog['done']}/{prog['total']}, MN links: {prog['mn_links']}, "
            f"routing rows: {len(g['routing_rows'])}, assets: {g['asset_count']}, open snags: {snags_open})"
        )
        if g["aliases"]:
            lines.append(f"  - aliases: {', '.join(g['aliases'])}")
        if g["projects"]:
            lines.append(f"  - projects: {', '.join(g['projects'])}")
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
    if data["format"] == "bridge":
        lines.append(
            "该指引为衔接式（bridge）格式：开工对齐与交付验收清单已迁出阅读指引。"
        )
        lines.append(
            "执行类检查清单请查对应 `04_Project/` 项目笔记；硬资产执行/验收契约请查 `技术契约`（`SPEC.md` / `MODEL.md`）。"
        )
        if data.get("asset_links"):
            lines.append("")
            lines.append("该指引 `4. 产出与资产追踪` 已登记的去向：")
            seen: Set[str] = set()
            for lk in data["asset_links"]:
                if lk["target"] not in seen:
                    seen.add(lk["target"])
                    lines.append(f"  - [[{lk['raw']}]]")
        return "\n".join(lines)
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


def format_clips_markdown(clips: List[Dict[str, Any]], clips_dir: Path, query: str) -> str:
    header = f"# Clips Inventory (`{clips_dir}`, hits={len(clips)}"
    if query:
        header += f", query=`{query}`"
    header += ")"
    if not clips:
        return header + "\n\nNo matching clips found."
    lines = [header, ""]
    for c in clips:
        meta_bits = [c["tier"]]
        if c["host"]:
            meta_bits.append(c["host"])
        if c["published"]:
            meta_bits.append(c["published"])
        if "score" in c:
            meta_bits.append(f"score={c['score']}")
        lines.append(f"- **[{', '.join(meta_bits)}]** `{c['file']}`")
        if c["title"] and c["title"] != c["stem"]:
            lines.append(f"  - title: {c['title']}")
        if c["tags"]:
            lines.append(f"  - tags: {', '.join(c['tags'])}")
        if c["headings"]:
            lines.append(f"  - H: {' | '.join(c['headings'])}")
    return "\n".join(lines)


def format_verify_markdown(report: Dict[str, Any]) -> str:
    status = "OK" if report["ok"] else "FAILED"
    lines = [
        f"# Reading Guides Verify ({status})",
        f"- vault: `{report['vault_dir']}`",
        f"- guides checked: {report['guides_checked']} | wikilinks checked: {report['wikilinks_checked']} | issues: {report['issue_count']}",
    ]
    if report["issues"]:
        lines.append("")
        lines.append("## Issues")
        for item in report["issues"]:
            lines.append(f"- `{item['file']}` L{item['line']} [{item['kind']}]: {item['detail']}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Index, search, verify, and extract checklists from Obsidian reading guides and clips."
    )
    parser.add_argument("--dir", dest="guides_dir", help="Override guides directory path.")
    parser.add_argument("--vault", dest="vault_dir", help="Override Obsidian vault root path.")

    sub = parser.add_subparsers(dest="command", required=True)

    p_idx = sub.add_parser("index", help="List all reading guides with format and routing summary.")
    p_idx.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_idx.add_argument(
        "--status",
        choices=("all", "active", "dormant", "archived"),
        default="all",
        help="Filter guides by frontmatter status (default: all).",
    )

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

    p_clips = sub.add_parser("clips", help="Scan and search 07_Resource/Clips with source-tier hints and H2/H3 outlines.")
    p_clips.add_argument("--query", "-q", default="", help="Optional keyword query.")
    p_clips.add_argument("--top", type=int, default=20, help="Maximum clips to return.")
    p_clips.add_argument("--clips-dir", dest="clips_dir", help="Override Clips directory path.")
    p_clips.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_ver = sub.add_parser("verify", help="Verify wikilink targets, architect guide structure, and orca-ir-queue consistency.")
    p_ver.add_argument("--target", "-t", default="", help="Optional single guide filename, title, or alias.")
    p_ver.add_argument("--skip-ir", action="store_true", help="Skip orca-ir-queue consistency checks.")
    p_ver.add_argument("--json", action="store_true", help="Emit JSON output.")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "clips":
        clips_dir = resolve_clips_dir(args.clips_dir, args.vault_dir)
        items = search_clips(clips_dir, query=args.query, top_k=args.top)
        if args.json:
            print(
                json.dumps(
                    {"clips_dir": str(clips_dir), "query": args.query, "count": len(items), "clips": items},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(format_clips_markdown(items, clips_dir, args.query))
        return 0

    guides_dir = resolve_guides_dir(args.guides_dir, args.vault_dir)
    guides = load_guides(guides_dir)

    if args.command == "index":
        if args.status != "all":
            guides = [g for g in guides if g["status"] == args.status]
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

    if args.command == "verify":
        vault_dir = resolve_vault_dir(args.guides_dir, args.vault_dir)
        selected = guides
        if args.target:
            found = find_target_guide(guides, args.target)
            if found is None:
                print(f"Error: reading guide not found matching `{args.target}` in `{guides_dir}`.", file=sys.stderr)
                return 1
            selected = [found]
        report = verify_guides(selected, vault_dir, check_ir=not args.skip_ir, single_target=bool(args.target))
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(format_verify_markdown(report))
        return 0 if report["ok"] else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
