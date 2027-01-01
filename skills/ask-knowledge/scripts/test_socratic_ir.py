#!/usr/bin/env python3
"""Unit tests for socratic_ir.py (orca-ir-queue backend).

All fixtures live in tempfile.TemporaryDirectory():
- Vault files under `<tmp>/vault`
- Queue state & socratic-state under `<tmp>/state` (ORCA_IR_QUEUE_STATE_DIR)
- Self-contained fake `orca-ir-queue` CLI script injected via ORCA_IR_QUEUE_BIN

Never touches the real Obsidian vault or ~/.local/state/orca-ir-queue/.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock


SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import socratic_ir as si  # noqa: E402


# ---------------------------------------------------------------------------
# Independent stdlib oracles (never call socratic_ir helpers for expectations)
# ---------------------------------------------------------------------------


def oracle_local_day_start_utc_iso(date_key: str) -> str:
    dt = datetime.strptime(date_key, "%Y-%m-%d")
    return dt.astimezone().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def oracle_local_date_key(iso_value: str) -> str:
    text = iso_value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        datetime.strptime(text, "%Y-%m-%d")
        return text
    norm = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    dt = datetime.fromisoformat(norm)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().strftime("%Y-%m-%d")


def oracle_today_date_key() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def oracle_date_add_days(date_key: str, days: int) -> str:
    return (datetime.strptime(date_key, "%Y-%m-%d") + timedelta(days=days)).strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# Pure-Python fake `orca-ir-queue` CLI matching real dist/cli.js contract
# ---------------------------------------------------------------------------

FAKE_ORCA_CLI_SOURCE = r'''#!/usr/bin/env python3
"""Minimal faithful fake of `orca-ir-queue` CLI for unit testing."""
import copy
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def today_key():
    return datetime.now().strftime("%Y-%m-%d")


def add_days(date_key, days):
    dt = datetime.strptime(date_key, "%Y-%m-%d")
    return (dt + timedelta(days=int(days))).strftime("%Y-%m-%d")


def fail(code, message):
    sys.stderr.write(json.dumps({"ok": False, "code": code, "error": message}) + "\n")
    raise SystemExit(2)


def state_dir():
    raw = os.environ.get("ORCA_IR_QUEUE_STATE_DIR") or str(Path.home() / ".local" / "state" / "orca-ir-queue")
    return Path(raw)


def queue_path():
    return state_dir() / "queue.json"


def calls_log_path():
    return state_dir() / "cli-calls.jsonl"


def read_doc():
    qp = queue_path()
    if not qp.is_file():
        return {"schemaVersion": 1, "updatedAt": now_iso(), "items": []}
    return json.loads(qp.read_text(encoding="utf-8"))


def write_doc(doc):
    sd = state_dir()
    sd.mkdir(parents=True, exist_ok=True)
    qp = queue_path()
    tmp = qp.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, qp)


def log_call(argv, spec_ops=None):
    sd = state_dir()
    sd.mkdir(parents=True, exist_ok=True)
    entry = {"argv": argv}
    if spec_ops is not None:
        entry["ops"] = spec_ops
    with calls_log_path().open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def parse_args(argv):
    if not argv:
        return None, {}, {}
    cmd = argv[0]
    bool_flags = {"json", "dry-run", "no-dendrite", "replace-active-base", "upsert", "help"}
    opt_bool = {"graduated"}
    flags = {}
    multi = {}
    i = 1
    while i < len(argv):
        tok = argv[i]
        if not tok.startswith("--"):
            fail("INVALID_ARGUMENT", f"Unexpected positional argument: {tok}")
        if "=" in tok:
            k, v = tok[2:].split("=", 1)
            flags[k] = v
            multi.setdefault(k, []).append(v)
            i += 1
            continue
        k = tok[2:]
        if k in bool_flags:
            flags[k] = True
            i += 1
            continue
        if k in opt_bool:
            if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                flags[k] = argv[i + 1]
                i += 2
            else:
                flags[k] = True
                i += 1
            continue
        if i + 1 >= len(argv):
            fail("MISSING_FLAG_VALUE", f"Flag --{k} requires a value")
        v = argv[i + 1]
        flags[k] = v
        multi.setdefault(k, []).append(v)
        i += 2
    return cmd, flags, multi


def ptr_key(item):
    bid = item.get("blockId")
    if isinstance(bid, str):
        bid = bid.lstrip("^") or None
    return (item.get("sourceRoot"), item.get("repoName"), item.get("sourcePath"), bid)


def resolve_one(doc, sel):
    sid = sel.get("id")
    tid = sel.get("topicId")
    bid = sel.get("blockId")
    sp = sel.get("sourcePath")
    if isinstance(bid, str):
        bid = bid.lstrip("^").strip() or None
    if not any([sid, tid, bid, sp]):
        fail("MISSING_SELECTOR", "Selector required")
    matches = []
    for it in doc["items"]:
        if sid and it.get("id") != sid:
            continue
        if tid and it.get("topicId") != tid:
            continue
        if bid and (it.get("blockId") or "").lstrip("^") != bid:
            continue
        if sp and it.get("sourcePath") != sp:
            continue
        matches.append(it)
    if not matches:
        fail("ITEM_NOT_FOUND", f"Item not found for selector {sel}")
    if len(matches) > 1:
        fail("AMBIGUOUS_SELECTOR", f"Ambiguous selector {sel}: {len(matches)} matches")
    return matches[0]


def make_item(inp, ts):
    sk = inp["sourceKind"]
    bk = inp.get("blockId")
    if isinstance(bk, str):
        bk = bk.lstrip("^").strip() or None
    if sk == "guide" and not bk:
        fail("MISSING_BLOCK_ID", "blockId required for guide")
    gk = inp.get("guidePointKind")
    if sk == "guide" and gk not in ("base", "snag"):
        fail("MISSING_GUIDE_POINT_KIND", "guidePointKind required for guide")
    prio = inp.get("priority", 5)
    if not isinstance(prio, (int, float)) or isinstance(prio, bool):
        fail("INVALID_PRIORITY", f"Invalid priority {prio!r}")
    if not (0 <= prio <= 10):
        fail("INVALID_PRIORITY", f"Priority out of range: {prio}")
    return {
        "id": inp.get("id") or f"iq_{os.urandom(4).hex()}",
        "kind": inp["kind"],
        "sourceKind": sk,
        "sourceRoot": inp["sourceRoot"],
        "repoName": inp.get("repoName"),
        "sourcePath": inp["sourcePath"],
        "blockId": bk,
        "sectionAnchor": inp.get("sectionAnchor"),
        "topicId": inp.get("topicId"),
        "title": inp.get("title") or Path(inp["sourcePath"]).stem,
        "guidePointKind": gk,
        "status": inp.get("status") or "active",
        "priority": prio,
        "nextReviewAt": inp.get("nextReviewAt") or today_key(),
        "intervalDays": int(inp.get("intervalDays", 1)),
        "lastReviewedAt": inp.get("lastReviewedAt"),
        "deferCount": int(inp.get("deferCount", 0)),
        "rescheduleReason": inp.get("rescheduleReason"),
        "doneReason": inp.get("doneReason"),
        "graduated": bool(inp.get("graduated", False)),
        "outputStage": inp.get("outputStage"),
        "logAnchors": list(inp.get("logAnchors") or []),
        "tags": list(inp.get("tags") or []),
        "createdAt": ts,
        "updatedAt": ts,
    }


def apply_add(doc, inp, ts, upsert=False, replace_base=False):
    cand = make_item(inp, ts)
    ck = ptr_key(cand)
    existing = next((it for it in doc["items"] if ptr_key(it) == ck), None)
    if existing is not None:
        if not upsert:
            fail("DUPLICATE_POINTER", f"Duplicate pointer {cand['sourcePath']}")
        for field in (
            "title", "guidePointKind", "status", "priority", "nextReviewAt",
            "intervalDays", "lastReviewedAt", "deferCount", "rescheduleReason",
            "doneReason", "graduated", "outputStage", "logAnchors", "tags",
            "topicId", "sectionAnchor",
        ):
            if field in inp:
                existing[field] = cand[field]
        existing["updatedAt"] = ts
        return existing, True
    if cand["status"] == "active" and cand["sourceKind"] == "guide" and cand["guidePointKind"] == "base":
        conflicts = [
            it for it in doc["items"]
            if it["status"] == "active" and it["sourceKind"] == "guide"
            and it["guidePointKind"] == "base" and it["sourcePath"] == cand["sourcePath"]
        ]
        if conflicts and not replace_base:
            fail("ACTIVE_BASE_LIMIT_EXCEEDED", f"Active base exists for {cand['sourcePath']}")
        for old in conflicts:
            old["status"] = "done"
            old["doneReason"] = "archived"
            old["updatedAt"] = ts
    doc["items"].append(cand)
    doc["updatedAt"] = ts
    return cand, False


def apply_update(item, patch, ts):
    if "progressNote" in patch:
        fail("FORBIDDEN_FIELD", "progressNote is forbidden")
    if "title" in patch:
        if not str(patch["title"]).strip():
            fail("INVALID_TITLE", "title must be non-empty")
        item["title"] = patch["title"].strip()
    if "priority" in patch:
        p = patch["priority"]
        if not isinstance(p, int) or isinstance(p, bool) or not (1 <= p <= 10):
            fail("INVALID_PRIORITY", f"Invalid priority {p!r}")
        item["priority"] = p
    for f in (
        "outputStage", "logAnchors", "sectionAnchor", "topicId", "tags",
        "guidePointKind", "graduated", "nextReviewAt", "intervalDays",
        "lastReviewedAt", "rescheduleReason",
    ):
        if f in patch:
            item[f] = patch[f]
    item["updatedAt"] = ts
    # Invariant: update NEVER increments deferCount
    return item


def apply_reschedule(item, days, date, reason, ts):
    if item["status"] != "active":
        fail("ITEM_NOT_ACTIVE", f"Item {item['id']} is {item['status']}")
    if (days is None) == (date is None):
        fail("INVALID_RESCHEDULE", "Specify exactly one of days or date")
    if date is not None:
        item["nextReviewAt"] = date
        t0 = datetime.strptime(today_key(), "%Y-%m-%d")
        t1 = datetime.strptime(date, "%Y-%m-%d")
        item["intervalDays"] = max(0, (t1 - t0).days)
    else:
        item["nextReviewAt"] = add_days(today_key(), int(days))
        item["intervalDays"] = int(days)
    item["lastReviewedAt"] = ts
    item["deferCount"] = int(item.get("deferCount") or 0) + 1
    if reason is not None:
        item["rescheduleReason"] = reason
    item["updatedAt"] = ts
    # Invariant: reschedule NEVER modifies priority or status
    return item


def apply_done(doc, sel, reason, ts):
    if any([sel.get("id"), sel.get("topicId"), sel.get("blockId")]):
        it = resolve_one(doc, sel)
        r = reason or "completed"
        if r not in ("completed", "archived", "graduated"):
            fail("INVALID_DONE_REASON", f"Invalid doneReason {r}")
        it["status"] = "done"
        it["doneReason"] = r
        if r == "graduated":
            it["graduated"] = True
        it["updatedAt"] = ts
        return [it]
    sp = sel.get("sourcePath")
    if not sp:
        fail("INVALID_DONE_ARGS", "Specify selector or sourcePath")
    r = reason or "archived"
    matched = [it for it in doc["items"] if it["status"] == "active" and it["sourcePath"] == sp]
    for it in matched:
        it["status"] = "done"
        it["doneReason"] = r
        if r == "graduated":
            it["graduated"] = True
        it["updatedAt"] = ts
    return matched


def main():
    argv = sys.argv[1:]
    cmd, flags, multi = parse_args(argv)
    if os.environ.get("FAKE_ORCA_SLEEP_SEC"):
        time.sleep(float(os.environ["FAKE_ORCA_SLEEP_SEC"]))
    if os.environ.get("FAKE_ORCA_BAD_JSON") == "1":
        sys.stdout.write("{not-valid-json")
        return
    if os.environ.get("FAKE_ORCA_FAIL_CMD") == cmd:
        code = int(os.environ.get("FAKE_ORCA_EXIT_CODE", "2"))
        sys.stderr.write(json.dumps({"ok": False, "code": "INJECTED_ERROR", "error": f"injected failure for {cmd}"}) + "\n")
        raise SystemExit(code)

    ts = now_iso()
    dry = bool(flags.get("dry-run"))
    doc = read_doc()

    if cmd == "list":
        log_call(argv)
        items = list(doc["items"])
        st = flags.get("status", "all")
        if st != "all":
            items = [it for it in items if it.get("status") == st]
        kd = flags.get("kind", "all")
        if kd != "all":
            items = [it for it in items if it.get("kind") == kd]
        sk = flags.get("source-kind", "all")
        if sk != "all":
            items = [it for it in items if it.get("sourceKind") == sk]
        tid = flags.get("topic-id")
        if tid:
            items = [it for it in items if it.get("topicId") == tid]
        bid = flags.get("block-id")
        if bid:
            nb = bid.lstrip("^")
            items = [it for it in items if (it.get("blockId") or "").lstrip("^") == nb]
        sys.stdout.write(json.dumps({"ok": True, "items": items}, ensure_ascii=False) + "\n")
        return

    if cmd == "show":
        log_call(argv)
        it = resolve_one(doc, {
            "id": flags.get("id"), "topicId": flags.get("topic-id"),
            "blockId": flags.get("block-id"), "sourcePath": flags.get("source-path"),
        })
        sys.stdout.write(json.dumps({"ok": True, "item": it}, ensure_ascii=False) + "\n")
        return

    if cmd == "sync-batch":
        spec_path = Path(flags["spec"])
        ops = json.loads(spec_path.read_text(encoding="utf-8"))
        log_call(argv, spec_ops=ops)
        draft = copy.deepcopy(doc)
        results = []
        for idx, op_entry in enumerate(ops):
            op = op_entry.get("op")
            if op in ("add", "upsert"):
                it, upserted = apply_add(
                    draft, op_entry["input"], ts,
                    upsert=(op == "upsert" or bool(op_entry.get("upsert"))),
                    replace_base=bool(op_entry.get("replaceActiveBase")),
                )
                results.append({"index": idx, "op": op, "item": it, "upserted": upserted})
            elif op == "update":
                it = resolve_one(draft, op_entry)
                apply_update(it, op_entry["patch"], ts)
                results.append({"index": idx, "op": "update", "item": it})
            elif op == "reschedule":
                it = resolve_one(draft, op_entry)
                apply_reschedule(it, op_entry.get("days"), op_entry.get("date"), op_entry.get("reason"), ts)
                results.append({"index": idx, "op": "reschedule", "item": it})
            elif op == "done":
                items = apply_done(draft, op_entry, op_entry.get("reason"), ts)
                results.append({"index": idx, "op": "done", "items": items})
            elif op == "suspend":
                it = resolve_one(draft, op_entry)
                it["status"] = "suspended"
                it["updatedAt"] = ts
                results.append({"index": idx, "op": "suspend", "item": it})
            elif op == "resume":
                it = resolve_one(draft, op_entry)
                it["status"] = "active"
                it["doneReason"] = None
                if op_entry.get("due"):
                    it["nextReviewAt"] = op_entry["due"]
                it["updatedAt"] = ts
                results.append({"index": idx, "op": "resume", "item": it})
            elif op == "remove":
                it = resolve_one(draft, op_entry)
                draft["items"] = [x for x in draft["items"] if x["id"] != it["id"]]
                results.append({"index": idx, "op": "remove", "removedId": it["id"]})
            else:
                fail("INVALID_BATCH_OP", f"Unknown op: {op}")
        if not dry:
            write_doc(draft)
        sys.stdout.write(json.dumps({"ok": True, "dryRun": dry, "results": results}, ensure_ascii=False) + "\n")
        return

    if cmd == "update":
        log_call(argv)
        draft = copy.deepcopy(doc)
        has_id = bool(flags.get("id"))
        sel = {"id": flags["id"]} if has_id else {
            "topicId": flags.get("topic-id"), "blockId": flags.get("block-id"),
            "sourcePath": flags.get("source-path"),
        }
        it = resolve_one(draft, sel)
        patch = {}
        if "title" in flags:
            patch["title"] = flags["title"]
        if "priority" in flags:
            patch["priority"] = int(flags["priority"])
        if "next-review-at" in flags:
            patch["nextReviewAt"] = flags["next-review-at"]
        if "interval-days" in flags:
            patch["intervalDays"] = int(flags["interval-days"])
        if "last-reviewed-at" in flags:
            patch["lastReviewedAt"] = flags["last-reviewed-at"]
        if "graduated" in flags:
            v = flags["graduated"]
            patch["graduated"] = True if v is True else str(v).lower() in ("true", "1", "yes")
        if has_id and "topic-id" in flags:
            patch["topicId"] = flags["topic-id"]
        if "tags" in flags:
            patch["tags"] = [t.strip() for t in flags["tags"].split(",") if t.strip()]
        apply_update(it, patch, ts)
        if not dry:
            write_doc(draft)
        sys.stdout.write(json.dumps({"ok": True, "dryRun": dry, "item": it}, ensure_ascii=False) + "\n")
        return

    if cmd == "reschedule":
        log_call(argv)
        draft = copy.deepcopy(doc)
        it = resolve_one(draft, {
            "id": flags.get("id"), "topicId": flags.get("topic-id"),
            "blockId": flags.get("block-id"), "sourcePath": flags.get("source-path"),
        })
        apply_reschedule(
            it,
            int(flags["days"]) if "days" in flags else None,
            flags.get("date"),
            flags.get("reason"),
            ts,
        )
        if not dry:
            write_doc(draft)
        sys.stdout.write(json.dumps({"ok": True, "dryRun": dry, "item": it}, ensure_ascii=False) + "\n")
        return

    if cmd == "done":
        log_call(argv)
        draft = copy.deepcopy(doc)
        items = apply_done(draft, {
            "id": flags.get("id"), "topicId": flags.get("topic-id"),
            "blockId": flags.get("block-id"), "sourcePath": flags.get("source-path"),
        }, flags.get("reason"), ts)
        if not dry and items:
            write_doc(draft)
        sys.stdout.write(json.dumps({"ok": True, "dryRun": dry, "items": items}, ensure_ascii=False) + "\n")
        return

    fail("UNKNOWN_COMMAND", f"Unknown command: {cmd}")


if __name__ == "__main__":
    main()
'''


OR_TOPIC_MD = """---
tags:
  - Area/生产系统与仿真
aliases:
  - 运筹学
mn_roots:
  - f0000000-0000-4000-8000-000000000001
  - F0000000-0000-4000-8000-000000000002
状态: 生长中
---
# 运筹学

## 运筹模型以目标与约束形式化决策，严分可行解与最优解

正文 [^1]。

## 模型最优不等同实际最优，建模完备性决定结果真伪

```python
def fake():
    # ## 代码块里的假标题不应被解析
    return 1
```

## 开放问题

- **材料缺口示例**：一条开放问题。[^2]

[^1]: `原文直接支持`｜[链接A](marginnote4app://note/F0000000-0000-4000-8000-000000000003)、[链接B](marginnote4app://note/f0000000-0000-4000-8000-000000000003)
[^2]: [开放问题卡](marginnote4app://note/22222222-3333-4444-5555-666666666666)
"""

CONTINUATION_MD = """---
tags:
  - Area/测试
状态: 生长中
---
# 续行题

## 主张甲

正文 [^a] [^b]。

## 开放问题

- 问题 [^c]。

[^a]: [卡A](marginnote4app://note/AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE)
[^b]: 首行
  续行 [卡B](marginnote4app://note/bbbbbbbb-cccc-dddd-eeee-ffffffffffff)
[^c]: [开放](marginnote4app://note/11111111-2222-3333-4444-555555555555)
"""

RELEASE_TOPIC_MD = """---
tags:
  - Area/测试
状态: 生长中
---
# 课题十一

## 主张甲

正文 [^a]。

## 主张乙

正文 [^b]。

## 开放问题

- 问题。

[^a]: [卡A](marginnote4app://note/AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE)
[^b]: [卡B](marginnote4app://note/BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF)
"""


def topic_content(
    topic_id: str,
    title: str,
    status: str = "生长中",
    mn_roots=None,
    h2s=None,
    notes: str = "",
) -> str:
    roots = mn_roots if mn_roots is not None else ["F0000000-0000-4000-8000-000000000001"]
    root_lines = "\n".join(f"  - {r}" for r in roots)
    h2_lines = "\n".join(f"## {h}\n\n正文。\n" for h in (h2s or ["主张甲", "主张乙"]))
    return (
        "---\n"
        "tags:\n"
        "  - Area/测试\n"
        "mn_roots:\n"
        f"{root_lines}\n"
        f"状态: {status}\n"
        "---\n"
        f"# {title}\n\n"
        f"{h2_lines}\n"
        "## 开放问题\n\n"
        "- 一条开放问题。\n\n"
        f"{notes}\n"
    )


def tagged_topic_content(title: str, tags, h2s=None, status: str = "生长中", notes: str = "") -> str:
    tag_lines = "\n".join(f"  - {t}" for t in tags)
    h2_lines = "\n".join(f"## {h}\n\n正文。\n" for h in (h2s or ["主张甲", "主张乙", "主张丙"]))
    return (
        "---\n"
        "tags:\n"
        f"{tag_lines}\n"
        f"状态: {status}\n"
        "---\n"
        f"# {title}\n\n"
        f"{h2_lines}\n"
        "## 开放问题\n\n"
        "- 一条开放问题。\n\n"
        f"{notes}\n"
    )


def make_queue_item(
    source_path: str,
    item_id: str,
    *,
    kind: str = "input",
    source_kind: str = "study",
    source_root: str = "vault",
    status: str = "active",
    priority=5,
    next_review: str = "2026-12-23T04:00:00.000Z",
    interval: int = 1,
    created_at: str = "2026-12-01T00:00:00.000Z",
    last_reviewed_at=None,
    defer_count: int = 0,
    done_reason=None,
    graduated: bool = False,
    block_id=None,
    guide_point_kind=None,
    title=None,
    topic_id=None,
    tags=None,
) -> dict:
    stem = Path(source_path).stem
    return {
        "id": item_id,
        "kind": kind,
        "sourceKind": source_kind,
        "sourceRoot": source_root,
        "repoName": None,
        "sourcePath": source_path,
        "blockId": block_id,
        "sectionAnchor": None,
        "topicId": topic_id if topic_id is not None else (stem if source_kind == "study" else None),
        "title": title or stem,
        "guidePointKind": guide_point_kind,
        "status": status,
        "priority": priority,
        "nextReviewAt": next_review,
        "intervalDays": interval,
        "lastReviewedAt": last_reviewed_at,
        "deferCount": defer_count,
        "rescheduleReason": None,
        "doneReason": done_reason,
        "graduated": graduated,
        "outputStage": None,
        "logAnchors": [],
        "tags": list(tags or []),
        "createdAt": created_at,
        "updatedAt": created_at,
    }


def make_guide_item(
    source_path: str,
    item_id: str,
    block_id: str,
    *,
    title: str = "测试阅读点",
    kind: str = "base",
    status: str = "active",
    priority=5,
    next_review: str = "2026-12-20T04:00:00.000Z",
) -> dict:
    return make_queue_item(
        source_path,
        item_id,
        kind="input",
        source_kind="guide",
        status=status,
        priority=priority,
        next_review=next_review,
        block_id=block_id,
        guide_point_kind=kind,
        title=title,
        topic_id=None,
    )


class SocraticIrTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.vault = self.root / "vault"
        self.state_dir = self.root / "orca-state"
        self.fake_bin = self.root / "fake_orca_ir_queue.py"
        (self.vault / "05_Study").mkdir(parents=True)
        self.state_dir.mkdir(parents=True)
        self.fake_bin.write_text(FAKE_ORCA_CLI_SOURCE, encoding="utf-8")
        self.fake_bin.chmod(self.fake_bin.stat().st_mode | stat.S_IXUSR)

        env_patch = mock.patch.dict(
            os.environ,
            {
                "ORCA_IR_QUEUE_BIN": str(self.fake_bin),
                "ORCA_IR_QUEUE_STATE_DIR": str(self.state_dir),
            },
            clear=False,
        )
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def write_topic(self, topic_id: str, content: str) -> Path:
        path = self.vault / "05_Study" / f"{topic_id}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def write_or_topic(self) -> Path:
        return self.write_topic("S26Q4_026", OR_TOPIC_MD)

    def write_project(self, project_id: str, tags, aliases=None) -> Path:
        tag_lines = "\n".join(f"  - {t}" for t in tags)
        alias_lines = "\n".join(f'  - "{a}"' for a in (aliases or []))
        frontmatter = "---\ntags:\n" + tag_lines + "\n"
        if alias_lines:
            frontmatter += "aliases:\n" + alias_lines + "\n"
        frontmatter += "---\n\n# 描述\n- 名称：(name:: 项目)\n"
        path = self.vault / "04_Project" / f"{project_id}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(frontmatter, encoding="utf-8")
        return path

    @property
    def queue_path(self) -> Path:
        return self.state_dir / "queue.json"

    def write_queue(self, items: list) -> Path:
        doc = {
            "schemaVersion": 1,
            "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
            "items": items,
        }
        self.queue_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        return self.queue_path

    def read_queue(self) -> dict:
        if not self.queue_path.is_file():
            return {"schemaVersion": 1, "items": []}
        return json.loads(self.queue_path.read_text(encoding="utf-8"))

    def read_cli_calls(self) -> list:
        log_path = self.state_dir / "cli-calls.jsonl"
        if not log_path.is_file():
            return []
        return [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def state_path(self, topic_id: str) -> Path:
        return self.state_dir / "socratic-state" / f"{topic_id}.json"

    def write_state(self, topic_id: str, state: dict) -> Path:
        path = self.state_path(topic_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        return path

    def tmp_json(self, data: dict) -> Path:
        path = self.root / f"incoming-{len(list(self.root.glob('incoming-*.json')))}.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def write_incoming(self, levels, **extra) -> Path:
        incoming = {
            "subskills": [
                {"id": f"SS{i}", "level": lv, "independentChecks": 0}
                for i, lv in enumerate(levels, start=1)
            ],
            **extra,
        }
        return self.tmp_json(incoming)

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = si.main(argv)
        return code, out.getvalue(), err.getvalue()

    def run_json(self, argv):
        code, out, err = self.run_main(argv)
        self.assertEqual(code, 0, msg=f"stderr: {err}")
        return json.loads(out)

    def record(self, levels, topic_id="S26Q4_026", *, force_same_day=False, input_extra=None, **extra):
        argv = [
            "record", "--vault", str(self.vault), "--topic", topic_id,
            "--state-file", str(self.write_incoming(levels, **(input_extra or {}))),
        ]
        if force_same_day:
            argv.append("--force-same-day")
        for key, value in extra.items():
            flag = "--" + key.replace("_", "-")
            if value is True:
                argv.append(flag)
            elif value is not False and value is not None:
                argv.extend([flag, str(value)])
        argv.append("--json")
        return self.run_json(argv)


# ---------------------------------------------------------------------------
# New adapter / path / error-handling tests
# ---------------------------------------------------------------------------


class TestOrcaAdapterAndPaths(SocraticIrTestCase):
    def test_resolve_state_dir_precedence(self):
        self.assertEqual(si.resolve_state_dir(None), self.state_dir.resolve())
        override = (self.root / "override-state").resolve()
        self.assertEqual(si.resolve_state_dir(str(override)), override)
        self.assertEqual(si.resolve_socratic_state_dir(override), override / "socratic-state")
        with mock.patch.dict(os.environ, {}, clear=True):
            default_sd = si.resolve_state_dir(None)
            self.assertEqual(default_sd, (Path.home() / ".local" / "state" / "orca-ir-queue").resolve())
            self.assertEqual(
                si.resolve_socratic_state_dir(default_sd),
                (Path.home() / ".local" / "state" / "orca-ir-queue" / "socratic-state").resolve(),
            )

    def test_resolve_orca_ir_queue_cmd_precedence(self):
        # 1. Env executable
        self.assertEqual(si.resolve_orca_ir_queue_cmd(), [str(self.fake_bin)])
        # 1b. Env .js file invokes node
        fake_js = self.root / "cli.js"
        fake_js.write_text("// stub\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": str(fake_js)}, clear=False):
            self.assertEqual(si.resolve_orca_ir_queue_cmd(), ["node", str(fake_js)])
        # 2. ~/.local/bin/orca-ir-queue
        fake_home = self.root / "fakehome"
        local_bin = fake_home / ".local" / "bin" / "orca-ir-queue"
        local_bin.parent.mkdir(parents=True)
        local_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        local_bin.chmod(local_bin.stat().st_mode | stat.S_IXUSR)
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": "", "HOME": str(fake_home)}, clear=False), \
             mock.patch.object(Path, "home", return_value=fake_home), \
             mock.patch.object(shutil, "which", return_value=None):
            self.assertEqual(si.resolve_orca_ir_queue_cmd(), [str(local_bin)])
        # 3. PATH lookup
        local_bin.unlink()
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": "", "HOME": str(fake_home)}, clear=False), \
             mock.patch.object(Path, "home", return_value=fake_home), \
             mock.patch.object(shutil, "which", return_value="/usr/local/bin/orca-ir-queue"):
            self.assertEqual(si.resolve_orca_ir_queue_cmd(), ["/usr/local/bin/orca-ir-queue"])
        # 4. Fallback ~/Developer/orca-ir-queue/dist/cli.js
        dev_cli = fake_home / "Developer" / "orca-ir-queue" / "dist" / "cli.js"
        dev_cli.parent.mkdir(parents=True)
        dev_cli.write_text("// stub\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": "", "HOME": str(fake_home)}, clear=False), \
             mock.patch.object(Path, "home", return_value=fake_home), \
             mock.patch.object(shutil, "which", return_value=None):
            self.assertEqual(si.resolve_orca_ir_queue_cmd(), ["node", str(dev_cli)])
        # 5. Not found raises OrcaIrQueueError
        dev_cli.unlink()
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": "", "HOME": str(fake_home)}, clear=False), \
             mock.patch.object(Path, "home", return_value=fake_home), \
             mock.patch.object(shutil, "which", return_value=None):
            with self.assertRaises(si.OrcaIrQueueError):
                si.resolve_orca_ir_queue_cmd()

    def test_run_orca_cli_handles_timeout_nonzero_bad_json_and_oserror(self):
        with mock.patch.dict(os.environ, {"FAKE_ORCA_SLEEP_SEC": "2"}, clear=False):
            with self.assertRaisesRegex(si.OrcaIrQueueError, "timed out"):
                si.run_orca_cli(["list", "--json"], state_dir=self.state_dir, timeout=0.2)

        with mock.patch.dict(os.environ, {"FAKE_ORCA_FAIL_CMD": "list", "FAKE_ORCA_EXIT_CODE": "2"}, clear=False):
            with self.assertRaisesRegex(si.OrcaIrQueueError, "injected failure"):
                si.run_orca_cli(["list", "--json"], state_dir=self.state_dir, timeout=5)

        with mock.patch.dict(os.environ, {"FAKE_ORCA_BAD_JSON": "1"}, clear=False):
            with self.assertRaisesRegex(si.OrcaIrQueueError, "Invalid JSON"):
                si.run_orca_cli(["list", "--json"], state_dir=self.state_dir, timeout=5)

        with mock.patch.object(subprocess, "run", side_effect=OSError("boom")):
            with self.assertRaisesRegex(si.OrcaIrQueueError, "boom"):
                si.run_orca_cli(["list", "--json"], state_dir=self.state_dir, timeout=5)

    def test_state_dir_cli_flag_overrides_env(self):
        alt_state = self.root / "alt-state"
        alt_state.mkdir(parents=True)
        self.write_or_topic()
        doc = {
            "schemaVersion": 1,
            "updatedAt": "2026-12-23T00:00:00.000Z",
            "items": [make_queue_item("05_Study/S26Q4_026.md", "iq_alt1", priority=7)],
        }
        (alt_state / "queue.json").write_text(json.dumps(doc), encoding="utf-8")
        rep = self.run_json([
            "due", "--vault", str(self.vault), "--state-dir", str(alt_state),
            "--as-of", "2026-12-23", "--json",
        ])
        self.assertEqual([it["topicId"] for it in rep["items"]], ["S26Q4_026"])
        self.assertEqual(rep["sourceDeck"], "orca-ir-queue")

    def test_deprecated_no_reload_and_force_offline_flags_accepted(self):
        self.write_or_topic()
        self.write_queue([make_queue_item("05_Study/S26Q4_026.md", "iq_or", priority=6)])
        rep = self.run_json([
            "init", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--no-reload", "--force-offline", "--json",
        ])
        self.assertEqual(rep["action"], "created")

    def test_socratic_state_write_rejects_path_traversal(self):
        with self.assertRaises(ValueError):
            si.socratic_state_path(self.state_dir, "../../escape")

    def test_semantic_separation_update_never_increments_defer_count(self):
        self.write_or_topic()
        self.write_queue([make_queue_item("05_Study/S26Q4_026.md", "iq_sem", priority=8, defer_count=0)])
        self.run_json(["triage", "--vault", str(self.vault), "--topic", "S26Q4_026", "--json"])
        self.record([1, 0], today="2026-12-24")
        self.record([2, 1], today="2026-12-25")
        self.run_json(["set-priority", "--vault", str(self.vault), "--topic", "S26Q4_026", "--priority", "9", "--json"])
        item = self.read_queue()["items"][0]
        self.assertEqual(item["deferCount"], 0)
        self.assertEqual(item["priority"], 9)
        self.assertEqual(item["status"], "active")
        reschedule_ops_before = [
            op for call in self.read_cli_calls() for op in (call.get("ops") or []) if op.get("op") == "reschedule"
        ]
        self.assertEqual(reschedule_ops_before, [])

        # Explicit skip calls reschedule -> increments deferCount and preserves priority & status
        self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--skipped", "--today", "2026-12-26", "--json",
        ])
        reschedule_ops_after = [
            op for call in self.read_cli_calls() for op in (call.get("ops") or []) if op.get("op") == "reschedule"
        ]
        self.assertEqual(len(reschedule_ops_after), 1)
        self.assertEqual(reschedule_ops_after[0]["date"], "2026-12-28")
        self.assertEqual(reschedule_ops_after[0]["id"], "iq_sem")
        item_after_skip = self.read_queue()["items"][0]
        self.assertEqual(item_after_skip["deferCount"], 1)
        self.assertEqual(item_after_skip["priority"], 9)
        self.assertEqual(item_after_skip["status"], "active")
        self.assertEqual(item_after_skip["nextReviewAt"], "2026-12-28")

    def test_export_priorities_recognizes_done_graduated_and_nonnull_priority_score(self):
        self.write_topic("G_DONE", topic_content("G_DONE", "已毕业课题"))
        self.write_topic("G_SUSP", topic_content("G_SUSP", "休眠课题"))
        self.write_queue([
            make_queue_item(
                "05_Study/G_DONE.md", "iq_gdone",
                status="done", done_reason="graduated", graduated=True,
                priority=None, next_review="2026-12-20T00:00:00.000Z",
            ),
            make_queue_item(
                "05_Study/G_SUSP.md", "iq_gsusp",
                status="suspended", done_reason=None, graduated=False,
                priority=6, next_review="2026-12-20T00:00:00.000Z",
            ),
        ])
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertEqual(rep["sourceDeck"], "orca-ir-queue")
        active_ids = [t["topicId"] for t in rep["activeTopics"]]
        self.assertIn("G_DONE", active_ids)
        self.assertIn("G_SUSP", rep["dormantTopicIds"])
        g_done = next(t for t in rep["activeTopics"] if t["topicId"] == "G_DONE")
        self.assertTrue(g_done["graduated"])
        self.assertIsNotNone(g_done["priorityScore"])
        self.assertEqual(g_done["priorityScore"], g_done["businessPriority"])
        self.assertEqual(g_done["businessPriority"], 5)

    def test_sync_batch_failure_leaves_socratic_state_untouched(self):
        self.write_or_topic()
        self.write_queue([make_queue_item("05_Study/S26Q4_026.md", "iq_fail", priority=6)])
        inc = self.write_incoming([1, 0])
        with mock.patch.dict(os.environ, {"FAKE_ORCA_FAIL_CMD": "sync-batch", "FAKE_ORCA_EXIT_CODE": "2"}, clear=False):
            code, _, err = self.run_main([
                "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
                "--state-file", str(inc), "--triaged", "--today", "2026-12-26", "--json",
            ])
        self.assertEqual(code, 1)
        self.assertIn("injected failure", err)
        self.assertFalse(self.state_path("S26Q4_026").exists())


# ---------------------------------------------------------------------------
# Parsing & Business Priority
# ---------------------------------------------------------------------------


class TestParsing(SocraticIrTestCase):
    def test_h2_parsing_ignores_open_questions_and_code_fences(self):
        claims = si.parse_h2_claims(OR_TOPIC_MD)
        self.assertEqual(len(claims), 2)
        self.assertTrue(claims[0].startswith("运筹模型"))
        self.assertTrue(claims[1].startswith("模型最优"))
        self.assertFalse(any("假标题" in c for c in claims))

    def test_frontmatter_and_h1(self):
        fm = si.parse_frontmatter(OR_TOPIC_MD)
        self.assertEqual(fm["状态"], "生长中")
        self.assertEqual(fm["tags"], ["Area/生产系统与仿真"])
        self.assertEqual(len(fm["mn_roots"]), 2)
        self.assertEqual(si.parse_h1_title(OR_TOPIC_MD), "运筹学")

    def test_date_key_helpers(self):
        iso = si.date_key_to_iso("2026-12-23")
        self.assertRegex(iso, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.000Z$")
        self.assertEqual(iso, oracle_local_day_start_utc_iso("2026-12-23"))
        parsed_local = datetime.fromisoformat(iso[:-1] + "+00:00").astimezone()
        self.assertEqual(parsed_local.strftime("%Y-%m-%d %H:%M:%S"), "2026-12-23 00:00:00")
        self.assertEqual(si.date_key_add_days("2026-12-31", 2), "2027-01-02")
        self.assertEqual(si.iso_to_local_date_key("2026-12-26"), "2026-12-26")
        utc_ts = "2026-12-25T23:30:00.000Z"
        self.assertEqual(si.iso_to_local_date_key(utc_ts), oracle_local_date_key(utc_ts))
        with self.assertRaises(ValueError):
            si.parse_date_key("not-a-date")
        self.assertEqual(si.iso_year("2099-01-01T00:00:00.000Z"), 2099)
        self.assertEqual(si.iso_year(None), 0)

    def test_parse_h2_sections_maps_footnotes(self):
        sections = si.parse_h2_sections_with_notes(OR_TOPIC_MD)
        self.assertEqual([s["id"] for s in sections], ["SS1", "SS2"])
        self.assertEqual(
            sections[0]["noteIds"],
            ["F0000000-0000-4000-8000-000000000003"],
        )
        self.assertEqual(sections[1]["noteIds"], [])
        all_ids = [u for s in sections for u in s["noteIds"]]
        self.assertNotIn("22222222-3333-4444-5555-666666666666", all_ids)

    def test_parse_h2_sections_continuation_lines(self):
        sections = si.parse_h2_sections_with_notes(CONTINUATION_MD)
        self.assertEqual(len(sections), 1)
        self.assertEqual(
            sections[0]["noteIds"],
            [
                "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE",
                "BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF",
            ],
        )


class TestBusinessPriority(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_project("P99_Demo", tags=["doing", "Area/设施规划"], aliases=["#Project/示例项目甲"])
        self.write_project("P99_Hold", tags=["hold", "Area/工作研究"], aliases=["#Project/示例项目乙"])

    def test_derive_active_project_label_hit(self):
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["Project/示例项目甲"]}), 8)

    def test_derive_own_doing_tag(self):
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["doing", "Area/设施规划"]}), 8)

    def test_derive_area_only(self):
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["Area/生产系统与仿真"]}), 5)

    def test_derive_hold_project_is_not_active(self):
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["Project/示例项目乙"]}), 3)

    def test_derive_default(self):
        self.assertEqual(si.derive_business_priority(self.vault, {}), 3)
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["Something"]}), 3)


# ---------------------------------------------------------------------------
# Due / Status / Init
# ---------------------------------------------------------------------------


class TestDue(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        for tid, title in [
            ("S26Q1_001", "课题一"),
            ("S26Q1_002", "课题二"),
            ("S26Q1_003", "课题三"),
            ("S26Q1_004", "课题四"),
            ("S26Q1_005", "课题五"),
        ]:
            self.write_topic(tid, topic_content(tid, title))
        self.write_topic("S26Q1_006", topic_content("S26Q1_006", "课题六", status="雏形"))
        self.write_queue([
            make_queue_item("05_Study/S26Q1_001.md", "c1", priority=9, next_review="2026-12-23T04:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_002.md", "c2", priority=10, next_review="2026-12-24T12:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_003.md", "c3", priority=9, status="suspended", next_review="2099-12-31T16:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_004.md", "c4", status="done", done_reason="completed", next_review="2026-12-20T04:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_005.md", "c5a", priority=8, next_review="2026-12-23T05:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_005.md", "c5b", priority=8, next_review="2026-12-23T06:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_006.md", "c6", priority=6, next_review="2026-12-23T03:00:00.000Z"),
        ])

    def test_due_sorting_exclusions_and_duplicates(self):
        rep = self.run_json(["due", "--vault", str(self.vault), "--json", "--as-of", "2026-12-23"])
        topics = [it["topicId"] for it in rep["items"]]
        self.assertEqual(topics, ["S26Q1_001", "S26Q1_005", "S26Q1_005", "S26Q1_002"])
        self.assertTrue(rep["items"][0]["isDue"])
        self.assertFalse(rep["items"][-1]["isDue"])
        self.assertEqual([it["frontmatterStatus"] for it in rep["items"]], ["生长中"] * 4)
        self.assertEqual(rep["items"][1]["h1"], "课题五")
        dup_paths = [d["path"] for d in rep["duplicates"]]
        self.assertIn("05_Study/S26Q1_005.md", dup_paths)
        flagged = [it for it in rep["items"] if it["topicId"] == "S26Q1_005"]
        self.assertTrue(all(it["duplicate"] for it in flagged))
        self.assertIsNone(rep["items"][0]["socraticState"]["overallLevel"])
        self.assertFalse(rep["items"][0]["socraticState"]["initialized"])

    def test_due_excludes_stub_topics(self):
        rep = self.run_json(["due", "--vault", str(self.vault), "--json", "--as-of", "2026-12-23"])
        self.assertNotIn("S26Q1_006", [it["topicId"] for it in rep["items"]])
        rep_all = self.run_json([
            "due", "--vault", str(self.vault), "--json", "--as-of", "2026-12-23", "--include-dormant",
        ])
        self.assertNotIn("S26Q1_006", [it["topicId"] for it in rep_all["items"]])

    def test_due_include_dormant(self):
        rep = self.run_json([
            "due", "--vault", str(self.vault), "--json", "--as-of", "2026-12-23", "--include-dormant",
        ])
        topics = {it["topicId"] for it in rep["items"]}
        self.assertIn("S26Q1_003", topics)
        self.assertIn("S26Q1_004", topics)
        dormant = [it for it in rep["items"] if it["topicId"] == "S26Q1_003"]
        self.assertTrue(all(not it["isDue"] for it in dormant))

    def test_due_limit(self):
        rep = self.run_json(["due", "--vault", str(self.vault), "--json", "--as-of", "2026-12-23", "--limit", "2"])
        self.assertEqual(len(rep["items"]), 2)
        self.assertEqual(rep["items"][0]["topicId"], "S26Q1_001")

    def test_due_reads_socratic_state(self):
        state = si.bootstrap_state("S26Q1_001", "05_Study/S26Q1_001.md", "课题一", ["甲", "乙"])
        state["overallLevel"] = 2
        state["stage"] = "S2"
        self.write_state("S26Q1_001", state)
        rep = self.run_json(["due", "--vault", str(self.vault), "--json", "--as-of", "2026-12-23"])
        first = rep["items"][0]
        self.assertTrue(first["socraticState"]["initialized"])
        self.assertEqual(first["socraticState"]["overallLevel"], 2)
        self.assertEqual(first["socraticState"]["stage"], "S2")


class TestStatusAndInit(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.write_queue([
            make_queue_item("05_Study/S26Q4_026.md", "iq-or", priority=9, next_review="2026-12-23T12:00:00.000Z")
        ])

    def test_status_before_init(self):
        rep = self.run_json(["status", "--vault", str(self.vault), "--topic", "S26Q4_026", "--json"])
        self.assertEqual(rep["h1"], "运筹学")
        self.assertEqual(rep["frontmatter"]["状态"], "生长中")
        self.assertEqual(len(rep["h2Claims"]), 2)
        self.assertEqual(rep["h2Claims"][0]["id"], "SS1")
        self.assertEqual(rep["h2Claims"][0]["noteIds"], ["F0000000-0000-4000-8000-000000000003"])
        self.assertEqual(rep["h2Claims"][1]["noteIds"], [])
        self.assertTrue(rep["queue"]["present"])
        self.assertEqual(rep["queue"]["status"], "active")
        self.assertEqual(rep["queue"]["priority"], 9)
        self.assertFalse(rep["state"]["initialized"])
        preview = rep["state"]["synthesizedPreview"]
        self.assertEqual(preview["overallLevel"], 0)
        self.assertFalse(preview["graduated"])
        self.assertEqual(len(preview["subskills"]), 2)

    def test_status_selector_variants(self):
        for selector in ("S26Q4_026.md", "05_Study/S26Q4_026.md", str(self.vault / "05_Study/S26Q4_026.md")):
            rep = self.run_json(["status", "--vault", str(self.vault), "--topic", selector, "--json"])
            self.assertEqual(rep["topicId"], "S26Q4_026", msg=f"selector {selector}")

    def test_init_dry_run_writes_nothing(self):
        rep = self.run_json(["init", "--vault", str(self.vault), "--topic", "S26Q4_026", "--dry-run", "--json"])
        self.assertTrue(rep["commit"]["dryRun"])
        self.assertFalse(self.state_path("S26Q4_026").exists())

    def test_init_creates_state_and_refuses_overwrite(self):
        rep = self.run_json(["init", "--vault", str(self.vault), "--topic", "S26Q4_026", "--json"])
        self.assertEqual(rep["action"], "created")
        self.assertEqual(rep["subskillCount"], 2)
        self.assertFalse(rep["triaged"])
        self.assertEqual(rep["subStage"], "S2a")
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(state["schemaVersion"], 3)
        self.assertEqual(state["stage"], "S2")
        self.assertEqual(state["subStage"], "S2a")
        self.assertFalse(state["triaged"])
        self.assertEqual(state["overallLevel"], 0)
        self.assertFalse(state["graduated"])
        self.assertIsNone(state["graduatedAt"])
        self.assertEqual(state["subskills"][0]["id"], "SS1")
        self.assertFalse(state["subskills"][0]["deferred"])
        self.assertIsNone(state["subskills"][0]["readAt"])
        self.assertIsNone(state["subskills"][0]["lastCheckedDate"])
        self.assertIsNone(state["subskills"][0]["passedAt"])
        code, _, err = self.run_main(["init", "--vault", str(self.vault), "--topic", "S26Q4_026"])
        self.assertEqual(code, 1)
        self.assertIn("already initialized", err)
        rep2 = self.run_json([
            "init", "--vault", str(self.vault), "--topic", "S26Q4_026", "--force", "--triaged", "--json",
        ])
        self.assertEqual(rep2["action"], "overwritten")
        self.assertTrue(rep2["triaged"])
        self.assertEqual(rep2["subStage"], "S2b")

    def test_init_sync_queue_applies_l0_schedule_and_preserves_priority(self):
        rep = self.run_json(["init", "--vault", str(self.vault), "--topic", "S26Q4_026", "--sync-weave", "--json"])
        item = self.read_queue()["items"][0]
        self.assertEqual(item["intervalDays"], 1)
        self.assertEqual(item["priority"], 9)
        self.assertEqual(item["deferCount"], 0)
        self.assertEqual(item["title"], "[新 · 待分拣] S26Q4_026 运筹学")
        expected_next = oracle_local_day_start_utc_iso(oracle_date_add_days(oracle_today_date_key(), 1))
        self.assertEqual(item["nextReviewAt"], expected_next)
        self.assertIsNone(item["lastReviewedAt"])
        self.assertTrue(rep["syncWeave"])

    def test_init_sync_queue_derives_priority_when_absent(self):
        self.write_queue([make_queue_item("05_Study/S26Q4_026.md", "iq-or", priority=None)])
        rep = self.run_json(["init", "--vault", str(self.vault), "--topic", "S26Q4_026", "--sync-weave", "--json"])
        item = self.read_queue()["items"][0]
        self.assertEqual(item["priority"], 5)
        self.assertEqual(rep["pointUpdate"]["priorityScore"], 5)


# ---------------------------------------------------------------------------
# Record
# ---------------------------------------------------------------------------


class TestRecord(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.write_queue([
            make_queue_item("05_Study/S26Q4_026.md", "iq-or", status="active", priority=8, next_review="2026-12-20T04:00:00.000Z")
        ])

    def test_record_s2_ladder_never_overwrites_priority(self):
        expected = {
            0: (1, "[S2 · 读0/2 · 通0/2]"),
            1: (1, "[S2 · 读2/2 · 通0/2]"),
            2: (1, "[S2 · 读2/2 · 通0/2]"),
            3: (2, "[S2 · 读2/2 · 通0/2]"),
        }
        for level, (interval, prefix) in expected.items():
            rep = self.record([level, level], triaged=True, today="2026-12-26")
            self.assertEqual(rep["overallLevel"], level)
            self.assertEqual(rep["stage"], "S2")
            self.assertEqual(rep["subStage"], "S2b")
            self.assertEqual(rep["intervalDays"], interval)
            self.assertEqual(rep["priorityScore"], 8, msg=f"level {level} must not overwrite P8")
            item = self.read_queue()["items"][0]
            self.assertEqual(item["priority"], 8)
            self.assertEqual(item["deferCount"], 0)
            self.assertEqual(item["intervalDays"], interval)
            self.assertEqual(item["title"], f"{prefix} S26Q4_026 运筹学")
            expected_next = oracle_local_day_start_utc_iso(oracle_date_add_days("2026-12-26", interval))
            self.assertEqual(item["nextReviewAt"], expected_next)
            state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
            self.assertEqual(state["schemaVersion"], 3)
            self.assertFalse(state["graduated"])
            self.assertIsNone(state["subskills"][0]["passedAt"])

    def test_record_mixed_levels_use_focus_ladder(self):
        rep = self.record([4, 2], triaged=True, force_same_day=True, today="2026-12-26")
        self.assertEqual(rep["stage"], "S2")
        self.assertEqual(rep["subStage"], "S2b")
        self.assertEqual(rep["intervalDays"], 2)
        self.assertEqual(rep["passedCount"], 1)
        self.assertEqual(rep["readCount"], 2)
        item = self.read_queue()["items"][0]
        self.assertEqual(item["title"], "[S2 · 读2/2 · 通1/2] S26Q4_026 运筹学")
        self.assertEqual(item["priority"], 8)
        self.assertEqual(item["deferCount"], 0)
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertIsNotNone(state["subskills"][0]["passedAt"])
        self.assertIsNone(state["subskills"][1]["passedAt"])

    def test_record_all_l4_enters_s3(self):
        rep = self.record([4, 4], force_same_day=True)
        self.assertEqual(rep["stage"], "S3")
        self.assertEqual(rep["subStage"], "S3")
        self.assertEqual(rep["intervalDays"], 7)
        self.assertEqual(rep["passedCount"], 2)
        item = self.read_queue()["items"][0]
        self.assertEqual(item["title"], "[L4/5 · S3 待压测] S26Q4_026 运筹学")
        self.assertEqual(item["priority"], 8)
        self.assertEqual(item["deferCount"], 0)
        expected_next = oracle_local_day_start_utc_iso(oracle_date_add_days(oracle_today_date_key(), 7))
        self.assertEqual(item["nextReviewAt"], expected_next)
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertTrue(all(s["passedAt"] is not None for s in state["subskills"]))

    def test_record_all_l5_without_graduation_stays_s3(self):
        rep = self.record([5, 5], force_same_day=True)
        self.assertEqual(rep["stage"], "S3")
        self.assertEqual(rep["intervalDays"], 7)
        self.assertFalse(rep["dormant"])
        self.assertEqual(self.read_queue()["items"][0]["title"], "[L4/5 · S3 待压测] S26Q4_026 运筹学")

    def test_record_passed_at_cleared_when_dropping_below_l4(self):
        self.record([4, 4], force_same_day=True)
        self.record([3, 4], force_same_day=True)
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertIsNone(state["subskills"][0]["passedAt"])
        self.assertIsNotNone(state["subskills"][1]["passedAt"])

    def test_record_explicit_priority_updates(self):
        rep = self.record([2, 2], priority=10, force_same_day=True)
        self.assertEqual(rep["priorityScore"], 10)
        self.assertEqual(self.read_queue()["items"][0]["priority"], 10)

    def test_record_explicit_overrides(self):
        rep = self.record([2, 2], interval_days=5, schedule_date="2026-12-31", force_same_day=True)
        self.assertEqual(rep["intervalDays"], 5)
        self.assertEqual(rep["nextReviewAt"], oracle_local_day_start_utc_iso("2026-12-31"))
        item = self.read_queue()["items"][0]
        self.assertEqual(item["intervalDays"], 5)
        self.assertEqual(item["nextReviewAt"], oracle_local_day_start_utc_iso("2026-12-31"))

    def test_record_title_prefix_idempotent(self):
        incoming = self.write_incoming([1, 1])
        for _ in range(2):
            self.run_json([
                "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
                "--state-file", str(incoming), "--triaged", "--json",
            ])
        title = self.read_queue()["items"][0]["title"]
        self.assertEqual(title.count("[S2 · 读2/2 · 通0/2]"), 1)
        self.assertTrue(title.startswith("[S2 · 读2/2 · 通0/2] S26Q4_026 运筹学"))

    def test_record_dry_run_writes_nothing(self):
        q_before = self.queue_path.read_text(encoding="utf-8")
        incoming = self.write_incoming([1, 1], nextFocus=["SS1"], historyEntry={"kind": "probe"})
        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(incoming), "--dry-run", "--json",
        ])
        self.assertTrue(rep["commit"]["dryRun"])
        self.assertTrue(rep["pointUpdate"]["changes"])
        self.assertEqual(self.queue_path.read_text(encoding="utf-8"), q_before)
        self.assertFalse(self.state_path("S26Q4_026").exists())
        batch_calls = [c for c in self.read_cli_calls() if c["argv"][0] == "sync-batch"]
        self.assertEqual(len(batch_calls), 1)
        self.assertIn("--dry-run", batch_calls[0]["argv"])

    def test_record_partial_update_merge(self):
        first = self.write_incoming([0, 0], nextFocus=["SS2"])
        self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(first), "--json",
        ])
        second = self.tmp_json({
            "subskills": [{"id": "SS2", "level": 3, "independentChecks": 1}],
            "historyEntry": {"kind": "closed-book"},
            "mnFlashcardQueue": [{"id": "fc1", "prompt": "可行解？"}],
            "nextFocus": ["SS2"],
        })
        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(second), "--force-same-day", "--json",
        ])
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual({s["id"]: s["level"] for s in state["subskills"]}, {"SS1": 0, "SS2": 3})
        self.assertEqual(state["overallLevel"], 0)
        self.assertEqual(state["nextFocus"], ["SS2"])
        self.assertEqual(len(state["history"]), 1)
        self.assertEqual(len(state["mnFlashcardQueue"]), 1)
        self.assertIn("subskillLevels", rep["stateDiff"])

    def test_record_rejects_invalid_level(self):
        incoming = self.write_incoming([6, 0])
        code, _, err = self.run_main([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(incoming),
        ])
        self.assertEqual(code, 1)
        self.assertIn("0..5", err)

    def test_record_fails_on_duplicates_and_pick_first(self):
        self.write_queue([
            make_queue_item("05_Study/S26Q4_026.md", "iq-a", next_review="2026-12-23T01:00:00.000Z"),
            make_queue_item("05_Study/S26Q4_026.md", "iq-b", next_review="2026-12-23T02:00:00.000Z"),
        ])
        incoming = self.write_incoming([1, 1])
        code, _, err = self.run_main([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(incoming),
        ])
        self.assertEqual(code, 1)
        self.assertIn("dedupe", err)
        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(incoming), "--pick-first", "--json",
        ])
        self.assertEqual(rep["pointUpdate"]["pointId"], "iq-a")

    def test_record_fails_when_no_item(self):
        self.write_queue([])
        incoming = self.write_incoming([0, 0])
        code, _, err = self.run_main([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(incoming),
        ])
        self.assertEqual(code, 1)
        self.assertIn("No queue item", err)

    def test_record_graduated_reexam_direct_regraduate(self):
        self.record([4, 4], force_same_day=True)
        self.run_json(["graduate", "--vault", str(self.vault), "--topic", "S26Q4_026", "--json"])
        before = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        rep = self.record([4, 4])
        self.assertEqual(rep["stage"], "S4")
        self.assertEqual(rep["subStage"], "S4")
        self.assertTrue(rep["graduated"])
        self.assertTrue(rep["dormant"])
        item = self.read_queue()["items"][0]
        self.assertEqual(item["status"], "done")
        self.assertEqual(item["doneReason"], "graduated")
        self.assertTrue(item["graduated"])
        self.assertNotIn("2099", str(item["nextReviewAt"]))
        self.assertEqual(item["title"], "[L5/5 · 常青已毕业] S26Q4_026 运筹学")
        self.assertEqual(item["priority"], 8)
        after = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(after["graduatedAt"], before["graduatedAt"])

    def test_record_require_s3_keeps_s3_for_graduated(self):
        self.record([4, 4], force_same_day=True)
        self.run_json(["graduate", "--vault", str(self.vault), "--topic", "S26Q4_026", "--json"])
        rep = self.record([4, 4], require_s3=True)
        self.assertEqual(rep["stage"], "S3")
        self.assertFalse(rep["dormant"])
        self.assertTrue(rep["graduated"])
        item = self.read_queue()["items"][0]
        self.assertEqual(item["status"], "active")
        expected_next = oracle_local_day_start_utc_iso(oracle_date_add_days(oracle_today_date_key(), 7))
        self.assertEqual(item["nextReviewAt"], expected_next)
        self.assertEqual(item["title"], "[L4/5 · S3 待压测] S26Q4_026 运筹学")

    def test_record_fm_evergreen_treated_as_graduated(self):
        self.write_topic("S26Q4_026", OR_TOPIC_MD.replace("状态: 生长中", "状态: 常青"))
        rep = self.record([4, 4], force_same_day=True)
        self.assertEqual(rep["stage"], "S4")
        self.assertTrue(rep["graduated"])
        self.assertTrue(rep["dormant"])
        item = self.read_queue()["items"][0]
        self.assertEqual(item["status"], "done")
        self.assertEqual(item["doneReason"], "graduated")
        self.assertTrue(item["graduated"])
        self.assertEqual(item["title"], "[L5/5 · 常青已毕业] S26Q4_026 运筹学")
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertIsNotNone(state["graduatedAt"])


# ---------------------------------------------------------------------------
# Graduate & Sync-H2
# ---------------------------------------------------------------------------


class TestGraduate(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.write_queue([
            make_queue_item("05_Study/S26Q4_026.md", "iq-or", priority=5, next_review="2026-12-25T04:00:00.000Z")
        ])
        self.record([4, 4], force_same_day=True)

    def test_graduate_marks_done_graduated_without_2099(self):
        rep = self.run_json(["graduate", "--vault", str(self.vault), "--topic", "S26Q4_026", "--json"])
        self.assertEqual(rep["stage"], "S4")
        self.assertTrue(rep["graduated"])
        self.assertRegex(rep["graduatedAt"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
        item = self.read_queue()["items"][0]
        self.assertEqual(item["status"], "done")
        self.assertEqual(item["doneReason"], "graduated")
        self.assertTrue(item["graduated"])
        self.assertNotIn("2099", str(item["nextReviewAt"]))
        self.assertEqual(item["intervalDays"], 0)
        self.assertEqual(item["priority"], 5)
        self.assertEqual(item["deferCount"], 0)
        self.assertEqual(item["title"], "[L5/5 · 常青已毕业] S26Q4_026 运筹学")
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(state["stage"], "S4")
        self.assertEqual(state["subStage"], "S4")
        self.assertTrue(state["graduated"])
        self.assertEqual(state["subskills"][0]["level"], 4)
        self.assertIsNotNone(state["subskills"][0]["passedAt"])
        grad_ops = [c["ops"] for c in self.read_cli_calls() if c["argv"][0] == "sync-batch"][-1]
        self.assertEqual([op["op"] for op in grad_ops], ["update", "done"])
        self.assertEqual(grad_ops[1]["reason"], "graduated")

    def test_graduate_requires_all_h2_ge_4(self):
        self.record([3, 4])
        code, _, err = self.run_main(["graduate", "--vault", str(self.vault), "--topic", "S26Q4_026"])
        self.assertEqual(code, 1)
        self.assertIn("L3", err)

    def test_graduate_dry_run_writes_nothing(self):
        q_before = self.read_queue()["items"][0]["status"]
        rep = self.run_json(["graduate", "--vault", str(self.vault), "--topic", "S26Q4_026", "--dry-run", "--json"])
        self.assertTrue(rep["commit"]["dryRun"])
        self.assertEqual(self.read_queue()["items"][0]["status"], q_before)
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(state["stage"], "S3")


def topic_with_extra_h2(extra_h2s):
    lines = OR_TOPIC_MD.splitlines()
    insert_at = lines.index("## 开放问题")
    extra = []
    for h in extra_h2s:
        extra.extend([f"## {h}", "", "新增正文。", ""])
    return "\n".join(lines[:insert_at] + extra + lines[insert_at:]) + "\n"


class TestSyncH2(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.write_queue([
            make_queue_item("05_Study/S26Q4_026.md", "iq-or", priority=5, next_review="2026-12-25T04:00:00.000Z")
        ])
        self.record([4, 4], triaged=True, force_same_day=True)
        self.run_json(["graduate", "--vault", str(self.vault), "--topic", "S26Q4_026", "--json"])

    def test_sync_h2_appends_new_h2_and_reactivates_via_upsert(self):
        self.write_topic("S26Q4_026", topic_with_extra_h2(["主张丙"]))
        before = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        rep = self.run_json(["sync-h2", "--vault", str(self.vault), "--topic", "S26Q4_026", "--json"])
        self.assertTrue(rep["changed"])
        self.assertEqual(rep["addedCount"], 1)
        self.assertEqual(rep["subskillCount"], 3)
        self.assertEqual(rep["stage"], "S2")
        self.assertTrue(rep["reactivatedWeave"])
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual([s["id"] for s in state["subskills"]], ["SS1", "SS2", "SS3"])
        self.assertEqual(state["subskills"][2]["level"], 0)
        self.assertEqual(state["subskills"][2]["h2"], "主张丙")
        self.assertEqual(state["subskills"][0]["level"], before["subskills"][0]["level"])
        self.assertEqual(state["subskills"][0]["passedAt"], before["subskills"][0]["passedAt"])
        self.assertEqual(state["subskills"][1]["level"], before["subskills"][1]["level"])
        self.assertTrue(state["graduated"])
        item = self.read_queue()["items"][0]
        self.assertEqual(item["status"], "active")
        self.assertIsNone(item["doneReason"])
        expected_next = oracle_local_day_start_utc_iso(oracle_date_add_days(oracle_today_date_key(), 1))
        self.assertEqual(item["nextReviewAt"], expected_next)
        self.assertEqual(item["intervalDays"], 1)
        self.assertEqual(item["title"], "[S2 · 读2/3 · 通2/3] S26Q4_026 运筹学")
        self.assertEqual(item["priority"], 5)
        self.assertEqual(item["deferCount"], 0)
        sync_ops = [c["ops"] for c in self.read_cli_calls() if c["argv"][0] == "sync-batch"][-1]
        self.assertEqual([op["op"] for op in sync_ops], ["upsert"])
        self.assertEqual(sync_ops[0]["input"]["status"], "active")
        self.assertIsNone(sync_ops[0]["input"]["doneReason"])
        self.assertNotIn("priority", sync_ops[0]["input"])

    def test_sync_h2_reexam_then_direct_regraduate(self):
        self.write_topic("S26Q4_026", topic_with_extra_h2(["主张丙"]))
        self.run_json(["sync-h2", "--vault", str(self.vault), "--topic", "S26Q4_026", "--json"])
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        graduated_before = state["graduatedAt"]
        rep = self.record([4, 4, 4], force_same_day=True)
        self.assertEqual(rep["stage"], "S4")
        self.assertTrue(rep["dormant"])
        item = self.read_queue()["items"][0]
        self.assertEqual(item["status"], "done")
        self.assertEqual(item["doneReason"], "graduated")
        self.assertTrue(item["graduated"])
        self.assertEqual(item["title"], "[L5/5 · 常青已毕业] S26Q4_026 运筹学")
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(state["graduatedAt"], graduated_before)

    def test_sync_h2_noop_when_no_new_h2(self):
        q_before = self.read_queue()["items"][0]
        rep = self.run_json(["sync-h2", "--vault", str(self.vault), "--topic", "S26Q4_026", "--json"])
        self.assertFalse(rep["changed"])
        self.assertEqual(rep["addedCount"], 0)
        self.assertEqual(self.read_queue()["items"][0], q_before)

    def test_sync_h2_non_graduated_only_appends_state(self):
        self.write_topic("S26Q1_020", topic_content("S26Q1_020", "课题二十"))
        self.write_queue([make_queue_item("05_Study/S26Q1_020.md", "iq-t20")])
        self.record([2, 2], topic_id="S26Q1_020", force_same_day=True)
        self.write_topic("S26Q1_020", topic_content("S26Q1_020", "课题二十", h2s=["主张甲", "主张乙", "主张丙"]))
        q_before = self.read_queue()["items"][0]["updatedAt"]
        rep = self.run_json(["sync-h2", "--vault", str(self.vault), "--topic", "S26Q1_020", "--json"])
        self.assertEqual(rep["addedCount"], 1)
        self.assertFalse(rep["reactivatedWeave"])
        state = json.loads(self.state_path("S26Q1_020").read_text(encoding="utf-8"))
        self.assertEqual(len(state["subskills"]), 3)
        self.assertEqual(state["subskills"][2]["level"], 0)
        self.assertEqual(self.read_queue()["items"][0]["updatedAt"], q_before)


# ---------------------------------------------------------------------------
# Prune-stubs / Set-priority / Dedupe
# ---------------------------------------------------------------------------


class TestPruneStubs(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_topic("S26Q1_005", topic_content("S26Q1_005", "课题五", status="雏形"))
        self.write_topic("S26Q4_003", topic_content("S26Q4_003", "课题三", status="雏形"))
        self.write_topic("S26Q4_026", topic_content("S26Q4_026", "课题廿六"))
        self.write_queue([
            make_queue_item("05_Study/S26Q1_005.md", "p-stub-a", next_review="2026-12-23T01:00:00.000Z"),
            make_queue_item("05_Study/S26Q4_003.md", "p-stub-b", next_review="2099-01-01T00:00:00.000Z"),
            make_queue_item("05_Study/S26Q4_026.md", "p-keep", priority=5, next_review="2026-12-23T02:00:00.000Z"),
        ])

    def test_prune_stubs_dry_run_then_apply(self):
        before = self.queue_path.read_text(encoding="utf-8")
        rep = self.run_json(["prune-stubs", "--vault", str(self.vault), "--dry-run", "--json"])
        self.assertEqual(rep["removedCount"], 2)
        self.assertEqual({r["path"] for r in rep["removed"]}, {"05_Study/S26Q1_005.md", "05_Study/S26Q4_003.md"})
        self.assertEqual(self.queue_path.read_text(encoding="utf-8"), before)

        rep2 = self.run_json(["prune-stubs", "--vault", str(self.vault), "--json"])
        self.assertEqual(rep2["removedCount"], 2)
        self.assertEqual(rep2["remainingCount"], 1)
        self.assertEqual([p["id"] for p in self.read_queue()["items"]], ["p-keep"])
        prune_ops = [c["ops"] for c in self.read_cli_calls() if c["argv"][0] == "sync-batch"][-1]
        self.assertEqual([op["op"] for op in prune_ops], ["remove", "remove"])
        self.assertEqual({op["id"] for op in prune_ops}, {"p-stub-a", "p-stub-b"})

    def test_due_and_export_filter_stubs(self):
        due = self.run_json(["due", "--vault", str(self.vault), "--json", "--as-of", "2026-12-23"])
        self.assertEqual([it["topicId"] for it in due["items"]], ["S26Q4_026"])
        exp = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertEqual([t["topicId"] for t in exp["activeTopics"]], ["S26Q4_026"])
        self.assertNotIn("S26Q1_005", exp["dormantTopicIds"])
        self.assertNotIn("S26Q4_003", exp["dormantTopicIds"])

    def test_prune_stubs_noop(self):
        self.write_queue([make_queue_item("05_Study/S26Q4_026.md", "p-keep")])
        rep = self.run_json(["prune-stubs", "--vault", str(self.vault), "--json"])
        self.assertEqual(rep["removedCount"], 0)
        self.assertFalse(rep["commit"].get("changed"))


class TestSetPriority(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.write_queue([
            make_queue_item("05_Study/S26Q4_026.md", "iq-or", priority=9, next_review="2026-12-23T12:00:00.000Z")
        ])

    def test_set_priority_explicit(self):
        rep = self.run_json([
            "set-priority", "--vault", str(self.vault), "--topic", "S26Q4_026", "--priority", "8", "--json",
        ])
        self.assertEqual(rep["priorityBefore"], 9)
        self.assertEqual(rep["priorityAfter"], 8)
        item = self.read_queue()["items"][0]
        self.assertEqual(item["priority"], 8)
        self.assertEqual(item["deferCount"], 0)

    def test_set_priority_auto_area_default(self):
        rep = self.run_json([
            "set-priority", "--vault", str(self.vault), "--topic", "S26Q4_026", "--auto", "--json",
        ])
        self.assertEqual(rep["priorityAfter"], 5)
        self.assertEqual(self.read_queue()["items"][0]["priority"], 5)

    def test_set_priority_auto_active_project(self):
        self.write_project("P99_Demo", tags=["doing"], aliases=["#Project/示例项目甲"])
        md = OR_TOPIC_MD.replace("  - Area/生产系统与仿真", "  - Area/生产系统与仿真\n  - Project/示例项目甲")
        self.write_topic("S26Q4_026", md)
        rep = self.run_json([
            "set-priority", "--vault", str(self.vault), "--topic", "S26Q4_026", "--auto", "--json",
        ])
        self.assertEqual(rep["priorityAfter"], 8)

    def test_set_priority_invalid_and_dry_run(self):
        code, _, err = self.run_main([
            "set-priority", "--vault", str(self.vault), "--topic", "S26Q4_026", "--priority", "11",
        ])
        self.assertEqual(code, 1)
        self.assertIn("between 1 and 10", err)
        rep = self.run_json([
            "set-priority", "--vault", str(self.vault), "--topic", "S26Q4_026", "--priority", "8", "--dry-run", "--json",
        ])
        self.assertTrue(rep["commit"]["dryRun"])
        self.assertEqual(self.read_queue()["items"][0]["priority"], 9)


class TestDedupe(SocraticIrTestCase):
    def test_dedupe_dry_run_keeps_canonical(self):
        self.write_topic("S26Q1_006", topic_content("S26Q1_006", "课题六"))
        self.write_queue([
            make_queue_item("05_Study/S26Q1_006.md", "d1", priority=5, created_at="2026-12-02T00:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_006.md", "d2", last_reviewed_at="2026-12-10T00:00:00.000Z", priority=3, created_at="2026-12-03T00:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_006.md", "d3", last_reviewed_at="2026-12-10T00:00:00.000Z", priority=3, created_at="2026-12-01T00:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_005.md", "d4"),
        ])
        before = self.queue_path.read_text(encoding="utf-8")
        rep = self.run_json(["dedupe", "--vault", str(self.vault), "--dry-run", "--json"])
        self.assertEqual(rep["removedCount"], 2)
        group = rep["groups"][0]
        self.assertEqual(group["path"], "05_Study/S26Q1_006.md")
        self.assertEqual(group["keeperId"], "d3")
        self.assertEqual(set(group["removedIds"]), {"d1", "d2"})
        self.assertEqual(self.queue_path.read_text(encoding="utf-8"), before)

    def test_dedupe_apply_removes_extras(self):
        self.write_topic("S26Q1_006", topic_content("S26Q1_006", "课题六"))
        self.write_queue([
            make_queue_item("05_Study/S26Q1_006.md", "d1", priority=3),
            make_queue_item("05_Study/S26Q1_006.md", "d2", priority=9),
            make_queue_item("05_Study/S26Q1_006.md", "d3", priority=9),
        ])
        rep = self.run_json(["dedupe", "--vault", str(self.vault), "--json"])
        self.assertEqual([p["id"] for p in self.read_queue()["items"]], ["d2"])
        self.assertEqual(rep["removedCount"], 2)

    def test_dedupe_tie_prefers_earliest_created_then_lower_index(self):
        self.write_topic("S26Q1_006", topic_content("S26Q1_006", "课题六"))
        self.write_queue([
            make_queue_item("05_Study/S26Q1_006.md", "d1", priority=5, created_at="2026-12-02T00:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_006.md", "d2", priority=5, created_at="2026-12-01T00:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_006.md", "d3", priority=5, created_at="2026-12-01T00:00:00.000Z"),
        ])
        rep = self.run_json(["dedupe", "--vault", str(self.vault), "--dry-run", "--json"])
        self.assertEqual(rep["groups"][0]["keeperId"], "d2")

    def test_dedupe_no_duplicates_is_noop(self):
        self.write_topic("S26Q1_006", topic_content("S26Q1_006", "课题六"))
        self.write_queue([make_queue_item("05_Study/S26Q1_006.md", "d1")])
        rep = self.run_json(["dedupe", "--vault", str(self.vault), "--json"])
        self.assertEqual(rep["removedCount"], 0)
        self.assertFalse(rep["commit"].get("changed"))


# ---------------------------------------------------------------------------
# Export Priorities v2 (cross-bot contract for sync_ir_priorities.py)
# ---------------------------------------------------------------------------


class TestExportPriorities(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.write_topic("S26Q1_007", topic_content("S26Q1_007", "课题七", status="常青"))
        self.write_topic("S26Q1_008", topic_content("S26Q1_008", "课题八"))
        self.write_topic("S26Q1_009", topic_content("S26Q1_009", "课题九"))
        self.write_topic(
            "S26Q1_010",
            "---\ntags:\n  - Area/测试\n状态: 生长中\n---\n"
            "# 课题十\n\n## 主张丙\n\n正文 [^9]。\n\n## 开放问题\n\n- 问题。\n\n"
            "[^9]: [引用](marginnote4app://note/F0000000-0000-4000-8000-000000000004)\n",
        )
        self.write_queue([
            make_queue_item("05_Study/S26Q4_026.md", "e1", priority=9, next_review="2026-12-23T12:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_007.md", "e2", priority=7, next_review="2026-12-10T12:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_008.md", "e3", priority=5, status="suspended", next_review="2099-01-01T16:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_009.md", "e4", status="done", done_reason="completed", next_review="2026-12-20T04:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_010.md", "e5a", priority=2, next_review="2026-12-11T12:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_010.md", "e5b", priority=8, next_review="2026-12-11T12:00:00.000Z"),
        ])

    def test_export_priorities_structure_and_sorting(self):
        state = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["甲", "乙"])
        state["overallLevel"] = 2
        state["stage"] = "S2"
        self.write_state("S26Q4_026", state)

        q_before = self.queue_path.read_text(encoding="utf-8")
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertEqual(rep["schemaVersion"], 2)
        self.assertEqual(rep["releaseMinLevel"], 1)
        self.assertEqual(rep["sourceDeck"], "orca-ir-queue")
        self.assertRegex(rep["generatedAt"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
        self.assertEqual(self.queue_path.read_text(encoding="utf-8"), q_before)

        ids = [t["topicId"] for t in rep["activeTopics"]]
        self.assertEqual(ids, ["S26Q4_026", "S26Q1_010", "S26Q1_007"])
        self.assertEqual(sorted(rep["dormantTopicIds"]), ["S26Q1_008", "S26Q1_009"])

        or_topic = rep["activeTopics"][0]
        self.assertEqual(or_topic["relPath"], "05_Study/S26Q4_026.md")
        self.assertEqual(or_topic["title"], "运筹学")
        self.assertEqual(or_topic["status"], "生长中")
        self.assertEqual(or_topic["priorityScore"], 9)
        self.assertEqual(or_topic["businessPriority"], 9)
        self.assertEqual(or_topic["nextReviewAt"], "2026-12-23T12:00:00.000Z")
        self.assertEqual(or_topic["intervalDays"], 1)
        self.assertEqual(or_topic["overallLevel"], 2)
        self.assertEqual(or_topic["stage"], "S2")
        self.assertFalse(or_topic["graduated"])
        self.assertIsNone(or_topic["latestReleasedAt"])
        self.assertIsNone(or_topic["latestPassedAt"])
        self.assertEqual(or_topic["releasedNoteIds"], [])
        self.assertEqual(or_topic["releasedH2s"], [])
        self.assertEqual([s["id"] for s in or_topic["unreleasedH2s"]], ["SS1", "SS2"])
        self.assertEqual(or_topic["unreleasedH2s"][0]["noteIds"], ["F0000000-0000-4000-8000-000000000003"])
        self.assertEqual(or_topic["unreleasedH2s"][1]["noteIds"], [])
        self.assertEqual(
            or_topic["mnRoots"],
            ["F0000000-0000-4000-8000-000000000001", "F0000000-0000-4000-8000-000000000002"],
        )
        self.assertEqual(or_topic["footnoteNoteIds"], ["F0000000-0000-4000-8000-000000000003"])

        t10 = next(t for t in rep["activeTopics"] if t["topicId"] == "S26Q1_010")
        self.assertEqual(t10["priorityScore"], 8)
        self.assertEqual(t10["businessPriority"], 8)
        self.assertEqual(t10["footnoteNoteIds"], ["F0000000-0000-4000-8000-000000000004"])
        self.assertIsNone(t10["overallLevel"])
        self.assertIsNone(t10["stage"])
        required_keys = {
            "topicId", "relPath", "title", "status", "priorityScore", "businessPriority",
            "nextReviewAt", "intervalDays", "overallLevel", "stage", "graduated",
            "latestReleasedAt", "latestPassedAt", "releasedNoteIds", "releasedH2s",
            "unreleasedH2s", "mnRoots", "footnoteNoteIds",
        }
        for topic_entry in rep["activeTopics"]:
            self.assertTrue(required_keys.issubset(set(topic_entry.keys())))
            self.assertIsInstance(topic_entry["priorityScore"], (int, float))
            self.assertNotIsInstance(topic_entry["priorityScore"], bool)
            self.assertIsInstance(topic_entry["businessPriority"], (int, float))

    def test_export_single_h2_release_fields(self):
        self.write_topic("S26Q1_011", RELEASE_TOPIC_MD)
        self.write_queue([make_queue_item("05_Study/S26Q1_011.md", "e11", priority=5, next_review="2026-12-23T12:00:00.000Z")])
        state = si.bootstrap_state("S26Q1_011", "05_Study/S26Q1_011.md", "课题十一", ["主张甲", "主张乙"])
        state["subskills"][0]["level"] = 4
        state["subskills"][0]["readAt"] = "2026-12-20T00:00:00.000Z"
        state["subskills"][0]["passedAt"] = "2026-12-21T00:00:00.000Z"
        state["overallLevel"] = 0
        state["overallPercent"] = 40
        state["stage"] = "S2"
        self.write_state("S26Q1_011", state)
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertEqual(rep["releaseMinLevel"], 1)
        topic = next(t for t in rep["activeTopics"] if t["topicId"] == "S26Q1_011")
        self.assertFalse(topic["graduated"])
        self.assertEqual(topic["businessPriority"], 5)
        self.assertEqual(topic["latestReleasedAt"], "2026-12-20T00:00:00.000Z")
        self.assertEqual(topic["latestPassedAt"], "2026-12-21T00:00:00.000Z")
        self.assertEqual(topic["releasedNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertEqual(len(topic["releasedH2s"]), 1)
        rel = topic["releasedH2s"][0]
        self.assertEqual(rel["id"], "SS1")
        self.assertEqual(rel["level"], 4)
        self.assertEqual(rel["releasedAt"], "2026-12-20T00:00:00.000Z")
        self.assertEqual(rel["passedAt"], "2026-12-21T00:00:00.000Z")
        self.assertEqual(rel["noteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertEqual([s["id"] for s in topic["unreleasedH2s"]], ["SS2"])
        self.assertEqual(topic["unreleasedH2s"][0]["noteIds"], ["BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF"])
        self.assertEqual(
            topic["footnoteNoteIds"],
            ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE", "BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF"],
        )

    def test_export_l1_releases_immediately_with_null_passed_at(self):
        self.write_topic("S26Q1_014", RELEASE_TOPIC_MD)
        self.write_queue([make_queue_item("05_Study/S26Q1_014.md", "e14", priority=5, next_review="2026-12-27T12:00:00.000Z")])
        state = si.bootstrap_state("S26Q1_014", "05_Study/S26Q1_014.md", "课题十四", ["主张甲", "主张乙"])
        state["subskills"][0]["level"] = 1
        state["subskills"][0]["readAt"] = "2026-12-26T15:58:44+08:00"
        state["subskills"][0]["passedAt"] = "2026-12-26T15:58:44+08:00"
        state["subskills"][1]["level"] = 0
        self.write_state("S26Q1_014", state)
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertEqual(rep["schemaVersion"], 2)
        self.assertEqual(rep["releaseMinLevel"], 1)
        topic = next(t for t in rep["activeTopics"] if t["topicId"] == "S26Q1_014")
        self.assertEqual(topic["releasedNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        rel = topic["releasedH2s"][0]
        self.assertEqual(rel["id"], "SS1")
        self.assertEqual(rel["level"], 1)
        self.assertEqual(rel["releasedAt"], "2026-12-26T07:58:44.000Z")
        self.assertIsNone(rel["passedAt"])
        self.assertEqual(topic["latestReleasedAt"], "2026-12-26T07:58:44.000Z")
        self.assertIsNone(topic["latestPassedAt"])
        self.assertEqual([s["id"] for s in topic["unreleasedH2s"]], ["SS2"])

    def test_export_deferred_l1_to_l3_blocked_until_undefer(self):
        self.write_topic("S26Q1_015", RELEASE_TOPIC_MD)
        self.write_queue([make_queue_item("05_Study/S26Q1_015.md", "e15", priority=6, next_review="2026-12-27T12:00:00.000Z")])
        state = si.bootstrap_state("S26Q1_015", "05_Study/S26Q1_015.md", "课题十五", ["主张甲", "主张乙"], triaged=True)
        state["subskills"][0]["level"] = 2
        state["subskills"][0]["deferred"] = True
        state["subskills"][0]["readAt"] = "2026-12-25T10:00:00.000Z"
        state["subskills"][1]["level"] = 3
        state["subskills"][1]["deferred"] = True
        state["subskills"][1]["readAt"] = "2026-12-26T10:00:00.000Z"
        self.write_state("S26Q1_015", state)

        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        topic = next(t for t in rep["activeTopics"] if t["topicId"] == "S26Q1_015")
        self.assertEqual(topic["releasedH2s"], [])
        self.assertEqual(topic["releasedNoteIds"], [])
        self.assertIsNone(topic["latestReleasedAt"])
        self.assertEqual([s["id"] for s in topic["unreleasedH2s"]], ["SS1", "SS2"])

        self.run_json(["triage", "--vault", str(self.vault), "--topic", "S26Q1_015", "--undefer", "SS1", "--json"])
        rep2 = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        topic2 = next(t for t in rep2["activeTopics"] if t["topicId"] == "S26Q1_015")
        self.assertEqual([h["id"] for h in topic2["releasedH2s"]], ["SS1"])
        self.assertEqual(topic2["releasedNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertEqual(topic2["latestReleasedAt"], "2026-12-25T10:00:00.000Z")
        self.assertEqual([h["id"] for h in topic2["unreleasedH2s"]], ["SS2"])

    def test_export_normalizes_date_only_read_at_to_utc_iso(self):
        self.write_topic("S26Q1_016", RELEASE_TOPIC_MD)
        self.write_queue([make_queue_item("05_Study/S26Q1_016.md", "e16", priority=5, next_review="2026-12-27T12:00:00.000Z")])
        state = si.bootstrap_state("S26Q1_016", "05_Study/S26Q1_016.md", "课题十六", ["主张甲", "主张乙"])
        state["subskills"][0]["level"] = 1
        state["subskills"][0]["readAt"] = "2026-12-26"
        state["subskills"][0]["passedAt"] = None
        state["subskills"][1]["level"] = 1
        state["subskills"][1]["readAt"] = "2026-12-23T16:25:30Z"
        state["subskills"][1]["passedAt"] = None
        self.write_state("S26Q1_016", state)

        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        topic = next(t for t in rep["activeTopics"] if t["topicId"] == "S26Q1_016")
        expected_date_iso = oracle_local_day_start_utc_iso("2026-12-26")
        self.assertEqual(topic["releasedH2s"][0]["releasedAt"], expected_date_iso)
        self.assertEqual(topic["releasedH2s"][1]["releasedAt"], "2026-12-23T16:25:30.000Z")
        self.assertEqual(topic["latestReleasedAt"], expected_date_iso)
        for ts in (topic["latestReleasedAt"], *(h["releasedAt"] for h in topic["releasedH2s"])):
            self.assertRegex(ts, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
            parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            self.assertEqual(parsed.tzinfo, timezone.utc)
        self.assertIsNone(si.normalize_utc_iso("not-a-timestamp"))
        self.assertIsNone(si.normalize_utc_iso(""))
        self.assertIsNone(si.normalize_utc_iso(None))

    def test_export_graduated_topic_stays_active_from_state(self):
        self.write_topic("S26Q1_012", RELEASE_TOPIC_MD)
        self.write_queue([
            make_queue_item("05_Study/S26Q1_012.md", "e12", status="done", done_reason="graduated", graduated=True, priority=5, next_review="2026-12-22T00:00:00.000Z")
        ])
        state = si.bootstrap_state("S26Q1_012", "05_Study/S26Q1_012.md", "课题十二", ["主张甲", "主张乙"])
        state["subskills"][0]["level"] = 4
        state["subskills"][0]["passedAt"] = "2026-12-22T00:00:00.000Z"
        state["overallLevel"] = 4
        state["stage"] = "S4"
        state["graduated"] = True
        state["graduatedAt"] = "2026-12-22T01:00:00.000Z"
        self.write_state("S26Q1_012", state)
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertIn("S26Q1_012", [t["topicId"] for t in rep["activeTopics"]])
        self.assertNotIn("S26Q1_012", rep["dormantTopicIds"])
        topic = next(t for t in rep["activeTopics"] if t["topicId"] == "S26Q1_012")
        self.assertTrue(topic["graduated"])
        self.assertEqual(topic["releasedNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertEqual(topic["businessPriority"], 5)
        self.assertEqual(topic["priorityScore"], 5)

    def test_export_state_only_graduated_topic_has_nonnull_priority_score(self):
        self.write_topic("S26Q1_013", RELEASE_TOPIC_MD)
        state = si.bootstrap_state("S26Q1_013", "05_Study/S26Q1_013.md", "课题十三", ["主张甲", "主张乙"])
        state["subskills"][0]["level"] = 4
        state["subskills"][0]["passedAt"] = "2026-12-22T00:00:00.000Z"
        state["graduated"] = True
        state["graduatedAt"] = "2026-12-22T01:00:00.000Z"
        state["stage"] = "S4"
        self.write_state("S26Q1_013", state)
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        topic = next(t for t in rep["activeTopics"] if t["topicId"] == "S26Q1_013")
        self.assertTrue(topic["graduated"])
        self.assertEqual(topic["businessPriority"], 5)
        # Contract requirement: priorityScore MUST NEVER be null/None
        self.assertEqual(topic["priorityScore"], 5)
        self.assertEqual(topic["releasedNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])

    def test_export_latest_passed_ordering(self):
        for tid in ("S26Q1_020", "S26Q1_021", "S26Q1_022"):
            self.write_topic(tid, RELEASE_TOPIC_MD)
        self.write_queue([
            make_queue_item("05_Study/S26Q1_020.md", "o20", priority=8, next_review="2026-12-20T12:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_021.md", "o21", priority=8, next_review="2026-12-20T12:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_022.md", "o22", priority=8, next_review="2026-12-20T12:00:00.000Z"),
        ])

        def state_for(tid, passed_at=None, read_at=None, level=4):
            st = si.bootstrap_state(tid, f"05_Study/{tid}.md", tid, ["主张甲", "主张乙"])
            if passed_at or read_at:
                st["subskills"][0]["level"] = level
                st["subskills"][0]["readAt"] = read_at or passed_at
                st["subskills"][0]["passedAt"] = passed_at
            return st

        self.write_state("S26Q1_020", state_for("S26Q1_020", passed_at="2026-12-20T00:00:00.000Z"))
        self.write_state("S26Q1_021", state_for("S26Q1_021", passed_at="2026-12-22T00:00:00.000Z"))
        self.write_state("S26Q1_022", state_for("S26Q1_022"))
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        p8 = [t["topicId"] for t in rep["activeTopics"] if t["businessPriority"] == 8]
        self.assertEqual(p8, ["S26Q1_021", "S26Q1_020", "S26Q1_022"])

    def test_export_latest_released_ordering_interleaves_l1_and_l4(self):
        for tid in ("S26Q1_023", "S26Q1_024", "S26Q1_025"):
            self.write_topic(tid, RELEASE_TOPIC_MD)
        self.write_queue([
            make_queue_item("05_Study/S26Q1_023.md", "o23", priority=8, next_review="2026-12-20T12:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_024.md", "o24", priority=8, next_review="2026-12-20T12:00:00.000Z"),
            make_queue_item("05_Study/S26Q1_025.md", "o25", priority=8, next_review="2026-12-20T12:00:00.000Z"),
        ])
        st23 = si.bootstrap_state("S26Q1_023", "05_Study/S26Q1_023.md", "S26Q1_023", ["主张甲", "主张乙"])
        st23["subskills"][0]["level"] = 4
        st23["subskills"][0]["readAt"] = "2026-12-24T08:00:00.000Z"
        st23["subskills"][0]["passedAt"] = "2026-12-25T08:00:00.000Z"
        st24 = si.bootstrap_state("S26Q1_024", "05_Study/S26Q1_024.md", "S26Q1_024", ["主张甲", "主张乙"])
        st24["subskills"][0]["level"] = 1
        st24["subskills"][0]["readAt"] = "2026-12-27T09:00:00.000Z"
        st25 = si.bootstrap_state("S26Q1_025", "05_Study/S26Q1_025.md", "S26Q1_025", ["主张甲", "主张乙"])
        self.write_state("S26Q1_023", st23)
        self.write_state("S26Q1_024", st24)
        self.write_state("S26Q1_025", st25)

        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        p8 = [t["topicId"] for t in rep["activeTopics"] if t["businessPriority"] == 8]
        self.assertEqual(p8, ["S26Q1_024", "S26Q1_023", "S26Q1_025"])

    def test_export_priorities_output_file(self):
        target = self.root / "export.json"
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json", "--output", str(target)])
        self.assertTrue(target.is_file())
        written = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(written["sourceDeck"], "orca-ir-queue")
        self.assertEqual(written["activeTopics"], rep["activeTopics"])


# ---------------------------------------------------------------------------
# v3 State Machine / Guards / Ladder / Skipped
# ---------------------------------------------------------------------------


class TestSchemaV3AndMigration(SocraticIrTestCase):
    def test_migrate_v1_untouched_is_s2a(self):
        legacy = {
            "schemaVersion": 1,
            "topicId": "S26Q1_101",
            "relPath": "05_Study/S26Q1_101.md",
            "title": "旧题一",
            "stage": "S2",
            "overallLevel": 0,
            "overallPercent": 0,
            "updatedAt": "2026-12-10T04:00:00.000Z",
            "subskills": [{"id": "SS1", "h2": "主张甲", "level": 0}],
            "history": [],
        }
        migrated = si.ensure_state_v3_fields(legacy)
        self.assertEqual(migrated["schemaVersion"], 3)
        self.assertFalse(migrated["triaged"])
        self.assertEqual(migrated["stage"], "S2")
        self.assertEqual(migrated["subStage"], "S2a")
        self.assertFalse(migrated["graduated"])
        sub = migrated["subskills"][0]
        self.assertFalse(sub["deferred"])
        self.assertIsNone(sub["readAt"])
        self.assertIsNone(sub["lastCheckedDate"])
        self.assertIsNone(sub["passedAt"])

    def test_migrate_v2_with_progress_backfills_read_at_and_checked_date(self):
        ts = "2026-12-20T04:00:00.000Z"
        legacy = {
            "schemaVersion": 2,
            "topicId": "S26Q1_102",
            "relPath": "05_Study/S26Q1_102.md",
            "title": "旧题二",
            "stage": "S2",
            "overallLevel": 2,
            "overallPercent": 40,
            "graduated": False,
            "graduatedAt": None,
            "updatedAt": "2026-12-21T02:00:00.000Z",
            "subskills": [
                {"id": "SS1", "h2": "主张甲", "level": 2, "lastCheckedAt": ts, "passedAt": None},
                {"id": "SS2", "h2": "主张乙", "level": 3, "lastCheckedAt": None, "passedAt": None},
                {"id": "SS3", "h2": "主张丙", "level": 0, "lastCheckedAt": None, "passedAt": None},
            ],
            "history": [],
        }
        migrated = si.ensure_state_v3_fields(legacy)
        self.assertEqual(migrated["schemaVersion"], 3)
        self.assertTrue(migrated["triaged"])
        self.assertEqual(migrated["stage"], "S2")
        self.assertEqual(migrated["subStage"], "S2b")
        s1, s2, s3 = migrated["subskills"]
        self.assertEqual(s1["readAt"], ts)
        self.assertEqual(s1["lastCheckedDate"], oracle_local_date_key(ts))
        self.assertEqual(s2["readAt"], "2026-12-21T02:00:00.000Z")
        self.assertIsNone(s2["lastCheckedDate"])
        self.assertIsNone(s3["readAt"])
        self.assertFalse(s3["deferred"])

    def test_migrate_v2_history_nonempty_sets_triaged(self):
        legacy = {
            "schemaVersion": 2,
            "topicId": "S26Q1_103",
            "relPath": "05_Study/S26Q1_103.md",
            "title": "旧题三",
            "stage": "S2",
            "overallLevel": 0,
            "updatedAt": "2026-12-21T02:00:00.000Z",
            "subskills": [{"id": "SS1", "h2": "主张甲", "level": 0}],
            "history": [{"at": "2026-12-21T02:00:00.000Z", "kind": "triage"}],
        }
        migrated = si.ensure_state_v3_fields(legacy)
        self.assertTrue(migrated["triaged"])
        self.assertEqual(migrated["subStage"], "S2b")

    def test_migrate_v2_graduated_sets_s4(self):
        legacy = {
            "schemaVersion": 2,
            "topicId": "S26Q1_104",
            "relPath": "05_Study/S26Q1_104.md",
            "title": "旧题四",
            "stage": "S4",
            "graduated": True,
            "graduatedAt": "2026-12-20T00:00:00.000Z",
            "updatedAt": "2026-12-20T00:00:00.000Z",
            "subskills": [
                {"id": "SS1", "h2": "主张甲", "level": 4, "lastCheckedAt": "2026-12-19T00:00:00.000Z"}
            ],
            "history": [],
        }
        migrated = si.ensure_state_v3_fields(legacy)
        self.assertTrue(migrated["triaged"])
        self.assertEqual(migrated["stage"], "S4")
        self.assertEqual(migrated["subStage"], "S4")

    def test_migrate_backfills_explicit_null_last_checked_date(self):
        ts = "2026-12-25T18:00:00.000Z"
        legacy = {
            "schemaVersion": 2,
            "topicId": "S26Q1_105",
            "relPath": "05_Study/S26Q1_105.md",
            "title": "旧题五",
            "stage": "S2",
            "updatedAt": "2026-12-26T00:00:00.000Z",
            "subskills": [
                {"id": "SS1", "h2": "主张甲", "level": 2, "lastCheckedAt": ts, "lastCheckedDate": None},
                {"id": "SS2", "h2": "主张乙", "level": 0, "lastCheckedAt": None, "lastCheckedDate": None},
            ],
            "history": [],
        }
        migrated = si.ensure_state_v3_fields(legacy)
        self.assertEqual(migrated["subskills"][0]["lastCheckedDate"], oracle_local_date_key(ts))
        self.assertIsNone(migrated["subskills"][1]["lastCheckedDate"])


class TestFullPassAndDeferred(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_topic("S26Q4_200", RELEASE_TOPIC_MD)
        self.write_queue([make_queue_item("05_Study/S26Q4_200.md", "fp-1", priority=8, next_review="2026-12-20T04:00:00.000Z")])

    def test_deferred_h2_blocks_s3_and_stays_unreleased_until_l4(self):
        self.run_json(["triage", "--vault", str(self.vault), "--topic", "S26Q4_200", "--defer", "SS2", "--json"])
        inc1 = self.tmp_json({"subskills": [{"id": "SS1", "level": 1}]})
        rep1 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_200",
            "--input", str(inc1), "--today", "2026-12-24", "--json",
        ])
        self.assertEqual(rep1["subStage"], "S2b")
        self.assertEqual(rep1["deferredCount"], 1)
        self.assertEqual(rep1["intervalDays"], 1)
        self.assertEqual(self.read_queue()["items"][0]["title"], "[S2 · 读1/2 · 通0/2 · 延1] S26Q4_200 课题十一")

        inc2 = self.tmp_json({"subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]})
        rep2 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_200",
            "--input", str(inc2), "--today", "2026-12-25", "--json",
        ])
        self.assertEqual(rep2["stage"], "S2")
        self.assertEqual(rep2["subStage"], "S2b")
        self.assertEqual(rep2["passedCount"], 1)
        self.assertEqual(rep2["deferredCount"], 1)
        self.assertEqual(rep2["intervalDays"], 2)
        self.assertEqual(self.read_queue()["items"][0]["title"], "[S2 · 读1/2 · 通1/2 · 延1] S26Q4_200 课题十一")

        exp = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        t = next(x for x in exp["activeTopics"] if x["topicId"] == "S26Q4_200")
        self.assertEqual(t["releasedNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertEqual([h["id"] for h in t["releasedH2s"]], ["SS1"])
        self.assertEqual([h["id"] for h in t["unreleasedH2s"]], ["SS2"])

        inc3 = self.tmp_json({"subskills": [{"id": "SS2", "level": 1}]})
        rep3 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_200",
            "--input", str(inc3), "--today", "2026-12-26", "--json",
        ])
        self.assertEqual(rep3["deferredCount"], 0)
        st3 = json.loads(self.state_path("S26Q4_200").read_text(encoding="utf-8"))
        self.assertFalse(st3["subskills"][1]["deferred"])
        self.assertEqual(self.read_queue()["items"][0]["title"], "[S2 · 读2/2 · 通1/2] S26Q4_200 课题十一")

        inc4 = self.tmp_json({"subskills": [{"id": "SS2", "level": 4, "unpromptedRecallPassed": True}]})
        rep4 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_200",
            "--input", str(inc4), "--today", "2026-12-27", "--json",
        ])
        self.assertEqual(rep4["stage"], "S3")
        self.assertEqual(rep4["subStage"], "S3")
        self.assertEqual(rep4["intervalDays"], 7)
        self.assertEqual(rep4["scheduleDate"], "2027-01-03")
        self.assertEqual(self.read_queue()["items"][0]["title"], "[L4/5 · S3 待压测] S26Q4_200 课题十一")


class TestV3Guards(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.write_queue([make_queue_item("05_Study/S26Q4_026.md", "g-1", priority=8, next_review="2026-12-20T04:00:00.000Z")])

    def test_first_read_l0_to_l2_and_l4_rejected_by_default(self):
        for target_lv in (2, 4):
            inc = self.tmp_json({"subskills": [{"id": "SS1", "level": target_lv, "unpromptedRecallPassed": True}]})
            code, _, err = self.run_main([
                "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
                "--state-file", str(inc), "--today", "2026-12-26",
            ])
            self.assertEqual(code, 1)
            self.assertIn("first-read cap", err)
            self.assertFalse(self.state_path("S26Q4_026").exists())

    def test_first_read_l0_to_l1_allowed_stamps_read_at(self):
        inc = self.tmp_json({"subskills": [{"id": "SS1", "level": 1}]})
        self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--triaged", "--today", "2026-12-26", "--json",
        ])
        st = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertIsNotNone(st["subskills"][0]["readAt"])
        self.assertEqual(st["subskills"][0]["lastCheckedDate"], "2026-12-26")

    def test_same_day_l4_rejected_and_missing_recall_rejected(self):
        st = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["A", "B"], triaged=True)
        st["subskills"][0]["level"] = 2
        st["subskills"][0]["lastCheckedDate"] = "2026-12-26"
        st["subskills"][1]["level"] = 2
        st["subskills"][1]["lastCheckedDate"] = "2026-12-25"
        self.write_state("S26Q4_026", st)

        inc_same = self.tmp_json({"subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]})
        code, _, err = self.run_main([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc_same), "--today", "2026-12-26",
        ])
        self.assertEqual(code, 1)
        self.assertIn("cross-day L4 guard", err)

        inc_norecall = self.tmp_json({"subskills": [{"id": "SS2", "level": 4, "unpromptedRecallPassed": False}]})
        code2, _, err2 = self.run_main([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc_norecall), "--today", "2026-12-26",
        ])
        self.assertEqual(code2, 1)
        self.assertIn("unpromptedRecallPassed", err2)

        inc_ok = self.tmp_json({"subskills": [{"id": "SS2", "level": 4, "unpromptedRecallPassed": True}]})
        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc_ok), "--today", "2026-12-26", "--json",
        ])
        self.assertEqual(rep["passedCount"], 1)

    def test_already_l4_stays_l4_or_l5_without_guard(self):
        st = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["A", "B"], triaged=True)
        st["subskills"][0]["level"] = 4
        st["subskills"][0]["lastCheckedDate"] = "2026-12-26"
        st["subskills"][0]["unpromptedRecallPassed"] = False
        self.write_state("S26Q4_026", st)
        inc = self.tmp_json({"subskills": [{"id": "SS1", "level": 5}]})
        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--today", "2026-12-26", "--json",
        ])
        self.assertEqual(rep["passedCount"], 1)

    def test_explicit_historical_last_checked_at_derives_date(self):
        historical_iso = "2026-12-20T04:00:00.000Z"
        inc = self.tmp_json({"subskills": [{"id": "SS1", "level": 1, "lastCheckedAt": historical_iso}]})
        self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--triaged", "--today", "2026-12-26", "--json",
        ])
        st = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(st["subskills"][0]["lastCheckedAt"], historical_iso)
        self.assertEqual(st["subskills"][0]["lastCheckedDate"], oracle_local_date_key(historical_iso))
        inc_promote = self.tmp_json({"subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]})
        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc_promote), "--today", "2026-12-26", "--json",
        ])
        self.assertEqual(rep["passedCount"], 1)

    def test_cross_midnight_utc_last_checked_at_guard(self):
        local_tz = datetime.now().astimezone().tzinfo
        utc_ts = (
            datetime(2026, 12, 26, 0, 30, 0, tzinfo=local_tz)
            .astimezone(timezone.utc)
            .strftime("%Y-%m-%dT%H:%M:%S.000Z")
        )
        self.assertEqual(si.iso_to_local_date_key(utc_ts), "2026-12-26")
        st = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["A", "B"], triaged=True)
        st["subskills"][0]["level"] = 2
        st["subskills"][0]["lastCheckedAt"] = utc_ts
        st["subskills"][0]["lastCheckedDate"] = None
        self.write_state("S26Q4_026", st)

        inc = self.tmp_json({"subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]})
        code, _, err = self.run_main([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--today", "2026-12-26",
        ])
        self.assertEqual(code, 1)
        self.assertIn("cross-day L4 guard", err)

        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--today", "2026-12-27", "--json",
        ])
        self.assertEqual(rep["passedCount"], 1)


class TestV3LadderAndSkipped(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.write_queue([make_queue_item("05_Study/S26Q4_026.md", "lad-1", priority=8, next_review="2026-12-20T04:00:00.000Z")])

    def test_skipped_pushes_2d_via_reschedule_without_changing_levels_or_priority(self):
        st = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["A", "B"], triaged=True)
        st["subskills"][0]["level"] = 2
        st["subskills"][0]["lastCheckedDate"] = "2026-12-20"
        self.write_state("S26Q4_026", st)

        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--skipped", "--today", "2026-12-26", "--json",
        ])
        self.assertTrue(rep["skipped"])
        self.assertEqual(rep["intervalDays"], 2)
        self.assertEqual(rep["scheduleDate"], "2026-12-28")
        self.assertEqual(rep["priorityScore"], 8)
        after = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(after["subskills"][0]["level"], 2)
        self.assertEqual(after["subskills"][0]["lastCheckedDate"], "2026-12-20")
        item = self.read_queue()["items"][0]
        self.assertEqual(item["priority"], 8)
        self.assertEqual(item["deferCount"], 1)
        self.assertEqual(item["status"], "active")

    def test_skipped_even_in_s3_pushes_2d(self):
        self.record([4, 4], force_same_day=True, today="2026-12-20")
        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--skipped", "--today", "2026-12-26", "--json",
        ])
        self.assertEqual(rep["stage"], "S3")
        self.assertEqual(rep["intervalDays"], 2)
        self.assertEqual(rep["scheduleDate"], "2026-12-28")
        self.assertEqual(self.read_queue()["items"][0]["deferCount"], 1)

    def test_unchanged_retest_and_explicit_focus(self):
        st = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["A", "B"], triaged=True)
        st["subskills"][0]["level"] = 3
        st["subskills"][0]["lastCheckedDate"] = "2026-12-20"
        st["subskills"][1]["level"] = 1
        st["subskills"][1]["lastCheckedDate"] = "2026-12-20"
        self.write_state("S26Q4_026", st)

        inc = self.tmp_json({"subskills": [{"id": "SS1", "level": 3}]})
        rep1 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--today", "2026-12-26", "--json",
        ])
        self.assertEqual(rep1["intervalDays"], 1)

        rep2 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--focus", "SS1", "--today", "2026-12-26", "--json",
        ])
        self.assertEqual(rep2["intervalDays"], 2)

        rep3 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--focus", "SS2", "--today", "2026-12-26", "--json",
        ])
        self.assertEqual(rep3["intervalDays"], 1)
        self.assertEqual(self.read_queue()["items"][0]["deferCount"], 0)

    def test_record_input_with_skipped_ignores_subskills(self):
        st = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["A", "B"], triaged=True)
        st["subskills"][0]["level"] = 1
        st["subskills"][0]["lastCheckedDate"] = "2026-12-20"
        self.write_state("S26Q4_026", st)

        inc = self.tmp_json({
            "subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}, {"id": "SS2", "level": 3}],
            "summary": "临时跳过",
        })
        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--input", str(inc), "--skipped", "--today", "2026-12-26", "--json",
        ])
        self.assertTrue(rep["skipped"])
        self.assertEqual(rep["intervalDays"], 2)
        self.assertEqual(rep["scheduleDate"], "2026-12-28")
        after = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(after["subskills"][0]["level"], 1)
        self.assertEqual(after["subskills"][1]["level"], 0)
        self.assertEqual(after["subskills"][0]["lastCheckedDate"], "2026-12-20")
        self.assertTrue(after["history"][-1]["skipped"])
        self.assertEqual(self.read_queue()["items"][0]["deferCount"], 1)

    def test_explicit_focus_errors_and_unchanged_l0_l4(self):
        st = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["A", "B"], triaged=True)
        st["subskills"][0]["level"] = 0
        st["subskills"][1]["level"] = 4
        st["subskills"][1]["lastCheckedDate"] = "2026-12-20"
        self.write_state("S26Q4_026", st)

        inc = self.tmp_json({"subskills": [{"id": "SS1", "level": 0}]})
        code, _, err = self.run_main([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--focus", "NO_SUCH_H2", "--today", "2026-12-26",
        ])
        self.assertEqual(code, 1)
        self.assertIn("not found", err)

        rep_l0 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--focus", "SS1", "--today", "2026-12-26", "--json",
        ])
        self.assertEqual(rep_l0["intervalDays"], 1)

        rep_l4 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--focus", "SS2", "--today", "2026-12-26", "--json",
        ])
        self.assertEqual(rep_l4["intervalDays"], 2)

    def test_same_round_upgrade_and_defer_dedupes_diff(self):
        inc = self.tmp_json({"subskills": [{"id": "SS1", "level": 1}]})
        rep_a = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--input", str(inc), "--triaged", "--defer", "SS1", "--today", "2026-12-26", "--json",
        ])
        st_a = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertFalse(st_a["subskills"][0]["deferred"])
        dc_a = rep_a["stateDiff"].get("deferChanges") or {"deferred": [], "undeferred": []}
        self.assertNotIn("SS1", dc_a["deferred"])
        self.assertNotIn("SS1", dc_a["undeferred"])

        self.run_json(["triage", "--vault", str(self.vault), "--topic", "S26Q4_026", "--defer", "SS2", "--json"])
        inc_b = self.tmp_json({"subskills": [{"id": "SS2", "level": 1}]})
        rep_b = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--input", str(inc_b), "--defer", "SS2", "--today", "2026-12-26", "--json",
        ])
        st_b = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertFalse(st_b["subskills"][1]["deferred"])
        dc_b = rep_b["stateDiff"]["deferChanges"]
        self.assertNotIn("SS2", dc_b["deferred"])
        self.assertIn("SS2", dc_b["undeferred"])


# ---------------------------------------------------------------------------
# Pick / Triage / Record-Batch / Queue
# ---------------------------------------------------------------------------


class TestPick(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_topic("T_MAIN1", tagged_topic_content("主线一", ["Project/P1", "Area/A1"]))
        self.write_topic("T_MAIN2", tagged_topic_content("主线二", ["Project/P1", "Area/A1"]))
        self.write_topic("T_SAMEPROJ", tagged_topic_content("同项目", ["Project/P1", "Area/A2"]))
        self.write_topic("T_DIFFAREA", tagged_topic_content("异项目同域", ["Project/P2", "Area/A1"]))
        self.write_topic("T_DENDRITE", tagged_topic_content("树突保鲜", ["Project/P2", "Area/A2"]))
        self.write_topic("T_S3", tagged_topic_content("待压测题", ["Project/P1", "Area/A1"]))
        self.write_topic("T_STUB", tagged_topic_content("雏形题", ["Area/A1"], status="雏形"))
        self.write_topic("T_FUTURE", tagged_topic_content("未到期题", ["Area/A1"]))

        s3 = si.bootstrap_state("T_S3", "05_Study/T_S3.md", "待压测题", ["主张甲", "主张乙", "主张丙"], triaged=True)
        for s in s3["subskills"]:
            s["level"] = 4
        s3["stage"] = "S3"
        s3["subStage"] = "S3"
        self.write_state("T_S3", s3)

        self.write_queue([
            make_queue_item("05_Study/T_MAIN1.md", "p1", priority=8, next_review="2026-12-20T04:00:00.000Z"),
            make_queue_item("05_Study/T_MAIN2.md", "p2", priority=8, next_review="2026-12-21T04:00:00.000Z"),
            make_queue_item("05_Study/T_SAMEPROJ.md", "p3", priority=8, next_review="2026-12-22T04:00:00.000Z"),
            make_queue_item("05_Study/T_DIFFAREA.md", "p4", priority=5, next_review="2026-12-20T04:00:00.000Z"),
            make_queue_item("05_Study/T_DENDRITE.md", "p5", priority=5, next_review="2026-12-22T04:00:00.000Z"),
            make_queue_item("05_Study/T_S3.md", "p6", priority=9, next_review="2026-12-20T04:00:00.000Z"),
            make_queue_item("05_Study/T_STUB.md", "p7", priority=10, next_review="2026-12-20T04:00:00.000Z"),
            make_queue_item("05_Study/T_FUTURE.md", "p8", priority=10, next_review="2026-12-30T04:00:00.000Z"),
        ])

    def test_pick_read_only_dendrite_and_s3_separation(self):
        q_before = self.queue_path.read_text(encoding="utf-8")
        rep = self.run_json(["pick", "--vault", str(self.vault), "--count", "3", "--today", "2026-12-26", "--json"])
        self.assertFalse(self.state_path("T_MAIN1").exists())
        self.assertEqual(self.queue_path.read_text(encoding="utf-8"), q_before)
        self.assertEqual([x["topicId"] for x in rep["dueS3"]], ["T_S3"])
        self.assertEqual([x["topicId"] for x in rep["picked"]], ["T_MAIN1", "T_MAIN2", "T_DENDRITE"])
        self.assertEqual([x["slot"] for x in rep["picked"]], ["main", "main", "dendrite"])
        self.assertFalse(rep["picked"][2]["dendriteFallback"])
        self.assertEqual(rep["picked"][0]["mode"], "triage_and_read")
        self.assertIsNone(rep["picked"][0]["focusSubskill"])
        self.assertEqual(len(rep["picked"][0]["allSubskills"]), 3)
        self.assertFalse(rep["picked"][0]["initialized"])

        code, out, err = self.run_main(["pick", "--vault", str(self.vault), "--count", "3", "--today", "2026-12-26"])
        self.assertEqual(code, 0, msg=err)
        self.assertIn("主线", out)
        self.assertIn("树突保鲜", out)
        self.assertIn("T_S3", out)
        self.assertIn("待分拣 H2 列表", out)

    def test_pick_dendrite_fallback_when_all_projects_overlap(self):
        self.write_queue([
            make_queue_item("05_Study/T_MAIN1.md", "p1", priority=8, next_review="2026-12-20T04:00:00.000Z"),
            make_queue_item("05_Study/T_MAIN2.md", "p2", priority=8, next_review="2026-12-21T04:00:00.000Z"),
            make_queue_item("05_Study/T_SAMEPROJ.md", "p3", priority=8, next_review="2026-12-22T04:00:00.000Z"),
        ])
        rep = self.run_json(["pick", "--vault", str(self.vault), "--count", "3", "--today", "2026-12-26", "--json"])
        self.assertEqual([x["topicId"] for x in rep["picked"]], ["T_MAIN1", "T_MAIN2", "T_SAMEPROJ"])
        self.assertTrue(rep["picked"][2]["dendriteFallback"])

    def test_pick_all_five_modes(self):
        today = "2026-12-26"
        st_probe = si.bootstrap_state("T_MAIN1", "05_Study/T_MAIN1.md", "主线一", ["A", "B", "C"], triaged=True)
        st_probe["subskills"][0].update({"level": 2, "lastCheckedDate": "2026-12-24"})
        st_probe["subskills"][1].update({"level": 3, "lastCheckedDate": "2026-12-26"})
        st_probe["subskills"][2].update({"level": 3, "deferred": True, "lastCheckedDate": "2026-12-20"})
        self.write_state("T_MAIN1", st_probe)
        self.write_queue([make_queue_item("05_Study/T_MAIN1.md", "p1", priority=8, next_review="2026-12-20T04:00:00.000Z")])
        rep = self.run_json(["pick", "--vault", str(self.vault), "--count", "1", "--today", today, "--json"])
        self.assertEqual(rep["picked"][0]["mode"], "closed_book_probe")
        self.assertEqual(rep["picked"][0]["focusSubskill"]["id"], "SS1")

        st_open = si.bootstrap_state("T_MAIN1", "05_Study/T_MAIN1.md", "主线一", ["A", "B", "C"], triaged=True)
        st_open["subskills"][0].update({"level": 2, "lastCheckedDate": today})
        st_open["subskills"][1].update({"level": 0, "deferred": True})
        st_open["subskills"][2].update({"level": 0, "deferred": False})
        self.write_state("T_MAIN1", st_open)
        rep2 = self.run_json(["pick", "--vault", str(self.vault), "--count", "1", "--today", today, "--json"])
        self.assertEqual(rep2["picked"][0]["mode"], "open_book_read")
        self.assertEqual(rep2["picked"][0]["focusSubskill"]["id"], "SS3")

        st_und = si.bootstrap_state("T_MAIN1", "05_Study/T_MAIN1.md", "主线一", ["A", "B", "C"], triaged=True)
        st_und["subskills"][0].update({"level": 4, "lastCheckedDate": today})
        st_und["subskills"][1].update({"level": 0, "deferred": True})
        st_und["subskills"][2].update({"level": 4, "lastCheckedDate": "2026-12-20"})
        self.write_state("T_MAIN1", st_und)
        rep3 = self.run_json(["pick", "--vault", str(self.vault), "--count", "1", "--today", today, "--json"])
        self.assertEqual(rep3["picked"][0]["mode"], "undefer_read")
        self.assertEqual(rep3["picked"][0]["focusSubskill"]["id"], "SS2")

        st_cd = si.bootstrap_state("T_MAIN1", "05_Study/T_MAIN1.md", "主线一", ["A", "B", "C"], triaged=True)
        st_cd["subskills"][0].update({"level": 2, "lastCheckedDate": today})
        st_cd["subskills"][1].update({"level": 4, "lastCheckedDate": "2026-12-20"})
        st_cd["subskills"][2].update({"level": 4, "lastCheckedDate": "2026-12-20"})
        self.write_state("T_MAIN1", st_cd)
        rep4 = self.run_json(["pick", "--vault", str(self.vault), "--count", "1", "--today", today, "--json"])
        self.assertEqual(rep4["picked"][0]["mode"], "cooldown")
        self.assertIsNone(rep4["picked"][0]["focusSubskill"])

    def test_pick_and_due_midnight_boundary_and_tz_offset(self):
        self.write_queue([make_queue_item("05_Study/T_MAIN1.md", "p1", priority=8, next_review="2026-12-20T04:00:00.000Z")])
        inc = self.tmp_json({"subskills": [{"id": "SS1", "level": 1}]})
        rec = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "T_MAIN1",
            "--input", str(inc), "--triaged", "--today", "2026-12-26", "--json",
        ])
        self.assertEqual(rec["intervalDays"], 1)
        self.assertEqual(rec["scheduleDate"], "2026-12-27")

        pick_same = self.run_json(["pick", "--vault", str(self.vault), "--count", "3", "--today", "2026-12-26", "--json"])
        self.assertEqual(pick_same["picked"], [])
        due_same = self.run_json(["due", "--vault", str(self.vault), "--as-of", "2026-12-26", "--json"])
        self.assertFalse(due_same["items"][0]["isDue"])

        pick_next = self.run_json(["pick", "--vault", str(self.vault), "--count", "3", "--today", "2026-12-27", "--json"])
        self.assertEqual([x["topicId"] for x in pick_next["picked"]], ["T_MAIN1"])
        due_next = self.run_json(["due", "--vault", str(self.vault), "--as-of", "2026-12-27", "--json"])
        self.assertTrue(due_next["items"][0]["isDue"])

        local_tz = datetime.now().astimezone().tzinfo
        late_local = datetime(2026, 12, 26, 23, 59, 59, tzinfo=local_tz).isoformat()
        mid_local = datetime(2026, 12, 27, 0, 0, 0, tzinfo=local_tz).isoformat()
        self.write_queue([
            make_queue_item("05_Study/T_MAIN1.md", "p-late", priority=8, next_review=late_local),
            make_queue_item("05_Study/T_MAIN2.md", "p-mid", priority=8, next_review=mid_local),
        ])
        pick_tz = self.run_json(["pick", "--vault", str(self.vault), "--count", "3", "--today", "2026-12-26", "--json"])
        self.assertEqual([x["topicId"] for x in pick_tz["picked"]], ["T_MAIN1"])
        due_tz = self.run_json(["due", "--vault", str(self.vault), "--as-of", "2026-12-26", "--json"])
        by_id = {it["topicId"]: it["isDue"] for it in due_tz["items"]}
        self.assertTrue(by_id["T_MAIN1"])
        self.assertFalse(by_id["T_MAIN2"])

    def test_pick_routes_due_s3_by_substage_not_stale_stage(self):
        stale_s2 = si.bootstrap_state("T_MAIN1", "05_Study/T_MAIN1.md", "主线一", ["A", "B", "C"], triaged=True)
        stale_s2["subskills"][0]["level"] = 4
        stale_s2["subskills"][1]["level"] = 2
        stale_s2["subskills"][2]["level"] = 4
        stale_s2["stage"] = "S3"
        self.write_state("T_MAIN1", stale_s2)

        stale_s3 = si.bootstrap_state("T_MAIN2", "05_Study/T_MAIN2.md", "主线二", ["A", "B", "C"], triaged=True)
        for s in stale_s3["subskills"]:
            s["level"] = 4
        stale_s3["stage"] = "S2"
        self.write_state("T_MAIN2", stale_s3)

        self.write_queue([
            make_queue_item("05_Study/T_MAIN1.md", "p1", priority=8, next_review="2026-12-20T04:00:00.000Z"),
            make_queue_item("05_Study/T_MAIN2.md", "p2", priority=8, next_review="2026-12-20T04:00:00.000Z"),
        ])
        rep = self.run_json(["pick", "--vault", str(self.vault), "--count", "3", "--today", "2026-12-26", "--json"])
        self.assertEqual([x["topicId"] for x in rep["picked"]], ["T_MAIN1"])
        self.assertEqual([x["topicId"] for x in rep["dueS3"]], ["T_MAIN2"])


class TestTriage(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_topic("S26Q4_300", tagged_topic_content("分拣测试", ["Area/测试"], h2s=["主张甲", "主张乙", "主张丙"]))
        self.write_queue([
            make_queue_item("05_Study/S26Q4_300.md", "tr-1", priority=6, next_review="2026-12-20T04:00:00.000Z", interval=3)
        ])

    def test_triage_dry_run_then_defer_by_id_and_title_and_undefer(self):
        q_before = self.queue_path.read_text(encoding="utf-8")
        dry = self.run_json([
            "triage", "--vault", str(self.vault), "--topic", "S26Q4_300", "--defer", "SS2,主张丙", "--dry-run", "--json",
        ])
        self.assertTrue(dry["commit"]["dryRun"])
        self.assertFalse(self.state_path("S26Q4_300").exists())
        self.assertEqual(self.queue_path.read_text(encoding="utf-8"), q_before)

        rep = self.run_json([
            "triage", "--vault", str(self.vault), "--topic", "S26Q4_300", "--defer", "SS2,主张丙", "--json",
        ])
        self.assertTrue(rep["bootstrapped"])
        self.assertTrue(rep["triaged"])
        self.assertEqual(rep["subStage"], "S2b")
        self.assertEqual(rep["deferredCount"], 2)
        item = self.read_queue()["items"][0]
        self.assertEqual(item["title"], "[S2 · 读0/3 · 通0/3 · 延2] S26Q4_300 分拣测试")
        self.assertEqual(item["priority"], 6)
        self.assertEqual(item["nextReviewAt"], "2026-12-20T04:00:00.000Z")
        self.assertEqual(item["intervalDays"], 3)
        self.assertEqual(item["deferCount"], 0)

        rep2 = self.run_json([
            "triage", "--vault", str(self.vault), "--topic", "S26Q4_300", "--undefer", "主张丙", "--json",
        ])
        self.assertEqual(rep2["deferredCount"], 1)
        self.assertEqual(self.read_queue()["items"][0]["title"], "[S2 · 读0/3 · 通0/3 · 延1] S26Q4_300 分拣测试")

    def test_triage_rejects_unknown_and_overlap(self):
        code, _, err = self.run_main([
            "triage", "--vault", str(self.vault), "--topic", "S26Q4_300", "--defer", "NO_SUCH_H2",
        ])
        self.assertEqual(code, 1)
        self.assertIn("not found", err)
        code2, _, err2 = self.run_main([
            "triage", "--vault", str(self.vault), "--topic", "S26Q4_300", "--defer", "SS2", "--undefer", "主张乙",
        ])
        self.assertEqual(code2, 1)
        self.assertIn("both deferred and undeferred", err2)


class TestRecordBatch(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_topic("B1", tagged_topic_content("批题一", ["Area/测试"], h2s=["主张甲", "主张乙"]))
        self.write_topic("B2", tagged_topic_content("批题二", ["Area/测试"], h2s=["主张甲", "主张乙"]))
        self.write_queue([
            make_queue_item("05_Study/B1.md", "bp1", priority=8, next_review="2026-12-20T04:00:00.000Z"),
            make_queue_item("05_Study/B2.md", "bp2", priority=5, next_review="2026-12-20T04:00:00.000Z"),
        ])

    def test_record_batch_preflight_failure_writes_nothing(self):
        q_before = self.queue_path.read_text(encoding="utf-8")
        batch_file = self.tmp_json({
            "entries": [
                {"topic": "B1", "triaged": True, "subskills": [{"id": "SS1", "level": 1}], "summary": "ok"},
                {"topic": "B2", "triaged": True, "subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]},
            ]
        })
        code, _, err = self.run_main([
            "record-batch", "--vault", str(self.vault), "--input", str(batch_file), "--today", "2026-12-26",
        ])
        self.assertEqual(code, 1)
        self.assertIn("Batch preflight failed", err)
        self.assertIn("B2", err)
        self.assertFalse(self.state_path("B1").exists())
        self.assertFalse(self.state_path("B2").exists())
        self.assertEqual(self.queue_path.read_text(encoding="utf-8"), q_before)

    def test_record_batch_single_sync_batch_and_semantic_separation(self):
        today = oracle_today_date_key()
        expected_skip_date = oracle_date_add_days(today, 2)
        batch_file = self.tmp_json({
            "entries": [
                {
                    "topic": "B1",
                    "triaged": True,
                    "defer": ["SS2"],
                    "subskills": [{"id": "SS1", "level": 1}],
                    "summary": "初读 SS1",
                },
                {"topic": "B2", "skipped": True, "summary": "跳过"},
            ]
        })
        rep = self.run_json([
            "record-batch", "--vault", str(self.vault), "--input", str(batch_file),
            "--today", today, "--json",
        ])
        self.assertEqual(rep["entryCount"], 2)
        self.assertEqual(rep["uniqueTopicCount"], 2)

        batch_calls = [c for c in self.read_cli_calls() if c["argv"][0] == "sync-batch"]
        self.assertEqual(len(batch_calls), 1)

        st1 = json.loads(self.state_path("B1").read_text(encoding="utf-8"))
        self.assertEqual(st1["subskills"][0]["level"], 1)
        self.assertTrue(st1["subskills"][1]["deferred"])
        self.assertEqual(st1["history"][0]["summary"], "初读 SS1")

        st2 = json.loads(self.state_path("B2").read_text(encoding="utf-8"))
        self.assertTrue(st2["history"][0]["skipped"])
        p1, p2 = self.read_queue()["items"]
        self.assertEqual(p1["title"], "[S2 · 读1/2 · 通0/2 · 延1] B1 批题一")
        self.assertEqual(p1["intervalDays"], 1)
        self.assertEqual(p1["priority"], 8)
        self.assertEqual(p1["deferCount"], 0)
        self.assertEqual(p2["intervalDays"], 2)
        self.assertEqual(p2["nextReviewAt"], expected_skip_date)
        self.assertEqual(p2["priority"], 5)
        self.assertEqual(p2["deferCount"], 1)

    def test_record_batch_same_topic_double_entry_uses_state_cache(self):
        q_before = self.queue_path.read_text(encoding="utf-8")
        batch_file = self.tmp_json({
            "entries": [
                {"topic": "B1", "triaged": True, "subskills": [{"id": "SS1", "level": 1}]},
                {"topic": "B1", "subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]},
            ]
        })
        code, _, err = self.run_main([
            "record-batch", "--vault", str(self.vault), "--input", str(batch_file), "--today", "2026-12-26",
        ])
        self.assertEqual(code, 1)
        self.assertIn("entries[1]", err)
        self.assertIn("cross-day L4 guard", err)
        self.assertFalse(self.state_path("B1").exists())
        self.assertEqual(self.queue_path.read_text(encoding="utf-8"), q_before)

    def test_record_batch_rejects_empty_action_entry(self):
        q_before = self.queue_path.read_text(encoding="utf-8")
        for bad_entry in ({"topic": "B1"}, {"topic": "B1", "subskills": [], "defer": "  "}):
            batch_file = self.tmp_json({"entries": [bad_entry]})
            code, _, err = self.run_main([
                "record-batch", "--vault", str(self.vault), "--input", str(batch_file), "--today", "2026-12-26",
            ])
            self.assertEqual(code, 1)
            self.assertIn("Empty action entry", err)
        self.assertFalse(self.state_path("B1").exists())
        self.assertEqual(self.queue_path.read_text(encoding="utf-8"), q_before)


class TestQueueAndPickAll(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.guides_dir = self.vault / "07_Resource" / "Personal"
        self.guides_dir.mkdir(parents=True, exist_ok=True)
        self.write_project("P99_Demo", tags=["doing", "Area/设施规划"], aliases=["#Project/示例项目甲"])

        self.write_topic("S1", tagged_topic_content("课题主线一", ["Project/示例项目甲", "Area/设施规划"]))
        self.write_topic("S2", tagged_topic_content("课题主线二", ["Project/示例项目甲", "Area/设施规划"]))
        self.write_topic("S3", tagged_topic_content("课题树突A", ["Project/P99", "Area/认知科学"]))
        self.write_topic("S4", tagged_topic_content("课题主线四", ["Project/示例项目甲", "Area/设施规划"]))
        self.write_topic("S5", tagged_topic_content("课题树突B", ["Project/P88", "Area/运筹优化"]))
        self.write_topic("S_S3", tagged_topic_content("压测题", ["Project/示例项目甲", "Area/设施规划"]))
        self.write_topic("S_STUB", tagged_topic_content("雏形题", ["Area/设施规划"], status="雏形"))
        self.write_topic("S_FUT", tagged_topic_content("未来题", ["Area/设施规划"]))

        s3 = si.bootstrap_state("S_S3", "05_Study/S_S3.md", "压测题", ["主张甲", "主张乙", "主张丙"], triaged=True)
        for s in s3["subskills"]:
            s["level"] = 4
        s3["stage"] = "S3"
        s3["subStage"] = "S3"
        self.write_state("S_S3", s3)

        active_guide = (
            "---\n"
            "guide_format: bridge\n"
            "projects:\n"
            "  - P99_Demo\n"
            "areas:\n"
            "  - Area/工作研究\n"
            "tags:\n"
            "  - Project/额外项目\n"
            "  - Area/设施规划\n"
            "status: active\n"
            "---\n"
            "### 2.1 冷启动底座\n"
            "- **10 · Boysen (2008)** 只看 Sec. 2.2 ^IR-base0001\n"
            "### 2.2 白天卡点队列\n"
            "- **2026-12-20｜待补读**：工时模型分型卡点 ^IR-snag0001\n"
            "    - 结论：待拆解\n"
            "    - 落点：待回流 P99_Demo\n"
            "    - 子项三\n"
            "    - 子项四\n"
            "    - 子项五\n"
            "    - 子项六\n"
            "    - 子项七（超出6行截断）\n"
            "- 下一条不该被截取\n"
        )
        (self.guides_dir / "G_Active.md").write_text(active_guide, encoding="utf-8")
        (self.guides_dir / "G_Dormant.md").write_text(active_guide.replace("status: active", "status: dormant"), encoding="utf-8")
        (self.guides_dir / "G_Archived.md").write_text(active_guide.replace("status: active", "status: archived"), encoding="utf-8")

        self.write_queue([
            make_queue_item("05_Study/S1.md", "sp1", priority=8, next_review="2026-12-20T04:00:00.000Z"),
            make_queue_item("05_Study/S2.md", "sp2", priority=8, next_review="2026-12-21T04:00:00.000Z"),
            make_queue_item("05_Study/S3.md", "sp3", priority=5, next_review="2026-12-20T04:00:00.000Z"),
            make_queue_item("05_Study/S4.md", "sp4", priority=8, next_review="2026-12-22T04:00:00.000Z"),
            make_queue_item("05_Study/S5.md", "sp5", priority=4, next_review="2026-12-20T04:00:00.000Z"),
            make_queue_item("05_Study/S_S3.md", "sp6", priority=9, next_review="2026-12-20T04:00:00.000Z"),
            make_queue_item("05_Study/S_STUB.md", "sp7", priority=10, next_review="2026-12-20T04:00:00.000Z"),
            make_queue_item("05_Study/S_FUT.md", "sp8", priority=10, next_review="2026-12-30T04:00:00.000Z"),
            make_guide_item("07_Resource/Personal/G_Active.md", "gp-snag", "IR-snag0001", title="[卡点] 工时模型分型", kind="snag", priority=7, next_review="2026-12-20T04:00:00.000Z"),
            make_guide_item("07_Resource/Personal/G_Active.md", "gp-base", "IR-base0001", title="[底座] Boysen 2008", kind="base", priority=5, next_review="2026-12-21T04:00:00.000Z"),
            make_guide_item("07_Resource/Personal/G_Active.md", "gp-done", "IR-done0001", title="[卡点] 已完成", kind="snag", status="done", priority=9, next_review="2026-12-20T04:00:00.000Z"),
            make_guide_item("07_Resource/Personal/G_Active.md", "gp-dorm", "IR-dorm0001", title="[底座] 休眠2099", kind="base", priority=9, next_review="2099-01-01T00:00:00.000Z"),
            make_guide_item("07_Resource/Personal/G_Active.md", "gp-fut", "IR-fut0001", title="[卡点] 未到期", kind="snag", priority=9, next_review="2026-12-30T04:00:00.000Z"),
            make_guide_item("07_Resource/Personal/G_Dormant.md", "gp-g-dorm", "IR-snag0001", title="[卡点] 休眠指引", kind="snag", priority=9, next_review="2026-12-20T04:00:00.000Z"),
            make_guide_item("07_Resource/Personal/G_Archived.md", "gp-g-arch", "IR-snag0001", title="[底座] 归档指引", kind="base", priority=9, next_review="2026-12-20T04:00:00.000Z"),
        ])

    def test_queue_merges_study_and_guide_no_cap_and_periodic_dendrite(self):
        q_before = self.queue_path.read_text(encoding="utf-8")
        rep = self.run_json(["queue", "--vault", str(self.vault), "--today", "2026-12-26", "--json"])
        self.assertEqual(self.queue_path.read_text(encoding="utf-8"), q_before)
        self.assertFalse(self.state_path("S1").exists())

        self.assertEqual(rep["deckFilter"], "all")
        self.assertEqual(rep["dueStudyS2Count"], 5)
        self.assertEqual(rep["dueGuideCount"], 2)
        self.assertEqual(rep["totalDueCount"], 7)
        self.assertEqual(rep["excludedCount"], 0)
        self.assertEqual(rep["dueS3Count"], 1)
        self.assertEqual([x["topicId"] for x in rep["dueS3"]], ["S_S3"])
        self.assertEqual(len(rep["items"]), 7)

        ids = [it["itemId"] for it in rep["items"]]
        slots = [it["slot"] for it in rep["items"]]
        self.assertEqual([it["order"] for it in rep["items"]], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(slots, ["main", "main", "dendrite", "main", "main", "dendrite", "main"])
        self.assertEqual(ids[:2], ["S1", "S2"])
        self.assertEqual(ids[2], "S3")
        self.assertFalse(rep["items"][2]["dendriteFallback"])
        self.assertEqual(ids[3:5], ["S4", "IR-snag0001"])
        self.assertEqual(ids[5], "S5")
        self.assertFalse(rep["items"][5]["dendriteFallback"])
        self.assertEqual(ids[6], "IR-base0001")

        snag = next(it for it in rep["items"] if it["itemId"] == "IR-snag0001")
        self.assertEqual(snag["kind"], "reading_guide")
        self.assertEqual(snag["deck"], "orca-ir-queue")
        self.assertEqual(snag["mode"], "guide_snag")
        self.assertEqual(snag["blockId"], "IR-snag0001")
        self.assertEqual(snag["guideStatus"], "active")
        self.assertEqual(snag["projectTags"], ["P99_Demo", "Project/额外项目"])
        self.assertEqual(snag["areaTags"], ["Area/工作研究", "Area/设施规划"])
        excerpt_lines = snag["blockExcerpt"].splitlines()
        self.assertEqual(len(excerpt_lines), 6)
        self.assertIn("工时模型分型卡点", excerpt_lines[0])
        self.assertNotIn("超出6行截断", snag["blockExcerpt"])
        self.assertNotIn("下一条不该被截取", snag["blockExcerpt"])

        s1 = rep["items"][0]
        self.assertEqual(s1["kind"], "study_s2")
        self.assertEqual(s1["deck"], "orca-ir-queue")
        self.assertEqual(s1["itemId"], "S1")
        self.assertEqual(s1["mode"], "triage_and_read")

        code, out, err = self.run_main(["queue", "--vault", str(self.vault), "--today", "2026-12-26"])
        self.assertEqual(code, 0, msg=err)
        self.assertIn("[主线]", out)
        self.assertIn("[树突]", out)
        self.assertIn("S_S3", out)

    def test_queue_deck_filter_exclude_and_limit(self):
        study_only = self.run_json([
            "queue", "--vault", str(self.vault), "--today", "2026-12-26", "--deck", "study", "--json",
        ])
        self.assertEqual(study_only["dueStudyS2Count"], 5)
        self.assertEqual(study_only["dueGuideCount"], 0)
        self.assertTrue(all(it["kind"] == "study_s2" for it in study_only["items"]))

        guide_only = self.run_json([
            "queue", "--vault", str(self.vault), "--today", "2026-12-26", "--deck", "guide", "--json",
        ])
        self.assertEqual(guide_only["dueStudyS2Count"], 0)
        self.assertEqual(guide_only["dueGuideCount"], 2)
        self.assertEqual(guide_only["dueS3"], [])
        self.assertEqual([it["itemId"] for it in guide_only["items"]], ["IR-snag0001", "IR-base0001"])

        excluded = self.run_json([
            "queue", "--vault", str(self.vault), "--today", "2026-12-26",
            "--exclude", "s1,^ir-snag0001", "--exclude", "gp-base", "--json",
        ])
        self.assertEqual(excluded["excludedCount"], 3)
        self.assertEqual({it["itemId"] for it in excluded["items"]}, {"S2", "S3", "S4", "S5"})

        limited = self.run_json([
            "queue", "--vault", str(self.vault), "--today", "2026-12-26", "--limit", "4", "--json",
        ])
        self.assertEqual(len(limited["items"]), 4)
        self.assertEqual(limited["totalDueCount"], 7)

        code, _, err = self.run_main(["queue", "--vault", str(self.vault), "--limit", "0"])
        self.assertEqual(code, 1)
        self.assertIn("--limit must be >= 1", err)

    def test_queue_without_guide_items(self):
        study_only_items = [it for it in self.read_queue()["items"] if it["sourceKind"] == "study"]
        self.write_queue(study_only_items)
        rep = self.run_json(["queue", "--vault", str(self.vault), "--today", "2026-12-26", "--json"])
        self.assertEqual(rep["dueGuideCount"], 0)
        self.assertEqual(rep["dueStudyS2Count"], 5)
        self.assertEqual(len(rep["items"]), 5)

    def test_pick_all_returns_full_interleaved_study_list(self):
        rep_all = self.run_json(["pick", "--vault", str(self.vault), "--all", "--today", "2026-12-26", "--json"])
        self.assertTrue(rep_all["all"])
        self.assertEqual(len(rep_all["picked"]), 5)
        self.assertEqual([x["slot"] for x in rep_all["picked"]], ["main", "main", "dendrite", "main", "main"])
        self.assertEqual([x["topicId"] for x in rep_all["picked"]], ["S1", "S2", "S3", "S4", "S5"])

        rep_default = self.run_json(["pick", "--vault", str(self.vault), "--today", "2026-12-26", "--json"])
        self.assertFalse(rep_default["all"])
        self.assertEqual(len(rep_default["picked"]), 3)


# ---------------------------------------------------------------------------
# Migrate-split
# ---------------------------------------------------------------------------


class TestMigrateSplit(SocraticIrTestCase):
    def _make_split_md(self, title: str, tags, h2_entries, status: str = "生长中") -> str:
        tag_lines = "\n".join(f"  - {t}" for t in tags)
        body_parts = []
        fn_parts = []
        fn_idx = 1
        for h2, mn_uuid in h2_entries:
            if mn_uuid:
                body_parts.append(f"## {h2}\n\n正文 [^{fn_idx}]。\n")
                fn_parts.append(f"[^{fn_idx}]: [卡{fn_idx}](marginnote4app://note/{mn_uuid})")
                fn_idx += 1
            else:
                body_parts.append(f"## {h2}\n\n正文。\n")
        body = "\n".join(body_parts)
        fns = ("\n" + "\n".join(fn_parts) + "\n") if fn_parts else ""
        return (
            "---\n"
            "tags:\n"
            f"{tag_lines}\n"
            f"状态: {status}\n"
            "---\n"
            f"# {title}\n\n"
            f"{body}\n"
            "## 开放问题\n\n"
            "- 一条开放问题。\n"
            f"{fns}"
        )

    def test_migrate_split_lossless_transfer_and_export_priorities(self):
        uuid_a = "AAAAAAAA-1111-2222-3333-444444444444"
        uuid_b = "BBBBBBBB-1111-2222-3333-444444444444"
        uuid_c = "CCCCCCCC-1111-2222-3333-444444444444"
        uuid_d = "DDDDDDDD-1111-2222-3333-444444444444"

        self.write_project("P26_9", tags=["doing", "Area/测试"], aliases=["#Project/活跃拆题"])
        self.write_topic("S26Q4_055", self._make_split_md("主课题", ["Area/测试"], [("主张甲留存", uuid_a), ("主张丁原地改写", uuid_d)]))
        self.write_topic("S26Q4_065", self._make_split_md("新课题L4全通", ["UnrelatedTag"], [("主张乙无损迁出", uuid_b)]))
        self.write_topic("S26Q4_066", self._make_split_md("新课题混合", ["Project/活跃拆题"], [("主张丙重写", uuid_c), ("主张戊延后迁出", None), ("新增主张己", None)]))

        source_state = {
            "schemaVersion": 3,
            "topicId": "S26Q4_055",
            "relPath": "05_Study/S26Q4_055.md",
            "title": "主课题",
            "stage": "S2",
            "subStage": "S2b",
            "triaged": True,
            "overallLevel": 2,
            "overallPercent": 60,
            "graduated": False,
            "graduatedAt": None,
            "updatedAt": "2026-12-25T10:00:00.000Z",
            "lastSessionAt": "2026-12-25T10:00:00.000Z",
            "nextFocus": ["SS3"],
            "mnFlashcardQueue": [{"id": "fc-keep"}],
            "history": [{"at": "2026-12-25T10:00:00.000Z", "kind": "probe"}],
            "subskills": [
                {"id": "SS1", "h2": "主张甲留存", "level": 4, "independentChecks": 2, "unpromptedRecallPassed": True, "deferred": False, "readAt": "2026-12-20T01:00:00.000Z", "lastCheckedAt": "2026-12-25T09:00:00.000Z", "lastCheckedDate": "2026-12-25", "passedAt": "2026-12-25T09:00:00.000Z", "misconceptions": [], "nextProbe": ""},
                {"id": "SS2", "h2": "主张乙旧名", "level": 4, "independentChecks": 3, "unpromptedRecallPassed": True, "deferred": False, "readAt": "2026-12-19T01:00:00.000Z", "lastCheckedAt": "2026-12-24T08:00:00.000Z", "lastCheckedDate": "2026-12-24", "passedAt": "2026-12-24T08:00:00.000Z", "misconceptions": ["边界易混"], "nextProbe": "反例检验", "evidence": "note-b-history"},
                {"id": "SS3", "h2": "主张丙旧名", "level": 3, "independentChecks": 1, "unpromptedRecallPassed": False, "deferred": False, "readAt": "2026-12-21T01:00:00.000Z", "lastCheckedAt": "2026-12-25T09:30:00.000Z", "lastCheckedDate": "2026-12-25", "passedAt": None, "misconceptions": [], "nextProbe": ""},
                {"id": "SS4", "h2": "主张丁原地改写", "level": 4, "independentChecks": 2, "unpromptedRecallPassed": True, "deferred": False, "readAt": "2026-12-20T01:00:00.000Z", "lastCheckedAt": "2026-12-24T09:00:00.000Z", "lastCheckedDate": "2026-12-24", "passedAt": "2026-12-24T09:00:00.000Z", "misconceptions": [], "nextProbe": ""},
                {"id": "SS5", "h2": "主张戊旧名", "level": 2, "independentChecks": 1, "unpromptedRecallPassed": False, "deferred": True, "readAt": "2026-12-22T01:00:00.000Z", "lastCheckedAt": "2026-12-23T09:00:00.000Z", "lastCheckedDate": "2026-12-23", "passedAt": None, "misconceptions": ["概念混淆"], "nextProbe": "重述条件", "notes": "保留附注"},
            ],
        }
        self.write_state("S26Q4_055", source_state)
        self.write_queue([make_queue_item("05_Study/S26Q4_055.md", "p055", priority=8, next_review="2026-12-28T00:00:00.000Z")])

        manifest_path = self.tmp_json({
            "schemaVersion": 1,
            "sourceTopic": "S26Q4_055",
            "targetTopics": ["S26Q4_055", "S26Q4_065", "S26Q4_066"],
            "ownerApprovalRef": "chat:test@2026-12-27",
            "h2Moves": [
                {"fromTopic": "S26Q4_055", "oldH2": "主张乙旧名", "toTopic": "S26Q4_065", "newH2": "主张乙无损迁出", "rewritten": False},
                {"fromTopic": "S26Q4_055", "oldH2": "主张丙旧名", "toTopic": "S26Q4_066", "newH2": "主张丙重写", "rewritten": True},
                {"fromTopic": "S26Q4_055", "oldH2": "主张丁原地改写", "toTopic": "S26Q4_055", "newH2": "主张丁原地改写", "rewritten": True},
                {"fromTopic": "S26Q4_055", "oldH2": "主张戊旧名", "toTopic": "S26Q4_066", "newH2": "主张戊延后迁出", "rewritten": False},
            ],
            "fileLinkOverrides": [],
            "explicitlyDroppedMnIds": [],
        })

        rep = self.run_json([
            "migrate-split", "--vault", str(self.vault),
            "--manifest", str(manifest_path), "--today", "2026-12-27", "--json",
        ])
        self.assertTrue(rep["sourceHadState"])
        self.assertEqual(rep["sourceBusinessPriority"], 8)
        self.assertEqual(rep["totals"]["preservedH2Count"], 3)
        self.assertEqual(rep["totals"]["rewrittenResetH2Count"], 2)
        self.assertEqual(rep["totals"]["initializedL0H2Count"], 1)
        self.assertEqual(rep["totals"]["resetToL0H2Count"], 3)
        self.assertEqual(rep["warnings"], [])

        st55 = json.loads(self.state_path("S26Q4_055").read_text(encoding="utf-8"))
        self.assertEqual([s["id"] for s in st55["subskills"]], ["SS1", "SS2"])
        self.assertEqual(st55["subskills"][0]["level"], 4)
        self.assertEqual(st55["subskills"][1]["level"], 0)
        self.assertEqual(st55["mnFlashcardQueue"], [{"id": "fc-keep"}])

        st65 = json.loads(self.state_path("S26Q4_065").read_text(encoding="utf-8"))
        self.assertEqual(st65["subskills"][0]["level"], 4)
        self.assertEqual(st65["subskills"][0]["evidence"], "note-b-history")
        self.assertEqual(st65["stage"], "S3")

        st66 = json.loads(self.state_path("S26Q4_066").read_text(encoding="utf-8"))
        self.assertEqual(st66["subskills"][0]["level"], 0)
        self.assertEqual(st66["subskills"][1]["level"], 2)
        self.assertTrue(st66["subskills"][1]["deferred"])
        self.assertEqual(st66["subskills"][1]["notes"], "保留附注")
        self.assertEqual(st66["subskills"][2]["level"], 0)

        by_path = {it["sourcePath"]: it for it in self.read_queue()["items"]}
        self.assertEqual(len(by_path), 3)
        self.assertEqual(by_path["05_Study/S26Q4_065.md"]["priority"], 8)
        self.assertEqual(by_path["05_Study/S26Q4_065.md"]["intervalDays"], 7)
        self.assertEqual(by_path["05_Study/S26Q4_065.md"]["nextReviewAt"], oracle_local_day_start_utc_iso("2027-01-03"))
        self.assertTrue(by_path["05_Study/S26Q4_065.md"]["title"].startswith("[L4/5 · S3 待压测]"))
        self.assertEqual(by_path["05_Study/S26Q4_065.md"]["deferCount"], 0)
        self.assertEqual(by_path["05_Study/S26Q4_066.md"]["priority"], 8)
        self.assertIn("读1/3 · 通0/3 · 延1", by_path["05_Study/S26Q4_066.md"]["title"])

        exp = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        active_by_id = {t["topicId"]: t for t in exp["activeTopics"]}
        self.assertIn(uuid_a, active_by_id["S26Q4_055"]["releasedNoteIds"])
        self.assertNotIn(uuid_b, active_by_id["S26Q4_055"]["releasedNoteIds"])
        self.assertNotIn(uuid_d, active_by_id["S26Q4_055"]["releasedNoteIds"])
        self.assertIn(uuid_b, active_by_id["S26Q4_065"]["releasedNoteIds"])
        self.assertEqual(active_by_id["S26Q4_065"]["businessPriority"], 8)
        self.assertEqual(active_by_id["S26Q4_066"]["releasedNoteIds"], [])

    def test_migrate_split_priority_floor_and_existing_target_priority(self):
        self.write_project("P26_9", tags=["doing", "Area/测试"], aliases=["#Project/高优"])
        self.write_topic("S_SRC", self._make_split_md("源题", ["Area/测试"], [("保留甲", None)]))
        self.write_topic("S_HIGH", self._make_split_md("高优新题", ["Project/高优"], [("迁入乙", None)]))
        self.write_topic("S_EXIST", self._make_split_md("已有状态题", ["Area/测试"], [("原乙", None), ("迁入丙", None)]))

        src_state = si.bootstrap_state("S_SRC", "05_Study/S_SRC.md", "源题", ["保留甲", "乙", "丙"], triaged=True)
        for s in src_state["subskills"]:
            s["level"] = 4
            s["passedAt"] = "2026-12-20T00:00:00.000Z"
            s["unpromptedRecallPassed"] = True
        self.write_state("S_SRC", src_state)

        exist_state = si.bootstrap_state("S_EXIST", "05_Study/S_EXIST.md", "已有状态题", ["原乙"], triaged=True)
        exist_state["subskills"][0]["level"] = 2
        self.write_state("S_EXIST", exist_state)

        self.write_queue([
            make_queue_item("05_Study/S_SRC.md", "psrc", priority=5, next_review="2026-12-28T00:00:00.000Z"),
            make_queue_item("05_Study/S_EXIST.md", "pexist", priority=6, next_review="2026-12-29T00:00:00.000Z"),
        ])

        manifest = self.tmp_json({
            "schemaVersion": 1,
            "sourceTopic": "S_SRC",
            "targetTopics": ["S_SRC", "S_HIGH", "S_EXIST"],
            "h2Moves": [
                {"fromTopic": "S_SRC", "oldH2": "乙", "toTopic": "S_HIGH", "newH2": "迁入乙", "rewritten": False},
                {"fromTopic": "S_SRC", "oldH2": "丙", "toTopic": "S_EXIST", "newH2": "迁入丙", "rewritten": False},
            ],
        })
        self.run_json([
            "migrate-split", "--vault", str(self.vault),
            "--manifest", str(manifest), "--today", "2026-12-27", "--json",
        ])
        by_path = {it["sourcePath"]: it for it in self.read_queue()["items"]}
        self.assertEqual(by_path["05_Study/S_HIGH.md"]["priority"], 8)
        self.assertEqual(by_path["05_Study/S_HIGH.md"]["intervalDays"], 7)
        self.assertEqual(by_path["05_Study/S_EXIST.md"]["priority"], 6)
        self.assertEqual(by_path["05_Study/S_SRC.md"]["intervalDays"], 7)
        self.assertTrue(by_path["05_Study/S_SRC.md"]["title"].startswith("[L4/5 · S3 待压测]"))

    def test_migrate_split_graceful_degradation_without_source_state_and_prefix_resolution(self):
        self.write_project("P26_1", tags=["doing", "Area/测试"], aliases=["#Project/项目A"])
        self.write_topic("S26Q4_055 某长标题", self._make_split_md("某长标题", ["Area/测试"], [("甲", None)]))
        self.write_topic("S26Q4_065 拆出新题", self._make_split_md("拆出新题", ["Project/项目A"], [("乙", None)]))
        self.write_queue([make_queue_item("05_Study/S26Q4_055 某长标题.md", "p55", priority=5, next_review="2026-12-28T00:00:00.000Z")])

        manifest = self.tmp_json({
            "schemaVersion": 1,
            "sourceTopic": "S26Q4_055",
            "targetTopics": ["S26Q4_055", "S26Q4_065"],
            "h2Moves": [{"fromTopic": "S26Q4_055", "oldH2": "乙", "toTopic": "S26Q4_065", "newH2": "乙", "rewritten": False}],
        })
        rep = self.run_json([
            "migrate-split", "--vault", str(self.vault), "--manifest", str(manifest), "--today", "2026-12-27", "--json",
        ])
        self.assertFalse(rep["sourceHadState"])
        self.assertEqual(rep["sourceResolvedId"], "S26Q4_055 某长标题")
        self.assertEqual(rep["totals"]["preservedH2Count"], 0)
        self.assertEqual(rep["totals"]["initializedL0H2Count"], 2)
        by_path = {it["sourcePath"]: it for it in self.read_queue()["items"]}
        self.assertEqual(by_path["05_Study/S26Q4_065 拆出新题.md"]["priority"], 8)
        self.assertEqual(by_path["05_Study/S26Q4_055 某长标题.md"]["priority"], 5)

    def test_migrate_split_source_omitted_from_targets_and_dry_run_and_invalid_manifest(self):
        self.write_topic("S_OLD", self._make_split_md("旧题", ["Area/测试"], [("甲", None)]))
        self.write_topic("S_NEW", self._make_split_md("新题", ["Area/测试"], [("甲", None)]))
        old_state = si.bootstrap_state("S_OLD", "05_Study/S_OLD.md", "旧题", ["甲"], triaged=True)
        old_state["subskills"][0]["level"] = 4
        old_state["subskills"][0]["passedAt"] = "2026-12-20T00:00:00.000Z"
        self.write_state("S_OLD", old_state)
        self.write_queue([make_queue_item("05_Study/S_OLD.md", "pold", priority=7)])

        manifest = self.tmp_json({
            "schemaVersion": 1,
            "sourceTopic": "S_OLD",
            "targetTopics": ["S_NEW"],
            "h2Moves": [{"fromTopic": "S_OLD", "oldH2": "甲", "toTopic": "S_NEW", "newH2": "甲", "rewritten": False}],
        })
        dry = self.run_json([
            "migrate-split", "--vault", str(self.vault), "--manifest", str(manifest), "--dry-run", "--json",
        ])
        self.assertTrue(dry["commit"]["dryRun"])
        self.assertFalse(self.state_path("S_NEW").exists())

        rep = self.run_json([
            "migrate-split", "--vault", str(self.vault), "--manifest", str(manifest), "--json",
        ])
        self.assertEqual(rep["totals"]["preservedH2Count"], 1)
        st_new = json.loads(self.state_path("S_NEW").read_text(encoding="utf-8"))
        self.assertEqual(st_new["subskills"][0]["level"], 4)

        bad = self.tmp_json({"schemaVersion": 2, "sourceTopic": "S_OLD", "targetTopics": ["S_NEW"], "h2Moves": []})
        code, _, err = self.run_main(["migrate-split", "--vault", str(self.vault), "--manifest", str(bad)])
        self.assertEqual(code, 1)
        self.assertIn("schemaVersion", err)

        bad2 = self.tmp_json({
            "schemaVersion": 1,
            "sourceTopic": "S_OLD",
            "targetTopics": ["S_NEW"],
            "h2Moves": [{"fromTopic": "S_OLD", "oldH2": "甲", "toTopic": "S_NEW", "newH2": "甲", "rewritten": "false"}],
        })
        code2, _, err2 = self.run_main(["migrate-split", "--vault", str(self.vault), "--manifest", str(bad2)])
        self.assertEqual(code2, 1)
        self.assertIn("boolean", err2)


# ---------------------------------------------------------------------------
# Stockpile activation & Regression tests
# ---------------------------------------------------------------------------


class TestStockpileActivation(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_topic("P_STOCK", tagged_topic_content("储备课题", ["Area/测试"], h2s=["主张甲", "主张乙"]))
        self.write_topic("P_NEW", tagged_topic_content("新建无点课题", ["Area/测试"], h2s=["主张甲"]))
        self.write_topic("P_GRAD", tagged_topic_content("毕业课题", ["Area/测试"], h2s=["主张甲"], status="常青"))
        self.write_queue([
            make_queue_item("05_Study/P_STOCK.md", "iq-stock", status="suspended", priority=5, next_review="2099-01-01T00:00:00.000Z"),
            make_queue_item("05_Study/P_GRAD.md", "iq-grad", status="done", done_reason="graduated", graduated=True, priority=8, next_review="2026-12-20T00:00:00.000Z"),
        ])
        grad_state = si.bootstrap_state("P_GRAD", "05_Study/P_GRAD.md", "毕业课题", ["主张甲"], triaged=True)
        grad_state["graduated"] = True
        grad_state["graduatedAt"] = "2026-12-20T00:00:00.000Z"
        grad_state["stage"] = "S4"
        grad_state["subStage"] = "S4"
        grad_state["overallLevel"] = 4
        grad_state["subskills"][0]["level"] = 4
        grad_state["subskills"][0]["passedAt"] = "2026-12-20T00:00:00.000Z"
        self.write_state("P_GRAD", grad_state)

    def test_suspended_stockpile_excluded_from_due_queue_pick_and_export_keeps_graduated(self):
        due = self.run_json(["due", "--vault", str(self.vault), "--as-of", "2026-12-27", "--json"])
        self.assertEqual(due["count"], 0)
        q = self.run_json(["queue", "--vault", str(self.vault), "--today", "2026-12-27", "--json"])
        self.assertEqual(q["totalDueCount"], 0)
        pick = self.run_json(["pick", "--vault", str(self.vault), "--today", "2026-12-27", "--json"])
        self.assertEqual(pick["dueS2Count"], 0)
        exp = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertIn("P_STOCK", exp["dormantTopicIds"])
        self.assertIn("P_GRAD", [t["topicId"] for t in exp["activeTopics"]])

    def test_init_creates_missing_item_in_orca_queue(self):
        rep = self.run_json([
            "init", "--vault", str(self.vault), "--topic", "P_NEW", "--sync-weave", "--json",
        ])
        self.assertTrue(rep["createdPoint"])
        items = [it for it in self.read_queue()["items"] if it["sourcePath"] == "05_Study/P_NEW.md"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["status"], "active")
        self.assertEqual(items[0]["priority"], 5)

    def test_triage_activates_suspended_stockpile(self):
        rep = self.run_json([
            "triage", "--vault", str(self.vault), "--topic", "P_STOCK", "--defer", "SS2", "--json",
        ])
        self.assertTrue(rep["triaged"])
        it = next(x for x in self.read_queue()["items"] if x["sourcePath"] == "05_Study/P_STOCK.md")
        self.assertEqual(it["status"], "active")
        self.assertNotIn("2099", str(it["nextReviewAt"]))
        self.assertEqual(it["deferCount"], 0)

    def test_set_priority_updates_suspended_stockpile_priority(self):
        self.run_json([
            "set-priority", "--vault", str(self.vault), "--topic", "P_STOCK", "--priority", "7", "--json",
        ])
        it = next(x for x in self.read_queue()["items"] if x["sourcePath"] == "05_Study/P_STOCK.md")
        self.assertEqual(it["priority"], 7)
        self.assertEqual(it["deferCount"], 0)


class TestRound2RegressionFixes(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_topic("R2_TOPIC", topic_content("R2_TOPIC", "回归测试题", h2s=["主张甲", "主张乙", "主张丙"]))

    def test_sec01_safe_resolve_under_blocks_traversal_absolute_and_symlink(self):
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "../outside.md")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "05_Study/../../outside.md")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "/etc/passwd")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "05_Study/ok\x00bad.md")
        outside_dir = Path(tempfile.mkdtemp(prefix="socratic_ir_outside_"))
        self.addCleanup(shutil.rmtree, outside_dir, True)
        outside_file = outside_dir / "secret.md"
        outside_file.write_text("# Secret\n", encoding="utf-8")
        link_path = self.vault / "05_Study" / "link_out.md"
        link_path.symlink_to(outside_file)
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "05_Study/link_out.md")

    def test_sec01_resolve_topic_selector_and_state_path_reject_traversal(self):
        with self.assertRaises(ValueError):
            si.resolve_topic_selector("../outside", self.vault)
        with self.assertRaises(ValueError):
            si.socratic_state_path(self.state_dir, "../../outside")

    def test_sec01_cmd_due_and_excerpt_reject_traversal_paths(self):
        self.write_queue([make_queue_item("05_Study/../../etc/passwd", "p-evil")])
        code, _, err = self.run_main(["due", "--vault", str(self.vault), "--as-of", "2026-12-26", "--json"])
        self.assertEqual(code, 1)
        self.assertIn("Path traversal", err)
        with self.assertRaises(ValueError):
            si.extract_block_excerpt(self.vault, "../../etc/passwd", "b1")

    def test_blk1_merge_incoming_state_backfills_explicit_null_checked_fields(self):
        base = si.bootstrap_state("R2_TOPIC", "05_Study/R2_TOPIC.md", "回归测试题", ["主张甲", "主张乙", "主张丙"], triaged=True)
        incoming_l1 = {"subskills": [{"id": "SS1", "level": 1, "lastCheckedAt": None, "lastCheckedDate": None}]}
        now_d1 = "2026-12-26T08:00:00.000Z"
        after_l1, _ = si.merge_incoming_state(base, incoming_l1, now_d1, today_date="2026-12-26")
        ss1 = after_l1["subskills"][0]
        self.assertEqual(ss1["lastCheckedAt"], now_d1)
        self.assertEqual(ss1["lastCheckedDate"], "2026-12-26")

        incoming_l4 = {"subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]}
        after_l4, _ = si.merge_incoming_state(after_l1, incoming_l4, "2026-12-27T08:00:00.000Z", today_date="2026-12-27")
        self.assertEqual(after_l4["subskills"][0]["level"], 4)
        self.assertEqual(after_l4["subskills"][0]["lastCheckedDate"], "2026-12-27")

    def test_blk1_merge_incoming_state_same_day_guard_blocks_explicit_null_history(self):
        base = si.bootstrap_state("R2_TOPIC", "05_Study/R2_TOPIC.md", "回归测试题", ["主张甲", "主张乙", "主张丙"], triaged=True)
        st1, _ = si.merge_incoming_state(
            base,
            {"subskills": [{"id": "SS1", "level": 1, "lastCheckedAt": None, "lastCheckedDate": None}]},
            "2026-12-26T08:00:00.000Z",
            today_date="2026-12-26",
        )
        with self.assertRaises(ValueError):
            si.merge_incoming_state(
                st1,
                {"subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]},
                "2026-12-26T12:00:00.000Z",
                today_date="2026-12-26",
            )

    def test_blk1_r2_full_state_progress_refreshes_stale_nonempty_timestamps_and_blocks_same_day_l4(self):
        stale_at = "2026-12-20T01:00:00Z"
        stale_date = "2026-12-20"
        base = si.bootstrap_state("R2_FIX1", "05_Study/R2_FIX1.md", "回归题", ["主张甲", "主张乙"], triaged=True)
        base["subskills"][0].update({"level": 1, "independentChecks": 0, "unpromptedRecallPassed": False, "lastCheckedAt": stale_at, "lastCheckedDate": stale_date})
        base["subskills"][1].update({"level": 0, "independentChecks": 0, "unpromptedRecallPassed": False, "lastCheckedAt": None, "lastCheckedDate": None})

        incoming_full = {
            "subskills": [
                {"id": "SS1", "h2": "主张甲", "level": 2, "independentChecks": 0, "unpromptedRecallPassed": False, "lastCheckedAt": stale_at, "lastCheckedDate": stale_date},
                {"id": "SS2", "h2": "主张乙", "level": 0, "independentChecks": 0, "unpromptedRecallPassed": False, "lastCheckedAt": None, "lastCheckedDate": None},
            ]
        }
        now_today = "2026-12-26T08:00:00.000Z"
        after, _ = si.merge_incoming_state(base, incoming_full, now_today, today_date="2026-12-26")
        ss1 = after["subskills"][0]
        self.assertEqual(ss1["level"], 2)
        self.assertEqual(ss1["lastCheckedAt"], now_today)
        self.assertEqual(ss1["lastCheckedDate"], oracle_local_date_key("2026-12-26"))

        with self.assertRaisesRegex(ValueError, "cross-day L4 guard"):
            si.merge_incoming_state(
                after,
                {"subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]},
                "2026-12-26T12:00:00.000Z",
                today_date="2026-12-26",
            )

    def test_blk1_r2_full_state_untouched_l0_sibling_keeps_null_timestamps(self):
        stale_at = "2026-12-20T01:00:00Z"
        stale_date = "2026-12-20"
        base = si.bootstrap_state("R2_FIX1", "05_Study/R2_FIX1.md", "回归题", ["主张甲", "主张乙"], triaged=True)
        base["subskills"][0].update({"level": 1, "independentChecks": 0, "unpromptedRecallPassed": False, "lastCheckedAt": stale_at, "lastCheckedDate": stale_date})
        base["subskills"][1].update({"level": 0, "independentChecks": 0, "unpromptedRecallPassed": False, "lastCheckedAt": None, "lastCheckedDate": None})
        incoming_full = {
            "subskills": [
                {"id": "SS1", "h2": "主张甲", "level": 2, "independentChecks": 0, "unpromptedRecallPassed": False, "lastCheckedAt": stale_at, "lastCheckedDate": stale_date},
                {"id": "SS2", "h2": "主张乙", "level": 0, "independentChecks": 0, "unpromptedRecallPassed": False, "lastCheckedAt": None, "lastCheckedDate": None},
            ]
        }
        after, _ = si.merge_incoming_state(base, incoming_full, "2026-12-26T08:00:00.000Z", today_date="2026-12-26")
        ss2 = after["subskills"][1]
        self.assertEqual(ss2["level"], 0)
        self.assertIsNone(ss2["lastCheckedAt"])
        self.assertIsNone(ss2["lastCheckedDate"])

    def test_blk2_non_study_items_do_not_cause_study_duplicates(self):
        study_it = make_queue_item("05_Study/R2_TOPIC.md", "p-study", source_kind="study", next_review="2026-12-26T00:00:00.000Z")
        output_it = make_queue_item("05_Study/R2_TOPIC.md", "p-out", kind="output", source_kind="output", next_review="2026-12-26T00:00:00.000Z")
        self.write_queue([study_it, output_it])
        due_rep = self.run_json(["due", "--vault", str(self.vault), "--as-of", "2026-12-26", "--json"])
        self.assertEqual(due_rep["duplicates"], [])
        self.assertEqual([it["id"] for it in due_rep["items"]], ["p-study"])
        exp_rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertEqual([t["topicId"] for t in exp_rep["activeTopics"]], ["R2_TOPIC"])

    def test_blk3_collect_due_guide_items_excludes_suspended(self):
        guide_rel = "07_Resource/Personal/guide_demo.md"
        guide_path = self.vault / guide_rel
        guide_path.parent.mkdir(parents=True, exist_ok=True)
        guide_path.write_text("---\nstatus: active\n---\n# 指引\n- 卡点 ^b1\n", encoding="utf-8")
        self.write_queue([
            make_guide_item(guide_rel, "g-active", "b1", status="active", next_review="2026-12-26T00:00:00.000Z"),
            make_guide_item(guide_rel, "g-susp", "b2", status="suspended", next_review="2026-12-26T00:00:00.000Z"),
        ])
        items = si.collect_due_guide_items(self.vault, self.state_dir, "2026-12-26")
        self.assertEqual([it["pointId"] for it in items], ["g-active"])

    def test_blk4_migrate_split_remaps_next_focus_to_new_ss_ids(self):
        self.write_topic("SRC", topic_content("SRC", "源题", h2s=["留存甲", "移出乙", "留存丙"]))
        st = si.bootstrap_state("SRC", "05_Study/SRC.md", "源题", ["留存甲", "移出乙", "留存丙"], triaged=True)
        st["subskills"][0]["level"] = 2
        st["subskills"][2]["level"] = 1
        st["nextFocus"] = ["SS3", "SS2"]
        self.write_state("SRC", st)
        self.write_queue([make_queue_item("05_Study/SRC.md", "p-src", priority=8)])

        self.write_topic("SRC", topic_content("SRC", "源题", h2s=["留存甲", "留存丙"]))
        manifest = self.tmp_json({
            "schemaVersion": 1,
            "sourceTopic": "SRC",
            "targetTopics": ["SRC"],
            "h2Moves": [],
            "rewrittenH2s": [],
        })
        self.run_json(["migrate-split", "--vault", str(self.vault), "--manifest", str(manifest), "--today", "2026-12-26", "--json"])
        after = json.loads(self.state_path("SRC").read_text(encoding="utf-8"))
        self.assertEqual([s["h2"] for s in after["subskills"]], ["留存甲", "留存丙"])
        self.assertEqual(after["nextFocus"], ["SS2"])

    def test_blk5_triage_evergreen_ungraduated_all_l4_stays_consistent_s3(self):
        self.write_topic("EG_UNGRAD", topic_content("EG_UNGRAD", "常青未毕业", status="常青", h2s=["主张甲", "主张乙"]))
        st = si.bootstrap_state("EG_UNGRAD", "05_Study/EG_UNGRAD.md", "常青未毕业", ["主张甲", "主张乙"], triaged=False)
        for s in st["subskills"]:
            s["level"] = 4
            s["lastCheckedDate"] = "2026-12-20"
            s["unpromptedRecallPassed"] = True
        st["graduated"] = False
        self.write_state("EG_UNGRAD", st)
        self.write_queue([make_queue_item("05_Study/EG_UNGRAD.md", "p-eg", status="suspended", next_review="2099-01-01T00:00:00.000Z", interval=0)])

        rep = self.run_json(["triage", "--vault", str(self.vault), "--topic", "EG_UNGRAD", "--json"])
        self.assertEqual(rep["stage"], "S3")
        self.assertEqual(rep["subStage"], "S3")
        item = self.read_queue()["items"][0]
        self.assertEqual(item["title"], "[L4/5 · S3 待压测] EG_UNGRAD 常青未毕业")
        self.assertEqual(item["intervalDays"], 7)
        self.assertEqual(item["status"], "active")

    def test_due_include_dormant_marks_terminal_not_due(self):
        self.write_queue([make_queue_item("05_Study/R2_TOPIC.md", "p-done", status="done", done_reason="completed", next_review="2026-12-20T00:00:00.000Z")])
        rep = self.run_json(["due", "--vault", str(self.vault), "--as-of", "2026-12-26", "--include-dormant", "--json"])
        self.assertEqual(len(rep["items"]), 1)
        self.assertFalse(rep["items"][0]["isDue"])

    def test_format_status_markdown_normalizes_scalar_tags_and_mn_roots(self):
        rep = {
            "topicId": "R2_TOPIC",
            "h1": "回归测试题",
            "relPath": "05_Study/R2_TOPIC.md",
            "frontmatter": {"状态": "生长中", "tags": "Area/测试", "mn_roots": "F0000000-0000-4000-8000-000000000001"},
            "h2Claims": [],
            "queue": {"present": False},
            "state": {"initialized": False, "synthesizedPreview": {"subskills": []}},
        }
        md = si.format_status_markdown(rep)
        self.assertIn("tags: `Area/测试`", md)
        self.assertIn("mn_roots: `F0000000-0000-4000-8000-000000000001`", md)

    def test_r2_b3_export_priorities_normalizes_float_zero_negative_over_ten_and_none(self):
        cases = [
            ("P_ZERO", 0, 1, 0),
            ("P_FLOAT", 7.5, 8, 7.5),
            ("P_NEG", -2, 1, -2),
            ("P_OVER", 12, 10, 12),
            ("P_NONE", None, 5, 5),
        ]
        items = []
        for idx, (tid, raw_prio, _exp_bp, _exp_ps) in enumerate(cases, 1):
            self.write_topic(tid, topic_content(tid, f"优先级-{tid}", status="生长中", h2s=["主张甲"]))
            it = make_queue_item(f"05_Study/{tid}.md", f"p-prio-{idx}", priority=raw_prio, next_review="2026-12-26T00:00:00.000Z")
            it["priority"] = raw_prio
            items.append(it)
        self.write_queue(items)

        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        by_id = {t["topicId"]: t for t in rep["activeTopics"]}
        self.assertEqual(len(by_id), len(cases))
        for tid, _raw_prio, exp_bp, exp_ps in cases:
            self.assertIn(tid, by_id)
            bp = by_id[tid]["businessPriority"]
            ps = by_id[tid]["priorityScore"]
            self.assertIsInstance(bp, int)
            self.assertFalse(isinstance(bp, bool))
            self.assertEqual(bp, exp_bp)
            self.assertGreaterEqual(bp, 1)
            self.assertLessEqual(bp, 10)
            self.assertIsNotNone(ps)
            self.assertEqual(ps, exp_ps)

    def test_r2_b3_numeric_priority_rejects_nan_and_inf(self):
        self.assertEqual(si.numeric_priority(float("nan"), 5), 5)
        self.assertEqual(si.numeric_priority(float("inf"), 5), 5)
        self.assertEqual(si.numeric_priority(float("-inf"), 5), 5)
        self.assertEqual(si.numeric_priority(True, 5), 5)
        self.assertEqual(si.numeric_priority(None, 5), 5)
        self.assertEqual(si.numeric_priority(7.5, 5), 7.5)
        self.assertEqual(si.numeric_priority(7.0, 5), 7)

    def test_r2_nit3_date_key_to_iso_uses_date_specific_dst_offset(self):
        import time

        prev_tz = os.environ.get("TZ")
        try:
            os.environ["TZ"] = "America/New_York"
            time.tzset()
            winter_iso = si.date_key_to_iso("2026-01-15")
            summer_iso = si.date_key_to_iso("2026-07-15")
            self.assertEqual(winter_iso, "2026-01-15T05:00:00.000Z")
            self.assertEqual(summer_iso, "2026-07-15T04:00:00.000Z")
            self.assertEqual(oracle_local_day_start_utc_iso("2026-01-15"), winter_iso)
            self.assertEqual(oracle_local_day_start_utc_iso("2026-07-15"), summer_iso)
        finally:
            if prev_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = prev_tz
            time.tzset()

    def test_fix1_b4_01_migrate_split_prefix_rejects_symlink_escape(self):
        outside_file = self.root / "outside_secret.md"
        outside_file.write_text("# 外部机密\n## 机密主张\n", encoding="utf-8")
        link_path = self.vault / "05_Study" / "S26Q4_999 逃逸主题.md"
        link_path.symlink_to(outside_file)

        self.write_topic("S26Q4_001", topic_content("S26Q4_001", "源主题", status="生长中", h2s=["主张甲"]))
        initial_queue = [
            make_queue_item("05_Study/S26Q4_001.md", "p-src-001", priority=5, next_review="2026-12-26T00:00:00.000Z")
        ]
        self.write_queue(initial_queue)
        queue_before = (self.state_dir / "queue.json").read_text(encoding="utf-8")

        manifest_path = self.root / "escape_manifest.json"
        manifest_path.write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "sourceTopic": "S26Q4_001",
                    "targetTopics": ["S26Q4_999"],
                    "h2Moves": [],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        code, _out, err = self.run_main(
            ["migrate-split", "--vault", str(self.vault), "--manifest", str(manifest_path), "--json"]
        )
        self.assertNotEqual(code, 0)
        self.assertIn("escapes", err.lower())
        self.assertEqual((self.state_dir / "queue.json").read_text(encoding="utf-8"), queue_before)
        socratic_dir = self.state_dir / "socratic-state"
        self.assertFalse(socratic_dir.exists() and any(socratic_dir.iterdir()))

    def test_fix1_b4_01_normalize_rel_path_rejects_outside_and_traversal(self):
        outside_file = self.root / "outside_norm.md"
        outside_file.write_text("# outside\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            si.normalize_rel_path(str(outside_file), self.vault)
        with self.assertRaises(ValueError):
            si.normalize_rel_path("../outside_norm.md", self.vault)

    def test_fix1_b4_01_safe_resolve_under_fail_closed_on_symlink_and_oserror(self):
        outside_file = self.root / "outside_sym.md"
        outside_file.write_text("# secret\n", encoding="utf-8")
        link_out = self.vault / "05_Study" / "link_out.md"
        link_out.symlink_to(outside_file)
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "05_Study/link_out.md")

        dangling_out = self.vault / "05_Study" / "dangling_out.md"
        dangling_out.symlink_to(self.root / "nonexistent_outside.md")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "05_Study/dangling_out.md")

        with mock.patch.object(Path, "resolve", side_effect=OSError("Permission denied")):
            with self.assertRaises(ValueError):
                si.safe_resolve_under(self.vault, "05_Study/anything.md")

        with mock.patch.object(Path, "resolve", side_effect=RuntimeError("Symlink loop")):
            with self.assertRaises(ValueError):
                si.safe_resolve_under(self.vault, "05_Study/loop.md")

    def test_fix1_nit1_queue_pick_clamp_priority_matches_export_priorities(self):
        self.write_topic("CLAMP_ZERO", topic_content("CLAMP_ZERO", "零优先级课题", status="生长中", h2s=["主张甲"]))
        self.write_topic("CLAMP_FLOAT", topic_content("CLAMP_FLOAT", "小数优先级课题", status="生长中", h2s=["主张甲"]))
        guide_dir = self.vault / "07_Resource" / "Personal"
        guide_dir.mkdir(parents=True, exist_ok=True)
        guide_file = guide_dir / "20261224-ClampGuide.md"
        guide_file.write_text("---\nstatus: active\n---\n# Guide\n- line ^IR-clamp00\n- line ^IR-clamp75\n", encoding="utf-8")

        study_zero = make_queue_item("05_Study/CLAMP_ZERO.md", "p-cz", priority=0, next_review="2026-12-20T00:00:00.000Z")
        study_zero["priority"] = 0
        study_float = make_queue_item("05_Study/CLAMP_FLOAT.md", "p-cf", priority=7.5, next_review="2026-12-20T00:00:00.000Z")
        study_float["priority"] = 7.5
        guide_zero = {
            "id": "p-gz",
            "sourceKind": "guide",
            "sourceRoot": "vault",
            "sourcePath": "07_Resource/Personal/20261224-ClampGuide.md",
            "blockId": "IR-clamp00",
            "guidePointKind": "base",
            "title": "零优先级导读",
            "status": "active",
            "priority": 0,
            "nextReviewAt": "2026-12-20T00:00:00.000Z",
        }
        guide_float = {
            "id": "p-gf",
            "sourceKind": "guide",
            "sourceRoot": "vault",
            "sourcePath": "07_Resource/Personal/20261224-ClampGuide.md",
            "blockId": "IR-clamp75",
            "guidePointKind": "snag",
            "title": "小数优先级导读",
            "status": "active",
            "priority": 7.5,
            "nextReviewAt": "2026-12-20T00:00:00.000Z",
        }
        self.write_queue([study_zero, study_float, guide_zero, guide_float])

        _deck, s2, due_s3 = si.collect_due_study_items(self.vault, self.state_dir, "2026-12-26")
        study_by_id = {it["topicId"]: it["businessPriority"] for it in s2 + due_s3}
        self.assertEqual(study_by_id["CLAMP_ZERO"], 1)
        self.assertEqual(study_by_id["CLAMP_FLOAT"], 8)

        guides = si.collect_due_guide_items(self.vault, self.state_dir, "2026-12-26")
        guide_by_id = {it["pointId"]: it["businessPriority"] for it in guides}
        self.assertEqual(guide_by_id["p-gz"], 1)
        self.assertEqual(guide_by_id["p-gf"], 8)


if __name__ == "__main__":
    unittest.main()
