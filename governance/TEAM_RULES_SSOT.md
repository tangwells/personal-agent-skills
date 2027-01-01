# 全团队公共规则唯一真相源（Team Rules SSOT）

> **权威位置**：`~/Developer/agent-skills/governance/TEAM_RULES_SSOT.md`（Git 版本管理，仓内相对路径 `governance/TEAM_RULES_SSOT.md`）。  
> **机器路由表**：[`governance/RULE_ROUTING_TABLE.json`](RULE_ROUTING_TABLE.json)（零第三方依赖，供各 Bot `MEMORY.md` 单行指针与周度只读记忆扫描脚本引用）。  
> **批复依据**：主人于 2026-12-31 在 Item 168 的 `Needs you` 卡片确认全部 3 项口径。  
> **脱敏红线**：本文件与路由表严禁出现本机绝对用户路径、真实姓名、公司内部专词、私有 Bot UUID 或任何凭据/Token。

## 规则总览

| Rule ID | 规则名称 | 锚点 | 适用范围 | `SOUL.md` 同步对象 |
| --- | --- | --- | --- | --- |
| `TR-001` | 执行类模型分层规范 | `#tr-001-model-tiering` | 全团队 11 Bot | — |
| `TR-002` | 主聊天缓存治理与跨 Bot 上下文隔离规范 | `#tr-002-context-isolation-cache` | 全团队 11 Bot | — |
| `TR-003` | 按需 `/in-your-own-words` 规范 | `#tr-003-on-demand-in-your-own-words` | 全团队 11 Bot | — |
| `TR-004` | 跨 Bot 派单原文传递与软硬边界分离规范 | `#tr-004-verbatim-handoff-boundaries` | 全团队 11 Bot | `小秘`、`项目管理主管`、`工程主管`、`知识管理主管` |
| `TR-005` | Bot 记忆极轻化与周度记忆洁净巡检规范 | `#tr-005-lightweight-memory-hygiene` | 全团队 11 Bot | — |
| `TR-006` | 单 Spec 多次返工结案后主动触发 `/retro` 规范 | `#tr-006-post-close-retro-trigger` | `工程主管`、`工程质检官` | `工程主管` |

---

<a id="tr-001-model-tiering"></a>
## TR-001 执行类模型分层规范

- **核心条款**：
  - 执行类任务默认使用 **Gemini Helium（`medium`）**。
  - **停止使用 Codex DeepSeek**。
  - 复杂排障与高难重构按需升级至 **`high`**。
  - **严禁使用 `xhigh`**。
- **例外与边界**：
  - 本规则仅约束执行类任务模型路由；盲审、签章与门禁分级继续遵循工程/知识 QA 门禁契约（如 `~/Developer/AGENTS.md` 与 `~/.config/engineering-qa/CONTRACT.md`）。

---

<a id="tr-002-context-isolation-cache"></a>
## TR-002 主聊天缓存治理与跨 Bot 上下文隔离规范

- **核心条款**：
  - 跨 Bot `handoff` / `question` 默认使用 **`--chat new`**（独立子会话），保护对方主聊天缓存与上下文卫生。
  - 主聊天遇到重活时自转独立子会话执行，不在主聊天堆叠长链路过程输出。
  - 跨 Bot `reply` 正文精简为 **3–8 行结论 + 产物路径**，长报告落盘文件或挂载至对应 Item，严禁全文贴入。
  - 每日 **03:00–03:30** 由 **`财务主管`** 执行 **0-Token 阈值脚本**错峰清理。
- **例外与边界**：
  - 仅在明确指定已有 **`--item`** 或明确追问已有 **`--chat`** 时例外，允许复用对应会话。

---

<a id="tr-003-on-demand-in-your-own-words"></a>
## TR-003 按需 `/in-your-own-words` 规范

- **核心条款**：
  - `/in-your-own-words` **不再默认启用**。
  - 仅在主人**显式调用**或明确要求先复述主干时执行。
- **例外与边界**：
  - 常规对话、任务派单与技术执行直接进入核心工作流，不强制前置复述步骤。

---

<a id="tr-004-verbatim-handoff-boundaries"></a>
## TR-004 跨 Bot 派单原文传递与软硬边界分离规范

- **核心条款**：
  - 跨 Bot 派单必须**原样附带**主人原始需求或批复原文。
  - 派单内容必须显式拆分为以下两栏：
    - **硬边界（必守约束与规范/Skill 路径）**：不可妥协的验收条件、红线与权威路径。
    - **参考启发（可选思路、非硬约束）**：仅作思路提示，下游可自主决定是否采纳。
  - **严禁上游协调层擅自改写、加码，或把「参考启发」翻译成强制指令。**
  - 本规范须同步写入协调层 4 个 Bot 的 **`SOUL.md`**：`小秘`、`项目管理主管`、`工程主管`、`知识管理主管`。
- **例外与边界**：
  - 下游执行方若发现硬边界之间冲突或不可行，须停机上报阻塞并附上原文依据，严禁静默改写口径。

---

<a id="tr-005-lightweight-memory-hygiene"></a>
## TR-005 Bot 记忆极轻化与周度记忆洁净巡检规范

- **核心条款**：
  - 各 Bot `MEMORY.md` **只留专属单行事实 + SSOT 路由指针**，禁止重复铺写本文件已收口的公共规则正文。
  - 统一单行指针模板见 [`governance/RULE_ROUTING_TABLE.json`](RULE_ROUTING_TABLE.json) 的 `memory_pointer_template`。
  - 周度记忆洁净巡检并入 **`财务主管`** **周一 10:00** 周度审计。
  - 巡检先运行**只读脚本**扫描全团队记忆（依据 `dedup_keywords` 识别重复铺写条目），再输出 **`Needs you`** 清单。
  - **严禁任何 AI 盲删**，仅在主人拍板后执行归档或清理。
- **例外与边界**：
  - 公共规则发生变更时，只在本仓库 SSOT 与路由表完成单一源修改；各 Bot 记忆仅维持指针有效。

---

<a id="tr-006-post-close-retro-trigger"></a>
## TR-006 单 Spec 多次返工结案后主动触发 `/retro` 规范

- **核心条款**：
  - **触发阈值**（满足任一即触发）：
    1. 同一 Spec / 功能链条累计返工或追加 FIX 轮次 **≥ 3 轮**；
    2. 触发满 2 轮 `RED_ESCALATE` 后仍需追加修复；
    3. 同一类阻塞缺陷在返工中**重复出现 ≥ 2 次**。
  - **触发时机**：不在返工途中打断交付（途中仅由质检官在退回清单标明同类联查项）；在该 Spec **最终签章 `PASS` 结案（或红灯中止）后立即异步**由 `工程质检官` 向 `工程主管` 发 `--chat new --type handoff` 触发定向 `/retro`。
  - **递归深度上限 = 1（防循环熔断）**：仅业务/特性 Spec 触发第 1 层结案后异步定向 `/retro`；若该 `/retro` 加固票（或由 `/retro` 衍生的 FIX 票）本身再触及轮次/红灯/复发阈值，**不再自动链式派发第 2+ 层独立 `/retro` 代码加固**，仅在台账标注并归并至**每周一 09:00** Shift Left 周报做轻量化审视。
  - **去重机制**：已结案即时触发 `/retro` 的链条在台账/笔记标明，**每周一 09:00** Shift Left 周报自动去重不重复派单。
  - 本规范适用于 `工程主管` 与 `工程质检官`，并须同步固化至 `~/Developer/AGENTS.md` 及 `工程主管` 的 **`SOUL.md`** 相关条目。
- **例外与边界**：
  - 返工途中严禁中途打断交付发起 `/retro`；仅做退回清单同类联查标注，待结案或红灯中止后再异步触发。
  - **唯一突破深度上限例外**：命中真实生产故障或安全漏洞时不受递归深度上限（= 1）限制，允许继续触发定向 `/retro` 代码加固。

---

## 全团队 11 Bot 角色与分层清单

| 角色名 | 分层 | 适用规则 |
| --- | --- | --- |
| `小秘` | `coordination` | `TR-001`, `TR-002`, `TR-003`, `TR-004`, `TR-005` |
| `项目管理主管` | `coordination` | `TR-001`, `TR-002`, `TR-003`, `TR-004`, `TR-005` |
| `工程主管` | `coordination` | `TR-001`, `TR-002`, `TR-003`, `TR-004`, `TR-005`, `TR-006` |
| `知识管理主管` | `coordination` | `TR-001`, `TR-002`, `TR-003`, `TR-004`, `TR-005` |
| `财务主管` | `operations` | `TR-001`, `TR-002`, `TR-003`, `TR-004`, `TR-005` |
| `算法工程师` | `execution` | `TR-001`, `TR-002`, `TR-003`, `TR-004`, `TR-005` |
| `IE工程师` | `execution` | `TR-001`, `TR-002`, `TR-003`, `TR-004`, `TR-005` |
| `前端工程师` | `execution` | `TR-001`, `TR-002`, `TR-003`, `TR-004`, `TR-005` |
| `MN与Anki负责人` | `execution` | `TR-001`, `TR-002`, `TR-003`, `TR-004`, `TR-005` |
| `工程质检官` | `qa` | `TR-001`, `TR-002`, `TR-003`, `TR-004`, `TR-005`, `TR-006` |
| `知识质检官` | `qa` | `TR-001`, `TR-002`, `TR-003`, `TR-004`, `TR-005` |

## 变更与验收

1. 修改公共规则时，须同步更新本文件与 `governance/RULE_ROUTING_TABLE.json`，保持 `rule_id`、标题与 HTML 锚点严格 1:1 对齐。
2. 每次变更运行 `bash scripts/check.sh`（含 `tests/test_team_rules_ssot.py` 校验）通过后再提交。
3. 严禁在本仓库内直接读写 `~/.orca/bots/`、`MEMORY.md` 或 `CC Switch` 运行目录；下游同步由对应负责人按流程执行。
