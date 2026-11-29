#!/usr/bin/env python3
"""Render an Obsidian-style interactive HTML review graph for mn-zettelkasten."""

import argparse
import json
import os
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TEMPLATE = os.path.normpath(
    os.path.join(SCRIPT_DIR, "..", "resources", "review-graph-template.html")
)


def clean_label(text):
    """Strip common Markdown emphasis/code markers for compact node labels."""
    t = re.sub(r"\*\*([^*]+)\*\*", r"\1", text or "")
    t = re.sub(r"`([^`]+)`", r"\1", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def build_graph_data(moc, rel, inbox, plan=None, receipt=None, new_roots_arg=None):
    new_roots = {uid.upper() for uid in (new_roots_arg or []) if uid}
    if receipt:
        for item in receipt.get("createdRoots") or []:
            nid = item.get("noteid")
            if nid:
                new_roots.add(nid.upper())

    moved_ids = set()
    if plan:
        for mv in plan.get("moves") or []:
            for nid in mv.get("noteIds") or []:
                if nid:
                    moved_ids.add(nid.upper())

    inbox_status = {}
    if plan:
        for rc in plan.get("reviewComments") or []:
            nid = (rc.get("noteId") or "").upper()
            if not nid:
                continue
            text = rc.get("text") or ""
            first = (text.splitlines()[0] if text else "").replace("【审查建议】", "").strip()
            inbox_status[nid] = {
                "status": first or "待重构",
                "comment": text,
                "isNewComment": True,
            }

        for nid in plan.get("keepUnchanged") or []:
            uid = nid.upper()
            card = (inbox.get("cards") or {}).get(uid) or {}
            c_text = ""
            for p in card.get("parts") or []:
                if (p.get("text") or "").lstrip().startswith("【审查建议】"):
                    c_text = p.get("text") or ""
                    break
            inbox_status[uid] = {
                "status": "待重构(维持)",
                "comment": c_text,
                "isNewComment": False,
            }
    else:
        # Fallback when no plan is passed: read review comments directly from inbox-review.json
        for uid in inbox.get("flatNoteIds") or []:
            u = uid.upper()
            card = (inbox.get("cards") or {}).get(u) or {}
            c_text = ""
            for p in card.get("parts") or []:
                if (p.get("text") or "").lstrip().startswith("【审查建议】"):
                    c_text = p.get("text") or ""
                    break
            first = (c_text.splitlines()[0] if c_text else "").replace("【审查建议】", "").strip()
            if first:
                inbox_status[u] = {
                    "status": first,
                    "comment": c_text,
                    "isNewComment": False,
                }

    nodes_out = []
    for n in moc.get("nodes") or []:
        nid = (n.get("noteid") or "").upper()
        if not nid:
            continue
        raw_label = clean_label(n.get("title") or n.get("bodyPreview") or nid[:8])
        label = raw_label[:26] + "…" if len(raw_label) > 27 else raw_label
        review_tag = None
        if nid in new_roots:
            review_tag = "新建顶层根"
        elif nid in moved_ids:
            review_tag = "本次迁入"
        elif nid in inbox_status:
            review_tag = inbox_status[nid]["status"]

        nodes_out.append({
            "id": nid,
            "parent": n["parent"].upper() if n.get("parent") else None,
            "label": label,
            "title": n.get("title") or "",
            "role": n.get("role") or "未分类",
            "colorIndex": n.get("colorIndex"),
            "hashtags": n.get("hashtags") or [],
            "path": n.get("path") or "",
            "body": n.get("bodyText") or n.get("bodyPreview") or "",
            "isReference": bool(n.get("isReference")),
            "childCount": int(n.get("childCount") or 0),
            "reviewTag": review_tag,
            "reviewComment": inbox_status.get(nid, {}).get("comment", ""),
        })

    tree_edges = [
        {"source": n["parent"], "target": n["id"], "kind": "tree"}
        for n in nodes_out
        if n["parent"]
    ]

    new_rel_sources = set()
    if plan:
        for r in plan.get("relationComments") or []:
            if r.get("sourceNoteId"):
                new_rel_sources.add(r["sourceNoteId"].upper())

    rel_edges = []
    for r in rel.get("relations") or []:
        s_raw = r.get("semanticFrom") or (r.get("source") or {}).get("noteid")
        t_raw = r.get("semanticTo") or (r.get("target") or {}).get("noteid")
        if not s_raw or not t_raw:
            continue
        src = s_raw.upper()
        tgt = t_raw.upper()
        rel_edges.append({
            "source": src,
            "target": tgt,
            "kind": "relation",
            "relation": r.get("relation") or "相关",
            "arrow": r.get("arrow", "→"),
            "qualifier": r.get("qualifier", ""),
            "isNew": src in new_rel_sources,
        })

    deleted_count = len((plan or {}).get("deleteDuplicateRefs") or [])
    snapshot_at = ((receipt or {}).get("snapshotExport") or {}).get("exportedAt", "")

    return {
        "meta": {
            "studySet": moc.get("studySet") or "知识树",
            "generatedAt": moc.get("generatedAt") or "",
            "totalNodes": len(nodes_out),
            "totalTreeEdges": len(tree_edges),
            "totalRelations": len(rel_edges),
            "movedCount": len(moved_ids),
            "newRootsCount": len(new_roots),
            "deletedCount": deleted_count,
            "inboxRemaining": len(inbox_status),
            "snapshotAt": snapshot_at,
        },
        "nodes": nodes_out,
        "treeEdges": tree_edges,
        "relEdges": rel_edges,
    }


def main():
    parser = argparse.ArgumentParser(description="Render Obsidian-style HTML review graph.")
    parser.add_argument("--moc-json", default="work/mn/moc-index.json")
    parser.add_argument("--rel-json", default="work/mn/relations.json")
    parser.add_argument("--inbox-json", default="work/mn/inbox-review.json")
    parser.add_argument("--plan", default=None)
    parser.add_argument("--receipt", default=None)
    parser.add_argument("--new-roots", nargs="*", default=[])
    parser.add_argument("--template", default=DEFAULT_TEMPLATE)
    parser.add_argument("--out", default="work/mn/review-graph.html")
    args = parser.parse_args()

    moc = load_json(args.moc_json)
    rel = load_json(args.rel_json)
    inbox = load_json(args.inbox_json)
    plan = load_json(args.plan) if args.plan else None
    receipt = load_json(args.receipt) if args.receipt else None

    with open(args.template, encoding="utf-8") as fh:
        template = fh.read()
    if "__GRAPH_DATA_JSON__" not in template:
        print("Error: __GRAPH_DATA_JSON__ placeholder missing in template", file=sys.stderr)
        return 1

    graph_data = build_graph_data(moc, rel, inbox, plan, receipt, args.new_roots)
    safe_json = json.dumps(graph_data, ensure_ascii=False).replace("</", "<\\/")
    html = template.replace("__GRAPH_DATA_JSON__", safe_json, 1)

    out_dir = os.path.dirname(os.path.abspath(args.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(html)

    print(
        json.dumps(
            {
                "ok": True,
                "out": args.out,
                "bytes": len(html.encode("utf-8")),
                "nodes": len(graph_data["nodes"]),
                "treeEdges": len(graph_data["treeEdges"]),
                "relEdges": len(graph_data["relEdges"]),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
