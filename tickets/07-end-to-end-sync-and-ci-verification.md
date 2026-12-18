# 07: 全量同步、本地 pre-commit 与 CI 端到端闭环验收

**What to build:** 完成全部治理变更的运行时同步与端到端闭环验证，确认本地完整校验、GitHub Actions CI 模式（Python 3.9）与 Git pre-commit 钩子均全绿放行，确保整套技能治理底座正式进入日常可严格执行的稳态。

**Blocked by:** 04: 扩展 check_skills.py 六项治理守门并建立单元测试套件, 05: 编写仓库级 AUTHORING.md 撰写规范、标准模板并更新 README 入口, 06: 瘦身 Obsidian AGENTS.md 并切换为单一总控与契约指针

**Status:** done

- [x] 执行全量同步脚本（`sync_to_cc_switch.sh`），确认全部 14 个自研技能与更新后的 `check_skills.py` 无漂移同步至 CC Switch 运行时目录，且运行态 `*-state.json` 文件未被带入同步目录。
- [x] 运行 `python3 ~/Developer/agent-skills/check_skills.py`（本地全量模式）：全部技能单测、新增治理守门单测、软链、相对路径、语法编译、同步漂移及 6 项治理守门均返回 0 Error。
- [x] 运行 `python3 ~/Developer/agent-skills/check_skills.py --ci`（CI 模式）：零依赖本地环境路径，返回退出码 0，且确认 `.github/workflows/check-skills.yml` 无需修改或已适配新测试套件。
- [x] 验证本地 `.githooks/pre-commit` 在实际提交检查流程中能够正常触发新守门并全部通过。
- [x] 复核 `spec.md` 中全部 15 条 User Stories 与 Out of Scope 边界均已满足（Phase 2 存量正文未越界重写），输出最终验收报告并标记各 Ticket 完成。
