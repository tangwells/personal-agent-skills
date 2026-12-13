#!/usr/bin/env python3
"""Find cards by keyword and check whether they are already in the topic MOC.

Read-only. Use it before advising a placement: it shows the source card, whether it was
already referenced into the MOC, and which nodes are candidate topic/subtopic containers.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

CFG = os.path.join(os.path.expanduser("~"), ".config", "mn-bridge")


def cfg(name):
    with open(os.path.join(CFG, name)) as fh:
        return fh.read().strip()


def call(base, token, path, method="GET", body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raise SystemExit("HTTP %s %s -> %s" % (exc.code, path, exc.read().decode()[:300]))
    except urllib.error.URLError as exc:
        raise SystemExit("连接失败（%s）。确认设备在线、MarginNote 在前台、本机有网络权限。" % exc)


def strip_tags(text):
    return re.sub(r"<[^>]+>", "", text or "")


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--query", action="append", required=True, help="关键词，可重复")
    ap.add_argument("--index", default="",
                    help="MOC 索引 JSON（如 <work_dir>/moc-index.json，由 mn_moc_index.py 生成）")
    ap.add_argument("--hits", type=int, default=10)
    args = ap.parse_args(argv)
    base, token = cfg("base").rstrip("/"), cfg("token")

    rows = []
    if args.index and os.path.exists(args.index):
        with open(args.index) as fh:
            data = json.load(fh)
        rows = data.get("nodes", data if isinstance(data, list) else [])
    else:
        print("提示：未提供有效的 --index <work_dir>/moc-index.json，跳过「是否已在树里」检查；可先运行 mn_moc_index.py。")

    by_node = {r["noteid"]: r for r in rows}
    by_source = {}
    for r in rows:
        if r.get("sourceNoteId") and r.get("isReference"):
            by_source.setdefault(r["sourceNoteId"], r)

    for q in args.query:
        path = "/search?q=%s&scope=notes" % urllib.parse.quote(q)
        res = call(base, token, path)
        hits = (res.get("notes") or [])[:args.hits]
        print("=== 搜索 %r：命中 %d（scanned %s%s）" % (
            q, len(res.get("notes") or []), res.get("scanned"),
            "，truncated" if res.get("truncated") else ""))
        for h in hits:
            nid = h.get("noteid")
            where = h.get("topicTitle") or h.get("topicid", "")
            state = ""
            if nid in by_node:
                state = "已在树里 · %s" % by_node[nid].get("path", "")
            elif nid in by_source:
                state = "已被引用 · %s" % by_source[nid].get("path", "")
            print("  [%s] %s | %s" % (where, (h.get("title") or "(无标题)")[:60], nid[:8]))
            print("      %s" % state if state else "      （尚未进树）")
            snip = " ".join(strip_tags(h.get("snippet")).split())[:150]
            if snip:
                print("      %s" % snip)
        cand = [r for r in rows if q.lower() in (r.get("title") or "").lower()
                or all(tok.lower() in (r.get("title") or "").lower()
                       for tok in re.split(r"\s+", q) if tok)]
        if cand:
            print("  — 树里标题含关键词的候选 topic/子主题容器：")
            for r in cand[:12]:
                print("    [%s] %s `%s` ← %s" % (
                    r.get("role"), (r.get("title") or "")[:44], r["noteid"][:8],
                    (r.get("path") or "")[:70]))
        print()


if __name__ == "__main__":
    main(sys.argv[1:])
