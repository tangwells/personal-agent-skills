#!/usr/bin/env python3
"""Unit tests for scripts/sync_to_cc_switch.sh and scripts/sync_guard.py."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent
SYNC_SCRIPT_SRC = REPO_ROOT / "scripts" / "sync_to_cc_switch.sh"
SYNC_GUARD_SRC = REPO_ROOT / "scripts" / "sync_guard.py"

BASE_TS = 1700000000
OLDER_TS = BASE_TS - 3600
NEWER_TS = BASE_TS + 3600
TOUCHED_TS = BASE_TS + 7200


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_text(path: Path, text: str, mtime: Optional[int] = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _set_mtime(path: Path, mtime: int) -> None:
    os.utime(path, (mtime, mtime))


class SyncToCcSwitchTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.src_repo = self.root / "agent-skills"
        self.cc_dir = self.root / "CC Switch" / "skills"
        self.baseline_path = self.root / "skill-baseline.json"
        self.src_repo.mkdir(parents=True)
        self.cc_dir.mkdir(parents=True)

        # Copy sync script (and sync_guard.py if present) into isolated temp repo
        scripts_dir = self.src_repo / "scripts"
        scripts_dir.mkdir(parents=True)
        dst_script = scripts_dir / "sync_to_cc_switch.sh"
        shutil.copy2(SYNC_SCRIPT_SRC, dst_script)
        dst_script.chmod(0o755)
        self.script = dst_script

        if SYNC_GUARD_SRC.is_file():
            shutil.copy2(SYNC_GUARD_SRC, scripts_dir / "sync_guard.py")

        # Initialize temp git repo with deterministic identity
        self._git(["init", "-q"])
        self._git(["config", "user.name", "Test User"])
        self._git(["config", "user.email", "test@example.invalid"])

        # Seed default check_skills.py and one skill
        _write_text(self.src_repo / "check_skills.py", "# src check_skills v1\n", mtime=BASE_TS)
        _write_text(
            self.src_repo / "skills" / "demo-skill" / "SKILL.md",
            "# demo-skill v1\n",
            mtime=BASE_TS,
        )
        self._commit_all("initial commit", commit_ts=BASE_TS)

        # Default empty baseline so host baseline is never touched
        self._write_baseline(roots=[], files={})

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _clean_env(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        if extra:
            env.update(extra)
        return env

    def _git(self, args: List[str], env_extra: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess[str]:
        env = self._clean_env(env_extra)
        proc = subprocess.run(
            ["git", *args],
            cwd=str(self.src_repo),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg=f"git {args} failed: {proc.stderr or proc.stdout}")
        return proc

    def _commit_all(self, message: str, commit_ts: int) -> None:
        iso_ts = f"{commit_ts} +0000"
        self._git(["add", "-A"])
        self._git(
            ["commit", "-q", "-m", message],
            env_extra={
                "GIT_AUTHOR_DATE": iso_ts,
                "GIT_COMMITTER_DATE": iso_ts,
            },
        )

    def _write_baseline(
        self,
        *,
        roots: List[str],
        files: Dict[str, str],
        patterns: Optional[List[str]] = None,
    ) -> None:
        payload = {
            "schemaVersion": 1,
            "roots": roots,
            "patterns": patterns if patterns is not None else ["*.py", "*.sh", "*.mjs", "*.js", "*.ts"],
            "files": files,
        }
        self.baseline_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def _run_sync(self, *args: str, baseline: Optional[str] = None) -> subprocess.CompletedProcess[str]:
        env = self._clean_env(
            {
                "CC_SWITCH_SKILLS_DIR": str(self.cc_dir),
                "ENG_QA_SKILL_BASELINE": str(self.baseline_path) if baseline is None else baseline,
            }
        )
        return subprocess.run(
            [str(self.script), *args],
            cwd=str(self.src_repo),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def _output(self, proc: subprocess.CompletedProcess[str]) -> str:
        return f"{proc.stdout}\n{proc.stderr}"

    # 1. No-arg call rejected with exit 2 and target untouched
    def test_01_no_args_rejected_without_touching_target(self) -> None:
        target_skill = self.cc_dir / "demo-skill"
        target_file = _write_text(target_skill / "SKILL.md", "# target original\n", mtime=OLDER_TS)

        proc = self._run_sync()

        self.assertEqual(proc.returncode, 2, msg=self._output(proc))
        self.assertEqual(target_file.read_text(encoding="utf-8"), "# target original\n")
        self.assertFalse((self.cc_dir / "check_skills.py").exists())

    # 2. Target newer than source git commit timestamp (even if source mtime is touched later)
    def test_02_target_newer_than_src_commit_ts_blocked(self) -> None:
        src_file = self.src_repo / "skills" / "demo-skill" / "SKILL.md"
        # Touch working tree mtime to be later than target, while commit_ts remains BASE_TS
        _set_mtime(src_file, TOUCHED_TS)
        target_file = _write_text(
            self.cc_dir / "demo-skill" / "SKILL.md",
            "# target newer content\n",
            mtime=NEWER_TS,
        )

        proc = self._run_sync("demo-skill")

        self.assertEqual(proc.returncode, 2, msg=self._output(proc))
        self.assertIn("TARGET_NEWER", self._output(proc))
        self.assertEqual(target_file.read_text(encoding="utf-8"), "# target newer content\n")

    # 3. Same as case 2 with --force-overwrite -> exit 0 and target updated
    def test_03_target_newer_allowed_with_force_overwrite(self) -> None:
        src_file = self.src_repo / "skills" / "demo-skill" / "SKILL.md"
        _set_mtime(src_file, TOUCHED_TS)
        target_file = _write_text(
            self.cc_dir / "demo-skill" / "SKILL.md",
            "# target newer content\n",
            mtime=NEWER_TS,
        )

        proc = self._run_sync("--force-overwrite", "demo-skill")

        self.assertEqual(proc.returncode, 0, msg=self._output(proc))
        self.assertEqual(target_file.read_text(encoding="utf-8"), "# demo-skill v1\n")

    # 4. Target mtime newer but identical SHA-256 -> exit 0 (no false positive)
    def test_04_target_newer_identical_content_allowed(self) -> None:
        target_file = _write_text(
            self.cc_dir / "demo-skill" / "SKILL.md",
            "# demo-skill v1\n",
            mtime=NEWER_TS,
        )

        proc = self._run_sync("demo-skill")

        self.assertEqual(proc.returncode, 0, msg=self._output(proc))
        self.assertNotIn("TARGET_NEWER", self._output(proc))
        self.assertEqual(target_file.read_text(encoding="utf-8"), "# demo-skill v1\n")

    # 5. Source file dirty (uncommitted modification) with mtime later than target -> exit 0
    def test_05_dirty_source_with_newer_mtime_allowed(self) -> None:
        target_file = _write_text(
            self.cc_dir / "demo-skill" / "SKILL.md",
            "# old target\n",
            mtime=NEWER_TS,
        )
        src_file = self.src_repo / "skills" / "demo-skill" / "SKILL.md"
        _write_text(src_file, "# demo-skill dirty v2\n", mtime=TOUCHED_TS)

        proc = self._run_sync("demo-skill")

        self.assertEqual(proc.returncode, 0, msg=self._output(proc))
        self.assertEqual(target_file.read_text(encoding="utf-8"), "# demo-skill dirty v2\n")

    # 6. Unique non-junk file in target without --allow-delete -> exit 2 and preserved
    def test_06_only_in_target_blocked_without_allow_delete(self) -> None:
        _write_text(self.cc_dir / "demo-skill" / "SKILL.md", "# old\n", mtime=OLDER_TS)
        extra_file = _write_text(
            self.cc_dir / "demo-skill" / "notes.md",
            "# keep me\n",
            mtime=OLDER_TS,
        )

        proc = self._run_sync("demo-skill")

        self.assertEqual(proc.returncode, 2, msg=self._output(proc))
        self.assertIn("ONLY_IN_TARGET", self._output(proc))
        self.assertTrue(extra_file.exists())
        self.assertEqual(extra_file.read_text(encoding="utf-8"), "# keep me\n")

    # 7. Same as case 6 with --allow-delete -> exit 0 and extra file deleted
    def test_07_only_in_target_deleted_with_allow_delete(self) -> None:
        target_file = _write_text(self.cc_dir / "demo-skill" / "SKILL.md", "# old\n", mtime=OLDER_TS)
        extra_file = _write_text(
            self.cc_dir / "demo-skill" / "notes.md",
            "# delete me\n",
            mtime=OLDER_TS,
        )

        proc = self._run_sync("--allow-delete", "demo-skill")

        self.assertEqual(proc.returncode, 0, msg=self._output(proc))
        self.assertFalse(extra_file.exists())
        self.assertEqual(target_file.read_text(encoding="utf-8"), "# demo-skill v1\n")

    # 8. Missing target skill dir without --create-missing -> exit 2 and dir not created
    def test_08_missing_target_dir_blocked_without_create_missing(self) -> None:
        target_dir = self.cc_dir / "demo-skill"
        self.assertFalse(target_dir.exists())

        proc = self._run_sync("demo-skill")

        self.assertEqual(proc.returncode, 2, msg=self._output(proc))
        self.assertIn("MISSING_TARGET_DIR", self._output(proc))
        self.assertFalse(target_dir.exists())

    # 9. Same as case 8 with --create-missing -> exit 0 and dir created
    def test_09_missing_target_dir_created_with_create_missing(self) -> None:
        target_dir = self.cc_dir / "demo-skill"
        self.assertFalse(target_dir.exists())

        proc = self._run_sync("--create-missing", "demo-skill")

        self.assertEqual(proc.returncode, 0, msg=self._output(proc))
        self.assertTrue((target_dir / "SKILL.md").is_file())
        self.assertEqual((target_dir / "SKILL.md").read_text(encoding="utf-8"), "# demo-skill v1\n")

    # 10. --dry-run with risks -> zero write/delete, warning printed, exit 2
    def test_10_dry_run_with_risks_exits_2_no_changes(self) -> None:
        target_file = _write_text(
            self.cc_dir / "demo-skill" / "SKILL.md",
            "# newer target\n",
            mtime=NEWER_TS,
        )
        extra_file = _write_text(
            self.cc_dir / "demo-skill" / "extra.md",
            "# extra\n",
            mtime=OLDER_TS,
        )

        proc = self._run_sync("--dry-run", "demo-skill")

        self.assertEqual(proc.returncode, 2, msg=self._output(proc))
        out = self._output(proc)
        self.assertIn("TARGET_NEWER", out)
        self.assertIn("ONLY_IN_TARGET", out)
        self.assertEqual(target_file.read_text(encoding="utf-8"), "# newer target\n")
        self.assertTrue(extra_file.exists())

    # 11. --dry-run in clean forward state -> zero write/delete, exit 0
    def test_11_dry_run_clean_forward_exits_0_no_changes(self) -> None:
        target_file = _write_text(
            self.cc_dir / "demo-skill" / "SKILL.md",
            "# older target\n",
            mtime=OLDER_TS,
        )

        proc = self._run_sync("--dry-run", "demo-skill")

        self.assertEqual(proc.returncode, 0, msg=self._output(proc))
        self.assertEqual(target_file.read_text(encoding="utf-8"), "# older target\n")

    # 12. Baseline protected file/root mismatch blocked even with --force-overwrite --allow-delete
    def test_12_baseline_protected_mismatch_always_blocked(self) -> None:
        _write_text(
            self.src_repo / "skills" / "demo-skill" / "scripts" / "core.py",
            "VALUE = 2\n",
            mtime=TOUCHED_TS,
        )
        self._commit_all("update core.py", commit_ts=TOUCHED_TS)

        dst_script = _write_text(
            self.cc_dir / "demo-skill" / "scripts" / "core.py",
            "VALUE = 1\n",
            mtime=OLDER_TS,
        )
        _write_text(self.cc_dir / "demo-skill" / "SKILL.md", "# demo-skill v1\n", mtime=OLDER_TS)

        # Case 12a: protected via files
        self._write_baseline(roots=[], files={str(dst_script): _sha256(dst_script)})
        proc_files = self._run_sync("--force-overwrite", "--allow-delete", "demo-skill")
        self.assertEqual(proc_files.returncode, 2, msg=self._output(proc_files))
        out_files = self._output(proc_files)
        self.assertIn("BASELINE_PROTECTED", out_files)
        self.assertIn("verify-skill-apply", out_files)
        self.assertEqual(dst_script.read_text(encoding="utf-8"), "VALUE = 1\n")

        # Case 12b: protected via roots
        self._write_baseline(roots=[str(dst_script.parent)], files={})
        proc_roots = self._run_sync("--force-overwrite", "--allow-delete", "demo-skill")
        self.assertEqual(proc_roots.returncode, 2, msg=self._output(proc_roots))
        out_roots = self._output(proc_roots)
        self.assertIn("BASELINE_PROTECTED", out_roots)
        self.assertIn("verify-skill-apply", out_roots)
        self.assertEqual(dst_script.read_text(encoding="utf-8"), "VALUE = 1\n")

    # 13. Baseline protected script identical, only SKILL.md updated -> exit 0
    def test_13_baseline_protected_identical_allows_skill_md_sync(self) -> None:
        _write_text(
            self.src_repo / "skills" / "demo-skill" / "scripts" / "core.py",
            "VALUE = 1\n",
            mtime=BASE_TS,
        )
        _write_text(
            self.src_repo / "skills" / "demo-skill" / "SKILL.md",
            "# demo-skill v2\n",
            mtime=NEWER_TS,
        )
        self._commit_all("update skill md only", commit_ts=NEWER_TS)

        dst_script = _write_text(
            self.cc_dir / "demo-skill" / "scripts" / "core.py",
            "VALUE = 1\n",
            mtime=OLDER_TS,
        )
        dst_md = _write_text(
            self.cc_dir / "demo-skill" / "SKILL.md",
            "# demo-skill v1\n",
            mtime=OLDER_TS,
        )
        self._write_baseline(
            roots=[str(dst_script.parent)],
            files={str(dst_script): _sha256(dst_script)},
        )

        proc = self._run_sync("demo-skill")

        self.assertEqual(proc.returncode, 0, msg=self._output(proc))
        self.assertEqual(dst_md.read_text(encoding="utf-8"), "# demo-skill v2\n")
        self.assertEqual(dst_script.read_text(encoding="utf-8"), "VALUE = 1\n")

    # 14. Junk files excluded both directions
    def test_14_junk_files_excluded_both_ways(self) -> None:
        junk_rel_paths = [
            ".DS_Store",
            "__pycache__/mod.cpython-39.pyc",
            "old.pyc",
            "old.pyo",
            "runtime-state.json",
            "notes.bak",
            "scratch.tmp",
            "edit.swp",
            "Thumbs.db",
        ]
        # Place junk in source (untracked)
        for rel in junk_rel_paths:
            _write_text(self.src_repo / "skills" / "demo-skill" / rel, "src-junk", mtime=NEWER_TS)
        # Place target with older SKILL.md and extra junk files (exact names under sub/ so top-level stays isolated)
        _write_text(self.cc_dir / "demo-skill" / "SKILL.md", "# old\n", mtime=OLDER_TS)
        for rel in junk_rel_paths:
            if Path(rel).name in (".DS_Store", "Thumbs.db"):
                _write_text(self.cc_dir / "demo-skill" / "sub" / rel, "dst-junk", mtime=OLDER_TS)
            else:
                _write_text(self.cc_dir / "demo-skill" / f"dst-{Path(rel).name}", "dst-junk", mtime=OLDER_TS)
        _write_text(self.cc_dir / "demo-skill" / "__pycache__" / "dst.pyc", "dst-junk", mtime=OLDER_TS)

        proc = self._run_sync("demo-skill")

        self.assertEqual(proc.returncode, 0, msg=self._output(proc))
        self.assertNotIn("ONLY_IN_TARGET", self._output(proc))
        # Ensure source junk was not copied
        self.assertGreater(len(junk_rel_paths), 0)
        for rel in junk_rel_paths:
            self.assertFalse((self.cc_dir / "demo-skill" / rel).exists(), msg=f"junk leaked: {rel}")

    # 15. Target path with spaces works end-to-end
    def test_15_target_path_with_spaces_supported(self) -> None:
        self.assertIn(" ", str(self.cc_dir))
        target_file = _write_text(
            self.cc_dir / "demo-skill" / "SKILL.md",
            "# old spaced\n",
            mtime=OLDER_TS,
        )

        proc = self._run_sync("demo-skill")

        self.assertEqual(proc.returncode, 0, msg=self._output(proc))
        self.assertEqual(target_file.read_text(encoding="utf-8"), "# demo-skill v1\n")

    # 16. --all checks check_skills.py TARGET_NEWER protection
    def test_16_all_checks_check_skills_py_target_newer(self) -> None:
        _write_text(self.cc_dir / "demo-skill" / "SKILL.md", "# old\n", mtime=OLDER_TS)
        target_check = _write_text(
            self.cc_dir / "check_skills.py",
            "# target newer check_skills\n",
            mtime=NEWER_TS,
        )

        proc_blocked = self._run_sync("--all")
        self.assertEqual(proc_blocked.returncode, 2, msg=self._output(proc_blocked))
        self.assertIn("TARGET_NEWER", self._output(proc_blocked))
        self.assertIn("check_skills.py", self._output(proc_blocked))
        self.assertEqual(target_check.read_text(encoding="utf-8"), "# target newer check_skills\n")

        proc_forced = self._run_sync("--all", "--force-overwrite")
        self.assertEqual(proc_forced.returncode, 0, msg=self._output(proc_forced))
        self.assertEqual(target_check.read_text(encoding="utf-8"), "# src check_skills v1\n")

    # --- BLK-01: Baseline Fail-Closed 2x2 matrix ---
    def test_17_baseline_empty_env_skips_protection(self) -> None:
        _write_text(
            self.src_repo / "skills" / "demo-skill" / "scripts" / "core.py",
            "VALUE = 2\n",
            mtime=TOUCHED_TS,
        )
        self._commit_all("update core.py v2", commit_ts=TOUCHED_TS)
        _write_text(self.cc_dir / "demo-skill" / "SKILL.md", "# demo-skill v1\n", mtime=OLDER_TS)
        dst_script = _write_text(
            self.cc_dir / "demo-skill" / "scripts" / "core.py",
            "VALUE = 1\n",
            mtime=OLDER_TS,
        )

        proc = self._run_sync("demo-skill", baseline="")
        self.assertEqual(proc.returncode, 0, msg=self._output(proc))
        self.assertEqual(dst_script.read_text(encoding="utf-8"), "VALUE = 2\n")

    def test_18_baseline_explicit_missing_file_fail_closed(self) -> None:
        target_file = _write_text(
            self.cc_dir / "demo-skill" / "SKILL.md",
            "# target original\n",
            mtime=OLDER_TS,
        )
        missing_baseline = str(self.root / "does-not-exist-baseline.json")

        proc = self._run_sync(
            "--force-overwrite",
            "--allow-delete",
            "--create-missing",
            "demo-skill",
            baseline=missing_baseline,
        )
        self.assertEqual(proc.returncode, 2, msg=self._output(proc))
        self.assertIn("[BASELINE_ERROR]", self._output(proc))
        self.assertEqual(target_file.read_text(encoding="utf-8"), "# target original\n")

    def test_19_baseline_invalid_json_or_schema_fail_closed(self) -> None:
        target_file = _write_text(
            self.cc_dir / "demo-skill" / "SKILL.md",
            "# target original\n",
            mtime=OLDER_TS,
        )
        bad_payloads = [
            "{not valid json",
            "[]",
            json.dumps({"roots": "not-a-list", "files": {}}),
            json.dumps({"roots": [], "files": ["not-a-dict"]}),
        ]
        self.assertGreater(len(bad_payloads), 0)
        for idx, raw in enumerate(bad_payloads):
            self.baseline_path.write_text(raw, encoding="utf-8")
            proc = self._run_sync("--force-overwrite", "--allow-delete", "demo-skill")
            self.assertEqual(proc.returncode, 2, msg=f"case {idx}: {self._output(proc)}")
            self.assertIn("[BASELINE_ERROR]", self._output(proc), msg=f"case {idx}")
            self.assertEqual(target_file.read_text(encoding="utf-8"), "# target original\n")

    def test_20_dry_run_with_corrupt_or_missing_baseline_fail_closed(self) -> None:
        _write_text(self.cc_dir / "demo-skill" / "SKILL.md", "# target original\n", mtime=OLDER_TS)

        missing_baseline = str(self.root / "missing-for-dry-run.json")
        proc_missing = self._run_sync("--dry-run", "demo-skill", baseline=missing_baseline)
        self.assertEqual(proc_missing.returncode, 2, msg=self._output(proc_missing))
        self.assertIn("[BASELINE_ERROR]", self._output(proc_missing))

        self.baseline_path.write_text("{corrupt", encoding="utf-8")
        proc_corrupt = self._run_sync("--dry-run", "demo-skill")
        self.assertEqual(proc_corrupt.returncode, 2, msg=self._output(proc_corrupt))
        self.assertIn("[BASELINE_ERROR]", self._output(proc_corrupt))

    # --- BLK-02: Baseline protection across all write paths + Nit #4 ---
    def test_21_create_missing_blocked_if_new_file_in_baseline(self) -> None:
        _write_text(
            self.src_repo / "skills" / "demo-skill" / "scripts" / "new_core.py",
            "X = 1\n",
            mtime=BASE_TS,
        )
        self._commit_all("add new_core.py", commit_ts=NEWER_TS)
        target_dir = self.cc_dir / "demo-skill"
        target_script = target_dir / "scripts" / "new_core.py"
        self.assertFalse(target_dir.exists())

        # Case 21a: matched via files
        self._write_baseline(roots=[], files={str(target_script): "0" * 64})
        proc_files = self._run_sync("--create-missing", "demo-skill")
        self.assertEqual(proc_files.returncode, 2, msg=self._output(proc_files))
        self.assertIn("[BASELINE_PROTECTED]", self._output(proc_files))
        self.assertFalse(target_dir.exists())

        # Case 21b: matched via roots
        self._write_baseline(roots=[str(target_script.parent)], files={})
        proc_roots = self._run_sync("--create-missing", "demo-skill")
        self.assertEqual(proc_roots.returncode, 2, msg=self._output(proc_roots))
        self.assertIn("[BASELINE_PROTECTED]", self._output(proc_roots))
        self.assertFalse(target_dir.exists())

    def test_22_all_blocked_if_missing_check_skills_in_baseline(self) -> None:
        _write_text(self.cc_dir / "demo-skill" / "SKILL.md", "# old\n", mtime=OLDER_TS)
        dst_check = self.cc_dir / "check_skills.py"
        self.assertFalse(dst_check.exists())

        # Case 22a: matched via files
        self._write_baseline(roots=[], files={str(dst_check): "0" * 64})
        proc_files = self._run_sync("--all")
        self.assertEqual(proc_files.returncode, 2, msg=self._output(proc_files))
        self.assertIn("[BASELINE_PROTECTED]", self._output(proc_files))
        self.assertIn("check_skills.py", self._output(proc_files))
        self.assertFalse(dst_check.exists())

        # Case 22b: matched via roots
        self._write_baseline(roots=[str(self.cc_dir)], files={})
        proc_roots = self._run_sync("--all")
        self.assertEqual(proc_roots.returncode, 2, msg=self._output(proc_roots))
        self.assertIn("[BASELINE_PROTECTED]", self._output(proc_roots))
        self.assertFalse(dst_check.exists())

    def test_23_all_blocked_if_existing_check_skills_differs_in_baseline(self) -> None:
        _write_text(self.cc_dir / "demo-skill" / "SKILL.md", "# old\n", mtime=OLDER_TS)
        dst_check = _write_text(
            self.cc_dir / "check_skills.py",
            "# target baseline check_skills\n",
            mtime=OLDER_TS,
        )
        self._write_baseline(roots=[], files={str(dst_check): _sha256(dst_check)})

        proc = self._run_sync("--all", "--force-overwrite")
        self.assertEqual(proc.returncode, 2, msg=self._output(proc))
        self.assertIn("[BASELINE_PROTECTED]", self._output(proc))
        self.assertIn("check_skills.py", self._output(proc))
        self.assertEqual(dst_check.read_text(encoding="utf-8"), "# target baseline check_skills\n")

    def test_24_extra_script_under_baseline_blocked_without_allow_delete(self) -> None:
        _write_text(self.cc_dir / "demo-skill" / "SKILL.md", "# demo-skill v1\n", mtime=OLDER_TS)
        extra_script = _write_text(
            self.cc_dir / "demo-skill" / "scripts" / "extra.py",
            "# extra baseline script\n",
            mtime=OLDER_TS,
        )
        self._write_baseline(roots=[str(extra_script.parent)], files={})

        proc = self._run_sync("demo-skill")
        self.assertEqual(proc.returncode, 2, msg=self._output(proc))
        out = self._output(proc)
        self.assertIn("[BASELINE_PROTECTED]", out)
        self.assertIn("extra script under protected baseline path", out)
        self.assertTrue(extra_script.exists())

    # --- BLK-03: Shell argument & glob injection 2x2 matrix ---
    def test_25_empty_positional_arg_rejected(self) -> None:
        proc = self._run_sync("--dry-run", "")
        self.assertEqual(proc.returncode, 2, msg=self._output(proc))
        self.assertIn("invalid skill name", self._output(proc).lower())

    def test_26_trailing_empty_arg_rejected(self) -> None:
        _write_text(self.cc_dir / "demo-skill" / "SKILL.md", "# old\n", mtime=OLDER_TS)
        proc = self._run_sync("demo-skill", "")
        self.assertEqual(proc.returncode, 2, msg=self._output(proc))
        self.assertIn("invalid skill name", self._output(proc).lower())

    def test_27_glob_wildcard_args_rejected(self) -> None:
        _write_text(self.src_repo / "skills" / "ob-alpha" / "SKILL.md", "# a\n", mtime=BASE_TS)
        _write_text(self.src_repo / "skills" / "ob-beta" / "SKILL.md", "# b\n", mtime=BASE_TS)
        self._commit_all("add ob skills", commit_ts=NEWER_TS)
        for pattern in ("ob-*", "*", "demo?", "[a-z]*"):
            proc = self._run_sync("--dry-run", pattern)
            self.assertEqual(proc.returncode, 2, msg=f"pattern {pattern}: {self._output(proc)}")
            self.assertIn("invalid skill name", self._output(proc).lower(), msg=f"pattern {pattern}")

    def test_28_invalid_path_skill_names_rejected(self) -> None:
        for bad_name in (".", "..", "../foo", "a/b"):
            proc = self._run_sync("--dry-run", bad_name)
            self.assertEqual(proc.returncode, 2, msg=f"bad_name {bad_name}: {self._output(proc)}")
            self.assertIn("invalid skill name", self._output(proc).lower(), msg=f"bad_name {bad_name}")

    def test_29_all_mixed_with_skill_rejected(self) -> None:
        proc = self._run_sync("--all", "demo-skill")
        self.assertEqual(proc.returncode, 2, msg=self._output(proc))
        self.assertIn("cannot combine --all", self._output(proc).lower())


if __name__ == "__main__":
    unittest.main()
