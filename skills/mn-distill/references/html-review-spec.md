# 交互式三栏 HTML 评审规范

本规范定义 `mn-distill` 第 3 步（写入前评审门）的默认 HTML 交付格式、`review-draft.json` 输入结构、`scripts/render-review-html.py` 渲染契约，以及评审回执的智能分流规则。纯文本回退模板见 [candidate-review-template.md](candidate-review-template.md)。

## 1. 三栏结构与 MarginNote 写入映射

评审页面以**“原文摘录 → 陈述性命题 → 复习出题面”**三栏自左向右组织，同时严格保持 [mn-output-contract.md](mn-output-contract.md) 的 MarginNote 写入契约不变：

| 栏位 | 页面标题 | 数据来源 | MarginNote 写入去向 |
| --- | --- | --- | --- |
| 左栏 | 原文摘录 | `preflight-note.sh` 原文摘录（自动合并）+ 可选补充上下文 | 来源摘录卡（只读对照，不修改正文） |
| 中栏 | 陈述性命题（脑图正文 / 闪卡背面） | 候选 `body`（含 `**核心信息**`） | 脑图原子卡正文 & 闪卡背面（IR `"body"`） |
| 右栏 | 复习出题面（闪卡正面 / Cloze 挖空预览） | QA/Choice 的 `question`；Cloze 则预览 `body` 挖空遮罩 | 复习卡自定义正面（IR `"question"`；Cloze 自动模式入组） |

页面交互与渲染特性：
- **原文与侧栏渲染**：三栏视图（左栏「原文摘录」、中右栏卡片正背面与脚注、以及右侧可折叠「覆盖摘要与排除项」抽屉）均支持行间 `$$...$$` 与行内 `$...$` KaTeX 公式及基础 Markdown 渲染，不改变 `sources[].quote` 原文匹配基准。
- **卡片交互与排版**：正文自动渲染 Markdown 脚注（`[^1]` 上标与文末脚注区）；遮罩态支持 Choice 点选选项即时自测与 Cloze 逐空点按揭晓；点击「编辑」在中右双栏原位对照修改并支持「恢复原稿」；支持键盘快审（`J/K`、`1/2/3`、`E`、`Space`、`M`、`H`、`C`、`?`、`Esc`）。

## 2. `review-draft.json` 结构契约

模型在完成第 1–2 步与覆盖盘点后，生成一份 `review-draft.json`（不直接手写 HTML）：

```json
{
  "title": "第 1 章：监督学习基础",
  "scope": "学习集「2026」· 第1章 > 分类与回归",
  "promptVersion": "5",
  "excludedBackground": [
    "历史发展年份与人物轶事（仅作背景阅读，不制卡）"
  ],
  "groups": [
    {
      "sourceNoteId": "NOTE-SOURCE",
      "groupLabel": "分类与回归概念对比",
      "coverage": [
        {
          "id": "cov-1",
          "judgement": "分类使用带标签样例预测离散类别",
          "evidenceRole": "当前摘录",
          "cognitiveRole": "定义",
          "disposition": "keep",
          "targetCardIds": ["A"],
          "reason": "核心定义，需独立主动回忆",
          "sources": [
            { "excerptIndex": 0, "quote": "分类使用带标签样例预测类别" }
          ]
        },
        {
          "id": "cov-2",
          "judgement": "某工程历史年份说明",
          "evidenceRole": "当前摘录",
          "cognitiveRole": "背景",
          "disposition": "exclude",
          "targetCardIds": [],
          "reason": "纯背景事实，无独立检索价值",
          "sources": [
            { "excerptIndex": 0, "quote": "最早提出于上世纪六十年代" }
          ]
        }
      ],
      "cards": [
        {
          "id": "A",
          "title": "分类的任务目标",
          "type": "qa",
          "question": "在监督学习中，分类（Classification）的预测目标与依赖数据分别是什么？",
          "body": "在监督学习中，分类使用**带标签的训练样例**来预测**离散类别标签**。",
          "evaluation": {
            "status": "通过",
            "reason": "单一检索目标，正背面分离无泄密"
          },
          "recommended": true,
          "sources": [
            {
              "excerptIndex": 0,
              "quote": "分类使用带标签样例预测类别",
              "role": "当前摘录"
            }
          ]
        }
      ]
    }
  ]
}
```

### 字段约定、单组简写与紧凑 v2 契约

- **紧凑 v2 契约（默认推荐，省输出 Token 且 100% 兼容 v1）**：
  - 传入 `--preflight <preflight.json>` 时**一律省略 `groups[].excerpts`**（渲染脚本按 `sourceNoteId` 自动清洗 `marginnote4app://note/<id>[/<topicId>]` 并注入原文摘录或纯脑图非元数据正文、锚点、7 项预检状态、可疑 OCR 字符与阻塞项）；单组还可省略 `scope`、`title`、`promptVersion`（默认 `"5.6"`）、卡片 `id`（按 `A,B,...` 自动分配）、`type`（自动推断）、`recommended`（默认 `true`）与默认通过的 `evaluation`；
  - **去重 `coverage`**：每张卡可直接填写 `title`（核心判断）、`role`（认知作用）与 `quotes`（`sources` 简写），渲染器会自动为未在 `coverage` 中显式列出的卡片合成 `keep` 覆盖项；非保留项可直接写在 `excluded` 数组中（默认 `disposition: "exclude"`，补充项可显式标 `"disposition": "supplement", "targetCardIds": [...]`）；
  - **`sources` / `quotes` 简写与 `起…止` 范围锚点**：元素支持纯字符串（默认 `excerptIndex: 0, role: "当前摘录"`）、`[indexOrCtxId, quote]` 二元组或完整 `{excerptIndex, quote, role}` 对象；`quote` 既支持逐字子串，也支持 **`"开头短语…结尾短语"`** 范围锚点（无需重复抄录整段长原文，渲染器自动匹配完整起止区间并保持同等高亮与连线）；
  - 仅当候选实际引用辅助上下文时才填写 `extraContext`，否则省略；`coverage[].reason` 与 `cards[].evaluation.reason` 限一句短语（≤25 字）；
  - **单组简写**：单张来源卡时顶层直接写 `sourceNoteId`、`cards`、`excluded`（或 `coverage`），渲染脚本自动包装为单元素 `groups` 数组。
- **原文字句引用 `sources[].quote`**：
  - 必须为原文摘录（`excerptIndex`）或补充上下文（`contextId`）的**逐字子串**（渲染器亦支持空白与中英文标点归一化匹配，但不允许改写原字）。
  - 支持**一卡多段引用**（`sources` 数组多个对象）及**多卡重叠引用同一句**。
  - 排除项与补充项（`coverage` 中 `disposition` 为 `exclude` / `supplement`）建议同样填写 `sources`，以便在右侧可折叠「覆盖摘要与排除项」抽屉点击时反向高亮左侧对应原文；抽屉展开时不阻塞主区核对，且非保留项支持一键标记「＋ 要求补卡」。
- **卡片 `type` 与正背面字段**：
  - `"qa"`：正背面分离默认同时填写 `"question"` 与 `"body"`；若为单正文兼容卡可省略 `"question"`。
  - `"choice"`：正背面分离默认同时填写 `"question"`（`Q: 题干（**B**）` + 空行 + `A.–D.` 四选项，**严禁含 `解析：`**）与 `"body"`（陈述性命题，含 `**核心信息**`）。
  - `"cloze"`：仅填写 `"body"`（含 `**挖空**`），省略 `"question"`。
  - `"imageNoteIds"`（可选）：当源卡 `excerptImages` 中存在有助于理解该卡的示例图子笔记时填写其 `noteid` 列表；写入阶段会自动将其双链评论排在 `*Reference*` 元信息上方。
  - `"skipReviewDeck"`（可选，默认 `false`）：单卡级优先级开关；设为 `true`（或在评审页勾选「仅入知识树」）时，该卡仅写入 MarginNote 知识树与 Inbox，不同步至同名复习卡组，避免查阅级细节淹没 FSRS 队列。
- **前置阻塞项 `blockers`（不再呈现 Q1–Q3 评审决策）**：HTML 评审页已通过顶栏可展开的「预检」状态入口与逐卡操作按钮覆盖常规确认，不再在底部渲染 `评审决策（Q1–Q3）`；`blockers`（或兼容旧版 `decisions.blockers`）可留空由 `--preflight` 自动合成 Q4+ 阻塞项，仅当存在未解决阻塞项时在底部渲染「前置阻塞处理」卡片。如需补充额外选项，可按 `{id, sourceNoteId?, title, detail, options, recommended}` 显式传入。

## 3. 渲染脚本调用与回执校验

生成 `review-draft.json` 后，推荐以一次性回传模式运行（也可省略 `--serve --reply-out` 仅生成静态 HTML）：

```sh
python3 ~/.gemini/config/skills/mn-distill/scripts/render-review-html.py \
  --preflight <work_dir>/preflight.json \
  --draft <work_dir>/review-draft.json \
  --out "${TMPDIR:-/tmp}/mn-distill-review-$(date +%Y%m%d-%H%M%S).html" \
  --reply-out <work_dir>/review-reply.md \
  --serve --open [--revision 1]
```

脚本只写 HTML 至 `$TMPDIR`（或 `--out` 指定路径，不落入知识库或技能目录），并在 stdout 打印紧凑 JSON 回执：

```json
{
  "ok": true,
  "htmlOut": "/var/folders/.../mn-distill-review-20261128-235500.html",
  "revision": 1,
  "groupCount": 1,
  "cardCount": 3,
  "typeCounts": { "qa": 1, "choice": 1, "cloze": 1 },
  "unmatchedQuotes": [],
  "mechanicIssues": [],
  "mechanicWarnings": [],
  "blockerCount": 0
}
```

**呈现前自检**：
- 若 `unmatchedQuotes` 非空，必须核对并修正 `review-draft.json` 中的 `quote` 使其与原文逐字匹配，重新渲染后再打开。
- 若 `mechanicIssues` 非空，必须先修正对应卡片的格式问题（如 Choice 正面泄漏 `解析：`、缺少 `**核心信息**` 等），重新渲染直至 `mechanicIssues == []`。

随后在 macOS 上自动或手动打开交互式评审页面。全部卡片完成「① 核验命题 → ② 盲测问题」后进入完成确认屏，再按 `Space`（或点击 **「✓ 复制并回传会话」**）将自动复制回执、向 `--serve` 回调提交、自动关闭当前评审网页并激活 Antigravity 窗口唤醒当前会话执行写入（静态模式下则复制回执、尝试通过 `antigravity://` 跳回并尝试关闭页面）。

## 4. 对话窗口极简输出格式

打开 HTML 后，对话中**不再**输出冗长的候选正文、覆盖表或 Q1–Q3 全文，仅输出如下紧凑摘要：

```markdown
已生成交互式三栏评审视图（v1）：[mn-distill-review-....html](file:///.../mn-distill-review-....html)

- **材料范围**：<scope>（<groupCount> 组来源卡）
- **候选分布**：共 <N> 张（QA <x> / Choice <y> / Cloze <z>）
- **前置预检**：<7 项全部通过。 / 存在 M 项阻塞：Q4 <标题>…（详见页面顶部与底部前置阻塞区）>

本轮没有写入卡片。请在浏览器中核对原文溯源与出题预览后：
- 直接回复 **“采用默认”** 按推荐方案校验写入；或
- 在页面勾选/编辑后点击 **「复制评审回复」**，将结果粘贴回本对话。
```

## 5. 评审回执智能分流规则

收到用户粘贴的 HTML 回执或文本回复后，按以下规则分流：

1. **直接批准（`采用默认`）或定稿直写（`## 评审回执（定稿，可直接校验写入）`）**：
   - 运行 `python3 ~/.gemini/config/skills/mn-distill/scripts/apply-review-reply.py --draft <work_dir>/review-draft.json --reply <work_dir>/review-reply.md --out <work_dir>/cards.json` 确定性生成最小 IR：
     - 返回 `0`：直接运行 `ruby ~/.gemini/config/skills/mn-distill/scripts/audit-candidates.rb --ir <cards.json>`，通过后执行 `bash ~/.gemini/config/skills/mn-distill/scripts/write-atomic-cards.sh`，无需再出第二版 HTML。若 `audit-candidates.rb` 报错，向用户指出具体格式问题或协助修正后确认。
     - 返回 `3`：保留集为空，停止写入。
     - 返回 `10`：阻塞项选择要求暂停或手动补充参数，先按提示向用户确认。
2. **修订二审（`## 评审回执（需 AI 修订并重新生成 HTML）` 或用户在对话提出改写/增删意见）**：
   - 在覆盖摘要抽屉中勾选「＋ 要求补卡」的非保留项也会在回执中生成 `要求从覆盖项补卡：` 列表，触发本分支。
   - 重新评估整组候选，更新 `review-draft.json`，使用 `--revision <N+1>` 重新运行 `render-review-html.py`，校验回执无误后再次 `open` 新版 HTML 请用户确认。
