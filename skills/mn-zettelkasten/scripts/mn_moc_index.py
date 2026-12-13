#!/usr/bin/env python3
"""Snapshot a MarginNote topic/MOC study set: structural roles, parents, bodies, contracts, hashtags, and homonyms.

Writes <out>/moc-index.json, <out>/moc-index.md, and <out>/moc-roots.md. Read-only against MarginNote.
Tree parent/child is topic assembly, not semantic relation. Colours remain visual
metadata only.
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

# role per colourIndex, for study sets using the default 16-colour palette
ROLE = {14: "领域锚点", 13: "领域锚点", 9: "课题卡", 4: "概念卡", 1: "原子卡"}
LABEL = {0: "浅黄", 1: "浅绿", 2: "浅蓝", 3: "浅粉", 4: "黄", 5: "绿", 6: "亮蓝",
         7: "红", 8: "橙", 9: "深绿", 10: "深蓝", 11: "深红", 12: "白",
         13: "浅灰", 14: "灰", 15: "紫", -1: "无色"}


def cfg(name):
    with open(os.path.join(CFG, name), encoding="utf-8") as fh:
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
        raise SystemExit("HTTP %s %s -> %s" % (exc.code, path, exc.read().decode()[:300]))
    except urllib.error.URLError as exc:
        raise SystemExit("连接失败（%s）。先确认设备在线、MarginNote 在前台、本机有网络权限。" % exc)


def find_study_set(base, token, title):
    for s in bridge(base, token, "/library/study-sets").get("items", []):
        if s["title"] == title:
            return s
    raise SystemExit("找不到学习集 %r；用 GET /library/study-sets 核对名称。" % title)


def fetch_tree(base, token, ss):
    nodes, cursor = [], None
    while True:
        path = "/study-sets/%s/tree?limit=%d" % (ss, PAGE)
        if cursor:
            path += "&cursor=" + str(cursor)
        page = bridge(base, token, path)
        nodes.extend(page.get("nodes", []))
        cursor = page.get("nextCursor")
        if not cursor:
            return nodes


def fetch_notes(base, token, ids):
    items = []
    for i in range(0, len(ids), BATCH):
        items.extend(bridge(base, token, "/notes/batch-get", "POST",
                            {"noteIds": ids[i:i + BATCH]}).get("items", []))
    return items


def parse_metadata_comment(note):
    """Extract Reference, Section, and Topic fields from note metadata comments."""
    result = {"reference": "", "section": "", "topic": ""}
    patterns = {
        "reference": re.compile(r"\*Reference\*\s*[:：]\s*(.+)"),
        "section": re.compile(r"\*Section\*\s*[:：]\s*(.+)"),
        "topic": re.compile(r"\*Topic\*\s*[:：]\s*(.+)"),
    }
    for part in note.get("parts", []):
        text = part.get("text") or ""
        for key, pat in patterns.items():
            if result[key]:
                continue
            m = pat.search(text)
            if m:
                val = m.group(1).strip().splitlines()[0].strip()
                if val:
                    result[key] = val
    return result


def section_of(note):
    return parse_metadata_comment(note)["section"]


def non_title_parts_of(note):
    """Return all non-empty non-title parts preserving index, kind, and text."""
    parts = []
    for part in note.get("parts", []):
        if part.get("kind") == "title":
            continue
        text = (part.get("text") or "").strip()
        if not text:
            continue
        parts.append({
            "index": part.get("index"),
            "kind": part.get("kind"),
            "text": text,
        })
    return parts


def topic_contracts_of(note):
    contracts = []
    for part in note.get("parts", []):
        text = (part.get("text") or "").strip()
        if "**主题契约**" in text:
            contracts.append(text)
    return contracts


def build_homonym_groups(rows):
    by_token = collections.defaultdict(list)
    for r in rows:
        if r["isReference"]:
            continue
        title = (r.get("title") or "").strip()
        if not title:
            continue
        for alias in re.split(r"[;；]", title):
            token = alias.strip().lower()
            if token and r["noteid"] not in by_token[token]:
                by_token[token].append(r["noteid"])
    return {
        token: noteids
        for token, noteids in sorted(by_token.items())
        if len(noteids) >= 2
    }


def render_roots_markdown(
    study_set_title,
    topicid,
    rows,
    homonym_groups,
    study_set_hashtags,
    generated_str=None,
):
    """Render a lightweight top-level roots directory with full 36-char UUIDs."""
    counts = collections.Counter(r["colorIndex"] for r in rows)
    top_rows = [r for r in rows if r.get("parent") is None]
    ts = generated_str or datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        "# %s · 顶层根目录" % study_set_title,
        "",
        "> 生成 %s；节点 %d，顶层根 %d，子脑图 %d，引用卡 %d。"
        % (
            ts,
            len(rows),
            len(top_rows),
            sum(1 for r in rows if r.get("isSubMapRoot")),
            sum(1 for r in rows if r.get("isReference")),
        ),
        "> topicid `%s`；仅列顶层根（含完整 36 位 UUID），完整正文按需局部查询 `moc-index.json`。"
        % topicid,
        "> 颜色分布："
        + "，".join("%s %d" % (ROLE.get(c, "未分类"), n) for c, n in counts.most_common()),
        "",
        "## 顶层根节点",
        "",
    ]
    if not top_rows:
        lines += ["暂无。", ""]
    for r in top_rows:
        extra = []
        if r.get("isSubMapRoot"):
            extra.append("子脑图")
        if r.get("childCount"):
            extra.append("%d 子卡" % r["childCount"])
        if r.get("isReference"):
            extra.append("引用卡")
        extra_str = "（%s）" % "、".join(extra) if extra else ""
        title = (r.get("title") or "(无标题)")[:80].replace("\n", " ")
        tags = r.get("hashtags") or []
        tags_part = (" | 标签：" + " ".join(tags)) if tags else ""
        lines.append(
            "- [%s] %s%s `%s`%s"
            % (
                ROLE.get(r.get("colorIndex"), "未分类"),
                title,
                extra_str,
                r["noteid"],
                tags_part,
            )
        )
        contracts = r.get("topicContracts") or []
        if contracts:
            first_contract = " ".join(contracts[0].split())[:180]
            lines.append("  - 契约：%s" % first_contract)

    lines += ["", "## 同名概念组", ""]
    if not homonym_groups:
        lines += ["暂无。", ""]
    else:
        for token, noteids in homonym_groups.items():
            lines.append("- %s：%s" % (token, "、".join("`%s`" % nid for nid in noteids)))
        lines.append("")

    lines += ["## 现有标签", ""]
    if not study_set_hashtags:
        lines += ["暂无。", ""]
    else:
        lines.append(" ".join("`%s`" % tag for tag in study_set_hashtags))
        lines.append("")

    return "\n".join(lines)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--study-set", default="知识树")
    ap.add_argument("--out", default=os.path.join("work", "mn"))
    args = ap.parse_args(argv)
    base = cfg("base").rstrip("/")
    token = cfg("token")

    ss = find_study_set(base, token, args.study_set)
    palette = bridge(base, token, "/study-sets/%s/note-palette" % ss["topicid"])
    hexes = {c["colorIndex"]: (c.get("displayColor") or {}).get("hex", "")
             for c in palette.get("colors", [])}
    hashtags_resp = bridge(base, token, "/study-sets/%s/hashtags" % ss["topicid"])
    nodes = fetch_tree(base, token, ss["topicid"])
    notes = {n["noteid"]: n for n in fetch_notes(base, token, [n["noteid"] for n in nodes])}

    kids = collections.defaultdict(list)
    for n in nodes:
        kids[n["parent"]].append(n)
    paths = {}

    def walk(pid, chain):
        for n in kids.get(pid, []):
            t = (n["title"] or n["preview"] or "").strip()
            paths[n["noteid"]] = chain + [t]
            walk(n["noteid"], chain + [t])

    walk(None, [])

    rows = []
    for n in nodes:
        nid = n["noteid"]
        note = notes.get(nid) or {}
        meta = note.get("metadata") or {}
        ref = note.get("reference") or {}
        body = next((p.get("text") for p in note.get("parts", [])
                     if p.get("kind") != "title" and p.get("text")), "") or ""
        contracts = topic_contracts_of(note)
        meta_comment = parse_metadata_comment(note)
        raw_anchor = note.get("sourceAnchor") or {}
        source_anchor = {}
        for anchor_key in ("bookmd5", "page", "pageEnd"):
            val = raw_anchor.get(anchor_key)
            if val is not None and val != "":
                source_anchor[anchor_key] = val
        color = meta.get("colorIndex")
        origin = ""
        if ref.get("isReference") or meta_comment["reference"] or source_anchor.get("page"):
            bits = []
            first = meta_comment["reference"] or (ref.get("sourceNotebook") or {}).get("title", "")
            if not first and ref.get("isReference"):
                first = "?"
            if first:
                bits.append(first)
            if meta_comment["section"]:
                bits.append(meta_comment["section"])
            if source_anchor.get("page"):
                bits.append("p.%s" % source_anchor["page"])
            origin = " · ".join(bits)
        rows.append({
            "noteid": nid, "parent": n["parent"], "depth": n["depth"],
            "childCount": n["childCount"], "title": (n["title"] or "").strip(),
            "colorIndex": color, "hex": hexes.get(color, ""), "role": ROLE.get(color, "未分类"),
            "isReference": bool(ref.get("isReference")), "isSubMapRoot": bool(note.get("isSubMapRoot")),
            "sourceNoteId": ref.get("sourceNoteId"), "sourceStudySet": (ref.get("sourceNotebook") or {}).get("title"),
            "origin": origin, "hashtags": note.get("hashtags") or [],
            "reference": meta_comment["reference"],
            "section": meta_comment["section"],
            "topic": meta_comment["topic"],
            "sourceAnchor": source_anchor,
            "parts": non_title_parts_of(note),
            "bodyPreview": " ".join(body.split())[:300],
            "bodyText": body.strip(),
            "topicContracts": contracts,
            "path": " / ".join([p for p in paths.get(nid, []) if p])[:400],
        })

    homonym_groups = build_homonym_groups(rows)

    os.makedirs(args.out, exist_ok=True)
    json_path = os.path.join(args.out, "moc-index.json")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump({
            "studySet": ss["title"],
            "topicid": ss["topicid"],
            "palette": hexes,
            "generatedAt": datetime.datetime.now().isoformat(timespec="seconds"),
            "studySetHashtags": hashtags_resp.get("hashtags") or [],
            "homonymGroups": homonym_groups,
            "nodes": rows,
        }, fh, ensure_ascii=False, indent=1)

    counts = collections.Counter(r["colorIndex"] for r in rows)
    lines = ["# %s · MOC 索引" % ss["title"], "",
             "> 生成 %s；节点 %d，顶层卡 %d，子脑图 %d，引用卡 %d。" % (
                 datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), len(rows),
                 sum(1 for r in rows if r["parent"] is None),
                 sum(1 for r in rows if r["isSubMapRoot"]),
                 sum(1 for r in rows if r["isReference"])),
             "> topicid `%s`；父子/兄弟只表示 topic 组装；颜色仅作视觉辅助；"
             "`role` 只分引用卡/非引用卡，hub 是使用角色。" % ss["topicid"], "",
             "## 颜色分布", ""]
    for c, n in counts.most_common():
        lines.append("- %s %s（c%s）：%d 张" % (ROLE.get(c, "未分类"), LABEL.get(c, c), c, n))
    lines += ["", "## 结构", ""]

    order = {r["noteid"]: i for i, r in enumerate(rows)}
    row_kids = collections.defaultdict(list)
    for r in rows:
        row_kids[r["parent"]].append(r)

    def render(pid, lvl):
        for r in sorted(row_kids.get(pid, []), key=lambda x: order[x["noteid"]]):
            extra = []
            if r["isSubMapRoot"]:
                extra.append("子脑图")
            if r["childCount"]:
                extra.append("%d 子卡" % r["childCount"])
            tag = "（%s）" % "、".join(extra) if extra else ""
            origin = (" ← " + r["origin"]) if r["origin"] else ""
            lines.append("%s- [%s] %s %s `%s`%s" % (
                "  " * lvl, ROLE.get(r["colorIndex"], "未分类"),
                (r["title"] or "(无标题)")[:70].replace("\n", " "), tag,
                r["noteid"][:8], origin))
            if r.get("topicContracts"):
                first_contract = " ".join(r["topicContracts"][0].split())[:140]
                lines.append("%s  - 契约：%s" % ("  " * lvl, first_contract))
            if (not r["childCount"] or not r["title"]) and r["bodyPreview"] and r["bodyPreview"] != r["title"] and "**主题契约**" not in r["bodyPreview"]:
                lines.append("%s  - 内容：%s" % ("  " * lvl, r["bodyPreview"][:140]))
            render(r["noteid"], lvl + 1)

    render(None, 0)
    moc_md_path = os.path.join(args.out, "moc-index.md")
    with open(moc_md_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")

    roots_md_path = os.path.join(args.out, "moc-roots.md")
    roots_md = render_roots_markdown(
        ss["title"],
        ss["topicid"],
        rows,
        homonym_groups,
        hashtags_resp.get("hashtags") or [],
    )
    with open(roots_md_path, "w", encoding="utf-8") as fh:
        fh.write(roots_md)

    print("%s：%d 节点（顶层 %d，子脑图 %d，引用卡 %d）" % (
        ss["title"], len(rows), sum(1 for r in rows if r["parent"] is None),
        sum(1 for r in rows if r["isSubMapRoot"]), sum(1 for r in rows if r["isReference"])))
    print("颜色：" + "，".join("%s %d" % (ROLE.get(c, "未分类"), n) for c, n in counts.most_common()))
    print("写出：" + json_path + "、" + moc_md_path + "、" + roots_md_path)


if __name__ == "__main__":
    main(sys.argv[1:])
