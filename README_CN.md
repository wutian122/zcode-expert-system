# ZCode Expert System v3.5.2 - ZCode 专家体系

[English](README.md) · **简体中文**
## 🏗️ 架构设计

### 系统概述

ZCode Expert System v3.5.2 是适配 ZCode 的专家路由系统。它承载来自 [dsh-agency-agents](https://github.com/MichengAI/dsh-agency-agents) 的专家完整人格提示词（按领域安装），并融合 **Superpowers 工程能力体系** 与 **OpenSpec 规格驱动开发体系**。插件采用**两轴正交路由**：

| 轴 | 回答问题 | 实现 |
|---|---|---|
| **规模轴** | 走不走流程、走多长 | `zcode_dev_workflow.py` → 只读/轻量/中任务/大任务/Bug，决定 `trim_matrix` 与 `minimum_gates` |
| **域轴** | 派哪位专家 | `zcode_expert_system.py` → 领域大类 → 专家（按领域安装），决定 `subagent_type` |

**两轴正交、相互独立**：规模决定阶段裁剪，域决定 `subagent_type`。所有任务（含只读与机械任务）都必须完成两轴分诊，域路由不可跳过（W10）。

```
用户任务
  │
  ├─── 规模轴（zcode_dev_workflow.py）─────────────────────┐
  │    只读 / 轻量 / 中任务 / 大任务 / Bug                  │
  │    → 九阶段里走哪几个（trim_matrix）                    │
  │    → 最少过几道门禁（minimum_gates）                    │
  │                                                        │
  └─── 域轴（zcode_expert_system.py）─────────────────────┐
       领域大类 → 专家（按领域安装）                │
       → subagent_type（专家中文显示名）                   │
                                                          ▼
                                        二维派发计划（plan）
```

### 域轴内部三层路由

域轴内部仍是三层：

```
用户任务
  │
  ▼
┌─────────────────────────────────┐
│  第一层：任务分类               │
│  第一层：任务分类（领域大类）    │
└──────────┬──────────────────────┘
           │
           ▼
┌─────────────────────────────────┐
│  第二层：领域总经理              │
│  负责任务分解与专家派发          │
│  由 slug `manager-<分类>` 派发   │
└──────────┬──────────────────────┘
           │
           ▼
┌─────────────────────────────────┐
│  第三层：领域专家                │
│  已注册为宿主子代理             │
│  由专家中文显示名派发           │
└─────────────────────────────────┘
```

**派发流程**：

1. **任务分类** → 归类为配置的领域大类之一（`zcode_expert_system.classify_task_detailed`）
2. **总经理路由** → 对应的领域总经理（`manager-<分类>`）
3. **专家粗筛** → 从该大类专家中选 Top-5 候选（Embedding 可用时用向量，否则词元重叠打分）
4. **语义精判** → **主控（会话模型）必须亲自做**；Python 的选择只是词元计数，不是语义判断。`semantic_selection_required=true` 时，主控必须查看 `top_candidates[].score_detail` 按业务语义定夺，必要时用 `build_dispatch_for_expert("<专家名>", task)` 改判
5. **专家派发** → `Agent(subagent_type="<专家中文显示名>")`，派发 prompt 首段硬声明流程契约优先于专家人格；`confidence < 0.5` 且 `selection_basis: heuristic` 时**阻断实施者派发**，先向老板澄清领域
6. **上下文传递** → 各阶段结果通过返回值传递

> **语义精判契约**：本插件故意不额外配置 LLM/Embedding 服务，依赖会话中正在运行的模型。`scripts/llm_client.py` 的 `_call_llm` 与 `embedding_client.py` 的 `get_embedding` 恒返回 `None`，粗筛退化为本地词元重叠。当 `semantic_selection_required=true` 时，主控必须复核 `score_detail`，判断 Python 排序是否只是词面巧合（如「飞书集成开发工程师」仅因描述含「登录」二字而胜出），必要时改判。`build_dispatch_for_expert` 传入错误的专家名时抛 `ValueError`，并附上 difflib 近似的候选名，不会静默降级。

**置信度护栏**（在生成派发计划时生效）：

| 条件 | 行为 |
|---|---|
| `confidence ≥ 0.5` 且 margin 足够 | 保留派发，附加 `semantic_recheck` 动作；主控必须复核 `top_candidates[].score_detail`。**不再同时置 blocking** |
| `confidence < 0.5` **且** `selection_basis: heuristic` | **实施者/分析者派发被阻断**（`action: blocked_low_confidence` + `plan.blocking` + `clarify_options`）；须先向老板澄清领域 |
| `confidence_detail.margin < 0.15` | 按低置信度处理——top1/top2 差距过小，胜者只靠声明序/微小分差 |
| `confidence < 0.5`，但语义复核已完成 | 允许派发，但附加 `semantic_recheck` 动作，主控必须复核 `top_candidates[].score_detail` |
| `confidence = 0` | `domain.no_signal = true`——此时的 category 只是 `business-support` 兜底，不构成真实领域判断 |

> `confidence` 含义已改为**绝对证据 × top1-top2 margin**：单 2 字关键词最高 0.5，真并列最高 0.45，长复合词/多证据才可能接近 1.0。不要再看单个关键词就当成高置信。

> **词边界护栏**：`返回500` 不会命中 `返回5000行数据`（尾部数字段后面再接数字，视为更长数字串的一部分）；零宽字符（ZWSP / BOM / 软连字符）在匹配前即被清洗，无法借此绕过 Bug 判定。

### 角色 × 专家矩阵（工作流角色）

工作流角色是**职责**，专家是**领域能力**，二者正交组合：

| 角色 | 是否可派 | 核心约束 |
|---|---|---|
| **编排者（Orchestrator）** | ❌ 主控自任 | 唯一状态写者、亲跑验证、裁决记账 |
| **实施者（Implementer）** | ✅ 域专家 | 禁派子代理；不得超 brief 范围；TDD |
| **审查者（Reviewer）** | ✅ **异域专家** | 只读；不采信自评；必须给出 spec 符合性 + 代码质量双结论 |
| **调查者（Investigator）** | ✅ 域专家 | 只读；结论带 `file:line` |
| **分析者（Analyst）** | ✅ 域专家 | 只读分析；四段式「现象→原因→影响→建议」；领域判断不留主控；仅查看类工具，禁止增删改 |

**流程契约优先于专家人格**——派发 prompt 首段必须硬声明这一点，否则架构类专家会自己重新设计架构。

### 七态状态机（唯一状态机）

`PENDING → IN_PROGRESS → REVIEW → NEEDS_FIX → DONE`，加 `BLOCKED`、`PARKED`。SDD 的四种状态（`DONE` / `DONE_WITH_CONCERNS` / `NEEDS_CONTEXT` / `BLOCKED`）是**边标签**，不是状态——它们进入状态机后立即转化为状态转移。

关键转移：

| 转移 | 触发条件 | 证据 |
|---|---|---|
| `IN_PROGRESS → REVIEW` | 实施报 DONE / DONE_WITH_CONCERNS | 变更集非空，report 含命令输出退出码 |
| `REVIEW → DONE` | 审查 spec ✅ + 质量通过 | 双结论 + 主控亲跑全量测试见绿 |
| `NEEDS_FIX → PARKED` | 5 轮修复仍 open，主控裁决 | Ruling 行含代价 |
| `DONE → NEEDS_FIX` | 归档前回归发现破坏 | 真实 RED 输出 + tasks.md 回退 |

不变量：一任务同一时刻只有一状态；`DONE` 当且仅当 tasks.md 为 `- [x]`；非 DONE 一律 `- [ ]`（含 PARKED）；ledger 首行必须为 `# SDD ledger — plan: <计划路径>`；任何 DONE 都能反查到非空变更集 + 审查结论。

### 冲突裁决（10 条，`workflow.json` → `conflict_rulings`）

| # | 裁决 |
|---|---|
| W1 | 无 worktree 即无实施并行；保留只读调查与审查并行 |
| W2 | 中/大任务 `design.md` 唯一真相，阶段一不落盘；小任务落 `docs/superpowers/specs/` 且标"非权威" |
| W3 | `apply-change` 直行与 SDD 模式**互斥**，同 change 不得混用 |
| W4 | 基线红不阻断开工，但必须记清单；此后红项比对：清单内=既存，清单外=本次引入 |
| W5 | 三重证据：变更集 + report 含命令输出退出码 + **主控亲跑全量** |
| W6 | 派发 prompt 首段硬声明「流程契约优先于专家人格」 |
| W7 | git 探测失败走快照证据 + 主控自审（记 L1），交付中显式声明 |
| W8 | PARKED 默认**禁归档**；「接受不修」必须迁出到新 change |
| W9 | Agent 派发无 model 参数，用**专家粒度 + 任务颗粒度**控成本；「升档」= 换更专专家 |
| W10 | 两轴强制串行：所有任务（含只读与机械任务）先规模后域，域路由不得跳过；豁免仅两级——闲聊/问候、老板明示且记 Ruling |


### 九阶段工作流（详细）

每个阶段有明确的负责角色、门禁、证据级别、产物与「停下等老板」检查点。
`trim_matrix` 标记 `必`（必做）、`简`（简化）、`条`（条件，当前按必做处理）、
`-`（跳过）。**规模只能升档，不能降档。**

#### S0 — 需求分诊（G0，P4）
- **负责**：主控（编排者）
- **产物**：分类结论、域路由结果（大类 + 专家名）、影响范围识别
- **门禁**：需求清晰、已分类、影响面已识别、域路由已完成并声明
- **通过条件**：会话中已声明分类；影响范围已识别；无阻塞性歧义；git/openspec 根已探测并按情况建分支；域路由已完成并声明
- **失败返回**：S0

#### S1 — 需求澄清与设计（G1，无证据级别，停下等老板）
- **负责**：主控（编排者）
- **组件**：zes-brainstorming
- **产物**：2-3 个方案对比 + 推荐、验收标准、显式排除项（不落盘到 design.md，仅在会话中呈现）
- **门禁**：老板明确同意（是）；验收标准已写；排除项已显式列出
- **失败返回**：S1

#### S2 — OpenSpec 规格规划（G2，P2，停下等老板）
- **负责**：主控（编排者）
- **组件**：zes-openspec-propose、zes-openspec-update-change
- **产物**：`openspec/changes/<change>/proposal.md`、`design.md`、`tasks.md`、`.openspec.yaml`、`openspec/changes/<change>/specs/<capability>/spec.md`
- **门禁**：OpenSpec 产物齐备且经老板审阅；applyRequires 与 requires 边可达产物均已完成/跳过；七项规格审查通过
- **失败返回**：S2

#### S3 — 实施计划（G3，P3）
- **负责**：主控（编排者）
- **组件**：zes-writing-plans
- **产物**：`docs/superpowers/plans/<date>-<feature>.md`，含 Goal / Architecture / Tech Stack / Spec / Review Focus / Global Constraints / Dependencies / File Scope
- **门禁**：任务拆分合理、依赖清晰、无占位符（TBD/TODO/「适当处理错误」）；tasks.md 每条均有 Task 承接；执行模式已声明（sdd | apply-change）
- **失败返回**：S2

#### S4 — 环境与基线测试（G4，P3+P4，基线红时停下等老板）
- **负责**：主控（编排者）
- **组件**：baseline-test
- **产物**：`.superpowers/sdd/<plan>/.gitignore`、`progress.md`（首行 `# SDD ledger — plan:`）
- **门禁**：基线测试已记录；基线失败清单已持久化（如有）；基线母本已写入计划 `## Baseline` 段；账本首行是账本身份
- **失败返回**：S4

#### S5 — 代码实施与多 Agent 协作（每任务 G5，P4→P2）
- **负责**：实施者（领域专家）
- **组件**：zes-sdd + zes-tdd + zes-openspec-apply-change
- **产物**：`task-<N>-brief.md`、`task-<N>-report.md`、`snapshot-before-/after-<N>.json`（无 git 时降级为非必需）
- **门禁**：brief + report + 变更集齐备；审查双结论就绪（规格符合性 + 代码质量）；账本有 Task N 完成行；tasks.md 条目已勾选；每处偏离均记为 Ruling
- **失败返回**：S5；最大修复轮次 5

#### S6 — 验证与审查（G6+G7，P3）
- **负责**：审查者（不同领域专家）
- **组件**：zes-verification + zes-code-review
- **产物**：`review-<range>.diff`（仅 git）、`review-<N>.md`
- **门禁**：按任务属性五层验证通过；验证门禁 5 步在本会话内执行；审查者独立性已标记 L0/L1/L2（L2 禁止交付）；Rulings 清单已生成并写入计划 `## Rulings` 段；Critical/Important 已修复或已裁定
- **失败返回**：S5

#### S7 — 交付与集成（G8a，P3，停下等老板）
- **负责**：主控（编排者）
- **组件**：zes-finishing
- **产物**：`docs/superpowers/plans/<plan>#Integration Verification` 段
- **门禁**：集成后重测全绿（不得复用旧结果）；交付方式由老板选择；重测命令与退出码写入 `## Integration Verification`
- **失败返回**：S5

#### S8 — 规格同步与归档（G8b，P2，停下等老板）
- **负责**：主控（编排者）
- **组件**：zes-openspec-sync-specs、zes-openspec-archive-change
- **产物**：`openspec/specs/<capability>/spec.md`、`openspec/changes/archive/<date>-<change>/`
- **门禁**：delta 唯一来源 = artifactPaths.specs.existingOutputPaths；主规格已合并且 `openspec validate --specs` 通过；completedTasks == totalTasks（只认 x/X）；归档日期不重叠；openspec/ 无未提交产物
- **失败返回**：S8

#### 规模裁剪矩阵（`trim_matrix`）

| 规模 | S0 | S1 | S2 | S3 | S4 | S5 | S6 | S7 | S8 |
|---|---|---|---|---|---|---|---|---|---|
| readonly | 必 | - | - | - | - | - | - | - | - |
| light | 必 | 简 | 条 | 简 | 必 | 必 | 简 | 必 | 条 |
| medium | 必 | 必 | 必 | 必 | 必 | 必 | 必 | 必 | 必 |
| large | 必 | 必 | 必 | 必 | 必 | 必 | 必 | 必 | 必 |
| bug | 必 | 条 | 条 | 条 | 条 | 必 | 必 | 必 | 条 |

> `必` = 完整执行，`简` = 简化，`条` = 条件（当前按 `必` 处理），`-` = 跳过。**规模只能升档，不能降档。**

#### Bug 专项方法（zes-systematic-debugging 内核）

**铁律：没有根因不修，没有失败测试不改代码。**

- **阶段 1 根因调查**（动代码之前）：① 读错误与堆栈（行/路径/错误码）；② 稳定复现（复现不了就多收集，别猜）；③ 查最近改动（git diff/新依赖/配置变更）；④ 多组件系统在每层边界记录进出数据，定位是哪层坏了；⑤ 沿调用链回溯到坏值源头（root-cause-tracing），**在源头修而非症状处修**
- **阶段 2 模式分析**：在同仓库找相似可用代码，逐条件对比，不放过任何差异，明确依赖与假设
- **阶段 3 假设与验证**：提出单一假设「我信 X 是根因，因为 Y」→ 最小测试（一次只动一个变量）→ 验证；失败则换**新假设**，不在旧修复上叠加
- **阶段 4 实施**：先写失败测试（复现）→ 单一修复（不夹带重构）→ 验证（测试过 + 其他测试不坏 + 问题解决）
- **3 次失败 → 质疑架构**：连续 3 次修复失败就停手——「每修一处又冒出别处问题」是架构信号，与老板讨论是否重构，不是第 4 次尝试
- **双重确认门**（老板条款）：① 老板选 A/B/C 方案，选定前不动代码；② 选定后确认执行（「好的」「OK」不算，需要「执行/开始/修」等明确动词）
- **红旗**（出现即回阶段 1）：「先快速修一下」「改改 X 试试」「跳过测试手工验」「我大致知道在哪」——猜测式修复是失败之母

### 领域大类（按领域安装）

本节列出 32 个一级大类（按领域安装）；完整注册表随仓库发布，`--domains` 可安装子集。第二层领域菜单、内部 `--domains` 参数、`installed-domains.json` 注册表、未装领域硬阻断、6 域工作流适配均在此说明。下表大类与专家数仅作参考，权威来源以 `config/categories.json` 与 `config/experts.json` 为准。

| 大类 | 专家数 | 大类 | 专家数 |
|---|---|---|---|
| frontend-client | 8 | supply-chain | 5 |
| backend-architecture | 18 | legal-compliance | 6 |
| data-database | 8 | hr | 7 |
| devops-operations | 7 | finance-tax | 14 |
| ai-llm | 9 | academic-research | 10 |
| embedded-iot | 6 | government-public | 1 |
| network-engineering | 3 | business-support | 6 |
| engineering-quality | 10 | data-knowledge | 2 |
| security-compliance | 19 | game-dev | 21 |
| data-testing | 15 | spatial-computing | 6 |
| design-creative | 14 | gis | 13 |
| marketing-growth | 45 | project-management | 9 |
| paid-media | 7 | product-management | 6 |
| sales-customer | 10 | customer-support | 10 |
| business-strategy | 18 | language-translation | 2 |
| healthcare | 7 | agent-governance | 9 |

## 📦 安装方法

CLI 只暴露两个命令：

```bash
zcode-expert-system install
zcode-expert-system uninstall
```

### install

```bash
npm install -g zcode-expert-system
zcode-expert-system install
```

会弹出安装确认菜单：

```text
ZCode
```

用 `Space` 选中，`Enter` 确认。非交互终端默认 ZCode。

随后会弹出**第二层「按领域分开安装」菜单**（v3.5.2）：完整注册表随仓库发布 32 个一级大类，
菜单按已装领域注册表（`~/.zcode/expert-system/installed-domains.json`）预勾选已装领域，
老用户升级即增量安装（可增减，不做静默全量覆盖）。`Space` 切换、`a` 全选/反选、`Enter` 确认
（至少选一个领域）；注册表缺失/损坏按「全量安装」向后兼容，非交互终端回退全选 32 领域。
内部 `--domains=slug1,slug2` 参数（不对外文档化）供脚本化安装使用。

> **未装领域硬阻断（策略乙）**：路由绝不对未安装领域用 `business-support` 兜底——
> 任务返回 `domain_not_installed=true`、confidence 封顶 0.45，`build_dispatch_for_expert`
> 对未装专家抛 `ValueError`。请先安装该领域，或改派已装领域专家。

> **工作流仅 6 域适配（W11）**：九阶段工作流（账本锚点、审查独立性）只对
> `workflow_domains.applies_to` 的 6 个领域生效——前端与客户端 / 后端与架构 / 数据与测试 /
> 工程效能与质量 / 设计与创意 / 游戏开发。其余 26 域保留域路由、语义精判与低置信阻断，
> 但不进九阶段（只读任务走 analyst 白名单，绝不降级 general-purpose）。

```bash
zcode-expert-system install      # 交互式选择目标
zcode-expert-system uninstall    # 交互式选择卸载目标
```

`--dry-run` 只打印计划动作，不改动磁盘。

从源码仓库安装时，`npm install` 只安装依赖，**不会**在 `node_modules/.bin`
里生成 `zcode-expert-system` 可执行文件。请直接经 `node`（或 `npx .`）运行 CLI：

```bash
git clone https://github.com/wutian122/zcode-expert-system.git
cd zcode-expert-system
npm install                 # 只装依赖
node bin/cli.js install     # 等价于 npx . install
node bin/cli.js uninstall   # 等价于 npx . uninstall
```

> **破坏性变更：** CLI 已收敛为只有 `install` / `uninstall` 两个命令，
> 且仅适配 ZCode 宿主（Claude Code / Qoder 适配已移除）。

各平台部署内容：

| 宿主 | 安装内容 |
|---|---|
| ZCode | 插件缓存 + 技能（`~/.zcode/skills/zcode-expert-system`）+ 命令 + hooks + 按领域安装的 Agent + 插件注册 + 图标 marketplace |

部署都带齐同一套运行时组件：`scripts/workflow_check.py`（机械门禁核对，
含 dispatch 派发证据门禁）、`config/categories.json`（32 类 description 画像）、
`config/experts.json`、`config/workflow.json`、`templates/`、`references/`、
`hooks/`、`SKILL.md` 与三个根级 Python 入口。

安装器在复制后会**校验部署副本**，缺任一运行时组件即非零退出——残件不会报「完成」：

```text
✅ ZCode 技能部署校验通过：workflow_check / categories(32 类) / templates / references 均在位
```

`--dry-run` 会执行同一套源树预检（缺 `templates/`、`references/`、
`scripts/workflow_check.py` 或类目 description 时非零退出），但只打印计划动作，
不会声称「安装完成」。

安装后重启所选宿主（Agent 清单在会话启动时加载）。

装完先自检守卫（**首行**是判据）：

```bash
node "<pluginRoot>/hooks/guard-dispatch.mjs" --doctor --host=zcode
```

`MOUNTED=true` 才算真挂上；`MOUNTED=false` 是零防护（理由见 `MOUNTED_BASIS`；doctor 仍逐宿主
打印 `MOUNTED[<host>]` 行，只看 `MOUNTED[zcode]`，它只读 ZCode 自己的证据）。ZCode 还需在
设置 → 插件里开 hooks 并对插件根授信（trust grant）、重启会话。

### uninstall

```bash
zcode-expert-system uninstall
```

会弹出卸载确认菜单：

```text
ZCode
```

已检测到的宿主默认预选。按 `Enter` 删除插件文件、命令、Agent 和
Hook/注册信息：

- **ZCode**：严格按清单删除（绝不按前缀扫），覆盖前先备份旧技能目录；
  用户数据按**内容级**判定：技能目录/备份里的每个文件都与当前安装源逐文件
  比对（size + sha256；源侧 `SKILL.md` 按安装器同一套规范化生成期望字节，
  live 侧只读原始字节，老板加进 frontmatter 的字段也算改动）。**多余文件**
  或**内容不同**都算你的数据，`skills/zcode-expert-system.bak-*` 因此只有在
  确认是纯插件副本时才自动清理；含新增文件或**原地修改**了插件文件（如
  `references/stage-S1-design.md`）的备份保留并打印路径。在用的
  `skills/zcode-expert-system` 目录用同一判定：含你的数据时**不删**，改为
  **重命名为** `.bak-<ts>` 按备份口径保留并打印路径（rename 排在删插件缓存
  之前，失败即中止卸载）。**命令与子代理**同理：重装覆盖前、卸载删除前都与
  安装源比字节，改过的先移入 `expert-system/backups/<host>-<kind>-<ts>/相对
  路径`（如 `zcode-commands-<ts>/wf/plan.md`、`zcode-agents-<ts>/
  expert-customer-service.md`）并打印，未改不产生备份垃圾；历史 `.bak-*`
  侧车备份只在确认是纯插件副本时自动清理。`--purge` 是唯一会删掉这些备份、
  备份区与 `~/.zcode/expert-system/context/` 的入口。

卸载口径（`install.js` 统一入口，`--purge` 是唯一例外）：

| 项 | 默认卸载 | `--purge` |
|---|---|---|
| 插件文件 / 注册 / Hook | 删除 | 删除 |
| `expert-system/guard/guard.key` | **保留**（重装不换密钥，存量锚点不失效） | 删除 |
| `expert-system/guard/mode.default` | **保留**（重装沿用老板的手工选择） | 删除 |
| `expert-system/guard/guard-audit.jsonl`、`audit-sidecar-*.jsonl` | **保留**（审计证据，可追溯） | 删除 |
| `expert-system/guard/guard-probe.jsonl`、`guard-audit-failures.json` | 删除（否则卸载后 doctor 会报 `PROBE=ok` 假象） | 删除 |
| `expert-system/context/` 运行时数据 | 保留 | 删除 |
| 在用技能目录 `skills/zcode-expert-system` | 纯插件副本 → 删除；含用户数据（多余文件 / 原地修改）→ **重命名为** `.bak-<ts>` 保留并打印路径 | 删除 |
| 技能备份 `skills/*.bak-*` | 纯插件副本删除；含用户数据（多余文件 / 内容不同）保留并打印路径 | 全部删除 |
| 命令与子代理（`commands/**`、`agents/*.md`） | 覆盖/删除前与安装源比字节；改过的移入 `expert-system/backups/zcode-<kind>-<ts>/` 保留并打印，未改不产生备份 | 连备份区一起删除 |

> **部分卸载（`--uninstall --domains <slug>`）**：只移除选中领域的子代理并重建
> 注册表，**路由资产整体保留**——插件注册、插件缓存、独立技能目录、`/wf:*` 命令、
> 图标 marketplace 都不动（剩余领域仍需要它们）。修前这些会被无条件整删，
> 留下「agents 还在但路由技能与命令全没了」的半残状态。

```bash
# 卸载 / 只看计划
node scripts/install.js --uninstall --zcode
node scripts/install.js --uninstall --zcode --purge
node scripts/install.js --uninstall --zcode --dry-run     # 零写盘
```

卸载完成后自检：**首行必须是 `MOUNTED=false`**，理由由 `MOUNTED_BASIS` 给出：

```
node "<pluginRoot>/hooks/guard-dispatch.mjs" --doctor --host=zcode
```

- `hooks_enabled_missing`：宿主没开 `hooks.enabled`（未挂载属正常）。
- `hooks_enabled_true_plugin_missing:<path>`：`hooks.enabled` 仍为 true，但插件已卸载。
  请在「设置 → 插件」关闭 hooks，或重装后重新开启——不要把它当成「还在防护」。

非交互终端默认 ZCode。

### 常见故障排查（守卫）

| 现象 | 判据 / 处置 |
|---|---|
| `--doctor` 首行 `MOUNTED=false` | 守卫**零防护**。看 `MOUNTED_BASIS=hooks_enabled_missing`（去设置 → 插件开 hooks 并授信 trust grant 后重启会话）；`hooks_enabled_true_plugin_missing` 见上表。 |
| `anchor_error` / 锚点验签失败 | 密钥缺失或换过：`guard.key` 走 `~/.zcode/expert-system/guard/guard.key`（卸载默认保留，`--purge` 会删）。无密钥时守卫按「无锚点」处理——`general-purpose` 降级被拒，记 `anchor_error`，不会产出半可信证据。重装生成的密钥与存量锚点不匹配时，重新生成锚点即可；`--purge` 后旧锚点必然失效。 |
| 切 `enforce` 前要观测什么 | 先跑 `shadow` 满 48h，检查审计里 `input_shape` 全为 `ok`（非 `empty`/`unparsable`/`non_object`/`missing_tool_name`）且 `reason_code` 无异常堆积，再把 `mode.default` 改成 `enforce`。`ZES_GUARD_MODE=off` 不能把 `enforce` 降下来。 |
| `PROBE=degraded` | 声明了 `SessionStart` 但还没有本版本探针行（装完没开新会话）。以首个 `PreToolUse` 审计行自报兜底。 |

### 密钥 / 模式的保留范围

安装器把 `guard.key` 与 `mode.default` 写入 `~/.zcode/expert-system/guard/`
一次，**重装不覆盖**（换密钥会让存量锚点全部失效，也会抹掉老板的手工模式选择）。

## 🧩 Claude Code Desktop 编排适配层

九阶段工作流与专家体系可以接入 Claude Code Desktop 的 Workflow（Ultracode）编排：Workflow 的 `agent()` 用 `agentType` 直接派发本仓库的注册专家。

- **专家注册**：`node scripts/claude-agents.js install --domains <slug,...|all> --experts <id,...|all>`
  把专家导出为项目级 `.claude/agents/<expert-id>.md`（ASCII id 作子代理名，中文名进 description）。
  支持按域安装、域内专家级启用/禁用、按注册表清单卸载、`--dry-run` 零写入。
- **Workflow 脚本生成**：`python scripts/workflow_emit.py <stage> ...` 渲染 8 类阶段脚本
  （S1 设计 / S2 规格 / S5 实施 / S6 审查 / S8 归档 / Bug 调查 / Bug 方案会诊 / Bug 证据核对），
  专家 id 以**字面量**写入 `agentType`，满足派发守卫的静态校验。
- **门禁不变**：每段 Workflow 之后在主控侧跑 `scripts/workflow_check.py`，rc=0/1/2 语义不变；
  账本、任务勾选与状态机仍由主控写入（唯一写者）。
- **守卫（可选）**：`docs/claude-code-settings.example.json` 提供 Claude Code 的
  PreToolUse（matcher `Agent|Task|Workflow`）挂载样例，先 shadow 观测再切 enforce。
- **注意**：agent 注册表在会话启动时快照，部署后需**新开会话**；`.claude/agents/`、
  `.claude/workflows/` 是本地部署产物（已在 `.gitignore`）。

完整设计与取舍见 `docs/claude-code-ultracode-fusion.md`。

## 📄 许可证

本项目基于 [MIT 许可证](LICENSE) 开源。

专家人格提示词来自 [dsh-agency-agents](https://github.com/MichengAI/dsh-agency-agents)，与本仓库同属作者自有项目，按本仓库的 MIT 许可分发（版权同属作者）。`vendor/skills/` 下的 15 个技能另有出处，详见 [LICENSE](LICENSE) 的第三方声明与 [vendor/skills/PROVENANCE.md](vendor/skills/PROVENANCE.md)。

**ZCode Expert System v3.5.2** - 让 AI 专家协作更智能 🚀
