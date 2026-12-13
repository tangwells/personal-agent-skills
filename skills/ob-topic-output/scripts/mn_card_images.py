#!/usr/bin/env python3
"""Read-only image candidate extractor, stager, and Obsidian committer for MarginNote cards.

Identifies visual parts (excerpt_image, image, blank_image, ink) on atomic cards and
their penetrated sourceNoteId cards via mn-bridge, stages preview images for user review,
and commits only approved images into <vault>/01_附件/image/ with stable deduplicated names.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ob_mn_sync_check as sync_check  # noqa: E402

VISUAL_KINDS = {"excerpt_image", "image", "blank_image", "ink"}
BATCH_LIMIT = 200

MIME_EXT_MAP = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/heic": "heic",
}


def load_bridge_config():
    """Load mn-bridge base URL and token without ever printing the token."""
    cfg_dir = Path.home() / ".config" / "mn-bridge"
    token_path = cfg_dir / "token"
    if not token_path.is_file():
        raise SystemExit(
            "未检测到 MarginNote Bridge 凭据（~/.config/mn-bridge/token）；"
            "请先确认 MarginNote 已运行并完成 mn-bridge 连接。"
        )
    token = token_path.read_text(encoding="utf-8").strip()
    if not token:
        raise SystemExit("~/.config/mn-bridge/token 为空，请重新确认 mn-bridge 连接。")

    base_path = cfg_dir / "base"
    base = base_path.read_text(encoding="utf-8").strip().rstrip("/") if base_path.is_file() else ""
    if base:
        return base, token

    for port in range(42340, 42360):
        candidate = f"http://127.0.0.1:{port}/bridge/v1"
        req = urllib.request.Request(f"{candidate}/status", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                data = json.loads(resp.read().decode("utf-8") or "{}")
                if "bridgeApiVersion" in data and "instanceNonce" in data:
                    return candidate, token
        except (urllib.error.URLError, OSError, ValueError):
            continue

    raise SystemExit("未找到 ~/.config/mn-bridge/base 且本机 42340-42359 端口未发现运行中的 MarginNote Bridge。")


def bridge_json(base, token, path, method="GET", body=None, timeout=180):
    """Send an authenticated JSON request to mn-bridge."""
    data = None if body is None else json.dumps(body).encode("utf-8")
    url = base.rstrip("/") + (path if path.startswith("/") else f"/{path}")
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise SystemExit(f"HTTP {exc.code} {path} -> {detail}")
    except urllib.error.URLError as exc:
        raise SystemExit(f"连接 MarginNote Bridge 失败（{exc}）。")


def bridge_bytes(base, token, path, timeout=180):
    """Fetch binary image content from mn-bridge, returning (bytes, content_type)."""
    url = base.rstrip("/") + (path if path.startswith("/") else f"/{path}")
    req = urllib.request.Request(url, method="GET")
    req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content_type = resp.headers.get("Content-Type", "")
            return resp.read(), content_type
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise SystemExit(f"HTTP {exc.code} {path} -> {detail}")
    except urllib.error.URLError as exc:
        raise SystemExit(f"下载 MarginNote 图片失败（{exc}）。")


def fetch_notes_batch(base, token, note_ids):
    """Batch-fetch full note details via POST /notes/batch-get, keyed by uppercase noteid."""
    unique_ids = []
    seen = set()
    for nid in note_ids:
        upper = str(nid or "").strip().upper()
        if upper and upper not in seen:
            seen.add(upper)
            unique_ids.append(upper)

    items_by_id = {}
    for i in range(0, len(unique_ids), BATCH_LIMIT):
        chunk = unique_ids[i : i + BATCH_LIMIT]
        resp = bridge_json(base, token, "/notes/batch-get", method="POST", body={"noteIds": chunk})
        for item in resp.get("items", []):
            nid = str(item.get("noteid") or "").strip().upper()
            if nid:
                items_by_id[nid] = item
    return items_by_id


def mime_to_ext(mime_type):
    """Map a MIME type (optionally with parameters) to a file extension."""
    clean = (mime_type or "").split(";", 1)[0].strip().lower()
    return MIME_EXT_MAP.get(clean, "png")


def sanitize_content_id(content_id, index):
    """Sanitize part contentId for safe cross-platform Obsidian filenames."""
    raw = "" if content_id is None else str(content_id)
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", raw).strip("_")
    if cleaned:
        return cleaned
    return f"p{index}"


def build_obsidian_filename(media_noteid, content_id, index, mime_type):
    """Build deterministic deduplicated filename mn_<8hex>_<contentId>.<ext>."""
    prefix = str(media_noteid or "").strip()[:8].lower() or "00000000"
    cid_part = sanitize_content_id(content_id, index)
    ext = mime_to_ext(mime_type)
    return f"mn_{prefix}_{cid_part}.{ext}"


def append_query_params(path, params):
    """Append/update query parameters on a bridge path without duplicating existing keys."""
    parsed = urllib.parse.urlsplit(path)
    existing = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    merged = dict(existing)
    for k, v in params.items():
        if v is not None:
            merged[k] = str(v)
    query = urllib.parse.urlencode(merged)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, parsed.fragment))


def extract_visual_parts(note_item):
    """Extract deduplicated visual parts from a batch-get note item.

    - Includes excerpt_image, image, blank_image, ink.
    - Deduplicates blank_image + ink at the same index when blank_image is the composite canvas.
    - Marks occluded images to fetch layers=base (preferring occlusionBaseContentPath if present).
    """
    noteid = str(note_item.get("noteid") or "").strip().upper()
    parts = note_item.get("parts") or []

    blank_composite_indices = {
        p.get("index")
        for p in parts
        if p.get("kind") == "blank_image" and (p.get("source") == "blank" or p.get("composite"))
    }

    extracted = []
    for p in parts:
        kind = p.get("kind")
        if kind not in VISUAL_KINDS:
            continue

        content_id = p.get("contentId")
        content_path = p.get("contentPath")
        if not (content_path or content_id):
            continue

        index = p.get("index")
        source = p.get("source") or ""
        if kind == "ink" and source == "blank" and index in blank_composite_indices:
            continue

        has_occlusion = bool(p.get("occlusion") or p.get("occlusionBaseContentPath"))
        layers = "base" if has_occlusion else "composite"
        download_path = (
            p.get("occlusionBaseContentPath")
            or content_path
            or f"/notes/{noteid}/content/{content_id}"
        )

        extracted.append({
            "mediaNoteId": noteid,
            "index": index,
            "kind": kind,
            "source": source,
            "contentId": str(content_id) if content_id is not None else f"p{index}",
            "mimeType": p.get("mimeType") or "image/png",
            "ocrText": (p.get("ocrText") or "").strip(),
            "hasOcclusion": has_occlusion,
            "layers": layers,
            "downloadPath": download_path,
        })
    return extracted


def collect_card_image_candidates(cards, fetch_batch_fn=None):
    """Collect deduplicated visual candidates across cards and their penetrated sourceNoteIds."""
    if fetch_batch_fn is None:
        base, token = load_bridge_config()
        fetch_batch_fn = lambda ids: fetch_notes_batch(base, token, ids)  # noqa: E731

    initial_ids = []
    seen_ids = set()
    for card in cards:
        for raw_id in (card.get("noteid"), card.get("sourceNoteId")):
            upper = str(raw_id or "").strip().upper()
            if upper and upper not in seen_ids:
                seen_ids.add(upper)
                initial_ids.append(upper)

    if not initial_ids:
        return []

    notes_by_id = fetch_batch_fn(initial_ids) or {}

    extra_source_ids = []
    for item in notes_by_id.values():
        src_id = str(item.get("sourceNoteId") or "").strip().upper()
        if src_id and src_id not in notes_by_id and src_id not in extra_source_ids:
            extra_source_ids.append(src_id)
    if extra_source_ids:
        notes_by_id.update(fetch_batch_fn(extra_source_ids) or {})

    candidates = []
    by_key = {}

    for card in cards:
        card_id = str(card.get("noteid") or "").strip().upper()
        if not card_id:
            continue
        card_item = notes_by_id.get(card_id) or {}
        source_id = str(card.get("sourceNoteId") or card_item.get("sourceNoteId") or "").strip().upper()

        targets = [(card_id, "self")]
        if source_id and source_id != card_id:
            targets.append((source_id, "source_card"))

        for media_id, origin_type in targets:
            media_item = notes_by_id.get(media_id)
            if not media_item:
                continue
            for vp in extract_visual_parts(media_item):
                dedup_key = (vp["mediaNoteId"], vp["contentId"])
                if dedup_key in by_key:
                    existing = by_key[dedup_key]
                    if card_id not in existing["referencedByCardIds"]:
                        existing["referencedByCardIds"].append(card_id)
                    continue

                idx_num = len(candidates) + 1
                cand_id = f"IMG-{idx_num:02d}"
                filename = build_obsidian_filename(
                    vp["mediaNoteId"], vp["contentId"], vp["index"], vp["mimeType"]
                )
                entry = {
                    "candidateId": cand_id,
                    "cardNoteId": card_id,
                    "cardTitle": (card.get("title") or card_item.get("title") or "").strip(),
                    "cardRole": card.get("role") or "未分类",
                    "cardOrigin": (card.get("origin") or "").strip(),
                    "originType": origin_type,
                    "mediaNoteId": vp["mediaNoteId"],
                    "partIndex": vp["index"],
                    "kind": vp["kind"],
                    "source": vp["source"],
                    "contentId": vp["contentId"],
                    "mimeType": vp["mimeType"],
                    "ocrText": vp["ocrText"],
                    "hasOcclusion": vp["hasOcclusion"],
                    "layers": vp["layers"],
                    "downloadPath": vp["downloadPath"],
                    "obsidianFilename": filename,
                    "referencedByCardIds": [card_id],
                }
                by_key[dedup_key] = entry
                candidates.append(entry)

    return candidates


def _candidate_download_url_path(cand, max_edge=2048):
    params = {"maxEdge": max_edge}
    if cand.get("hasOcclusion"):
        params["layers"] = "base"
    return append_query_params(cand["downloadPath"], params)


def render_review_markdown(candidates, staging_dir):
    """Render a human-readable review.md with local preview embeds for Step 3 review."""
    lines = [
        "# 原子卡关联图片候选评审",
        "",
        f"- 候选总数：{len(candidates)}",
        f"- 临时目录：`{staging_dir}`",
        "",
        "请确认要保留的图片编号（例如：`IMG-01, IMG-03`），仅获批图片会在第 4 步落盘到 `01_附件/image/`。",
        "",
    ]
    if not candidates:
        lines.append("（未发现关联图片）")
        return "\n".join(lines) + "\n"

    lines += [
        "| 编号 | 来源卡 | 归属 | 类型 | 遮挡处理 | 目标文件名 | OCR/摘要 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for c in candidates:
        title = (c.get("cardTitle") or c.get("cardNoteId", "")[:8]).replace("|", "\\|")
        origin_label = "源卡穿透" if c.get("originType") == "source_card" else "卡片自身"
        occ_label = "去遮挡底图(`base`)" if c.get("hasOcclusion") else "原样"
        ocr_short = " ".join((c.get("ocrText") or "").split())[:60].replace("|", "\\|") or "—"
        lines.append(
            f"| `{c['candidateId']}` | {title} (`{c['cardNoteId'][:8]}`) | {origin_label} | "
            f"`{c['kind']}` | {occ_label} | `{c['obsidianFilename']}` | {ocr_short} |"
        )
    lines.append("")

    for c in candidates:
        title = c.get("cardTitle") or c.get("cardNoteId", "")[:8]
        origin_label = "源卡穿透" if c.get("originType") == "source_card" else "卡片自身"
        lines += [
            f"## {c['candidateId']} · {title}（`{c['kind']}` / {origin_label}）",
            "",
            f"- 目标文件：`01_附件/image/{c['obsidianFilename']}`",
        ]
        if c.get("cardOrigin"):
            lines.append(f"- 出处：{c['cardOrigin']}")
        if c.get("ocrText"):
            lines.append(f"- OCR 文本：{' '.join(c['ocrText'].split())}")
        if c.get("stagedPath"):
            lines.append("")
            lines.append(f"![{c['candidateId']}]({c['stagedPath']})")
        lines.append("")

    return "\n".join(lines) + "\n"


def stage_candidates(candidates, staging_dir, max_edge=2048, fetch_bytes_fn=None):
    """Download candidate images into staging_dir and write manifest.json + review.md."""
    stage_root = Path(staging_dir).expanduser().resolve()
    stage_root.mkdir(parents=True, exist_ok=True)

    if fetch_bytes_fn is None and candidates:
        base, token = load_bridge_config()
        fetch_bytes_fn = lambda path: bridge_bytes(base, token, path)  # noqa: E731

    staged_candidates = []
    seen_by_sha256 = {}
    for cand in candidates:
        entry = dict(cand)
        req_path = _candidate_download_url_path(entry, max_edge=max_edge)
        raw_bytes, content_type = fetch_bytes_fn(req_path)
        digest = hashlib.sha256(raw_bytes).hexdigest()
        if digest in seen_by_sha256:
            existing = seen_by_sha256[digest]
            dup_cards = existing.setdefault("duplicateSourceCards", [])
            card_id = entry.get("cardNoteId")
            if card_id and card_id not in dup_cards:
                dup_cards.append(card_id)
            refs = existing.setdefault("referencedByCardIds", [])
            for ref_id in entry.get("referencedByCardIds") or []:
                if ref_id and ref_id not in refs:
                    refs.append(ref_id)
            continue

        if content_type and content_type.split(";", 1)[0].strip().lower() in MIME_EXT_MAP:
            entry["mimeType"] = content_type.split(";", 1)[0].strip().lower()
            entry["obsidianFilename"] = build_obsidian_filename(
                entry["mediaNoteId"], entry["contentId"], entry["partIndex"], entry["mimeType"]
            )

        entry["candidateId"] = f"IMG-{len(staged_candidates) + 1:02d}"
        staged_file = stage_root / f"{entry['candidateId']}_{entry['obsidianFilename']}"
        staged_file.write_bytes(raw_bytes)
        entry["stagedPath"] = str(staged_file)
        entry["byteSize"] = len(raw_bytes)
        entry["sha256"] = digest
        entry["duplicateSourceCards"] = []
        seen_by_sha256[digest] = entry
        staged_candidates.append(entry)

    manifest_path = stage_root / "manifest.json"
    review_path = stage_root / "review.md"
    manifest_payload = {
        "stagingDir": str(stage_root),
        "candidateCount": len(staged_candidates),
        "candidates": staged_candidates,
    }
    manifest_path.write_text(json.dumps(manifest_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    review_path.write_text(render_review_markdown(staged_candidates, str(stage_root)), encoding="utf-8")

    return {
        "stagingDir": str(stage_root),
        "manifestPath": str(manifest_path),
        "reviewMarkdownPath": str(review_path),
        "candidateCount": len(staged_candidates),
        "candidates": staged_candidates,
    }


def _match_candidate(selector, candidates):
    sel = str(selector or "").strip()
    if not sel:
        return None
    upper = sel.upper()
    for c in candidates:
        if c["candidateId"].upper() == upper:
            return c
        if c["obsidianFilename"].upper() == upper:
            return c
    if upper.isdigit():
        norm_id = f"IMG-{int(upper):02d}"
        for c in candidates:
            if c["candidateId"].upper() == norm_id:
                return c
    return None


def commit_approved_images(manifest_path, approved_ids, vault_path, max_edge=2048, fetch_bytes_fn=None):
    """Commit only user-approved images into <vault>/01_附件/image/, reusing existing files."""
    manifest_file = Path(manifest_path).expanduser().resolve()
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    candidates = manifest.get("candidates") or []

    matched = []
    seen_cid = set()
    for raw_sel in approved_ids:
        for token in re.split(r"[\s,，]+", str(raw_sel or "").strip()):
            if not token:
                continue
            cand = _match_candidate(token, candidates)
            if not cand:
                raise SystemExit(f"在 manifest 中找不到图片候选 {token!r}。")
            if cand["candidateId"] not in seen_cid:
                seen_cid.add(cand["candidateId"])
                matched.append(cand)

    dest_dir = Path(vault_path).expanduser().resolve() / "01_附件" / "image"
    dest_dir.mkdir(parents=True, exist_ok=True)

    committed = []
    for cand in matched:
        dest_file = dest_dir / cand["obsidianFilename"]
        if dest_file.is_file() and dest_file.stat().st_size > 0:
            status = "reused"
        else:
            staged_path = Path(cand.get("stagedPath") or "")
            if staged_path.is_file() and staged_path.stat().st_size > 0:
                shutil.copy2(staged_path, dest_file)
                status = "copied"
            else:
                if fetch_bytes_fn is None:
                    base, token = load_bridge_config()
                    fetch_bytes_fn = lambda path: bridge_bytes(base, token, path)  # noqa: E731
                req_path = _candidate_download_url_path(cand, max_edge=max_edge)
                raw_bytes, _ = fetch_bytes_fn(req_path)
                dest_file.write_bytes(raw_bytes)
                status = "downloaded"

        committed.append({
            "candidateId": cand["candidateId"],
            "obsidianFilename": cand["obsidianFilename"],
            "vaultRelativePath": f"01_附件/image/{cand['obsidianFilename']}",
            "destPath": str(dest_file),
            "status": status,
            "embedMarkdown": f"![[{cand['obsidianFilename']}]]",
            "cardNoteId": cand.get("cardNoteId"),
            "mediaNoteId": cand.get("mediaNoteId"),
            "originType": cand.get("originType"),
        })

    return {
        "destDir": str(dest_dir),
        "committedCount": len(committed),
        "committed": committed,
    }


def _cards_from_bundle_json(bundle_path, only_notes=None):
    payload = json.loads(Path(bundle_path).expanduser().read_text(encoding="utf-8"))
    cards = []
    if payload.get("mode") == "note" and payload.get("note"):
        cards = [payload["note"]]
    elif payload.get("mode") == "roots":
        for b in payload.get("bundles") or []:
            if b.get("root"):
                cards.append(b["root"])
            cards.extend(b.get("cards") or [])
    else:
        if payload.get("root"):
            cards.append(payload["root"])
        cards.extend(payload.get("cards") or [])

    if only_notes:
        allow = {n.strip().upper() for n in only_notes if n.strip()}
        filtered = []
        for c in cards:
            nid = str(c.get("noteid") or "").strip().upper()
            if nid in allow or any(nid.startswith(a) for a in allow if len(a) >= 8):
                filtered.append(c)
        return filtered
    return cards


def main(argv=None):
    sync_check.configure_utf8_stdio()
    ap = argparse.ArgumentParser(description="提取、暂存评审并落盘 MarginNote 原子卡关联图片到 Obsidian")
    sub = ap.add_subparsers(dest="command", required=True)

    scan_p = sub.add_parser("scan", help="扫描卡片及源卡关联图片，可选下载到临时评审目录")
    src_group = scan_p.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--bundle-json", help="mn_live_query.py --json-out 输出的 JSON 文件路径")
    src_group.add_argument("--notes", nargs="+", help="直接指定一个或多个卡片 UUID")
    scan_p.add_argument("--only-notes", nargs="+", help="仅筛选指定的卡片 UUID（用于 Delta Sync 新增卡增量扫图）")
    scan_p.add_argument("--stage-dir", help="将候选图片与 review.md 暂存到指定临时目录")
    scan_p.add_argument("--max-edge", type=int, default=2048, help="图片最长边限制（默认 2048）")
    scan_p.add_argument("--json-out", help="将扫描或暂存结果写入 JSON 文件")

    commit_p = sub.add_parser("commit", help="仅将用户批准的图片正式落盘到 Obsidian 01_附件/image/")
    commit_p.add_argument("--manifest", required=True, help="scan --stage-dir 生成的 manifest.json 路径")
    commit_p.add_argument("--approve", nargs="+", required=True, help="用户批准的图片编号（如 IMG-01 2）或文件名")
    commit_p.add_argument("--vault", help="Obsidian vault 路径（默认自动识别）")
    commit_p.add_argument("--max-edge", type=int, default=2048, help="兜底拉取时的图片最长边限制（默认 2048）")
    commit_p.add_argument("--json-out", help="将落盘结果写入 JSON 文件")

    args = ap.parse_args(argv)

    if args.command == "scan":
        if args.bundle_json:
            cards = _cards_from_bundle_json(args.bundle_json, only_notes=args.only_notes)
        else:
            cards = [{"noteid": n.strip().upper()} for n in args.notes if n.strip()]
            if args.only_notes:
                allow = {n.strip().upper() for n in args.only_notes if n.strip()}
                cards = [c for c in cards if c["noteid"] in allow]

        candidates = collect_card_image_candidates(cards)
        if args.stage_dir:
            result = stage_candidates(candidates, args.stage_dir, max_edge=args.max_edge)
        else:
            result = {"candidateCount": len(candidates), "candidates": candidates}

        if args.json_out:
            out_path = Path(args.json_out).expanduser()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        sys.stdout.write(render_review_markdown(result["candidates"], result.get("stagingDir", "未暂存")))
        return 0

    vault_path = sync_check.resolve_vault(args.vault)
    result = commit_approved_images(args.manifest, args.approve, vault_path, max_edge=args.max_edge)
    if args.json_out:
        out_path = Path(args.json_out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    for item in result["committed"]:
        sys.stdout.write(f"- [{item['status']}] {item['candidateId']} -> {item['vaultRelativePath']} ({item['embedMarkdown']})\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
