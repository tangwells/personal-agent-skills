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
    {"name": "teal", "accent": "#0F766E", "bg": "rgba(15,118,110,0.09)", "border": "#99F6E4"},
    {"name": "cobalt", "accent": "#1D4ED8", "bg": "rgba(29,78,216,0.09)", "border": "#BFDBFE"},
    {"name": "ochre", "accent": "#B45309", "bg": "rgba(180,83,9,0.10)", "border": "#FDE68A"},
    {"name": "plum", "accent": "#7E22CE", "bg": "rgba(126,34,206,0.09)", "border": "#E9D5FF"},
    {"name": "crimson", "accent": "#BE123C", "bg": "rgba(190,18,60,0.09)", "border": "#FECDD3"},
    {"name": "forest", "accent": "#15803D", "bg": "rgba(21,128,61,0.09)", "border": "#BBF7D0"},
    {"name": "indigo", "accent": "#4338CA", "bg": "rgba(67,56,202,0.09)", "border": "#C7D2FE"},
    {"name": "sienna", "accent": "#C2410C", "bg": "rgba(194,65,12,0.09)", "border": "#FED7AA"},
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
      --bg-canvas: #F7F8FA;
      --bg-surface: #FFFFFF;
      --bg-subtle: #F1F3F5;
      --bg-hover: #F3F4F6;
      --border: #E5E7EB;
      --border-strong: #CBD5E1;
      --ink: #111827;
      --ink-secondary: #4B5563;
      --ink-muted: #6B7280;
      --accent: #0F766E;
      --accent-hover: #115E59;
      --accent-soft: #F0FDFA;
      --ok: #15803D;
      --ok-soft: #ECFDF5;
      --warn: #B45309;
      --warn-soft: #FFFBEB;
      --danger: #B91C1C;
      --danger-soft: #FEF2F2;
      --shadow-sm: 0 1px 2px rgba(17, 24, 39, 0.04);
      --shadow-md: 0 8px 24px rgba(17, 24, 39, 0.08);
      --radius: 10px;
      --font-sans: -apple-system, BlinkMacSystemFont, "PingFang SC", "Noto Sans SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
      --font-serif: "Songti SC", "Noto Serif SC", "Source Han Serif SC", "STSong", Georgia, serif;
      --text-lg: 15.5px;
      --text-base: 14.5px;
      --text-sm: 13px;
    }

    * { box-sizing: border-box; }

    html { scroll-behavior: smooth; }
    html, body {
      margin: 0;
      padding: 0;
      background: var(--bg-canvas);
      color: var(--ink);
      font-family: var(--font-sans);
      font-size: var(--text-base);
      line-height: 1.65;
      -webkit-font-smoothing: antialiased;
      font-variant-numeric: tabular-nums;
    }

    @media (prefers-reduced-motion: reduce) {
      html { scroll-behavior: auto; }
      *, *::before, *::after {
        transition-duration: 0.01ms !important;
        animation-duration: 0.01ms !important;
      }
    }

    /* Sticky Single-Line Header */
    .top-bar {
      position: sticky;
      top: 0;
      z-index: 40;
      background: rgba(255, 255, 255, 0.94);
      backdrop-filter: blur(10px);
      -webkit-backdrop-filter: blur(10px);
      border-bottom: 1px solid var(--border);
    }
    .top-inner {
      max-width: 1560px;
      margin: 0 auto;
      padding: 0 24px;
    }
    .top-row {
      min-height: 56px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
    }
    .title-group {
      display: flex;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 10px;
      min-width: 0;
    }
    .title-group h1 {
      margin: 0;
      font-size: 18px;
      font-weight: 700;
      letter-spacing: -0.02em;
      color: var(--ink);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .meta-sub {
      font-size: var(--text-sm);
      color: var(--ink-muted);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .toolbar {
      display: flex;
      align-items: center;
      gap: 10px;
      flex-shrink: 0;
    }

    /* Controls & Connected Segmented Groups */
    .btn {
      appearance: none;
      border: 1px solid var(--border);
      background: var(--bg-surface);
      color: var(--ink);
      font-family: inherit;
      font-size: var(--text-sm);
      font-weight: 500;
      padding: 6px 12px;
      border-radius: 7px;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      white-space: nowrap;
      transition: background-color 0.16s cubic-bezier(0.22, 1, 0.36, 1), border-color 0.16s cubic-bezier(0.22, 1, 0.36, 1), color 0.16s cubic-bezier(0.22, 1, 0.36, 1);
    }
    .btn:hover { background: var(--bg-hover); border-color: var(--border-strong); }
    .btn.active {
      background: var(--ink);
      color: #fff;
      border-color: var(--ink);
    }
    .btn-primary {
      background: var(--accent);
      color: #fff;
      border-color: var(--accent);
      font-weight: 600;
    }
    .btn-primary:hover {
      background: var(--accent-hover);
      border-color: var(--accent-hover);
    }
    .btn-ghost {
      border-color: transparent;
      background: transparent;
      color: var(--ink-secondary);
    }
    .btn-ghost:hover {
      background: var(--bg-subtle);
      border-color: transparent;
      color: var(--ink);
    }

    .seg-group {
      display: inline-flex;
      align-items: center;
      background: var(--bg-subtle);
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 2px;
    }
    .seg-opt {
      appearance: none;
      border: none;
      background: transparent;
      color: var(--ink-secondary);
      font-family: inherit;
      font-size: var(--text-sm);
      font-weight: 500;
      padding: 4px 10px;
      border-radius: 5px;
      cursor: pointer;
      white-space: nowrap;
      transition: background-color 0.15s cubic-bezier(0.22, 1, 0.36, 1), color 0.15s cubic-bezier(0.22, 1, 0.36, 1);
    }
    .seg-opt:hover { color: var(--ink); }
    .seg-opt.active {
      background: var(--bg-surface);
      color: var(--ink);
      font-weight: 600;
      box-shadow: 0 1px 2px rgba(17, 24, 39, 0.08);
    }
    .seg-opt.keep.active { color: var(--ok); }
    .seg-opt.revise.active { color: var(--warn); }
    .seg-opt.drop.active { color: var(--danger); }

    /* Preflight Status Trigger & Collapsible Tray */
    .status-dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      display: inline-block;
      flex-shrink: 0;
    }
    .status-dot.ok { background: var(--ok); }
    .status-dot.warn { background: var(--warn); }
    .status-dot.block { background: var(--danger); }
    .status-dot.unknown { background: var(--ink-muted); }

    .pf-tray {
      border-top: 1px solid var(--border);
      padding: 10px 0 12px;
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 8px 18px;
    }
    .pf-item {
      display: flex;
      align-items: flex-start;
      gap: 7px;
      font-size: var(--text-sm);
      color: var(--ink-secondary);
      line-height: 1.45;
    }
    .pf-item .status-dot { margin-top: 6px; }
    .pf-item strong { color: var(--ink); font-weight: 600; }

    .group-tabs {
      border-top: 1px solid var(--border);
      padding: 8px 0;
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }
    .group-tab {
      border: 1px solid transparent;
      background: transparent;
      color: var(--ink-secondary);
      font-family: inherit;
      padding: 4px 10px;
      border-radius: 6px;
      font-size: var(--text-sm);
      font-weight: 500;
      cursor: pointer;
      transition: background-color 0.15s ease, color 0.15s ease;
    }
    .group-tab:hover { background: var(--bg-subtle); color: var(--ink); }
    .group-tab.active {
      background: var(--ink);
      color: #fff;
      font-weight: 600;
    }

    .alert-banner {
      margin: 0 0 10px;
      padding: 8px 12px;
      border-radius: 7px;
      font-size: var(--text-sm);
      border: 1px solid #FECACA;
      background: var(--danger-soft);
      color: var(--danger);
    }

    /* Main Workspace */
    .page-wrap {
      max-width: 1560px;
      margin: 20px auto 88px;
      padding: 0 24px;
    }
    .workspace {
      position: relative;
      display: grid;
      grid-template-columns: minmax(330px, 35%) 1fr;
      gap: 28px;
      align-items: start;
    }

    /* Left Column: Original Source Sheet (Serif Typography) */
    .source-pane {
      position: sticky;
      top: 72px;
      max-height: calc(100vh - 144px);
      overflow-y: auto;
      background: var(--bg-surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      box-shadow: var(--shadow-sm);
      z-index: 2;
    }
    .pane-head {
      padding: 12px 18px;
      border-bottom: 1px solid var(--border);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      background: var(--bg-surface);
      position: sticky;
      top: 0;
      z-index: 3;
    }
    .pane-title {
      font-size: var(--text-sm);
      font-weight: 600;
      color: var(--ink);
    }
    .pane-meta {
      font-size: var(--text-sm);
      color: var(--ink-muted);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .source-body {
      padding: 18px 20px 22px;
      font-family: var(--font-serif);
      font-size: var(--text-lg);
      line-height: 1.9;
      color: var(--ink);
    }
    .excerpt-block {
      white-space: pre-wrap;
      word-break: break-word;
    }
    .excerpt-block + .excerpt-block {
      margin-top: 16px;
      padding-top: 16px;
      border-top: 1px solid var(--border);
    }
    .src-seg {
      border-radius: 3px;
      padding: 1px 0;
      transition: background-color 0.16s cubic-bezier(0.22, 1, 0.36, 1), opacity 0.16s cubic-bezier(0.22, 1, 0.36, 1), box-shadow 0.16s cubic-bezier(0.22, 1, 0.36, 1);
    }
    .src-seg.dimmed { opacity: 0.36; }
    .src-seg.cov-active {
      background: var(--warn-soft) !important;
      box-shadow: inset 0 -2px 0 var(--warn) !important;
      opacity: 1 !important;
    }
    .src-seg.ocr-warn {
      background: var(--danger-soft);
      border-bottom: 2px wavy var(--danger);
      cursor: help;
    }
    .src-pill {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      font-family: var(--font-sans);
      font-size: 11px;
      font-weight: 700;
      line-height: 1;
      padding: 2px 6px;
      margin: 0 4px 0 1px;
      border-radius: 4px;
      color: #fff;
      cursor: pointer;
      vertical-align: 1px;
      user-select: none;
      transition: opacity 0.15s ease, transform 0.15s ease;
    }
    .src-pill:hover { transform: translateY(-1px); }
    .src-pill.cov-pill {
      background: var(--warn);
      display: none;
    }
    .src-pill.cov-pill.visible { display: inline-flex; }

    .extra-ctx {
      margin-top: 16px;
      border-top: 1px solid var(--border);
      padding-top: 12px;
      font-family: var(--font-sans);
    }
    .extra-ctx summary {
      cursor: pointer;
      font-size: var(--text-sm);
      font-weight: 600;
      color: var(--ink-secondary);
      user-select: none;
    }
    .extra-ctx-item {
      margin-top: 12px;
      font-family: var(--font-serif);
      font-size: var(--text-base);
      line-height: 1.8;
      white-space: pre-wrap;
      word-break: break-word;
    }
    .extra-ctx-label {
      font-family: var(--font-sans);
      font-size: var(--text-sm);
      font-weight: 600;
      color: var(--ink-muted);
      margin-bottom: 4px;
    }

    /* Right Workspace: Cards & Unified Column Headers */
    .cards-pane {
      position: relative;
      z-index: 2;
      min-width: 0;
    }
    .col-headers-right {
      display: grid;
      grid-template-columns: 1fr 1fr;
      margin-bottom: 12px;
      background: var(--bg-surface);
      border: 1px solid var(--border);
      border-radius: 8px;
      box-shadow: var(--shadow-sm);
    }
    .col-header-cell {
      padding: 9px 18px;
      font-size: var(--text-sm);
      font-weight: 600;
      color: var(--ink-secondary);
    }
    .col-header-cell + .col-header-cell {
      border-left: 1px solid var(--border);
    }

    /* Card Surface (No Nested Boxes) */
    .card-row {
      background: var(--bg-surface);
      border: 1px solid var(--border);
      border-left-width: 3px;
      border-radius: var(--radius);
      margin-bottom: 16px;
      box-shadow: var(--shadow-sm);
      transition: opacity 0.16s cubic-bezier(0.22, 1, 0.36, 1), box-shadow 0.16s cubic-bezier(0.22, 1, 0.36, 1), border-color 0.16s cubic-bezier(0.22, 1, 0.36, 1);
    }
    .card-row.focused {
      box-shadow: var(--shadow-md);
      border-color: var(--border-strong);
    }
    .card-row.dimmed { opacity: 0.48; }
    .card-row.dropped {
      opacity: 0.45;
      background: #FAFAFB;
    }

    .card-head {
      padding: 12px 18px;
      border-bottom: 1px solid var(--border);
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }
    .card-id-title {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      min-width: 0;
    }
    .card-letter {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-width: 22px;
      height: 22px;
      padding: 0 6px;
      border-radius: 5px;
      font-size: var(--text-sm);
      font-weight: 700;
      color: #fff;
      flex-shrink: 0;
    }
    .card-title-text {
      font-size: var(--text-lg);
      font-weight: 600;
      color: var(--ink);
      letter-spacing: -0.01em;
    }
    .card-meta-inline {
      font-size: var(--text-sm);
      color: var(--ink-muted);
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }
    .card-actions {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-shrink: 0;
    }

    /* Two-column Split inside Card (Hairline Separator Only) */
    .card-cols {
      display: grid;
      grid-template-columns: 1fr 1fr;
      align-items: stretch;
    }
    .card-col {
      position: relative;
      padding: 16px 18px;
      min-width: 0;
      font-size: var(--text-base);
      line-height: 1.75;
    }
    .card-col-front {
      border-left: 1px solid var(--border);
      background: #FCFCFD;
    }
    .mobile-col-label {
      display: none;
      font-size: var(--text-sm);
      font-weight: 600;
      color: var(--ink-muted);
      margin-bottom: 8px;
    }
    .anchor-dot {
      position: absolute;
      left: -6px;
      top: 22px;
      width: 10px;
      height: 10px;
      border-radius: 50%;
      border: 2px solid #fff;
      box-shadow: 0 0 0 1px rgba(17, 24, 39, 0.16);
    }

    /* Markdown, Footnotes & Formula Styling */
    .md-render p { margin: 0 0 8px; }
    .md-render p:last-child { margin-bottom: 0; }
    .md-render ul, .md-render ol { margin: 6px 0; padding-left: 20px; }
    .md-render li { margin: 3px 0; }
    .md-render code {
      background: var(--bg-subtle);
      padding: 1px 5px;
      border-radius: 4px;
      font-size: 0.9em;
    }
    .core-bold {
      background: rgba(15, 118, 110, 0.10);
      color: var(--ink);
      padding: 1px 4px;
      border-radius: 4px;
      font-weight: 600;
      border-bottom: 1.5px solid rgba(15, 118, 110, 0.42);
    }
    .fn-ref {
      font-size: 11px;
      font-weight: 600;
      color: var(--accent);
      margin-left: 1px;
      vertical-align: super;
      line-height: 0;
    }
    .fn-block {
      margin-top: 12px;
      padding-top: 10px;
      border-top: 1px solid var(--border);
      font-size: var(--text-sm);
      line-height: 1.6;
      color: var(--ink-secondary);
    }
    .fn-item {
      display: flex;
      align-items: baseline;
      gap: 6px;
    }
    .fn-item + .fn-item { margin-top: 4px; }
    .fn-num {
      font-weight: 600;
      color: var(--accent);
      flex-shrink: 0;
    }

    /* Interactive Review Front (Cloze + Choice Self-Testing) */
    .cloze-mask {
      display: inline-block;
      background: #EEF2FF;
      color: transparent;
      text-shadow: 0 0 8px rgba(67, 56, 202, 0.55);
      border-bottom: 1.5px dashed #6366F1;
      border-radius: 4px;
      padding: 0 6px;
      cursor: pointer;
      user-select: none;
      transition: background-color 0.15s ease, color 0.15s ease, text-shadow 0.15s ease;
    }
    .cloze-mask.revealed {
      background: var(--ok-soft);
      color: var(--ok);
      text-shadow: none;
      border-bottom: 1.5px solid #86EFAC;
      font-weight: 600;
    }

    .choice-q {
      font-weight: 600;
      color: var(--ink);
      margin-bottom: 10px;
    }
    .choice-ans-bar {
      margin-bottom: 10px;
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }
    .choice-ans-pill {
      appearance: none;
      border: 1px dashed #6366F1;
      background: #EEF2FF;
      color: #3730A3;
      font-family: inherit;
      padding: 2px 10px;
      border-radius: 6px;
      font-size: var(--text-sm);
      font-weight: 600;
      cursor: pointer;
      transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease;
    }
    .choice-ans-pill.revealed {
      background: var(--ok-soft);
      color: var(--ok);
      border: 1px solid #86EFAC;
    }
    .choice-ans-pill.wrong-hint {
      background: var(--danger-soft);
      color: var(--danger);
      border: 1px solid #FECACA;
    }
    .choice-opts {
      list-style: none;
      padding: 0;
      margin: 0;
      display: grid;
      gap: 6px;
    }
    .choice-opt {
      padding: 7px 11px;
      border-radius: 7px;
      border: 1px solid var(--border);
      background: var(--bg-surface);
      font-size: var(--text-base);
      display: flex;
      align-items: baseline;
      gap: 8px;
      transition: background-color 0.15s ease, border-color 0.15s ease;
    }
    .choice-opt.interactive { cursor: pointer; }
    .choice-opt.interactive:hover {
      background: var(--bg-subtle);
      border-color: var(--border-strong);
    }
    .choice-opt.is-picked-wrong {
      background: var(--danger-soft);
      border-color: #FCA5A5;
      color: var(--danger);
    }
    .choice-opt.is-correct.revealed,
    .choice-opt.is-picked-right {
      background: var(--ok-soft);
      border-color: #6EE7B7;
      color: var(--ok);
      font-weight: 600;
    }
    .choice-opt-letter {
      font-weight: 700;
      flex-shrink: 0;
    }

    /* Inline Split Editor & Remark Box */
    .inline-edit {
      margin-top: 14px;
      padding-top: 12px;
      border-top: 1px dashed var(--border-strong);
    }
    .inline-edit-label {
      font-size: var(--text-sm);
      font-weight: 600;
      color: var(--ink-secondary);
      margin-bottom: 6px;
    }
    textarea.code-input {
      width: 100%;
      min-height: 92px;
      padding: 9px 11px;
      border: 1px solid var(--border-strong);
      border-radius: 7px;
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 13px;
      line-height: 1.55;
      resize: vertical;
      background: var(--bg-surface);
      color: var(--ink);
    }
    textarea.code-input:focus {
      outline: 2px solid rgba(15, 118, 110, 0.25);
      border-color: var(--accent);
    }
    .remark-box {
      padding: 12px 18px 14px;
      border-top: 1px solid var(--border);
      background: var(--warn-soft);
    }
    .card-foot {
      padding: 9px 18px;
      border-top: 1px solid var(--border);
      font-size: var(--text-sm);
      color: var(--ink-muted);
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .live-audit {
      color: var(--danger);
      font-weight: 500;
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

    /* Blockers Section */
    .bottom-section {
      margin-top: 24px;
    }
    .section-card {
      background: var(--bg-surface);
      border: 1px solid #FECACA;
      border-radius: var(--radius);
      padding: 16px 20px;
      box-shadow: var(--shadow-sm);
    }
    .section-card h2 {
      margin: 0 0 12px;
      font-size: var(--text-lg);
      font-weight: 700;
      color: var(--danger);
    }
    .q-block.blocker {
      border: 1px solid #FECACA;
      border-radius: 8px;
      padding: 12px 14px;
      margin-bottom: 10px;
      background: var(--danger-soft);
    }
    .q-title { font-weight: 600; margin-bottom: 6px; }
    .q-opts { display: grid; gap: 6px; margin-top: 8px; }
    .q-opt { display: flex; align-items: flex-start; gap: 8px; font-size: var(--text-base); cursor: pointer; }

    /* Non-Blocking Coverage Right Drawer */
    .cov-drawer {
      position: fixed;
      top: 56px;
      right: 0;
      bottom: 56px;
      width: min(410px, 92vw);
      z-index: 44;
      background: var(--bg-surface);
      border-left: 1px solid var(--border);
      box-shadow: -8px 0 28px rgba(17, 24, 39, 0.08);
      display: flex;
      flex-direction: column;
      transform: translateX(100%);
      transition: transform 0.22s cubic-bezier(0.22, 1, 0.36, 1);
      pointer-events: none;
    }
    .cov-drawer.open {
      transform: translateX(0);
      pointer-events: auto;
    }
    .cov-drawer-header {
      padding: 14px 18px 10px;
      border-bottom: 1px solid var(--border);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }
    .cov-drawer-header h2 {
      margin: 0;
      font-size: var(--text-lg);
      font-weight: 700;
    }
    .cov-drawer-sub {
      font-size: var(--text-sm);
      color: var(--ink-muted);
      margin-top: 2px;
    }
    .cov-filters {
      padding: 10px 18px;
      border-bottom: 1px solid var(--border);
      background: var(--bg-canvas);
    }
    .cov-drawer-body {
      flex: 1;
      overflow-y: auto;
      padding: 14px 16px 20px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .cov-item {
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px 14px;
      background: var(--bg-surface);
      cursor: pointer;
      transition: border-color 0.15s ease, background-color 0.15s ease;
    }
    .cov-item:hover {
      background: var(--bg-hover);
      border-color: var(--border-strong);
    }
    .cov-item.active {
      background: var(--warn-soft);
      border-color: var(--warn);
    }
    .cov-item.promoted {
      border-color: var(--accent);
      background: var(--accent-soft);
    }
    .cov-meta-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 6px;
      font-size: var(--text-sm);
    }
    .cov-disp {
      font-weight: 600;
    }
    .cov-disp.keep { color: var(--ok); }
    .cov-disp.supplement { color: #0369A1; }
    .cov-disp.exclude { color: var(--warn); }
    .cov-roles {
      color: var(--ink-muted);
    }
    .cov-judge {
      font-size: var(--text-base);
      line-height: 1.55;
      color: var(--ink);
      font-weight: 500;
    }
    .cov-reason {
      margin-top: 4px;
      font-size: var(--text-sm);
      line-height: 1.5;
      color: var(--ink-secondary);
    }
    .cov-promote-row {
      margin-top: 8px;
      display: flex;
      justify-content: flex-end;
    }
    .cov-promote-btn {
      appearance: none;
      border: 1px solid var(--border-strong);
      background: var(--bg-surface);
      color: var(--ink-secondary);
      font-family: inherit;
      font-size: var(--text-sm);
      font-weight: 500;
      padding: 3px 10px;
      border-radius: 6px;
      cursor: pointer;
      transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease;
    }
    .cov-promote-btn:hover {
      border-color: var(--accent);
      color: var(--accent);
    }
    .cov-promote-btn.active {
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
      font-weight: 600;
    }

    /* Slim Bottom Dock */
    .bottom-bar {
      position: fixed;
      bottom: 0;
      left: 0;
      right: 0;
      height: 56px;
      z-index: 45;
      background: rgba(255, 255, 255, 0.95);
      backdrop-filter: blur(10px);
      -webkit-backdrop-filter: blur(10px);
      border-top: 1px solid var(--border);
    }
    .bottom-bar-inner {
      max-width: 1560px;
      height: 100%;
      margin: 0 auto;
      padding: 0 24px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
    }
    .bottom-left {
      display: flex;
      align-items: center;
      gap: 12px;
      min-width: 0;
      font-size: var(--text-sm);
      color: var(--ink-secondary);
    }
    #bottom-status {
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .bottom-actions {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-shrink: 0;
    }

    /* Modals (Reply Preview & Keyboard Help) */
    .modal-backdrop {
      position: fixed;
      inset: 0;
      z-index: 60;
      background: rgba(17, 24, 39, 0.42);
      display: none;
      align-items: center;
      justify-content: center;
      padding: 20px;
    }
    .modal-backdrop.open { display: flex; }
    .modal-box {
      width: min(720px, 100%);
      background: var(--bg-surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 18px 20px;
      box-shadow: var(--shadow-md);
    }
    .kbd-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
      gap: 10px 18px;
      margin-top: 12px;
      font-size: var(--text-sm);
    }
    .kbd-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding: 4px 0;
      border-bottom: 1px solid var(--bg-subtle);
    }
    kbd {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 12px;
      padding: 2px 6px;
      border-radius: 4px;
      background: var(--bg-subtle);
      border: 1px solid var(--border-strong);
      color: var(--ink);
    }
    .math-fallback {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      background: var(--bg-subtle);
      padding: 2px 5px;
      border-radius: 4px;
      font-size: 0.9em;
    }

    /* Responsive Mobile */
    @media (max-width: 980px) {
      .top-inner, .page-wrap, .bottom-bar-inner { padding-left: 14px; padding-right: 14px; }
      .top-row { flex-wrap: wrap; padding: 8px 0; }
      .toolbar { width: 100%; justify-content: flex-start; flex-wrap: wrap; gap: 6px; }
      .workspace { grid-template-columns: 1fr; gap: 16px; }
      .source-pane { position: static; max-height: 340px; }
      .col-headers-right { display: none; }
      .card-cols { grid-template-columns: 1fr; }
      .card-col-front { border-left: none; border-top: 1px solid var(--border); }
      .mobile-col-label { display: block; }
      #connector-svg { display: none; }
      .cov-drawer { top: 0; bottom: 56px; width: min(390px, 100vw); z-index: 55; }
      #btn-kbd-help { display: none; }
    }
  </style>
</head>
<body>
  <header class="top-bar">
    <div class="top-inner">
      <div class="top-row">
        <div class="title-group">
          <h1 id="hdr-title"></h1>
          <span class="meta-sub" id="hdr-meta"></span>
        </div>
        <div class="toolbar">
          <button class="btn" id="btn-toggle-pf-detail" type="button"></button>
          <div class="seg-group" role="group" aria-label="预览模式">
            <button class="seg-opt active" id="btn-mode-mask" type="button">遮罩</button>
            <button class="seg-opt" id="btn-mode-plain" type="button">明文</button>
          </div>
          <div class="seg-group" role="group" aria-label="高亮模式">
            <button class="seg-opt active" id="btn-hl-all" type="button">全标</button>
            <button class="seg-opt" id="btn-hl-focus" type="button">聚焦</button>
          </div>
          <button class="btn" id="btn-toggle-coverage" type="button">覆盖摘要 (0)</button>
        </div>
      </div>
      <div class="pf-tray" id="preflight-detail" style="display:none;"></div>
      <div class="group-tabs" id="group-tabs" style="display:none;"></div>
      <div class="alert-banner" id="global-alert" style="display:none;"></div>
    </div>
  </header>

  <main class="page-wrap">
    <section class="workspace" id="workspace">
      <svg id="connector-svg"></svg>
      <aside class="source-pane" id="source-pane">
        <div class="pane-head">
          <span class="pane-title">原文摘录</span>
          <span class="pane-meta" id="source-meta-tag"></span>
        </div>
        <div class="source-body" id="source-content"></div>
      </aside>
      <div class="cards-pane" id="cards-pane">
        <div class="col-headers-right">
          <div class="col-header-cell">陈述性命题 · 脑图正文 / 闪卡背面</div>
          <div class="col-header-cell">复习出题面 · 闪卡正面 / Cloze 预览</div>
        </div>
        <div id="cards-list"></div>
      </div>
    </section>

    <section class="bottom-section">
      <div class="section-card" id="decisions-card" style="display:none;">
        <h2>前置阻塞处理</h2>
        <div id="decisions-container"></div>
      </div>
    </section>
  </main>

  <aside class="cov-drawer" id="cov-drawer" aria-hidden="true">
    <div class="cov-drawer-header">
      <div>
        <h2>覆盖摘要与排除项</h2>
        <div class="cov-drawer-sub">点击条目定位原文或卡片，非保留项可标记补卡</div>
      </div>
      <button class="btn btn-ghost" id="btn-close-cov-drawer" type="button">收起 ✕</button>
    </div>
    <div class="cov-filters" id="cov-filters"></div>
    <div class="cov-drawer-body" id="cov-drawer-body">
      <div id="coverage-list" style="display:flex; flex-direction:column; gap:10px;"></div>
      <div id="excluded-bg-wrap" style="margin-top:6px; font-size:13px; color:var(--ink-secondary); line-height:1.55;"></div>
    </div>
  </aside>

  <div class="bottom-bar">
    <div class="bottom-bar-inner">
      <div class="bottom-left">
        <span id="bottom-status"></span>
        <button class="btn btn-ghost" id="btn-kbd-help" type="button" style="padding:4px 8px;">? 快捷键</button>
      </div>
      <div class="bottom-actions">
        <button class="btn" id="btn-preview-reply" type="button">预览回执</button>
        <button class="btn btn-primary" id="btn-copy-bottom" type="button">复制评审回复</button>
      </div>
    </div>
  </div>

  <div class="modal-backdrop" id="reply-modal">
    <div class="modal-box">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px;">
        <strong>评审回执文本（可直接粘贴回对话）</strong>
        <button class="btn btn-ghost" id="btn-close-modal" type="button">关闭</button>
      </div>
      <textarea id="reply-textarea" class="code-input" style="min-height:240px;" readonly></textarea>
      <div style="margin-top:10px; display:flex; justify-content:flex-end; gap:8px;">
        <button class="btn btn-primary" id="btn-modal-copy" type="button">复制全部</button>
      </div>
    </div>
  </div>

  <div class="modal-backdrop" id="kbd-modal">
    <div class="modal-box" style="width:min(540px, 100%);">
      <div style="display:flex; justify-content:space-between; align-items:center;">
        <strong>键盘快审快捷键</strong>
        <button class="btn btn-ghost" id="btn-close-kbd" type="button">关闭</button>
      </div>
      <div class="kbd-grid">
        <div class="kbd-row"><span>上/下一张卡片</span><span><kbd>K</kbd> / <kbd>J</kbd></span></div>
        <div class="kbd-row"><span>保留 / 改写 / 舍弃</span><span><kbd>1</kbd> <kbd>2</kbd> <kbd>3</kbd></span></div>
        <div class="kbd-row"><span>原位编辑当前卡</span><span><kbd>E</kbd></span></div>
        <div class="kbd-row"><span>揭晓 Choice/Cloze 答案</span><span><kbd>Space</kbd></span></div>
        <div class="kbd-row"><span>切换遮罩 / 明文</span><span><kbd>M</kbd></span></div>
        <div class="kbd-row"><span>切换全标 / 聚焦</span><span><kbd>H</kbd></span></div>
        <div class="kbd-row"><span>开关覆盖摘要侧栏</span><span><kbd>C</kbd></span></div>
        <div class="kbd-row"><span>取消锁定 / 关闭浮层</span><span><kbd>Esc</kbd></span></div>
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
      coverageOpen: false,
      coverageFilter: "all",
      extraCtxOpenByGroup: {},
      hoveredCardId: null,
      pinnedCardId: null,
      pinnedCovId: null,
      cardStates: {},
      choiceTries: {},
      covPromote: {},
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
        state.choiceTries[key] = { picked: {}, revealed: false };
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
      var footnotes = [];
      var bodyText = normalized;

      if (!opts.inline) {
        var fnLines = [];
        var keptLines = [];
        normalized.split("\n").forEach(function (ln) {
          var fm = ln.match(/^\[\^([^\]]+)\]:[ \t]*(.+)$/);
          if (fm) {
            footnotes.push({ id: fm[1], text: fm[2].trim() });
          } else {
            keptLines.push(ln);
          }
        });
        bodyText = keptLines.join("\n").replace(/\n+$/, "");
      }

      var mathBlocks = [];
      var protectedText = bodyText.replace(/\$\$([\s\S]+?)\$\$/g, function (_, expr) {
        var idx = mathBlocks.length;
        mathBlocks.push(expr);
        return "@@MATH_BLOCK_" + idx + "@@";
      });
      if (opts.singleDollar) {
        protectedText = protectedText.replace(/(^|[^\\])\$(\S(?:[^\n$]*?\S)?)\$/g, function (_, prefix, expr) {
          var idx = mathBlocks.length;
          mathBlocks.push(expr);
          return prefix + "@@MATH_BLOCK_" + idx + "@@";
        });
      }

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
      htmlStr = htmlStr.replace(/\[\^([^\]]+)\]/g, '<sup class="fn-ref">$1</sup>');

      var out;
      if (opts.inline) {
        out = htmlStr.replace(/\n/g, "<br/>");
      } else {
        var blocks = htmlStr.split(/\n\s*\n/).filter(function (b) { return b.trim().length > 0; });
        out = blocks.map(function (blk) {
          var lines = blk.split("\n");
          var isUl = lines.every(function (l) { return /^\s*[-*]\s+/.test(l); });
          var isOl = lines.every(function (l) { return /^\s*\d+\.\s+/.test(l); });
          if (isUl) {
            return "<ul>" + lines.map(function (l) { return "<li>" + l.replace(/^\s*[-*]\s+/, "") + "</li>"; }).join("") + "</ul>";
          }
          if (isOl) {
            return "<ol>" + lines.map(function (l) { return "<li>" + l.replace(/^\s*\d+\.\s+/, "") + "</li>"; }).join("") + "</ol>";
          }
          return "<p>" + lines.join("<br/>") + "</p>";
        }).join("");
      }

      out = out.replace(/@@CODE_SPAN_(\d+)@@/g, function (_, idxStr) {
        return "<code>" + escHtml(codeSpans[Number(idxStr)] || "") + "</code>";
      });
      out = out.replace(/@@MATH_BLOCK_(\d+)@@/g, function (_, idxStr) {
        var expr = mathBlocks[Number(idxStr)] || "";
        return '<span class="math-slot" data-tex="' + escHtml(expr) + '"><span class="math-fallback">$$' + escHtml(expr) + "$$</span></span>";
      });

      if (footnotes.length > 0) {
        out += '<aside class="fn-block">' + footnotes.map(function (fn) {
          return '<div class="fn-item"><span class="fn-num">[' + escHtml(fn.id) + ']</span><span>' +
            renderMathAndMarkdown(fn.text, { inline: true, singleDollar: opts.singleDollar }) +
            "</span></div>";
        }).join("") + "</aside>";
      }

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
      var tc = PAYLOAD.typeCounts || {};
      document.getElementById("hdr-meta").textContent =
        "v" + PAYLOAD.revision + " · " + PAYLOAD.scope + " · " + PAYLOAD.totalCards + " 张 (QA " + (tc.qa || 0) + " / Choice " + (tc.choice || 0) + " / Cloze " + (tc.cloze || 0) + ")";

      document.getElementById("btn-mode-mask").classList.toggle("active", state.maskMode);
      document.getElementById("btn-mode-plain").classList.toggle("active", !state.maskMode);
      document.getElementById("btn-hl-all").classList.toggle("active", state.showAllHighlights);
      document.getElementById("btn-hl-focus").classList.toggle("active", !state.showAllHighlights);

      var g = activeGroup();
      var covTotal = (g.coverage || []).length;
      var btnCov = document.getElementById("btn-toggle-coverage");
      btnCov.textContent = "覆盖摘要 (" + covTotal + ")";
      btnCov.classList.toggle("active", state.coverageOpen);

      var covDrawer = document.getElementById("cov-drawer");
      covDrawer.classList.toggle("open", state.coverageOpen);
      covDrawer.setAttribute("aria-hidden", state.coverageOpen ? "false" : "true");

      var pfItems = g.preflightSummary.items || [];
      var okCnt = pfItems.filter(function (i) { return i.status === "ok"; }).length;
      var blockCnt = pfItems.filter(function (i) { return i.status === "block"; }).length;
      var warnCnt = pfItems.filter(function (i) { return i.status === "warn"; }).length;
      var dotCls = blockCnt > 0 ? "block" : (warnCnt > 0 ? "warn" : (okCnt === pfItems.length && pfItems.length > 0 ? "ok" : "unknown"));
      var pfLabel = blockCnt > 0 ? ("预检 · " + blockCnt + " 项阻塞") : (warnCnt > 0 ? ("预检 · " + warnCnt + " 项提醒") : ("预检 " + okCnt + "/" + pfItems.length));

      var btnPf = document.getElementById("btn-toggle-pf-detail");
      btnPf.innerHTML = '<span class="status-dot ' + dotCls + '"></span><span>' + escHtml(pfLabel) + "</span>";
      btnPf.classList.toggle("active", state.showPreflightDetail);

      var detail = document.getElementById("preflight-detail");
      detail.innerHTML = "";
      pfItems.forEach(function (it) {
        var row = document.createElement("div");
        row.className = "pf-item";
        row.innerHTML = '<span class="status-dot ' + escHtml(it.status) + '"></span><span><strong>' + escHtml(it.label) + "：</strong>" + escHtml(it.detail) + "</span>";
        detail.appendChild(row);
      });
      detail.style.display = state.showPreflightDetail ? "grid" : "none";

      var tabs = document.getElementById("group-tabs");
      tabs.innerHTML = "";
      if (PAYLOAD.groups.length > 1) {
        tabs.style.display = "flex";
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
      } else {
        tabs.style.display = "none";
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
      return segments.map(function (seg) {
        var htmlPart = "";
        (seg.startCardIds || []).forEach(function (cid) {
          var card = cardMap[cid];
          if (!card) return;
          htmlPart += '<span class="src-pill" data-card-pill="' + escHtml(cid) + '" style="background:' + card.color.accent + ';">' + escHtml(cid) + "</span>";
        });
        (seg.startCovIds || []).forEach(function (covId) {
          htmlPart += '<span class="src-pill cov-pill" data-cov-pill="' + escHtml(covId) + '">覆盖项</span>';
        });

        var cls = ["src-seg"];
        if (seg.isOcr) cls.push("ocr-warn");
        var attrs = 'class="' + cls.join(" ") + '"';
        if ((seg.cardIds || []).length > 0) attrs += ' data-cards="' + escHtml(seg.cardIds.join(",")) + '"';
        if ((seg.covIds || []).length > 0) attrs += ' data-cov-ids="' + escHtml(seg.covIds.join(",")) + '"';
        if (seg.isOcr) attrs += ' data-ocr="1" title="疑似 OCR / PDF 编码误识字符，请核对页面图片"';
        return htmlPart + "<span " + attrs + ">" + renderMathAndMarkdown(seg.text, { inline: true, singleDollar: true }) + "</span>";
      }).join("");
    }

    function updateSourceHighlights() {
      var g = activeGroup();
      var cardMap = {};
      g.cards.forEach(function (c) { cardMap[c.id] = c; });
      var activeId = state.pinnedCardId || state.hoveredCardId;
      var container = document.getElementById("source-content");
      if (!container) return;

      container.querySelectorAll(".src-pill[data-cov-pill]").forEach(function (pill) {
        var isMatch = Boolean(state.pinnedCovId && pill.getAttribute("data-cov-pill") === state.pinnedCovId);
        pill.classList.toggle("visible", isMatch);
      });

      container.querySelectorAll(".src-seg").forEach(function (segEl) {
        if (segEl.getAttribute("data-ocr") === "1") return;
        var covIds = (segEl.getAttribute("data-cov-ids") || "").split(",").filter(Boolean);
        var hasCov = Boolean(state.pinnedCovId && covIds.indexOf(state.pinnedCovId) !== -1);
        var segCards = (segEl.getAttribute("data-cards") || "").split(",").filter(Boolean);

        segEl.classList.toggle("cov-active", hasCov);
        segEl.classList.remove("dimmed");
        segEl.style.backgroundColor = "";
        segEl.style.boxShadow = "";

        if (hasCov) return;

        if (segCards.length > 0) {
          var hasActive = Boolean(activeId && segCards.indexOf(activeId) !== -1);
          var chosenId = hasActive ? activeId : segCards[0];
          var cObj = cardMap[chosenId];
          var shouldShow = state.showAllHighlights || hasActive;
          if (shouldShow && cObj) {
            segEl.style.backgroundColor = cObj.color.bg;
            if (hasActive) {
              segEl.style.boxShadow = "inset 0 -2px 0 " + cObj.color.accent;
            }
          }
          if (activeId && !hasActive) {
            segEl.classList.add("dimmed");
          }
        } else if (activeId) {
          segEl.classList.add("dimmed");
        }
      });
    }

    function renderSourcePane() {
      var g = activeGroup();
      var anchor = g.sourceAnchor || {};
      var shortId = (g.sourceNoteId || "").slice(0, 8);
      document.getElementById("source-meta-tag").textContent =
        (shortId ? shortId + "…" : "") + (anchor.page ? " · p." + anchor.page : "");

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
          out += '<div class="extra-ctx-item"><div class="extra-ctx-label">[' +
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
      hydrateKatex(container);
      updateSourceHighlights();
      if (pane) pane.scrollTop = prevScrollTop;
    }

    function renderFrontPreview(card, cstate, cardKey) {
      var qText = (cstate.question || "").replace(/\r\n?/g, "\n").trim();
      var bText = (cstate.body || "").replace(/\r\n?/g, "\n").trim();
      var tryState = state.choiceTries[cardKey] || { picked: {}, revealed: false };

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

        var isRevealed = !state.maskMode || tryState.revealed;
        var hasWrongPick = Object.keys(tryState.picked).some(function (k) { return ansLetters.indexOf(k) === -1; });
        var hasRightPick = Object.keys(tryState.picked).some(function (k) { return ansLetters.indexOf(k) !== -1; });

        var ansBtnCls = "choice-ans-pill" + (isRevealed ? " revealed" : (hasWrongPick ? " wrong-hint" : ""));
        var ansText = isRevealed
          ? ((hasRightPick ? "✓ 正确 · " : "") + "答案：" + ansLetters.join(","))
          : (hasWrongPick ? "误选，点击重试或揭晓答案" : "点选选项自测 · 或点击揭晓");

        var ansHtml = ansLetters.length
          ? '<div class="choice-ans-bar"><button type="button" class="' + ansBtnCls + '" data-action="toggle-choice-ans" data-card-key="' + escHtml(cardKey) + '" data-ans="' + escHtml(ansLetters.join(",")) + '">' + escHtml(ansText) + "</button></div>"
          : "";

        var optsHtml = lines.slice(1).map(function (ln) {
          var om = ln.match(/^([A-D])\.\s+(.+)$/);
          if (!om) return "<div>" + renderMathAndMarkdown(ln, { inline: true }) + "</div>";
          var letter = om[1];
          var isCorr = ansLetters.indexOf(letter) !== -1;
          var wasPicked = Boolean(tryState.picked[letter]);
          var cls = "choice-opt" + (state.maskMode ? " interactive" : "");
          if (isCorr) cls += " is-correct";
          if (isRevealed && isCorr) cls += " revealed";
          if (wasPicked && isCorr) cls += " is-picked-right";
          if (wasPicked && !isCorr) cls += " is-picked-wrong";
          return '<li class="' + cls + '" data-action="pick-choice-opt" data-card-key="' + escHtml(cardKey) + '" data-opt-letter="' + escHtml(letter) + '" data-is-correct="' + (isCorr ? "1" : "0") + '">' +
            '<span class="choice-opt-letter">' + escHtml(letter) + '.</span><span>' + renderMathAndMarkdown(om[2], { inline: true }) + "</span></li>";
        }).join("");

        return '<div class="choice-q">' + renderMathAndMarkdown(qStem, { inline: true }) + "</div>" + ansHtml + '<ul class="choice-opts">' + optsHtml + "</ul>";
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
        var evalDotCls = card.evaluation.status === "通过" ? "ok" : (card.evaluation.status === "条件通过" ? "warn" : "block");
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

        var metaParts = [
          escHtml(typeLabel),
          '<span style="display:inline-flex;align-items:center;gap:4px;"><span class="status-dot ' + evalDotCls + '"></span>' + escHtml(card.evaluation.status) + "</span>"
        ];
        if (cs.edited) metaParts.push('<span style="color:var(--accent);font-weight:600;">已编辑</span>');
        if (unmatchedCnt > 0) metaParts.push('<span style="color:var(--danger);font-weight:600;">引用待核对(' + unmatchedCnt + ")</span>");

        var editBodyHtml = cs.editing
          ? '<div class="inline-edit"><div class="inline-edit-label">编辑脑图正文 / 闪卡背面（body）</div>' +
            '<textarea class="code-input" data-edit="body">' + escHtml(cs.body) + "</textarea></div>"
          : "";

        var editFrontHtml = (cs.editing && card.type !== "cloze")
          ? '<div class="inline-edit"><div class="inline-edit-label">编辑闪卡正面（question）</div>' +
            '<textarea class="code-input" data-edit="question">' + escHtml(cs.question) + "</textarea></div>"
          : "";

        var remarkHtml = cs.status === "revise"
          ? '<div class="remark-box"><div class="inline-edit-label" style="color:var(--warn);">AI 改写意见（将触发修订版二审）</div>' +
            '<textarea class="code-input" style="min-height:52px;" data-edit="remark" placeholder="例如：请拆分边界条件，或调整干扰项 B/C 的区分度…">' + escHtml(cs.aiRemark) + "</textarea></div>"
          : "";

        var reasonHtml = card.evaluation.reason
          ? "<span>评估：" + escHtml(card.evaluation.reason) + "</span>"
          : "<span></span>";

        var footVisible = Boolean(card.evaluation.reason || liveIssues.length > 0);

        row.innerHTML =
          '<div class="card-head">' +
            '<div class="card-id-title">' +
              '<span class="card-letter" style="background:' + card.color.accent + ';">' + escHtml(card.id) + "</span>" +
              '<span class="card-title-text">' + escHtml(card.title) + "</span>" +
              '<span class="card-meta-inline">' + metaParts.join(" · ") + "</span>" +
            "</div>" +
            '<div class="card-actions">' +
              '<div class="seg-group" role="group" aria-label="分流决策">' +
                '<button type="button" class="seg-opt keep' + (cs.status === "keep" ? " active" : "") + '" data-act="keep">保留</button>' +
                '<button type="button" class="seg-opt revise' + (cs.status === "revise" ? " active" : "") + '" data-act="revise">改写</button>' +
                '<button type="button" class="seg-opt drop' + (cs.status === "drop" ? " active" : "") + '" data-act="drop">舍弃</button>' +
              "</div>" +
              '<button type="button" class="btn' + (cs.editing ? " active" : "") + '" data-act="toggle-edit" style="padding:4px 10px;">' + (cs.editing ? "完成" : "编辑") + "</button>" +
              (cs.edited ? '<button type="button" class="btn btn-ghost" data-act="reset-edit" style="padding:4px 8px;">恢复原稿</button>' : "") +
            "</div>" +
          "</div>" +
          '<div class="card-cols">' +
            '<div class="card-col" data-prop-box="' + escHtml(card.id) + '">' +
              '<span class="anchor-dot" data-anchor-dot="' + escHtml(card.id) + '" style="background:' + card.color.accent + ';"></span>' +
              '<div class="mobile-col-label">陈述性命题（脑图正文 / 闪卡背面）</div>' +
              '<div class="md-render" data-body-preview="1">' + renderMathAndMarkdown(cs.body) + "</div>" +
              editBodyHtml +
            "</div>" +
            '<div class="card-col card-col-front">' +
              '<div class="mobile-col-label">' + (card.type === "cloze" ? "复习挖空预览" : "复习出题面（闪卡正面）") + "</div>" +
              '<div data-front-preview="1">' + renderFrontPreview(card, cs, key) + "</div>" +
              editFrontHtml +
            "</div>" +
          "</div>" +
          remarkHtml +
          '<div class="card-foot" style="' + (footVisible ? "" : "display:none;") + '">' +
            reasonHtml +
            '<span class="live-audit" data-live-audit="1" style="' + (liveIssues.length > 0 ? "" : "display:none;") + '">' +
              (liveIssues.length > 0 ? "格式提醒：" + escHtml(liveIssues.join("；")) : "") +
            "</span>" +
          "</div>";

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
          var sel = window.getSelection ? window.getSelection().toString().trim() : "";
          if (sel) return;
          state.pinnedCardId = (state.pinnedCardId === card.id) ? null : card.id;
          state.pinnedCovId = null;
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
              if (act === "revise") {
                var newRow = findByDataAttr(document, "data-card-id", card.id);
                var rta = newRow ? newRow.querySelector('[data-edit="remark"]') : null;
                if (rta) rta.focus();
              }
            } else if (act === "toggle-edit") {
              cs.editing = !cs.editing;
              renderCardsPane();
              scheduleConnectors();
            } else if (act === "reset-edit") {
              cs.question = card.question || "";
              cs.body = card.body || "";
              cs.edited = false;
              renderCardsPane();
              renderBottomStatus();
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
            if (frontPrev) frontPrev.innerHTML = renderFrontPreview(card, cs, key);
            var auditEl = row.querySelector("[data-live-audit]");
            if (auditEl) {
              var newIssues = auditCardClient(card, cs);
              auditEl.style.display = newIssues.length > 0 ? "inline" : "none";
              auditEl.textContent = newIssues.length > 0 ? ("格式提醒：" + newIssues.join("；")) : "";
              var footEl = row.querySelector(".card-foot");
              if (footEl) footEl.style.display = (card.evaluation.reason || newIssues.length > 0) ? "flex" : "none";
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
      var covItems = g.coverage || [];
      var counts = { all: covItems.length, keep: 0, supplement: 0, exclude: 0 };
      covItems.forEach(function (cov) {
        if (cov.disposition === "keep") counts.keep++;
        else if (cov.disposition === "supplement") counts.supplement++;
        else counts.exclude++;
      });

      var filtersEl = document.getElementById("cov-filters");
      filtersEl.innerHTML = "";
      var segGroup = document.createElement("div");
      segGroup.className = "seg-group";
      [
        { key: "all", label: "全部 " + counts.all },
        { key: "keep", label: "保留 " + counts.keep },
        { key: "supplement", label: "补充 " + counts.supplement },
        { key: "exclude", label: "排除 " + counts.exclude }
      ].forEach(function (f) {
        if (f.key !== "all" && counts[f.key] === 0) return;
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "seg-opt" + (state.coverageFilter === f.key ? " active" : "");
        btn.textContent = f.label;
        btn.addEventListener("click", function () {
          state.coverageFilter = f.key;
          renderCoverageAndDecisions();
        });
        segGroup.appendChild(btn);
      });
      filtersEl.appendChild(segGroup);

      var listEl = document.getElementById("coverage-list");
      listEl.innerHTML = "";
      var filtered = covItems.filter(function (cov) {
        if (state.coverageFilter === "all") return true;
        return cov.disposition === state.coverageFilter;
      });

      if (filtered.length === 0) {
        listEl.innerHTML = '<div style="font-size:13px; color:var(--ink-muted); padding:12px 4px;">当前筛选下暂无条目</div>';
      }

      filtered.forEach(function (cov) {
        var promoteKey = g.index + "::" + cov.id;
        var isPromoted = Boolean(state.covPromote[promoteKey]);
        var item = document.createElement("div");
        item.className = "cov-item" + (state.pinnedCovId === cov.id ? " active" : "") + (isPromoted ? " promoted" : "");
        item.setAttribute("data-cov-id", cov.id);

        var dispCls = cov.disposition === "keep" ? "keep" : (cov.disposition === "supplement" ? "supplement" : "exclude");
        var dispLabel = cov.disposition === "keep" ? ("保留 → " + (cov.targetCardIds || []).join(", ")) : (cov.disposition === "supplement" ? "补充" : "排除");
        var promoteHtml = cov.disposition !== "keep"
          ? '<div class="cov-promote-row"><button type="button" class="cov-promote-btn' + (isPromoted ? " active" : "") + '" data-promote-cov="' + escHtml(cov.id) + '">' +
            (isPromoted ? "✓ 已标记补卡" : "＋ 要求补卡") + "</button></div>"
          : "";

        item.innerHTML =
          '<div class="cov-meta-row">' +
            '<span class="cov-disp ' + dispCls + '">' + escHtml(dispLabel) + "</span>" +
            '<span class="cov-roles">' + escHtml(cov.cognitiveRole) + " · " + escHtml(cov.evidenceRole) + "</span>" +
          "</div>" +
          '<div class="cov-judge">' + renderMathAndMarkdown(cov.judgement, { inline: true, singleDollar: true }) + "</div>" +
          '<div class="cov-reason">' + renderMathAndMarkdown(cov.reason, { inline: true, singleDollar: true }) + "</div>" +
          promoteHtml;

        var promoteBtn = item.querySelector("[data-promote-cov]");
        if (promoteBtn) {
          promoteBtn.addEventListener("click", function (ev) {
            ev.stopPropagation();
            if (state.covPromote[promoteKey]) {
              delete state.covPromote[promoteKey];
            } else {
              state.covPromote[promoteKey] = true;
            }
            renderCoverageAndDecisions();
            renderBottomStatus();
          });
        }

        item.addEventListener("click", function () {
          if (cov.disposition === "keep" && (cov.targetCardIds || []).length > 0) {
            var cid = cov.targetCardIds[0];
            state.pinnedCardId = cid;
            state.pinnedCovId = null;
            listEl.querySelectorAll(".cov-item").forEach(function (r) { r.classList.remove("active"); });
            applyFocusVisuals();
            var targetRow = findByDataAttr(document, "data-card-id", cid);
            if (targetRow) targetRow.scrollIntoView({ behavior: "smooth", block: "center" });
            scrollSourceToCard(cid);
          } else {
            state.pinnedCardId = null;
            state.pinnedCovId = (state.pinnedCovId === cov.id) ? null : cov.id;
            listEl.querySelectorAll(".cov-item").forEach(function (r) {
              r.classList.toggle("active", r.getAttribute("data-cov-id") === state.pinnedCovId);
            });
            applyFocusVisuals();
            if (state.pinnedCovId) {
              var covEl = document.querySelector(".src-seg.cov-active");
              if (covEl) covEl.scrollIntoView({ behavior: "smooth", block: "center" });
            }
          }
        });
        listEl.appendChild(item);
      });
      hydrateKatex(document.getElementById("cov-drawer"));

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
          (b.sourceNoteId ? ' <span style="font-weight:400;font-size:13px;">(' + escHtml(b.sourceNoteId) + ")</span>" : "") + "</div>" +
          '<div style="font-size:13px;margin-bottom:6px;">' + escHtml(b.detail) + '</div><div class="q-opts">';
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
      updateSourceHighlights();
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
      var needsAi = Object.keys(state.covPromote).length > 0;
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
        var promotes = [];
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
        (g.coverage || []).forEach(function (cov) {
          if (state.covPromote[g.index + "::" + cov.id]) {
            promotes.push(cov.id + "：" + cov.judgement);
          }
        });
        lines.push("- **来源卡**：`" + (g.sourceNoteId || g.groupLabel) + "`");
        lines.push("  - 保留：" + (keeps.length ? keeps.join(", ") : "无"));
        if (drops.length) lines.push("  - 舍弃：" + drops.join(", "));
        if (revises.length) lines.push("  - 需 AI 改写：\n    - " + revises.join("\n    - "));
        if (promotes.length) lines.push("  - 要求从覆盖项补卡：\n    - " + promotes.join("\n    - "));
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
      var promoteCnt = Object.keys(state.covPromote).length;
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
      if (revCnt > 0 || promoteCnt > 0) {
        modeText = "将生成修订版 HTML 二审";
      } else if (keepCnt === 0) {
        modeText = "全部舍弃，不写入卡片";
      } else if (invalidKeepCnt > 0) {
        modeText = "存在 " + invalidKeepCnt + " 张保留卡有格式提醒";
      } else {
        modeText = "可直接校验并写入";
      }
      var promoteStr = promoteCnt > 0 ? (" · 补卡 " + promoteCnt) : "";
      document.getElementById("bottom-status").textContent =
        "本轮未写入 · 保留 " + keepCnt + " · 改写 " + revCnt + " · 舍弃 " + dropCnt + promoteStr + " · " + modeText;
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

    function moveActiveCard(delta) {
      var g = activeGroup();
      if (!g.cards || g.cards.length === 0) return;
      var curId = state.pinnedCardId;
      var idx = curId ? g.cards.findIndex(function (c) { return c.id === curId; }) : -1;
      var nextIdx = idx === -1 ? (delta > 0 ? 0 : g.cards.length - 1) : (idx + delta + g.cards.length) % g.cards.length;
      var nextCard = g.cards[nextIdx];
      state.pinnedCardId = nextCard.id;
      state.pinnedCovId = null;
      applyFocusVisuals();
      var targetRow = findByDataAttr(document, "data-card-id", nextCard.id);
      if (targetRow) targetRow.scrollIntoView({ behavior: "smooth", block: "center" });
      scrollSourceToCard(nextCard.id);
    }

    /* Event Bindings */
    document.getElementById("btn-mode-mask").addEventListener("click", function () {
      state.maskMode = true;
      renderHeader();
      renderCardsPane();
    });
    document.getElementById("btn-mode-plain").addEventListener("click", function () {
      state.maskMode = false;
      renderHeader();
      renderCardsPane();
    });
    document.getElementById("btn-hl-all").addEventListener("click", function () {
      state.showAllHighlights = true;
      renderHeader();
      updateSourceHighlights();
    });
    document.getElementById("btn-hl-focus").addEventListener("click", function () {
      state.showAllHighlights = false;
      renderHeader();
      updateSourceHighlights();
    });
    document.getElementById("btn-toggle-pf-detail").addEventListener("click", function () {
      state.showPreflightDetail = !state.showPreflightDetail;
      renderHeader();
    });
    document.getElementById("btn-toggle-coverage").addEventListener("click", function () {
      state.coverageOpen = !state.coverageOpen;
      renderHeader();
    });
    document.getElementById("btn-close-cov-drawer").addEventListener("click", function () {
      state.coverageOpen = false;
      renderHeader();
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
    document.getElementById("btn-kbd-help").addEventListener("click", function () {
      document.getElementById("kbd-modal").classList.add("open");
    });
    document.getElementById("btn-close-kbd").addEventListener("click", function () {
      document.getElementById("kbd-modal").classList.remove("open");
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

      var optEl = ev.target.closest('[data-action="pick-choice-opt"]');
      if (optEl && state.maskMode) {
        var cKey = optEl.getAttribute("data-card-key");
        var letter = optEl.getAttribute("data-opt-letter");
        var isCorr = optEl.getAttribute("data-is-correct") === "1";
        var ts = state.choiceTries[cKey] || { picked: {}, revealed: false };
        ts.picked[letter] = true;
        if (isCorr) ts.revealed = true;
        state.choiceTries[cKey] = ts;
        var g = activeGroup();
        var cardId = cKey.split("::")[1];
        var card = g.cards.find(function (c) { return c.id === cardId; });
        var box = optEl.closest("[data-front-preview]");
        if (card && box) {
          box.innerHTML = renderFrontPreview(card, state.cardStates[cKey], cKey);
          hydrateKatex(box);
          scheduleConnectors();
        }
        return;
      }

      var choiceAns = ev.target.closest('[data-action="toggle-choice-ans"]');
      if (choiceAns) {
        var cKey2 = choiceAns.getAttribute("data-card-key");
        if (cKey2 && state.choiceTries[cKey2]) {
          state.choiceTries[cKey2].revealed = !state.choiceTries[cKey2].revealed;
          var g2 = activeGroup();
          var cardId2 = cKey2.split("::")[1];
          var card2 = g2.cards.find(function (c) { return c.id === cardId2; });
          var box2 = choiceAns.closest("[data-front-preview]");
          if (card2 && box2) {
            box2.innerHTML = renderFrontPreview(card2, state.cardStates[cKey2], cKey2);
            hydrateKatex(box2);
            scheduleConnectors();
          }
        }
      }
    });

    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") {
        if (document.activeElement && document.activeElement.matches("input, textarea")) {
          document.activeElement.blur();
          return;
        }
        state.pinnedCardId = null;
        state.pinnedCovId = null;
        if (state.coverageOpen) {
          state.coverageOpen = false;
          renderHeader();
        }
        document.getElementById("reply-modal").classList.remove("open");
        document.getElementById("kbd-modal").classList.remove("open");
        applyFocusVisuals();
        return;
      }

      if (ev.target && ev.target.closest && ev.target.closest("input, textarea, [contenteditable]")) return;
      if (ev.metaKey || ev.ctrlKey || ev.altKey) return;

      var keyLower = ev.key.toLowerCase();
      if (keyLower === "j" || ev.key === "ArrowDown") {
        ev.preventDefault();
        moveActiveCard(1);
      } else if (keyLower === "k" || ev.key === "ArrowUp") {
        ev.preventDefault();
        moveActiveCard(-1);
      } else if (keyLower === "m") {
        state.maskMode = !state.maskMode;
        renderHeader();
        renderCardsPane();
      } else if (keyLower === "h") {
        state.showAllHighlights = !state.showAllHighlights;
        renderHeader();
        updateSourceHighlights();
      } else if (keyLower === "c") {
        state.coverageOpen = !state.coverageOpen;
        renderHeader();
      } else if (ev.key === "?") {
        document.getElementById("kbd-modal").classList.toggle("open");
      } else if (["1", "2", "3", "e", " "].indexOf(keyLower) !== -1) {
        var g = activeGroup();
        var targetId = state.pinnedCardId || state.hoveredCardId || (g.cards[0] && g.cards[0].id);
        if (!targetId) return;
        var cardObj = g.cards.find(function (c) { return c.id === targetId; });
        var cKey = g.index + "::" + targetId;
        var cs = state.cardStates[cKey];
        if (!cardObj || !cs) return;
        if (keyLower === "1" || keyLower === "2" || keyLower === "3") {
          cs.status = keyLower === "1" ? "keep" : (keyLower === "2" ? "revise" : "drop");
          renderCardsPane();
          renderBottomStatus();
          scheduleConnectors();
          if (cs.status === "revise") {
            var rEl = findByDataAttr(document, "data-card-id", targetId);
            var taEl = rEl ? rEl.querySelector('[data-edit="remark"]') : null;
            if (taEl) taEl.focus();
          }
        } else if (keyLower === "e") {
          ev.preventDefault();
          cs.editing = !cs.editing;
          renderCardsPane();
          scheduleConnectors();
        } else if (ev.key === " ") {
          ev.preventDefault();
          var cardRow = findByDataAttr(document, "data-card-id", targetId);
          if (!cardRow) return;
          if (cardObj.type === "choice") {
            state.choiceTries[cKey].revealed = !state.choiceTries[cKey].revealed;
            var fBox = cardRow.querySelector("[data-front-preview]");
            if (fBox) {
              fBox.innerHTML = renderFrontPreview(cardObj, cs, cKey);
              hydrateKatex(fBox);
            }
          } else if (cardObj.type === "cloze") {
            cardRow.querySelectorAll(".cloze-mask").forEach(function (el) { el.classList.toggle("revealed"); });
          }
        }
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
