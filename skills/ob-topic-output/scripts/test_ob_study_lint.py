#!/usr/bin/env python3
"""Unit tests for ob_study_lint.py using temporary Obsidian vaults."""

import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ob_study_lint as study_lint  # noqa: E402


ROOT_1 = "11111111-1111-1111-1111-111111111111"
ROOT_2 = "22222222-2222-2222-2222-222222222222"
ROOT_3 = "33333333-3333-3333-3333-333333333333"
ROOT_4 = "44444444-4444-4444-4444-444444444444"
ROOT_5 = "55555555-5555-5555-5555-555555555555"
ROOT_6 = "66666666-6666-6666-6666-666666666666"


class TestObStudyLint(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmpdir.name) / "vault"
        (self.vault / "05_Study").mkdir(parents=True)
        (self.vault / "01_附件" / "image").mkdir(parents=True)
        (self.vault / "06_日志").mkdir(parents=True)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_clean_note_passes_with_zero_issues(self):
        (self.vault / "01_附件" / "image" / "mn_11111111_fig1.png").write_bytes(b"png")
        (self.vault / "05_Study" / "S26Q4_001.md").write_text(
            f"""---
tags:
  - doing
  - Area/人工智能
aliases:
  - 过拟合
mn_roots:
  - {ROOT_1}
状态: 生长中
创建: 2026-12-01
更新: 2026-12-05
publish: true
---
# 过拟合

## 模型复杂度相对数据规模与噪声失衡导致过拟合

正文论证[^1]，附表如下：

![[mn_11111111_fig1.png]]
*图：过拟合示意图*[^1]

## 开放问题

- **交叉验证边界**（`材料缺口`）：补齐学习曲线诊断阈值。

[^1]: `原文直接支持`｜第 1 章 p.49
""",
            encoding="utf-8",
        )
        rep = study_lint.lint_vault(self.vault, today=dt.date(2026, 12, 6))
        self.assertEqual(rep["summary"]["total_notes"], 1)
        self.assertEqual(rep["summary"]["doing_count"], 1)
        self.assertFalse(rep["summary"]["doing_overloaded"])
        self.assertFalse(any(rep["issues"].values()))
        self.assertEqual(rep["summary"]["open_question_counts"]["material_gap"], 1)

    def test_detects_metadata_links_footnotes_images_and_open_questions(self):
        # Create one used mn_ image, one orphan mn_ image, and one non-mn image (should be ignored)
        (self.vault / "01_附件" / "image" / "mn_aaaaaaaa_used.png").write_bytes(b"png")
        (self.vault / "01_附件" / "image" / "mn_bbbbbbbb_orphan.png").write_bytes(b"png")
        (self.vault / "01_附件" / "image" / "manual_diagram.png").write_bytes(b"png")

        # Note 1: stub published & in weave, missing Area/*, stale doing, shared ROOT_1, broken links, footnote issues
        (self.vault / "05_Study" / "S26Q4_001.md").write_text(
            f"""---
tags:
  - doing
aliases:
  - 联合作业分析
mn_roots:
  - {ROOT_1}
状态: 雏形
创建: 2026-11-01
更新: 2026-11-10
publish: true
weave-reading-id: tk-ir-1
---
# 联合作业分析

参考 [[S26Q4_002#不存在的主张|锚点]]、[[S26Q4_999|缺失课题]] 与 [[2026-12-06|日志]]，以及 `[[2026-01-01]]`（代码内忽略）。
引用未定义脚注[^9]，复用图片 ![[mn_aaaaaaaa_used.png]] 与缺失图片 ![[mn_cccccccc_missing.png]]。

```markdown
[[P26_1]] [^88]
```

## 开放问题

- **[MN待办]**：卡片 `A99A011A` 页码为 `p.0` 待核对。
- **反例验证**（`待证假设`）：检验串行解耦是否必然劣化总成本。
- **文献补充**（`材料缺口`）：补读双行布局论文。

[^2]: `原文直接支持`｜孤立脚注定义
""",
            encoding="utf-8",
        )

        # Note 2: overwide mn_roots (6 > 5), shared ROOT_1, long H2, legacy dates
        (self.vault / "05_Study" / "S26Q4_002.md").write_text(
            f"""---
tags:
  - doing
  - Area/设施规划
aliases:
  - 多行布局
mn_roots: [{ROOT_1}, {ROOT_2}, {ROOT_3}, {ROOT_4}, {ROOT_5}, {ROOT_6}]
开始时间: 2026-12-01
---
# 多行布局

## 这是一条故意写得非常长刚好达到二十九个字符从而触发长度提示的句子

正文无脚注。
""",
            encoding="utf-8",
        )

        rep = study_lint.lint_vault(
            self.vault,
            max_roots=5,
            max_doing=1,
            stale_doing_days=14,
            max_h2_len=28,
            today=dt.date(2026, 12, 6),
        )
        iss = rep["issues"]
        self.assertTrue(rep["summary"]["doing_overloaded"])
        self.assertEqual([x["stem"] for x in iss["missing_area_tag"]], ["S26Q4_001"])
        self.assertNotIn("stub_published", iss)
        self.assertEqual([x["stem"] for x in iss["stub_in_weave"]], ["S26Q4_001"])
        self.assertEqual([x["stem"] for x in iss["overwide_mn_roots"]], ["S26Q4_002"])
        self.assertEqual(len(iss["shared_mn_roots"]), 1)
        self.assertEqual(iss["shared_mn_roots"][0]["studies"], ["S26Q4_001", "S26Q4_002"])
        self.assertEqual([x["stem"] for x in iss["legacy_or_missing_status"]], ["S26Q4_002"])

        self.assertEqual(len(iss["broken_study_links"]), 1)
        self.assertEqual(iss["broken_study_links"][0]["target"], "S26Q4_999")
        self.assertEqual(len(iss["broken_h2_links"]), 1)
        self.assertEqual(iss["broken_h2_links"][0]["heading"], "不存在的主张")
        self.assertEqual(len(iss["disallowed_non_study_links"]), 1)
        self.assertEqual(iss["disallowed_non_study_links"][0]["target"], "2026-12-06")

        self.assertEqual(iss["undefined_footnote_refs"], [{"stem": "S26Q4_001", "title": "联合作业分析", "ids": ["9"]}])
        self.assertEqual(iss["orphan_footnote_defs"], [{"stem": "S26Q4_001", "title": "联合作业分析", "ids": ["2"]}])
        self.assertEqual(iss["missing_mn_images"], [{"stem": "S26Q4_001", "filename": "mn_cccccccc_missing.png"}])
        self.assertEqual(iss["orphan_mn_images"], ["mn_bbbbbbbb_orphan.png"])
        self.assertEqual(len(iss["long_h2_headings"]), 1)

        oq = rep["open_questions"]
        self.assertEqual(len(oq["mn_todo"]), 1)
        self.assertEqual(len(oq["hypothesis"]), 1)
        self.assertEqual(len(oq["material_gap"]), 1)

        # Verify --only filters and --json-out CLI
        md_mn = study_lint.render_markdown(rep, only="mn-todos")
        self.assertIn("[MN待办]", md_mn)
        self.assertNotIn("孤立脚注定义", md_mn)

        json_out = Path(self.tmpdir.name) / "lint.json"
        rc = study_lint.main(["--vault", str(self.vault), "--only", "doing", "--json-out", str(json_out)])
        self.assertEqual(rc, 0)
        loaded = json.loads(json_out.read_text(encoding="utf-8"))
        self.assertEqual(loaded["summary"]["total_notes"], 2)

        # Verify --only index + glossary _Avoid_ + next_study_id
        gdir = self.vault / "07_Resource" / "术语" / "areas" / "A08"
        gdir.mkdir(parents=True)
        (gdir / "GLOSSARY.md").write_text(
            "**布局单元**: 排布最小实体。\n_Avoid_: 部门、科室\n",
            encoding="utf-8",
        )
        rep2 = study_lint.lint_vault(vault=self.vault, today=dt.date(2026, 12, 6))
        self.assertEqual(rep2["next_study_id"], "S26Q4_003")
        md_idx = study_lint.render_markdown(rep2, only="index")
        self.assertIn("05_Study 紧凑索引", md_idx)
        self.assertIn("S26Q4_003", md_idx)
        self.assertIn("布局单元 (避: 部门、科室)", md_idx)

    def test_quality_diagnostics_graph_and_prose(self):
        # Hub S26Q4_001 receives 6 unreciprocated incoming links, links out to 0 -> asymmetric hub
        (self.vault / "05_Study" / "S26Q4_001.md").write_text(
            """---
tags:
  - Area/生产系统与仿真
aliases:
  - 优化算法
状态: 生长中
创建: 2026-12-01
更新: 2026-12-13
---
# 优化算法

## 启发式搜索在组合优化中平衡时间与解质量

这是一句简洁正文。
""",
            encoding="utf-8",
        )
        # 6 notes pointing to S26Q4_001; S26Q4_002 also has parenthetical links, long sentence, dense footnotes
        long_sent = "在复杂产线联动建模中，" + "需要同时兼顾工位几何约束与物料搬运距离惩罚" * 7 + "。"
        fn_refs = "".join(f"短句{i}[^f{i}]。" for i in range(1, 11))
        fn_defs = "\n".join(f"[^f{i}]: `原文直接支持`｜第 {i} 页" for i in range(1, 11))
        (self.vault / "05_Study" / "S26Q4_002.md").write_text(
            f"""---
tags:
  - Area/设施规划
aliases:
  - 多行布局
状态: 生长中
创建: 2026-12-01
更新: 2026-12-13
---
# 多行布局

## 多行布局在十三单元后转向两阶段松弛

算法求解可参考（见 [[S26Q4_001#启发式搜索在组合优化中平衡时间与解质量|优化算法]] 与 [[S26Q4_003|双行布局]]）。

{long_sent}

{fn_refs}

{fn_defs}
""",
            encoding="utf-8",
        )
        for idx in range(3, 8):
            (self.vault / "05_Study" / f"S26Q4_00{idx}.md").write_text(
                f"""---
tags:
  - Area/设施规划
aliases:
  - 节点{idx}
状态: 生长中
创建: 2026-12-01
更新: 2026-12-13
---
# 节点{idx}

## 节点{idx}依赖基础算法框架

模型求解依托 [[S26Q4_001|优化算法]] 完成寻优。
""",
                encoding="utf-8",
            )
        # Strict orphan S26Q4_009
        (self.vault / "05_Study" / "S26Q4_009.md").write_text(
            """---
tags:
  - Area/知识管理
aliases:
  - 孤儿卡
状态: 雏形
创建: 2026-12-01
更新: 2026-12-13
---
# 孤儿卡

没有任何链接。
""",
            encoding="utf-8",
        )

        rep = study_lint.lint_vault(self.vault, today=dt.date(2026, 12, 13))
        q = rep["quality"]
        self.assertEqual([x["stem"] for x in q["orphan_notes"]], ["S26Q4_009"])
        self.assertEqual([x["stem"] for x in q["asymmetric_hubs"]], ["S26Q4_001"])
        self.assertEqual(q["asymmetric_hubs"][0]["in_degree"], 6)
        self.assertEqual(q["asymmetric_hubs"][0]["out_degree"], 0)
        self.assertEqual([x["stem"] for x in q["parenthetical_link_notes"]], ["S26Q4_002"])
        self.assertEqual(q["parenthetical_link_notes"][0]["count"], 2)
        self.assertEqual([x["stem"] for x in q["long_sentence_notes"]], ["S26Q4_002"])
        self.assertEqual([x["stem"] for x in q["dense_footnote_notes"]], ["S26Q4_002"])
        self.assertEqual(q["graph"]["h2_study_links"], 1)
        self.assertEqual(q["graph"]["total_parenthetical_links"], 2)

        md_q = study_lint.render_markdown(rep, only="quality")
        self.assertIn("文笔与图谱健康度（建议）", md_q)
        self.assertIn("S26Q4_009", md_q)
        self.assertIn("S26Q4_001", md_q)
        self.assertIn("S26Q4_002", md_q)


if __name__ == "__main__":
    unittest.main()
