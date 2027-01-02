#!/usr/bin/env python3
"""Unified self-check for personal agent skills: unit tests, symlinks, sync drift, and governance gates."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import unquote


BASE_DIR = Path(__file__).resolve().parent
SKILLS_ROOT = (BASE_DIR / "skills") if (BASE_DIR / "skills").is_dir() else BASE_DIR
GEMINI_SKILLS_DIR = Path.home() / ".gemini" / "config" / "skills"
GEMINI_PLUGINS_DIR = Path.home() / ".gemini" / "config" / "plugins"
GEMINI_CONFIG_PATH = Path.home() / ".gemini" / "config" / "config.json"
REPO_SKILLS_DIR = Path.home() / "Developer" / "agent-skills" / "skills"
CC_SKILLS_DIR = Path.home() / "Library" / "Mobile Documents" / "com~apple~CloudDocs" / "CC Switch" / "skills"
IGNORE_NAMES = {".DS_Store", "__pycache__"}
IGNORE_SUFFIXES = {".pyc", ".pyo"}
FORBIDDEN_CACHE_DIR_NAMES = frozenset({".venv", "__pycache__"})
FORBIDDEN_CACHE_SUFFIXES = frozenset({".pyc", ".pyo"})

BAD_SCRIPT_PATH_RE = re.compile(
    r"(?:\b(?:python3|bash|sh|ruby)\s+(?:(?:\.\./[A-Za-z0-9_-]+/)?scripts/|[A-Za-z0-9_-]+\.(?:py|sh|rb)\b)"
    r"|`[A-Za-z0-9_-]+\.py\s+(?:--?[A-Za-z0-9_-]+|[a-z][a-z0-9_-]*)\b)"
)
NON_SKILL_IDENTIFIERS = frozenset({
    "mn-deck-jump",
    "mn-outline",
    "mn-todos",
    "mn-anki",
    "ob-topic-split",
    "mn-self-card",  # mn-distill controlled sub-mode sourceSkill identifier, not a standalone skill
})
FILENAME_WITH_EXT_RE = re.compile(
    r"(?<![A-Za-z0-9_-])"
    r"[A-Za-z0-9._-]+(?:\$\([^)]+\)[A-Za-z0-9._-]*)*"
    r"\.(?:md|py|html|htm|json|sh|yaml|yml|txt|js|ts|css|png|jpg|jpeg|svg|pdf|apkg|csv|log|xml|toml)"
    r"(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)
SKILL_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:(?:mn|ob)-[a-z0-9]+(?:-[a-z0-9]+)*|ask-knowledge(?:-[a-z0-9]+)*)(?![A-Za-z0-9_-])"
)
SKILL_POINTER_RE = re.compile(
    r"~/.gemini/config/skills/([A-Za-z0-9][A-Za-z0-9_-]*)/([A-Za-z0-9._/*-]+)"
)
MD_INLINE_CODE_RE = re.compile(r"``(?:(?!``).)*``|`[^`]*`")
MD_LINK_RE = re.compile(
    r"\[[^\]]*\]\(\s*(?:<([^>]+)>|([^\s)]+))(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)"
)
URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
SKILL_MD_MAX_LINES = 180
SKILL_DESCRIPTION_MAX_BYTES = 280
TEST_TIMEOUT_SECONDS = 60
_YAML_DQ_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "\\": "\\",
    '"': '"',
    " ": " ",
}


@dataclass(frozen=True)
class SkillNode:
    id: str
    source: str
    layer: str
    invocation: str
    owns_specs: Any
    handoffs: Any
    in_router: bool = True

    @property
    def is_repo(self) -> bool:
        return self.source == "repo"

    @property
    def is_external(self) -> bool:
        return self.source == "external"

    @property
    def is_router(self) -> bool:
        return self.layer == "router"


@dataclass(frozen=True)
class CheckContext:
    repo_root: Path
    skills_root: Path
    filter_kw: str = ""
    ci: bool = False
    gemini_skills_dir: Path = GEMINI_SKILLS_DIR
    gemini_plugins_dir: Path = GEMINI_PLUGINS_DIR
    gemini_config_path: Path = GEMINI_CONFIG_PATH

    def matches_filter(self, *names: str) -> bool:
        if not self.filter_kw:
            return True
        return any(self.filter_kw in name for name in names)


@dataclass
class CheckResult:
    passed: int = 0
    failed: int = 0
    test_failures: List[str] = field(default_factory=list)
    broken_symlinks: List[str] = field(default_factory=list)
    missing_symlinks: List[str] = field(default_factory=list)
    bad_script_paths: List[str] = field(default_factory=list)
    syntax_errors: List[str] = field(default_factory=list)
    cc_sync_drift: List[str] = field(default_factory=list)
    governance_errors: List[str] = field(default_factory=list)
    governance_warnings: List[str] = field(default_factory=list)
    skip_cc: bool = False

    @property
    def exit_code(self) -> int:
        has_error = (
            self.failed > 0
            or bool(self.broken_symlinks)
            or bool(self.missing_symlinks)
            or bool(self.bad_script_paths)
            or bool(self.syntax_errors)
            or bool(self.cc_sync_drift)
            or bool(self.governance_errors)
        )
        return 1 if has_error else 0


def _is_managed_skill_name(name: str) -> bool:
    return name.startswith("ob-") or name.startswith("mn-") or name == "ask-knowledge"


def _iter_skill_dirs(skills_root: Path, filter_kw: str = "", *, managed_only: bool = True) -> List[Path]:
    if not skills_root.is_dir():
        return []
    dirs: List[Path] = []
    for entry in sorted(skills_root.iterdir()):
        if not entry.is_dir():
            continue
        if entry.name.startswith(".") or entry.name in IGNORE_NAMES:
            continue
        if managed_only and not _is_managed_skill_name(entry.name):
            continue
        if filter_kw and filter_kw not in entry.name:
            continue
        dirs.append(entry)
    return dirs


def check_symlinks(
    filter_kw: str = "",
    *,
    skills_root: Path = SKILLS_ROOT,
    gemini_skills_dir: Path = GEMINI_SKILLS_DIR,
) -> Tuple[List[str], List[str]]:
    broken: List[str] = []
    missing: List[str] = []

    if gemini_skills_dir.exists():
        for entry in sorted(gemini_skills_dir.iterdir()):
            if filter_kw and filter_kw not in entry.name:
                continue
            if entry.is_symlink() and not entry.exists():
                broken.append(str(entry))

    for skill_dir in _iter_skill_dirs(skills_root, filter_kw, managed_only=True):
        link_path = gemini_skills_dir / skill_dir.name
        if not link_path.exists():
            missing.append(skill_dir.name)

    return broken, missing


def check_skill_paths(filter_kw: str = "", *, skills_root: Path = SKILLS_ROOT) -> List[str]:
    bad: List[str] = []
    for skill_dir in _iter_skill_dirs(skills_root, filter_kw, managed_only=True):
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.is_file():
            continue
        for lineno, line in enumerate(skill_md.read_text(encoding="utf-8").splitlines(), 1):
            if BAD_SCRIPT_PATH_RE.search(line):
                bad.append(f"{skill_dir.name}/SKILL.md:{lineno}")
    return bad


def check_py_compile(
    filter_kw: str = "",
    *,
    repo_root: Path = BASE_DIR,
    skills_root: Path = SKILLS_ROOT,
) -> List[str]:
    errors: List[str] = []
    py_files: List[Path] = []
    if not filter_kw:
        self_script = repo_root / "check_skills.py"
        if self_script.is_file():
            py_files.append(self_script)
        elif Path(__file__).resolve().is_file():
            py_files.append(Path(__file__).resolve())
    if repo_root.is_dir():
        for root_test in sorted(repo_root.glob("test_*.py")):
            if not filter_kw or filter_kw in root_test.stem:
                py_files.append(root_test)
    for skill_dir in _iter_skill_dirs(skills_root, filter_kw, managed_only=True):
        scripts_dir = skill_dir / "scripts"
        if scripts_dir.is_dir():
            py_files.extend(sorted(scripts_dir.glob("*.py")))
    for py_file in py_files:
        try:
            compile(py_file.read_bytes(), str(py_file), "exec")
        except (SyntaxError, ValueError, OSError) as exc:
            errors.append(f"{py_file}: {exc}")
    return errors


def _collect_skill_hashes(skill_dir: Path) -> Dict[str, str]:
    hashes: Dict[str, str] = {}
    if not skill_dir.is_dir():
        return hashes
    for p in sorted(skill_dir.rglob("*")):
        if any(part in IGNORE_NAMES for part in p.parts):
            continue
        if p.is_file() and p.suffix not in IGNORE_SUFFIXES:
            rel = str(p.relative_to(skill_dir))
            hashes[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return hashes


def check_cc_switch_sync(
    filter_kw: str = "",
    *,
    repo_skills_dir: Path = REPO_SKILLS_DIR,
    cc_skills_dir: Path = CC_SKILLS_DIR,
) -> List[str]:
    drift: List[str] = []
    if not repo_skills_dir.is_dir():
        return [f"Repo skills dir missing: {repo_skills_dir}"]
    if not cc_skills_dir.is_dir():
        return [f"CC Switch skills dir missing: {cc_skills_dir}"]

    skill_names = [p.name for p in _iter_skill_dirs(repo_skills_dir, filter_kw, managed_only=False)]
    for name in skill_names:
        repo_hashes = _collect_skill_hashes(repo_skills_dir / name)
        cc_hashes = _collect_skill_hashes(cc_skills_dir / name)
        if not (cc_skills_dir / name).is_dir():
            drift.append(f"{name}/ (missing in CC Switch)")
            continue
        all_rels = sorted(set(repo_hashes) | set(cc_hashes))
        for rel in all_rels:
            if rel not in cc_hashes:
                drift.append(f"{name}/{rel} (missing in CC Switch)")
            elif rel not in repo_hashes:
                drift.append(f"{name}/{rel} (extra in CC Switch)")
            elif repo_hashes[rel] != cc_hashes[rel]:
                drift.append(f"{name}/{rel} (modified)")
    return drift


def run_tests(
    filter_kw: str = "",
    *,
    repo_root: Path = BASE_DIR,
    skills_root: Path = SKILLS_ROOT,
    verbose: bool = True,
    timeout: int = TEST_TIMEOUT_SECONDS,
) -> Tuple[int, int, List[str]]:
    test_entries: List[Tuple[str, Path]] = []
    if repo_root.is_dir():
        for tf in sorted(repo_root.glob("test_*.py")):
            if filter_kw and filter_kw not in tf.stem:
                continue
            test_entries.append((tf.name, tf))

    if skills_root.is_dir():
        for tf in sorted(skills_root.glob("*/scripts/test_*.py")):
            skill_name = tf.parts[-3]
            if filter_kw and filter_kw not in skill_name:
                continue
            test_entries.append((f"{skill_name}/{tf.name}", tf))

    passed = 0
    failed = 0
    failures: List[str] = []

    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for label, tf in test_entries:
        try:
            proc = subprocess.run(
                [sys.executable, "-B", str(tf)],
                cwd=str(tf.parent),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            failed += 1
            failures.append(f"{label}: timed out after {timeout}s")
            if verbose:
                print(f"[FAIL] {label} (timeout after {timeout}s)")
            continue
        except OSError as exc:
            failed += 1
            failures.append(f"{label}: failed to execute ({exc})")
            if verbose:
                print(f"[FAIL] {label} (os error)")
            continue
        if proc.returncode == 0:
            passed += 1
            if verbose:
                print(f"[PASS] {label}")
        else:
            failed += 1
            failures.append(f"{label}:\n{proc.stderr.strip() or proc.stdout.strip()}")
            if verbose:
                print(f"[FAIL] {label}")

    return passed, failed, failures


def _load_skill_graph(repo_root: Path) -> Tuple[Optional[List[SkillNode]], List[str]]:
    graph_path = repo_root / "skill-graph.json"
    if not graph_path.is_file():
        return None, [f"[Gate 1] Missing skill-graph.json at {graph_path}"]
    try:
        data = json.loads(graph_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, [f"[Gate 1] Failed to parse skill-graph.json: {exc}"]
    if not isinstance(data, dict) or not isinstance(data.get("skills"), list):
        return None, ["[Gate 1] skill-graph.json must be a JSON object with a 'skills' list"]
    skills: List[SkillNode] = []
    errors: List[str] = []
    seen_ids: Set[str] = set()
    for idx, entry in enumerate(data["skills"]):
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry["id"].strip():
            errors.append(f"[Gate 1] skill-graph.json skills[{idx}] missing valid string 'id'")
            continue
        sid = entry["id"]
        if sid in seen_ids:
            errors.append(f"[Gate 1] Duplicate skill id in skill-graph.json: '{sid}'")
            continue
        seen_ids.add(sid)
        skills.append(
            SkillNode(
                id=sid,
                source=str(entry.get("source") or ""),
                layer=str(entry.get("layer") or ""),
                invocation=str(entry.get("invocation") or ""),
                owns_specs=entry.get("owns_specs", []),
                handoffs=entry.get("handoffs", []),
                in_router=bool(entry.get("in_router", True)),
            )
        )
    return skills, errors


def _check_gate1_registry(skills: List[SkillNode], ctx: CheckContext) -> List[str]:
    errors: List[str] = []
    all_ids = {s.id for s in skills}
    repo_ids = {s.id for s in skills if s.is_repo}
    dir_ids = {d.name for d in _iter_skill_dirs(ctx.skills_root, "", managed_only=False)}

    for sid in sorted(dir_ids - repo_ids):
        if not ctx.matches_filter(sid):
            continue
        errors.append(f"[Gate 1] Skill directory '{sid}' is missing from skill-graph.json (source='repo')")
    for sid in sorted(repo_ids - dir_ids):
        if not ctx.matches_filter(sid):
            continue
        errors.append(f"[Gate 1] skill-graph.json repo skill '{sid}' has no matching directory under skills/")

    for node in skills:
        if not ctx.matches_filter(node.id):
            continue
        if not isinstance(node.handoffs, list):
            errors.append(f"[Gate 1] Skill '{node.id}' has non-list 'handoffs'")
            continue
        for h in node.handoffs:
            target = h.get("to") if isinstance(h, dict) else None
            if not isinstance(target, str) or target not in all_ids:
                errors.append(
                    f"[Gate 1] Skill '{node.id}' handoff target '{target}' does not exist in skill-graph.json"
                )
    return errors


def _parse_yaml_bool(raw: str) -> Optional[bool]:
    cleaned = raw.split("#", 1)[0].strip().strip('"').strip("'").lower()
    if cleaned == "true":
        return True
    if cleaned == "false":
        return False
    return None


def _extract_frontmatter_lines(text: str) -> Tuple[Optional[List[str]], Optional[str]]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, "missing YAML frontmatter"
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            return lines[1:idx], None
    return None, "unclosed YAML frontmatter"


def _parse_frontmatter_disable_model_invocation(skill_md: Path) -> Tuple[Optional[bool], Optional[str]]:
    fm_lines, err = _extract_frontmatter_lines(skill_md.read_text(encoding="utf-8"))
    if fm_lines is None:
        return None, err

    for line in fm_lines:
        if not line or line[0].isspace() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^disable-model-invocation\s*:\s*(.*)$", line)
        if m:
            val = _parse_yaml_bool(m.group(1))
            if val is None:
                return None, f"invalid boolean for disable-model-invocation: {m.group(1)!r}"
            return val, None
    return None, None


def _fold_yaml_lines(lines: List[str]) -> str:
    paragraphs: List[str] = []
    buf: List[str] = []
    for ln in lines:
        if ln == "":
            if buf:
                paragraphs.append(" ".join(buf))
                buf = []
            paragraphs.append("")
        else:
            buf.append(ln.strip())
    if buf:
        paragraphs.append(" ".join(buf))
    return "\n".join(paragraphs)


def _parse_yaml_quoted_scalar(rest: str, quote: str) -> Optional[str]:
    idx = 1
    n = len(rest)
    while idx < n:
        ch = rest[idx]
        if quote == '"' and ch == "\\":
            idx += 2
            continue
        if ch == quote:
            if quote == "'" and idx + 1 < n and rest[idx + 1] == "'":
                idx += 2
                continue
            trailing = rest[idx + 1 :].lstrip()
            if trailing and not trailing.startswith("#"):
                return None
            inner = rest[1:idx]
            if quote == '"':
                return re.sub(r'\\([ntr\\" ])', lambda m: _YAML_DQ_ESCAPES[m.group(1)], inner)
            return inner.replace("''", "'")
        idx += 1
    return None


def _parse_frontmatter_description_from_text(text: str) -> Optional[str]:
    fm_lines, _ = _extract_frontmatter_lines(text)
    if fm_lines is None:
        return None

    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        if not line or line[0].isspace() or line.lstrip().startswith("#"):
            i += 1
            continue
        m = re.match(r"^description\s*:\s*(.*)$", line)
        if not m:
            i += 1
            continue
        rest = m.group(1).strip()
        block_match = re.fullmatch(
            r"([|>])(?:([+-])([1-9])?|([1-9])([+-])?)?(?:\s+#.*)?",
            rest,
        )
        if block_match:
            style = block_match.group(1)
            chomp = block_match.group(2) or block_match.group(5) or ""
            indent_str = block_match.group(3) or block_match.group(4) or ""
            raw_block: List[str] = []
            j = i + 1
            while j < len(fm_lines):
                nxt = fm_lines[j]
                if not nxt.strip() or nxt[0].isspace():
                    raw_block.append(nxt)
                    j += 1
                else:
                    break
            non_empty = [ln for ln in raw_block if ln.strip()]
            if not non_empty:
                return ""
            if indent_str:
                base_indent = int(indent_str)
            else:
                base_indent = min(len(ln) - len(ln.lstrip(" ")) for ln in non_empty)
            stripped_lines = [ln[base_indent:] if len(ln) >= base_indent else "" for ln in raw_block]
            trailing_empty = 0
            while stripped_lines and stripped_lines[-1] == "":
                stripped_lines.pop()
                trailing_empty += 1
            body = "\n".join(stripped_lines) if style == "|" else _fold_yaml_lines(stripped_lines)
            if chomp == "-":
                return body
            if chomp == "+":
                return body + ("\n" * (trailing_empty + 1))
            return body + "\n" if body else ""
        if rest and rest[0] in ('"', "'"):
            quoted = _parse_yaml_quoted_scalar(rest, rest[0])
            if quoted is not None:
                return quoted
        # Empty first line or plain scalar (possibly with indented continuation lines)
        first_line = "" if (not rest or rest.startswith("#")) else re.split(r"\s+#", rest, maxsplit=1)[0].rstrip()
        cont_lines: List[str] = []
        j = i + 1
        while j < len(fm_lines):
            nxt = fm_lines[j]
            if not nxt.strip() or nxt[0].isspace():
                cont_lines.append("" if not nxt.strip() else nxt.strip())
                j += 1
            else:
                break
        while cont_lines and cont_lines[-1] == "":
            cont_lines.pop()
        if not cont_lines:
            return first_line
        all_lines = ([first_line] if first_line else []) + cont_lines
        return _fold_yaml_lines(all_lines)
    return None


def _parse_frontmatter_description(skill_md: Path) -> Optional[str]:
    return _parse_frontmatter_description_from_text(skill_md.read_text(encoding="utf-8"))


def _parse_openai_allow_implicit(openai_yaml: Path) -> Tuple[Optional[bool], Optional[str]]:
    in_policy = False
    policy_indent = -1
    for raw_line in openai_yaml.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        if indent == 0:
            if re.match(r"^policy\s*:\s*(?:#.*)?$", stripped):
                in_policy = True
                policy_indent = indent
            else:
                in_policy = False
            continue
        if in_policy and indent > policy_indent:
            m = re.match(r"^allow_implicit_invocation\s*:\s*(.*)$", stripped)
            if m:
                val = _parse_yaml_bool(m.group(1))
                if val is None:
                    return None, f"invalid boolean for policy.allow_implicit_invocation: {m.group(1)!r}"
                return val, None
    return None, "missing policy.allow_implicit_invocation"


def _check_gate2_invocation(skills: List[SkillNode], ctx: CheckContext) -> List[str]:
    errors: List[str] = []
    for node in skills:
        if not node.is_repo or not ctx.matches_filter(node.id):
            continue
        skill_dir = ctx.skills_root / node.id
        if not skill_dir.is_dir():
            continue

        if node.invocation not in ("user", "model"):
            errors.append(f"[Gate 2] Skill '{node.id}' has invalid invocation '{node.invocation}' in skill-graph.json")
            continue

        skill_md = skill_dir / "SKILL.md"
        if not skill_md.is_file():
            errors.append(f"[Gate 2] Skill '{node.id}' is missing SKILL.md")
        else:
            dmi, dmi_err = _parse_frontmatter_disable_model_invocation(skill_md)
            if dmi_err:
                errors.append(f"[Gate 2] Skill '{node.id}' SKILL.md frontmatter error: {dmi_err}")
            elif node.invocation == "user" and dmi is not True:
                errors.append(
                    f"[Gate 2] Skill '{node.id}' invocation='user' requires 'disable-model-invocation: true' in SKILL.md (got {dmi!r})"
                )
            elif node.invocation == "model" and dmi is True:
                errors.append(
                    f"[Gate 2] Skill '{node.id}' invocation='model' conflicts with 'disable-model-invocation: true' in SKILL.md"
                )

        openai_yaml = skill_dir / "agents" / "openai.yaml"
        if not openai_yaml.is_file():
            errors.append(f"[Gate 2] Skill '{node.id}' is missing agents/openai.yaml")
        else:
            allow_implicit, oa_err = _parse_openai_allow_implicit(openai_yaml)
            if oa_err:
                errors.append(f"[Gate 2] Skill '{node.id}' agents/openai.yaml error: {oa_err}")
            else:
                expected_implicit = node.invocation == "model"
                if allow_implicit != expected_implicit:
                    errors.append(
                        f"[Gate 2] Skill '{node.id}' invocation='{node.invocation}' expects agents/openai.yaml "
                        f"policy.allow_implicit_invocation={str(expected_implicit).lower()} "
                        f"(got {str(allow_implicit).lower()})"
                    )
    return errors


def _split_h2_sections(text: str) -> Dict[str, str]:
    sections: Dict[str, List[str]] = {}
    current_heading: Optional[str] = None
    in_fence = False
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```"):
            in_fence = not in_fence
        if not in_fence and re.match(r"^##\s+", line):
            current_heading = line.lstrip("#").strip()
            sections.setdefault(current_heading, [])
            continue
        if current_heading is not None:
            sections[current_heading].append(line)
    return {k: "\n".join(v) for k, v in sections.items()}


def _find_section(sections: Dict[str, str], keywords: Tuple[str, ...]) -> Optional[str]:
    for kw in keywords:
        for heading, body in sections.items():
            if kw in heading.lower():
                return body
    return None


def _extract_table_column(section_text: str, col_index: int, *, strip_parens: bool = False) -> str:
    table_lines = [line.strip() for line in section_text.splitlines() if line.lstrip().startswith("|")]
    if not table_lines:
        return section_text
    values: List[str] = []
    for line in table_lines:
        raw_cells = [cell.strip() for cell in line.strip("|").split("|")]
        if not raw_cells or all(re.fullmatch(r":?-{2,}:?", c) for c in raw_cells if c):
            continue
        if col_index < len(raw_cells):
            cell = raw_cells[col_index]
            if strip_parens:
                cell = re.split(r"[（(]", cell, maxsplit=1)[0]
            values.append(cell)
    # Drop the markdown header row (first non-separator row) when data rows exist.
    return "\n".join(values[1:] if len(values) > 1 else values)


def _contains_skill_token(text: str, skill_id: str) -> bool:
    return bool(re.search(rf"(?<![A-Za-z0-9_-]){re.escape(skill_id)}(?![A-Za-z0-9_-])", text))


def _check_gate3_coverage(skills: List[SkillNode], ctx: CheckContext) -> List[str]:
    errors: List[str] = []
    repo_skills = [s for s in skills if s.is_repo]
    router_targets = [
        s.id
        for s in skills
        if (s.is_repo and not s.is_router) or (s.is_external and s.in_router)
    ]

    readme_path = ctx.repo_root / "README.md"
    if not readme_path.is_file():
        errors.append(f"[Gate 3] Missing README.md at {readme_path}")
    else:
        readme_text = readme_path.read_text(encoding="utf-8")
        readme_sections = _split_h2_sections(readme_text)
        included_body = _find_section(readme_sections, ("included skills", "skills"))
        readme_scope = included_body if included_body is not None else readme_text
        for node in repo_skills:
            if not ctx.matches_filter(node.id):
                continue
            if not _contains_skill_token(readme_scope, node.id):
                errors.append(f"[Gate 3] README.md does not list repo skill '{node.id}'")

    router_ids = [s.id for s in repo_skills if s.is_router]
    router_id = router_ids[0] if router_ids else "ask-knowledge"
    router_md = ctx.skills_root / router_id / "SKILL.md"
    if not router_md.is_file():
        errors.append(f"[Gate 3] Missing router SKILL.md at {router_md}")
        return errors

    router_sections = _split_h2_sections(router_md.read_text(encoding="utf-8"))
    section_specs = (
        ("选路区", ("选路", "路由", "routing"), 1, True),
        ("模型推荐表", ("模型", "model"), 0, False),
    )
    for label, keywords, col_idx, strip_parens in section_specs:
        sec_body = _find_section(router_sections, keywords)
        if sec_body is None:
            errors.append(f"[Gate 3] {router_id}/SKILL.md is missing {label}")
            continue
        scope = _extract_table_column(sec_body, col_idx, strip_parens=strip_parens)
        for sid in router_targets:
            if not ctx.matches_filter(sid, router_id):
                continue
            if not _contains_skill_token(scope, sid):
                errors.append(f"[Gate 3] {router_id}/SKILL.md {label} missing skill '{sid}'")

    return errors


def _check_gate4_cross_skill_refs(skills: List[SkillNode], ctx: CheckContext) -> List[str]:
    errors: List[str] = []
    known_ids = {s.id for s in skills}
    for skill_dir in _iter_skill_dirs(ctx.skills_root, ctx.filter_kw, managed_only=False):
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.is_file():
            continue
        for lineno, line in enumerate(skill_md.read_text(encoding="utf-8").splitlines(), 1):
            scrubbed = FILENAME_WITH_EXT_RE.sub(" ", line)
            for m in SKILL_REF_RE.finditer(scrubbed):
                ref = m.group(0)
                if ref in known_ids or ref in NON_SKILL_IDENTIFIERS:
                    continue
                errors.append(
                    f"[Gate 4] Unknown skill reference '{ref}' in {skill_dir.name}/SKILL.md:{lineno}"
                )
    return errors


def _check_gate5_ssot_and_pointers(skills: List[SkillNode], ctx: CheckContext) -> List[str]:
    errors: List[str] = []
    repo_ids = {s.id for s in skills if s.is_repo}
    all_skill_dirs = _iter_skill_dirs(ctx.skills_root, "", managed_only=False)

    # 5A: owns_specs existence in owner & anti-duplication across sibling skills
    for node in skills:
        if not node.is_repo:
            continue
        owner_id = node.id
        owner_dir = ctx.skills_root / owner_id
        if not isinstance(node.owns_specs, list):
            errors.append(f"[Gate 5] Skill '{owner_id}' has non-list 'owns_specs'")
            continue
        for rel_spec in node.owns_specs:
            if not isinstance(rel_spec, str) or not rel_spec.strip():
                continue
            if owner_dir.is_dir() and ctx.matches_filter(owner_id):
                if not (owner_dir / rel_spec).is_file():
                    errors.append(
                        f"[Gate 5] Skill '{owner_id}' declares owns_specs '{rel_spec}', but file does not exist"
                    )
            spec_basename = Path(rel_spec).name
            for other_dir in all_skill_dirs:
                if other_dir.name == owner_id:
                    continue
                if not ctx.matches_filter(owner_id, other_dir.name):
                    continue
                for candidate in sorted(other_dir.rglob(spec_basename)):
                    if any(part in IGNORE_NAMES for part in candidate.parts):
                        continue
                    if candidate.is_file():
                        rel = candidate.relative_to(other_dir)
                        errors.append(
                            f"[Gate 5] Duplicate SSOT spec '{spec_basename}' owned by '{owner_id}' "
                            f"found in '{other_dir.name}/{rel}'"
                        )

    # 5B: ~/.gemini/config/skills/<skill>/... pointers in SKILL.md
    for skill_dir in _iter_skill_dirs(ctx.skills_root, ctx.filter_kw, managed_only=False):
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.is_file():
            continue
        for lineno, line in enumerate(skill_md.read_text(encoding="utf-8").splitlines(), 1):
            for m in SKILL_POINTER_RE.finditer(line):
                target_skill = m.group(1)
                rel_path = m.group(2).rstrip(".,;:")
                if not rel_path or "*" in rel_path or "..." in rel_path or rel_path.endswith("/"):
                    continue
                if target_skill in repo_ids:
                    if not (ctx.skills_root / target_skill / rel_path).exists():
                        errors.append(
                            f"[Gate 5] Broken repo skill pointer in {skill_dir.name}/SKILL.md:{lineno}: "
                            f"~/.gemini/config/skills/{target_skill}/{rel_path}"
                        )
                elif not ctx.ci:
                    if not (ctx.gemini_skills_dir / target_skill / rel_path).exists():
                        errors.append(
                            f"[Gate 5] Broken external skill pointer in {skill_dir.name}/SKILL.md:{lineno}: "
                            f"~/.gemini/config/skills/{target_skill}/{rel_path}"
                        )

    # 5C: relative Markdown links in skills/**/*.md and repo docs
    md_targets: List[Tuple[str, Path]] = []
    for skill_dir in _iter_skill_dirs(ctx.skills_root, ctx.filter_kw, managed_only=False):
        for root, dirnames, filenames in os.walk(skill_dir):
            dirnames[:] = sorted(
                d for d in dirnames if not d.startswith(".") and not _is_forbidden_cache_dir(d)
            )
            root_path = Path(root)
            for fname in sorted(filenames):
                if fname.endswith(".md"):
                    md_file = root_path / fname
                    rel_display = md_file.relative_to(skill_dir).as_posix()
                    md_targets.append((f"{skill_dir.name}/{rel_display}", md_file))
    if not ctx.filter_kw:
        for root_doc in ("AGENTS.md", "README.md", "AUTHORING.md"):
            doc_path = ctx.repo_root / root_doc
            if doc_path.is_file():
                md_targets.append((root_doc, doc_path))
        governance_dir = ctx.repo_root / "governance"
        if governance_dir.is_dir():
            for gov_doc in sorted(governance_dir.glob("*.md")):
                if gov_doc.is_file():
                    md_targets.append((f"governance/{gov_doc.name}", gov_doc))

    repo_resolved = ctx.repo_root.resolve()
    skills_resolved = ctx.skills_root.resolve()
    for display_name, md_path in md_targets:
        md_resolved = md_path.resolve()
        if md_resolved.is_relative_to(repo_resolved):
            boundary_root = repo_resolved
        elif md_resolved.is_relative_to(skills_resolved):
            boundary_root = skills_resolved
        else:
            boundary_root = repo_resolved
        for lineno, target in _iter_relative_md_links(md_path):
            rel_part = unquote(target.split("#", 1)[0].split("?", 1)[0])
            if not rel_part:
                continue
            if Path(rel_part).is_absolute():
                errors.append(
                    f"[Gate 5] Absolute local path forbidden in {display_name}:{lineno}: {target}"
                )
                continue
            candidate = (md_path.parent / rel_part).resolve()
            if not candidate.is_relative_to(boundary_root):
                errors.append(
                    f"[Gate 5] Relative link escapes repository root in {display_name}:{lineno}: {target}"
                )
            elif not candidate.exists():
                errors.append(f"[Gate 5] Broken relative link in {display_name}:{lineno}: {target}")

    return errors


def _iter_relative_md_links(md_path: Path) -> List[Tuple[int, str]]:
    found: List[Tuple[int, str]] = []
    fence_marker: Optional[str] = None
    for lineno, line in enumerate(md_path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.lstrip()
        if fence_marker is None:
            if stripped.startswith("```"):
                fence_marker = "```"
                continue
            if stripped.startswith("~~~"):
                fence_marker = "~~~"
                continue
        else:
            if stripped.startswith(fence_marker):
                fence_marker = None
            continue
        cleaned = MD_INLINE_CODE_RE.sub(" ", line)
        for m in MD_LINK_RE.finditer(cleaned):
            target = (m.group(1) or m.group(2) or "").strip()
            if not target or target.startswith("#") or target.startswith("//") or URL_SCHEME_RE.match(target):
                continue
            if any(ch in target for ch in ("<", ">", "*")) or "..." in target:
                continue
            rel_part = target.split("#", 1)[0].split("?", 1)[0]
            if not rel_part:
                continue
            found.append((lineno, target))
    return found


def _is_forbidden_cache_dir(name: str) -> bool:
    return name in FORBIDDEN_CACHE_DIR_NAMES or name.startswith(".venv-")


def _scan_forbidden_cache_entries(scan_root: Path, label_prefix: str) -> List[str]:
    errors: List[str] = []
    if not scan_root.is_dir():
        return errors
    for root, dirnames, filenames in os.walk(scan_root):
        root_path = Path(root)
        if ".git" in dirnames:
            dirnames.remove(".git")
        for dname in sorted(list(dirnames)):
            if _is_forbidden_cache_dir(dname):
                rel = (root_path / dname).relative_to(scan_root).as_posix()
                errors.append(
                    f"[Gate 6] Forbidden cache/venv directory found in {label_prefix}: {rel}"
                )
                dirnames.remove(dname)
        for fname in sorted(filenames):
            fpath = root_path / fname
            if fpath.suffix in FORBIDDEN_CACHE_SUFFIXES:
                rel = fpath.relative_to(scan_root).as_posix()
                errors.append(
                    f"[Gate 6] Forbidden bytecode file found in {label_prefix}: {rel}"
                )
    return errors


def _check_gate6_hygiene_and_length(ctx: CheckContext) -> Tuple[List[str], List[str]]:
    errors: List[str] = []
    warnings: List[str] = []
    if not ctx.filter_kw:
        errors.extend(_scan_forbidden_cache_entries(ctx.repo_root, "repository"))
        if ctx.skills_root.is_dir() and not ctx.skills_root.resolve().is_relative_to(ctx.repo_root.resolve()):
            errors.extend(_scan_forbidden_cache_entries(ctx.skills_root, "skills/"))

    for skill_dir in _iter_skill_dirs(ctx.skills_root, ctx.filter_kw, managed_only=False):
        if ctx.filter_kw:
            errors.extend(_scan_forbidden_cache_entries(skill_dir, f"skill directory {skill_dir.name}"))
        for root, dirnames, filenames in os.walk(skill_dir):
            root_path = Path(root)
            dirnames[:] = [d for d in sorted(dirnames) if not _is_forbidden_cache_dir(d)]
            for fname in sorted(filenames):
                if fname.endswith("-state.json"):
                    rel = (root_path / fname).relative_to(skill_dir).as_posix()
                    errors.append(f"[Gate 6] Runtime state file found in skill directory: {skill_dir.name}/{rel}")

        skill_md = skill_dir / "SKILL.md"
        if skill_md.is_file():
            md_text = skill_md.read_text(encoding="utf-8")
            description = _parse_frontmatter_description_from_text(md_text)
            if description is not None:
                desc_bytes = len(description.encode("utf-8"))
                if desc_bytes > SKILL_DESCRIPTION_MAX_BYTES:
                    errors.append(
                        f"[Gate 6] {skill_dir.name}/SKILL.md description is {desc_bytes} B "
                        f"(exceeds {SKILL_DESCRIPTION_MAX_BYTES}-byte limit)"
                    )
            line_count = len(md_text.splitlines())
            if line_count > SKILL_MD_MAX_LINES:
                warnings.append(
                    f"[Gate 6] {skill_dir.name}/SKILL.md has {line_count} lines "
                    f"(exceeds {SKILL_MD_MAX_LINES}-line soft limit)"
                )
    return errors, warnings


def _check_plugin_skill_collisions(ctx: CheckContext) -> List[str]:
    if ctx.ci:
        return []
    errors: List[str] = []
    plugins_cfg: Dict[str, Any] = {}
    if ctx.gemini_config_path.is_file():
        try:
            raw_cfg = json.loads(ctx.gemini_config_path.read_text(encoding="utf-8"))
            if isinstance(raw_cfg, dict) and isinstance(raw_cfg.get("plugins"), dict):
                plugins_cfg = raw_cfg["plugins"]
        except (OSError, ValueError):
            plugins_cfg = {}

    global_skills: Set[str] = set()
    if ctx.gemini_skills_dir.is_dir():
        for entry in sorted(ctx.gemini_skills_dir.iterdir()):
            if entry.name.startswith(".") or entry.name in IGNORE_NAMES:
                continue
            if entry.is_dir():
                global_skills.add(entry.name)

    plugin_skills: Dict[str, List[str]] = {}
    if ctx.gemini_plugins_dir.is_dir():
        for plugin_dir in sorted(ctx.gemini_plugins_dir.iterdir()):
            if not plugin_dir.is_dir() or plugin_dir.name.startswith("."):
                continue
            plugin_name = plugin_dir.name
            entry_cfg = plugins_cfg.get(plugin_name)
            if isinstance(entry_cfg, dict) and entry_cfg.get("enabled") is False:
                continue
            p_skills_dir = plugin_dir / "skills"
            if not p_skills_dir.is_dir():
                continue
            for skill_entry in sorted(p_skills_dir.iterdir()):
                if not skill_entry.is_dir() or skill_entry.name.startswith(".") or skill_entry.name in IGNORE_NAMES:
                    continue
                plugin_skills.setdefault(skill_entry.name, []).append(plugin_name)

    for skill_name, owners in sorted(plugin_skills.items()):
        if not ctx.matches_filter(skill_name, *owners):
            continue
        if len(owners) > 1:
            errors.append(
                f"[Plugins] Duplicate skill name '{skill_name}' across enabled plugins: {', '.join(owners)}"
            )
        if skill_name in global_skills:
            errors.append(
                f"[Plugins] Skill '{skill_name}' in global skills dir conflicts with enabled plugin(s): "
                f"{', '.join(owners)}"
            )
    return errors


def check_governance(
    repo_root: Path = BASE_DIR,
    skills_root: Path = SKILLS_ROOT,
    *,
    filter_kw: str = "",
    ci: bool = False,
    gemini_skills_dir: Path = GEMINI_SKILLS_DIR,
    gemini_plugins_dir: Path = GEMINI_PLUGINS_DIR,
    gemini_config_path: Path = GEMINI_CONFIG_PATH,
) -> Tuple[List[str], List[str]]:
    # In flat CC Switch runtime dir (no skills/ subdir and no skill-graph.json), skip repo governance gates.
    if repo_root == skills_root and not (repo_root / "skill-graph.json").is_file():
        return [], []

    skills, load_errors = _load_skill_graph(repo_root)
    if skills is None:
        return load_errors, []

    ctx = CheckContext(
        repo_root=repo_root,
        skills_root=skills_root,
        filter_kw=filter_kw,
        ci=ci,
        gemini_skills_dir=gemini_skills_dir,
        gemini_plugins_dir=gemini_plugins_dir,
        gemini_config_path=gemini_config_path,
    )
    errors: List[str] = list(load_errors)
    warnings: List[str] = []
    errors.extend(_check_gate1_registry(skills, ctx))
    errors.extend(_check_gate2_invocation(skills, ctx))
    errors.extend(_check_gate3_coverage(skills, ctx))
    errors.extend(_check_gate4_cross_skill_refs(skills, ctx))
    errors.extend(_check_gate5_ssot_and_pointers(skills, ctx))
    gate6_errors, gate6_warnings = _check_gate6_hygiene_and_length(ctx)
    errors.extend(gate6_errors)
    warnings.extend(gate6_warnings)
    errors.extend(_check_plugin_skill_collisions(ctx))
    return errors, warnings


def run_checks(
    repo_root: Optional[Path] = None,
    skills_root: Optional[Path] = None,
    *,
    filter_kw: str = "",
    ci: bool = False,
    skip_cc_sync: bool = False,
    skip_tests: bool = False,
    gemini_skills_dir: Optional[Path] = None,
    gemini_plugins_dir: Optional[Path] = None,
    gemini_config_path: Optional[Path] = None,
    cc_skills_dir: Optional[Path] = None,
    verbose: bool = False,
) -> CheckResult:
    resolved_repo = Path(repo_root).resolve() if repo_root is not None else BASE_DIR
    if skills_root is not None:
        resolved_skills = Path(skills_root).resolve()
    else:
        resolved_skills = (resolved_repo / "skills") if (resolved_repo / "skills").is_dir() else resolved_repo
    resolved_gemini = Path(gemini_skills_dir).resolve() if gemini_skills_dir is not None else GEMINI_SKILLS_DIR
    resolved_plugins = Path(gemini_plugins_dir).resolve() if gemini_plugins_dir is not None else GEMINI_PLUGINS_DIR
    resolved_config = Path(gemini_config_path).resolve() if gemini_config_path is not None else GEMINI_CONFIG_PATH
    resolved_cc = Path(cc_skills_dir).resolve() if cc_skills_dir is not None else CC_SKILLS_DIR
    resolved_sync_repo = (
        resolved_skills if (repo_root is not None or skills_root is not None) else REPO_SKILLS_DIR
    )

    result = CheckResult(skip_cc=ci or skip_cc_sync)

    if not ci:
        result.broken_symlinks, result.missing_symlinks = check_symlinks(
            filter_kw,
            skills_root=resolved_skills,
            gemini_skills_dir=resolved_gemini,
        )
    result.bad_script_paths = check_skill_paths(filter_kw, skills_root=resolved_skills)
    result.syntax_errors = check_py_compile(
        filter_kw,
        repo_root=resolved_repo,
        skills_root=resolved_skills,
    )
    if not result.skip_cc:
        result.cc_sync_drift = check_cc_switch_sync(
            filter_kw,
            repo_skills_dir=resolved_sync_repo,
            cc_skills_dir=resolved_cc,
        )
    if not skip_tests:
        result.passed, result.failed, result.test_failures = run_tests(
            filter_kw,
            repo_root=resolved_repo,
            skills_root=resolved_skills,
            verbose=verbose,
        )
    result.governance_errors, result.governance_warnings = check_governance(
        repo_root=resolved_repo,
        skills_root=resolved_skills,
        filter_kw=filter_kw,
        ci=ci,
        gemini_skills_dir=resolved_gemini,
        gemini_plugins_dir=resolved_plugins,
        gemini_config_path=resolved_config,
    )
    return result


def print_report(result: CheckResult) -> None:
    drift_label = "skipped" if result.skip_cc else str(len(result.cc_sync_drift))
    print(
        f"\nSummary: tests={result.passed} passed / {result.failed} failed | "
        f"broken_symlinks={len(result.broken_symlinks)} | missing_symlinks={len(result.missing_symlinks)} | "
        f"bad_script_paths={len(result.bad_script_paths)} | syntax_errors={len(result.syntax_errors)} | "
        f"cc_sync_drift={drift_label} | "
        f"governance_errors={len(result.governance_errors)} | governance_warnings={len(result.governance_warnings)}"
    )
    if result.broken_symlinks:
        print("Broken symlinks:", ", ".join(result.broken_symlinks))
    if result.missing_symlinks:
        print("Missing ob-*/mn-* symlinks in ~/.gemini/config/skills:", ", ".join(result.missing_symlinks))
    if result.bad_script_paths:
        print(
            "Relative or bare script invocation in SKILL.md (use ~/.gemini/config/skills/<skill>/scripts/...):",
            ", ".join(result.bad_script_paths),
        )
    if result.syntax_errors:
        print("Python syntax errors:")
        for err in result.syntax_errors:
            print(" ", err)
    if result.cc_sync_drift:
        print(
            "Repo <-> CC Switch drift detected "
            "(first run ./scripts/sync_to_cc_switch.sh --dry-run to inspect direction, then pass --all or <skill>):"
        )
        for d in result.cc_sync_drift:
            print(" ", d)
    if result.governance_errors:
        print("Governance errors:")
        for err in result.governance_errors:
            print(" ", err)
    if result.governance_warnings:
        print("Governance warnings:")
        for warn in result.governance_warnings:
            print(" ", warn)
    for msg in result.test_failures:
        print("\n--- FAILURE ---\n" + msg)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Verify skill symlinks, governance gates, and run skill unit tests")
    parser.add_argument("--filter", default="", help="Only check skills matching substring")
    parser.add_argument("--ci", action="store_true", help="CI mode: skip local ~/.gemini symlinks and CC Switch drift check")
    parser.add_argument("--skip-cc-sync", action="store_true", help="Skip repo vs CC Switch drift check")
    parser.add_argument(
        "--skip-tests",
        action="store_true",
        help="Fast core mode: run syntax, path, and governance gates without nested skill unit tests",
    )
    args = parser.parse_args(argv)

    result = run_checks(
        repo_root=BASE_DIR,
        skills_root=SKILLS_ROOT,
        filter_kw=args.filter,
        ci=args.ci,
        skip_cc_sync=args.skip_cc_sync,
        skip_tests=args.skip_tests,
        verbose=True,
    )
    print_report(result)
    return result.exit_code


if __name__ == "__main__":
    sys.exit(main())
