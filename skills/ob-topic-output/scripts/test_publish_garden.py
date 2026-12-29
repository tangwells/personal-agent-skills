#!/usr/bin/env python3
"""Unit tests for publish_garden.py."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import publish_garden  # noqa: E402

_KNOWLEDGE_QA_DIR = str(Path.home() / ".config" / "knowledge-qa")
if _KNOWLEDGE_QA_DIR not in sys.path:
    sys.path.insert(0, _KNOWLEDGE_QA_DIR)
import qa_sign  # noqa: E402
import qa_verify  # noqa: E402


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

        # Isolated QA keys, ledger, and redact terms
        self.qa_dir = self.root / "qa"
        self.state_dir = self.qa_dir / "state"
        self.key_path = self.qa_dir / "keys" / "qa_ed25519"
        self.allowed_signers = self.qa_dir / "allowed_signers"
        self.redact_terms = self.qa_dir / "public-redact-terms.json"
        self.verdict_dir = self.qa_dir / "verdicts"
        self.verdict_dir.mkdir(parents=True)
        qa_sign.init_key(self.key_path, self.allowed_signers)
        self.redact_terms.write_text(
            json.dumps(
                {
                    "companyNames": ["SecretCorp"],
                    "lineCodes": [],
                    "customerNames": [],
                    "internalProjectIds": [],
                    "customRegexes": [],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self._old_env = {
            k: os.environ.get(k)
            for k in (
                "KNOWLEDGE_QA_STATE_DIR",
                "KNOWLEDGE_QA_ALLOWED_SIGNERS",
                "KNOWLEDGE_QA_REDACT_TERMS",
            )
        }
        os.environ["KNOWLEDGE_QA_STATE_DIR"] = str(self.state_dir)
        os.environ["KNOWLEDGE_QA_ALLOWED_SIGNERS"] = str(self.allowed_signers)
        os.environ["KNOWLEDGE_QA_REDACT_TERMS"] = str(self.redact_terms)

    def tearDown(self) -> None:
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def _sign_for(
        self,
        note_path: Path,
        *,
        stage: str = "garden_publish",
        public_redaction_checked: bool = True,
        ticket_id: str = "QA-PUB-1",
    ) -> Path:
        sha = qa_verify.compute_file_sha256(note_path)
        vp = self.verdict_dir / f"{note_path.stem}.qa-verdict.json"
        payload = {
            "schemaVersion": 1,
            "ticketId": ticket_id,
            "stage": stage,
            "artifactSha256": sha,
            "sourceEvidenceSha256": "0" * 64,
            "verdict": "PASS",
            "round": 1,
            "reviewerBot": "qa-inspector",
            "reviewerModel": "gemini-neon-high",
            "redFlags": [],
            "blockingIssues": [],
            "publicRedactionChecked": public_redaction_checked,
        }
        vp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        res = qa_sign.sign_verdict(vp, self.key_path, ledger_dir=self.state_dir)
        self.assertTrue(res["ok"], res)
        return vp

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

        vp = self._sign_for(note)
        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            qa_verdicts=[str(vp)],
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

        vp = self._sign_for(note)
        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            qa_verdicts=[str(vp)],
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

        vp = self._sign_for(note)
        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            qa_verdicts=[str(vp)],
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

        vp = self._sign_for(note, stage="topic_output")
        clock = FakeClock()
        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            timeout_sec=30,
            poll_interval=5,
            qa_verdicts=[str(vp)],
            run_fn=fake_run,
            fetch_fn=fake_fetch,
            sleep_fn=clock.sleep,
            monotonic_fn=clock.monotonic,
        )
        self.assertEqual(code, 0)
        self.assertEqual(payload["status"], "deployed")
        self.assertEqual(payload["sha"], "bbb222")
        self.assertEqual(payload["run_id"], 99)
        events_file = self.state_dir / "write-events.jsonl"
        self.assertTrue(events_file.is_file())
        events = [json.loads(ln) for ln in events_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["stage"], "garden_publish")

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

        vp = self._sign_for(note)
        clock1 = FakeClock()
        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            qa_verdicts=[str(vp)],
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
            qa_verdicts=[str(vp)],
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

        vp = self._sign_for(note)
        clock = FakeClock()
        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            qa_verdicts=[str(vp)],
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

    def test_blocks_on_redaction_hit_missing_verdict_unchecked_and_tampered_sig(self) -> None:
        # 1. Public redaction hit
        note_sec = self.vault_study / "S26Q1_090.md"
        note_sec.write_text("---\npublish: true\n---\nLeak SecretCorp here.\n", encoding="utf-8")
        vp_sec = self._sign_for(note_sec)
        called = []

        def forbid_run(*args, **kwargs):
            called.append(args)
            raise AssertionError("npm run publish must not execute when blocked")

        c1, p1 = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note_sec],
            qa_verdicts=[str(vp_sec)],
            run_fn=forbid_run,
        )
        self.assertEqual(c1, 2)
        self.assertEqual(p1["code"], "PUBLIC_REDACTION_BLOCKED")
        self.assertEqual(called, [])

        # 2. Missing verdict
        note_ok = self.vault_study / "S26Q1_091.md"
        note_ok.write_text("---\npublish: true\n---\nClean text.\n", encoding="utf-8")
        c2, p2 = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note_ok],
            qa_verdicts=[],
            run_fn=forbid_run,
        )
        self.assertEqual(c2, 2)
        self.assertEqual(p2["code"], "QA_VERDICT_REQUIRED")

        # 3. publicRedactionChecked=False
        vp_unchecked = self._sign_for(note_ok, public_redaction_checked=False, ticket_id="QA-UNCHK")
        c3, p3 = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note_ok],
            qa_verdicts=[str(vp_unchecked)],
            run_fn=forbid_run,
        )
        self.assertEqual(c3, 2)
        self.assertEqual(p3["code"], "PUBLIC_REDACTION_UNCHECKED")

        # 4. Tampered signature
        vp_ok = self._sign_for(note_ok, ticket_id="QA-TAMPER")
        data = json.loads(vp_ok.read_text(encoding="utf-8"))
        data["ticketId"] = "QA-FORGED"
        vp_ok.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        c4, p4 = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note_ok],
            qa_verdicts=[str(vp_ok)],
            run_fn=forbid_run,
        )
        self.assertEqual(c4, 2)
        self.assertEqual(p4["code"], "SIGNATURE_INVALID")

    def test_job_id_passed_through_on_no_changes_and_deployed(self) -> None:
        note = self.vault_study / "S26Q1_092.md"
        note.write_text("---\npublish: true\n---\nClean publish text.\n", encoding="utf-8")
        vp = self._sign_for(note, ticket_id="QA-PUB-JOB")

        # 1. no_changes with job_id
        def fake_run_no_change(cmd, **kwargs):
            if cmd[:2] == ["git", "rev-parse"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="aaa111\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="no changes", stderr="")

        c1, p1 = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            qa_verdicts=[str(vp)],
            job_id="KJ-20261227-pub001",
            run_fn=fake_run_no_change,
        )
        self.assertEqual(c1, 0)
        self.assertEqual(p1["status"], "no_changes")

        # 2. deployed with job_id
        rev_calls = {"n": 0}

        def fake_run_deploy(cmd, **kwargs):
            if cmd[:2] == ["git", "rev-parse"]:
                rev_calls["n"] += 1
                sha = "aaa111\n" if rev_calls["n"] == 1 else "eee555\n"
                return subprocess.CompletedProcess(cmd, 0, stdout=sha, stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="pushed", stderr="")

        clock = FakeClock()
        c2, p2 = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            qa_verdicts=[str(vp)],
            job_id="KJ-20261227-pub002",
            run_fn=fake_run_deploy,
            fetch_fn=lambda *_: [
                {
                    "id": 102,
                    "head_sha": "eee555",
                    "path": ".github/workflows/pages.yml",
                    "status": "completed",
                    "conclusion": "success",
                    "html_url": "https://github.com/tangwells/wells-digital-garden/actions/runs/102",
                }
            ],
            sleep_fn=clock.sleep,
            monotonic_fn=clock.monotonic,
        )
        self.assertEqual(c2, 0)
        self.assertEqual(p2["status"], "deployed")

        # 3. Omitted job_id preserves backward compatibility
        c3, p3 = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            qa_verdicts=[str(vp)],
            run_fn=fake_run_no_change,
        )
        self.assertEqual(c3, 0)
        self.assertEqual(p3["status"], "no_changes")

        events_file = self.state_dir / "write-events.jsonl"
        events = [json.loads(ln) for ln in events_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(events), 3)
        self.assertEqual(events[0]["jobId"], "KJ-20261227-pub001")
        self.assertEqual(events[1]["jobId"], "KJ-20261227-pub002")
        self.assertNotIn("jobId", events[2])

    def test_cli_job_id_flag_passthrough(self) -> None:
        note = self.vault_study / "S26Q1_093.md"
        note.write_text("---\npublish: true\n---\nCLI flag test.\n", encoding="utf-8")
        vp = self._sign_for(note, ticket_id="QA-PUB-CLI")
        from unittest.mock import patch

        def fake_run(cmd, **kwargs):
            if cmd[:2] == ["git", "rev-parse"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="fff666\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="no changes", stderr="")

        orig_pub = publish_garden.publish_and_verify

        def wrapped_pub(*args, **kwargs):
            kwargs["run_fn"] = fake_run
            return orig_pub(*args, **kwargs)

        with patch.object(publish_garden, "publish_and_verify", side_effect=wrapped_pub):
            import io
            from contextlib import redirect_stdout

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = publish_garden.main(
                    [
                        "--repo-dir",
                        str(self.repo_dir),
                        "--notes",
                        str(note),
                        "--qa-verdict",
                        str(vp),
                        "--job-id",
                        "KJ-20261227-cli999",
                    ]
                )
        self.assertEqual(rc, 0, msg=buf.getvalue())
        events_file = self.state_dir / "write-events.jsonl"
        events = [json.loads(ln) for ln in events_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["jobId"], "KJ-20261227-cli999")

    def test_sets_and_cleans_garden_publish_proof_env(self) -> None:
        note = self.vault_study / "S26Q4_060.md"
        note.write_text("---\npublish: true\n---\nProof bridge test.\n", encoding="utf-8")
        vp = self._sign_for(note, stage="garden_publish", ticket_id="QA-PUB-PROOF")
        expected_sha = qa_verify.compute_file_sha256(note)

        # Case 1: originally unset, succeeds
        os.environ.pop("ENG_QA_GARDEN_PUBLISH_PROOF", None)
        observed: dict = {}

        def fake_run_ok(cmd, **kwargs):
            if cmd[:2] == ["git", "rev-parse"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="aaa111\n", stderr="")
            if cmd == ["npm", "run", "publish"]:
                proof_env = os.environ.get("ENG_QA_GARDEN_PUBLISH_PROOF")
                observed["proof_path"] = proof_env
                if proof_env:
                    p = Path(proof_env)
                    observed["exists"] = p.is_file()
                    observed["mode"] = p.stat().st_mode & 0o777
                    observed["data"] = json.loads(p.read_text(encoding="utf-8"))
                return subprocess.CompletedProcess(cmd, 0, stdout="no changes", stderr="")
            raise AssertionError(f"Unexpected cmd: {cmd}")

        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            qa_verdicts=[str(vp)],
            run_fn=fake_run_ok,
        )
        self.assertEqual(code, 0)
        self.assertEqual(payload["status"], "no_changes")
        self.assertTrue(observed.get("exists"))
        self.assertEqual(observed.get("mode"), 0o600)
        data = observed["data"]
        self.assertEqual(data["schemaVersion"], 1)
        self.assertEqual(len(data["verdicts"]), 1)
        entry = data["verdicts"][0]
        self.assertEqual(entry["notePath"], str(note))
        self.assertEqual(entry["verdictPath"], str(vp.resolve()))
        self.assertEqual(entry["sigPath"], str(Path(str(vp) + ".sig").resolve()))
        self.assertEqual(entry["artifactSha256"], expected_sha)
        self.assertEqual(entry["ticketId"], "QA-PUB-PROOF")
        self.assertEqual(entry["stage"], "garden_publish")
        self.assertNotIn("ENG_QA_GARDEN_PUBLISH_PROOF", os.environ)
        self.assertFalse(Path(observed["proof_path"]).exists())

        # Case 2: originally set, publish fails -> restores prior env & deletes temp file
        os.environ["ENG_QA_GARDEN_PUBLISH_PROOF"] = "/tmp/prior-proof-sentinel.json"
        observed2: dict = {}

        def fake_run_fail(cmd, **kwargs):
            if cmd[:2] == ["git", "rev-parse"]:
                return subprocess.CompletedProcess(cmd, 0, stdout="aaa111\n", stderr="")
            if cmd == ["npm", "run", "publish"]:
                observed2["proof_path"] = os.environ.get("ENG_QA_GARDEN_PUBLISH_PROOF")
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")
            raise AssertionError(f"Unexpected cmd: {cmd}")

        try:
            code2, _ = publish_garden.publish_and_verify(
                repo_dir=self.repo_dir,
                note_paths=[note],
                qa_verdicts=[str(vp)],
                run_fn=fake_run_fail,
            )
            self.assertEqual(code2, 1)
            self.assertEqual(
                os.environ.get("ENG_QA_GARDEN_PUBLISH_PROOF"),
                "/tmp/prior-proof-sentinel.json",
            )
            self.assertFalse(Path(observed2["proof_path"]).exists())
        finally:
            os.environ.pop("ENG_QA_GARDEN_PUBLISH_PROOF", None)

    def test_get_git_head_passes_timeout_and_handles_timeout_expired(self) -> None:
        note = self.vault_study / "S26Q4_061.md"
        note.write_text("---\npublish: true\n---\nTimeout git test.\n", encoding="utf-8")
        vp = self._sign_for(note, stage="garden_publish", ticket_id="QA-PUB-TO-GIT")
        seen_timeouts = []

        def fake_run_timeout(cmd, **kwargs):
            seen_timeouts.append(kwargs.get("timeout"))
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs.get("timeout") or 0)

        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            qa_verdicts=[str(vp)],
            run_fn=fake_run_timeout,
        )
        self.assertEqual(len(seen_timeouts), 1)
        self.assertIsInstance(seen_timeouts[0], int)
        self.assertGreater(seen_timeouts[0], 0)
        self.assertEqual(code, 1)
        self.assertEqual(payload["status"], "publish_failed")
        self.assertEqual(payload["stage"], "git_rev_parse_before")
        self.assertIn("timed out", payload["error"].lower())

    def test_npm_publish_passes_timeout_and_cleans_proof_on_timeout(self) -> None:
        note = self.vault_study / "S26Q4_062.md"
        note.write_text("---\npublish: true\n---\nTimeout npm test.\n", encoding="utf-8")
        vp = self._sign_for(note, stage="garden_publish", ticket_id="QA-PUB-TO-NPM")
        os.environ.pop("ENG_QA_GARDEN_PUBLISH_PROOF", None)
        observed = {}

        def fake_run_timeout(cmd, **kwargs):
            if cmd[:2] == ["git", "rev-parse"]:
                observed["git_timeout"] = kwargs.get("timeout")
                return subprocess.CompletedProcess(cmd, 0, stdout="aaa111\n", stderr="")
            if cmd == ["npm", "run", "publish"]:
                observed["npm_timeout"] = kwargs.get("timeout")
                observed["proof_path"] = os.environ.get("ENG_QA_GARDEN_PUBLISH_PROOF")
                raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs.get("timeout") or 0)
            raise AssertionError(f"Unexpected cmd: {cmd}")

        code, payload = publish_garden.publish_and_verify(
            repo_dir=self.repo_dir,
            note_paths=[note],
            qa_verdicts=[str(vp)],
            run_fn=fake_run_timeout,
        )
        self.assertIsInstance(observed.get("git_timeout"), int)
        self.assertGreater(observed["git_timeout"], 0)
        self.assertIsInstance(observed.get("npm_timeout"), int)
        self.assertGreater(observed["npm_timeout"], 0)
        self.assertEqual(code, 1)
        self.assertEqual(payload["status"], "publish_failed")
        self.assertEqual(payload["stage"], "npm_run_publish")
        self.assertIn("timed out", payload["error_tail"].lower())
        self.assertNotIn("ENG_QA_GARDEN_PUBLISH_PROOF", os.environ)
        self.assertTrue(observed.get("proof_path"))
        self.assertFalse(Path(observed["proof_path"]).exists())


if __name__ == "__main__":
    unittest.main()
