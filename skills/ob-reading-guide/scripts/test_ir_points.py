#!/usr/bin/env python3
"""Unit tests for ob-reading-guide/scripts/ir_points.py with orca-ir-queue CLI backend."""

from __future__ import annotations

import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import ir_points  # noqa: E402


BRIDGE_GUIDE = """---
title: 装配线平衡衔接单阅读指引
date: 2026-12-24
guide_format: bridge
projects:
  - P26_4
status: active
---

## 1. 问题锚点与外包边界

上游绑定 [[P26_4]]；直接交给 AI：推导证明，跳过不学。

## 2. 行动队列

### 2.1 冷启动底座

- **01 · Boysen et al. (2008)**（约 20 分钟）—— 只看 Sec. 2 ^IR-base0001

### 2.2 白天卡点队列

- **2026-12-24｜待补读**：强绑定导致无解｜路由：**01** · Sec. 3 ^IR-snag0001
    - 结论：
    - 落点：

## 3. 症状 → 材料按需路由表

| 现场症状 / 困惑 | 材料编号 | 30 分钟只读页段 | 直接跳过 |
| --- | --- | --- | --- |
| 混流超载 | **01** | Sec. 2 | Sec. 3 |

## 4. 产出与资产追踪

（空）

## 5. 材料索引

1. **`[底座]`** Boysen et al. (2008)
"""


FAKE_CLI_CODE = """#!/usr/bin/env python3
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

state_dir = Path(os.environ.get("ORCA_IR_QUEUE_STATE_DIR", Path.home() / ".local" / "state" / "orca-ir-queue"))
state_dir.mkdir(parents=True, exist_ok=True)
db_path = state_dir / "queue.json"
log_path = state_dir / "calls.jsonl"

def load_db():
    if db_path.is_file():
        return json.loads(db_path.read_text(encoding="utf-8"))
    return {"schemaVersion": 1, "items": []}

def save_db(doc):
    db_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

def parse_args(argv):
    cmd = argv[0]
    flags = {}
    i = 1
    while i < len(argv):
        tok = argv[i]
        if tok.startswith("--"):
            key = tok[2:]
            if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                flags[key] = argv[i + 1]
                i += 2
            else:
                flags[key] = True
                i += 1
        else:
            i += 1
    return cmd, flags

def norm_bid(val):
    if not val:
        return None
    return str(val).lstrip("^")

def fail(code, msg):
    print(json.dumps({"ok": False, "code": code, "error": msg}, ensure_ascii=False), file=sys.stderr)
    return 2

cmd, flags = parse_args(sys.argv[1:])
with log_path.open("a", encoding="utf-8") as lf:
    lf.write(json.dumps({"cmd": cmd, "flags": flags}, ensure_ascii=False) + "\\n")

if os.environ.get("FAKE_CLI_FORCE_ERROR"):
    sys.exit(fail("FORCED_ERROR", os.environ["FAKE_CLI_FORCE_ERROR"]))

doc = load_db()
items = doc.setdefault("items", [])

if cmd == "list":
    out = []
    sk = flags.get("source-kind", "all")
    st = flags.get("status", "all")
    for it in items:
        if sk != "all" and it.get("sourceKind") != sk:
            continue
        if st != "all" and it.get("status") != st:
            continue
        out.append(it)
    print(json.dumps({"ok": True, "items": out}, ensure_ascii=False))
    sys.exit(0)

if cmd == "add":
    bid = norm_bid(flags.get("block-id"))
    src = flags.get("source-path", "")
    gkind = flags.get("guide-kind")
    if flags.get("source-kind") == "guide" and gkind not in ("base", "snag"):
        sys.exit(fail("MISSING_GUIDE_POINT_KIND", "guide-kind required"))
    upsert = bool(flags.get("upsert"))
    replace_base = bool(flags.get("replace-active-base"))
    dry_run = bool(flags.get("dry-run"))
    existing = None
    for it in items:
        if it.get("sourcePath") == src and norm_bid(it.get("blockId")) == bid:
            existing = it
            break
    if existing and not upsert:
        sys.exit(fail("DUPLICATE_POINTER", f"duplicate {src} ^{bid}"))
    archived = []
    if gkind == "base":
        for it in items:
            if (
                it.get("sourcePath") == src
                and it.get("guidePointKind") == "base"
                and it.get("status") == "active"
                and norm_bid(it.get("blockId")) != bid
            ):
                if not replace_base:
                    sys.exit(fail("ACTIVE_BASE_LIMIT_EXCEEDED", f"active base exists: {it.get('blockId')}"))
                archived.append(it["id"])
                if not dry_run:
                    it["status"] = "done"
                    it["doneReason"] = "archived"
    due = flags.get("due") or "2026-12-26"
    prio = int(flags.get("priority", 5 if gkind == "base" else 7))
    if existing:
        target = dict(existing) if dry_run else existing
        target["title"] = flags.get("title", target.get("title", ""))
        target["priority"] = prio
        target["guidePointKind"] = gkind
        if target.get("status") != "active" and flags.get("status") == "active":
            target["status"] = "active"
            target["doneReason"] = None
            target["nextReviewAt"] = due
        was_upserted = True
    else:
        target = {
            "id": f"ir-{len(items) + 1:04d}",
            "kind": flags.get("kind", "input"),
            "sourceKind": flags.get("source-kind", "guide"),
            "sourceRoot": flags.get("source-root", "vault"),
            "sourcePath": src,
            "blockId": bid,
            "guidePointKind": gkind,
            "status": "active",
            "priority": prio,
            "nextReviewAt": due,
            "intervalDays": 1,
            "lastReviewedAt": None,
            "deferCount": 0,
            "rescheduleReason": None,
            "doneReason": None,
            "title": flags.get("title", ""),
        }
        if not dry_run:
            items.append(target)
        was_upserted = False
    if not dry_run:
        save_db(doc)
    print(json.dumps({"ok": True, "item": target, "upserted": was_upserted, "archivedBaseIds": archived, "dryRun": dry_run}, ensure_ascii=False))
    sys.exit(0)

if cmd == "reschedule":
    bid = norm_bid(flags.get("block-id"))
    dry_run = bool(flags.get("dry-run"))
    matched = [it for it in items if norm_bid(it.get("blockId")) == bid]
    if not matched:
        sys.exit(fail("ITEM_NOT_FOUND", f"No reading point found with blockId ^{bid}"))
    if len(matched) > 1:
        sys.exit(fail("AMBIGUOUS_SELECTOR", f"Multiple items for ^{bid}"))
    it = matched[0]
    if it.get("status") != "active":
        sys.exit(fail("ITEM_NOT_ACTIVE", f"Item ^{bid} is not active (status={it.get('status')})"))
    if "date" in flags:
        target_date = flags["date"]
        days = 1
    else:
        days = int(flags.get("days", 2))
        if days < 1:
            sys.exit(fail("INVALID_ARGUMENT", "days must be positive integer"))
        target_date = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")
    target = dict(it) if dry_run else it
    target["nextReviewAt"] = target_date
    target["intervalDays"] = days
    target["lastReviewedAt"] = "2026-12-26T04:00:00.000Z"
    target["deferCount"] = int(target.get("deferCount", 0)) + 1
    if flags.get("reason"):
        target["rescheduleReason"] = flags["reason"]
    if not dry_run:
        save_db(doc)
    print(json.dumps({"ok": True, "item": target, "dryRun": dry_run}, ensure_ascii=False))
    sys.exit(0)

if cmd == "done":
    bid = norm_bid(flags.get("block-id"))
    src = flags.get("source-path")
    reason = flags.get("reason", "completed")
    dry_run = bool(flags.get("dry-run"))
    if bid:
        matched = [it for it in items if norm_bid(it.get("blockId")) == bid]
    elif src:
        matched = [it for it in items if it.get("sourcePath") == src and it.get("status") == "active"]
    else:
        sys.exit(fail("MISSING_SELECTOR", "selector required"))
    if not matched:
        sys.exit(fail("ITEM_NOT_FOUND", "no matching item"))
    done_items = []
    for it in matched:
        cp = dict(it) if dry_run else it
        cp["status"] = "done"
        cp["doneReason"] = reason
        done_items.append(cp)
    if not dry_run:
        save_db(doc)
    print(json.dumps({"ok": True, "items": done_items, "dryRun": dry_run}, ensure_ascii=False))
    sys.exit(0)

if cmd == "sync-batch":
    spec_path = Path(flags["spec"])
    ops = json.loads(spec_path.read_text(encoding="utf-8"))
    if not isinstance(ops, list):
        sys.exit(fail("INVALID_BATCH", "sync-batch spec must be an array"))
    dry_run = bool(flags.get("dry-run"))
    with log_path.open("a", encoding="utf-8") as lf:
        lf.write(json.dumps({"cmd": "sync-batch-ops", "ops": ops}, ensure_ascii=False) + "\\n")
    results = []
    draft = json.loads(json.dumps(items))
    for i, entry in enumerate(ops):
        op = entry.get("op")
        if op == "done":
            bid = norm_bid(entry.get("blockId"))
            src = entry.get("sourcePath")
            reason = entry.get("reason", "completed")
            if bid:
                hit = [it for it in draft if norm_bid(it.get("blockId")) == bid]
            else:
                hit = [it for it in draft if it.get("sourcePath") == src and it.get("status") == "active"]
            if not hit:
                sys.exit(fail("ITEM_NOT_FOUND", f"done op {i} not found"))
            for it in hit:
                it["status"] = "done"
                it["doneReason"] = reason
            results.append({"index": i, "op": "done", "items": hit})
        elif op == "reschedule":
            bid = norm_bid(entry.get("blockId"))
            hit = [it for it in draft if norm_bid(it.get("blockId")) == bid]
            if not hit:
                sys.exit(fail("ITEM_NOT_FOUND", f"reschedule op {i} not found"))
            it = hit[0]
            if it.get("status") != "active":
                sys.exit(fail("ITEM_NOT_ACTIVE", f"reschedule op {i} not active"))
            it["deferCount"] = int(it.get("deferCount", 0)) + 1
            if entry.get("date"):
                it["nextReviewAt"] = entry["date"]
                it["intervalDays"] = 1
            else:
                days = int(entry.get("days", 2))
                it["intervalDays"] = days
                it["nextReviewAt"] = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")
            if entry.get("reason"):
                it["rescheduleReason"] = entry["reason"]
            results.append({"index": i, "op": "reschedule", "item": it})
        elif op in ("upsert", "add"):
            inp = entry.get("input", {})
            bid = norm_bid(inp.get("blockId"))
            src = inp.get("sourcePath", "")
            gkind = inp.get("guidePointKind")
            replace_base = bool(entry.get("replaceActiveBase"))
            if inp.get("sourceKind") == "guide" and gkind not in ("base", "snag"):
                sys.exit(fail("MISSING_GUIDE_POINT_KIND", "guide-kind required"))
            existing = None
            for cand in draft:
                if cand.get("sourcePath") == src and norm_bid(cand.get("blockId")) == bid:
                    existing = cand
                    break
            if existing and op == "add" and not entry.get("upsert"):
                sys.exit(fail("DUPLICATE_POINTER", f"duplicate {src} ^{bid}"))
            archived = []
            next_status = inp.get("status") if inp.get("status") is not None else (existing.get("status") if existing else "active")
            if next_status == "active" and inp.get("sourceKind", "guide") == "guide" and gkind == "base":
                conflicts = [
                    cand for cand in draft
                    if (existing is None or cand.get("id") != existing.get("id"))
                    and cand.get("sourcePath") == src
                    and cand.get("sourceKind") == "guide"
                    and cand.get("guidePointKind") == "base"
                    and cand.get("status") == "active"
                ]
                if conflicts:
                    if not replace_base:
                        sys.exit(fail("ACTIVE_BASE_LIMIT_EXCEEDED", f"active base exists: {conflicts[0].get('blockId')}"))
                    for old_base in conflicts:
                        old_base["status"] = "done"
                        old_base["doneReason"] = "archived"
                        archived.append(old_base["id"])
            if existing:
                if inp.get("title"):
                    existing["title"] = inp["title"]
                if "guidePointKind" in inp:
                    existing["guidePointKind"] = gkind
                if "status" in inp:
                    existing["status"] = inp["status"]
                if "priority" in inp:
                    existing["priority"] = int(inp["priority"])
                if "nextReviewAt" in inp:
                    existing["nextReviewAt"] = inp["nextReviewAt"]
                if "sourceAnchor" in inp:
                    existing["sourceAnchor"] = inp["sourceAnchor"]
                if "doneReason" in inp:
                    existing["doneReason"] = inp["doneReason"]
                elif existing.get("status") != "done":
                    existing["doneReason"] = None
                results.append({"index": i, "op": op, "item": dict(existing), "upserted": True, "archivedBaseIds": archived})
            else:
                new_it = {
                    "id": f"ir-{len(draft) + 1:04d}",
                    "kind": inp.get("kind", "input"),
                    "sourceKind": inp.get("sourceKind", "guide"),
                    "sourceRoot": inp.get("sourceRoot", "vault"),
                    "sourcePath": src,
                    "blockId": bid,
                    "guidePointKind": gkind,
                    "status": next_status,
                    "priority": int(inp.get("priority", 5 if gkind == "base" else 7)),
                    "nextReviewAt": inp.get("nextReviewAt", "2026-12-26"),
                    "intervalDays": 1,
                    "deferCount": 0,
                    "doneReason": inp.get("doneReason"),
                    "title": inp.get("title", ""),
                }
                if inp.get("sourceAnchor") is not None:
                    new_it["sourceAnchor"] = inp["sourceAnchor"]
                draft.append(new_it)
                results.append({"index": i, "op": op, "item": dict(new_it), "upserted": False, "archivedBaseIds": archived})
        else:
            sys.exit(fail("INVALID_BATCH_OP", f"unknown op {op}"))
    if not dry_run:
        doc["items"] = draft
        save_db(doc)
    print(json.dumps({"ok": True, "results": results, "dryRun": dry_run}, ensure_ascii=False))
    sys.exit(0)

sys.exit(fail("UNKNOWN_COMMAND", cmd))
"""


class TestIrPointsOrcaBackend(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.vault = self.root / "vault"
        self.state_dir = self.root / "state"
        self.guides = self.vault / "07_Resource" / "Personal"
        self.guides.mkdir(parents=True)
        self.state_dir.mkdir(parents=True)
        (self.guides / "20261224-Bridge.md").write_text(BRIDGE_GUIDE, encoding="utf-8")
        (self.guides / "20261224-Dormant.md").write_text(
            BRIDGE_GUIDE.replace("status: active", "status: dormant"), encoding="utf-8"
        )
        self.fake_cli = self.root / "fake-orca-ir-queue"
        self.fake_cli.write_text(FAKE_CLI_CODE, encoding="utf-8")
        self.fake_cli.chmod(self.fake_cli.stat().st_mode | stat.S_IEXEC)

        self.seed_items(
            [
                {
                    "id": "ir-0001",
                    "kind": "input",
                    "sourceKind": "guide",
                    "sourceRoot": "vault",
                    "sourcePath": "07_Resource/Personal/20261224-Bridge.md",
                    "blockId": "IR-base0001",
                    "guidePointKind": "base",
                    "status": "active",
                    "priority": 5,
                    "nextReviewAt": "2026-12-20",
                    "intervalDays": 1,
                    "lastReviewedAt": None,
                    "deferCount": 0,
                    "rescheduleReason": None,
                    "doneReason": None,
                    "title": "底座1",
                }
            ]
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def seed_items(self, items) -> None:
        (self.state_dir / "queue.json").write_text(
            json.dumps({"schemaVersion": 1, "items": items}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def read_items(self):
        return json.loads((self.state_dir / "queue.json").read_text(encoding="utf-8"))["items"]

    def read_calls(self):
        log_path = self.state_dir / "calls.jsonl"
        if not log_path.is_file():
            return []
        return [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def run_script(self, *args, extra_env=None):
        env = os.environ.copy()
        env["ORCA_IR_QUEUE_BIN"] = str(self.fake_cli)
        env["ORCA_IR_QUEUE_STATE_DIR"] = str(self.state_dir)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, str(SCRIPT_DIR / "ir_points.py"), "--vault", str(self.vault), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
            check=False,
        )

    def test_find_block_section_recognizes_bridge_headings(self) -> None:
        self.assertEqual(
            ir_points.find_block_section("07_Resource/Personal/20261224-Bridge.md", "IR-base0001", self.vault),
            "2.1 冷启动底座",
        )
        self.assertEqual(
            ir_points.find_block_section("07_Resource/Personal/20261224-Bridge.md", "IR-snag0001", self.vault),
            "2.2 白天卡点队列",
        )
        self.assertIsNone(
            ir_points.find_block_section("07_Resource/Personal/20261224-Bridge.md", "IR-nope9999", self.vault)
        )

    def test_resolve_orca_cli_command_precedence(self) -> None:
        js_bin = self.root / "cli.js"
        js_bin.write_text("// stub", encoding="utf-8")
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": str(js_bin)}, clear=False):
            self.assertEqual(ir_points.resolve_orca_cli_command(), ["node", str(js_bin)])

        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": str(self.fake_cli)}, clear=False):
            self.assertEqual(ir_points.resolve_orca_cli_command(), [str(self.fake_cli)])

        fake_home = self.root / "home"
        local_bin = fake_home / ".local" / "bin" / "orca-ir-queue"
        local_bin.parent.mkdir(parents=True)
        local_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        local_bin.chmod(local_bin.stat().st_mode | stat.S_IEXEC)
        clean_env = {k: v for k, v in os.environ.items() if k != "ORCA_IR_QUEUE_BIN"}
        with mock.patch.dict(os.environ, clean_env, clear=True):
            with mock.patch.object(Path, "home", return_value=fake_home):
                self.assertEqual(ir_points.resolve_orca_cli_command(), [str(local_bin)])

        local_bin.unlink()
        with mock.patch.dict(os.environ, clean_env, clear=True):
            with mock.patch.object(Path, "home", return_value=fake_home):
                with mock.patch("shutil.which", return_value="/usr/local/bin/orca-ir-queue"):
                    self.assertEqual(ir_points.resolve_orca_cli_command(), ["/usr/local/bin/orca-ir-queue"])

        fallback_js = fake_home / "Developer" / "orca-ir-queue" / "dist" / "cli.js"
        fallback_js.parent.mkdir(parents=True)
        fallback_js.write_text("// stub", encoding="utf-8")
        with mock.patch.dict(os.environ, clean_env, clear=True):
            with mock.patch.object(Path, "home", return_value=fake_home):
                with mock.patch("shutil.which", return_value=None):
                    self.assertEqual(ir_points.resolve_orca_cli_command(), ["node", str(fallback_js)])

        fallback_js.unlink()
        with mock.patch.dict(os.environ, clean_env, clear=True):
            with mock.patch.object(Path, "home", return_value=fake_home):
                with mock.patch("shutil.which", return_value=None):
                    with self.assertRaises(RuntimeError):
                        ir_points.resolve_orca_cli_command()

    def test_run_orca_cli_uses_timeout_and_handles_timeout_expired(self) -> None:
        with mock.patch.dict(os.environ, {"ORCA_IR_QUEUE_BIN": str(self.fake_cli)}, clear=False):
            with mock.patch(
                "subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd=[str(self.fake_cli), "list"], timeout=30),
            ) as mock_run:
                with self.assertRaisesRegex(RuntimeError, "timed out"):
                    ir_points.run_orca_cli(["list", "--json"])
                _, kwargs = mock_run.call_args
                self.assertEqual(kwargs.get("timeout"), ir_points.CLI_TIMEOUT_SECONDS)

    def test_gen_id_format_and_count(self) -> None:
        proc = self.run_script("gen-id", "--count", "3")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ids = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(len(ids), 3)
        for bid in ids:
            self.assertRegex(bid, r"^IR-[0-9a-z]{8}$")

    def test_status_reports_guide_points_and_wip_violations(self) -> None:
        self.seed_items(
            [
                {
                    "id": "ir-0001",
                    "sourceKind": "guide",
                    "sourcePath": "07_Resource/Personal/20261224-Bridge.md",
                    "blockId": "IR-base0001",
                    "guidePointKind": "base",
                    "status": "active",
                    "priority": 5,
                    "title": "底座1",
                },
                {
                    "id": "ir-0002",
                    "sourceKind": "guide",
                    "sourcePath": "07_Resource/Personal/20261224-Bridge.md",
                    "blockId": "IR-base9999",
                    "guidePointKind": "base",
                    "status": "active",
                    "priority": 5,
                    "title": "底座冲突",
                },
            ]
        )
        proc = self.run_script("status", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rep = json.loads(proc.stdout)
        self.assertEqual(len(rep["dedicatedPoints"]), 2)
        self.assertTrue(rep["dedicatedPoints"][0]["blockExists"])
        self.assertEqual(rep["dedicatedPoints"][0]["section"], "2.1 冷启动底座")
        self.assertFalse(rep["dedicatedPoints"][1]["blockExists"])
        self.assertIn("07_Resource/Personal/20261224-Bridge.md", rep["baseWipViolations"])
        self.assertEqual(rep["activeCount"], 2)

    def test_add_base_reports_bridge_section_and_passes_upsert_flags(self) -> None:
        proc = self.run_script(
            "add-base",
            "--guide",
            "20261224-Bridge",
            "--block-id",
            "IR-base0001",
            "--title",
            "底座1更新",
            "--dry-run",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["result"]["section"], "2.1 冷启动底座")
        self.assertEqual(data["result"]["guideStatus"], "active")
        self.assertEqual(data["result"]["priority"], 5)
        self.assertNotIn("sectionWarning", data["result"])
        self.assertTrue(data["commit"]["dryRun"])

        batch_call = [c for c in self.read_calls() if c["cmd"] == "sync-batch-ops"][-1]
        self.assertEqual(len(batch_call["ops"]), 1)
        op = batch_call["ops"][0]
        self.assertEqual(op["op"], "upsert")
        inp = op["input"]
        self.assertEqual(inp["kind"], "input")
        self.assertEqual(inp["sourceKind"], "guide")
        self.assertEqual(inp["sourceRoot"], "vault")
        self.assertEqual(inp["guidePointKind"], "base")
        self.assertEqual(inp["blockId"], "IR-base0001")
        self.assertEqual(inp["status"], "active")
        self.assertIsNone(inp["doneReason"])

    def test_add_base_with_replace_passes_replace_active_base_and_warns_section_mismatch(self) -> None:
        # Place base inside 2.2 snag section to verify sectionWarning is emitted.
        proc = self.run_script(
            "add-base",
            "--guide",
            "20261224-Bridge",
            "--block-id",
            "IR-snag0001",
            "--title",
            "替换底座",
            "--replace",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertIn("sectionWarning", data["result"])
        self.assertEqual(data["result"]["archivedPreviousBase"], ["ir-0001"])

        items = {it["blockId"]: it for it in self.read_items()}
        self.assertEqual(items["IR-base0001"]["status"], "done")
        self.assertEqual(items["IR-base0001"]["doneReason"], "archived")
        self.assertEqual(items["IR-snag0001"]["status"], "active")

    def test_add_snag_default_priority_and_bridge_section(self) -> None:
        snag = self.run_script(
            "add-snag",
            "--guide",
            "20261224-Bridge",
            "--block-id",
            "IR-snag0001",
            "--title",
            "卡点1",
        )
        self.assertEqual(snag.returncode, 0, snag.stderr)
        snag_data = json.loads(snag.stdout)
        self.assertEqual(snag_data["result"]["section"], "2.2 白天卡点队列")
        self.assertEqual(snag_data["result"]["priority"], 7)
        self.assertNotIn("sectionWarning", snag_data["result"])
        items = {it["blockId"]: it for it in self.read_items()}
        self.assertEqual(items["IR-snag0001"]["guidePointKind"], "snag")
        self.assertEqual(items["IR-snag0001"]["priority"], 7)

    def test_add_base_extracts_source_anchor_and_keeps_idempotent_upsert(self) -> None:
        first = self.run_script(
            "add-base",
            "--guide",
            "20261224-Bridge",
            "--block-id",
            "IR-base0001",
            "--title",
            "底座1刷新",
        )
        self.assertEqual(first.returncode, 0, first.stderr)
        first_data = json.loads(first.stdout)
        expected_anchor = {"kind": "block", "value": "IR-base0001"}
        self.assertEqual(first_data["result"]["sourceAnchor"], expected_anchor)

        ops = [c for c in self.read_calls() if c["cmd"] == "sync-batch-ops"][-1]["ops"]
        self.assertEqual(len(ops), 1)
        self.assertEqual(ops[0]["op"], "upsert")
        self.assertEqual(ops[0]["input"]["sourceAnchor"], expected_anchor)
        # Dedup / pointer identity fields stay unchanged.
        self.assertEqual(ops[0]["input"]["sourcePath"], "07_Resource/Personal/20261224-Bridge.md")
        self.assertEqual(ops[0]["input"]["blockId"], "IR-base0001")
        self.assertEqual(ops[0]["input"]["guidePointKind"], "base")
        self.assertEqual(ops[0]["input"]["title"], "底座1刷新")

        items = self.read_items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "ir-0001")
        self.assertEqual(items[0]["title"], "底座1刷新")
        self.assertEqual(items[0]["priority"], 5)
        self.assertEqual(items[0]["sourceAnchor"], expected_anchor)

        second = self.run_script(
            "add-base",
            "--guide",
            "20261224-Bridge",
            "--block-id",
            "IR-base0001",
            "--title",
            "底座1再次刷新",
            "--priority",
            "5",
        )
        self.assertEqual(second.returncode, 0, second.stderr)
        second_data = json.loads(second.stdout)
        self.assertEqual(second_data["result"]["action"], "updated")
        self.assertEqual(second_data["result"]["sourceAnchor"], expected_anchor)
        items_after = self.read_items()
        self.assertEqual(len(items_after), 1)
        self.assertEqual(items_after[0]["id"], "ir-0001")
        self.assertEqual(items_after[0]["title"], "底座1再次刷新")
        self.assertEqual(items_after[0]["sourceAnchor"], expected_anchor)

    def test_add_snag_extracts_source_anchor_and_omits_when_absent(self) -> None:
        snag = self.run_script(
            "add-snag",
            "--guide",
            "20261224-Bridge",
            "--block-id",
            "IR-snag0001",
            "--title",
            "卡点1",
        )
        self.assertEqual(snag.returncode, 0, snag.stderr)
        snag_data = json.loads(snag.stdout)
        expected_anchor = {"kind": "block", "value": "IR-snag0001"}
        self.assertEqual(snag_data["result"]["sourceAnchor"], expected_anchor)
        ops = [c for c in self.read_calls() if c["cmd"] == "sync-batch-ops"][-1]["ops"]
        self.assertEqual(ops[0]["input"]["sourceAnchor"], expected_anchor)
        items = {it["blockId"]: it for it in self.read_items()}
        self.assertEqual(items["IR-snag0001"]["sourceAnchor"], expected_anchor)

        missing = self.run_script(
            "add-snag",
            "--guide",
            "20261224-Bridge",
            "--block-id",
            "IR-missing999",
            "--title",
            "无锚点卡点",
            "--skip-anchor-check",
            "--dry-run",
        )
        self.assertEqual(missing.returncode, 0, missing.stderr)
        missing_data = json.loads(missing.stdout)
        self.assertIsNone(missing_data["result"]["sourceAnchor"])
        missing_ops = [c for c in self.read_calls() if c["cmd"] == "sync-batch-ops"][-1]["ops"]
        self.assertNotIn("sourceAnchor", missing_ops[0]["input"])

    def test_sync_batch_upsert_passes_source_anchor_json(self) -> None:
        spec_path = self.root / "anchor-spec.json"
        spec_path.write_text(
            json.dumps(
                {
                    "upsert": [
                        {
                            "guide": "20261224-Bridge",
                            "blockId": "IR-snag0001",
                            "title": "批量卡点",
                            "kind": "snag",
                        },
                        {
                            "guide": "20261224-Bridge",
                            "blockId": "IR-missing999",
                            "title": "批量无锚点卡点",
                            "kind": "snag",
                        },
                        {
                            "guide": "20261224-Bridge",
                            "blockId": "IR-explicit01",
                            "title": "批量显式锚点卡点",
                            "kind": "snag",
                            "sourceAnchor": {"kind": "heading", "value": "Sec. 2"},
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = self.run_script("sync-batch", "--spec", str(spec_path), "--skip-anchor-check")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(len(data["upserted"]), 3)
        expected_anchor = {"kind": "block", "value": "IR-snag0001"}
        self.assertEqual(data["upserted"][0]["sourceAnchor"], expected_anchor)
        self.assertIsNone(data["upserted"][1]["sourceAnchor"])
        self.assertEqual(data["upserted"][2]["sourceAnchor"], {"kind": "heading", "value": "Sec. 2"})

        ops = [c for c in self.read_calls() if c["cmd"] == "sync-batch-ops"][-1]["ops"]
        self.assertEqual(len(ops), 3)
        self.assertEqual(ops[0]["input"]["sourceAnchor"], expected_anchor)
        self.assertNotIn("sourceAnchor", ops[1]["input"])
        self.assertEqual(ops[2]["input"]["sourceAnchor"], {"kind": "heading", "value": "Sec. 2"})
        items = {it["blockId"]: it for it in self.read_items()}
        self.assertEqual(items["IR-snag0001"]["sourceAnchor"], expected_anchor)
        self.assertNotIn("sourceAnchor", items.get("IR-missing999", {}))
        self.assertEqual(items["IR-explicit01"]["sourceAnchor"], {"kind": "heading", "value": "Sec. 2"})

    def test_sync_batch_rejects_malformed_explicit_source_anchor(self) -> None:
        bad_anchors = [
            {"kind": "paragraph", "value": ""},
            {"kind": ["block"], "value": "IR-snag0001"},
            {"kind": "block", "value": "^IR-snag0001"},
            {"kind": "block", "value": "IR_bad"},
            {"kind": "heading", "value": "line1\nline2"},
            {"kind": "snippet", "value": "a\nb"},
            {"kind": "snippet", "value": "x" * 81},
        ]
        self.assertEqual(len(bad_anchors), 7)
        for idx, bad_anchor in enumerate(bad_anchors):
            with self.subTest(bad_anchor=bad_anchor):
                spec_path = self.root / f"bad-anchor-spec-{idx}.json"
                spec_path.write_text(
                    json.dumps(
                        {
                            "upsert": [
                                {
                                    "guide": "20261224-Bridge",
                                    "blockId": "IR-snag0001",
                                    "title": "坏锚点",
                                    "kind": "snag",
                                    "sourceAnchor": bad_anchor,
                                }
                            ]
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                proc = self.run_script("sync-batch", "--spec", str(spec_path))
                self.assertEqual(proc.returncode, 1)
                self.assertIn("Invalid sourceAnchor", proc.stderr)

    def test_extract_point_source_anchor_handles_heading_and_snippet_fallbacks(self) -> None:
        rel = "07_Resource/Personal/20261224-Fallback.md"
        fp = self.guides / "20261224-Fallback.md"
        fp.write_text(
            "\n".join(
                [
                    "---",
                    "title: 兜底锚点",
                    "guide_format: bridge",
                    "status: active",
                    "---",
                    "## 2. 行动队列",
                    "### 2.2 白天卡点队列",
                    "- [ ] 同源标题卡点 [[20261224-Fallback#信号边界]] ^IR_heading01",
                    "- [ ]   普通   列表\t卡点  ^IR_snippet01",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        self.assertEqual(
            ir_points.extract_point_source_anchor(self.vault, rel, "IR_heading01"),
            {"kind": "heading", "value": "信号边界"},
        )
        # Underscore IDs are outside the frozen `[A-Za-z0-9-]+` block-ID grammar,
        # so the line-end block regex does not match and snippet fallback applies.
        self.assertEqual(
            ir_points.extract_point_source_anchor(self.vault, rel, "IR_snippet01"),
            {"kind": "snippet", "value": "普通 列表 卡点 ^IR_snippet01"},
        )

    def test_add_base_refuses_dormant_guide_unless_forced(self) -> None:
        proc = self.run_script(
            "add-base",
            "--guide",
            "20261224-Dormant",
            "--block-id",
            "IR-base0002",
            "--title",
            "底座2",
            "--dry-run",
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("status: dormant", proc.stderr)

        forced = self.run_script(
            "add-base",
            "--guide",
            "20261224-Dormant",
            "--block-id",
            "IR-base0002",
            "--title",
            "底座2",
            "--skip-anchor-check",
            "--force",
            "--dry-run",
        )
        self.assertEqual(forced.returncode, 0, forced.stderr)
        forced_data = json.loads(forced.stdout)
        self.assertEqual(forced_data["result"]["guideStatus"], "dormant")

    def test_add_snag_refuses_dormant_guide_unless_forced(self) -> None:
        proc = self.run_script(
            "add-snag",
            "--guide",
            "20261224-Dormant",
            "--block-id",
            "IR-snag0002",
            "--title",
            "卡点2",
            "--dry-run",
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("status: dormant", proc.stderr)

        forced = self.run_script(
            "add-snag",
            "--guide",
            "20261224-Dormant",
            "--block-id",
            "IR-snag0002",
            "--title",
            "卡点2",
            "--skip-anchor-check",
            "--force",
            "--dry-run",
        )
        self.assertEqual(forced.returncode, 0, forced.stderr)

    def test_done_by_block_id_and_by_guide_archive(self) -> None:
        dry = self.run_script("done", "--guide", "20261224-Bridge", "--reason", "archived", "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        dry_data = json.loads(dry.stdout)
        self.assertEqual(len(dry_data["result"]["completed"]), 1)
        self.assertEqual(dry_data["result"]["completed"][0]["blockId"], "IR-base0001")
        self.assertEqual(self.read_items()[0]["status"], "active")

        res = self.run_script("done", "--block-id", "^IR-base0001", "--reason", "completed", "--no-reload")
        self.assertEqual(res.returncode, 0, res.stderr)
        res_data = json.loads(res.stdout)
        self.assertEqual(res_data["result"]["completed"][0]["doneReason"], "completed")
        self.assertEqual(self.read_items()[0]["status"], "done")
        self.assertEqual(self.read_items()[0]["doneReason"], "completed")

    def test_reschedule_days_schedule_date_preserves_priority_and_increments_defer_count(self) -> None:
        before = (self.state_dir / "queue.json").read_text(encoding="utf-8")
        dry = self.run_script(
            "reschedule",
            "--block-id", "IR-base0001",
            "--days", "3",
            "--today", "2026-12-26",
            "--reason", "等 MN 原文窗口",
            "--dry-run",
        )
        self.assertEqual(dry.returncode, 0, dry.stderr)
        dry_data = json.loads(dry.stdout)
        self.assertTrue(dry_data["commit"]["dryRun"])
        self.assertEqual(dry_data["result"]["scheduleDate"], "2026-12-29")
        self.assertEqual(dry_data["result"]["deferCount"], 1)
        self.assertEqual((self.state_dir / "queue.json").read_text(encoding="utf-8"), before)

        res = self.run_script(
            "reschedule",
            "--block-id", "^IR-base0001",
            "--today", "2026-12-26",
            "--reason", "跳过顺延",
            "--no-reload",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        res_data = json.loads(res.stdout)
        self.assertEqual(res_data["result"]["scheduleDate"], "2026-12-28")
        self.assertEqual(res_data["result"]["priority"], 5)
        self.assertEqual(res_data["result"]["status"], "active")
        self.assertEqual(res_data["result"]["deferCount"], 1)

        saved = self.read_items()[0]
        self.assertEqual(saved["priority"], 5)
        self.assertEqual(saved["status"], "active")
        self.assertEqual(saved["deferCount"], 1)
        self.assertEqual(saved["nextReviewAt"], "2026-12-28")
        self.assertEqual(saved["rescheduleReason"], "跳过顺延")

        res_sd = self.run_script(
            "reschedule",
            "--block-id", "IR-base0001",
            "--schedule-date", "2027-01-02",
            "--no-reload",
        )
        self.assertEqual(res_sd.returncode, 0, res_sd.stderr)
        self.assertEqual(self.read_items()[0]["nextReviewAt"], "2027-01-02")
        self.assertEqual(self.read_items()[0]["deferCount"], 2)

    def test_reschedule_rejects_invalid_days_and_done_point(self) -> None:
        bad_days = self.run_script("reschedule", "--block-id", "IR-base0001", "--days", "0", "--dry-run")
        self.assertEqual(bad_days.returncode, 1)
        self.assertIn("positive integer", bad_days.stderr)

        missing = self.run_script("reschedule", "--block-id", "IR-missing", "--dry-run")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("ITEM_NOT_FOUND", missing.stderr)

        items = self.read_items()
        items[0]["status"] = "done"
        self.seed_items(items)
        inactive = self.run_script("reschedule", "--block-id", "IR-base0001", "--days", "2", "--dry-run")
        self.assertEqual(inactive.returncode, 1)
        self.assertIn("ITEM_NOT_ACTIVE", inactive.stderr)

    def test_sync_batch_respects_dormant_guard_and_sends_atomic_array_spec(self) -> None:
        spec_path = self.root / "spec.json"
        spec_path.write_text(
            json.dumps(
                {
                    "upsert": [
                        {
                            "guide": "20261224-Dormant",
                            "blockId": "IR-base0002",
                            "title": "底座2",
                            "kind": "base",
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = self.run_script("sync-batch", "--spec", str(spec_path), "--dry-run")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("status: dormant", proc.stderr)

        spec_path.write_text(
            json.dumps(
                {
                    "reschedule": [
                        {
                            "blockId": "IR-base0001",
                            "days": 1,
                            "today": "2026-12-26",
                            "reason": "异步等 MN 裁原文",
                        }
                    ],
                    "upsert": [
                        {
                            "guide": "20261224-Dormant",
                            "blockId": "IR-base0002",
                            "title": "底座2",
                            "kind": "base",
                            "force": True,
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        forced = self.run_script("sync-batch", "--spec", str(spec_path), "--skip-anchor-check", "--no-reload")
        self.assertEqual(forced.returncode, 0, forced.stderr)
        data = json.loads(forced.stdout)
        self.assertEqual(len(data["rescheduled"]), 1)
        self.assertEqual(data["rescheduled"][0]["scheduleDate"], "2026-12-27")
        self.assertEqual(len(data["upserted"]), 1)
        self.assertEqual(data["upserted"][0]["blockId"], "IR-base0002")

        op_logs = [c for c in self.read_calls() if c["cmd"] == "sync-batch-ops"]
        self.assertEqual(len(op_logs), 1)
        ops = op_logs[0]["ops"]
        self.assertIsInstance(ops, list)
        self.assertEqual(ops[0]["op"], "reschedule")
        self.assertEqual(ops[0]["date"], "2026-12-27")
        self.assertEqual(ops[1]["op"], "upsert")
        self.assertEqual(ops[1]["input"]["guidePointKind"], "base")

    def test_r2_b1_done_block_id_reads_plural_items(self) -> None:
        add_proc = self.run_script(
            "add-base",
            "--guide", "20261224-Bridge",
            "--block-id", "IR-base0001",
            "--title", "底座1",
        )
        self.assertEqual(add_proc.returncode, 0, add_proc.stderr)
        done_proc = self.run_script("done", "--block-id", "IR-base0001", "--reason", "completed")
        self.assertEqual(done_proc.returncode, 0, done_proc.stderr)
        data = json.loads(done_proc.stdout)
        completed = data["result"]["completed"]
        self.assertEqual(len(completed), 1)
        entry = completed[0]
        self.assertIsNotNone(entry["pointId"])
        self.assertEqual(entry["path"], "07_Resource/Personal/20261224-Bridge.md")
        self.assertEqual(entry["blockId"], "IR-base0001")
        self.assertEqual(entry["title"], "底座1")
        self.assertEqual(entry["doneReason"], "completed")

    def test_r2_b2_reactivate_done_base_snag_and_replace_matrix(self) -> None:
        # 1. Create base1 + snag1, mark both done.
        self.assertEqual(
            self.run_script("add-base", "--guide", "20261224-Bridge", "--block-id", "IR-base0001", "--title", "底座1").returncode,
            0,
        )
        self.assertEqual(
            self.run_script("add-snag", "--guide", "20261224-Bridge", "--block-id", "IR-snag0001", "--title", "卡点1").returncode,
            0,
        )
        self.assertEqual(self.run_script("done", "--block-id", "IR-base0001", "--reason", "completed").returncode, 0)
        self.assertEqual(self.run_script("done", "--block-id", "IR-snag0001", "--reason", "completed").returncode, 0)

        # 2. Reactivate done base1 via add-base.
        react_base = self.run_script(
            "add-base", "--guide", "20261224-Bridge", "--block-id", "IR-base0001", "--title", "底座1-重激活"
        )
        self.assertEqual(react_base.returncode, 0, react_base.stderr)
        db = json.loads((self.state_dir / "queue.json").read_text(encoding="utf-8"))
        base1 = [it for it in db["items"] if it["blockId"] == "IR-base0001"][0]
        self.assertEqual(base1["status"], "active")
        self.assertIsNone(base1.get("doneReason"))
        self.assertEqual(base1["title"], "底座1-重激活")

        # 3. Reactivate done snag1 via add-snag.
        react_snag = self.run_script(
            "add-snag", "--guide", "20261224-Bridge", "--block-id", "IR-snag0001", "--title", "卡点1-重激活"
        )
        self.assertEqual(react_snag.returncode, 0, react_snag.stderr)
        db = json.loads((self.state_dir / "queue.json").read_text(encoding="utf-8"))
        snag1 = [it for it in db["items"] if it["blockId"] == "IR-snag0001"][0]
        self.assertEqual(snag1["status"], "active")
        self.assertIsNone(snag1.get("doneReason"))

        # 4. Update existing active base1 (must NOT archive itself).
        upd_base = self.run_script(
            "add-base", "--guide", "20261224-Bridge", "--block-id", "IR-base0001", "--title", "底座1-更新", "--priority", "6"
        )
        self.assertEqual(upd_base.returncode, 0, upd_base.stderr)
        upd_data = json.loads(upd_base.stdout)
        self.assertEqual(upd_data["result"]["archivedPreviousBase"], [])

        # 5. Add base2 --replace (archives base1), then reactivate done base1 --replace (archives base2).
        r_b2 = self.run_script(
            "add-base",
            "--guide", "20261224-Bridge",
            "--block-id", "IR-base0002",
            "--title", "底座2",
            "--skip-anchor-check",
            "--replace",
        )
        self.assertEqual(r_b2.returncode, 0, r_b2.stderr)
        r_b1_again = self.run_script(
            "add-base",
            "--guide", "20261224-Bridge",
            "--block-id", "IR-base0001",
            "--title", "底座1-再激活",
            "--replace",
        )
        self.assertEqual(r_b1_again.returncode, 0, r_b1_again.stderr)
        db = json.loads((self.state_dir / "queue.json").read_text(encoding="utf-8"))
        active_bases = [it for it in db["items"] if it.get("guidePointKind") == "base" and it["status"] == "active"]
        self.assertEqual([it["blockId"] for it in active_bases], ["IR-base0001"])
        self.assertIsNone(active_bases[0].get("doneReason"))

        # 6. sync-batch upsert reactivates done snag1.
        self.assertEqual(self.run_script("done", "--block-id", "IR-snag0001", "--reason", "archived").returncode, 0)
        spec_path = Path(self.tmp.name) / "reactivate_spec.json"
        spec_path.write_text(
            json.dumps(
                {
                    "upsert": [
                        {
                            "guide": "20261224-Bridge",
                            "blockId": "IR-snag0001",
                            "title": "卡点1-批处理重激活",
                            "kind": "snag",
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        sb = self.run_script("sync-batch", "--spec", str(spec_path))
        self.assertEqual(sb.returncode, 0, sb.stderr)
        db = json.loads((self.state_dir / "queue.json").read_text(encoding="utf-8"))
        snag_after = [it for it in db["items"] if it["blockId"] == "IR-snag0001"][0]
        self.assertEqual(snag_after["status"], "active")
        self.assertIsNone(snag_after.get("doneReason"))

    def test_r2_b4_rejects_path_traversal_absolute_and_symlink_escape(self) -> None:
        outside_file = Path(self.tmp.name) / "outside.md"
        outside_file.write_text("# secret\noutside line ^IR-outside1\n", encoding="utf-8")

        # 1. Path traversal via ..
        p_trav = self.run_script(
            "add-base",
            "--guide", "../../outside.md",
            "--block-id", "IR-outside1",
            "--title", "越界",
            "--skip-anchor-check",
        )
        self.assertNotEqual(p_trav.returncode, 0)

        # 2. Absolute path outside vault
        p_abs = self.run_script(
            "add-base",
            "--guide", str(outside_file),
            "--block-id", "IR-outside1",
            "--title", "绝对越界",
            "--skip-anchor-check",
        )
        self.assertNotEqual(p_abs.returncode, 0)

        # 3. Symlink inside vault pointing outside vault
        link_path = self.vault / "07_Resource" / "Personal" / "escape_link.md"
        link_path.symlink_to(outside_file)
        p_sym = self.run_script(
            "add-base",
            "--guide", "07_Resource/Personal/escape_link.md",
            "--block-id", "IR-outside1",
            "--title", "软链越界",
            "--skip-anchor-check",
        )
        self.assertNotEqual(p_sym.returncode, 0)

        # 4. Reading helpers must not escape vault either
        self.assertFalse(ir_points.verify_block_exists_in_file(self.vault, "../../outside.md", "IR-outside1"))
        self.assertFalse(ir_points.verify_block_exists_in_file(self.vault, "07_Resource/Personal/escape_link.md", "IR-outside1"))
        self.assertIsNone(ir_points.find_block_section("../../outside.md", "IR-outside1", self.vault))
        self.assertEqual(ir_points.read_guide_frontmatter_status("../../outside.md", self.vault), "active")

    def test_r2_nit2_expands_tilde_in_orca_ir_queue_bin(self) -> None:
        fake_home = Path(self.tmp.name) / "fake_home"
        fake_bin = fake_home / "bin" / "orca-ir-queue"
        fake_bin.parent.mkdir(parents=True)
        fake_bin.write_text("#!/bin/sh\necho '{}'\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"HOME": str(fake_home), "ORCA_IR_QUEUE_BIN": "~/bin/orca-ir-queue"}):
            cmd = ir_points.resolve_orca_cli_command()
        self.assertEqual(cmd, [str(fake_bin)])

    def test_fix1_nit3_run_orca_cli_expands_tilde_in_env_state_dir(self) -> None:
        fake_home = Path(self.tmp.name) / "fake_home_state"
        fake_home.mkdir(parents=True, exist_ok=True)
        captured: Dict[str, Any] = {}

        def fake_run(cmd, **kwargs):
            captured["env"] = kwargs.get("env") or {}
            return subprocess.CompletedProcess(cmd, 0, stdout='{"ok": true}', stderr="")

        with (
            mock.patch.dict(
                os.environ,
                {"HOME": str(fake_home), "ORCA_IR_QUEUE_STATE_DIR": "~/custom-state"},
                clear=False,
            ),
            mock.patch.object(ir_points, "resolve_orca_cli_command", return_value=["orca-ir-queue"]),
            mock.patch.object(subprocess, "run", side_effect=fake_run),
        ):
            res = ir_points.run_orca_cli(["list"], state_dir=None)
        self.assertTrue(res["ok"])
        self.assertEqual(
            captured["env"].get("ORCA_IR_QUEUE_STATE_DIR"),
            str(fake_home / "custom-state"),
        )

    def test_fix1_nit3_sync_batch_replace_active_base_only_for_base_kind(self) -> None:
        spec_path = Path(self.tmp.name) / "replace_kind_spec.json"
        spec_path.write_text(
            json.dumps(
                {
                    "upsert": [
                        {
                            "guide": "20261224-Bridge",
                            "blockId": "IR-base0001",
                            "title": "基础替换",
                            "kind": "base",
                            "replace": True,
                        },
                        {
                            "guide": "20261224-Bridge",
                            "blockId": "IR-snag0001",
                            "title": "卡点不替换基础",
                            "kind": "snag",
                            "replace": True,
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        captured_ops: List[Dict[str, Any]] = []

        def fake_sync(ops, *, state_dir, dry_run):
            captured_ops.extend(ops)
            return {
                "ok": True,
                "results": [
                    {"op": "upsert", "item": {"id": "p1", "sourcePath": "07_Resource/Personal/20261224-Bridge.md", "blockId": "IR-base0001", "guidePointKind": "base", "priority": 5}},
                    {"op": "upsert", "item": {"id": "p2", "sourcePath": "07_Resource/Personal/20261224-Bridge.md", "blockId": "IR-snag0001", "guidePointKind": "snag", "priority": 7}},
                ],
            }

        with (
            mock.patch.object(ir_points, "_run_sync_batch_ops", side_effect=fake_sync),
            mock.patch.object(
                sys,
                "argv",
                ["ir_points.py", "--vault", str(self.vault), "--state-dir", str(self.state_dir), "sync-batch", "--spec", str(spec_path)],
            ),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            rc = ir_points.main()
        self.assertEqual(rc, 0)
        self.assertEqual(len(captured_ops), 2)
        self.assertTrue(captured_ops[0]["replaceActiveBase"])
        self.assertFalse(captured_ops[1]["replaceActiveBase"])


if __name__ == "__main__":
    unittest.main()
