#!/usr/bin/env python3
"""Unit tests for ob_mn_sync_check.py using temporary vaults and mock MN indices."""

import datetime
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ob_mn_sync_check as sync_check  # noqa: E402


ROOT_A = "11111111-1111-1111-1111-111111111111"
CARD_A1 = "11111111-1111-1111-1111-111111111112"
CARD_A2 = "11111111-1111-1111-1111-111111111113"
CARD_DELETED = "11111111-1111-1111-1111-111111119999"

ROOT_B = "22222222-2222-2222-2222-222222222221"
CARD_B1 = "22222222-2222-2222-2222-222222222222"

ROOT_C = "33333333-3333-3333-3333-333333333331"
CARD_C1 = "33333333-3333-3333-3333-333333333332"

ROOT_D = "44444444-4444-4444-4444-444444444441"
CARD_D1 = "44444444-4444-4444-4444-444444444442"

ROOT_INBOX = "99999999-9999-9999-9999-999999999991"
CARD_INBOX = "99999999-9999-9999-9999-999999999992"


def make_moc_data():
    return {
        "studySet": "知识树",
        "topicid": "TOPIC-1",
        "nodes": [
            {
                "noteid": ROOT_A.lower(),
                "parent": None,
                "title": "过拟合；Overfitting",
                "bodyPreview": "",
                "bodyText": "",
                "origin": "",
            },
            {
                "noteid": CARD_A1,
                "parent": ROOT_A,
                "title": "过拟合定义",
                "bodyPreview": "模型相对于训练数据过于复杂",
                "bodyText": "模型相对于训练数据过于复杂",
                "origin": "《机器学习实战》 · p.49",
            },
            {
                "noteid": CARD_A2,
                "parent": ROOT_A,
                "title": "早停边界",
                "bodyPreview": "验证误差回升时停止训练",
                "bodyText": "验证误差回升时停止训练",
                "origin": "《深度学习》 · p.210",
            },
            {
                "noteid": ROOT_B,
                "parent": None,
                "title": "正则化",
                "bodyPreview": "",
                "bodyText": "",
                "origin": "",
            },
            {
                "noteid": CARD_B1,
                "parent": ROOT_B,
                "title": "L2惩罚项",
                "bodyPreview": "通过权重衰减限制复杂度",
                "bodyText": "通过权重衰减限制复杂度",
                "origin": "《机器学习实战》 · p.52",
            },
            {
                "noteid": ROOT_C,
                "parent": None,
                "title": "数据建模",
                "bodyPreview": "",
                "bodyText": "",
                "origin": "",
            },
            {
                "noteid": CARD_C1,
                "parent": ROOT_C,
                "title": "范式折中",
                "bodyPreview": "高并发查询需适度反规范化",
                "bodyText": "高并发查询需适度反规范化",
                "origin": "《数据密集型应用》 · p.35",
            },
            {
                "noteid": ROOT_D,
                "parent": None,
                "title": "未挂载储备主题",
                "bodyPreview": "",
                "bodyText": "",
                "origin": "",
            },
            {
                "noteid": CARD_D1,
                "parent": ROOT_D,
                "title": "独立原子命题",
                "bodyPreview": "这是一条纯储备卡片",
                "bodyText": "这是一条纯储备卡片",
                "origin": "",
            },
            {
                "noteid": ROOT_INBOX,
                "parent": None,
                "title": "inbox",
                "bodyPreview": "",
                "bodyText": "",
                "origin": "",
            },
            {
                "noteid": CARD_INBOX,
                "parent": ROOT_INBOX,
                "title": "待审卡",
                "bodyPreview": "不应参与 OB 匹配",
                "bodyText": "不应参与 OB 匹配",
                "origin": "",
            },
        ],
    }


def make_rel_data():
    return {
        "studySet": "知识树",
        "topicid": "TOPIC-1",
        "relations": [
            {
                "edgeId": "edge-conflict-1",
                "owner_noteid": CARD_B1,
                "source": {"noteid": CARD_B1, "title": "L2惩罚项", "preview": ""},
                "target": {"noteid": CARD_A1, "title": "过拟合定义", "preview": ""},
                "relation": "冲突/反驳",
                "arrow": "→",
                "display": "过拟合定义",
                "qualifier": "依据：过参数化阶段双下降现象修正单纯参数约束假设",
            },
            {
                "edgeId": "edge-causal-1",
                "owner_noteid": ROOT_B,
                "source": {"noteid": ROOT_B, "title": "正则化", "preview": ""},
                "target": {"noteid": ROOT_A, "title": "过拟合", "preview": ""},
                "relation": "因果",
                "arrow": "→",
                "display": "过拟合",
                "qualifier": "",
            },
        ],
    }


class TestObMnSyncCheck(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.vault = self.root / "vault"
        (self.vault / "05_Study").mkdir(parents=True)
        (self.vault / "04_Project").mkdir(parents=True)

        self.moc_path = self.root / "moc-index.json"
        self.rel_path = self.root / "relations.json"
        self.moc_path.write_text(
            json.dumps(make_moc_data(), ensure_ascii=False), encoding="utf-8"
        )
        self.rel_path.write_text(
            json.dumps(make_rel_data(), ensure_ascii=False), encoding="utf-8"
        )

    def tearDown(self):
        self.tmpdir.cleanup()

    def run_check(self, roots=None, tag_filter=None):
        moc_data, rel_data = sync_check.load_indices(
            str(self.moc_path), str(self.rel_path), "知识树"
        )
        graph = sync_check.build_mn_graph(moc_data, rel_data)
        studies = sync_check.scan_study_notes(
            self.vault, graph["top_roots_by_id"], tag_filter=tag_filter
        )
        sync_check.scan_projects_and_link(self.vault, studies)
        return sync_check.evaluate_sync(graph, studies, roots)

    def test_tier1_single_and_multi_root_diff_relations_and_broken_links(self):
        # Single-root subscription with 1 new card (CARD_A2), 1 conflict relation from CARD_B1, 1 broken link
        (self.vault / "05_Study" / "S26Q4_001.md").write_text(
            f"""---
tags:
  - Area/人工智能
aliases:
  - 过拟合
---
# 过拟合（Overfitting）

> **MarginNote 入口**：[过拟合](marginnote4app://note/{ROOT_A.lower()})

## 一、核心结论
- 已有定义[^1]
- 已删卡旧引用[^2]

[^1]: `原文直接支持`｜[过拟合定义](marginnote4app://note/{CARD_A1})
[^2]: `原文直接支持`｜[已删除卡](marginnote4app://note/{CARD_DELETED})
""",
            encoding="utf-8",
        )

        # Multi-root subscription subscribing to both ROOT_A and ROOT_B, citing CARD_A1 and CARD_B1
        (self.vault / "05_Study" / "S26Q4_002.md").write_text(
            f"""---
tags:
  - doing
aliases:
  - 泛化控制
---
# 泛化控制专题

> **MarginNote 入口**：[过拟合](marginnote4app://note/{ROOT_A})、[正则化](marginnote4app://note/{ROOT_B})

## 一、已有内容
- [定义](marginnote4app://note/{CARD_A1})
- [惩罚项](marginnote4app://note/{CARD_B1})
""",
            encoding="utf-8",
        )

        report = self.run_check()
        by_stem = {item["study_stem"]: item for item in report["tier1"]}

        s1 = by_stem["S26Q4_001"]
        self.assertEqual([c["noteid"] for c in s1["new_cards"]], [CARD_A2])
        # Conflict relation from CARD_B1 (uncited) -> CARD_A1 (cited), plus ROOT_B -> ROOT_A
        rel_ids = [r["edgeId"] for r in s1["new_relations"]]
        self.assertIn("edge-conflict-1", rel_ids)
        self.assertEqual(rel_ids[0], "edge-conflict-1")
        self.assertEqual(s1["priority"], "P0")  # elevated by conflict relation
        self.assertEqual(s1["broken_links"], [CARD_DELETED])

        s2 = by_stem["S26Q4_002"]
        self.assertEqual(len(s2["subscribed_roots"]), 2)
        self.assertEqual([c["noteid"] for c in s2["new_cards"]], [CARD_A2])
        # Both CARD_A1 & CARD_B1 and ROOT_A & ROOT_B are cited in S26Q4_002
        self.assertEqual(s2["new_relations"], [])
        self.assertEqual(s2["priority"], "P0")  # doing tag with new card

    def test_tier2_unbound_alias_and_heading_matching(self):
        # Exact alias match (S26Q3_001 style)
        (self.vault / "05_Study" / "S26Q3_001.md").write_text(
            """---
tags:
  - doing
aliases:
  - 数据建模
---
## 一、引言
- 什么是数据建模
""",
            encoding="utf-8",
        )
        # Heading match only (no matching alias)
        (self.vault / "05_Study" / "S26Q3_009.md").write_text(
            """---
tags:
  - Area/软件工程
aliases:
  - 工程基础
---
## 一、数据建模与存储选型
- 概览
""",
            encoding="utf-8",
        )

        report = self.run_check(roots=[ROOT_C])
        self.assertEqual(len(report["tier2"]), 2)
        first, second = report["tier2"][0], report["tier2"][1]
        self.assertEqual(first["study_stem"], "S26Q3_001")
        self.assertEqual(first["match_type"], "候选匹配（未绑定 MN）")
        self.assertEqual(first["root_id"], ROOT_C)
        self.assertEqual(first["root_card_count"], 1)

        self.assertEqual(second["study_stem"], "S26Q3_009")
        self.assertEqual(second["match_type"], "弱关联候选（未绑定 MN）")

    def test_project_upward_rollup_via_wikilink_and_tag(self):
        (self.vault / "05_Study" / "S26Q4_001.md").write_text(
            f"""---
tags:
  - Project/模型训练项目
aliases:
  - 过拟合
---
# 过拟合

> **MarginNote 入口**：[过拟合](marginnote4app://note/{ROOT_A})

## 正文
- 已有卡[^1]

[^1]: [过拟合定义](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        # Project linked via wikilink [[S26Q4_001|过拟合笔记]]
        (self.vault / "04_Project" / "P26_1.md").write_text(
            """---
tags:
  - doing
aliases:
---
# 描述
- 名称：(name:: 装配线平衡算法开发)
- 参考 [[S26Q4_001#一、核心|过拟合笔记]]
""",
            encoding="utf-8",
        )
        # Project linked via "#Project/模型训练项目" alias/tag
        (self.vault / "04_Project" / "P26_2.md").write_text(
            """---
tags:
  - doing
aliases:
  - "#Project/模型训练项目"
---
# 描述
- 名称：(name:: 机器学习实验平台)
""",
            encoding="utf-8",
        )

        report = self.run_check(roots=[ROOT_A])
        self.assertEqual(len(report["tier1"]), 1)
        self.assertEqual(report["tier1"][0]["priority"], "P0")  # active project linked
        impacts = {p["project_stem"]: p for p in report["project_impacts"]}
        self.assertEqual(set(impacts.keys()), {"P26_1", "P26_2"})
        self.assertIn("wikilink", impacts["P26_1"]["via"])
        self.assertIn("tag", impacts["P26_2"]["via"])
        self.assertEqual(impacts["P26_1"]["project_label"], "P26_1（装配线平衡算法开发）")

    def test_roots_filtering_vs_patrol_and_unmounted_p2(self):
        (self.vault / "05_Study" / "S26Q4_001.md").write_text(
            f"""---
tags:
  - doing
aliases:
  - 过拟合
---
# 过拟合

> **MarginNote 入口**：[过拟合](marginnote4app://note/{ROOT_A})
""",
            encoding="utf-8",
        )

        # Incremental check touching only ROOT_D and ROOT_INBOX
        inc_report = self.run_check(roots=[ROOT_D, ROOT_INBOX])
        self.assertEqual(inc_report["mode"], "incremental")
        self.assertEqual(inc_report["tier1"], [])
        self.assertEqual(inc_report["tier2"], [])
        self.assertEqual([r["noteid"] for r in inc_report["unmounted_roots"]], [ROOT_D])

        # Patrol check via CLI with --json-out
        json_out = self.root / "report.json"
        rc = sync_check.main(
            [
                "--vault",
                str(self.vault),
                "--moc-json",
                str(self.moc_path),
                "--rel-json",
                str(self.rel_path),
                "--tag",
                "doing",
                "--json-out",
                str(json_out),
            ]
        )
        self.assertEqual(rc, 0)
        cli_report = json.loads(json_out.read_text(encoding="utf-8"))
        self.assertEqual(cli_report["mode"], "patrol")
        self.assertEqual(len(cli_report["tier1"]), 1)
        self.assertEqual(cli_report["tier1"][0]["study_stem"], "S26Q4_001")
        unmounted_ids = {r["noteid"] for r in cli_report["unmounted_roots"]}
        self.assertNotIn(ROOT_INBOX, unmounted_ids)
        self.assertIn(ROOT_D, unmounted_ids)

    def test_external_study_set_checklist_not_flagged_as_broken(self):
        # Legacy reading checklist pointing to cards from another MN study set
        (self.vault / "05_Study" / "S25Q1_018.md").write_text(
            """---
tags:
  - done
aliases:
  - 《行测的思维》学习规划
---
# 常识
- [x] [常识](marginnote4app://note/DF4B0E32-483E-47E5-BEE3-CACD9C29F9E6)
- [x] [专题1](marginnote4app://note/3A26D54E-8665-4E79-8C7E-638AD9D29E9A)
""",
            encoding="utf-8",
        )
        report = self.run_check()
        self.assertEqual(report["tier1"], [])

    def test_resolve_vault_cwd_and_windows_appdata(self):
        (self.vault / ".obsidian").mkdir()
        with mock.patch("pathlib.Path.cwd", return_value=self.vault):
            self.assertEqual(sync_check.resolve_vault(None), self.vault.resolve())

        other_cwd = self.root / "other"
        other_cwd.mkdir()
        appdata = self.root / "AppData"
        (appdata / "obsidian").mkdir(parents=True)
        (appdata / "obsidian" / "obsidian.json").write_text(
            json.dumps({"vaults": {"win1": {"path": str(self.vault)}}}),
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}), \
             mock.patch("pathlib.Path.cwd", return_value=other_cwd):
            self.assertEqual(sync_check.resolve_vault(None), self.vault.resolve())

    def test_missing_bridge_credentials_fails_fast_without_offline_fallback(self):
        # Even if a legacy .mn-snapshot directory exists on disk, never fall back to it
        legacy_dir = self.vault / ".mn-snapshot"
        legacy_dir.mkdir()
        (legacy_dir / "moc-index.json").write_text(
            json.dumps(make_moc_data(), ensure_ascii=False), encoding="utf-8"
        )
        (legacy_dir / "relations.json").write_text(
            json.dumps(make_rel_data(), ensure_ascii=False), encoding="utf-8"
        )

        with mock.patch.object(sync_check, "bridge_credentials_exist", return_value=False):
            with self.assertRaises(SystemExit) as ctx:
                sync_check.resolve_data_source(None, None)
        self.assertIn("MarginNote Bridge 凭据", str(ctx.exception))

    def test_live_bridge_mode_selected_when_credentials_exist(self):
        with mock.patch.object(sync_check, "bridge_credentials_exist", return_value=True):
            moc_path, rel_path, info = sync_check.resolve_data_source(None, None)
        self.assertIsNone(moc_path)
        self.assertIsNone(rel_path)
        self.assertEqual(info["mode"], "live-bridge")

    def test_evergreen_status_parsed_and_rendered(self):
        (self.vault / "05_Study" / "S26Q4_001.md").write_text(
            f"""---
tags:
  - doing
aliases:
  - 过拟合
状态: 生长中
创建: 2026-11-22
更新: 2026-12-04
---
# 过拟合

> **MarginNote 入口**：[过拟合](marginnote4app://note/{ROOT_A})

## 过拟合本质上是模型复杂度相对数据规模与噪声的失衡
""",
            encoding="utf-8",
        )
        (self.vault / "05_Study" / "S26Q4_002.md").write_text(
            """---
tags:
  - doing
aliases:
  - 正则化
状态: 雏形
创建: 2026-12-04
更新: 2026-12-04
---
# 正则化
""",
            encoding="utf-8",
        )

        report = self.run_check()
        self.assertEqual(len(report["tier1"]), 1)
        self.assertEqual(report["tier1"][0]["status"], "生长中")
        self.assertEqual(len(report["tier2"]), 1)
        self.assertEqual(report["tier2"][0]["status"], "雏形")

        md = sync_check.render_markdown(report, self.vault, "知识树", None)
        self.assertIn("**[P0]** `生长中` `05_Study/S26Q4_001.md`", md)
        self.assertIn("**候选匹配（未绑定 MN）** `doing` `雏形` `05_Study/S26Q4_002.md`", md)

    def test_frontmatter_mn_roots_binding_and_cross_citation_isolation(self):
        # Block list mn_roots with no top MarginNote 入口 and cross-root atomic citation
        (self.vault / "05_Study" / "S26Q4_010.md").write_text(
            f"""---
tags:
  - doing
aliases:
  - 过拟合
mn_roots:
  - {ROOT_A.lower()}
  - {ROOT_C}
状态: 生长中
---
# 过拟合

## 核心主张

交叉引用外部卡片[^1]。

[^1]: `原文直接支持`｜[L2惩罚项](marginnote4app://note/{CARD_B1})
""",
            encoding="utf-8",
        )
        # Inline list mn_roots on a 雏形 note with zero footnotes
        (self.vault / "05_Study" / "S26Q4_011.md").write_text(
            f"""---
tags:
  - doing
aliases:
  - 正则化
mn_roots: [{ROOT_B}]
状态: 雏形
---
# 正则化
""",
            encoding="utf-8",
        )

        report = self.run_check()
        by_stem = {item["study_stem"]: item for item in report["tier1"]}
        self.assertEqual(set(by_stem.keys()), {"S26Q4_010", "S26Q4_011"})
        self.assertEqual(report["tier2"], [])

        sub_010 = [r["noteid"] for r in by_stem["S26Q4_010"]["subscribed_roots"]]
        self.assertEqual(sub_010, [ROOT_A, ROOT_C])
        # Cross-citing CARD_B1 (child of ROOT_B) must not subscribe S26Q4_010 to ROOT_B
        self.assertNotIn(ROOT_B, sub_010)

        sub_011 = [r["noteid"] for r in by_stem["S26Q4_011"]["subscribed_roots"]]
        self.assertEqual(sub_011, [ROOT_B])
        self.assertEqual(by_stem["S26Q4_011"]["status"], "雏形")

    def test_footnote_root_citation_does_not_promote_stub_to_tier1(self):
        # A 雏形 note without mn_roots that cites ROOT_A in a footnote must not become Tier 1
        (self.vault / "05_Study" / "S26Q4_003.md").write_text(
            f"""---
tags:
  - doing
aliases:
  - 联合作业分析
状态: 雏形
---
# 联合作业分析

占位说明[^1]。

[^1]: `原文直接支持`｜[作业分析](marginnote4app://note/{ROOT_A})
""",
            encoding="utf-8",
        )
        report = self.run_check()
        self.assertEqual(report["tier1"], [])

    def test_roots_accepts_8_char_prefix(self):
        (self.vault / "05_Study" / "S26Q4_001.md").write_text(
            f"""---
tags:
  - doing
aliases:
  - 过拟合
mn_roots:
  - {ROOT_A}
状态: 生长中
---
# 过拟合
""",
            encoding="utf-8",
        )
        report = self.run_check(roots=[ROOT_A[:8].lower()])
        self.assertEqual(report["missing_target_roots"], [])
        self.assertEqual(report["target_roots"], [ROOT_A])
        self.assertEqual(len(report["tier1"]), 1)
        self.assertEqual(report["tier1"][0]["study_stem"], "S26Q4_001")

    def test_unmounted_roots_include_metadata_and_sort_by_subtree_count(self):
        report = self.run_check()
        unmounted = report["unmounted_roots"]
        # ROOT_A has 2 cards, ROOT_B has 1, ROOT_C has 1, ROOT_D has 1 -> ROOT_A must come first
        self.assertEqual(unmounted[0]["noteid"], ROOT_A)
        self.assertEqual(unmounted[0]["subtreeCount"], 2)
        for item in unmounted:
            self.assertIn("role", item)
            self.assertIn("subtreeCount", item)
            self.assertIn("hasContracts", item)
            self.assertIn("hashtags", item)
        counts = [item["subtreeCount"] for item in unmounted]
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_mn_ignored_suppresses_new_cards_and_non_conflict_relations(self):
        # Note cites CARD_A1 and ignores CARD_A2; non-conflict edges to CARD_A2 are suppressed
        (self.vault / "05_Study" / "S26Q4_001.md").write_text(
            f"""---
tags:
  - doing
aliases:
  - 过拟合
mn_roots:
  - {ROOT_A}
mn_ignored:
  - {CARD_A2.lower()}
状态: 生长中
---
# 过拟合

## 核心主张

已有定义[^1]。

[^1]: `原文直接支持`｜[过拟合定义](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        # Add a non-conflict edge from CARD_A1 -> CARD_A2 (ignored)
        rel_data = make_rel_data()
        rel_data["relations"] = [
            {
                "edgeId": "edge-rel-ignored",
                "owner_noteid": CARD_A1,
                "source": {"noteid": CARD_A1, "title": "过拟合定义", "preview": ""},
                "target": {"noteid": CARD_A2, "title": "早停边界", "preview": ""},
                "relation": "相关",
                "arrow": "↔",
                "display": "早停边界",
                "qualifier": "共同维度：训练监控",
            }
        ]
        self.rel_path.write_text(json.dumps(rel_data, ensure_ascii=False), encoding="utf-8")

        report = self.run_check(roots=[ROOT_A])
        s1 = report["tier1"][0]
        self.assertEqual(s1["new_cards"], [])
        self.assertEqual(s1["new_relations"], [])
        self.assertEqual(s1["ignored_count"], 1)
        self.assertEqual(s1["priority"], "up-to-date")

        # If a conflict edge points to ignored CARD_A2, it must still alert
        rel_data["relations"][0]["relation"] = "冲突/反驳"
        rel_data["relations"][0]["arrow"] = "→"
        self.rel_path.write_text(json.dumps(rel_data, ensure_ascii=False), encoding="utf-8")
        report_conflict = self.run_check(roots=[ROOT_A])
        s1_c = report_conflict["tier1"][0]
        self.assertEqual(len(s1_c["new_relations"]), 1)
        self.assertEqual(s1_c["priority"], "P0")

    def test_cited_digest_detects_inplace_edit_and_new_internal_conflict(self):
        rel_data = {"studySet": "知识树", "topicid": "TOPIC-1", "relations": [make_rel_data()["relations"][0]]}
        self.rel_path.write_text(json.dumps(rel_data, ensure_ascii=False), encoding="utf-8")
        # First write S26Q4_002 citing CARD_A1 and CARD_B1 with no digest to capture live_cited_digest
        note_path = self.vault / "05_Study" / "S26Q4_002.md"
        base_note = f"""---
tags:
  - Area/人工智能
aliases:
  - 泛化控制
mn_roots:
  - {ROOT_A}
  - {ROOT_B}
mn_ignored: [{CARD_A2}]
{{digest_line}}状态: 生长中
---
# 泛化控制

## 核心主张

综合定义[^1]与惩罚项[^2]。

[^1]: `原文直接支持`｜[过拟合定义](marginnote4app://note/{CARD_A1})
[^2]: `原文直接支持`｜[L2惩罚项](marginnote4app://note/{CARD_B1})
"""
        note_path.write_text(base_note.format(digest_line=""), encoding="utf-8")
        initial = self.run_check()
        s2_init = initial["tier1"][0]
        # Legacy note without mn_cited_digest alerts on internal conflict edge-conflict-1
        self.assertEqual(len(s2_init["cited_conflicts"]), 1)
        self.assertEqual(s2_init["priority"], "P0")
        live_digest = s2_init["live_cited_digest"]
        self.assertEqual(len(live_digest), 12)

        # Stamp mn_cited_digest -> should now be up-to-date (no delta)
        note_path.write_text(
            base_note.format(digest_line=f"mn_cited_digest: {live_digest}\n"),
            encoding="utf-8",
        )
        stamped = self.run_check()
        s2_stamped = stamped["tier1"][0]
        self.assertFalse(s2_stamped["cited_content_changed"])
        self.assertEqual(s2_stamped["priority"], "up-to-date")

        # In-place edit of CARD_A1 bodyText in MN -> cited_content_changed=True -> P1
        moc_data = make_moc_data()
        for node in moc_data["nodes"]:
            if node["noteid"] == CARD_A1:
                node["bodyText"] = "模型相对于训练数据及噪声水平过于复杂（已修订边界）"
        self.moc_path.write_text(json.dumps(moc_data, ensure_ascii=False), encoding="utf-8")

        edited = self.run_check()
        s2_edited = edited["tier1"][0]
        self.assertTrue(s2_edited["cited_content_changed"])
        self.assertNotEqual(s2_edited["live_cited_digest"], live_digest)
        self.assertEqual(s2_edited["priority"], "P0")  # has cited_conflicts + changed
        md = sync_check.render_markdown(edited, self.vault, "知识树", None)
        self.assertIn("已入稿卡片原地修订或已引卡间关系变更", md)
        self.assertIn("当前引用指纹", md)

        # Reset moc_data and add a NEW conflict edge between CARD_A1 and CARD_B1 -> P0
        self.moc_path.write_text(json.dumps(make_moc_data(), ensure_ascii=False), encoding="utf-8")
        rel_data = {"studySet": "知识树", "topicid": "TOPIC-1", "relations": [make_rel_data()["relations"][0]]}
        rel_data["relations"].append(
            {
                "edgeId": "edge-conflict-2",
                "owner_noteid": CARD_A1,
                "source": {"noteid": CARD_A1, "title": "过拟合定义", "preview": ""},
                "target": {"noteid": CARD_B1, "title": "L2惩罚项", "preview": ""},
                "relation": "冲突/矛盾",
                "arrow": "↔",
                "display": "L2惩罚项",
                "qualifier": "新增矛盾",
            }
        )
        self.rel_path.write_text(json.dumps(rel_data, ensure_ascii=False), encoding="utf-8")
        new_edge_rep = self.run_check()
        s2_edge = new_edge_rep["tier1"][0]
        self.assertTrue(s2_edge["cited_content_changed"])
        self.assertEqual(len(s2_edge["cited_conflicts"]), 2)
        self.assertEqual(s2_edge["priority"], "P0")

    def test_mn_ack_edges_suppresses_cited_conflict_without_digest(self):
        rel_data = {"studySet": "知识树", "topicid": "TOPIC-1", "relations": [make_rel_data()["relations"][0]]}
        self.rel_path.write_text(json.dumps(rel_data, ensure_ascii=False), encoding="utf-8")
        (self.vault / "05_Study" / "S26Q4_002.md").write_text(
            f"""---
tags:
  - Area/人工智能
aliases:
  - 泛化控制
mn_roots:
  - {ROOT_A}
  - {ROOT_B}
mn_ignored: [{CARD_A2}]
mn_ack_edges:
  - edge-conflict-1
状态: 生长中
---
# 泛化控制

## 核心主张

综合定义[^1]与惩罚项[^2]。

[^1]: `原文直接支持`｜[过拟合定义](marginnote4app://note/{CARD_A1})
[^2]: `原文直接支持`｜[L2惩罚项](marginnote4app://note/{CARD_B1})
""",
            encoding="utf-8",
        )
        report = self.run_check()
        s2 = report["tier1"][0]
        self.assertEqual(s2["cited_conflicts"], [])
        self.assertEqual(s2["priority"], "up-to-date")

    def test_compact_and_only_new_cards_rendering(self):
        # S26Q4_001 cites CARD_A1 only (has 1 new card CARD_A2); S26Q4_002 cites CARD_B1 (0 new cards, has new rel)
        (self.vault / "05_Study" / "S26Q4_001.md").write_text(
            f"""---
tags:
  - Area/人工智能
mn_roots:
  - {ROOT_A}
状态: 生长中
---
# 过拟合

## 定义

[^1]: [卡1](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        (self.vault / "05_Study" / "S26Q4_002.md").write_text(
            f"""---
tags:
  - Area/人工智能
mn_roots:
  - {ROOT_B}
状态: 生长中
---
# 正则化

## 定义

[^1]: [卡B](marginnote4app://note/{CARD_B1})
""",
            encoding="utf-8",
        )
        rel_data = {"studySet": "知识树", "topicid": "TOPIC-1", "relations": []}
        self.rel_path.write_text(json.dumps(rel_data, ensure_ascii=False), encoding="utf-8")
        rep = self.run_check()
        md_compact = sync_check.render_markdown(
            rep, self.vault, "知识树", None, compact=True, only_new_cards=True
        )
        self.assertIn("compact", md_compact)
        self.assertIn("S26Q4_001", md_compact)
        self.assertIn("+1卡", md_compact)
        self.assertNotIn("S26Q4_002", md_compact)

    def test_shared_root_two_and_three_siblings_dedup_and_compact_aggregation(self):
        card_a3 = "11111111-1111-1111-1111-111111111114"
        card_a4 = "11111111-1111-1111-1111-111111111115"
        moc_data = make_moc_data()
        moc_data["nodes"].extend(
            [
                {
                    "noteid": card_a3,
                    "parent": ROOT_A,
                    "title": "正则化权衡",
                    "bodyPreview": "偏差与方差的折中边界",
                    "bodyText": "偏差与方差的折中边界",
                    "origin": "《统计学习方法》 · p.18",
                },
                {
                    "noteid": card_a4,
                    "parent": ROOT_A,
                    "title": "未被任何兄弟引用卡",
                    "bodyPreview": "全组均未入稿的新命题",
                    "bodyText": "全组均未入稿的新命题",
                    "origin": "《深度学习》 · p.225",
                },
            ]
        )
        self.moc_path.write_text(json.dumps(moc_data, ensure_ascii=False), encoding="utf-8")
        self.rel_path.write_text(
            json.dumps({"studySet": "知识树", "topicid": "TOPIC-1", "relations": []}, ensure_ascii=False),
            encoding="utf-8",
        )

        # Sibling A cites CARD_A1, ignores CARD_A2
        (self.vault / "05_Study" / "S26Q4_055.md").write_text(
            f"""---
tags:
  - Area/人工智能
mn_roots:
  - {ROOT_A}
mn_ignored:
  - {CARD_A2}
状态: 生长中
---
# 过拟合主篇

[^1]: [过拟合定义](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        # Sibling B cites CARD_A3 only
        (self.vault / "05_Study" / "S26Q4_065.md").write_text(
            f"""---
tags:
  - Area/人工智能
mn_roots:
  - {ROOT_A}
状态: 生长中
---
# 偏差方差折中

[^1]: [正则化权衡](marginnote4app://note/{card_a3})
""",
            encoding="utf-8",
        )
        # Sibling C cites nothing under ROOT_A (empty split draft)
        (self.vault / "05_Study" / "S26Q4_066.md").write_text(
            f"""---
tags:
  - Area/人工智能
mn_roots:
  - {ROOT_A}
状态: 生长中
---
# 泛化边界拆分篇
""",
            encoding="utf-8",
        )

        report = self.run_check()
        by_stem = {item["study_stem"]: item for item in report["tier1"]}

        # Every sibling excludes CARD_A1 (cited by A), CARD_A2 (ignored by A), CARD_A3 (cited by B)
        # and sees ONLY card_a4 (uncited & unignored by all siblings).
        for stem, expected_others in [
            ("S26Q4_055", ["S26Q4_065", "S26Q4_066"]),
            ("S26Q4_065", ["S26Q4_055", "S26Q4_066"]),
            ("S26Q4_066", ["S26Q4_055", "S26Q4_065"]),
        ]:
            item = by_stem[stem]
            self.assertEqual([c["noteid"] for c in item["new_cards"]], [card_a4])
            self.assertEqual(item["shared_root_siblings"], {ROOT_A: expected_others})

        # Top-level shared_root_groups summarizes the group cleanly
        groups = report["shared_root_groups"]
        self.assertEqual(len(groups), 1)
        grp = groups[0]
        self.assertEqual(grp["root_id"], ROOT_A)
        self.assertEqual(grp["siblings"], ["S26Q4_055", "S26Q4_065", "S26Q4_066"])
        self.assertEqual([c["noteid"] for c in grp["new_cards"]], [card_a4])
        self.assertEqual(grp["new_cards_count"], 1)

        # Compact & only-new-cards rendering aggregates shared root once instead of 3x
        for only_new in (False, True):
            md_compact = sync_check.render_markdown(
                report, self.vault, "知识树", None, compact=True, only_new_cards=only_new
            )
            self.assertIn("同根共享课题组（1 组", md_compact)
            self.assertIn("S26Q4_055", md_compact)
            self.assertIn("S26Q4_065", md_compact)
            self.assertIn("S26Q4_066", md_compact)
            self.assertEqual(md_compact.count("未被任何兄弟引用卡"), 1)
            self.assertIn("组内未入稿 +1卡", md_compact)
            self.assertIn("另有 3 篇仅含同根共享新卡", md_compact)

        # Full rendering also avoids repeating the shared card list under every sibling
        md_full = sync_check.render_markdown(report, self.vault, "知识树", None)
        self.assertIn("同根共享课题组（去重汇总）", md_full)
        self.assertEqual(md_full.count("未被任何兄弟引用卡"), 1)
        self.assertEqual(md_full.count("同根共享未入稿卡片（1）：已聚合至下方"), 3)

        # Once Sibling C cites card_a4, all 3 siblings become up-to-date and compact omits the group
        (self.vault / "05_Study" / "S26Q4_066.md").write_text(
            f"""---
tags:
  - Area/人工智能
mn_roots:
  - {ROOT_A}
状态: 生长中
---
# 泛化边界拆分篇

[^1]: [未引用新卡](marginnote4app://note/{card_a4})
""",
            encoding="utf-8",
        )
        all_covered = self.run_check()
        for stem in ("S26Q4_055", "S26Q4_065", "S26Q4_066"):
            item = {x["study_stem"]: x for x in all_covered["tier1"]}[stem]
            self.assertEqual(item["new_cards"], [])
            self.assertEqual(item["priority"], "up-to-date")
        self.assertEqual(all_covered["shared_root_groups"][0]["new_cards_count"], 0)
        md_clean = sync_check.render_markdown(
            all_covered, self.vault, "知识树", None, compact=True, only_new_cards=True
        )
        self.assertNotIn("同根共享课题组", md_clean)
        self.assertIn("无待处理新卡/冲突/断链。", md_clean)

    def test_shared_root_preserves_independent_broken_links_digest_and_conflicts(self):
        card_a3 = "11111111-1111-1111-1111-111111111114"
        moc_data = make_moc_data()
        moc_data["nodes"].append(
            {
                "noteid": card_a3,
                "parent": ROOT_A,
                "title": "过拟合反例",
                "bodyPreview": "双下降现象反例",
                "bodyText": "双下降现象反例",
                "origin": "《深度学习》 · p.230",
            }
        )
        self.moc_path.write_text(json.dumps(moc_data, ensure_ascii=False), encoding="utf-8")
        # Internal conflict strictly between CARD_A1 and CARD_A2
        rel_data = {
            "studySet": "知识树",
            "topicid": "TOPIC-1",
            "relations": [
                {
                    "edgeId": "edge-a1-a2-conflict",
                    "owner_noteid": CARD_A1,
                    "source": {"noteid": CARD_A1, "title": "过拟合定义", "preview": ""},
                    "target": {"noteid": CARD_A2, "title": "早停边界", "preview": ""},
                    "relation": "冲突/反驳",
                    "arrow": "→",
                    "display": "早停边界",
                    "qualifier": "测试独立冲突检查",
                }
            ],
        }
        self.rel_path.write_text(json.dumps(rel_data, ensure_ascii=False), encoding="utf-8")

        # Write B first to stamp its digest on card_a3 only
        note_b = self.vault / "05_Study" / "S26Q4_071.md"
        note_b_tpl = f"""---
tags:
  - Area/人工智能
mn_roots:
  - {ROOT_A}
{{digest}}状态: 生长中
---
# 兄弟B

[^1]: [反例](marginnote4app://note/{card_a3})
"""
        note_b.write_text(note_b_tpl.format(digest=""), encoding="utf-8")

        # Sibling A cites CARD_A1, CARD_A2, and a broken link CARD_DELETED
        note_a = self.vault / "05_Study" / "S26Q4_070.md"
        note_a_tpl = f"""---
tags:
  - Area/人工智能
mn_roots:
  - {ROOT_A}
{{digest}}状态: 生长中
---
# 兄弟A

[^1]: [定义](marginnote4app://note/{CARD_A1})
[^2]: [早停](marginnote4app://note/{CARD_A2})
[^3]: [断链](marginnote4app://note/{CARD_DELETED})
"""
        note_a.write_text(note_a_tpl.format(digest=""), encoding="utf-8")

        initial = self.run_check()
        by_stem = {x["study_stem"]: x for x in initial["tier1"]}
        digest_a = by_stem["S26Q4_070"]["live_cited_digest"]
        digest_b = by_stem["S26Q4_071"]["live_cited_digest"]
        self.assertNotEqual(digest_a, digest_b)

        # Stamp both digests
        note_a.write_text(note_a_tpl.format(digest=f"mn_cited_digest: {digest_a}\n"), encoding="utf-8")
        note_b.write_text(note_b_tpl.format(digest=f"mn_cited_digest: {digest_b}\n"), encoding="utf-8")

        # Mutate CARD_A1 only (cited by A, NOT by B)
        for node in moc_data["nodes"]:
            if node["noteid"] == CARD_A1:
                node["bodyText"] = "模型过于复杂（已修订）"
        self.moc_path.write_text(json.dumps(moc_data, ensure_ascii=False), encoding="utf-8")

        after = self.run_check()
        by_stem = {x["study_stem"]: x for x in after["tier1"]}
        item_a = by_stem["S26Q4_070"]
        item_b = by_stem["S26Q4_071"]

        # Shared-root dedup leaves zero new_cards for both
        self.assertEqual(item_a["new_cards"], [])
        self.assertEqual(item_b["new_cards"], [])

        # Strictly per-topic checks:
        self.assertEqual(item_a["broken_links"], [CARD_DELETED])
        self.assertEqual(item_b["broken_links"], [])

        self.assertTrue(item_a["cited_content_changed"])
        self.assertFalse(item_b["cited_content_changed"])

        self.assertEqual([e["edgeId"] for e in item_a["cited_conflicts"]], ["edge-a1-a2-conflict"])
        self.assertEqual(item_b["cited_conflicts"], [])

        # Compact rendering shows A's broken link & digest change, and B's own uncited conflict edge
        # (neither suppressed across siblings; B has no broken link or digest change)
        md_compact = sync_check.render_markdown(
            after, self.vault, "知识树", None, compact=True, only_new_cards=True
        )
        lines_by_stem = {
            stem: next((ln for ln in md_compact.splitlines() if f"`{stem}`" in ln), "")
            for stem in ("S26Q4_070", "S26Q4_071")
        }
        self.assertIn("断链1", lines_by_stem["S26Q4_070"])
        self.assertIn("指纹变动", lines_by_stem["S26Q4_070"])
        self.assertNotIn("断链", lines_by_stem["S26Q4_071"])
        self.assertNotIn("指纹变动", lines_by_stem["S26Q4_071"])
        self.assertIn("+1边", lines_by_stem["S26Q4_071"])

        # Removing the conflict edge confirms B (with only unchanged cited card) is omitted from compact
        self.rel_path.write_text(
            json.dumps({"studySet": "知识树", "topicid": "TOPIC-1", "relations": []}, ensure_ascii=False),
            encoding="utf-8",
        )
        after_no_rel = self.run_check()
        md_no_rel = sync_check.render_markdown(
            after_no_rel, self.vault, "知识树", None, compact=True, only_new_cards=True
        )
        self.assertIn("S26Q4_070", md_no_rel)
        self.assertNotIn("S26Q4_071", md_no_rel)

    def test_sub_branch_uuid_binding_traverses_only_sub_branch_descendants(self):
        top_root = "55555555-5555-5555-5555-555555555500"
        top_card = "55555555-5555-5555-5555-555555555501"
        sub_1 = "55555555-5555-5555-5555-555555555510"
        sub_1_child = "55555555-5555-5555-5555-555555555511"
        sub_1_grandchild = "55555555-5555-5555-5555-555555555512"
        sub_2 = "55555555-5555-5555-5555-555555555520"
        sub_2_card = "55555555-5555-5555-5555-555555555521"

        moc_data = {
            "studySet": "知识树",
            "topicid": "TOPIC-SUB",
            "nodes": [
                {"noteid": top_root, "parent": None, "title": "运筹学", "bodyPreview": "", "bodyText": "", "origin": ""},
                {"noteid": top_card, "parent": top_root, "title": "总纲导论卡", "bodyPreview": "顶层直属卡", "bodyText": "顶层直属卡", "origin": ""},
                {"noteid": f" {sub_1.lower()} ", "parent": f" {top_root.lower()} ", "title": "线性规划子分支", "bodyPreview": "分支容器", "bodyText": "", "origin": ""},
                {"noteid": sub_1_child, "parent": sub_1, "title": "单纯形法", "bodyPreview": "基可行解迭代", "bodyText": "基可行解迭代", "origin": ""},
                {"noteid": sub_1_grandchild, "parent": sub_1_child, "title": "退化与勃兰特规则", "bodyPreview": "防止循环", "bodyText": "防止循环", "origin": ""},
                {"noteid": sub_2, "parent": top_root, "title": "排队论子分支", "bodyPreview": "另一分支", "bodyText": "", "origin": ""},
                {"noteid": sub_2_card, "parent": sub_2, "title": "M/M/1 队列", "bodyPreview": "稳态利用率", "bodyText": "稳态利用率", "origin": ""},
            ],
        }
        self.moc_path.write_text(json.dumps(moc_data, ensure_ascii=False), encoding="utf-8")
        self.rel_path.write_text(
            json.dumps({"studySet": "知识树", "topicid": "TOPIC-SUB", "relations": []}, ensure_ascii=False),
            encoding="utf-8",
        )

        # Direct graph subtree_ids check (including lowercase argument)
        graph = sync_check.build_mn_graph(moc_data, {"relations": []})
        self.assertEqual(
            graph["subtree_ids"](sub_1.lower()),
            {sub_1_child, sub_1_grandchild},
        )
        self.assertNotIn(top_root, graph["subtree_ids"](sub_1))
        self.assertNotIn(top_card, graph["subtree_ids"](sub_1))
        self.assertNotIn(sub_2, graph["subtree_ids"](sub_1))
        self.assertNotIn(sub_2_card, graph["subtree_ids"](sub_1))

        # Topic bound directly to sub_1 UUID
        (self.vault / "05_Study" / "S26Q4_080.md").write_text(
            f"""---
tags:
  - doing
mn_roots:
  - {sub_1}
状态: 生长中
---
# 线性规划专题
""",
            encoding="utf-8",
        )

        report = self.run_check(roots=[sub_1])
        self.assertEqual(report["missing_target_roots"], [])
        self.assertEqual(len(report["tier1"]), 1)
        item = report["tier1"][0]
        new_ids = {c["noteid"] for c in item["new_cards"]}
        self.assertEqual(new_ids, {sub_1_child, sub_1_grandchild})
        self.assertNotIn(top_card, new_ids)
        self.assertNotIn(sub_2_card, new_ids)
        self.assertNotIn(sub_1, new_ids)

    def test_run_mn_script_passes_timeout_and_handles_timeout_expired(self):
        fake_scripts_dir = self.root / "mn-scripts"
        fake_scripts_dir.mkdir()
        (fake_scripts_dir / "mn_moc_index.py").write_text("# dummy\n", encoding="utf-8")

        import subprocess

        seen = {}

        def fake_run_ok(cmd, **kwargs):
            seen["timeout"] = kwargs.get("timeout")
            return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

        with mock.patch.object(sync_check, "resolve_mn_scripts_dir", return_value=fake_scripts_dir), \
             mock.patch("subprocess.run", side_effect=fake_run_ok):
            sync_check.run_mn_script("mn_moc_index.py", "知识树", self.root)

        self.assertIsInstance(seen.get("timeout"), int)
        self.assertGreater(seen["timeout"], 0)

        def fake_run_timeout(cmd, **kwargs):
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs.get("timeout") or 0)

        with mock.patch.object(sync_check, "resolve_mn_scripts_dir", return_value=fake_scripts_dir), \
             mock.patch("subprocess.run", side_effect=fake_run_timeout):
            with self.assertRaises(SystemExit) as ctx:
                sync_check.run_mn_script("mn_moc_index.py", "知识树", self.root)
        self.assertIn("超时", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
