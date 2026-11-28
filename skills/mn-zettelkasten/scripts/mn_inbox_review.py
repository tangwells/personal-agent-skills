#!/usr/bin/env python3
"""Read-only inventory of the knowledge-tree inbox.

The script records user-built proposition clusters, flat candidates, existing
review comments, reference provenance, source-parent bodies, existing
sourceNoteId duplicates, and source-sibling hints. It never writes to
MarginNote and does not make semantic quality decisions.
"""

import argparse
import collections
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.request


CFG = os.path.join(os.path.expanduser("~"), ".config", "mn-bridge")
PAGE = 5000
BATCH = 200
REVIEW_MARKER = "【审查建议】"
REVIEW_STATUSES = ("待重构", "材料不足", "重复", "暂缓")
NOTE_LINK_RE = re.compile(r"\[[^\]]*\]\(marginnote4app://note/[0-9A-Fa-f-]{36}\)")
BARE_SHORT_ID_RE = re.compile(r"(?<![0-9A-Fa-f-])([0-9A-F]{8})(?![0-9A-Fa-f-])")


def cfg(name):
    with open(os.path.join(CFG, name)) as handle:
        return handle.read().strip()


def bridge(base, token, path, method="GET", body=None, timeout=180):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(base + path, data=data, method=method)
    request.add_header("Authorization", "Bearer " + token)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")
        raise SystemExit("HTTP %s %s -> %s" % (exc.code, path, raw[:500]))
    except urllib.error.URLError as exc:
        raise SystemExit(
            "连接失败（%s）。确认 MarginNote 在线、本机有网络权限，"
            "且 Bridge 授权有效。" % exc
        )


def fetch_tree(base, token, topicid):
    items = []
    cursor = None
    while True:
        path = "/study-sets/%s/tree?limit=%d" % (topicid, PAGE)
        if cursor:
            path += "&cursor=" + str(cursor)
        page = bridge(base, token, path)
        items.extend(page.get("nodes") or [])
        cursor = page.get("nextCursor")
        if not cursor:
            return items


def fetch_notes(base, token, noteids):
    items = []
    ordered = list(dict.fromkeys([nid for nid in noteids if nid]))
    for start in range(0, len(ordered), BATCH):
        result = bridge(
            base,
            token,
            "/notes/batch-get",
            "POST",
            {"noteIds": ordered[start:start + BATCH]},
        )
        items.extend(result.get("items") or [])
    return {item["noteid"]: item for item in items if item.get("noteid")}


def find_study_set(base, token, title):
    matches = [
        item
        for item in bridge(base, token, "/library/study-sets").get("items", [])
        if item.get("title") == title
    ]
    if not matches:
        raise SystemExit("找不到学习集 %r。" % title)
    if len(matches) > 1:
        raise SystemExit("同名学习集 %r 有 %d 个，停止以避免改错。" % (title, len(matches)))
    return matches[0]


def build_children(nodes):
    children = collections.defaultdict(list)
    for node in nodes:
        children[node.get("parent")].append(node)
    return children


def descendants(root_id, children):
    result = []

    def walk(parent_id):
        for node in children.get(parent_id, []):
            result.append(node)
            walk(node["noteid"])

    walk(root_id)
    return result


def classify_direct_cards(direct, children):
    clusters = []
    flat = []
    for root in direct:
        branch = descendants(root["noteid"], children)
        if branch:
            clusters.append(
                {
                    "kind": "manual",
                    "rootNoteId": root["noteid"],
                    "memberNoteIds": [item["noteid"] for item in branch],
                    "treeNodeIds": [root["noteid"]]
                    + [item["noteid"] for item in branch],
                }
            )
        else:
            flat.append(root["noteid"])
    return clusters, flat


def full_body_text(note):
    parts = note.get("parts") or []
    body = next(
        (
            part.get("text")
            for part in parts
            if part.get("kind") != "title" and part.get("text")
        ),
        "",
    )
    return (body or "").strip()


def body_preview(note):
    return " ".join(full_body_text(note).split())[:500]


def find_bare_short_ids(text, known_short_ids=None):
    stripped = NOTE_LINK_RE.sub(" ", text or "")
    known = set(known_short_ids or ())
    found = []
    for match in BARE_SHORT_ID_RE.finditer(stripped):
        token = match.group(1)
        has_digit = any(ch.isdigit() for ch in token)
        has_alpha = any("A" <= ch <= "F" for ch in token)
        if token in known or (has_digit and has_alpha):
            if token not in found:
                found.append(token)
    return found


def parse_review_comment(part):
    text = part.get("text") or ""
    stripped = text.lstrip()
    if not stripped.startswith(REVIEW_MARKER):
        return None
    first_line = stripped.splitlines()[0].strip()
    remainder = first_line[len(REVIEW_MARKER):].strip()
    status = remainder if remainder in REVIEW_STATUSES else None
    return {
        "index": part.get("index"),
        "status": status,
        "text": text,
        "valid": status is not None,
    }


def review_comments(note):
    comments = []
    for part in note.get("parts") or []:
        index = part.get("index")
        if not isinstance(index, int) or index < 1:
            continue
        parsed = parse_review_comment(part)
        if parsed:
            comments.append(parsed)
    return comments


def node_label(node):
    return (node.get("title") or node.get("preview") or "").strip()


def compact_parts(note):
    return [
        {
            "index": part.get("index"),
            "kind": part.get("kind"),
            "text": part.get("text") or "",
        }
        for part in (note.get("parts") or [])
    ]


def main(argv):
    parser = argparse.ArgumentParser(
        description="只读盘点知识树 inbox、命题簇、审查评论和引用来源；不写 MarginNote。"
    )
    parser.add_argument("--study-set", default="知识树")
    parser.add_argument("--inbox", default="inbox", help="inbox 顶层卡标题")
    parser.add_argument("--out", default=os.path.join("work", "mn"))
    parser.add_argument(
        "--no-source-trace",
        action="store_true",
        help="只读 inbox，不读取源学习集或 sourceNoteId",
    )
    args = parser.parse_args(argv)

    base, token = cfg("base").rstrip("/"), cfg("token")
    study_set = find_study_set(base, token, args.study_set)
    topicid = study_set["topicid"]
    tree_nodes = fetch_tree(base, token, topicid)
    tree_by_id = {node["noteid"]: node for node in tree_nodes}
    children = build_children(tree_nodes)

    inboxes = [
        node
        for node in tree_nodes
        if node.get("parent") is None and node.get("title") == args.inbox
    ]
    if not inboxes:
        raise SystemExit("在 %r 中找不到顶层卡 %r。" % (args.study_set, args.inbox))
    if len(inboxes) > 1:
        raise SystemExit(
            "顶层卡 %r 有 %d 个，停止并请改用更明确的结构。"
            % (args.inbox, len(inboxes))
        )
    inbox = inboxes[0]
    subtree = descendants(inbox["noteid"], children)
    all_ids = [inbox["noteid"]] + [node["noteid"] for node in subtree]
    inbox_id_set = set(all_ids)
    notes = fetch_notes(base, token, all_ids)

    non_inbox_ids = [node["noteid"] for node in tree_nodes if node["noteid"] not in inbox_id_set]
    non_inbox_notes = fetch_notes(base, token, non_inbox_ids) if non_inbox_ids else {}
    existing_by_source = collections.defaultdict(list)
    for nid, note in non_inbox_notes.items():
        sid = ((note.get("reference") or {}).get("sourceNoteId"))
        if sid:
            existing_by_source[sid].append(nid)

    direct = children.get(inbox["noteid"], [])
    clusters, flat = classify_direct_cards(direct, children)

    traced_ids = []
    if not args.no_source_trace:
        for nodeid in all_ids:
            reference = (notes.get(nodeid) or {}).get("reference") or {}
            source_id = reference.get("sourceNoteId")
            if source_id:
                traced_ids.append(source_id)

    source_notes = fetch_notes(base, token, traced_ids) if traced_ids else {}
    source_topics = {}
    for nodeid in all_ids:
        reference = (notes.get(nodeid) or {}).get("reference") or {}
        notebook = reference.get("sourceNotebook") or {}
        source_topic = notebook.get("topicid")
        if source_topic:
            source_topics[source_topic] = notebook.get("title") or source_topic

    source_trees = {}
    if not args.no_source_trace:
        for source_topic in source_topics:
            try:
                nodes = fetch_tree(base, token, source_topic)
                source_trees[source_topic] = {
                    "nodes": nodes,
                    "byId": {node["noteid"]: node for node in nodes},
                }
            except SystemExit as exc:
                source_trees[source_topic] = {"error": str(exc), "nodes": [], "byId": {}}

    source_parent_ids = []
    if not args.no_source_trace:
        for nodeid in all_ids:
            reference = (notes.get(nodeid) or {}).get("reference") or {}
            source_id = reference.get("sourceNoteId")
            notebook = reference.get("sourceNotebook") or {}
            if source_id:
                st = source_trees.get(notebook.get("topicid")) or {}
                spid = ((st.get("byId") or {}).get(source_id) or {}).get("parent")
                if spid:
                    source_parent_ids.append(spid)
    source_parent_notes = fetch_notes(base, token, source_parent_ids) if source_parent_ids else {}

    known_short_ids = {nid[:8] for nid in tree_by_id}
    known_short_ids.update(nid[:8] for nid in source_notes)
    known_short_ids.update(nid[:8] for nid in source_parent_notes)

    cards = {}
    source_sibling_groups = collections.defaultdict(list)
    existing_source_duplicates = []
    for nodeid in all_ids:
        tree = tree_by_id.get(nodeid) or {}
        note = notes.get(nodeid) or {}
        reference = note.get("reference") or {}
        source_id = reference.get("sourceNoteId")
        source_note = source_notes.get(source_id) or {}
        source_anchor = source_note.get("sourceAnchor") or note.get("sourceAnchor") or {}
        notebook = reference.get("sourceNotebook") or {}
        source_parent_id = None
        source_parent_title = ""
        if source_id and not args.no_source_trace:
            source_tree = source_trees.get(notebook.get("topicid")) or {}
            source_tree_node = (source_tree.get("byId") or {}).get(source_id) or {}
            source_parent_id = source_tree_node.get("parent")
            source_parent = (source_tree.get("byId") or {}).get(source_parent_id) or {}
            source_parent_title = node_label(source_parent)
            if source_parent_id:
                source_sibling_groups[
                    (notebook.get("topicid"), source_parent_id)
                ].append(nodeid)

        comments = review_comments(note)
        issues = []
        if len(comments) > 1:
            issues.append("multiple_review_comments")
        if any(not item["valid"] for item in comments):
            issues.append("invalid_review_comment")
        if any(find_bare_short_ids(item.get("text"), known_short_ids) for item in comments):
            issues.append("bare_id_in_review_comment")
        if not args.no_source_trace and source_id and not source_note:
            issues.append("source_note_not_found")
        source_tree = source_trees.get(notebook.get("topicid")) or {}
        if not args.no_source_trace and source_id and source_tree.get("error"):
            issues.append("source_tree_unavailable")
        if reference.get("isReference") and not source_id:
            issues.append("reference_without_source_note_id")
        if nodeid != inbox["noteid"] and source_id and source_id in existing_by_source:
            existing_source_duplicates.append(
                {
                    "inboxNoteId": nodeid,
                    "sourceNoteId": source_id,
                    "existingNoteIds": sorted(existing_by_source[source_id]),
                }
            )
        cards[nodeid] = {
            "noteid": nodeid,
            "parent": tree.get("parent"),
            "depth": tree.get("depth"),
            "childCount": tree.get("childCount", 0),
            "title": (tree.get("title") or note.get("title") or "").strip(),
            "preview": node_label(tree)[:300],
            "bodyPreview": body_preview(note),
            "bodyText": full_body_text(note),
            "parts": compact_parts(note),
            "hashtags": note.get("hashtags") or [],
            "isReference": bool(reference.get("isReference")),
            "sourceNoteId": source_id,
            "sourceStudySet": notebook.get("title"),
            "sourceStudySetId": notebook.get("topicid"),
            "sourceParentNoteId": source_parent_id,
            "sourceParentTitle": source_parent_title,
            "sourceAnchor": {
                "bookmd5": source_anchor.get("bookmd5"),
                "page": source_anchor.get("page"),
                "hasExcerpt": source_anchor.get("hasExcerpt"),
            },
            "reviewComments": comments,
            "issues": issues,
        }

    source_parents = {}
    for spid, spnote in source_parent_notes.items():
        anc = spnote.get("sourceAnchor") or {}
        source_parents[spid] = {
            "noteid": spid,
            "title": (spnote.get("title") or "").strip(),
            "bodyText": full_body_text(spnote),
            "parts": compact_parts(spnote),
            "sourceAnchor": {
                "bookmd5": anc.get("bookmd5"),
                "page": anc.get("page"),
                "hasExcerpt": anc.get("hasExcerpt"),
            },
        }

    for cluster in clusters:
        cluster["root"] = cards.get(cluster["rootNoteId"])
        cluster["members"] = [cards.get(noteid) for noteid in cluster["memberNoteIds"]]

    hints = []
    for (source_topic, source_parent), noteids in source_sibling_groups.items():
        if len(noteids) < 2:
            continue
        source_tree = source_trees.get(source_topic) or {}
        parent_node = (source_tree.get("byId") or {}).get(source_parent) or {}
        hints.append(
            {
                "sourceStudySet": source_topics.get(source_topic),
                "sourceStudySetId": source_topic,
                "sourceParentNoteId": source_parent,
                "sourceParentTitle": node_label(parent_node),
                "inboxNoteIds": sorted(noteids),
                "note": "仅来源结构提示；不得覆盖 inbox 手工命题簇。",
            }
        )

    anomalies = []
    for nodeid, card in cards.items():
        if nodeid == inbox["noteid"]:
            continue
        if card["issues"]:
            anomalies.append(
                {
                    "noteid": nodeid,
                    "title": card["title"] or card["preview"],
                    "issues": card["issues"],
                }
            )

    payload = {
        "studySet": study_set["title"],
        "topicid": topicid,
        "generatedAt": datetime.datetime.now().astimezone().isoformat(
            timespec="seconds"
        ),
        "inbox": cards[inbox["noteid"]],
        "clusters": clusters,
        "flatNoteIds": flat,
        "flatCards": [cards[noteid] for noteid in flat],
        "sourceParents": source_parents,
        "existingSourceDuplicates": existing_source_duplicates,
        "sourceSiblingHints": sorted(
            hints, key=lambda item: (item["sourceStudySet"] or "", item["sourceParentNoteId"])
        ),
        "anomalies": anomalies,
        "counts": {
            "inboxCards": len(subtree),
            "manualClusters": len(clusters),
            "clusterCards": sum(len(item["treeNodeIds"]) for item in clusters),
            "flatCards": len(flat),
            "reviewComments": sum(
                len(card["reviewComments"]) for card in cards.values()
            ),
            "existingSourceDuplicates": len(existing_source_duplicates),
        },
        "cards": cards,
    }

    os.makedirs(args.out, exist_ok=True)
    json_path = os.path.join(args.out, "inbox-review.json")
    md_path = os.path.join(args.out, "inbox-review.md")
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(render_markdown(payload))

    print(
        "%s / %s：%d 张，%d 个手工命题簇，%d 张平铺候选，%d 条审查评论，%d 个异常。"
        % (
            payload["studySet"],
            args.inbox,
            payload["counts"]["inboxCards"],
            payload["counts"]["manualClusters"],
            payload["counts"]["flatCards"],
            payload["counts"]["reviewComments"],
            len(payload["anomalies"]),
        )
    )
    print("写出：" + json_path + "、" + md_path)
    return 0


def card_line(card):
    title = card.get("title") or card.get("preview") or "(无标题)"
    source = card.get("sourceStudySet") or "?"
    page = (card.get("sourceAnchor") or {}).get("page")
    suffix = " ← %s%s" % (source, (" · PDF p.%s" % page) if page else "")
    return "- %s `%s`%s" % (title[:80], card["noteid"][:8], suffix)


def render_markdown(payload):
    counts = payload["counts"]
    lines = [
        "# %s · inbox 审查底稿" % payload["studySet"],
        "",
        "> 生成 %s；inbox %d 张，手工命题簇 %d 个，平铺候选 %d 张，"
        "现有审查评论 %d 条，异常 %d 个，存量同源重复 %d 个。"
        % (
            payload["generatedAt"],
            counts["inboxCards"],
            counts["manualClusters"],
            counts["flatCards"],
            counts["reviewComments"],
            len(payload["anomalies"]),
            counts.get("existingSourceDuplicates", 0),
        ),
        "> 本文件只读；来源父卡并列只是提示，不是对 inbox 手工结构的覆盖。",
        "",
        "## 手工命题簇",
        "",
    ]
    if not payload["clusters"]:
        lines += ["暂无。", ""]
    for index, cluster in enumerate(payload["clusters"], 1):
        root = cluster["root"]
        lines += [
            "### 簇 %d：%s `%s`"
            % (
                index,
                root.get("title") or root.get("preview") or "(无标题)",
                root["noteid"][:8],
            ),
            "",
            card_line(root),
        ]
        if root.get("childCount"):
            lines.append("  - 内容：%s" % (root.get("bodyPreview") or "")[:240])
        if root.get("reviewComments"):
            lines.append(
                "  - 审查：%s"
                % "；".join(
                    item.get("status") or "格式无效"
                    for item in root["reviewComments"]
                )
            )
        for member in cluster["members"]:
            lines.append("  " + card_line(member))
            if member.get("reviewComments"):
                lines.append(
                    "    - 审查：%s"
                    % "；".join(
                        item.get("status") or "格式无效"
                        for item in member["reviewComments"]
                    )
                )
        lines.append("")

    lines += ["## 平铺候选", ""]
    if not payload["flatCards"]:
        lines += ["暂无。", ""]
    for card in payload["flatCards"]:
        lines.append(card_line(card))
        body = card.get("bodyPreview") or ""
        if body:
            lines.append("  - 内容：%s" % body[:240])
        if card.get("reviewComments"):
            lines.append(
                "  - 审查：%s"
                % "；".join(
                    item.get("status") or "格式无效"
                    for item in card["reviewComments"]
                )
            )
    if payload["flatCards"]:
        lines.append("")

    if payload.get("existingSourceDuplicates"):
        lines += ["## 存量同源重复", ""]
        for dup in payload["existingSourceDuplicates"]:
            lines.append(
                "- inbox `%s` (source `%s`) 与知识树已有 %s 同源"
                % (
                    dup["inboxNoteId"][:8],
                    dup["sourceNoteId"][:8],
                    "、".join("`%s`" % nid[:8] for nid in dup["existingNoteIds"]),
                )
            )
        lines.append("")

    lines += ["## 来源父卡线索", ""]
    if not payload["sourceSiblingHints"]:
        lines += ["暂无。", ""]
    for hint in payload["sourceSiblingHints"]:
        lines.append(
            "- %s · 父卡 %s `%s` · inbox %d 张"
            % (
                hint.get("sourceStudySet") or "?",
                hint.get("sourceParentTitle") or "(无标题)",
                hint["sourceParentNoteId"][:8],
                len(hint["inboxNoteIds"]),
            )
        )
    if payload["sourceSiblingHints"]:
        lines.append("")

    lines += ["## 异常", ""]
    if not payload["anomalies"]:
        lines += ["暂无。", ""]
    for item in payload["anomalies"]:
        lines.append(
            "- %s `%s`：%s"
            % (
                item["title"] or "(无标题)",
                item["noteid"][:8],
                "、".join(item["issues"]),
            )
        )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
