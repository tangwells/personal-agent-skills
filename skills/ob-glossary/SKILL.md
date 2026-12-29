---
name: ob-glossary
description: 维护 Obsidian 领域与项目两级术语库（07_Resource/术语/）的单一写入源。作为底层受控词表（Vocabulary underneath），在直接定名、上游 OB 流程（闪念/假设/课题输出/主题思辨/阅读指引）遇到术语冲突或边界词、socratic-tutor 闭卷训练收尾、从现有文档收割候选词，或将项目术语晋升至领域级时调用。
argument-hint: "待定名/修订的术语（可注明领域/项目） | 从 [[文档]] 收割 | 晋升 <术语> 到 <领域ID> | 校验"
---

# Obsidian 领域与项目术语库

## 定位与边界

- **职责**：维护 `<vault>/07_Resource/术语/` 两级术语库（`areas/<领域ID>/GLOSSARY.md` 与 `projects/<项目ID>/GLOSSARY.md`）的**单一写入真身**（Vocabulary underneath），支持显式定名、批量收割、跨层晋升与上游内联拉起。
- **双层术语分工**：领域通用规范词及其标准概念定义归 MN `知识树` 承载（AI 维护的成文前整理台 + 1 跳神经复习底座，本 skill 只读引用其定义，不重复落盘）；个人知识库 `07_Resource/术语/` 仅收个人/项目场景边界词、偏俗语与易混称，并作为其唯一写入真身。
- **写权边界**：仅允许写入 `07_Resource/术语/`（`GLOSSARY.md`、`GLOSSARY-MAP.md`）以及回填 `03_Area/`、`04_Project/` 目标页的 `glossary:` 字段与 `tab: 术语库` 双链；不写入 `05_Study/`、`06_日志/`、`08_假设/` 或 MarginNote。
- **外部规范指针**：
  - 格式规范、懒创建与三处同步细则（执行写操作前务必先读取）→ `~/.gemini/config/skills/ob-glossary/references/glossary-spec.md`
  - 跨网阶段边界与 `socratic-tutor` 收尾统一拉起契约 → `~/.gemini/config/skills/ask-knowledge/references/shared-protocols.md`（§1、§3、§4.1）
- **只读工具脚本**（查词、聚合两级词表与写后校验）：
  ```sh
  python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py index
  python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py lookup --target "<Axx|Pxx|标签或名称>"
  python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py verify [--target "<Axx|Pxx>"]
  ```

## 主流程

按用户或上游意图分流进入对应模式：

| 意图 | 进入模式 |
| --- | --- |
| 直接录入/辨析/修订术语，或由上游 OB 技能 / `socratic-tutor` 收尾拉起 | **模式 1：内联质询与增量录入 / 冲突修订** |
| 从 `05_Study/`、`07_Resource/Personal/`（如 `4.3`）、`04_Project/` 或 `03_Area/` 批量提词 | **模式 2：指定文档批量收割** |
| 将 `projects/<Pxx>` 术语晋升至 `areas/<Axx>`、合并去重或归档退役词库 | **模式 3：跨层晋升与存量修订** |
| 仅检查术语库健康度、三处同步或禁用词碰撞 | **只读体检**（运行 `python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py verify` 并汇报） |

### 模式 1：内联质询与增量录入 / 冲突修订

1. **定位目标与聚合词表**：定位当前 Obsidian vault（多 vault 时先问），锁定目标 `03_Area/<ID>` 或 `04_Project/<ID>`，运行 `python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py lookup --target "<目标>"` 一次获取两级有效词表（项目覆盖领域）、完整 `_Avoid_` 映射及同领域兄弟项目只读参考。
2. **准入门槛初筛**：对照下方「严格边界/消歧门槛」判断候选词——若仅属行业通识词、通用编程词或需长篇机制阐释的概念，说明理由并直接跳过入库（内联调用时立即回到原主流程）；命中 `_Avoid_`、定义冲突、易混称或专属口径锚点时进入第 3 步。
3. **边界质询（参考 `/domain-modeling` + `/grilling`）**：先用简短正文摆出冲突点、边界对照或候选定义，再逐题拍板三件事——① 边缘场景下的实际语义边界；② 唯一规范术语与归入 `_Avoid_` 的混称；③ 归属层级（同领域跨项目通用 → `areas/<领域ID>`；单项目专属 → `projects/<项目ID>`）。
4. **预览、写入与校验**：读取 `~/.gemini/config/skills/ob-glossary/references/glossary-spec.md`，展示精确 diff 预览（首次懒创建在同一轮展示 `GLOSSARY.md`、`GLOSSARY-MAP.md` 与目标页挂接三处同步预览）；获确认后写入并刷新 `updated:`，运行 `python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py verify --target "<ID>"` 并回读修改文件确认零报错。

**完成判据**：目标术语边界清晰无冲突，获批改动已落盘且 `verify` 与回读均零报错。

### 模式 2：指定文档批量收割

1. **只读读取来源与既有词表**：读取目标文档（`05_Study/`、`07_Resource/Personal/` 重点看 `4.3` 与 `4.1/4.2`、`04_Project/` 或 `03_Area/`），按标签/归属运行 `python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py lookup --target "<目标>"` 加载既有两级词表。
2. **过滤并呈报候选短名单**：仅保留满足严格边界/消歧门槛且尚未收录或存在冲突的候选词（主动过滤教科书通识词），以紧凑表格呈报候选词、文内语境、准入理由、建议层级与 `_Avoid_` 草案。
3. **逐项拍板与批量落盘**：请用户先勾选取舍，对需厘清边界的入选词按模式 1 逐题确认；汇总为一轮 diff 预览，确认后落盘并运行 `python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py verify` 与回读校验。

**完成判据**：候选短名单已按严格门槛过滤，用户选定词条全部完成边界确认、落盘与 `verify` 零报错。

### 模式 3：跨层晋升与存量修订

适用于 `projects/<Pxx>` → `areas/<Axx>` 跨层晋升、合并重复词、拆分过载词或归档退役词库（`status: archived`）：

1. **盘点上下游与兄弟项目**：分别运行 `python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py lookup --target "<Pxx>"` 与 `python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py lookup --target "<Axx>"`，核查拟晋升术语与领域/兄弟项目词表有无冲突。
2. **逐题拍板两项决策**：① 确认升级到 `areas/<Axx>/GLOSSARY.md` 后的通用口径（剥离单项目硬编码约束）与 `_Avoid_`；② 确认原 `projects/<Pxx>/GLOSSARY.md` 词条去留——**删除以继承领域定义 `(Recommended)`**，或保留为项目专属特化覆盖（注明特化边界）。
3. **同步更新与全量校验**：一并预览 `areas/<Axx>/GLOSSARY.md`（首次含三处同步）、`projects/<Pxx>/GLOSSARY.md` 与 `GLOSSARY-MAP.md`（更新 `## Relationships` 继承说明）；确认后写入并运行全量 `python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py verify` 与回读确认无冲突、无断链。

**完成判据**：跨层晋升/修订与 `GLOSSARY-MAP.md` 继承关系一致，原项目级去重/覆盖决策已落实，且全量 `verify` 零报错。

## 专属护栏

- **严格「边界 / 消歧」门槛**：领域级与项目级一律仅收录三类词——① 命中 `_Avoid_` 词或与现存定义冲突；② 一词多义/易混称、必须选边定名；③ 当前领域或项目自创/特化的口径锚点。教科书专业词、通用编程词与机制长解释不入库（机制与原理归 `05_Study/` 与 MarginNote）；已在 MN `知识树` 定名的领域通用规范词不入库，仅只读引用其标准定义。
- **单题推进纪律（对齐 `/grilling`）**：凡需用户拍板的边界质询、归属判定或定名选边，按决策依赖**每次只问 1 题**，优先使用交互式选择题工具（如 `ask_question`；无则退化为带推荐项的选项列表），推荐项置顶标注 `(Recommended)`；被上游内联拉起时争取 **1–3 问**收束。
- **预览确认与写后验证**：所有库内写入严格执行「先完整预览 → 等用户确认 → 写入 → 运行 `python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py verify` 并回读校验」。

## 交接

- **上游 OB 五技能内联返回**（`ob-capture-spark`、`ob-hypothesis`、`ob-topic-output`、`ob-theme-review`、`ob-reading-guide`；会话策略：`Continue`）：模式 1 落盘校验完成后，用一句话回报最新规范词与写入路径，立即交还上下文恢复原主流程。
- **`socratic-tutor` 收尾联动**（会话策略：`Continue`；触发时机与暂记规则见 `shared-protocols.md` §4.1）：在训练/子技能收尾阶段承接暂记术语并按模式 1 落盘，完成后交还结果。
- **独立显式调用**：交付落盘路径与 `verify` 零错结论后即停止，不越界改动其他目录。
