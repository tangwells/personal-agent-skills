"""Offline unit tests for mn-anki-reconcile and MarginNote3New incremental sync."""

import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

import reconcile
import sync_missing


def make_template_apkg(path, model_id=20181791030036, model_mod=1794144157, deck_id=1794144157231, deck_name="2026"):
    models = {
        str(model_id): {
            "id": model_id,
            "name": "MarginNote3New",
            "type": 0,
            "mod": model_mod,
            "usn": 10,
            "flds": [{"name": name, "ord": idx} for idx, name in enumerate(sync_missing.EXPECTED_FIELDS)],
            "tmpls": [{"name": "Forward", "qfmt": "{{Front}}", "afmt": "{{Back}}"}],
            "css": ".card{}",
        },
        "999": {
            "id": 999,
            "name": "Basic",
            "type": 0,
            "mod": 100,
            "flds": [{"name": "Front", "ord": 0}, {"name": "Back", "ord": 1}],
            "tmpls": [{"name": "Card 1", "qfmt": "{{Front}}", "afmt": "{{Back}}"}],
            "css": "",
        },
    }
    decks = {
        "1": {"id": 1, "name": "Default", "mod": 0, "usn": 0},
        str(deck_id): {"id": deck_id, "name": deck_name, "mod": model_mod, "usn": 10},
    }
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "collection.anki21"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE col (id integer primary key, crt integer, mod integer, scm integer, ver integer, dty integer, usn integer, ls integer, conf text, models text, decks text, dconf text, tags text)")
        con.execute("CREATE TABLE notes (id integer primary key, guid text, mid integer, mod integer, usn integer, tags text, flds text, sfld text, csum integer, flags integer, data text)")
        con.execute("CREATE TABLE cards (id integer primary key, nid integer, did integer, ord integer, mod integer, usn integer, type integer, queue integer, due integer, ivl integer, factor integer, reps integer, lapses integer, left integer, odue integer, odid integer, flags integer, data text)")
        con.execute("CREATE TABLE revlog (id integer primary key)")
        con.execute("CREATE TABLE graves (usn integer)")
        con.execute(
            "INSERT INTO col VALUES (1, 1, 1, 1, 11, 0, 0, 0, '{}', ?, ?, '{}', '{}')",
            (json.dumps(models), json.dumps(decks)),
        )
        con.execute("INSERT INTO notes VALUES (1, 'OLD', 999, 1, 0, '', 'a\x1fb', 'a', 1, 0, '')")
        con.execute("INSERT INTO cards VALUES (2, 1, 1, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, '')")
        con.commit()
        con.close()
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("meta", b"\x08\x02")
            zf.write(db, "collection.anki21")
            zf.writestr("media", "{}")


class FakeMN:
    def __init__(self, notes, docs):
        self.notes = {k.upper(): v for k, v in notes.items()}
        self.docs = docs

    def get(self, path):
        if path.endswith("/documents"):
            tid = path.split("/")[2]
            return {"items": self.docs.get(tid, [])}
        raise AssertionError(path)

    def post(self, path, payload):
        if path == "/notes/batch-get":
            return {"items": [self.notes[nid.upper()] for nid in payload["noteIds"] if nid.upper() in self.notes]}
        raise AssertionError(path)


class FakeAnki:
    def __init__(self, template_hash="h1"):
        self.template_hash = template_hash

    def call(self, action, **params):
        if action == "modelNamesAndIds":
            return {"MarginNote3New": 20181791030036}
        if action == "modelFieldNames":
            return list(sync_missing.EXPECTED_FIELDS)
        if action == "modelTemplates":
            return {"Forward": {"Front": self.template_hash, "Back": "b"}}
        if action == "modelStyling":
            return {"css": ".card{}"}
        raise AssertionError(action)


class ReconcileSyncTest(unittest.TestCase):
    def sample_notes(self):
        return {
            "C1": {"noteid": "C1", "found": True, "texts": [{"excerpt": True, "text": "使用 **head()** 查看前 5 行"}]},
            "S1": {
                "noteid": "S1", "found": True, "topicid": "T1",
                "sourceAnchor": {"bookmd5": "B1", "page": 70},
                "hashtags": ["#ml"],
                "texts": [
                    {"excerpt": True, "text": "使用 **head()** 查看前 5 行"},
                    {"excerpt": False, "text": "- *Reference*：Book1\n- *Section*：Ch2\n- *Topic*：Data"},
                ],
            },
            "C2": {"noteid": "C2", "found": True, "texts": [{"excerpt": False, "text": "info() 返回什么？"}]},
            "S2": {
                "noteid": "S2", "found": True, "topicid": "T1",
                "sourceAnchor": {"bookmd5": "B1", "page": 70},
                "texts": [
                    {"excerpt": True, "text": "info() 返回**总行数**与**非空值**。"},
                    {"excerpt": False, "text": "---\n- *Reference*：Book1"},
                ],
            },
            "C3": {"noteid": "C3", "found": True, "texts": [{"excerpt": False, "text": "Q: 哪个正确？（**B**）\n\nA. 错\nB. 对\nC. 错\nD. 错"}]},
            "S3": {
                "noteid": "S3", "found": True, "topicid": "T1",
                "sourceAnchor": {"bookmd5": "B1", "page": 53},
                "texts": [
                    {"excerpt": True, "text": "公式 $$x^2$$ 成立且**结论正确**。"},
                    {"excerpt": False, "text": "- *Reference*：Book1"},
                ],
            },
            "C4": {"noteid": "C4", "found": True, "texts": [{"excerpt": True, "text": "Q: 旧版单正文？（**A**）\n\nA. 对\nB. 错\n\n解析：这是背面解析"}]},
            "S4": {
                "noteid": "S4", "found": True, "topicid": "T1",
                "sourceAnchor": {"bookmd5": "B1", "page": 40},
                "texts": [
                    {"excerpt": True, "text": "Q: 旧版单正文？（**A**）\n\nA. 对\nB. 错\n\n解析：这是背面解析"},
                    {"excerpt": False, "text": "- *Reference*：Book1"},
                ],
            },
            "C5": {"noteid": "C5", "found": True, "hasBlank": True, "parts": [{"kind": "image"}], "texts": [{"excerpt": False, "text": "图卡"}]},
            "S5": {"noteid": "S5", "found": True, "topicid": "T1", "texts": [{"excerpt": True, "text": "图片内容"}]},
        }

    def test_render_four_types_and_single_body_choice_strip(self):
        notes = self.sample_notes()
        docs = {"B1": "TestBook"}
        ct1, f1, _, _ = sync_missing.render_fields(notes["C1"], notes["S1"], docs)
        self.assertEqual("cloze", ct1)
        self.assertIn("<strong>{{c1::head()}}</strong>", f1[1])
        self.assertIn("marginnote4app://note/S1", f1[4])
        self.assertIn("&lt;TestBook&gt; - 70", f1[4])

        ct2, f2, _, _ = sync_missing.render_fields(notes["C2"], notes["S2"], docs)
        self.assertEqual("qa", ct2)
        self.assertEqual("", f2[1])
        self.assertIn("info() 返回什么？", f2[0])
        self.assertIn("<strong>{{c1::总行数}}</strong>", f2[3])

        ct3, f3, has_math, _ = sync_missing.render_fields(notes["C3"], notes["S3"], docs)
        self.assertEqual("choice", ct3)
        self.assertTrue(has_math)
        self.assertIn("（<strong>{{c1::B}}</strong>）", f3[1])
        self.assertIn("<strong>{{c1::结论正确}}</strong>", f3[3])

        ct4, f4, _, _ = sync_missing.render_fields(notes["C4"], notes["S4"], docs)
        self.assertEqual("choice", ct4)
        self.assertNotIn("解析", f4[1])
        self.assertIn("解析：这是背面解析", f4[3])

    def test_cloze_footnote_stripped_on_front_preserved_on_back(self):
        docs = {"B1": "TestBook"}
        body_with_fn = (
            "混流线要求单一型号严格满足节拍时应采用 **$\\lambda = \\text{each}$**[^1]。\n\n"
            "[^1]: 该参数位于节拍线属性 $\\beta_1$，默认值为 $\\lambda = o$。"
        )
        c_note = {"noteid": "C_FN", "found": True, "texts": [{"excerpt": True, "text": body_with_fn}]}
        s_note = {
            "noteid": "S_FN",
            "found": True,
            "topicid": "T1",
            "sourceAnchor": {"bookmd5": "B1", "page": 16},
            "texts": [
                {"excerpt": True, "text": body_with_fn},
                {"excerpt": False, "text": "- *Reference*：Book1"},
            ],
        }
        ct, fields, _, _ = sync_missing.render_fields(c_note, s_note, docs)
        self.assertEqual("cloze", ct)
        self.assertIn("<strong>{{c1::$\\lambda = \\text{each}$}}</strong>", fields[1])
        self.assertNotIn("[^1]", fields[1])
        self.assertNotIn("默认值为", fields[1])
        self.assertIn("[^1]: 该参数位于节拍线属性", fields[3])

        # Fallback: if the only bold cloze lives inside a footnote, keep original text intact
        edge = "说明见脚注[^1]。\n\n[^1]: 核心参数为 **each**。"
        self.assertEqual(edge, sync_missing.strip_cloze_footnotes(edge))

    def test_excerpt_image_filters_ocr_and_routes_by_type(self):
        docs = {"B1": "TestBook"}
        src = {
            "noteid": "S_IMG",
            "found": True,
            "topicid": "T1",
            "sourceAnchor": {"bookmd5": "B1", "page": 2},
            "parts": [
                {"index": 0, "kind": "text", "excerpt": True, "text": "主命题 **核心概念**。"},
                {"index": 1, "kind": "excerpt_image", "contentId": "sub-1-excerpt", "contentPath": "/notes/S_IMG/content/sub-1-excerpt", "mimeType": "image/png"},
                {"index": 2, "kind": "text", "excerpt": False, "text": "- *Reference*：Paper"},
            ],
            "texts": [
                {"index": 0, "excerpt": True, "text": "主命题 **核心概念**。"},
                {"index": 1, "excerpt": True, "text": "OCR NOISY TEXT SHOULD BE STRIPPED"},
                {"index": 2, "excerpt": False, "text": "- *Reference*：Paper"},
            ],
        }
        c_cloze = {"noteid": "C_CLOZE", "found": True, "texts": [{"excerpt": True, "text": "主命题 **核心概念**。"}]}
        ct, f_cloze, _, refs = sync_missing.render_fields(c_cloze, src, docs)
        self.assertEqual("cloze", ct)
        self.assertEqual(1, len(refs))
        self.assertEqual("mn_S_IMG_sub-1-excerpt.png", refs[0]["filename"])
        self.assertNotIn("OCR NOISY TEXT", f_cloze[1])
        self.assertNotIn("OCR NOISY TEXT", f_cloze[3])
        self.assertIn('<img src="mn_S_IMG_sub-1-excerpt.png"/>', f_cloze[1])
        self.assertIn('<img src="mn_S_IMG_sub-1-excerpt.png"/>', f_cloze[3])

        c_qa = {"noteid": "C_QA", "found": True, "texts": [{"excerpt": False, "text": "什么是核心概念？"}]}
        ct_qa, f_qa, _, _ = sync_missing.render_fields(c_qa, src, docs)
        self.assertEqual("qa", ct_qa)
        self.assertNotIn("<img", f_qa[0])
        self.assertEqual("", f_qa[1])
        self.assertIn('<img src="mn_S_IMG_sub-1-excerpt.png"/>', f_qa[3])

        c_choice = {"noteid": "C_CH", "found": True, "texts": [{"excerpt": False, "text": "选哪个（**A**）？\nA. 1\nB. 2"}]}
        ct_ch, f_ch, _, _ = sync_missing.render_fields(c_choice, src, docs)
        self.assertEqual("choice", ct_ch)
        self.assertNotIn("<img", f_ch[1])
        self.assertIn('<img src="mn_S_IMG_sub-1-excerpt.png"/>', f_ch[3])

    def test_fail_closed_media_and_pilot_selection(self):
        notes = self.sample_notes()
        mn = FakeMN(notes, {"T1": [{"bookmd5": "B1", "title": "TestBook"}]})
        plan = {
            "mapping": {"2026": "2026"},
            "scopes": {
                "2026": {
                    "ankiTitle": "2026",
                    "missing": [
                        {"cardNoteId": "c1", "sourceNoteId": "s1"},
                        {"cardNoteId": "c2", "sourceNoteId": "s2"},
                        {"cardNoteId": "c3", "sourceNoteId": "s3"},
                        {"cardNoteId": "c4", "sourceNoteId": "s4"},
                        {"cardNoteId": "c5", "sourceNoteId": "s5"},
                    ],
                }
            },
        }
        full = sync_missing.prepare_deck_sync(mn, plan, "2026", pilot=False)
        self.assertEqual(4, len(full["ready"]))
        self.assertEqual(1, len(full["skippedUnsupported"]))
        self.assertEqual("C5", full["skippedUnsupported"][0]["cardNoteId"])
        self.assertEqual(["C3"], full["mathNotice"])

        pilot = sync_missing.prepare_deck_sync(mn, plan, "2026", pilot=True)
        self.assertEqual(["C1", "C2", "C3"], [x["cardNoteId"] for x in pilot["ready"]])

    def test_build_apkg_preserves_model_id_lowers_mod_and_sets_guid(self):
        with tempfile.TemporaryDirectory() as td:
            tpl = Path(td) / "tpl.apkg"
            out = Path(td) / "out.apkg"
            make_template_apkg(tpl, model_mod=1794144157)
            notes = self.sample_notes()
            mn = FakeMN(notes, {"T1": [{"bookmd5": "B1", "title": "TestBook"}]})
            plan = {
                "mapping": {"2026": "2026"},
                "scopes": {"2026": {"ankiTitle": "2026", "missing": [{"cardNoteId": "c1", "sourceNoteId": "s1"}]}},
            }
            dp = sync_missing.prepare_deck_sync(mn, plan, "2026")
            info = sync_missing.build_apkg(str(tpl), "2026", dp["ready"], str(out), expected_model_id=20181791030036)
            self.assertEqual(1794144156, info["modelMod"])

            with zipfile.ZipFile(out) as zf:
                zf.extract("collection.anki21", td)
            con = sqlite3.connect(Path(td) / "collection.anki21")
            models = json.loads(con.execute("SELECT models FROM col").fetchone()[0])
            self.assertEqual(["20181791030036"], list(models.keys()))
            self.assertEqual(1794144156, models["20181791030036"]["mod"])
            rows = con.execute("SELECT guid, mid, tags FROM notes").fetchall()
            self.assertEqual([("C1", 20181791030036, " ml ")], rows)
            con.close()

    def test_unknown_part_kind_fails_closed(self):
        notes = self.sample_notes()
        notes["C_UNK"] = {"noteid": "C_UNK", "found": True, "texts": [{"excerpt": True, "text": "未知类型"}]}
        notes["S_UNK"] = {
            "noteid": "S_UNK", "found": True, "topicid": "T1",
            "parts": [{"kind": "formula_image", "index": 0}],
            "texts": [{"excerpt": True, "text": "未知类型"}],
        }
        mn = FakeMN(notes, {"T1": [{"bookmd5": "B1", "title": "TestBook"}]})
        plan = {
            "mapping": {"2026": "2026"},
            "scopes": {"2026": {"ankiTitle": "2026", "missing": [{"cardNoteId": "c_unk", "sourceNoteId": "s_unk"}]}},
        }
        dp = sync_missing.prepare_deck_sync(mn, plan, "2026")
        self.assertEqual(0, len(dp["ready"]))
        self.assertEqual(1, len(dp["skippedUnsupported"]))
        self.assertEqual(["source:part:formula_image"], dp["skippedUnsupported"][0]["reasons"])

    def test_build_apkg_packs_media_files(self):
        with tempfile.TemporaryDirectory() as td:
            tpl = Path(td) / "tpl.apkg"
            out = Path(td) / "out-media.apkg"
            make_template_apkg(tpl, model_mod=1794144157)
            notes = self.sample_notes()
            mn = FakeMN(notes, {"T1": [{"bookmd5": "B1", "title": "TestBook"}]})
            plan = {
                "mapping": {"2026": "2026"},
                "scopes": {"2026": {"ankiTitle": "2026", "missing": [{"cardNoteId": "c1", "sourceNoteId": "s1"}]}},
            }
            dp = sync_missing.prepare_deck_sync(mn, plan, "2026")
            png_bytes = b"\x89PNG\r\n\x1a\nfake"
            sync_missing.build_apkg(
                str(tpl), "2026", dp["ready"], str(out),
                expected_model_id=20181791030036,
                media_files={"mn_S_IMG_sub-1-excerpt.png": png_bytes},
            )
            with zipfile.ZipFile(out) as zf:
                self.assertEqual(png_bytes, zf.read("0"))
                self.assertEqual({"0": "mn_S_IMG_sub-1-excerpt.png"}, json.loads(zf.read("media").decode("utf-8")))

    def test_model_hash_gate(self):
        anki = FakeAnki("h1")
        baseline = sync_missing.capture_model_baseline(anki)
        sync_missing.assert_model_unchanged(anki, baseline, "ok")
        anki.template_hash = "drifted"
        with self.assertRaises(reconcile.ReconcileError):
            sync_missing.assert_model_unchanged(anki, baseline, "after")

    def test_resolve_apply_backup_dir(self):
        resolved = reconcile.resolve_apply_backup_dir("/tmp/work/run1/reconcile-plan.json")
        self.assertTrue(resolved.startswith(str(Path("/tmp/work").resolve() / "anki-delete-backup-")))


if __name__ == "__main__":
    unittest.main()
