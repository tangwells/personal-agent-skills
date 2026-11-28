#!/usr/bin/env python3
"""Unit tests for mn_snapshot_query.py offline snapshot lookup & evidence bundle extractor."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mn_snapshot_query as query  # noqa: E402


ROOT_A = "11111111-1111-1111-1111-111111111111"
CARD_A1 = "A1111111-1111-1111-1111-111111111112"
CARD_A2 = "A2222222-1111-1111-1111-111111111113"
ROOT_B = "22222222-2222-2222-2222-222222222221"
CARD_B1 = "22222222-2222-2222-2222-222222222222"
ROOT_C = "22222222-3333-3333-3333-333333333331"
ROOT_INBOX = "99999999-9999-9999-9999-999999999991"
CARD_INBOX = "99999999-9999-9999-9999-999999999992"


def make_snapshot_moc():
    return {
        "studySet": "知识树",
        "topicid": "TOPIC-1",
        "generatedAt": "2026-11-23T12:00:00",
        "nodes": [
            {
                "noteid": ROOT_A,
                "parent": None,
                "depth": 0,
                "title": "过拟合；Overfitting",
                "role": "课题卡",
                "colorIndex": 9,
                "hashtags": ["#计算机科学技术/人工智能/人工智能理论"],
                "topicContracts": ["**主题契约**：解释过拟合的成因、诊断与缓解"],
                "bodyPreview": "",
                "bodyText": "",
                "parts": [{"index": 1, "kind": "comment", "text": "**主题契约**：解释过拟合"}],
                "origin": "",
            },
            {
                "noteid": CARD_A1,
                "parent": ROOT_A,
                "depth": 1,
                "title": "过拟合定义",
                "role": "原子卡",
                "colorIndex": 1,
                "isReference": True,
                "reference": "《机器学习实战》",
                "section": "第 1 章",
                "topic": "过拟合",
                "sourceAnchor": {"bookmd5": "ABC123", "page": 49},
                "origin": "《机器学习实战》 · 第 1 章 · p.49",
                "bodyPreview": "模型相对于训练数据过于复杂",
                "bodyText": "模型相对于训练数据过于复杂",
                "parts": [
                    {"index": 0, "kind": "text", "text": "模型相对于训练数据过于复杂"},
                    {"index": 1, "kind": "comment", "text": "- *Reference*：《机器学习实战》"},
                ],
                "hashtags": [],
            },
            {
                "noteid": CARD_A2,
                "parent": CARD_A1,
                "depth": 2,
                "title": "早停边界",
                "role": "原子卡",
                "colorIndex": 1,
                "isReference": True,
                "reference": "《深度学习》",
                "section": "第 7 章",
                "topic": "正则化",
                "sourceAnchor": {"bookmd5": "DEF456", "page": 210},
                "origin": "《深度学习》 · 第 7 章 · p.210",
                "bodyPreview": "验证误差回升时停止训练",
                "bodyText": "验证误差回升时停止训练",
                "parts": [{"index": 0, "kind": "text", "text": "验证误差回升时停止训练"}],
                "hashtags": [],
            },
            {
                "noteid": ROOT_B,
                "parent": None,
                "depth": 0,
                "title": "正则化",
                "role": "概念卡",
                "colorIndex": 4,
                "hashtags": ["#计算机科学技术/人工智能/人工智能理论"],
                "topicContracts": [],
                "bodyPreview": "",
                "bodyText": "",
                "parts": [],
                "origin": "",
            },
            {
                "noteid": CARD_B1,
                "parent": ROOT_B,
                "depth": 1,
                "title": "L2惩罚项",
                "role": "原子卡",
                "colorIndex": 1,
                "origin": "《机器学习实战》 · p.52",
                "bodyPreview": "通过权重衰减限制复杂度",
                "bodyText": "通过权重衰减限制复杂度",
                "parts": [{"index": 0, "kind": "text", "text": "通过权重衰减限制复杂度"}],
                "hashtags": [],
            },
            {
                "noteid": ROOT_C,
                "parent": None,
                "depth": 0,
                "title": "正则化参数调优",
                "role": "课题卡",
                "colorIndex": 9,
                "hashtags": [],
                "topicContracts": [],
                "bodyPreview": "",
                "bodyText": "",
                "parts": [],
                "origin": "",
            },
            {
                "noteid": ROOT_INBOX,
                "parent": None,
                "depth": 0,
                "title": "inbox",
                "role": "未分类",
                "colorIndex": 12,
                "bodyPreview": "",
                "bodyText": "",
                "parts": [],
                "origin": "",
            },
            {
                "noteid": CARD_INBOX,
                "parent": ROOT_INBOX,
                "depth": 1,
                "title": "未整理过拟合草稿",
                "role": "原子卡",
                "colorIndex": 1,
                "bodyPreview": "草稿不应出现在默认搜索中",
                "bodyText": "草稿不应出现在默认搜索中",
                "parts": [{"index": 0, "kind": "text", "text": "草稿不应出现在默认搜索中"}],
                "origin": "",
            },
        ],
    }


def make_snapshot_rel():
    return {
        "studySet": "知识树",
        "topicid": "TOPIC-1",
        "relations": [
            {
                "edgeId": "e-support",
                "owner_noteid": CARD_A2,
                "source": {"noteid": CARD_A2, "title": "早停边界", "preview": ""},
                "target": {"noteid": CARD_A1, "title": "过拟合定义", "preview": ""},
                "relation": "支持",
                "arrow": "→",
                "display": "过拟合定义",
                "qualifier": "依据：验证集监控防止继续拟合噪声",
            },
            {
                "edgeId": "e-conflict",
                "owner_noteid": CARD_B1,
                "source": {"noteid": CARD_B1, "title": "L2惩罚项", "preview": ""},
                "target": {"noteid": CARD_A1, "title": "过拟合定义", "preview": ""},
                "relation": "冲突/反驳",
                "arrow": "→",
                "display": "过拟合定义",
                "qualifier": "依据：双下降现象边界",
            },
        ],
    }


class TestMnSnapshotQuery(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.vault = self.root / "vault"
        self.snap_dir = self.vault / ".mn-snapshot"
        self.snap_dir.mkdir(parents=True)
        (self.snap_dir / "moc-index.json").write_text(
            json.dumps(make_snapshot_moc(), ensure_ascii=False), encoding="utf-8"
        )
        (self.snap_dir / "relations.json").write_text(
            json.dumps(make_snapshot_rel(), ensure_ascii=False), encoding="utf-8"
        )
        (self.snap_dir / "snapshot-meta.json").write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "studySet": "知识树",
                    "exportedAt": "2026-11-23T12:00:00+08:00",
                    "nodeCount": 8,
                    "topRootCount": 3,
                    "relationCount": 2,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_list_roots_excludes_inbox(self):
        out_json = self.root / "roots.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = query.main(["--vault", str(self.vault), "--list-roots", "--json-out", str(out_json)])
        self.assertEqual(rc, 0)
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["totalRoots"], 3)
        root_ids = {r["noteid"] for r in data["roots"]}
        self.assertEqual(root_ids, {ROOT_A, ROOT_B, ROOT_C})
        self.assertNotIn(ROOT_INBOX, root_ids)

    def test_root_selection_by_uuid_prefix_token_and_ambiguous(self):
        # By alias token ("Overfitting")
        out_json = self.root / "root-a.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = query.main(
                ["--vault", str(self.vault), "--root", "Overfitting", "--json-out", str(out_json)]
            )
        self.assertEqual(rc, 0)
        bundle = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(bundle["root"]["noteid"], ROOT_A)
        self.assertEqual([c["noteid"] for c in bundle["cards"]], [CARD_A1, CARD_A2])
        self.assertEqual(bundle["cards"][0]["reference"], "《机器学习实战》")
        self.assertEqual(bundle["cards"][0]["section"], "第 1 章")
        self.assertEqual(len(bundle["cards"][0]["parts"]), 2)
        # Conflicts sorted first
        self.assertEqual(bundle["relations"][0]["edgeId"], "e-conflict")
        self.assertEqual(bundle["relations"][0]["direction"], "inbound")
        self.assertEqual(bundle["relations"][1]["edgeId"], "e-support")
        self.assertEqual(bundle["relations"][1]["direction"], "internal")

        # By 8-char prefix
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc_prefix = query.main(["--vault", str(self.vault), "--root", "11111111"])
        self.assertEqual(rc_prefix, 0)
        self.assertIn("过拟合；Overfitting", buf.getvalue())

        # Ambiguous prefix hitting both ROOT_B and ROOT_C (22222222)
        err = io.StringIO()
        with redirect_stderr(err):
            rc_amb = query.main(["--vault", str(self.vault), "--root", "22222222"])
        self.assertEqual(rc_amb, 1)
        self.assertIn(ROOT_B, err.getvalue())
        self.assertIn(ROOT_C, err.getvalue())

        # Exact title disambiguates ROOT_B from ROOT_C
        out_b = self.root / "root-b.json"
        with redirect_stdout(io.StringIO()):
            rc_b = query.main(["--vault", str(self.vault), "--root", "正则化", "--json-out", str(out_b)])
        self.assertEqual(rc_b, 0)
        self.assertEqual(json.loads(out_b.read_text(encoding="utf-8"))["root"]["noteid"], ROOT_B)

    def test_note_lookup_full_and_prefix(self):
        # Unique 8-char prefix lookup
        out_json = self.root / "note.json"
        with redirect_stdout(io.StringIO()):
            rc = query.main(
                ["--vault", str(self.vault), "--note", CARD_A1[:8], "--json-out", str(out_json)]
            )
        self.assertEqual(rc, 0)
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["note"]["noteid"], CARD_A1)
        self.assertEqual([p["noteid"] for p in data["pathNodes"]], [ROOT_A, CARD_A1])
        self.assertEqual(data["parentNode"]["noteid"], ROOT_A)
        self.assertEqual([c["noteid"] for c in data["children"]], [CARD_A2])
        self.assertEqual(len(data["inboundRelations"]), 2)
        self.assertEqual(data["inboundRelations"][0]["edgeId"], "e-conflict")

        # Full 36-char UUID lookup (even when prefix 22222222 is shared with ROOT_B/ROOT_C)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc_full = query.main(["--vault", str(self.vault), "--note", CARD_B1])
        self.assertEqual(rc_full, 0)
        self.assertIn("L2惩罚项", buf.getvalue())

        # Ambiguous prefix returns exit code 1 with candidates
        err = io.StringIO()
        with redirect_stderr(err):
            rc_amb = query.main(["--vault", str(self.vault), "--note", "22222222"])
        self.assertEqual(rc_amb, 1)
        self.assertIn(CARD_B1, err.getvalue())

    def test_search_excludes_inbox_by_default(self):
        out_json = self.root / "search.json"
        with redirect_stdout(io.StringIO()):
            rc = query.main(
                ["--vault", str(self.vault), "--search", "过拟合", "--json-out", str(out_json)]
            )
        self.assertEqual(rc, 0)
        data = json.loads(out_json.read_text(encoding="utf-8"))
        hit_ids = {r["noteid"] for r in data["results"]}
        self.assertIn(ROOT_A, hit_ids)
        self.assertIn(CARD_A1, hit_ids)
        self.assertNotIn(CARD_INBOX, hit_ids)


if __name__ == "__main__":
    unittest.main()
