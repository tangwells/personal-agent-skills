# MarginNote 原子卡输出契约

本契约只规定 MarginNote 输出形态，不改变 `cognitive-card-prompt.md` 的题型、数量、内容规则或评分原则。格式参照 `marginnote4app://note/4C3153DF-2627-4D5F-8833-F6F17B80F8C2` 的原子子卡。

## 最小 IR

模型只生成每张卡的最终正文（及可选闪卡正面问题）与必要的目标覆盖控制项，不填写标题、颜色、父节点或元数据评论等确定性字段：

```json
{
  "sourceNoteId": "来源摘录卡 ID",
  "reviewDeckId": "可选，目标复习卡组 ID；省略则按学习集同名唯一卡组解析",
  "skipReviewDeck": false,
  "inboxNoteId": "可选，目标 Inbox 节点 ID；省略则按「知识树 / inbox」唯一解析",
  "skipInbox": false,
  "markSourceOrange": true,
  "cards": [
    {
      "body": "含 **核心信息** 的完整陈述性命题（背面 / 脑图卡正文）",
      "question": "可选，自定义闪卡正面；正背面分离 QA 与 Choice 填写此项，Cloze / 单正文兼容卡省略",
      "imageNoteIds": ["可选，源卡示例图子笔记 noteId 列表"]
    }
  ]
}
```

- `sourceNoteId` 必须指向当前阅读摘录卡（支持传入 ID 或 `marginnote4app://note/<noteId>[/<topicId>]`，脚本自动清洗）。
- 正背面分离 QA：`"body"` 写入脑图卡背面（完整陈述性命题，含 `**核心信息**`），`"question"` 同步写入复习卡正面（独立提问句）。
- 正背面分离 Choice（默认）：`"question"` 同步写入复习卡正面（`Q: 题干（**B**）` + 空行 + `A.`–`D.` 四选项，保留粗体挖空提示，**严禁包含 `解析：`**）；`"body"` 写入脑图卡背面（含 `**核心信息**` 的完整陈述性命题，作为答案核对与知识树正文，不含 `Q:` 或 `A.–D.` 选项）。
- Cloze / 单正文兼容格式（单正文 QA、单正文 Choice）：仅填写 `"body"`，省略 `"question"`（或为 `null`）；其中单正文 Choice 保留 `Q:`、四个选项和 `解析：`。
- `imageNoteIds`（可选）：当源卡包含示例图子笔记（`preflight.json` 的 `excerptImages`）且有助于直观理解该原子卡时填入其 `noteid`（支持裸 ID 或 `marginnote4app://note/<id>`）。脚本会在同一原子 `edits` 请求中，将每条 `marginnote4app://note/<id>` 作为独立评论追加在父卡元数据评论**之前**（MarginNote 会将其内联渲染为图片并排在 `*Reference*` 上方）。
- 控制项默认值：`skipReviewDeck: false`、`skipInbox: false`、`markSourceOrange: true`（均为可选，按默认执行时可省略；当存在非空 `"question"` 时禁止设置 `skipReviewDeck: true`）。

## 确定性处理、全量入组、Inbox 挂载与转橙

本地脚本 `bash scripts/preflight-note.sh --note <noteId> [--note <noteId2> ...]` 负责只读预检；`bash scripts/write-atomic-cards.sh --ir <cards.json> [--deck-id <deckId>] [--skip-review-deck] [--inbox-note <noteId>] [--inbox-study-set <title>] [--inbox-title <title>] [--skip-inbox] [--skip-mark-orange]` 根据 `sourceNoteId` 解析以下字段并按序执行：

- 学习集 ID、学习集标题、来源文档、来源页与来源卡当前 `colorIndex`；
- 父卡中包含 `Reference / Section / Topic` 的元数据评论；
- 目标学习集的色板（校验 `colorIndex=1` 为 `#BEFFBE`；需转橙时校验 `colorIndex=8` 为 `#FF8000`）；
- 目标同名唯一复习卡组（优先级：`--deck-id` > IR `"reviewDeckId"` > `GET /decks` 同名唯一卡组）；
- 目标 Inbox 节点（优先级：`--inbox-note` > IR `"inboxNoteId"` > `GET /library/study-sets` 中唯一 `知识树` 下 `parent=null && title="inbox"` 顶层卡）。

以上只读预检与目标解析均在创建任何脑图卡之前完成；任一目标缺失或重复时立即报错退出，不半途写入。

### 1. 脑图卡创建

- 固定使用浅绿色：`colorIndex=1`、`fillIndex=1`，即当前默认色板的界面第 2 色。若色板已自定义且第 2 色不是默认 `#BEFFBE`，脚本停止写入并报告色板冲突。
- 父卡元数据评论原样复制到每张原子卡，保留空格、换行、标点和缺失项。找不到包含 `Reference` 的元数据评论时停止写入；脚本不自行生成 Reference、Section 或 Topic。
- 卡片标题最终为空字符串，完整正文只进入卡内正文；每张原子卡直接作为来源摘录卡的子节点，相对深度为 1，多张卡为直接兄弟，不创建包装节点或额外子卡。
- 当来源卡带文档页面锚点（`bookmd5` 与 `page` 非空）时，脚本走 `bundle` 导入链路（`createMode: "bundle"`）：bundle importer 先由 Markdown 标题生成临时标题，随后在同一原子 `edits` 请求中清空标题、按序追加 `imageNoteIds` 图片双链评论（若有），并在最末追加元数据评论。
- 当来源卡为无文档页码的纯脑图笔记（`page: null`、`hasExcerpt: false`，如 AI 知识简答卡）时，脚本自动切换为 `note_create` 链路（`createMode: "note_create"`）：先为当前学习集打版本点，再通过 `POST /notes/create` 批量创建空标题浅绿子卡（`colorIndex=1`、`fillIndex=1`），随后通过 `POST /notes/{id}/text`（`markdown: true`）开启正文 Markdown 渲染，并经 `POST /notes/{id}/comments` 按序追加图片双链评论（若有）与 `format: "markdown"` 的父卡元数据评论；其余 8 项验收、复习卡组同步、Inbox 挂载与来源卡转橙流程完全一致。

### 2. 复习卡组全量同步（默认全部卡片均入组）

- 除非显式传入 `--skip-review-deck` 或 IR `"skipReviewDeck": true`，否则在全部脑图卡创建并通过 8 项回读验收后，为目标复习卡组创建版本点（`POST /study-sets/{deckId}/snapshots`）并记录到 `snapshots`。
- 调用 `POST /decks/{deckId}/cards`（`confirm: true`）一次性同步**全部新建原子卡**：
  - 含非空 `question` 的卡片（正背面分离 QA / Choice）：传 `{sourceNoteId, question}`（`custom_text` 模式）；
  - 省略 `question` 的卡片（Cloze / 单正文兼容卡）：传 `{sourceNoteId}`（`automatic` 模式，保留原卡正面挖空/选项结构）。

### 3. Inbox 引用卡挂载（默认挂载至 `知识树 / inbox`）

- 除非显式传入 `--skip-inbox` 或 IR `"skipInbox": true`，否则在复习卡组同步验收后，为目标 Inbox 所属学习集创建版本点（`POST /study-sets/{inboxTopicId}/snapshots`）并记录到 `snapshots`，再拉取挂载前 Inbox 直接子卡集合。
- 调用 `POST /notes/copy`（`{noteIds:[...全部新建原子卡...], targetParentNoteId: inboxNoteId, mode:"reference", confirm:true}`）创建与源原子卡内容同步的引用卡，并校验响应 `persisted: true`。

### 4. 来源摘录卡转橙（`colorIndex: 0 -> 8`，严格最后执行）

- 仅当脑图卡、复习卡组与 Inbox 引用卡全部创建并通过回读验收后，才执行来源摘录卡颜色流转；除非显式传入 `--skip-mark-orange` 或 IR `"markSourceOrange": false`：
  - 若来源卡当前为浅黄色（`colorIndex == 0`），调用 `POST /notes/metadata`（`{noteIds:[sourceNoteId], patch:{colorIndex:8}, confirm:true}`）切换为橙色并校验 `persisted: true`；
  - 若来源卡已是橙色（`colorIndex == 8`），幂等跳过（`action: "already_orange"`）；
  - 若来源卡为其他颜色（非 `0` 且非 `8`），不覆盖原色，跳过并记录（`action: "skipped_non_yellow"`）。

## 校验、写入与验收

写入前运行 `ruby scripts/audit-candidates.rb --ir <cards.json>`，检查题型格式、正背面标签残留、公式语法、明显重复、选项结构及控制字段合法性（输出含 `deckSyncCount` 与 `frontSyncCount`）。

脚本按阶段写入并集中回读，回执包含四组验收结果：

- **脑图卡验收（`verification`）**：`found`、正文与 IR `body` 一致、`title` 为空、`colorIndex=1` 且 `fillIndex=1`、含唯一一份与父卡一致的元数据评论（无 `imageNoteIds` 时仅此 1 条评论；有 `imageNoteIds` 时另校验 `imagesAboveMetadata: true`，即全部图片评论均位于元数据评论之前）、在脑图中 `parent == sourceNoteId` 且 `depth == 1`、`childCount == 0`。
- **复习入组验收（`deckVerification`）**：回读 `GET /decks/{deckId}/cards` 与 `POST /notes/batch-get`（针对 `cardNoteId`），全量卡片校验 `inDeck`、`sourceAlive`、`frontFound`；`mode == "custom_text"` 时追加校验 `questionMatch`（去除末尾换行与 `{{`/`}}`/`**` 后一致）。
- **Inbox 引用卡 4 项验收（`inboxVerification`）**：拉取挂载后 Inbox 子树并计算新增直接子卡差集，结合 `POST /notes/batch-get` 为每张原子卡校验 `inInbox`（`parent == inboxNoteId && depth == 1`）、`isReference`、`sourceMatch` 及 `lightGreen`（`colorIndex == 1`）。
- **来源卡转橙验收（`sourceColorTransition`）**：当 `action == "marked_orange"` 时，通过 `POST /notes/batch-get` 回读确认 `metadata.colorIndex == 8`（`valid: true`）。

任一步骤失败即停止后续步骤（例如 Inbox 挂载失败绝不触发来源卡转橙），返回 `ok:false`、`failedStep`、已成功卡片、快照 ID 和错误详情。不要自动修复、回滚或重试写入。
