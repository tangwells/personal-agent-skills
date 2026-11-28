# 命题簇修订流程

本规程用于用户已经看过 inbox 审查报告，并明确授权去重、拆分、改写、补边界或
调整成员后的写操作。只读审查仍以 `SKILL.md` 的 inbox 准入流程为准。

## 完成条件

一次命题簇修订只有在以下条件全部满足后才算完成：

- 每个保留成员都有明确命题角色，主卡仍只有一个主真值判断；
- 新卡或改写卡保留原学习集的来源父卡和 `sourceAnchor`；
- 引用卡正文与源卡一致，父子结构可从知识树 tree 回读；
- 重复卡不再位于命题簇中；
- 所有失败、跳过和预览缓存差异都如实报告；
- 已为知识树和受影响的源学习集取得可恢复版本点。

## 1. 重新核对当前状态

执行前先重新读取 inbox 和源卡。用户可能在上次审查后已经移动、删除或改写卡片；
不得用旧报告中的 ID 和结构直接重放。

```sh
python3 scripts/mn_inbox_review.py --study-set 知识树
```

逐项核对：

- 主卡是否仍在 inbox，是否仍有唯一主命题；
- 计划保留、移出、拆分和新增的成员是否存在；
- 已有 `【审查建议】` 是否与报告一致；
- 用户是否已经处理某些项。已经消失的重复引用卡不重建、不补造评论；
- 源卡的 `reference.sourceNoteId`、`sourceAnchor.bookmd5/page` 是否仍完整。

状态与报告不一致时，先收窄或更新执行方案，再继续。

## 2. 打版本点

涉及源学习集改写或新增时，知识树与源学习集都要打点：

```text
POST /study-sets/{knowledge_tree_id}/snapshots
POST /study-sets/{source_topic_id}/snapshots
```

`created:false` 表示服务端因内容未变复用了既有版本点；仍要回读 snapshot
列表，确认 `snapshotId` 存在且 `restorable:true`。执行报告中记录两个 ID。

## 3. 处理各类成员

### 直接保留

主命题、条件、机制、有效后果和边界卡的正文已经合格时，不产生写操作。保留其
现有父子位置和卡片身份。

### 重复引用卡

先保留信息更完整、更能解释机制的那一张（`keptNoteId`）。若重复引用卡仍存在：

1. **优先安全删除知识树中的重复引用卡（保留源学习集源卡）**：须在 `audit_zettelkasten_plan.py` 中通过全部 4 项机械护栏——`isReference == true`、`childCount == 0`、`keptNoteId` 存在于 `知识树` 且 `keptNoteId != deleteNoteId`、先取得 `知识树` 有效版本点快照；
2. 经用户确认后执行 `POST /notes/delete`（不使用 `merge-branch`，不删除源学习集源卡）；
3. 回读确认该引用卡已从 `知识树` 移除，并在报告中如实转告响应的 `outcome`（`deleted` 或 `hidden`）及 `trashEnabled`。
4. **回退情形**（仅当该卡 `childCount > 0` 无法安全直删，或用户明确要求保留时）：原位写入/更新 `【审查建议】重复`（正文中引用的 `keptNoteId` 写成 `[说明](marginnote4app://note/{完整36位UUID})`），用 `POST /notes/move` 移回 inbox 根层，并回读确认它已离开命题簇。

重复引用卡已经在用户操作中消失时，直接记录“已由用户移出”，不再引用、重建或向源卡补写评论。

### 拆分多目标收益卡

只对用户已明确确认的卡片执行。源卡必须是叶子；若带子树，停止并重新设计。

推荐复用原卡身份并只新增另一命题：

1. 把原源卡改写为第一个独立命题；
2. 以原源卡为模板，在**同一来源父卡**下创建一个 `clone`；
3. 把 clone 改写为第二个独立命题；
4. 回读两张源卡：父卡一致、`sourceAnchor` 的 bookmd5/page 一致、正文已持久化；
5. 原引用卡应随源卡同步显示第一个命题；
6. 用 `mode:"reference"` 把新源卡引用到知识树命题簇根下；
7. 回读新引用卡的 `reference.sourceNoteId` 和正文。

批量创建源卡 clone：

```json
{
  "copies": [
    {
      "noteIds": ["要复制的叶源卡 id"],
      "targetParentNoteId": "同一源父卡 id",
      "mode": "clone"
    }
  ],
  "confirm": true
}
```

随后用 `POST /notes/{id}/text` 改写 clone。`expectedPrefix` 必须来自刚读取的
正文前 32 字；返回 409 时重新读取，不沿用旧前缀。

```json
{
  "text": "新的单命题正文",
  "expectedPrefix": "改写前正文前 32 字",
  "markdown": true,
  "confirm": true
}
```

创建知识树引用：

```json
{
  "noteIds": ["新源卡 id"],
  "targetParentNoteId": "命题簇主卡 id",
  "mode": "reference",
  "confirm": true
}
```

成功响应必须包含 `persisted:true`、新引用卡 noteid、正确的
`destinationTopicId`、`targetParentNoteId` 和 `contentSynchronized:true`。

### 补充来源支持的边界

原文已经提供边界或限制，但当前簇漏掉时，可以新增一张边界卡：

1. 优先从同一来源父卡下的相近卡片创建 `clone` 作为模板；
2. 将 clone 改写为“条件 → 风险/结果”的单一命题；
3. 回读来源父卡和 PDF 锚点；
4. 以 `mode:"reference"` 引用到命题簇根下；
5. 不创建脱离来源、只在知识树中存在的替代卡。

没有可靠的新卡创建路径、clone 失败或来源锚点丢失时，停止并报告；可以输出建议
措辞，由用户在原制卡流程中生成，但不能把普通本地卡伪装成来源卡。

### 范围或背景卡

“为什么该机制常见”一类内容若不属于主判断的机制，可以作为独立背景卡：

1. 将源卡改写为单一背景命题；
2. 保留该卡的 inbox 引用；
3. 用 `notes/move` 将其移到 inbox 根层，不再挂在主命题下；
4. 回读引用来源和正文。

若同一源父卡下已经存在内容准确的背景卡，优先引用现成卡，避免重复创建。

## 4. 写入顺序

1. 重新核对并冻结本轮计划；
2. 给知识树和源学习集打版本点并回读；
3. 先完成源卡改写和新增，避免引用侧先出现半完成结构；
4. 回读源卡正文、父卡和 PDF 锚点；
5. 再创建新的知识树引用；
6. 最后执行重复卡、背景卡和新引用卡的移动；
7. 回读 tree、`notes/batch-get` 和 `mn_inbox_review.py`；
8. 报告版本点、变更、跳过项和未解决项。

## 5. 回读与显示缓存

正文验收以 `POST /notes/batch-get` 的 `parts[index=0].text` 为准。知识树
`tree.preview` 是列表缓存，源卡改写后可能短暂保留旧预览。

出现以下组合时，不把缓存差异误报为写入失败：

- `tree.preview` 仍是旧文本；
- `batch-get` 正文已是新文本；
- `reference.sourceNoteId` 正确；
- `sourceAnchor.bookmd5/page` 正确。

报告中说明“正文已持久化，tree.preview 待界面刷新”。不要为了刷新预览而移动、
复制或重写卡片。

## 6. 停止条件

任一条件出现时停止后续写入并报告，不盲目重试：

- 计划中的源卡、主卡或父卡已经变化；
- clone 响应没有 `persisted:true` 或无法得到新卡 noteid；
- 新卡的来源父卡或 `sourceAnchor` 与预期不一致；
- 引用 copy 没有 `contentSynchronized:true`；
- `notes/{id}/text` 返回 409，表示 `expectedPrefix` 不匹配或有并发变化；
- 同一卡片出现多条 `【审查建议】`；
- 写后正文与源卡不同步；
- Bridge 返回 `403 MAX_REQUIRED`。
