# 常青课题膨胀诊断与受控拆分 SOP（split-sop）

本文件是 `ob-topic-output` 处理 `05_Study/` 单篇课题膨胀与受控拆分的执行细则，配合 `ob_study_lint.py`、`ob_mn_sync_check.py`、`ob_topic_apply.py` 与 `socratic_ir.py` 使用。

---

## 1. 两阶段膨胀诊断

### 阶段 1：零 Token 量化初筛（`ob_study_lint.py --only bloat`）

```sh
python3 ~/.gemini/config/skills/ob-topic-output/scripts/ob_study_lint.py \
  --only bloat \
  --warn-h2 5 --red-h2 7 \
  --warn-chars 7000 --red-chars 10000 \
  --max-roots 5 \
  --json-out /tmp/ob-bloat.json
```

- **扫描范围**：仅 `05_Study/` 中 `状态 ∈ {生长中, 常青}` 的笔记；自动排除 `雏形`、围栏代码块/数学块，以及标题匹配 `开放问题|参考资料|相关笔记|延伸阅读|变更记录|版本记录` 的收尾节。
- **包含位置**：`--only bloat` 也可经 `--only all` 或 `--only quality` 一并输出。
- **阈值与级别**：
    - **红灯（`red`）**：`h2_core ≥ 7` 或 `body_chars ≥ 10000`；
    - **黄灯（`yellow`）**：`h2_core ≥ 5` 或 `body_chars ≥ 7000` 或 `mn_roots > 5`；
    - **豁免（`waived`）**：命中有效 `split_waiver` 且未越界。
- **JSON 结构**：新增 `bloat: {red, yellow, waived}`，供周期巡检（周一 09:00 `每周知识库只读巡检`，绿灯静音，仅亮灯时单列「课题膨胀诊断」区块）直接读取 H2 骨架。
- **`split_waiver` 豁免规则**：
    - 兼容两种 frontmatter 写法：
        - 单行字符串：`split_waiver: "原因 (h2=5, chars=6483, 2026-12-27)"`
        - YAML 映射：
            ```yaml
            split_waiver:
              reason: "高内聚闭环框架"
              h2: 5
              chars: 6483
              date: 2026-12-27
            ```
    - **静音条件**：仅当 `h2_core < base_h2 + 2` **且** `body_chars < int(base_chars * 1.3)` 时归入 `waived`；一旦任一指标越界即自动重新唤醒并标记 `waiver_expired: true`。

### 阶段 2：Gemini Neon 语义内聚度复核

仅对阶段 1 亮灯（`red` / `yellow` 或 `waiver_expired: true`）候选读取 H2 骨架做语义复核，只给出两种建议之一：

- **建议豁免（`split_waiver`）**：各 H2 紧密围绕同一核心机制构成闭环框架，拆开会破坏理解；经主人确认后写入带基线的 `split_waiver`。
- **建议拆分**：H2 骨架已混装 ≥ 2 个可独立引用的机制簇或上位领域总纲下的多套子机制；进入第 3 节产出拆分蓝图。

---

## 2. 默认拓扑与 MN 绑定规则

- **平级拆薄（默认）**：混装多个独立机制的课题默认平级拆分——原 `S` 编号收窄保留最核心的一簇，其余簇拆出独立 `S` 编号课题并相互行内双链。
- **精炼路由枢纽（仅上位总纲）**：仅宽泛领域总纲/概念域（如 `S26Q4_026 运筹学`）保留原篇作为精炼路由枢纽，把具体机制拆为独立子篇。
- **子篇默认属性**：
    - `状态: 生长中`（未经主人拍板禁止直写 `常青`）；
    - 默认继承原篇 `publish` 值（如需覆盖，须在蓝图显式声明）；
    - 图片直接复用 `01_附件/image/` 既有文件，不重复拷贝；
    - `## 开放问题` 条目按主题随迁至对应课题（原篇不保留已迁走簇的孤立问题）。
- **MN 绑定与同根去重**：
    - `mn_roots` **优先直接绑定 MN 已有子分支节点 UUID**（能精确隔离对应子树）；
    - 允许多个兄弟课题共享同一 `mn_roots` UUID：`ob_mn_sync_check.py` 会自动按 `group_covered = union(cited_uuids | ignored_uuids)` 做联合已引卡去重，并在紧凑输出中按 `同根共享课题组` 聚合全组均未引用的新卡；同时 `broken_links`、`mn_cited_digest` 与 `cited_conflicts` 仍严格按单篇独立核查；
    - **零自动改写 MN**：本流程绝不自动修改 MarginNote 知识树；确需拆分或重排 MN 分支时，登记为 `[MN待办]` 交由 `mn-zettelkasten` / `mn-audit` 处理。

---

## 3. 第一步：主人拍板拆分蓝图模板

执行拆分前，先向主人提交精炼蓝图并取得明确批准引用（`ownerApprovalRef`）：

```markdown
## 拆分蓝图：<sourceTopic> <原标题>

- **量化指标**：`h2_core=<n>`、`body_chars=<m>`、`mn_roots=<k>`（触发：`red` / `yellow` / `waiver_expired`）
- **拓扑选择**：平级拆薄 / 精炼路由枢纽（理由：...）
- **审批引用（待拍板）**：`ownerApprovalRef`（如 `chat:<id>@YYYY-MM-DD`）

### 目标课题规划
| 编号 | 标题 | `aliases` | `tags` | `publish` | `mn_roots` | 保留/迁入定位 |
| --- | --- | --- | --- | --- | --- | --- |
| `<sourceTopic>` | ... | ... | ... | 继承 | ... | 原篇核心簇 / 路由枢纽 |
| `<S_new1>` | ... | ... | ... | 继承 | ... | 新独立机制簇（状态：`生长中`） |

### H2 迁移映射
| `fromTopic` | `oldH2` | `toTopic` | `newH2` | `rewritten` | 备注 |
| --- | --- | --- | --- | --- | --- |
| `<sourceTopic>` | 原 H2 标题 | `<S_new1>` | 目标 H2（≤28 字） | `false` / `true` | 标记蓝图是否改写标题；仅用于正文/反链迁移，不迁移逐 H2 掌握度 |

### 文件级双链修正（`fileLinkOverrides`，默认保留 `[[S_old]]`）
| `file` | `oldLink` | `newLink` | 语义错位理由 |
| --- | --- | --- | --- |
| `04_Project/.../xxx.md` | `[[S_old|...]]` | `[[S_new1|...]]` | 语境仅指代拆出的机制 |

### 随迁事项
- `## 开放问题` 去向：逐条列明归属课题
- `explicitlyDroppedMnIds`：默认 `[]`（若有确认丢弃的 MN UUID 必须逐一列出原因）
- `[MN待办]`：可选记录待 MN 侧整理的子分支结构债
```

### `split-manifest.json` Schema v1

批准后将映射固化为 `<artifact dir>/scratch/split-manifest.json`：

```json
{
  "schemaVersion": 1,
  "sourceTopic": "S26Q4_055",
  "targetTopics": ["S26Q4_055", "S26Q4_065", "S26Q4_066"],
  "ownerApprovalRef": "chat:<id>@2026-12-27",
  "h2Moves": [
    {
      "fromTopic": "S26Q4_055",
      "oldH2": "旧主张句",
      "toTopic": "S26Q4_065",
      "newH2": "新主张句",
      "rewritten": false
    }
  ],
  "fileLinkOverrides": [
    {
      "file": "04_Project/P26_3/P26_3.md",
      "oldLink": "[[S26Q4_055|...]]",
      "newLink": "[[S26Q4_065|...]]"
    }
  ],
  "explicitlyDroppedMnIds": []
}
```

---

## 4. 第二步：受控执行顺序

严格按以下顺序推进，不得跳步：

1. **拍镜快照**：调用 `obsidian-mirror` 技能（`sync_mirror.sh`）拍摄单向镜像快照，留作灾备基线。
2. **暂存拆写与清单**：将 `sourceTopic` 与全部 `targetTopics` 的完整草稿一次性写入 `<artifact dir>/scratch/staged/<S编号>.md`，同步落盘 `split-manifest.json`（确认正文 `H2 ≤ 28 字`、4 空格嵌套列表、无未授权 `常青`、图片复用 `01_附件/image/`）。若涉及大批量多篇课题拆分或批量整理且需委派子代理，严守 **单个 subagent ≤ 30 步** 硬上限——按章节/子篇或每 10–15 条拆分为独立短批次、精简输入上下文；L2 脚本/批量辅助任务默认调用 **Codex `deepseek-flash`**（`--agent codex --model deepseek-flash --effort high`，严禁 `deepseek-v4-pro` 与 `xhigh`）；同一知识 Ticket 的 R1 黄灯后，R2 修复自动回退 **`Gemini Helium (Medium)`** 一次修过。
3. **交 `知识质检官` 隔离盲审与签章**：以 `--chat new` 净窗提交暂存稿（含 `staged_sha256`）、`split-manifest.json`（计算 `splitManifestSha256`）、批准蓝图与 MN 证据包（含 `publish: true` 篇自动升 **Neon High** 做公网脱敏专检）。多篇拆分必须为每个目标课题分别签发 `<stem>.qa-verdict.json` + `.sig`（目录形式传给 `--qa-verdict <dir>`），且**每份 verdict 均须绑定**：
    - `artifactSha256 == staged_sha256`
    - `packetSha256 == splitManifestSha256`（由 `ob_topic_apply.py` 通过 `expected_packet_sha256` 强制校验，防止签章后篡改 `split-manifest.json`）
    红灯命中升级 `知识质检官` Home Chat 弹 `Needs you`。
4. **预演（`--dry-run`）**：先只读核对受影响的外部反链文件数、替换数与硬门禁状态：
    ```sh
    python3 ~/.gemini/config/skills/ob-topic-output/scripts/ob_topic_apply.py \
      --staged-dir <artifact dir>/scratch/staged \
      --split-manifest <artifact dir>/scratch/split-manifest.json \
      --qa-verdict <verdict 目录（多篇拆分必填目录）> \
      [--qa-sig <qa-verdict.json.sig>] \
      [--source-skill ob-topic-split] \
      [--owner-approval-ref <ref>] \
      [--backup-dir <自定义备份目录>] \
      --dry-run
    ```
    - 传入 `--split-manifest` 时 `--source-skill` 默认为 `ob-topic-split`；`--owner-approval-ref` 未显式传参时默认读取 manifest 内的 `ownerApprovalRef`。
5. **正式验签落盘与全库迁链**：移除 `--dry-run` 执行正式落盘：
    ```sh
    python3 ~/.gemini/config/skills/ob-topic-output/scripts/ob_topic_apply.py \
      --staged-dir <artifact dir>/scratch/staged \
      --split-manifest <artifact dir>/scratch/split-manifest.json \
      --qa-verdict <verdict 目录（多篇拆分必填目录）> \
      [--qa-sig <qa-verdict.json.sig>] \
      [--source-skill ob-topic-split] \
      [--owner-approval-ref <ref>] \
      [--backup-dir <自定义备份目录>]
    ```
    - **自动硬门禁与签章语义**：
        - 多篇拆分必须传 `--qa-verdict <dir>`，每个目标课题独立提供 `<stem>.qa-verdict.json` + `.sig`；校验 Ed25519 签名、`artifactSha256 == staged_sha256` 精确匹配，以及 `packetSha256 == splitManifestSha256`（`expected_packet_sha256` 强绑定，签章后任何 `split-manifest.json` 改动均触发 `PACKET_SHA_MISMATCH` 并 `exit 2` 阻断）；
        - 仅对 manifest 的 `sourceTopic` 自动豁免 `allow_major_refactor`、仅对 `targetTopics` 自动豁免同根 `allow_duplicate_topic`，记账 `overrideUsed: false`；
        - 在 `write-events.jsonl` 的 `meta` 写入 `sourceSkill: "ob-topic-split"`、`ownerApprovalRef`、`splitManifestSha256` 与 `rewrittenBacklinkFiles`；
        - **零丢卡硬门禁（`SPLIT_MN_CARD_LOSS`）**：原 `sourceTopic` 全部有效 `marginnote4app://` UUID 减去目标合并集与 `explicitlyDroppedMnIds` 后必须为空，否则 `exit 2` 阻断；
        - 保留其余既有硬门禁（私有脱敏词表零命中、禁无授权写 `常青`、`H2 ≤ 28 字`、4 空格嵌套列表、`mn_cited_digest` 等）。
    - **全库 `#H2` 反链自动重写**：扫描活目录 `03_Area`、`04_Project`、`05_Study`、`06_日志`、`07_Resource`、`08_假设`（跳过 `.obsidian`、`.trash`、`01_附件`、`Agent Deck`、`10_Archive`），按 `h2Moves` 重写 `[[fromTopic#oldH2]]` 并保留 `|alias`，同时应用 `fileLinkOverrides`；被改写的外部文件落盘前统一备份至 `<backup-dir>/backlinks/<relpath>`；写后校验 `broken_h2_links == 0`，失败自动回滚。
6. **迁移课题级 Socratic / `orca-ir-queue` 状态**：
    ```sh
    python3 ~/.gemini/config/skills/ask-knowledge/scripts/socratic_ir.py migrate-split \
      --manifest <artifact dir>/scratch/split-manifest.json \
      [--vault <path>] [--today YYYY-MM-DD] [--dry-run] [--json]
    ```
    - 以原子写入维护 v4 课题级状态（`stage`、`startedAt`、`masteredAt`、`graduated*`、`savedState`），并经 `orca-ir-queue sync-batch` 更新队列；H2 主张每次由目标 Markdown 动态解析，不在状态文件中逐节保存分数或考评历史；
    - 新拆分目标建立 `stage=S2` 状态并继承父课题 `startedAt`（父为空则保持未开练）；已有目标状态完整保留，仅在自身 `startedAt` 为空或晚于父课题时回填更早的父 `startedAt`，防止已放行 Anki 卡回退；
    - 新建目标队列项继承源课题业务优先级（源无状态时按目标标签推导）；已开练项 `intervalDays=2`、排期为 `+2d`，未开练项为 `1` 天；已有目标队列项只同步标题/主题标签，不改其既有排期与优先级；
    - `rewritten` 仅描述正文 H2 标题/内容是否改写；本次迁移不据此复制、重置或重算任何逐 H2 掌握度。
7. **公开篇自动发布**：若任一目标课题为 `publish: true`（含更新与新建），按 `SKILL.md` 第 4 节执行 `publish_garden.py` 完成脱敏与签章双重校验后自动发布。
8. **拆后回读验收**：
    - 运行 `ob_study_lint.py --only bloat` 确认原篇与新篇均已退出亮灯（或符合预期）；
    - 运行 `ob_mn_sync_check.py --compact --only-new-cards` 确认同根联合去重正常、零断链；
    - 向主人汇报紧凑摘要（拆分结果、修改反链文件数、`broken_h2_links == 0`、Socratic 迁徙摘要、发布链接及可选 `[MN待办]`）。

---

## 5. `知识质检官` 盲审核查清单与回滚安全

### 质检核查要点
- `split-manifest.json` 含有效 `ownerApprovalRef`，`sourceTopic`/`targetTopics` 与 staged 文件集合严格一致；多篇拆分目录中每份 `<stem>.qa-verdict.json` 均绑定 `artifactSha256 == staged_sha256` 且 `packetSha256 == splitManifestSha256`。
- `explicitlyDroppedMnIds` 与蓝图一致，无非授权丢卡（零丢卡硬门禁 `SPLIT_MN_CARD_LOSS` 通过）。
- `rewritten: false` 的 H2 主张与核心论证确实未作实质改写；核查迁移报告只宣称课题级 `startedAt` 继承与既有状态保留，不虚构逐 H2 掌握度迁移。
- 每篇拆分后课题主题内聚、无重复堆砌、`H2 ≤ 28 字`、嵌套列表 4 空格缩进合规、无未经授权直写 `常青`。
- `publish: true` 篇通过 **Neon High** 公网脱敏专检且私有脱敏词表零命中。
- `fileLinkOverrides` 仅修正蓝图声明的语义错位文件级链接；`--dry-run` 预演无异常外部文件误改。

### 回滚与安全边界
- **课题文件备份**：`ob_topic_apply.py` 写前备份原 `sourceTopic` 及被覆写目标篇至 `<backup-dir>`（默认 `<vault>/.obsidian/backups/ob-topic-output/`）。
- **外部反链备份与自动回滚**：被改写的外部反链文件全部备份至 `<backup-dir>/backlinks/<relpath>`；写后 `broken_h2_links != 0` 时脚本自动回滚并退出非 0。
- **学习状态边界**：`socratic_ir.py migrate-split` 以原子写入落盘目标 `~/.local/state/orca-ir-queue/socratic-state/<topicId>.json` 并保留既有目标状态；源状态仅在源同时为目标时按上述继承规则更新，不删除其他课题状态。课题文件与反链回滚仍由 `ob_topic_apply.py` 的备份链负责。
- **库级兜底**：执行前已通过 `obsidian-mirror` 留存单向镜像快照；任何跨步异常可按备份目录逐层还原，绝不修改 iCloud 原库外未授权文件，也绝不自动改写 MarginNote。
