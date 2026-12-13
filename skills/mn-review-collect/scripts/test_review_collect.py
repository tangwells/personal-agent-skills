"""Offline tests for completed-card dark-gray routing (8/14 terminal) and deck collection."""
import contextlib
import io
import json
import os
import tempfile
import unittest

os.environ.setdefault("MN_BRIDGE_BASE", "http://127.0.0.1:1/bridge/v1")
os.environ.setdefault("MN_BRIDGE_TOKEN", "test")

import mn_review_collect as m
import verify_collection


class FakeMN:
    def __init__(self, missing_green_deck=False):
        self.writes = []
        self.sets = {
            "S2024": {"title": "2024", "notes": {
                "n1": 1, "n2": 1, "n3": 0, "n4": 4, "n5": 13, "n6": 15, "n7": 8}},
            "SDICT": {"title": "词典", "notes": {"d1": 1, "d2": 0, "d3": 1}},
            "STREE": {"title": "知识树", "notes": {"t1": 1}},
        }
        self.decks = {
            "D2024": {"deckId": "D2024", "title": "2024", "cards": {
                "c1": ("n1", True)}},
            "DDICT": {"deckId": "DDICT", "title": "词典", "cards": {}},
            "DFOCUS": {"deckId": "DFOCUS", "title": "渐进学习", "cards": {
                "c2": ("n3", True), "c4": ("n2", True)}},
        }
        if missing_green_deck:
            del self.decks["DDICT"]
        self.seq = 0

    def _new_id(self, prefix):
        self.seq += 1
        return "%s%d" % (prefix, self.seq)

    def color(self, note_id):
        for study_set in self.sets.values():
            if note_id in study_set["notes"]:
                return study_set["notes"][note_id]
        return None

    def call(self, path, method="GET", body=None, **kwargs):
        path = path.split("?", 1)[0]
        if path == "/library/study-sets":
            return {"items": [
                {"topicid": topic_id, "title": item["title"],
                 "noteCount": len(item["notes"])}
                for topic_id, item in self.sets.items()
            ]}
        if path.endswith("/note-palette"):
            return {"source": "test", "colors": [
                {"colorIndex": 0, "displayColor": {"hex": "#FFFFAA"}},
                {"colorIndex": 1, "displayColor": {"hex": "#BEFFBE"}},
                {"colorIndex": 4, "displayColor": {"hex": "#FFFF00"}},
                {"colorIndex": 8, "displayColor": {"hex": "#FF8000"}},
                {"colorIndex": 13, "displayColor": {"hex": "#DADADA"}},
                {"colorIndex": 14, "displayColor": {"hex": "#B4B4B4"}},
                {"colorIndex": 15, "displayColor": {"hex": "#C39DE0"}},
            ]}
        if path.endswith("/snapshots"):
            topic_id = path.split("/")[2]
            if method == "POST":
                snapshot_id = "SNAP-" + topic_id
                self.writes.append(("snapshot", topic_id))
                return {"snapshotId": snapshot_id, "created": True}
            return {"items": [{"snapshotId": "SNAP-" + topic_id,
                               "createdAt": "2026-11-08T00:00:00Z"}]}
        if path == "/notes/metadata" and method == "POST":
            self.writes.append(("recolor", list(body["noteIds"])))
            for study_set in self.sets.values():
                for note_id in body["noteIds"]:
                    if note_id in study_set["notes"]:
                        study_set["notes"][note_id] = body["patch"]["colorIndex"]
            return {"persisted": True, "updated": len(body["noteIds"])}
        if path == "/notes/delete" and method == "POST":
            if not body.get("confirm"):
                raise m.BridgeError(path, 422, {"error": {
                    "code": "CONFIRM_REQUIRED",
                    "details": {"wouldDelete": len(body["noteIds"]),
                                "cascadesIntoStudySets": []}}})
            self.writes.append(("delete", list(body["noteIds"])))
            removed = set(body["noteIds"])
            for deck in self.decks.values():
                for card_id in list(deck["cards"]):
                    if card_id in removed:
                        del deck["cards"][card_id]
            return {"deleted": body["noteIds"], "hidden": [],
                    "trashEnabled": False}
        if path.endswith("/tree"):
            topic_id = path.split("/")[2]
            return {"nodes": [{"noteid": note_id}
                              for note_id in self.sets[topic_id]["notes"]]}
        if path == "/notes/batch-get":
            return {"items": [
                {"noteid": note_id, "title": note_id,
                 "metadata": {"colorIndex": self.color(note_id)}}
                for note_id in body.get("noteIds", [])
            ]}
        if path == "/decks" and method == "GET":
            return {"items": [
                {"deckId": deck["deckId"], "title": deck["title"],
                 "cardCount": len(deck["cards"])}
                for deck in self.decks.values()
            ]}
        if path == "/decks" and method == "POST":
            deck_id = self._new_id("DNEW")
            self.decks[deck_id] = {
                "deckId": deck_id, "title": body["title"], "cards": {}}
            self.writes.append(("create", deck_id, body["title"]))
            return {"deckId": deck_id, "isDeck": True}
        if path.startswith("/decks/") and path.endswith("/cards"):
            deck_id = path.split("/")[2]
            deck = self.decks[deck_id]
            if method == "GET":
                return {
                    "items": [
                        {"cardNoteId": card_id, "sourceNoteId": source_id,
                         "sourceAlive": alive, "title": source_id}
                        for card_id, (source_id, alive) in deck["cards"].items()
                    ],
                    "cardCount": len(deck["cards"]),
                }
            self.writes.append(("add", deck_id, list(body["cards"])))
            existing = {source_id for source_id, _ in deck["cards"].values()}
            added = []
            for item in body["cards"]:
                source_id = item["sourceNoteId"]
                updated = source_id in existing
                if not updated:
                    deck["cards"][self._new_id("C")] = (source_id, True)
                    existing.add(source_id)
                added.append({"sourceNoteId": source_id,
                              "updatedExisting": updated})
            return {"added": added}
        raise AssertionError("unexpected bridge call: %s %s" % (method, path))


class ReviewCollectTest(unittest.TestCase):
    def make_plugin_dir(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        with open(os.path.join(tempdir.name, "processing.json"), "w") as fh:
            fh.write('{"version":1,"items":{'
                     '"n2":{"state":"done"},'
                     '"d1":{"state":"done"},'
                     '"n7":{"state":"done"},'
                     '"n4":{"state":"processing"}}}')
        with open(os.path.join(tempdir.name, "progress-ledger.json"), "w") as fh:
            fh.write('{"version":1,"groups":{},'
                     '"migrationBaselineAt":"2026-10-24T09:57:53.102Z"}')
        return tempdir.name

    def run_collector(self, fake, dry_run, confirm_remove_done=False,
                      remove_orange=True, remove_dark_gray=True,
                      force_colors=False):
        temp = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        temp.close()
        self.addCleanup(lambda: os.path.exists(temp.name) and os.unlink(temp.name))
        m.bridge = fake.call
        plugin_dir = self.make_plugin_dir()
        return m.run(set(), [], m.DEFAULT_COLORS, m.DEFAULT_DECK, dry_run,
                     force_colors, False, temp.name + ".anki", temp.name,
                     plugin_dir=plugin_dir,
                     confirm_remove_done=confirm_remove_done,
                     remove_orange=remove_orange,
                     remove_dark_gray=remove_dark_gray)

    def test_dry_run_plans_green_and_shared_without_writes(self):
        fake = FakeMN()
        report = self.run_collector(fake, dry_run=True)
        self.assertEqual([], fake.writes)
        green = {row["name"]: row for row in report["greenDecks"]}
        self.assertEqual([], green["2024"]["toAdd"])
        self.assertEqual(["d3"], green["词典"]["toAdd"])
        self.assertNotIn("知识树", green)
        self.assertEqual(3, report["toAdd"])
        self.assertEqual(["d1", "n2"], report["orange"]["toChange"])
        rows_by_id = {row["noteId"]: row for row in report["orange"]["rows"]}
        self.assertTrue(rows_by_id["n7"]["alreadyDone"])
        self.assertFalse(rows_by_id["n2"]["alreadyDone"])
        self.assertEqual(["n2"], [card["sourceNoteId"]
                                  for card in report["orange"]["doneInShared"]])
        self.assertEqual(1, report["darkGrayRemovalPlan"]["requested"])
        self.assertEqual(["n2"], report["darkGrayRemovalPlan"]["sourceNoteIds"])
        self.assertEqual([], report["warnings"])
        self.assertEqual([], report["blocks"])

    def test_real_run_recolors_first_then_collects(self):
        fake = FakeMN()
        report = self.run_collector(fake, dry_run=False,
                                    confirm_remove_done=True)
        self.assertEqual([], report["blocks"])
        added_decks = [call[1] for call in fake.writes if call[0] == "add"]
        self.assertEqual(["DDICT", "DFOCUS"], added_decks)
        recolor_index = next(i for i, call in enumerate(fake.writes)
                             if call[0] == "recolor")
        add_index = next(i for i, call in enumerate(fake.writes)
                         if call[0] == "add")
        self.assertLess(recolor_index, add_index)
        delete_index = next(i for i, call in enumerate(fake.writes)
                            if call[0] == "delete")
        self.assertLess(add_index, delete_index)
        self.assertEqual(14, fake.color("n2"))
        self.assertEqual(14, fake.color("d1"))
        self.assertEqual(8, fake.color("n7"))
        self.assertEqual(4, fake.color("n4"))
        self.assertEqual({"n1", "d3", "n3", "n4", "n5", "n6"},
                         {source_id for source_id, _ in
                          fake.decks["D2024"]["cards"].values()} |
                         {source_id for source_id, _ in
                          fake.decks["DDICT"]["cards"].values()} |
                         {source_id for source_id, _ in
                          fake.decks["DFOCUS"]["cards"].values()})
        self.assertNotIn("n2", {source_id for source_id, _ in
                                fake.decks["DFOCUS"]["cards"].values()})
        with contextlib.redirect_stdout(io.StringIO()):
            result = verify_collection.main(
                set(), m.DEFAULT_COLORS, m.DEFAULT_DECK, False, True,
                plugin_dir=self.make_plugin_dir())
        self.assertEqual(0, result)

    def test_missing_green_deck_blocks_all_writes(self):
        fake = FakeMN(missing_green_deck=True)
        report = self.run_collector(fake, dry_run=False)
        self.assertTrue(report["blocked"])
        self.assertTrue(any("词典" in block for block in report["blocks"]),
                        report["blocks"])
        self.assertEqual([], fake.writes)

    def test_orange_card_is_removed_from_shared_deck_by_default(self):
        fake = FakeMN()
        fake.decks["DFOCUS"]["cards"]["c7"] = ("n7", True)
        report = self.run_collector(fake, dry_run=False)
        self.assertEqual([], report["blocks"])
        self.assertNotIn("n7", {source_id for source_id, _ in
                                fake.decks["DFOCUS"]["cards"].values()})
        self.assertEqual(1, report["orangeRemoval"]["deleted"])

    def test_dry_run_reports_orange_cleanup_without_writes(self):
        fake = FakeMN()
        fake.decks["DFOCUS"]["cards"]["c7"] = ("n7", True)
        report = self.run_collector(fake, dry_run=True)
        self.assertEqual([], fake.writes)
        self.assertEqual(1, report["orangeRemovalPlan"]["requested"])
        self.assertEqual(["n7"], report["orangeRemovalPlan"]["sourceNoteIds"])

    def test_keep_orange_leaves_shared_deck_unchanged(self):
        fake = FakeMN()
        fake.decks["DFOCUS"]["cards"]["c7"] = ("n7", True)
        report = self.run_collector(fake, dry_run=False, remove_orange=False)
        self.assertEqual([], report["blocks"])
        self.assertIn("n7", {source_id for source_id, _ in
                             fake.decks["DFOCUS"]["cards"].values()})
        self.assertNotIn("orangeRemoval", report)

    def test_manual_dark_gray_card_is_removed_from_shared_deck_by_default(self):
        fake = FakeMN()
        fake.sets["S2024"]["notes"]["n8"] = 14
        fake.decks["DFOCUS"]["cards"]["c8"] = ("n8", True)

        dry = self.run_collector(fake, dry_run=True)
        self.assertEqual([], fake.writes)
        self.assertEqual(["n2", "n8"], dry["darkGrayRemovalPlan"]["sourceNoteIds"])
        self.assertEqual(2, dry["sharedRemovalPlan"]["darkGrayRequested"])

        report = self.run_collector(fake, dry_run=False)
        self.assertEqual([], report["blocks"])
        shared_sources = {source_id for source_id, _ in
                          fake.decks["DFOCUS"]["cards"].values()}
        self.assertNotIn("n8", shared_sources)
        self.assertNotIn("n2", shared_sources)
        self.assertEqual(14, fake.color("n8"))
        self.assertEqual(2, report["darkGrayRemoval"]["deleted"])
        with contextlib.redirect_stdout(io.StringIO()):
            result = verify_collection.main(
                set(), m.DEFAULT_COLORS, m.DEFAULT_DECK, False, True,
                plugin_dir=self.make_plugin_dir())
        self.assertEqual(0, result)

    def test_keep_dark_gray_leaves_dark_gray_card_in_shared_deck(self):
        fake = FakeMN()
        fake.sets["S2024"]["notes"]["n8"] = 14
        fake.decks["DFOCUS"]["cards"]["c8"] = ("n8", True)
        report = self.run_collector(fake, dry_run=False, remove_dark_gray=False)
        self.assertEqual([], report["blocks"])
        shared_sources = {source_id for source_id, _ in
                          fake.decks["DFOCUS"]["cards"].values()}
        self.assertIn("n8", shared_sources)
        self.assertIn("n2", shared_sources)
        self.assertNotIn("darkGrayRemoval", report)
        self.assertTrue(any("--confirm-remove-done" in w for w in report["warnings"]))

    def test_dark_gray_palette_mismatch_blocks_even_with_force_colors(self):
        fake = FakeMN()
        # All state=done cards are already terminal so recolor preflight passes,
        # exercising dark_gray_cards_in_shared's own strict gray-family check.
        fake.sets["S2024"]["notes"]["n2"] = 14
        fake.sets["SDICT"]["notes"]["d1"] = 14
        fake.sets["S2024"]["notes"]["n8"] = 14
        fake.decks["DFOCUS"]["cards"]["c8"] = ("n8", True)
        orig_call = fake.call

        def bad_palette_call(path, method="GET", body=None, **kwargs):
            res = orig_call(path, method=method, body=body, **kwargs)
            if path.split("?", 1)[0].endswith("/note-palette"):
                for color in res["colors"]:
                    if color["colorIndex"] == 14:
                        color["displayColor"]["hex"] = "#FF0000"
            return res

        fake.call = bad_palette_call
        report = self.run_collector(fake, dry_run=False, force_colors=True)
        self.assertTrue(report["blocked"])
        self.assertTrue(
            any("14" in b and "灰色族" in b and "无法安全移除共享卡组" in b
                for b in report["blocks"]),
            report["blocks"])
        self.assertEqual([], fake.writes)

    def test_green_deck_removes_non_green_review_copies(self):
        fake = FakeMN()
        fake.decks["D2024"]["cards"]["c-bad"] = ("n3", True)

        dry = self.run_collector(fake, dry_run=True)
        self.assertEqual([], fake.writes)
        green = {row["name"]: row for row in dry["greenDecks"]}
        self.assertEqual(["c-bad"], green["2024"]["toRemove"])
        self.assertEqual(0, green["2024"]["nonGreenCards"][0]["colorIndex"])

        report = self.run_collector(fake, dry_run=False)
        self.assertEqual([], report["blocks"])
        self.assertNotIn("c-bad", fake.decks["D2024"]["cards"])
        self.assertIn("n3", fake.sets["S2024"]["notes"])
        self.assertEqual(0, fake.sets["S2024"]["notes"]["n3"])
        self.assertEqual(1, report["greenRemovals"][0]["deleted"])
        self.assertEqual([], report["greenDecks"][0]["nonGreenAfter"])

    def test_verify_reports_non_green_card_in_green_deck(self):
        fake = FakeMN()
        fake.decks["D2024"]["cards"]["c-bad"] = ("n3", True)
        m.bridge = fake.call
        with contextlib.redirect_stdout(io.StringIO()):
            result = verify_collection.main(
                set(), m.DEFAULT_COLORS, m.DEFAULT_DECK, False, True,
                plugin_dir=self.make_plugin_dir())
        self.assertEqual(1, result)

    def test_verify_omits_already_done_rows_unless_verbose(self):
        fake = FakeMN()
        m.bridge = fake.call
        pdir = self.make_plugin_dir()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            verify_collection.main(set(), m.DEFAULT_COLORS, m.DEFAULT_DECK, False, True, plugin_dir=pdir)
        raw_c = buf.getvalue()
        out_compact = json.loads(raw_c[raw_c.index("\n{") + 1:])
        omitted = out_compact["summary"]["orange"].get("alreadyDoneRowsOmitted", 0)
        self.assertGreater(omitted, 0)
        self.assertTrue(all(not r.get("alreadyDone") for r in out_compact["summary"]["orange"]["rows"]))

        buf_v = io.StringIO()
        with contextlib.redirect_stdout(buf_v):
            verify_collection.main(set(), m.DEFAULT_COLORS, m.DEFAULT_DECK, False, True, plugin_dir=pdir, verbose=True)
        raw_v = buf_v.getvalue()
        out_verbose = json.loads(raw_v[raw_v.index("\n{") + 1:])
        self.assertEqual(len(out_compact["summary"]["orange"]["rows"]) + omitted, len(out_verbose["summary"]["orange"]["rows"]))
        self.assertNotIn("alreadyDoneRowsOmitted", out_verbose["summary"]["orange"])


if __name__ == "__main__":
    unittest.main()
