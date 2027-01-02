#!/usr/bin/env python3
"""Read-only live query and evidence-pack extractor for MarginNote knowledge trees.

Always fetches live MarginNote data via mn-bridge into an ephemeral temporary directory
(or reuses freshly fetched session JSON passed explicitly via --moc-json/--rel-json).
Never reads or writes offline snapshot files.
"""

import argparse
import collections
import json
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mn_card_images as card_images  # noqa: E402
import ob_mn_sync_check as sync_check  # noqa: E402


UUID_FULL_RE = re.compile(r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$")
HEX_PREFIX_RE = re.compile(r"^[0-9A-Fa-f-]{8,}$")
STUDY_SET_YEAR_RE = re.compile(r"^((?:19|20)\d{2})(?:\D|$)")


def _study_set_sort_key(item):
    title = str(item.get("title") or "").strip()
    topic_id = str(item.get("topicid") or "")
    year_match = STUDY_SET_YEAR_RE.match(title)
    if year_match:
        return (0, -int(year_match.group(1)), title.casefold(), topic_id)
    return (1, 0, title.casefold(), topic_id)


def list_available_study_sets():
    """List MNBridge study sets, ordered by year descending then deterministically."""
    bridge_cfg = card_images.load_bridge_config()
    base = bridge_cfg[0]
    auth = bridge_cfg[1]
    items = []
    cursor = None
    seen_cursors = set()
    while True:
        path = "/library/study-sets"
        if cursor is not None:
            seen_cursors.add(cursor)
            path += "?cursor=" + urllib.parse.quote(str(cursor), safe="")
        payload = card_images.bridge_json(base, auth, path, timeout=30)
        if not isinstance(payload, dict):
            break
        items.extend(
            item
            for item in (payload.get("items") or [])
            if isinstance(item, dict) and str(item.get("title") or "").strip()
        )
        next_cursor = payload.get("nextCursor")
        if not next_cursor or next_cursor == cursor or next_cursor in seen_cursors:
            break
        cursor = next_cursor
    return sorted(items, key=_study_set_sort_key)


def load_live_indices(study_set="知识树", moc_json_arg=None, rel_json_arg=None):
    """Load live MarginNote indices via mn-bridge (or same-session JSON files)."""
    moc_path, rel_path, source_info = sync_check.resolve_data_source(moc_json_arg, rel_json_arg)
    moc_data, rel_data = sync_check.load_indices(moc_path, rel_path, study_set)
    source_meta = {
        "mode": source_info["mode"],
        "studySet": moc_data.get("studySet") or study_set,
        "generatedAt": moc_data.get("generatedAt") or "",
    }
    return moc_data, rel_data, source_meta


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


_FATAL_LOAD_ERROR_MARKERS = (
    "MarginNote Bridge 凭据",
    "mn-bridge/token",
    "找不到依赖脚本",
)


def _is_fatal_load_error(message):
    text = str(message or "")
    return any(marker in text for marker in _FATAL_LOAD_ERROR_MARKERS)


def resolve_note_with_fallback(
    selector,
    *,
    moc_json_arg=None,
    rel_json_arg=None,
):
    """Resolve --note in 知识树, then ordered MNBridge study sets when allowed."""
    tried = []
    candidates = []
    load_errors = []

    def attempt(study_set, *, use_session_json):
        tried.append(study_set)
        try:
            moc_data, rel_data, source_meta = load_live_indices(
                study_set=study_set,
                moc_json_arg=moc_json_arg if use_session_json else None,
                rel_json_arg=rel_json_arg if use_session_json else None,
            )
        except SystemExit as exc:
            err_msg = str(exc.code if exc.code is not None else exc)
            load_errors.append(f"{study_set}: {err_msg}")
            return None, None, None, [], err_msg
        graph = sync_check.build_mn_graph(moc_data, rel_data)
        node, matches = select_note(selector, graph)
        if node is not None:
            return node, graph, source_meta, matches, None
        if matches:
            return None, graph, source_meta, matches, None
        return None, None, None, [], None

    node, graph, source_meta, matches, err_msg = attempt("知识树", use_session_json=True)
    if node is not None:
        return node, graph, source_meta, tried, matches, load_errors
    if matches:
        return None, None, None, tried, matches, load_errors
    if err_msg and _is_fatal_load_error(err_msg):
        return None, None, None, tried, candidates, load_errors

    try:
        available = list_available_study_sets()
    except (Exception, SystemExit) as exc:
        code = exc.code if isinstance(exc, SystemExit) else exc
        err_text = str(code if code is not None else exc)
        load_errors.append(f"study-sets: {err_text}")
        return None, None, None, tried, candidates, load_errors

    seen = {"知识树"}
    for item in available:
        study_set = str(item.get("title") or "").strip()
        if not study_set or study_set in seen:
            continue
        seen.add(study_set)
        node, graph, source_meta, matches, err_msg = attempt(study_set, use_session_json=False)
        if node is not None:
            return node, graph, source_meta, tried, matches, load_errors
        if matches:
            return None, None, None, tried, matches, load_errors
        if err_msg and _is_fatal_load_error(err_msg):
            return None, None, None, tried, candidates, load_errors
    return None, None, None, tried, candidates, load_errors


def query_list_roots(graph, source_meta):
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
    return {"mode": "list-roots", "source": source_meta, "totalRoots": len(roots), "roots": roots}


def _extract_source_label(node):
    ref = (node.get("reference") or "").strip()
    if not ref:
        origin = (node.get("origin") or "").strip()
        if origin:
            ref = origin.split("·")[0].strip()
    if not ref:
        return ""
    ref = re.split(r"[|｜]|,\s*p\.|，\s*p\.|\bp\.\s*\d", ref)[0].strip()
    return ref


def _title_mention_names(title):
    names = []
    for part in re.split(r"[;；/|｜]", title or ""):
        clean = part.strip()
        if not clean:
            continue
        if re.fullmatch(r"[A-Za-z0-9._-]+", clean):
            if len(clean) >= 3:
                names.append(clean)
        elif len(clean) >= 2:
            names.append(clean)
    return names


def _text_mentions_any(text, names):
    if not text or not names:
        return False
    for name in names:
        if re.fullmatch(r"[A-Za-z0-9._-]+", name):
            if re.search(r"\b" + re.escape(name) + r"\b", text):
                return True
        elif name in text:
            return True
    return False


def query_suggest_new(graph, source_meta, vault, limit=20):
    """Rank unbound top roots by connectivity to existing 05_Study notes, sources, and mentions."""
    top_roots = graph["top_roots_by_id"]
    nodes_by_id = graph["nodes_by_id"]
    root_of = build_root_lookup(graph)
    studies = sync_check.scan_study_notes(vault, top_roots)

    bound_root_to_studies = collections.defaultdict(list)
    study_titles = {}
    study_bodies = {}
    study_oq = {}

    for st in studies:
        stem = st["stem"]
        study_titles[stem] = st["title"]
        for rid in st["subscribed_roots"]:
            ru = rid.upper()
            if stem not in bound_root_to_studies[ru]:
                bound_root_to_studies[ru].append(stem)
        raw_text = Path(st["abs_path"]).read_text(encoding="utf-8", errors="replace")
        body = sync_check.parse_frontmatter(raw_text)["body"]
        study_bodies[stem] = body
        oq_match = re.search(r"(?m)^##\s+开放问题\s*$", body)
        if oq_match:
            tail = body[oq_match.end():]
            fn_match = re.search(r"(?m)^\[\^\d+\]:", tail)
            study_oq[stem] = tail[: fn_match.start()] if fn_match else tail
        else:
            study_oq[stem] = ""

    bound_root_ids = {rid for rid in top_roots if rid.upper() in bound_root_to_studies}
    unbound_root_ids = [rid for rid in top_roots if rid not in bound_root_ids]

    edges_to_studies = collections.defaultdict(lambda: collections.Counter())
    conflict_edges_count = collections.Counter()
    unbound_neighbors = collections.defaultdict(lambda: collections.Counter())

    for edge in graph["edges"]:
        sr = root_of.get(edge["owner_noteid"])
        tr = root_of.get(edge["target_noteid"])
        if not sr or not tr or sr == tr or sr not in top_roots or tr not in top_roots:
            continue
        is_conf = bool(edge.get("is_conflict"))
        for a, b in ((sr, tr), (tr, sr)):
            if a in bound_root_ids:
                continue
            if b in bound_root_ids:
                for stem in bound_root_to_studies[b.upper()]:
                    edges_to_studies[a][stem] += 1
                if is_conf:
                    conflict_edges_count[a] += 1
            else:
                unbound_neighbors[a][b] += 1

    suggestions = []
    for rid in unbound_root_ids:
        node = top_roots[rid]
        title = (node.get("title") or "").strip() or "(无标题)"
        desc_ids = list(graph["subtree_ids"](rid))
        subtree_count = len(desc_ids)
        has_contracts = bool(node.get("topicContracts"))

        sources = set()
        for uid in [rid] + desc_ids:
            n = nodes_by_id.get(uid)
            if n:
                src = _extract_source_label(n)
                if src:
                    sources.add(src)

        names = _title_mention_names(title)
        body_mentions = []
        oq_mentions = []
        for stem in sorted(study_bodies):
            if _text_mentions_any(study_bodies[stem], names):
                body_mentions.append(stem)
                if _text_mentions_any(study_oq[stem], names):
                    oq_mentions.append(stem)

        conn_counter = edges_to_studies[rid]
        connected_studies = [
            {"stem": stem, "title": study_titles.get(stem, stem), "edgeCount": cnt}
            for stem, cnt in sorted(conn_counter.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        conn_edge_total = sum(conn_counter.values())
        conf_cnt = conflict_edges_count[rid]
        nbr_counter = unbound_neighbors[rid]
        unbound_nbrs = [
            {
                "noteid": nid,
                "title": (top_roots[nid].get("title") or "").strip() or "(无标题)",
                "edgeCount": cnt,
            }
            for nid, cnt in sorted(nbr_counter.items(), key=lambda kv: (-kv[1], kv[0]))[:6]
        ]

        score = (
            len(connected_studies) * 4
            + conn_edge_total * 2
            + conf_cnt * 4
            + len(sources) * 2
            + len(oq_mentions) * 3
            + min(len(body_mentions), 5)
            + (2 if subtree_count >= 5 else 0)
            + (2 if has_contracts else 0)
            + min(len(nbr_counter), 4)
        )

        suggestions.append({
            "noteid": rid,
            "title": title,
            "role": node.get("role") or "未分类",
            "hashtags": node.get("hashtags") or [],
            "subtreeCount": subtree_count,
            "hasContracts": has_contracts,
            "sourceCount": len(sources),
            "sources": sorted(sources),
            "conflictEdgeCount": conf_cnt,
            "connectedStudyCount": len(connected_studies),
            "connectedEdgeCount": conn_edge_total,
            "connectedStudies": connected_studies,
            "unboundNeighborCount": len(nbr_counter),
            "unboundNeighbors": unbound_nbrs,
            "bodyMentions": body_mentions,
            "openQuestionMentions": oq_mentions,
            "score": score,
        })

    suggestions.sort(key=lambda r: (-r["score"], -r["subtreeCount"], r["title"].lower(), r["noteid"]))
    return {
        "mode": "suggest-new",
        "source": source_meta,
        "vault": str(vault),
        "totalRoots": len(top_roots),
        "boundRootCount": len(bound_root_ids),
        "unboundRootCount": len(unbound_root_ids),
        "totalSuggestions": len(suggestions),
        "limit": limit,
        "suggestions": suggestions[:limit],
    }


def resolve_ob_note_path(note_arg, vault=None):
    """Resolve an OB note argument (path, rel_path, or stem like S26Q4_030)."""
    raw = str(note_arg or "").strip()
    p = Path(raw).expanduser()
    if p.is_file():
        return p.resolve()
    v = vault if vault is not None else sync_check.resolve_vault(None)
    if (v / raw).is_file():
        return (v / raw).resolve()
    stem = raw[:-3] if raw.endswith(".md") else raw
    cand = v / "05_Study" / f"{stem}.md"
    if cand.is_file():
        return cand.resolve()
    raise FileNotFoundError(f"找不到指定的 Obsidian 课题文件：{note_arg}")


def load_ob_note_delta_state(note_arg, vault=None):
    """Extract mn_roots, cited UUIDs, and mn_ignored UUIDs from an existing OB note."""
    note_path = resolve_ob_note_path(note_arg, vault=vault)
    text = note_path.read_text(encoding="utf-8")
    meta = sync_check.parse_frontmatter(text)
    body = meta.get("body") or ""
    _, _, cited_uuids, _ = sync_check.extract_body_structure(body)
    cited_set = {u.upper() for u in cited_uuids}
    ignored_set = {u.upper() for u in (meta.get("mn_ignored") or [])}
    roots = [u.upper() for u in (meta.get("mn_roots") or [])]
    return {
        "path": str(note_path),
        "stem": note_path.stem,
        "mn_roots": roots,
        "cited_ids": cited_set,
        "ignored_ids": ignored_set,
        "skip_ids": cited_set | ignored_set,
    }


def apply_delta_filter(bundle, delta_state):
    """Filter a root bundle down to un-ingested cards and relevant/conflict relations."""
    skip_ids = delta_state["skip_ids"]
    orig_cards = bundle.get("cards") or []
    new_cards = [c for c in orig_cards if c["noteid"].upper() not in skip_ids]
    new_id_set = {c["noteid"].upper() for c in new_cards}
    root_id = (bundle.get("root") or {}).get("noteid", "").upper()

    orig_rels = bundle.get("relations") or []
    filtered_rels = []
    for rel in orig_rels:
        o = (rel.get("owner_noteid") or "").upper()
        t = (rel.get("target_noteid") or "").upper()
        if rel.get("is_conflict") or o in new_id_set or t in new_id_set or o == root_id or t == root_id:
            filtered_rels.append(rel)

    out = dict(bundle)
    out["deltaFor"] = delta_state["stem"]
    out["totalSubtreeCards"] = len(orig_cards)
    out["skippedCitedCount"] = len(orig_cards) - len(new_cards)
    out["cardCount"] = len(new_cards)
    out["cards"] = new_cards
    out["totalRelations"] = len(orig_rels)
    out["relationCount"] = len(filtered_rels)
    out["relations"] = filtered_rels
    return out


def query_root_bundle(root_node, graph, source_meta):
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
        "source": source_meta,
        "root": format_card_record(root_node, depth_override=0),
        "cardCount": len(cards),
        "cards": cards,
        "relationCount": len(relations),
        "relations": relations,
    }


def query_roots_bundles(root_nodes, graph, source_meta):
    bundles = [query_root_bundle(rn, graph, source_meta) for rn in root_nodes]
    return {
        "mode": "roots",
        "source": source_meta,
        "bundleCount": len(bundles),
        "bundles": bundles,
    }


def query_note_detail(node, graph, source_meta):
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
        "source": source_meta,
        "note": format_card_record(node),
        "pathNodes": path_nodes,
        "parentNode": parent_node,
        "children": children,
        "inboundRelations": inbound,
        "outboundRelations": outbound,
    }


def query_search(keyword, graph, source_meta, limit=20, include_inbox=False):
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
        "source": source_meta,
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


def render_source_header(source_meta, title):
    study_set = source_meta.get("studySet") or "知识树"
    mode_label = "MarginNote 实时数据" if source_meta.get("mode") == "live-bridge" else "会话实时索引"
    ts = source_meta.get("generatedAt") or ""
    ts_part = f"｜采集于 {ts}" if ts else ""
    return [f"## {title}", "", f"- 数据源：{mode_label}（`{study_set}`{ts_part}）"]


def _short_origin(origin_str):
    """Shorten repetitive origin prefixes while keeping source & page cues."""
    if not origin_str:
        return ""
    parts = [p.strip() for p in origin_str.split("·") if p.strip()]
    if len(parts) >= 2 and parts[0] == parts[1]:
        parts = [parts[0]] + parts[2:]
    if len(parts) >= 3:
        return f"{parts[0][:42]} · {parts[-1]}"
    return " · ".join(parts)[:70]


def _render_root_bundle_lines(payload, compact=False):
    source = payload.get("source") or {}
    root = payload["root"]
    delta_note = payload.get("deltaFor")
    delta_badge = (
        f"｜delta:{delta_note}（新卡 {payload['cardCount']}/{payload.get('totalSubtreeCards', payload['cardCount'])}，已跳过 {payload.get('skippedCitedCount', 0)} 张旧卡）"
        if delta_note
        else f"｜子卡：{payload['cardCount']} 张｜关系：{payload['relationCount']} 条"
    )
    if compact:
        lines = [
            f"## 证据包：{root['title'] or '(无标题)'} (`{root['noteid']}`｜{root['role']}{delta_badge})",
        ]
        if root["topicContracts"]:
            lines.append("**契约**：" + " / ".join(" ".join(c.split()) for c in root["topicContracts"]))
        if not payload["cards"]:
            lines.append("- （无未入稿卡片）")
        for c in payload["cards"]:
            orig = f" [{_short_origin(c['origin'])}]" if c["origin"] else ""
            title_part = f" **{c['title']}**" if c.get("title") else ""
            body_oneline = " ".join((c["bodyText"] or "").split())
            lines.append(f"- `{c['noteid']}`{title_part}{orig}：{body_oneline}")
        if payload["relations"]:
            lines.append("**关系**：")
            for rel in payload["relations"]:
                flag = "[冲突] " if rel["is_conflict"] else ""
                qual = f"｜{rel['qualifier'].replace(chr(10), '；')[:100]}" if rel["qualifier"] else ""
                src_label = edge_endpoint_label(rel, "source")[:28]
                tgt_label = edge_endpoint_label(rel, "target")[:28]
                lines.append(
                    f"  - {flag}`{rel['relation']}` {src_label}(`{rel['owner_noteid'][:8]}`) {rel['arrow']} {tgt_label}(`{rel['target_noteid'][:8]}`){qual}"
                )
        if payload.get("imageCandidates"):
            lines += render_image_candidates_section(payload)
        return lines

    lines = render_source_header(source, f"课题证据包：{root['title'] or '(无标题)'}（`{root['noteid']}`）")
    tags = " ".join(root["hashtags"]) if root["hashtags"] else "无"
    lines += [
        f"- 角色：`{root['role']}`｜标签：{tags}{delta_badge}",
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
    if payload.get("imageCandidates"):
        lines += render_image_candidates_section(payload)
    return lines


def render_markdown(payload, compact=False):
    source = payload["source"]
    mode = payload["mode"]

    if mode == "roots":
        all_lines = []
        for idx, b in enumerate(payload.get("bundles") or []):
            if idx > 0:
                all_lines.append("")
            all_lines += _render_root_bundle_lines(b, compact=compact)
        if payload.get("imageCandidates"):
            all_lines += render_image_candidates_section(payload)
        return "\n".join(all_lines) + "\n"

    if mode == "list-roots":
        lines = render_source_header(source, f"知识树顶层根清单（共 {payload['totalRoots']} 个）")
        lines.append("")
        for r in payload["roots"]:
            tags = f" {' '.join(r['hashtags'])}" if r["hashtags"] else ""
            contract_mark = "｜含契约" if r["hasContracts"] else ""
            lines.append(
                f"- [{r['role']}] **{r['title']}** `{r['noteid']}`（{r['subtreeCount']} 子卡{contract_mark}）{tags}"
            )
        return "\n".join(lines) + "\n"

    if mode == "suggest-new":
        lines = render_source_header(
            source,
            f"新建常青课题推荐榜（未绑定 {payload['unboundRootCount']}/{payload['totalRoots']} 个根，展示前 {len(payload['suggestions'])} 条）",
        )
        lines += [
            f"- Vault：`{payload['vault']}`｜已绑定：{payload['boundRootCount']} 个｜未绑定：{payload['unboundRootCount']} 个",
            "",
        ]
        if not payload["suggestions"]:
            lines.append("- （所有顶层根均已绑定至 `05_Study/`）")
        for item in payload["suggestions"]:
            contract_mark = "｜含契约" if item["hasContracts"] else ""
            conf_mark = f"｜**冲突边 {item['conflictEdgeCount']}**" if item["conflictEdgeCount"] else ""
            lines.append(
                f"- `[分:{item['score']}]` [{item['role']}] **{item['title']}** `{item['noteid']}`"
                f"（{item['subtreeCount']} 子卡｜{item['sourceCount']} 来源{contract_mark}{conf_mark}）"
            )
            details = []
            if item["connectedStudies"]:
                conn_txt = "、".join(
                    f"`{s['stem']}`({s['title']}:{s['edgeCount']}边)"
                    for s in item["connectedStudies"][:5]
                )
                details.append(f"连已建 `05_Study`({item['connectedStudyCount']}篇/{item['connectedEdgeCount']}边)：{conn_txt}")
            if item["openQuestionMentions"]:
                details.append("开放问题提及：" + "、".join(f"`{s}`" for s in item["openQuestionMentions"][:5]))
            elif item["bodyMentions"]:
                details.append("正文提及：" + "、".join(f"`{s}`" for s in item["bodyMentions"][:5]))
            if item["unboundNeighbors"]:
                nbr_txt = "、".join(f"{n['title']}({n['edgeCount']})" for n in item["unboundNeighbors"][:4])
                details.append(f"相邻未建根({item['unboundNeighborCount']})：{nbr_txt}")
            if details:
                lines.append("  - " + "；".join(details))
        return "\n".join(lines) + "\n"

    if mode == "root":
        return "\n".join(_render_root_bundle_lines(payload, compact=compact)) + "\n"

    if mode == "note":
        note = payload["note"]
        lines = render_source_header(source, f"卡片详情：{note['title'] or '(无标题)'}（`{note['noteid']}`）")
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
        if payload.get("imageCandidates"):
            lines += render_image_candidates_section(payload)
        return "\n".join(lines) + "\n"

    lines = render_source_header(
        source,
        f"知识树搜索：{payload['keyword']}（命中 {payload['totalMatches']} 条，展示前 {len(payload['results'])} 条）",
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


def render_image_candidates_section(payload):
    """Render candidate image metadata (and staging paths if staged) for Markdown output."""
    cands = payload.get("imageCandidates") or []
    lines = ["", "### 原子卡关联图片候选", ""]
    staging = payload.get("imageStaging")
    if staging:
        lines.append(f"- 暂存评审目录：`{staging['stagingDir']}`")
        lines.append(f"- 评审清单：`{staging['reviewMarkdownPath']}`")
        lines.append(f"- Manifest：`{staging['manifestPath']}`")
        lines.append("")
    for c in cands:
        origin_label = "源卡穿透" if c.get("originType") == "source_card" else "卡片自身"
        occ = "｜去遮挡底图(`base`)" if c.get("hasOcclusion") else ""
        ocr = f"｜OCR：{' '.join(c['ocrText'].split())[:60]}" if c.get("ocrText") else ""
        staged = f"｜暂存：`{c['stagedPath']}`" if c.get("stagedPath") else ""
        lines.append(
            f"- `{c['candidateId']}` **{c.get('cardTitle') or c['cardNoteId'][:8]}** "
            f"(`{c['kind']}` / {origin_label}{occ}) → `{c['obsidianFilename']}`{ocr}{staged}"
        )
    return lines


def format_candidates(candidates):
    return "\n".join(
        f"  - {n['noteid']}  {(n.get('title') or '(无标题)').strip()}"
        for n in candidates[:20]
    )


def main(argv=None):
    sync_check.configure_utf8_stdio()
    ap = argparse.ArgumentParser(description="只读实时查询 MarginNote 知识树并提取课题证据包")
    ap.add_argument(
        "--study-set",
        default=None,
        help="MarginNote 学习集名称；默认先查知识树，--note 未命中时自动跨集回退；auto 显式启用同一回退",
    )
    ap.add_argument("--moc-json", help="同一次在线会话中刚生成的 moc-index.json 路径（可选）")
    ap.add_argument("--rel-json", help="同一次在线会话中刚生成的 relations.json 路径（可选）")

    mode_group = ap.add_mutually_exclusive_group(required=False)
    mode_group.add_argument("--list-roots", action="store_true", help="列出所有非 inbox 顶层根")
    mode_group.add_argument("--suggest-new", action="store_true", help="过滤已绑根并按知识网络连通度推荐待新建课题")
    mode_group.add_argument("--root", help="按 UUID、8 位前缀或标题提取某个顶层根的完整证据包")
    mode_group.add_argument("--roots", nargs="+", help="一次批量提取多个顶层根证据包（空格或逗号分隔）")
    mode_group.add_argument("--note", help="按 36 位 UUID 或 8 位前缀查询单张卡片详情")
    mode_group.add_argument("--search", help="按关键词检索标题、正文、标签与出处字段")

    ap.add_argument(
        "--delta-for",
        help="增量过滤：指定已有 Obsidian 课题路径或编号（如 S26Q4_030），跳过已入稿/已忽略卡片；若未传 --root/--roots 则自动读取其 mn_roots",
    )
    ap.add_argument("--compact", action="store_true", help="紧凑输出证据包，去掉冗余模板字段以降低 token 消耗")
    ap.add_argument("--quiet", action="store_true", help="配合 --json-out 仅输出简短落盘摘要，不在 stdout 重复打印正文")
    ap.add_argument("--vault", help="--suggest-new / --delta-for 模式下指定 Obsidian vault 路径（默认自动识别）")
    ap.add_argument("--limit", type=int, default=20, help="--search / --suggest-new 最多返回条数（默认：20）")
    ap.add_argument("--include-inbox", action="store_true", help="--search 时包含 inbox 内卡片")
    ap.add_argument("--with-images", action="store_true", help="在 --root / --roots / --note / --delta-for 模式下识别卡片及源卡关联图片")
    ap.add_argument("--stage-images-dir", help="将识别到的候选图片下载暂存到指定目录（隐含 --with-images）")
    ap.add_argument("--image-max-edge", type=int, default=2048, help="暂存图片最长边限制（默认：2048）")
    ap.add_argument("--json-out", help="将结构化查询结果写入 JSON 文件")
    args = ap.parse_args(argv)

    has_mode = any([args.list_roots, args.suggest_new, args.root, args.roots, args.note, args.search])
    if not has_mode and not args.delta_for:
        ap.error("必须指定查询模式（--list-roots / --suggest-new / --root / --roots / --note / --search）或 --delta-for")
    if args.study_set == "auto" and not args.note:
        ap.error("--study-set auto 仅支持与 --note 查询配合使用")

    delta_state = None
    if args.delta_for:
        vault = sync_check.resolve_vault(args.vault)
        delta_state = load_ob_note_delta_state(args.delta_for, vault=vault)

    auto_note_fallback = bool(
        args.note
        and (
            args.study_set == "auto"
            or (args.study_set is None and not (args.moc_json and args.rel_json))
        )
    )
    note_node = None
    note_candidates = []
    if auto_note_fallback:
        note_node, graph, source_meta, tried, note_candidates, note_load_errors = resolve_note_with_fallback(
            args.note,
            moc_json_arg=args.moc_json,
            rel_json_arg=args.rel_json,
        )
        if note_node is None:
            tried_desc = "、".join(tried)
            err_suffix = ""
            if note_load_errors:
                err_suffix = "\n加载失败详情：\n" + "\n".join(
                    f"  - {item}" for item in note_load_errors
                )
            if note_candidates:
                print(
                    f"卡片选择器 {args.note!r} 在已查学习集中命中多个候选，请改用完整 UUID：\n"
                    f"{format_candidates(note_candidates)}\n已查学习集：{tried_desc}{err_suffix}",
                    file=sys.stderr,
                )
            else:
                print(
                    f"找不到匹配 {args.note!r} 的卡片（已查学习集：{tried_desc}）。{err_suffix}",
                    file=sys.stderr,
                )
            return 1
    else:
        requested_study_set = args.study_set or "知识树"
        moc_data, rel_data, source_meta = load_live_indices(
            study_set=requested_study_set,
            moc_json_arg=args.moc_json,
            rel_json_arg=args.rel_json,
        )
        graph = sync_check.build_mn_graph(moc_data, rel_data)

    if args.list_roots:
        payload = query_list_roots(graph, source_meta)
    elif args.suggest_new:
        vault = sync_check.resolve_vault(args.vault)
        payload = query_suggest_new(graph, source_meta, vault, limit=max(1, args.limit))
    elif args.roots or (args.delta_for and not has_mode):
        raw_selectors = args.roots if args.roots else delta_state["mn_roots"]
        if not raw_selectors:
            print(f"{delta_state['stem']} 未配置 mn_roots，无法自动增量拉取。", file=sys.stderr)
            return 1
        selectors = []
        for item in raw_selectors:
            for piece in str(item).split(","):
                if piece.strip():
                    selectors.append(piece.strip())
        root_nodes = []
        for sel in selectors:
            rn, candidates = select_root(sel, graph)
            if not rn:
                if candidates:
                    print(
                        f"根选择器 {sel!r} 命中多个候选，请改用完整 UUID：\n{format_candidates(candidates)}",
                        file=sys.stderr,
                    )
                else:
                    print(f"找不到匹配 {sel!r} 的顶层根。", file=sys.stderr)
                return 1
            root_nodes.append(rn)
        if len(root_nodes) == 1:
            payload = query_root_bundle(root_nodes[0], graph, source_meta)
            if delta_state:
                payload = apply_delta_filter(payload, delta_state)
        else:
            payload = query_roots_bundles(root_nodes, graph, source_meta)
            if delta_state:
                payload["bundles"] = [apply_delta_filter(b, delta_state) for b in payload["bundles"]]
                payload["deltaFor"] = delta_state["stem"]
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
        payload = query_root_bundle(root_node, graph, source_meta)
        if delta_state:
            payload = apply_delta_filter(payload, delta_state)
    elif args.note:
        candidates = note_candidates
        if not auto_note_fallback:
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
        payload = query_note_detail(note_node, graph, source_meta)
    else:
        payload = query_search(
            args.search,
            graph,
            source_meta,
            limit=max(1, args.limit),
            include_inbox=args.include_inbox,
        )

    if (args.with_images or args.stage_images_dir) and payload.get("mode") in {"root", "roots", "note"}:
        if payload["mode"] == "root":
            if delta_state:
                target_cards = list(payload.get("cards") or [])
            else:
                target_cards = ([payload["root"]] if payload.get("root") else []) + (payload.get("cards") or [])
        elif payload["mode"] == "roots":
            target_cards = []
            for b in payload.get("bundles") or []:
                if not delta_state and b.get("root"):
                    target_cards.append(b["root"])
                target_cards.extend(b.get("cards") or [])
        else:
            target_cards = [payload["note"]] if payload.get("note") else []
        candidates = card_images.collect_card_image_candidates(target_cards)
        if args.stage_images_dir:
            staged = card_images.stage_candidates(
                candidates, args.stage_images_dir, max_edge=args.image_max_edge
            )
            candidates = staged["candidates"]
            payload["imageStaging"] = {
                "stagingDir": staged["stagingDir"],
                "manifestPath": staged["manifestPath"],
                "reviewMarkdownPath": staged["reviewMarkdownPath"],
            }
        payload["imageCount"] = len(candidates)
        payload["imageCandidates"] = candidates

    if args.json_out:
        out_path = Path(args.json_out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.quiet and args.json_out:
        img_cnt = payload.get("imageCount", 0)
        source = payload.get("source") or {}
        if not source and payload.get("bundles"):
            source = payload["bundles"][0].get("source") or {}
        study_set = source.get("studySet") or ""
        if payload.get("mode") == "roots":
            card_cnt = sum(b.get("cardCount", 0) for b in payload.get("bundles") or [])
            summary = (
                f"mode=roots studySet={study_set} bundles={payload.get('bundleCount', 0)} "
                f"cards={card_cnt} images={img_cnt}"
            )
        elif payload.get("mode") == "root":
            summary = (
                f"mode=root studySet={study_set} cards={payload.get('cardCount', 0)} "
                f"rels={payload.get('relationCount', 0)} images={img_cnt}"
            )
        else:
            summary = f"mode={payload.get('mode')} studySet={study_set}"
        sys.stdout.write(f"[saved] {args.json_out} ({summary})\n")
        return 0

    sys.stdout.write(render_markdown(payload, compact=args.compact))
    return 0


if __name__ == "__main__":
    sys.exit(main())
