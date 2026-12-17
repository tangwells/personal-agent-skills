---
name: ask-knowledge
description: 判断个人知识处理或单篇课题/阅读指引学习当前卡在哪一状态，并路由到阅读指引、蒸馏、连接、存量体检、原子复习、Anki 对账、闭卷掌握度训练、主题思辨与涌现、课题输出或闪念回流。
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
    ├── 架构师式阅读指引：07_Resource/Personal（ob-reading-guide，无书单时先盘点 MN/Clips/OB 三源存量 + deep-research 补缺确认，再新建/重构认知地图；实战查读哪几页、开工/黑盒验收清单与卡点反哺）
    ├── 常青课题综合与重构：05_Study（ob-topic-output，雏形 → 生长中 → 常青；H2 主张句 API 与行内双链）
    ├── 闭卷掌握度训练：以 05_Study H2 主张链或阅读指引验收清单作考纲（socratic-tutor，遵循术语库将核心机制闭卷练至 L4，进度块不写 05_Study/）
    ├── 主题思辨与涌现：开卷压力测试、跨课题对撞、项目投射与休眠扫描（ob-theme-review，可承接 Weave 推送；增量分流至 05_Study 开放问题/双链、08_假设、06_日志，经 ≥2 轮独立对抗追问通过可晋级「常青」）
    ├── 假设验证：08_假设（ob-hypothesis，结案后沉淀 MN 并回流修订关联课题）
    ├── 领域 / 项目联动：03_Area、04_Project（沿 [[课题]] 与 Project/* 标签汇总）
    └── 新问题 / 项目闪念：06_日志/YYYY-MM-DD 每日日志（按领域/项目两级术语库润色，支持 #H2 锚点） → 回到阅读、蒸馏、假设或项目推进
```

连接与原子复习（Anki 防遗忘）并列，不存在“必须先做完其中一条”的默认顺序；三层复习严格分工：单卡防遗忘归 Anki（`mn-review-collect`），整体闭卷内化到能独立运用（L4）归 `socratic-tutor`，开卷碰撞、压力测试与知识涌现归 `ob-theme-review`（需至少具备部分常青课题或已连接主张，但不要求整棵知识树完成）。

## 单篇学习状态机（课题 / 阅读指引）

当用户携带具体 `05_Study/` 课题或 `07_Resource/Personal/` 阅读指引询问下一步该用哪个 skill 时，执行两步确定性落位：

1. **先只读目标文件的可观测状态信号**：课题读 frontmatter `状态`、顶部 MN 入口、H2 主张链与 `## 开放问题`；阅读指引读 `architect`/`legacy` 格式、冷启动底座勾选状态、第 4 节清单与 `4.3` 卡点队列。
2. **唯一状态路由**：文件信号已唯一锁定状态（如 `S0`、`G0`）时直接指定技能；文件已就绪时，结合用户已述掌握度（仅在无法区分 `S1/S2/S3` 或 `G1/G2/G3` 时追问 1 个最小问题：“现在能否脱离笔记独立推演/按清单排查？”）落位到下表唯一状态并给出下一站。

### 课题学习状态机（标的：`05_Study/S*.md`）

| 状态 | 可观测信号 + 掌握度 | 指定技能 | 跃迁条件 |
| --- | --- | --- | --- |
| **S0 缺材料 / 未成网** | 无课题、`雏形` 且未绑定 MN 入口，或存在阻塞性 `材料缺口` | 缺选材 → `ob-reading-guide`；待拆卡 → `mn-distill` → `mn-zettelkasten`；MN 已成网待写文 → `ob-topic-output` | 补齐 MN 硬绑定并立起首批 H2 主张，转 `生长中`（→ S1/S2） |
| **S1 原子易忘** | 已拆卡 / `生长中`，但单条概念、定义或公式记不住 | `mn-review-collect`（入 Anki；双端漂移走 `mn-anki-reconcile`） | 单卡能稳定回忆（→ S2） |
| **S2 看懂未内化（L0–L3）** | `生长中`（H2 主张链已立），但闭卷讲不清或无法独立推理/应用 | `socratic-tutor`（以本课题 H2 主张链为考纲、遵循 `GLOSSARY-MAP.md` 术语；**新开会话/清上下文**） | 核心机制闭卷达 `L4`；暴露缺口按 `材料缺口`/`待证假设`/`[MN待办]` 分流（→ S3） |
| **S3 已内化待压力测试（≥L4）** | `生长中` 且核心机制已能独立运用，需检验隐藏前提、跨课题/项目碰撞或拍板晋级 | `ob-theme-review`（模式 A/B/C；**新开会话**） | 经受 ≥2 轮独立对抗追问且无阻塞反例 → 晋级 `常青`（→ S4）；修订正文 → `ob-topic-output`；硬反例 → `ob-hypothesis` |
| **S4 常青复用** | `状态: 常青`（含 Weave 推回） | 跨课题碰撞/项目投射 → `ob-theme-review`（模式 B/C）；MN 新增触发差集 → `ob-topic-output`；久未用退化 → 回 S2 `socratic-tutor` 复测 | 持续演化或拉动 `## 开放问题` |

### 阅读指引学习状态机（标的：`07_Resource/Personal/*阅读指引.md`）

| 状态 | 可观测信号 + 掌握度 | 指定技能 | 跃迁条件 |
| --- | --- | --- | --- |
| **G0 无指引 / 旧格式** | 尚无对应指引，或 `scan_guides.py index` 识别为 `legacy` | `ob-reading-guide`（模式 1：先三源盘点 + `deep-research` 选材，再新建/重构为 `architect`） | 生成 `[architect]` 指引并通过 `verify`（→ G1） |
| **G1 底座未建 / 实战拉动** | `architect` 指引就绪；冷启动底座仍有 `- [ ]`，或白天遇卡点/开工交付前需查表 | 查精狙 2–3 页 → `ob-reading-guide`（模式 2）；拉 `4.1/4.2` 清单 → `ob-reading-guide`（模式 4）；读完片段要拆卡 → `mn-distill` | 底座读通或完成 30 分钟精狙拆解（→ G2 或 G3） |
| **G2 读完但闭卷不稳（L0–L3）** | 底座/精狙已读，但脱离指引说不清原理、不会独立用 `4.1/4.2` 清单与 `支柱二/三` 红线做判断 | `socratic-tutor`（以 `4.1/4.2` 清单 + `支柱二/三` 红线边界为考纲，结合活跃 `04_Project`/`03_Area` 约束出题；**新开会话**） | 脱离文档独立识别陷阱与边界达 `L4`；新盲区记入 `4.3` 队列（→ G3） |
| **G3 拆解反哺 / 资产升级** | 完成 30 分钟拆解、实战排错或闭卷训练产出新判断标准 | 反哺指引本身 → `ob-reading-guide`（模式 3）；立常青主张 → `ob-topic-output`（转入课题状态机 S2/S3）；待证业务判断 → `ob-hypothesis` | 完成回填校验，回 G1 供项目拉动或转入课题演化 |

## 按处境选路

| 用户当前处境 | 下一站 | 建议完成条件 |
| --- | --- | --- |
| 遇到实际问题想查该读哪几页，或尚无书单想按问题选材建认知地图 | `ob-reading-guide`（未命中/无书单时先盘点 MN/`07_Resource/Clips`/`05_Study` 三源存量 + `deep-research` 补缺） | 命中时完成四段式症状定位；未命中/无书单时交付经用户勾选的候选短名单（1–2 底座 + 3–5 按需），再编排指引 |
| 已有论文/书单或旧指引想新建/重构架构师式阅读指引，或要调取开工/黑盒验收清单、反哺卡点 | `ob-reading-guide` | 完成指引新建/重构（未核验原文者标「待核验具体章节/页码」）、清单调取或单文件卡点反哺 |
| 已读完或摘录一段材料，准备形成原子卡 | `mn-distill` | 材料范围、制卡目的和候选批次明确 |
| 候选卡已在知识树 inbox，等待准入或组织 | `mn-zettelkasten` | 完成只读审查，或用户确认后形成命题簇并落位 |
| 存量知识树结构混乱、孤立根多或需按规范周期体检重构 | `mn-audit` | 输出 HTML 体检报告并选批，单批完成校验、版本点执行与回读 |
| 要把已生成的卡片送入间隔复习 | `mn-review-collect` | 复习卡组完成归集并通过集合校验 |
| MarginNote 复习卡组与 Anki 镜像存在差异或需清理孤立卡 | `mn-anki-reconcile` | 完成双向 GUID 对账，并在明确授权后清理失效 Anki 笔记 |
| 课题已到 `生长中` 或阅读指引已读完底座/精狙，但闭卷讲不清、脱离笔记不会独立推理或按验收清单排查（S2 / G2） | `socratic-tutor`（考纲取该课题 H2 主张链或阅读指引 `4.1/4.2` + `支柱二/三`，遵循 `GLOSSARY-MAP.md` 术语） | 核心子机制闭卷达 `L4` 并通过综合检验；进度块不写 `05_Study/`，暴露的误区/盲区回流 `4.3`/开放问题/假设卡/`[MN待办]` |
| Weave 推回旧课题想跨课题/项目碰撞、想激发新闪念与反例、定期扫描休眠资产，或压力测试已内化（≥L4）的 `生长中` 课题能否晋级 `常青`（S3 / S4） | `ob-theme-review` | 选定碰撞模式完成开卷思辨，增量按边界分流至开放问题/双链/假设卡/闪念；经 ≥2 轮独立对抗追问通过可拍板晋级 `常青` |
| 刚完成知识树生长或准备推进项目，想排查 MN 新增内容对 OB 课题/项目的影响 | `ob-topic-output`（先只读运行 `scripts/ob_mn_sync_check.py`） | 得出 P0/P1/未绑定候选与受影响 `04_Project` 清单，按需进入增量重构或记入日志 |
| 要把已连接知识写成常青课题、为高频概念建 `雏形` 卡，或增量重构已有课题 | `ob-topic-output` | 课题具备双层 API 标题、自然论证散文、脚注溯源与行内双链（首次合入补齐 MN 入口并转 `生长中`） |
| 有需要证伪检验的未验证判断或待推进/结案的假设 | `ob-hypothesis` | 完成假设晋升、判定标准挑战、证据记录或结案回流（MN + 关联课题） |
| 要推进课题 `## 开放问题`（被项目倒逼、阅读前选探针、准备晋级 `常青` 或集中清 `[MN待办]`） | 按标签直达：`材料缺口` → `mn-distill`；`待证假设` → `ob-hypothesis`；`[MN待办]` → `mn-zettelkasten` / `mn-audit` | 完成对应闭环后经 `ob-topic-output` 增量消解或修订课题 |
| 出现值得保留的新问题、项目判断、方案假设或待研究方向 | `ob-capture-spark` | 闪念进入当日日志（领域/项目闪念完成两级术语质询与润色），并明确下一站 |
| MarginNote 连接、授权或能力读取失败 | `mn-bridge` | 只在连接层诊断，不绕过运行时规程 |

## 分支规则

- 只有实际问题、尚无材料清单（或查 `07_Resource/Personal/` 未命中）时，不凭记忆直接编书单与页码；先盘点 `mn-bridge`（可用时）、`07_Resource/Clips/`（按一手官方/工程复盘分层过滤杂谈）与 `05_Study/` 三源存量，缺口交由 `deep-research`（经典学科找综述/教材/标准，前沿工程找一线官方博客与核心长文）筛出候选短名单，待用户勾选确认（建议剪藏进 `Clips/`）后再进入 `ob-reading-guide` 模式 1 编排，尚未拿到原文的材料显式标注「待核验具体章节/页码」。
- 材料尚未形成可回溯的摘录时，回到 MarginNote 的阅读与摘录场景；先建立材料边界，再制卡。
- 卡已经生成但还没有连接时，可以并行进入 `mn-zettelkasten` 和 `mn-review-collect`。不要因为其中一个通道未完成而阻塞另一个。
- 日常 `inbox` 准入或单个 topic 的局部修补走 `mn-zettelkasten`；涉及多个顶层根的存量结构债、跨领域连通度诊断或按旧规范分批治理走 `mn-audit`（排除 `inbox`）。
- 复习卡组归集完成并导入 Anki 后，若怀疑双端存在删改漂移或孤立卡，进入 `mn-anki-reconcile` 做 GUID 级对账。
- 单卡防遗忘与到期提取归 Anki（`mn-review-collect`）；整体机制闭卷内化与实战推理训练归 `socratic-tutor`（优先以对应 `05_Study/` H2 主张链或阅读指引 `4.1/4.2` 验收清单 + `支柱二/三` 为考纲、遵循 `GLOSSARY-MAP.md` 两级术语，进度块不写 `05_Study/`，暴露的误区按开放问题/假设卡/`[MN待办]`/`4.3` 队列分流）；Weave 负责将旧课题推回视野，`ob-theme-review` 专职开卷思辨、跨课题对撞与知识涌现（其「逃生门｜理解自检」若发现核心机制仍处 L0–L3，应改走 `socratic-tutor`）。
- 主题理解已有明确结论和证据后，才进入 `ob-topic-output`；输出中可以保留已标注的理解缺口。
- 闪念先进入 `06_日志/YYYY-MM-DD.md` 的当日日志（涉及领域或项目时按 `07_Resource/术语/` 两级 `GLOSSARY.md` 质询术语并结合目标现状润色），不因为一句话新鲜就自动创建课题。只有当用户要发展它时，才进入阅读、蒸馏、主题思辨或项目规划。
- 先在 Obsidian 建好大纲或 `状态: 雏形` 占位卡但尚未挂 MN 链接的课题，在 `ob_mn_sync_check.py` 中会通过 `aliases` 与标题软匹配为“未绑定候选”；首次经 `ob-topic-output` 增量合入时补写顶部 MN 入口即转正为硬绑定追踪，并将 `雏形` 晋升为 `生长中`。`生长中 → 常青` 须经用户拍板（原则上经 `ob-theme-review` 压力测试或项目/假设验证）。
- **课题 `## 开放问题` 的拉式触发与三类分流**：开放问题不是待办清单，平时静置，仅在 4 个时机拉动——(1) 被项目或现实问题倒逼时拎出阻塞项；(2) 开始新一轮阅读/`mn-distill` 前作阅读探针；(3) MN 生长触发 Delta Sync 时由 `ob-topic-output` 自动消解；(4) `ob-theme-review` 压力测试或休眠扫描时核对核心缺口、消解旧条目或增补新开放问题，或集中清 `[MN待办]`。按 `材料缺口`（`mn-distill`）、`待证假设`（`ob-hypothesis`）、`[MN待办]`（`mn-zettelkasten`/`mn-audit`）直达对应站点，不回抄到 `ob-capture-spark`。
- **MN 数据唯一事实源**：MarginNote 知识树严格只以 MN 知识库内实时数据为准，经 `mn-bridge` 实时读取（`ob_mn_sync_check.py` 与 `ob-topic-output/scripts/mn_live_query.py`），不生成或读取离线快照。OB 侧技能不越权改写 MN，发现的知识树结构债或需核查 PDF 原页的疑点统一记为 `[MN待办]`，交由 `mn-zettelkasten` / `mn-audit` 处理。

## 阶段边界（Phase Boundaries）

跨阶段切换时显式判断沿用还是清理上下文，避免审卡与补读噪音污染写作或自测：

- **Continue（留在本会话）**：`mn-zettelkasten` / `mn-audit` 收尾顺手跑 `ob_mn_sync_check.py`，或调用 `ob-capture-spark` 记 1 条闪念/提醒，直接留在当前会话做完。
- **新开会话 / `/clear`（隔离上下文）**：转向 `socratic-tutor`（闭卷掌握度训练，避免原文残留破坏提取，只交接「目标课题/指引路径 + 对应 `GLOSSARY.md` 路径 + 可选 `save state` 进度块」）、`ob-topic-output`（新建或增量改写课题）或 `ob-theme-review`（开卷思辨与跨课题对撞）时，新开会话或 `/clear`，后两者**只交接「目标 OB 文件路径 + 相关 MN 根 UUID」**，由 `ob_mn_sync_check.py` 确定性重拉差集。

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
| `ob-reading-guide` | 查指引/调清单/记卡点：Gemini 4 Hydrogen；前置选材、新建或重构架构师式指引：Gemini 4 Neon | 低 / 中–高 | 检索由脚本执行；无书单/未命中时前置选材委派 `deep-research` |
| `mn-distill` | Gemini 4 Neon；Hydrogen 亦可 | 中–高 | 主对话为轻量档时，第 3 步候选生成与评审委派 `pro` |
| `mn-zettelkasten` | Hydrogen 或 Neon 即可 | 中 | 审查方案与新卡判断委派 `pro`（对标 Carbon） |
| `mn-audit` | Hydrogen 或 Neon 即可 | 中 | 阶段 1–2 脚本化扫描；阶段 3 语义改写与跨根建边委派 `pro`（对标 Carbon） |
| `socratic-tutor` | Gemini 4 Neon | 中–高 | 无，多轮诊断、追问与评分必须在主对话 |
| `ob-theme-review` | Gemini 4 Neon；跨课题深度对撞与反例思辨用 Carbon | 中–高 | 无，多轮思辨必须在主对话 |
| `ob-topic-output` | Hydrogen 或 Neon 即可 | 中 | 结构方案与正文起草委派 `pro`（对标 Carbon） |

- **默认组合**：主对话常驻 Hydrogen，四个分流 skill（`mn-distill`、`mn-zettelkasten`、`mn-audit`、`ob-topic-output`）自动借用 `pro` 子代理；`socratic-tutor`、`ob-theme-review` 与涉及领域/项目术语质询的 `ob-capture-spark` 建议手动切到 Neon。
- **档位含义**：`pro` 是运行环境提供的最强子代理档，不保证固定对应某个具体型号。子代理调用不能单独设置思考等级；思考等级只对主对话生效。
- **非 Antigravity 环境**：其他运行环境没有指定档位的子代理时，三个分流 skill 由主对话直接执行，此时按 Carbon 级推荐主对话模型。
