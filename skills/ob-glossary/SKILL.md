---
name: ob-glossary
description: 维护 Obsidian 领域与项目两级术语库（07_Resource/术语/）的单一写入源。作为底层受控词表（Vocabulary underneath），在直接定名、上游 OB 流程（闪念/假设/课题输出/主题思辨/阅读指引）遇到术语冲突或边界词、socratic-tutor 闭卷训练收尾、从现有文档收割候选词，或将项目术语晋升至领域级时调用。
argument-hint: "待定名/修订的术语（可注明领域/项目） | 从 [[文档]] 收割 | 晋升 <术语> 到 <领域ID> | 校验"
---

# Obsidian 领域与项目术语库

维护 `<vault>/07_Resource/术语/` 两级术语库（`areas/<领域ID>/GLOSSARY.md` 与 `projects/<项目ID>/GLOSSARY.md`）的**单一写入真身**，借鉴 `ask-matt` 的 **Vocabulary underneath** 定位：既支持随时显式调用，也支持上游 OB 技能在遇到术语冲突或边界词时即时内联拉起。

完整格式与三处同步细则见 [`references/glossary-spec.md`](references/glossary-spec.md)（执行写操作前务必先读取）。

## 通用纪律

- **单一写入源**：全库仅本 skill 写入 `07_Resource/术语/`（`GLOSSARY.md`、`GLOSSARY-MAP.md`）以及回填目标页的 `glossary:` / `tab: 术语库`。
- **严格「边界 / 消歧」门槛**：领域级与项目级一律仅收录三类词——① 命中 `_Avoid_` 词或与现存定义冲突；② 一词多义 / 易混称、必须选边定名；③ 当前领域或项目自创/特化的口径锚点。行业已有统一定义且无混称风险的教科书专业词、通用编程词与机制长解释一律**不入库**（机制与原理留给 `05_Study/` 与 MarginNote）。
- **提问方式（对齐 `/grilling`）**：凡需用户拍板的边界质询、归属判定或定名选边，按决策依赖逐个推进、**每次只问 1 题**，优先使用交互式选择题工具（如 `ask_question`；无该工具时退化为带推荐项的选项列表），推荐项置顶标注 `(Recommended)`。被上游内联拉起时克制聚焦，争取 **1–3 问** 收束并迅速回到主流程。
- **写入红线**：所有库内写入严格执行「先完整预览 → 等用户确认 → 写入 → 跑 `glossary_tool.py verify` 并回读校验」。
- **只读工具脚本**：查词、聚合两级词表与写后校验统一调用：
  ```sh
  python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py index
  python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py lookup --target "<Axx|Pxx|标签或名称>"
  python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py verify [--target "<Axx|Pxx>"]
  ```

## 上游联动与介入时机

- **OB 五技能（即时内联拉起）**：`ob-capture-spark`、`ob-hypothesis`、`ob-topic-output`、`ob-theme-review`、`ob-reading-guide` 在遇到满足上述严格准入门槛的冲突词、`_Avoid_` 词或新边界词时，直接暂停主流程并内联进入本 skill 模式 1；落盘校验完成后，**立即交还上下文回到原主流程继续**。
- **`socratic-tutor`（收尾集中拉起）**：闭卷训练中若暴露术语冲突、混称或新边界词，先用规范词温和纠偏并在心智清单中暂记，**不打断闭卷检索**；待当前子技能完成或本轮训练收尾时，再统一拉起本 skill 模式 1 确认落盘。

## 模式分发

| 用户或上游意图 | 进入模式 |
| --- | --- |
| 直接录入/辨析/修订术语，或由上游 OB 技能 / `socratic-tutor` 收尾拉起 | **模式 1：内联质询与增量录入 / 冲突修订** |
| 从某篇 `05_Study/`、`07_Resource/Personal/`（如 `4.3` 陌生术语）、`04_Project/` 或 `03_Area/` 批量提词 | **模式 2：指定文档批量收割** |
| 将 `projects/<Pxx>` 术语提升到 `areas/<Axx>`、合并去重或归档废弃词条 | **模式 3：跨层晋升与存量修订** |
| 仅检查术语库健康度、三处同步或禁用词碰撞 | **只读体检**（直接运行 `glossary_tool.py verify` 并汇报） |

---

## 模式 1：内联质询与增量录入 / 冲突修订

1. **定位目标与一键聚合词表**：
   - 定位当前 Obsidian vault（多 vault 时先问）；锁定目标 `03_Area/<ID>` 或 `04_Project/<ID>`。
   - 运行 `python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py lookup --target "<目标>"` 一次获取：当前两级有效词表（项目覆盖领域）、完整 `_Avoid_` 映射、以及同领域兄弟项目的只读参考词表（防跨项目重名/冲突）。
2. **准入门槛初筛**：
   - 对照「严格边界/消歧门槛」判断候选词是否真值得入库：
     - 若仅属行业通识词、通用编程词或需要长篇机制阐释的概念，说明理由并**直接跳过入库**（内联调用时立即回到主流程，不打扰用户）；
     - 若命中已有 `_Avoid_` 词、与现存定义冲突、存在易混称，或属专属口径锚点，继续第 3 步。
3. **边界质询（参考 `/domain-modeling` + `/grilling`）**：
   - 先用简短正文摆出冲突点、边界对照或候选定义，再**每次只问 1 题**逐项拍板：
     - 实际语义边界是什么（用具体边缘场景压力测试）？
     - 选定唯一规范术语，并将其余同义/易混词收入 `_Avoid_`；
     - 判定归属层级：跨同领域多项目通用 → `areas/<领域ID>`；仅单项目专属 → `projects/<项目ID>`。
4. **预览、写入与机械校验**：
   - 读取 [`references/glossary-spec.md`](references/glossary-spec.md)，给出精确 diff 预览（若为首次懒创建，**同一轮**展示三处同步预览：`GLOSSARY.md`、`GLOSSARY-MAP.md`、目标页 `glossary:` 及 `tab: 术语库` 真实嵌入）。
   - 用户确认后执行写入，刷新 `updated:` 为当日日期。
   - 运行 `python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py verify --target "<ID>"` 并回读修改文件，确认零报错。
   - **内联返回**：若由上游 OB 技能拉起，用一句话告知术语落盘结果，立即按最新规范词恢复原主流程。

**完成条件**：目标术语边界清晰无冲突，获批改动已落盘并通过 `glossary_tool.py verify` 与回读校验（若为内联调用则已无缝回到主流程）。

---

## 模式 2：指定文档批量收割

1. **只读读取来源文档与已有词表**：
   - 读取用户指定的 `05_Study/` 课题、`07_Resource/Personal/` 阅读指引（重点看 `4.3` 卡点队列与 `4.1/4.2` 清单）、`04_Project/` 或 `03_Area/` 文档；
   - 根据文档标签/归属运行 `glossary_tool.py lookup` 加载相关领域与项目的既有词表。
2. **严格过滤并输出候选短名单**：
   - 仅挑出满足「严格边界/消歧门槛」且尚未收录（或存在冲突/混称）的候选术语，**主动过滤教科书通识词**；
   - 用紧凑表格呈报候选短名单：候选词、文内出现语境、准入理由（冲突 / 易混称 / 专属口径）、建议归属层级（`area` / `project`）与 `_Avoid_` 草案。
3. **逐项拍板与落盘**：
   - 请用户先勾选取舍，再对需厘清边界的入选词按模式 1 逐题质询确认；
   - 汇总为一轮 diff 预览，确认后批量落盘并运行 `glossary_tool.py verify` 与回读校验。

**完成条件**：候选短名单已按严格门槛筛选，用户选定词条全部完成边界确认、落盘与 `verify` 零报错。

---

## 模式 3：跨层晋升与存量修订

适用于「项目术语升级为领域通用术语（`projects/<Pxx>` → `areas/<Axx>`）」、合并重复词、拆分过载词或归档退役术语库（`status: archived`）：

1. **盘点上下游与兄弟项目**：
   - 运行 `glossary_tool.py lookup --target "<Pxx>"` 与 `glossary_tool.py lookup --target "<Axx>"`，检查拟晋升术语是否与领域已有词或其他兄弟项目术语冲突。
2. **拍板两件事（每次 1 题）**：
   - 确认提升到 `areas/<Axx>/GLOSSARY.md` 后的通用口径（剥离单项目硬编码约束）与 `_Avoid_` 词；
   - 确认原 `projects/<Pxx>/GLOSSARY.md` 中该词条的去留：**删除以直接继承领域定义 `(Recommended)`**，还是**保留为项目专属特化覆盖**（在定义中注明相对领域定义的特化边界）。
3. **同步更新与校验**：
   - 一并预览 `areas/<Axx>/GLOSSARY.md`（若首次创建含三处同步）、`projects/<Pxx>/GLOSSARY.md` 与 `GLOSSARY-MAP.md`（更新 `## Relationships` 说明继承关系）；
   - 用户确认后写入，运行全量 `python3 ~/.gemini/config/skills/ob-glossary/scripts/glossary_tool.py verify` 并回读确认无冲突、无断链。

**完成条件**：跨层晋升/修订与 `GLOSSARY-MAP.md` 继承关系一致，原项目级去重/覆盖决策已落实，且全量 `verify` 零报错。
