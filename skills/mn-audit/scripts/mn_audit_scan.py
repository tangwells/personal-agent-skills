#!/usr/bin/env python3
"""Scan MarginNote moc-index.json + relations.json and emit audit JSON & HTML report."""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import tempfile
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Any

QA_PATTERN = re.compile(r"(?:^|\n)\s*(?:Q\s*[:：]|A\s*[:：]|问\s*[:：]|答\s*[:：])", re.IGNORECASE)
BARE_8HEX_PATTERN = re.compile(r"(?<![0-9A-Fa-f/-])[0-9A-Fa-f]{8}(?![0-9A-Fa-f-])")
DISCIPLINE_TAG_LINE = re.compile(r"`(#[^`\s]+)`")

EXPECTED_ROOT_COLOR = {
    "概念卡": 4,   # 黄 4
    "课题卡": 9,   # 深绿 9
}


def load_active_discipline_tags(path: Path | None) -> set[str]:
    if not path or not path.exists():
        return set()
    tags: set[str] = set()
    in_legacy = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("#") and ("legacy" in line.lower() or "历史例外" in line):
            in_legacy = True
        elif line.startswith("## ") and in_legacy:
            in_legacy = False
        if in_legacy:
            continue
        if "legacy-exception" in line:
            continue
        for m in DISCIPLINE_TAG_LINE.findall(line):
            if m.count("/") >= 2:
                tags.add(m)
    return tags


def collect_excluded_ids(nodes: list[dict[str, Any]], exclude_titles: set[str]) -> set[str]:
    children_map: dict[str, list[str]] = defaultdict(list)
    excluded_roots: list[str] = []
    for n in nodes:
        nid = n["noteid"]
        parent = n.get("parent")
        if parent:
            children_map[parent].append(nid)
        if not parent and (n.get("title") or "").strip().lower() in exclude_titles:
            excluded_roots.append(nid)

    excluded: set[str] = set()
    q = deque(excluded_roots)
    while q:
        cur = q.popleft()
        if cur in excluded:
            continue
        excluded.add(cur)
        for ch in children_map.get(cur, []):
            q.append(ch)
    return excluded


def build_root_lookup(nodes: list[dict[str, Any]]) -> dict[str, str]:
    parent_map = {n["noteid"]: n.get("parent") for n in nodes}
    root_of: dict[str, str] = {}
    for n in nodes:
        cur = n["noteid"]
        seen: set[str] = set()
        while parent_map.get(cur) and parent_map[cur] not in seen:
            seen.add(cur)
            cur = parent_map[cur]
        root_of[n["noteid"]] = cur
    return root_of


def extract_domain(root_node: dict[str, Any], active_tags: set[str]) -> str:
    tags = root_node.get("hashtags") or []
    for t in tags:
        if active_tags and t in active_tags:
            parts = t.split("/")
            return "/".join(parts[:2]) if len(parts) >= 2 else parts[0]
    for t in tags:
        if t.count("/") >= 2:
            parts = t.split("/")
            return "/".join(parts[:2])
    return "未打标"


def analyze(
    moc: dict[str, Any],
    rel: dict[str, Any],
    active_tags: set[str],
    exclude_titles: set[str],
) -> dict[str, Any]:
    all_nodes: list[dict[str, Any]] = moc.get("nodes") or []
    excluded_ids = collect_excluded_ids(all_nodes, exclude_titles)
    nodes = [n for n in all_nodes if n["noteid"] not in excluded_ids]
    node_by_id = {n["noteid"]: n for n in nodes}
    root_of = build_root_lookup(all_nodes)

    top_roots = [n for n in nodes if not n.get("parent")]
    top_root_ids = {n["noteid"] for n in top_roots}

    descendants_by_root: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for n in nodes:
        rid = root_of.get(n["noteid"])
        if rid in top_root_ids and n["noteid"] != rid:
            descendants_by_root[rid].append(n)

    depth_hist = Counter(int(n.get("depth") or 0) for n in nodes)
    max_depth = max(depth_hist.keys(), default=0)

    # 1. Depth > 3 & submap roots
    deep_nodes = [
        {"noteid": n["noteid"], "depth": n.get("depth"), "rootId": root_of.get(n["noteid"]), "path": n.get("path", "")}
        for n in nodes
        if int(n.get("depth") or 0) > 3
    ]
    submap_roots = [
        {"noteid": n["noteid"], "title": n.get("title", ""), "path": n.get("path", "")}
        for n in nodes
        if n.get("isSubMapRoot")
    ]

    # 2. Nested roots, unclassified, untitled top roots
    nested_roots = [
        {"noteid": n["noteid"], "role": n.get("role"), "title": n.get("title", ""), "path": n.get("path", "")}
        for n in nodes
        if n.get("parent") and n.get("role") in ("概念卡", "课题卡")
    ]
    unclassified_nodes = [
        {"noteid": n["noteid"], "title": n.get("title", ""), "depth": n.get("depth"), "path": n.get("path", "")}
        for n in nodes
        if n.get("role") == "未分类" and (not n.get("parent") or (n.get("title") or "").strip())
    ]
    local_atomic_cards = [
        {"noteid": n["noteid"], "depth": n.get("depth"), "path": n.get("path", "")}
        for n in nodes
        if n.get("role") == "未分类" and n.get("parent") and not (n.get("title") or "").strip()
    ]
    untitled_top_roots = [
        {"noteid": n["noteid"], "bodyPreview": (n.get("bodyPreview") or "")[:80]}
        for n in top_roots
        if not (n.get("title") or "").strip()
    ]

    # 3. Metadata drift (root tags/colors, reference card tags/titles)
    missing_discipline_roots: list[dict[str, Any]] = []
    non_whitelist_tag_roots: list[dict[str, Any]] = []
    color_mismatch_roots: list[dict[str, Any]] = []
    ref_with_tags: list[dict[str, Any]] = []
    ref_with_title: list[dict[str, Any]] = []

    for r in top_roots:
        if r.get("isReference"):
            continue
        tags = r.get("hashtags") or []
        disc_tags = [t for t in tags if t.count("/") >= 2]
        if not disc_tags:
            missing_discipline_roots.append({"noteid": r["noteid"], "title": r.get("title", ""), "role": r.get("role")})
        elif active_tags:
            bad = [t for t in disc_tags if t not in active_tags]
            if bad:
                non_whitelist_tag_roots.append({"noteid": r["noteid"], "title": r.get("title", ""), "tags": bad})
        expected_c = EXPECTED_ROOT_COLOR.get(r.get("role", ""))
        if expected_c is not None and r.get("colorIndex") != expected_c:
            color_mismatch_roots.append({
                "noteid": r["noteid"],
                "title": r.get("title", ""),
                "role": r.get("role"),
                "actualColor": r.get("colorIndex"),
                "expectedColor": expected_c,
            })

    for n in nodes:
        if n.get("isReference"):
            if n.get("hashtags"):
                ref_with_tags.append({"noteid": n["noteid"], "tags": n["hashtags"], "rootId": root_of.get(n["noteid"])})
            if (n.get("title") or "").strip():
                ref_with_title.append({"noteid": n["noteid"], "title": n.get("title", ""), "rootId": root_of.get(n["noteid"])})

    # 4. Duplicate sourceNoteId among non-inbox reference cards
    src_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for n in nodes:
        if n.get("isReference") and n.get("sourceNoteId"):
            src_groups[n["sourceNoteId"]].append(n)
    duplicate_sources = [
        {
            "sourceNoteId": sid,
            "count": len(items),
            "noteids": [x["noteid"] for x in items],
            "roots": [node_by_id.get(root_of.get(x["noteid"], ""), {}).get("title", "") for x in items],
        }
        for sid, items in src_groups.items()
        if len(items) > 1
    ]

    # 5. Suspected legacy Q/A cards
    qa_suspects = [
        {
            "noteid": n["noteid"],
            "rootTitle": node_by_id.get(root_of.get(n["noteid"], ""), {}).get("title", ""),
            "preview": (n.get("bodyPreview") or "")[:100],
        }
        for n in nodes
        if n.get("isReference") and QA_PATTERN.search(n.get("bodyText") or "")
    ]

    # 6. Relations health & root-level graph connectivity
    relations: list[dict[str, Any]] = []
    for edge in rel.get("relations") or []:
        s_id = (edge.get("source") or {}).get("noteid")
        t_id = (edge.get("target") or {}).get("noteid")
        if s_id in excluded_ids or t_id in excluded_ids:
            continue
        relations.append(edge)

    rel_type_counts = Counter(e.get("relation") or "未知" for e in relations)
    invalid_comments = rel.get("invalidComments") or []
    duplicate_keys = rel.get("duplicateKeys") or []
    same_source_warnings = rel.get("sameSourceWarnings") or []

    # Root-level undirected graph for connectivity
    adj: dict[str, set[str]] = defaultdict(set)
    connected_roots: set[str] = set()
    for e in relations:
        s_root = root_of.get((e.get("source") or {}).get("noteid", ""))
        t_root = root_of.get((e.get("target") or {}).get("noteid", ""))
        if s_root in top_root_ids and t_root in top_root_ids:
            connected_roots.add(s_root)
            connected_roots.add(t_root)
            if s_root != t_root:
                adj[s_root].add(t_root)
                adj[t_root].add(s_root)

    non_empty_roots = [r for r in top_roots if len(descendants_by_root.get(r["noteid"], [])) > 0]
    empty_roots = [r for r in top_roots if len(descendants_by_root.get(r["noteid"], [])) == 0]
    isolated_non_empty_roots = [
        {
            "noteid": r["noteid"],
            "title": r.get("title", ""),
            "domain": extract_domain(r, active_tags),
            "descendants": len(descendants_by_root.get(r["noteid"], [])),
        }
        for r in non_empty_roots
        if r["noteid"] not in connected_roots
    ]

    # Connected components among non-empty roots
    visited: set[str] = set()
    components: list[list[str]] = []
    non_empty_ids = {r["noteid"] for r in non_empty_roots}
    for rid in non_empty_ids:
        if rid in visited:
            continue
        comp: list[str] = []
        q = deque([rid])
        visited.add(rid)
        while q:
            cur = q.popleft()
            comp.append(cur)
            for nxt in adj.get(cur, set()):
                if nxt in non_empty_ids and nxt not in visited:
                    visited.add(nxt)
                    q.append(nxt)
        components.append(comp)
    components.sort(key=len, reverse=True)
    largest_cc_size = len(components[0]) if components else 0

    # Domain breakdown
    domain_stats: dict[str, dict[str, Any]] = {}
    for r in top_roots:
        dom = extract_domain(r, active_tags)
        st = domain_stats.setdefault(dom, {
            "domain": dom,
            "totalRoots": 0,
            "nonEmptyRoots": 0,
            "connectedNonEmpty": 0,
            "isolatedNonEmpty": 0,
            "descendants": 0,
            "isolatedTitles": [],
        })
        st["totalRoots"] += 1
        desc_cnt = len(descendants_by_root.get(r["noteid"], []))
        st["descendants"] += desc_cnt
        if desc_cnt > 0:
            st["nonEmptyRoots"] += 1
            if r["noteid"] in connected_roots:
                st["connectedNonEmpty"] += 1
            else:
                st["isolatedNonEmpty"] += 1
                st["isolatedTitles"].append(r.get("title") or r["noteid"][:8])

    domain_rows = sorted(
        domain_stats.values(),
        key=lambda x: (-x["isolatedNonEmpty"], -x["nonEmptyRoots"], x["domain"]),
    )

    # Candidate generation (Strong / Worth exploring / Speculative)
    candidates: list[dict[str, Any]] = []

    structural_hard = len(deep_nodes) + len(submap_roots) + len(nested_roots) + len(unclassified_nodes) + len(untitled_top_roots)
    if structural_hard > 0:
        candidates.append({
            "id": "cand-skeleton",
            "title": "骨架拍平与嵌套根清理",
            "strength": "Strong",
            "scope": f"超深 {len(deep_nodes)} / 子脑图 {len(submap_roots)} / 嵌套根 {len(nested_roots)} / 未分类 {len(unclassified_nodes)} / 无标题根 {len(untitled_top_roots)}",
            "problem": "存在超过 3 层的深链或嵌套/未分类骨架节点，破坏独立顶层根与折叠浏览体验。",
            "solution": "将嵌套概念/课题卡统一拆出至中转根拖至顶层，拍平无效长链至深度 ≤ 3，补齐无标题根。",
            "wins": ["树深收敛至 ≤ 3", "消除嵌套根与子脑图残留", "顶层入口边界清晰"],
            "beforeMermaid": f"flowchart TD\n  R[顶层根] --> N1[嵌套子根/超深链: {structural_hard}项]\n  N1 --> L1[原子卡深层嵌套]\n  classDef bad stroke:#dc2626,stroke-width:2px;\n  class N1 bad",
            "afterMermaid": "flowchart TD\n  R1[独立顶层根 A] --> C1[命题簇 ≤3层]\n  R2[独立顶层根 B] --> C2[命题簇 ≤3层]\n  R1 -.语义关系.-> R2\n  classDef good stroke:#059669,stroke-width:2px;\n  class R1,R2 good",
        })

    meta_hard = len(missing_discipline_roots) + len(non_whitelist_tag_roots) + len(color_mismatch_roots) + len(ref_with_tags) + len(ref_with_title)
    if meta_hard > 0:
        candidates.append({
            "id": "cand-metadata",
            "title": "元数据标准化（国标标签 / 根色 / 引用卡洁净）",
            "strength": "Strong" if (missing_discipline_roots or non_whitelist_tag_roots or ref_with_tags) else "Worth exploring",
            "scope": f"缺标根 {len(missing_discipline_roots)} / 非白名单标 {len(non_whitelist_tag_roots)} / 根色漂移 {len(color_mismatch_roots)} / 引用卡带标 {len(ref_with_tags)} / 引用卡带标题 {len(ref_with_title)}",
            "problem": "部分非引用根未严格落入 GB/T 13745-2009 白名单或标准色，或引用卡携带了非法标签/标题。",
            "solution": "批量对齐非引用根学科标签与角色色（绝不改引用卡颜色），清理引用卡非法标签与语义普通标题。",
            "wins": ["100% 顶层根纳入受控学科白名单", "同名概念可精确消歧", "引用卡正文与复习色零污染"],
            "beforeMermaid": f"flowchart LR\n  M[元数据漂移: {meta_hard}项] --> D[跨学科检索与消歧失效]\n  classDef bad stroke:#dc2626,stroke-width:2px;\n  class M bad",
            "afterMermaid": "flowchart LR\n  T[GB/T 13745 三级标 + 标准根色] --> Q[精确检索与脚本零报错]\n  classDef good stroke:#059669,stroke-width:2px;\n  class T good",
        })

    rel_hard = len(invalid_comments) + len(duplicate_keys) + len(same_source_warnings)
    if rel_hard > 0 or duplicate_sources:
        candidates.append({
            "id": "cand-rel-dup",
            "title": "关系语法修复与存量重复引用卡清理",
            "strength": "Strong",
            "scope": f"无效关系 {len(invalid_comments)} / 重复键 {len(duplicate_keys)} / 同源提醒 {len(same_source_warnings)} / 重复源卡组 {len(duplicate_sources)}",
            "problem": "关系评论存在语法/重复异常，或同一源卡在非 inbox 知识树中重复挂接。",
            "solution": "按 conventions.md 修正关系评论格式，经 4 条机械护栏核验后安全删除冗余引用卡（保留源卡）。",
            "wins": ["关系索引 0 报错", "消除重复引用分叉", "源学习集零损失"],
            "beforeMermaid": f"flowchart LR\n  E[关系异常 {rel_hard} / 重复源 {len(duplicate_sources)}] --> X[索引失真]\n  classDef bad stroke:#dc2626,stroke-width:2px;\n  class E bad",
            "afterMermaid": "flowchart LR\n  V[audit_zettelkasten_plan 校验] --> OK[0 无效 / 0 重复]\n  classDef good stroke:#059669,stroke-width:2px;\n  class OK good",
        })

    if qa_suspects:
        candidates.append({
            "id": "cand-qa",
            "title": "疑似旧问答体原子卡复审与陈述句对齐",
            "strength": "Worth exploring",
            "scope": f"命中问答体信号 {len(qa_suspects)} 张引用卡",
            "problem": "问答体混入知识树正文会割裂阅读与命题簇浏览体验。",
            "solution": "按 cognitive-card-prompt.md 逐卡复核，实质合格者将源卡背面改写为可独立阅读的陈述句（保留复习正面）。",
            "wins": ["知识树正文统一为陈述命题", "复习正面检索不受影响", "命题簇可读性提升"],
            "beforeMermaid": f"flowchart LR\n  QA[疑似问答体: {len(qa_suspects)}张] --> R[阅读链路割裂]\n  classDef warn stroke:#d97706,stroke-width:2px;\n  class QA warn",
            "afterMermaid": "flowchart LR\n  S[陈述句原子卡] --> C[顺滑折叠命题簇]\n  classDef good stroke:#059669,stroke-width:2px;\n  class S good",
        })

    # Domain isolation candidates
    for row in domain_rows:
        if row["isolatedNonEmpty"] >= 2:
            rate = (row["connectedNonEmpty"] / row["nonEmptyRoots"] * 100) if row["nonEmptyRoots"] else 100.0
            strength = "Strong" if (row["isolatedNonEmpty"] >= 5 or rate < 50.0) else "Worth exploring"
            sample_titles = "、".join(row["isolatedTitles"][:5])
            candidates.append({
                "id": f"cand-iso-{abs(hash(row['domain'])) % 100000}",
                "title": f"连通孤立非空根：{row['domain']}",
                "strength": strength,
                "scope": f"孤立非空根 {row['isolatedNonEmpty']} / {row['nonEmptyRoots']}（连通率 {rate:.1f}%）；示例：{sample_titles}",
                "problem": f"{row['domain']} 下有 {row['isolatedNonEmpty']} 个已有原子卡的顶层根尚未接入关系网，主题思辨时难以触发跨主题碰撞与按需溯源。",
                "solution": "按领域分批审阅孤立根命题，补建高信噪比 因果 / 支持 / 相关（含共同维度）关系并汇入主干网。",
                "wins": [f"{row['domain']} 连通率提升至 ≥ 85%", "打通跨主题语义连接", "支撑 ob-theme-review 跨课题对撞与溯源"],
                "beforeMermaid": f"flowchart LR\n  A[已连通 {row['connectedNonEmpty']} 根]\n  B[孤立根 {row['isolatedNonEmpty']} 根]\n  classDef warn stroke:#d97706,stroke-width:2px;\n  class B warn",
                "afterMermaid": f"flowchart LR\n  A[领域主干网] <-->|因果/相关| B[新接入 {row['isolatedNonEmpty']} 根]\n  classDef good stroke:#059669,stroke-width:2px;\n  class A,B good",
            })

    if empty_roots and not candidates:
        candidates.append({
            "id": "cand-empty-roots",
            "title": "空骨架根例行巡检与原生标题链接核对",
            "strength": "Speculative",
            "scope": f"空骨架顶层根 {len(empty_roots)} 个（当前结构与关系均健康）",
            "problem": "全库已无硬性结构债；存在若干 0 子卡空骨架根，可按需核对其是否仍被原生标题链接引用或需补充命题。",
            "solution": "保持现有架构豁免（默认保留空骨架根），仅在进入对应主题学习时顺手补充原子卡或原生单向链接。",
            "wins": ["零破坏性变更", "维持全库高连通健康态", "与下一步蒸馏自然衔接"],
            "beforeMermaid": f"flowchart LR\n  E[空骨架根: {len(empty_roots)}个] -.原生标题占位.-> M[主干网 {largest_cc_size}根]",
            "afterMermaid": "flowchart LR\n  E[按需充实或保持占位] --> M[知识树持续健康]\n  classDef good stroke:#059669,stroke-width:2px;\n  class M good",
        })

    strength_rank = {"Strong": 0, "Worth exploring": 1, "Speculative": 2}
    candidates.sort(key=lambda c: strength_rank.get(c["strength"], 9))

    non_empty_count = len(non_empty_roots)
    connected_non_empty_count = non_empty_count - len(isolated_non_empty_roots)
    coverage_pct = round((connected_non_empty_count / non_empty_count * 100), 1) if non_empty_count else 100.0

    return {
        "studySet": moc.get("studySet", "知识树"),
        "topicid": moc.get("topicid", ""),
        "generatedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "excludedTitles": sorted(exclude_titles),
        "excludedNodeCount": len(excluded_ids),
        "summary": {
            "nonInboxNodes": len(nodes),
            "topRoots": len(top_roots),
            "nonEmptyRoots": non_empty_count,
            "emptyRoots": len(empty_roots),
            "referenceCards": sum(1 for n in nodes if n.get("isReference")),
            "maxDepth": max_depth,
            "depthHistogram": dict(sorted(depth_hist.items())),
            "relationCount": len(relations),
            "relationTypes": dict(rel_type_counts),
            "connectedNonEmptyRoots": connected_non_empty_count,
            "isolatedNonEmptyRoots": len(isolated_non_empty_roots),
            "connectivityPct": coverage_pct,
            "largestComponentSize": largest_cc_size,
            "componentCount": len(components),
            "hardStructuralIssues": structural_hard,
            "metadataIssues": meta_hard,
            "relationIssues": rel_hard,
            "duplicateSourceGroups": len(duplicate_sources),
            "qaSuspects": len(qa_suspects),
        },
        "domains": domain_rows,
        "issues": {
            "deepNodes": deep_nodes,
            "submapRoots": submap_roots,
            "nestedRoots": nested_roots,
            "unclassifiedNodes": unclassified_nodes,
            "localAtomicCards": local_atomic_cards,
            "untitledTopRoots": untitled_top_roots,
            "missingDisciplineRoots": missing_discipline_roots,
            "nonWhitelistTagRoots": non_whitelist_tag_roots,
            "colorMismatchRoots": color_mismatch_roots,
            "refWithTags": ref_with_tags,
            "refWithTitle": ref_with_title,
            "duplicateSources": duplicate_sources,
            "qaSuspects": qa_suspects,
            "isolatedNonEmptyRoots": isolated_non_empty_roots,
            "invalidComments": invalid_comments,
            "duplicateKeys": duplicate_keys,
            "sameSourceWarnings": same_source_warnings,
        },
        "candidates": candidates,
        "topRecommendation": candidates[0] if candidates else None,
    }


def badge_class(strength: str) -> str:
    if strength == "Strong":
        return "bg-emerald-100 text-emerald-800 border-emerald-300"
    if strength == "Worth exploring":
        return "bg-amber-100 text-amber-800 border-amber-300"
    return "bg-slate-100 text-slate-700 border-slate-300"


def render_html(report: dict[str, Any]) -> str:
    s = report["summary"]
    esc = html.escape
    top = report.get("topRecommendation")

    top_html = ""
    if top:
        top_html = f"""
        <section id="top-recommendation" class="rounded-xl border-2 border-emerald-600 bg-white p-6 shadow-sm">
          <div class="flex items-center justify-between gap-4">
            <span class="text-xs font-semibold uppercase tracking-wider text-emerald-700">Top Recommendation</span>
            <span class="rounded-full border px-2.5 py-0.5 text-xs font-medium {badge_class(top['strength'])}">{esc(top['strength'])}</span>
          </div>
          <h2 class="mt-2 text-xl font-bold text-slate-900">{esc(top['title'])}</h2>
          <p class="mt-1 text-sm text-slate-600">{esc(top['problem'])}</p>
          <a href="#{esc(top['id'])}" class="mt-3 inline-block text-sm font-medium text-emerald-700 hover:underline">查看候选详情 →</a>
        </section>
        """

    cand_cards: list[str] = []
    for c in report["candidates"]:
        wins_li = "".join(f"<li class='text-sm text-slate-700'>• {esc(w)}</li>" for w in c["wins"])
        cand_cards.append(f"""
        <article id="{esc(c['id'])}" class="rounded-xl border border-slate-200 bg-white p-6 shadow-sm space-y-4">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h3 class="text-lg font-bold text-slate-900">{esc(c['title'])}</h3>
            <span class="rounded-full border px-2.5 py-0.5 text-xs font-medium {badge_class(c['strength'])}">{esc(c['strength'])}</span>
          </div>
          <p class="font-mono text-xs text-slate-500">{esc(c['scope'])}</p>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div class="rounded-lg border border-slate-200 bg-stone-50 p-3">
              <div class="text-xs uppercase tracking-wider text-slate-500 mb-2">Before</div>
              <pre class="mermaid">{esc(c['beforeMermaid'])}</pre>
            </div>
            <div class="rounded-lg border border-slate-200 bg-stone-50 p-3">
              <div class="text-xs uppercase tracking-wider text-slate-500 mb-2">After</div>
              <pre class="mermaid">{esc(c['afterMermaid'])}</pre>
            </div>
          </div>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
            <div><span class="font-semibold text-slate-800">问题：</span><span class="text-slate-600">{esc(c['problem'])}</span></div>
            <div><span class="font-semibold text-slate-800">方案：</span><span class="text-slate-600">{esc(c['solution'])}</span></div>
          </div>
          <div>
            <div class="text-xs uppercase tracking-wider text-slate-500 mb-1">收益</div>
            <ul class="space-y-1">{wins_li}</ul>
          </div>
        </article>
        """)

    domain_rows_html: list[str] = []
    for d in report["domains"]:
        rate = (d["connectedNonEmpty"] / d["nonEmptyRoots"] * 100) if d["nonEmptyRoots"] else 100.0
        iso_badge = "text-amber-700 font-semibold" if d["isolatedNonEmpty"] > 0 else "text-emerald-700"
        sample = "、".join(d["isolatedTitles"][:4]) + ("…" if len(d["isolatedTitles"]) > 4 else "")
        domain_rows_html.append(f"""
        <tr class="border-t border-slate-100">
          <td class="py-2 pr-4 font-mono text-xs text-slate-800">{esc(d['domain'])}</td>
          <td class="py-2 px-3 text-right text-sm">{d['totalRoots']}</td>
          <td class="py-2 px-3 text-right text-sm">{d['nonEmptyRoots']}</td>
          <td class="py-2 px-3 text-right text-sm">{d['connectedNonEmpty']} ({rate:.0f}%)</td>
          <td class="py-2 px-3 text-right text-sm {iso_badge}">{d['isolatedNonEmpty']}</td>
          <td class="py-2 pl-4 text-xs text-slate-500">{esc(sample) if sample else '—'}</td>
        </tr>
        """)

    total_hard = s["hardStructuralIssues"] + s["metadataIssues"] + s["relationIssues"] + s["duplicateSourceGroups"]
    kpi_cards = [
        ("非 inbox 节点 / 顶层根", f"{s['nonInboxNodes']} / {s['topRoots']}", f"非空根 {s['nonEmptyRoots']} · 空骨架 {s['emptyRoots']}"),
        ("最大树深", f"≤ {s['maxDepth']}", f"分布 {s['depthHistogram']}"),
        ("合法语义关系", f"{s['relationCount']}", " · ".join(f"{k} {v}" for k, v in s["relationTypes"].items()) or "0"),
        ("非空根连通率", f"{s['connectivityPct']}%", f"{s['connectedNonEmptyRoots']}/{s['nonEmptyRoots']} · 最大分量 {s['largestComponentSize']} 根"),
        ("硬性结构 / 元数据告警", f"{total_hard}", f"结构 {s['hardStructuralIssues']} · 元数据 {s['metadataIssues']} · 关系 {s['relationIssues']} · 重复 {s['duplicateSourceGroups']}"),
        ("疑似旧问答体", f"{s['qaSuspects']}", f"已排除 {report['excludedNodeCount']} 个 inbox 节点"),
    ]
    kpi_html = "".join(f"""
    <div class="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div class="text-xs uppercase tracking-wider text-slate-500">{esc(label)}</div>
      <div class="mt-1 text-2xl font-bold text-slate-900">{esc(val)}</div>
      <div class="mt-1 text-xs text-slate-500">{esc(sub)}</div>
    </div>
    """ for label, val, sub in kpi_cards)

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <title>MarginNote 知识树体检报告 · {esc(report['studySet'])}</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <script type="module">
    import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
    mermaid.initialize({{ startOnLoad: true, theme: "neutral", securityLevel: "loose" }});
  </script>
</head>
<body class="bg-stone-50 text-slate-900 font-sans">
  <main class="max-w-5xl mx-auto px-6 py-10 space-y-10">
    <header class="border-b border-slate-200 pb-5">
      <div class="text-xs uppercase tracking-wider text-slate-500">MarginNote Knowledge Tree Audit</div>
      <h1 class="mt-1 text-3xl font-bold text-slate-900">《{esc(report['studySet'])}》存量健康度体检报告</h1>
      <p class="mt-2 text-xs font-mono text-slate-500">生成时间：{esc(report['generatedAt'])} · 排除子树：{esc(', '.join(report['excludedTitles']))}（{report['excludedNodeCount']} 节点）</p>
    </header>

    <section class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
      {kpi_html}
    </section>

    {top_html}

    <section id="candidates" class="space-y-6">
      <h2 class="text-xl font-bold text-slate-900">候选治理批次（按优先级排序）</h2>
      {''.join(cand_cards) if cand_cards else '<div class="rounded-xl border border-emerald-200 bg-emerald-50 p-6 text-sm text-emerald-800">当前无待治理项，知识树处于健康状态。</div>'}
    </section>

    <section id="domains" class="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <h2 class="text-xl font-bold text-slate-900 mb-4">分学科连通性与孤岛矩阵</h2>
      <div class="overflow-x-auto">
        <table class="w-full text-left border-collapse">
          <thead>
            <tr class="text-xs uppercase tracking-wider text-slate-500 border-b border-slate-200">
              <th class="py-2 pr-4">学科领域</th>
              <th class="py-2 px-3 text-right">顶层根</th>
              <th class="py-2 px-3 text-right">非空根</th>
              <th class="py-2 px-3 text-right">已连通</th>
              <th class="py-2 px-3 text-right">孤立非空根</th>
              <th class="py-2 pl-4">孤立根示例</th>
            </tr>
          </thead>
          <tbody>
            {''.join(domain_rows_html)}
          </tbody>
        </table>
      </div>
    </section>
  </main>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit MarginNote knowledge tree health from moc-index.json and relations.json.")
    parser.add_argument("--moc-json", required=True, help="Path to moc-index.json produced by mn_moc_index.py")
    parser.add_argument("--rel-json", required=True, help="Path to relations.json produced by mn_relation_index.py")
    parser.add_argument("--discipline-tags", default="", help="Path to discipline-tags.md whitelist")
    parser.add_argument("--exclude-root-title", action="append", default=["inbox"], help="Top-level root title to exclude (repeatable)")
    parser.add_argument("--json-out", default="", help="Output path for structured audit JSON")
    parser.add_argument("--html-out", default="", help="Output path for self-contained HTML report")
    args = parser.parse_args()

    moc = json.loads(Path(args.moc_json).read_text(encoding="utf-8"))
    rel = json.loads(Path(args.rel_json).read_text(encoding="utf-8"))

    tags_path = Path(args.discipline_tags) if args.discipline_tags else (
        Path(__file__).resolve().parent.parent.parent / "mn-zettelkasten" / "references" / "discipline-tags.md"
    )
    active_tags = load_active_discipline_tags(tags_path)
    exclude_titles = {t.strip().lower() for t in args.exclude_root_title if t.strip()}

    report = analyze(moc, rel, active_tags, exclude_titles)

    if args.json_out:
        out_p = Path(args.json_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    html_out = args.html_out
    if not html_out:
        ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        html_out = os.path.join(tempfile.gettempdir(), f"mn-audit-{ts}.html")
    html_p = Path(html_out)
    html_p.parent.mkdir(parents=True, exist_ok=True)
    html_p.write_text(render_html(report), encoding="utf-8")

    print(json.dumps({
        "ok": True,
        "summary": report["summary"],
        "candidateCount": len(report["candidates"]),
        "topRecommendation": (report["topRecommendation"] or {}).get("title"),
        "jsonOut": str(Path(args.json_out).resolve()) if args.json_out else None,
        "htmlOut": str(html_p.resolve()),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
