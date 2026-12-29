# ob-reading-guide 自动反哺精简手册（T5 / `l0_drive`）

> 仅限 `job_runner.py drive` 唤醒的 T5 全自动反哺净窗使用（材料与跳过边界已通过 5 分钟初读门禁）。人工建档/重构/查指引仍读完整 `SKILL.md`。

## 1. 适用范围与单文件边界

- 仅修改工单指定的目标阅读指引（`07_Resource/Personal/*.md`）及对应专用专题 `01_附件/weave Incremental reading/points/阅读指引精读.irdeck`。
- 不跨目录写 `05_Study/`、`04_Project/`、`08_假设/` 或 `07_Resource/术语/`（发现可证伪假设/术语冲突仅在回执备注提示）。

## 2. 执行步骤（免完整预览，必过回读校验）

1. **读取输入**：从工单 `prepackOutputs` 或前序 `dissect` 回执读取已落库的 MN 深链（L0/L1/L2/L3）、覆盖页段与跳过边界；仅查目标指引对应 `2.1` / `2.2` / `3` / `5` 节，不通读全库。
2. **增量反哺写回**：
   - `2.1 冷启动底座`（若本次完成底座）：标 `✅ YYYY-MM-DD`，补交接去向与 MN 深链；
   - `2.2 白天卡点队列`（若本次完成卡点）：状态改 `已反哺`，以 **4 空格缩进** 子项补 1–3 行核心机制结论、边界与 `marginnote4app://` 深链（严禁 2/3 空格缩进）；
   - `3 症状→材料路由` / `5 材料索引`：按需追加实测精确页段与深链，**严禁编造未核验的章节/图表号**。
3. **Weave 归档与底座顺延**（使用 `ir_points.py`）：
   - 对已反哺或已课题化的块级 `^IR-xxxxxx` 归档：`python3 ~/.gemini/config/skills/ob-reading-guide/scripts/ir_points.py done --block-id <IR-xxx>`；
   - 若完成的是 `2.1` 底座且存在下一条未读底座，顺延激活（每篇活跃指引同时最多 1 条活跃底座，优先级 `5`；卡点 `7`）；
   - 不改文件级 `weave-reading-id`（`07_Resource/Personal/` 不入文件夹监听）；若 Obsidian 运行但 CLI 不可用，脚本自动阻断写入防覆盖，此时保留待执行命令并报回执，绝不硬改 `.irdeck`。
4. **回读校验**：
   ```bash
   python3 ~/.gemini/config/skills/ob-reading-guide/scripts/scan_guides.py verify
   python3 ~/.gemini/config/skills/ob-reading-guide/scripts/ir_points.py status
   ```
   确认 0 阻塞错误（frontmatter 与 `.irdeck` 状态一致、无坏 `^IR-` 引用）。
5. **收尾登记**：保存简洁 `receipt.json`（含修改的指引路径、归档/顺延的 `^IR-` ID、`verify` 结果）；若处于 `l0_drive` 提审模式则 `register-submission`（`lockScope: "ob-write"`）+ 送审后立即 `NO_REPLY` 退出。
