#!/usr/bin/env python3
"""Automated tests for mn-distill scripts against a local Mock MarginNote Bridge."""

import http.server
import json
import os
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
                    "metadata": note["metadata"],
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
        raw = html_text[start:end].replace("<\\/", "</").replace("<\\!--", "<!--")
        return json.loads(raw)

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
        self.assertIn("左栏 · 原文摘录", html_text)
        self.assertIn("中栏 · 陈述性命题", html_text)
        self.assertIn("右栏 · 复习出题面", html_text)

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
            "title": '<script>alert("xss")</script>',
            "sourceNoteId": "N1",
            "excerpts": [{"index": 0, "text": "原文含 </script><script>alert(1)</script> 字符。"}],
            "cards": [
                {
                    "id": "A",
                    "type": "cloze",
                    "body": "注意 **</script><img onerror=alert(1)>** 的转义。",
                    "sources": [{"excerptIndex": 0, "quote": "原文含 </script>"}],
                }
            ],
        }
        receipt, html_text = self._run_render(draft)
        self.assertTrue(receipt["ok"])
        self.assertNotIn('<script>alert("xss")</script>', html_text)
        payload = self._extract_payload(html_text)
        self.assertIn("</script>", payload["groups"][0]["excerpts"][0]["text"])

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
