# 轻量模型算力分流（子代理委派规程）

仅当主对话运行在轻量档（如 Gemini 4 Hydrogen、Flash 系）**且**命中以下复杂度触发条件之一时才读取并执行本规程：
- 多卡批处理（`≥2` 张来源卡）；
- 长难单卡（正文 `≥300` 字或论证复杂）；
- 含数学公式、专著/论文；
- 存在 `suspiciousChars` / `formulaWarnings` 或需跨上下文综合辨析。

主对话已在 Neon、Carbon 或同级强模型上、或当前为低复杂度短摘录时，**主对话直接执行制卡，不派子代理**。

## 委派流程

1. **主对话先完成**：运行 `preflight-note.sh --compact --out <work_dir>/preflight.json`（子代理不连接 MN），把材料正文、上下文及证据角色、学习目的、读者水平、排除项与预检结论写入会话临时目录输入包。
2. **调用子代理**：Antigravity 使用 `invoke_subagent`（`TypeName: "research"`、`Model: "pro"`）；其他环境用等价只读强档子代理。传入输入包路径与 `references/cognitive-card-prompt.md`、`references/candidate-coverage.md`、`references/html-review-spec.md` 的绝对路径，要求其逐条盘点并自检全部措辞、引用匹配与正背面格式后，**通过单条最终消息一次性输出精简版 v2 `review-draft.json`**（只返回 JSON，不写文件、不调 Bridge）。
3. **主对话收回与复用**：核对 JSON 后直接写入草稿并运行 `render-review-html.py --serve --open`；若需 AI 修订或同会话继续蒸馏同一文献后续单卡，优先用 `send_message` 复用已有 `pro` 子代理。
4. **回退**：子代理报错、读不到规范或输出不完整时，告知用户并由主对话直接执行。
5. **写入边界**：评审门之后的 `finalize-distill.sh` / IR 写入始终由主对话执行。
