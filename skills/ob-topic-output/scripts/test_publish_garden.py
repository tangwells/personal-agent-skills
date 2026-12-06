#!/usr/bin/env python3
"""Unit tests for publish_garden.py."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import publish_garden  # noqa: E402


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class PublishGardenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo_dir = self.root / "wells-digital-garden"
        (self.repo_dir / "source" / "_posts").mkdir(parents=True)
        (self.repo_dir / "blog.config.json").write_text(
            json.dumps(
                {
                    "repository": "tangwells/wells-digital-garden",
                    "branch": "main",
                    "siteUrl": "https://tangwells.github.io/wells-digital-garden",
                }
            ),
            encoding="utf-8",
        )
        self.vault_study = self.root / "05_Study"
        self.vault_study.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_parse_frontmatter_publish(self) -> None:
        n_true = self.vault_study / "S26Q1_001.md"
        n_true.write_text("---\n状态: 生长中\npublish: true\n---\n# Title\n", encoding="utf-8")
        n_false = self.vault_study / "S26Q1_002.md"
        n_false.write_text("---\n状态: 生长中\npublish: false\n---\n", encoding="utf-8")
        n_none = self.vault_study / "S26Q1_003.md"
        n_none.write_text("---\n状态: 雏形\n---\n", encoding="utf-8")
        n_nofm = self.vault_study / "S26Q1_004.md"
        n_nofm.write_text("# No frontmatter\n", encoding="utf-8")

        self.assertTrue(publish_garden.parse_frontmatter_publish(n_true))
        self.assertFalse(publish_garden.parse_frontmatter_publish(n_false))
        self.assertIsNone(publish_garden.parse_frontmatter_publish(n_none))
        self.assertIsNone(publish_garden.parse_frontmatter_publish(n_nofm))

    def test_skips_when_no_published_notes(self) -> None:
        note = self.vault_study / "S26Q1_001.md"
        note.write_text("---\n状态: 生长中\n---\n", encoding="utf-8")

        called = []

        def fake_run(*args, **kwargs):
            called.append(args)
            raise AssertionError("subprocess should not be called")

        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            run_fn=fake_run,
        )
        self.assertEqual(code, 0)
        self.assertEqual(payload["status"], "skipped")
        self.assertEqual(called, [])

    def test_runs_when_previously_exported_even_if_unpublished_now(self) -> None:
        note = self.vault_study / "S26Q1_001.md"
        note.write_text("---\n状态: 生长中\npublish: false\n---\n", encoding="utf-8")
        (self.repo_dir / "source" / "_posts" / "S26Q1_001.md").write_text("old", encoding="utf-8")

        def fake_run(cmd, **kwargs):
            if cmd[:2] == ["git", "rev-parse"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="aaa111\n", stderr="")
            if cmd == ["npm", "run", "publish"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="No published-note changes", stderr="")
            raise AssertionError(f"Unexpected cmd: {cmd}")

        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            run_fn=fake_run,
        )
        self.assertEqual(code, 0)
        self.assertEqual(payload["status"], "no_changes")

    def test_publish_failed_returns_error_and_retry_cmd(self) -> None:
        note = self.vault_study / "S26Q1_001.md"
        note.write_text("---\npublish: true\n---\n", encoding="utf-8")

        def fake_run(cmd, **kwargs):
            if cmd[:2] == ["git", "rev-parse"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="aaa111\n", stderr="")
            if cmd == ["npm", "run", "publish"]:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="fatal: push failed")
            raise AssertionError(f"Unexpected cmd: {cmd}")

        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            run_fn=fake_run,
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["status"], "publish_failed")
        self.assertEqual(payload["stage"], "npm_run_publish")
        self.assertIn("npm run publish", payload["retry_cmd"])

    def test_deployed_after_polling(self) -> None:
        note = self.vault_study / "S26Q1_001.md"
        note.write_text("---\npublish: true\n---\n", encoding="utf-8")
        rev_calls = {"n": 0}

        def fake_run(cmd, **kwargs):
            if cmd[:2] == ["git", "rev-parse"]:
                rev_calls["n"] += 1
                sha = "aaa111\n" if rev_calls["n"] == 1 else "bbb222\n"
                return subprocess.CompletedProcess(cmd, 0, stdout=sha, stderr="")
            if cmd == ["npm", "run", "publish"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="pushed", stderr="")
            raise AssertionError(f"Unexpected cmd: {cmd}")

        polls = {"n": 0}

        def fake_fetch(repo_slug, branch):
            polls["n"] += 1
            if polls["n"] == 1:
                return [
                    {
                        "id": 99,
                        "head_sha": "bbb222",
                        "path": ".github/workflows/pages.yml",
                        "status": "in_progress",
                        "conclusion": None,
                        "html_url": "https://github.com/tangwells/wells-digital-garden/actions/runs/99",
                    }
                ]
            return [
                {
                    "id": 99,
                    "head_sha": "bbb222",
                    "path": ".github/workflows/pages.yml",
                    "status": "completed",
                    "conclusion": "success",
                    "html_url": "https://github.com/tangwells/wells-digital-garden/actions/runs/99",
                }
            ]

        clock = FakeClock()
        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            timeout_sec=30,
            poll_interval=5,
            run_fn=fake_run,
            fetch_fn=fake_fetch,
            sleep_fn=clock.sleep,
            monotonic_fn=clock.monotonic,
        )
        self.assertEqual(code, 0)
        self.assertEqual(payload["status"], "deployed")
        self.assertEqual(payload["sha"], "bbb222")
        self.assertEqual(payload["run_id"], 99)

    def test_actions_failed_and_timeout(self) -> None:
        note = self.vault_study / "S26Q1_001.md"
        note.write_text("---\npublish: true\n---\n", encoding="utf-8")

        def make_run():
            rev_calls = {"n": 0}

            def fake_run(cmd, **kwargs):
                if cmd[:2] == ["git", "rev-parse"]:
                    rev_calls["n"] += 1
                    sha = "aaa111\n" if rev_calls["n"] == 1 else "ccc333\n"
                    return subprocess.CompletedProcess(cmd, 0, stdout=sha, stderr="")
                return subprocess.CompletedProcess(cmd, 0, stdout="pushed", stderr="")

            return fake_run

        clock1 = FakeClock()
        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            run_fn=make_run(),
            fetch_fn=lambda *_: [
                {
                    "id": 100,
                    "head_sha": "ccc333",
                    "path": ".github/workflows/pages.yml",
                    "status": "completed",
                    "conclusion": "failure",
                    "html_url": "https://github.com/tangwells/wells-digital-garden/actions/runs/100",
                }
            ],
            sleep_fn=clock1.sleep,
            monotonic_fn=clock1.monotonic,
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["status"], "actions_failed")
        self.assertEqual(payload["conclusion"], "failure")

        clock2 = FakeClock()
        code2, payload2 = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            timeout_sec=10,
            poll_interval=5,
            run_fn=make_run(),
            fetch_fn=lambda *_: [],
            sleep_fn=clock2.sleep,
            monotonic_fn=clock2.monotonic,
        )
        self.assertEqual(code2, 1)
        self.assertEqual(payload2["status"], "actions_timeout")

    def test_actions_failed_includes_job_and_step_diagnostics(self) -> None:
        note = self.vault_study / "S26Q1_001.md"
        note.write_text("---\npublish: true\n---\n", encoding="utf-8")

        rev_calls = {"n": 0}

        def fake_run(cmd, **kwargs):
            if cmd[:2] == ["git", "rev-parse"]:
                rev_calls["n"] += 1
                sha = "aaa111\n" if rev_calls["n"] == 1 else "ddd444\n"
                return subprocess.CompletedProcess(cmd, 0, stdout=sha, stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="pushed", stderr="")

        fake_jobs = [
            {
                "name": "build",
                "status": "completed",
                "conclusion": "success",
                "steps": [{"number": 1, "name": "Check and build", "conclusion": "success"}],
            },
            {
                "name": "deploy",
                "status": "completed",
                "conclusion": "success",
                "steps": [{"number": 1, "name": "Deploy to GitHub Pages", "conclusion": "success"}],
            },
            {
                "name": "smoke",
                "status": "completed",
                "conclusion": "failure",
                "steps": [
                    {"number": 1, "name": "Checkout", "conclusion": "success"},
                    {"number": 2, "name": "Verify deployed pages", "conclusion": "failure"},
                ],
            },
        ]

        clock = FakeClock()
        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            run_fn=fake_run,
            fetch_fn=lambda *_: [
                {
                    "id": 101,
                    "head_sha": "ddd444",
                    "path": ".github/workflows/pages.yml",
                    "status": "completed",
                    "conclusion": "failure",
                    "html_url": "https://github.com/tangwells/wells-digital-garden/actions/runs/101",
                }
            ],
            fetch_jobs_fn=lambda slug, rid: fake_jobs,
            sleep_fn=clock.sleep,
            monotonic_fn=clock.monotonic,
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["status"], "actions_failed")
        self.assertEqual(len(payload["jobs"]), 3)
        self.assertEqual(len(payload["failed_jobs"]), 1)
        self.assertEqual(payload["failed_jobs"][0]["name"], "smoke")
        self.assertEqual(payload["failed_jobs"][0]["failed_steps"], ["Verify deployed pages"])


if __name__ == "__main__":
    unittest.main()
