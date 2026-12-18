# 个人知识技能网络治理规范（Skill Governance Spec）

## Problem Statement

随着个人知识管理系统（MarginNote + Obsidian + Anki + 闭卷训练）不断演进，`~/.gemini/config/skills/` 下已累积 55 个技能，其中自研知识技能仓库包含 14 个高度协作的 `mn-*` / `ob-*` / `ask-knowledge` 技能，并深度集成了 `socratic-tutor`、`deep-research` 等外部技能。

当前系统在**技能衔接**与**技能撰写**两个维度已出现明显的失控与漂移：

1. **跨技能衔接漂移**：单个技能引用多达 9 个兄弟技能；改写或新增一个技能时，极易遗漏路由总控、模型推荐表或兄弟技能同步（例如 `ob-area-audit` 漏在路由主图与模型表外、`ob-hypothesis` 漏在模型表外、`ob-glossary` 新增前后一度与 `ob-capture-spark` 出现术语规范双份漂移）。
2. **规则多处复述，缺乏单一事实源（SSOT）**：状态机（`雏形/生长中/常青`）、开放问题三分流、MN 实时唯一事实源、写前确认、模型分流、`socratic-tutor` 接入要求等横切规则散落在 3–7 个文件与 Obsidian `AGENTS.md` 中，修改一处必须靠人肉记忆去改多处。
3. **常驻上下文与多客户端配置失衡**：半数自研技能未设 `disable-model-invocation: true`，每轮对话都在消耗常驻上下文；Codex 适配文件 `agents/openai.yaml` 仅覆盖一半技能且部分缺少 `allow_implicit_invocation` 策略；个别技能目录还曾混入运行态文件（如 `*-state.json`）。
4. **撰写无统一骨架与机械守门**：不同技能的章节结构、篇幅控制、渐进披露方式各不相同，现有自检脚本只校验语法、相对路径、软链、同步漂移和单测，无法在提交前机械拦截上述架构漂移。

## Solution

在不做破坏性大合并、不引入重型 DSL/代码生成框架、不新增全局元技能的前提下，为自研知识技能网络建立**“轻量结构化契约 + 单一事实源 + 机械静态守门 + 标准化撰写手册”**四位一体的治理体系：

1. **全局拓扑契约（SSOT）**：在仓库根建立单一轻量 JSON 清单（`skill-graph.json`），以 7 个最小结构字段集中登记全部 14 个仓库内技能与已嵌入闭环的外部节点（`socratic-tutor`、`deep-research`），一眼看清层级、触发模式、写权边界、独占规范、上下游交接与模型档位。
2. **规则归属与渐进披露**：领域专属规范由唯一写入者技能独占持有；跨全网协议（状态机、阶段边界/清上下文、开放问题三分流、外部节点 Adapter 契约）收束到 `ask-knowledge` 的按需参考层；路由主文件瘦身至 ≤120 行，Obsidian `AGENTS.md` 瘦身至仅保留层位地图、全局硬边界与入口指针。
3. **触发收敛与多客户端对齐**：严格收敛 `model-invoked` 白名单至 3 个跨流程/高频自动触发技能，其余 11 个自研技能统一改为用户显式触发，全员补齐 `agents/openai.yaml` 并强制三端一致。
4. **机械守门扩展**：在现有自检脚本中新增 6 项静态守门（注册表闭环、触发标志三端对齐、总控与文档覆盖、跨技能引用合法、SSOT 防重复与指针有效、目录卫生与篇幅预警），接入 pre-commit 与 GitHub Actions CI（Python 3.9 标准库）。
5. **标准化撰写与渐进演进**：建立仓库级撰写规范（`AUTHORING.md`）与标准模板，确立 5 段式 `SKILL.md` 骨架与 150/180 行渐进披露红线，复用已安装的 `writing-for-agents` 通用原则；Phase 1 搭底座并止血全部已知漂移，Phase 2 对存量正文按需渐进迁移。

## User Stories

1. 作为知识系统维护者，我希望在一个集中式清单文件里一眼看到全部自研技能与嵌入式外部节点的层级、读写边界与上下游交接关系，以便随时把握全局拓扑而不必翻阅十几个长文档。
2. 作为知识系统维护者，我希望新增或重命名一个自研技能后，若忘记登记到清单、总控路由、模型表或 README，本地预检与 CI 能立刻报错阻断，以便彻底杜绝遗漏漂移。
3. 作为知识系统维护者，我希望像 `ob-area-audit` 和 `ob-hypothesis` 这样已被流程依赖的技能完整出现在总控路由与模型推荐表中，以便每次路由都能得到完整且准确的指引。
4. 作为知识系统维护者，我希望绝大多数流程型自研技能默认用户显式触发（`disable-model-invocation: true`），只让真正需要自动或内联拉起的极少数技能常驻上下文，以便降低每轮对话的上下文负载与误触发概率。
5. 作为知识系统维护者，我希望同时在 Antigravity、Claude Code 和 Codex 使用这套知识技能，且所有技能的 `disable-model-invocation` 与 Codex 的 `allow_implicit_invocation` 始终保持严格一致，以便跨客户端行为完全可预测。
6. 作为知识系统维护者，我希望每个领域的权威规范只存放在唯一写入者技能中，如果其他技能目录下意外出现同名副本，自检工具能直接报错拦截，以便杜绝规范双份分叉。
7. 作为知识系统维护者，我希望跨技能引用的技能名称和 `~/.gemini/config/skills/...` 参考路径指针都经过机械校验，以便在技能改名或参考文件移动时第一时间发现断链。
8. 作为知识系统维护者，我希望像 `socratic-tutor` 和 `deep-research` 这类第三方外部技能保持上游原样可升级，同时其与 Obsidian 知识库的接入契约只在一个地方维护，以便不必在 4 个文件里重复修改相同约定。
9. 作为知识系统维护者，我希望 `ask-knowledge` 主文件保持精炼紧凑（≤120 行），每次选路必看的地图、选路表与模型表直接内联，而仅特定分支才用的单篇学习状态机与跨网协议按需读取，以便兼顾路由速度与文档可维护性。
10. 作为知识系统维护者，我希望 Obsidian 根目录的 `AGENTS.md` 只保留知识层位表、全局硬边界和指向总控路由与外部适配契约的简洁指针，不再维护易漂移的细路由副本，以便减少冷启动上下文负担并消除双源冲突。
11. 作为知识系统维护者，我希望运行态文件（如 `*-state.json`）永远不会混入技能目录或被同步脚本带进共享运行时目录，以便保持仓库与同步目录干净无噪。
12. 作为知识系统维护者，我希望有一份面向人与 AI 的仓库撰写规范和标准模板，明确 5 段式 `SKILL.md` 骨架、中文正文风格、篇幅红线和改后检查清单，以便今后自己或让 AI 新写/迭代技能时不会走样。
13. 作为知识系统维护者，我希望单篇 `SKILL.md` 超过 180 行时收到柔和的预警提示（而非僵化阻断提交），以便在文档开始膨胀时及时考虑拆分 `references/`。
14. 作为知识系统维护者，我希望整个治理底座与校验脚本仅依赖标准 Markdown、Python 3.9 标准库与 Git hook，以便无需安装第三方依赖即可在本地与 GitHub Actions 稳定运行。
15. 作为知识系统维护者，我希望 Phase 1 先完成契约底座、守门测试与全部已知漂移修复，而不一次性重写所有 14 个存量技能的正文，以便在不引入提示词回归风险的前提下立刻恢复系统可控性。

## Implementation Decisions

### 1. 治理边界与粒度原则（Q1–Q5）
- **纳管范围**：核心治理严格限定在自研知识技能网——仓库内全部 14 个自研技能（`ask-knowledge`、6 个 `mn-*`、7 个 `ob-*`）以及 2 个已深度嵌入知识闭环的外部节点（`socratic-tutor`、`deep-research`）。其余纯第三方通用/工具技能不纳入内部契约体系。
- **粒度策略**：维持当前按认知阶段、读写边界与模型档位切分的细粒度布局，不做跨技能大合并。
- **技术栈约束**：全部规范与校验严格限定在标准 Markdown、原生 JSON、Python 3.9 标准库（无 PyYAML 等第三方依赖）与既有 Git hook / GitHub Actions 之上，保持 Antigravity / Claude Code / Codex 三端可移植。

### 2. 集中式契约清单 Schema（Q7, Q13）
在仓库根维护单一 JSON 清单（`skill-graph.json`），不向各 `SKILL.md` 的 YAML frontmatter 塞入非标准自定义字段，以免破坏跨客户端解析。

清单顶层包含 `schema_version` 与 `skills` 数组；每个技能节点固定采用以下 7 项最小结构字段（原型定型结构，禁止将业务细则塞入 JSON）：

```json
{
  "id": "ob-glossary",
  "source": "repo",
  "layer": "ob-governance",
  "invocation": "model",
  "writes": ["07_Resource/术语/"],
  "owns_specs": ["references/glossary-spec.md"],
  "handoffs": [
    { "to": "ob-capture-spark", "context": "continue" }
  ],
  "model_tier": {
    "primary": "Gemini 4 Neon",
    "thinking": "medium",
    "subagent": "none"
  }
}
```

字段约束：
- `source`: `"repo"` | `"external"`
- `layer`: `"router"` | `"mn-infra"` | `"mn-ingest"` | `"mn-review"` | `"ob-capture"` | `"ob-synthesis"` | `"ob-governance"` | `"external-drill"`
- `invocation`: `"user"` | `"model"`（对 `external` 节点表示其被本系统调用时的预期方式）
- `writes`: 字符串数组，声明允许或独家写入的资产边界（只读节点为空数组 `[]`）
- `owns_specs`: 字符串数组，声明本技能独占持有的 SSOT 规范相对路径（如 `references/glossary-spec.md`）
- `handoffs`: 对象数组，每项含 `to`（目标技能 `id`）与 `context`（`"continue"` | `"new_session"`）
- `model_tier`: 对象，声明主对话推荐模型、思考等级与子代理分流策略，作为总控模型推荐表的对齐基准

### 3. 触发模式白名单与多客户端对齐（Q9, Q11, Q12）
- **`model-invoked` 白名单（仅 3 个仓库内技能）**：
  - `mn-bridge`（连接与诊断底层能力）
  - `ob-glossary`（术语库唯一写入源，需被上游 5 个 OB 技能即时内联拉起）
  - `ob-reading-guide`（实战按症状高频自然触发）
- **`user-invoked`（其余 11 个仓库内技能）**：`ask-knowledge`、`mn-distill`、`mn-zettelkasten`、`mn-audit`、`mn-review-collect`、`mn-anki-reconcile`、`ob-capture-spark`、`ob-hypothesis`、`ob-topic-output`、`ob-theme-review`、`ob-area-audit`。全部须显式声明 `disable-model-invocation: true`。
- **Codex 适配文件全员标准化**：全部 14 个仓库内技能均须具备 `agents/openai.yaml`，且 `policy.allow_implicit_invocation` 必须与 `skill-graph.json` 的 `invocation`（及 `SKILL.md` 的 `disable-model-invocation`）保持严格一致（`model` ↔ 无 `disable-model-invocation: true` ↔ `allow_implicit_invocation: true`；`user` ↔ `disable-model-invocation: true` ↔ `allow_implicit_invocation: false`）。

### 4. SSOT 归属、`ask-knowledge` 渐进披露与外部节点适配（Q6, Q8, Q9, Q16）
- **领域规范归唯一写者**：例如术语规范归 `ob-glossary` 独占，知识树规范归 `mn-zettelkasten` 独占，常青课题规范归 `ob-topic-output` 独占；兄弟技能只用指针引用，禁止复制副本。
- **`ask-knowledge` 拆分策略**：
  - 主文件（目标 ≤120 行）：仅保留每次路由必用的核心内容——主地图、按处境选路速查表（覆盖全部非 router 仓库技能含 `ob-area-audit`、`ob-glossary` 及外部节点）、紧凑模型推荐表（补齐 `ob-area-audit` 与 `ob-hypothesis`）、统筹输出纪律，以及指向两份参考文件的清晰上下文指针。
  - 按需参考 1（学习状态机）：承载单篇课题状态机（S0–S4）与阅读指引状态机（G0–G3）。
  - 按需参考 2（跨网共享协议与外部节点适配）：承载阶段边界（`Continue` vs `新开会话`）、开放问题三分流总则，以及 `socratic-tutor` 与 `deep-research` 的**唯一** Obsidian Vault Adapter 契约（上游第三方技能源码保持不动）。
- **Obsidian `AGENTS.md` 瘦身**：保留知识层位表与全局读写硬边界；将细路由清单收敛为指向 `/ask-knowledge` 的单一总入口指针，将散落的 `socratic-tutor` 规则收敛为指向跨网协议参考文件的一行指针，并将修改技能的前置指针更新为同时指向仓库撰写规范与全局契约清单。

### 5. `check_skills.py` 六项新增静态守门（Q4, Q14）
在保留原有单测、语法编译、相对脚本路径、本地软链与 CC Switch 同步漂移检查的基础上，重构校验函数支持参数化路径，并新增以下 6 项守门（1–5 与运行态文件卫生为 **Error** 阻断退出码非零；篇幅超限为 **Warning** 仅打印提醒不阻断）：

1. **注册表闭环（Error）**：技能目录下所有自研技能与清单中 `source="repo"` 节点双向一一对应；所有 `handoffs[].to` 指向清单中已存在节点。
2. **触发标志三端对齐（Error）**：清单 `invocation`、`SKILL.md` frontmatter `disable-model-invocation`、`agents/openai.yaml` 的 `policy.allow_implicit_invocation` 三方一致，且全员存在 `agents/openai.yaml`。
3. **总控与文档覆盖（Error）**：`README.md` 技能列表覆盖全部 `repo` 技能；`ask-knowledge` 主文件（选路区与模型推荐表）覆盖全部非 router 的 `repo` 技能与已登记的 `external` 节点。
4. **跨技能引用合法性（Error）**：任意 `SKILL.md` 中出现的自研技能标识引用（`mn-*` / `ob-*` / `ask-knowledge`）必须在清单中存在。解析规则须排除文件路径后缀（如 `.md` / `.py` / `.html` / `.json`）与已知非技能技术标识符（如 `mn-deck-jump`、`mn-outline`、`mn-todos`、`mn-anki`），确保零误报同时拦截真实拼写或改名断链。
5. **SSOT 防重复与路径指针有效（Error）**：任何 `owns_specs` 中声明的规范文件名不得出现在其他技能目录内；任意 `SKILL.md` 中指向 `~/.gemini/config/skills/<skill>/...` 的文件引用，在目标 `<skill>` 属于本仓库时必须真实存在（非 CI 模式下同步校验外部技能指针存在性）。
6. **目录卫生与篇幅预警**：技能目录内出现运行态文件（匹配 `*-state.json`）报 **Error**；同步脚本同步阶段亦排除 `*-state.json` 作为纵深防御。单篇 `SKILL.md` 行数超过 180 行输出 **Warning**（退出码仍为 0）。

### 6. 撰写规范与模板（Q10, Q15）
- 在仓库根建立 `AUTHORING.md` 与轻量模板（`SKILL.md` 模板与 `openai.yaml` 模板），不新增全局元技能。
- 明确规定自研技能统一使用中文正文（命令/路径/术语保留原文）与 **5 段式标准骨架**：
  1. Frontmatter（`name` / `description` / `disable-model-invocation` / 可选 `argument-hint`）
  2. 定位与边界（职责 + 读写边界 + 外部 SSOT 指针）
  3. 主流程（编号步骤 + 完成判据，分支重规则下沉 `references/`）
  4. 专属护栏（仅写本技能独有红线）
  5. 交接（下游技能、交付物与上下文策略）
- 目标篇幅 ≤150 行，180 行触发机检 Warning；通用 Agent 文档写作原则直接指读已安装的 `writing-for-agents`，不在 `AUTHORING.md` 重复展开。
- 附上“新建/修改技能 6 步操作清单”与 Phase 2 存量技能渐进迁移策略。

## Testing Decisions

### 测试原则
只测试治理守门对外的**可观测行为与退出码**（给定一个符合或违反契约的仓库目录结构，校验器是否准确放行、报错或输出预警），不绑定内部辅助函数实现细节或正则字面量。

### 单一测试接缝（Test Seam）
将现有自检脚本的核心检查入口参数化（允许传入自定义的仓库根目录与技能根目录），以此作为全系统最高层、唯一的自动化测试接缝。既支持通过命令行对真实仓库运行（含本地全量模式与 `--ci` 模式），也支持在单元测试中针对临时构造的隔离夹具目录运行。

### 被测模块与覆盖范围
在仓库根新增基于 Python 3.9 标准库 `unittest` 的测试套件（并接入自检脚本自动执行，从而在本地 pre-commit 与 GitHub Actions CI `--ci` 模式中同时生效），覆盖以下端到端场景：
- **正向基线**：完全合规的最小夹具仓库通过全部检查，零错误、零预警。
- **Gate 1（注册表闭环）**：技能目录漏登清单、清单多出幽灵技能、`handoffs` 指向不存在技能，均报错。
- **Gate 2（触发三端对齐）**：`invocation` 与 `SKILL.md` 不一致、缺少 `agents/openai.yaml`、`allow_implicit_invocation` 反向漂移，均报错。
- **Gate 3（总控与文档覆盖）**：`README.md` 漏列仓库技能、`ask-knowledge` 路由区或模型表漏列某个技能或外部节点，均报错。
- **Gate 4（跨技能引用合法）**：`SKILL.md` 拼错技能名（如 `ob-glosary`）报错；合法文件名（如 `mn-output-contract.md`）与非技能标识符（如 `mn-deck-jump`）不误报。
- **Gate 5（SSOT 防重复与指针有效）**：兄弟技能目录出现 `owns_specs` 同名副本报错；指向不存在的 `~/.gemini/config/skills/<repo-skill>/references/missing.md` 报错。
- **Gate 6（卫生与篇幅预警）**：技能目录存在 `foo-state.json` 报错；`SKILL.md` 为 185 行时输出 Warning 且退出码仍为 0。

### 既有测试先例
仓库内各技能已广泛采用 Python 3.9 标准库 `unittest`（`skills/*/scripts/test_*.py`），由自检脚本统一发现并执行。新增的治理自检测试套件沿用完全一致的 `unittest` 风格与零第三方依赖标准。

## Out of Scope

- **Phase 2 存量技能正文重写**：除本次必须修复漂移的 `ask-knowledge`（以及 3 个技能的 frontmatter 触发标志微调）外，其余 13 个存量技能的正文不在此阶段按 5 段骨架全量重写，留待后续迭代到对应技能时渐进迁移。
- **第三方技能治理或大规模裁剪**：仓库外 40 余个第三方/通用技能不纳入 `skill-graph.json` 契约体系（`socratic-tutor` 与 `deep-research` 仅登记接入契约，不修改其上游源码）。
- **代码生成或 DSL 编排器**：不引入从 JSON/YAML 自动生成 `SKILL.md` 或路由表的构建管线。
- **新增全局元技能**：不在 `~/.gemini/config/skills/` 新增如 `/skill-forge` 之类的治理技能。
- **技能间 Python 公共代码库重构**：不在此阶段合并或重写各技能已有的业务 Python 脚本（如 `mn-bridge`、`mn-distill`、`mn_live_query.py` 的底层桥接实现）。

## Further Notes

- **当前工作区未提交变动注意**：执行前仓库已存在 `ob-glossary` 接入相关的未提交修改（含删除 `ob-capture-spark` 旧术语副本、更新 `README.md` 与多个 OB 技能）。执行各 Ticket 时应基于当前工作树增量推进，切勿覆盖或回退已有的 `ob-glossary` 改动。
- **Vault 写入纪律**：涉及修改 Obsidian Vault 根目录 `AGENTS.md` 的 Ticket 必须严格遵循库内写入纪律——先向用户展示变更预览，获确认后再落盘并回读验证。
- **执行节奏**：后续拆分出的 7 张 Ticket 按“先建契约与补齐数据 → 再开启严格机检 → 最后落地撰写手册、瘦身 Vault 入口与全量验收”的 expand–contract 顺序组织，确保每张 Ticket 结束时自检全部保持绿灯。
