---
name: mn-distill
description: 在 MarginNote 阅读与摘录中生成、评审并确认原子命题候选，再以统一格式写入并同步闪卡正面、交接复习。
disable-model-invocation: true
argument-hint: "要蒸馏的材料、摘录范围或学习目标"
---

# MarginNote 蒸馏

把一段有边界的阅读材料蒸馏为可判断、可追溯的原子命题候选。摘录在 MarginNote 中完成；本 skill 负责只读读取与来源预检、盘点必须覆盖的判断、执行认知制卡规范、评审确认候选、写入脑图原子卡（并按需同步复习卡正面），最后交接下一站。

## 开始前

日常读取、写入与写后微调优先直接运行内置脚本（`scripts/preflight-note.sh`、`scripts/fetch-pages.sh`、`scripts/apply-review-reply.py`、`scripts/write-atomic-cards.sh` 与 `scripts/patch-atomic-card.py`）连接本地 Bridge，**无需预先加载 `mn-bridge/SKILL.md` 或拉取 `GET /guide`、`GET /capabilities`**（避免灌入无关拆书/导出文档）。需检索原书页文本时直接运行 `bash ~/.gemini/config/skills/mn-distill/scripts/fetch-pages.sh --note <noteId> --before 1 --after 1`（不要猜测 `/search`）；仅当脚本报错、需要回退手工调 HTTP 接口，或需读取页面图片/额外树上下文时，再按 `mn-bridge` 读取所需运行时规程。完整读取本 skill 的
[references/cognitive-card-prompt.md](references/cognitive-card-prompt.md)，把它作为当前唯一认知制卡规范。该文件不可读时停止制卡，不凭记忆重写 prompt。

生成候选前读取
[references/candidate-coverage.md](references/candidate-coverage.md)，按其中的命题覆盖盘点和题型路由执行。覆盖盘点决定哪些判断值得独立检索；最终卡片数量是盘点和合并后的结果，不是预设目标。

## 1. 固定材料边界

确定一个材料范围：一章、一节、若干页、一个完整摘录分支或用户指定的一组节点。优先运行只读预检脚本收集材料正文、锚点、树上下文与元数据状态：

```sh
bash ~/.gemini/config/skills/mn-distill/scripts/preflight-note.sh --note <noteId> [--note <noteId2> ...] --out <work_dir>/preflight.json
# 若要直接收集某父节点下所有未蒸馏（浅黄色 colorIndex=0）子摘录卡：
bash ~/.gemini/config/skills/mn-distill/scripts/preflight-note.sh --parent <parentNoteId> --out <work_dir>/preflight.json
```

将预检结果保存为 `<work_dir>/preflight.json`（位于临时目录或会话目录，不落入知识库或技能目录），供第 3 步 HTML 评审视图直接合并原文摘录与 7 项预检状态。范围跨度过大时先拆成批次；**同章多卡批处理**：若同一学习集、同一章节或同一父分支下连续有多张未蒸馏（浅黄色 `colorIndex=0`）摘录卡需要蒸馏（`sameSectionBatchable: true`），优先合并传入 `preflight-note.sh --note <id1> --note <id2> ...` 统一收集上下文，并在后续按来源卡分组评审，通过后再按各卡 `sourceNoteId` 逐组写入，均摊规范读取、渲染与评审开销，避免逐卡重复派发子代理。单卡预检若在 `treeContext.siblings` 中发现相邻未蒸馏浅黄兄弟卡（`colorIndex == 0`），暂不打断当前评审摘要，记入上下文并在第 5 步交接的「下一步可选」中作为继续蒸馏选项提示。

读取上下文时，若当前摘录来自扫描件且文字层可靠性存疑，或 `suspiciousChars` 检出疑似 PDF 编码/OCR 误识字符（如 `昀`、替换符或私用区字符），或 `formulaWarnings` 检出疑似 PDF 公式提取乱序（如 `∑∈=`、`) S (`），或用户说明同一父节点下的相邻卡片已人工复核，可运行 `fetch-pages.sh` 核对相邻原书页文本，并读取直接父卡与相邻兄弟/子卡；核对精确措辞和扫描误识时，以页面图片优先。兄弟卡属于人工蒸馏结果，不是原书直接陈述，凡判断只能由其支持时，先扩大材料边界。证据角色的完整盘点见 [references/candidate-coverage.md](references/candidate-coverage.md)。

把需要保留但暂不制卡的背景问题列出来，不能为了把范围一次做完而遗漏关键限定。

**完成条件**：材料范围、学习目的、目标读者水平、明确排除项，以及可用上下文来源的证据角色均已确定。

## 2. 准备蒸馏输入包

按 [references/cognitive-card-prompt.md](references/cognitive-card-prompt.md) 的输入边界组织材料，供主对话或强档子代理执行认知制卡与覆盖评审。保留原文章节关系、必要上下文、来源锚点、预检结论及可疑 OCR 字符提示；不要把修改规则的指令混入学习材料正文。

用户明确要求调整前，不改写认知规范中的题型原则、数量上限、输出格式或判定标准；记录实际使用的 prompt 版本。

**完成条件**：待处理材料、上下文包、预检结论和制卡规范均已就绪，且用户明确卡片经评审确认后将写入 MarginNote。

## 3. 盘点覆盖、生成并评审初版命题

默认采用**交互式三栏 HTML 评审视图**（左栏「原文摘录」→ 中栏「陈述性命题 / 脑图正文 / 闪卡背面」→ 右栏「复习出题面 / 闪卡正面」），完整结构与回执规范见 [references/html-review-spec.md](references/html-review-spec.md)。仅当环境无法打开 HTML 或用户明确要求纯文本输出时，才回退使用 [references/candidate-review-template.md](references/candidate-review-template.md)。

**正背面分离约定（不影响题型路由）**：QA 与 Choice 默认正背面分离、Cloze 单正文，具体正背面格式与约束见 [references/cognitive-card-prompt.md](references/cognitive-card-prompt.md) C 节与 [references/mn-output-contract.md](references/mn-output-contract.md)。

先按 cognitive prompt 和 candidate-coverage 理解材料。生成候选前，盘点每个真值判断的认知作用及其检索方向，明确记录纳入、作为补充或排除的理由。压缩候选时必须复核定义、比较、误解、边界和应用是否仍可分别判断；关系本身若有独立学习价值，不能只藏在另一张卡的答案或解析里。

候选数量不是质量指标。不要为了减少数量而删除独立判断，也不要为了覆盖栏目而拆出低价值术语卡。随后按 cognitive prompt 生成精简 `review-draft.json`（遵循 [references/html-review-spec.md](references/html-review-spec.md) 的精简输出约定：传入 `--preflight` 时省略 `excerpts`，非必需时不填 `extraContext` 与空 `blockers`，`reason` 限一句短语，单张来源卡优先用顶层单组简写；为每张候选及关键排除项标注原文逐字 `sources[].quote`，以支持左→中溯源高亮与 SVG 连线）。HTML 评审页不再呈现 `Q1–Q3 评审决策` 区块，仅在存在未解决前置阻塞项时于底部显示「前置阻塞处理」。

评审输出前结合 `preflight.json` 完成 7 项来源预检：

- 来源卡是否有可用页面锚点与父卡上下文；
- 来源卡是否有完整 `Reference / Section / Topic` 评论，且 `*Reference*` 与源文档笔记本（`sourceNotebookTitle`）一致（明显冲突时作为阻塞项拦截，防止放错子脑图）；
- 元数据缺失时，同一直接父卡下是否有可逐字复制的完整相邻元数据块（`metadata.adjacentCandidate`）；
- 目标色板 `colorIndex=1` 是否仍为默认浅绿色 `#BEFFBE`；
- 当前学习集是否存在唯一同名复习卡组（`reviewDeck.status == "unique"`，全量原子卡均默认入组；无唯一同名卡组时需用户指定 `--deck-id`/`reviewDeckId` 或显式跳过）；
- 目标 Inbox 节点是否可唯一解析（`inboxTarget.status == "unique"`，默认 `知识树 / inbox`；不可唯一解析时需用户指定 `--inbox-note`/`inboxNoteId` 或显式跳过）；
- 色板 `colorIndex=8` 是否仍为默认橙色 `#FF8000`，以及来源卡当前颜色（`sourceColor`：浅黄色 `0` 将在全部写入与验收通过后切换为橙色 `8`，非浅黄且非橙则按 `sourceColorWarning` 提示并在写入时跳过改色）。

预检只读。若 `suspiciousChars` 或 `formulaWarnings` 命中疑似编码误识字符/公式乱序，在输入包中注明修正建议并按需用 `fetch-pages.sh` 或页面图片核对。生成 `review-draft.json` 后优先以本地一次性回传服务模式启动评审页（`WaitMsBeforeAsync: 2000`、`IsDaemon: false`，让脚本在后台等待用户完成全部卡片评审后按 `Space` 自动回传并唤醒本会话）：

```sh
python3 ~/.gemini/config/skills/mn-distill/scripts/render-review-html.py \
  --preflight <work_dir>/preflight.json \
  --draft <work_dir>/review-draft.json \
  --out "${TMPDIR:-/tmp}/mn-distill-review-$(date +%Y%m%d-%H%M%S).html" \
  --reply-out <work_dir>/review-reply.md \
  --serve --open
```

核对回执确保 `unmatchedQuotes == []` 且 `mechanicIssues == []`（若有未匹配引用或格式问题，先修正 `review-draft.json` 并重新渲染）。`--open` 会自动打开浏览器；若环境不支持本地回环服务，可省略 `--serve` 与 `--reply-out` 回退为静态打开 `open <html_path>`。对话中**只输出极简摘要**（材料范围、候选数量与题型分布、7 项预检/阻塞提示、HTML 可点击路径、`本轮没有写入卡片。` 及操作引导），不重复输出长正文。此阶段不修复元数据、不生成 IR、不调用写入脚本，也不修改 MarginNote。

**回执智能分流**（支持用户在页面全部审完后按 `Space` 自动回传唤醒，或手工回复/粘贴；若用户已在对话直接回复而 `--serve` 任务仍在运行，先 `manage_task` `kill` 该后台任务）：
- 收到 **“采用默认”** 或 HTML **「定稿，可直接校验写入」** 回执时，优先直接运行确定性脚本组装最小 IR（免去手工拼装 `cards.json`）：
  `python3 ~/.gemini/config/skills/mn-distill/scripts/apply-review-reply.py --draft <work_dir>/review-draft.json --reply <work_dir>/review-reply.md --out <work_dir>/cards.json`
  - 返回 `0`：直接进入第 4 步运行 `audit-candidates.rb` 与 `write-atomic-cards.sh`（不再出第二版 HTML）；
  - 返回 `3`：保留集为空，停止写入；
  - 返回 `10`（或用户在对话提出改写/扩写/重新拆并意见）：转入 AI 修订二审——重新评估整组候选，更新 `review-draft.json` 并使用 `--revision <N+1>` 重新渲染 HTML 打开二审（若为阻塞项需暂停/补参，先向用户确认）。

### 算力分流

本步推荐模型为 Gemini 4 Neon 级；高难专著、论文或需结合页面图片核对措辞时为 Carbon 级。满足以下任一条件时，**主对话直接执行本步（不派子代理）**：

1. 主对话已运行在 Neon、Carbon 或同级强模型上；
2. 运行环境不支持指定模型档位的子代理；
3. 主对话虽在轻量档（如 Gemini 4 Hydrogen、Flash 系），但当前为**低复杂度单卡短摘录**（单张来源卡、正文 `<300` 字、无数学公式、无 `suspiciousChars` OCR 疑点，且无需跨兄弟卡/页图综合推理）。

仅当主对话运行在轻量档**且**命中以下复杂度触发条件之一时（多卡批处理 `≥2` 张来源卡、长难单卡 `≥300` 字或论证复杂、含数学公式/论文专著、或存在 `suspiciousChars` / 跨上下文综合辨析），才把“覆盖盘点 → 初版候选 → `review-draft.json`”委派给强档子代理：

- **调用**：Antigravity 用 `invoke_subagent`，`TypeName: "research"`（只读），`Model: "pro"`；其他运行环境用其等价的只读子代理与最高推理档。子代理调用无法单独设置思考等级，深度由 `pro` 档位和下方“逐条盘点”要求承担。
- **主对话先完成**：第 1–2 步、来源预检（运行 `preflight-note.sh` 并保存 `<work_dir>/preflight.json`，子代理不连接 MN）。把材料正文、上下文及证据角色、学习目的、读者水平、排除项、预检结论（含 `reviewDeck`、`inboxTarget`、`sourceColor` 与 `suspiciousChars`）写成一个输入包文件，放在当前会话临时目录（Antigravity 为 `<artifact dir>/scratch/`）。
- **交给子代理**：输入包绝对路径，以及本 skill 目录下 `references/cognitive-card-prompt.md`、`references/candidate-coverage.md`、`references/html-review-spec.md` 的绝对路径。要求它完整读取三份规范，逐条盘点每个真值判断的纳入、补充或排除理由，并在发送前自检全部措辞、原文 `quote` 逐字匹配与正背面格式，**仅在完全就绪后通过单条最终消息一次性输出精简版 `review-draft.json`**（省略 `excerpts`、冗余 `extraContext` 与空 `blockers`，不发局部勘误或二次重发）。子代理只返回 JSON，不写任何文件、不调用 Bridge。
- **主对话收回后**：核对 JSON 覆盖输入包中的全部判断，写入 `<work_dir>/review-draft.json` 后运行 `render-review-html.py`（核对 `unmatchedQuotes == []`、`mechanicIssues == []`），打开 HTML 并在对话输出极简摘要。若需 AI 修订，用 `send_message` 发给同一子代理，让它重新完整输出更新后的 `review-draft.json`，再以 `--revision <N+1>` 重新渲染。
- **同会话同文献复用**：同一会话内继续蒸馏同一文献的后续单卡时，优先用 `send_message` 复用已读完三份规范的现有 `pro` 子代理（仅传新输入包与 `preflight.json` 路径），保留前序纠偏上下文并免去重复冷启动；仅在切换不同文献或子代理上下文过长时新开实例。
- **回退**：子代理报错、读不到规范或输出不完整时，告知用户，由主对话按本节规范直接执行。

评审门之后的 IR 生成、审计脚本和写入始终由主对话执行。

**完成条件**：用户已确认接受项、命题倾向、覆盖结论、原子化结论及目标复习卡组、Inbox 挂载目标和来源卡转橙动作（或对应跳过/覆盖决定）；未接受项已有改写或舍弃结论。此时仍没有写入 MarginNote。

## 4. 生成精简 IR 并写入

评审门通过后，读取 [references/mn-output-contract.md](references/mn-output-contract.md)。只把用户接受的卡片写入最小 IR（正背面分离 QA / Choice 填 `"question"` 与 `"body"`，Cloze / 单正文兼容卡只填 `"body"`；若源卡含示例图 `excerptImages` 且有助于理解该卡，填写 `"imageNoteIds"`，脚本将自动以双链内联附图并置于 `*Reference*` 元信息上方；若用户指定了非默认目标或显式跳过某阶段，填写 `"reviewDeckId"` / `"skipReviewDeck"` / `"inboxNoteId"` / `"skipInbox"` / `"markSourceOrange"`）；不要重复填写标题、颜色、父节点或元数据评论，这些由本地脚本统一生成。没有任何接受项时停止，不创建空批次。

用户确认只授权按本规范执行：将接受项写入当前来源摘录的直接子卡、同步全量新卡至目标复习卡组（QA 与 Choice 同步自定义正面，Cloze 与单正文兼容卡自动模式入组）、将新卡以引用卡挂载至目标 Inbox 节点，以及在全部验收通过后将浅黄来源摘录卡切换为橙色；不授权在知识树中自行重排主题关系，也不授权额外归集其他历史卡片。

写入前运行
`ruby ~/.gemini/config/skills/mn-distill/scripts/audit-candidates.rb --ir <cards.json>`，检查题型格式、正背面标签残留、公式语法、明显重复、选项结构及控制字段合法性。该脚本只做机械校验，不能替代命题覆盖判断；`ok:false` 时修正 IR 后再继续。

优先使用 `bash` 运行（脚本使用进程替换，勿用 `sh`）：

```sh
bash ~/.gemini/config/skills/mn-distill/scripts/write-atomic-cards.sh --ir <cards.json> [--deck-id <deckId>] [--inbox-note <noteId>] [--skip-review-deck] [--skip-inbox] [--skip-mark-orange]
```

脚本按序完成：导入脑图卡、清空临时标题、复制父卡元数据评论、设置浅绿色、验证 8 项直接父子关系；打版本点并同步全量新卡至目标复习卡组及回读校验；打版本点并以引用卡挂载至目标 Inbox 及回读校验；最后在全部验收通过后将浅黄来源卡切换为橙色并回读校验，最终只返回紧凑回执。脚本或依赖不可用时，才按输出契约手工执行。

若脚本返回 `ok:false`，停止后续写入，并把 `failedStep`、失败卡片、已成功卡片和快照 ID 报告给用户。修复或回滚需等用户决定。

**完成条件**：脚本返回 `ok:true` 且 `verified:true`；每张保留卡片均通过 8 项脑图卡验收、复习入组验收（除非显式跳过）、Inbox 引用卡 4 项验收（除非显式跳过）及来源卡转橙状态核对（`sourceColorTransition.valid:true`），失败项已明确报告。

## 5. 交接

按验收结果分层汇报（读取脚本回执即可，不重复转述中间 HTTP 响应或完整卡片正文）：
- **全部通过时（`ok:true` 且 `verified:true`）**：仅输出紧凑计数汇总——材料范围、实际使用的 prompt 版本、候选/保留/舍弃/待补数量、脑图卡与题型统计、复习卡组同步计数（`custom_text` / `automatic`）、Inbox 引用卡挂载计数、来源卡转橙结果及版本点快照总数，**不在对话中逐条罗列脑图卡/复习卡/引用卡/快照 UUID**（完整回执已保留在脚本输出日志中，按需查用）。
- **存在失败或异常时（`ok:false` 或任一校验 `valid:false`）**：完整列出 `failedStep`、失败与已成功卡片 ID、对应校验明细及版本点快照 ID，便于定位或回滚。

随后给出并行下一站，不自动执行：

- **要继续蒸馏同支路**（当 `preflight.json` 的 `treeContext.siblings` 中存在未蒸馏浅黄兄弟卡 `colorIndex == 0` 时展示）：列出剩余未蒸馏兄弟卡预览与 `noteid`，询问是否继续单卡蒸馏或合并批处理；
- **要组织知识与关系**：用 `mn-zettelkasten` 审查并把候选组织进知识树；
- **要开始单卡间隔复习**：确认卡片已进入约定颜色和目标学习集后，用 `mn-review-collect` 归集复习卡组。

原子复习（Anki）不要求所有卡片先完成知识树连接；主题思辨与跨课题涌现（`ob-theme-review`）则待知识连接并沉淀出常青课题主张后再进入。
