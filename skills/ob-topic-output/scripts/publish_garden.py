#!/usr/bin/env python3
"""Publish Wells' digital garden and poll GitHub Actions until deployment finishes."""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

DEFAULT_REPO_DIR = "/Users/twells/Projects/wells-digital-garden"
DEFAULT_REPO_SLUG = "tangwells/wells-digital-garden"
DEFAULT_BRANCH = "main"
DEFAULT_SITE_URL = "https://tangwells.github.io/wells-digital-garden"
WORKFLOW_PATH = ".github/workflows/pages.yml"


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
    res = run_fn(
        ["git", "rev-parse", "HEAD"],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        check=False,
    )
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


def publish_and_verify(
    repo_dir: Path,
    note_paths: Sequence[Path],
    force: bool = False,
    timeout_sec: int = 240,
    poll_interval: int = 5,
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

    pub_res = run_fn(
        ["npm", "run", "publish"],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        check=False,
    )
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
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
