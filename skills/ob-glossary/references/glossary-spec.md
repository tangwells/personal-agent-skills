# 领域与项目两级术语库规范

本规范是 Obsidian 库内 `07_Resource/术语/` 的**唯一权威规范**，由 `/ob-glossary` 独家执行写入与维护。

## 1. 目录结构与唯一数据源（SSOT）

两级术语库统一收口在 `<vault>/07_Resource/术语/`：

```text
07_Resource/术语/
├── GLOSSARY-MAP.md               # 多上下文总图（兼容 Matt /domain-modeling）
├── 术语库.base                   # Obsidian Base 视图（按 type == "glossary" 汇总）
├── areas/
│   └── <领域ID>/GLOSSARY.md      # 领域级术语库（懒创建）
└── projects/
    └── <项目ID>/GLOSSARY.md      # 项目级术语库（懒创建）
```

- **唯一数据源**：始终以 Obsidian 库内的 `GLOSSARY.md` 为准；外部代码仓若需配合 Matt skills 使用，可在代码仓 `docs/agents/domain.md` 中指明本文件路径或按需同步。
- **懒创建原则**：首次为某个领域或项目确定首个术语时再创建对应 `GLOSSARY.md`，不预建空文件。

## 2. 严格准入门槛（边界 / 消歧优先）

领域级（`areas/`）与项目级（`projects/`）统一执行**严格「边界/消歧」门槛**，防止术语库膨胀成百科词典：

仅当术语至少满足以下三条之一时才准入：
1. **冲突或禁用词纠偏**：命中现有 `_Avoid_` 词，或当前用法与已有 `GLOSSARY.md` 定义冲突，需要显式修订或统一口径；
2. **一词多义 / 易混称选边**：同一对象存在多种容易混淆的叫法（如「跨桌」混指跨桌接缝与跨桌传递，或「部门」在布局建模中与行政部门混淆），必须选定唯一规范词并将其余列入 `_Avoid_`；
3. **专属建模对象 / 口径锚点**：当前领域或项目自创、特化或反复依赖边界界定的核心对象。

明确**排除**（不写入 `GLOSSARY.md`）：
- 行业已有统一定义且无混称风险的教科书专业词或标准缩写；
- 通用编程概念与日常词汇；
- 完整机制原理、推导、实验结论或实现细节（机制综合归 `05_Study/`，已验证命题归 MarginNote）；
- 架构或不可逆决策记录（ADR 留给正式工程设计阶段，不在本术语库生成）。

## 3. 两级继承、覆盖与晋升规则

- **覆盖优先级**：同名术语以**项目级定义优先**（在项目语境下细化或特化领域定义）。
- **归属判断**：
  - 跨同领域多个项目通用的边界概念 → 写入 `areas/<领域ID>/GLOSSARY.md`；
  - 仅在单个项目语境下成立的专属概念 → 写入 `projects/<项目ID>/GLOSSARY.md`。
- **多领域与无领域兼容**：`areas/` 与 `projects/` 保持平级目录，继承关系通过 frontmatter `area` 字段（支持多值列表）与 `GLOSSARY-MAP.md` 的 `## Relationships` 表达。
- **项目 → 领域晋升**：当某项目级术语在多个项目或领域讨论中确认具有领域通用性时，上提至 `areas/<领域ID>/GLOSSARY.md`，同步更新 `GLOSSARY-MAP.md` 的 `## Relationships`；原项目级词条默认**删除以直接继承**，仅在项目语境下存在实质特化边界时保留覆盖并注明相对领域定义的特化点。

## 4. `GLOSSARY.md` 标准格式

正文严格对齐 Matt `GLOSSARY-FORMAT.md`，头部附最小 YAML frontmatter 供 `术语库.base` 与双链消费：

```markdown
---
type: glossary
level: project # area | project
target: "[[P26_3]]" # 或 "[[A08]]"
target_name: 装配线平衡到车间自动布局算法探究
area:
  - "[[A08]]" # 仅 project 级填写，支持多个领域；area 级省略
status: active # active | archived
updated: 2026-12-17
aliases:
  - "P26_3 术语库"
  - "装配线平衡到车间自动布局算法探究 术语库"
---
# {Context Name}

{一两句话说明该领域或项目语境的边界与存在目的。}

## Language

### {可选子分组标题，概念聚拢时使用}

**{规范术语}**:
{一两句话定义“它是什么”及适用边界，而非实现细节。}
_Avoid_: {同义词、旧称或易混淆禁用词，多项用顿号「、」分隔，必要时括号附易混说明}
```

### 写入纪律

- **明确立场**：同一概念有多个叫法时，选定一个规范术语，其余全部列入 `_Avoid_`；不得出现某词既是规范术语又被另一条列入 `_Avoid_` 的自相冲突。
- **保持纯术语表**：只写概念边界与 `_Avoid_` 词；不混入实现细节、规格设计、待办事项或项目进展。
- **刷新日期**：每次新增、修订或晋升术语时，将改动文件的 `updated:` 刷新为当日 `YYYY-MM-DD`。

## 5. 懒创建与三处同步写入清单

首次为某领域或项目确立首个术语时，将以下三处纳入**同一轮预览**，用户确认后一并写入，并运行 `glossary_tool.py verify` 与回读校验：

1. **创建术语文件**：写入 `07_Resource/术语/<areas|projects>/<ID>/GLOSSARY.md`。
2. **登记总图 `07_Resource/术语/GLOSSARY-MAP.md`**：
   - 在 `### Areas（领域）` 或 `### Projects（项目）` 下追加 `- [<ID> <名称>](./<areas|projects>/<ID>/GLOSSARY.md): <一句话语境说明>`；
   - 若为项目且挂有 `Area/*` 标签，在 `## Relationships` 追加或更新 `- **<领域ID> <领域名> → <项目ID> <项目名>**: ...` 说明继承或细化关系。
3. **回填目标文件（`03_Area/<ID>/<ID>.md`（兼容 `03_Area/<ID>.md`）或 `04_Project/<ID>.md`）**：
   - frontmatter 补写或更新 `glossary: "[[07_Resource/术语/<areas|projects>/<ID>/GLOSSARY|<ID> 术语库]]"`；
   - 若 `# 资料`（或 `# 领域资料`）存在 ````tabs```` 块，在 `tab: 术语库` 下写入**真实生效**的普通双链 `[[07_Resource/术语/<areas|projects>/<ID>/GLOSSARY|<ID> 术语库]]`（统一只用双链、不用 `![[...]]` 嵌入；若存在 `<!-- ... -->` 占位注释须替换为真实双链，不可只留在注释里；保留全部已有 tab 与内容；项目页若所属领域已有术语库，可在其下附领域术语库双链）；若原文件没有 ````tabs```` 块，则在 `# 资料` 下按现有约定新增双链，不破坏原结构。
   - 存量页面中已有的 `![[...]]` 嵌入仍被 `verify` 视为合规，不强制改写。
