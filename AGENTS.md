# agent-skills Agent 入口

> **强制继承**：开工前必先读取父级总纲 `~/Developer/AGENTS.md`（工程门禁与双仓边界）及本仓 [REVIEW.md](REVIEW.md)（盲审基线）。

- **仓库类型**：常驻基础设施/工具仓（公开 `ob-*` / `ask-knowledge` / `in-your-own-words` 自研技能单一事实源；`mn-*` 私有技能归私有目录）
- **锚点**：`area_id: A01` · `glossary_target: A01`
- **运行时与规范**：Python 3；变更自研技能前必先读 `AUTHORING.md` 与 `skill-graph.json`；全团队公共规则唯一真相源见 [governance/TEAM_RULES_SSOT.md](governance/TEAM_RULES_SSOT.md) 与机器路由表 [governance/RULE_ROUTING_TABLE.json](governance/RULE_ROUTING_TABLE.json)
- **验收命令**：`bash scripts/check.sh`（收口三时区 `check_skills.py --ci`、`test_check_skills.py` 与 `tests/test_team_rules_ssot.py`）
- **同步红线**：
  - 严禁绕过 `skills/` 真身直接改写 `CC Switch` 副本；同步必须显式传参（`--dry-run` / `<skill ...>` / `--all`），严禁无参运行 `scripts/sync_to_cc_switch.sh`。
  - 新增技能按需显式指定目标（详见 `scripts/sync_to_cc_switch.sh --help`）。
