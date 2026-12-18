# 02: 统一 14 个自研技能的触发模式与 agents/openai.yaml 三端对齐

**What to build:** 将全部 14 个自研技能的 `SKILL.md` 触发声明与 Codex 适配文件 `agents/openai.yaml` 全面对齐至 `skill-graph.json` 的 `invocation` 契约，收敛常驻上下文负载并补齐缺失的半套多客户端元数据。

**Blocked by:** 01: 建立 skill-graph.json 全局契约清单与技能目录卫生治理

**Status:** done

- [x] 11 个声明为 `user` 的自研技能（含此前漏设的 `mn-zettelkasten`、`mn-review-collect`、`mn-anki-reconcile`，以及其余 8 个技能）在 `SKILL.md` frontmatter 中均显式包含 `disable-model-invocation: true`。
- [x] 3 个声明为 `model` 的自研技能（`mn-bridge`、`ob-glossary`、`ob-reading-guide`）均未设置 `disable-model-invocation: true`，并保留清晰的 model-facing 触发描述。
- [x] 全部 14 个自研技能均具备结构完整的 `agents/openai.yaml`（包含 `interface.display_name`、`interface.short_description` 与 `policy.allow_implicit_invocation`）。
- [x] 每个技能的 `policy.allow_implicit_invocation` 与 `skill-graph.json` 的 `invocation` 严格一致（3 个 `model` 为 `true`，11 个 `user` 为 `false`）。
- [x] 不修改已有技能正文中的业务步骤与规则（仅做 frontmatter 触发收敛与 `agents/openai.yaml` 补齐/修正）。
- [x] 执行同步脚本后，运行现有 `check_skills.py` 全部测试、软链与同步校验通过。
