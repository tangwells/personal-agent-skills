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

    def _valid_md(self, extra_body: str = "", publish: bool = False, extra_h2: str = "") -> str:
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
            f"[^1]: [节拍时间](marginnote4app://note/{CARD_A1})\n"
        )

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
