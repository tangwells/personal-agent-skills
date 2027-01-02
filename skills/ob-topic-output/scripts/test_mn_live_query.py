#!/usr/bin/env python3
"""Unit tests for mn_live_query.py live lookup & evidence bundle extractor."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mn_card_images as card_images  # noqa: E402
import mn_live_query as query  # noqa: E402
import ob_mn_sync_check as sync_check  # noqa: E402


ROOT_A = "11111111-1111-1111-1111-111111111111"
CARD_A1 = "A1111111-1111-1111-1111-111111111112"
CARD_A2 = "A2222222-1111-1111-1111-111111111113"
ROOT_B = "22222222-2222-2222-2222-222222222221"
CARD_B1 = "22222222-2222-2222-2222-222222222222"
ROOT_C = "22222222-3333-3333-3333-333333333331"
ROOT_INBOX = "99999999-9999-9999-9999-999999999991"
CARD_INBOX = "99999999-9999-9999-9999-999999999992"
TARGET_2027 = "77777777-7777-7777-7777-777777777777"


def make_live_moc():
    return {
        "studySet": "知识树",
        "topicid": "TOPIC-1",
        "generatedAt": "2026-12-04T19:00:00",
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
                "hashtags": [],
            },
        ],
    }


def make_live_rel():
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


def make_study_moc(study_set, *, include_target=False):
    nodes = []
    if include_target:
        nodes.append(
            {
                "noteid": TARGET_2027,
                "parent": None,
                "depth": 0,
                "title": f"{study_set} 跨集目标",
                "role": "概念卡",
                "bodyText": "",
                "bodyPreview": "",
                "parts": [],
                "origin": "",
            }
        )
    return {"studySet": study_set, "topicid": study_set, "nodes": nodes}


def make_study_rel(study_set):
    return {"studySet": study_set, "topicid": study_set, "relations": []}


class TestMnLiveQuery(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.moc_path = self.root / "moc-index.json"
        self.rel_path = self.root / "relations.json"
        self.moc_path.write_text(json.dumps(make_live_moc(), ensure_ascii=False), encoding="utf-8")
        self.rel_path.write_text(json.dumps(make_live_rel(), ensure_ascii=False), encoding="utf-8")
        self.base_args = ["--moc-json", str(self.moc_path), "--rel-json", str(self.rel_path)]

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_live_bridge_mode_uses_live_loader_and_fails_fast_without_credentials(self):
        with mock.patch.object(sync_check, "bridge_credentials_exist", return_value=False):
            with self.assertRaises(SystemExit) as ctx:
                query.main(["--list-roots"])
        self.assertIn("MarginNote Bridge 凭据", str(ctx.exception))

        buf = io.StringIO()
        with mock.patch.object(sync_check, "bridge_credentials_exist", return_value=True), \
             mock.patch.object(sync_check, "load_indices", return_value=(make_live_moc(), make_live_rel())) as mocked_load, \
             redirect_stdout(buf):
            rc = query.main(["--list-roots"])
        self.assertEqual(rc, 0)
        mocked_load.assert_called_once_with(None, None, "知识树")
        self.assertIn("MarginNote 实时数据", buf.getvalue())
        self.assertNotIn("离线", buf.getvalue())
        self.assertNotIn("快照", buf.getvalue())

    def test_list_roots_excludes_inbox(self):
        out_json = self.root / "roots.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = query.main([*self.base_args, "--list-roots", "--json-out", str(out_json)])
        self.assertEqual(rc, 0)
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["totalRoots"], 3)
        self.assertEqual(data["source"]["mode"], "session-json")
        root_ids = {r["noteid"] for r in data["roots"]}
        self.assertEqual(root_ids, {ROOT_A, ROOT_B, ROOT_C})
        self.assertNotIn(ROOT_INBOX, root_ids)

    def test_root_selection_by_uuid_prefix_token_and_ambiguous(self):
        # By alias token ("Overfitting")
        out_json = self.root / "root-a.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = query.main([*self.base_args, "--root", "Overfitting", "--json-out", str(out_json)])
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
            rc_prefix = query.main([*self.base_args, "--root", "11111111"])
        self.assertEqual(rc_prefix, 0)
        self.assertIn("过拟合；Overfitting", buf.getvalue())

        # Ambiguous prefix hitting both ROOT_B and ROOT_C (22222222)
        err = io.StringIO()
        with redirect_stderr(err):
            rc_amb = query.main([*self.base_args, "--root", "22222222"])
        self.assertEqual(rc_amb, 1)
        self.assertIn(ROOT_B, err.getvalue())
        self.assertIn(ROOT_C, err.getvalue())

        # Exact title disambiguates ROOT_B from ROOT_C
        out_b = self.root / "root-b.json"
        with redirect_stdout(io.StringIO()):
            rc_b = query.main([*self.base_args, "--root", "正则化", "--json-out", str(out_b)])
        self.assertEqual(rc_b, 0)
        self.assertEqual(json.loads(out_b.read_text(encoding="utf-8"))["root"]["noteid"], ROOT_B)

    def test_note_lookup_full_and_prefix(self):
        # Unique 8-char prefix lookup
        out_json = self.root / "note.json"
        with redirect_stdout(io.StringIO()):
            rc = query.main([*self.base_args, "--note", CARD_A1[:8], "--json-out", str(out_json)])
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
            rc_full = query.main([*self.base_args, "--note", CARD_B1])
        self.assertEqual(rc_full, 0)
        self.assertIn("L2惩罚项", buf.getvalue())

        # Ambiguous prefix returns exit code 1 with candidates
        err = io.StringIO()
        with redirect_stderr(err):
            rc_amb = query.main([*self.base_args, "--note", "22222222"])
        self.assertEqual(rc_amb, 1)
        self.assertIn(CARD_B1, err.getvalue())

    def test_note_session_json_without_credentials_never_touches_live_bridge(self):
        err = io.StringIO()
        with mock.patch.object(sync_check, "bridge_credentials_exist", return_value=False), \
             mock.patch.object(query, "list_available_study_sets") as list_sets, \
             redirect_stderr(err):
            rc = query.main([*self.base_args, "--note", TARGET_2027])
        self.assertEqual(rc, 1)
        list_sets.assert_not_called()
        self.assertIn("找不到匹配", err.getvalue())

    def test_note_ambiguous_8char_prefix_stops_cross_study_set_fallback(self):
        amb_1 = "ABCD1234-1111-1111-1111-111111111111"
        amb_2 = "ABCD1234-2222-2222-2222-222222222222"
        other = "ABCD1234-3333-3333-3333-333333333333"
        calls = []

        def fake_load(study_set="知识树", moc_json_arg=None, rel_json_arg=None):
            calls.append(study_set)
            if study_set == "知识树":
                nodes = [
                    {"noteid": amb_1, "parent": None, "depth": 0, "title": "知识树候选一", "role": "原子卡", "bodyText": "", "bodyPreview": "", "parts": [], "origin": ""},
                    {"noteid": amb_2, "parent": None, "depth": 0, "title": "知识树候选二", "role": "原子卡", "bodyText": "", "bodyPreview": "", "parts": [], "origin": ""},
                ]
            else:
                nodes = [
                    {"noteid": other, "parent": None, "depth": 0, "title": "他集误命中卡", "role": "原子卡", "bodyText": "", "bodyPreview": "", "parts": [], "origin": ""},
                ]
            return (
                {"studySet": study_set, "topicid": study_set, "nodes": nodes},
                make_study_rel(study_set),
                {"mode": "live-bridge", "studySet": study_set, "generatedAt": ""},
            )

        err = io.StringIO()
        with mock.patch.object(query, "load_live_indices", side_effect=fake_load), \
             mock.patch.object(query, "list_available_study_sets", return_value=[{"title": "2027", "topicid": "y27"}]) as list_sets, \
             redirect_stderr(err):
            rc = query.main(["--note", "ABCD1234"])
        self.assertEqual(rc, 1)
        self.assertEqual(calls, ["知识树"])
        list_sets.assert_not_called()
        self.assertIn(amb_1, err.getvalue())
        self.assertIn(amb_2, err.getvalue())
        self.assertNotIn(other, err.getvalue())

    def test_note_fallback_reports_load_errors_and_fails_fast_on_fatal_error(self):
        # Transient error on 2027 is surfaced in stderr when all sets miss
        calls = []

        def fake_load_timeout(study_set="知识树", moc_json_arg=None, rel_json_arg=None):
            calls.append(study_set)
            if study_set == "2027":
                raise SystemExit("执行 mn_moc_index.py 超时（超过 120 秒）")
            return (
                make_study_moc(study_set),
                make_study_rel(study_set),
                {"mode": "live-bridge", "studySet": study_set, "generatedAt": ""},
            )

        err = io.StringIO()
        with mock.patch.object(query, "load_live_indices", side_effect=fake_load_timeout), \
             mock.patch.object(
                 query,
                 "list_available_study_sets",
                 return_value=[{"title": "2027", "topicid": "y27"}, {"title": "2026", "topicid": "y26"}],
             ), \
             redirect_stderr(err):
            rc = query.main(["--note", TARGET_2027])
        self.assertEqual(rc, 1)
        self.assertEqual(calls, ["知识树", "2027", "2026"])
        self.assertIn("2027", err.getvalue())
        self.assertIn("超时", err.getvalue())

        # Fatal missing-credentials error fails fast without calling list_available_study_sets
        fatal_calls = []

        def fake_load_fatal(study_set="知识树", moc_json_arg=None, rel_json_arg=None):
            fatal_calls.append(study_set)
            raise SystemExit("未检测到 MarginNote Bridge 凭据（~/.config/mn-bridge/token）")

        err_fatal = io.StringIO()
        with mock.patch.object(query, "load_live_indices", side_effect=fake_load_fatal), \
             mock.patch.object(
                 query,
                 "list_available_study_sets",
                 return_value=[{"title": "2027", "topicid": "y27"}, {"title": "2026", "topicid": "y26"}],
             ) as list_sets, \
             redirect_stderr(err_fatal):
            rc_fatal = query.main(["--note", TARGET_2027])
        self.assertEqual(rc_fatal, 1)
        self.assertEqual(fatal_calls, ["知识树"])
        list_sets.assert_not_called()
        self.assertIn("MarginNote Bridge 凭据", err_fatal.getvalue())

        # Fatal missing-script error fails fast without iterating remaining study sets
        script_calls = []

        def fake_load_missing_script(study_set="知识树", moc_json_arg=None, rel_json_arg=None):
            script_calls.append(study_set)
            if study_set == "2027":
                raise SystemExit("找不到依赖脚本：/missing/mn_moc_index.py")
            return (
                make_study_moc(study_set),
                make_study_rel(study_set),
                {"mode": "live-bridge", "studySet": study_set, "generatedAt": ""},
            )

        err_script = io.StringIO()
        with mock.patch.object(query, "load_live_indices", side_effect=fake_load_missing_script), \
             mock.patch.object(
                 query,
                 "list_available_study_sets",
                 return_value=[{"title": "2027", "topicid": "y27"}, {"title": "2026", "topicid": "y26"}],
             ), \
             redirect_stderr(err_script):
            rc_script = query.main(["--note", TARGET_2027])
        self.assertEqual(rc_script, 1)
        self.assertEqual(script_calls, ["知识树", "2027"])
        self.assertIn("找不到依赖脚本", err_script.getvalue())

    def test_list_available_study_sets_stops_on_cursor_cycle_and_non_dict(self):
        pages = {
            "/library/study-sets": {"items": [{"title": "2027", "topicid": "y27"}], "nextCursor": "c1"},
            "/library/study-sets?cursor=c1": {"items": [{"title": "2026", "topicid": "y26"}], "nextCursor": "c2"},
            "/library/study-sets?cursor=c2": {"items": [{"title": "2025", "topicid": "y25"}], "nextCursor": "c1"},
        }
        call_count = 0

        def fake_bridge(base, auth, path, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count > 10:
                raise AssertionError("cursor cycle caused repeated requests")
            return pages[path]

        with mock.patch.object(
            card_images, "load_bridge_config", return_value=("http://bridge/v1", "cred")
        ), mock.patch.object(
            card_images, "bridge_json", side_effect=fake_bridge
        ):
            available = query.list_available_study_sets()
        self.assertEqual([item["title"] for item in available], ["2027", "2026", "2025"])

        with mock.patch.object(
            card_images, "load_bridge_config", return_value=("http://bridge/v1", "cred")
        ), mock.patch.object(
            card_images, "bridge_json", return_value=["not-a-dict"]
        ):
            self.assertEqual(query.list_available_study_sets(), [])

    def test_list_available_study_sets_orders_years_then_rest_deterministically(self):
        pages = {
            "/library/study-sets": {
                "items": [
                    {"title": "Zeta", "topicid": "z"},
                    {"title": "2024", "topicid": "y24"},
                    {"title": "Alpha", "topicid": "a"},
                    {"title": "2027", "topicid": "y27"},
                    {"title": "2026", "topicid": "y26"},
                ],
                "nextCursor": "page 2",
            },
            "/library/study-sets?cursor=page%202": {
                "items": [{"title": "2025", "topicid": "y25"}],
            },
        }
        with mock.patch.object(
            card_images, "load_bridge_config", return_value=("http://bridge/v1", "token")
        ), mock.patch.object(
            card_images, "bridge_json", side_effect=lambda base, token, path, **kwargs: pages[path]
        ) as bridge_json:
            available = query.list_available_study_sets()
        self.assertEqual(
            [item["title"] for item in available],
            ["2027", "2026", "2025", "2024", "Alpha", "Zeta"],
        )
        self.assertEqual(
            [call.args[2] for call in bridge_json.call_args_list],
            ["/library/study-sets", "/library/study-sets?cursor=page%202"],
        )

    def test_note_default_study_set_hit_does_not_fallback(self):
        def fake_load(study_set="知识树", moc_json_arg=None, rel_json_arg=None):
            return make_live_moc(), make_live_rel(), {
                "mode": "live-bridge",
                "studySet": study_set,
                "generatedAt": "",
            }

        out_json = self.root / "note-default.json"
        buf = io.StringIO()
        with mock.patch.object(query, "load_live_indices", side_effect=fake_load) as load, \
             mock.patch.object(query, "list_available_study_sets") as list_sets, \
             redirect_stdout(buf):
            rc = query.main(["--note", CARD_A1[:8], "--json-out", str(out_json)])
        self.assertEqual(rc, 0)
        self.assertEqual(
            [call.kwargs.get("study_set") for call in load.call_args_list],
            ["知识树"],
        )
        list_sets.assert_not_called()
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["source"]["studySet"], "知识树")
        self.assertIn("`知识树`", buf.getvalue())

    def test_note_omitted_study_set_falls_back_and_labels_year_study_set(self):
        calls = []

        def fake_load(study_set="知识树", moc_json_arg=None, rel_json_arg=None):
            calls.append(study_set)
            return (
                make_study_moc(study_set, include_target=study_set == "2027"),
                make_study_rel(study_set),
                {"mode": "live-bridge", "studySet": study_set, "generatedAt": ""},
            )

        available = [
            {"title": "2027", "topicid": "y27"},
            {"title": "2026", "topicid": "y26"},
            {"title": "Alpha", "topicid": "a"},
            {"title": "知识树", "topicid": "tree"},
        ]
        out_json = self.root / "note-fallback.json"
        buf = io.StringIO()
        with mock.patch.object(query, "load_live_indices", side_effect=fake_load), \
             mock.patch.object(query, "list_available_study_sets", return_value=available) as list_sets, \
             redirect_stdout(buf):
            rc = query.main(["--note", TARGET_2027, "--json-out", str(out_json)])
        self.assertEqual(rc, 0)
        self.assertEqual(calls, ["知识树", "2027"])
        list_sets.assert_called_once_with()
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["note"]["noteid"], TARGET_2027)
        self.assertEqual(data["source"]["studySet"], "2027")
        self.assertIn("数据源：MarginNote 实时数据（`2027`", buf.getvalue())

    def test_note_auto_study_set_accepts_prefix_and_reports_source(self):
        calls = []

        def fake_load(study_set="知识树", moc_json_arg=None, rel_json_arg=None):
            calls.append(study_set)
            return (
                make_study_moc(study_set, include_target=study_set == "2026"),
                make_study_rel(study_set),
                {"mode": "live-bridge", "studySet": study_set, "generatedAt": ""},
            )

        available = [
            {"title": "2027", "topicid": "y27"},
            {"title": "2026", "topicid": "y26"},
            {"title": "知识树", "topicid": "tree"},
        ]
        out_json = self.root / "note-auto.json"
        buf = io.StringIO()
        with mock.patch.object(query, "load_live_indices", side_effect=fake_load), \
             mock.patch.object(query, "list_available_study_sets", return_value=available), \
             redirect_stdout(buf):
            rc = query.main(
                ["--study-set", "auto", "--note", TARGET_2027[:8], "--json-out", str(out_json)]
            )
        self.assertEqual(rc, 0)
        self.assertEqual(calls, ["知识树", "2027", "2026"])
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["note"]["noteid"], TARGET_2027)
        self.assertEqual(data["source"]["studySet"], "2026")
        self.assertIn("（`2026`", buf.getvalue())

    def test_note_explicit_study_set_never_falls_back(self):
        for study_set in ("2026", "知识树"):
            with self.subTest(study_set=study_set):
                calls = []

                def fake_load(study_set="知识树", moc_json_arg=None, rel_json_arg=None):
                    calls.append(study_set)
                    return (
                        make_study_moc(study_set),
                        make_study_rel(study_set),
                        {"mode": "live-bridge", "studySet": study_set, "generatedAt": ""},
                    )

                err = io.StringIO()
                with mock.patch.object(query, "load_live_indices", side_effect=fake_load), \
                     mock.patch.object(query, "list_available_study_sets") as list_sets, \
                     redirect_stderr(err):
                    rc = query.main(["--study-set", study_set, "--note", TARGET_2027])
                self.assertEqual(rc, 1)
                self.assertEqual(calls, [study_set])
                list_sets.assert_not_called()
                self.assertIn("找不到匹配", err.getvalue())

    def test_note_auto_all_misses_lists_every_tried_study_set(self):
        calls = []

        def fake_load(study_set="知识树", moc_json_arg=None, rel_json_arg=None):
            calls.append(study_set)
            return (
                make_study_moc(study_set),
                make_study_rel(study_set),
                {"mode": "live-bridge", "studySet": study_set, "generatedAt": ""},
            )

        available = [
            {"title": "2027", "topicid": "y27"},
            {"title": "2026", "topicid": "y26"},
            {"title": "Alpha", "topicid": "a"},
            {"title": "知识树", "topicid": "tree"},
        ]
        out_json = self.root / "note-miss.json"
        err = io.StringIO()
        with mock.patch.object(query, "load_live_indices", side_effect=fake_load), \
             mock.patch.object(query, "list_available_study_sets", return_value=available), \
             redirect_stderr(err):
            rc = query.main(["--note", TARGET_2027, "--json-out", str(out_json)])
        self.assertEqual(rc, 1)
        self.assertEqual(calls, ["知识树", "2027", "2026", "Alpha"])
        self.assertIn("知识树", err.getvalue())
        self.assertIn("2027", err.getvalue())
        self.assertIn("2026", err.getvalue())
        self.assertIn("Alpha", err.getvalue())
        self.assertFalse(out_json.exists())

    def test_search_excludes_inbox_by_default(self):
        out_json = self.root / "search.json"
        with redirect_stdout(io.StringIO()):
            rc = query.main([*self.base_args, "--search", "过拟合", "--json-out", str(out_json)])
        self.assertEqual(rc, 0)
        data = json.loads(out_json.read_text(encoding="utf-8"))
        hit_ids = {r["noteid"] for r in data["results"]}
        self.assertIn(ROOT_A, hit_ids)
        self.assertIn(CARD_A1, hit_ids)
        self.assertNotIn(CARD_INBOX, hit_ids)

    def test_root_with_images_flag_attaches_and_renders_candidates(self):
        out_json = self.root / "root-with-images.json"
        batch_map = {
            ROOT_A: {"noteid": ROOT_A, "parts": []},
            CARD_A1: {
                "noteid": CARD_A1,
                "parts": [
                    {
                        "index": 1,
                        "kind": "excerpt_image",
                        "contentId": "fig1",
                        "mimeType": "image/png",
                        "ocrText": "复杂度曲线",
                        "contentPath": f"/notes/{CARD_A1}/content/fig1",
                    }
                ],
            },
            CARD_A2: {"noteid": CARD_A2, "parts": []},
        }
        buf = io.StringIO()
        with mock.patch.object(card_images, "load_bridge_config", return_value=("http://127.0.0.1:42340/bridge/v1", "tok")), \
             mock.patch.object(card_images, "fetch_notes_batch", return_value=batch_map):
            with redirect_stdout(buf):
                rc = query.main([*self.base_args, "--root", "Overfitting", "--with-images", "--json-out", str(out_json)])
        self.assertEqual(rc, 0)
        bundle = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(bundle["imageCount"], 1)
        self.assertEqual(bundle["imageCandidates"][0]["obsidianFilename"], "mn_a1111111_fig1.png")
        self.assertIn("### 原子卡关联图片候选", buf.getvalue())
        self.assertIn("IMG-01", buf.getvalue())

    def test_suggest_new_ranks_unbound_roots_by_edges_sources_and_mentions(self):
        vault = self.root / "vault"
        (vault / "05_Study").mkdir(parents=True)
        (vault / "05_Study" / "S26Q4_001.md").write_text(
            f"""---
tags:
  - Area/人工智能
aliases:
  - 过拟合
mn_roots:
  - {ROOT_A}
状态: 生长中
创建: 2026-12-01
更新: 2026-12-06
publish: true
---
# 过拟合

## 模型复杂度相对数据规模与噪声失衡导致过拟合

缓解手段涉及正则化约束。

## 开放问题

- **正则化惩罚边界**（`材料缺口`）：补齐正则化的权重衰减机制。
""",
            encoding="utf-8",
        )
        out_json = self.root / "suggest.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = query.main([
                *self.base_args,
                "--suggest-new",
                "--vault",
                str(vault),
                "--json-out",
                str(out_json),
            ])
        self.assertEqual(rc, 0)
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["mode"], "suggest-new")
        self.assertEqual(data["boundRootCount"], 1)
        self.assertEqual(data["unboundRootCount"], 2)
        sugg_ids = [s["noteid"] for s in data["suggestions"]]
        self.assertEqual(sugg_ids, [ROOT_B, ROOT_C])
        top = data["suggestions"][0]
        self.assertEqual(top["conflictEdgeCount"], 1)
        self.assertEqual(top["connectedStudyCount"], 1)
        self.assertEqual(top["connectedStudies"][0]["stem"], "S26Q4_001")
        self.assertEqual(top["openQuestionMentions"], ["S26Q4_001"])
        self.assertEqual(top["sourceCount"], 1)
        self.assertIn("新建常青课题推荐榜", buf.getvalue())
        self.assertIn("正则化", buf.getvalue())
        self.assertIn("冲突边 1", buf.getvalue())

    def test_roots_delta_for_compact_and_quiet(self):
        vault = self.root / "vault_delta"
        (vault / "05_Study").mkdir(parents=True)
        (vault / "05_Study" / "S26Q4_001.md").write_text(
            f"""---
tags:
  - Area/人工智能
mn_roots:
  - {ROOT_A}
状态: 生长中
---
# 过拟合

## 核心

已入稿定义[^1]。

[^1]: `原文直接支持`｜[定义](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        # Standalone --delta-for automatically reads mn_roots and skips CARD_A1
        delta_json = self.root / "delta.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = query.main([
                *self.base_args,
                "--vault",
                str(vault),
                "--delta-for",
                "S26Q4_001",
                "--compact",
                "--json-out",
                str(delta_json),
            ])
        self.assertEqual(rc, 0)
        delta_data = json.loads(delta_json.read_text(encoding="utf-8"))
        self.assertEqual(delta_data["cardCount"], 1)
        self.assertEqual(delta_data["skippedCitedCount"], 1)
        self.assertEqual(delta_data["cards"][0]["noteid"], CARD_A2)
        self.assertIn("已跳过 1 张旧卡", buf.getvalue())
        self.assertNotIn(CARD_A1, buf.getvalue().split("**关系**")[0])

        # Multi-root --roots with --quiet
        multi_json = self.root / "multi.json"
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = query.main([
                *self.base_args,
                "--roots",
                ROOT_A,
                ROOT_B,
                "--quiet",
                "--json-out",
                str(multi_json),
            ])
        self.assertEqual(rc2, 0)
        multi_data = json.loads(multi_json.read_text(encoding="utf-8"))
        self.assertEqual(multi_data["mode"], "roots")
        self.assertEqual(multi_data["bundleCount"], 2)
        self.assertIn("[saved]", buf2.getvalue())
        self.assertIn("bundles=2", buf2.getvalue())


if __name__ == "__main__":
    unittest.main()
