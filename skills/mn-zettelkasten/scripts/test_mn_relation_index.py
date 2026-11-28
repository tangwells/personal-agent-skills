#!/usr/bin/env python3
"""Unit tests for review-comment exclusion in the relation index."""

import unittest

from mn_relation_index import is_review_comment, parse_relation_part


class ReviewCommentExclusionTests(unittest.TestCase):
    def test_review_marker_is_excluded(self):
        self.assertTrue(is_review_comment("【审查建议】待重构\n\n问题：缺少条件。"))

    def test_leading_whitespace_is_excluded(self):
        self.assertTrue(is_review_comment("\n  【审查建议】暂缓"))

    def test_relation_comment_is_not_excluded(self):
        self.assertFalse(
            is_review_comment(
                "支持 → [某命题](marginnote4app://note/"
                "01234567-89AB-CDEF-0123-456789ABCDEF)\n依据：证据"
            )
        )

    def test_parse_is_a_and_has_part_relations(self):
        edge1, errs1 = parse_relation_part(
            "上下位 → [概念模型](marginnote4app://note/01234567-89AB-CDEF-0123-456789ABCDEF)"
        )
        self.assertEqual(errs1, [])
        self.assertEqual(edge1["relation"], "上下位")
        self.assertEqual(edge1["arrow"], "→")

        edge2, errs2 = parse_relation_part(
            "组成 → [数据库管理系统](marginnote4app://note/01234567-89AB-CDEF-0123-456789ABCDEF)\n说明：核心软件层"
        )
        self.assertEqual(errs2, [])
        self.assertEqual(edge2["relation"], "组成")
        self.assertEqual(edge2["qualifier"], "说明：核心软件层")

        _, errs3 = parse_relation_part(
            "上下位 ↔ [概念模型](marginnote4app://note/01234567-89AB-CDEF-0123-456789ABCDEF)"
        )
        self.assertTrue(any("→" in e for e in errs3))


if __name__ == "__main__":
    unittest.main()
