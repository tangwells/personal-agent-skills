# 强推理子代理委派与质检官签章协议

当主对话处于轻量/中档模型且需新写或重构综合论证时，按以下步骤委派只读高推理档子代理（Antigravity 中使用 `invoke_subagent`，`TypeName: "research"`, `Model: "pro"`）；凡涉及脚本编写、硬门禁维护或单测调试等 L2 执行任务，默认使用 **Codex `deepseek-flash`**（`--agent codex --model deepseek-flash --effort high`，严禁 `deepseek-v4-pro` 与 `xhigh`）。同一知识 Ticket 若 `deepseek-flash` R1 被判黄灯，R2 修复自动回退 **`Gemini Helium (Medium)`** 一次修过。**子代理硬切片红线：单个 subagent 不得超过 30 步**，大批量课题拆分、增量阅读批处理或批量整理任务必须按章节或每 10–15 条拆分为独立短批次，并精简输入上下文：

1. **准备输入包**（由主对话完成第 1–2 步后写入 `<artifact dir>/scratch/`）：
   - 用途范围、已有课题全文（若存在）、库内关联课题/H2/假设卡索引、标签词表、关联 `GLOSSARY.md`；
   - 按四类（原文直接支持、跨命题综合、未验证推论、理解缺口）整理的 MarginNote 证据与来源锚点；
   - 候选图片元数据（`manifest.json` 中的编号、来源卡、类型、OCR 摘要；图片下载暂存与获批落盘均由主对话执行）。
2. **第 3 步方案与起草委派**：将输入包路径与 `~/.gemini/config/skills/ob-topic-output/SKILL.md` 路径交给子代理生成结构方案与全文（子代理仅返回文本，不写文件、不调 Bridge），由主对话写入 `<artifact dir>/scratch/staged/<S编号>.md`。
3. **交 `知识质检官` 隔离盲审与签章**：计算暂存稿原始字节 SHA-256，打包证据交独立只读 Bot **`知识质检官`**（常规 Neon Medium；高危动作 / 黄灯第 2 轮复审 / 公网脱敏专检自动升 **Neon High**） blind review：
   - **绿灯（`PASS`）**：签发 `qa-verdict.json` + `.sig`（公开稿含 `publicRedactionChecked: true`）；
   - **黄灯（`REWORK`）**：按证据级缺陷清单返工并重审，最多自动返工 **2 轮**；R1 由 `deepseek-flash` 执行的同一 Ticket，R2 修复自动回退 `Gemini Helium (Medium)` 一次修过；
   - **红灯（`RED_ESCALATE`）**：满 2 轮未过、脱敏拦截、逃生开关、大重构/删脚注、疑似重复建文或直接标 `常青` → 绝对禁写并弹 Orca `Needs you` 卡片交主人拍板。
4. **验签落盘与发布**：凭合法签章（及红灯场景下的 `owner-override-receipt.json`）调用 `ob_topic_apply.py --qa-verdict ...` 一步完成备份、硬门禁、落盘、回读与 `write-events.jsonl` 落账；涉及 `publish: true` 笔记时再凭对应放行回执调用 `publish_garden.py --qa-verdict ...` 完成双重校验发布。
