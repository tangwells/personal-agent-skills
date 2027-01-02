#!/usr/bin/env python3
"""Unit tests for ob_topic_precheck.py (single-command L0 precheck)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ob_topic_apply as topic_apply  # noqa: E402
import ob_topic_precheck as precheck  # noqa: E402

PRECHECK_PY = str(SCRIPTS_DIR / "ob_topic_precheck.py")
ROOT_A = "AAAA0001-0000-0000-0000-000000000001"
CARD_A1 = "AAAA0002-0000-0000-0000-000000000002"


class TestObTopicPrecheck(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.vault = self.tmp / "vault"
        (self.vault / "05_Study").mkdir(parents=True)
        (self.vault / "07_Resource" / "术语" / "areas" / "A01").mkdir(parents=True)
        (self.vault / "07_Resource" / "术语" / "areas" / "A01" / "GLOSSARY.md").write_text(
            "# 术语表\n\n"
            "**工作站（Station）**\n"
            "_Avoid_: 工序组\n",
            encoding="utf-8",
        )
        self.redact_file = self.tmp / "redact.json"
        self.redact_file.write_text(
            json.dumps(
                {
                    "companyNames": ["SecretCorp"],
                    "lineCodes": ["LINE-X9"],
                    "customerNames": [],
                    "internalProjectIds": [],
                    "customRegexes": [],
                }
            ),
            encoding="utf-8",
        )
        self.moc_path = self.tmp / "moc-index.json"
        self.rel_path = self.tmp / "relations.json"
        self.moc_path.write_text(
            json.dumps(
                {
                    "studySet": "知识树",
                    "topicid": "T-1",
                    "nodes": [
                        {"noteid": ROOT_A, "title": "装配线平衡", "role": "概念卡", "parent": None, "children": [CARD_A1], "bodyText": "", "bodyPreview": ""},
                        {"noteid": CARD_A1, "title": "节拍时间", "role": "原子卡", "parent": ROOT_A, "children": [], "bodyText": "可用时间除以产量。", "bodyPreview": "可用时间除以产量。"},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.rel_path.write_text(json.dumps({"relations": []}), encoding="utf-8")
        self.staged_dir = self.tmp / "staged"
        self.staged_dir.mkdir()
        self.env = os.environ.copy()
        self.env["KNOWLEDGE_QA_REDACT_TERMS"] = str(self.redact_file)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _valid_md(
        self,
        extra_body: str = "",
        publish: bool = False,
        extra_h2: str = "",
        footnote: str = "",
    ) -> str:
        footnote_body = footnote or f"[节拍时间](marginnote4app://note/{CARD_A1})"
        return (
            "---\n"
            "tags:\n"
            "  - Area/A01-工业工程\n"
            "状态: 生长中\n"
            f"publish: {'true' if publish else 'false'}\n"
            "创建: 2026-12-27\n"
            "更新: 2026-12-27\n"
            "mn_roots:\n"
            f"  - {ROOT_A}\n"
            "---\n\n"
            "# 装配线平衡基础\n\n"
            "## 节拍时间\n\n"
            "节拍时间是系统在给定可用作业时间内达成目标产量的最大允许周期。[^1]\n"
            f"{extra_body}\n"
            f"{extra_h2}\n"
            "## 开放问题\n\n"
            "- 待补充实际节拍波动数据。\n\n"
            f"[^1]: {footnote_body}\n"
        )

    def _write_moc_cards(self, cards):
        moc = json.loads(self.moc_path.read_text(encoding="utf-8"))
        moc["nodes"] = [
            {
                "noteid": ROOT_A,
                "title": "装配线平衡",
                "role": "概念卡",
                "parent": None,
                "children": [card["noteid"] for card in cards],
                "bodyText": "",
                "bodyPreview": "",
            }
        ] + cards
        self.moc_path.write_text(
            json.dumps(moc, ensure_ascii=False),
            encoding="utf-8",
        )

    def _run_page_case(self, footnote: str):
        staged = self.staged_dir / "S26Q4_910.md"
        staged.write_text(
            self._valid_md(footnote=footnote),
            encoding="utf-8",
        )
        return precheck.run_precheck(
            staged_path=staged,
            target_path=self.vault / "05_Study" / "S26Q4_910.md",
            vault=self.vault,
            redact_terms_path=self.redact_file,
            moc_json=str(self.moc_path),
            rel_json=str(self.rel_path),
        )

    def _run_citation_case(self, cards, footnote_id, footnote, *, status="生长中", config=None):
        self._write_moc_cards(cards)
        staged = self.staged_dir / "S26Q4_913.md"
        text = self._valid_md(footnote=footnote).replace("[^1]", f"[^{footnote_id}]")
        staged.write_text(text.replace("状态: 生长中", f"状态: {status}"), encoding="utf-8")
        extra = {"citation_page_exempt_terms_path": config} if config is not None else {}
        return precheck.run_precheck(
            staged_path=staged, target_path=self.vault / "05_Study" / "S26Q4_913.md",
            vault=self.vault, redact_terms_path=self.redact_file, moc_json=str(self.moc_path),
            rel_json=str(self.rel_path), offline=True, **extra,
        )

    @staticmethod
    def _card(noteid: str, title: str, *, page=None, origin: str = ""):
        card = {
            "noteid": noteid,
            "title": title,
            "role": "原子卡",
            "parent": ROOT_A,
            "children": [],
            "bodyText": title,
            "bodyPreview": title,
            "origin": origin,
        }
        if page is not None:
            card["sourceAnchor"] = {"page": page}
        return card

    def test_citation_page_exact_single_page_matches(self) -> None:
        card = self._card(CARD_A1, "单页证据", page=9)
        self._write_moc_cards([card])
        res = self._run_page_case(
            f"PDF p.9 [单页证据](marginnote4app://note/{CARD_A1})"
        )
        self.assertTrue(res["ok"], res)
        self.assertFalse(
            any(err.startswith("[CITATION_PAGE_MISMATCH]") for err in res["blockingErrors"])
        )
        staged = self.staged_dir / "S26Q4_910.md"
        res_moc_only = precheck.run_precheck(
            staged_path=staged,
            target_path=self.vault / "05_Study" / "S26Q4_910.md",
            vault=self.vault,
            redact_terms_path=self.redact_file,
            moc_json=str(self.moc_path),
            offline=True,
        )
        self.assertTrue(res_moc_only["ok"], res_moc_only)

    def test_citation_page_ranges_match_all_cited_cards(self) -> None:
        card_8 = self._card("BBBB0001-0000-0000-0000-000000000001", "第8页", page=8)
        card_9 = self._card("BBBB0002-0000-0000-0000-000000000002", "第9页", page=9, origin="书 · p.9")
        self._write_moc_cards([card_8, card_9])
        links = (
            f"[第8页](marginnote4app://note/{card_8['noteid']})、"
            f"[第9页](marginnote4app://note/{card_9['noteid']})"
        )
        for pages in ("p.8-9", "p.8–9", "p.8—9", "p. 8 - 9"):
            with self.subTest(pages=pages):
                res = self._run_page_case(f"{pages} {links}")
                self.assertTrue(res["ok"], res)

        pdf_cards = [
            self._card(
                f"BBBB{i:04X}-0000-0000-0000-{i:012X}",
                f"第{i}页",
                page=i,
            )
            for i in range(250, 263)
        ]
        self._write_moc_cards(pdf_cards)
        pdf_links = "、".join(
            f"[第{card['noteid'][4:8]}页](marginnote4app://note/{card['noteid']})"
            for card in pdf_cards
        )
        res = self._run_page_case(f"PDF p.250-262 {pdf_links}")
        self.assertTrue(res["ok"], res)

    def test_citation_page_extra_page_reports_exact_code(self) -> None:
        cards = [
            self._card("BBBB0011-0000-0000-0000-000000000011", "证据甲", page=9),
            self._card("BBBB0012-0000-0000-0000-000000000012", "证据乙", page=9),
        ]
        self._write_moc_cards(cards)
        links = "、".join(
            f"[{card['title']}](marginnote4app://note/{card['noteid']})" for card in cards
        )
        res = self._run_page_case(f"p.8-9 {links}")
        self.assertFalse(res["ok"])
        mismatch = [
            err
            for err in res["blockingErrors"]
            if err.startswith("[CITATION_PAGE_MISMATCH]")
        ]
        self.assertEqual(len(mismatch), 1, res["blockingErrors"])
        self.assertIn("脚注 [^1]", mismatch[0])
        self.assertIn("标注页码", mismatch[0])
        self.assertIn("实际卡片页码", mismatch[0])
        self.assertIn("8", mismatch[0])
        self.assertIn("9", mismatch[0])

    def test_citation_page_missing_page_reports_exact_code(self) -> None:
        cards = [
            self._card("BBBB0021-0000-0000-0000-000000000021", "第8页证据", page=8),
            self._card("BBBB0022-0000-0000-0000-000000000022", "第9页证据", page=9),
        ]
        self._write_moc_cards(cards)
        links = "、".join(
            f"[{card['title']}](marginnote4app://note/{card['noteid']})" for card in cards
        )
        res = self._run_page_case(f"p.9 {links}")
        self.assertFalse(res["ok"])
        mismatch = [
            err
            for err in res["blockingErrors"]
            if err.startswith("[CITATION_PAGE_MISMATCH]")
        ]
        self.assertEqual(len(mismatch), 1, res["blockingErrors"])
        self.assertIn("脚注 [^1]", mismatch[0])
        self.assertIn("标注页码", mismatch[0])
        self.assertIn("实际卡片页码", mismatch[0])
        self.assertIn("8", mismatch[0])
        self.assertIn("9", mismatch[0])

    def test_citation_page_skips_unpaged_and_mixed_cards_and_section_numbers(self) -> None:
        no_page = self._card(
            "BBBB0031-0000-0000-0000-000000000031",
            "网页剪藏",
            origin="网页剪藏 · 无页码",
        )
        self._write_moc_cards([no_page])
        res = self._run_page_case(
            f"§2.7.6, p.9 [网页剪藏](marginnote4app://note/{no_page['noteid']})"
        )
        self.assertFalse(res["ok"], res)
        self.assertTrue(any("[CITATION_UNANCHORED_PAGE_INFERRED]" in e for e in res["blockingErrors"]))

        known = self._card(
            "BBBB0032-0000-0000-0000-000000000032",
            "有页码卡",
            page=9,
        )
        self._write_moc_cards([known, no_page])
        links = (
            f"[有页码卡](marginnote4app://note/{known['noteid']})、"
            f"[网页剪藏](marginnote4app://note/{no_page['noteid']})"
        )
        res_mixed = self._run_page_case(f"p.8-9 {links}")
        self.assertFalse(res_mixed["ok"], res_mixed)
        self.assertTrue(any("[CITATION_PAGE_OUT_OF_RANGE]" in e for e in res_mixed["blockingErrors"]))

        # A mixed citation may write only pages present in the non-empty native anchor set.
        res_mixed_in_range = self._run_page_case(f"p.9 {links}")
        self.assertTrue(res_mixed_in_range["ok"], res_mixed_in_range)

        # Paged card citing only section number §2.7.6 without page range should not false-positive
        res_section_only = self._run_page_case(
            f"§2.7.6 [有页码卡](marginnote4app://note/{known['noteid']})"
        )
        self.assertTrue(res_section_only["ok"], res_section_only)

    def test_citation_page_moc_only_fallback_on_system_exit_and_offline_mismatch(self) -> None:
        card = self._card(CARD_A1, "单页证据", page=9)
        self._write_moc_cards([card])
        staged = self.staged_dir / "S26Q4_911.md"
        staged.write_text(
            self._valid_md(footnote=f"p.8 [单页证据](marginnote4app://note/{CARD_A1})"),
            encoding="utf-8",
        )
        target = self.vault / "05_Study" / "S26Q4_911.md"

        # offline=False, moc_json only, resolve_data_source raises SystemExit -> falls back to local moc_json
        with mock.patch.object(
            precheck.sync_check,
            "resolve_data_source",
            side_effect=SystemExit("未检测到 MarginNote Bridge 凭据"),
        ) as mocked_resolve:
            res_fallback = precheck.run_precheck(
                staged_path=staged,
                target_path=target,
                vault=self.vault,
                redact_terms_path=self.redact_file,
                moc_json=str(self.moc_path),
                rel_json=None,
                offline=False,
            )
        self.assertEqual(mocked_resolve.call_count, 1)
        self.assertFalse(res_fallback["ok"])
        self.assertTrue(
            any(err.startswith("[CITATION_PAGE_MISMATCH]") for err in res_fallback["blockingErrors"]),
            res_fallback["blockingErrors"],
        )

        # offline=True with moc_json also catches mismatch
        res_offline = precheck.run_precheck(
            staged_path=staged,
            target_path=target,
            vault=self.vault,
            redact_terms_path=self.redact_file,
            moc_json=str(self.moc_path),
            offline=True,
        )
        self.assertFalse(res_offline["ok"])
        self.assertTrue(
            any(err.startswith("[CITATION_PAGE_MISMATCH]") for err in res_offline["blockingErrors"]),
            res_offline["blockingErrors"],
        )

    def test_citation_page_online_live_mn_mock_and_no_duplicate_fetch(self) -> None:
        moc_data = {
            "studySet": "知识树",
            "topicid": "T-1",
            "nodes": [
                {"noteid": ROOT_A, "title": "装配线平衡", "role": "概念卡", "parent": None, "children": [CARD_A1], "bodyText": "", "bodyPreview": ""},
                self._card(CARD_A1, "单页证据", page=9),
            ],
        }
        staged = self.staged_dir / "S26Q4_912.md"
        staged.write_text(
            self._valid_md(footnote=f"p.8 [单页证据](marginnote4app://note/{CARD_A1})"),
            encoding="utf-8",
        )
        target = self.vault / "05_Study" / "S26Q4_912.md"
        with mock.patch.object(
            precheck.sync_check,
            "resolve_data_source",
            return_value=(None, None, {"mode": "live-bridge"}),
        ), mock.patch.object(
            precheck.sync_check,
            "load_indices",
            return_value=(moc_data, {"relations": []}),
        ) as mocked_load:
            res_live = precheck.run_precheck(
                staged_path=staged,
                target_path=target,
                vault=self.vault,
                redact_terms_path=self.redact_file,
                offline=False,
            )
        self.assertEqual(mocked_load.call_count, 1)
        self.assertFalse(res_live["ok"])
        self.assertTrue(
            any(err.startswith("[CITATION_PAGE_MISMATCH]") for err in res_live["blockingErrors"]),
            res_live["blockingErrors"],
        )

        # When live fetch fails once with SystemExit and needs_digest_graph=True, do not retry a second time
        with mock.patch.object(
            precheck.sync_check,
            "resolve_data_source",
            side_effect=SystemExit("Bridge down"),
        ) as mocked_resolve:
            res_fail = precheck.run_precheck(
                staged_path=staged,
                target_path=target,
                vault=self.vault,
                redact_terms_path=self.redact_file,
                offline=False,
            )
        self.assertEqual(mocked_resolve.call_count, 1)
        self.assertTrue(any("Bridge down" in w for w in res_fail["warnings"]), res_fail["warnings"])

    def test_citation_page_comma_dunhao_lists_and_malformed_ranges(self) -> None:
        self.assertEqual(precheck._parse_page_ranges("pp. 8, 12"), [(8, 8), (12, 12)])
        self.assertEqual(precheck._parse_page_ranges("p.8、12"), [(8, 8), (12, 12)])
        self.assertEqual(precheck._parse_page_ranges("pp. 8, 10-12"), [(8, 8), (10, 12)])

        c8 = self._card("BBBB0041-0000-0000-0000-000000000041", "第8页", page=8)
        c12 = self._card("BBBB0042-0000-0000-0000-000000000042", "第12页", page=12)
        self._write_moc_cards([c8, c12])
        links = (
            f"[第8页](marginnote4app://note/{c8['noteid']})、"
            f"[第12页](marginnote4app://note/{c12['noteid']})"
        )
        for text in ("pp. 8, 12", "p.8、12"):
            with self.subTest(text=text):
                res = self._run_page_case(f"{text} {links}")
                self.assertTrue(res["ok"], res)

        # Malformed reversed / zero page ranges must fail with CITATION_PAGE_MISMATCH
        for bad in ("p.12-8", "p.0"):
            with self.subTest(bad=bad):
                res_bad = self._run_page_case(
                    f"{bad} [第8页](marginnote4app://note/{c8['noteid']})"
                )
                self.assertFalse(res_bad["ok"], res_bad)
                self.assertTrue(
                    any(err.startswith("[CITATION_PAGE_MISMATCH]") for err in res_bad["blockingErrors"]),
                    res_bad["blockingErrors"],
                )

    def test_citation_page_ignores_code_blocks_inline_code_and_http_urls(self) -> None:
        c9 = self._card(CARD_A1, "第9页", page=9)
        self._write_moc_cards([c9])
        fn = (
            f"p.9 `p.1` https://example.com/?p.1=2 "
            f"[第9页](marginnote4app://note/{CARD_A1})\n"
            "  ```\n"
            "  p.1\n"
            "  ```\n"
        )
        res = self._run_page_case(fn)
        self.assertTrue(res["ok"], res)

    def _run_spec_case(self, case_id, footnote_id, pages, prefix, *, status="生长中", config=None):
        cards = [self._card(f"{case_id:08X}-0000-0000-0000-{i:012X}", f"证据{i}", page=p) for i, p in enumerate(pages)]
        links = "、".join(f"[{c['title']}](marginnote4app://note/{c['noteid']})" for c in cards)
        return self._run_citation_case(cards, footnote_id, f"{prefix} {links}", status=status, config=config)

    def test_citation_page_spec_golden_cases(self) -> None:
        missing = self.tmp / "missing-citation-page-exempt-terms.json"
        correction = "第 7 章 PDF 第 237 页（MN 历史卡原生元数据记为 EPUB 位址 65794 / 误标 35，经父摘录核正）"
        cases = [
            ("13", [9, 9], "p.8-9", "CITATION_PAGE_OUT_OF_RANGE", ""),
            ("5", [0], "p.197", "CITATION_UNANCHORED_PAGE_INFERRED", ""),
            ("5", [13], "p.13（原书印刷第 7 页）", "", "CITATION_DUAL_PAGE_CONFLATION_WARN"),
            ("5", [13], "p.13（原书印刷 p.7）", "", "CITATION_DUAL_PAGE_CONFLATION_WARN"),
            ("4", [0], correction, "", ""), ("5", [35], correction, "", ""),
            ("5", [118], "第 5 章 p.118（mutate 示例位于 p.118–120 区间，父摘录未标页）", "", ""),
            ("1", [0, 62], "第 2 章 p.60（域定义）、p.62", "CITATION_PAGE_OUT_OF_RANGE", ""),
            ("1", [0, 62], "第 2 章 p.60（经父摘录核正）、p.62", "", ""),
            ("1", [35], "PDF 第 237 页", "CITATION_PAGE_OUT_OF_RANGE", ""),
            ("5", [13], "PDF p.13（原书印刷第 7 页；MN 起始锚点记为 p.13）", "", ""),
            ("5", [14], "PDF p.14（原书印刷第 7 页，MN 跨页合并父摘录起始锚点记为 p.13）", "", ""),
        ]
        self.assertTrue(cases)
        processed = 0
        env_clean = {k: v for k, v in os.environ.items() if k != precheck.CITATION_PAGE_EXEMPT_TERMS_ENV}
        with mock.patch.dict(os.environ, env_clean, clear=True), mock.patch.object(
            precheck, "DEFAULT_CITATION_PAGE_EXEMPT_TERMS_PATH", missing
        ):
            for idx, (fid, pages, prefix, block_code, warn_code) in enumerate(cases, 1):
                processed += 1
                with self.subTest(case=idx):
                    res = self._run_spec_case(idx, fid, pages, prefix)
                    errors, warnings = "\n".join(res["blockingErrors"]), "\n".join(res["warnings"])
                    expected_blocks = [block_code] if block_code else []
                    actual_blocks = [
                        code
                        for code in (
                            "CITATION_PAGE_OUT_OF_RANGE",
                            "CITATION_UNANCHORED_PAGE_INFERRED",
                        )
                        if code in errors
                    ]
                    self.assertEqual(actual_blocks, expected_blocks, res)
                    self.assertEqual(res["ok"], not bool(block_code), res)
                    expected_warns = [warn_code] if warn_code else []
                    actual_warns = [
                        code
                        for code in ("CITATION_DUAL_PAGE_CONFLATION_WARN",)
                        if code in warnings
                    ]
                    self.assertEqual(actual_warns, expected_warns, res)
        self.assertEqual(processed, len(cases))

    def test_citation_page_exempt_terms_config_and_no_link_boundary(self) -> None:
        config = self.tmp / "citation-page-exempt-terms.json"
        config.write_text(json.dumps({"schemaVersion": 1, "exemptTerms": ["自定义核正令牌"]}, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(self._run_spec_case(20, "1", [9], "p.8 自定义核正令牌", config=config)["ok"])
        blocked = self._run_spec_case(20, "1", [9], "p.8 经父摘录核正", config=config)
        self.assertTrue(any("CITATION_PAGE_OUT_OF_RANGE" in e for e in blocked["blockingErrors"]), blocked)
        with mock.patch.dict(os.environ, {precheck.CITATION_PAGE_EXEMPT_TERMS_ENV: str(config)}, clear=False):
            self.assertTrue(self._run_spec_case(20, "1", [9], "p.8 自定义核正令牌")["ok"])
        cmd = [sys.executable, PRECHECK_PY, "--staged", str(self.staged_dir / "S26Q4_913.md"), "--target", str(self.vault / "05_Study" / "S26Q4_913.md"), "--vault", str(self.vault), "--redact-terms", str(self.redact_file), "--moc-json", str(self.moc_path), "--rel-json", str(self.rel_path), "--offline", "--citation-page-exempt-terms", str(config), "--json"]
        proc = subprocess.run(cmd, env=self.env, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr); self.assertTrue(json.loads(proc.stdout)["ok"])
        staged = self.staged_dir / "S26Q4_915.md"
        staged.write_text(self._valid_md(footnote="p.197（无 MN 链接）").replace("状态: 生长中", "状态: 雏形"), encoding="utf-8")
        res = precheck.run_precheck(staged_path=staged, target_path=self.vault / "05_Study" / "S26Q4_915.md", vault=self.vault, redact_terms_path=self.redact_file, moc_json=str(self.moc_path), rel_json=str(self.rel_path), offline=True, citation_page_exempt_terms_path=config)
        self.assertTrue(res["ok"], res)

    def test_citation_page_exempt_terms_fail_closed(self) -> None:
        missing = self.tmp / "explicit-missing-exempt-terms.json"
        res_missing = self._run_spec_case(30, "1", [9], "p.8 经父摘录核正", config=missing)
        self.assertFalse(res_missing["ok"], res_missing)
        err_text = "\n".join(res_missing["blockingErrors"])
        self.assertIn("CITATION_PAGE_EXEMPT_TERMS_MISSING", err_text)
        self.assertIn("CITATION_PAGE_OUT_OF_RANGE", err_text)

        with mock.patch.dict(os.environ, {precheck.CITATION_PAGE_EXEMPT_TERMS_ENV: str(missing)}, clear=False):
            res_env_missing = self._run_spec_case(30, "1", [9], "p.8 经父摘录核正")
        self.assertFalse(res_env_missing["ok"], res_env_missing)
        self.assertIn("CITATION_PAGE_EXEMPT_TERMS_MISSING", "\n".join(res_env_missing["blockingErrors"]))

        invalid_payloads = {
            "corrupt-json": "{not json",
            "non-dict": '["经父摘录核正"]',
            "bad-version-int": json.dumps({"schemaVersion": 2, "exemptTerms": ["经父摘录核正"]}),
            "bad-version-bool": json.dumps({"schemaVersion": True, "exemptTerms": ["经父摘录核正"]}),
            "bad-version-str": json.dumps({"schemaVersion": "1", "exemptTerms": ["经父摘录核正"]}),
            "empty-terms": json.dumps({"schemaVersion": 1, "exemptTerms": []}),
            "non-list-terms": json.dumps({"schemaVersion": 1, "exemptTerms": "经父摘录核正"}),
            "non-str-item": json.dumps({"schemaVersion": 1, "exemptTerms": ["经父摘录核正", 123]}),
            "blank-item": json.dumps({"schemaVersion": 1, "exemptTerms": ["   "]}),
        }
        self.assertTrue(invalid_payloads)
        checked_invalid = 0
        for name, raw in invalid_payloads.items():
            checked_invalid += 1
            with self.subTest(case=name):
                cfg = self.tmp / f"invalid-{name}.json"
                cfg.write_text(raw, encoding="utf-8")
                res = self._run_spec_case(31, "1", [9], "p.8 经父摘录核正", config=cfg)
                self.assertFalse(res["ok"], res)
                errs = "\n".join(res["blockingErrors"])
                self.assertIn("CITATION_PAGE_EXEMPT_TERMS_INVALID", errs)
                self.assertIn("CITATION_PAGE_OUT_OF_RANGE", errs)
        self.assertEqual(checked_invalid, len(invalid_payloads))

        non_utf8 = self.tmp / "non-utf8.json"
        non_utf8.write_bytes(b"\xff\xfe\x00\x01")
        res_utf8 = self._run_spec_case(32, "1", [9], "p.8 经父摘录核正", config=non_utf8)
        self.assertFalse(res_utf8["ok"], res_utf8)
        self.assertIn("CITATION_PAGE_EXEMPT_TERMS_INVALID", "\n".join(res_utf8["blockingErrors"]))

    def test_citation_page_interior_escape_and_dual_page_range_overlap(self) -> None:
        # Discrete pages merged into (60, 62) with unanchored card must still catch missing interior p.61.
        res_interior = self._run_spec_case(40, "1", [60, 62, 0], "p.60、p.61、p.62")
        self.assertFalse(res_interior["ok"], res_interior)
        interior_errs = "\n".join(res_interior["blockingErrors"])
        self.assertIn("CITATION_PAGE_OUT_OF_RANGE", interior_errs)
        self.assertIn("61", interior_errs)

        # Fabricated span p.8-12 with cards only at 8 and 12 must catch interior 9, 10, 11.
        res_span = self._run_spec_case(41, "2", [8, 12], "p.8-12")
        self.assertFalse(res_span["ok"], res_span)
        span_errs = "\n".join(res_span["blockingErrors"])
        self.assertIn("CITATION_PAGE_OUT_OF_RANGE", span_errs)
        self.assertIn("9", span_errs)
        self.assertIn("10", span_errs)
        self.assertIn("11", span_errs)

        # Dual-page conflation warning must detect interior overlap in merged range (12, 14) vs card page=13.
        res_dual = self._run_spec_case(42, "5", [13, 0], "p.12、p.13、p.14（原书印刷第 7 页）")
        self.assertIn(
            "CITATION_DUAL_PAGE_CONFLATION_WARN",
            "\n".join(res_dual["warnings"]),
            res_dual,
        )

        # Invalid Chinese PDF page tokens must surface as CITATION_PAGE_MISMATCH.
        for bad_pdf in ("PDF 第 0 页", "PDF 第 240-230 页"):
            with self.subTest(bad_pdf=bad_pdf):
                res_bad_pdf = self._run_spec_case(43, "6", [235], bad_pdf)
                self.assertFalse(res_bad_pdf["ok"], res_bad_pdf)
                self.assertIn(
                    "CITATION_PAGE_MISMATCH",
                    "\n".join(res_bad_pdf["blockingErrors"]),
                )

    def test_citation_page_reads_live_query_evidence_bundle(self) -> None:
        card = self._card("0E1D0001-0000-0000-0000-000000000001", "证据包单页卡", page=237)
        evidence = self.tmp / "mn-evidence-bundle.json"
        evidence.write_text(json.dumps({"mode": "root", "source": {"mode": "live-bridge", "studySet": "知识树"}, "root": {**self._card(ROOT_A, "装配线平衡", page=0), "children": [card["noteid"]]}, "cards": [card]}, ensure_ascii=False), encoding="utf-8")
        staged = self.staged_dir / "S26Q4_914.md"
        staged.write_text(self._valid_md(footnote=f"PDF 第 237 页 [证据包单页卡](marginnote4app://note/{card['noteid']})"), encoding="utf-8")
        env_clean = {k: v for k, v in os.environ.items() if k != precheck.CITATION_PAGE_EXEMPT_TERMS_ENV}
        with mock.patch.dict(os.environ, env_clean, clear=True), mock.patch.object(
            precheck, "DEFAULT_CITATION_PAGE_EXEMPT_TERMS_PATH", self.tmp / "missing.json"
        ):
            res = precheck.run_precheck(staged_path=staged, target_path=self.vault / "05_Study" / "S26Q4_914.md", vault=self.vault, redact_terms_path=self.redact_file, moc_json=str(evidence), offline=True)
        self.assertTrue(res["ok"], res)

        # Single-card mn_live_query.py --note format {"note": {...}} is also supported.
        note_bundle = self.tmp / "mn-note-bundle.json"
        note_bundle.write_text(json.dumps({"mode": "note", "source": {"mode": "live-bridge", "studySet": "知识树"}, "note": card}, ensure_ascii=False), encoding="utf-8")
        with mock.patch.dict(os.environ, env_clean, clear=True), mock.patch.object(
            precheck, "DEFAULT_CITATION_PAGE_EXEMPT_TERMS_PATH", self.tmp / "missing.json"
        ):
            res_note = precheck.run_precheck(staged_path=staged, target_path=self.vault / "05_Study" / "S26Q4_914.md", vault=self.vault, redact_terms_path=self.redact_file, moc_json=str(note_bundle), offline=True)
        self.assertTrue(res_note["ok"], res_note)

    def test_card_page_unicode_digit_bare_range_and_non_dict_moc(self) -> None:
        # Unicode superscript digit must not raise ValueError
        node_uni = self._card(CARD_A1, "上标测试", page="²")
        self.assertEqual(precheck._card_page_ranges(node_uni), [])

        # Bare range string without "p." prefix is supported
        node_bare = self._card(CARD_A1, "裸范围", page="8-9")
        self.assertEqual(precheck._card_page_ranges(node_bare), [(8, 9)])

        # Non-dict JSON in _load_local_moc_graph returns error tuple without AttributeError
        bad_moc = self.tmp / "bad-moc.json"
        bad_moc.write_text('["not-a-dict"]', encoding="utf-8")
        graph, err = precheck._load_local_moc_graph(str(bad_moc))
        self.assertIsNone(graph)
        self.assertTrue(err)

    def test_catches_glossary_avoid_long_sentence_indent_and_redaction(self) -> None:
        long_sent = "这是一个用于验证单句超长硬拦截规则的测试句子，" + "非常详细的机理描述和约束条件推导" * 8 + "。"
        bad_body = (
            "\n这里错误使用了禁用词工序组来描述工作站。\n\n"
            f"{long_sent}\n\n"
            "- 顶层项\n"
            "  - 违规两空格缩进子项\n\n"
            "正文泄露了内部代号 SecretCorp 与产线 LINE-X9。\n"
        )
        staged = self.staged_dir / "S26Q4_901.md"
        staged.write_text(self._valid_md(extra_body=bad_body, publish=True), encoding="utf-8")
        target = self.vault / "05_Study" / "S26Q4_901.md"

        res = precheck.run_precheck(
            staged_path=staged,
            target_path=target,
            vault=self.vault,
            redact_terms_path=self.redact_file,
            moc_json=str(self.moc_path),
            rel_json=str(self.rel_path),
        )
        self.assertFalse(res["ok"])
        self.assertFalse(res["redactionClean"])
        joined = "\n".join(res["blockingErrors"])
        self.assertIn("GLOSSARY_AVOID", joined)
        self.assertIn("工序组", joined)
        self.assertIn("LONG_SENTENCE", joined)
        self.assertIn("NESTED_LIST_INDENT", joined)
        self.assertIn("PUBLIC_REDACTION_BLOCKED", joined)
        self.assertIn("SecretCorp", joined)
        self.assertTrue(res["mnCitedDigest"])
        self.assertEqual(len(res["stagedSha256"]), 64)

    def test_catches_missing_frontmatter_and_bloat_red(self) -> None:
        no_fm = self.staged_dir / "S26Q4_902.md"
        no_fm.write_text("# 无元数据\n\n正文。\n", encoding="utf-8")
        res1 = precheck.run_precheck(
            staged_path=no_fm,
            target_path=self.vault / "05_Study" / "S26Q4_902.md",
            vault=self.vault,
            redact_terms_path=self.redact_file,
            offline=True,
        )
        self.assertFalse(res1["ok"])
        self.assertIn("FRONTMATTER_MISSING", "\n".join(res1["blockingErrors"]))

        extra_h2 = "\n".join(f"## 机制{i}\n\n简短说明。\n" for i in range(1, 8))
        bloat_md = self.staged_dir / "S26Q4_903.md"
        bloat_md.write_text(self._valid_md(extra_h2=extra_h2), encoding="utf-8")
        res2 = precheck.run_precheck(
            staged_path=bloat_md,
            target_path=self.vault / "05_Study" / "S26Q4_903.md",
            vault=self.vault,
            redact_terms_path=self.redact_file,
            offline=True,
        )
        self.assertFalse(res2["ok"])
        self.assertIn("BLOAT_RED", "\n".join(res2["blockingErrors"]))

    def test_clean_draft_matches_ob_topic_apply_dry_run_and_cli_json(self) -> None:
        staged = self.staged_dir / "S26Q4_904.md"
        staged.write_text(self._valid_md(publish=True), encoding="utf-8")
        target = self.vault / "05_Study" / "S26Q4_904.md"

        proc = subprocess.run(
            [
                sys.executable,
                PRECHECK_PY,
                "--staged",
                str(staged),
                "--target",
                str(target),
                "--vault",
                str(self.vault),
                "--redact-terms",
                str(self.redact_file),
                "--moc-json",
                str(self.moc_path),
                "--rel-json",
                str(self.rel_path),
                "--job-id",
                "KJ-TEST-1",
                "--ticket-id",
                "TP-1",
                "--json",
            ],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["blockingErrors"], [])
        self.assertTrue(payload["redactionClean"])
        self.assertTrue(payload["mnCitedDigest"])
        tpl = payload["applySpecTemplate"]
        self.assertEqual(tpl["schemaVersion"], 1)
        self.assertEqual(tpl["stage"], "topic_output")
        self.assertEqual(tpl["lockScope"], "ob-write")
        self.assertEqual(tpl["artifactSha256"], payload["stagedSha256"])

        # Compare parity with ob_topic_apply.py --dry-run
        dry_res = topic_apply.apply_and_verify(
            vault=self.vault,
            staged_files=[staged],
            verify_only_files=[],
            image_approves=[],
            moc_json=str(self.moc_path),
            rel_json=str(self.rel_path),
            dry_run=True,
        )
        self.assertTrue(dry_res["ok"], dry_res)
        self.assertEqual(dry_res["blocking_errors"], [])

    def test_preread_contract_allows_pending_svg_and_blocks_leaks(self) -> None:
        import hashlib

        preread_dir = self.tmp / "prereads" / "demo-2026"
        preread_dir.mkdir(parents=True)
        svg_p = preread_dir / "V2.svg"
        svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        svg_p.write_bytes(svg_bytes)
        svg_sha = hashlib.sha256(svg_bytes).hexdigest()
        contract_p = preread_dir / "preread-contract.json"
        contract_p.write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "slug": "demo-2026",
                    "ownerConfirmed": True,
                    "mustKeepVisuals": [
                        {
                            "id": "V2",
                            "kind": "preread_svg",
                            "status": "keep",
                            "assetPath": str(svg_p),
                            "sha256": svg_sha,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

        # Valid pending SVG passes precheck and forwards --preread-contract in applySpecTemplate
        staged_ok = self.staged_dir / "S26Q4_905.md"
        staged_ok.write_text(
            self._valid_md(extra_body="\n![[preread_demo-2026_V2.svg]]\n"),
            encoding="utf-8",
        )
        res_ok = precheck.run_precheck(
            staged_path=staged_ok,
            target_path=self.vault / "05_Study" / "S26Q4_905.md",
            vault=self.vault,
            redact_terms_path=self.redact_file,
            offline=True,
            preread_contract_path=str(contract_p),
        )
        self.assertTrue(res_ok["ok"], res_ok)
        argv = res_ok["applySpecTemplate"]["applyCommands"][0]["argv"]
        self.assertIn("--preread-contract", argv)
        self.assertIn(str(contract_p.resolve()), argv)

        # Pollution / temp path leak fails precheck
        staged_bad = self.staged_dir / "S26Q4_906.md"
        staged_bad.write_text(
            self._valid_md(extra_body="\nprereadCoverage: x\nknowledge-jobs/KJ-1/a.md\n"),
            encoding="utf-8",
        )
        res_bad = precheck.run_precheck(
            staged_path=staged_bad,
            target_path=self.vault / "05_Study" / "S26Q4_906.md",
            vault=self.vault,
            redact_terms_path=self.redact_file,
            offline=True,
        )
        self.assertFalse(res_bad["ok"])
        joined = "\n".join(res_bad["blockingErrors"])
        self.assertIn("PREREAD_COVERAGE_POLLUTION", joined)
        self.assertIn("PREREAD_TEMP_PATH_LEAK", joined)


if __name__ == "__main__":
    unittest.main()
