#!/usr/bin/env python3
"""Automated tests for mn-distill scripts against a local Mock MarginNote Bridge."""

import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import tempfile
import threading
import unittest
import urllib.parse
import uuid

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PREFLIGHT_SH = os.path.join(SCRIPT_DIR, "preflight-note.sh")
WRITE_SH = os.path.join(SCRIPT_DIR, "write-atomic-cards.sh")
AUDIT_RB = os.path.join(SCRIPT_DIR, "audit-candidates.rb")
RENDER_HTML_PY = os.path.join(SCRIPT_DIR, "render-review-html.py")
PATCH_PY = os.path.join(SCRIPT_DIR, "patch-atomic-card.py")
FETCH_PAGES_SH = os.path.join(SCRIPT_DIR, "fetch-pages.sh")
APPLY_REPLY_PY = os.path.join(SCRIPT_DIR, "apply-review-reply.py")
FINALIZE_SH = os.path.join(SCRIPT_DIR, "finalize-distill.sh")
BUILD_PACKET_PY = os.path.join(SCRIPT_DIR, "build-review-packet.py")

SOURCE_TOPIC_ID = "TOPIC-2026"
SOURCE_STUDY_SET_TITLE = "2026"
DECK_ID = "DECK-2026"
INBOX_TOPIC_ID = "TOPIC-ZETTEL"
INBOX_STUDY_SET_TITLE = "知识树"
INBOX_NOTE_ID = "NOTE-INBOX"
SOURCE_NOTE_ID = "NOTE-SOURCE"
BOOK_MD5 = "deadbeef" * 8
META_COMMENT = (
    " \n\n---\n"
    "- *Reference*：测试书名 \n"
    "- *Section*：第1章>小节\n"
    "- *Topic*：父主题"
)


class MockBridgeState:
    def __init__(self):
        self.reset()

    def reset(self):
        self.requests = []
        self.decks = [{"deckId": DECK_ID, "title": SOURCE_STUDY_SET_TITLE}]
        self.study_sets = [
            {"topicid": SOURCE_TOPIC_ID, "title": SOURCE_STUDY_SET_TITLE},
            {"topicid": INBOX_TOPIC_ID, "title": INBOX_STUDY_SET_TITLE},
        ]
        self.palette_c1_hex = "#BEFFBE"
        self.palette_c8_hex = "#FF8000"
        self.source_color_index = 0
        self.fail_copy_persisted = False

        self.notes = {
            SOURCE_NOTE_ID: {
                "noteid": SOURCE_NOTE_ID,
                "found": True,
                "topicid": SOURCE_TOPIC_ID,
                "title": "",
                "preview": "原始摘录",
                "hidden": False,
                "flashcard": False,
                "metadata": {"colorIndex": self.source_color_index, "fillIndex": 1},
                "sourceAnchor": {"bookmd5": BOOK_MD5, "page": 42, "hasExcerpt": True},
                "texts": [
                    {"noteid": SOURCE_NOTE_ID, "index": 0, "excerpt": True, "text": "原始摘录正文。"},
                    {"index": 1, "excerpt": False, "text": META_COMMENT},
                ],
                "reference": {"isReference": False},
            },
            INBOX_NOTE_ID: {
                "noteid": INBOX_NOTE_ID,
                "found": True,
                "topicid": INBOX_TOPIC_ID,
                "title": "inbox",
                "preview": "inbox",
                "hidden": False,
                "flashcard": False,
                "metadata": {"colorIndex": 11, "fillIndex": 1},
                "sourceAnchor": {"bookmd5": BOOK_MD5, "page": None, "hasExcerpt": False},
                "texts": [],
                "reference": {"isReference": False},
            },
        }
        self.tree_parents = {
            SOURCE_NOTE_ID: (SOURCE_TOPIC_ID, None, ""),
            INBOX_NOTE_ID: (INBOX_TOPIC_ID, None, "inbox"),
        }
        self.deck_cards = {DECK_ID: []}
        self.bundles = {}
        self.snapshots = []
        self.document_pages = {}

    def children_of(self, topic_id, parent_id):
        return [
            nid
            for nid, (tid, pid, _) in self.tree_parents.items()
            if tid == topic_id and pid == parent_id
        ]

    def tree_nodes(self, topic_id, root_id=None):
        nodes = []

        def add_node(nid, depth):
            note = self.notes[nid]
            _, pid, _ = self.tree_parents[nid]
            kids = self.children_of(topic_id, nid)
            nodes.append(
                {
                    "noteid": nid,
                    "parent": pid,
                    "depth": depth,
                    "title": note["title"],
                    "preview": note["preview"],
                    "childCount": len(kids),
                    "isReference": note.get("reference", {}).get("isReference", False),
                }
            )
            for kid in kids:
                add_node(kid, depth + 1)

        if root_id:
            if root_id in self.notes and self.tree_parents.get(root_id, (None,))[0] == topic_id:
                add_node(root_id, 0)
        else:
            roots = self.children_of(topic_id, None)
            for r in roots:
                add_node(r, 0)
        return nodes


def make_handler(state: MockBridgeState):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _read_json(self):
            length = int(self.headers.get("Content-Length", "0"))
            if length == 0:
                return None
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def _send_json(self, code, obj):
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            state.requests.append(("GET", path, None))

            if path == "/bridge/v1/decks":
                return self._send_json(200, {"items": state.decks})
            if path == "/bridge/v1/library/study-sets":
                return self._send_json(200, {"items": state.study_sets})
            if path.startswith("/bridge/v1/decks/") and path.endswith("/cards"):
                deck_id = path.split("/")[4]
                return self._send_json(200, {"items": state.deck_cards.get(deck_id, [])})
            if path.startswith("/bridge/v1/study-sets/") and path.endswith("/note-palette"):
                tid = path.split("/")[4]
                title = next((s["title"] for s in state.study_sets if s["topicid"] == tid), "")
                colors = [
                    {"colorIndex": 0, "baseColor": {"hex": "#FFFFAA"}},
                    {"colorIndex": 1, "baseColor": {"hex": state.palette_c1_hex}},
                    {"colorIndex": 4, "baseColor": {"hex": "#FFFF00"}},
                    {"colorIndex": 8, "baseColor": {"hex": state.palette_c8_hex}},
                ]
                return self._send_json(200, {"title": title, "source": "default", "colors": colors})
            if path.startswith("/bridge/v1/study-sets/") and path.endswith("/tree"):
                tid = path.split("/")[4]
                root = qs.get("root", [None])[0]
                return self._send_json(200, {"nodes": state.tree_nodes(tid, root), "truncated": False})
            if path.startswith("/bridge/v1/notes/") and path.endswith("/comments"):
                nid = path.split("/")[4]
                note = state.notes.get(nid)
                comments = [t for t in note["texts"] if not t.get("excerpt")] if note else []
                return self._send_json(200, {"comments": comments})
            if path.startswith("/bridge/v1/study-sets/") and path.endswith("/snapshots"):
                return self._send_json(200, {"items": state.snapshots})
            if path.startswith("/bridge/v1/documents/") and path.endswith("/pages"):
                md5 = path.split("/")[4]
                start = int(qs.get("start", ["1"])[0])
                end = int(qs.get("end", [str(start)])[0])
                all_pages = state.document_pages.get(md5, [])
                matched = [p for p in all_pages if start <= int(p.get("page", 0)) <= end]
                return self._send_json(200, {"bookmd5": md5, "bridgeApiVersion": "test", "pages": matched})
            return self._send_json(404, {"error": {"code": "NOT_FOUND", "path": path}})

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            body = self._read_json()
            state.requests.append(("POST", path, body))

            if path == "/bridge/v1/notes/batch-get":
                items = []
                for nid in body.get("noteIds", []):
                    if nid in state.notes:
                        items.append(state.notes[nid])
                    else:
                        items.append({"noteid": nid, "found": False})
                return self._send_json(200, {"items": items})

            if path == "/bridge/v1/bundles/prepare":
                bid = f"BUNDLE-{uuid.uuid4().hex[:8]}"
                state.bundles[bid] = body
                return self._send_json(200, {"bundleId": bid})

            if path.startswith("/bridge/v1/bundles/") and path.endswith("/submit"):
                bid = path.split("/")[4]
                prep = state.bundles[bid]
                md = body["resultMarkdown"]
                lines = md.splitlines()
                temp_title = lines[0].lstrip("# ").strip()
                body_lines = [ln for ln in lines[1:] if not ln.startswith("[style:")]
                card_body = "\n".join(body_lines).strip()
                nid = f"CARD-{uuid.uuid4().hex[:8].upper()}"
                snap_id = f"SNAP-{uuid.uuid4().hex[:8].upper()}"
                state.snapshots.append({"snapshotId": snap_id})
                state.notes[nid] = {
                    "noteid": nid,
                    "found": True,
                    "topicid": prep["topicid"],
                    "title": temp_title,
                    "preview": card_body[:40],
                    "hidden": False,
                    "flashcard": False,
                    "metadata": {"colorIndex": 1, "fillIndex": 1},
                    "sourceAnchor": {"bookmd5": prep["bookmd5"], "page": 42, "hasExcerpt": True},
                    "texts": [{"noteid": nid, "index": 0, "excerpt": True, "text": card_body}],
                    "reference": {"isReference": False},
                }
                state.tree_parents[nid] = (prep["topicid"], body["targetParentNoteId"], temp_title)
                return self._send_json(
                    200,
                    {
                        "rootNoteId": nid,
                        "receipt": [{"title": temp_title}],
                        "preImportSnapshotId": snap_id,
                    },
                )

            if path == "/bridge/v1/notes/create":
                if not body.get("confirm"):
                    return self._send_json(422, {"error": {"code": "CONFIRM_REQUIRED"}})
                tid = body["topicid"]
                raw_cards = body.get("cards")
                if raw_cards is None:
                    raw_cards = [body]
                created = []
                for c in raw_cards:
                    nid = f"CARD-{uuid.uuid4().hex[:8].upper()}"
                    title = c.get("title", "")
                    text = c.get("text", "")
                    ci = c.get("colorIndex", 0)
                    fi = c.get("fillIndex", 1)
                    pid = c.get("parentNoteId")
                    state.notes[nid] = {
                        "noteid": nid,
                        "found": True,
                        "topicid": tid,
                        "title": title,
                        "preview": text[:40],
                        "hidden": False,
                        "flashcard": False,
                        "metadata": {"colorIndex": ci, "fillIndex": fi},
                        "sourceAnchor": {"bookmd5": None, "page": None, "hasExcerpt": False},
                        "texts": [{"noteid": nid, "index": 0, "excerpt": False, "text": text}],
                        "reference": {"isReference": False},
                    }
                    state.tree_parents[nid] = (tid, pid, title)
                    created.append({"noteid": nid, "parentNoteId": pid, "topicid": tid, "index": len(created)})
                return self._send_json(200, {"created": created, "persisted": True})

            if path.startswith("/bridge/v1/notes/") and path.endswith("/comments"):
                nid = path.split("/")[4]
                if not body.get("confirm"):
                    return self._send_json(422, {"error": {"code": "CONFIRM_REQUIRED"}})
                note = state.notes[nid]
                idx = len(note["texts"])
                note["texts"].append(
                    {
                        "index": idx,
                        "excerpt": False,
                        "text": body["text"],
                        "format": body.get("format", "text"),
                    }
                )
                return self._send_json(200, {"noteid": nid, "index": idx, "persisted": True})

            if path.startswith("/bridge/v1/notes/") and path.endswith("/edits"):
                nid = path.split("/")[4]
                note = state.notes[nid]
                for op in body.get("ops", []):
                    if op["op"] == "setTitle":
                        note["title"] = op["text"]
                        tid, pid, _ = state.tree_parents[nid]
                        state.tree_parents[nid] = (tid, pid, op["text"])
                    elif op["op"] == "appendComment":
                        idx = len(note["texts"])
                        note["texts"].append({"index": idx, "excerpt": False, "text": op["text"]})
                return self._send_json(200, {"persisted": True})

            if path.startswith("/bridge/v1/study-sets/") and path.endswith("/snapshots"):
                snap_id = f"SNAP-{uuid.uuid4().hex[:8].upper()}"
                state.snapshots.append({"snapshotId": snap_id})
                return self._send_json(200, {"snapshotId": snap_id, "created": True})

            if path.startswith("/bridge/v1/decks/") and path.endswith("/cards"):
                deck_id = path.split("/")[4]
                cards = state.deck_cards.setdefault(deck_id, [])
                for req_card in body.get("cards", []):
                    src_id = req_card["sourceNoteId"]
                    existing = next((c for c in cards if c["sourceNoteId"] == src_id), None)
                    card_note_id = existing["cardNoteId"] if existing else f"DECKCARD-{uuid.uuid4().hex[:8].upper()}"
                    q = req_card.get("question")
                    front_text = q if q else state.notes[src_id]["texts"][0]["text"]
                    state.notes[card_note_id] = {
                        "noteid": card_note_id,
                        "found": True,
                        "topicid": deck_id,
                        "title": "",
                        "preview": front_text,
                        "hidden": False,
                        "flashcard": True,
                        "metadata": {"colorIndex": 1, "fillIndex": 1},
                        "texts": [{"index": 0, "excerpt": q is None, "text": front_text}],
                    }
                    if not existing:
                        cards.append(
                            {
                                "sourceNoteId": src_id,
                                "cardNoteId": card_note_id,
                                "sourceAlive": True,
                                "title": "",
                            }
                        )
                return self._send_json(200, {"persisted": True})

            if path == "/bridge/v1/notes/copy":
                if state.fail_copy_persisted:
                    return self._send_json(200, {"persisted": False})
                target_parent = body["targetParentNoteId"]
                target_tid = state.notes[target_parent]["topicid"]
                for src_id in body.get("noteIds", []):
                    src = state.notes[src_id]
                    ref_id = f"REF-{uuid.uuid4().hex[:8].upper()}"
                    state.notes[ref_id] = {
                        "noteid": ref_id,
                        "found": True,
                        "topicid": target_tid,
                        "title": src["title"],
                        "preview": src["preview"],
                        "hidden": False,
                        "flashcard": False,
                        "metadata": dict(src["metadata"]),
                        "texts": list(src["texts"]),
                        "reference": {"isReference": True, "sourceNoteId": src_id},
                    }
                    state.tree_parents[ref_id] = (target_tid, target_parent, src["title"])
                return self._send_json(200, {"persisted": True})

            if path == "/bridge/v1/notes/metadata":
                ci = body["patch"]["colorIndex"]
                for nid in body.get("noteIds", []):
                    state.notes[nid]["metadata"]["colorIndex"] = ci
                return self._send_json(200, {"persisted": True})

            if path.startswith("/bridge/v1/notes/") and path.endswith("/text"):
                nid = path.split("/")[4]
                if not body.get("confirm"):
                    return self._send_json(422, {"error": {"code": "CONFIRM_REQUIRED"}})
                note = state.notes.get(nid)
                if not note:
                    return self._send_json(404, {"error": {"code": "NOT_FOUND"}})
                current = note["texts"][0]["text"]
                expected_prefix = body.get("expectedPrefix", "")
                if expected_prefix and not current.startswith(expected_prefix):
                    return self._send_json(409, {"error": {"code": "TEXT_CHANGED"}})
                note["texts"][0]["text"] = body["text"]
                note["preview"] = body["text"][:40]
                return self._send_json(200, {"noteid": nid, "field": "text", "anchored": bool(note["texts"][0].get("excerpt"))})

            return self._send_json(404, {"error": {"code": "NOT_FOUND", "path": path}})

    return Handler


class ReusableTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True


class MnDistillTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = MockBridgeState()
        cls.server = ReusableTCPServer(("127.0.0.1", 0), make_handler(cls.state))
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

        cls.tmp_root = tempfile.mkdtemp(prefix="mn-distill-test-")
        cls.cfg_dir = os.path.join(cls.tmp_root, "cfg")
        os.makedirs(cls.cfg_dir)
        with open(os.path.join(cls.cfg_dir, "base"), "w") as fh:
            fh.write(f"http://127.0.0.1:{cls.port}/bridge/v1\n")
        with open(os.path.join(cls.cfg_dir, "token"), "w") as fh:
            fh.write("test-token\n")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.tmp_root, ignore_errors=True)

    def setUp(self):
        self.state.reset()
        self.env = os.environ.copy()
        self.env["MN_BRIDGE_CONFIG_DIR"] = self.cfg_dir

    def _write_ir(self, obj, name="cards.json"):
        path = os.path.join(self.tmp_root, f"{uuid.uuid4().hex[:6]}-{name}")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False)
        return path

    def _run(self, cmd, expect_ok=True):
        proc = subprocess.run(cmd, env=self.env, capture_output=True, text=True)
        if expect_ok and proc.returncode != 0:
            self.fail(f"Command failed ({proc.returncode}): {cmd}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        if not expect_ok and proc.returncode == 0:
            self.fail(f"Expected failure, got 0: {cmd}\nSTDOUT:\n{proc.stdout}")
        return proc, json.loads(proc.stdout)

    # --- 1. preflight-note.sh tests ---

    def test_preflight_normal_with_topic_url(self):
        url = f"marginnote4app://note/{SOURCE_NOTE_ID}/{SOURCE_TOPIC_ID}"
        _, res = self._run(["bash", PREFLIGHT_SH, "--note", url])
        self.assertTrue(res["ok"])
        note = res["notes"][0]
        self.assertEqual(note["noteid"], SOURCE_NOTE_ID)
        self.assertEqual(note["sourceColor"]["colorIndex"], 0)
        self.assertTrue(note["sourceColor"]["isLightYellow"])
        self.assertEqual(note["palette"]["colorIndex8Hex"], "#FF8000")
        self.assertEqual(note["reviewDeck"]["status"], "unique")
        self.assertEqual(note["inboxTarget"]["noteid"], INBOX_NOTE_ID)
        self.assertEqual(note["blockers"], [])
        self.assertIsNone(note["sourceColorWarning"])

    def test_preflight_blockers_and_non_yellow_warning(self):
        self.state.decks = []
        self.state.study_sets = [{"topicid": SOURCE_TOPIC_ID, "title": SOURCE_STUDY_SET_TITLE}]
        self.state.palette_c8_hex = "#123456"
        self.state.notes[SOURCE_NOTE_ID]["metadata"]["colorIndex"] = 4

        _, res = self._run(["bash", PREFLIGHT_SH, "--note", SOURCE_NOTE_ID])
        note = res["notes"][0]
        self.assertEqual(len(note["blockers"]), 3)
        joined = "\n".join(note["blockers"])
        self.assertIn("#FF8000", joined)
        self.assertIn("同名复习卡组", joined)
        self.assertIn("Inbox", joined)
        self.assertIn("colorIndex=4", note["sourceColorWarning"])

    # --- 2. audit-candidates.rb tests ---

    def test_audit_mixed_and_control_flags(self):
        ir_ok = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "skipReviewDeck": False,
                "inboxNoteId": INBOX_NOTE_ID,
                "skipInbox": False,
                "markSourceOrange": True,
                "cards": [
                    {"question": "什么是模型？", "body": "模型是**学习和做出预测的部分**。"},
                    {"body": "系统用来学习的样例称为 **训练集**。"},
                ],
            }
        )
        _, res = self._run(["ruby", AUDIT_RB, "--ir", ir_ok])
        self.assertTrue(res["ok"])
        self.assertEqual(res["deckSyncCount"], 2)
        self.assertEqual(res["frontSyncCount"], 1)

    def test_preflight_out_flag_and_formula_warnings(self):
        self.state.notes[SOURCE_NOTE_ID]["texts"] = [
            {
                "noteid": SOURCE_NOTE_ID,
                "index": 0,
                "excerpt": True,
                "text": "目标函数写为 ∑∈= k S j j k t ) S ( t 并在第 5 页给出。",
            },
            {
                "noteid": "IMG-OCR-1",
                "index": 1,
                "excerpt": True,
                "text": "图注 OCR 文本 ∑∈= ) S ( 不应触发公式乱序告警。",
            },
            {"index": 2, "excerpt": False, "text": META_COMMENT},
        ]
        self.state.notes[SOURCE_NOTE_ID]["parts"] = [
            {"kind": "excerpt_image", "noteid": "IMG-OCR-1", "index": 1, "contentId": "c1", "width": 100, "height": 100}
        ]
        out_path = os.path.join(self.tmp_root, "sub", "preflight.json")
        proc = subprocess.run(
            ["bash", PREFLIGHT_SH, "--note", SOURCE_NOTE_ID, "--out", out_path],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        stdout_obj = json.loads(proc.stdout)
        file_obj = json.loads(open(out_path, encoding="utf-8").read())
        self.assertEqual(stdout_obj, file_obj)
        fw = stdout_obj["notes"][0]["formulaWarnings"]
        kinds = {item["kind"] for item in fw}
        self.assertIn("reordered_math_ops", kinds)
        self.assertIn("reversed_parens_token", kinds)
        self.assertTrue(all(item["excerptIndex"] == 0 for item in fw))

        draft_path = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [{"id": "A", "type": "cloze", "body": "目标函数定义了 **核心变量关系**。"}],
            },
            "fw_draft.json",
        )
        html_out = os.path.join(self.tmp_root, "fw_review.html")
        r_proc = subprocess.run(
            ["python3", RENDER_HTML_PY, "--preflight", out_path, "--draft", draft_path, "--out", html_out],
            capture_output=True,
            text=True,
        )
        self.assertEqual(r_proc.returncode, 0, msg=r_proc.stderr or r_proc.stdout)
        render_res = json.loads(r_proc.stdout)
        self.assertTrue(render_res["ok"])
        self.assertIn("公式提取疑似错乱", open(html_out, encoding="utf-8").read())

    def test_fetch_pages_by_note_and_book(self):
        self.state.document_pages[BOOK_MD5] = [
            {"page": 41, "text": "Page 41 content."},
            {"page": 42, "text": "Page 42 anchor content."},
            {"page": 43, "text": "Page 43 next content."},
        ]
        proc = subprocess.run(
            ["bash", FETCH_PAGES_SH, "--note", f"marginnote4app://note/{SOURCE_NOTE_ID}", "--before", "1", "--after", "1"],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        res = json.loads(proc.stdout)
        self.assertTrue(res["ok"])
        self.assertEqual(res["noteid"], SOURCE_NOTE_ID)
        self.assertEqual(res["anchorPage"], 42)
        self.assertEqual(res["startPage"], 41)
        self.assertEqual(res["endPage"], 43)
        self.assertEqual(res["pageCount"], 3)

        proc_text = subprocess.run(
            ["bash", FETCH_PAGES_SH, "--book", BOOK_MD5, "--start", "42", "--end", "43", "--text"],
            env=self.env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc_text.returncode, 0, msg=proc_text.stderr or proc_text.stdout)
        self.assertIn("=== Page 42 ===", proc_text.stdout)
        self.assertIn("Page 43 next content.", proc_text.stdout)

        ir_conflict = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "skipReviewDeck": True,
                "cards": [{"question": "什么是模型？", "body": "模型是**学习和做出预测的部分**。"}],
            }
        )
        _, res_conflict = self._run(["ruby", AUDIT_RB, "--ir", ir_conflict], expect_ok=False)
        self.assertFalse(res_conflict["ok"])
        self.assertTrue(any("skipReviewDeck" in i for i in res_conflict["issues"]))

        ir_bad_types = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "skipReviewDeck": "yes",
                "inboxNoteId": "",
                "skipInbox": 1,
                "markSourceOrange": "true",
                "cards": [{"body": "系统用来学习的样例称为 **训练集**。"}],
            }
        )
        _, res_bad = self._run(["ruby", AUDIT_RB, "--ir", ir_bad_types], expect_ok=False)
        self.assertFalse(res_bad["ok"])
        self.assertGreaterEqual(len(res_bad["issues"]), 4)

    def test_audit_split_choice_valid_and_rejections(self):
        ir_ok = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [
                    {
                        "question": (
                            "Q: 关于逻辑回归的性质，下列说法正确的是？（**B**）\n\n"
                            "A. 只用于回归\nB. 输出概率常用于分类\nC. 不能输出概率\nD. 名称决定任务"
                        ),
                        "body": "逻辑回归因输出**类别概率**而常用于**分类任务**。",
                    }
                ],
            }
        )
        _, res = self._run(["ruby", AUDIT_RB, "--ir", ir_ok])
        self.assertTrue(res["ok"])
        self.assertEqual(res["typeCounts"], {"choice": 1})
        self.assertEqual(res["frontSyncCount"], 1)
        self.assertEqual(res["answerPositions"], {"B": 1})
        self.assertEqual(res["issues"], [])
        self.assertEqual(res["warnings"], [])

        ir_front_leak = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [
                    {
                        "question": (
                            "Q: 关于逻辑回归的性质，下列说法正确的是？（**B**）\n\n"
                            "A. 只用于回归\nB. 输出概率常用于分类\nC. 不能输出概率\nD. 名称决定任务\n\n"
                            "解析：它输出概率。"
                        ),
                        "body": "逻辑回归因输出**类别概率**而常用于**分类任务**。",
                    }
                ],
            }
        )
        _, res_leak = self._run(["ruby", AUDIT_RB, "--ir", ir_front_leak], expect_ok=False)
        self.assertFalse(res_leak["ok"])
        self.assertTrue(any("解析" in i for i in res_leak["issues"]))

        ir_back_choice = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [
                    {
                        "question": (
                            "Q: 关于逻辑回归的性质，下列说法正确的是？（**B**）\n\n"
                            "A. 只用于回归\nB. 输出概率常用于分类\nC. 不能输出概率\nD. 名称决定任务"
                        ),
                        "body": "Q: 关于逻辑回归的性质，下列说法正确的是？（**B**）\n\nA. 只用于回归",
                    }
                ],
            }
        )
        _, res_back = self._run(["ruby", AUDIT_RB, "--ir", ir_back_choice], expect_ok=False)
        self.assertFalse(res_back["ok"])
        self.assertTrue(any("declarative proposition" in i for i in res_back["issues"]))

        ir_legacy_single = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [
                    {
                        "body": (
                            "Q: 关于逻辑回归的性质，下列说法正确的是？（**B**）\n\n"
                            "A. 只用于回归\nB. 输出概率常用于分类\nC. 不能输出概率\nD. 名称决定任务\n\n"
                            "解析：逻辑回归输出属于各类的概率。"
                        )
                    }
                ],
            }
        )
        _, res_legacy = self._run(["ruby", AUDIT_RB, "--ir", ir_legacy_single])
        self.assertTrue(res_legacy["ok"])
        self.assertTrue(any("single-body Choice" in w for w in res_legacy["warnings"]))

    def test_audit_warns_on_paper_local_numbering(self):
        ir_with_refs = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [
                    {
                        "question": "在走廊分配问题中，目标函数 (1) 统计哪些通信成本？",
                        "body": "在走廊分配问题中，位置约束 (2) 与 Constraint (2) 以及 Proposition 1 共同刻画了**紧邻无间隙排布**。",
                    }
                ],
            }
        )
        _, res = self._run(["ruby", AUDIT_RB, "--ir", ir_with_refs])
        self.assertTrue(res["ok"])
        self.assertEqual(res["issues"], [])
        self.assertTrue(any("paper-local numbering reference" in w and "目标函数 (1)" in w for w in res["warnings"]))
        self.assertTrue(
            any(
                "paper-local numbering reference" in w
                and "位置约束 (2)" in w
                and "Constraint (2)" in w
                and "Proposition 1" in w
                for w in res["warnings"]
            )
        )

        ir_clean = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [
                    {
                        "question": "在设施布局问题中，共 3 组线性不等式通过方式 (1) 刻画了什么？",
                        "body": "在设施布局问题中，这组线性不等式刻画了**同行设施的相对左右顺序**。",
                    }
                ],
            }
        )
        _, res_clean = self._run(["ruby", AUDIT_RB, "--ir", ir_clean])
        self.assertTrue(res_clean["ok"])
        self.assertEqual(res_clean["issues"], [])
        self.assertEqual(res_clean["warnings"], [])

    def test_audit_warns_on_unexplained_author_local_label(self):
        ir_unexplained = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [
                    {
                        "question": "在 CAP 模型 M1 中，为什么可以消去横坐标变量？",
                        "body": "在 CAP Formulation M1 中，模型通过代换**消去了中心横坐标变量**。",
                    }
                ],
            }
        )
        _, res = self._run(["ruby", AUDIT_RB, "--ir", ir_unexplained])
        self.assertTrue(res["ok"])
        self.assertEqual(res["issues"], [])
        self.assertTrue(any("author-coined local label" in w and "模型 M1" in w for w in res["warnings"]))
        self.assertTrue(any("author-coined local label" in w and "Formulation M1" in w for w in res["warnings"]))

        ir_explained = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [
                    {
                        "question": "在 CAP 模型 M1 中，为什么可以消去横坐标变量？",
                        "body": "在 CAP 模型 M1 中，模型通过代换**消去了中心横坐标变量**。[^1]\n\n[^1]: M1 为 Amaral (2012) 为其所提混合整数规划模型所取的简称。",
                    },
                    {
                        "body": "在自然语言处理中，BERT 模型与三种启发式方法（Heuristic Procedure）常用于**序列建模**。",
                    },
                ],
            }
        )
        _, res_ok = self._run(["ruby", AUDIT_RB, "--ir", ir_explained])
        self.assertTrue(res_ok["ok"])
        self.assertEqual(res_ok["issues"], [])
        self.assertEqual(res_ok["warnings"], [])

    # --- 3. write-atomic-cards.sh tests ---

    def test_write_mixed_qa_cloze_full_pipeline(self):
        ir = self._write_ir(
            {
                "sourceNoteId": f"marginnote4app://note/{SOURCE_NOTE_ID}/{SOURCE_TOPIC_ID}",
                "cards": [
                    {"question": "什么是模型？", "body": "模型是**学习和做出预测的部分**。"},
                    {"body": "系统用来学习的样例称为 **训练集**。"},
                ],
            }
        )
        _, res = self._run(["bash", WRITE_SH, "--ir", ir])
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertEqual(len(res["cards"]), 2)
        self.assertEqual(len(res["deckVerification"]), 2)
        modes = {v["mode"] for v in res["deckVerification"]}
        self.assertEqual(modes, {"custom_text", "automatic"})
        self.assertTrue(all(v["valid"] for v in res["deckVerification"]))
        self.assertEqual(len(res["inboxVerification"]), 2)
        self.assertTrue(all(v["valid"] and v["refNoteId"] for v in res["inboxVerification"]))
        self.assertEqual(res["sourceColorTransition"]["action"], "marked_orange")
        self.assertEqual(res["sourceColorTransition"]["afterColorIndex"], 8)
        self.assertTrue(res["sourceColorTransition"]["valid"])
        self.assertGreaterEqual(len(res["snapshots"]), 4)

        # Verify deck sync payload contained both question and non-question entries
        deck_posts = [b for m, p, b in self.state.requests if m == "POST" and p == f"/bridge/v1/decks/{DECK_ID}/cards"]
        self.assertEqual(len(deck_posts), 1)
        self.assertEqual(len(deck_posts[0]["cards"]), 2)
        self.assertIn("question", deck_posts[0]["cards"][0])
        self.assertNotIn("question", deck_posts[0]["cards"][1])

        # Verify copy-to-inbox happened before metadata orange transition
        post_paths = [p for m, p, _ in self.state.requests if m == "POST"]
        self.assertLess(post_paths.index("/bridge/v1/notes/copy"), post_paths.index("/bridge/v1/notes/metadata"))

    def test_write_split_choice_full_pipeline(self):
        question_front = (
            "Q: 关于逻辑回归的性质，下列说法正确的是？（**B**）\n\n"
            "A. 只用于回归\nB. 输出概率常用于分类\nC. 不能输出概率\nD. 名称决定任务"
        )
        declarative_back = "逻辑回归因输出**类别概率**而常用于**分类任务**。"
        ir = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [{"question": question_front, "body": declarative_back}],
            }
        )
        _, res = self._run(["bash", WRITE_SH, "--ir", ir])
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertEqual(res["deckVerification"][0]["mode"], "custom_text")
        self.assertTrue(res["deckVerification"][0]["checks"]["questionMatch"])
        self.assertTrue(res["inboxVerification"][0]["valid"])

        mindmap_note_id = res["cards"][0]["noteid"]
        inbox_ref_id = res["inboxVerification"][0]["refNoteId"]
        self.assertEqual(self.state.notes[mindmap_note_id]["texts"][0]["text"], declarative_back)
        self.assertEqual(self.state.notes[inbox_ref_id]["texts"][0]["text"], declarative_back)
        self.assertNotIn("Q:", self.state.notes[mindmap_note_id]["texts"][0]["text"])
        self.assertNotIn("解析：", self.state.notes[mindmap_note_id]["texts"][0]["text"])

    def test_write_pure_cloze_full_pipeline(self):
        ir = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [{"body": "系统用来学习的样例称为 **训练集**。"}],
            }
        )
        _, res = self._run(["bash", WRITE_SH, "--ir", ir])
        self.assertTrue(res["ok"])
        self.assertEqual(res["deckVerification"][0]["mode"], "automatic")
        self.assertTrue(res["deckVerification"][0]["valid"])
        self.assertTrue(res["inboxVerification"][0]["valid"])
        self.assertEqual(res["sourceColorTransition"]["action"], "marked_orange")

    def test_source_already_orange_or_non_yellow_skips_metadata_patch(self):
        self.state.notes[SOURCE_NOTE_ID]["metadata"]["colorIndex"] = 8
        ir = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [{"body": "系统用来学习的样例称为 **训练集**。"}],
            }
        )
        _, res_orange = self._run(["bash", WRITE_SH, "--ir", ir])
        self.assertEqual(res_orange["sourceColorTransition"]["action"], "already_orange")
        self.assertFalse(any(p == "/bridge/v1/notes/metadata" for _, p, _ in self.state.requests))

        self.setUp()
        self.state.notes[SOURCE_NOTE_ID]["metadata"]["colorIndex"] = 4
        _, res_yellow = self._run(["bash", WRITE_SH, "--ir", ir])
        self.assertEqual(res_yellow["sourceColorTransition"]["action"], "skipped_non_yellow")
        self.assertFalse(any(p == "/bridge/v1/notes/metadata" for _, p, _ in self.state.requests))

    def test_skip_flags(self):
        ir = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [{"body": "系统用来学习的样例称为 **训练集**。"}],
            }
        )
        _, res = self._run(
            ["bash", WRITE_SH, "--ir", ir, "--skip-review-deck", "--skip-inbox", "--skip-mark-orange"]
        )
        self.assertTrue(res["ok"])
        self.assertIsNone(res["reviewDeck"])
        self.assertIsNone(res["inboxTarget"])
        self.assertEqual(res["deckVerification"], [])
        self.assertEqual(res["inboxVerification"], [])
        self.assertEqual(res["sourceColorTransition"]["action"], "skipped")
        self.assertFalse(any(p == "/bridge/v1/notes/copy" for _, p, _ in self.state.requests))
        self.assertFalse(any(p == "/bridge/v1/notes/metadata" for _, p, _ in self.state.requests))

    def test_copy_failure_never_marks_source_orange(self):
        self.state.fail_copy_persisted = True
        ir = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [{"body": "系统用来学习的样例称为 **训练集**。"}],
            }
        )
        _, res = self._run(["bash", WRITE_SH, "--ir", ir], expect_ok=False)
        self.assertFalse(res["ok"])
        self.assertEqual(res["failedStep"], "copy-to-inbox")
        self.assertFalse(any(p == "/bridge/v1/notes/metadata" for _, p, _ in self.state.requests))
        self.assertEqual(self.state.notes[SOURCE_NOTE_ID]["metadata"]["colorIndex"], 0)

    def test_preflight_reference_source_notebook_mismatch(self):
        # Case 1: Mismatched year & title triggers blocker
        self.state.notes[SOURCE_NOTE_ID]["texts"][1]["text"] = (
            "- *Reference*：Amaral_2012_The corridor allocation problem \n"
            "- *Section*：Amaral_2012_The corridor allocation problem\n"
            "- *Topic*：Introduction"
        )
        self.state.notes[SOURCE_NOTE_ID]["reference"] = {
            "isReference": True,
            "sourceNotebook": {
                "topicid": "NB-ANJOS",
                "title": "Anjos；Vieira_2021_Mathematical_Optimization_Approach_for_Facility_Layout_on_Several_Rows #1",
            },
        }
        _, res_bad = self._run(["bash", PREFLIGHT_SH, "--note", SOURCE_NOTE_ID])
        note_bad = res_bad["notes"][0]
        self.assertFalse(note_bad["metadata"]["referenceMatchesSource"])
        self.assertEqual(
            note_bad["metadata"]["sourceNotebookTitle"],
            "Anjos；Vieira_2021_Mathematical_Optimization_Approach_for_Facility_Layout_on_Several_Rows #1",
        )
        self.assertTrue(any("放错子脑图" in b and "不一致" in b for b in note_bad["blockers"]))

        # Case 2: Matching reference & sourceNotebook (different punctuation) passes cleanly
        self.state.notes[SOURCE_NOTE_ID]["texts"][1]["text"] = (
            "- *Reference*：Anjos, Vieira_2021_Mathematical optimization approach for facility layout on several rows \n"
            "- *Section*：Anjos, Vieira_2021_Mathematical optimization approach for facility layout on several rows\n"
            "- *Topic*：Introduction"
        )
        _, res_ok = self._run(["bash", PREFLIGHT_SH, "--note", SOURCE_NOTE_ID])
        note_ok = res_ok["notes"][0]
        self.assertTrue(note_ok["metadata"]["referenceMatchesSource"])
        self.assertEqual(note_ok["blockers"], [])

    def test_preflight_excerpt_images_and_write_image_links_above_metadata(self):
        self.state.notes[SOURCE_NOTE_ID]["texts"] = [
            {"noteid": SOURCE_NOTE_ID, "index": 0, "excerpt": True, "text": "文字摘录正文。"},
            {"noteid": "IMG-SUB-1", "index": 1, "excerpt": True, "text": "Fig. 1 OCR 乱序文本"},
            {"index": 2, "excerpt": False, "text": META_COMMENT},
        ]
        self.state.notes[SOURCE_NOTE_ID]["parts"] = [
            {"kind": "text", "noteid": SOURCE_NOTE_ID, "index": 0, "excerpt": True},
            {
                "kind": "excerpt_image",
                "noteid": "IMG-SUB-1",
                "index": 1,
                "contentId": "sub-1-excerpt",
                "width": 1120,
                "height": 508,
                "ocrText": "Fig. 1 OCR 乱序文本",
            },
        ]

        _, pf = self._run(["bash", PREFLIGHT_SH, "--note", SOURCE_NOTE_ID])
        note_pf = pf["notes"][0]
        self.assertEqual(len(note_pf["excerptImages"]), 1)
        self.assertEqual(note_pf["excerptImages"][0]["noteid"], "IMG-SUB-1")
        self.assertTrue(note_pf["excerpts"][1].get("isImageOcr"))

        # Audit valid & invalid imageNoteIds
        valid_ir = {
            "sourceNoteId": SOURCE_NOTE_ID,
            "cards": [
                {
                    "question": "CAP 布局如何表示？",
                    "body": "CAP 布局可表示为**排列划分**。",
                    "imageNoteIds": ["IMG-SUB-1"],
                },
                {
                    "body": "运算符定义要求**充要划分**。",
                },
            ],
        }
        _, audit_data = self._run(["ruby", AUDIT_RB, "--ir", self._write_ir(valid_ir)])
        self.assertTrue(audit_data["ok"], audit_data)
        self.assertEqual(audit_data["imageCardCount"], 1)

        bad_ir = {
            "sourceNoteId": SOURCE_NOTE_ID,
            "cards": [{"body": "运算符定义要求**充要划分**。", "imageNoteIds": [""]}],
        }
        _, fail_data = self._run(["ruby", AUDIT_RB, "--ir", self._write_ir(bad_ir)], expect_ok=False)
        self.assertFalse(fail_data["ok"])

        # Write & verify image link comment is strictly above metadata comment
        _, write_res = self._run(["bash", WRITE_SH, "--ir", self._write_ir(valid_ir)])
        self.assertTrue(write_res["ok"])
        self.assertTrue(write_res["verified"])
        self.assertTrue(write_res["verification"][0]["checks"]["imagesAboveMetadata"])
        self.assertTrue(write_res["verification"][1]["checks"]["imagesAboveMetadata"])

        card1_id = write_res["cards"][0]["noteid"]
        card1_texts = self.state.notes[card1_id]["texts"]
        self.assertEqual(card1_texts[1]["text"], "marginnote4app://note/IMG-SUB-1")
        self.assertEqual(card1_texts[2]["text"], META_COMMENT)

    def test_per_card_skip_review_deck_end_to_end(self):
        ir = {
            "sourceNoteId": SOURCE_NOTE_ID,
            "cards": [
                {
                    "question": "[CAP] 如何消去横坐标变量？",
                    "body": "在走廊分配问题建模中，通过**相对位置线性约束**即可消去横坐标变量。",
                },
                {
                    "question": "[CAP] 查表级参数有哪些？",
                    "body": "该综述列出了**五类辅助参数**供查表参考。",
                    "skipReviewDeck": True,
                },
            ],
        }
        ir_path = self._write_ir(ir)
        _, audit_data = self._run(["ruby", AUDIT_RB, "--ir", ir_path])
        self.assertTrue(audit_data["ok"], audit_data)
        self.assertEqual(audit_data["deckSyncCount"], 1)
        self.assertEqual(audit_data["treeOnlyCount"], 1)
        self.assertEqual(audit_data["frontSyncCount"], 1)

        _, write_res = self._run(["bash", WRITE_SH, "--ir", ir_path])
        self.assertTrue(write_res["ok"], write_res)
        self.assertTrue(write_res["verified"])
        self.assertEqual(write_res["deckSyncCount"], 1)
        self.assertEqual(write_res["treeOnlyCount"], 1)
        self.assertEqual(len(write_res["cards"]), 2)
        self.assertEqual(len(write_res["deckVerification"]), 1)
        self.assertEqual(len(write_res["inboxVerification"]), 2)
        self.assertEqual(write_res["deckVerification"][0]["sourceNoteId"], write_res["cards"][0]["noteid"])

    def test_preflight_includes_sibling_color_index(self):
        self.state.notes["SIB-YELLOW"] = {
            "noteid": "SIB-YELLOW",
            "found": True,
            "topicid": SOURCE_TOPIC_ID,
            "title": "",
            "preview": "未蒸馏浅黄兄弟卡",
            "hidden": False,
            "flashcard": False,
            "metadata": {"colorIndex": 0, "fillIndex": 1},
            "sourceAnchor": {"bookmd5": BOOK_MD5, "page": 42, "hasExcerpt": True},
            "texts": [{"noteid": "SIB-YELLOW", "index": 0, "excerpt": True, "text": "浅黄兄弟卡"}],
            "reference": {"isReference": False},
        }
        self.state.notes["SIB-ORANGE"] = {
            "noteid": "SIB-ORANGE",
            "found": True,
            "topicid": SOURCE_TOPIC_ID,
            "title": "",
            "preview": "已蒸馏橙色兄弟卡",
            "hidden": False,
            "flashcard": False,
            "metadata": {"colorIndex": 8, "fillIndex": 1},
            "sourceAnchor": {"bookmd5": BOOK_MD5, "page": 43, "hasExcerpt": True},
            "texts": [{"noteid": "SIB-ORANGE", "index": 0, "excerpt": True, "text": "橙色兄弟卡"}],
            "reference": {"isReference": False},
        }
        self.state.tree_parents["SIB-YELLOW"] = (SOURCE_TOPIC_ID, None, "")
        self.state.tree_parents["SIB-ORANGE"] = (SOURCE_TOPIC_ID, None, "")

        _, pf = self._run(["bash", PREFLIGHT_SH, "--note", SOURCE_NOTE_ID])
        sibs = {s["noteid"]: s for s in pf["notes"][0]["treeContext"]["siblings"]}
        self.assertEqual(sibs["SIB-YELLOW"]["colorIndex"], 0)
        self.assertEqual(sibs["SIB-ORANGE"]["colorIndex"], 8)

    def test_patch_atomic_card_updates_body_and_custom_front(self):
        ir = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [
                    {"question": "旧问题？", "body": "旧背面包含**核心信息**。"},
                    {"body": "旧挖空包含 **局部术语**。"},
                ],
            }
        )
        _, write_res = self._run(["bash", WRITE_SH, "--ir", ir])
        self.assertTrue(write_res["ok"])
        qa_id = write_res["cards"][0]["noteid"]
        cloze_id = write_res["cards"][1]["noteid"]
        qa_front_id = write_res["deckVerification"][0]["cardNoteId"]
        snap_before = len(self.state.snapshots)

        patch_path = self._write_ir(
            {
                "patches": [
                    {
                        "noteId": f"marginnote4app://note/{qa_id}/{SOURCE_TOPIC_ID}",
                        "question": "新问题？",
                        "body": "新背面包含**更平实的核心信息**。",
                    },
                    {
                        "noteId": cloze_id,
                        "body": "新挖空包含 **更平实的表述**。",
                    },
                ]
            }
        )
        _, dry_res = self._run(["python3", PATCH_PY, "--patches", patch_path, "--dry-run"])
        self.assertTrue(dry_res["dryRun"])
        self.assertEqual(len(self.state.snapshots), snap_before)
        self.assertEqual(self.state.notes[qa_id]["texts"][0]["text"], "旧背面包含**核心信息**。")

        _, patch_res = self._run(["python3", PATCH_PY, "--patches", patch_path])
        self.assertTrue(patch_res["ok"])
        self.assertTrue(patch_res["verified"])
        self.assertEqual(len(patch_res["snapshots"]), 2)
        self.assertEqual(self.state.notes[qa_id]["texts"][0]["text"], "新背面包含**更平实的核心信息**。")
        self.assertEqual(self.state.notes[qa_front_id]["texts"][0]["text"], "新问题？")
        self.assertEqual(self.state.notes[cloze_id]["texts"][0]["text"], "新挖空包含 **更平实的表述**。")

    def test_pure_mindmap_note_preflight_render_and_write(self):
        pure_id = "NOTE-PURE-MINDMAP"
        self.state.notes[pure_id] = {
            "noteid": pure_id,
            "found": True,
            "topicid": SOURCE_TOPIC_ID,
            "title": "",
            "preview": "Pandas plot() 是内置绘图方法。",
            "hidden": False,
            "flashcard": False,
            "metadata": {"colorIndex": 0, "fillIndex": 1},
            "sourceAnchor": {"bookmd5": BOOK_MD5, "page": None, "hasExcerpt": False},
            "texts": [
                {"noteid": pure_id, "index": 0, "excerpt": False, "text": "Pandas plot() 是内置绘图方法，底层封装 Matplotlib。"},
                {"index": 1, "excerpt": False, "text": META_COMMENT},
            ],
            "reference": {"isReference": False},
        }
        self.state.tree_parents[pure_id] = (SOURCE_TOPIC_ID, None, "")

        # 1. preflight recognizes pure mindmap note without spurious anchor blocker
        pf_path = os.path.join(self.tmp_root, f"{uuid.uuid4().hex[:6]}-pf-pure.json")
        _, pf = self._run(["bash", PREFLIGHT_SH, "--note", pure_id, "--out", pf_path])
        self.assertTrue(pf["ok"])
        note_pf = pf["notes"][0]
        self.assertFalse(note_pf["anchorOk"])
        self.assertTrue(note_pf["isPureMindmapNote"])
        self.assertEqual(note_pf["writeMode"], "note_create")
        self.assertEqual(note_pf["blockers"], [])

        # 2. render-review-html auto-populates left pane from non-metadata comments
        draft_path = self._write_ir(
            {
                "title": "纯脑图卡测试",
                "scope": "2026 > 纯脑图",
                "promptVersion": "5.5",
                "sourceNoteId": pure_id,
                "coverage": [
                    {
                        "id": "cov-1",
                        "judgement": "plot() 底层封装 Matplotlib",
                        "evidenceRole": "当前摘录",
                        "cognitiveRole": "定义",
                        "disposition": "keep",
                        "targetCardIds": ["A"],
                        "reason": "核心定位",
                        "sources": [{"excerptIndex": 0, "quote": "底层封装 Matplotlib"}],
                    }
                ],
                "cards": [
                    {
                        "id": "A",
                        "title": "plot() 底层库",
                        "type": "qa",
                        "question": "Pandas 的 plot() 底层封装了哪个库？",
                        "body": "Pandas 的 `plot()` 底层默认封装了 **Matplotlib**。",
                        "evaluation": {"status": "通过", "reason": "清晰自足"},
                        "recommended": True,
                        "sources": [{"excerptIndex": 0, "quote": "底层封装 Matplotlib", "role": "当前摘录"}],
                    }
                ],
            },
            name="draft-pure.json",
        )
        html_path = os.path.join(self.tmp_root, f"{uuid.uuid4().hex[:6]}-review-pure.html")
        _, ren = self._run(["python3", RENDER_HTML_PY, "--preflight", pf_path, "--draft", draft_path, "--out", html_path])
        self.assertTrue(ren["ok"])
        self.assertEqual(ren["unmatchedQuotes"], [])
        self.assertEqual(ren["mechanicIssues"], [])
        self.assertEqual(ren["blockerCount"], 0)

        # 3. dry-run write-atomic-cards.sh succeeds with createMode == note_create
        ir_path = self._write_ir(
            {
                "sourceNoteId": pure_id,
                "cards": [
                    {
                        "question": "Pandas 的 `plot()` 底层封装了哪个库？",
                        "body": "Pandas 的 `plot()` 底层默认封装了 **Matplotlib**。",
                    },
                    {
                        "body": "Pandas 的 `plot()` 是内置 **绘图方法**。",
                    },
                ],
            },
            name="ir-pure.json",
        )
        _, dry = self._run(["bash", WRITE_SH, "--ir", ir_path, "--dry-run"])
        self.assertTrue(dry["ok"])
        self.assertEqual(dry["createMode"], "note_create")
        self.assertIsNone(dry["page"])

        # 4. real write via POST /notes/create + /text(markdown:true) + /comments + deck + inbox + orange
        _, res = self._run(["bash", WRITE_SH, "--ir", ir_path])
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertEqual(res["createMode"], "note_create")
        self.assertEqual(len(res["cards"]), 2)
        self.assertEqual(res["sourceColorTransition"]["action"], "marked_orange")
        self.assertTrue(res["sourceColorTransition"]["valid"])
        self.assertEqual(self.state.notes[pure_id]["metadata"]["colorIndex"], 8)

        post_paths = [p for m, p, _ in self.state.requests if m == "POST"]
        self.assertIn("/bridge/v1/notes/create", post_paths)
        self.assertNotIn("/bridge/v1/bundles/prepare", post_paths)
        text_reqs = [b for m, p, b in self.state.requests if m == "POST" and p.endswith("/text")]
        self.assertEqual(len(text_reqs), 2)
        self.assertTrue(all(r.get("markdown") is True for r in text_reqs))
        comment_reqs = [b for m, p, b in self.state.requests if m == "POST" and p.endswith("/comments")]
        self.assertEqual(len(comment_reqs), 2)
        self.assertTrue(all(r.get("format") == "markdown" for r in comment_reqs))

    def test_compact_preflight_v2_draft_and_finalize_pipeline(self):
        self.state.notes[SOURCE_NOTE_ID]["texts"][0]["text"] = (
            "相关系数仅衡量线性相关性（“随着x上升，y通常上升/下降”）。"
            "它可能会完全错过非线性关系。此外，这与斜率无关，例如身高换算单位后相关系数仍为1。"
        )
        # 1. preflight --compact writes full JSON to --out and prints compact JSON to stdout
        pf_path = os.path.join(self.tmp_root, f"{uuid.uuid4().hex[:6]}-pf-compact.json")
        _, compact_pf = self._run(["bash", PREFLIGHT_SH, "--note", SOURCE_NOTE_ID, "--out", pf_path, "--compact"])
        self.assertTrue(compact_pf["ok"])
        c_note = compact_pf["notes"][0]
        self.assertTrue(c_note["preflightOk"])
        self.assertNotIn("palette", c_note)
        self.assertNotIn("reviewDeck", c_note)
        self.assertEqual(len(c_note["texts"]), 1)
        with open(pf_path, encoding="utf-8") as fh:
            full_pf = json.load(fh)
        self.assertIn("palette", full_pf["notes"][0])
        self.assertIn("reviewDeck", full_pf["notes"][0])

        # 2. Compact v2 review-draft: no id/type/scope/excerpts/evaluation/recommended/keep-coverage,
        #    uses "start…end" range anchor + excluded shorthand
        draft_path = self._write_ir(
            {
                "sourceNoteId": SOURCE_NOTE_ID,
                "cards": [
                    {
                        "title": "相关系数仅衡量线性相关性",
                        "role": "边界",
                        "question": "标准相关系数在衡量变量关系时有何核心局限？",
                        "body": "标准相关系数**仅衡量线性相关性**，可能会**完全错过非线性关系**。",
                        "quotes": ["相关系数仅衡量线性相关性…完全错过非线性关系"],
                    },
                    {
                        "title": "相关系数与斜率无关",
                        "role": "性质",
                        "body": "标准相关系数与**斜率**无关，换算度量单位后相关系数仍为 **1**。",
                        "quotes": ["这与斜率无关…仍为1"],
                    },
                ],
                "excluded": [
                    {
                        "judgement": "身高单位换算具体举例",
                        "role": "背景",
                        "reason": "辅助示例不单独建卡",
                        "quotes": ["身高换算单位"],
                    }
                ],
            },
            name="draft-v2.json",
        )
        html_path = os.path.join(self.tmp_root, f"{uuid.uuid4().hex[:6]}-review-v2.html")
        _, ren = self._run(["python3", RENDER_HTML_PY, "--preflight", pf_path, "--draft", draft_path, "--out", html_path])
        self.assertTrue(ren["ok"])
        self.assertEqual(ren["cardCount"], 2)
        self.assertEqual(ren["typeCounts"], {"qa": 1, "choice": 0, "cloze": 1})
        self.assertEqual(ren["unmatchedQuotes"], [])
        self.assertEqual(ren["mechanicIssues"], [])
        with open(html_path, encoding="utf-8") as fh:
            html_txt = fh.read()
        self.assertIn("cov-A", html_txt)
        self.assertIn("cov-B", html_txt)
        self.assertIn("身高单位换算具体举例", html_txt)
        self.assertIn("p.42", html_txt)

        # 3. finalize-distill.sh handles needs_revision (exit 10) and empty_keep (exit 3)
        ir_out = os.path.join(self.tmp_root, f"{uuid.uuid4().hex[:6]}-ir.json")
        receipt_out = os.path.join(self.tmp_root, f"{uuid.uuid4().hex[:6]}-receipt.json")
        rev_proc, rev_res = self._run(
            [
                "bash",
                FINALIZE_SH,
                "--draft",
                draft_path,
                "--reply-text",
                "## 评审回执（需 AI 修订并重新生成 HTML）\n\n- **来源卡**：`" + SOURCE_NOTE_ID + "`\n  - 保留：A\n",
                "--ir-out",
                ir_out,
            ],
            expect_ok=False,
        )
        self.assertEqual(rev_proc.returncode, 10)
        self.assertEqual(rev_res["mode"], "needs_revision")

        # 4. finalize-distill.sh executes full default approval -> compact stdout + full receipt file
        _, fin = self._run(
            [
                "bash",
                FINALIZE_SH,
                "--draft",
                draft_path,
                "--reply-text",
                "采用默认",
                "--ir-out",
                ir_out,
                "--receipt-out",
                receipt_out,
            ]
        )
        self.assertTrue(fin["ok"])
        self.assertTrue(fin["verified"])
        self.assertEqual(fin["createMode"], "bundle")
        self.assertEqual(fin["keptCount"], 2)
        self.assertEqual(fin["verifiedCards"], 2)
        self.assertEqual(fin["deckVerified"], 2)
        self.assertEqual(fin["deckCustomCount"], 1)
        self.assertEqual(fin["deckAutoCount"], 1)
        self.assertEqual(fin["inboxVerified"], 2)
        self.assertTrue(os.path.isfile(receipt_out))
        with open(receipt_out, encoding="utf-8") as fh:
            full_receipt = json.load(fh)
        self.assertTrue(full_receipt["ok"])
        self.assertEqual(len(full_receipt["cards"]), 2)


class TestRenderReviewHtml(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="mn-distill-html-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _write_json(self, name, obj):
        path = os.path.join(self.tmp_dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False)
        return path

    def _run_render(self, draft_obj, preflight_obj=None, revision=1):
        draft_path = self._write_json("draft.json", draft_obj)
        html_out = os.path.join(self.tmp_dir, "review.html")
        cmd = ["python3", RENDER_HTML_PY, "--draft", draft_path, "--out", html_out, "--revision", str(revision)]
        if preflight_obj is not None:
            pf_path = self._write_json("preflight.json", preflight_obj)
            cmd.extend(["--preflight", pf_path])
        proc = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, msg=f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}")
        receipt = json.loads(proc.stdout)
        with open(html_out, "r", encoding="utf-8") as fh:
            html_text = fh.read()
        return receipt, html_text

    def _extract_payload(self, html_text):
        marker = '<script id="review-payload" type="application/json">'
        start = html_text.index(marker) + len(marker)
        end = html_text.index("</script>", start)
        return json.loads(html_text[start:end])

    def test_single_note_preflight_merge_overlapping_and_ocr(self):
        preflight = {
            "ok": True,
            "notes": [
                {
                    "noteid": SOURCE_NOTE_ID,
                    "found": True,
                    "studySetTitle": "2026",
                    "section": "第1章 > 监督学习",
                    "anchorOk": True,
                    "sourceAnchor": {"bookmd5": BOOK_MD5, "page": 12, "hasExcerpt": True},
                    "excerpts": [
                        {
                            "index": 0,
                            "text": "分类使用带标签样例预测类别；逻辑回归因输出类别概率而常用于分类。某历史年份仅作背景昀。",
                        }
                    ],
                    "metadata": {"complete": True},
                    "suspiciousChars": [{"char": "昀", "excerptIndex": 0, "snippet": "仅作背景昀。"}],
                    "palette": {"lightGreenOk": True, "orangeOk": True, "colorIndex1Hex": "#BEFFBE", "colorIndex8Hex": "#FF8000"},
                    "sourceColor": {"colorIndex": 0, "isLightYellow": True, "isOrange": False},
                    "reviewDeck": {"status": "unique", "deckId": DECK_ID, "title": "2026"},
                    "inboxTarget": {"status": "unique", "noteid": INBOX_NOTE_ID, "studySetTitle": "知识树", "title": "inbox"},
                    "blockers": [],
                }
            ],
        }
        draft = {
            "title": "监督学习基础",
            "scope": "第1章 > 监督学习",
            "groups": [
                {
                    "sourceNoteId": f"marginnote4app://note/{SOURCE_NOTE_ID}/{SOURCE_TOPIC_ID}",
                    "coverage": [
                        {
                            "id": "cov-excl",
                            "judgement": "历史年份背景",
                            "evidenceRole": "当前摘录",
                            "cognitiveRole": "背景",
                            "disposition": "exclude",
                            "targetCardIds": [],
                            "reason": "纯背景",
                            "sources": [{"excerptIndex": 0, "quote": "某历史年份仅作背景"}],
                        }
                    ],
                    "cards": [
                        {
                            "id": "A",
                            "title": "分类定义",
                            "type": "qa",
                            "question": "分类使用什么数据并预测什么？",
                            "body": "分类使用**带标签样例**预测**离散类别**。",
                            "evaluation": {"status": "通过", "reason": "清晰"},
                            "sources": [{"excerptIndex": 0, "quote": "分类使用带标签样例预测类别"}],
                        },
                        {
                            "id": "B",
                            "title": "逻辑回归定位",
                            "type": "cloze",
                            "body": "逻辑回归因输出 **类别概率** 而常用于分类。",
                            "evaluation": {"status": "通过", "reason": "准确"},
                            "sources": [
                                {"excerptIndex": 0, "quote": "带标签样例预测类别"},
                                {"excerptIndex": 0, "quote": "逻辑回归因输出类别概率而常用于分类"},
                            ],
                        },
                    ],
                }
            ],
        }
        receipt, html_text = self._run_render(draft, preflight)
        self.assertTrue(receipt["ok"])
        self.assertEqual(receipt["unmatchedQuotes"], [])
        self.assertEqual(receipt["mechanicIssues"], [])
        self.assertIn("原文摘录", html_text)
        self.assertIn("stage-pane", html_text)
        self.assertIn("review-console", html_text)

        payload = self._extract_payload(html_text)
        segs = payload["groups"][0]["excerpts"][0]["segments"]
        self.assertTrue(any(set(s["cardIds"]) == {"A", "B"} for s in segs))
        self.assertTrue(any("cov-excl" in s["covIds"] for s in segs))
        self.assertTrue(any(s["isOcr"] and s["text"] == "昀" for s in segs))

    def test_multi_note_batch(self):
        preflight = {
            "ok": True,
            "notes": [
                {"noteid": "N1", "found": True, "section": "节1", "excerpts": [{"index": 0, "text": "第一段原文内容。"}], "blockers": []},
                {"noteid": "N2", "found": True, "section": "节1", "excerpts": [{"index": 0, "text": "第二段原文内容。"}], "blockers": []},
            ],
        }
        draft = {
            "title": "批处理测试",
            "groups": [
                {
                    "sourceNoteId": "N1",
                    "cards": [{"id": "A", "type": "cloze", "body": "第一段 **原文内容**。", "sources": [{"excerptIndex": 0, "quote": "第一段原文内容"}]}],
                },
                {
                    "sourceNoteId": "N2",
                    "cards": [{"id": "A", "type": "cloze", "body": "第二段 **原文内容**。", "sources": [{"excerptIndex": 0, "quote": "第二段原文内容"}]}],
                },
            ],
        }
        receipt, html_text = self._run_render(draft, preflight)
        self.assertEqual(receipt["groupCount"], 2)
        self.assertEqual(receipt["cardCount"], 2)
        self.assertEqual(receipt["unmatchedQuotes"], [])
        payload = self._extract_payload(html_text)
        self.assertEqual(len(payload["groups"]), 2)
        self.assertIn("第一段原文内容。", payload["groups"][0]["excerpts"][0]["text"])
        self.assertIn("第二段原文内容。", payload["groups"][1]["excerpts"][0]["text"])
        self.assertIn("findNextUnreviewedGroupAndCard", html_text)
        self.assertIn("nextUnreviewedInGroup", html_text)

    def test_fuzzy_quote_match_and_unmatched_report(self):
        draft = {
            "sourceNoteId": "N1",
            "excerpts": [{"index": 0, "text": "模型   使用 “带标签” 样本—进行训练。"}],
            "cards": [
                {
                    "id": "A",
                    "type": "cloze",
                    "body": "模型使用 **带标签样本** 训练。",
                    "sources": [
                        {"excerptIndex": 0, "quote": '…使用 "带标签" 样本–进行训练…'},
                        {"excerptIndex": 0, "quote": "完全不存在于原文的句子"},
                    ],
                }
            ],
        }
        receipt, _ = self._run_render(draft)
        self.assertEqual(len(receipt["unmatchedQuotes"]), 1)
        self.assertEqual(receipt["unmatchedQuotes"][0]["quote"], "完全不存在于原文的句子")

    def test_mechanic_issues_and_blocker_autosynthesis(self):
        preflight = {
            "ok": True,
            "notes": [
                {
                    "noteid": "N1",
                    "found": True,
                    "excerpts": [{"index": 0, "text": "测试原文。"}],
                    "blockers": ["学习集「2026」缺少唯一同名复习卡组", "无法定位目标 Inbox 节点"],
                }
            ],
        }
        draft = {
            "sourceNoteId": "N1",
            "cards": [
                {
                    "id": "A",
                    "type": "choice",
                    "question": "Q: 测试题？（**B**）\n\nA. 一\nB. 二\nC. 三\nD. 四\n\n解析：正面泄密。",
                    "body": "缺少加粗的背面。",
                    "sources": [{"excerptIndex": 0, "quote": "测试原文"}],
                }
            ],
        }
        receipt, html_text = self._run_render(draft, preflight)
        self.assertGreaterEqual(len(receipt["mechanicIssues"]), 2)
        self.assertEqual(receipt["blockerCount"], 2)
        payload = self._extract_payload(html_text)
        self.assertEqual([b["id"] for b in payload["decisions"]["blockers"]], ["Q4", "Q5"])

    def test_xss_and_script_closing_safety(self):
        draft = {
            "title": '<script>alert("xss")</script> __PAYLOAD_JSON__ __REVISION__',
            "sourceNoteId": "N1",
            "excerpts": [{"index": 0, "text": "原文含 </script><!-- comment --> & \u2028 <script>alert(1)</script> 字符。"}],
            "cards": [
                {
                    "id": "A",
                    "type": "cloze",
                    "body": "注意 **</script><!-- x --><img onerror=alert(1)>** 的转义。",
                    "sources": [{"excerptIndex": 0, "quote": "原文含 </script>"}],
                }
            ],
        }
        receipt, html_text = self._run_render(draft)
        self.assertTrue(receipt["ok"])
        self.assertNotIn('<script>alert("xss")</script>', html_text)
        marker = '<script id="review-payload" type="application/json">'
        start = html_text.index(marker) + len(marker)
        end = html_text.index("</script>", start)
        raw_json = html_text[start:end]
        self.assertNotIn("<!--", raw_json)
        self.assertNotIn("</script>", raw_json)
        title_match = re.search(r"<title>(.*?)</title>", html_text, re.S)
        self.assertIsNotNone(title_match)
        self.assertIn("__PAYLOAD_JSON__", title_match.group(1))
        self.assertNotIn('"groups"', title_match.group(1))
        payload = self._extract_payload(html_text)
        self.assertIn("</script><!-- comment -->", payload["groups"][0]["excerpts"][0]["text"])

    def test_max_cards_duplicate_ids_and_preflight_precedence(self):
        preflight = {
            "ok": True,
            "notes": [
                {
                    "noteid": "N1",
                    "found": True,
                    "excerpts": [{"index": 0, "text": "权威预检原文。"}],
                    "blockers": [],
                }
            ],
        }
        cards = [
            {
                "id": "DUP" if i in (0, 1) else f"C{i}",
                "type": "cloze",
                "body": f"权威 **预检** 原文 {i}。",
                "sources": [{"excerptIndex": 0, "quote": "权威预检原文"}],
            }
            for i in range(21)
        ]
        draft = {
            "sourceNoteId": "N1",
            "excerpts": [{"index": 0, "text": "过时草稿原文。"}],
            "cards": cards,
        }
        receipt, html_text = self._run_render(draft, preflight)
        self.assertTrue(any("exceeds maximum 20" in issue for issue in receipt["mechanicIssues"]))
        self.assertTrue(any("duplicate card id" in issue for issue in receipt["mechanicIssues"]))
        payload = self._extract_payload(html_text)
        self.assertEqual(payload["groups"][0]["excerpts"][0]["text"], "权威预检原文。")

    def test_generated_js_syntax_and_dom_runtime(self):
        jsc = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc"
        if not os.path.exists(jsc):
            self.skipTest("JavaScriptCore jsc not available")

        preflight = {
            "ok": True,
            "notes": [
                {
                    "noteid": "N1",
                    "found": True,
                    "section": "第1章 > 测试",
                    "anchorOk": True,
                    "sourceAnchor": {"bookmd5": BOOK_MD5, "page": 10, "hasExcerpt": True},
                    "excerpts": [{"index": 0, "text": "分类使用带标签样例预测类别（输入 $x \\in \\mathbb{R}$）；回归预测数值目标。纯背景句。"}],
                    "metadata": {"complete": True},
                    "suspiciousChars": [],
                    "palette": {"lightGreenOk": True, "orangeOk": True, "colorIndex1Hex": "#BEFFBE", "colorIndex8Hex": "#FF8000"},
                    "sourceColor": {"colorIndex": 0, "isLightYellow": True, "isOrange": False},
                    "reviewDeck": {"status": "unique", "deckId": DECK_ID, "title": "2026"},
                    "inboxTarget": {"status": "unique", "noteid": INBOX_NOTE_ID, "studySetTitle": "知识树", "title": "inbox"},
                    "blockers": ["无法定位目标 Inbox 节点"],
                }
            ],
        }
        draft = {
            "title": "JSC 运行时测试",
            "scope": "第1章 > 测试",
            "groups": [
                {
                    "sourceNoteId": "N1",
                    "extraContext": [{"id": "ctx-1", "role": "相邻卡", "label": "父节点", "text": "监督学习"}],
                    "coverage": [
                        {
                            "id": "cov-1",
                            "judgement": "分类预测类别",
                            "evidenceRole": "当前摘录",
                            "cognitiveRole": "定义",
                            "disposition": "keep",
                            "targetCardIds": ["A"],
                            "reason": "核心定义",
                            "sources": [{"excerptIndex": 0, "quote": "分类使用带标签样例预测类别"}],
                        },
                        {
                            "id": "cov-2",
                            "judgement": "纯背景句（如 $t=1960$）",
                            "evidenceRole": "当前摘录",
                            "cognitiveRole": "背景",
                            "disposition": "exclude",
                            "targetCardIds": [],
                            "reason": "排除背景",
                            "sources": [{"excerptIndex": 0, "quote": "纯背景句"}],
                        },
                    ],
                    "cards": [
                        {
                            "id": "A",
                            "title": "分类定义",
                            "type": "qa",
                            "question": "分类预测什么？",
                            "body": "分类使用**带标签样例**预测**类别**（参考 `a*b*c`）[^1]。\n\n[^1]: 示例含 $$y=wx$$。",
                            "evaluation": {"status": "通过", "reason": "清晰"},
                            "sources": [{"excerptIndex": 0, "quote": "分类使用带标签样例预测类别"}],
                        },
                        {
                            "id": "B",
                            "title": "回归选择",
                            "type": "choice",
                            "question": "Q: 回归预测什么？（**B**）\n\nA. 类别\nB. 数值目标\nC. 聚类\nD. 动作",
                            "body": "回归预测**数值目标**。",
                            "evaluation": {"status": "通过", "reason": "清晰"},
                            "sources": [{"excerptIndex": 0, "quote": "回归预测数值目标"}],
                        },
                        {
                            "id": "C",
                            "title": "回归挖空",
                            "type": "cloze",
                            "body": "回归任务预测 **数值目标**。",
                            "evaluation": {"status": "通过", "reason": "清晰"},
                            "sources": [{"excerptIndex": 0, "quote": "回归预测数值目标"}],
                        },
                    ],
                }
            ],
        }
        receipt, html_text = self._run_render(draft, preflight)
        self.assertTrue(receipt["ok"])

        payload_marker = '<script id="review-payload" type="application/json">'
        p_start = html_text.index(payload_marker) + len(payload_marker)
        p_end = html_text.index("</script>", p_start)
        raw_payload_json = html_text[p_start:p_end]

        scripts = re.findall(r"<script>(.*?)</script>", html_text, re.S)
        self.assertEqual(len(scripts), 1)
        inline_js = scripts[0]

        js_path = os.path.join(self.tmp_dir, "inline.js")
        payload_path = os.path.join(self.tmp_dir, "payload.json")
        harness_path = os.path.join(self.tmp_dir, "harness.js")
        with open(js_path, "w", encoding="utf-8") as fh:
            fh.write(inline_js)
        with open(payload_path, "w", encoding="utf-8") as fh:
            fh.write(raw_payload_json)

        harness = f"""
var jsCode = readFile({json.dumps(js_path)});
var payloadText = readFile({json.dumps(payload_path)});
checkSyntax({json.dumps(js_path)});

function makeClassList() {{
  var set = {{}};
  return {{
    add: function (c) {{ set[c] = true; }},
    remove: function (c) {{ delete set[c]; }},
    toggle: function (c, force) {{
      if (force === undefined) {{
        if (set[c]) {{ delete set[c]; return false; }}
        set[c] = true; return true;
      }}
      if (force) {{ set[c] = true; return true; }}
      delete set[c]; return false;
    }},
    contains: function (c) {{ return !!set[c]; }}
  }};
}}

var allElements = [];
function MockEl(tag, id) {{
  this.tagName = (tag || "DIV").toUpperCase();
  this.id = id || "";
  this.textContent = "";
  this._innerHTML = "";
  this.value = "";
  this.style = {{ display: "" }};
  this.className = "";
  this.classList = makeClassList();
  this.attrs = {{}};
  this.children = [];
  this.listeners = {{}};
  this.scrollTop = 0;
  this.open = false;
  allElements.push(this);
}}
Object.defineProperty(MockEl.prototype, "innerHTML", {{
  get: function () {{ return this._innerHTML; }},
  set: function (v) {{
    this._innerHTML = String(v || "");
    if (this._innerHTML === "") this.children = [];
  }}
}});
MockEl.prototype.setAttribute = function (k, v) {{
  this.attrs[k] = String(v);
  if (k === "class") this.className = String(v);
}};
MockEl.prototype.getAttribute = function (k) {{
  return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
}};
MockEl.prototype.appendChild = function (ch) {{ this.children.push(ch); return ch; }};
MockEl.prototype.addEventListener = function (ev, fn) {{
  if (!this.listeners[ev]) this.listeners[ev] = [];
  this.listeners[ev].push(fn);
}};
MockEl.prototype.dispatch = function (ev, evObj) {{
  var self = this;
  (this.listeners[ev] || []).forEach(function (fn) {{ fn.call(self, evObj || {{ target: self, stopPropagation: function () {{}} }}); }});
}};
MockEl.prototype.querySelectorAll = function (sel) {{
  if (sel === "[data-edit]" || sel === "[data-act]") return [];
  if (sel === "tr.cov-row") return this.children;
  if (sel.indexOf("[") === 0 && sel.indexOf("]") === sel.length - 1) {{
    var attr = sel.slice(1, -1);
    return allElements.filter(function (el) {{ return el.getAttribute(attr) !== null; }});
  }}
  return [];
}};
MockEl.prototype.querySelector = function (sel) {{
  if (sel === "[data-promote-cov]" && this._innerHTML.indexOf("data-promote-cov=") !== -1) {{
    if (!this._promoteBtn) this._promoteBtn = new MockEl("button", "");
    return this._promoteBtn;
  }}
  var res = this.querySelectorAll(sel);
  return res.length ? res[0] : null;
}};
MockEl.prototype.closest = function () {{ return null; }};
MockEl.prototype.getBoundingClientRect = function () {{ return {{ left: 0, right: 100, top: 0, bottom: 100, width: 100, height: 100 }}; }};
MockEl.prototype.scrollIntoView = function () {{}};
MockEl.prototype.select = function () {{}};
MockEl.prototype.blur = function () {{}};

var ids = [
  "bottom-status", "btn-close-kbd", "btn-close-modal", "btn-copy-bottom",
  "btn-hl-all", "btn-hl-focus", "btn-kbd-help", "btn-modal-copy",
  "btn-mode-mask", "btn-mode-plain", "btn-preview-reply", "btn-toggle-pf-detail",
  "connector-svg", "decisions-card", "decisions-container", "global-alert",
  "group-tabs", "hdr-meta", "hdr-progress", "hdr-title", "kbd-modal",
  "preflight-detail", "reply-modal", "reply-textarea", "review-console",
  "review-payload", "revise-err", "seg-hl-wrap", "seg-mask-wrap",
  "source-content", "source-meta-tag", "source-pane", "stage-pane",
  "submit-status", "workspace"
];
var byId = {{}};
ids.forEach(function (id) {{ byId[id] = new MockEl("div", id); }});
byId["global-alert"].style.display = "none";
byId["review-payload"].textContent = payloadText;

var document = {{
  body: new MockEl("body", ""),
  getElementById: function (id) {{ return byId[id] || null; }},
  createElement: function (tag) {{ return new MockEl(tag, ""); }},
  querySelectorAll: function (sel) {{ return document.body.querySelectorAll(sel); }},
  querySelector: function (sel) {{ return document.body.querySelector(sel); }},
  addEventListener: function () {{}}
}};
var window = {{
  innerWidth: 1280,
  addEventListener: function () {{}}
}};
var navigator = {{}};
function requestAnimationFrame() {{ return 1; }}
function cancelAnimationFrame() {{}}

eval(jsCode);

if (byId["global-alert"].textContent.indexOf("页面渲染异常") !== -1) {{
  throw new Error("global-alert unexpected: " + byId["global-alert"].textContent);
}}
if (byId["global-alert"].textContent.indexOf("存在 1 项前置阻塞") === -1) {{
  throw new Error("global-alert missing expected blocker notice: " + byId["global-alert"].textContent);
}}
if (byId["hdr-title"].textContent !== "JSC 运行时测试") {{
  throw new Error("hdr-title mismatch: " + byId["hdr-title"].textContent);
}}
if (byId["source-content"].innerHTML.indexOf("分类使用带标签样例预测类别") === -1) {{
  throw new Error("source-content missing excerpt");
}}
if (byId["source-content"].innerHTML.indexOf('data-tex="x \\\\in \\\\mathbb{{R}}"') === -1) {{
  throw new Error("source-content missing inline single-dollar KaTeX");
}}
if (byId["stage-pane"].innerHTML.indexOf('class="fn-ref"') === -1 || byId["stage-pane"].innerHTML.indexOf('class="fn-block"') === -1 || byId["stage-pane"].innerHTML.indexOf('data-tex="y=wx"') === -1) {{
  throw new Error("Card A missing rendered footnote or KaTeX");
}}
if (byId["decisions-card"].style.display !== "") {{
  throw new Error("decisions-card should be visible when blockers exist");
}}
if (byId["decisions-container"].innerHTML.indexOf("Q4") === -1) {{
  throw new Error("decisions-container missing blocker Q4");
}}
if (/Q[123]|评审决策/.test(byId["decisions-container"].innerHTML)) {{
  throw new Error("decisions-container must not render Q1-Q3 or 评审决策");
}}
if (byId["bottom-status"].textContent.indexOf("保留") === -1 && byId["bottom-status"].textContent.indexOf("待审") === -1) {{
  throw new Error("bottom-status mismatch: " + byId["bottom-status"].textContent);
}}
byId["btn-preview-reply"].dispatch("click");
if (byId["reply-textarea"].value !== "采用默认") {{
  throw new Error("preview reply mismatch: " + byId["reply-textarea"].value);
}}
print("JSC_RUNTIME_OK");
"""
        with open(harness_path, "w", encoding="utf-8") as fh:
            fh.write(harness)

        proc = subprocess.run([jsc, harness_path], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        self.assertIn("JSC_RUNTIME_OK", proc.stdout)

        # Verify decisions-card stays hidden when blockers == []
        preflight_no_blocker = json.loads(json.dumps(preflight))
        preflight_no_blocker["notes"][0]["blockers"] = []
        receipt_nb, html_nb = self._run_render(draft, preflight_no_blocker)
        self.assertEqual(receipt_nb["blockerCount"], 0)
        p_start_nb = html_nb.index(payload_marker) + len(payload_marker)
        p_end_nb = html_nb.index("</script>", p_start_nb)
        payload_nb_path = os.path.join(self.tmp_dir, "payload_nb.json")
        with open(payload_nb_path, "w", encoding="utf-8") as fh:
            fh.write(html_nb[p_start_nb:p_end_nb])
        harness_nb_path = os.path.join(self.tmp_dir, "harness_nb.js")
        harness_nb = harness.replace(json.dumps(payload_path), json.dumps(payload_nb_path)).replace(
            'if (byId["global-alert"].textContent.indexOf("存在 1 项前置阻塞") === -1)',
            'if (byId["global-alert"].style.display !== "none")',
        ).replace(
            'if (byId["decisions-card"].style.display !== "")',
            'if (byId["decisions-card"].style.display !== "none")',
        ).replace(
            'if (byId["decisions-container"].innerHTML.indexOf("Q4") === -1)',
            'if (byId["decisions-container"].innerHTML !== "")',
        )
        with open(harness_nb_path, "w", encoding="utf-8") as fh:
            fh.write(harness_nb)
        proc_nb = subprocess.run([jsc, harness_nb_path], capture_output=True, text=True)
        self.assertEqual(proc_nb.returncode, 0, msg=f"STDOUT:\n{proc_nb.stdout}\nSTDERR:\n{proc_nb.stderr}")
        self.assertIn("JSC_RUNTIME_OK", proc_nb.stdout)

    def test_standalone_shorthand_without_preflight(self):
        draft = {
            "sourceNoteId": "STANDALONE-1",
            "excerpts": [{"index": 0, "text": "独立运行无需 preflight。"}],
            "cards": [{"id": "A", "type": "cloze", "body": "独立运行 **无需 preflight**。", "sources": [{"excerptIndex": 0, "quote": "独立运行无需 preflight"}]}],
        }
        receipt, _ = self._run_render(draft, preflight_obj=None, revision=2)
        self.assertTrue(receipt["ok"])
        self.assertEqual(receipt["revision"], 2)
        self.assertEqual(receipt["groupCount"], 1)
        self.assertEqual(receipt["unmatchedQuotes"], [])

    def test_render_warns_on_paper_local_numbering(self):
        draft = {
            "sourceNoteId": "STANDALONE-LOCAL-REF",
            "excerpts": [{"index": 0, "text": "位置约束 (2) 隐含无间隙排布。"}],
            "cards": [
                {
                    "id": "A",
                    "type": "qa",
                    "question": "目标函数 (1) 的含义是什么？",
                    "body": "位置约束 (2) 隐含**无间隙排布**。",
                    "sources": [{"excerptIndex": 0, "quote": "位置约束 (2) 隐含无间隙排布"}],
                }
            ],
        }
        receipt, _ = self._run_render(draft, preflight_obj=None)
        self.assertTrue(receipt["ok"])
        self.assertEqual(receipt["mechanicIssues"], [])
        self.assertTrue(any("paper-local numbering reference" in w and "位置约束 (2)" in w for w in receipt["mechanicWarnings"]))
        self.assertTrue(any("paper-local numbering reference" in w and "目标函数 (1)" in w for w in receipt["mechanicWarnings"]))

    def test_audit_and_render_mechanic_parity(self):
        cases = [
            {
                "name": "valid_qa",
                "type": "qa",
                "question": "分类任务的目标是什么？",
                "body": "分类任务用于预测**离散类别**。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": None,
            },
            {
                "name": "valid_cloze",
                "type": "cloze",
                "body": "回归任务预测 **连续数值**。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": None,
            },
            {
                "name": "choice_front_leak",
                "type": "choice",
                "question": "Q: 哪个正确？（**B**）\n\nA. 甲\nB. 乙\nC. 丙\nD. 丁\n\n解析：泄密",
                "body": "正确结论是**乙**。",
                "expect_ok": False,
                "issue_kw": "解析",
                "warn_kw": None,
            },
            {
                "name": "paren_math",
                "type": "cloze",
                "body": "公式为 \\(x+1\\) 的**核心项**。",
                "expect_ok": False,
                "issue_kw": "math delimiters",
                "warn_kw": None,
            },
            {
                "name": "cloze_c1_syntax",
                "type": "cloze",
                "body": "使用了 {{c1::不支持语法}}。",
                "expect_ok": False,
                "issue_kw": "{{cN::",
                "warn_kw": None,
            },
            {
                "name": "paper_local_numbering",
                "type": "cloze",
                "body": "位置约束 (2) 隐含**无间隙排布**。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": "paper-local numbering reference",
            },
            {
                "name": "unexplained_author_label",
                "type": "cloze",
                "body": "在模型 M1 中，系统**消去了横坐标**。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": "author-coined local label",
            },
            {
                "name": "explained_author_label",
                "type": "qa",
                "question": "[CAP] 模型 M1 消去了什么变量？",
                "body": "在模型 M1 中，系统**消去了横坐标**。[^1]\n\n[^1]: M1 为 Amaral (2012) 简称。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": None,
            },
            {
                "name": "cloze_with_footnote",
                "type": "cloze",
                "body": "在模型 M1 中，系统**消去了横坐标**。[^1]\n\n[^1]: M1 为 Amaral (2012) 简称。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": "Cloze contains footnote definitions",
            },
            {
                "name": "cloze_long_main",
                "type": "cloze",
                "body": (
                    "在混流或多品种节拍装配线平衡问题中，当系统不允许各工作站仅按照所有工件的每周期平均作业量来满足统一节拍时间，而是严格要求每个单一产品型号都在各工站单独满足节拍时间限制时，分类体系中应采用 **逐型号节拍** 约束。"
                ),
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": "Cloze main sentence is long",
            },
            {
                "name": "cloze_long_blank",
                "type": "cloze",
                "body": "在节拍装配线中，可行平衡方案要求 **任意工作站内所有被分配任务的加工时间之和不得超过固定节拍时间**。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": "Cloze contains a long blank",
            },
            {
                "name": "qa_multi_question",
                "type": "qa",
                "question": "可行平衡方案满足哪两项约束？为什么工站时间不能超过节拍？",
                "body": "可行平衡方案须满足**全任务分配与优先顺序**且工站时间不超过节拍。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": "multiple question marks",
            },
            {
                "name": "qa_set_enum",
                "type": "qa",
                "question": "[装配设计] 初步设计阶段需确定哪五项关键决策变量？",
                "body": "初步设计阶段需确定**布局配置与节拍等五项决策变量**。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": "multi-item set/enumeration",
            },
            {
                "name": "qa_compound_dims",
                "type": "qa",
                "question": "[ALB] 确定性、随机与动态任务时间分别适用于什么条件？",
                "body": "三类任务时间假设按方差与变化特征**分别对应不同稳定边界**。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": "asks multiple dimensions",
            },
            {
                "name": "qa_long_question",
                "type": "qa",
                "question": "在 Boysen 等（2007）提出的广义装配线平衡问题分类体系以及附加线体配置决策框架之中，当生产线在工作站间引入有限容量缓冲区时核心优化目标是什么？",
                "body": "引入缓冲区时须同步决定**缓冲位置与容量规模**。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": "QA question is long",
            },
            {
                "name": "qa_many_bold_spans",
                "type": "qa",
                "question": "[ALB] 哪些维度会影响平衡模型？",
                "body": "平衡模型同时受**产品结构**、**工位拓扑**、**节拍控制**与**分配约束**影响。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": "bold spans",
            },
            {
                "name": "qa_long_bold_chars",
                "type": "qa",
                "question": "[ALB] 混流装配线的核心特征是什么？",
                "body": "混流装配线是指**在同一条装配线上以任意交错顺序连续生产多种同系列不同型号产品并且由于各型号单站作业时间差异显著而必须联合求解型号投产排序问题的生产组织方式**。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": "QA back bold core text is long",
            },
            {
                "name": "choice_long_front",
                "type": "choice",
                "question": (
                    "Q: 在广义装配线平衡问题的平滑目标函数中，关于水平平衡与垂直平衡的定义及适用场景差异，下列哪一项表述最为准确且完整？（**B**）\n\n"
                    "A. 水平平衡指在整条装配线的全部工作站之间均匀分配各站的总作业时间负荷，从而尽量减少瓶颈工站与空闲工站之间的时间差\n"
                    "B. 水平平衡针对混流装配线中同一工作站在不同产品型号之间的作业时间波动进行平滑，垂直平衡则在整条线的各工作站之间均衡负荷\n"
                    "C. 水平平衡仅适用于单品种固定节拍装配线，而垂直平衡仅适用于存在随机作业时间波动的混流异步非定拍装配线场景\n"
                    "D. 水平平衡与垂直平衡在数学形式上完全等价，均只通过最小化各工作站总负荷方差实现平滑目标"
                ),
                "body": "水平平衡平滑**同站跨型号时间波动**，垂直平衡均衡**整线跨工站负荷**。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": "Choice front is long",
            },
            {
                "name": "inverted_tail_cause",
                "type": "cloze",
                "body": "模型引入了**高维空间映射**，这也是求解时间显著增加的原因。",
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": "inverted tail-cause phrasing",
            },
            {
                "name": "long_prose_sentence",
                "type": "cloze",
                "body": (
                    "在传统离散模型中由于求解器必须同时枚举所有设施的二维坐标变量并反复检查任意两个设施在水平和垂直方向上是否满足不重叠的整数规划线性化约束，"
                    "因此当设施规模超过十个之后其分支定界搜索树的节点数呈指数级膨胀并最终导致**精确求解时间急剧恶化与内存占用超出常规硬件上限**。"
                ),
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": "long single prose sentence",
            },
            {
                "name": "numbered_causal_steps",
                "type": "qa",
                "question": "为什么传统离散模型在设施规模增大时求解变慢？",
                "body": (
                    "传统离散模型在大规模场景下会因**分支定界树指数膨胀**而求解变慢：\n"
                    "1. 模型需枚举全部设施的二维坐标变量；\n"
                    "2. 任意两设施均需附加水平与垂直防重叠约束，引入大量松弛对称解；\n"
                    "3. 整数松弛下界变松，导致搜索树剪枝效率大幅下降。"
                ),
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": None,
            },
            {
                "name": "long_math_not_flagged",
                "type": "cloze",
                "body": (
                    "该线性不等式通过 "
                    "$\\sum_{i \\in F} \\sum_{j \\in F} (x_{ij}^+ + x_{ij}^- + y_{ij}^+ + y_{ij}^-) \\le M \\cdot (1 - z_{ijk} + w_{ijk}) + \\alpha_{ijk}$ "
                    "约束了**设施间距上界**。"
                ),
                "expect_ok": True,
                "issue_kw": None,
                "warn_kw": None,
            },
        ]

        for case in cases:
            with self.subTest(case=case["name"]):
                ir_card = {"body": case["body"]}
                draft_card = {"id": "A", "type": case["type"], "body": case["body"]}
                if "question" in case:
                    ir_card["question"] = case["question"]
                    draft_card["question"] = case["question"]

                ir_path = self._write_json(f"ir_{case['name']}.json", {"sourceNoteId": SOURCE_NOTE_ID, "cards": [ir_card]})
                proc = subprocess.run(["ruby", AUDIT_RB, "--ir", ir_path], capture_output=True, text=True)
                audit_res = json.loads(proc.stdout)

                draft = {
                    "sourceNoteId": "PARITY-1",
                    "excerpts": [{"index": 0, "text": "测试摘录"}],
                    "cards": [draft_card],
                }
                render_res, _ = self._run_render(draft, preflight_obj=None)

                self.assertEqual(audit_res["ok"], case["expect_ok"])
                self.assertEqual(len(render_res["mechanicIssues"]) == 0, case["expect_ok"])

                if case["issue_kw"]:
                    self.assertTrue(any(case["issue_kw"] in x for x in audit_res["issues"]))
                    self.assertTrue(any(case["issue_kw"] in x for x in render_res["mechanicIssues"]))
                else:
                    self.assertEqual(audit_res["issues"], [])
                    self.assertEqual(render_res["mechanicIssues"], [])

                if case["warn_kw"]:
                    self.assertTrue(any(case["warn_kw"] in x for x in audit_res["warnings"]))
                    self.assertTrue(any(case["warn_kw"] in x for x in render_res["mechanicWarnings"]))
                else:
                    self.assertEqual(audit_res["warnings"], [])
                    self.assertEqual(render_res["mechanicWarnings"], [])

    def test_multi_group_space_navigation_state_machine(self):
        import shutil
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node is not installed")

        draft = {
            "title": "多组跳转测试",
            "groups": [
                {
                    "sourceNoteId": "G1",
                    "excerpts": [{"index": 0, "text": "组1原文。"}],
                    "cards": [{"id": "A", "type": "cloze", "body": "组1 **卡A**。"}],
                },
                {
                    "sourceNoteId": "G2",
                    "excerpts": [{"index": 0, "text": "组2原文。"}],
                    "cards": [
                        {"id": "A", "type": "cloze", "body": "组2 **卡A**。"},
                        {"id": "B", "type": "cloze", "body": "组2 **卡B**。"},
                    ],
                },
                {
                    "sourceNoteId": "G3",
                    "excerpts": [{"index": 0, "text": "组3原文。"}],
                    "cards": [{"id": "A", "type": "cloze", "body": "组3 **卡A**。"}],
                },
            ],
        }
        receipt, html_text = self._run_render(draft, preflight_obj=None)
        self.assertTrue(receipt["ok"])
        payload = self._extract_payload(html_text)

        # Extract navigation functions from the rendered HTML script
        start_marker = "    function activeGroup() {"
        end_marker = "    function renderHeader() {"
        self.assertIn(start_marker, html_text)
        self.assertIn(end_marker, html_text)
        block1 = html_text.split(start_marker, 1)[1].split(end_marker, 1)[0]

        nav_start = "    function nextUnreviewedInGroup(g, fromIdx) {"
        nav_end = "    function markReviseCurrent() {"
        self.assertIn(nav_start, html_text)
        self.assertIn(nav_end, html_text)
        block2 = html_text.split(nav_start, 1)[1].split(nav_end, 1)[0]

        js_test = f"""
const assert = require('assert');
const PAYLOAD = {json.dumps(payload, ensure_ascii=False)};
const state = {{
  activeGroupIdx: 0,
  activeCardIdx: 0,
  stage: 1,
  stage2Flipped: false,
  reviewCompleted: false,
  reviseReasonMissing: false,
  cardStates: {{}}
}};
PAYLOAD.groups.forEach((g) => {{
  g.cards.forEach((c) => {{
    state.cardStates[g.index + "::" + c.id] = {{ status: "keep", reviewed: false, propPassed: false, editing: false }};
  }});
}});
let renderAllCalls = 0;
function renderAll() {{ renderAllCalls++; }}
function renderHeader() {{}}
function renderStagePane() {{}}
function renderReviewConsole() {{}}
function updateSourceHighlights() {{}}
function renderBottomStatus() {{}}
function scrollSourceToCard() {{}}
let submitted = false;
function finishAndSubmitReview() {{ submitted = true; }}

{start_marker}
{block1}
{nav_start}
{block2}

// Step through Group 0 (1 card): stage 1 -> stage 2 -> jump to Group 1 card 0
confirmCurrentAndAdvance();
assert.strictEqual(state.activeGroupIdx, 0);
assert.strictEqual(state.stage, 2);

confirmCurrentAndAdvance();
assert.strictEqual(state.activeGroupIdx, 1, "Space should jump from Group 0 to Group 1");
assert.strictEqual(state.activeCardIdx, 0);
assert.strictEqual(state.stage, 1);
assert.strictEqual(renderAllCalls, 1);

// Step through Group 1 card 0 -> card 1
confirmCurrentAndAdvance();
confirmCurrentAndAdvance();
assert.strictEqual(state.activeGroupIdx, 1);
assert.strictEqual(state.activeCardIdx, 1);

// Step through Group 1 card 1 -> jump to Group 2 card 0
confirmCurrentAndAdvance();
confirmCurrentAndAdvance();
assert.strictEqual(state.activeGroupIdx, 2, "Space should jump from Group 1 to Group 2");
assert.strictEqual(state.activeCardIdx, 0);
assert.strictEqual(renderAllCalls, 2);

// Step through Group 2 card 0 -> reviewCompleted
confirmCurrentAndAdvance();
confirmCurrentAndAdvance();
assert.strictEqual(state.reviewCompleted, true);
confirmCurrentAndAdvance();
assert.strictEqual(submitted, true);

// Test stepBackward / stepForward across group boundary
state.reviewCompleted = false;
state.activeGroupIdx = 1;
state.activeCardIdx = 0;
state.stage = 1;
stepBackward();
assert.strictEqual(state.activeGroupIdx, 0);
assert.strictEqual(state.activeCardIdx, 0);
stepForward();
assert.strictEqual(state.activeGroupIdx, 1);
assert.strictEqual(state.activeCardIdx, 0);
console.log("JS_NAV_OK");
"""
        proc = subprocess.run([node_bin, "-e", js_test], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, msg=f"stderr: {proc.stderr}\nstdout: {proc.stdout}")
        self.assertIn("JS_NAV_OK", proc.stdout)

    def test_batch_groups_audit_ir(self):
        batch_ir = {
            "groups": [
                {
                    "sourceNoteId": "11111111-1111-4111-8111-111111111111",
                    "cards": [{"body": "在测试场景中，第一组卡片覆盖 **核心事实一**。"}],
                },
                {
                    "sourceNoteId": "22222222-2222-4222-8222-222222222222",
                    "cards": [
                        {
                            "question": "在测试场景中，第二组问答考查什么？",
                            "body": "在测试场景中，第二组问答考查 **核心事实二**。",
                        }
                    ],
                },
            ]
        }
        ir_path = self._write_json("batch_ir.json", batch_ir)
        proc = subprocess.run(["ruby", AUDIT_RB, "--ir", ir_path], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        res = json.loads(proc.stdout)
        self.assertTrue(res["ok"])
        self.assertTrue(res["batch"])
        self.assertEqual(res["groupCount"], 2)
        self.assertEqual(res["cardCount"], 2)
        self.assertEqual(res["deckSyncCount"], 2)
        self.assertEqual(res["frontSyncCount"], 1)

    def test_apply_review_reply_modes(self):
        draft_single = {
            "sourceNoteId": f"marginnote4app://note/{SOURCE_NOTE_ID}",
            "cards": [
                {
                    "id": "A",
                    "type": "qa",
                    "question": "原问题？",
                    "body": "原答案包含 **核心信息A**。",
                    "imageNoteIds": ["IMG-1"],
                    "recommended": True,
                },
                {
                    "id": "B",
                    "type": "cloze",
                    "question": "不应进入 IR 的字段",
                    "body": "挖空卡包含 **核心信息B**。",
                    "recommended": True,
                },
                {
                    "id": "C",
                    "type": "cloze",
                    "body": "默认不推荐的 **候选C**。",
                    "recommended": False,
                },
            ],
        }
        draft_path = self._write_json("reply_draft.json", draft_single)

        # 1. 采用默认 -> keeps A & B, drops C, preserves imageNoteIds, omits cloze question, passes audit
        out_default = os.path.join(self.tmp_dir, "cards_default.json")
        p1 = subprocess.run(
            ["python3", APPLY_REPLY_PY, "--draft", draft_path, "--reply-text", "采用默认", "--out", out_default],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p1.returncode, 0, msg=p1.stderr or p1.stdout)
        ir1 = json.loads(open(out_default, encoding="utf-8").read())
        self.assertEqual(ir1["sourceNoteId"], SOURCE_NOTE_ID)
        self.assertEqual(len(ir1["cards"]), 2)
        self.assertEqual(ir1["cards"][0]["imageNoteIds"], ["IMG-1"])
        self.assertNotIn("question", ir1["cards"][1])
        audit1 = subprocess.run(["ruby", AUDIT_RB, "--ir", out_default], capture_output=True, text=True)
        self.assertEqual(audit1.returncode, 0, msg=audit1.stdout)

        # 2. Finalized reply with inline edit + blocker skip flags
        finalized_reply = f"""## 评审回执（定稿，可直接校验写入）

- **来源卡**：`{SOURCE_NOTE_ID}`
  - 保留：A, C
  - 舍弃：B

### 候选 A（人工定稿）
question:
```text
修订后的问题？
```
body:
```text
修订后的答案包含 **最新核心信息**。
```

### 阻塞项决议
- **Q4（缺少同名复习卡组）**：显式跳过复习卡组同步（--skip-review-deck，仅 Cloze/单正文卡适用）
- **Q5（Inbox 挂载目标缺失）**：显式跳过 Inbox 挂载（--skip-inbox）
"""
        out_final = os.path.join(self.tmp_dir, "cards_final.json")
        p2 = subprocess.run(
            ["python3", APPLY_REPLY_PY, "--draft", draft_path, "--reply-text", finalized_reply, "--out", out_final],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p2.returncode, 0, msg=p2.stderr or p2.stdout)
        ir2 = json.loads(open(out_final, encoding="utf-8").read())
        self.assertEqual(ir2["cards"][0]["question"], "修订后的问题？")
        self.assertEqual(ir2["cards"][0]["body"], "修订后的答案包含 **最新核心信息**。")
        self.assertTrue(ir2["skipReviewDeck"])
        self.assertTrue(ir2["skipInbox"])

        # 3. Blocker resolution requiring pause -> exit 10, no file written
        paused_reply = f"""## 评审回执（定稿，可直接校验写入）

- **来源卡**：`{SOURCE_NOTE_ID}`
  - 保留：A

### 阻塞项决议
- **Q4（放错子脑图）**：暂停写入，先将源卡迁移至正确子脑图并整改 Reference / Section
"""
        out_paused = os.path.join(self.tmp_dir, "cards_paused.json")
        p3 = subprocess.run(
            ["python3", APPLY_REPLY_PY, "--draft", draft_path, "--reply-text", paused_reply, "--out", out_paused],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p3.returncode, 10)
        self.assertFalse(os.path.exists(out_paused))

        # 4. Needs AI revision -> exit 10, no file written
        rev_reply = f"""## 评审回执（需 AI 修订并重新生成 HTML）

- **来源卡**：`{SOURCE_NOTE_ID}`
  - 保留：A
  - 需 AI 改写：
    - B（改命题）：请拆成两步说明
"""
        out_rev = os.path.join(self.tmp_dir, "cards_rev.json")
        p4 = subprocess.run(
            ["python3", APPLY_REPLY_PY, "--draft", draft_path, "--reply-text", rev_reply, "--out", out_rev],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p4.returncode, 10)
        self.assertFalse(os.path.exists(out_rev))

        # 5. Per-card skipReviewDeck ("仅入知识树") in finalized reply
        tree_only_reply = f"""## 评审回执（定稿，可直接校验写入）

- **来源卡**：`{SOURCE_NOTE_ID}`
  - 保留：A, B
  - 仅入知识树（不同步复习卡组）：B
"""
        out_tree = os.path.join(self.tmp_dir, "cards_tree_only.json")
        p_tree = subprocess.run(
            ["python3", APPLY_REPLY_PY, "--draft", draft_path, "--reply-text", tree_only_reply, "--out", out_tree],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p_tree.returncode, 0, msg=p_tree.stderr or p_tree.stdout)
        tree_receipt = json.loads(p_tree.stdout)
        self.assertEqual(tree_receipt["treeOnlyCount"], 1)
        with open(out_tree, encoding="utf-8") as fh:
            ir_tree = json.load(fh)
        self.assertNotIn("skipReviewDeck", ir_tree["cards"][0])
        self.assertTrue(ir_tree["cards"][1]["skipReviewDeck"])

        # 6. Empty keep -> exit 3, no file written
        empty_reply = f"""## 评审回执（定稿，可直接校验写入）

- **来源卡**：`{SOURCE_NOTE_ID}`
  - 保留：无
  - 舍弃：A, B, C
"""
        out_empty = os.path.join(self.tmp_dir, "cards_empty.json")
        p5 = subprocess.run(
            ["python3", APPLY_REPLY_PY, "--draft", draft_path, "--reply-text", empty_reply, "--out", out_empty],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p5.returncode, 3)
        self.assertFalse(os.path.exists(out_empty))


class BuildReviewPacketTests(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="mn_distill_packet_")

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _run_packet(self, preflight, draft, pages=None):
        pf_path = os.path.join(self.tmp_dir, "preflight.json")
        dr_path = os.path.join(self.tmp_dir, "draft.json")
        out_path = os.path.join(self.tmp_dir, "packet.md")
        with open(pf_path, "w", encoding="utf-8") as fh:
            json.dump(preflight, fh, ensure_ascii=False)
        with open(dr_path, "w", encoding="utf-8") as fh:
            json.dump(draft, fh, ensure_ascii=False)
        cmd = ["python3", BUILD_PACKET_PY, "--preflight", pf_path, "--draft", dr_path, "--out", out_path]
        if pages is not None:
            pg_path = os.path.join(self.tmp_dir, "pages.json")
            with open(pg_path, "w", encoding="utf-8") as fh:
                json.dump(pages, fh, ensure_ascii=False)
            cmd.extend(["--pages", pg_path])
        proc = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        receipt = json.loads(proc.stdout)
        with open(out_path, encoding="utf-8") as fh:
            packet_md = fh.read()
        return receipt, packet_md

    def test_probes_catch_cross_card_leak_unexpanded_acronym_and_parens(self):
        excerpt = (
            "In mixed-model production, setup times between models could be reduced sufficiently enough "
            "to be ignored, so that intermixed model sequences can be assembled on the same line ($\\alpha_1=\\text{mix}$). "
            "In spite of the tremendous efforts to make production systems more versatile, this usually requires "
            "very homogeneous production processes. As a consequence, it is typically assumed that all models are "
            "variations of the same base product and only differ in specific customizable product attributes, also referred to as options."
        )
        preflight = {
            "ok": True,
            "noteCount": 1,
            "notes": [
                {
                    "noteid": SOURCE_NOTE_ID,
                    "section": "ALB in dependency of the number of models",
                    "sourceAnchor": {"page": 7},
                    "treeContext": {"parentTitle": "Mixed-model assembly lines"},
                    "excerpts": [{"noteid": SOURCE_NOTE_ID, "index": 0, "text": excerpt}],
                    "metadata": {"text": "- *Reference*：Boysen 2008"},
                    "suspiciousChars": [],
                    "formulaWarnings": [],
                }
            ],
        }
        draft = {
            "sourceNoteId": SOURCE_NOTE_ID,
            "cards": [
                {
                    "title": "混流生产特征",
                    "role": "定义/机制",
                    "question": "[装配线平衡 · 混流生产] 混流生产在型号切换上有何核心特征？",
                    "body": "在混流生产（$\\alpha_1 = \\text{mix}$）中，不同型号间**换模准备时间可忽略不计**，从而允许**不同型号以混排序列在同一条装配线上装配**[^1]。\n\n[^1]: 在 ALB 分类体系中，$\\alpha_1$ 表示产品特定优先图属性。",
                    "quotes": ["In mixed-model production…same line ($\\alpha_1=\\text{mix}$)."],
                },
                {
                    "title": "产品变体假设",
                    "role": "假设/边界",
                    "question": "[装配线平衡 · 混流生产] 混流装配线对参与混排的各型号差异范围作出什么假设？",
                    "body": "混流装配线通常假设所有型号均为**同一基础产品的变体**（即仅在选项上存在差异）。",
                    "quotes": ["As a consequence, it is typically assumed…referred to as options."],
                },
            ],
            "excluded": [],
        }
        pages = {
            "pages": [
                {
                    "page": 6,
                    "text": "Noise line 1\n" * 60
                    + "Product specific precedence graphs: alpha_1 in {mix, mult, o}\n"
                    + "alpha_1 = mix: Mixed-model production\n"
                    + "Figure 3. The classification scheme for ALB of Boysen et al. (2006a)\n"
                    + "Noise line 2\n" * 60,
                }
            ]
        }
        receipt, packet_md = self._run_packet(preflight, draft, pages=pages)
        self.assertEqual(receipt["recommendedTier"], "L1")
        self.assertEqual(receipt["recommendedModel"], "flash")
        self.assertGreaterEqual(receipt["probeSummary"]["crossCardLeaks"], 1)
        self.assertGreaterEqual(receipt["probeSummary"]["unexpandedAcronyms"], 1)
        self.assertGreaterEqual(receipt["probeSummary"]["forbiddenParens"], 1)
        self.assertGreaterEqual(receipt["probeSummary"]["uncoveredSegments"], 1)
        self.assertLess(receipt["packetBytes"], 8000)
        self.assertIn("混排", packet_md)
        self.assertIn("ALB", packet_md)
        self.assertIn("Figure 3", packet_md)
        self.assertLess(packet_md.count("Noise line 1"), 3)

    def test_tier_upgrades_to_l2_for_batch_or_complex_formula(self):
        preflight = {
            "ok": True,
            "noteCount": 2,
            "notes": [
                {
                    "noteid": "NOTE-A",
                    "section": "Sec",
                    "excerpts": [{"noteid": "NOTE-A", "index": 0, "text": "Text A."}],
                    "suspiciousChars": [],
                    "formulaWarnings": [],
                },
                {
                    "noteid": "NOTE-B",
                    "section": "Sec",
                    "excerpts": [{"noteid": "NOTE-B", "index": 0, "text": "Text B."}],
                    "suspiciousChars": [],
                    "formulaWarnings": [],
                },
            ],
        }
        draft = {
            "groups": [
                {
                    "sourceNoteId": "NOTE-A",
                    "cards": [
                        {
                            "title": "A",
                            "role": "机制",
                            "question": "A 是什么？",
                            "body": "在某问题中，核心结论是 **A**。",
                            "quotes": ["Text A."],
                        }
                    ],
                    "excluded": [],
                },
                {
                    "sourceNoteId": "NOTE-B",
                    "cards": [
                        {
                            "title": "B",
                            "role": "公式",
                            "question": "B 的约束如何表达？",
                            "body": "约束形式为 **$s_{m+1,j} - s_{m,j} \\geqslant t_{m,j}$**。",
                            "quotes": ["Text B."],
                        }
                    ],
                    "excluded": [],
                },
            ]
        }
        receipt, _ = self._run_packet(preflight, draft)
        self.assertEqual(receipt["recommendedTier"], "L2")
        self.assertEqual(receipt["recommendedModel"], "inherit")
        self.assertGreaterEqual(receipt["probeSummary"]["unexplainedSymbols"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
