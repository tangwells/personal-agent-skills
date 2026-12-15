#!/usr/bin/env python3
"""Deterministically convert a finalized HTML review reply + draft into minimal MN IR."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

CONTROL_FLAG_KEYS = (
    "reviewDeckId",
    "skipReviewDeck",
    "inboxNoteId",
    "skipInbox",
    "markSourceOrange",
)

REVISION_HEADING = "## 评审回执（需 AI 修订并重新生成 HTML）"
FINALIZED_HEADING = "## 评审回执（定稿，可直接校验写入）"
BLOCKER_HEADING = "### 阻塞项决议"

SOURCE_HEADER_RE = re.compile(r"^- \*\*来源卡\*\*：\s*(.+?)\s*$", re.MULTILINE)
KEEP_LINE_RE = re.compile(r"^\s*-\s*保留：(.*?)\s*$", re.MULTILINE)
TREE_ONLY_LINE_RE = re.compile(r"^\s*-\s*仅入知识树（不同步复习卡组）：(.*?)\s*$", re.MULTILINE)
EDITED_BLOCK_RE = re.compile(
    r"^### 候选\s+([^\s（(]+)\s*（人工定稿）\s*\n(.*?)(?=^### 候选\s+|\Z)",
    re.MULTILINE | re.DOTALL,
)
FIELD_FENCE_RE = re.compile(
    r"^(question|body):\s*\n```[^\n]*\n(.*?)\n```(?:\s*$|\n)",
    re.MULTILINE | re.DOTALL,
)
BLOCKER_LINE_RE = re.compile(r"^- \*\*([^*（(]+?)（[^）)]*）\*\*：\s*(.+?)\s*$")


def clean_note_id(raw: str) -> str:
    cleaned = str(raw or "").strip()
    if cleaned.startswith("marginnote4app://note/"):
        cleaned = cleaned[len("marginnote4app://note/") :]
    return re.split(r"[?#/]", cleaned, maxsplit=1)[0].strip()


def _emit_and_exit(payload: dict[str, Any], code: int) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    sys.exit(code)


def _normalize_draft(draft: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    flags: dict[str, Any] = {}
    for k in CONTROL_FLAG_KEYS:
        if k in draft and draft[k] is not None:
            flags[k] = draft[k]

    raw_groups = draft.get("groups")
    if not isinstance(raw_groups, list):
        raw_groups = [
            {
                "sourceNoteId": draft.get("sourceNoteId", ""),
                "groupLabel": draft.get("groupLabel") or draft.get("title") or "当前材料",
                "cards": draft.get("cards", []),
            }
        ]

    groups: list[dict[str, Any]] = []
    for g_idx, g in enumerate(raw_groups):
        if not isinstance(g, dict):
            _emit_and_exit({"ok": False, "mode": "error", "message": f"draft group[{g_idx}] must be an object"}, 2)
        nid = clean_note_id(g.get("sourceNoteId", ""))
        label = str(g.get("groupLabel") or f"来源卡 {g_idx + 1}").strip()
        raw_cards = g.get("cards") or []
        cards_by_id: dict[str, dict[str, Any]] = {}
        ordered_cards: list[dict[str, Any]] = []
        for c_idx, c in enumerate(raw_cards):
            if not isinstance(c, dict):
                _emit_and_exit(
                    {"ok": False, "mode": "error", "message": f"draft group[{g_idx}] card[{c_idx}] must be an object"},
                    2,
                )
            cid = str(c.get("id") or chr(ord("A") + c_idx)).strip()
            card_copy = dict(c)
            card_copy["id"] = cid
            cards_by_id[cid] = card_copy
            ordered_cards.append(card_copy)
        groups.append(
            {
                "sourceNoteId": nid,
                "groupLabel": label,
                "cards": ordered_cards,
                "cardsById": cards_by_id,
            }
        )
    return groups, flags


def _build_ir_card(
    card: dict[str, Any],
    override: dict[str, str] | None = None,
    skip_review_deck: bool | None = None,
) -> dict[str, Any]:
    ov = override or {}
    body = str(ov["body"] if "body" in ov else (card.get("body") or "")).strip()
    ctype = str(card.get("type") or "").strip().lower()
    raw_q = ov["question"] if "question" in ov else card.get("question")
    question = str(raw_q).strip() if isinstance(raw_q, str) and raw_q.strip() else ""

    out: dict[str, Any] = {"body": body}
    if ctype != "cloze" and question:
        out["question"] = question

    img_ids = card.get("imageNoteIds")
    if isinstance(img_ids, list) and img_ids:
        out["imageNoteIds"] = [clean_note_id(x) for x in img_ids if clean_note_id(x)]
        if not out["imageNoteIds"]:
            out.pop("imageNoteIds", None)

    effective_skip = bool(card.get("skipReviewDeck", False)) if skip_review_deck is None else bool(skip_review_deck)
    if effective_skip:
        out["skipReviewDeck"] = True
    return out


def _apply_blocker_resolutions(blocker_section: str, flags: dict[str, Any]) -> tuple[list[dict[str, str]], dict[str, Any]]:
    resolutions: list[dict[str, str]] = []
    for raw_line in blocker_section.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = BLOCKER_LINE_RE.match(line)
        if not m:
            continue
        bid = m.group(1).strip()
        choice = m.group(2).strip()
        resolutions.append({"id": bid, "choice": choice})
        if "--skip-review-deck" in choice:
            flags["skipReviewDeck"] = True
        if "--skip-inbox" in choice:
            flags["skipInbox"] = True
        if "--skip-mark-orange" in choice:
            flags["markSourceOrange"] = False
        if (
            choice.startswith("暂停写入")
            or "由我手动补充" in choice
            or "我稍后在回复中提供" in choice
            or "复制相邻卡完整元数据评论" in choice
        ):
            _emit_and_exit(
                {
                    "ok": False,
                    "mode": "blocked_resolution",
                    "blockerResolutions": resolutions,
                    "message": "Blocker resolution requires manual handling or pause before writing.",
                },
                10,
            )
    return resolutions, flags


def _match_draft_group(
    header_token: str,
    groups: list[dict[str, Any]],
    section_count: int,
) -> dict[str, Any]:
    token = header_token.strip().strip("`").strip()
    cleaned_token = clean_note_id(token)
    for g in groups:
        if g["sourceNoteId"] and (g["sourceNoteId"] == cleaned_token or g["sourceNoteId"] == token):
            return g
    for g in groups:
        if g["groupLabel"] and g["groupLabel"] == token:
            return g
    if len(groups) == 1 and section_count == 1:
        return groups[0]
    _emit_and_exit(
        {"ok": False, "mode": "error", "message": f"Cannot match reply 来源卡 '{token}' to any draft group"},
        2,
    )
    raise AssertionError("unreachable")


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert HTML review reply + draft into minimal MN IR.")
    parser.add_argument("--draft", required=True, help="Path to review-draft.json")
    reply_grp = parser.add_mutually_exclusive_group(required=True)
    reply_grp.add_argument("--reply", help="Path to review-reply.md")
    reply_grp.add_argument("--reply-text", help="Raw reply string")
    parser.add_argument("--out", required=True, help="Output path for cards.json")
    args = parser.parse_args()

    draft = json.loads(Path(args.draft).read_text(encoding="utf-8"))
    reply_text = (
        Path(args.reply).read_text(encoding="utf-8") if args.reply else str(args.reply_text or "")
    ).replace("\r\n", "\n")

    stripped_reply = reply_text.strip()
    if (
        stripped_reply.startswith(REVISION_HEADING)
        or "\n  - 需 AI 改写：" in reply_text
        or "要求从覆盖项补卡：" in reply_text
    ):
        _emit_and_exit(
            {
                "ok": False,
                "mode": "needs_revision",
                "message": "Reply requests AI revision; update review-draft.json and re-render HTML.",
            },
            10,
        )

    groups, flags = _normalize_draft(draft)
    kept_groups: list[dict[str, Any]] = []
    edited_ids: list[str] = []
    blocker_resolutions: list[dict[str, str]] = []

    if stripped_reply == "采用默认":
        mode = "default"
        for g in groups:
            if not g["sourceNoteId"]:
                _emit_and_exit({"ok": False, "mode": "error", "message": "Draft group is missing sourceNoteId"}, 2)
            cards_out = [_build_ir_card(c) for c in g["cards"] if bool(c.get("recommended", True))]
            if cards_out:
                kept_groups.append({"sourceNoteId": g["sourceNoteId"], "cards": cards_out})
    elif stripped_reply.startswith(FINALIZED_HEADING):
        mode = "finalized"
        body_part = reply_text
        if BLOCKER_HEADING in reply_text:
            body_part, blocker_part = reply_text.split(BLOCKER_HEADING, 1)
            blocker_resolutions, flags = _apply_blocker_resolutions(blocker_part, flags)

        matches = list(SOURCE_HEADER_RE.finditer(body_part))
        if not matches:
            _emit_and_exit(
                {"ok": False, "mode": "error", "message": "Finalized reply contains no '- **来源卡**：' section"},
                2,
            )

        for idx, m in enumerate(matches):
            sec_start = m.end()
            sec_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body_part)
            sec_text = body_part[sec_start:sec_end]
            draft_grp = _match_draft_group(m.group(1), groups, len(matches))
            if not draft_grp["sourceNoteId"]:
                _emit_and_exit({"ok": False, "mode": "error", "message": "Draft group is missing sourceNoteId"}, 2)

            keep_m = KEEP_LINE_RE.search(sec_text)
            if not keep_m:
                _emit_and_exit(
                    {
                        "ok": False,
                        "mode": "error",
                        "message": f"Missing '- 保留：' line for 来源卡 '{draft_grp['sourceNoteId']}'",
                    },
                    2,
                )
            keep_raw = keep_m.group(1).strip()
            if not keep_raw or keep_raw == "无":
                kept_ids: list[str] = []
            else:
                kept_ids = [tok.strip() for tok in re.split(r"[,，]", keep_raw) if tok.strip()]

            tree_only_ids: set[str] = set()
            tree_m = TREE_ONLY_LINE_RE.search(sec_text)
            if tree_m:
                tree_raw = tree_m.group(1).strip()
                if tree_raw and tree_raw != "无":
                    tree_only_ids = {tok.strip() for tok in re.split(r"[,，]", tree_raw) if tok.strip()}

            overrides: dict[str, dict[str, str]] = {}
            for em in EDITED_BLOCK_RE.finditer(sec_text):
                cid = em.group(1).strip()
                block_body = em.group(2)
                ov: dict[str, str] = {}
                for fm in FIELD_FENCE_RE.finditer(block_body):
                    ov[fm.group(1)] = fm.group(2)
                if ov:
                    overrides[cid] = ov
                    edited_ids.append(cid)

            cards_out = []
            for cid in kept_ids:
                if cid not in draft_grp["cardsById"]:
                    _emit_and_exit(
                        {
                            "ok": False,
                            "mode": "error",
                            "message": f"Kept card ID '{cid}' not found in draft group '{draft_grp['sourceNoteId']}'",
                        },
                        2,
                    )
                cards_out.append(
                    _build_ir_card(
                        draft_grp["cardsById"][cid],
                        overrides.get(cid),
                        skip_review_deck=(cid in tree_only_ids) if tree_m else None,
                    )
                )

            if cards_out:
                kept_groups.append({"sourceNoteId": draft_grp["sourceNoteId"], "cards": cards_out})
    else:
        _emit_and_exit(
            {
                "ok": False,
                "mode": "unrecognized",
                "message": "Reply is not a recognized HTML review receipt or '采用默认'.",
            },
            2,
        )

    total_kept = sum(len(g["cards"]) for g in kept_groups)
    if total_kept == 0:
        _emit_and_exit(
            {"ok": False, "mode": "empty", "message": "No cards kept; nothing to write."},
            3,
        )

    if len(kept_groups) == 1:
        ir_obj: dict[str, Any] = {
            "sourceNoteId": kept_groups[0]["sourceNoteId"],
            "cards": kept_groups[0]["cards"],
        }
    else:
        ir_obj = {"groups": kept_groups}

    for k, v in flags.items():
        ir_obj[k] = v

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(ir_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    total_tree_only = sum(
        1 for g in kept_groups for c in g["cards"] if bool(c.get("skipReviewDeck", False))
    )
    _emit_and_exit(
        {
            "ok": True,
            "mode": mode,
            "out": str(out_path),
            "groupCount": len(kept_groups),
            "keptCount": total_kept,
            "treeOnlyCount": total_tree_only,
            "editedIds": edited_ids,
            "blockerResolutions": blocker_resolutions,
            "controlFlags": flags,
        },
        0,
    )


if __name__ == "__main__":
    main()
