---
name: ob-spark-zettelkasten
description: 对 Obsidian 06_日志/ 下的单个孤立闪念或任意子脉络给出严格只读的归树与树内关系挂接建议，产出简明中文结论与单个 sparktree-organize-v1 结构化 JSON 块。
disable-model-invocation: true
argument-hint: "待整理的孤立闪念或子脉络上下文包（含 根节点：<rootNodeKey>、活跃树白名单与存量闪念候选）"
---

# 闪念子脉络卡片盒归树整理

面向 Obsidian `06_日志/` 闪念脉络（由 `orca-sparktree` 一键触发，也支持用户对话内手调），参照 MarginNote `mn-zettelkasten` 的「落位 + 关系建链」方法论，对**单个孤立闪念或任意子脉络（根节点 + 全部子孙）**给出归树与树内挂接建议。

## 定位与边界

- **职责**：基于输入给定的目标子脉络、活跃标签白名单与非弃用存量闪念候选，完成「树级归属 + 节点级关系挂接 + 归类判断」分析，交付简明中文结论与唯一合法的 `sparktree-organize-v1` JSON 块。
- **写权边界**：**Obsidian Vault 全程绝对只读**（`writes: []`）。严禁新建、编辑、移动或删除任何个人知识库文件（如 `06_日志/`、`03_Area/`、`04_Project/`、`05_Study/`、`07_Resource/`、`08_假设/` 等）；所有知识库落地修改均交由 `orca-sparktree` 展示勾选卡片，经主人确认后由五道门禁安全引擎执行。仅允许按下方「私有回传文件（`replyFilePath`）协议」将 `.md` 回传文件写入封闭白名单（生产 `~/.local/state/orca-sparktree/replies/<dispatchId>.md` 或自动化测试受控前缀 `$TMPDIR/orca-sparktree-replies-*/<dispatchId>.md`、`/tmp/orca-sparktree-replies-*/<dispatchId>.md`，绝不在 Vault 内）。
- **外部规范指针**：
  - 跨网阶段边界与术语规则 → `~/.gemini/config/skills/ask-knowledge/references/shared-protocols.md`
  - 关系建链与「支持」三门槛方法论参照 → `~/.gemini/config/skills/mn-zettelkasten/SKILL.md`（闪念树精简为五类关系，不含 `上下位` 与 `组成`）

## 主流程

1. **核验只读输入包**
   - 对齐 `orca-sparktree` 实际下发格式，确认输入已提供：`根节点：<rootNodeKey>` 及目标子脉络内容（根节点与全部子孙）、活跃 Canonical `#Area/...` 与活跃 `#Project/...` 白名单、非弃用存量闪念候选（含 `nodeKey` 与正文/归属摘要），以及可选的回传文件路径字段 `replyFilePath`。
   - **完成判据**：范围与白名单清晰；若缺失 `rootNodeKey` 或白名单为空且无法判断时，在 `summary` 中如实说明暂留漫步池，返回空数组 `[]`，不凭空补造节点或标签。

2. **树级归属判定（0..N 棵目标脉络树）**
   - 仅从输入给定的活跃 Canonical `#Area/...` 与活跃 `#Project/...` 白名单中选择 **0..N** 个目标脉络树，支持多树投影。
   - **多节点子脉络规则**：标签建议统一针对子脉络根节点 `rootNodeKey`；子孙通过跨归属脉络继承自动投影入树，不对每个子孙重复打标。
   - **完成判据**：所有 `recommendedTrees[].tag` 均逐字命中输入白名单，不编造标签，不使用历史未登记标签；每项含 `confidence`（`high | medium | low`）与简明 `reason`。

3. **节点级挂接判定（五类关系 + 方向）**
   - 仅从输入给定的非弃用存量闪念中选择挂接目标 `targetNodeKey`，严禁指向目标子脉络自身内部节点或制造环路。
   - 仅使用以下 **5 类关系**（去除 `上下位` / `组成`）：
     | 关系 | 含义 | 必填校验 |
     | --- | --- | --- |
     | `evolve` | 发展 / 演进推进 | 明确演进承接点 |
     | `cause` | 因果 / 触发条件 | 明确原因与结果 |
     | `support` | 支持 / 证据论证 | **三门槛缺一不可**：(1) 目标是可真假判断的观点；(2) 提供证据或论证理由（非构件/前提/定义）；(3) 移除后目标可接受度实质下降 |
     | `conflict` | 冲突 / 矛盾或反驳 | 明确冲突命题与依据 |
     | `relate` | 相关 | 必须在 `reason` 中写明**共同维度** |
   - 必须明确标注方向 `direction`：
     - `existing_to_target`：存量节点为父，当前子脉络锚点为子；
     - `target_to_existing`：当前子脉络锚点为父，存量节点为子。
   - **可选锚点字段说明**：`recommendedLinks[]` 可选透传 `sourceNodeKey`（须位于当前子脉络内）；缺省时解析端默认回退为子脉络根节点 `rootNodeKey`。
   - **完成判据**：所有 `recommendedLinks` 目标均在存量候选内、非自身子孙、无环路，且 `relation`、`direction` 与 `confidence`（`high | medium | low`）严格合法。

4. **归类判断与固定契约输出**
   - 按四类判断在 `summary` 中清晰表述结论，并通过 5 个顶层字段结构化承载（不额外增设顶层键）：
     - **推荐归属**：给出非空 `recommendedTrees` 或 `recommendedLinks`；
     - **建议独立起新根**：给出 `recommendedTrees`，`recommendedLinks` 置空 `[]`，在 `summary` 中说明不强挂旧节点；
     - **疑似重复**：在 `duplicateCandidates` 中列出候选 `targetNodeKey`、`confidence`（`high | medium | low`）与说明；
     - **暂留漫步池**：信息不足或暂不适合硬归时三项数组置空 `[]`，在 `summary` 中说明保留原因。
   - **固定输出格式**：先输出 **3–8 行简明中文结论**，再输出**且仅输出一个**合法的 `sparktree-organize-v1` 围栏 JSON 块（顶层严格 5 键，字段名与枚举严格如下，勿增减顶层键；回传投递方式按下方「私有回传文件（`replyFilePath`）协议」分流）：

```sparktree-organize-v1
{
  "schemaVersion": "sparktree-organize-v1",
  "summary": "1-2句中文核心归类结论（体现推荐归属/独立起新根/疑似重复/暂留漫步池）",
  "recommendedTrees": [
    {
      "tag": "#Area/...",
      "confidence": "high | medium | low",
      "reason": "简明归树理由"
    }
  ],
  "recommendedLinks": [
    {
      "targetNodeKey": "<输入给定的存量节点 nodeKey>",
      "relation": "evolve | cause | support | conflict | relate",
      "direction": "existing_to_target | target_to_existing",
      "confidence": "high | medium | low",
      "reason": "简明理由（relate 时写共同维度）"
    }
  ],
  "duplicateCandidates": [
    {
      "targetNodeKey": "<输入给定的存量节点 nodeKey>",
      "confidence": "high | medium | low",
      "reason": "疑似重复说明"
    }
  ]
}
```

   - **完成判据**：中文摘要 3–8 行；全文仅 1 个 `sparktree-organize-v1` JSON 块；顶层严格为 5 键且 `schemaVersion`、关系、方向与 `confidence`（`high | medium | low`）枚举完整合法；未修改任何 Obsidian Vault 文件。

## 私有回传文件（`replyFilePath`）协议

为避免跨 Bot `lastSaid` 200 字符硬截断并兼容 `知识管理主管/SOUL.md`「跨 Bot reply 摘要化」规范，按输入包是否提供 `replyFilePath` 分流回传：

- **输入包显式提供 `replyFilePath` 时**：
  1. **安全前置校验（封闭白名单，Fail-Closed）**：仅当 `replyFilePath` 为规范化后的绝对路径、目标为 `.md` 常规文件（禁止符号链接逃逸，不含 `..` 路径穿越，且绝不位于 Obsidian Vault 目录下），并严格命中以下封闭白名单之一时，才允许写入：
     - 生产目录：`~/.local/state/orca-sparktree/replies/<dispatchId>.md`
     - 自动化测试受控前缀：`$TMPDIR/orca-sparktree-replies-*/<dispatchId>.md` 或 `/tmp/orca-sparktree-replies-*/<dispatchId>.md`
     其余任何路径（包括 Vault 目录、非白名单外部目录、相对/未规范化路径、含 `..` 路径穿越、符号链接逃逸或非 `.md` 后缀）一律**拒绝写入**并在回复中**报错说明**。
  2. **单次完整写入**：使用写文件工具将「简明中文结论 + 唯一 `sparktree-organize-v1` 围栏 JSON 代码块」**一次性完整写入** `replyFilePath`（UTF-8 无截断）。
  3. **对话内保持摘要化（兼容 `SOUL.md`）**：写入 `replyFilePath` 成功后，Bot 在子聊窗回复中仅输出 **3–8 行简明中文结论 + 回传文件路径**，无需再在聊天正文重复粘贴超长 JSON 块。
- **输入包未提供 `replyFilePath` 时（向后兼容旧版/手动调用）**：保持原行为，不写任何文件，直接在对话正文输出「简明中文结论 + 唯一 `sparktree-organize-v1` 围栏 JSON 代码块」。

## 专属护栏

- **Obsidian Vault 全程绝对只读**：严禁新建、编辑、移动或删除 `06_日志/`、`03_Area/`、`04_Project/`、`05_Study/`、`07_Resource/`、`08_假设/` 或任何个人知识库文件；仅可在通过上述封闭白名单与安全前置校验时写入 `replyFilePath`，知识库变更提案统一交由 `orca-sparktree` 展示确认并安全落盘。
- **严守白名单与无环约束**：不编造不在输入白名单中的 `#Area/...` 或 `#Project/...` 标签，不指向目标子脉络自身或子孙节点。
- **单块契约输出**：不输出多个 JSON 块，不把示例占位符留在最终真实建议中；无推荐项时输出空数组 `[]`。
- **脱敏与可移植**：不在建议或文档中硬编码本机绝对路径，不泄露与当前归树无关的个人日志内容。

## 交接

- **执行端回传**：输出交由 `orca-sparktree` 解析 `sparktree-organize-v1` 并展示勾选卡片，经主人确认后由安全引擎落地。
- **下游去向**（与 `skill-graph.json` 的 `handoffs` 对齐）：
  - 需补充捕获或润色新闪念 → `ob-capture-spark`（会话策略：`Continue`；交接物：目标 `nodeKey` 与待补说明）
  - 多条闪念聚类成熟、需跨课题碰撞或思辨 → `ob-theme-review`（会话策略：`新开会话`；交接物：归树结果摘要与相关标签）
- 交付当前只读归树建议后即停止，不擅自修改知识库或串跑下游技能。
