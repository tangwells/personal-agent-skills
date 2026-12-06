# 领域与项目两级术语库规范

仅当闪念归属 `03_Area` 领域或 `04_Project` 项目时加载本规范。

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

## 2. 两级继承与归属规则

- **覆盖优先级**：同名术语以**项目级定义优先**（在项目语境下细化或特化领域定义）。
- **归属判断**：
  - 跨同领域多个项目通用的核心概念 → 写入 `areas/<领域ID>/GLOSSARY.md`；
  - 仅在单个项目语境下成立的专属概念 → 写入 `projects/<项目ID>/GLOSSARY.md`。
- **多领域与无领域兼容**：`areas/` 与 `projects/` 保持平级目录，继承关系通过 frontmatter `area` 字段（支持多值列表）与 `GLOSSARY-MAP.md` 的 `## Relationships` 表达。

## 3. `GLOSSARY.md` 标准格式

正文严格对齐 Matt `GLOSSARY-FORMAT.md`，头部附最小 YAML frontmatter 供 Base 与双链消费：

```markdown
---
type: glossary
level: project # area | project
target: "[[P26_1]]" # 或 "[[A06]]"
target_name: 装配线平衡算法开发
area:
  - "[[A06]]" # 仅 project 级填写，支持多个领域；area 级可省略或留空
status: active # active | archived
updated: 2026-11-29
aliases:
  - "P26_1 术语库"
  - "装配线平衡算法开发 术语库"
---
# {Context Name}

{一两句话说明该领域或项目语境的边界与存在目的。}

## Language

### {可选子分组标题，概念聚拢时使用}

**{规范术语}**:
{一两句话定义“它是什么”，而非“它做什么”。}
_Avoid_: {同义词、旧称或易混淆禁用词}
```

### 写入纪律

- **明确立场**：同一概念有多个叫法时，选定一个规范术语，其余全部列入 `_Avoid_`。
- **只收专属概念**：仅收录对该领域或项目有边界界定价值的术语；排除通用行业常识、通用编程概念或日常词汇。
- **保持纯术语表**：只写概念边界与 `_Avoid_` 词；不混入实现细节、规格设计、待办事项或项目进展。
- **不在此阶段建 ADR**：架构或重要不可逆决策留给正式设计阶段（`/domain-modeling` 或 `/grill-with-docs`），不在闪念捕获时生成 ADR。

## 4. 懒创建与三处同步写入清单

首次为某领域或项目确立首个术语时，将以下三处纳入同一轮预览，用户确认后一并写入并回读校验：

1. **创建术语文件**：写入 `07_Resource/术语/<areas|projects>/<ID>/GLOSSARY.md`。
2. **登记总图 `07_Resource/术语/GLOSSARY-MAP.md`**：
   - 在 `### Areas（领域）` 或 `### Projects（项目）` 下追加 `- [<ID> <名称>](./<areas|projects>/<ID>/GLOSSARY.md): <一句话语境说明>`；
   - 若为项目且挂有 `Area/*` 标签，在 `## Relationships` 追加 `- **<领域ID> <领域名> → <项目ID> <项目名>**: ...` 说明继承或细化关系。
3. **回填目标文件（`03_Area/<ID>/<ID>.md`（兼容 `03_Area/<ID>.md`）或 `04_Project/<ID>.md`）**：
   - frontmatter 补写或更新 `glossary: "[[07_Resource/术语/<areas|projects>/<ID>/GLOSSARY|<ID> 术语库]]"`；
   - 若 `# 资料`（或 `# 领域资料`）存在 ````tabs```` 块，在其中新增或更新 `tab: 术语库` 为 `![[07_Resource/术语/<areas|projects>/<ID>/GLOSSARY|<ID> 术语库]]`（保留全部已有 tab 与内容）；若原文件没有 ````tabs```` 块，则在 `# 资料` 下按现有约定新增嵌入预览或双链，不破坏原结构。
