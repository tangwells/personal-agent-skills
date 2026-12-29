#!/usr/bin/env python3
"""Unit tests for ob-reading-guide/scripts/ir_points.py bridge support."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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


def build_deck(points) -> str:
    return json.dumps(
        {
            "schemaVersion": 1,
            "topicId": "deck-reading-guide",
            "topicName": "阅读指引精读",
            "updatedAt": "2026-12-24T00:00:00.000Z",
            "deck": {"description": "test"},
            "points": points,
        },
        ensure_ascii=False,
    )


def build_point(rel_path: str, block_id, status: str = "new", kind: str = "base"):
    pt = {
        "id": "chunk-test0001",
        "pointType": "chunk-entry",
        "materialId": "vault-src-test",
        "source": {"path": rel_path, "type": "markdown"},
        "timestamps": {
            "createdAt": "2026-12-24T00:00:00.000Z",
            "updatedAt": "2026-12-24T00:00:00.000Z",
            "lastInteractionAt": None,
        },
        "relations": {"topicIds": ["deck-reading-guide"]},
        "schedule": {"status": status, "manualPriority": 5},
        "userData": {"title": "测试阅读点"},
    }
    if block_id:
        pt["metadata"] = {"obsidianBlockId": block_id, "guidePointKind": kind}
    return pt


class TestIrPointsBridge(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp.name) / "vault"
        self.guides = self.vault / "07_Resource" / "Personal"
        self.points_dir = self.vault / "01_附件" / "weave Incremental reading" / "points"
        self.guides.mkdir(parents=True)
        self.points_dir.mkdir(parents=True)
        (self.guides / "20261224-Bridge.md").write_text(BRIDGE_GUIDE, encoding="utf-8")
        (self.guides / "20261224-Dormant.md").write_text(
            BRIDGE_GUIDE.replace("status: active", "status: dormant"), encoding="utf-8"
        )
        (self.points_dir / "阅读指引精读.irdeck").write_text(
            build_deck(
                [
                    build_point(
                        "07_Resource/Personal/20261224-Bridge.md", "IR-base0001"
                    ),
                    build_point(
                        "07_Resource/Personal/20261224-Dormant.md", None, status="done"
                    ),
                ]
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_script(self, *args, check=False):
        return subprocess.run(
            [sys.executable, str(SCRIPT_DIR / "ir_points.py"), "--vault", str(self.vault), *args],
            capture_output=True,
            text=True,
            check=check,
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

    def test_add_base_reports_bridge_section_and_snag_kind(self) -> None:
        proc = self.run_script(
            "add-base",
            "--guide",
            "20261224-Bridge",
            "--block-id",
            "IR-base0001",
            "--title",
            "底座1",
            "--dry-run",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["result"]["section"], "2.1 冷启动底座")
        self.assertEqual(data["result"]["guideStatus"], "active")
        self.assertNotIn("sectionWarning", data["result"])

        snag = self.run_script(
            "add-snag",
            "--guide",
            "20261224-Bridge",
            "--block-id",
            "IR-snag0001",
            "--title",
            "卡点1",
            "--dry-run",
        )
        self.assertEqual(snag.returncode, 0, snag.stderr)
        snag_data = json.loads(snag.stdout)
        self.assertEqual(snag_data["result"]["section"], "2.2 白天卡点队列")

    def test_cleanup_personal_dry_run_removes_no_block_residual(self) -> None:
        proc = self.run_script("cleanup-personal", "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        removed = data["removedWholeGuidePoints"]
        self.assertEqual(len(removed), 1)
        self.assertEqual(removed[0]["path"], "07_Resource/Personal/20261224-Dormant.md")
        self.assertIn("阅读指引精读.irdeck", data["commit"]["wouldWriteDecks"])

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

    def test_done_by_guide_archives_all_active_points(self) -> None:
        proc = self.run_script("done", "--guide", "20261224-Bridge", "--reason", "archived", "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(len(data["result"]["completed"]), 1)
        self.assertEqual(data["result"]["completed"][0]["blockId"], "IR-base0001")
        self.assertEqual(data["result"]["completed"][0]["doneReason"], "archived")

    def test_done_removes_unparented_point_and_keeps_parented_done(self) -> None:
        deck_path = self.points_dir / "阅读指引精读.irdeck"
        parented = build_point("07_Resource/Personal/20261224-Bridge.md", "IR-parented", status="new")
        parented["id"] = "chunk-parented1"
        parented["relations"]["parentPointId"] = "chunk-root0001"
        unparented = build_point("07_Resource/Personal/20261224-Bridge.md", "IR-orphan01", status="new")
        unparented["id"] = "chunk-orphan01"
        unparented["relations"]["parentPointId"] = None
        deck_path.write_text(build_deck([parented, unparented]), encoding="utf-8")

        res1 = self.run_script(
            "--force-offline", "done", "--block-id", "IR-orphan01", "--no-reload"
        )
        self.assertEqual(res1.returncode, 0, res1.stderr)
        d1 = json.loads(res1.stdout)
        self.assertTrue(d1["result"]["completed"][0].get("removedUnparented"))
        ids_after_1 = [p["id"] for p in json.loads(deck_path.read_text(encoding="utf-8"))["points"]]
        self.assertEqual(ids_after_1, ["chunk-parented1"])

        res2 = self.run_script(
            "--force-offline", "done", "--block-id", "IR-parented", "--no-reload"
        )
        self.assertEqual(res2.returncode, 0, res2.stderr)
        d2 = json.loads(res2.stdout)
        self.assertNotIn("removedUnparented", d2["result"]["completed"][0])
        pts_after_2 = json.loads(deck_path.read_text(encoding="utf-8"))["points"]
        self.assertEqual(len(pts_after_2), 1)
        self.assertEqual(pts_after_2[0]["schedule"]["status"], "done")

    def test_sync_batch_respects_dormant_guard_and_force(self) -> None:
        spec_path = Path(self.tmp.name) / "spec.json"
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
                    "upsert": [
                        {
                            "guide": "20261224-Dormant",
                            "blockId": "IR-base0002",
                            "title": "底座2",
                            "kind": "base",
                            "force": True,
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        forced = self.run_script(
            "sync-batch", "--spec", str(spec_path), "--skip-anchor-check", "--dry-run"
        )
        self.assertEqual(forced.returncode, 0, forced.stderr)
        forced_data = json.loads(forced.stdout)
        self.assertEqual(len(forced_data["upserted"]), 1)
        self.assertEqual(forced_data["upserted"][0]["blockId"], "IR-base0002")

    def test_reschedule_days_schedule_date_preserves_priority_and_notes(self) -> None:
        # Enrich IR-base0001 with priorityScore, nextReviewAt, and notes link
        deck_path = self.points_dir / "阅读指引精读.irdeck"
        deck = json.loads(deck_path.read_text(encoding="utf-8"))
        pt = deck["points"][0]
        pt["schedule"]["priorityScore"] = 7
        pt["schedule"]["manualPriority"] = 7
        pt["schedule"]["nextReviewAt"] = "2026-12-20T04:00:00.000Z"
        pt["metadata"]["notes"] = "[[07_Resource/Personal/20261224-Bridge.md#^IR-base0001|底座1]]"
        deck_path.write_text(json.dumps(deck, ensure_ascii=False), encoding="utf-8")

        # 1) --dry-run writes nothing
        before = deck_path.read_text(encoding="utf-8")
        dry = self.run_script(
            "--force-offline",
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
        self.assertEqual(dry_data["result"]["intervalDays"], 3)
        self.assertEqual(deck_path.read_text(encoding="utf-8"), before)

        # 2) apply with default --days (2) and --no-reload
        res = self.run_script(
            "--force-offline",
            "reschedule",
            "--block-id", "^IR-base0001",
            "--today", "2026-12-26",
            "--reason", "跳过顺延",
            "--no-reload",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        res_data = json.loads(res.stdout)
        self.assertEqual(res_data["result"]["scheduleDate"], "2026-12-28")
        self.assertEqual(res_data["result"]["intervalDays"], 2)
        self.assertEqual(res_data["result"]["priorityScore"], 7)
        self.assertEqual(res_data["result"]["manualPriority"], 7)
        self.assertEqual(res_data["result"]["status"], "new")
        self.assertFalse(res_data["commit"]["reloaded"])

        saved = json.loads(deck_path.read_text(encoding="utf-8"))["points"][0]
        self.assertEqual(saved["schedule"]["priorityScore"], 7)
        self.assertEqual(saved["schedule"]["manualPriority"], 7)
        self.assertEqual(saved["schedule"]["status"], "new")
        self.assertEqual(saved["schedule"]["intervalDays"], 2)
        self.assertEqual(saved["schedule"]["nextReviewAt"], ir_points.date_key_to_iso("2026-12-28"))
        self.assertIsNotNone(saved["schedule"]["lastReviewedAt"])
        self.assertEqual(saved["metadata"]["rescheduleReason"], "跳过顺延")
        self.assertIn("#^IR-base0001", saved["metadata"]["notes"])

        # 3) --schedule-date overrides
        res_sd = self.run_script(
            "--force-offline",
            "reschedule",
            "--block-id", "IR-base0001",
            "--schedule-date", "2027-01-02",
            "--today", "2026-12-26",
            "--no-reload",
        )
        self.assertEqual(res_sd.returncode, 0, res_sd.stderr)
        sd_data = json.loads(res_sd.stdout)
        self.assertEqual(sd_data["result"]["scheduleDate"], "2027-01-02")
        self.assertEqual(sd_data["result"]["intervalDays"], 7)

        # 4) Reject invalid --days 0 and unknown blockId
        bad_days = self.run_script("reschedule", "--block-id", "IR-base0001", "--days", "0", "--dry-run")
        self.assertEqual(bad_days.returncode, 1)
        self.assertIn("positive integer", bad_days.stderr)

        missing = self.run_script("reschedule", "--block-id", "IR-missing", "--dry-run")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("No reading point found", missing.stderr)

    def test_reschedule_rejects_done_point(self) -> None:
        deck_path = self.points_dir / "阅读指引精读.irdeck"
        deck = json.loads(deck_path.read_text(encoding="utf-8"))
        deck["points"][0]["schedule"]["status"] = "done"
        deck_path.write_text(json.dumps(deck, ensure_ascii=False), encoding="utf-8")

        proc = self.run_script("reschedule", "--block-id", "IR-base0001", "--days", "2", "--dry-run")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("not active", proc.stderr)

    def test_sync_batch_supports_reschedule_and_no_reload(self) -> None:
        spec_path = Path(self.tmp.name) / "spec-resched.json"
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
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = self.run_script("--force-offline", "sync-batch", "--spec", str(spec_path), "--no-reload")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(len(data["rescheduled"]), 1)
        self.assertEqual(data["rescheduled"][0]["blockId"], "IR-base0001")
        self.assertEqual(data["rescheduled"][0]["scheduleDate"], "2026-12-27")
        self.assertEqual(data["rescheduled"][0]["priorityScore"], None)
        self.assertEqual(data["rescheduled"][0]["manualPriority"], 5)
        self.assertEqual(data["rescheduled"][0]["reason"], "异步等 MN 裁原文")
        self.assertFalse(data["commit"]["reloaded"])

    def test_is_obsidian_running_returns_false_on_timeout(self) -> None:
        from unittest import mock

        with mock.patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["pgrep", "-x", "Obsidian"], timeout=30),
        ):
            self.assertFalse(ir_points.is_obsidian_running())


if __name__ == "__main__":
    unittest.main()
