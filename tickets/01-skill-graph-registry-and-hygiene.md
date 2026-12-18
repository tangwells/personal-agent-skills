# 01: 建立 skill-graph.json 全局契约清单与技能目录卫生治理

**What to build:** 在仓库根建立全网唯一的机器可读拓扑与契约清单 `skill-graph.json`，覆盖全部 14 个自研技能及 2 个嵌入式外部节点（`socratic-tutor`、`deep-research`），同时清除技能目录内的遗留运行态文件并在同步脚本层增加运行态文件防护，为后续触发收敛、路由重构和机械守门奠定单一事实源。

**Blocked by:** None (can start immediately)

**Status:** done

- [x] 在仓库根创建合法的 `skill-graph.json`（Python 3.9 标准库 `json.load` 可直接解析），包含 `schema_version` 与 `skills` 数组。
- [x] 清单完整登记全部 14 个 `source: "repo"` 自研技能与 2 个 `source: "external"` 节点（`socratic-tutor`、`deep-research`），每个节点均包含全部 7 项结构字段：`id`、`source`、`layer`、`invocation`、`writes`、`owns_specs`、`handoffs`、`model_tier`。
- [x] `invocation` 严格按白名单声明：仅 `mn-bridge`、`ob-glossary`、`ob-reading-guide` 为 `"model"`，其余 11 个仓库技能均为 `"user"`。
- [x] `owns_specs` 准确登记已确立的领域独占规范（至少包含 `ob-glossary` 的术语规范、`ob-topic-output` 的相关规范、`mn-zettelkasten` 的知识树规范及 `ask-knowledge` 将承载的跨网参考文件）。
- [x] 所有 `handoffs[].to` 均指向清单内真实存在的技能 `id`，并显式标注 `continue` 或 `new_session` 上下文策略。
- [x] 删除仓库技能目录内遗留的运行态文件（`mn-review-collect-state.json`），并在 `sync_to_cc_switch.sh` 的同步排除规则中加入 `*-state.json` 防护，防止运行态文件被同步进共享运行时目录。
- [x] 保持现有未提交的 `ob-glossary` 改动不受破坏，运行现有 `check_skills.py --skip-cc-sync` 通过。
