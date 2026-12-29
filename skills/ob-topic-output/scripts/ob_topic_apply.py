#!/usr/bin/env python3
"""Apply staged 05_Study drafts, commit approved MN images, refresh mn_cited_digest,
and run mechanical disk readback + evergreen lint checks in a single command.

Designed to eliminate double full-text generation (preview -> write_file) and multi-turn
post-write readback / digest round-trips in ob-topic-output.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mn_card_images as card_images  # noqa: E402
import ob_mn_sync_check as sync_check  # noqa: E402
import ob_study_lint as study_lint  # noqa: E402

_KNOWLEDGE_QA_DIR = str(Path.home() / ".config" / "knowledge-qa")
if _KNOWLEDGE_QA_DIR not in sys.path:
    sys.path.insert(0, _KNOWLEDGE_QA_DIR)
import qa_verify  # noqa: E402


FM_KEY_RE = re.compile(r"^([A-Za-z0-9_\-\u4e00-\u9fff]+)\s*:\s*(.*)$")
FOOTNOTE_DEF_LINE_RE = re.compile(r"^\s*\[\^[^\]]+\]:")
FOOTNOTE_DEF_ID_RE = re.compile(r"^\s*\[\^([^\]]+)\]:")
EMBED_ANY_RE = re.compile(r"!\[\[([^\]|#]+?)(?:[|#][^\]]+)?\]\]")
TOP_MN_ENTRY_RE = re.compile(r"^\s*>\s*.*marginnote.*入口", re.IGNORECASE)
NORM_STRIP_RE = re.compile(r"[\s\-_—–:：,，.。;；!！?？()（）\[\]【】\"'“”‘’/\\]+")
SPLIT_LIVE_DIRS = ("03_Area", "04_Project", "05_Study", "06_日志", "07_Resource", "08_假设")
SPLIT_SKIP_DIR_NAMES = frozenset({".obsidian", ".trash", "01_附件", "Agent Deck", "10_Archive"})
SPLIT_TOPIC_ID_RE = re.compile(r"^(S\d+Q\d+_\d+)")
CODE_OR_WIKILINK_RE = re.compile(r"((`+)(?!`)(?:(?!\2).)+\2)|(?<!!)\[\[([^\]]+)\]\]")
PREREAD_COVERAGE_KEY_RE = re.compile(r"^\s*prereadCoverage\s*:")
PREREAD_TEMP_PATH_LEAK_RE = re.compile(r"knowledge-(?:jobs|qa/prereads)/")


def _is_safe_preread_token(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    cleaned = value.strip()
    if not cleaned or ".." in cleaned or "/" in cleaned or "\\" in cleaned:
        return False
    return bool(study_lint.PREREAD_SLUG_OR_ID_RE.match(cleaned))


def load_and_validate_preread_contract(contract_path: str) -> Dict[str, Any]:
    """Load, hash, and strictly validate a preread-contract.json (schemaVersion 1)."""
    cp = Path(contract_path).expanduser()
    if not cp.is_file():
        return {"ok": False, "code": "PREREAD_CONTRACT_NOT_FOUND", "error": f"找不到初读契约：{cp}"}
    try:
        raw_bytes = cp.read_bytes()
        data = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"ok": False, "code": "PREREAD_CONTRACT_INVALID", "error": f"初读契约解析失败：{exc}"}

    if not isinstance(data, dict):
        return {"ok": False, "code": "PREREAD_CONTRACT_INVALID", "error": "初读契约根节点必须为 JSON 对象"}

    sv = data.get("schemaVersion")
    if type(sv) is not int or sv != 1:
        return {
            "ok": False,
            "code": "PREREAD_CONTRACT_INVALID",
            "error": f"schemaVersion 必须为整数 1，收到：{sv!r}",
        }

    if data.get("ownerConfirmed") is not True:
        return {
            "ok": False,
            "code": "PREREAD_CONTRACT_UNCONFIRMED",
            "error": "初读契约 ownerConfirmed 必须为 true 才能进入落盘",
        }

    slug = data.get("slug")
    if not _is_safe_preread_token(slug):
        return {
            "ok": False,
            "code": "PREREAD_CONTRACT_INVALID",
            "error": f"slug 非法（须为安全标识符且不含 / 或 ..）：{slug!r}",
        }
    slug_clean = str(slug).strip()

    visuals_raw = data.get("mustKeepVisuals", [])
    if visuals_raw is None:
        visuals_raw = []
    if not isinstance(visuals_raw, list):
        return {"ok": False, "code": "PREREAD_CONTRACT_INVALID", "error": "mustKeepVisuals 必须为数组"}

    preread_svgs: List[Dict[str, Any]] = []
    for idx, vis in enumerate(visuals_raw):
        if not isinstance(vis, dict):
            return {"ok": False, "code": "PREREAD_CONTRACT_INVALID", "error": f"mustKeepVisuals[{idx}] 必须为对象"}
        vid = vis.get("id")
        if not _is_safe_preread_token(vid):
            return {
                "ok": False,
                "code": "PREREAD_CONTRACT_INVALID",
                "error": f"mustKeepVisuals[{idx}].id 非法（须为安全标识符且不含 / 或 ..）：{vid!r}",
            }
        vid_clean = str(vid).strip()
        if vis.get("kind") == "preread_svg" and vis.get("status") != "drop":
            vault_filename = f"preread_{slug_clean}_{vid_clean}.svg"
            preread_svgs.append(
                {
                    "id": vid_clean,
                    "vaultFilename": vault_filename,
                    "assetPath": vis.get("assetPath"),
                    "sha256": vis.get("sha256"),
                }
            )

    return {
        "ok": True,
        "contractPath": str(cp),
        "contractSha256": qa_verify.compute_bytes_sha256(raw_bytes),
        "slug": slug_clean,
        "prereadSvgs": preread_svgs,
        "data": data,
    }


def check_preread_draft_hygiene(text: str) -> List[Tuple[str, str]]:
    """Reject prereadCoverage: pollution and temporary path leaks in draft text.

    Returns list of (code, message) tuples.
    """
    issues: List[Tuple[str, str]] = []
    fm_lines, body, _ = split_frontmatter_lines(text)
    if fm_lines:
        for idx, line in enumerate(fm_lines, 1):
            if PREREAD_COVERAGE_KEY_RE.match(line):
                issues.append(
                    ("PREREAD_COVERAGE_POLLUTION", f"frontmatter 第 {idx} 行含禁止写入笔记的 prereadCoverage: 键")
                )
    in_fence = False
    for lineno, line in enumerate(body.splitlines(), 1):
        if study_lint.FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if PREREAD_COVERAGE_KEY_RE.match(line):
            issues.append(
                ("PREREAD_COVERAGE_POLLUTION", f"正文第 {lineno} 行含禁止写入笔记的 prereadCoverage: 键")
            )
        if PREREAD_TEMP_PATH_LEAK_RE.search(line):
            issues.append(
                ("PREREAD_TEMP_PATH_LEAK", f"正文第 {lineno} 行泄露临时/外部路径（knowledge-jobs/ 或 knowledge-qa/prereads/）")
            )
    return issues


def commit_preread_svg_atomic(src: Path, dest: Path) -> None:
    """Atomically copy a verified preread SVG into Vault 01_附件/image/."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_dest = dest.parent / f".{dest.name}.tmp.{os.getpid()}"
    try:
        shutil.copyfile(src, tmp_dest)
        os.replace(tmp_dest, dest)
    except Exception:
        if tmp_dest.exists():
            try:
                tmp_dest.unlink()
            except OSError:
                pass
        raise


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def normalize_title_token(text: str) -> str:
    return NORM_STRIP_RE.sub("", (text or "").strip().lower())


def extract_h1(body: str) -> str:
    in_fence = False
    for line in body.splitlines():
        if study_lint.FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = study_lint.HEADING_RE.match(line)
        if m and len(m.group(1)) == 1:
            return m.group(2).strip()
    return ""


def extract_footnote_def_ids(body: str) -> Set[str]:
    ids: Set[str] = set()
    in_fence = False
    for line in body.splitlines():
        if study_lint.FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = FOOTNOTE_DEF_ID_RE.match(line)
        if m:
            ids.add(m.group(1).strip())
    return ids


def count_nonempty_body_lines(body: str) -> int:
    return sum(1 for ln in body.splitlines() if ln.strip())


def extract_embedded_filenames(text: str) -> Set[str]:
    _, body, _ = split_frontmatter_lines(text)
    found: Set[str] = set()
    in_fence = False
    for line in body.splitlines():
        if study_lint.FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for raw in EMBED_ANY_RE.findall(line):
            found.add(Path(raw.strip()).name)
        for raw_md in study_lint.MD_IMG_LINK_RE.findall(line):
            md_target = raw_md.strip().split()[0].strip("<>") if raw_md.strip() else ""
            if md_target:
                found.add(Path(md_target).name)
    return found


def resolve_verdict_path_for_file(
    qa_verdict: Optional[str],
    qa_sig: Optional[str],
    stem: str,
    total_files: int,
) -> Tuple[Optional[Path], Optional[Path]]:
    if not qa_verdict:
        return None, None
    vp = Path(qa_verdict).expanduser()
    if vp.is_dir():
        for cand_name in (f"{stem}.qa-verdict.json", f"{stem}.verdict.json", f"{stem}.json"):
            cand = vp / cand_name
            if cand.is_file():
                sp = Path(str(cand) + ".sig")
                return cand, sp
        return vp / f"{stem}.qa-verdict.json", None
    sp = Path(qa_sig).expanduser() if (qa_sig and total_files == 1) else None
    return vp, sp


def _compare_duplicate_topic(
    staged_meta: Dict[str, Any],
    staged_body: str,
    ex_stem: str,
    ex_meta: Dict[str, Any],
    ex_body: str,
) -> Optional[Dict[str, Any]]:
    """Compare a new topic draft against a single candidate note."""
    staged_h1 = normalize_title_token(extract_h1(staged_body))
    staged_aliases = {
        normalize_title_token(a)
        for a in (staged_meta.get("aliases") or [])
        if normalize_title_token(a)
    }
    staged_names = set(staged_aliases)
    if staged_h1:
        staged_names.add(staged_h1)
    staged_roots = {r.upper() for r in (staged_meta.get("mn_roots") or []) if r}

    ex_h1 = normalize_title_token(extract_h1(ex_body))
    ex_aliases = {
        normalize_title_token(a)
        for a in (ex_meta.get("aliases") or [])
        if normalize_title_token(a)
    }
    ex_names = set(ex_aliases)
    if ex_h1:
        ex_names.add(ex_h1)
    ex_roots = {r.upper() for r in (ex_meta.get("mn_roots") or []) if r}

    reasons: List[str] = []
    same_name = False
    same_root = False
    if staged_h1 and ex_h1 and staged_h1 == ex_h1:
        same_name = True
        reasons.append("H1 相同")
    elif staged_names and ex_names and (staged_names & ex_names):
        same_name = True
        overlap = sorted(staged_names & ex_names)
        reasons.append(f"aliases/H1 重合({','.join(overlap[:3])})")
    if staged_roots and ex_roots:
        inter = staged_roots & ex_roots
        if inter:
            ratio_staged = len(inter) / len(staged_roots)
            ratio_ex = len(inter) / len(ex_roots)
            if max(ratio_staged, ratio_ex) >= 0.5:
                same_root = True
                reasons.append(
                    f"mn_roots 重合≥50%({len(inter)}/{len(staged_roots)} vs {len(ex_roots)})"
                )
    if reasons:
        return {
            "stem": ex_stem,
            "same_name": same_name,
            "same_root": same_root,
            "desc": f"{ex_stem}({';'.join(reasons)})",
        }
    return None


def find_duplicate_topic_hits_detail(
    vault: Path,
    staged_stem: str,
    staged_meta: Dict[str, Any],
    staged_body: str,
) -> List[Dict[str, Any]]:
    """Compare a new topic draft against existing 05_Study/*.md notes with detail flags."""
    study_dir = vault / "05_Study"
    if not study_dir.is_dir():
        return []

    hits: List[Dict[str, Any]] = []
    for existing_p in sorted(study_dir.glob("*.md")):
        if existing_p.stem == staged_stem:
            continue
        try:
            ex_text = existing_p.read_text(encoding="utf-8")
        except OSError:
            continue
        ex_meta, ex_body = study_lint.parse_study_frontmatter(ex_text)
        hit = _compare_duplicate_topic(staged_meta, staged_body, existing_p.stem, ex_meta, ex_body)
        if hit:
            hits.append(hit)
    return hits


def find_duplicate_topic_hits(
    vault: Path,
    staged_stem: str,
    staged_meta: Dict[str, Any],
    staged_body: str,
) -> List[str]:
    """Compare a new topic draft against existing 05_Study/*.md notes."""
    return [
        h["desc"]
        for h in find_duplicate_topic_hits_detail(vault, staged_stem, staged_meta, staged_body)
    ]


def check_override_flag(
    override_receipt: Optional[str],
    *,
    artifact_sha256: str,
    allowed_flags: Sequence[str],
) -> Tuple[bool, Optional[str], Optional[str]]:
    """Verify owner override receipt against any flag in allowed_flags.

    Returns (ok, matched_flag, error_detail).
    """
    if not override_receipt:
        return False, None, f"未提供 --owner-override-receipt（需要 flag ∈ {list(allowed_flags)}）"
    last_err = ""
    for fl in allowed_flags:
        res = qa_verify.verify_owner_override(
            override_receipt,
            expected_stage="topic_output",
            expected_artifact_sha256=artifact_sha256,
            expected_flag=fl,
        )
        if res.get("ok"):
            return True, fl, None
        last_err = f"{res.get('code')}: {res.get('error')}"
    return False, None, last_err


def backup_existing_note(dest: Path, vault: Path, backup_dir: Optional[Path] = None) -> Path:
    bdir = backup_dir if backup_dir is not None else (vault / ".obsidian" / "backups" / "ob-topic-output")
    bdir.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    bpath = bdir / f"{dest.stem}-{ts}.md"
    if bpath.exists():
        ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        bpath = bdir / f"{dest.stem}-{ts}.md"
    shutil.copy2(dest, bpath)
    return bpath


def backup_backlink_file(
    src: Path,
    rel_path: str,
    vault: Path,
    backup_dir: Optional[Path] = None,
) -> Path:
    bdir = backup_dir if backup_dir is not None else (vault / ".obsidian" / "backups" / "ob-topic-output")
    bpath = bdir / "backlinks" / rel_path
    bpath.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, bpath)
    return bpath


def _normalize_mn_id(raw: str) -> str:
    cleaned = raw.strip()
    m = sync_check.MN_LINK_RE.search(cleaned)
    if m:
        return m.group(1).upper()
    return cleaned.upper()


def extract_mn_uuids(text: str) -> Set[str]:
    """Extract all valid uppercase marginnote4app://note/<UUID> ids from note body (skipping fences)."""
    _, body, _ = split_frontmatter_lines(text)
    found: Set[str] = set()
    in_fence = False
    for line in body.splitlines():
        if study_lint.FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for uid in sync_check.MN_LINK_RE.findall(line):
            found.add(uid.upper())
    return found


def extract_headings_set(text: str) -> Set[str]:
    """Extract markdown heading texts (levels 1-4) from note body outside fences/display math."""
    _, body, _ = split_frontmatter_lines(text)
    headings: Set[str] = set()
    in_fence = False
    in_display_math = False
    for line in body.splitlines():
        if study_lint.FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        stripped = line.strip()
        if stripped == "$$":
            in_display_math = not in_display_math
            continue
        if in_display_math:
            continue
        hm = study_lint.HEADING_RE.match(line)
        if hm:
            headings.add(hm.group(2).strip())
    return headings


def resolve_topic_ref(ref: str, candidates: Sequence[Path], label: str) -> Tuple[Optional[Path], Optional[str], Optional[str]]:
    """Resolve a topic ID or exact filename stem uniquely against candidate *.md paths.

    Returns (path, error_code, error_message).
    """
    cleaned = ref.strip()
    if cleaned.endswith(".md"):
        cleaned = cleaned[:-3]
    exact = [p for p in candidates if p.stem == cleaned]
    if len(exact) == 1:
        return exact[0], None, None
    if len(exact) > 1:
        return None, "SPLIT_TOPIC_AMBIGUOUS", f"{label}「{ref}」匹配到多个同名文件：{', '.join(p.name for p in exact)}"

    prefix_matches = [
        p
        for p in candidates
        if p.stem.startswith(cleaned)
        and (len(p.stem) == len(cleaned) or not p.stem[len(cleaned)].isdigit())
    ]
    if len(prefix_matches) == 1:
        return prefix_matches[0], None, None
    if len(prefix_matches) > 1:
        return (
            None,
            "SPLIT_TOPIC_AMBIGUOUS",
            f"{label}「{ref}」前缀匹配不唯一：{', '.join(p.name for p in prefix_matches)}",
        )
    return None, "SPLIT_TOPIC_MISSING", f"{label}「{ref}」未找到对应文件"


def load_and_validate_split_manifest(
    manifest_path: str,
    cli_owner_approval_ref: Optional[str],
    cli_source_skill: Optional[str],
) -> Dict[str, Any]:
    """Load, hash, and strictly validate a split-manifest JSON file."""
    mp = Path(manifest_path).expanduser()
    if not mp.is_file():
        return {"ok": False, "code": "SPLIT_MANIFEST_NOT_FOUND", "error": f"找不到拆分 manifest：{mp}"}
    try:
        raw_bytes = mp.read_bytes()
        data = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": f"split manifest 解析失败：{exc}"}

    if not isinstance(data, dict):
        return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": "split manifest 根节点必须为 JSON 对象"}

    sv = data.get("schemaVersion")
    if type(sv) is not int or sv != 1:
        return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": f"schemaVersion 必须为整数 1，收到：{sv!r}"}

    source_topic = data.get("sourceTopic")
    if not isinstance(source_topic, str) or not source_topic.strip():
        return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": "sourceTopic 必须为非空字符串"}
    source_topic = source_topic.strip()

    target_topics_raw = data.get("targetTopics")
    if not isinstance(target_topics_raw, list) or not target_topics_raw:
        return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": "targetTopics 必须为非空字符串数组"}
    target_topics: List[str] = []
    seen_targets: Set[str] = set()
    for idx, item in enumerate(target_topics_raw):
        if not isinstance(item, str) or not item.strip():
            return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": f"targetTopics[{idx}] 必须为非空字符串"}
        t = item.strip()
        if t in seen_targets:
            return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": f"targetTopics 存在重复项：{t}"}
        seen_targets.add(t)
        target_topics.append(t)

    h2_moves_raw = data.get("h2Moves")
    if not isinstance(h2_moves_raw, list):
        return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": "h2Moves 必须为数组"}
    h2_moves: List[Dict[str, Any]] = []
    for idx, mv in enumerate(h2_moves_raw):
        if not isinstance(mv, dict):
            return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": f"h2Moves[{idx}] 必须为对象"}
        for key in ("fromTopic", "oldH2", "toTopic", "newH2"):
            val = mv.get(key)
            if not isinstance(val, str) or not val.strip():
                return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": f"h2Moves[{idx}].{key} 必须为非空字符串"}
        rewritten = mv.get("rewritten", False)
        if not isinstance(rewritten, bool):
            return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": f"h2Moves[{idx}].rewritten 必须为布尔值"}
        h2_moves.append(
            {
                "fromTopic": mv["fromTopic"].strip(),
                "oldH2": mv["oldH2"].strip(),
                "toTopic": mv["toTopic"].strip(),
                "newH2": mv["newH2"].strip(),
                "rewritten": rewritten,
            }
        )

    overrides_raw = data.get("fileLinkOverrides", [])
    if overrides_raw is None:
        overrides_raw = []
    if not isinstance(overrides_raw, list):
        return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": "fileLinkOverrides 必须为数组"}
    file_link_overrides: List[Dict[str, str]] = []
    for idx, ov in enumerate(overrides_raw):
        if not isinstance(ov, dict):
            return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": f"fileLinkOverrides[{idx}] 必须为对象"}
        fpath = ov.get("file")
        old_link = ov.get("oldLink")
        new_link = ov.get("newLink")
        if not isinstance(fpath, str) or not fpath.strip():
            return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": f"fileLinkOverrides[{idx}].file 必须为非空字符串"}
        if not isinstance(old_link, str) or not old_link:
            return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": f"fileLinkOverrides[{idx}].oldLink 必须为非空字符串"}
        if not isinstance(new_link, str):
            return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": f"fileLinkOverrides[{idx}].newLink 必须为字符串"}
        file_link_overrides.append(
            {
                "file": fpath.strip(),
                "oldLink": old_link,
                "newLink": new_link,
            }
        )

    dropped_raw = data.get("explicitlyDroppedMnIds", [])
    if dropped_raw is None:
        dropped_raw = []
    if not isinstance(dropped_raw, list) or not all(isinstance(x, str) for x in dropped_raw):
        return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": "explicitlyDroppedMnIds 必须为字符串数组"}
    dropped_ids = sorted({_normalize_mn_id(x) for x in dropped_raw if x.strip()})

    manifest_ref_raw = data.get("ownerApprovalRef")
    if manifest_ref_raw is not None and not isinstance(manifest_ref_raw, str):
        return {"ok": False, "code": "SPLIT_MANIFEST_INVALID", "error": "ownerApprovalRef 必须为字符串"}
    manifest_ref = (manifest_ref_raw or "").strip()
    cli_ref = (cli_owner_approval_ref or "").strip()
    if manifest_ref and cli_ref and manifest_ref != cli_ref:
        return {
            "ok": False,
            "code": "SPLIT_APPROVAL_REF_CONFLICT",
            "error": f"manifest ownerApprovalRef({manifest_ref!r}) 与 --owner-approval-ref({cli_ref!r}) 不一致",
        }
    resolved_ref = manifest_ref or cli_ref
    if not resolved_ref:
        return {
            "ok": False,
            "code": "SPLIT_APPROVAL_REF_MISSING",
            "error": "缺少非空 ownerApprovalRef（请在 manifest 或 --owner-approval-ref 中提供）",
        }

    eff_source_skill = (cli_source_skill or "").strip() or "ob-topic-split"
    if eff_source_skill != "ob-topic-split":
        return {
            "ok": False,
            "code": "SPLIT_SOURCE_SKILL_INVALID",
            "error": f"使用 --split-manifest 时 --source-skill 必须为 'ob-topic-split'，收到：{eff_source_skill!r}",
        }

    return {
        "ok": True,
        "manifestPath": str(mp),
        "manifestSha256": qa_verify.compute_bytes_sha256(raw_bytes),
        "sourceTopic": source_topic,
        "targetTopics": target_topics,
        "ownerApprovalRef": resolved_ref,
        "sourceSkill": eff_source_skill,
        "h2Moves": h2_moves,
        "fileLinkOverrides": file_link_overrides,
        "explicitlyDroppedMnIds": dropped_ids,
    }


def iter_live_vault_md_files(vault: Path) -> List[Path]:
    """Return sorted .md files under live vault directories, skipping excluded dirs."""
    files: List[Path] = []
    for dname in SPLIT_LIVE_DIRS:
        root_dir = vault / dname
        if not root_dir.is_dir():
            continue
        for cur_root, dirnames, filenames in os.walk(root_dir):
            dirnames[:] = sorted(d for d in dirnames if d not in SPLIT_SKIP_DIR_NAMES)
            for fname in sorted(filenames):
                if fname.endswith(".md"):
                    files.append(Path(cur_root) / fname)
    return files


def rewrite_h2_links_in_text(
    text: str,
    move_lookup: Dict[Tuple[str, str], Tuple[str, str]],
) -> Tuple[str, int]:
    """Rewrite [[<from>#<oldH2>(|alias)?]] outside fenced/inline code spans in one pass."""
    if not move_lookup:
        return text, 0

    replacements = 0
    in_fence = False
    out_lines: List[str] = []

    def _replace_match(m: re.Match[str]) -> str:
        nonlocal replacements
        if m.group(1) is not None:
            return m.group(0)
        inner = m.group(3)
        target_part, sep, alias_part = inner.partition("|")
        if "#" not in target_part:
            return m.group(0)
        raw_target, raw_heading = target_part.split("#", 1)
        t_clean = raw_target.strip()
        h_clean = raw_heading.strip()
        if not t_clean or not h_clean or h_clean.startswith("^"):
            return m.group(0)
        t_name = Path(t_clean).name
        dest = move_lookup.get((t_name, h_clean))
        if not dest:
            return m.group(0)
        to_stem, new_h2 = dest
        new_inner = f"{to_stem}#{new_h2}" + (f"|{alias_part}" if sep else "")
        if new_inner == inner:
            return m.group(0)
        replacements += 1
        return f"[[{new_inner}]]"

    for line in text.splitlines(keepends=True):
        stripped_line = line.rstrip("\r\n")
        if study_lint.FENCE_RE.match(stripped_line):
            in_fence = not in_fence
            out_lines.append(line)
            continue
        if in_fence:
            out_lines.append(line)
            continue
        out_lines.append(CODE_OR_WIKILINK_RE.sub(_replace_match, line))

    return "".join(out_lines), replacements


def resolve_split_context(
    manifest: Dict[str, Any],
    vault: Path,
    staged_files: Sequence[Path],
) -> Dict[str, Any]:
    """Resolve sourceTopic/targetTopics against staged files & vault 05_Study, and validate h2Moves."""
    study_dir = vault / "05_Study"
    vault_study_files = sorted(study_dir.glob("*.md")) if study_dir.is_dir() else []

    source_staged_path, err_code, err_msg = resolve_topic_ref(
        manifest["sourceTopic"], staged_files, "暂存目录中的 sourceTopic"
    )
    if source_staged_path is None:
        return {"ok": False, "code": err_code, "error": err_msg}

    source_vault_path, err_code, err_msg = resolve_topic_ref(
        manifest["sourceTopic"], vault_study_files, "Vault 05_Study 中的 sourceTopic"
    )
    if source_vault_path is None:
        return {"ok": False, "code": err_code, "error": err_msg}

    target_staged_by_ref: Dict[str, Path] = {}
    for tref in manifest["targetTopics"]:
        tp, err_code, err_msg = resolve_topic_ref(
            tref, staged_files, "暂存目录中的 targetTopic"
        )
        if tp is None:
            return {"ok": False, "code": err_code, "error": err_msg}
        target_staged_by_ref[tref] = tp

    # Validate h2Moves references and build single-pass move lookup
    move_lookup: Dict[Tuple[str, str], Tuple[str, str]] = {}
    for idx, mv in enumerate(manifest["h2Moves"]):
        from_ref = mv["fromTopic"]
        to_ref = mv["toTopic"]

        if to_ref not in target_staged_by_ref:
            # Allow matching by resolved stem too
            to_path, _, _ = resolve_topic_ref(to_ref, list(target_staged_by_ref.values()), f"h2Moves[{idx}].toTopic")
            if to_path is None:
                return {
                    "ok": False,
                    "code": "SPLIT_MANIFEST_INVALID",
                    "error": f"h2Moves[{idx}].toTopic「{to_ref}」不在 targetTopics 中",
                }
        else:
            to_path = target_staged_by_ref[to_ref]
        to_stem = to_path.stem

        from_aliases: Set[str] = {from_ref}
        if from_ref == manifest["sourceTopic"]:
            from_aliases.add(source_vault_path.stem)
            from_aliases.add(source_staged_path.stem)
            m_id = SPLIT_TOPIC_ID_RE.match(source_vault_path.stem)
            if m_id:
                from_aliases.add(m_id.group(1))
        elif from_ref in target_staged_by_ref:
            fp = target_staged_by_ref[from_ref]
            from_aliases.add(fp.stem)
            m_id = SPLIT_TOPIC_ID_RE.match(fp.stem)
            if m_id:
                from_aliases.add(m_id.group(1))
            vp, _, _ = resolve_topic_ref(from_ref, vault_study_files, "fromTopic")
            if vp is not None:
                from_aliases.add(vp.stem)
        else:
            # Check whether from_ref matches source or any target by stem/prefix
            cand_paths = [source_vault_path, source_staged_path] + list(target_staged_by_ref.values())
            matched_from, _, _ = resolve_topic_ref(from_ref, list(dict.fromkeys(cand_paths)), f"h2Moves[{idx}].fromTopic")
            if matched_from is None:
                return {
                    "ok": False,
                    "code": "SPLIT_MANIFEST_INVALID",
                    "error": f"h2Moves[{idx}].fromTopic「{from_ref}」未在 sourceTopic/targetTopics 中找到",
                }
            from_aliases.add(matched_from.stem)

        for alias in from_aliases:
            move_lookup[(alias, mv["oldH2"])] = (to_stem, mv["newH2"])

    ctx = dict(manifest)
    ctx.update(
        {
            "sourceStagedPath": source_staged_path,
            "sourceStagedStem": source_staged_path.stem,
            "sourceVaultPath": source_vault_path,
            "sourceVaultStem": source_vault_path.stem,
            "targetStagedByRef": target_staged_by_ref,
            "targetStagedStems": {p.stem for p in target_staged_by_ref.values()},
            "moveLookup": move_lookup,
        }
    )
    return ctx


def plan_split_backlink_migrations(
    vault: Path,
    split_ctx: Dict[str, Any],
    staged_dest_set: Set[Path],
) -> Tuple[List[Dict[str, Any]], List[Tuple[str, str]], Dict[str, Any]]:
    """Compute backlink migration plan (H2 moves + fileLinkOverrides) without touching disk.

    Returns (modifications, errors[(code, msg)], summary).
    """
    errors: List[Tuple[str, str]] = []
    vault_resolved = vault.resolve()
    move_lookup = split_ctx["moveLookup"]

    file_texts: Dict[Path, Tuple[str, str]] = {}
    mod_flags: Dict[Path, Dict[str, Any]] = {}

    def _get_entry(fp: Path, rel_path: str) -> Tuple[str, Dict[str, Any]]:
        if fp not in file_texts:
            orig = fp.read_text(encoding="utf-8")
            file_texts[fp] = (orig, orig)
            mod_flags[fp] = {
                "path": fp,
                "rel_path": rel_path,
                "orig_text": orig,
                "new_text": orig,
                "h2_replacements": 0,
                "override_replacements": 0,
            }
        return mod_flags[fp]["new_text"], mod_flags[fp]

    # 1. Vault-wide #H2 section link migration (excluding staged target files)
    h2_total = 0
    for fp in iter_live_vault_md_files(vault):
        rfp = fp.resolve()
        if rfp in staged_dest_set:
            continue
        rel_path = rfp.relative_to(vault_resolved).as_posix()
        orig_text = fp.read_text(encoding="utf-8")
        new_text, count = rewrite_h2_links_in_text(orig_text, move_lookup)
        if count > 0:
            _, entry = _get_entry(rfp, rel_path)
            entry["new_text"] = new_text
            entry["h2_replacements"] += count
            h2_total += count

    # 2. Explicit fileLinkOverrides
    override_total = 0
    for idx, ov in enumerate(split_ctx["fileLinkOverrides"]):
        rel_raw = ov["file"]
        old_link = ov["oldLink"]
        new_link = ov["newLink"]
        cand = (vault / rel_raw).resolve()
        try:
            rel_norm = cand.relative_to(vault_resolved).as_posix()
        except ValueError:
            errors.append(("SPLIT_OVERRIDE_PATH_INVALID", f"fileLinkOverrides[{idx}].file 越界：{rel_raw}"))
            continue
        if not cand.is_file():
            errors.append(("SPLIT_OVERRIDE_FILE_MISSING", f"fileLinkOverrides[{idx}].file 不存在：{rel_norm}"))
            continue
        if cand in staged_dest_set:
            errors.append(("SPLIT_OVERRIDE_TARGET_IS_STAGED", f"fileLinkOverrides[{idx}].file 不得指向本次暂存目标文件：{rel_norm}"))
            continue
        cur_text, entry = _get_entry(cand, rel_norm)
        cnt = cur_text.count(old_link)
        if cnt == 0:
            errors.append(
                (
                    "SPLIT_OVERRIDE_LINK_NOT_FOUND",
                    f"fileLinkOverrides[{idx}] 未在 {rel_norm} 中找到 oldLink：{old_link!r}",
                )
            )
            continue
        entry["new_text"] = cur_text.replace(old_link, new_link)
        entry["override_replacements"] += cnt
        override_total += cnt

    modifications = [
        e for e in sorted(mod_flags.values(), key=lambda x: x["rel_path"])
        if e["new_text"] != e["orig_text"]
    ]
    summary = {
        "affected_file_count": len(modifications),
        "h2_replacement_count": h2_total,
        "override_replacement_count": override_total,
        "replacement_count": h2_total + override_total,
        "files": [m["rel_path"] for m in modifications],
    }
    return modifications, errors, summary


def verify_split_post_write_h2_links(
    vault: Path,
    split_ctx: Dict[str, Any],
) -> List[Dict[str, str]]:
    """Verify all [[<target>#<heading>]] in live vault dirs pointing to split topics exist on disk."""
    vault_resolved = vault.resolve()
    watched_headings: Dict[str, Set[str]] = {}

    # Map every target's on-disk headings by stem, manifest ref, and S-topic ID prefix
    for tref, staged_p in split_ctx["targetStagedByRef"].items():
        on_disk_p = (vault / "05_Study" / staged_p.name)
        headings = extract_headings_set(on_disk_p.read_text(encoding="utf-8")) if on_disk_p.is_file() else set()
        watched_headings[staged_p.stem] = headings
        watched_headings[tref] = headings
        m_id = SPLIT_TOPIC_ID_RE.match(staged_p.stem)
        if m_id:
            watched_headings[m_id.group(1)] = headings

    # Also watch sourceTopic's previous vault stem / id in case it was renamed or removed from targetTopics
    src_ref = split_ctx["sourceTopic"]
    src_vault_stem = split_ctx["sourceVaultStem"]
    if src_vault_stem not in watched_headings:
        src_disk_p = vault / "05_Study" / f"{src_vault_stem}.md"
        watched_headings[src_vault_stem] = (
            extract_headings_set(src_disk_p.read_text(encoding="utf-8")) if src_disk_p.is_file() else set()
        )
    if src_ref not in watched_headings:
        src_disk_p = vault / "05_Study" / f"{split_ctx['sourceStagedStem']}.md"
        watched_headings[src_ref] = (
            extract_headings_set(src_disk_p.read_text(encoding="utf-8")) if src_disk_p.is_file() else set()
        )

    broken: List[Dict[str, str]] = []
    for fp in iter_live_vault_md_files(vault):
        rel_path = fp.resolve().relative_to(vault_resolved).as_posix()
        text = fp.read_text(encoding="utf-8")
        _, body, _ = split_frontmatter_lines(text)
        in_fence = False
        in_display_math = False
        for line in body.splitlines():
            if study_lint.FENCE_RE.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            if line.strip() == "$$":
                in_display_math = not in_display_math
                continue
            if in_display_math:
                continue
            for m in CODE_OR_WIKILINK_RE.finditer(line):
                if m.group(1) is not None:
                    continue
                inner = m.group(3)
                target_part, _, _ = inner.partition("|")
                if "#" not in target_part:
                    continue
                raw_target, raw_heading = target_part.split("#", 1)
                t_clean = raw_target.strip()
                h_clean = raw_heading.strip()
                if not t_clean or not h_clean or h_clean.startswith("^"):
                    continue
                t_name = Path(t_clean).name
                if t_name in watched_headings and h_clean not in watched_headings[t_name]:
                    broken.append(
                        {
                            "source": rel_path,
                            "target": t_name,
                            "heading": h_clean,
                            "raw": inner,
                        }
                    )
    return broken


def split_frontmatter_lines(text: str) -> Tuple[Optional[List[str]], str, bool]:
    """Return (fm_lines or None, body_str, had_trailing_newline)."""
    had_nl = text.endswith("\n")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text, had_nl
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            return lines[1:idx], "\n".join(lines[idx + 1 :]), had_nl
    return None, text, had_nl


def join_frontmatter_lines(fm_lines: List[str], body: str, had_nl: bool) -> str:
    body_clean = body.lstrip("\n")
    out = "---\n" + "\n".join(fm_lines) + "\n---\n" + body_clean
    if had_nl and not out.endswith("\n"):
        out += "\n"
    return out


def extract_scalar_fm_field(fm_lines: Optional[List[str]], target_key: str) -> Optional[str]:
    if not fm_lines:
        return None
    low_target = target_key.lower()
    for line in fm_lines:
        m = FM_KEY_RE.match(line)
        if m and m.group(1).strip().lower() == low_target:
            return m.group(2).strip()
    return None


def upsert_scalar_fm_field(
    text: str,
    key: str,
    value: str,
    after_keys: Sequence[str] = ("mn_roots", "mn_ignored"),
) -> str:
    """Insert or update a top-level scalar YAML frontmatter field without altering unrelated lines."""
    fm_lines, body, had_nl = split_frontmatter_lines(text)
    if fm_lines is None:
        return text

    low_key = key.lower()
    new_line = f"{key}: {value}"
    for idx, line in enumerate(fm_lines):
        m = FM_KEY_RE.match(line)
        if m and m.group(1).strip().lower() == low_key:
            fm_lines[idx] = new_line
            return join_frontmatter_lines(fm_lines, body, had_nl)

    # Find best insertion point: right after the last matching after_keys block (including list items)
    insert_idx: Optional[int] = None
    after_low = {k.lower() for k in after_keys}
    idx = 0
    while idx < len(fm_lines):
        m = FM_KEY_RE.match(fm_lines[idx])
        if m and m.group(1).strip().lower() in after_low:
            j = idx + 1
            while j < len(fm_lines) and (
                fm_lines[j].startswith(" ")
                or fm_lines[j].startswith("\t")
                or fm_lines[j].lstrip().startswith("-")
            ):
                if FM_KEY_RE.match(fm_lines[j]):
                    break
                j += 1
            insert_idx = j
            idx = j
            continue
        idx += 1

    if insert_idx is None:
        insert_idx = len(fm_lines)
    fm_lines.insert(insert_idx, new_line)
    return join_frontmatter_lines(fm_lines, body, had_nl)


def preserve_existing_fields(staged_text: str, existing_text: str) -> Tuple[str, List[str]]:
    """Preserve weave-reading-id and publish from existing note if omitted in staged draft."""
    preserved: List[str] = []
    ex_fm, _, _ = split_frontmatter_lines(existing_text)
    st_fm, _, _ = split_frontmatter_lines(staged_text)
    if ex_fm is None or st_fm is None:
        return staged_text, preserved

    out = staged_text
    for field, anchors in (
        ("publish", ("更新", "创建", "状态")),
        ("weave-reading-id", ("publish", "更新", "创建")),
    ):
        ex_val = extract_scalar_fm_field(ex_fm, field)
        st_val = extract_scalar_fm_field(st_fm, field)
        if ex_val is not None and st_val is None:
            out = upsert_scalar_fm_field(out, field, ex_val, after_keys=anchors)
            preserved.append(field)
            st_fm, _, _ = split_frontmatter_lines(out)
    return out, preserved


def check_prose_mn_hygiene(text: str) -> Dict[str, Any]:
    """Check for disallowed top MarginNote entry callout or inline MN links outside footnote defs."""
    _, body, _ = split_frontmatter_lines(text)
    in_fence = False
    has_top_entry = False
    inline_mn_lines: List[int] = []
    for lineno, line in enumerate(body.splitlines(), 1):
        if study_lint.FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if TOP_MN_ENTRY_RE.match(line):
            has_top_entry = True
        if not FOOTNOTE_DEF_LINE_RE.match(line) and sync_check.MN_LINK_RE.search(line):
            inline_mn_lines.append(lineno)
    return {
        "has_top_mn_entry": has_top_entry,
        "inline_mn_link_lines": inline_mn_lines,
    }


def parse_image_approve_spec(spec: str) -> Tuple[str, List[str]]:
    """Parse '<manifest_path>:<ID1,ID2,...>' into (manifest_path, [ids])."""
    if ":" not in spec:
        raise ValueError(f"--image-approve 格式应为 <manifest.json>:<IMG-01,IMG-02>，收到：{spec!r}")
    manifest_part, ids_part = spec.rsplit(":", 1)
    manifest_str = manifest_part.strip()
    ids = [x.strip() for x in ids_part.replace(" ", ",").split(",") if x.strip()]
    if not manifest_str or not ids:
        raise ValueError(f"--image-approve 缺少 manifest 路径或图片编号：{spec!r}")
    return manifest_str, ids


def collect_staged_files(staged_dir: Optional[str], files_arg: Optional[Sequence[str]]) -> List[Path]:
    result: List[Path] = []
    seen: Set[Path] = set()
    if files_arg:
        for raw in files_arg:
            p = Path(raw).expanduser()
            if not p.is_file() and staged_dir:
                cand = Path(staged_dir).expanduser() / raw
                if cand.is_file():
                    p = cand
                elif not raw.endswith(".md") and (Path(staged_dir).expanduser() / f"{raw}.md").is_file():
                    p = Path(staged_dir).expanduser() / f"{raw}.md"
            if not p.is_file():
                raise FileNotFoundError(f"找不到暂存文件：{raw}")
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                result.append(rp)
    elif staged_dir:
        sdir = Path(staged_dir).expanduser().resolve()
        if not sdir.is_dir():
            raise FileNotFoundError(f"找不到暂存目录：{sdir}")
        for p in sorted(sdir.glob("*.md")):
            if p.is_file():
                rp = p.resolve()
                if rp not in seen:
                    seen.add(rp)
                    result.append(rp)
    return result


def resolve_verify_only_paths(verify_args: Sequence[str], vault: Path) -> List[Path]:
    out: List[Path] = []
    seen: Set[Path] = set()
    study_dir = (vault / "05_Study").resolve()
    for raw in verify_args:
        p = Path(raw).expanduser()
        if not p.is_file():
            if (vault / raw).is_file():
                p = vault / raw
            else:
                stem = raw[:-3] if raw.endswith(".md") else raw
                cand = study_dir / f"{stem}.md"
                if cand.is_file():
                    p = cand
        if not p.is_file():
            raise FileNotFoundError(f"找不到待验收笔记：{raw}")
        rp = p.resolve()
        try:
            rp.relative_to(study_dir)
        except ValueError as exc:
            raise ValueError(f"待验收文件必须位于 05_Study/ 下：{rp}") from exc
        if rp not in seen:
            seen.add(rp)
            out.append(rp)
    return out


def validate_target_study_path(staged_file: Path, vault: Path) -> Path:
    name = staged_file.name
    if not name.endswith(".md") or "/" in name or "\\" in name or name.startswith("."):
        raise ValueError(f"非法的 05_Study 文件名：{name}")
    study_dir = (vault / "05_Study").resolve()
    dest = (study_dir / name).resolve()
    try:
        dest.relative_to(study_dir)
    except ValueError as exc:
        raise ValueError(f"目标路径越界：{dest}") from exc
    return dest


def filter_lint_issues_for_stems(
    lint_report: Dict[str, Any],
    stems: Set[str],
) -> Tuple[List[str], List[str]]:
    """Split lint issues touching `stems` into (blocking_errors, advisory_warnings)."""
    iss = lint_report.get("issues") or {}
    blocking: List[str] = []
    warnings: List[str] = []

    for x in iss.get("missing_area_tag") or []:
        if x["stem"] in stems:
            blocking.append(f"{x['stem']}: 缺少 Area/* 标签")
    for x in iss.get("legacy_or_missing_status") or []:
        if x["stem"] in stems:
            blocking.append(f"{x['stem']}: 缺失状态或含旧时间字段")
    for x in iss.get("invalid_status") or []:
        if x["stem"] in stems:
            blocking.append(f"{x['stem']}: 非法状态值「{x['status']}」（仅允许 雏形/生长中/常青）")
    for x in iss.get("missing_mn_footnotes") or []:
        if x["stem"] in stems:
            blocking.append(f"{x['stem']}: {x['status']} 课题缺少有效 marginnote4app:// 溯源链接")
    for x in iss.get("missing_open_questions") or []:
        if x["stem"] in stems:
            blocking.append(f"{x['stem']}: {x['status']} 课题缺少 ## 开放问题")
    for x in iss.get("glossary_avoid_hits") or []:
        if x["stem"] in stems:
            blocking.append(
                f"{x['stem']}: 正文命中术语禁用词 _Avoid_ 「{x['avoid_word']}」（规范词：{x['term']}）"
            )
    for x in iss.get("nested_list_indent_issues") or []:
        if x["stem"] in stems:
            blocking.append(
                f"{x['stem']}:L{x['line']}: [NESTED_LIST_INDENT] 正文嵌套列表缩进 {x['indent']} 空格（{x['message']}）"
            )
    for x in iss.get("broken_study_links") or []:
        if x["source"] in stems:
            blocking.append(f"{x['source']}: 失效 S 编号双链 [[{x['raw']}]]")
    for x in iss.get("broken_h2_links") or []:
        if x["source"] in stems or x["target"] in stems:
            blocking.append(f"{x['source']}: 失效 #H2 锚点 [[{x['target']}#{x['heading']}]]")
    for x in iss.get("disallowed_non_study_links") or []:
        if x["source"] in stems:
            blocking.append(f"{x['source']}: 非 05_Study 违规正文双链 [[{x['raw']}]]")
    for x in iss.get("undefined_footnote_refs") or []:
        if x["stem"] in stems:
            blocking.append(f"{x['stem']}: 未定义脚注引用 {','.join(x['ids'])}")
    for x in iss.get("orphan_footnote_defs") or []:
        if x["stem"] in stems:
            blocking.append(f"{x['stem']}: 孤立脚注定义 {','.join(x['ids'])}")
    for x in iss.get("missing_mn_images") or []:
        if x["stem"] in stems:
            blocking.append(f"{x['stem']}: 缺失 mn_* 图片附件 {x['filename']}")
    for x in iss.get("missing_preread_images") or []:
        if x["stem"] in stems:
            blocking.append(f"{x['stem']}: 缺失 preread_*.svg 图片附件 {x['filename']}")
    for x in iss.get("temp_path_leaks") or []:
        if x["stem"] in stems:
            blocking.append(
                f"{x['stem']}:L{x['line']}: [PREREAD_TEMP_PATH_LEAK] 图片链接泄露临时/外部路径 {x['target']}"
            )
    for x in iss.get("long_h2_headings") or []:
        if x["stem"] in stems:
            blocking.append(f"{x['stem']}: 长 H2({x['length']}字>28)「{x['heading']}」")
    for x in iss.get("overwide_mn_roots") or []:
        if x["stem"] in stems:
            warnings.append(f"{x['stem']}: mn_roots 偏宽({x['count']}个)")
    for x in iss.get("shared_mn_roots") or []:
        if any(s in stems for s in x["studies"]):
            warnings.append(f"多课题共享 MN 根 {x['root_id'][:8]} → {','.join(x['studies'])}")

    qual = lint_report.get("quality") or {}
    for x in qual.get("parenthetical_link_notes") or []:
        if x["stem"] in stems:
            warnings.append(f"{x['stem']}: 正文含 {x['count']} 处括号补丁双链（建议织入句内主谓）")
    for x in qual.get("long_sentence_notes") or []:
        if x["stem"] in stems:
            warnings.append(
                f"{x['stem']}: 含 {x['count']} 处超长单句（最长 {x['max_len']} 字>120，建议三拍拆句）"
            )
    for x in qual.get("dense_footnote_notes") or []:
        if x["stem"] in stems:
            warnings.append(
                f"{x['stem']}: 脚注偏密（{x['fn_count']} 条，{x['density_per_1k']}/千字，建议按论证点合并）"
            )

    return blocking, warnings


def _collect_approved_image_filenames(
    image_approves: Sequence[Tuple[str, List[str]]],
) -> Tuple[List[str], List[str]]:
    """Return (approved_obsidian_filenames, error_messages)."""
    names: List[str] = []
    errors: List[str] = []
    for manifest_path, approve_ids in image_approves:
        mp = Path(manifest_path).expanduser()
        if not mp.is_file():
            errors.append(f"UNREFERENCED_APPROVED_IMAGE: 找不到图片 manifest：{mp}")
            continue
        try:
            manifest = json.loads(mp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"UNREFERENCED_APPROVED_IMAGE: manifest 解析失败：{exc}")
            continue
        by_id = {
            c.get("candidateId"): c
            for c in (manifest.get("candidates") or [])
            if isinstance(c, dict)
        }
        for cid in approve_ids:
            cand = by_id.get(cid)
            if not cand:
                errors.append(f"UNREFERENCED_APPROVED_IMAGE: manifest 中找不到图片编号 {cid}")
                continue
            obs_name = cand.get("obsidianFilename")
            if not obs_name:
                errors.append(f"UNREFERENCED_APPROVED_IMAGE: 图片 {cid} 缺少 obsidianFilename")
                continue
            names.append(str(obs_name))
    return names, errors


def apply_and_verify(
    vault: Path,
    staged_files: Sequence[Path],
    verify_only_files: Sequence[Path],
    image_approves: Sequence[Tuple[str, List[str]]],
    study_set: str = "知识树",
    moc_json: Optional[str] = None,
    rel_json: Optional[str] = None,
    refresh_digest: bool = True,
    dry_run: bool = False,
    qa_verdict: Optional[str] = None,
    qa_sig: Optional[str] = None,
    owner_override_receipt: Optional[str] = None,
    backup_dir: Optional[str] = None,
    source_skill: Optional[str] = None,
    owner_approval_ref: Optional[str] = None,
    job_id: Optional[str] = None,
    split_ctx: Optional[Dict[str, Any]] = None,
    preread_contract_ctx: Optional[Dict[str, Any]] = None,
    preread_coverage_path: Optional[str] = None,
) -> Dict[str, Any]:
    prewrite_errors: List[str] = []
    error_codes: List[str] = []
    advisory_warnings: List[str] = []
    used_override_flags: Dict[str, List[str]] = {}
    verdict_info_by_stem: Dict[str, Dict[str, Any]] = {}
    staged_sha_by_stem: Dict[str, str] = {}
    missing_mn_ids: List[str] = []
    split_plan_summary: Optional[Dict[str, Any]] = None
    split_backlink_mods: List[Dict[str, Any]] = []

    def _add_prewrite_err(code: str, msg: str) -> None:
        if code not in error_codes:
            error_codes.append(code)
        prewrite_errors.append(f"[{code}] {msg}")

    def _mark_override(stem: str, flag: str) -> None:
        lst = used_override_flags.setdefault(stem, [])
        if flag not in lst:
            lst.append(flag)

    if split_ctx is not None:
        source_skill = split_ctx["sourceSkill"]
        owner_approval_ref = split_ctx["ownerApprovalRef"]

    # Pre-read all staged & verify-only files for pre-write hard gates
    staged_payloads: List[Dict[str, Any]] = []
    referenced_embeds: Set[str] = set()
    total_verdict_targets = len(staged_files) if staged_files else len(verify_only_files)

    for sf in staged_files:
        dest = validate_target_study_path(sf, vault)
        stem = dest.stem
        rel_path = dest.relative_to(vault).as_posix()
        raw_bytes = sf.read_bytes()
        staged_sha = qa_verify.compute_bytes_sha256(raw_bytes)
        staged_sha_by_stem[stem] = staged_sha
        staged_text = raw_bytes.decode("utf-8")
        staged_meta, staged_body = study_lint.parse_study_frontmatter(staged_text)

        existed = dest.is_file()
        existing_text = dest.read_text(encoding="utf-8") if existed else ""
        prev_meta, prev_body = (
            study_lint.parse_study_frontmatter(existing_text) if existed else ({}, "")
        )
        prev_publish = prev_meta.get("publish") is True if existed else False
        effective_publish = (
            (staged_meta.get("publish") is True)
            if staged_meta.get("publish") is not None
            else prev_publish
        )

        referenced_embeds.update(extract_embedded_filenames(staged_text))

        # Gate A0: preread-contract hygiene guard (no prereadCoverage: / temp paths)
        if preread_contract_ctx is not None:
            for hcode, hmsg in check_preread_draft_hygiene(staged_text):
                _add_prewrite_err(hcode, f"{stem}: {hmsg}")

        # Gate A: Ed25519 QA verdict verification (required in non-dry-run, or whenever provided)
        if not dry_run or qa_verdict:
            vp, sp = resolve_verdict_path_for_file(qa_verdict, qa_sig, stem, total_verdict_targets)
            if vp is None:
                _add_prewrite_err("QA_VERDICT_REQUIRED", f"{stem}: 缺少必填 --qa-verdict 放行回执")
            else:
                vres = qa_verify.verify_verdict(
                    vp,
                    sp,
                    expected_stage="topic_output",
                    expected_artifact_sha256=staged_sha,
                    expected_packet_sha256=(
                        split_ctx["manifestSha256"] if split_ctx is not None else None
                    ),
                    expected_preread_contract_sha256=(
                        preread_contract_ctx["contractSha256"]
                        if preread_contract_ctx is not None
                        else None
                    ),
                    require_public_redaction=effective_publish,
                )
                if not vres.get("ok"):
                    _add_prewrite_err(
                        str(vres.get("code") or "QA_VERDICT_INVALID"),
                        f"{stem}: QA 放行回执验签失败：{vres.get('error')}",
                    )
                else:
                    verdict_info_by_stem[stem] = vres

        # Gate B: Public redaction check when effective_publish is True
        if effective_publish:
            rres = qa_verify.check_public_redaction(staged_text)
            if not rres.get("ok"):
                code = str(rres.get("code") or "PUBLIC_REDACTION_BLOCKED")
                if code == "PUBLIC_REDACTION_BLOCKED" or rres.get("hits"):
                    hit_desc = ", ".join(
                        f"{h['category']}:{h['matched']}(L{h['line']})"
                        for h in (rres.get("hits") or [])[:5]
                    )
                    _add_prewrite_err(
                        "PUBLIC_REDACTION_BLOCKED",
                        f"{stem}: 公开稿命中私有脱敏词表：{hit_desc}",
                    )
                else:
                    _add_prewrite_err(
                        code,
                        f"{stem}: 公网脱敏词表检查失败：{rres.get('error')}",
                    )

        # Gate C: No unauthorized direct promotion/creation as 常青
        staged_status = staged_meta.get("status") or ""
        prev_status = prev_meta.get("status") or ""
        if staged_status == "常青" and (not existed or prev_status != "常青"):
            ok_ovr, matched_flag, err = check_override_flag(
                owner_override_receipt,
                artifact_sha256=staged_sha,
                allowed_flags=("allow_evergreen",),
            )
            if not ok_ovr:
                _add_prewrite_err(
                    "EVERGREEN_PROMOTION_BLOCKED",
                    f"{stem}: 禁止无授权直接写入「状态: 常青」：{err}",
                )
            elif matched_flag:
                _mark_override(stem, matched_flag)

        # Gate D: Major refactor / footnote deletion guard on overwrite
        split_verdict_ok = split_ctx is not None and (
            stem in verdict_info_by_stem or (dry_run and not qa_verdict)
        )
        if existed:
            prev_lines = count_nonempty_body_lines(prev_body)
            new_lines = count_nonempty_body_lines(staged_body)
            prev_fns = extract_footnote_def_ids(prev_body)
            new_fns = extract_footnote_def_ids(staged_body)
            removed_fns = sorted(prev_fns - new_fns)
            line_drop_ratio = (
                (prev_lines - new_lines) / prev_lines if prev_lines > 0 else 0.0
            )
            if line_drop_ratio >= 0.30 or removed_fns:
                if split_verdict_ok and stem == split_ctx["sourceStagedStem"]:
                    advisory_warnings.append(
                        f"{stem}: ob-topic-split 已自动豁免 sourceTopic allow_major_refactor（overrideUsed=false）"
                    )
                else:
                    reasons: List[str] = []
                    if line_drop_ratio >= 0.30:
                        reasons.append(
                            f"正文非空行删减 {line_drop_ratio:.1%} ({prev_lines}→{new_lines})"
                        )
                    if removed_fns:
                        reasons.append(f"删除既有脚注编号 {','.join(removed_fns)}")
                    ok_ovr, matched_flag, err = check_override_flag(
                        owner_override_receipt,
                        artifact_sha256=staged_sha,
                        allowed_flags=("allow_major_refactor",),
                    )
                    if not ok_ovr:
                        _add_prewrite_err(
                            "MAJOR_REFACTOR_BLOCKED",
                            f"{stem}: 触发大面积删段/删脚注保护（{'；'.join(reasons)}）：{err}",
                        )
                    elif matched_flag:
                        _mark_override(stem, matched_flag)
        else:
            # Gate E: Duplicate topic detection on new file creation
            dup_details = find_duplicate_topic_hits_detail(vault, stem, staged_meta, staged_body)
            if split_verdict_ok and stem in split_ctx["targetStagedStems"]:
                src_stem = split_ctx["sourceStagedStem"]
                src_staged_p = split_ctx["sourceStagedPath"]
                non_exempt: List[Dict[str, Any]] = []
                exempt_cnt = 0
                src_checked = False
                for h in dup_details:
                    if h["stem"] == src_stem and src_staged_p.is_file():
                        src_checked = True
                        try:
                            ns_text = src_staged_p.read_text(encoding="utf-8")
                        except OSError:
                            ns_text = ""
                        if ns_text:
                            ns_meta, ns_body = study_lint.parse_study_frontmatter(ns_text)
                            ns_hit = _compare_duplicate_topic(
                                staged_meta, staged_body, src_stem, ns_meta, ns_body
                            )
                            if ns_hit and ns_hit["same_name"]:
                                non_exempt.append(ns_hit)
                            else:
                                exempt_cnt += 1
                            continue
                    if not h["same_name"] and h["same_root"]:
                        exempt_cnt += 1
                    else:
                        non_exempt.append(h)
                if not src_checked and src_staged_p.is_file():
                    try:
                        ns_text = src_staged_p.read_text(encoding="utf-8")
                    except OSError:
                        ns_text = ""
                    if ns_text:
                        ns_meta, ns_body = study_lint.parse_study_frontmatter(ns_text)
                        ns_hit = _compare_duplicate_topic(
                            staged_meta, staged_body, src_stem, ns_meta, ns_body
                        )
                        if ns_hit and ns_hit["same_name"]:
                            non_exempt.append(ns_hit)
                if exempt_cnt > 0:
                    advisory_warnings.append(
                        f"{stem}: ob-topic-split 已自动豁免 targetTopic 同根/旧 sourceTopic 别名重合 allow_duplicate_topic（{exempt_cnt} 处，overrideUsed=false）"
                    )
                dup_hits = [h["desc"] for h in non_exempt]
            else:
                dup_hits = [h["desc"] for h in dup_details]
            if dup_hits:
                ok_ovr, matched_flag, err = check_override_flag(
                    owner_override_receipt,
                    artifact_sha256=staged_sha,
                    allowed_flags=("allow_duplicate_topic",),
                )
                if not ok_ovr:
                    _add_prewrite_err(
                        "DUPLICATE_TOPIC_BLOCKED",
                        f"{stem}: 疑似重复建文（命中：{'; '.join(dup_hits)}）：{err}",
                    )
                elif matched_flag:
                    _mark_override(stem, matched_flag)

        # Gate F: --no-digest requires owner override (non-dry-run)
        if not refresh_digest and not dry_run:
            ok_ovr, matched_flag, err = check_override_flag(
                owner_override_receipt,
                artifact_sha256=staged_sha,
                allowed_flags=("no_digest", "allow_offline"),
            )
            if not ok_ovr:
                _add_prewrite_err(
                    "NO_DIGEST_REQUIRES_OVERRIDE",
                    f"{stem}: 跳过 mn_cited_digest 刷新需要人工逃生回执（no_digest/allow_offline）：{err}",
                )
            elif matched_flag:
                _mark_override(stem, matched_flag)

        staged_payloads.append(
            {
                "sf": sf,
                "dest": dest,
                "stem": stem,
                "rel_path": rel_path,
                "staged_sha": staged_sha,
                "staged_text": staged_text,
                "existed": existed,
                "existing_text": existing_text,
                "prev_publish": prev_publish,
                "effective_publish": effective_publish,
            }
        )

    # Also inspect verify-only files for image references & verdict if no staged files
    for vf in verify_only_files:
        cur_text = vf.read_text(encoding="utf-8")
        referenced_embeds.update(extract_embedded_filenames(cur_text))
        if not staged_files:
            stem = vf.stem
            vf_sha = qa_verify.compute_file_sha256(vf)
            staged_sha_by_stem[stem] = vf_sha
            cur_meta, _ = study_lint.parse_study_frontmatter(cur_text)
            eff_pub = cur_meta.get("publish") is True
            if preread_contract_ctx is not None:
                for hcode, hmsg in check_preread_draft_hygiene(cur_text):
                    _add_prewrite_err(hcode, f"{stem}: {hmsg}")
            if not dry_run or qa_verdict:
                vp, sp = resolve_verdict_path_for_file(qa_verdict, qa_sig, stem, total_verdict_targets)
                if vp is None:
                    _add_prewrite_err("QA_VERDICT_REQUIRED", f"{stem}: 缺少必填 --qa-verdict 放行回执")
                else:
                    vres = qa_verify.verify_verdict(
                        vp,
                        sp,
                        expected_stage="topic_output",
                        expected_artifact_sha256=vf_sha,
                        expected_packet_sha256=(
                            split_ctx["manifestSha256"] if split_ctx is not None else None
                        ),
                        expected_preread_contract_sha256=(
                            preread_contract_ctx["contractSha256"]
                            if preread_contract_ctx is not None
                            else None
                        ),
                        require_public_redaction=eff_pub,
                    )
                    if not vres.get("ok"):
                        _add_prewrite_err(
                            str(vres.get("code") or "QA_VERDICT_INVALID"),
                            f"{stem}: QA 放行回执验签失败：{vres.get('error')}",
                        )
                    else:
                        verdict_info_by_stem[stem] = vres
            if eff_pub:
                rres = qa_verify.check_public_redaction(cur_text)
                if not rres.get("ok"):
                    code = str(rres.get("code") or "PUBLIC_REDACTION_BLOCKED")
                    if code == "PUBLIC_REDACTION_BLOCKED" or rres.get("hits"):
                        _add_prewrite_err(
                            "PUBLIC_REDACTION_BLOCKED",
                            f"{stem}: 公开稿命中私有脱敏词表",
                        )
                    else:
                        _add_prewrite_err(code, f"{stem}: 公网脱敏词表检查失败：{rres.get('error')}")
            if not refresh_digest and not dry_run:
                ok_ovr, matched_flag, err = check_override_flag(
                    owner_override_receipt,
                    artifact_sha256=vf_sha,
                    allowed_flags=("no_digest", "allow_offline"),
                )
                if not ok_ovr:
                    _add_prewrite_err(
                        "NO_DIGEST_REQUIRES_OVERRIDE",
                        f"{stem}: 跳过 mn_cited_digest 刷新需要人工逃生回执（no_digest/allow_offline）：{err}",
                    )
                elif matched_flag:
                    _mark_override(stem, matched_flag)

    # Gate G: Approved image reference consistency (check before committing any image)
    if image_approves:
        approved_names, img_manifest_errs = _collect_approved_image_filenames(image_approves)
        for msg in img_manifest_errs:
            _add_prewrite_err("UNREFERENCED_APPROVED_IMAGE", msg)
        for obs_name in approved_names:
            if obs_name not in referenced_embeds:
                _add_prewrite_err(
                    "UNREFERENCED_APPROVED_IMAGE",
                    f"批准落盘的图片 {obs_name} 未在任何待写/待验收正文中被 ![[...]] 引用",
                )

    # Gate G2: Verify referenced preread_svg assets (fail-closed on missing or SHA mismatch)
    preread_svgs_to_commit: List[Tuple[Path, Path, str, str]] = []
    if preread_contract_ctx is not None:
        img_dir = vault / "01_附件" / "image"
        for svg in preread_contract_ctx["prereadSvgs"]:
            vname = svg["vaultFilename"]
            if vname not in referenced_embeds:
                continue
            raw_asset = svg.get("assetPath")
            expected_sha = svg.get("sha256")
            if not isinstance(raw_asset, str) or not raw_asset.strip():
                _add_prewrite_err(
                    "PREREAD_SVG_MISSING",
                    f"preread_svg {svg['id']} ({vname}) 缺少有效的 assetPath",
                )
                continue
            asset_p = Path(raw_asset).expanduser()
            if not asset_p.is_file():
                _add_prewrite_err(
                    "PREREAD_SVG_MISSING",
                    f"preread_svg {svg['id']} ({vname}) 源文件不存在或不是普通文件：{asset_p}",
                )
                continue
            if not isinstance(expected_sha, str) or not qa_verify.SHA256_HEX_RE.match(expected_sha):
                _add_prewrite_err(
                    "PREREAD_SVG_SHA_MISMATCH",
                    f"preread_svg {svg['id']} ({vname}) 契约中的 sha256 非法：{expected_sha!r}",
                )
                continue
            actual_sha = qa_verify.compute_file_sha256(asset_p)
            if actual_sha != expected_sha:
                _add_prewrite_err(
                    "PREREAD_SVG_SHA_MISMATCH",
                    f"preread_svg {svg['id']} ({vname}) SHA-256 不一致（预期 {expected_sha}，实际 {actual_sha}）",
                )
                continue
            preread_svgs_to_commit.append((asset_p, img_dir / vname, vname, expected_sha))

    # Gate H: Split-mode zero MN card loss gate & backlink migration plan
    if split_ctx is not None:
        old_mn = extract_mn_uuids(split_ctx["sourceVaultPath"].read_text(encoding="utf-8"))
        new_mn: Set[str] = set()
        for tp in split_ctx["targetStagedByRef"].values():
            new_mn.update(extract_mn_uuids(tp.read_text(encoding="utf-8")))
        dropped_mn = set(split_ctx["explicitlyDroppedMnIds"])
        missing_mn_ids = sorted(old_mn - new_mn - dropped_mn)
        if missing_mn_ids:
            _add_prewrite_err(
                "SPLIT_MN_CARD_LOSS",
                f"拆分导致 {len(missing_mn_ids)} 张原 MN 卡片丢失（未出现在 targetTopics 且未列入 explicitlyDroppedMnIds）：{','.join(missing_mn_ids[:10])}",
            )

        staged_dest_set = {item["dest"].resolve() for item in staged_payloads}
        split_backlink_mods, plan_errs, split_plan_summary = plan_split_backlink_migrations(
            vault, split_ctx, staged_dest_set
        )
        for pcode, pmsg in plan_errs:
            _add_prewrite_err(pcode, pmsg)

    if prewrite_errors:
        fail_res: Dict[str, Any] = {
            "ok": False,
            "dry_run": dry_run,
            "vault": str(vault),
            "committed_images": [],
            "notes": [],
            "blocking_errors": prewrite_errors,
            "error_codes": error_codes,
            "advisory_warnings": advisory_warnings,
            "publish_notes": [],
            "write_events": [],
        }
        if missing_mn_ids:
            fail_res["missingMnIds"] = missing_mn_ids
        if split_plan_summary is not None:
            fail_res["split"] = {
                "sourceTopic": split_ctx["sourceTopic"],
                "targetTopics": split_ctx["targetTopics"],
                "splitManifestSha256": split_ctx["manifestSha256"],
                "backlinkPlan": split_plan_summary,
                "rewrittenBacklinkFiles": [],
            }
        return fail_res

    # All pre-write gates passed -> now commit images, backup existing notes, and write
    committed_images: List[Dict[str, Any]] = []
    if image_approves:
        for manifest_path, approve_ids in image_approves:
            if dry_run:
                committed_images.append(
                    {
                        "manifest": manifest_path,
                        "approve": approve_ids,
                        "status": "dry-run",
                    }
                )
            else:
                res = card_images.commit_approved_images(manifest_path, approve_ids, vault)
                committed_images.extend(res.get("committed") or [])

    committed_preread_svgs: List[str] = []
    for src_svg, dest_svg, vname, _expected_sha in preread_svgs_to_commit:
        if dry_run:
            committed_preread_svgs.append(vname)
        else:
            commit_preread_svg_atomic(src_svg, dest_svg)
            if not dest_svg.is_file():
                raise RuntimeError(f"preread_svg 落盘后校验失败，文件不存在：{dest_svg}")
            committed_preread_svgs.append(vname)

    note_records: Dict[str, Dict[str, Any]] = {}
    expected_hashes: Dict[str, str] = {}
    publish_rel_paths: List[str] = []

    study_dir = vault / "05_Study"
    bdir_path = Path(backup_dir).expanduser() if backup_dir else None
    if not dry_run:
        study_dir.mkdir(parents=True, exist_ok=True)

    # 1. Backup & apply staged files
    staged_rollbacks: List[Tuple[Path, bool, Optional[Path]]] = []
    backlink_rollbacks: List[Tuple[Path, Path]] = []
    rewritten_backlink_files: List[str] = []

    for item in staged_payloads:
        dest = item["dest"]
        rel_path = item["rel_path"]
        stem = item["stem"]
        staged_text = item["staged_text"]
        existed = item["existed"]
        prev_publish = item["prev_publish"]
        preserved_fields: List[str] = []
        backup_path_str: Optional[str] = None

        if existed:
            staged_text, preserved_fields = preserve_existing_fields(staged_text, item["existing_text"])
            if not dry_run:
                bp = backup_existing_note(dest, vault, bdir_path)
                backup_path_str = str(bp)

        if not dry_run:
            staged_rollbacks.append((dest, existed, Path(backup_path_str) if backup_path_str else None))
            dest.write_text(staged_text, encoding="utf-8")

        expected_hashes[stem] = sha256_text(staged_text)
        note_records[stem] = {
            "stem": stem,
            "rel_path": rel_path,
            "dest_path": str(dest),
            "action": "dry-run" if dry_run else ("updated" if existed else "created"),
            "preserved_fields": preserved_fields,
            "prev_publish": prev_publish,
            "backupPath": backup_path_str,
            "staged_sha256": item["staged_sha"],
            "digest": "",
            "new_cards_remaining": None,
            "mn_broken_links": [],
        }

    # 1b. Backup & apply external backlink migrations (split mode)
    if split_ctx is not None and split_backlink_mods:
        if not dry_run:
            for mod in split_backlink_mods:
                fp = mod["path"]
                rel_p = mod["rel_path"]
                bp = backup_backlink_file(fp, rel_p, vault, bdir_path)
                backlink_rollbacks.append((fp, bp))
                fp.write_text(mod["new_text"], encoding="utf-8")
                rewritten_backlink_files.append(rel_p)
            rewritten_backlink_files.sort()

    # 2. Add verify-only files (already edited in place)
    for vf in verify_only_files:
        stem = vf.stem
        if stem in note_records:
            continue
        rel_path = vf.relative_to(vault).as_posix()
        cur_text = vf.read_text(encoding="utf-8")
        cur_meta, _ = study_lint.parse_study_frontmatter(cur_text)
        expected_hashes[stem] = sha256_text(cur_text)
        note_records[stem] = {
            "stem": stem,
            "rel_path": rel_path,
            "dest_path": str(vf),
            "action": "verified",
            "preserved_fields": [],
            "prev_publish": cur_meta.get("publish") is True,
            "backupPath": None,
            "staged_sha256": staged_sha_by_stem.get(stem, qa_verify.compute_file_sha256(vf)),
            "digest": "",
            "new_cards_remaining": None,
            "mn_broken_links": [],
        }

    touched_stems = set(note_records.keys())

    # 3. Refresh live mn_cited_digest (single MN Bridge fetch for all touched roots)
    digest_error: Optional[str] = None
    blocking_errors: List[str] = []
    if refresh_digest and not dry_run and touched_stems:
        all_roots: List[str] = []
        seen_roots: Set[str] = set()
        for rec in note_records.values():
            txt = Path(rec["dest_path"]).read_text(encoding="utf-8")
            meta, _ = study_lint.parse_study_frontmatter(txt)
            for rid in meta.get("mn_roots") or []:
                u = rid.upper()
                if u not in seen_roots:
                    seen_roots.add(u)
                    all_roots.append(u)

        if all_roots:
            try:
                moc_path, rel_path_mn, _ = sync_check.resolve_data_source(moc_json, rel_json)
                moc_data, rel_data = sync_check.load_indices(moc_path, rel_path_mn, study_set)
                graph = sync_check.build_mn_graph(moc_data, rel_data)
                studies = sync_check.scan_study_notes(vault, graph["top_roots_by_id"])
                sync_report = sync_check.evaluate_sync(graph, studies, all_roots)

                by_stem = {item["study_stem"]: item for item in sync_report.get("tier1") or []}
                for stem, rec in note_records.items():
                    t1 = by_stem.get(stem)
                    if not t1:
                        continue
                    live_digest = t1.get("live_cited_digest") or ""
                    rec["new_cards_remaining"] = len(t1.get("new_cards") or [])
                    rec["mn_broken_links"] = list(t1.get("broken_links") or [])
                    if live_digest:
                        dest_p = Path(rec["dest_path"])
                        cur_txt = dest_p.read_text(encoding="utf-8")
                        upd_txt = upsert_scalar_fm_field(cur_txt, "mn_cited_digest", live_digest)
                        if upd_txt != cur_txt:
                            dest_p.write_text(upd_txt, encoding="utf-8")
                        expected_hashes[stem] = sha256_text(upd_txt)
                        rec["digest"] = live_digest
            except Exception as exc:  # pragma: no cover - surfaced in report
                digest_error = str(exc)

    if digest_error:
        # Digest failure is now a hard block unless allow_offline override receipt is valid for all touched notes
        all_overridden = True
        for stem, rec in note_records.items():
            ok_ovr, matched_flag, _ = check_override_flag(
                owner_override_receipt,
                artifact_sha256=rec["staged_sha256"],
                allowed_flags=("allow_offline", "no_digest"),
            )
            if ok_ovr and matched_flag:
                _mark_override(stem, matched_flag)
            else:
                all_overridden = False
        if all_overridden and note_records:
            advisory_warnings.append(
                f"mn_cited_digest 实时刷新失败（已凭人工逃生回执放行）：{digest_error}"
            )
        else:
            if "MN_DIGEST_FAILED" not in error_codes:
                error_codes.append("MN_DIGEST_FAILED")
            blocking_errors.append(
                f"[MN_DIGEST_FAILED] mn_cited_digest 实时刷新失败（需 allow_offline 人工逃生回执）：{digest_error}"
            )

    # 4. Disk readback + per-note mechanical verification
    for stem, rec in sorted(note_records.items()):
        dest_p = Path(rec["dest_path"])
        if dry_run:
            match_sf = next((sf for sf in staged_files if sf.stem == stem), None)
            disk_text = match_sf.read_text(encoding="utf-8") if match_sf else dest_p.read_text(encoding="utf-8")
            rec["sha256_ok"] = True
            rec["final_sha256"] = qa_verify.compute_bytes_sha256(disk_text.encode("utf-8"))
        else:
            disk_bytes = dest_p.read_bytes()
            disk_text = disk_bytes.decode("utf-8")
            actual_hash = sha256_text(disk_text)
            rec["final_sha256"] = qa_verify.compute_bytes_sha256(disk_bytes)
            rec["sha256_ok"] = actual_hash == expected_hashes[stem]
            if not rec["sha256_ok"]:
                blocking_errors.append(f"{stem}: 磁盘回读 SHA256 不一致")

        meta, body = study_lint.parse_study_frontmatter(disk_text)
        details = study_lint.extract_body_details(body)
        h2s = [h["text"] for h in details["headings"] if h["level"] == 2 and h["text"] != "开放问题"]
        rec["status"] = meta.get("status") or "(缺失)"
        rec["publish"] = meta.get("publish") is True
        rec["h2_count"] = len(h2s)
        rec["max_h2_len"] = max((len(h) for h in h2s), default=0)

        if rec["publish"] or rec["prev_publish"]:
            publish_rel_paths.append(rec["rel_path"])

        hygiene = check_prose_mn_hygiene(disk_text)
        if hygiene["has_top_mn_entry"]:
            blocking_errors.append(f"{stem}: 正文含禁止的顶部 MarginNote 入口引文块")
        if hygiene["inline_mn_link_lines"]:
            lines_s = ",".join(str(n) for n in hygiene["inline_mn_link_lines"][:5])
            blocking_errors.append(f"{stem}: 正文散文含行内 marginnote4app:// 链接（正文行 {lines_s}）")

        if rec["mn_broken_links"]:
            blocking_errors.append(
                f"{stem}: 存在失效 MN 链接（{len(rec['mn_broken_links'])}）：{','.join(rec['mn_broken_links'][:3])}"
            )
        if rec["new_cards_remaining"] is not None and rec["new_cards_remaining"] > 0:
            advisory_warnings.append(f"{stem}: 尚余 {rec['new_cards_remaining']} 张未入稿 MN 新卡")

    # 5. Vault-wide lint scoped to touched stems (skip in dry-run if new files aren't on disk)
    if not dry_run and touched_stems:
        lint_report = study_lint.lint_vault(vault=vault)
        lint_block, lint_warn = filter_lint_issues_for_stems(lint_report, touched_stems)
        blocking_errors.extend(lint_block)
        advisory_warnings.extend(lint_warn)

    # 5b. Split-mode live-vault broken #H2 link post-write verification (+ atomic rollback on failure)
    broken_h2_links: List[Dict[str, str]] = []
    rolled_back = False
    if split_ctx is not None and not dry_run:
        broken_h2_links = verify_split_post_write_h2_links(vault, split_ctx)
        if broken_h2_links:
            if "SPLIT_BROKEN_H2_LINKS" not in error_codes:
                error_codes.append("SPLIT_BROKEN_H2_LINKS")
            for bl in broken_h2_links[:20]:
                blocking_errors.append(
                    f"[SPLIT_BROKEN_H2_LINKS] {bl['source']}: 失效 #H2 锚点 [[{bl['target']}#{bl['heading']}]]"
                )

    ok = len(blocking_errors) == 0

    if not ok and not dry_run and split_ctx is not None:
        for fp, bp in reversed(backlink_rollbacks):
            if bp.is_file():
                shutil.copy2(bp, fp)
        for dest, existed, bp in reversed(staged_rollbacks):
            if existed and bp is not None and bp.is_file():
                shutil.copy2(bp, dest)
            elif not existed and dest.exists():
                dest.unlink()
        rolled_back = True

    # 6. Post-write audit ledger (only when write + readback succeeded)
    write_events: List[Dict[str, Any]] = []
    if ok and not dry_run:
        for stem, rec in sorted(note_records.items()):
            vinfo = verdict_info_by_stem.get(stem) or {}
            ovr_flags = used_override_flags.get(stem) or []
            evt_meta: Dict[str, Any] = {
                "stagedSha256": rec["staged_sha256"],
                "finalSha256": rec["final_sha256"],
                "backupPath": rec.get("backupPath"),
                "action": rec["action"],
            }
            if source_skill:
                evt_meta["sourceSkill"] = source_skill
            if owner_approval_ref:
                evt_meta["ownerApprovalRef"] = owner_approval_ref
            if split_ctx is not None:
                evt_meta["splitManifestSha256"] = split_ctx["manifestSha256"]
                evt_meta["rewrittenBacklinkFiles"] = list(rewritten_backlink_files)
            if preread_contract_ctx is not None:
                evt_meta["prereadContractSha256"] = preread_contract_ctx["contractSha256"]
                evt_meta["committedPrereadSvgs"] = list(committed_preread_svgs)
            evt = qa_verify.record_write_event(
                stage="topic_output",
                artifact_sha256=rec["staged_sha256"],
                targets=[rec["rel_path"]],
                ticket_id=vinfo.get("ticketId"),
                job_id=job_id,
                override_used=bool(ovr_flags),
                override_flag=",".join(ovr_flags) if ovr_flags else None,
                actor="knowledge-manager",
                meta=evt_meta,
            )
            if evt.get("ok"):
                write_events.append(evt["record"])

    out_res: Dict[str, Any] = {
        "ok": ok,
        "dry_run": dry_run,
        "vault": str(vault),
        "committed_images": committed_images,
        "notes": [note_records[k] for k in sorted(note_records)],
        "blocking_errors": blocking_errors,
        "error_codes": error_codes,
        "advisory_warnings": advisory_warnings,
        "publish_notes": sorted(set(publish_rel_paths)),
        "write_events": write_events,
    }
    if split_ctx is not None:
        out_res["split"] = {
            "sourceTopic": split_ctx["sourceTopic"],
            "targetTopics": split_ctx["targetTopics"],
            "splitManifestSha256": split_ctx["manifestSha256"],
            "backlinkPlan": split_plan_summary,
            "rewrittenBacklinkFiles": rewritten_backlink_files,
            "broken_h2_links": broken_h2_links,
            "rolledBack": rolled_back,
        }
        if broken_h2_links:
            out_res["broken_h2_links"] = broken_h2_links
    if preread_contract_ctx is not None:
        out_res["prereadContractSha256"] = preread_contract_ctx["contractSha256"]
        out_res["committedPrereadSvgs"] = list(committed_preread_svgs)
    return out_res


def render_report(result: Dict[str, Any]) -> str:
    badge = "DRY-RUN" if result["dry_run"] else ("PASS" if result["ok"] else "FAIL")
    lines = [f"## 暂存落盘与回读验收报告（{badge}）"]

    imgs = result.get("committed_images") or []
    if imgs:
        parts = []
        for im in imgs:
            if im.get("status") == "dry-run":
                parts.append(f"dry-run:{','.join(im.get('approve') or [])}")
            else:
                parts.append(f"{im['candidateId']}→`{im['vaultRelativePath']}`[{im['status']}]")
        lines.append(f"- 图片落盘（{len(imgs)}）：" + "；".join(parts))

    lines.append(f"- 笔记回读（{len(result['notes'])} 篇）：")
    for n in result["notes"]:
        pres = f"｜继承:{','.join(n['preserved_fields'])}" if n["preserved_fields"] else ""
        dig = f"｜digest:`{n['digest']}`" if n["digest"] else ""
        nc = f"｜余新卡:{n['new_cards_remaining']}" if n["new_cards_remaining"] is not None else ""
        pub = "pub:true" if n["publish"] else "pub:false"
        sha_s = "OK" if n["sha256_ok"] else "MISMATCH"
        lines.append(
            f"  - [{n['action']}] `{n['rel_path']}`｜{n['status']}｜{pub}｜H2:{n['h2_count']}(max{n['max_h2_len']}字){nc}{dig}{pres}｜回读:{sha_s}"
        )

    if result.get("split"):
        sp = result["split"]
        bp = sp.get("backlinkPlan") or {}
        if result["dry_run"]:
            lines.append(
                f"- 拆分反链预演：影响 {bp.get('affected_file_count', 0)} 个文件，共 {bp.get('replacement_count', 0)} 处替换"
                f"（#H2: {bp.get('h2_replacement_count', 0)}，override: {bp.get('override_replacement_count', 0)}）"
            )
        else:
            rb = "｜已回滚" if sp.get("rolledBack") else ""
            lines.append(
                f"- 拆分反链迁移：改写 {len(sp.get('rewrittenBacklinkFiles') or [])} 个外部文件"
                f"（替换 {bp.get('replacement_count', 0)} 处｜broken_h2_links={len(sp.get('broken_h2_links') or [])}{rb}）"
            )

    if result["blocking_errors"]:
        lines.append(f"- **阻塞异常（{len(result['blocking_errors'])}）**：")
        for err in result["blocking_errors"]:
            lines.append(f"  - [FAIL] {err}")
    else:
        lines.append("- 机械验收：0 项阻塞异常（元数据/纯05_Study双链/脚注配对/图片附件/无正文MN链/回读一致 全通过）")

    if result["advisory_warnings"]:
        lines.append(f"- 提示（{len(result['advisory_warnings'])}）：")
        for w in result["advisory_warnings"]:
            lines.append(f"  - [WARN] {w}")

    if result["publish_notes"]:
        lines.append("- 待自动发布（`publish: true`）：" + " ".join(result["publish_notes"]))

    return "\n".join(lines) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    sync_check.configure_utf8_stdio()
    ap = argparse.ArgumentParser(
        description="将暂存的 05_Study 课题草稿一步落盘：提交获批图片、回写 mn_cited_digest 并执行回读与机械验收"
    )
    ap.add_argument("--staged-dir", help="暂存 Markdown 草稿目录（将落盘该目录下所有 *.md）")
    ap.add_argument("--files", nargs="+", help="指定要落盘的暂存文件（可配合 --staged-dir 使用短文件名）")
    ap.add_argument("--verify-only", nargs="+", help="已原地 edit_file 修改的 05_Study 笔记，一并刷新 digest 与回读验收")
    ap.add_argument(
        "--image-approve",
        action="append",
        default=[],
        help="批准落盘的图片：<manifest.json>:<IMG-01,IMG-02>（可重复传入）",
    )
    ap.add_argument("--vault", help="Obsidian vault 根目录路径（默认自动识别）")
    ap.add_argument("--study-set", default="知识树", help="MarginNote 学习集名称（默认：知识树）")
    ap.add_argument("--moc-json", help="离线/会话级 moc-index.json 路径（可选，主要用于测试）")
    ap.add_argument("--rel-json", help="离线/会话级 relations.json 路径（可选，主要用于测试）")
    ap.add_argument("--qa-verdict", help="知识质检官签发的 qa-verdict.json 路径（多文件时可传目录）")
    ap.add_argument("--qa-sig", help="可选：签名文件 (.sig) 路径，默认同目录 <verdict>.sig")
    ap.add_argument("--owner-override-receipt", help="可选：主人批准的人工逃生回执 owner-override-receipt.json 路径")
    ap.add_argument("--backup-dir", help="可选：覆写前自动备份目录（默认 <vault>/.obsidian/backups/ob-topic-output）")
    ap.add_argument("--source-skill", help="可选：透传至 write-events.jsonl meta.sourceSkill（如 mn-card-diagnose / ob-topic-split）")
    ap.add_argument("--owner-approval-ref", help="可选：透传至 write-events.jsonl meta.ownerApprovalRef（主人确认引用）")
    ap.add_argument("--job-id", help="可选：透传至 write-events.jsonl jobId（Ticket 流水线工单 ID）")
    ap.add_argument("--split-manifest", help="可选：课题拆分 manifest JSON 路径（启用零丢卡、自动豁免与全库 #H2 反链迁移）")
    ap.add_argument("--preread-contract", help="可选：经主人确认的 preread-contract.json 路径（绑定签章并受控落盘 preread_svg）")
    ap.add_argument("--preread-coverage", help="可选：独立 preread-coverage.json 路径（仅留痕参考，绝不写入笔记）")
    ap.add_argument("--no-digest", action="store_true", help="跳过实时 MN 连接与 mn_cited_digest 回写（需人工逃生回执）")
    ap.add_argument("--dry-run", action="store_true", help="仅预演校验，不写入任何图片或笔记")
    ap.add_argument("--json-out", help="将结构化验收结果写入 JSON 文件")
    args = ap.parse_args(argv)

    if not args.staged_dir and not args.files and not args.verify_only:
        ap.error("至少需要指定 --staged-dir、--files 或 --verify-only 之一")

    vault = sync_check.resolve_vault(args.vault)
    staged_files = collect_staged_files(args.staged_dir, args.files)
    verify_only_files = resolve_verify_only_paths(args.verify_only or [], vault)
    image_approves = [parse_image_approve_spec(s) for s in args.image_approve]

    if not staged_files and not verify_only_files:
        raise SystemExit("未找到任何待落盘或待验收的 Markdown 文件。")

    split_ctx: Optional[Dict[str, Any]] = None
    if args.split_manifest:
        loaded = load_and_validate_split_manifest(
            args.split_manifest,
            cli_owner_approval_ref=args.owner_approval_ref,
            cli_source_skill=args.source_skill,
        )
        if loaded.get("ok"):
            loaded = resolve_split_context(loaded, vault, staged_files)
        if not loaded.get("ok"):
            err_code = str(loaded.get("code") or "SPLIT_MANIFEST_INVALID")
            err_msg = str(loaded.get("error") or "split manifest 校验失败")
            fail_result: Dict[str, Any] = {
                "ok": False,
                "dry_run": args.dry_run,
                "vault": str(vault),
                "committed_images": [],
                "notes": [],
                "blocking_errors": [f"[{err_code}] {err_msg}"],
                "error_codes": [err_code],
                "advisory_warnings": [],
                "publish_notes": [],
                "write_events": [],
            }
            if args.json_out:
                out_p = Path(args.json_out).expanduser()
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(json.dumps(fail_result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            sys.stdout.write(render_report(fail_result))
            return 2
        split_ctx = loaded

    preread_contract_ctx: Optional[Dict[str, Any]] = None
    if args.preread_contract:
        pc = load_and_validate_preread_contract(args.preread_contract)
        if not pc.get("ok"):
            err_code = str(pc.get("code") or "PREREAD_CONTRACT_INVALID")
            err_msg = str(pc.get("error") or "preread-contract 校验失败")
            fail_pc: Dict[str, Any] = {
                "ok": False,
                "dry_run": args.dry_run,
                "vault": str(vault),
                "committed_images": [],
                "notes": [],
                "blocking_errors": [f"[{err_code}] {err_msg}"],
                "error_codes": [err_code],
                "advisory_warnings": [],
                "publish_notes": [],
                "write_events": [],
            }
            if args.json_out:
                out_p = Path(args.json_out).expanduser()
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(json.dumps(fail_pc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            sys.stdout.write(render_report(fail_pc))
            return 2
        preread_contract_ctx = pc

    result = apply_and_verify(
        vault=vault,
        staged_files=staged_files,
        verify_only_files=verify_only_files,
        image_approves=image_approves,
        study_set=args.study_set,
        moc_json=args.moc_json,
        rel_json=args.rel_json,
        refresh_digest=not args.no_digest,
        dry_run=args.dry_run,
        qa_verdict=args.qa_verdict,
        qa_sig=args.qa_sig,
        owner_override_receipt=args.owner_override_receipt,
        backup_dir=args.backup_dir,
        source_skill=args.source_skill,
        owner_approval_ref=args.owner_approval_ref,
        job_id=args.job_id,
        split_ctx=split_ctx,
        preread_contract_ctx=preread_contract_ctx,
        preread_coverage_path=args.preread_coverage,
    )

    if args.json_out:
        out_p = Path(args.json_out).expanduser()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    sys.stdout.write(render_report(result))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
