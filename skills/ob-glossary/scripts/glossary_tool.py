#!/usr/bin/env python3
"""Read-only lookup and verification tool for Obsidian two-tier glossaries (07_Resource/术语/).

Python 3.9 standard library only. Never modifies any vault files.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


DEFAULT_VAULT = Path.home() / "Library" / "Mobile Documents" / "iCloud~md~obsidian" / "Documents" / "Obsidian"

HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", re.DOTALL)
NAME_INLINE_RE = re.compile(r"\(name::\s*([^)]+?)\s*\)")
WIKILINK_EMBED_RE = re.compile(r"!\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")
WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")
MAP_LINK_RE = re.compile(r"\(\./(areas|projects)/([^/]+)/GLOSSARY\.md\)")
TERM_HEADER_RE = re.compile(
    r"^\*\*([^*]+?)\*\*(?:\s*[（(]([^）)]+)[）)])?\s*[:：]\s*(.*)$"
)
AVOID_LINE_RE = re.compile(r"^_Avoid_\s*[:：]\s*(.+)$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
PAREN_SUFFIX_RE = re.compile(r"\s*[（(][^）)]+[）)]\s*$")
INLINE_PAREN_RE = re.compile(r"[（(][^）)]*[）)]")


@dataclass
class TermEntry:
    term: str
    canonical_base: str
    alias_note: str
    definition: str
    avoid_raw: str
    avoid_tokens: List[str]
    subgroup: str = ""
    source_id: str = ""
    source_level: str = ""
    line_no: int = 0


@dataclass
class GlossaryDoc:
    id: str
    level: str  # "area" | "project"
    rel_path: str
    frontmatter: Dict[str, Any]
    summary: str
    has_language_section: bool
    entries: List[TermEntry] = field(default_factory=list)


@dataclass
class TargetNote:
    id: str
    level: str  # "area" | "project"
    rel_path: str
    name: str
    tags: List[str]
    aliases: List[str]
    area_tags: List[str]
    project_tags: List[str]
    glossary_prop: str
    live_embeds: List[str]
    commented_embeds: List[str]
    status: str = ""


def strip_html_comments(text: str) -> str:
    return HTML_COMMENT_RE.sub("", text)


def _strip_quotes(val: str) -> str:
    v = val.strip()
    if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
        return v[1:-1]
    return v


def parse_frontmatter(text: str) -> Tuple[Dict[str, Any], str]:
    m = FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    raw_fm = m.group(1)
    body = text[m.end():]
    data: Dict[str, Any] = {}
    current_list_key: Optional[str] = None

    for raw_line in raw_fm.splitlines():
        line = raw_line.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        list_m = re.match(r"^\s+-\s+(.*)$", line)
        if list_m and current_list_key is not None:
            item = _strip_quotes(list_m.group(1).split(" #", 1)[0].strip())
            if isinstance(data.get(current_list_key), list):
                data[current_list_key].append(item)
            continue

        kv_m = re.match(r"^([A-Za-z0-9_\-\u4e00-\u9fff]+)\s*:\s*(.*)$", line)
        if kv_m:
            key = kv_m.group(1).strip()
            val_raw = kv_m.group(2).strip()
            # Remove trailing unquoted YAML comment
            if val_raw and not (val_raw.startswith('"') or val_raw.startswith("'")):
                val_raw = re.split(r"\s+#", val_raw, maxsplit=1)[0].strip()
            if val_raw == "":
                data[key] = []
                current_list_key = key
            elif val_raw.startswith("[") and val_raw.endswith("]"):
                inner = val_raw[1:-1].strip()
                items = [_strip_quotes(x.strip()) for x in inner.split(",") if x.strip()] if inner else []
                data[key] = items
                current_list_key = None
            else:
                data[key] = _strip_quotes(val_raw)
                current_list_key = None
        else:
            current_list_key = None

    # Convert empty list keys that were actually empty scalar fields if needed
    return data, body


def _as_list(val: Any) -> List[str]:
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str) and val.strip():
        return [val.strip()]
    return []


def canonical_base_name(term: str) -> str:
    return PAREN_SUFFIX_RE.sub("", term.strip()).strip()


def parse_avoid_tokens(avoid_raw: str) -> List[str]:
    """Extract explicit forbidden term tokens while ignoring narrative guidance phrases."""
    cleaned = INLINE_PAREN_RE.sub("", avoid_raw.strip())
    tokens: List[str] = []
    for part in re.split(r"[、，,;；/]+", cleaned):
        tok = part.strip()
        if not tok:
            continue
        # Skip narrative guidance like "与「跨桌传递」混称" or "单用「跨桌」指代骑跨接缝"
        if tok.startswith(("与「", "与\"", "不要", "勿用", "不可", "避免与")):
            continue
        m_single = re.match(r"^单用[「\"“']([^」\"”']+)[」\"”']", tok)
        if m_single:
            tokens.append(m_single.group(1).strip())
            continue
        if len(tok) > 24 and ("指代" in tok or "混称" in tok or "混淆" in tok):
            continue
        tok = tok.strip("「」\"'“”` ")
        if tok:
            tokens.append(tok)
    return tokens


def parse_glossary_file(path: Path, vault: Path, level: str, target_id: str) -> GlossaryDoc:
    text = path.read_text(encoding="utf-8")
    fm, body = parse_frontmatter(text)
    rel_path = path.relative_to(vault).as_posix()

    lines = body.splitlines()
    fm_line_offset = text[: len(text) - len(body)].count("\n")

    summary_lines: List[str] = []
    in_language = False
    has_language = False
    current_subgroup = ""
    entries: List[TermEntry] = []

    cur_entry: Optional[Dict[str, Any]] = None

    def flush_entry() -> None:
        nonlocal cur_entry
        if cur_entry is None:
            return
        defn = "\n".join(cur_entry["def_lines"]).strip()
        avoid_raw = cur_entry["avoid_raw"].strip()
        entries.append(
            TermEntry(
                term=cur_entry["term"],
                canonical_base=canonical_base_name(cur_entry["term"]),
                alias_note=cur_entry["alias_note"],
                definition=defn,
                avoid_raw=avoid_raw,
                avoid_tokens=parse_avoid_tokens(avoid_raw) if avoid_raw else [],
                subgroup=cur_entry["subgroup"],
                source_id=target_id,
                source_level=level,
                line_no=cur_entry["line_no"],
            )
        )
        cur_entry = None

    for idx, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if re.match(r"^##\s+Language\s*$", stripped):
            has_language = True
            in_language = True
            continue
        if not in_language:
            if stripped and not stripped.startswith("#"):
                summary_lines.append(stripped)
            continue

        if stripped.startswith("## ") and not stripped.startswith("### "):
            flush_entry()
            in_language = False
            continue

        if stripped.startswith("### "):
            flush_entry()
            current_subgroup = stripped[4:].strip()
            continue

        tm = TERM_HEADER_RE.match(stripped)
        if tm:
            flush_entry()
            term_text = tm.group(1).strip()
            alias_note = (tm.group(2) or "").strip()
            trailing_def = (tm.group(3) or "").strip()
            cur_entry = {
                "term": term_text,
                "alias_note": alias_note,
                "def_lines": [trailing_def] if trailing_def else [],
                "avoid_raw": "",
                "subgroup": current_subgroup,
                "line_no": fm_line_offset + idx,
            }
            continue

        if cur_entry is not None:
            am = AVOID_LINE_RE.match(stripped)
            if am:
                cur_entry["avoid_raw"] = am.group(1).strip()
            elif stripped:
                cur_entry["def_lines"].append(stripped)

    flush_entry()

    return GlossaryDoc(
        id=target_id,
        level=level,
        rel_path=rel_path,
        frontmatter=fm,
        summary=" ".join(summary_lines).strip(),
        has_language_section=has_language,
        entries=entries,
    )


def _extract_embeds(body: str) -> Tuple[List[str], List[str]]:
    """Return (live_embeds, commented_embeds) normalized without trailing .md."""
    live_body = strip_html_comments(body)
    live = [m.group(1).strip().removesuffix(".md") for m in WIKILINK_EMBED_RE.finditer(live_body)]
    commented: List[str] = []
    for cm in HTML_COMMENT_RE.finditer(body):
        for em in WIKILINK_EMBED_RE.finditer(cm.group(0)):
            commented.append(em.group(1).strip().removesuffix(".md"))
    return live, commented


def scan_target_notes(vault: Path) -> Tuple[Dict[str, TargetNote], Dict[str, TargetNote]]:
    areas: Dict[str, TargetNote] = {}
    projects: Dict[str, TargetNote] = {}

    area_root = vault / "03_Area"
    if area_root.is_dir():
        candidates: List[Tuple[str, Path]] = []
        for entry in sorted(area_root.iterdir()):
            if entry.is_dir():
                nested = entry / f"{entry.name}.md"
                if nested.is_file():
                    candidates.append((entry.name, nested))
            elif entry.is_file() and entry.suffix == ".md" and re.match(r"^A\d+", entry.stem):
                candidates.append((entry.stem, entry))

        for aid, fpath in candidates:
            if aid in areas:
                continue
            text = fpath.read_text(encoding="utf-8")
            fm, body = parse_frontmatter(text)
            nm = NAME_INLINE_RE.search(body)
            name = nm.group(1).strip() if nm else str(fm.get("name") or aid)
            tags = _as_list(fm.get("tags"))
            aliases = _as_list(fm.get("aliases"))
            area_tags = sorted(
                {
                    t.lstrip("#")
                    for t in (tags + aliases)
                    if t.lstrip("#").startswith("Area/")
                }
            )
            live_embeds, commented_embeds = _extract_embeds(body)
            glossary_prop = str(fm.get("glossary") or "") if not isinstance(fm.get("glossary"), list) else ""
            areas[aid] = TargetNote(
                id=aid,
                level="area",
                rel_path=fpath.relative_to(vault).as_posix(),
                name=name,
                tags=tags,
                aliases=aliases,
                area_tags=area_tags,
                project_tags=[],
                glossary_prop=glossary_prop,
                live_embeds=live_embeds,
                commented_embeds=commented_embeds,
                status=str(fm.get("status") or ""),
            )

    proj_root = vault / "04_Project"
    if proj_root.is_dir():
        for fpath in sorted(proj_root.glob("*.md")):
            pid = fpath.stem
            text = fpath.read_text(encoding="utf-8")
            fm, body = parse_frontmatter(text)
            nm = NAME_INLINE_RE.search(body)
            name = nm.group(1).strip() if nm else str(fm.get("name") or pid)
            tags = _as_list(fm.get("tags"))
            aliases = _as_list(fm.get("aliases"))
            area_tags = sorted(
                {
                    t.lstrip("#")
                    for t in (tags + aliases)
                    if t.lstrip("#").startswith("Area/")
                }
            )
            project_tags = sorted(
                {
                    t.lstrip("#")
                    for t in (tags + aliases)
                    if t.lstrip("#").startswith("Project/")
                }
            )
            live_embeds, commented_embeds = _extract_embeds(body)
            glossary_prop = str(fm.get("glossary") or "") if not isinstance(fm.get("glossary"), list) else ""
            projects[pid] = TargetNote(
                id=pid,
                level="project",
                rel_path=fpath.relative_to(vault).as_posix(),
                name=name,
                tags=tags,
                aliases=aliases,
                area_tags=area_tags,
                project_tags=project_tags,
                glossary_prop=glossary_prop,
                live_embeds=live_embeds,
                commented_embeds=commented_embeds,
                status="doing" if "doing" in tags else "",
            )

    return areas, projects


def scan_glossaries(vault: Path) -> Dict[Tuple[str, str], GlossaryDoc]:
    """Return {(level, id): GlossaryDoc}."""
    docs: Dict[Tuple[str, str], GlossaryDoc] = {}
    root = vault / "07_Resource" / "术语"
    for folder, level in (("areas", "area"), ("projects", "project")):
        sub = root / folder
        if not sub.is_dir():
            continue
        for gpath in sorted(sub.glob("*/GLOSSARY.md")):
            tid = gpath.parent.name
            docs[(level, tid)] = parse_glossary_file(gpath, vault, level, tid)
    return docs


def parse_glossary_map(vault: Path) -> Tuple[Set[Tuple[str, str]], List[str], bool]:
    """Return (registered (level, id) set, relationship lines, map_exists)."""
    map_path = vault / "07_Resource" / "术语" / "GLOSSARY-MAP.md"
    if not map_path.is_file():
        return set(), [], False
    raw = map_path.read_text(encoding="utf-8")
    clean = strip_html_comments(raw)
    registered: Set[Tuple[str, str]] = set()
    for m in MAP_LINK_RE.finditer(clean):
        level = "area" if m.group(1) == "areas" else "project"
        tid = m.group(2).strip()
        registered.add((level, tid))

    rel_lines: List[str] = []
    in_rel = False
    for line in clean.splitlines():
        st = line.strip()
        if re.match(r"^##\s+Relationships\s*$", st):
            in_rel = True
            continue
        if in_rel and st.startswith("## "):
            in_rel = False
            continue
        if in_rel and st.startswith("- "):
            rel_lines.append(st)

    return registered, rel_lines, True


def _extract_linked_ids(val: Any) -> List[str]:
    out: List[str] = []
    for item in _as_list(val):
        m = WIKILINK_RE.search(item)
        if m:
            out.append(m.group(1).strip().split("/")[-1])
        elif item:
            out.append(item)
    return out


def resolve_parent_areas(
    proj_id: str,
    projects: Dict[str, TargetNote],
    areas: Dict[str, TargetNote],
    glossaries: Dict[Tuple[str, str], GlossaryDoc],
) -> List[str]:
    found: List[str] = []
    seen: Set[str] = set()

    # 1. From project glossary frontmatter `area:`
    pdoc = glossaries.get(("project", proj_id))
    if pdoc:
        for aid in _extract_linked_ids(pdoc.frontmatter.get("area")):
            if aid not in seen:
                seen.add(aid)
                found.append(aid)

    # 2. From project note Area/* tags -> Area notes aliases/tags
    pnote = projects.get(proj_id)
    if pnote:
        tag_to_area: Dict[str, str] = {}
        for aid, anote in areas.items():
            for at in anote.area_tags:
                tag_to_area[at] = aid
        for at in pnote.area_tags:
            aid = tag_to_area.get(at)
            if aid and aid not in seen:
                seen.add(aid)
                found.append(aid)

    return found


def resolve_child_projects(
    area_id: str,
    areas: Dict[str, TargetNote],
    projects: Dict[str, TargetNote],
    glossaries: Dict[Tuple[str, str], GlossaryDoc],
) -> List[str]:
    children: List[str] = []
    for pid in sorted(set(projects.keys()) | {k[1] for k in glossaries if k[0] == "project"}):
        parents = resolve_parent_areas(pid, projects, areas, glossaries)
        if area_id in parents:
            children.append(pid)
    return children


def resolve_vault(vault_arg: Optional[str]) -> Path:
    if vault_arg:
        return Path(vault_arg).expanduser().resolve()
    cwd = Path.cwd()
    if (cwd / "07_Resource" / "术语").exists() or (cwd / "03_Area").is_dir():
        return cwd
    if DEFAULT_VAULT.is_dir():
        return DEFAULT_VAULT
    return cwd


def cmd_index(vault: Path, as_json: bool) -> int:
    areas, projects = scan_target_notes(vault)
    glossaries = scan_glossaries(vault)
    registered, _, map_exists = parse_glossary_map(vault)

    area_rows = []
    for aid in sorted(set(areas.keys()) | {k[1] for k in glossaries if k[0] == "area"}):
        anote = areas.get(aid)
        gdoc = glossaries.get(("area", aid))
        area_rows.append(
            {
                "id": aid,
                "name": anote.name if anote else (gdoc.frontmatter.get("target_name", aid) if gdoc else aid),
                "area_tags": anote.area_tags if anote else [],
                "has_glossary": gdoc is not None,
                "term_count": len(gdoc.entries) if gdoc else 0,
                "updated": gdoc.frontmatter.get("updated", "") if gdoc else "",
                "status": gdoc.frontmatter.get("status", "") if gdoc else "",
                "in_map": ("area", aid) in registered,
            }
        )

    project_rows = []
    for pid in sorted(set(projects.keys()) | {k[1] for k in glossaries if k[0] == "project"}):
        pnote = projects.get(pid)
        gdoc = glossaries.get(("project", pid))
        parents = resolve_parent_areas(pid, projects, areas, glossaries)
        project_rows.append(
            {
                "id": pid,
                "name": pnote.name if pnote else (gdoc.frontmatter.get("target_name", pid) if gdoc else pid),
                "parents": parents,
                "project_tags": pnote.project_tags if pnote else [],
                "has_glossary": gdoc is not None,
                "term_count": len(gdoc.entries) if gdoc else 0,
                "updated": gdoc.frontmatter.get("updated", "") if gdoc else "",
                "status": gdoc.frontmatter.get("status", "") if gdoc else "",
                "in_map": ("project", pid) in registered,
            }
        )

    payload = {
        "vault": str(vault),
        "map_exists": map_exists,
        "glossary_count": len(glossaries),
        "areas": area_rows,
        "projects": project_rows,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"Vault: {vault}")
    print(f"Active glossaries: {len(glossaries)} (GLOSSARY-MAP.md: {'present' if map_exists else 'MISSING'})")
    print("\n## Areas")
    for r in area_rows:
        g_str = f"{r['term_count']} terms (updated {r['updated']})" if r["has_glossary"] else "未建库"
        tags_str = f" [{', '.join(r['area_tags'])}]" if r["area_tags"] else ""
        print(f"- {r['id']} {r['name']}{tags_str}: {g_str}")
    print("\n## Projects (with glossary or #doing)")
    for r in project_rows:
        pnote = projects.get(r["id"])
        is_doing = pnote is not None and pnote.status == "doing"
        if not r["has_glossary"] and not is_doing:
            continue
        g_str = f"{r['term_count']} terms (updated {r['updated']})" if r["has_glossary"] else "未建库"
        p_str = f" (Areas: {', '.join(r['parents'])})" if r["parents"] else ""
        print(f"- {r['id']} {r['name']}{p_str}: {g_str}")
    return 0


def _match_target(
    query: str,
    areas: Dict[str, TargetNote],
    projects: Dict[str, TargetNote],
    glossaries: Dict[Tuple[str, str], GlossaryDoc],
) -> Optional[Tuple[str, str]]:
    q = query.strip().lstrip("#")
    ql = q.lower()

    # Exact ID match
    for pid in projects:
        if pid.lower() == ql:
            return ("project", pid)
    for aid in areas:
        if aid.lower() == ql:
            return ("area", aid)
    for lvl, tid in glossaries:
        if tid.lower() == ql:
            return (lvl, tid)

    # Exact tag match (Area/... or Project/...)
    for pid, pnote in projects.items():
        if any(t.lower() == ql for t in pnote.project_tags):
            return ("project", pid)
    for aid, anote in areas.items():
        if any(t.lower() == ql for t in anote.area_tags):
            return ("area", aid)

    # Substring match on name / tags
    for pid, pnote in projects.items():
        if ql in pnote.name.lower() or any(ql in t.lower() for t in pnote.project_tags):
            return ("project", pid)
    for aid, anote in areas.items():
        if ql in anote.name.lower() or any(ql in t.lower() for t in anote.area_tags):
            return ("area", aid)

    return None


def cmd_lookup(vault: Path, target_query: str, as_json: bool) -> int:
    areas, projects = scan_target_notes(vault)
    glossaries = scan_glossaries(vault)

    matched = _match_target(target_query, areas, projects, glossaries)
    if matched is None:
        msg = {"error": f"Target not found: {target_query}"}
        if as_json:
            print(json.dumps(msg, ensure_ascii=False, indent=2))
        else:
            print(f"Target not found: {target_query}", file=sys.stderr)
        return 1

    level, tid = matched
    effective_terms: List[Dict[str, Any]] = []
    avoid_map: Dict[str, List[str]] = {}
    sibling_refs: List[Dict[str, Any]] = []
    parent_areas: List[str] = []
    child_projects: List[str] = []

    if level == "project":
        parent_areas = resolve_parent_areas(tid, projects, areas, glossaries)
        pdoc = glossaries.get(("project", tid))
        proj_bases: Set[str] = set()
        if pdoc:
            for e in pdoc.entries:
                proj_bases.add(e.canonical_base)
                item = asdict(e)
                item["effective_origin"] = f"project:{tid}"
                effective_terms.append(item)
                for tok in e.avoid_tokens:
                    avoid_map.setdefault(tok, []).append(f"{e.term} ({tid})")

        for aid in parent_areas:
            adoc = glossaries.get(("area", aid))
            if adoc:
                for e in adoc.entries:
                    item = asdict(e)
                    if e.canonical_base in proj_bases:
                        item["effective_origin"] = f"area:{aid} (overridden by {tid})"
                    else:
                        item["effective_origin"] = f"area:{aid} (inherited)"
                        for tok in e.avoid_tokens:
                            avoid_map.setdefault(tok, []).append(f"{e.term} ({aid})")
                    effective_terms.append(item)

            # Sibling projects under same area
            for sib in resolve_child_projects(aid, areas, projects, glossaries):
                if sib == tid:
                    continue
                sdoc = glossaries.get(("project", sib))
                if sdoc and sdoc.entries:
                    sibling_refs.append(
                        {
                            "id": sib,
                            "rel_path": sdoc.rel_path,
                            "terms": [e.term for e in sdoc.entries],
                        }
                    )
    else:
        child_projects = resolve_child_projects(tid, areas, projects, glossaries)
        adoc = glossaries.get(("area", tid))
        if adoc:
            for e in adoc.entries:
                item = asdict(e)
                item["effective_origin"] = f"area:{tid}"
                effective_terms.append(item)
                for tok in e.avoid_tokens:
                    avoid_map.setdefault(tok, []).append(f"{e.term} ({tid})")

        for pid in child_projects:
            pdoc = glossaries.get(("project", pid))
            if pdoc and pdoc.entries:
                sibling_refs.append(
                    {
                        "id": pid,
                        "rel_path": pdoc.rel_path,
                        "terms": [e.term for e in pdoc.entries],
                    }
                )

    note = projects.get(tid) if level == "project" else areas.get(tid)
    gdoc = glossaries.get((level, tid))

    payload = {
        "vault": str(vault),
        "target": {
            "id": tid,
            "level": level,
            "name": note.name if note else tid,
            "note_path": note.rel_path if note else "",
            "glossary_path": gdoc.rel_path if gdoc else "",
            "has_glossary": gdoc is not None,
            "parent_areas": parent_areas,
            "child_projects": child_projects,
        },
        "effective_terms": effective_terms,
        "avoid_map": avoid_map,
        "related_project_glossaries": sibling_refs,
    }

    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    tinfo = payload["target"]
    print(f"Target: {tinfo['id']} ({tinfo['level']}) — {tinfo['name']}")
    print(f"Note: {tinfo['note_path'] or '(not found)'}")
    print(f"Glossary: {tinfo['glossary_path'] or '(未建库，首次定名时懒创建)'}")
    if parent_areas:
        print(f"Parent Areas: {', '.join(parent_areas)}")
    if child_projects:
        print(f"Child Projects: {', '.join(child_projects)}")

    print("\n## Effective Terms")
    if not effective_terms:
        print("- (暂无已收录术语)")
    else:
        for t in effective_terms:
            alias = f"（{t['alias_note']}）" if t["alias_note"] else ""
            avoid = f" | _Avoid_: {t['avoid_raw']}" if t["avoid_raw"] else ""
            print(f"- **{t['term']}**{alias} [{t['effective_origin']}]: {t['definition']}{avoid}")

    if avoid_map:
        print("\n## _Avoid_ Quick Map")
        for tok, targets in sorted(avoid_map.items()):
            print(f"- `{tok}` -> {', '.join(targets)}")

    if sibling_refs:
        heading = "## Child Project Glossaries (read-only ref)" if level == "area" else "## Sibling Project Glossaries (read-only ref)"
        print(f"\n{heading}")
        for ref in sibling_refs:
            print(f"- {ref['id']} ({ref['rel_path']}): {', '.join(ref['terms'])}")

    return 0


def cmd_verify(vault: Path, target_filter: Optional[str], as_json: bool) -> int:
    areas, projects = scan_target_notes(vault)
    glossaries = scan_glossaries(vault)
    registered, rel_lines, map_exists = parse_glossary_map(vault)

    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []

    def add_err(scope: str, msg: str) -> None:
        errors.append({"scope": scope, "message": msg})

    def add_warn(scope: str, msg: str) -> None:
        warnings.append({"scope": scope, "message": msg})

    if not map_exists:
        add_err("GLOSSARY-MAP.md", "Missing 07_Resource/术语/GLOSSARY-MAP.md")

    # Determine filter
    filter_key: Optional[Tuple[str, str]] = None
    if target_filter:
        matched = _match_target(target_filter, areas, projects, glossaries)
        if matched is None:
            add_err(target_filter, f"Target '{target_filter}' not found in vault")
        else:
            filter_key = matched

    # Check dangling links in GLOSSARY-MAP.md (full verify only)
    if map_exists and filter_key is None:
        for reg_key in sorted(registered):
            if reg_key not in glossaries:
                lvl, tid = reg_key
                folder = "areas" if lvl == "area" else "projects"
                add_err("GLOSSARY-MAP.md", f"Dangling link in GLOSSARY-MAP.md: ./{folder}/{tid}/GLOSSARY.md")

    for (level, tid), gdoc in sorted(glossaries.items()):
        if filter_key is not None and (level, tid) != filter_key:
            continue
        scope = gdoc.rel_path
        fm = gdoc.frontmatter

        # 1. Frontmatter validation
        if fm.get("type") != "glossary":
            add_err(scope, f"frontmatter `type` must be 'glossary', got {fm.get('type')!r}")
        if fm.get("level") != level:
            add_err(scope, f"frontmatter `level` must be '{level}', got {fm.get('level')!r}")
        target_val = str(fm.get("target") or "")
        if f"[[{tid}]]" not in target_val and f"[[{tid}|" not in target_val:
            add_err(scope, f"frontmatter `target` should link to [[{tid}]], got {target_val!r}")
        if not str(fm.get("target_name") or "").strip():
            add_err(scope, "frontmatter `target_name` is missing or empty")
        status_val = str(fm.get("status") or "")
        if status_val not in {"active", "archived"}:
            add_err(scope, f"frontmatter `status` must be 'active' or 'archived', got {status_val!r}")
        updated_val = str(fm.get("updated") or "")
        if not DATE_RE.match(updated_val):
            add_err(scope, f"frontmatter `updated` must be YYYY-MM-DD, got {updated_val!r}")

        # 2. Language section & entries validation
        if not gdoc.has_language_section:
            add_err(scope, "Missing `## Language` section")
        elif not gdoc.entries:
            add_err(scope, "`## Language` section has no valid `**术语**:` entries")

        seen_bases: Dict[str, int] = {}
        avoid_to_term: Dict[str, str] = {}
        for e in gdoc.entries:
            if not e.definition:
                add_err(scope, f"Line {e.line_no}: term '{e.term}' has empty definition")
            if e.canonical_base in seen_bases:
                add_err(
                    scope,
                    f"Line {e.line_no}: duplicate canonical term '{e.canonical_base}' (first at line {seen_bases[e.canonical_base]})",
                )
            else:
                seen_bases[e.canonical_base] = e.line_no
            for tok in e.avoid_tokens:
                avoid_to_term[tok] = e.term

        for base, lineno in seen_bases.items():
            if base in avoid_to_term:
                add_err(
                    scope,
                    f"Line {lineno}: canonical term '{base}' collides with `_Avoid_` of '{avoid_to_term[base]}'",
                )

        # 3. GLOSSARY-MAP.md registration
        if map_exists and (level, tid) not in registered:
            add_err(scope, f"Not registered in 07_Resource/术语/GLOSSARY-MAP.md")

        # 4. Target note sync (for active glossaries)
        expected_folder = "areas" if level == "area" else "projects"
        expected_link_prefix = f"07_Resource/术语/{expected_folder}/{tid}/GLOSSARY"
        note = areas.get(tid) if level == "area" else projects.get(tid)
        if status_val == "active":
            if note is None:
                add_warn(scope, f"Target note for {tid} not found in vault")
            else:
                if expected_link_prefix not in note.glossary_prop:
                    add_err(
                        note.rel_path,
                        f"frontmatter `glossary` missing link to '{expected_link_prefix}' (got {note.glossary_prop!r})",
                    )
                if not any(emb == expected_link_prefix for emb in note.live_embeds):
                    if any(emb == expected_link_prefix for emb in note.commented_embeds):
                        add_err(
                            note.rel_path,
                            f"`tab: 术语库` embed for '{expected_link_prefix}' is still commented out in HTML comment",
                        )
                    else:
                        add_err(
                            note.rel_path,
                            f"Missing live embed `![[{expected_link_prefix}|{tid} 术语库]]` in target note",
                        )

        # 5. Cross-tier checks for project glossaries
        if level == "project":
            parent_areas = resolve_parent_areas(tid, projects, areas, glossaries)
            if parent_areas:
                if map_exists and not any(tid in rl for rl in rel_lines):
                    add_warn(
                        "GLOSSARY-MAP.md",
                        f"Project {tid} has parent area(s) {parent_areas} but no `## Relationships` entry in GLOSSARY-MAP.md",
                    )
                for aid in parent_areas:
                    adoc = glossaries.get(("area", aid))
                    if not adoc:
                        continue
                    area_avoids = {tok: e.term for e in adoc.entries for tok in e.avoid_tokens}
                    area_bases = {e.canonical_base: e.term for e in adoc.entries}
                    for e in gdoc.entries:
                        if e.canonical_base in area_avoids:
                            add_warn(
                                scope,
                                f"Project term '{e.term}' matches `_Avoid_` of parent area {aid} term '{area_avoids[e.canonical_base]}'",
                            )
                        for tok in e.avoid_tokens:
                            if tok in area_bases:
                                add_warn(
                                    scope,
                                    f"Project `_Avoid_` token '{tok}' (in '{e.term}') matches canonical term in parent area {aid}",
                                )

    payload = {
        "vault": str(vault),
        "checked_glossaries": len(glossaries) if filter_key is None else (1 if filter_key in glossaries else 0),
        "errors": errors,
        "warnings": warnings,
        "ok": len(errors) == 0,
    }

    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        status_label = "PASS" if payload["ok"] else "FAIL"
        print(
            f"[{status_label}] Verified {payload['checked_glossaries']} glossary file(s): "
            f"{len(errors)} error(s), {len(warnings)} warning(s)"
        )
        for err in errors:
            print(f"  ERROR [{err['scope']}]: {err['message']}")
        for warn in warnings:
            print(f"  WARN  [{warn['scope']}]: {warn['message']}")

    return 0 if payload["ok"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Read-only lookup and verification tool for Obsidian two-tier glossaries."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_index = sub.add_parser("index", help="List all areas, projects, and glossary status")
    p_index.add_argument("--vault", default=None, help="Path to Obsidian vault")
    p_index.add_argument("--json", action="store_true", help="Output JSON")

    p_lookup = sub.add_parser("lookup", help="Aggregate two-tier effective glossary for a target area/project")
    p_lookup.add_argument("--target", required=True, help="Target ID (A08/P26_3), tag (Area/设施规划), or name")
    p_lookup.add_argument("--vault", default=None, help="Path to Obsidian vault")
    p_lookup.add_argument("--json", action="store_true", help="Output JSON")

    p_verify = sub.add_parser("verify", help="Verify glossary frontmatter, GLOSSARY-MAP.md, target embeds, and collisions")
    p_verify.add_argument("--target", default=None, help="Optional single target ID to verify")
    p_verify.add_argument("--vault", default=None, help="Path to Obsidian vault")
    p_verify.add_argument("--json", action="store_true", help="Output JSON")

    args = parser.parse_args()
    vault = resolve_vault(args.vault)

    if args.command == "index":
        return cmd_index(vault, args.json)
    if args.command == "lookup":
        return cmd_lookup(vault, args.target, args.json)
    if args.command == "verify":
        return cmd_verify(vault, args.target, args.json)
    return 2


if __name__ == "__main__":
    sys.exit(main())
