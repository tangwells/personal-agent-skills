#!/usr/bin/env python3
"""Unified self-check for CC Switch/skills: runs all skill unit tests and verifies symlinks."""

from __future__ import annotations

import argparse
import hashlib
import py_compile
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Tuple


BASE_DIR = Path(__file__).resolve().parent
SKILLS_ROOT = (BASE_DIR / "skills") if (BASE_DIR / "skills").is_dir() else BASE_DIR
GEMINI_SKILLS_DIR = Path.home() / ".gemini" / "config" / "skills"
REPO_SKILLS_DIR = Path.home() / "Developer" / "agent-skills" / "skills"
CC_SKILLS_DIR = Path.home() / "Library" / "Mobile Documents" / "com~apple~CloudDocs" / "CC Switch" / "skills"
IGNORE_NAMES = {".DS_Store", "__pycache__"}
IGNORE_SUFFIXES = {".pyc", ".pyo"}


def check_symlinks(filter_kw: str = "") -> Tuple[List[str], List[str]]:
    broken: List[str] = []
    missing: List[str] = []

    if GEMINI_SKILLS_DIR.exists():
        for entry in sorted(GEMINI_SKILLS_DIR.iterdir()):
            if filter_kw and filter_kw not in entry.name:
                continue
            if entry.is_symlink() and not entry.exists():
                broken.append(str(entry))

    for skill_dir in sorted(SKILLS_ROOT.iterdir()):
        if not skill_dir.is_dir():
            continue
        if not (skill_dir.name.startswith("ob-") or skill_dir.name.startswith("mn-") or skill_dir.name == "ask-knowledge"):
            continue
        if filter_kw and filter_kw not in skill_dir.name:
            continue
        link_path = GEMINI_SKILLS_DIR / skill_dir.name
        if not link_path.exists():
            missing.append(skill_dir.name)

    return broken, missing


BAD_SCRIPT_PATH_RE = re.compile(r"\b(?:python3|bash|sh|ruby)\s+(?:\.\./[a-z0-9_-]+/)?scripts/")


def check_skill_paths(filter_kw: str = "") -> List[str]:
    bad: List[str] = []
    for skill_dir in sorted(SKILLS_ROOT.iterdir()):
        if not skill_dir.is_dir():
            continue
        if not (skill_dir.name.startswith("ob-") or skill_dir.name.startswith("mn-") or skill_dir.name == "ask-knowledge"):
            continue
        if filter_kw and filter_kw not in skill_dir.name:
            continue
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.is_file():
            continue
        for lineno, line in enumerate(skill_md.read_text(encoding="utf-8").splitlines(), 1):
            if BAD_SCRIPT_PATH_RE.search(line):
                bad.append(f"{skill_dir.name}/SKILL.md:{lineno}")
    return bad


def check_py_compile(filter_kw: str = "") -> List[str]:
    errors: List[str] = []
    py_files = [Path(__file__).resolve()] if not filter_kw else []
    for skill_dir in sorted(SKILLS_ROOT.iterdir()):
        if not skill_dir.is_dir():
            continue
        if not (skill_dir.name.startswith("ob-") or skill_dir.name.startswith("mn-") or skill_dir.name == "ask-knowledge"):
            continue
        if filter_kw and filter_kw not in skill_dir.name:
            continue
        scripts_dir = skill_dir / "scripts"
        if scripts_dir.is_dir():
            py_files.extend(sorted(scripts_dir.glob("*.py")))
    for py_file in py_files:
        try:
            py_compile.compile(str(py_file), doraise=True)
        except py_compile.PyCompileError as exc:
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


def check_cc_switch_sync(filter_kw: str = "") -> List[str]:
    drift: List[str] = []
    if not REPO_SKILLS_DIR.is_dir():
        return [f"Repo skills dir missing: {REPO_SKILLS_DIR}"]
    if not CC_SKILLS_DIR.is_dir():
        return [f"CC Switch skills dir missing: {CC_SKILLS_DIR}"]

    skill_names = sorted(
        p.name for p in REPO_SKILLS_DIR.iterdir()
        if p.is_dir() and (not filter_kw or filter_kw in p.name)
    )
    for name in skill_names:
        repo_hashes = _collect_skill_hashes(REPO_SKILLS_DIR / name)
        cc_hashes = _collect_skill_hashes(CC_SKILLS_DIR / name)
        if not (CC_SKILLS_DIR / name).is_dir():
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


def run_tests(filter_kw: str = "") -> Tuple[int, int, List[str]]:
    test_files = sorted(SKILLS_ROOT.glob("*/scripts/test_*.py"))
    if filter_kw:
        test_files = [p for p in test_files if filter_kw in p.parts[-3]]

    passed = 0
    failed = 0
    failures: List[str] = []

    for tf in test_files:
        skill_name = tf.parts[-3]
        proc = subprocess.run(
            [sys.executable, str(tf)],
            cwd=str(tf.parent),
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            passed += 1
            print(f"[PASS] {skill_name}/{tf.name}")
        else:
            failed += 1
            failures.append(f"{skill_name}/{tf.name}:\n{proc.stderr.strip() or proc.stdout.strip()}")
            print(f"[FAIL] {skill_name}/{tf.name}")

    return passed, failed, failures


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify skill symlinks and run skill unit tests")
    parser.add_argument("--filter", default="", help="Only check skills matching substring")
    parser.add_argument("--ci", action="store_true", help="CI mode: skip local ~/.gemini symlinks and CC Switch drift check")
    parser.add_argument("--skip-cc-sync", action="store_true", help="Skip repo vs CC Switch drift check")
    args = parser.parse_args()

    if args.ci:
        broken, missing = [], []
    else:
        broken, missing = check_symlinks(args.filter)
    bad_paths = check_skill_paths(args.filter)
    syntax_errors = check_py_compile(args.filter)
    skip_cc = args.ci or args.skip_cc_sync
    drift = [] if skip_cc else check_cc_switch_sync(args.filter)
    passed, failed, failures = run_tests(args.filter)

    drift_label = "skipped" if skip_cc else str(len(drift))
    print(
        f"\nSummary: tests={passed} passed / {failed} failed | "
        f"broken_symlinks={len(broken)} | missing_symlinks={len(missing)} | "
        f"bad_script_paths={len(bad_paths)} | syntax_errors={len(syntax_errors)} | "
        f"cc_sync_drift={drift_label}"
    )
    if broken:
        print("Broken symlinks:", ", ".join(broken))
    if missing:
        print("Missing ob-*/mn-* symlinks in ~/.gemini/config/skills:", ", ".join(missing))
    if bad_paths:
        print("Relative script path ('python3|bash|sh|ruby scripts/...') in SKILL.md:", ", ".join(bad_paths))
    if syntax_errors:
        print("Python syntax errors:")
        for err in syntax_errors:
            print(" ", err)
    if drift:
        print("Repo <-> CC Switch drift detected (run ./scripts/sync_to_cc_switch.sh to sync repo -> CC Switch):")
        for d in drift:
            print(" ", d)
    for msg in failures:
        print("\n--- FAILURE ---\n" + msg)

    return 1 if (failed > 0 or broken or missing or bad_paths or syntax_errors or drift) else 0


if __name__ == "__main__":
    sys.exit(main())
