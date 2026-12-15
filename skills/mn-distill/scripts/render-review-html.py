#!/usr/bin/env python3
"""Render an interactive 3-column HTML review gate for mn-distill."""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
PAPER_LOCAL_REF_RE = re.compile(
    r"(?:(?:目标函数|位置约束|约束|不等式|公式|方程|(?<![方模形格])式|\b(?i:Constraint|Equation|Eq\.?|Inequality|Objective))\s*[（(]\s*\d{1,3}[a-z]?\s*[）)]|(?:定理|命题|引理|推论|位置约束|约束|不等式|公式|目标函数)\s*\d{1,3}[a-z]?(?![\d.%个项类种条步维行列层组次倍分秒年月日页])|\b(?i:Constraint|Equation|Eq\.?|Proposition|Theorem|Lemma|Corollary)\s+\d{1,3}[a-z]?\b)"
)
AUTHOR_LOCAL_LABEL_RE = re.compile(
    r"(?:(?:模型|算法|方法|方案)\s*(?P<zh_code>[A-Z]\d{1,2}|[A-Z](?![a-zA-Z*+])|[一二三四五六七八九十])(?![\d.%个项类种条步维行列层组次倍])|\b(?i:Model|Formulation|Algorithm|Method|Heuristic|Procedure)\s+(?P<en_code>[A-Z]\d{1,2}|[A-Z](?![a-zA-Z*+])|\d{1,2})\b)"
)
FOOTNOTE_DEF_RE = re.compile(r"^\[\^\d+\]:.*$", re.MULTILINE)
INVERTED_CAUSE_RE = re.compile(r"(?:这也|这正是|这就是)[^。\n]{2,40}的原因")
LIST_OR_OPTION_LINE_RE = re.compile(r"^\s*(?:[-*+]\s|\d+[.)、]\s|[A-D]\.\s|Q:\s|\$\$)")
MAX_PROSE_SENTENCE_CHARS = 120
QA_QUESTION_MAX_CHARS = 65
QA_MAX_BOLD_SPANS = 3
QA_MAX_BOLD_CHARS = 60
CLOZE_MAX_MAIN_CHARS = 100
CLOZE_MAX_BLANK_CHARS = 20
CHOICE_MAX_FRONT_CHARS = 160
SET_ENUM_Q_RE = re.compile(r"(?:哪[三四五六七八九十几]\s*[项个类种条步]|列出全部|包括哪(?:些|几))")
COMPOUND_Q_RE = re.compile(
    r"(?:分别[^。？！?\n]*(?:什么|哪|如何|为何|有何)|(?:什么|哪|如何|为何|有何)[^。？！?\n]*[，,；;][^。？！?\n]*(?:什么|哪|如何|为何|有何))"
)


def _clean_prose_len(text: str) -> int:
    cleaned = re.sub(r"\$\$[^$]*?\$\$|\$[^$\n]+\$|\[\^\d+\]|\*\*|`", "", text or "")
    return len(re.sub(r"\s+", " ", cleaned).strip())


def _check_qa_atomicity(question: str, body: str, label: str, warnings: list[str]) -> None:
    if question:
        if len(re.findall(r"[?？]", question)) >= 2:
            warnings.append(
                f"{label}: QA question contains multiple question marks; split compound questions into separate atomic cards"
            )
        if SET_ENUM_Q_RE.search(question):
            warnings.append(
                f"{label}: QA question asks for a multi-item set/enumeration; keep unordered sets ≤ 2–3 items, split into atomic cards, or mark skipReviewDeck"
            )
        if COMPOUND_Q_RE.search(question):
            warnings.append(
                f"{label}: QA question asks multiple dimensions at once; consider splitting into single-target atomic cards"
            )
        q_len = _clean_prose_len(question)
        if q_len > QA_QUESTION_MAX_CHARS:
            warnings.append(
                f"{label}: QA question is long ({q_len} chars > {QA_QUESTION_MAX_CHARS}); use a concise context tag + single short question while keeping full self-containment on the back"
            )
    main_body = FOOTNOTE_DEF_RE.sub("", body or "")
    bold_spans = re.findall(r"\*\*([^*\n]+)\*\*", main_body)
    if len(bold_spans) > QA_MAX_BOLD_SPANS:
        warnings.append(
            f"{label}: QA back has {len(bold_spans)} bold spans (>{QA_MAX_BOLD_SPANS}); keep bold core recall targets to 1–2 focused points"
        )
    bold_chars = sum(_clean_prose_len(s) for s in bold_spans)
    if bold_chars > QA_MAX_BOLD_CHARS:
        warnings.append(
            f"{label}: QA back bold core text is long ({bold_chars} chars > {QA_MAX_BOLD_CHARS}); keep recalled core minimal while leaving context unbolded"
        )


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


def _find_direct_span(text: str, quote: str) -> tuple[int, int] | None:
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


def find_quote_span(text: str, quote: str) -> tuple[int, int] | None:
    if not text or not quote:
        return None

    direct = _find_direct_span(text, quote)
    if direct is not None:
        return direct

    # Support compact range-anchor syntax: "start anchor…end anchor" or "start anchor...end anchor"
    stripped = re.sub(r"^(?:\.\.\.|…)+\s*|\s*(?:\.\.\.|…)+$", "", quote).strip()
    parts = re.split(r"\s*(?:…|\.\.\.)\s*", stripped, maxsplit=1)
    if len(parts) == 2:
        head, tail = parts[0].strip(), parts[1].strip()
        if len(head) >= 2 and len(tail) >= 2:
            head_span = _find_direct_span(text, head)
            if head_span is not None:
                tail_span = _find_direct_span(text[head_span[1] :], tail)
                if tail_span is not None:
                    return (head_span[0], head_span[1] + tail_span[1])
    return None


def _normalize_source_items(raw_sources: Any) -> list[dict[str, Any]]:
    if not raw_sources:
        return []
    if isinstance(raw_sources, str):
        raw_sources = [raw_sources]
    out: list[dict[str, Any]] = []
    for item in raw_sources:
        if isinstance(item, str):
            out.append({"excerptIndex": 0, "quote": item, "role": "当前摘录"})
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            loc, q = item[0], str(item[1] or "")
            if isinstance(loc, int):
                out.append({"excerptIndex": loc, "quote": q, "role": "当前摘录"})
            else:
                out.append({"contextId": str(loc), "quote": q, "role": "补充上下文"})
        elif isinstance(item, dict):
            out.append(dict(item))
    return out


def _split_markdown_blocks(body: str) -> list[str]:
    parts = re.split(r"\n\s*\n", body.strip(), maxsplit=1)
    return [p.strip() for p in parts]


def _check_common_mechanics(
    text: str, label: str, field_name: str, issues: list[str], warnings: list[str], footnote_defs: str = ""
) -> None:
    if re.search(r"^#\s", text, re.MULTILINE):
        issues.append(f"{label}: {field_name} must not contain Markdown heading lines")
    if LABEL_PREFIX_RE.search(text):
        issues.append(f"{label}: {field_name} contains leftover review-template label ('正面：' or '背面：')")
    if PAREN_MATH_RE.search(text):
        issues.append(f"{label}: {field_name} uses '\\(' or '\\)' math delimiters; use '$...$' (inline) or '$$...$$' (display) instead")
    if CLOZE_SYNTAX_RE.search(text):
        issues.append(f"{label}: {field_name} uses unsupported '{{{{cN::…}}}}' syntax")
    local_refs = list(dict.fromkeys(m.group(0).strip() for m in PAPER_LOCAL_REF_RE.finditer(text)))
    if local_refs:
        warnings.append(
            f"{label}: {field_name} contains paper-local numbering reference ({', '.join(local_refs)}); "
            "consider replacing with self-contained formula or description"
        )

    main_text = FOOTNOTE_DEF_RE.sub("", text)
    unexplained: list[str] = []
    for m in AUTHOR_LOCAL_LABEL_RE.finditer(main_text):
        full = m.group(0).strip()
        code = (m.group("zh_code") or m.group("en_code") or "").strip()
        if re.match(r"^[A-Z]\d{1,2}$", code):
            explained = bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(code)}(?![A-Za-z0-9])", footnote_defs))
        else:
            explained = full.lower() in footnote_defs.lower()
        if not explained and full not in unexplained:
            unexplained.append(full)
    if unexplained:
        warnings.append(
            f"{label}: {field_name} contains unexplained author-coined local label ({', '.join(unexplained)}); "
            "prefer generic domain phrasing or explain its source in a footnote"
        )

    if field_name == "body":
        inv = INVERTED_CAUSE_RE.search(main_text)
        if inv:
            warnings.append(
                f"{label}: {field_name} uses inverted tail-cause phrasing ('{inv.group(0)}'); "
                "prefer cause-first or claim-first phrasing"
            )

        max_sent_len = 0
        for raw_line in main_text.splitlines():
            stripped = raw_line.strip()
            if not stripped or LIST_OR_OPTION_LINE_RE.match(stripped):
                continue
            cleaned = re.sub(r"\$\$[^$]*?\$\$|\$[^$\n]+\$|\[\^\d+\]|\*\*", "", stripped)
            for sent in re.split(r"[。！？!?]", cleaned):
                slen = len(sent.strip())
                if slen > max_sent_len:
                    max_sent_len = slen
        if max_sent_len > MAX_PROSE_SENTENCE_CHARS:
            warnings.append(
                f"{label}: {field_name} contains a long single prose sentence ({max_sent_len} chars > {MAX_PROSE_SENTENCE_CHARS}); "
                "consider splitting multi-step causal chains into a claim-first sentence plus numbered steps"
            )


def audit_card_mechanics(card: dict[str, Any], label: str) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []

    body = (card.get("body") or "").strip()
    if not body:
        issues.append(f"{label}: body is empty")
        return issues, warnings

    footnote_defs = "\n".join(FOOTNOTE_DEF_RE.findall(body))
    _check_common_mechanics(body, label, "body", issues, warnings, footnote_defs)

    raw_q = card.get("question")
    has_question = isinstance(raw_q, str) and raw_q.strip() != ""
    question = raw_q.strip() if has_question else ""
    if raw_q is not None and not isinstance(raw_q, str):
        issues.append(f"{label}: question must be a string when provided")
    elif isinstance(raw_q, str) and not has_question:
        issues.append(f"{label}: question must be non-empty when provided")
    elif has_question:
        _check_common_mechanics(question, label, "question", issues, warnings, footnote_defs)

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
        front_len = _clean_prose_len(question)
        if front_len > CHOICE_MAX_FRONT_CHARS:
            warnings.append(
                f"{label}: Choice front is long ({front_len} chars > {CHOICE_MAX_FRONT_CHARS}); keep stem and options concise or convert to split QA"
            )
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
        _check_qa_atomicity(question, body, label, warnings)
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
                front_lines = [header]
                for line in lines[1:]:
                    if ANSWER_LINE_RE.match(line):
                        issues.append(f"{label}: Choice must not contain a standalone 'Answer:' line")
                        continue
                    if line.startswith("解析："):
                        exp_found = bool(line[len("解析：") :].strip())
                        continue
                    front_lines.append(line)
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
                front_len = _clean_prose_len(" ".join(front_lines))
                if front_len > CHOICE_MAX_FRONT_CHARS:
                    warnings.append(
                        f"{label}: Choice front is long ({front_len} chars > {CHOICE_MAX_FRONT_CHARS}); keep stem and options concise or convert to split QA"
                    )
        else:
            blocks = _split_markdown_blocks(body)
            if len(blocks) > 1 and ("?" in blocks[0] or "？" in blocks[0]):
                if not BOLD_RE.search(blocks[1]):
                    issues.append(f"{label}: QA answer has no bold core information")
                _check_qa_atomicity(blocks[0], blocks[1], label, warnings)
            else:
                blanks = re.findall(r"\*\*([^*\n]+)\*\*", body)
                if not blanks:
                    issues.append(f"{label}: Cloze contains no '**…**' blank")
                elif len(blanks) > 3:
                    warnings.append(f"{label}: Cloze has {len(blanks)} bold blanks (>3)")
                if not bool(card.get("skipReviewDeck", False)):
                    main_text = FOOTNOTE_DEF_RE.sub("", body).strip()
                    main_len = _clean_prose_len(main_text)
                    if main_len > CLOZE_MAX_MAIN_CHARS:
                        warnings.append(
                            f"{label}: Cloze main sentence is long ({main_len} chars > {CLOZE_MAX_MAIN_CHARS}); shorten it or route to split QA so the flashcard front stays concise"
                        )
                    max_blank_len = max((_clean_prose_len(b) for b in blanks), default=0)
                    if max_blank_len > CLOZE_MAX_BLANK_CHARS:
                        warnings.append(
                            f"{label}: Cloze contains a long blank ({max_blank_len} chars > {CLOZE_MAX_BLANK_CHARS}); shorten the blank or convert to split QA"
                        )
                    if FOOTNOTE_DEF_RE.search(body):
                        warnings.append(
                            f"{label}: Cloze contains footnote definitions that appear on the front; prefer routing footnote-dependent propositions to split QA"
                        )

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
    is_pure_mindmap = bool(note.get("isPureMindmapNote"))
    anchor = note.get("sourceAnchor") or {}
    meta = note.get("metadata") or {}
    meta_ok = bool(meta.get("complete"))
    ref_match = meta.get("referenceMatchesSource")
    meta_status = "ok" if (meta_ok and ref_match is not False) else "block"
    if ref_match is False:
        meta_detail = f"Reference 与源文档笔记本（{meta.get('sourceNotebookTitle')}）不一致，疑似放错子脑图"
    elif meta_ok:
        meta_detail = "Reference / Section / Topic 完整"
    elif meta.get("adjacentCandidate"):
        meta_detail = "缺失，存在相邻可复制元数据"
    else:
        meta_detail = "缺少完整元数据评论"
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

    items = [
            {
                "key": "anchor",
                "label": "页面锚点",
                "status": "ok" if (anchor_ok or is_pure_mindmap) else "block",
                "detail": f"page={anchor.get('page')}"
                if anchor_ok
                else ("纯脑图笔记（无文档页码，将走 notes/create）" if is_pure_mindmap else "缺少可用文档页面锚点"),
            },
            {
                "key": "metadata",
                "label": "元数据评论",
                "status": meta_status,
                "detail": meta_detail,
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
        ]
    formula_warnings = note.get("formulaWarnings") or []
    if formula_warnings:
        items.append(
            {
                "key": "formulaWarnings",
                "label": "公式提取疑似错乱",
                "status": "warn",
                "detail": f"检出 {len(formula_warnings)} 处疑似 PDF 公式乱序，建议用 fetch-pages.sh 核对原书页或页图",
            }
        )
    return {
        "available": True,
        "items": items,
    }


def _synthesize_blocker(source_note_id: str, idx: int, msg: str) -> dict[str, Any]:
    if "放错子脑图" in msg or "源文档笔记本" in msg:
        opts = [
            "暂停写入，先将源卡迁移至正确子脑图并整改 Reference / Section",
            "确认当前 Reference 无误，忽略此提示并继续写入",
        ]
    elif "元数据评论" in msg:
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
    pf_notes: dict[str, dict[str, Any]] = {}
    pf_note_order: list[str] = []
    if preflight and isinstance(preflight.get("notes"), list):
        for n in preflight["notes"]:
            nid = clean_note_id(n.get("noteid", ""))
            if nid:
                pf_notes[nid] = n
                pf_note_order.append(nid)

    raw_groups = draft.get("groups")
    if not isinstance(raw_groups, list):
        default_nid = draft.get("sourceNoteId") or (pf_note_order[0] if len(pf_note_order) == 1 else "")
        raw_groups = [
            {
                "sourceNoteId": default_nid,
                "groupLabel": draft.get("groupLabel") or draft.get("title") or "",
                "excerpts": draft.get("excerpts"),
                "extraContext": draft.get("extraContext", []),
                "coverage": draft.get("coverage"),
                "excluded": draft.get("excluded"),
                "cards": draft.get("cards", []),
            }
        ]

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
        elif pf_note and isinstance(pf_note.get("comments"), list):
            meta_txt = (pf_note.get("metadata") or {}).get("text") or ""
            body_comments = [
                c for c in pf_note["comments"]
                if (c.get("text") or "").strip() and c.get("text") != meta_txt
            ]
            excerpts = [
                {"index": idx, "text": c.get("text", "")}
                for idx, c in enumerate(body_comments)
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
            raw_card_sources = _normalize_source_items(c.get("sources") if c.get("sources") is not None else c.get("quotes"))
            for s_idx, src in enumerate(raw_card_sources):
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

            raw_img_ids = [clean_note_id(str(x)) for x in (c.get("imageNoteIds") or []) if str(x).strip()]
            img_ids_out = [x for x in dict.fromkeys(raw_img_ids) if x]
            cards_out.append(
                {
                    "id": cid,
                    "title": c.get("title") or f"候选 {cid}",
                    "type": ctype,
                    "question": c.get("question"),
                    "body": c.get("body") or "",
                    "imageNoteIds": img_ids_out,
                    "skipReviewDeck": bool(c.get("skipReviewDeck", False)),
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
        raw_coverage = list(g.get("coverage") or [])
        for ex_item in g.get("excluded") or []:
            if isinstance(ex_item, dict):
                raw_coverage.append(
                    {
                        **ex_item,
                        "disposition": ex_item.get("disposition") or "exclude",
                    }
                )
        for v_idx, cov in enumerate(raw_coverage):
            cov_id = str(cov.get("id") or f"cov-{v_idx+1}")
            disp = cov.get("disposition") or "keep"
            cov_sources_out: list[dict[str, Any]] = []
            raw_cov_sources = _normalize_source_items(cov.get("sources") if cov.get("sources") is not None else cov.get("quotes"))
            for src in raw_cov_sources:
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
                    "judgement": cov.get("judgement") or cov.get("title") or "",
                    "evidenceRole": cov.get("evidenceRole") or "当前摘录",
                    "cognitiveRole": cov.get("cognitiveRole") or cov.get("role") or "",
                    "disposition": disp,
                    "targetCardIds": [str(x) for x in (cov.get("targetCardIds") or [])],
                    "reason": cov.get("reason") or "",
                    "sources": cov_sources_out,
                }
            )

        # Auto-synthesize keep coverage items for any card not already explicitly covered
        covered_keep_ids: set[str] = set()
        for cov in cov_out:
            if cov.get("disposition") == "keep":
                covered_keep_ids.update(cov.get("targetCardIds") or [])
        auto_keep_cov: list[dict[str, Any]] = []
        for raw_c, built_c in zip(raw_cards, cards_out):
            cid = built_c["id"]
            if cid in covered_keep_ids:
                continue
            c_sources = built_c.get("sources") or []
            ev_role = raw_c.get("evidenceRole") or (c_sources[0].get("role") if c_sources else "当前摘录")
            eval_reason = ""
            if isinstance(built_c.get("evaluation"), dict):
                eval_reason = built_c["evaluation"].get("reason") or ""
            auto_keep_cov.append(
                {
                    "id": f"cov-{cid}",
                    "judgement": raw_c.get("judgement") or built_c.get("title") or f"候选 {cid}",
                    "evidenceRole": ev_role,
                    "cognitiveRole": raw_c.get("cognitiveRole") or raw_c.get("role") or "",
                    "disposition": "keep",
                    "targetCardIds": [cid],
                    "reason": raw_c.get("reason") or eval_reason or "核心独立判断",
                    "sources": c_sources,
                }
            )
        if auto_keep_cov:
            cov_out = auto_keep_cov + cov_out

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
                "formulaWarnings": (pf_note or {}).get("formulaWarnings") or [],
                "excerpts": excerpts_segmented,
                "excerptImages": (pf_note or {}).get("excerptImages") or [],
                "extraContext": contexts_segmented,
                "coverage": cov_out,
                "cards": cards_out,
            }
        )

    all_blockers = user_blockers + synthesized_blockers
    decisions_out = {
        "blockers": all_blockers,
    }

    auto_scope = ""
    if not draft.get("scope") and processed_groups:
        g0 = processed_groups[0]
        pf0 = pf_notes.get(g0["sourceNoteId"]) or {}
        ss = g0.get("studySetTitle") or ""
        sec = g0.get("section") or ""
        pt = (pf0.get("treeContext") or {}).get("parentTitle") or ""
        pg = (g0.get("sourceAnchor") or {}).get("page")
        parts_s = [p for p in [f"学习集「{ss}」" if ss else "", sec, pt] if p]
        auto_scope = " · ".join(parts_s[:2]) + (f" > {parts_s[2]}" if len(parts_s) > 2 else "")
        if pg is not None:
            auto_scope = f"{auto_scope}（p.{pg}）" if auto_scope else f"p.{pg}"

    payload = {
        "title": draft.get("title") or (processed_groups[0]["groupLabel"] if processed_groups else "") or "MarginNote 蒸馏候选评审",
        "scope": draft.get("scope") or auto_scope or "未指定范围",
        "promptVersion": str(draft.get("promptVersion") or "5.6"),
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
      --shadow-md: 0 8px 24px rgba(17, 24, 39, 0.07);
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
      max-width: 1520px;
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
    .hdr-progress {
      font-size: var(--text-sm);
      font-weight: 600;
      color: var(--ink-secondary);
      padding: 0 4px;
      white-space: nowrap;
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
    .btn-ok {
      background: var(--ok);
      color: #fff;
      border-color: var(--ok);
      font-weight: 600;
    }
    .btn-ok:hover {
      background: #166534;
      border-color: #166534;
    }
    .btn-warn {
      background: var(--warn);
      color: #fff;
      border-color: var(--warn);
      font-weight: 600;
    }
    .btn-warn:hover {
      background: #92400E;
      border-color: #92400E;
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

    /* Main Page Container */
    .page-wrap {
      max-width: 1520px;
      margin: 22px auto 88px;
      padding: 0 24px;
    }

    /* Stage 1 (Source + Proposition) & Stage 2 (Centered Blind Question) */
    .stage-workspace {
      position: relative;
      display: grid;
      grid-template-columns: minmax(340px, 42%) 1fr;
      gap: 28px;
      align-items: start;
    }
    .stage-workspace.is-blind-stage {
      display: block;
      max-width: 780px;
      margin: 0 auto;
    }
    .stage-workspace.is-blind-stage .source-pane,
    .stage-workspace.is-blind-stage #connector-svg {
      display: none;
    }

    .source-pane {
      background: var(--bg-surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      box-shadow: var(--shadow-sm);
      max-height: 520px;
      overflow-y: auto;
      z-index: 2;
    }
    .pane-head {
      padding: 11px 18px;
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
    .src-seg.dimmed { opacity: 0.34; }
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

    /* Single-Card Stage */
    .stage-pane {
      position: relative;
      z-index: 2;
      min-width: 0;
    }
    .stage-card {
      background: var(--bg-surface);
      border: 1px solid var(--border);
      border-left-width: 3px;
      border-radius: var(--radius);
      box-shadow: var(--shadow-md);
      overflow: hidden;
    }
    .stage-head {
      padding: 13px 20px;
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
      min-width: 24px;
      height: 24px;
      padding: 0 7px;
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

    .stage-body {
      position: relative;
      padding: 22px 24px;
      min-height: 150px;
      font-size: var(--text-lg);
      line-height: 1.85;
    }
    .anchor-dot {
      position: absolute;
      left: -6px;
      top: 28px;
      width: 10px;
      height: 10px;
      border-radius: 50%;
      border: 2px solid #fff;
      box-shadow: 0 0 0 1px rgba(17, 24, 39, 0.16);
    }

    /* Stage 2 On-Demand Flip Reveal */
    .flip-reveal {
      margin-top: 18px;
      padding-top: 16px;
      border-top: 1px dashed var(--border-strong);
      font-size: var(--text-base);
      line-height: 1.75;
    }
    .flip-title {
      font-size: var(--text-sm);
      font-weight: 600;
      color: var(--ink-muted);
      margin-bottom: 8px;
    }
    .flip-excerpt {
      margin-top: 12px;
      padding-top: 10px;
      border-top: 1px solid var(--border);
    }
    .flip-excerpt summary {
      cursor: pointer;
      font-size: var(--text-sm);
      font-weight: 600;
      color: var(--ink-secondary);
      user-select: none;
    }
    .flip-quote {
      margin-top: 8px;
      padding: 10px 14px;
      border-radius: 7px;
      background: var(--bg-canvas);
      font-family: var(--font-serif);
      font-size: var(--text-base);
      line-height: 1.8;
      color: var(--ink);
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
      margin-top: 14px;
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
      margin-bottom: 12px;
    }
    .choice-ans-bar {
      margin-bottom: 12px;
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
      padding: 3px 11px;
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
      gap: 7px;
    }
    .choice-opt {
      padding: 8px 12px;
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

    /* Inline Editor */
    .inline-edit {
      margin-top: 16px;
      padding-top: 14px;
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

    /* Centered Review Console Below Workspace */
    .review-console {
      max-width: 780px;
      margin: 22px auto 0;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 12px;
    }
    .stage-stepper {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      font-size: var(--text-sm);
      color: var(--ink-muted);
    }
    .step-pill {
      padding: 2px 10px;
      border-radius: 999px;
      font-weight: 500;
      background: var(--bg-subtle);
      color: var(--ink-secondary);
    }
    .step-pill.active {
      background: var(--ink);
      color: #fff;
      font-weight: 600;
    }
    .step-pill.passed {
      background: var(--ok-soft);
      color: var(--ok);
      font-weight: 600;
    }
    .stage-done-banner {
      width: 100%;
      padding: 10px 16px;
      border-radius: 9px;
      border: 1px solid #A7F3D0;
      background: var(--ok-soft);
      color: var(--ok);
      font-size: var(--text-sm);
      font-weight: 600;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }
    .console-eval {
      text-align: center;
      font-size: var(--text-sm);
      color: var(--ink-secondary);
      line-height: 1.55;
    }
    .live-audit {
      display: block;
      margin-top: 4px;
      color: var(--danger);
      font-weight: 500;
    }
    .console-bar {
      width: 100%;
      background: var(--bg-surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 11px 16px;
      box-shadow: var(--shadow-sm);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }
    .anki-center {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }
    .kbd-hint {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 11px;
      opacity: 0.78;
      padding: 1px 5px;
      border-radius: 4px;
      background: rgba(0, 0, 0, 0.08);
    }
    .btn-ok .kbd-hint {
      background: rgba(255, 255, 255, 0.22);
      opacity: 1;
    }

    /* Centered Reason Composer */
    .console-reason {
      width: 100%;
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 14px 18px;
      box-shadow: var(--shadow-sm);
      text-align: left;
    }
    .console-reason.revise {
      background: var(--warn-soft);
      border-color: #FDE68A;
    }
    .console-reason.drop {
      background: #FFF8F8;
      border-color: #FECACA;
    }
    .reason-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      margin-bottom: 8px;
      font-size: var(--text-sm);
      font-weight: 600;
    }
    .console-reason.revise .reason-head { color: var(--warn); }
    .console-reason.drop .reason-head { color: var(--danger); }
    .reason-chips {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-bottom: 8px;
    }
    .reason-chip {
      appearance: none;
      border: 1px solid var(--border-strong);
      background: var(--bg-surface);
      color: var(--ink-secondary);
      font-family: inherit;
      font-size: var(--text-sm);
      padding: 3px 9px;
      border-radius: 6px;
      cursor: pointer;
      transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
    }
    .reason-chip:hover {
      border-color: var(--ink);
      color: var(--ink);
    }
    .reason-actions {
      margin-top: 8px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-wrap: wrap;
    }
    .reason-error {
      font-size: var(--text-sm);
      color: var(--danger);
      font-weight: 600;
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
      margin-top: 20px;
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
      max-width: 1520px;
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

    /* Modals */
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
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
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
      .stage-workspace { grid-template-columns: 1fr; gap: 16px; }
      .source-pane { max-height: 300px; }
      #connector-svg { display: none; }
      .console-bar { justify-content: center; }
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
          <span class="hdr-progress" id="hdr-progress"></span>
          <button class="btn" id="btn-toggle-pf-detail" type="button"></button>
          <div class="seg-group" id="seg-mask-wrap" role="group" aria-label="预览模式" style="display:none;">
            <button class="seg-opt active" id="btn-mode-mask" type="button">遮罩</button>
            <button class="seg-opt" id="btn-mode-plain" type="button">明文</button>
          </div>
          <div class="seg-group" id="seg-hl-wrap" role="group" aria-label="高亮模式">
            <button class="seg-opt active" id="btn-hl-focus" type="button">聚焦</button>
            <button class="seg-opt" id="btn-hl-all" type="button">全标</button>
          </div>
        </div>
      </div>
      <div class="pf-tray" id="preflight-detail" style="display:none;"></div>
      <div class="group-tabs" id="group-tabs" style="display:none;"></div>
      <div class="alert-banner" id="global-alert" style="display:none;"></div>
    </div>
  </header>

  <main class="page-wrap">
    <section class="stage-workspace" id="workspace">
      <svg id="connector-svg"></svg>
      <aside class="source-pane" id="source-pane">
        <div class="pane-head">
          <span class="pane-title">原文摘录</span>
          <span class="pane-meta" id="source-meta-tag"></span>
        </div>
        <div class="source-body" id="source-content"></div>
      </aside>
      <div class="stage-pane" id="stage-pane"></div>
    </section>

    <section class="review-console" id="review-console"></section>

    <section class="bottom-section">
      <div class="section-card" id="decisions-card" style="display:none;">
        <h2>前置阻塞处理</h2>
        <div id="decisions-container"></div>
      </div>
    </section>
  </main>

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
    <div class="modal-box" style="width:min(560px, 100%);">
      <div style="display:flex; justify-content:space-between; align-items:center;">
        <strong>双阶段快审快捷键</strong>
        <button class="btn btn-ghost" id="btn-close-kbd" type="button">关闭</button>
      </div>
      <div class="kbd-grid">
        <div class="kbd-row"><span>阶段1进问题 / 阶段2进下卡</span><span><kbd>Space</kbd></span></div>
        <div class="kbd-row"><span>全部审完后再按 Space</span><span>复制并回传会话</span></div>
        <div class="kbd-row"><span>阶段2 翻转核对命题</span><span><kbd>V</kbd></span></div>
        <div class="kbd-row"><span>改命题 / 改问题（填原因）</span><span><kbd>2</kbd> / <kbd>N</kbd></span></div>
        <div class="kbd-row"><span>标记舍弃并下一张</span><span><kbd>3</kbd> / <kbd>X</kbd></span></div>
        <div class="kbd-row"><span>返回命题 / 上一张卡</span><span><kbd>K</kbd> / <kbd>←</kbd></span></div>
        <div class="kbd-row"><span>下一张卡</span><span><kbd>J</kbd> / <kbd>→</kbd></span></div>
        <div class="kbd-row"><span>原位编辑当前阶段文本</span><span><kbd>E</kbd></span></div>
        <div class="kbd-row"><span>切换仅入知识树（不同步复习卡组）</span><span><kbd>R</kbd></span></div>
        <div class="kbd-row"><span>阶段2 切换遮罩 / 明文</span><span><kbd>M</kbd></span></div>
        <div class="kbd-row"><span>阶段1 切换聚焦 / 全标</span><span><kbd>H</kbd></span></div>
        <div class="kbd-row"><span>原因框内保存并下一张</span><span><kbd>⌘</kbd>+<kbd>↵</kbd></span></div>
      </div>
    </div>
  </div>

  <script id="review-payload" type="application/json">__PAYLOAD_JSON__</script>
  <script>
  (function () {
    "use strict";
    var PAYLOAD = JSON.parse(document.getElementById("review-payload").textContent);

    var PROP_REVISE_CHIPS = ["拆分过粗", "颗粒度过碎", "事实/边界不准", "逻辑表述不清", "应补充上下文"];
    var Q_REVISE_CHIPS = ["题干有歧义", "题干泄密答案", "干扰项区分度弱", "挖空位置不合理", "建议更换题型"];
    var DROP_CHIPS = ["与前卡重复", "无独立检索价值", "超出材料边界", "纯背景信息"];

    var state = {
      activeGroupIdx: 0,
      activeCardIdx: 0,
      stage: 1,
      stage2Flipped: false,
      showAllHighlights: false,
      maskMode: true,
      showPreflightDetail: false,
      extraCtxOpenByGroup: {},
      reviseReasonMissing: false,
      reviewCompleted: false,
      submitted: false,
      cardStates: {},
      choiceTries: {},
      blockerChoices: {}
    };

    PAYLOAD.groups.forEach(function (g) {
      g.cards.forEach(function (c) {
        var key = g.index + "::" + c.id;
        state.cardStates[key] = {
          status: c.recommended ? "keep" : "drop",
          propPassed: false,
          reviseTarget: "body",
          reviewed: false,
          editing: false,
          edited: false,
          question: c.question || "",
          body: c.body || "",
          skipReviewDeck: Boolean(c.skipReviewDeck),
          aiRemark: "",
          dropReason: ""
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
        mathBlocks.push({ expr: expr, display: !opts.inline });
        return "@@MATH_BLOCK_" + idx + "@@";
      });
      if (opts.singleDollar !== false) {
        protectedText = protectedText.replace(/(^|[^\\])\$(\S(?:[^\n$]*?\S)?)\$/g, function (_, prefix, expr) {
          var idx = mathBlocks.length;
          mathBlocks.push({ expr: expr, display: false });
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
        var item = mathBlocks[Number(idxStr)] || { expr: "", display: false };
        var expr = item.expr || "";
        var dispAttr = item.display ? ' data-display="1"' : "";
        var fallback = item.display ? "$$" + escHtml(expr) + "$$" : "$" + escHtml(expr) + "$";
        return '<span class="math-slot" data-tex="' + escHtml(expr) + '"' + dispAttr + '><span class="math-fallback">' + fallback + "</span></span>";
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
        var isDisplay = el.getAttribute("data-display") === "1";
        try {
          window.katex.render(tex, el, { throwOnError: false, displayMode: isDisplay });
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

    function activeCard() {
      var g = activeGroup();
      if (!g.cards || g.cards.length === 0) return null;
      if (state.activeCardIdx < 0 || state.activeCardIdx >= g.cards.length) {
        state.activeCardIdx = 0;
      }
      return g.cards[state.activeCardIdx];
    }

    function groupReviewStats(g) {
      var total = g.cards.length;
      var done = 0;
      g.cards.forEach(function (c) {
        var cs = state.cardStates[g.index + "::" + c.id];
        if (cs && cs.reviewed) done++;
      });
      return { done: done, total: total };
    }

    function isAllGroupsReviewed() {
      var allDone = true;
      var total = 0;
      PAYLOAD.groups.forEach(function (g) {
        g.cards.forEach(function (c) {
          total++;
          var cs = state.cardStates[g.index + "::" + c.id];
          if (!cs || !cs.reviewed) allDone = false;
        });
      });
      return total > 0 && allDone;
    }

    function renderHeader() {
      document.getElementById("hdr-title").textContent = PAYLOAD.title;
      var tc = PAYLOAD.typeCounts || {};
      document.getElementById("hdr-meta").textContent =
        "v" + PAYLOAD.revision + " · " + PAYLOAD.scope + " · " + PAYLOAD.totalCards + " 张 (QA " + (tc.qa || 0) + " / Choice " + (tc.choice || 0) + " / Cloze " + (tc.cloze || 0) + ")";

      var g = activeGroup();
      var stats = groupReviewStats(g);
      document.getElementById("hdr-progress").textContent = "已审 " + stats.done + " / " + stats.total;

      document.getElementById("seg-hl-wrap").style.display = (!state.reviewCompleted && state.stage === 1) ? "inline-flex" : "none";
      document.getElementById("seg-mask-wrap").style.display = (!state.reviewCompleted && state.stage === 2) ? "inline-flex" : "none";

      document.getElementById("btn-mode-mask").classList.toggle("active", state.maskMode);
      document.getElementById("btn-mode-plain").classList.toggle("active", !state.maskMode);
      document.getElementById("btn-hl-focus").classList.toggle("active", !state.showAllHighlights);
      document.getElementById("btn-hl-all").classList.toggle("active", state.showAllHighlights);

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
            state.activeCardIdx = 0;
            state.stage = 1;
            state.stage2Flipped = false;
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

        var cls = ["src-seg"];
        if (seg.isOcr) cls.push("ocr-warn");
        var attrs = 'class="' + cls.join(" ") + '"';
        if ((seg.cardIds || []).length > 0) attrs += ' data-cards="' + escHtml(seg.cardIds.join(",")) + '"';
        if (seg.isOcr) attrs += ' data-ocr="1" title="疑似 OCR / PDF 编码误识字符，请核对页面图片"';
        return htmlPart + "<span " + attrs + ">" + renderMathAndMarkdown(seg.text, { inline: true, singleDollar: true }) + "</span>";
      }).join("");
    }

    function updateSourceHighlights() {
      var g = activeGroup();
      var cardMap = {};
      g.cards.forEach(function (c) { cardMap[c.id] = c; });
      var curCard = activeCard();
      var activeId = curCard ? curCard.id : null;
      var container = document.getElementById("source-content");
      if (!container) return;

      container.querySelectorAll(".src-seg").forEach(function (segEl) {
        if (segEl.getAttribute("data-ocr") === "1") return;
        var segCards = (segEl.getAttribute("data-cards") || "").split(",").filter(Boolean);
        segEl.classList.remove("dimmed");
        segEl.style.backgroundColor = "";
        segEl.style.boxShadow = "";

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

    function renderStagePane() {
      var g = activeGroup();
      var card = activeCard();
      var ws = document.getElementById("workspace");
      var pane = document.getElementById("stage-pane");

      ws.classList.toggle("is-blind-stage", state.stage === 2 || state.reviewCompleted);

      if (state.reviewCompleted) {
        var keepCnt = 0, revCnt = 0, dropCnt = 0;
        PAYLOAD.groups.forEach(function (grp) {
          grp.cards.forEach(function (c) {
            var st = state.cardStates[grp.index + "::" + c.id].status;
            if (st === "keep") keepCnt++;
            else if (st === "revise") revCnt++;
            else dropCnt++;
          });
        });
        var replyText = buildReplyText();
        var doneNote = PAYLOAD.submitEndpoint
          ? "再按 Space 或点击下方按钮，将自动复制评审回复、回传当前会话触发写入，并跳回 Antigravity。"
          : "再按 Space 或点击下方按钮，将复制评审回复并尝试跳回 Antigravity（静态模式请在会话中按 ⌘V 粘贴）。";
        pane.innerHTML =
          '<article class="stage-card" data-stage="done" style="border-left-color:var(--ok);">' +
            '<div class="stage-head">' +
              '<div class="card-id-title">' +
                '<span class="card-letter" style="background:var(--ok);">✓</span>' +
                '<span class="card-title-text">全部 ' + PAYLOAD.totalCards + ' 张卡已审完</span>' +
                '<span class="card-meta-inline">保留 ' + keepCnt + ' · 改写 ' + revCnt + ' · 舍弃 ' + dropCnt + "</span>" +
              "</div>" +
            "</div>" +
            '<div class="stage-body">' +
              '<div style="font-size:var(--text-base);color:var(--ink-secondary);margin-bottom:12px;">' + escHtml(doneNote) + "</div>" +
              '<textarea class="code-input" style="min-height:110px;background:var(--bg-canvas);" readonly>' + escHtml(replyText) + "</textarea>" +
              '<div id="submit-status" style="margin-top:10px;font-size:var(--text-sm);font-weight:600;color:var(--accent);"></div>' +
            "</div>" +
          "</article>";
        return;
      }

      if (!card) {
        pane.innerHTML = '<div class="stage-card" style="padding:24px;">当前组暂无候选卡片</div>';
        return;
      }

      var key = g.index + "::" + card.id;
      var cs = state.cardStates[key];
      var evalDotCls = card.evaluation.status === "通过" ? "ok" : (card.evaluation.status === "条件通过" ? "warn" : "block");
      var typeLabel = card.type === "qa" ? "QA · 正背面分离" : (card.type === "choice" ? "Choice · 正背面分离" : "Cloze · 语境挖空");
      var unmatchedCnt = (card.sources || []).filter(function (s) { return s.matched === false; }).length;
      var missingRevise = (cs.status === "revise" && !cs.aiRemark.trim());

      var reviewStatusText = "";
      if (!cs.reviewed) {
        reviewStatusText = '<span style="color:var(--ink-secondary);">卡 ' + (state.activeCardIdx + 1) + "/" + g.cards.length + "</span>";
      } else if (cs.status === "keep") {
        reviewStatusText = '<span style="color:var(--ok);font-weight:600;">✓ 已通过</span>';
      } else if (cs.status === "revise") {
        reviewStatusText = missingRevise
          ? '<span style="color:var(--danger);font-weight:600;">✎ 待补原因</span>'
          : '<span style="color:var(--warn);font-weight:600;">✎ ' + (cs.reviseTarget === "question" ? "改问题" : "改命题") + "</span>";
      } else {
        reviewStatusText = '<span style="color:var(--ink-muted);font-weight:600;">✕ 已舍弃</span>';
      }

      if (state.stage === 1) {
        /* STAGE 1: Source -> Proposition ONLY (Zero Question Shown) */
        var meta1 = [
          "阶段 1/2 · 核验命题",
          '<span style="display:inline-flex;align-items:center;gap:4px;"><span class="status-dot ' + evalDotCls + '"></span>' + escHtml(card.evaluation.status) + "</span>",
          reviewStatusText
        ];
        if (cs.edited) meta1.push('<span style="color:var(--accent);font-weight:600;">已编辑</span>');
        if (cs.skipReviewDeck) meta1.push('<span style="color:var(--warn);font-weight:600;">仅入知识树</span>');
        if (card.imageNoteIds && card.imageNoteIds.length > 0) meta1.push('<span style="color:var(--accent);font-weight:600;">附图 ' + card.imageNoteIds.length + ' 张</span>');
        if (unmatchedCnt > 0) meta1.push('<span style="color:var(--danger);font-weight:600;">引用待核对(' + unmatchedCnt + ")</span>");

        var imageAttachHtml = (card.imageNoteIds && card.imageNoteIds.length > 0)
          ? '<div style="margin-top:8px;padding:6px 10px;border-radius:6px;background:var(--bg-subtle);font-size:12px;color:var(--ink-secondary);">将内联附图于 *Reference* 上方：' +
            card.imageNoteIds.map(function (id) { return '<code>marginnote4app://note/' + escHtml(id) + '</code>'; }).join("、") +
            "</div>"
          : "";

        var editBodyHtml = cs.editing
          ? '<div class="inline-edit"><div class="inline-edit-label">编辑陈述性命题（body）</div>' +
            '<textarea class="code-input" data-edit="body">' + escHtml(cs.body) + "</textarea></div>"
          : "";

        pane.innerHTML =
          '<article class="stage-card" data-card-id="' + escHtml(card.id) + '" data-stage="1" style="border-left-color:' + card.color.accent + ';">' +
            '<div class="stage-head">' +
              '<div class="card-id-title">' +
                '<span class="card-letter" style="background:' + card.color.accent + ';">' + escHtml(card.id) + "</span>" +
                '<span class="card-title-text">' + escHtml(card.title) + "</span>" +
                '<span class="card-meta-inline">' + meta1.join(" · ") + "</span>" +
              "</div>" +
              '<div class="card-actions">' +
                '<button type="button" class="btn' + (cs.editing ? " active" : "") + '" data-act="toggle-edit" style="padding:4px 10px;">' + (cs.editing ? "完成编辑" : "编辑命题") + "</button>" +
                (cs.edited ? '<button type="button" class="btn btn-ghost" data-act="reset-edit" style="padding:4px 8px;">恢复原稿</button>' : "") +
              "</div>" +
            "</div>" +
            '<div class="stage-body">' +
              '<span class="anchor-dot" data-anchor-dot="' + escHtml(card.id) + '" style="background:' + card.color.accent + ';"></span>' +
              '<div class="md-render" data-body-preview="1">' + renderMathAndMarkdown(cs.body) + "</div>" +
              imageAttachHtml +
              editBodyHtml +
            "</div>" +
          "</article>";
      } else {
        /* STAGE 2: Blind Question Testing (Excerpt & Proposition Hidden Until Flipped) */
        var meta2 = [
          "阶段 2/2 · 盲测问题",
          escHtml(typeLabel),
          reviewStatusText
        ];
        if (cs.edited) meta2.push('<span style="color:var(--accent);font-weight:600;">已编辑</span>');

        var editField = card.type === "cloze" ? "body" : "question";
        var editLabel = card.type === "cloze" ? "编辑 Cloze 挖空正文（body）" : "编辑复习出题面（question）";
        var editVal = card.type === "cloze" ? cs.body : cs.question;
        var editFrontHtml = cs.editing
          ? '<div class="inline-edit"><div class="inline-edit-label">' + escHtml(editLabel) + "</div>" +
            '<textarea class="code-input" data-edit="' + editField + '">' + escHtml(editVal) + "</textarea></div>"
          : "";

        var flipHtml = "";
        if (state.stage2Flipped) {
          var quotes = (card.sources || []).map(function (s) { return s.quote; }).filter(Boolean);
          var excerptPeek = quotes.length > 0
            ? '<details class="flip-excerpt"><summary>对照原文摘录</summary>' +
                quotes.map(function (qt) {
                  return '<div class="flip-quote">' + renderMathAndMarkdown(qt, { inline: true, singleDollar: true }) + "</div>";
                }).join("") +
              "</details>"
            : "";
          flipHtml =
            '<div class="flip-reveal">' +
              '<div class="flip-title">背面命题核对 · ' + escHtml(card.title) + "</div>" +
              '<div class="md-render">' + renderMathAndMarkdown(cs.body) + "</div>" +
              excerptPeek +
            "</div>";
        }

        pane.innerHTML =
          '<article class="stage-card" data-card-id="' + escHtml(card.id) + '" data-stage="2" style="border-left-color:' + card.color.accent + ';">' +
            '<div class="stage-head">' +
              '<div class="card-id-title">' +
                '<span class="card-letter" style="background:' + card.color.accent + ';">' + escHtml(card.id) + "</span>" +
                '<span class="card-title-text">盲测出题面</span>' +
                '<span class="card-meta-inline">' + meta2.join(" · ") + "</span>" +
              "</div>" +
              '<div class="card-actions">' +
                '<button type="button" class="btn' + (state.stage2Flipped ? " active" : "") + '" data-act="toggle-flip" style="padding:4px 10px;">' + (state.stage2Flipped ? "收起命题" : "翻转核对命题") + ' <span class="kbd-hint">V</span></button>' +
                '<button type="button" class="btn' + (cs.editing ? " active" : "") + '" data-act="toggle-edit" style="padding:4px 10px;">' + (cs.editing ? "完成编辑" : "编辑问题") + "</button>" +
                (cs.edited ? '<button type="button" class="btn btn-ghost" data-act="reset-edit" style="padding:4px 8px;">恢复原稿</button>' : "") +
              "</div>" +
            "</div>" +
            '<div class="stage-body">' +
              '<div data-front-preview="1">' + renderFrontPreview(card, cs, key) + "</div>" +
              editFrontHtml +
              flipHtml +
            "</div>" +
          "</article>";
      }

      pane.querySelectorAll("[data-act]").forEach(function (btn) {
        btn.addEventListener("click", function (ev) {
          ev.stopPropagation();
          if (btn.blur) btn.blur();
          var act = btn.getAttribute("data-act");
          if (act === "toggle-flip") {
            state.stage2Flipped = !state.stage2Flipped;
            renderStagePane();
            renderReviewConsole();
          } else if (act === "toggle-edit") {
            cs.editing = !cs.editing;
            renderStagePane();
            scheduleConnectors();
          } else if (act === "reset-edit") {
            cs.question = card.question || "";
            cs.body = card.body || "";
            cs.edited = false;
            renderStagePane();
            renderReviewConsole();
            renderBottomStatus();
            scheduleConnectors();
          }
        });
      });

      pane.querySelectorAll("[data-edit]").forEach(function (ta) {
        ta.addEventListener("input", function () {
          var field = ta.getAttribute("data-edit");
          if (field === "question") { cs.question = ta.value; }
          if (field === "body") { cs.body = ta.value; }
          cs.edited = (cs.question !== (card.question || "") || cs.body !== (card.body || ""));

          var bodyPrev = pane.querySelector("[data-body-preview]");
          if (bodyPrev) bodyPrev.innerHTML = renderMathAndMarkdown(cs.body);
          var frontPrev = pane.querySelector("[data-front-preview]");
          if (frontPrev) frontPrev.innerHTML = renderFrontPreview(card, cs, key);

          var auditEl = document.querySelector("#review-console [data-live-audit]");
          if (auditEl) {
            var newIssues = auditCardClient(card, cs);
            auditEl.style.display = newIssues.length > 0 ? "block" : "none";
            auditEl.textContent = newIssues.length > 0 ? ("格式提醒：" + newIssues.join("；")) : "";
          }
          hydrateKatex(pane);
          renderBottomStatus();
          scheduleConnectors();
        });
      });

      hydrateKatex(pane);
      scheduleConnectors();
    }

    function renderReviewConsole() {
      var g = activeGroup();
      var card = activeCard();
      var consoleEl = document.getElementById("review-console");
      if (state.reviewCompleted) {
        var btnTitle = PAYLOAD.submitEndpoint ? "✓ 复制并回传会话" : "✓ 复制回复并跳回会话";
        consoleEl.innerHTML =
          '<div class="stage-stepper">' +
            '<span class="step-pill passed">✓ ① 核验命题</span>' +
            "<span>→</span>" +
            '<span class="step-pill passed">✓ ② 盲测问题</span>' +
            "<span>→</span>" +
            '<span class="step-pill active">③ 完成回传</span>' +
          "</div>" +
          '<div class="console-bar">' +
            '<button type="button" class="btn" data-act="back-from-done">← 返回检查 <span class="kbd-hint">K</span></button>' +
            '<div class="anki-center">' +
              '<button type="button" class="btn btn-ok" data-act="finish-submit">' + btnTitle + ' <span class="kbd-hint">Space</span></button>' +
            "</div>" +
            '<span></span>' +
          "</div>";
        consoleEl.querySelector('[data-act="back-from-done"]').addEventListener("click", function () {
          this.blur();
          state.reviewCompleted = false;
          state.stage = 1;
          state.stage2Flipped = false;
          renderAll();
        });
        consoleEl.querySelector('[data-act="finish-submit"]').addEventListener("click", function () {
          this.blur();
          finishAndSubmitReview();
        });
        return;
      }

      if (!card) {
        consoleEl.innerHTML = "";
        return;
      }

      var key = g.index + "::" + card.id;
      var cs = state.cardStates[key];
      var stats = groupReviewStats(g);
      var liveIssues = auditCardClient(card, cs);

      var step1Cls = state.stage === 1 ? "step-pill active" : "step-pill passed";
      var step2Cls = state.stage === 2 ? "step-pill active" : "step-pill";
      var stepperHtml =
        '<div class="stage-stepper">' +
          '<span class="' + step1Cls + '">' + (state.stage === 2 ? "✓ " : "") + "① 核验命题</span>" +
          "<span>→</span>" +
          '<span class="' + step2Cls + '">② 盲测问题</span>' +
        "</div>";

      var doneBannerHtml = (stats.done === stats.total && stats.total > 0)
        ? '<div class="stage-done-banner"><span>本组 ' + stats.total + ' 张卡已全部审完，可在下方复制评审回执。</span><button type="button" class="btn btn-primary" data-act="copy-from-banner" style="padding:4px 10px;">复制评审回复</button></div>'
        : "";

      var showEval = (state.stage === 1) || state.stage2Flipped;
      var mechWarns = (card.mechanicWarnings || []);
      var evalHtml =
        '<div class="console-eval">' +
          (showEval && card.evaluation.reason ? ("<span>评估：" + escHtml(card.evaluation.reason) + "</span>") : "") +
          (showEval && mechWarns.length > 0 ? ('<span style="color:var(--warn);">制卡提示：' + escHtml(mechWarns.join("；")) + "</span>") : "") +
          '<span class="live-audit" data-live-audit="1" style="' + (liveIssues.length > 0 ? "" : "display:none;") + '">' +
            (liveIssues.length > 0 ? "格式提醒：" + escHtml(liveIssues.join("；")) : "") +
          "</span>" +
        "</div>";

      var prevLabel = state.stage === 2 ? '← 返回命题 <span class="kbd-hint">K</span>' : '← 上一张 <span class="kbd-hint">K</span>';
      var passLabel = state.stage === 1 ? '✓ 命题通过，测问题 <span class="kbd-hint">Space</span>' : '✓ 问题通过，下一张 <span class="kbd-hint">Space</span>';
      var reviseLabel = state.stage === 1 ? '改命题 <span class="kbd-hint">2</span>' : '改问题 <span class="kbd-hint">2</span>';

      var barHtml =
        '<div class="console-bar">' +
          '<button type="button" class="btn" data-act="step-back">' + prevLabel + "</button>" +
          '<div class="anki-center">' +
            '<button type="button" class="btn btn-ok" data-act="anki-pass">' + passLabel + "</button>" +
            '<button type="button" class="btn' + (cs.status === "revise" ? " btn-warn" : "") + '" data-act="anki-revise">' + reviseLabel + "</button>" +
            '<button type="button" class="btn' + (cs.status === "drop" ? " active" : "") + '" data-act="anki-drop">舍弃 <span class="kbd-hint">3</span></button>' +
            '<button type="button" class="btn' + (cs.skipReviewDeck ? " btn-warn" : "") + '" data-act="toggle-tree-only" title="仅写入 MarginNote 知识树与 Inbox，不同步至复习卡组">' + (cs.skipReviewDeck ? "仅入树 ✓" : "仅入树") + ' <span class="kbd-hint">R</span></button>' +
          "</div>" +
          '<button type="button" class="btn" data-act="next-card">下一张 <span class="kbd-hint">J</span> →</button>' +
        "</div>";

      var reasonHtml = "";
      if (cs.status === "revise") {
        var isQTarget = cs.reviseTarget === "question";
        var chips = isQTarget ? Q_REVISE_CHIPS : PROP_REVISE_CHIPS;
        var targetTitle = isQTarget
          ? "请写明「问题」未通过的原因（必填，命题将保留，⌘↵ 确认并下一张）"
          : "请写明「命题」未通过的原因（必填，⌘↵ 确认并下一张）";
        var placeholder = isQTarget
          ? "例如：题干泄露了答案，或干扰项 B/C 区分度不够…"
          : "例如：命题边界条件缺失，或需要按两个独立判断拆卡…";

        reasonHtml =
          '<div class="console-reason revise">' +
            '<div class="reason-head"><span>' + escHtml(targetTitle) + "</span></div>" +
            '<div class="reason-chips">' +
              chips.map(function (ch) {
                return '<button type="button" class="reason-chip" data-chip="revise" data-chip-val="' + escHtml(ch) + '">' + escHtml(ch) + "</button>";
              }).join("") +
            "</div>" +
            '<textarea class="code-input" style="min-height:64px;" data-edit="remark" placeholder="' + escHtml(placeholder) + '">' + escHtml(cs.aiRemark) + "</textarea>" +
            '<div class="reason-actions">' +
              '<span class="reason-error" id="revise-err">' + (state.reviseReasonMissing ? "请填写或点选改写原因后再继续" : "") + "</span>" +
              '<button type="button" class="btn btn-warn" data-act="commit-revise">确认原因并下一张 <span class="kbd-hint">⌘↵</span></button>' +
            "</div>" +
          "</div>";
      } else if (cs.status === "drop") {
        reasonHtml =
          '<div class="console-reason drop">' +
            '<div class="reason-head"><span>舍弃原因（选填，填写后将附注于回执）</span></div>' +
            '<div class="reason-chips">' +
              DROP_CHIPS.map(function (ch) {
                return '<button type="button" class="reason-chip" data-chip="drop" data-chip-val="' + escHtml(ch) + '">' + escHtml(ch) + "</button>";
              }).join("") +
            "</div>" +
            '<textarea class="code-input" style="min-height:54px;" data-edit="dropReason" placeholder="可选：记录舍弃原因便于复盘…">' + escHtml(cs.dropReason) + "</textarea>" +
          "</div>";
      }

      consoleEl.innerHTML = stepperHtml + doneBannerHtml + evalHtml + barHtml + reasonHtml;

      consoleEl.querySelectorAll("[data-act]").forEach(function (btn) {
        btn.addEventListener("click", function (ev) {
          ev.stopPropagation();
          if (btn.blur) btn.blur();
          var act = btn.getAttribute("data-act");
          if (act === "anki-pass") {
            confirmCurrentAndAdvance();
          } else if (act === "anki-revise") {
            markReviseCurrent();
          } else if (act === "anki-drop") {
            markDropCurrent();
          } else if (act === "toggle-tree-only") {
            cs.skipReviewDeck = !cs.skipReviewDeck;
            renderStagePane();
            renderReviewConsole();
            renderBottomStatus();
          } else if (act === "step-back") {
            stepBackward();
          } else if (act === "next-card") {
            stepForward();
          } else if (act === "commit-revise") {
            commitReviseReasonAndAdvance();
          } else if (act === "copy-from-banner") {
            attemptCopyReply();
          }
        });
      });

      consoleEl.querySelectorAll("[data-chip]").forEach(function (chipBtn) {
        chipBtn.addEventListener("click", function (ev) {
          ev.stopPropagation();
          if (chipBtn.blur) chipBtn.blur();
          var kind = chipBtn.getAttribute("data-chip");
          var val = chipBtn.getAttribute("data-chip-val") || "";
          var fieldName = kind === "revise" ? "remark" : "dropReason";
          var ta = consoleEl.querySelector('[data-edit="' + fieldName + '"]');
          if (!ta) return;
          var cur = ta.value.trim();
          ta.value = cur ? (cur + "；" + val) : val;
          if (kind === "revise") {
            cs.aiRemark = ta.value;
            state.reviseReasonMissing = false;
            var errEl = document.getElementById("revise-err");
            if (errEl) errEl.textContent = "";
          } else {
            cs.dropReason = ta.value;
          }
          renderBottomStatus();
          ta.focus();
        });
      });

      consoleEl.querySelectorAll("[data-edit]").forEach(function (ta) {
        ta.addEventListener("input", function () {
          var field = ta.getAttribute("data-edit");
          if (field === "remark") {
            cs.aiRemark = ta.value;
            if (ta.value.trim()) {
              state.reviseReasonMissing = false;
              var errEl = document.getElementById("revise-err");
              if (errEl) errEl.textContent = "";
            }
          }
          if (field === "dropReason") { cs.dropReason = ta.value; }
          renderBottomStatus();
        });
      });
    }

    function renderDecisions() {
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

    function nextUnreviewedInGroup(g, fromIdx) {
      var n = g.cards.length;
      if (n <= 0) return -1;
      for (var step = 1; step <= n; step++) {
        var idx = (fromIdx + step) % n;
        var c = g.cards[idx];
        var cs = state.cardStates[g.index + "::" + c.id];
        if (cs && !cs.reviewed) return idx;
      }
      return -1;
    }

    function findNextUnreviewedGroupAndCard(fromGroupIdx) {
      var totalGroups = PAYLOAD.groups.length;
      for (var step = 1; step <= totalGroups; step++) {
        var gi = (fromGroupIdx + step) % totalGroups;
        var grp = PAYLOAD.groups[gi];
        for (var ci = 0; ci < grp.cards.length; ci++) {
          var cs = state.cardStates[grp.index + "::" + grp.cards[ci].id];
          if (cs && !cs.reviewed) {
            return { groupIdx: gi, cardIdx: ci };
          }
        }
      }
      return null;
    }

    function stepBackward() {
      var g = activeGroup();
      if (!g.cards || g.cards.length === 0) return;
      state.reviseReasonMissing = false;
      if (state.reviewCompleted) {
        state.reviewCompleted = false;
        state.stage = 1;
        state.stage2Flipped = false;
      } else if (state.stage === 2) {
        state.stage = 1;
        state.stage2Flipped = false;
      } else if (state.activeCardIdx > 0) {
        state.activeCardIdx = state.activeCardIdx - 1;
        state.stage = 1;
        state.stage2Flipped = false;
      } else if (PAYLOAD.groups.length > 1) {
        state.activeGroupIdx = (state.activeGroupIdx - 1 + PAYLOAD.groups.length) % PAYLOAD.groups.length;
        var prevG = activeGroup();
        state.activeCardIdx = Math.max(0, (prevG.cards ? prevG.cards.length : 1) - 1);
        state.stage = 1;
        state.stage2Flipped = false;
        renderAll();
        var prevC = activeCard();
        if (prevC) scrollSourceToCard(prevC.id);
        return;
      } else {
        state.activeCardIdx = g.cards.length - 1;
        state.stage = 1;
        state.stage2Flipped = false;
      }
      renderHeader();
      renderStagePane();
      renderReviewConsole();
      updateSourceHighlights();
      var cur = activeCard();
      if (cur && state.stage === 1) scrollSourceToCard(cur.id);
    }

    function stepForward() {
      var g = activeGroup();
      if (!g.cards || g.cards.length === 0) return;
      state.reviewCompleted = false;
      state.reviseReasonMissing = false;
      if (state.activeCardIdx + 1 < g.cards.length) {
        state.activeCardIdx = state.activeCardIdx + 1;
        state.stage = 1;
        state.stage2Flipped = false;
        renderHeader();
        renderStagePane();
        renderReviewConsole();
        updateSourceHighlights();
        var cur = activeCard();
        if (cur) scrollSourceToCard(cur.id);
        return;
      }
      if (PAYLOAD.groups.length > 1) {
        state.activeGroupIdx = (state.activeGroupIdx + 1) % PAYLOAD.groups.length;
        state.activeCardIdx = 0;
        state.stage = 1;
        state.stage2Flipped = false;
        renderAll();
        var nextGroupCard = activeCard();
        if (nextGroupCard) scrollSourceToCard(nextGroupCard.id);
        return;
      }
      state.activeCardIdx = 0;
      state.stage = 1;
      state.stage2Flipped = false;
      renderHeader();
      renderStagePane();
      renderReviewConsole();
      updateSourceHighlights();
      var cur0 = activeCard();
      if (cur0) scrollSourceToCard(cur0.id);
    }

    function advanceAfterCardDone(g) {
      if (isAllGroupsReviewed()) {
        state.reviewCompleted = true;
        state.stage = 2;
        state.stage2Flipped = false;
        renderHeader();
        renderStagePane();
        renderReviewConsole();
        renderBottomStatus();
        return;
      }
      state.reviewCompleted = false;
      state.stage = 1;
      state.stage2Flipped = false;
      var nextInGroup = nextUnreviewedInGroup(g, state.activeCardIdx);
      if (nextInGroup !== -1) {
        state.activeCardIdx = nextInGroup;
        renderHeader();
        renderStagePane();
        renderReviewConsole();
        updateSourceHighlights();
        renderBottomStatus();
        var nextC = activeCard();
        if (nextC) scrollSourceToCard(nextC.id);
        return;
      }
      var nextTarget = findNextUnreviewedGroupAndCard(state.activeGroupIdx);
      if (nextTarget) {
        state.activeGroupIdx = nextTarget.groupIdx;
        state.activeCardIdx = nextTarget.cardIdx;
        renderAll();
        var nextGroupC = activeCard();
        if (nextGroupC) scrollSourceToCard(nextGroupC.id);
      }
    }

    function confirmCurrentAndAdvance() {
      if (state.reviewCompleted) {
        finishAndSubmitReview();
        return;
      }
      var g = activeGroup();
      var cur = activeCard();
      if (!cur) return;
      var cs = state.cardStates[g.index + "::" + cur.id];
      state.reviseReasonMissing = false;

      if (state.stage === 1) {
        cs.propPassed = true;
        cs.editing = false;
        state.stage = 2;
        state.stage2Flipped = false;
        renderHeader();
        renderStagePane();
        renderReviewConsole();
        return;
      }

      cs.status = "keep";
      cs.reviewed = true;
      cs.editing = false;
      advanceAfterCardDone(g);
    }

    function markReviseCurrent() {
      var g = activeGroup();
      var cur = activeCard();
      if (!cur) return;
      var cs = state.cardStates[g.index + "::" + cur.id];
      cs.status = "revise";
      cs.reviseTarget = state.stage === 2 ? "question" : "body";
      cs.reviewed = Boolean(cs.aiRemark.trim());
      state.reviseReasonMissing = false;
      renderHeader();
      renderStagePane();
      renderReviewConsole();
      updateSourceHighlights();
      renderBottomStatus();
      var rta = document.querySelector('#review-console [data-edit="remark"]');
      if (rta) rta.focus();
    }

    function commitReviseReasonAndAdvance() {
      var g = activeGroup();
      var cur = activeCard();
      if (!cur) return;
      var cs = state.cardStates[g.index + "::" + cur.id];
      if (!cs.aiRemark.trim()) {
        state.reviseReasonMissing = true;
        var errEl = document.getElementById("revise-err");
        if (errEl) errEl.textContent = "请填写或点选改写原因后再继续";
        var rta = document.querySelector('#review-console [data-edit="remark"]');
        if (rta) rta.focus();
        return;
      }
      cs.status = "revise";
      cs.reviewed = true;
      cs.editing = false;
      state.reviseReasonMissing = false;
      advanceAfterCardDone(g);
    }

    function markDropCurrent() {
      var g = activeGroup();
      var cur = activeCard();
      if (!cur) return;
      var cs = state.cardStates[g.index + "::" + cur.id];
      cs.status = "drop";
      cs.reviewed = true;
      cs.editing = false;
      state.reviseReasonMissing = false;
      advanceAfterCardDone(g);
    }

    function scrollSourceToCard(cardId) {
      var pane = document.getElementById("source-pane");
      if (!pane || state.stage === 2) return;
      var target = findByDataAttr(pane, "data-card-pill", cardId) ||
        Array.from(pane.querySelectorAll(".src-seg[data-cards]")).find(function (el) {
          return (el.getAttribute("data-cards") || "").split(",").indexOf(cardId) !== -1;
        });
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "nearest" });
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
      if (!svg || !ws || window.innerWidth <= 980 || state.stage === 2) {
        if (svg) svg.innerHTML = "";
        return;
      }
      var wsRect = ws.getBoundingClientRect();
      var card = activeCard();
      if (!card) {
        svg.innerHTML = "";
        return;
      }
      var dot = findByDataAttr(document, "data-anchor-dot", card.id);
      if (!dot) {
        svg.innerHTML = "";
        return;
      }
      var dotRect = dot.getBoundingClientRect();
      var x2 = dotRect.left + dotRect.width / 2 - wsRect.left;
      var y2 = dotRect.top + dotRect.height / 2 - wsRect.top;

      var sourcePane = document.getElementById("source-pane");
      var paneRect = sourcePane.getBoundingClientRect();
      var segs = Array.from(sourcePane.querySelectorAll(".src-seg[data-cards]")).filter(function (el) {
        return (el.getAttribute("data-cards") || "").split(",").indexOf(card.id) !== -1;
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

    function findMissingReviseReason() {
      for (var gi = 0; gi < PAYLOAD.groups.length; gi++) {
        var g = PAYLOAD.groups[gi];
        for (var ci = 0; ci < g.cards.length; ci++) {
          var c = g.cards[ci];
          var cs = state.cardStates[g.index + "::" + c.id];
          if (cs && cs.status === "revise" && !cs.aiRemark.trim()) {
            return { groupIdx: gi, cardIdx: ci, cardId: c.id, stage: cs.reviseTarget === "question" ? 2 : 1 };
          }
        }
      }
      return null;
    }

    function buildReplyText() {
      var needsAi = false;
      var hasInlineEdits = false;
      var hasSelectionChange = false;
      var hasDropReason = false;

      var hasReviewDeckChange = false;
      PAYLOAD.groups.forEach(function (g) {
        g.cards.forEach(function (c) {
          var cs = state.cardStates[g.index + "::" + c.id];
          if (cs.status === "revise") needsAi = true;
          if (cs.edited && cs.status !== "drop") hasInlineEdits = true;
          if (cs.status === "drop" && cs.dropReason.trim()) hasDropReason = true;
          var defStatus = c.recommended ? "keep" : "drop";
          if (cs.status !== defStatus) hasSelectionChange = true;
          if (cs.status !== "drop" && Boolean(cs.skipReviewDeck) !== Boolean(c.skipReviewDeck)) {
            hasReviewDeckChange = true;
          }
        });
      });

      var blockerChanged = (PAYLOAD.decisions.blockers || []).some(function (b) {
        return state.blockerChoices[b.id] !== b.recommended;
      });

      if (!needsAi && !hasInlineEdits && !hasSelectionChange && !hasDropReason && !hasReviewDeckChange && !blockerChanged) {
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
        var treeOnly = [];
        var hadDefaultTreeOnly = false;
        var drops = [];
        var revises = [];
        var editedBlocks = [];
        g.cards.forEach(function (c) {
          var cs = state.cardStates[g.index + "::" + c.id];
          if (c.skipReviewDeck) hadDefaultTreeOnly = true;
          if (cs.status === "keep") {
            keeps.push(c.id);
            if (cs.skipReviewDeck) treeOnly.push(c.id);
          }
          if (cs.status === "drop") {
            drops.push(cs.dropReason.trim() ? (c.id + "（原因：" + cs.dropReason.trim() + "）") : c.id);
          }
          if (cs.status === "revise") {
            var targetTag = cs.reviseTarget === "question" ? "改问题，命题已通过" : "改命题";
            revises.push(c.id + "（" + targetTag + "）：" + cs.aiRemark.trim());
          }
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
        if (treeOnly.length || hadDefaultTreeOnly) {
          lines.push("  - 仅入知识树（不同步复习卡组）：" + (treeOnly.length ? treeOnly.join(", ") : "无"));
        }
        if (drops.length) lines.push("  - 舍弃：" + drops.join("；"));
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
      var keepCnt = 0, treeOnlyCnt = 0, revCnt = 0, dropCnt = 0, invalidKeepCnt = 0, missingReasonCnt = 0;
      PAYLOAD.groups.forEach(function (g) {
        g.cards.forEach(function (c) {
          var cs = state.cardStates[g.index + "::" + c.id];
          var st = cs.status;
          if (st === "keep") {
            keepCnt++;
            if (cs.skipReviewDeck) treeOnlyCnt++;
            if (auditCardClient(c, cs).length > 0) invalidKeepCnt++;
          } else if (st === "revise") {
            revCnt++;
            if (!cs.aiRemark.trim()) missingReasonCnt++;
          } else {
            dropCnt++;
          }
        });
      });
      var modeText;
      if (missingReasonCnt > 0) {
        modeText = "尚有 " + missingReasonCnt + " 张需改写卡未填原因";
      } else if (revCnt > 0) {
        modeText = "将生成修订版 HTML 二审";
      } else if (keepCnt === 0) {
        modeText = "全部舍弃，不写入卡片";
      } else if (invalidKeepCnt > 0) {
        modeText = "存在 " + invalidKeepCnt + " 张保留卡有格式提醒";
      } else {
        modeText = "可直接校验并写入";
      }
      var treeSuffix = treeOnlyCnt > 0 ? ("（含仅入树 " + treeOnlyCnt + "）") : "";
      document.getElementById("bottom-status").textContent =
        "本轮未写入 · 保留 " + keepCnt + treeSuffix + " · 改写 " + revCnt + " · 舍弃 " + dropCnt + " · " + modeText;
    }

    function validateBeforeReply() {
      var missing = findMissingReviseReason();
      if (!missing) return true;
      state.activeGroupIdx = missing.groupIdx;
      state.activeCardIdx = missing.cardIdx;
      state.stage = missing.stage;
      state.stage2Flipped = false;
      state.reviseReasonMissing = true;
      renderAll();
      var alertEl = document.getElementById("global-alert");
      if (alertEl) {
        alertEl.style.display = "block";
        alertEl.textContent = "候选 " + missing.cardId + " 标记为「需改写」，请先填写改写原因后再复制或预览回执。";
      }
      var rta = document.querySelector('#review-console [data-edit="remark"]');
      if (rta) rta.focus();
      return false;
    }

    function setSubmitStatus(msg) {
      var el = document.getElementById("submit-status");
      if (el) el.textContent = msg;
    }

    function attemptCopyReply() {
      if (!validateBeforeReply()) return;
      copyTextWithFallback(buildReplyText());
    }

    function tryCloseReviewPage() {
      try { window.open("", "_self"); } catch (e) {}
      try { window.close(); } catch (e) {}
    }

    function finishAndSubmitReview() {
      if (!validateBeforeReply()) return;
      var reply = buildReplyText();

      if (state.submitted) {
        setSubmitStatus("✓ 已回传当前会话，请切换回 Antigravity 查看写入进度。");
        tryCloseReviewPage();
        return;
      }

      copyTextWithFallback(reply, true).finally(function () {
        if (PAYLOAD.submitEndpoint && PAYLOAD.submitToken && !state.submitted) {
          state.submitted = true;
          setSubmitStatus("正在回传当前会话并关闭页面…");
          fetch(PAYLOAD.submitEndpoint, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ token: PAYLOAD.submitToken, reply: reply })
          }).then(function (resp) {
            if (!resp.ok) throw new Error("HTTP " + resp.status);
            setSubmitStatus("✓ 已复制并回传当前会话，正在关闭页面并切回 Antigravity…");
            setTimeout(tryCloseReviewPage, 80);
          }).catch(function () {
            state.submitted = false;
            setSubmitStatus("✓ 已复制评审回复，正在尝试跳回 Antigravity（若未自动提交请按 ⌘V 粘贴）。");
            try { window.location.href = "antigravity://"; } catch (e) {}
            setTimeout(tryCloseReviewPage, 200);
          });
          return;
        }

        setSubmitStatus("✓ 已复制评审回复，正在跳回 Antigravity，切回后按 ⌘V 粘贴发送。");
        try { window.location.href = "antigravity://"; } catch (e) {}
        setTimeout(tryCloseReviewPage, 200);
      });
    }

    function copyTextWithFallback(text, silentModal) {
      function showSuccess(btn) {
        if (!btn) return;
        var orig = btn.textContent;
        btn.textContent = "已复制 ✓";
        setTimeout(function () { btn.textContent = orig; }, 1600);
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
        } else if (!silentModal) {
          openReplyModal(t);
        }
        return ok;
      }

      if (navigator.clipboard && navigator.clipboard.writeText) {
        return navigator.clipboard.writeText(text).then(function () {
          showSuccess(document.getElementById("btn-copy-bottom"));
          return true;
        }).catch(function () {
          return legacyCopy(text);
        });
      }
      return Promise.resolve(legacyCopy(text));
    }

    function openReplyModal(text) {
      document.getElementById("reply-textarea").value = text;
      document.getElementById("reply-modal").classList.add("open");
    }

    function renderAll() {
      renderHeader();
      renderSourcePane();
      renderStagePane();
      renderReviewConsole();
      renderDecisions();
      renderBottomStatus();
      hydrateKatex(document.body);
      scheduleConnectors();
    }

    /* Event Bindings */
    document.getElementById("btn-mode-mask").addEventListener("click", function () {
      this.blur();
      state.maskMode = true;
      renderHeader();
      renderStagePane();
    });
    document.getElementById("btn-mode-plain").addEventListener("click", function () {
      this.blur();
      state.maskMode = false;
      renderHeader();
      renderStagePane();
    });
    document.getElementById("btn-hl-focus").addEventListener("click", function () {
      this.blur();
      state.showAllHighlights = false;
      renderHeader();
      updateSourceHighlights();
    });
    document.getElementById("btn-hl-all").addEventListener("click", function () {
      this.blur();
      state.showAllHighlights = true;
      renderHeader();
      updateSourceHighlights();
    });
    document.getElementById("btn-toggle-pf-detail").addEventListener("click", function () {
      this.blur();
      state.showPreflightDetail = !state.showPreflightDetail;
      renderHeader();
    });
    document.getElementById("btn-copy-bottom").addEventListener("click", function () {
      this.blur();
      if (PAYLOAD.submitEndpoint) {
        finishAndSubmitReview();
      } else {
        attemptCopyReply();
      }
    });
    document.getElementById("btn-preview-reply").addEventListener("click", function () {
      this.blur();
      if (!validateBeforeReply()) return;
      openReplyModal(buildReplyText());
    });
    document.getElementById("btn-close-modal").addEventListener("click", function () {
      document.getElementById("reply-modal").classList.remove("open");
    });
    document.getElementById("btn-modal-copy").addEventListener("click", function () {
      var ta = document.getElementById("reply-textarea");
      ta.select();
      if (PAYLOAD.submitEndpoint) {
        document.getElementById("reply-modal").classList.remove("open");
        finishAndSubmitReview();
      } else {
        copyTextWithFallback(ta.value);
      }
    });
    document.getElementById("btn-kbd-help").addEventListener("click", function () {
      this.blur();
      document.getElementById("kbd-modal").classList.add("open");
    });
    document.getElementById("btn-close-kbd").addEventListener("click", function () {
      document.getElementById("kbd-modal").classList.remove("open");
    });

    document.getElementById("source-pane").addEventListener("click", function (ev) {
      var pill = ev.target.closest("[data-card-pill]");
      if (pill) {
        var cid = pill.getAttribute("data-card-pill");
        var g = activeGroup();
        var idx = g.cards.findIndex(function (c) { return c.id === cid; });
        if (idx !== -1) {
          state.activeCardIdx = idx;
          state.stage = 1;
          state.stage2Flipped = false;
          state.reviseReasonMissing = false;
          renderHeader();
          renderStagePane();
          renderReviewConsole();
          updateSourceHighlights();
        }
      }
    });

    document.getElementById("stage-pane").addEventListener("click", function (ev) {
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
        if (choiceAns.blur) choiceAns.blur();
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
        document.getElementById("reply-modal").classList.remove("open");
        document.getElementById("kbd-modal").classList.remove("open");
        scheduleConnectors();
        return;
      }

      if ((ev.metaKey || ev.ctrlKey) && ev.key === "Enter") {
        var activeEl = document.activeElement;
        if (activeEl && activeEl.getAttribute && activeEl.getAttribute("data-edit") === "remark") {
          ev.preventDefault();
          commitReviseReasonAndAdvance();
          return;
        }
        if (activeEl && activeEl.getAttribute && activeEl.getAttribute("data-edit") === "dropReason") {
          ev.preventDefault();
          activeEl.blur();
          stepForward();
          return;
        }
      }

      if (ev.target && ev.target.closest && ev.target.closest("input, textarea, [contenteditable]")) return;
      if (ev.metaKey || ev.ctrlKey || ev.altKey) return;

      var keyLower = ev.key.toLowerCase();
      if (ev.key === " ") {
        ev.preventDefault();
        confirmCurrentAndAdvance();
      } else if (keyLower === "2" || keyLower === "n") {
        ev.preventDefault();
        markReviseCurrent();
      } else if (keyLower === "3" || keyLower === "x") {
        ev.preventDefault();
        markDropCurrent();
      } else if (keyLower === "j" || ev.key === "ArrowRight" || ev.key === "ArrowDown") {
        ev.preventDefault();
        stepForward();
      } else if (keyLower === "k" || ev.key === "ArrowLeft" || ev.key === "ArrowUp") {
        ev.preventDefault();
        stepBackward();
      } else if (keyLower === "m" && state.stage === 2) {
        state.maskMode = !state.maskMode;
        renderHeader();
        renderStagePane();
      } else if (keyLower === "h" && state.stage === 1) {
        state.showAllHighlights = !state.showAllHighlights;
        renderHeader();
        updateSourceHighlights();
      } else if (ev.key === "?") {
        document.getElementById("kbd-modal").classList.toggle("open");
      } else if (keyLower === "e") {
        ev.preventDefault();
        var cur = activeCard();
        if (!cur) return;
        var g = activeGroup();
        var cs = state.cardStates[g.index + "::" + cur.id];
        if (!cs) return;
        cs.editing = !cs.editing;
        renderStagePane();
        scheduleConnectors();
      } else if (keyLower === "r") {
        ev.preventDefault();
        var curR = activeCard();
        if (!curR) return;
        var gR = activeGroup();
        var csR = state.cardStates[gR.index + "::" + curR.id];
        if (!csR) return;
        csR.skipReviewDeck = !csR.skipReviewDeck;
        renderStagePane();
        renderReviewConsole();
        renderBottomStatus();
      } else if (keyLower === "v" && state.stage === 2) {
        ev.preventDefault();
        state.stage2Flipped = !state.stage2Flipped;
        renderStagePane();
        renderReviewConsole();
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


def _close_review_tab_and_focus_app(serve_url: str, return_app: str) -> None:
    """Best-effort close the served review tab in running macOS browsers and refocus return_app."""
    if sys.platform != "darwin":
        return

    helper_code = """
import subprocess, sys, time

serve_url, return_app = sys.argv[1], sys.argv[2]
time.sleep(0.12)

known_browsers = [
    "com.apple.Safari",
    "com.google.Chrome",
    "com.google.Chrome.canary",
    "company.thebrowser.Browser",
    "com.microsoft.edgemac",
    "com.brave.Browser",
    "com.vivaldi.Vivaldi",
    "com.operasoftware.Opera",
]

if serve_url:
    try:
        proc = subprocess.run(
            [
                "osascript",
                "-e",
                'tell application "System Events" to get bundle identifier of (every application process whose background only is false)',
            ],
            capture_output=True,
            text=True,
            timeout=3,
        )
        running = {x.strip() for x in proc.stdout.split(",") if x.strip()}
        targets = [bid for bid in known_browsers if bid in running]
        if targets:
            blocks = []
            for bid in targets:
                blocks.append(f'''
  tell application id "{bid}"
    repeat with w in windows
      try
        set tabList to tabs of w
        repeat with i from (count of tabList) to 1 by -1
          set t to item i of tabList
          try
            if (URL of t as text) starts with targetUrl then
              close t
            end if
          end try
        end repeat
      end try
    end repeat
  end tell''')
            applescript = "on run argv\\n  set targetUrl to item 1 of argv\\n" + "\\n".join(blocks) + "\\nend run"
            subprocess.run(
                ["osascript", "-e", applescript, serve_url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
    except Exception:
        pass

if return_app:
    try:
        subprocess.run(
            ["open", "-a", return_app],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except Exception:
        pass
""".strip()

    try:
        subprocess.Popen(
            [sys.executable, "-c", helper_code, serve_url, return_app],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def _serve_review_page(
    payload: dict[str, Any],
    receipt: dict[str, Any],
    out_file: Path,
    port: int,
    reply_out: str,
    timeout_sec: int,
    should_open: bool,
    return_app: str,
) -> int:
    nonce = secrets.token_hex(16)
    done_event = threading.Event()
    result_box: dict[str, Any] = {"submitted": False, "reply": ""}
    rendered_html_box: dict[str, str] = {"html": ""}
    serve_url_box: dict[str, str] = {"url": ""}

    class ReviewHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            if self.path.split("?", 1)[0] not in ("/", "/index.html"):
                self.send_response(404)
                self.end_headers()
                return
            body = rendered_html_box["html"].encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            if self.path.split("?", 1)[0] != "/submit":
                self.send_response(404)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                self.send_response(400)
                self.end_headers()
                return
            if data.get("token") != nonce or not isinstance(data.get("reply"), str):
                self.send_response(403)
                self.end_headers()
                return

            reply_text = data["reply"]
            if reply_out:
                rp = Path(reply_out)
                rp.parent.mkdir(parents=True, exist_ok=True)
                rp.write_text(reply_text, encoding="utf-8")

            resp_bytes = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(resp_bytes)))
            self.end_headers()
            self.wfile.write(resp_bytes)

            result_box["submitted"] = True
            result_box["reply"] = reply_text
            _close_review_tab_and_focus_app(serve_url_box["url"], return_app)
            done_event.set()
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    server = ThreadingHTTPServer(("127.0.0.1", port), ReviewHandler)
    bound_port = server.server_address[1]
    serve_url = f"http://127.0.0.1:{bound_port}/"
    serve_url_box["url"] = serve_url

    payload["submitEndpoint"] = f"http://127.0.0.1:{bound_port}/submit"
    payload["submitToken"] = nonce
    html_str = render_html(payload)
    rendered_html_box["html"] = html_str
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(html_str, encoding="utf-8")

    receipt["htmlOut"] = str(out_file.resolve())
    receipt["serveUrl"] = serve_url
    receipt["waitingForReview"] = True
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    sys.stdout.flush()

    if should_open and sys.platform == "darwin":
        try:
            subprocess.Popen(["open", serve_url])
        except Exception:
            pass

    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    finished = done_event.wait(timeout=max(10, timeout_sec))
    if not finished:
        server.shutdown()
        server.server_close()
        print(json.dumps({"submitted": False, "reason": "timeout"}, ensure_ascii=False))
        return 0

    server.server_close()
    out_payload: dict[str, Any] = {
        "submitted": True,
        "reply": result_box["reply"],
    }
    if reply_out:
        out_payload["replyOut"] = str(Path(reply_out).resolve())
    print(json.dumps(out_payload, ensure_ascii=False, indent=2))
    sys.stdout.flush()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Render interactive 3-column HTML review gate for mn-distill.")
    parser.add_argument("--draft", required=True, help="Path to review-draft.json")
    parser.add_argument("--preflight", default="", help="Optional path to preflight-note.sh JSON output")
    parser.add_argument("--out", default="", help="Output HTML file path (defaults to $TMPDIR)")
    parser.add_argument("--revision", type=int, default=1, help="Review revision number (default: 1)")
    parser.add_argument("--serve", action="store_true", help="Serve HTML over 127.0.0.1 and wait for one-shot reply submission")
    parser.add_argument("--port", type=int, default=0, help="Port for --serve (default: 0 for ephemeral port)")
    parser.add_argument("--reply-out", default="", help="Optional file path to save submitted review reply")
    parser.add_argument("--timeout", type=int, default=1800, help="Timeout in seconds for --serve (default: 1800)")
    parser.add_argument("--open", action="store_true", help="Open rendered HTML or serve URL on macOS")
    parser.add_argument("--return-app", default="Antigravity", help="macOS app name to focus on submission (default: Antigravity)")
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
    if args.serve:
        return _serve_review_page(
            payload=payload,
            receipt=receipt,
            out_file=out_file,
            port=args.port,
            reply_out=args.reply_out,
            timeout_sec=args.timeout,
            should_open=args.open,
            return_app=args.return_app,
        )

    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(render_html(payload), encoding="utf-8")

    receipt["htmlOut"] = str(out_file.resolve())
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    if args.open and sys.platform == "darwin":
        try:
            subprocess.Popen(["open", str(out_file.resolve())])
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
