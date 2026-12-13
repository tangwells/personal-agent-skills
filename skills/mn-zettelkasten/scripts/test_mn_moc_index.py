#!/usr/bin/env python3
"""Unit tests for mn_moc_index.py provenance parsing helpers."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mn_moc_index as moc_index  # noqa: E402


class TestMnMocIndexHelpers(unittest.TestCase):
    def test_parse_metadata_comment_colons_multiline_and_missing(self):
        note_cn = {
            "parts": [
                {"index": 0, "kind": "text", "text": "核心命题正文"},
                {
                    "index": 1,
                    "kind": "comment",
                    "text": "- *Reference*： 《机器学习实战》\n- *Section*：第 1 章 > 过拟合\n- *Topic*：监督学习\n额外补充说明",
                },
            ]
        }
        parsed = moc_index.parse_metadata_comment(note_cn)
        self.assertEqual(parsed["reference"], "《机器学习实战》")
        self.assertEqual(parsed["section"], "第 1 章 > 过拟合")
        self.assertEqual(parsed["topic"], "监督学习")
        self.assertEqual(moc_index.section_of(note_cn), "第 1 章 > 过拟合")

        note_ascii_partial = {
            "parts": [
                {"index": 1, "kind": "comment", "text": "*Reference*: Deep Learning\n*Section*: Ch.5"},
            ]
        }
        parsed_partial = moc_index.parse_metadata_comment(note_ascii_partial)
        self.assertEqual(parsed_partial["reference"], "Deep Learning")
        self.assertEqual(parsed_partial["section"], "Ch.5")
        self.assertEqual(parsed_partial["topic"], "")

        self.assertEqual(
            moc_index.parse_metadata_comment({"parts": []}),
            {"reference": "", "section": "", "topic": ""},
        )

    def test_non_title_parts_of_filters_title_and_blank(self):
        note = {
            "parts": [
                {"index": 0, "kind": "title", "text": "过拟合"},
                {"index": 1, "kind": "text", "text": "  第一段正文  "},
                {"index": 2, "kind": "comment", "text": "   \n  "},
                {"index": 3, "kind": "comment", "text": "补充批注"},
            ]
        }
        parts = moc_index.non_title_parts_of(note)
        self.assertEqual(
            parts,
            [
                {"index": 1, "kind": "text", "text": "第一段正文"},
                {"index": 3, "kind": "comment", "text": "补充批注"},
            ],
        )

    def test_render_roots_markdown_includes_only_top_roots_with_full_uuid(self):
        root_uuid = "11111111-1111-4111-8111-111111111111"
        child_uuid = "22222222-2222-4222-8222-222222222222"
        rows = [
            {
                "noteid": root_uuid,
                "parent": None,
                "childCount": 1,
                "title": "机器学习",
                "colorIndex": 9,
                "isReference": False,
                "isSubMapRoot": False,
                "hashtags": ["#计算机科学技术/人工智能/人工智能理论"],
                "topicContracts": ["**主题契约**\n\n回答：机器学习研究什么？"],
            },
            {
                "noteid": child_uuid,
                "parent": root_uuid,
                "childCount": 0,
                "title": "",
                "colorIndex": 1,
                "isReference": True,
                "isSubMapRoot": False,
                "hashtags": [],
                "topicContracts": [],
                "bodyPreview": "子原子卡正文不应出现在根目录中",
            },
        ]
        md = moc_index.render_roots_markdown(
            "知识树",
            "00000000-0000-4000-8000-000000000000",
            rows,
            {"机器学习": [root_uuid, "33333333-3333-4333-8333-333333333333"]},
            ["#计算机科学技术/人工智能/人工智能理论"],
            generated_str="2026-12-06 14:20",
        )
        self.assertIn(root_uuid, md)
        self.assertIn("#计算机科学技术/人工智能/人工智能理论", md)
        self.assertIn("契约：**主题契约**", md)
        self.assertNotIn(child_uuid, md)
        self.assertNotIn("子原子卡正文不应出现在根目录中", md)


if __name__ == "__main__":
    unittest.main()
