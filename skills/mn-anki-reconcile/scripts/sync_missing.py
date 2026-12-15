#!/usr/bin/env python3
"""Incrementally import missing MN cards into Anki reusing MarginNote3New unchanged."""

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
from pathlib import Path

import reconcile

MODEL_NAME = "MarginNote3New"
EXPECTED_FIELDS = [
    "Front",
    "ClozeFront",
    "Back",
    "ClozeBack",
    "MNLink",
    "TextBack",
    "Remarks",
    "TextFront",
    "MNMindMap",
]
SUPPORTED_PART_KINDS = {"text", "excerpt_image"}
BOLD_CLOZE_RE = re.compile(r"\*\*([^*\n]+?)\*\*")
CHOICE_EXPLANATION_RE = re.compile(r"\n\s*解析[：:]")
FOOTNOTE_DEF_LINE_RE = re.compile(r"^\[\^\d+\]:")
FOOTNOTE_REF_RE = re.compile(r"\[\^\d+\]")
TAG_RE = re.compile(r"<[^>]+>")


def sha256_obj(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def capture_model_baseline(anki):
    models = anki.call("modelNamesAndIds") or {}
    if MODEL_NAME not in models:
        raise reconcile.ReconcileError(
            "Anki model %r not found; available=%s" % (MODEL_NAME, sorted(models))
        )
    fields = anki.call("modelFieldNames", modelName=MODEL_NAME)
    if fields != EXPECTED_FIELDS:
        raise reconcile.ReconcileError(
            "Unexpected %s fields: %s" % (MODEL_NAME, fields)
        )
    return {
        "modelId": int(models[MODEL_NAME]),
        "modelNamesAndIds": models,
        "fieldsHash": sha256_obj(fields),
        "templatesHash": sha256_obj(
            anki.call("modelTemplates", modelName=MODEL_NAME)
        ),
        "stylingHash": sha256_obj(
            anki.call("modelStyling", modelName=MODEL_NAME)
        ),
    }


def assert_model_unchanged(anki, baseline, stage):
    current = capture_model_baseline(anki)
    for key in (
        "modelId",
        "modelNamesAndIds",
        "fieldsHash",
        "templatesHash",
        "stylingHash",
    ):
        if current[key] != baseline[key]:
            raise reconcile.ReconcileError(
                "Model invariant broken (%s) at %s: before=%s after=%s"
                % (key, stage, baseline[key], current[key])
            )


def batch_get_notes(mn, note_ids):
    out = {}
    unique_ids = list(dict.fromkeys(note_ids))
    for start in range(0, len(unique_ids), 200):
        chunk = unique_ids[start : start + 200]
        res = mn.post("/notes/batch-get", {"noteIds": chunk})
        for item in res.get("items", []):
            nid = item.get("noteid")
            if nid:
                out[nid.upper()] = item
    return out


def doc_titles_by_study_sets(mn, topic_ids):
    doc_titles = {}
    for topic_id in sorted({tid for tid in topic_ids if tid}):
        res = mn.get("/study-sets/%s/documents" % topic_id)
        for item in res.get("items", []):
            md5 = item.get("bookmd5")
            if md5:
                doc_titles[md5] = item.get("title") or ""
    return doc_titles


MIME_TO_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def unsupported_reasons(card_note, source_note):
    """Fail closed when either note carries unsupported media, occlusions, blanks, or ink."""
    reasons = []
    for label, note in (("card", card_note), ("source", source_note)):
        if note.get("hasBlank"):
            reasons.append("%s:hasBlank" % label)
        if note.get("hasInk"):
            reasons.append("%s:hasInk" % label)
        for part in note.get("parts") or []:
            kind = part.get("kind")
            if kind not in SUPPORTED_PART_KINDS:
                reasons.append("%s:part:%s" % (label, kind or "unknown"))
            elif kind == "excerpt_image" and not part.get("contentPath"):
                reasons.append("%s:part:excerpt_image_missing_path" % label)
    return sorted(set(reasons))


def to_plain_html(text):
    escaped = html.escape(text.strip(), quote=True)
    return escaped.replace("\r\n", "\n").replace("\n", "<br/>")


def strip_cloze_footnotes(text):
    """Strip Markdown footnote definitions (and inline refs) from Cloze front while keeping ClozeBack full."""
    lines = text.replace("\r\n", "\n").splitlines()
    kept = []
    in_footnote = False
    removed_any = False
    for line in lines:
        if FOOTNOTE_DEF_LINE_RE.match(line):
            in_footnote = True
            removed_any = True
            continue
        if in_footnote:
            if line.strip() == "" or line.startswith((" ", "\t")):
                continue
            in_footnote = False
        kept.append(line)
    if not removed_any:
        return text
    stripped = FOOTNOTE_REF_RE.sub("", "\n".join(kept)).strip()
    if not stripped:
        return text
    if BOLD_CLOZE_RE.search(text) and not BOLD_CLOZE_RE.search(stripped):
        return text
    return stripped


def to_cloze_html(text):
    escaped = html.escape(text.strip(), quote=True)
    clozed = BOLD_CLOZE_RE.sub(r"<strong>{{c1::\1}}</strong>", escaped)
    return clozed.replace("\r\n", "\n").replace("\n", "<br/>")


def wrap_noteblock(inner_html):
    return (
        '<div class="mbooks-highlightblock">'
        '<div class="mbooks-noteblock"  >%s</div></div>' % inner_html
    )


def extract_source_parts(source_note):
    parts = source_note.get("parts") or []
    excerpt_images = [p for p in parts if p.get("kind") == "excerpt_image"]
    image_indices = {
        p.get("index")
        for p in excerpt_images
        if p.get("index") is not None
    }
    texts = source_note.get("texts") or []
    body_blocks = []
    meta_blocks = []
    for item in texts:
        if item.get("index") in image_indices:
            continue
        txt = (item.get("text") or "").strip()
        if not txt:
            continue
        if item.get("excerpt"):
            body_blocks.append(txt)
        elif "*Reference*" in txt or "*Section*" in txt or "*Topic*" in txt:
            meta_blocks.append(txt)
        elif not body_blocks:
            body_blocks.append(txt)
    if not body_blocks and not excerpt_images:
        raise reconcile.ReconcileError(
            "Source note %s has no body text" % source_note.get("noteid")
        )
    return "\n\n".join(body_blocks), "\n".join(meta_blocks).strip(), excerpt_images


def build_meta_html(meta_text):
    if not meta_text:
        return ""
    inner = to_plain_html(meta_text)
    if not meta_text.lstrip().startswith("---"):
        inner = "---<br/>" + inner
    return inner + "<br/>"


def build_mnlink(source_note, doc_titles):
    sid = source_note["noteid"]
    anchor = source_note.get("sourceAnchor") or {}
    bookmd5 = anchor.get("bookmd5") or ""
    page = anchor.get("page")
    doc_title = doc_titles.get(bookmd5) or "MarginNote"
    label = "&lt;%s&gt;" % html.escape(doc_title, quote=False)
    if page is not None:
        label += " - %s" % page
    return (
        '<div><a href = "marginnote4app://note/%s" '
        'style = "font-size:70%%;margin-left: 10px;margin-right: 10px;">'
        "%s</a></div>" % (sid, label)
    )


def build_excerpt_image_refs(source_note, excerpt_images):
    sid = source_note["noteid"].upper()
    refs = []
    for idx, part in enumerate(excerpt_images):
        ext = MIME_TO_EXT.get((part.get("mimeType") or "").lower(), ".png")
        content_id = part.get("contentId") or ("idx%s" % part.get("index", idx))
        filename = "mn_%s_%s%s" % (
            reconcile.safe_filename(sid),
            reconcile.safe_filename(content_id),
            ext,
        )
        refs.append(
            {
                "filename": filename,
                "contentPath": part["contentPath"],
                "mimeType": part.get("mimeType") or "image/png",
            }
        )
    return refs


def render_fields(card_note, source_note, doc_titles):
    """Map an MN review card + source card into MarginNote3New's 9 fields."""
    source_body, meta_text, excerpt_images = extract_source_parts(source_note)
    meta_html = build_meta_html(meta_text)
    mnlink = build_mnlink(source_note, doc_titles)
    media_refs = build_excerpt_image_refs(source_note, excerpt_images)
    images_html = "".join(
        '<br/><img src="%s"/>' % html.escape(ref["filename"], quote=True)
        for ref in media_refs
    )

    card_texts = card_note.get("texts") or []
    card_is_auto = any(t.get("excerpt") for t in card_texts)
    non_empty_card_texts = [
        (t.get("text") or "").strip()
        for t in card_texts
        if (t.get("text") or "").strip()
    ]

    has_math = "$$" in source_body or any("$$" in t for t in non_empty_card_texts)

    if card_is_auto or not non_empty_card_texts:
        front_source = source_body
        if source_body.lstrip().startswith("Q:") and CHOICE_EXPLANATION_RE.search(
            source_body
        ):
            card_type = "choice"
            front_source = CHOICE_EXPLANATION_RE.split(
                source_body, maxsplit=1
            )[0].strip()
        else:
            card_type = "cloze"
            front_source = strip_cloze_footnotes(source_body)
        front_html = wrap_noteblock(meta_html)
        cloze_front = to_cloze_html(front_source) + "<br/>"
        if card_type == "cloze" and images_html:
            cloze_front += images_html
        back_html = wrap_noteblock(meta_html)
        cloze_back = to_cloze_html(source_body) + "<br/>" + images_html
    else:
        card_front = non_empty_card_texts[0]
        if BOLD_CLOZE_RE.search(card_front):
            card_type = "choice"
            front_html = wrap_noteblock(meta_html)
            cloze_front = to_cloze_html(card_front) + "<br/>"
            back_html = wrap_noteblock(meta_html)
            cloze_back = to_cloze_html(source_body) + "<br/>" + images_html
        else:
            card_type = "qa"
            front_html = wrap_noteblock(
                to_plain_html(card_front) + "<br/>" + meta_html
            )
            cloze_front = ""
            back_html = wrap_noteblock(meta_html)
            cloze_back = to_cloze_html(source_body) + "<br/>" + images_html

    fields = [
        front_html,   # Front
        cloze_front,  # ClozeFront
        back_html,    # Back
        cloze_back,   # ClozeBack
        mnlink,       # MNLink
        "",           # TextBack
        "",           # Remarks
        "",           # TextFront
        "",           # MNMindMap
    ]
    return card_type, fields, has_math, media_refs


def compute_sfld_csum(front_html):
    sfld = TAG_RE.sub("", html.unescape(front_html)).strip()
    csum = int(hashlib.sha1(sfld.encode("utf-8")).hexdigest()[:8], 16)
    return sfld, csum


def select_pilot_items(rendered_items):
    """Pick up to 1 representative note per cardType (cloze, qa, choice)."""
    picked = []
    seen_types = set()
    for target_type in ("cloze", "qa", "choice"):
        for item in rendered_items:
            if item["cardType"] == target_type and target_type not in seen_types:
                picked.append(item)
                seen_types.add(target_type)
                break
    return picked


def find_template_apkg(plan, anki_title, anki, out_dir):
    for entry in plan.get("snapshotFiles") or []:
        if entry.get("deck") == anki_title:
            path = Path(entry.get("path") or "")
            if path.is_file():
                return str(path)
    snap_path = out_dir / (
        "template-%s.apkg" % reconcile.safe_filename(anki_title)
    )
    snap_path.parent.mkdir(parents=True, exist_ok=True)
    result = anki.call(
        "exportPackage", deck=anki_title, path=str(snap_path), includeSched=True
    )
    if result is not True:
        raise reconcile.ReconcileError(
            "Failed to export template APKG for deck %r: %r" % (anki_title, result)
        )
    return str(snap_path)


def _locate_model_in_col(models):
    for model_id, model in models.items():
        if model.get("name") == MODEL_NAME:
            if int(model.get("type", 0)) != 0:
                raise reconcile.ReconcileError(
                    "%s must be standard type=0, got %r"
                    % (MODEL_NAME, model.get("type"))
                )
            ordered = sorted(
                model.get("flds") or [], key=lambda f: f.get("ord", 0)
            )
            names = [f.get("name") for f in ordered]
            if names != EXPECTED_FIELDS:
                raise reconcile.ReconcileError(
                    "Template APKG %s fields mismatch: %s" % (MODEL_NAME, names)
                )
            return str(model_id), dict(model)
    raise reconcile.ReconcileError(
        "Model %r not found in template APKG" % MODEL_NAME
    )


def build_apkg(template_apkg, deck_name, rendered_items, out_apkg, expected_model_id=None, media_files=None):
    """Build an incremental APKG reusing MarginNote3New with mod strictly < local mod."""
    out_path = Path(out_apkg)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="mn-anki-sync-") as temp_dir:
        with zipfile.ZipFile(template_apkg, "r") as zf:
            names = set(zf.namelist())
            db_member = (
                "collection.anki21"
                if "collection.anki21" in names
                else ("collection.anki2" if "collection.anki2" in names else None)
            )
            if not db_member:
                raise reconcile.ReconcileError(
                    "Template APKG missing collection database: %s"
                    % template_apkg
                )
            zf.extract(db_member, temp_dir)
            extra_members = []
            for extra in ("meta", "collection.anki2"):
                if extra != db_member and extra in names:
                    zf.extract(extra, temp_dir)
                    extra_members.append(extra)

        db_path = Path(temp_dir) / db_member
        con = sqlite3.connect(db_path)
        try:
            col_row = con.execute("SELECT models, decks FROM col").fetchone()
            if not col_row:
                raise reconcile.ReconcileError("Template col table is empty")
            models = json.loads(col_row[0])
            decks = json.loads(col_row[1])

            model_id_str, mn_model = _locate_model_in_col(models)
            if expected_model_id is not None and int(model_id_str) != int(
                expected_model_id
            ):
                raise reconcile.ReconcileError(
                    "Template model ID %s != local %s"
                    % (model_id_str, expected_model_id)
                )

            mn_model["mod"] = max(1, int(mn_model.get("mod", 1)) - 1)
            mn_model["usn"] = 0
            kept_models = {model_id_str: mn_model}

            target_deck_id = None
            for did, deck_obj in decks.items():
                if deck_obj.get("name") == deck_name:
                    target_deck_id = int(did)
                    deck_obj["mod"] = max(1, int(deck_obj.get("mod", 1)) - 1)
                    deck_obj["usn"] = 0
            if target_deck_id is None:
                raise reconcile.ReconcileError(
                    "Deck %r not found in template APKG" % deck_name
                )

            now_sec = int(time.time())
            con.execute(
                "UPDATE col SET mod = ?, models = ?, decks = ?, usn = 0",
                (
                    now_sec * 1000,
                    json.dumps(kept_models, ensure_ascii=False),
                    json.dumps(decks, ensure_ascii=False),
                ),
            )
            con.execute("DELETE FROM notes")
            con.execute("DELETE FROM cards")
            con.execute("DELETE FROM revlog")
            con.execute("DELETE FROM graves")

            base_ms = int(time.time() * 1000)
            written = []
            for idx, item in enumerate(rendered_items):
                nid = base_ms + idx * 2
                cid = nid + 1
                guid = item["cardNoteId"].upper()
                sfld, csum = compute_sfld_csum(item["fields"][0])
                tags = [
                    str(t).lstrip("#").strip()
                    for t in (item.get("hashtags") or [])
                    if str(t).strip()
                ]
                tags_str = (" " + " ".join(tags) + " ") if tags else ""

                con.execute(
                    "INSERT INTO notes (id, guid, mid, mod, usn, tags, flds, sfld, csum, flags, data) "
                    "VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, 0, '')",
                    (
                        nid,
                        guid,
                        int(model_id_str),
                        now_sec,
                        tags_str,
                        "\x1f".join(item["fields"]),
                        sfld,
                        csum,
                    ),
                )
                con.execute(
                    "INSERT INTO cards (id, nid, did, ord, mod, usn, type, queue, due, ivl, factor, reps, lapses, left, odue, odid, flags, data) "
                    "VALUES (?, ?, ?, 0, ?, 0, 0, 0, ?, 0, 0, 0, 0, 0, 0, 0, 0, '{}')",
                    (cid, nid, target_deck_id, now_sec, idx + 1),
                )
                written.append(
                    {
                        "guid": guid,
                        "sourceNoteId": item["sourceNoteId"],
                        "cardType": item["cardType"],
                        "ankiNoteId": nid,
                        "ankiCardId": cid,
                    }
                )
            con.commit()
        finally:
            con.close()

        media_map = {}
        media_entries = []
        for media_idx, (filename, raw_bytes) in enumerate(sorted((media_files or {}).items())):
            arc_name = str(media_idx)
            media_map[arc_name] = filename
            entry_path = Path(temp_dir) / arc_name
            entry_path.write_bytes(raw_bytes)
            media_entries.append((entry_path, arc_name))

        media_path = Path(temp_dir) / "media"
        media_path.write_text(json.dumps(media_map, ensure_ascii=False), encoding="utf-8")

        tmp_out = out_path.with_suffix(out_path.suffix + ".tmp")
        with zipfile.ZipFile(tmp_out, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for extra in extra_members:
                zout.write(Path(temp_dir) / extra, extra)
            for entry_path, arc_name in media_entries:
                zout.write(entry_path, arc_name)
            zout.write(db_path, db_member)
            zout.write(media_path, "media")
        shutil.move(str(tmp_out), str(out_path))

    return {
        "outApkg": str(out_path.resolve()),
        "modelId": int(model_id_str),
        "modelMod": mn_model["mod"],
        "deckId": target_deck_id,
        "notes": written,
    }


def select_mapping(plan, deck_args):
    plan_mapping = dict(plan.get("mapping") or {})
    if not plan_mapping:
        raise reconcile.ReconcileError("Plan has empty mapping")
    if not deck_args:
        return plan_mapping
    selected = {}
    for value in deck_args:
        mn_title, anki_title = reconcile.parse_deck_arg(value)
        if mn_title not in plan_mapping:
            raise reconcile.ReconcileError(
                "Deck %r is not in plan mapping %s"
                % (mn_title, sorted(plan_mapping))
            )
        if plan_mapping[mn_title] != anki_title:
            raise reconcile.ReconcileError(
                "Deck mapping mismatch for %r: plan=%r requested=%r"
                % (mn_title, plan_mapping[mn_title], anki_title)
            )
        selected[mn_title] = anki_title
    return selected


def prepare_deck_sync(mn, plan, mn_title, doc_titles=None, pilot=False):
    scope = (plan.get("scopes") or {}).get(mn_title)
    if not scope:
        raise reconcile.ReconcileError("Scope %r not found in plan" % mn_title)
    missing = list(scope.get("missing") or [])
    if not missing:
        return {
            "mnTitle": mn_title,
            "ankiTitle": scope.get("ankiTitle") or mn_title,
            "missingCount": 0,
            "ready": [],
            "skippedUnsupported": [],
            "mathNotice": [],
            "typeCounts": {},
        }

    all_ids = [item["cardNoteId"] for item in missing] + [
        item["sourceNoteId"] for item in missing
    ]
    notes_map = batch_get_notes(mn, all_ids)
    not_found = [
        nid.upper()
        for nid in all_ids
        if nid.upper() not in notes_map or not notes_map[nid.upper()].get("found")
    ]
    if not_found:
        raise reconcile.ReconcileError(
            "MN notes missing for %r: %s" % (mn_title, sorted(set(not_found)))
        )

    if doc_titles is None:
        topic_ids = [
            notes_map[item["sourceNoteId"].upper()].get("topicid")
            for item in missing
        ]
        doc_titles = doc_titles_by_study_sets(mn, topic_ids)

    rendered = []
    skipped_unsupported = []
    math_notice = []
    type_counts = {}
    for item in missing:
        cid_up = item["cardNoteId"].upper()
        sid_up = item["sourceNoteId"].upper()
        card_note = notes_map[cid_up]
        source_note = notes_map[sid_up]

        reasons = unsupported_reasons(card_note, source_note)
        if reasons:
            skipped_unsupported.append(
                {
                    "cardNoteId": cid_up,
                    "sourceNoteId": sid_up,
                    "reasons": reasons,
                }
            )
            continue

        card_type, fields, has_math, media_refs = render_fields(
            card_note, source_note, doc_titles
        )
        type_counts[card_type] = type_counts.get(card_type, 0) + 1
        if has_math:
            math_notice.append(cid_up)
        rendered.append(
            {
                "cardNoteId": cid_up,
                "sourceNoteId": sid_up,
                "cardType": card_type,
                "fields": fields,
                "hashtags": source_note.get("hashtags") or [],
                "mediaRefs": media_refs,
            }
        )

    if pilot:
        rendered = select_pilot_items(rendered)

    return {
        "mnTitle": mn_title,
        "ankiTitle": scope.get("ankiTitle") or mn_title,
        "missingCount": len(missing),
        "ready": rendered,
        "skippedUnsupported": skipped_unsupported,
        "mathNotice": math_notice,
        "typeCounts": type_counts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--plan",
        required=True,
        help="Path to reconcile-plan.json or post-delete-report.json.",
    )
    parser.add_argument(
        "--deck",
        action="append",
        default=[],
        help="Subset of deck pairs (MN or MN=Anki). Defaults to all in plan.",
    )
    parser.add_argument(
        "--pilot",
        action="store_true",
        help="Select up to 1 cloze + 1 qa + 1 choice per deck and skip AnkiWeb sync.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Build APKG(s) and import into Anki via AnkiConnect.",
    )
    parser.add_argument(
        "--no-sync",
        action="store_true",
        help="Skip AnkiConnect sync after --apply.",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Directory for generated APKGs and sync report.",
    )
    parser.add_argument(
        "--anki-url",
        default="http://127.0.0.1:8765",
        help="AnkiConnect URL (default: http://127.0.0.1:8765).",
    )
    args = parser.parse_args()

    plan_path = Path(args.plan).expanduser().resolve()
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    mapping = select_mapping(plan, args.deck)

    out_dir = (
        Path(args.output_dir).expanduser().resolve()
        if args.output_dir
        else plan_path.parent.parent / ("anki-sync-" + reconcile.stamp())
    )

    anki = reconcile.AnkiClient(args.anki_url)
    mn = reconcile.MarginNoteClient()
    anki.call("version")
    baseline = capture_model_baseline(anki)

    deck_plans = {}
    for mn_title in mapping:
        deck_plans[mn_title] = prepare_deck_sync(
            mn, plan, mn_title, pilot=args.pilot
        )

    summary = {
        mn_title: {
            "ankiTitle": dp["ankiTitle"],
            "missingInPlan": dp["missingCount"],
            "readyCount": len(dp["ready"]),
            "readyTypes": dp["typeCounts"],
            "skippedUnsupported": len(dp["skippedUnsupported"]),
            "mathNotice": len(dp["mathNotice"]),
            "excerptImageCards": sum(1 for item in dp["ready"] if item.get("mediaRefs")),
            "excerptImageCount": sum(len(item.get("mediaRefs") or []) for item in dp["ready"]),
        }
        for mn_title, dp in deck_plans.items()
    }

    if not args.apply:
        print(
            json.dumps(
                {
                    "status": "dry_run",
                    "pilot": bool(args.pilot),
                    "totalMissing": sum(
                        dp["missingCount"] for dp in deck_plans.values()
                    ),
                    "totalReady": sum(
                        len(dp["ready"]) for dp in deck_plans.values()
                    ),
                    "baselineModel": {
                        "name": MODEL_NAME,
                        "modelId": baseline["modelId"],
                        "fieldsHash": baseline["fieldsHash"],
                        "templatesHash": baseline["templatesHash"],
                        "stylingHash": baseline["stylingHash"],
                    },
                    "decks": summary,
                    "skippedDetails": {
                        k: v["skippedUnsupported"]
                        for k, v in deck_plans.items()
                        if v["skippedUnsupported"]
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    imported = {}
    for mn_title, dp in deck_plans.items():
        if not dp["ready"]:
            imported[mn_title] = {"importedCount": 0, "apkg": None}
            continue
        template_apkg = find_template_apkg(plan, dp["ankiTitle"], anki, out_dir)
        out_apkg = out_dir / (
            "%s-%s.apkg"
            % (
                "pilot" if args.pilot else "sync",
                reconcile.safe_filename(dp["ankiTitle"]),
            )
        )
        media_files = {}
        for item in dp["ready"]:
            for ref in item.get("mediaRefs") or []:
                fname = ref["filename"]
                if fname not in media_files:
                    media_files[fname] = mn.get_bytes(ref["contentPath"])
        pkg_info = build_apkg(
            template_apkg,
            dp["ankiTitle"],
            dp["ready"],
            str(out_apkg),
            expected_model_id=baseline["modelId"],
            media_files=media_files,
        )
        res = anki.call("importPackage", path=pkg_info["outApkg"])
        if res is not True:
            raise reconcile.ReconcileError(
                "importPackage failed for %r: %r" % (dp["ankiTitle"], res)
            )
        time.sleep(1)
        assert_model_unchanged(anki, baseline, "post_import_" + mn_title)
        imported[mn_title] = {
            "importedCount": len(pkg_info["notes"]),
            "apkg": pkg_info["outApkg"],
            "notes": pkg_info["notes"],
        }

    post_plan = reconcile.build_plan(
        anki, mn, mapping, out_dir / "post-reconcile"
    )
    sync_performed = False
    sync_error = None
    if not args.pilot and not args.no_sync and any(
        item["importedCount"] > 0 for item in imported.values()
    ):
        try:
            anki.call("sync")
            sync_performed = True
        except Exception as exc:
            sync_error = str(exc)
        assert_model_unchanged(anki, baseline, "post_sync")

    report = {
        "status": "success" if sync_error is None else "attention",
        "pilot": bool(args.pilot),
        "syncPerformed": sync_performed,
        "syncError": sync_error,
        "baselineModel": baseline,
        "imported": imported,
        "skippedUnsupported": {
            k: v["skippedUnsupported"]
            for k, v in deck_plans.items()
            if v["skippedUnsupported"]
        },
        "mathNotice": {
            k: v["mathNotice"] for k, v in deck_plans.items() if v["mathNotice"]
        },
        "postReconcileSummary": reconcile.summarize(post_plan),
        "outputDir": str(out_dir.resolve()),
    }
    report_path = out_dir / "sync-report.json"
    reconcile.write_json(report_path, report)
    print(
        json.dumps(
            {
                "status": report["status"],
                "pilot": report["pilot"],
                "syncPerformed": sync_performed,
                "syncError": sync_error,
                "importedCounts": {
                    k: v["importedCount"] for k, v in imported.items()
                },
                "postReconcileSummary": report["postReconcileSummary"],
                "reportPath": str(report_path.resolve()),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if sync_error is None else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except reconcile.ReconcileError as exc:
        raise SystemExit("mn-anki-sync: %s" % exc)
