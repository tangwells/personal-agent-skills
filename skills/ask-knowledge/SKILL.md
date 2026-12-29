---
name: ask-knowledge
description: 判断个人知识处理或单篇课题/阅读指引学习所处节点，并路由到对应的 MN/OB 技能或外部训练/选材节点。
disable-model-invocation: true
---

# 问知识流程

先判断用户当前所处节点再选路；在说明某个 skill 的细节或建议跳过阶段前，读取该 skill 的 `SKILL.md`。

## 按需参考

- **携带具体 `05_Study/` 课题或 `07_Resource/Personal/` 阅读指引问下一步** → 先读 `~/.gemini/config/skills/ask-knowledge/references/learning-state-machines.md`（S0–S4 / G0–G3 确定性落位与三层复习分工）。
- **涉及阶段切换交接物、`## 开放问题` 三分流、MN 实时源/术语库全局规则，或接入外部节点 `socratic-tutor` / `deep-research`** → 先读 `~/.gemini/config/skills/ask-knowledge/references/shared-protocols.md`（唯一协议与 Adapter 契约）。

## 主地图

```text
MarginNote 原书 / 文献（连接诊断：mn-bridge）
└── 蒸馏与整理（MarginNote）
    ├── 摘录 → AI 制卡（mn-distill）
    ├── 连接（知识树与六类关系）：日常增量 mn-zettelkasten ｜ 周期存量体检 mn-audit
    └── 原子复习（与连接并行）：分色归集 mn-review-collect ｜ Anki 镜像对账 mn-anki-reconcile

连接产出 ──▶ 只读影响面检查（ob_mn_sync_check.py）
                ├── P0 命中活跃课题/项目、冲突或未绑定候选 → ob-topic-output
                ├── P1 单条启发/反例 → ob-capture-spark（06_日志）
                └── P2 未挂载课题/项目 → 静默留在 MN 与 Anki

复用与治理（Obsidian + 外部节点）
    ├── 架构师式阅读指引（07_Resource/Personal）：ob-reading-guide（无书单/未命中时三源盘点 + deep-research 补缺）
    ├── 常青课题综合（05_Study）：ob-topic-output（雏形 → 生长中 → 常青）
    ├── 闭卷掌握度训练（外部）：socratic-tutor（考纲取 H2 主张或指引清单，练至 L4）
    ├── 主题思辨与涌现（开卷压力测试/Weave/晋级常青）：ob-theme-review
    ├── 假设验证（08_假设）：ob-hypothesis（结案沉淀 MN 并回流课题）
    ├── Area 活基线巡检与签核（03_Area）：ob-area-audit（周/月/季只读巡检、回写拦截与熔断）
    ├── 新问题 / 项目闪念（06_日志）：ob-capture-spark（对齐两级术语库）
    ├── 闪念子脉络归树与建链建议（只读）：ob-spark-zettelkasten（输出 sparktree-organize-v1 供 orca-sparktree 确认落盘）
    ├── 开工 / 写 `SPEC` 前的主干对齐：in-your-own-words（只读 1–3 段线性复述，按需查词静默对齐规范词）
    ├── 待拍板问题 / 未定边界 / 术语歧义：grilling（`/grill-me`，同会话 `Continue` 逐轮拍板）
    └── 底层受控术语库（07_Resource/术语）：ob-glossary（唯一写入源；OB 五技能内联、socratic-tutor 收尾拉起）
```

## 按处境选路

| 用户当前处境 | 下一站 | 完成标准 |
| --- | --- | --- |
| 实战查读哪几页、调取开工/黑盒验收清单、反哺卡点，或新建/重构阅读指引 | `ob-reading-guide` | 完成四段式定位、清单调取、单文件反哺或 `architect` 指引校验 |
| 仅有问题无书单，或本地三源存量不足需外部检索权威底座与一手长文 | `deep-research`（经 `ob-reading-guide` 前置路由委派） | 交付经用户勾选的候选短名单（1–2 底座 + 3–5 按需，附真实出处） |
| 已读完或摘录一段材料，准备生成原子命题卡 | `mn-distill` | 材料范围、制卡目的与候选批次确认入池 |
| 候选卡已在知识树 inbox，等待准入、聚类或挂接六类关系 | `mn-zettelkasten` | 完成只读审查，或确认后成簇落位并回读 |
| 存量知识树结构混乱、孤立根多或需按规范周期体检重构 | `mn-audit` | 输出 HTML 报告并选批，单批校验、执行与回读完成 |
| 把已完成摘录/制卡送入间隔复习卡组 | `mn-review-collect` | 复习卡组完成分色归集与集合校验 |
| MarginNote 复习卡组与 Anki 镜像存在删改漂移或孤立卡 | `mn-anki-reconcile` | 完成双向 GUID 对账，并在授权后清理失效 Anki 笔记 |
| MarginNote 连接、授权或底层能力读取失败 | `mn-bridge` | 在连接层完成诊断，不绕过运行时规程 |
| 刚完成 MN 生长查影响面，或要把已连接知识写成/增量重构 `05_Study/` 课题 | `ob-topic-output`（写文/重构**新开会话**；纯同步检查可 `Continue`） | 跑完 `ob_mn_sync_check.py` 或交付合规课题（首次合入转 `生长中`） |
| 课题 `生长中` 或指引已读完，但闭卷讲不清、脱离笔记不会推演/排查（S2/G2） | `socratic-tutor`（**新开会话**；按共享协议传考纲与术语表） | 核心机制闭卷达 `L4`；进度块在对话导出续接、不写 `05_Study/`，缺口按规则分流 |
| Weave 推回旧课题跨课题/项目碰撞、扫描休眠资产，或压测 ≥L4 课题晋级 `常青` | `ob-theme-review`（**新开会话**） | 完成开卷思辨与增量分流；经 ≥2 轮独立对抗追问可拍板晋级 `常青` |
| 有待证伪判断需立假设卡、挑战判定标准、补证据或结案回流 | `ob-hypothesis` | 完成晋升/挑战/证据或结案沉淀（MN + 关联课题） |
| 例行周/月/季 Area 活基线巡检、排查回写拦截/依赖断链，或对 Area 签核/熔断 | `ob-area-audit` | 输出绿灯静音简报，获批签核/豁免/归档均经预览确认与回读 |
| 出现值得保留的新问题、项目判断或待研究方向 | `ob-capture-spark` | 闪念写入当日日志（领域/项目闪念对齐两级术语库）并明确下一站 |
| 需对单个孤立闪念或子脉络给出只读归树与树内五类关系挂接建议 | `ob-spark-zettelkasten`（亦由 `orca-sparktree` 触发） | 输出 3–8 行结论 + 唯一合法 `sparktree-organize-v1` JSON，待确认后落盘 |
| 新增/辨析/修订边界词、批量收割候选术语，或将项目术语晋升至领域级 | `ob-glossary`（亦由 OB 五技能内联、`socratic-tutor` 收尾拉起） | 通过「边界/消歧」门槛，三处同步落盘且 `glossary_tool.py` 校验零错 |
| 开工、改文档或进入 `/grill-me` 前，只把原始需求对齐成主干（查词仅静默规范用词） | `in-your-own-words` | 线性复述经用户确认主干对齐；待决边界与歧义统一交接 `/grill-me` |
| 存在待拍板问题、未定边界或术语歧义，需要逐轮拍板 | `grilling`（`/grill-me`，同会话 `Continue`） | 设计树所有分支完成拍板，用户确认达成共享理解 |

## 统筹输出纪律

先读用户已给的对象、目标与现状再推荐唯一路径；仅当两个入口同样合理且会明显改变后续工作时，追问 1 个最小问题。每次推荐必须给出：

1. 当前所处节点（具体课题/指引需落位到 S0–S4 / G0–G3）；
2. 下一站 skill、所需输入及会话策略（转向 `socratic-tutor` / `ob-theme-review` / `ob-topic-output` 写文用 `新开会话`，其余默认 `Continue`）；
3. 本阶段完成标准；
4. 推荐的主对话模型、思考等级及子代理分流（对照当前模型：已满足则无需切换）；
5. 需用户确认或切到其他应用完成的动作。

给出一站后即停止，不自动串跑整条链路；所有写入遵循目标 skill 的确认边界。

## 模型推荐

主对话模型由用户在界面选择，仅在当前模型不满足且无子代理分流时建议切换（与 `skill-graph.json` 对齐）：

| Skill | 主对话推荐 | 思考等级 | 子代理分流 |
| --- | --- | --- | --- |
| `ask-knowledge` | Gemini 4 Hydrogen | 低 | 无 |
| `mn-bridge` | Gemini 4 Hydrogen | 低 | 无 |
| `mn-distill` | Gemini 4 Neon（Hydrogen 亦可） | 中–高 | 主对话轻量档时第 3 步委派 `pro` |
| `mn-zettelkasten` | Gemini 4 Hydrogen / Neon | 中 | 审查与新卡判断委派 `pro` |
| `mn-audit` | Gemini 4 Hydrogen / Neon | 中 | 阶段 3 语义改写与建边委派 `pro` |
| `mn-review-collect` | Gemini 4 Hydrogen | 低–中 | 无，脚本化执行 |
| `mn-anki-reconcile` | Gemini 4 Hydrogen | 低–中 | 无，脚本化对账执行 |
| `ob-capture-spark` | Gemini 4 Hydrogen / Neon（领域/项目） | 低–中 | 无 |
| `ob-spark-zettelkasten` | Gemini 4 Neon | 中 | 无，知识管理主管承接只读归树建议 |
| `ob-hypothesis` | Gemini 4 Neon | 中 | 无 |
| `ob-reading-guide` | Gemini 4 Hydrogen（查）/ Neon（建/重构） | 低 / 中–高 | 前置选材委派 `deep-research` |
| `ob-topic-output` | Gemini 4 Hydrogen / Neon | 中 | 结构与正文起草委派 `pro` |
| `ob-theme-review` | Gemini 4 Neon / Carbon（深度对撞） | 中–高 | 无，主对话多轮思辨 |
| `ob-glossary` | Gemini 4 Neon | 中 | 无，脚本查验、主对话质询 |
| `ob-area-audit` | Gemini 4 Hydrogen（巡检）/ Neon（跨领域复核） | 低–中 | 无，脚本扫描、主对话复核 |
| `in-your-own-words` | Gemini 4 Hydrogen / Neon | 低–中 | 无，只读线性复述与停等 |
| `grilling` | Gemini 4 Neon | 中–高 | 无，主对话多轮质询 |
| `socratic-tutor` | Gemini 4 Neon | 中–高 | 无，主对话多轮诊断与追问 |
| `deep-research` | Gemini 4 Neon | 中–高 | 并行 `research` / `browser` 子代理 |

- **默认组合**：主对话常驻 Hydrogen，四个 `pro` 分流 skill（`mn-distill`、`mn-zettelkasten`、`mn-audit`、`ob-topic-output`）自动借用 `pro`；其余 Neon 档 skill 建议手动切至 Neon。
- **档位与非 Antigravity 环境**：`pro` 为运行环境最强子代理档，思考等级仅对主对话生效；无子代理分流的环境执行 `mn-zettelkasten`、`mn-audit`、`ob-topic-output` 按 Carbon 级、执行 `mn-distill` 按 Neon 级推荐主对话模型。
