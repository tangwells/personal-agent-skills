#!/usr/bin/env python3
"""Unit tests for mn_traceback.py helpers."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mn_traceback import compact_note_item, parse_page_range, validate_uuids  # noqa: E402


class MnTracebackTests(unittest.TestCase):
    def test_validate_uuids_dedups_and_rejects_short_id(self):
        u1 = "11111111-1111-4111-8111-111111111111"
        u2 = "22222222-2222-4222-8222-222222222222"
        self.assertEqual(validate_uuids([u1, u1.lower(), u2]), [u1, u2])
        with self.assertRaises(ValueError):
            validate_uuids(["11111111"])
        with self.assertRaises(ValueError):
            validate_uuids([])

    def test_parse_page_range_valid_and_bounds(self):
        self.assertEqual(
            parse_page_range("abc123:20-24"),
            {"key": "abc123:20-24", "bookmd5": "abc123", "start": 20, "end": 24},
        )
        self.assertEqual(
            parse_page_range("abc123:7"),
            {"key": "abc123:7-7", "bookmd5": "abc123", "start": 7, "end": 7},
        )
        with self.assertRaises(ValueError):
            parse_page_range("abc123:1-6")
        with self.assertRaises(ValueError):
            parse_page_range("abc123:10-8")
        with self.assertRaises(ValueError):
            parse_page_range("abc123:0-2")
        with self.assertRaises(ValueError):
            parse_page_range("bad_spec")

    def test_compact_note_item_merges_comments_and_ocr(self):
        note = {
            "noteid": "11111111-1111-4111-8111-111111111111",
            "title": "标题",
            "parts": [
                {"index": -1, "kind": "title", "text": "标题"},
                {"index": 0, "kind": "text", "text": "正文"},
                {"index": 1, "kind": "excerpt_image", "text": "", "ocrText": "OCR公式"},
                {"index": 2, "kind": "comment", "text": "补充评论"},
            ],
            "sourceAnchor": {"bookmd5": "md5", "page": 20},
            "hashtags": [],
            "reference": {},
        }
        item = compact_note_item(note)
        self.assertEqual(item["title"], "标题")
        self.assertEqual(item["bodyText"], "正文\n\nOCR公式\n\n补充评论")
        self.assertEqual(item["parts"][2]["ocrText"], "OCR公式")
        self.assertNotIn("ocrText", item["parts"][1])


if __name__ == "__main__":
    unittest.main()
