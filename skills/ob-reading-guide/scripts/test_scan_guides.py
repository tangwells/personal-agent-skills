#!/usr/bin/env python3
"""Unit tests for ob-reading-guide/scripts/scan_guides.py."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import scan_guides  # noqa: E402


ARCHITECT_SAMPLE = """---
title: 示例架构师阅读指引
date: 2026-12-12
aliases:
  - 装配线平衡认知地图
weave-reading-id: tk-ir-123456
---

## 0. 使用原则：AI 时代架构师认知地图

> - [x] **01 · 分类论文** ([Sec. 2](marginnote4app://note/AAA-111))

## 1. 支柱一：问题分类谱系（现场症状 → 论文按需路由）

| 白天遇到的现场症状 / AI 冒出的卡点 | 对应经典变体与核心概念 | 查阅论文 | 业余 30 分钟只读这里 | 直接丢给 AI（跳过） |
| --- | --- | --- | --- | --- |
| 混流排线连续高配超载 | 混流水平平滑 Type A/C | **09** (2010) | Sec. 2 Table 2 | Sec. 3 方差分析 |
| 站内换工具与跨周期回程 | SUALBSP 闭环换装 | **06** (2013) | Fig. 1 与 Table 1 | 大规模跑分表 |

## 2. 支柱二：建模抽象套路与求解器变慢陷阱

- 避免松散大 M，改用 CP-SAT OnlyEnforceIf。

## 3. 支柱三：算法边界感

- $n \\le 100$ 优先精确求解。

## 4. 白天指挥 AI 的对齐与黑盒验收检查清单（活文档）

### 4.1 开工前 `/grill-me` 建模对齐清单
- [ ] 核对硬约束：占桌长度、互斥与绑定
- [ ] 混流禁用纯 Type D

### 4.2 交付前黑盒验收清单
- [ ] 跑独立校验脚本
- [x] 对抗性压力测试

### 4.3 白天卡点捕获队列

| 日期 | 白天卡点 | 对应路由论文 | 拆解结论 | 反哺位置 |
| --- | --- | --- | --- | --- |
| *示例* | *示例卡点* | *09* | *示例结论* | *4.1* |
| 2026-12-14 | 强绑定导致 AVALANCHE 返回无解 | 03 | | |
"""

LEGACY_SAMPLE = """---
weave-reading-id: tk-ir-999999
---
## 框架

### 1.1 MPM 目标与 ISA-95 标准
- [x] [第1部分](marginnote4app://note/BBB-222)
- [ ] 第3部分第6章 生产运行管理

## 主线 ^IR-legacy123

### 阶段 1：概念骨架
"""


class TestScanGuides(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.guides_dir = Path(self.tmp.name)
        (self.guides_dir / "20261212-装配线平衡阅读指引.md").write_text(
            ARCHITECT_SAMPLE, encoding="utf-8"
        )
        (self.guides_dir / "20261011-制造端MPM系统阅读指引.md").write_text(
            LEGACY_SAMPLE, encoding="utf-8"
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_index_detects_architect_and_legacy(self) -> None:
        guides = scan_guides.load_guides(self.guides_dir)
        self.assertEqual(len(guides), 2)
        by_file = {g["file"]: g for g in guides}

        arch = by_file["20261212-装配线平衡阅读指引.md"]
        self.assertEqual(arch["format"], "architect")
        self.assertEqual(arch["title"], "示例架构师阅读指引")
        self.assertEqual(arch["aliases"], ["装配线平衡认知地图"])
        self.assertEqual(arch["weave_reading_id"], "tk-ir-123456")
        self.assertEqual(len(arch["routing_rows"]), 2)
        self.assertEqual(len(arch["pre_checklist"]), 2)
        self.assertEqual(len(arch["audit_checklist"]), 2)
        self.assertEqual(len(arch["open_snags"]), 1)
        self.assertFalse(arch["open_snags"][0]["resolved"])
        self.assertEqual(arch["progress"]["mn_links"], 1)

        leg = by_file["20261011-制造端MPM系统阅读指引.md"]
        self.assertEqual(leg["format"], "legacy")
        self.assertEqual(leg["title"], "制造端MPM系统阅读指引")
        self.assertEqual(leg["progress"]["done"], 1)
        self.assertEqual(leg["progress"]["total"], 2)

    def test_search_hits_routing_row_and_legacy(self) -> None:
        guides = scan_guides.load_guides(self.guides_dir)
        hits = scan_guides.search_guides(guides, "混流 超载 Type A")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["file"], "20261212-装配线平衡阅读指引.md")
        self.assertEqual(len(hits[0]["matched_routing"]), 1)
        self.assertIn("09", hits[0]["matched_routing"][0]["source"])

        legacy_hits = scan_guides.search_guides(guides, "ISA-95 生产运行管理")
        self.assertTrue(legacy_hits)
        self.assertEqual(legacy_hits[0]["file"], "20261011-制造端MPM系统阅读指引.md")
        self.assertEqual(legacy_hits[0]["format"], "legacy")

    def test_checklist_extraction_architect_and_legacy(self) -> None:
        guides = scan_guides.load_guides(self.guides_dir)
        arch = scan_guides.find_target_guide(guides, "认知地图")
        self.assertIsNotNone(arch)
        assert arch is not None

        pre = scan_guides.extract_section_text(arch, "pre")
        self.assertEqual(len(pre["sections"]), 1)
        self.assertIn("占桌长度", pre["sections"][0]["content"])

        all_sec = scan_guides.extract_section_text(arch, "all")
        self.assertEqual(len(all_sec["sections"]), 3)

        leg = scan_guides.find_target_guide(guides, "MPM")
        self.assertIsNotNone(leg)
        assert leg is not None
        leg_out = scan_guides.extract_section_text(leg, "all")
        self.assertEqual(leg_out["format"], "legacy")
        self.assertTrue(leg_out["headings"])

    def test_cli_json_subcommands(self) -> None:
        script = str(SCRIPT_DIR / "scan_guides.py")
        proc = subprocess.run(
            [sys.executable, script, "--dir", str(self.guides_dir), "index", "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["count"], 2)

        proc2 = subprocess.run(
            [
                sys.executable,
                script,
                "--dir",
                str(self.guides_dir),
                "checklist",
                "--target",
                "装配线平衡",
                "--section",
                "audit",
                "--json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        chk = json.loads(proc2.stdout)
        self.assertEqual(len(chk["sections"]), 1)
        self.assertIn("独立校验脚本", chk["sections"][0]["content"])


if __name__ == "__main__":
    unittest.main()
