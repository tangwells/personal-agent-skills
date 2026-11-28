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
- `ob-capture-spark`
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

## Update workflow

```bash
cd ~/Developer/agent-skills
git add .
git commit -m "Update skills"
git push
```
