---
name: ask-knowledge
description: 判断个人知识处理或单篇课题/阅读指引学习所处节点，并路由到对应的 MN/OB 技能或外部训练/选材节点。
disable-model-invocation: true
---

# 问知识流程

先判断用户当前所处节点再选路；在说明某个 skill 的细节或建议跳过阶段前，读取该 skill 的 `SKILL.md`。

## 按需参考

- **携带具体 `05_Study/` 课题或 `07_Resource/Personal/` 阅读指引问下一步** → 先读 `~/.gemini/config/skills/ask-knowledge/references/learning-state-machines.md`（S0–S4 / G0–G2 确定性落位与三层复习分工）。
- **涉及阶段切换交接物、`## 开放问题` 三分流、MN 实时源/术语库全局规则、小微补拆快轨，或接入外部节点 `socratic-tutor` / `deep-research`** → 先读 `~/.gemini/config/skills/ask-knowledge/references/shared-protocols.md`（唯一协议与 Adapter 契约）。

## 主地图

```text
MarginNote 原书 / 文献（由 `MN与Anki负责人` 承接，私有技能目录 `~/.orca/bots/mn-anki/skills/`；连接诊断：mn-bridge）
└── 拆书、蒸馏与整理（MarginNote + Anki）
    ├── 定向拆书与签章直写（mn-dissect：PDF / 剪藏转 PDF 上传 → 底座/卡点先回 2–3 页暖调纸本 HTML 5 分钟初读门禁（若触发）→ 知识质检官隔离盲审签章直写（--accept-default，仅按需或触发反向反馈门时渲染评审页）→ 落库后不等蒸馏即刻并行回传深链反哺 + 按 Topic 接力 mn-distill）
    ├── 摘录 → AI 制卡（mn-distill；含自产综合/反例/实操配方/假设结案受控子模式 `sourceSkill: "mn-self-card"`，落当年专属自产子脑图 + `#from/<topicId>` 优先级放行，默认 `skipInbox: true`，经主人逐卡确认 + 质检官轻量终审签章）
    ├── 闪卡质量诊断（mn-card-diagnose：回溯父摘录与同源兄弟卡整体分析 → 主人拍板 + 质检官轻量终审签章原地重构/删冗余卡 → 删卡/合并跨 Bot 联动核查修补 05_Study/ 失效脚注）
    ├── 连接（知识树与六类关系）：日常增量 mn-zettelkasten ｜ 周期存量体检 mn-audit
    └── 原子复习（与连接并行）：分色归集 mn-review-collect（浅绿同名卡组为主，共享「渐进学习」降级退场）｜ Anki 镜像对账 mn-anki-reconcile

连接产出 ──▶ 只读影响面检查（ob_mn_sync_check.py）
                ├── P0 命中活跃课题/项目、冲突或未绑定候选 → ob-topic-output
                ├── P1 单条启发/反例 → ob-capture-spark（06_日志）
                └── P2 未挂载课题/项目 → 静默留在 MN 与 Anki

复用与治理（Obsidian + 外部节点）
    ├── 衔接式阅读指引（问题↔知识，07_Resource/Personal）：ob-reading-guide（`guide_format: bridge`；无书单/未命中时三源盘点 + deep-research 补缺）
    ├── 常青课题综合（05_Study）：ob-topic-output（雏形 → 生长中 → 常青；含膨胀诊断 ob_study_lint.py --only bloat 与受控拆分 split-sop.md）
    ├── 原版对话训练（外部）：socratic-tutor（上游原版不改；只接 `05_Study/` 当前 H2 主张链；`queue` 纯按优先级/到期排序；自动存原版 `save state` 纯文本，混合终测通过转 S3，常青压测后 `graduate`）
    ├── 主题思辨与涌现（开卷压力测试/orca-ir-queue/晋级常青）：ob-theme-review
    ├── 假设验证（08_假设）：ob-hypothesis（结案沉淀 MN 并回流课题）
    ├── Area 活基线巡检与签核（03_Area）：ob-area-audit（周/月/季只读巡检、回写拦截与熔断）
    ├── 新问题 / 项目闪念（06_日志）：ob-capture-spark（对齐两级术语库）
    ├── 闪念子脉络归树与建链建议（只读）：ob-spark-zettelkasten（输出 sparktree-organize-v1 供 orca-sparktree 确认落盘）
    ├── 开工 / 写 `SPEC` 前的主干对齐：in-your-own-words（只读 1–3 段线性复述，按需查词静默对齐规范词）
    ├── 多轮迭代后 / 大里程碑收尾的代码库瘦身（按需只读）：lean-code-audit（仅输出删、合并或替换为标准库的行动清单）
    ├── 待拍板问题 / 未定边界 / 术语歧义：grilling（`/grill-me`，同会话 `Continue` 逐轮拍板）
    └── 底层受控术语库（07_Resource/术语）：ob-glossary（唯一写入源；OB 五技能与显式冲突时按需内联）
```

## 按处境选路

| 用户当前处境 | 下一站 | 完成标准 |
| --- | --- | --- |
| 实战查读哪几页、反哺卡点，或新建/激活/瘦身重构衔接式阅读指引 | `ob-reading-guide` | 完成三段式定位、单文件反哺或 `bridge` 指引校验 |
| 仅有问题无书单，或本地三源存量不足需外部检索权威底座与一手长文 | `deep-research`（经 `ob-reading-guide` 前置路由委派） | 交付经用户勾选的候选短名单（1–2 底座 + 3–5 按需，附真实出处） |
| 已确定阅读指引底座/卡点材料或剪藏，不便手开 MN，需定向拆书并衔接蒸馏 | `mn-dissect`（交办 / `@MN与Anki负责人`） | 5 分钟一手原文暖调纸本初读门禁（若触发）→ 知识质检官隔离盲审签章直写（`--accept-default`，仅按需或触发反向反馈门时渲染评审页）→ 落库后不等蒸馏即刻并行回传深链反哺 + 按 Topic 接力 `mn-distill`（或反向反馈材料缺口） |
| 已读完或摘录一段材料，或需沉淀无单一原书母卡的自产综合/反例/实操配方/假设结案卡 | `mn-distill`（交办 / `@MN与Anki负责人`；自产卡走 `sourceSkill: "mn-self-card"`） | 材料范围、制卡目的与候选批次确认入池；自产卡落当年专属自产子脑图 + `#from/<topicId>` 放行（默认 `skipInbox: true`），经主人逐卡确认 + 质检官轻量终审签章 |
| Anki/MN 闪卡质量不佳、高频遗忘/被暂停，或需清理冗余/问题卡 | `mn-card-diagnose`（交办 / `@MN与Anki负责人`） | 回溯父摘录与同源兄弟卡整体分析 → 主人拍板 + `知识质检官` 轻量终审签章后原地重构/删冗余卡；若删卡/合并则跨 Bot 联动 `知识管理主管` 核查修补 `05_Study/` 失效脚注 |
| 候选卡已在知识树 inbox，等待准入、聚类或挂接六类关系 | `mn-zettelkasten` | 完成只读审查，或确认后成簇落位并回读 |
| 存量知识树结构混乱、孤立根多或需按规范周期体检重构 | `mn-audit` | 输出 HTML 报告并选批，单批校验、执行与回读完成 |
| 把已完成摘录/制卡送入间隔复习卡组 | `mn-review-collect` | 复习卡组完成分色归集与集合校验（浅绿同名卡组为主，共享「渐进学习」降级退场） |
| MarginNote 复习卡组与 Anki 镜像存在删改漂移或孤立卡 | `mn-anki-reconcile` | 完成双向 GUID 对账，并在授权后清理失效 Anki 笔记 |
| MarginNote 连接、授权或底层能力读取失败 | `mn-bridge` | 在连接层完成诊断，不绕过运行时规程 |
| 刚完成 MN 生长查影响面，或要把已连接知识写成/增量重构 `05_Study/` 课题 | `ob-topic-output`（写文/重构**新开会话**；纯同步检查可 `Continue`） | 跑完 `ob_mn_sync_check.py` 或交付合规课题（首次合入转 `生长中`） |
| `05_Study/` 课题膨胀（核心 H2≥5 或正文≥7000 字）或需受控拆分迁链 | `ob-topic-output`（按 `ob-topic-output/references/split-sop.md`；**新开会话**） | `ob_study_lint.py`（`--only bloat`） + 蓝图拍板 → 质检盲审签章 → `ob_topic_apply.py`（`--split-manifest`） + `socratic_ir.py`（`migrate-split`） |
| 课题处于 S2（待开练/进行中），需按原版流程理解或通过混合终测 | `socratic-tutor`（**新开会话**；先跑 `~/.gemini/config/skills/ask-knowledge/scripts/socratic_ir.py queue`；`study` 读当前 H2 链，`guide` 只走阅读指引门禁） | 队列严格按 `(-businessPriority, nextReviewAt, itemId)` 排序并全量返回；暂停以 `record --saved-state-file` 保存原版纯文本并顺延 `+2d`，混合终测通过用 `--mastered` 转 S3（`+7d`）；`startedAt` 非空即课题级放行 Anki，`masteredAt` 只表示课题终测通过 |
| `orca-ir-queue` 推回旧课题跨课题/项目碰撞、扫描休眠资产，或 S3 课题 `dueS3[]` 待压测 | `ob-theme-review`（**新开会话**） | 完成开卷思辨与增量分流；经受独立对抗压测且主人拍板后可晋级 `常青`，回读后执行 `~/.gemini/config/skills/ask-knowledge/scripts/socratic_ir.py graduate` |
| 有待证伪判断需立假设卡、挑战判定标准、补证据或结案回流 | `ob-hypothesis` | 完成晋升/挑战/证据或结案沉淀（MN + 关联课题） |
| 例行周/月/季 Area 活基线巡检、排查回写拦截/依赖断链，或对 Area 签核/熔断 | `ob-area-audit` | 输出绿灯静音简报，获批签核/豁免/归档均经预览确认与回读 |
| 出现值得保留的新问题、项目判断或待研究方向 | `ob-capture-spark` | 闪念写入当日日志（领域/项目闪念对齐两级术语库）并明确下一站 |
| 需对单个孤立闪念或子脉络给出只读归树与树内五类关系挂接建议 | `ob-spark-zettelkasten`（亦由 `orca-sparktree` 触发） | 输出 3–8 行结论 + 唯一合法 `sparktree-organize-v1` JSON，待确认后落盘 |
| 新增/辨析/修订边界词、批量收割候选术语，或将项目术语晋升至领域级 | `ob-glossary`（亦由 OB 五技能或实际术语冲突按需内联） | 通过「边界/消歧」门槛，三处同步落盘且 `glossary_tool.py` 校验零错 |
| 开工、改文档或进入 `/grill-me` 前，只把原始需求对齐成主干（查词仅静默规范用词） | `in-your-own-words` | 线性复述经用户确认主干对齐；待决边界与歧义统一交接 `/grill-me` |
| 多轮 AI 迭代后、大里程碑收尾或配合 `/improve-codebase-architecture`，需要按需检查代码冗余 | `lean-code-audit`（仅手动调用、只读） | 输出含路径、行号、原因与验证命令的删/合并/替换为标准库行动清单 |
| 存在待拍板问题、未定边界或术语歧义，需要逐轮拍板 | `grilling`（`/grill-me`，同会话 `Continue`） | 设计树所有分支完成拍板，用户确认达成共享理解 |

## 统筹输出纪律

先读用户已给的对象、目标与现状再推荐唯一路径；仅当两个入口同样合理且会明显改变后续工作时，追问 1 个最小问题。每次推荐必须给出：

1. 当前所处节点（具体课题/指引需落位到 S0–S4 / G0–G2）；
2. 下一站 skill、所需输入及会话策略（转向 `socratic-tutor` / `ob-theme-review` / `ob-topic-output` 写文用 `新开会话`，其余默认 `Continue`）；
3. 本阶段完成标准；
4. 推荐的主对话模型、思考等级及子代理分流（对照当前模型：已满足则无需切换）；
5. 需用户确认或切到其他应用完成的动作。

除命中共享协议 §3「小微补拆快轨」的默认串联授权外，给出一站后即停止，不自动串跑整条链路；所有写入遵循目标 skill 的确认边界。

- **口语“下一个待处理阅读点”默认口径**：当用户询问“下一个待处理的阅读点是啥”或类似口语化问题时，默认运行 `~/.gemini/config/skills/ask-knowledge/scripts/socratic_ir.py queue`（经 `orca-ir-queue` CLI），取截至今日到期的活跃 `study` 与 `guide` 主列表，严格按 `(-businessPriority, nextReviewAt, itemId)` 返回榜首；到期 S3 课题只在 `dueS3[]` 单列，不混入主列表。
- **拆书早触发并行反哺**：`mn-dissect` 经 `知识质检官` 签章落库后，不等下游 `mn-distill` 完成，即刻并行回传深链触发 `ob-reading-guide` 反哺、`orca-ir-queue` 归档与精简候选 `05_Study/` 课题清单。
- **概念卡壳双查**：主人反馈某张 MN/Anki 卡中的概念看不懂、疑似缺前置时，先用 `~/.gemini/config/skills/ob-topic-output/scripts/mn_live_query.py` 与 Vault 检索将每个陌生概念一分为二：已入库但跨语境断联，直接白话唤起 + 指向既有课题，不重复建卡；库内真缺口，先查 `07_Resource/Clips/` 与 MN 存量原文有无现成段落，优先走小微补拆快轨定点补拆，不盲目外部搜新书。

## 模型推荐与治理分层

主对话模型由用户在界面选择，仅在当前模型不满足且无子代理分流时建议切换（与 `skill-graph.json` 对齐）；**四层模型与去人工评审治理标准**：
- **L0 确定性脚本**：机械校验 / 验签 / 台账对账，纯 Python/Shell 脚本（**0 Token**）。
- **L1 专用 OCR**：本地免费 Ollama `GLM-OCR`。
- **L2 全部执行类工作**：代码实现、单测、脚本编写调试、`SKILL.md` 批量改造、HTML UI、重构、仓库级检索排查与本地工具链排障默认改派 **Codex `deepseek-flash`**（**DeepSeek-V4.1-Flash**，`--agent codex --model deepseek-flash --effort high`；**严禁 `deepseek-v4-pro`**，**`xhigh` 禁用**）。同一工程切片或知识 Ticket 的 R1 若被判黄灯打回，R2 修复必须自动回退 **`Gemini Helium (Medium)`** 一次修过，不得让 `deepseek-flash` 反复拉扯。
- **L3 规划、综合与盲审**：路由规划、阅读指引设计、常青课题综合、苏格拉底教学、L1 架构规划/单向门 ADR/编排决策、L4 前端 0→1 视觉设计、知识强协议终审与 `知识质检官` 隔离盲审保留 **Gemini Neon**（日常 **Medium**；高危动作 / 深度思辨 / 黄灯第 2 轮复审 / 公网脱敏专检 / 周一 10% 抽检升级 **High**），维持跨模型族异构盲审。

| Skill | 主对话推荐 | 思考等级 | 子代理分流 |
| --- | --- | --- | --- |
| `ask-knowledge` | Gemini Neon | 低–中 | 无 |
| `mn-bridge` | Codex DeepSeek Flash | 高（High） | 无，脚本诊断执行 |
| `mn-dissect` | Gemini Neon（`MN与Anki负责人`） | 中–高 | 下游按 Topic 派子代理跑 `mn-distill`；写前必经 `知识质检官` 签章 |
| `mn-distill` | Gemini Neon | 中–高 | 写前必经 `知识质检官` 签章 |
| `mn-card-diagnose` | Gemini Neon（诊断/拍板）/ Codex DeepSeek Flash（脚本查询） | 中 / 高 | 主人拍板后交 `知识质检官` 轻量终审签章；删卡联动 OB 失效脚注修补 |
| `mn-zettelkasten` | Gemini Neon | 中 | 写前必经 `知识质检官` 签章 |
| `mn-audit` | Gemini Neon（语义改写）/ Codex DeepSeek Flash（脚本扫描） | 中 / 高 | 阶段 3 按批委派 Neon |
| `mn-review-collect` | Codex DeepSeek Flash | 高（High） | 无，脚本化执行 |
| `mn-anki-reconcile` | Codex DeepSeek Flash | 高（High） | 无，脚本化对账执行 |
| `ob-capture-spark` | Gemini Neon | 低–中 | 无 |
| `ob-spark-zettelkasten` | Gemini Neon | 中 | 无，知识管理主管承接只读归树建议 |
| `ob-hypothesis` | Gemini Neon | 中 | 无 |
| `ob-reading-guide` | Codex DeepSeek Flash（检索/校验）/ Neon（建/重构） | 高 / 中–高 | 前置选材委派 `deep-research` |
| `ob-topic-output` | Gemini Neon | 中–高 | 写前/发布前必经 `知识质检官` 签章；脚本维护交 **Codex DeepSeek Flash** |
| `ob-theme-review` | Gemini Neon | 中–高 | 无，主对话多轮思辨（深度对撞升 High） |
| `ob-glossary` | Gemini Neon | 中 | 无，脚本查验、主对话质询 |
| `ob-area-audit` | Codex DeepSeek Flash（脚本巡检）/ Neon（跨领域复核与签核建议） | 高 / 中–高 | 无，脚本扫描、主对话复核 |
| `in-your-own-words` | Gemini Neon | 低–中 | 无，只读线性复述与停等 |
| `lean-code-audit` | Codex DeepSeek Flash（证据检索）/ Gemini Neon（风险复核） | 高 / 中–高 | 无，按需只读审计 |
| `grilling` | Gemini Neon | 中–高 | 无，主对话多轮质询 |
| `socratic-tutor` | Gemini Neon | 中–高 | 无，主对话多轮诊断与追问 |
| `deep-research` | Gemini Neon | 中–高 | 并行 `research` / `browser` 子代理 |

- **默认组合**：规划、路由、写作、苏格拉底教学与质检盲审常驻 **Gemini Neon**（日常 Medium，高危/深度思辨/二审/公网脱敏/周抽升 High）；L2 执行类与脚本维护工作默认派给 **Codex `deepseek-flash`（High）**，严禁 `deepseek-v4-pro`；同一工程切片或知识 Ticket 的 `deepseek-flash` R1 黄灯后，R2 自动回退 **`Gemini Helium (Medium)`** 一次修过，严禁 `xhigh`。
- **子代理硬切片上限**：**单个 subagent 不得超过 30 步**；大批量课题拆分、增量阅读批处理或批量整理任务必须按章节或每 **10–15 条** 拆分为独立短批次、精简输入上下文，严禁把多批大任务塞进单个长跑子代理。
- **档位说明**：主对话思考等级与执行 Worker 模型分列；L2 默认 Codex `deepseek-flash`（`high`），仅 R1 黄灯熔断后的 R2 修复回退 Gemini Helium（`medium`）；确定性脚本仍由 0-Token L0 层承载，跨命题综合与盲审签章继续由 Gemini Neon 承担。

## 全链路去人工评审与防绕过治理（签章放行）

- **四环节去常规人工评审**：`mn-dissect`、`mn-distill`、`mn-zettelkasten`、`ob-topic-output` 均改为「生产 Bot 起草 → 独立只读 **`知识质检官`** 隔离盲审并签发 Ed25519 回执（`qa-verdict.json` + `.sig`）→ 写入/发布脚本强制验签落盘并写入 `write-events.jsonl`」。
- **六项认知主权保留（维持人工把关不变）**：阅读指引底座/卡点的 **5 分钟一手原文/原图初读门禁**、`socratic-tutor`、`ob-theme-review`（含 `常青` 拍板）、`ob-hypothesis`、`ob-glossary`、`ob-area-audit`（签核/豁免/熔断）。
- **绿 / 黄 / 红分级升级**：绿灯（全通 + `PASS`）全自动直写；黄灯（缺陷清单）自动返工闭环、**最多 2 轮**（二审升 Neon High）；红灯（满 2 轮未过、逃生开关、脱敏拦截、`createTopRoots`/`deletes`、大重构/删脚注、疑似重复建文、直接写 `常青`、流程超时）硬阻断并弹 Orca `Needs you` 卡片交主人拍板。
- **事后免疫**：每日 09:00 跑 `qa_reconcile.py`（0-Token 防绕过对账）；每周一 09:00 由 `知识质检官`（Neon High）随机盲抽上周 10% 全自动直写产物输出良率周报，呈报主人并同步抄送 **`财务主管`**。

## 前半程全自动 Ticket 流水线（`job_runner.py`）

通过阅读指引底座/卡点的 **5 分钟一手原文/原图初读门禁** 后，由 L0 零 Token 磁盘工单引擎 `~/.config/knowledge-qa/job_runner.py`（运行期暂存 `~/.local/state/knowledge-jobs/<jobId>/`）接力驱动全链路净窗（`--chat new`）自动加工；详细协议见 [`references/shared-protocols.md`](references/shared-protocols.md) 第 6 节：

```text
5 分钟初读门禁确认（收集 1–3 句直觉与跳过边界）
    └── Stage 1: mn-dissect（长章节硬切 12–15 页/子单，共享 outline-plan.json + createdSkeleton，串行 = 1）
            ├── 并行分支 A（全切片完工即刻触发）──▶ ob-reading-guide（全自动增量反哺深链 + orca-ir-queue 归档/顺延底座）
            └── 主线接力 B（按 Topic 切 3–8 张 L3/批）──▶ Stage 2: mn-distill（并发 ≤ 2）
                                                                └── Stage 3: mn-zettelkasten（锁定 15–20 张/单书 batch-manifest.json
                                                                    + 学科标签分区 moc-roots-scoped.md + batchManifestSha256 入签章）
                                                                        └── Stage 4: ob-topic-output（已有绑定课题自动增量更新发布；
                                                                            满足拉式门槛自动新建课题并受红灯兜底；纯单书 P2 静默留储备）
```

- **全程静音与两点触达**：绿灯接力与黄灯返工（≤ 2 轮）均在后台 `--chat new` 净窗静默推进；仅在两个节点触达主人——① 红灯拦截时由 **`知识质检官` Home Chat** 弹 `Needs you` 卡片；② 全部 Ticket 达终态后由 **`知识管理主管` Home Chat** 输出 **1 份紧凑终报**。
- **局部挂起与断点续跑**：任意 Ticket 命中红灯仅置自身 `blocked_red`（冻结直接下游，不阻塞无依赖平行单）；主人拍板后执行 `~/.config/knowledge-qa/job_runner.py resume` 从磁盘 `job.json` 断点续跑，绝不重跑已验收前序单。
- **完工自动清理**：终报发出后执行 `~/.config/knowledge-qa/job_runner.py finalize`，自动递归清理 `~/.local/state/knowledge-jobs/<jobId>/` 运行期工单与中间产物，永久审计证据统一保留在 `qa-ledger.jsonl` 与 `write-events.jsonl`（带 `jobId`/`ticketId`/`batchManifestSha256` 索引，不影响每日 `qa_reconcile.py` 对账）。
- **向后兼容**：所有单技能手调入口（`mn-dissect`、`mn-distill`、`mn-zettelkasten`、`ob-reading-guide`、`ob-topic-output`）100% 保持兼容，不传 `--job-id` 即可按原流程独立运行，同时复用净窗质检、长章切片与锁批分区根表能力。
