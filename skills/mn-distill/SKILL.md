---
name: mn-distill
description: 在 MarginNote 阅读与摘录中生成、评审并确认原子命题候选，再以统一格式写入并同步闪卡正面、交接复习。
disable-model-invocation: true
argument-hint: "要蒸馏的材料、摘录范围或学习目标"
---

# MarginNote 蒸馏

将有边界的阅读材料蒸馏为可判断、可追溯的原子命题候选，经三栏交互 HTML 评审确认后统一写入 MarginNote、同步复习卡组、挂载 Inbox 引用卡并流转来源卡状态。

## 0. 冷启动与按需加载（控 Token）

- **唯一必读规范**：首次进入本流程只完整读取 [references/cognitive-card-prompt.md](references/cognitive-card-prompt.md)（当前唯一认知制卡规范；不可读时停止制卡，不凭记忆重写）。
- **日常免加载**：不要预先读取 `mn-bridge/SKILL.md`、`GET /guide`、`GET /capabilities`、`references/html-review-spec.md`、`references/candidate-coverage.md` 或 `references/mn-output-contract.md`；仅在对应异常/低频场景按需读取：
  - 轻量模型遇到长难/公式/多卡需派强档子代理 → [references/subagent-delegation.md](references/subagent-delegation.md)（Neon/Carbon 主对话直接执行，不派子代理）；
  - 复杂草稿触发独立语义复核（多卡批处理 / 候选 ≥3 张 / 含公式或长难摘录 ≥300 字 / 探针告警 / 用户要求复核）→ [references/semantic-review.md](references/semantic-review.md)；
  - 环境无法打开 HTML 或用户要求纯文本 → [references/candidate-review-template.md](references/candidate-review-template.md)；
  - 脚本报错需手工回退 HTTP 接口或查阅完整写入契约 → [references/mn-output-contract.md](references/mn-output-contract.md) 与 `mn-bridge`。

## 1. 预检与固定材料边界

运行只读预检（`--compact` 将完整结果写入 `--out` 供渲染，仅向 stdout 输出紧凑正文与关键状态）：

```sh
bash ~/.gemini/config/skills/mn-distill/scripts/preflight-note.sh \
  --note <noteId> [--note <noteId2> ...] \
  --out <work_dir>/preflight.json --compact
# 或自动发现父节点下全部未蒸馏浅黄（colorIndex=0）子卡：
bash ~/.gemini/config/skills/mn-distill/scripts/preflight-note.sh \
  --parent <parentNoteId> --out <work_dir>/preflight.json --compact
```

- `<work_dir>` 置于会话临时目录（如 `<artifact dir>/scratch/`），不落入知识库或技能目录。
- **同章批处理**：同学习集/章节/父分支有多张浅黄摘录卡（`sameSectionBatchable: true`）时，合并传入多个 `--note` 分组评审；单卡若检出 `lightYellowSiblings`，暂不打断当前评审，留在第 4 步交接提示。
- **上下文核对**：仅当出现 `suspiciousChars`、`formulaWarnings`、扫描文字可疑或概念缺前文定义时，运行 `bash ~/.gemini/config/skills/mn-distill/scripts/fetch-pages.sh --note <noteId> --before 1 --after 1` 核对原书相邻页（不要猜 `/search`）；可能触发独立语义复核时将输出重定向至 `<work_dir>/pages.json` 供复核子代理读取。
- **证据角色**：当前摘录/纯脑图正文是默认直接证据；`isImageOcr: true` 的乱序图片文字层不拆卡，改在有助理解的原子卡中用 `imageNoteIds` 内联附带 `excerptImages[].noteid`；兄弟卡属人工蒸馏结果，非原书直接陈述，若判断仅能由其支持须先扩大材料边界。

## 2. 覆盖盘点、制卡、独立语义复核与渲染评审页

严格按 `cognitive-card-prompt.md` 生成高质量正背面卡片，并遵循以下覆盖与路由底线：
1. **先盘点再合并**：逐段盘点真值判断（定义、事实、机制、比较、误解、边界、应用、背景）；卡片数量是盘点结果而非预设目标，不凑数也不为少卡而删除独立判断。
2. **独立检索判据**：独立可答、不同回忆方向、决定适用/失效的边界、删去则无法单独检验掌握度 → 建卡；纯术语对照、无独立应用价值的例子、孤立参数/裸步骤/查表枚举 → 记入 `excluded` 排除。
3. **压缩复核**：独立定义、比较关系、典型误解与边界不得仅藏在另一张卡的答案或解析里。
4. **题型路由与优先级**：定义/机制/因果/综合比较及长句/带脚注命题 → `qa`（极简正面 25–45 字 + 自足背面，严禁复合问或 4–5 项集合）；天然简短（≤ 90 字、无正面脚注）的局部精确术语/参数/数值 → `cloze`（单正文 1–2 个短 `**挖空**`）；存在真实可信干扰项的高频误解/边界 → `choice`（正背面分离，正面 ≤ 150 字且严禁含 `解析：`，背面不得含 `Q:` 或选项）。查阅级/低频分类细节可在草稿或 HTML 评审页标记 `skipReviewDeck: true`（仅入知识树与 Inbox，不同步复习卡组）。

### 紧凑 `review-draft.json` v2 约定（不损卡片正文，大幅省输出 Token）

- 单卡省略 `groups`、`excerpts`、`scope`、`promptVersion`、`id`、`type`、`recommended`、`evaluation`（均由渲染脚本从 `--preflight` 与内容自动补全）；
- **避免重复写 `coverage` 与长段原文**：在每张卡上直接填 `title`（一句核心判断）、`role`（认知作用）、`quotes`（原文逐字短串，或 `起…止` 范围锚点，如 `"相关系数仅衡量线性相关性…完全错过非线性关系"`，默认 `excerptIndex=0`；非 0 段或上下文用 `[1, "…"]` / `["ctx-1", "…"]`），渲染器自动为每张卡生成 `keep` 覆盖项；
- 仅将**排除项与补充项**写入 `excluded`（`{judgement, role, reason, quotes}`；补充项加 `"disposition": "supplement", "targetCardIds": ["A"]`）；有未解决阻塞项时可由 `--preflight` 自动合成，无需手写。

```json
{
  "sourceNoteId": "<NOTE_ID>",
  "cards": [
    {
      "title": "一句话核心判断",
      "role": "边界/误解",
      "question": "独立无歧义提问（Cloze 省略此项）",
      "body": "脱离正面仍自足的陈述性命题，含 **核心信息**[^1]。\n\n[^1]: 必要补充或举例。",
      "imageNoteIds": ["可选，仅当附图有助理解时填写"],
      "skipReviewDeck": false,
      "quotes": ["原文开头短语…原文结尾短语"]
    }
  ],
  "excluded": [
    {"judgement": "被排除内容", "role": "背景", "reason": "≤20字理由", "quotes": ["短锚点"]}
  ]
}
```

**落盘、按需独立语义复核并启动评审页**：

- **复杂草稿触发独立语义复核**（多卡批处理 / 候选 `≥3` 张 / 含公式或长难摘录 `≥300` 字 / `suspiciousChars` 或 `formulaWarnings` / 用户要求复核，除非用户明确跳过）：先单独写入 `<work_dir>/review-draft.json`，运行 `python3 ~/.gemini/config/skills/mn-distill/scripts/build-review-packet.py --preflight <work_dir>/preflight.json --draft <work_dir>/review-draft.json [--pages <work_dir>/pages.json] --out <work_dir>/review-packet.md` 执行 0-Token 静态探针并生成紧凑输入包，再按 [references/semantic-review.md](references/semantic-review.md) 将 `<work_dir>/review-packet.md` 内联派发独立只读 `research` 子代理（按返回档位选 `Model: "flash"` 或 `"inherit"`）；收到回执后，对照原文**主动吸收全部经核实的 `blocking` 与 `polish` 项**（最多修订 1 轮，仅将主观 `tradeoff` 留给人工取舍），更新 `review-draft.json` 后运行下方 `render-review-html.py`（`--serve --open`）。
- **轻量单卡快速路径**（未命中上述条件）：将写草稿与渲染合并在同一次 `run_command` 中完成，避免多余上下文重放（`WaitMsBeforeAsync: 2500`、`IsDaemon: false` 后台等待 `Space` 自动回传）：

```sh
cat <<'EOF' > <work_dir>/review-draft.json
{ ... }
EOF
python3 ~/.gemini/config/skills/mn-distill/scripts/render-review-html.py \
  --preflight <work_dir>/preflight.json \
  --draft <work_dir>/review-draft.json \
  --out "${TMPDIR:-/tmp}/mn-distill-review-$(date +%Y%m%d-%H%M%S).html" \
  --reply-out <work_dir>/review-reply.md \
  --serve --open
```

核对回执确保 `unmatchedQuotes == []` 且 `mechanicIssues == []`（否则修正后重渲）。对话中**仅输出极简摘要**，不复述长正文：

```markdown
已生成交互式三栏评审视图（v1）：[mn-distill-review-....html](file:///.../mn-distill-review-....html)（已打开浏览器）

- **材料范围**：<scope>（<groupCount> 组来源卡）
- **候选分布**：共 <N> 张（QA <x> / Choice <y> / Cloze <z>）
- **前置预检**：<7 项全部通过。 / 存在 M 项阻塞：Q4 …>
- **语义复核**：<未触发（轻量单卡） / 通过（L1/L2，已自动吸收 M 条润色；取舍：…） / 已修订 K 项阻塞 + M 条润色（取舍：…）>

本轮没有写入卡片。请在浏览器完成核验与盲测后按 `Space` 自动回传，或直接回复 **“采用默认”** 校验写入。
```

## 3. 回执分流与一站式校验写入

若用户直接在对话回复而 `--serve` 后台任务仍在运行，先 `manage_task` `kill` 该任务。收到 **“采用默认”** 或 HTML **定稿回执**后，直接运行一站式脚本（依次执行 `apply-review-reply.py` → `audit-candidates.rb` → `write-atomic-cards.sh`，完整回执落盘，stdout 仅返回紧凑汇总）：

```sh
bash ~/.gemini/config/skills/mn-distill/scripts/finalize-distill.sh \
  --draft <work_dir>/review-draft.json \
  --reply <work_dir>/review-reply.md \
  --ir-out <work_dir>/cards.json \
  --receipt-out <work_dir>/write-receipt.json
# 若用户直接在对话回复，改用 --reply-text "<用户回复>"
```

- 退出码 `0`（`ok: true && verified: true`）：写入与全链路验收完成，进入第 4 步交接。
- 退出码 `3`：保留集为空，停止写入。
- 退出码 `10`（或用户提出改写/补卡意见）：按要求更新 `review-draft.json`，以 `--revision <N+1>` 重新渲染 HTML 二审；若为阻塞项需暂停或补参，先向用户确认。
- 其他非零（`ok: false`）：停止后续写入，如实报告 `failedStep`、失败与已成功卡片及快照 ID，由用户决定修复或回滚（不擅自重试）。

> 用户确认仅授权按契约写入当前来源卡的直接浅绿子卡（有页码走 `bundle`、无页码纯脑图卡走 `note_create`）、将未标记 `skipReviewDeck: true` 的卡片同步至同名复习卡组、以引用卡挂载至 `知识树 / inbox` 及验收通过后将浅黄来源卡转橙；不授权重排知识树或归集其他历史卡片。

## 4. 交接

- **全部通过时**：仅输出紧凑计数汇总（材料范围、prompt 版本 `5.6`、候选/保留/舍弃/待补数量、题型统计、脑图卡验收计数、复习卡组 `custom_text` / `automatic` 及 `仅入知识树` 计数、Inbox 挂载计数、来源卡转橙结果、快照总数及完整回执文件路径），**不逐条罗列 UUID**。
- **存在失败时**：完整列出 `failedStep`、失败与已成功卡片 ID、校验明细及快照 ID。
- 随后给出并行下一站（不自动执行）：
  - 若 `preflight` 存在 `lightYellowSiblings`：列出剩余未蒸馏浅黄兄弟卡预览与 `noteid`，询问是否继续单卡或批处理；
  - **组织知识与关系**：用 `mn-zettelkasten` 审核并组织进知识树；
  - **单卡间隔复习**：用 `mn-review-collect` 归集复习卡组。
