#!/usr/bin/env python3
"""Unit tests for ob_topic_apply.py."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ob_topic_apply as apply_mod  # noqa: E402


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

    def tearDown(self):
        self.tmpdir.cleanup()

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

        # Staged update omits publish and weave-reading-id -> must preserve both!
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

        out_json = self.root / "apply_report.json"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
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
        self.assertIn("weave-reading-id: tk-ir-999", disk_001)
        self.assertIn("publish: true", disk_001)
        self.assertIn("mn_cited_digest:", disk_001)
        n1 = next(n for n in rep["notes"] if n["stem"] == "S26Q4_001")
        self.assertEqual(n1["action"], "updated")
        self.assertEqual(n1["new_cards_remaining"], 0)
        self.assertEqual(len(n1["digest"]), 12)
        self.assertTrue(n1["sha256_ok"])
        self.assertIn("PASS", buf.getvalue())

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
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = apply_mod.main(
                [
                    "--vault",
                    str(self.vault),
                    "--staged-dir",
                    str(self.staged),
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

正文分析（见 [[S26Q4_030|基准]] 与 [[S26Q4_030#基准主张|基准主张]]）。

{long_sent}

{fn_refs}

{fn_defs}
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
                    "--no-digest",
                ]
            )
        self.assertEqual(rc, 0, msg=buf.getvalue())
        out = buf.getvalue()
        self.assertIn("PASS", out)
        self.assertIn("括号补丁双链", out)
        self.assertIn("超长单句", out)
        self.assertIn("脚注偏密", out)


if __name__ == "__main__":
    unittest.main()
