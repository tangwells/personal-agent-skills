#!/usr/bin/env python3
"""Read-only Level 2/3 traceback CLI for MarginNote Bridge.

Supports:
  - siblings: batch-get sibling excerpt cards via POST /notes/batch-get
  - pages: fetch bounded physical PDF pages via GET /documents/{bookmd5}/pages
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request


CFG = os.path.join(os.path.expanduser("~"), ".config", "mn-bridge")
BATCH = 200
UUID_RE = re.compile(
    r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$"
)
RANGE_RE = re.compile(r"^([0-9A-Za-z_-]+):(\d+)(?:-(\d+))?$")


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
        raise SystemExit(
            "HTTP %s %s -> %s" % (exc.code, path, exc.read().decode(errors="replace")[:500])
        )
    except urllib.error.URLError as exc:
        raise SystemExit("连接失败（%s）。确认 MarginNote 在线且 Bridge 授权有效。" % exc)


def validate_uuids(note_ids):
    """Validate and deduplicate 36-char UUIDs while preserving order."""
    ordered = []
    seen = set()
    for raw in note_ids or []:
        val = (raw or "").strip()
        if not UUID_RE.match(val):
            raise ValueError("无效的 36 位 UUID：%r" % raw)
        upper = val.upper()
        if upper not in seen:
            seen.add(upper)
            ordered.append(val)
    if not ordered:
        raise ValueError("至少需要提供一个 36 位 UUID。")
    return ordered


def parse_page_range(spec, max_pages=5):
    """Parse <bookmd5>:<start>-<end> or <bookmd5>:<page> and enforce page bound."""
    m = RANGE_RE.match((spec or "").strip())
    if not m:
        raise ValueError("无效的页码区间 %r，期望格式为 <bookmd5>:<start>-<end> 或 <bookmd5>:<page>" % spec)
    bookmd5 = m.group(1)
    start = int(m.group(2))
    end = int(m.group(3)) if m.group(3) is not None else start
    if start < 1:
        raise ValueError("起始页码必须 >= 1，收到 %d（%s）" % (start, spec))
    if end < start:
        raise ValueError("结束页码 %d 小于起始页码 %d（%s）" % (end, start, spec))
    span = end - start + 1
    if span > max_pages:
        raise ValueError(
            "页码跨度 %d 页超过上限 %d 页（%s）；请收窄区间。" % (span, max_pages, spec)
        )
    return {
        "key": "%s:%d-%d" % (bookmd5, start, end),
        "bookmd5": bookmd5,
        "start": start,
        "end": end,
    }


def compact_note_item(note):
    """Extract normalized text, comments, OCR, and provenance from a batch-get note."""
    chunks = []
    parts = []
    for part in note.get("parts") or []:
        text = (part.get("text") or "").strip()
        ocr = (part.get("ocrText") or "").strip()
        entry = {
            "index": part.get("index"),
            "kind": part.get("kind"),
            "text": part.get("text") or "",
        }
        if ocr:
            entry["ocrText"] = ocr
        parts.append(entry)
        if part.get("kind") == "title":
            continue
        if text:
            chunks.append(text)
        if ocr and ocr != text:
            chunks.append(ocr)
    return {
        "noteid": note.get("noteid"),
        "title": (note.get("title") or "").strip(),
        "bodyText": "\n\n".join(chunks),
        "parts": parts,
        "sourceAnchor": note.get("sourceAnchor") or {},
        "hashtags": note.get("hashtags") or [],
        "reference": note.get("reference") or {},
    }


def _write_json(out_path, payload):
    parent = os.path.dirname(os.path.abspath(out_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def cmd_siblings(args):
    try:
        note_ids = validate_uuids(args.note_ids)
    except ValueError as exc:
        raise SystemExit(str(exc))

    base, token = cfg("base").rstrip("/"), cfg("token")
    raw_items = []
    for i in range(0, len(note_ids), BATCH):
        res = bridge(
            base,
            token,
            "/notes/batch-get",
            "POST",
            {"noteIds": note_ids[i:i + BATCH]},
        )
        raw_items.extend(res.get("items") or [])

    items = [compact_note_item(item) for item in raw_items if item.get("noteid")]
    payload = {"count": len(items), "items": items}
    if args.out:
        _write_json(args.out, payload)
        print("补读兄弟摘录卡 %d 张 -> %s" % (len(items), args.out))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_pages(args):
    specs = list(args.range or [])
    if args.book is not None or args.start is not None or args.end is not None:
        if not args.book or args.start is None:
            raise SystemExit("使用 --book/--start/--end 时必须同时提供 --book 与 --start。")
        end_val = args.start if args.end is None else args.end
        specs.append("%s:%d-%d" % (args.book, args.start, end_val))
    if not specs:
        raise SystemExit("请至少提供一个 --range <bookmd5>:<start>-<end> 或 --book/--start。")

    parsed = []
    try:
        for spec in specs:
            parsed.append(parse_page_range(spec, max_pages=args.max_pages))
    except ValueError as exc:
        raise SystemExit(str(exc))

    base, token = cfg("base").rstrip("/"), cfg("token")
    ranges = []
    for item in parsed:
        path = "/documents/%s/pages?start=%d&end=%d" % (
            item["bookmd5"],
            item["start"],
            item["end"],
        )
        data = bridge(base, token, path)
        ranges.append(
            {
                "key": item["key"],
                "bookmd5": item["bookmd5"],
                "start": item["start"],
                "end": item["end"],
                "data": data,
            }
        )

    payload = {"count": len(ranges), "ranges": ranges}
    if args.out:
        _write_json(args.out, payload)
        print("补读 PDF 页面区间 %d 组 -> %s" % (len(ranges), args.out))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="只读执行第 2/3 层渐进回溯：补读兄弟摘录卡或有界 PDF 物理页。"
    )
    sub = ap.add_subparsers(dest="command", required=True)

    sp_sib = sub.add_parser("siblings", help="按 UUID 批量补读兄弟摘录卡")
    sp_sib.add_argument("--note-ids", nargs="+", required=True, help="36 位 UUID 列表")
    sp_sib.add_argument("--out", help="输出 JSON 路径（省略则打印到 stdout）")
    sp_sib.set_defaults(func=cmd_siblings)

    sp_pages = sub.add_parser("pages", help="按 bookmd5 与物理页码补读有界 PDF 页面")
    sp_pages.add_argument(
        "--range",
        action="append",
        help="页码区间 <bookmd5>:<start>-<end> 或 <bookmd5>:<page>，可重复",
    )
    sp_pages.add_argument("--book", help="文档 bookmd5")
    sp_pages.add_argument("--start", type=int, help="起始物理页码")
    sp_pages.add_argument("--end", type=int, help="结束物理页码（省略则等于 --start）")
    sp_pages.add_argument("--max-pages", type=int, default=5, help="单区间最大页数（默认 5）")
    sp_pages.add_argument("--out", help="输出 JSON 路径（省略则打印到 stdout）")
    sp_pages.set_defaults(func=cmd_pages)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
