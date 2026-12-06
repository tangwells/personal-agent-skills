#!/usr/bin/env python3
"""Unified self-check for CC Switch/skills: runs all skill unit tests and verifies symlinks."""

from __future__ import annotations

import argparse
import py_compile
import re
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple


BASE_DIR = Path(__file__).resolve().parent
SKILLS_ROOT = (BASE_DIR / "skills") if (BASE_DIR / "skills").is_dir() else BASE_DIR
GEMINI_SKILLS_DIR = Path.home() / ".gemini" / "config" / "skills"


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
        if not (skill_dir.name.startswith("ob-") or skill_dir.name.startswith("mn-")):
            continue
        if filter_kw and filter_kw not in skill_dir.name:
            continue
        link_path = GEMINI_SKILLS_DIR / skill_dir.name
        if not link_path.exists():
            missing.append(skill_dir.name)

    return broken, missing


BAD_SCRIPT_PATH_RE = re.compile(r"python3\s+(?:\.\./[a-z0-9_-]+/)?scripts/")


def check_skill_paths(filter_kw: str = "") -> List[str]:
    bad: List[str] = []
    for skill_dir in sorted(SKILLS_ROOT.iterdir()):
        if not skill_dir.is_dir():
            continue
        if not (skill_dir.name.startswith("ob-") or skill_dir.name.startswith("mn-")):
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
        if not (skill_dir.name.startswith("ob-") or skill_dir.name.startswith("mn-")):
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
    args = parser.parse_args()

    broken, missing = check_symlinks(args.filter)
    bad_paths = check_skill_paths(args.filter)
    syntax_errors = check_py_compile(args.filter)
    passed, failed, failures = run_tests(args.filter)

    print(
        f"\nSummary: tests={passed} passed / {failed} failed | "
        f"broken_symlinks={len(broken)} | missing_symlinks={len(missing)} | "
        f"bad_script_paths={len(bad_paths)} | syntax_errors={len(syntax_errors)}"
    )
    if broken:
        print("Broken symlinks:", ", ".join(broken))
    if missing:
        print("Missing ob-*/mn-* symlinks in ~/.gemini/config/skills:", ", ".join(missing))
    if bad_paths:
        print("Relative python3 scripts/ paths in SKILL.md:", ", ".join(bad_paths))
    if syntax_errors:
        print("Python syntax errors:")
        for err in syntax_errors:
            print(" ", err)
    for msg in failures:
        print("\n--- FAILURE ---\n" + msg)

    return 1 if (failed > 0 or broken or missing or bad_paths or syntax_errors) else 0


if __name__ == "__main__":
    sys.exit(main())
