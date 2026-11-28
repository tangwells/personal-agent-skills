#!/usr/bin/env python3
"""Read-only offline query and evidence-pack extractor for MarginNote JSON snapshots.

Reads <vault>/.mn-snapshot/{moc-index.json,relations.json,snapshot-meta.json}
(or explicit paths) without touching MarginNote Bridge or modifying any files.
"""

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ob_mn_sync_check as sync_check  # noqa: E402


UUID_FULL_RE = re.compile(r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$")
HEX_PREFIX_RE = re.compile(r"^[0-9A-Fa-f-]{8,}$")


def resolve_snapshot_files(vault_arg=None, snapshot_dir_arg=None, moc_json_arg=None, rel_json_arg=None):
    """Locate snapshot JSON files without requiring MarginNote Bridge."""
    snap_dir = None
    if snapshot_dir_arg:
        snap_dir = Path(snapshot_dir_arg).expanduser().resolve()
    elif not (moc_json_arg and rel_json_arg):
        vault = sync_check.resolve_vault(vault_arg)
        snap_dir = vault / ".mn-snapshot"
    elif moc_json_arg:
        snap_dir = Path(moc_json_arg).expanduser().resolve().parent

    moc_path = Path(moc_json_arg).expanduser().resolve() if moc_json_arg else (snap_dir / "moc-index.json")
    rel_path = Path(rel_json_arg).expanduser().resolve() if rel_json_arg else (snap_dir / "relations.json")

    missing = [str(p) for p in (moc_path, rel_path) if not p.is_file()]
    if missing:
        raise SystemExit(
            f"找不到离线快照文件（{', '.join(missing)}）；"
            "请在个人电脑运行 mn_export_snapshot.py 导出后再复制到本机。"
        )

    moc_data = json.loads(moc_path.read_text(encoding="utf-8"))
    rel_data = json.loads(rel_path.read_text(encoding="utf-8"))
    snap_meta = sync_check.read_snapshot_meta(snap_dir, moc_data)
    return moc_data, rel_data, snap_meta, snap_dir


def build_root_lookup(graph):
    """Map every nodeid to its top-level root noteid."""
    nodes_by_id = graph["nodes_by_id"]
    root_of = {}
    for nid in nodes_by_id:
        cur = nid
        seen = set()
        while True:
            node = nodes_by_id.get(cur)
            parent = node.get("parent") if node else None
            if not parent or parent not in nodes_by_id or parent in seen:
                break
            seen.add(cur)
            cur = parent
        root_of[nid] = cur
    return root_of


def build_inbox_ids(graph):
    """Return all nodeids belonging to the top-level inbox subtree."""
    inbox_ids = set()
    for nid in graph["children_by_parent"].get(None, []):
        node = graph["nodes_by_id"].get(nid) or {}
        if (node.get("title") or "").strip().lower() == "inbox":
            inbox_ids.add(nid)
            inbox_ids.update(graph["subtree_ids"](nid))
    return inbox_ids


def format_card_record(node, depth_override=None):
    """Build normalized full card dict preserving provenance and parts."""
    return {
        "noteid": node["noteid"],
        "parent": node.get("parent"),
        "depth": depth_override if depth_override is not None else node.get("depth", 0),
        "title": (node.get("title") or "").strip(),
        "role": node.get("role") or "未分类",
        "colorIndex": node.get("colorIndex"),
        "isReference": bool(node.get("isReference")),
        "sourceNoteId": node.get("sourceNoteId"),
        "sourceStudySet": node.get("sourceStudySet"),
        "hashtags": node.get("hashtags") or [],
        "topicContracts": node.get("topicContracts") or [],
        "bodyText": (node.get("bodyText") or "").strip(),
        "parts": node.get("parts") or [],
        "reference": node.get("reference") or "",
        "section": node.get("section") or "",
        "topic": node.get("topic") or "",
        "sourceAnchor": node.get("sourceAnchor") or {},
        "origin": (node.get("origin") or "").strip(),
        "path": node.get("path") or "",
    }


def enrich_edge(edge, nodes_by_id, root_of, scope_ids=None):
    """Attach node/root titles and scope direction to an edge."""
    owner_id = edge["owner_noteid"]
    target_id = edge["target_noteid"]
    src_node = nodes_by_id.get(owner_id) or {}
    tgt_node = nodes_by_id.get(target_id) or {}
    src_root_id = root_of.get(owner_id)
    tgt_root_id = root_of.get(target_id)
    src_root_title = ((nodes_by_id.get(src_root_id) or {}).get("title") or "").strip() if src_root_id else ""
    tgt_root_title = ((nodes_by_id.get(tgt_root_id) or {}).get("title") or "").strip() if tgt_root_id else ""

    direction = None
    if scope_ids is not None:
        in_src = owner_id in scope_ids
        in_tgt = target_id in scope_ids
        if in_src and in_tgt:
            direction = "internal"
        elif in_src:
            direction = "outbound"
        elif in_tgt:
            direction = "inbound"

    return {
        "edgeId": edge["edgeId"],
        "relation": edge["relation"],
        "arrow": edge["arrow"],
        "is_conflict": bool(edge["is_conflict"]),
        "direction": direction,
        "qualifier": edge["qualifier"],
        "owner_noteid": owner_id,
        "target_noteid": target_id,
        "source_title": edge["source_title"] or (src_node.get("title") or "").strip(),
        "source_preview": edge["source_preview"] or (src_node.get("bodyPreview") or "").strip(),
        "source_root_id": src_root_id,
        "source_root_title": src_root_title,
        "target_title": edge["target_title"] or (tgt_node.get("title") or "").strip() or edge["display"],
        "target_preview": edge["target_preview"] or (tgt_node.get("bodyPreview") or "").strip(),
        "target_root_id": tgt_root_id,
        "target_root_title": tgt_root_title,
    }


def collect_dfs_descendants(root_id, graph):
    """Collect descendants in DFS tree order with cycle guard."""
    nodes_by_id = graph["nodes_by_id"]
    children_by_parent = graph["children_by_parent"]
    visited = {root_id}
    ordered = []

    def walk(parent_id, depth):
        for child_id in children_by_parent.get(parent_id, []):
            if child_id in visited:
                continue
            visited.add(child_id)
            node = nodes_by_id.get(child_id)
            if node:
                ordered.append(format_card_record(node, depth_override=depth))
            walk(child_id, depth + 1)

    walk(root_id, 1)
    return ordered


def select_root(selector, graph):
    """Resolve --root selector by UUID, >=8-char prefix, exact token, or unique substring."""
    top_roots = graph["top_roots_by_id"]
    raw = (selector or "").strip()
    if not raw:
        return None, []

    upper = raw.upper()
    if UUID_FULL_RE.match(upper):
        node = top_roots.get(upper)
        return (node, [node] if node else [])

    if HEX_PREFIX_RE.match(upper):
        prefix_matches = [n for nid, n in sorted(top_roots.items()) if nid.startswith(upper)]
        if len(prefix_matches) == 1:
            return prefix_matches[0], prefix_matches
        if len(prefix_matches) > 1:
            return None, prefix_matches

    norm_sel = sync_check.normalize_token(raw)
    exact_matches = []
    if norm_sel:
        for _, node in sorted(top_roots.items()):
            title = (node.get("title") or "").strip()
            tokens = sync_check.root_title_tokens(title)
            if norm_sel == sync_check.normalize_token(title) or norm_sel in tokens:
                exact_matches.append(node)
        if len(exact_matches) == 1:
            return exact_matches[0], exact_matches
        if len(exact_matches) > 1:
            return None, exact_matches

    lower_raw = raw.lower()
    sub_matches = []
    for _, node in sorted(top_roots.items()):
        title = (node.get("title") or "").strip()
        if lower_raw in title.lower() or (norm_sel and norm_sel in sync_check.normalize_token(title)):
            sub_matches.append(node)
    if len(sub_matches) == 1:
        return sub_matches[0], sub_matches
    return None, sub_matches


def select_note(selector, graph):
    """Resolve --note selector by exact 36-char UUID or unique >=8-char prefix."""
    nodes_by_id = graph["nodes_by_id"]
    upper = (selector or "").strip().upper()
    if not upper:
        return None, []
    if UUID_FULL_RE.match(upper):
        node = nodes_by_id.get(upper)
        return (node, [node] if node else [])
    if len(upper) >= 8:
        matches = [n for nid, n in sorted(nodes_by_id.items()) if nid.startswith(upper)]
        if len(matches) == 1:
            return matches[0], matches
        return None, matches
    return None, []


def query_list_roots(graph, snap_meta):
    roots = []
    for rid, node in graph["top_roots_by_id"].items():
        desc_count = len(graph["subtree_ids"](rid))
        roots.append({
            "noteid": rid,
            "title": (node.get("title") or "").strip() or "(无标题)",
            "role": node.get("role") or "未分类",
            "hashtags": node.get("hashtags") or [],
            "subtreeCount": desc_count,
            "hasContracts": bool(node.get("topicContracts")),
        })
    roots.sort(key=lambda r: (-r["subtreeCount"], r["title"].lower(), r["noteid"]))
    return {"mode": "list-roots", "snapshot": snap_meta, "totalRoots": len(roots), "roots": roots}


def query_root_bundle(root_node, graph, snap_meta):
    root_id = root_node["noteid"]
    nodes_by_id = graph["nodes_by_id"]
    root_of = build_root_lookup(graph)
    cards = collect_dfs_descendants(root_id, graph)
    scope_ids = {root_id} | {c["noteid"] for c in cards}

    relations = []
    for edge in graph["edges"]:
        if edge["owner_noteid"] in scope_ids or edge["target_noteid"] in scope_ids:
            relations.append(enrich_edge(edge, nodes_by_id, root_of, scope_ids=scope_ids))
    relations.sort(key=lambda e: (0 if e["is_conflict"] else 1, e["relation"], e["direction"] or "", e["edgeId"]))

    return {
        "mode": "root",
        "snapshot": snap_meta,
        "root": format_card_record(root_node, depth_override=0),
        "cardCount": len(cards),
        "cards": cards,
        "relationCount": len(relations),
        "relations": relations,
    }


def query_note_detail(node, graph, snap_meta):
    nid = node["noteid"]
    nodes_by_id = graph["nodes_by_id"]
    root_of = build_root_lookup(graph)

    path_nodes = []
    cur = nid
    seen = set()
    while cur and cur in nodes_by_id and cur not in seen:
        seen.add(cur)
        cur_node = nodes_by_id[cur]
        path_nodes.append({
            "noteid": cur,
            "title": (cur_node.get("title") or "").strip() or "(无标题)",
            "role": cur_node.get("role") or "未分类",
        })
        cur = cur_node.get("parent")
    path_nodes.reverse()

    def summary_of(target_id):
        n = nodes_by_id.get(target_id)
        if not n:
            return None
        return {
            "noteid": target_id,
            "title": (n.get("title") or "").strip() or "(无标题)",
            "role": n.get("role") or "未分类",
            "bodyPreview": (n.get("bodyPreview") or "").strip(),
        }

    parent_node = summary_of(node.get("parent")) if node.get("parent") else None
    children = [
        summary_of(cid)
        for cid in graph["children_by_parent"].get(nid, [])
        if cid in nodes_by_id
    ]

    inbound = []
    outbound = []
    for edge in graph["edges"]:
        if edge["target_noteid"] == nid:
            inbound.append(enrich_edge(edge, nodes_by_id, root_of))
        if edge["owner_noteid"] == nid:
            outbound.append(enrich_edge(edge, nodes_by_id, root_of))
    inbound.sort(key=lambda e: (0 if e["is_conflict"] else 1, e["relation"], e["edgeId"]))
    outbound.sort(key=lambda e: (0 if e["is_conflict"] else 1, e["relation"], e["edgeId"]))

    return {
        "mode": "note",
        "snapshot": snap_meta,
        "note": format_card_record(node),
        "pathNodes": path_nodes,
        "parentNode": parent_node,
        "children": children,
        "inboundRelations": inbound,
        "outboundRelations": outbound,
    }


def query_search(keyword, graph, snap_meta, limit=20, include_inbox=False):
    needle = keyword.strip().lower()
    nodes_by_id = graph["nodes_by_id"]
    root_of = build_root_lookup(graph)
    inbox_ids = set() if include_inbox else build_inbox_ids(graph)

    matches = []
    for nid, node in nodes_by_id.items():
        if nid in inbox_ids:
            continue
        matched_fields = []
        title = (node.get("title") or "").strip()
        body = (node.get("bodyText") or "").strip()
        parts_text = "\n".join((p.get("text") or "") for p in (node.get("parts") or []))
        hashtags = " ".join(node.get("hashtags") or [])
        reference = (node.get("reference") or "").strip()
        section = (node.get("section") or "").strip()
        topic = (node.get("topic") or "").strip()

        if needle in title.lower():
            matched_fields.append("title")
        if needle in body.lower() or needle in parts_text.lower():
            matched_fields.append("body")
        if needle in hashtags.lower():
            matched_fields.append("hashtags")
        if needle in reference.lower():
            matched_fields.append("reference")
        if needle in section.lower():
            matched_fields.append("section")
        if needle in topic.lower():
            matched_fields.append("topic")

        if not matched_fields:
            continue

        root_id = root_of.get(nid, nid)
        root_title = ((nodes_by_id.get(root_id) or {}).get("title") or "").strip()
        snippet_src = body or parts_text or title
        matches.append({
            "noteid": nid,
            "title": title or "(无标题)",
            "role": node.get("role") or "未分类",
            "root_id": root_id,
            "root_title": root_title,
            "origin": (node.get("origin") or "").strip(),
            "hashtags": node.get("hashtags") or [],
            "snippet": " ".join(snippet_src.split())[:160],
            "matchedFields": matched_fields,
        })

    matches.sort(key=lambda m: (0 if "title" in m["matchedFields"] else 1, m["root_title"].lower(), m["noteid"]))
    return {
        "mode": "search",
        "snapshot": snap_meta,
        "keyword": keyword,
        "totalMatches": len(matches),
        "limit": limit,
        "results": matches[:limit],
    }


def edge_endpoint_label(rel, side):
    if side == "source":
        return rel["source_title"] or (rel["source_preview"] or "")[:40] or rel["owner_noteid"][:8]
    return rel["target_title"] or (rel["target_preview"] or "")[:40] or rel["target_noteid"][:8]


def node_display_label(summary):
    title = summary.get("title") or ""
    if title and title != "(无标题)":
        return title
    preview = (summary.get("bodyPreview") or "").strip()
    return preview[:40] if preview else "(无标题)"


def render_snapshot_header(snap_meta, title):
    exported = snap_meta.get("exported_at") or "未知时间"
    study_set = snap_meta.get("study_set") or "知识树"
    age_days = snap_meta.get("age_days")
    stale = f"（已超过 {age_days} 天，建议刷新）" if age_days is not None and age_days > 14 else ""
    return [f"## {title}", "", f"- 快照：`{study_set}`｜导出于 {exported}{stale}"]


def render_markdown(payload):
    snap = payload["snapshot"]
    mode = payload["mode"]

    if mode == "list-roots":
        lines = render_snapshot_header(snap, f"离线知识树顶层根清单（共 {payload['totalRoots']} 个）")
        lines.append("")
        for r in payload["roots"]:
            tags = f" {' '.join(r['hashtags'])}" if r["hashtags"] else ""
            contract_mark = "｜含契约" if r["hasContracts"] else ""
            lines.append(
                f"- [{r['role']}] **{r['title']}** `{r['noteid']}`（{r['subtreeCount']} 子卡{contract_mark}）{tags}"
            )
        return "\n".join(lines) + "\n"

    if mode == "root":
        root = payload["root"]
        lines = render_snapshot_header(snap, f"课题证据包：{root['title'] or '(无标题)'}（`{root['noteid']}`）")
        tags = " ".join(root["hashtags"]) if root["hashtags"] else "无"
        lines += [
            f"- 角色：`{root['role']}`｜标签：{tags}｜子卡：{payload['cardCount']} 张｜相关关系：{payload['relationCount']} 条",
            "",
        ]
        if root["topicContracts"]:
            lines += ["### 主题契约", ""]
            for c in root["topicContracts"]:
                lines.append(c)
                lines.append("")
        lines += ["### 子树卡片", ""]
        if not payload["cards"]:
            lines.append("- （暂无子卡）")
        for c in payload["cards"]:
            indent = "  " * max(0, int(c["depth"]) - 1)
            origin = f"｜来源：{c['origin']}" if c["origin"] else ""
            lines.append(f"{indent}- **[{c['role']}] {c['title'] or '(无标题)'}** `{c['noteid']}`{origin}")
            if c["bodyText"]:
                body_oneline = " ".join(c["bodyText"].split())
                lines.append(f"{indent}  - 正文：{body_oneline}")
        lines += ["", "### 六类语义关系", ""]
        if not payload["relations"]:
            lines.append("- （暂无关联关系）")
        for rel in payload["relations"]:
            flag = "**[冲突优先]** " if rel["is_conflict"] else ""
            qual = f"｜{rel['qualifier'].replace(chr(10), '；')}" if rel["qualifier"] else ""
            src_label = edge_endpoint_label(rel, "source")
            tgt_label = edge_endpoint_label(rel, "target")
            lines.append(
                f"- {flag}[{rel['direction']}] `{rel['relation']}`："
                f"{src_label} (`{rel['owner_noteid'][:8]}`) "
                f"{rel['arrow']} {tgt_label} (`{rel['target_noteid'][:8]}`){qual}"
            )
        return "\n".join(lines) + "\n"

    if mode == "note":
        note = payload["note"]
        lines = render_snapshot_header(snap, f"卡片详情：{note['title'] or '(无标题)'}（`{note['noteid']}`）")
        path_str = " / ".join(p["title"] for p in payload["pathNodes"])
        tags = " ".join(note["hashtags"]) if note["hashtags"] else "无"
        lines += [
            f"- 角色：`{note['role']}`｜路径：{path_str or '顶层'}｜标签：{tags}",
            f"- 来源：{note['origin'] or '无'}",
            "",
            "### 正文与补充段",
            "",
        ]
        if note["parts"]:
            for p in note["parts"]:
                lines.append(f"- `[part {p.get('index')} / {p.get('kind')}]` {p['text']}")
        elif note["bodyText"]:
            lines.append(note["bodyText"])
        else:
            lines.append("（无正文）")
        lines += ["", "### 直接上下级", ""]
        parent = payload["parentNode"]
        lines.append(
            f"- 父节点：{node_display_label(parent)} `{parent['noteid']}`"
            if parent
            else "- 父节点：无（顶层节点）"
        )
        if payload["children"]:
            for ch in payload["children"]:
                lines.append(f"- 子节点：{node_display_label(ch)} `{ch['noteid']}`")
        else:
            lines.append("- 子节点：无")
        lines += ["", "### 关联关系", ""]
        for rel in payload["outboundRelations"]:
            lines.append(
                f"- [出边] `{rel['relation']}` {rel['arrow']} "
                f"{edge_endpoint_label(rel, 'target')} `{rel['target_noteid']}`"
                + (f"｜{rel['qualifier'].replace(chr(10), '；')}" if rel["qualifier"] else "")
            )
        for rel in payload["inboundRelations"]:
            lines.append(
                f"- [入边] {edge_endpoint_label(rel, 'source')} `{rel['owner_noteid']}` "
                f"{rel['arrow']} `{rel['relation']}`"
                + (f"｜{rel['qualifier'].replace(chr(10), '；')}" if rel["qualifier"] else "")
            )
        if not payload["outboundRelations"] and not payload["inboundRelations"]:
            lines.append("- （暂无关系边）")
        return "\n".join(lines) + "\n"

    lines = render_snapshot_header(
        snap,
        f"离线搜索：{payload['keyword']}（命中 {payload['totalMatches']} 条，展示前 {len(payload['results'])} 条）",
    )
    lines.append("")
    if not payload["results"]:
        lines.append("- （无匹配结果）")
    for item in payload["results"]:
        origin = f"｜{item['origin']}" if item["origin"] else ""
        lines.append(
            f"- [{item['role']}] **{item['title']}** `{item['noteid']}`"
            f"（根：{item['root_title'] or item['root_id'][:8]}，命中：`{','.join(item['matchedFields'])}`{origin}）"
        )
        if item["snippet"]:
            lines.append(f"  - {item['snippet']}")
    return "\n".join(lines) + "\n"


def format_candidates(candidates):
    return "\n".join(
        f"  - {n['noteid']}  {(n.get('title') or '(无标题)').strip()}"
        for n in candidates[:20]
    )


def main(argv=None):
    sync_check.configure_utf8_stdio()
    ap = argparse.ArgumentParser(description="只读查询 MarginNote 离线知识树快照")
    ap.add_argument("--vault", help="Obsidian vault 根目录路径")
    ap.add_argument("--snapshot-dir", help="离线快照目录路径（默认：<vault>/.mn-snapshot）")
    ap.add_argument("--moc-json", help="显式指定 moc-index.json 路径")
    ap.add_argument("--rel-json", help="显式指定 relations.json 路径")

    mode_group = ap.add_mutually_exclusive_group(required=True)
    mode_group.add_argument("--list-roots", action="store_true", help="列出所有非 inbox 顶层根")
    mode_group.add_argument("--root", help="按 UUID、8 位前缀或标题提取某个顶层根的完整证据包")
    mode_group.add_argument("--note", help="按 36 位 UUID 或 8 位前缀查询单张卡片详情")
    mode_group.add_argument("--search", help="按关键词检索标题、正文、标签与出处字段")

    ap.add_argument("--limit", type=int, default=20, help="--search 最多返回条数（默认：20）")
    ap.add_argument("--include-inbox", action="store_true", help="--search 时包含 inbox 内卡片")
    ap.add_argument("--json-out", help="将结构化查询结果写入 JSON 文件")
    args = ap.parse_args(argv)

    moc_data, rel_data, snap_meta, _ = resolve_snapshot_files(
        vault_arg=args.vault,
        snapshot_dir_arg=args.snapshot_dir,
        moc_json_arg=args.moc_json,
        rel_json_arg=args.rel_json,
    )
    graph = sync_check.build_mn_graph(moc_data, rel_data)

    if args.list_roots:
        payload = query_list_roots(graph, snap_meta)
    elif args.root:
        root_node, candidates = select_root(args.root, graph)
        if not root_node:
            if candidates:
                print(
                    f"根选择器 {args.root!r} 命中多个候选，请改用完整 UUID：\n{format_candidates(candidates)}",
                    file=sys.stderr,
                )
            else:
                print(f"找不到匹配 {args.root!r} 的顶层根。", file=sys.stderr)
            return 1
        payload = query_root_bundle(root_node, graph, snap_meta)
    elif args.note:
        note_node, candidates = select_note(args.note, graph)
        if not note_node:
            if candidates:
                print(
                    f"卡片选择器 {args.note!r} 命中多个候选，请改用完整 UUID：\n{format_candidates(candidates)}",
                    file=sys.stderr,
                )
            else:
                print(f"找不到匹配 {args.note!r} 的卡片。", file=sys.stderr)
            return 1
        payload = query_note_detail(note_node, graph, snap_meta)
    else:
        payload = query_search(
            args.search,
            graph,
            snap_meta,
            limit=max(1, args.limit),
            include_inbox=args.include_inbox,
        )

    if args.json_out:
        out_path = Path(args.json_out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    sys.stdout.write(render_markdown(payload))
    return 0


if __name__ == "__main__":
    sys.exit(main())
