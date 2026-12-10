# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

本仓库另有一份**面向 ZCode 宿主的规则文件** `AGENTS.md`（语言/称呼、工具红线、专家体系路由铁律）。两者存在刻意重叠：Claude Code 会自动加载本文件，但**不会**自动加载 `AGENTS.md`，所以新会话必需的事实（数量恒等式、守卫闸门、编码陷阱）在这里必须自足。规则条文本身仍以 `AGENTS.md` 为准。

## 这是什么

ZCode 专家路由插件：**两轴正交路由** —— 规模轴（`zcode_dev_workflow.py`，决定跑九阶段中的哪几段）+ 领域轴（`zcode_expert_system.py`，决定 `subagent_type` 派哪位专家）。Python 3 + Node.js 双栈，**零第三方依赖**（`package.json` 无 `dependencies`，Python 无 requirements）。

实盘数字（改文档前先 `ls` 核对，勿凭记忆）：32 领域（`config/categories.json`）、331 位专家（`config/experts.json` 的 `total_experts`）、`agents/` 下 363 个 `.md` = 32 个 `manager-*.md` + 331 个 `expert-*.md`。

```
宿主层    hooks/hooks.json           SessionStart / UserPromptSubmit / PreToolUse(Agent|Task|Workflow)
   ↓
守卫层    hooks/guard-dispatch.mjs   PreToolUse 拦截「非注册专家派发」；off<shadow<enforce
   ↓
CLI 入口  bin/cli.js → scripts/install.js        （安装/卸载，唯一写 ~/.zcode 的路径）
          skill_entry.py → zcode_expert_system.py（技能调用包装 → 领域路由）
   ↓
领域路由  zcode_expert_system.py + config/{categories,experts}.json
   ↓
工作流引擎 zcode_dev_workflow.py（规模轴/状态机/派发计划）+ scripts/workflow_check.py（门禁机械核对）
          scripts/openspec_engine.py（OpenSpec 8 个子命令，纯标准库）
   ↓
数据层    agents/*.md（提示词本体）、vendor/skills/zes-*（15 个收编的 Superpowers 纪律技能）
```

## 契约源：先改配置，再改代码

- `config/workflow.json` 是**唯一声明源**：阶段、门禁、证据级、`trim_matrix`、`minimum_gates`、七态状态机与 13 条转移、`conflict_rulings`（W1–W12）、`workflow_domains.applies_to`。三处**消费**它：`SKILL.md`、`commands/wf/check.md`、`scripts/workflow_check.py`（12 个 `/wf:*` 命令里只有 `check.md` 读它），禁止各自手写常量。
- `config/categories.json` 是领域与 `expert_count` 的源；`config/experts.json` 的 `experts[].file` 是专家名单的源。二者与 `agents/` 实盘必须同步。
- 权威顺序（`docs/workflow-fusion-design.md:21` 明文）：`config/workflow.json`（机器声明）> 该设计文档（取舍理由）> `SKILL.md`（操作说明）。冲突以 `workflow.json` 为准。
- `zcode_expert_system.CATEGORIES`、`scripts/llm_client.TASK_CATEGORIES`、`_pick_reviewer` 的 alternates 是**手工副本**，漂移由 `self_check_category_copies()` 与 `tests/test_p4_consistency.py` 拦截。

## 常用命令

规模轴 + 领域路由一次产出（**cwd 必须在仓库外**，见「绝不能做的事」）：

```bash
python zcode_dev_workflow.py triage "<任务>" [--files N] [--json]
python zcode_dev_workflow.py stages <readonly|light|medium|large|bug>
python zcode_dev_workflow.py plan "<任务>" [--files N] [--root <项目根>]
python zcode_dev_workflow.py states | transition <from> <to> | keygen | doctor
```

门禁机械核对（rc：0 通过 / 1 有 FAIL / 2 参数或环境错）：

```bash
python scripts/workflow_check.py --scale <scale> --root <项目根> [--change <name>] [--plan <plan.md>] [--json]
python scripts/workflow_check.py --self-check          # 只查配置↔代码漂移，rc=2 表示有 drift
python scripts/workflow_check.py --scale light --root <项目根> --explain   # 打印 tasks.md/账本/计划解析明细
```

OpenSpec 内置引擎（9 子命令，无需外部 CLI）：

```bash
python scripts/openspec_engine.py list|new-change|status|set-status|instructions|validate|sync-specs|archive-change|validate-specs
```

技能调用包装层（本地验证领域路由结果，不安装任何东西）：

```bash
python skill_entry.py "<任务描述>"      # 输出 selected_expert / top_candidates / score_detail
```

全量回归（**唯一可靠防线**）与单点调试：

```bash
python -m pytest tests/ -q
python -m pytest tests/test_version_sync.py -q
python -m pytest tests/test_workflow_check_gates.py::test_xxx -q
```

守卫只读诊断（首行 `MOUNTED=true/false` 才是结论；不写盘、恒 rc 0）：

```bash
node hooks/guard-dispatch.mjs --doctor --host=zcode
```

Claude Code Desktop 编排适配层（只写项目级 `.claude/agents/`，不碰 `~/.zcode`）：

```bash
node scripts/claude-agents.js install                                                # 交互：领域多选→专家多选（已装默认勾选）→确认
node scripts/claude-agents.js install --domains backend-architecture --experts all   # 按域/按专家部署
node scripts/claude-agents.js install --domains game-dev --force                     # 覆盖非注册表同名文件需 --force
node scripts/claude-agents.js show --domains backend-architecture                    # 全量目录 + 已装标记（查 id）
node scripts/claude-agents.js list                                                   # 已装清单（含文件缺失标记）
node scripts/claude-agents.js uninstall                                              # 交互：从已装清单选域/专家卸载
node scripts/claude-agents.js uninstall --domains backend-architecture --dry-run     # 按注册表清单卸载
node scripts/claude-agents.js uninstall --all --dry-run                              # 显式全卸（非交互环境唯一全卸方式）
python scripts/workflow_emit.py s1-design --task "<任务>" --expert <专家id> --root <项目根>  # 渲染 Workflow 脚本
python scripts/workflow_emit.py s2-spec --task "<任务>" --change <name> --author <id> [--reviewer <id>] --root <项目根>
python scripts/workflow_emit.py s5-implement --task "<任务>" --implementer <id> --reviewer <id> --plan <plan.md> --root <项目根>
python scripts/workflow_emit.py s8-archive --task "<任务>" --change <name> --expert <id> --root <项目根>
python scripts/workflow_emit.py bug-solutions --task "<任务>" --expert <id> --expert <id> --root <项目根>
python scripts/workflow_emit.py bug-evidence --task "<任务>" --plan <plan.md> --expert <id> --root <项目根>
```

## 架构要点（读多个文件才能得到的）

**规模轴判定顺序不可颠倒**（`classify_scale`）：Bug 优先 → readonly → large（架构信号优先于文件数）→ 中/轻量按文件数；**规模只能升级不能降级**（`scale_ratchet`）。Bug 判定要求「信号词 + 独立的故障语境」由**不同词**满足，否则「超时重试机制」会被误判成 Bug —— 这是 17/17 误判的结构性根因，`tests/test_bug_signals_word_boundary.py`、`test_scale_triage.py` 钉住。

**领域轴三层**：任务分类 → `manager-<category>`（总经理，用 slug 派发）→ 专家（用**中文显示名**作 `subagent_type`）。`zcode_expert_system()` 返回的 `selected_expert` **只是词元计数结果**：`semantic_selection_required=true` 时主控必须看 `top_candidates[].score_detail` 按业务语义复核，改判用 `build_dispatch_for_expert(专家名, task)`；专家名错或领域未装均抛 `ValueError`（带 difflib 近似建议），不静默降级。`scripts/llm_client.py`、`embedding_client.py` 是**空实现桩**（`get_embedding()` 恒 `None`），粗筛因此退化为本地词元重叠——这是刻意设计，别给它们接真 API。

**置信度语义**：`confidence` = 绝对证据 × top1-top2 margin；单 2 字关键词封顶 0.5，真并列 0.45，未装领域封顶 0.45。`<0.5` 或 `margin<0.15` → `blocking`，不产出实施/审查派发行。`confidence=0` 落 `business-support` 默认类，必须澄清而非硬套。

**工作流只适配 6 域**（`workflow_domains.applies_to`：前端与客户端 / 后端与架构 / 数据与测试 / 工程效能与质量 / 设计与创意 / 游戏开发）。其余 26 域只保留领域路由 + 语义精判 + 低置信阻断，`build_dispatch_plan` 会把 `stages`/`trim` 置空；这类域的 readonly 任务**不得降级 `general-purpose`**（fail-closed），只能派 analyst 或阻断。「已安装」≠「工作流适配」。

**`trim_matrix` 的 `条` 几乎等价于 `必`**：`workflow_check.py` 只对 `-` 跳过，其余标记都进入该阶段的检查器，且没有按项目属性触发的通用引擎。**唯一例外是 S2**：标记为 `条` 且调用方未传 `--change` 时发 SKIP（`inapplicable:trigger:openspec`），而 `必` 下同样情况判 FAIL（`unverifiable:change_required`）——触发条件是有没有传 `--change`，与 openspec 是否初始化无关。S8 无论 `条` 还是 `必`，无变更名时都 SKIP。轻量规模的 S2/S8、Bug 规模的 S1–S4/S8 都是 `条`，除 S2 外**不能当成可跳**。

**守卫放行 `general-purpose` 的闸门**（`guard-dispatch.mjs` 的 `degradeGate`，两处共用）：**无账本一律拒绝**（`no_ledger_scale`；`readonly`/`light` 的放行只发生在「有账本」前提下）；有账本时需同时满足 ① `progress.md` 前 60 行含 `<!-- plan_id: <12hex> -->` ② 锚点 HMAC-SHA256 验签通过 ③ `anchor.plan_id === ledger.plan_id` ④ `anchor.project_hash === sha256(findProjectRoot(cwd))` ⑤ 同根枚举 ⑥ **`sig_version === 'v3'` 且 `degrade_scope === 'general-purpose'`**（旧 v2 锚点一律拒）⑦ 账本 `## Scale` 与锚点 `scale` 均 ∈ readonly/light；⑧ 若账本标记声明了 `task:`/`agent:`，须与锚点逐项相等（`anchor_task_mismatch`/`anchor_agent_mismatch`；旧格式只有 `plan_id` 仍兼容）；另有 24h TTL（未来 >5min 视为无效）。签名只提高伪造门槛，**真实信任边界是白名单主门**。

**安装/卸载是单一入口** `scripts/install.js`（`bin/cli.js` 只转调，`--uninstall` 仅改 argv）。部署 6 步：插件缓存 → 独立技能目录 → 命令兜底目录 → `~/.zcode/agents/` 两侧都写 → `installed_plugins.json` 注册 → 运行时数据落 `~/.zcode/expert-system/context/`。安全契约：先校验后动手、删前 rename 备份、集合幂等（删陈旧 agent）、`--dry-run` 零写入、卸载按清单不按前缀扫。

## 测试与隔离

`tests/conftest.py` 的 autouse fixture 把 `ZCODE_EXPERT_CONTEXT_DIR` 与 `ZES_GUARD_KEY_FILE` 强制重定向到 `tmp_path`，`guard_key` fixture 每例生成随机密钥——**测试永不读写真实 `~/.zcode`**。另有多组用例自行把 `HOME`/`USERPROFILE`/`HOMEDRIVE`/`HOMEPATH` 指到临时目录（`test_dispatch_guard_hook.py`、`test_p5_install_safety.py`、`test_domain_install_*.py` 等）。新增涉及安装器或守卫的用例必须沿用这套隔离，否则绿色会随开发机状态漂移（有 `mode.default=enforce` 的机器上曾出现 17 failed / 干净 HOME 97 passed）。

依赖 node 的用例用 `pytest.mark.skipif(shutil.which("node") is None, ...)` 跳过。

## 绝不能做的事

1. **不要执行** `scripts/install.js`、`scripts/guard-mode.js`、`scripts/installed-domains.js`、`bin/cli.js`——它们一执行就**真实改写用户 `~/.zcode`**，且不解析 `--help`，试探即等于安装。分析必须静态读源码。
2. **不要在仓库内跑 `triage`/`plan`**——它们按 **cwd** 建账本（`.superpowers/sdd/` 等），会污染工作树。用仓库外目录作 cwd。
3. **不要用 `require()` / `import` 加载 `scripts/*.js`**——顶层即有副作用。
4. 跑全量 pytest 前确认理解 `HOME` 重定向用例：历史上曾因本机运行态删掉真实插件缓存与技能目录。不确定时先只跑单文件。
5. `/wf:*` 是命令文件协议（`commands/wf/*.md` 的 frontmatter 必须 `name: wf-<文件名>`），不是可执行脚本。

## 改动前的耦合点

| 要改什么 | 必须同步的位置 |
|---|---|
| 路由 / 派发 | `zcode_expert_system.py`（`score_breakdown`、`build_dispatch_for_expert`）+ `config/experts.json` + `tests/test_semantic_selection.py`、`test_domain_routing_mandatory.py` |
| 门禁 / 阶段 | `config/workflow.json` 优先；再改 `scripts/workflow_check.py` 的 `check_S0..S8`；`tests/test_workflow_check_gates.py`（用例最密）|
| 安装 / 卸载 | `scripts/install.js` + `scripts/installed_domains.py`/`installed-domains.js`（双语言同能力，两侧都在用）+ `tests/test_p5_install_safety.py`；改完**必须跑全量** |
| 守卫 | `hooks/guard-dispatch.mjs` + `tests/test_dispatch_guard_hook.py` + `tests/test_guard_anchor.py`；签名逻辑改动需同步 `zcode_dev_workflow.py` 与 `tests/test_guard_anchor.py`。Claude Code 适配（2026-12-09）：白名单同时接受专家 `id`（`addName(e.name)` + `addName(e.id)`）；`scriptPath` 允许但读取文件（≤2 MiB）做与内联 script 相同的静态校验，`name` 仍拒绝。验收修复（2026-12-10）：已装领域优先读 `<cwd>/.claude/agents/.zes-registry.json`（`installed-domains.js` 的 `loadAllInstalledDomains(cwd)`，与路由侧同源）；Workflow 路径回查 `uninstalled`（`domain_not_installed`）；`resumeFromRunId` 一律拒绝（含同时给 script）；`HOST_ENV_SIGNALS` 含 claude-code（`AI_AGENT`/`CLAUDE_CODE_SESSION_ID`，zcode 优先） |
| 锚点签名版本 | readonly/light 用 v3（带 `degrade_scope`），其余 v2；验签失败一律按「无锚点」处理 |
| 领域 / 专家清单 | `config/categories.json`、`config/experts.json`、`agents/*.md` 三处恒等式；`zcode_expert_system.CATEGORIES` 与 `llm_client.TASK_CATEGORIES` 两份手工副本 |
| Claude Code 编排适配 | `scripts/claude-agents.js` + `scripts/workflow_emit.py` + `templates/workflows/` + `zcode_expert_system._claude_installed_domains`（及 `zcode_dev_workflow._load_installed_domains` 的同一分支）+ `tests/test_claude_agents_export.py`；设计同步 `docs/claude-code-ultracode-fusion.md` |
| 发版版本号 | 以 `package.json` 为唯一真值，`tests/test_version_sync.py` 钉住这些位置：`package-lock.json`（顶层 + `packages.''`）、`config/workflow.json`、`config/experts.json`、`.zcode-plugin/plugin.json`、`.claude-plugin/marketplace.json`、`SKILL.md`（frontmatter + 标题）、`README.md`、`README_CN.md`、`hooks/guard-dispatch.mjs` 的 `GUARD_VERSION`。`skill_entry.py` 运行时读 `package.json`，不写死版本 |

## 已知陷阱（实测）

- **宿主信号只认 `ZCODE_*`**：ZCode 会注入 `CLAUDE_PROJECT_DIR` 等 `CLAUDE_*` 兼容变量，它们**不是**宿主信号；误用会让审计落错目录、`--doctor` 误报 `MOUNTED=false`。
- **`ZES_GUARD_MODE` 严格白名单**：拼错或非法值直接按 `enforce` 处理；有效模式 = strictest(env, 安装器写入的 `mode.default`)，`off` 不能把已写入的 `enforce` 降下来。
- **`package.json.files` 里的 `scripts/*.js` 是 npm glob**：字面 `existsSync` 必然 false，属正常。
- **ZCode 仍是主宿主；Claude Code 只做编排适配层**：Claude Code / Qoder 的部署分支、hooks 清单、安装脚本已于 2026-12-07 物理删除；2026-12-09 新增的 Claude Code Desktop 适配层只做两件事——把专家导出为项目级 `.claude/agents/<expert-id>.md`（`scripts/claude-agents.js`）、把九阶段派发渲染成 Workflow 脚本（`scripts/workflow_emit.py`），**不写 `~/.zcode`、不恢复旧三宿主安装器**。设计见 `docs/claude-code-ultracode-fusion.md`。部署产物（`.claude/agents/`、`.claude/workflows/`、`.claude/worktrees/`）已加入 `.gitignore`，不入库。
- **Claude Code 子代理 name 必须 ASCII**：用 `config/experts.json` 的 `id`（`expert-<domain>-<slug>`，全小写连字符），中文名只能进 `description`（`【专家：<中文名>】…`）与 Workflow 的 `label`。路由侧经 `zcode_expert_system._claude_installed_domains()` 优先读 `<cwd>/.claude/agents/.zes-registry.json`（存在即以其为已装领域）；测试把 `ZES_CLAUDE_AGENTS_REGISTRY` 指向不存在的隔离路径以禁用该分支（`tests/conftest.py` 已设；**不要用空串**——Windows 子进程会丢弃空值变量，分支反而被启用）。
- **中文 Windows 编码**：**5 个 CLI 入口**（`zcode_dev_workflow.py`、`zcode_expert_system.py`、`scripts/workflow_check.py`、`scripts/openspec_engine.py`、`skill_entry.py`）都在入口处首步 `_force_utf8_stdout()`，否则 CP936 终端遇 emoji 抛 `UnicodeEncodeError` 导致 rc=1、stdout 全空。新增 CLI 入口要照做，且不要改 `ensure_ascii`（`tests/test_cli_encoding.py` 覆盖其中部分入口）。
- **文档声称 ≠ 实盘（已修，保留为方法提醒）**：`SKILL.md` 的「相关文件」表曾长期写错数量，现已与实盘一致——5 份角色契约（`references/roles/`）、6 份 `stage-S*.md`（S1/S2/S3/S4/S5/S8，S6 与 S7 无独立规格）、4 份模板。**引用任何数量前仍先 `ls`**：本文档历史上多次写死行数与数量，每次改动后都会过期（2026-12-08 已把写死的行数全部移除）。
