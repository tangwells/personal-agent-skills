#!/usr/bin/env python3
"""Unit tests for check_skills.py governance gates (Python 3.9 stdlib only)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Set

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
        _write(self.skills / "ob-topic-output" / "references" / "mn-output-contract.md", "# Contract\n")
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

    # --- P2-3: description byte limit (<= 280 B) ---

    def test_gate6_description_utf8_byte_limit_single_line_and_quoted(self) -> None:
        # Exact 280 bytes (280 ASCII chars) passes.
        exact_280 = "a" * 280
        _write(
            self.skills / "ob-glossary" / "SKILL.md",
            f"---\nname: ob-glossary\ndescription: {exact_280}\n---\n\n# Body\n",
        )
        ok_res = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(ok_res.governance_errors, [])

        # 281 bytes fails.
        over_281 = "a" * 281
        _write(
            self.skills / "ob-glossary" / "SKILL.md",
            f"---\nname: ob-glossary\ndescription: {over_281}\n---\n\n# Body\n",
        )
        bad_res = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(bad_res.exit_code, 1)
        self.assertTrue(
            any("[Gate 6]" in e and "ob-glossary" in e and "281 B" in e for e in bad_res.governance_errors),
            msg=f"Expected 281 B Gate 6 error, got: {bad_res.governance_errors}",
        )

        # Double-quoted multi-byte Chinese string (> 280 B even though < 100 chars) fails.
        zh_over = "术" * 94  # 94 * 3 = 282 bytes
        _write(
            self.skills / "ob-glossary" / "SKILL.md",
            f'---\nname: ob-glossary\ndescription: "{zh_over}"\n---\n\n# Body\n',
        )
        zh_res = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(zh_res.exit_code, 1)
        self.assertTrue(
            any("[Gate 6]" in e and "282 B" in e for e in zh_res.governance_errors),
            msg=f"Expected 282 B Gate 6 error, got: {zh_res.governance_errors}",
        )

    def test_gate6_description_multiline_yaml_blocks(self) -> None:
        for style, line1, line2 in (
            (">", "a" * 120, "b" * 120),
            (">-", "a" * 120, "b" * 120),
            ("|", "a" * 120, "b" * 120),
            ("|-", "a" * 120, "b" * 120),
        ):
            with self.subTest(style=style, case="under_limit"):
                _write(
                    self.skills / "ob-glossary" / "SKILL.md",
                    f"---\nname: ob-glossary\ndescription: {style}\n  {line1}\n  {line2}\n---\n\n# Body\n",
                )
                res = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
                self.assertEqual(res.governance_errors, [], msg=f"Unexpected errors for {style}: {res.governance_errors}")

        for style in (">", ">-", "|", "|-"):
            with self.subTest(style=style, case="over_limit"):
                _write(
                    self.skills / "ob-glossary" / "SKILL.md",
                    f"---\nname: ob-glossary\ndescription: {style}\n  {'中' * 50}\n  {'文' * 50}\n---\n\n# Body\n",
                )
                res = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
                self.assertEqual(res.exit_code, 1)
                self.assertTrue(
                    any("[Gate 6]" in e and "ob-glossary" in e and "description" in e for e in res.governance_errors),
                    msg=f"Expected multiline {style} error, got: {res.governance_errors}",
                )

    # --- P2-3: Global vs enabled plugin skill name collisions ---

    def test_plugin_collision_ignores_disabled_and_catches_enabled_duplicates(self) -> None:
        fake_gemini = self.repo / "gemini_skills"
        fake_plugins = self.repo / "gemini_plugins"
        fake_config = self.repo / "config.json"
        fake_gemini.mkdir()
        for skill_name in ("ask-knowledge", "mn-bridge", "ob-glossary", "ob-topic-output"):
            (fake_gemini / skill_name).symlink_to(self.skills / skill_name)
        _write(fake_gemini / "shared-skill" / "SKILL.md", "# Global\n")

        # Disabled plugin sharing 'shared-skill' should NOT error.
        _write(fake_plugins / "disabled-p" / "skills" / "shared-skill" / "SKILL.md", "# Disabled\n")
        _write(fake_config, json.dumps({"plugins": {"disabled-p": {"enabled": False}}}))
        ok_res = check_skills.run_checks(
            repo_root=self.repo,
            skills_root=self.skills,
            ci=False,
            skip_cc_sync=True,
            gemini_skills_dir=fake_gemini,
            gemini_plugins_dir=fake_plugins,
            gemini_config_path=fake_config,
        )
        self.assertEqual(ok_res.governance_errors, [], msg=f"Disabled plugin falsely flagged: {ok_res.governance_errors}")

        # Enabled plugin conflicting with global dir MUST error.
        _write(fake_plugins / "enabled-a" / "skills" / "shared-skill" / "SKILL.md", "# Enabled A\n")
        _write(
            fake_config,
            json.dumps(
                {
                    "plugins": {
                        "disabled-p": {"enabled": False},
                        "enabled-a": {"enabled": True},
                    }
                }
            ),
        )
        conflict_global = check_skills.run_checks(
            repo_root=self.repo,
            skills_root=self.skills,
            ci=False,
            skip_cc_sync=True,
            gemini_skills_dir=fake_gemini,
            gemini_plugins_dir=fake_plugins,
            gemini_config_path=fake_config,
        )
        self.assertEqual(conflict_global.exit_code, 1)
        self.assertTrue(
            any("shared-skill" in e and "enabled-a" in e and "global" in e for e in conflict_global.governance_errors),
            msg=f"Expected global-plugin conflict error, got: {conflict_global.governance_errors}",
        )

        # Two enabled plugins sharing a skill name (one omitted from config => enabled by default) MUST error.
        _write(fake_plugins / "enabled-a" / "skills" / "dup-only" / "SKILL.md", "# A\n")
        _write(fake_plugins / "enabled-b" / "skills" / "dup-only" / "SKILL.md", "# B\n")
        conflict_plugins = check_skills.run_checks(
            repo_root=self.repo,
            skills_root=self.skills,
            ci=False,
            skip_cc_sync=True,
            gemini_skills_dir=fake_gemini,
            gemini_plugins_dir=fake_plugins,
            gemini_config_path=fake_config,
        )
        self.assertEqual(conflict_plugins.exit_code, 1)
        self.assertTrue(
            any("dup-only" in e and "enabled-a" in e and "enabled-b" in e for e in conflict_plugins.governance_errors),
            msg=f"Expected plugin-plugin conflict error, got: {conflict_plugins.governance_errors}",
        )

        # CI mode skips plugin collision checks.
        ci_res = check_skills.run_checks(
            repo_root=self.repo,
            skills_root=self.skills,
            ci=True,
            gemini_skills_dir=fake_gemini,
            gemini_plugins_dir=fake_plugins,
            gemini_config_path=fake_config,
        )
        self.assertEqual(ci_res.governance_errors, [])

    # --- P2-3: Relative Markdown dead-link check ---

    def test_gate5_relative_markdown_links_pass_and_skip_examples(self) -> None:
        _write(
            self.skills / "ob-glossary" / "SKILL.md",
            _make_skill_md(
                "ob-glossary",
                disable_model_invocation=None,
                body=(
                    "# Glossary\n\n"
                    "Valid file: [spec](references/glossary-spec.md#top).\n"
                    "Valid dir: [refs](references/).\n"
                    "External: [web](https://example.com) [http](http://example.com) "
                    "[mail](mailto:a@example.com) [anchor](#glossary).\n"
                    "Placeholder: [tmpl](references/<name>.md) and [glob](references/*.md).\n"
                    "Inline code example: `[fake](references/nope.md)`.\n"
                    "```md\n"
                    "[fenced](references/also-nope.md)\n"
                    "```\n"
                ),
            ),
        )
        res = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(res.governance_errors, [], msg=f"Unexpected false positives: {res.governance_errors}")

    def test_gate5_relative_markdown_dead_links_fail_in_skill_and_root_docs(self) -> None:
        _write(
            self.skills / "ob-glossary" / "SKILL.md",
            _make_skill_md(
                "ob-glossary",
                disable_model_invocation=None,
                body="# Glossary\n\nSee [missing](references/does-not-exist.md).\n",
            ),
        )
        readme_path = self.repo / "README.md"
        _write(readme_path, readme_path.read_text(encoding="utf-8") + "\nSee [doc](docs/missing.md).\n")
        _write(self.repo / "AUTHORING.md", "# Authoring\n\nSee [tpl](templates/missing.md).\n")

        res = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(res.exit_code, 1)
        self.assertTrue(
            any("ob-glossary/SKILL.md" in e and "references/does-not-exist.md" in e for e in res.governance_errors),
            msg=f"Missing skill dead-link error: {res.governance_errors}",
        )
        self.assertTrue(
            any("README.md" in e and "docs/missing.md" in e for e in res.governance_errors),
            msg=f"Missing README dead-link error: {res.governance_errors}",
        )
        self.assertTrue(
            any("AUTHORING.md" in e and "templates/missing.md" in e for e in res.governance_errors),
            msg=f"Missing AUTHORING dead-link error: {res.governance_errors}",
        )

    # --- P2-3: Forbidden .venv / __pycache__ / bytecode & no self-pollution ---

    def test_gate6_forbidden_venv_pycache_and_bytecode_detected(self) -> None:
        _write(self.skills / "ob-glossary" / ".venv" / "bin" / "python", "")
        _write(self.skills / "ob-topic-output" / ".venv-311" / "pyvenv.cfg", "")
        _write(self.skills / "mn-bridge" / "scripts" / "__pycache__" / "mod.cpython-311.pyc", "")
        _write(self.skills / "ask-knowledge" / "scripts" / "stray.pyo", "")

        res = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(res.exit_code, 1)
        self.assertTrue(
            any(".venv" in e and "ob-glossary" in e for e in res.governance_errors),
            msg=f"Expected .venv error: {res.governance_errors}",
        )
        self.assertTrue(
            any(".venv-311" in e and "ob-topic-output" in e for e in res.governance_errors),
            msg=f"Expected .venv-311 error: {res.governance_errors}",
        )
        self.assertTrue(
            any("__pycache__" in e and "mn-bridge" in e for e in res.governance_errors),
            msg=f"Expected __pycache__ error: {res.governance_errors}",
        )
        self.assertTrue(
            any("stray.pyo" in e and "ask-knowledge" in e for e in res.governance_errors),
            msg=f"Expected stray.pyo error: {res.governance_errors}",
        )

    def test_py_compile_and_run_tests_do_not_create_pycache(self) -> None:
        scripts_dir = self.skills / "ob-glossary" / "scripts"
        _write(scripts_dir / "helper_mod.py", "def add(a, b):\n    return a + b\n")
        _write(
            scripts_dir / "test_helper_mod.py",
            (
                "import unittest\n"
                "import helper_mod\n\n"
                "class HelperTest(unittest.TestCase):\n"
                "    def test_add(self):\n"
                "        self.assertEqual(helper_mod.add(1, 2), 3)\n\n"
                "if __name__ == '__main__':\n"
                "    unittest.main()\n"
            ),
        )
        res = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(res.exit_code, 0, msg=f"Unexpected errors: {res.governance_errors} / {res.test_failures}")
        self.assertEqual(res.passed, 1)
        self.assertFalse((scripts_dir / "__pycache__").exists())
        self.assertEqual(list(self.skills.rglob("*.pyc")), [])
        self.assertEqual(list(self.skills.rglob("*.pyo")), [])

    # --- R2: STD-001 run_tests timeout & OSError convergence ---

    def test_run_tests_timeout_is_caught_and_continues(self) -> None:
        _write(
            self.repo / "test_slow.py",
            "import time\ntime.sleep(5)\n",
        )
        _write(
            self.repo / "test_zzz_ok.py",
            (
                "import unittest\n"
                "class OkTest(unittest.TestCase):\n"
                "    def test_ok(self):\n"
                "        self.assertTrue(True)\n"
                "if __name__ == '__main__':\n"
                "    unittest.main()\n"
            ),
        )
        self.assertTrue(hasattr(check_skills, "TEST_TIMEOUT_SECONDS"))
        self.assertGreater(check_skills.TEST_TIMEOUT_SECONDS, 0)
        passed, failed, failures = check_skills.run_tests(
            repo_root=self.repo,
            skills_root=self.skills,
            verbose=False,
            timeout=1,
        )
        self.assertEqual(passed, 1)
        self.assertEqual(failed, 1)
        self.assertTrue(
            any("test_slow.py" in msg and "timed out" in msg.lower() for msg in failures),
            msg=f"Expected timeout failure message, got: {failures}",
        )

    # --- R2: STD-002 check_py_compile semantic errors ---

    def test_check_py_compile_catches_semantic_errors_without_pyc(self) -> None:
        scripts_dir = self.skills / "ob-glossary" / "scripts"
        cases = {
            "bad_return.py": "return 1\n",
            "bad_break.py": "break\n",
            "bad_dup_arg.py": "def f(a, a):\n    pass\n",
        }
        for name, source in cases.items():
            _write(scripts_dir / name, source)

        errors = check_skills.check_py_compile(repo_root=self.repo, skills_root=self.skills)
        for name in cases:
            self.assertTrue(
                any(name in err for err in errors),
                msg=f"Expected compile error for {name}, got: {errors}",
            )
        self.assertFalse((scripts_dir / "__pycache__").exists())
        self.assertEqual(list(self.skills.rglob("*.pyc")), [])

    # --- R2: STD-003 Gate 5C rejects absolute paths & .. traversal ---

    def test_gate5_rejects_absolute_and_escaping_relative_links(self) -> None:
        _write(
            self.skills / "ob-glossary" / "SKILL.md",
            _make_skill_md(
                "ob-glossary",
                disable_model_invocation=None,
                body=(
                    "# Glossary\n\n"
                    "Abs: [hosts](/etc/hosts).\n"
                    "Escape: [esc](../../../../etc/hosts).\n"
                ),
            ),
        )
        res = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(res.exit_code, 1)
        self.assertTrue(
            any("[Gate 5]" in e and "/etc/hosts" in e and "../../../../" not in e for e in res.governance_errors),
            msg=f"Expected absolute path Gate 5 error, got: {res.governance_errors}",
        )
        self.assertTrue(
            any("[Gate 5]" in e and "../../../../etc/hosts" in e for e in res.governance_errors),
            msg=f"Expected path escape Gate 5 error, got: {res.governance_errors}",
        )

    # --- R2: SPEC-01 Gate 6 scans repo root, scripts/, tests/ ---

    def test_gate6_scans_repo_root_for_venv_and_pycache(self) -> None:
        _write(self.repo / ".venv" / "bin" / "python", "")
        _write(self.repo / "__pycache__" / "mod.cpython-311.pyc", "")
        _write(self.repo / "scripts" / "__pycache__" / "helper.cpython-311.pyc", "")

        res = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(res.exit_code, 1)
        self.assertTrue(
            any("[Gate 6]" in e and ".venv" in e for e in res.governance_errors),
            msg=f"Expected repo_root .venv error, got: {res.governance_errors}",
        )
        self.assertTrue(
            any("[Gate 6]" in e and "__pycache__" in e for e in res.governance_errors),
            msg=f"Expected repo_root __pycache__ error, got: {res.governance_errors}",
        )

    # --- R2: SPEC-02 Gate 5C titles, angle brackets, subdocs, governance, unquote, // ---

    def test_gate5_extended_markdown_links_and_scope(self) -> None:
        _write(self.skills / "ob-glossary" / "references" / "file with space.md", "# Space\n")
        _write(
            self.skills / "ob-glossary" / "SKILL.md",
            _make_skill_md(
                "ob-glossary",
                disable_model_invocation=None,
                body=(
                    "# Glossary\n\n"
                    "Protocol rel: [cdn](//example.com/lib.js).\n"
                    "URL encoded: [space](references/file%20with%20space.md).\n"
                    'Angle ok: [space2](<references/file with space.md> "ok title").\n'
                    'Dead title: [dead](references/no-such.md "title").\n'
                    "Dead angle: [dead2](<references/no such file.md>).\n"
                    "Double backtick: ``[skip](references/ignored.md)``.\n"
                    "```md\n"
                    "[skip fence](references/ignored-fence.md)\n"
                    "~~~\n"
                    "still in backtick fence [skip2](references/ignored-fence2.md)\n"
                    "```\n"
                ),
            ),
        )
        _write(
            self.skills / "ob-glossary" / "references" / "glossary-spec.md",
            "# Spec\n\nDead subdoc link: [sub](missing-sub.md).\n",
        )
        _write(
            self.repo / "AGENTS.md",
            "# Agents\n\nDead AGENTS link: [a](missing-agents.md).\n",
        )
        _write(
            self.repo / "governance" / "RULES.md",
            "# Rules\n\nDead governance link: [g](missing-gov.md).\n",
        )

        res = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertEqual(res.exit_code, 1)
        errs = res.governance_errors
        # Should catch dead titled, dead angle, subdoc, AGENTS.md, governance/*.md
        self.assertTrue(any("no-such.md" in e for e in errs), msg=f"Missing titled dead link: {errs}")
        self.assertTrue(any("no such file.md" in e for e in errs), msg=f"Missing angle dead link: {errs}")
        self.assertTrue(any("glossary-spec.md" in e and "missing-sub.md" in e for e in errs), msg=f"Missing subdoc dead link: {errs}")
        self.assertTrue(any("AGENTS.md" in e and "missing-agents.md" in e for e in errs), msg=f"Missing AGENTS.md dead link: {errs}")
        self.assertTrue(any("governance/RULES.md" in e and "missing-gov.md" in e for e in errs), msg=f"Missing governance dead link: {errs}")
        # Should NOT false-positive on //, %20, valid angle, double backtick, or mismatched fence
        self.assertFalse(any("//example.com" in e for e in errs), msg=f"False positive on protocol-relative URL: {errs}")
        self.assertFalse(any("file%20with%20space.md" in e for e in errs), msg=f"False positive on URL-encoded link: {errs}")
        self.assertFalse(any("file with space.md" in e for e in errs), msg=f"False positive on valid angle link: {errs}")
        self.assertFalse(any("ignored.md" in e for e in errs), msg=f"False positive on double backtick inline code: {errs}")
        self.assertFalse(any("ignored-fence2.md" in e for e in errs), msg=f"False positive on mismatched fence: {errs}")

    # --- R2: SPEC-03 YAML description parser edge cases ---

    def test_parse_frontmatter_description_edge_cases(self) -> None:
        skill_md = self.skills / "ob-glossary" / "SKILL.md"
        cases = [
            # Indentation indicator with chomping in both orders
            ("description: >2-\n  " + "a" * 100 + "\n  " + "b" * 100, "a" * 100 + " " + "b" * 100),
            ("description: |2-\n  line1\n  line2", "line1\nline2"),
            ("description: >+2\n  hello\n  world\n", "hello world\n\n"),
            ("description: |-2\n  alpha\n  beta", "alpha\nbeta"),
            # Empty first line followed by indented block
            ("description:\n  first line\n  second line", "first line second line"),
            # Multiline plain scalar continuation
            ("description: first part\n  second part\n  third part", "first part second part third part"),
            # Single-pass double-quote unescaping ("a\\nb" -> literal backslash + n)
            ('description: "a\\\\nb"', "a\\nb"),
            # Trailing comment after quoted string not counted
            ('description: "short value" # ' + "x" * 300, "short value"),
        ]
        for yaml_field, expected in cases:
            with self.subTest(yaml_field=yaml_field[:40]):
                _write(skill_md, f"---\nname: ob-glossary\n{yaml_field}\n---\n\n# Body\n")
                got = check_skills._parse_frontmatter_description(skill_md)
                self.assertEqual(got, expected)

        # Verify Gate 6 rejects >2- over 280 B and empty-first-line indented over 280 B
        _write(skill_md, f"---\nname: ob-glossary\ndescription: >2-\n  {'a' * 150}\n  {'b' * 150}\n---\n\n# Body\n")
        res1 = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertTrue(any("[Gate 6]" in e and "description" in e for e in res1.governance_errors), msg=res1.governance_errors)

        _write(skill_md, f"---\nname: ob-glossary\ndescription:\n  {'中' * 100}\n---\n\n# Body\n")
        res2 = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertTrue(any("[Gate 6]" in e and "description" in e for e in res2.governance_errors), msg=res2.governance_errors)

        # Trailing comment after quotes must NOT trigger byte-limit failure
        _write(skill_md, f'---\nname: ob-glossary\ndescription: "short" # {"z" * 300}\n---\n\n# Body\n')
        res3 = check_skills.run_checks(repo_root=self.repo, skills_root=self.skills, ci=True)
        self.assertFalse(any("description" in e for e in res3.governance_errors), msg=res3.governance_errors)


def _parse_pipe_enum(raw: str) -> Set[str]:
    return {part.strip() for part in raw.split("|") if part.strip()}


class TestPreCommitHook(unittest.TestCase):
    REPO_ROOT = Path(__file__).resolve().parent
    HOOK_SRC = REPO_ROOT / ".githooks" / "pre-commit"

    def _git(self, cwd: Path, *args: str, env: Dict[str, str]) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )

    def _base_env(self) -> Dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(
            {
                "GIT_AUTHOR_NAME": "Test User",
                "GIT_AUTHOR_EMAIL": "test@example.com",
                "GIT_COMMITTER_NAME": "Test User",
                "GIT_COMMITTER_EMAIL": "test@example.com",
            }
        )
        return env

    def _prepare_repo(self, tmp: Path, branch_state: str, check_exit_code: int) -> Path:
        repo = tmp / f"{branch_state}_{check_exit_code}"
        repo.mkdir(parents=True, exist_ok=True)
        env = self._base_env()
        self._git(repo, "init", "-b", "main", env=env)

        hook_dst = repo / ".githooks" / "pre-commit"
        hook_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.HOOK_SRC, hook_dst)
        hook_dst.chmod(0o755)

        stub = repo / "check_skills.py"
        stub.write_text(
            "import json, pathlib, sys\n"
            "pathlib.Path('recorded_args.json').write_text(json.dumps(sys.argv[1:]), encoding='utf-8')\n"
            f"sys.exit({check_exit_code})\n",
            encoding="utf-8",
        )

        if branch_state == "unborn_main":
            return repo
        if branch_state == "unborn_feature":
            self._git(repo, "checkout", "--orphan", "feat/unborn", env=env)
            return repo

        (repo / "README.md").write_text("seed\n", encoding="utf-8")
        self._git(repo, "add", "--", "README.md", env=env)
        self._git(repo, "commit", "--no-verify", "-m", "seed", env=env)

        if branch_state == "main":
            return repo
        if branch_state == "feature":
            self._git(repo, "checkout", "-b", "feat/topic", env=env)
            return repo
        if branch_state == "detached":
            self._git(repo, "checkout", "--detach", "HEAD", env=env)
            return repo
        raise AssertionError(f"Unknown branch_state: {branch_state}")

    def test_branch_aware_invocation_and_exit_code_matrix(self) -> None:
        cases = [
            ("main", []),
            ("unborn_main", []),
            ("feature", ["--ci"]),
            ("unborn_feature", ["--ci"]),
            ("detached", ["--ci"]),
        ]
        exit_codes = (0, 2)
        self.assertGreater(len(cases), 0)
        self.assertGreater(len(exit_codes), 0)
        executed = 0
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            for branch_state, expected_args in cases:
                for exit_code in exit_codes:
                    with self.subTest(branch_state=branch_state, exit_code=exit_code):
                        repo = self._prepare_repo(tmp, branch_state, exit_code)
                        proc = subprocess.run(
                            ["sh", str(repo / ".githooks" / "pre-commit")],
                            cwd=str(repo),
                            env=self._base_env(),
                            capture_output=True,
                            text=True,
                            timeout=15,
                        )
                        self.assertEqual(
                            proc.returncode,
                            exit_code,
                            msg=f"stderr={proc.stderr!r} stdout={proc.stdout!r}",
                        )
                        recorded = json.loads((repo / "recorded_args.json").read_text(encoding="utf-8"))
                        self.assertEqual(recorded, expected_args)
                        executed += 1
        self.assertEqual(executed, len(cases) * len(exit_codes))


class TestObSparkZettelkastenContract(unittest.TestCase):
    REPO_ROOT = Path(__file__).resolve().parent

    def test_registry_and_invocation_contract(self) -> None:
        graph = json.loads((self.REPO_ROOT / "skill-graph.json").read_text(encoding="utf-8"))
        nodes = {item["id"]: item for item in graph["skills"]}
        self.assertIn("ob-spark-zettelkasten", nodes)
        node = nodes["ob-spark-zettelkasten"]
        self.assertEqual(node["source"], "repo")
        self.assertEqual(node["invocation"], "user")
        self.assertEqual(node["writes"], [])
        self.assertEqual(node["owns_specs"], [])
        self.assertIn("Neon", node["model_tier"]["primary"])
        self.assertEqual(node["model_tier"]["thinking"], "medium")
        handoff_targets = {h["to"] for h in node["handoffs"]}
        self.assertTrue({"ob-capture-spark", "ob-theme-review"}.issubset(handoff_targets))

        skill_md = self.REPO_ROOT / "skills" / "ob-spark-zettelkasten" / "SKILL.md"
        openai_yaml = self.REPO_ROOT / "skills" / "ob-spark-zettelkasten" / "agents" / "openai.yaml"
        self.assertTrue(skill_md.is_file())
        self.assertTrue(openai_yaml.is_file())
        self.assertLessEqual(len(skill_md.read_text(encoding="utf-8").splitlines()), 150)
        dmi, err = check_skills._parse_frontmatter_disable_model_invocation(skill_md)
        self.assertIsNone(err)
        self.assertIs(dmi, True)
        allow_implicit, oa_err = check_skills._parse_openai_allow_implicit(openai_yaml)
        self.assertIsNone(oa_err)
        self.assertIs(allow_implicit, False)

    def test_openai_yaml_uses_chinese_display_name(self) -> None:
        yaml_text = (
            self.REPO_ROOT / "skills" / "ob-spark-zettelkasten" / "agents" / "openai.yaml"
        ).read_text(encoding="utf-8")
        display_line = next(
            (line.strip() for line in yaml_text.splitlines() if line.strip().startswith("display_name:")),
            "",
        )
        self.assertTrue(display_line, msg="Missing display_name in openai.yaml")
        self.assertTrue(
            any("\u4e00" <= ch <= "\u9fff" for ch in display_line),
            msg=f"Expected Chinese display_name, got: {display_line}",
        )

    def test_output_contract_and_readonly_guardrails(self) -> None:
        text = (self.REPO_ROOT / "skills" / "ob-spark-zettelkasten" / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("/Users/", text)
        self.assertIn("只读", text)
        self.assertIn("rootNodeKey", text)
        self.assertNotIn("targetRootKey", text)
        self.assertIn("sourceNodeKey", text)
        marker = "```sparktree-organize-v1\n"
        self.assertEqual(text.count(marker), 1)
        block = text.split(marker, 1)[1].split("\n```", 1)[0]
        payload = json.loads(block)

        expected_keys = {
            "schemaVersion",
            "summary",
            "recommendedTrees",
            "recommendedLinks",
            "duplicateCandidates",
        }
        self.assertEqual(set(payload.keys()), expected_keys)
        self.assertEqual(payload["schemaVersion"], "sparktree-organize-v1")

        expected_conf = {"high", "medium", "low"}
        tree_item = payload["recommendedTrees"][0]
        self.assertEqual(set(tree_item.keys()), {"tag", "confidence", "reason"})
        self.assertEqual(_parse_pipe_enum(tree_item["confidence"]), expected_conf)

        link_item = payload["recommendedLinks"][0]
        self.assertEqual(
            set(link_item.keys()),
            {"targetNodeKey", "relation", "direction", "confidence", "reason"},
        )
        self.assertEqual(
            _parse_pipe_enum(link_item["relation"]),
            {"evolve", "cause", "support", "conflict", "relate"},
        )
        self.assertEqual(
            _parse_pipe_enum(link_item["direction"]),
            {"existing_to_target", "target_to_existing"},
        )
        self.assertEqual(_parse_pipe_enum(link_item["confidence"]), expected_conf)

        dup_item = payload["duplicateCandidates"][0]
        self.assertNotIn("nodeKey", dup_item)
        self.assertEqual(set(dup_item.keys()), {"targetNodeKey", "confidence", "reason"})
        self.assertEqual(_parse_pipe_enum(dup_item["confidence"]), expected_conf)

    def test_reply_file_path_protocol_contract(self) -> None:
        text = (self.REPO_ROOT / "skills" / "ob-spark-zettelkasten" / "SKILL.md").read_text(encoding="utf-8")
        # 全文负向断言：旧矛盾表述、绝对用户路径与开放式白名单必须彻底清除
        self.assertNotIn("/Users/", text)
        self.assertNotIn("未执行任何文件写入", text)
        self.assertNotIn("**全程绝对只读**", text)
        self.assertNotIn("测试指定临时回传目录", text)
        self.assertNotIn("如 `~/.local/state/orca-sparktree/replies/`", text)

        sections = check_skills._split_h2_sections(text)
        boundary_heading = "定位与边界"
        workflow_heading = "主流程"
        protocol_heading = "私有回传文件（`replyFilePath`）协议"
        guardrail_heading = "专属护栏"
        for heading in (boundary_heading, workflow_heading, protocol_heading, guardrail_heading):
            self.assertIn(heading, sections)

        vault_dirs = ("06_日志/", "03_Area/", "04_Project/", "05_Study/", "07_Resource/", "08_假设/")

        # 定位与边界
        boundary_sec = sections[boundary_heading]
        self.assertIn("Obsidian Vault 全程绝对只读", boundary_sec)
        self.assertEqual([d for d in vault_dirs if d not in boundary_sec], [])
        self.assertIn("replyFilePath", boundary_sec)
        self.assertIn("封闭白名单", boundary_sec)
        self.assertIn("绝不在 Vault 内", boundary_sec)
        self.assertIn(protocol_heading, boundary_sec)

        # 主流程：步骤 1 列出可选字段 replyFilePath，步骤 4 指向回传协议
        workflow_sec = sections[workflow_heading]
        self.assertRegex(workflow_sec, r"可选.*`replyFilePath`")
        self.assertIn(protocol_heading, workflow_sec)
        self.assertIn("未修改任何 Obsidian Vault 文件", workflow_sec)

        # 私有回传文件协议：封闭白名单、纵深校验、拒绝象限、向后兼容象限
        protocol_sec = sections[protocol_heading]
        self.assertIn("~/.local/state/orca-sparktree/replies/<dispatchId>.md", protocol_sec)
        self.assertIn("$TMPDIR/orca-sparktree-replies-*/<dispatchId>.md", protocol_sec)
        self.assertIn("/tmp/orca-sparktree-replies-*/<dispatchId>.md", protocol_sec)
        self.assertRegex(protocol_sec, r"规范化.*绝对路径")
        self.assertRegex(protocol_sec, r"\.md.*常规文件")
        self.assertIn("符号链接逃逸", protocol_sec)
        self.assertRegex(protocol_sec, r"不含\s*`\.\.`\s*路径穿越")
        self.assertIn("Obsidian Vault", protocol_sec)
        self.assertIn("拒绝写入", protocol_sec)
        self.assertIn("报错说明", protocol_sec)
        self.assertIn("UTF-8", protocol_sec)
        self.assertIn("一次性完整写入", protocol_sec)
        self.assertIn("3–8 行", protocol_sec)
        self.assertIn("SOUL.md", protocol_sec)
        self.assertRegex(protocol_sec, r"未提供\s*`replyFilePath`")
        self.assertIn("向后兼容", protocol_sec)
        self.assertIn("不写任何文件", protocol_sec)
        self.assertIn("sparktree-organize-v1", protocol_sec)

        # 专属护栏
        guardrail_sec = sections[guardrail_heading]
        self.assertIn("Obsidian Vault 全程绝对只读", guardrail_sec)
        self.assertEqual([d for d in vault_dirs if d not in guardrail_sec], [])
        self.assertIn("replyFilePath", guardrail_sec)
        self.assertIn("封闭白名单", guardrail_sec)

    def test_router_and_readme_section_registration_and_governance(self) -> None:
        ask_text = (self.REPO_ROOT / "skills" / "ask-knowledge" / "SKILL.md").read_text(encoding="utf-8")
        ask_sections = check_skills._split_h2_sections(ask_text)
        self.assertIn("主地图", ask_sections)
        self.assertTrue(check_skills._contains_skill_token(ask_sections["主地图"], "ob-spark-zettelkasten"))

        self.assertIn("按处境选路", ask_sections)
        routing_col = check_skills._extract_table_column(ask_sections["按处境选路"], 1, strip_parens=True)
        self.assertTrue(check_skills._contains_skill_token(routing_col, "ob-spark-zettelkasten"))

        self.assertIn("模型推荐与治理分层", ask_sections)
        model_col = check_skills._extract_table_column(ask_sections["模型推荐与治理分层"], 0, strip_parens=False)
        self.assertTrue(check_skills._contains_skill_token(model_col, "ob-spark-zettelkasten"))

        readme_text = (self.REPO_ROOT / "README.md").read_text(encoding="utf-8")
        readme_sections = check_skills._split_h2_sections(readme_text)
        self.assertIn("Included skills", readme_sections)
        self.assertTrue(
            check_skills._contains_skill_token(readme_sections["Included skills"], "ob-spark-zettelkasten")
        )
        self.assertIn("Development & Self-Check", readme_sections)
        dev_sec = readme_sections["Development & Self-Check"]
        self.assertIn(".githooks/pre-commit", dev_sec)
        self.assertIn("main", dev_sec)
        self.assertIn("--ci", dev_sec)

        gov_errors, _ = check_skills.check_governance(
            repo_root=self.REPO_ROOT,
            skills_root=self.REPO_ROOT / "skills",
            ci=True,
        )
        self.assertEqual(gov_errors, [], msg=f"Unexpected governance errors: {gov_errors}")

    def test_in_router_false_skips_external_router_coverage_and_allows_ob_topic_split(self) -> None:
        self.assertIn("ob-topic-split", check_skills.NON_SKILL_IDENTIFIERS)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills_dir = root / "skills"
            router_dir = skills_dir / "ask-knowledge"
            router_dir.mkdir(parents=True)
            (root / "README.md").write_text(
                "## Included skills\n- `ask-knowledge`\n",
                encoding="utf-8",
            )
            (router_dir / "SKILL.md").write_text(
                "---\nname: ask-knowledge\ndisable-model-invocation: true\n---\n\n"
                "## 按处境选路\n| 处境 | 下一站 |\n| --- | --- |\n| 路由 | `ob-helper` |\n\n"
                "## 模型推荐与治理分层\n| Skill | 主对话 |\n| --- | --- |\n| `ob-helper` | Neon |\n",
                encoding="utf-8",
            )
            (router_dir / "agents").mkdir(parents=True)
            (router_dir / "agents" / "openai.yaml").write_text(
                "policy:\n  allow_implicit_invocation: false\n",
                encoding="utf-8",
            )
            (root / "skill-graph.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "skills": [
                            {
                                "id": "ask-knowledge",
                                "source": "repo",
                                "layer": "router",
                                "invocation": "user",
                                "writes": [],
                                "owns_specs": [],
                                "handoffs": [],
                            },
                            {
                                "id": "ob-helper",
                                "source": "external",
                                "layer": "external-drill",
                                "invocation": "model",
                                "writes": [],
                                "owns_specs": [],
                                "handoffs": [],
                            },
                            {
                                "id": "mn-private-helper",
                                "source": "external",
                                "in_router": False,
                                "layer": "mn-infra",
                                "invocation": "model",
                                "writes": [],
                                "owns_specs": [],
                                "handoffs": [],
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            errors, _ = check_skills.check_governance(repo_root=root, skills_root=skills_dir, ci=True)
            self.assertEqual(errors, [], msg=f"Unexpected governance errors: {errors}")

    def test_gate4_allows_mn_self_card_and_blocks_unknown_mn_ref(self) -> None:
        self.assertIn("mn-self-card", check_skills.NON_SKILL_IDENTIFIERS)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills_dir = root / "skills"
            router_dir = skills_dir / "ask-knowledge"
            router_dir.mkdir(parents=True)
            (root / "README.md").write_text(
                "## Included skills\n- `ask-knowledge`\n",
                encoding="utf-8",
            )
            (router_dir / "agents").mkdir(parents=True)
            (router_dir / "agents" / "openai.yaml").write_text(
                "policy:\n  allow_implicit_invocation: false\n",
                encoding="utf-8",
            )
            (root / "skill-graph.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "skills": [
                            {
                                "id": "ask-knowledge",
                                "source": "repo",
                                "layer": "router",
                                "invocation": "user",
                                "writes": [],
                                "owns_specs": [],
                                "handoffs": [],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            skill_md = router_dir / "SKILL.md"
            skill_md.write_text(
                "---\nname: ask-knowledge\ndisable-model-invocation: true\n---\n\n"
                '## 按处境选路\n- 受控子模式 `sourceSkill: "mn-self-card"`\n\n'
                "## 模型推荐与治理分层\n| Skill | 主对话 |\n| --- | --- |\n",
                encoding="utf-8",
            )
            errors, _ = check_skills.check_governance(repo_root=root, skills_root=skills_dir, ci=True)
            self.assertEqual(errors, [], msg=f"Unexpected governance errors: {errors}")

            skill_md.write_text(
                "---\nname: ask-knowledge\ndisable-model-invocation: true\n---\n\n"
                "## 按处境选路\n- 未登记标识 `mn-unknown-fake`\n\n"
                "## 模型推荐与治理分层\n| Skill | 主对话 |\n| --- | --- |\n",
                encoding="utf-8",
            )
            errors_bad, _ = check_skills.check_governance(repo_root=root, skills_root=skills_dir, ci=True)
            self.assertTrue(
                any(
                    "[Gate 4] Unknown skill reference 'mn-unknown-fake'" in err
                    for err in errors_bad
                ),
                msg=f"Expected Gate 4 error for 'mn-unknown-fake', got: {errors_bad}",
            )

    def test_run_tests_includes_test_sync_to_cc_switch(self) -> None:
        self.assertTrue((self.REPO_ROOT / "test_sync_to_cc_switch.py").is_file())
        passed, failed, failures = check_skills.run_tests(
            filter_kw="sync_to_cc_switch",
            repo_root=self.REPO_ROOT,
            skills_root=self.REPO_ROOT / "skills",
            verbose=False,
        )
        self.assertEqual(failed, 0, msg="\n".join(failures))
        self.assertEqual(passed, 1)


if __name__ == "__main__":
    unittest.main()
