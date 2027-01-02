#!/usr/bin/env python3
"""Single-command L0 precheck for staged 05_Study Obsidian topic drafts.

Directly reuses validators from sibling `ob_topic_apply.py`, `ob_study_lint.py`,
`ob_mn_sync_check.py`, and `~/.config/knowledge-qa/qa_verify.py`
so precheck and apply share one source of truth (zero rule drift).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

_KNOWLEDGE_QA_DIR = str(Path.home() / ".config" / "knowledge-qa")
if _KNOWLEDGE_QA_DIR not in sys.path:
    sys.path.insert(0, _KNOWLEDGE_QA_DIR)

import ob_mn_sync_check as sync_check  # noqa: E402
import ob_study_lint as study_lint  # noqa: E402
import ob_topic_apply as topic_apply  # noqa: E402
import qa_verify  # noqa: E402

OB_TOPIC_APPLY_PY = str(Path(__file__).resolve().parent / "ob_topic_apply.py")
DEFAULT_REDACT_TERMS = str(qa_verify.DEFAULT_REDACT_TERMS)

_FOOTNOTE_DEF_RE = re.compile(r"^\[\^([^\]\r\n]+)\]:[ \t]*(.*)$")
_ASCII_INT_RE = re.compile(r"[0-9]+")
_PAGE_ITEM_RE = re.compile(r"([0-9]+)(?:[ \t]*[–—-][ \t]*([0-9]+))?")
_BARE_PAGE_LIST_RE = re.compile(
    r"^[0-9]+(?:[ \t]*[–—-][ \t]*[0-9]+)?(?:[ \t]*[,，、][ \t]*[0-9]+(?:[ \t]*[–—-][ \t]*[0-9]+)?)*$"
)
_PAGE_RANGE_RE = re.compile(
    r"(?<![A-Za-z0-9/])pp?\.[ \t]*([0-9]+(?:[ \t]*[–—-][ \t]*[0-9]+)?(?:[ \t]*[,，、][ \t]*[0-9]+(?:[ \t]*[–—-][ \t]*[0-9]+)?)*)",
    re.IGNORECASE,
)
_PDF_CHINESE_PAGE_RANGE_RE = re.compile(
    r"PDF[ \t]*第[ \t]*([0-9]+(?:[ \t]*[–—-][ \t]*[0-9]+)?(?:[ \t]*[,，、][ \t]*[0-9]+(?:[ \t]*[–—-][ \t]*[0-9]+)?)*)[ \t]*页",
    re.IGNORECASE,
)
_PRINT_PAGE_RE = re.compile(
    r"(?:原书[ \t]*)?印刷[ \t]*((?:第[ \t]*[0-9]+(?:[ \t]*[–—-][ \t]*[0-9]+)?(?:[ \t]*[,，、][ \t]*[0-9]+(?:[ \t]*[–—-][ \t]*[0-9]+)?)*[ \t]*页|pp?\.[ \t]*[0-9]+(?:[ \t]*[–—-][ \t]*[0-9]+)?(?:[ \t]*[,，、][ \t]*[0-9]+(?:[ \t]*[–—-][ \t]*[0-9]+)?)*))",
    re.IGNORECASE,
)
_PDF_PHYSICAL_PAGE_LABEL_RE = re.compile(
    r"(?:PDF[ \t]*(?:物理(?:页|页码)?|p\.|第)|物理(?:页|页码))",
    re.IGNORECASE,
)
_MN_START_ANCHOR_LABEL_RE = re.compile(
    r"(?:MN|MarginNote)[^\n。；]{0,48}(?:起始[ \t]*)?锚点",
    re.IGNORECASE,
)
_INLINE_CODE_RE = re.compile(r"`[^`\r\n]*`")
_HTTP_URL_RE = re.compile(r"https?://[^\s)>\]\"']+", re.IGNORECASE)

DEFAULT_CITATION_PAGE_EXEMPT_TERMS = (
    "经父摘录核正",
    "跨页合并",
    "MN 历史卡原生元数据",
    "实查原书",
    "父摘录未标页",
)
DEFAULT_CITATION_PAGE_EXEMPT_TERMS_PATH = (
    Path.home() / ".config" / "knowledge-qa" / "citation-page-exempt-terms.json"
)
CITATION_PAGE_EXEMPT_TERMS_ENV = "KNOWLEDGE_QA_CITATION_PAGE_EXEMPT_TERMS"


def _load_citation_page_exempt_terms(
    path: Optional[Path] = None,
) -> tuple[List[str], Optional[str]]:
    explicit = False
    if path is not None:
        resolved = path.expanduser()
        explicit = True
    else:
        env_path = os.environ.get(CITATION_PAGE_EXEMPT_TERMS_ENV, "").strip()
        if env_path:
            resolved = Path(env_path).expanduser()
            explicit = True
        else:
            resolved = DEFAULT_CITATION_PAGE_EXEMPT_TERMS_PATH
    if not resolved.is_file():
        if explicit:
            return (
                [],
                f"[CITATION_PAGE_EXEMPT_TERMS_MISSING] 找不到显式指定的脚注页码豁免词表：{resolved}",
            )
        return list(DEFAULT_CITATION_PAGE_EXEMPT_TERMS), None
    try:
        payload = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return (
            [],
            f"[CITATION_PAGE_EXEMPT_TERMS_INVALID] 无法读取或解析脚注页码豁免词表 {resolved}：{exc}",
        )
    if not isinstance(payload, dict):
        return (
            [],
            f"[CITATION_PAGE_EXEMPT_TERMS_INVALID] 豁免词表 {resolved} 顶层必须为 JSON 对象",
        )
    schema_version = payload.get("schemaVersion")
    if (
        isinstance(schema_version, bool)
        or not isinstance(schema_version, int)
        or schema_version != 1
    ):
        return (
            [],
            f"[CITATION_PAGE_EXEMPT_TERMS_INVALID] 豁免词表 {resolved} schemaVersion 必须为整数 1",
        )
    raw_terms = payload.get("exemptTerms")
    if not isinstance(raw_terms, list) or not raw_terms:
        return (
            [],
            f"[CITATION_PAGE_EXEMPT_TERMS_INVALID] 豁免词表 {resolved} exemptTerms 必须为非空字符串数组",
        )
    terms: List[str] = []
    for raw_term in raw_terms:
        if not isinstance(raw_term, str):
            return (
                [],
                f"[CITATION_PAGE_EXEMPT_TERMS_INVALID] 豁免词表 {resolved} exemptTerms 含非字符串元素",
            )
        term = raw_term.strip()
        if not term:
            return (
                [],
                f"[CITATION_PAGE_EXEMPT_TERMS_INVALID] 豁免词表 {resolved} exemptTerms 含空字符串元素",
            )
        if term not in terms:
            terms.append(term)
    return terms, None


def _strip_code_and_http_urls(text: str) -> str:
    kept: List[str] = []
    in_fence = False
    for raw_line in (text or "").splitlines():
        if study_lint.FENCE_RE.match(raw_line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        cleaned = _INLINE_CODE_RE.sub(" ", raw_line)
        cleaned = _HTTP_URL_RE.sub(" ", cleaned)
        kept.append(cleaned)
    return "\n".join(kept)


def _normalize_page_ranges(ranges: Sequence[tuple[int, int]]) -> List[tuple[int, int]]:
    normalized: List[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if start <= 0 or end < start:
            continue
        if normalized and start <= normalized[-1][1] + 1:
            normalized[-1] = (normalized[-1][0], max(normalized[-1][1], end))
        else:
            normalized.append((start, end))
    return normalized


def _parse_page_list_fragment(fragment: str) -> tuple[List[tuple[int, int]], List[str]]:
    valid: List[tuple[int, int]] = []
    invalid: List[str] = []
    for item in _PAGE_ITEM_RE.finditer(fragment or ""):
        start_s = item.group(1)
        end_s = item.group(2)
        if len(start_s) > 9 or (end_s is not None and len(end_s) > 9):
            invalid.append(item.group(0).strip())
            continue
        start = int(start_s)
        end = int(end_s) if end_s is not None else start
        if start <= 0 or end < start:
            invalid.append(item.group(0).strip())
            continue
        valid.append((start, end))
    return valid, invalid


def _parse_page_ranges_with_invalid(text: str) -> tuple[List[tuple[int, int]], List[str]]:
    ranges: List[tuple[int, int]] = []
    invalid: List[str] = []
    for match in _PAGE_RANGE_RE.finditer(text or ""):
        valid_part, invalid_part = _parse_page_list_fragment(match.group(1))
        ranges.extend(valid_part)
        invalid.extend(invalid_part)
    return _normalize_page_ranges(ranges), invalid


def _parse_page_ranges(text: str) -> List[tuple[int, int]]:
    valid, _ = _parse_page_ranges_with_invalid(text)
    return valid


def _strip_print_page_mentions(text: str) -> str:
    return _PRINT_PAGE_RE.sub(" ", text or "")


def _parse_pdf_chinese_page_ranges_with_invalid(
    text: str,
) -> tuple[List[tuple[int, int]], List[str]]:
    ranges: List[tuple[int, int]] = []
    invalid: List[str] = []
    for match in _PDF_CHINESE_PAGE_RANGE_RE.finditer(text or ""):
        valid_part, invalid_part = _parse_page_list_fragment(match.group(1))
        ranges.extend(valid_part)
        invalid.extend(invalid_part)
    return _normalize_page_ranges(ranges), invalid


def _parse_pdf_chinese_page_ranges(text: str) -> List[tuple[int, int]]:
    valid, _ = _parse_pdf_chinese_page_ranges_with_invalid(text)
    return valid


def _parse_print_page_ranges(text: str) -> List[tuple[int, int]]:
    ranges: List[tuple[int, int]] = []
    for match in _PRINT_PAGE_RE.finditer(text or ""):
        valid, _ = _parse_page_list_fragment(match.group(1))
        ranges.extend(valid)
    return _normalize_page_ranges(ranges)


def _format_page_ranges(ranges: Sequence[tuple[int, int]]) -> str:
    normalized = _normalize_page_ranges(ranges)
    total = sum(end - start + 1 for start, end in normalized)
    if total <= 24:
        pages = [
            str(page)
            for start, end in normalized
            for page in range(start, end + 1)
        ]
        return "{" + ",".join(pages) + "}"
    return "{" + ",".join(
        f"{start}-{end}" if start != end else str(start)
        for start, end in normalized
    ) + "}"


def _subtract_page_ranges(
    inner: Sequence[tuple[int, int]],
    outer: Sequence[tuple[int, int]],
) -> List[tuple[int, int]]:
    inner_norm = _normalize_page_ranges(inner)
    outer_norm = _normalize_page_ranges(outer)
    diff: List[tuple[int, int]] = []
    for inner_start, inner_end in inner_norm:
        cursor = inner_start
        for outer_start, outer_end in outer_norm:
            if outer_end < cursor:
                continue
            if outer_start > inner_end:
                break
            if outer_start > cursor:
                diff.append((cursor, outer_start - 1))
            if outer_end >= inner_end:
                cursor = inner_end + 1
                break
            cursor = outer_end + 1
        if cursor <= inner_end:
            diff.append((cursor, inner_end))
    return _normalize_page_ranges(diff)


def _intersect_page_ranges(
    left: Sequence[tuple[int, int]],
    right: Sequence[tuple[int, int]],
) -> List[tuple[int, int]]:
    left_norm = _normalize_page_ranges(left)
    right_norm = _normalize_page_ranges(right)
    overlaps: List[tuple[int, int]] = []
    i = 0
    j = 0
    while i < len(left_norm) and j < len(right_norm):
        ls, le = left_norm[i]
        rs, re_ = right_norm[j]
        start = max(ls, rs)
        end = min(le, re_)
        if start <= end:
            overlaps.append((start, end))
        if le < re_:
            i += 1
        else:
            j += 1
    return _normalize_page_ranges(overlaps)


def _ranges_are_subset(
    inner: Sequence[tuple[int, int]],
    outer: Sequence[tuple[int, int]],
) -> bool:
    return not _subtract_page_ranges(inner, outer)


def _extract_footnote_blocks(body: str) -> List[tuple[str, str]]:
    lines = body.splitlines()
    blocks: List[tuple[str, str]] = []
    index = 0
    while index < len(lines):
        match = _FOOTNOTE_DEF_RE.match(lines[index])
        if not match:
            index += 1
            continue
        footnote_id = match.group(1)
        content = [match.group(2)]
        index += 1
        while index < len(lines):
            line = lines[index]
            if line.startswith((" ", "\t")):
                content.append(line.lstrip())
                index += 1
                continue
            if not line.strip():
                next_index = index + 1
                if next_index < len(lines) and lines[next_index].startswith((" ", "\t")):
                    content.append("")
                    index += 1
                    continue
            break
        blocks.append((footnote_id, "\n".join(content)))
    return blocks


def _extract_page_citations(
    body: str,
) -> List[tuple[str, List[tuple[int, int]], List[str], List[str], str]]:
    citations = []
    for footnote_id, text in _extract_footnote_blocks(body):
        cleaned = _strip_code_and_http_urls(text)
        physical_text = _strip_print_page_mentions(cleaned)
        annotated, invalid_tokens = _parse_page_ranges_with_invalid(physical_text)
        pdf_cn_ranges, pdf_cn_invalid = _parse_pdf_chinese_page_ranges_with_invalid(
            physical_text
        )
        annotated.extend(pdf_cn_ranges)
        invalid_tokens.extend(pdf_cn_invalid)
        annotated = _normalize_page_ranges(annotated)
        if not annotated and not invalid_tokens:
            continue
        cited_ids = []
        for match in sync_check.MN_LINK_RE.finditer(cleaned):
            note_id = match.group(1).upper()
            if note_id not in cited_ids:
                cited_ids.append(note_id)
        if cited_ids:
            citations.append(
                (footnote_id, annotated, cited_ids, invalid_tokens, cleaned)
            )
    return citations


def _card_page_ranges(node: Dict[str, Any]) -> List[tuple[int, int]]:
    anchor = node.get("sourceAnchor")
    anchor = anchor if isinstance(anchor, dict) else {}
    raw_page = anchor.get("page")
    numeric_start: Optional[int] = None
    if isinstance(raw_page, int) and not isinstance(raw_page, bool):
        numeric_start = raw_page
    elif isinstance(raw_page, str):
        raw_page = raw_page.strip()
        if _ASCII_INT_RE.fullmatch(raw_page) and len(raw_page) <= 9:
            numeric_start = int(raw_page)
        else:
            parsed = _parse_page_ranges(raw_page)
            if not parsed and _BARE_PAGE_LIST_RE.fullmatch(raw_page):
                valid_bare, _ = _parse_page_list_fragment(raw_page)
                parsed = _normalize_page_ranges(valid_bare)
            if parsed:
                return parsed
    if numeric_start is not None:
        raw_page_end = anchor.get("pageEnd")
        if (
            isinstance(raw_page_end, str)
            and _ASCII_INT_RE.fullmatch(raw_page_end.strip())
            and len(raw_page_end.strip()) <= 9
        ):
            raw_page_end = int(raw_page_end.strip())
        if (
            isinstance(raw_page_end, int)
            and not isinstance(raw_page_end, bool)
            and raw_page_end >= numeric_start
        ):
            page_ranges = _normalize_page_ranges([(numeric_start, raw_page_end)])
        else:
            page_ranges = _normalize_page_ranges([(numeric_start, numeric_start)])
        if page_ranges:
            return page_ranges
    return _parse_page_ranges(str(node.get("origin") or ""))


def _card_source_anchor_page_ranges(node: Dict[str, Any]) -> List[tuple[int, int]]:
    anchor = node.get("sourceAnchor")
    anchor = anchor if isinstance(anchor, dict) else {}
    raw_page = anchor.get("page")
    numeric_start: Optional[int] = None
    if isinstance(raw_page, int) and not isinstance(raw_page, bool):
        numeric_start = raw_page
    elif isinstance(raw_page, str):
        raw_page = raw_page.strip()
        if _ASCII_INT_RE.fullmatch(raw_page) and len(raw_page) <= 9:
            numeric_start = int(raw_page)
        else:
            parsed = _parse_page_ranges(raw_page)
            if not parsed and _BARE_PAGE_LIST_RE.fullmatch(raw_page):
                valid_bare, _ = _parse_page_list_fragment(raw_page)
                parsed = _normalize_page_ranges(valid_bare)
            if parsed:
                return parsed
    if numeric_start is None or numeric_start <= 0:
        return []
    raw_page_end = anchor.get("pageEnd")
    if (
        isinstance(raw_page_end, str)
        and _ASCII_INT_RE.fullmatch(raw_page_end.strip())
        and len(raw_page_end.strip()) <= 9
    ):
        raw_page_end = int(raw_page_end.strip())
    if (
        isinstance(raw_page_end, int)
        and not isinstance(raw_page_end, bool)
        and raw_page_end >= numeric_start
    ):
        return _normalize_page_ranges([(numeric_start, raw_page_end)])
    return [(numeric_start, numeric_start)]


def _declared_page_endpoints(ranges: Sequence[tuple[int, int]]) -> Set[int]:
    pages: Set[int] = set()
    for start, end in ranges:
        pages.add(start)
        pages.add(end)
    return pages


def _page_is_covered(page: int, ranges: Sequence[tuple[int, int]]) -> bool:
    return any(start <= page <= end for start, end in ranges)


def _citation_out_of_range_errors(
    stem: str,
    citations: Sequence[tuple],
    graph: Dict[str, Any],
    exempt_terms: Sequence[str] = (),
) -> List[str]:
    errors: List[str] = []
    nodes_by_id = graph.get("nodes_by_id") or {}
    for citation in citations:
        footnote_id = citation[0]
        declared_ranges = citation[1]
        cited_ids = citation[2]
        invalid_tokens = citation[3]
        footnote_text = citation[4] if len(citation) > 4 else ""
        if invalid_tokens or not declared_ranges:
            continue
        if any(term in footnote_text for term in exempt_terms if term):
            continue
        actual_ranges: List[tuple[int, int]] = []
        for note_id in cited_ids:
            actual_ranges.extend(
                _card_source_anchor_page_ranges(nodes_by_id.get(note_id) or {})
            )
        actual_ranges = _normalize_page_ranges(actual_ranges)
        if not actual_ranges:
            continue
        missing_ranges = _subtract_page_ranges(declared_ranges, actual_ranges)
        if missing_ranges:
            errors.append(
                f"[CITATION_PAGE_OUT_OF_RANGE] {stem}: 脚注 [^{footnote_id}] "
                f"显式页码/区间 {_format_page_ranges(missing_ranges)} 不在所引 MN 卡片原生 "
                f"sourceAnchor.page 集合 {_format_page_ranges(actual_ranges)} 内"
            )
    return errors


def _citation_unanchored_page_errors(
    stem: str,
    citations: Sequence[tuple],
    graph: Dict[str, Any],
    exempt_terms: Sequence[str] = (),
) -> List[str]:
    errors: List[str] = []
    nodes_by_id = graph.get("nodes_by_id") or {}
    for citation in citations:
        footnote_id = citation[0]
        declared_ranges = citation[1]
        cited_ids = citation[2]
        invalid_tokens = citation[3]
        footnote_text = citation[4] if len(citation) > 4 else ""
        if invalid_tokens or not declared_ranges:
            continue
        if any(term in footnote_text for term in exempt_terms if term):
            continue
        declared_pages = _declared_page_endpoints(declared_ranges)
        is_single_page = len(declared_pages) == 1 and all(
            start == end for start, end in declared_ranges
        )
        if not is_single_page:
            continue
        has_native_anchor = any(
            _card_source_anchor_page_ranges(nodes_by_id.get(note_id) or {})
            for note_id in cited_ids
        )
        if has_native_anchor:
            continue
        page = next(iter(declared_pages))
        errors.append(
            f"[CITATION_UNANCHORED_PAGE_INFERRED] {stem}: 脚注 [^{footnote_id}] "
            f"推定具体单页 p.{page}，但所引 MN 卡片均缺失有效原生 "
            "sourceAnchor.page，且未附受控核正声明"
        )
    return errors


def _citation_dual_page_warnings(
    stem: str,
    citations: Sequence[tuple],
    graph: Dict[str, Any],
) -> List[str]:
    warnings: List[str] = []
    nodes_by_id = graph.get("nodes_by_id") or {}
    for citation in citations:
        footnote_id = citation[0]
        physical_ranges = citation[1]
        cited_ids = citation[2]
        footnote_text = citation[4] if len(citation) > 4 else ""
        print_ranges = _parse_print_page_ranges(footnote_text)
        if not physical_ranges or not print_ranges:
            continue
        actual_ranges: List[tuple[int, int]] = []
        for note_id in cited_ids:
            actual_ranges.extend(
                _card_source_anchor_page_ranges(nodes_by_id.get(note_id) or {})
            )
        actual_ranges = _normalize_page_ranges(actual_ranges)
        overlap_ranges = _intersect_page_ranges(physical_ranges, actual_ranges)
        if not overlap_ranges:
            continue
        explicitly_distinguished = bool(
            _PDF_PHYSICAL_PAGE_LABEL_RE.search(footnote_text)
            and _MN_START_ANCHOR_LABEL_RE.search(footnote_text)
        )
        if explicitly_distinguished:
            continue
        warnings.append(
            f"[CITATION_DUAL_PAGE_CONFLATION_WARN] {stem}: 脚注 [^{footnote_id}] "
            f"同时写有 PDF/正文页码 {_format_page_ranges(overlap_ranges)} 与"
            f"原书印刷页 {_format_page_ranges(print_ranges)}，且前者与 MN 卡片"
            "原生 sourceAnchor.page 重合；请显式区分 PDF 物理页与 MN 起始锚点"
        )
    return warnings


def _citation_page_errors(
    stem: str,
    citations: Sequence[tuple],
    graph: Dict[str, Any],
    exempt_terms: Sequence[str] = (),
) -> List[str]:
    errors: List[str] = []
    nodes_by_id = graph.get("nodes_by_id") or {}
    for citation in citations:
        footnote_id, annotated_ranges, cited_ids = citation[0], citation[1], citation[2]
        invalid_tokens = citation[3] if len(citation) > 3 else []
        footnote_text = citation[4] if len(citation) > 4 else ""
        if invalid_tokens:
            errors.append(
                f"[CITATION_PAGE_MISMATCH] {stem}: 脚注 [^{footnote_id}] "
                f"含无效页码范围 {','.join(invalid_tokens)}"
            )
            continue
        if any(term in footnote_text for term in exempt_terms if term):
            continue
        actual_ranges: List[tuple[int, int]] = []
        all_cards_have_pages = True
        for note_id in cited_ids:
            page_ranges = _card_page_ranges(nodes_by_id.get(note_id) or {})
            if page_ranges:
                actual_ranges.extend(page_ranges)
            else:
                all_cards_have_pages = False
        if not actual_ranges:
            continue
        actual = _normalize_page_ranges(actual_ranges)
        annotated = _normalize_page_ranges(annotated_ranges)
        matches = (
            actual == annotated
            if all_cards_have_pages
            else _ranges_are_subset(actual, annotated)
        )
        if not matches:
            errors.append(
                f"[CITATION_PAGE_MISMATCH] {stem}: 脚注 [^{footnote_id}] "
                f"标注页码 {_format_page_ranges(annotated)} 与实际卡片页码 "
                f"{_format_page_ranges(actual)} 不一致"
            )
    return errors


def _load_staged_mn_graph(
    *,
    study_set: str,
    moc_json: Optional[str],
    rel_json: Optional[str],
) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    try:
        moc_path, rel_path_mn, _ = sync_check.resolve_data_source(moc_json, rel_json)
        moc_data, rel_data = sync_check.load_indices(moc_path, rel_path_mn, study_set)
        return sync_check.build_mn_graph(moc_data, rel_data), None
    except (Exception, SystemExit) as exc:
        if isinstance(exc, SystemExit):
            code = exc.code
            msg = str(code) if code is not None else "SystemExit"
        else:
            msg = str(exc)
        return None, msg


def _load_local_moc_graph(moc_json: Optional[str]) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not moc_json:
        return None, "未传入 --moc-json"
    try:
        moc_path = Path(moc_json).expanduser()
        moc_data = json.loads(moc_path.read_text(encoding="utf-8"))
        if not isinstance(moc_data, dict):
            return None, "moc-index.json 顶层必须为 JSON 对象"
        if not isinstance(moc_data.get("nodes"), list):
            evidence_cards: List[Dict[str, Any]] = []
            if isinstance(moc_data.get("note"), dict):
                evidence_cards.append(moc_data["note"])
            if isinstance(moc_data.get("root"), dict):
                evidence_cards.append(moc_data["root"])
            if isinstance(moc_data.get("cards"), list):
                evidence_cards.extend(
                    card for card in moc_data["cards"] if isinstance(card, dict)
                )
            bundles = moc_data.get("bundles")
            if isinstance(bundles, list):
                for bundle in bundles:
                    if not isinstance(bundle, dict):
                        continue
                    if isinstance(bundle.get("root"), dict):
                        evidence_cards.append(bundle["root"])
                    if isinstance(bundle.get("cards"), list):
                        evidence_cards.extend(
                            card
                            for card in bundle["cards"]
                            if isinstance(card, dict)
                        )
            if evidence_cards:
                nodes_by_id: Dict[str, Dict[str, Any]] = {}
                for card in evidence_cards:
                    note_id = str(card.get("noteid") or "").strip().upper()
                    if note_id and note_id not in nodes_by_id:
                        nodes_by_id[note_id] = dict(card)
                source_meta = moc_data.get("source")
                evidence_study_set = (
                    source_meta.get("studySet")
                    if isinstance(source_meta, dict)
                    else ""
                )
                moc_data = {
                    "studySet": moc_data.get("studySet") or evidence_study_set or "",
                    "nodes": list(nodes_by_id.values()),
                }
            else:
                return None, "moc-index.json 缺少 nodes，且不是 mn_live_query 证据包"
        return sync_check.build_mn_graph(moc_data, {"relations": []}), None
    except (OSError, ValueError) as exc:
        return None, str(exc)


def _compute_staged_mn_digest(
    staged_meta: Dict[str, Any],
    staged_text: str,
    *,
    study_set: str,
    moc_json: Optional[str],
    rel_json: Optional[str],
    offline: bool,
    graph: Optional[Dict[str, Any]] = None,
    graph_error: Optional[str] = None,
) -> tuple[Optional[str], List[str], List[str]]:
    """Compute live mn_cited_digest for staged draft using ob_mn_sync_check helpers.

    Returns (digest_or_none, warnings, broken_mn_links).
    """
    mn_roots = [str(r).upper() for r in (staged_meta.get("mn_roots") or []) if r]
    if not mn_roots or offline:
        return None, [], []

    if graph is None:
        if graph_error:
            return None, [f"mn_cited_digest 实时计算跳过（MN 数据不可用）：{graph_error}"], []
        graph, graph_error = _load_staged_mn_graph(
            study_set=study_set,
            moc_json=moc_json,
            rel_json=rel_json,
        )
        if graph is None:
            return None, [f"mn_cited_digest 实时计算跳过（MN 数据不可用）：{graph_error}"], []

    nodes_by_id = graph["nodes_by_id"]
    edges = graph["edges"]
    subtree_ids_fn = graph["subtree_ids"]

    cited: Set[str] = {u.upper() for u in topic_apply.extract_mn_uuids(staged_text)}
    watched_nodes: Set[str] = set(mn_roots)
    for rid in mn_roots:
        watched_nodes.update(subtree_ids_fn(rid))

    broken_links = sorted(uid for uid in cited if uid not in nodes_by_id)
    live_digest = sync_check.compute_cited_digest(cited, watched_nodes, nodes_by_id, edges)
    return (live_digest or None), [], broken_links


def _check_vault_wikilinks_and_images(
    vault: Path,
    stem: str,
    details: Dict[str, Any],
    *,
    allowed_pending_preread_svgs: Optional[Set[str]] = None,
) -> List[str]:
    """Check wikilinks, mn_* embeds, and preread_*.svg embeds against live vault."""
    errors: List[str] = []
    study_dir = vault / "05_Study"
    headings_by_stem: Dict[str, Set[str]] = {}
    if study_dir.is_dir():
        for md_path in study_dir.glob("*.md"):
            try:
                txt = md_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            _, body = study_lint.parse_study_frontmatter(txt)
            det = study_lint.extract_body_details(body)
            headings_by_stem[md_path.stem] = {h["text"] for h in det["headings"]}

    study_stems = set(headings_by_stem.keys()) | {stem}
    # Include staged note's own headings for self-links
    headings_by_stem[stem] = {h["text"] for h in details["headings"]}

    if study_dir.is_dir():
        for raw_link in details["wikilinks"]:
            target_full = raw_link.split("|", 1)[0].strip()
            if "#" in target_full:
                target_stem_raw, target_heading = target_full.split("#", 1)
                target_heading = target_heading.strip()
            else:
                target_stem_raw, target_heading = target_full, ""
            target_stem = Path(target_stem_raw.strip()).name if target_stem_raw.strip() else ""
            if not target_stem:
                continue
            if target_stem.lower().endswith(study_lint.ATTACHMENT_EXTS):
                continue

            if target_stem in study_stems:
                if (
                    target_heading
                    and not target_heading.startswith("^")
                    and target_heading not in headings_by_stem.get(target_stem, set())
                ):
                    errors.append(
                        f"{stem}: 失效 #H2 锚点 [[{target_stem}#{target_heading}]]"
                    )
            elif study_lint.STUDY_STEM_RE.match(target_stem):
                errors.append(f"{stem}: 失效 S 编号双链 [[{raw_link}]]")
            else:
                errors.append(f"{stem}: 非 05_Study 违规正文双链 [[{raw_link}]]")

    img_dir = vault / "01_附件" / "image"
    mn_files_on_disk: Set[str] = set()
    preread_files_on_disk: Set[str] = set()
    if img_dir.is_dir():
        for p in img_dir.iterdir():
            if not p.is_file():
                continue
            if p.name.startswith("mn_"):
                mn_files_on_disk.add(p.name)
            elif study_lint.PREREAD_SVG_NAME_RE.match(p.name):
                preread_files_on_disk.add(p.name)
    for fname in sorted(set(details["mn_embeds"])):
        if fname not in mn_files_on_disk:
            errors.append(f"{stem}: 缺失 mn_* 图片附件 {fname}")
    pending_svgs = allowed_pending_preread_svgs or set()
    for fname in sorted(set(details.get("preread_embeds") or [])):
        if fname not in preread_files_on_disk and fname not in pending_svgs:
            errors.append(f"[MISSING_PREREAD_IMAGE] {stem}: 缺失 preread_*.svg 图片附件 {fname}")
    for leak in details.get("temp_path_leaks") or []:
        errors.append(
            f"[PREREAD_TEMP_PATH_LEAK] {stem}:L{leak['line']}: 图片链接泄露临时/外部路径 {leak['target']}"
        )

    return errors


def _build_apply_spec_template(
    *,
    staged_path: Path,
    staged_sha: str,
    vault: Path,
    verdict_path: str,
    sig_path: str,
    job_id: Optional[str] = None,
    ticket_id: Optional[str] = None,
    round_num: int = 1,
    preread_contract_path: Optional[str] = None,
    preread_coverage_path: Optional[str] = None,
) -> Dict[str, Any]:
    receipt_path = str(staged_path.parent / f"{staged_path.stem}.apply-receipt.json")
    argv = [
        "python3",
        OB_TOPIC_APPLY_PY,
        "--files",
        str(staged_path),
        "--vault",
        str(vault),
        "--qa-verdict",
        verdict_path,
        "--qa-sig",
        sig_path,
        "--json-out",
        receipt_path,
    ]
    if job_id:
        argv.extend(["--job-id", job_id])
    if preread_contract_path:
        argv.extend(["--preread-contract", str(preread_contract_path)])
    if preread_coverage_path:
        argv.extend(["--preread-coverage", str(preread_coverage_path)])
    tpl: Dict[str, Any] = {
        "schemaVersion": 1,
        "stage": "topic_output",
        "round": round_num,
        "artifactPath": str(staged_path),
        "artifactSha256": staged_sha,
        "verdictPath": verdict_path,
        "sigPath": sig_path,
        "lockScope": "ob-write",
        "applyCommands": [
            {
                "argv": argv,
                "cwd": str(staged_path.parent),
                "timeoutSec": 180,
                "stdoutReceiptPath": receipt_path,
            }
        ],
    }
    if job_id:
        tpl["jobId"] = job_id
    if ticket_id:
        tpl["ticketId"] = ticket_id
    return tpl


def run_precheck(
    *,
    staged_path: Path,
    target_path: Path,
    vault: Optional[Path] = None,
    redact_terms_path: Optional[Path] = None,
    citation_page_exempt_terms_path: Optional[Path] = None,
    study_set: str = "知识树",
    moc_json: Optional[str] = None,
    rel_json: Optional[str] = None,
    offline: bool = False,
    max_h2_len: int = 28,
    max_sentence_len: int = 120,
    max_roots: int = 5,
    warn_h2: int = 5,
    red_h2: int = 7,
    warn_chars: int = 7000,
    red_chars: int = 10000,
    verdict_path: Optional[str] = None,
    sig_path: Optional[str] = None,
    job_id: Optional[str] = None,
    ticket_id: Optional[str] = None,
    round_num: int = 1,
    preread_contract_path: Optional[str] = None,
    preread_coverage_path: Optional[str] = None,
) -> Dict[str, Any]:
    blocking_errors: List[str] = []
    warnings: List[str] = []

    staged_resolved = staged_path.expanduser().resolve()
    target_resolved = target_path.expanduser().resolve()

    if not staged_resolved.is_file():
        return {
            "ok": False,
            "blockingErrors": [f"[STAGED_NOT_FOUND] 找不到暂存文件：{staged_resolved}"],
            "warnings": [],
            "stagedSha256": None,
            "mnCitedDigest": None,
            "redactionClean": False,
            "applySpecTemplate": None,
        }

    # Resolve vault root from explicit flag, or infer from target path (.../05_Study/<stem>.md)
    if vault is None:
        if target_resolved.parent.name == "05_Study":
            vault = target_resolved.parent.parent
        else:
            vault = sync_check.resolve_vault(None)
    vault_resolved = vault.expanduser().resolve()

    raw_bytes = staged_resolved.read_bytes()
    staged_sha = qa_verify.compute_bytes_sha256(raw_bytes)
    staged_text = raw_bytes.decode("utf-8")

    stem = target_resolved.stem
    rel_path = (
        target_resolved.relative_to(vault_resolved).as_posix()
        if str(target_resolved).startswith(str(vault_resolved))
        else target_resolved.name
    )

    existed = target_resolved.is_file()
    existing_text = target_resolved.read_text(encoding="utf-8") if existed else ""
    prev_meta, prev_body = (
        study_lint.parse_study_frontmatter(existing_text) if existed else ({}, "")
    )
    prev_publish = prev_meta.get("publish") is True if existed else False

    # 1. YAML frontmatter check
    fm_lines, _, _ = topic_apply.split_frontmatter_lines(staged_text)
    staged_meta, staged_body = study_lint.parse_study_frontmatter(staged_text)
    if fm_lines is None:
        blocking_errors.append(
            f"[FRONTMATTER_MISSING] {stem}: 缺失合法 YAML frontmatter（--- ... ---）"
        )
    else:
        if not staged_meta.get("status") or staged_meta.get("has_legacy_dates"):
            blocking_errors.append(
                f"[FRONTMATTER_STATUS_INVALID] {stem}: 缺失状态或含旧时间字段"
            )
        if staged_meta.get("status") and staged_meta["status"] not in study_lint.VALID_STATUSES:
            blocking_errors.append(
                f"[FRONTMATTER_STATUS_INVALID] {stem}: 非法状态值「{staged_meta['status']}」（仅允许 雏形/生长中/常青）"
            )
        tags_norm = [
            sync_check.normalize_tag(t)
            for t in (staged_meta.get("tags") or [])
            if sync_check.normalize_tag(t)
        ]
        if not any(t.lower().startswith("area/") for t in tags_norm):
            blocking_errors.append(
                f"[FRONTMATTER_AREA_TAG_MISSING] {stem}: 缺少 Area/* 标签"
            )

    details = study_lint.extract_body_details(staged_body)
    fm_line_offset = study_lint._frontmatter_line_offset(staged_text)
    page_citations = _extract_page_citations(staged_body)
    needs_digest_graph = not offline and bool(staged_meta.get("mn_roots"))
    mn_graph: Optional[Dict[str, Any]] = None
    mn_graph_error: Optional[str] = None
    page_graph: Optional[Dict[str, Any]] = None
    if needs_digest_graph:
        mn_graph, mn_graph_error = _load_staged_mn_graph(
            study_set=study_set,
            moc_json=moc_json,
            rel_json=rel_json,
        )
        page_graph = mn_graph
    if page_citations:
        if page_graph is None and moc_json:
            page_graph, _ = _load_local_moc_graph(moc_json)
        elif page_graph is None and not offline and not needs_digest_graph:
            page_graph, _ = _load_staged_mn_graph(
                study_set=study_set,
                moc_json=moc_json,
                rel_json=rel_json,
            )

    # 2. Core body rules for 生长中 / 常青
    staged_status = staged_meta.get("status") or ""
    if staged_status in ("生长中", "常青"):
        body_no_code = study_lint._strip_fenced_and_inline_code(staged_body)
        if not sync_check.MN_LINK_RE.search(body_no_code):
            blocking_errors.append(
                f"[MISSING_MN_FOOTNOTE] {stem}: {staged_status} 课题缺少有效 marginnote4app:// 溯源链接"
            )
        if not any(h["level"] == 2 and h["text"] == "开放问题" for h in details["headings"]):
            blocking_errors.append(
                f"[MISSING_OPEN_QUESTIONS] {stem}: {staged_status} 课题缺少 ## 开放问题"
            )

    # 3. MarginNote prose hygiene (same helper as ob_topic_apply.py)
    hygiene = topic_apply.check_prose_mn_hygiene(staged_text)
    if hygiene["has_top_mn_entry"]:
        blocking_errors.append(
            f"[TOP_MN_ENTRY_DISALLOWED] {stem}: 正文含禁止的顶部 MarginNote 入口引文块"
        )
    if hygiene["inline_mn_link_lines"]:
        lines_s = ",".join(str(n) for n in hygiene["inline_mn_link_lines"][:5])
        blocking_errors.append(
            f"[INLINE_MN_LINK] {stem}: 正文散文含行内 marginnote4app:// 链接（正文行 {lines_s}）"
        )

    # 4. Glossary _Avoid_ forbidden words (e.g., 工序组)
    _, avoid_rules = study_lint.parse_glossary_avoid_entries(vault_resolved)
    for hit in study_lint.find_glossary_avoid_hits(staged_body, avoid_rules):
        blocking_errors.append(
            f"[GLOSSARY_AVOID] {stem}: 正文命中术语禁用词 _Avoid_ 「{hit['avoid_word']}」（规范词：{hit['term']}）"
        )

    # 5. Nested list indentation (2/3 spaces disallowed)
    for issue in study_lint.find_nested_list_indent_issues(
        staged_body,
        stem=stem,
        rel_path=rel_path,
        line_offset=fm_line_offset,
    ):
        blocking_errors.append(
            f"[NESTED_LIST_INDENT] {stem}:L{issue['line']}: 正文嵌套列表缩进 {issue['indent']} 空格（{issue['message']}）"
        )

    # 6. Single sentence length > max_sentence_len (120 chars) — hard block in precheck
    long_sents = [s for s in details["prose_sentences"] if s[0] > max_sentence_len]
    if long_sents:
        max_len, sample = max(long_sents, key=lambda x: x[0])
        blocking_errors.append(
            f"[LONG_SENTENCE] {stem}: 含 {len(long_sents)} 处超长单句（最长 {max_len} 字>{max_sentence_len}，示例：{sample[:60]}）"
        )

    # 7. Footnote ref/def pairing & long H2 headings
    ref_set = set(details["fn_refs"])
    def_set = set(details["fn_defs"])
    undef = sorted(ref_set - def_set)
    orphan = sorted(def_set - ref_set)
    if undef:
        blocking_errors.append(
            f"[UNDEFINED_FOOTNOTE_REF] {stem}: 未定义脚注引用 {','.join(undef)}"
        )
    if orphan:
        blocking_errors.append(
            f"[ORPHAN_FOOTNOTE_DEF] {stem}: 孤立脚注定义 {','.join(orphan)}"
        )
    citation_page_exempt_terms, exempt_terms_error = _load_citation_page_exempt_terms(
        citation_page_exempt_terms_path
    )
    if exempt_terms_error:
        blocking_errors.append(exempt_terms_error)
    if page_graph is not None and page_citations:
        blocking_errors.extend(
            _citation_page_errors(
                stem,
                page_citations,
                page_graph,
                exempt_terms=citation_page_exempt_terms,
            )
        )
        blocking_errors.extend(
            _citation_out_of_range_errors(
                stem,
                page_citations,
                page_graph,
                exempt_terms=citation_page_exempt_terms,
            )
        )
        blocking_errors.extend(
            _citation_unanchored_page_errors(
                stem,
                page_citations,
                page_graph,
                exempt_terms=citation_page_exempt_terms,
            )
        )
        warnings.extend(
            _citation_dual_page_warnings(stem, page_citations, page_graph)
        )
    elif page_citations:
        for citation in page_citations:
            footnote_id = citation[0]
            invalid_tokens = citation[3]
            if invalid_tokens:
                blocking_errors.append(
                    f"[CITATION_PAGE_MISMATCH] {stem}: 脚注 [^{footnote_id}] "
                    f"含无效页码范围 {','.join(invalid_tokens)}"
                )
    for h in details["headings"]:
        if h["level"] == 2 and h["text"] != "开放问题" and len(h["text"]) > max_h2_len:
            blocking_errors.append(
                f"[LONG_H2] {stem}: 长 H2({len(h['text'])}字>{max_h2_len})「{h['text']}」"
            )

    # 8. Vault-relative wikilinks, mn_* / preread_*.svg images & preread hygiene
    allowed_pending_preread_svgs: Set[str] = set()
    preread_contract_sha: Optional[str] = None
    preread_contract_resolved_str: Optional[str] = None
    if preread_contract_path:
        pc = topic_apply.load_and_validate_preread_contract(preread_contract_path)
        if not pc.get("ok"):
            blocking_errors.append(
                f"[{pc.get('code', 'PREREAD_CONTRACT_INVALID')}] {stem}: {pc.get('error')}"
            )
        else:
            preread_contract_sha = pc["contractSha256"]
            preread_contract_resolved_str = str(Path(preread_contract_path).expanduser().resolve())
            referenced_prereads = set(details.get("preread_embeds") or [])
            for svg in pc["prereadSvgs"]:
                vname = svg["vaultFilename"]
                raw_asset = svg.get("assetPath")
                exp_sha = svg.get("sha256")
                if not isinstance(raw_asset, str) or not raw_asset.strip():
                    if vname in referenced_prereads:
                        blocking_errors.append(
                            f"[PREREAD_SVG_MISSING] {stem}: preread_svg {svg['id']} ({vname}) 缺少 assetPath"
                        )
                    continue
                ap = Path(raw_asset).expanduser()
                if not ap.is_file():
                    if vname in referenced_prereads:
                        blocking_errors.append(
                            f"[PREREAD_SVG_MISSING] {stem}: preread_svg {svg['id']} ({vname}) 源文件不存在：{ap}"
                        )
                    continue
                if not isinstance(exp_sha, str) or not qa_verify.SHA256_HEX_RE.match(exp_sha):
                    if vname in referenced_prereads:
                        blocking_errors.append(
                            f"[PREREAD_SVG_SHA_MISMATCH] {stem}: preread_svg {svg['id']} ({vname}) sha256 非法"
                        )
                    continue
                actual_sha = qa_verify.compute_file_sha256(ap)
                if actual_sha != exp_sha:
                    if vname in referenced_prereads:
                        blocking_errors.append(
                            f"[PREREAD_SVG_SHA_MISMATCH] {stem}: preread_svg {svg['id']} ({vname}) SHA-256 不一致"
                        )
                    continue
                allowed_pending_preread_svgs.add(vname)

    for hcode, hmsg in topic_apply.check_preread_draft_hygiene(staged_text):
        blocking_errors.append(f"[{hcode}] {stem}: {hmsg}")

    for wl_err in _check_vault_wikilinks_and_images(
        vault_resolved,
        stem,
        details,
        allowed_pending_preread_svgs=allowed_pending_preread_svgs,
    ):
        blocking_errors.append(wl_err)

    # 9. Public redaction check (same helper as ob_topic_apply.py)
    effective_publish = (
        (staged_meta.get("publish") is True)
        if staged_meta.get("publish") is not None
        else prev_publish
    )
    terms_p = redact_terms_path if redact_terms_path is not None else Path(DEFAULT_REDACT_TERMS)
    rres = qa_verify.check_public_redaction(staged_text, terms_path=terms_p)
    redaction_clean = bool(rres.get("ok"))
    if not redaction_clean:
        hits = rres.get("hits") or []
        if hits:
            hit_desc = ", ".join(
                f"{h['category']}:{h['matched']}(L{h['line']})" for h in hits[:5]
            )
            msg = f"[PUBLIC_REDACTION_BLOCKED] {stem}: 命中私有脱敏词表：{hit_desc}"
            if effective_publish:
                blocking_errors.append(msg)
            else:
                warnings.append(msg + "（当前 publish=false，转公开前须清除）")
        else:
            code = str(rres.get("code") or "PUBLIC_REDACTION_BLOCKED")
            msg = f"[{code}] {stem}: 公网脱敏词表检查失败：{rres.get('error')}"
            if effective_publish:
                blocking_errors.append(msg)
            else:
                warnings.append(msg)

    # 10. Bloat threshold check (same thresholds/waiver rules as ob_study_lint.py)
    if staged_status in study_lint.BLOAT_STATUSES:
        h2_list = [
            h["text"]
            for h in details["headings"]
            if h["level"] == 2 and not study_lint.is_excluded_core_h2(h["text"])
        ]
        h2_core = len(h2_list)
        body_chars = len(staged_body.strip())
        mn_roots_count = len(staged_meta.get("mn_roots") or [])

        reasons: List[str] = []
        if h2_core >= red_h2:
            reasons.append(f"核心 H2 {h2_core} 条 ≥ 红灯阈值 {red_h2}")
        elif h2_core >= warn_h2:
            reasons.append(f"核心 H2 {h2_core} 条 ≥ 黄灯阈值 {warn_h2}")
        if body_chars >= red_chars:
            reasons.append(f"正文 {body_chars} 字 ≥ 红灯阈值 {red_chars}")
        elif body_chars >= warn_chars:
            reasons.append(f"正文 {body_chars} 字 ≥ 黄灯阈值 {warn_chars}")
        if mn_roots_count > max_roots:
            reasons.append(f"mn_roots {mn_roots_count} 个 > 阈值 {max_roots}")

        raw_level = (
            "red"
            if (h2_core >= red_h2 or body_chars >= red_chars)
            else ("yellow" if (h2_core >= warn_h2 or body_chars >= warn_chars or mn_roots_count > max_roots) else "ok")
        )
        if raw_level in ("red", "yellow"):
            waiver = staged_meta.get("split_waiver")
            is_waived = False
            if isinstance(waiver, dict):
                base_h2 = waiver.get("base_h2")
                base_chars = waiver.get("base_chars")
                if base_h2 is not None and base_chars is not None:
                    chars_limit = int(base_chars * 1.3)
                    if h2_core < base_h2 + 2 and body_chars < chars_limit:
                        is_waived = True
                    else:
                        reasons.append("split_waiver 已失效")
            if not is_waived:
                reason_s = "；".join(reasons)
                if raw_level == "red":
                    blocking_errors.append(
                        f"[BLOAT_RED] {stem}: 课题膨胀红灯（{reason_s}），需先拆分或分叉"
                    )
                else:
                    warnings.append(f"[BLOAT_YELLOW] {stem}: 课题膨胀黄灯（{reason_s}）")

    # 11. Target-relative apply gates (C/D/E parity with ob_topic_apply.py)
    prev_status = prev_meta.get("status") or ""
    if staged_status == "常青" and (not existed or prev_status != "常青"):
        blocking_errors.append(
            f"[EVERGREEN_PROMOTION_BLOCKED] {stem}: 无授权禁止直接写入「状态: 常青」"
        )

    if existed:
        prev_lines = topic_apply.count_nonempty_body_lines(prev_body)
        new_lines = topic_apply.count_nonempty_body_lines(staged_body)
        prev_fns = topic_apply.extract_footnote_def_ids(prev_body)
        new_fns = topic_apply.extract_footnote_def_ids(staged_body)
        removed_fns = sorted(prev_fns - new_fns)
        line_drop_ratio = (
            (prev_lines - new_lines) / prev_lines if prev_lines > 0 else 0.0
        )
        if line_drop_ratio >= 0.30 or removed_fns:
            reasons_d: List[str] = []
            if line_drop_ratio >= 0.30:
                reasons_d.append(
                    f"正文非空行删减 {line_drop_ratio:.1%} ({prev_lines}→{new_lines})"
                )
            if removed_fns:
                reasons_d.append(f"删除既有脚注编号 {','.join(removed_fns)}")
            blocking_errors.append(
                f"[MAJOR_REFACTOR_BLOCKED] {stem}: 触发大面积删段/删脚注保护（{'；'.join(reasons_d)}）"
            )
    else:
        if (vault_resolved / "05_Study").is_dir():
            dup_details = topic_apply.find_duplicate_topic_hits_detail(
                vault_resolved, stem, staged_meta, staged_body
            )
            if dup_details:
                dup_desc = "; ".join(h["desc"] for h in dup_details)
                blocking_errors.append(
                    f"[DUPLICATE_TOPIC_BLOCKED] {stem}: 疑似重复建文（命中：{dup_desc}）"
                )

    # 12. Advisory prose signals (aligned with ob_study_lint.py)
    fn_def_count = len(details["fn_defs"])
    prose_chars = details["prose_char_count"]
    if staged_status != "雏形" and fn_def_count >= 10 and prose_chars > 0:
        density = round(fn_def_count / prose_chars * 1000.0, 1)
        if density > 10.0:
            warnings.append(
                f"{stem}: 脚注偏密（{fn_def_count} 条，{density}/千字，建议按论证点合并）"
            )
    if len(staged_meta.get("mn_roots") or []) > max_roots:
        warnings.append(f"{stem}: mn_roots 偏宽({len(staged_meta['mn_roots'])}个)")

    # 13. mnCitedDigest calculation (when online & mn_roots exist)
    mn_digest, digest_warnings, broken_mn = _compute_staged_mn_digest(
        staged_meta,
        staged_text,
        study_set=study_set,
        moc_json=moc_json,
        rel_json=rel_json,
        offline=offline,
        graph=mn_graph,
        graph_error=mn_graph_error,
    )
    warnings.extend(digest_warnings)
    if broken_mn:
        blocking_errors.append(
            f"[MN_BROKEN_LINKS] {stem}: 存在失效 MN 链接（{len(broken_mn)}）：{','.join(broken_mn[:3])}"
        )

    eff_verdict = verdict_path or str(staged_resolved.parent / f"{stem}.qa-verdict-r{round_num}.json")
    eff_sig = sig_path or f"{eff_verdict}.sig"
    apply_spec = _build_apply_spec_template(
        staged_path=staged_resolved,
        staged_sha=staged_sha,
        vault=vault_resolved,
        verdict_path=eff_verdict,
        sig_path=eff_sig,
        job_id=job_id,
        ticket_id=ticket_id,
        round_num=round_num,
        preread_contract_path=preread_contract_resolved_str,
        preread_coverage_path=preread_coverage_path,
    )

    out: Dict[str, Any] = {
        "ok": len(blocking_errors) == 0,
        "blockingErrors": blocking_errors,
        "warnings": warnings,
        "stagedSha256": staged_sha,
        "mnCitedDigest": mn_digest,
        "redactionClean": redaction_clean,
        "effectivePublish": effective_publish,
        "applySpecTemplate": apply_spec,
    }
    if preread_contract_sha:
        out["prereadContractSha256"] = preread_contract_sha
    return out


def _render_human(result: Dict[str, Any]) -> str:
    badge = "PASS" if result["ok"] else "FAIL"
    lines = [
        f"## OB 课题前置硬校验（{badge}）",
        f"- `stagedSha256`: `{result.get('stagedSha256')}`",
        f"- `mnCitedDigest`: `{result.get('mnCitedDigest')}`",
        f"- `redactionClean`: `{result.get('redactionClean')}`",
    ]
    if result["blockingErrors"]:
        lines.append(f"- 阻塞错误（{len(result['blockingErrors'])}）：")
        for err in result["blockingErrors"]:
            lines.append(f"  - [FAIL] {err}")
    if result["warnings"]:
        lines.append(f"- 告警（{len(result['warnings'])}）：")
        for w in result["warnings"]:
            lines.append(f"  - [WARN] {w}")
    return "\n".join(lines) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    sync_check.configure_utf8_stdio()
    ap = argparse.ArgumentParser(
        description="单命令一体化 OB 常青课题前置硬校验（100% 复用 ob_topic_apply / ob_study_lint / qa_verify）"
    )
    ap.add_argument("--staged", required=True, help="暂存 Markdown 草稿路径")
    ap.add_argument("--target", required=True, help="目标 Vault 笔记路径（如 <vault>/05_Study/S26Q4_001.md）")
    ap.add_argument(
        "--redact-terms",
        default=DEFAULT_REDACT_TERMS,
        help="公网脱敏词表 JSON 路径",
    )
    ap.add_argument(
        "--citation-page-exempt-terms",
        default=None,
        help=(
            "脚注页码受控核正关键词 L1 JSON 路径"
            f"（默认 {DEFAULT_CITATION_PAGE_EXEMPT_TERMS_PATH}；"
            f"可用环境变量 {CITATION_PAGE_EXEMPT_TERMS_ENV} 覆盖）"
        ),
    )
    ap.add_argument("--vault", default=None, help="Obsidian Vault 根目录（默认从 --target 推断）")
    ap.add_argument("--study-set", default="知识树", help="MarginNote 学习集名称")
    ap.add_argument("--moc-json", default=None, help="离线 moc-index.json 路径（可选）")
    ap.add_argument("--rel-json", default=None, help="离线 relations.json 路径（可选）")
    ap.add_argument("--offline", action="store_true", help="跳过实时 MN 连接与 mnCitedDigest 计算")
    ap.add_argument("--verdict-path", default=None, help="可选：填入 applySpecTemplate 的 verdictPath")
    ap.add_argument("--sig-path", default=None, help="可选：填入 applySpecTemplate 的 sigPath")
    ap.add_argument("--job-id", default=None, help="可选：填入 applySpecTemplate 的 jobId")
    ap.add_argument("--ticket-id", default=None, help="可选：填入 applySpecTemplate 的 ticketId")
    ap.add_argument("--round", type=int, default=1, help="可选：填入 applySpecTemplate 的 round")
    ap.add_argument("--preread-contract", default=None, help="可选：经主人确认的 preread-contract.json 路径")
    ap.add_argument("--preread-coverage", default=None, help="可选：独立 preread-coverage.json 路径")
    ap.add_argument("--json", action="store_true", help="输出结构化 JSON")
    args = ap.parse_args(argv)

    result = run_precheck(
        staged_path=Path(args.staged),
        target_path=Path(args.target),
        vault=Path(args.vault) if args.vault else None,
        redact_terms_path=Path(args.redact_terms) if args.redact_terms else None,
        citation_page_exempt_terms_path=(
            Path(args.citation_page_exempt_terms)
            if args.citation_page_exempt_terms
            else None
        ),
        study_set=args.study_set,
        moc_json=args.moc_json,
        rel_json=args.rel_json,
        offline=args.offline,
        verdict_path=args.verdict_path,
        sig_path=args.sig_path,
        job_id=args.job_id,
        ticket_id=args.ticket_id,
        round_num=args.round,
        preread_contract_path=args.preread_contract,
        preread_coverage_path=args.preread_coverage,
    )

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(_render_human(result))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
