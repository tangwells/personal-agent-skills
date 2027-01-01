# Personal Agent Skills

Personal collection of Obsidian (`ob-*`), routing (`ask-knowledge`), alignment (`in-your-own-words`), and on-demand codebase slimming (`lean-code-audit`) skills.

## Included skills

- `ask-knowledge`
- `in-your-own-words`
- `lean-code-audit`
- `ob-area-audit`
- `ob-capture-spark`
- `ob-glossary`
- `ob-hypothesis`
- `ob-reading-guide`
- `ob-spark-zettelkasten`
- `ob-theme-review`
- `ob-topic-output`

This repository intentionally excludes third-party skills (such as `mattpocock/skills`) and private bot-owned MarginNote skills (`mn-anki-reconcile`, `mn-audit`, `mn-bridge`, `mn-card-diagnose`, `mn-dissect`, `mn-distill`, `mn-review-collect`, `mn-search`, `mn-zettelkasten`). External workflow and private bot nodes (`grilling`, `socratic-tutor`, `deep-research`, and the 9 `mn-*` skills) are registered as `"source": "external"` in `skill-graph.json`.

## Governance & Authoring

Before creating or editing any skill in this repository, consult the authoring playbook and contract registry (and copy the starter template for new skills):

- **[`AUTHORING.md`](AUTHORING.md)**: Authoring & evolution playbook (5-section skeleton, 150/180-line budget, 6-step workflow, Phase 2 migration; delegates universal writing principles to `~/.gemini/config/skills/writing-for-agents/`).
- **[`skill-graph.json`](skill-graph.json)**: Global topology & contract registry for repo skills and embedded external nodes (`source`, `layer`, `invocation`, `writes`, `owns_specs`, `handoffs`, `model_tier`).
- **[`governance/TEAM_RULES_SSOT.md`](governance/TEAM_RULES_SSOT.md)**: Single source of truth for shared team-wide rules (`TR-001`–`TR-005`) across all 11 Bots.
- **[`governance/RULE_ROUTING_TABLE.json`](governance/RULE_ROUTING_TABLE.json)**: Machine- and human-readable routing table (schema v1, Python stdlib only) mapping rule anchors, 11 Bot roles, memory pointer template, and dedup keywords for weekly read-only memory audits.
- **[`governance/REVIEW_TEMPLATE.md`](governance/REVIEW_TEMPLATE.md)**: Compact child-repository `REVIEW.md` template enforcing minimal surgical changes, stdlib/helper reuse, and safety guardrails.
- **[`templates/skill/`](templates/skill/)**: Starter templates (`SKILL.md` and `agents/openai.yaml`) aligned with the 5-section skeleton and 3-way invocation contract.

## Local layout

```text
~/Developer/agent-skills/                   (Git/GitHub single source of truth)
  ├─ AUTHORING.md                           (authoring playbook & 6-step checklist)
  ├─ skill-graph.json                       (global skill topology & contract registry)
  ├─ templates/skill/                       (SKILL.md & agents/openai.yaml starter templates)
  ├─ check_skills.py & test_check_skills.py (self-check + 6 governance gates + unit tests)
  └─ skills/<skill>/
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
- **Self-check & pre-commit guardrail**: `.githooks/pre-commit` is branch-aware: on `main` it runs full `check_skills.py` (all `test_*.py` unit tests including `test_check_skills.py`, symlinks, script paths, `py_compile`, repo ↔ CC Switch sync drift, and the 6 governance gates documented in `AUTHORING.md`), while on non-`main` branches and detached `HEAD` it runs `check_skills.py --ci`:
  ```bash
  python3 ~/Developer/agent-skills/check_skills.py --filter <skill>  # fast loop while iterating
  python3 ~/Developer/agent-skills/check_skills.py                   # full check before commit
  python3 ~/Developer/agent-skills/check_skills.py --ci              # GitHub Actions mode
  ```

## Update workflow

Follow the full 6-step checklist in [`AUTHORING.md`](AUTHORING.md):

```bash
cd ~/Developer/agent-skills
# 1. Edit skills/ (or cp -R templates/skill skills/<new-skill>) and keep skill-graph.json / agents/openai.yaml / ask-knowledge / README.md in sync
# 2. Preview or sync to CC Switch runtime directory (explicit --all, --dry-run, or skill names required; add --create-missing for new skills)
./scripts/sync_to_cc_switch.sh --dry-run
./scripts/sync_to_cc_switch.sh <skill ...>          # targeted sync (add --create-missing for first sync of a new skill)
./scripts/sync_to_cc_switch.sh --all                # full sync (also copies check_skills.py to CC Switch)
# 3. Run fast check during iteration, full check (and optionally --ci) before commit
python3 ~/Developer/agent-skills/check_skills.py --filter <skill>
python3 ~/Developer/agent-skills/check_skills.py
# 4. Commit (runs .githooks/pre-commit) and push
git add <files>
git commit -m "Update skills"
git push
```
