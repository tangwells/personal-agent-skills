#!/usr/bin/env python3
"""Unit tests for audit_zettelkasten_plan and upgraded mn_inbox_review helpers."""

import os
import unittest

from audit_zettelkasten_plan import (
    DEFAULT_DISCIPLINE_TAGS,
    audit_plan,
    find_bare_card_ids,
    load_discipline_tags,
    parse_discipline_tags,
)
from mn_inbox_review import find_bare_short_ids, full_body_text


U_ROOT = "11111111-1111-4111-8111-111111111111"
U_TPL = "22222222-2222-4222-8222-222222222222"
U_INBOX = "33333333-3333-4333-8333-333333333333"
U_KEPT = "44444444-4444-4444-8444-444444444444"
U_DUP = "55555555-5555-4555-8555-555555555555"
U_REWRITE = "66666666-6666-4666-8666-666666666666"
U_SRC = "77777777-7777-4777-8777-777777777777"
U_PARENT_REF = "88888888-8888-4888-8888-888888888888"


def base_state():
    return {
        "studySet": "知识树",
        "topicid": "00000000-0000-4000-8000-000000000000",
        "knownExternalNoteIds": [U_SRC],
        "existingRelationKeys": [],
        "nodes": {
            U_ROOT: {
                "noteid": U_ROOT,
                "parent": None,
                "childCount": 0,
                "title": "机器学习",
                "isReference": False,
                "hashtags": [],
                "parts": [{"index": -1, "kind": "title", "text": "机器学习"}],
            },
            U_TPL: {
                "noteid": U_TPL,
                "parent": None,
                "childCount": 0,
                "title": "模板概念",
                "isReference": False,
                "hashtags": [],
                "parts": [{"index": -1, "kind": "title", "text": "模板概念"}],
            },
            U_INBOX: {
                "noteid": U_INBOX,
                "parent": None,
                "childCount": 3,
                "title": "inbox",
                "isReference": False,
                "hashtags": [],
                "parts": [{"index": -1, "kind": "title", "text": "inbox"}],
            },
            U_KEPT: {
                "noteid": U_KEPT,
                "parent": U_INBOX,
                "childCount": 0,
                "title": "",
                "isReference": True,
                "hashtags": [],
                "parts": [{"index": 0, "kind": "text", "text": "保留主卡命题"}],
            },
            U_DUP: {
                "noteid": U_DUP,
                "parent": U_INBOX,
                "childCount": 0,
                "title": "",
                "isReference": True,
                "hashtags": [],
                "parts": [{"index": 0, "kind": "text", "text": "重复引用卡"}],
            },
            U_REWRITE: {
                "noteid": U_REWRITE,
                "parent": U_INBOX,
                "childCount": 0,
                "title": "",
                "isReference": True,
                "hashtags": [],
                "parts": [
                    {"index": 0, "kind": "text", "text": "待重构卡"},
                    {"index": 2, "kind": "text", "text": "【审查建议】待重构\n\n问题：旧。\n建议：改。\n来源：PDF p.1。"},
                ],
            },
            U_PARENT_REF: {
                "noteid": U_PARENT_REF,
                "parent": U_ROOT,
                "childCount": 1,
                "title": "",
                "isReference": True,
                "hashtags": [],
                "parts": [{"index": 0, "kind": "text", "text": "有子卡的引用卡"}],
            },
        },
    }


def valid_plan():
    return {
        "studySet": "知识树",
        "expectedInboxIds": [U_KEPT, U_DUP, U_REWRITE],
        "cloneRoots": [
            {
                "alias": "$alias:new_concept",
                "templateNoteId": U_TPL,
                "tempParentNoteId": U_INBOX,
                "title": "监督学习",
            }
        ],
        "moves": [
            {"noteIds": [U_KEPT], "targetParentNoteId": "$alias:new_concept"}
        ],
        "reviewComments": [
            {
                "noteId": U_REWRITE,
                "action": "update",
                "index": 2,
                "text": (
                    "【审查建议】待重构\n\n"
                    f"问题：与 [保留卡](marginnote4app://note/{U_KEPT}) 边界不清。\n"
                    f"建议：参考 [源父摘录](marginnote4app://note/{U_SRC}) 补足条件。\n"
                    "来源：PDF p.18；已核对。"
                ),
            }
        ],
        "relationComments": [
            {
                "sourceNoteId": U_KEPT,
                "text": (
                    f"支持 → [有子卡卡](marginnote4app://note/{U_PARENT_REF})\n"
                    "依据：受控实验显示误差显著下降\n"
                    "范围：监督学习分类模型评估"
                ),
            }
        ],
        "hashtagOps": [
            {
                "noteIds": [U_ROOT, "$alias:new_concept"],
                "operation": "add",
                "hashtags": ["#计算机科学技术/人工智能/人工智能理论"],
            }
        ],
        "deleteDuplicateRefs": [
            {"noteId": U_DUP, "keptNoteId": U_KEPT, "reason": "语义重复"}
        ],
    }


class ZettelkastenPlanTests(unittest.TestCase):
    def setUp(self):
        self.tags = load_discipline_tags(DEFAULT_DISCIPLINE_TAGS)

    def test_real_discipline_tags_file_parses_active_and_legacy(self):
        self.assertIn("#计算机科学技术/人工智能/人工智能理论", self.tags["active"])
        self.assertIn("#计算机科学技术/计算机软件/数据库", self.tags["active"])
        self.assertIn("#计算机科学技术/计算机软件/程序设计及其语言", self.tags["active"])
        self.assertIn("#数学/计算数学/数值代数", self.tags["active"])
        self.assertIn("#管理学/管理工程/生产系统管理", self.tags["active"])
        self.assertIn("#管理学/管理工程/项目管理", self.tags["legacy"])
        self.assertNotIn("#管理学/管理工程/项目管理", self.tags["active"])

    def test_find_bare_card_ids_allows_links_and_flags_bare_ids(self):
        linked = f"保留 [28E2AB47](marginnote4app://note/28E2AB47-E6B8-4C1B-9227-4DAB6ABCE34E) 与普通文本 20261121"
        self.assertEqual(find_bare_card_ids(linked, {"28E2AB47"}), [])
        bare = "保留 28E2AB47 与 65D612FF，以及 [已链接](marginnote4app://note/4F4D6999-4F3A-4BA0-9E2F-5A3E2029F786)"
        self.assertEqual(find_bare_card_ids(bare, {"28E2AB47", "65D612FF", "4F4D6999"}), ["28E2AB47", "65D612FF"])
        self.assertEqual(find_bare_short_ids(bare, {"28E2AB47", "65D612FF"}), ["28E2AB47", "65D612FF"])

    def test_full_body_text_is_not_truncated_at_500(self):
        long_text = "x" * 700
        note = {"parts": [{"kind": "title", "text": "T"}, {"kind": "text", "text": long_text}]}
        self.assertEqual(len(full_body_text(note)), 700)

    def test_happy_path_passes(self):
        res = audit_plan(valid_plan(), base_state(), self.tags)
        self.assertTrue(res["ok"], res["errors"])

    def test_rejects_typo_uuid_and_missing_coverage(self):
        plan = valid_plan()
        plan["moves"][0]["noteIds"] = ["99999999-9999-4999-8999-999999999999"]
        res = audit_plan(plan, base_state(), self.tags)
        self.assertFalse(res["ok"])
        self.assertTrue(any("note_not_in_study_set" in e for e in res["errors"]))
        self.assertTrue(any("coverage incomplete" in e for e in res["errors"]))

    def test_rejects_bare_id_in_review_comment(self):
        plan = valid_plan()
        plan["reviewComments"][0]["text"] = "【审查建议】待重构\n\n问题：参考 44444444。\n建议：补条件。\n来源：PDF p.1。"
        res = audit_plan(plan, base_state(), self.tags)
        self.assertFalse(res["ok"])
        self.assertTrue(any("bare card ID" in e for e in res["errors"]))

    def test_rejects_invalid_and_duplicate_relation(self):
        plan = valid_plan()
        plan["relationComments"].append({"sourceNoteId": U_KEPT, "text": "相关 ↔ 无效格式"})
        res = audit_plan(plan, base_state(), self.tags)
        self.assertFalse(res["ok"])
        self.assertTrue(any("relation syntax error" in e for e in res["errors"]))

        plan2 = valid_plan()
        state = base_state()
        state["existingRelationKeys"] = [[
            U_KEPT,
            "支持",
            U_PARENT_REF,
            "依据：受控实验显示误差显著下降\n范围：监督学习分类模型评估",
        ]]
        res2 = audit_plan(plan2, state, self.tags)
        self.assertFalse(res2["ok"])
        self.assertTrue(any("duplicate existing relation key" in e for e in res2["errors"]))

    def test_rejects_non_whitelisted_and_legacy_hashtags_on_add_but_allows_remove(self):
        plan = valid_plan()
        plan["hashtagOps"][0]["hashtags"] = ["#工学/计算机科学与技术/人工智能"]
        res = audit_plan(plan, base_state(), self.tags)
        self.assertFalse(res["ok"])
        self.assertTrue(any("not in active whitelist" in e for e in res["errors"]))

        plan2 = valid_plan()
        plan2["hashtagOps"][0]["hashtags"] = ["#管理学/管理工程/项目管理"]
        res2 = audit_plan(plan2, base_state(), self.tags)
        self.assertFalse(res2["ok"])
        self.assertTrue(any("legacy-exception" in e for e in res2["errors"]))

        plan3 = valid_plan()
        plan3["hashtagOps"].insert(0, {
            "noteIds": [U_ROOT],
            "operation": "remove",
            "hashtags": ["#工学/计算机科学与技术/人工智能"],
        })
        res3 = audit_plan(plan3, base_state(), self.tags)
        self.assertTrue(res3["ok"], res3["errors"])

    def test_rejects_tagging_reference_card_and_null_move(self):
        plan = valid_plan()
        plan["hashtagOps"][0]["noteIds"] = [U_KEPT]
        plan["moves"][0]["targetParentNoteId"] = None
        res = audit_plan(plan, base_state(), self.tags)
        self.assertFalse(res["ok"])
        self.assertTrue(any("reference card" in e for e in res["errors"]))
        self.assertTrue(any("cannot be null or empty" in e for e in res["errors"]))

    def test_rejects_all_four_delete_guardrail_violations(self):
        # Guardrail 1: non-reference card
        p1 = valid_plan()
        p1["deleteDuplicateRefs"] = [{"noteId": U_ROOT, "keptNoteId": U_KEPT}]
        r1 = audit_plan(p1, base_state(), self.tags)
        self.assertFalse(r1["ok"])
        self.assertTrue(any("guardrail #1" in e for e in r1["errors"]))

        # Guardrail 2: childCount > 0
        p2 = valid_plan()
        p2["deleteDuplicateRefs"] = [{"noteId": U_PARENT_REF, "keptNoteId": U_KEPT}]
        r2 = audit_plan(p2, base_state(), self.tags)
        self.assertFalse(r2["ok"])
        self.assertTrue(any("guardrail #2" in e for e in r2["errors"]))

        # Guardrail 3a: keptNoteId == noteId
        p3 = valid_plan()
        p3["deleteDuplicateRefs"] = [{"noteId": U_DUP, "keptNoteId": U_DUP}]
        r3 = audit_plan(p3, base_state(), self.tags)
        self.assertFalse(r3["ok"])
        self.assertTrue(any("guardrail #3" in e for e in r3["errors"]))

        # Guardrail 3b: keptNoteId also in delete set
        p4 = valid_plan()
        p4["deleteDuplicateRefs"] = [
            {"noteId": U_DUP, "keptNoteId": U_KEPT},
            {"noteId": U_KEPT, "keptNoteId": U_REWRITE},
        ]
        r4 = audit_plan(p4, base_state(), self.tags)
        self.assertFalse(r4["ok"])
        self.assertTrue(any("guardrail #3" in e for e in r4["errors"]))

    def test_create_top_roots_and_root_only_is_a_has_part(self):
        # Valid: createTopRoots + 上下位/组成 between non-reference top-level roots
        p = valid_plan()
        p["cloneRoots"] = []
        p["createTopRoots"] = [
            {"alias": "$alias:new_concept", "title": "监督学习", "colorIndex": 4}
        ]
        p["relationComments"] = [
            {
                "sourceNoteId": "$alias:new_concept",
                "text": f"上下位 → [机器学习](marginnote4app://note/{U_ROOT})",
            },
            {
                "sourceNoteId": U_ROOT,
                "text": f"组成 → [模板概念](marginnote4app://note/{U_TPL})\n说明：构件示例",
            },
        ]
        res = audit_plan(p, base_state(), self.tags)
        self.assertTrue(res["ok"], res["errors"])

        # Reject: 上下位 written on a reference/atomic card
        p_bad_src = valid_plan()
        p_bad_src["relationComments"] = [
            {
                "sourceNoteId": U_KEPT,
                "text": f"上下位 → [机器学习](marginnote4app://note/{U_ROOT})",
            }
        ]
        res_bad_src = audit_plan(p_bad_src, base_state(), self.tags)
        self.assertFalse(res_bad_src["ok"])
        self.assertTrue(any("非引用顶层根卡片" in e for e in res_bad_src["errors"]))

        # Reject: 组成 pointing to a reference/atomic card
        p_bad_tgt = valid_plan()
        p_bad_tgt["relationComments"] = [
            {
                "sourceNoteId": U_ROOT,
                "text": f"组成 → [保留主卡](marginnote4app://note/{U_KEPT})",
            }
        ]
        res_bad_tgt = audit_plan(p_bad_tgt, base_state(), self.tags)
        self.assertFalse(res_bad_tgt["ok"])
        self.assertTrue(any("目标卡必须是非引用顶层根卡片" in e for e in res_bad_tgt["errors"]))


if __name__ == "__main__":
    unittest.main()
