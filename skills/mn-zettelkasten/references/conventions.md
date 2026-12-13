# 约定细节与协议契约

本文件按需提供角色定义、模板示例、关系校准、跨 topic 例外与 Bridge 0.93 写入契约；主流程与核心门槛见 [SKILL.md](../SKILL.md)。

## 1. 卡片角色与大纲组织

- **原子卡**：承载单一可独立复习的真值命题，默认无标题、无标签；可作叶子或父节点以形成局部阅读/步骤/比较支链（树边不表达语义关系）。
- **构件命题**：解释参数、变量、组成项或局部步骤的小命题；仅作为同一命题簇补充成员时可不单独满足完整密度，但自身必须准确无歧义。
- **topic hub / 子主题 hub / 概念入口卡**：“hub”是使用角色而非卡片类型（非引用卡 `isReference:false` 也不自动等于 topic hub）。概念卡与 topic 卡互为独立顶层根，彼此不互为父子。
- **跨 topic 复制例外**（以下 **6 条全部满足**且获逐卡确认时才用 `mode:"reference"` 复制，每次最多 1 次）：(1) 必须作另一 topic 直接导航成员；(2) 真实关系不足；(3) 源卡是叶子；(4) 源卡无本地 Markdown 关系评论；(5) 使用 `reference` 而非 `clone`；(6) 展示逐卡“源卡 → 目标父卡”方案并写后回读。
- **索引与 hub**：`#索引/<关键词>` 仅写非引用入口 hub，每关键词软上限 1～4 个，同义词在 hub 评论写“另见”。

## 2. 命题与关系校准示例

- **合格主命题**：`大量离群值会使 RMSE 放大少数极端误差，因此此时更宜考虑 MAE`（含对象、机制、条件与结论）。
- **不合格（留 inbox）**：`MAE 是平均绝对误差`（空泛术语释义）、`第一步：清洗数据`（裸操作无条件结果）、仅列成员名无判别标准的分类名单、不影响理论定位的纯人物归属、双独立主判断塞同一卡。
- **严禁写成 `支持 →` 的反例**：
  - 公式 → 系数映射（属组成 / 构件）；
  - 公式 → 使用该方法的前提（属实现依赖，非证据）；
  - 名称辨析 / 术语解释（无正面论证理由，仅属同 topic）；
  - 分类标准 → 直接推出的分类结果（优先用大纲层级，除非结论本身作为待论证观点）；
  - 同书、同页、同关键词邻近（不能构成支持或相关）。

## 3. 标准评论与报告模板

### 3.1 topic hub 主题契约

```markdown
**主题契约**

回答：本 topic 要解决什么问题？

必要方面：
- 定义与边界
- 核心结构
- 关键条件
- 典型误区

边界：哪些相邻问题不属于本 topic？
```

### 3.2 六类 Markdown 行内关系

一条评论只写一条关系，第一行固定为 `关系标签 箭头 [显示文本](marginnote4app://note/{36位UUID})`。其中 **`上下位 →` 与 `组成 →` 仅允许写在非引用顶层根卡片（概念卡 / topic 卡）评论中**，且目标卡也须为非引用顶层根卡片（由 `audit_zettelkasten_plan.py` 机械拦截）；`条件：` 与 `范围：` 必须写清比较对象、触发前提与覆盖边界，避免“相关条件下”等空泛短语：

```markdown
上下位 → [概念模型](marginnote4app://note/{target root noteid})
说明：可选，补充上位归类口径或区分维度
```

```markdown
组成 → [数据库管理系统; DBMS](marginnote4app://note/{target root noteid})
说明：可选，补充该构件在整体中的角色
```

```markdown
因果 → [RMSE 比 MAE 对异常值更敏感](marginnote4app://note/{target noteid})
条件：在回归任务中用 RMSE 与 MAE 评估同一预测目标，且误差含少量幅度显著的离群值；依据是平方误差与绝对误差权重差异。
范围：限于回归模型预测误差评估；不用于分类指标，也不表示任意离群值分布下 MAE 都更优。
```

```markdown
支持 → [增加练习频率有助于提高熟练度](marginnote4app://note/{target noteid})
依据：受控实验的延迟后测结果
范围：当前学习任务类型
```

```markdown
冲突/矛盾 ↔ [某命题（领域）](marginnote4app://note/{target noteid})
范围：两个命题不能同时为真
```

```markdown
冲突/反驳 → [某命题（领域）](marginnote4app://note/{target noteid})
依据：重复实验未能复现原效应
范围：实验条件与样本范围
```

```markdown
相关 ↔ [某概念（领域）](marginnote4app://note/{target noteid})
共同维度：都用于描述装配线的任务先后约束
```

关系去重唯一键：`源卡 noteid + 关系标签 + 目标卡 noteid + 适用范围`。

### 3.3 `【审查建议】` 评论（含可点击链接）

```text
【审查建议】待重构

问题：当前卡仅对比类别与数值，语义已由 [分类任务](marginnote4app://note/28E2AB47-E6B8-4C1B-9227-4DAB6ABCE34E) 与 [回归任务](marginnote4app://note/65D612FF-6014-4E3F-8DF1-F276FF8594C6) 覆盖。
建议：删除重复引用卡（或补入新区分条件后复审）。
来源：PDF p.25；已核对本页及 [源父摘录 D2F66E2F](marginnote4app://note/D2F66E2F-0000-0000-0000-000000000000)。
```

### 3.4 新卡判断四段输出模板（按需输出）

0. **Inbox 准入**：状态（`合格主命题` / `命题簇补充卡` / `待重构` / `材料不足` / `重复` / `暂缓`）。
1. **根节点落点**：主根节点（标题 + 8 位 noteid）+ 独立根类型 + 大纲层级 + 跨根说明。
2. **六类关系**：逐条列源卡、目标卡、类型、方向、理由/条件，标明载体（标题链接 / 官方单向链接 / 可写 Markdown 评论）。
3. **标题、学科标签与索引**：原子卡不加；非引用概念/topic 根从 [discipline-tags.md](discipline-tags.md) 选用受控三级学科标签；hub 入口按需加 `#索引/<关键词>`。
4. **原生操作限制**：明确自动可写项、需手建概念/单向链接/拖出顶层项与未验证项。

## 4. Bridge 0.93 写入契约与实测已知限制

- **版本点**：`POST /study-sets/{id}/snapshots` `{description}`（内容未变时服务端可能复用旧点返回 `created:false`，仍为有效回退基线）。
- **直接创建顶层非引用根（推荐，`createTopRoots`）**：`apply_zettelkasten_plan.py` 自动跳过虚拟文档（如 `虚拟文档-*`）与 `missing_file` 文档，选取首个本地可用的真实 `normal` 文档调用 `POST /bundles/prepare`（1 页空段）后，以纯 `# 标题\n[style: colorIndex=4|9]\n`（不含 `[excerpt:]`）调用 `POST /bundles/{bundleId}/submit` 且**省略 `targetParentNoteId`**，即可直接在脑图顶层（`parent: null, depth: 0`）生成干净的非引用根卡；随后立即调用 `POST /bundles/{bundleId}/discard` 清理临时包，再用 `POST /notes/hashtags` 打标、`POST /notes/move` 挂入原子卡。
- **克隆新建非引用根（旧式兜底，`cloneRoots`）**：使用 `POST /notes/copy`（`mode:"clone"`）从空白非引用模板卡克隆到已有父卡下；同批内若 `sourceNoteId + targetParentNoteId` 相同会触发 `duplicate_selection` 跳过，须逐条串行调用，且需手动拖至顶层。
- **改标题 / 正文**：`POST /notes/{id}/title` 与 `POST /notes/{id}/text` 均使用字段 `{text, expectedPrefix, confirm:true}`（无 `title` 字段；`expectedPrefix` 为当前值前 32 字）。
- **追加 / 改写 / 删除评论**：
  - 追加：`POST /notes/{id}/comments` `{text, format:"markdown", confirm:true}`；
  - 改写：`POST /notes/{id}/comments/{index}` `{text, expectedPrefix, confirm:true}`（**禁止传 `format`**，传了返回 HTTP 422）；
  - 删除：`POST /notes/{id}/comments/{index}/delete` `{expectedPrefix, confirm:true}`；
  - `index` 从 1 起算，每次改写前必须现读 `batch-get`。
- **移动卡片**：`POST /notes/move` `{moves:[{noteIds, targetParentNoteId}], confirm:true}`（≤50 卡/批）。`targetParentNoteId` 不可为 `null` 或 `""`（返回 422）；因此新建根在挂入子卡后若暂位于 `inbox` 下，需用户在 MN 拖拽至顶层；也不能调整兄弟顺序。
- **标签写入**：`POST /notes/hashtags` `{noteIds, operation:"add|remove|replace", hashtags:[…], confirm:true}`（≤200 卡，标签路径不得含空段或空格）。
- **删除卡片**：`POST /notes/delete` `{noteIds, confirm:true}`（≤50 卡/批）；仅删指定卡而不级联删脑图子卡；须核对响应 `deleted[].outcome`（`deleted` vs `hidden`）及 `trashEnabled`。
- **缓存与未验证项**：`tree.preview` 可能滞后于 `batch-get`；原生标题链接渲染与手动单向链接无法通过 Bridge 远端回读验证。

## 5. 确定性执行计划（JSON Schema）

`scripts/audit_zettelkasten_plan.py` 与 `scripts/apply_zettelkasten_plan.py` 接收如下结构的计划 JSON：

```json
{
  "studySet": "知识树",
  "sourceStudySets": ["2026"],
  "expectedInboxIds": ["..."],
  "keepUnchanged": ["..."],
  "createTopRoots": [
    {
      "alias": "$alias:root_ml",
      "title": "机器学习",
      "colorIndex": 4,
      "topicContract": "可选，仅 topic 卡填写"
    }
  ],
  "moves": [
    {"noteIds": ["..."], "targetParentNoteId": "$alias:root_ml"}
  ],
  "reviewComments": [
    {"noteId": "...", "action": "append|update|delete", "index": 2, "text": "..."}
  ],
  "relationComments": [
    {"sourceNoteId": "...", "text": "因果 → [文本](marginnote4app://note/...)\n条件：...\n范围：..."}
  ],
  "hashtagOps": [
    {"noteIds": ["..."], "operation": "add|remove|replace", "hashtags": ["#计算机科学技术/人工智能/人工智能理论"]}
  ],
  "deleteDuplicateRefs": [
    {"noteId": "...", "keptNoteId": "...", "reason": "..."}
  ]
}
```

> 注：
> - `$alias:<name>`（由 `createTopRoots` 定义）不仅可用于 `moves[].targetParentNoteId`、`hashtagOps[].noteIds`、`relationComments[].sourceNoteId`，还可直接写入 `relationComments[].text` 与 `reviewComments[].text` 的 `[显示文本](marginnote4app://note/$alias:<name>)` 链接中；`audit_zettelkasten_plan.py` 会校验别名存在性与顶层根身份，`apply_zettelkasten_plan.py` 会在创建顶层根后自动替换为真实 36 位 UUID 并完成回读验证（无需拆二阶段补写）。
> - `cloneRoots`（`alias`、`templateNoteId`、`tempParentNoteId`、`title`、`topicContract`）仅作旧式兜底；日常检索既有卡与候选父节点可用 `mn_locate.py --query <关键词> --index <work_dir>/moc-index.json`，确认摘要与回执可用 `mn_plan_summary.py` 确定性生成。
