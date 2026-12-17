# 跨网共享协议与外部节点适配契约

本文件为知识技能网络的跨节点共享协议单一事实源，承载阶段边界、开放问题三分流、跨节点协作规则，以及外部第三方节点（`socratic-tutor`、`deep-research`）的唯一 Obsidian Vault 接入契约。第三方技能保持上游原样可升级，不修改其源码。

## 1. 阶段边界（Phase Boundaries）

跨阶段切换时显式判断沿用还是清理上下文，避免审卡与补读噪音污染写作或闭卷自测：

- **Continue（留在本会话）**：
  - `mn-zettelkasten` / `mn-audit` 收尾顺手跑 `ob_mn_sync_check.py`；
  - 在 OB 五技能（`ob-capture-spark`、`ob-hypothesis`、`ob-topic-output`、`ob-theme-review`、`ob-reading-guide`）或 `socratic-tutor` 收尾内联拉起 `ob-glossary` 落盘边界词；
  - 调用 `ob-capture-spark` 记 1 条闪念/提醒；
  - `ob-reading-guide` 前置选材环节内联委派 `deep-research` 补缺。
- **新开会话 / `/clear`（隔离上下文）**：
  - 转向 `socratic-tutor`（闭卷掌握度训练，避免原文残留破坏提取）：只交接「目标课题/指引路径 + 对应 `GLOSSARY.md` 路径 + 可选 `save state` 进度块」。
  - 转向 `ob-topic-output`（新建或增量改写课题）或 `ob-theme-review`（开卷思辨与跨课题对撞）：只交接「目标 OB 文件路径 + 相关 MN 根 UUID」，由 `ob_mn_sync_check.py` 确定性重拉差集。

## 2. 课题 `## 开放问题` 拉式触发与三分流总则

`05_Study/` 中的 `## 开放问题` 不是待办清单，平时静置，仅在 4 个时机拉动：

1. 被项目或现实问题倒逼时拎出阻塞项；
2. 开始新一轮阅读或 `mn-distill` 前作为阅读探针；
3. MN 生长触发 Delta Sync 时由 `ob-topic-output` 自动消解；
4. `ob-theme-review` 压力测试或休眠扫描时核对核心缺口、消解旧条目、增补新开放问题，或集中清 `[MN待办]`。

按标签直达对应站点，**不回抄到 `ob-capture-spark`**：

| 标签 | 目标站点 | 闭环后回流 |
| --- | --- | --- |
| `材料缺口` | `mn-distill`（尚无材料清单时先走 `ob-reading-guide` 前置选材） | 经 `ob-topic-output` 增量消解或修订课题 |
| `待证假设` | `ob-hypothesis` | 结案后沉淀 MN 并经 `ob-topic-output` 回流修订课题 |
| `[MN待办]` | `mn-zettelkasten`（局部修补）/ `mn-audit`（跨根存量治理） | 经 `ob-topic-output` 增量消解 |

## 3. 全网共守跨节点规则

- **MarginNote 实时唯一事实源与写权隔离**：MarginNote 知识树严格只以 MN 知识库内实时数据为准，经 `mn-bridge`、`~/.gemini/config/skills/ob-topic-output/scripts/ob_mn_sync_check.py` 与 `~/.gemini/config/skills/ob-topic-output/scripts/mn_live_query.py` 实时读取，不生成或读取离线快照。OB 侧技能不越权改写 MN，发现的知识树结构债或需核查 PDF 原页的疑点统一记为 `[MN待办]`，交由 `mn-zettelkasten` / `mn-audit` 处理。
- **MN 摘录与分工边界**：材料尚未形成可回溯摘录时先回 MarginNote 阅读摘录再制卡；日常 `inbox` 准入与单 topic 局部修补走 `mn-zettelkasten`，涉及多个顶层根的存量结构债或跨领域连通度诊断走 `mn-audit`（排除 `inbox`）；复习卡组导入 Anki 后怀疑双端删改漂移或孤立卡时走 `mn-anki-reconcile`。
- **底层受控术语库唯一写入源（Vocabulary underneath）**：全库仅 `ob-glossary` 写入 `07_Resource/术语/`（`GLOSSARY.md`、`GLOSSARY-MAP.md` 与 `03_Area/`、`04_Project/` 目标页挂接），领域级与项目级统一执行严格「边界/消歧」门槛（排除教科书通识词与机制长解释）。OB 五技能命中 `_Avoid_` 词、定义冲突或新边界词时**即时内联拉起 `ob-glossary`** 落盘后回到原主流程；`socratic-tutor` 的收尾统一拉起规则见 §4.1。
- **闪念沉淀克制与课题准入**：新闪念先入 `06_日志/YYYY-MM-DD.md`（经 `ob-capture-spark`，领域/项目闪念对齐两级术语库并结合目标现状润色），不因一句话新鲜就自动建课题；主题理解已有明确结论与证据后才进入 `ob-topic-output`（输出中允许保留已标注的理解缺口）。

## 4. 外部节点 Obsidian Vault 接入契约（唯一 Adapter）

### 4.1 `socratic-tutor`（闭卷掌握度训练）

- **触发时机**：课题处于 S2（`生长中` 但闭卷讲不清/无法独立推理）、阅读指引处于 G2（底座/精狙已读但脱离文档不会独立按清单排查）、S4 久未用复测，或 `ob-theme-review`「逃生门｜理解自检」判定核心机制仍处 L0–L3 时。
- **入口必传材料（须新开会话 / `/clear`）**：
  1. **考纲来源**：对应 `05_Study/S*.md` 的 H2 主张链，或 `07_Resource/Personal/*阅读指引.md` 的 `4.1/4.2` 清单 + `支柱二/三` 红线边界（结合活跃 `04_Project/`、`03_Area/` 真实约束出题）；
  2. **术语约束**：经 `07_Resource/术语/GLOSSARY-MAP.md` 定位的对应两级 `GLOSSARY.md`（项目级优先于领域级）；
  3. **可选续接**：上次导出的 `save state` 进度块。
- **禁写红线**：
  - 仅在对话中完成闭卷训练与评分，不写入 `05_Study/`、`07_Resource/Personal/`、`07_Resource/术语/`、`08_假设/` 或 MarginNote；
  - 训练进度块（`save state`）在对话中导出供下次续接，不写入 `05_Study/` 常青课题文件；
  - 训练中暴露术语冲突、混称或新边界词时，先用规范词温和纠偏并在心智清单暂记，保持闭卷提取连贯。
- **产出回流去向**：
  - 核心机制闭卷达 `L4` 并通过综合检验 → 课题转 S3（新开会话交 `ob-theme-review` 压力测试），指引转 G3（交 `ob-reading-guide` 模式 3 反哺或 `ob-topic-output` 立常青主张）；
  - 暴露的盲区与缺口分流：指引盲区 → `4.3` 卡点队列（`ob-reading-guide` 模式 3）；课题缺口按第 2 节三类标签回流 `mn-distill` / `ob-hypothesis` / `mn-zettelkasten` / `mn-audit`；
  - 暂记的术语冲突/新边界词 → 待当前子技能或本轮训练收尾时，统一拉起 `ob-glossary`（模式 1）确认落盘。

### 4.2 `deep-research`（前置选材与缺口补全）

- **触发时机**：仅有实际问题/主题、尚无材料清单，或 `ob-reading-guide` 检索 `07_Resource/Personal/` 未命中且本地三源存量不足/缺少全局底座时（作为 `ob-reading-guide` 模式 1 的前置补缺环节）。
- **入口必传材料（Continue 留在本会话委派）**：
  1. **问题与检索锚点**：具体工作问题/主题、对应经典领域名称与 2–3 个检索关键词；
  2. **本地三源存量盘点结果**：`MarginNote` 已有书库（`mn-bridge` 可用时）、`07_Resource/Clips/` 已有剪藏（按 `T1` 一手官方/核心构建者长文 > `T2` 深度工程复盘 > 过滤杂谈分层）与 `05_Study/` 相关课题，明确存量与缺口；
  3. **领域选材口径**：经典学科优先综述论文、经典教材目录与行业标准；前沿快演进领域（如 AI Agent / 工程工具链）优先一线厂商官方工程博客、核心构建者长文与权威架构文档。
- **禁写红线**：
  - 仅执行只读外部检索与材料筛选，**不直接写入** Obsidian Vault（`07_Resource/Personal/`、`07_Resource/Clips/`、`05_Study/`）或 MarginNote；
  - 不凭记忆编造书单、章节或页码；尚未拿到原文目录/全文的材料必须显式标注「待核验具体章节/页码」。
- **产出回流去向**：
  - 交付经分层筛选的**候选短名单**（1–2 篇全局底座 + 3–5 篇按需专项材料，附真实出处与选材理由）；
  - 待用户勾选确认（建议将选中的外部博文剪藏进 `07_Resource/Clips/` 或导入 MarginNote 获取真实目录/页码）后，回流进入 `ob-reading-guide` 模式 1 编排架构师式阅读指引。
