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

[^1]: `原文直接支持`｜第 1 章 p.49, [过拟合](marginnote4app://note/11111111-1111-1111-1111-111111111111)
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

    def test_governance_blocking_checks_status_mn_openq_and_glossary_avoid(self):
        gdir = self.vault / "07_Resource" / "术语" / "areas" / "A08"
        gdir.mkdir(parents=True)
        (gdir / "GLOSSARY.md").write_text(
            "**布局单元**: 排布最小实体。\n_Avoid_: 部门、科室\n",
            encoding="utf-8",
        )
        # Note with invalid status
        (self.vault / "05_Study" / "S26Q4_101.md").write_text(
            """---
tags:
  - Area/设施规划
状态: 待内化
创建: 2026-12-20
更新: 2026-12-20
---
# 非法状态测试

正文。
""",
            encoding="utf-8",
        )
        # Note with 生长中 missing marginnote4app:// link and missing ## 开放问题, plus _Avoid_ hit
        (self.vault / "05_Study" / "S26Q4_102.md").write_text(
            """---
tags:
  - Area/设施规划
状态: 生长中
创建: 2026-12-20
更新: 2026-12-20
---
# 禁用词与缺项测试

## 正文误用了禁用词

这个部门应当改成布局单元，而 `科室` 在行内代码中应被忽略。
""",
            encoding="utf-8",
        )
        # Note with 常青 having valid MN link and ## 开放问题 -> clean on new gates
        (self.vault / "05_Study" / "S26Q4_103.md").write_text(
            """---
tags:
  - Area/设施规划
状态: 常青
创建: 2026-12-20
更新: 2026-12-20
---
# 合规常青测试

## 布局单元必须保持语义边界清晰

依据来源[^1]。

## 开放问题

- **边界**（`材料缺口`）：暂无。

[^1]: `原文直接支持`｜p.10 [卡](marginnote4app://note/11111111-1111-1111-1111-111111111111)
""",
            encoding="utf-8",
        )

        rep = study_lint.lint_vault(self.vault, today=dt.date(2026, 12, 27))
        iss = rep["issues"]
        self.assertEqual([x["stem"] for x in iss["invalid_status"]], ["S26Q4_101"])
        self.assertEqual(iss["invalid_status"][0]["status"], "待内化")
        self.assertEqual([x["stem"] for x in iss["missing_mn_footnotes"]], ["S26Q4_102"])
        self.assertEqual([x["stem"] for x in iss["missing_open_questions"]], ["S26Q4_102"])
        self.assertEqual(len(iss["glossary_avoid_hits"]), 1)
        self.assertEqual(iss["glossary_avoid_hits"][0]["stem"], "S26Q4_102")
        self.assertEqual(iss["glossary_avoid_hits"][0]["avoid_word"], "部门")

        md_issues = study_lint.render_markdown(rep, only="issues")
        self.assertIn("非法 `状态` 值", md_issues)
        self.assertIn("缺少有效 `marginnote4app://` 溯源", md_issues)
        self.assertIn("缺少 `## 开放问题`", md_issues)
        self.assertIn("正文命中术语禁用词 `_Avoid_`", md_issues)

    def test_glossary_absent_does_not_false_positive(self):
        (self.vault / "05_Study" / "S26Q4_104.md").write_text(
            """---
tags:
  - Area/设施规划
状态: 雏形
创建: 2026-12-20
更新: 2026-12-20
---
# 无术语目录

这里出现部门科室都不会报错。
""",
            encoding="utf-8",
        )
        rep = study_lint.lint_vault(self.vault, today=dt.date(2026, 12, 27))
        self.assertEqual(rep["issues"]["glossary_avoid_hits"], [])

    def test_nested_list_indent_check_and_exemptions(self):
        # Note with 2-space, 3-space, and 6-space nested lists (should be blocked)
        bad_note = self.vault / "05_Study" / "S26Q4_201.md"
        bad_note.write_text(
            """---
tags:
  - Area/设施规划
aliases:
  - 缩进违规
  - 别名二
状态: 生长中
创建: 2026-12-20
更新: 2026-12-27
---
# 缩进违规

## 列表缩进须用四空格或制表符

- 一级项
  - 二空格子项
   * 三空格子项
    - 四空格合规子项
      - 六空格子项
        - 八空格合规子项
\t- Tab 合规子项
  1. 二空格编号子项

来源[^1]。

## 开放问题

- **边界**（`材料缺口`）：待补。

[^1]: `原文直接支持`｜[卡](marginnote4app://note/11111111-1111-1111-1111-111111111111)
""",
            encoding="utf-8",
        )
        # Note with only compliant lists and exempted blocks (should pass cleanly)
        good_note = self.vault / "05_Study" / "S26Q4_202.md"
        good_note.write_text(
            """---
tags:
  - Area/设施规划
aliases:
  - 缩进豁免
状态: 生长中
创建: 2026-12-20
更新: 2026-12-27
---
# 缩进豁免

## 代码块引用与公式块均不误报

- 一级合规项
    - 二级四空格
        - 三级八空格
\t- 二级 Tab
  *斜体不误报*

```markdown
- 代码块内
  - 2 空格豁免
   - 3 空格豁免
```

~~~yaml
aliases:
  - 波形围栏豁免
~~~

> - 引用块一级
>   - 引用块 2 空格豁免

$$
  - 公式块豁免
$$

| 列一 | 列二 |
| --- | --- |
|   - 表格豁免 | 值 |

来源[^1]。

## 开放问题

- **边界**（`材料缺口`）：暂无。

[^1]: `原文直接支持`｜[卡](marginnote4app://note/11111111-1111-1111-1111-111111111111)
""",
            encoding="utf-8",
        )
        rep = study_lint.lint_vault(self.vault, today=dt.date(2026, 12, 27))
        hits = rep["issues"]["nested_list_indent_issues"]
        self.assertEqual(len(hits), 4, hits)
        self.assertTrue(all(h["stem"] == "S26Q4_201" for h in hits))
        self.assertEqual([h["line"] for h in hits], [16, 17, 19, 22])
        self.assertEqual([h["indent"] for h in hits], [2, 3, 6, 2])
        self.assertTrue(all("4 空格或 1 Tab" in h["message"] for h in hits))

        md_issues = study_lint.render_markdown(rep, only="issues")
        self.assertIn("正文嵌套列表缩进违规", md_issues)
        self.assertIn("S26Q4_201:L16", md_issues)

    def _make_note(
        self,
        stem: str,
        *,
        status: str = "生长中",
        h2_titles=None,
        extra_body: str = "",
        mn_roots=None,
        waiver_fm: str = "",
        title: str = "测试课题",
    ) -> Path:
        h2_titles = h2_titles or []
        mn_roots = mn_roots or [ROOT_1]
        roots_yaml = "\n".join(f"  - {r}" for r in mn_roots)
        sections = "\n\n".join(f"## {h}\n\n段落内容。" for h in h2_titles)
        waiver_block = (waiver_fm.rstrip() + "\n") if waiver_fm else ""
        content = (
            f"---\n"
            f"tags:\n  - Area/设施规划\n"
            f"mn_roots:\n{roots_yaml}\n"
            f"状态: {status}\n"
            f"创建: 2026-12-01\n"
            f"更新: 2026-12-27\n"
            f"{waiver_block}"
            f"---\n"
            f"# {title}\n\n"
            f"{sections}\n\n"
            f"{extra_body}\n"
        )
        p = self.vault / "05_Study" / f"{stem}.md"
        p.write_text(content, encoding="utf-8")
        return p

    def test_bloat_status_filtering_and_h2_exclusions(self):
        # 雏形 with 8 H2 should be excluded from bloat entirely
        self._make_note(
            "S26Q4_301",
            status="雏形",
            h2_titles=[f"雏形章节{i}" for i in range(1, 9)],
        )
        # 生长中 with 4 core H2 + all boilerplate H2s + fenced code block H2s -> ok (not flagged)
        self._make_note(
            "S26Q4_302",
            status="生长中",
            h2_titles=[
                "核心一",
                "核心二",
                "核心三",
                "开放问题处理机制",
                "开放问题",
                "参考资料",
                "相关笔记：补充",
                "延伸阅读 (2026)",
                "变更记录",
                "版本记录 - v1",
            ],
            extra_body=(
                "```markdown\n## 代码块假标题一\n## 代码块假标题二\n```\n"
                "~~~markdown\n## 波形假标题\n~~~\n"
            ),
        )
        # Unknown status excluded
        self._make_note(
            "S26Q4_303",
            status="归档",
            h2_titles=[f"归档章节{i}" for i in range(1, 9)],
        )
        rep = study_lint.lint_vault(self.vault, today=dt.date(2026, 12, 27))
        self.assertEqual(rep["bloat"]["red"], [])
        self.assertEqual(rep["bloat"]["yellow"], [])
        self.assertEqual(rep["bloat"]["waived"], [])

        # Quiet on green in all/quality; concise green in bloat
        self.assertNotIn("课题膨胀诊断", study_lint.render_markdown(rep, only="all"))
        self.assertNotIn("课题膨胀诊断", study_lint.render_markdown(rep, only="quality"))
        md_bloat = study_lint.render_markdown(rep, only="bloat")
        self.assertIn("课题膨胀诊断", md_bloat)
        self.assertIn("绿灯", md_bloat)

    def test_bloat_thresholds_and_custom_cli_flags(self):
        # Yellow via H2 (5)
        self._make_note("S26Q4_311", status="生长中", h2_titles=[f"主张{i}" for i in range(1, 6)])
        # Yellow via chars (>= 7000, < 10000)
        self._make_note(
            "S26Q4_312",
            status="常青",
            h2_titles=["核心一", "核心二"],
            extra_body="字" * 7100,
        )
        # Yellow via mn_roots > 5
        self._make_note(
            "S26Q4_313",
            status="生长中",
            h2_titles=["核心一", "核心二"],
            mn_roots=[ROOT_1, ROOT_2, ROOT_3, ROOT_4, ROOT_5, ROOT_6],
        )
        # Red via H2 (7)
        self._make_note("S26Q4_314", status="常青", h2_titles=[f"主张{i}" for i in range(1, 8)])
        # Red via chars (>= 10000)
        self._make_note(
            "S26Q4_315",
            status="生长中",
            h2_titles=["核心一"],
            extra_body="文" * 10100,
        )

        rep = study_lint.lint_vault(self.vault, today=dt.date(2026, 12, 27))
        red_stems = [x["stem"] for x in rep["bloat"]["red"]]
        yellow_stems = [x["stem"] for x in rep["bloat"]["yellow"]]
        self.assertEqual(set(red_stems), {"S26Q4_314", "S26Q4_315"})
        self.assertEqual(set(yellow_stems), {"S26Q4_311", "S26Q4_312", "S26Q4_313"})

        bloat_entries = rep["bloat"]["red"] + rep["bloat"]["yellow"]
        self.assertEqual(len(bloat_entries), 5)
        for entry in bloat_entries:
            for key in (
                "stem",
                "title",
                "rel_path",
                "status",
                "level",
                "h2_core",
                "body_chars",
                "mn_roots_count",
                "h2_list",
                "reasons",
                "waiver_expired",
            ):
                self.assertIn(key, entry)
            self.assertFalse(entry["waiver_expired"])

        # CLI outputs for --only bloat / quality / all and custom thresholds
        json_out = Path(self.tmpdir.name) / "bloat_custom.json"
        rc = study_lint.main(
            [
                "--vault",
                str(self.vault),
                "--only",
                "bloat",
                "--warn-h2",
                "8",
                "--red-h2",
                "10",
                "--warn-chars",
                "8000",
                "--red-chars",
                "12000",
                "--max-roots",
                "6",
                "--today",
                "2026-12-27",
                "--json-out",
                str(json_out),
            ]
        )
        self.assertEqual(rc, 0)
        loaded = json.loads(json_out.read_text(encoding="utf-8"))
        self.assertEqual(loaded["bloat"]["red"], [])
        self.assertEqual([x["stem"] for x in loaded["bloat"]["yellow"]], ["S26Q4_315"])
        self.assertIn("课题膨胀诊断", study_lint.render_markdown(rep, only="quality"))
        self.assertIn("课题膨胀诊断", study_lint.render_markdown(rep, only="all"))
        self.assertIn("课题膨胀诊断", study_lint.render_markdown(rep, only="bloat"))

    def test_bloat_split_waiver_string_and_yaml_map(self):
        # Active single-line string waiver (h2=5 < 5+2, chars < 6483*1.3=8427)
        self._make_note(
            "S26Q4_321",
            status="常青",
            h2_titles=[f"框架{i}" for i in range(1, 6)],
            waiver_fm='split_waiver: "高内聚闭环框架 (h2=5, chars=6483, 2026-12-27)"',
        )
        # Active YAML mapping waiver (h2=7 < 6+2, chars < 8000*1.3=10400)
        self._make_note(
            "S26Q4_322",
            status="生长中",
            h2_titles=[f"模块{i}" for i in range(1, 8)],
            waiver_fm=(
                "split_waiver:\n"
                '  reason: "统一对照总表"\n'
                "  h2: 6\n"
                "  chars: 8000\n"
                '  date: "2026-12-20"'
            ),
        )
        # Active inline YAML mapping waiver
        self._make_note(
            "S26Q4_323",
            status="生长中",
            h2_titles=[f"条目{i}" for i in range(1, 6)],
            waiver_fm='split_waiver: {reason: "内联豁免", h2: 5, chars: 5000, date: "2026-12-22"}',
        )
        # Expired by +2 H2 (h2=7 >= 5+2) -> re-triggers into red
        self._make_note(
            "S26Q4_324",
            status="常青",
            h2_titles=[f"扩展{i}" for i in range(1, 8)],
            waiver_fm='split_waiver: "旧基线 (h2=5, chars=5000, 2026-12-01)"',
        )
        # Expired by +30% chars (body_chars >= int(5500 * 1.3) == 7150) -> re-triggers into yellow
        self._make_note(
            "S26Q4_325",
            status="生长中",
            h2_titles=["核心一", "核心二"],
            extra_body="长" * 7200,
            waiver_fm=(
                "split_waiver:\n"
                '  reason: "旧字数基线"\n'
                "  h2: 2\n"
                "  chars: 5500\n"
                '  date: "2026-12-01"'
            ),
        )

        rep = study_lint.lint_vault(self.vault, today=dt.date(2026, 12, 27))
        waived_by_stem = {x["stem"]: x for x in rep["bloat"]["waived"]}
        self.assertEqual(set(waived_by_stem.keys()), {"S26Q4_321", "S26Q4_322", "S26Q4_323"})
        self.assertEqual(waived_by_stem["S26Q4_321"]["waiver"]["reason"], "高内聚闭环框架")
        self.assertEqual(waived_by_stem["S26Q4_321"]["waiver"]["base_h2"], 5)
        self.assertEqual(waived_by_stem["S26Q4_321"]["waiver"]["base_chars"], 6483)
        self.assertEqual(waived_by_stem["S26Q4_321"]["waiver"]["date"], "2026-12-27")
        self.assertEqual(waived_by_stem["S26Q4_321"]["level"], "yellow")
        self.assertFalse(waived_by_stem["S26Q4_321"]["waiver_expired"])

        self.assertEqual(waived_by_stem["S26Q4_322"]["waiver"]["reason"], "统一对照总表")
        self.assertEqual(waived_by_stem["S26Q4_322"]["waiver"]["base_h2"], 6)
        self.assertEqual(waived_by_stem["S26Q4_322"]["waiver"]["base_chars"], 8000)
        self.assertEqual(waived_by_stem["S26Q4_322"]["level"], "red")

        self.assertEqual(waived_by_stem["S26Q4_323"]["waiver"]["reason"], "内联豁免")
        self.assertEqual(waived_by_stem["S26Q4_323"]["waiver"]["base_h2"], 5)

        self.assertEqual([x["stem"] for x in rep["bloat"]["red"]], ["S26Q4_324"])
        self.assertTrue(rep["bloat"]["red"][0]["waiver_expired"])
        self.assertTrue(any("split_waiver 已失效" in r for r in rep["bloat"]["red"][0]["reasons"]))

        self.assertEqual([x["stem"] for x in rep["bloat"]["yellow"]], ["S26Q4_325"])
        self.assertTrue(rep["bloat"]["yellow"][0]["waiver_expired"])
        self.assertTrue(any("split_waiver 已失效" in r for r in rep["bloat"]["yellow"][0]["reasons"]))

        md_bloat = study_lint.render_markdown(rep, only="bloat")
        self.assertIn("豁免已失效", md_bloat)
        self.assertIn("S26Q4_324", md_bloat)
        self.assertIn("S26Q4_325", md_bloat)
        self.assertIn("免打扰豁免", md_bloat)

    def test_preread_svg_valid_missing_orphan_and_temp_path_leak(self):
        img_dir = self.vault / "01_附件" / "image"
        (img_dir / "preread_demo-slug_V1.svg").write_text("<svg/>", encoding="utf-8")
        (img_dir / "preread_demo-slug_V9.svg").write_text("<svg/>", encoding="utf-8")

        (self.vault / "05_Study" / "S26Q4_401.md").write_text(
            f"""---
tags:
  - Area/人工智能
mn_roots:
  - {ROOT_1}
状态: 生长中
创建: 2026-12-29
更新: 2026-12-29
---
# 初读 SVG 检查

## 正常与异常引用

正常引用 ![[preread_demo-slug_V1.svg]] 与缺失引用 ![[preread_demo-slug_V2.svg]]。
泄露路径 ![[~/.local/state/knowledge-qa/prereads/demo/V1.svg]] 和 ![x](/tmp/knowledge-jobs/KJ-1/a.svg)。

## 开放问题

- 无[^1]。

[^1]: `原文直接支持`｜p.1, [根](marginnote4app://note/{ROOT_1})
""",
            encoding="utf-8",
        )
        rep = study_lint.lint_vault(self.vault, today=dt.date(2026, 12, 29))
        iss = rep["issues"]
        self.assertEqual(
            iss["missing_preread_images"],
            [{"stem": "S26Q4_401", "filename": "preread_demo-slug_V2.svg"}],
        )
        self.assertEqual(iss["orphan_preread_images"], ["preread_demo-slug_V9.svg"])
        self.assertEqual(len(iss["temp_path_leaks"]), 2)
        md = study_lint.render_markdown(rep, only="issues")
        self.assertIn("preread_demo-slug_V2.svg", md)
        self.assertIn("preread_demo-slug_V9.svg", md)
        self.assertIn("泄露临时/外部路径", md)


if __name__ == "__main__":
    unittest.main()
