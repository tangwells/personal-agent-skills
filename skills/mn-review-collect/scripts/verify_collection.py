#!/usr/bin/env python3
"""Verify light-green home decks and the shared 0/4/13/15 review deck."""
import argparse
import json

from mn_review_collect import (DARK_GRAY_COLOR, DEFAULT_COLORS, DEFAULT_DECK,
                               DEFAULT_EXCLUDE, DONE_TARGET_COLOR,
                               DONE_TERMINAL_COLORS, GREEN_COLORS,
                               GREEN_EXCLUDE, ORANGE_COLOR,
                               collect, deck_cards, deck_groups, discover,
                               list_decks, log, parse_colors,
                               plan_completed_cards, same_named_deck)
import mn_review_collect as collector


def main(targets, colors, deck_title, force_colors, green_same_name=True,
         extra_exclude=None, plugin_dir=None, verbose=False):
    extra_exclude = list(extra_exclude or [])
    collector._COLOR_OVERRIDES.clear()

    orange_ok = True
    try:
        orange = plan_completed_cards(plugin_dir, targets, extra_exclude)
        non_done = [row["noteId"] for row in orange["rows"]
                    if not row["alreadyDone"]]
        orange["nonDoneIds"] = non_done
        log("完成卡：done %d | 找到 %d | 未达终态(非8/14) %d | 作用域外/缺失 %d"
            % (orange["doneCount"], orange["foundCount"],
               len(non_done), len(orange["missingIds"])))
        orange_ok = not orange["blocks"] and not non_done
    except Exception as exc:
        orange = {"error": str(exc)}
        orange_ok = False
        log("完成卡校验失败：%s" % exc)

    groups = deck_groups(list_decks())
    green_rows, green_ok = [], True
    if green_same_name:
        for entry in discover(GREEN_EXCLUDE + extra_exclude, GREEN_COLORS):
            name = entry["title"]
            if targets and name not in targets:
                continue
            if not entry["ok"] and not force_colors:
                bad = ", ".join("索引 %d=%s" % (c["index"], c["hex"] or "缺失")
                                for c in entry["checks"] if not c["ok"])
                green_rows.append({"name": name, "skipped": "色板与预期不符（%s）" % bad})
                green_ok = False
                log("%-8s 浅绿跳过：色板与预期不符（%s）" % (name, bad))
                continue
            picked, colors_map = collect(entry["topicid"], GREEN_COLORS)
            wanted = set(picked)
            deck, binding = same_named_deck(name, groups)
            if deck:
                cards, _ = deck_cards(deck["deckId"])
                have = {c.get("sourceNoteId") for c in cards}
                dead = sum(1 for c in cards if not c.get("sourceAlive"))
                non_green_cards = [
                    {"cardNoteId": c.get("cardNoteId"),
                     "sourceNoteId": c.get("sourceNoteId"),
                     "title": c.get("title"),
                     "colorIndex": colors_map.get(c.get("sourceNoteId")),
                     "sourceAlive": c.get("sourceAlive")}
                    for c in cards if c.get("sourceNoteId") not in wanted]
            else:
                have, dead, non_green_cards = set(), 0, []
            missing = len(wanted - have)
            row = {"name": name, "target": len(wanted),
                   "inDeck": len(wanted & have), "missing": missing,
                   "binding": binding["status"], "deadSource": dead,
                   "nonGreen": len(non_green_cards),
                   "nonGreenCards": non_green_cards,
                   "nearMatches": binding["nearMatches"]}
            green_rows.append(row)
            log("%-8s 浅绿 目标 %-5d 同名卡组内 %-5d | 缺 %d 非浅绿 %d | 绑定 %s"
                % (name, row["target"], row["inDeck"], missing,
                   row["nonGreen"], binding["status"]))
            green_ok = green_ok and missing == 0 and row["nonGreen"] == 0 and (
                binding["status"] == "ok" or not wanted)

    deck = next((d for d in groups.get(deck_title, [])), None)
    duplicate_shared = len(groups.get(deck_title, [])) > 1
    deck_id = deck["deckId"] if deck else None
    cards, count = deck_cards(deck_id) if deck_id else ([], 0)
    by_note = {c["sourceNoteId"]: c for c in cards}
    have = set(by_note)
    dead = {n for n, c in by_note.items() if not c.get("sourceAlive")}

    rows, wanted_all, spurious_all, ok = [], set(), {}, not duplicate_shared
    for entry in discover(DEFAULT_EXCLUDE + extra_exclude, colors):
        name = entry["title"]
        if targets and name not in targets:
            continue
        if not entry["ok"] and not force_colors:
            bad = ", ".join("索引 %d=%s" % (c["index"], c["hex"] or "缺失")
                            for c in entry["checks"] if not c["ok"])
            rows.append({"name": name, "skipped": "色板与预期不符（%s）" % bad})
            log("%-8s 跳过：色板与预期不符（%s）" % (name, bad))
            continue
        picked, colors_map = collect(entry["topicid"], colors)
        want = set(picked)
        others = {n for n, c in colors_map.items() if c is not None and c not in set(colors)}
        missing = len(want - have)
        extra = len(others & have)
        dead_here = len(want & dead)
        row = {"name": name, "topicid": entry["topicid"], "target": len(want),
               "inDeck": len(want & have), "missing": missing,
               "extraFromSet": extra, "deadSource": dead_here}
        rows.append(row)
        log("%-8s 目标 %-5d 卡组内 %-5d | 缺 %d 多 %d | 失效源卡 %d"
            % (name, row["target"], row["inDeck"], missing, extra, dead_here))
        ok = ok and missing == 0 and extra == 0
        wanted_all |= want
        for nid in others & have:
            spurious_all[nid] = {"noteId": nid, "title": by_note[nid].get("title"),
                                 "fromSet": name}

    unknown = have - wanted_all - set(spurious_all)
    foreign = {nid: {"noteId": nid, "title": by_note[nid].get("title"),
                     "deadSource": nid in dead}
               for nid in sorted(unknown - dead)}
    if spurious_all or foreign:
        ok = False
    orange_out = orange
    if not verbose and isinstance(orange, dict) and "rows" in orange:
        orange_out = dict(orange)
        all_rows = orange_out["rows"]
        kept_rows = [r for r in all_rows if not r.get("alreadyDone")]
        omitted = len(all_rows) - len(kept_rows)
        orange_out["rows"] = kept_rows
        if omitted:
            orange_out["alreadyDoneRowsOmitted"] = omitted
    summary = {"deck": deck_title, "colors": colors,
               "doneTargetColor": DONE_TARGET_COLOR,
               "doneTerminalColors": list(DONE_TERMINAL_COLORS),
               "orangeColor": ORANGE_COLOR, "darkGrayColor": DARK_GRAY_COLOR,
               "greenColors": GREEN_COLORS,
               "orange": orange_out,
               "greenSameName": bool(green_same_name),
               "deckId": deck_id, "deckCards": count,
               "targetUnion": len(wanted_all), "missing": len(wanted_all - have),
               "deadSourceInDeck": len(dead), "deadSourceIds": sorted(dead),
               "extraFromSets": list(spurious_all.values()), "foreign": list(foreign.values())}
    print(json.dumps({"summary": summary, "greenDecks": green_rows, "sets": rows},
                     ensure_ascii=False, indent=1))
    if dead:
        log("卡组里有 %d 张源卡已删/隐藏的复习卡（deadSource），复习时背面空白——按需处理" % len(dead))
    if count and not wanted_all:
        log("卡组里有卡，但没有任何纳入学习集的目标色卡：范围或色板可能不对")
    if duplicate_shared:
        log("共享卡组「%s」有 %d 个同名副本" % (deck_title, len(groups[deck_title])))
    return 0 if orange_ok and green_ok and ok else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--only", action="append", default=[], help="只校验这些学习集（可重复）")
    ap.add_argument("--exclude", action="append", default=[], help="追加排除的学习集")
    ap.add_argument("--colors", default=",".join(str(c) for c in DEFAULT_COLORS))
    ap.add_argument("--deck", default=DEFAULT_DECK)
    ap.add_argument("--plugin-dir",
                    help="mn-deck-jump 数据目录；默认从 Obsidian 配置定位")
    ap.add_argument("--no-green-same-name", action="store_true",
                    help="不校验浅绿同名卡组")
    ap.add_argument("--force-colors", action="store_true", help="不核对色板，按索引直接比")
    ap.add_argument("--verbose", action="store_true",
                    help="输出全部已完成卡明细（默认省略 alreadyDone 行以精简输出）")
    ns = ap.parse_args()
    log("核对目标索引：%s" % ns.colors)
    raise SystemExit(main(set(ns.only), parse_colors(ns.colors), ns.deck,
                          ns.force_colors, not ns.no_green_same_name,
                          ns.exclude, ns.plugin_dir, verbose=ns.verbose))
