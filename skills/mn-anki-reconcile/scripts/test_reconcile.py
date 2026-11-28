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
        ct1, f1, _ = sync_missing.render_fields(notes["C1"], notes["S1"], docs)
        self.assertEqual("cloze", ct1)
        self.assertIn("<strong>{{c1::head()}}</strong>", f1[1])
        self.assertIn("marginnote4app://note/S1", f1[4])
        self.assertIn("&lt;TestBook&gt; - 70", f1[4])

        ct2, f2, _ = sync_missing.render_fields(notes["C2"], notes["S2"], docs)
        self.assertEqual("qa", ct2)
        self.assertEqual("", f2[1])
        self.assertIn("info() 返回什么？", f2[0])
        self.assertIn("<strong>{{c1::总行数}}</strong>", f2[3])

        ct3, f3, has_math = sync_missing.render_fields(notes["C3"], notes["S3"], docs)
        self.assertEqual("choice", ct3)
        self.assertTrue(has_math)
        self.assertIn("（<strong>{{c1::B}}</strong>）", f3[1])
        self.assertIn("<strong>{{c1::结论正确}}</strong>", f3[3])

        ct4, f4, _ = sync_missing.render_fields(notes["C4"], notes["S4"], docs)
        self.assertEqual("choice", ct4)
        self.assertNotIn("解析", f4[1])
        self.assertIn("解析：这是背面解析", f4[3])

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
