#!/usr/bin/env python3
"""Deterministic pre-write audit for mn-zettelkasten execution plans.

Validates 36-char UUID existence, 100% inbox coverage, clickable Markdown links
inside 【审查建议】 comments, six-type inline relation syntax and deduplication,
controlled GB/T 13745-2009 discipline hashtags, non-null move targets, and all
4 safe-deletion guardrails for duplicate reference cards.
"""

import argparse
import collections
import glob
import json
import os
import re
import sys
import urllib.error
import urllib.request

from mn_relation_index import is_review_comment, parse_relation_part


CFG = os.path.join(os.path.expanduser("~"), ".config", "mn-bridge")
PAGE = 5000
BATCH = 200
DEFAULT_DISCIPLINE_TAGS = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..",
    "references",
    "discipline-tags.md",
)

UUID_RE = re.compile(
    r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$"
)
REVIEW_FIRST_LINE_RE = re.compile(r"^【审查建议】(待重构|材料不足|重复|暂缓)$")
NOTE_LINK_RE = re.compile(
    r"\[[^\]]*\]\(marginnote4app://note/(?:[0-9A-Fa-f-]{36}|\$alias:[A-Za-z0-9_.-]+)\)"
)
NOTE_URL_RE = re.compile(
    r"marginnote4app://note/([0-9A-Fa-f-]{36}|\$alias:[A-Za-z0-9_.-]+)"
)
BARE_SHORT_ID_RE = re.compile(r"(?<![0-9A-Fa-f-])([0-9A-F]{8})(?![0-9A-Fa-f-])")
ALIAS_RE = re.compile(r"^\$alias:[A-Za-z0-9_.-]+$")


def cfg(name):
    with open(os.path.join(CFG, name), encoding="utf-8") as fh:
        return fh.read().strip()


def bridge(base, token, path, method="GET", body=None, timeout=180):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raise SystemExit(
            "HTTP %s %s -> %s" % (exc.code, path, exc.read().decode(errors="replace")[:500])
        )
    except urllib.error.URLError as exc:
        raise SystemExit("连接失败（%s）。确认 MarginNote 在线且 Bridge 授权有效。" % exc)


def find_study_set(base, token, title):
    matches = [
        item
        for item in bridge(base, token, "/library/study-sets").get("items", [])
        if item.get("title") == title
    ]
    if not matches:
        raise SystemExit("找不到学习集 %r。" % title)
    if len(matches) > 1:
        raise SystemExit("同名学习集 %r 有 %d 个，停止。" % (title, len(matches)))
    return matches[0]


def fetch_tree(base, token, topicid):
    nodes = []
    cursor = None
    while True:
        path = "/study-sets/%s/tree?limit=%d" % (topicid, PAGE)
        if cursor:
            path += "&cursor=" + str(cursor)
        page = bridge(base, token, path)
        nodes.extend(page.get("nodes") or [])
        cursor = page.get("nextCursor")
        if not cursor:
            return nodes


def fetch_notes(base, token, noteids):
    items = []
    ordered = list(dict.fromkeys([nid for nid in noteids if nid]))
    for i in range(0, len(ordered), BATCH):
        res = bridge(
            base,
            token,
            "/notes/batch-get",
            "POST",
            {"noteIds": ordered[i:i + BATCH]},
        )
        items.extend(res.get("items") or [])
    return {item["noteid"].upper(): item for item in items if item.get("noteid") and item.get("found", True)}


def parse_discipline_tags(markdown_text):
    """Parse active and legacy-exception tags from discipline-tags.md."""
    active = set()
    legacy = set()
    for line in (markdown_text or "").splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 4:
            continue
        raw_tag = cells[0].strip("`").strip()
        status = cells[3].strip("`").strip().lower()
        if not raw_tag.startswith("#"):
            continue
        if status == "active":
            active.add(raw_tag)
        elif status == "legacy-exception":
            legacy.add(raw_tag)
    return {"active": active, "legacy": legacy}


def load_discipline_tags(path):
    with open(path, encoding="utf-8") as fh:
        return parse_discipline_tags(fh.read())


def extract_note_links(text):
    """Return referenced 36-char UUIDs (uppercased) or $alias tokens via note URLs."""
    out = []
    for m in NOTE_URL_RE.finditer(text or ""):
        val = m.group(1)
        out.append(val if val.startswith("$alias:") else val.upper())
    return out


def find_bare_card_ids(text, known_short_ids=None):
    """Find bare 8-char card IDs outside [label](marginnote4app://note/{UUID}) links."""
    stripped = NOTE_LINK_RE.sub(" ", text or "")
    known = {sid.upper() for sid in (known_short_ids or ())}
    found = []
    for match in BARE_SHORT_ID_RE.finditer(stripped):
        token = match.group(1)
        has_digit = any(ch.isdigit() for ch in token)
        has_alpha = any("A" <= ch <= "F" for ch in token)
        if token in known or (has_digit and has_alpha):
            if token not in found:
                found.append(token)
    return found


def is_valid_uuid(val):
    return isinstance(val, str) and bool(UUID_RE.match(val))


def is_valid_hashtag_format(tag):
    if not isinstance(tag, str) or not tag.startswith("#"):
        return False
    body = tag[1:]
    if not body or " " in body or "\t" in body or "\n" in body:
        return False
    segments = body.split("/")
    return all(bool(seg) for seg in segments)


def build_live_state(study_set_title, plan):
    base, token = cfg("base").rstrip("/"), cfg("token")
    ss = find_study_set(base, token, study_set_title)
    topicid = ss["topicid"]
    tree_nodes = fetch_tree(base, token, topicid)
    tree_by_id = {node["noteid"].upper(): node for node in tree_nodes}
    notes_by_id = fetch_notes(base, token, list(tree_by_id.keys()))

    nodes = {}
    existing_relation_keys = set()
    for nid, tnode in tree_by_id.items():
        note = notes_by_id.get(nid) or {}
        ref = note.get("reference") or {}
        parts = note.get("parts") or []
        nodes[nid] = {
            "noteid": nid,
            "parent": (tnode.get("parent") or "").upper() if tnode.get("parent") else None,
            "childCount": int(tnode.get("childCount") or 0),
            "title": (tnode.get("title") or note.get("title") or "").strip(),
            "isReference": bool(ref.get("isReference")),
            "sourceNoteId": (ref.get("sourceNoteId") or "").upper() if ref.get("sourceNoteId") else None,
            "hashtags": note.get("hashtags") or [],
            "parts": parts,
        }
        for part in parts:
            index = part.get("index")
            if not isinstance(index, int) or index < 1:
                continue
            ptext = part.get("text") or ""
            if is_review_comment(ptext):
                continue
            edge, errs = parse_relation_part(ptext)
            if edge and not errs:
                existing_relation_keys.add(
                    (nid, edge["relation"], edge["target_noteid"], edge["qualifier"])
                )

    external_candidates = set()
    for item in plan.get("reviewComments") or []:
        for uid in extract_note_links(item.get("text") or ""):
            if uid not in nodes:
                external_candidates.add(uid)
    for item in plan.get("relationComments") or []:
        for uid in extract_note_links(item.get("text") or ""):
            if uid not in nodes:
                external_candidates.add(uid)

    known_external = set()
    if external_candidates:
        ext_notes = fetch_notes(base, token, sorted(external_candidates))
        known_external.update(ext_notes.keys())

    return {
        "studySet": ss["title"],
        "topicid": topicid,
        "nodes": nodes,
        "knownExternalNoteIds": sorted(known_external),
        "existingRelationKeys": [list(k) for k in sorted(existing_relation_keys)],
    }


def _collect_external_ids_from_payload(payload, out_set):
    items = []
    if isinstance(payload, dict):
        items = payload.get("items") or payload.get("notes") or []
    elif isinstance(payload, list):
        items = payload
    for item in items:
        if isinstance(item, dict):
            nid = item.get("noteid")
            if is_valid_uuid(nid):
                out_set.add(nid.upper())


def build_offline_dir_state(offline_dir, extra_notes_paths=None):
    """Build audit state from captured <work_dir> JSON files without calling Bridge."""
    moc_path = os.path.join(offline_dir, "moc-index.json")
    if not os.path.isfile(moc_path):
        raise SystemExit("离线校验失败：找不到 %s" % moc_path)
    with open(moc_path, encoding="utf-8") as fh:
        moc_data = json.load(fh)

    inbox_path = os.path.join(offline_dir, "inbox-review.json")
    inbox_cards = {}
    inbox_data = {}
    if os.path.isfile(inbox_path):
        with open(inbox_path, encoding="utf-8") as fh:
            inbox_data = json.load(fh)
        inbox_cards = {
            k.upper(): v
            for k, v in (inbox_data.get("cards") or {}).items()
            if is_valid_uuid(k)
        }

    nodes = {}
    existing_relation_keys = set()
    known_external = set()

    for raw in moc_data.get("nodes") or []:
        nid_raw = raw.get("noteid")
        if not is_valid_uuid(nid_raw):
            continue
        nid = nid_raw.upper()
        inbox_card = inbox_cards.get(nid) or {}
        parts = inbox_card.get("parts") if "parts" in inbox_card else (raw.get("parts") or [])
        parent_raw = raw.get("parent")
        src_raw = raw.get("sourceNoteId")
        if is_valid_uuid(src_raw):
            known_external.add(src_raw.upper())
        nodes[nid] = {
            "noteid": nid,
            "parent": parent_raw.upper() if is_valid_uuid(parent_raw) else None,
            "childCount": int(raw.get("childCount") or 0),
            "title": (raw.get("title") or inbox_card.get("title") or "").strip(),
            "isReference": bool(raw.get("isReference")),
            "sourceNoteId": src_raw.upper() if is_valid_uuid(src_raw) else None,
            "hashtags": raw.get("hashtags") or [],
            "parts": parts,
        }
        for part in parts:
            index = part.get("index")
            if not isinstance(index, int) or index < 1:
                continue
            ptext = part.get("text") or ""
            if is_review_comment(ptext):
                continue
            edge, errs = parse_relation_part(ptext)
            if edge and not errs:
                existing_relation_keys.add(
                    (nid, edge["relation"], edge["target_noteid"], edge["qualifier"])
                )

    for card in inbox_cards.values():
        for key in ("sourceNoteId", "sourceParentNoteId"):
            val = card.get(key)
            if is_valid_uuid(val):
                known_external.add(val.upper())
    for spid in (inbox_data.get("sourceParents") or {}).keys():
        if is_valid_uuid(spid):
            known_external.add(spid.upper())
    for sec in (inbox_data.get("sourceSections") or {}).values():
        sec_id = sec.get("sectionNoteId")
        if is_valid_uuid(sec_id):
            known_external.add(sec_id.upper())
        for ec in sec.get("excerptCards") or []:
            eid = ec.get("noteid")
            if is_valid_uuid(eid):
                known_external.add(eid.upper())

    sibling_files = sorted(glob.glob(os.path.join(offline_dir, "siblings*.json")))
    for path in sibling_files + list(extra_notes_paths or []):
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as fh:
            _collect_external_ids_from_payload(json.load(fh), known_external)

    known_external.difference_update(nodes.keys())

    return {
        "studySet": moc_data.get("studySet") or inbox_data.get("studySet") or "知识树",
        "topicid": moc_data.get("topicid") or inbox_data.get("topicid") or "",
        "nodes": nodes,
        "knownExternalNoteIds": sorted(known_external),
        "existingRelationKeys": [list(k) for k in sorted(existing_relation_keys)],
    }


def _resolve_id(raw_id, aliases, nodes):
    if not isinstance(raw_id, str) or not raw_id:
        return None, "empty_or_non_string_id"
    if ALIAS_RE.match(raw_id):
        if raw_id not in aliases:
            return None, f"unknown_alias:{raw_id}"
        return raw_id, None
    if not is_valid_uuid(raw_id):
        return None, f"invalid_uuid_format:{raw_id}"
    uid = raw_id.upper()
    if uid not in nodes:
        return None, f"note_not_in_study_set:{uid}"
    return uid, None


def audit_plan(plan, state, discipline_tags):
    errors = []
    warnings = []

    raw_nodes = state.get("nodes") or {}
    nodes = {k.upper(): v for k, v in raw_nodes.items()}
    known_external = {uid.upper() for uid in (state.get("knownExternalNoteIds") or ())}
    existing_rel_keys = {
        (k[0].upper(), k[1], k[2].upper(), k[3])
        for k in (state.get("existingRelationKeys") or ())
    }
    known_short_ids = {nid[:8] for nid in nodes}
    known_short_ids.update(nid[:8] for nid in known_external)

    active_tags = set(discipline_tags.get("active") or ())
    legacy_tags = set(discipline_tags.get("legacy") or ())

    # 1. createTopRoots (preferred, native top-level via bundles/submit) & cloneRoots (legacy)
    aliases = {}
    for idx, item in enumerate(plan.get("createTopRoots") or []):
        alias = item.get("alias")
        title = (item.get("title") or "").strip()
        color_idx = item.get("colorIndex", 4)
        if not isinstance(alias, str) or not ALIAS_RE.match(alias):
            errors.append(f"createTopRoots[{idx}]: invalid alias {alias!r} (expected $alias:<name>)")
        elif alias in aliases:
            errors.append(f"createTopRoots[{idx}]: duplicate alias {alias!r}")
        else:
            aliases[alias] = {
                "noteid": alias,
                "parent": None,
                "isReference": False,
                "childCount": 0,
                "title": title,
            }
        if not title:
            errors.append(f"createTopRoots[{idx}]: title is required")
        if not isinstance(color_idx, int) or not (0 <= color_idx <= 15):
            errors.append(f"createTopRoots[{idx}]: colorIndex must be int in 0..15, got {color_idx!r}")

    for idx, item in enumerate(plan.get("cloneRoots") or []):
        alias = item.get("alias")
        tpl = item.get("templateNoteId")
        tmp_parent = item.get("tempParentNoteId")
        title = (item.get("title") or "").strip()
        if not isinstance(alias, str) or not ALIAS_RE.match(alias):
            errors.append(f"cloneRoots[{idx}]: invalid alias {alias!r} (expected $alias:<name>)")
        elif alias in aliases:
            errors.append(f"cloneRoots[{idx}]: duplicate alias {alias!r}")
        else:
            aliases[alias] = {"noteid": alias, "parent": tmp_parent, "isReference": False, "childCount": 0, "title": title}
        if not title:
            errors.append(f"cloneRoots[{idx}]: title is required")
        _, err = _resolve_id(tpl, {}, nodes)
        if err:
            errors.append(f"cloneRoots[{idx}].templateNoteId: {err}")
        _, err = _resolve_id(tmp_parent, aliases, nodes)
        if err:
            errors.append(f"cloneRoots[{idx}].tempParentNoteId: {err}")

    touched_inbox_ids = set()

    # 2. moves
    total_move_cards = 0
    for idx, mv in enumerate(plan.get("moves") or []):
        raw_target = mv.get("targetParentNoteId")
        if raw_target is None or raw_target == "":
            errors.append(f"moves[{idx}]: targetParentNoteId cannot be null or empty")
            target_resolved = None
        else:
            target_resolved, err = _resolve_id(raw_target, aliases, nodes)
            if err:
                errors.append(f"moves[{idx}].targetParentNoteId: {err}")
        nids = mv.get("noteIds") or []
        if not nids:
            errors.append(f"moves[{idx}]: noteIds cannot be empty")
        if len(nids) > 50:
            warnings.append(f"moves[{idx}]: {len(nids)} cards > 50; apply script will split batches")
        for nidx, raw_nid in enumerate(nids):
            nid, err = _resolve_id(raw_nid, aliases, nodes)
            if err:
                errors.append(f"moves[{idx}].noteIds[{nidx}]: {err}")
                continue
            if target_resolved and nid == target_resolved:
                errors.append(f"moves[{idx}]: self-move detected for {nid}")
            touched_inbox_ids.add(nid)
            total_move_cards += 1

    # 3. reviewComments
    for idx, rc in enumerate(plan.get("reviewComments") or []):
        nid, err = _resolve_id(rc.get("noteId"), aliases, nodes)
        if err:
            errors.append(f"reviewComments[{idx}].noteId: {err}")
            continue
        touched_inbox_ids.add(nid)
        action = rc.get("action")
        if action not in ("append", "update", "delete"):
            errors.append(f"reviewComments[{idx}]: invalid action {action!r}")
            continue
        node = nodes.get(nid) or {}
        parts = node.get("parts") or []
        part_by_idx = {p.get("index"): p for p in parts if isinstance(p.get("index"), int)}

        if action in ("update", "delete"):
            pidx = rc.get("index")
            if not isinstance(pidx, int) or pidx < 1:
                errors.append(f"reviewComments[{idx}]: index must be int >= 1 for {action}")
            elif pidx not in part_by_idx:
                errors.append(f"reviewComments[{idx}]: part index {pidx} not found on {nid[:8]}")
            elif not (part_by_idx[pidx].get("text") or "").lstrip().startswith("【审查建议】"):
                errors.append(
                    f"reviewComments[{idx}]: part index {pidx} on {nid[:8]} is not a 【审查建议】 comment"
                )

        if action in ("append", "update"):
            text = rc.get("text") or ""
            lines = text.lstrip().splitlines()
            first_line = lines[0].strip() if lines else ""
            if not REVIEW_FIRST_LINE_RE.match(first_line):
                errors.append(
                    f"reviewComments[{idx}]: invalid first line {first_line!r} on {nid[:8]}"
                )
            bare_ids = find_bare_card_ids(text, known_short_ids)
            if bare_ids:
                errors.append(
                    f"reviewComments[{idx}]: bare card ID(s) {bare_ids} must use [label](marginnote4app://note/{{UUID}}) on {nid[:8]}"
                )
            for link_uid in extract_note_links(text):
                if link_uid.startswith("$alias:"):
                    if link_uid not in aliases:
                        errors.append(
                            f"reviewComments[{idx}]: linked note alias {link_uid} not defined in createTopRoots/cloneRoots"
                        )
                elif link_uid not in nodes and link_uid not in known_external:
                    errors.append(
                        f"reviewComments[{idx}]: linked note UUID {link_uid} not found in study set or external cache"
                    )

    # 4. relationComments
    plan_rel_keys = set()
    for idx, rel in enumerate(plan.get("relationComments") or []):
        src_nid, err = _resolve_id(rel.get("sourceNoteId"), aliases, nodes)
        if err:
            errors.append(f"relationComments[{idx}].sourceNoteId: {err}")
            continue
        text = rel.get("text") or ""
        edge, parse_errs = parse_relation_part(text, allow_alias=True)
        if edge is None or parse_errs:
            errors.append(
                f"relationComments[{idx}]: relation syntax error on {src_nid[:8]}: {parse_errs}"
            )
            continue
        tgt_uid, tgt_err = _resolve_id(edge["target_noteid"], aliases, nodes)
        if tgt_err:
            errors.append(
                f"relationComments[{idx}]: target {edge['target_noteid']} invalid ({tgt_err})"
            )
            continue
        if src_nid == tgt_uid:
            errors.append(
                f"relationComments[{idx}]: self-relation not allowed on {src_nid[:8]}"
            )
        if edge["relation"] in ("上下位", "组成"):
            src_node = aliases.get(src_nid) or nodes.get(src_nid) or {}
            if src_node.get("isReference") or src_node.get("parent") is not None:
                errors.append(
                    f"relationComments[{idx}]: {edge['relation']} 关系仅允许写在非引用顶层根卡片（概念卡/topic卡）评论中，源卡 {src_nid[:8]} 不符合"
                )
            tgt_node = aliases.get(tgt_uid) or nodes.get(tgt_uid) or {}
            if tgt_node and (tgt_node.get("isReference") or tgt_node.get("parent") is not None):
                errors.append(
                    f"relationComments[{idx}]: {edge['relation']} 关系的目标卡必须是非引用顶层根卡片（概念卡/topic卡），目标卡 {tgt_uid[:8]} 不符合"
                )
        rel_key = (src_nid, edge["relation"], tgt_uid, edge["qualifier"])
        if rel_key in existing_rel_keys:
            errors.append(
                f"relationComments[{idx}]: duplicate existing relation key {src_nid[:8]} -> {tgt_uid[:8]} ({edge['relation']})"
            )
        if rel_key in plan_rel_keys:
            errors.append(
                f"relationComments[{idx}]: duplicate relation key inside plan {src_nid[:8]} -> {tgt_uid[:8]} ({edge['relation']})"
            )
        plan_rel_keys.add(rel_key)

    # 5. hashtagOps
    for idx, hop in enumerate(plan.get("hashtagOps") or []):
        op = hop.get("operation")
        if op not in ("add", "remove", "replace"):
            errors.append(f"hashtagOps[{idx}]: invalid operation {op!r}")
            continue
        nids = hop.get("noteIds") or []
        if not nids:
            errors.append(f"hashtagOps[{idx}]: noteIds cannot be empty")
        for nidx, raw_nid in enumerate(nids):
            nid, err = _resolve_id(raw_nid, aliases, nodes)
            if err:
                errors.append(f"hashtagOps[{idx}].noteIds[{nidx}]: {err}")
                continue
            target_node = aliases.get(nid) or nodes.get(nid) or {}
            if target_node.get("isReference"):
                errors.append(
                    f"hashtagOps[{idx}]: cannot write hashtags to reference card {nid[:8]}"
                )
        tags = hop.get("hashtags") or []
        if not tags:
            errors.append(f"hashtagOps[{idx}]: hashtags cannot be empty")
        for tag in tags:
            if not is_valid_hashtag_format(tag):
                errors.append(f"hashtagOps[{idx}]: malformed hashtag {tag!r}")
                continue
            if op in ("add", "replace") and not tag.startswith(("#索引/", "#优先级/")):
                if tag in legacy_tags:
                    errors.append(
                        f"hashtagOps[{idx}]: legacy-exception tag {tag!r} cannot be added/replaced"
                    )
                elif tag not in active_tags:
                    errors.append(
                        f"hashtagOps[{idx}]: discipline tag {tag!r} not in active whitelist (discipline-tags.md)"
                    )

    # 6. deleteDuplicateRefs (4 mandatory guardrails)
    delete_set = set()
    delete_items = plan.get("deleteDuplicateRefs") or []
    for idx, item in enumerate(delete_items):
        raw_nid = item.get("noteId")
        nid, err = _resolve_id(raw_nid, {}, nodes)
        if err:
            errors.append(f"deleteDuplicateRefs[{idx}].noteId: {err}")
        else:
            delete_set.add(nid)
            touched_inbox_ids.add(nid)

    for idx, item in enumerate(delete_items):
        raw_nid = item.get("noteId")
        if not is_valid_uuid(raw_nid) or raw_nid.upper() not in nodes:
            continue
        nid = raw_nid.upper()
        node = nodes[nid]
        if not node.get("isReference"):
            errors.append(
                f"deleteDuplicateRefs[{idx}]: guardrail #1 failed — {nid[:8]} is not a reference card"
            )
        if int(node.get("childCount") or 0) != 0:
            errors.append(
                f"deleteDuplicateRefs[{idx}]: guardrail #2 failed — {nid[:8]} has childCount={node.get('childCount')}"
            )
        raw_kept = item.get("keptNoteId")
        kept_id, err = _resolve_id(raw_kept, aliases, nodes)
        if err:
            errors.append(
                f"deleteDuplicateRefs[{idx}]: guardrail #3 failed — keptNoteId {err}"
            )
        elif kept_id == nid:
            errors.append(
                f"deleteDuplicateRefs[{idx}]: guardrail #3 failed — keptNoteId equals noteId {nid[:8]}"
            )
        elif kept_id in delete_set:
            errors.append(
                f"deleteDuplicateRefs[{idx}]: guardrail #3 failed — keptNoteId {kept_id[:8]} is also in delete set"
            )

    # 7. expectedInboxIds coverage
    for raw_uid in plan.get("keepUnchanged") or []:
        uid, err = _resolve_id(raw_uid, aliases, nodes)
        if err:
            errors.append(f"keepUnchanged: {err}")
        else:
            touched_inbox_ids.add(uid)

    expected_inbox = plan.get("expectedInboxIds") or []
    missing_coverage = []
    for raw_uid in expected_inbox:
        uid, err = _resolve_id(raw_uid, {}, nodes)
        if err:
            errors.append(f"expectedInboxIds: {err}")
        elif uid not in touched_inbox_ids:
            missing_coverage.append(uid[:8])
    if missing_coverage:
        errors.append(
            f"expectedInboxIds coverage incomplete: missing {len(missing_coverage)} card(s): {missing_coverage[:10]}"
        )

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "createTopRoots": len(plan.get("createTopRoots") or []),
            "cloneRoots": len(plan.get("cloneRoots") or []),
            "moveOps": len(plan.get("moves") or []),
            "moveCards": total_move_cards,
            "reviewComments": len(plan.get("reviewComments") or []),
            "relationComments": len(plan.get("relationComments") or []),
            "hashtagOps": len(plan.get("hashtagOps") or []),
            "deleteDuplicateRefs": len(delete_items),
            "expectedInboxIds": len(expected_inbox),
        },
    }


def main(argv):
    ap = argparse.ArgumentParser(description="写前机械校验 mn-zettelkasten 执行计划。")
    ap.add_argument("--plan", required=True, help="执行计划 JSON 路径")
    ap.add_argument("--study-set", default="知识树")
    ap.add_argument("--discipline-tags", default=DEFAULT_DISCIPLINE_TAGS)
    ap.add_argument("--offline-state", help="离线测试用状态 JSON，跳过 Bridge 调用")
    ap.add_argument(
        "--offline-dir",
        help="离线校验目录（包含 moc-index.json 及可选 inbox-review.json / siblings*.json）",
    )
    ap.add_argument(
        "--extra-notes",
        action="append",
        default=[],
        help="附加外部笔记 JSON 路径（可重复，仅用于 --offline-dir）",
    )
    args = ap.parse_args(argv)

    if args.offline_state and args.offline_dir:
        raise SystemExit("--offline-state 与 --offline-dir 不能同时使用。")

    with open(args.plan, encoding="utf-8") as fh:
        plan = json.load(fh)
    discipline_tags = load_discipline_tags(args.discipline_tags)
    if args.offline_state:
        with open(args.offline_state, encoding="utf-8") as fh:
            state = json.load(fh)
    elif args.offline_dir:
        state = build_offline_dir_state(args.offline_dir, args.extra_notes)
    else:
        state = build_live_state(plan.get("studySet") or args.study_set, plan)

    report = audit_plan(plan, state, discipline_tags)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
