#!/usr/bin/env python3
"""Deterministic token-saving preparation helper for mn-zettelkasten.

Provides three read-only subcommands:
1. probe        - Compact MarginNote Bridge status, guide hash & required-route check.
2. list-batches - Group inbox cards by (sourceStudySet, bookmd5) with unreviewed counts.
3. build-pack   - Build a single compact, deduplicated review-pack.md for a chosen batch,
                  including sourceParents, sourceSections coverage, and pre-matched
                  existing knowledge-tree roots/cards/relations.
"""

import argparse
import collections
import json
import os
import re
import sys
import urllib.error
import urllib.request


CFG = os.path.join(os.path.expanduser("~"), ".config", "mn-bridge")
EXPECTED_GUIDE_VERSION = "0.93"
REQUIRED_ROUTES = [
    ("GET", "/library/study-sets"),
    ("GET", "/study-sets/{id}/tree"),
    ("GET", "/study-sets/{id}/documents"),
    ("POST", "/notes/batch-get"),
    ("POST", "/study-sets/{id}/snapshots"),
    ("POST", "/bundles/prepare"),
    ("POST", "/bundles/{id}/submit"),
    ("POST", "/bundles/{id}/discard"),
    ("POST", "/notes/move"),
    ("POST", "/notes/copy"),
    ("POST", "/notes/{id}/title"),
    ("POST", "/notes/{id}/comments"),
    ("POST", "/notes/{id}/comments/{index}"),
    ("POST", "/notes/{id}/comments/{index}/delete"),
    ("POST", "/notes/hashtags"),
    ("POST", "/notes/delete"),
    ("GET", "/documents/{id}/pages"),
]

CN_STOPWORDS = {
    "的", "了", "在", "是", "和", "与", "或", "及", "对", "中", "为", "将", "以",
    "等", "从", "到", "由", "其", "该", "此", "这", "那", "被", "把", "通过",
    "进行", "需要", "可以", "主要", "包括", "方法", "系统", "设计", "过程", "阶段",
    "问题", "分析", "研究", "结果", "影响", "应用", "使用", "实现", "提高", "模型",
    "概念", "条件", "范围", "关系", "特点", "特征", "内容", "指标", "标准", "时间",
    "作业", "操作", "工作", "任务", "参数", "变量", "配置", "方案", "选择", "评估",
    "改进", "确定", "形成", "建立", "构成", "依据", "基于", "之间", "不同", "以及",
    "必须", "应当", "一般", "通常", "具体", "核心", "关键", "基础", "基本", "整体",
}

EN_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "not", "can", "may", "also", "such", "into", "more", "than",
    "their", "which", "when", "where", "used", "using", "between", "based",
    "system", "design", "method", "model", "phase", "step", "process", "task",
    "time", "work", "data", "analysis", "study", "table", "figure", "section",
}


def cfg(name):
    with open(os.path.join(CFG, name), encoding="utf-8") as fh:
        return fh.read().strip()


def bridge_raw(base, token, path, method="GET", body=None, timeout=30, auth=True):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method)
    if auth and token:
        req.add_header("Authorization", "Bearer " + token)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise SystemExit(
            "HTTP %s %s -> %s" % (exc.code, path, exc.read().decode(errors="replace")[:500])
        )
    except urllib.error.URLError as exc:
        raise SystemExit("连接失败（%s）。确认 MarginNote 在线且 Bridge 授权有效。" % exc)


def bridge_json(base, token, path, method="GET", body=None, timeout=30, auth=True):
    raw = bridge_raw(base, token, path, method=method, body=body, timeout=timeout, auth=auth)
    return json.loads(raw or "{}")


def cmd_probe(args):
    base = cfg("base").rstrip("/")
    token = cfg("token")
    unauth = bridge_json(base, None, "/status", auth=False)
    authed = bridge_json(base, token, "/status", auth=True)
    guide_text = bridge_raw(base, token, "/guide", auth=True)
    caps = bridge_json(base, token, "/capabilities", auth=True)

    if args.out:
        os.makedirs(args.out, exist_ok=True)
        with open(os.path.join(args.out, "guide.md"), "w", encoding="utf-8") as fh:
            fh.write(guide_text)
        with open(os.path.join(args.out, "capabilities.json"), "w", encoding="utf-8") as fh:
            json.dump(caps, fh, ensure_ascii=False)

    reg_routes = {
        (r.get("method", "").upper(), r.get("path", ""))
        for r in (caps.get("routes") or [])
    }
    missing = [
        "%s %s" % (m, p) for (m, p) in REQUIRED_ROUTES if (m, p) not in reg_routes
    ]
    guide_ver = str(authed.get("guideVersion") or authed.get("bridgeApiVersion") or "")
    same_instance = bool(
        unauth.get("instanceNonce")
        and unauth.get("instanceNonce") == authed.get("instanceNonce")
    )
    result = {
        "ok": bool(authed.get("authorized")) and same_instance and not missing,
        "base": base,
        "app": authed.get("app"),
        "appVersion": authed.get("appVersion"),
        "bridgeApiVersion": authed.get("bridgeApiVersion"),
        "guideVersion": guide_ver,
        "guideHash": authed.get("guideHash"),
        "guideMatchesExpected": guide_ver == EXPECTED_GUIDE_VERSION,
        "authorized": bool(authed.get("authorized")),
        "sameInstance": same_instance,
        "routeCount": caps.get("routeCount"),
        "missingRequiredRoutes": missing,
        "writeRequiresMax": (caps.get("accessPolicy") or {}).get("writeRequiresMax"),
        "savedGuide": os.path.join(args.out, "guide.md") if args.out else None,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


def _all_inbox_cards(inbox_data):
    """Return ordered list of inbox card dicts with optional cluster metadata."""
    cards_by_id = {
        k.upper(): v for k, v in (inbox_data.get("cards") or {}).items()
    }
    ordered = []
    seen = set()

    for cidx, cluster in enumerate(inbox_data.get("clusters") or [], 1):
        root_id = (cluster.get("rootNoteId") or "").upper()
        member_ids = [m.upper() for m in (cluster.get("noteIds") or [])]
        if root_id and root_id not in member_ids:
            member_ids = [root_id] + member_ids
        for nid in member_ids:
            if nid in seen:
                continue
            card = cards_by_id.get(nid)
            if not card:
                continue
            seen.add(nid)
            entry = dict(card)
            entry["_clusterIndex"] = cidx
            entry["_isClusterRoot"] = nid == root_id
            ordered.append(entry)

    for card in inbox_data.get("flatCards") or []:
        nid = (card.get("noteid") or "").upper()
        if not nid or nid in seen:
            continue
        seen.add(nid)
        entry = dict(card)
        entry["_clusterIndex"] = None
        entry["_isClusterRoot"] = False
        ordered.append(entry)

    return ordered


def _resolve_doc_titles(study_set_ids):
    titles = {}
    if not study_set_ids:
        return titles
    try:
        base = cfg("base").rstrip("/")
        token = cfg("token")
    except OSError:
        return titles
    for sid in sorted(study_set_ids):
        try:
            res = bridge_json(base, token, "/study-sets/%s/documents" % sid, timeout=15)
            for doc in (res.get("items") or res.get("documents") or []):
                md5 = doc.get("bookmd5") or doc.get("md5")
                title = doc.get("title") or doc.get("docTitle") or doc.get("fileName")
                if md5 and title:
                    titles[md5] = title
        except SystemExit:
            continue
    return titles


def summarize_batches(inbox_data, doc_titles=None):
    doc_titles = doc_titles or {}
    cards = _all_inbox_cards(inbox_data)
    groups = collections.defaultdict(
        lambda: {
            "sourceStudySet": "",
            "bookmd5": "",
            "docTitle": "",
            "total": 0,
            "unreviewed": 0,
            "reviewed": 0,
            "clusters": set(),
            "reviewStatuses": collections.Counter(),
            "sampleParents": [],
        }
    )
    for card in cards:
        ss = card.get("sourceStudySet") or "(未知源集)"
        md5 = (card.get("sourceAnchor") or {}).get("bookmd5") or ""
        key = (ss, md5)
        g = groups[key]
        g["sourceStudySet"] = ss
        g["bookmd5"] = md5
        g["docTitle"] = doc_titles.get(md5) or (md5[:8] if md5 else "(无关联文档)")
        g["total"] += 1
        rc = card.get("reviewComments") or []
        if rc:
            g["reviewed"] += 1
            raw = rc[0].get("text", "") if isinstance(rc[0], dict) else str(rc[0])
            first = raw.lstrip().splitlines()[0].strip() if raw.strip() else "已评"
            g["reviewStatuses"][first.replace("【审查建议】", "")] += 1
        else:
            g["unreviewed"] += 1
        if card.get("_clusterIndex"):
            g["clusters"].add(card["_clusterIndex"])
        pt = " ".join((card.get("sourceParentTitle") or "").split())[:42]
        if pt and pt not in g["sampleParents"] and len(g["sampleParents"]) < 2:
            g["sampleParents"].append(pt)

    rows = []
    for g in groups.values():
        rows.append(
            {
                "sourceStudySet": g["sourceStudySet"],
                "bookmd5": g["bookmd5"],
                "bookmd5Short": g["bookmd5"][:8] if g["bookmd5"] else "-",
                "docTitle": g["docTitle"],
                "total": g["total"],
                "unreviewed": g["unreviewed"],
                "reviewed": g["reviewed"],
                "clusterCount": len(g["clusters"]),
                "reviewStatuses": dict(g["reviewStatuses"]),
                "sampleParents": g["sampleParents"],
            }
        )
    rows.sort(key=lambda r: (-r["unreviewed"], -r["total"], r["sourceStudySet"], r["bookmd5"]))
    return rows


def cmd_list_batches(args):
    inbox_path = os.path.join(args.work_dir, "inbox-review.json")
    with open(inbox_path, encoding="utf-8") as fh:
        inbox_data = json.load(fh)

    doc_titles = {}
    if args.resolve_titles:
        ss_ids = {
            c.get("sourceStudySetId")
            for c in _all_inbox_cards(inbox_data)
            if c.get("sourceStudySetId")
        }
        doc_titles = _resolve_doc_titles(ss_ids)

    rows = summarize_batches(inbox_data, doc_titles=doc_titles)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    counts = inbox_data.get("counts") or {}
    total_unrev = sum(r["unreviewed"] for r in rows)
    total_rev = sum(r["reviewed"] for r in rows)
    print(
        "Inbox 批次汇总：共 %d 张（未首审 %d / 已有审查建议 %d / 手工簇 %d）\n"
        % (
            counts.get("inboxCards", total_unrev + total_rev),
            total_unrev,
            total_rev,
            counts.get("manualClusters", 0),
        )
    )
    print("| 源集 | md5(8位) | 未首审 | 已留置 | 手工簇 | 文档标题 / 示例源父卡 |")
    print("| --- | --- | ---: | ---: | ---: | --- |")
    for r in rows:
        label = r["docTitle"]
        if len(label) > 52:
            label = label[:50] + "…"
        if r["sampleParents"] and r["docTitle"] == r["bookmd5Short"]:
            label = "%s（%s）" % (label, " / ".join(r["sampleParents"]))
        print(
            "| %s | `%s` | %d | %d | %d | %s |"
            % (
                r["sourceStudySet"],
                r["bookmd5Short"],
                r["unreviewed"],
                r["reviewed"],
                r["clusterCount"],
                label.replace("|", "\\|"),
            )
        )
    return 0


def _extract_terms(text):
    """Extract informative CJK bigrams/phrases and English/acronym tokens for root matching."""
    if not text:
        return set()
    terms = set()
    for m in re.finditer(r"[A-Za-z][A-Za-z0-9_-]{1,24}", text):
        tok = m.group(0)
        low = tok.lower()
        if len(tok) >= 2 and low not in EN_STOPWORDS:
            if tok.isupper() or len(tok) >= 3:
                terms.add(low)
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        if 2 <= len(seg) <= 6 and seg not in CN_STOPWORDS:
            terms.add(seg)
        for n in (2, 3, 4):
            if len(seg) >= n:
                for i in range(0, len(seg) - n + 1):
                    gram = seg[i:i + n]
                    if gram not in CN_STOPWORDS:
                        terms.add(gram)
    return terms


def _clean_multiline(text):
    lines = [ln.rstrip() for ln in (text or "").splitlines()]
    out = []
    blank = False
    for ln in lines:
        if not ln.strip():
            if not blank and out:
                out.append("")
            blank = True
        else:
            out.append(ln)
            blank = False
    return "\n".join(out).strip()


def _extra_ocr_snippets(parts, body_text):
    body_norm = " ".join((body_text or "").split())
    extras = []
    for p in parts or []:
        ocr = _clean_multiline(p.get("ocrText") or "")
        if not ocr:
            continue
        ocr_norm = " ".join(ocr.split())
        if ocr_norm and ocr_norm not in body_norm:
            extras.append(ocr)
    return extras


def _source_parent_text(sp):
    pieces = []
    body = _clean_multiline(sp.get("bodyText") or "")
    if body:
        pieces.append(body)
    seen_norm = {" ".join(body.split())} if body else set()
    for p in sp.get("parts") or []:
        for field in ("text", "ocrText"):
            val = _clean_multiline(p.get(field) or "")
            if not val:
                continue
            norm = " ".join(val.split())
            if norm in seen_norm:
                continue
            if body and norm in " ".join(body.split()):
                seen_norm.add(norm)
                continue
            seen_norm.add(norm)
            prefix = "[OCR] " if field == "ocrText" else ""
            pieces.append(prefix + val)
    return "\n\n".join(pieces).strip()


def _build_moc_context(selected_cards, moc_data, rel_data, max_roots=12):
    nodes = moc_data.get("nodes") or []
    by_id = {(n.get("noteid") or "").upper(): n for n in nodes if n.get("noteid")}

    # Map every node to its top-level root
    root_of = {}
    inbox_root_id = None
    for nid, n in by_id.items():
        if n.get("parent") is None and (n.get("title") or "").strip().lower() == "inbox":
            inbox_root_id = nid

    def find_root(nid):
        if nid in root_of:
            return root_of[nid]
        cur = nid
        visited = set()
        while cur and cur not in visited:
            visited.add(cur)
            node = by_id.get(cur)
            if not node:
                break
            parent = (node.get("parent") or "").upper() if node.get("parent") else None
            if not parent or parent not in by_id:
                root_of[nid] = cur
                return cur
            cur = parent
        root_of[nid] = nid
        return nid

    children_by_root = collections.defaultdict(list)
    for nid, n in by_id.items():
        r = find_root(nid)
        if r == inbox_root_id or nid == r:
            continue
        children_by_root[r].append(n)

    batch_md5s = {
        (c.get("sourceAnchor") or {}).get("bookmd5")
        for c in selected_cards
        if (c.get("sourceAnchor") or {}).get("bookmd5")
    }
    batch_ids = {(c.get("noteid") or "").upper() for c in selected_cards}

    # Combine batch text for exact root title/alias matching + term DF
    batch_text_lower = "\n".join(
        ((c.get("bodyText") or "") + " " + (c.get("sourceParentTitle") or "")).lower()
        for c in selected_cards
    )
    term_df = collections.Counter()
    for c in selected_cards:
        txt = (c.get("bodyText") or "") + " " + (c.get("sourceParentTitle") or "")
        for t in _extract_terms(txt):
            term_df[t] += 1

    # Roots containing non-inbox cards from the same bookmd5
    same_book_roots = collections.defaultdict(list)
    for nid, n in by_id.items():
        if nid in batch_ids:
            continue
        r = find_root(nid)
        if r == inbox_root_id:
            continue
        md5 = (n.get("sourceAnchor") or {}).get("bookmd5")
        if md5 and md5 in batch_md5s:
            same_book_roots[r].append(n)

    # Roots explicitly referenced in existingMocSameSourceParent / SameBookPage
    prelinked_roots = set()
    for c in selected_cards:
        for field in ("existingMocSameSourceParent", "existingMocSameBookPage"):
            for item in c.get(field) or []:
                uid = (item.get("noteid") if isinstance(item, dict) else str(item)).upper()
                if uid in by_id:
                    r = find_root(uid)
                    if r != inbox_root_id:
                        prelinked_roots.add(r)

    # First pass: identify exact title/alias hits & seed discipline tags
    exact_hits_by_root = {}
    seed_disciplines = collections.Counter()
    for nid, n in by_id.items():
        if n.get("parent") is not None or nid == inbox_root_id:
            continue
        title = (n.get("title") or "").strip()
        if not title:
            continue
        aliases = [seg.strip() for seg in re.split(r"[;；/｜|]", title) if seg.strip()]
        exact = []
        for al in aliases:
            al_low = al.lower()
            if len(al_low) < 2 or al_low in CN_STOPWORDS or al_low in EN_STOPWORDS:
                continue
            if re.fullmatch(r"[a-z0-9_-]+", al_low):
                if len(al_low) >= 3 and re.search(r"(?<![a-z0-9])" + re.escape(al_low) + r"(?![a-z0-9])", batch_text_lower):
                    exact.append(al)
            elif al_low in batch_text_lower:
                exact.append(al)
        if exact:
            exact_hits_by_root[nid] = exact
        if nid in same_book_roots or nid in prelinked_roots or exact:
            for tag in n.get("hashtags") or []:
                if not tag.startswith(("#索引/", "#优先级/")):
                    seed_disciplines[tag] += 2 if nid in same_book_roots else 1

    top_disciplines = {t for t, _ in seed_disciplines.most_common(2)}

    # Second pass: score all non-inbox top-level roots
    scored = []
    for nid, n in by_id.items():
        if n.get("parent") is not None or nid == inbox_root_id:
            continue
        title = (n.get("title") or "").strip()
        if not title:
            continue
        score = 0.0
        reasons = []
        if nid in same_book_roots:
            score += 120.0 + 5.0 * len(same_book_roots[nid])
            reasons.append("同文档存量%d卡" % len(same_book_roots[nid]))
        if nid in prelinked_roots:
            score += 90.0
            reasons.append("预关联命中")
        if nid in exact_hits_by_root:
            score += 65.0 + 10.0 * min(len(exact_hits_by_root[nid]), 2)
            reasons.append("精确命中:%s" % ",".join(exact_hits_by_root[nid][:3]))

        title_terms = _extract_terms(title)
        title_hits = [t for t in title_terms if t in term_df and len(t) >= 2]
        if title_hits:
            score += min(28.0, sum(3.5 + min(term_df[t], 3) for t in title_hits))
            if nid not in exact_hits_by_root:
                reasons.append("词项:%s" % ",".join(sorted(title_hits, key=len, reverse=True)[:3]))

        contracts = " ".join(n.get("topicContracts") or [])
        c_hits = [t for t in _extract_terms(contracts) if t in term_df and len(t) >= 3]
        if c_hits:
            score += min(16.0, 2.0 * len(c_hits))

        child_hits = 0
        for ch in children_by_root.get(nid, []):
            ch_terms = _extract_terms((ch.get("title") or "") + " " + (ch.get("bodyPreview") or ""))
            overlap = sum(1 for t in ch_terms if t in term_df and len(t) >= 3)
            if overlap >= 2:
                child_hits += 1
        if child_hits:
            score += min(10.0, 2.0 * child_hits)

        if score > 0 and top_disciplines:
            if any(tag in top_disciplines for tag in (n.get("hashtags") or [])):
                score += 14.0
                reasons.append("同学科")

        if score >= 14.0:
            scored.append((score, nid, reasons))

    scored.sort(key=lambda x: (-x[0], x[1]))
    chosen_root_ids = [nid for _, nid, _ in scored[:max_roots]]
    chosen_set = set(chosen_root_ids)
    reason_map = {nid: reasons for _, nid, reasons in scored[:max_roots]}

    # Include up to 3 1-hop related top-level roots from relations.json for top 4 roots
    rel_list = (rel_data or {}).get("relations") or []
    neighbor_roots = set()
    seed_roots = set(chosen_root_ids[:4])
    for r in rel_list:
        s_id = (r.get("owner_noteid") or "").upper()
        t_id = ((r.get("target") or {}).get("noteid") or "").upper()
        if s_id in seed_roots and t_id in by_id and by_id[t_id].get("parent") is None and t_id != inbox_root_id:
            neighbor_roots.add(t_id)
        if t_id in seed_roots and s_id in by_id and by_id[s_id].get("parent") is None and s_id != inbox_root_id:
            neighbor_roots.add(s_id)
    for nr in sorted(neighbor_roots - chosen_set)[:3]:
        chosen_root_ids.append(nr)
        chosen_set.add(nr)
        reason_map[nr] = ["既有关系1跳邻根"]

    # Gather relevant existing relations involving chosen roots (prioritize root-to-root & same-book)
    chosen_node_ids = set(chosen_set)
    for rid in chosen_root_ids:
        for ch in children_by_root.get(rid, []):
            chosen_node_ids.add((ch.get("noteid") or "").upper())

    root_rels = []
    other_rels = []
    for r in rel_list:
        s_id = (r.get("owner_noteid") or "").upper()
        t_id = ((r.get("target") or {}).get("noteid") or "").upper()
        if s_id in chosen_set or t_id in chosen_set:
            root_rels.append(r)
        elif s_id in chosen_node_ids and t_id in chosen_node_ids:
            other_rels.append(r)

    return {
        "by_id": by_id,
        "children_by_root": children_by_root,
        "same_book_roots": same_book_roots,
        "chosen_root_ids": chosen_root_ids,
        "reason_map": reason_map,
        "relevant_rels": root_rels + other_rels,
    }


def build_review_pack_markdown(
    inbox_data,
    moc_data,
    rel_data,
    selected_cards,
    doc_titles=None,
    max_roots=15,
):
    doc_titles = doc_titles or {}
    batch_ids = [(c.get("noteid") or "").upper() for c in selected_cards]
    source_sets = sorted(
        {c.get("sourceStudySet") for c in selected_cards if c.get("sourceStudySet")}
    )
    md5s = sorted(
        {
            (c.get("sourceAnchor") or {}).get("bookmd5")
            for c in selected_cards
            if (c.get("sourceAnchor") or {}).get("bookmd5")
        }
    )
    title_labels = [
        "%s (`%s`)" % (doc_titles.get(m, m[:8]), m[:8]) for m in md5s
    ]

    lines = [
        "# Inbox 审查紧凑输入包（review-pack）",
        "",
        "- **学习集**：`%s`" % (inbox_data.get("studySet") or "知识树"),
        "- **源学习集**：%s" % (", ".join("`%s`" % s for s in source_sets) or "(无)"),
        "- **来源文档**：%s" % ("；".join(title_labels) or "(无)"),
        "- **本批卡片数**：**%d 张**" % len(selected_cards),
        "",
        "## 1. 精确 `expectedInboxIds`（100% 覆盖核对表）",
        "",
        "```json",
        json.dumps(batch_ids, ensure_ascii=False),
        "```",
        "",
        "## 2. 本批候选卡片（去重精简正文）",
        "",
    ]

    parent_ids_ordered = []
    parent_ids_seen = set()
    for idx, c in enumerate(selected_cards, 1):
        nid = (c.get("noteid") or "").upper()
        page = (c.get("sourceAnchor") or {}).get("page")
        spid = (c.get("sourceParentNoteId") or "").upper()
        if spid and spid not in parent_ids_seen:
            parent_ids_seen.add(spid)
            parent_ids_ordered.append(spid)

        meta = []
        if c.get("_clusterIndex"):
            role_lbl = "簇#%d根" % c["_clusterIndex"] if c.get("_isClusterRoot") else "簇#%d成员" % c["_clusterIndex"]
            meta.append(role_lbl)
        if page is not None:
            meta.append("p.%s" % page)
        if spid:
            meta.append("源父卡:`%s`" % spid[:8])
        if c.get("sourceNoteId"):
            meta.append("sourceNoteId:`%s`" % c["sourceNoteId"][:8])
        if not c.get("isReference", True):
            meta.append("非引用卡")

        lines.append("### [%02d] `%s` (%s)" % (idx, nid, " | ".join(meta)))
        body = _clean_multiline(c.get("bodyText") or c.get("preview") or "")
        lines.append(body or "(空正文)")

        for ocr in _extra_ocr_snippets(c.get("parts") or [], body):
            lines.append("> [图片OCR] " + ocr.replace("\n", " / "))

        for rc in c.get("reviewComments") or []:
            if isinstance(rc, dict):
                lines.append(
                    "> [现有审查建议 index=%s] %s"
                    % (rc.get("index"), " / ".join((rc.get("text") or "").splitlines()))
                )
            else:
                lines.append("> [现有审查建议] %s" % str(rc))

        for field, label in (
            ("existingMocSameSourceParent", "同源父卡存量"),
            ("existingMocSameBookPage", "同页存量"),
        ):
            hits = c.get(field) or []
            if hits:
                hit_strs = []
                for h in hits[:5]:
                    if isinstance(h, dict):
                        hit_strs.append(
                            "`%s`(%s)" % ((h.get("noteid") or "")[:8], (h.get("preview") or h.get("title") or "")[:36])
                        )
                    else:
                        hit_strs.append("`%s`" % str(h)[:8])
                lines.append("> [%s] %s" % (label, "；".join(hit_strs)))
        lines.append("")

    # Section 3: Deduplicated sourceParents
    src_parents = {
        k.upper(): v for k, v in (inbox_data.get("sourceParents") or {}).items()
    }
    lines.extend(["## 3. 去重源父卡完整正文（第 1 层回溯依据）", ""])
    section_ids_needed = []
    section_ids_seen = set()
    for spid in parent_ids_ordered:
        sp = src_parents.get(spid)
        if not sp:
            lines.append("- `%s`：（无源父卡正文缓存）" % spid)
            continue
        sp_page = (sp.get("sourceAnchor") or {}).get("page")
        sec_id = (sp.get("sectionNoteId") or "").upper()
        if sec_id and sec_id not in section_ids_seen:
            section_ids_seen.add(sec_id)
            section_ids_needed.append(sec_id)
        hdr = "### 源父卡 `%s`" % spid
        if sp_page is not None:
            hdr += "（p.%s）" % sp_page
        if sp.get("title"):
            hdr += " · %s" % sp["title"].strip()
        lines.append(hdr)
        lines.append(_source_parent_text(sp) or "(空)")
        lines.append("")

    # Section 4: sourceSections coverage check (Layer-2 traceback check)
    src_sections = {
        k.upper(): v for k, v in (inbox_data.get("sourceSections") or {}).items()
    }
    lines.extend(["## 4. 同章兄弟摘录覆盖核查（第 2 层回溯入口）", ""])
    unread_siblings = []
    total_siblings = 0
    for sec_id in section_ids_needed:
        sec = src_sections.get(sec_id)
        if not sec:
            continue
        for ec in sec.get("excerptCards") or []:
            total_siblings += 1
            eid = (ec.get("noteid") or "").upper()
            if eid not in parent_ids_seen:
                unread_siblings.append((sec.get("title") or sec_id[:8], ec))
    if not section_ids_needed:
        lines.append("- 本批无关联 `sourceSections` 目录。")
    elif not unread_siblings:
        lines.append(
            "- 关联章节共 %d 张兄弟摘录卡，**已 100%% 全部包含在上方第 3 节 `sourceParents` 中**（无需调用 `mn_traceback.py siblings`）。"
            % total_siblings
        )
    else:
        lines.append(
            "- 关联章节共 %d 张兄弟摘录卡，尚有 **%d 张未读兄弟摘录**（按需点名 UUID 请主对话补读）："
            % (total_siblings, len(unread_siblings))
        )
        for sec_title, ec in unread_siblings[:40]:
            lines.append(
                "  - `%s` [%s] %s"
                % (
                    (ec.get("noteid") or "").upper(),
                    sec_title,
                    " ".join(((ec.get("title") or "") + " " + (ec.get("preview") or "")).split())[:90],
                )
            )
    lines.append("")

    # Section 5: Pre-matched existing knowledge-tree context
    ctx = _build_moc_context(selected_cards, moc_data, rel_data, max_roots=max_roots)
    by_id = ctx["by_id"]
    children_by_root = ctx["children_by_root"]
    lines.extend(["## 5. 知识树存量预匹配上下文（同文档 + 关键词 + 1 跳邻根）", ""])
    if not ctx["chosen_root_ids"]:
        lines.append("- 未自动命中高相关存量根；请查阅 `moc-roots.md` 人工确认。")
    else:
        for rid in ctx["chosen_root_ids"]:
            root = by_id[rid]
            tags = " ".join(root.get("hashtags") or [])
            reasons = "；".join(ctx["reason_map"].get(rid) or [])
            children = children_by_root.get(rid, [])
            lines.append(
                "### 存量根 `%s` · **%s**（%s | 子卡 %d | %s | %s）"
                % (
                    rid,
                    (root.get("title") or "").strip(),
                    root.get("role") or "未分类",
                    len(children),
                    tags or "无标签",
                    reasons,
                )
            )
            contracts = root.get("topicContracts") or []
            if contracts:
                c_one = " / ".join(_clean_multiline(contracts[0]).splitlines())
                lines.append("- 主题契约：%s" % c_one[:180])
            child_cap = 20 if rid in ctx["same_book_roots"] else 8
            for ch in children[:child_cap]:
                cid = (ch.get("noteid") or "").upper()
                prev = " ".join((ch.get("title") or ch.get("bodyPreview") or "").split())[:68]
                p_lbl = ""
                if (ch.get("sourceAnchor") or {}).get("bookmd5") in md5s:
                    p_lbl = " [同文档p.%s]" % (ch.get("sourceAnchor") or {}).get("page")
                lines.append("  - `%s`%s %s" % (cid, p_lbl, prev))
            if len(children) > child_cap:
                lines.append("  - … 其余 %d 张子卡（按需用 `mn_locate.py` 查）" % (len(children) - child_cap))
            lines.append("")

    if ctx["relevant_rels"]:
        lines.extend(["### 相关既有语义关系（供去重与衔接）", ""])
        for r in ctx["relevant_rels"][:30]:
            s_id = (r.get("owner_noteid") or "").upper()
            t_id = ((r.get("target") or {}).get("noteid") or "").upper()
            s_lbl = (r.get("source") or {}).get("title") or (r.get("source") or {}).get("preview") or s_id[:8]
            t_lbl = (r.get("target") or {}).get("title") or (r.get("target") or {}).get("preview") or t_id[:8]
            qual = " ".join((r.get("qualifier") or "").splitlines())[:65]
            lines.append(
                "- `%s`(%s) **%s %s** `%s`(%s) — %s"
                % (s_id[:8], s_lbl[:22], r.get("relation"), r.get("arrow"), t_id[:8], t_lbl[:22], qual)
            )
        if len(ctx["relevant_rels"]) > 30:
            lines.append("- … 其余 %d 条既有关系" % (len(ctx["relevant_rels"]) - 30))
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def cmd_build_pack(args):
    inbox_path = os.path.join(args.work_dir, "inbox-review.json")
    moc_path = os.path.join(args.work_dir, "moc-index.json")
    rel_path = os.path.join(args.work_dir, "relations.json")

    with open(inbox_path, encoding="utf-8") as fh:
        inbox_data = json.load(fh)
    with open(moc_path, encoding="utf-8") as fh:
        moc_data = json.load(fh)
    rel_data = {}
    if os.path.isfile(rel_path):
        with open(rel_path, encoding="utf-8") as fh:
            rel_data = json.load(fh)

    all_cards = _all_inbox_cards(inbox_data)
    selected = []
    wanted_ids = {u.upper() for u in (args.note_ids or [])}
    md5_prefix = (args.book_md5 or "").lower()

    for c in all_cards:
        nid = (c.get("noteid") or "").upper()
        if wanted_ids and nid not in wanted_ids and nid[:8] not in wanted_ids:
            continue
        if md5_prefix:
            c_md5 = ((c.get("sourceAnchor") or {}).get("bookmd5") or "").lower()
            if not c_md5.startswith(md5_prefix):
                continue
        if args.study_set_source and c.get("sourceStudySet") != args.study_set_source:
            continue
        has_rc = bool(c.get("reviewComments"))
        if args.only_unreviewed and has_rc:
            continue
        if args.only_reviewed and not has_rc:
            continue
        selected.append(c)

    if not selected:
        raise SystemExit("未匹配到任何 inbox 卡片，请检查 --book-md5 / --only-unreviewed / --note-ids 条件。")

    doc_titles = {}
    if args.resolve_titles:
        ss_ids = {c.get("sourceStudySetId") for c in selected if c.get("sourceStudySetId")}
        doc_titles = _resolve_doc_titles(ss_ids)

    md_text = build_review_pack_markdown(
        inbox_data,
        moc_data,
        rel_data,
        selected,
        doc_titles=doc_titles,
        max_roots=args.max_candidate_roots,
    )
    out_path = args.out or os.path.join(args.work_dir, "review-pack.md")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(md_text)

    print(
        json.dumps(
            {
                "ok": True,
                "out": out_path,
                "cardCount": len(selected),
                "bytes": len(md_text.encode("utf-8")),
                "lines": len(md_text.splitlines()),
            },
            ensure_ascii=False,
        )
    )
    return 0


def main(argv):
    ap = argparse.ArgumentParser(description="mn-zettelkasten 确定性省 Token 预打包与探针工具。")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_probe = sub.add_parser("probe", help="轻量校验 Bridge 连接、/guide 版本与必要写路由")
    p_probe.add_argument("--out", help="可选：保存 guide.md 与 capabilities.json 的目录")

    p_list = sub.add_parser("list-batches", help="按来源分组统计 inbox 待审批次")
    p_list.add_argument("--work-dir", required=True)
    p_list.add_argument("--resolve-titles", action="store_true", help="联机解析文档标题")
    p_list.add_argument("--json", action="store_true", help="输出 JSON")

    p_pack = sub.add_parser("build-pack", help="为指定批次生成单份紧凑去重 review-pack.md")
    p_pack.add_argument("--work-dir", required=True)
    p_pack.add_argument("--book-md5", help="按 bookmd5 前缀筛选（如 2fe9bfa5）")
    p_pack.add_argument("--study-set-source", help="按源学习集名称筛选（如 2026）")
    p_pack.add_argument("--only-unreviewed", action="store_true", help="仅含无【审查建议】卡")
    p_pack.add_argument("--only-reviewed", action="store_true", help="仅含已有【审查建议】卡")
    p_pack.add_argument("--note-ids", nargs="+", help="指定 36 位或 8 位卡片 ID")
    p_pack.add_argument("--max-candidate-roots", type=int, default=12)
    p_pack.add_argument("--resolve-titles", action="store_true", help="联机解析文档标题")
    p_pack.add_argument("--out", help="输出路径（默认 <work_dir>/review-pack.md）")

    args = ap.parse_args(argv)
    if args.cmd == "probe":
        return cmd_probe(args)
    if args.cmd == "list-batches":
        return cmd_list_batches(args)
    if args.cmd == "build-pack":
        return cmd_build_pack(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
