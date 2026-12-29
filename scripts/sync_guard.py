#!/usr/bin/env python3
"""Read-only preflight safety guard for scripts/sync_to_cc_switch.sh."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

JUNK_NAMES = frozenset({".DS_Store", "__pycache__", "Thumbs.db"})
JUNK_PATTERNS = ("*.pyc", "*.pyo", "*-state.json", "*.bak", "*.tmp", "*.swp")
DEFAULT_BASELINE_PATTERNS = ("*.py", "*.sh", "*.mjs", "*.js", "*.ts")
DEFAULT_BASELINE_PATH = Path.home() / ".config" / "engineering-qa" / "skill-baseline.json"
GIT_TIMEOUT_SEC = 30


def is_junk_relpath(rel: Path) -> bool:
    for part in rel.parts:
        if part in JUNK_NAMES:
            return True
    name = rel.name
    if name in JUNK_NAMES:
        return True
    return any(fnmatch.fnmatch(name, pat) for pat in JUNK_PATTERNS)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _collect_files(directory: Path) -> Dict[str, Path]:
    files: Dict[str, Path] = {}
    if not directory.is_dir():
        return files
    for entry in sorted(directory.rglob("*")):
        if not entry.is_file():
            continue
        rel = entry.relative_to(directory)
        if is_junk_relpath(rel):
            continue
        files[rel.as_posix()] = entry
    return files


def _is_git_repo(repo_root: Path) -> bool:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SEC,
        )
        return proc.returncode == 0 and proc.stdout.strip() == "true"
    except (OSError, subprocess.TimeoutExpired):
        return False


def _source_timestamp(repo_root: Path, src_file: Path, in_git: bool) -> int:
    """Return commit timestamp (int seconds) for clean tracked files, else file mtime."""
    if in_git:
        try:
            rel = src_file.resolve().relative_to(repo_root.resolve()).as_posix()
        except ValueError:
            return int(src_file.stat().st_mtime)

        try:
            status_proc = subprocess.run(
                ["git", "-C", str(repo_root), "status", "--porcelain", "--", rel],
                capture_output=True,
                text=True,
                timeout=GIT_TIMEOUT_SEC,
            )
            if status_proc.returncode == 0 and status_proc.stdout.strip() == "":
                log_proc = subprocess.run(
                    ["git", "-C", str(repo_root), "log", "-1", "--format=%ct", "--", rel],
                    capture_output=True,
                    text=True,
                    timeout=GIT_TIMEOUT_SEC,
                )
                raw_ts = log_proc.stdout.strip()
                if log_proc.returncode == 0 and raw_ts.isdigit():
                    return int(raw_ts)
        except (OSError, subprocess.TimeoutExpired):
            pass

    return int(src_file.stat().st_mtime)


def _load_baseline() -> Tuple[List[Path], Set[Path], Tuple[str, ...], List[str]]:
    env_val = os.environ.get("ENG_QA_SKILL_BASELINE")
    if env_val is None:
        baseline_path = DEFAULT_BASELINE_PATH
        if not baseline_path.is_file():
            return [], set(), DEFAULT_BASELINE_PATTERNS, []
    elif env_val == "":
        return [], set(), DEFAULT_BASELINE_PATTERNS, []
    else:
        baseline_path = Path(env_val)
        if not baseline_path.is_file():
            return (
                [],
                set(),
                DEFAULT_BASELINE_PATTERNS,
                [f"[BASELINE_ERROR] Explicit baseline file not found: {baseline_path}"],
            )

    try:
        data = json.loads(baseline_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return (
            [],
            set(),
            DEFAULT_BASELINE_PATTERNS,
            [f"[BASELINE_ERROR] Failed to parse baseline file {baseline_path}: {exc}"],
        )

    if not isinstance(data, dict):
        return (
            [],
            set(),
            DEFAULT_BASELINE_PATTERNS,
            [f"[BASELINE_ERROR] Invalid baseline schema in {baseline_path}: top-level must be a JSON object"],
        )

    errors: List[str] = []
    roots: List[Path] = []
    raw_roots = data.get("roots", [])
    if not isinstance(raw_roots, list) or not all(isinstance(r, str) for r in raw_roots):
        errors.append(
            f"[BASELINE_ERROR] Invalid baseline schema in {baseline_path}: 'roots' must be a list of strings"
        )
    else:
        for raw_root in raw_roots:
            if raw_root.strip():
                roots.append(Path(raw_root).expanduser().resolve())

    files: Set[Path] = set()
    raw_files = data.get("files", {})
    if not isinstance(raw_files, dict) or not all(isinstance(k, str) for k in raw_files.keys()):
        errors.append(
            f"[BASELINE_ERROR] Invalid baseline schema in {baseline_path}: 'files' must be an object mapping path to sha256"
        )
    else:
        for raw_file in raw_files.keys():
            if raw_file.strip():
                files.add(Path(raw_file).expanduser().resolve())

    raw_patterns = data.get("patterns")
    if raw_patterns is None:
        patterns = DEFAULT_BASELINE_PATTERNS
    elif isinstance(raw_patterns, list) and all(isinstance(p, str) for p in raw_patterns):
        patterns = tuple(raw_patterns)
    else:
        errors.append(
            f"[BASELINE_ERROR] Invalid baseline schema in {baseline_path}: 'patterns' must be a list of strings"
        )
        patterns = DEFAULT_BASELINE_PATTERNS

    if errors:
        return [], set(), DEFAULT_BASELINE_PATTERNS, errors

    return roots, files, patterns, []


def _is_baseline_protected(
    dst_file: Path,
    roots: List[Path],
    files: Set[Path],
    patterns: Tuple[str, ...],
) -> bool:
    resolved = dst_file.resolve()
    if resolved in files:
        return True
    name = resolved.name
    if any(fnmatch.fnmatch(name, pat) for pat in patterns):
        for root in roots:
            if _is_within(resolved, root):
                return True
    return False


def check_file_pair(
    label: str,
    src_file: Path,
    dst_file: Path,
    *,
    repo_root: Path,
    in_git: bool,
    force_overwrite: bool,
    baseline_roots: List[Path],
    baseline_files: Set[Path],
    baseline_patterns: Tuple[str, ...],
) -> List[str]:
    issues: List[str] = []
    same_content = _sha256(src_file) == _sha256(dst_file)
    if same_content:
        return issues

    if _is_baseline_protected(dst_file, baseline_roots, baseline_files, baseline_patterns):
        issues.append(
            f"[BASELINE_PROTECTED] {label}: target is protected by skill-baseline.json "
            f"(content differs). Use eng_qa_gate.py verify-skill-apply --update-baseline instead."
        )
        return issues

    if not force_overwrite:
        src_ts = _source_timestamp(repo_root, src_file, in_git)
        dst_ts = int(dst_file.stat().st_mtime)
        if dst_ts > src_ts:
            issues.append(
                f"[TARGET_NEWER] {label}: target mtime ({dst_ts}) > source ts ({src_ts}) "
                f"and content differs (re-run with --force-overwrite if intentional)."
            )
    return issues


def run_guard(
    repo_root: Path,
    cc_dir: Path,
    skills: List[str],
    *,
    sync_all: bool,
    force_overwrite: bool,
    allow_delete: bool,
    create_missing: bool,
) -> List[str]:
    issues: List[str] = []
    resolved_repo = repo_root.resolve()
    resolved_cc = cc_dir.resolve()
    skills_root = resolved_repo / "skills"

    if not resolved_cc.is_dir():
        return [f"[MISSING_TARGET_DIR] CC Switch skills directory not found: {resolved_cc}"]

    in_git = _is_git_repo(resolved_repo)
    baseline_roots, baseline_files, baseline_patterns, baseline_errors = _load_baseline()
    if baseline_errors:
        return baseline_errors

    if sync_all:
        target_skills = sorted(
            p.name for p in skills_root.iterdir() if p.is_dir() and not p.name.startswith(".")
        ) if skills_root.is_dir() else []
    else:
        target_skills = list(skills)

    for skill_name in target_skills:
        if "/" in skill_name or skill_name.startswith("-") or skill_name in ("", ".", ".."):
            issues.append(f"[INVALID_SKILL] Invalid skill name: {skill_name}")
            continue
        src_dir = (skills_root / skill_name).resolve()
        dst_dir = (resolved_cc / skill_name).resolve()
        if not _is_within(dst_dir, resolved_cc):
            issues.append(f"[INVALID_TARGET] Refusing target outside CC Switch dir: {skill_name}")
            continue
        if not src_dir.is_dir():
            issues.append(f"[MISSING_SOURCE_DIR] Skill not found in repo: {src_dir}")
            continue
        if not dst_dir.is_dir():
            if not create_missing:
                issues.append(
                    f"[MISSING_TARGET_DIR] {skill_name}/: target directory does not exist "
                    f"(re-run with --create-missing to create it)."
                )
            else:
                for rel, _src_file in _collect_files(src_dir).items():
                    candidate_dst = (dst_dir / rel).resolve()
                    if _is_baseline_protected(candidate_dst, baseline_roots, baseline_files, baseline_patterns):
                        issues.append(
                            f"[BASELINE_PROTECTED] {skill_name}/{rel}: new script under protected baseline path. "
                            f"Use eng_qa_gate.py verify-skill-apply --update-baseline instead."
                        )
            continue

        src_files = _collect_files(src_dir)
        dst_files = _collect_files(dst_dir)

        for rel, src_file in src_files.items():
            dst_file = dst_files.get(rel)
            label = f"{skill_name}/{rel}"
            if dst_file is None:
                candidate_dst = (dst_dir / rel).resolve()
                if _is_baseline_protected(candidate_dst, baseline_roots, baseline_files, baseline_patterns):
                    issues.append(
                        f"[BASELINE_PROTECTED] {label}: new script under protected baseline path. "
                        f"Use eng_qa_gate.py verify-skill-apply --update-baseline instead."
                    )
                continue
            issues.extend(
                check_file_pair(
                    label,
                    src_file,
                    dst_file,
                    repo_root=resolved_repo,
                    in_git=in_git,
                    force_overwrite=force_overwrite,
                    baseline_roots=baseline_roots,
                    baseline_files=baseline_files,
                    baseline_patterns=baseline_patterns,
                )
            )

        for rel, dst_file in dst_files.items():
            if rel in src_files:
                continue
            label = f"{skill_name}/{rel}"
            if _is_baseline_protected(dst_file, baseline_roots, baseline_files, baseline_patterns):
                issues.append(
                    f"[BASELINE_PROTECTED] {label}: extra script under protected baseline path would be deleted. "
                    f"Use eng_qa_gate.py verify-skill-apply --update-baseline instead."
                )
            elif not allow_delete:
                issues.append(
                    f"[ONLY_IN_TARGET] {label}: exists only in target "
                    f"(re-run with --allow-delete to remove it)."
                )

    if sync_all:
        src_check = resolved_repo / "check_skills.py"
        dst_check = resolved_cc / "check_skills.py"
        if src_check.is_file():
            if not dst_check.is_file():
                if _is_baseline_protected(dst_check, baseline_roots, baseline_files, baseline_patterns):
                    issues.append(
                        "[BASELINE_PROTECTED] check_skills.py: new script under protected baseline path. "
                        "Use eng_qa_gate.py verify-skill-apply --update-baseline instead."
                    )
            else:
                issues.extend(
                    check_file_pair(
                        "check_skills.py",
                        src_check,
                        dst_check,
                        repo_root=resolved_repo,
                        in_git=in_git,
                        force_overwrite=force_overwrite,
                        baseline_roots=baseline_roots,
                        baseline_files=baseline_files,
                        baseline_patterns=baseline_patterns,
                    )
                )

    return issues


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Preflight guard for sync_to_cc_switch.sh")
    parser.add_argument("--repo-root", required=True, help="Source agent-skills repository root")
    parser.add_argument("--cc-dir", required=True, help="Target CC Switch skills directory")
    parser.add_argument("--all", action="store_true", dest="sync_all", help="Check all skills and check_skills.py")
    parser.add_argument("--force-overwrite", action="store_true", help="Allow overwriting TARGET_NEWER files")
    parser.add_argument("--allow-delete", action="store_true", help="Allow deleting ONLY_IN_TARGET files")
    parser.add_argument("--create-missing", action="store_true", help="Allow creating MISSING_TARGET_DIR directories")
    parser.add_argument("skills", nargs="*", help="Target skill names")
    args = parser.parse_args(argv)

    issues = run_guard(
        Path(args.repo_root),
        Path(args.cc_dir),
        args.skills,
        sync_all=args.sync_all,
        force_overwrite=args.force_overwrite,
        allow_delete=args.allow_delete,
        create_missing=args.create_missing,
    )
    if issues:
        for item in issues:
            print(item, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
