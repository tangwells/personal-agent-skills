#!/usr/bin/env python3
"""Build a compact, probe-annotated semantic review packet for mn-distill.

Replaces passing 40+ KB of raw reference docs and full OCR pages to a subagent
with a 2–6 KB self-contained Markdown packet containing:
  1. Compact semantic review rubric (optional inline from --rubric)
  2. Trimmed source excerpts & minimal matched adjacent-page snippets
  3. Draft cards & excluded items with exact target indices
  4. 0-token deterministic probe signals (mechanics, quote coverage gaps,
     cross-card / same-card lexical overlap, unexplained math symbols,
     unexpanded back acronyms, and explanatory parentheses)
  5. Tier recommendation (L1 flash vs L2 inherit)

Python 3.9 standard library only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_RUBRIC = SCRIPT_DIR.parent / "references" / "semantic-review-rubric.md"


def _load_renderer_module() -> Any:
    renderer_path = SCRIPT_DIR / "render-review-html.py"
    spec = importlib.util.spec_from_file_location("mn_distill_renderer", str(renderer_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load renderer module at {renderer_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


BOLD_SPAN_RE = re.compile(r"\*\*([^*\n]+)\*\*")
TAG_PREFIX_RE = re.compile(r"^\s*\[[^\]]{1,40}\]\s*")
HAN_SEQ_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
EN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{3,}")
MATH_EXPR_RE = re.compile(r"\$\$[^$]+?\$\$|\$[^$\n]+?\$")
MATH_SYMBOL_RE = re.compile(
    r"\\(?:alpha|beta|gamma|delta|epsilon|lambda|mu|sigma|tau|theta|omega|phi|psi|rho|eta|xi|zeta)(?:_[A-Za-z0-9{}]+|\^[A-Za-z0-9{}]+)?"
    r"|[A-Za-z]_(?:\{[A-Za-z0-9,+\-']+\}|[A-Za-z0-9]+)"
)
COMPLEX_MATH_RE = re.compile(r"\$\$|\\(?:sum|frac|prod|int|sqrt|min|max|leqslant|geqslant|leq|geq|forall|exists|in\b)|[≤≥∑∫]")
ACRONYM_RE = re.compile(r"(?<![A-Za-z0-9_\\])([A-Z]{2,5})(?![A-Za-z0-9_])")
FORBIDDEN_PAREN_RE = re.compile(
    r"[（(]\s*(?:如|例如|即|亦即|也就是|因|因为|由于|常用于|比如|又称|亦称)[^）)\n]{1,40}[）)]"
)
EXPLAIN_CUE_RE = re.compile(r"(?:表示|代表|指|含义|记为|称为|其中|定义|对应|用于|即)")

ZH_PARTICLE_SPLIT_RE = re.compile(
    r"[的得地了着过为与和或及各每某该其在从中上下对向以把被将使让而并且则较更最很也都仍仅只须需应会无非不]"
)
ZH_GENERIC_STOP = {
    "可以", "可能", "通常", "一般", "主要", "核心", "关键", "特征", "特点", "条件",
    "前提", "原因", "结果", "作用", "机制", "影响", "关系", "区别", "差异", "局限",
    "边界", "问题", "方法", "方案", "策略", "思路", "系统", "过程", "阶段", "进行",
    "采用", "使用", "实现", "通过", "由于", "因此", "从而", "进而", "并且", "或者",
    "以及", "如何", "为何", "什么", "哪些", "哪种", "是否", "不是", "没有", "需要",
    "必须", "应该", "要求", "假设", "情况", "方面", "之间", "以下", "以上", "其中",
    "不同", "相同", "具体", "特定", "一定", "所有", "每个", "各个", "相关", "对应",
    "分析", "研究", "设计", "规划", "模型", "型号", "目标", "指标", "参数", "变量",
    "约束", "函数", "定义", "概念", "理论", "原则", "规则", "内容", "形式", "结构",
    "方式", "程度", "范围", "时间", "成本", "效率", "效果", "性能", "质量", "风险",
    "优势", "缺点", "利弊", "权衡", "做法", "处理", "解决", "避免", "防止", "确保",
    "保证", "导致", "引起", "产生", "形成", "构成", "决定", "依赖", "受制", "属于",
    "位于", "降低", "提高", "增加", "减少", "发生", "出现", "存在", "包含", "涉及",
    "变化", "满足", "遵守", "达到", "超过", "超出", "具有", "具备",
}

EN_GENERIC_STOP = {
    "model", "models", "problem", "problems", "method", "methods", "approach",
    "system", "systems", "process", "processes", "time", "times", "line", "lines",
    "station", "stations", "task", "tasks", "work", "text", "mix", "each", "prob",
    "stat", "from", "with", "that", "this", "which", "have", "been", "when", "what",
    "only", "also", "such", "more", "most", "some", "many", "very", "than", "into",
}

ACRONYM_IGNORE = {
    "OK", "ID", "UI", "UX", "QA", "IR", "II", "III", "IV", "VI", "PDF", "URL",
    "API", "CLI", "HTML", "JSON", "YAML", "HTTP", "HTTPS", "SSL", "OCR", "FSRS",
    "UUID", "GUID", "CPU", "GPU", "RAM", "SQL", "CSV", "TSV", "UTF", "MD",
}


def _strip_front_tag(question: str) -> str:
    return TAG_PREFIX_RE.sub("", (question or "").strip())


def _extract_front_visible(card: dict[str, Any], footnote_re: re.Pattern[str]) -> str:
    q = (card.get("question") or "").strip()
    if q:
        return _strip_front_tag(q)
    # Cloze: front visible is main body with **...** removed
    main_body = footnote_re.sub("", (card.get("body") or "").strip())
    return BOLD_SPAN_RE.sub(" ", main_body)


def _extract_bold_core(card: dict[str, Any], footnote_re: re.Pattern[str]) -> list[str]:
    main_body = footnote_re.sub("", (card.get("body") or "").strip())
    return [m.group(1).strip() for m in BOLD_SPAN_RE.finditer(main_body) if m.group(1).strip()]


def _extract_zh_ngrams(text: str, min_n: int = 2, max_n: int = 4) -> set[str]:
    tokens: set[str] = set()
    cleaned = MATH_EXPR_RE.sub(" ", text)
    for raw_seq in HAN_SEQ_RE.findall(cleaned):
        for seq in ZH_PARTICLE_SPLIT_RE.split(raw_seq):
            L = len(seq)
            if L < min_n:
                continue
            for n in range(min_n, min(max_n, L) + 1):
                for i in range(0, L - n + 1):
                    gram = seq[i : i + n]
                    if gram not in ZH_GENERIC_STOP:
                        tokens.add(gram)
    return tokens


def _extract_en_terms(text: str) -> set[str]:
    cleaned = MATH_EXPR_RE.sub(" ", text)
    return {w.lower() for w in EN_WORD_RE.findall(cleaned) if w.lower() not in EN_GENERIC_STOP}


def _prune_substrings(grams: set[str]) -> list[str]:
    """Keep longest non-redundant overlapping n-grams."""
    ordered = sorted(grams, key=lambda s: (-len(s), s))
    kept: list[str] = []
    for g in ordered:
        if any(g in k for k in kept):
            continue
        kept.append(g)
    return kept


def _collect_topic_words(
    preflight_notes: dict[str, dict[str, Any]],
    cards_flat: list[dict[str, Any]],
    footnote_re: re.Pattern[str],
) -> tuple[set[str], set[str]]:
    """Identify shared domain/topic terms across the batch so they do not false-trigger leaks."""
    zh_topic: set[str] = set()
    en_topic: set[str] = set()

    # Words in [tag] prefixes, section titles, parent titles, group labels
    tag_texts: list[str] = []
    for n in preflight_notes.values():
        tag_texts.append(str(n.get("section") or ""))
        tag_texts.append(str((n.get("treeContext") or {}).get("parentTitle") or ""))
    for entry in cards_flat:
        q = (entry["card"].get("question") or "").strip()
        m = TAG_PREFIX_RE.match(q)
        if m:
            tag_texts.append(m.group(0))
        tag_texts.append(entry.get("groupLabel") or "")

    for t in tag_texts:
        zh_topic.update(_extract_zh_ngrams(t, 2, 4))
        en_topic.update(_extract_en_terms(t))

    # Terms appearing in >= 50% of fronts (or both fronts in a 2-card draft) are shared framing terms
    if len(cards_flat) >= 2:
        zh_df: dict[str, int] = {}
        en_df: dict[str, int] = {}
        for entry in cards_flat:
            fv = _extract_front_visible(entry["card"], footnote_re)
            for g in _extract_zh_ngrams(fv, 2, 4):
                zh_df[g] = zh_df.get(g, 0) + 1
            for w in _extract_en_terms(fv):
                en_df[w] = en_df.get(w, 0) + 1
        threshold = 2 if len(cards_flat) == 2 else max(2, (len(cards_flat) + 1) // 2)
        zh_topic.update(g for g, c in zh_df.items() if c >= threshold)
        en_topic.update(w for w, c in en_df.items() if c >= threshold)

    return zh_topic, en_topic


def _detect_lexical_leaks(
    cards_flat: list[dict[str, Any]],
    zh_topic: set[str],
    en_topic: set[str],
    footnote_re: re.Pattern[str],
) -> list[dict[str, Any]]:
    suspects: list[dict[str, Any]] = []
    fronts = []
    bolds = []
    for entry in cards_flat:
        fv = _extract_front_visible(entry["card"], footnote_re)
        bc_list = _extract_bold_core(entry["card"], footnote_re)
        bc_text = " ".join(bc_list)
        fronts.append((_extract_zh_ngrams(fv, 2, 4) - zh_topic, _extract_en_terms(fv) - en_topic))
        bolds.append((_extract_zh_ngrams(bc_text, 2, 4) - zh_topic, _extract_en_terms(bc_text) - en_topic, bc_list))

    for i, entry_i in enumerate(cards_flat):
        f_zh, f_en = fronts[i]
        is_cloze_i = not bool((entry_i["card"].get("question") or "").strip())
        # Same-card overlap (only for QA/Choice; Cloze already hides bold)
        if not is_cloze_i:
            b_zh, b_en, _ = bolds[i]
            zh_hit = _prune_substrings(f_zh & b_zh)
            en_hit = sorted(f_en & b_en)
            hits = zh_hit[:4] + en_hit[:3]
            if hits:
                suspects.append(
                    {
                        "type": "same_card_leak",
                        "target": entry_i["target"],
                        "terms": hits,
                        "detail": f"{entry_i['target']} 正面与自身背面加粗采分点词面重叠（{'、'.join(hits)}），请核验是否提示答案。",
                    }
                )

        # Cross-card overlap
        for j, entry_j in enumerate(cards_flat):
            if i == j:
                continue
            b_zh, b_en, _ = bolds[j]
            zh_hit = _prune_substrings(f_zh & b_zh)
            en_hit = sorted(f_en & b_en)
            hits = zh_hit[:4] + en_hit[:3]
            if hits:
                suspects.append(
                    {
                        "type": "cross_card_leak",
                        "target": entry_i["target"],
                        "leakedTarget": entry_j["target"],
                        "terms": hits,
                        "detail": f"{entry_i['target']} 正面词汇（{'、'.join(hits)}）命中兄弟卡 {entry_j['target']} 背面加粗采分点，请核验是否跨卡透题。",
                    }
                )
    return suspects


def _detect_card_quality_probes(
    cards_flat: list[dict[str, Any]], footnote_re: re.Pattern[str]
) -> list[dict[str, Any]]:
    suspects: list[dict[str, Any]] = []
    for entry in cards_flat:
        card = entry["card"]
        target = entry["target"]
        body = (card.get("body") or "").strip()
        question = (card.get("question") or "").strip()
        footnotes = "\n".join(footnote_re.findall(body))
        main_body = footnote_re.sub("", body).strip()

        # 1. Forbidden explanatory parentheses in main body
        fp_hits = [m.group(0) for m in FORBIDDEN_PAREN_RE.finditer(main_body)]
        if fp_hits:
            suspects.append(
                {
                    "type": "forbidden_parens",
                    "target": target,
                    "terms": fp_hits[:3],
                    "detail": f"{target} 正文含疑似解释性括号（{'、'.join(fp_hits[:3])}），按规范 C.4 应转为文末脚注。",
                }
            )

        # 2. Unexplained math symbols in card
        math_exprs = MATH_EXPR_RE.findall(body + "\n" + question)
        symbols: list[str] = []
        for expr in math_exprs:
            for sym in MATH_SYMBOL_RE.findall(expr):
                if sym not in symbols:
                    symbols.append(sym)
        if symbols:
            body_has_explain = bool(EXPLAIN_CUE_RE.search(footnotes)) or bool(EXPLAIN_CUE_RE.search(main_body))
            missing_syms = []
            for sym in symbols:
                # Check if symbol stem appears in footnotes or near an explanation cue in body
                stem = sym.split("^")[0]
                in_fn = stem in footnotes or sym in footnotes
                if not in_fn and not body_has_explain:
                    missing_syms.append(sym)
            if missing_syms:
                suspects.append(
                    {
                        "type": "unexplained_symbol",
                        "target": target,
                        "terms": missing_syms[:5],
                        "detail": f"{target} 含公式符号（{', '.join(missing_syms[:5])}）且正文/脚注未见明显释义，请核验单卡符号自足性。",
                    }
                )

        # 3. Unexpanded acronyms in isolated back
        body_no_math = MATH_EXPR_RE.sub(" ", body)
        acronyms = []
        for m in ACRONYM_RE.finditer(body_no_math):
            acr = m.group(1)
            if acr in ACRONYM_IGNORE or acr in acronyms:
                continue
            # Expanded if preceded by CJK + opening paren or followed by opening paren + CJK/words
            expanded = bool(
                re.search(rf"[\u4e00-\u9fffA-Za-z][）)]?\s*[（(][^）)\n]{{0,40}}\b{re.escape(acr)}\b", body_no_math)
                or re.search(rf"\b{re.escape(acr)}\b\s*[（(][\u4e00-\u9fffA-Za-z]", body_no_math)
            )
            if not expanded:
                acronyms.append(acr)
        if acronyms:
            suspects.append(
                {
                    "type": "unexpanded_acronym",
                    "target": target,
                    "terms": acronyms[:4],
                    "detail": f"{target} 背面出现未展开缩写（{', '.join(acronyms[:4])}），遮住正面后可能影响独立可读性。",
                }
            )
    return suspects


def _merge_intervals(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not spans:
        return []
    ordered = sorted(spans)
    merged = [ordered[0]]
    for s, e in ordered[1:]:
        ps, pe = merged[-1]
        if s <= pe + 2:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def _strip_citations(text: str) -> str:
    return re.sub(r"\([^)]{0,120}\b(?:19|20)\d{2}[a-z]?(?:\+[a-z])?[^)]{0,120}\)", "", text)


def _check_coverage_and_quotes(
    groups: list[dict[str, Any]],
    preflight_notes: dict[str, dict[str, Any]],
    find_quote_span: Any,
    clean_note_id: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    unmatched: list[dict[str, Any]] = []
    uncovered_suspects: list[dict[str, Any]] = []

    for g_idx, g in enumerate(groups):
        nid = clean_note_id(g.get("sourceNoteId", ""))
        pf_note = preflight_notes.get(nid, {})
        excerpts = pf_note.get("excerpts") or []
        spans_by_ex: dict[int, list[tuple[int, int]]] = {i: [] for i in range(len(excerpts))}

        def _process_quotes(quotes: Any, owner: str) -> None:
            if not isinstance(quotes, list):
                return
            for q in quotes:
                ex_idx = 0
                q_str = ""
                if isinstance(q, str):
                    q_str = q
                elif isinstance(q, list) and len(q) >= 2:
                    if isinstance(q[0], int):
                        ex_idx = q[0]
                    else:
                        continue  # extraContext anchor like "ctx-1"
                    q_str = str(q[1])
                elif isinstance(q, dict):
                    if isinstance(q.get("excerptIndex"), int):
                        ex_idx = q["excerptIndex"]
                    q_str = str(q.get("quote") or "")
                if not q_str:
                    continue
                if 0 <= ex_idx < len(excerpts):
                    ex_text = str(excerpts[ex_idx].get("text") or "")
                    span = find_quote_span(ex_text, q_str)
                    if span is None:
                        unmatched.append({"owner": owner, "excerptIndex": ex_idx, "quote": q_str[:120]})
                    else:
                        spans_by_ex[ex_idx].append(span)

        is_multi = len(groups) > 1
        prefix = f"groups[{g_idx}]." if is_multi else ""
        for c_idx, card in enumerate(g.get("cards") or []):
            _process_quotes(card.get("quotes"), f"{prefix}cards[{c_idx}]")
        for e_idx, ex_item in enumerate(g.get("excluded") or []):
            _process_quotes(ex_item.get("quotes"), f"{prefix}excluded[{e_idx}]")

        # Identify uncovered substantive segments (>= 60 non-citation chars)
        for ex_idx, ex_obj in enumerate(excerpts):
            if ex_obj.get("isImageOcr"):
                continue
            ex_text = str(ex_obj.get("text") or "")
            merged = _merge_intervals(spans_by_ex.get(ex_idx, []))
            gaps: list[tuple[int, int]] = []
            cursor = 0
            for s, e in merged:
                if s > cursor:
                    gaps.append((cursor, s))
                cursor = max(cursor, e)
            if cursor < len(ex_text):
                gaps.append((cursor, len(ex_text)))
            for s, e in gaps:
                raw_seg = ex_text[s:e].strip()
                cleaned_seg = re.sub(r"\s+", " ", _strip_citations(raw_seg)).strip(" .,;:\r\n")
                if len(cleaned_seg) >= 60:
                    snippet = raw_seg.replace("\r", " ").replace("\n", " ")
                    if len(snippet) > 160:
                        snippet = snippet[:157] + "…"
                    uncovered_suspects.append(
                        {
                            "type": "uncovered_segment",
                            "target": f"{prefix}coverage" if prefix else "coverage",
                            "detail": f"原文段 [{ex_idx}] 存在未归属片段（{len(cleaned_seg)} 字符），请确认无遗漏独立判断：\"{snippet}\"",
                        }
                    )

    return unmatched, uncovered_suspects


def _extract_relevant_page_snippets(
    pages_data: dict[str, Any] | None,
    preflight_notes: dict[str, dict[str, Any]],
    cards_flat: list[dict[str, Any]],
    max_chars: int = 1400,
) -> list[dict[str, Any]]:
    """Trim multi-page OCR dump down to only lines defining symbols/terms referenced in draft."""
    if not pages_data or not isinstance(pages_data.get("pages"), list):
        return []

    excerpt_texts = [
        str(ex.get("text") or "")
        for n in preflight_notes.values()
        for ex in (n.get("excerpts") or [])
    ]
    excerpt_norm = " ".join(re.sub(r"\s+", " ", t).lower() for t in excerpt_texts)

    # Collect target search keywords from math symbols & footnotes in draft
    keywords: list[str] = []
    draft_blob = "\n".join(
        f"{e['card'].get('question', '')}\n{e['card'].get('body', '')}" for e in cards_flat
    )
    for expr in MATH_EXPR_RE.findall(draft_blob):
        for kw in re.findall(r"[A-Za-z]{2,}", expr):
            low = kw.lower()
            if low not in {"text", "mathrm", "mathbf", "left", "right"} and low not in keywords:
                keywords.append(low)
    if not keywords:
        return []

    # Build whole-word regexes so e.g. 'stat' does not match 'station'/'static'
    kw_patterns = [re.compile(rf"(?<![A-Za-z]){re.escape(kw)}(?![A-Za-z])", re.IGNORECASE) for kw in keywords]
    caption_re = re.compile(r"\b(?:figure|table|movement of workpieces|precedence graph|objectives)\b", re.IGNORECASE)

    snippets: list[dict[str, Any]] = []
    total_chars = 0
    for page_obj in pages_data["pages"]:
        page_num = page_obj.get("page")
        lines = [ln.strip() for ln in str(page_obj.get("text") or "").splitlines() if ln.strip()]
        priority_hits: list[int] = []
        normal_hits: list[int] = []
        for idx, ln in enumerate(lines):
            low = ln.lower()
            if len(low) > 25 and low[:35] in excerpt_norm:
                continue  # Already in excerpt
            if caption_re.search(ln):
                priority_hits.append(idx)
            elif any(pat.search(ln) for pat in kw_patterns):
                normal_hits.append(idx)
        hit_indices = priority_hits + normal_hits
        if not hit_indices:
            continue
        # Merge +-1 line windows around hits, keeping captions guaranteed within budget
        picked_lines: list[str] = []
        used_idx: set[int] = set()
        for group_hits in (priority_hits, normal_hits):
            windows = [(max(0, idx - 1), min(len(lines) - 1, idx + 1)) for idx in group_hits]
            for s, e in _merge_intervals(windows):
                new_range = [i for i in range(s, e + 1) if i not in used_idx]
                if not new_range:
                    continue
                block = " | ".join(lines[i] for i in new_range)
                if total_chars + len(block) > max_chars:
                    continue
                picked_lines.append(block)
                used_idx.update(new_range)
                total_chars += len(block)
        if picked_lines:
            snippets.append({"page": page_num, "lines": picked_lines})
        if total_chars >= max_chars:
            break
    return snippets


def _decide_tier(
    groups: list[dict[str, Any]],
    preflight_notes: dict[str, dict[str, Any]],
    cards_flat: list[dict[str, Any]],
    mechanic_issues: list[str],
) -> tuple[str, str, list[str]]:
    reasons: list[str] = []
    if len(groups) >= 3:
        reasons.append(f"大批量批处理（{len(groups)} 组）")
    if len(cards_flat) >= 7:
        reasons.append(f"候选卡数较多（{len(cards_flat)} 张）")
    if mechanic_issues:
        reasons.append(f"存在机械硬错（{len(mechanic_issues)} 项）")

    for nid, note in preflight_notes.items():
        if note.get("suspiciousChars"):
            reasons.append(f"{nid[:8]} 含可疑扫描字符")
        if note.get("formulaWarnings"):
            reasons.append(f"{nid[:8]} 含公式告警")
        total_len = sum(len(str(ex.get("text") or "")) for ex in (note.get("excerpts") or []) if not ex.get("isImageOcr"))
        if total_len >= 1500:
            reasons.append(f"{nid[:8]} 原文较长（{total_len} 字符）")

    has_complex_math = False
    for entry in cards_flat:
        blob = f"{entry['card'].get('question', '')}\n{entry['card'].get('body', '')}"
        if COMPLEX_MATH_RE.search(blob):
            has_complex_math = True
    if has_complex_math:
        reasons.append("含复杂数学公式/不等式推导")

    if reasons:
        return "L2", "inherit", reasons
    return "L1", "flash", ["常规单卡或双卡批处理（无复杂推导或扫描告警）"]


def _normalize_groups(
    draft: dict[str, Any], preflight: dict[str, Any], clean_note_id: Any
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    pf_notes: dict[str, dict[str, Any]] = {}
    pf_order: list[str] = []
    for n in preflight.get("notes") or []:
        nid = clean_note_id(n.get("noteid", ""))
        if nid:
            pf_notes[nid] = n
            pf_order.append(nid)

    if isinstance(draft.get("groups"), list):
        groups = draft["groups"]
    else:
        default_nid = clean_note_id(draft.get("sourceNoteId") or "") or (pf_order[0] if pf_order else "")
        groups = [
            {
                "sourceNoteId": default_nid,
                "groupLabel": draft.get("groupLabel") or "",
                "cards": draft.get("cards") or [],
                "excluded": draft.get("excluded") or [],
            }
        ]
    return groups, pf_notes


def build_packet(
    preflight: dict[str, Any],
    draft: dict[str, Any],
    pages_data: dict[str, Any] | None = None,
    rubric_text: str = "",
) -> tuple[str, dict[str, Any]]:
    renderer = _load_renderer_module()
    clean_note_id = renderer.clean_note_id
    audit_card_mechanics = renderer.audit_card_mechanics
    find_quote_span = renderer.find_quote_span
    footnote_re = renderer.FOOTNOTE_DEF_RE

    groups, pf_notes = _normalize_groups(draft, preflight, clean_note_id)
    is_multi = len(groups) > 1

    cards_flat: list[dict[str, Any]] = []
    mechanic_issues: list[str] = []
    mechanic_warnings: list[str] = []

    for g_idx, g in enumerate(groups):
        prefix = f"groups[{g_idx}]." if is_multi else ""
        for c_idx, card in enumerate(g.get("cards") or []):
            target = f"{prefix}cards[{c_idx}]"
            cards_flat.append(
                {
                    "target": target,
                    "groupIndex": g_idx,
                    "cardIndex": c_idx,
                    "groupLabel": g.get("groupLabel") or "",
                    "card": card,
                }
            )
            iss, warn = audit_card_mechanics(card, target)
            mechanic_issues.extend(iss)
            mechanic_warnings.extend(warn)

    zh_topic, en_topic = _collect_topic_words(pf_notes, cards_flat, footnote_re)
    leak_suspects = _detect_lexical_leaks(cards_flat, zh_topic, en_topic, footnote_re)
    quality_suspects = _detect_card_quality_probes(cards_flat, footnote_re)
    unmatched_quotes, uncovered_suspects = _check_coverage_and_quotes(
        groups, pf_notes, find_quote_span, clean_note_id
    )

    all_suspects = leak_suspects + quality_suspects + uncovered_suspects
    page_snippets = _extract_relevant_page_snippets(pages_data, pf_notes, cards_flat)
    tier, model, tier_reasons = _decide_tier(groups, pf_notes, cards_flat, mechanic_issues)

    # Render compact Markdown packet
    parts: list[str] = []
    if rubric_text.strip():
        parts.append(rubric_text.strip())
        parts.append("\n---\n")

    parts.append("# 待复核输入包（Review Packet）\n")
    parts.append(f"- 组数：{len(groups)}｜候选卡：{len(cards_flat)}｜建议档位：{tier}（`{model}`）\n")

    # 1. Source excerpts
    parts.append("## 1. 原文边界（直接证据）\n")
    for g_idx, g in enumerate(groups):
        nid = clean_note_id(g.get("sourceNoteId", ""))
        note = pf_notes.get(nid, {})
        meta_ref = ""
        meta = note.get("metadata") or {}
        if meta.get("text"):
            first_line = str(meta["text"]).splitlines()[0].strip()
            meta_ref = f"｜{first_line}"
        page = (note.get("sourceAnchor") or {}).get("page")
        page_str = f"｜p.{page}" if page is not None else ""
        label = f"Group {g_idx} (`{nid[:8]}`{page_str}{meta_ref})"
        parts.append(f"### {label}")
        if note.get("suspiciousChars"):
            parts.append(f"- ⚠️ `suspiciousChars`: {json.dumps(note['suspiciousChars'], ensure_ascii=False)}")
        if note.get("formulaWarnings"):
            parts.append(f"- ⚠️ `formulaWarnings`: {json.dumps(note['formulaWarnings'], ensure_ascii=False)}")
        for ex in note.get("excerpts") or []:
            tag = " [ImageOCR-不拆卡]" if ex.get("isImageOcr") else ""
            text = re.sub(r"\r\n?", "\n", str(ex.get("text") or "")).strip()
            parts.append(f"> [{ex.get('index', 0)}{tag}] {text}")
        parts.append("")

    # 2. Adjacent-page matched definitions (if any)
    if page_snippets:
        parts.append("## 2. 原书相邻页相关定义片段（仅供参考，不扩材料边界）\n")
        for sn in page_snippets:
            parts.append(f"- **p.{sn['page']}**：" + " / ".join(sn["lines"]))
        parts.append("")

    # 3. Draft cards & excluded
    parts.append("## 3. 待审草稿与排除项\n")
    for g_idx, g in enumerate(groups):
        prefix = f"groups[{g_idx}]." if is_multi else ""
        if is_multi:
            parts.append(f"### Group {g_idx}: {g.get('groupLabel') or g.get('sourceNoteId', '')[:8]}")
        for c_idx, card in enumerate(g.get("cards") or []):
            target = f"{prefix}cards[{c_idx}]"
            q = (card.get("question") or "").strip()
            ctype = "Choice" if q.startswith("Q:") else ("QA" if q else "Cloze")
            skip_flag = "｜仅入知识树" if card.get("skipReviewDeck") else ""
            parts.append(f"#### `{target}`（{ctype}｜{card.get('role', '')}{skip_flag}）")
            if q:
                parts.append(f"- **正面**：{q}")
            parts.append(f"- **背面/正文**：\n{card.get('body', '').strip()}")
            parts.append("")
        excluded = g.get("excluded") or []
        if excluded:
            parts.append(f"**{prefix}excluded**：")
            for e_idx, ex in enumerate(excluded):
                disp = f" [{ex.get('disposition')}]" if ex.get("disposition") else ""
                parts.append(
                    f"- `{prefix}excluded[{e_idx}]`{disp}（{ex.get('role', '')}）：{ex.get('judgement', '')} — 理由：{ex.get('reason', '')}"
                )
            parts.append("")

    # 4. Pre-audit deterministic probe signals
    parts.append("## 4. 静态探针线索（机器预检，供你重点核裁，勿盲从误报）\n")
    if not mechanic_issues and not mechanic_warnings and not unmatched_quotes and not all_suspects:
        parts.append("- 全部静态探针与机械检查均为 0 告警；请直接执行三步对抗盲测与原文证伪。\n")
    else:
        for item in mechanic_issues:
            parts.append(f"- ❌ [mechanic_issue] {item}")
        for item in unmatched_quotes:
            parts.append(f"- ❌ [unmatched_quote] {item['owner']} 未匹配原文锚点：{item['quote']}")
        for item in mechanic_warnings:
            parts.append(f"- ⚠️ [mechanic_warning] {item}")
        for s in all_suspects:
            parts.append(f"- 🔍 [{s['type']}] {s['detail']}")
        parts.append("")

    packet_md = "\n".join(parts).strip() + "\n"

    probe_counts = {
        "crossCardLeaks": sum(1 for s in all_suspects if s["type"] == "cross_card_leak"),
        "sameCardLeaks": sum(1 for s in all_suspects if s["type"] == "same_card_leak"),
        "uncoveredSegments": sum(1 for s in all_suspects if s["type"] == "uncovered_segment"),
        "unexplainedSymbols": sum(1 for s in all_suspects if s["type"] == "unexplained_symbol"),
        "unexpandedAcronyms": sum(1 for s in all_suspects if s["type"] == "unexpanded_acronym"),
        "forbiddenParens": sum(1 for s in all_suspects if s["type"] == "forbidden_parens"),
    }

    receipt = {
        "ok": True,
        "recommendedTier": tier,
        "recommendedModel": model,
        "tierReasons": tier_reasons,
        "groupCount": len(groups),
        "cardCount": len(cards_flat),
        "packetBytes": len(packet_md.encode("utf-8")),
        "mechanicIssues": mechanic_issues,
        "mechanicWarnings": mechanic_warnings,
        "unmatchedQuotes": unmatched_quotes,
        "probeSummary": probe_counts,
        "suspects": all_suspects,
    }
    return packet_md, receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build compact semantic-review packet with static probes.")
    parser.add_argument("--preflight", required=True, help="Path to preflight.json")
    parser.add_argument("--draft", required=True, help="Path to review-draft.json")
    parser.add_argument("--pages", help="Optional path to pages.json from fetch-pages.sh")
    parser.add_argument(
        "--rubric",
        default=str(DEFAULT_RUBRIC),
        help="Path to compact semantic-review-rubric.md (pass '' to omit)",
    )
    parser.add_argument("--out", required=True, help="Output path for review-packet.md")
    parser.add_argument("--json", action="store_true", help="Print JSON summary receipt to stdout (default true)")
    args = parser.parse_args(argv)

    with open(args.preflight, encoding="utf-8") as fh:
        preflight = json.load(fh)
    with open(args.draft, encoding="utf-8") as fh:
        draft = json.load(fh)

    pages_data = None
    if args.pages and Path(args.pages).is_file():
        with open(args.pages, encoding="utf-8") as fh:
            pages_data = json.load(fh)

    rubric_text = ""
    if args.rubric and Path(args.rubric).is_file():
        rubric_text = Path(args.rubric).read_text(encoding="utf-8")

    packet_md, receipt = build_packet(preflight, draft, pages_data=pages_data, rubric_text=rubric_text)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(packet_md, encoding="utf-8")
    receipt["packetOut"] = str(out_path)
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
