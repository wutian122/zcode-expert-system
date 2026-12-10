# ZES × Claude Code Desktop Ultracode 融合设计（草案）

> 日期：2026-12-09 ｜ 状态：**P0 已落地，P1-P3 待实施** ｜ 基线版本：v3.5.2
> 权威顺序：`config/workflow.json`（机器声明）> 本文（取舍理由）> `SKILL.md`（操作说明）。
> 本文只回答一件事：**如何让 Claude Code Desktop 的 Workflow（Ultracode）编排在派发子代理时调用 ZES 注册专家，并让整体流程仍走九阶段 + 门禁 + Bug 支路。**
>
> **2026-12-09 老板决策**：① 全量 32 域均可适配，但**安装时按域选择、域内可再选专家启用/禁用**（对齐 ZCode 安装器的按域安装语义）；② 部署位置 = **项目级 `.claude/agents/`**；③ 本适配层**只做 Claude Code 格式，不做 ZCode 格式适配**（ZCode 既有部署链不变）。

---

## 一、目标与边界

### 目标

1. Ultracode 的 `Workflow` 工具中，`agent()` 派发的子代理是 **ZES 注册专家**（331 位之一），不是 `general-purpose`。
2. 整体研发流程仍按 ZES 九阶段（S0 分诊 → … → S8 归档）裁剪执行。
3. 门禁仍由 `scripts/workflow_check.py` **机械核对**（rc=0/1/2 语义不变）。
4. Bug 任务仍走专项支路（根因 → 假设 → 双确认 → TDD）。

### 明确不做的

- **不把九阶段塞进一个 Workflow 脚本**。九阶段有 4 个 `stop_for_owner` 停机点（S1/S2/S7/S8）和 Bug 双确认，Workflow 不能中途与老板交互——必须按停机点分段，每段一个 Workflow 调用。
- **不让子代理写状态机/账本**。`SKILL.md` 的铁律是「唯一写者 = 主控」；Workflow 内 agent 只产出物与报告，账本、`tasks.md` 勾选、状态转移由主控在段间完成。
- **不改变 ZCode 主宿主定位**。这是新增的 Claude Code Desktop 编排适配层，不是恢复 2026-12-07 删除的三宿主安装分支。

---

## 二、现状梳理（融合前）

### 2.1 两轴正交（与宿主无关）

| 轴 | 实现 | 回答 |
|---|---|---|
| 规模轴 | `zcode_dev_workflow.py` | 走不走九阶段、走多长（readonly/light/medium/large/bug + `trim_matrix`） |
| 领域轴 | `zcode_expert_system.py` | 派哪一位专家（32 类 → `manager-<slug>` → 专家中文名） |

### 2.2 九阶段与门禁

S0 分诊 → S1 设计（停老板）→ S2 规格（停老板）→ S3 计划 → S4 基线（红时停）→ S5 实施（逐任务）→ S6 验证审查 → S7 交付（停老板）→ S8 归档（停老板）。
门禁 G0–G8b、七态状态机（`PENDING/IN_PROGRESS/REVIEW/NEEDS_FIX/BLOCKED/DONE/PARKED`，13 条转移）、证据分级 P1–P4。

### 2.3 守卫已经支持 Workflow 工具

`hooks/guard-dispatch.mjs` 的 `decideWorkflow()` **已实现**对内联 `script` 的静态校验：

- `scriptPath` / `name` → 一律拒绝（`workflow_script_path_or_name`）；
- 每个 `agent(...)` 必须带**字面量** `agentType`（变量插值拒绝，`workflow_nonliteral_agent_type`）；
- `agentType` 必须在白名单（`config/experts.json` 的 `name` + `config/categories.json` 的 `manager`）；
- `general-purpose` 复用 `degradeGate`（账本 + 签名锚点 + v3 + light/readonly）；
- `resumeFromRunId` → 拒绝（无法回读原 run）。

这是融合最重要的既有资产：**守卫本来就为「Workflow 派专家」设计了一半**。

### 2.4 关键接口事实（本次核验）

| 事实 | 证据 |
|---|---|
| 专家 `id` 全部为 ASCII 小写连字符（`expert-<domain>-<slug>`） | 遍历 `config/experts.json` 331 条，0 个非 `[a-z0-9-]` |
| 专家 `name` 是中文裸名（ZCode 的 `subagent_type`） | `agents/expert-*.md` frontmatter |
| Claude Code 自定义子代理 `name` 要求 lowercase-hyphenated（文档与实践一致），**不能直接用中文名** | Claude Code subagents 文档；需以 ASCII `id` 注册 |
| Claude Code 子代理注册源：`.claude/agents/`（项目级）、`~/.claude/agents/`（用户级）、插件 agents（名为 `<plugin>:<name>`） | Claude Code 文档 |
| Workflow `agentType` 与 Agent 工具 `subagent_type` 解析同一注册表 | Workflow 工具契约 |
| 全量 32 域 / 331 专家 + 32 经理，均可按域选择安装；九阶段仍只对 6 个工作流适配域生效（W11，与安装范围无关） | `config/experts.json`、`config/categories.json`、`workflow.json.applies_to` 实算 |
| 自定义 subagent 描述合计超 15,000 tokens 时 Claude Code 启动告警 | Claude Code 文档 |

---

## 三、融合架构

```
┌────────────────── Claude Code Desktop 会话（主控 = ZES Orchestrator）──────────────────┐
│                                                                                         │
│  ① S0 分诊（Bash）  python zcode_dev_workflow.py triage "<任务>" --files N --json        │
│       → scale + category + expert_name + top_candidates + workflow_applicable           │
│  ② 语义精判（主控亲自做）→ 定专家（build_dispatch_for_expert 可改判）                     │
│  ③ 渲染 Workflow 脚本（生成器把专家 id 写成字面量 agentType）                             │
│  ④ Workflow 调用（内联 script，args=分诊/计划数据）                                       │
│       ├─ phase('S1 设计')   agentType='expert-...'  → 返回设计草案文本（不落盘）          │
│       ├─ phase('S2 规格')   agentType='expert-...'  → OpenSpec 产物                      │
│       └─ ...                                                                             │
│  ⑤ 主控门禁（Bash） scripts/workflow_check.py --scale .. --root .. --json → rc 0/1      │
│  ⑥ 老板确认点（S1/S2/S7/S8）+ 状态机转移 + 账本写入（唯一写者 = 主控）                    │
│                                                                                         │
└─────────────────────────────────────────────────────────────────────────────────────────┘
                                │ agentType
                                ▼
┌───────────────── Claude Code 子代理注册表 ─────────────────┐
│  .claude/agents/<expert-id>.md      （项目级，推荐先做）     │
│  ~/.claude/agents/<expert-id>.md    （用户级，跨项目）       │
│  或插件 zcode-expert-system:<id>    （分发形态）             │
└────────────────────────────────────────────────────────────┘
```

### 3.1 分层交付

| 层 | 新增/改动 | 职责 |
|---|---|---|
| **L1 专家注册** | `scripts/claude-agents.js`（已落地） | `config/experts.json` + `agents/*.md` → `.claude/agents/<id>.md`（name=id，description=中文名+原描述，body 原文）；按域安装、域内专家级启用；注册表驱动卸载 |
| **L2 编排生成** | `scripts/workflow_emit.py` + `templates/workflows/*.js.tmpl`（已落地） | 按阶段段渲染 Workflow 脚本，专家 id 字面量化；渲染后自检与守卫同款约束 |
| **L3 门禁** | **零改动** | 主控每段后跑 `workflow_check.py`；G7 由主控执行 |
| **L4 守卫** | 增强 `hooks/guard-dispatch.mjs`（可选，第二阶段） | 白名单增加 expert `id`；`scriptPath` 允许但读取文件做静态校验；Claude Code hooks 配置 |
| **L5 文档** | README/CLAUDE.md 增补 | 说明 Claude Code Desktop 编排适配层；不改 ZCode 主宿主定位 |

### 3.2 专家导出规则

- `name` = 专家 `id`（如 `expert-engineering-backend-architect`）——Claude Code 合规，且与 ZCode 的 `_expert_id_for` 同源。
- `description` = `【专家：<中文名>】<原 description>`——保留中文可见名，Claude Code 自动委派信号仍可用。
- frontmatter 只写 `name` + `description`；ZCode 专有字段（`emoji`/`color`/`injectAgentsMd`）不写入。
- **安装模型（老板 2026-12-09 决策，2026-12-10 体验优化）**：全量 32 域都可安装；`install` 支持
  - 交互：领域多选（显示各域已装数）→ **选中后直接进入专家多选**（已装专家默认勾选、新领域默认全选，`a` 一键全选）→ 汇总确认；
  - 非交互：`--domains <slug,...>|all` + `--experts all|<id,...>`；无参数非 TTY 回退全量；
  - `show`：全量目录 + 已装标记（装前查 id）；`list`：已装清单（文件缺失有标记）；
  - 卸载：`uninstall` 交互（从已装清单选域/专家）或 `--domains/--experts`；非交互无参数**不默认全卸**，须 `--all`；
  - 安全：目标文件存在但不在注册表 → 默认跳过（可能是手写文件），`--force` 才覆盖；`--dry-run` 零写入。
- 生成清单 `.claude/agents/.zes-registry.json`：`id → {name, category, file}`，供生成器与守卫共用（单一映射源，防中文名↔ASCII 漂移）。
- **不入库**：`.claude/agents/`、`.claude/workflows/`、`.claude/worktrees/` 已加入 `.gitignore`（本地产物）；`.claude/settings.json` 等项目配置不在忽略范围，仍可提交。

### 3.3 路由侧接线（P0 已落地）

部署了 `.claude/agents/` 还不够：域路由的「已装领域」原本只读 ZCode 注册表
（`~/.zcode/expert-system/installed-domains.json`）。在 Claude Code 会话里它要么缺失
（契约=全量兼容，会放行未部署专家）、要么为空（会错误阻断全部领域），两种都与真实可派发集合脱节。

修法：`zcode_expert_system._claude_installed_domains()` 读
`<cwd>/.claude/agents/.zes-registry.json`，**存在即以其为已装领域集合**；
`zcode_dev_workflow._load_installed_domains()` 走同一分支，保证
`workflow_applicable` 与路由口径一致。测试把 `ZES_CLAUDE_AGENTS_REGISTRY`
指向**不存在的隔离路径**以禁用（`tests/conftest.py` autouse），让绿色不随开发机是否部署过专家漂移。
（不要用空串：Windows 的 CreateProcess 丢弃空值环境变量，triage 子进程会读到 None，
分支反而被启用——2026-12-09 实测踩到，`test_workflow_applicable` 两条用例变红。）

---

## 四、九阶段 → Workflow 映射

| 阶段 | 执行者 | Workflow 段 | agentType | 门禁 | 停机 |
|---|---|---|---|---|---|
| S0 分诊 | 主控（Bash `triage`） | — | — | G0 | — |
| S1 设计 | Workflow `s1-design` | 2–3 位领域专家并行出方案 → 综合 | 路由专家 id ×2–3 | G1 | ✅ |
| S2 规格 | 主控跑 `openspec_engine.py` + Workflow `s2-spec` | 专家填充 proposal/design/tasks/delta | 路由专家 id | G2 | ✅ |
| S3 计划 | 主控 + 单专家（Agent） | 可不走 Workflow | 路由专家 id | G3 | — |
| S4 基线 | 主控（Bash 基线测试） | — | — | G4 | 红时 |
| S5 实施 | Workflow `s5-implement` | **逐任务串行**：implementer → reviewer（异域） | 实施专家 id + `_pick_reviewer` 结果 id | G5 每任务 | — |
| S6 审查 | Workflow `s6-review` | 并行 2–N 位异域专家（只读） | 异域专家 id ×N | G6+G7 | — |
| S7 交付 | 主控（重测）+ 老板选交付方式 | 可派单专家做重测 | 路由专家 id | G8a | ✅ |
| S8 归档 | 主控 + `openspec_engine.py` | 可派专家审校 | 路由专家 id | G8b | ✅ |

### 4.1 S5 的串行实现（W1 约束）

`Workflow` 的 `pipeline()/parallel()` 会并行执行——用于 S5 会造成**多写者并发**，违反 W1「无 worktree 即无实施并行」。因此 S5 脚本用 `for` 循环顺序 `await agent(...)`，一个任务完整走完 implementer → reviewer 再进下一个。

### 4.2 角色契约注入

每个 agent 的 prompt 首段拼 `references/roles/<role>.md` 原文（与 ZCode 派发一致），并硬声明「流程契约优先于专家人格」（W6）。这些文本由生成器从模板读取，不手写副本。

### 4.3 主控职责保持不变

- 唯一状态写者：账本、`tasks.md` 勾选、状态转移。
- 亲跑验证：S4 基线、G7 验证、S7 重测由主控执行 Bash。
- 语义精判与低置信阻断：照 `SKILL.md` 第 4 步。
- 停机点确认：S1/S2/S7/S8 与 Bug 双确认由主控与老板交互。

---

## 五、Bug 支路 → Workflow 映射

| Bug 阶段 | 执行者 | Workflow 段 | 说明 |
|---|---|---|---|
| 入口分诊（7 类） | 主控 | — | `triage` 判 bug + 域路由 |
| Phase 1 根因调查 | Workflow `bug-investigate` | 3–4 位 investigator 并行：报错/堆栈阅读、复现确认、最近变更考古、调用链回溯 | 只读；结论带 `file:line` |
| Phase 2 模式分析 | 并入 investigator | 同仓相似代码对照 | 只读 |
| Phase 3 假设与验证 | Workflow `bug-solutions` | ≥2 位专家并行出方案：分级、副作用自查（下游/行为反转/组合影响/阻断级）、工作量、测试策略、回滚 | 调试技能全文内嵌；只读 |
| **双确认①：选方案** | 主控 ↔ 老板 | **Workflow 外** | 方案 A/B/C 未选不改码 |
| **双确认②：确认执行** | 主控 ↔ 老板 | **Workflow 外** | 「好的/OK」不算确认 |
| Phase 4 TDD 实施 | Workflow `s5-implement`（复用） | implementer → reviewer | RED → 最小修复 → 全绿 |
| P3 证据 | 主控 + Workflow `bug-evidence` | 跑 `workflow_check.py --scale bug`，只解释 `S3.BUG_EVIDENCE` 缺口并给出修复动作 | 9 个证据位与 `workflow_check.BUG_EVIDENCE_TOKENS` 同源 |

---

## 六、结构性冲突与取舍（必读）

| # | 冲突 | 取舍 | 理由 |
|---|---|---|---|
| 1 | Workflow 无人值守 vs 4 个停机点 | **按停机点分段调用**，不做一个大 Workflow | 老板确认是 S1/S2/S7/S8 的硬门禁，后台脚本无法承担 |
| 2 | `pipeline` 并行 vs 实施串行（W1） | S5 用 `for` 循环 | 无 worktree 时两个写者必然冲突 |
| 3 | 子代理可写一切 vs 主控唯一状态写者 | prompt 硬约束 + 主控段后记账 | `SKILL.md` 铁律，不能交给后台 |
| 4 | 守卫要求字面量 `agentType` vs 动态专家 | **生成器渲染**，把专家 id 写成字面量 | 保留守卫的静态可验性；变量插值免谈 |
| 5 | S1「不落盘」vs Workflow 产出 | agent 只返回文本，主控在对话中分节展示 | `stage-S1-design.md` 的 R3/W2 |
| 6 | 中文专家名 vs Claude Code `name` 规则 | `name`=ASCII id；中文名进 `description` 与 Workflow `label` | 可见性由 label 补足：`label: '专家：后端架构师'` |
| 7 | 331 专家描述超 15k tokens 告警 | 安装按域选择、域内可选专家；全量安装时脚本主动提示告警风险 | 老板要全量适配，但不要求一次性全装；默认交互选择 |
| 8 | 插件 agents 名带前缀 | 若走插件分发，`agentType` 写 `zcode-expert-system:<id>`；守卫 `normalizeAgent` 已剥该前缀 | 两种分发形态都可兼容 |

---

## 七、实施计划

### P0 —— 最小闭环（✅ 2026-12-09 已落地）

1. `scripts/claude-agents.js`（已落地）
   - 输入：`config/experts.json` + `agents/*.md`
   - 输出：`.claude/agents/<id>.md` + `.zes-registry.json`
   - 参数：`install|uninstall|list`、`--domains <slug,...>|all`、`--experts all|<id,...>`、`--out <dir>`、`--dry-run`
   - 交互：领域多选 → 域内「全部专家？」→ 专家多选；非 TTY 回退全量
   - 幂等：按 id 覆盖；卸载按注册表清单
2. `scripts/workflow_emit.py`（已落地）
   - 子命令：`s1-design` / `s5-implement` / `s6-review` / `bug-investigate`
   - 输入：`--task`、`--expert`（可多个）/`--implementer`+`--reviewer`、`--scale`、`--plan`、`--root`
   - 输出：JS 脚本正文（stdout 或 `--out`）
   - 自检：每个 `agent(` 都有字面量 `agentType`、id 在允许集合、无占位符残留
3. `templates/workflows/` 4 个模板（已落地；角色契约由生成器拼入）
4. `tests/test_claude_agents_export.py`（已落地，12 条用例：格式/幂等/dry-run/清单卸载/字面量/未部署拒绝/同专家拒绝/四视角覆盖）
5. 语法验证：4 个模板渲染产物均通过 `node --check`

### P1 —— 九阶段全覆盖（✅ 2026-12-09 已落地）

5. `s2-spec` 模板（已落地）：阶段契约 `stage-S2-spec.md` 内嵌进作者 prompt；作者按 CLI `artifactPaths` 写四件产物；可选 `--reviewer` 做七项规格审查（只读）。
6. `s8-archive` 模板（已落地）：归档前只读审校（delta 完整性、任务完成度、重复块、归档冲突、PARKED），机械同步/归档仍由主控亲跑。
7. 门禁衔接手册（已落地）：见第十一节；生成器 6 个子命令速查同步更新。
8. 测试扩充（已落地）：22 条用例覆盖 6 个模板的字面量、无审查者路径、同专家拒绝、阶段契约内嵌、模板清单完整性。

### P2 —— Bug 支路（✅ 2026-12-09 已落地）

8. `bug-investigate` 模板（P0 已落地）：四视角并行 investigator + 结构化结论 schema。
9. `bug-solutions`（已落地）：≥2 位专家并行出方案（分级、副作用自查、工作量、测试策略、回滚），`zes-systematic-debugging` 技能全文内嵌；双确认仍在 Workflow 外。
10. `bug-evidence`（已落地）：机械判定复用 `workflow_check.py --scale bug`，agent 只解释 `S3.BUG_EVIDENCE` 缺口并给出逐项修复动作；9 个证据位直接取自 `BUG_EVIDENCE_TOKENS` 常量（零手写副本）。
11. 测试（已落地）：26 条用例覆盖 Bug 方案会诊的「≥2 专家」门槛、调试技能内嵌、findings 注入、9 证据位同源、`--plan` 必填。

### P3 —— 守卫与分发（✅ 2026-12-09 已落地）

12. `guard-dispatch.mjs`：白名单同时接受 expert `id`（`addName(e.name)` + `addName(e.id)`）；`scriptPath` 允许——读取文件（≤2 MiB）做同一套静态校验，失败/超限 deny；`name` 仍拒绝（`workflow_script_name_unverifiable`）。
13. Claude Code hooks 样例：`docs/claude-code-settings.example.json`（env + PreToolUse matcher `Agent|Task|Workflow`），挂载说明见第十二节。
14. 守卫测试同步：新增 expert id 放行（Task 与 Workflow 内联/文件两种形态）、scriptPath 合规文件放行、scriptPath 未注册专家拒绝、scriptPath 不存在拒绝；原 `scriptPath` 拒绝用例改用不存在的文件（行为仍是 deny）。
15. 文档：README/CLAUDE.md 增补适配层说明；`.claude-plugin/plugin.json` 的 `agents` 字段**明确保持 ZCode 形态**（插件 agents 不作为 Claude Code Workflow 派发路径；Claude 侧走项目级 `.claude/agents/` 的 ASCII id 部署），在第十二节与本计划中记录该决策。

---

## 八、风险与缓解

| 风险 | 缓解 |
|---|---|
| Claude Code 会话启动时才加载 agent，导出后需重启/等待 | **已实测确认（2026-12-09）**：注册表是会话启动快照，热加载不生效；新进程 init 事件显示 18 位专家全部注册。部署后新开会话即可 |
| 专家 description 合计触发 15k token 告警 | 默认 6 域；`--domains all` 明确提示 |
| 模板与 `workflow.json` 漂移 | 生成器从 `workflow.json` 读阶段/门禁/裁剪；测试钉住 |
| 守卫在 Claude Code Desktop 中不触发（Workflow 内置工具） | P3 先 shadow 观测 48h；不触发则仅靠生成器字面量约束 |
| `scriptPath` 与守卫「一律拒绝」冲突 | 守卫增强：读文件做同样的静态校验，而非放行 |
| 中文显示丢失 | 所有 agent 调用带 `label: '专家：<中文名>'`；manifest 保留映射 |

---

## 九、验收标准

1. 在 Claude Code Desktop 中，`python zcode_dev_workflow.py triage "..." --json` 输出两轴结论。
2. 路由侧的「已装领域」与 `.claude/agents/.zes-registry.json` 一致：已部署域不再报 `domain_not_installed`；未部署域仍按 W12 阻断。
3. `.claude/agents/` 中出现按域导出的专家 md；新会话中 Agent 工具可派发 `<expert-id>`（显示中文 description）。
4. 生成的 Workflow 脚本可被 Workflow 工具接受，进度树中每个 agent 显示 `专家：<中文名>`。
5. S1 段的 agent 不写任何设计文件（R3 门禁仍绿）。
6. S5 段按任务串行执行；`workflow_check.py` 的 S5 派发证据七项可核对（账本由主控补写）。
7. Bug 支路：双确认在 Workflow 外；`## Bug Investigation` 齐全。
8. 如启用守卫：未注册 `agentType` 被 deny；`general-purpose` 需锚点；审计可读。

---

## 十、实测记录（2026-12-09，backend-architecture 试点）

| # | 步骤 | 结果 |
|---|---|---|
| 1 | `node scripts/claude-agents.js install --domains backend-architecture --experts all` | 18 位专家写入 `.claude/agents/` + `.zes-registry.json` |
| 2 | 旧会话内直接跑 Workflow 探针（agentType=expert-engineering-backend-architect） | **失败（预期）**：`agent type ... not found`，可用列表仅 6 个内置 agent → 证明注册表是**会话启动快照**，不支持热加载 |
| 3 | 新进程 `claude -p --output-format stream-json` 读 init 事件 | **通过**：`agents` 共 24 个 = 18 位 expert-* + 6 个内置；18 位专家 id 全部在列 |
| 4 | `workflow_check.py --self-check` | `[ OK ] 配置与代码一致`，rc=0 |
| 5 | 仓库外 triage（`ZES_CLAUDE_AGENTS_REGISTRY` 指向部署注册表） | `category=backend-architecture`、`workflow_applicable=True`、不再出现 `domain_not_installed` |
| 6 | 全量回归 | **1824 passed, 3 skipped**（2026-12-10 验收修复后） |

**P1 期间修复的两个真实缺陷**：

1. **模板引用了不存在的引擎路径**：s2/s8 的阶段契约沿用 ZCode 的 `${ZCODE_PLUGIN_ROOT}` 路径，在 Claude Code 用户项目里不存在。修法：生成器把本工具仓库的绝对路径渲染为 `TOOL_ROOT` 常量（正斜杠形式），prompt 明确「契约里的占位路径以此为准」。
2. **Windows 空串环境变量不传子进程**：`tests/conftest.py` 原先用 `ZES_CLAUDE_AGENTS_REGISTRY=""` 禁用 Claude 分支，但 Windows 的 CreateProcess 丢弃空值变量，triage 的 subprocess 读到 `None` → 分支反而启用 → 读到仓库根试点部署注册表，`test_workflow_applicable` 两条用例变红。修法：改用**不存在的隔离路径**（非空值），跨进程可靠。

**结论**：部署格式、路由接线、门禁自检均通过；唯一未完成的是「新 Desktop 会话内的 Workflow 端到端调用」——CLI 无头会话因 Desktop 认证不回落到 CLI（`Not logged in`）无法代跑。验证脚本已固化到 `.claude/workflows/zes-agenttype-probe.js`，新开会话后可直接运行。

**第二轮验收（2026-12-10，新会话 runtime 实测）**：A–E 全流程通过（86 专家加载、探针 marker 正确、S1/S5/S6 派发链、三位专家人格抽查）；发现并修复 X2–X6 与宿主归属（见 12.2），修复后守卫 119 测试、全量回归见第十二节。

---

## 十一、门禁衔接手册（P1）

### 11.1 硬规则

1. **Workflow 只产物，不写状态**：账本、`tasks.md` 勾选、状态机转移一律由主控在 Workflow 之外写入。
2. **门禁只认 `workflow_check.py` 的 rc**：`0` 通过、`1` 有 FAIL（**不得进下一阶段**）、`2` 参数/环境错误。WARN 需人工确认；SKIP 必须带 `inapplicable:` 理由码，否则按 FAIL 处理。
3. **G7 不可机械化**：验证「所需验证是否本会话真跑过」由主控按 verification 门函数执行并落 `## Review`，脚本只能查「有没有结论载体」。
4. **停机点留在 Workflow 外**：S1（G1）、S2（G2）、S4 基线红、S7（G8a）、S8（G8b）与 Bug 双确认都由主控与老板交互。

### 11.2 每段前后动作表

| 阶段 | 段前（主控，Bash） | Workflow 段 | 段后门禁（主控，Bash） | rc=1 时 | 账本/状态 |
|---|---|---|---|---|---|
| S0 | `triage "<任务>" --files N --json` → 语义精判 → 说出口 | — | —（G0 由主控自检：分类已说出口、域路由两行已写） | — | 主控写 `## Triage` |
| S1 | — | `s1-design`（只返回文本，不落盘） | G1 = **老板批准**（人工） | 否决回 S1 重出方案 | 不落盘 |
| S2 | `openspec_engine.py list` → `new-change "<kebab>"` | `s2-spec`（作者 + 可选审查者） | `workflow_check.py --change <n> --plan <p> --scale <s>` + `openspec_engine.py validate --change <n>` + **老板审阅**（G2） | 回 S2 用 `update-change` 修订既有产物 | 主控 |
| S3 | — | 单专家 Agent 或主控（无模板） | `workflow_check.py` 的计划段（G3） | 回 S2 | 主控 |
| S4 | 基线测试命令 | —（主控亲跑） | G4 = 基线记录进 `## Baseline`；红时 **停老板** | — | 主控写 `## Baseline` |
| S5 | 建账本 `progress.md`（含 `<!-- plan_id: ... task: ... agent: ... -->`） | `s5-implement`（逐任务串行） | 每任务后 `workflow_check.py`（G5：brief/report/三元对齐/派发证据） | 回 S5 修或补派 | 主控写 `## Dispatches` / Tasks |
| S6 | — | `s6-review`（异域并行只读） | `workflow_check.py`（G6：独立性/Rulings）+ **主控亲跑 G7 验证** | 回 S5 | 主控写 `## Review` |
| S7 | 集成后重测命令 | —（可选单专家） | G8a = 重测命令+退出码进 `## Integration Verification`；**老板选交付方式** | 红 → 回 S5 | 主控 |
| S8 | `openspec_engine.py status --change <n>` 读 `existingOutputPaths` | `s8-archive`（只读审校） | `sync-specs` → `validate-specs` → `archive-change`（G8b）；**老板确认归档** | sync 阻塞即停，changeRoot 不动 | 主控 |
| Bug | `triage`=bug；入口分诊 | `bug-investigate`（四视角并行）→ 主控汇总根因 → `bug-solutions`（≥2 套方案） | **双确认①选方案 / ②确认执行**（Workflow 外）→ 复用 `s5-implement`；落盘后再用 `bug-evidence` 核对 9 个证据位 | 3 连败停，质疑架构 | 主控写 `## Bug Investigation` |

### 11.3 生成器命令速查

```bash
python scripts/workflow_emit.py s1-design  --task "<任务>" --scale <s> --expert <id> [--expert <id>...] --root <项目根>
python scripts/workflow_emit.py s2-spec    --task "<任务>" --change <name> --author <id> [--reviewer <id>] --root <项目根>
python scripts/workflow_emit.py s5-implement --task "<任务>" --implementer <id> --reviewer <id> --plan <plan.md> --root <项目根>
python scripts/workflow_emit.py s6-review  --task "<任务>" --expert <id> [--expert <id>...] [--change <n>] [--plan <p>] --root <项目根>
python scripts/workflow_emit.py s8-archive --task "<任务>" --change <name> --expert <id> --root <项目根>
python scripts/workflow_emit.py bug-investigate --task "<任务>" --expert <id> [--expert <id>...] --root <项目根>
python scripts/workflow_emit.py bug-solutions   --task "<任务>" --expert <id> --expert <id> [--findings "<结论或文件>"] --root <项目根>
python scripts/workflow_emit.py bug-evidence    --task "<任务>" --plan <plan.md> --expert <id> --root <项目根>
```

所有子命令都会：校验专家已部署（读 `.claude/agents/.zes-registry.json`）→ 渲染 → 自检「每个 `agent(` 有字面量 `agentType`、无占位符残留」→ 输出或写 `--out`。渲染产物可直接作为 Workflow 的内联 `script`，或写入 `.claude/workflows/` 用 `scriptPath` 调用（P3 已支持：守卫读取该文件做与内联 script 相同的静态校验）。

---

## 十二、Claude Code 守卫挂载（P3）

样例见 [docs/claude-code-settings.example.json](claude-code-settings.example.json)，复制到项目的 `.claude/settings.json` 并替换两个占位符：

| 占位符 | 替换为 |
|---|---|
| `<ZES_ROOT>` | 本工具仓库的绝对路径（正斜杠），如 `E:/Claude-expert-system` |
| `<PROJECT>` | 使用该项目的绝对路径（守卫审计与密钥落项目本地，不写 `~/.zcode`） |

### 12.1 关键行为

- **matcher** `Agent|Task|Workflow`：与守卫只拦这三种工具一致。
- **白名单**：同时接受专家中文 `name`（ZCode 语义）与 ASCII `id`（Claude Code 语义）；未注册名与 `general-purpose` 的降级闸门不变。
- **`scriptPath`**：P3 起允许——守卫读取该文件（≤2 MiB），执行与内联 `script` 完全相同的静态校验（字面量 `agentType` + 白名单）；文件不存在/不可读/超限一律 deny。`name`（预设名）仍拒绝（无法定位文件）。
- **环境变量**：`ZES_GUARD_MODE`（shadow 默认观测 / enforce 拦截 / off）、`ZES_GUARD_LOG_DIR`（审计目录）、`ZES_GUARD_KEY_FILE`（签名密钥路径）。密钥可用 `python <ZES_ROOT>/zcode_dev_workflow.py keygen <PROJECT>/.claude/zes-guard/guard.key` 生成。
- **切换节奏**：先 `shadow` 观测 48h（审计里 `shadow_would_deny` 才代表「若 enforce 会拦」），确认误报可接受后再改 `enforce`。
- **doctor 说明**：`node <ZES_ROOT>/hooks/guard-dispatch.mjs --doctor` 的 `MOUNTED[zcode]` 行按 ZCode 证据判定，Claude Code 下显示未挂载属正常；看 `MODE` / `AUDIT_DIR` / `KEY` 三行即可确认本次配置生效。

### 12.2 验收修复（2026-12-10，两个会话交叉实测）

首轮验收发现「路由侧已接 Claude 注册表、守卫侧仍停在 ZCode 口径」的双实现漂移，及三条路由侧缺陷。全部已修复并补回归：

| # | 缺陷 | 修复 |
|---|---|---|
| X2（阻断） | 守卫「已装领域」只读 ZCode 注册表：Claude 会话里它缺失（全量兼容→放行未部署专家）或为空（误拒全部派发） | `installed-domains.js` 的 `loadAllInstalledDomains(cwd)` 优先读 `<cwd>/.claude/agents/.zes-registry.json`（与 Python 侧 `_claude_installed_domains` 同构）；守卫 `loadWhitelist(cwd)` 透传 cwd |
| X3（重要） | Workflow 路径未回查 `uninstalled`，未装域被误报 `unregistered_subagent` | `decideWorkflow` 增加与 `decide()` 同构的 `domain_not_installed` 分支 |
| X4（重要） | 未装域回退重算的结论可逃逸低置信闸门 | `is_low_confidence` 对 `fallback_from` 一律返回 True（防御层，不依赖 0.45 封顶仍在） |
| X5（重要） | 词元误配：top1 专家仅靠单个描述词命中（name_hits=0、desc_hits=1）时 conf=0.5 恰好不触发阈值，dispatches 已写入错误专家 | `_domain_low_confidence` 增加「单词面命中」判据（**desc 恰好 1 个词且无 name 命中**；desc=0 的 prompt-only 匹配与 desc≥2 的多词证据不触发）→ blocking 且不产 implementer/reviewer；阻断文案给出判据来源（不再出现「0.500 < 0.5」）。代价：少数证据单薄但领域正确的任务（如「用 React 写登录表单」desc=1）也会被阻断，主控需按提示改判——符合「宁可假红不可假绿」的既有取舍 |
| X-宿主（重要） | Claude Code 会话审计记 host=zcode/legacy，策略与审计误归属 | `HOST_ENV_SIGNALS` 增加 claude-code（`AI_AGENT`/`CLAUDE_CODE_SESSION_ID`，zcode 信号仍优先）；审计目录落 `~/.claude/zes-guard` |
| X6（轻微） | `resumeFromRunId` + 合法 script 同时提供时脚本分支先放行 | resume 判定提到脚本分支之前，一律拒绝 |

**边界与决策保留**：白名单仍以全量 331 位注册专家为源、再按部署注册表收窄（收窄后即 86 位）；`build_dispatch_for_expert` 的 `subagent_type` 仍是中文名（Claude 侧用 `expert_id` 字段取 ASCII id 派发）；triage 在仓库外跑与 Claude 注册表按 cwd 查找的矛盾，用 `ZES_CLAUDE_AGENTS_REGISTRY` 显式指向部署注册表解决（已在测试中固化）。
