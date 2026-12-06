#!/usr/bin/env python3
"""Reconcile selected MarginNote review decks with their Anki mirrors."""

import argparse
import hashlib
import html
import json
import re
import sqlite3
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


MANAGED_MODELS = {
    "MarginNote Review Deck Interactive v1",
    "MarginNote3New",
}
SOURCE_FIELDS = {"sourceid", "sourcelink", "mnlink"}
TEXT_FIELDS = (
    "ClozeFront",
    "Front",
    "Back",
    "ClozeBack",
    "遮盖",
    "正面",
)
UUID_RE = re.compile(
    r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
    r"[0-9a-f]{4}-[0-9a-f]{12}\b"
)
CLOZE_RE = re.compile(r"\{\{c\d+::(.*?)(?:::[^}]*)?\}\}", re.DOTALL)
TAG_RE = re.compile(r"<[^>]+>")


class ReconcileError(RuntimeError):
    pass


def now_local():
    return datetime.now(ZoneInfo("Asia/Shanghai"))


def stamp():
    return now_local().strftime("%Y%m%d-%H%M%S")


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def request_json(url, payload=None, headers=None, timeout=300):
    body = None
    request_headers = dict(headers or {})
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        url,
        data=body,
        headers=request_headers,
        method="POST" if body is not None else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read(4000).decode("utf-8", "replace")
        raise ReconcileError("HTTP %s from %s: %s" % (exc.code, url, detail))
    except urllib.error.URLError as exc:
        raise ReconcileError("Cannot reach %s: %s" % (url, exc.reason))


class MarginNoteClient:
    def __init__(self):
        config_dir = Path.home() / ".config" / "mn-bridge"
        base_file = config_dir / "base"
        token_file = config_dir / "token"
        self.base = (
            base_file.read_text(encoding="utf-8").strip()
            if base_file.is_file()
            else "http://127.0.0.1:42340/bridge/v1"
        ).rstrip("/")
        if not token_file.is_file():
            raise ReconcileError("Missing MN Bridge token: %s" % token_file)
        self.token = token_file.read_text(encoding="utf-8").strip()

    def get(self, path, timeout=90):
        return request_json(
            self.base + path,
            headers={"Authorization": "Bearer " + self.token},
            timeout=timeout,
        )

    def post(self, path, payload, timeout=90):
        return request_json(
            self.base + path,
            payload=payload,
            headers={"Authorization": "Bearer " + self.token},
            timeout=timeout,
        )

    def get_bytes(self, path, timeout=90):
        req = urllib.request.Request(
            self.base + path,
            headers={"Authorization": "Bearer " + self.token},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise ReconcileError(
                "HTTP %s %s -> %s" % (exc.code, self.base + path, body[:400])
            )
        except Exception as exc:
            raise ReconcileError(
                "Request failed for %s: %s" % (self.base + path, exc)
            )


class AnkiClient:
    def __init__(self, url):
        self.url = url.rstrip("/")

    def call(self, action, **params):
        for attempt in range(4):
            payload = request_json(
                self.url,
                {"action": action, "version": 6, "params": params},
                timeout=300,
            )
            error = payload.get("error")
            if not error:
                return payload.get("result")
            retryable = (
                "collection lifecycle operation is active" in error.lower()
                or "collection is not available" in error.lower()
            )
            if retryable and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            raise ReconcileError("%s: %s" % (action, error))


def parse_deck_arg(value):
    if "=" in value:
        mn_title, anki_title = value.split("=", 1)
    else:
        mn_title = anki_title = value
    mn_title = mn_title.strip()
    anki_title = anki_title.strip()
    if not mn_title or not anki_title:
        raise ReconcileError("Invalid --deck value: %r" % value)
    return mn_title, anki_title


def load_mn_scope(client, mapping):
    decks = client.get("/decks").get("items", [])
    by_title = {}
    for deck in decks:
        by_title.setdefault(deck.get("title"), []).append(deck)

    scope = {}
    for mn_title in mapping:
        matches = by_title.get(mn_title, [])
        if len(matches) != 1:
            raise ReconcileError(
                "MN review deck %r must exist exactly once; found %d"
                % (mn_title, len(matches))
            )
        deck = matches[0]
        response = client.get("/decks/%s/cards" % deck["deckId"])
        cards = response.get("items", [])
        if len(cards) != response.get("cardCount", deck.get("cardCount")):
            raise ReconcileError(
                "Incomplete MN card read for %r: response=%d cardCount=%r"
                % (
                    mn_title,
                    len(cards),
                    response.get("cardCount", deck.get("cardCount")),
                )
            )
        card_map = {}
        for card in cards:
            card_id = str(card.get("cardNoteId") or "").upper()
            if not UUID_RE.fullmatch(card_id):
                raise ReconcileError(
                    "Invalid MN cardNoteId in %r: %r" % (mn_title, card_id)
                )
            if card_id in card_map:
                raise ReconcileError(
                    "Duplicate MN cardNoteId in %r: %s" % (mn_title, card_id)
                )
            card_map[card_id] = {
                "cardNoteId": card_id,
                "sourceNoteId": str(
                    card.get("sourceNoteId") or ""
                ).upper(),
                "sourceAlive": bool(card.get("sourceAlive")),
                "title": card.get("title") or "",
            }
        scope[mn_title] = {
            "deckId": deck["deckId"],
            "cardCount": deck.get("cardCount"),
            "cards": card_map,
        }
    return scope


def anki_deck_query(title):
    escaped = title.replace("\\", "\\\\").replace('"', '\\"')
    return 'deck:"%s"' % escaped


def safe_filename(value):
    cleaned = re.sub(r"[^0-9A-Za-z._-]+", "-", value).strip("-")
    return cleaned[:80] or "deck"


def export_anki_snapshot(anki, snapshot_dir):
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    deck_map = anki.call("deckNamesAndIds") or {}
    files = []
    for index, deck_name in enumerate(sorted(deck_map), start=1):
        note_ids = anki.call(
            "findNotes", query=anki_deck_query(deck_name)
        ) or []
        if not note_ids:
            continue
        path = snapshot_dir / (
            "%02d-%s.apkg" % (index, safe_filename(deck_name))
        )
        result = anki.call(
            "exportPackage",
            deck=deck_name,
            path=str(path),
            includeSched=True,
        )
        if result is not True:
            raise ReconcileError(
                "Anki snapshot failed for deck %r: %r" % (deck_name, result)
            )
        files.append(
            {
                "deck": deck_name,
                "path": str(path.resolve()),
                "queryCount": len(note_ids),
            }
        )
    if not files:
        raise ReconcileError("Anki returned no non-empty decks to snapshot")
    return files


def _collection_schema(con):
    return {
        row[0]
        for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }


def _schema_metadata(con):
    tables = _collection_schema(con)
    if "decks" in tables and "notetypes" in tables:
        decks = {
            int(row[0]): row[1]
            for row in con.execute("SELECT id, name FROM decks")
        }
        models = {
            int(row[0]): row[1]
            for row in con.execute("SELECT id, name FROM notetypes")
        }
        fields = {}
        for ntid, name in con.execute(
            "SELECT ntid, name FROM fields ORDER BY ntid, ord"
        ):
            fields.setdefault(int(ntid), []).append(name)
        return decks, models, fields

    if "col" not in tables:
        raise ReconcileError("Unsupported APKG database schema")
    row = con.execute("SELECT decks, models FROM col").fetchone()
    if not row:
        raise ReconcileError("APKG collection table is empty")
    deck_json = json.loads(row[0])
    model_json = json.loads(row[1])
    decks = {
        int(key): value.get("name", key)
        for key, value in deck_json.items()
    }
    models = {
        int(key): value.get("name", key)
        for key, value in model_json.items()
    }
    fields = {}
    for key, value in model_json.items():
        ordered = sorted(
            value.get("flds", []),
            key=lambda item: item.get("ord", 0),
        )
        fields[int(key)] = [item.get("name") for item in ordered]
    return decks, models, fields


def _plain_title(fields):
    for name in TEXT_FIELDS:
        raw = fields.get(name, "")
        if not raw or not raw.strip():
            continue
        raw = CLOZE_RE.sub(r"\1", raw)
        text = html.unescape(TAG_RE.sub(" ", raw))
        text = " ".join(text.split())
        return text[:240]
    return ""


def _source_ids(fields):
    result = set()
    for name, value in fields.items():
        if name.casefold() not in SOURCE_FIELDS or not isinstance(value, str):
            continue
        result.update(match.upper() for match in UUID_RE.findall(value))
    return sorted(result)


def parse_anki_package(path):
    with tempfile.TemporaryDirectory(prefix="mn-anki-reconcile-") as temp_dir:
        with zipfile.ZipFile(path) as archive:
            candidates = [
                name
                for name in archive.namelist()
                if name in ("collection.anki21", "collection.anki2")
            ]
            if not candidates:
                raise ReconcileError(
                    "No collection database in APKG: %s" % path
                )
            member = (
                "collection.anki21"
                if "collection.anki21" in candidates
                else candidates[0]
            )
            archive.extract(member, temp_dir)
            database = Path(temp_dir) / member
        con = sqlite3.connect(database)
        try:
            decks, models, fields_by_model = _schema_metadata(con)
            query = """
                SELECT n.id, n.guid, n.flds, n.mid, n.tags, c.did, c.odid
                FROM notes n
                JOIN cards c ON c.nid = n.id
            """
            records = {}
            for (
                note_id,
                guid,
                fields_blob,
                model_id,
                tags,
                current_deck_id,
                original_deck_id,
            ) in con.execute(query):
                field_names = fields_by_model.get(int(model_id), [])
                values = fields_blob.split("\x1f")
                field_map = dict(zip(field_names, values))
                current_deck = decks.get(int(current_deck_id), "?"+str(current_deck_id))
                original_deck = (
                    decks.get(int(original_deck_id), "")
                    if original_deck_id
                    else ""
                )
                effective_deck = original_deck or current_deck
                record = records.setdefault(
                    int(note_id),
                    {
                        "noteId": int(note_id),
                        "guid": str(guid).upper(),
                        "model": models.get(int(model_id), str(model_id)),
                        "title": _plain_title(field_map),
                        "tags": tags or "",
                        "sourceNoteIds": _source_ids(field_map),
                        "currentDecks": set(),
                        "effectiveDecks": set(),
                        "cardCount": 0,
                    },
                )
                if record["guid"] != str(guid).upper():
                    raise ReconcileError(
                        "GUID changed while merging note %s" % note_id
                    )
                record["currentDecks"].add(current_deck)
                record["effectiveDecks"].add(effective_deck)
                record["cardCount"] += 1
            return records
        finally:
            con.close()


def load_anki_snapshot(anki, snapshot_dir):
    files = export_anki_snapshot(anki, snapshot_dir)
    merged = {}
    for item in files:
        for note_id, incoming in parse_anki_package(item["path"]).items():
            if note_id not in merged:
                merged[note_id] = incoming
                continue
            current = merged[note_id]
            if current["guid"] != incoming["guid"]:
                raise ReconcileError(
                    "Note %s has conflicting GUIDs across snapshots"
                    % note_id
                )
            current["currentDecks"] |= incoming["currentDecks"]
            current["effectiveDecks"] |= incoming["effectiveDecks"]
            current["sourceNoteIds"] = sorted(
                set(current["sourceNoteIds"])
                | set(incoming["sourceNoteIds"])
            )
            current["cardCount"] = max(
                current["cardCount"], incoming["cardCount"]
            )
    for record in merged.values():
        record["currentDecks"] = sorted(record["currentDecks"])
        record["effectiveDecks"] = sorted(record["effectiveDecks"])
    return merged, files


def plan_fingerprint(mapping, scopes):
    candidates = []
    for mn_title in sorted(scopes):
        for candidate in scopes[mn_title]["deleteCandidates"]:
            candidates.append(
                {
                    "mnDeck": mn_title,
                    "ankiDeck": mapping[mn_title],
                    "noteId": candidate["noteId"],
                    "guid": candidate["guid"],
                }
            )
    candidates.sort(key=lambda item: (item["mnDeck"], item["noteId"]))
    payload = {"mapping": mapping, "deleteCandidates": candidates}
    raw = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_plan(anki, mn, mapping, snapshot_dir):
    mn_scope = load_mn_scope(mn, mapping)
    anki_records, snapshot_files = load_anki_snapshot(anki, snapshot_dir)

    by_guid = {}
    for record in anki_records.values():
        by_guid.setdefault(record["guid"], []).append(record)

    result = {}
    for mn_title, anki_title in mapping.items():
        target_cards = mn_scope[mn_title]["cards"]
        target_guid_records = {
            guid: records
            for guid, records in by_guid.items()
            if any(anki_title in record["effectiveDecks"] for record in records)
        }
        target_records = {
            guid: records[0]
            for guid, records in target_guid_records.items()
            if len(records) == 1
        }

        source_owners = {}
        for card in target_cards.values():
            source = card["sourceNoteId"]
            if source:
                source_owners.setdefault(source, []).append(card["cardNoteId"])

        present_guids = set(target_guid_records)
        common = set(target_cards) & present_guids
        missing = sorted(set(target_cards) - present_guids)
        extras = sorted(present_guids - set(target_cards))

        delete_candidates = []
        held = []
        unmanaged = []
        anomalies = []
        for guid in extras:
            records = by_guid.get(guid, [])
            if len(records) != 1:
                anomalies.append(
                    {
                        "guid": guid,
                        "reason": "duplicate_note_identity",
                        "noteIds": sorted(r["noteId"] for r in records),
                    }
                )
                continue
            record = records[0]
            if not UUID_RE.fullmatch(guid):
                anomalies.append(
                    {
                        "noteId": record["noteId"],
                        "guid": guid,
                        "reason": "invalid_guid",
                    }
                )
                continue
            if len(record["effectiveDecks"]) != 1:
                anomalies.append(
                    {
                        "noteId": record["noteId"],
                        "guid": guid,
                        "reason": "ambiguous_effective_deck",
                        "effectiveDecks": record["effectiveDecks"],
                    }
                )
                continue
            if record["model"] not in MANAGED_MODELS:
                unmanaged.append(
                    {
                        "noteId": record["noteId"],
                        "guid": guid,
                        "model": record["model"],
                        "reason": "unmanaged_model",
                    }
                )
                continue

            pending_sources = []
            complete_sources = []
            for source_id in record["sourceNoteIds"]:
                replacement_ids = source_owners.get(source_id, [])
                if not replacement_ids:
                    continue
                pending = [
                    replacement_id
                    for replacement_id in replacement_ids
                    if replacement_id not in present_guids
                ]
                if pending:
                    pending_sources.append(
                        {"sourceNoteId": source_id, "missingReplacementIds": pending}
                    )
                else:
                    complete_sources.append(
                        {"sourceNoteId": source_id, "replacementIds": replacement_ids}
                    )

            item = {
                "noteId": record["noteId"],
                "guid": guid,
                "model": record["model"],
                "title": record["title"],
                "currentDecks": record["currentDecks"],
                "effectiveDecks": record["effectiveDecks"],
                "sourceNoteIds": record["sourceNoteIds"],
            }
            if pending_sources:
                item["reason"] = "replacement_not_in_anki"
                item["pendingSources"] = pending_sources
                item["completeSources"] = complete_sources
                held.append(item)
            else:
                item["reason"] = (
                    "replacement_present"
                    if complete_sources
                    else "not_in_selected_mn_deck"
                )
                delete_candidates.append(item)

        result[mn_title] = {
            "mnTitle": mn_title,
            "ankiTitle": anki_title,
            "mnCount": len(target_cards),
            "ankiCount": sum(
                len(records) for records in target_guid_records.values()
            ),
            "intersection": len(common),
            "missing": [
                target_cards[guid] for guid in missing
            ],
            "deleteCandidates": sorted(
                delete_candidates, key=lambda item: item["noteId"]
            ),
            "held": sorted(held, key=lambda item: item["noteId"]),
            "unmanaged": sorted(
                unmanaged, key=lambda item: item["noteId"]
            ),
            "anomalies": anomalies,
        }

    return {
        "schemaVersion": 1,
        "status": "dry_run",
        "createdAt": now_local().isoformat(),
        "mapping": mapping,
        "snapshotDir": str(snapshot_dir.resolve()),
        "snapshotFiles": snapshot_files,
        "scopes": result,
        "planFingerprint": plan_fingerprint(mapping, result),
    }


def summarize(plan):
    return {
        title: {
            "mn": row["mnCount"],
            "anki": row["ankiCount"],
            "intersection": row["intersection"],
            "missing": len(row["missing"]),
            "deleteCandidates": len(row["deleteCandidates"]),
            "held": len(row["held"]),
            "unmanaged": len(row["unmanaged"]),
            "anomalies": len(row["anomalies"]),
        }
        for title, row in plan["scopes"].items()
    }


def delete_notes(anki, candidates):
    note_ids = sorted({int(item["noteId"]) for item in candidates})
    if not note_ids:
        return []
    info = anki.call("notesInfo", notes=note_ids) or []
    found = {
        int(item["noteId"]): item.get("modelName")
        for item in info
        if item
    }
    if set(found) != set(note_ids):
        raise ReconcileError(
            "Pre-delete notesInfo mismatch: expected=%s found=%s"
            % (note_ids, sorted(found))
        )
    invalid_models = {
        note_id: model
        for note_id, model in found.items()
        if model not in MANAGED_MODELS
    }
    if invalid_models:
        raise ReconcileError(
            "Refusing to delete unsupported models: %s" % invalid_models
        )

    for start in range(0, len(note_ids), 100):
        chunk = note_ids[start : start + 100]
        anki.call("deleteNotes", notes=chunk)

    post_info = anki.call("notesInfo", notes=note_ids) or []
    remaining = [
        int(item["noteId"]) for item in post_info if item
    ]
    if remaining:
        raise ReconcileError(
            "Notes still present after deleteNotes: %s" % remaining
        )
    return note_ids


def run_apply(anki, mn, args, approved):
    mapping = dict(approved["mapping"])
    requested = dict(args.deck)
    if mapping != requested:
        raise ReconcileError(
            "Deck mapping differs from the approved plan"
        )

    backup_root = Path(args.backup_dir).expanduser().resolve()
    if backup_root.exists():
        raise ReconcileError(
            "Backup directory already exists: %s" % backup_root
        )
    backup_root.mkdir(parents=True)
    pre_dir = backup_root / "pre"
    current = build_plan(anki, mn, mapping, pre_dir)
    current["status"] = "pre_delete"
    write_json(backup_root / "pre-delete-report.json", current)

    if current["planFingerprint"] != approved.get("planFingerprint"):
        raise ReconcileError(
            "Delete candidate set changed since the approved dry-run"
        )

    candidates = [
        candidate
        for scope in current["scopes"].values()
        for candidate in scope["deleteCandidates"]
    ]
    manifest = {
        "createdAt": now_local().isoformat(),
        "approvedPlanFingerprint": approved["planFingerprint"],
        "currentPlanFingerprint": current["planFingerprint"],
        "mapping": mapping,
        "deleteCandidates": candidates,
        "backupDir": str(backup_root),
        "snapshotFiles": current["snapshotFiles"],
    }
    write_json(backup_root / "delete-manifest.json", manifest)

    note_ids = delete_notes(anki, candidates)
    sync_result = None
    sync_error = None
    try:
        sync_result = anki.call("sync")
    except Exception as exc:
        sync_error = str(exc)

    post_dir = backup_root / "post"
    post = build_plan(anki, mn, mapping, post_dir)
    post["status"] = "post_delete"
    write_json(backup_root / "post-delete-report.json", post)

    exact = all(
        not row["missing"]
        and not row["deleteCandidates"]
        and not row["held"]
        and not row["anomalies"]
        for row in post["scopes"].values()
    )
    report = {
        "status": "success" if exact and sync_error is None else "attention",
        "completedAt": now_local().isoformat(),
        "deletedNoteIds": note_ids,
        "deletedCount": len(note_ids),
        "exact": exact,
        "syncResult": sync_result,
        "syncError": sync_error,
        "summary": summarize(post),
        "backupDir": str(backup_root),
        "postDeleteReport": str(
            (backup_root / "post-delete-report.json").resolve()
        ),
    }
    write_json(backup_root / "POST_DELETE_REPORT.json", report)
    return report


def resolve_apply_backup_dir(plan_path, output_dir=None, backup_dir=None):
    """Resolve backup directory in --apply mode without falling back to '/'."""
    if backup_dir:
        return str(Path(backup_dir).expanduser().resolve())
    if output_dir:
        base_dir = Path(output_dir).expanduser().resolve()
    else:
        base_dir = Path(plan_path).expanduser().resolve().parent.parent
    return str(base_dir / ("anki-delete-backup-" + stamp()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--deck",
        action="append",
        required=True,
        help="Deck pair as MN=Anki, or one title used on both sides. Repeatable.",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Directory for plans/snapshots (dry-run default: outputs; apply default: parent of --plan dir).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Delete candidates from an approved dry-run plan.",
    )
    parser.add_argument(
        "--plan",
        help="Approved dry-run plan JSON. Required with --apply.",
    )
    parser.add_argument(
        "--backup-dir",
        help="New directory for apply-mode pre/post snapshots.",
    )
    parser.add_argument(
        "--anki-url",
        default="http://127.0.0.1:8765",
        help="AnkiConnect URL (default: http://127.0.0.1:8765).",
    )
    args = parser.parse_args()

    pairs = [parse_deck_arg(value) for value in args.deck]
    mapping = {}
    for mn_title, anki_title in pairs:
        if mn_title in mapping:
            raise ReconcileError("Duplicate MN deck: %s" % mn_title)
        mapping[mn_title] = anki_title
    args.deck = mapping

    anki = AnkiClient(args.anki_url)
    mn = MarginNoteClient()
    revision = anki.call("version")

    if args.apply:
        if not args.plan:
            raise ReconcileError("--plan is required with --apply")
        approved = json.loads(
            Path(args.plan).expanduser().read_text(encoding="utf-8")
        )
        if approved.get("status") != "dry_run":
            raise ReconcileError("Approved plan must have status=dry_run")
        args.backup_dir = resolve_apply_backup_dir(
            args.plan, args.output_dir, args.backup_dir
        )
        report = run_apply(anki, mn, args, approved)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["status"] == "success" else 2

    root = Path(args.output_dir or "outputs").expanduser().resolve()
    snapshot_dir = root / ("mn-anki-reconcile-" + stamp())
    plan = build_plan(anki, mn, mapping, snapshot_dir)
    plan_path = snapshot_dir / "reconcile-plan.json"
    write_json(plan_path, plan)
    print(
        json.dumps(
            {
                "status": "dry_run",
                "ankiConnectVersion": revision,
                "summary": summarize(plan),
                "planFingerprint": plan["planFingerprint"],
                "planPath": str(plan_path),
                "snapshotDir": str(snapshot_dir),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ReconcileError as exc:
        raise SystemExit("mn-anki-reconcile: %s" % exc)
