# ob-topic-output 自动流水线精简手册（`l0_drive`）

> 仅限 `job_runner.py drive` 唤醒的自动 `--chat new` 净窗使用。人工交互、重构拆分仍读完整 `SKILL.md`。

## 1. 四步闭环（严禁 Turn 2 / 自派 R2）

1. **草稿落暂存区**：写入 `<jobDir>/artifacts/<stem>.md`（不直接写 `05_Study/`）。若票据携带 `prereadContractPath`（`ownerConfirmed: true`），同步产出**独立** `preread-coverage.json`（绝不写入笔记正文/frontmatter），`preread_svg` 按 `![[preread_<slug>_<vid>.svg]]` 引用并随提审包提供 `pendingAttachments`（未走初读包者免检）。
2. **一体化前置硬校验**（单命令同源校验，不过严禁提审）：
   ```bash
   python3 ~/.gemini/config/skills/ob-topic-output/scripts/ob_topic_precheck.py \
     --staged <staged.md> --target <vault>/05_Study/<stem>.md \
     --job-id <jobId> --ticket-id <ticketId> --round <n> \
     [--preread-contract <preread-contract.json>] [--preread-coverage <preread-coverage.json>] --json
   ```
   核对 `ok: true`、`redactionClean: true`，回填输出中的 `mnCitedDigest`（若有），必要时重跑一次取最终 `stagedSha256` 与 `applySpecTemplate`（已自动透传 `--preread-contract` 至 `ob_topic_apply.py`）。
3. **登记并提审**：用 `applySpecTemplate` 保存 `apply-spec.json`（`lockScope: "ob-write"`，`applyCommands` 调 `ob_topic_apply.py`），执行：
   ```bash
   python3 ~/.config/knowledge-qa/job_runner.py register-submission \
     --job <jobId> --ticket <ticketId> --round <n> --spec-file <apply-spec.json>
   ```
   再向 `bot:知识质检官` 发 `--chat new` 送审单（含 `driverMode: l0_drive`、`verdictPath`、`sigPath`、`stagedSha256`、预检摘要与源证据路径）。
4. **立即 `NO_REPLY` 结束回合**（`drive` 验签后自动执 `ob_topic_apply.py`；黄灯由 `drive` 单点派 R2 净窗）。

## 2. 内容质量与门禁红线

- **命名与 Frontmatter**：`05_Study/S{YY}Q{n}_{xxx}.md`；必含 `Area/*`、`aliases`、`状态`（`雏形`/`生长中`/`常青`）、`创建`、`更新`、`mn_roots`、`mn_cited_digest`；已有笔记保留原 `publish`，新建默认 `publish: true`。
- **成熟度硬红线**：无主人授权严禁直接新建或晋升为 **`常青`**；单书纯定义默认留 P2 储备。
- **标题与散文**：`# H1` 直入无编号 `## H2` 主张句（`≤28` 字，无缩略词）；不放顶部 MN 入口引文块；正文仅允许双链其他 `05_Study/`（优先 `#H2` 织入主谓，禁括号补丁与裸链）；每篇 `生长中` 至少 1 处跨命题综合/反例/边界。
- **句法与缩进**：正文单句 **`≤120` 字**（超长必拆）；数学段按「直觉→公式块→工程含义」三拍；正文 2/3 级嵌套列表必须 **4 空格或 1 Tab**（禁 2/3 空格，YAML 保持 2 空格）。
- **术语与脱敏**：严禁命中 `07_Resource/术语/**/GLOSSARY.md` 的 `_Avoid_` 禁用词（如「工序组」）；公开稿（`publish: true`）必须通过 `public-redact-terms.json` 脱敏检查。
- **脚注与开放问题**：散文禁行内 `marginnote4app://`，统一文末 `[^n]` 聚合溯源（标依据类别+页码+MN 链，并严守第 3 节脚注页码三条硬约束）；文末保留 `## 开放问题`（`材料缺口`/`待证假设`/`[MN待办]`）。
- **防膨胀（bloat）**：`H2≥7` 或正文 `≥10000` 字触发红灯拦截（无有效 `split_waiver` 须先拆分/分叉）；覆写禁无授权删段 `≥30%` 或删既有脚注。
- **初读契约防泄露**：有 `preread-contract.json` 时禁在笔记正文/frontmatter 写 `prereadCoverage:` 或引用 `knowledge-jobs/`、`knowledge-qa/prereads/` 临时路径；`ob_topic_apply.py` 验签绑定 `prereadContractSha256` 并受控原子复制被引用的 `preread_<slug>_<vid>.svg`。

## 3. 脚注页码写作与核正硬规程（提审前必核）

1. **只写实有页码，禁越界与臆造区间（`CITATION_PAGE_OUT_OF_RANGE`）**：
   - 脚注页码/区间严禁超出同一脚注内所引 MN 卡片在证据包中的实际 `sourceAnchor.page` 集合；不得照抄上游文字摘要中的跨页范围。
   - 多卡混引时只列实有页码（如两卡均为 `page=9` 只写 `p.9`，不得臆造 `p.8-9`；多卡实有 `60`、`62` 写 `p.60、p.62`）。
2. **核正后 PDF 物理页优先，禁旧锚点与新印刷页混写（`CITATION_DUAL_PAGE_CONFLATION_WARN`）**：
   - 当上游 MN 核正给出新的 PDF 物理页与原书印刷页时，脚注主页码**必须先改为核正后的 PDF 页码**，再于括号内注明原书印刷页与 MN 跨页合并/历史原生锚点。
   - 正例：`PDF p.14（原书印刷第 7 页，MN 跨页合并父摘录起始锚点记为 p.13）`；反例：`p.13（原书印刷第 7 页...）`。
3. **缺失 `sourceAnchor.page`（`None`/`0`）禁静默推定，补录必注受控核正依据（`CITATION_UNANCHORED_PAGE_INFERRED`）**：
   - 对缺失有效 `sourceAnchor.page` 的卡片，严禁仅凭父摘录静默推定具体单页（如无依据直写 `p.197`）；未回核原书物理页确认前不填具体单页（疑点记入 `## 开放问题` 的 `[MN待办]`）。
   - 回核原书物理页确认后才可补录，且**必须在脚注括号内显式注明受控核正依据**（如 `经父摘录核正`、`实查原书`、`跨页合并`、`MN 历史卡原生元数据`、`父摘录未标页`），以通过 `ob_topic_precheck.py` / `qa_preflight.py` L0 交叉校验。
   - 正例：`第 7 章 PDF 第 237 页（MN 历史卡原生元数据记为 EPUB 位址，经父摘录核正）`、`第 5 章 p.118（示例位于 p.118–120 区间，父摘录未标页）`。
