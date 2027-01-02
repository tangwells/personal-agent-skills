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


ARCHITECT_SAMPLE_NO_IR_ID = ARCHITECT_SAMPLE.replace("weave-reading-id: tk-ir-123456\n", "")


BRIDGE_SAMPLE = """---
title: 装配线平衡衔接单阅读指引
date: 2026-12-24
aliases:
  - 装配线平衡阅读衔接单
guide_format: bridge
projects:
  - P26_4
status: active
---

## 1. 问题锚点与外包边界

上游绑定 [[P26_4]]（`04_Project/`）。核心问题：白天装配线平衡建模卡点时该读哪几页。直接交给 AI：求解器 API 编码与 NP-hard 推导证明，跳过不学。

## 2. 行动队列

### 2.1 冷启动底座

- **01 · Boysen et al. (2008)**（约 20 分钟）—— 只看 Sec. 2 Table 2，拿下变体谱系 ^IR-base0001
- **02 · Glock et al. (2019)**（约 20 分钟）—— 只看 Sec. 1，建立学习曲线雷达 ✅ 2026-12-20 → [[S01-学习曲线]]

### 2.2 白天卡点队列

- **2026-12-24｜待补读**：强绑定导致 AVALANCHE 返回无解｜路由：**01** · Sec. 3 ^IR-snag0001
    - 结论：
    - 落点：

## 3. 症状 → 材料按需路由表

| 现场症状 / 困惑 | 材料编号 | 30 分钟只读页段 | 直接跳过 |
| --- | --- | --- | --- |
| 混流超载 | **01** | Sec. 2 Table 2 | Sec. 3 方差分析 |

## 4. 产出与资产追踪

- 常青课题：[[S01-学习曲线]]（`05_Study/`）
- 技术契约：[[P26_4-技术契约]]（`SPEC.md`）

## 5. 材料索引

1. **`[底座]`** Boysen et al. (2008) ([Sec. 2](marginnote4app://note/AAA-111))
"""


BRIDGE_DORMANT_SAMPLE = BRIDGE_SAMPLE.replace("status: active", "status: dormant")


BRIDGE_DORMANT_MINIMAL = """---
title: 休眠衔接单阅读指引
date: 2026-12-24
guide_format: bridge
projects:
  - P26_4
status: dormant
---

## 1. 问题锚点与外包边界

上游绑定 [[P26_4]]；核心问题：验证休眠状态排期。直接交给 AI：推导证明，跳过不学。

## 2. 行动队列

### 2.1 冷启动底座

- **01 · X 论文**（约 20 分钟）—— 只看 Sec. 1 ^IR-base0001

### 2.2 白天卡点队列

（空）

## 3. 症状 → 材料按需路由表

| 现场症状 / 困惑 | 材料编号 | 30 分钟只读页段 | 直接跳过 |
| --- | --- | --- | --- |

## 4. 产出与资产追踪

（空）

## 5. 材料索引

1. **`[底座]`** X 论文
"""


BRIDGE_NO_FRONTMATTER_FORMAT = BRIDGE_SAMPLE.replace(
    "guide_format: bridge\n", ""
).replace("projects:\n  - P26_4\n", "").replace("status: active\n", "")


FAKE_ORCA_LIST_CLI = """#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

if os.environ.get("FAKE_CLI_ERROR"):
    print(json.dumps({"ok": False, "code": "CLI_ERROR", "error": os.environ["FAKE_CLI_ERROR"]}), file=sys.stderr)
    sys.exit(2)

state_dir = Path(os.environ["ORCA_IR_QUEUE_STATE_DIR"])
db_path = state_dir / "queue.json"
items = []
if db_path.is_file():
    items = json.loads(db_path.read_text(encoding="utf-8")).get("items", [])

args = sys.argv[1:]
sk = "all"
st = "all"
for i, tok in enumerate(args):
    if tok == "--source-kind" and i + 1 < len(args):
        sk = args[i + 1]
    elif tok == "--status" and i + 1 < len(args):
        st = args[i + 1]

out = [
    it for it in items
    if (sk == "all" or it.get("sourceKind") == sk)
    and (st == "all" or it.get("status") == st)
]
print(json.dumps({"ok": True, "items": out}, ensure_ascii=False))
"""


def build_queue_item(rel_path: str, block_id, status: str = "active", kind: str = "base", item_id: str = "ir-test0001"):
    return {
        "id": item_id,
        "kind": "input",
        "sourceKind": "guide",
        "sourceRoot": "vault",
        "sourcePath": rel_path,
        "blockId": block_id,
        "guidePointKind": kind,
        "status": status,
        "priority": 5 if kind == "base" else 7,
        "title": "测试阅读点",
    }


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
        self.assertNotIn("weave_reading_id", arch)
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

    def test_split_table_row_handles_escaped_pipes_code_and_wikilinks(self) -> None:
        row = r"| 症状 `a | b` | [[20261214-Building effective AI agents\|底座]] | **01** | Sec. 2 \| Fig. 1 | 跳过 |"
        cells = scan_guides.split_table_row(row)
        self.assertEqual(len(cells), 5)
        self.assertEqual(cells[0], "症状 `a | b`")
        self.assertEqual(cells[1], "[[20261214-Building effective AI agents|底座]]")
        self.assertEqual(cells[2], "**01**")
        self.assertEqual(cells[3], "Sec. 2 | Fig. 1")
        self.assertEqual(cells[4], "跳过")

        row_unescaped_wl = "| 症状 | [[NoteName|Alias]] | **02** | Sec. 3 | 跳过 |"
        cells2 = scan_guides.split_table_row(row_unescaped_wl)
        self.assertEqual(len(cells2), 5)
        self.assertEqual(cells2[1], "[[NoteName|Alias]]")

    def test_clips_scan_and_tier_classification(self) -> None:
        clips_dir = self.guides_dir / "Clips"
        clips_dir.mkdir()
        (clips_dir / "20261214-Building effective AI agents.md").write_text(
            "---\n"
            "title: Building effective AI agents\n"
            "source: https://www.anthropic.com/research/building-effective-agents\n"
            "published: 2024-12-19\n"
            "tags:\n"
            "  - AI-Agent\n"
            "---\n"
            "## 摘要\nSummary\n"
            "## What are agents?\nBody\n"
            "### Workflow: Routing\nBody\n",
            encoding="utf-8",
        )
        (clips_dir / "20261207-工程复盘.md").write_text(
            "---\n"
            "title: Harness Engineering 实践\n"
            "source: https://zhuanlan.zhihu.com/p/123456\n"
            "---\n"
            "## 核心公式\nBody\n",
            encoding="utf-8",
        )
        (clips_dir / "20261030-澳门一日游.md").write_text(
            "---\ntitle: 澳门美食\nsource: https://example.com/macau\n---\n## 美食\n",
            encoding="utf-8",
        )

        hits = scan_guides.search_clips(clips_dir, query="agent harness", top_k=10)
        self.assertEqual(len(hits), 2)
        by_file = {h["file"]: h for h in hits}
        self.assertEqual(by_file["20261214-Building effective AI agents.md"]["tier"], "T1")
        self.assertEqual(
            by_file["20261214-Building effective AI agents.md"]["headings"],
            ["What are agents?", "Workflow: Routing"],
        )
        self.assertEqual(by_file["20261207-工程复盘.md"]["tier"], "T2")

        script = str(SCRIPT_DIR / "scan_guides.py")
        proc = subprocess.run(
            [sys.executable, script, "clips", "--clips-dir", str(clips_dir), "-q", "agent", "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["clips"][0]["tier"], "T1")

    def test_verify_wikilinks_pass_and_fail(self) -> None:
        vault = Path(self.tmp.name) / "vault"
        personal = vault / "07_Resource" / "Personal"
        clips = vault / "07_Resource" / "Clips"
        personal.mkdir(parents=True)
        clips.mkdir(parents=True)
        (clips / "20261214-Valid Clip.md").write_text("# Valid\n", encoding="utf-8")

        good_guide = ARCHITECT_SAMPLE_NO_IR_ID + "\n## 5. 材料索引\n1. [[20261214-Valid Clip#Valid]]\n"
        (personal / "20261214-Good.md").write_text(good_guide, encoding="utf-8")

        script = str(SCRIPT_DIR / "scan_guides.py")
        ok_proc = subprocess.run(
            [sys.executable, script, "--vault", str(vault), "verify", "--skip-ir", "--json"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(ok_proc.returncode, 0)
        ok_data = json.loads(ok_proc.stdout)
        self.assertTrue(ok_data["ok"])
        self.assertFalse(ok_data["ir_checked"])
        self.assertEqual(ok_data["wikilinks_checked"], 1)

        bad_guide = ARCHITECT_SAMPLE_NO_IR_ID + "\n## 5. 材料索引\n1. [[20261214-Missing Clip]]\n"
        (personal / "20261214-Bad.md").write_text(bad_guide, encoding="utf-8")

        bad_proc = subprocess.run(
            [sys.executable, script, "--vault", str(vault), "verify", "--skip-ir", "-t", "Bad", "--json"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(bad_proc.returncode, 1)
        bad_data = json.loads(bad_proc.stdout)
        self.assertFalse(bad_data["ok"])
        self.assertEqual(bad_data["issues"][0]["kind"], "broken_wikilink")
        self.assertIn("20261214-Missing Clip", bad_data["issues"][0]["detail"])

    def test_bridge_format_detection_and_parsing(self) -> None:
        guides_dir = Path(self.tmp.name) / "bridge"
        guides_dir.mkdir()
        (guides_dir / "20261224-装配线平衡衔接单阅读指引.md").write_text(
            BRIDGE_SAMPLE, encoding="utf-8"
        )

        guides = scan_guides.load_guides(guides_dir)
        self.assertEqual(len(guides), 1)
        g = guides[0]
        self.assertEqual(g["format"], "bridge")
        self.assertEqual(g["status"], "active")
        self.assertEqual(g["projects"], ["P26_4"])
        self.assertEqual(g["aliases"], ["装配线平衡阅读衔接单"])

        self.assertEqual(len(g["base_items"]), 2)
        self.assertEqual(g["base_items"][0]["block_id"], "IR-base0001")
        self.assertFalse(g["base_items"][0]["done"])
        self.assertTrue(g["base_items"][1]["done"])
        self.assertEqual(g["progress"]["base_done"], 1)

        self.assertEqual(len(g["open_snags"]), 1)
        sn = g["open_snags"][0]
        self.assertEqual(sn["status"], "待补读")
        self.assertTrue(sn["needs_ir"])
        self.assertEqual(sn["block_id"], "IR-snag0001")
        self.assertEqual(sn["date"], "2026-12-24")

        self.assertEqual(len(g["routing_rows"]), 1)
        row = g["routing_rows"][0]
        self.assertIn("混流超载", row["symptom"])
        self.assertIn("01", row["source"])
        self.assertEqual(row["read_target"], "Sec. 2 Table 2")
        self.assertIn("方差分析", row["skip"])

        self.assertEqual(g["asset_count"], 2)
        targets = [lk["target"] for lk in g["asset_links"]]
        self.assertIn("S01-学习曲线", targets)
        self.assertIn("P26_4-技术契约", targets)

    def test_bridge_detected_via_headings_without_frontmatter_format(self) -> None:
        guides_dir = Path(self.tmp.name) / "bridge-headings"
        guides_dir.mkdir()
        (guides_dir / "20261224-无格式字段衔接单.md").write_text(
            BRIDGE_NO_FRONTMATTER_FORMAT, encoding="utf-8"
        )
        guides = scan_guides.load_guides(guides_dir)
        self.assertEqual(guides[0]["format"], "bridge")
        self.assertEqual(guides[0]["status"], "active")
        self.assertEqual(guides[0]["projects"], [])

    def test_anchor_priority_1_line_end_block_id(self) -> None:
        rel = "07_Resource/Personal/20261224-Bridge.md"
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "- [ ] 强绑定导致无解 ^IR-snag0001",
                rel,
                "2.2 白天卡点队列",
            ),
            {"kind": "block", "value": "IR-snag0001"},
        )
        # Trailing whitespace is tolerated, and line-end block ID beats wikilink refs.
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "- 卡点 [[20261224-Bridge#^other-block]] [[20261224-Bridge#Sec. 3]] ^IR-self-01   ",
                rel,
                "2.2 白天卡点队列",
            ),
            {"kind": "block", "value": "IR-self-01"},
        )
        # Standalone Obsidian block ID lines match Priority 1 block directly.
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "^IR-base0001",
                rel,
                "2.1 冷启动底座",
            ),
            {"kind": "block", "value": "IR-base0001"},
        )
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "   ^IR-base0002   ",
                rel,
                "2.1 冷启动底座",
            ),
            {"kind": "block", "value": "IR-base0002"},
        )
        # Stripping inline code must not fabricate a trailing block ID on raw lines.
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "- 复杂度 `n`^2",
                rel,
                "2.2 白天卡点队列",
            ),
            {"kind": "snippet", "value": "复杂度 `n`^2"},
        )
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "- 说明 ^IR-01 `备注`",
                rel,
                "2.2 白天卡点队列",
            ),
            {"kind": "snippet", "value": "说明 ^IR-01 `备注`"},
        )

    def test_anchor_priority_1_same_source_wikilink_block_ref(self) -> None:
        rel = "07_Resource/Personal/20261224-Bridge.md"
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "- 卡点见 [[20261224-Bridge#^blk-ref-01|别名]]",
                rel,
                "2.2 白天卡点队列",
            ),
            {"kind": "block", "value": "blk-ref-01"},
        )
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "- 卡点见 [[07_Resource/Personal/20261224-Bridge.md#^blk-ref-02]]",
                rel,
                "2.2 白天卡点队列",
            ),
            {"kind": "block", "value": "blk-ref-02"},
        )
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "- 同页自引用 [[#^blk-self]]",
                rel,
                "2.2 白天卡点队列",
            ),
            {"kind": "block", "value": "blk-self"},
        )
        # A block ref to another note is not eligible; fall through to snippet.
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "- 卡点见 [[OtherNote#^blk-other]]",
                rel,
                "2.2 白天卡点队列",
            ),
            {"kind": "snippet", "value": "卡点见 [[OtherNote#^blk-other]]"},
        )
        # Inline code is not a real wikilink.
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "- 示例 `[[20261224-Bridge#^fake-code]]` 说明",
                rel,
                "2.2 白天卡点队列",
            ),
            {"kind": "snippet", "value": "示例 `[[20261224-Bridge#^fake-code]]` 说明"},
        )

    def test_anchor_priority_2_same_source_wikilink_heading_ref(self) -> None:
        rel = "07_Resource/Personal/20261224-Bridge.md"
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "- 详见 [[20261224-Bridge#2.2 白天卡点队列]]",
                rel,
                "2.2 白天卡点队列",
            ),
            {"kind": "heading", "value": "2.2 白天卡点队列"},
        )
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "- 详见 [[07_Resource/Personal/20261224-Bridge#3. 路由表|跳转]]",
                rel,
                "2.2 白天卡点队列",
            ),
            {"kind": "heading", "value": "3. 路由表"},
        )
        # Same-source block ref outranks a same-source heading ref.
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "- 见 [[20261224-Bridge#Sec. 3]] 与 [[20261224-Bridge#^blk-win]]",
                rel,
                "2.2 白天卡点队列",
            ),
            {"kind": "block", "value": "blk-win"},
        )
        # A heading link to another note is not eligible; fall through to snippet.
        self.assertEqual(
            scan_guides.extract_anchor_from_line(
                "- 见 [[OtherNote#Sec. 3]]",
                rel,
                "2.2 白天卡点队列",
            ),
            {"kind": "snippet", "value": "见 [[OtherNote#Sec. 3]]"},
        )
        # Degenerate empty-after-normalization targets must not be misclassified as self-refs.
        for bad_self_link in ("- 见 [[/#H]]", "- 见 [[.md#H]]", "- 见 [[./#H]]"):
            with self.subTest(line=bad_self_link):
                self.assertEqual(
                    scan_guides.extract_anchor_from_line(
                        bad_self_link,
                        rel,
                        "2.2 白天卡点队列",
                    ),
                    {"kind": "snippet", "value": bad_self_link.lstrip("- ")},
                )

    def test_anchor_priority_3_snippet_strips_prefixes_and_collapses_whitespace(self) -> None:
        rel = "07_Resource/Personal/20261224-Bridge.md"
        cases = {
            "- [ ]   强绑定   导致无解\t边界": "强绑定 导致无解 边界",
            "- [x] 已完成卡点": "已完成卡点",
            "- 普通列表卡点": "普通列表卡点",
            "* 星号列表卡点": "星号列表卡点",
            "1. 编号列表卡点": "编号列表卡点",
            "> - [ ] 引用块卡点": "引用块卡点",
            "[ ] 无项目符号复选框卡点": "无项目符号复选框卡点",
        }
        self.assertEqual(len(cases), 7)
        for line, expected in cases.items():
            with self.subTest(line=line):
                self.assertEqual(
                    scan_guides.extract_anchor_from_line(line, rel, "2.2 白天卡点队列"),
                    {"kind": "snippet", "value": expected},
                )

    def test_anchor_snippet_truncates_to_80_chars(self) -> None:
        rel = "07_Resource/Personal/20261224-Bridge.md"
        body = "卡" * 60 + " " + "A" * 40
        anchor = scan_guides.extract_anchor_from_line(f"- [ ] {body}", rel, "2.2 白天卡点队列")
        self.assertIsNotNone(anchor)
        assert anchor is not None
        self.assertEqual(anchor["kind"], "snippet")
        self.assertLessEqual(len(anchor["value"]), 80)
        self.assertEqual(anchor["value"], ("卡" * 60 + " " + "A" * 19))

    def test_anchor_empty_after_prefix_falls_back_to_nearest_heading(self) -> None:
        rel = "07_Resource/Personal/20261224-Bridge.md"
        for empty_line in ("- [ ]", "- [x]   ", "- ", "* ", "1. "):
            with self.subTest(line=empty_line):
                self.assertEqual(
                    scan_guides.extract_anchor_from_line(empty_line, rel, "2.2 白天卡点队列"),
                    {"kind": "heading", "value": "2.2 白天卡点队列"},
                )

        guide_text = "\n".join(
            [
                "## 2. 行动队列",
                "### 2.2 白天卡点队列",
                "- [ ]",
            ]
        )
        self.assertEqual(
            scan_guides.extract_anchor_for_line(guide_text, rel, 3),
            {"kind": "heading", "value": "2.2 白天卡点队列"},
        )

    def test_anchor_none_boundaries(self) -> None:
        rel = "07_Resource/Personal/20261224-Bridge.md"
        self.assertIsNone(scan_guides.extract_anchor_from_line("- [ ]", rel, None))
        self.assertIsNone(scan_guides.extract_anchor_from_line("", rel, ""))
        guide_text = "## 2. 行动队列\n\n- 无锚点说明\n"
        self.assertIsNone(scan_guides.extract_anchor_for_block(guide_text, rel, "IR-missing"))
        self.assertIsNone(scan_guides.extract_anchor_for_line(guide_text, rel, 99))
        fm_guide = "\n".join(
            [
                "---",
                "title: frontmatter 忽略",
                "guide_format: bridge",
                "---",
                "## 2. 行动队列",
                "- 正文行",
            ]
        )
        self.assertIsNone(scan_guides.extract_anchor_for_line(fm_guide, rel, 1))
        self.assertIsNone(scan_guides.extract_anchor_for_line(fm_guide, rel, 2))
        self.assertIsNone(scan_guides.extract_anchor_for_line(fm_guide, rel, 4))
        self.assertEqual(
            scan_guides.extract_anchor_for_line(fm_guide, rel, 6),
            {"kind": "snippet", "value": "正文行"},
        )

    def test_normalize_source_anchor_strict_validation(self) -> None:
        self.assertEqual(
            scan_guides.normalize_source_anchor({"kind": "block", "value": "IR-snag0001"}),
            {"kind": "block", "value": "IR-snag0001"},
        )
        self.assertEqual(
            scan_guides.normalize_source_anchor({"kind": "heading", "value": "  Sec. 2  "}),
            {"kind": "heading", "value": "Sec. 2"},
        )
        self.assertEqual(
            scan_guides.normalize_source_anchor({"kind": "snippet", "value": "  强绑定\t 导致无解  "}),
            {"kind": "snippet", "value": "强绑定 导致无解"},
        )
        # Non-string kind/value must be rejected instead of silently coerced with str().
        invalid_cases = [
            {"kind": ["block"], "value": "IR-snag0001"},
            {"kind": "block", "value": ["IR-snag0001"]},
            {"kind": True, "value": "IR-snag0001"},
            {"kind": "block", "value": 123},
            {"kind": "heading", "value": False},
            {"kind": "snippet", "value": None},
            # Invalid block IDs
            {"kind": "block", "value": "^IR-snag0001"},
            {"kind": "block", "value": "IR_bad"},
            {"kind": "block", "value": "IR bad"},
            {"kind": "block", "value": ""},
            # Multiline or empty headings
            {"kind": "heading", "value": "line1\nline2"},
            {"kind": "heading", "value": "line1\rline2"},
            {"kind": "heading", "value": "   "},
            # Multiline, empty, or over-length snippets
            {"kind": "snippet", "value": "a\nb"},
            {"kind": "snippet", "value": "a\rb"},
            {"kind": "snippet", "value": "   "},
            {"kind": "snippet", "value": "x" * 81},
        ]
        self.assertEqual(len(invalid_cases), 17)
        for bad in invalid_cases:
            with self.subTest(bad=bad):
                self.assertIsNone(scan_guides.normalize_source_anchor(bad))

    def test_extract_source_anchor_from_vault_file_by_block_id(self) -> None:
        vault = Path(self.tmp.name) / "anchor-vault"
        personal = vault / "07_Resource" / "Personal"
        personal.mkdir(parents=True)
        guide = personal / "20261224-Bridge.md"
        guide.write_text(
            "\n".join(
                [
                    "---",
                    "title: 锚点测试",
                    "guide_format: bridge",
                    "status: active",
                    "---",
                    "## 2. 行动队列",
                    "### 2.1 冷启动底座",
                    "- [ ] 底座卡点说明 ^IR-base0001",
                    "### 2.2 白天卡点队列",
                    "- [ ] 卡点说明 ^IR-snag0001",
                    "- 复杂度 `n`^2",
                    "- 说明 ^IR-01 `备注`",
                    "```",
                    "- 代码块占位 ^IR-code0001",
                    "```",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        rel = "07_Resource/Personal/20261224-Bridge.md"
        self.assertEqual(
            scan_guides.extract_source_anchor(vault, rel, "IR-snag0001"),
            {"kind": "block", "value": "IR-snag0001"},
        )
        self.assertEqual(
            scan_guides.extract_source_anchor(vault, rel, "^IR-base0001"),
            {"kind": "block", "value": "IR-base0001"},
        )
        self.assertIsNone(scan_guides.extract_source_anchor(vault, rel, "IR-code0001"))
        self.assertIsNone(scan_guides.extract_source_anchor(vault, rel, "IR-01"))
        self.assertIsNone(scan_guides.extract_source_anchor(vault, rel, "IR-missing"))
        self.assertIsNone(
            scan_guides.extract_source_anchor(vault, "../outside.md", "IR-snag0001")
        )

    def test_index_status_filter_cli(self) -> None:
        guides_dir = Path(self.tmp.name) / "status-filter"
        guides_dir.mkdir()
        (guides_dir / "20261224-ActiveBridge.md").write_text(BRIDGE_SAMPLE, encoding="utf-8")
        (guides_dir / "20261224-DormantBridge.md").write_text(
            BRIDGE_DORMANT_SAMPLE, encoding="utf-8"
        )
        (guides_dir / "20261224-Architect.md").write_text(
            ARCHITECT_SAMPLE_NO_IR_ID, encoding="utf-8"
        )

        script = str(SCRIPT_DIR / "scan_guides.py")
        active = subprocess.run(
            [sys.executable, script, "--dir", str(guides_dir), "index", "--status", "active", "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        active_data = json.loads(active.stdout)
        self.assertEqual(active_data["count"], 2)
        self.assertEqual({g["status"] for g in active_data["guides"]}, {"active"})

        dormant = subprocess.run(
            [sys.executable, script, "--dir", str(guides_dir), "index", "--status", "dormant", "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        dormant_data = json.loads(dormant.stdout)
        self.assertEqual(dormant_data["count"], 1)
        self.assertEqual(dormant_data["guides"][0]["file"], "20261224-DormantBridge.md")
        self.assertEqual(dormant_data["guides"][0]["projects"], ["P26_4"])

    def _make_fake_cli_env(self, base_dir: Path, items):
        import os
        import stat

        state_dir = base_dir / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "queue.json").write_text(
            json.dumps({"schemaVersion": 1, "items": items}, ensure_ascii=False),
            encoding="utf-8",
        )
        cli = base_dir / "fake-orca-ir-queue"
        cli.write_text(FAKE_ORCA_LIST_CLI, encoding="utf-8")
        cli.chmod(cli.stat().st_mode | stat.S_IEXEC)
        env = os.environ.copy()
        env["ORCA_IR_QUEUE_BIN"] = str(cli)
        env["ORCA_IR_QUEUE_STATE_DIR"] = str(state_dir)
        return env, state_dir

    def test_verify_flags_dormant_guide_with_active_ir_points(self) -> None:
        vault = Path(self.tmp.name) / "vault-dormant"
        personal = vault / "07_Resource" / "Personal"
        personal.mkdir(parents=True)
        (vault / "04_Project").mkdir(parents=True)
        (vault / "04_Project" / "P26_4.md").write_text("# P26_4\n", encoding="utf-8")

        (personal / "20261224-DormantBridge.md").write_text(
            BRIDGE_DORMANT_MINIMAL, encoding="utf-8"
        )
        env, state_dir = self._make_fake_cli_env(
            vault.parent / "dormant-ir",
            [
                build_queue_item(
                    "07_Resource/Personal/20261224-DormantBridge.md",
                    "IR-base0001",
                    status="active",
                    kind="base",
                )
            ],
        )

        script = str(SCRIPT_DIR / "scan_guides.py")
        proc = subprocess.run(
            [sys.executable, script, "--vault", str(vault), "verify", "--json"],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ir_checked"])
        kinds = {i["kind"] for i in data["issues"]}
        self.assertIn("dormant_guide_active_ir", kinds)

        # Same guide but with all points done must not raise the dormant issue.
        (state_dir / "queue.json").write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "items": [
                        build_queue_item(
                            "07_Resource/Personal/20261224-DormantBridge.md",
                            "IR-base0001",
                            status="done",
                            kind="base",
                        )
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc2 = subprocess.run(
            [sys.executable, script, "--vault", str(vault), "verify", "--json"],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        data2 = json.loads(proc2.stdout)
        self.assertTrue(data2["ok"])

    def test_verify_flags_dangling_point_and_base_wip_exceeded(self) -> None:
        vault = Path(self.tmp.name) / "vault-wip"
        personal = vault / "07_Resource" / "Personal"
        personal.mkdir(parents=True)
        (vault / "04_Project").mkdir(parents=True)
        (vault / "04_Project" / "P26_4.md").write_text("# P26_4\n", encoding="utf-8")
        (vault / "04_Project" / "P26_4-技术契约.md").write_text("# SPEC\n", encoding="utf-8")
        (vault / "05_Study").mkdir(parents=True)
        (vault / "05_Study" / "S01-学习曲线.md").write_text("# S01\n", encoding="utf-8")
        (personal / "20261224-Bridge.md").write_text(BRIDGE_SAMPLE, encoding="utf-8")

        env, _ = self._make_fake_cli_env(
            vault.parent / "wip-ir",
            [
                build_queue_item("07_Resource/Personal/20261224-Bridge.md", "IR-base0001", "active", "base", "ir-1"),
                build_queue_item("07_Resource/Personal/20261224-Bridge.md", "IR-missing99", "active", "base", "ir-2"),
                build_queue_item("07_Resource/Personal/20261224-Bridge.md", "IR-snag0001", "active", "snag", "ir-3"),
            ],
        )
        script = str(SCRIPT_DIR / "scan_guides.py")
        proc = subprocess.run(
            [sys.executable, script, "--vault", str(vault), "verify", "--json"],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        kinds = {i["kind"] for i in data["issues"]}
        self.assertIn("dangling_ir_point", kinds)
        self.assertIn("base_wip_exceeded", kinds)

    def test_verify_flags_stale_active_and_untracked_open_snag(self) -> None:
        vault = Path(self.tmp.name) / "vault-snag"
        personal = vault / "07_Resource" / "Personal"
        personal.mkdir(parents=True)
        (vault / "04_Project").mkdir(parents=True)
        (vault / "04_Project" / "P26_4.md").write_text("# P26_4\n", encoding="utf-8")
        (vault / "04_Project" / "P26_4-技术契约.md").write_text("# SPEC\n", encoding="utf-8")
        (vault / "05_Study").mkdir(parents=True)
        (vault / "05_Study" / "S01-学习曲线.md").write_text("# S01\n", encoding="utf-8")
        guide_text = BRIDGE_SAMPLE.replace(
            "建立学习曲线雷达 ✅ 2026-12-20 → [[S01-学习曲线]]",
            "建立学习曲线雷达 ✅ 2026-12-20 → [[S01-学习曲线]] ^IR-donebase",
        )
        (personal / "20261224-Bridge.md").write_text(guide_text, encoding="utf-8")

        env, _ = self._make_fake_cli_env(
            vault.parent / "snag-ir",
            [
                build_queue_item("07_Resource/Personal/20261224-Bridge.md", "IR-donebase", "active", "base", "ir-1"),
            ],
        )
        script = str(SCRIPT_DIR / "scan_guides.py")
        proc = subprocess.run(
            [sys.executable, script, "--vault", str(vault), "verify", "--json"],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        kinds = {i["kind"] for i in data["issues"]}
        self.assertIn("stale_active_ir_point", kinds)
        self.assertIn("untracked_open_snag", kinds)

    def test_verify_skip_ir_and_cli_error_convergence(self) -> None:
        vault = Path(self.tmp.name) / "vault-err"
        personal = vault / "07_Resource" / "Personal"
        personal.mkdir(parents=True)
        (vault / "04_Project").mkdir(parents=True)
        (vault / "04_Project" / "P26_4.md").write_text("# P26_4\n", encoding="utf-8")
        (vault / "04_Project" / "P26_4-技术契约.md").write_text("# SPEC\n", encoding="utf-8")
        (vault / "05_Study").mkdir(parents=True)
        (vault / "05_Study" / "S01-学习曲线.md").write_text("# S01\n", encoding="utf-8")
        (personal / "20261224-Bridge.md").write_text(BRIDGE_SAMPLE, encoding="utf-8")

        env, _ = self._make_fake_cli_env(vault.parent / "err-ir", [])
        env["FAKE_CLI_ERROR"] = "boom"
        script = str(SCRIPT_DIR / "scan_guides.py")
        proc = subprocess.run(
            [sys.executable, script, "--vault", str(vault), "verify", "--json"],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        self.assertIn("ir_cli_error", {i["kind"] for i in data["issues"]})

        proc_skip = subprocess.run(
            [sys.executable, script, "--vault", str(vault), "verify", "--skip-ir", "--json"],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc_skip.returncode, 0, proc_skip.stderr)
        data_skip = json.loads(proc_skip.stdout)
        self.assertFalse(data_skip["ir_checked"])

    def test_verify_flags_active_bridge_missing_projects(self) -> None:
        vault = Path(self.tmp.name) / "vault-noprojects"
        personal = vault / "07_Resource" / "Personal"
        personal.mkdir(parents=True)
        guide = BRIDGE_SAMPLE.replace(
            "projects:\n  - P26_4\n", ""
        )
        (personal / "20261224-NoProjects.md").write_text(guide, encoding="utf-8")

        script = str(SCRIPT_DIR / "scan_guides.py")
        proc = subprocess.run(
            [sys.executable, script, "--vault", str(vault), "verify", "--json"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        kinds = {i["kind"] for i in data["issues"]}
        self.assertIn("bridge_missing_projects", kinds)

    def test_checklist_bridge_moved_message(self) -> None:
        guides_dir = Path(self.tmp.name) / "bridge-checklist"
        guides_dir.mkdir()
        (guides_dir / "20261224-装配线平衡衔接单阅读指引.md").write_text(
            BRIDGE_SAMPLE, encoding="utf-8"
        )
        script = str(SCRIPT_DIR / "scan_guides.py")
        proc = subprocess.run(
            [sys.executable, script, "--dir", str(guides_dir), "checklist", "--target", "衔接单", "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["format"], "bridge")
        self.assertEqual(data["sections"], [])
        self.assertEqual(len(data["asset_links"]), 2)

        plain = subprocess.run(
            [sys.executable, script, "--dir", str(guides_dir), "checklist", "--target", "衔接单"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("技术契约", plain.stdout)
        self.assertIn("SPEC.md", plain.stdout)

    def test_r2_b4_verify_rejects_outside_path_and_symlink_escape(self) -> None:
        vault = Path(self.tmp.name) / "vault-escape"
        personal = vault / "07_Resource" / "Personal"
        personal.mkdir(parents=True)
        outside = Path(self.tmp.name) / "outside_secret.md"
        outside.write_text("secret ^IR-leak001\n", encoding="utf-8")
        link_path = personal / "link_escape.md"
        link_path.symlink_to(outside)

        guide = BRIDGE_SAMPLE
        (personal / "20261224-Bridge.md").write_text(guide, encoding="utf-8")

        fake_bin = Path(self.tmp.name) / "fake_orca_escape.py"
        fake_bin.write_text(
            "#!/usr/bin/env python3\n"
            "import json\n"
            "print(json.dumps({'ok': True, 'items': [\n"
            "  {'id': 'p-trav', 'sourceKind': 'guide', 'sourcePath': '../../outside_secret.md', 'blockId': 'IR-leak001', 'guidePointKind': 'snag', 'status': 'active'},\n"
            "  {'id': 'p-abs', 'sourceKind': 'guide', 'sourcePath': " + repr(str(outside)) + ", 'blockId': 'IR-leak001', 'guidePointKind': 'snag', 'status': 'active'},\n"
            "  {'id': 'p-sym', 'sourceKind': 'guide', 'sourcePath': '07_Resource/Personal/link_escape.md', 'blockId': 'IR-leak001', 'guidePointKind': 'snag', 'status': 'active'},\n"
            "]}))\n",
            encoding="utf-8",
        )
        fake_bin.chmod(0o755)
        import os
        env = os.environ.copy()
        env["ORCA_IR_QUEUE_BIN"] = str(fake_bin)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_DIR / "scan_guides.py"), "--vault", str(vault), "verify", "--json"],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        kinds = [i["kind"] for i in data["issues"]]
        self.assertEqual(kinds.count("invalid_ir_path"), 3)

    def test_r2_nit2_expands_tilde_in_orca_ir_queue_bin(self) -> None:
        import os
        from unittest import mock

        fake_home = Path(self.tmp.name) / "sg_home"
        fake_bin = fake_home / "bin" / "orca-ir-queue"
        fake_bin.parent.mkdir(parents=True)
        fake_bin.write_text("#!/bin/sh\necho '{}'\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"HOME": str(fake_home), "ORCA_IR_QUEUE_BIN": "~/bin/orca-ir-queue"}):
            cmd = scan_guides._resolve_orca_cli_command()
        self.assertEqual(cmd, [str(fake_bin)])

    def test_fix1_nit4_verify_rejects_outside_path_without_block_id(self) -> None:
        vault = Path(self.tmp.name) / "vault-escape-nobid"
        personal = vault / "07_Resource" / "Personal"
        personal.mkdir(parents=True)
        outside = Path(self.tmp.name) / "outside_nobid.md"
        outside.write_text("secret no block id\n", encoding="utf-8")
        link_path = personal / "link_escape_nobid.md"
        link_path.symlink_to(outside)
        (personal / "20261224-Bridge.md").write_text(BRIDGE_SAMPLE, encoding="utf-8")

        fake_bin = Path(self.tmp.name) / "fake_orca_escape_nobid.py"
        fake_bin.write_text(
            "#!/usr/bin/env python3\n"
            "import json\n"
            "print(json.dumps({'ok': True, 'items': [\n"
            "  {'id': 'p-nb-trav', 'sourceKind': 'guide', 'sourcePath': '../../outside_nobid.md', 'blockId': None, 'guidePointKind': 'base', 'status': 'active'},\n"
            "  {'id': 'p-nb-abs', 'sourceKind': 'guide', 'sourcePath': " + repr(str(outside)) + ", 'guidePointKind': 'snag', 'status': 'active'},\n"
            "  {'id': 'p-nb-sym', 'sourceKind': 'guide', 'sourcePath': '07_Resource/Personal/link_escape_nobid.md', 'blockId': '', 'guidePointKind': 'snag', 'status': 'active'},\n"
            "]}))\n",
            encoding="utf-8",
        )
        fake_bin.chmod(0o755)
        import os
        env = os.environ.copy()
        env["ORCA_IR_QUEUE_BIN"] = str(fake_bin)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_DIR / "scan_guides.py"), "--vault", str(vault), "verify", "--json"],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        data = json.loads(proc.stdout)
        kinds = [i["kind"] for i in data["issues"]]
        self.assertEqual(kinds.count("invalid_ir_path"), 3)


if __name__ == "__main__":
    unittest.main()
