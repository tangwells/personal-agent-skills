#!/usr/bin/env python3
"""Unit tests for ob_topic_apply.py."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ob_topic_apply as apply_mod  # noqa: E402

_KNOWLEDGE_QA_DIR = str(Path.home() / ".config" / "knowledge-qa")
if _KNOWLEDGE_QA_DIR not in sys.path:
    sys.path.insert(0, _KNOWLEDGE_QA_DIR)
import qa_sign  # noqa: E402
import qa_verify  # noqa: E402


ROOT_A = "AAAA0001-0000-0000-0000-000000000001"
CARD_A1 = "AAAA0002-0000-0000-0000-000000000002"
CARD_A2 = "AAAA0003-0000-0000-0000-000000000003"


def write_fixture_mn(tmp: Path):
    moc = {
        "studySet": "知识树",
        "topicid": "TOPIC-1",
        "nodes": [
            {
                "noteid": ROOT_A,
                "title": "过拟合",
                "role": "概念卡",
                "parent": None,
                "children": [CARD_A1, CARD_A2],
                "hashtags": ["#人工智能"],
                "bodyText": "",
                "bodyPreview": "",
                "topicContracts": [],
            },
            {
                "noteid": CARD_A1,
                "title": "过拟合定义",
                "role": "原子卡",
                "parent": ROOT_A,
                "children": [],
                "bodyText": "模型复杂度高于数据规模。",
                "bodyPreview": "模型复杂度高于数据规模。",
                "origin": "ML Book · p.10",
            },
            {
                "noteid": CARD_A2,
                "title": "验证曲线",
                "role": "原子卡",
                "parent": ROOT_A,
                "children": [],
                "bodyText": "训练与验证误差分化。",
                "bodyPreview": "训练与验证误差分化。",
                "origin": "ML Book · p.12",
            },
        ],
    }
    rel = {"studySet": "知识树", "topicid": "TOPIC-1", "relations": []}
    moc_p = tmp / "moc.json"
    rel_p = tmp / "rel.json"
    moc_p.write_text(json.dumps(moc, ensure_ascii=False), encoding="utf-8")
    rel_p.write_text(json.dumps(rel, ensure_ascii=False), encoding="utf-8")
    return moc_p, rel_p


class TestObTopicApply(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.vault = self.root / "vault"
        (self.vault / ".obsidian").mkdir(parents=True)
        (self.vault / "05_Study").mkdir(parents=True)
        (self.vault / "01_附件" / "image").mkdir(parents=True)
        self.staged = self.root / "staged"
        self.staged.mkdir(parents=True)
        self.moc_p, self.rel_p = write_fixture_mn(self.root)

        # Isolated QA state / keys / redact terms
        self.qa_dir = self.root / "qa"
        self.state_dir = self.qa_dir / "state"
        self.key_path = self.qa_dir / "keys" / "qa_ed25519"
        self.allowed_signers = self.qa_dir / "allowed_signers"
        self.redact_terms = self.qa_dir / "public-redact-terms.json"
        self.verdict_dir = self.qa_dir / "verdicts"
        self.verdict_dir.mkdir(parents=True)
        qa_sign.init_key(self.key_path, self.allowed_signers)
        self.redact_terms.write_text(
            json.dumps(
                {
                    "companyNames": ["SecretCorp"],
                    "lineCodes": [],
                    "customerNames": [],
                    "internalProjectIds": [],
                    "customRegexes": [],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self._old_env = {
            k: os.environ.get(k)
            for k in (
                "KNOWLEDGE_QA_STATE_DIR",
                "KNOWLEDGE_QA_ALLOWED_SIGNERS",
                "KNOWLEDGE_QA_REDACT_TERMS",
            )
        }
        os.environ["KNOWLEDGE_QA_STATE_DIR"] = str(self.state_dir)
        os.environ["KNOWLEDGE_QA_ALLOWED_SIGNERS"] = str(self.allowed_signers)
        os.environ["KNOWLEDGE_QA_REDACT_TERMS"] = str(self.redact_terms)

    def tearDown(self):
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmpdir.cleanup()

    def _sign_verdict_for(
        self,
        artifact_path: Path,
        *,
        stage: str = "topic_output",
        ticket_id: str = "QA-TEST-001",
        public_redaction_checked: bool = True,
        out_path: Path | None = None,
        verdict: str = "PASS",
        red_flags=None,
        packet_sha256: str | None = None,
        preread_contract_sha256: str | None = None,
    ) -> Path:
        sha = qa_verify.compute_file_sha256(artifact_path)
        vp = out_path or (self.verdict_dir / f"{artifact_path.stem}.qa-verdict.json")
        payload = {
            "schemaVersion": 1,
            "ticketId": ticket_id,
            "stage": stage,
            "artifactSha256": sha,
            "sourceEvidenceSha256": "0" * 64,
            "verdict": verdict,
            "round": 1,
            "reviewerBot": "qa-inspector",
            "reviewerModel": "gemini-neon-medium",
            "redFlags": red_flags if red_flags is not None else [],
            "blockingIssues": [],
            "publicRedactionChecked": public_redaction_checked,
        }
        if packet_sha256 is not None:
            payload["packetSha256"] = packet_sha256
        if preread_contract_sha256 is not None:
            payload["prereadContractSha256"] = preread_contract_sha256
        vp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        res = qa_sign.sign_verdict(vp, self.key_path, ledger_dir=self.state_dir)
        self.assertTrue(res["ok"], res)
        return vp

    def _write_override(self, artifact_path: Path, flag: str, ref: str = "NEEDSYOU-1") -> Path:
        op = self.qa_dir / f"override-{flag}-{artifact_path.stem}.json"
        op.write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "ownerApproved": True,
                    "approvalRef": ref,
                    "stage": "topic_output",
                    "artifactSha256": qa_verify.compute_file_sha256(artifact_path),
                    "flag": flag,
                    "reason": "unit test owner approval",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return op

    def test_apply_create_update_preserve_fields_commit_image_and_digest(self):
        # Existing S26Q4_001 with weave-reading-id and publish: true
        (self.vault / "05_Study" / "S26Q4_001.md").write_text(
            f"""---
tags:
  - Area/人工智能
aliases:
  - 过拟合
mn_roots:
  - {ROOT_A}
状态: 雏形
创建: 2026-12-01
更新: 2026-12-01
publish: true
weave-reading-id: tk-ir-999
---
# 过拟合

占位。
""",
            encoding="utf-8",
        )

        # Stage an approved image manifest
        img_stage_dir = self.root / "img_stage"
        img_stage_dir.mkdir()
        staged_png = img_stage_dir / "IMG-01_mn_aaaa0002_fig1.png"
        staged_png.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        manifest_p = img_stage_dir / "manifest.json"
        manifest_p.write_text(
            json.dumps(
                {
                    "stagingDir": str(img_stage_dir),
                    "candidates": [
                        {
                            "candidateId": "IMG-01",
                            "cardNoteId": CARD_A1,
                            "mediaNoteId": CARD_A1,
                            "originType": "self",
                            "kind": "excerpt_image",
                            "obsidianFilename": "mn_aaaa0002_fig1.png",
                            "stagedPath": str(staged_png),
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # Staged update omits publish and legacy weave-reading-id -> must preserve publish only!
        (self.staged / "S26Q4_001.md").write_text(
            f"""---
tags:
  - Area/人工智能
aliases:
  - 过拟合
mn_roots:
  - {ROOT_A}
状态: 生长中
创建: 2026-12-01
更新: 2026-12-13
---
# 过拟合

## 模型复杂度失衡导致过拟合

模型复杂度高于数据规模[^1]，并与 [[S26Q4_002|泛化]] 呼应[^2]。

![[mn_aaaa0002_fig1.png]]
*图：复杂度曲线*[^1]

## 开放问题

- **小样本边界**（`材料缺口`）：待补。

[^1]: `原文直接支持`｜ML Book p.10, [过拟合定义](marginnote4app://note/{CARD_A1})
[^2]: `原文直接支持`｜ML Book p.12, [验证曲线](marginnote4app://note/{CARD_A2})
""",
            encoding="utf-8",
        )
        # Staged brand-new note S26Q4_002
        (self.staged / "S26Q4_002.md").write_text(
            """---
tags:
  - Area/人工智能
aliases:
  - 泛化
状态: 雏形
创建: 2026-12-13
更新: 2026-12-13
publish: true
---
# 泛化

[[S26Q4_001|过拟合]] 的对偶概念。
""",
            encoding="utf-8",
        )

        # Sign verdicts for both staged notes in self.verdict_dir
        self._sign_verdict_for(self.staged / "S26Q4_001.md", ticket_id="QA-001")
        self._sign_verdict_for(self.staged / "S26Q4_002.md", ticket_id="QA-002")

        out_json = self.root / "apply_report.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--image-approve",
                    f"{manifest_p}:IMG-01",
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--json-out",
                    str(out_json),
                ]
            )
        self.assertEqual(rc, 0, msg=buf.getvalue())
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertTrue(rep["ok"])
        self.assertEqual(len(rep["committed_images"]), 1)
        self.assertTrue((self.vault / "01_附件" / "image" / "mn_aaaa0002_fig1.png").is_file())
        self.assertEqual(rep["publish_notes"], ["05_Study/S26Q4_001.md", "05_Study/S26Q4_002.md"])

        disk_001 = (self.vault / "05_Study" / "S26Q4_001.md").read_text(encoding="utf-8")
        self.assertNotIn("weave-reading-id:", disk_001)
        self.assertIn("publish: true", disk_001)
        self.assertIn("mn_cited_digest:", disk_001)
        n1 = next(n for n in rep["notes"] if n["stem"] == "S26Q4_001")
        self.assertEqual(n1["action"], "updated")
        self.assertEqual(n1["new_cards_remaining"], 0)
        self.assertEqual(len(n1["digest"]), 12)
        self.assertTrue(n1["sha256_ok"])
        self.assertTrue(n1["backupPath"] and Path(n1["backupPath"]).is_file())
        self.assertIn("PASS", buf.getvalue())
        events_file = self.state_dir / "write-events.jsonl"
        self.assertTrue(events_file.is_file())
        events = [json.loads(ln) for ln in events_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(events), 2)
        self.assertEqual({e["ticketId"] for e in events}, {"QA-001", "QA-002"})
        self.assertTrue(all(e["actor"] == "knowledge-manager" for e in events))

        # Regression: write-events.jsonl artifactSha256 must match signed staged_sha256
        # even when mn_cited_digest and preserved frontmatter mutate the final disk file.
        ledger_file = self.state_dir / "qa-ledger.jsonl"
        ledger_by_ticket = {
            row["ticketId"]: row
            for row in (json.loads(ln) for ln in ledger_file.read_text(encoding="utf-8").splitlines() if ln.strip())
        }
        notes_by_stem = {n["stem"]: n for n in rep["notes"]}
        events_by_ticket = {e["ticketId"]: e for e in events}
        self.assertNotEqual(n1["staged_sha256"], n1["final_sha256"])
        for tid, stem in (("QA-001", "S26Q4_001"), ("QA-002", "S26Q4_002")):
            ev = events_by_ticket[tid]
            rec = notes_by_stem[stem]
            self.assertEqual(ev["artifactSha256"], rec["staged_sha256"])
            self.assertEqual(ev["artifactSha256"], ledger_by_ticket[tid]["artifactSha256"])
            self.assertEqual(ev["meta"]["stagedSha256"], rec["staged_sha256"])
            self.assertEqual(ev["meta"]["finalSha256"], rec["final_sha256"])

    def test_blocking_errors_caught_on_inline_mn_link_and_bad_link(self):
        (self.staged / "S26Q4_010.md").write_text(
            f"""---
tags:
  - Area/人工智能
aliases:
  - 违规测试
状态: 生长中
创建: 2026-12-13
更新: 2026-12-13
publish: true
---
# 违规测试

> **MarginNote 入口**：[根](marginnote4app://note/{ROOT_A})

## 正文违规检查

这里非法引用 [[2026-12-13]] 以及行内 [卡](marginnote4app://note/{CARD_A1})。
""",
            encoding="utf-8",
        )
        sf = self.staged / "S26Q4_010.md"
        vp = self._sign_verdict_for(sf, ticket_id="QA-010")
        ovr = self._write_override(sf, flag="no_digest")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--qa-verdict",
                    str(vp),
                    "--owner-override-receipt",
                    str(ovr),
                    "--no-digest",
                ]
            )
        self.assertEqual(rc, 2)
        out = buf.getvalue()
        self.assertIn("FAIL", out)
        self.assertIn("MarginNote 入口", out)
        self.assertIn("marginnote4app://", out)
        self.assertIn("非 05_Study 违规正文双链", out)

    def test_dry_run_does_not_write_vault(self):
        (self.staged / "S26Q4_020.md").write_text(
            """---
tags:
  - Area/人工智能
aliases:
  - 预演
状态: 雏形
创建: 2026-12-13
更新: 2026-12-13
publish: true
---
# 预演

纯预演。
""",
            encoding="utf-8",
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--dry-run",
                ]
            )
        self.assertEqual(rc, 0)
        self.assertFalse((self.vault / "05_Study" / "S26Q4_020.md").exists())
        self.assertIn("DRY-RUN", buf.getvalue())

    def test_advisory_quality_warnings_do_not_block_apply(self):
        (self.vault / "05_Study" / "S26Q4_030.md").write_text(
            """---
tags:
  - Area/工作研究
aliases:
  - 基准
状态: 生长中
创建: 2026-12-13
更新: 2026-12-13
---
# 基准

## 基准主张

正文。
""",
            encoding="utf-8",
        )
        long_sent = "在工位资源配置中，" + "需要综合权衡设备投资成本与跨工位操作员技能等级差异" * 6 + "。"
        fn_refs = "".join(f"要点{i}[^{i}]。" for i in range(1, 11))
        fn_defs = "\n".join(f"[^{i}]: `原文直接支持`｜第 {i} 页" for i in range(1, 11))
        (self.staged / "S26Q4_031.md").write_text(
            f"""---
tags:
  - Area/工作研究
aliases:
  - 质量提示测试
状态: 生长中
创建: 2026-12-13
更新: 2026-12-13
publish: true
---
# 质量提示测试

## 资源配置须兼顾投资与技能协同

正文分析（见 [[S26Q4_030|基准]] 与 [[S26Q4_030#基准主张|基准主张]]）。补充[^99]。

{long_sent}

{fn_refs}

## 开放问题

- **测试**（`材料缺口`）：待补。

{fn_defs}
[^99]: `原文直接支持`｜[卡](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        sf = self.staged / "S26Q4_031.md"
        vp = self._sign_verdict_for(sf, ticket_id="QA-031")
        ovr = self._write_override(sf, flag="no_digest")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--qa-verdict",
                    str(vp),
                    "--owner-override-receipt",
                    str(ovr),
                    "--no-digest",
                ]
            )
        self.assertEqual(rc, 0, msg=buf.getvalue())
        out = buf.getvalue()
        self.assertIn("PASS", out)
        self.assertIn("括号补丁双链", out)
        self.assertIn("超长单句", out)
        self.assertIn("脚注偏密", out)

    def test_forged_verdict_rejected_and_vault_untouched(self):
        sf = self.staged / "S26Q4_050.md"
        sf.write_text(
            """---
tags:
  - Area/人工智能
状态: 雏形
创建: 2026-12-27
更新: 2026-12-27
publish: true
---
# 伪造签章测试

占位。
""",
            encoding="utf-8",
        )
        vp = self._sign_verdict_for(sf, ticket_id="QA-FORGED")
        data = json.loads(vp.read_text(encoding="utf-8"))
        data["ticketId"] = "QA-TAMPERED"
        vp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        out_json = self.root / "forged.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf),
                    "--qa-verdict",
                    str(vp),
                    "--json-out",
                    str(out_json),
                ]
            )
        self.assertEqual(rc, 2)
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertIn("SIGNATURE_INVALID", rep["error_codes"])
        self.assertFalse((self.vault / "05_Study" / "S26Q4_050.md").exists())

    def test_public_redaction_hit_blocked(self):
        sf = self.staged / "S26Q4_051.md"
        sf.write_text(
            """---
tags:
  - Area/人工智能
状态: 雏形
创建: 2026-12-27
更新: 2026-12-27
publish: true
---
# 脱敏拦截测试

这里泄露了 SecretCorp 的内部信息。
""",
            encoding="utf-8",
        )
        vp = self._sign_verdict_for(sf, ticket_id="QA-REDACT")
        out_json = self.root / "redact.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf),
                    "--qa-verdict",
                    str(vp),
                    "--json-out",
                    str(out_json),
                ]
            )
        self.assertEqual(rc, 2)
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertIn("PUBLIC_REDACTION_BLOCKED", rep["error_codes"])
        self.assertFalse((self.vault / "05_Study" / "S26Q4_051.md").exists())

    def test_evergreen_promotion_blocked_and_override_allows(self):
        sf = self.staged / "S26Q4_052.md"
        sf.write_text(
            f"""---
tags:
  - Area/人工智能
状态: 常青
创建: 2026-12-27
更新: 2026-12-27
publish: true
---
# 常青门槛测试

## 明确界定概念适用范围

依据[^1]。

## 开放问题

- **缺口**（`材料缺口`）：待补。

[^1]: `原文直接支持`｜[卡](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        vp = self._sign_verdict_for(sf, ticket_id="QA-EVERGREEN")
        out_json = self.root / "evergreen_blocked.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf),
                    "--qa-verdict",
                    str(vp),
                    "--json-out",
                    str(out_json),
                ]
            )
        self.assertEqual(rc, 2)
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertIn("EVERGREEN_PROMOTION_BLOCKED", rep["error_codes"])

        ovr = self._write_override(sf, flag="allow_evergreen")
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf),
                    "--qa-verdict",
                    str(vp),
                    "--owner-override-receipt",
                    str(ovr),
                ]
            )
        self.assertEqual(rc2, 0, msg=buf2.getvalue())
        self.assertTrue((self.vault / "05_Study" / "S26Q4_052.md").is_file())

    def test_major_refactor_footnote_removal_blocked_and_backup_on_override(self):
        dest = self.vault / "05_Study" / "S26Q4_053.md"
        dest.write_text(
            f"""---
tags:
  - Area/人工智能
状态: 生长中
创建: 2026-12-01
更新: 2026-12-01
publish: false
---
# 大重构保护测试

## 保留原有脚注和段落

第 1 行正文[^1]。
第 2 行正文。
第 3 行正文。
第 4 行正文。
第 5 行正文[^2]。

## 开放问题

- **缺口**（`材料缺口`）：待补。

[^1]: `原文直接支持`｜[卡1](marginnote4app://note/{CARD_A1})
[^2]: `原文直接支持`｜[卡2](marginnote4app://note/{CARD_A2})
""",
            encoding="utf-8",
        )
        sf = self.staged / "S26Q4_053.md"
        sf.write_text(
            f"""---
tags:
  - Area/人工智能
状态: 生长中
创建: 2026-12-01
更新: 2026-12-27
publish: false
---
# 大重构保护测试

## 缩减正文并删去脚注

精简版[^1]。

## 开放问题

- **缺口**（`材料缺口`）：待补。

[^1]: `原文直接支持`｜[卡1](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        vp = self._sign_verdict_for(sf, ticket_id="QA-REFACTOR", public_redaction_checked=False)
        out_json = self.root / "refactor_blocked.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf),
                    "--qa-verdict",
                    str(vp),
                    "--json-out",
                    str(out_json),
                ]
            )
        self.assertEqual(rc, 2)
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertIn("MAJOR_REFACTOR_BLOCKED", rep["error_codes"])

        custom_backup = self.root / "backups"
        ovr = self._write_override(sf, flag="allow_major_refactor")
        out_ok = self.root / "refactor_ok.json"
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf),
                    "--qa-verdict",
                    str(vp),
                    "--owner-override-receipt",
                    str(ovr),
                    "--backup-dir",
                    str(custom_backup),
                    "--json-out",
                    str(out_ok),
                ]
            )
        self.assertEqual(rc2, 0, msg=buf2.getvalue())
        ok_rep = json.loads(out_ok.read_text(encoding="utf-8"))
        bp = ok_rep["notes"][0]["backupPath"]
        self.assertTrue(bp and Path(bp).is_file())
        self.assertTrue(str(bp).startswith(str(custom_backup)))

    def test_duplicate_topic_blocked_and_unreferenced_image_blocked(self):
        (self.vault / "05_Study" / "S26Q4_060.md").write_text(
            f"""---
tags:
  - Area/人工智能
aliases:
  - 梯度裁剪
mn_roots:
  - {ROOT_A}
状态: 生长中
创建: 2026-12-01
更新: 2026-12-01
---
# 梯度裁剪

## 梯度裁剪防止反向传播爆炸

来源[^1]。

## 开放问题

- **边界**（`材料缺口`）：暂无。

[^1]: `原文直接支持`｜[卡1](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        sf_dup = self.staged / "S26Q4_061.md"
        sf_dup.write_text(
            f"""---
tags:
  - Area/人工智能
aliases:
  - 梯度裁剪法
mn_roots:
  - {ROOT_A}
状态: 雏形
创建: 2026-12-27
更新: 2026-12-27
publish: true
---
# 梯度裁剪

重复建文测试。
""",
            encoding="utf-8",
        )
        vp = self._sign_verdict_for(sf_dup, ticket_id="QA-DUP")
        out_dup = self.root / "dup.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf_dup),
                    "--qa-verdict",
                    str(vp),
                    "--json-out",
                    str(out_dup),
                ]
            )
        self.assertEqual(rc, 2)
        rep = json.loads(out_dup.read_text(encoding="utf-8"))
        self.assertIn("DUPLICATE_TOPIC_BLOCKED", rep["error_codes"])

        img_stage = self.root / "unref_img"
        img_stage.mkdir()
        (img_stage / "unused.png").write_bytes(b"\x89PNGfake")
        manifest_p = img_stage / "manifest.json"
        manifest_p.write_text(
            json.dumps(
                {
                    "stagingDir": str(img_stage),
                    "candidates": [
                        {
                            "candidateId": "IMG-99",
                            "cardNoteId": CARD_A1,
                            "mediaNoteId": CARD_A1,
                            "originType": "self",
                            "kind": "excerpt_image",
                            "obsidianFilename": "mn_99999999_unused.png",
                            "stagedPath": str(img_stage / "unused.png"),
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        sf_clean = self.staged / "S26Q4_062.md"
        sf_clean.write_text(
            """---
tags:
  - Area/人工智能
状态: 雏形
创建: 2026-12-27
更新: 2026-12-27
publish: true
---
# 未引用图片测试

正文没有引用 IMG-99。
""",
            encoding="utf-8",
        )
        vp_clean = self._sign_verdict_for(sf_clean, ticket_id="QA-IMG")
        out_img = self.root / "img.json"
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf_clean),
                    "--qa-verdict",
                    str(vp_clean),
                    "--image-approve",
                    f"{manifest_p}:IMG-99",
                    "--json-out",
                    str(out_img),
                ]
            )
        self.assertEqual(rc2, 2)
        rep2 = json.loads(out_img.read_text(encoding="utf-8"))
        self.assertIn("UNREFERENCED_APPROVED_IMAGE", rep2["error_codes"])

    def test_missing_mn_digest_fails_without_override(self):
        sf = self.staged / "S26Q4_070.md"
        sf.write_text(
            f"""---
tags:
  - Area/人工智能
mn_roots:
  - {ROOT_A}
状态: 雏形
创建: 2026-12-27
更新: 2026-12-27
publish: true
---
# 断线阻断测试

占位。
""",
            encoding="utf-8",
        )
        vp = self._sign_verdict_for(sf, ticket_id="QA-OFFLINE")
        out_json = self.root / "offline.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf),
                    "--qa-verdict",
                    str(vp),
                    "--moc-json",
                    str(self.root / "nonexistent_moc.json"),
                    "--rel-json",
                    str(self.root / "nonexistent_rel.json"),
                    "--json-out",
                    str(out_json),
                ]
            )
        self.assertEqual(rc, 2)
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertIn("MN_DIGEST_FAILED", rep["error_codes"])

    def test_no_digest_flag_blocked_without_override(self):
        sf = self.staged / "S26Q4_071.md"
        sf.write_text(
            """---
tags:
  - Area/人工智能
状态: 雏形
创建: 2026-12-27
更新: 2026-12-27
publish: true
---
# 无逃生回执测试

占位。
""",
            encoding="utf-8",
        )
        vp = self._sign_verdict_for(sf, ticket_id="QA-NODIGEST")
        out_json = self.root / "nodigest.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf),
                    "--qa-verdict",
                    str(vp),
                    "--no-digest",
                    "--json-out",
                    str(out_json),
                ]
            )
        self.assertEqual(rc, 2)
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertIn("NO_DIGEST_REQUIRES_OVERRIDE", rep["error_codes"])

    def test_source_skill_and_owner_approval_ref_recorded_in_meta(self):
        sf = self.staged / "S26Q4_080.md"
        sf.write_text(
            f"""---
tags:
  - Area/人工智能
aliases:
  - 失效脚注修补
状态: 生长中
创建: 2026-12-27
更新: 2026-12-27
publish: true
---
# 失效脚注修补

## 清理已删卡对应脚注

- 一级列表
    - 四空格合规子项[^1]

## 开放问题

- **缺口**（`材料缺口`）：暂无。

[^1]: `原文直接支持`｜[卡](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        vp = self._sign_verdict_for(sf, ticket_id="QA-DIAG-080")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf),
                    "--qa-verdict",
                    str(vp),
                    "--source-skill",
                    "mn-card-diagnose",
                    "--owner-approval-ref",
                    "NEEDSYOU-DIAG-42",
                ]
            )
        self.assertEqual(rc, 0, msg=buf.getvalue())
        events_file = self.state_dir / "write-events.jsonl"
        events = [json.loads(ln) for ln in events_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(events), 1)
        evt = events[0]
        self.assertFalse(evt["overrideUsed"])
        self.assertEqual(evt["meta"]["sourceSkill"], "mn-card-diagnose")
        self.assertEqual(evt["meta"]["ownerApprovalRef"], "NEEDSYOU-DIAG-42")

    def test_source_skill_omitted_keeps_backward_compatible_meta(self):
        sf = self.staged / "S26Q4_081.md"
        sf.write_text(
            """---
tags:
  - Area/人工智能
状态: 雏形
创建: 2026-12-27
更新: 2026-12-27
publish: true
---
# 向后兼容测试

占位。
""",
            encoding="utf-8",
        )
        vp = self._sign_verdict_for(sf, ticket_id="QA-DIAG-081")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf),
                    "--qa-verdict",
                    str(vp),
                ]
            )
        self.assertEqual(rc, 0, msg=buf.getvalue())
        events_file = self.state_dir / "write-events.jsonl"
        events = [json.loads(ln) for ln in events_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(events), 1)
        self.assertNotIn("sourceSkill", events[0]["meta"])
        self.assertNotIn("ownerApprovalRef", events[0]["meta"])

    def test_nested_list_2space_blocked_by_apply(self):
        sf = self.staged / "S26Q4_082.md"
        sf.write_text(
            f"""---
tags:
  - Area/人工智能
aliases:
  - 缩进阻断
状态: 生长中
创建: 2026-12-27
更新: 2026-12-27
publish: true
---
# 缩进阻断

## 正文嵌套列表须用四空格

- 一级
  - 二空格违规[^1]

## 开放问题

- **缺口**（`材料缺口`）：暂无。

[^1]: `原文直接支持`｜[卡](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        vp = self._sign_verdict_for(sf, ticket_id="QA-INDENT-082")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf),
                    "--qa-verdict",
                    str(vp),
                ]
            )
        self.assertEqual(rc, 2)
        self.assertIn("NESTED_LIST_INDENT", buf.getvalue())
        self.assertIn("4 空格或 1 Tab", buf.getvalue())

    def test_job_id_passed_through_to_write_events_and_omitted_when_absent(self):
        sf_job = self.staged / "S26Q4_083.md"
        sf_job.write_text(
            """---
tags:
  - Area/人工智能
状态: 雏形
创建: 2026-12-27
更新: 2026-12-27
publish: true
---
# 工单透传测试

占位。
""",
            encoding="utf-8",
        )
        vp_job = self._sign_verdict_for(sf_job, ticket_id="QA-JOB-083")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf_job),
                    "--qa-verdict",
                    str(vp_job),
                    "--job-id",
                    "KJ-20261227-abc123",
                ]
            )
        self.assertEqual(rc, 0, msg=buf.getvalue())

        sf_no_job = self.staged / "S26Q4_084.md"
        sf_no_job.write_text(
            """---
tags:
  - Area/人工智能
状态: 雏形
创建: 2026-12-27
更新: 2026-12-27
publish: true
---
# 无工单兼容测试

占位。
""",
            encoding="utf-8",
        )
        vp_no_job = self._sign_verdict_for(sf_no_job, ticket_id="QA-JOB-084")
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(sf_no_job),
                    "--qa-verdict",
                    str(vp_no_job),
                ]
            )
        self.assertEqual(rc2, 0, msg=buf2.getvalue())

        events_file = self.state_dir / "write-events.jsonl"
        events = [json.loads(ln) for ln in events_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(events), 2)
        by_ticket = {e["ticketId"]: e for e in events}
        self.assertEqual(by_ticket["QA-JOB-083"]["jobId"], "KJ-20261227-abc123")
        self.assertNotIn("jobId", by_ticket["QA-JOB-084"])

    # ------------------------------------------------------------------
    # Split-manifest (--split-manifest) unit tests (T3)
    # ------------------------------------------------------------------

    def _setup_split_fixture(self):
        """Create a vault source topic, split staged targets, external backlinks, and excluded dirs."""
        src_vault = self.vault / "05_Study" / "S26Q4_055 综合母题.md"
        src_orig = f"""---
tags:
  - Area/人工智能
aliases:
  - 综合母题
mn_roots:
  - {ROOT_A}
状态: 生长中
创建: 2026-12-01
更新: 2026-12-01
publish: true
---
# 综合母题

## 保留核心机理

第一行核心机理内容[^1]。
第二行核心机理补充。
第三行核心机理细节。
第四行核心机理边界。
第五行核心机理总结。

## 拆出机理A

拆出机理A第一行[^2]。
拆出机理A第二行。
拆出机理A第三行。
拆出机理A第四行。
拆出机理A第五行。

## 开放问题

- **边界**（`材料缺口`）：待补。

[^1]: `原文直接支持`｜[卡1](marginnote4app://note/{CARD_A1})
[^2]: `原文直接支持`｜[卡2](marginnote4app://note/{CARD_A2})
"""
        src_vault.write_text(src_orig, encoding="utf-8")

        # External live files referencing old #H2 links and file-level link
        proj_dir = self.vault / "04_Project" / "P26_3"
        proj_dir.mkdir(parents=True, exist_ok=True)
        proj_p = proj_dir / "P26_3.md"
        proj_orig = (
            "参见 [[S26Q4_055#拆出机理A]] 与 [[S26Q4_055 综合母题#拆出机理A|机理A别名]]。\n"
            "总览：[[S26Q4_055|旧总览]]。\n"
            "代码块忽略：`[[S26Q4_055#拆出机理A]]`\n"
            "```\n[[S26Q4_055#拆出机理A]]\n```\n"
        )
        proj_p.write_text(proj_orig, encoding="utf-8")

        area_dir = self.vault / "03_Area"
        area_dir.mkdir(parents=True, exist_ok=True)
        area_p = area_dir / "Area_AI.md"
        area_orig = "链接到 [[S26Q4_055 综合母题#拆出机理A]]。\n"
        area_p.write_text(area_orig, encoding="utf-8")

        # Excluded dirs that MUST NOT be rewritten
        for ex_dir_name in ("10_Archive", ".trash", "01_附件", "Agent Deck"):
            ex_d = self.vault / ex_dir_name
            ex_d.mkdir(parents=True, exist_ok=True)
            (ex_d / "ignored.md").write_text("[[S26Q4_055#拆出机理A]]\n", encoding="utf-8")

        # Staged shrunk sourceTopic (>30% line drop + footnote [^2] removed -> major refactor trigger)
        src_staged = self.staged / "S26Q4_055 综合母题.md"
        src_staged.write_text(
            f"""---
tags:
  - Area/人工智能
aliases:
  - 综合母题
mn_roots:
  - {ROOT_A}
状态: 生长中
创建: 2026-12-01
更新: 2026-12-27
publish: true
---
# 综合母题

## 保留核心机理

精简核心机理[^1]，相关内容已拆至 [[S26Q4_065 拆分机制A#拆出机理A新|拆分机制A]]。

## 开放问题

- **边界**（`材料缺口`）：待补。

[^1]: `原文直接支持`｜[卡1](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )

        # Staged new targetTopic sharing ROOT_A (duplicate same-root trigger)
        tgt_staged = self.staged / "S26Q4_065 拆分机制A.md"
        tgt_staged.write_text(
            f"""---
tags:
  - Area/人工智能
aliases:
  - 拆分机制A
mn_roots:
  - {ROOT_A}
状态: 生长中
创建: 2026-12-27
更新: 2026-12-27
publish: true
---
# 拆分机制A

## 拆出机理A新

独立机理A说明[^1]，参见 [[S26Q4_055 综合母题#保留核心机理|保留核心机理]]。

## 开放问题

- **缺口**（`材料缺口`）：待补。

[^1]: `原文直接支持`｜[卡2](marginnote4app://note/{CARD_A2})
""",
            encoding="utf-8",
        )

        manifest = {
            "schemaVersion": 1,
            "sourceTopic": "S26Q4_055",
            "targetTopics": ["S26Q4_055", "S26Q4_065"],
            "ownerApprovalRef": "chat:test-owner@2026-12-27",
            "h2Moves": [
                {
                    "fromTopic": "S26Q4_055",
                    "oldH2": "拆出机理A",
                    "toTopic": "S26Q4_065",
                    "newH2": "拆出机理A新",
                    "rewritten": False,
                }
            ],
            "fileLinkOverrides": [
                {
                    "file": "04_Project/P26_3/P26_3.md",
                    "oldLink": "[[S26Q4_055|旧总览]]",
                    "newLink": "[[S26Q4_065 拆分机制A|新总览]]",
                }
            ],
            "explicitlyDroppedMnIds": [],
        }
        manifest_p = self.root / "split-manifest.json"
        manifest_p.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        return {
            "src_vault": src_vault,
            "src_orig": src_orig,
            "proj_p": proj_p,
            "proj_orig": proj_orig,
            "area_p": area_p,
            "area_orig": area_orig,
            "src_staged": src_staged,
            "tgt_staged": tgt_staged,
            "manifest": manifest,
            "manifest_p": manifest_p,
        }

    def test_split_happy_path_exemptions_backlinks_backup_and_ledger(self):
        fx = self._setup_split_fixture()
        manifest_sha = qa_verify.compute_file_sha256(fx["manifest_p"])
        self._sign_verdict_for(fx["src_staged"], ticket_id="QA-SPLIT-055", packet_sha256=manifest_sha)
        self._sign_verdict_for(fx["tgt_staged"], ticket_id="QA-SPLIT-065", packet_sha256=manifest_sha)
        backup_dir = self.root / "split_backups"
        out_json = self.root / "split_ok.json"

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--split-manifest",
                    str(fx["manifest_p"]),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--backup-dir",
                    str(backup_dir),
                    "--json-out",
                    str(out_json),
                ]
            )
        self.assertEqual(rc, 0, msg=buf.getvalue())
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertTrue(rep["ok"])
        self.assertEqual(
            rep["split"]["rewrittenBacklinkFiles"],
            ["03_Area/Area_AI.md", "04_Project/P26_3/P26_3.md"],
        )
        self.assertEqual(rep["split"]["broken_h2_links"], [])
        self.assertFalse(rep["split"]["rolledBack"])

        # Verify rewritten external backlinks & preserved alias / code blocks
        proj_new = fx["proj_p"].read_text(encoding="utf-8")
        self.assertIn("[[S26Q4_065 拆分机制A#拆出机理A新]]", proj_new)
        self.assertIn("[[S26Q4_065 拆分机制A#拆出机理A新|机理A别名]]", proj_new)
        self.assertIn("[[S26Q4_065 拆分机制A|新总览]]", proj_new)
        self.assertIn("`[[S26Q4_055#拆出机理A]]`", proj_new)
        self.assertIn("```\n[[S26Q4_055#拆出机理A]]\n```", proj_new)

        area_new = fx["area_p"].read_text(encoding="utf-8")
        self.assertEqual(area_new, "链接到 [[S26Q4_065 拆分机制A#拆出机理A新]]。\n")

        # Verify excluded dirs untouched
        for ex_dir_name in ("10_Archive", ".trash", "01_附件", "Agent Deck"):
            content = (self.vault / ex_dir_name / "ignored.md").read_text(encoding="utf-8")
            self.assertEqual(content, "[[S26Q4_055#拆出机理A]]\n")

        # Verify external backlink backups under <backup-dir>/backlinks/<relpath>
        proj_bak = backup_dir / "backlinks" / "04_Project" / "P26_3" / "P26_3.md"
        area_bak = backup_dir / "backlinks" / "03_Area" / "Area_AI.md"
        self.assertTrue(proj_bak.is_file())
        self.assertTrue(area_bak.is_file())
        self.assertEqual(proj_bak.read_text(encoding="utf-8"), fx["proj_orig"])
        self.assertEqual(area_bak.read_text(encoding="utf-8"), fx["area_orig"])

        # Verify write-events.jsonl metadata & hash ledger consistency
        events = [
            json.loads(ln)
            for ln in (self.state_dir / "write-events.jsonl").read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        self.assertEqual(len(events), 2)
        notes_by_stem = {n["stem"]: n for n in rep["notes"]}
        for ev in events:
            self.assertFalse(ev["overrideUsed"])
            self.assertIsNone(ev["overrideFlag"])
            self.assertEqual(ev["meta"]["sourceSkill"], "ob-topic-split")
            self.assertEqual(ev["meta"]["ownerApprovalRef"], "chat:test-owner@2026-12-27")
            self.assertEqual(ev["meta"]["splitManifestSha256"], manifest_sha)
            self.assertEqual(
                ev["meta"]["rewrittenBacklinkFiles"],
                ["03_Area/Area_AI.md", "04_Project/P26_3/P26_3.md"],
            )
            stem = Path(ev["targets"][0]).stem
            self.assertEqual(ev["artifactSha256"], notes_by_stem[stem]["staged_sha256"])
            self.assertEqual(ev["meta"]["finalSha256"], notes_by_stem[stem]["final_sha256"])

    def test_split_zero_mn_card_loss_blocks_and_explicit_drop_allows(self):
        fx = self._setup_split_fixture()
        # Drop CARD_A2 from tgt_staged without declaring it in explicitlyDroppedMnIds
        fx["tgt_staged"].write_text(
            f"""---
tags:
  - Area/人工智能
aliases:
  - 拆分机制A
mn_roots:
  - {ROOT_A}
状态: 生长中
创建: 2026-12-27
更新: 2026-12-27
publish: true
---
# 拆分机制A

## 拆出机理A新

独立机理A说明[^1]。

## 开放问题

- **缺口**（`材料缺口`）：待补。

[^1]: `原文直接支持`｜[卡1](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        manifest_sha = qa_verify.compute_file_sha256(fx["manifest_p"])
        self._sign_verdict_for(fx["src_staged"], ticket_id="QA-LOSS-055", packet_sha256=manifest_sha)
        self._sign_verdict_for(fx["tgt_staged"], ticket_id="QA-LOSS-065", packet_sha256=manifest_sha)
        out_json = self.root / "split_loss.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--split-manifest",
                    str(fx["manifest_p"]),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--json-out",
                    str(out_json),
                ]
            )
        self.assertEqual(rc, 2)
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertIn("SPLIT_MN_CARD_LOSS", rep["error_codes"])
        self.assertEqual(rep["missingMnIds"], [CARD_A2.upper()])
        self.assertEqual(fx["src_vault"].read_text(encoding="utf-8"), fx["src_orig"])
        self.assertFalse((self.vault / "05_Study" / "S26Q4_065 拆分机制A.md").exists())

        # Now list CARD_A2 (lowercase) in explicitlyDroppedMnIds and re-sign with updated manifest SHA -> passes!
        fx["manifest"]["explicitlyDroppedMnIds"] = [CARD_A2.lower()]
        fx["manifest_p"].write_text(json.dumps(fx["manifest"], ensure_ascii=False), encoding="utf-8")
        manifest_sha2 = qa_verify.compute_file_sha256(fx["manifest_p"])
        self._sign_verdict_for(fx["src_staged"], ticket_id="QA-LOSS-055-R2", packet_sha256=manifest_sha2)
        self._sign_verdict_for(fx["tgt_staged"], ticket_id="QA-LOSS-065-R2", packet_sha256=manifest_sha2)
        out_ok = self.root / "split_loss_ok.json"
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--split-manifest",
                    str(fx["manifest_p"]),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--json-out",
                    str(out_ok),
                ]
            )
        self.assertEqual(rc2, 0, msg=buf2.getvalue())

    def test_split_dry_run_reports_counts_and_leaves_disk_untouched(self):
        fx = self._setup_split_fixture()
        backup_dir = self.root / "dry_backups"
        out_json = self.root / "split_dry.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--split-manifest",
                    str(fx["manifest_p"]),
                    "--backup-dir",
                    str(backup_dir),
                    "--dry-run",
                    "--json-out",
                    str(out_json),
                ]
            )
        self.assertEqual(rc, 0, msg=buf.getvalue())
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertTrue(rep["ok"])
        self.assertTrue(rep["dry_run"])
        plan = rep["split"]["backlinkPlan"]
        self.assertEqual(plan["affected_file_count"], 2)
        self.assertEqual(plan["h2_replacement_count"], 3)
        self.assertEqual(plan["override_replacement_count"], 1)
        self.assertEqual(plan["replacement_count"], 4)
        self.assertEqual(plan["files"], ["03_Area/Area_AI.md", "04_Project/P26_3/P26_3.md"])
        # Disk completely untouched
        self.assertEqual(fx["src_vault"].read_text(encoding="utf-8"), fx["src_orig"])
        self.assertEqual(fx["proj_p"].read_text(encoding="utf-8"), fx["proj_orig"])
        self.assertEqual(fx["area_p"].read_text(encoding="utf-8"), fx["area_orig"])
        self.assertFalse((self.vault / "05_Study" / "S26Q4_065 拆分机制A.md").exists())
        self.assertFalse(backup_dir.exists())
        self.assertFalse((self.state_dir / "write-events.jsonl").exists())

    def test_split_post_write_broken_h2_link_blocks_and_rolls_back(self):
        fx = self._setup_split_fixture()
        # Add an unmigrated broken #H2 link to an external file in 06_日志
        log_dir = self.vault / "06_日志"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_p = log_dir / "2026-12-27.md"
        log_orig = "残留断链：[[S26Q4_055#不存在的旧标题|坏链]]。\n"
        log_p.write_text(log_orig, encoding="utf-8")

        manifest_sha = qa_verify.compute_file_sha256(fx["manifest_p"])
        self._sign_verdict_for(fx["src_staged"], ticket_id="QA-BRK-055", packet_sha256=manifest_sha)
        self._sign_verdict_for(fx["tgt_staged"], ticket_id="QA-BRK-065", packet_sha256=manifest_sha)
        backup_dir = self.root / "brk_backups"
        out_json = self.root / "split_broken.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--split-manifest",
                    str(fx["manifest_p"]),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--backup-dir",
                    str(backup_dir),
                    "--json-out",
                    str(out_json),
                ]
            )
        self.assertEqual(rc, 2)
        rep = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertIn("SPLIT_BROKEN_H2_LINKS", rep["error_codes"])
        self.assertTrue(rep["split"]["rolledBack"])
        self.assertEqual(len(rep["broken_h2_links"]), 1)
        self.assertEqual(rep["broken_h2_links"][0]["source"], "06_日志/2026-12-27.md")
        self.assertEqual(rep["broken_h2_links"][0]["heading"], "不存在的旧标题")
        # Atomic rollback restored sourceTopic, removed new targetTopic, restored backlinks, no write event
        self.assertEqual(fx["src_vault"].read_text(encoding="utf-8"), fx["src_orig"])
        self.assertFalse((self.vault / "05_Study" / "S26Q4_065 拆分机制A.md").exists())
        self.assertEqual(fx["proj_p"].read_text(encoding="utf-8"), fx["proj_orig"])
        self.assertEqual(fx["area_p"].read_text(encoding="utf-8"), fx["area_orig"])
        self.assertFalse((self.state_dir / "write-events.jsonl").exists())

    def test_split_validation_and_override_errors(self):
        fx = self._setup_split_fixture()

        # 1. Missing ownerApprovalRef
        m1 = dict(fx["manifest"])
        del m1["ownerApprovalRef"]
        p1 = self.root / "m_no_ref.json"
        p1.write_text(json.dumps(m1, ensure_ascii=False), encoding="utf-8")
        out1 = self.root / "out1.json"
        with redirect_stdout(io.StringIO()):
            rc1 = apply_mod.main(
                ["--vault", str(self.vault), "--staged-dir", str(self.staged), "--split-manifest", str(p1), "--dry-run", "--json-out", str(out1)]
            )
        self.assertEqual(rc1, 2)
        self.assertIn("SPLIT_APPROVAL_REF_MISSING", json.loads(out1.read_text())["error_codes"])

        # 2. Conflicting ownerApprovalRef
        out2 = self.root / "out2.json"
        with redirect_stdout(io.StringIO()):
            rc2 = apply_mod.main(
                [
                    "--vault", str(self.vault), "--staged-dir", str(self.staged),
                    "--split-manifest", str(fx["manifest_p"]),
                    "--owner-approval-ref", "chat:different",
                    "--dry-run", "--json-out", str(out2),
                ]
            )
        self.assertEqual(rc2, 2)
        self.assertIn("SPLIT_APPROVAL_REF_CONFLICT", json.loads(out2.read_text())["error_codes"])

        # 3. Missing targetTopic in staged dir
        m3 = dict(fx["manifest"], targetTopics=["S26Q4_055", "S26Q4_065", "S26Q4_999"])
        p3 = self.root / "m_missing_tgt.json"
        p3.write_text(json.dumps(m3, ensure_ascii=False), encoding="utf-8")
        out3 = self.root / "out3.json"
        with redirect_stdout(io.StringIO()):
            rc3 = apply_mod.main(
                ["--vault", str(self.vault), "--staged-dir", str(self.staged), "--split-manifest", str(p3), "--dry-run", "--json-out", str(out3)]
            )
        self.assertEqual(rc3, 2)
        self.assertIn("SPLIT_TOPIC_MISSING", json.loads(out3.read_text())["error_codes"])

        # 4. Invalid schemaVersion
        m4 = dict(fx["manifest"], schemaVersion=2)
        p4 = self.root / "m_bad_sv.json"
        p4.write_text(json.dumps(m4, ensure_ascii=False), encoding="utf-8")
        out4 = self.root / "out4.json"
        with redirect_stdout(io.StringIO()):
            rc4 = apply_mod.main(
                ["--vault", str(self.vault), "--staged-dir", str(self.staged), "--split-manifest", str(p4), "--dry-run", "--json-out", str(out4)]
            )
        self.assertEqual(rc4, 2)
        self.assertIn("SPLIT_MANIFEST_INVALID", json.loads(out4.read_text())["error_codes"])

        # 5. Disallowed --source-skill with --split-manifest
        out5 = self.root / "out5.json"
        with redirect_stdout(io.StringIO()):
            rc5 = apply_mod.main(
                [
                    "--vault", str(self.vault), "--staged-dir", str(self.staged),
                    "--split-manifest", str(fx["manifest_p"]),
                    "--source-skill", "mn-card-diagnose",
                    "--dry-run", "--json-out", str(out5),
                ]
            )
        self.assertEqual(rc5, 2)
        self.assertIn("SPLIT_SOURCE_SKILL_INVALID", json.loads(out5.read_text())["error_codes"])

        # 6. fileLinkOverrides oldLink not found
        m6 = dict(
            fx["manifest"],
            fileLinkOverrides=[{"file": "04_Project/P26_3/P26_3.md", "oldLink": "[[S26Q4_055|不存在]]", "newLink": "[[S26Q4_065|新]]"}],
        )
        p6 = self.root / "m_bad_ov.json"
        p6.write_text(json.dumps(m6, ensure_ascii=False), encoding="utf-8")
        out6 = self.root / "out6.json"
        with redirect_stdout(io.StringIO()):
            rc6 = apply_mod.main(
                ["--vault", str(self.vault), "--staged-dir", str(self.staged), "--split-manifest", str(p6), "--dry-run", "--json-out", str(out6)]
            )
        self.assertEqual(rc6, 2)
        self.assertIn("SPLIT_OVERRIDE_LINK_NOT_FOUND", json.loads(out6.read_text())["error_codes"])

        # 7. Duplicate H1 with unrelated note is NOT exempted by split same-root exemption
        (self.vault / "05_Study" / "S26Q4_077 拆分机制A.md").write_text(
            """---
tags:
  - Area/人工智能
状态: 生长中
创建: 2026-12-01
更新: 2026-12-01
---
# 拆分机制A

## 已有同名主题

内容。
""",
            encoding="utf-8",
        )
        out7 = self.root / "out7.json"
        with redirect_stdout(io.StringIO()):
            rc7 = apply_mod.main(
                [
                    "--vault", str(self.vault), "--staged-dir", str(self.staged),
                    "--split-manifest", str(fx["manifest_p"]),
                    "--dry-run", "--json-out", str(out7),
                ]
            )
        self.assertEqual(rc7, 2)
        self.assertIn("DUPLICATE_TOPIC_BLOCKED", json.loads(out7.read_text())["error_codes"])

    def test_split_tampered_manifest_after_signoff_rejected(self):
        fx = self._setup_split_fixture()
        manifest_sha = qa_verify.compute_file_sha256(fx["manifest_p"])
        self._sign_verdict_for(fx["src_staged"], ticket_id="QA-TAMP-055", packet_sha256=manifest_sha)
        self._sign_verdict_for(fx["tgt_staged"], ticket_id="QA-TAMP-065", packet_sha256=manifest_sha)
        backup_dir = self.root / "tamp_backups"

        # 1. Tamper explicitlyDroppedMnIds after QA sign-off
        tampered_drop = json.loads(json.dumps(fx["manifest"]))
        tampered_drop["explicitlyDroppedMnIds"] = [CARD_A2.lower()]
        fx["manifest_p"].write_text(json.dumps(tampered_drop, ensure_ascii=False, indent=2), encoding="utf-8")
        out_drop = self.root / "tamp_drop.json"
        with redirect_stdout(io.StringIO()):
            rc_drop = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--split-manifest",
                    str(fx["manifest_p"]),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--backup-dir",
                    str(backup_dir),
                    "--json-out",
                    str(out_drop),
                ]
            )
        self.assertEqual(rc_drop, 2)
        rep_drop = json.loads(out_drop.read_text(encoding="utf-8"))
        self.assertIn("PACKET_SHA_MISMATCH", rep_drop["error_codes"])
        self.assertEqual(fx["src_vault"].read_text(encoding="utf-8"), fx["src_orig"])
        self.assertEqual(fx["proj_p"].read_text(encoding="utf-8"), fx["proj_orig"])
        self.assertEqual(fx["area_p"].read_text(encoding="utf-8"), fx["area_orig"])
        self.assertFalse((self.vault / "05_Study" / "S26Q4_065 拆分机制A.md").exists())
        self.assertFalse(backup_dir.exists())
        self.assertFalse((self.state_dir / "write-events.jsonl").exists())

        # 2. Tamper fileLinkOverrides after QA sign-off
        tampered_ov = json.loads(json.dumps(fx["manifest"]))
        tampered_ov["fileLinkOverrides"][0]["newLink"] = "[[S26Q4_055 综合母题|恶意篡改]]"
        fx["manifest_p"].write_text(json.dumps(tampered_ov, ensure_ascii=False, indent=2), encoding="utf-8")
        out_ov = self.root / "tamp_ov.json"
        with redirect_stdout(io.StringIO()):
            rc_ov = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--split-manifest",
                    str(fx["manifest_p"]),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--backup-dir",
                    str(backup_dir),
                    "--json-out",
                    str(out_ov),
                ]
            )
        self.assertEqual(rc_ov, 2)
        rep_ov = json.loads(out_ov.read_text(encoding="utf-8"))
        self.assertIn("PACKET_SHA_MISMATCH", rep_ov["error_codes"])
        self.assertEqual(fx["src_vault"].read_text(encoding="utf-8"), fx["src_orig"])
        self.assertEqual(fx["proj_p"].read_text(encoding="utf-8"), fx["proj_orig"])
        self.assertEqual(fx["area_p"].read_text(encoding="utf-8"), fx["area_orig"])
        self.assertFalse((self.vault / "05_Study" / "S26Q4_065 拆分机制A.md").exists())
        self.assertFalse(backup_dir.exists())
        self.assertFalse((self.state_dir / "write-events.jsonl").exists())

        # 3. Missing packetSha256 in split verdict must also be rejected
        fx["manifest_p"].write_text(json.dumps(fx["manifest"], ensure_ascii=False, indent=2), encoding="utf-8")
        self._sign_verdict_for(fx["src_staged"], ticket_id="QA-NOPKT-055")
        self._sign_verdict_for(fx["tgt_staged"], ticket_id="QA-NOPKT-065")
        out_nopkt = self.root / "tamp_nopkt.json"
        with redirect_stdout(io.StringIO()):
            rc_nopkt = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--split-manifest",
                    str(fx["manifest_p"]),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--backup-dir",
                    str(backup_dir),
                    "--json-out",
                    str(out_nopkt),
                ]
            )
        self.assertEqual(rc_nopkt, 2)
        rep_nopkt = json.loads(out_nopkt.read_text(encoding="utf-8"))
        self.assertIn("PACKET_SHA_MISMATCH", rep_nopkt["error_codes"])
        self.assertFalse((self.vault / "05_Study" / "S26Q4_065 拆分机制A.md").exists())
        self.assertFalse((self.state_dir / "write-events.jsonl").exists())

    def test_split_alias_migrated_from_source_to_target_passes_without_override(self):
        fx = self._setup_split_fixture()
        # Add an alias on disk sourceTopic (legacy) and move it exclusively to targetTopic.
        src_old_text = fx["src_vault"].read_text(encoding="utf-8")
        src_old_text = src_old_text.replace("aliases:\n  - 综合母题", "aliases:\n  - 综合母题\n  - 迁移别名", 1)
        if "aliases:" not in src_old_text:
            src_old_text = src_old_text.replace(
                "创建: ", "aliases:\n  - 迁移别名\n创建: ", 1
            )
        fx["src_vault"].write_text(src_old_text, encoding="utf-8")

        tgt_text = fx["tgt_staged"].read_text(encoding="utf-8")
        tgt_text = tgt_text.replace("aliases:\n  - 拆分机制A", "aliases:\n  - 拆分机制A\n  - 迁移别名", 1)
        if "迁移别名" not in tgt_text:
            tgt_text = tgt_text.replace("创建: ", "aliases:\n  - 迁移别名\n创建: ", 1)
        fx["tgt_staged"].write_text(tgt_text, encoding="utf-8")

        manifest_sha = qa_verify.compute_file_sha256(fx["manifest_p"])
        self._sign_verdict_for(fx["src_staged"], ticket_id="QA-ALIASMIG-055", packet_sha256=manifest_sha)
        self._sign_verdict_for(fx["tgt_staged"], ticket_id="QA-ALIASMIG-065", packet_sha256=manifest_sha)

        out_p = self.root / "alias_mig_ok.json"
        with redirect_stdout(io.StringIO()):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--split-manifest",
                    str(fx["manifest_p"]),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--json-out",
                    str(out_p),
                ]
            )
        self.assertEqual(rc, 0, out_p.read_text(encoding="utf-8"))
        rep = json.loads(out_p.read_text(encoding="utf-8"))
        self.assertFalse(rep["error_codes"])
        self.assertTrue((self.vault / "05_Study" / "S26Q4_065 拆分机制A.md").exists())
        events = [
            json.loads(line)
            for line in (self.state_dir / "write-events.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertTrue(events)
        self.assertTrue(all(not ev.get("overrideUsed", True) for ev in events))

    def test_split_alias_colliding_with_narrowed_source_still_blocks(self):
        fx = self._setup_split_fixture()
        # Both narrowed staged sourceTopic AND targetTopic retain the same alias -> must block.
        src_new_text = fx["src_staged"].read_text(encoding="utf-8")
        src_new_text = src_new_text.replace("aliases:\n  - 综合母题", "aliases:\n  - 综合母题\n  - 冲突别名", 1)
        if "冲突别名" not in src_new_text:
            src_new_text = src_new_text.replace("创建: ", "aliases:\n  - 冲突别名\n创建: ", 1)
        fx["src_staged"].write_text(src_new_text, encoding="utf-8")

        tgt_text = fx["tgt_staged"].read_text(encoding="utf-8")
        tgt_text = tgt_text.replace("aliases:\n  - 拆分机制A", "aliases:\n  - 拆分机制A\n  - 冲突别名", 1)
        if "冲突别名" not in tgt_text:
            tgt_text = tgt_text.replace("创建: ", "aliases:\n  - 冲突别名\n创建: ", 1)
        fx["tgt_staged"].write_text(tgt_text, encoding="utf-8")

        manifest_sha = qa_verify.compute_file_sha256(fx["manifest_p"])
        self._sign_verdict_for(fx["src_staged"], ticket_id="QA-ALIASCOL-055", packet_sha256=manifest_sha)
        self._sign_verdict_for(fx["tgt_staged"], ticket_id="QA-ALIASCOL-065", packet_sha256=manifest_sha)

        out_p = self.root / "alias_col_block.json"
        with redirect_stdout(io.StringIO()):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--split-manifest",
                    str(fx["manifest_p"]),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--json-out",
                    str(out_p),
                ]
            )
        self.assertEqual(rc, 2)
        rep = json.loads(out_p.read_text(encoding="utf-8"))
        self.assertIn("DUPLICATE_TOPIC_BLOCKED", rep["error_codes"])
        self.assertFalse((self.vault / "05_Study" / "S26Q4_065 拆分机制A.md").exists())

    def _make_preread_fixture(
        self,
        *,
        slug: str = "20261229-demo",
        owner_confirmed: bool = True,
        svg_sha_override: str | None = None,
    ):
        preread_dir = self.root / "prereads" / slug
        preread_dir.mkdir(parents=True, exist_ok=True)
        svg_used = preread_dir / "V2.svg"
        svg_used.write_text('<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10" fill="#fff"/></svg>', encoding="utf-8")
        svg_used_sha = qa_verify.compute_file_sha256(svg_used)
        svg_unused = preread_dir / "V3.svg"
        svg_unused.write_text('<svg xmlns="http://www.w3.org/2000/svg"><circle r="5" fill="#eee"/></svg>', encoding="utf-8")
        svg_unused_sha = qa_verify.compute_file_sha256(svg_unused)

        contract = {
            "schemaVersion": 1,
            "slug": slug,
            "docTitle": "Demo Paper",
            "ownerConfirmed": owner_confirmed,
            "mustCoverPoints": [{"id": "P1", "claim": "核心机制", "sourcePages": [1], "status": "keep", "target": "both"}],
            "mustKeepVisuals": [
                {
                    "id": "V2",
                    "title": "示意图",
                    "kind": "preread_svg",
                    "status": "keep",
                    "assetPath": str(svg_used),
                    "sha256": svg_sha_override if svg_sha_override is not None else svg_used_sha,
                },
                {
                    "id": "V3",
                    "title": "未引用图",
                    "kind": "preread_svg",
                    "status": "keep",
                    "assetPath": str(svg_unused),
                    "sha256": svg_unused_sha,
                },
            ],
        }
        contract_p = preread_dir / "preread-contract.json"
        contract_p.write_text(json.dumps(contract, ensure_ascii=False, indent=2), encoding="utf-8")
        contract_sha = qa_verify.compute_file_sha256(contract_p)
        return contract_p, contract_sha, svg_used, svg_used_sha, f"preread_{slug}_V2.svg", f"preread_{slug}_V3.svg"

    def test_preread_contract_commits_referenced_svg_and_records_ledger_meta(self):
        contract_p, contract_sha, _svg_p, svg_sha, used_name, unused_name = self._make_preread_fixture()
        staged_p = self.staged / "S26Q4_701.md"
        staged_p.write_text(
            f"""---
tags:
  - Area/人工智能
aliases:
  - 初读契约测试
mn_roots:
  - {ROOT_A}
状态: 生长中
创建: 2026-12-29
更新: 2026-12-29
publish: true
---
# 初读契约测试

## 模型复杂度高于数据规模导致过拟合

核心机制说明[^1]。

![[{used_name}]]
*图：示意图*[^1]

## 开放问题

- **边界**（`材料缺口`）：待补充。

[^1]: `原文直接支持`｜p.10, [过拟合定义](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        self._sign_verdict_for(
            staged_p,
            ticket_id="QA-PREREAD-701",
            preread_contract_sha256=contract_sha,
        )
        out_p = self.root / "preread_ok.json"
        with redirect_stdout(io.StringIO()):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
                    "--preread-contract",
                    str(contract_p),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--json-out",
                    str(out_p),
                ]
            )
        self.assertEqual(rc, 0, out_p.read_text(encoding="utf-8"))
        rep = json.loads(out_p.read_text(encoding="utf-8"))
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["prereadContractSha256"], contract_sha)
        self.assertEqual(rep["committedPrereadSvgs"], [used_name])
        dest_svg = self.vault / "01_附件" / "image" / used_name
        self.assertTrue(dest_svg.is_file())
        self.assertEqual(qa_verify.compute_file_sha256(dest_svg), svg_sha)
        # Unreferenced preread_svg must NOT be copied (avoid orphan image)
        self.assertFalse((self.vault / "01_附件" / "image" / unused_name).exists())
        events = [
            json.loads(line)
            for line in (self.state_dir / "write-events.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["meta"]["prereadContractSha256"], contract_sha)
        self.assertEqual(events[0]["meta"]["committedPrereadSvgs"], [used_name])

    def test_preread_contract_rejects_unconfirmed(self):
        contract_p, _csha, *_ = self._make_preread_fixture(owner_confirmed=False)
        staged_p = self.staged / "S26Q4_702.md"
        staged_p.write_text("# 标题\n", encoding="utf-8")
        out_p = self.root / "preread_unconf.json"
        with redirect_stdout(io.StringIO()):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(staged_p),
                    "--preread-contract",
                    str(contract_p),
                    "--json-out",
                    str(out_p),
                ]
            )
        self.assertEqual(rc, 2)
        rep = json.loads(out_p.read_text(encoding="utf-8"))
        self.assertIn("PREREAD_CONTRACT_UNCONFIRMED", rep["error_codes"])

    def test_preread_contract_rejects_svg_sha_mismatch(self):
        contract_p, contract_sha, _svg_p, _svg_sha, used_name, _ = self._make_preread_fixture(
            svg_sha_override="a" * 64
        )
        staged_p = self.staged / "S26Q4_703.md"
        staged_p.write_text(
            f"""---
tags:
  - Area/人工智能
mn_roots:
  - {ROOT_A}
状态: 生长中
创建: 2026-12-29
更新: 2026-12-29
publish: false
---
# 篡改测试

## 过拟合

![[{used_name}]]

## 开放问题

- 无[^1]。

[^1]: `原文直接支持`｜p.10, [过拟合定义](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        self._sign_verdict_for(
            staged_p,
            ticket_id="QA-PREREAD-703",
            preread_contract_sha256=contract_sha,
        )
        out_p = self.root / "preread_svg_bad.json"
        with redirect_stdout(io.StringIO()):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(staged_p),
                    "--preread-contract",
                    str(contract_p),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--json-out",
                    str(out_p),
                ]
            )
        self.assertEqual(rc, 2)
        rep = json.loads(out_p.read_text(encoding="utf-8"))
        self.assertIn("PREREAD_SVG_SHA_MISMATCH", rep["error_codes"])
        self.assertFalse((self.vault / "01_附件" / "image" / used_name).exists())

    def test_preread_contract_rejects_verdict_hash_missing_or_mismatch(self):
        contract_p, _contract_sha, _svg_p, _svg_sha, used_name, _ = self._make_preread_fixture()
        staged_p = self.staged / "S26Q4_704.md"
        staged_p.write_text(
            f"""---
tags:
  - Area/人工智能
mn_roots:
  - {ROOT_A}
状态: 生长中
创建: 2026-12-29
更新: 2026-12-29
publish: false
---
# 签章绑定测试

## 过拟合

![[{used_name}]]

## 开放问题

- 无[^1]。

[^1]: `原文直接支持`｜p.10, [过拟合定义](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        # Missing prereadContractSha256 in verdict
        self._sign_verdict_for(staged_p, ticket_id="QA-PREREAD-704A", preread_contract_sha256=None)
        out_a = self.root / "preread_miss.json"
        with redirect_stdout(io.StringIO()):
            rc_a = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(staged_p),
                    "--preread-contract",
                    str(contract_p),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--json-out",
                    str(out_a),
                ]
            )
        self.assertEqual(rc_a, 2)
        self.assertIn("PREREAD_CONTRACT_HASH_MISSING", json.loads(out_a.read_text(encoding="utf-8"))["error_codes"])

        # Mismatched prereadContractSha256 in verdict
        self._sign_verdict_for(staged_p, ticket_id="QA-PREREAD-704B", preread_contract_sha256="b" * 64)
        out_b = self.root / "preread_mismatch.json"
        with redirect_stdout(io.StringIO()):
            rc_b = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(staged_p),
                    "--preread-contract",
                    str(contract_p),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--json-out",
                    str(out_b),
                ]
            )
        self.assertEqual(rc_b, 2)
        self.assertIn("PREREAD_CONTRACT_HASH_MISMATCH", json.loads(out_b.read_text(encoding="utf-8"))["error_codes"])

    def test_preread_contract_rejects_coverage_pollution_and_temp_paths(self):
        contract_p, contract_sha, *_ = self._make_preread_fixture()
        staged_p = self.staged / "S26Q4_705.md"
        staged_p.write_text(
            f"""---
tags:
  - Area/人工智能
mn_roots:
  - {ROOT_A}
prereadCoverage: bad
状态: 生长中
创建: 2026-12-29
更新: 2026-12-29
publish: false
---
# 污染测试

## 过拟合

引用临时路径 ~/.local/state/knowledge-qa/prereads/demo/V2.svg 与 knowledge-jobs/KJ-1/x.md。

## 开放问题

- 无[^1]。

[^1]: `原文直接支持`｜p.10, [过拟合定义](marginnote4app://note/{CARD_A1})
""",
            encoding="utf-8",
        )
        self._sign_verdict_for(
            staged_p,
            ticket_id="QA-PREREAD-705",
            preread_contract_sha256=contract_sha,
        )
        out_p = self.root / "preread_leak.json"
        with redirect_stdout(io.StringIO()):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--files",
                    str(staged_p),
                    "--preread-contract",
                    str(contract_p),
                    "--qa-verdict",
                    str(self.verdict_dir),
                    "--moc-json",
                    str(self.moc_p),
                    "--rel-json",
                    str(self.rel_p),
                    "--json-out",
                    str(out_p),
                ]
            )
        self.assertEqual(rc, 2)
        codes = json.loads(out_p.read_text(encoding="utf-8"))["error_codes"]
        self.assertIn("PREREAD_COVERAGE_POLLUTION", codes)
        self.assertIn("PREREAD_TEMP_PATH_LEAK", codes)


if __name__ == "__main__":
    unittest.main()
