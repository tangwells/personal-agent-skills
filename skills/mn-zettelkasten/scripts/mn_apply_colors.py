#!/usr/bin/env python3
"""Apply a card-colour plan to one MarginNote study set, with snapshot and read-back check.

Plan file: JSON list of {"noteid": ..., "from": <current colorIndex|null>, "to": <new>, ...}
or {"studySet": "...", "changes": [...]}. Default mode is dry-run; pass --apply to write.
"""
import argparse
import collections
import json
import os
import sys
import time
import urllib.error
import urllib.request

CFG = os.path.join(os.path.expanduser("~"), ".config", "mn-bridge")
BATCH = 200
LABEL = {0: "浅黄", 1: "浅绿", 2: "浅蓝", 3: "浅粉", 4: "黄", 5: "绿", 6: "亮蓝",
         7: "红", 8: "橙", 9: "深绿", 10: "深蓝", 11: "深红", 12: "白",
         13: "浅灰", 14: "灰", 15: "紫", -1: "无色"}


def cfg(name):
    with open(os.path.join(CFG, name)) as fh:
        return fh.read().strip()


def call(base, token, path, method="GET", body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        if '"MAX_REQUIRED"' in raw:
            raise SystemExit("403 MAX_REQUIRED：该账号没有 MarginNote Max，写入被拒绝，停止。")
        raise SystemExit("HTTP %s %s -> %s" % (exc.code, path, raw[:300]))
    except urllib.error.URLError as exc:
        raise SystemExit("连接失败（%s）。确认设备在线、MarginNote 在前台、本机有网络权限。" % exc)


def find_study_set(base, token, title):
    for s in call(base, token, "/library/study-sets").get("items", []):
        if s["title"] == title:
            return s
    raise SystemExit("找不到学习集 %r。" % title)


def current_colors(base, token, ids):
    out = {}
    for i in range(0, len(ids), BATCH):
        for item in call(base, token, "/notes/batch-get", "POST",
                         {"noteIds": ids[i:i + BATCH]}).get("items", []):
            out[item["noteid"]] = (item.get("metadata") or {}).get("colorIndex")
    return out


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--study-set", default=None, help="默认取 plan 里的 studySet，或：知识树")
    ap.add_argument("--apply", action="store_true", help="真的写；不加则只预演")
    args = ap.parse_args(argv)

    with open(args.plan) as fh:
        plan = json.load(fh)
    if isinstance(plan, dict):
        changes = plan.get("changes", [])
        title = plan.get("studySet")
    else:
        changes, title = plan, None
    title = args.study_set or title or "知识树"
    todo = [c for c in changes if c.get("noteid") and c.get("to") is not None
            and not c.get("review")]
    if not todo:
        raise SystemExit("计划里没有可执行的改动（review 项会被跳过）。")

    base, token = cfg("base").rstrip("/"), cfg("token")
    ss = find_study_set(base, token, title)
    now = current_colors(base, token, [c["noteid"] for c in todo])

    stale, ready = [], []
    for c in todo:
        if c.get("from") is not None and now.get(c["noteid"]) != c.get("from"):
            stale.append(c)
        else:
            ready.append(c)
    by_to = collections.defaultdict(list)
    for c in ready:
        by_to[c["to"]].append(c["noteid"])

    print("%s：计划 %d 条，可执行 %d，与现状不符跳过 %d" % (title, len(todo), len(ready), len(stale)))
    for c in stale:
        print("  ! 跳过 %s：计划 from=c%s，实际 c%s" % (
            c["noteid"][:8], c.get("from"), now.get(c["noteid"])))
    for target, ids in sorted(by_to.items()):
        print("  → c%s（%s）：%d 张" % (target, LABEL.get(target, "?"), len(ids)))
    if not args.apply:
        print("预演结束（未写入）。确认后加 --apply。")
        return 0
    if not ready:
        return 0

    snap = call(base, token, "/study-sets/%s/snapshots" % ss["topicid"], "POST",
                {"description": "批量改色之前"})
    snap_id = snap.get("snapshotId")
    print("版本点：%s（created=%s）" % (snap_id, snap.get("created")))
    listing = call(base, token, "/study-sets/%s/snapshots" % ss["topicid"])
    print("版本点列表条数：%d（用于核对版本点确实存在）" % len(
        listing.get("items") or listing.get("snapshots") or []))

    for target, ids in sorted(by_to.items()):
        for i in range(0, len(ids), BATCH):
            chunk = ids[i:i + BATCH]
            call(base, token, "/notes/metadata", "POST",
                 {"noteIds": chunk, "patch": {"colorIndex": target}, "confirm": True})
            print("  写入 c%s：%d 张" % (target, len(chunk)))
            time.sleep(1)

    after = current_colors(base, token, [c["noteid"] for c in ready])
    bad = [c for c in ready if after.get(c["noteid"]) != c["to"]]
    print("回读核对：%d 条生效，%d 条未生效" % (len(ready) - len(bad), len(bad)))
    for c in bad[:10]:
        print("  ! %s 期望 c%s 实际 c%s" % (c["noteid"][:8], c["to"], after.get(c["noteid"])))
    if snap_id:
        print("回退：POST /snapshots/%s/restore {\"confirm\":true}（需用户明确同意）" % snap_id)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
