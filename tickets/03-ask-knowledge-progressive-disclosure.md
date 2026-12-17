# 03: 重构 ask-knowledge 渐进披露分层并补齐路由、模型表与外部适配契约

**What to build:** 对路由总控 `ask-knowledge` 实施按分支渐进披露拆分：主文件瘦身为精炼紧凑的常驻路由核心（≤120 行）并补齐此前遗漏的技能覆盖，同时将单篇学习状态机、跨网共享协议与 `socratic-tutor`/`deep-research` 外部节点唯一 Adapter 契约抽离为按需参考文件，并同步校对 `README.md` 覆盖度。

**Blocked by:** 01: 建立 skill-graph.json 全局契约清单与技能目录卫生治理

**Status:** done

- [x] `ask-knowledge` 主文件控制在 120 行以内，保留每次路由必用的核心内容：主地图、按处境选路速查表、紧凑模型推荐表、统筹输出纪律，以及指向两份按需参考文件的清晰触发指针。
- [x] `ask-knowledge` 选路区与模型推荐表完整覆盖全部 13 个非 router 自研技能（明确补齐此前缺失的 `ob-area-audit` 选路与模型行、`ob-hypothesis` 模型行，并保留 `ob-glossary`）以及 2 个外部节点（`socratic-tutor`、`deep-research`），且模型档位与 `skill-graph.json` 保持一致。
- [x] 新建学习状态机参考文件，完整承载单篇课题状态机（S0–S4）与阅读指引状态机（G0–G3），无信息丢失。
- [x] 新建跨网共享协议参考文件，唯一承载：阶段边界（`Continue` vs `新开会话`）、开放问题三分流总则，以及 `socratic-tutor` 与 `deep-research` 的 Obsidian Vault 接入契约（入口必传材料、禁写红线、产出回流去向），且不修改第三方外部技能源码。
- [x] 核对 `README.md` 技能清单与 `skill-graph.json` 的 14 个 `repo` 技能完全一致。
- [x] 核对 `skill-graph.json` 中 `ask-knowledge` 的 `owns_specs` 已准确登记新增的两份参考文件。
- [x] 执行同步脚本后，运行现有 `check_skills.py` 全部通过。
