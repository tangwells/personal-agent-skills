# agent-skills Agent 入口

> **强制继承**：本仓属于 `~/Developer/` 硬资产，开工前必先读取并严格遵守父级总纲 `~/Developer/AGENTS.md` 的全部工程门禁与双仓边界。

- **仓库类型**：常驻基础设施/工具仓（个人公共 `ob-*` / `ask-knowledge` / `in-your-own-words` 自研技能单一事实源；`mn-*` 私有技能归 `MN与Anki负责人` 私有目录）
- **知识库锚点**：`area_id: A01`
- **术语库目标**：`glossary_target: A01`
- **运行时与环境**：Python 3，变更自研技能前必先读根目录 `AUTHORING.md` 与 `skill-graph.json`
- **同步与验收命令**：
  - `./scripts/sync_to_cc_switch.sh --dry-run` / `./scripts/sync_to_cc_switch.sh <skill ...>` / `./scripts/sync_to_cc_switch.sh --all`（首次新增技能加 `--create-missing`）
  - `python3 check_skills.py && python3 -m unittest test_check_skills.py`
- **本仓专属红线**：严禁绕过 `skills/` 真身直接改写 `CC Switch` 副本；改后必须先同步再跑全量 `check_skills.py` 绿灯。
