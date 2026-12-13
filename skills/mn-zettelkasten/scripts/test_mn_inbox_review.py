#!/usr/bin/env python3
"""Unit tests for review-comment parsing in mn_inbox_review.py."""

import collections
import unittest

from mn_inbox_review import (
    body_preview,
    build_existing_moc_matches,
    build_source_sections,
    classify_direct_cards,
    compact_parts,
    merged_parts_text,
    review_comments,
)


class ReviewCommentTests(unittest.TestCase):
    def test_parses_valid_status(self):
        note = {
            "parts": [
                {"index": 0, "kind": "text", "text": "card body"},
                {
                    "index": 1,
                    "kind": "text",
                    "text": "【审查建议】待重构\n\n问题：缺少条件。",
                },
            ]
        }
        comments = review_comments(note)
        self.assertEqual(len(comments), 1)
        self.assertEqual(comments[0]["status"], "待重构")
        self.assertTrue(comments[0]["valid"])

    def test_rejects_unknown_status(self):
        note = {
            "parts": [
                {
                    "index": 2,
                    "kind": "text",
                    "text": "【审查建议】已看\n\n问题：未知状态。",
                }
            ]
        }
        comments = review_comments(note)
        self.assertEqual(len(comments), 1)
        self.assertIsNone(comments[0]["status"])
        self.assertFalse(comments[0]["valid"])

    def test_ignores_marker_that_is_not_first_text(self):
        note = {
            "parts": [
                {
                    "index": 1,
                    "kind": "text",
                    "text": "说明\n【审查建议】待重构",
                }
            ]
        }
        self.assertEqual(review_comments(note), [])

    def test_body_preview_skips_title_part(self):
        note = {
            "parts": [
                {"kind": "title", "text": "title"},
                {"kind": "text", "text": "line one\nline two"},
            ]
        }
        self.assertEqual(body_preview(note), "line one line two")

    def test_manual_cluster_and_flat_card_are_separated(self):
        direct = [
            {"noteid": "root"},
            {"noteid": "flat"},
        ]
        children = collections.defaultdict(list)
        children["root"] = [{"noteid": "child"}]
        clusters, flat = classify_direct_cards(direct, children)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0]["rootNoteId"], "root")
        self.assertEqual(clusters[0]["memberNoteIds"], ["child"])
        self.assertEqual(flat, ["flat"])

    def test_merged_parts_text_and_compact_parts_include_comments_and_ocr(self):
        note = {
            "parts": [
                {"index": 0, "kind": "title", "text": "忽略标题"},
                {"index": 0, "kind": "text", "text": "主段正文"},
                {"index": 1, "kind": "text", "text": "合并评论式(2)"},
                {"index": 2, "kind": "excerpt_image", "text": "", "ocrText": "OCR公式"},
                {"index": 3, "kind": "excerpt_image", "text": "重复文本", "ocrText": "重复文本"},
            ]
        }
        self.assertEqual(
            merged_parts_text(note),
            "主段正文\n\n合并评论式(2)\n\nOCR公式\n\n重复文本",
        )
        compacted = compact_parts(note)
        self.assertEqual(compacted[3]["ocrText"], "OCR公式")
        self.assertNotIn("ocrText", compacted[1])

    def test_build_source_sections_dedups_and_excludes_flashcard_siblings(self):
        source_trees = {
            "SS1": {
                "nodes": [
                    {"noteid": "SEC1", "parent": None, "title": "1.1 Section", "childCount": 2},
                    {"noteid": "SP1", "parent": "SEC1", "preview": "摘录一", "childCount": 2},
                    {"noteid": "SP2", "parent": "SEC1", "preview": "摘录二", "childCount": 1},
                    {"noteid": "FC1", "parent": "SP1", "preview": "闪卡一", "childCount": 0},
                    {"noteid": "FC2", "parent": "SP1", "preview": "闪卡二", "childCount": 0},
                ],
            }
        }
        source_trees["SS1"]["byId"] = {n["noteid"]: n for n in source_trees["SS1"]["nodes"]}
        sections, sp_to_sec = build_source_sections(["SP1", "SP2"], source_trees, {"SS1": "源集"})
        self.assertEqual(list(sections.keys()), ["SEC1"])
        self.assertEqual(sp_to_sec["SP1"], ("SS1", "SEC1"))
        self.assertEqual(sp_to_sec["SP2"], ("SS1", "SEC1"))
        ids = [item["noteid"] for item in sections["SEC1"]["excerptCards"]]
        self.assertEqual(ids, ["SP1", "SP2"])
        self.assertTrue(sections["SEC1"]["excerptCards"][0]["isSourceParent"])

    def test_build_existing_moc_matches_finds_same_parent_and_same_page(self):
        cards = {
            "INBOX": {"noteid": "INBOX"},
            "I1": {
                "noteid": "I1",
                "sourceStudySetId": "SS1",
                "sourceParentNoteId": "SP1",
                "sourceAnchor": {"bookmd5": "BOOK1", "page": 10},
            },
        }
        non_inbox_notes = {
            "M_SP": {
                "noteid": "M_SP",
                "title": "同源父卡存量",
                "reference": {
                    "sourceNoteId": "SRC_A",
                    "sourceNotebook": {"topicid": "SS1"},
                },
                "sourceAnchor": {"bookmd5": "BOOK1", "page": 10},
            },
            "M_PAGE": {
                "noteid": "M_PAGE",
                "title": "同页其他父卡",
                "reference": {
                    "sourceNoteId": "SRC_B",
                    "sourceNotebook": {"topicid": "SS1"},
                },
                "sourceAnchor": {"bookmd5": "BOOK1", "page": 10},
            },
        }
        tree_by_id = {
            "M_SP": {"noteid": "M_SP", "parent": "ROOT1", "title": "同源父卡存量", "childCount": 2},
            "M_PAGE": {"noteid": "M_PAGE", "parent": "ROOT1", "title": "同页其他父卡", "childCount": 0},
        }
        source_trees = {
            "SS1": {
                "byId": {
                    "SRC_A": {"noteid": "SRC_A", "parent": "SP1"},
                    "SRC_B": {"noteid": "SRC_B", "parent": "SP2"},
                }
            }
        }
        counts = build_existing_moc_matches(
            cards, "INBOX", non_inbox_notes, tree_by_id, source_trees
        )
        self.assertEqual(counts, {"sameSourceParentCards": 1, "sameBookPageCards": 1})
        self.assertEqual([x["noteid"] for x in cards["I1"]["existingMocSameSourceParent"]], ["M_SP"])
        self.assertEqual([x["noteid"] for x in cards["I1"]["existingMocSameBookPage"]], ["M_PAGE"])


if __name__ == "__main__":
    unittest.main()
