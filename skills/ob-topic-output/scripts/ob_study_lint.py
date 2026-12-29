#!/usr/bin/env python3
"""Read-only lint and open-question/doing aggregator for Obsidian 05_Study notes.

Checks metadata hygiene, doing queue staleness, pure 05_Study wikilink boundaries,
#H2 anchor integrity, footnote pairing, mn_* image attachment hygiene, and aggregates
## 开放问题 items ([MN待办], 待证假设, 材料缺口) across the entire 05_Study folder.
Never modifies any file in the Obsidian vault.
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ob_mn_sync_check as sync_check  # noqa: E402


DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})$")
FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
WIKILINK_NON_EMBED_RE = re.compile(r"(?<!!)\[\[([^\]]+)\]\]")
EMBED_MN_IMG_RE = re.compile(r"!\[\[(mn_[^\]|]+?)(?:\|[^\]]+)?\]\]")
PREREAD_SVG_NAME_RE = re.compile(r"^preread_[A-Za-z0-9._-]+_[A-Za-z0-9._-]+\.svg$")
PREREAD_SLUG_OR_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
EMBED_PREREAD_SVG_RE = re.compile(
    r"!\[\[(preread_[A-Za-z0-9._-]+_[A-Za-z0-9._-]+\.svg)(?:[|#][^\]]+)?\]\]"
)
MD_IMG_LINK_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
EMBED_ANY_IMG_RE = re.compile(r"!\[\[([^\]|#]+?)(?:[|#][^\]]+)?\]\]")
TEMP_PATH_LEAK_RE = re.compile(r"(?:\.local/state/)?knowledge-(?:jobs|qa/prereads)/")
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
FOOTNOTE_DEF_RE = re.compile(r"^\[\^([^\]]+)\]:")
FOOTNOTE_REF_RE = re.compile(r"\[\^([^\]]+)\](?!:)")
STUDY_STEM_RE = re.compile(r"^(?:S\d+Q\d+_\d+|S编号)$")
VALID_STATUSES = frozenset({"雏形", "生长中", "常青"})
AVOID_SPLIT_RE = re.compile(r"[、,，;；/]+")
AVOID_PLACEHOLDERS = frozenset({"", "无", "-", "—", "暂无", "none", "n/a"})
ATTACHMENT_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".pdf")
OPEN_Q_BULLET_RE = re.compile(r"^\s*[-*]\s+(.+?)\s*$")
BULLET_OR_NUM_RE = re.compile(r"^\s*(?:[-*+]\s+|\d+\.\s+)")
SENTENCE_SPLIT_RE = re.compile(r"[。！？；]")
WIKILINK_ALIAS_RE = re.compile(r"(?<!!)\[\[[^\]|]+\|([^\]]+)\]\]")
WIKILINK_PLAIN_RE = re.compile(r"(?<!!)\[\[([^\]]+)\]\]")
INLINE_DISPLAY_MATH_RE = re.compile(r"\$\$[^$]+\$\$")
IMAGE_CAPTION_RE = re.compile(r"^\*图[：:]")
NESTED_LIST_SPACE_INDENT_RE = re.compile(r"^( +)(?:[-*+]|\d+\.)\s+")
TOP_LIST_RE = re.compile(r"^(?:[-*+]|\d+\.)\s+")
TAB_LIST_RE = re.compile(r"^\t+(?:[-*+]|\d+\.)\s+")
HR_LINE_RE = re.compile(r"^(?:[-*]\s*){3,}$")
EXCLUDED_CORE_H2_RE = re.compile(
    r"^(?:开放问题|参考资料|相关笔记|延伸阅读|变更记录|版本记录)(?:$|[\s:：,，;；(（\[【\-—–·、])"
)
WAIVER_H2_RE = re.compile(r"\bh2\s*[:=]\s*(\d+)\b", re.IGNORECASE)
WAIVER_CHARS_RE = re.compile(r"\bchars\s*[:=]\s*(\d+)\b", re.IGNORECASE)
WAIVER_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
WAIVER_INLINE_PAIR_RE = re.compile(
    r"""([A-Za-z0-9_\-\u4e00-\u9fff]+)\s*:\s*("[^"]*"|'[^']*'|[^,}]+)"""
)
BLOAT_STATUSES = frozenset({"生长中", "常青"})


def is_excluded_core_h2(heading_text: str) -> bool:
    """Return True if an H2 heading is a non-core boilerplate section excluded from bloat counts."""
    return bool(EXCLUDED_CORE_H2_RE.match((heading_text or "").strip()))


def _normalize_waiver_mapping(raw_map: Dict[str, str]) -> Optional[Dict[str, Any]]:
    if not raw_map:
        return None

    def _to_int(val: str) -> Optional[int]:
        s = strip_quotes(val).strip()
        return int(s) if s.isdigit() else None

    base_h2 = _to_int(raw_map.get("h2") or raw_map.get("base_h2") or "")
    base_chars = _to_int(raw_map.get("chars") or raw_map.get("base_chars") or "")
    reason = strip_quotes(raw_map.get("reason") or "")
    date_str = strip_quotes(raw_map.get("date") or "")
    return {
        "reason": reason,
        "base_h2": base_h2,
        "base_chars": base_chars,
        "date": date_str,
    }


def parse_split_waiver_value(raw_val: str) -> Optional[Dict[str, Any]]:
    """Parse single-line string or inline YAML mapping split_waiver value."""
    cleaned = strip_quotes(raw_val).strip()
    if not cleaned or cleaned.lower() in ("null", "none", "~"):
        return None

    if cleaned.startswith("{") and cleaned.endswith("}"):
        inner = cleaned[1:-1].strip()
        raw_map: Dict[str, str] = {}
        for m in WAIVER_INLINE_PAIR_RE.finditer(inner):
            raw_map[m.group(1).strip().lower()] = strip_quotes(m.group(2).strip())
        return _normalize_waiver_mapping(raw_map)

    hm = WAIVER_H2_RE.search(cleaned)
    cm = WAIVER_CHARS_RE.search(cleaned)
    dm = WAIVER_DATE_RE.search(cleaned)
    base_h2 = int(hm.group(1)) if hm else None
    base_chars = int(cm.group(1)) if cm else None
    date_str = dm.group(1) if dm else ""
    reason = re.sub(
        r"\s*[（(][^()（）]*(?:h2|chars)\s*[:=][^()（）]*[）)]\s*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    if not reason:
        reason = cleaned
    return {
        "reason": reason,
        "base_h2": base_h2,
        "base_chars": base_chars,
        "date": date_str,
    }


def _frontmatter_line_offset(text: str) -> int:
    """Return number of lines occupied by YAML frontmatter (including --- delimiters)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return 0
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            return idx + 1
    return 0


def find_nested_list_indent_issues(
    body: str,
    stem: str,
    rel_path: str,
    line_offset: int = 0,
) -> List[Dict[str, Any]]:
    """Detect body nested list items indented with pure spaces not divisible by 4.

    Skips fenced code blocks, display math blocks ($$), blockquotes (>), tables (|),
    horizontal rules, tab-indented lists, and likely indented code blocks.
    """
    issues: List[Dict[str, Any]] = []
    in_fence = False
    in_display_math = False
    in_list = False
    in_indented_code = False
    prev_blank = True

    for lineno, raw_line in enumerate(body.splitlines(), 1):
        if FENCE_RE.match(raw_line):
            in_fence = not in_fence
            in_indented_code = False
            prev_blank = False
            continue
        if in_fence:
            continue

        stripped = raw_line.strip()
        if not stripped:
            prev_blank = True
            continue

        if stripped == "$$":
            in_display_math = not in_display_math
            in_list = False
            in_indented_code = False
            prev_blank = False
            continue
        if in_display_math:
            continue
        if stripped.startswith("$$") and stripped.endswith("$$") and len(stripped) >= 4:
            in_list = False
            in_indented_code = False
            prev_blank = False
            continue

        if stripped.startswith(">") or stripped.startswith("|"):
            in_list = False
            in_indented_code = False
            prev_blank = False
            continue

        if TOP_LIST_RE.match(raw_line):
            in_list = True
            in_indented_code = False
            prev_blank = False
            continue

        if TAB_LIST_RE.match(raw_line):
            in_list = True
            in_indented_code = False
            prev_blank = False
            continue

        m = NESTED_LIST_SPACE_INDENT_RE.match(raw_line)
        if m:
            indent = len(m.group(1))
            if HR_LINE_RE.match(stripped):
                prev_blank = False
                continue
            if indent >= 4 and not in_list and (prev_blank or in_indented_code):
                in_indented_code = True
                prev_blank = False
                continue
            if indent > 0 and indent % 4 != 0:
                issues.append(
                    {
                        "stem": stem,
                        "rel_path": rel_path,
                        "line": line_offset + lineno,
                        "indent": indent,
                        "sample": stripped[:60],
                        "message": "正文嵌套列表须用 4 空格或 1 Tab",
                    }
                )
            in_list = True
            in_indented_code = False
            prev_blank = False
            continue

        if raw_line.startswith(" ") or raw_line.startswith("\t"):
            leading_spaces = len(raw_line) - len(raw_line.lstrip(" "))
            if leading_spaces >= 4 and not in_list and (prev_blank or in_indented_code):
                in_indented_code = True
            prev_blank = False
            continue

        # Plain non-indented non-list line resets list/code context
        in_list = False
        in_indented_code = False
        prev_blank = False

    return issues


def is_in_parentheses(line: str, start: int, end: int) -> bool:
    """Return True if span [start, end) sits inside Chinese （...） or ASCII (...) on the same line."""
    before = line[:start]
    after = line[end:]
    in_cn = before.rfind("（") > before.rfind("）") and after.find("）") != -1
    in_en = before.rfind("(") > before.rfind(")") and after.find(")") != -1
    return in_cn or in_en


def clean_prose_for_metrics(line: str) -> str:
    """Strip markup (inline code, display math, wikilink targets, footnote refs) for prose metrics."""
    s = INLINE_CODE_RE.sub("", line)
    s = INLINE_DISPLAY_MATH_RE.sub("", s)
    s = WIKILINK_ALIAS_RE.sub(r"\1", s)
    s = WIKILINK_PLAIN_RE.sub(r"\1", s)
    s = FOOTNOTE_REF_RE.sub("", s)
    s = s.replace("**", "")
    return s.strip()


def strip_quotes(val: str) -> str:
    return sync_check.strip_quotes(val)


def parse_bool(val: str) -> Optional[bool]:
    low = strip_quotes(val).lower()
    if low in ("true", "yes", "1"):
        return True
    if low in ("false", "no", "0"):
        return False
    return None


def parse_study_frontmatter(text: str) -> Tuple[Dict[str, Any], str]:
    """Parse 05_Study YAML frontmatter fields using Python stdlib only."""
    lines = text.splitlines()
    empty_meta: Dict[str, Any] = {
        "tags": [],
        "aliases": [],
        "mn_roots": [],
        "status": "",
        "created": "",
        "updated": "",
        "has_legacy_dates": False,
        "publish": None,
        "weave_reading_id": "",
        "split_waiver": None,
    }
    if not lines or lines[0].strip() != "---":
        return empty_meta, text

    end_idx: Optional[int] = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return empty_meta, text

    fm_lines = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1 :])
    meta = dict(empty_meta)
    meta["tags"] = []
    meta["aliases"] = []
    meta["mn_roots"] = []

    list_keys = {"tags", "aliases", "mn_roots"}
    current_key: Optional[str] = None
    raw_waiver_map: Optional[Dict[str, str]] = None
    has_cn_status = False

    for raw in fm_lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if current_key == "split_waiver" and raw[:1] in (" ", "\t"):
            nm = re.match(r"^\s+([A-Za-z0-9_\-\u4e00-\u9fff]+)\s*:\s*(.*)$", raw)
            if nm and raw_waiver_map is not None:
                raw_waiver_map[nm.group(1).strip().lower()] = strip_quotes(nm.group(2).strip())
            continue

        if re.match(r"^-\s*", raw.lstrip()) and current_key in list_keys:
            item = raw.lstrip()[1:].strip()
            cleaned = (
                sync_check.normalize_mn_root_value(item)
                if current_key == "mn_roots"
                else strip_quotes(item)
            )
            if cleaned and cleaned not in meta[current_key]:
                meta[current_key].append(cleaned)
            continue

        m = re.match(r"^([A-Za-z0-9_\-\u4e00-\u9fff]+)\s*:\s*(.*)$", raw)
        if not m:
            current_key = None
            continue

        key_raw = m.group(1).strip()
        key = key_raw.lower()
        val = m.group(2).strip()
        current_key = None

        if key in ("状态", "status"):
            cleaned = strip_quotes(val)
            if key == "状态":
                meta["status"] = cleaned
                has_cn_status = True
            elif not has_cn_status and not meta["status"]:
                meta["status"] = cleaned
        elif key == "创建":
            meta["created"] = strip_quotes(val)
        elif key == "更新":
            meta["updated"] = strip_quotes(val)
        elif key in ("开始时间", "结束时间"):
            meta["has_legacy_dates"] = True
        elif key == "publish":
            meta["publish"] = parse_bool(val)
        elif key == "weave-reading-id":
            meta["weave_reading_id"] = strip_quotes(val)
        elif key == "split_waiver":
            if not val:
                current_key = "split_waiver"
                raw_waiver_map = {}
            else:
                meta["split_waiver"] = parse_split_waiver_value(val)
                raw_waiver_map = None
        elif key in list_keys:
            current_key = key
            if not val:
                continue
            if val.startswith("[") and val.endswith("]"):
                inner = val[1:-1].strip()
                if inner:
                    for piece in inner.split(","):
                        cleaned = (
                            sync_check.normalize_mn_root_value(piece)
                            if key == "mn_roots"
                            else strip_quotes(piece)
                        )
                        if cleaned and cleaned not in meta[key]:
                            meta[key].append(cleaned)
                current_key = None
            else:
                cleaned = (
                    sync_check.normalize_mn_root_value(val)
                    if key == "mn_roots"
                    else strip_quotes(val)
                )
                if cleaned and cleaned not in meta[key]:
                    meta[key].append(cleaned)
                current_key = None

    if raw_waiver_map is not None:
        meta["split_waiver"] = _normalize_waiver_mapping(raw_waiver_map)

    return meta, body


def parse_date(date_str: str) -> Optional[dt.date]:
    m = DATE_RE.match((date_str or "").strip())
    if not m:
        return None
    try:
        return dt.date.fromisoformat(m.group(1))
    except ValueError:
        return None


def extract_body_details(body: str) -> Dict[str, Any]:
    """Extract headings, non-embed wikilinks, mn_ image embeds, footnotes, ## 开放问题, and prose/link signals."""
    headings: List[Dict[str, Any]] = []
    wikilinks: List[str] = []
    parenthetical_wikilinks: List[str] = []
    mn_embeds: List[str] = []
    preread_embeds: List[str] = []
    temp_path_leaks: List[Dict[str, Any]] = []
    fn_refs: List[str] = []
    fn_defs: List[str] = []
    open_questions: List[str] = []
    prose_sentences: List[Tuple[int, str]] = []
    prose_char_count = 0

    in_fence = False
    in_display_math = False
    in_open_q = False
    in_footnotes = False

    for lineno, raw_line in enumerate(body.splitlines(), 1):
        if FENCE_RE.match(raw_line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        stripped = raw_line.strip()
        if stripped == "$$":
            in_display_math = not in_display_math
            continue
        if in_display_math:
            continue

        hm = HEADING_RE.match(raw_line)
        if hm:
            lvl = len(hm.group(1))
            htext = hm.group(2).strip()
            headings.append({"level": lvl, "text": htext})
            if lvl == 2:
                in_open_q = htext == "开放问题"
            elif lvl == 1:
                in_open_q = False
            continue

        if FOOTNOTE_DEF_RE.match(raw_line):
            in_open_q = False
            in_footnotes = True

        if in_open_q:
            bm = OPEN_Q_BULLET_RE.match(raw_line)
            if bm:
                open_questions.append(bm.group(1).strip())

        # Strip inline code spans before scanning wikilinks & footnotes
        line_no_code = INLINE_CODE_RE.sub("", raw_line)

        for wm_match in WIKILINK_NON_EMBED_RE.finditer(line_no_code):
            w_raw = wm_match.group(1).strip()
            wikilinks.append(w_raw)
            if not in_open_q and not in_footnotes:
                if is_in_parentheses(line_no_code, wm_match.start(), wm_match.end()):
                    parenthetical_wikilinks.append(w_raw)

        for im in EMBED_MN_IMG_RE.findall(line_no_code):
            mn_embeds.append(Path(im.strip()).name)

        for pm in EMBED_PREREAD_SVG_RE.findall(line_no_code):
            preread_embeds.append(Path(pm.strip()).name)

        for raw_emb in EMBED_ANY_IMG_RE.findall(line_no_code):
            emb_target = raw_emb.strip()
            if TEMP_PATH_LEAK_RE.search(emb_target):
                temp_path_leaks.append({"line": lineno, "target": emb_target})

        for raw_md_img in MD_IMG_LINK_RE.findall(line_no_code):
            md_target = raw_md_img.strip().split()[0].strip("<>") if raw_md_img.strip() else ""
            if not md_target:
                continue
            if TEMP_PATH_LEAK_RE.search(md_target):
                temp_path_leaks.append({"line": lineno, "target": md_target})
            base_name = Path(md_target).name
            if PREREAD_SVG_NAME_RE.match(base_name):
                preread_embeds.append(base_name)

        dm = FOOTNOTE_DEF_RE.match(raw_line)
        if dm:
            fn_defs.append(dm.group(1).strip())
            # Also scan the rest of the footnote definition line for nested refs? Usually none, skip self.
            rest = raw_line[dm.end() :]
            rest_no_code = INLINE_CODE_RE.sub("", rest)
            for rm in FOOTNOTE_REF_RE.findall(rest_no_code):
                fn_refs.append(rm.strip())
        else:
            for rm in FOOTNOTE_REF_RE.findall(line_no_code):
                fn_refs.append(rm.strip())

        # Prose metrics (main prose outside open questions, footnotes, embeds, captions, tables, quotes)
        if (
            not in_open_q
            and not in_footnotes
            and stripped
            and not stripped.startswith("![[")
            and not IMAGE_CAPTION_RE.match(stripped)
            and not stripped.startswith("|")
            and not stripped.startswith(">")
            and not (stripped.startswith("$$") and stripped.endswith("$$"))
        ):
            cleaned = clean_prose_for_metrics(raw_line)
            if cleaned:
                prose_char_count += len(re.sub(r"\s+", "", cleaned))
                if not BULLET_OR_NUM_RE.match(raw_line):
                    for part in SENTENCE_SPLIT_RE.split(cleaned):
                        sent = part.strip()
                        if len(sent) >= 5:
                            prose_sentences.append((len(sent), sent[:40]))

    return {
        "headings": headings,
        "wikilinks": wikilinks,
        "parenthetical_wikilinks": parenthetical_wikilinks,
        "mn_embeds": mn_embeds,
        "preread_embeds": preread_embeds,
        "temp_path_leaks": temp_path_leaks,
        "fn_refs": fn_refs,
        "fn_defs": fn_defs,
        "open_questions": open_questions,
        "prose_sentences": prose_sentences,
        "prose_char_count": prose_char_count,
    }


def classify_open_question(text: str) -> str:
    if "[MN待办]" in text or "MN待办" in text:
        return "mn_todo"
    if "待证假设" in text:
        return "hypothesis"
    if "材料缺口" in text:
        return "material_gap"
    return "other"


def collect_preread_attachment_usage(vault: Path, preread_filenames: Set[str]) -> Set[str]:
    """Return subset of preread_*.svg filenames referenced in 05_Study/*.md."""
    if not preread_filenames:
        return set()
    used: Set[str] = set()
    study_dir = vault / "05_Study"
    if not study_dir.is_dir():
        return used
    for md_path in study_dir.glob("*.md"):
        try:
            content = md_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for fname in preread_filenames:
            if fname not in used and fname in content:
                used.add(fname)
        if len(used) == len(preread_filenames):
            return used
    return used


def collect_mn_attachment_usage(vault: Path, mn_filenames: Set[str]) -> Set[str]:
    """Return subset of mn_filenames referenced across key vault folders."""
    if not mn_filenames:
        return set()
    used: Set[str] = set()
    search_dirs = ("05_Study", "03_Area", "04_Project", "06_日志", "08_假设")
    for folder in search_dirs:
        dir_path = vault / folder
        if not dir_path.is_dir():
            continue
        for md_path in dir_path.rglob("*.md"):
            try:
                content = md_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for fname in mn_filenames:
                if fname not in used and fname in content:
                    used.add(fname)
            if len(used) == len(mn_filenames):
                return used
    return used


def parse_glossary_avoid_entries(vault: Path) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """Read-only scan of 07_Resource/术语/**/GLOSSARY.md for _Avoid_ terms.

    Returns (display_summary_list, flat_avoid_rules_list).
    Silently returns ([], []) when glossary directory is absent.
    """
    glossary_avoid: List[Dict[str, Any]] = []
    avoid_rules: List[Dict[str, str]] = []
    glossary_root = vault / "07_Resource" / "术语"
    if not glossary_root.is_dir():
        return glossary_avoid, avoid_rules

    for gpath in sorted(glossary_root.rglob("GLOSSARY.md")):
        try:
            gtext = gpath.read_text(encoding="utf-8")
        except OSError:
            continue
        rel_path = gpath.relative_to(vault).as_posix()
        avoid_pairs = []
        cur_term = ""
        for gline in gtext.splitlines():
            tm = re.match(r"^\*\*([^*]+)\*\*", gline.strip())
            if tm:
                cur_term = tm.group(1).strip()
                continue
            am = re.match(r"^_Avoid_\s*[:：]\s*(.+)$", gline.strip())
            if am and cur_term:
                raw_avoid = am.group(1).strip()
                avoid_pairs.append(f"{cur_term} (避: {raw_avoid})")
                for part in AVOID_SPLIT_RE.split(raw_avoid):
                    word = strip_quotes(part.strip()).strip("`")
                    if word and word.lower() not in AVOID_PLACEHOLDERS:
                        avoid_rules.append(
                            {
                                "term": cur_term,
                                "avoid_word": word,
                                "source": rel_path,
                            }
                        )
        if avoid_pairs:
            glossary_avoid.append(
                {
                    "rel_path": rel_path,
                    "entries": avoid_pairs,
                }
            )
    return glossary_avoid, avoid_rules


def _strip_fenced_and_inline_code(text: str) -> str:
    """Return text with fenced code blocks and inline code spans removed."""
    out_lines: List[str] = []
    in_fence = False
    for raw_line in text.splitlines():
        if FENCE_RE.match(raw_line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        out_lines.append(INLINE_CODE_RE.sub("", raw_line))
    return "\n".join(out_lines)


def find_glossary_avoid_hits(body: str, avoid_rules: Sequence[Dict[str, str]]) -> List[Dict[str, str]]:
    """Find _Avoid_ forbidden words present in note body (outside code blocks/spans)."""
    if not avoid_rules:
        return []
    cleaned = _strip_fenced_and_inline_code(body)
    if not cleaned:
        return []
    hits: List[Dict[str, str]] = []
    seen: Set[Tuple[str, str]] = set()
    for rule in avoid_rules:
        word = rule["avoid_word"]
        pat = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])", re.IGNORECASE)
        if pat.search(cleaned):
            key = (rule["term"], word)
            if key not in seen:
                seen.add(key)
                hits.append(dict(rule))
    return hits


def lint_vault(
    vault: Path,
    max_roots: int = 5,
    max_doing: int = 7,
    stale_doing_days: int = 14,
    max_h2_len: int = 28,
    max_sentence_len: int = 120,
    max_fn_density: float = 10.0,
    min_dense_footnotes: int = 10,
    warn_h2: int = 5,
    red_h2: int = 7,
    warn_chars: int = 7000,
    red_chars: int = 10000,
    today: Optional[dt.date] = None,
) -> Dict[str, Any]:
    ref_today = today or dt.date.today()
    study_dir = vault / "05_Study"
    study_files = sorted(study_dir.glob("*.md")) if study_dir.is_dir() else []

    notes: List[Dict[str, Any]] = []
    headings_by_stem: Dict[str, Set[str]] = {}
    title_by_stem: Dict[str, str] = {}
    root_to_stems: Dict[str, List[str]] = collections.defaultdict(list)

    for md_path in study_files:
        stem = md_path.stem
        text = md_path.read_text(encoding="utf-8", errors="replace")
        meta, body = parse_study_frontmatter(text)
        details = extract_body_details(body)
        h1_title = next((h["text"] for h in details["headings"] if h["level"] == 1), "")
        display_title = h1_title or (meta["aliases"][0] if meta["aliases"] else "") or stem
        headings_by_stem[stem] = {h["text"] for h in details["headings"]}
        title_by_stem[stem] = display_title
        for r in meta["mn_roots"]:
            root_to_stems[r].append(stem)
        notes.append(
            {
                "stem": stem,
                "rel_path": str(md_path.relative_to(vault)),
                "title": display_title,
                "meta": meta,
                "details": details,
                "body": body,
                "fm_line_offset": _frontmatter_line_offset(text),
            }
        )

    glossary_avoid, avoid_rules = parse_glossary_avoid_entries(vault)

    study_stems = set(headings_by_stem.keys())
    status_counts: Dict[str, int] = collections.Counter()
    publish_count = 0
    weave_count = 0
    doing_queue: List[Dict[str, Any]] = []

    missing_area_tag: List[Dict[str, str]] = []
    legacy_or_missing_status: List[Dict[str, Any]] = []
    invalid_status: List[Dict[str, str]] = []
    missing_mn_footnotes: List[Dict[str, str]] = []
    missing_open_questions: List[Dict[str, str]] = []
    glossary_avoid_hits: List[Dict[str, str]] = []
    nested_list_indent_issues: List[Dict[str, Any]] = []
    stub_in_weave: List[Dict[str, str]] = []
    overwide_mn_roots: List[Dict[str, Any]] = []

    broken_study_links: List[Dict[str, str]] = []
    broken_h2_links: List[Dict[str, str]] = []
    disallowed_non_study_links: List[Dict[str, str]] = []
    undefined_footnote_refs: List[Dict[str, Any]] = []
    orphan_footnote_defs: List[Dict[str, Any]] = []
    long_h2_headings: List[Dict[str, Any]] = []
    missing_mn_images: List[Dict[str, str]] = []
    missing_preread_images: List[Dict[str, str]] = []
    temp_path_leaks: List[Dict[str, Any]] = []

    out_edges: Dict[str, Set[str]] = {s: set() for s in study_stems}
    in_edges: Dict[str, Set[str]] = {s: set() for s in study_stems}
    total_study_links = 0
    h2_study_links = 0
    total_parenthetical_links = 0
    parenthetical_link_notes: List[Dict[str, Any]] = []
    long_sentence_notes: List[Dict[str, Any]] = []
    dense_footnote_notes: List[Dict[str, Any]] = []
    bloat_red: List[Dict[str, Any]] = []
    bloat_yellow: List[Dict[str, Any]] = []
    bloat_waived: List[Dict[str, Any]] = []

    open_questions: Dict[str, List[Dict[str, str]]] = {
        "mn_todo": [],
        "hypothesis": [],
        "material_gap": [],
        "other": [],
    }

    img_dir = vault / "01_附件" / "image"
    mn_files_on_disk: Set[str] = set()
    preread_files_on_disk: Set[str] = set()
    if img_dir.is_dir():
        for p in img_dir.iterdir():
            if not p.is_file():
                continue
            if p.name.startswith("mn_"):
                mn_files_on_disk.add(p.name)
            elif PREREAD_SVG_NAME_RE.match(p.name):
                preread_files_on_disk.add(p.name)

    for note in notes:
        stem = note["stem"]
        rel_path = note["rel_path"]
        title = note["title"]
        meta = note["meta"]
        details = note["details"]

        status = meta["status"] or "(缺失)"
        status_counts[status] += 1
        if meta["publish"] is True:
            publish_count += 1
        if meta["weave_reading_id"]:
            weave_count += 1

        tags_norm = [sync_check.normalize_tag(t) for t in meta["tags"] if sync_check.normalize_tag(t)]
        tags_lower = [t.lower() for t in tags_norm]

        if not any(t.startswith("area/") for t in tags_lower):
            missing_area_tag.append({"stem": stem, "title": title, "rel_path": rel_path})

        if not meta["status"] or meta["has_legacy_dates"]:
            legacy_or_missing_status.append(
                {
                    "stem": stem,
                    "title": title,
                    "rel_path": rel_path,
                    "missing_status": not meta["status"],
                    "has_legacy_dates": meta["has_legacy_dates"],
                }
            )

        if meta["status"] and meta["status"] not in VALID_STATUSES:
            invalid_status.append(
                {
                    "stem": stem,
                    "title": title,
                    "rel_path": rel_path,
                    "status": meta["status"],
                }
            )

        if meta["status"] in ("生长中", "常青"):
            body_no_code = _strip_fenced_and_inline_code(note["body"])
            if not sync_check.MN_LINK_RE.search(body_no_code):
                missing_mn_footnotes.append(
                    {"stem": stem, "title": title, "rel_path": rel_path, "status": meta["status"]}
                )
            if not any(h["level"] == 2 and h["text"] == "开放问题" for h in details["headings"]):
                missing_open_questions.append(
                    {"stem": stem, "title": title, "rel_path": rel_path, "status": meta["status"]}
                )

        for hit in find_glossary_avoid_hits(note["body"], avoid_rules):
            glossary_avoid_hits.append(
                {
                    "stem": stem,
                    "title": title,
                    "rel_path": rel_path,
                    "term": hit["term"],
                    "avoid_word": hit["avoid_word"],
                    "source": hit["source"],
                }
            )

        nested_list_indent_issues.extend(
            find_nested_list_indent_issues(
                note["body"],
                stem=stem,
                rel_path=rel_path,
                line_offset=note.get("fm_line_offset", 0),
            )
        )

        if meta["status"] == "雏形":
            if meta["weave_reading_id"]:
                stub_in_weave.append({"stem": stem, "title": title, "rel_path": rel_path})

        if len(meta["mn_roots"]) > max_roots:
            overwide_mn_roots.append(
                {
                    "stem": stem,
                    "title": title,
                    "rel_path": rel_path,
                    "count": len(meta["mn_roots"]),
                }
            )

        if "doing" in tags_lower:
            upd_date = parse_date(meta["updated"]) or parse_date(meta["created"])
            days = (ref_today - upd_date).days if upd_date else None
            doing_queue.append(
                {
                    "stem": stem,
                    "title": title,
                    "rel_path": rel_path,
                    "status": meta["status"] or "(缺失)",
                    "updated": meta["updated"] or meta["created"] or "(缺失)",
                    "days_since_update": days,
                    "is_stale": bool(days is not None and days >= stale_doing_days),
                }
            )

        # Wikilinks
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
            if target_stem.lower().endswith(ATTACHMENT_EXTS):
                continue

            if target_stem in study_stems:
                if target_stem != stem:
                    out_edges[stem].add(target_stem)
                    in_edges[target_stem].add(stem)
                    total_study_links += 1
                    if target_heading and not target_heading.startswith("^"):
                        h2_study_links += 1
                if (
                    target_heading
                    and not target_heading.startswith("^")
                    and target_heading not in headings_by_stem[target_stem]
                ):
                    broken_h2_links.append(
                        {
                            "source": stem,
                            "target": target_stem,
                            "heading": target_heading,
                        }
                    )
            elif STUDY_STEM_RE.match(target_stem):
                broken_study_links.append(
                    {"source": stem, "target": target_stem, "raw": raw_link}
                )
            else:
                disallowed_non_study_links.append(
                    {"source": stem, "target": target_stem, "raw": raw_link}
                )

        # Footnotes
        ref_set = set(details["fn_refs"])
        def_set = set(details["fn_defs"])
        undef = sorted(ref_set - def_set)
        orphan = sorted(def_set - ref_set)
        if undef:
            undefined_footnote_refs.append({"stem": stem, "title": title, "ids": undef})
        if orphan:
            orphan_footnote_defs.append({"stem": stem, "title": title, "ids": orphan})

        # Long H2 headings
        for h in details["headings"]:
            if h["level"] == 2 and h["text"] != "开放问题" and len(h["text"]) > max_h2_len:
                long_h2_headings.append(
                    {
                        "stem": stem,
                        "title": title,
                        "length": len(h["text"]),
                        "heading": h["text"],
                    }
                )

        # Embedded mn_ images existence check
        for fname in sorted(set(details["mn_embeds"])):
            if fname not in mn_files_on_disk:
                missing_mn_images.append({"stem": stem, "filename": fname})

        # Embedded preread_<slug>_<vid>.svg existence check
        for fname in sorted(set(details["preread_embeds"])):
            if fname not in preread_files_on_disk:
                missing_preread_images.append({"stem": stem, "filename": fname})

        # Temp/external path leak check in image embeds/links
        fm_off = note.get("fm_line_offset", 0)
        for leak in details["temp_path_leaks"]:
            temp_path_leaks.append(
                {
                    "stem": stem,
                    "rel_path": rel_path,
                    "line": fm_off + leak["line"],
                    "target": leak["target"],
                }
            )

        # Open questions
        for item_text in details["open_questions"]:
            cat = classify_open_question(item_text)
            open_questions[cat].append(
                {
                    "stem": stem,
                    "title": title,
                    "rel_path": rel_path,
                    "text": item_text,
                }
            )

        # Bloat detection (only 生长中 / 常青)
        if meta["status"] in BLOAT_STATUSES:
            h2_list = [
                h["text"]
                for h in details["headings"]
                if h["level"] == 2 and not is_excluded_core_h2(h["text"])
            ]
            h2_core = len(h2_list)
            body_chars = len(note["body"].strip())
            mn_roots_count = len(meta["mn_roots"])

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

            if h2_core >= red_h2 or body_chars >= red_chars:
                raw_level = "red"
            elif h2_core >= warn_h2 or body_chars >= warn_chars or mn_roots_count > max_roots:
                raw_level = "yellow"
            else:
                raw_level = "ok"

            if raw_level in ("red", "yellow"):
                waiver = meta.get("split_waiver")
                waiver_expired = False
                is_waived = False
                if isinstance(waiver, dict):
                    base_h2 = waiver.get("base_h2")
                    base_chars = waiver.get("base_chars")
                    if base_h2 is not None and base_chars is not None:
                        chars_limit = int(base_chars * 1.3)
                        if h2_core < base_h2 + 2 and body_chars < chars_limit:
                            is_waived = True
                        else:
                            waiver_expired = True
                            exp_parts: List[str] = []
                            if h2_core >= base_h2 + 2:
                                exp_parts.append(f"核心 H2 {h2_core} ≥ 基线 {base_h2}+2")
                            if body_chars >= chars_limit:
                                exp_parts.append(f"正文 {body_chars} ≥ 基线 {base_chars}×1.3={chars_limit}")
                            reasons.append("split_waiver 已失效（" + "；".join(exp_parts) + "）")

                bloat_entry: Dict[str, Any] = {
                    "stem": stem,
                    "title": title,
                    "rel_path": rel_path,
                    "status": meta["status"],
                    "level": raw_level,
                    "h2_core": h2_core,
                    "body_chars": body_chars,
                    "mn_roots_count": mn_roots_count,
                    "h2_list": h2_list,
                    "reasons": reasons,
                    "waiver_expired": waiver_expired,
                }
                if isinstance(waiver, dict):
                    bloat_entry["waiver"] = dict(waiver)

                if is_waived:
                    bloat_waived.append(bloat_entry)
                elif raw_level == "red":
                    bloat_red.append(bloat_entry)
                else:
                    bloat_yellow.append(bloat_entry)

        # Prose & link quality signals (advisory)
        note_paren_count = 0
        for raw_plink in details["parenthetical_wikilinks"]:
            ptarget_full = raw_plink.split("|", 1)[0].strip()
            pstem_raw = ptarget_full.split("#", 1)[0].strip()
            pstem = Path(pstem_raw).name if pstem_raw else ""
            if pstem in study_stems and pstem != stem:
                note_paren_count += 1
        total_parenthetical_links += note_paren_count
        if note_paren_count >= 2:
            parenthetical_link_notes.append(
                {
                    "stem": stem,
                    "title": title,
                    "count": note_paren_count,
                }
            )

        long_sents = [s for s in details["prose_sentences"] if s[0] > max_sentence_len]
        if long_sents:
            max_len, sample = max(long_sents, key=lambda x: x[0])
            long_sentence_notes.append(
                {
                    "stem": stem,
                    "title": title,
                    "count": len(long_sents),
                    "max_len": max_len,
                    "sample": sample,
                }
            )

        fn_def_count = len(details["fn_defs"])
        prose_chars = details["prose_char_count"]
        if meta["status"] != "雏形" and fn_def_count >= min_dense_footnotes and prose_chars > 0:
            density = round(fn_def_count / prose_chars * 1000.0, 1)
            if density > max_fn_density:
                dense_footnote_notes.append(
                    {
                        "stem": stem,
                        "title": title,
                        "fn_count": fn_def_count,
                        "prose_chars": prose_chars,
                        "density_per_1k": density,
                    }
                )

    # Graph-level quality signals
    directed_edges = sum(len(vs) for vs in out_edges.values())
    undirected_pairs: Set[Tuple[str, str]] = set()
    mutual_count_double = 0
    for u, vs in out_edges.items():
        for v in vs:
            pair = (u, v) if u < v else (v, u)
            undirected_pairs.add(pair)
            if u in out_edges[v]:
                mutual_count_double += 1
    mutual_pairs = mutual_count_double // 2
    reciprocity_pct = (
        round(mutual_pairs / len(undirected_pairs) * 100.0, 1) if undirected_pairs else 0.0
    )
    h2_link_ratio_pct = (
        round(h2_study_links / total_study_links * 100.0, 1) if total_study_links else 0.0
    )

    orphan_notes: List[Dict[str, str]] = []
    asymmetric_hubs: List[Dict[str, Any]] = []
    if len(notes) >= 2:
        for note in notes:
            s = note["stem"]
            in_deg = len(in_edges[s])
            out_deg = len(out_edges[s])
            if in_deg == 0 and out_deg == 0:
                orphan_notes.append(
                    {"stem": s, "title": note["title"], "status": note["meta"]["status"] or "(缺失)"}
                )
            unreciprocated_in = len(in_edges[s] - out_edges[s])
            if in_deg >= 6 and unreciprocated_in >= 4 and (in_deg - out_deg) >= 4:
                asymmetric_hubs.append(
                    {
                        "stem": s,
                        "title": note["title"],
                        "in_degree": in_deg,
                        "out_degree": out_deg,
                        "unreciprocated_in": unreciprocated_in,
                    }
                )

    parenthetical_link_notes.sort(key=lambda x: (-x["count"], x["stem"]))
    long_sentence_notes.sort(key=lambda x: (-x["max_len"], x["stem"]))
    dense_footnote_notes.sort(key=lambda x: (-x["density_per_1k"], x["stem"]))
    asymmetric_hubs.sort(key=lambda x: (-x["unreciprocated_in"], -x["in_degree"], x["stem"]))
    bloat_red.sort(key=lambda x: (-x["h2_core"], -x["body_chars"], x["stem"]))
    bloat_yellow.sort(key=lambda x: (-x["h2_core"], -x["body_chars"], x["stem"]))
    bloat_waived.sort(key=lambda x: (-x["h2_core"], -x["body_chars"], x["stem"]))

    shared_mn_roots = [
        {"root_id": rid, "studies": stems}
        for rid, stems in sorted(root_to_stems.items())
        if len(stems) >= 2
    ]

    used_mn_files = collect_mn_attachment_usage(vault, mn_files_on_disk)
    orphan_mn_images = sorted(mn_files_on_disk - used_mn_files)

    used_preread_files = collect_preread_attachment_usage(vault, preread_files_on_disk)
    orphan_preread_images = sorted(preread_files_on_disk - used_preread_files)

    doing_queue.sort(
        key=lambda x: (
            0 if x["is_stale"] else 1,
            -(x["days_since_update"] if x["days_since_update"] is not None else -1),
            x["stem"],
        )
    )

    study_index: List[Dict[str, Any]] = []
    for note in notes:
        h2s = [
            h["text"]
            for h in note["details"]["headings"]
            if h["level"] == 2 and h["text"] != "开放问题"
        ]
        study_index.append(
            {
                "stem": note["stem"],
                "title": note["title"],
                "status": note["meta"]["status"] or "(缺失)",
                "tags": note["meta"]["tags"],
                "aliases": note["meta"]["aliases"],
                "h2s": h2s,
            }
        )

    # Next quarterly study ID
    q_num = (ref_today.month - 1) // 3 + 1
    q_prefix = f"S{ref_today.year % 100:02d}Q{q_num}_"
    max_seq = 0
    for note in notes:
        if note["stem"].startswith(q_prefix):
            tail = note["stem"][len(q_prefix) :]
            if tail.isdigit():
                max_seq = max(max_seq, int(tail))
    next_study_id = f"{q_prefix}{max_seq + 1:03d}"

    return {
        "vault": str(vault),
        "today": ref_today.isoformat(),
        "next_study_id": next_study_id,
        "thresholds": {
            "max_roots": max_roots,
            "max_doing": max_doing,
            "stale_doing_days": stale_doing_days,
            "max_h2_len": max_h2_len,
            "max_sentence_len": max_sentence_len,
            "max_fn_density": max_fn_density,
            "min_dense_footnotes": min_dense_footnotes,
            "warn_h2": warn_h2,
            "red_h2": red_h2,
            "warn_chars": warn_chars,
            "red_chars": red_chars,
        },
        "summary": {
            "total_notes": len(notes),
            "status_counts": dict(status_counts),
            "doing_count": len(doing_queue),
            "doing_overloaded": len(doing_queue) > max_doing,
            "publish_count": publish_count,
            "weave_count": weave_count,
            "mn_image_count": len(mn_files_on_disk),
            "open_question_counts": {k: len(v) for k, v in open_questions.items()},
        },
        "study_index": study_index,
        "glossary_avoid": glossary_avoid,
        "doing_queue": doing_queue,
        "issues": {
            "missing_area_tag": missing_area_tag,
            "legacy_or_missing_status": legacy_or_missing_status,
            "invalid_status": invalid_status,
            "missing_mn_footnotes": missing_mn_footnotes,
            "missing_open_questions": missing_open_questions,
            "glossary_avoid_hits": glossary_avoid_hits,
            "nested_list_indent_issues": nested_list_indent_issues,
            "stub_in_weave": stub_in_weave,
            "overwide_mn_roots": overwide_mn_roots,
            "shared_mn_roots": shared_mn_roots,
            "broken_study_links": broken_study_links,
            "broken_h2_links": broken_h2_links,
            "disallowed_non_study_links": disallowed_non_study_links,
            "undefined_footnote_refs": undefined_footnote_refs,
            "orphan_footnote_defs": orphan_footnote_defs,
            "missing_mn_images": missing_mn_images,
            "orphan_mn_images": orphan_mn_images,
            "missing_preread_images": missing_preread_images,
            "orphan_preread_images": orphan_preread_images,
            "temp_path_leaks": temp_path_leaks,
            "long_h2_headings": long_h2_headings,
        },
        "quality": {
            "graph": {
                "directed_edges": directed_edges,
                "undirected_edges": len(undirected_pairs),
                "mutual_pairs": mutual_pairs,
                "reciprocity_pct": reciprocity_pct,
                "total_study_links": total_study_links,
                "h2_study_links": h2_study_links,
                "h2_link_ratio_pct": h2_link_ratio_pct,
                "total_parenthetical_links": total_parenthetical_links,
            },
            "orphan_notes": orphan_notes,
            "asymmetric_hubs": asymmetric_hubs,
            "parenthetical_link_notes": parenthetical_link_notes,
            "long_sentence_notes": long_sentence_notes,
            "dense_footnote_notes": dense_footnote_notes,
        },
        "bloat": {
            "red": bloat_red,
            "yellow": bloat_yellow,
            "waived": bloat_waived,
        },
        "open_questions": open_questions,
    }


def _render_bloat_section(report: Dict[str, Any], *, show_when_clean: bool) -> List[str]:
    bloat = report.get("bloat") or {"red": [], "yellow": [], "waived": []}
    red = bloat.get("red") or []
    yellow = bloat.get("yellow") or []
    waived = bloat.get("waived") or []
    if not red and not yellow and not show_when_clean:
        return []

    th = report.get("thresholds") or {}
    lines: List[str] = ["### 课题膨胀诊断"]
    if not red and not yellow:
        waived_note = f"（免打扰豁免 {len(waived)} 篇）" if waived else ""
        lines.append(f"- 全部在阈值内（绿灯{waived_note}）。")
        lines.append("")
        return lines

    lines.append(
        f"- 阈值：黄灯 H2≥{th.get('warn_h2', 5)} / 正文≥{th.get('warn_chars', 7000)}字 / mn_roots>{th.get('max_roots', 5)}"
        f"｜红灯 H2≥{th.get('red_h2', 7)} / 正文≥{th.get('red_chars', 10000)}字"
        f"｜结果：红灯 {len(red)}、黄灯 {len(yellow)}"
        + (f"、豁免 {len(waived)}" if waived else "")
    )
    for item in red:
        exp = " **[豁免已失效]**" if item.get("waiver_expired") else ""
        reasons_txt = "；".join(item.get("reasons") or [])
        lines.append(
            f"- [红灯] `{item['stem']}` {item['title']}（`{item['status']}`｜H2:{item['h2_core']}｜{item['body_chars']}字｜roots:{item['mn_roots_count']}）{exp}：{reasons_txt}"
        )
    for item in yellow:
        exp = " **[豁免已失效]**" if item.get("waiver_expired") else ""
        reasons_txt = "；".join(item.get("reasons") or [])
        lines.append(
            f"- [黄灯] `{item['stem']}` {item['title']}（`{item['status']}`｜H2:{item['h2_core']}｜{item['body_chars']}字｜roots:{item['mn_roots_count']}）{exp}：{reasons_txt}"
        )
    if waived and show_when_clean:
        lines.append(
            "- 免打扰豁免："
            + "、".join(f"`{x['stem']}`(H2:{x['h2_core']}/{x['body_chars']}字)" for x in waived)
        )
    lines.append("")
    return lines


def render_markdown(report: Dict[str, Any], only: str = "all") -> str:
    if only == "bloat":
        bloat_lines = _render_bloat_section(report, show_when_clean=True)
        return "\n".join(bloat_lines)

    if only == "index":
        lines: List[str] = [
            f"## 05_Study 紧凑索引（共 {report['summary']['total_notes']} 篇｜下一可用编号：`{report.get('next_study_id', '')}`）",
            "",
        ]
        for row in report.get("study_index") or []:
            h2_txt = " ; ".join(row["h2s"]) if row["h2s"] else "—"
            tags_txt = ",".join(t for t in row["tags"] if t.lower() != "doing")
            tag_part = f" [{tags_txt}]" if tags_txt else ""
            lines.append(f"- `{row['stem']}`({row['status']}) **{row['title']}**{tag_part} :: {h2_txt}")
        if report.get("glossary_avoid"):
            lines += ["", "### 术语禁用词速查（`_Avoid_`）"]
            for g in report["glossary_avoid"]:
                lines.append(f"- `{g['rel_path']}`：" + "；".join(g["entries"]))
        lines.append("")
        return "\n".join(lines)

    s = report["summary"]
    th = report["thresholds"]
    iss = report["issues"]
    oq = report["open_questions"]

    lines: List[str] = [
        "## Obsidian 05_Study 只读体检报告",
        "",
        f"- Vault：`{report['vault']}`",
        f"- 基准日期：`{report['today']}`",
        f"- 总数：{s['total_notes']} 篇（状态：{', '.join(f'{k} {v}' for k, v in sorted(s['status_counts'].items()))}）",
        f"- `doing`：{s['doing_count']} 篇（建议上限 ≤{th['max_doing']}"
        + ("，**超载**" if s["doing_overloaded"] else "")
        + f"）｜`publish: true`：{s['publish_count']} 篇｜Weave：{s['weave_count']} 篇",
        f"- 开放问题：{s['open_question_counts']['mn_todo']} 条 `[MN待办]`、"
        f"{s['open_question_counts']['hypothesis']} 条 `待证假设`、"
        f"{s['open_question_counts']['material_gap']} 条 `材料缺口`"
        + (
            f"、{s['open_question_counts']['other']} 条未分类"
            if s["open_question_counts"]["other"]
            else ""
        ),
        "",
    ]

    def show_section(name: str) -> bool:
        return only == "all" or only == name

    if show_section("doing"):
        lines.append(f"### `doing` 队列复盘（{len(report['doing_queue'])} 篇，阈值 ≥{th['stale_doing_days']} 天超期）")
        if not report["doing_queue"]:
            lines.append("- 无 `doing` 课题。")
        else:
            stale = [d for d in report["doing_queue"] if d["is_stale"]]
            stubs = [d for d in report["doing_queue"] if d["status"] == "雏形"]
            if stale:
                lines.append(f"- 超期未更新（{len(stale)}）：" + "、".join(f"`{d['stem']}`({d['days_since_update']}d)" for d in stale))
            if stubs:
                lines.append(f"- `雏形` 仍挂 `doing`（{len(stubs)}）：" + "、".join(f"`{d['stem']}`" for d in stubs))
            for d in report["doing_queue"][:15]:
                days_txt = f"{d['days_since_update']}d" if d["days_since_update"] is not None else "?"
                flag = " **[超期]**" if d["is_stale"] else ""
                lines.append(f"  - `{d['stem']}` {d['title']}｜`{d['status']}`｜更新 {d['updated']}（{days_txt}）{flag}")
            if len(report["doing_queue"]) > 15:
                lines.append(f"  - ... 其余 {len(report['doing_queue']) - 15} 篇可用 `--json-out` 查看")
        lines.append("")

    if only in ("all", "open-questions", "mn-todos"):
        lines.append(f"### `[MN待办]` 汇总（{len(oq['mn_todo'])} 条）")
        if not oq["mn_todo"]:
            lines.append("- 暂无 `[MN待办]`。")
        else:
            for item in oq["mn_todo"]:
                lines.append(f"- `{item['stem']}`（{item['title']}）：{item['text']}")
        lines.append("")

    if only in ("all", "open-questions"):
        lines.append(f"### `待证假设` 汇总（{len(oq['hypothesis'])} 条）")
        if not oq["hypothesis"]:
            lines.append("- 暂无 `待证假设`。")
        else:
            for item in oq["hypothesis"]:
                lines.append(f"- `{item['stem']}`（{item['title']}）：{item['text']}")
        lines.append("")

        lines.append(f"### `材料缺口` 分布（共 {len(oq['material_gap'])} 条）")
        if not oq["material_gap"]:
            lines.append("- 暂无 `材料缺口`。")
        else:
            by_stem = collections.Counter(i["stem"] for i in oq["material_gap"])
            top_items = ", ".join(f"`{k}`({v})" for k, v in by_stem.most_common(10))
            lines.append(f"- 涉及 {len(by_stem)} 篇课题，Top 分布：{top_items}")
        lines.append("")

    if show_section("issues"):
        lines.append("### 元数据、双链、脚注与图片体检")
        if iss["missing_area_tag"]:
            lines.append(
                f"- 缺少 `Area/*` 标签（{len(iss['missing_area_tag'])}）："
                + "、".join(f"`{x['stem']}`" for x in iss["missing_area_tag"])
            )
        if iss["legacy_or_missing_status"]:
            lines.append(
                f"- 缺失 `状态` 或仍含旧时间字段（{len(iss['legacy_or_missing_status'])}）："
                + "、".join(f"`{x['stem']}`" for x in iss["legacy_or_missing_status"])
            )
        if iss.get("invalid_status"):
            lines.append(
                f"- [阻塞] 非法 `状态` 值（{len(iss['invalid_status'])}）："
                + "；".join(f"`{x['stem']}`(`{x['status']}`)" for x in iss["invalid_status"])
            )
        if iss.get("missing_mn_footnotes"):
            lines.append(
                f"- [阻塞] `生长中`/`常青` 缺少有效 `marginnote4app://` 溯源（{len(iss['missing_mn_footnotes'])}）："
                + "、".join(f"`{x['stem']}`" for x in iss["missing_mn_footnotes"])
            )
        if iss.get("missing_open_questions"):
            lines.append(
                f"- [阻塞] `生长中`/`常青` 缺少 `## 开放问题`（{len(iss['missing_open_questions'])}）："
                + "、".join(f"`{x['stem']}`" for x in iss["missing_open_questions"])
            )
        if iss.get("glossary_avoid_hits"):
            lines.append(
                f"- [阻塞] 正文命中术语禁用词 `_Avoid_`（{len(iss['glossary_avoid_hits'])}）："
                + "；".join(
                    f"`{x['stem']}`(「{x['avoid_word']}」→`{x['term']}`)"
                    for x in iss["glossary_avoid_hits"]
                )
            )
        if iss.get("nested_list_indent_issues"):
            lines.append(
                f"- [阻塞] 正文嵌套列表缩进违规（{len(iss['nested_list_indent_issues'])} 处，须用 4 空格或 1 Tab）："
                + "；".join(
                    f"`{x['stem']}:L{x['line']}`({x['indent']}空格)"
                    for x in iss["nested_list_indent_issues"]
                )
            )
        if iss["stub_in_weave"]:
            lines.append(
                f"- `雏形` 却加入 Weave（{len(iss['stub_in_weave'])}）："
                + "、".join(f"`{x['stem']}`" for x in iss["stub_in_weave"])
            )
        if iss["overwide_mn_roots"]:
            lines.append(
                f"- `mn_roots` 超过 {th['max_roots']} 个（{len(iss['overwide_mn_roots'])}）："
                + "、".join(f"`{x['stem']}`({x['count']})" for x in iss["overwide_mn_roots"])
            )
        if iss["shared_mn_roots"]:
            lines.append(
                f"- 多课题共享同一 MN 根（{len(iss['shared_mn_roots'])}）："
                + "；".join(f"`{x['root_id'][:8]}`→{','.join(x['studies'])}" for x in iss["shared_mn_roots"])
            )
        if iss["broken_study_links"]:
            lines.append(
                f"- 失效 `S` 编号双链（{len(iss['broken_study_links'])}）："
                + "；".join(f"`{x['source']}`→`[[{x['raw']}]]`" for x in iss["broken_study_links"])
            )
        if iss["broken_h2_links"]:
            lines.append(
                f"- 失效 `#H2` 锚点双链（{len(iss['broken_h2_links'])}）："
                + "；".join(f"`{x['source']}`→`[[{x['target']}#{x['heading']}]]`" for x in iss["broken_h2_links"])
            )
        if iss["disallowed_non_study_links"]:
            lines.append(
                f"- 非 `05_Study` 违规正文双链（{len(iss['disallowed_non_study_links'])}）："
                + "；".join(f"`{x['source']}`→`[[{x['raw']}]]`" for x in iss["disallowed_non_study_links"])
            )
        if iss["undefined_footnote_refs"]:
            lines.append(
                f"- 未定义脚注引用（{len(iss['undefined_footnote_refs'])}）："
                + "；".join(f"`{x['stem']}`({','.join(x['ids'])})" for x in iss["undefined_footnote_refs"])
            )
        if iss["orphan_footnote_defs"]:
            lines.append(
                f"- 孤立脚注定义（{len(iss['orphan_footnote_defs'])}）："
                + "；".join(f"`{x['stem']}`({','.join(x['ids'])})" for x in iss["orphan_footnote_defs"])
            )
        if iss["missing_mn_images"]:
            lines.append(
                f"- 缺失 `mn_*` 图片附件（{len(iss['missing_mn_images'])}）："
                + "；".join(f"`{x['stem']}`→`{x['filename']}`" for x in iss["missing_mn_images"])
            )
        if iss["orphan_mn_images"]:
            lines.append(
                f"- 无人引用的 `mn_*` 孤儿图片（{len(iss['orphan_mn_images'])}）："
                + "、".join(f"`{x}`" for x in iss["orphan_mn_images"])
            )
        if iss.get("missing_preread_images"):
            lines.append(
                f"- [阻塞] 缺失 `preread_*.svg` 图片附件（{len(iss['missing_preread_images'])}）："
                + "；".join(f"`{x['stem']}`→`{x['filename']}`" for x in iss["missing_preread_images"])
            )
        if iss.get("orphan_preread_images"):
            lines.append(
                f"- 无人引用的 `preread_*.svg` 孤儿图片（{len(iss['orphan_preread_images'])}）："
                + "、".join(f"`{x}`" for x in iss["orphan_preread_images"])
            )
        if iss.get("temp_path_leaks"):
            lines.append(
                f"- [阻塞] 图片链接泄露临时/外部路径（{len(iss['temp_path_leaks'])}）："
                + "；".join(f"`{x['stem']}:L{x['line']}`→`{x['target']}`" for x in iss["temp_path_leaks"])
            )
        if iss["long_h2_headings"]:
            lines.append(
                f"- [阻塞] 超过 {th['max_h2_len']} 字的长 H2 主张句（{len(iss['long_h2_headings'])} 处，"
                f"涉及 {len({x['stem'] for x in iss['long_h2_headings']})} 篇）"
            )
        if not any(iss.values()):
            lines.append("- 全部检查项通过，未发现异常。")
        lines.append("")

    if only in ("all", "issues", "quality"):
        q = report.get("quality") or {}
        g = q.get("graph") or {}
        lines.append("### 文笔与图谱健康度（建议）")
        lines.append(
            f"- 图谱概览：{g.get('directed_edges', 0)} 条有向边（{g.get('undirected_edges', 0)} 对无向）"
            f"｜互链率 {g.get('reciprocity_pct', 0.0)}%"
            f"｜`#H2` 节级链 {g.get('h2_study_links', 0)}/{g.get('total_study_links', 0)}（{g.get('h2_link_ratio_pct', 0.0)}%）"
            f"｜括号补丁链 {g.get('total_parenthetical_links', 0)} 处"
        )
        orphans = q.get("orphan_notes") or []
        if orphans:
            lines.append(
                f"- 孤儿节点（{len(orphans)}）："
                + "、".join(f"`{x['stem']}`({x['title']})" for x in orphans)
            )
        hubs = q.get("asymmetric_hubs") or []
        if hubs:
            lines.append(
                f"- 单向流量黑洞枢纽（{len(hubs)}）："
                + "、".join(
                    f"`{x['stem']}`({x['title']} {x['in_degree']}入/{x['out_degree']}出)"
                    for x in hubs
                )
            )
        parens = q.get("parenthetical_link_notes") or []
        if parens:
            top_p = "、".join(f"`{x['stem']}`({x['count']})" for x in parens[:10])
            tail = f" 等 {len(parens)} 篇" if len(parens) > 10 else ""
            lines.append(f"- 括号补丁链 ≥2 处（{len(parens)} 篇）：{top_p}{tail}")
        lsents = q.get("long_sentence_notes") or []
        if lsents:
            top_l = "、".join(f"`{x['stem']}`({x['count']}处,最长{x['max_len']}字)" for x in lsents[:8])
            tail = f" 等 {len(lsents)} 篇" if len(lsents) > 8 else ""
            lines.append(f"- 含超 {th.get('max_sentence_len', 120)} 字长句（{len(lsents)} 篇）：{top_l}{tail}")
        dfns = q.get("dense_footnote_notes") or []
        if dfns:
            top_f = "、".join(
                f"`{x['stem']}`({x['fn_count']}条,{x['density_per_1k']}/千字)" for x in dfns[:8]
            )
            tail = f" 等 {len(dfns)} 篇" if len(dfns) > 8 else ""
            lines.append(
                f"- 高密微粒脚注（≥{th.get('min_dense_footnotes', 10)} 条且 >{th.get('max_fn_density', 10.0)}/千字，{len(dfns)} 篇）：{top_f}{tail}"
            )
        lines.append("")

    if only in ("all", "quality"):
        lines.extend(_render_bloat_section(report, show_when_clean=False))

    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    sync_check.configure_utf8_stdio()
    ap = argparse.ArgumentParser(description="Obsidian 05_Study 只读体检与开放问题汇总")
    ap.add_argument("--vault", help="Obsidian vault 根目录路径")
    ap.add_argument("--max-roots", type=int, default=5, help="单篇 mn_roots 数量预警阈值（默认 5）")
    ap.add_argument("--max-doing", type=int, default=7, help="doing 队列建议上限（默认 7）")
    ap.add_argument("--stale-doing-days", type=int, default=14, help="doing 超期未更新天数阈值（默认 14）")
    ap.add_argument("--max-h2-len", type=int, default=28, help="H2 主张句长度上限（默认 28）")
    ap.add_argument("--max-sentence-len", type=int, default=120, help="正文单句预警长度上限（默认 120）")
    ap.add_argument("--max-fn-density", type=float, default=10.0, help="脚注密度预警上限：条/千字（默认 10.0）")
    ap.add_argument("--warn-h2", type=int, default=5, help="课题膨胀黄灯核心 H2 阈值（默认 5）")
    ap.add_argument("--red-h2", type=int, default=7, help="课题膨胀红灯核心 H2 阈值（默认 7）")
    ap.add_argument("--warn-chars", type=int, default=7000, help="课题膨胀黄灯正文字数阈值（默认 7000）")
    ap.add_argument("--red-chars", type=int, default=10000, help="课题膨胀红灯正文字数阈值（默认 10000）")
    ap.add_argument(
        "--only",
        choices=("all", "open-questions", "mn-todos", "issues", "quality", "bloat", "doing", "index"),
        default="all",
        help="只输出指定分块（默认 all；quality 输出文笔与图谱健康度；bloat 输出课题膨胀诊断；index 输出紧凑全库标题/H2/术语禁用词速查）",
    )
    ap.add_argument("--today", help="覆盖基准日期 YYYY-MM-DD（主要用于测试）")
    ap.add_argument("--json-out", help="将结构化结果写入 JSON 文件")
    args = ap.parse_args(argv)

    vault = sync_check.resolve_vault(args.vault)
    today_date = parse_date(args.today) if args.today else None
    if args.today and today_date is None:
        raise SystemExit(f"无效的 --today 日期格式：{args.today}（需为 YYYY-MM-DD）")

    report = lint_vault(
        vault=vault,
        max_roots=args.max_roots,
        max_doing=args.max_doing,
        stale_doing_days=args.stale_doing_days,
        max_h2_len=args.max_h2_len,
        max_sentence_len=args.max_sentence_len,
        max_fn_density=args.max_fn_density,
        warn_h2=args.warn_h2,
        red_h2=args.red_h2,
        warn_chars=args.warn_chars,
        red_chars=args.red_chars,
        today=today_date,
    )

    if args.json_out:
        out_path = Path(args.json_out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    sys.stdout.write(render_markdown(report, only=args.only))
    return 0


if __name__ == "__main__":
    sys.exit(main())
