#!/usr/bin/env python3
"""Unit tests for mn_moc_index.py provenance parsing and mn_export_snapshot.py."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import apply_zettelkasten_plan as applier  # noqa: E402
import mn_export_snapshot as exporter  # noqa: E402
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


class TestMnExportSnapshot(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.vault = self.root / "ObsidianVault"
        (self.vault / ".obsidian").mkdir(parents=True)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_export_snapshot_writes_atomic_bundle_without_md(self):
        sample_moc = {
            "studySet": "知识树",
            "topicid": "TOPIC-TREE-1",
            "nodes": [
                {"noteid": "ROOT-1", "parent": None, "title": "过拟合"},
                {"noteid": "CARD-1", "parent": "ROOT-1", "title": "定义"},
                {"noteid": "ROOT-INBOX", "parent": None, "title": "inbox"},
                {"noteid": "CARD-INBOX", "parent": "ROOT-INBOX", "title": "待审"},
            ],
        }
        sample_rel = {
            "studySet": "知识树",
            "topicid": "TOPIC-TREE-1",
            "relations": [{"edgeId": "e1", "relation": "因果"}],
        }

        def fake_runner(script_name, study_set, stage_dir):
            self.assertEqual(study_set, "知识树")
            stage = Path(stage_dir)
            if script_name == "mn_moc_index.py":
                (stage / "moc-index.json").write_text(
                    json.dumps(sample_moc, ensure_ascii=False), encoding="utf-8"
                )
                (stage / "moc-index.md").write_text("# should not be copied\n", encoding="utf-8")
            elif script_name == "mn_relation_index.py":
                (stage / "relations.json").write_text(
                    json.dumps(sample_rel, ensure_ascii=False), encoding="utf-8"
                )
                (stage / "relations.md").write_text("# should not be copied\n", encoding="utf-8")
            else:
                raise AssertionError(f"Unexpected script {script_name}")

        snap_dir = self.vault / ".mn-snapshot"
        meta, total_bytes = exporter.export_snapshot("知识树", snap_dir, runner=fake_runner)

        self.assertGreater(total_bytes, 0)
        self.assertEqual(meta["schemaVersion"], 1)
        self.assertEqual(meta["studySet"], "知识树")
        self.assertEqual(meta["topicid"], "TOPIC-TREE-1")
        self.assertEqual(meta["nodeCount"], 4)
        self.assertEqual(meta["topRootCount"], 1)
        self.assertEqual(meta["relationCount"], 1)
        self.assertEqual(meta["files"], ["moc-index.json", "relations.json"])

        files_in_snap = sorted(p.name for p in snap_dir.iterdir())
        self.assertEqual(files_in_snap, ["moc-index.json", "relations.json", "snapshot-meta.json"])
        self.assertFalse(any(snap_dir.glob("*.md")))

        written_meta = json.loads((snap_dir / "snapshot-meta.json").read_text(encoding="utf-8"))
        self.assertEqual(written_meta["topRootCount"], 1)
        self.assertEqual(json.loads((snap_dir / "moc-index.json").read_text(encoding="utf-8")), sample_moc)
        self.assertEqual(json.loads((snap_dir / "relations.json").read_text(encoding="utf-8")), sample_rel)

    def test_dry_run_and_windows_vault_resolution(self):
        appdata = self.root / "AppDataRoaming"
        obs_dir = appdata / "obsidian"
        obs_dir.mkdir(parents=True)
        (obs_dir / "obsidian.json").write_text(
            json.dumps({"vaults": {"v1": {"path": str(self.vault)}}}),
            encoding="utf-8",
        )

        other_cwd = self.root / "elsewhere"
        other_cwd.mkdir()
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"APPDATA": str(appdata)}), \
             mock.patch("pathlib.Path.cwd", return_value=other_cwd), \
             redirect_stdout(buf):
            rc = exporter.main(["--dry-run"])

        self.assertEqual(rc, 0)
        expected_snap = self.vault.resolve() / ".mn-snapshot"
        self.assertIn(str(expected_snap), buf.getvalue())
        self.assertFalse(expected_snap.exists())


class TestApplySnapshotHook(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.vault = Path(self.tmpdir.name) / "vault"
        self.vault.mkdir()

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_triggers_snapshot_on_verified_confirm(self):
        fake_mod = mock.MagicMock()
        fake_mod.resolve_vault.return_value = self.vault
        fake_mod.export_snapshot.return_value = (
            {
                "exportedAt": "2026-11-23T19:00:00+08:00",
                "nodeCount": 120,
                "topRootCount": 25,
                "relationCount": 40,
            },
            20480,
        )

        res = applier.maybe_refresh_snapshot(
            "知识树",
            verified=True,
            dry_run=False,
            confirm=True,
            exporter_mod=fake_mod,
        )
        fake_mod.resolve_vault.assert_called_once_with(None)
        fake_mod.export_snapshot.assert_called_once_with("知识树", self.vault / ".mn-snapshot")
        self.assertTrue(res["attempted"])
        self.assertTrue(res["ok"])
        self.assertEqual(res["exportedAt"], "2026-11-23T19:00:00+08:00")
        self.assertEqual(res["nodeCount"], 120)
        self.assertEqual(res["topRootCount"], 25)
        self.assertEqual(res["relationCount"], 40)
        self.assertEqual(res["sizeKB"], 20.0)

    def test_skips_cleanly_on_guard_conditions(self):
        fake_mod = mock.MagicMock()
        cases = [
            {"study_set": "知识树", "verified": True, "dry_run": True, "confirm": True},
            {"study_set": "知识树", "verified": True, "dry_run": False, "confirm": False},
            {"study_set": "知识树", "verified": True, "dry_run": False, "confirm": True, "skip_snapshot": True},
            {"study_set": "知识树", "verified": False, "dry_run": False, "confirm": True},
            {"study_set": "2024", "verified": True, "dry_run": False, "confirm": True},
        ]
        for kwargs in cases:
            res = applier.maybe_refresh_snapshot(exporter_mod=fake_mod, **kwargs)
            self.assertFalse(res["attempted"])
            self.assertTrue(res["skipped"])
        fake_mod.resolve_vault.assert_not_called()
        fake_mod.export_snapshot.assert_not_called()

    def test_skips_without_raising_when_vault_missing(self):
        fake_mod = mock.MagicMock()
        fake_mod.resolve_vault.side_effect = SystemExit("找不到 Obsidian vault")
        res = applier.maybe_refresh_snapshot(
            "知识树",
            verified=True,
            dry_run=False,
            confirm=True,
            exporter_mod=fake_mod,
        )
        self.assertFalse(res["attempted"])
        self.assertTrue(res["skipped"])
        self.assertIn("找不到 Obsidian vault", res["reason"])

    def test_reports_error_without_raising_when_export_fails(self):
        fake_mod = mock.MagicMock()
        fake_mod.resolve_vault.return_value = self.vault
        fake_mod.export_snapshot.side_effect = SystemExit("Bridge 连接超时")
        res = applier.maybe_refresh_snapshot(
            "知识树",
            verified=True,
            dry_run=False,
            confirm=True,
            exporter_mod=fake_mod,
        )
        self.assertTrue(res["attempted"])
        self.assertFalse(res["ok"])
        self.assertIn("Bridge 连接超时", res["error"])


if __name__ == "__main__":
    unittest.main()
