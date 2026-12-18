#!/usr/bin/env python3
"""Unit tests for check_skills.py governance gates (Python 3.9 stdlib only)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Optional

import check_skills


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _make_openai_yaml(display_name: str, allow_implicit: bool) -> str:
    val = "true" if allow_implicit else "false"
    return (
        "interface:\n"
        f'  display_name: "{display_name}"\n'
        f'  short_description: "Test skill {display_name}"\n'
        "policy:\n"
        f"  allow_implicit_invocation: {val}\n"
    )


def _make_skill_md(
    name: str,
    *,
    disable_model_invocation: Optional[bool] = None,
    body: str = "# Body\n\nSimple body.\n",
) -> str:
    lines = [
        "---",
        f"name: {name}",
        f"description: Test description for {name}.",
    ]
    if disable_model_invocation is not None:
        val = "true" if disable_model_invocation else "false"
        lines.append(f"disable-model-invocation: {val}")
    lines.append("---")
    lines.append("")
    return "\n".join(lines) + body


def build_valid_repo(root: Path) -> Path:
    """Create a minimal compliant skill repository fixture under root."""
    skills_dir = root / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)

    graph = {
        "schema_version": 1,
        "skills": [
            {
                "id": "ask-knowledge",
                "source": "repo",
                "layer": "router",
                "invocation": "user",
                "writes": [],
                "owns_specs": [],
                "handoffs": [
                    {"to": "mn-bridge", "context": "continue"},
                    {"to": "ob-glossary", "context": "continue"},
                    {"to": "ob-topic-output", "context": "new_session"},
                    {"to": "socratic-tutor", "context": "new_session"},
                ],
                "model_tier": {"primary": "Hydrogen", "thinking": "low", "subagent": "none"},
            },
            {
                "id": "mn-bridge",
                "source": "repo",
                "layer": "mn-infra",
                "invocation": "model",
                "writes": [],
                "owns_specs": [],
                "handoffs": [],
                "model_tier": {"primary": "Hydrogen", "thinking": "low", "subagent": "none"},
            },
            {
                "id": "ob-glossary",
                "source": "repo",
                "layer": "ob-governance",
                "invocation": "model",
                "writes": ["07_Resource/术语/"],
                "owns_specs": ["references/glossary-spec.md"],
                "handoffs": [{"to": "ob-topic-output", "context": "continue"}],
                "model_tier": {"primary": "Neon", "thinking": "medium", "subagent": "none"},
            },
            {
                "id": "ob-topic-output",
                "source": "repo",
                "layer": "ob-synthesis",
                "invocation": "user",
                "writes": ["05_Study/"],
                "owns_specs": ["references/delegation.md"],
                "handoffs": [
                    {"to": "ob-glossary", "context": "continue"},
                    {"to": "socratic-tutor", "context": "new_session"},
                ],
                "model_tier": {"primary": "Neon", "thinking": "medium", "subagent": "pro"},
            },
            {
                "id": "socratic-tutor",
                "source": "external",
                "layer": "external-drill",
                "invocation": "user",
                "writes": [],
                "owns_specs": [],
                "handoffs": [{"to": "ob-glossary", "context": "continue"}],
                "model_tier": {"primary": "Neon", "thinking": "medium-high", "subagent": "none"},
            },
        ],
    }
    _write(root / "skill-graph.json", json.dumps(graph, ensure_ascii=False, indent=2) + "\n")

    readme = (
        "# Personal Agent Skills\n\n"
        "## Included skills\n\n"
        "- `ask-knowledge`\n"
        "- `mn-bridge`\n"
        "- `ob-glossary`\n"
        "- `ob-topic-output`\n"
    )
    _write(root / "README.md", readme)

    ask_body = (
        "# Router\n\n"
        "## 按处境选路\n\n"
        "| 处境 | 下一站 | 完成标准 |\n"
        "| --- | --- | --- |\n"
        "| 连接诊断 | `mn-bridge` | 完成诊断 |\n"
        "| 术语治理 | `ob-glossary`（`socratic-tutor` 收尾拉起） | 完成校验 |\n"
        "| 课题输出 | `ob-topic-output` | 交付课题 |\n"
        "| 闭卷训练 | `socratic-tutor` | 达到 L4 |\n\n"
        "## 模型推荐\n\n"
        "| Skill | 主对话推荐 | 思考等级 | 子代理分流 |\n"
        "| --- | --- | --- | --- |\n"
        "| `ask-knowledge` | Hydrogen | 低 | 无 |\n"
        "| `mn-bridge` | Hydrogen | 低 | 无 |\n"
        "| `ob-glossary` | Neon | 中 | 无 |\n"
        "| `ob-topic-output` | Neon | 中 | 委派 `socratic-tutor` 前置 |\n"
        "| `socratic-tutor` | Neon | 中-高 | 无 |\n"
    )
    _write(
        skills_dir / "ask-knowledge" / "SKILL.md",
        _make_skill_md("ask-knowledge", disable_model_invocation=True, body=ask_body),
    )
    _write(
        skills_dir / "ask-knowledge" / "agents" / "openai.yaml",
        _make_openai_yaml("Ask Knowledge", allow_implicit=False),
    )

    _write(
        skills_dir / "mn-bridge" / "SKILL.md",
        _make_skill_md("mn-bridge", disable_model_invocation=None, body="# MN Bridge\n\nUses `mn-anki`.\n"),
    )
    _write(
        skills_dir / "mn-bridge" / "agents" / "openai.yaml",
        _make_openai_yaml("MN Bridge", allow_implicit=True),
    )

    _write(
        skills_dir / "ob-glossary" / "SKILL.md",
        _make_skill_md("ob-glossary", disable_model_invocation=None, body="# Glossary\n\nSee `ob-topic-output`.\n"),
    )
    _write(
        skills_dir / "ob-glossary" / "agents" / "openai.yaml",
        _make_openai_yaml("OB Glossary", allow_implicit=True),
    )
    _write(skills_dir / "ob-glossary" / "references" / "glossary-spec.md", "# Glossary Spec\n")

    topic_body = (
        "# Topic Output\n\n"
        "Follow `~/.gemini/config/skills/ob-glossary/references/glossary-spec.md`.\n"
        "Hand off to `socratic-tutor` or `ob-glossary`.\n"
    )
    _write(
        skills_dir / "ob-topic-output" / "SKILL.md",
        _make_skill_md("ob-topic-output", disable_model_invocation=True, body=topic_body),
    )
    _write(
        skills_dir / "ob-topic-output" / "agents" / "openai.yaml",
        _make_openai_yaml("OB Topic Output", allow_implicit=False),
    )
    _write(skills_dir / "ob-topic-output" / "references" / "delegation.md", "# Delegation\n")

    return root


class TestCheckSkillsGovernance(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.repo = build_valid_repo(Path(self._tmpdir.name))
        self.skills = self.repo / "skills"

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_valid_baseline_passes_with_zero_errors_and_warnings(self) -> None:
        result = check_skills.run_checks(
            repo_root=self.repo,
            skills_root=self.skills,
            ci=True,
        )
        self.assertEqual(result.exit_code, 0, msg=f"Unexpected errors: {result.governance_errors}")
        self.assertEqual(result.governance_errors, [])
        self.assertEqual(result.governance_warnings, [])
        self.assertEqual(result.bad_script_paths, [])
        self.assertEqual(result.syntax_errors, [])

    # --- Gate 1: Registry bijection & handoff integrity ---

    def test_gate1_unregistered_skill_dir_fails(self) -> None:
        _write(
            self.skills / "ob-unregistered" / "SKILL.md",
            _make_skill_md("ob-unregistered", disable_model_invocation=True),
        )
        _write(
            self.skills / "ob-unregistered" / "agents" / "openai.yaml",
            _make_openai_yaml("Unregistered", allow_implicit=False),
        )
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("ob-unregistered" in err for err in result.governance_errors),
            msg=f"Expected ob-unregistered error, got: {result.governance_errors}",
        )

    def test_gate1_ghost_skill_in_graph_fails(self) -> None:
        graph_path = self.repo / "skill-graph.json"
        graph = json.loads(graph_path.read_text(encoding="utf-8"))
        graph["skills"].append(
            {
                "id": "ob-ghost",
                "source": "repo",
                "layer": "ob-capture",
                "invocation": "user",
                "writes": [],
                "owns_specs": [],
                "handoffs": [],
                "model_tier": {"primary": "Neon", "thinking": "low", "subagent": "none"},
            }
        )
        _write(graph_path, json.dumps(graph, ensure_ascii=False, indent=2))
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("ob-ghost" in err for err in result.governance_errors),
            msg=f"Expected ob-ghost error, got: {result.governance_errors}",
        )

    def test_gate1_broken_handoff_target_fails(self) -> None:
        graph_path = self.repo / "skill-graph.json"
        graph = json.loads(graph_path.read_text(encoding="utf-8"))
        graph["skills"][1]["handoffs"].append({"to": "ob-nonexistent", "context": "continue"})
        _write(graph_path, json.dumps(graph, ensure_ascii=False, indent=2))
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("ob-nonexistent" in err for err in result.governance_errors),
            msg=f"Expected ob-nonexistent error, got: {result.governance_errors}",
        )

    def test_gate1_missing_skill_graph_fails(self) -> None:
        (self.repo / "skill-graph.json").unlink()
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("skill-graph.json" in err for err in result.governance_errors),
            msg=f"Expected skill-graph.json error, got: {result.governance_errors}",
        )

    # --- Gate 2: Three-way invocation alignment ---

    def test_gate2_user_invocation_missing_disable_flag_in_skill_md_fails(self) -> None:
        _write(
            self.skills / "ob-topic-output" / "SKILL.md",
            _make_skill_md("ob-topic-output", disable_model_invocation=None, body="# Body\n"),
        )
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("ob-topic-output" in err and "disable-model-invocation" in err for err in result.governance_errors),
            msg=f"Expected Gate 2 SKILL.md mismatch error, got: {result.governance_errors}",
        )

    def test_gate2_model_invocation_with_disable_flag_true_in_skill_md_fails(self) -> None:
        _write(
            self.skills / "mn-bridge" / "SKILL.md",
            _make_skill_md("mn-bridge", disable_model_invocation=True, body="# Body\n"),
        )
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("mn-bridge" in err and "disable-model-invocation" in err for err in result.governance_errors),
            msg=f"Expected Gate 2 model invocation mismatch error, got: {result.governance_errors}",
        )

    def test_gate2_missing_openai_yaml_fails(self) -> None:
        (self.skills / "ob-glossary" / "agents" / "openai.yaml").unlink()
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("ob-glossary" in err and "openai.yaml" in err for err in result.governance_errors),
            msg=f"Expected missing openai.yaml error, got: {result.governance_errors}",
        )

    def test_gate2_openai_yaml_allow_implicit_drift_fails(self) -> None:
        _write(
            self.skills / "ob-topic-output" / "agents" / "openai.yaml",
            _make_openai_yaml("OB Topic Output", allow_implicit=True),
        )
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("ob-topic-output" in err and "allow_implicit_invocation" in err for err in result.governance_errors),
            msg=f"Expected openai.yaml drift error, got: {result.governance_errors}",
        )

    # --- Gate 3: Router & README coverage ---

    def test_gate3_readme_missing_repo_skill_fails(self) -> None:
        readme_path = self.repo / "README.md"
        text = readme_path.read_text(encoding="utf-8").replace("- `ob-glossary`\n", "")
        _write(readme_path, text)
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("README.md" in err and "ob-glossary" in err for err in result.governance_errors),
            msg=f"Expected README coverage error, got: {result.governance_errors}",
        )

    def test_gate3_router_missing_repo_skill_in_routing_section_fails(self) -> None:
        ask_path = self.skills / "ask-knowledge" / "SKILL.md"
        text = ask_path.read_text(encoding="utf-8").replace(
            "| 术语治理 | `ob-glossary`（`socratic-tutor` 收尾拉起） | 完成校验 |\n", ""
        )
        _write(ask_path, text)
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("ob-glossary" in err and "选路" in err for err in result.governance_errors),
            msg=f"Expected routing coverage error, got: {result.governance_errors}",
        )

    def test_gate3_router_missing_external_node_in_routing_section_fails(self) -> None:
        ask_path = self.skills / "ask-knowledge" / "SKILL.md"
        text = ask_path.read_text(encoding="utf-8").replace("| 闭卷训练 | `socratic-tutor` | 达到 L4 |\n", "")
        _write(ask_path, text)
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("socratic-tutor" in err and "选路" in err for err in result.governance_errors),
            msg=f"Expected external routing coverage error, got: {result.governance_errors}",
        )

    def test_gate3_router_missing_skill_in_model_table_fails(self) -> None:
        ask_path = self.skills / "ask-knowledge" / "SKILL.md"
        text = ask_path.read_text(encoding="utf-8").replace(
            "| `ob-topic-output` | Neon | 中 | 委派 `socratic-tutor` 前置 |\n", ""
        )
        _write(ask_path, text)
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("ob-topic-output" in err and "模型" in err for err in result.governance_errors),
            msg=f"Expected model table coverage error, got: {result.governance_errors}",
        )

    def test_gate3_router_missing_external_node_in_model_table_fails_even_when_cited_in_other_column(self) -> None:
        ask_path = self.skills / "ask-knowledge" / "SKILL.md"
        text = ask_path.read_text(encoding="utf-8").replace("| `socratic-tutor` | Neon | 中-高 | 无 |\n", "")
        _write(ask_path, text)
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("socratic-tutor" in err and "模型" in err for err in result.governance_errors),
            msg=f"Expected external model table coverage error, got: {result.governance_errors}",
        )

    # --- Gate 4: Cross-skill reference validity ---

    def test_gate4_typo_skill_reference_fails(self) -> None:
        _write(
            self.skills / "ob-topic-output" / "SKILL.md",
            _make_skill_md(
                "ob-topic-output",
                disable_model_invocation=True,
                body="# Topic Output\n\n调用ob-glosary（见glossary-spec.md）。\n",
            ),
        )
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("ob-glosary" in err for err in result.governance_errors),
            msg=f"Expected ob-glosary unknown ref error, got: {result.governance_errors}",
        )

    def test_gate4_filenames_and_non_skill_identifiers_do_not_false_positive(self) -> None:
        body = (
            "# Topic Output\n\n"
            "See [references/mn-output-contract.md](references/mn-output-contract.md) and `ob-helper.py`.\n"
            'Run `--out "${TMPDIR:-/tmp}/mn-distill-review-$(date +%Y%m%d-%H%M%S).html"`.\n'
            "Preview `[mn-distill-review-....html](file:///tmp/mn-distill-review-....html)`.\n"
            "Non-skill ids: `mn-deck-jump`, `<nav class=\"mn-outline\">`, `--only mn-todos`, `mn-anki`.\n"
        )
        _write(
            self.skills / "ob-topic-output" / "SKILL.md",
            _make_skill_md("ob-topic-output", disable_model_invocation=True, body=body),
        )
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 0, msg=f"Unexpected false positives: {result.governance_errors}")
        self.assertEqual(result.governance_errors, [])

    # --- Gate 5: SSOT anti-duplication & path pointer validity ---

    def test_gate5_duplicate_owned_spec_in_sibling_skill_fails(self) -> None:
        _write(
            self.skills / "ob-topic-output" / "references" / "glossary-spec.md",
            "# Stale duplicate copy\n",
        )
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("glossary-spec.md" in err and "ob-topic-output" in err for err in result.governance_errors),
            msg=f"Expected duplicate SSOT error, got: {result.governance_errors}",
        )

    def test_gate5_missing_owned_spec_in_owner_fails(self) -> None:
        (self.skills / "ob-glossary" / "references" / "glossary-spec.md").unlink()
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("glossary-spec.md" in err and "ob-glossary" in err for err in result.governance_errors),
            msg=f"Expected missing owned spec error, got: {result.governance_errors}",
        )

    def test_gate5_pointer_adjacent_to_chinese_parens_passes(self) -> None:
        _write(
            self.skills / "ob-topic-output" / "SKILL.md",
            _make_skill_md(
                "ob-topic-output",
                disable_model_invocation=True,
                body="# Topic Output\n\n遵循 ~/.gemini/config/skills/ob-glossary/references/glossary-spec.md（术语规范）。\n",
            ),
        )
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 0, msg=f"Unexpected pointer errors: {result.governance_errors}")

    def test_gate5_broken_repo_skill_pointer_fails(self) -> None:
        _write(
            self.skills / "ob-topic-output" / "SKILL.md",
            _make_skill_md(
                "ob-topic-output",
                disable_model_invocation=True,
                body="# Topic Output\n\nRead `~/.gemini/config/skills/ob-glossary/references/missing.md`.\n",
            ),
        )
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("missing.md" in err for err in result.governance_errors),
            msg=f"Expected broken pointer error, got: {result.governance_errors}",
        )

    def test_gate5_external_skill_pointer_checked_in_local_mode_and_skipped_in_ci(self) -> None:
        _write(
            self.skills / "ob-topic-output" / "SKILL.md",
            _make_skill_md(
                "ob-topic-output",
                disable_model_invocation=True,
                body="# Topic Output\n\nRead `~/.gemini/config/skills/socratic-tutor/SKILL.md`.\n",
            ),
        )
        # In CI mode, external pointer check is skipped.
        ci_result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(ci_result.exit_code, 0, msg=f"CI should skip external pointer: {ci_result.governance_errors}")

        # In local (non-CI) mode, missing external pointer fails.
        fake_gemini = self.repo / "fake_gemini_skills"
        fake_gemini.mkdir()
        for skill_name in ("ask-knowledge", "mn-bridge", "ob-glossary", "ob-topic-output"):
            (fake_gemini / skill_name).symlink_to(self.skills / skill_name)

        local_missing = check_skills.run_checks(
            repo_root=self.repo,
            skills_root=self.skills,
            ci=False,
            skip_cc_sync=True,
            gemini_skills_dir=fake_gemini,
        )
        self.assertEqual(local_missing.exit_code, 1)
        self.assertTrue(
            any("socratic-tutor/SKILL.md" in err for err in local_missing.governance_errors),
            msg=f"Expected broken external pointer error, got: {local_missing.governance_errors}",
        )

        # Once present in gemini_skills_dir, local mode passes.
        _write(fake_gemini / "socratic-tutor" / "SKILL.md", "# Socratic Tutor\n")
        local_ok = check_skills.run_checks(
            repo_root=self.repo,
            skills_root=self.skills,
            ci=False,
            skip_cc_sync=True,
            gemini_skills_dir=fake_gemini,
        )
        self.assertEqual(local_ok.exit_code, 0, msg=f"Unexpected local errors: {local_ok.governance_errors}")

    # --- Gate 6: Directory hygiene & SKILL.md line-count soft limit ---

    def test_gate6_runtime_state_json_in_skill_dir_fails(self) -> None:
        _write(self.skills / "mn-bridge" / "foo-state.json", '{"last_run": 1}\n')
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any("foo-state.json" in err for err in result.governance_errors),
            msg=f"Expected runtime state error, got: {result.governance_errors}",
        )

    def test_gate6_skill_md_over_180_lines_warns_without_failing(self) -> None:
        header = _make_skill_md("ob-glossary", disable_model_invocation=None, body="")
        header_lines = len(header.splitlines())
        filler = "\n".join(f"Line {i}" for i in range(185 - header_lines)) + "\n"
        _write(self.skills / "ob-glossary" / "SKILL.md", header + filler)

        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 0, msg=f"Warning should not fail: {result.governance_errors}")
        self.assertEqual(result.governance_errors, [])
        self.assertTrue(
            any("ob-glossary" in w and "185" in w for w in result.governance_warnings),
            msg=f"Expected 185-line warning, got: {result.governance_warnings}",
        )

    def test_gate6_skill_md_at_exact_180_lines_produces_no_warning(self) -> None:
        header = _make_skill_md("ob-glossary", disable_model_invocation=None, body="")
        header_lines = len(header.splitlines())
        filler = "\n".join(f"Line {i}" for i in range(180 - header_lines)) + "\n"
        _write(self.skills / "ob-glossary" / "SKILL.md", header + filler)

        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.governance_warnings, [])

    # --- Script path guardrails (relative & bare *.py commands) ---

    def test_bare_inline_py_command_in_skill_md_fails(self) -> None:
        _write(
            self.skills / "ob-glossary" / "SKILL.md",
            _make_skill_md(
                "ob-glossary",
                disable_model_invocation=None,
                body="# Glossary\n\n运行 `glossary_tool.py lookup --target A08`。\n",
            ),
        )
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertTrue(
            any(item.startswith("ob-glossary/SKILL.md:") for item in result.bad_script_paths),
            msg=f"Expected bare inline command error, got: {result.bad_script_paths}",
        )

    def test_bare_and_relative_interpreter_script_paths_fail(self) -> None:
        _write(
            self.skills / "ob-topic-output" / "SKILL.md",
            _make_skill_md(
                "ob-topic-output",
                disable_model_invocation=True,
                body="# Topic\n\npython3 glossary_tool.py verify\npython3 scripts/run.py\n",
            ),
        )
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(len(result.bad_script_paths), 2, msg=f"Got: {result.bad_script_paths}")

    def test_full_runtime_script_path_and_bare_filename_prose_pass(self) -> None:
        _write(self.skills / "ob-glossary" / "scripts" / "glossary_tool.py", "print('ok')\n")
        _write(
            self.skills / "ob-glossary" / "SKILL.md",
            _make_skill_md(
                "ob-glossary",
                disable_model_invocation=None,
                body=(
                    "# Glossary\n\n"
                    "运行 `python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py lookup --target A08`。\n"
                    "由 `glossary_tool.py` 输出校验结果。\n"
                ),
            ),
        )
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 0, msg=f"Unexpected errors: {result.bad_script_paths} / {result.governance_errors}")
        self.assertEqual(result.bad_script_paths, [])

    # --- Root test discovery ---

    def test_root_unittest_suite_is_discovered_and_executed(self) -> None:
        _write(
            self.repo / "test_sample_root.py",
            (
                "import unittest\n\n"
                "class SampleRootTest(unittest.TestCase):\n"
                "    def test_ok(self):\n"
                "        self.assertEqual(1 + 1, 2)\n\n"
                "if __name__ == '__main__':\n"
                "    unittest.main()\n"
            ),
        )
        result = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(result.exit_code, 0, msg=f"Unexpected failures: {result.test_failures}")
        self.assertEqual(result.passed, 1)
        self.assertEqual(result.failed, 0)


if __name__ == "__main__":
    unittest.main()
