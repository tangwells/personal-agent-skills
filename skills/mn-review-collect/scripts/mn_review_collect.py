#!/usr/bin/env python3
"""Recolour completed cards, then collect review cards by destination.

* Completed cards from mn-deck-jump processing.json -> colorIndex 14 (dark gray),
  while treating both 8 (orange, mn-distill excerpt cards) and 14 (dark gray,
  chapter/done cards) as completed terminal states.
* colorIndex 1 (浅绿) -> each study set's uniquely named, existing review deck.
  Cards in that deck whose source is no longer colorIndex 1 are removed from
  the review deck only; the source card is left untouched.
* colorIndex 0/4/13/15 (浅黄/黄/浅灰/紫) -> one shared 渐进学习 deck.
* colorIndex 8 (橙) and 14 (深灰) completed-terminal review cards are removed
  from the shared deck by default.

Read the runtime /guide before using this. The same-named green deck is never
created automatically: it is part of the user's study-set binding convention.
"""
import argparse
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

ANKI = "http://127.0.0.1:8765"

DEFAULT_EXCLUDE = ["知识树", "卡片盒", "词典"]
GREEN_EXCLUDE = ["知识树", "卡片盒"]
DEFAULT_DECK = "渐进学习"
ORANGE_COLOR = 8
DARK_GRAY_COLOR = 14
DONE_TARGET_COLOR = DARK_GRAY_COLOR
DONE_TERMINAL_COLORS = (ORANGE_COLOR, DARK_GRAY_COLOR)
DONE_TARGET_COLORS = [DONE_TARGET_COLOR]
# (colorIndex, 名称, 期望色族) —— 色板逐集现读，对不上就跳过该集（--force-colors 可绕过）
COLOR_SPECS = [
    (1, "浅绿", "green"),
    (0, "浅黄", "yellow"),
    (4, "黄", "yellow"),
    (8, "橙", "orange"),
    (13, "浅灰", "gray"),
    (14, "深灰", "gray"),
    (15, "紫", "purple"),
]
GREEN_COLORS = [spec[0] for spec in COLOR_SPECS if spec[1] == "浅绿"]
ORANGE_COLORS = [ORANGE_COLOR]
DARK_GRAY_COLORS = [DARK_GRAY_COLOR]
DEFAULT_COLORS = [spec[0] for spec in COLOR_SPECS
                  if spec[1] not in ("浅绿", "橙", "深灰")]
BATCH = 50
METADATA_BATCH = 200
PAGE = 5000
PROGRESS_SECONDS = 15
_CONFIG = {}
_COLOR_OVERRIDES = {}


class BridgeError(RuntimeError):
    def __init__(self, path, status, payload):
        self.path = path
        self.status = status
        self.payload = payload or {}
        error = self.payload.get("error") or {}
        self.code = error.get("code")
        self.details = error.get("details") or {}
        message = error.get("message") or self.payload.get("raw") or ""
        super().__init__("bridge %s -> HTTP %s %s %s"
                         % (path, status, self.code or "", message))


def log(msg):
    print("%s %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


# ------------------------------------------------------------------ colours
def rgb_of(hex_color):
    h = (hex_color or "").lstrip("#")
    if len(h) != 6:
        return None
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return None


def hue_of(rgb):
    r, g, b = rgb
    mx, mn = max(rgb), min(rgb)
    if mx == mn:
        return None
    d = float(mx - mn)
    if mx == r:
        return 60.0 * (((g - b) / d) % 6)
    if mx == g:
        return 60.0 * ((b - r) / d + 2)
    return 60.0 * ((r - g) / d + 4)


def color_family(hex_color):
    """把 hex 粗分到色族，用来核对「索引 N 在这套色板里是不是浅黄/黄/浅灰/紫」。"""
    rgb = rgb_of(hex_color)
    if rgb is None:
        return "unknown"
    if max(rgb) - min(rgb) <= 24:
        return "gray"
    h = hue_of(rgb)
    if h is None:
        return "gray"
    if h < 20 or h >= 330:
        return "red"
    if h < 45:
        return "orange"
    if h < 72:
        return "yellow"
    if h < 170:
        return "green"
    if h < 250:
        return "blue"
    return "purple"


def parse_colors(text):
    colors = []
    for part in str(text).split(","):
        part = part.strip()
        if part:
            colors.append(int(part))
    return colors or list(DEFAULT_COLORS)


# ------------------------------------------------------------------ marginnote
def config():
    if not _CONFIG:
        home = os.path.expanduser("~")
        cfg = os.path.join(home, ".config", "mn-bridge")
        base = os.environ.get("MN_BRIDGE_BASE")
        token = os.environ.get("MN_BRIDGE_TOKEN")
        if not base:
            base = open(os.path.join(cfg, "base")).read().strip()
        if not token:
            token = open(os.path.join(cfg, "token")).read().strip()
        _CONFIG["base"] = base.rstrip("/")
        _CONFIG["token"] = token
    return _CONFIG["base"], _CONFIG["token"]


def bridge(path, method="GET", body=None, retries=4, timeout=180):
    base, token = config()
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                blob = resp.read()
                return json.loads(blob.decode()) if blob else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode()
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = {"raw": raw[:400]}
            error = BridgeError(path, exc.code, payload)
            if error.code == "MAX_REQUIRED":
                raise RuntimeError("403 MAX_REQUIRED：该账号没有 MarginNote Max，写入被拒绝，停止。")
            if exc.code in (429, 500, 502, 503) and attempt < retries - 1:
                time.sleep(3 * (attempt + 1))
                continue
            raise error
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(3 * (attempt + 1))


def list_study_sets():
    items, cursor = [], None
    while True:
        path = "/library/study-sets"
        if cursor:
            path += "?cursor=" + urllib.parse.quote(str(cursor))
        res = bridge(path)
        items.extend(res.get("items", []))
        cursor = res.get("nextCursor")
        if not cursor:
            return items


def palette_checks(topicid, colors):
    pal = bridge("/study-sets/%s/note-palette" % topicid)
    hexes = {}
    for c in pal.get("colors", []):
        hexes[c.get("colorIndex")] = ((c.get("displayColor") or {}).get("hex") or "")
    checks = []
    for index, label, family in COLOR_SPECS:
        if index not in colors:
            continue
        hex_color = hexes.get(index, "")
        got = color_family(hex_color)
        checks.append({"index": index, "label": label, "hex": hex_color,
                       "family": got, "ok": got == family})
    return pal, checks


def discover(exclude, colors):
    """列纳入的学习集，并现读每集色板、核对目标索引的实际颜色。"""
    out = []
    for s in list_study_sets():
        if s["title"] in exclude:
            continue
        pal, checks = palette_checks(s["topicid"], colors)
        out.append({"title": s["title"], "topicid": s["topicid"],
                    "paletteSource": pal.get("source"), "checks": checks,
                    "ok": all(c["ok"] for c in checks)})
    return out


def note_colors(topicid):
    """该学习集全部脑图卡的 {noteid: colorIndex}（tree 顺序）。"""
    nodes, cursor = [], None
    while True:
        path = "/study-sets/%s/tree?limit=%d" % (topicid, PAGE)
        if cursor:
            path += "&cursor=" + str(cursor)
        page = bridge(path)
        nodes.extend(page.get("nodes", []))
        cursor = page.get("nextCursor")
        if not cursor:
            break
    ids = [n.get("noteid") or n.get("id") for n in nodes]
    ids = [nid for nid in ids if nid]
    colors = {}
    for i in range(0, len(ids), 200):
        res = bridge("/notes/batch-get", "POST", {"noteIds": ids[i:i + 200]})
        for item in res.get("items", []):
            nid = item.get("noteid") or item.get("noteId") or item.get("id")
            color = (item.get("metadata") or {}).get("colorIndex")
            colors[nid] = _COLOR_OVERRIDES.get(nid, color)
    return colors


def note_titles(note_ids):
    out = {}
    note_ids = list(note_ids)
    for i in range(0, len(note_ids), 200):
        res = bridge("/notes/batch-get", "POST", {"noteIds": note_ids[i:i + 200]})
        for item in res.get("items", []):
            nid = item.get("noteid") or item.get("noteId") or item.get("id")
            if nid:
                out[nid] = item.get("title") or item.get("preview") or ""
    return out


def load_json(path, label):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as exc:
        raise RuntimeError("无法读取 %s（%s）：%s" % (label, path, exc))


def resolve_plugin_dir(explicit=None):
    candidates = []
    if explicit:
        chosen = os.path.abspath(os.path.expanduser(explicit))
        candidates.append(chosen)
        candidates.extend([
            os.path.join(chosen, ".obsidian", "plugins", "mn-deck-jump"),
            os.path.join(chosen, "plugins", "mn-deck-jump"),
        ])
    else:
        obsidian_json = os.path.expanduser(
            "~/Library/Application Support/obsidian/obsidian.json")
        if os.path.exists(obsidian_json):
            cfg = load_json(obsidian_json, "Obsidian 配置")
            vaults = cfg.get("vaults") or {}
            if isinstance(vaults, dict):
                vaults = list(vaults.values())
            for vault in vaults:
                vault_path = vault.get("path") if isinstance(vault, dict) else None
                if vault_path:
                    candidates.append(os.path.join(
                        vault_path, ".obsidian", "plugins", "mn-deck-jump"))

    found = []
    for candidate in candidates:
        if os.path.isfile(os.path.join(candidate, "processing.json")):
            if candidate not in found:
                found.append(candidate)
    if not found:
        raise RuntimeError(
            "找不到 mn-deck-jump/processing.json；用 --plugin-dir 指定插件数据目录")
    if len(found) > 1:
        raise RuntimeError("找到多个 mn-deck-jump 数据目录，请用 --plugin-dir 指定：%s"
                           % ", ".join(found))
    return found[0]


def validate_progress_ledger(path):
    ledger = load_json(path, "progress-ledger.json")
    version = ledger.get("version")
    if not isinstance(version, int) or version < 1:
        raise RuntimeError("progress-ledger.json 版本过低或无效")
    if not isinstance(ledger.get("groups"), dict):
        raise RuntimeError("progress-ledger.json 的 groups 不是对象")
    if not ledger.get("migrationBaselineAt"):
        raise RuntimeError("progress-ledger.json 缺少 migrationBaselineAt")
    return {"path": path, "version": version,
            "migrationBaselineAt": ledger["migrationBaselineAt"],
            "groups": len(ledger["groups"])}


def create_snapshot(topicid, description):
    res = bridge("/study-sets/%s/snapshots" % topicid, "POST",
                 {"description": description}, retries=1)
    snapshot_id = (res.get("snapshotId") or res.get("snapshotID")
                   or res.get("id") or res.get("versionId"))
    listed = bridge("/study-sets/%s/snapshots" % topicid)
    items = listed.get("items") or listed.get("snapshots") or []
    ids = [(x.get("snapshotId") or x.get("snapshotID")
            or x.get("id") or x.get("versionId")) for x in items]
    if not snapshot_id and items:
        newest = max(items, key=lambda x: (x.get("createdAt")
                                           or x.get("timestamp")
                                           or x.get("date") or ""))
        snapshot_id = (newest.get("snapshotId") or newest.get("snapshotID")
                       or newest.get("id") or newest.get("versionId"))
    if not snapshot_id or snapshot_id not in ids:
        raise RuntimeError("学习集 %s 的版本点未出现在回读列表中" % topicid)
    return {"topicid": topicid, "snapshotId": snapshot_id,
            "description": description, "verifiedInList": True}


def plan_completed_cards(plugin_dir, targets, extra_exclude):
    plugin_dir = resolve_plugin_dir(plugin_dir)
    processing_path = os.path.join(plugin_dir, "processing.json")
    processing = load_json(processing_path, "processing.json")
    items = processing.get("items")
    if not isinstance(items, dict):
        raise RuntimeError("processing.json 缺少对象形式的 items")
    done_ids = {str(note_id) for note_id, item in items.items()
                if isinstance(item, dict) and item.get("state") == "done"}
    ledger = validate_progress_ledger(
        os.path.join(plugin_dir, "progress-ledger.json"))

    discovered = {}
    scope_sets = []
    for study_set in list_study_sets():
        title = study_set.get("title") or ""
        if targets and title not in targets:
            continue
        if title in set(extra_exclude or []):
            continue
        scope_sets.append({"title": title, "topicid": study_set["topicid"]})
        for note_id, color in note_colors(study_set["topicid"]).items():
            if note_id in done_ids:
                discovered.setdefault(note_id, []).append({
                    "topicid": study_set["topicid"], "set": title,
                    "colorIndex": color})

    affected_ids = sorted(discovered)
    missing_ids = sorted(done_ids - set(affected_ids))
    titles = note_titles(affected_ids)
    rows = []
    to_change = {}
    for note_id in affected_ids:
        placements = discovered[note_id]
        colors = [p["colorIndex"] for p in placements]
        already_done = all(color in DONE_TERMINAL_COLORS for color in colors)
        if not already_done:
            to_change[note_id] = sorted({p["topicid"] for p in placements})
        rows.append({"noteId": note_id, "title": titles.get(note_id, ""),
                     "placements": placements,
                     "alreadyDone": already_done})

    palette_rows = []
    blocks = []
    affected_topics = {}
    for note_id, topics in to_change.items():
        for topicid in topics:
            affected_topics[topicid] = next(
                p["set"] for p in discovered[note_id]
                if p["topicid"] == topicid)
    for topicid, title in sorted(affected_topics.items(),
                                 key=lambda item: item[1]):
        pal, checks = palette_checks(topicid, DONE_TARGET_COLORS)
        row = {"topicid": topicid, "set": title,
               "paletteSource": pal.get("source"), "checks": checks}
        palette_rows.append(row)
        if not all(check["ok"] for check in checks):
            blocks.append("%s 的 colorIndex %d 不是灰色族，拒绝转深灰"
                          % (title, DONE_TARGET_COLOR))

    return {
        "pluginDir": plugin_dir,
        "processingPath": processing_path,
        "progressLedger": ledger,
        "scopeSetCount": len(scope_sets),
        "doneCount": len(done_ids),
        "foundCount": len(affected_ids),
        "alreadyDoneCount": sum(1 for row in rows if row["alreadyDone"]),
        "toChange": sorted(to_change),
        "missingIds": missing_ids,
        "rows": rows,
        "affectedSets": sorted(affected_topics.values()),
        "paletteChecks": palette_rows,
        "snapshots": [],
        "readbackMissing": [],
        "blocks": blocks,
    }


def recolor_completed_cards(plan, state_path):
    orange = plan["orange"]
    ids = orange["toChange"]
    if not ids:
        return
    descriptions = "V6 完成卡转深灰前"
    affected_topics = sorted({
        placement["topicid"]
        for row in orange["rows"] if row["noteId"] in set(ids)
        for placement in row["placements"]})
    for topicid in affected_topics:
        title = next((row["set"] for row in orange["paletteChecks"]
                      if row["topicid"] == topicid), topicid)
        orange["snapshots"].append(create_snapshot(topicid, descriptions))
        log("    版本点 %s：%s" % (title,
                                  orange["snapshots"][-1]["snapshotId"]))

    changed = 0
    for i in range(0, len(ids), METADATA_BATCH):
        chunk = ids[i:i + METADATA_BATCH]
        res = bridge("/notes/metadata", "POST", {
            "noteIds": chunk,
            "patch": {"colorIndex": DONE_TARGET_COLOR},
            "confirm": True,
        }, retries=2)
        if res.get("persisted") is not True:
            raise RuntimeError("转深灰批次未返回 persisted:true：%s"
                               % json.dumps(res, ensure_ascii=False)[:300])
        changed += len(chunk)
        log("    转深灰批次 %d-%d 完成" % (i + 1, i + len(chunk)))

    _COLOR_OVERRIDES.clear()
    readback = {}
    for topicid in sorted({placement["topicid"] for row in orange["rows"]
                           for placement in row["placements"]}):
        colors = note_colors(topicid)
        for note_id, color in colors.items():
            if note_id in ids:
                readback.setdefault(note_id, []).append(color)
    missing = [note_id for note_id in ids
               if not readback.get(note_id)
               or any(color != DONE_TARGET_COLOR for color in readback[note_id])]
    orange["changedCount"] = changed
    orange["readbackMissing"] = missing
    if missing:
        plan["blocks"].append("转深灰回读仍有 %d 张不是深灰" % len(missing))
        plan["partial"] = True
        write_state(state_path, plan)
        return
    log("    转深灰完成并回读：%d 张均为 colorIndex=%d" % (changed, DONE_TARGET_COLOR))


def discovered_placements(orange, note_id):
    return next(row["placements"] for row in orange["rows"]
                if row["noteId"] == note_id)


def collect(topicid, colors):
    """该学习集里 colorIndex 落在 colors 里的卡（tree 顺序）。"""
    colors_map = note_colors(topicid)
    wanted = set(colors)
    return [nid for nid, c in colors_map.items() if c in wanted], colors_map


def list_decks():
    items, cursor = [], None
    while True:
        path = "/decks"
        if cursor:
            path += "?cursor=" + urllib.parse.quote(str(cursor))
        res = bridge(path)
        items.extend(res.get("items", []))
        cursor = res.get("nextCursor")
        if not cursor:
            return items


def deck_groups(decks):
    groups = {}
    for deck in decks:
        groups.setdefault(deck.get("title") or "", []).append(deck)
    return groups


def same_named_deck(title, groups):
    matches = groups.get(title, [])
    near = [name for name in groups
            if name != title and name.strip().casefold() == title.strip().casefold()]
    if len(matches) == 1:
        status = "ok"
        deck = matches[0]
    elif not matches:
        status = "missing"
        deck = None
    else:
        status = "duplicate"
        deck = None
    return deck, {"status": status, "nearMatches": near,
                  "decks": [{"deckId": d.get("deckId"),
                             "cardCount": d.get("cardCount")}
                            for d in matches]}


def ensure_deck(title, dry_run):
    matches = [d for d in list_decks() if d.get("title") == title]
    if len(matches) > 1:
        raise RuntimeError("卡组「%s」有 %d 个同名副本，先处理重复卡组"
                           % (title, len(matches)))
    if matches:
        return matches[0]["deckId"], False
    if dry_run:
        return None, "would_create"
    res = bridge("/decks", "POST", {"title": title, "confirm": True})
    if not res.get("isDeck"):
        raise RuntimeError("建卡组失败：%s" % res)
    return res["deckId"], True


def deck_cards(deck_id):
    res = bridge("/decks/%s/cards" % deck_id)
    return res.get("items", []), res.get("cardCount")


def add_cards(deck_id, note_ids):
    added = updated = 0
    for i in range(0, len(note_ids), BATCH):
        chunk = note_ids[i:i + BATCH]
        res = bridge("/decks/%s/cards" % deck_id, "POST",
                     {"cards": [{"sourceNoteId": n} for n in chunk], "confirm": True})
        for item in res.get("added", []):
            if item.get("updatedExisting"):
                updated += 1
            else:
                added += 1
        log("    batch %3d-%3d ok (累计新增 %d)" % (i + 1, i + len(chunk), added))
    return added, updated


def shared_deck_cards(deck_title):
    groups = deck_groups(list_decks())
    decks = groups.get(deck_title, [])
    if len(decks) != 1:
        return None, []
    cards, _ = deck_cards(decks[0]["deckId"])
    return decks[0]["deckId"], cards


def done_cards_in_shared(deck_title, done_ids):
    _, cards = shared_deck_cards(deck_title)
    wanted = set(done_ids)
    return [card for card in cards if card.get("sourceNoteId") in wanted]


def _color_cards_in_shared(deck_title, targets, exclude, color_index,
                           family_label, allow_force, force_colors):
    """共享卡组里来源卡当前为指定颜色的复习卡，以及无法确认颜色语义的阻断项。"""
    _, cards = shared_deck_cards(deck_title)
    source_ids = {card.get("sourceNoteId") for card in cards
                  if card.get("sourceNoteId")}
    if not source_ids:
        return [], []

    matched_ids = set()
    blocks = []
    for entry in discover(exclude, [color_index]):
        if targets and entry["title"] not in targets:
            continue
        picked, _ = collect(entry["topicid"], [color_index])
        overlap = source_ids & set(picked)
        if not overlap:
            continue
        if entry["ok"] or (allow_force and force_colors):
            matched_ids.update(overlap)
        else:
            blocks.append("%s 的 colorIndex %d 不是%s族，无法安全移除共享卡组中的 %d 张源卡"
                          % (entry["title"], color_index, family_label, len(overlap)))
    return [card for card in cards
            if card.get("sourceNoteId") in matched_ids], blocks


def orange_cards_in_shared(deck_title, targets, exclude, force_colors):
    """共享卡组里来源卡当前为橙色的复习卡，以及无法确认橙色语义的阻断项。"""
    return _color_cards_in_shared(
        deck_title, targets, exclude, ORANGE_COLOR, "橙色", True, force_colors)


def dark_gray_cards_in_shared(deck_title, targets, exclude, force_colors=False):
    """共享卡组里来源卡当前为深灰的复习卡，以及无法确认灰色语义的阻断项。"""
    return _color_cards_in_shared(
        deck_title, targets, exclude, DARK_GRAY_COLOR, "灰色", False, force_colors)


def union_cards(*groups):
    by_id = {}
    for cards in groups:
        for card in cards:
            card_id = card.get("cardNoteId")
            if card_id:
                by_id[card_id] = card
    return list(by_id.values())


def _extract_note_ids(items):
    ids = set()
    for item in items or []:
        if isinstance(item, dict):
            nid = item.get("noteid") or item.get("noteId") or item.get("id")
            if nid:
                ids.add(nid)
        elif item:
            ids.add(str(item))
    return ids


def _remove_cards_from_deck(deck_id, cards, description):
    card_ids = [card["cardNoteId"] for card in cards if card.get("cardNoteId")]
    if not card_ids:
        return {"requested": 0, "deleted": 0, "hidden": 0}, set(), set()
    snap = create_snapshot(deck_id, description)
    log("    卡组版本点：%s" % snap["snapshotId"])
    for i in range(0, len(card_ids), BATCH):
        chunk = card_ids[i:i + BATCH]
        try:
            bridge("/notes/delete", "POST", {"noteIds": chunk})
            raise RuntimeError("notes/delete 未带 confirm 却返回成功，停止")
        except BridgeError as exc:
            if exc.status != 422 or exc.code != "CONFIRM_REQUIRED":
                raise
            if exc.details.get("cascadesIntoStudySets"):
                raise RuntimeError("移除共享复习卡会影响其他学习集，停止")
            if exc.details.get("wouldDelete") not in (None, len(chunk)):
                raise RuntimeError("notes/delete dry-run 数量不一致：%s"
                                   % exc.details.get("wouldDelete"))
    deleted_ids = set()
    hidden_ids = set()
    deleted = hidden = 0
    for i in range(0, len(card_ids), BATCH):
        chunk = card_ids[i:i + BATCH]
        res = bridge("/notes/delete", "POST",
                     {"noteIds": chunk, "confirm": True})
        del_items = res.get("deleted", [])
        hid_items = res.get("hidden", [])
        deleted += len(del_items)
        hidden += len(hid_items)
        deleted_ids.update(_extract_note_ids(del_items))
        hidden_ids.update(_extract_note_ids(hid_items))
    return {"requested": len(card_ids), "deleted": deleted,
            "hidden": hidden, "snapshot": snap}, deleted_ids, hidden_ids


def remove_cards_from_deck(deck_id, cards, description):
    result, _, _ = _remove_cards_from_deck(deck_id, cards, description)
    return result


def remove_cards_from_shared(deck_id, cards):
    return remove_cards_from_deck(
        deck_id, cards, "V9 移除橙色/深灰/已完成共享复习卡前")


def _category_removal_summary(cards, deleted_ids, hidden_ids, snapshot):
    ids = {card.get("cardNoteId") for card in cards if card.get("cardNoteId")}
    return {
        "requested": len(ids),
        "deleted": len(ids & deleted_ids),
        "hidden": len(ids & hidden_ids),
        "snapshot": snapshot,
    }


def cleanup_shared_cards(deck_title, deck_id, targets, exclude, done_ids,
                         force_colors, remove_orange, remove_dark_gray,
                         confirm_remove_done, report):
    orange_cards, orange_blocks = orange_cards_in_shared(
        deck_title, targets, exclude, force_colors) if remove_orange else ([], [])
    dark_gray_cards, dark_gray_blocks = dark_gray_cards_in_shared(
        deck_title, targets, exclude, force_colors) if remove_dark_gray else ([], [])
    blocks = orange_blocks + dark_gray_blocks
    if blocks:
        raise RuntimeError("；".join(blocks))
    done_cards = done_cards_in_shared(
        deck_title, done_ids) if confirm_remove_done else []
    cleanup = union_cards(orange_cards, dark_gray_cards, done_cards)
    if not cleanup:
        return None

    result, deleted_ids, hidden_ids = _remove_cards_from_deck(
        deck_id, cleanup, "V9 移除橙色/深灰/已完成共享复习卡前")
    report["sharedRemoval"] = result
    if remove_orange and orange_cards:
        report["orangeRemoval"] = _category_removal_summary(
            orange_cards, deleted_ids, hidden_ids, result["snapshot"])
    if remove_dark_gray and dark_gray_cards:
        report["darkGrayRemoval"] = _category_removal_summary(
            dark_gray_cards, deleted_ids, hidden_ids, result["snapshot"])
    if confirm_remove_done and done_cards:
        report["doneRemoval"] = _category_removal_summary(
            done_cards, deleted_ids, hidden_ids, result["snapshot"])
    return result


# ------------------------------------------------------------------ optional anki
def anki_call(action, **params):
    body = json.dumps({"action": action, "version": 6, "params": params}).encode()
    req = urllib.request.Request(ANKI, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        payload = json.loads(resp.read().decode())
    if payload.get("error"):
        raise RuntimeError("%s: %s" % (action, payload["error"]))
    return payload["result"]


def export_deck(deck_id, name, outdir):
    import strip_outline
    os.makedirs(outdir, exist_ok=True)
    base, token = config()
    final, job_id = None, None
    for attempt in (1, 2, 3):
        job = bridge("/anki/jobs", "POST",
                     {"requestId": str(uuid.uuid4()), "operation": "export",
                      "deckId": deck_id, "hierarchyDepth": "none"})
        job_id = job["jobId"]
        log("    export job %s (attempt %d)" % (job_id, attempt))
        state, waited, last = job.get("state"), 0, 0
        while state not in ("completed", "failed", "cancelled") and waited < 2400:
            time.sleep(5)
            waited += 5
            try:
                final = bridge("/anki/jobs/%s" % job_id)
            except RuntimeError as exc:
                if "ANKI_JOB_NOT_FOUND" in str(exc):
                    log("    ! 任务丢失（App 会话重启），重投")
                    final = None
                    break
                raise
            state = final.get("state")
            if waited - last >= PROGRESS_SECONDS:
                last = waited
                log("    exporting %s... %ds state=%s" % (name, waited, state))
        if final is not None:
            break
    if final is None or final.get("state") != "completed":
        raise RuntimeError("导出未完成：%s" % (final or "job lost"))
    query = urllib.parse.urlencode({"name": "cards.apkg"})
    req = urllib.request.Request(base + "/anki/jobs/%s/files?%s" % (job_id, query))
    req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=600) as resp:
        blob = resp.read()
    apkg = os.path.join(outdir, "cards.apkg")
    with open(apkg, "wb") as fh:
        fh.write(blob)
    bridge("/anki/jobs/%s/discard" % job_id, "POST", {})
    report = strip_outline.strip_apkg(apkg, backup=True)
    log("    剥大纲：%s" % json.dumps(report, ensure_ascii=False))
    return apkg


def import_into_anki(apkg, deck_name):
    anki_call("importPackage", path=os.path.abspath(apkg))
    time.sleep(2)
    ids = anki_call("findNotes", query='deck:"%s"' % deck_name)
    repaired = 0
    if ids:
        import re
        nav = re.compile(r'<nav class="mn-outline".*?</nav>', re.S)
        for note in anki_call("notesInfo", notes=ids):
            back = (note.get("fields") or {}).get("Back", {}).get("value", "")
            if "mn-outline" in back:
                anki_call("updateNoteFields",
                          note={"id": note["noteId"], "fields": {"Back": nav.sub("", back)}})
                repaired += 1
    state = {"deckNotes": len(ids), "outlineRepaired": repaired}
    log("    Anki: %s" % json.dumps(state, ensure_ascii=False))
    return state


# ------------------------------------------------------------------ driver
def _log_palette(entry):
    log("=== %s (色板 %s)" % (entry["title"], entry["paletteSource"]))
    for c in entry["checks"]:
        log("    索引 %-2d %-4s = %-8s (%s)%s"
            % (c["index"], c["label"], c["hex"] or "缺失", c["family"],
               "" if c["ok"] else "  ← 与预期不符"))


def _bad_palette(entry):
    return ", ".join("索引 %d=%s" % (c["index"], c["hex"] or "缺失")
                     for c in entry["checks"] if not c["ok"])


def _green_plan(targets, exclude, force_colors, report):
    entries = discover(GREEN_EXCLUDE + list(exclude), GREEN_COLORS)
    groups = deck_groups(list_decks())
    rows = []
    for entry in entries:
        name = entry["title"]
        if targets and name not in targets:
            continue
        _log_palette(entry)
        item = {"name": name, "topicid": entry["topicid"],
                "paletteSource": entry["paletteSource"],
                "paletteChecks": entry["checks"]}
        report["greenDecks"].append(item)
        if not entry["ok"] and not force_colors:
            reason = ("色板与预期不符（%s）；核对 --dry-run 输出确认无误后加 --force-colors"
                      % _bad_palette(entry))
            item["skipped"] = reason
            report["skippedSets"].append({"name": name, "reason": reason})
            log("    skipped: %s" % reason)
            continue

        picked, colors_map = collect(entry["topicid"], GREEN_COLORS)
        by_index = {}
        for nid in picked:
            key = str(colors_map[nid])
            by_index[key] = by_index.get(key, 0) + 1
        item.update({"targetCards": len(picked), "pickedByIndex": by_index})
        log("    浅绿命中 %d 张 %s → 同名卡组「%s」"
            % (len(picked), json.dumps(by_index, ensure_ascii=False), name))

        deck, binding = same_named_deck(name, groups)
        item["binding"] = binding
        if binding["status"] != "ok":
            reason = "%s 的同名卡组%s%s" % (
                name,
                "缺失" if binding["status"] == "missing" else "重复",
                "（疑似：%s）" % "、".join(binding["nearMatches"])
                if binding["nearMatches"] else "")
            item["blocked"] = reason
            if picked:
                report["blocks"].append(reason)
            else:
                report["warnings"].append(reason + "；本集没有浅绿卡，仅警告")
            log("    blocked: %s" % reason)
            continue

        cards, count = deck_cards(deck["deckId"])
        picked_set = set(picked)
        have = {c.get("sourceNoteId") for c in cards}
        missing = [n for n in picked if n not in have]
        extra_cards = [c for c in cards if c.get("sourceNoteId") not in picked_set]
        extra_details = [
            {"cardNoteId": c.get("cardNoteId"),
             "sourceNoteId": c.get("sourceNoteId"),
             "title": c.get("title"),
             "colorIndex": colors_map.get(c.get("sourceNoteId")),
             "sourceAlive": c.get("sourceAlive")}
            for c in extra_cards]
        dead = sum(1 for c in cards if not c.get("sourceAlive"))
        item.update({"deckId": deck["deckId"], "deckCardsBefore": count,
                     "targetInDeck": len(set(picked) & have),
                     "toAdd": missing,
                     "toRemove": [c["cardNoteId"] for c in extra_cards
                                  if c.get("cardNoteId")],
                     "nonGreenCards": extra_details,
                     "deckDeadSource": dead})
        log("    同名卡组已有 %d 张 | 目标已在 %d 张 | 待补 %d | 非浅绿 %d | 失效源卡 %d"
            % (count, item["targetInDeck"], len(missing),
               len(extra_cards), dead))
        rows.append(item)
    return rows


def _shared_plan(targets, exclude, colors, force_colors, report):
    pool = []
    for entry in discover(exclude, colors):
        name = entry["title"]
        if targets and name not in targets:
            continue
        _log_palette(entry)
        item = {"name": name, "topicid": entry["topicid"],
                "paletteSource": entry["paletteSource"],
                "paletteChecks": entry["checks"]}
        report["sets"].append(item)
        if not entry["ok"] and not force_colors:
            bad = _bad_palette(entry)
            item["skipped"] = ("色板与预期不符（%s）；核对 --dry-run 输出确认无误后加 --force-colors"
                               % bad)
            report["skippedSets"].append({"name": name, "reason": item["skipped"]})
            log("    skipped: %s" % item["skipped"])
            continue
        picked, colors_map = collect(entry["topicid"], colors)
        by_index = {}
        for nid in picked:
            key = str(colors_map[nid])
            by_index[key] = by_index.get(key, 0) + 1
        item.update({"targetCards": len(picked), "pickedByIndex": by_index})
        log("    命中 %d 张 %s" % (len(picked), json.dumps(by_index, ensure_ascii=False)))
        pool.extend(picked)
    return list(dict.fromkeys(pool))


def run(targets, exclude, colors, deck_title, dry_run, force_colors,
        with_anki, outdir, state_path, green_same_name=True, plugin_dir=None,
        confirm_remove_done=False, remove_orange=True, remove_dark_gray=True):
    _COLOR_OVERRIDES.clear()
    colors = [c for c in colors
              if c not in GREEN_COLORS + list(DONE_TERMINAL_COLORS)]
    report = {"version": 9, "deck": deck_title, "colors": colors,
              "greenColors": GREEN_COLORS, "greenSameName": bool(green_same_name),
              "forceColors": bool(force_colors), "sets": [], "greenDecks": [],
              "doneTargetColor": DONE_TARGET_COLOR,
              "doneTerminalColors": list(DONE_TERMINAL_COLORS),
              "orangeColors": ORANGE_COLORS,
              "darkGrayColors": DARK_GRAY_COLORS, "orange": None,
              "removeOrange": bool(remove_orange),
              "removeDarkGray": bool(remove_dark_gray),
              "confirmRemoveDone": bool(confirm_remove_done),
              "skippedSets": [], "blocks": [], "warnings": []}

    try:
        report["orange"] = plan_completed_cards(plugin_dir, targets, exclude)
    except Exception as exc:
        report["blocks"].append(str(exc))
        report["blocked"] = True
        log("完成卡预检失败：%s" % exc)
        write_state(state_path, report)
        return report

    orange = report["orange"]
    log("---- 完成卡：done %d | 当前找到 %d | 已完成(8/14) %d | 待转深灰 %d | 缺失 %d"
        % (orange["doneCount"], orange["foundCount"],
           orange["alreadyDoneCount"], len(orange["toChange"]),
           len(orange["missingIds"])))
    for palette in orange["paletteChecks"]:
        for check in palette["checks"]:
            log("    [%s] 索引 %d %s = %s (%s)%s"
                % (palette["set"], check["index"], check["label"],
                   check["hex"] or "缺失", check["family"],
                   "" if check["ok"] else "  ← 拒绝转深灰"))
    report["blocks"].extend(orange["blocks"])
    if report["blocks"]:
        report["blocked"] = True
        log("    完成卡预检未通过，本次零写入")
        write_state(state_path, report)
        return report

    # Preview the post-recolour destination plan before writing. A missing or
    # ambiguous same-named deck must block the whole run before any recolor write.
    _COLOR_OVERRIDES.update({nid: DONE_TARGET_COLOR for nid in orange["toChange"]})
    preflight = {"sets": [], "greenDecks": [], "skippedSets": [],
                 "blocks": [], "warnings": []}
    green_rows = _green_plan(targets, exclude, force_colors, preflight) \
        if green_same_name else []
    pool = _shared_plan(targets, DEFAULT_EXCLUDE + list(exclude), colors,
                        force_colors, preflight)
    report["blocks"].extend(preflight["blocks"])
    report["warnings"].extend(preflight["warnings"])
    if report["blocks"]:
        _COLOR_OVERRIDES.clear()
        report["blocked"] = True
        log("    归集前置检查未通过，完成卡也未写入")
        write_state(state_path, report)
        return report

    done_ids = [row["noteId"] for row in orange["rows"]]
    orange_shared, orange_blocks = orange_cards_in_shared(
        deck_title, targets, DEFAULT_EXCLUDE + list(exclude), force_colors)
    dark_gray_shared, dark_gray_blocks = dark_gray_cards_in_shared(
        deck_title, targets, DEFAULT_EXCLUDE + list(exclude), force_colors)
    _COLOR_OVERRIDES.clear()
    if remove_orange:
        report["blocks"].extend(orange_blocks)
    if remove_dark_gray:
        report["blocks"].extend(dark_gray_blocks)
    report["orangeRemovalPlan"] = {
        "requested": len(orange_shared) if remove_orange else 0,
        "sourceNoteIds": sorted({card.get("sourceNoteId") for card
                                 in orange_shared
                                 if card.get("sourceNoteId")})
        if remove_orange else [],
    }
    report["darkGrayRemovalPlan"] = {
        "requested": len(dark_gray_shared) if remove_dark_gray else 0,
        "sourceNoteIds": sorted({card.get("sourceNoteId") for card
                                 in dark_gray_shared
                                 if card.get("sourceNoteId")})
        if remove_dark_gray else [],
    }
    if report["blocks"]:
        report["blocked"] = True
        log("    完成态卡（橙色/深灰）清理前置检查未通过，本次零写入")
        write_state(state_path, report)
        return report

    report["orange"]["doneInShared"] = done_cards_in_shared(deck_title, done_ids)
    auto_removed_ids = {
        card.get("cardNoteId") for card in union_cards(
            orange_shared if remove_orange else [],
            dark_gray_shared if remove_dark_gray else [])
        if card.get("cardNoteId")}
    uncovered_done = [
        card for card in report["orange"]["doneInShared"]
        if card.get("cardNoteId") not in auto_removed_ids]
    if uncovered_done and not confirm_remove_done:
        report["warnings"].append(
            "共享卡组「%s」仍有 %d 张未自动清理的已完成卡；加 --confirm-remove-done 才会移除"
            % (deck_title, len(uncovered_done)))
    planned_done = report["orange"]["doneInShared"] if confirm_remove_done else []
    planned_cleanup = union_cards(
        orange_shared if remove_orange else [],
        dark_gray_shared if remove_dark_gray else [],
        planned_done)
    report["sharedRemovalPlan"] = {
        "requested": len(planned_cleanup),
        "orangeRequested": len(orange_shared) if remove_orange else 0,
        "darkGrayRequested": len(dark_gray_shared) if remove_dark_gray else 0,
        "doneRequested": len(planned_done),
    }

    if not dry_run:
        try:
            recolor_completed_cards(report, state_path)
        except Exception as exc:
            report["blocks"].append("完成卡转深灰失败：%s" % exc)
            report["partial"] = bool(orange.get("snapshots"))
            write_state(state_path, report)
            return report
        if report["blocks"]:
            report["blocked"] = True
            write_state(state_path, report)
            return report
        # Re-read colours after the metadata patch; all later plans use final colours.
        green_rows = _green_plan(targets, exclude, force_colors, report) \
            if green_same_name else []
        pool = _shared_plan(targets, DEFAULT_EXCLUDE + list(exclude), colors,
                            force_colors, report)
    else:
        report["greenDecks"] = preflight["greenDecks"]
        report["sets"] = preflight["sets"]
        report["skippedSets"].extend(preflight["skippedSets"])
    total = len(pool)
    report["totalTarget"] = total
    log("---- 共享卡组目标卡合计 %d 张 → 卡组「%s」" % (total, deck_title))

    if report["blocks"]:
        report["blocked"] = True
        log("    前置检查未通过，本次零写入")
        write_state(state_path, report)
        return report

    if dry_run:
        deck_id, created = ensure_deck(deck_title, dry_run=True)
        report.update({"deckId": deck_id, "deckCreated": created})
        if deck_id is None:
            report["toAdd"] = len(pool)
        else:
            cards, count = deck_cards(deck_id)
            have = {c["sourceNoteId"] for c in cards}
            missing = [n for n in pool if n not in have]
            report.update({"deckCardsBefore": count, "toAdd": len(missing)})
        log("    预演：只统计不写入")
        write_state(state_path, report)
        return report

    # Same-named green decks first. These decks must pre-exist, because they
    # encode the user's study-set-to-deck binding convention.
    for row in green_rows:
        if not row.get("toAdd") and not row.get("toRemove"):
            continue
        if row.get("toRemove"):
            log("    清理同名卡组「%s」%d 张非浅绿复习卡"
                % (row["name"], len(row["toRemove"])))
            remove_ids = set(row["toRemove"])
            remove_cards = [card for card in deck_cards(row["deckId"])[0]
                            if card.get("cardNoteId") in remove_ids]
            removed = remove_cards_from_deck(
                row["deckId"], remove_cards,
                "V8 清理同名浅绿卡组非浅绿复习卡前")
            row["removed"] = removed
            report.setdefault("greenRemovals", []).append(
                {"name": row["name"], **removed})
        if row.get("toAdd"):
            log("    写入同名卡组「%s」%d 张浅绿卡"
                % (row["name"], len(row["toAdd"])))
            added, updated = add_cards(row["deckId"], row["toAdd"])
        else:
            added, updated = 0, 0
        cards, after = deck_cards(row["deckId"])
        have = {c.get("sourceNoteId") for c in cards}
        target = set(collect(row["topicid"], GREEN_COLORS)[0])
        missing = sorted(target - have)
        non_green_after = sorted(
            c.get("sourceNoteId") for c in cards
            if c.get("sourceNoteId") not in target)
        row.update({"added": added, "updated": updated,
                    "deckCardsAfter": after, "missingAfter": missing,
                    "nonGreenAfter": non_green_after})
        if missing or non_green_after:
            report["blocks"].append(
                "%s 同步后仍有浅绿缺失 %d 张、非浅绿 %d 张"
                % (row["name"], len(missing), len(non_green_after)))
            report["partial"] = True
            write_state(state_path, report)
            return report

    if not total:
        log("    共享卡组没有命中任何普通归集卡：不新建卡组")
        deck_id = None
        if report["sharedRemovalPlan"]["requested"]:
            deck_id, _ = ensure_deck(deck_title, dry_run=False)
        report.update({"deckId": deck_id, "toAdd": 0})
        if deck_id:
            try:
                cleanup_shared_cards(
                    deck_title, deck_id, targets,
                    DEFAULT_EXCLUDE + list(exclude), done_ids,
                    force_colors, remove_orange, remove_dark_gray,
                    confirm_remove_done, report)
            except Exception as exc:
                report["blocks"].append("移除共享卡组旧卡失败：%s" % exc)
                report["partial"] = True
        write_state(state_path, report)
        return report

    deck_id, created = ensure_deck(deck_title, dry_run=False)
    cards, count = deck_cards(deck_id)
    have = {c["sourceNoteId"] for c in cards}
    missing = [n for n in pool if n not in have]
    report.update({"deckId": deck_id, "deckCreated": created,
                   "deckCardsBefore": count, "toAdd": len(missing)})
    log("    共享卡组%s | 已有 %d 张 | 待补 %d"
        % ("已新建" if created else "复用", count, len(missing)))
    if missing:
        added, updated = add_cards(deck_id, missing)
        report.update({"added": added, "updated": updated})
    try:
        cleanup_shared_cards(
            deck_title, deck_id, targets,
            DEFAULT_EXCLUDE + list(exclude), done_ids,
            force_colors, remove_orange, remove_dark_gray,
            confirm_remove_done, report)
    except Exception as exc:
        report["blocks"].append("移除共享卡组旧卡失败：%s" % exc)
        report["partial"] = True
        write_state(state_path, report)
        return report
    _, after = deck_cards(deck_id)
    report["deckCardsAfter"] = after
    log("    共享卡组归集完成：现有 %d 张" % after)
    if with_anki:
        apkg = export_deck(deck_id, deck_title, os.path.join(outdir, deck_title))
        report["apkg"] = apkg
        report["anki"] = import_into_anki(apkg, deck_title)
    write_state(state_path, report)
    return report


def write_state(path, report):
    try:
        with open(path, "w") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1)
    except OSError as exc:
        log("    ! 报告没写成（%s）：不影响已完成的写入" % exc)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", action="append", default=[], help="只处理这些学习集（可重复）")
    ap.add_argument("--exclude", action="append", default=[], help="追加排除的学习集")
    ap.add_argument("--colors", default=",".join(str(c) for c in DEFAULT_COLORS),
                    help="共享卡组的 colorIndex 列表，默认 %s；浅绿 1 与完成终态 8/14 单独处理"
                    % ",".join(str(c) for c in DEFAULT_COLORS))
    ap.add_argument("--deck", default=DEFAULT_DECK, help="目标复习卡组名，默认 %s" % DEFAULT_DECK)
    ap.add_argument("--plugin-dir",
                    help="mn-deck-jump 数据目录；默认从 Obsidian 配置定位")
    ap.add_argument("--no-green-same-name", action="store_true",
                    help="本次不处理 colorIndex 1（浅绿）的同名卡组分流")
    ap.add_argument("--keep-orange", action="store_true",
                    help="本次不从共享卡组移除橙色 colorIndex 8 复习卡（默认会移除）")
    ap.add_argument("--keep-dark-gray", action="store_true",
                    help="本次不从共享卡组移除深灰 colorIndex 14 复习卡（默认会移除）")
    ap.add_argument("--confirm-remove-done", action="store_true",
                    help="除默认移除橙色 8 与深灰 14 外，也移除共享卡组里其余 state=done 的已完成卡")
    ap.add_argument("--force-colors", action="store_true",
                    help="不核对色板，按索引直收（先看 --dry-run 打印的实际 hex）")
    ap.add_argument("--dry-run", action="store_true", help="只统计，不写任何数据")
    ap.add_argument("--with-anki", action="store_true", help="额外导出/剥大纲/导入 Anki")
    ap.add_argument("--outdir", default=os.path.join(os.getcwd(), "outputs", "anki"))
    ap.add_argument("--state", default=os.path.join(os.getcwd(), "mn-review-collect-state.json"))
    ap.add_argument("--verbose", action="store_true",
                    help="输出全部已完成卡明细（默认省略 alreadyDone 行以精简输出）")
    args = ap.parse_args()
    result = run(set(args.only), args.exclude, parse_colors(args.colors),
                 args.deck, args.dry_run, args.force_colors, args.with_anki,
                 args.outdir, args.state,
                 green_same_name=not args.no_green_same_name,
                 plugin_dir=args.plugin_dir,
                 confirm_remove_done=args.confirm_remove_done,
                 remove_orange=not args.keep_orange,
                 remove_dark_gray=not args.keep_dark_gray)
    if not args.verbose and isinstance(result.get("orange"), dict) and "rows" in result["orange"]:
        result = dict(result)
        orange_copy = dict(result["orange"])
        all_rows = orange_copy["rows"]
        kept_rows = [r for r in all_rows if not r.get("alreadyDone")]
        omitted = len(all_rows) - len(kept_rows)
        orange_copy["rows"] = kept_rows
        if omitted:
            orange_copy["alreadyDoneRowsOmitted"] = omitted
        result["orange"] = orange_copy
    print(json.dumps(result, ensure_ascii=False, indent=1))
