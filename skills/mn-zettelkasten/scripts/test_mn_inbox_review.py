#!/usr/bin/env python3
"""Unit tests for review-comment parsing in mn_inbox_review.py."""

import collections
import unittest

from mn_inbox_review import body_preview, classify_direct_cards, review_comments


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


if __name__ == "__main__":
    unittest.main()
