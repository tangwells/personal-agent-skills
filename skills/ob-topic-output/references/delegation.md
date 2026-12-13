# 强推理只读子代理委派协议

当主对话处于轻量/中档模型且需新写或重构综合论证时，按以下步骤委派只读高推理档子代理（Antigravity 中使用 `invoke_subagent`，`TypeName: "research"`, `Model: "pro"`）：

1. **准备输入包**（由主对话完成第 1–2 步后写入 `<artifact dir>/scratch/`）：
   - 用途范围、已有课题全文（若存在）、库内关联课题/H2/假设卡索引、标签词表、关联 `GLOSSARY.md`；
   - 按四类（原文直接支持、跨命题综合、未验证推论、理解缺口）整理的 MarginNote 证据与来源锚点；
   - 候选图片元数据（`manifest.json` 中的编号、来源卡、类型、OCR 摘要；图片下载暂存与获批落盘均由主对话执行）。
2. **第 3 步方案委派**：将输入包路径与 `~/.gemini/config/skills/ob-topic-output/SKILL.md` 路径交给子代理，生成第 3 步结构方案（含拟用图片及 H2 落位建议）。
3. **第 4 步起草委派**：用户确认方案与保留图片编号后，用 `send_message` 让同一子代理起草第 4 步全文（子代理仅返回文本，不写文件、不调 Bridge）。
4. **收回与验收**：主对话将子代理返回的草稿直接写入 `<artifact dir>/scratch/staged/<S编号>.md`，向用户呈现紧凑审阅卡片与暂存文件链接；确认后调用 `ob_topic_apply.py` 一步落盘、回写 `mn_cited_digest` 并完成机械回读验收（若子代理异常则告知用户并由主对话回退执行）。
