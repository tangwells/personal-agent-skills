#!/usr/bin/env python3
"""Unit tests for mn_prepare_review_pack, mn_plan_summary, and $alias link support."""

import unittest

from apply_zettelkasten_plan import resolve_alias_links
from audit_zettelkasten_plan import DEFAULT_DISCIPLINE_TAGS, audit_plan, load_discipline_tags
from mn_plan_summary import compute_summary, render_markdown
from mn_prepare_review_pack import build_review_pack_markdown, summarize_batches
from mn_relation_index import parse_relation_part


U_ROOT = "11111111-1111-4111-8111-111111111111"
U_ROOT2 = "12121212-1212-4121-8121-121212121212"
U_TPL = "22222222-2222-4222-8222-222222222222"
U_INBOX = "33333333-3333-4333-8333-333333333333"
U_CARD1 = "44444444-4444-4444-8444-444444444444"
U_CARD2 = "55555555-5555-4555-8555-555555555555"
U_CARD3 = "66666666-6666-4666-8666-666666666666"
U_SRC_PARENT = "77777777-7777-4777-8777-777777777777"
U_SIBLING_UNREAD = "88888888-8888-4888-8888-888888888888"
U_SEC = "99999999-9999-4999-8999-999999999999"
U_OLD_CHILD = "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"


def _sample_state():
    return {
        "studySet": "知识树",
        "topicid": "00000000-0000-4000-8000-000000000000",
        "knownExternalNoteIds": [U_SRC_PARENT],
        "existingRelationKeys": [],
        "nodes": {
            U_ROOT: {
                "noteid": U_ROOT,
                "parent": None,
                "childCount": 1,
                "title": "装配线平衡问题; ALBP",
                "isReference": False,
                "hashtags": ["#管理学/管理工程/生产系统管理"],
                "parts": [{"index": -1, "kind": "title", "text": "装配线平衡问题; ALBP"}],
            },
            U_ROOT2: {
                "noteid": U_ROOT2,
                "parent": None,
                "childCount": 0,
                "title": "作业测定",
                "isReference": False,
                "hashtags": ["#管理学/管理工程/生产系统管理"],
                "parts": [{"index": -1, "kind": "title", "text": "作业测定"}],
            },
            U_TPL: {
                "noteid": U_TPL,
                "parent": None,
                "childCount": 0,
                "title": "模板卡",
                "isReference": False,
                "hashtags": [],
                "parts": [{"index": -1, "kind": "title", "text": "模板卡"}],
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
            U_CARD1: {
                "noteid": U_CARD1,
                "parent": U_INBOX,
                "childCount": 0,
                "title": "",
                "isReference": True,
                "hashtags": [],
                "parts": [{"index": 0, "kind": "text", "text": "节拍时间是连续两个产品单元完工间隔"}],
            },
            U_CARD2: {
                "noteid": U_CARD2,
                "parent": U_INBOX,
                "childCount": 0,
                "title": "",
                "isReference": True,
                "hashtags": [],
                "parts": [{"index": 0, "kind": "text", "text": "时间研究确立最佳方法与合理工作日"}],
            },
            U_CARD3: {
                "noteid": U_CARD3,
                "parent": U_INBOX,
                "childCount": 0,
                "title": "",
                "isReference": True,
                "hashtags": [],
                "parts": [{"index": 0, "kind": "text", "text": "仅缩写卡"}],
            },
        },
    }


class TestAliasRelationSupport(unittest.TestCase):
    def setUp(self):
        self.tags = load_discipline_tags(DEFAULT_DISCIPLINE_TAGS)

    def test_parse_relation_part_alias_flag(self):
        txt = "组成 → [节拍时间](marginnote4app://note/$alias:root_ct)\n说明：核心参数"
        edge_strict, _ = parse_relation_part(txt, allow_alias=False)
        self.assertIsNone(edge_strict)
        edge_alias, errs = parse_relation_part(txt, allow_alias=True)
        self.assertIsNotNone(edge_alias)
        self.assertEqual(errs, [])
        self.assertEqual(edge_alias["target_noteid"], "$alias:root_ct")

    def test_audit_allows_alias_in_relation_and_review_comments(self):
        plan = {
            "studySet": "知识树",
            "expectedInboxIds": [U_CARD1, U_CARD2, U_CARD3],
            "createTopRoots": [
                {"alias": "$alias:root_ct", "title": "节拍时间; cycle time", "colorIndex": 4}
            ],
            "moves": [
                {"noteIds": [U_CARD1], "targetParentNoteId": "$alias:root_ct"},
                {"noteIds": [U_CARD2], "targetParentNoteId": U_ROOT2},
            ],
            "reviewComments": [
                {
                    "noteId": U_CARD3,
                    "action": "append",
                    "text": (
                        "【审查建议】待重构\n\n"
                        "问题：缺少定义。\n"
                        "建议：补全后入 [节拍时间](marginnote4app://note/$alias:root_ct)。\n"
                        "来源：[源父卡](marginnote4app://note/" + U_SRC_PARENT + ")。"
                    ),
                }
            ],
            "relationComments": [
                {
                    "sourceNoteId": U_ROOT,
                    "text": "组成 → [节拍时间; cycle time](marginnote4app://note/$alias:root_ct)\n说明：核心上界参数",
                }
            ],
            "hashtagOps": [
                {
                    "noteIds": ["$alias:root_ct"],
                    "operation": "add",
                    "hashtags": ["#管理学/管理工程/生产系统管理"],
                }
            ],
            "deleteDuplicateRefs": [],
        }
        report = audit_plan(plan, _sample_state(), self.tags)
        self.assertTrue(report["ok"], report["errors"])

    def test_audit_rejects_unknown_alias_and_clone_root_composition(self):
        plan = {
            "studySet": "知识树",
            "expectedInboxIds": [U_CARD1, U_CARD2, U_CARD3],
            "cloneRoots": [
                {
                    "alias": "$alias:cloned_root",
                    "templateNoteId": U_TPL,
                    "tempParentNoteId": U_INBOX,
                    "title": "非顶层克隆根",
                }
            ],
            "moves": [
                {"noteIds": [U_CARD1, U_CARD2], "targetParentNoteId": U_ROOT2},
            ],
            "reviewComments": [
                {
                    "noteId": U_CARD3,
                    "action": "append",
                    "text": "【审查建议】待重构\n\n问题：缺定义。\n建议：归入 [未知根](marginnote4app://note/$alias:missing_root)。",
                }
            ],
            "relationComments": [
                {
                    "sourceNoteId": U_ROOT,
                    "text": "组成 → [非顶层克隆根](marginnote4app://note/$alias:cloned_root)\n说明：不应通过",
                }
            ],
            "hashtagOps": [],
            "deleteDuplicateRefs": [],
        }
        report = audit_plan(plan, _sample_state(), self.tags)
        self.assertFalse(report["ok"])
        joined = "\n".join(report["errors"])
        self.assertIn("missing_root", joined)
        self.assertIn("目标卡必须是非引用顶层根卡片", joined)

    def test_resolve_alias_links_replaces_only_aliases(self):
        amap = {"$alias:root_ct": "AC180FB4-1AAC-4A8D-8E1B-588F03513558"}
        raw = (
            "组成 → [节拍时间](marginnote4app://note/$alias:root_ct) "
            "并参照 [旧根](marginnote4app://note/" + U_ROOT + ")"
        )
        out = resolve_alias_links(raw, amap)
        self.assertIn("marginnote4app://note/AC180FB4-1AAC-4A8D-8E1B-588F03513558", out)
        self.assertIn("marginnote4app://note/" + U_ROOT, out)
        self.assertNotIn("$alias:root_ct", out)


class TestReviewPackAndPlanSummary(unittest.TestCase):
    def _fixture_data(self):
        inbox = {
            "studySet": "知识树",
            "counts": {"inboxCards": 3, "manualClusters": 0},
            "clusters": [],
            "flatCards": [
                {
                    "noteid": U_CARD1,
                    "bodyText": "节拍时间是连续两个产品单元完工的时间间隔，用于装配线平衡问题。",
                    "preview": "节拍时间是连续两个产品单元完工的时间间隔",
                    "isReference": True,
                    "sourceStudySet": "2026",
                    "sourceStudySetId": "SS-2026",
                    "sourceParentNoteId": U_SRC_PARENT,
                    "sourceParentTitle": "Preliminary design phase",
                    "sourceAnchor": {"bookmd5": "2fe9bfa500000000", "page": 4},
                    "parts": [{"index": 0, "kind": "text", "text": "节拍时间是连续两个产品单元完工的时间间隔"}],
                    "reviewComments": [],
                },
                {
                    "noteid": U_CARD2,
                    "bodyText": "时间研究属于作业测定的核心程序。",
                    "preview": "时间研究属于作业测定的核心程序",
                    "isReference": True,
                    "sourceStudySet": "2026",
                    "sourceStudySetId": "SS-2026",
                    "sourceParentNoteId": U_SRC_PARENT,
                    "sourceParentTitle": "Detailed design phase",
                    "sourceAnchor": {"bookmd5": "2fe9bfa500000000", "page": 6},
                    "parts": [],
                    "reviewComments": [],
                },
                {
                    "noteid": U_CARD3,
                    "bodyText": "仅缩写卡",
                    "preview": "仅缩写卡",
                    "isReference": True,
                    "sourceStudySet": "2024",
                    "sourceStudySetId": "SS-2024",
                    "sourceParentNoteId": U_SRC_PARENT,
                    "sourceParentTitle": "Old note",
                    "sourceAnchor": {"bookmd5": "2586b55600000000", "page": 10},
                    "parts": [],
                    "reviewComments": [{"index": 1, "text": "【审查建议】材料不足\n\n问题：缺定义。"}],
                },
            ],
            "cards": {},
            "sourceParents": {
                U_SRC_PARENT: {
                    "noteid": U_SRC_PARENT,
                    "title": "",
                    "bodyText": "The Preliminary Design Phase focuses on cycle time and assembly line balancing.",
                    "parts": [],
                    "sectionNoteId": U_SEC,
                    "sourceAnchor": {"bookmd5": "2fe9bfa500000000", "page": 4},
                }
            },
            "sourceSections": {
                U_SEC: {
                    "sectionNoteId": U_SEC,
                    "title": "Method",
                    "excerptCards": [
                        {"noteid": U_SRC_PARENT, "title": "", "preview": "Preliminary Design"},
                        {"noteid": U_SIBLING_UNREAD, "title": "Sibling", "preview": "Extra sibling excerpt"},
                    ],
                }
            },
        }
        moc = {
            "studySet": "知识树",
            "nodes": [
                {
                    "noteid": U_INBOX,
                    "parent": None,
                    "title": "inbox",
                    "role": "未分类",
                    "hashtags": [],
                    "bodyPreview": "",
                },
                {
                    "noteid": U_ROOT,
                    "parent": None,
                    "title": "装配线平衡问题; ALBP",
                    "role": "课题卡",
                    "hashtags": ["#管理学/管理工程/生产系统管理"],
                    "bodyPreview": "",
                    "topicContracts": ["**主题契约**\n回答：如何平衡装配线？"],
                },
                {
                    "noteid": U_OLD_CHILD,
                    "parent": U_ROOT,
                    "title": "",
                    "role": "原子卡",
                    "hashtags": [],
                    "bodyPreview": "同论文旧卡",
                    "sourceAnchor": {"bookmd5": "2fe9bfa500000000", "page": 2},
                },
                {
                    "noteid": U_ROOT2,
                    "parent": None,
                    "title": "作业测定",
                    "role": "课题卡",
                    "hashtags": ["#管理学/管理工程/生产系统管理"],
                    "bodyPreview": "",
                },
            ],
        }
        rel = {"relations": []}
        return inbox, moc, rel

    def test_summarize_batches_and_build_pack(self):
        inbox, moc, rel = self._fixture_data()
        rows = summarize_batches(inbox, doc_titles={"2fe9bfa500000000": "Battini 2011"})
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["docTitle"], "Battini 2011")
        self.assertEqual(rows[0]["unreviewed"], 2)
        self.assertEqual(rows[1]["reviewed"], 1)

        md = build_review_pack_markdown(
            inbox, moc, rel, inbox["flatCards"][:2], doc_titles={"2fe9bfa500000000": "Battini 2011"}
        )
        self.assertIn(U_CARD1, md)
        self.assertIn(U_CARD2, md)
        self.assertIn(U_SIBLING_UNREAD, md)  # unread sibling listed
        self.assertIn("装配线平衡问题; ALBP", md)  # same-book root matched
        self.assertIn("作业测定", md)  # exact title match even with 0 children

    def test_plan_summary_renders_new_and_updated_roots(self):
        _, moc, _ = self._fixture_data()
        plan = {
            "studySet": "知识树",
            "expectedInboxIds": [U_CARD1, U_CARD2, U_CARD3],
            "createTopRoots": [
                {
                    "alias": "$alias:root_ct",
                    "title": "节拍时间; cycle time",
                    "colorIndex": 4,
                    "topicContract": "",
                }
            ],
            "moves": [
                {"noteIds": [U_CARD1], "targetParentNoteId": "$alias:root_ct"},
                {"noteIds": [U_CARD2], "targetParentNoteId": U_ROOT2},
            ],
            "reviewComments": [
                {
                    "noteId": U_CARD3,
                    "action": "append",
                    "text": "【审查建议】材料不足\n\n问题：仅列缩写无定义。\n建议：补资料。",
                }
            ],
            "relationComments": [
                {
                    "sourceNoteId": U_ROOT,
                    "text": "组成 → [节拍时间; cycle time](marginnote4app://note/$alias:root_ct)\n说明：核心参数",
                }
            ],
            "hashtagOps": [
                {
                    "noteIds": ["$alias:root_ct"],
                    "operation": "add",
                    "hashtags": ["#管理学/管理工程/生产系统管理"],
                }
            ],
            "deleteDuplicateRefs": [],
        }
        summary = compute_summary(plan, moc)
        self.assertEqual(len(summary["newRoots"]), 1)
        self.assertEqual(len(summary["newRoots"][0]["addedCards"]), 1)
        self.assertEqual(len(summary["existingRootsWithCards"]), 1)
        self.assertEqual(summary["existingRootsWithCards"][0]["title"], "作业测定")
        self.assertEqual(summary["existingRootsWithCards"][0]["addedCount"], 1)
        self.assertEqual(summary["rootRelationCount"], 1)
        self.assertEqual(len(summary["relOnlyExistingRoots"]), 1)

        md = render_markdown(summary)
        self.assertIn("新增顶层根节点（1）", md)
        self.assertIn("有新卡加入的旧根节点（1）", md)
        self.assertIn("节拍时间; cycle time", md)
        self.assertIn("作业测定", md)
        self.assertIn("仅新增关系、未加新卡的旧根", md)
        self.assertIn("材料不足", md)


if __name__ == "__main__":
    unittest.main()
