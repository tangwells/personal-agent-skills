# 05: 编写仓库级 AUTHORING.md 撰写规范、标准模板并更新 README 入口

**What to build:** 在仓库内沉淀面向人与 AI 的唯一撰写与演进手册（`AUTHORING.md`）及可直接复用的技能模板，明确 5 段式 `SKILL.md` 骨架、中文正文风格、150/180 行渐进披露红线与改后闭环清单，同时将 `README.md` 升级为指向契约清单与撰写规范的清晰开发入口（不新增全局元技能）。

**Blocked by:** 01: 建立 skill-graph.json 全局契约清单与技能目录卫生治理, 04: 扩展 check_skills.py 六项治理守门并建立单元测试套件

**Status:** done

- [x] 在仓库根创建 `AUTHORING.md`，清晰定义自研技能的 5 段式标准骨架（Frontmatter / 定位与边界 / 主流程 / 专属护栏 / 交接）、中文正文约定、≤150 行目标篇幅与 180 行机检 Warning 规则。
- [x] `AUTHORING.md` 通过显式指针复用已安装的 `writing-for-agents`（含 `SKILL-MECHANICS.md`）处理通用 Agent 文档写作法则，不重复抄写其内容。
- [x] `AUTHORING.md` 给出可直接照做的“新建 / 修改自研技能 6 步清单”（查阅契约与归属 → 编写/修改正文与模板 → 同步更新 `skill-graph.json` 与 `agents/openai.yaml` → 按需更新 `ask-knowledge` 与 `README.md` → 运行同步脚本 → 运行全量 `check_skills.py`），并说明 Phase 2 存量技能的按需渐进迁移策略。
- [x] 提供轻量标准模板（`SKILL.md` 模板与 `agents/openai.yaml` 模板），模板本身严格符合 5 段骨架与三端触发对齐规范。
- [x] 更新仓库 `README.md`，将 `skill-graph.json` 与 `AUTHORING.md` 纳入开发与自检说明，使任何人在修改或新建技能前都能一眼定位规范。
- [x] 不向 `~/.gemini/config/skills/` 新增任何全局元技能，且运行 `check_skills.py` 全量通过。
