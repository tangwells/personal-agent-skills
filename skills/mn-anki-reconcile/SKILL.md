---
name: mn-anki-reconcile
description: Reconcile selected MarginNote review decks with Anki mirrors by stable GUID, remove approved stale Anki notes, and incrementally import missing text/Markdown and excerpt_image MN cards into Anki while keeping the local MarginNote3New template unchanged. Use for MN/Anki 复习卡组对账、清理过期 Anki 笔记，或补导缺失 MN 卡到 Anki。
disable-model-invocation: true
---

# MN ↔ Anki Reconcile & Incremental Sync

Reconcile only the deck pairs the user names, and mutate Anki only after explicit approval of the exact dry-run plan. Identity, field-routing, fail-closed media, and template-hash rules live in [references/reconciliation-rules.md](references/reconciliation-rules.md); read it before diagnosing unexpected classifications or sync skips.

## 1. Preconditions

1. Verify `mn-bridge` connection per `mn-bridge` (`/guide`, `/capabilities`, `/status` authorized).
2. Verify AnkiConnect is reachable at `http://127.0.0.1:8765`.
3. Fix explicit deck mappings (same title on both sides unless renamed with `MN=Anki`).

**Done when**: Both endpoints respond and the exact deck mapping list is settled.

## 2. Dry-run reconcile (read-only)

Pass a writable `--output-dir` outside the skill folder so snapshots and plans never pollute the skill directory:

```bash
python3 ~/.gemini/config/skills/mn-anki-reconcile/scripts/reconcile.py \
  --deck 2026 \
  --deck 2024 \
  --deck 词典 \
  --output-dir /path/to/writable/outputs
```

Inspect the generated `reconcile-plan.json`: report both-side counts, `missing`, `deleteCandidates`, `held`, `unmanaged`, and `anomalies`. Only call a deck fully synchronized when `missing`, `deleteCandidates`, `held`, and `anomalies` are all `0`.

**Done when**: Every requested pair has an inspected `reconcile-plan.json` and exact candidate counts presented to the user.

## 3. Delete stale Anki notes (only after explicit approval)

Present the exact `deleteCandidates` (`noteId`, `guid`, deck, title) and wait for explicit user authorization, then execute against the exact `planPath` from Step 2:

```bash
python3 ~/.gemini/config/skills/mn-anki-reconcile/scripts/reconcile.py \
  --deck 2026 \
  --deck 2024 \
  --deck 词典 \
  --apply \
  --plan /absolute/path/to/reconcile-plan.json
```

If `--output-dir` and `--backup-dir` are omitted, `--apply` stores pre/post APKG backups alongside the dry-run folder (`<planDir>/../anki-delete-backup-<stamp>`).

**Done when**: Pre-delete snapshots are saved, approved notes are verified deleted, AnkiConnect `sync` completes, and `post-delete-report.json` shows `deleteCandidates: 0`.

## 4. Incremental MN → Anki sync (`MarginNote3New`, template-preserving)

When `missing > 0`, preview first with read-only `sync_missing.py` (supports `reconcile-plan.json` or `post-delete-report.json`):

```bash
python3 ~/.gemini/config/skills/mn-anki-reconcile/scripts/sync_missing.py --plan /absolute/path/to/reconcile-plan.json
```

Inspect `readyTypes`, `excerptImageCards`, `excerptImageCount`, `skippedUnsupported` (allowlist only permits `text` and `excerpt_image`; any other `part.kind`, `hasBlank`, or `hasInk` is excluded fail-closed), and `mathNotice`. Any diagnostic checks on MN cards should reuse `sync_missing.py` / `reconcile.py` helpers rather than ad-hoc HTTP parsing (`POST /notes/batch-get` returns `items`, not `notes`). Before running `--apply`, close Anki Desktop's Card Browser / Editor window (AnkiConnect rejects `importPackage` while an affected editor is open). With user confirmation:

1. **Pilot first** (recommended on first run or new card styles): import up to 1 `cloze` + 1 `qa` + 1 `choice` per deck without AnkiWeb `sync` for visual check in Anki Desktop:
   ```bash
   python3 ~/.gemini/config/skills/mn-anki-reconcile/scripts/sync_missing.py --plan /absolute/path/to/reconcile-plan.json --pilot --apply
   ```
2. **Full incremental import & sync**: after pilot approval (or direct approval), import remaining missing cards, assert `MarginNote3New` model hashes match byte-for-byte, re-run GUID reconciliation, and `sync` AnkiWeb:
   ```bash
   python3 ~/.gemini/config/skills/mn-anki-reconcile/scripts/sync_missing.py --plan /absolute/path/to/reconcile-plan.json --apply
   ```

**Done when**: `MarginNote3New` model ID and field/template/styling SHA-256 hashes match baseline, `postReconcileSummary` shows `missing: 0` (excluding any reported `skippedUnsupported`) and `deleteCandidates: 0`, and `syncError` is `null`.

## 5. Report

Report mapped decks and final both-side counts, deleted count / imported count, any `skippedUnsupported` / `held` / `unmanaged` items left untouched, model-hash invariance confirmation, AnkiWeb `sync` result, and absolute paths to the backup/snapshot directory and final JSON reports.
