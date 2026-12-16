# 独立语义复核规程（按需触发）

在渲染 HTML 评审页之前，由独立上下文的只读子代理对照原文与制卡规范执行语义挑刺，避免制卡模型“自己审自己”的盲区。

## 触发与跳过

命中以下任一条件即执行本规程（除非用户明确要求跳过）：
- 多卡批处理（`noteCount >= 2`）；
- 候选卡片数 `>= 3`；
- 含数学公式、`formulaWarnings` / `suspiciousChars`，或单段摘录 `>= 300` 字 / 论证复杂；
- 用户显式要求做独立语义复核。

未命中上述任一条件（轻量单卡短摘录），或仅按用户意见做局部措辞微调的二审小改时，跳过本规程，保持单轮直接渲染 HTML。

## 派单与隔离边界

1. **先落盘草稿**：主对话先将 `review-draft.json` 写入 `<work_dir>/review-draft.json`（此时尚不调用 `render-review-html.py`）；若第 1 步调用过 `fetch-pages.sh`，一并将输出保存到 `<work_dir>/pages.json`。
2. **启动独立复核子代理**：使用 `invoke_subagent`（`TypeName: "research"`、`Model: "inherit"`、`Role: "Card Semantic Reviewer"`）。
3. **只传原始输入路径**（严禁传入主对话的制卡推理过程）：
   - `<work_dir>/preflight.json`（原文边界与预检状态）；
   - `<work_dir>/review-draft.json`（待复核候选与 `excluded`）；
   - `~/.gemini/config/skills/mn-distill/references/cognitive-card-prompt.md`（唯一认知制卡规范）；
   - `<work_dir>/pages.json`（仅当已抓取原书相邻页时传入）。
4. **只读边界**：复核子代理不修改文件、不调用 MarginNote，只通过单条最终消息返回一个紧凑 JSON 对象。

## 复核维度与分级标准

以 `cognitive-card-prompt.md`（尤其是 D 节 5 条终检底线）为唯一规范依据。逐一核对每张候选卡与每条 `excluded` 项（含无问题时返回空数组，不为交差凑意见），按以下标准区分严重级别：

### `blocking`（必须修订后再渲染 HTML）
1. **忠实度越界（`faithfulness`）**：无中生有、篡改因果方向/适用条件/确定程度、用外部常识填补原文逻辑缺口，或把兄弟卡人工蒸馏结果当原书直接陈述。
2. **覆盖缺口（`coverage`）**：原文独立真值判断被遗漏、重要定义/比较关系/边界仅藏在另一张卡的答案或脚注中，或 `excluded` 误删独立判断。
3. **单卡不自足或正面过载（`self_sufficiency` / `front_clarity`）**：遮住正面、兄弟卡与原书后背面仍悬空（含悬空原文编号、未在脚注说明出处的作者临时代号、未在本卡释义的公式符号、生造伪术语）；正面存在复合提问或超限无序集合默写；长句或带脚注命题误做 Cloze；Choice 正面含 `解析：` 或背面重复 `Q:`/选项。
4. **泄密或冗余（`leakage_or_redundancy`）**：题干、空位语境或选项泄露答案；同批兄弟卡互相透题；同方向同义重复卡；Choice 干扰项劣质可秒排。
5. **低价值枚举混入复习队列（`priority`）**：仅有成员名单或纯术语对照的卡片未标 `skipReviewDeck: true` 且未移入 `excluded`。

### `advisory`（不阻塞，带入对话摘要供人工在 HTML 中取舍）
- 措辞精简、语序润色、可选助记脚注，或边缘卡是否改标 `skipReviewDeck: true` 的取舍建议。

## 输出契约

复核子代理在全部卡片与 `excluded` 项逐一对照原文核验完毕后，仅输出单个合法 JSON 对象：

```json
{
  "verdict": "PASS | REVISE",
  "blocking": [
    {
      "target": "cards[0] | excluded[1] | coverage",
      "dimension": "faithfulness | coverage | self_sufficiency | front_clarity | leakage_or_redundancy | priority",
      "issue": "具体问题（指出违背哪条原则或与原文何处冲突）",
      "fix": "可执行的修订建议"
    }
  ],
  "advisory": [
    {
      "target": "cards[1]",
      "suggestion": "一句话非阻断建议"
    }
  ],
  "summary": "一句总结复核结论"
}
```

## 主对话落地与回退

- **`verdict == "PASS"` 且 `blocking == []`**：直接运行 `render-review-html.py --serve --open`，摘要记 `通过（独立子代理）`（若有 `advisory` 则简附要点）。
- **`blocking` 非空**：主对话对照 `preflight.json` 原文逐条核实（若复核意见误读原文，以原文直接证据为准并在摘要简注未采纳原因），**最多修订 1 轮** `review-draft.json` 后直接渲染 HTML，不循环二次派单；摘要记 `已修订 K 项` 并简附值得关注的 `advisory`。
- **回退**：若复核子代理报错、超时或未返回有效 JSON，不卡死流程——直接渲染 HTML 并在对话摘要中注明“独立语义复核未完成（原因）”，交由人工评审。
