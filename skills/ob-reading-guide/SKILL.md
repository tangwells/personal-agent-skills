---
name: ob-reading-guide
description: 生成、激活或瘦身 Obsidian 衔接式阅读指引（07_Resource/Personal/，guide_format: bridge），按项目问题查读哪页、记卡点队列、反哺拆解结论并交棒 05_Study/ 常青课题与 orca-ir-queue。
argument-hint: "新建/瘦身衔接式阅读指引 | 实际问题查读哪页 | 卡点反哺与资产交棒"
---

# Obsidian 衔接式阅读指引（问题 ↔ 知识）

> **自动流水线路由**：`driverMode: l0_drive` 的 T5 自动反哺净窗请优先读取本目录 [`pipeline-sop.md`](./pipeline-sop.md) 与 `~/.config/knowledge-qa/qa-contract-compact.md`；仅人工建档、瘦身重构或查指引时通读本完整 `SKILL.md`。

把宝贵的业余学习重构为**问题驱动的知识桥接层**：阅读指引只做「白天项目/实际问题 → 该读哪 2–3 页 → 拆解结论落到哪里」的衔接单（Learning SPEC，目标 3–6 KB），白天撞到真实卡点按症状精狙，拆解出的可迁移机制沉淀进 `05_Study/` 常青课题，项目约束与执行清单回流 `04_Project/` 或硬资产 `技术契约`。

所有阅读指引位于 `07_Resource/Personal/`（默认命名 `YYYYMMDD-<主题>阅读指引.md`），主格式为衔接式 `bridge`，向后兼容架构师格式（`architect`）与存量旧格式（`legacy`）。不再生成新的架构师式长指引，也不提供开工/验收清单调取（该职责已迁至 `04_Project/` 与硬资产 `技术契约`）。

## 通用纪律

- **写入红线**：任何库内笔记及渐进调度队列的新建或改写，必须严格执行「先完整预览（Markdown diff + `~/.gemini/config/skills/ob-reading-guide/scripts/ir_points.py --dry-run`）→ 等用户确认 → 写入 → 回读校验」；**例外**：新建阅读指引 + 存量阅读指引的非重构类增量补充（追加材料索引、补路由行、修正旧留痕、卡点反哺回填与深链回写），在材料清单/方案获确认后免完整 Markdown 预览直接落盘并完成 `scan_guides.py`（`verify`）回读校验（及涉及队列时的 `ir_points.py`（`status`）回读校验）与摘要汇报（结构重构及其他存量笔记修改仍严格先预览确认）。**Ticket 流水线自动反哺例外**：由 `job_runner.py` 在全部分片 `mn-dissect` 完工后以 `--chat new` 净窗唤醒时，因材料与跳过边界已于 5 分钟初读门禁获主人确认，直接执行模式 3 增量反哺与队列归档/底座顺延并严格过安全校验（见模式 3 第 6 步），手调行为 100% 保持不变。
- **单文件边界**：模式 3 反哺更新仅修改目标阅读指引本身（及配套 `orca-ir-queue` 阅读点状态）；若拆解中出现可证伪假设或独立项目闪念，只给出路由提示（`/ob-hypothesis` 或 `/ob-capture-spark`），不跨目录写入。
- **列表缩进规范**：写回 Obsidian 的二级/多级列表每层统一 4 空格（或 1 个 Tab，与 Obsidian 默认 4 格一致），禁止用 2/3 空格的最小 CommonMark 缩进（Obsidian Live Preview 会只缩半格且不显示竖向缩进线）。
- **渐进阅读点管控策略**：
  - 整篇指引（`07_Resource/Personal/`）不作为复习对象，纯粹承担问题锚点、行动队列、路由表与资产追踪职责；
  - 仅把两类细粒度块级阅读点纳入 `orca-ir-queue` 统一队列（`sourceKind: guide`，`sourcePath` 相对 Vault 根）：
    1. **`2.1 冷启动底座`**（bridge；旧架构师格式对应 `0.3`）（顶层普通 `- ` 列表，不挂 `- [ ]`、不包 Callout）：不论底层材料在 `07_Resource/Clips/` 还是 MarginNote，统一以指引内该条目块（`^IR-xxxxxx`）作为轻量块级阅读点（默认优先级 `5`），**每篇活跃指引同一时间最多入队 1 条底座**；读完标 `✅ YYYY-MM-DD` 并注明交接去向后自动顺延激活下一条未读底座；
    2. **`2.2 白天卡点队列`**（bridge；旧架构师格式对应 `4.3`）（普通 `- ` 列表 + 4 空格缩进子项，不挂 `- [ ]`）：状态分 `待补读 / 已反哺 / 无需补读`，凡标为 `待补读` 的卡点均挂 `^IR-xxxxxx` 入队（默认优先级 `7`，高于常驻底座），拆解反哺后改 `已反哺` 并归档阅读点；尚无对应指引的临时补读卡点可先在当日日志普通列表块挂 `^IR-xxxxxx` 暂管。
- **frontmatter 契约**：`guide_format: bridge`、`status: active | dormant | archived`（默认 `active`）、`projects` 列表绑定活跃项目。`status: dormant` 暂停时，须把该指引在 `orca-ir-queue` 中的活跃阅读点全部归档（`~/.gemini/config/skills/ob-reading-guide/scripts/ir_points.py done --guide <指引>`），恢复学习时经模式 1 重新激活。
- **统一排期与交棒规则**：
  - `orca-ir-queue` 中 `sourceKind: guide` 的活跃到期底座/卡点与到期 `05_Study/` S2 课题共入 `~/.gemini/config/skills/ask-knowledge/scripts/socratic_ir.py queue`，严格按 `(-businessPriority, nextReviewAt, itemId)` 排序并默认全量返回；轮到指引底座/卡点走 5 分钟一手原文门禁或反哺，需交办 `@MN与Anki负责人` 裁原文时异步派出不阻塞。暂停或结束时用 `~/.gemini/config/skills/ob-reading-guide/scripts/ir_points.py reschedule` 推后跳过 `+2d` 或等原文窗口 `+1d`（递增 `deferCount`、不改 `businessPriority`），完成才 `done`；课题侧原版存档与顺延见 `shared-protocols.md` §4.1；
  - 一旦某条底座或卡点在 `05_Study/` 中被课题化（立题或合入常青课题），**立即**用 `~/.gemini/config/skills/ob-reading-guide/scripts/ir_points.py done --block-id <IR-xxx>` 归档其指引侧阅读点，让排期干净交棒给 `05_Study/`（`sourceKind: study`），避免同一内容重复推送。
- **术语联动**：本 skill 不直接写 `07_Resource/术语/`，遇术语冲突、`_Avoid_` 词或边界词（含批量收割 `2.2` 陌生术语）时内联拉起 `/ob-glossary` 落盘后再继续。
- **出处护栏**：只在核验过原文、`07_Resource/Clips/` 本地剪藏全文、真实目录、旧指引或 `mn-bridge` 节点时填写精确章节与图/表号；尚未拿到原文的材料仅写主题与检索线索，并显式标注「待核验具体章节/页码」，禁止凭记忆编造 `Sec. / Fig. / Table` 编号。
- **脚本入口**（Python 3.9 标准库，底层调用 `orca-ir-queue` CLI）：
  - 只读扫描与交叉校验：`~/.gemini/config/skills/ob-reading-guide/scripts/scan_guides.py`（支持 `index`（含 `--status` 过滤）/ `search` / `checklist` / `clips` / `verify`，其中 `verify` 自动经 `orca-ir-queue list --source-kind guide --json` 交叉核对队列与 frontmatter 状态）；
  - 渐进阅读点直写管理：`~/.gemini/config/skills/ob-reading-guide/scripts/ir_points.py`（支持 `status` / `gen-id` / `add-base` / `add-snag` / `reschedule` / `done` / `sync-batch`；支持 `ORCA_IR_QUEUE_BIN` 与 `ORCA_IR_QUEUE_STATE_DIR` 覆盖，默认使用 `~/.local/bin/orca-ir-queue` 与 `~/.local/state/orca-ir-queue/`；`reschedule` 支持 `--days N`（默认 2）或 `--schedule-date YYYY-MM-DD`，保权保态并递增 `deferCount`；`sync-batch` 将 `done[]` / `reschedule[]` / `upsert[]` 转为单次原子 `orca-ir-queue sync-batch` 调用；`add-base` / `add-snag` / `sync-batch` 的 upsert 入队与更新会只读解析目标指引卡点行并透传可选 `sourceAnchor`（优先级：行尾 `^block-id` 或同源 wikilink 块引用 > 同源 wikilink 标题引用 > 列表项 snippet（剥离前缀、折叠空白、≤ 80 字符，空内容回退最近标题）；无有效锚点时不传该字段）；`add-base` / `add-snag` 对 `status: dormant | archived` 指引默认拒绝（`--force` 放行）；所有写操作支持 `--dry-run`，`--no-reload` 仅作兼容空操作）。

## 模式分发

先判断用户意图进入对应模式；若意图横跨两个模式（如“查指引顺手记一条卡点”），按序完成当前主模式后再提示下一步：

| 用户意图 | 进入模式 |
| --- | --- |
| 给一批论文/书单/主题新建问题↔知识衔接单，或把旧指引瘦身重构为衔接式 | **模式 1：新建 / 瘦身重构衔接式阅读指引** |
| 白天遇到实际问题或陌生概念，想查已有指引该读哪几页 | **模式 2：实战按症状查指引指路** |
| 记录白天卡点，或把 30 分钟拆解结论/实测边界/MN 链接反哺写回，或底座完工交棒 | **模式 3：卡点记录、拆解反哺与资产交棒** |

---

## 模式 1：新建 / 瘦身重构衔接式阅读指引

**进入前先读取模板与质量自检规则**：[`references/bridge-template.md`](references/bridge-template.md)。

1. **创建闸门（先确认项目拉动）**：衔接式指引必须绑定**上游活跃项目或真实白天问题**（frontmatter `projects:` 至少 1 项，或 `## 1` 写清问题锚点）。仅有主题而无项目/问题拉动时**不创建整篇指引**：只给 2–3 个检索关键词与「先有真实卡点再来」的建议，或转查 `05_Study/` 常青课题；旧指引被重新激活（`status: dormant → active`）同样先确认当前活跃项目/问题。
2. **汇集输入与前置选材**：支持四类输入——(a) 书单/论文/剪藏清单、(b) 主题 + 真实工作痛点、(c) `07_Resource/Personal/` 中的存量旧指引、(d) 经 `mn-bridge` 读取 MarginNote 书目目录或直接读取 `07_Resource/Clips/` 本地剪藏全文。
   - **仅有实际问题/主题、尚无材料清单时（前置路由）**：不得凭记忆直接编书单起草指引。先完成三步轻量选材：① **三源盘点本地存量**——查 `MarginNote` 已有书库（向 `@MN与Anki负责人` 发 `mn-search` 结构化检索包：`mode=guide`、`query`、`terms` 3–5 个中英核心词、可选材料类型，回传 L1 知识树/笔记深链与 L2 书目章节覆盖度）、运行 `python3 ~/.gemini/config/skills/ob-reading-guide/scripts/scan_guides.py clips -q "<关键词>"` 盘点 `07_Resource/Clips/` 已有剪藏（按 `T1` 一手官方/核心构建者长文 > `T2` 深度工程复盘 > 过滤杂谈分层）及扫一眼 `05_Study/` 相关课题；② 存量不足或缺少全局底座时，调用 `deep-research`（或联网检索）补缺——经典学科优先综述论文、经典教材目录与行业标准，前沿快演进领域（如 AI Agent / 工程工具链）优先**一线厂商官方工程博客、核心构建者长文与权威架构文档**，产出一份**候选短名单（1–2 篇全局底座 + 3–5 篇按需专项材料，附真实出处与选材理由）**；③ 待用户勾选确认材料清单（建议将选中的外部博文剪藏进 `07_Resource/Clips/` 或导入 MN 以获取真实小节/目录）后，再进入下文起草。
3. **轻量前置对齐**：若用户未说明当前真实项目场景、已有基础或目标深度，先追问 **1–2 个最小问题**（如当前卡住的实际场景、希望侧重哪类约束/应用），避免盲写；若输入已充分则直接起草。
4. **按 5 节衔接骨架起草**（依据 `references/bridge-template.md`）：
   - `## 1 问题锚点与外包边界`：3–5 行写清上游 `projects`/`areas`、核心问题与「直接交给 AI / 跳过不学」范围，不写 `0.1` 飞轮 Mermaid、不写 `0.2` 教程样板；
   - `## 2 行动队列`：`2.1 冷启动底座` 挑出总投入 `< 1 小时` 的 1–3 个全局地图节点写入顶层普通 `- ` 列表（不包 Callout、不用 `- [ ]`），`2.2 白天卡点队列` 预留空队列；
   - `## 3 症状 → 材料按需路由表`：4 列（`现场症状 / 困惑 | 材料编号 | 30 分钟只读页段 | 直接跳过`），其余材料全部压入该表（遵守出处护栏：未拿到原文/目录的材料标注「待核验具体章节/页码」）；
   - `## 4 产出与资产追踪`：只放派生 `05_Study/` 课题、`04_Project/` 决策与硬资产 `技术契约`（`SPEC.md` / `MODEL.md`）的双链去向；
   - `## 5 材料索引`：`[底座]` / `[按需]` 标注，附已核验 MN 深链或 `07_Resource/Clips/` 路径。
5. **瘦身重构旧指引的强保护规则**：
   - 保留 `frontmatter` 业务元数据；无损保留所有已完成进度（底座 `- [x]` 与日期转为 `✅ YYYY-MM-DD`）、所有 `marginnote4app://` 深链、有效块级锚点（`^IR-...`）以及上下游双链；
   - 重构为 `bridge` 时**先预览再落盘**（存量笔记修改不豁免），并在预览中**显式列出迁移去向**：旧支柱二/三中经用户验证过的原理性结论 → `05_Study/` 课题（候选课题名 + 建议走 `/ob-topic-output`）；旧 `4.1/4.2` 执行清单 → `04_Project/` 项目笔记或硬资产 `技术契约`；大段代码/演练题明确提示移除或折叠处理。
6. **预览确认、落盘与首批底座激活**：
   - 新建默认路径：`07_Resource/Personal/YYYYMMDD-<主题>阅读指引.md`；
   - 新建或存量非重构类增量补充：材料清单/方案获确认后免完整 Markdown 预览直接落盘，跑 `scan_guides.py`（`verify`）与涉及队列时的 `ir_points.py`（`status`）回读校验并汇报精简摘要；结构重构及其他存量笔记修改：展示结构改动摘要、完整 Markdown 预览与迁移去向清单，获确认后落盘；
   - 若该指引立即投入活跃学习，用 `ir_points.py`（`gen-id`）生成 `^IR-xxxxxx` 并展示 `~/.gemini/config/skills/ob-reading-guide/scripts/ir_points.py add-base --dry-run` 预览（严守单指引活跃底座 ≤ 1），获确认后写入指引与 `orca-ir-queue` 并回读校验。

**完成标准**：已过创建闸门（绑定活跃项目/问题）；材料清单已获用户确认且无凭空编造的章节/图表号；文件与 `orca-ir-queue`（若激活）已完成写入与回读，且 `scan_guides.py`（`index`）识别为 `[bridge]`（旧指引未重构时识别为 `[architect]`/`[legacy]`）、`scan_guides.py`（`verify`）（含队列交叉校验）零断链零报错。

---

## 模式 2：实战按症状查指引指路

1. **先跑确定性检索**：
   ```bash
   python3 ~/.gemini/config/skills/ob-reading-guide/scripts/scan_guides.py index
   python3 ~/.gemini/config/skills/ob-reading-guide/scripts/scan_guides.py search -q "<提取 2-4 个核心症状/概念词>"
   ```
2. **精读命中片段**：对排名前 1–2 的命中指引，读取对应行号上下文（`3. 症状路由表`、`2.1` 底座、`2.2` 卡点，或旧架构师/旧格式指引对应章节）。
3. **按固定三段式输出诊断（保持精简）**：
   - **① 定性定位与命中指引**：给出 clickable `file://` 链接与格式（`[bridge]`/`[architect]`/`[legacy]`），指出该问题在经典谱系中的名称；若命中旧格式指引，同时提示其尚未瘦身为衔接式；
   - **② 业余 30 分钟只读哪里**：精确到具体论文/书目的章节、图/表号（附已有 `marginnote4app://` 链接），并明确列出**直接跳过**的部分；
   - **③ 闭环去向**：询问是否把该卡点以 `待补读` 记入目标指引 `2.2` 并同步纳入 `orca-ir-queue`（`sourceKind: guide`）排期（进入模式 3），或该问题本质是可迁移机制/常青课题而转 `05_Study/` / 无本地覆盖时走 `deep-research` 补缺。
4. **未命中或卡点需在 MN 存量精狙找材（含上游精准门禁）**：若 `07_Resource/Personal/` 中无相关指引或既有路由尚未锁定精确页码，先向 `@MN与Anki负责人` 发 `mn-search` 检索包（`mode=snag` + 1 句 `query` + 3–5 个中英 `terms` + 可选材料类型），接收其回传的 L1 深链、L3 2–5 页紧凑原文窗口（含 `evidenceSnippet`、能否直接回答判定与可直连 `mn-dissect` 的 `dissectHint`）；**上游精准门禁（仅针对 `2.1` 底座与 `2.2` 白天卡点，不泛化至非指引批量整理）**：准备送入 `mn-dissect` 拆卡前，请 `@MN与Anki负责人` 先回传 **2–3 页紧凑原文窗口 + 关键图表**（初读窗口 HTML 必须遵循锁定的暖调纸本模板 `~/.orca/bots/mn-anki/skills/mn-dissect/assets/preread-warm-template.html`：双主题暖纸、悬浮目录、离线 W3C MathML、文章式叙事、严禁裸截图堆砌），供主人花 **5 分钟亲眼初读**并收集 **1–3 句现场直觉与跳过边界**后，再一并附带进 `mn-dissect` 交办包（并注明已亲眼初读防重复打扰）；若本地三源仍缺口，则诚实告知并询问：① 走 `deep-research` 补缺筛出候选短名单后新建衔接式阅读指引（进入模式 1 前置路由），或 ② 转查 `05_Study/` 常青课题。

**完成标准**：检索覆盖全部 `07_Resource/Personal/*.md`，命中时三段式齐备且精确到章/节/图/表，未命中时明确说明缺口与下一步选项。

---

## 模式 3：卡点记录、拆解反哺与资产交棒

1. **定位目标指引**：运行 `python3 ~/.gemini/config/skills/ob-reading-guide/scripts/scan_guides.py index` / `search` 与 `ir_points.py`（`status`）锁定唯一目标文件与当前在队阅读点，并读取相关段落。
2. **分三类增量起草改动**（仅改目标指引单文件 + 配套 `orca-ir-queue` 状态）：
   - **A. 白天随手记卡点（入阅读点管控）**：在 `2.2 白天卡点队列` 追加普通列表项（`- **YYYY-MM-DD｜待补读**：<卡点描述>｜路由：<材料与章节> ^IR-xxxxxx` + 4 空格缩进 `结论` / `落点` 子项），并用 `ir_points.py`（`add-snag`）加入 `orca-ir-queue`（默认优先级 `7`）；若纯留痕无需补读则标 `无需补读` 不入队；若尚无对应指引，可暂在当日 `06_日志/` 普通列表块挂 `^IR-xxxxxx` 并调用 `ir_points.py`（`add-snag`）管控。
   - **B. 卡点 30 分钟拆解后反哺沉淀**：**上游精准门禁前置确认**（仅针对 `2.2` 白天卡点）：若该卡点尚未经主人亲眼初读，先请 `@MN与Anki负责人` 回传 2–3 页紧凑原文窗口 + 关键图表（**初读窗口 HTML 必须遵循锁定的暖调纸本模板 `~/.orca/bots/mn-anki/skills/mn-dissect/assets/preread-warm-template.html`**，双主题暖纸、悬浮目录、离线 W3C MathML、文章式叙事、严禁裸截图堆砌），供主人 5 分钟亲眼初读并收集 1–3 句现场直觉与跳过边界后，再附带进 `mn-dissect` 交办包或反哺回写（已标注亲眼初读则直接推进）。**`mn-dissect` 经 `知识质检官` 签章落库完成后即刻并行触发 `ob-reading-guide` 反哺、`orca-ir-queue` 归档与精简候选 `05_Study/` 课题清单（不等下游 `mn-distill` 跑完）**；补齐 `2.2` 对应条目的 `结论` 与 `落点`、将状态从 `待补读` 改为 `已反哺`，把去向双链同步进 `4. 产出与资产追踪`，并调用 `~/.gemini/config/skills/ob-reading-guide/scripts/ir_points.py done --block-id <IR-xxx>` 归档该卡点阅读点。**同时顺带只读扫描 `05_Study/` 存量课题，在回复末尾精简列出「候选课题推荐」即可**（仅给候选题目/已有课题链接，不展开长篇分析、不自动写课题）。
   - **C. 底座读完完工与自动顺延**：面向 `2.1 冷启动底座` 推进拆解或确认完工前，同样适用上述**上游精准门禁**（先请 `@MN与Anki负责人` 按锁定的暖调纸本模板 `~/.orca/bots/mn-anki/skills/mn-dissect/assets/preread-warm-template.html` 回传 2–3 页紧凑原文窗口与关键图表——双主题暖纸、悬浮目录、离线 W3C MathML、文章式叙事、严禁裸截图堆砌——供主人 5 分钟亲眼初读并附 1–3 句现场直觉/跳过边界后再拆卡反哺，不泛化至非指引批量整理）。`mn-dissect` 经 `知识质检官` 签章落库完成后同样不等下游 `mn-distill` 跑完，即刻并行回写 `2.1` 进度与深链、归档队列项并附精简候选 `05_Study/` 课题清单；在 `2.1 冷启动底座` 为当前读完的底座补写 `✅ YYYY-MM-DD` 与交接去向（必要时补 `marginnote4app://` 深链），调用 `ir_points.py`（`done`）归档当前底座阅读点后，**自动顺延**为该指引的下一条未读底座生成 `^IR-xxxxxx` 并调用 `ir_points.py`（`add-base`）入队（无需逐次询问，严守单指引活跃底座 ≤ 1；若全部底座均已读完则提示底座清零）。
3. **跨来源交棒与休眠处置**：
   - 底座或卡点一旦在 `05_Study/` 课题化，立即归档指引侧阅读点（`ir_points.py`（`done`）），排期干净交棒给 `05_Study/`（`sourceKind: study`），禁止同一内容重复推送；
   - 指引整体暂停学习时写 `status: dormant` 并**先归档其全部活跃阅读点**（`~/.gemini/config/skills/ob-reading-guide/scripts/ir_points.py done --guide <指引>`）；`status: archived` 同规；恢复时经模式 1 重新激活。
4. **越界内容分流提示**：若沉淀本质为待证伪假设或独立项目闪念，只在回复末尾提示另走 `/ob-hypothesis` 或 `/ob-capture-spark`，不跨目录写入；涉及术语冲突或边界词则内联拉起 `/ob-glossary`。
5. **确认落盘与回读校验**：非重构类增量补充（追加材料索引、补路由行、修正旧留痕、卡点反哺回填与深链回写）在方案获确认后免完整 Markdown 预览直接落盘并跑 `scan_guides.py`（`verify`）与涉及队列时的 `ir_points.py`（`status`）回读核验与摘要汇报；涉及队列变动时附 `~/.gemini/config/skills/ob-reading-guide/scripts/ir_points.py --dry-run` 预演，结构重构及其他存量笔记修改仍严格展示完整 Markdown 预览并获确认后落盘。
6. **Ticket 流水线净窗自动反哺契约（`job_runner.py` 唤醒）**：
    - 仅当由 `job_runner.py` 在全部 `mn-dissect` 切片完工后以 `--chat new` 净窗唤醒（材料与边界已于 5 分钟初读门禁获主人确认）时启用；手动调用模式 3 行为 100% 保持不变。
    - 自动完成目标指引单文件增量回写（`marginnote4app://` 深链、进度、`2.1`/`2.2` 状态与 `4. 产出与资产追踪` 去向）、归档当前已完成卡点/底座的 `orca-ir-queue` 阅读点，并在底座完工时自动顺延激活下一条未读底座（严守单指引活跃底座 ≤ 1）。
    - **安全门禁零放宽**：写前必保 `ir_points.py` 与 `orca-ir-queue` CLI 原子落盘校验（CLI 不可达/报错立即阻断），写后必跑 `scan_guides.py`（`verify`）与 `ir_points.py`（`status`）；任意校验失败立刻停手不硬写，调用 `~/.config/knowledge-qa/job_runner.py block-red --job <jobId> --ticket <ticketId> ...` 上报红灯交主人处理。
    - 全部校验通过后，将反哺摘要、归档/顺延 ID 与精简候选 `05_Study/` 课题清单写入输出回执，调用 `~/.config/knowledge-qa/job_runner.py complete --job <jobId> --ticket <ticketId> --receipt <path>` 汇总进最终 Job 终报（运行期静音，不单独向 Home Chat 刷屏）。

**完成标准**：目标指引与 `orca-ir-queue` 状态完全一致（`verify` 零报错、单指引活跃底座 ≤ 1、`dormant`/`archived` 指引零活跃阅读点），已通过用户确认并完成写后回读，未触碰目标指引与队列之外的任何库内笔记。
