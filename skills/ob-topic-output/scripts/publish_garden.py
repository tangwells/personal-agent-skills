#!/usr/bin/env python3
"""Publish Wells' digital garden and poll GitHub Actions until deployment finishes."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_KNOWLEDGE_QA_DIR = str(Path.home() / ".config" / "knowledge-qa")
if _KNOWLEDGE_QA_DIR not in sys.path:
    sys.path.insert(0, _KNOWLEDGE_QA_DIR)
import qa_verify  # noqa: E402

DEFAULT_REPO_DIR = str(Path.home() / "Developer" / "wells-digital-garden")
DEFAULT_REPO_SLUG = "tangwells/wells-digital-garden"
DEFAULT_BRANCH = "main"
DEFAULT_SITE_URL = "https://tangwells.github.io/wells-digital-garden"
WORKFLOW_PATH = ".github/workflows/pages.yml"
GIT_TIMEOUT_SEC = 30
PUBLISH_TIMEOUT_SEC = 300


def load_blog_config(repo_dir: Path) -> Dict[str, Any]:
    config_path = repo_dir / "blog.config.json"
    if not config_path.is_file():
        return {}
    try:
        return json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def parse_frontmatter_publish(note_path: Path) -> Optional[bool]:
    """Return True/False if `publish:` is set in YAML frontmatter, else None."""
    try:
        text = note_path.read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.match(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", text, flags=re.DOTALL)
    if not match:
        return None
    for line in match.group(1).splitlines():
        m = re.match(r"^\s*publish\s*:\s*(.+?)\s*$", line)
        if not m:
            continue
        val = m.group(1).strip().strip("\"'").lower()
        if val in ("true", "yes", "1"):
            return True
        if val in ("false", "no", "0"):
            return False
    return None


def note_has_exported_post(note_path: Path, repo_dir: Path) -> bool:
    """Check if the note already has an exported post in source/_posts/."""
    posts_dir = repo_dir / "source" / "_posts"
    if not posts_dir.is_dir():
        return False
    stem = note_path.stem
    if (posts_dir / f"{stem}.md").is_file():
        return True
    # Also check frontmatter source/noteId or slugged filenames just in case
    for post in posts_dir.glob("*.md"):
        if post.stem == stem:
            return True
    return False


def should_publish_notes(note_paths: Sequence[Path], repo_dir: Path) -> Tuple[bool, str]:
    """Determine whether any target note is published or was previously published."""
    if not note_paths:
        return True, "no_note_filter"
    for note in note_paths:
        if parse_frontmatter_publish(note) is True:
            return True, f"publish_true:{note.name}"
        if note_has_exported_post(note, repo_dir):
            return True, f"previously_published:{note.name}"
    return False, "no_published_notes"


def get_git_head(repo_dir: Path, run_fn: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> str:
    try:
        res = run_fn(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=False,
            timeout=GIT_TIMEOUT_SEC,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"git rev-parse HEAD timed out after {GIT_TIMEOUT_SEC}s") from exc
    if res.returncode != 0:
        raise RuntimeError(f"git rev-parse HEAD failed: {(res.stderr or res.stdout).strip()}")
    return res.stdout.strip()


def fetch_workflow_runs(
    repo_slug: str,
    branch: str,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> List[Dict[str, Any]]:
    url = f"https://api.github.com/repos/{repo_slug}/actions/runs?branch={branch}&per_page=10"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "wells-digital-garden-publisher",
        },
    )
    with opener(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("workflow_runs", [])


def fetch_workflow_jobs(
    repo_slug: str,
    run_id: int,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> List[Dict[str, Any]]:
    url = f"https://api.github.com/repos/{repo_slug}/actions/runs/{run_id}/jobs?per_page=30"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "wells-digital-garden-publisher",
        },
    )
    with opener(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("jobs", [])


def summarize_workflow_jobs(
    jobs: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    summaries: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    for job in jobs:
        failed_steps = [
            step.get("name") or f"step-{step.get('number')}"
            for step in (job.get("steps") or [])
            if step.get("conclusion") == "failure"
        ]
        summary = {
            "name": job.get("name") or "",
            "status": job.get("status"),
            "conclusion": job.get("conclusion"),
            "failed_steps": failed_steps,
        }
        summaries.append(summary)
        if failed_steps or summary["conclusion"] not in ("success", "skipped", None):
            failed.append(summary)
    return summaries, failed


def find_matching_run(runs: Sequence[Dict[str, Any]], sha: str) -> Optional[Dict[str, Any]]:
    for run in runs:
        if run.get("head_sha") != sha:
            continue
        path = run.get("path", "")
        if not path or path == WORKFLOW_PATH:
            return run
    return None


def poll_actions_run(
    repo_slug: str,
    branch: str,
    sha: str,
    timeout_sec: int = 240,
    poll_interval: int = 5,
    fetch_fn: Callable[[str, str], List[Dict[str, Any]]] = fetch_workflow_runs,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> Dict[str, Any]:
    deadline = monotonic_fn() + timeout_sec
    last_run: Optional[Dict[str, Any]] = None
    last_error: Optional[str] = None

    while True:
        try:
            runs = fetch_fn(repo_slug, branch)
            last_error = None
            run = find_matching_run(runs, sha)
            if run is not None:
                last_run = run
                if run.get("status") == "completed":
                    conclusion = run.get("conclusion")
                    return {
                        "completed": True,
                        "success": conclusion == "success",
                        "conclusion": conclusion,
                        "run_id": run.get("id"),
                        "html_url": run.get("html_url"),
                    }
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            last_error = str(exc)

        if monotonic_fn() >= deadline:
            return {
                "completed": False,
                "success": False,
                "timeout": True,
                "run_id": last_run.get("id") if last_run else None,
                "html_url": (
                    last_run.get("html_url")
                    if last_run and last_run.get("html_url")
                    else f"https://github.com/{repo_slug}/actions"
                ),
                "last_status": last_run.get("status") if last_run else None,
                "last_error": last_error,
            }

        sleep_fn(poll_interval)


def _match_verdict_for_note(
    note_path: Path,
    note_sha: str,
    qa_verdicts: Sequence[str],
    qa_sig: Optional[str],
    total_pub_notes: int,
) -> Tuple[Optional[Path], Optional[Path]]:
    """Locate matching (verdict_path, sig_path) for a published note."""
    if not qa_verdicts:
        return None, None
    stem = note_path.stem
    # 1. Single explicit file & single published note -> direct bind
    if len(qa_verdicts) == 1 and total_pub_notes == 1:
        vp = Path(qa_verdicts[0]).expanduser()
        if vp.is_file():
            sp = Path(qa_sig).expanduser() if qa_sig else None
            return vp, sp
    # 2. Scan directories by stem and files by artifactSha256
    candidates: List[Path] = []
    for raw in qa_verdicts:
        vp = Path(raw).expanduser()
        if vp.is_dir():
            for cand_name in (f"{stem}.qa-verdict.json", f"{stem}.verdict.json", f"{stem}.json"):
                cand = vp / cand_name
                if cand.is_file():
                    return cand, Path(str(cand) + ".sig")
            candidates.extend(sorted(vp.glob("*.json")))
        elif vp.is_file():
            candidates.append(vp)
    for cand in candidates:
        try:
            data = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and data.get("artifactSha256") == note_sha:
            sp = Path(qa_sig).expanduser() if (qa_sig and len(qa_verdicts) == 1) else None
            return cand, sp
    # 3. Fallback to first explicit file so verify_verdict emits exact mismatch code
    if len(qa_verdicts) == 1:
        vp = Path(qa_verdicts[0]).expanduser()
        if vp.is_file():
            sp = Path(qa_sig).expanduser() if qa_sig else None
            return vp, sp
    return None, None


def verify_publish_gates(
    note_paths: Sequence[Path],
    qa_verdicts: Sequence[str],
    qa_sig: Optional[str] = None,
) -> Tuple[Optional[Tuple[int, Dict[str, Any]]], List[Dict[str, Any]]]:
    """Run public redaction + Ed25519 verdict verification for all `publish: true` notes.

    Returns (error_tuple_or_None, verified_note_records).
    """
    pub_notes = [p for p in note_paths if p.is_file() and parse_frontmatter_publish(p) is True]
    if not pub_notes:
        return None, []

    verified: List[Dict[str, Any]] = []
    for note in pub_notes:
        raw_bytes = note.read_bytes()
        note_sha = qa_verify.compute_bytes_sha256(raw_bytes)
        note_text = raw_bytes.decode("utf-8")

        # 1. Public redaction check (zero hits required)
        rres = qa_verify.check_public_redaction(note_text)
        if not rres.get("ok"):
            code = str(rres.get("code") or "PUBLIC_REDACTION_BLOCKED")
            if rres.get("hits"):
                code = "PUBLIC_REDACTION_BLOCKED"
            return (
                2,
                {
                    "ok": False,
                    "status": "blocked",
                    "code": code,
                    "note": str(note),
                    "error": rres.get("error") or "public redaction terms matched",
                    "hits": rres.get("hits") or [],
                },
            ), []

        # 2. Ed25519 verdict check (stage in ("garden_publish", "topic_output"))
        vp, sp = _match_verdict_for_note(note, note_sha, qa_verdicts, qa_sig, len(pub_notes))
        if vp is None:
            return (
                2,
                {
                    "ok": False,
                    "status": "blocked",
                    "code": "QA_VERDICT_REQUIRED",
                    "note": str(note),
                    "error": f"missing --qa-verdict for published note: {note.name}",
                },
            ), []

        vres = qa_verify.verify_verdict(
            vp,
            sp,
            expected_stage="garden_publish",
            expected_artifact_sha256=note_sha,
            require_public_redaction=True,
        )
        if not vres.get("ok") and vres.get("code") == "STAGE_MISMATCH":
            vres = qa_verify.verify_verdict(
                vp,
                sp,
                expected_stage="topic_output",
                expected_artifact_sha256=note_sha,
                require_public_redaction=True,
            )
        if not vres.get("ok"):
            return (
                2,
                {
                    "ok": False,
                    "status": "blocked",
                    "code": str(vres.get("code") or "QA_VERDICT_INVALID"),
                    "note": str(note),
                    "error": vres.get("error") or "verdict verification failed",
                },
            ), []

        verified.append(
            {
                "note": str(note),
                "sha256": note_sha,
                "ticketId": vres.get("ticketId"),
                "stage": vres.get("stage"),
                "verdictPath": str(vp.resolve()),
                "sigPath": str((sp or Path(str(vp) + ".sig")).resolve()),
            }
        )

    return None, verified


def publish_and_verify(
    repo_dir: Path,
    note_paths: Sequence[Path],
    force: bool = False,
    timeout_sec: int = 240,
    poll_interval: int = 5,
    qa_verdicts: Sequence[str] = (),
    qa_sig: Optional[str] = None,
    job_id: Optional[str] = None,
    run_fn: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    fetch_fn: Callable[[str, str], List[Dict[str, Any]]] = fetch_workflow_runs,
    fetch_jobs_fn: Optional[Callable[[str, int], List[Dict[str, Any]]]] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> Tuple[int, Dict[str, Any]]:
    config = load_blog_config(repo_dir)
    repo_slug = config.get("repository") or DEFAULT_REPO_SLUG
    branch = config.get("branch") or DEFAULT_BRANCH
    site_url = (config.get("siteUrl") or DEFAULT_SITE_URL).rstrip("/") + "/"
    actions_url = f"https://github.com/{repo_slug}/actions"
    retry_cmd = f"cd {repo_dir} && npm run publish"

    if not force and note_paths:
        should_run, reason = should_publish_notes(note_paths, repo_dir)
        if not should_run:
            return 0, {
                "status": "skipped",
                "reason": reason,
                "site_url": site_url,
                "actions_url": actions_url,
            }

    # Pre-publish QA & public redaction hard gates for any `publish: true` notes
    gate_err, verified_notes = verify_publish_gates(note_paths, qa_verdicts, qa_sig)
    if gate_err is not None:
        return gate_err

    if not repo_dir.is_dir():
        return 1, {
            "status": "publish_failed",
            "stage": "precheck",
            "error": f"Repository directory not found: {repo_dir}",
            "retry_cmd": retry_cmd,
            "actions_url": actions_url,
        }

    try:
        before_sha = get_git_head(repo_dir, run_fn=run_fn)
    except RuntimeError as exc:
        return 1, {
            "status": "publish_failed",
            "stage": "git_rev_parse_before",
            "error": str(exc),
            "retry_cmd": retry_cmd,
            "actions_url": actions_url,
        }

    proof_tmp_dir: Optional[tempfile.TemporaryDirectory] = None
    had_proof_env = "ENG_QA_GARDEN_PUBLISH_PROOF" in os.environ
    old_proof_env = os.environ.get("ENG_QA_GARDEN_PUBLISH_PROOF")
    try:
        if verified_notes:
            proof_tmp_dir = tempfile.TemporaryDirectory(prefix="garden_pub_proof_")
            proof_path = Path(proof_tmp_dir.name) / "garden-publish-proof.json"
            proof_payload = {
                "schemaVersion": 1,
                "verdicts": [
                    {
                        "notePath": vn["note"],
                        "verdictPath": vn["verdictPath"],
                        "sigPath": vn["sigPath"],
                        "artifactSha256": vn["sha256"],
                        "ticketId": vn.get("ticketId"),
                        "stage": vn.get("stage"),
                    }
                    for vn in verified_notes
                ],
            }
            proof_bytes = json.dumps(proof_payload, ensure_ascii=False, indent=2).encode("utf-8")
            fd = os.open(str(proof_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(proof_bytes)
            os.chmod(proof_path, 0o600)
            os.environ["ENG_QA_GARDEN_PUBLISH_PROOF"] = str(proof_path)

        pub_res = run_fn(
            ["npm", "run", "publish"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=False,
            timeout=PUBLISH_TIMEOUT_SEC,
        )
    except subprocess.TimeoutExpired:
        return 1, {
            "status": "publish_failed",
            "stage": "npm_run_publish",
            "returncode": None,
            "error_tail": f"npm run publish timed out after {PUBLISH_TIMEOUT_SEC}s",
            "retry_cmd": retry_cmd,
            "actions_url": actions_url,
        }
    finally:
        if had_proof_env and old_proof_env is not None:
            os.environ["ENG_QA_GARDEN_PUBLISH_PROOF"] = old_proof_env
        else:
            os.environ.pop("ENG_QA_GARDEN_PUBLISH_PROOF", None)
        if proof_tmp_dir is not None:
            proof_tmp_dir.cleanup()
    if pub_res.returncode != 0:
        output_tail = "\n".join(
            ((pub_res.stdout or "") + "\n" + (pub_res.stderr or "")).strip().splitlines()[-30:]
        )
        return 1, {
            "status": "publish_failed",
            "stage": "npm_run_publish",
            "returncode": pub_res.returncode,
            "error_tail": output_tail,
            "retry_cmd": retry_cmd,
            "actions_url": actions_url,
        }

    try:
        after_sha = get_git_head(repo_dir, run_fn=run_fn)
    except RuntimeError as exc:
        return 1, {
            "status": "publish_failed",
            "stage": "git_rev_parse_after",
            "error": str(exc),
            "retry_cmd": retry_cmd,
            "actions_url": actions_url,
        }

    if after_sha == before_sha:
        for vn in verified_notes:
            qa_verify.record_write_event(
                stage="garden_publish",
                artifact_sha256=vn["sha256"],
                targets=[vn["note"]],
                ticket_id=vn.get("ticketId"),
                job_id=job_id,
                actor="knowledge-manager",
                meta={"publishStatus": "no_changes", "sha": after_sha},
            )
        return 0, {
            "status": "no_changes",
            "sha": after_sha,
            "site_url": site_url,
            "actions_url": actions_url,
        }

    poll_result = poll_actions_run(
        repo_slug=repo_slug,
        branch=branch,
        sha=after_sha,
        timeout_sec=timeout_sec,
        poll_interval=poll_interval,
        fetch_fn=fetch_fn,
        sleep_fn=sleep_fn,
        monotonic_fn=monotonic_fn,
    )

    if poll_result.get("success"):
        for vn in verified_notes:
            qa_verify.record_write_event(
                stage="garden_publish",
                artifact_sha256=vn["sha256"],
                targets=[vn["note"]],
                ticket_id=vn.get("ticketId"),
                job_id=job_id,
                actor="knowledge-manager",
                meta={
                    "publishStatus": "deployed",
                    "sha": after_sha,
                    "runId": poll_result.get("run_id"),
                },
            )
        return 0, {
            "status": "deployed",
            "sha": after_sha,
            "run_id": poll_result.get("run_id"),
            "run_url": poll_result.get("html_url"),
            "site_url": site_url,
            "actions_url": actions_url,
        }

    if poll_result.get("timeout"):
        return 1, {
            "status": "actions_timeout",
            "sha": after_sha,
            "run_id": poll_result.get("run_id"),
            "run_url": poll_result.get("html_url"),
            "last_status": poll_result.get("last_status"),
            "last_error": poll_result.get("last_error"),
            "site_url": site_url,
            "actions_url": actions_url,
            "retry_cmd": retry_cmd,
        }

    fail_payload: Dict[str, Any] = {
        "status": "actions_failed",
        "sha": after_sha,
        "conclusion": poll_result.get("conclusion"),
        "run_id": poll_result.get("run_id"),
        "run_url": poll_result.get("html_url"),
        "site_url": site_url,
        "actions_url": actions_url,
        "retry_cmd": retry_cmd,
    }
    run_id = poll_result.get("run_id")
    jobs_fetcher = fetch_jobs_fn if fetch_jobs_fn is not None else (fetch_workflow_jobs if fetch_fn is fetch_workflow_runs else None)
    if run_id is not None and jobs_fetcher is not None:
        try:
            jobs = jobs_fetcher(repo_slug, int(run_id))
            summaries, failed = summarize_workflow_jobs(jobs)
            fail_payload["jobs"] = summaries
            fail_payload["failed_jobs"] = failed
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError) as exc:
            fail_payload["jobs_error"] = str(exc)
    return 1, fail_payload


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Publish Obsidian 05_Study notes via Hexo and wait for GitHub Actions deployment."
    )
    parser.add_argument(
        "--repo-dir",
        default=DEFAULT_REPO_DIR,
        help="Path to the Hexo digital garden repository.",
    )
    parser.add_argument(
        "--notes",
        nargs="*",
        default=[],
        help="Modified/created 05_Study note paths; skips publish if none have publish: true or prior exports.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Run npm run publish even if --notes has no publish: true.",
    )
    parser.add_argument(
        "--qa-verdict",
        action="append",
        default=[],
        help="Path to qa-verdict.json (repeatable or directory) issued by qa-inspector.",
    )
    parser.add_argument(
        "--qa-sig",
        default=None,
        help="Optional signature file (.sig) path for a single --qa-verdict.",
    )
    parser.add_argument(
        "--job-id",
        default=None,
        help="Optional Ticket pipeline jobId passed through to write-events.jsonl.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=240,
        help="Max seconds to wait for GitHub Actions deployment.",
    )
    parser.add_argument(
        "--poll-interval",
        type=int,
        default=5,
        help="Polling interval in seconds.",
    )
    args = parser.parse_args(argv)

    note_paths = [Path(p).expanduser() for p in args.notes]
    code, payload = publish_and_verify(
        repo_dir=Path(args.repo_dir).expanduser(),
        note_paths=note_paths,
        force=args.force,
        timeout_sec=args.timeout,
        poll_interval=args.poll_interval,
        qa_verdicts=args.qa_verdict,
        qa_sig=args.qa_sig,
        job_id=args.job_id,
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
