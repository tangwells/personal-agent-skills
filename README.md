# Personal Agent Skills

Agent-neutral collection of personal skills maintained from the local
`skills/` directory and mirrored as individual symlinks under
`~/.agents/skills`.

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
- `ob-theme-review`
- `ob-topic-output`

This repository intentionally excludes skills sourced from
[`mattpocock/skills`](https://github.com/mattpocock/skills).

## Local layout

```text
~/Developer/agent-skills/
└── skills/
    └── <skill>/
        └── SKILL.md

~/.agents/skills/
└── <skill> -> ../../Developer/agent-skills/skills/<skill>
```

## Development & Self-Check

- **Python runtime**: Default `python3` is **3.9.6 without `PyYAML`**; all skill scripts must use Python 3.9 standard library only.
- **Script paths in `SKILL.md`**: Always invoke scripts via `~/.gemini/config/skills/<skill>/scripts/<script>.py` (never relative `scripts/`).
- **Self-check & pre-commit guardrail**: `.git/hooks/pre-commit` runs `check_skills.py` automatically on every commit (all `test_*.py` unit tests, symlink integrity, `SKILL.md` path checks, and `py_compile`). Manual run:
  ```bash
  python3 ~/Developer/agent-skills/check_skills.py
  ```

## Update workflow

```bash
cd ~/Developer/agent-skills
git add .
git commit -m "Update skills"
git push
# Then sync/pull into CC Switch runtime directory if needed
```
