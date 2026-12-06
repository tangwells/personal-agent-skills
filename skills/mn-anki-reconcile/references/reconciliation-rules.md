# Reconciliation rules

## Identity

Use the Anki note GUID as the authoritative identity:

```text
Anki notes.guid == MarginNote review card.cardNoteId
```

Normalize UUID case before comparison. Do not use titles, question text, or `sourceNoteId` as the primary key.

`MNLink` and the interactive model's `SourceLink` identify the source mind-map card (`sourceNoteId`). A source card may survive after its review card is removed or recreated. Use the source link only to detect a replacement:

- If an Anki-only note still points to a source that has a new review card in the same selected MN deck, hold the old note until the new card GUID exists in Anki.
- If the new card already exists, the old note may be a delete candidate.
- If no current review card shares that source in the selected MN deck, the old note is a delete candidate.

## Deck membership

An Anki card stores its current deck in `cards.did` and its pre-filter deck in `cards.odid`. Resolve effective membership as:

```text
effective_deck = odid if odid is nonzero else did
```

Anki's `exportPackage` exports cards by their current deck. A filtered deck therefore needs its own export so its cards can be attributed back through `odid`. Export all non-empty Anki decks into the snapshot rather than only the named target decks.

Do not confuse the `/decks` count with a raw database `noteCount`. The helper uses one Anki note per source model identity and deduplicates packages by note ID and GUID.

## Managed notes

Only these note types are eligible for deletion unless the user explicitly expands the scope:

- `MarginNote Review Deck Interactive v1`
- `MarginNote3New`

An Anki-only note with an unknown model is `unmanaged` and must be left untouched. A GUID that is malformed, duplicated across notes, or associated with ambiguous deck membership is an identity anomaly and must also be left untouched.

## Mutation gates

Dry-run is the default. Apply mode requires:

1. a plan file produced by a previous dry-run;
2. the same deck mapping as that plan;
3. an identical candidate set of `(noteId, GUID)` pairs when recomputed;
4. successful APKG export with scheduling before deletion;
5. a fresh `notesInfo` check that every target is a managed note;
6. post-delete verification that every deleted note is gone.

The helper uses AnkiConnect `deleteNotes`; it never edits `collection.anki2` directly. Synchronize with AnkiConnect after deletion and preserve the pre-delete packages through `exportPackage`.

Review history is not migrated. Restoring a deleted note means importing the relevant pre-delete package; its exported GUID is stable and preserves the original note identity where Anki accepts the import.

## Incremental MN → Anki sync (`MarginNote3New`)

### Why native Bridge `/anki/jobs` and `addNotes` are bypassed for `MarginNote3New`

- Bridge `deckId` exports render `**...**` for `MarginNote Review Deck Interactive v1` (`<button class="mn-text-cloze">`), whereas `MarginNote3New` expects `<strong>{{c1::...}}</strong>` and uses per-card dynamic field routing across `Front`, `ClozeFront`, `Back`, and `ClozeBack`.
- Bridge caps single jobs at `notesPerJob=2000` (decks like `2024` exceed 2000 notes), and Bridge `semantic`/`ir` jobs derive synthetic identities instead of the raw uppercase 36-char `cardNoteId` required by `notes.guid == cardNoteId`.
- `AnkiConnect addNotes` cannot set custom `notes.guid`, which breaks GUID-level reconciliation.

### Field routing by card type

1. **Auto Cloze**: `Front` / `Back` hold the metadata block (`Reference`/`Section`/`Topic`); `ClozeFront` / `ClozeBack` hold `to_cloze_html(source_body) + "<br/>"`.
2. **Legacy single-body Choice** (`card_is_auto`, `source_body` starts with `Q:` and contains `\n解析：`): `ClozeFront` keeps only the stem and options before `解析：` so the front never leaks the explanation; `ClozeBack` keeps full `source_body`.
3. **Split Choice** (custom front contains `**...**`): `Front` / `Back` hold metadata; `ClozeFront` holds custom stem + four options; `ClozeBack` holds the declarative source proposition.
4. **Split QA** (custom front has no `**...**`): `Front` holds `question + "<br/>" + metadata`; `ClozeFront` is `""`; `Back` holds metadata; `ClozeBack` holds the declarative source proposition.
5. `MNLink` links back to `marginnote4app://note/<sourceNoteId>` with `<docTitle> - <page>`, and source `hashtags` map to `notes.tags`.

### Fail-closed media boundary

Before packaging, scan `parts`, `hasBlank`, and `hasInk` on both review and source notes using the allowlist `SUPPORTED_PART_KINDS = {"text", "excerpt_image"}`. Any card with an unsupported `part.kind` (such as `image`, `blank_image`, `ink`, `audio`, `video`, or any unknown kind), an `excerpt_image` missing `contentPath`, `hasBlank`, or `hasInk` is excluded into `skippedUnsupported` and reported rather than silently dropping visual or audio content.

For `excerpt_image` parts on `source_note`:
- Strip OCR text entries from `texts[]` whose `index` matches an `excerpt_image` part so raw OCR noise never pollutes Anki fields.
- Download the image bytes via `contentPath` and pack them into the APKG `media` archive (`mn_<sourceNoteId>_<contentId>.<ext>`).
- Render `<img src="..."/>` in both `ClozeFront` and `ClozeBack` for `cloze` cards, and in `ClozeBack` only for `qa` / `choice` cards (avoiding leaking visual answers on the question front).

Cards with `$$` math are flagged in `mathNotice` for visual spot-check.

### Zero-template-mutation gates

- Clone only `MarginNote3New` (`type=0`, 9 fields in exact order) from the target deck's exported snapshot APKG, keep its original `mid`, and set package `mod = max(1, local_mod - 1)` on the model and deck so Anki reuses the local template untouched.
- Capture `modelNamesAndIds` and SHA-256 hashes of `modelFieldNames`, `modelTemplates`, and `modelStyling` before import, after import, and after `sync`; abort on any drift.
- Set `notes.guid = cardNoteId.upper()` and verify via `reconcile.build_plan(...)` afterward.
