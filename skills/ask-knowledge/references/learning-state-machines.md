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
| **S2 看懂未内化（L0–L3）** | `生长中`（H2 主张链已立），但尚未完成以问代讲或闭卷讲不清、无法独立推理/应用。细分为 **`S2a`**（`triaged=false`，新成稿待首次以问代讲，队列标题 `[新 · 待分拣] <title>`）与 **`S2b`**（`triaged=true` 且存在 `level < 4` 的 H2，以问代讲/闭卷交替推进中，队列标题 `[S2 · 读{read}/{total} · 通{passed}/{total}] <title>`，有未达 L4 的 `deferred` 项时附 ` · 延{deferred}`） | `socratic-tutor`（考纲取本课题 H2 主张链，**每天新开 1 个干净的「今日增量学习」会话**；接入契约见共享协议 §4.1；`L0` 回归原版以问代讲（不甩大段讲义、一次 1 题、开场与等级变动亮 `█`/`░` ASCII 技能图）并加入跨自然日间隔回马枪（禁对当日 `L0` 回马枪，未过降级重访）；`socratic_ir.py` v3.1 经 `orca-ir-queue` CLI 调度：`queue` 全量滚动排队、`triage`、显式结束时 `record-batch` 写回；单 H2 达 L1（且非 `deferred`）即并行解锁对应 Anki 新卡前排资格（与 L4 通关/S3/毕业彻底解耦）） | 本篇全部 H2（含原 `deferred` 推迟项，不含 `## 开放问题`）跨天闭卷达 `L4`；暴露缺口按 `材料缺口`/`待证假设`/`[MN待办]` 分流（→ S3） |
| **S3 已内化待压力测试（≥L4）** | `生长中` 且全 H2 已能独立运用，需检验隐藏前提、跨课题/项目碰撞或拍板晋级 | `ob-theme-review`（模式 A/B/C；**新开会话**；`orca-ir-queue` 仅保留最后 1 次 `+7d` 待压测提醒） | 经受 ≥2 轮独立对抗追问且无阻塞反例 → 拍板晋级 `常青` 并执行 `socratic_ir.py graduate`（原生 `done --reason graduated`）毕业退场（→ S4）；修订正文 → `ob-topic-output`；硬反例 → `ob-hypothesis` |
| **S4 常青复用（已毕业）** | `状态: 常青` 且已 `graduate`（`orca-ir-queue` 中 `status: "done", doneReason: "graduated", graduated: true`，淘汰 `2099` 占位日期，退出日常队列） | 跨课题碰撞/项目投射 → `ob-theme-review`（模式 B/C）；MN 新增触发差集 → `ob-topic-output` 增量更新 + `socratic_ir.py sync-h2` 增量补考；久未用退化 → 回 S2 `socratic-tutor` 复测 | 持续演化或拉动 `## 开放问题` |

## 课题苏格拉底状态持久化与 `orca-ir-queue` 调度（`socratic_ir.py` v3.1）

- L0–L5 子技能状态存于本机私有目录 `~/.local/state/orca-ir-queue/socratic-state/<topic_id>.json`（可通过 `ORCA_IR_QUEUE_STATE_DIR` 或 `--state-dir` 覆盖；`schemaVersion: 3`，向后兼容 v1/v2），由 `~/.gemini/config/skills/ask-knowledge/scripts/socratic_ir.py` 读写，排期后端统一调用 `orca-ir-queue` CLI（不再直读写 Weave `.irdeck`、不依赖 Obsidian 写锁或插件热重载）。根字段保留 `stage: "S2" | "S3" | "S4"`（兼容 `MN与Anki负责人` v2 契约），新增 `triaged: bool` 与 `subStage: "S2a" | "S2b" | "S3" | "S4"`；每个 subskill 保留 `passedAt`，新增 `deferred: bool`、`readAt`、`lastCheckedDate`（本地日期 `YYYY-MM-DD`）。`overallLevel = min(子技能 level)`，存在 H2 `<4` 为 S2（未分拣为 `S2a`、推进中为 `S2b`）、全 H2 `≥4` 未毕业为 S3（待压测）、已毕业为 S4。
- **语义分离（`update` vs `reschedule` vs `done --reason graduated`）**：正常学习推进（`init`/`triage`/`record`/`record-batch`/`set-priority`/`sync-h2`/`migrate-split`）走原生 `update` / `upsert`，**绝不递增 `deferCount`**；显式跳过/推迟（`record --skipped`、`record-batch` `skipped`）走原生 `reschedule`，保权保态且必递增 `deferCount`；毕业（`graduate`）走原生 `done --reason graduated`（淘汰 `2099-01-01` 占位日期）。
- **业务优先级与 L 级彻底脱钩**：`init`/`triage`/`record`/`record-batch`/`sync-h2` 绝不用 L 级覆写队列的 `priority`；已有优先级一律原样保留，无优先级时才按 `derive_business_priority()` 初始化（活跃 `doing` 项目标签 → P8、`Area/*` → P5、其余 P3）；仅显式 `--priority` 或 `socratic_ir.py set-priority` 才更新业务优先级。
- **v3.1 双源全排期滚动队列（`queue`，主入口；`pick` / `pick --all` 保留兼容）**：`socratic_ir.py queue` 经 `orca-ir-queue list` 只读合并扫描 `study`（全部到期 `05_Study/` S2 课题）与 `guide`（全部到期活跃底座/卡点，自动跳过 `status: dormant|archived` 指引），**取消每日 3 篇硬上限**，按 `(-businessPriority, nextReviewAt, itemId)` 排成全量滚动队列；**每推进 2 条高优主线穿插 1 条跨项目/跨领域树突保鲜槽**（第 3、6、9... 棒避开前 2 棒的 `Project/*` 标签与 `Area/*`，无则顺延）；支持 `--deck all|study|guide`、`--exclude <id,...>`、`--limit N`（默认不截断）；到期 S3 压测课题单独放入 `dueS3[]` 提醒。轮到课题走原版苏格拉底以问代讲（`L0` 不甩大段讲义/导读、具体场景一次 1 题、开场与等级变动亮 `█`/`░` ASCII 技能图）/闭卷深问（取消 3–5 分钟上限，按当前 H2 掌握信号自然收口），并在推进中对跨自然日既有的 `L1–L3` 或已掌握子技能穿插**间隔回马枪**（严禁对当日 `L0` 小节回马枪，未过按原版降级重访并在 `record-batch` 中写回、`<4` 清空 `passedAt`）；轮到阅读指引底座/卡点走 5 分钟一手原文门禁或反哺（需交办 `@MN与Anki负责人` 裁原文时异步派出不阻塞，直接顺滑滚下一条）。篇内选焦点 H2 优先级（主人随时可覆盖）：① `triaged == false` → `triage_and_read`（免停顿询问分拣，默认全留直接从 `SS1` 开启 `L0` 以问代讲，除非主人显式指定起始 H2 或推迟项）；② 非 `deferred`、`1 <= level <= 3` 且 `lastCheckedDate < today`（或为空）→ `closed_book_probe`；③ 非 `deferred` 且 `level == 0` → `open_book_read`（沿用脚本枚举名，交互采用原版 `socratic-tutor` 以问代讲：一次 1 题、仅对无法自行推出的新术语补 1–3 句）；④ 非 `deferred` 均已 `≥L4` 但仍有未达 L4 的 `deferred` 项 → `undefer_read`（自动提示解冻）；⑤ 仅剩当日冷却项 → `cooldown`。
- **默认直入与按需推迟（`triage`）**：新课题默认全留直接从 `SS1` 以问代讲引导并在收工 `record-batch` 时一并置 `triaged=true`；仅当主人显式要求推迟/解冻某节时调用 `socratic_ir.py triage --topic <id> [--defer SS2,SS4] [--undefer SS2]` 更新 `deferred` 标记与队列标题（`[新 · 待分拣]` → `[S2 · 读x/N · 通y/N]`，有未达 L4 推迟项时附 ` · 延z`）。`deferred` 推迟项仅排到本篇最后面、不阻塞活跃 H2 推进，且即便已达 `L1–L3` 一旦标 `deferred` 也会被挡回 Anki 后排（放行条件严格为 `level >= 1 and not deferred`；`L4` 升级会自动清 `deferred` 不受影响）；当所有非推迟 H2 均达 L4 后，`queue`/`pick` 自动提示解冻下一推迟项进入 `L0` 以问代讲 → 跨天闭卷；**仅当本篇全部 H2（含原推迟项，不含 `## 开放问题`）全部达 L4** 才晋级 `S3`（`+7d` 一次性待压测）。
- **单棒推后阶梯与跨天 L4 硬红线（绝不改 `businessPriority`）**：完成 `L0→L1` 以问代讲或 `L1→L2` → `+1d`；推进 `L2→L3` 或某 H2 新晋 `L4` 且全篇仍有未达 L4 项 → `+2d`；间隔回马枪未过则按原版 `socratic-tutor` 规则降级并重访（结算经 `record-batch` 写回，降回 `<4` 清空 `passedAt`）；本棒 `--skipped`（没感觉/先跳过）→ 课题（走 `reschedule` 递增 `deferCount`）与阅读指引（`ir_points.py reschedule --days 2`）均不降级、`+2d`；等待 MN 裁原文窗口的指引卡点可 `reschedule --days 1`；全篇 H2 均 `≥L4` → `S3`、`+7d`。默认开启硬校验（`--force-same-day` 仅作人工纠偏逃生门）：`prev_level == 0` 当场封顶 `L1`（不得同场跳级闭卷或回马枪）；`prev_level < 4` 晋级 `L4` 须同时满足 `today > prevLastCheckedDate`（跨自然日经 ≥1 次睡眠巩固）且 `unpromptedRecallPassed == true`（无提示独立提取）。
- **无缝直出、显式结束才落盘与长会话护栏**：点评完当前一条后在会话内存中暂存结果并**直接抛出下一条到期项开场/问题**；**只有当主人明确说「结束 / 收工 / 写入」时**，才汇总整场内存暂存记录一次性批量写盘——`socratic_ir.py record-batch --input <json>`（全量预校验，任一失败零写入，单次 `sync-batch` 原子提交后再原子写 `socratic-state`）；若本场同时有阅读指引推后/归档则配合 `ir_points.py sync-batch`。单场接近 **20–25 轮对话**（深度交互通常约 **3–5 棒**）时仅轻量提示“要不要先落盘当前这批再新开会话续跑剩余排期”，依然不越权写入。
- **单 H2 放行（`L1` 解锁，与 `L4` 通关解耦）**：Anki 新卡前排解锁门槛为 **`level >= 1 and not deferred`**（完成 `L0→L1` 即放行，与苏格拉底 `L4` 通关/`S3`/毕业彻底解耦）。经 `export-priorities`（保持 `schemaVersion: 2` 兼容，顶层显式输出 `releaseMinLevel: 1`、`sourceDeck: "orca-ir-queue"`，`priorityScore` 保证非空数值）放行：`releasedH2s[]` 输出规范化 UTC ISO 的 `releasedAt`（取 `readAt` 或回退 `passedAt`/`lastCheckedAt`）及 `passedAt`（仅 `level >= 4` 非空，否则 `null`）；课题级新增 `latestReleasedAt` 并保留 `latestPassedAt`（专指 `L4` 独立通关时间），同 `businessPriority` 下按 `latestReleasedAt or latestPassedAt` 倒序统一排序，不按 L 级分层。某 H2 达 `L4` 时仍记录 `passedAt`，降回 `<4` 则清空 `passedAt`。
- **S3 一次性压测**：全 H2 `≥L4` 且未毕业 → 队列仅保留最后 1 次 `+7d` 提醒，标题 `[L4/5 · S3 待压测]`，不改业务优先级。
- **常青毕业退场（淘汰 `2099` 占位日期）**：`ob-theme-review` 拍板晋级 `常青` 写回回读后，执行 `socratic_ir.py graduate --topic <id>`：`stage=S4`、`subStage=S4`、`graduated=true`、`graduatedAt=now`，队列项执行原生 `done --reason graduated`（`status: "done", doneReason: "graduated", graduated: true`，标题 `[L5/5 · 常青已毕业]`），彻底退出日常 `due` 队列。
- **增量补考（新 H2 只考新 H2）**：`ob-topic-output` 增量新增或实质改写 H2 后执行 `socratic_ir.py sync-h2 --topic <id>`，以 `level: 0` 追加新 H2（绝不重置已达标旧 H2 的 `level`/`passedAt`）；已毕业课题经 `orca-ir-queue` 原生 `upsert` 重新激活至 `today+1d`（`status: "active", doneReason: null`，保留原 `priority`）；新 H2 达 L4 后直接重新毕业退场（除非显式 `--require-s3`）。
- `socratic_ir.py prune-stubs` 清理误入 `orca-ir-queue` 的 `雏形` 项；`due`、`queue`、`pick` 与 `export-priorities` 均过滤 `雏形`。用户每日对 `知识管理主管` 查 `socratic_ir.py queue`（或兼容 `pick` / `due`）取当日全排期滚动队列；重复 `sourcePath` 的条目先 `socratic_ir.py dedupe` 再写。
- `05_Study/` frontmatter 维持 `雏形 / 生长中 / 常青` 三态，不新增 `待内化`，训练过程日志不写课题正文。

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
  2. 整体机制闭卷内化到能独立运用（L4）归 `socratic-tutor`；
  3. 开卷碰撞、压力测试与知识涌现归 `ob-theme-review`（需至少具备部分常青课题或已连接主张，但不要求整棵知识树完成；其「逃生门｜理解自检」若发现核心机制仍处 L0–L3，应改走 `socratic-tutor`）。
- **课题演化边界**：先在 Obsidian 建好大纲或 `状态: 雏形` 占位卡但尚未挂 MN 链接的课题，在 `ob_mn_sync_check.py` 中会通过 `aliases` 与标题软匹配为“未绑定候选”；首次经 `ob-topic-output` 增量合入补写顶部 MN 入口即转正为硬绑定追踪，并将 `雏形` 晋升为 `生长中`。`生长中 → 常青` 须经用户拍板（原则上经 `ob-theme-review` ≥2 轮独立对抗追问通过，或经项目/假设验证）。

> 跨状态切换的上下文隔离策略、`## 开放问题` 三分流及 `socratic-tutor` / `deep-research` 的详细接入契约，见 `~/.gemini/config/skills/ask-knowledge/references/shared-protocols.md`。
