#!/usr/bin/env python3
"""Render an interactive 3-column HTML review gate for mn-distill."""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

MAX_CARDS = 20

CARD_PALETTE = [
    {"name": "emerald", "accent": "#15803D", "bg": "rgba(21,128,61,0.12)", "border": "#86EFAC"},
    {"name": "blue", "accent": "#1D4ED8", "bg": "rgba(29,78,216,0.11)", "border": "#93C5FD"},
    {"name": "amber", "accent": "#B45309", "bg": "rgba(180,83,9,0.12)", "border": "#FCD34D"},
    {"name": "purple", "accent": "#7E22CE", "bg": "rgba(126,34,206,0.11)", "border": "#D8B4FE"},
    {"name": "rose", "accent": "#BE123C", "bg": "rgba(190,18,60,0.11)", "border": "#FDA4AF"},
    {"name": "teal", "accent": "#0F766E", "bg": "rgba(15,118,110,0.12)", "border": "#5EEAD4"},
    {"name": "indigo", "accent": "#4338CA", "bg": "rgba(67,56,202,0.11)", "border": "#A5B4FC"},
    {"name": "orange", "accent": "#C2410C", "bg": "rgba(194,65,12,0.12)", "border": "#FDBA74"},
]

CHOICE_HEADER_RE = re.compile(r"^Q:\s*.+（\*\*([A-D](?:,[A-D])*)\*\*）$")
OPTION_RE = re.compile(r"^([A-D])\.\s+(.+)$")
BOLD_RE = re.compile(r"\*\*[^*\n]+\*\*")
WHOLE_BOLD_RE = re.compile(r"^\*\*[^*\n]+\*\*$")
CLOZE_SYNTAX_RE = re.compile(r"\{\{c\d+::")
LABEL_PREFIX_RE = re.compile(r"(?:^|\n)\s*(?:正面|背面)\s*[：:]")
PAREN_MATH_RE = re.compile(r"\\\(|\\\)")
ANSWER_LINE_RE = re.compile(r"^\s*Answer\s*[：:]", re.IGNORECASE)
EXPLANATION_LINE_RE = re.compile(r"^\s*解析\s*[：:]")
OPTION_MARK_RE = re.compile(r"(?:[✓✔]|\[[xX]\])")
FRONT_HINT_RE = re.compile(r"[?？]|\{\{.+?\}\}")


def clean_note_id(raw: str) -> str:
    cleaned = (raw or "").strip()
    if cleaned.startswith("marginnote4app://note/"):
        cleaned = cleaned[len("marginnote4app://note/") :]
    cleaned = re.split(r"[?#]", cleaned, maxsplit=1)[0]
    cleaned = cleaned.split("/", 1)[0]
    return cleaned.strip()


def safe_json_for_script(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False)
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _normalize_with_map(text: str) -> tuple[str, list[int]]:
    norm_chars: list[str] = []
    idx_map: list[int] = []
    trans = {
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
        "—": "-",
        "–": "-",
        "…": "...",
    }
    for i, ch in enumerate(text):
        if ch.isspace():
            continue
        mapped = trans.get(ch, ch)
        for mch in mapped:
            norm_chars.append(mch)
            idx_map.append(i)
    return "".join(norm_chars), idx_map


def find_quote_span(text: str, quote: str) -> tuple[int, int] | None:
    if not text or not quote:
        return None

    candidates = [quote]
    stripped_ellipsis = re.sub(r"^(?:\.\.\.|…)+\s*|\s*(?:\.\.\.|…)+$", "", quote).strip()
    if stripped_ellipsis and stripped_ellipsis != quote:
        candidates.append(stripped_ellipsis)

    for cand in candidates:
        pos = text.find(cand)
        if pos != -1:
            return (pos, pos + len(cand))

    norm_text, idx_map = _normalize_with_map(text)
    for cand in candidates:
        norm_cand, _ = _normalize_with_map(cand)
        if not norm_cand:
            continue
        npos = norm_text.find(norm_cand)
        if npos != -1:
            start = idx_map[npos]
            end = idx_map[npos + len(norm_cand) - 1] + 1
            return (start, end)
    return None


def _split_markdown_blocks(body: str) -> list[str]:
    parts = re.split(r"\n\s*\n", body.strip(), maxsplit=1)
    return [p.strip() for p in parts]


def _check_common_mechanics(text: str, label: str, field_name: str, issues: list[str]) -> None:
    if re.search(r"^#\s", text, re.MULTILINE):
        issues.append(f"{label}: {field_name} must not contain Markdown heading lines")
    if LABEL_PREFIX_RE.search(text):
        issues.append(f"{label}: {field_name} contains leftover review-template label ('正面：' or '背面：')")
    if PAREN_MATH_RE.search(text):
        issues.append(f"{label}: {field_name} uses '\\(' or '\\)' math delimiters; use '$$...$$' instead")
    if CLOZE_SYNTAX_RE.search(text):
        issues.append(f"{label}: {field_name} uses unsupported '{{{{cN::…}}}}' syntax")


def audit_card_mechanics(card: dict[str, Any], label: str) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []

    body = (card.get("body") or "").strip()
    if not body:
        issues.append(f"{label}: body is empty")
        return issues, warnings

    _check_common_mechanics(body, label, "body", issues)

    raw_q = card.get("question")
    has_question = isinstance(raw_q, str) and raw_q.strip() != ""
    question = raw_q.strip() if has_question else ""
    if raw_q is not None and not isinstance(raw_q, str):
        issues.append(f"{label}: question must be a string when provided")
    elif isinstance(raw_q, str) and not has_question:
        issues.append(f"{label}: question must be non-empty when provided")
    elif has_question:
        _check_common_mechanics(question, label, "question", issues)

    ctype = (card.get("type") or "").strip().lower()
    if has_question and (ctype == "choice" or question.startswith("Q:")):
        lines = [ln.strip() for ln in question.splitlines() if ln.strip()]
        header = lines[0] if lines else ""
        m = CHOICE_HEADER_RE.match(header)
        if not m:
            issues.append(
                f"{label}: split Choice question (front) must start with 'Q: …（**A-D**）' using full-width parentheses"
            )
        else:
            answers = m.group(1).split(",")
            found_opts: dict[str, str] = {}
            for line in lines[1:]:
                if EXPLANATION_LINE_RE.match(line):
                    issues.append(
                        f"{label}: split Choice question (front) must not contain '解析：' (leaks answer on flashcard front)"
                    )
                    continue
                if ANSWER_LINE_RE.match(line):
                    issues.append(f"{label}: split Choice question (front) must not contain a standalone 'Answer:' line")
                    continue
                om = OPTION_RE.match(line)
                if not om:
                    continue
                letter, otext = om.group(1), om.group(2)
                if not otext.strip():
                    issues.append(f"{label}: empty option {letter}")
                if OPTION_MARK_RE.search(otext):
                    issues.append(f"{label}: option {letter} must not contain checkmarks or [x] markers")
                if letter in found_opts:
                    issues.append(f"{label}: duplicate option {letter}")
                found_opts[letter] = otext.strip()
            if sorted(found_opts.keys()) != ["A", "B", "C", "D"]:
                issues.append(f"{label}: split Choice question (front) must contain exactly A, B, C and D")
            if len(set(answers)) != len(answers) or any(a not in found_opts for a in answers):
                issues.append(f"{label}: marked answer repeats or references a missing option")

        if not BOLD_RE.search(body):
            issues.append(f"{label}: split Choice back (body) has no bold core information")
        elif WHOLE_BOLD_RE.match(body):
            warnings.append(f"{label}: entire Choice back (body) is wrapped in bold; bold only core phrases")

        body_lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        if body.startswith("Q:") or any(OPTION_RE.match(ln) for ln in body_lines):
            issues.append(f"{label}: split Choice back (body) must be a declarative proposition, not a multiple-choice question")
    elif has_question:
        if not BOLD_RE.search(body):
            issues.append(f"{label}: QA back (body) has no bold core information")
        elif WHOLE_BOLD_RE.match(body):
            warnings.append(f"{label}: entire QA back (body) is wrapped in bold; bold only core phrases")
        blocks = _split_markdown_blocks(body)
        if len(blocks) > 1 and ("?" in blocks[0] or "？" in blocks[0]):
            warnings.append(f"{label}: QA back (body) still looks like Q&A; back should be a declarative proposition")
        if not FRONT_HINT_RE.search(question):
            warnings.append(f"{label}: question contains neither a question mark nor '{{{{...}}}}' cloze")
    else:
        if ctype == "choice" or body.startswith("Q:"):
            lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
            header = lines[0] if lines else ""
            m = CHOICE_HEADER_RE.match(header)
            if not m:
                issues.append(f"{label}: Choice must start with 'Q: …（**A-D**）' using full-width parentheses")
            else:
                answers = m.group(1).split(",")
                found_opts = {}
                exp_found = False
                for line in lines[1:]:
                    if ANSWER_LINE_RE.match(line):
                        issues.append(f"{label}: Choice must not contain a standalone 'Answer:' line")
                        continue
                    if line.startswith("解析："):
                        exp_found = bool(line[len("解析：") :].strip())
                        continue
                    om = OPTION_RE.match(line)
                    if not om:
                        continue
                    letter, otext = om.group(1), om.group(2)
                    if not otext.strip():
                        issues.append(f"{label}: empty option {letter}")
                    if OPTION_MARK_RE.search(otext):
                        issues.append(f"{label}: option {letter} must not contain checkmarks or [x] markers")
                    if letter in found_opts:
                        issues.append(f"{label}: duplicate option {letter}")
                    found_opts[letter] = otext.strip()
                if sorted(found_opts.keys()) != ["A", "B", "C", "D"]:
                    issues.append(f"{label}: Choice must contain exactly A, B, C and D")
                if len(set(answers)) != len(answers) or any(a not in found_opts for a in answers):
                    issues.append(f"{label}: marked answer repeats or references a missing option")
                if not exp_found:
                    issues.append(f"{label}: Choice needs a non-empty 解析： line")
        else:
            blocks = _split_markdown_blocks(body)
            if len(blocks) > 1 and ("?" in blocks[0] or "？" in blocks[0]):
                if not BOLD_RE.search(blocks[1]):
                    issues.append(f"{label}: QA answer has no bold core information")
            else:
                blanks = BOLD_RE.findall(body)
                if not blanks:
                    issues.append(f"{label}: Cloze contains no '**…**' blank")
                elif len(blanks) > 3:
                    warnings.append(f"{label}: Cloze has {len(blanks)} bold blanks (>3)")

    return issues, warnings


def _infer_card_type(card: dict[str, Any]) -> str:
    explicit = (card.get("type") or "").strip().lower()
    if explicit in ("qa", "choice", "cloze"):
        return explicit
    q = (card.get("question") or "").strip()
    b = (card.get("body") or "").strip()
    if q.startswith("Q:") or b.startswith("Q:"):
        return "choice"
    if q:
        return "qa"
    blocks = _split_markdown_blocks(b)
    if len(blocks) > 1 and ("?" in blocks[0] or "？" in blocks[0]):
        return "qa"
    return "cloze"


def segment_excerpt_text(
    text: str,
    card_spans: list[dict[str, Any]],
    cov_spans: list[dict[str, Any]],
    ocr_spans: list[tuple[int, int]],
) -> list[dict[str, Any]]:
    if not text:
        return []
    n = len(text)
    boundaries: set[int] = {0, n}
    for sp in card_spans:
        boundaries.add(max(0, min(n, sp["start"])))
        boundaries.add(max(0, min(n, sp["end"])))
    for sp in cov_spans:
        boundaries.add(max(0, min(n, sp["start"])))
        boundaries.add(max(0, min(n, sp["end"])))
    for s, e in ocr_spans:
        boundaries.add(max(0, min(n, s)))
        boundaries.add(max(0, min(n, e)))

    pts = sorted(boundaries)
    segments: list[dict[str, Any]] = []
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        if a >= b:
            continue
        cids: list[str] = []
        start_cids: list[str] = []
        for sp in card_spans:
            if sp["start"] <= a and b <= sp["end"]:
                if sp["cardId"] not in cids:
                    cids.append(sp["cardId"])
                if sp["start"] == a and sp["cardId"] not in start_cids:
                    start_cids.append(sp["cardId"])

        cov_ids: list[str] = []
        start_cov_ids: list[str] = []
        for sp in cov_spans:
            if sp["start"] <= a and b <= sp["end"]:
                if sp["covId"] not in cov_ids:
                    cov_ids.append(sp["covId"])
                if sp["start"] == a and sp["covId"] not in start_cov_ids:
                    start_cov_ids.append(sp["covId"])

        is_ocr = any(s <= a and b <= e for s, e in ocr_spans)
        segments.append(
            {
                "start": a,
                "end": b,
                "text": text[a:b],
                "cardIds": cids,
                "startCardIds": start_cids,
                "covIds": cov_ids,
                "startCovIds": start_cov_ids,
                "isOcr": is_ocr,
            }
        )
    return segments


def _build_preflight_summary(note: dict[str, Any] | None) -> dict[str, Any]:
    if not note:
        return {
            "available": False,
            "items": [
                {"key": "anchor", "label": "页面锚点", "status": "unknown", "detail": "未提供 preflight.json"},
                {"key": "metadata", "label": "元数据评论", "status": "unknown", "detail": "未提供 preflight.json"},
                {"key": "palette1", "label": "浅绿 #BEFFBE", "status": "unknown", "detail": "未提供 preflight.json"},
                {"key": "palette8", "label": "橙色 #FF8000", "status": "unknown", "detail": "未提供 preflight.json"},
                {"key": "reviewDeck", "label": "同名复习卡组", "status": "unknown", "detail": "未提供 preflight.json"},
                {"key": "inbox", "label": "Inbox 挂载目标", "status": "unknown", "detail": "未提供 preflight.json"},
                {"key": "sourceColor", "label": "来源卡颜色", "status": "unknown", "detail": "未提供 preflight.json"},
            ],
        }

    anchor_ok = bool(note.get("anchorOk"))
    anchor = note.get("sourceAnchor") or {}
    meta = note.get("metadata") or {}
    meta_ok = bool(meta.get("complete"))
    pal = note.get("palette") or {}
    c1_ok = bool(pal.get("lightGreenOk"))
    c8_ok = bool(pal.get("orangeOk"))
    deck = note.get("reviewDeck") or {}
    deck_ok = deck.get("status") == "unique"
    inbox = note.get("inboxTarget") or {}
    inbox_ok = inbox.get("status") == "unique"
    sc = note.get("sourceColor") or {}
    if sc.get("isLightYellow"):
        sc_status = "ok"
        sc_detail = "浅黄色 (0)，验收后将转为橙色 (8)"
    elif sc.get("isOrange"):
        sc_status = "ok"
        sc_detail = "已是橙色 (8)，幂等跳过"
    else:
        sc_status = "warn"
        sc_detail = note.get("sourceColorWarning") or f"当前 colorIndex={sc.get('colorIndex')}，写入时跳过改色"

    return {
        "available": True,
        "items": [
            {
                "key": "anchor",
                "label": "页面锚点",
                "status": "ok" if anchor_ok else "block",
                "detail": f"page={anchor.get('page')}" if anchor_ok else "缺少可用文档页面锚点",
            },
            {
                "key": "metadata",
                "label": "元数据评论",
                "status": "ok" if meta_ok else "block",
                "detail": "Reference / Section / Topic 完整"
                if meta_ok
                else ("缺失，存在相邻可复制元数据" if meta.get("adjacentCandidate") else "缺少完整元数据评论"),
            },
            {
                "key": "palette1",
                "label": "浅绿 #BEFFBE",
                "status": "ok" if c1_ok else "block",
                "detail": pal.get("colorIndex1Hex") or "未知",
            },
            {
                "key": "palette8",
                "label": "橙色 #FF8000",
                "status": "ok" if c8_ok else "block",
                "detail": pal.get("colorIndex8Hex") or "未知",
            },
            {
                "key": "reviewDeck",
                "label": "同名复习卡组",
                "status": "ok" if deck_ok else "block",
                "detail": f"{deck.get('title')} ({deck.get('deckId')})"
                if deck_ok
                else (note.get("reviewDeckWarning") or f"状态: {deck.get('status')}"),
            },
            {
                "key": "inbox",
                "label": "Inbox 挂载目标",
                "status": "ok" if inbox_ok else "block",
                "detail": f"{inbox.get('studySetTitle')} / {inbox.get('title')} ({inbox.get('noteid')})"
                if inbox_ok
                else f"状态: {inbox.get('status')}",
            },
            {
                "key": "sourceColor",
                "label": "来源卡颜色",
                "status": sc_status,
                "detail": sc_detail,
            },
        ],
    }


def _synthesize_blocker(source_note_id: str, idx: int, msg: str) -> dict[str, Any]:
    if "元数据评论" in msg:
        opts = [
            "复制相邻卡完整元数据评论（若存在）并写入",
            "在写作前由我手动补充 Reference / Section / Topic",
            "暂停写入并先回 MarginNote 修复",
        ]
    elif "复习卡组" in msg:
        opts = [
            "显式跳过复习卡组同步（--skip-review-deck，仅 Cloze/单正文卡适用）",
            "我稍后在回复中提供目标 --deck-id",
            "暂停写入，先在 MarginNote 创建同名复习卡组",
        ]
    elif "Inbox" in msg:
        opts = [
            "显式跳过 Inbox 挂载（--skip-inbox）",
            "我稍后在回复中提供目标 --inbox-note ID",
            "暂停写入，先检查知识树 / inbox 节点",
        ]
    elif "#FF8000" in msg:
        opts = [
            "跳过来源卡自动改橙（--skip-mark-orange）",
            "暂停写入，先在 MarginNote 恢复 colorIndex=8 默认橙色",
        ]
    elif "#BEFFBE" in msg:
        opts = [
            "暂停写入，先在 MarginNote 恢复 colorIndex=1 默认浅绿色",
        ]
    else:
        opts = [
            "暂停写入并按提示处理",
            "我将在回复中补充指定参数",
        ]
    return {
        "id": f"Q{idx}",
        "sourceNoteId": source_note_id,
        "title": msg.split("（", 1)[0][:36],
        "detail": msg,
        "options": opts,
        "recommended": opts[0],
    }


def prepare_payload(
    draft: dict[str, Any],
    preflight: dict[str, Any] | None,
    revision: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    raw_groups = draft.get("groups")
    if not isinstance(raw_groups, list):
        raw_groups = [
            {
                "sourceNoteId": draft.get("sourceNoteId", ""),
                "groupLabel": draft.get("groupLabel") or draft.get("title") or "当前材料",
                "excerpts": draft.get("excerpts"),
                "extraContext": draft.get("extraContext", []),
                "coverage": draft.get("coverage", []),
                "cards": draft.get("cards", []),
            }
        ]

    pf_notes: dict[str, dict[str, Any]] = {}
    if preflight and isinstance(preflight.get("notes"), list):
        for n in preflight["notes"]:
            nid = clean_note_id(n.get("noteid", ""))
            if nid:
                pf_notes[nid] = n

    unmatched_quotes: list[dict[str, Any]] = []
    mechanic_issues: list[str] = []
    mechanic_warnings: list[str] = []
    type_counts: dict[str, int] = {"qa": 0, "choice": 0, "cloze": 0}
    total_cards = 0

    processed_groups: list[dict[str, Any]] = []
    synthesized_blockers: list[dict[str, Any]] = []
    existing_decisions = draft.get("decisions") or {}
    user_blockers = list(draft.get("blockers") or existing_decisions.get("blockers") or [])
    existing_blocker_details = {b.get("detail", "") for b in user_blockers}

    next_q_num = 4 + len(user_blockers)

    for g_idx, g in enumerate(raw_groups):
        nid = clean_note_id(g.get("sourceNoteId", ""))
        pf_note = pf_notes.get(nid)

        if pf_note and isinstance(pf_note.get("excerpts"), list) and len(pf_note["excerpts"]) > 0:
            excerpts = [
                {"index": ex.get("index", idx), "text": ex.get("text", "")}
                for idx, ex in enumerate(pf_note["excerpts"])
            ]
        elif g.get("excerpts"):
            excerpts = [
                {"index": ex.get("index", idx), "text": ex.get("text", "")}
                for idx, ex in enumerate(g["excerpts"])
            ]
        else:
            excerpts = []

        extra_context = [
            {
                "id": ctx.get("id") or f"ctx-{i+1}",
                "role": ctx.get("role") or "补充上下文",
                "label": ctx.get("label") or f"上下文 {i+1}",
                "text": ctx.get("text") or "",
            }
            for i, ctx in enumerate(g.get("extraContext") or [])
        ]

        excerpts_by_idx = {ex["index"]: ex["text"] for ex in excerpts}
        context_by_id = {ctx["id"]: ctx["text"] for ctx in extra_context}

        ocr_by_excerpt: dict[int, list[tuple[int, int]]] = {}
        suspicious_list = (pf_note or {}).get("suspiciousChars") or []
        for sc in suspicious_list:
            ex_idx = sc.get("excerptIndex", 0)
            ch = sc.get("char", "")
            ex_text = excerpts_by_idx.get(ex_idx, "")
            if ch and ex_text:
                pos = 0
                while True:
                    found = ex_text.find(ch, pos)
                    if found == -1:
                        break
                    ocr_by_excerpt.setdefault(ex_idx, []).append((found, found + len(ch)))
                    pos = found + len(ch)

        cards_out: list[dict[str, Any]] = []
        card_spans_by_ex: dict[int, list[dict[str, Any]]] = {}
        card_spans_by_ctx: dict[str, list[dict[str, Any]]] = {}
        raw_cards = g.get("cards") or []
        if len(raw_cards) > MAX_CARDS:
            mechanic_issues.append(f"{nid or 'group'}: card count {len(raw_cards)} exceeds maximum {MAX_CARDS}")
        seen_card_ids: set[str] = set()

        for c_idx, c in enumerate(raw_cards):
            cid = str(c.get("id") or chr(ord("A") + c_idx))
            if cid in seen_card_ids:
                mechanic_issues.append(f"{nid or 'group'}[{cid}]: duplicate card id")
            seen_card_ids.add(cid)
            ctype = _infer_card_type(c)
            type_counts[ctype] = type_counts.get(ctype, 0) + 1
            total_cards += 1

            color = CARD_PALETTE[c_idx % len(CARD_PALETTE)]
            c_issues, c_warnings = audit_card_mechanics(c, f"{nid or 'group'}[{cid}]")
            mechanic_issues.extend(c_issues)
            mechanic_warnings.extend(c_warnings)

            sources_out: list[dict[str, Any]] = []
            for s_idx, src in enumerate(c.get("sources") or []):
                quote = src.get("quote") or ""
                ctx_id = src.get("contextId")
                ex_idx = src.get("excerptIndex", 0)
                if ctx_id and ctx_id in context_by_id:
                    span = find_quote_span(context_by_id[ctx_id], quote)
                    if span:
                        card_spans_by_ctx.setdefault(ctx_id, []).append(
                            {"cardId": cid, "start": span[0], "end": span[1]}
                        )
                        sources_out.append({**src, "matched": True, "span": list(span)})
                    else:
                        unmatched_quotes.append(
                            {"group": nid, "target": f"card:{cid}", "contextId": ctx_id, "quote": quote}
                        )
                        sources_out.append({**src, "matched": False})
                else:
                    ex_text = excerpts_by_idx.get(ex_idx, "")
                    span = find_quote_span(ex_text, quote)
                    if span:
                        card_spans_by_ex.setdefault(ex_idx, []).append(
                            {"cardId": cid, "start": span[0], "end": span[1]}
                        )
                        sources_out.append({**src, "excerptIndex": ex_idx, "matched": True, "span": list(span)})
                    else:
                        unmatched_quotes.append(
                            {"group": nid, "target": f"card:{cid}", "excerptIndex": ex_idx, "quote": quote}
                        )
                        sources_out.append({**src, "excerptIndex": ex_idx, "matched": False})

            cards_out.append(
                {
                    "id": cid,
                    "title": c.get("title") or f"候选 {cid}",
                    "type": ctype,
                    "question": c.get("question"),
                    "body": c.get("body") or "",
                    "evaluation": c.get("evaluation") or {"status": "通过", "reason": ""},
                    "recommended": bool(c.get("recommended", True)),
                    "color": color,
                    "sources": sources_out,
                    "mechanicIssues": c_issues,
                    "mechanicWarnings": c_warnings,
                }
            )

        cov_out: list[dict[str, Any]] = []
        cov_spans_by_ex: dict[int, list[dict[str, Any]]] = {}
        cov_spans_by_ctx: dict[str, list[dict[str, Any]]] = {}
        for v_idx, cov in enumerate(g.get("coverage") or []):
            cov_id = str(cov.get("id") or f"cov-{v_idx+1}")
            disp = cov.get("disposition") or "keep"
            cov_sources_out: list[dict[str, Any]] = []
            for src in cov.get("sources") or []:
                quote = src.get("quote") or ""
                ctx_id = src.get("contextId")
                ex_idx = src.get("excerptIndex", 0)
                target_text = context_by_id.get(ctx_id, "") if ctx_id else excerpts_by_idx.get(ex_idx, "")
                span = find_quote_span(target_text, quote)
                if span:
                    if disp in ("exclude", "supplement"):
                        if ctx_id and ctx_id in context_by_id:
                            cov_spans_by_ctx.setdefault(ctx_id, []).append(
                                {"covId": cov_id, "start": span[0], "end": span[1]}
                            )
                        else:
                            cov_spans_by_ex.setdefault(ex_idx, []).append(
                                {"covId": cov_id, "start": span[0], "end": span[1]}
                            )
                    cov_sources_out.append({**src, "matched": True, "span": list(span)})
                else:
                    unmatched_quotes.append(
                        {"group": nid, "target": f"coverage:{cov_id}", "excerptIndex": ex_idx, "quote": quote}
                    )
                    cov_sources_out.append({**src, "matched": False})

            cov_out.append(
                {
                    "id": cov_id,
                    "judgement": cov.get("judgement") or "",
                    "evidenceRole": cov.get("evidenceRole") or "当前摘录",
                    "cognitiveRole": cov.get("cognitiveRole") or "",
                    "disposition": disp,
                    "targetCardIds": [str(x) for x in (cov.get("targetCardIds") or [])],
                    "reason": cov.get("reason") or "",
                    "sources": cov_sources_out,
                }
            )

        excerpts_segmented = []
        for ex in excerpts:
            idx = ex["index"]
            excerpts_segmented.append(
                {
                    "index": idx,
                    "text": ex["text"],
                    "segments": segment_excerpt_text(
                        ex["text"],
                        card_spans_by_ex.get(idx, []),
                        cov_spans_by_ex.get(idx, []),
                        ocr_by_excerpt.get(idx, []),
                    ),
                }
            )

        contexts_segmented = []
        for ctx in extra_context:
            cid = ctx["id"]
            contexts_segmented.append(
                {
                    **ctx,
                    "segments": segment_excerpt_text(
                        ctx["text"],
                        card_spans_by_ctx.get(cid, []),
                        cov_spans_by_ctx.get(cid, []),
                        [],
                    ),
                }
            )

        if pf_note:
            for bmsg in pf_note.get("blockers") or []:
                if bmsg not in existing_blocker_details:
                    existing_blocker_details.add(bmsg)
                    synthesized_blockers.append(_synthesize_blocker(nid, next_q_num, bmsg))
                    next_q_num += 1

        group_label = g.get("groupLabel") or (pf_note.get("section") if pf_note else "") or f"来源卡 {g_idx + 1}"
        processed_groups.append(
            {
                "index": g_idx,
                "sourceNoteId": nid,
                "groupLabel": group_label,
                "studySetTitle": (pf_note or {}).get("studySetTitle") or "",
                "section": (pf_note or {}).get("section") or "",
                "sourceAnchor": (pf_note or {}).get("sourceAnchor") or {},
                "preflightSummary": _build_preflight_summary(pf_note),
                "suspiciousChars": suspicious_list,
                "excerpts": excerpts_segmented,
                "extraContext": contexts_segmented,
                "coverage": cov_out,
                "cards": cards_out,
            }
        )

    all_blockers = user_blockers + synthesized_blockers
    decisions_out = {
        "blockers": all_blockers,
    }

    payload = {
        "title": draft.get("title") or "MarginNote 蒸馏候选评审",
        "scope": draft.get("scope") or "未指定范围",
        "promptVersion": str(draft.get("promptVersion") or "5"),
        "learningGoal": draft.get("learningGoal") or "",
        "readerLevel": draft.get("readerLevel") or "",
        "excludedBackground": draft.get("excludedBackground") or [],
        "revision": revision,
        "generatedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "typeCounts": type_counts,
        "totalCards": total_cards,
        "groups": processed_groups,
        "decisions": decisions_out,
        "unmatchedQuotes": unmatched_quotes,
        "mechanicIssues": mechanic_issues,
        "mechanicWarnings": mechanic_warnings,
    }

    receipt = {
        "ok": True,
        "revision": revision,
        "groupCount": len(processed_groups),
        "cardCount": total_cards,
        "typeCounts": type_counts,
        "unmatchedQuotes": unmatched_quotes,
        "mechanicIssues": mechanic_issues,
        "mechanicWarnings": mechanic_warnings,
        "blockerCount": len(all_blockers),
    }
    return payload, receipt


HTML_TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>__TITLE__ · 蒸馏评审 (v__REVISION__)</title>
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css" crossorigin="anonymous" />
  <script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js" crossorigin="anonymous"></script>
  <style>
    :root {
      --bg-canvas: #F7F5F0;
      --bg-card: #FFFFFF;
      --bg-muted: #F1EFE9;
      --border: #E4E0D8;
      --border-strong: #CEC7B8;
      --text-main: #1F2937;
      --text-sub: #57534E;
      --text-faint: #78716C;
      --brand: #15803D;
      --brand-soft: #ECFDF5;
      --warn: #B45309;
      --warn-soft: #FEF3C7;
      --danger: #B91C1C;
      --danger-soft: #FEF2F2;
      --shadow-sm: 0 1px 2px rgba(28, 25, 23, 0.05);
      --shadow-md: 0 6px 18px rgba(28, 25, 23, 0.08);
      --radius: 10px;
    }
    * { box-sizing: border-box; }
    html, body {
      margin: 0;
      padding: 0;
      background: var(--bg-canvas);
      color: var(--text-main);
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI", sans-serif;
      font-size: 14px;
      line-height: 1.6;
    }
    code, pre, textarea.code-input {
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }
    /* Sticky Top Header */
    .top-bar {
      position: sticky;
      top: 0;
      z-index: 40;
      background: rgba(255, 255, 255, 0.94);
      backdrop-filter: blur(8px);
      border-bottom: 1px solid var(--border);
      padding: 10px 20px;
      box-shadow: var(--shadow-sm);
    }
    .top-row {
      max-width: 1520px;
      margin: 0 auto;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }
    .title-group {
      display: flex;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 10px;
    }
    .title-group h1 {
      margin: 0;
      font-size: 17px;
      font-weight: 700;
      color: #111827;
    }
    .rev-badge {
      font-size: 11px;
      font-weight: 700;
      padding: 2px 7px;
      border-radius: 999px;
      background: #E0F2FE;
      color: #0369A1;
    }
    .meta-sub {
      font-size: 12px;
      color: var(--text-sub);
    }
    .toolbar {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
    }
    .btn {
      appearance: none;
      border: 1px solid var(--border-strong);
      background: #fff;
      color: var(--text-main);
      font-size: 12px;
      font-weight: 600;
      padding: 6px 11px;
      border-radius: 7px;
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .btn:hover { background: var(--bg-muted); }
    .btn.active {
      background: #1F2937;
      color: #fff;
      border-color: #1F2937;
    }
    .btn-primary {
      background: var(--brand);
      color: #fff;
      border-color: var(--brand);
    }
    .btn-primary:hover { background: #166534; }
    .preflight-strip {
      max-width: 1520px;
      margin: 8px auto 0;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
    }
    .pf-pill {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      font-size: 11px;
      padding: 2px 8px;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: var(--bg-muted);
      color: var(--text-sub);
    }
    .pf-pill.ok { background: var(--brand-soft); border-color: #A7F3D0; color: #065F46; }
    .pf-pill.warn { background: var(--warn-soft); border-color: #FDE68A; color: #92400E; }
    .pf-pill.block { background: var(--danger-soft); border-color: #FECACA; color: #991B1B; font-weight: 700; }
    .group-tabs {
      max-width: 1520px;
      margin: 8px auto 0;
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }
    .group-tab {
      border: 1px solid var(--border);
      background: var(--bg-muted);
      color: var(--text-sub);
      padding: 4px 10px;
      border-radius: 6px;
      font-size: 12px;
      cursor: pointer;
    }
    .group-tab.active {
      background: #111827;
      color: #fff;
      border-color: #111827;
      font-weight: 600;
    }
    .alert-banner {
      max-width: 1520px;
      margin: 10px auto 0;
      padding: 8px 12px;
      border-radius: 8px;
      font-size: 12px;
      border: 1px solid #FECACA;
      background: var(--danger-soft);
      color: #991B1B;
    }
    /* Main Workspace */
    .page-wrap {
      max-width: 1520px;
      margin: 16px auto 90px;
      padding: 0 20px;
    }
    .workspace {
      position: relative;
      display: grid;
      grid-template-columns: minmax(300px, 34%) 1fr;
      gap: 24px;
      align-items: start;
    }
    .col-headers-right {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 14px;
      margin-bottom: 10px;
    }
    .col-title {
      font-size: 12px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--text-sub);
      padding: 6px 10px;
      background: var(--bg-muted);
      border: 1px solid var(--border);
      border-radius: 7px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .source-pane {
      position: sticky;
      top: 112px;
      max-height: calc(100vh - 130px);
      overflow-y: auto;
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 14px;
      box-shadow: var(--shadow-sm);
      z-index: 2;
    }
    .excerpt-block {
      padding: 10px 12px;
      background: #FCFBF8;
      border: 1px solid var(--border);
      border-radius: 8px;
      margin-bottom: 10px;
      white-space: pre-wrap;
      word-break: break-word;
      font-size: 13.5px;
      line-height: 1.75;
    }
    .src-seg {
      border-radius: 3px;
      padding: 1px 0;
      transition: background-color 0.15s ease, opacity 0.15s ease, box-shadow 0.15s ease;
    }
    .src-seg.dimmed { opacity: 0.42; }
    .src-seg.cov-active {
      background: #FEF3C7;
      border-bottom: 2px dashed #D97706;
    }
    .src-seg.ocr-warn {
      background: #FEE2E2;
      border-bottom: 2px wavy #DC2626;
      cursor: help;
    }
    .src-pill {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      font-size: 10px;
      font-weight: 700;
      line-height: 1;
      padding: 2px 5px;
      margin: 0 3px 0 1px;
      border-radius: 4px;
      color: #fff;
      cursor: pointer;
      vertical-align: middle;
      user-select: none;
    }
    .src-pill.cov-pill {
      background: #D97706;
    }
    .extra-ctx {
      margin-top: 10px;
      border-top: 1px dashed var(--border);
      padding-top: 8px;
    }
    .extra-ctx summary {
      cursor: pointer;
      font-size: 12px;
      font-weight: 600;
      color: var(--text-sub);
    }
    /* Cards Workspace */
    .cards-pane {
      position: relative;
      z-index: 2;
    }
    .card-row {
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-left-width: 4px;
      border-radius: var(--radius);
      padding: 12px 14px;
      margin-bottom: 14px;
      box-shadow: var(--shadow-sm);
      transition: opacity 0.15s ease, box-shadow 0.15s ease, border-color 0.15s ease;
    }
    .card-row.focused {
      box-shadow: var(--shadow-md);
    }
    .card-row.dimmed { opacity: 0.55; }
    .card-row.dropped {
      opacity: 0.48;
      background: #FAFAF9;
    }
    .card-head {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 10px;
      padding-bottom: 8px;
      border-bottom: 1px solid var(--bg-muted);
    }
    .card-id-title {
      display: flex;
      align-items: center;
      gap: 7px;
      flex-wrap: wrap;
    }
    .card-badge {
      font-size: 11px;
      font-weight: 700;
      color: #fff;
      padding: 2px 7px;
      border-radius: 5px;
    }
    .type-badge {
      font-size: 11px;
      font-weight: 600;
      padding: 1px 6px;
      border-radius: 4px;
      background: var(--bg-muted);
      color: var(--text-sub);
      border: 1px solid var(--border);
    }
    .eval-badge {
      font-size: 11px;
      padding: 1px 6px;
      border-radius: 4px;
    }
    .eval-pass { background: var(--brand-soft); color: #065F46; }
    .eval-cond { background: var(--warn-soft); color: #92400E; }
    .eval-fail { background: var(--danger-soft); color: #991B1B; }
    .card-actions {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 5px;
    }
    .seg-btn {
      border: 1px solid var(--border-strong);
      background: #fff;
      color: var(--text-sub);
      font-size: 11px;
      font-weight: 600;
      padding: 3px 8px;
      border-radius: 5px;
      cursor: pointer;
    }
    .seg-btn.keep.active { background: #15803D; color: #fff; border-color: #15803D; }
    .seg-btn.revise.active { background: #B45309; color: #fff; border-color: #B45309; }
    .seg-btn.drop.active { background: #B91C1C; color: #fff; border-color: #B91C1C; }
    .card-cols {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 14px;
      align-items: stretch;
    }
    .panel-box {
      position: relative;
      background: #FCFCFA;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px 12px;
      font-size: 13.5px;
    }
    .anchor-dot {
      position: absolute;
      left: -6px;
      top: 18px;
      width: 10px;
      height: 10px;
      border-radius: 50%;
      border: 2px solid #fff;
      box-shadow: 0 0 0 1px rgba(0,0,0,0.15);
    }
    .panel-label {
      font-size: 11px;
      font-weight: 700;
      color: var(--text-faint);
      margin-bottom: 5px;
      display: flex;
      justify-content: space-between;
    }
    .md-render p { margin: 0 0 6px; }
    .md-render p:last-child { margin-bottom: 0; }
    .md-render ul, .md-render ol { margin: 4px 0; padding-left: 18px; }
    .md-render pre {
      background: #F3F4F6;
      padding: 7px 9px;
      border-radius: 6px;
      overflow-x: auto;
      font-size: 12px;
    }
    .md-render code {
      background: #F3F4F6;
      padding: 1px 4px;
      border-radius: 4px;
      font-size: 12px;
    }
    .core-bold {
      background: #FEF9C3;
      padding: 0 2px;
      border-radius: 3px;
      font-weight: 700;
    }
    /* Review Mask Mode */
    .cloze-mask {
      display: inline-block;
      background: #E0E7FF;
      color: transparent;
      text-shadow: 0 0 7px rgba(67, 56, 202, 0.55);
      border: 1px dashed #6366F1;
      border-radius: 4px;
      padding: 0 6px;
      cursor: pointer;
      user-select: none;
      transition: all 0.15s ease;
    }
    .cloze-mask.revealed {
      background: #DCFCE7;
      color: #166534;
      text-shadow: none;
      border: 1px solid #86EFAC;
      font-weight: 700;
    }
    .choice-q { font-weight: 600; margin-bottom: 8px; }
    .choice-ans-pill {
      display: inline-block;
      margin-left: 4px;
      padding: 0 7px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 700;
      background: #E0E7FF;
      color: #3730A3;
      border: 1px dashed #6366F1;
      cursor: pointer;
    }
    .choice-ans-pill.revealed {
      background: #DCFCE7;
      color: #166534;
      border: 1px solid #86EFAC;
    }
    .choice-opts { list-style: none; padding: 0; margin: 0; display: grid; gap: 5px; }
    .choice-opt {
      padding: 5px 8px;
      border-radius: 6px;
      border: 1px solid var(--border);
      background: #fff;
      font-size: 13px;
    }
    .choice-opt.is-correct.revealed {
      background: #ECFDF5;
      border-color: #6EE7B7;
      font-weight: 600;
    }
    .card-foot {
      margin-top: 8px;
      font-size: 12px;
      color: var(--text-sub);
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: 6px;
    }
    .edit-box, .remark-box {
      margin-top: 8px;
      padding: 9px;
      border-radius: 7px;
      background: var(--bg-muted);
      border: 1px solid var(--border);
    }
    textarea.code-input {
      width: 100%;
      min-height: 76px;
      padding: 7px;
      border: 1px solid var(--border-strong);
      border-radius: 6px;
      font-size: 12.5px;
      line-height: 1.5;
      resize: vertical;
      background: #fff;
    }
    .live-audit {
      margin-top: 5px;
      font-size: 11.5px;
      color: #991B1B;
    }
    /* SVG Connector Layer */
    #connector-svg {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      pointer-events: none;
      z-index: 5;
      overflow: visible;
    }
    /* Bottom Section */
    .bottom-section {
      margin-top: 28px;
      display: grid;
      gap: 18px;
    }
    .section-card {
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 16px 18px;
      box-shadow: var(--shadow-sm);
    }
    .section-card h2 {
      margin: 0 0 10px;
      font-size: 15px;
      font-weight: 700;
    }
    table.cov-table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
    }
    table.cov-table th, table.cov-table td {
      text-align: left;
      padding: 7px 9px;
      border-bottom: 1px solid var(--bg-muted);
      vertical-align: top;
    }
    table.cov-table th {
      font-size: 11px;
      text-transform: uppercase;
      color: var(--text-faint);
      border-bottom: 1px solid var(--border);
    }
    table.cov-table tr.cov-row { cursor: pointer; }
    table.cov-table tr.cov-row:hover { background: #FAFAF8; }
    table.cov-table tr.cov-row.active { background: #FEF3C7; }
    .disp-pill {
      display: inline-block;
      font-size: 11px;
      font-weight: 600;
      padding: 1px 6px;
      border-radius: 4px;
    }
    .disp-keep { background: var(--brand-soft); color: #065F46; }
    .disp-supplement { background: #E0F2FE; color: #0369A1; }
    .disp-exclude { background: var(--warn-soft); color: #92400E; }
    .q-block {
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 11px 13px;
      margin-bottom: 10px;
      background: #FCFBF9;
    }
    .q-block.blocker {
      border-color: #FECACA;
      background: #FEF2F2;
    }
    .q-title { font-weight: 700; margin-bottom: 6px; }
    .q-opts { display: grid; gap: 5px; margin: 6px 0; }
    .q-opt { display: flex; align-items: flex-start; gap: 6px; font-size: 13px; cursor: pointer; }
    .q-input {
      width: 100%;
      margin-top: 6px;
      padding: 6px 8px;
      border: 1px solid var(--border-strong);
      border-radius: 6px;
      font-size: 12.5px;
    }
    /* Sticky Bottom Action Bar */
    .bottom-bar {
      position: fixed;
      bottom: 0;
      left: 0;
      right: 0;
      z-index: 45;
      background: rgba(255, 255, 255, 0.96);
      backdrop-filter: blur(8px);
      border-top: 1px solid var(--border);
      padding: 10px 20px;
    }
    .bottom-bar-inner {
      max-width: 1520px;
      margin: 0 auto;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }
    .modal-backdrop {
      position: fixed;
      inset: 0;
      z-index: 60;
      background: rgba(17, 24, 39, 0.48);
      display: none;
      align-items: center;
      justify-content: center;
      padding: 20px;
    }
    .modal-backdrop.open { display: flex; }
    .modal-box {
      width: min(760px, 100%);
      background: #fff;
      border-radius: 10px;
      padding: 16px;
      box-shadow: var(--shadow-md);
    }
    .math-fallback {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      background: #F3F4F6;
      padding: 2px 5px;
      border-radius: 4px;
      font-size: 12.5px;
    }
    @media (max-width: 980px) {
      .workspace { grid-template-columns: 1fr; }
      .source-pane { position: static; max-height: 360px; }
      .card-cols, .col-headers-right { grid-template-columns: 1fr; }
      #connector-svg { display: none; }
    }
  </style>
</head>
<body>
  <header class="top-bar">
    <div class="top-row">
      <div class="title-group">
        <h1 id="hdr-title"></h1>
        <span class="rev-badge" id="hdr-rev"></span>
        <span class="meta-sub" id="hdr-meta"></span>
      </div>
      <div class="toolbar">
        <button class="btn" id="btn-toggle-highlights" type="button">高亮：全部</button>
        <button class="btn active" id="btn-toggle-mask" type="button">出题预览：复习遮罩态</button>
        <button class="btn" id="btn-toggle-pf-detail" type="button">预检详情</button>
        <button class="btn btn-primary" id="btn-copy-top" type="button">复制评审回复</button>
      </div>
    </div>
    <div class="preflight-strip" id="preflight-strip"></div>
    <div class="preflight-strip" id="preflight-detail" style="display:none; padding-top:6px;"></div>
    <div class="group-tabs" id="group-tabs"></div>
    <div class="alert-banner" id="global-alert" style="display:none;"></div>
  </header>

  <main class="page-wrap">
    <section class="workspace" id="workspace">
      <svg id="connector-svg"></svg>
      <aside class="source-pane" id="source-pane">
        <div class="col-title">
          <span>左栏 · 原文摘录</span>
          <span id="source-meta-tag" style="font-weight:500;"></span>
        </div>
        <div id="source-content" style="margin-top:10px;"></div>
      </aside>
      <div class="cards-pane" id="cards-pane">
        <div class="col-headers-right">
          <div class="col-title"><span>中栏 · 陈述性命题（脑图正文 / 闪卡背面）</span></div>
          <div class="col-title"><span>右栏 · 复习出题面（闪卡正面 / Cloze 预览）</span></div>
        </div>
        <div id="cards-list"></div>
      </div>
    </section>

    <section class="bottom-section">
      <div class="section-card" id="coverage-card">
        <h2>覆盖摘要与排除项（点击行定位原文或卡片）</h2>
        <div style="overflow-x:auto;">
          <table class="cov-table">
            <thead>
              <tr>
                <th>来源判断</th>
                <th>证据角色</th>
                <th>认知作用</th>
                <th>处理</th>
                <th>理由</th>
              </tr>
            </thead>
            <tbody id="coverage-tbody"></tbody>
          </table>
        </div>
        <div id="excluded-bg-wrap" style="margin-top:10px; font-size:12.5px; color:var(--text-sub);"></div>
      </div>

      <div class="section-card" id="decisions-card" style="display:none;">
        <h2>前置阻塞处理</h2>
        <div id="decisions-container"></div>
      </div>
    </section>
  </main>

  <div class="bottom-bar">
    <div class="bottom-bar-inner">
      <div id="bottom-status" style="font-size:12.5px; color:var(--text-sub);"></div>
      <div style="display:flex; gap:8px;">
        <button class="btn" id="btn-preview-reply" type="button">预览回执文本</button>
        <button class="btn btn-primary" id="btn-copy-bottom" type="button">复制评审回复</button>
      </div>
    </div>
  </div>

  <div class="modal-backdrop" id="reply-modal">
    <div class="modal-box">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
        <strong>评审回执文本（可直接复制粘贴回对话）</strong>
        <button class="btn" id="btn-close-modal" type="button">关闭</button>
      </div>
      <textarea id="reply-textarea" class="code-input" style="min-height:240px;" readonly></textarea>
      <div style="margin-top:8px; display:flex; justify-content:flex-end; gap:8px;">
        <button class="btn btn-primary" id="btn-modal-copy" type="button">复制全部</button>
      </div>
    </div>
  </div>

  <script id="review-payload" type="application/json">__PAYLOAD_JSON__</script>
  <script>
  (function () {
    "use strict";
    var PAYLOAD = JSON.parse(document.getElementById("review-payload").textContent);

    var state = {
      activeGroupIdx: 0,
      showAllHighlights: true,
      maskMode: true,
      showPreflightDetail: false,
      extraCtxOpenByGroup: {},
      hoveredCardId: null,
      pinnedCardId: null,
      pinnedCovId: null,
      cardStates: {},
      blockerChoices: {}
    };

    PAYLOAD.groups.forEach(function (g) {
      g.cards.forEach(function (c) {
        var key = g.index + "::" + c.id;
        state.cardStates[key] = {
          status: c.recommended ? "keep" : "drop",
          editing: false,
          edited: false,
          question: c.question || "",
          body: c.body || "",
          aiRemark: ""
        };
      });
    });

    (PAYLOAD.decisions.blockers || []).forEach(function (b) {
      state.blockerChoices[b.id] = b.recommended || (b.options && b.options[0]) || "";
    });

    function findByDataAttr(root, attr, val) {
      var els = (root || document).querySelectorAll("[" + attr + "]");
      for (var i = 0; i < els.length; i++) {
        if (els[i].getAttribute(attr) === val) return els[i];
      }
      return null;
    }

    function escHtml(s) {
      return String(s || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }

    function renderMathAndMarkdown(raw, opts) {
      opts = opts || {};
      var normalized = String(raw || "").replace(/\r\n?/g, "\n");
      var mathBlocks = [];
      var protectedText = normalized.replace(/\$\$([\s\S]+?)\$\$/g, function (_, expr) {
        var idx = mathBlocks.length;
        mathBlocks.push(expr);
        return "@@MATH_BLOCK_" + idx + "@@";
      });

      var codeSpans = [];
      protectedText = protectedText.replace(/`([^`\n]+)`/g, function (_, code) {
        var idx = codeSpans.length;
        codeSpans.push(code);
        return "@@CODE_SPAN_" + idx + "@@";
      });

      var htmlStr = escHtml(protectedText);
      if (opts.clozeMask) {
        htmlStr = htmlStr.replace(/\*\*([^*\n]+)\*\*/g, function (_, inner) {
          var cls = opts.maskActive ? "cloze-mask" : "cloze-mask revealed";
          return '<span class="' + cls + '" data-action="toggle-cloze">' + inner + "</span>";
        });
      } else {
        htmlStr = htmlStr.replace(/\*\*([^*\n]+)\*\*/g, '<span class="core-bold">$1</span>');
      }
      htmlStr = htmlStr.replace(/\*([^*\n]+)\*/g, "<em>$1</em>");

      var out;
      if (opts.inline) {
        out = htmlStr.replace(/\n/g, "<br/>");
      } else {
        var paras = htmlStr.split(/\n\s*\n/).map(function (p) {
          return "<p>" + p.replace(/\n/g, "<br/>") + "</p>";
        });
        out = paras.join("");
      }

      out = out.replace(/@@CODE_SPAN_(\d+)@@/g, function (_, idxStr) {
        return "<code>" + escHtml(codeSpans[Number(idxStr)] || "") + "</code>";
      });
      out = out.replace(/@@MATH_BLOCK_(\d+)@@/g, function (_, idxStr) {
        var expr = mathBlocks[Number(idxStr)] || "";
        return '<span class="math-slot" data-tex="' + escHtml(expr) + '"><span class="math-fallback">$$' + escHtml(expr) + "$$</span></span>";
      });
      return out;
    }

    function hydrateKatex(root) {
      if (!window.katex || typeof window.katex.render !== "function") return;
      var slots = (root || document).querySelectorAll(".math-slot[data-tex]");
      slots.forEach(function (el) {
        var tex = el.getAttribute("data-tex") || "";
        try {
          window.katex.render(tex, el, { throwOnError: false, displayMode: false });
        } catch (e) {}
      });
    }

    function auditCardClient(card, cstate) {
      var issues = [];
      var body = (cstate.body || "").replace(/\r\n?/g, "\n").trim();
      var q = (cstate.question || "").replace(/\r\n?/g, "\n").trim();
      if (!body) issues.push("背面正文不能为空");
      if (/^#\s/m.test(body) || /^#\s/m.test(q)) issues.push("不能包含 # 标题行");
      if (/(?:^|\n)\s*(?:正面|背面)\s*[：:]/.test(body) || /(?:^|\n)\s*(?:正面|背面)\s*[：:]/.test(q)) {
        issues.push("存在模板标签残留（正面：/背面：）");
      }
      if (/\\\(|\\\)/.test(body) || /\\\(|\\\)/.test(q)) issues.push("请使用 $$...$$ 替代 \\(...\\)");
      if (/\{\{c\d+::/.test(body) || /\{\{c\d+::/.test(q)) issues.push("禁止使用 {{c1::}} 语法");
      if (card.type === "choice" && q) {
        var qLines = q.split(/\n/).map(function (ln) { return ln.trim(); }).filter(Boolean);
        var header = qLines[0] || "";
        var hm = header.match(/^Q:\s*.+（\*\*([A-D](?:,[A-D])*)\*\*）$/);
        if (!hm) {
          issues.push("Choice 首行需符合 Q: 题干（**B**）");
        } else {
          var answers = hm[1].split(",");
          var foundOpts = {};
          qLines.slice(1).forEach(function (ln) {
            if (/^\s*解析\s*[：:]/.test(ln)) {
              issues.push("Choice 正面严禁包含 解析：");
              return;
            }
            if (/^\s*Answer\s*[：:]/i.test(ln)) {
              issues.push("Choice 正面不能包含独立 Answer: 行");
              return;
            }
            var om = ln.match(/^([A-D])\.\s+(.+)$/);
            if (!om) return;
            var letter = om[1], otext = om[2].trim();
            if (!otext) issues.push("选项 " + letter + " 不能为空");
            if (/[✓✔]|\[[xX]\]/.test(otext)) issues.push("选项 " + letter + " 不能包含勾选标记");
            if (foundOpts[letter]) issues.push("存在重复选项 " + letter);
            foundOpts[letter] = otext;
          });
          if (Object.keys(foundOpts).sort().join(",") !== "A,B,C,D") {
            issues.push("Choice 正面必须包含 A, B, C, D 四个选项");
          }
          var uniqueAns = {};
          answers.forEach(function (a) {
            if (uniqueAns[a] || !foundOpts[a]) {
              issues.push("题干标示答案重复或引用了不存在的选项");
            }
            uniqueAns[a] = true;
          });
        }
        var bodyLines = body.split(/\n/).map(function (ln) { return ln.trim(); }).filter(Boolean);
        if (body.indexOf("Q:") === 0 || bodyLines.some(function (ln) { return /^([A-D])\.\s+/.test(ln); })) {
          issues.push("Choice 背面须为陈述性命题，不能重复 Q: 或选项");
        }
      }
      if (card.type !== "cloze" && body && !/\*\*[^*\n]+\*\*/.test(body)) {
        issues.push("背面缺少 **核心信息** 加粗标记");
      }
      if (card.type === "cloze" && body && !/\*\*[^*\n]+\*\*/.test(body)) {
        issues.push("Cloze 缺少 **挖空** 标记");
      }
      return issues;
    }

    function activeGroup() {
      return PAYLOAD.groups[state.activeGroupIdx] || PAYLOAD.groups[0];
    }

    function renderHeader() {
      document.getElementById("hdr-title").textContent = PAYLOAD.title;
      document.getElementById("hdr-rev").textContent = "v" + PAYLOAD.revision;
      var tc = PAYLOAD.typeCounts || {};
      document.getElementById("hdr-meta").textContent =
        PAYLOAD.scope + " · 共 " + PAYLOAD.totalCards + " 张（QA " + (tc.qa || 0) + " / Choice " + (tc.choice || 0) + " / Cloze " + (tc.cloze || 0) + "）";

      var btnHl = document.getElementById("btn-toggle-highlights");
      btnHl.textContent = state.showAllHighlights ? "高亮：全部" : "高亮：仅当前";
      btnHl.classList.toggle("active", state.showAllHighlights);

      var btnMask = document.getElementById("btn-toggle-mask");
      btnMask.textContent = state.maskMode ? "出题预览：复习遮罩态" : "出题预览：明文态";
      btnMask.classList.toggle("active", state.maskMode);

      var g = activeGroup();
      var strip = document.getElementById("preflight-strip");
      var detail = document.getElementById("preflight-detail");
      strip.innerHTML = "";
      detail.innerHTML = "";
      (g.preflightSummary.items || []).forEach(function (it) {
        var icon = it.status === "ok" ? "✓" : (it.status === "block" ? "✕" : (it.status === "warn" ? "!" : "?"));
        var pill = document.createElement("span");
        pill.className = "pf-pill " + it.status;
        pill.textContent = icon + " " + it.label;
        pill.title = it.detail;
        strip.appendChild(pill);

        var dpill = document.createElement("span");
        dpill.className = "pf-pill " + it.status;
        dpill.textContent = it.label + "：" + it.detail;
        detail.appendChild(dpill);
      });
      detail.style.display = state.showPreflightDetail ? "flex" : "none";

      var tabs = document.getElementById("group-tabs");
      tabs.innerHTML = "";
      if (PAYLOAD.groups.length > 1) {
        PAYLOAD.groups.forEach(function (grp, idx) {
          var b = document.createElement("button");
          b.type = "button";
          b.className = "group-tab" + (idx === state.activeGroupIdx ? " active" : "");
          b.textContent = (idx + 1) + ". " + grp.groupLabel + " (" + grp.cards.length + "卡)";
          b.addEventListener("click", function () {
            state.activeGroupIdx = idx;
            state.hoveredCardId = null;
            state.pinnedCardId = null;
            state.pinnedCovId = null;
            renderAll();
          });
          tabs.appendChild(b);
        });
      }

      var alertEl = document.getElementById("global-alert");
      var msgs = [];
      if ((PAYLOAD.unmatchedQuotes || []).length > 0) {
        msgs.push("存在 " + PAYLOAD.unmatchedQuotes.length + " 处原文引用未精确匹配");
      }
      if ((PAYLOAD.mechanicIssues || []).length > 0) {
        msgs.push("机械预检发现 " + PAYLOAD.mechanicIssues.length + " 项格式问题");
      }
      if ((PAYLOAD.decisions.blockers || []).length > 0) {
        msgs.push("存在 " + PAYLOAD.decisions.blockers.length + " 项前置阻塞需在底部确认");
      }
      if (msgs.length > 0) {
        alertEl.style.display = "block";
        alertEl.textContent = "提醒：" + msgs.join("；") + "。";
      } else {
        alertEl.style.display = "none";
      }
    }

    function renderSourceSegments(segments, cardMap) {
      var activeId = state.pinnedCardId || state.hoveredCardId;
      return segments.map(function (seg) {
        var htmlPart = "";
        (seg.startCardIds || []).forEach(function (cid) {
          var card = cardMap[cid];
          if (!card) return;
          htmlPart += '<span class="src-pill" data-card-pill="' + escHtml(cid) + '" style="background:' + card.color.accent + ';">' + escHtml(cid) + "</span>";
        });
        (seg.startCovIds || []).forEach(function (covId) {
          if (state.pinnedCovId === covId) {
            htmlPart += '<span class="src-pill cov-pill">排除/补充</span>';
          }
        });

        var cls = ["src-seg"];
        var styleStr = "";
        var segCards = seg.cardIds || [];
        var hasCov = (seg.covIds || []).indexOf(state.pinnedCovId) !== -1;

        if (seg.isOcr) {
          cls.push("ocr-warn");
        } else if (hasCov) {
          cls.push("cov-active");
        } else if (segCards.length > 0) {
          var chosenId = (activeId && segCards.indexOf(activeId) !== -1) ? activeId : segCards[0];
          var cObj = cardMap[chosenId];
          var shouldShow = state.showAllHighlights || (activeId && segCards.indexOf(activeId) !== -1);
          if (shouldShow && cObj) {
            styleStr = "background:" + cObj.color.bg + ";";
            if (activeId && segCards.indexOf(activeId) !== -1) {
              styleStr += "box-shadow: inset 0 -2px 0 " + cObj.color.accent + ";";
            }
          }
          if (activeId && segCards.indexOf(activeId) === -1) {
            cls.push("dimmed");
          }
        } else if (activeId) {
          cls.push("dimmed");
        }

        var attrs = 'class="' + cls.join(" ") + '"';
        if (styleStr) attrs += ' style="' + styleStr + '"';
        if (segCards.length > 0) attrs += ' data-cards="' + escHtml(segCards.join(",")) + '"';
        if (seg.isOcr) attrs += ' title="疑似 OCR / PDF 编码误识字符，请核对页面图片"';
        return htmlPart + "<span " + attrs + ">" + escHtml(seg.text) + "</span>";
      }).join("");
    }

    function renderSourcePane() {
      var g = activeGroup();
      var anchor = g.sourceAnchor || {};
      document.getElementById("source-meta-tag").textContent =
        (g.sourceNoteId || "") + (anchor.page ? " · p." + anchor.page : "");

      var cardMap = {};
      g.cards.forEach(function (c) { cardMap[c.id] = c; });

      var out = "";
      (g.excerpts || []).forEach(function (ex) {
        out += '<div class="excerpt-block" data-excerpt-idx="' + ex.index + '">' +
          renderSourceSegments(ex.segments || [], cardMap) + "</div>";
      });

      if ((g.extraContext || []).length > 0) {
        var openAttr = state.extraCtxOpenByGroup[g.index] ? " open" : "";
        out += '<details class="extra-ctx"' + openAttr + '><summary>查看辅助上下文（' + g.extraContext.length + " 段）</summary>";
        g.extraContext.forEach(function (ctx) {
          out += '<div class="excerpt-block" style="margin-top:8px;"><div style="font-size:11px;font-weight:700;color:var(--text-faint);margin-bottom:4px;">[' +
            escHtml(ctx.role) + "] " + escHtml(ctx.label) + "</div>" +
            renderSourceSegments(ctx.segments || [], cardMap) + "</div>";
        });
        out += "</details>";
      }

      var pane = document.getElementById("source-pane");
      var prevScrollTop = pane ? pane.scrollTop : 0;
      var container = document.getElementById("source-content");
      container.innerHTML = out || '<div class="excerpt-block">（无原文摘录）</div>';
      var detailsEl = container.querySelector(".extra-ctx");
      if (detailsEl) {
        detailsEl.addEventListener("toggle", function () {
          state.extraCtxOpenByGroup[g.index] = detailsEl.open;
        });
      }
      if (pane) pane.scrollTop = prevScrollTop;
    }

    function renderFrontPreview(card, cstate) {
      var qText = (cstate.question || "").replace(/\r\n?/g, "\n").trim();
      var bText = (cstate.body || "").replace(/\r\n?/g, "\n").trim();
      if (card.type === "choice" && qText) {
        var lines = qText.split(/\n/).map(function (l) { return l.trim(); }).filter(Boolean);
        var header = lines[0] || "";
        var ansLetters = [];
        var m = header.match(/（\*\*([A-D](?:,[A-D])*)\*\*）$/);
        var qStem = header;
        if (m) {
          ansLetters = m[1].split(",");
          qStem = header.slice(0, m.index);
        }
        var ansHtml = ansLetters.length
          ? '<span class="choice-ans-pill' + (state.maskMode ? "" : " revealed") + '" data-action="toggle-choice-ans" data-ans="' + escHtml(ansLetters.join(",")) + '">' +
            (state.maskMode ? "答案：点击揭晓" : "答案：" + escHtml(ansLetters.join(","))) + "</span>"
          : "";
        var optsHtml = lines.slice(1).map(function (ln) {
          var om = ln.match(/^([A-D])\.\s+(.+)$/);
          if (!om) return "<div>" + renderMathAndMarkdown(ln, { inline: true }) + "</div>";
          var isCorr = ansLetters.indexOf(om[1]) !== -1;
          var cls = "choice-opt" + (isCorr ? " is-correct" : "") + (!state.maskMode ? " revealed" : "");
          return '<li class="' + cls + '"><strong>' + escHtml(om[1]) + ".</strong> " + renderMathAndMarkdown(om[2], { inline: true }) + "</li>";
        }).join("");
        return '<div class="choice-q">' + renderMathAndMarkdown(qStem, { inline: true }) + ansHtml + '</div><ul class="choice-opts">' + optsHtml + "</ul>";
      }
      if (card.type === "qa" && qText) {
        return '<div class="md-render">' + renderMathAndMarkdown(qText) + "</div>";
      }
      if (card.type === "cloze") {
        return '<div class="md-render">' + renderMathAndMarkdown(bText, { clozeMask: true, maskActive: state.maskMode }) + "</div>";
      }
      return '<div class="md-render">' + renderMathAndMarkdown(bText) + "</div>";
    }

    function renderCardsPane() {
      var g = activeGroup();
      var activeId = state.pinnedCardId || state.hoveredCardId;
      var listEl = document.getElementById("cards-list");
      listEl.innerHTML = "";

      g.cards.forEach(function (card) {
        var key = g.index + "::" + card.id;
        var cs = state.cardStates[key];
        var evalCls = card.evaluation.status === "通过" ? "eval-pass" : (card.evaluation.status === "条件通过" ? "eval-cond" : "eval-fail");
        var typeLabel = card.type === "qa" ? "QA · 正背面分离" : (card.type === "choice" ? "Choice · 正背面分离" : "Cloze · 语境挖空");
        var liveIssues = auditCardClient(card, cs);
        var unmatchedCnt = (card.sources || []).filter(function (s) { return s.matched === false; }).length;

        var row = document.createElement("article");
        row.className = "card-row" +
          (activeId === card.id ? " focused" : "") +
          (activeId && activeId !== card.id ? " dimmed" : "") +
          (cs.status === "drop" ? " dropped" : "");
        row.style.borderLeftColor = card.color.accent;
        row.setAttribute("data-card-id", card.id);

        var htmlStr =
          '<div class="card-head">' +
            '<div class="card-id-title">' +
              '<span class="card-badge" style="background:' + card.color.accent + ';">候选 ' + escHtml(card.id) + "</span>" +
              "<strong>" + escHtml(card.title) + "</strong>" +
              '<span class="type-badge">' + escHtml(typeLabel) + "</span>" +
              '<span class="eval-badge ' + evalCls + '">' + escHtml(card.evaluation.status) + "</span>" +
              (cs.edited ? '<span class="type-badge" style="background:#DBEAFE;color:#1E40AF;">已编辑</span>' : "") +
              (unmatchedCnt > 0 ? '<span class="eval-badge eval-fail">引用待核对(' + unmatchedCnt + ")</span>" : "") +
            "</div>" +
            '<div class="card-actions">' +
              '<button type="button" class="seg-btn keep' + (cs.status === "keep" ? " active" : "") + '" data-act="keep">保留</button>' +
              '<button type="button" class="seg-btn revise' + (cs.status === "revise" ? " active" : "") + '" data-act="revise">需AI改写</button>' +
              '<button type="button" class="seg-btn drop' + (cs.status === "drop" ? " active" : "") + '" data-act="drop">舍弃</button>' +
              '<button type="button" class="seg-btn" data-act="toggle-edit">' + (cs.editing ? "完成编辑" : "编辑源码") + "</button>" +
            "</div>" +
          "</div>" +
          '<div class="card-cols">' +
            '<div class="panel-box" data-prop-box="' + escHtml(card.id) + '">' +
              '<span class="anchor-dot" data-anchor-dot="' + escHtml(card.id) + '" style="background:' + card.color.accent + ';"></span>' +
              '<div class="panel-label"><span>陈述性命题（脑图正文 / 闪卡背面）</span></div>' +
              '<div class="md-render" data-body-preview="1">' + renderMathAndMarkdown(cs.body) + "</div>" +
            "</div>" +
            '<div class="panel-box">' +
              '<div class="panel-label"><span>' + (card.type === "cloze" ? "复习挖空预览（点按显隐）" : "复习出题面（闪卡正面）") + "</span></div>" +
              '<div data-front-preview="1">' + renderFrontPreview(card, cs) + "</div>" +
            "</div>" +
          "</div>" +
          '<div class="card-foot">' +
            "<span>评估：" + escHtml(card.evaluation.reason || "—") + "</span>" +
          "</div>" +
          '<div class="live-audit" data-live-audit="1" style="' + (liveIssues.length > 0 ? "" : "display:none;") + '">' +
            (liveIssues.length > 0 ? "格式提醒：" + escHtml(liveIssues.join("；")) : "") +
          "</div>";

        if (cs.editing) {
          htmlStr += '<div class="edit-box">';
          if (card.type !== "cloze") {
            htmlStr += '<div style="font-size:11px;font-weight:700;margin-bottom:4px;">闪卡正面（question）：</div>' +
              '<textarea class="code-input" data-edit="question">' + escHtml(cs.question) + "</textarea>";
          }
          htmlStr += '<div style="font-size:11px;font-weight:700;margin:6px 0 4px;">脑图正文 / 闪卡背面（body）：</div>' +
            '<textarea class="code-input" data-edit="body">' + escHtml(cs.body) + "</textarea>";
          htmlStr += "</div>";
        }

        if (cs.status === "revise") {
          htmlStr += '<div class="remark-box">' +
            '<div style="font-size:11px;font-weight:700;margin-bottom:4px;color:#92400E;">AI 改写意见（将触发修订版 HTML 二审）：</div>' +
            '<textarea class="code-input" style="min-height:52px;" data-edit="remark" placeholder="例如：请拆分边界条件，或调整干扰项 B/C 的区分度…">' + escHtml(cs.aiRemark) + "</textarea>" +
            "</div>";
        }

        row.innerHTML = htmlStr;

        row.addEventListener("mouseenter", function () {
          state.hoveredCardId = card.id;
          applyFocusVisuals();
        });
        row.addEventListener("mouseleave", function () {
          if (state.hoveredCardId === card.id) {
            state.hoveredCardId = null;
            applyFocusVisuals();
          }
        });
        row.addEventListener("click", function (ev) {
          if (ev.target.closest("button, textarea, input, label, [data-action]")) return;
          state.pinnedCardId = (state.pinnedCardId === card.id) ? null : card.id;
          state.pinnedCovId = null;
          renderSourcePane();
          applyFocusVisuals();
          if (state.pinnedCardId) scrollSourceToCard(card.id);
        });

        row.querySelectorAll("[data-act]").forEach(function (btn) {
          btn.addEventListener("click", function (ev) {
            ev.stopPropagation();
            var act = btn.getAttribute("data-act");
            if (act === "keep" || act === "revise" || act === "drop") {
              cs.status = act;
              renderCardsPane();
              renderBottomStatus();
              scheduleConnectors();
            } else if (act === "toggle-edit") {
              cs.editing = !cs.editing;
              renderCardsPane();
              scheduleConnectors();
            }
          });
        });

        row.querySelectorAll("[data-edit]").forEach(function (ta) {
          ta.addEventListener("input", function () {
            var field = ta.getAttribute("data-edit");
            if (field === "question") { cs.question = ta.value; }
            if (field === "body") { cs.body = ta.value; }
            if (field === "remark") { cs.aiRemark = ta.value; }
            cs.edited = (cs.question !== (card.question || "") || cs.body !== (card.body || ""));

            var bodyPrev = row.querySelector("[data-body-preview]");
            if (bodyPrev) bodyPrev.innerHTML = renderMathAndMarkdown(cs.body);
            var frontPrev = row.querySelector("[data-front-preview]");
            if (frontPrev) frontPrev.innerHTML = renderFrontPreview(card, cs);
            var auditEl = row.querySelector("[data-live-audit]");
            if (auditEl) {
              var newIssues = auditCardClient(card, cs);
              auditEl.style.display = newIssues.length > 0 ? "block" : "none";
              auditEl.textContent = newIssues.length > 0 ? ("格式提醒：" + newIssues.join("；")) : "";
            }
            hydrateKatex(row);
            renderBottomStatus();
            scheduleConnectors();
          });
        });

        listEl.appendChild(row);
      });

      hydrateKatex(listEl);
      scheduleConnectors();
    }

    function renderCoverageAndDecisions() {
      var g = activeGroup();
      var tbody = document.getElementById("coverage-tbody");
      tbody.innerHTML = "";

      (g.coverage || []).forEach(function (cov) {
        var tr = document.createElement("tr");
        tr.className = "cov-row" + (state.pinnedCovId === cov.id ? " active" : "");
        tr.setAttribute("data-cov-id", cov.id);
        var dispCls = cov.disposition === "keep" ? "disp-keep" : (cov.disposition === "supplement" ? "disp-supplement" : "disp-exclude");
        var dispLabel = cov.disposition === "keep" ? ("保留 → " + (cov.targetCardIds || []).join(", ")) : (cov.disposition === "supplement" ? "补充" : "排除");
        tr.innerHTML =
          "<td>" + escHtml(cov.judgement) + "</td>" +
          "<td>" + escHtml(cov.evidenceRole) + "</td>" +
          "<td>" + escHtml(cov.cognitiveRole) + "</td>" +
          '<td><span class="disp-pill ' + dispCls + '">' + escHtml(dispLabel) + "</span></td>" +
          "<td>" + escHtml(cov.reason) + "</td>";
        tr.addEventListener("click", function () {
          if (cov.disposition === "keep" && (cov.targetCardIds || []).length > 0) {
            var cid = cov.targetCardIds[0];
            state.pinnedCardId = cid;
            state.pinnedCovId = null;
            tbody.querySelectorAll("tr.cov-row").forEach(function (r) { r.classList.remove("active"); });
            applyFocusVisuals();
            var targetRow = findByDataAttr(document, "data-card-id", cid);
            if (targetRow) targetRow.scrollIntoView({ behavior: "smooth", block: "center" });
            scrollSourceToCard(cid);
          } else {
            state.pinnedCardId = null;
            state.pinnedCovId = (state.pinnedCovId === cov.id) ? null : cov.id;
            tbody.querySelectorAll("tr.cov-row").forEach(function (r) {
              r.classList.toggle("active", r.getAttribute("data-cov-id") === state.pinnedCovId);
            });
            applyFocusVisuals();
            if (state.pinnedCovId) {
              var covEl = document.querySelector(".src-seg.cov-active");
              if (covEl) covEl.scrollIntoView({ behavior: "smooth", block: "center" });
            }
          }
        });
        tbody.appendChild(tr);
      });

      var bgWrap = document.getElementById("excluded-bg-wrap");
      var bgs = PAYLOAD.excludedBackground || [];
      bgWrap.innerHTML = bgs.length
        ? "<strong>明确排除的背景项：</strong>" + bgs.map(escHtml).join("；")
        : "";

      var decCard = document.getElementById("decisions-card");
      var decEl = document.getElementById("decisions-container");
      var blockers = (PAYLOAD.decisions && PAYLOAD.decisions.blockers) || [];
      if (blockers.length === 0) {
        if (decCard) decCard.style.display = "none";
        decEl.innerHTML = "";
        return;
      }

      if (decCard) decCard.style.display = "";
      var htmlDec = "";
      blockers.forEach(function (b) {
        htmlDec += '<div class="q-block blocker"><div class="q-title">' + escHtml(b.id) + " · " + escHtml(b.title) +
          (b.sourceNoteId ? ' <span style="font-weight:400;font-size:12px;">(' + escHtml(b.sourceNoteId) + ")</span>" : "") + "</div>" +
          '<div style="font-size:12.5px;margin-bottom:6px;">' + escHtml(b.detail) + '</div><div class="q-opts">';
        (b.options || []).forEach(function (opt) {
          var chk = state.blockerChoices[b.id] === opt ? " checked" : "";
          htmlDec += '<label class="q-opt"><input type="radio" name="blk-' + escHtml(b.id) + '" value="' + escHtml(opt) + '"' + chk + " /><span>" + escHtml(opt) + "</span></label>";
        });
        htmlDec += "</div></div>";
      });

      decEl.innerHTML = htmlDec;
      blockers.forEach(function (b) {
        decEl.querySelectorAll('input[type="radio"]').forEach(function (r) {
          if (r.name !== "blk-" + b.id) return;
          r.addEventListener("change", function () { state.blockerChoices[b.id] = r.value; renderBottomStatus(); });
        });
      });
    }

    function applyFocusVisuals() {
      var activeId = state.pinnedCardId || state.hoveredCardId;
      document.querySelectorAll(".card-row").forEach(function (row) {
        var cid = row.getAttribute("data-card-id");
        row.classList.toggle("focused", activeId === cid);
        row.classList.toggle("dimmed", Boolean(activeId && activeId !== cid));
      });
      renderSourcePane();
      scheduleConnectors();
    }

    function scrollSourceToCard(cardId) {
      var pane = document.getElementById("source-pane");
      var target = findByDataAttr(pane, "data-card-pill", cardId) ||
        Array.from(pane.querySelectorAll(".src-seg[data-cards]")).find(function (el) {
          return (el.getAttribute("data-cards") || "").split(",").indexOf(cardId) !== -1;
        });
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "center" });
      }
    }

    var rafId = 0;
    function scheduleConnectors() {
      if (rafId) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(drawConnectors);
    }

    function drawConnectors() {
      rafId = 0;
      var svg = document.getElementById("connector-svg");
      var ws = document.getElementById("workspace");
      if (!svg || !ws || window.innerWidth <= 980) {
        if (svg) svg.innerHTML = "";
        return;
      }
      var wsRect = ws.getBoundingClientRect();
      var activeId = state.pinnedCardId || state.hoveredCardId;
      if (!activeId) {
        svg.innerHTML = "";
        return;
      }
      var g = activeGroup();
      var card = g.cards.find(function (c) { return c.id === activeId; });
      var dot = findByDataAttr(document, "data-anchor-dot", activeId);
      if (!card || !dot) {
        svg.innerHTML = "";
        return;
      }
      var dotRect = dot.getBoundingClientRect();
      var x2 = dotRect.left + dotRect.width / 2 - wsRect.left;
      var y2 = dotRect.top + dotRect.height / 2 - wsRect.top;

      var sourcePane = document.getElementById("source-pane");
      var paneRect = sourcePane.getBoundingClientRect();
      var segs = Array.from(sourcePane.querySelectorAll(".src-seg[data-cards]")).filter(function (el) {
        return (el.getAttribute("data-cards") || "").split(",").indexOf(activeId) !== -1;
      });
      if (segs.length === 0) {
        svg.innerHTML = "";
        return;
      }

      var paths = "";
      var drawnAnchors = [];
      segs.forEach(function (el) {
        var r = el.getBoundingClientRect();
        if (r.bottom < paneRect.top || r.top > paneRect.bottom) return;
        var y1 = Math.max(paneRect.top + 8, Math.min(paneRect.bottom - 8, r.top + r.height / 2)) - wsRect.top;
        if (drawnAnchors.some(function (py) { return Math.abs(py - y1) < 12; })) return;
        drawnAnchors.push(y1);
        var x1 = paneRect.right - 2 - wsRect.left;
        var dx = Math.max(28, (x2 - x1) * 0.45);
        var d = "M " + x1.toFixed(1) + " " + y1.toFixed(1) +
          " C " + (x1 + dx).toFixed(1) + " " + y1.toFixed(1) + ", " +
          (x2 - dx).toFixed(1) + " " + y2.toFixed(1) + ", " +
          x2.toFixed(1) + " " + y2.toFixed(1);
        paths += '<circle cx="' + x1.toFixed(1) + '" cy="' + y1.toFixed(1) + '" r="3.5" fill="' + card.color.accent + '" />';
        paths += '<path d="' + d + '" fill="none" stroke="' + card.color.accent + '" stroke-width="2" stroke-opacity="0.82" />';
      });
      svg.innerHTML = paths;
    }

    function buildReplyText() {
      var needsAi = false;
      var hasInlineEdits = false;
      var hasSelectionChange = false;

      PAYLOAD.groups.forEach(function (g) {
        g.cards.forEach(function (c) {
          var cs = state.cardStates[g.index + "::" + c.id];
          if (cs.status === "revise") needsAi = true;
          if (cs.edited && cs.status !== "drop") hasInlineEdits = true;
          var defStatus = c.recommended ? "keep" : "drop";
          if (cs.status !== defStatus) hasSelectionChange = true;
        });
      });

      var blockerChanged = (PAYLOAD.decisions.blockers || []).some(function (b) {
        return state.blockerChoices[b.id] !== b.recommended;
      });

      if (!needsAi && !hasInlineEdits && !hasSelectionChange && !blockerChanged) {
        return "采用默认";
      }

      var lines = [];
      if (needsAi) {
        lines.push("## 评审回执（需 AI 修订并重新生成 HTML）");
      } else {
        lines.push("## 评审回执（定稿，可直接校验写入）");
      }
      lines.push("");

      PAYLOAD.groups.forEach(function (g) {
        var keeps = [];
        var drops = [];
        var revises = [];
        var editedBlocks = [];
        g.cards.forEach(function (c) {
          var cs = state.cardStates[g.index + "::" + c.id];
          if (cs.status === "keep") keeps.push(c.id);
          if (cs.status === "drop") drops.push(c.id);
          if (cs.status === "revise") revises.push(c.id + "：" + (cs.aiRemark.trim() || "请按评估建议改写"));
          if (cs.edited && cs.status !== "drop") {
            var block = ["### 候选 " + c.id + "（人工定稿）"];
            if (c.type !== "cloze" && cs.question.trim()) {
              block.push("question:");
              block.push("```text\n" + cs.question.trim() + "\n```");
            }
            block.push("body:");
            block.push("```text\n" + cs.body.trim() + "\n```");
            editedBlocks.push(block.join("\n"));
          }
        });
        lines.push("- **来源卡**：`" + (g.sourceNoteId || g.groupLabel) + "`");
        lines.push("  - 保留：" + (keeps.length ? keeps.join(", ") : "无"));
        if (drops.length) lines.push("  - 舍弃：" + drops.join(", "));
        if (revises.length) lines.push("  - 需 AI 改写：\n    - " + revises.join("\n    - "));
        if (editedBlocks.length) {
          lines.push("");
          lines.push(editedBlocks.join("\n\n"));
        }
      });

      if ((PAYLOAD.decisions.blockers || []).length > 0) {
        lines.push("");
        lines.push("### 阻塞项决议");
        PAYLOAD.decisions.blockers.forEach(function (b) {
          lines.push("- **" + b.id + "（" + b.title + "）**：" + (state.blockerChoices[b.id] || b.recommended));
        });
      }

      return lines.join("\n");
    }

    function renderBottomStatus() {
      var keepCnt = 0, revCnt = 0, dropCnt = 0, invalidKeepCnt = 0;
      PAYLOAD.groups.forEach(function (g) {
        g.cards.forEach(function (c) {
          var cs = state.cardStates[g.index + "::" + c.id];
          var st = cs.status;
          if (st === "keep") {
            keepCnt++;
            if (auditCardClient(c, cs).length > 0) invalidKeepCnt++;
          } else if (st === "revise") {
            revCnt++;
          } else {
            dropCnt++;
          }
        });
      });
      var modeText;
      if (revCnt > 0) {
        modeText = "将生成修订版 HTML 二审";
      } else if (keepCnt === 0) {
        modeText = "全部舍弃，不写入卡片";
      } else if (invalidKeepCnt > 0) {
        modeText = "存在 " + invalidKeepCnt + " 张保留卡有格式提醒，请修正后写入";
      } else {
        modeText = "可直接校验并写入";
      }
      document.getElementById("bottom-status").textContent =
        "本轮没有写入卡片 · 当前选择：保留 " + keepCnt + " / 需AI改写 " + revCnt + " / 舍弃 " + dropCnt + "（" + modeText + "）";
    }

    function copyTextWithFallback(text) {
      function showSuccess(btn) {
        if (!btn) return;
        var orig = btn.textContent;
        btn.textContent = "已复制 ✓";
        setTimeout(function () { btn.textContent = orig; }, 1600);
      }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () {
          showSuccess(document.getElementById("btn-copy-top"));
          showSuccess(document.getElementById("btn-copy-bottom"));
        }).catch(function () {
          legacyCopy(text);
        });
      } else {
        legacyCopy(text);
      }

      function legacyCopy(t) {
        var ta = document.createElement("textarea");
        ta.value = t;
        ta.style.position = "fixed";
        ta.style.left = "-9999px";
        document.body.appendChild(ta);
        ta.select();
        var ok = false;
        try { ok = document.execCommand("copy"); } catch (e) {}
        document.body.removeChild(ta);
        if (ok) {
          showSuccess(document.getElementById("btn-copy-top"));
          showSuccess(document.getElementById("btn-copy-bottom"));
        } else {
          openReplyModal(t);
        }
      }
    }

    function openReplyModal(text) {
      document.getElementById("reply-textarea").value = text;
      document.getElementById("reply-modal").classList.add("open");
    }

    function renderAll() {
      renderHeader();
      renderSourcePane();
      renderCardsPane();
      renderCoverageAndDecisions();
      renderBottomStatus();
      hydrateKatex(document.body);
      scheduleConnectors();
    }

    document.getElementById("btn-toggle-highlights").addEventListener("click", function () {
      state.showAllHighlights = !state.showAllHighlights;
      renderHeader();
      renderSourcePane();
    });

    document.getElementById("btn-toggle-mask").addEventListener("click", function () {
      state.maskMode = !state.maskMode;
      renderHeader();
      renderCardsPane();
    });

    document.getElementById("btn-toggle-pf-detail").addEventListener("click", function () {
      state.showPreflightDetail = !state.showPreflightDetail;
      renderHeader();
    });

    document.getElementById("btn-copy-top").addEventListener("click", function () {
      copyTextWithFallback(buildReplyText());
    });
    document.getElementById("btn-copy-bottom").addEventListener("click", function () {
      copyTextWithFallback(buildReplyText());
    });
    document.getElementById("btn-preview-reply").addEventListener("click", function () {
      openReplyModal(buildReplyText());
    });
    document.getElementById("btn-close-modal").addEventListener("click", function () {
      document.getElementById("reply-modal").classList.remove("open");
    });
    document.getElementById("btn-modal-copy").addEventListener("click", function () {
      var ta = document.getElementById("reply-textarea");
      ta.select();
      copyTextWithFallback(ta.value);
    });

    document.getElementById("source-pane").addEventListener("click", function (ev) {
      var pill = ev.target.closest("[data-card-pill]");
      if (pill) {
        var cid = pill.getAttribute("data-card-pill");
        state.pinnedCardId = (state.pinnedCardId === cid) ? null : cid;
        state.pinnedCovId = null;
        applyFocusVisuals();
        if (state.pinnedCardId) {
          var cardEl = findByDataAttr(document, "data-card-id", cid);
          if (cardEl) cardEl.scrollIntoView({ behavior: "smooth", block: "center" });
        }
      }
    });

    document.getElementById("cards-pane").addEventListener("click", function (ev) {
      var clozeEl = ev.target.closest('[data-action="toggle-cloze"]');
      if (clozeEl) {
        clozeEl.classList.toggle("revealed");
        return;
      }
      var choiceAns = ev.target.closest('[data-action="toggle-choice-ans"]');
      if (choiceAns) {
        var revealed = choiceAns.classList.toggle("revealed");
        var ans = choiceAns.getAttribute("data-ans") || "";
        choiceAns.textContent = revealed ? ("答案：" + ans) : "答案：点击揭晓";
        var box = choiceAns.closest(".panel-box");
        if (box) {
          box.querySelectorAll(".choice-opt.is-correct").forEach(function (li) {
            li.classList.toggle("revealed", revealed);
          });
        }
      }
    });

    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") {
        state.pinnedCardId = null;
        state.pinnedCovId = null;
        document.getElementById("reply-modal").classList.remove("open");
        applyFocusVisuals();
      }
    });

    window.addEventListener("scroll", scheduleConnectors, { passive: true });
    window.addEventListener("resize", scheduleConnectors);
    document.getElementById("source-pane").addEventListener("scroll", scheduleConnectors, { passive: true });
    window.addEventListener("load", function () { hydrateKatex(document.body); scheduleConnectors(); });

    try {
      renderAll();
    } catch (err) {
      var errBanner = document.getElementById("global-alert");
      if (errBanner) {
        errBanner.style.display = "block";
        errBanner.textContent = "页面渲染异常：" + (err && err.message ? err.message : String(err));
      }
    }
  })();
  </script>
</body>
</html>
"""


def render_html(payload: dict[str, Any]) -> str:
    esc = html.escape
    replacements = {
        "__TITLE__": esc(payload["title"], quote=True),
        "__REVISION__": str(payload["revision"]),
        "__PAYLOAD_JSON__": safe_json_for_script(payload),
    }
    return re.sub(
        r"__(?:TITLE|REVISION|PAYLOAD_JSON)__",
        lambda m: replacements[m.group(0)],
        HTML_TEMPLATE,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Render interactive 3-column HTML review gate for mn-distill.")
    parser.add_argument("--draft", required=True, help="Path to review-draft.json")
    parser.add_argument("--preflight", default="", help="Optional path to preflight-note.sh JSON output")
    parser.add_argument("--out", default="", help="Output HTML file path (defaults to $TMPDIR)")
    parser.add_argument("--revision", type=int, default=1, help="Review revision number (default: 1)")
    args = parser.parse_args()

    draft_path = Path(args.draft)
    draft = json.loads(draft_path.read_text(encoding="utf-8"))

    preflight = None
    if args.preflight:
        preflight = json.loads(Path(args.preflight).read_text(encoding="utf-8"))

    payload, receipt = prepare_payload(draft, preflight, args.revision)

    out_path = args.out
    if not out_path:
        ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        out_path = os.path.join(tempfile.gettempdir(), f"mn-distill-review-{ts}.html")

    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(render_html(payload), encoding="utf-8")

    receipt["htmlOut"] = str(out_file.resolve())
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
