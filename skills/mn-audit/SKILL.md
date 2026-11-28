---
name: mn-audit
description: 扫描 MarginNote 存量知识树的结构债与关系连通性，生成可视化 HTML 体检报告，并引导分批对齐、执行与规范沉淀。
disable-model-invocation: true
argument-hint: "目标学习集或待体检领域范围（默认：知识树非 inbox 范围）"
---

# MarginNote 存量知识树体检与重构

针对已落位的存量知识树做周期性架构体检与分批重构，定位深层嵌套、空占位壳、孤立根、标签漂移与弱关系，并以可视化报告驱动逐批治理。本 skill 不处理 `inbox` 增量准入（由 `mn-zettelkasten` 负责）。

## 单一事实源（按需读取，不另造规则）

- 运行时连接与写入规程：[../mn-bridge/SKILL.md](../mn-bridge/SKILL.md)
- 树结构、角色、颜色、六类关系与安全护栏：[../mn-zettelkasten/references/conventions.md](../mn-zettelkasten/references/conventions.md)
- 受控学科标签白名单（GB/T 13745-2009）：[../mn-zettelkasten/references/discipline-tags.md](../mn-zettelkasten/references/discipline-tags.md)
- 多命题卡拆分与命题簇修订规程：[../mn-zettelkasten/references/cluster-revision.md](../mn-zettelkasten/references/cluster-revision.md)
- 原子命题质量与正背面标准：[../mn-distill/references/cognitive-card-prompt.md](../mn-distill/references/cognitive-card-prompt.md)
- HTML 诊断报告与分级约定：[references/html-report.md](references/html-report.md)

## 1. Explore：定界与只读体检

先确定体检范围（YAGNI）：
- 若用户指定了领域、学科标签、或由 `ob-theme-review` 带回的结构缺口主题，优先聚焦该范围；
- 否则扫描整个 `知识树`（默认**绝对排除 `inbox` 子树**）。

通过 `mn-bridge` 验证连接后，调用 `mn-zettelkasten` 的只读索引脚本采集当前全库快照，再运行体检脚本生成量化报告与 HTML 视图（输出到可写目录或 `$TMPDIR`，不污染技能目录）：

```sh
python3 ../mn-zettelkasten/scripts/mn_moc_index.py --study-set 知识树 --out <work_dir>
python3 ../mn-zettelkasten/scripts/mn_relation_index.py --study-set 知识树 --out <work_dir>
python3 scripts/mn_audit_scan.py \
  --moc-json <work_dir>/moc-index.json \
  --rel-json <work_dir>/relations.json \
  --json-out <work_dir>/audit-report.json \
  --html-out "${TMPDIR:-/tmp}/mn-audit-$(date +%Y%m%d-%H%M%S).html"
```

扫描覆盖七项硬指标：
1. **树深与子脑图**：`depth > 3` 节点、`isSubMapRoot == true` 残留；
2. **嵌套与占位壳**：非顶层概念/课题卡、`未分类` 节点、无标题顶层根；
3. **元数据漂移**：非引用根缺受控学科标签或颜色不符（概念黄 4 / 课题深绿 9）；引用卡带 `#` 标签或普通语义标题；
4. **存量重复**：非 `inbox` 范围内同一 `sourceNoteId` 重复出现；
5. **疑似旧体卡**：正文命中问答体（`Q:`/`A:`/`问：`/`答：`）等需复审信号；
6. **关系网健康度**：`invalidComments`、`duplicateKeys`、`sameSourceWarnings`、裸 8 位 ID；
7. **图谱连通性**：按学科/领域汇总非空根关系覆盖率、孤立非空根与连通分量分布。

**完成条件**：`audit-report.json` 与自包含 HTML 报告已生成，所有指标与候选批次均有实测数据支撑，且全程零写入。

## 2. Present：呈审 HTML 报告并选批

在 macOS 上用 `open <html_path>` 打开报告，向用户返回报告绝对路径，并只给出精炼摘要：
- 当前全库健康总览（节点数、顶层根数、最大深度、合法关系数、非空根连通率、异常总数）；
- 按“旧债严重度与连通收益”排序的 1–3 个候选治理批次（标注 `Strong` / `Worth exploring` / `Speculative` 与 **Top recommendation**）。

**此阶段不输出逐卡改写或执行方案。** 呈现后直接询问用户：“先深入哪一个候选批次？”

**完成条件**：用户已选定本次要治理的单个批次或领域范围。

## 3. Grill & Execute：单批对齐、安全执行与规范沉淀

### 3.1 对齐红线与方案评审
- 针对选定批次，使用 `grilling` 逐项对齐分歧决策（如空骨架根保留策略、学科归属、旧问答体改写尺度、删重边界）。
- **硬红线**：绝不触碰 `inbox` 子树；绝不修改任何引用卡复习颜色；多命题卡不擅自拆卡（须逐卡确认后按 `cluster-revision.md` 执行）。
- 输出该批次的**只读整改方案**并等待用户明确确认。

### 3.2 算力分流
- 阶段 1–2 的只读采集、扫描与报告生成由主对话（Hydrogen / Neon 即可）完成。
- 阶段 3 若涉及**旧卡语义改写、命题簇重组或高信噪比跨根建边**，推荐 Carbon 级判断；主对话为轻量档时，将目标批次只读包与本规范路径通过 `invoke_subagent`（`TypeName: "research"`, `Model: "pro"`）委派起草方案，主对话收回后核对 100% 卡片覆盖与 36 位 UUID 准确再呈审。

### 3.3 安全执行与回读对账
- 方案获批后，**优先复用** `../mn-zettelkasten/scripts/audit_zettelkasten_plan.py` 与 `apply_zettelkasten_plan.py` 执行标准移动、评论、关系与安全删重（共享 4 条删重护栏与零裸 8 位 ID 拦截）。
- 若批次包含脚本未覆盖的扩展写入（如双侧改写源卡正文、清理历史标签），仍必须逐项满足同等门禁：
  1. 写前为 `知识树` 及**所有受影响源学习集**创建并校验 `restorable: true` 版本点；
  2. 执行前先跑程序化断言校验（UUID 存在性、颜色只读、`inbox` 零触碰、关系语法合法）；
  3. 写后重跑 `mn_moc_index.py`、`mn_relation_index.py`、`mn_audit_scan.py` 全库对账并记录执行回执，**并在每批写入 `知识树` 完成后自动刷新 `<vault>/.mn-snapshot/` 离线快照**：若通过 `apply_zettelkasten_plan.py --confirm` 执行，核对回执中的 `snapshotExport.ok == true`；若使用了 `apply_zettelkasten_plan.py` 之外的扩展写入（如双侧改写源卡正文或清理历史标签），在写后重索引完成时立即显式运行 `python3 ../mn-zettelkasten/scripts/mn_export_snapshot.py`。若本地存在 Obsidian vault，可顺手跑一次只读影响面检查（`python3 ../ob-topic-output/scripts/ob_mn_sync_check.py --moc-json <work_dir>/moc-index.json --rel-json <work_dir>/relations.json --roots <本批变动根UUID...>`），把重构造成的失效引用、新增生长及受影响 `04_Project` 项目附在回执末尾（绝不在本 skill 内写入 Obsidian）。
- 遇到新建顶层根时，优先使用 `apply_zettelkasten_plan.py` 的 `createTopRoots` 直接落于顶层；仅在拆出**已有**嵌套根（`notes/move` 不支持 `parent: null`）时，才在批次台账中记录临时中转根与待拖出清单。

### 3.4 侧效沉淀（保持规范与决策常青）
- 批次中新增了受控学科标签 → 经用户确认后同步更新 [../mn-zettelkasten/references/discipline-tags.md](../mn-zettelkasten/references/discipline-tags.md)。
- 用户以长期架构理由否决了某类告警（如保留空骨架根作为原生标题链接目标）→ 记录在追踪台账的“架构豁免”段落，后续体检显式跳过同类重复建议。

**完成条件**：选定批次已通过写后全库重索引验收，`<vault>/.mn-snapshot/` 离线快照已刷新并回执确认，版本点、执行回执、手建链接清单与规范变更均已落账。
