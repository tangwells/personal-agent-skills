# 04: 扩展 check_skills.py 六项治理守门并建立单元测试套件

**What to build:** 对现有自检脚本进行测试接缝重构，落地 6 项跨技能治理静态守门（注册表闭环、触发三端对齐、总控与文档覆盖、跨技能引用合法性、SSOT 防重复与指针有效、目录卫生与篇幅预警），并编写覆盖全部正向、报错与预警场景的 Python 3.9 标准库 `unittest` 测试套件，接入本地 pre-commit 与 GitHub Actions CI 自动执行。

**Blocked by:** 01: 建立 skill-graph.json 全局契约清单与技能目录卫生治理, 02: 统一 14 个自研技能的触发模式与 agents/openai.yaml 三端对齐, 03: 重构 ask-knowledge 渐进披露分层并补齐路由、模型表与外部适配契约

**Status:** done

- [x] 校验脚本的核心检查函数支持传入自定义的仓库根目录与技能目录路径，在不破坏现有命令行参数（`--filter`、`--ci`、`--skip-cc-sync`）的前提下建立单一可测试接缝。
- [x] **Gate 1（注册表闭环，Error）**：校验技能目录与 `skill-graph.json` 中 `source="repo"` 节点双向一一对应，且全部 `handoffs[].to` 均指向清单内存在节点。
- [x] **Gate 2（触发标志三端对齐，Error）**：校验 `skill-graph.json` 的 `invocation`、`SKILL.md` 的 `disable-model-invocation`、`agents/openai.yaml` 的 `policy.allow_implicit_invocation` 三端一致，且全员存在 `agents/openai.yaml`。
- [x] **Gate 3（总控与文档覆盖，Error）**：校验 `README.md` 覆盖全部 `repo` 技能，且 `ask-knowledge` 的选路区与模型推荐表覆盖全部非 router 的 `repo` 技能与 `external` 节点。
- [x] **Gate 4（跨技能引用合法性，Error）**：校验任意 `SKILL.md` 中引用的 `mn-*` / `ob-*` / `ask-knowledge` 技能名均在清单中登记；对带文件后缀的文件名及已知非技能技术标识符（如 `mn-deck-jump`、`mn-outline`、`mn-todos`、`mn-anki`）零误报。
- [x] **Gate 5（SSOT 防重复与路径指针有效，Error）**：校验 `owns_specs` 声明的规范文件名不得在其他技能目录出现同名副本，且 `SKILL.md` 指向本仓库技能的 `~/.gemini/config/skills/<skill>/...` 路径指针全部存在（非 CI 模式下同步校验外部技能指针）。
- [x] **Gate 6（卫生与篇幅红线）**：技能目录内存在 `*-state.json` 报 **Error** 阻断；单篇 `SKILL.md` 超过 180 行输出 **Warning** 但退出码保持 0。
- [x] 在仓库根新增 Python 3.9 标准库 `unittest` 测试套件（无第三方依赖），针对隔离临时夹具仓库覆盖正向基线以及全部 6 项守门的失败/预警用例，并由 `check_skills.py` 在本地与 `--ci` 模式下自动发现并执行。
- [x] 在真实仓库上执行 `check_skills.py`（本地与 `--ci` 模式）全部通过，零 Error。
