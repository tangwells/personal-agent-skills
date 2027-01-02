"""Structural, schema, and redaction tests for governance team rules SSOT and routing table."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SSOT_PATH = REPO_ROOT / "governance" / "TEAM_RULES_SSOT.md"
ROUTING_PATH = REPO_ROOT / "governance" / "RULE_ROUTING_TABLE.json"
AGENTS_PATH = REPO_ROOT / "AGENTS.md"
README_PATH = REPO_ROOT / "README.md"

EXPECTED_RULE_IDS = (
    "TR-001",
    "TR-002",
    "TR-003",
    "TR-004",
    "TR-005",
    "TR-006",
    "TR-007",
)
EXPECTED_COORDINATION_BOTS = (
    "小秘",
    "项目管理主管",
    "知识管理主管",
)
EXPECTED_ALL_BOTS = (
    "小秘",
    "项目管理主管",
    "知识管理主管",
    "财务主管",
    "算法工程师",
    "IE工程师",
    "软件工程师",
    "前端设计",
    "MN与Anki负责人",
    "工程质检官",
    "知识质检官",
)

MAC_USER_PREFIX = "/" + "Users" + "/"
WIN_USER_PREFIX = "C:\\" + "Users" + "\\"
UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
SECRET_RE = re.compile(
    r"(?:sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]+PRIVATE KEY-----)"
)
ANCHOR_TAG_RE = re.compile(r'<a\s+id="([a-z0-9-]+)"\s*></a>')
RULE_HEADING_RE = re.compile(r"^##\s+(TR-\d{3})\b", re.MULTILINE)


class TestTeamRulesSSOT(unittest.TestCase):
    def _load_routing(self) -> dict:
        self.assertTrue(ROUTING_PATH.is_file(), f"Missing routing table: {ROUTING_PATH}")
        data = json.loads(ROUTING_PATH.read_text(encoding="utf-8"))
        self.assertIsInstance(data, dict)
        return data

    def _load_ssot(self) -> str:
        self.assertTrue(SSOT_PATH.is_file(), f"Missing SSOT document: {SSOT_PATH}")
        return SSOT_PATH.read_text(encoding="utf-8")

    def test_required_files_exist(self) -> None:
        self.assertTrue(SSOT_PATH.is_file(), "governance/TEAM_RULES_SSOT.md must exist")
        self.assertTrue(ROUTING_PATH.is_file(), "governance/RULE_ROUTING_TABLE.json must exist")

    def test_routing_table_schema_and_bots(self) -> None:
        data = self._load_routing()
        self.assertEqual(data.get("schema_version"), 1)
        self.assertEqual(data.get("ssot_path"), "governance/TEAM_RULES_SSOT.md")
        self.assertIn("TEAM_RULES_SSOT.md", data.get("memory_pointer_template", ""))

        audit = data.get("weekly_memory_audit")
        self.assertIsInstance(audit, dict)
        self.assertEqual(audit.get("owner_bot"), "财务主管")
        self.assertIn("周一", audit.get("schedule", ""))
        self.assertIn("10:00", audit.get("schedule", ""))
        self.assertTrue(audit.get("blind_delete_forbidden"))

        bots = data.get("bots")
        self.assertIsInstance(bots, list)
        bot_names = [b.get("name") for b in bots]
        self.assertEqual(len(bot_names), len(EXPECTED_ALL_BOTS))
        self.assertEqual(set(bot_names), set(EXPECTED_ALL_BOTS))
        self.assertEqual(len(set(bot_names)), len(bot_names))

        bot_tiers = {b.get("name"): b.get("tier") for b in bots}
        self.assertEqual(
            {name for name, tier in bot_tiers.items() if tier == "coordination"},
            set(EXPECTED_COORDINATION_BOTS),
        )
        self.assertEqual(bot_tiers.get("软件工程师"), "execution")
        self.assertEqual(bot_tiers.get("前端设计"), "execution")

        allowed_bot_keys = {"name", "tier", "rules"}
        unexpected_keys = [
            (b.get("name"), sorted(set(b.keys()) - allowed_bot_keys))
            for b in bots
            if set(b.keys()) - allowed_bot_keys
        ]
        self.assertEqual(unexpected_keys, [])

    def test_rules_structure_uniqueness_and_patterns(self) -> None:
        data = self._load_routing()
        rules = data.get("rules")
        self.assertIsInstance(rules, list)
        rule_ids = [r.get("rule_id") for r in rules]
        self.assertEqual(rule_ids, list(EXPECTED_RULE_IDS))
        self.assertEqual(len(set(rule_ids)), len(rule_ids))

        valid_roles = set(EXPECTED_ALL_BOTS) | {"all"}
        invalid_applies = [
            (r["rule_id"], role)
            for r in rules
            for role in r.get("applies_to", [])
            if role not in valid_roles
        ]
        self.assertEqual(invalid_applies, [])

        empty_applies = [r["rule_id"] for r in rules if not r.get("applies_to")]
        self.assertEqual(empty_applies, [])

        empty_keywords = [
            r["rule_id"]
            for r in rules
            if not isinstance(r.get("dedup_keywords"), list) or not r["dedup_keywords"]
        ]
        self.assertEqual(empty_keywords, [])

        bad_regexes = []
        self.assertEqual(len(rules), len(EXPECTED_RULE_IDS))
        for rule in rules:
            keywords = rule["dedup_keywords"]
            self.assertTrue(len(keywords) > 0)
            for pattern in keywords:
                try:
                    re.compile(pattern)
                except re.error as exc:
                    bad_regexes.append((rule["rule_id"], pattern, str(exc)))
        self.assertEqual(bad_regexes, [])

        by_id = {r["rule_id"]: r for r in rules}
        self.assertEqual(
            set(by_id["TR-004"].get("coordination_soul_sync", [])),
            set(EXPECTED_COORDINATION_BOTS),
        )
        self.assertEqual(
            set(by_id["TR-006"].get("coordination_soul_sync", [])),
            {"软件工程师"},
        )
        self.assertEqual(
            set(by_id["TR-006"].get("applies_to", [])),
            {"软件工程师", "工程质检官"},
        )

    def test_ssot_and_routing_table_one_to_one_anchors(self) -> None:
        ssot = self._load_ssot()
        data = self._load_routing()
        rules = data["rules"]

        ssot_rule_ids = RULE_HEADING_RE.findall(ssot)
        self.assertEqual(ssot_rule_ids, list(EXPECTED_RULE_IDS))

        ssot_anchors = set(ANCHOR_TAG_RE.findall(ssot))
        routing_anchors = [r.get("anchor") for r in rules]
        self.assertEqual(len(set(routing_anchors)), len(EXPECTED_RULE_IDS))
        self.assertEqual(ssot_anchors, set(routing_anchors))

        missing_titles = [r["rule_id"] for r in rules if r["title"] not in ssot]
        self.assertEqual(missing_titles, [])

    def test_ssot_core_clauses_present(self) -> None:
        ssot = self._load_ssot()
        required_snippets = (
            "Codex `deepseek-flash`",
            "DeepSeek-V4.1-Flash",
            "--agent codex --model deepseek-flash --effort high",
            "deepseek-v4-pro",
            "Gemini Helium",
            "xhigh",
            "Gemini Neon",
            "跨模型族异构盲审",
            "5 折半价",
            "--chat new",
            "--item",
            "3–8 行",
            "03:00–03:30",
            "财务主管",
            "/in-your-own-words",
            "硬边界",
            "参考启发",
            "SOUL.md",
            "MEMORY.md",
            "周一 10:00",
            "Needs you",
            "严禁任何 AI 盲删",
            "/retro",
            "≥ 3 轮",
            "RED_ESCALATE",
            "重复出现 ≥ 2 次",
            "同类联查项",
            "PASS",
            "红灯中止",
            "--chat new --type handoff",
            "工程质检官",
            "软件工程师",
            "四方平级执行角色",
            "互不承担对彼此的统筹或上下属管理",
            "每周一 09:00",
            "Shift Left",
            "去重",
        )
        missing = [s for s in required_snippets if s not in ssot]
        self.assertEqual(missing, [])

    def test_tr001_dual_pool_routing_clauses(self) -> None:
        ssot = self._load_ssot()
        data = self._load_routing()
        by_id = {r["rule_id"]: r for r in data["rules"]}
        self.assertIn("TR-001", by_id)
        tr001 = by_id["TR-001"]
        self.assertEqual(tr001.get("title"), "执行类模型分层规范")
        self.assertEqual(tr001.get("anchor"), "tr-001-model-tiering")

        section_match = re.search(
            r'<a\s+id="tr-001-model-tiering"\s*></a>\s*##\s+TR-001\b.*?(?=\n---\n|\Z)',
            ssot,
            re.DOTALL,
        )
        self.assertIsNotNone(section_match, "Missing TR-001 section in TEAM_RULES_SSOT.md")
        section = section_match.group(0)

        for snippet in (
            "代码实现、单测、脚本编写、重构、仓库级检索排查",
            "Codex `deepseek-flash`",
            "DeepSeek-V4.1-Flash",
            "--agent codex --model deepseek-flash --effort high",
            "严禁使用 `deepseek-v4-pro`",
            "同一工程切片或知识 Ticket",
            "判黄灯打回（R1 失败）",
            "R2 修复必须自动回退至 `Gemini Helium (Medium)` 一次修过",
            "严禁让 `deepseek-flash` 在硬骨头上反复拉扯",
            "拖累昂贵的 `Gemini Neon High` R2 复审",
            "L1 架构规划",
            "单向门 ADR",
            "编排决策",
            "L4 前端 0→1 视觉设计",
            "知识强协议终审",
            "`工程质检官`/`知识质检官`",
            "均保留 **`Gemini Neon`**",
            "跨模型族异构盲审",
            "`xhigh` 依旧禁用",
            "北京时间 UTC+8",
            "高峰原价仅限非中国法定节假日的工作日",
            "09:00–12:00",
            "14:00–18:00",
            "工作日 `18:00–次日 09:00`",
            "午休 `12:00–14:00`",
            "周末全天",
            "法定节假日全天",
            "5 折半价",
            "缓存命中 `$0.003` / 未命中 `$0.15` / 输出 `$0.60` /M",
        ):
            self.assertIn(snippet, section)

        for stale in (
            "停止使用 Codex DeepSeek",
            "执行类任务默认使用 **Gemini Helium",
            "常规默认统一 `medium`",
        ):
            self.assertNotIn(stale, section)

        patterns = [re.compile(p) for p in tr001.get("dedup_keywords", [])]
        for probe in (
            "Codex `deepseek-flash` / DeepSeek-V4.1-Flash",
            "停止使用 Codex DeepSeek",
            "Codex DeepSeek Flash",
            "严禁使用 `deepseek-v4-pro`",
            "R2 修复必须自动回退至 `Gemini Helium (Medium)` 一次修过",
            "工程质检官/知识质检官均保留 Gemini Neon",
            "跨模型族异构盲审",
            "09:00–12:00 与 14:00–18:00",
            "09:00-12:00 与 14:00-18:00",
            "均为 5 折半价（缓存命中 `$0.003`",
            "`xhigh` 依旧禁用",
        ):
            self.assertTrue(
                any(pattern.search(probe) for pattern in patterns),
                f"TR-001 dedup_keywords do not cover canonical clause: {probe}",
            )

        # Ensure en-dash / ASCII hyphen window and Codex DeepSeek regexes match specifically
        codex_ds_matches = [p for p in patterns if p.search("停止使用 Codex DeepSeek")]
        self.assertTrue(codex_ds_matches, "TR-001 dedup_keywords must match stale '停止使用 Codex DeepSeek'")
        self.assertTrue(
            any(p.search("Codex DeepSeek Flash") for p in patterns),
            "TR-001 dedup_keywords must match 'Codex DeepSeek Flash'",
        )
        self.assertTrue(
            any(p.search("09:00-12:00 与 14:00-18:00") for p in patterns),
            "TR-001 dedup_keywords must match ASCII hyphen peak hours",
        )
        self.assertTrue(
            any(p.search("09:00–12:00 与 14:00–18:00") for p in patterns),
            "TR-001 dedup_keywords must match en-dash peak hours",
        )

    def test_derived_skill_routing_docs_stay_aligned_with_tr001(self) -> None:
        common_stale = (
            "停用 Codex DeepSeek",
            "停止使用 Codex DeepSeek",
            "统一委派 **Gemini Helium**",
            "统一使用 **Gemini Helium**",
            "全部执行类与脚本维护工作统一派给 **Gemini Helium**",
            "编写维护交 **Gemini Helium**",
            "调用 **Gemini Helium**",
        )
        per_file_expectations = {
            REPO_ROOT / "skills" / "ask-knowledge" / "SKILL.md": (
                "Codex `deepseek-flash`",
                "严禁 `deepseek-v4-pro`",
                "`Gemini Helium (Medium)`",
                "R2 修复必须自动回退",
                "`xhigh`",
            ),
            REPO_ROOT / "skills" / "ask-knowledge" / "references" / "shared-protocols.md": (
                "Codex `deepseek-flash`",
                "严禁 `deepseek-v4-pro`",
                "`Gemini Helium (Medium)`",
                "R2 修复自动回退",
                "`xhigh`",
            ),
            REPO_ROOT / "skills" / "ob-topic-output" / "SKILL.md": (
                "Codex `deepseek-flash`",
                "严禁 `deepseek-v4-pro`",
                "`Gemini Helium (Medium)`",
                "R2 修复自动回退",
                "`xhigh`",
            ),
            REPO_ROOT / "skills" / "ob-topic-output" / "references" / "delegation.md": (
                "Codex `deepseek-flash`",
                "严禁 `deepseek-v4-pro`",
                "`Gemini Helium (Medium)`",
                "R2 修复自动回退",
                "`xhigh`",
            ),
            REPO_ROOT / "skills" / "ob-topic-output" / "references" / "split-sop.md": (
                "Codex `deepseek-flash`",
                "严禁 `deepseek-v4-pro`",
                "`Gemini Helium (Medium)`",
                "R2 修复自动回退",
                "`xhigh`",
            ),
        }

        self.assertTrue(common_stale, "common_stale blacklist must not be empty")
        self.assertEqual(len(per_file_expectations), 5)
        doc_texts = {
            path: path.read_text(encoding="utf-8")
            for path in per_file_expectations
        }
        stale_hits = [
            (str(path.relative_to(REPO_ROOT)), stale)
            for path, text in doc_texts.items()
            for stale in common_stale
            if stale in text
        ]
        self.assertEqual(stale_hits, [], f"Stale routing phrases found: {stale_hits}")

        missing_required = [
            (str(path.relative_to(REPO_ROOT)), required)
            for path, required_snippets in per_file_expectations.items()
            for required in required_snippets
            if required not in doc_texts[path]
        ]
        self.assertEqual(missing_required, [], f"Missing TR-001 clauses: {missing_required}")

        graph_path = REPO_ROOT / "skill-graph.json"
        graph = json.loads(graph_path.read_text(encoding="utf-8"))
        skills_by_id = {node["id"]: node for node in graph.get("skills", [])}
        expected_deepseek_nodes = (
            "mn-bridge",
            "mn-audit",
            "mn-review-collect",
            "mn-anki-reconcile",
            "mn-card-diagnose",
            "mn-search",
            "ob-reading-guide",
            "ob-area-audit",
        )
        self.assertEqual(len(expected_deepseek_nodes), 8)
        checked_nodes = 0
        for skill_id in expected_deepseek_nodes:
            self.assertIn(skill_id, skills_by_id, f"Missing node in skill-graph.json: {skill_id}")
            model_tier = skills_by_id[skill_id].get("model_tier", {})
            primary = model_tier.get("primary", "")
            thinking = model_tier.get("thinking", "")
            self.assertIn(
                "Codex DeepSeek Flash",
                primary,
                f"skill-graph.json node {skill_id} primary must include 'Codex DeepSeek Flash', got: {primary!r}",
            )
            self.assertNotIn(
                "Hydrogen",
                primary,
                f"skill-graph.json node {skill_id} primary must not retain 'Hydrogen', got: {primary!r}",
            )
            self.assertNotIn(
                "Helium",
                primary,
                f"skill-graph.json node {skill_id} primary must not retain 'Helium', got: {primary!r}",
            )
            self.assertIn(
                "high",
                thinking,
                f"skill-graph.json node {skill_id} thinking must include 'high', got: {thinking!r}",
            )
            checked_nodes += 1
        self.assertEqual(checked_nodes, len(expected_deepseek_nodes))

    def test_tr006_post_close_retro_trigger_clauses(self) -> None:
        ssot = self._load_ssot()
        data = self._load_routing()
        by_id = {r["rule_id"]: r for r in data["rules"]}
        self.assertIn("TR-006", by_id)
        tr006 = by_id["TR-006"]
        self.assertEqual(tr006.get("anchor"), "tr-006-post-close-retro-trigger")

        section_match = re.search(
            r'<a\s+id="tr-006-post-close-retro-trigger"\s*></a>\s*##\s+TR-006\b.*?(?=\n---\n|\Z)',
            ssot,
            re.DOTALL,
        )
        self.assertIsNotNone(section_match, "Missing TR-006 section in TEAM_RULES_SSOT.md")
        section = section_match.group(0)

        for snippet in (
            "同一 Spec / 功能链条累计返工或追加 FIX 轮次",
            "≥ 3 轮",
            "触发满 2 轮 `RED_ESCALATE` 后仍需追加修复",
            "同一类阻塞缺陷在返工中",
            "重复出现 ≥ 2 次",
            "不在返工途中打断交付",
            "同类联查项",
            "最终签章 `PASS` 结案",
            "红灯中止",
            "工程质检官",
            "软件工程师",
            "--chat new --type handoff",
            "/retro",
            "台账/笔记标明",
            "每周一 09:00",
            "Shift Left",
            "不重复派单",
            "递归深度上限 = 1",
            "仅业务/特性 Spec 触发第 1 层结案后异步定向 `/retro`",
            "不再自动链式派发第 2+ 层独立 `/retro` 代码加固",
            "轻量化审视",
            "真实生产故障或安全漏洞",
            "本规范适用于 `软件工程师` 与 `工程质检官`",
        ):
            self.assertIn(snippet, section)

        depth_patterns = [re.compile(p) for p in tr006.get("dedup_keywords", [])]
        self.assertTrue(
            any(p.search("递归深度上限 = 1") for p in depth_patterns),
            "TR-006 dedup_keywords must match recursion depth cap = 1",
        )
        self.assertTrue(
            any(
                p.search("不再自动链式派发第 2+ 层独立 `/retro` 代码加固")
                for p in depth_patterns
            ),
            "TR-006 dedup_keywords must match no chained layer 2+ /retro",
        )

        bot_rules = {b["name"]: set(b.get("rules", [])) for b in data["bots"]}
        self.assertIn("TR-006", bot_rules["软件工程师"])
        self.assertIn("TR-006", bot_rules["工程质检官"])

    def test_tr007_decision_timeout_and_morning_risk_summary_clauses(self) -> None:
        ssot = self._load_ssot()
        data = self._load_routing()
        by_id = {r["rule_id"]: r for r in data["rules"]}
        self.assertIn("TR-007", by_id)
        tr007 = by_id["TR-007"]

        title = "决策推荐项 1 小时超时自动推进与早间风险汇总规范"
        anchor = "tr-007-decision-timeout-auto-proceed"
        self.assertEqual(tr007.get("title"), title)
        self.assertEqual(tr007.get("anchor"), anchor)
        self.assertEqual(tr007.get("applies_to"), ["all"])
        self.assertEqual(tr007.get("coordination_soul_sync"), [])

        approval_header = ssot.split("## 规则总览", 1)[0]
        self.assertIn("2027-01-02 在 Item 203 批复新增 `TR-007`", approval_header)
        self.assertRegex(
            ssot,
            rf"(?m)^\| `TR-007` \| {re.escape(title)} \| `#{re.escape(anchor)}` \| 全团队 11 Bot \| — \|$",
        )

        section_match = re.search(
            rf'<a\s+id="{re.escape(anchor)}"\s*></a>\s*##\s+TR-007\b.*?(?=\n---\n|\Z)',
            ssot,
            re.DOTALL,
        )
        self.assertIsNotNone(section_match, "Missing TR-007 section in TEAM_RULES_SSOT.md")
        section = section_match.group(0)

        for snippet in (
            "全团队 11 Bot",
            "`Needs you` 决策卡",
            "`--recommended <n>`",
            "清晰推荐理由",
            "可逆过程/方案选型类",
            "`--once`",
            "1 小时",
            "严禁轮询",
            "若 1 小时内主人未批复，直接按推荐项推进执行",
            "对应 Item 留言留痕",
            "「1 小时超时自动采用推荐项」",
            "供质检官汇总",
            "代码与产物留在独立特性/集成分支内",
            "严禁私自合入 `main`",
            "严禁删除任务最终集成分支及对应子工作区（Worktree）",
            "多切片并行已汇入集成分支的中间切片临时工作区可按现行流程清理",
            "不可逆/外发单向门永不自动执行",
            "必须等待主人显式确认",
            "合入 `main`",
            "删除最终子工作区/分支",
            "推远端（`git push`）",
            "公网发布/对外发送",
            "破坏性删除（含外部数据/知识库删除）",
            "使用跳过质检的逃生开关（`--owner-override-receipt`）",
            "`工程质检官`（每日 `09:00`）",
            "`知识质检官`（每日 `09:30`）",
            "过去 24 小时内的「超时自动采用推荐项的决策点」",
            "红/黄灯风险评估",
            "汇总推送给主人审阅",
            "待质检官复核并经主人最终确认后",
            "再执行合入 `main` 与清理最终子工作区",
            "若主人已在 1 小时内批复，以主人批复为准并取消/忽略超时推进",
            "遇到高危阻断或不可逆单向门仍按既有红灯机制即时上报，不拖延至次日早间推送",
        ):
            self.assertIn(snippet, section)

        bot_rules = {b["name"]: b.get("rules", []) for b in data["bots"]}
        self.assertEqual(set(bot_rules), set(EXPECTED_ALL_BOTS))
        for bot_name in EXPECTED_ALL_BOTS:
            self.assertIn("TR-007", bot_rules[bot_name], f"{bot_name} must include TR-007")

        role_table = ssot.split("## 全团队 11 Bot 角色与分层清单", 1)[1].split(
            "## 变更与验收", 1
        )[0]
        for bot_name in EXPECTED_ALL_BOTS:
            row_match = re.search(
                rf"^\| `{re.escape(bot_name)}` \| `[^`]+` \| ([^|]+) \|$",
                role_table,
                re.MULTILINE,
            )
            self.assertIsNotNone(row_match, f"Missing role-table row for {bot_name}")
            self.assertIn(
                "TR-007",
                row_match.group(1),
                f"{bot_name} role-table row must include TR-007",
            )

        patterns = [re.compile(p) for p in tr007.get("dedup_keywords", [])]
        for probe in (
            "1 小时超时自动推进",
            "推荐项与推荐理由",
            "早间汇总推送风险决策点",
            "不可逆单向门禁用自动执行",
            "最终集成分支与最终子工作区保留",
        ):
            self.assertTrue(
                any(pattern.search(probe) for pattern in patterns),
                f"TR-007 dedup_keywords do not cover canonical clause: {probe}",
            )

        nested_quantifier_re = re.compile(r"\((?:\?:)?[^()]*[*+][^()]*\)[*+{]")
        unsafe_patterns = [
            pattern
            for pattern in tr007.get("dedup_keywords", [])
            if nested_quantifier_re.search(pattern)
        ]
        self.assertEqual(
            unsafe_patterns,
            [],
            f"TR-007 dedup_keywords contain nested unbounded quantifiers: {unsafe_patterns}",
        )

    def test_bot_rule_references_have_no_dangling_ids(self) -> None:
        data = self._load_routing()
        valid_ids = {r["rule_id"] for r in data["rules"]}
        dangling = [
            (b["name"], rid)
            for b in data["bots"]
            for rid in b.get("rules", [])
            if rid not in valid_ids
        ]
        self.assertEqual(dangling, [])

    def test_redaction_and_no_local_paths_or_uuids(self) -> None:
        ssot = self._load_ssot()
        routing_raw = ROUTING_PATH.read_text(encoding="utf-8")
        combined = f"{ssot}\n{routing_raw}"
        self.assertNotIn(MAC_USER_PREFIX, combined, "Governance files contain macOS user path")
        self.assertNotIn(WIN_USER_PREFIX, combined, "Governance files contain Windows user path")
        self.assertEqual(UUID_RE.findall(combined), [], "Governance files contain UUID")
        self.assertEqual(SECRET_RE.findall(combined), [], "Governance files contain secret pattern")

    def test_repo_indexes_link_governance_ssot(self) -> None:
        agents = AGENTS_PATH.read_text(encoding="utf-8")
        readme = README_PATH.read_text(encoding="utf-8")
        self.assertIn("governance/TEAM_RULES_SSOT.md", agents)
        self.assertIn("governance/RULE_ROUTING_TABLE.json", agents)
        self.assertIn("governance/TEAM_RULES_SSOT.md", readme)
        self.assertIn("governance/RULE_ROUTING_TABLE.json", readme)


if __name__ == "__main__":
    unittest.main()
