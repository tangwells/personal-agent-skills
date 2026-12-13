#!/usr/bin/env python3
"""Render a concise, root-focused Markdown summary from a mn-zettelkasten plan.

Designed to minimize output tokens while spotlighting what matters most to the user:
1. Newly created top-level roots (title, type/color, discipline tags, incoming cards).
2. Existing top-level roots receiving new cards (before -> +added counts).
3. Deferred/deleted exceptions and relation counts (plus receipt metadata if provided).
"""

import argparse
import collections
import json
import os
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from mn_relation_index import parse_relation_part  # noqa: E402


COLOR_ROLE = {
    4: "概念卡",
    9: "课题卡",
}


def _norm_id(raw):
    if not isinstance(raw, str):
        return ""
    return raw if raw.startswith("$alias:") else raw.upper()


def _extract_first_problem(review_text):
    lines = [ln.strip() for ln in (review_text or "").splitlines() if ln.strip()]
    status = "待重构"
    if lines and lines[0].startswith("【审查建议】"):
        status = lines[0].replace("【审查建议】", "").strip() or status
    problem = ""
    for ln in lines[1:]:
        if ln.startswith("问题："):
            problem = ln[3:].strip()
            break
    if not problem and len(lines) > 1:
        problem = lines[1]
    problem = re.sub(r"\[([^\]]+)\]\(marginnote4app://note/[^)]+\)", r"\1", problem)
    if len(problem) > 78:
        problem = problem[:76] + "…"
    return status, problem


def compute_summary(plan, moc_data, receipt=None):
    nodes = moc_data.get("nodes") or []
    by_id = {(n.get("noteid") or "").upper(): n for n in nodes if n.get("noteid")}

    # Pre-plan parent map and existing descendant count per top-level root
    orig_parent = {}
    for nid, n in by_id.items():
        p = n.get("parent")
        orig_parent[nid] = p.upper() if isinstance(p, str) and p else None

    def orig_root(nid):
        cur = nid
        seen = set()
        while cur and cur not in seen:
            seen.add(cur)
            p = orig_parent.get(cur)
            if not p or p not in by_id:
                return cur
            cur = p
        return nid

    orig_descendants = collections.Counter()
    for nid in by_id:
        r = orig_root(nid)
        if r != nid:
            orig_descendants[r] += 1

    # New top roots (createTopRoots + cloneRoots)
    receipt_root_by_alias = {}
    if receipt:
        for item in receipt.get("createdRoots") or []:
            if item.get("alias") and item.get("noteid"):
                receipt_root_by_alias[item["alias"]] = item["noteid"].upper()

    new_roots = {}
    new_root_order = []
    for item in plan.get("createTopRoots") or []:
        alias = item.get("alias") or ""
        new_root_order.append(alias)
        color_idx = item.get("colorIndex", 4)
        new_roots[alias] = {
            "alias": alias,
            "noteid": receipt_root_by_alias.get(alias),
            "title": (item.get("title") or "").strip(),
            "colorIndex": color_idx,
            "role": COLOR_ROLE.get(color_idx, "顶层根(%s)" % color_idx),
            "hasTopicContract": bool((item.get("topicContract") or "").strip()),
            "hashtags": [],
            "addedCards": [],
            "directCards": [],
        }
    for item in plan.get("cloneRoots") or []:
        alias = item.get("alias") or ""
        new_root_order.append(alias)
        new_roots[alias] = {
            "alias": alias,
            "noteid": receipt_root_by_alias.get(alias),
            "title": (item.get("title") or "").strip(),
            "colorIndex": None,
            "role": "克隆根",
            "hasTopicContract": bool((item.get("topicContract") or "").strip()),
            "hashtags": [],
            "addedCards": [],
            "directCards": [],
        }

    # Attach hashtagOps tags to new/existing roots
    root_added_tags = collections.defaultdict(list)
    for hop in plan.get("hashtagOps") or []:
        if hop.get("operation") in ("add", "replace"):
            for raw_id in hop.get("noteIds") or []:
                key = _norm_id(raw_id)
                for tag in hop.get("hashtags") or []:
                    if tag not in root_added_tags[key]:
                        root_added_tags[key].append(tag)
                if key in new_roots:
                    for tag in hop.get("hashtags") or []:
                        if tag not in new_roots[key]["hashtags"]:
                            new_roots[key]["hashtags"].append(tag)

    # Effective parent map after moves
    eff_parent = dict(orig_parent)
    for alias in new_roots:
        eff_parent[alias] = None

    moved_cards = []
    moved_seen = set()
    direct_parent_of_moved = {}
    for mv in plan.get("moves") or []:
        tgt = _norm_id(mv.get("targetParentNoteId"))
        for raw_nid in mv.get("noteIds") or []:
            nid = _norm_id(raw_nid)
            eff_parent[nid] = tgt
            direct_parent_of_moved[nid] = tgt
            if nid not in moved_seen:
                moved_seen.add(nid)
                moved_cards.append(nid)

    def eff_root(nid):
        cur = nid
        seen = set()
        while cur and cur not in seen:
            seen.add(cur)
            p = eff_parent.get(cur)
            if not p:
                return cur
            cur = p
        return nid

    existing_roots_with_cards = collections.defaultdict(
        lambda: {"addedCards": [], "directCards": []}
    )
    for nid in moved_cards:
        r = eff_root(nid)
        if r in new_roots:
            new_roots[r]["addedCards"].append(nid)
            if direct_parent_of_moved.get(nid) == r:
                new_roots[r]["directCards"].append(nid)
        else:
            existing_roots_with_cards[r]["addedCards"].append(nid)
            if direct_parent_of_moved.get(nid) == r:
                existing_roots_with_cards[r]["directCards"].append(nid)

    # Relations breakdown
    rel_by_type = collections.Counter()
    root_rel_count = 0
    atom_rel_count = 0
    rel_only_existing_roots = set()
    new_root_real_ids = set(receipt_root_by_alias.values())
    for rel in plan.get("relationComments") or []:
        src = _norm_id(rel.get("sourceNoteId"))
        edge, _ = parse_relation_part(rel.get("text") or "", allow_alias=True)
        if not edge:
            continue
        rel_type = edge["relation"]
        rel_by_type[rel_type] += 1
        tgt = _norm_id(edge["target_noteid"])
        src_is_root = src in new_roots or src in new_root_real_ids or (src in by_id and by_id[src].get("parent") is None)
        tgt_is_root = tgt in new_roots or tgt in new_root_real_ids or (tgt in by_id and by_id[tgt].get("parent") is None)
        if src_is_root and tgt_is_root:
            root_rel_count += 1
        else:
            atom_rel_count += 1
        for endpoint in (src, tgt):
            if (
                endpoint in by_id
                and by_id[endpoint].get("parent") is None
                and endpoint not in existing_roots_with_cards
                and endpoint not in new_roots
            ):
                rel_only_existing_roots.add(endpoint)

    # Review comments & deletions
    review_items = []
    status_counts = collections.Counter()
    for rc in plan.get("reviewComments") or []:
        nid = _norm_id(rc.get("noteId"))
        action = rc.get("action") or "append"
        if action == "delete":
            status_counts["删除旧建议"] += 1
            review_items.append({"noteid": nid, "status": "删除旧建议", "problem": "迁出清理旧评论"})
        else:
            st, prob = _extract_first_problem(rc.get("text") or "")
            status_counts[st] += 1
            review_items.append({"noteid": nid, "status": st, "problem": prob})

    delete_items = []
    for d in plan.get("deleteDuplicateRefs") or []:
        delete_items.append(
            {
                "noteid": _norm_id(d.get("noteId")),
                "keptNoteId": _norm_id(d.get("keptNoteId")),
                "reason": (d.get("reason") or "").strip(),
            }
        )

    existing_rows = []
    for rid, info in existing_roots_with_cards.items():
        node = by_id.get(rid) or {}
        existing_rows.append(
            {
                "noteid": rid,
                "title": (node.get("title") or rid[:8]).strip(),
                "role": node.get("role") or "顶层根",
                "beforeCount": orig_descendants.get(rid, 0),
                "addedCount": len(info["addedCards"]),
                "directBranches": len(info["directCards"]),
            }
        )
    existing_rows.sort(key=lambda r: (-r["addedCount"], r["title"]))

    return {
        "studySet": plan.get("studySet") or "知识树",
        "expectedInboxCount": len(plan.get("expectedInboxIds") or []),
        "moveCount": len(moved_cards),
        "keepUnchangedCount": len(plan.get("keepUnchanged") or []),
        "newRoots": [new_roots[a] for a in new_root_order],
        "existingRootsWithCards": existing_rows,
        "relOnlyExistingRoots": [
            {"noteid": rid, "title": (by_id[rid].get("title") or rid[:8]).strip()}
            for rid in sorted(rel_only_existing_roots)
        ],
        "reviewItems": review_items,
        "reviewStatusCounts": dict(status_counts),
        "deleteItems": delete_items,
        "relationTotal": sum(rel_by_type.values()),
        "relationByType": dict(rel_by_type),
        "rootRelationCount": root_rel_count,
        "atomRelationCount": atom_rel_count,
        "receipt": receipt,
    }


def render_markdown(summary, verbose=False):
    lines = []
    mode = "写后回执" if summary.get("receipt") else "写前确认摘要（只读）"
    lines.append("### %s｜%s" % (mode, summary["studySet"]))
    lines.append("")
    lines.append(
        "- **本批覆盖**：%d 张（迁出 **%d**｜留置写建议 **%d**｜删重 **%d**｜维持不变 **%d**）"
        % (
            summary["expectedInboxCount"],
            summary["moveCount"],
            len(summary["reviewItems"]),
            len(summary["deleteItems"]),
            summary["keepUnchangedCount"],
        )
    )
    lines.append(
        "- **根节点变化**：新增顶层根 **%d** 个｜旧根新入卡 **%d** 个｜新增语义关系 **%d** 条（顶层根 %d + 原子卡 %d）"
        % (
            len(summary["newRoots"]),
            len(summary["existingRootsWithCards"]),
            summary["relationTotal"],
            summary["rootRelationCount"],
            summary["atomRelationCount"],
        )
    )
    lines.append("")

    # 1. Newly created top-level roots
    lines.append("#### 1. 新增顶层根节点（%d）" % len(summary["newRoots"]))
    if not summary["newRoots"]:
        lines.append("- 无新增顶层根。")
    else:
        lines.append("| 标题 | 类型 | 学科标签 | 挂入卡数 | ID / 备注 |")
        lines.append("| --- | --- | --- | ---: | --- |")
        for nr in summary["newRoots"]:
            tags = " ".join(nr["hashtags"]) or "-"
            id_col = "`%s`" % nr["noteid"][:8] if nr.get("noteid") else "`%s`" % nr["alias"]
            if nr["hasTopicContract"]:
                id_col += "（含主题契约）"
            lines.append(
                "| %s | %s | `%s` | +%d | %s |"
                % (
                    nr["title"].replace("|", "\\|"),
                    nr["role"],
                    tags,
                    len(nr["addedCards"]),
                    id_col,
                )
            )
    lines.append("")

    # 2. Existing top-level roots receiving new cards
    lines.append("#### 2. 有新卡加入的旧根节点（%d）" % len(summary["existingRootsWithCards"]))
    if not summary["existingRootsWithCards"]:
        lines.append("- 无旧根节点新增子卡。")
    else:
        lines.append("| 旧根节点（8位ID） | 类型 | 原有子卡 | 本次新增 | 新增顶层分支/簇 |")
        lines.append("| --- | --- | ---: | ---: | ---: |")
        for er in summary["existingRootsWithCards"]:
            lines.append(
                "| %s (`%s`) | %s | %d | **+%d** | %d |"
                % (
                    er["title"].replace("|", "\\|"),
                    er["noteid"][:8],
                    er["role"],
                    er["beforeCount"],
                    er["addedCount"],
                    er["directBranches"],
                )
            )
    if summary["relOnlyExistingRoots"]:
        rel_only = "、".join(
            "%s(`%s`)" % (r["title"], r["noteid"][:8])
            for r in summary["relOnlyExistingRoots"]
        )
        lines.append("- *仅新增关系、未加新卡的旧根*：%s" % rel_only)
    lines.append("")

    # 3. Deferred / deleted exceptions & relations
    lines.append("#### 3. 留置 / 删重与关系概况")
    if summary["reviewItems"]:
        for item in summary["reviewItems"]:
            lines.append(
                "- 留置 `%s` [**%s**]：%s"
                % (item["noteid"][:8], item["status"], item["problem"])
            )
    else:
        lines.append("- 留置写建议：0 张。")

    if summary["deleteItems"]:
        for d in summary["deleteItems"]:
            lines.append(
                "- 安全删重 `%s` → 保留 `%s`（%s）"
                % (d["noteid"][:8], d["keptNoteId"][:8], d["reason"] or "重复引用卡")
            )
    else:
        lines.append("- 安全删重：0 张。")

    if summary["relationTotal"]:
        rel_parts = "、".join(
            "%s %d" % (k, v) for k, v in sorted(summary["relationByType"].items())
        )
        lines.append("- 新增关系：%d 条（%s）" % (summary["relationTotal"], rel_parts))
    else:
        lines.append("- 新增关系：0 条。")

    # 4. Optional receipt verification block
    rcpt = summary.get("receipt")
    if rcpt:
        lines.append("")
        lines.append("#### 4. 执行与回读回执")
        snaps = []
        for s in rcpt.get("snapshots") or []:
            lbl = s.get("studySet") or summary["studySet"]
            flag = "新建" if s.get("created") else "复用基线"
            snaps.append("%s=`%s`(%s)" % (lbl, s.get("snapshotId"), flag))
        lines.append("- **版本点**：%s" % ("；".join(snaps) or "-"))
        lines.append(
            "- **回读验收**：`verified=%s`，`readbackMismatches=%d`"
            % (rcpt.get("verified"), len(rcpt.get("readbackMismatches") or []))
        )
        if verbose and rcpt.get("createdRoots"):
            for cr in rcpt["createdRoots"]:
                lines.append(
                    "  - 新建根 `%s` → `%s`（%s）"
                    % (cr.get("alias"), cr.get("noteid"), cr.get("title"))
                )

    return "\n".join(lines).rstrip() + "\n"


def main(argv):
    ap = argparse.ArgumentParser(description="从执行计划 JSON 确定性渲染根变更聚焦摘要。")
    ap.add_argument("--plan", required=True, help="执行计划 JSON 路径")
    ap.add_argument("--moc-json", required=True, help="moc-index.json 路径（写前或写后）")
    ap.add_argument("--receipt", help="可选：apply_zettelkasten_plan.py 回执 JSON 路径")
    ap.add_argument("--verbose", action="store_true", help="输出更详细的 ID 列表")
    ap.add_argument("--json", action="store_true", help="输出结构化 JSON")
    args = ap.parse_args(argv)

    with open(args.plan, encoding="utf-8") as fh:
        plan = json.load(fh)
    with open(args.moc_json, encoding="utf-8") as fh:
        moc_data = json.load(fh)
    receipt = None
    if args.receipt:
        with open(args.receipt, encoding="utf-8") as fh:
            receipt = json.load(fh)

    summary = compute_summary(plan, moc_data, receipt=receipt)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(summary, verbose=args.verbose), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
