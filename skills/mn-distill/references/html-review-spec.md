# 交互式三栏 HTML 评审规范

本规范定义 `mn-distill` 第 3 步（写入前评审门）的默认 HTML 交付格式、`review-draft.json` 输入结构、`scripts/render-review-html.py` 渲染契约，以及评审回执的智能分流规则。纯文本回退模板见 [candidate-review-template.md](candidate-review-template.md)。

## 1. 三栏结构与 MarginNote 写入映射

评审页面以**“原文摘录 → 陈述性命题 → 复习出题面”**三栏自左向右组织，同时严格保持 [mn-output-contract.md](mn-output-contract.md) 的 MarginNote 写入契约不变：

| 栏位 | 页面标题 | 数据来源 | MarginNote 写入去向 |
| --- | --- | --- | --- |
| 左栏 | 原文摘录 | `preflight-note.sh` 原文摘录（自动合并）+ 可选补充上下文 | 来源摘录卡（只读对照，不修改正文） |
| 中栏 | 陈述性命题（脑图正文 / 闪卡背面） | 候选 `body`（含 `**核心信息**`） | 脑图原子卡正文 & 闪卡背面（IR `"body"`） |
| 右栏 | 复习出题面（闪卡正面 / Cloze 挖空预览） | QA/Choice 的 `question`；Cloze 则预览 `body` 挖空遮罩 | 复习卡自定义正面（IR `"question"`；Cloze 自动模式入组） |

## 2. `review-draft.json` 结构契约

模型在完成第 1–2 步与覆盖盘点后，生成一份 `review-draft.json`（不直接手写 HTML）：

```json
{
  "title": "第 1 章：监督学习基础",
  "scope": "学习集「2026」· 第1章 > 分类与回归",
  "promptVersion": "5",
  "learningGoal": "掌握分类与回归的核心区分及逻辑回归定位",
  "readerLevel": "研究生入门",
  "excludedBackground": [
    "历史发展年份与人物轶事（仅作背景阅读，不制卡）"
  ],
  "groups": [
    {
      "sourceNoteId": "NOTE-SOURCE",
      "groupLabel": "分类与回归概念对比",
      "extraContext": [
        {
          "id": "ctx-1",
          "role": "人工复核相邻卡",
          "label": "相邻卡：监督学习定义",
          "text": "监督学习依赖带标签样本构建输入到输出的映射。"
        }
      ],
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
  ],
  "decisions": {
    "q1Summary": "默认保留 A–C，写入来源卡直接子卡，全量同步至同名复习卡组「2026」，挂载至「知识树 / inbox」，验收后将浅黄来源卡转为橙色（colorIndex=8）。",
    "q1Recommended": "接受默认保留集（A–C）并执行完整同步与转橙",
    "q2FocusOptions": [
      "平衡覆盖（定义 + 比较 + 易混辨析）",
      "偏重机制与边界（减少基础定义卡）",
      "偏重事实与术语精确记忆"
    ],
    "q2Summary": "当前按定义、比较与误解辨析覆盖主要真值判断，已排除纯背景年份信息。",
    "q2Recommended": "平衡覆盖（定义 + 比较 + 易混辨析）",
    "q3Summary": "3 张候选均为单一独立判断（通过 3 / 条件通过 0 / 不通过 0）。",
    "q3Recommended": "接受当前拆分粒度",
    "blockers": []
  }
}
```

### 字段约定与单组简写

- **单组简写**：当只处理单张来源卡时，顶层可直接提供 `sourceNoteId`、`coverage`、`cards`（以及可选 `excerpts`、`extraContext`、`groupLabel`），渲染脚本会自动包装为单元素 `groups` 数组。
- **`groups[].excerpts` 可省略**：传入 `--preflight <preflight.json>` 时，渲染脚本按 `sourceNoteId` 自动清洗（支持 `marginnote4app://note/<id>[/<topicId>]`）并从 `preflight` 注入完整原文摘录、锚点、7 项预检状态、可疑 OCR 字符与阻塞项；仅当未传 `--preflight` 时才需在 `draft` 中显式提供 `excerpts`。
- **原文字句引用 `sources[].quote`**：
  - 必须为原文摘录（`excerptIndex`）或补充上下文（`contextId`）的**逐字子串**（渲染器亦支持空白与中英文标点归一化匹配，但不允许改写原字）。
  - 支持**一卡多段引用**（`sources` 数组多个对象）及**多卡重叠引用同一句**。
  - 排除项与补充项（`coverage` 中 `disposition` 为 `exclude` / `supplement`）建议同样填写 `sources`，以便在底表点击时反向高亮左侧对应原文。
- **卡片 `type` 与正背面字段**：
  - `"qa"`：正背面分离默认同时填写 `"question"` 与 `"body"`；若为单正文兼容卡可省略 `"question"`。
  - `"choice"`：正背面分离默认同时填写 `"question"`（`Q: 题干（**B**）` + 空行 + `A.–D.` 四选项，**严禁含 `解析：`**）与 `"body"`（陈述性命题，含 `**核心信息**`）。
  - `"cloze"`：仅填写 `"body"`（含 `**挖空**`），省略 `"question"`。
- **`decisions.blockers`**：可留空由 `--preflight` 自动合成 Q4+ 阻塞项；若需补充额外选项或上下文，可按 `{id, sourceNoteId?, title, detail, options, recommended}` 显式传入。

## 3. 渲染脚本调用与回执校验

生成 `review-draft.json` 后，运行：

```sh
python3 scripts/render-review-html.py \
  --preflight <work_dir>/preflight.json \
  --draft <work_dir>/review-draft.json \
  --out "${TMPDIR:-/tmp}/mn-distill-review-$(date +%Y%m%d-%H%M%S).html" \
  [--revision 1]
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

随后在 macOS 上执行 `open <html_path>` 打开交互式评审页面。

## 4. 对话窗口极简输出格式

打开 HTML 后，对话中**不再**输出冗长的候选正文、覆盖表或 Q1–Q3 全文，仅输出如下紧凑摘要：

```markdown
已生成交互式三栏评审视图（v1）：[mn-distill-review-....html](file:///.../mn-distill-review-....html)

- **材料范围**：<scope>（<groupCount> 组来源卡）
- **候选分布**：共 <N> 张（QA <x> / Choice <y> / Cloze <z>）
- **前置预检**：<7 项全部通过。 / 存在 M 项阻塞：Q4 <标题>…（详见页面顶部与底部决策区）>

本轮没有写入卡片。请在浏览器中核对原文溯源与出题预览后：
- 直接回复 **“采用默认”** 按推荐方案校验写入；或
- 在页面勾选/编辑后点击 **「复制评审回复」**，将结果粘贴回本对话。
```

## 5. 评审回执智能分流规则

收到用户粘贴的 HTML 回执或文本回复后，按以下规则分流：

1. **直接批准（`采用默认`）**：
   - 使用推荐保留集与默认预检/阻塞处理方案生成最小 IR，运行 `ruby scripts/audit-candidates.rb --ir <cards.json>`，通过后执行 `write-atomic-cards.sh`。
2. **定稿直写（`## 评审回执（定稿，可直接校验写入）`）**：
   - 用户仅调整了保留/舍弃勾选、阻塞项选项，或直接在页面内亲自修改了卡片 `question` / `body` 终稿，且**没有任何 AI 改写/扩写/重新拆分要求**。
   - 主对话按回执中保留卡片的最新正文与阻塞项决议直接组装最小 IR，运行 `audit-candidates.rb`；机械校验通过后直接执行 `write-atomic-cards.sh`，无需再出第二版 HTML。若 `audit-candidates.rb` 报错，向用户指出具体格式问题或协助修正后确认。
3. **修订二审（`## 评审回执（需 AI 修订并重新生成 HTML）` 或用户在对话提出改写/增删意见）**：
   - 重新评估整组候选，更新 `review-draft.json`，使用 `--revision <N+1>` 重新运行 `render-review-html.py`，校验回执无误后再次 `open` 新版 HTML 请用户确认。
