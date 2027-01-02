---
name: ob-topic-output
description: 将已连接的 MarginNote 知识综合为常青形态的 Obsidian 课题文件（双层 API 标题、自然论证散文、脚注溯源与行内密集双链），并维护成熟度演进与重构式增量更新。
disable-model-invocation: true
argument-hint: "要输出、建雏形或增量更新的课题、项目或领域目标"
---

# Obsidian 常青课题输出

> **自动流水线路由**：`driverMode: l0_drive` 的自动净窗请优先读取本目录 [`pipeline-sop.md`](./pipeline-sop.md) 与 `~/.config/knowledge-qa/qa-contract-compact.md`；仅人工交互或结构拆分重构时通读本完整 `SKILL.md`。

把 MarginNote 知识树中的已连接命题综合为**单文件常青课题**（`05_Study/S{YY}Q{n}_{xxx}.md`）：以概念与主张为核心持续演化、可追溯、可跨课题节级复用，服务于长期理解、领域与项目。

## 常青课题规范（单一事实源）

0. **拉式建档门槛（先问为什么进 OB）**：
   - 仅当满足以下三条件之一时，才在 `05_Study/` 新建或实质扩写课题：(a) 被活跃 `04_Project/`、`03_Area/` 或 `08_假设/` 明确倒逼；(b) MarginNote 中已汇聚 **≥2 个不同来源**（跨书、跨论文或书+实践）可形成跨命题综合或冲突；(c) 高频核心基础概念确需作为行内双链枢纽建立 `雏形` 占位卡。
   - 单书单章的纯定义或分类知识默认留在 MN 与 Anki（P2 静默储备），不急于转写为 OB 课题。即使因活跃项目倒逼而拆入单本教材/单篇综述的多节内容，正文也须显式落到**服务该项目的决策接口或约束边界**，避免按原论文目录逐节平铺转译。
1. **命名与 Frontmatter**：
   - 文件名固定采用 `S{YY}Q{n}_{xxx}.md`（按创建日期季度取 `05_Study/` 同前缀最大序号 `+1`），不因标题打磨改文件名。
   - Frontmatter 包含：`tags`（沿用现有 `Area/*`、`Project/*` 词表；**`tags` 是常青笔记归属领域与项目的唯一方式**；仅本周主动推进、配合活跃项目或准备进入 `ob-theme-review` 晋级的课题保留 `doing`，总量建议 ≤5–7 篇，`雏形` 默认不挂 `doing`）、`aliases`、`mn_roots`（可选 YAML 列表，存放绑定的 MarginNote 顶层根或子分支节点 UUID，供增量巡检脚本做一级硬绑定，不在正文显式暴露；机制/概念型课题建议绑定 1–3 个核心根，超过 5 个时提议拆分为框架总览 + 独立机制课题）、`mn_ignored`（可选 UUID 列表，记录经确认有意不入稿的 MN 卡片，避免永久报新卡）、`mn_cited_digest`（可选 12 位指纹，由增量巡检脚本生成并写回，用于捕捉已引卡原地修订与已引卡间新增关系，不存任何 MN 正文）、`mn_ack_edges`（可选，显式确认已处理的已引卡间冲突边 ID）、`split_waiver`（可选，高内聚闭环框架经主人豁免后免打扰，兼容单行 `"原因 (h2=5, chars=6483, 2026-12-27)"` 或 YAML 映射 `{reason, h2, chars, date}`；仅在 `h2_core < base_h2 + 2` 且 `body_chars < int(base_chars * 1.3)` 期间豁免，任一越界即自动重新唤醒）、`状态`（`雏形` | `生长中` | `常青`）、`创建`、`更新`（每次实质写入刷新为当日 `YYYY-MM-DD`；不使用 `结束时间`）。
   - `publish` 与队列分级门槛：严格保留已有笔记中的 `publish` 字段不动；新建 `05_Study/` 常青课题（含 `生长中` 与 `雏形`）**默认设为公开（`publish: true`）**，仅当涉及内部项目敏感细节或用户明确要求私有草稿时设为不公开（方案确认时顺带说明）；`雏形` 占位卡仍默认不主动加入 `orca-ir-queue` 渐进调度队列。
2. **双层 API 标题**：
   - **H1 与 `aliases`**：核心术语型课题用简洁概念名（如 `# 过拟合`），论断/问题型课题用完整主张句或精准问题句；`aliases` 覆盖概念名、中英文常用名与核心句柄，供全库补全与同步脚本匹配。
   - **H2 主张句 API**：正文小节不加「一、二、三」编号，每个 H2 写成可独立成立的**完整陈述句/主张句**（证据未决时用精准问题句；**每条严格控制在 ≤28 字**，限定细节与参数下沉到正文首句），使其他笔记能直接通过 `[[S编号#主张句]]` 做节级引用且降低后续改名断链摩擦。**严禁为凑字数生造双字缩略词（如“时本”“选套”“双变量”）或晦涩新闻体**；若一条 H2 装不下两个限定并列，应拆分为两个 H2 或把限定细节下沉首句。写完后做「3 秒可引用自检」：在项目方案或日志中是否愿意直接用 `[[S编号#H2]]` 引用该句撑腰或提醒？
3. **自然论证散文与严谨脚注**：
   - `# H1` 之后**直接进入第一个 `## H2` 主张句**（不放 `> **MarginNote 入口**` 引文块，也不写报告式“范围说明”或教科书引言）；MarginNote 顶层根 UUID 统一写在 frontmatter 的 `mn_roots` 字段。
   - 每个 H2 下以写给自己的视角，用 1–3 段自然紧凑的散文展开机制、反例、边界与实践含义（将综合判断与“所以什么”融入行文，不套用 `**综合判断**` / `**所以什么**` 模板标签）。每篇 `生长中` 课题须至少包含 1 处显式的**跨命题综合判断、反例提醒或工程适用边界**，避免通篇只有 `原文直接支持` 的客观转译腔。
   - **句法节奏与扫读结构**：普通散文单句宜控 30–55 字，避免单句超 120 字；含数学建模或密集符号的段落按**「一句直觉（≤35 字）→ 独立公式块/短要点 → 一句工程含义」**三拍展开，不把大段变量定义与约束揉进同一长句；多模型选型、分类边界或路由对比宜配简洁 Markdown 对照表提升扫读效率。**正文嵌套列表缩进硬红线（L0 自动门禁）**：正文 2/3 级嵌套列表必须使用 **4 空格或 1 Tab**，严禁 2/3 空格 CommonMark 最小缩进（YAML frontmatter `aliases`/`tags` 保持 2 空格）；`ob_study_lint.py` 与 `ob_topic_apply.py` 对违规嵌套列表行自动硬阻断。
   - 正文散文中不嵌入行内 `marginnote4app://` 链接；每个主要判断的依据类别（`原文直接支持` / `跨命题综合` / `未验证推论`）、具体书名页码与 MN 单卡链接，统一用文末 Markdown 脚注（`[^n]`）溯源；不单设重复的单卡来源清单。**脚注按论证点聚合**：同一段落中来自同书/同论文相邻页的多张原子卡，合并写入同一条脚注（如 `[^1]: ... [卡A](...)、[卡B](...)`），避免逐分句堆砌注标（单篇脚注密度宜控在 ≤10 条/千字，不牺牲溯源完整性）。
   - **脚注页码写作与核正三条硬约束（对齐 `ob_topic_precheck.py` / `qa_preflight.py` L0 交叉校验）**：
     1. **严禁越界与臆造区间（`CITATION_PAGE_OUT_OF_RANGE`）**：脚注页码与页码区间必须严格落在所引 MN 卡片于 `~/.gemini/config/skills/ob-topic-output/scripts/mn_live_query.py --json-out` 证据包中实际记录的 `sourceAnchor.page` 集合内；多卡混引只写实有页码（如两卡均为 `page=9` 只写 `p.9`，离散页列为 `p.60、p.62`），严禁臆造跨页区间（如误写 `p.8-9`）或照抄上游文字摘要里的源摘录跨页范围。
     2. **核正后 PDF 物理页优先、双页分写（`CITATION_DUAL_PAGE_CONFLATION_WARN`）**：当上游 MN 核正给出新的 PDF 物理页与原书印刷页时，脚注主页码**必须先改为核正后的 PDF 页码**（如 `PDF p.14`），再于括号内注明原书印刷页与 MN 跨页合并/历史原生锚点（如 `PDF p.14（原书印刷第 7 页，MN 跨页合并父摘录起始锚点记为 p.13）`）；严禁将旧起始锚点与新印刷页混写等同（如误写 `p.13（原书印刷第 7 页...）`）。
     3. **无页码锚点禁静默推定 + 受控核正依据（`CITATION_UNANCHORED_PAGE_INFERRED`）**：对缺失 `sourceAnchor.page`（`None` / `0`）的卡片，严禁仅凭父摘录静默推定具体单页页码（如无依据直写 `p.197`）；仅在回核原书物理页确认后才可补录，且**必须在脚注括号内显式注明受控核正依据**（如 `经父摘录核正`、`实查原书`、`跨页合并`、`MN 历史卡原生元数据`、`父摘录未标页`），未查证前不填具体单页（疑点记入 `## 开放问题` 的 `[MN待办]`）。
   - **聚合脚注克制连标**：同一连续论证段内引用同一聚合脚注时，仅在段尾或关键分句末标 1–2 次，避免逐句连标。
   - 文末保留无编号 `## 开放问题` 作为常驻拉式研究钩子（非待办清单），每条显式归入三类之一：`材料缺口`（待回 MN 阅读与 `mn-distill`）、`待证假设`（待经 `ob-hypothesis` 实践证伪）、`[MN待办]`（因本 skill 不改写 MN，登记待交由 `mn-zettelkasten`/`mn-audit` 修补的知识树结构债或需核对 PDF 原页的疑点）；不将已有开放问题回抄到 `ob-capture-spark`。
4. **严格纯知识网双链与 `雏形` 占位卡**：
   - **纯 `05_Study/` 双链边界**：常青笔记正文**只允许双链其他 `05_Study/` 常青笔记**（以 `[[S编号|语境名]]` 或 `[[S编号#H2主张|语境名]]` 织入正文句子并写清论证依赖、对比、支持或冲突理由；强双向呼应或冲突时，建议同步给旧课题补回链）。**禁止**在 `05_Study/` 内部直接双链 `04_Project/`、`03_Area/`、`08_假设/` 或 `06_日志/`（项目与领域归属统一通过 frontmatter `tags` 表达；项目/假设/日志可单向指向 `05_Study/`）。
   - **论证织入与 `#H2` 优先**：正文双链必须作为主谓论证成分自然织入句子，**禁止**以 `（见 [[Sxx|...]]）`、`（对应 [[Sxx|...]]）` 等括号补丁附在句末，泛泛背景提及不建链以减少图谱噪声；引用另一课题的具体机制、边界或公式结论时，优先使用 `[[S编号#H2主张|语境名]]`（仅指代整篇概念域时用文件级链）。增量更新高入度节点时，顺手检视反向链接并将高频下游演进收拢为路由段落，防止形成“只进不出”的流量黑洞。
   - 遇到正文频繁依赖、但尚未在 OB 建档的高频核心相邻概念，保持 `S{YY}Q{n}_{xxx}` 命名纪律，不写裸 `[[概念名]]` 悬空链；改为提议创建 `状态: 雏形` 的 `S` 编号占位卡（含 frontmatter、`aliases`、可选 `mn_roots`、H1 与一句话界定）承接行内双链，经用户确认后一并创建。其余低频或远期概念保留纯文字，记入 `## 开放问题`。
5. **成熟度晋级门槛**：
   - `雏形`：占位与反链汇聚阶段，暂无基于证据展开的 H2 主张。
   - `生长中`：至少包含一条基于 MN 证据展开的 H2 主张论证，仍存在关键理解缺口或尚未检验。
   - `常青`：核心主张稳定、边界清晰，且**须由用户拍板**，原则上经 `ob-theme-review` 边界压力测试/跨语境迁移检验或项目/假设验证；不因初稿流畅直接标为 `常青`。
6. **图片嵌入与溯源**：
   - 经用户评审获批的 MN 图片统一落盘至 `01_附件/image/`，命名固定为 `mn_<noteId前8位小写>_<contentId或序号>.<ext>`；跨课题引用同一张图时直接复用已有文件，不重复保存。
   - 来自 5 分钟初读包的自绘示意图（`preread-contract.json` 中 `kind: "preread_svg"` 且 `status != "drop"`）经 `~/.gemini/config/skills/ob-topic-output/scripts/ob_topic_apply.py --preread-contract` 受控原子复制至 `01_附件/image/preread_<slug>_<vid>.svg`（严禁直接引用 `~/.local/state/knowledge-qa/prereads/` 或 `knowledge-jobs/` 临时/外部路径），并纳入 `ob_study_lint.py` 缺图/孤儿图校验。
   - 正文中独立成段使用原生双行写法：`![[mn_xxx.png]]` 或 `![[preread_<slug>_<vid>.svg]]` 紧跟 `*图：简短语义图注*[^n]`（挂接文末 `[^n]` 脚注溯源；不使用依赖插件的 `![[xxx.png|图注]]`）。
7. **初读契约消费与免检边界（`preread-contract.json`）**：
   - 仅当当前工单经 5 分钟初读门禁且存在 `ownerConfirmed: true` 的 `preread-contract.json` 时启用；未走初读包的纯 MN 增量 Delta Sync、`mn-audit`、雏形卡、`ob-topic-split` 全部免检。
   - 消费要点与视觉清单时，随提审包产出**独立** `preread-coverage.json`（`schemaVersion: 1`，含 `prereadContractSha256`、`points` 映射 `covered|deferred_open_q|anki_only|gap` 及 `visuals` 映射 `vaultImageName`），**严禁将 `prereadCoverage:` 写入 `05_Study/` 正文或 frontmatter**。

---

## 1. 确定用途与库内锚点

先定位当前 Obsidian vault；当前目录不是 vault 且环境中有多个 vault 时，先请用户选择，不跨库猜测。明确本次任务类型（新建课题 / 创建 `雏形` 卡 / 增量更新）与服务对象（`05_Study` 课题、`04_Project` 项目或 `03_Area` 领域问题）。

只读采集库内上下文（**单命令紧凑采集，避免多轮扫文件**）：
- 先运行 `python3 ~/.gemini/config/skills/ob-topic-output/scripts/ob_study_lint.py --only index` 一次获取全库 `05_Study/` 标题/状态/标签/H2 索引、下一可用季度编号（`next_study_id`）及激活术语库（`07_Resource/术语/**/GLOSSARY.md`）的 `_Avoid_` 禁用词速查；
- 若为增量更新，仅再 `read_file` 目标已有课题全文（以及需补回链的旧课题）；已有课题缺少领域或项目标签时保留现状并指出缺口，经用户确认才补标签；本 skill 不直接写 `07_Resource/术语/`，遇术语冲突、`_Avoid_` 词或新边界词时内联拉起 `/ob-glossary` 落盘后再继续成稿。

**完成条件**：目标课题路径、用途范围、规范术语表、以及可织入的库内关联笔记/假设卡清单均已明确。

## 2. 选择知识依据

从 MarginNote 知识库实时读取与课题直接相关的 topic、概念、命题簇和语义关系（严格以 MN 实时数据为准，不读取离线快照）。优先使用**紧凑单命令**直连 `mn-bridge` 一次拉取完整证据包（避免多轮探查与重复打印）：

```sh
# 批量新建（一次拉取多个根并紧凑输出 + 暂存候选图）
python3 ~/.gemini/config/skills/ob-topic-output/scripts/mn_live_query.py --roots <UUID或标题...> --compact --stage-images-dir <artifact dir>/scratch/mn_images

# 增量更新（自动读取已有课题的 mn_roots/已引卡/mn_ignored，仅返回未入稿新卡、相关边与新卡图片）
python3 ~/.gemini/config/skills/ob-topic-output/scripts/mn_live_query.py --delta-for <S编号或路径> --compact --stage-images-dir <artifact dir>/scratch/mn_images
```

也可按 `--list-roots`、`--suggest-new`（过滤已绑根并按实时连通度排序）、`--root <单根>`、`--note <UUID或8位前缀>`、`--search <关键词>` 或 `--quiet --json-out <bundle.json>`（写 JSON 时不刷屏）查询；若需单独扫描图片，使用 `python3 ~/.gemini/config/skills/ob-topic-output/scripts/mn_card_images.py scan`。默认识别原子卡自身及引用卡穿透源卡（`sourceNoteId`）的全部视觉项（`excerpt_image`、`image`、`blank_image`、`ink`）：带遮挡图默认拉取无遮挡底图（`layers=base`），同索引已有 `blank_image` 合成图时自动去重对应的 `ink`，并下载至临时评审目录（不直接写入 Obsidian）。需要复核原文或 PDF 原页时经 `mn-bridge` 回源页查证；发现的知识树结构债统一记入课题 `## 开放问题` 并标 `[MN待办]`，不在本 skill 改写 MarginNote。

按四类分开归整证据：原文直接支持的命题、跨命题形成的综合判断、尚未验证的推论、已明确的理解缺口。每条推论严格限定在材料支持的边界内。

**完成条件**：全部核心判断均已归类并绑定来源或已连接知识，综合判断与原文事实边界清晰。

## 3. 暂存起草、QA 隔离盲审与签章放行（去常规人工评审）

- **写前防膨胀门禁**（增量更新 `生长中`/`常青` 课题前必查，统计口径同 `~/.gemini/config/skills/ob-topic-output/scripts/ob_study_lint.py --only bloat`，排除 `雏形`、代码块/数学块及 `开放问题|参考资料|相关笔记|延伸阅读|变更记录|版本记录`）：
    - 拟写入后跨入**黄灯**（核心 H2 ≥ 5、正文 ≥ 7,000 字或 `mn_roots > 5`）且新证据属于同一核心机制：允许继续暂存起草并附一句软提醒（若已确认属高内聚闭环框架，可提议记入 `split_waiver`）；
    - 拟写入后跨入**红灯**（核心 H2 ≥ 7 或正文 ≥ 10,000 字），**或**新证据属于独立于现有主张的异质机制簇：**写前截停分流**，不硬塞进原篇——改为提议另建独立 `S` 编号课题，或按 [`references/split-sop.md`](references/split-sop.md) 产出拆分蓝图经主人拍板后执行受控拆分。
- **单步暂存起草**：将拟新建或重构的完整草稿**只写 1 次**到 `<artifact dir>/scratch/staged/<S编号>.md`（不把全文粘贴回聊天窗口），并准备好本次用到的四类 MN 证据包、关联 `05_Study/` 索引与候选图片 `manifest.json`；送审前逐条核对文末脚注页码满足 §3 三条硬约束（实有页码不越界/不臆造区间、核正后 PDF 物理页优先且不混写旧锚点与新印刷页、无页码锚点卡片不静默推定且补录必附受控核正依据）。
- **交 `知识质检官` 隔离盲审与 Ed25519 签章**：不再等待常规人工全文审阅，改为将暂存稿（含 `artifactSha256`）与证据包移交独立只读 Bot **`知识质检官`**（**一律使用 `--chat new` 净窗发送**，含 `round: 1` 初审与 `round: 2` 二审；常规 Neon Medium；高危动作、黄灯二审或 `publish: true` 公网脱敏专检自动升 **Neon High**）：
  - **绿灯（`PASS`）**：签发绑定 `artifactSha256` 的 `qa-verdict.json` + `.sig`（公开稿须 `publicRedactionChecked: true`），直接进入第 4 步受控落盘与发布；
  - **黄灯（`REWORK`）**：质检官给出逐条证据级 `blockingIssues[]` → **生产方返工同样强制开 `--chat new` 净窗**（Ticket 流水线下调用 `~/.config/knowledge-qa/job_runner.py rework --job <jobId> --ticket <ticketId> ...`，仅喂「一手原始证据 + 第 1 轮草稿 + `blockingIssues[]`」，严禁带入 R1 起草推理）→ 修订重跑 L0 后再以 `--chat new` 送二审（**最多自动返工 2 轮**，超限自动转红灯）；
  - **红灯（`RED_ESCALATE`）**：命中以下任一触发器时**严禁落库或发布**，打包待审材料 + 质检官意见统一在 `知识质检官` Home Chat 弹 Orca `Needs you` 卡片交主人拍板（Ticket 流水线下调用 `job_runner.py`（`block-red`）局部挂起）：
    - 黄灯自动返工满 2 轮仍不通过、或质检流程异常/超时；
    - 需要启用任何逃生开关（`allow_major_refactor` / `allow_evergreen` / `allow_duplicate_topic` / `allow_offline` / `no_digest`）；
    - 拟公开（`publish: true`）稿件命中私有脱敏词表或被公网脱敏专检拦截；
    - 覆写已有课题触发大面积删段（正文非空行删减 ≥30%）或删除既有脚注编号；
    - 新建课题命中疑似重复建文（H1 / `aliases` / `mn_roots` 重合度 ≥50%）；
    - 试图无授权直接写入 `状态: 常青`。

**完成条件**：已取得对应暂存稿字节哈希的 `知识质检官` Ed25519 `PASS` 签章回执（若触发红灯，已取得主人批准的 `owner-override-receipt.json`）。

### Ticket 流水线净窗入口与三档自动分流

当本 Job 关联的所有 `mn-zettelkasten` 批次完工后，由 `job_runner.py` 在 `--chat new` 净窗唤醒执行 `~/.gemini/config/skills/ob-topic-output/scripts/ob_mn_sync_check.py --roots <本次变动根UUID...>` 并按三档自动分流（手调入口 100% 保持兼容）：

1. **已有绑定课题增量更新（自动）**：命中 `05_Study/` 已有硬绑定课题的新卡/新边，按**一课题一 `topic_output` Ticket（一课题一净窗）**自动完成 Delta Sync 起草 → `--chat new` 质检盲审（Neon High 脱敏+语义）→ `~/.gemini/config/skills/ob-topic-output/scripts/ob_topic_apply.py --job-id <jobId>` 验签落盘 → `~/.gemini/config/skills/ob-topic-output/scripts/publish_garden.py --job-id <jobId>` 自动发布。
2. **满足拉式门槛的新建课题（自动起草 + 红灯兜底）**：未绑定簇满足拉式门槛（被当前 Job 关联的活跃项目/阅读指引/Area/假设倒逼，或已汇聚 `≥2` 个不同来源）时，自动派生新建课题 Ticket 走净窗起草与盲审（疑似重复建文、脱敏命中、直写 `常青` 仍由质检官硬拦截转红灯）。
3. **纯单书 P2 储备（静默止步）**：不满足拉式门槛的单书纯定义/分类知识标记为 `skipped_p2`，静默留在 MarginNote 与 Anki，不注水个人知识库（在最终 Job 终报中一行交代）。

每张 Ticket 落盘/发布完成后调用 `~/.config/knowledge-qa/job_runner.py complete --job <jobId> --ticket <ticketId> --receipt <path>` 推进状态机（`--job-id` 已透传写入 `write-events.jsonl`）。

### 算力分流

新建 `雏形` 卡或轻量修订由主对话直接执行；若主对话运行在轻量/中档模型且需新写或重构综合论证，可委派高推理档只读子代理起草方案与散文（脚本与确定性校验工具的编写维护属于 L2 开发任务，默认委派 **Codex `deepseek-flash`**：`--agent codex --model deepseek-flash --effort high`，严禁 `deepseek-v4-pro` 与 `xhigh`；同一知识 Ticket 的 R1 若被判黄灯，R2 修复自动回退 **`Gemini Helium (Medium)`** 一次修过；**单个 subagent 不得超过 30 步**，大批量课题拆分或批量整理须按章节或每 10–15 条拆分为独立短批次并精简输入上下文；详见 `~/.gemini/config/skills/ob-topic-output/references/delegation.md`）。

## 4. 一步验签落盘、机械回读验收与自动发布

取得放行签章后，**严禁将 staged 全文重新生成到 `write_file`**；若仅有少量旧课题局部回链尚未进 staged，先用 `edit_file` 完成该局部微调，再执行单命令验签落盘与机械回读验收：

```sh
python3 ~/.gemini/config/skills/ob-topic-output/scripts/ob_topic_apply.py \
  --staged-dir <artifact dir>/scratch/staged \
  --qa-verdict <qa-verdict.json 或目录> \
  [--qa-sig <qa-verdict.json.sig>] \
  [--owner-override-receipt <owner-override-receipt.json>] \
  [--backup-dir <自定义备份目录>] \
  [--source-skill <如 mn-card-diagnose>] \
  [--owner-approval-ref <主人确认引用>] \
  [--job-id <Ticket 流水线 jobId>] \
  [--preread-contract <preread-contract.json>] \
  [--preread-coverage <preread-coverage.json>] \
  [--verify-only <原地微调的 05_Study 文件...>] \
  [--image-approve <manifest.json>:IMG-01,IMG-02]
```

**承接 `mn-card-diagnose` 失效脚注修补入口**：当 `MN与Anki负责人` 删卡/合并并跨 Bot 交办核查 `05_Study/` 失效 `marginnote4app://` 脚注时，修补草稿经主人确认与 `知识质检官` `stage: topic_output` 轻量终审签章（`PASS`，`overrideUsed: false`）后，调用上述命令并附 `--source-skill mn-card-diagnose --owner-approval-ref <主人确认引用>`，脚本会将 `sourceSkill` 与 `ownerApprovalRef` 透传写入 `write-events.jsonl` 的 `meta` 字段（防每日对账误报、供周报单独统计）。

**受控课题拆分入口（`--split-manifest`）**：执行经主人拍板的拆分蓝图时，额外传入 `--split-manifest <split-manifest.json>`（默认将 `--source-skill` 设为 `ob-topic-split`，`--owner-approval-ref` 可取 manifest 内 `ownerApprovalRef`），启用零丢卡硬门禁、全库活目录 `#H2` 反链自动重写与备份、写后 `broken_h2_links == 0` 校验及失败自动回滚；完整两步流程与 `socratic_ir.py`（`migrate-split`）下游迁徙见 [`references/split-sop.md`](references/split-sop.md)。

该脚本一步确定性完成全部硬门禁、落盘、备份与审计落账，仅输出紧凑报告（不再对每篇笔记重复 `read_file` 把全文吞回上下文）：
- **写前硬门禁（任一失败直接 `exit 2`，不碰 Vault）**：
  - 调用 `~/.config/knowledge-qa/qa_verify.py` 校验 `qa-verdict.json` 的 Ed25519 签名、`stage == "topic_output"`、staged 原始字节 `artifactSha256` 精确匹配及公开稿 `publicRedactionChecked == true`；
  - 有效 `publish: true` 时强制校验 `~/.config/knowledge-qa/public-redact-terms.json` 零命中（词表缺失/损坏 fail-closed）；
  - 拦截无授权直接写 `状态: 常青`（需 `allow_evergreen` 回执）、大面积删段/删脚注（需 `allow_major_refactor` 回执）、新建疑似重复课题（需 `allow_duplicate_topic` 回执）、未在正文 `![[...]]` 实际引用的 `--image-approve` 图片（`UNREFERENCED_APPROVED_IMAGE`）以及无授权 `--no-digest` / `mn_cited_digest` 断线（需 `no_digest` / `allow_offline` 回执）；
- **写前自动备份与落盘**：覆写已有 `05_Study/*.md` 前自动备份至 `<vault>/.obsidian/backups/ob-topic-output/<stem>-<timestamp>.md`（或 `--backup-dir`），记录 `backupPath`；随后提交获批图片至 `01_附件/image/`（`mn_<8位>_<contentId>.<ext>`，已有同名自动复用），写入暂存稿并继承已有笔记未显式改动的 `publish` 字段；
- **写后回读与 Lint 硬阻断**：单次连 `mn-bridge` 计算并自动回写每篇最新 `mn_cited_digest`（失败无逃生回执直接 `exit 2`）；从磁盘回读核验 SHA-256 一致、严格 `状态 ∈ {雏形, 生长中, 常青}`、`H2 ≤28 字`、`生长中`/`常青` 必含有效 `marginnote4app://` 溯源与 `## 开放问题`、`07_Resource/术语/**/GLOSSARY.md` 中 `_Avoid_` 禁用词零命中、正文嵌套列表 4 空格/1 Tab 合规、纯 `05_Study/` 双链边界、脚注配对、图片附件存在、无顶部 `MarginNote 入口` 块、无正文行内 `marginnote4app://` 链接及 MN 失效引用；
- **写后审计落账**：验收 `PASS` 后自动调用 `qa_verify.record_write_event(stage="topic_output", ...)` 追加写入统一台账 `write-events.jsonl`。

若报告含阻塞项（退出码非 0），立即定点修复并重跑（含重新申请签章，若产物字节变化）直至 `PASS`。

落盘回读 `PASS` 后不调用逐 H2 补考同步。已毕业常青课题的新增或改写默认保持 `状态: 常青`、毕业队列项与 `savedState`，不自动踢回每日队列或重置 `startedAt`；若主人之后明确要求重新开练，另行处理既有 S4 状态与队列，本流程不隐式重开。

### 写后自动发布（Digital Garden）

若 `ob_topic_apply.py` 验收 `PASS` 且返回的「待自动发布」列表非空（至少有一篇涉及 `publish: true`，含新增/更新/取消发布），在取得对应磁盘字节哈希的 `知识质检官` 放行回执（`stage` 为 `garden_publish` 或 `topic_output` 且 `publicRedactionChecked: true`）后自动执行发布与线上部署确认：

```sh
python3 ~/.gemini/config/skills/ob-topic-output/scripts/publish_garden.py \
  --notes <本次写入的05_Study文件路径...> \
  --qa-verdict <qa-verdict.json 或目录> \
  [--qa-sig <qa-verdict.json.sig>] \
  [--job-id <Ticket 流水线 jobId>]
```

- **发布前双重保险**：对每篇 `publish: true` 笔记执行私有脱敏词表零命中校验 + Ed25519 签章与当前磁盘字节 `artifactSha256` 匹配校验，任一失败直接 `exit 2` 绝不执行 `npm run publish`；发布成功后自动追加 `record_write_event(stage="garden_publish", ...)`。
- **成功 / 无变更**：向用户汇报发布状态、GitHub Actions 运行链接与线上网站链接（`https://tangwells.github.io/wells-digital-garden/`）；每完成 1–2 批密集写入后，可提醒用户用 `/compact` 或新开会话避免上下文缓存膨胀。
- **失败 / 超时**：无论本地构建、`git push` 还是 GitHub Actions 轮询失败或超时，均**保留 Obsidian 已写入内容不回滚**，如实汇报失败阶段、错误摘要、Actions 链接以及手动重试命令（`cd ~/Developer/wells-digital-garden && npm run publish`）。

**完成条件**：主课题（及获批雏形卡/回链）已通过 `ob_topic_apply.py` 验签落盘回读与落账校验；若涉及已发布笔记，已完成双重校验自动发布并向用户汇报线上状态。

## 增量更新与受控重构（Delta Sync）

当目标课题已存在（含硬绑定课题、假设卡结案回流、或先在 OB 建好的未绑定/`雏形` 课题），或巡检发现知识树新增生长时，走增量重构而非整篇重写：

1. **紧凑巡检与差集拉取**：
   - 全库/定向巡检优先使用紧凑模式定位含新卡、冲突或断链的课题（多个兄弟课题共享同一 `mn_roots` UUID 时，脚本自动做 `group_covered = union(cited_uuids | ignored_uuids)` 联合已引卡去重并在紧凑输出中按 `同根共享课题组` 聚合未引新卡，同时保持 `broken_links`/`mn_cited_digest`/`cited_conflicts` 单篇独立；`mn_roots` 亦支持直接绑定 MN 子分支节点 UUID，MN 侧零自动改写）：
     ```sh
     python3 ~/.gemini/config/skills/ob-topic-output/scripts/ob_mn_sync_check.py --study-set 知识树 --compact --only-new-cards [--roots <UUID...>] [--tag doing]
     ```
   - 锁定目标课题后，用 `python3 ~/.gemini/config/skills/ob-topic-output/scripts/mn_live_query.py --delta-for <S编号> --compact --stage-images-dir <临时评审目录>` 一步拉取**仅未入稿新卡正文、新增/冲突关系及新卡候选图**（自动跳过已引旧卡与 `mn_ignored`，默认不重复打扰旧图；仅用户明确要求「全量补图」时才改用 `--root` 全量扫图）。
2. **保护既有资产**：保留用户手写段落与已有脚注编号；若旧文件尚用 `开始时间`/`结束时间`，向用户提议一并迁移为 `状态`/`创建`/`更新`；每次实质更新刷新 `更新:` 日期，`ob_topic_apply.py` 会自动回写最新 `mn_cited_digest` 并保留 `publish`；经用户确认有意不入稿的新卡 UUID 可写入 `mn_ignored` 静默。
3. **六类增量与重构处置**（`pro` 子代理输入包附 `现有课题全文 + diff.json + 库内关联索引`）：
   - **强化现结论**：将新证据融入对应 H2 散文并递增脚注；
   - **新增维度**：增补新的主张句 H2；
   - **修正反驳**：依据冲突关系或已结案假设卡显式修订受影响的判断与边界；
   - **消解开放问题**：更新或移除已获回答的条目；同步清理/替换不再依赖的失效 MN 引用；
   - **提炼/修订 H2 主张句**：新证据改变主张边界时提议改写 H2；**改动任何既有 H2 前，先全库检索 `[[<S编号>#<旧H2>]]` 引用**，在预览中列出受影响文件并在用户确认后同步更新；
   - **拆分过宽课题**：单篇课题膨胀出彼此独立的机制群，或触发 `--only bloat` 亮灯且经 Neon 语义复核判定低内聚时，按 [`references/split-sop.md`](references/split-sop.md) 走两步治理（主人拍板拆分蓝图 → `知识质检官` 隔离盲审签章 → `~/.gemini/config/skills/ob-topic-output/scripts/ob_topic_apply.py --split-manifest` 拆写并全库重写 `#H2` 反链 → `socratic_ir.py`（`migrate-split`）继承父课题 `startedAt` 并保住 Anki 放行）。
4. **未绑定/`雏形` 课题转正**：首次合入尚缺 MN 绑定的课题时，于 frontmatter 补写 `mn_roots:` 列表（存放根 UUID），使其纳入精确 UUID 差集追踪（不写入正文顶部引文块）；`雏形` 课题首次合入 H2 论证后，将 `状态` 晋升为 `生长中`。
5. **增量更新联动**：v4 不保存或同步逐 H2 掌握度，也不因新增/改写 H2 自动重排已毕业课题；`生长中` 课题下次原版训练直接读取当前 Markdown H2 链，`常青` 课题默认保持 `常青` 与毕业状态。

## 全库只读体检与开放问题汇总

定期复盘（如每周配合 `ob-area-audit` 摘除超期 `doing`）或集中清理 `[MN待办]`、元数据/双链/脚注/孤儿图片健康度时，运行只读体检脚本（绝不改写 Vault）：

```sh
python3 ~/.gemini/config/skills/ob-topic-output/scripts/ob_study_lint.py [--only all|doing|mn-todos|open-questions|issues|quality|bloat|index] [--warn-h2 5] [--red-h2 7] [--warn-chars 7000] [--red-chars 10000] [--max-roots 5]
```

- `--only doing`：列出当前 `doing` 队列与超期未更新项（≥14 天），辅助复盘摘除 `doing`；
- `--only mn-todos`：聚合全库 `## 开放问题` 中的 `[MN待办]`，直接交由 `mn-zettelkasten` / `mn-audit` 清债；
- `--only quality`：查看全库图谱连通度（互链率、`#H2` 节级链占比、孤儿节点、单向黑洞枢纽）与文笔健康度（括号补丁链、超长单句、高密微粒脚注），并附带 `bloat` 膨胀摘要；
- `--only bloat`（亦并入 `--only all` 与 `--only quality`）：零 Token 扫描 `05_Study/` 中 `状态 ∈ {生长中, 常青}` 的课题（排除 `雏形`、围栏代码块/数学块及 `开放问题|参考资料|相关笔记|延伸阅读|变更记录|版本记录` 标题），JSON 输出 `bloat: {red, yellow, waived}`。黄灯：`h2_core ≥ 5` / `body_chars ≥ 7000` / `mn_roots > 5`；红灯：`h2_core ≥ 7` / `body_chars ≥ 10000`；带 `split_waiver` 的课题在 `h2_core < base_h2 + 2` 且 `body_chars < int(base_chars * 1.3)` 期间静音归入 `waived`，越界自动重新唤醒（`waiver_expired: true`）。亮灯后的语义复核、蓝图与受控拆分流程见 [`references/split-sop.md`](references/split-sop.md)。

## 5. 交接

- `## 开放问题` 默认静置，仅在被项目倒逼、新一轮阅读前、Delta Sync 消解或晋级 `常青` 检验时按三类拉式分流：`材料缺口` → MN 阅读 / `mn-distill`；`待证假设` → `ob-hypothesis`（关联 `课题: [[S编号]]`）；`[MN待办]` → `mn-zettelkasten` / `mn-audit`。
- 写作中额外涌现、不属于当前课题骨架的新闪念：交给 `ob-capture-spark`（可精确双链到 `[[S编号#H2主张]]`）；不回抄已写在 `## 开放问题` 中的条目。
- 课题处于 `生长中`、需做边界压力测试、跨课题/项目碰撞以激发涌现或决定是否晋级 `常青`：进入 `ob-theme-review`（阻塞核心 H2 主张成立的反例须先消解，外延拓展问题可留存；思辨产出的新开放问题、双向双链与 H2 边界修订回流本 skill 增量落盘）。
