# 06: 瘦身 Obsidian AGENTS.md 并切换为单一总控与契约指针

**What to build:** 按“层位地图 + 全局硬边界 + 入口指针”原则瘦身 Obsidian Vault 根目录的 `AGENTS.md`，消除与 `ask-knowledge` 并存的双份细路由及散落的 `socratic-tutor` 接入复述，并将修改技能的前置规则指向新的 `AUTHORING.md` 与 `skill-graph.json`。

**Blocked by:** 03: 重构 ask-knowledge 渐进披露分层并补齐路由、模型表与外部适配契约, 05: 编写仓库级 AUTHORING.md 撰写规范、标准模板并更新 README 入口

**Status:** done

- [x] 严格遵守 Obsidian 库内写入纪律：先向用户展示完整的变更预览，获明确确认后再执行写入，并在写后回读核验。
- [x] 保留完整的知识各层与位置表，以及全部库内不可妥协的读写硬边界（通用写入预览确认纪律、MarginNote 实时唯一事实源、Agent Deck 托管区保护、Area 治理边界、`ob-glossary` 术语唯一写入源）。
- [x] 将原有的冗长分条主流程路由与散落的 `socratic-tutor` 细则收敛为：指向 `/ask-knowledge` 的单一总入口指针，以及指向 `ask-knowledge` 跨网共享协议参考文件的一行外部节点适配指针（如 `socratic-tutor` / `deep-research`）。
- [x] 更新程序性记忆与修改技能的规则指针：明确修改或新增自研技能前必先读 `~/Developer/agent-skills/AUTHORING.md` 与 `skill-graph.json`，改后同步并运行 `check_skills.py`。
- [x] 瘦身后的 `AGENTS.md` 行数明显精简、零事实冲突、所有引用路径均真实可达。
