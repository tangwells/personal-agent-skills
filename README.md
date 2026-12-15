# Personal Agent Skills

Personal collection of Obsidian (`ob-*`), MarginNote (`mn-*`), and routing (`ask-knowledge`) skills.

## Included skills

- `ask-knowledge`
- `mn-anki-reconcile`
- `mn-audit`
- `mn-bridge`
- `mn-distill`
- `mn-review-collect`
- `mn-zettelkasten`
- `ob-area-audit`
- `ob-capture-spark`
- `ob-hypothesis`
- `ob-reading-guide`
- `ob-theme-review`
- `ob-topic-output`

This repository intentionally excludes third-party skills (such as `mattpocock/skills`).

## Local layout

```text
~/Developer/agent-skills/skills/<skill>/   (Git/GitHub single source of truth)
  └─ ./scripts/sync_to_cc_switch.sh ─▶ ~/Library/Mobile Documents/com~apple~CloudDocs/CC Switch/skills/<skill>/
                                          └─ symlink ◀─ ~/.gemini/config/skills/<skill>
```

## Development & Self-Check

- **Python runtime**: Default `python3` is **3.9.6 without `PyYAML`**; all skill scripts must use Python 3.9 standard library only.
- **Script paths in `SKILL.md`**: Always invoke scripts via `~/.gemini/config/skills/<skill>/scripts/<script>.py` (never relative `scripts/`).
- **One-time hook setup (new clone)**:
  ```bash
  git config core.hooksPath .githooks
  ```
- **Self-check & pre-commit guardrail**: `.githooks/pre-commit` runs `check_skills.py` automatically on every commit (all `test_*.py` unit tests, symlink integrity, `SKILL.md` path checks, `py_compile`, and repo ↔ CC Switch drift check):
  ```bash
  python3 ~/Developer/agent-skills/check_skills.py --filter <skill>  # fast loop while iterating
  python3 ~/Developer/agent-skills/check_skills.py                   # full check before commit
  python3 ~/Developer/agent-skills/check_skills.py --ci              # GitHub Actions mode
  ```

## Update workflow

```bash
cd ~/Developer/agent-skills
# 1. Edit skills under ~/Developer/agent-skills/skills/
# 2. Sync to CC Switch runtime directory (pass skill names for targeted sync, or omit for all)
./scripts/sync_to_cc_switch.sh [skill ...]
# 3. Run fast check during iteration, full check before commit
python3 ~/Developer/agent-skills/check_skills.py --filter <skill>
# 4. Commit (runs .githooks/pre-commit) and push
git add .
git commit -m "Update skills"
git push
```
