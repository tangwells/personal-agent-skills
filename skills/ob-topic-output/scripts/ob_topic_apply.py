#!/usr/bin/env python3
"""Apply staged 05_Study drafts, commit approved MN images, refresh mn_cited_digest,
and run mechanical disk readback + evergreen lint checks in a single command.

Designed to eliminate double full-text generation (preview -> write_file) and multi-turn
post-write readback / digest round-trips in ob-topic-output.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mn_card_images as card_images  # noqa: E402
import ob_mn_sync_check as sync_check  # noqa: E402
import ob_study_lint as study_lint  # noqa: E402


FM_KEY_RE = re.compile(r"^([A-Za-z0-9_\-\u4e00-\u9fff]+)\s*:\s*(.*)$")
FOOTNOTE_DEF_LINE_RE = re.compile(r"^\s*\[\^[^\]]+\]:")
TOP_MN_ENTRY_RE = re.compile(r"^\s*>\s*.*marginnote.*入口", re.IGNORECASE)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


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
    for x in iss.get("long_h2_headings") or []:
        if x["stem"] in stems:
            warnings.append(f"{x['stem']}: 长 H2({x['length']}字>28)「{x['heading']}」")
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
) -> Dict[str, Any]:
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

    note_records: Dict[str, Dict[str, Any]] = {}
    expected_hashes: Dict[str, str] = {}
    publish_rel_paths: List[str] = []

    study_dir = vault / "05_Study"
    if not dry_run:
        study_dir.mkdir(parents=True, exist_ok=True)

    # 1. Apply staged files
    for sf in staged_files:
        dest = validate_target_study_path(sf, vault)
        rel_path = dest.relative_to(vault).as_posix()
        stem = dest.stem
        staged_text = sf.read_text(encoding="utf-8")
        existed = dest.is_file()
        prev_publish = False
        preserved_fields: List[str] = []
        if existed:
            existing_text = dest.read_text(encoding="utf-8")
            prev_meta, _ = study_lint.parse_study_frontmatter(existing_text)
            prev_publish = prev_meta.get("publish") is True
            staged_text, preserved_fields = preserve_existing_fields(staged_text, existing_text)

        if not dry_run:
            dest.write_text(staged_text, encoding="utf-8")

        expected_hashes[stem] = sha256_text(staged_text)
        note_records[stem] = {
            "stem": stem,
            "rel_path": rel_path,
            "dest_path": str(dest),
            "action": "dry-run" if dry_run else ("updated" if existed else "created"),
            "preserved_fields": preserved_fields,
            "prev_publish": prev_publish,
            "digest": "",
            "new_cards_remaining": None,
            "mn_broken_links": [],
        }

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
            "digest": "",
            "new_cards_remaining": None,
            "mn_broken_links": [],
        }

    touched_stems = set(note_records.keys())

    # 3. Refresh live mn_cited_digest (single MN Bridge fetch for all touched roots)
    digest_error: Optional[str] = None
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

    # 4. Disk readback + per-note mechanical verification
    blocking_errors: List[str] = []
    advisory_warnings: List[str] = []

    if digest_error:
        advisory_warnings.append(f"mn_cited_digest 实时刷新失败（保留已落盘文件）：{digest_error}")

    for stem, rec in sorted(note_records.items()):
        dest_p = Path(rec["dest_path"])
        if dry_run:
            # Verify staged content directly in memory
            match_sf = next((sf for sf in staged_files if sf.stem == stem), None)
            disk_text = match_sf.read_text(encoding="utf-8") if match_sf else dest_p.read_text(encoding="utf-8")
            rec["sha256_ok"] = True
        else:
            disk_text = dest_p.read_text(encoding="utf-8")
            actual_hash = sha256_text(disk_text)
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

    return {
        "ok": len(blocking_errors) == 0,
        "dry_run": dry_run,
        "vault": str(vault),
        "committed_images": committed_images,
        "notes": [note_records[k] for k in sorted(note_records)],
        "blocking_errors": blocking_errors,
        "advisory_warnings": advisory_warnings,
        "publish_notes": sorted(set(publish_rel_paths)),
    }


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
    ap.add_argument("--no-digest", action="store_true", help="跳过实时 MN 连接与 mn_cited_digest 回写")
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
    )

    if args.json_out:
        out_p = Path(args.json_out).expanduser()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    sys.stdout.write(render_report(result))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
