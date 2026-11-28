# Anki 导出路径的实测结论（2026-10-12）

## 大纲块问题

- 导出器（0.88 起）把 `<nav class="mn-outline">…</nav>` 写进**每条笔记的 `Back` 字段**，
  不是写在共享模板里。实测每张约 22 KB（2024 那批 53 个条目），占包体的绝大部分。
- `hierarchyDepth`（能力清单声明 none/first/recursive，只用于 deckId 来源）**三档实测产出的
  `cards.apkg` 逐字节相同**，对大纲不生效；传非法值会回 `422 ANKI_INVALID_INPUT`，
  说明参数被校验但不改变内容。属于 App 侧可疑缺陷，值得反馈厂商。
- 规避办法：导出后用 `<nav class="mn-outline".*?</nav>` 确定性地从 `notes.flds` 剥掉并重建 zip
  （`scripts/strip_outline.py`）；或改用外部模板（见下）。

## 外部 APKG 模板路径（可替代剥离）

流程：`POST /anki/uploads`（原始 apkg 字节）→ `template-inspect` 取 `template.json` →
导出时带 `templateId` + `model` + `fieldMap`。

实测（同一卡组，两种路径对比）：

| 项目 | 默认路径 | 外部模板 + 显式 fieldMap |
|---|---|---|
| 大纲 | 每张都有 | **0 张** |
| Front（含挖空交互） | — | 与默认路径**逐字节一致** |
| Back 平均长度（词典 50 张） | 20619 字符 | 298 字符 |
| 包体（词典 50 张） | 1.22 MB | 143 KB |
| 耗时（词典 50 张） | 4.4 s | 2.1 s |

要点与代价：

- 默认模型的 `Back` 是**组合内容**：答案 + `Reference/Section/Topic`（祖先/回源） + hashtag 块
  + 大纲。外部模板下每个目标字段只装**一个**语义字段，只映射 `Back←answer` 会只剩答案正文。
- 要保留引用块与标签，需要自己做一个模板 apkg：多字段（如 `Back←answer`、`Ref←parentLinks`、
  `Tags←tags`）+ 自定义卡模板把它们在背面拼起来（模板随上传的 apkg 一起带上）。
- 换模型会让 Anki 侧出现新的笔记类型；已导入的旧笔记是「更新」还是「新建」必须在 Anki 侧实测确认。
- `requestId` 必须是标准 UUID（带连字符）；用 `uuid4().hex` 会被判 `422`。

## 时间与稳定性

- 实测：50 张 ≈ 4 s；1975 张（2024）跑 780 s 仍未完成，随后任务消失/端口拒绝。
- 两次失败分别在约 13 分钟处：一次 `ANKI_JOB_NOT_FOUND`（App 会话重启），一次
  `Errno 61 Connection refused`（桥接端口消失）。任务只在 App 本次会话内有效。
- 因此**大卡组导出必须让 iPad 全程保持前台**，或改成分片导出 + 本地合并，
  亦或改用外部模板/IR 输入以减少包体。

## Anki 侧注意

- 重导入不会移动已有卡片：实测 100 条笔记重导入后「0 新增、0 移动、0 改期」，
  筛选卡组（如 `all in one`，条件 `is:new`/`is:due`）里的卡保持原位（`cards.odid` 仍是原卡组）。
- 若 Anki 本地版本比包里的 `mod` 更新，该笔记**不会被覆盖**；需要 `updateNoteFields`
  单独修补（只把残留大纲从 `Back` 里去掉，不动其它差异）。
- 去大纲只需删除 `<nav class="mn-outline">…</nav>`；`Reference/Section/Topic` 与 hashtag 块按需求保留。
