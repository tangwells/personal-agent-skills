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
- **脚注与开放问题**：散文禁行内 `marginnote4app://`，统一文末 `[^n]` 聚合溯源（标依据类别+页码+MN 链）；文末保留 `## 开放问题`（`材料缺口`/`待证假设`/`[MN待办]`）。
- **防膨胀（bloat）**：`H2≥7` 或正文 `≥10000` 字触发红灯拦截（无有效 `split_waiver` 须先拆分/分叉）；覆写禁无授权删段 `≥30%` 或删既有脚注。
- **初读契约防泄露**：有 `preread-contract.json` 时禁在笔记正文/frontmatter 写 `prereadCoverage:` 或引用 `knowledge-jobs/`、`knowledge-qa/prereads/` 临时路径；`ob_topic_apply.py` 验签绑定 `prereadContractSha256` 并受控原子复制被引用的 `preread_<slug>_<vid>.svg`。
