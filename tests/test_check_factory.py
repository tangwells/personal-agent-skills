from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CHECK_SCRIPT = REPO_ROOT / "scripts" / "check.sh"
CHECK_SKILLS = REPO_ROOT / "check_skills.py"

CHECK_STUB = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["CALL_LOG"], "a", encoding="utf-8") as stream:
    stream.write(json.dumps({"kind": "core", "args": sys.argv[1:], "tz": os.environ.get("TZ")}) + "\\n")
print("raw core stdout")
print("raw core stderr", file=sys.stderr)
sys.exit(int(os.environ.get("CHECK_RC", "0")))
"""

UNIT_STUB = """import json, os, unittest
class Smoke(unittest.TestCase):
    def test_record(self):
        with open(os.environ["CALL_LOG"], "a", encoding="utf-8") as stream:
            stream.write(json.dumps({"kind": "unit", "name": os.path.basename(__file__)}) + "\\n")
if __name__ == "__main__":
    unittest.main()
"""

QUIET_STUB = """#!/usr/bin/env bash
set -uo pipefail
printf '%s\\n' wrapped >> "$QUIET_LOG"
out=$("$@" 2>&1) || {
  status=$?
  printf '%s\\n' "$out" >&2
  exit "$status"
}
"""

TOKEN_STUB = """#!/usr/bin/env python3
import json, os, subprocess, sys
args = sys.argv[1:]
repo = args[args.index("--repo") + 1]
record = {"args": args, "git_index": os.environ.get("GIT_INDEX_FILE", ""), "changes": []}
if "--base" in args:
    base = args[args.index("--base") + 1]
    head = args[args.index("--head") + 1]
    raw = subprocess.check_output(
        ["git", "-C", repo, "diff", "--name-status", "--no-renames", "-z", base, head],
        env=os.environ,
        timeout=15,
    )
elif "--staged" in args:
    raw = subprocess.check_output(
        ["git", "-C", repo, "diff", "--cached", "--name-status", "--no-renames", "-z"],
        env=os.environ,
        timeout=15,
    )
else:
    raw = b""
if raw:
    fields = raw.decode("utf-8").split("\\0")
    record["changes"] = [[fields[i], fields[i + 1]] for i in range(0, len(fields) - 1, 2)]
with open(os.environ["TOKEN_LOG"], "a", encoding="utf-8") as stream:
    stream.write(json.dumps(record) + "\\n")
status = int(os.environ.get("TOKEN_RC", "0"))
if status:
    print("token failure details", file=sys.stderr)
sys.exit(status)
"""


class CheckFactoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="check-factory-"))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.root = self.base / "repo"
        self.root.mkdir()
        self.script = self.root / "scripts" / "check.sh"
        self.script.parent.mkdir(parents=True)
        shutil.copy2(CHECK_SCRIPT, self.script)
        self.home = self.base / "home"
        self.tools = self.home / ".config" / "engineering-qa"
        self.tools.mkdir(parents=True)
        self.call_log = self.base / "calls.jsonl"
        self.token_log = self.base / "tokens.jsonl"
        self.quiet_log = self.base / "quiet.log"
        self._write(self.root / "check_skills.py", CHECK_STUB)
        self._write(self.root / "test_check_skills.py", UNIT_STUB)
        self._write(self.root / "tests" / "test_team_rules_ssot.py", UNIT_STUB)
        self._write(
            self.root / "tests" / "test_lean_audit_and_review_template.py", UNIT_STUB
        )
        self._write(self.root / "tests" / "test_check_factory.py", UNIT_STUB)

    @staticmethod
    def _write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def _env(self, **extra: str) -> dict[str, str]:
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("GIT_") and not k.startswith("ENG_")
        }
        env.pop("TZ", None)
        env.update(
            {
                "HOME": str(self.home),
                "CALL_LOG": str(self.call_log),
                "TOKEN_LOG": str(self.token_log),
                "QUIET_LOG": str(self.quiet_log),
                "ENG_SANDBOX_ACTIVE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
        )
        env.update(extra)
        return env

    def _install_quiet(self) -> None:
        self._write(self.tools / "quiet.sh", QUIET_STUB)

    def _install_tokens(self) -> None:
        self._write(self.tools / "eng_max_file_tokens.py", TOKEN_STUB)

    def _run(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(self.script), *args],
            cwd=self.root,
            env=self._env(**env),
            capture_output=True,
            text=True,
            timeout=15,
        )

    def _records(self, path: Path) -> list[dict]:
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    @staticmethod
    def _clean_git_env() -> dict[str, str]:
        return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

    def _git_repo(self) -> None:
        env = self._clean_git_env()
        commands = [
            ("init", "-q", "-b", "main"),
            ("config", "user.name", "Check Factory Test"),
            ("config", "user.email", "factory@example.invalid"),
        ]
        for args in commands:
            result = subprocess.run(["git", "-C", str(self.root), *args], env=env, capture_output=True, text=True, timeout=15)
            if result.returncode:
                self.fail(result.stderr)

    def _git(self, *args: str) -> str:
        result = subprocess.run(["git", "-C", str(self.root), *args], env=self._clean_git_env(), capture_output=True, text=True, check=True, timeout=15)
        return result.stdout.strip()

    def _commit(self, name: str, content: str) -> None:
        self._write(self.root / name, content)
        self._git("add", "--", name)
        self._git("-c", "commit.gpgsign=false", "commit", "--no-verify", "-qm", name)

    def _seed_repo(self) -> None:
        self._git_repo()
        self._git("add", "-A")
        self._git("-c", "commit.gpgsign=false", "commit", "--no-verify", "-qm", "test fixtures")

    def test_fast_runs_one_local_core_and_prints_one_summary(self) -> None:
        self._install_quiet()

        result = self._run("--fast")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["[OK] check_skills.py --ci --skip-tests"])
        self.assertEqual(result.stderr, "")
        self.assertEqual(
            self._records(self.call_log),
            [{"kind": "core", "args": ["--ci", "--skip-tests"], "tz": None}],
        )
        self.assertEqual(len(self.quiet_log.read_text(encoding="utf-8").splitlines()), 1)

    def test_fast_core_cli_skips_nested_unit_suites(self) -> None:
        env = self._env()
        result = subprocess.run(
            [sys.executable, str(CHECK_SKILLS), "--ci", "--skip-tests"],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("tests=0 passed", result.stdout)

        neg_repo = self.base / "neg_repo"
        neg_repo.mkdir()
        neg_cli = neg_repo / "check_skills.py"
        shutil.copy2(CHECK_SKILLS, neg_cli)
        broken_py = neg_repo / "ob-demo" / "scripts" / "broken.py"
        self._write(broken_py, "def broken(:\n")
        neg = subprocess.run(
            [sys.executable, str(neg_cli), "--ci", "--skip-tests"],
            cwd=neg_repo, env=env, capture_output=True, text=True, timeout=15,
        )
        self.assertNotEqual(neg.returncode, 0, neg.stdout + neg.stderr)
        self.assertIn("syntax_errors=1", neg.stdout)
        self.assertIn("broken.py", neg.stdout + neg.stderr)
        self._write(broken_py, "def ok():\n    return 1\n")
        fixed = subprocess.run(
            [sys.executable, str(neg_cli), "--ci", "--skip-tests"],
            cwd=neg_repo, env=env, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(fixed.returncode, 0, fixed.stdout + fixed.stderr)
        self.assertIn("syntax_errors=0", fixed.stdout)

    def test_full_keeps_all_timezones_and_unit_suites_quietly(self) -> None:
        self._install_quiet()

        result = self._run()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            [
                "[OK] check_skills.py --ci (local TZ)",
                "[OK] check_skills.py --ci (TZ=UTC)",
                "[OK] check_skills.py --ci (TZ=America/New_York)",
                "[OK] unittest test_check_skills.py",
                "[OK] unittest tests/test_team_rules_ssot.py",
                "[OK] unittest tests/test_lean_audit_and_review_template.py",
                "[OK] unittest tests/test_check_factory.py",
            ],
        )
        records = self._records(self.call_log)
        core = [item for item in records if item["kind"] == "core"]
        unit = [item for item in records if item["kind"] == "unit"]
        self.assertEqual([item["tz"] for item in core], [None, "UTC", "America/New_York"])
        self.assertTrue(all("--skip-tests" not in item["args"] for item in core))
        self.assertEqual(sorted(item["name"] for item in unit), [
            "test_check_factory.py",
            "test_check_skills.py",
            "test_lean_audit_and_review_template.py",
            "test_team_rules_ssot.py",
        ])
        self.assertEqual(len(self.quiet_log.read_text(encoding="utf-8").splitlines()), 7)

    def test_quiet_failure_replays_output_and_preserves_status(self) -> None:
        self._install_quiet()

        result = self._run("--fast", CHECK_RC="7")

        self.assertEqual(result.returncode, 7)
        self.assertEqual(result.stdout, "")
        self.assertIn("raw core stdout", result.stderr)
        self.assertIn("raw core stderr", result.stderr)
        self.assertNotIn("[OK]", result.stdout)
        self.assertEqual(len(self.quiet_log.read_text(encoding="utf-8").splitlines()), 1)

    def test_invalid_arguments_fail_closed_before_running_checks(self) -> None:
        for args in (("",), ("", "--unknown"), ("--unknown",), ("--fast", "extra")):
            with self.subTest(args=args):
                result = self._run(*args, **{"ENG_SANDBOX_BIN": str(self.root / "missing")})
                self.assertEqual(result.returncode, 2)
                self.assertIn("usage:", result.stderr.lower())
                self.assertEqual(self._records(self.call_log), [])

    def test_token_check_uses_origin_main_and_includes_worktree_changes(self) -> None:
        self._seed_repo()
        self._commit("base.txt", "base\n")
        self._git("update-ref", "refs/remotes/origin/main", "HEAD")
        self._commit("committed.txt", "committed change\n")
        self._write(self.root / "working.txt", "working change\n")
        self._install_quiet()
        self._install_tokens()

        result = self._run("--fast")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            [
                "[OK] check_skills.py --ci --skip-tests",
                "[OK] file token budget (auto)",
            ],
        )
        budget = self._records(self.token_log)[0]
        self.assertEqual(budget["args"][-2:], ["--mode", "auto"])
        self.assertIn("--base", budget["args"])
        self.assertIn("--head", budget["args"])
        self.assertNotIn("--staged", budget["args"])
        self.assertEqual(budget["changes"], [
            ["A", "committed.txt"],
            ["A", "working.txt"],
        ])
        self.assertNotEqual(budget["git_index"], str(self.root / ".git" / "index"))
        self.assertEqual(len(self.quiet_log.read_text(encoding="utf-8").splitlines()), 2)

    def test_token_check_works_from_linked_worktree(self) -> None:
        self._seed_repo()
        linked = self.base / "linked"
        self._git("worktree", "add", "-q", "-b", "linked-check", str(linked))
        self._write(linked / "working.txt", "linked change\n")
        self._install_tokens()

        result = subprocess.run(
            ["bash", str(linked / "scripts" / "check.sh"), "--fast"],
            cwd=linked,
            env=self._env(),
            capture_output=True,
            text=True,
            timeout=15,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        budget = self._records(self.token_log)[0]
        self.assertEqual(budget["changes"], [["A", "working.txt"]])

    def test_token_check_uses_merge_base_when_origin_main_leads(self) -> None:
        self._seed_repo()
        self._commit("legacy.txt", "legacy content\n")
        base_sha = self._git("rev-parse", "HEAD")
        self._git("checkout", "-qb", "upstream-main")
        self._git("rm", "-q", "legacy.txt")
        self._git("-c", "commit.gpgsign=false", "commit", "--no-verify", "-qm", "drop legacy")
        self._git("update-ref", "refs/remotes/origin/main", "HEAD")
        self._git("checkout", "-q", "main")
        self.assertEqual(self._git("rev-parse", "HEAD"), base_sha)
        self._write(self.root / "working.txt", "working change\n")
        self._install_tokens()

        result = self._run("--fast")

        self.assertEqual(result.returncode, 0, result.stderr)
        budget = self._records(self.token_log)[0]
        self.assertEqual(budget["changes"], [["A", "working.txt"]])

    def test_token_check_falls_back_to_head_workspace_when_origin_is_absent(self) -> None:
        self._seed_repo()
        self._commit("base.txt", "base\n")
        self._commit("committed.txt", "committed\n")
        self._write(self.root / "working.txt", "working\n")
        self._install_tokens()

        result = self._run("--fast")

        self.assertEqual(result.returncode, 0, result.stderr)
        budget = self._records(self.token_log)[0]
        self.assertEqual(budget["changes"], [["A", "working.txt"]])

    def test_missing_token_tool_degrades_and_token_failure_is_not_hidden(self) -> None:
        self._install_quiet()
        missing = self._run("--fast")
        self.assertEqual(missing.returncode, 0, missing.stderr)
        self.assertEqual(self._records(self.token_log), [])
        self._seed_repo()
        self._install_tokens()

        failed = self._run("--fast", TOKEN_RC="9")

        self.assertEqual(failed.returncode, 9)
        self.assertIn("token failure details", failed.stderr)
        self.assertEqual(failed.stdout.splitlines(), ["[OK] check_skills.py --ci --skip-tests"])

    def test_token_check_ignores_inherited_git_env(self) -> None:
        self._seed_repo()
        self._write(self.root / "working.txt", "working\n")
        self._install_tokens()
        result = self._run("--fast", GIT_DIR="/tmp/fake-git-dir", GIT_WORK_TREE="/tmp/fake-wt")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self._records(self.token_log)[0]["changes"], [["A", "working.txt"]])

    def test_missing_quiet_tool_falls_back_to_direct_execution(self) -> None:
        result = self._run("--fast")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("raw core stdout", result.stdout)
        self.assertIn("raw core stderr", result.stderr)
        self.assertIn("[OK] check_skills.py --ci --skip-tests", result.stdout)


if __name__ == "__main__":
    unittest.main()
