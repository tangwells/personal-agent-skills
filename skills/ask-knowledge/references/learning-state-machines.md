# 单篇学习状态机（课题 / 阅读指引）

当用户携带具体 `05_Study/` 课题或 `07_Resource/Personal/` 阅读指引询问下一步该用哪个 skill 时，执行两步确定性落位：

1. **先只读目标文件的可观测状态信号**：
   - 课题（`05_Study/S*.md`）：读 frontmatter `状态`、顶部 MN 入口、H2 主张链与 `## 开放问题`。
   - 阅读指引（`07_Resource/Personal/*阅读指引.md`）：读 `bridge`/`architect`/`legacy` 格式、frontmatter `status`（`active | dormant | archived`）与 `projects`、`2.1`/`0.3` 底座进度、`2.2`/`4.3` 卡点队列（`待补读 / 已反哺`）与 `orca-ir-queue` 在队块级阅读点（`ir_points.py status`）、`4. 产出与资产追踪` 去向。
2. **唯一状态路由**：
   - 文件信号已唯一锁定状态（如 `S0`、`G0`）时直接指定技能。
   - 文件已就绪时，结合用户已述掌握度落位到下表唯一状态并给出下一站；仅在无法区分 `S1/S2/S3` 时追问 1 个最小问题：“现在能否脱离笔记独立推演？”

## 课题学习状态机（标的：`05_Study/S*.md`）

| 状态 | 可观测信号 + 掌握度 | 指定技能 | 跃迁条件 |
| --- | --- | --- | --- |
| **S0 缺材料 / 未成网** | 无课题、`雏形` 且未绑定 MN 入口，或存在阻塞性 `材料缺口` | 缺选材 → `ob-reading-guide`；待拆卡 → `mn-distill` → `mn-zettelkasten`；MN 已成网待写文 → `ob-topic-output` | 补齐 MN 硬绑定并立起首批 H2 主张，转 `生长中`（→ S1/S2） |
| **S1 原子易忘** | 已拆卡 / `生长中`，但单条概念、定义或公式记不住 | `mn-review-collect`（入 Anki；双端漂移走 `mn-anki-reconcile`） | 单卡能稳定回忆（→ S2） |
| **S2 待开练 / 进行中** | `生长中`；v4 `stage=S2`。`startedAt` 为空时队列标题 `[待开练]`，首次记录进入学习后为 `[S2 · 进行中]`；尚未通过原版混合终测 | `socratic-tutor` 原版流程（**新开会话**；接入契约见共享协议 §4.1）；`socratic_ir.py queue` 到期时推送 `study` 课题 | 原版混合终测通过后执行 `socratic_ir.py record --mastered` → S3；暴露缺口按 `材料缺口`/`待证假设`/`[MN待办]` 分流 |
| **S3 待对抗压测** | `生长中`；v4 `stage=S3` 且 `masteredAt` 非空，队列标题 `[S3 · 待压测]`；到期后只列于 `dueS3[]`，不混入日常滚动项 | `ob-theme-review` 的独立对抗压测门禁（模式 A/B/C；**新开会话**）；到期提醒供回访，业务优先级不变 | 主人拍板晋级 `常青`、frontmatter 写回并回读后执行 `socratic_ir.py graduate` → S4；硬反例 → `ob-hypothesis`，修订正文 → `ob-topic-output` |
| **S4 常青已毕业** | `状态: 常青` 且 `stage=S4`、`graduated=true`；队列项 `status: "done", doneReason: "graduated"`，标题 `[常青已毕业]` | 跨课题碰撞/项目投射 → `ob-theme-review`（模式 B/C）；新增证据 → `ob-topic-output` 增量更新，课题默认保持 `常青` 且不自动回每日队列 | 持续演化或拉动 `## 开放问题`，由主人按需发起后续学习安排 |

## 课题级 v4 状态与 `orca-ir-queue` 调度（`socratic_ir.py`）

- **唯一状态（`schemaVersion: 4`）**：状态文件位于 `~/.local/state/orca-ir-queue/socratic-state/<topic_id>.json`（`--state-dir` 或 `ORCA_IR_QUEUE_STATE_DIR` 可覆盖）。字段只有 `schemaVersion`、`topicId`、`relPath`、`title`、`stage`（`S2 | S3 | S4`）、`startedAt`、`masteredAt`、`graduated`、`graduatedAt`、`savedState`、`updatedAt`；`savedState` 是原版 `socratic-tutor` 产出的 `save state` 纯文本块，原样保存并供 `resume from:` 续接，脚本不解析或改写其中内容。H2 列表每次由当前 Markdown 动态解析。
- **CLI 公共参数**：所有子命令支持 `--vault` / `--state-dir` / `--json`；`init`、`record`、`graduate`、`set-priority`、`prune-stubs`、`dedupe`、`migrate-split`、`migrate-state` 另支持 `--dry-run`。`queue` / `due` / `status` / `export-priorities` 是只读命令。
- **原版流程适配**：`socratic-tutor` 保持原版交互、教学与混合终测；`socratic_ir.py` 只负责课题级阶段、时间戳、纯文本存档和队列排期。开始、暂停、继续与结束均由原版流程和主人决定，交互节奏与提问方式完全遵循原版。
- **`init` / `status`**：`init --topic <S编号> [--force] [--sync-queue] [--today YYYY-MM-DD]` 建立未开练 v4 状态；无队列项时 `--sync-queue` 同时建立次日到期的 active `study` 项并标 `[待开练]`。`status --topic <S编号>` 只读返回状态、当前 Markdown H2 主张与队列信息。
- **`record` 三种语义**：无 v4 状态时先建立课题级 S2 状态；`--saved-state-file <path>`（别名 `--state-file`）接收原版纯文本并原样保存；`--mastered` 仅在通过原版混合终测后使用；`--skipped` 表示显式跳过。
  - **S2 中途暂停**：`record --topic <S编号> [--saved-state-file <path>] [--days N] [--today YYYY-MM-DD]` 首次写入 `startedAt`，保存提供的 `savedState`，队列标题改为 `[S2 · 进行中]`，默认顺延 `+2d`；不改 `businessPriority`。
  - **混合终测通过**：`record --topic <S编号> --mastered [--saved-state-file <path>] [--days N]` 补齐空 `startedAt`，写入 `masteredAt` 与提供的 `savedState`，置 `stage=S3`，标题 `[S3 · 待压测]`，默认顺延 `+7d`；尚未毕业，仍须经 `ob-theme-review` 独立对抗压测。
  - **显式跳过**：`record --topic <S编号> --skipped [--days N]` 走原生 `reschedule`，默认 `+2d`，递增 `deferCount` 且绝不覆写 `businessPriority`；若同时给出存档文件，仍可保存 `startedAt` / `savedState`。
- **队列（`queue` / `due`）**：`queue [--today YYYY-MM-DD] [--deck all|study|guide] [--exclude CSV...] [--limit N]` 经 `orca-ir-queue list` 只读合并到期的 active `study` 与 `guide`（`due` 保留并增加 `--as-of`）。主列表明确区分 `study` 与 `guide`，严格按 `(-businessPriority, nextReviewAt, itemId)` 排序并默认全量返回。到期 `S3` 课题不入主列表，另列 `dueS3[]`。`--deck` 可限 `all/study/guide`，`--exclude` 可按 item/topic/block/point id 排除，`--limit N` 才截断。
- **业务优先级**：`init` 建新队列项或 `set-priority --auto` 才按 `derive_business_priority()` 推导（活跃 `doing` 项目标签 → P8、`Area/*` → P5、其余 P3）；已有优先级原样保留。仅 `set-priority --topic <S编号> (--priority N | --auto)` 显式改优先级，`record`、跳过、排期与阶段推进均不覆写。
- **毕业与常青增量**：`graduate --topic <S编号>` 仅接受 `stage=S3` 且 `startedAt` 非空的状态；由 `ob-theme-review` 完成独立对抗压测、主人明确拍板晋级 `常青` 且写回回读后执行，写入 `stage=S4`、`graduated=true`、`graduatedAt=now`，队列执行 `done --reason graduated` 并标 `[常青已毕业]`。此后 `ob-topic-output` 对常青课题的新增或改写默认保持 `常青` 与毕业状态，不自动踢回每日队列。
- **Anki 放行（`export-priorities`）**：保持 `schemaVersion: 2` 与既有消费字段，放行改为课题级：`startedAt` 非空或 `graduated=true` 时，当前 Markdown 的全部 H2 一起进入 `releasedH2s[]` / `releasedNoteIds`，否则进入 `unreleasedH2s[]`。`latestReleasedAt` / `releasedAt` 取规范化 UTC ISO 的 `startedAt`（毕业课题可回退 `graduatedAt`），`latestPassedAt` / `passedAt` 取 `masteredAt`；它们都是课题级时间，不代表逐 H2 掌握度。扫描活跃 `study` 课题与已毕业状态文件，`雏形` 不导出，`priorityScore` 保证非空。
- **迁移与维护**：升级后的首次写入前运行 `migrate-state [--sync-queue] [--dry-run]`，幂等把 v1–v3 状态转为 v4，保留可考据的最早 `startedAt` 并生成可续接的初始 `savedState` 文本块；`--sync-queue` 同步队列标题。`prune-stubs` 清理误入队列的 `雏形` 项，`dedupe` 清理重复 `sourcePath`；`migrate-split --manifest <path> [--today]` 为新拆分课题继承父课题 `startedAt`、保留既有目标状态与已放行资格；重复路径或 schema 不符时先迁移/去重再写。
- `05_Study/` frontmatter 维持 `雏形 / 生长中 / 常青` 三态，不新增 `待内化`；训练过程日志不写课题正文，原版 `save state` 只存外部状态文件。

## 阅读指引学习状态机（标的：`07_Resource/Personal/*阅读指引.md`）

| 状态 | 可观测信号 + 掌握度 | 指定技能 | 跃迁条件 |
| --- | --- | --- | --- |
| **G0 无指引 / 休眠待激活 / 旧格式** | 尚无对应指引；或 `scan_guides.py index` 识别为 `architect`/`legacy`；或 `status: dormant` | `ob-reading-guide`（模式 1：先确认活跃项目/真实问题拉动 + 三源盘点/`deep-research` 选材，再新建/激活/瘦身为 `bridge`） | 生成 `[bridge]` 指引并通过 `verify`（→ G1） |
| **G1 底座未建 / 实战卡点路由** | `bridge` 指引就绪；`2.1 冷启动底座` 仍有未读项（单指引 WIP=1 入队 `orca-ir-queue`），或白天遇 `2.2 待补读` 卡点需查表精狙。**上游精准门禁**（仅针对 `orca-ir-queue` 中的底座与卡点）：由 `MN与Anki负责人` 先裁出 2–3 页紧凑一手原文窗口 + 关键图表递到眼前，主人 5 分钟亲眼初读并抛 1–3 句现场直觉/跳过边界后再拆卡反哺 | 查精狙 2–3 页 → `ob-reading-guide`（模式 2）；记卡点 → `ob-reading-guide`（模式 3）；初读窗口与拆书 → `@MN与Anki负责人`（`mn-search` / `mn-dissect` / `mn-distill`） | 底座读通（完工自动顺延下一底座）或完成 5 分钟初读 + 30 分钟精狙拆解（→ G2） |
| **G2 拆解反哺与资产交棒** | 完成 30 分钟拆解、实战排错或底座读完，产出新判断标准/结论 | 结论回填 `2.2` + `4. 产出与资产追踪` → `ob-reading-guide`（模式 3）；沉淀为可迁移核心机制 → `ob-topic-output` 立/合入 `05_Study/`（转课题状态机 S2 起，交 `socratic-tutor` + `orca-ir-queue`，**同时立即归档指引侧阅读点完成交棒**）；待证判断 → `ob-hypothesis`；项目约束/执行清单回流 `04_Project/` → **转交 `项目管理主管` 承接**（或硬资产 `技术契约` 转 `工程主管`） | 完成回填校验与队列交棒，回 G1 供项目拉动或转入课题演化 |

## 生命周期与三层复习分工

- **并行通道**：连接（`mn-zettelkasten`）与原子复习（`mn-review-collect` / Anki 防遗忘）并列，不存在“必须先做完其中一条”的默认顺序。
- **三层复习分工**：
  1. 单卡防遗忘与到期提取归 Anki（`mn-review-collect`）；
  2. 整体机制的对话训练与原版混合终测归 `socratic-tutor`；
  3. 开卷碰撞、独立对抗压测与知识涌现归 `ob-theme-review`（需至少具备部分常青课题或已连接主张，但不要求整棵知识树完成；其「逃生门｜理解自检」发现还需对话训练时改走 `socratic-tutor`）。
- **课题演化边界**：先在 Obsidian 建好大纲或 `状态: 雏形` 占位卡但尚未挂 MN 链接的课题，在 `ob_mn_sync_check.py` 中会通过 `aliases` 与标题软匹配为“未绑定候选”；首次经 `ob-topic-output` 增量合入补写顶部 MN 入口即转正为硬绑定追踪，并将 `雏形` 晋升为 `生长中`。`生长中 → 常青` 须经用户拍板（原则上经 `ob-theme-review` ≥2 轮独立对抗追问通过，或经项目/假设验证）。

> 跨状态切换的上下文隔离策略、`## 开放问题` 三分流及 `socratic-tutor` / `deep-research` 的详细接入契约，见 `~/.gemini/config/skills/ask-knowledge/references/shared-protocols.md`。
