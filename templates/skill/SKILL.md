---
name: <skill-id>
description: 一句话概括本技能的职责与结果（user-invoked 面向人类摘要；若经白名单批准为 model-invoked，删除下方 disable-model-invocation 并改写为模型触发分支指针）。
disable-model-invocation: true
# argument-hint: "[可选：输入对象、路径或模式]"
---

# <技能中文标题>

## 定位与边界

- **职责**：一句话说明本技能解决的认知阶段问题与核心产出。
- **写权边界**：列出本技能允许写入的资产路径（与 `skill-graph.json` 的 `writes` 保持一致；只读技能明示“仅只读，不写入任何资产”）。
- **外部规范指针**：
  - 涉及阶段边界（`Continue` vs `新开会话`）、开放问题三分流、MN 实时源或外部节点适配时 → 先读 `~/.gemini/config/skills/ask-knowledge/references/shared-protocols.md`
  - （OB 技能按需保留）涉及领域/项目术语边界词时 → 查阅 `07_Resource/术语/GLOSSARY-MAP.md`，变更时内联拉起 `ob-glossary`
  - （按需添加指向本技能 `references/` 或兄弟技能 `owns_specs` 的触发指针，避免复制副本）

## 主流程

> 按需参考：仅当进入特定分支时，先读 `~/.gemini/config/skills/<skill-id>/references/<branch-ref>.md`。

1. **收集与只读核验**
   - 读取必要输入；如需脚本扫描，统一使用运行时绝对路径：
     ```bash
     python3 ~/.gemini/config/skills/<skill-id>/scripts/<script>.py --help
     ```
   - **完成判据**：明确对象范围、现状与缺失项（缺少前置条件时先阻断说明，不猜测补全）。
2. **核心分析 / 方案预览**
   - 按任务目标生成结构化分析或变更预览。
   - **完成判据**：产出可审阅的明确提案；凡涉及库内写入，先向用户展示完整预览并等待显式确认。
3. **执行落盘与回读校验**
   - 获确认后执行写入，并立刻回读目标文件或运行校验脚本核验结果。
   - **完成判据**：目标状态与预览一致、机械校验零错、无运行态残留文件。

## 专属护栏

- 仅列本技能独有、不可妥协的红线（全局跨网通则如 MN 实时源、开放问题三分流已收束于 `shared-protocols.md`，不在此复述）。
- 优先使用正向目标指令；确需硬性禁止时同时给出替代动作。

## 交接

- **下游去向**（与 `skill-graph.json` 的 `handoffs` 对齐）：
  - `<下游场景 1>` → `<target-skill-id>`（会话策略：`Continue` 或 `新开会话`；交接物：`<路径 / UUID / 摘要>`）
  - `<下游场景 2>` → `<target-skill-id>`（会话策略：`Continue` 或 `新开会话`；交接物：`<路径 / UUID / 摘要>`）
- 交付当前阶段结果并指明下一站后即停止，不擅自越界串跑下游技能。
