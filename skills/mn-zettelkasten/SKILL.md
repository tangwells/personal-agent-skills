---
name: mn-zettelkasten
description: "在 MarginNote 知识树中审核 inbox 闪卡的命题性与知识密度，组织可折叠命题簇，定位概念卡/topic 卡落点，并建立六类语义关系、受控 GB/T 13745-2009 三级学科标签与重复引用卡安全清理。用于 inbox 准入、新卡定位、topic 组装、六类关系判断、关系体检和入口维护；不用于改 MarginNote 源码或擅自拆分存量卡。"
disable-model-invocation: true
---

# MN 原子卡与 topic 关系网

入口版本：6。完整模板、校准示例与 Bridge 0.93 协议细则按需读取：
- 角色、模板、关系校验、Bridge 0.93 契约与执行计划 JSON Schema：[references/conventions.md](references/conventions.md)
- 受控学科标签白名单（GB/T 13745-2009 原生三级）：[references/discipline-tags.md](references/discipline-tags.md)
- 命题簇修订规程：[references/cluster-revision.md](references/cluster-revision.md)
- 上游制卡规范（单一事实源）：[../mn-distill/references/cognitive-card-prompt.md](../mn-distill/references/cognitive-card-prompt.md)

## 核心模型

- **原子卡**：承载单一可独立判断真假的命题，默认**不带标题与标签**；可作为叶子或构成阅读/复习支链。纯同义词、简称对照、孤立术语释义、缺边界条件或裸步骤均不合格。
- **命题簇**：准入与阅读分组（不是新卡片类型，也不是第七类关系）。唯一簇根承载主真值判断，成员卡补充条件、机制、参数、构件或边界；成员自身须保持准确、可单独复习，不得借簇根“搭便车”。
- **独立根节点**：**概念卡**与 **topic 卡** 各自拥有独立原子子树，**互不嵌套**。唯有 knowledge-tree 内的非引用概念卡与 topic 卡可使用标题与标签；同名概念通过受控学科标签消歧，仍无法唯一确定时不猜链接。
- **大纲与树边**：脑图/大纲父子边与兄弟顺序只服务于阅读与折叠浏览，**不表达**任何语义关系。
- **六类关系与固定载体**（全部采用源卡 Markdown 行内评论，禁止给目标卡补反向评论；反向浏览由 `mn_relation_index.py` 派生）：

  | 关系 | 语义方向 | 载体与写入位置 |
  | --- | --- | --- |
  | 上下位 | 下位概念/topic `is_a` 上位概念/topic | **非引用顶层根卡** Markdown 行内评论（`上下位 →`；源/目标均须为概念卡或 topic 卡） |
  | 组成 | 整体 `has_part` 部分（整体 → 部分） | **非引用顶层根卡** Markdown 行内评论（`组成 →`；源/目标均须为概念卡或 topic 卡） |
  | 因果 | 原因 / 条件 → 结果 | 源卡 Markdown 行内评论（`因果 →`） |
  | 支持 | 证据 / 论证理由 → 可独立判断的观点 | 源卡 Markdown 行内评论（`支持 →`） |
  | 冲突 | 矛盾对称；反驳依据 → 被反驳命题 | 源卡 Markdown 行内评论（`冲突/矛盾 ↔` / `冲突/反驳 →`） |
  | 相关 | 对称（必须写明 `共同维度：`） | 源卡 Markdown 行内评论（`相关 ↔`） |

## 准入与关系门槛

1. **双层准入**：(a) 卡级真实、无歧义、语境可独立判定；(b) 簇级存在有辨识力的主真值判断（含明确对象、具体谓词与不可或缺的限定边界）。手工父子结构优先；平铺卡先出拟建方案，确认后才移动。
2. **支持关系严格三条件**（缺一不可）：(1) 目标是可真假判定的观点（非概念定义/公式/步骤）；(2) 源卡提供证据或论证理由（非构件/执行前提/术语解释）；(3) 移除源卡后目标可接受度实质下降。详见 [references/conventions.md](references/conventions.md)。

## 会话流程与按需回溯

1. **轻量连接探针**：运行一次探针校验 Bridge 连接、`/guide` 版本与本技能必需写路由（结果仅 ~12 行，避免将全量 `guide.md` 与 `capabilities.json` 塞入主对话；仅当 `guideMatchesExpected: false` 或 `missingRequiredRoutes` 非空时才读取 `<work_dir>/guide.md`）：
   ```sh
   python3 ~/.gemini/config/skills/mn-zettelkasten/scripts/mn_prepare_review_pack.py probe --out <work_dir>
   ```
2. **实时只读盘点与紧凑打包**：采集实时索引后，先按来源分组列批次，再为所选批次生成单份去重紧凑输入包 `<work_dir>/review-pack.md`（去重正文、`sourceParents`、`sourceSections` 覆盖核对及同文档/关键词预匹配的存量根与关系）：
   ```sh
   python3 ~/.gemini/config/skills/mn-zettelkasten/scripts/mn_inbox_review.py --study-set 知识树 --out <work_dir>
   python3 ~/.gemini/config/skills/mn-zettelkasten/scripts/mn_moc_index.py --study-set 知识树 --out <work_dir>
   python3 ~/.gemini/config/skills/mn-zettelkasten/scripts/mn_relation_index.py --study-set 知识树 --out <work_dir>
   python3 ~/.gemini/config/skills/mn-zettelkasten/scripts/mn_prepare_review_pack.py list-batches --work-dir <work_dir> --resolve-titles
   python3 ~/.gemini/config/skills/mn-zettelkasten/scripts/mn_prepare_review_pack.py build-pack --work-dir <work_dir> --book-md5 <8位前缀> --only-unreviewed --resolve-titles --out <work_dir>/review-pack.md
   ```
   按关键词补充查存量与候选父节点可用：`python3 ~/.gemini/config/skills/mn-zettelkasten/scripts/mn_locate.py --query <关键词> --index <work_dir>/moc-index.json`。
3. **三级渐进回溯（默认零 PDF 预取）**：
   1. 优先依据 `review-pack.md` 中的「卡片精简正文 + 去重 `sourceParents` 完整正文与 OCR + 预匹配存量根」判定；
   2. 若第 1 层仍无法自证（弱卡、悬空指代、需区分 `待重构` 与 `材料不足` 或疑似过度转述），**先查** `review-pack.md` 第 4 节 `sourceSections` 未读兄弟摘录清单，按需用 `mn_traceback.py` 补读邻接兄弟摘录卡完整 `parts`（含评论与 `ocrText`）：
      ```sh
      python3 ~/.gemini/config/skills/mn-zettelkasten/scripts/mn_traceback.py siblings --note-ids <UUID...> --out <work_dir>/siblings.json
      ```
   3. 仅当兄弟摘录卡仍缺少原文依据时，才按 `sourceAnchor.bookmd5 + sourceAnchor.page` 调用 `mn_traceback.py` 补读锚点页及同 `Section` 内有界邻页（最多 5 页，始终用 PDF 物理页序）：
      ```sh
      python3 ~/.gemini/config/skills/mn-zettelkasten/scripts/mn_traceback.py pages --range <bookmd5>:<start>-<end> --out <work_dir>/pdf-pages.json
      ```

## Inbox 审查与执行八步

1. 读取 `<work_dir>/review-pack.md`（已区分手工命题簇与平铺候选、附精确 `expectedInboxIds` 与存量预匹配上下文）。
2. 对已有簇维持实际结构；对平铺卡提出拟建主卡、成员与目标根。
3. 仅对触发疑难条件的卡片按「兄弟摘录卡 → 有界 PDF」顺序按需补读。
4. **生成草案 JSON 并输出根变更聚焦确认摘要**（**第 1～4 步绝对只读**；不写评论、不移动、不删卡）：先离线跑 `audit_zettelkasten_plan.py --offline-dir <work_dir>` 校验草案 JSON，再用确定性摘要脚本生成精简确认表呈现给用户（聚焦**新增顶层根节点**、**有新卡加入的旧根节点**、留置/删重异常项与关系计数；完整逐卡明细保留在 `<plan.json>` 按需查阅），等待用户整体确认：
   ```sh
   python3 ~/.gemini/config/skills/mn-zettelkasten/scripts/audit_zettelkasten_plan.py --plan <plan.json> --offline-dir <work_dir>
   python3 ~/.gemini/config/skills/mn-zettelkasten/scripts/mn_plan_summary.py --plan <plan.json> --moc-json <work_dir>/moc-index.json
   ```
5. **联机机械校验与一阶段执行**：用户确认后，运行联机校验（`relationComments[].text` 与 `reviewComments[].text` 均原生支持 `marginnote4app://note/$alias:...` 链接，执行时自动替换为新建根真实 36 位 UUID，无需拆二阶段）：
   ```sh
   python3 ~/.gemini/config/skills/mn-zettelkasten/scripts/audit_zettelkasten_plan.py --plan <plan.json> --study-set 知识树
   ```
   校验通过（`ok: true`）后执行（脚本自动先打 `知识树` 与受影响源集版本点、经 `createTopRoots` 直接在顶层创建新根卡、分批 `≤50` 移动、解析 `$alias:` 链接并写评论/关系/标签、安全删除重复引用卡并逐项回读）：
   ```sh
   python3 ~/.gemini/config/skills/mn-zettelkasten/scripts/apply_zettelkasten_plan.py --plan <plan.json> --study-set 知识树 --confirm --receipt-out <work_dir>/receipt.json
   ```
6. 写后重新运行 `mn_inbox_review.py`、`mn_moc_index.py`、`mn_relation_index.py`（输出至 `<work_dir>/post`）对账（知识树严格以 MarginNote 实时数据为准，不生成离线快照）。若有卡片落位或关系变动且本地存在 Obsidian vault，顺手执行只读影响面检查（绝不在本 skill 内写入 Obsidian）：
   ```sh
   python3 ~/.gemini/config/skills/ob-topic-output/scripts/ob_mn_sync_check.py --moc-json <work_dir>/post/moc-index.json --rel-json <work_dir>/post/relations.json --roots <本次变动顶层根UUID...>
   ```
   随后生成精简写后回执（默认**不再**生成交互式 HTML 评审图谱；仅当用户显式要求时才调用 `mn_render_review_graph.py`）：
   ```sh
   python3 ~/.gemini/config/skills/mn-zettelkasten/scripts/mn_plan_summary.py --plan <plan.json> --moc-json <work_dir>/moc-index.json --receipt <work_dir>/receipt.json
   ```
7. 向用户汇报**精简根变更回执**（新增顶层根、有新卡加入的旧根、留置/删重与关系计数、版本点 ID 及未验证项）；若执行了影响面检查，末尾附精简「Obsidian 影响面（只读）」摘要（P0/P1 课题、未绑定候选、受影响 `04_Project` 项目及 P2 静默储备）。

### 算力分流（高质省 Token 协议）

准入、命题簇与六类关系保持 Gemini 4 Pro/Carbon 级判断质量。若主对话运行在 Hydrogen / Neon / Flash 档位且执行第 4 步审查方案或“新卡判断”，先由主对话完成探针、只读盘点与 `mn_prepare_review_pack.py build-pack` 紧凑打包，再通过 `invoke_subagent`（`TypeName: "research"`, `Model: "pro"`）委派审查，并严格遵守以下降本契约：
- **最小输入集**：仅向子代理提供 `<work_dir>/review-pack.md`、`<work_dir>/moc-roots.md` 以及 `SKILL.md` / `references/conventions.md` / `references/discipline-tags.md`；**禁止**子代理读取 `scripts/*.py` 源码、全量 `moc-index.md`、原始全量 `inbox-review.json`、`guide.md` 或 `capabilities.json`（仅当 `review-pack.md` 预匹配根不足时，再按需用 `mn_locate.py` 定点查词）。
- **单份 JSON 交付（禁写长散文与重复自检）**：子代理无需输出逐卡中文长文报告，也无需在命令中反复内联拼装 JSON 跑离线审计；疑难卡先返回回溯清单（兄弟摘录 UUID 优先，其次有界 PDF 页段）由主对话经 `mn_traceback.py` 补读回传；审毕后**仅返回单份紧凑执行计划 JSON**（及可选 ≤5 行关键取舍备注）。
- **主对话统一机械审计与排版**：主对话提取 JSON 写入 `<work_dir>/plan.json`，跑一次 `audit_zettelkasten_plan.py --offline-dir <work_dir>`（仅当有报错时将报错行回传子代理定点修补），通过后用 `mn_plan_summary.py` 输出聚焦根变更的只读确认摘要。

## 审查评论、安全删重与受控标签

### `【审查建议】` 评论规范
- 逻辑目标始终是知识树 `inbox` 引用卡 noteid；每张卡最多一条，内容变化时原位更新，迁出时删除。
- 状态固定：`待重构`、`材料不足`、`重复`、`暂缓`。
- **可点击链接硬规**：评论正文中提及任何卡片（重复目标、替代主卡、源父摘录、存量参照），一律使用 `[简短说明或8位ID](marginnote4app://note/{完整36位UUID})`；禁止出现裸 8 位十六进制 ID（由 `audit_zettelkasten_plan.py` 机械拦截）。

### 重复引用卡安全删除
- 默认政策：经用户确认后，从 `知识树` 删除已判 `重复` 的引用卡（**保留源学习集源卡**），仅当下列 **4 条机械护栏** 全部满足时执行（任一失败则由审计脚本拦截，回退为写 `【审查建议】重复` 留置 `inbox`）：
  1. `isReference == true`（绝不删除非引用本地卡）；
  2. `childCount == 0`（绝不删除带子树的节点）；
  3. 明确指定存在于 `知识树` 的替代保留卡 `keptNoteId != deleteNoteId`（且不在待删集内）；
  4. 删前取得有效版本点快照，写后核对 `outcome`（`deleted` vs `hidden`）与 `trashEnabled` 并如实报告。

### 受控学科标签（GB/T 13745-2009 原生三级）
- 新建概念/topic 根或消歧同名概念时，必须同步执行学科打标并写入非引用根；严格从 [references/discipline-tags.md](references/discipline-tags.md) 选用 `active` 标签，禁止在白名单外新造学科标签或使用 `legacy-exception`（由 `audit_zettelkasten_plan.py` 机械校验）。

## 写入与操作边界

- **引用卡只读正文**：不改引用卡标题、正文、hashtags 或颜色；关系评论写在源卡（已知可能同步回来源集），严禁使用 `[[标题]]`。
- **不擅自拆卡**：多命题卡仅记录待拆并展示逐卡方案获批后才按 [references/cluster-revision.md](references/cluster-revision.md) 执行。
- **不静默复制**：跨 topic 优先真实关系链接；仅当全部 6 项例外条件满足（见 `conventions.md`）且获逐卡确认时，才用 `mode:"reference"` 复制。
- **原生限制**：新建概念/topic 根优先使用 `createTopRoots`（经 `bundles/submit` 不传 `targetParentNoteId` 直接落于脑图顶层）；`POST /notes/move` 不能将**已有**子节点直接升为顶层 `parent: null`，也不能调整兄弟顺序；所有批量写入须有版本点与回读验收。
