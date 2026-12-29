# REVIEW.md — 盲审基线

> 本文件供 `工程质检官` 以主干只读基线执行审查，仅关注真实行为缺陷与契约风险。

## 最致命故障（Blocking，必阻断）
- **泄露或越权破坏边界**：将本机绝对用户路径、个人隐私、公司内部专词或凭据提交至公开技能仓，或技能脚本突破 `skill-graph.json` 的 `writes` 声明越权修改个人知识库/破坏只读约束，或破坏三端触发与 SSOT 协议导致跨 Agent 失效，一律判为 **Blocking** 并阻断合入。

## 本仓高发雷区 Checklist
1. **公开脱敏与运行态卫生**：严禁出现本机绝对用户路径、真实姓名、内部专词或凭据；技能目录禁落 `*-state.json` 等运行态文件；`SKILL.md` 调用脚本须用 `~/.gemini/config/skills/<skill>/scripts/...` 绝对运行时路径，禁写相对 `scripts/`。
2. **只读/写权边界与外部输入防护**：严格核对 `skill-graph.json` 的 `writes`（只读技能为 `[]`，禁诱导写库）；外部路径参数（如 `replyFilePath`）须做闭集白名单校验，防路径穿越；`subprocess` 调用须显式设置超时并收敛异常。
3. **三端契约与结构化协议一致性**：`skill-graph.json`（`invocation`/`handoffs`/`owns_specs`）、`SKILL.md` Frontmatter（`disable-model-invocation`）与 `agents/openai.yaml`（`allow_implicit_invocation`）必须严格对齐；`owns_specs` 禁跨目录复制副本；结构化输出字段须防漂移与防截断。
4. **运行时与单一事实源红线**：技能脚本仅使用 Python 3.9 标准库（禁用 `PyYAML` 等第三方依赖）；严禁绕过 `skills/` 真身直接改写 `CC Switch` 副本。

## 证据与同类联查
- 每条行为缺陷必须附 `file:line` 精确证据，并说明触发条件与实际影响。
- 若缺陷属可复用模式问题（如漏白名单、漏超时、相对脚本路径、协议字段漂移），须全仓联查同模式出现处并一并列出。

## 跳过 L0 已检项
- 跳过 lockfile、自动生成产物，以及已由 L0 门禁自动覆盖的机械项（`check_skills.py` / `--ci`、`test_*.py` 单测、密钥与路径扫描、`eng_test_audit` 及后续 `scripts/check.sh`）。

## Nit 上限
- 风格、措辞与命名建议归为 **Nit**，单次盲审最多报告 **5 条**，不阻塞放行。
