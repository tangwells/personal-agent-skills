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
  - 转向 `socratic-tutor`（全排期滚动交替增量学习与闭卷掌握度训练，避免原文残留破坏提取）：**每天新开 1 个干净的「今日增量学习」会话**，由 `socratic_ir.py queue` 经 `orca-ir-queue` CLI 合并扫描 `study`（全部到期 `05_Study/` S2 课题）与 `guide`（全部到期底座/卡点）排成全量滚动队列（每 2 条高优主线穿插 1 条跨项目/跨领域树突保鲜槽，**取消每日 3 篇硬上限**；到期 S3 单列提醒；`pick` 仍保留兼容）。点评完当前条后无缝直出下一棒，**仅当主人明确说「结束 / 收工 / 写入」时才汇总内存暂存记录一次性批量写盘**（`record-batch`；若同时有阅读指引推后/归档则配合 `ir_points.py sync-batch`）；只交接「目标 `05_Study/` 课题路径 + 对应 `GLOSSARY.md` 路径」；L0–L5 掌握度进度不再要求用户手动粘贴 `save state`，由 AI 经 `socratic_ir.py` 读写外部状态文件（见 §4.1）。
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

- **`04_Project/` 项目文件夹写权归属 `项目管理主管`**：Obsidian `04_Project/` 归 `项目管理主管` 专责维护，`知识管理主管` 仅可只读参考 `04_Project/` 作为问题锚点与业务优先级上下文，**严禁代写或预览落盘 `04_Project/`**；凡收到工程里程碑回执或知识拆解产生的项目约束/执行清单回流需求，一律转交 `项目管理主管` 承接，自身只负责 `05_Study/`、`07_Resource/`、`08_假设/`、`03_Area/`、`06_日志/`。
- **MarginNote 实时唯一事实源与写权隔离**：MarginNote 知识树严格只以 MN 知识库内实时数据为准，经 `mn-bridge`、`~/.gemini/config/skills/ob-topic-output/scripts/ob_mn_sync_check.py` 与 `~/.gemini/config/skills/ob-topic-output/scripts/mn_live_query.py` 实时读取，不生成或读取离线快照。全部 `mn-*` 技能（含 `mn-dissect`）物理归口于 `MN与Anki负责人` 私有目录 `~/.orca/bots/mn-anki/skills/`；OB 侧技能不越权改写 MN，发现的知识树结构债或需核查 PDF 原页的疑点统一记为 `[MN待办]`，交由 `@MN与Anki负责人`（`mn-zettelkasten` / `mn-audit`）处理；反之，`MN与Anki负责人` 也不直接写入 Obsidian 个人知识库，拆书时若发现材料不足以回答指引卡点或定位偏差，直接反向反馈给 `知识管理负责人` 调整指引或拉起 `deep-research` 补材。
- **MN 检索、摘录与分工边界**：新建阅读指引底座选材（`mode=guide`）或白天卡点精狙找材（`mode=snag`）需检索 MN 存量文献时，向 `@MN与Anki负责人` 发结构化检索包（`mode`、`query`、`terms` 3–5 个中英术语/缩写、可选材料类型），由其经私有技能 `mn-search`（本地 SQLite FTS5 三阶漏斗 + 证据验真门）回传 L1 已有深链、L2 候选章节或 L3 2–5 页原文窗口（含 `evidenceSnippet`、可回答性判定与 `dissectHint`）；**上游精准门禁（仅针对 `orca-ir-queue` 中的底座与白天卡点）**：需进入 `mn-dissect` 拆卡或反哺前，由 `@MN与Anki负责人` 先裁出 **2–3 页紧凑一手原文窗口 + 关键图表**（初读窗口 HTML 必须遵循锁定的暖调纸本模板 `~/.orca/bots/mn-anki/skills/mn-dissect/assets/preread-warm-template.html`：双主题暖纸、悬浮目录、离线 W3C MathML、文章式叙事、严禁裸截图堆砌）递到主人眼前，待主人花 **5 分钟亲眼初读**并抛出 **1–3 句现场直觉/跳过边界**后，再带着真实锚点拆卡、反哺指引或沉淀 `05_Study/`（非指引驱动的批量整理不加此门禁；若交办包已标注主人已亲眼初读并附跳过边界，则直接进入拆卡不重复打扰）；确认需拆书且不便手开 MN 时，带 `dissectHint` 进入 `mn-dissect`（经 `知识质检官` 隔离盲审签章直写，`--accept-default`，仅按需或触发反向反馈门时渲染评审页，生成同构浅黄来源卡；落库完成后**不等下游 `mn-distill` 跑完**即刻并行回传深链做 `ob-reading-guide` 反哺、`orca-ir-queue` 归档与精简候选 `05_Study/` 课题清单，同时按 Topic 接力 `mn-distill`）；材料尚未形成可回溯摘录且需手工细读时回 MarginNote 摘录再制卡；日常 `inbox` 准入与单 topic 局部修补走 `mn-zettelkasten`，涉及多个顶层根的存量结构债或跨领域连通度诊断走 `mn-audit`（排除 `inbox`）；复习卡组导入 Anki 后怀疑双端删改漂移或孤立卡时走 `mn-anki-reconcile`。
- **MN 拆书逐字摘录与原子卡真图准入硬边界**：`mn-dissect` 对正文、数学公式与纯文字/符号定义表一律默认走 `page_text` + 连续 `[excerpt:]` + Plan A `excerptOcr` 逐字摘录（`block`/`visualBlock` 严格收窄为具备合法 `visualKind` 白名单 `figure|diagram|chart|layout|complex_table` 的真图表）；遇稀疏文本层或 `no_coordinates` 时硬拦截（`PDF_OCR_REQUIRED` / `PDF_OCR_REQUIRED_NO_COORDINATES`），绝不静默退回整块截图，上游发起扫描/公式 PDF 拆书或初读门禁时须提醒确认该 PDF 已开启 MarginNote 文档设置「PDF OCR = 始终」；下游 `mn-distill` 与 `知识质检官` 严禁将正文、公式推导或纯文字/符号表截图（含历史 `block` 截图）挂入原子卡 `imageNoteIds`（违例判黄灯 `REWORK`）。
- **Obsidian 正文嵌套列表格式红线**：写入 `05_Study/`、`07_Resource/Personal/` 等 Obsidian 正文的 2/3 级嵌套列表必须使用 **4 空格或 1 Tab**，严禁 2/3 空格 CommonMark 最小缩进（YAML frontmatter `aliases` 保持 2 空格）；`ob_study_lint.py` / `ob_topic_apply.py` 对 `05_Study/` 正文 2/3 空格嵌套列表执行 L0 机械硬阻断。
- **术语双层分工（受控词表唯一写入源，Vocabulary underneath）**：领域通用规范词及其标准概念定义归 MN `知识树` 承载（AI 维护的成文前整理台 + 1 跳神经复习底座）；个人知识库 `07_Resource/术语/` 仅由 `ob-glossary` 写入，只收个人/项目场景边界词、偏俗语与易混称（`GLOSSARY.md`、`GLOSSARY-MAP.md` 与 `03_Area/`、`04_Project/` 目标页挂接），统一执行严格「边界/消歧」门槛（排除教科书通识词、机制长解释与已在 MN `知识树` 定名的领域通用规范词）。OB 五技能命中 `_Avoid_` 词、定义冲突或新边界词时**即时内联拉起 `ob-glossary`** 落盘后回到原主流程；`socratic-tutor` 的收尾统一拉起规则见 §4.1。
- **MN 共享「渐进学习」卡组降级退场**：默认复习流程不再依赖 MN 共享 `渐进学习` 卡组，间隔复习以浅绿同名卡组为主；共享 `渐进学习` 仅作存量过渡保留，逐步降级退场。
- **闪念沉淀克制与课题准入**：新闪念先入 `06_日志/YYYY-MM-DD.md`（经 `ob-capture-spark`，领域/项目闪念对齐两级术语库并结合目标现状润色），不因一句话新鲜就自动建课题；主题理解已有明确结论与证据后才进入 `ob-topic-output`（输出中允许保留已标注的理解缺口）。

## 4. 外部节点 Obsidian Vault 接入契约（唯一 Adapter）

### 4.1 `socratic-tutor`（全排期滚动交替增量学习与闭卷掌握度训练）

- **覆盖范围（苏格拉底 100% 收敛于 `05_Study/` 常青课题，但共入同一滚动队列）**：`socratic-tutor` 只对 `05_Study/S*.md` 课题训练，不再以阅读指引（`07_Resource/Personal/`）为闭卷考纲，也不再取阅读指引的 `4.1/4.2` 清单或支柱二/三红线出题；在 v3.1 全排期滚动流中，轮到 `orca-ir-queue` 的 `study` 课题走原版苏格拉底以问代讲（`L0`）/闭卷深问 + 跨自然日间隔回马枪，轮到 `guide` 底座/卡点则走 5 分钟一手原文门禁或反哺（需交办 `@MN与Anki负责人` 裁原文时异步派出不阻塞，直接顺滑推进下一条到期项）。
- **触发时机**：课题处于 S2（`S2a` 待首次以问代讲、`S2b` 以问代讲/闭卷交替推进中）、S4 久未用复测，或 `ob-theme-review`「逃生门｜理解自检」判定核心机制仍处 L0–L3 时；或阅读指引存在到期底座/白天卡点。
- **入口必传材料（每天新开 1 个干净的「今日增量学习」会话）**：
  1. **全排期滚动队列**：开场先跑 `socratic_ir.py queue` 经 `orca-ir-queue` CLI 合并拉取 `study` 与 `guide` 全部到期项（每 2 条高优主线穿插 1 条跨项目/跨领域树突保鲜槽，**取消每日 3 篇硬上限**；到期 S3 单列提醒；`pick` / `pick --all` 仍保留兼容）；
  2. **考纲来源**：对应 `05_Study/S*.md` 的 H2 主张链，结合活跃 `04_Project/`、`03_Area/` 的真实约束出题；
  3. **术语约束**：经 `07_Resource/术语/GLOSSARY-MAP.md` 定位的对应两级 `GLOSSARY.md`（项目级优先于领域级）；
  4. **状态续接与技能图**：AI 经 `~/.gemini/config/skills/ask-knowledge/scripts/socratic_ir.py status --topic <id>` 自动读取 `~/.local/state/orca-ir-queue/socratic-state/<topic_id>.json`（v3）续接上次进度（无状态文件则从 H2 主张链自举 L0、`triaged=false`），不再要求用户手动粘贴 `save state`；开场与每次等级变动须渲染原版 `socratic-tutor` ASCII 技能图（`█`/`░`，即 U+2588 / U+2591）。
- **禁写红线**：
  - 仅在对话中完成以问代讲引导、闭卷训练、间隔回马枪与评分，不写入 `05_Study/`、`07_Resource/Personal/`、`07_Resource/术语/`、`08_假设/` 或 MarginNote；
  - **显式结束才落盘铁律**：已推完条目先在会话内存中暂存，**只有当主人明确发出结束信号（「结束 / 收工 / 写入」等）时，才汇总本次会话内全部内存暂存记录，一次性批量写盘**——`socratic_ir.py record-batch`（若本场同时有阅读指引推后/归档则配合 `ir_points.py sync-batch` 实现原子提交），严禁推进完固定条数后擅自落盘收尾；不写入 `05_Study/` 正文或 frontmatter，`05_Study/` frontmatter 维持 `雏形 / 生长中 / 常青` 三态，不新增 `待内化`；
  - 训练中暴露术语冲突、混称或新边界词时，先用规范词温和纠偏并在心智清单暂记，保持闭卷提取连贯。
- **v3.1 全排期滚动交替增量学习协议（`socratic_ir.py` v3.1）**：
  - **无缝直出下一棒与长会话护栏**：课题默认聚焦 1 个 H2 按掌握信号自然收口（**取消 `3–5 分钟` 时长上限**）；阅读指引底座/卡点继续走 5 分钟一手原文门禁或反哺（需交办 `@MN与Anki负责人` 裁原文时异步派出不阻塞）。点评完当前条后在会话内存中暂存结果并**直接抛出下一条到期项的开场/问题**；取消每日 3 篇硬上限。主人随时可喊“这篇有感觉，再追一个 H2”加码，或喊“没感觉/先跳过”（课题 `--skipped`，阅读指引 `reschedule --days 2`，零惩罚推 `+2d`）。**长会话护栏（只提醒、不越权）**：单场累计接近 **20–25 轮对话**（深度交互通常约 **3–5 棒**）时，轻量提示「上下文较长，要不要先落盘当前这批、再新开会话续跑剩余排期？」，依然等待用户明确确认，绝不擅自写盘。
  - **首次接触免分拣直入 `SS1`（`S2a`）**：`triaged == false` 的新课题**不再单独停下询问目录分拣**，默认全部 H2 留存并直接从 `SS1` 开启 `L0` 以问代讲引导（原版 `socratic-tutor` 模式，不先甩大段讲义/导读，`L0 → L1`；结算时经 `record-batch` 连同 `"triaged": true` 一次落盘）；仅当主人显式指定从某个标题节点开始或主动要求 `defer` 某节时，才按指定节点开问或调用 `triage --defer`。
  - **同场“问 + 探”自动混排、间隔回马枪与提前阅读兼容**：AI 按每篇焦点 H2 当前状态自动切换姿势——`L0` → **回归原版 `socratic-tutor` 以问代讲（Maieutic）模式**（升 `L1`；**不再先甩大段讲义/导读内容**，改用具体场景一次 1 题引导主动推演，仅对无法自行推出的新术语/概念补 1–3 句后立刻回到提问；开场与每次等级变动渲染原版 ASCII 技能图（`█`/`░`）；仍严守同场不对当日 `L0` 小节做闭卷考与 `L0` 当场封顶 `L1` 的防串味铁律）；`L1–L3` → **闭卷深问**（**取消 `3–5 分钟` 时长上限与「卡住即停 / 仅追 2–3 问」早停阀**，回归 `socratic-tutor` 完整闭环：一次 1 问，答错/模糊先缩小问题引导 2–3 轮，确实卡死再点透并**当场换角度再验 1 问**；答对继续追边界/反例/迁移应用，按当前 H2 掌握信号自然收口，仍聚焦单 H2；主人随时可喊切棒/跳过或加码）。**间隔回马枪（Interleaved Spaced Review）**：推进过程中对跨自然日既有的 `L1–L3` 或已掌握子技能，不打招呼穿插 1 道回检题；**严禁对同场刚学完的当日 `L0` 小节回马枪**（守住同场防串味铁律）；若回检未过，按原版 `socratic-tutor` 规则降级并重访，结算时经 `record-batch` 写回（降回 `<4` 时清空 `passedAt`）。若主人开场说明某节已在 Obsidian 提前读过，可直接跳过 `L0` 进入闭卷（仍受跨天 L4 硬红线约束）。
  - **同场防串味铁律**：同一场会话内，**绝不对刚学完/初读完的同一个当日 `L0` H2 当场做闭卷考或间隔回马枪**。
  - **跨天 L4 硬红线与全量通关制**：`L0` 当场封顶 `L1`；晋级 `L4` 必须经由**跨自然日（`today > prevLastCheckedDate`，≥1 次睡眠巩固）后的无提示独立提取**（`--force-same-day` 仅作人工纠偏逃生门）。`deferred` 推迟项仅排到本篇最后面、不阻塞活跃 H2 推进，且即便已初读（`L1–L3`）一旦标 `deferred` 也会被挡回 Anki 后排（放行条件严格为 `level >= 1 and not deferred`；`L4` 升级会自动清 `deferred` 不受影响）；所有非推迟 H2 达 L4 后，`queue`/`pick` 自动提示解冻下一推迟项；**仅当本篇全部 H2（含原推迟项，不含 `## 开放问题`）全部达 L4** 才晋级 `S3`（`+7d` 一次性待压测）。
  - **业务优先级脱钩与推后阶梯**：`init`/`triage`/`record`/`record-batch`/`sync-h2` 绝不覆写队列 `priority`（仅显式 `--priority` 或 `set-priority` 更新）。正常推进走原生 `update`（不递增 `deferCount`）：`L0→L1` 或 `L1→L2` `+1d`；`L2→L3` 或某 H2 新晋 `L4` 且全篇未完 `+2d`；全篇 H2 `≥L4` → `S3` `+7d`。主动跳过 `--skipped` 走原生 `reschedule`（不降级 `+2d`，递增 `deferCount`）；`ob-theme-review` 拍板晋级 `常青` 后执行 `socratic_ir.py graduate --topic <id>`（原生 `done --reason graduated`，`[L5/5 · 常青已毕业]`，淘汰 `2099` 占位日期）；增量新 H2 经 `sync-h2` 仅补考新 H2（原生 `upsert` 复激活），达标后直接重新毕业。重复 `sourcePath` 的条目先 `socratic_ir.py dedupe` 再写。
- **无感神经复习协议（零开关）**：每场会话开场**静默读取**目标课题正文的 `05_Study/` 双链，并（MN 在线时）用 `mn_live_query.py` 拉取 MN `知识树` 1 跳关联节点（优先 `冲突`/`支持`/`因果`/`相关` 边；MN 离线时降级为仅 OB 双链，不阻塞训练）；单个 H2 主线推演不打断，仅在单个 H2 刚通关或整场收尾时自然抛 1 道跨节点神经桥接追问，全部由 AI 内部完成，不向用户暴露开关或步骤。
- **原子记忆缺口回流红线（不越过 MN 直写 Anki，三轨挂靠分流）**：既有原子卡大多已在 Anki；若闭卷训练暴露出确需新增的闪卡，不得绕过 MarginNote 直写 Anki，应交办 `@MN与Anki负责人` 按以下三轨分流落库（职责零重叠）：① **纯切碎/良性冗余训练子卡**（有单张源母卡与原书父摘录支撑，仅补切碎单点、方向翻转、反例/失效边界或易混对撞，背面允许 ≤ 60 字极简短答）：顺着课题中的 `marginnote4app://note/` 回链直接建在源主命题卡下方（深度 2，卡片级 `skipInbox: true`，**不挂载 `知识树`**），同步至同名复习卡组并由 `MNGraphResolver` 1 跳源子卡穿透自动继承同级 L1 放行优先级；② **全新独立原书知识点/主命题**：按常规 `mn-distill` 建严谨主命题卡并挂载引用卡至 `知识树 / inbox` 留待整理；③ **无单一原书母卡的自产衍生卡（`sourceSkill: "mn-self-card"`）**：
  - **收卡边界**：仅收无单一原书母卡/原摘录支撑的自产通用知识（跨命题综合规律、苏格拉底闭卷反例、实操语法配方、`ob-hypothesis` 假设结案结论）；只收脱敏后可跨项目复用的通用学科/建模规律，具体项目参数、临时报错或个人情绪锚点一律留 Obsidian；
  - **默认卡型（命题自足优先）**：因无原书母卡承接，落入「自产综合与衍生卡」子脑图的卡片**默认优先采用独立陈述式命题句式 + Cloze 挖空卡**（1–2 空、省略 `question`），确保在脑图与 Anki 中自带完整命题主干、便于回溯查找，仅当 Cloze 无法自然承载时才退回问答卡（挂在既有原书源母卡下方的轨道 ① 深度 2 钻练子卡因有父卡承接，仍可采用问答卡）；
  - **物理落位与双轨分流**：落当年输入学习集下的平行专属子脑图（如 `2026-自产综合与衍生卡`，跨年后按年建 `2027-自产综合与衍生卡`），内部按受控学科大类分枝（如 `运筹与最优化`、`工业工程与布局`、`数据库与系统`、`机器学习`）；默认 `skipInbox: true` 不进 `知识树`，仅 `ob-hypothesis` 结案或成熟可被多篇课题引用的独立新命题显式勾选挂引用卡进 `知识树 / inbox`；同步浅绿同名复习卡组 → Anki；
  - **来源指针与三入口收口**：由 `socratic-tutor` 闭卷收尾、`ob-hypothesis` 假设结案或主人平时口头点名三入口触发，统一由 `知识管理主管` 整理脱敏通用命题与 `#from/<topicId>` 课题级多标签，交 `MN与Anki负责人` 通过 `mn-distill` 受控子模式（`meta.sourceSkill: "mn-self-card"`）落库（出处声明与轻量终审签章见 §5）。
- **产出回流去向**：
  - 全部 H2（含原 `deferred` 项）跨天闭卷达 `L4` → 课题转 S3（新开会话交 `ob-theme-review` 压力测试）；
  - 暴露的盲区与缺口分流：课题缺口按第 2 节三类标签回流 `mn-distill` / `ob-hypothesis` / `mn-zettelkasten` / `mn-audit`；
  - 暂记的术语冲突/新边界词 → 待本场收尾时，统一拉起 `ob-glossary`（模式 1）确认落盘。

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
  - 待用户勾选确认（建议将选中的外部博文剪藏进 `07_Resource/Clips/` 或导入 MarginNote 获取真实目录/页码）后，回流进入 `ob-reading-guide` 模式 1 编排衔接式阅读指引。

### 4.3 `socratic_ir.py export-priorities`（跨 Bot 只读契约，schemaVersion: 2）

- `知识管理主管` 仅通过 `socratic_ir.py export-priorities --json` 向 `MN与Anki负责人` 提供只读课题优先级清单（保持 `schemaVersion: 2` 向后兼容，顶层显式输出 `releaseMinLevel: 1`，消费端缺省回退 `4` 兼容旧快照；放行条件严格为 `level >= releaseMinLevel and not deferred`，故 `L0` 与 `deferred` 项均不进入 `releasedH2s`/`releasedNoteIds`），不写入 Vault。每个 `activeTopics[]` 条目含 v1 兼容字段（`topicId/relPath/title/status/priorityScore/nextReviewAt/intervalDays/overallLevel/stage/mnRoots/footnoteNoteIds`）与 v2 字段：
  - `businessPriority`（1–10，脱钩后的业务优先级）、`graduated`（bool）、`latestReleasedAt`（`releasedH2s` 中最大规范化 UTC ISO `releasedAt`，无则 `null`）、`latestPassedAt`（仅 `level >= 4` H2 的最大规范化 UTC ISO `passedAt`，专指 `L4` 独立通关时间，无则 `null`）；
  - `releasedNoteIds` / `releasedH2s` / `unreleasedH2s`：单 H2 放行——**`level >= 1 and not deferred`**（完成 `L0 → L1` 即解锁对应 Anki 新卡进入前排候选，与苏格拉底 `L4` 通关/`S3`/毕业门槛彻底解耦）；`releasedH2s[]` 每项含 `id`、`h2`、`level`、`noteIds`、`releasedAt`（规范化 UTC ISO，取 `readAt` 或回退 `passedAt`/`lastCheckedAt`）、`passedAt`（仅 `level >= 4` 非空，否则 `null`）；
  - 扫描范围 = `orca-ir-queue` 中 `study` 条目 ∪ `~/.local/state/orca-ir-queue/socratic-state/*.json` 中 `graduated == true` 的课题（`status: "done", doneReason: "graduated"` 的已毕业课题仍留在 `activeTopics[]` 且 `graduated: true`，保持 Anki 前排资格）；`dormantTopicIds` 为非毕业暂停/终态课题（`suspended` 或非毕业 `done` 或 `year >= 2099`）；`priorityScore` 保证为非空数值（缺省回退 `businessPriority`）；`sourceDeck` 为 `"orca-ir-queue"`；`雏形` 双向排除；
  - 排序：`(-businessPriority, effective_ts is None, desc(effective_ts), nextReviewAt, topicId)`，其中 `effective_ts = latestReleasedAt or latestPassedAt`（同业务优先级下按放行时间倒序统一排序，不按 L 级分层）。
- Anki 新卡继承课题业务优先级的后续动作（MN 子树展开、AnkiConnect 新卡重排/打标/`sync`）由 `MN与Anki负责人` 承接，本侧不改动 MarginNote 或 Anki。
  - **自产衍生卡 `#from/<topicId>` 多标签放行与继承口径（`sync_ir_priorities.py`）**：① 关联的**任一来源课题**处于活跃且有 ≥1 个已放行 `L1` 小节（或已毕业常青），即放行至 Anki 前排；② 关联多个来源课题时，取其中最高 `businessPriority`（同优先级按 `latestReleasedAt` 倒序）；③ 仅当全部来源课题均手动休眠（非毕业暂停/终态）或仍为 `雏形`/全 `L0` 未读时，留在 `due >= 100000` 储备池；④ 来源课题未来走 `ob-topic-split` 拆分时，不强行批量改写 MN 历史标签，保留原编号继续生效（必要时再按需补新编号标签）。
- **Anki 双通道反向痛点回流契约**（`MN与Anki负责人` → `知识管理主管`）：
  - `is:suspended` 卡 → 进入 MN 制卡质量重构 SOP（`mn-card-diagnose` / `mn-audit` / `mn-zettelkasten` 判定原子化与问法问题，回溯父摘录与同源兄弟卡整体分析，不直接删卡）；
  - **`mn-card-diagnose` 跨 Bot 联动契约**：MN 侧经主人逐项拍板 + `知识质检官` 轻量终审签章（`PASS`，`overrideUsed: false`，`meta: {"sourceSkill": "mn-card-diagnose", "ownerApprovalRef": "<ref>"}`）后原地改/删卡（原地重构走 `stage: "distill"`，删卡走 `stage: "zettelkasten"` + `redFlags: ["DELETES_REFERENCED_CARD"]` + 非空 `ownerOverrideRef`）；若涉及删卡或合并，交办 `知识管理主管` 核查 `05_Study/` 中失效的 `marginnote4app://` 脚注，OB 侧经主人确认与 `知识质检官` `stage: "topic_output"` 轻量终审签章后，调用 `ob_topic_apply.py --source-skill mn-card-diagnose --owner-approval-ref <ref>` 落盘并写入 `meta.sourceSkill = "mn-card-diagnose"`、`overrideUsed: false`；
  - `prop:lapses>=3` 且未暂停 → 经 `releasedH2s`/`unreleasedH2s` 反查所属 `05_Study/` H2，提示召回 `socratic-tutor` 补考，或按双轨策略在对应源主命题卡下方补建切碎/良性冗余训练子卡（`skipInbox: true`）或走 `mn-dissect` 拆卡。

## 5. 全链路去人工评审与防绕过签章协议（`knowledge-qa` v1）

本节固化四 Bot 权责隔离、六项认知主权保留与防伪签章治理协议（接口契约单一事实源：`~/.config/knowledge-qa/CONTRACT.md`）：

- **四环节去常规人工评审**：`mn-dissect`、`mn-distill`、`mn-zettelkasten`、`ob-topic-output`（含公网发布 `garden_publish`）。生产 Bot 仅在取得独立只读 Bot **`知识质检官`** 签发的 Ed25519 放行回执（`qa-verdict.json` + `.sig`）后方可调用写入/发布脚本；所有生产脚本调用公共验签工具 `~/.config/knowledge-qa/qa_verify.py`，写后原子追加审计日志 `~/.local/state/knowledge-qa/write-events.jsonl`。
- **`mn-card-diagnose` 轻量终审签章路径**：人工逐项拍板的闪卡诊断/失效脚注修补经 `知识质检官` 轻量终审签章（`PASS`，`overrideUsed: false`）放行落库时，写入脚本在 `write-events.jsonl` 的 `meta` 中记录 `{"sourceSkill": "mn-card-diagnose", "ownerApprovalRef": "<主人确认引用>"}`（MN 原地重构 `stage: "distill"`；MN 删卡 `stage: "zettelkasten"` + `redFlags: ["DELETES_REFERENCED_CARD"]` + 非空 `ownerOverrideRef`；OB 失效脚注修补 `stage: "topic_output"` via `ob_topic_apply.py --source-skill mn-card-diagnose --owner-approval-ref <ref>`），防止每日 `qa_reconcile.py` 误报并供周报分列统计。
- **`mn-self-card` 轻量终审签章路径**：无单一原书母卡的自产衍生卡（见 §4.1）落库前，卡片正文/脚注必须**强制声明非原书来源**（如跨命题综合、苏格拉底反例验证或假设结案，严禁伪装 PDF 摘录）；统一走「主人逐卡确认文案 → `知识质检官` `--chat new` 净窗轻量终审签章（核事实正确性、通用脱敏无项目敏感/琐碎参数、符合原子化标准，`stage: "distill"`，`verdict: "PASS"`，`overrideUsed: false`）→ 验签写库并记入 `write-events.jsonl`（`meta: {"sourceSkill": "mn-self-card", "ownerApprovalRef": "<主人确认引用>"}`）」，与每日 `qa_reconcile.py` 防绕过对账 100% 闭环。
- **六项认知主权保留（严禁去人工把关）**：
  1. 阅读指引底座与白天卡点的 **5 分钟一手原文/原图初读门禁**；
  2. **`socratic-tutor`**（闭卷提取、跨天 L4 晋级与显式收工落盘）；
  3. **`ob-theme-review`**（≥2 轮独立对抗答辩与 `生长中 → 常青` 拍板）；
  4. **`ob-hypothesis`**（假设立项、判定标准预注册与终态裁决）；
  5. **`ob-glossary`**（领域/项目两级受控词表边界定名与晋升）；
  6. **`ob-area-audit`**（签核续期、豁免与红灯熔断拍板；只读巡检维持自动）。
- **绿 / 黄 / 红分级风控**：
  - **绿灯（全自动直写）**：L0 机械硬门全通 + `知识质检官` 盲审 `PASS` + 无红灯标记 → 签发 Ed25519 回执直写落账；
  - **黄灯（自动返工闭环）**：检出 Blocking 缺陷 → 按逐条证据清单修订重跑 L0 并送二审（升级 Neon High），**最多自动返工 2 轮**；
  - **红灯（硬阻断 + `Needs you`）**：返工满 2 轮未过、流程异常/超时、启用任何逃生开关（须主人批准的 `owner-override-receipt.json`）、触发 `mn-dissect` 反向反馈门、`mn-zettelkasten` 含 `createTopRoots`/`deletes`、`ob-topic-output` 公开稿命中脱敏词表/专检拦截、大面积删段/删脚注、疑似重复建文、直接写入 `状态: 常青`。
- **逃生开关收归人工回执**：生产脚本废除自主传参绕过能力（`--allow-raw-ocr`、`--allow-ocr-drift`、`--allow-unreviewed`、`--force`、`--no-digest` 等均须绑定 `--owner-override-receipt <path>`），无合法人工授权直接 `exit 2` 阻断。
- **公网脱敏双保险**：本机私有脱敏词表位于 `~/.config/knowledge-qa/public-redact-terms.json`（权限 `600`，绝不入 Git/Obsidian/镜像）；`ob_topic_apply.py` 与 `publish_garden.py` 均强制校验零命中 + `知识质检官` Neon High 脱敏专检 `publicRedactionChecked: true` 签章。
- **事后免疫（日检 + 周抽 + 财务联动）**：
  - 每日 09:00 联动运行 `qa_reconcile.py`（0-Token 交叉核验 MN 变更与镜像 Git diff 对账 `qa-ledger.jsonl` / `write-events.jsonl`），检出裸写或逃生阀立即告警；
  - 每周一 09:00 由 `知识质检官`（Neon High）随机盲抽上周 **10%** 全自动直写产物输出良率周报，呈报主人并同步抄送 **`财务主管`**。
- **模型分层口径**：L0 确定性脚本保持 0 Token；L2 执行类工作（代码实现、单测、脚本编写、重构、仓库级检索排查）默认 **Codex `deepseek-flash`**（`--agent codex --model deepseek-flash --effort high`，严禁 `deepseek-v4-pro`）；同一工程切片或知识 Ticket 的 `deepseek-flash` R1 若被判黄灯，R2 修复自动回退 **`Gemini Helium (Medium)`** 一次修过；L1 本地免费 `glm-ocr`；`知识质检官`/`工程质检官`、L1 高阶架构决策、L4 视觉设计与知识强协议终审均保留 **Gemini Neon**（常规盲审 Medium，高危/二审/脱敏专检/周度 10% 抽检及既有升档触发器用 High），严禁 `xhigh`。
- **子代理 ≤30 步硬切片红线**：任何自执行或派发给 Antigravity Worker / 子代理的批处理任务，**单个 subagent 严禁超过 30 步**；大批量课题拆分、增量阅读批处理或批量整理任务必须按章节或每 **10–15 条** 拆分为独立短批次，并只传入最小化精简上下文。
- **技能脚本受控落盘（`engineering-qa` 强门禁）**：`ask-knowledge/scripts`、`ob-glossary/scripts` 等被 `~/.config/engineering-qa/skill-baseline.json` 纳管的技能脚本归口 `engineering-qa` 管辖；每次修改均须送 **`工程质检官`** 签章并通过 `eng_qa_gate.py verify-skill-apply --update-baseline` 原子落盘并刷新基线，严禁直接裸改。涉及日期/时间/跨天判定的脚本（如 `socratic_ir.py` / `test_socratic_ir.py`）在修改、TDD 或送审前须先在本地 0-Token 自检：① 固定三时区测试复验（默认时区 + `TZ=UTC` + `TZ=America/New_York`）；② 自跑 `python3 ~/.config/engineering-qa/eng_test_audit.py` 清零机械缺陷与 `SELF_REFERENTIAL_ORACLE`（严禁测试调用被测生产函数计算期望值）。

## 6. Ticket 流水线与全链路净窗隔离协议（`job_runner.py`）

为彻底消除长上下文退化，前半程加工流水线采用 **L0 磁盘 Job/Ticket 状态机 + 接力式 `--chat new` 净窗隔离**（契约单一事实源：`~/.config/knowledge-qa/CONTRACT.md` §6–§7）：

### 6.1 一票一净窗硬隔离（`--chat new`）

- **全链路强制净窗**：所有 Ticket 派发、所有质检盲审（`round: 1` 初审与 `round: 2` 二审）以及所有生产方 `round: 2` 返工，一律使用：
  ```bash
  orca orchestration send --to 'bot:<ownerBot>' --chat new \
    --subject '[<jobId>/<ticketId>] <阶段简述>' \
    --body-file <prompt.md>
  ```
- **统一标题前缀**：生产接力使用 `[<jobId>/<ticketId>] <阶段简述>`；质检送审使用 `[QA/<jobId>/<ticketId>/R<1|2>] <stage>`。
- **质检盲审净窗输入**：只投递一手原始证据路径、待审产物路径、L0 校验报告与阶段 Rubric，严禁携带作者起草推理或上一轮审阅对话。
- **生产方 R2 返工净窗输入**：当质检返回 `verdict: "REWORK"` 时，调用 `job_runner.py rework` 派生 `round: 2` 返工任务并以 `--chat new` 唤醒——同一知识 Ticket 若 R1 由 `deepseek-flash` 执行，R2 修复自动回退 `Gemini Helium (Medium)` 一次修过；**仅喂「一手原始证据路径 + 第 1 轮草稿路径 + 逐条 `blockingIssues[]`」**，彻底切断第 1 轮推理锚定；返工修完重跑 L0 后同样以 `--chat new` 送质检官 `round: 2`（质检官保留 Gemini Neon，既有高危/黄灯复审升 High）；若第 2 轮仍未过，由 `job_runner.py rework` 自动升级 `blocked_red`（`MAX_REWORK_ROUNDS_EXCEEDED`）。

### 6.2 Job 生命周期、并发锁与自动清理

- **运行期目录**：`~/.local/state/knowledge-jobs/<jobId>/`（可用 `KNOWLEDGE_JOBS_DIR` 覆盖，绝不进 Obsidian 个人知识库或 Git 镜像仓库）：
  - `job.json`：任务头、来源与 `outline-plan.json` 路径、`createdSkeleton`、依赖边与状态统计；
  - `tickets/<ticketId>.json`：自包含票据（inputs / expectedOutputs / outputs / `qaTicketId` / `verdictPath` / `batchManifestSha256` / `reworkContext` / `redFlags`）；
  - `artifacts/`：临时中间产物与净窗提示词。
- **并发护栏**：单 Job 全局最大并发 **`≤ 2`**；MNBridge 单飞队列（`mn-dissect` 12–15 页顺序切片）强制严格串行 **`concurrency = 1`**；可并行批单（如按 Topic 切分的 `mn-distill` 3–8 张/批）并发 **`≤ 2`**。
- **局部挂起与断点续跑**：任意票据命中红灯时仅调用 `job_runner.py block-red` 冻结自身及直接依赖下游，无依赖平行单照常跑完；`知识质检官` 统一在其 **Home Chat** 弹 `Needs you` 卡片请主人拍板。拍板后执行 `job_runner.py resume --job <jobId> --ticket <ticketId> [--override-receipt <path>]` 从磁盘断点续跑，绝不重跑已 `done` 前序单。
- **完工终报与自动清理**：所有 Ticket 达终态（`done` / `skipped_p2`）且 `知识管理主管` 在 Home Chat 发送 1 份紧凑终报后，执行 `job_runner.py finalize` 自动递归清理 `~/.local/state/knowledge-jobs/<jobId>/` 全部临时文件；永久审计证据统一留存 `~/.local/state/knowledge-qa/qa-ledger.jsonl` 与 `write-events.jsonl`（带 `jobId`、`ticketId` 与可选 `batchManifestSha256` 索引），次日 `qa_reconcile.py` 对账零误报。

### 6.3 `batchManifestSha256` 密码学绑定与学科标签分区根表

- **锁批清单与精确对账**：`mn-zettelkasten` 通过 `mn_prepare_review_pack.py lock-batch` 确定性锁定单批 **15–20 张或单书** 卡片生成 `batch-manifest.json`（含 `lockedInboxIds[]`、`disciplineTags[]` 与 `manifestSha256`）；`audit_zettelkasten_plan.py --batch-manifest <path>` 强制校验 `plan.json` 的 `expectedInboxIds` 与 `lockedInboxIds` 100% 精确相等，杜绝少审或混入他书积压卡。
- **学科分区根表**：`mn_prepare_review_pack.py build-pack` 按本批受控学科标签（GB/T 13745-2009 一级/二级学科分区，含同书已有根及交叉学科根）过滤生成紧凑的 `moc-roots-scoped.md`；遇跨学科未命中概念时，净窗按需调用 `mn_locate.py --query <词>` 查全量索引。
- **防篡改哈希入签章**：`stage: "zettelkasten"` 分批模式下，`qa-verdict.json` 必须写入并签章绑定 `batchManifestSha256`；验签端传 `--expected-batch-manifest-sha256` 强制校验（缺失报 `BATCH_MANIFEST_HASH_MISSING`，不一致报 `BATCH_MANIFEST_HASH_MISMATCH`），并透传写入 `qa-ledger.jsonl` 与 `write-events.jsonl` 接受每日 0-Token 对账。

### 6.4 `preread-contract.json` 端到端闭环（v1）

- **初读持久化与自包含 SVG**：生成 5 分钟初读包 HTML 时，同步将 `preread-contract.json`（初始 `ownerConfirmed: false`）与所有 `kind: "preread_svg"` 独立文件 `<vid>.svg`（**必须自包含显式配色与浅色底板，禁止依赖 HTML CSS 变量**）写入持久化目录 `~/.local/state/knowledge-qa/prereads/<slug>/`。
- **主人确认与工单初始化**：主人初读反馈后回填各条目的 `status`（`keep`/`edit`/`drop`）、`target`（默认 `both`，支持 `anki_only`/`note_only`）、`ownerNote`、自绘 SVG `sha256` 及顶层 `ownerConfirmed: true`，随后以 `job_runner.py init --preread-contract <path>` 初始化工单（复制至 `<job_dir>/artifacts/preread-contract.json`，写入 `job.json` 的 `prereadContractPath` / `prereadContractSha256` 并向各阶段自动透传）。
- **三阶段覆盖映射**：
  - `dissect`：`dissect-draft.json` 顶层可选 `prereadCoverage`，核对 `status != "drop"` 且 `target != "note_only"` 的要点及 `pdf_figure` 真图（`preread_svg` 标 `ob_only`）。
  - `distill`：`review-draft.json` 顶层可选 `prereadCoverage`，核对 `target ∈ {"both", "anki_only"}` 要点及 `pdf_figure` 挂入保留卡片 `imageNoteIds`（`preread_svg` 标 `ob_only`）。
  - `topic_output`：随提审包产出**独立** `preread-coverage.json`（严禁写进 `05_Study/` 正文或 frontmatter），`ob_topic_apply.py --preread-contract` 验签绑定 `prereadContractSha256`、拦截 `prereadCoverage:` 与临时路径泄露，并将被引用的 `preread_svg` 原子复制至 `01_附件/image/preread_<slug>_<vid>.svg`（`pdf_figure` 沿用 `mn_<noteId8>_<id>.png`），纳入 `ob_study_lint.py` 缺图/孤儿图/临时路径泄露校验。
- **签章兼容与免检边界**：`qa-verdict.json` / `qa-ledger.jsonl` 新增可选字段 `prereadContractSha256`（仅验签端传 `--expected-preread-contract-sha256` 时强校验）。未走 5 分钟初读包的纯 MN 增量 Delta Sync、`mn-audit`、雏形卡、`ob-topic-split` 全部免检；P2 静默储备不产 OB 课题时仅核对 MN/Anki 端。
