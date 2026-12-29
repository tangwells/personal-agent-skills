#!/usr/bin/env python3
"""Unit tests for socratic_ir.py v3 — all fixtures live in tempfile.TemporaryDirectory().

Never touches the real Obsidian vault. Apply-mode invocations pass
--force-offline --no-reload so no Obsidian CLI / plugin reload side effects occur.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import socratic_ir as si  # noqa: E402


def oracle_local_day_start_utc_iso(date_key: str) -> str:
    """Independent stdlib oracle for local calendar midnight converted to UTC ISO."""
    dt = datetime.strptime(date_key, "%Y-%m-%d")
    local_tz = datetime.now().astimezone().tzinfo
    return dt.replace(tzinfo=local_tz).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def oracle_local_date_key(iso_value: str) -> str:
    """Independent stdlib oracle mapping date-only or ISO timestamp to local YYYY-MM-DD."""
    text = iso_value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        datetime.strptime(text, "%Y-%m-%d")
        return text
    norm = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    dt = datetime.fromisoformat(norm)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().strftime("%Y-%m-%d")


def oracle_today_date_key() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def oracle_date_add_days(date_key: str, days: int) -> str:
    return (datetime.strptime(date_key, "%Y-%m-%d") + timedelta(days=days)).strftime("%Y-%m-%d")


OR_TOPIC_MD = """---
tags:
  - Area/生产系统与仿真
aliases:
  - 运筹学
mn_roots:
  - f0000000-0000-4000-8000-000000000001
  - F0000000-0000-4000-8000-000000000002
状态: 生长中
---
# 运筹学

## 运筹模型以目标与约束形式化决策，严分可行解与最优解

正文 [^1]。

## 模型最优不等同实际最优，建模完备性决定结果真伪

```python
def fake():
    # ## 代码块里的假标题不应被解析
    return 1
```

## 开放问题

- **材料缺口示例**：一条开放问题。[^2]

[^1]: `原文直接支持`｜[链接A](marginnote4app://note/F0000000-0000-4000-8000-000000000003)、[链接B](marginnote4app://note/f0000000-0000-4000-8000-000000000003)
[^2]: [开放问题卡](marginnote4app://note/22222222-3333-4444-5555-666666666666)
"""

CONTINUATION_MD = """---
tags:
  - Area/测试
状态: 生长中
---
# 续行题

## 主张甲

正文 [^a] [^b]。

## 开放问题

- 问题 [^c]。

[^a]: [卡A](marginnote4app://note/AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE)
[^b]: 首行
  续行 [卡B](marginnote4app://note/bbbbbbbb-cccc-dddd-eeee-ffffffffffff)
[^c]: [开放](marginnote4app://note/11111111-2222-3333-4444-555555555555)
"""

RELEASE_TOPIC_MD = """---
tags:
  - Area/测试
状态: 生长中
---
# 课题十一

## 主张甲

正文 [^a]。

## 主张乙

正文 [^b]。

## 开放问题

- 问题。

[^a]: [卡A](marginnote4app://note/AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE)
[^b]: [卡B](marginnote4app://note/BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF)
"""


def topic_content(
    topic_id: str,
    title: str,
    status: str = "生长中",
    mn_roots=None,
    h2s=None,
    notes: str = "",
) -> str:
    roots = mn_roots if mn_roots is not None else ["F0000000-0000-4000-8000-000000000001"]
    root_lines = "\n".join(f"  - {r}" for r in roots)
    h2_lines = "\n".join(f"## {h}\n\n正文。\n" for h in (h2s or ["主张甲", "主张乙"]))
    return (
        "---\n"
        "tags:\n"
        "  - Area/测试\n"
        "mn_roots:\n"
        f"{root_lines}\n"
        f"状态: {status}\n"
        "---\n"
        f"# {title}\n\n"
        f"{h2_lines}\n"
        "## 开放问题\n\n"
        "- 一条开放问题。\n\n"
        f"{notes}\n"
    )


def make_point(
    path: str,
    point_id: str,
    *,
    status: str = "new",
    priority=None,
    next_review: str = "2026-12-23T04:00:00.000Z",
    interval: int = 1,
    created_at: str = "2026-12-01T00:00:00.000Z",
    review_count: int = 0,
) -> dict:
    stem = Path(path).stem
    schedule = {
        "status": status,
        "nextReviewAt": next_review,
        "lastReviewedAt": None,
        "intervalDays": interval,
        "snoozeUntil": None,
        "doneReason": None,
    }
    if priority is not None:
        schedule["priorityScore"] = priority
        schedule["manualPriority"] = priority
    return {
        "id": point_id,
        "pointType": "chunk-entry",
        "materialId": f"mat-{stem}",
        "source": {"id": f"mat-{stem}", "type": "markdown", "path": path, "title": stem},
        "timestamps": {
            "createdAt": created_at,
            "updatedAt": created_at,
            "lastInteractionAt": created_at,
        },
        "schedule": schedule,
        "relations": {"topicIds": ["deck-test"], "parentPointId": None, "linkedCardIds": [], "linkedNotePaths": []},
        "userData": {"title": stem, "tags": [], "isStarred": False},
        "stats": {
            "impressionCount": 0,
            "reviewCount": review_count,
            "extractCount": 0,
            "cardCreatedCount": 0,
            "noteCreatedCount": 0,
            "totalReadingTimeMs": 0,
        },
        "metadata": {"sourceTitle": stem, "chunkFilePath": path, "sourcePath": path, "pointTitle": stem},
    }


class SocraticIrTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.vault = Path(self._tmp.name)
        (self.vault / "05_Study").mkdir(parents=True)
        (self.vault / "01_附件" / "weave Incremental reading" / "points").mkdir(parents=True)

    def write_topic(self, topic_id: str, content: str) -> Path:
        path = self.vault / "05_Study" / f"{topic_id}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def write_or_topic(self) -> Path:
        return self.write_topic("S26Q4_026", OR_TOPIC_MD)

    def write_project(self, project_id: str, tags, aliases=None) -> Path:
        tag_lines = "\n".join(f"  - {t}" for t in tags)
        alias_lines = "\n".join(f'  - "{a}"' for a in (aliases or []))
        frontmatter = "---\ntags:\n" + tag_lines + "\n"
        if alias_lines:
            frontmatter += "aliases:\n" + alias_lines + "\n"
        frontmatter += "---\n\n# 描述\n- 名称：(name:: 项目)\n"
        path = self.vault / "04_Project" / f"{project_id}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(frontmatter, encoding="utf-8")
        return path

    def write_deck(self, points: list) -> Path:
        deck_path = self.vault / "01_附件" / "weave Incremental reading" / "points" / "默认专题.irdeck"
        deck = {
            "schemaVersion": 1,
            "topicId": "deck-test",
            "topicName": "默认专题",
            "updatedAt": si.utc_now_iso(),
            "points": points,
        }
        deck_path.write_text(json.dumps(deck, ensure_ascii=False, indent=2), encoding="utf-8")
        return deck_path

    def read_deck(self) -> dict:
        return json.loads(
            (self.vault / "01_附件" / "weave Incremental reading" / "points" / "默认专题.irdeck").read_text(
                encoding="utf-8"
            )
        )

    def state_path(self, topic_id: str) -> Path:
        return self.vault / "01_附件" / "weave Incremental reading" / "socratic-state" / f"{topic_id}.json"

    def write_state(self, topic_id: str, state: dict) -> Path:
        path = self.state_path(topic_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        return path

    def tmp_json(self, data: dict) -> Path:
        path = self.vault / f"incoming-{len(list(self.vault.glob('incoming-*.json')))}.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def write_incoming(self, levels, **extra) -> Path:
        incoming = {
            "subskills": [
                {"id": f"SS{i}", "level": lv, "independentChecks": 0}
                for i, lv in enumerate(levels, start=1)
            ],
            **extra,
        }
        return self.tmp_json(incoming)

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = si.main(argv)
        return code, out.getvalue(), err.getvalue()

    def run_json(self, argv):
        code, out, err = self.run_main(argv)
        self.assertEqual(code, 0, msg=f"stderr: {err}")
        return json.loads(out)

    def record(self, levels, topic_id="S26Q4_026", *, force_same_day=False, input_extra=None, **extra):
        argv = [
            "record", "--vault", str(self.vault), "--topic", topic_id,
            "--state-file", str(self.write_incoming(levels, **(input_extra or {}))),
            "--force-offline", "--no-reload",
        ]
        if force_same_day:
            argv.append("--force-same-day")
        for key, value in extra.items():
            flag = "--" + key.replace("_", "-")
            if value is True:
                argv.append(flag)
            elif value is not False and value is not None:
                argv.extend([flag, str(value)])
        argv.append("--json")
        return self.run_json(argv)

    def backup_dirs(self, label: str):
        root = self.vault / ".obsidian" / "plugins" / "weave-incremental-reading" / "backups" / "socratic-ir"
        if not root.is_dir():
            return []
        return sorted(p for p in root.iterdir() if p.is_dir() and p.name.endswith(f"-{label}"))


class TestParsing(SocraticIrTestCase):
    def test_h2_parsing_ignores_open_questions_and_code_fences(self):
        claims = si.parse_h2_claims(OR_TOPIC_MD)
        self.assertEqual(len(claims), 2)
        self.assertTrue(claims[0].startswith("运筹模型"))
        self.assertTrue(claims[1].startswith("模型最优"))
        self.assertFalse(any("假标题" in c for c in claims))

    def test_frontmatter_and_h1(self):
        fm = si.parse_frontmatter(OR_TOPIC_MD)
        self.assertEqual(fm["状态"], "生长中")
        self.assertEqual(fm["tags"], ["Area/生产系统与仿真"])
        self.assertEqual(len(fm["mn_roots"]), 2)
        self.assertEqual(si.parse_h1_title(OR_TOPIC_MD), "运筹学")

    def test_date_key_helpers(self):
        iso = si.date_key_to_iso("2026-12-23")
        self.assertRegex(iso, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.000Z$")
        self.assertEqual(iso, oracle_local_day_start_utc_iso("2026-12-23"))
        parsed_local = datetime.fromisoformat(iso[:-1] + "+00:00").astimezone()
        self.assertEqual(parsed_local.strftime("%Y-%m-%d %H:%M:%S"), "2026-12-23 00:00:00")
        self.assertEqual(si.date_key_add_days("2026-12-31", 2), "2027-01-02")
        self.assertEqual(si.iso_to_local_date_key("2026-12-26"), "2026-12-26")
        utc_ts = "2026-12-25T23:30:00.000Z"
        self.assertEqual(si.iso_to_local_date_key(utc_ts), oracle_local_date_key(utc_ts))
        with self.assertRaises(ValueError):
            si.parse_date_key("not-a-date")
        self.assertEqual(si.iso_year("2099-01-01T00:00:00.000Z"), 2099)
        self.assertEqual(si.iso_year(None), 0)

    def test_parse_h2_sections_maps_footnotes(self):
        sections = si.parse_h2_sections_with_notes(OR_TOPIC_MD)
        self.assertEqual([s["id"] for s in sections], ["SS1", "SS2"])
        self.assertEqual(
            sections[0]["noteIds"],
            ["F0000000-0000-4000-8000-000000000003"],  # 大小写去重保序
        )
        self.assertEqual(sections[1]["noteIds"], [])
        # 开放问题中的 [^2] 严格排除
        all_ids = [uuid for s in sections for uuid in s["noteIds"]]
        self.assertNotIn("22222222-3333-4444-5555-666666666666", all_ids)

    def test_parse_h2_sections_continuation_lines(self):
        sections = si.parse_h2_sections_with_notes(CONTINUATION_MD)
        self.assertEqual(len(sections), 1)
        self.assertEqual(
            sections[0]["noteIds"],
            [
                "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE",
                "BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF",
            ],
        )


class TestBusinessPriority(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_project(
            "P99_Demo",
            tags=["doing", "Area/设施规划"],
            aliases=["#Project/示例项目甲"],
        )
        self.write_project(
            "P99_Hold",
            tags=["hold", "Area/工作研究"],
            aliases=["#Project/示例项目乙"],
        )

    def test_derive_active_project_label_hit(self):
        self.assertEqual(
            si.derive_business_priority(self.vault, {"tags": ["Project/示例项目甲"]}), 8
        )

    def test_derive_own_doing_tag(self):
        self.assertEqual(
            si.derive_business_priority(self.vault, {"tags": ["doing", "Area/设施规划"]}), 8
        )

    def test_derive_area_only(self):
        self.assertEqual(
            si.derive_business_priority(self.vault, {"tags": ["Area/生产系统与仿真"]}), 5
        )

    def test_derive_hold_project_is_not_active(self):
        # P99_Hold 是 hold，不算活跃 doing 项目 → 无 Area 命中 → 默认 3
        self.assertEqual(
            si.derive_business_priority(self.vault, {"tags": ["Project/示例项目乙"]}), 3
        )

    def test_derive_default(self):
        self.assertEqual(si.derive_business_priority(self.vault, {}), 3)
        self.assertEqual(si.derive_business_priority(self.vault, {"tags": ["Something"]}), 3)


class TestDue(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        for tid, title in [
            ("S26Q1_001", "课题一"),
            ("S26Q1_002", "课题二"),
            ("S26Q1_003", "课题三"),
            ("S26Q1_004", "课题四"),
            ("S26Q1_005", "课题五"),
        ]:
            self.write_topic(tid, topic_content(tid, title))
        self.write_topic("S26Q1_006", topic_content("S26Q1_006", "课题六", status="雏形"))
        self.deck_path = self.write_deck(
            [
                make_point("05_Study/S26Q1_001.md", "c1", priority=9, next_review="2026-12-23T04:00:00.000Z"),
                make_point("05_Study/S26Q1_002.md", "c2", priority=10, next_review="2026-12-24T12:00:00.000Z"),
                make_point("05_Study/S26Q1_003.md", "c3", priority=9, next_review="2099-12-31T16:00:00.000Z"),
                make_point("05_Study/S26Q1_004.md", "c4", status="done", next_review="2026-12-20T04:00:00.000Z"),
                make_point("05_Study/S26Q1_005.md", "c5a", priority=8, next_review="2026-12-23T05:00:00.000Z"),
                make_point("05_Study/S26Q1_005.md", "c5b", priority=8, next_review="2026-12-23T06:00:00.000Z"),
                make_point("05_Study/S26Q1_006.md", "c6", priority=6, next_review="2026-12-23T03:00:00.000Z"),
            ]
        )

    def test_due_sorting_exclusions_and_duplicates(self):
        rep = self.run_json(["due", "--vault", str(self.vault), "--json", "--as-of", "2026-12-23"])
        topics = [it["topicId"] for it in rep["items"]]
        self.assertEqual(topics, ["S26Q1_001", "S26Q1_005", "S26Q1_005", "S26Q1_002"])
        self.assertTrue(rep["items"][0]["isDue"])
        self.assertFalse(rep["items"][-1]["isDue"])
        self.assertEqual([it["frontmatterStatus"] for it in rep["items"]], ["生长中"] * 4)
        self.assertEqual(rep["items"][1]["h1"], "课题五")
        dup_paths = [d["path"] for d in rep["duplicates"]]
        self.assertIn("05_Study/S26Q1_005.md", dup_paths)
        flagged = [it for it in rep["items"] if it["topicId"] == "S26Q1_005"]
        self.assertTrue(all(it["duplicate"] for it in flagged))
        self.assertIsNone(rep["items"][0]["socraticState"]["overallLevel"])
        self.assertFalse(rep["items"][0]["socraticState"]["initialized"])

    def test_due_excludes_stub_topics(self):
        rep = self.run_json(["due", "--vault", str(self.vault), "--json", "--as-of", "2026-12-23"])
        topics = [it["topicId"] for it in rep["items"]]
        self.assertNotIn("S26Q1_006", topics)
        rep_all = self.run_json(
            ["due", "--vault", str(self.vault), "--json", "--as-of", "2026-12-23", "--include-dormant"]
        )
        self.assertNotIn("S26Q1_006", [it["topicId"] for it in rep_all["items"]])

    def test_due_include_dormant(self):
        rep = self.run_json(["due", "--vault", str(self.vault), "--json", "--as-of", "2026-12-23", "--include-dormant"])
        topics = {it["topicId"] for it in rep["items"]}
        self.assertIn("S26Q1_003", topics)
        self.assertIn("S26Q1_004", topics)
        dormant = [it for it in rep["items"] if it["topicId"] == "S26Q1_003"]
        self.assertTrue(all(not it["isDue"] for it in dormant))

    def test_due_limit(self):
        rep = self.run_json(["due", "--vault", str(self.vault), "--json", "--as-of", "2026-12-23", "--limit", "2"])
        self.assertEqual(len(rep["items"]), 2)
        self.assertEqual(rep["items"][0]["topicId"], "S26Q1_001")

    def test_due_reads_socratic_state(self):
        state = si.bootstrap_state("S26Q1_001", "05_Study/S26Q1_001.md", "课题一", ["甲", "乙"])
        state["overallLevel"] = 2
        state["stage"] = "S2"
        self.write_state("S26Q1_001", state)
        rep = self.run_json(["due", "--vault", str(self.vault), "--json", "--as-of", "2026-12-23"])
        first = rep["items"][0]
        self.assertTrue(first["socraticState"]["initialized"])
        self.assertEqual(first["socraticState"]["overallLevel"], 2)
        self.assertEqual(first["socraticState"]["stage"], "S2")


class TestStatusAndInit(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.write_deck([make_point("05_Study/S26Q4_026.md", "chunk-or", priority=9, next_review="2026-12-23T12:00:00.000Z")])

    def test_status_before_init(self):
        rep = self.run_json(["status", "--vault", str(self.vault), "--topic", "S26Q4_026", "--json"])
        self.assertEqual(rep["h1"], "运筹学")
        self.assertEqual(rep["frontmatter"]["状态"], "生长中")
        self.assertEqual(len(rep["h2Claims"]), 2)
        self.assertEqual(rep["h2Claims"][0]["id"], "SS1")
        self.assertEqual(
            rep["h2Claims"][0]["noteIds"], ["F0000000-0000-4000-8000-000000000003"]
        )
        self.assertEqual(rep["h2Claims"][1]["noteIds"], [])
        self.assertTrue(rep["weave"]["present"])
        self.assertEqual(rep["weave"]["schedule"]["status"], "new")
        self.assertFalse(rep["state"]["initialized"])
        preview = rep["state"]["synthesizedPreview"]
        self.assertEqual(preview["overallLevel"], 0)
        self.assertEqual(preview["graduated"], False)
        self.assertEqual(len(preview["subskills"]), 2)

    def test_status_selector_variants(self):
        for selector in ("S26Q4_026.md", "05_Study/S26Q4_026.md", str(self.vault / "05_Study/S26Q4_026.md")):
            rep = self.run_json(["status", "--vault", str(self.vault), "--topic", selector, "--json"])
            self.assertEqual(rep["topicId"], "S26Q4_026", msg=f"selector {selector}")

    def test_init_dry_run_writes_nothing(self):
        rep = self.run_json(["init", "--vault", str(self.vault), "--topic", "S26Q4_026", "--dry-run", "--json"])
        self.assertTrue(rep["commit"]["dryRun"])
        self.assertFalse(self.state_path("S26Q4_026").exists())

    def test_init_creates_state_and_refuses_overwrite(self):
        rep = self.run_json(["init", "--vault", str(self.vault), "--topic", "S26Q4_026", "--force-offline", "--no-reload", "--json"])
        self.assertEqual(rep["action"], "created")
        self.assertEqual(rep["subskillCount"], 2)
        self.assertFalse(rep["triaged"])
        self.assertEqual(rep["subStage"], "S2a")
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(state["schemaVersion"], 3)
        self.assertEqual(state["stage"], "S2")
        self.assertEqual(state["subStage"], "S2a")
        self.assertFalse(state["triaged"])
        self.assertEqual(state["overallLevel"], 0)
        self.assertEqual(state["graduated"], False)
        self.assertIsNone(state["graduatedAt"])
        self.assertEqual(state["subskills"][0]["id"], "SS1")
        self.assertFalse(state["subskills"][0]["deferred"])
        self.assertIsNone(state["subskills"][0]["readAt"])
        self.assertIsNone(state["subskills"][0]["lastCheckedDate"])
        self.assertIsNone(state["subskills"][0]["passedAt"])
        code, _, err = self.run_main(["init", "--vault", str(self.vault), "--topic", "S26Q4_026", "--force-offline", "--no-reload"])
        self.assertEqual(code, 1)
        self.assertIn("already initialized", err)
        rep2 = self.run_json(["init", "--vault", str(self.vault), "--topic", "S26Q4_026", "--force", "--triaged", "--force-offline", "--no-reload", "--json"])
        self.assertEqual(rep2["action"], "overwritten")
        self.assertTrue(rep2["triaged"])
        self.assertEqual(rep2["subStage"], "S2b")

    def test_init_sync_weave_applies_l0_schedule_and_preserves_priority(self):
        rep = self.run_json(["init", "--vault", str(self.vault), "--topic", "S26Q4_026", "--sync-weave", "--force-offline", "--no-reload", "--json"])
        deck = self.read_deck()
        point = deck["points"][0]
        self.assertEqual(point["schedule"]["intervalDays"], 1)
        # 硬规则：已有优先级不被 L0 覆写（旧版会改成 P9）
        self.assertEqual(point["schedule"]["priorityScore"], 9)
        self.assertEqual(point["schedule"]["manualPriority"], 9)
        self.assertEqual(point["userData"]["title"], "[新 · 待分拣] S26Q4_026 运筹学")
        expected_next = oracle_local_day_start_utc_iso(oracle_date_add_days(oracle_today_date_key(), 1))
        self.assertEqual(point["schedule"]["nextReviewAt"], expected_next)
        self.assertIsNone(point["schedule"]["lastReviewedAt"])
        self.assertIn("overallLevel=0", point["metadata"]["notes"])
        self.assertTrue(rep["syncWeave"])

    def test_init_sync_weave_derives_priority_when_absent(self):
        self.write_deck([make_point("05_Study/S26Q4_026.md", "chunk-or", priority=None)])
        rep = self.run_json(["init", "--vault", str(self.vault), "--topic", "S26Q4_026", "--sync-weave", "--force-offline", "--no-reload", "--json"])
        point = self.read_deck()["points"][0]
        self.assertEqual(point["schedule"]["priorityScore"], 5)  # Area/生产系统与仿真 → P5
        self.assertEqual(point["schedule"]["manualPriority"], 5)
        self.assertEqual(rep["pointUpdate"]["priorityScore"], 5)


class TestRecord(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.deck_path = self.write_deck(
            [make_point("05_Study/S26Q4_026.md", "chunk-or", status="new", priority=8, next_review="2026-12-20T04:00:00.000Z")]
        )

    def test_record_s2_ladder_never_overwrites_priority(self):
        expected = {
            0: (1, "[S2 · 读0/2 · 通0/2]"),
            1: (1, "[S2 · 读2/2 · 通0/2]"),
            2: (1, "[S2 · 读2/2 · 通0/2]"),
            3: (2, "[S2 · 读2/2 · 通0/2]"),
        }
        for level, (interval, prefix) in expected.items():
            rep = self.record([level, level], triaged=True, today="2026-12-26")
            self.assertEqual(rep["overallLevel"], level)
            self.assertEqual(rep["stage"], "S2")
            self.assertEqual(rep["subStage"], "S2b")
            self.assertEqual(rep["intervalDays"], interval)
            self.assertEqual(rep["priorityScore"], 8, msg=f"level {level} must not overwrite P8")
            point = self.read_deck()["points"][0]
            self.assertEqual(point["schedule"]["priorityScore"], 8)
            self.assertEqual(point["schedule"]["manualPriority"], 8)
            self.assertEqual(point["schedule"]["intervalDays"], interval)
            self.assertEqual(point["userData"]["title"], f"{prefix} S26Q4_026 运筹学")
            expected_next = oracle_local_day_start_utc_iso(oracle_date_add_days("2026-12-26", interval))
            self.assertEqual(point["schedule"]["nextReviewAt"], expected_next)
            state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
            self.assertEqual(state["schemaVersion"], 3)
            self.assertEqual(state["graduated"], False)
            self.assertIsNone(state["subskills"][0]["passedAt"])

    def test_record_mixed_levels_use_focus_ladder(self):
        rep = self.record([4, 2], triaged=True, force_same_day=True, today="2026-12-26")
        self.assertEqual(rep["stage"], "S2")
        self.assertEqual(rep["subStage"], "S2b")
        self.assertEqual(rep["intervalDays"], 2)  # 新晋 L4 但仍有 <4 → +2d
        self.assertEqual(rep["passedCount"], 1)
        self.assertEqual(rep["readCount"], 2)
        point = self.read_deck()["points"][0]
        self.assertEqual(point["userData"]["title"], "[S2 · 读2/2 · 通1/2] S26Q4_026 运筹学")
        self.assertEqual(point["schedule"]["priorityScore"], 8)
        # SS1 达 L4 应记录 passedAt，SS2 不记录
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertIsNotNone(state["subskills"][0]["passedAt"])
        self.assertIsNone(state["subskills"][1]["passedAt"])

    def test_record_all_l4_enters_s3(self):
        rep = self.record([4, 4], force_same_day=True)
        self.assertEqual(rep["stage"], "S3")
        self.assertEqual(rep["subStage"], "S3")
        self.assertEqual(rep["intervalDays"], 7)
        self.assertEqual(rep["passedCount"], 2)
        point = self.read_deck()["points"][0]
        self.assertEqual(point["userData"]["title"], "[L4/5 · S3 待压测] S26Q4_026 运筹学")
        self.assertEqual(point["schedule"]["priorityScore"], 8)
        expected_next = oracle_local_day_start_utc_iso(oracle_date_add_days(oracle_today_date_key(), 7))
        self.assertEqual(point["schedule"]["nextReviewAt"], expected_next)
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertTrue(all(s["passedAt"] is not None for s in state["subskills"]))

    def test_record_all_l5_without_graduation_stays_s3(self):
        rep = self.record([5, 5], force_same_day=True)
        self.assertEqual(rep["stage"], "S3")
        self.assertEqual(rep["intervalDays"], 7)
        self.assertFalse(rep["dormant"])
        point = self.read_deck()["points"][0]
        self.assertEqual(point["userData"]["title"], "[L4/5 · S3 待压测] S26Q4_026 运筹学")

    def test_record_passed_at_cleared_when_dropping_below_l4(self):
        self.record([4, 4], force_same_day=True)
        self.record([3, 4], force_same_day=True)
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertIsNone(state["subskills"][0]["passedAt"])
        self.assertIsNotNone(state["subskills"][1]["passedAt"])

    def test_record_explicit_priority_updates(self):
        rep = self.record([2, 2], priority=10, force_same_day=True)
        self.assertEqual(rep["priorityScore"], 10)
        point = self.read_deck()["points"][0]
        self.assertEqual(point["schedule"]["priorityScore"], 10)
        self.assertEqual(point["schedule"]["manualPriority"], 10)

    def test_record_explicit_overrides(self):
        rep = self.record([2, 2], interval_days=5, schedule_date="2026-12-31", force_same_day=True)
        self.assertEqual(rep["intervalDays"], 5)
        self.assertEqual(rep["nextReviewAt"], oracle_local_day_start_utc_iso("2026-12-31"))
        point = self.read_deck()["points"][0]
        self.assertEqual(point["schedule"]["intervalDays"], 5)
        self.assertEqual(point["schedule"]["nextReviewAt"], oracle_local_day_start_utc_iso("2026-12-31"))

    def test_record_title_prefix_idempotent(self):
        incoming = self.write_incoming([1, 1])
        for _ in range(2):
            self.run_json(
                ["record", "--vault", str(self.vault), "--topic", "S26Q4_026",
                 "--state-file", str(incoming), "--triaged", "--force-offline", "--no-reload", "--json"]
            )
        deck = self.read_deck()
        title = deck["points"][0]["userData"]["title"]
        self.assertEqual(title.count("[S2 · 读2/2 · 通0/2]"), 1)
        self.assertTrue(title.startswith("[S2 · 读2/2 · 通0/2] S26Q4_026 运筹学"))

    def test_record_dry_run_writes_nothing(self):
        deck_before = self.deck_path.read_text(encoding="utf-8")
        incoming = self.write_incoming([1, 1], nextFocus=["SS1"], historyEntry={"kind": "probe"})
        rep = self.run_json(
            ["record", "--vault", str(self.vault), "--topic", "S26Q4_026",
             "--state-file", str(incoming), "--dry-run", "--json"]
        )
        self.assertTrue(rep["commit"]["dryRun"])
        self.assertTrue(rep["pointUpdate"]["changes"])
        self.assertEqual(self.deck_path.read_text(encoding="utf-8"), deck_before)
        self.assertFalse(self.state_path("S26Q4_026").exists())

    def test_record_partial_update_merge(self):
        first = self.write_incoming([0, 0], nextFocus=["SS2"])
        self.run_json(
            ["record", "--vault", str(self.vault), "--topic", "S26Q4_026",
             "--state-file", str(first), "--force-offline", "--no-reload", "--json"]
        )
        second = self.tmp_json(
            {
                "subskills": [{"id": "SS2", "level": 3, "independentChecks": 1}],
                "historyEntry": {"kind": "closed-book"},
                "mnFlashcardQueue": [{"id": "fc1", "prompt": "可行解？"}],
                "nextFocus": ["SS2"],
            }
        )
        rep = self.run_json(
            ["record", "--vault", str(self.vault), "--topic", "S26Q4_026",
             "--state-file", str(second), "--force-same-day", "--force-offline", "--no-reload", "--json"]
        )
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        levels = {s["id"]: s["level"] for s in state["subskills"]}
        self.assertEqual(levels, {"SS1": 0, "SS2": 3})
        self.assertEqual(state["overallLevel"], 0)
        self.assertEqual(state["nextFocus"], ["SS2"])
        self.assertEqual(len(state["history"]), 1)
        self.assertEqual(len(state["mnFlashcardQueue"]), 1)
        self.assertIn("subskillLevels", rep["stateDiff"])

    def test_record_rejects_invalid_level(self):
        incoming = self.write_incoming([6, 0])
        code, _, err = self.run_main(
            ["record", "--vault", str(self.vault), "--topic", "S26Q4_026",
             "--state-file", str(incoming), "--force-offline", "--no-reload"]
        )
        self.assertEqual(code, 1)
        self.assertIn("0..5", err)

    def test_record_fails_on_duplicates_and_pick_first(self):
        self.write_deck(
            [
                make_point("05_Study/S26Q4_026.md", "chunk-a", next_review="2026-12-23T01:00:00.000Z"),
                make_point("05_Study/S26Q4_026.md", "chunk-b", next_review="2026-12-23T02:00:00.000Z"),
            ]
        )
        incoming = self.write_incoming([1, 1])
        code, _, err = self.run_main(
            ["record", "--vault", str(self.vault), "--topic", "S26Q4_026",
             "--state-file", str(incoming), "--force-offline", "--no-reload"]
        )
        self.assertEqual(code, 1)
        self.assertIn("dedupe", err)
        rep = self.run_json(
            ["record", "--vault", str(self.vault), "--topic", "S26Q4_026",
             "--state-file", str(incoming), "--pick-first", "--force-offline", "--no-reload", "--json"]
        )
        self.assertEqual(rep["pointUpdate"]["pointId"], "chunk-a")

    def test_record_fails_when_no_point(self):
        self.write_deck([])
        incoming = self.write_incoming([0, 0])
        code, _, err = self.run_main(
            ["record", "--vault", str(self.vault), "--topic", "S26Q4_026",
             "--state-file", str(incoming), "--force-offline", "--no-reload"]
        )
        self.assertEqual(code, 1)
        self.assertIn("No chunk-entry point", err)

    def test_record_graduated_reexam_direct_regraduate(self):
        self.record([4, 4], force_same_day=True)
        self.run_json(["graduate", "--vault", str(self.vault), "--topic", "S26Q4_026",
                       "--force-offline", "--no-reload", "--json"])
        before = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        rep = self.record([4, 4])
        self.assertEqual(rep["stage"], "S4")
        self.assertEqual(rep["subStage"], "S4")
        self.assertTrue(rep["graduated"])
        self.assertTrue(rep["dormant"])
        self.assertEqual(rep["nextReviewAt"], si.DORMANT_ISO)
        point = self.read_deck()["points"][0]
        self.assertEqual(point["schedule"]["status"], "suspended")
        self.assertEqual(point["schedule"]["nextReviewAt"], si.DORMANT_ISO)
        self.assertEqual(point["schedule"]["intervalDays"], 0)
        self.assertEqual(point["userData"]["title"], "[L5/5 · 常青已毕业] S26Q4_026 运筹学")
        self.assertEqual(point["schedule"]["priorityScore"], 8)
        after = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(after["graduatedAt"], before["graduatedAt"])  # 保留首次毕业时间

    def test_record_require_s3_keeps_s3_for_graduated(self):
        self.record([4, 4], force_same_day=True)
        self.run_json(["graduate", "--vault", str(self.vault), "--topic", "S26Q4_026",
                       "--force-offline", "--no-reload", "--json"])
        rep = self.record([4, 4], require_s3=True)
        self.assertEqual(rep["stage"], "S3")
        self.assertFalse(rep["dormant"])
        self.assertTrue(rep["graduated"])
        point = self.read_deck()["points"][0]
        self.assertEqual(point["schedule"]["status"], "learning")
        expected_next = oracle_local_day_start_utc_iso(oracle_date_add_days(oracle_today_date_key(), 7))
        self.assertEqual(point["schedule"]["nextReviewAt"], expected_next)
        self.assertEqual(point["userData"]["title"], "[L4/5 · S3 待压测] S26Q4_026 运筹学")

    def test_record_fm_evergreen_treated_as_graduated(self):
        self.write_topic("S26Q4_026", OR_TOPIC_MD.replace("状态: 生长中", "状态: 常青"))
        rep = self.record([4, 4], force_same_day=True)
        self.assertEqual(rep["stage"], "S4")
        self.assertTrue(rep["graduated"])
        self.assertTrue(rep["dormant"])
        point = self.read_deck()["points"][0]
        self.assertEqual(point["schedule"]["status"], "suspended")
        self.assertEqual(point["userData"]["title"], "[L5/5 · 常青已毕业] S26Q4_026 运筹学")
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertIsNotNone(state["graduatedAt"])


class TestGraduate(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.write_deck(
            [make_point("05_Study/S26Q4_026.md", "chunk-or", priority=5, next_review="2026-12-25T04:00:00.000Z")]
        )
        self.record([4, 4], force_same_day=True)

    def test_graduate_parks_point_at_2099(self):
        rep = self.run_json(["graduate", "--vault", str(self.vault), "--topic", "S26Q4_026",
                             "--force-offline", "--no-reload", "--json"])
        self.assertEqual(rep["stage"], "S4")
        self.assertTrue(rep["graduated"])
        self.assertRegex(rep["graduatedAt"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
        point = self.read_deck()["points"][0]
        self.assertEqual(point["schedule"]["status"], "suspended")
        self.assertEqual(point["schedule"]["nextReviewAt"], si.DORMANT_ISO)
        self.assertEqual(point["schedule"]["intervalDays"], 0)
        self.assertEqual(point["schedule"]["priorityScore"], 5)  # 不覆写业务优先级
        self.assertEqual(point["userData"]["title"], "[L5/5 · 常青已毕业] S26Q4_026 运筹学")
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(state["stage"], "S4")
        self.assertTrue(state["graduated"])
        self.assertEqual(state["subskills"][0]["level"], 4)
        self.assertIsNotNone(state["subskills"][0]["passedAt"])  # 保留 passedAt
        backups = self.backup_dirs("graduate")
        self.assertGreaterEqual(len(backups), 1)
        self.assertTrue((backups[-1] / "默认专题.irdeck").is_file())

    def test_graduate_requires_all_h2_ge_4(self):
        self.record([3, 4])
        code, _, err = self.run_main(
            ["graduate", "--vault", str(self.vault), "--topic", "S26Q4_026", "--force-offline", "--no-reload"]
        )
        self.assertEqual(code, 1)
        self.assertIn("L3", err)

    def test_graduate_dry_run_writes_nothing(self):
        deck_before = self.read_deck()
        rep = self.run_json(["graduate", "--vault", str(self.vault), "--topic", "S26Q4_026",
                             "--dry-run", "--json"])
        self.assertTrue(rep["commit"]["dryRun"])
        self.assertEqual(self.read_deck()["points"][0]["schedule"]["status"], deck_before["points"][0]["schedule"]["status"])
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(state["stage"], "S3")


def topic_with_extra_h2(extra_h2s):
    lines = OR_TOPIC_MD.splitlines()
    insert_at = lines.index("## 开放问题")
    extra = []
    for h in extra_h2s:
        extra.extend([f"## {h}", "", "新增正文。", ""])
    return "\n".join(lines[:insert_at] + extra + lines[insert_at:]) + "\n"


class TestSyncH2(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.write_deck(
            [make_point("05_Study/S26Q4_026.md", "chunk-or", priority=5, next_review="2026-12-25T04:00:00.000Z")]
        )
        self.record([4, 4], triaged=True, force_same_day=True)
        self.run_json(["graduate", "--vault", str(self.vault), "--topic", "S26Q4_026",
                       "--force-offline", "--no-reload", "--json"])

    def test_sync_h2_appends_new_h2_and_reactivates_point(self):
        self.write_topic("S26Q4_026", topic_with_extra_h2(["主张丙"]))
        before = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        rep = self.run_json(["sync-h2", "--vault", str(self.vault), "--topic", "S26Q4_026",
                             "--force-offline", "--no-reload", "--json"])
        self.assertTrue(rep["changed"])
        self.assertEqual(rep["addedCount"], 1)
        self.assertEqual(rep["subskillCount"], 3)
        self.assertEqual(rep["stage"], "S2")
        self.assertTrue(rep["reactivatedWeave"])
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual([s["id"] for s in state["subskills"]], ["SS1", "SS2", "SS3"])
        self.assertEqual(state["subskills"][2]["level"], 0)
        self.assertEqual(state["subskills"][2]["h2"], "主张丙")
        # 旧 H2 的 level 与 passedAt 绝不被重置
        self.assertEqual(state["subskills"][0]["level"], before["subskills"][0]["level"])
        self.assertEqual(state["subskills"][0]["passedAt"], before["subskills"][0]["passedAt"])
        self.assertEqual(state["subskills"][1]["level"], before["subskills"][1]["level"])
        self.assertTrue(state["graduated"])
        point = self.read_deck()["points"][0]
        self.assertEqual(point["schedule"]["status"], "learning")
        expected_next = oracle_local_day_start_utc_iso(oracle_date_add_days(oracle_today_date_key(), 1))
        self.assertEqual(point["schedule"]["nextReviewAt"], expected_next)
        self.assertEqual(point["schedule"]["intervalDays"], 1)
        self.assertEqual(point["userData"]["title"], "[S2 · 读2/3 · 通2/3] S26Q4_026 运筹学")
        self.assertEqual(point["schedule"]["priorityScore"], 5)

    def test_sync_h2_reexam_then_direct_regraduate(self):
        self.write_topic("S26Q4_026", topic_with_extra_h2(["主张丙"]))
        self.run_json(["sync-h2", "--vault", str(self.vault), "--topic", "S26Q4_026",
                       "--force-offline", "--no-reload", "--json"])
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        graduated_before = state["graduatedAt"]
        rep = self.record([4, 4, 4], force_same_day=True)
        self.assertEqual(rep["stage"], "S4")
        self.assertTrue(rep["dormant"])
        point = self.read_deck()["points"][0]
        self.assertEqual(point["schedule"]["status"], "suspended")
        self.assertEqual(point["schedule"]["nextReviewAt"], si.DORMANT_ISO)
        self.assertEqual(point["userData"]["title"], "[L5/5 · 常青已毕业] S26Q4_026 运筹学")
        state = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(state["graduatedAt"], graduated_before)

    def test_sync_h2_noop_when_no_new_h2(self):
        deck_before = self.read_deck()
        rep = self.run_json(["sync-h2", "--vault", str(self.vault), "--topic", "S26Q4_026",
                             "--force-offline", "--no-reload", "--json"])
        self.assertFalse(rep["changed"])
        self.assertEqual(rep["addedCount"], 0)
        self.assertEqual(self.read_deck()["points"][0]["schedule"], deck_before["points"][0]["schedule"])
        self.assertEqual(self.backup_dirs("sync-h2"), [])

    def test_sync_h2_non_graduated_only_appends_state(self):
        self.write_topic("S26Q1_020", topic_content("S26Q1_020", "课题二十"))
        self.write_deck([make_point("05_Study/S26Q1_020.md", "chunk-t20")])
        self.record([2, 2], topic_id="S26Q1_020", force_same_day=True)
        self.write_topic("S26Q1_020", topic_content("S26Q1_020", "课题二十", h2s=["主张甲", "主张乙", "主张丙"]))
        rep = self.run_json(["sync-h2", "--vault", str(self.vault), "--topic", "S26Q1_020",
                             "--force-offline", "--no-reload", "--json"])
        self.assertEqual(rep["addedCount"], 1)
        self.assertFalse(rep["reactivatedWeave"])
        state = json.loads(self.state_path("S26Q1_020").read_text(encoding="utf-8"))
        self.assertEqual(len(state["subskills"]), 3)
        self.assertEqual(state["subskills"][2]["level"], 0)
        point = self.read_deck()["points"][0]
        self.assertNotEqual(point["schedule"]["status"], "learning")


class TestPruneStubs(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_topic("S26Q1_005", topic_content("S26Q1_005", "课题五", status="雏形"))
        self.write_topic("S26Q4_003", topic_content("S26Q4_003", "课题三", status="雏形"))
        self.write_topic("S26Q4_026", topic_content("S26Q4_026", "课题廿六"))
        self.deck_path = self.write_deck(
            [
                make_point("05_Study/S26Q1_005.md", "p-stub-a", next_review="2026-12-23T01:00:00.000Z"),
                make_point("05_Study/S26Q4_003.md", "p-stub-b", next_review="2099-01-01T00:00:00.000Z"),
                make_point("05_Study/S26Q4_026.md", "p-keep", priority=5, next_review="2026-12-23T02:00:00.000Z"),
            ]
        )

    def test_prune_stubs_dry_run_then_apply(self):
        before = self.deck_path.read_text(encoding="utf-8")
        rep = self.run_json(["prune-stubs", "--vault", str(self.vault), "--dry-run", "--json"])
        self.assertEqual(rep["removedCount"], 2)
        self.assertEqual({r["path"] for r in rep["removed"]},
                         {"05_Study/S26Q1_005.md", "05_Study/S26Q4_003.md"})
        self.assertEqual(self.deck_path.read_text(encoding="utf-8"), before)

        rep2 = self.run_json(["prune-stubs", "--vault", str(self.vault),
                              "--force-offline", "--no-reload", "--json"])
        self.assertEqual(rep2["removedCount"], 2)
        self.assertEqual(rep2["remainingCount"], 1)
        deck = self.read_deck()
        self.assertEqual([p["id"] for p in deck["points"]], ["p-keep"])
        index_path = self.vault / ".obsidian" / "plugins" / "weave-incremental-reading" / "cache" / "incremental-reading" / "point-files-index.json"
        self.assertTrue(index_path.is_file())
        index = json.loads(index_path.read_text(encoding="utf-8"))
        entry = next(f for f in index["files"] if f["topicName"] == "默认专题")
        self.assertEqual(entry["pointCount"], 1)
        backups = self.backup_dirs("prune-stubs")
        self.assertGreaterEqual(len(backups), 1)
        self.assertTrue((backups[-1] / "默认专题.irdeck").is_file())

    def test_due_and_export_filter_stubs(self):
        due = self.run_json(["due", "--vault", str(self.vault), "--json", "--as-of", "2026-12-23"])
        self.assertEqual([it["topicId"] for it in due["items"]], ["S26Q4_026"])
        exp = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        active_ids = [t["topicId"] for t in exp["activeTopics"]]
        self.assertEqual(active_ids, ["S26Q4_026"])
        self.assertNotIn("S26Q1_005", exp["dormantTopicIds"])
        self.assertNotIn("S26Q4_003", exp["dormantTopicIds"])

    def test_prune_stubs_noop(self):
        self.write_deck([make_point("05_Study/S26Q4_026.md", "p-keep")])
        rep = self.run_json(["prune-stubs", "--vault", str(self.vault),
                             "--force-offline", "--no-reload", "--json"])
        self.assertEqual(rep["removedCount"], 0)
        self.assertFalse(rep["commit"].get("changed"))
        self.assertEqual(self.backup_dirs("prune-stubs"), [])


class TestSetPriority(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.deck_path = self.write_deck(
            [make_point("05_Study/S26Q4_026.md", "chunk-or", priority=9, next_review="2026-12-23T12:00:00.000Z")]
        )

    def test_set_priority_explicit(self):
        rep = self.run_json(["set-priority", "--vault", str(self.vault), "--topic", "S26Q4_026",
                             "--priority", "8", "--force-offline", "--no-reload", "--json"])
        self.assertEqual(rep["priorityBefore"], 9)
        self.assertEqual(rep["priorityAfter"], 8)
        point = self.read_deck()["points"][0]
        self.assertEqual(point["schedule"]["priorityScore"], 8)
        self.assertEqual(point["schedule"]["manualPriority"], 8)
        self.assertGreaterEqual(len(self.backup_dirs("set-priority")), 1)

    def test_set_priority_auto_area_default(self):
        rep = self.run_json(["set-priority", "--vault", str(self.vault), "--topic", "S26Q4_026",
                             "--auto", "--force-offline", "--no-reload", "--json"])
        self.assertEqual(rep["priorityAfter"], 5)
        point = self.read_deck()["points"][0]
        self.assertEqual(point["schedule"]["priorityScore"], 5)

    def test_set_priority_auto_active_project(self):
        self.write_project("P99_Demo", tags=["doing"], aliases=["#Project/示例项目甲"])
        md = OR_TOPIC_MD.replace(
            "  - Area/生产系统与仿真", "  - Area/生产系统与仿真\n  - Project/示例项目甲"
        )
        self.write_topic("S26Q4_026", md)
        rep = self.run_json(["set-priority", "--vault", str(self.vault), "--topic", "S26Q4_026",
                             "--auto", "--force-offline", "--no-reload", "--json"])
        self.assertEqual(rep["priorityAfter"], 8)

    def test_set_priority_invalid_and_dry_run(self):
        code, _, err = self.run_main(
            ["set-priority", "--vault", str(self.vault), "--topic", "S26Q4_026",
             "--priority", "11", "--force-offline", "--no-reload"]
        )
        self.assertEqual(code, 1)
        self.assertIn("between 1 and 10", err)
        rep = self.run_json(["set-priority", "--vault", str(self.vault), "--topic", "S26Q4_026",
                             "--priority", "8", "--dry-run", "--json"])
        self.assertTrue(rep["commit"]["dryRun"])
        self.assertEqual(self.read_deck()["points"][0]["schedule"]["priorityScore"], 9)


class TestDedupe(SocraticIrTestCase):
    def test_dedupe_dry_run_keeps_canonical(self):
        self.write_topic("S26Q1_006", topic_content("S26Q1_006", "课题六"))
        self.deck_path = self.write_deck(
            [
                make_point("05_Study/S26Q1_006.md", "d1", review_count=3, priority=5, created_at="2026-12-02T00:00:00.000Z"),
                make_point("05_Study/S26Q1_006.md", "d2", review_count=9, priority=3, created_at="2026-12-03T00:00:00.000Z"),
                make_point("05_Study/S26Q1_006.md", "d3", review_count=9, priority=3, created_at="2026-12-01T00:00:00.000Z"),
                make_point("05_Study/S26Q1_005.md", "d4"),
            ]
        )
        before = self.deck_path.read_text(encoding="utf-8")
        rep = self.run_json(["dedupe", "--vault", str(self.vault), "--dry-run", "--json"])
        self.assertEqual(rep["removedCount"], 2)
        group = rep["groups"][0]
        self.assertEqual(group["path"], "05_Study/S26Q1_006.md")
        self.assertEqual(group["keeperId"], "d3")
        self.assertEqual(set(group["removedIds"]), {"d1", "d2"})
        self.assertEqual(self.deck_path.read_text(encoding="utf-8"), before)

    def test_dedupe_apply_removes_extras_and_backs_up(self):
        self.write_topic("S26Q1_006", topic_content("S26Q1_006", "课题六"))
        self.deck_path = self.write_deck(
            [
                make_point("05_Study/S26Q1_006.md", "d1", review_count=3),
                make_point("05_Study/S26Q1_006.md", "d2", review_count=9),
                make_point("05_Study/S26Q1_006.md", "d3", review_count=9),
            ]
        )
        rep = self.run_json(["dedupe", "--vault", str(self.vault), "--force-offline", "--no-reload", "--json"])
        deck = self.read_deck()
        self.assertEqual([p["id"] for p in deck["points"]], ["d2"])
        self.assertEqual(rep["removedCount"], 2)
        backups = self.backup_dirs("dedupe")
        self.assertEqual(len(backups), 1)
        self.assertTrue((backups[0] / "默认专题.irdeck").is_file())

    def test_dedupe_tie_prefers_earliest_created_then_lower_index(self):
        self.write_topic("S26Q1_006", topic_content("S26Q1_006", "课题六"))
        self.deck_path = self.write_deck(
            [
                make_point("05_Study/S26Q1_006.md", "d1", review_count=2, priority=5, created_at="2026-12-02T00:00:00.000Z"),
                make_point("05_Study/S26Q1_006.md", "d2", review_count=2, priority=5, created_at="2026-12-01T00:00:00.000Z"),
                make_point("05_Study/S26Q1_006.md", "d3", review_count=2, priority=5, created_at="2026-12-01T00:00:00.000Z"),
            ]
        )
        rep = self.run_json(["dedupe", "--vault", str(self.vault), "--dry-run", "--json"])
        self.assertEqual(rep["groups"][0]["keeperId"], "d2")

    def test_dedupe_no_duplicates_is_noop(self):
        self.write_topic("S26Q1_006", topic_content("S26Q1_006", "课题六"))
        self.deck_path = self.write_deck([make_point("05_Study/S26Q1_006.md", "d1")])
        rep = self.run_json(["dedupe", "--vault", str(self.vault), "--force-offline", "--no-reload", "--json"])
        self.assertEqual(rep["removedCount"], 0)
        self.assertFalse(rep["commit"].get("changed"))
        self.assertEqual(self.backup_dirs("dedupe"), [])


class TestExportPriorities(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.write_topic("S26Q1_007", topic_content("S26Q1_007", "课题七", status="常青"))
        self.write_topic("S26Q1_008", topic_content("S26Q1_008", "课题八"))
        self.write_topic("S26Q1_009", topic_content("S26Q1_009", "课题九"))
        self.write_topic(
            "S26Q1_010",
            "---\ntags:\n  - Area/测试\n状态: 生长中\n---\n"
            "# 课题十\n\n## 主张丙\n\n正文 [^9]。\n\n## 开放问题\n\n- 问题。\n\n"
            "[^9]: [引用](marginnote4app://note/F0000000-0000-4000-8000-000000000004)\n",
        )
        self.deck_path = self.write_deck(
            [
                make_point("05_Study/S26Q4_026.md", "e1", priority=9, next_review="2026-12-23T12:00:00.000Z", review_count=1),
                make_point("05_Study/S26Q1_007.md", "e2", priority=7, next_review="2026-12-10T12:00:00.000Z", review_count=5),
                make_point("05_Study/S26Q1_008.md", "e3", priority=5, next_review="2099-01-01T16:00:00.000Z"),
                make_point("05_Study/S26Q1_009.md", "e4", status="done", next_review="2026-12-20T04:00:00.000Z"),
                make_point("05_Study/S26Q1_010.md", "e5a", priority=2, next_review="2026-12-11T12:00:00.000Z", review_count=0),
                make_point("05_Study/S26Q1_010.md", "e5b", priority=8, next_review="2026-12-11T12:00:00.000Z", review_count=0),
            ]
        )

    def test_export_priorities_structure_and_sorting(self):
        state = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["甲", "乙"])
        state["overallLevel"] = 2
        state["stage"] = "S2"
        self.write_state("S26Q4_026", state)

        deck_before = self.deck_path.read_text(encoding="utf-8")
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertEqual(rep["schemaVersion"], 2)
        self.assertEqual(rep["releaseMinLevel"], 1)
        self.assertEqual(rep["sourceDeck"], "默认专题.irdeck")
        self.assertRegex(rep["generatedAt"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
        self.assertEqual(self.deck_path.read_text(encoding="utf-8"), deck_before)

        ids = [t["topicId"] for t in rep["activeTopics"]]
        self.assertEqual(ids, ["S26Q4_026", "S26Q1_010", "S26Q1_007"])
        self.assertEqual(sorted(rep["dormantTopicIds"]), ["S26Q1_008", "S26Q1_009"])

        or_topic = rep["activeTopics"][0]
        self.assertEqual(or_topic["relPath"], "05_Study/S26Q4_026.md")
        self.assertEqual(or_topic["title"], "运筹学")
        self.assertEqual(or_topic["status"], "生长中")
        self.assertEqual(or_topic["priorityScore"], 9)
        self.assertEqual(or_topic["businessPriority"], 9)
        self.assertEqual(or_topic["nextReviewAt"], "2026-12-23T12:00:00.000Z")
        self.assertEqual(or_topic["intervalDays"], 1)
        self.assertEqual(or_topic["overallLevel"], 2)
        self.assertEqual(or_topic["stage"], "S2")
        self.assertFalse(or_topic["graduated"])
        self.assertIsNone(or_topic["latestReleasedAt"])
        self.assertIsNone(or_topic["latestPassedAt"])
        self.assertEqual(or_topic["releasedNoteIds"], [])
        self.assertEqual(or_topic["releasedH2s"], [])
        self.assertEqual([s["id"] for s in or_topic["unreleasedH2s"]], ["SS1", "SS2"])
        self.assertEqual(or_topic["unreleasedH2s"][0]["noteIds"], ["F0000000-0000-4000-8000-000000000003"])
        self.assertEqual(or_topic["unreleasedH2s"][1]["noteIds"], [])
        self.assertEqual(
            or_topic["mnRoots"],
            ["F0000000-0000-4000-8000-000000000001", "F0000000-0000-4000-8000-000000000002"],
        )
        self.assertEqual(or_topic["footnoteNoteIds"], ["F0000000-0000-4000-8000-000000000003"])

        t10 = next(t for t in rep["activeTopics"] if t["topicId"] == "S26Q1_010")
        self.assertEqual(t10["priorityScore"], 8)
        self.assertEqual(t10["businessPriority"], 8)
        self.assertEqual(t10["footnoteNoteIds"], ["F0000000-0000-4000-8000-000000000004"])
        self.assertIsNone(t10["overallLevel"])
        self.assertIsNone(t10["stage"])

    def test_export_single_h2_release_fields(self):
        self.write_topic("S26Q1_011", RELEASE_TOPIC_MD)
        self.write_deck(
            [make_point("05_Study/S26Q1_011.md", "e11", priority=5, next_review="2026-12-23T12:00:00.000Z")]
        )
        state = si.bootstrap_state("S26Q1_011", "05_Study/S26Q1_011.md", "课题十一", ["主张甲", "主张乙"])
        state["subskills"][0]["level"] = 4
        state["subskills"][0]["readAt"] = "2026-12-20T00:00:00.000Z"
        state["subskills"][0]["passedAt"] = "2026-12-21T00:00:00.000Z"
        state["overallLevel"] = 0
        state["overallPercent"] = 40
        state["stage"] = "S2"
        self.write_state("S26Q1_011", state)
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertEqual(rep["releaseMinLevel"], 1)
        topic = next(t for t in rep["activeTopics"] if t["topicId"] == "S26Q1_011")
        self.assertFalse(topic["graduated"])
        self.assertEqual(topic["businessPriority"], 5)
        self.assertEqual(topic["latestReleasedAt"], "2026-12-20T00:00:00.000Z")
        self.assertEqual(topic["latestPassedAt"], "2026-12-21T00:00:00.000Z")
        self.assertEqual(topic["releasedNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertEqual(len(topic["releasedH2s"]), 1)
        rel = topic["releasedH2s"][0]
        self.assertEqual(rel["id"], "SS1")
        self.assertEqual(rel["level"], 4)
        self.assertEqual(rel["releasedAt"], "2026-12-20T00:00:00.000Z")
        self.assertEqual(rel["passedAt"], "2026-12-21T00:00:00.000Z")
        self.assertEqual(rel["noteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertEqual([s["id"] for s in topic["unreleasedH2s"]], ["SS2"])
        self.assertEqual(topic["unreleasedH2s"][0]["noteIds"], ["BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF"])
        self.assertEqual(
            topic["footnoteNoteIds"],
            ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE", "BBBBBBBB-CCCC-DDDD-EEEE-FFFFFFFFFFFF"],
        )

    def test_export_l1_releases_immediately_with_null_passed_at(self):
        self.write_topic("S26Q1_014", RELEASE_TOPIC_MD)
        self.write_deck(
            [make_point("05_Study/S26Q1_014.md", "e14", priority=5, next_review="2026-12-27T12:00:00.000Z")]
        )
        state = si.bootstrap_state("S26Q1_014", "05_Study/S26Q1_014.md", "课题十四", ["主张甲", "主张乙"])
        state["subskills"][0]["level"] = 1
        state["subskills"][0]["readAt"] = "2026-12-26T15:58:44+08:00"
        state["subskills"][0]["passedAt"] = "2026-12-26T15:58:44+08:00"  # stale value must be suppressed for L<4
        state["subskills"][1]["level"] = 0
        self.write_state("S26Q1_014", state)
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertEqual(rep["schemaVersion"], 2)
        self.assertEqual(rep["releaseMinLevel"], 1)
        topic = next(t for t in rep["activeTopics"] if t["topicId"] == "S26Q1_014")
        self.assertEqual(topic["releasedNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertEqual(len(topic["releasedH2s"]), 1)
        rel = topic["releasedH2s"][0]
        self.assertEqual(rel["id"], "SS1")
        self.assertEqual(rel["level"], 1)
        self.assertEqual(rel["releasedAt"], "2026-12-26T07:58:44.000Z")
        self.assertIsNone(rel["passedAt"])
        self.assertEqual(topic["latestReleasedAt"], "2026-12-26T07:58:44.000Z")
        self.assertIsNone(topic["latestPassedAt"])
        self.assertEqual([s["id"] for s in topic["unreleasedH2s"]], ["SS2"])

    def test_export_deferred_l1_to_l3_blocked_until_undefer(self):
        self.write_topic("S26Q1_015", RELEASE_TOPIC_MD)
        self.write_deck(
            [make_point("05_Study/S26Q1_015.md", "e15", priority=6, next_review="2026-12-27T12:00:00.000Z")]
        )
        state = si.bootstrap_state("S26Q1_015", "05_Study/S26Q1_015.md", "课题十五", ["主张甲", "主张乙"], triaged=True)
        state["subskills"][0]["level"] = 2
        state["subskills"][0]["deferred"] = True
        state["subskills"][0]["readAt"] = "2026-12-25T10:00:00.000Z"
        state["subskills"][1]["level"] = 3
        state["subskills"][1]["deferred"] = True
        state["subskills"][1]["readAt"] = "2026-12-26T10:00:00.000Z"
        self.write_state("S26Q1_015", state)

        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        topic = next(t for t in rep["activeTopics"] if t["topicId"] == "S26Q1_015")
        self.assertEqual(topic["releasedH2s"], [])
        self.assertEqual(topic["releasedNoteIds"], [])
        self.assertIsNone(topic["latestReleasedAt"])
        self.assertEqual([s["id"] for s in topic["unreleasedH2s"]], ["SS1", "SS2"])

        self.run_json([
            "triage", "--vault", str(self.vault), "--topic", "S26Q1_015",
            "--undefer", "SS1", "--force-offline", "--no-reload", "--json",
        ])
        rep2 = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        topic2 = next(t for t in rep2["activeTopics"] if t["topicId"] == "S26Q1_015")
        self.assertEqual([h["id"] for h in topic2["releasedH2s"]], ["SS1"])
        self.assertEqual(topic2["releasedNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertEqual(topic2["latestReleasedAt"], "2026-12-25T10:00:00.000Z")
        self.assertEqual([h["id"] for h in topic2["unreleasedH2s"]], ["SS2"])

    def test_export_normalizes_date_only_read_at_to_utc_iso(self):
        from datetime import datetime, timezone

        self.write_topic("S26Q1_016", RELEASE_TOPIC_MD)
        self.write_deck(
            [make_point("05_Study/S26Q1_016.md", "e16", priority=5, next_review="2026-12-27T12:00:00.000Z")]
        )
        state = si.bootstrap_state("S26Q1_016", "05_Study/S26Q1_016.md", "课题十六", ["主张甲", "主张乙"])
        state["subskills"][0]["level"] = 1
        state["subskills"][0]["readAt"] = "2026-12-26"
        state["subskills"][0]["passedAt"] = None
        state["subskills"][1]["level"] = 1
        state["subskills"][1]["readAt"] = "2026-12-23T16:25:30Z"
        state["subskills"][1]["passedAt"] = None
        self.write_state("S26Q1_016", state)

        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        topic = next(t for t in rep["activeTopics"] if t["topicId"] == "S26Q1_016")
        expected_date_iso = oracle_local_day_start_utc_iso("2026-12-26")
        self.assertEqual(topic["releasedH2s"][0]["releasedAt"], expected_date_iso)
        self.assertEqual(topic["releasedH2s"][1]["releasedAt"], "2026-12-23T16:25:30.000Z")
        self.assertEqual(topic["latestReleasedAt"], expected_date_iso)
        for ts in (topic["latestReleasedAt"], *(h["releasedAt"] for h in topic["releasedH2s"])):
            self.assertRegex(ts, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
            parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            self.assertEqual(parsed.tzinfo, timezone.utc)
        self.assertIsNone(si.normalize_utc_iso("not-a-timestamp"))
        self.assertIsNone(si.normalize_utc_iso(""))
        self.assertIsNone(si.normalize_utc_iso(None))

    def test_export_graduated_topic_stays_active_from_state(self):
        self.write_topic("S26Q1_012", RELEASE_TOPIC_MD)
        self.write_deck(
            [make_point("05_Study/S26Q1_012.md", "e12", priority=5, next_review="2099-01-01T00:00:00.000Z")]
        )
        state = si.bootstrap_state("S26Q1_012", "05_Study/S26Q1_012.md", "课题十二", ["主张甲", "主张乙"])
        state["subskills"][0]["level"] = 4
        state["subskills"][0]["passedAt"] = "2026-12-22T00:00:00.000Z"
        state["overallLevel"] = 4
        state["stage"] = "S4"
        state["graduated"] = True
        state["graduatedAt"] = "2026-12-22T01:00:00.000Z"
        self.write_state("S26Q1_012", state)
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertIn("S26Q1_012", [t["topicId"] for t in rep["activeTopics"]])
        self.assertNotIn("S26Q1_012", rep["dormantTopicIds"])
        topic = next(t for t in rep["activeTopics"] if t["topicId"] == "S26Q1_012")
        self.assertTrue(topic["graduated"])
        self.assertEqual(topic["releasedNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertEqual(topic["nextReviewAt"], "2099-01-01T00:00:00.000Z")
        self.assertEqual(topic["businessPriority"], 5)

    def test_export_state_only_graduated_topic(self):
        self.write_topic("S26Q1_013", RELEASE_TOPIC_MD)
        state = si.bootstrap_state("S26Q1_013", "05_Study/S26Q1_013.md", "课题十三", ["主张甲", "主张乙"])
        state["subskills"][0]["level"] = 4
        state["subskills"][0]["passedAt"] = "2026-12-22T00:00:00.000Z"
        state["graduated"] = True
        state["graduatedAt"] = "2026-12-22T01:00:00.000Z"
        state["stage"] = "S4"
        self.write_state("S26Q1_013", state)
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        topic = next(t for t in rep["activeTopics"] if t["topicId"] == "S26Q1_013")
        self.assertTrue(topic["graduated"])
        self.assertIsNone(topic["priorityScore"])
        self.assertEqual(topic["businessPriority"], 5)  # Area/测试 派生
        self.assertEqual(topic["releasedNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])

    def test_export_latest_passed_ordering(self):
        self.write_topic("S26Q1_020", RELEASE_TOPIC_MD)
        self.write_topic("S26Q1_021", RELEASE_TOPIC_MD)
        self.write_topic("S26Q1_022", RELEASE_TOPIC_MD)
        self.write_deck(
            [
                make_point("05_Study/S26Q1_020.md", "o20", priority=8, next_review="2026-12-20T12:00:00.000Z"),
                make_point("05_Study/S26Q1_021.md", "o21", priority=8, next_review="2026-12-20T12:00:00.000Z"),
                make_point("05_Study/S26Q1_022.md", "o22", priority=8, next_review="2026-12-20T12:00:00.000Z"),
            ]
        )
        def state_for(tid, passed_at=None, read_at=None, level=4):
            st = si.bootstrap_state(tid, f"05_Study/{tid}.md", tid, ["主张甲", "主张乙"])
            if passed_at or read_at:
                st["subskills"][0]["level"] = level
                st["subskills"][0]["readAt"] = read_at or passed_at
                st["subskills"][0]["passedAt"] = passed_at
            return st
        self.write_state("S26Q1_020", state_for("S26Q1_020", passed_at="2026-12-20T00:00:00.000Z"))
        self.write_state("S26Q1_021", state_for("S26Q1_021", passed_at="2026-12-22T00:00:00.000Z"))
        self.write_state("S26Q1_022", state_for("S26Q1_022"))
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        p8 = [t["topicId"] for t in rep["activeTopics"] if t["businessPriority"] == 8]
        # businessPriority 同 8 时：latestReleasedAt（回退 latestPassedAt）非空优先、降序；空者最后
        self.assertEqual(p8, ["S26Q1_021", "S26Q1_020", "S26Q1_022"])

    def test_export_latest_released_ordering_interleaves_l1_and_l4(self):
        self.write_topic("S26Q1_023", RELEASE_TOPIC_MD)
        self.write_topic("S26Q1_024", RELEASE_TOPIC_MD)
        self.write_topic("S26Q1_025", RELEASE_TOPIC_MD)
        self.write_deck(
            [
                make_point("05_Study/S26Q1_023.md", "o23", priority=8, next_review="2026-12-20T12:00:00.000Z"),
                make_point("05_Study/S26Q1_024.md", "o24", priority=8, next_review="2026-12-20T12:00:00.000Z"),
                make_point("05_Study/S26Q1_025.md", "o25", priority=8, next_review="2026-12-20T12:00:00.000Z"),
            ]
        )
        # L4 older, L1 newer, L0 none -> L1 must float ahead of L4 under same businessPriority
        st23 = si.bootstrap_state("S26Q1_023", "05_Study/S26Q1_023.md", "S26Q1_023", ["主张甲", "主张乙"])
        st23["subskills"][0]["level"] = 4
        st23["subskills"][0]["readAt"] = "2026-12-24T08:00:00.000Z"
        st23["subskills"][0]["passedAt"] = "2026-12-25T08:00:00.000Z"
        st24 = si.bootstrap_state("S26Q1_024", "05_Study/S26Q1_024.md", "S26Q1_024", ["主张甲", "主张乙"])
        st24["subskills"][0]["level"] = 1
        st24["subskills"][0]["readAt"] = "2026-12-27T09:00:00.000Z"
        st25 = si.bootstrap_state("S26Q1_025", "05_Study/S26Q1_025.md", "S26Q1_025", ["主张甲", "主张乙"])
        self.write_state("S26Q1_023", st23)
        self.write_state("S26Q1_024", st24)
        self.write_state("S26Q1_025", st25)

        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        p8 = [t["topicId"] for t in rep["activeTopics"] if t["businessPriority"] == 8]
        self.assertEqual(p8, ["S26Q1_024", "S26Q1_023", "S26Q1_025"])

    def test_export_priorities_output_file(self):
        target = Path(self._tmp.name) / "export.json"
        rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json", "--output", str(target)])
        self.assertTrue(target.is_file())
        written = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(written["sourceDeck"], "默认专题.irdeck")
        self.assertEqual(written["activeTopics"], rep["activeTopics"])


# ---------------------------------------------------------------------------
# v3 Test Suites
# ---------------------------------------------------------------------------


def tagged_topic_content(title: str, tags, h2s=None, status: str = "生长中", notes: str = "") -> str:
    tag_lines = "\n".join(f"  - {t}" for t in tags)
    h2_lines = "\n".join(f"## {h}\n\n正文。\n" for h in (h2s or ["主张甲", "主张乙", "主张丙"]))
    return (
        "---\n"
        "tags:\n"
        f"{tag_lines}\n"
        f"状态: {status}\n"
        "---\n"
        f"# {title}\n\n"
        f"{h2_lines}\n"
        "## 开放问题\n\n"
        "- 一条开放问题。\n\n"
        f"{notes}\n"
    )


class TestSchemaV3AndMigration(SocraticIrTestCase):
    def test_migrate_v1_untouched_is_s2a(self):
        legacy = {
            "schemaVersion": 1,
            "topicId": "S26Q1_101",
            "relPath": "05_Study/S26Q1_101.md",
            "title": "旧题一",
            "stage": "S2",
            "overallLevel": 0,
            "overallPercent": 0,
            "updatedAt": "2026-12-10T04:00:00.000Z",
            "subskills": [{"id": "SS1", "h2": "主张甲", "level": 0}],
            "history": [],
        }
        migrated = si.ensure_state_v3_fields(legacy)
        self.assertEqual(migrated["schemaVersion"], 3)
        self.assertFalse(migrated["triaged"])
        self.assertEqual(migrated["stage"], "S2")
        self.assertEqual(migrated["subStage"], "S2a")
        self.assertFalse(migrated["graduated"])
        sub = migrated["subskills"][0]
        self.assertFalse(sub["deferred"])
        self.assertIsNone(sub["readAt"])
        self.assertIsNone(sub["lastCheckedDate"])
        self.assertIsNone(sub["passedAt"])

    def test_migrate_v2_with_progress_backfills_read_at_and_checked_date(self):
        ts = "2026-12-20T04:00:00.000Z"
        legacy = {
            "schemaVersion": 2,
            "topicId": "S26Q1_102",
            "relPath": "05_Study/S26Q1_102.md",
            "title": "旧题二",
            "stage": "S2",
            "overallLevel": 2,
            "overallPercent": 40,
            "graduated": False,
            "graduatedAt": None,
            "updatedAt": "2026-12-21T02:00:00.000Z",
            "subskills": [
                {"id": "SS1", "h2": "主张甲", "level": 2, "lastCheckedAt": ts, "passedAt": None},
                {"id": "SS2", "h2": "主张乙", "level": 3, "lastCheckedAt": None, "passedAt": None},
                {"id": "SS3", "h2": "主张丙", "level": 0, "lastCheckedAt": None, "passedAt": None},
            ],
            "history": [],
        }
        migrated = si.ensure_state_v3_fields(legacy)
        self.assertEqual(migrated["schemaVersion"], 3)
        self.assertTrue(migrated["triaged"])
        self.assertEqual(migrated["stage"], "S2")
        self.assertEqual(migrated["subStage"], "S2b")
        s1, s2, s3 = migrated["subskills"]
        self.assertEqual(s1["readAt"], ts)
        self.assertEqual(s1["lastCheckedDate"], oracle_local_date_key(ts))
        self.assertEqual(s2["readAt"], "2026-12-21T02:00:00.000Z")  # fallback to updatedAt
        self.assertIsNone(s2["lastCheckedDate"])
        self.assertIsNone(s3["readAt"])
        self.assertFalse(s3["deferred"])

    def test_migrate_v2_history_nonempty_sets_triaged(self):
        legacy = {
            "schemaVersion": 2,
            "topicId": "S26Q1_103",
            "relPath": "05_Study/S26Q1_103.md",
            "title": "旧题三",
            "stage": "S2",
            "overallLevel": 0,
            "updatedAt": "2026-12-21T02:00:00.000Z",
            "subskills": [{"id": "SS1", "h2": "主张甲", "level": 0}],
            "history": [{"at": "2026-12-21T02:00:00.000Z", "kind": "triage"}],
        }
        migrated = si.ensure_state_v3_fields(legacy)
        self.assertTrue(migrated["triaged"])
        self.assertEqual(migrated["subStage"], "S2b")

    def test_migrate_v2_graduated_sets_s4(self):
        legacy = {
            "schemaVersion": 2,
            "topicId": "S26Q1_104",
            "relPath": "05_Study/S26Q1_104.md",
            "title": "旧题四",
            "stage": "S4",
            "graduated": True,
            "graduatedAt": "2026-12-20T00:00:00.000Z",
            "updatedAt": "2026-12-20T00:00:00.000Z",
            "subskills": [
                {"id": "SS1", "h2": "主张甲", "level": 4, "lastCheckedAt": "2026-12-19T00:00:00.000Z"}
            ],
            "history": [],
        }
        migrated = si.ensure_state_v3_fields(legacy)
        self.assertTrue(migrated["triaged"])
        self.assertEqual(migrated["stage"], "S4")
        self.assertEqual(migrated["subStage"], "S4")

    def test_migrate_backfills_explicit_null_last_checked_date(self):
        ts = "2026-12-25T18:00:00.000Z"
        legacy = {
            "schemaVersion": 2,
            "topicId": "S26Q1_105",
            "relPath": "05_Study/S26Q1_105.md",
            "title": "旧题五",
            "stage": "S2",
            "updatedAt": "2026-12-26T00:00:00.000Z",
            "subskills": [
                {
                    "id": "SS1",
                    "h2": "主张甲",
                    "level": 2,
                    "lastCheckedAt": ts,
                    "lastCheckedDate": None,
                },
                {
                    "id": "SS2",
                    "h2": "主张乙",
                    "level": 0,
                    "lastCheckedAt": None,
                    "lastCheckedDate": None,
                },
            ],
            "history": [],
        }
        migrated = si.ensure_state_v3_fields(legacy)
        self.assertEqual(migrated["subskills"][0]["lastCheckedDate"], oracle_local_date_key(ts))
        self.assertIsNone(migrated["subskills"][1]["lastCheckedDate"])


class TestFullPassAndDeferred(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_topic("S26Q4_200", RELEASE_TOPIC_MD)
        self.write_deck(
            [make_point("05_Study/S26Q4_200.md", "fp-1", priority=8, next_review="2026-12-20T04:00:00.000Z")]
        )

    def test_deferred_h2_blocks_s3_and_stays_unreleased_until_l4(self):
        # Day 1: triage & defer SS2, open-book read SS1 -> L1
        self.run_json([
            "triage", "--vault", str(self.vault), "--topic", "S26Q4_200",
            "--defer", "SS2", "--force-offline", "--no-reload", "--json",
        ])
        inc1 = self.tmp_json({"subskills": [{"id": "SS1", "level": 1}]})
        rep1 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_200",
            "--input", str(inc1), "--today", "2026-12-24",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep1["subStage"], "S2b")
        self.assertEqual(rep1["deferredCount"], 1)
        self.assertEqual(rep1["intervalDays"], 1)
        self.assertEqual(
            self.read_deck()["points"][0]["userData"]["title"],
            "[S2 · 读1/2 · 通0/2 · 延1] S26Q4_200 课题十一",
        )

        # Day 2: SS1 cross-day L1 -> L4 with unpromptedRecallPassed=true; SS2 still deferred L0
        inc2 = self.tmp_json({"subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]})
        rep2 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_200",
            "--input", str(inc2), "--today", "2026-12-25",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep2["stage"], "S2")
        self.assertEqual(rep2["subStage"], "S2b")
        self.assertEqual(rep2["passedCount"], 1)
        self.assertEqual(rep2["deferredCount"], 1)
        self.assertEqual(rep2["intervalDays"], 2)  # 新晋 L4 但仍有 deferred L0 → +2d
        self.assertEqual(
            self.read_deck()["points"][0]["userData"]["title"],
            "[S2 · 读1/2 · 通1/2 · 延1] S26Q4_200 课题十一",
        )
        # export-priorities: SS1 released, deferred SS2 stays unreleased
        exp = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertEqual(exp["schemaVersion"], 2)
        t = next(x for x in exp["activeTopics"] if x["topicId"] == "S26Q4_200")
        self.assertEqual(t["releasedNoteIds"], ["AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"])
        self.assertEqual([h["id"] for h in t["releasedH2s"]], ["SS1"])
        self.assertEqual([h["id"] for h in t["unreleasedH2s"]], ["SS2"])

        # Day 3: upgrade SS2 from L0 -> L1 -> auto-clears deferred=False
        inc3 = self.tmp_json({"subskills": [{"id": "SS2", "level": 1}]})
        rep3 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_200",
            "--input", str(inc3), "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep3["deferredCount"], 0)
        st3 = json.loads(self.state_path("S26Q4_200").read_text(encoding="utf-8"))
        self.assertFalse(st3["subskills"][1]["deferred"])
        self.assertEqual(
            self.read_deck()["points"][0]["userData"]["title"],
            "[S2 · 读2/2 · 通1/2] S26Q4_200 课题十一",
        )

        # Day 4: SS2 cross-day L1 -> L4 -> full pass! enters S3 +7d
        inc4 = self.tmp_json({"subskills": [{"id": "SS2", "level": 4, "unpromptedRecallPassed": True}]})
        rep4 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_200",
            "--input", str(inc4), "--today", "2026-12-27",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep4["stage"], "S3")
        self.assertEqual(rep4["subStage"], "S3")
        self.assertEqual(rep4["intervalDays"], 7)
        self.assertEqual(rep4["scheduleDate"], "2027-01-03")
        self.assertEqual(
            self.read_deck()["points"][0]["userData"]["title"],
            "[L4/5 · S3 待压测] S26Q4_200 课题十一",
        )


class TestV3Guards(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.write_deck(
            [make_point("05_Study/S26Q4_026.md", "g-1", priority=8, next_review="2026-12-20T04:00:00.000Z")]
        )

    def test_first_read_l0_to_l2_and_l4_rejected_by_default(self):
        for target_lv in (2, 4):
            inc = self.tmp_json(
                {"subskills": [{"id": "SS1", "level": target_lv, "unpromptedRecallPassed": True}]}
            )
            code, _, err = self.run_main([
                "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
                "--state-file", str(inc), "--today", "2026-12-26",
                "--force-offline", "--no-reload",
            ])
            self.assertEqual(code, 1)
            self.assertIn("first-read cap", err)
            self.assertFalse(self.state_path("S26Q4_026").exists())

    def test_first_read_l0_to_l1_allowed_stamps_read_at(self):
        inc = self.tmp_json({"subskills": [{"id": "SS1", "level": 1}]})
        self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--triaged", "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        st = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertIsNotNone(st["subskills"][0]["readAt"])
        self.assertEqual(st["subskills"][0]["lastCheckedDate"], "2026-12-26")

    def test_same_day_l4_rejected_and_missing_recall_rejected(self):
        st = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["A", "B"], triaged=True)
        st["subskills"][0]["level"] = 2
        st["subskills"][0]["lastCheckedDate"] = "2026-12-26"
        st["subskills"][1]["level"] = 2
        st["subskills"][1]["lastCheckedDate"] = "2026-12-25"
        self.write_state("S26Q4_026", st)

        # Same day on SS1 even with unpromptedRecallPassed=true -> rejected
        inc_same = self.tmp_json({"subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]})
        code, _, err = self.run_main([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc_same), "--today", "2026-12-26",
            "--force-offline", "--no-reload",
        ])
        self.assertEqual(code, 1)
        self.assertIn("cross-day L4 guard", err)

        # Cross day on SS2 without unpromptedRecallPassed=true -> rejected
        inc_norecall = self.tmp_json({"subskills": [{"id": "SS2", "level": 4, "unpromptedRecallPassed": False}]})
        code2, _, err2 = self.run_main([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc_norecall), "--today", "2026-12-26",
            "--force-offline", "--no-reload",
        ])
        self.assertEqual(code2, 1)
        self.assertIn("unpromptedRecallPassed", err2)

        # Cross day on SS2 WITH unpromptedRecallPassed=true -> allowed
        inc_ok = self.tmp_json({"subskills": [{"id": "SS2", "level": 4, "unpromptedRecallPassed": True}]})
        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc_ok), "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep["passedCount"], 1)

    def test_already_l4_stays_l4_or_l5_without_guard(self):
        st = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["A", "B"], triaged=True)
        st["subskills"][0]["level"] = 4
        st["subskills"][0]["lastCheckedDate"] = "2026-12-26"
        st["subskills"][0]["unpromptedRecallPassed"] = False
        self.write_state("S26Q4_026", st)
        inc = self.tmp_json({"subskills": [{"id": "SS1", "level": 5}]})
        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep["passedCount"], 1)

    def test_explicit_historical_last_checked_at_derives_date(self):
        historical_iso = "2026-12-20T04:00:00.000Z"
        inc = self.tmp_json({
            "subskills": [{"id": "SS1", "level": 1, "lastCheckedAt": historical_iso}]
        })
        self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--triaged", "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        st = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(st["subskills"][0]["lastCheckedAt"], historical_iso)
        self.assertEqual(
            st["subskills"][0]["lastCheckedDate"],
            oracle_local_date_key(historical_iso),
        )
        # Because lastCheckedDate is 2026-12-20 (not overwritten with 2026-12-26),
        # cross-day promotion on 2026-12-26 succeeds.
        inc_promote = self.tmp_json({
            "subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]
        })
        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc_promote), "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep["passedCount"], 1)

    def test_cross_midnight_utc_last_checked_at_guard(self):
        # Construct a UTC timestamp that maps to local 2026-12-26 00:30 in ANY timezone.
        local_tz = datetime.now().astimezone().tzinfo
        utc_ts = (
            datetime(2026, 12, 26, 0, 30, 0, tzinfo=local_tz)
            .astimezone(timezone.utc)
            .strftime("%Y-%m-%dT%H:%M:%S.000Z")
        )
        self.assertEqual(si.iso_to_local_date_key(utc_ts), "2026-12-26")
        st = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["A", "B"], triaged=True)
        st["subskills"][0]["level"] = 2
        st["subskills"][0]["lastCheckedAt"] = utc_ts
        st["subskills"][0]["lastCheckedDate"] = None  # exercise explicit null backfill too
        self.write_state("S26Q4_026", st)

        inc = self.tmp_json({
            "subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]
        })
        code, _, err = self.run_main([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--today", "2026-12-26",
            "--force-offline", "--no-reload",
        ])
        self.assertEqual(code, 1)
        self.assertIn("cross-day L4 guard", err)

        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--today", "2026-12-27",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep["passedCount"], 1)


class TestV3LadderAndSkipped(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_or_topic()
        self.write_deck(
            [make_point("05_Study/S26Q4_026.md", "lad-1", priority=8, next_review="2026-12-20T04:00:00.000Z")]
        )

    def test_skipped_pushes_2d_without_changing_levels_or_priority(self):
        st = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["A", "B"], triaged=True)
        st["subskills"][0]["level"] = 2
        st["subskills"][0]["lastCheckedDate"] = "2026-12-20"
        self.write_state("S26Q4_026", st)

        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--skipped", "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertTrue(rep["skipped"])
        self.assertEqual(rep["intervalDays"], 2)
        self.assertEqual(rep["scheduleDate"], "2026-12-28")
        self.assertEqual(rep["priorityScore"], 8)
        after = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(after["subskills"][0]["level"], 2)
        self.assertEqual(after["subskills"][0]["lastCheckedDate"], "2026-12-20")
        self.assertEqual(self.read_deck()["points"][0]["schedule"]["priorityScore"], 8)

    def test_skipped_even_in_s3_pushes_2d(self):
        self.record([4, 4], force_same_day=True, today="2026-12-20")
        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--skipped", "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep["stage"], "S3")
        self.assertEqual(rep["intervalDays"], 2)
        self.assertEqual(rep["scheduleDate"], "2026-12-28")

    def test_unchanged_retest_and_explicit_focus(self):
        st = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["A", "B"], triaged=True)
        st["subskills"][0]["level"] = 3
        st["subskills"][0]["lastCheckedDate"] = "2026-12-20"
        st["subskills"][1]["level"] = 1
        st["subskills"][1]["lastCheckedDate"] = "2026-12-20"
        self.write_state("S26Q4_026", st)

        # Pure retest with no level change and no --focus -> +1d
        inc = self.tmp_json({"subskills": [{"id": "SS1", "level": 3}]})
        rep1 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep1["intervalDays"], 1)

        # With explicit --focus SS1 (level 3) -> +2d
        rep2 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--focus", "SS1", "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep2["intervalDays"], 2)

        # With explicit --focus SS2 (level 1) -> +1d
        rep3 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--focus", "SS2", "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep3["intervalDays"], 1)

    def test_record_input_with_skipped_ignores_subskills(self):
        st = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["A", "B"], triaged=True)
        st["subskills"][0]["level"] = 1
        st["subskills"][0]["lastCheckedDate"] = "2026-12-20"
        self.write_state("S26Q4_026", st)

        inc = self.tmp_json({
            "subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}, {"id": "SS2", "level": 3}],
            "summary": "临时跳过",
        })
        rep = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--input", str(inc), "--skipped", "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertTrue(rep["skipped"])
        self.assertEqual(rep["intervalDays"], 2)
        self.assertEqual(rep["scheduleDate"], "2026-12-28")
        after = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertEqual(after["subskills"][0]["level"], 1)
        self.assertEqual(after["subskills"][1]["level"], 0)
        self.assertEqual(after["subskills"][0]["lastCheckedDate"], "2026-12-20")
        self.assertTrue(after["history"][-1]["skipped"])

    def test_explicit_focus_errors_and_unchanged_l0_l4(self):
        st = si.bootstrap_state("S26Q4_026", "05_Study/S26Q4_026.md", "运筹学", ["A", "B"], triaged=True)
        st["subskills"][0]["level"] = 0
        st["subskills"][1]["level"] = 4
        st["subskills"][1]["lastCheckedDate"] = "2026-12-20"
        self.write_state("S26Q4_026", st)

        inc = self.tmp_json({"subskills": [{"id": "SS1", "level": 0}]})
        code, _, err = self.run_main([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--focus", "NO_SUCH_H2", "--today", "2026-12-26",
            "--force-offline", "--no-reload",
        ])
        self.assertEqual(code, 1)
        self.assertIn("not found", err)

        # Unchanged L0 -> +1d
        rep_l0 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--focus", "SS1", "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep_l0["intervalDays"], 1)

        # Unchanged L4 (while SS1 is still < 4) -> +2d
        rep_l4 = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--state-file", str(inc), "--focus", "SS2", "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep_l4["intervalDays"], 2)

    def test_same_round_upgrade_and_defer_dedupes_diff(self):
        # Case A: SS1 starts deferred=False, upgraded L0->L1 with --defer SS1
        inc = self.tmp_json({"subskills": [{"id": "SS1", "level": 1}]})
        rep_a = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--input", str(inc), "--triaged", "--defer", "SS1", "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        st_a = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertFalse(st_a["subskills"][0]["deferred"])
        dc_a = rep_a["stateDiff"].get("deferChanges") or {"deferred": [], "undeferred": []}
        self.assertNotIn("SS1", dc_a["deferred"])
        self.assertNotIn("SS1", dc_a["undeferred"])

        # Case B: SS2 starts deferred=True, upgraded L0->L1 with --defer SS2
        self.run_json([
            "triage", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--defer", "SS2", "--force-offline", "--no-reload", "--json",
        ])
        inc_b = self.tmp_json({"subskills": [{"id": "SS2", "level": 1}]})
        rep_b = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "S26Q4_026",
            "--input", str(inc_b), "--defer", "SS2", "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        st_b = json.loads(self.state_path("S26Q4_026").read_text(encoding="utf-8"))
        self.assertFalse(st_b["subskills"][1]["deferred"])
        dc_b = rep_b["stateDiff"]["deferChanges"]
        self.assertNotIn("SS2", dc_b["deferred"])
        self.assertIn("SS2", dc_b["undeferred"])


class TestPick(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_topic("T_MAIN1", tagged_topic_content("主线一", ["Project/P1", "Area/A1"]))
        self.write_topic("T_MAIN2", tagged_topic_content("主线二", ["Project/P1", "Area/A1"]))
        self.write_topic("T_SAMEPROJ", tagged_topic_content("同项目", ["Project/P1", "Area/A2"]))
        self.write_topic("T_DIFFAREA", tagged_topic_content("异项目同域", ["Project/P2", "Area/A1"]))
        self.write_topic("T_DENDRITE", tagged_topic_content("树突保鲜", ["Project/P2", "Area/A2"]))
        self.write_topic("T_S3", tagged_topic_content("待压测题", ["Project/P1", "Area/A1"]))
        self.write_topic("T_STUB", tagged_topic_content("雏形题", ["Area/A1"], status="雏形"))
        self.write_topic("T_FUTURE", tagged_topic_content("未到期题", ["Area/A1"]))

        s3 = si.bootstrap_state("T_S3", "05_Study/T_S3.md", "待压测题", ["主张甲", "主张乙", "主张丙"], triaged=True)
        for s in s3["subskills"]:
            s["level"] = 4
        s3["stage"] = "S3"
        s3["subStage"] = "S3"
        self.write_state("T_S3", s3)

        self.deck_path = self.write_deck([
            make_point("05_Study/T_MAIN1.md", "p1", priority=8, next_review="2026-12-20T04:00:00.000Z"),
            make_point("05_Study/T_MAIN2.md", "p2", priority=8, next_review="2026-12-21T04:00:00.000Z"),
            make_point("05_Study/T_SAMEPROJ.md", "p3", priority=8, next_review="2026-12-22T04:00:00.000Z"),
            make_point("05_Study/T_DIFFAREA.md", "p4", priority=5, next_review="2026-12-20T04:00:00.000Z"),
            make_point("05_Study/T_DENDRITE.md", "p5", priority=5, next_review="2026-12-22T04:00:00.000Z"),
            make_point("05_Study/T_S3.md", "p6", priority=9, next_review="2026-12-20T04:00:00.000Z"),
            make_point("05_Study/T_STUB.md", "p7", priority=10, next_review="2026-12-20T04:00:00.000Z"),
            make_point("05_Study/T_FUTURE.md", "p8", priority=10, next_review="2026-12-30T04:00:00.000Z"),
        ])

    def test_pick_read_only_dendrite_and_s3_separation(self):
        deck_before = self.deck_path.read_text(encoding="utf-8")
        rep = self.run_json(["pick", "--vault", str(self.vault), "--count", "3", "--today", "2026-12-26", "--json"])
        # Pure read-only: no state files created, deck untouched, no backups
        self.assertFalse(self.state_path("T_MAIN1").exists())
        self.assertEqual(self.deck_path.read_text(encoding="utf-8"), deck_before)
        self.assertEqual(self.backup_dirs("pick"), [])

        # S3 separated into dueS3, does not consume S2 slots
        self.assertEqual([x["topicId"] for x in rep["dueS3"]], ["T_S3"])
        picked_ids = [x["topicId"] for x in rep["picked"]]
        self.assertEqual(picked_ids, ["T_MAIN1", "T_MAIN2", "T_DENDRITE"])
        self.assertEqual([x["slot"] for x in rep["picked"]], ["main", "main", "dendrite"])
        self.assertFalse(rep["picked"][2]["dendriteFallback"])
        # Uninitialized previews return triage_and_read + allSubskills
        self.assertEqual(rep["picked"][0]["mode"], "triage_and_read")
        self.assertIsNone(rep["picked"][0]["focusSubskill"])
        self.assertEqual(len(rep["picked"][0]["allSubskills"]), 3)
        self.assertFalse(rep["picked"][0]["initialized"])

        # Markdown output works cleanly
        code, out, err = self.run_main(["pick", "--vault", str(self.vault), "--count", "3", "--today", "2026-12-26"])
        self.assertEqual(code, 0, msg=err)
        self.assertIn("主线", out)
        self.assertIn("树突保鲜", out)
        self.assertIn("T_S3", out)
        self.assertIn("待分拣 H2 列表", out)

    def test_pick_dendrite_fallback_when_all_projects_overlap(self):
        self.write_deck([
            make_point("05_Study/T_MAIN1.md", "p1", priority=8, next_review="2026-12-20T04:00:00.000Z"),
            make_point("05_Study/T_MAIN2.md", "p2", priority=8, next_review="2026-12-21T04:00:00.000Z"),
            make_point("05_Study/T_SAMEPROJ.md", "p3", priority=8, next_review="2026-12-22T04:00:00.000Z"),
        ])
        rep = self.run_json(["pick", "--vault", str(self.vault), "--count", "3", "--today", "2026-12-26", "--json"])
        self.assertEqual([x["topicId"] for x in rep["picked"]], ["T_MAIN1", "T_MAIN2", "T_SAMEPROJ"])
        self.assertTrue(rep["picked"][2]["dendriteFallback"])

    def test_pick_all_five_modes(self):
        today = "2026-12-26"
        # Mode 2: closed_book_probe (picks highest level 1..3, not deferred, not checked today)
        st_probe = si.bootstrap_state("T_MAIN1", "05_Study/T_MAIN1.md", "主线一", ["A", "B", "C"], triaged=True)
        st_probe["subskills"][0].update({"level": 2, "lastCheckedDate": "2026-12-24"})
        st_probe["subskills"][1].update({"level": 3, "lastCheckedDate": "2026-12-26"})  # checked today -> skip
        st_probe["subskills"][2].update({"level": 3, "deferred": True, "lastCheckedDate": "2026-12-20"})  # deferred -> skip
        self.write_state("T_MAIN1", st_probe)
        self.write_deck([make_point("05_Study/T_MAIN1.md", "p1", priority=8, next_review="2026-12-20T04:00:00.000Z")])
        rep = self.run_json(["pick", "--vault", str(self.vault), "--count", "1", "--today", today, "--json"])
        self.assertEqual(rep["picked"][0]["mode"], "closed_book_probe")
        self.assertEqual(rep["picked"][0]["focusSubskill"]["id"], "SS1")

        # Mode 3: open_book_read (no probeable H2 -> first non-deferred L0)
        st_open = si.bootstrap_state("T_MAIN1", "05_Study/T_MAIN1.md", "主线一", ["A", "B", "C"], triaged=True)
        st_open["subskills"][0].update({"level": 2, "lastCheckedDate": today})
        st_open["subskills"][1].update({"level": 0, "deferred": True})
        st_open["subskills"][2].update({"level": 0, "deferred": False})
        self.write_state("T_MAIN1", st_open)
        rep2 = self.run_json(["pick", "--vault", str(self.vault), "--count", "1", "--today", today, "--json"])
        self.assertEqual(rep2["picked"][0]["mode"], "open_book_read")
        self.assertEqual(rep2["picked"][0]["focusSubskill"]["id"], "SS3")

        # Mode 4: undefer_read (only deferred < 4 left)
        st_und = si.bootstrap_state("T_MAIN1", "05_Study/T_MAIN1.md", "主线一", ["A", "B", "C"], triaged=True)
        st_und["subskills"][0].update({"level": 4, "lastCheckedDate": today})
        st_und["subskills"][1].update({"level": 0, "deferred": True})
        st_und["subskills"][2].update({"level": 4, "lastCheckedDate": "2026-12-20"})
        self.write_state("T_MAIN1", st_und)
        rep3 = self.run_json(["pick", "--vault", str(self.vault), "--count", "1", "--today", today, "--json"])
        self.assertEqual(rep3["picked"][0]["mode"], "undefer_read")
        self.assertEqual(rep3["picked"][0]["focusSubskill"]["id"], "SS2")

        # Mode 5: cooldown (all unpassed checked today)
        st_cd = si.bootstrap_state("T_MAIN1", "05_Study/T_MAIN1.md", "主线一", ["A", "B", "C"], triaged=True)
        st_cd["subskills"][0].update({"level": 2, "lastCheckedDate": today})
        st_cd["subskills"][1].update({"level": 4, "lastCheckedDate": "2026-12-20"})
        st_cd["subskills"][2].update({"level": 4, "lastCheckedDate": "2026-12-20"})
        self.write_state("T_MAIN1", st_cd)
        rep4 = self.run_json(["pick", "--vault", str(self.vault), "--count", "1", "--today", today, "--json"])
        self.assertEqual(rep4["picked"][0]["mode"], "cooldown")
        self.assertIsNone(rep4["picked"][0]["focusSubskill"])

    def test_pick_and_due_midnight_boundary_and_tz_offset(self):
        # Record on 2026-12-26 with +1d schedules nextReviewAt at local 2026-12-27T00:00:00.
        self.write_deck([make_point("05_Study/T_MAIN1.md", "p1", priority=8, next_review="2026-12-20T04:00:00.000Z")])
        inc = self.tmp_json({"subskills": [{"id": "SS1", "level": 1}]})
        rec = self.run_json([
            "record", "--vault", str(self.vault), "--topic", "T_MAIN1",
            "--input", str(inc), "--triaged", "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rec["intervalDays"], 1)
        self.assertEqual(rec["scheduleDate"], "2026-12-27")

        # Same day: must NOT be selected by pick or marked due by due.
        pick_same = self.run_json(["pick", "--vault", str(self.vault), "--count", "3", "--today", "2026-12-26", "--json"])
        self.assertEqual(pick_same["picked"], [])
        due_same = self.run_json(["due", "--vault", str(self.vault), "--as-of", "2026-12-26", "--json"])
        self.assertFalse(due_same["items"][0]["isDue"])

        # Next day: MUST be selected by pick and marked due by due.
        pick_next = self.run_json(["pick", "--vault", str(self.vault), "--count", "3", "--today", "2026-12-27", "--json"])
        self.assertEqual([x["topicId"] for x in pick_next["picked"]], ["T_MAIN1"])
        due_next = self.run_json(["due", "--vault", str(self.vault), "--as-of", "2026-12-27", "--json"])
        self.assertTrue(due_next["items"][0]["isDue"])

        # Explicit local timezone offset boundary check (portable across all TZs).
        local_tz = datetime.now().astimezone().tzinfo
        late_local = datetime(2026, 12, 26, 23, 59, 59, tzinfo=local_tz).isoformat()
        mid_local = datetime(2026, 12, 27, 0, 0, 0, tzinfo=local_tz).isoformat()
        self.write_deck([
            make_point("05_Study/T_MAIN1.md", "p-late", priority=8, next_review=late_local),
            make_point("05_Study/T_MAIN2.md", "p-mid", priority=8, next_review=mid_local),
        ])
        pick_tz = self.run_json(["pick", "--vault", str(self.vault), "--count", "3", "--today", "2026-12-26", "--json"])
        self.assertEqual([x["topicId"] for x in pick_tz["picked"]], ["T_MAIN1"])
        due_tz = self.run_json(["due", "--vault", str(self.vault), "--as-of", "2026-12-26", "--json"])
        by_id = {it["topicId"]: it["isDue"] for it in due_tz["items"]}
        self.assertTrue(by_id["T_MAIN1"])
        self.assertFalse(by_id["T_MAIN2"])

    def test_pick_routes_due_s3_by_substage_not_stale_stage(self):
        # Stale stage="S3" while SS2 is L2 -> must stay in S2, not dueS3.
        stale_s2 = si.bootstrap_state("T_MAIN1", "05_Study/T_MAIN1.md", "主线一", ["A", "B", "C"], triaged=True)
        stale_s2["subskills"][0]["level"] = 4
        stale_s2["subskills"][1]["level"] = 2
        stale_s2["subskills"][2]["level"] = 4
        stale_s2["stage"] = "S3"
        self.write_state("T_MAIN1", stale_s2)

        # Stale stage="S2" while all H2s are >= 4 -> must enter dueS3.
        stale_s3 = si.bootstrap_state("T_MAIN2", "05_Study/T_MAIN2.md", "主线二", ["A", "B", "C"], triaged=True)
        for s in stale_s3["subskills"]:
            s["level"] = 4
        stale_s3["stage"] = "S2"
        self.write_state("T_MAIN2", stale_s3)

        self.write_deck([
            make_point("05_Study/T_MAIN1.md", "p1", priority=8, next_review="2026-12-20T04:00:00.000Z"),
            make_point("05_Study/T_MAIN2.md", "p2", priority=8, next_review="2026-12-20T04:00:00.000Z"),
        ])
        rep = self.run_json(["pick", "--vault", str(self.vault), "--count", "3", "--today", "2026-12-26", "--json"])
        self.assertEqual([x["topicId"] for x in rep["picked"]], ["T_MAIN1"])
        self.assertEqual([x["topicId"] for x in rep["dueS3"]], ["T_MAIN2"])


class TestTriage(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_topic("S26Q4_300", tagged_topic_content("分拣测试", ["Area/测试"], h2s=["主张甲", "主张乙", "主张丙"]))
        self.deck_path = self.write_deck([
            make_point("05_Study/S26Q4_300.md", "tr-1", priority=6, next_review="2026-12-20T04:00:00.000Z", interval=3)
        ])

    def test_triage_dry_run_then_defer_by_id_and_title_and_undefer(self):
        deck_before = self.deck_path.read_text(encoding="utf-8")
        dry = self.run_json([
            "triage", "--vault", str(self.vault), "--topic", "S26Q4_300",
            "--defer", "SS2,主张丙", "--dry-run", "--json",
        ])
        self.assertTrue(dry["commit"]["dryRun"])
        self.assertFalse(self.state_path("S26Q4_300").exists())
        self.assertEqual(self.deck_path.read_text(encoding="utf-8"), deck_before)

        rep = self.run_json([
            "triage", "--vault", str(self.vault), "--topic", "S26Q4_300",
            "--defer", "SS2,主张丙", "--force-offline", "--no-reload", "--json",
        ])
        self.assertTrue(rep["bootstrapped"])
        self.assertTrue(rep["triaged"])
        self.assertEqual(rep["subStage"], "S2b")
        self.assertEqual(rep["deferredCount"], 2)
        point = self.read_deck()["points"][0]
        self.assertEqual(point["userData"]["title"], "[S2 · 读0/3 · 通0/3 · 延2] S26Q4_300 分拣测试")
        # Schedule & priority preserved untouched
        self.assertEqual(point["schedule"]["priorityScore"], 6)
        self.assertEqual(point["schedule"]["manualPriority"], 6)
        self.assertEqual(point["schedule"]["nextReviewAt"], "2026-12-20T04:00:00.000Z")
        self.assertEqual(point["schedule"]["intervalDays"], 3)

        # Undefer by exact heading
        rep2 = self.run_json([
            "triage", "--vault", str(self.vault), "--topic", "S26Q4_300",
            "--undefer", "主张丙", "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep2["deferredCount"], 1)
        self.assertEqual(
            self.read_deck()["points"][0]["userData"]["title"],
            "[S2 · 读0/3 · 通0/3 · 延1] S26Q4_300 分拣测试",
        )

    def test_triage_rejects_unknown_and_overlap(self):
        code, _, err = self.run_main([
            "triage", "--vault", str(self.vault), "--topic", "S26Q4_300",
            "--defer", "NO_SUCH_H2", "--force-offline", "--no-reload",
        ])
        self.assertEqual(code, 1)
        self.assertIn("not found", err)
        code2, _, err2 = self.run_main([
            "triage", "--vault", str(self.vault), "--topic", "S26Q4_300",
            "--defer", "SS2", "--undefer", "主张乙", "--force-offline", "--no-reload",
        ])
        self.assertEqual(code2, 1)
        self.assertIn("both deferred and undeferred", err2)


class TestRecordBatch(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_topic("B1", tagged_topic_content("批题一", ["Area/测试"], h2s=["主张甲", "主张乙"]))
        self.write_topic("B2", tagged_topic_content("批题二", ["Area/测试"], h2s=["主张甲", "主张乙"]))
        self.deck_path = self.write_deck([
            make_point("05_Study/B1.md", "bp1", priority=8, next_review="2026-12-20T04:00:00.000Z"),
            make_point("05_Study/B2.md", "bp2", priority=5, next_review="2026-12-20T04:00:00.000Z"),
        ])

    def test_record_batch_preflight_failure_writes_nothing(self):
        deck_before = self.deck_path.read_text(encoding="utf-8")
        batch_file = self.tmp_json({
            "entries": [
                {"topic": "B1", "triaged": True, "subskills": [{"id": "SS1", "level": 1}], "summary": "ok"},
                {"topic": "B2", "triaged": True, "subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]},
            ]
        })
        code, _, err = self.run_main([
            "record-batch", "--vault", str(self.vault), "--input", str(batch_file),
            "--today", "2026-12-26", "--force-offline", "--no-reload",
        ])
        self.assertEqual(code, 1)
        self.assertIn("Batch preflight failed", err)
        self.assertIn("B2", err)
        self.assertFalse(self.state_path("B1").exists())
        self.assertFalse(self.state_path("B2").exists())
        self.assertEqual(self.deck_path.read_text(encoding="utf-8"), deck_before)
        self.assertEqual(self.backup_dirs("record-batch"), [])

    def test_record_batch_single_backup_and_single_reload(self):
        from unittest import mock

        batch_file = self.tmp_json({
            "entries": [
                {
                    "topic": "B1",
                    "triaged": True,
                    "defer": ["SS2"],
                    "subskills": [{"id": "SS1", "level": 1}],
                    "summary": "初读 SS1",
                },
                {
                    "topic": "B2",
                    "skipped": True,
                    "summary": "跳过",
                },
            ]
        })
        with mock.patch.object(si, "is_obsidian_running", return_value=True), \
             mock.patch.object(si, "check_obsidian_cli", return_value=(True, "1.8.0")), \
             mock.patch.object(si, "reload_weave_ir_plugin", return_value=(True, "reloaded")) as reload_mock:
            rep = self.run_json([
                "record-batch", "--vault", str(self.vault), "--input", str(batch_file),
                "--today", "2026-12-26", "--json",
            ])
        self.assertEqual(reload_mock.call_count, 1)
        self.assertEqual(rep["entryCount"], 2)
        self.assertEqual(rep["uniqueTopicCount"], 2)
        self.assertTrue(rep["commit"]["reloaded"])
        self.assertEqual(len(self.backup_dirs("record-batch")), 1)
        backup = self.backup_dirs("record-batch")[0]
        self.assertTrue((backup / "默认专题.irdeck").is_file())

        st1 = json.loads(self.state_path("B1").read_text(encoding="utf-8"))
        self.assertEqual(st1["subskills"][0]["level"], 1)
        self.assertTrue(st1["subskills"][1]["deferred"])
        self.assertEqual(st1["history"][0]["summary"], "初读 SS1")

        st2 = json.loads(self.state_path("B2").read_text(encoding="utf-8"))
        self.assertTrue(st2["history"][0]["skipped"])
        deck = self.read_deck()
        p1, p2 = deck["points"]
        self.assertEqual(p1["userData"]["title"], "[S2 · 读1/2 · 通0/2 · 延1] B1 批题一")
        self.assertEqual(p1["schedule"]["intervalDays"], 1)
        self.assertEqual(p1["schedule"]["priorityScore"], 8)
        self.assertEqual(p2["schedule"]["intervalDays"], 2)
        self.assertEqual(p2["schedule"]["nextReviewAt"], oracle_local_day_start_utc_iso("2026-12-28"))
        self.assertEqual(p2["schedule"]["priorityScore"], 5)

    def test_record_batch_same_topic_double_entry_uses_state_cache(self):
        deck_before = self.deck_path.read_text(encoding="utf-8")
        batch_file = self.tmp_json({
            "entries": [
                {"topic": "B1", "triaged": True, "subskills": [{"id": "SS1", "level": 1}]},
                {"topic": "B1", "subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]},
            ]
        })
        code, _, err = self.run_main([
            "record-batch", "--vault", str(self.vault), "--input", str(batch_file),
            "--today", "2026-12-26", "--force-offline", "--no-reload",
        ])
        self.assertEqual(code, 1)
        self.assertIn("entries[1]", err)
        self.assertIn("cross-day L4 guard", err)
        self.assertFalse(self.state_path("B1").exists())
        self.assertEqual(self.deck_path.read_text(encoding="utf-8"), deck_before)
        self.assertEqual(self.backup_dirs("record-batch"), [])

    def test_record_batch_rejects_empty_action_entry(self):
        deck_before = self.deck_path.read_text(encoding="utf-8")
        for bad_entry in (
            {"topic": "B1"},
            {"topic": "B1", "subskills": [], "defer": "  "},
        ):
            batch_file = self.tmp_json({"entries": [bad_entry]})
            code, _, err = self.run_main([
                "record-batch", "--vault", str(self.vault), "--input", str(batch_file),
                "--today", "2026-12-26", "--force-offline", "--no-reload",
            ])
            self.assertEqual(code, 1)
            self.assertIn("Empty action entry", err)
        self.assertFalse(self.state_path("B1").exists())
        self.assertEqual(self.deck_path.read_text(encoding="utf-8"), deck_before)
        self.assertEqual(self.backup_dirs("record-batch"), [])


def make_guide_point(
    path: str,
    point_id: str,
    block_id: str | None,
    *,
    title: str = "测试阅读点",
    kind: str = "base",
    status: str = "new",
    priority=None,
    next_review: str = "2026-12-20T04:00:00.000Z",
    via_resume_link_only: bool = False,
) -> dict:
    schedule = {
        "status": status,
        "nextReviewAt": next_review,
        "lastReviewedAt": None,
        "intervalDays": 1,
        "snoozeUntil": None,
        "doneReason": None,
    }
    if priority is not None:
        schedule["priorityScore"] = priority
        schedule["manualPriority"] = priority
    meta = {
        "sourceTitle": Path(path).stem,
        "chunkFilePath": path,
        "sourcePath": path,
        "pointTitle": title,
        "guidePointKind": kind,
    }
    if block_id:
        if via_resume_link_only:
            meta["resumeLink"] = f"[[{path}#^{block_id}|{title}]]"
        else:
            meta["obsidianBlockId"] = block_id
            meta["resumeLink"] = f"[[{path}#^{block_id}|{title}]]"
            meta["notes"] = meta["resumeLink"]
    return {
        "id": point_id,
        "pointType": "chunk-entry",
        "materialId": f"mat-{point_id}",
        "source": {"id": f"mat-{point_id}", "type": "markdown", "path": path, "title": Path(path).stem},
        "timestamps": {
            "createdAt": "2026-12-20T00:00:00.000Z",
            "updatedAt": "2026-12-20T00:00:00.000Z",
            "lastInteractionAt": "2026-12-20T00:00:00.000Z",
        },
        "schedule": schedule,
        "relations": {"topicIds": ["deck-reading-guide"], "parentPointId": None, "linkedCardIds": [], "linkedNotePaths": []},
        "userData": {"title": title, "tags": [], "isStarred": False},
        "metadata": meta,
    }


class TestQueueAndPickAll(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.guides_dir = self.vault / "07_Resource" / "Personal"
        self.guides_dir.mkdir(parents=True, exist_ok=True)

        self.write_project("P99_Demo", tags=["doing", "Area/设施规划"], aliases=["#Project/示例项目甲"])

        # 5 due S2 topics + 1 due S3 + 1 stub + 1 future
        self.write_topic("S1", tagged_topic_content("课题主线一", ["Project/示例项目甲", "Area/设施规划"]))
        self.write_topic("S2", tagged_topic_content("课题主线二", ["Project/示例项目甲", "Area/设施规划"]))
        self.write_topic("S3", tagged_topic_content("课题树突A", ["Project/P99", "Area/认知科学"]))
        self.write_topic("S4", tagged_topic_content("课题主线四", ["Project/示例项目甲", "Area/设施规划"]))
        self.write_topic("S5", tagged_topic_content("课题树突B", ["Project/P88", "Area/运筹优化"]))
        self.write_topic("S_S3", tagged_topic_content("压测题", ["Project/示例项目甲", "Area/设施规划"]))
        self.write_topic("S_STUB", tagged_topic_content("雏形题", ["Area/设施规划"], status="雏形"))
        self.write_topic("S_FUT", tagged_topic_content("未来题", ["Area/设施规划"]))

        s3 = si.bootstrap_state("S_S3", "05_Study/S_S3.md", "压测题", ["主张甲", "主张乙", "主张丙"], triaged=True)
        for s in s3["subskills"]:
            s["level"] = 4
        s3["stage"] = "S3"
        s3["subStage"] = "S3"
        self.write_state("S_S3", s3)

        self.study_deck_path = self.write_deck([
            make_point("05_Study/S1.md", "sp1", priority=8, next_review="2026-12-20T04:00:00.000Z"),
            make_point("05_Study/S2.md", "sp2", priority=8, next_review="2026-12-21T04:00:00.000Z"),
            make_point("05_Study/S3.md", "sp3", priority=5, next_review="2026-12-20T04:00:00.000Z"),
            make_point("05_Study/S4.md", "sp4", priority=8, next_review="2026-12-22T04:00:00.000Z"),
            make_point("05_Study/S5.md", "sp5", priority=4, next_review="2026-12-20T04:00:00.000Z"),
            make_point("05_Study/S_S3.md", "sp6", priority=9, next_review="2026-12-20T04:00:00.000Z"),
            make_point("05_Study/S_STUB.md", "sp7", priority=10, next_review="2026-12-20T04:00:00.000Z"),
            make_point("05_Study/S_FUT.md", "sp8", priority=10, next_review="2026-12-30T04:00:00.000Z"),
        ])

        active_guide = (
            "---\n"
            "guide_format: bridge\n"
            "projects:\n"
            "  - P99_Demo\n"
            "areas:\n"
            "  - Area/工作研究\n"
            "tags:\n"
            "  - Project/额外项目\n"
            "  - Area/设施规划\n"
            "status: active\n"
            "---\n"
            "### 2.1 冷启动底座\n"
            "- **10 · Boysen (2008)** 只看 Sec. 2.2 ^IR-base0001\n"
            "### 2.2 白天卡点队列\n"
            "- **2026-12-20｜待补读**：工时模型分型卡点 ^IR-snag0001\n"
            "    - 结论：待拆解\n"
            "    - 落点：待回流 P99_Demo\n"
            "    - 子项三\n"
            "    - 子项四\n"
            "    - 子项五\n"
            "    - 子项六\n"
            "    - 子项七（超出6行截断）\n"
            "- 下一条不该被截取\n"
        )
        (self.guides_dir / "G_Active.md").write_text(active_guide, encoding="utf-8")
        (self.guides_dir / "G_Dormant.md").write_text(
            active_guide.replace("status: active", "status: dormant"), encoding="utf-8"
        )
        (self.guides_dir / "G_Archived.md").write_text(
            active_guide.replace("status: active", "status: archived"), encoding="utf-8"
        )

        self.guide_deck_path = self.vault / "01_附件" / "weave Incremental reading" / "points" / "阅读指引精读.irdeck"
        guide_deck = {
            "schemaVersion": 1,
            "topicId": "deck-reading-guide",
            "topicName": "阅读指引精读",
            "updatedAt": si.utc_now_iso(),
            "points": [
                make_guide_point(
                    "07_Resource/Personal/G_Active.md", "gp-snag", "IR-snag0001",
                    title="[卡点] 工时模型分型", kind="snag", priority=7,
                    next_review="2026-12-20T04:00:00.000Z", via_resume_link_only=True,
                ),
                make_guide_point(
                    "07_Resource/Personal/G_Active.md", "gp-base", "IR-base0001",
                    title="[底座] Boysen 2008", kind="base", priority=5,
                    next_review="2026-12-21T04:00:00.000Z",
                ),
                make_guide_point(
                    "07_Resource/Personal/G_Active.md", "gp-done", "IR-done0001",
                    title="[卡点] 已完成", kind="snag", status="done", priority=9,
                    next_review="2026-12-20T04:00:00.000Z",
                ),
                make_guide_point(
                    "07_Resource/Personal/G_Active.md", "gp-dorm", "IR-dorm0001",
                    title="[底座] 休眠2099", kind="base", priority=9,
                    next_review="2099-01-01T00:00:00.000Z",
                ),
                make_guide_point(
                    "07_Resource/Personal/G_Active.md", "gp-fut", "IR-fut0001",
                    title="[卡点] 未到期", kind="snag", priority=9,
                    next_review="2026-12-30T04:00:00.000Z",
                ),
                make_guide_point(
                    "07_Resource/Personal/G_Dormant.md", "gp-g-dorm", "IR-snag0001",
                    title="[卡点] 休眠指引", kind="snag", priority=9,
                    next_review="2026-12-20T04:00:00.000Z",
                ),
                make_guide_point(
                    "07_Resource/Personal/G_Archived.md", "gp-g-arch", "IR-snag0001",
                    title="[底座] 归档指引", kind="base", priority=9,
                    next_review="2026-12-20T04:00:00.000Z",
                ),
            ],
        }
        self.guide_deck_path.write_text(json.dumps(guide_deck, ensure_ascii=False, indent=2), encoding="utf-8")

    def test_queue_merges_both_decks_no_cap_and_periodic_dendrite(self):
        study_before = self.study_deck_path.read_text(encoding="utf-8")
        guide_before = self.guide_deck_path.read_text(encoding="utf-8")

        rep = self.run_json(["queue", "--vault", str(self.vault), "--today", "2026-12-26", "--json"])
        # Pure read-only
        self.assertEqual(self.study_deck_path.read_text(encoding="utf-8"), study_before)
        self.assertEqual(self.guide_deck_path.read_text(encoding="utf-8"), guide_before)
        self.assertFalse(self.state_path("S1").exists())
        self.assertEqual(self.backup_dirs("queue"), [])

        # Counts: 5 study S2 + 2 active due guide items = 7 (no 3-item cap!)
        self.assertEqual(rep["deckFilter"], "all")
        self.assertEqual(rep["dueStudyS2Count"], 5)
        self.assertEqual(rep["dueGuideCount"], 2)
        self.assertEqual(rep["totalDueCount"], 7)
        self.assertEqual(rep["excludedCount"], 0)
        self.assertEqual(rep["dueS3Count"], 1)
        self.assertEqual([x["topicId"] for x in rep["dueS3"]], ["S_S3"])
        self.assertEqual(len(rep["items"]), 7)

        # Ordering & periodic dendrite at indices 2 and 5 (3rd and 6th items)
        ids = [it["itemId"] for it in rep["items"]]
        slots = [it["slot"] for it in rep["items"]]
        self.assertEqual([it["order"] for it in rep["items"]], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(slots, ["main", "main", "dendrite", "main", "main", "dendrite", "main"])
        # First 2 mains are P8 S1, S2 (Project/示例项目甲 -> canonical p99_demo)
        self.assertEqual(ids[:2], ["S1", "S2"])
        # 3rd dendrite picks cross-project S3 (P5, diff project & area) over P7 IR-snag0001 (same P99_Demo)
        self.assertEqual(ids[2], "S3")
        self.assertFalse(rep["items"][2]["dendriteFallback"])
        # 4th & 5th mains: S4 (P8) and IR-snag0001 (P7)
        self.assertEqual(ids[3:5], ["S4", "IR-snag0001"])
        # 6th dendrite picks cross-project S5 (P4, diff project & area) over IR-base0001 (P5, P99_Demo)
        self.assertEqual(ids[5], "S5")
        self.assertFalse(rep["items"][5]["dendriteFallback"])
        # 7th main: remaining IR-base0001
        self.assertEqual(ids[6], "IR-base0001")

        # Verify guide metadata & excerpt truncation
        snag = next(it for it in rep["items"] if it["itemId"] == "IR-snag0001")
        self.assertEqual(snag["kind"], "reading_guide")
        self.assertEqual(snag["deck"], "阅读指引精读.irdeck")
        self.assertEqual(snag["mode"], "guide_snag")
        self.assertEqual(snag["blockId"], "IR-snag0001")
        self.assertEqual(snag["guideStatus"], "active")
        self.assertEqual(snag["projectTags"], ["P99_Demo", "Project/额外项目"])
        self.assertEqual(snag["areaTags"], ["Area/工作研究", "Area/设施规划"])
        excerpt_lines = snag["blockExcerpt"].splitlines()
        self.assertEqual(len(excerpt_lines), 6)
        self.assertIn("工时模型分型卡点", excerpt_lines[0])
        self.assertNotIn("超出6行截断", snag["blockExcerpt"])
        self.assertNotIn("下一条不该被截取", snag["blockExcerpt"])

        # Study S2 unified fields preserved
        s1 = rep["items"][0]
        self.assertEqual(s1["kind"], "study_s2")
        self.assertEqual(s1["deck"], "默认专题.irdeck")
        self.assertEqual(s1["itemId"], "S1")
        self.assertEqual(s1["mode"], "triage_and_read")

        # Markdown output works cleanly
        code, out, err = self.run_main(["queue", "--vault", str(self.vault), "--today", "2026-12-26"])
        self.assertEqual(code, 0, msg=err)
        self.assertIn("[主线]", out)
        self.assertIn("[树突]", out)
        self.assertIn("阅读指引精读.irdeck", out)
        self.assertIn("S_S3", out)

    def test_queue_deck_filter_exclude_and_limit(self):
        study_only = self.run_json([
            "queue", "--vault", str(self.vault), "--today", "2026-12-26", "--deck", "study", "--json"
        ])
        self.assertEqual(study_only["dueStudyS2Count"], 5)
        self.assertEqual(study_only["dueGuideCount"], 0)
        self.assertTrue(all(it["kind"] == "study_s2" for it in study_only["items"]))

        guide_only = self.run_json([
            "queue", "--vault", str(self.vault), "--today", "2026-12-26", "--deck", "guide", "--json"
        ])
        self.assertEqual(guide_only["dueStudyS2Count"], 0)
        self.assertEqual(guide_only["dueGuideCount"], 2)
        self.assertEqual(guide_only["dueS3"], [])
        self.assertEqual([it["itemId"] for it in guide_only["items"]], ["IR-snag0001", "IR-base0001"])

        excluded = self.run_json([
            "queue", "--vault", str(self.vault), "--today", "2026-12-26",
            "--exclude", "s1,^ir-snag0001", "--exclude", "gp-base", "--json",
        ])
        self.assertEqual(excluded["excludedCount"], 3)
        remaining_ids = {it["itemId"] for it in excluded["items"]}
        self.assertEqual(remaining_ids, {"S2", "S3", "S4", "S5"})

        limited = self.run_json([
            "queue", "--vault", str(self.vault), "--today", "2026-12-26", "--limit", "4", "--json"
        ])
        self.assertEqual(len(limited["items"]), 4)
        self.assertEqual(limited["totalDueCount"], 7)

        code, _, err = self.run_main(["queue", "--vault", str(self.vault), "--limit", "0"])
        self.assertEqual(code, 1)
        self.assertIn("--limit must be >= 1", err)

    def test_queue_without_guide_deck_file(self):
        self.guide_deck_path.unlink()
        rep = self.run_json(["queue", "--vault", str(self.vault), "--today", "2026-12-26", "--json"])
        self.assertEqual(rep["dueGuideCount"], 0)
        self.assertEqual(rep["dueStudyS2Count"], 5)
        self.assertEqual(len(rep["items"]), 5)

    def test_pick_all_returns_full_interleaved_study_list(self):
        rep_all = self.run_json(["pick", "--vault", str(self.vault), "--all", "--today", "2026-12-26", "--json"])
        self.assertTrue(rep_all["all"])
        self.assertEqual(len(rep_all["picked"]), 5)
        self.assertEqual([x["slot"] for x in rep_all["picked"]], ["main", "main", "dendrite", "main", "main"])
        self.assertEqual([x["topicId"] for x in rep_all["picked"]], ["S1", "S2", "S3", "S4", "S5"])

        # Default pick without --all remains capped at 3 (v3 regression check)
        rep_default = self.run_json(["pick", "--vault", str(self.vault), "--today", "2026-12-26", "--json"])
        self.assertFalse(rep_default["all"])
        self.assertEqual(len(rep_default["picked"]), 3)


class TestMigrateSplit(SocraticIrTestCase):
    def _make_split_md(self, title: str, tags, h2_entries, status: str = "生长中") -> str:
        tag_lines = "\n".join(f"  - {t}" for t in tags)
        body_parts = []
        fn_parts = []
        fn_idx = 1
        for h2, mn_uuid in h2_entries:
            if mn_uuid:
                body_parts.append(f"## {h2}\n\n正文 [^{fn_idx}]。\n")
                fn_parts.append(f"[^{fn_idx}]: [卡{fn_idx}](marginnote4app://note/{mn_uuid})")
                fn_idx += 1
            else:
                body_parts.append(f"## {h2}\n\n正文。\n")
        body = "\n".join(body_parts)
        fns = ("\n" + "\n".join(fn_parts) + "\n") if fn_parts else ""
        return (
            "---\n"
            "tags:\n"
            f"{tag_lines}\n"
            f"状态: {status}\n"
            "---\n"
            f"# {title}\n\n"
            f"{body}\n"
            "## 开放问题\n\n"
            "- 一条开放问题。\n"
            f"{fns}"
        )

    def test_migrate_split_lossless_transfer_export_priorities_and_backup(self):
        from unittest import mock

        uuid_a = "AAAAAAAA-1111-2222-3333-444444444444"
        uuid_b = "BBBBBBBB-1111-2222-3333-444444444444"
        uuid_c = "CCCCCCCC-1111-2222-3333-444444444444"
        uuid_d = "DDDDDDDD-1111-2222-3333-444444444444"

        self.write_project("P26_9", tags=["doing", "Area/测试"], aliases=["#Project/活跃拆题"])

        # After split on disk:
        # S26Q4_055 retains H2_A (untouched L4) and rewrites H2_D in place (reset L0)
        # S26Q4_065 receives H2_B (renamed, rewritten=false, L4 -> all-L4 S3 +7d!)
        # S26Q4_066 receives H2_C (rewritten=true -> L0), H2_E (deferred L2 preserved),
        #           and H2_NEW (brand new on disk -> L0)
        self.write_topic(
            "S26Q4_055",
            self._make_split_md(
                "主课题",
                ["Area/测试"],
                [("主张甲留存", uuid_a), ("主张丁原地改写", uuid_d)],
            ),
        )
        self.write_topic(
            "S26Q4_065",
            self._make_split_md(
                "新课题L4全通",
                ["UnrelatedTag"],  # derived P3 -> inherits source P8
                [("主张乙无损迁出", uuid_b)],
            ),
        )
        self.write_topic(
            "S26Q4_066",
            self._make_split_md(
                "新课题混合",
                ["Project/活跃拆题"],  # derived P8 (will verify higher-derived bump in separate test)
                [("主张丙重写", uuid_c), ("主张戊延后迁出", None), ("新增主张己", None)],
            ),
        )

        # Pre-split source state had 5 H2s (SS1..SS5)
        source_state = {
            "schemaVersion": 3,
            "topicId": "S26Q4_055",
            "relPath": "05_Study/S26Q4_055.md",
            "title": "主课题",
            "stage": "S2",
            "subStage": "S2b",
            "triaged": True,
            "overallLevel": 2,
            "overallPercent": 60,
            "graduated": False,
            "graduatedAt": None,
            "updatedAt": "2026-12-25T10:00:00.000Z",
            "lastSessionAt": "2026-12-25T10:00:00.000Z",
            "nextFocus": ["SS3"],
            "mnFlashcardQueue": [{"id": "fc-keep"}],
            "history": [{"at": "2026-12-25T10:00:00.000Z", "kind": "probe"}],
            "subskills": [
                {
                    "id": "SS1",
                    "h2": "主张甲留存",
                    "level": 4,
                    "independentChecks": 2,
                    "unpromptedRecallPassed": True,
                    "deferred": False,
                    "readAt": "2026-12-20T01:00:00.000Z",
                    "lastCheckedAt": "2026-12-25T09:00:00.000Z",
                    "lastCheckedDate": "2026-12-25",
                    "passedAt": "2026-12-25T09:00:00.000Z",
                    "misconceptions": [],
                    "nextProbe": "",
                },
                {
                    "id": "SS2",
                    "h2": "主张乙旧名",
                    "level": 4,
                    "independentChecks": 3,
                    "unpromptedRecallPassed": True,
                    "deferred": False,
                    "readAt": "2026-12-19T01:00:00.000Z",
                    "lastCheckedAt": "2026-12-24T08:00:00.000Z",
                    "lastCheckedDate": "2026-12-24",
                    "passedAt": "2026-12-24T08:00:00.000Z",
                    "misconceptions": ["边界易混"],
                    "nextProbe": "反例检验",
                    "evidence": "note-b-history",
                },
                {
                    "id": "SS3",
                    "h2": "主张丙旧名",
                    "level": 3,
                    "independentChecks": 1,
                    "unpromptedRecallPassed": False,
                    "deferred": False,
                    "readAt": "2026-12-21T01:00:00.000Z",
                    "lastCheckedAt": "2026-12-25T09:30:00.000Z",
                    "lastCheckedDate": "2026-12-25",
                    "passedAt": None,
                    "misconceptions": [],
                    "nextProbe": "",
                },
                {
                    "id": "SS4",
                    "h2": "主张丁原地改写",
                    "level": 4,
                    "independentChecks": 2,
                    "unpromptedRecallPassed": True,
                    "deferred": False,
                    "readAt": "2026-12-20T01:00:00.000Z",
                    "lastCheckedAt": "2026-12-24T09:00:00.000Z",
                    "lastCheckedDate": "2026-12-24",
                    "passedAt": "2026-12-24T09:00:00.000Z",
                    "misconceptions": [],
                    "nextProbe": "",
                },
                {
                    "id": "SS5",
                    "h2": "主张戊旧名",
                    "level": 2,
                    "independentChecks": 1,
                    "unpromptedRecallPassed": False,
                    "deferred": True,
                    "readAt": "2026-12-22T01:00:00.000Z",
                    "lastCheckedAt": "2026-12-23T09:00:00.000Z",
                    "lastCheckedDate": "2026-12-23",
                    "passedAt": None,
                    "misconceptions": ["概念混淆"],
                    "nextProbe": "重述条件",
                    "notes": "保留附注",
                },
            ],
        }
        self.write_state("S26Q4_055", source_state)
        self.write_deck([
            make_point("05_Study/S26Q4_055.md", "p055", priority=8, next_review="2026-12-28T00:00:00.000Z"),
        ])

        manifest_path = self.tmp_json({
            "schemaVersion": 1,
            "sourceTopic": "S26Q4_055",
            "targetTopics": ["S26Q4_055", "S26Q4_065", "S26Q4_066"],
            "ownerApprovalRef": "chat:test@2026-12-27",
            "h2Moves": [
                {"fromTopic": "S26Q4_055", "oldH2": "主张乙旧名", "toTopic": "S26Q4_065", "newH2": "主张乙无损迁出", "rewritten": False},
                {"fromTopic": "S26Q4_055", "oldH2": "主张丙旧名", "toTopic": "S26Q4_066", "newH2": "主张丙重写", "rewritten": True},
                {"fromTopic": "S26Q4_055", "oldH2": "主张丁原地改写", "toTopic": "S26Q4_055", "newH2": "主张丁原地改写", "rewritten": True},
                {"fromTopic": "S26Q4_055", "oldH2": "主张戊旧名", "toTopic": "S26Q4_066", "newH2": "主张戊延后迁出", "rewritten": False},
            ],
            "fileLinkOverrides": [],
            "explicitlyDroppedMnIds": [],
        })

        with mock.patch.object(si, "is_obsidian_running", return_value=True), \
             mock.patch.object(si, "check_obsidian_cli", return_value=(True, "1.8.0")), \
             mock.patch.object(si, "reload_weave_ir_plugin", return_value=(True, "reloaded")) as reload_mock:
            rep = self.run_json([
                "migrate-split", "--vault", str(self.vault),
                "--manifest", str(manifest_path),
                "--today", "2026-12-27", "--json",
            ])

        self.assertEqual(reload_mock.call_count, 1)
        self.assertTrue(rep["reloaded"])
        self.assertTrue(rep["sourceHadState"])
        self.assertEqual(rep["sourceBusinessPriority"], 8)
        self.assertEqual(rep["totals"]["preservedH2Count"], 3)
        self.assertEqual(rep["totals"]["rewrittenResetH2Count"], 2)
        self.assertEqual(rep["totals"]["initializedL0H2Count"], 1)
        self.assertEqual(rep["totals"]["resetToL0H2Count"], 3)
        self.assertEqual(rep["warnings"], [])

        # Backup files created for source state and 默认专题.irdeck
        backups = self.backup_dirs("migrate-split")
        self.assertEqual(len(backups), 1)
        self.assertTrue((backups[0] / "S26Q4_055.json").is_file())
        self.assertTrue((backups[0] / "默认专题.irdeck").is_file())

        # Verify S26Q4_055: untouched SS1 L4 kept, in-place rewritten SS2 reset to L0
        st55 = json.loads(self.state_path("S26Q4_055").read_text(encoding="utf-8"))
        self.assertEqual([s["id"] for s in st55["subskills"]], ["SS1", "SS2"])
        self.assertEqual(st55["subskills"][0]["h2"], "主张甲留存")
        self.assertEqual(st55["subskills"][0]["level"], 4)
        self.assertEqual(st55["subskills"][0]["passedAt"], "2026-12-25T09:00:00.000Z")
        self.assertEqual(st55["subskills"][1]["h2"], "主张丁原地改写")
        self.assertEqual(st55["subskills"][1]["level"], 0)
        self.assertIsNone(st55["subskills"][1]["passedAt"])
        self.assertEqual(st55["overallLevel"], 0)
        self.assertEqual(st55["stage"], "S2")
        self.assertEqual(st55["subStage"], "S2b")
        self.assertEqual(st55["mnFlashcardQueue"], [{"id": "fc-keep"}])

        # Verify S26Q4_065: lossless L4 move including extra field `evidence`, enters S3 +7d, inherits P8
        st65 = json.loads(self.state_path("S26Q4_065").read_text(encoding="utf-8"))
        self.assertEqual(len(st65["subskills"]), 1)
        s65 = st65["subskills"][0]
        self.assertEqual(s65["id"], "SS1")
        self.assertEqual(s65["h2"], "主张乙无损迁出")
        self.assertEqual(s65["level"], 4)
        self.assertEqual(s65["independentChecks"], 3)
        self.assertTrue(s65["unpromptedRecallPassed"])
        self.assertEqual(s65["passedAt"], "2026-12-24T08:00:00.000Z")
        self.assertEqual(s65["lastCheckedDate"], "2026-12-24")
        self.assertEqual(s65["misconceptions"], ["边界易混"])
        self.assertEqual(s65["nextProbe"], "反例检验")
        self.assertEqual(s65["evidence"], "note-b-history")
        self.assertEqual(st65["stage"], "S3")
        self.assertEqual(st65["subStage"], "S3")
        self.assertEqual(st65["overallLevel"], 4)

        # Verify S26Q4_066: rewritten=true -> L0, deferred L2 preserved with extra `notes`, new H2 -> L0
        st66 = json.loads(self.state_path("S26Q4_066").read_text(encoding="utf-8"))
        self.assertEqual([s["id"] for s in st66["subskills"]], ["SS1", "SS2", "SS3"])
        self.assertEqual(st66["subskills"][0]["level"], 0)  # rewritten=true
        self.assertEqual(st66["subskills"][1]["level"], 2)  # lossless deferred L2
        self.assertTrue(st66["subskills"][1]["deferred"])
        self.assertEqual(st66["subskills"][1]["lastCheckedDate"], "2026-12-23")
        self.assertEqual(st66["subskills"][1]["notes"], "保留附注")
        self.assertEqual(st66["subskills"][2]["h2"], "新增主张己")
        self.assertEqual(st66["subskills"][2]["level"], 0)  # brand new
        self.assertEqual(st66["stage"], "S2")
        self.assertEqual(st66["subStage"], "S2b")

        # Verify Weave deck points & priorities & S3 +7d scheduling
        deck = self.read_deck()
        by_path = {p["source"]["path"]: p for p in deck["points"]}
        self.assertEqual(len(by_path), 3)
        pt65 = by_path["05_Study/S26Q4_065.md"]
        self.assertEqual(pt65["schedule"]["priorityScore"], 8)  # inherited from P8 source over P3 tags
        self.assertEqual(pt65["schedule"]["intervalDays"], 7)
        self.assertEqual(pt65["schedule"]["nextReviewAt"], oracle_local_day_start_utc_iso("2027-01-03"))
        self.assertTrue(pt65["userData"]["title"].startswith("[L4/5 · S3 待压测]"))
        pt66 = by_path["05_Study/S26Q4_066.md"]
        self.assertEqual(pt66["schedule"]["priorityScore"], 8)
        self.assertIn("读1/3 · 通0/3 · 延1", pt66["userData"]["title"])

        # Verify export-priorities still releases migrated L4 card UUIDs under S26Q4_065
        exp = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        active_by_id = {t["topicId"]: t for t in exp["activeTopics"]}
        self.assertIn(uuid_a, active_by_id["S26Q4_055"]["releasedNoteIds"])
        self.assertNotIn(uuid_b, active_by_id["S26Q4_055"]["releasedNoteIds"])
        self.assertNotIn(uuid_d, active_by_id["S26Q4_055"]["releasedNoteIds"])
        self.assertIn(uuid_b, active_by_id["S26Q4_065"]["releasedNoteIds"])
        self.assertEqual(active_by_id["S26Q4_065"]["businessPriority"], 8)
        self.assertEqual(active_by_id["S26Q4_066"]["releasedNoteIds"], [])

    def test_migrate_split_no_reload_and_priority_floor_and_existing_target_priority(self):
        from unittest import mock

        self.write_project("P26_9", tags=["doing", "Area/测试"], aliases=["#Project/高优"])
        self.write_topic("S_SRC", self._make_split_md("源题", ["Area/测试"], [("保留甲", None)]))
        self.write_topic("S_HIGH", self._make_split_md("高优新题", ["Project/高优"], [("迁入乙", None)]))
        self.write_topic("S_EXIST", self._make_split_md("已有状态题", ["Area/测试"], [("原乙", None), ("迁入丙", None)]))

        src_state = si.bootstrap_state("S_SRC", "05_Study/S_SRC.md", "源题", ["保留甲", "乙", "丙"], triaged=True)
        for s in src_state["subskills"]:
            s["level"] = 4
            s["passedAt"] = "2026-12-20T00:00:00.000Z"
            s["unpromptedRecallPassed"] = True
        self.write_state("S_SRC", src_state)

        exist_state = si.bootstrap_state("S_EXIST", "05_Study/S_EXIST.md", "已有状态题", ["原乙"], triaged=True)
        exist_state["subskills"][0]["level"] = 2
        self.write_state("S_EXIST", exist_state)

        self.write_deck([
            make_point("05_Study/S_SRC.md", "psrc", priority=5, next_review="2026-12-28T00:00:00.000Z"),
            make_point("05_Study/S_EXIST.md", "pexist", priority=6, next_review="2026-12-29T00:00:00.000Z"),
        ])

        manifest = self.tmp_json({
            "schemaVersion": 1,
            "sourceTopic": "S_SRC",
            "targetTopics": ["S_SRC", "S_HIGH", "S_EXIST"],
            "h2Moves": [
                {"fromTopic": "S_SRC", "oldH2": "乙", "toTopic": "S_HIGH", "newH2": "迁入乙", "rewritten": False},
                {"fromTopic": "S_SRC", "oldH2": "丙", "toTopic": "S_EXIST", "newH2": "迁入丙", "rewritten": False},
            ],
        })

        with mock.patch.object(si, "is_obsidian_running", return_value=True), \
             mock.patch.object(si, "check_obsidian_cli", return_value=(True, "1.8.0")), \
             mock.patch.object(si, "reload_weave_ir_plugin", return_value=(True, "reloaded")) as reload_mock:
            rep = self.run_json([
                "migrate-split", "--vault", str(self.vault),
                "--manifest", str(manifest),
                "--today", "2026-12-27", "--no-reload", "--json",
            ])

        self.assertEqual(reload_mock.call_count, 0)
        self.assertFalse(rep["reloaded"])
        by_path = {p["source"]["path"]: p for p in self.read_deck()["points"]}
        # S_HIGH derived P8 > source P5 -> bumped to P8, all L4 -> S3 +7d
        self.assertEqual(by_path["05_Study/S_HIGH.md"]["schedule"]["priorityScore"], 8)
        self.assertEqual(by_path["05_Study/S_HIGH.md"]["schedule"]["intervalDays"], 7)
        # S_EXIST already had its own state & priority P6 -> preserved P6
        self.assertEqual(by_path["05_Study/S_EXIST.md"]["schedule"]["priorityScore"], 6)
        # S_SRC stayed all L4 -> enters S3 +7d
        self.assertEqual(by_path["05_Study/S_SRC.md"]["schedule"]["intervalDays"], 7)
        self.assertTrue(by_path["05_Study/S_SRC.md"]["userData"]["title"].startswith("[L4/5 · S3 待压测]"))

    def test_migrate_split_graceful_degradation_without_source_state_and_prefix_resolution(self):
        from unittest import mock

        self.write_project("P26_1", tags=["doing", "Area/测试"], aliases=["#Project/项目A"])
        self.write_topic("S26Q4_055 某长标题", self._make_split_md("某长标题", ["Area/测试"], [("甲", None)]))
        self.write_topic("S26Q4_065 拆出新题", self._make_split_md("拆出新题", ["Project/项目A"], [("乙", None)]))
        self.write_deck([
            make_point("05_Study/S26Q4_055 某长标题.md", "p55", priority=5, next_review="2026-12-28T00:00:00.000Z"),
        ])

        manifest = self.tmp_json({
            "schemaVersion": 1,
            "sourceTopic": "S26Q4_055",
            "targetTopics": ["S26Q4_055", "S26Q4_065"],
            "h2Moves": [
                {"fromTopic": "S26Q4_055", "oldH2": "乙", "toTopic": "S26Q4_065", "newH2": "乙", "rewritten": False},
            ],
        })

        with mock.patch.object(si, "is_obsidian_running", return_value=True), \
             mock.patch.object(si, "check_obsidian_cli", return_value=(True, "1.8.0")), \
             mock.patch.object(si, "reload_weave_ir_plugin", return_value=(True, "reloaded")) as reload_mock:
            rep = self.run_json([
                "migrate-split", "--vault", str(self.vault),
                "--manifest", str(manifest), "--today", "2026-12-27", "--json",
            ])

        self.assertEqual(reload_mock.call_count, 1)
        self.assertFalse(rep["sourceHadState"])
        self.assertEqual(rep["sourceResolvedId"], "S26Q4_055 某长标题")
        self.assertEqual(rep["totals"]["preservedH2Count"], 0)
        self.assertEqual(rep["totals"]["initializedL0H2Count"], 2)

        st55 = json.loads(self.state_path("S26Q4_055 某长标题").read_text(encoding="utf-8"))
        st65 = json.loads(self.state_path("S26Q4_065 拆出新题").read_text(encoding="utf-8"))
        self.assertEqual(st55["subskills"][0]["level"], 0)
        self.assertEqual(st65["subskills"][0]["level"], 0)
        by_path = {p["source"]["path"]: p for p in self.read_deck()["points"]}
        self.assertEqual(by_path["05_Study/S26Q4_065 拆出新题.md"]["schedule"]["priorityScore"], 8)
        self.assertEqual(by_path["05_Study/S26Q4_055 某长标题.md"]["schedule"]["priorityScore"], 5)

    def test_migrate_split_source_omitted_from_targets_and_dry_run_and_invalid_manifest(self):
        self.write_topic("S_OLD", self._make_split_md("旧题", ["Area/测试"], [("甲", None)]))
        self.write_topic("S_NEW", self._make_split_md("新题", ["Area/测试"], [("甲", None)]))
        old_state = si.bootstrap_state("S_OLD", "05_Study/S_OLD.md", "旧题", ["甲"], triaged=True)
        old_state["subskills"][0]["level"] = 4
        old_state["subskills"][0]["passedAt"] = "2026-12-20T00:00:00.000Z"
        self.write_state("S_OLD", old_state)
        self.write_deck([make_point("05_Study/S_OLD.md", "pold", priority=7)])

        manifest = self.tmp_json({
            "schemaVersion": 1,
            "sourceTopic": "S_OLD",
            "targetTopics": ["S_NEW"],
            "h2Moves": [
                {"fromTopic": "S_OLD", "oldH2": "甲", "toTopic": "S_NEW", "newH2": "甲", "rewritten": False},
            ],
        })
        # Dry-run writes nothing
        dry = self.run_json([
            "migrate-split", "--vault", str(self.vault),
            "--manifest", str(manifest), "--dry-run", "--json",
        ])
        self.assertTrue(dry["commit"]["dryRun"])
        self.assertFalse(self.state_path("S_NEW").exists())
        self.assertEqual(self.backup_dirs("migrate-split"), [])

        # Real run backs up S_OLD.json even though S_OLD is not in targetTopics
        rep = self.run_json([
            "migrate-split", "--vault", str(self.vault),
            "--manifest", str(manifest), "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep["totals"]["preservedH2Count"], 1)
        backups = self.backup_dirs("migrate-split")
        self.assertEqual(len(backups), 1)
        self.assertTrue((backups[0] / "S_OLD.json").is_file())
        self.assertTrue((backups[0] / "默认专题.irdeck").is_file())
        st_new = json.loads(self.state_path("S_NEW").read_text(encoding="utf-8"))
        self.assertEqual(st_new["subskills"][0]["level"], 4)

        # Invalid schemaVersion
        bad = self.tmp_json({"schemaVersion": 2, "sourceTopic": "S_OLD", "targetTopics": ["S_NEW"], "h2Moves": []})
        code, _, err = self.run_main([
            "migrate-split", "--vault", str(self.vault),
            "--manifest", str(bad), "--force-offline", "--no-reload",
        ])
        self.assertEqual(code, 1)
        self.assertIn("schemaVersion", err)

        # Non-bool rewritten
        bad2 = self.tmp_json({
            "schemaVersion": 1,
            "sourceTopic": "S_OLD",
            "targetTopics": ["S_NEW"],
            "h2Moves": [{"fromTopic": "S_OLD", "oldH2": "甲", "toTopic": "S_NEW", "newH2": "甲", "rewritten": "false"}],
        })
        code2, _, err2 = self.run_main([
            "migrate-split", "--vault", str(self.vault),
            "--manifest", str(bad2), "--force-offline", "--no-reload",
        ])
        self.assertEqual(code2, 1)
        self.assertIn("boolean", err2)


class TestPlanAStockpileAndPendingAdmission(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_topic("P_STOCK", tagged_topic_content("储备课题", ["Area/测试"], h2s=["主张甲", "主张乙"]))
        self.write_topic("P_NEW", tagged_topic_content("新建无点课题", ["Area/测试"], h2s=["主张甲"]))
        self.write_topic("P_GRAD", tagged_topic_content("毕业课题", ["Area/测试"], h2s=["主张甲"], status="常青"))
        stock_pt = make_point("05_Study/P_STOCK.md", "chunk-stock", status="suspended", priority=5, next_review="2099-01-01T00:00:00.000Z")
        stock_pt["metadata"]["pendingFolderAdmission"] = True
        grad_pt = make_point("05_Study/P_GRAD.md", "chunk-grad", status="suspended", priority=8, next_review="2099-01-01T00:00:00.000Z")
        grad_pt["metadata"]["pendingFolderAdmission"] = True
        self.deck_path = self.write_deck([stock_pt, grad_pt])
        # Seed graduated state for P_GRAD so export-priorities keeps it active
        grad_state = si.bootstrap_state("P_GRAD", "05_Study/P_GRAD.md", "毕业课题", ["主张甲"], triaged=True)
        grad_state["graduated"] = True
        grad_state["graduatedAt"] = "2026-12-20T00:00:00.000Z"
        grad_state["stage"] = "S4"
        grad_state["subStage"] = "S4"
        grad_state["overallLevel"] = 4
        grad_state["subskills"][0]["level"] = 4
        grad_state["subskills"][0]["passedAt"] = "2026-12-20T00:00:00.000Z"
        self.state_path("P_GRAD").parent.mkdir(parents=True, exist_ok=True)
        self.state_path("P_GRAD").write_text(json.dumps(grad_state, ensure_ascii=False), encoding="utf-8")

    def test_suspended_stockpile_excluded_from_due_queue_pick_and_export_keeps_graduated(self):
        due = self.run_json(["due", "--vault", str(self.vault), "--as-of", "2026-12-27", "--json"])
        self.assertEqual(due["count"], 0)
        q = self.run_json(["queue", "--vault", str(self.vault), "--today", "2026-12-27", "--json"])
        self.assertEqual(q["totalDueCount"], 0)
        pick = self.run_json(["pick", "--vault", str(self.vault), "--today", "2026-12-27", "--json"])
        self.assertEqual(pick["dueS2Count"], 0)
        exp = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertIn("P_STOCK", exp["dormantTopicIds"])
        self.assertIn("P_GRAD", [t["topicId"] for t in exp["activeTopics"]])

    def test_init_creates_missing_point_without_pending_admission(self):
        rep = self.run_json([
            "init", "--vault", str(self.vault), "--topic", "P_NEW",
            "--sync-weave", "--force-offline", "--no-reload", "--json",
        ])
        self.assertTrue(rep["createdPoint"])
        pts = [p for p in self.read_deck()["points"] if p["source"]["path"] == "05_Study/P_NEW.md"]
        self.assertEqual(len(pts), 1)
        self.assertEqual(pts[0]["schedule"]["status"], "new")
        self.assertNotIn("pendingFolderAdmission", pts[0]["metadata"])
        self.assertEqual(pts[0]["metadata"].get("provenanceRole"), "root")

    def test_triage_activates_suspended_stockpile_and_strips_pending_admission(self):
        rep = self.run_json([
            "triage", "--vault", str(self.vault), "--topic", "P_STOCK",
            "--defer", "SS2", "--force-offline", "--no-reload", "--json",
        ])
        self.assertTrue(rep["triaged"])
        pt = [p for p in self.read_deck()["points"] if p["source"]["path"] == "05_Study/P_STOCK.md"][0]
        self.assertEqual(pt["schedule"]["status"], "new")
        self.assertNotEqual(pt["schedule"]["nextReviewAt"], "2099-01-01T00:00:00.000Z")
        self.assertNotIn("pendingFolderAdmission", pt["metadata"])

    def test_set_priority_strips_pending_admission(self):
        self.run_json([
            "set-priority", "--vault", str(self.vault), "--topic", "P_STOCK",
            "--priority", "7", "--force-offline", "--no-reload", "--json",
        ])
        pt = [p for p in self.read_deck()["points"] if p["source"]["path"] == "05_Study/P_STOCK.md"][0]
        self.assertEqual(pt["schedule"]["priorityScore"], 7)
        self.assertNotIn("pendingFolderAdmission", pt["metadata"])


class TestRound2RegressionFixes(SocraticIrTestCase):
    def setUp(self):
        super().setUp()
        self.write_topic("R2_TOPIC", topic_content("R2_TOPIC", "回归测试题", h2s=["主张甲", "主张乙", "主张丙"]))

    def test_sec01_safe_resolve_under_blocks_traversal_absolute_and_symlink(self):
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "../outside.md")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "05_Study/../../outside.md")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "/etc/passwd")
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "05_Study/ok\x00bad.md")
        outside_dir = Path(tempfile.mkdtemp(prefix="socratic_ir_outside_"))
        self.addCleanup(shutil.rmtree, outside_dir, True)
        outside_file = outside_dir / "secret.md"
        outside_file.write_text("# Secret\n", encoding="utf-8")
        link_path = self.vault / "05_Study" / "link_out.md"
        link_path.symlink_to(outside_file)
        with self.assertRaises(ValueError):
            si.safe_resolve_under(self.vault, "05_Study/link_out.md")

    def test_sec01_resolve_topic_selector_and_state_path_reject_traversal(self):
        with self.assertRaises(ValueError):
            si.resolve_topic_selector("../outside", self.vault)
        with self.assertRaises(ValueError):
            si._find_existing_state_path(self.vault, "../../outside", "../../outside.md")

    def test_sec01_cmd_due_and_excerpt_reject_traversal_paths(self):
        self.write_deck([make_point("05_Study/../../etc/passwd", "p-evil")])
        code, _, err = self.run_main(["due", "--vault", str(self.vault), "--as-of", "2026-12-26", "--json"])
        self.assertEqual(code, 1)
        self.assertIn("Path traversal", err)
        with self.assertRaises(ValueError):
            si.extract_block_excerpt(self.vault, "../../etc/passwd", "b1")

    def test_blk1_merge_incoming_state_backfills_explicit_null_checked_fields(self):
        base = si.bootstrap_state("R2_TOPIC", "05_Study/R2_TOPIC.md", "回归测试题", ["主张甲", "主张乙", "主张丙"], triaged=True)
        # Simulate full state snapshot where L0 subskill has explicit null lastCheckedAt / lastCheckedDate.
        incoming_l1 = {
            "subskills": [
                {
                    "id": "SS1",
                    "level": 1,
                    "lastCheckedAt": None,
                    "lastCheckedDate": None,
                }
            ]
        }
        now_d1 = "2026-12-26T08:00:00.000Z"
        after_l1, _ = si.merge_incoming_state(base, incoming_l1, now_d1, today_date="2026-12-26")
        ss1 = after_l1["subskills"][0]
        self.assertEqual(ss1["lastCheckedAt"], now_d1)
        self.assertEqual(ss1["lastCheckedDate"], "2026-12-26")

        # Next day promotion to L4 must succeed because lastCheckedDate was filled with 2026-12-26.
        incoming_l4 = {"subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]}
        after_l4, _ = si.merge_incoming_state(after_l1, incoming_l4, "2026-12-27T08:00:00.000Z", today_date="2026-12-27")
        self.assertEqual(after_l4["subskills"][0]["level"], 4)
        self.assertEqual(after_l4["subskills"][0]["lastCheckedDate"], "2026-12-27")

    def test_blk1_merge_incoming_state_same_day_guard_blocks_explicit_null_history(self):
        base = si.bootstrap_state("R2_TOPIC", "05_Study/R2_TOPIC.md", "回归测试题", ["主张甲", "主张乙", "主张丙"], triaged=True)
        now_d1 = "2026-12-26T08:00:00.000Z"
        st1, _ = si.merge_incoming_state(
            base,
            {"subskills": [{"id": "SS1", "level": 1, "lastCheckedAt": None, "lastCheckedDate": None}]},
            now_d1,
            today_date="2026-12-26",
        )
        # Same-day jump to L4 must still be blocked.
        with self.assertRaises(ValueError):
            si.merge_incoming_state(
                st1,
                {"subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]},
                "2026-12-26T12:00:00.000Z",
                today_date="2026-12-26",
            )

    def test_blk1_r2_full_state_progress_refreshes_stale_nonempty_timestamps_and_blocks_same_day_l4(self):
        stale_at = "2026-12-20T01:00:00Z"
        stale_date = "2026-12-20"
        base = si.bootstrap_state("R2_FIX1", "05_Study/R2_FIX1.md", "回归题", ["主张甲", "主张乙"], triaged=True)
        base["subskills"][0].update({
            "level": 1,
            "independentChecks": 0,
            "unpromptedRecallPassed": False,
            "lastCheckedAt": stale_at,
            "lastCheckedDate": stale_date,
        })
        base["subskills"][1].update({
            "level": 0,
            "independentChecks": 0,
            "unpromptedRecallPassed": False,
            "lastCheckedAt": None,
            "lastCheckedDate": None,
        })

        # Full state JSON upgrades SS1 from L1 -> L2 while keeping stale non-empty timestamps.
        incoming_full = {
            "subskills": [
                {
                    "id": "SS1",
                    "h2": "主张甲",
                    "level": 2,
                    "independentChecks": 0,
                    "unpromptedRecallPassed": False,
                    "lastCheckedAt": stale_at,
                    "lastCheckedDate": stale_date,
                },
                {
                    "id": "SS2",
                    "h2": "主张乙",
                    "level": 0,
                    "independentChecks": 0,
                    "unpromptedRecallPassed": False,
                    "lastCheckedAt": None,
                    "lastCheckedDate": None,
                },
            ]
        }
        now_today = "2026-12-26T08:00:00.000Z"
        after, _ = si.merge_incoming_state(base, incoming_full, now_today, today_date="2026-12-26")
        ss1 = after["subskills"][0]
        self.assertEqual(ss1["level"], 2)
        self.assertEqual(ss1["lastCheckedAt"], now_today)
        self.assertEqual(ss1["lastCheckedDate"], oracle_local_date_key("2026-12-26"))

        # Subsequent same-day promotion of SS1 to L4 must be blocked by cross-day L4 guard.
        with self.assertRaisesRegex(ValueError, "cross-day L4 guard"):
            si.merge_incoming_state(
                after,
                {"subskills": [{"id": "SS1", "level": 4, "unpromptedRecallPassed": True}]},
                "2026-12-26T12:00:00.000Z",
                today_date="2026-12-26",
            )

    def test_blk1_r2_full_state_untouched_l0_sibling_keeps_null_timestamps(self):
        stale_at = "2026-12-20T01:00:00Z"
        stale_date = "2026-12-20"
        base = si.bootstrap_state("R2_FIX1", "05_Study/R2_FIX1.md", "回归题", ["主张甲", "主张乙"], triaged=True)
        base["subskills"][0].update({
            "level": 1,
            "independentChecks": 0,
            "unpromptedRecallPassed": False,
            "lastCheckedAt": stale_at,
            "lastCheckedDate": stale_date,
        })
        base["subskills"][1].update({
            "level": 0,
            "independentChecks": 0,
            "unpromptedRecallPassed": False,
            "lastCheckedAt": None,
            "lastCheckedDate": None,
        })

        incoming_full = {
            "subskills": [
                {
                    "id": "SS1",
                    "h2": "主张甲",
                    "level": 2,
                    "independentChecks": 0,
                    "unpromptedRecallPassed": False,
                    "lastCheckedAt": stale_at,
                    "lastCheckedDate": stale_date,
                },
                {
                    "id": "SS2",
                    "h2": "主张乙",
                    "level": 0,
                    "independentChecks": 0,
                    "unpromptedRecallPassed": False,
                    "lastCheckedAt": None,
                    "lastCheckedDate": None,
                },
            ]
        }
        now_today = "2026-12-26T08:00:00.000Z"
        after, _ = si.merge_incoming_state(base, incoming_full, now_today, today_date="2026-12-26")
        ss2 = after["subskills"][1]
        self.assertEqual(ss2["level"], 0)
        self.assertIsNone(ss2["lastCheckedAt"])
        self.assertIsNone(ss2["lastCheckedDate"])

    def test_blk2_non_chunk_entry_points_do_not_cause_duplicates_or_deadlock(self):
        chunk_pt = make_point("05_Study/R2_TOPIC.md", "p-chunk", next_review="2026-12-26T00:00:00.000Z")
        extract_pt = make_point("05_Study/R2_TOPIC.md", "p-extract", next_review="2026-12-26T00:00:00.000Z")
        extract_pt["pointType"] = "extract"
        self.write_deck([chunk_pt, extract_pt])

        _, deck = si.load_deck(self.vault)
        matches = si.find_points_by_path(deck, "05_Study/R2_TOPIC.md")
        self.assertEqual([p["id"] for _, p in matches], ["p-chunk"])

        due_rep = self.run_json(["due", "--vault", str(self.vault), "--as-of", "2026-12-26", "--json"])
        self.assertEqual(due_rep["duplicates"], [])
        self.assertEqual([it["id"] for it in due_rep["items"]], ["p-chunk"])

        exp_rep = self.run_json(["export-priorities", "--vault", str(self.vault), "--json"])
        self.assertEqual([t["topicId"] for t in exp_rep["activeTopics"]], ["R2_TOPIC"])

    def test_blk3_collect_due_guide_items_excludes_suspended(self):
        guide_rel = "07_Resource/Personal/guide_demo.md"
        guide_path = self.vault / guide_rel
        guide_path.parent.mkdir(parents=True, exist_ok=True)
        guide_path.write_text("---\nstatus: active\n---\n# 指引\n- 卡点 ^b1\n", encoding="utf-8")

        pt_active = make_point(guide_rel, "g-active", status="new", next_review="2026-12-26T00:00:00.000Z")
        pt_active["metadata"]["blockId"] = "b1"
        pt_susp = make_point(guide_rel, "g-susp", status="suspended", next_review="2026-12-26T00:00:00.000Z")
        pt_susp["metadata"]["blockId"] = "b1"
        guide_deck = self.vault / si.POINTS_DIR_REL / si.GUIDE_DECK_FILENAME
        guide_deck.write_text(json.dumps({"points": [pt_active, pt_susp]}, ensure_ascii=False, indent=2), encoding="utf-8")

        items = si.collect_due_guide_items(self.vault, "2026-12-26")
        self.assertEqual([it["pointId"] for it in items], ["g-active"])

    def test_blk4_migrate_split_remaps_next_focus_to_new_ss_ids(self):
        self.write_topic("SRC", topic_content("SRC", "源题", h2s=["留存甲", "移出乙", "留存丙"]))
        st = si.bootstrap_state("SRC", "05_Study/SRC.md", "源题", ["留存甲", "移出乙", "留存丙"], triaged=True)
        st["subskills"][0]["level"] = 2
        st["subskills"][2]["level"] = 1
        st["nextFocus"] = ["SS3", "SS2"]  # SS3=留存丙 will become SS2; SS2=移出乙 is removed
        self.write_state("SRC", st)
        self.write_deck([make_point("05_Study/SRC.md", "p-src", priority=8)])

        # On disk, 移出乙 has been removed from SRC.
        self.write_topic("SRC", topic_content("SRC", "源题", h2s=["留存甲", "留存丙"]))
        manifest = self.tmp_json({
            "schemaVersion": 1,
            "sourceTopic": "SRC",
            "targetTopics": ["SRC"],
            "h2Moves": [],
            "rewrittenH2s": [],
        })
        self.run_json([
            "migrate-split", "--vault", str(self.vault),
            "--manifest", str(manifest), "--today", "2026-12-26",
            "--force-offline", "--no-reload", "--json",
        ])
        after = json.loads(self.state_path("SRC").read_text(encoding="utf-8"))
        self.assertEqual([s["h2"] for s in after["subskills"]], ["留存甲", "留存丙"])
        self.assertEqual(after["nextFocus"], ["SS2"])

    def test_blk5_triage_evergreen_ungraduated_all_l4_stays_consistent_s3(self):
        self.write_topic("EG_UNGRAD", topic_content("EG_UNGRAD", "常青未毕业", status="常青", h2s=["主张甲", "主张乙"]))
        st = si.bootstrap_state("EG_UNGRAD", "05_Study/EG_UNGRAD.md", "常青未毕业", ["主张甲", "主张乙"], triaged=False)
        for s in st["subskills"]:
            s["level"] = 4
            s["lastCheckedDate"] = "2026-12-20"
            s["unpromptedRecallPassed"] = True
        st["graduated"] = False
        self.write_state("EG_UNGRAD", st)
        self.write_deck([make_point("05_Study/EG_UNGRAD.md", "p-eg", status="suspended", next_review=si.DORMANT_ISO, interval=0)])

        rep = self.run_json([
            "triage", "--vault", str(self.vault), "--topic", "EG_UNGRAD",
            "--force-offline", "--no-reload", "--json",
        ])
        self.assertEqual(rep["stage"], "S3")
        self.assertEqual(rep["subStage"], "S3")
        pt = self.read_deck()["points"][0]
        self.assertEqual(pt["userData"]["title"], "[L4/5 · S3 待压测] EG_UNGRAD 常青未毕业")
        self.assertEqual(pt["schedule"]["intervalDays"], 7)
        self.assertEqual(pt["schedule"]["status"], "learning")

    def test_due_include_dormant_marks_terminal_not_due(self):
        self.write_deck([make_point("05_Study/R2_TOPIC.md", "p-done", status="done", next_review="2026-12-20T00:00:00.000Z")])
        rep = self.run_json(["due", "--vault", str(self.vault), "--as-of", "2026-12-26", "--include-dormant", "--json"])
        self.assertEqual(len(rep["items"]), 1)
        self.assertFalse(rep["items"][0]["isDue"])

    def test_format_status_markdown_normalizes_scalar_tags_and_mn_roots(self):
        rep = {
            "topicId": "R2_TOPIC",
            "h1": "回归测试题",
            "relPath": "05_Study/R2_TOPIC.md",
            "frontmatter": {"状态": "生长中", "tags": "Area/测试", "mn_roots": "F0000000-0000-4000-8000-000000000001"},
            "h2Claims": [],
            "weave": {"present": False},
            "state": {"initialized": False, "synthesizedPreview": {"subskills": []}},
        }
        md = si.format_status_markdown(rep)
        self.assertIn("tags: `Area/测试`", md)
        self.assertIn("mn_roots: `F0000000-0000-4000-8000-000000000001`", md)


if __name__ == "__main__":
    unittest.main()
