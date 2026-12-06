#!/usr/bin/env python3
"""Unit tests for audit_areas.py using Python stdlib only."""

from __future__ import annotations

import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import audit_areas as aa  # noqa: E402


class TestAuditAreas(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmp.name)
        (self.vault / "03_Area" / "A07").mkdir(parents=True)
        (self.vault / "03_Area" / "A08").mkdir(parents=True)
        (self.vault / "03_Area" / "A09").mkdir(parents=True)
        (self.vault / "04_Project").mkdir(parents=True)
        (self.vault / "05_Study").mkdir(parents=True)
        (self.vault / "08_假设").mkdir(parents=True)
        (self.vault / "10_Archive" / "Area").mkdir(parents=True)

        # Archived A06 should be ignored
        (self.vault / "10_Archive" / "Area" / "A06.md").write_text(
            "---\ntype: area\narea_id: A06\nstatus: archived\n---\n",
            encoding="utf-8",
        )

        # Active Area pages
        (self.vault / "03_Area" / "A07" / "A07.md").write_text(
            "---\ntype: area\narea_id: A07\nstatus: active\naliases:\n  - \"#Area/工作研究\"\n---\n",
            encoding="utf-8",
        )
        (self.vault / "03_Area" / "A08" / "A08.md").write_text(
            "---\ntype: area\narea_id: A08\nstatus: active\naliases:\n  - \"#Area/设施规划\"\n---\n",
            encoding="utf-8",
        )
        (self.vault / "03_Area" / "A09" / "A09.md").write_text(
            "---\ntype: area\narea_id: A09\nstatus: active\naliases:\n  - \"#Area/生产系统与仿真\"\n---\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_staleness_and_pseudo_active_and_green_muting(self) -> None:
        (self.vault / "03_Area" / "A07" / "A07-基线.md").write_text(
            "---\ndoc_type: baseline\narea: A07\ntags:\n  - Area/工作研究\nstatus: active\n"
            "review_cycle_days: 90\nhuman_verified_at: 2026-12-01\nai_last_scanned_at:\n---\n"
            "## 签核与决策日志\n- 2026-12-01 | 签核 | 正常\n",
            encoding="utf-8",
        )
        # Yellow (100 days old) + pseudo_active
        (self.vault / "03_Area" / "A08" / "A08-基线.md").write_text(
            "---\ndoc_type: baseline\narea: A08\ntags:\n  - Area/设施规划\nstatus: active\n"
            "review_cycle_days: 90\nhuman_verified_at: 2026-08-27\nai_last_scanned_at: 2026-11-30\n---\n"
            "## 签核与决策日志\n- 2026-08-27 | 签核 | 季度签核\n",
            encoding="utf-8",
        )
        # Red (200 days old)
        (self.vault / "03_Area" / "A09" / "A09-基线.md").write_text(
            "---\ndoc_type: baseline\narea: A09\ntags:\n  - Area/生产系统与仿真\nstatus: active\n"
            "review_cycle_days: 90\nhuman_verified_at: 2026-05-19\n---\n",
            encoding="utf-8",
        )

        report = aa.run_audit(self.vault, "monthly", dt.date(2026, 12, 5))
        self.assertEqual(report["green_areas"], ["A07"])
        lights = {b["area"]: b["light"] for b in report["staleness_alerts"]}
        self.assertEqual(lights, {"A08": "yellow", "A09": "red"})
        self.assertEqual([b["area"] for b in report["pseudo_active_alerts"]], ["A08"])
        md = aa.render_markdown(report)
        self.assertIn("1/3 个领域基线正常（A07）", md)
        self.assertIn("🔴 红灯熔断", md)
        self.assertIn("⚠️ 伪活跃预警", md)

    def test_writeback_audit_dual_source_and_exempt(self) -> None:
        (self.vault / "03_Area" / "A07" / "A07-基线.md").write_text(
            "---\ndoc_type: baseline\narea: A07\ntags:\n  - Area/工作研究\nstatus: active\n"
            "human_verified_at: 2026-11-01\n---\n",
            encoding="utf-8",
        )
        (self.vault / "03_Area" / "A08" / "A08-基线.md").write_text(
            "---\ndoc_type: baseline\narea: A08\ntags:\n  - Area/设施规划\nstatus: active\n"
            "human_verified_at: 2026-12-01\n---\n",
            encoding="utf-8",
        )
        (self.vault / "03_Area" / "A09" / "A09-基线.md").write_text(
            "---\ndoc_type: baseline\narea: A09\ntags:\n  - Area/生产系统与仿真\nstatus: active\n"
            "human_verified_at: 2026-12-01\n---\n",
            encoding="utf-8",
        )

        # Project done >7d ago without writeback -> red
        (self.vault / "04_Project" / "P26_1.md").write_text(
            "---\ntags:\n  - done\n  - Area/工作研究\n结束时间: 2026-11-20\n---\n",
            encoding="utf-8",
        )
        # Exempt project -> ignored
        (self.vault / "04_Project" / "P26_2.md").write_text(
            "---\ntags:\n  - done\n  - Area/工作研究\n结束时间: 2026-11-10\nbaseline_writeback: exempt\n---\n",
            encoding="utf-8",
        )
        # Hypothesis 成立 >7d ago without writeback -> red
        (self.vault / "08_假设" / "H26Q4_001.md").write_text(
            "---\n状态: 成立\ntags:\n  - Area/工作研究\n更新: 2026-11-25\n---\n",
            encoding="utf-8",
        )

        report = aa.run_audit(self.vault, "weekly", dt.date(2026, 12, 5))
        ids = {(w["source_type"], w["id"]) for w in report["writeback_issues"]}
        self.assertEqual(ids, {("project", "P26_1"), ("hypothesis", "H26Q4_001")})

    def test_cross_area_depends_on_and_quarterly_stats(self) -> None:
        (self.vault / "03_Area" / "A07" / "A07-基线.md").write_text(
            "---\ndoc_type: baseline\narea: A07\ntags:\n  - Area/工作研究\nstatus: active\n"
            "human_verified_at: 2026-12-04\n---\n"
            "## 签核与决策日志\n- 2026-12-04 | 回写 | 更新标准工时口径\n- 2026-10-01 | 签核 | Q4初审\n",
            encoding="utf-8",
        )
        (self.vault / "03_Area" / "A08" / "A08-基线.md").write_text(
            "---\ndoc_type: baseline\narea: A08\ntags:\n  - Area/设施规划\nstatus: active\n"
            "human_verified_at: 2026-12-01\n---\n",
            encoding="utf-8",
        )
        (self.vault / "03_Area" / "A09" / "A09-基线.md").write_text(
            "---\ndoc_type: baseline\narea: A09\ntags:\n  - Area/生产系统与仿真\nstatus: active\n"
            'human_verified_at: 2026-11-20\ndepends_on:\n  - "[[A07-基线]]"\n---\n',
            encoding="utf-8",
        )

        report = aa.run_audit(self.vault, "quarterly", dt.date(2026, 12, 5))
        self.assertEqual(len(report["cross_area_candidates"]), 1)
        cand = report["cross_area_candidates"][0]
        self.assertEqual(cand["upstream_area"], "A07")
        self.assertEqual(cand["downstream_area"], "A09")

        a07_stat = [s for s in report["quarterly_stats"] if s["area"] == "A07"][0]
        self.assertEqual(a07_stat["decisions_90d"], 2)
        self.assertEqual(a07_stat["quarters"], {"2026Q4": 2})

    def test_empty_scalars_done_exempt_and_broken_depends_on(self) -> None:
        # Empty scalar fields (area:, status:, review_cycle_days:) must parse as "", not []
        fm, _ = aa.parse_frontmatter(
            "---\ndoc_type: baseline\narea:\nstatus:\nreview_cycle_days:\ndepends_on: []\n---\n"
        )
        self.assertEqual(fm["area"], "")
        self.assertEqual(fm["status"], "")
        self.assertEqual(fm["review_cycle_days"], "")
        self.assertEqual(fm["depends_on"], [])

        # Baselines + broken depends_on
        (self.vault / "03_Area" / "A07" / "A07-基线.md").write_text(
            "---\ndoc_type: baseline\narea: A07\ntags:\n  - Area/工作研究\nstatus: active\n"
            "human_verified_at: 2026-12-01\n---\n",
            encoding="utf-8",
        )
        (self.vault / "03_Area" / "A08" / "A08-基线.md").write_text(
            "---\ndoc_type: baseline\narea: A08\ntags:\n  - Area/设施规划\nstatus: active\n"
            "human_verified_at: 2026-12-01\n---\n",
            encoding="utf-8",
        )
        (self.vault / "03_Area" / "A09" / "A09-基线.md").write_text(
            "---\ndoc_type: baseline\narea: A09\ntags:\n  - Area/生产系统与仿真\nstatus: active\n"
            'human_verified_at: 2026-12-01\ndepends_on:\n  - "[[不存在的上游基线]]"\n---\n',
            encoding="utf-8",
        )

        # Project with baseline_writeback: done should be exempted
        (self.vault / "04_Project" / "P26_9.md").write_text(
            "---\ntags:\n  - done\n  - Area/工作研究\n结束时间: 2026-11-10\nbaseline_writeback: done\n---\n",
            encoding="utf-8",
        )

        report = aa.run_audit(self.vault, "weekly", dt.date(2026, 12, 5))
        self.assertEqual(report["writeback_issues"], [])
        self.assertEqual(len(report["broken_depends_on"]), 1)
        self.assertEqual(report["broken_depends_on"][0]["downstream_area"], "A09")
        self.assertNotIn("A09", report["green_areas"])
        md = aa.render_markdown(report)
        self.assertIn("跨 Area 依赖断链", md)


if __name__ == "__main__":
    unittest.main()
