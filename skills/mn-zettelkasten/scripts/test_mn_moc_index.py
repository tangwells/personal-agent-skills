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


if __name__ == "__main__":
    unittest.main()
