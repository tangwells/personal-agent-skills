---
name: ob-area-audit
description: 执行 Obsidian 多 Area 活基线只读巡检、跨领域语义复核与人审签核熔断。
disable-model-invocation: true
argument-hint: "weekly | monthly | quarterly（或指定 Area ID 进行签核/熔断）"
---

# Obsidian Area 治理巡检与签核

规则权威定义在 [`07_Resource/Area治理设计.md`](07_Resource/Area治理设计.md)；本技能负责执行只读巡检、跨领域语义复核与人审受控写回。

## 1. 定位库并运行只读确定性扫描

定位当前 Obsidian vault 与巡检模式（默认 `weekly`，可选 `monthly` / `quarterly`）。从 Vault 根目录直接运行只读脚本完成四类确定性检查（基线超期与伪活跃、双源回写拦截、`depends_on` 联动初筛、季度决策趋势与孤儿标签）：

```sh
python3 ~/.gemini/config/skills/ob-area-audit/scripts/audit_areas.py --vault "<vault路径>" --mode <weekly|monthly|quarterly> --json
```

**完成条件**：脚本以 0 退出码返回结构化 JSON，且未修改任何 Vault 文件。

## 2. 跨 Area 候选对的 AI 语义复核

仅当 `cross_area_candidates` 非空时，只读读取命中对的上下游基线正文，判断上游变更是否对下游构成实质口径或约束冲突：
- 无关微调：在简报中跳过（对话里一句带过已过滤原因）；
- 实质冲突：保留到异常简报，附具体冲突点与建议修订动作。

**完成条件**：全部 `cross_area_candidates` 均已完成只读正文核对并给出过滤或保留结论。

## 3. 呈报绿灯静音简报与人审拍板

向用户呈报单页简报：正常 Area 折叠为一行 `🟢 绿灯静音` 汇总，仅展开亮灯项（🔴 回写阻断 / 🔴 红灯熔断 / ⚠️ 伪活跃 / 🟡 黄灯观察 / 🟡 依赖断链 / 🔀 跨 Area 冲突）及对应待拍板选项（签核续期、回写基线、`baseline_writeback: exempt|done` 豁免、或红灯移入 `10_Archive/Area/`）。

**完成条件**：单页异常简报已呈报，且每项亮灯均有明确的待人类拍板动作。

## 4. 受控写回（预览 → 确认 → 回读）

- **简报落盘**：用户确认后，将单页异常简报追加或更新至当周周志 `06_日志/YYYYWww.md` 的 `## Area 巡检简报` 区块（保持 Agent Deck 托管区不动）。
- **签核 / 豁免 / 熔断写入**：仅在用户明确拍板并确认预览 diff 后写入对应基线（刷新 `human_verified_at` 并追加 `## 签核与决策日志`）、项目/假设（写 `baseline_writeback`）或归档文件，写后立即回读校验。

**完成条件**：所有获批修改均已完成预览确认、写入与回读校验，未获批的基线文件保持只读未改动。
