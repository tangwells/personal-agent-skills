#!/usr/bin/env python3
"""Read-only diff and linkage check between MarginNote knowledge tree and Obsidian vault.

Compares MarginNote top-level roots, subtrees, and semantic relations (from
mn_moc_index.py / mn_relation_index.py or pre-generated JSON files) against
Obsidian 05_Study topics and 04_Project notes. Never writes to MarginNote or
Obsidian; prints a concise Markdown summary (and optional --json-out report).
"""

import argparse
import collections
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def configure_utf8_stdio():
    """Ensure stdout/stderr use UTF-8 on Windows consoles without failing on mocks."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


MN_LINK_RE = re.compile(
    r"marginnote4app://note/([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}|[0-9A-Fa-f-]{36})"
)
WIKILINK_RE = re.compile(r"\[\[([^\]]+)\]\]")
HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
PROJECT_NAME_RE = re.compile(r"\(name::\s*([^)\n]+?)\s*\)")
TASK_LINE_RE = re.compile(r"^\s*[-*]\s*\[[^\]]\]")
FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
PAREN_RE = re.compile(r"[（(][^（）()]*[）)]")
FOOTNOTE_REF_RE = re.compile(r"\[\^[^\]]+\]")
MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")


def strip_quotes(value):
    text = value.strip()
    if len(text) >= 2 and (
        (text[0] == '"' and text[-1] == '"') or (text[0] == "'" and text[-1] == "'")
    ):
        return text[1:-1].strip()
    return text


def normalize_tag(value):
    return strip_quotes(value).lstrip("#").strip()


def normalize_token(value):
    text = MD_LINK_RE.sub(r"\1", value)
    text = WIKILINK_RE.sub(lambda m: m.group(1).split("|")[-1], text)
    text = FOOTNOTE_REF_RE.sub("", text)
    text = text.replace("`", "").replace("*", "").replace("_", "")
    text = PAREN_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip().lower()
    return text


def heading_variants(value):
    """Return full normalized heading and prefix variants split on delimiters."""
    base = normalize_token(value)
    variants = []
    if base:
        variants.append(base)
    for part in re.split(r"[：:—\-/；;]", base):
        cleaned = part.strip()
        if cleaned and cleaned not in variants:
            variants.append(cleaned)
    return variants


def root_title_tokens(title):
    tokens = []
    for raw in re.split(r"[;；]", title or ""):
        norm = normalize_token(raw)
        if norm and norm not in tokens:
            tokens.append(norm)
    return tokens


def normalize_mn_root_value(raw):
    """Extract an uppercase 36-char MN root UUID from a scalar or marginnote4app:// link."""
    cleaned = strip_quotes(raw)
    if not cleaned:
        return ""
    m = MN_LINK_RE.search(cleaned)
    if m:
        return m.group(1).upper()
    upper = cleaned.upper()
    if re.match(r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$", upper):
        return upper
    return ""


def parse_frontmatter(text):
    """Parse YAML frontmatter tags, aliases, mn_roots, sync state, status, and body using stdlib only."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {
            "tags": [],
            "aliases": [],
            "mn_roots": [],
            "mn_ignored": [],
            "mn_ack_edges": [],
            "mn_cited_digest": "",
            "status": "",
            "body": text,
        }

    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {
            "tags": [],
            "aliases": [],
            "mn_roots": [],
            "mn_ignored": [],
            "mn_ack_edges": [],
            "mn_cited_digest": "",
            "status": "",
            "body": text,
        }

    fm_lines = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1 :])
    data = {
        "tags": [],
        "aliases": [],
        "mn_roots": [],
        "mn_ignored": [],
        "mn_ack_edges": [],
        "mn_cited_digest": "",
        "status": "",
        "body": body,
    }

    list_keys = ("tags", "aliases", "mn_roots", "mn_ignored", "mn_ack_edges")
    uuid_list_keys = ("mn_roots", "mn_ignored")
    current_key = None
    has_cn_status = False
    for raw in fm_lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if re.match(r"^-\s*", raw.lstrip()) and current_key in list_keys:
            item = raw.lstrip()[1:].strip()
            cleaned = (
                normalize_mn_root_value(item)
                if current_key in uuid_list_keys
                else strip_quotes(item)
            )
            if cleaned and cleaned not in data[current_key]:
                data[current_key].append(cleaned)
            continue

        m = re.match(r"^([A-Za-z0-9_\-\u4e00-\u9fff]+)\s*:\s*(.*)$", raw)
        if not m:
            current_key = None
            continue

        key = m.group(1).strip().lower()
        val = m.group(2).strip()
        if key in ("状态", "status"):
            cleaned = strip_quotes(val)
            if key == "状态":
                data["status"] = cleaned
                has_cn_status = True
            elif not has_cn_status and not data["status"]:
                data["status"] = cleaned
            current_key = None
            continue
        if key == "mn_cited_digest":
            data["mn_cited_digest"] = strip_quotes(val).lower()
            current_key = None
            continue
        if key not in list_keys:
            current_key = None
            continue

        current_key = key
        if not val:
            continue
        if val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            if inner:
                for piece in inner.split(","):
                    cleaned = (
                        normalize_mn_root_value(piece)
                        if key in uuid_list_keys
                        else strip_quotes(piece)
                    )
                    if cleaned and cleaned not in data[key]:
                        data[key].append(cleaned)
            current_key = None
        else:
            cleaned = (
                normalize_mn_root_value(val)
                if key in uuid_list_keys
                else strip_quotes(val)
            )
            if cleaned and cleaned not in data[key]:
                data[key].append(cleaned)
            current_key = None

    return data


def obsidian_config_candidates():
    candidates = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "obsidian" / "obsidian.json")
    candidates.append(Path.home() / "Library" / "Application Support" / "obsidian" / "obsidian.json")
    candidates.append(Path.home() / ".config" / "obsidian" / "obsidian.json")
    return candidates


def resolve_vault(vault_arg):
    if vault_arg:
        vault = Path(vault_arg).expanduser().resolve()
        if not vault.is_dir():
            raise SystemExit(f"找不到指定的 Obsidian vault 目录：{vault}")
        return vault

    cwd = Path.cwd()
    if (cwd / ".obsidian").is_dir():
        return cwd.resolve()

    cfg_path = next((p for p in obsidian_config_candidates() if p.is_file()), None)
    if cfg_path is None:
        raise SystemExit(
            "未传 --vault，当前目录也不是 vault，且找不到 Obsidian 配置文件；请通过 --vault 指定库路径。"
        )
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"读取 {cfg_path} 失败：{exc}；请通过 --vault 指定库路径。")

    vaults = cfg.get("vaults") or {}
    if len(vaults) != 1:
        listed = ", ".join(
            str(info.get("path", "")) for info in vaults.values() if info.get("path")
        )
        raise SystemExit(
            f"检测到 {len(vaults)} 个 Obsidian vault（{listed or '无'}）；请用 --vault 明确指定。"
        )

    vault_path = Path(next(iter(vaults.values())).get("path", "")).expanduser().resolve()
    if not vault_path.is_dir():
        raise SystemExit(f"Obsidian vault 路径不存在：{vault_path}")
    return vault_path


def bridge_credentials_exist():
    return (Path.home() / ".config" / "mn-bridge" / "token").is_file()


def resolve_data_source(moc_json_arg, rel_json_arg):
    if moc_json_arg and rel_json_arg:
        return moc_json_arg, rel_json_arg, {"mode": "session-json"}

    if not bridge_credentials_exist():
        raise SystemExit(
            "未检测到 MarginNote Bridge 凭据（~/.config/mn-bridge/token）；"
            "本脚本严格读取 MarginNote 知识库实时数据，请先确认 MarginNote 已运行并完成 mn-bridge 连接。"
        )

    return moc_json_arg, rel_json_arg, {"mode": "live-bridge"}


def resolve_mn_scripts_dir():
    candidates = []
    env_dir = os.environ.get("MN_ZETTELKASTEN_SCRIPTS_DIR")
    if env_dir:
        candidates.append(Path(env_dir).expanduser())
    candidates.append(Path.home() / ".orca" / "bots" / "mn-anki" / "skills" / "mn-zettelkasten" / "scripts")
    bots_root = Path.home() / ".orca" / "bots"
    if bots_root.is_dir():
        for bot_dir in sorted(bots_root.iterdir()):
            cand = bot_dir / "skills" / "mn-zettelkasten" / "scripts"
            if cand not in candidates:
                candidates.append(cand)
    candidates.append(Path(__file__).resolve().parents[2] / "mn-zettelkasten" / "scripts")
    for cand in candidates:
        if cand.is_dir():
            return cand
    return candidates[0]


MN_SCRIPT_TIMEOUT_SEC = 120


def run_mn_script(script_name, study_set, out_dir):
    mn_scripts_dir = resolve_mn_scripts_dir()
    script_path = mn_scripts_dir / script_name
    if not script_path.is_file():
        raise SystemExit(f"找不到依赖脚本：{script_path}")

    cmd = [sys.executable, str(script_path), "--study-set", study_set, "--out", str(out_dir)]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=MN_SCRIPT_TIMEOUT_SEC,
        )
    except subprocess.TimeoutExpired:
        raise SystemExit(f"执行 {script_name} 超时（超过 {MN_SCRIPT_TIMEOUT_SEC} 秒）")
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise SystemExit(f"执行 {script_name} 失败（退出码 {proc.returncode}）：{detail}")


def load_indices(moc_json_arg, rel_json_arg, study_set):
    if moc_json_arg and rel_json_arg:
        with open(moc_json_arg, encoding="utf-8") as fh:
            moc_data = json.load(fh)
        with open(rel_json_arg, encoding="utf-8") as fh:
            rel_data = json.load(fh)
        return moc_data, rel_data

    with tempfile.TemporaryDirectory(prefix="ob-mn-sync-") as tmpdir:
        tmp = Path(tmpdir)
        if not moc_json_arg:
            run_mn_script("mn_moc_index.py", study_set, tmp)
            moc_path = tmp / "moc-index.json"
        else:
            moc_path = Path(moc_json_arg)

        if not rel_json_arg:
            run_mn_script("mn_relation_index.py", study_set, tmp)
            rel_path = tmp / "relations.json"
        else:
            rel_path = Path(rel_json_arg)

        with open(moc_path, encoding="utf-8") as fh:
            moc_data = json.load(fh)
        with open(rel_path, encoding="utf-8") as fh:
            rel_data = json.load(fh)
        return moc_data, rel_data


def build_mn_graph(moc_data, rel_data):
    nodes_by_id = {}
    children_by_parent = collections.defaultdict(list)
    top_roots_by_id = {}

    for raw in moc_data.get("nodes", []):
        nid = str(raw.get("noteid", "")).strip().upper()
        if not nid:
            continue
        parent = raw.get("parent")
        parent_str = str(parent).strip() if parent is not None else ""
        parent_id = parent_str.upper() if parent_str else None
        node = dict(raw)
        node["noteid"] = nid
        node["parent"] = parent_id
        nodes_by_id[nid] = node
        children_by_parent[parent_id].append(nid)

    for nid in children_by_parent.get(None, []):
        node = nodes_by_id[nid]
        if (node.get("title") or "").strip().lower() == "inbox":
            continue
        top_roots_by_id[nid] = node

    def subtree_ids(root_id):
        norm_root = str(root_id).strip().upper()
        visited = set()
        queue = collections.deque(children_by_parent.get(norm_root, []))
        while queue:
            cur = queue.popleft()
            if cur in visited or cur == norm_root:
                continue
            visited.add(cur)
            queue.extend(children_by_parent.get(cur, []))
        return visited

    edges = []
    for raw_edge in rel_data.get("relations", []):
        owner_id = str(
            raw_edge.get("owner_noteid")
            or (raw_edge.get("source") or {}).get("noteid")
            or ""
        ).upper()
        target_id = str((raw_edge.get("target") or {}).get("noteid") or "").upper()
        if not owner_id or not target_id:
            continue
        edges.append(
            {
                "edgeId": raw_edge.get("edgeId") or f"{owner_id}:{raw_edge.get('relation')}:{target_id}",
                "owner_noteid": owner_id,
                "target_noteid": target_id,
                "relation": raw_edge.get("relation") or "",
                "arrow": raw_edge.get("arrow") or "→",
                "qualifier": (raw_edge.get("qualifier") or "").strip(),
                "source_title": ((raw_edge.get("source") or {}).get("title") or "").strip(),
                "source_preview": ((raw_edge.get("source") or {}).get("preview") or "").strip(),
                "target_title": ((raw_edge.get("target") or {}).get("title") or "").strip(),
                "target_preview": ((raw_edge.get("target") or {}).get("preview") or "").strip(),
                "display": (raw_edge.get("display") or "").strip(),
                "is_conflict": (raw_edge.get("relation") or "").startswith("冲突"),
            }
        )

    return {
        "studySet": moc_data.get("studySet", ""),
        "nodes_by_id": nodes_by_id,
        "children_by_parent": children_by_parent,
        "top_roots_by_id": top_roots_by_id,
        "subtree_ids": subtree_ids,
        "edges": edges,
    }


def extract_body_structure(body):
    """Extract headings, top-entry MN UUIDs, and all cited MN UUIDs outside fences."""
    headings = []
    explicit_entry_uuids = []
    pre_h2_uuids = []
    cited_uuids = []
    seen_cited = set()
    seen_explicit = set()
    seen_pre_h2 = set()

    in_fence = False
    seen_first_h2 = False

    for line in body.splitlines():
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue

        line_uuids = [u.upper() for u in MN_LINK_RE.findall(line)]
        for uid in line_uuids:
            if uid not in seen_cited:
                seen_cited.add(uid)
                cited_uuids.append(uid)

        if in_fence:
            continue

        hm = HEADING_RE.match(line)
        if hm:
            level = len(hm.group(1))
            heading_text = hm.group(2).strip()
            headings.append({"level": level, "text": heading_text})
            if level == 2 and not seen_first_h2:
                seen_first_h2 = True

        is_entry_quote = line.lstrip().startswith(">") and (
            "marginnote" in line.lower() and "入口" in line
        )
        if is_entry_quote:
            for uid in line_uuids:
                if uid not in seen_explicit:
                    seen_explicit.add(uid)
                    explicit_entry_uuids.append(uid)
        elif not seen_first_h2 and not TASK_LINE_RE.match(line):
            for uid in line_uuids:
                if uid not in seen_pre_h2:
                    seen_pre_h2.add(uid)
                    pre_h2_uuids.append(uid)

    top_entry_uuids = list(explicit_entry_uuids)
    if seen_first_h2:
        for uid in pre_h2_uuids:
            if uid not in seen_explicit:
                seen_explicit.add(uid)
                top_entry_uuids.append(uid)

    return headings, top_entry_uuids, cited_uuids, bool(explicit_entry_uuids)


def scan_study_notes(vault, top_roots_by_id, tag_filter=None):
    study_dir = vault / "05_Study"
    if not study_dir.is_dir():
        return []

    norm_filter = normalize_tag(tag_filter).lower() if tag_filter else None
    studies = []

    for md_path in sorted(study_dir.glob("*.md")):
        text = md_path.read_text(encoding="utf-8", errors="replace")
        fm = parse_frontmatter(text)
        tags_norm = [normalize_tag(t) for t in fm["tags"] if normalize_tag(t)]
        tags_lower = [t.lower() for t in tags_norm]
        if norm_filter and norm_filter not in tags_lower:
            continue

        headings, top_entry_uuids, cited_uuids, has_legacy_entry = extract_body_structure(
            fm["body"]
        )
        subscribed_roots = []
        seen_subs = set()
        for uid in fm["mn_roots"] + top_entry_uuids:
            if uid not in seen_subs:
                seen_subs.add(uid)
                subscribed_roots.append(uid)
        has_explicit_entry = bool(fm["mn_roots"]) or has_legacy_entry

        h1_title = next((h["text"] for h in headings if h["level"] == 1), "")
        display_title = h1_title or (fm["aliases"][0] if fm["aliases"] else "") or md_path.stem

        studies.append(
            {
                "stem": md_path.stem,
                "rel_path": str(md_path.relative_to(vault)),
                "abs_path": str(md_path),
                "title": display_title,
                "status": fm["status"],
                "tags": tags_norm,
                "tags_lower": tags_lower,
                "project_tags": {t for t in tags_norm if t.lower().startswith("project/")},
                "aliases": fm["aliases"],
                "aliases_norm": [normalize_token(a) for a in fm["aliases"] if normalize_token(a)],
                "headings": headings,
                "subscribed_roots": subscribed_roots,
                "has_explicit_entry": has_explicit_entry,
                "cited_uuids": set(cited_uuids),
                "ignored_uuids": set(fm["mn_ignored"]),
                "ack_edges": set(fm["mn_ack_edges"]),
                "stored_cited_digest": fm["mn_cited_digest"],
                "projects": [],
            }
        )
    return studies


def extract_wikilink_targets(text):
    targets = []
    for raw in WIKILINK_RE.findall(text):
        target = raw.split("|", 1)[0].split("#", 1)[0].strip()
        if not target:
            continue
        targets.append(Path(target).name.lower())
    return targets


def scan_projects_and_link(vault, studies):
    project_dir = vault / "04_Project"
    if not project_dir.is_dir():
        return

    projects = []
    for md_path in sorted(project_dir.glob("*.md")):
        text = md_path.read_text(encoding="utf-8", errors="replace")
        fm = parse_frontmatter(text)
        tags_norm = [normalize_tag(t) for t in fm["tags"] if normalize_tag(t)]
        tags_lower = {t.lower() for t in tags_norm}
        aliases_norm_tags = [normalize_tag(a) for a in fm["aliases"] if normalize_tag(a)]

        proj_tags = {
            t.lower()
            for t in (tags_norm + aliases_norm_tags)
            if t.lower().startswith("project/")
        }
        name_match = PROJECT_NAME_RE.search(fm["body"])
        proj_name = name_match.group(1).strip() if name_match else ""
        wikilinks = set(extract_wikilink_targets(fm["body"]))

        projects.append(
            {
                "stem": md_path.stem,
                "name": proj_name,
                "label": f"{md_path.stem}（{proj_name}）" if proj_name else md_path.stem,
                "rel_path": str(md_path.relative_to(vault)),
                "is_active": "doing" in tags_lower,
                "project_tags": proj_tags,
                "wikilinks": wikilinks,
            }
        )

    for study in studies:
        study_keys = {study["stem"].lower()} | {
            a.strip().lower() for a in study["aliases"] if a.strip()
        }
        study_proj_tags = {t.lower() for t in study["project_tags"]}
        matched = []
        for proj in projects:
            via = []
            if study_keys & proj["wikilinks"]:
                via.append("wikilink")
            if study_proj_tags & proj["project_tags"]:
                via.append("tag")
            if via:
                matched.append(
                    {
                        "stem": proj["stem"],
                        "name": proj["name"],
                        "label": proj["label"],
                        "rel_path": proj["rel_path"],
                        "is_active": proj["is_active"],
                        "via": via,
                    }
                )
        study["projects"] = matched


def parse_roots_arg(roots_args):
    if roots_args is None:
        return None
    parsed = []
    seen = set()
    for item in roots_args:
        for piece in item.split(","):
            uid = piece.strip().upper()
            if uid and uid not in seen:
                seen.add(uid)
                parsed.append(uid)
    return parsed


def resolve_target_roots(target_roots, nodes_by_id, top_roots_by_id):
    """Resolve full 36-char UUIDs or unique >=6-char hex prefixes against MN indices."""
    if target_roots is None:
        return None, []
    resolved = []
    seen = set()
    missing = []
    for raw in target_roots:
        norm = str(raw).strip().upper()
        if not norm:
            continue
        if norm in nodes_by_id:
            uid = norm
        elif len(norm) >= 6:
            matches = [k for k in top_roots_by_id if k.startswith(norm)]
            if not matches:
                matches = [k for k in nodes_by_id if k.startswith(norm)]
            if len(matches) == 1:
                uid = matches[0]
            else:
                missing.append(norm)
                continue
        else:
            missing.append(norm)
            continue
        if uid not in seen:
            seen.add(uid)
            resolved.append(uid)
    return resolved, missing


def is_non_empty_card(node):
    return bool(
        (node.get("title") or "").strip()
        or (node.get("bodyPreview") or "").strip()
        or (node.get("bodyText") or "").strip()
    )


def card_label(node, nid):
    title = (node.get("title") or "").strip()
    preview = (node.get("bodyPreview") or "").strip()
    if title and preview and preview != title:
        return f"{title}：{preview[:70]}"
    return (title or preview or "(无标题)")[:80]


def compute_cited_digest(cited_uuids, watched_nodes, nodes_by_id, edges):
    """Compute a deterministic 12-char sha256 fingerprint of cited MN cards and internal edges."""
    cards_payload = []
    for uid in sorted(cited_uuids):
        node = nodes_by_id.get(uid)
        if not node:
            continue
        parts_payload = [
            [(p.get("kind") or ""), (p.get("text") or "").strip()]
            for p in (node.get("parts") or [])
            if (p.get("text") or "").strip()
        ]
        body = (node.get("bodyText") or "").strip() or (node.get("bodyPreview") or "").strip()
        cards_payload.append(
            [
                uid,
                (node.get("title") or "").strip(),
                body,
                parts_payload,
            ]
        )

    if not cards_payload:
        return ""

    internal_edges = sorted(
        {
            (
                edge["edgeId"],
                edge["owner_noteid"],
                edge["relation"],
                edge["target_noteid"],
                edge["qualifier"],
            )
            for edge in edges
            if (
                edge["owner_noteid"] in cited_uuids
                and edge["target_noteid"] in cited_uuids
                and (edge["owner_noteid"] in watched_nodes or edge["target_noteid"] in watched_nodes)
            )
        }
    )
    payload = json.dumps(
        {"cards": cards_payload, "edges": internal_edges},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def evaluate_sync(graph, studies, target_roots):
    nodes_by_id = graph["nodes_by_id"]
    top_roots_by_id = graph["top_roots_by_id"]
    subtree_ids_fn = graph["subtree_ids"]
    edges = graph["edges"]

    resolved_targets, missing_target_roots = resolve_target_roots(
        target_roots, nodes_by_id, top_roots_by_id
    )
    target_set = set(resolved_targets) if resolved_targets is not None else None
    matched_root_ids = set()

    tier1_items = []
    unbound_studies = []
    eligible_studies = []
    root_siblings = collections.defaultdict(list)

    for study in studies:
        subs = study["subscribed_roots"]
        if not subs:
            unbound_studies.append(study)
            continue

        # Skip study notes whose MN links belong entirely to another study set
        # unless they explicitly declare a MarginNote 入口 block.
        if (
            not study.get("has_explicit_entry")
            and not any(uid in nodes_by_id for uid in subs)
            and not any(uid in nodes_by_id for uid in study["cited_uuids"])
        ):
            continue

        eligible_studies.append(study)
        for rid in subs:
            root_siblings[rid].append(study)

    group_covered = {}
    for rid, sibs in root_siblings.items():
        if len(sibs) > 1:
            covered = set()
            for sib in sibs:
                covered.update(sib["cited_uuids"])
                covered.update(sib.get("ignored_uuids") or set())
            group_covered[rid] = covered

    for study in eligible_studies:
        subs = study["subscribed_roots"]

        if target_set is not None:
            active_subs = [r for r in subs if r in target_set]
            if not active_subs:
                continue
        else:
            active_subs = list(subs)

        matched_root_ids.update(active_subs)
        cited = study["cited_uuids"]
        ignored = study.get("ignored_uuids") or set()
        ack_edges = study.get("ack_edges") or set()
        stored_digest = study.get("stored_cited_digest") or ""

        shared_root_siblings = {}
        for rid in active_subs:
            sibs = root_siblings.get(rid) or []
            if len(sibs) > 1:
                shared_root_siblings[rid] = sorted(
                    s["stem"] for s in sibs if s is not study
                )

        watched_nodes = set(active_subs)
        new_cards = []
        seen_new_cards = set()
        for root_id in active_subs:
            desc = subtree_ids_fn(root_id)
            watched_nodes.update(desc)
            covered_by_group = group_covered.get(root_id)
            for nid in sorted(desc):
                if nid in cited or nid in ignored or nid in seen_new_cards:
                    continue
                if covered_by_group is not None and nid in covered_by_group:
                    continue
                node = nodes_by_id.get(nid)
                if not node or not is_non_empty_card(node):
                    continue
                seen_new_cards.add(nid)
                new_cards.append(
                    {
                        "noteid": nid,
                        "root_id": root_id,
                        "title": (node.get("title") or "").strip(),
                        "bodyPreview": (node.get("bodyPreview") or "").strip(),
                        "origin": (node.get("origin") or "").strip(),
                        "label": card_label(node, nid),
                    }
                )

        new_relations = []
        seen_edges = set()
        cited_conflicts = []
        seen_cited_conflicts = set()
        for edge in edges:
            owner_id = edge["owner_noteid"]
            target_id = edge["target_noteid"]
            if owner_id in watched_nodes and target_id not in cited:
                uncited_end = target_id
            elif target_id in watched_nodes and owner_id not in cited:
                uncited_end = owner_id
            else:
                if (
                    edge["is_conflict"]
                    and owner_id in cited
                    and target_id in cited
                    and (owner_id in watched_nodes or target_id in watched_nodes)
                    and edge["edgeId"] not in ack_edges
                ):
                    eid = edge["edgeId"]
                    if eid not in seen_cited_conflicts:
                        seen_cited_conflicts.add(eid)
                        cited_conflicts.append(edge)
                continue

            if uncited_end in ignored and not edge["is_conflict"]:
                continue

            eid = edge["edgeId"]
            if eid in seen_edges:
                continue
            seen_edges.add(eid)
            new_relations.append(edge)

        new_relations.sort(key=lambda e: (0 if e["is_conflict"] else 1, e["relation"], e["edgeId"]))
        cited_conflicts.sort(key=lambda e: (e["relation"], e["edgeId"]))

        broken_links = []
        for uid in sorted(cited):
            if uid not in nodes_by_id:
                broken_links.append(uid)

        live_digest = compute_cited_digest(cited, watched_nodes, nodes_by_id, edges)
        cited_content_changed = bool(stored_digest and live_digest and stored_digest != live_digest)
        unacked_cited_conflict = bool(cited_conflicts) and (
            not stored_digest or cited_content_changed
        )

        has_conflict = any(r["is_conflict"] for r in new_relations) or unacked_cited_conflict
        has_delta = bool(
            new_cards
            or new_relations
            or broken_links
            or cited_content_changed
            or unacked_cited_conflict
        )
        is_doing = "doing" in study["tags_lower"]
        has_active_project = any(p["is_active"] for p in study["projects"])

        if not has_delta:
            priority = "up-to-date"
        elif has_conflict or is_doing or has_active_project:
            priority = "P0"
        else:
            priority = "P1"

        subscribed_meta = [
            {
                "noteid": rid,
                "title": (nodes_by_id.get(rid) or {}).get("title", "") or "(缺失根)",
                "exists": rid in nodes_by_id,
            }
            for rid in active_subs
        ]

        tier1_items.append(
            {
                "study_stem": study["stem"],
                "rel_path": study["rel_path"],
                "title": study["title"],
                "status": study["status"],
                "tags": study["tags"],
                "is_doing": is_doing,
                "subscribed_roots": subscribed_meta,
                "shared_root_siblings": shared_root_siblings,
                "priority": priority,
                "has_conflict": has_conflict,
                "new_cards": new_cards,
                "new_relations": new_relations,
                "cited_conflicts": cited_conflicts,
                "cited_content_changed": cited_content_changed,
                "stored_cited_digest": stored_digest,
                "live_cited_digest": live_digest,
                "ignored_count": len(ignored),
                "broken_links": broken_links,
                "projects": study["projects"],
            }
        )

    priority_rank = {"P0": 0, "P1": 1, "up-to-date": 2}
    tier1_items.sort(
        key=lambda x: (
            priority_rank.get(x["priority"], 9),
            -len(x["new_cards"]),
            -len(x["new_relations"]),
            x["rel_path"],
        )
    )

    # Tier 2: soft candidate matching for unbound 05_Study notes
    if target_set is not None:
        candidate_roots = [
            nodes_by_id[rid]
            for rid in resolved_targets
            if rid in nodes_by_id and (nodes_by_id[rid].get("title") or "").strip().lower() != "inbox"
        ]
    else:
        candidate_roots = [
            top_roots_by_id[rid] for rid in sorted(top_roots_by_id)
        ]

    tier2_candidates = []
    for root in candidate_roots:
        rid = root["noteid"]
        rtitle = (root.get("title") or "").strip()
        tokens = root_title_tokens(rtitle)
        if not tokens:
            continue

        exact_matches = []
        weak_matches = []
        for study in unbound_studies:
            alias_hit = any(tok in study["aliases_norm"] for tok in tokens)
            if alias_hit:
                exact_matches.append((study, "alias"))
                continue

            heading_exact = False
            heading_sub = False
            for h in study["headings"]:
                h_vars = heading_variants(h["text"])
                for tok in tokens:
                    if tok in h_vars:
                        heading_exact = True
                        break
                    if len(tok) >= 2 and any(
                        (tok in hv or (len(hv) >= 2 and hv in tok))
                        for hv in h_vars
                    ):
                        heading_sub = True
                if heading_exact:
                    break
            if heading_exact:
                weak_matches.append((study, "heading_exact"))
            elif heading_sub:
                weak_matches.append((study, "heading_substring"))

        weak_matches.sort(
            key=lambda item: (
                0 if "doing" in item[0]["tags_lower"] else 1,
                0 if item[1] == "heading_exact" else 1,
                item[0]["rel_path"],
            )
        )
        selected = exact_matches + weak_matches[:3]
        if not selected:
            continue

        matched_root_ids.add(rid)
        desc_count = sum(
            1
            for nid in subtree_ids_fn(rid)
            if nid in nodes_by_id and is_non_empty_card(nodes_by_id[nid])
        )
        for study, reason in selected:
            match_type = (
                "候选匹配（未绑定 MN）"
                if reason == "alias"
                else "弱关联候选（未绑定 MN）"
            )
            tier2_candidates.append(
                {
                    "study_stem": study["stem"],
                    "rel_path": study["rel_path"],
                    "title": study["title"],
                    "status": study["status"],
                    "is_doing": "doing" in study["tags_lower"],
                    "match_type": match_type,
                    "reason": reason,
                    "root_id": rid,
                    "root_title": rtitle,
                    "root_card_count": desc_count,
                    "projects": study["projects"],
                }
            )

    tier2_candidates.sort(
        key=lambda x: (
            0 if x["reason"] == "alias" else 1,
            0 if x["is_doing"] else 1,
            x["rel_path"],
        )
    )

    # Project impact rollup (for Tier 1 with deltas, plus Tier 2 candidates)
    project_impacts = []
    seen_proj_pairs = set()
    for item in tier1_items:
        if item["priority"] == "up-to-date":
            continue
        for proj in item["projects"]:
            pair = (proj["rel_path"], item["rel_path"])
            if pair in seen_proj_pairs:
                continue
            seen_proj_pairs.add(pair)
            project_impacts.append(
                {
                    "project_stem": proj["stem"],
                    "project_label": proj["label"],
                    "project_rel_path": proj["rel_path"],
                    "project_active": proj["is_active"],
                    "study_stem": item["study_stem"],
                    "study_title": item["title"],
                    "study_rel_path": item["rel_path"],
                    "via": proj["via"],
                    "priority": item["priority"],
                    "new_cards_count": len(item["new_cards"]),
                    "new_relations_count": len(item["new_relations"]),
                }
            )

    for cand in tier2_candidates:
        for proj in cand["projects"]:
            pair = (proj["rel_path"], cand["rel_path"])
            if pair in seen_proj_pairs:
                continue
            seen_proj_pairs.add(pair)
            project_impacts.append(
                {
                    "project_stem": proj["stem"],
                    "project_label": proj["label"],
                    "project_rel_path": proj["rel_path"],
                    "project_active": proj["is_active"],
                    "study_stem": cand["study_stem"],
                    "study_title": cand["title"],
                    "study_rel_path": cand["rel_path"],
                    "via": proj["via"],
                    "priority": "候选",
                    "new_cards_count": cand["root_card_count"],
                    "new_relations_count": 0,
                }
            )

    # P2 Unmounted roots
    def build_unmounted_entry(rid, node):
        desc_count = sum(
            1
            for nid in subtree_ids_fn(rid)
            if nid in nodes_by_id and is_non_empty_card(nodes_by_id[nid])
        )
        return {
            "noteid": rid,
            "title": (node.get("title") or "").strip() or "(无标题)",
            "role": node.get("role") or "",
            "subtreeCount": desc_count,
            "hasContracts": bool(node.get("topicContracts")),
            "hashtags": node.get("hashtags") or [],
        }

    unmounted_roots = []
    if target_set is not None:
        for rid in resolved_targets:
            if rid not in nodes_by_id:
                continue
            node = nodes_by_id[rid]
            if (node.get("title") or "").strip().lower() == "inbox":
                continue
            if rid not in matched_root_ids:
                unmounted_roots.append(build_unmounted_entry(rid, node))
    else:
        for rid, node in sorted(top_roots_by_id.items()):
            if rid not in matched_root_ids:
                unmounted_roots.append(build_unmounted_entry(rid, node))

    unmounted_roots.sort(key=lambda r: (-r["subtreeCount"], r["title"], r["noteid"]))

    # Shared-root group summary (for roots bound by >1 scanned 05_Study topic)
    shared_root_groups = []
    for rid in sorted(root_siblings):
        sibs = root_siblings[rid]
        if len(sibs) <= 1 or rid not in matched_root_ids:
            continue
        covered = group_covered[rid]
        group_new_cards = []
        for nid in sorted(subtree_ids_fn(rid)):
            if nid in covered:
                continue
            node = nodes_by_id.get(nid)
            if not node or not is_non_empty_card(node):
                continue
            group_new_cards.append(
                {
                    "noteid": nid,
                    "root_id": rid,
                    "title": (node.get("title") or "").strip(),
                    "bodyPreview": (node.get("bodyPreview") or "").strip(),
                    "origin": (node.get("origin") or "").strip(),
                    "label": card_label(node, nid),
                }
            )
        shared_root_groups.append(
            {
                "root_id": rid,
                "root_title": (nodes_by_id.get(rid) or {}).get("title", "") or "(缺失根)",
                "siblings": sorted(s["stem"] for s in sibs),
                "covered_count": len(covered),
                "new_cards": group_new_cards,
                "new_cards_count": len(group_new_cards),
            }
        )

    return {
        "mode": "incremental" if target_set is not None else "patrol",
        "target_roots": resolved_targets,
        "missing_target_roots": missing_target_roots,
        "tier1": tier1_items,
        "shared_root_groups": shared_root_groups,
        "tier2": tier2_candidates,
        "project_impacts": project_impacts,
        "unmounted_roots": unmounted_roots,
    }


def _tier1_has_actionable_delta(item):
    return bool(
        item.get("new_cards")
        or item.get("broken_links")
        or item.get("cited_content_changed")
        or item.get("has_conflict")
    )


def render_compact_markdown(report, vault, study_set, tag_filter, only_new_cards=False):
    mode_txt = (
        f"增量({len(report['target_roots'])}根)"
        if report["mode"] == "incremental"
        else "全库巡检"
    )
    tag_txt = f"｜tag:{tag_filter}" if tag_filter else ""
    filter_txt = "｜only-new-cards" if only_new_cards else ""
    lines = [
        f"## OB-MN 同步巡检（compact｜{study_set}｜{mode_txt}{tag_txt}{filter_txt}）",
        "",
    ]
    if report["missing_target_roots"]:
        lines.append(
            "- 警告：未找到指定根 " + ", ".join(f"`{r}`" for r in report["missing_target_roots"])
        )

    shared_groups_with_new = [
        g for g in (report.get("shared_root_groups") or []) if g.get("new_cards_count", 0) > 0
    ]
    shared_new_root_ids = {g["root_id"] for g in shared_groups_with_new}

    all_t1 = report["tier1"]
    shown_t1 = []
    shared_only_cnt = 0
    hidden_cnt = 0
    for item in all_t1:
        unshared_cards = [
            c for c in item["new_cards"] if c["root_id"] not in shared_new_root_ids
        ]
        shared_cards = [
            c for c in item["new_cards"] if c["root_id"] in shared_new_root_ids
        ]
        if only_new_cards:
            has_local_delta = bool(
                unshared_cards
                or item.get("broken_links")
                or item.get("cited_content_changed")
                or item.get("has_conflict")
            )
        else:
            has_local_delta = bool(
                unshared_cards
                or item.get("new_relations")
                or item.get("broken_links")
                or item.get("cited_content_changed")
                or item.get("has_conflict")
            )
        if has_local_delta:
            shown_t1.append((item, unshared_cards, shared_cards))
        elif shared_cards:
            shared_only_cnt += 1
        else:
            hidden_cnt += 1

    lines.append(f"### 一级硬绑定课题（展示 {len(shown_t1)}/{len(all_t1)} 篇）")
    if not shown_t1:
        if shared_groups_with_new:
            lines.append("- 无单篇独立新卡/冲突/断链（共享根未入稿新卡见下方去重汇总）。")
        else:
            lines.append("- 无待处理新卡/冲突/断链。")
    else:
        for item, unshared_cards, shared_cards in shown_t1:
            parts = []
            if unshared_cards:
                parts.append(f"+{len(unshared_cards)}卡")
            if shared_cards:
                shared_rids = sorted({c["root_id"][:8] for c in shared_cards})
                parts.append(f"共享根({','.join(shared_rids)})见下")
            if item["new_relations"]:
                parts.append(f"+{len(item['new_relations'])}边")
            if item.get("has_conflict"):
                parts.append("**含冲突**")
            if item["broken_links"]:
                parts.append(f"断链{len(item['broken_links'])}")
            if item.get("cited_content_changed"):
                parts.append(
                    f"指纹变动({item['stored_cited_digest']}→{item['live_cited_digest']})"
                )
            elif item.get("live_cited_digest"):
                parts.append(f"digest:`{item['live_cited_digest']}`")
            proj_txt = (
                "｜proj:" + ",".join(p["stem"] for p in item["projects"])
                if item["projects"]
                else ""
            )
            st = item.get("status") or "-"
            lines.append(
                f"- [{item['priority']}] `{item['study_stem']}`({st}) **{item['title']}**｜{' '.join(parts)}{proj_txt}"
            )
    if shared_only_cnt:
        lines.append(
            f"- （另有 {shared_only_cnt} 篇仅含同根共享新卡，已聚合至下方「同根共享课题组」）"
        )
    if hidden_cnt:
        reason = "无新卡/冲突/断链" if only_new_cards else "已同步"
        lines.append(f"- （其余 {hidden_cnt} 篇{reason}，已省略）")

    if shared_groups_with_new:
        lines.append("")
        lines.append(
            f"### 同根共享课题组（{len(shared_groups_with_new)} 组，去重汇总）"
        )
        for grp in shared_groups_with_new:
            sibs_txt = "、".join(f"`{s}`" for s in grp["siblings"])
            lines.append(
                f"- 共享根 **{grp['root_title']}**(`{grp['root_id'][:8]}`)｜同根课题：{sibs_txt}｜组内未入稿 +{grp['new_cards_count']}卡"
            )
            for c in grp["new_cards"][:10]:
                origin = f" [{c['origin']}]" if c["origin"] else ""
                lines.append(f"  - `{c['noteid'][:8]}` {c['label']}{origin}")
            if len(grp["new_cards"]) > 10:
                lines.append(
                    f"  - ... 其余 {len(grp['new_cards']) - 10} 张见 `--json-out`"
                )

    if report["tier2"]:
        lines.append("")
        lines.append(f"### 未绑定候选（{len(report['tier2'])}）")
        for cand in report["tier2"]:
            lines.append(
                f"- `{cand['study_stem']}`({cand.get('status') or '-'}) {cand['title']} ↔ {cand['root_title']}(`{cand['root_id'][:8]}`, {cand['root_card_count']}卡)"
            )

    lines.append("")
    lines.append(f"- P2 未挂载顶层根：{len(report['unmounted_roots'])} 个")
    return "\n".join(lines) + "\n"


def render_markdown(
    report,
    vault,
    study_set,
    tag_filter,
    source_info=None,
    compact=False,
    only_new_cards=False,
):
    if compact:
        return render_compact_markdown(
            report,
            vault,
            study_set,
            tag_filter,
            only_new_cards=only_new_cards,
        )
    lines = [
        f"## Obsidian 影响面检查（只读｜{study_set}）",
        "",
        f"- Vault：`{vault}`",
        f"- 模式：{'增量检查（--roots ' + ', '.join(report['target_roots']) + '）' if report['mode'] == 'incremental' else '全库巡检'}",
    ]
    if source_info and source_info.get("mode") == "live-bridge":
        lines.append(f"- 数据源：MarginNote 实时数据（`{study_set}`）")
    if tag_filter:
        lines.append(f"- 课题标签过滤：`{tag_filter}`")
    if only_new_cards:
        lines.append("- 过滤：`--only-new-cards`（仅显示含新卡/冲突/断链/指纹变动的课题）")
    if report["missing_target_roots"]:
        lines.append(
            f"- 警告：以下指定根 UUID 未出现在 `{study_set}` 索引中："
            + ", ".join(f"`{r}`" for r in report["missing_target_roots"])
        )
    lines.append("")

    # Project impacts rollup
    lines.append("### 受影响项目汇总")
    if report["project_impacts"]:
        for p in report["project_impacts"]:
            status = "doing" if p["project_active"] else "非doing"
            via = "+".join(p["via"])
            lines.append(
                f"- [{p['priority']}] 受影响项目：{p['project_label']}（`{status}`，via `{via}`）"
                f" ← 依赖课题 {p['study_stem']}（{p['study_title']}，+{p['new_cards_count']} 卡 / +{p['new_relations_count']} 关系）"
            )
    else:
        lines.append("- 暂无直接受影响的 `04_Project` 项目。")
    lines.append("")

    # Tier 1
    shared_groups_with_new = [
        g for g in (report.get("shared_root_groups") or []) if g.get("new_cards_count", 0) > 0
    ]
    shared_new_root_ids = {g["root_id"] for g in shared_groups_with_new}

    lines.append("### 一级硬绑定课题（含 MarginNote 入口）")
    tier1_display = (
        [item for item in report["tier1"] if _tier1_has_actionable_delta(item)]
        if only_new_cards
        else report["tier1"]
    )
    if not tier1_display:
        lines.append("- 未命中符合条件的已绑定 MarginNote 入口课题。")
    else:
        for item in tier1_display:
            roots_desc = "、".join(f"{r['title']}(`{r['noteid'][:8]}`)" for r in item["subscribed_roots"])
            shared_map = item.get("shared_root_siblings") or {}
            shared_stems = sorted({s for lst in shared_map.values() for s in lst})
            shared_desc = (
                "；同根共享：" + "、".join(f"`{s}`" for s in shared_stems)
                if shared_stems
                else ""
            )
            proj_desc = (
                "；关联项目：" + "、".join(p["label"] for p in item["projects"])
                if item["projects"]
                else ""
            )
            status_badge = f" `{item['status']}`" if item.get("status") else ""
            lines.append(
                f"- **[{item['priority']}]**{status_badge} `{item['rel_path']}` · **{item['title']}**"
                f"（订阅根：{roots_desc}{shared_desc}{proj_desc}）"
            )
            if item["priority"] == "up-to-date":
                lines.append("  - 已同步：无新增卡片、无新增关系、无失效链接。")
                continue
            unshared_new_cards = [
                c for c in item["new_cards"] if c["root_id"] not in shared_new_root_ids
            ]
            shared_new_cards = [
                c for c in item["new_cards"] if c["root_id"] in shared_new_root_ids
            ]
            if unshared_new_cards:
                lines.append(f"  - 新增未入稿卡片（{len(unshared_new_cards)}）：")
                for c in unshared_new_cards[:10]:
                    origin = f" [{c['origin']}]" if c["origin"] else ""
                    lines.append(f"    - `{c['noteid'][:8]}` {c['label']}{origin}")
                if len(unshared_new_cards) > 10:
                    lines.append(f"    - ... 其余 {len(unshared_new_cards) - 10} 张见 `--json-out`")
            if shared_new_cards:
                lines.append(
                    f"  - 同根共享未入稿卡片（{len(shared_new_cards)}）：已聚合至下方「同根共享课题组」去重展示。"
                )
            if item["new_relations"]:
                lines.append(f"  - 新增未入稿关系（{len(item['new_relations'])}）：")
                for rel in item["new_relations"][:10]:
                    flag = "**[冲突优先]** " if rel["is_conflict"] else ""
                    src = (
                        rel["source_title"]
                        or rel["source_preview"][:30]
                        or rel["owner_noteid"][:8]
                    )
                    tgt = (
                        rel["target_title"]
                        or rel["target_preview"][:30]
                        or rel["display"]
                        or rel["target_noteid"][:8]
                    )
                    lines.append(
                        f"    - {flag}`{rel['relation']}`：{src} {rel['arrow']} {tgt}"
                    )
                if len(item["new_relations"]) > 10:
                    lines.append(f"    - ... 其余 {len(item['new_relations']) - 10} 条见 `--json-out`")
            if item["broken_links"]:
                lines.append(
                    f"  - 失效引用（{len(item['broken_links'])}）："
                    + ", ".join(f"`{u}`" for u in item["broken_links"])
                )
            if item.get("cited_content_changed"):
                lines.append(
                    f"  - 已入稿卡片原地修订或已引卡间关系变更：`mn_cited_digest` "
                    f"`{item['stored_cited_digest']}` → `{item['live_cited_digest']}`（请核对受影响段落与脚注）"
                )
            if item.get("cited_conflicts") and (
                not item.get("stored_cited_digest") or item.get("cited_content_changed")
            ):
                lines.append(
                    f"  - 已入稿卡片间冲突关系（{len(item['cited_conflicts'])}，确认正文已处理可刷新 `mn_cited_digest` 或写入 `mn_ack_edges`）："
                )
                for rel in item["cited_conflicts"][:10]:
                    src = (
                        rel["source_title"]
                        or rel["source_preview"][:30]
                        or rel["owner_noteid"][:8]
                    )
                    tgt = (
                        rel["target_title"]
                        or rel["target_preview"][:30]
                        or rel["display"]
                        or rel["target_noteid"][:8]
                    )
                    lines.append(
                        f"    - **[冲突优先]** `{rel['relation']}`：{src} {rel['arrow']} {tgt}（`{rel['edgeId']}`）"
                    )
            if item["priority"] != "up-to-date" and item.get("live_cited_digest"):
                lines.append(
                    f"  - 当前引用指纹（供增量更新写回 `mn_cited_digest`）：`{item['live_cited_digest']}`"
                )
    lines.append("")

    if shared_groups_with_new:
        lines.append("### 同根共享课题组（去重汇总）")
        for grp in shared_groups_with_new:
            sibs_txt = "、".join(f"`{s}`" for s in grp["siblings"])
            lines.append(
                f"- 共享根 **{grp['root_title']}**（`{grp['root_id']}`）｜同根课题：{sibs_txt}｜组内未入稿卡片（{grp['new_cards_count']}）："
            )
            for c in grp["new_cards"][:10]:
                origin = f" [{c['origin']}]" if c["origin"] else ""
                lines.append(f"  - `{c['noteid'][:8]}` {c['label']}{origin}")
            if len(grp["new_cards"]) > 10:
                lines.append(f"  - ... 其余 {len(grp['new_cards']) - 10} 张见 `--json-out`")
        lines.append("")

    # Tier 2
    lines.append("### 二级未绑定候选课题（可首次合入并转正绑定）")
    if not report["tier2"]:
        lines.append("- 暂无未绑定候选匹配。")
    else:
        for cand in report["tier2"]:
            proj_desc = (
                "；关联项目：" + "、".join(p["label"] for p in cand["projects"])
                if cand["projects"]
                else ""
            )
            doing_tag = " `doing`" if cand["is_doing"] else ""
            status_tag = f" `{cand['status']}`" if cand.get("status") else ""
            lines.append(
                f"- **{cand['match_type']}**{doing_tag}{status_tag} `{cand['rel_path']}` · **{cand['title']}**"
                f" ↔ MN 根「{cand['root_title']}」（`{cand['root_id']}`，子树 {cand['root_card_count']} 卡{proj_desc}）"
            )
    lines.append("")

    # P2
    lines.append("### P2 纯知识储备增长（未挂载 OB 课题/项目）")
    if report["mode"] == "incremental":
        if report["unmounted_roots"]:
            for r in report["unmounted_roots"]:
                lines.append(
                    f"- 「{r['title']}」（`{r['noteid'][:8]}`）：纯知识储备增长（暂未挂载 OB 课题/项目，无需处理）"
                )
        else:
            lines.append("- 无（本次变动根均已命中上述 OB 课题或候选）。")
    else:
        lines.append(
            f"- 共 {len(report['unmounted_roots'])} 个 MN 顶层根暂未挂载任何 OB 课题（静默储备，不打扰 OB）。"
        )

    return "\n".join(lines) + "\n"


def main(argv=None):
    configure_utf8_stdio()
    ap = argparse.ArgumentParser(description="MarginNote -> Obsidian 知识树增量影响面只读检查（实时数据源）")
    ap.add_argument("--vault", help="Obsidian vault 根目录路径")
    ap.add_argument("--moc-json", help="同一次在线会话中刚生成的 moc-index.json 路径（可选）")
    ap.add_argument("--rel-json", help="同一次在线会话中刚生成的 relations.json 路径（可选）")
    ap.add_argument("--study-set", default="知识树", help="MarginNote 学习集名称（默认：知识树）")
    ap.add_argument("--roots", nargs="*", help="本次变动的 MN 顶层根 UUID（空格或逗号分隔）")
    ap.add_argument("--all", action="store_true", help="显式指定全库巡检模式（默认未传 --roots 即全库巡检）")
    ap.add_argument("--tag", help="按 Obsidian 05_Study frontmatter 标签过滤（如 doing）")
    ap.add_argument("--compact", action="store_true", help="输出高密度单行摘要，显著降低 token 消耗")
    ap.add_argument(
        "--only-new-cards",
        action="store_true",
        help="仅展示存在未入稿新卡、冲突、断链或引用指纹变动的课题",
    )
    ap.add_argument("--json-out", help="将结构化结果写入 JSON 文件")
    args = ap.parse_args(argv)

    vault = resolve_vault(args.vault)
    moc_path, rel_path, source_info = resolve_data_source(
        args.moc_json,
        args.rel_json,
    )
    moc_data, rel_data = load_indices(moc_path, rel_path, args.study_set)

    graph = build_mn_graph(moc_data, rel_data)
    studies = scan_study_notes(vault, graph["top_roots_by_id"], tag_filter=args.tag)
    scan_projects_and_link(vault, studies)

    target_roots = None if args.all and not args.roots else parse_roots_arg(args.roots)
    report = evaluate_sync(graph, studies, target_roots)

    if args.json_out:
        out_path = Path(args.json_out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        json_payload = dict(report)
        json_payload["data_source"] = source_info
        out_path.write_text(json.dumps(json_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    sys.stdout.write(
        render_markdown(
            report,
            vault,
            graph["studySet"] or args.study_set,
            args.tag,
            source_info=source_info,
            compact=args.compact,
            only_new_cards=args.only_new_cards,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
