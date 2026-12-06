import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mn_card_images as card_images  # noqa: E402


CARD_1 = "11111111-1111-1111-1111-111111111111"
SRC_1 = "99999999-9999-9999-9999-999999999999"
CARD_2 = "22222222-2222-2222-2222-222222222222"


class TestMnCardImages(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_extract_visual_parts_dedups_blank_and_handles_occlusion(self):
        note_item = {
            "noteid": CARD_1,
            "parts": [
                {"index": 0, "kind": "title", "text": "标题"},
                {
                    "index": 1,
                    "kind": "excerpt_image",
                    "contentId": "img-a",
                    "mimeType": "image/jpeg",
                    "ocrText": "架构图",
                    "occlusion": {"coordinateSpace": "normalized", "masks": [{"index": 0}]},
                    "occlusionBaseContentPath": f"/notes/{CARD_1}/content/img-a?layers=base",
                    "contentPath": f"/notes/{CARD_1}/content/img-a",
                },
                {
                    "index": 2,
                    "kind": "blank_image",
                    "source": "blank",
                    "composite": True,
                    "contentId": "blank-2",
                    "mimeType": "image/png",
                    "contentPath": f"/notes/{CARD_1}/content/blank-2",
                },
                {
                    "index": 2,
                    "kind": "ink",
                    "source": "blank",
                    "contentId": "ink-2",
                    "mimeType": "image/png",
                    "contentPath": f"/notes/{CARD_1}/content/ink-2",
                },
                {
                    "index": 3,
                    "kind": "ink",
                    "source": "mindmap",
                    "contentId": "ink-3",
                    "mimeType": "image/png",
                    "contentPath": f"/notes/{CARD_1}/content/ink-3",
                },
            ],
        }
        parts = card_images.extract_visual_parts(note_item)
        self.assertEqual([p["contentId"] for p in parts], ["img-a", "blank-2", "ink-3"])
        self.assertTrue(parts[0]["hasOcclusion"])
        self.assertEqual(parts[0]["layers"], "base")
        self.assertIn("layers=base", parts[0]["downloadPath"])
        self.assertFalse(parts[2]["hasOcclusion"])

    def test_collect_penetrates_source_note_and_builds_deterministic_names(self):
        cards = [
            {"noteid": CARD_1, "title": "引用原子卡", "role": "原子卡", "sourceNoteId": SRC_1, "origin": "《书》p.10"},
            {"noteid": CARD_2, "title": "普通卡", "role": "原子卡"},
        ]
        batch_map = {
            CARD_1: {
                "noteid": CARD_1,
                "sourceNoteId": SRC_1,
                "parts": [
                    {
                        "index": 1,
                        "kind": "image",
                        "contentId": "self:img/1",
                        "mimeType": "image/png",
                        "contentPath": f"/notes/{CARD_1}/content/self:img/1",
                    }
                ],
            },
            SRC_1: {
                "noteid": SRC_1,
                "parts": [
                    {
                        "index": 0,
                        "kind": "excerpt_image",
                        "contentId": "excerpt-0",
                        "mimeType": "image/jpeg",
                        "ocrText": "源卡摘录图",
                        "contentPath": f"/notes/{SRC_1}/content/excerpt-0",
                    }
                ],
            },
            CARD_2: {
                "noteid": CARD_2,
                "parts": [],
            },
        }
        cands = card_images.collect_card_image_candidates(cards, fetch_batch_fn=lambda _ids: batch_map)
        self.assertEqual(len(cands), 2)
        self.assertEqual(cands[0]["candidateId"], "IMG-01")
        self.assertEqual(cands[0]["originType"], "self")
        self.assertEqual(cands[0]["obsidianFilename"], "mn_11111111_self_img_1.png")
        self.assertEqual(cands[1]["candidateId"], "IMG-02")
        self.assertEqual(cands[1]["originType"], "source_card")
        self.assertEqual(cands[1]["mediaNoteId"], SRC_1)
        self.assertEqual(cands[1]["obsidianFilename"], "mn_99999999_excerpt-0.jpg")

    def test_stage_and_commit_approved_only_and_reuse_existing(self):
        candidates = [
            {
                "candidateId": "IMG-01",
                "cardNoteId": CARD_1,
                "cardTitle": "卡一",
                "cardRole": "原子卡",
                "cardOrigin": "《书》p.1",
                "originType": "self",
                "mediaNoteId": CARD_1,
                "partIndex": 0,
                "kind": "excerpt_image",
                "source": "",
                "contentId": "p0",
                "mimeType": "image/png",
                "ocrText": "图一",
                "hasOcclusion": True,
                "layers": "base",
                "downloadPath": f"/notes/{CARD_1}/content/p0",
                "obsidianFilename": "mn_11111111_p0.png",
                "referencedByCardIds": [CARD_1],
            },
            {
                "candidateId": "IMG-02",
                "cardNoteId": CARD_2,
                "cardTitle": "卡二",
                "cardRole": "原子卡",
                "cardOrigin": "《书》p.2",
                "originType": "source_card",
                "mediaNoteId": SRC_1,
                "partIndex": 1,
                "kind": "image",
                "source": "",
                "contentId": "p1",
                "mimeType": "image/png",
                "ocrText": "图二",
                "hasOcclusion": False,
                "layers": "composite",
                "downloadPath": f"/notes/{SRC_1}/content/p1",
                "obsidianFilename": "mn_99999999_p1.png",
                "referencedByCardIds": [CARD_2],
            },
        ]
        requested_paths = []

        def fake_fetch(path):
            requested_paths.append(path)
            return f"PNGDATA-{len(requested_paths)}".encode("utf-8"), "image/jpeg"

        stage_dir = self.root / "stage"
        staged = card_images.stage_candidates(candidates, stage_dir, max_edge=1024, fetch_bytes_fn=fake_fetch)
        self.assertEqual(staged["candidateCount"], 2)
        self.assertIn("layers=base", requested_paths[0])
        self.assertIn("maxEdge=1024", requested_paths[0])
        self.assertNotIn("layers=", requested_paths[1])
        self.assertTrue((stage_dir / "manifest.json").is_file())
        self.assertTrue((stage_dir / "review.md").is_file())
        # Response Content-Type image/jpeg updates extension to .jpg
        self.assertEqual(staged["candidates"][0]["obsidianFilename"], "mn_11111111_p0.jpg")

        vault = self.root / "vault"
        (vault / "01_附件" / "image").mkdir(parents=True, exist_ok=True)
        # Pre-populate IMG-02 to verify reuse
        existing_file = vault / "01_附件" / "image" / "mn_99999999_p1.jpg"
        existing_file.write_bytes(b"EXISTING")

        # Approve only IMG-01 first
        res1 = card_images.commit_approved_images(staged["manifestPath"], ["IMG-01"], vault)
        self.assertEqual(res1["committedCount"], 1)
        self.assertEqual(res1["committed"][0]["status"], "copied")
        self.assertEqual(res1["committed"][0]["embedMarkdown"], "![[mn_11111111_p0.jpg]]")
        self.assertTrue((vault / "01_附件" / "image" / "mn_11111111_p0.jpg").is_file())

        # Approve IMG-02 -> reused without overwriting
        res2 = card_images.commit_approved_images(staged["manifestPath"], ["2"], vault)
        self.assertEqual(res2["committed"][0]["status"], "reused")
        self.assertEqual(existing_file.read_bytes(), b"EXISTING")

        # Unknown ID raises SystemExit
        with self.assertRaises(SystemExit):
            card_images.commit_approved_images(staged["manifestPath"], ["IMG-99"], vault)

    def test_cli_scan_bundle_json_with_only_notes_filter(self):
        bundle_path = self.root / "bundle.json"
        bundle_path.write_text(
            json.dumps({
                "mode": "root",
                "root": {"noteid": "AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA", "title": "根"},
                "cards": [
                    {"noteid": CARD_1, "title": "旧卡"},
                    {"noteid": CARD_2, "title": "新增卡", "sourceNoteId": SRC_1},
                ],
            }),
            encoding="utf-8",
        )
        batch_map = {
            CARD_1: {"noteid": CARD_1, "parts": [{"index": 0, "kind": "image", "contentId": "old", "mimeType": "image/png"}]},
            CARD_2: {"noteid": CARD_2, "sourceNoteId": SRC_1, "parts": []},
            SRC_1: {"noteid": SRC_1, "parts": [{"index": 0, "kind": "excerpt_image", "contentId": "new", "mimeType": "image/png"}]},
        }
        out_json = self.root / "scan-out.json"
        with mock.patch.object(card_images, "load_bridge_config", return_value=("http://127.0.0.1:42340/bridge/v1", "tok")), \
             mock.patch.object(card_images, "fetch_notes_batch", return_value=batch_map):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = card_images.main([
                    "scan",
                    "--bundle-json", str(bundle_path),
                    "--only-notes", CARD_2,
                    "--json-out", str(out_json),
                ])
        self.assertEqual(rc, 0)
        result = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(result["candidateCount"], 1)
        self.assertEqual(result["candidates"][0]["cardNoteId"], CARD_2)
        self.assertEqual(result["candidates"][0]["originType"], "source_card")

    def test_stage_candidates_dedups_identical_content_by_sha256(self):
        card_3 = "33333333-3333-3333-3333-333333333333"
        candidates = [
            {
                "candidateId": "IMG-01",
                "cardNoteId": CARD_1,
                "cardTitle": "卡一",
                "cardRole": "原子卡",
                "cardOrigin": "《书》p.1",
                "originType": "source_card",
                "mediaNoteId": SRC_1,
                "partIndex": 0,
                "kind": "excerpt_image",
                "source": "",
                "contentId": "p0",
                "mimeType": "image/png",
                "ocrText": "",
                "hasOcclusion": False,
                "layers": "base",
                "downloadPath": f"/notes/{SRC_1}/content/p0",
                "obsidianFilename": "mn_99999999_p0.png",
                "referencedByCardIds": [CARD_1],
            },
            {
                "candidateId": "IMG-02",
                "cardNoteId": CARD_2,
                "cardTitle": "卡二（同图重复）",
                "cardRole": "原子卡",
                "cardOrigin": "《书》p.1",
                "originType": "source_card",
                "mediaNoteId": "88888888-8888-8888-8888-888888888888",
                "partIndex": 0,
                "kind": "excerpt_image",
                "source": "",
                "contentId": "p0",
                "mimeType": "image/png",
                "ocrText": "",
                "hasOcclusion": False,
                "layers": "base",
                "downloadPath": "/notes/88888888-8888-8888-8888-888888888888/content/p0",
                "obsidianFilename": "mn_88888888_p0.png",
                "referencedByCardIds": [CARD_2],
            },
            {
                "candidateId": "IMG-03",
                "cardNoteId": card_3,
                "cardTitle": "卡三（不同图）",
                "cardRole": "原子卡",
                "cardOrigin": "《书》p.2",
                "originType": "self",
                "mediaNoteId": card_3,
                "partIndex": 0,
                "kind": "image",
                "source": "",
                "contentId": "p1",
                "mimeType": "image/png",
                "ocrText": "",
                "hasOcclusion": False,
                "layers": "composite",
                "downloadPath": f"/notes/{card_3}/content/p1",
                "obsidianFilename": "mn_33333333_p1.png",
                "referencedByCardIds": [card_3],
            },
        ]

        def fake_fetch(path):
            if card_3 in path:
                return b"OTHER-FIG", "image/png"
            return b"SAME-FIG", "image/png"

        stage_dir = self.root / "dedup_stage"
        staged = card_images.stage_candidates(candidates, stage_dir, fetch_bytes_fn=fake_fetch)
        self.assertEqual(staged["candidateCount"], 2)
        self.assertEqual([c["candidateId"] for c in staged["candidates"]], ["IMG-01", "IMG-02"])
        self.assertEqual(staged["candidates"][0]["duplicateSourceCards"], [CARD_2])
        self.assertEqual(staged["candidates"][0]["referencedByCardIds"], [CARD_1, CARD_2])
        self.assertEqual(staged["candidates"][1]["cardNoteId"], card_3)
        pngs = list(stage_dir.glob("*.png"))
        self.assertEqual(len(pngs), 2)


if __name__ == "__main__":
    unittest.main()
