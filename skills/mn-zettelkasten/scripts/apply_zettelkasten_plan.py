#!/usr/bin/env python3
"""Execute a validated mn-zettelkasten plan against MarginNote Bridge with automatic readback.

Always runs live audit_zettelkasten_plan first. Writes nothing unless --confirm is passed.
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from audit_zettelkasten_plan import (  # noqa: E402
    DEFAULT_DISCIPLINE_TAGS,
    audit_plan,
    bridge,
    build_live_state,
    cfg,
    fetch_notes,
    fetch_tree,
    find_study_set,
    load_discipline_tags,
)
from mn_relation_index import is_review_comment


MOVE_BATCH = 50
DELETE_BATCH = 50


NOTE_ALIAS_URL_RE = re.compile(r"marginnote4app://note/(\$alias:[A-Za-z0-9_.-]+)")


def resolve_alias(val, alias_map):
    return alias_map.get(val, val)


def resolve_alias_links(text, alias_map):
    """Replace marginnote4app://note/$alias:... placeholders with created 36-char UUIDs."""
    if not text or not alias_map or "$alias:" not in text:
        return text

    def _sub(match):
        alias = match.group(1)
        real_id = alias_map.get(alias)
        return "marginnote4app://note/" + real_id if real_id else match.group(0)

    return NOTE_ALIAS_URL_RE.sub(_sub, text)


def is_virtual_document(doc):
    title = (doc.get("title") or "").strip()
    md5 = (doc.get("bookmd5") or "").strip()
    if doc.get("isVirtual"):
        return True
    if title.startswith("虚拟文档") or title.lower().startswith("virtual"):
        return True
    if len(md5) == 64 and md5[:32] == md5[32:]:
        return True
    return False


def select_prepare_document(doc_items):
    """Pick a real, locally available document for /bundles/prepare."""
    valid = [d for d in (doc_items or []) if d.get("bookmd5")]
    if not valid:
        return None
    normal_real = [
        d
        for d in valid
        if d.get("sourceState") != "missing_file" and not is_virtual_document(d)
    ]
    if normal_real:
        return next((d for d in normal_real if d.get("isMain")), None) or normal_real[0]
    real = [d for d in valid if not is_virtual_document(d)]
    if real:
        return next((d for d in real if d.get("isMain")), None) or real[0]
    return next((d for d in valid if d.get("isMain")), None) or valid[0]


def take_snapshots(base, token, study_set_id, source_study_set_titles):
    snapshots = []
    ss_snap = bridge(
        base,
        token,
        "/study-sets/%s/snapshots" % study_set_id,
        "POST",
        {"description": "mn-zettelkasten 执行前自动快照"},
    )
    snapshots.append(
        {
            "studySetId": study_set_id,
            "snapshotId": ss_snap.get("snapshotId"),
            "created": ss_snap.get("created"),
            "warnings": ss_snap.get("warnings") or [],
        }
    )
    for title in source_study_set_titles or []:
        src_ss = find_study_set(base, token, title)
        snap = bridge(
            base,
            token,
            "/study-sets/%s/snapshots" % src_ss["topicid"],
            "POST",
            {"description": "mn-zettelkasten 源学习集快照"},
        )
        snapshots.append(
            {
                "studySet": title,
                "studySetId": src_ss["topicid"],
                "snapshotId": snap.get("snapshotId"),
                "created": snap.get("created"),
                "warnings": snap.get("warnings") or [],
            }
        )
    return snapshots


def apply_plan(
    plan,
    study_set_title,
    discipline_tags_path,
    dry_run=False,
    confirm=False,
):
    discipline_tags = load_discipline_tags(discipline_tags_path)
    target_ss_title = plan.get("studySet") or study_set_title
    state = build_live_state(target_ss_title, plan)
    report = audit_plan(plan, state, discipline_tags)
    if not report["ok"]:
        return {"ok": False, "stage": "audit", "audit": report}, 1

    if dry_run or not confirm:
        return {
            "ok": True,
            "dryRun": True,
            "confirmPassed": confirm,
            "message": "Audit passed; no writes executed (pass --confirm without --dry-run to apply).",
            "audit": report,
        }, 0

    base, token = cfg("base").rstrip("/"), cfg("token")
    topicid = state["topicid"]
    snapshots = take_snapshots(base, token, topicid, plan.get("sourceStudySets") or [])

    alias_map = {}
    created_roots = []

    top_root_specs = plan.get("createTopRoots") or []
    if top_root_specs:
        docs_res = bridge(base, token, "/study-sets/%s/documents" % topicid)
        doc_items = docs_res.get("items") or []
        main_doc = select_prepare_document(doc_items)
        if not main_doc or not main_doc.get("bookmd5"):
            raise SystemExit("createTopRoots failed: no document found in study set %s" % topicid)
        bookmd5 = main_doc["bookmd5"]
        for item in top_root_specs:
            title = item["title"].strip()
            color_idx = item.get("colorIndex", 4)
            prep = bridge(
                base,
                token,
                "/bundles/prepare",
                "POST",
                {
                    "topicid": topicid,
                    "bookmd5": bookmd5,
                    "segments": [{"startPage": 1, "endPage": 1, "title": "create-top-root"}],
                    "preset": "book-breakdown",
                    "title": title,
                },
            )
            bid = prep.get("bundleId")
            if not bid:
                raise SystemExit("createTopRoots prepare failed for %r: %s" % (title, prep))
            try:
                md = "# %s\n[style: colorIndex=%d]\n" % (title, color_idx)
                sub = bridge(
                    base,
                    token,
                    "/bundles/%s/submit" % bid,
                    "POST",
                    {"resultMarkdown": md},
                )
                new_id = (sub.get("rootNoteId") or "").upper()
                if not new_id:
                    raise SystemExit("createTopRoots submit failed for %r: %s" % (title, sub))
                alias_map[item["alias"]] = new_id
                contract_text = (item.get("topicContract") or "").strip()
                if contract_text:
                    bridge(
                        base,
                        token,
                        "/notes/%s/comments" % new_id,
                        "POST",
                        {"text": contract_text, "format": "markdown", "confirm": True},
                    )
                created_roots.append({
                    "alias": item["alias"],
                    "noteid": new_id,
                    "title": title,
                    "colorIndex": color_idx,
                    "topLevel": True,
                })
            finally:
                try:
                    bridge(base, token, "/bundles/%s/discard" % bid, "POST", {})
                except SystemExit:
                    pass

    for item in plan.get("cloneRoots") or []:
        temp_parent = resolve_alias(item["tempParentNoteId"], alias_map)
        res = bridge(
            base,
            token,
            "/notes/copy",
            "POST",
            {
                "noteIds": [item["templateNoteId"]],
                "targetParentNoteId": temp_parent,
                "mode": "clone",
                "confirm": True,
            },
        )
        created_list = res.get("created") or []
        if not created_list or not created_list[0].get("noteid"):
            raise SystemExit("cloneRoots failed for %r: %s" % (item["title"], res))
        new_id = created_list[0]["noteid"].upper()
        alias_map[item["alias"]] = new_id

        live_note = fetch_notes(base, token, [new_id]).get(new_id) or {}
        live_title = (live_note.get("title") or "")[:32]
        bridge(
            base,
            token,
            "/notes/%s/title" % new_id,
            "POST",
            {"text": item["title"], "expectedPrefix": live_title, "confirm": True},
        )
        contract_text = (item.get("topicContract") or "").strip()
        if contract_text:
            bridge(
                base,
                token,
                "/notes/%s/comments" % new_id,
                "POST",
                {"text": contract_text, "format": "markdown", "confirm": True},
            )
        created_roots.append({"alias": item["alias"], "noteid": new_id, "title": item["title"]})

    # Moves in <=50 card batches
    move_expectations = {}
    flat_moves = []
    for mv in plan.get("moves") or []:
        tgt = resolve_alias(mv["targetParentNoteId"], alias_map)
        nids = [resolve_alias(n, alias_map).upper() for n in (mv.get("noteIds") or [])]
        for nid in nids:
            move_expectations[nid] = tgt.upper()
        for i in range(0, len(nids), MOVE_BATCH):
            flat_moves.append({"noteIds": nids[i:i + MOVE_BATCH], "targetParentNoteId": tgt})

    move_batches = []
    cur_batch = []
    cur_cnt = 0
    for item in flat_moves:
        cnt = len(item["noteIds"])
        if cur_cnt + cnt > MOVE_BATCH and cur_batch:
            move_batches.append(cur_batch)
            cur_batch = []
            cur_cnt = 0
        cur_batch.append(item)
        cur_cnt += cnt
    if cur_batch:
        move_batches.append(cur_batch)

    move_count = 0
    for batch in move_batches:
        bridge(base, token, "/notes/move", "POST", {"moves": batch, "confirm": True})
        move_count += sum(len(m["noteIds"]) for m in batch)

    # Review comments
    review_expectations = []
    for rc in plan.get("reviewComments") or []:
        nid = resolve_alias(rc["noteId"], alias_map).upper()
        action = rc["action"]
        resolved_text = resolve_alias_links(rc.get("text") or "", alias_map)
        if action == "append":
            bridge(
                base,
                token,
                "/notes/%s/comments" % nid,
                "POST",
                {"text": resolved_text, "format": "markdown", "confirm": True},
            )
            review_expectations.append({"noteId": nid, "action": "append", "text": resolved_text})
        elif action in ("update", "delete"):
            pidx = rc["index"]
            live_note = fetch_notes(base, token, [nid]).get(nid) or {}
            part = next((p for p in (live_note.get("parts") or []) if p.get("index") == pidx), None)
            if not part:
                raise SystemExit("Live part index %s missing on %s" % (pidx, nid))
            expected_prefix = (part.get("text") or "")[:32]
            if action == "update":
                bridge(
                    base,
                    token,
                    "/notes/%s/comments/%d" % (nid, pidx),
                    "POST",
                    {"text": resolved_text, "expectedPrefix": expected_prefix, "confirm": True},
                )
                review_expectations.append(
                    {"noteId": nid, "action": "update", "index": pidx, "text": resolved_text}
                )
            else:
                bridge(
                    base,
                    token,
                    "/notes/%s/comments/%d/delete" % (nid, pidx),
                    "POST",
                    {"expectedPrefix": expected_prefix, "confirm": True},
                )
                review_expectations.append(
                    {"noteId": nid, "action": "delete", "index": pidx}
                )

    # Relation comments
    relation_expectations = []
    for rel in plan.get("relationComments") or []:
        src = resolve_alias(rel["sourceNoteId"], alias_map).upper()
        rel_text = resolve_alias_links(rel["text"], alias_map)
        res = bridge(
            base,
            token,
            "/notes/%s/comments" % src,
            "POST",
            {"text": rel_text, "format": "markdown", "confirm": True},
        )
        relation_expectations.append(
            {"sourceNoteId": src, "text": rel_text, "storedType": res.get("storedType")}
        )

    # Hashtag ops
    hashtag_targets = set()
    for hop in plan.get("hashtagOps") or []:
        nids = [resolve_alias(n, alias_map).upper() for n in (hop.get("noteIds") or [])]
        hashtag_targets.update(nids)
        bridge(
            base,
            token,
            "/notes/hashtags",
            "POST",
            {
                "noteIds": nids,
                "operation": hop["operation"],
                "hashtags": hop["hashtags"],
                "confirm": True,
            },
        )

    # Delete duplicate reference cards (live double-check + <=50 batch)
    delete_items = plan.get("deleteDuplicateRefs") or []
    delete_ids = [item["noteId"].upper() for item in delete_items]
    delete_outcomes = []
    trash_enabled = None
    if delete_ids:
        live_tree = {n["noteid"].upper(): n for n in fetch_tree(base, token, topicid)}
        live_notes = fetch_notes(base, token, delete_ids)
        for did in delete_ids:
            ln = live_notes.get(did) or {}
            lt = live_tree.get(did) or {}
            if not (ln.get("reference") or {}).get("isReference"):
                raise SystemExit("Live guardrail failed: %s is not reference" % did)
            if int(lt.get("childCount") or 0) != 0:
                raise SystemExit("Live guardrail failed: %s has childCount != 0" % did)
        for i in range(0, len(delete_ids), DELETE_BATCH):
            batch_ids = delete_ids[i:i + DELETE_BATCH]
            dres = bridge(
                base,
                token,
                "/notes/delete",
                "POST",
                {"noteIds": batch_ids, "confirm": True},
            )
            if "trashEnabled" in dres:
                trash_enabled = dres.get("trashEnabled")
            for entry in dres.get("deleted") or []:
                delete_outcomes.append(entry)

    # Readback verification
    readback_mismatches = []
    post_tree = {n["noteid"].upper(): n for n in fetch_tree(base, token, topicid)}

    for nid, exp_parent in move_expectations.items():
        actual = ((post_tree.get(nid) or {}).get("parent") or "").upper()
        if actual != exp_parent:
            readback_mismatches.append({"type": "move", "noteId": nid, "expected": exp_parent, "actual": actual})

    touched_ids = sorted(
        set(move_expectations.keys())
        | {r["noteId"] for r in review_expectations}
        | {r["sourceNoteId"] for r in relation_expectations}
        | hashtag_targets
        | {c["noteid"] for c in created_roots}
    )
    post_notes = fetch_notes(base, token, touched_ids) if touched_ids else {}

    for item in review_expectations:
        nid = item["noteId"]
        note = post_notes.get(nid) or {}
        parts = note.get("parts") or []
        if item["action"] == "update":
            p = next((pt for pt in parts if pt.get("index") == item["index"]), None)
            if not p or (p.get("text") or "").strip() != item["text"].strip():
                readback_mismatches.append({"type": "reviewUpdate", "noteId": nid, "index": item["index"]})
        elif item["action"] == "append":
            matched = any(
                isinstance(pt.get("index"), int)
                and pt.get("index") >= 1
                and (pt.get("text") or "").strip() == item["text"].strip()
                for pt in parts
            )
            if not matched:
                readback_mismatches.append({"type": "reviewAppend", "noteId": nid})
        elif item["action"] == "delete":
            if any(pt.get("index") == item["index"] and is_review_comment(pt.get("text") or "") for pt in parts):
                readback_mismatches.append({"type": "reviewDelete", "noteId": nid, "index": item["index"]})

    for item in relation_expectations:
        nid = item["sourceNoteId"]
        note = post_notes.get(nid) or {}
        parts = note.get("parts") or []
        if not any(
            isinstance(pt.get("index"), int)
            and pt.get("index") >= 1
            and (pt.get("text") or "").strip() == item["text"].strip()
            for pt in parts
        ):
            readback_mismatches.append({"type": "relationComment", "noteId": nid})

    for did in delete_ids:
        outcome_entry = next((o for o in delete_outcomes if (o.get("noteid") or "").upper() == did), None)
        outcome = (outcome_entry or {}).get("outcome")
        node = post_tree.get(did)
        if outcome == "deleted" and node is not None:
            readback_mismatches.append({"type": "delete", "noteId": did, "reason": "still_in_tree"})

    receipt = {
        "ok": len(readback_mismatches) == 0,
        "verified": len(readback_mismatches) == 0,
        "studySet": target_ss_title,
        "snapshots": snapshots,
        "createdRoots": created_roots,
        "moveCount": move_count,
        "reviewCommentCount": len(review_expectations),
        "relationCommentCount": len(relation_expectations),
        "hashtagOpCount": len(plan.get("hashtagOps") or []),
        "hashtagTargetCount": len(hashtag_targets),
        "deletedSummary": {
            "requested": len(delete_ids),
            "trashEnabled": trash_enabled,
            "outcomes": delete_outcomes,
        },
        "readbackMismatches": readback_mismatches,
    }
    return receipt, 0 if receipt["verified"] else 1


def main(argv):
    ap = argparse.ArgumentParser(description="执行已校验的 mn-zettelkasten 计划并自动回读验收。")
    ap.add_argument("--plan", required=True, help="执行计划 JSON 路径")
    ap.add_argument("--study-set", default="知识树")
    ap.add_argument("--discipline-tags", default=DEFAULT_DISCIPLINE_TAGS)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--confirm", action="store_true")
    ap.add_argument("--receipt-out", help="可选，将回执 JSON 写入指定文件路径")
    args = ap.parse_args(argv)

    with open(args.plan, encoding="utf-8") as fh:
        plan = json.load(fh)
    receipt, code = apply_plan(
        plan,
        args.study_set,
        args.discipline_tags,
        dry_run=args.dry_run,
        confirm=args.confirm,
    )
    if args.receipt_out:
        parent = os.path.dirname(os.path.abspath(args.receipt_out))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(args.receipt_out, "w", encoding="utf-8") as fh:
            json.dump(receipt, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
