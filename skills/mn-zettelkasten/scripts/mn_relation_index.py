#!/usr/bin/env python3
"""Derive typed relation edges from MarginNote Markdown comments.

Read-only against MarginNote. The JSON and Markdown files under --out are derived
views; they are never written back to the library.
"""

import argparse
import collections
import datetime
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request


CFG = os.path.join(os.path.expanduser("~"), ".config", "mn-bridge")
PAGE = 5000
BATCH = 200

RELATION_ALIASES = {
    "上下位": "上下位",
    "组成": "组成",
    "因果": "因果",
    "支持": "支持",
    "冲突/矛盾": "冲突/矛盾",
    "冲突/反驳": "冲突/反驳",
    "矛盾": "冲突/矛盾",
    "反驳": "冲突/反驳",
    "相关": "相关",
}

REVIEW_MARKER = "【审查建议】"

LINK_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(?P<label>冲突/矛盾|冲突/反驳|上下位|组成|因果|支持|矛盾|反驳|相关)"
    r"\s*(?P<arrow>→|←|↔)\s*"
    r"\[(?P<display>[^\]]+)\]"
    r"\(marginnote4app://note/(?P<target>[0-9A-Fa-f-]{36})\)\s*$"
)

LINK_ALIAS_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(?P<label>冲突/矛盾|冲突/反驳|上下位|组成|因果|支持|矛盾|反驳|相关)"
    r"\s*(?P<arrow>→|←|↔)\s*"
    r"\[(?P<display>[^\]]+)\]"
    r"\(marginnote4app://note/(?P<target>[0-9A-Fa-f-]{36}|\$alias:[A-Za-z0-9_.-]+)\)\s*$"
)

QUALIFIER_PREFIXES = ("依据：", "条件：", "范围：", "共同维度：", "说明：")


def cfg(name):
    with open(os.path.join(CFG, name)) as fh:
        return fh.read().strip()


def bridge(base, token, path, method="GET", body=None, timeout=180):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raise SystemExit(
            "HTTP %s %s -> %s"
            % (exc.code, path, exc.read().decode(errors="replace")[:500])
        )
    except urllib.error.URLError as exc:
        raise SystemExit(
            "连接失败（%s）。确认 MarginNote 在线、连接地址有效且本机有网络权限。"
            % exc
        )


def find_study_set(base, token, title):
    result = bridge(base, token, "/library/study-sets")
    for study_set in result.get("items", []):
        if study_set.get("title") == title:
            return study_set
    raise SystemExit("找不到学习集 %r；先用 /library/study-sets 核对名称。" % title)


def fetch_tree(base, token, topicid):
    nodes = []
    cursor = None
    while True:
        path = "/study-sets/%s/tree?limit=%d" % (topicid, PAGE)
        if cursor:
            path += "&cursor=" + str(cursor)
        page = bridge(base, token, path)
        nodes.extend(page.get("nodes", []))
        cursor = page.get("nextCursor")
        if not cursor:
            return nodes


def fetch_notes(base, token, noteids):
    items = []
    for index in range(0, len(noteids), BATCH):
        result = bridge(
            base,
            token,
            "/notes/batch-get",
            "POST",
            {"noteIds": noteids[index:index + BATCH]},
        )
        items.extend(result.get("items", []))
    return items


def expected_arrow(relation):
    if relation in ("上下位", "组成", "因果", "支持", "冲突/反驳"):
        return "→"
    return "↔"


def is_review_comment(text):
    return (text or "").lstrip().startswith(REVIEW_MARKER)


def parse_relation_part(text, allow_alias=False):
    """Return one parsed relation or a list of validation errors."""
    lines = (text or "").splitlines()
    pattern = LINK_ALIAS_RE if allow_alias else LINK_RE
    matches = []
    for line_no, line in enumerate(lines, 1):
        match = pattern.match(line)
        if match:
            matches.append((line_no, match))

    if not matches:
        suspicious = re.search(
            r"(?m)^\s*(?:[-*]\s*)?(?:冲突/矛盾|冲突/反驳|上下位|组成|因果|支持|矛盾|反驳|相关)"
            r"(?:\s|$)",
            text or "",
        )
        if suspicious:
            return None, ["疑似关系评论，但首行不符合“关系 箭头 [文本](note URL)”格式"]
        return None, []

    if len(matches) > 1:
        return None, [
            "同一条评论发现 %d 条关系；必须拆成一条评论一条关系" % len(matches)
        ]

    line_no, match = matches[0]
    raw_label = match.group("label")
    relation = RELATION_ALIASES[raw_label]
    arrow = match.group("arrow")
    expected = expected_arrow(relation)
    errors = []
    if arrow != expected:
        errors.append(
            "关系 %s 应使用 %s，实际为 %s" % (relation, expected, arrow)
        )
    if line_no != 1:
        errors.append("关系行必须位于评论第一行")

    qualifier_lines = []
    for line in lines[1:]:
        stripped = line.strip()
        if stripped:
            qualifier_lines.append(stripped)
    qualifier = "\n".join(qualifier_lines)
    if relation == "相关" and not any(
        line.startswith("共同维度：") for line in qualifier_lines
    ):
        errors.append("相关关系必须写“共同维度：……”")
    if relation == "因果" and not any(
        line.startswith(("条件：", "范围：")) for line in qualifier_lines
    ):
        errors.append("因果关系必须写“条件：……”或“范围：……”")
    if relation in ("支持", "冲突/反驳") and not any(
        line.startswith(("依据：", "范围：")) for line in qualifier_lines
    ):
        errors.append("%s关系必须写“依据：……”或“范围：……”" % relation)

    raw_target = match.group("target")
    target_norm = raw_target if raw_target.startswith("$alias:") else raw_target.upper()
    edge = {
        "relation": relation,
        "arrow": arrow,
        "display": match.group("display").strip(),
        "target_noteid": target_norm,
        "qualifier": qualifier,
        "relation_line": lines[0].strip(),
        "errors": errors,
    }
    return edge, errors


def relation_direction(owner, edge):
    """Return semantic endpoints for an edge comment."""
    target = edge["target_noteid"]
    if edge["arrow"] == "→":
        return owner, target
    if edge["arrow"] == "←":
        return target, owner
    return None, None


def node_summary(noteid, notes, tree_nodes):
    note = notes.get(noteid) or {}
    tree = tree_nodes.get(noteid) or {}
    ref = note.get("reference") or {}
    return {
        "noteid": noteid,
        "title": (note.get("title") or tree.get("title") or "").strip(),
        "preview": " ".join((note.get("preview") or tree.get("preview") or "").split())[:180],
        "parent": tree.get("parent"),
        "childCount": tree.get("childCount"),
        "isReference": bool(ref.get("isReference")),
        "sourceNoteId": ref.get("sourceNoteId"),
        "hashtags": note.get("hashtags") or note.get("hashtagPaths") or [],
        "present": bool(noteid in notes or noteid in tree_nodes),
    }


def build_paths(tree_nodes):
    children = collections.defaultdict(list)
    for node in tree_nodes.values():
        children[node.get("parent")].append(node)
    paths = {}

    def walk(parent, chain):
        for node in children.get(parent, []):
            title = (node.get("title") or node.get("preview") or "").strip()
            here = chain + ([title] if title else [])
            paths[node["noteid"]] = here
            walk(node["noteid"], here)

    walk(None, [])
    return paths


def make_edge_id(owner, edge):
    payload = "\0".join(
        [
            owner,
            edge["relation"],
            edge["arrow"],
            edge["target_noteid"],
            edge["qualifier"],
        ]
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def edge_key(edge):
    return (
        edge["owner_noteid"],
        edge["relation"],
        edge["target"]["noteid"],
        edge["qualifier"],
    )


def render_markdown(payload):
    lines = [
        "# %s · 派生关系索引" % payload["studySet"],
        "",
        "> 生成 %s；节点 %d；解析关系 %d；入边视图 %d；"
        "重复键 %d；无效评论 %d。"
        % (
            payload["generatedAt"],
            payload["nodeCount"],
            len(payload["relations"]),
            sum(len(items) for items in payload["inbound"].values()),
            len(payload["duplicateKeys"]),
            len(payload["invalidComments"]),
        ),
        "> 本文件从卡片 Markdown 评论派生，不写回 MarginNote。",
        "",
    ]

    if payload["invalidComments"]:
        lines += ["## 无效关系评论", ""]
        for item in payload["invalidComments"]:
            source = item["source"]
            lines.append(
                "- %s `%s` · part %s：%s"
                % (
                    source["title"] or "(无标题)",
                    source["noteid"][:8],
                    item["partIndex"],
                    "；".join(item["errors"]),
                )
            )
        lines.append("")

    if payload["duplicateKeys"]:
        lines += ["## 重复关系键", ""]
        for item in payload["duplicateKeys"]:
            lines.append(
                "- %s → %s · %s · %d 条"
                % (
                    item["source"]["title"] or item["source"]["noteid"][:8],
                    item["target"]["title"] or item["target"]["noteid"][:8],
                    item["relation"],
                    item["count"],
                )
            )
        lines.append("")

    lines += ["## 入边", ""]
    if not any(payload["inbound"].values()):
        lines.append("暂无匹配的关系入边。")
        lines.append("")

    for target_id in sorted(
        payload["inbound"],
        key=lambda nid: (
            payload["nodes"].get(nid, {}).get("title", "").lower(),
            nid,
        ),
    ):
        incoming = payload["inbound"][target_id]
        if not incoming:
            continue
        target = payload["nodes"].get(target_id) or {
            "noteid": target_id,
            "title": "",
            "present": False,
        }
        lines.append(
            "### %s `%s`"
            % (target["title"] or "(目标不在当前树中)", target_id[:8])
        )
        lines.append("")
        for item in incoming:
            source = item["source"]
            lines.append(
                "- %s · %s `%s`%s"
                % (
                    item["relation"],
                    source["title"] or "(无标题)",
                    source["noteid"][:8],
                    "" if source["present"] else "（不在当前树中）",
                )
            )
            if item["qualifier"]:
                lines.append("  - " + item["qualifier"].replace("\n", "；"))
        lines.append("")

    lines += ["## 出边", ""]
    if not payload["relations"]:
        lines.append("暂无已解析关系。")
    for edge in payload["relations"]:
        source = edge["source"]
        target = edge["target"]
        lines.append(
            "- %s `%s` %s %s · %s `%s`"
            % (
                source["title"] or "(无标题)",
                source["noteid"][:8],
                edge["arrow"],
                edge["relation"],
                target["title"] or edge["display"],
                target["noteid"][:8],
            )
        )
        if edge["qualifier"]:
            lines.append("  - " + edge["qualifier"].replace("\n", "；"))
    lines.append("")
    return "\n".join(lines)


def main(argv):
    parser = argparse.ArgumentParser(
        description="从 MarginNote Markdown 评论派生关系出边/入边；只读。"
    )
    parser.add_argument("--study-set", default="知识树")
    parser.add_argument("--out", default=os.path.join("work", "mn"))
    args = parser.parse_args(argv)

    base = cfg("base").rstrip("/")
    token = cfg("token")
    study_set = find_study_set(base, token, args.study_set)
    topicid = study_set["topicid"]
    tree_list = fetch_tree(base, token, topicid)
    tree_nodes = {node["noteid"]: node for node in tree_list}
    note_list = fetch_notes(base, token, [node["noteid"] for node in tree_list])
    notes = {note["noteid"]: note for note in note_list}
    paths = build_paths(tree_nodes)

    relations = []
    invalid_comments = []
    for owner_id, note in notes.items():
        for part in note.get("parts", []):
            index = part.get("index")
            if not isinstance(index, int) or index < 1:
                continue
            text = part.get("text") or ""
            if is_review_comment(text):
                continue
            edge, errors = parse_relation_part(text)
            if edge is None:
                if errors:
                    invalid_comments.append(
                        {
                            "source": node_summary(owner_id, notes, tree_nodes),
                            "partIndex": index,
                            "text": text,
                            "errors": errors,
                        }
                    )
                continue

            source = node_summary(owner_id, notes, tree_nodes)
            target = node_summary(edge["target_noteid"], notes, tree_nodes)
            semantic_from, semantic_to = relation_direction(owner_id, edge)
            item = {
                "edgeId": make_edge_id(owner_id, edge),
                "owner_noteid": owner_id,
                "source": source,
                "target": target,
                "relation": edge["relation"],
                "arrow": edge["arrow"],
                "semanticFrom": semantic_from,
                "semanticTo": semantic_to,
                "display": edge["display"],
                "qualifier": edge["qualifier"],
                "partIndex": index,
                "path": " / ".join(paths.get(owner_id, []))[:500],
                "errors": errors,
            }
            relations.append(item)
            if errors:
                invalid_comments.append(
                    {
                        "source": source,
                        "partIndex": index,
                        "text": text,
                        "errors": errors,
                    }
                )

    duplicate_groups = collections.defaultdict(list)
    for edge in relations:
        duplicate_groups[edge_key(edge)].append(edge)
    duplicate_keys = []
    for group in duplicate_groups.values():
        if len(group) < 2:
            continue
        first = group[0]
        duplicate_keys.append(
            {
                "source": first["source"],
                "target": first["target"],
                "relation": first["relation"],
                "qualifier": first["qualifier"],
                "count": len(group),
                "edgeIds": [item["edgeId"] for item in group],
            }
        )

    inbound = collections.defaultdict(list)
    outbound = collections.defaultdict(list)
    for edge in relations:
        outbound[edge["source"]["noteid"]].append(
            {
                "relation": edge["relation"],
                "target": edge["target"],
                "qualifier": edge["qualifier"],
                "semanticFrom": edge["semanticFrom"],
                "semanticTo": edge["semanticTo"],
            }
        )
        if edge["arrow"] == "↔":
            inbound[edge["source"]["noteid"]].append(
                {
                    "relation": edge["relation"],
                    "source": edge["target"],
                    "qualifier": edge["qualifier"],
                    "symmetric": True,
                }
            )
            inbound[edge["target"]["noteid"]].append(
                {
                    "relation": edge["relation"],
                    "source": edge["source"],
                    "qualifier": edge["qualifier"],
                    "symmetric": True,
                }
            )
        elif edge["semanticTo"]:
            inbound[edge["semanticTo"]].append(
                {
                    "relation": edge["relation"],
                    "source": edge["source"],
                    "qualifier": edge["qualifier"],
                    "symmetric": False,
                }
            )

    same_source_warnings = []
    by_source_ref = collections.defaultdict(set)
    for edge in relations:
        source_note = edge["source"].get("sourceNoteId")
        if source_note:
            by_source_ref[source_note].add(edge["source"]["noteid"])
    for source_note, noteids in by_source_ref.items():
        if len(noteids) > 1:
            same_source_warnings.append(
                {
                    "sourceNoteId": source_note,
                    "referenceCardIds": sorted(noteids),
                    "warning": "同源引用卡承载关系评论；核对是否复制进了错误语境",
                }
            )

    node_map = {
        noteid: node_summary(noteid, notes, tree_nodes)
        for noteid in sorted(set(notes) | set(tree_nodes) | {
            edge["target"]["noteid"] for edge in relations
        })
    }
    payload = {
        "studySet": study_set["title"],
        "topicid": topicid,
        "generatedAt": datetime.datetime.now().isoformat(timespec="seconds"),
        "nodeCount": len(tree_list),
        "nodes": node_map,
        "relations": relations,
        "outbound": dict(outbound),
        "inbound": dict(inbound),
        "invalidComments": invalid_comments,
        "duplicateKeys": duplicate_keys,
        "sameSourceWarnings": same_source_warnings,
    }

    os.makedirs(args.out, exist_ok=True)
    json_path = os.path.join(args.out, "relations.json")
    md_path = os.path.join(args.out, "relations.md")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(render_markdown(payload))

    print(
        "%s：%d 节点，%d 条关系，%d 条无效评论，%d 个重复键。"
        % (
            study_set["title"],
            len(tree_list),
            len(relations),
            len(invalid_comments),
            len(duplicate_keys),
        )
    )
    if same_source_warnings:
        print("警告：%d 个同源概念在多个引用卡上承载关系评论。"
              % len(same_source_warnings))
    print("写出：" + json_path + "、" + md_path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
