# 独立语义复核规程（前置探针 + 分级内联复核）

在渲染 HTML 评审页之前，先用 0-Token 确定性探针打包最小评审上下文，再按复杂度分级派发独立只读子代理执行「对抗盲测」，兼顾低耗时、低 Token 与高检出质量。

## 1. 触发与分级路由

先对已落盘的 `<work_dir>/review-draft.json` 运行前置探针与输入打包（耗时 ~50ms，0 Token）：

```sh
python3 ~/.gemini/config/skills/mn-distill/scripts/build-review-packet.py \
  --preflight <work_dir>/preflight.json \
  --draft <work_dir>/review-draft.json \
  [--pages <work_dir>/pages.json] \
  --out <work_dir>/review-packet.md
```

- **跳过 LLM 复核（仅走 L0 静态探针）**：单来源短摘录且候选 `< 3` 张、无 `suspiciousChars`/`formulaWarnings`、无复杂公式、探针 `mechanicIssues`/`suspects` 全空，或仅按用户意见做局部措辞微调的二审小改 → 直接渲染 HTML（摘要记 `未触发（轻量单卡，L0 探针通过）`）。
- **触发 LLM 语义复核**（命中多卡批处理 / 候选 `≥ 3` 张 / 含公式或长摘录 / `suspiciousChars` 或 `formulaWarnings` / 探针有 `suspects` / 用户要求复核，除非用户明确跳过）：按打包脚本返回的 `recommendedTier` 分级派单：
  - **L1 轻量复核（`Model: "flash"`，默认主力档位）**：常规单卡或 2 组批处理（候选 ≤ 6 张、单段原文 < 1,500 字符、无复杂数学不等式/推导或扫描告警）。
  - **L2 深度复核（`Model: "inherit"`）**：大批量批处理（`groupCount >= 3` 或候选 `≥ 7` 张）、长难摘录（≥ 1,500 字符）、复杂数学公式/不等式推导、`suspiciousChars`/`formulaWarnings`、`mechanicIssues` 非空，或用户显式要求深度复核。

## 2. 内联派单与隔离边界

1. **先修静态硬错**：若 `build-review-packet.py` 报告 `mechanicIssues` 或 `unmatchedQuotes` 非空，主对话先修正 `review-draft.json` 并重跑一次打包，避免浪费子代理评审明显格式错。
2. **零 `read_file` 内联派单**：使用 `invoke_subagent`（`TypeName: "research"`、`Model: "<flash 或 inherit>"`、`Role: "Card Semantic Reviewer"`），将 `<work_dir>/review-packet.md` 的完整内容**直接内联进 `Prompt`**（已自带 [semantic-review-rubric.md](semantic-review-rubric.md) 与裁剪后的原文/相邻页定义片段/草稿/探针线索），**严禁**传入主对话的制卡推理过程，也不要让子代理再去读 21 KB 的 `cognitive-card-prompt.md` 或整份 `pages.json`。
3. **只读单轮约束**：子代理不读文件、不改文件、不调 MarginNote，单轮返回单个合法 JSON（含 `verdict`、`blocking`、`polish`、`tradeoff`、`summary`）。

## 3. 主对话三档落地与回退

收到子代理 JSON 后，主对话对照 `preflight.json` 原文快速核实，**最多修订 1 轮** `review-draft.json` 后直接渲染 HTML（不循环二次派单）：

1. **`blocking`（必改红线）**：逐条核实原文后必须修订（若复核误读原文，以原文直接证据为准并在摘要简注未采纳原因）。
2. **`polish`（高确定性客观润色，主动吸收）**：**即便 `verdict == "PASS"`**，凡经主对话核对属零争议提质项（如还原因果连词、去伪术语/微泄密、补全背面缩写展开、收紧加粗聚焦、消解直译），均在渲染 HTML 前直接落盘修订，不把客观瑕疵留给用户手工修改。
3. **`tradeoff`（主观取舍）**：不擅自替用户拍板，带入对话摘要供用户在 HTML 评审页自行取舍。
4. **回退**：若复核子代理报错、超时或未返回有效 JSON，不卡死流程——直接渲染 HTML 并在对话摘要中注明“独立语义复核未完成（原因；L0 探针已运行）”，交由人工评审。
