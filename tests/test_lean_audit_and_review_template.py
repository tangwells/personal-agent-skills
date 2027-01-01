"""Contract tests for the child-repository review template and lean audit skill."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
REVIEW_TEMPLATE_PATH = REPO_ROOT / "governance" / "REVIEW_TEMPLATE.md"
SKILL_PATH = REPO_ROOT / "skills" / "lean-code-audit" / "SKILL.md"
OPENAI_CONFIG_PATH = REPO_ROOT / "skills" / "lean-code-audit" / "agents" / "openai.yaml"
SKILL_GRAPH_PATH = REPO_ROOT / "skill-graph.json"
CHECK_SCRIPT_PATH = REPO_ROOT / "scripts" / "check.sh"

MAC_USER_PREFIX = "/" + "Users" + "/"
LINUX_USER_PREFIX = "/" + "home" + "/"
WIN_USER_PREFIX = "C:\\" + "Users" + "\\"
ALLOWED_LAYERS = {
    "router",
    "mn-infra",
    "mn-ingest",
    "mn-review",
    "ob-capture",
    "ob-synthesis",
    "ob-governance",
    "external-drill",
}


class TestLeanAuditAndReviewTemplate(unittest.TestCase):
    maxDiff = None

    def _read_required(self, path: Path) -> str:
        self.assertTrue(path.is_file(), f"Missing required file: {path.relative_to(REPO_ROOT)}")
        return path.read_text(encoding="utf-8")

    def _assert_no_local_absolute_path(self, text: str, label: str) -> None:
        forbidden = (
            MAC_USER_PREFIX,
            LINUX_USER_PREFIX,
            WIN_USER_PREFIX,
        )
        found = [prefix for prefix in forbidden if prefix in text]
        self.assertEqual(found, [], f"{label} contains local absolute path prefix(es): {found}")

    def test_review_template_is_compact_and_keeps_minimal_change_guardrails(self) -> None:
        text = self._read_required(REVIEW_TEMPLATE_PATH)
        line_count = len(text.splitlines())

        self.assertGreaterEqual(line_count, 15)
        self.assertLessEqual(line_count, 28)
        self._assert_no_local_absolute_path(text, "governance/REVIEW_TEMPLATE.md")

        required_clauses = {
            "surgical changes": (
                "外科手术式最小改动（Surgical Changes）",
                "仅修改本切片任务单明确相关的代码、配置与测试",
                "严禁顺手重构无关函数、改无关注释或做全局格式化",
            ),
            "reuse and dependency discipline": (
                "复用 → 标准库 → 禁乱加依赖",
                "仓内已有 helper/SSOT → 运行时标准库/平台原生 → 既有已装依赖",
                "严禁为小功能引入新第三方包或重复造轮子",
            ),
            "abstraction and safety boundaries": (
                "拒绝空壳抽象，严守安全与边界底线",
                "多层透传包装或假想扩展点",
                "信任边界校验",
                "路径/注入安全守卫",
                "fail-closed 错误处理",
                "有效单测",
            ),
        }
        missing_clauses = [
            f"{clause_name}: {snippet}"
            for clause_name, snippets in required_clauses.items()
            for snippet in snippets
            if snippet not in text
        ]
        self.assertEqual(missing_clauses, [])

    def test_lean_audit_skill_is_on_demand_and_covers_all_four_dimensions(self) -> None:
        text = self._read_required(SKILL_PATH)
        self._assert_no_local_absolute_path(text, "skills/lean-code-audit/SKILL.md")
        self.assertIn("name: lean-code-audit", text)
        self.assertIn("disable-model-invocation: true", text)
        self.assertIn("仅只读，不修改源码、配置、依赖、锁文件", text)

        for snippet in (
            "仅在多轮 AI 迭代后、大里程碑收尾或配合 `/improve-codebase-architecture` 时按需手动调用",
            "严禁注册为 model-invoked、常驻规则、后台巡检或注入全局上下文",
        ):
            self.assertIn(snippet, text)

        required_dimensions = {
            "dead code and zombie branches": (
                "死代码与僵尸分支",
                "未引用函数/导出/配置/开关",
                "已无受支持调用方的废弃兼容层",
            ),
            "reinvented standard library or existing helpers": (
                "重造标准库或仓内已有轮子",
                "标准库/平台原生能力",
                "重复实现仓内 SSOT helper",
            ),
            "useless wrappers and over-abstraction": (
                "无用包装层与过度抽象",
                "单次调用透传壳",
                "无实际分支的工厂/策略模式",
                "假想未来预留的扩展点",
            ),
            "redundant dependencies": (
                "冗余依赖",
                "仅为极少简单调用引入的第三方包",
                "未使用依赖声明",
            ),
        }
        missing_dimensions = [
            f"{dimension}: {snippet}"
            for dimension, snippets in required_dimensions.items()
            for snippet in snippets
            if snippet not in text
        ]
        self.assertEqual(missing_dimensions, [])

        for snippet in (
            "严禁以“瘦身/极简”为由删减信任边界校验、路径/注入安全守卫、fail-closed 错误处理或有效回归测试",
            "仅输出以下行动清单",
            "仓库相对路径与行号",
            "可从仓库根目录运行的命令",
        ):
            self.assertIn(snippet, text)

        output_match = re.search(r"```text\n(.*?)\n```", text, re.DOTALL)
        self.assertIsNotNone(output_match, "Missing executable action-list output block")
        rows = [line.strip() for line in output_match.group(1).splitlines() if line.strip()]
        self.assertEqual(len(rows), 3)
        labels = []
        for row in rows:
            label = row.removeprefix("- ").split("｜", 1)[0]
            labels.append(label)
            self.assertIn("｜原因：", row)
            self.assertIn("｜验证：", row)
            self.assertRegex(row, r"｜验证：`[^`]+`")
        self.assertEqual(labels, ["删", "合并", "替换为标准库"])

    def test_openai_metadata_keeps_lean_audit_user_invoked(self) -> None:
        text = self._read_required(OPENAI_CONFIG_PATH)
        self._assert_no_local_absolute_path(text, "skills/lean-code-audit/agents/openai.yaml")
        self.assertRegex(text, r"(?m)^policy:\s*$")
        self.assertRegex(text, r"(?m)^\s+allow_implicit_invocation:\s*false\s*$")
        self.assertIn("display_name:", text)
        self.assertIn("short_description:", text)

    def test_skill_graph_registers_lean_audit_as_read_only_user_skill(self) -> None:
        text = self._read_required(SKILL_GRAPH_PATH)
        self._assert_no_local_absolute_path(text, "skill-graph.json")
        graph = json.loads(text)
        self.assertIsInstance(graph, dict)
        skills = graph.get("skills")
        self.assertIsInstance(skills, list)

        matches = [node for node in skills if isinstance(node, dict) and node.get("id") == "lean-code-audit"]
        self.assertEqual(len(matches), 1, "lean-code-audit must be registered exactly once")
        node = matches[0]
        self.assertEqual(node.get("source"), "repo")
        self.assertEqual(node.get("invocation"), "user")
        self.assertIn(node.get("layer"), ALLOWED_LAYERS)
        self.assertEqual(node.get("writes"), [])
        self.assertIsInstance(node.get("owns_specs"), list)
        self.assertIsInstance(node.get("handoffs"), list)

        model_tier = node.get("model_tier")
        self.assertIsInstance(model_tier, dict)
        for field in ("primary", "thinking", "subagent"):
            self.assertIsInstance(model_tier.get(field), str)
            self.assertTrue(model_tier[field].strip(), f"model_tier.{field} must be non-empty")

    def test_ask_knowledge_handoffs_include_lean_code_audit(self) -> None:
        graph = json.loads(self._read_required(SKILL_GRAPH_PATH))
        skills = graph.get("skills")
        self.assertIsInstance(skills, list)

        matches = [node for node in skills if isinstance(node, dict) and node.get("id") == "ask-knowledge"]
        self.assertEqual(len(matches), 1, "ask-knowledge must be registered exactly once")
        handoffs = matches[0].get("handoffs")
        self.assertIsInstance(handoffs, list)
        self.assertIn(
            {"to": "lean-code-audit", "context": "continue"},
            handoffs,
            "ask-knowledge.handoffs must include lean-code-audit with context=continue",
        )

    def test_check_script_runs_lean_audit_contract_tests(self) -> None:
        text = self._read_required(CHECK_SCRIPT_PATH)
        self.assertRegex(
            text,
            r"(?m)^\s*run_step\s+.*tests/test_lean_audit_and_review_template\.py\b",
            "scripts/check.sh must run tests/test_lean_audit_and_review_template.py",
        )


if __name__ == "__main__":
    unittest.main()
