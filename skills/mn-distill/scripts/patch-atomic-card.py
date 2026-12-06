#!/usr/bin/env python3
"""Patch existing MarginNote atomic card body and/or custom flashcard front safely.

Creates study-set snapshots before writing, fetches fresh expectedPrefix values via
batch-get, updates both the mind-map note body and any linked custom_text review
card front, and verifies all updated texts via readback.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple


def clean_note_id(raw: str) -> str:
    cleaned = (raw or "").strip()
    if cleaned.startswith("marginnote4app://note/"):
        cleaned = cleaned[len("marginnote4app://note/") :]
    cleaned = re.split(r"[?#]", cleaned, maxsplit=1)[0]
    cleaned = cleaned.split("/", 1)[0]
    return cleaned.strip()


def load_bridge_config() -> Tuple[str, str]:
    config_dir = os.environ.get("MN_BRIDGE_CONFIG_DIR", os.path.expanduser("~/.config/mn-bridge"))
    base_path = os.path.join(config_dir, "base")
    token_path = os.path.join(config_dir, "token")
    if not os.path.isfile(base_path) or not os.path.isfile(token_path):
        raise RuntimeError(f"mn-bridge base/token unavailable under {config_dir}")
    with open(base_path, "r", encoding="utf-8") as fh:
        base = fh.read().strip().rstrip("/")
    with open(token_path, "r", encoding="utf-8") as fh:
        token = fh.read().strip()
    if not base or not token:
        raise RuntimeError("mn-bridge base or token is empty")
    return base, token


def bridge_call(base: str, token: str, method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} on {method} {path}: {detail}") from exc


def batch_get(base: str, token: str, note_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    if not note_ids:
        return {}
    res = bridge_call(base, token, "POST", "/notes/batch-get", {"noteIds": note_ids})
    by_id: Dict[str, Dict[str, Any]] = {}
    for item in res.get("items", []):
        nid = item.get("noteid")
        if nid:
            by_id[nid] = item
    return by_id


def resolve_deck_id(base: str, token: str, explicit_deck_id: Optional[str], topic_ids: List[str]) -> str:
    if explicit_deck_id:
        return explicit_deck_id.strip()
    if len(set(topic_ids)) != 1:
        raise RuntimeError(f"Cannot infer unique review deck across multiple study sets: {sorted(set(topic_ids))}; pass --deck-id")
    tid = topic_ids[0]
    ss_res = bridge_call(base, token, "GET", "/library/study-sets")
    study_title = next((s.get("title", "") for s in ss_res.get("items", []) if s.get("topicid") == tid), "")
    if not study_title:
        raise RuntimeError(f"Study set {tid} not found in /library/study-sets")
    decks_res = bridge_call(base, token, "GET", "/decks")
    matches = [d["deckId"] for d in decks_res.get("items", []) if d.get("title") == study_title]
    if len(matches) != 1:
        raise RuntimeError(f"Expected 1 review deck titled '{study_title}', found {len(matches)}; pass --deck-id")
    return matches[0]


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Safely patch MarginNote atomic card body and/or custom review front.")
    parser.add_argument("--patches", help="JSON file: {deckId?, description?, patches: [{noteId, body?, question?}]}")
    parser.add_argument("--note", help="Single target noteId or marginnote4app://note/ URL")
    parser.add_argument("--body", help="New body text for --note")
    parser.add_argument("--body-file", help="Path to file containing new body text for --note")
    parser.add_argument("--question", help="New custom front question text for --note")
    parser.add_argument("--question-file", help="Path to file containing new question text for --note")
    parser.add_argument("--deck-id", help="Explicit review deckId when patching custom_text fronts")
    parser.add_argument("--description", default="Agent: patch atomic card(s)", help="Snapshot description")
    parser.add_argument("--dry-run", action="store_true", help="Resolve targets and print plan without writing")
    return parser.parse_args(argv)


def load_patches(args: argparse.Namespace) -> Tuple[Optional[str], str, List[Dict[str, str]]]:
    if args.patches:
        with open(args.patches, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        raw_patches = raw.get("patches")
        if not isinstance(raw_patches, list) or not raw_patches:
            raise RuntimeError("patches JSON must contain a non-empty 'patches' array")
        deck_id = args.deck_id or raw.get("deckId")
        desc = raw.get("description") or args.description
        patches: List[Dict[str, str]] = []
        for idx, entry in enumerate(raw_patches, start=1):
            nid = clean_note_id(entry.get("noteId", ""))
            if not nid:
                raise RuntimeError(f"patches[{idx}] missing valid noteId")
            item: Dict[str, str] = {"noteId": nid}
            if entry.get("body") is not None:
                body = str(entry["body"]).strip()
                if not body:
                    raise RuntimeError(f"patches[{idx}] body must not be empty")
                item["body"] = body
            if entry.get("question") is not None:
                q = str(entry["question"]).strip()
                if not q:
                    raise RuntimeError(f"patches[{idx}] question must not be empty")
                item["question"] = q
            if "body" not in item and "question" not in item:
                raise RuntimeError(f"patches[{idx}] must specify body and/or question")
            patches.append(item)
        return deck_id, desc, patches

    if not args.note:
        raise RuntimeError("Specify either --patches <file.json> or --note <noteId>")
    nid = clean_note_id(args.note)
    if not nid:
        raise RuntimeError(f"Invalid --note value: {args.note}")
    item = {"noteId": nid}
    if args.body_file:
        with open(args.body_file, "r", encoding="utf-8") as fh:
            item["body"] = fh.read().strip()
    elif args.body is not None:
        item["body"] = args.body.strip()
    if args.question_file:
        with open(args.question_file, "r", encoding="utf-8") as fh:
            item["question"] = fh.read().strip()
    elif args.question is not None:
        item["question"] = args.question.strip()
    if "body" not in item and "question" not in item:
        raise RuntimeError("Specify --body/--body-file and/or --question/--question-file")
    if ("body" in item and not item["body"]) or ("question" in item and not item["question"]):
        raise RuntimeError("Patched body/question must not be empty")
    return args.deck_id, args.description, [item]


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv if argv is not None else sys.argv[1:])
    explicit_deck_id, snap_desc, patches = load_patches(args)
    base, token = load_bridge_config()

    source_ids = [p["noteId"] for p in patches]
    notes_by_id = batch_get(base, token, source_ids)

    topic_ids: List[str] = []
    old_bodies: Dict[str, str] = {}
    for p in patches:
        nid = p["noteId"]
        note = notes_by_id.get(nid)
        if not note or not note.get("found"):
            raise RuntimeError(f"Source note not found: {nid}")
        texts = note.get("texts") or []
        if not texts or texts[0].get("text") is None:
            raise RuntimeError(f"Source note has no primary text: {nid}")
        old_bodies[nid] = texts[0]["text"]
        tid = note.get("topicid")
        if tid:
            topic_ids.append(tid)

    needs_question = any("question" in p for p in patches)
    resolved_deck_id: Optional[str] = None
    card_note_by_source: Dict[str, str] = {}
    old_questions: Dict[str, str] = {}

    if needs_question:
        resolved_deck_id = resolve_deck_id(base, token, explicit_deck_id, topic_ids)
        deck_res = bridge_call(base, token, "GET", f"/decks/{resolved_deck_id}/cards")
        for dc in deck_res.get("items", []):
            src = dc.get("sourceNoteId")
            cid = dc.get("cardNoteId")
            if src and cid:
                card_note_by_source[src] = cid
        front_ids: List[str] = []
        for p in patches:
            if "question" in p:
                nid = p["noteId"]
                if nid not in card_note_by_source:
                    raise RuntimeError(f"Note {nid} has no linked card in review deck {resolved_deck_id}")
                front_ids.append(card_note_by_source[nid])
        fronts_by_id = batch_get(base, token, front_ids)
        for fid in front_ids:
            fnote = fronts_by_id.get(fid)
            if not fnote or not fnote.get("found"):
                raise RuntimeError(f"Linked review card note not found: {fid}")
            ftexts = fnote.get("texts") or []
            if not ftexts or ftexts[0].get("text") is None:
                raise RuntimeError(f"Linked review card has no front text: {fid}")
            old_questions[fid] = ftexts[0]["text"]

    if args.dry_run:
        plan = []
        for p in patches:
            nid = p["noteId"]
            plan.append(
                {
                    "noteId": nid,
                    "updateBody": "body" in p,
                    "updateQuestion": "question" in p,
                    "cardNoteId": card_note_by_source.get(nid),
                }
            )
        print(json.dumps({"ok": True, "dryRun": True, "deckId": resolved_deck_id, "targets": plan}, ensure_ascii=False, indent=2))
        return 0

    snap_topics = list(dict.fromkeys(topic_ids))
    if resolved_deck_id and resolved_deck_id not in snap_topics:
        snap_topics.append(resolved_deck_id)
    snapshots: List[str] = []
    for tid in snap_topics:
        sres = bridge_call(base, token, "POST", f"/study-sets/{tid}/snapshots", {"description": snap_desc})
        sid = sres.get("snapshotId")
        if sid:
            snapshots.append(sid)

    expected_texts: Dict[str, str] = {}
    results: List[Dict[str, Any]] = []
    for p in patches:
        nid = p["noteId"]
        entry: Dict[str, Any] = {"noteId": nid}
        if "body" in p:
            res_b = bridge_call(
                base,
                token,
                "POST",
                f"/notes/{nid}/text",
                {
                    "text": p["body"],
                    "expectedPrefix": old_bodies[nid][:32],
                    "markdown": True,
                    "confirm": True,
                },
            )
            expected_texts[nid] = p["body"]
            entry["bodyAnchored"] = bool(res_b.get("anchored", False))
        if "question" in p:
            cid = card_note_by_source[nid]
            bridge_call(
                base,
                token,
                "POST",
                f"/notes/{cid}/text",
                {
                    "text": p["question"],
                    "expectedPrefix": old_questions[cid][:32],
                    "markdown": True,
                    "confirm": True,
                },
            )
            expected_texts[cid] = p["question"]
            entry["cardNoteId"] = cid
        results.append(entry)

    readback = batch_get(base, token, list(expected_texts.keys()))
    all_verified = True
    for r in results:
        nid = r["noteId"]
        if nid in expected_texts:
            actual = ((readback.get(nid) or {}).get("texts") or [{}])[0].get("text", "")
            ok_b = actual.strip() == expected_texts[nid].strip()
            r["bodyVerified"] = ok_b
            if not ok_b:
                all_verified = False
        cid = r.get("cardNoteId")
        if cid and cid in expected_texts:
            actual_q = ((readback.get(cid) or {}).get("texts") or [{}])[0].get("text", "")
            ok_q = actual_q.strip() == expected_texts[cid].strip()
            r["questionVerified"] = ok_q
            if not ok_q:
                all_verified = False

    out = {
        "ok": all_verified,
        "verified": all_verified,
        "deckId": resolved_deck_id,
        "snapshots": snapshots,
        "results": results,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if all_verified else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        sys.exit(1)
