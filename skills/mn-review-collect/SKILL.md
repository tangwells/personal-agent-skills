---
name: mn-review-collect
description: "先把 Obsidian mn-deck-jump 中 state=done 的完成卡（非终态 8/14）在 MarginNote 里转为深灰 14（同时保护已蒸馏的橙色 8 与已为深灰 14 的完成卡），再把浅绿卡归集到与学习集同名的复习卡组，把浅黄 0 / 黄 4 / 浅灰 13 / 紫 15 归集到共享「渐进学习」卡组，并默认把橙色 8 与深灰 14 完成态复习卡清出共享卡组。用于「完成卡转深灰」「按颜色归集复习卡」「浅绿卡按学习集分流」「清理橙色/深灰完成态卡」「整理渐进学习队列」；不用于修改 MarginNote 源码。"
disable-model-invocation: true
---

# MN 完成卡转深灰与分色归集

入口版本：9。每次会话先按 `mn-bridge` 规程连接并读取运行时 `/guide`，再执行本流程。

## 做什么

先处理完成卡，再做两条卡组归集通道：

| colorIndex | 颜色 | 去向 | 默认纳入 |
|---|---|---|---|
| 14 | 深灰 | Obsidian `state=done` 的完成卡目标色（章节/归档完成态）；与 `8` 同为已完成终态 | 默认扫描全部学习集转灰；源卡保留不覆盖，共享卡组里的深灰 14 复习卡默认清出（含手动改灰卡） |
| 8 | 橙 | `mn-distill` 蒸馏过的摘录卡终态；与 `14` 同为已完成终态 | 源卡保留不覆盖；共享卡组里的橙色复习卡默认清出 |
| 1 | 浅绿 | 该学习集的**同名复习卡组** | 除 `知识树`、`卡片盒` 外的学习集，含 `词典` |
| 0 | 浅黄 | 共享 `渐进学习` | 除 `知识树`、`卡片盒`、`词典` 外的学习集 |
| 4 | 黄 | 共享 `渐进学习` | 同上 |
| 13 | 浅灰 | 共享 `渐进学习` | 同上 |
| 15 | 紫 | 共享 `渐进学习` | 同上 |

**完成卡转深灰必须先于归集（终态双认 `{8, 14}`）。** 完成状态只认
`<vault>/.obsidian/plugins/mn-deck-jump/processing.json` 的
`items[sourceNoteId].state == "done"`；`processing` 状态不改色。只读 `seen.json`
不能判断完成状态。摘录卡转橙由 `mn-distill` 自动完成；本流程把 `8`（橙）与 `14`（深灰）均视为已完成终态，仅把既非 `8` 也非 `14` 的 `state=done` 卡片转为深灰 `14`。
共享卡组中的橙色 `8` 与深灰 `14` 完成态复习卡（含未记入 `processing.json` 的手动改灰卡）均默认清出；这只删除卡组侧的复习卡副本，不改也不删源卡。

脚本默认从 Obsidian 配置定位插件目录；多 vault 或非默认位置用 `--plugin-dir`。
完成卡扫描默认覆盖 MarginNote 当前可读的全部学习集，包括 `知识树`、`卡片盒`；
`--only` / `--exclude` 可显式缩小范围。找不到的完成卡会列入“作用域外/缺失”，不猜改。

浅绿卡分别进入各学习集同名卡组。同名卡组必须已存在且唯一；脚本不会自动创建，也不会猜用
同名近似卡组。同名卡组里来源卡已不是 `colorIndex 1` 的复习卡默认移出该卡组；只删卡组侧
`cardNoteId`，不改源卡。共享 `渐进学习` 不存在时才创建。可重复运行：补齐缺失项并清除非浅绿项，
不重置已有卡的进度。

Anki 导出是**可选**能力，默认不执行（见 `references/anki-export-notes.md` 里的成本结论）。

## 标准流程

```sh
# 0) 先读运行时规程（Bridge 要求），确认 /status authorized:true
#    注意：分开获取 /status、/capabilities、/guide，避免单次合并输出被截断
# 1) 预演：验证 processing / progress-ledger，模拟转深灰后的颜色，再统计两个归集通道；零写入
python3 ~/.gemini/config/skills/mn-review-collect/scripts/mn_review_collect.py --dry-run

# 2) 正式运行：前置检查 → 版本点 → 非终态完成卡转深灰 14 并回读 → 浅绿 → 共享卡组
#    橙色 8 与深灰 14 复习卡默认清出共享卡组；--confirm-remove-done 另用于清出其余未覆盖的已完成卡
python3 ~/.gemini/config/skills/mn-review-collect/scripts/mn_review_collect.py --only 2024

# 3) 集合级校验：done 卡均为终态 8/14；浅绿同名卡组缺 0、非浅绿 0；共享卡组与 0/4/13/15 并集相等
python3 ~/.gemini/config/skills/mn-review-collect/scripts/verify_collection.py
```

## 纪律

- **完成账本是改色前置门槛**：`progress-ledger.json` 必须满足 `version >= 1`、
  `groups` 是对象、存在 `migrationBaselineAt`。缺失或损坏时停止，先升级并打开
  `mn-deck-jump 0.9.0+` 完成一次同步；不能把“没有完成卡”当作事实。
- **深灰板逐集核对**：只在待转深灰的完成卡实际所在学习集读 `note-palette`，索引 14 必须是灰色族。
  这不是普通颜色偏好：对不上时即使加 `--force-colors` 也拒绝转深灰。
- **先预检再写入**：脚本先用“假定待转完成卡全为 c14”的颜色视图检查同名卡组和共享卡组；
  有阻断时连完成卡颜色都不写，避免改色后才发现无法归集。
- **逐学习集版本点**：实际改色前，为每个受影响学习集各打版本点并回读列表确认；
  任一失败都停止，尚不写颜色。
- **改色批量 ≤200**：使用 `POST /notes/metadata`
  `{noteIds, patch:{colorIndex:14}, confirm:true}`，每批都必须回读；
  全部目标回读为 c14 后才继续归集。已是 c8 或 c14 的完成卡跳过，操作幂等。
- **改色后重读**：完成卡改深灰并回读后，重新读取学习集树和共享卡组，再计算浅绿与
  0/4/13/15；不能沿用改色前的颜色缓存。
- **色板逐集现读**：脚本逐集读 `GET /study-sets/{id}/note-palette`，分别核对浅绿索引 1
  及共享索引 0/4/13/15 的实际 hex 与色族；对不上就跳过该集并报告，不硬编码显示颜色。
  确认色板后，才可用 `--force-colors` 按索引继续。
- **加卡按 50 张一批**（接口上限），接口本身幂等：同一源卡重复加入是「更新并重新到期」，
  不会建重复卡。
- **只加缺失项**：先读 `GET /decks/{id}/cards`，用 `sourceNoteId` 做差集，避免无谓地把
  已有卡重新排到「现在到期」。
- **浅绿必须按学习集分流**：`colorIndex 1` 只进入该学习集的同名卡组；有浅绿目标卡但同名卡组
  缺失、重复或只差空格/大小写时，在第一次写入前停止并报告。
- **浅绿卡组反向核对**：同名卡组里按 `sourceNoteId` 回查该学习集的当前颜色；非 `colorIndex 1`
  的复习卡默认移出。移除前逐卡组打版本点，并逐批做 `notes/delete` dry-run，确认不波及别的
  学习集后，只删卡组侧的 `cardNoteId`。移除后回读，必须“浅绿缺失 0、非浅绿 0”。
- **共享卡组保持单一**：只有 0/4/13/15 跨学习集进入 `渐进学习`（`--deck` 可改名）。
- 浅绿写入后必须回读确认缺 0，才继续处理共享卡组。
- **橙色 8 与深灰 14 完成态复习卡默认清出共享卡组**：归集完成后重新读共享卡组，以纳入学习集的当前
  `sourceNoteId -> colorIndex` 判定 `8`（橙）与 `14`（深灰，含未在 `processing.json` 内的手动改灰卡）。
  其中 `14` 必须逐集校验为灰色族且 `--force-colors` 不可绕过。打版本点、逐批做 `notes/delete` dry-run，
  确认不波及别的学习集后，只删共享卡组里的 `cardNoteId`，不碰源卡。预演只报告计划，零写入；
  确需保留时可分别加 `--keep-orange` / `--keep-dark-gray`。
- **其余已完成卡的清出需显式确认**：若配合 `--keep-orange` / `--keep-dark-gray` 或存在来自排除学习集的
  `state=done` 卡仍留在共享卡组，先报告警告；加 `--confirm-remove-done` 才会打版本点、做删除 dry-run、
  确认不波及别的学习集后，只删共享卡组里的复习卡 `cardNoteId`，不碰源卡。
- **写入需要 MarginNote Max**；`403 MAX_REQUIRED` 直接停下报告，不重试。
- `知识树`、`卡片盒` 默认不进入两条通道；`词典` 只参与浅绿通道。`--exclude` 对两条通道
  都追加排除。
- **一张目标卡都没有**：不建卡组、不导出。
- iPhone/iPad 上执行前提醒用户把 MarginNote 保持前台；iOS 会挂起后台 App 并掐断 socket。
- dry-run 必须零写入（脚本已保证：预演时不建卡组）。
- 共享卡组中的橙色 8 与深灰 14 会默认清理；其他非目标色的旧卡仍不会自动清理，只由
  `verify_collection.py` 报出来（`extraFromSets` / `foreign`）。

## 判定标准

`verify_collection.py` 对每个学习集报告：

- 完成卡：作用域内所有 `state=done` 源卡是否均已处于终态 `{8, 14}`，列出未达终态卡片；
- 浅绿：同名卡组内是否「缺 0、非浅绿 0」，并报告绑定状态与失效源卡；
- 共享色：`渐进学习` 与纳入集 0/4/13/15 并集是否「缺 0、多 0」；
- 共享卡组中的外来卡与失效源卡。

浅绿同名卡组只允许存在**来自同名学习集的浅绿（colorIndex 1）卡**，其他颜色或其他学习集的卡一律视为违规并默认清出；共享卡组要求颜色集合严格相等。
`deadSource`（源卡已删/隐藏）非 0 要如实告知用户。

临时只处理共享卡组时，可显式加 `--no-green-same-name`；默认不要关闭浅绿分流。
完成卡缺失于当前 MarginNote 可读范围时只列为“作用域外/缺失”，不代表应删除或猜改。

## 常用参数

```sh
--only 2024              # 缩小完成卡转深灰与归集范围，可重复
--exclude 某学习集        # 从完成卡转深灰与归集范围中追加排除
--plugin-dir <路径>       # 指定 processing / progress-ledger 所在目录
--deck 渐进学习           # 改共享卡组名
--keep-orange            # 本次例外：不把橙色 8 复习卡清出共享卡组
--keep-dark-gray         # 本次例外：不把深灰 14 复习卡清出共享卡组
--confirm-remove-done    # 允许清出共享卡组中未被默认 8/14 清理覆盖的已完成卡
--no-green-same-name     # 临时关闭浅绿同名卡组通道
--force-colors           # 跳过普通色板核对；不能绕过 c14 深灰校验
--verbose                # 输出全部已完成卡明细（默认省略 alreadyDone 行以精简输出）
--with-anki              # 可选 Anki 导出
```

## 失败处理

- `processing.json` 缺失、损坏或 `items` 不是对象：停止，不猜完成卡。
- `progress-ledger.json` 缺失、版本过低或结构损坏：停止，不改色、不归集。
- 任一受影响学习集的索引 14 不是灰色族：停止，不改色。
- 任一版本点未回读确认：停止，尚不写颜色。
- 元数据 patch 未返回 `persisted:true`，或转深灰后回读存在非 c14：按部分写入报告。
- 同名卡组缺失或重复：即使能转深灰也先停止，避免产生“完成卡已改色但归集失败”的半完成状态。
- 浅绿移除未确认不波及别的学习集，或移除后回读仍存在非浅绿卡：按部分写入报告，不继续猜测清理。
- 橙色 8 或深灰 14 目标集的实际色板不符（深灰 14 不可用 `--force-colors` 绕过）：停止，尚不清理共享卡组旧卡。
- `403 MAX_REQUIRED`：直接停下报告，不重试。

## 可选：Anki 导出

```sh
python3 ~/.gemini/config/skills/mn-review-collect/scripts/mn_review_collect.py --with-anki
```

会额外做：按 `渐进学习` 卡组导出 apkg → 剥离笔记 Back 里的 `<nav class="mn-outline">` 大纲块 → 导入 Anki。
动手前先读 `references/anki-export-notes.md`：这条路径有已知的时间和稳定性问题
（1975 张的导出曾超过 13 分钟并在 App 会话重启时丢失），并记录了外部模板的替代方案与实测数据。
