---
name: ask-knowledge
description: 判断个人知识处理当前卡在哪一步，并路由到蒸馏、连接、存量体检、原子复习、Anki 对账、主题复习、课题输出或闪念回流。
disable-model-invocation: true
---

# 问知识流程

你不需要记住每个 skill，先判断用户当前处在哪个节点。

在说明某个 skill 能做什么或建议跳过某个阶段前，读取该 skill 的 `SKILL.md`。下面的摘要只用于选路。

## 主地图

```text
MarginNote 原书 / 文献
└── 蒸馏（MarginNote）
    ├── 摘录：形成可回溯的阅读节点
    ├── AI 制卡：使用认知制卡 prompt 生成原子命题候选
    │
    ├── 连接：inbox → 命题簇 → 知识树 → 六类关系
    │   ├── 结构化知识（日常增量：mn-zettelkasten）
    │   └── 存量体检与重构（周期治理：mn-audit）
    │
    └── 原子复习：分色归集 → 复习卡组 → 手动导入 Anki
        ├── 单卡间隔复习（mn-review-collect）
        └── 复习卡组与 Anki 镜像对账（mn-anki-reconcile）

连接产出 ──▶ 只读影响面检查（ob-topic-output/scripts/ob_mn_sync_check.py）
                ├── P0 命中活跃课题/项目、冲突关系或未绑定候选 → ob-topic-output（增量更新）
                ├── P1 单条启发/反例 → ob-capture-spark（记入 06_日志 每日日志）
                └── P2 未挂载课题/项目 → 静默留在 MN 与 Anki，不打扰 OB

复用（Obsidian）
    ├── 主题复习（发现结构缺口 → 回到 mn-zettelkasten / mn-audit）
    ├── 课题综合与增量合入：05_Study（ob-topic-output）
    ├── 领域 / 项目联动：03_Area、04_Project（沿 [[课题]] 与 Project/* 标签汇总）
    └── 新问题 / 项目闪念：06_日志/YYYY-MM-DD 每日日志（按领域/项目两级术语库润色） → 回到阅读、蒸馏或项目推进
```

连接与原子复习并列，不存在“必须先做完其中一条”的默认顺序。主题复习需要已经有一部分连接后的知识，但不要求整个知识树完成。

## 按处境选路

| 用户当前处境 | 下一站 | 建议完成条件 |
| --- | --- | --- |
| 已读完或摘录一段材料，准备形成原子卡 | `mn-distill` | 材料范围、制卡目的和候选批次明确 |
| 候选卡已在知识树 inbox，等待准入或组织 | `mn-zettelkasten` | 完成只读审查，或用户确认后形成命题簇并落位 |
| 存量知识树结构混乱、孤立根多或需按规范周期体检重构 | `mn-audit` | 输出 HTML 体检报告并选批，单批完成校验、版本点执行与回读 |
| 要把已生成的卡片送入间隔复习 | `mn-review-collect` | 复习卡组完成归集并通过集合校验 |
| MarginNote 复习卡组与 Anki 镜像存在差异或需清理孤立卡 | `mn-anki-reconcile` | 完成双向 GUID 对账，并在明确授权后清理失效 Anki 笔记 |
| 记得单卡，但讲不清一个课题 | `ob-theme-review` | 完成一次整体检索并用来源核对理解缺口 |
| 刚完成知识树生长或准备推进项目，想排查 MN 新增内容对 OB 课题/项目的影响 | `ob-topic-output`（先只读运行 `scripts/ob_mn_sync_check.py`） | 得出 P0/P1/未绑定候选与受影响 `04_Project` 清单，按需进入增量更新或记入周志 |
| 要把已连接知识写成课题或项目材料（新建或增量更新） | `ob-topic-output` | 课题文件与来源、领域和项目建立明确连接（首次合入自动补齐 MN 入口） |
| 出现值得保留的新问题、项目判断、方案假设或待研究方向 | `ob-capture-spark` | 闪念进入当日日志（领域/项目闪念完成两级术语质询与润色），并明确下一站 |
| MarginNote 连接、授权或能力读取失败 | `mn-bridge` | 只在连接层诊断，不绕过运行时规程 |

## 分支规则

- 材料尚未形成可回溯的摘录时，回到 MarginNote 的阅读与摘录场景；先建立材料边界，再制卡。
- 卡已经生成但还没有连接时，可以并行进入 `mn-zettelkasten` 和 `mn-review-collect`。不要因为其中一个通道未完成而阻塞另一个。
- 日常 `inbox` 准入或单个 topic 的局部修补走 `mn-zettelkasten`；涉及多个顶层根的存量结构债、跨领域连通度诊断或按旧规范分批治理走 `mn-audit`（排除 `inbox`）。
- 复习卡组归集完成并导入 Anki 后，若怀疑双端存在删改漂移或孤立卡，进入 `mn-anki-reconcile` 做 GUID 级对账。
- 用户在主题层反复复述零散卡片时，转到 `ob-theme-review`。单卡遗忘或到期复习仍归原子复习。
- 主题理解已有明确结论和证据后，才进入 `ob-topic-output`；输出中可以保留已标注的理解缺口。
- 闪念先进入 `06_日志/YYYY-MM-DD.md` 的当日日志（涉及领域或项目时按 `07_Resource/术语/` 两级 `GLOSSARY.md` 质询术语并结合目标现状润色），不因为一句话新鲜就自动创建课题。只有当用户要发展它时，才进入阅读、蒸馏、主题复习或项目规划。
- 先在 Obsidian 建好大纲但尚未挂 MN 链接的课题，在 `ob_mn_sync_check.py` 中会通过 `aliases` 与标题软匹配为“未绑定候选”；首次经 `ob-topic-output` 增量合入时补写顶部 MN 入口，即转正为硬绑定追踪。
- **离线快照环境（如不允许访问 MarginNote 的工作 Windows 电脑）**：OB 侧全部流程（`ob_mn_sync_check.py`、`ob-topic-output`、`ob-theme-review`、`ob-capture-spark`）及只读 `mn-audit` 扫描均可直接消费随库同步的 `<vault>/.mn-snapshot/`（`moc-index.json` + `relations.json`）。所有 MN 写入需求、关系修补与 PDF 原页核对一律记为 `[MN待办]`（写入课题开放问题或周志），周末回到个人 Mac 执行后，`mn-zettelkasten` 与 `mn-audit` 会在写入验收通过后自动刷新 `<vault>/.mn-snapshot/`（仅当你在 MarginNote 客户端内手工改动了 `知识树` 时，才需手动补跑 `python3 .../mn-zettelkasten/scripts/mn_export_snapshot.py`）。

## 阶段边界（Phase Boundaries）

跨阶段切换时显式判断沿用还是清理上下文，避免审卡与补读噪音污染写作或自测：

- **Continue（留在本会话）**：`mn-zettelkasten` / `mn-audit` 收尾顺手跑 `ob_mn_sync_check.py`，或调用 `ob-capture-spark` 记 1 条闪念/提醒，直接留在当前会话做完。
- **新开会话 / `/clear`（隔离上下文）**：转向 `ob-topic-output`（新建或增量改写课题）或 `ob-theme-review`（主题级检索）时，新开会话或 `/clear`，**只交接「目标 OB 文件路径 + 相关 MN 根 UUID」**，由 `ob_mn_sync_check.py` 确定性重拉差集。

## 统筹边界

先读取用户已经给出的对象、目标和现状，再推荐一条路径。只有在两个入口都同样合理且选择会明显改变后续工作时，问一个最小问题。

推荐必须说明：

- 当前处于哪个节点；
- 下一个 skill 和它需要的输入；
- 这一阶段的完成标准；
- 推荐的主对话模型与思考等级，以及该 skill 是否会自动委派强档子代理（见“模型推荐”）；
- 哪些动作需要用户确认或换到另一个应用完成。

给出一站后停止，不因为知道后续步骤就自动执行整条链路。写入仍遵循各执行 skill 的确认边界。

## 模型推荐

主对话模型由用户在界面中选择，skill 无法切换。推荐时对照用户当前所用模型：已满足就说明无需切换；不满足且该 skill 没有子代理分流时，才建议切换。

| Skill | 主对话推荐 | 思考等级 | 子代理分流 |
| --- | --- | --- | --- |
| `ask-knowledge` | Gemini 4 Hydrogen | 低 | 无 |
| `mn-bridge` | Gemini 4 Hydrogen | 低 | 无 |
| `mn-review-collect` | Gemini 4 Hydrogen | 低–中 | 无，脚本化执行 |
| `mn-anki-reconcile` | Gemini 4 Hydrogen | 低–中 | 无，脚本化对账与快照执行 |
| `ob-capture-spark` | 泛闪念：Gemini 4 Hydrogen；领域/项目闪念（含术语质询）：Gemini 4 Neon | 低 / 中 | 无 |
| `mn-distill` | Gemini 4 Neon；Hydrogen 亦可 | 中–高 | 主对话为轻量档时，第 3 步候选生成与评审委派 `pro` |
| `mn-zettelkasten` | Hydrogen 或 Neon 即可 | 中 | 审查方案与新卡判断委派 `pro`（对标 Carbon） |
| `mn-audit` | Hydrogen 或 Neon 即可 | 中 | 阶段 1–2 脚本化扫描；阶段 3 语义改写与跨根建边委派 `pro`（对标 Carbon） |
| `ob-theme-review` | Gemini 4 Neon；深度批判与迁移场景用 Carbon | 中–高 | 无，多轮问答必须在主对话 |
| `ob-topic-output` | Hydrogen 或 Neon 即可 | 中 | 结构方案与正文起草委派 `pro`（对标 Carbon） |

- **默认组合**：主对话常驻 Hydrogen，四个分流 skill（`mn-distill`、`mn-zettelkasten`、`mn-audit`、`ob-topic-output`）自动借用 `pro` 子代理；`ob-theme-review` 与涉及领域/项目术语质询的 `ob-capture-spark` 建议手动切到 Neon。
- **档位含义**：`pro` 是运行环境提供的最强子代理档，不保证固定对应某个具体型号。子代理调用不能单独设置思考等级；思考等级只对主对话生效。
- **非 Antigravity 环境**：其他运行环境没有指定档位的子代理时，三个分流 skill 由主对话直接执行，此时按 Carbon 级推荐主对话模型。
