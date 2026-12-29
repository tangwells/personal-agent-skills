# 自研知识技能撰写与演进手册（Authoring Playbook）

- **个人公共技能**（10 个）：`ask-knowledge`、`in-your-own-words`、`ob-*`（详见 `README.md` 与 `skill-graph.json`）

本手册是本仓库（`~/Developer/agent-skills/`）下自研个人公共知识技能网（`ask-knowledge`、`ob-*`、`in-your-own-words`）面向人与 AI 的唯一撰写与演进规范。原 6 个 `mn-*` 技能及新增 `mn-dissect`、`mn-card-diagnose`、`mn-search` 已迁入 `MN与Anki负责人` 私有目录，在本仓 `skill-graph.json` 中登记为 `source: "external"`。不在 `~/.gemini/config/skills/` 新增全局元技能。

## 先读指针（单一事实源，不重复抄写）

动笔前按需直读以下权威文档，本手册只保留本仓库专属的架构契约与执行清单：

- **通用 Agent 文档写作法则**（上下文指针、双负载权衡、信息层级与渐进披露、完成判据、Leading words、正表达避否定、去冗余） → `~/.gemini/config/skills/writing-for-agents/SKILL.md`
- **Skill 专属机制**（`model-invoked` vs `user-invoked` 取舍、`description` 写法、按触发模式拆分、Router skill） → `~/.gemini/config/skills/writing-for-agents/SKILL-MECHANICS.md`
- **全局拓扑与读写/独占契约（SSOT）** → [`skill-graph.json`](skill-graph.json)
- **跨网共享协议与外部节点适配**（阶段边界、开放问题三分流、MN 实时源、术语库全局规则、`socratic-tutor`/`deep-research` Adapter） → [`skills/ask-knowledge/references/shared-protocols.md`](skills/ask-knowledge/references/shared-protocols.md)
- **轻量标准起手模板** → [`templates/skill/SKILL.md`](templates/skill/SKILL.md) 与 [`templates/skill/agents/openai.yaml`](templates/skill/agents/openai.yaml)

## 正文约定、篇幅与卫生红线

- **中文正文**：自研技能正文统一使用中文；命令、路径、文件名、代码标识符、YAML/JSON 键名、模型名与专有术语（如 `Continue`、`_Avoid_`、`SSOT`、`inbox`）保留原文；涉及领域/项目概念时遵循 Obsidian 两级 `GLOSSARY.md`。
- **篇幅预算**：
  - 常规自研技能 `SKILL.md` 目标 **≤ 150 行**（含 Frontmatter）；
  - 路由总控 `ask-knowledge/SKILL.md` 目标 **≤ 120 行**；
  - 单篇 `SKILL.md` 超过 **180 行** 时，`check_skills.py` Gate 6 输出 **Warning**（退出码仍为 0），作为应将分支细则下沉至 `references/` 的强信号。
- **脚本与运行时规范**：
  - `SKILL.md` 中调用脚本一律使用绝对运行时路径 `~/.gemini/config/skills/<skill>/scripts/<script>.py`（禁止相对路径 `scripts/...`）；
  - 脚本仅使用 **Python 3.9 标准库**（无 PyYAML 等第三方依赖），并配套 `scripts/test_*.py`（`unittest`）。
- **目录卫生**：运行态文件（如 `*-state.json`）统一存放在仓库/技能目录之外的外部工作路径，不落入技能目录（Gate 6 报 **Error** 阻断，`sync_to_cc_switch.sh` 亦会排除）。

## 5 段式 `SKILL.md` 标准骨架

新建技能及后续重构存量技能统一采用以下 5 段结构（详见 [`templates/skill/SKILL.md`](templates/skill/SKILL.md)）：

| 段位 | 内容与约束 |
| --- | --- |
| **1. Frontmatter** | 仅放标准字段：`name`、`description`、`disable-model-invocation`、可选 `argument-hint`；拓扑与契约元数据统一登记在 `skill-graph.json`。`description` 与触发模式写法直接遵循 `SKILL-MECHANICS.md`，触发标志须符合下方三端对齐表。 |
| **2. 定位与边界** | 一句话职责 + 写权边界（与 `skill-graph.json` 的 `writes` 对齐，只读须明示）+ 外部 SSOT 指针（指向权威 `owns_specs` 或 `shared-protocols.md`，禁止复制副本）。 |
| **3. 主流程** | 编号步骤，每步给出可检查的**完成判据**。仅保留所有分支必经的主干步骤；分支专用模板、长清单、细则下沉 `references/` 并挂明确触发指针。 |
| **4. 专属护栏** | 仅列本技能独有、不可妥协的红线。全局跨网通则已收束于 `skills/ask-knowledge/references/shared-protocols.md`，不在此重复抄写。 |
| **5. 交接** | 声明下游节点（与 `skill-graph.json` 的 `handoffs` 一致）、交接物，以及会话上下文策略（`Continue` vs `新开会话 / /clear`）。 |

## 触发模式与三端契约对齐

### `model-invoked` 白名单策略

新建自研技能**默认为 `user-invoked`**，以零常驻上下文负载为常态。仅当技能必须由模型或兄弟技能自动/内联拉起时才可申请 `model-invoked`。当前白名单严格收敛为 2 个仓库内技能（原 `mn-bridge` 已迁入 `MN与Anki负责人` 私有目录）：

- `ob-glossary`（术语库唯一写入源，由 OB 五技能即时内联拉起）
- `ob-reading-guide`（实战按症状高频自然触发）

### 三端触发严格一致（Gate 2 机检阻断）

全部仓库内技能须配备 `agents/openai.yaml`，且三端配置必须一一对应：

| `skill-graph.json` (`invocation`) | `SKILL.md` Frontmatter (`disable-model-invocation`) | `agents/openai.yaml` (`policy.allow_implicit_invocation`) |
| --- | --- | --- |
| `"user"`（默认） | `disable-model-invocation: true` | `false` |
| `"model"`（仅白名单） | 省略 | `true` |

### `skill-graph.json` 最小结构字段

每个节点仅登记以下最小拓扑与契约字段，业务流程细则统一写在各自 `SKILL.md` 或 `references/`：

- `id`：与 `skills/<id>/` 目录名一致（外部节点为第三方技能名）
- `source`：`"repo"` | `"external"`
- `layer`：`"router"` | `"mn-infra"` | `"mn-ingest"` | `"mn-review"` | `"ob-capture"` | `"ob-synthesis"` | `"ob-governance"` | `"external-drill"`
- `invocation`：`"user"` | `"model"`
- `writes`：允许/独家写入的资产边界数组（只读为 `[]`）
- `owns_specs`：本技能独占持有的 SSOT 规范相对路径数组（如 `["references/glossary-spec.md"]`；同类文件不得在其他技能目录重复出现）
- `handoffs`：下游交接数组，每项含 `{"to": "<skill-id>", "context": "continue" | "new_session"}`
- `model_tier`：`{"primary": "...", "thinking": "...", "subagent": "..."}`，与 `ask-knowledge` 模型推荐表对齐

## 新建 / 修改自研技能 6 步清单

每次新建或实质性修改自研技能时，严格按以下 6 步执行：

1. **查阅契约与归属**
   - 读 `skill-graph.json`，确认所属 `layer`、写权边界 `writes`，以及是否已有兄弟技能通过 `owns_specs` 独占相关领域规范；
   - 读 `skills/ask-knowledge/references/shared-protocols.md`，避免重复抄写跨网协议；
   - 如涉及触发模式调整或重构大纲，先读 `writing-for-agents`（含 `SKILL-MECHANICS.md`）。
2. **编写 / 修改正文与模板**
   - 新建技能从模板目录整体复制起手：
     ```bash
     cp -R ~/Developer/agent-skills/templates/skill ~/Developer/agent-skills/skills/<new-skill>
     ```
   - 按 5 段骨架编写 `SKILL.md`（目标 ≤ 150 行、中文正文、绝对脚本路径）；分支重规则下沉 `references/`，不复制兄弟技能的 `owns_specs` 同名文件；
   - 如有 Python 脚本，仅用 Python 3.9 标准库并在 `scripts/test_*.py` 补齐 `unittest` 单测。
3. **同步更新 `skill-graph.json` 与 `agents/openai.yaml`**
   - 在 `skill-graph.json` 新增或更新节点（含 `writes`、`owns_specs`、`handoffs`、`model_tier`）；
   - 更新 `skills/<skill>/agents/openai.yaml`，核对三端触发标志完全一致。
4. **按需更新 `ask-knowledge` 与 `README.md`**
   - 新增、重命名或变更技能职责/模型档位时，同步更新 `skills/ask-knowledge/SKILL.md`（主地图、按处境选路表、模型推荐表）及 `README.md` 的 `Included skills` 清单；
   - 如调整跨网协议或外部节点接入契约，仅修改 `skills/ask-knowledge/references/shared-protocols.md`。
5. **运行同步脚本（新技能同步后补建软链）**
   - 单技能迭代时定向同步，涉及多技能或提交前显式传 `--all` 全量同步（必须先用 `--dry-run` 预演；首次新增技能需加 `--create-missing`）：
     ```bash
     cd ~/Developer/agent-skills
     ./scripts/sync_to_cc_switch.sh --dry-run               # 只读预演（不写入）
     ./scripts/sync_to_cc_switch.sh <skill>                 # 定向同步
     ./scripts/sync_to_cc_switch.sh --create-missing <skill> # 首次新增技能同步
     ./scripts/sync_to_cc_switch.sh --all                   # 全量同步（并复制 check_skills.py 至 CC Switch）
     ```
   - 若为首次新增技能，在同步生成 CC Switch 目标目录后，确认 `~/.gemini/config/skills/<new-skill>` 软链已指向该目录（否则 `check_skills.py` 会报 missing symlink）。
6. **运行全量 `check_skills.py`**
   - 迭代期用 `--filter <skill>` 快速闭环；提交前运行全量本地自检与 `--ci` 模式验证：
     ```bash
     python3 ~/Developer/agent-skills/check_skills.py --filter <skill>
     python3 ~/Developer/agent-skills/check_skills.py
     python3 ~/Developer/agent-skills/check_skills.py --ci
     ```
   - 确认本地全量模式 `governance_errors=0`、`cc_sync_drift=0`、全部单测通过，`--ci` 模式同样 0 Error 退出（`cc_sync_drift=skipped`），并留意任何 `>180` 行 Warning；随后在 `~/Developer/agent-skills/` 提交（`.githooks/pre-commit` 会再次全量守门）。

### 机检守门速查（`check_skills.py`）

- **Gate 1（Error）**：`skills/` 与 `skill-graph.json` (`source="repo"`) 双向闭环，且 `handoffs[].to` 均存在。
- **Gate 2（Error）**：`invocation`、`disable-model-invocation`、`agents/openai.yaml` 三端一致且全员存在。
- **Gate 3（Error）**：`README.md` 覆盖全部 `repo` 技能，`ask-knowledge` 选路区与模型表覆盖全部非 router `repo` 技能与 `external` 节点。
- **Gate 4（Error）**：`SKILL.md` 中出现的自研技能标识（`mn-*`/`ob-*`/`ask-knowledge`）须在 `skill-graph.json` 登记（自动排除带后缀文件名及非技能技术标识符）。
- **Gate 5（Error）**：`owns_specs` 声明的文件在属主存在且无兄弟目录同名副本；`~/.gemini/config/skills/<skill>/...` 路径指针有效。
- **Gate 6（Error / Warning）**：技能目录出现 `*-state.json` 报 **Error**；单篇 `SKILL.md` 超过 180 行报 **Warning**（退出码仍为 0）。

## Phase 2 存量技能按需渐进迁移策略

治理底座建成后，**不一次性批量重写**全部存量技能的正文，以避免提示词行为回归风险；采用按需渐进迁移：

- **何时顺手迁移**：
  1. 业务演进需要实质修改某个存量技能的流程或判断标准；
  2. 某技能 `SKILL.md` 触发 Gate 6 的 **> 180 行 Warning**；
  3. 排查中发现正文存在重复的跨网规则或已过期的内联详表。
- **怎么迁移**：按本手册 5 段骨架整理正文，将分支专用细节下沉至本技能 `references/`，把跨网共享规则收敛为指向 `skills/ask-knowledge/references/shared-protocols.md` 或对应 `owns_specs` 的指针。
- **迁移完成判据**：正文收敛至 **≤ 150 行**，原有触发模式、写权边界与核心验收门槛保持兼容，同步后全量 `check_skills.py` 零 Error 且原有单元测试全部通过。
