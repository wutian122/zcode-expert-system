# zcode-expert-system 按领域分开安装 实施计划 v1

> **实施状态：v3.3.2 已实施（commit 1d635bd，2026-12-02）**。本 S3 实施计划已落地，
> 36 个任务全部完成：注册表（`installed-domains.json`）、安装器两层菜单、`--domains`
> 内部参数、按领域过滤部署、双清单同步、跨宿主升级清理、路由策略乙
> （`domain_not_installed` + `installed_fallback` 封顶 0.45 + `routing_warning` 中文名 +
> 未装专家 `ValueError`）、guard 白名单收窄与审计 `reason_code`、`workflow_domains.applies_to`
> 仅 6 域适配（W11/W12）、硬编码数字动态化、版本 3.3.2（13 处同步）。本文档保留原始计划
> 内容作为任务依据；实施结果以代码与测试（`tests/test_installed_domains*.py`、
> `tests/test_domain_not_installed.py`、`tests/test_workflow_applicable.py` 等）为准。
>
> **宿主范围注记（2026-12-04，v3.4.0 起）**：项目已收窄为**仅适配 ZCode**。本文中涉及 Claude Code /
> Qoder 的任务、裁决（如 P4=A）与跨宿主清理，描述的是 v3.3.2 实施当时的范围；相应适配代码与部署入口
> 其后已移除。正文保留原貌作为任务依据，现状以 `README_CN.md` 与源码为准。
>
> 阶段：S3 实施计划。本文件是 S3 阶段的**唯一新增交付物**，以规格 `docs/workflow-domain-install-spec.md`（下称「规格」）的章节编号为任务粒度来源，逐条落 Task。
> 项目：`E:/zcode-expert-system - qcoder`（npm 包 `zcode-expert-system@3.3.1`，见 `package.json:3`）。
> 硬约束：本阶段只允许新增本文件，不得修改任何现有文件；所有 file:line 引用均以当前仓库实测为准（S2 规格成文后未改动源码，行号一致）。

---

## 0. 计划基线

### 0.1 老板已批准的裁决（P1–P4，不得更改）

| 编号 | 裁决 | 落地任务 |
|---|---|---|
| **P1=A** | 工作流适用域 = 6 域（`frontend-client` / `backend-architecture` / `data-testing` / `engineering-quality` / `design-creative` / `game-dev`），其余 26 域走只读 analyst 主门 | T-4.1 / T-4.2 / T-4.3 |
| **P2=A** | 老用户升级默认行为 = 读注册表预勾选、可增减（增量安装），不做静默全量覆盖 | T-2.2 / T-2.5 / T-2.7 |
| **P3=A** | 未安装领域处置 = 硬阻断（策略乙：`domain_not_installed` + `confidence≤0.45`），不得用 `business-support` 兜底 | T-3.1 / T-3.2 / T-3.3 |
| **P4=A** | Qoder skills/agents 副本 = `copyDir` 跳过 `agents/` 子目录；`--keep-skill-agents` 保留作逃生开关（默认跳过） | T-2.6 |

### 0.2 复核阶段已裁定的 13 项技术项（T1–T13）

| 编号 | 内容 | 落地任务 |
|---|---|---|
| T1 | 领域菜单 raw-mode 多选 + `a` 全选/反选 + 0 项 Enter 提示 | T-2.2 |
| T2 | 注册表 `~/.host/expert-system/installed-domains.json` | T-1.1 / T-1.2 |
| T3 | 非 TTY 回退全选 + 内部 `--domains` 参数 | T-2.3 |
| T4 | `categories.json` 部署不裁剪（仍全量 32 类） | T-2.9 |
| T5 | 集合幂等基准 = 注册表 ∪ 本次选择 | T-2.7 |
| T6 | Python 宿主识别升级对齐 Node 侧 `HOST_ENV_SIGNALS`（修 D-1） | T-1.3 |
| T7 | `installed_fallback` 直接封顶 `confidence=0.45` | T-3.2 |
| T8 | `build_dispatch_for_expert` 未安装专家抛 `ValueError` | T-3.4 |
| T9 | 工作流组件全量部署不主动触发 | T-4.5 |
| T10 | 非工作流域不产锚点/不派 reviewer（readonly 走 analyst 白名单主门） | T-4.3 |
| T11 | `conflict_rulings` 新增 W11/W12 | T-4.6 |
| T12 | `skill_entry.py` / `install.js` 硬编码数字动态化 | T-5.1 |
| T13 | 新增 `installed_domains` 评测集 | T-6.3 |

### 0.3 复核发现的 2 个阻塞缺陷（D-1 / D-2）

| 编号 | 内容 | 落地任务 |
|---|---|---|
| **D-1** | Python 侧宿主识别仅用 `CLAUDE_PLUGIN_ROOT`（`zcode_expert_system.py:1294-1302` 判定点 `:1300`；`zcode_dev_workflow.py:238-256` 判定点 `:254`），ZCode 会话同时注入 `CLAUDE_*` 时误判 claude-code → 读错注册表。修复 = 新增 `detect_host()` 对齐 Node `HOST_ENV_SIGNALS`，**不动** `_qualified_subagent_type` 旧契约 | T-1.3 / T-1.4 |
| **D-2** | `deployed-agents.json`（agent 级，`scripts/install.js:1717-1722` 写入；`:2016` 卸载读取）与新增 `installed-domains.json`（领域级）双清单同步契约缺失。修复 = `deployed-agents.json` 加 `domain` 字段 + 双清单同步契约 | T-2.7 |

### 0.4 复核发现的 12 项遗漏（M1–M12）

| 编号 | 内容 | 落地任务 |
|---|---|---|
| M1 | docs/README/SKILL.md 文案（331/32 失真） | T-5.2 |
| M2 | 版本号 13 处 bump 清单 | T-5.3 |
| M3 | npm `files` 字段含新脚本 | T-5.4 |
| M4 | tests 夹具（`test_installed_domains.py` 等） | T-6.1 / T-6.2 |
| M5 | guard 审计记录「领域未安装」拒绝原因 | T-3.6 |
| M6 | context-manager 非工作流域 readonly 是否写 context | T-4.3 |
| M7 | `openspec_engine` 工作流适用域判定 | T-4.5 |
| M8 | `workflow_check --workflow-domain` 参数 | T-4.5 |
| M9 | 跨宿主升级路径（老全量→新部分领域旧文件清理） | T-2.10 |
| M10 | Qoder sqlite `agent_profiles` 按领域同步 | T-2.6 |
| M11 | ZCode 双写双侧过滤（插件缓存 `agents/` + 用户级 `~/.zcode/agents/`） | T-2.4 |
| M12 | `target-menu.js` 补 Qoder 项 | T-2.1 |

### 0.5 三项实测定稿（老板已确认，计划须忠实落地）

| 编号 | 实测定稿 | 落地任务 |
|---|---|---|
| **P4 定稿** | Qoder CN 0.6.1 实测**安全**：技能目录内不嵌 `agents/` 副本不影响 Qoder 派发。`copyDir` 跳过 `agents/` 子目录；`--keep-skill-agents` 保留作逃生开关（默认跳过，仅在 Qoder 真机回归异常时显式启用） | T-2.6 |
| **D-1 定稿** | 判定为**假警报**：实测 ZCode 会话**未注入** `CLAUDE_PLUGIN_ROOT`（仅注入 `CLAUDE_PROJECT_DIR` 等），当前 `_qualified_subagent_type` 不会误判。但 **T6 Python 宿主识别升级仍执行**——`detect_host()` 对齐 Node `HOST_ENV_SIGNALS` 是注册表读写正确性的前置（读对 `~/.zcode` vs `~/.claude`），与 `_qualified_subagent_type` 旧契约无关 | T-1.3 / T-1.4 |
| **S3 一致性单待定稿** | 新增一致性单测锁定三信号项集合 + 判定顺序 + `HOST_INFER_ORDER` + `legacyHostLabel` 边界：① `HOST_ENV_SIGNALS` 三宿主信号项集合与 Python `detect_host()` 逐字一致；② 判定顺序 zcode > qoder > claude-code；③ `HOST_INFER_ORDER=['zcode','claude-code','qoder']` 目录推断顺序一致；④ `legacyHostLabel` 仅在 unknown 时作审计标签、不参与挂载判定 | T-1.4 |

---

## 1. 任务总览

> 任务 ID 规则：`T-<规格章节号>.<序号>`。依赖列 `—` 表示无前置；`T-x.y` 表示须先完成。TDD 列「先写测试」指对应 §6 测试任务须先于本任务落地（红→绿）。

### §1 注册表与宿主识别

| 任务ID | 规格条目 | 改动文件 | 类型 | 依赖 | 验收判据 | TDD |
|---|---|---|---|---|---|---|
| T-1.1 | §1.2.1/§1.2.2/§1.2.3/§1.2.4/§1.3.4 | `zcode_expert_system.py`（新增 `installed_domains()`/`write_installed_domains()`/`detect_host()`） | 修改 | — | 注册表读写往返一致；缺失/损坏=全量 32；lru_cache 按宿主键；写后 cache_clear | T-6.1 先行 |
| T-1.2 | §1.4.1/§1.4.2/§1.4.3 | `scripts/installed-domains.js`（新增） | 新增 | — | 导出 5 函数；原子写；guard 可 require；缺失回退 null | T-6.1/T-6.4 先行 |
| T-1.3 | §1.3.1/§1.3.2/§1.3.3（D-1/T6） | `zcode_expert_system.py`（新增 `detect_host()`） | 修改 | T-1.1 | `ZCODE_*`+`CLAUDE_*` 并存→zcode；`_qualified_subagent_type` 行为不变 | T-1.4 先行 |
| T-1.4 | §1.3.3/§6.1.2（S3 一致性单测） | `tests/test_installed_domains.py`（新增，含一致性用例） | 新增 | T-1.1/T-1.2/T-1.3 | 三信号项集合+判定顺序+HOST_INFER_ORDER+legacyHostLabel 边界全锁 | — |

### §2 安装器改造

| 任务ID | 规格条目 | 改动文件 | 类型 | 依赖 | 验收判据 | TDD |
|---|---|---|---|---|---|---|
| T-2.1 | §2.1.2（M12） | `scripts/target-menu.js` | 修改 | — | detectTargets 含 qoder 项；selectTargets 支持 defaultChecked | T-6.2 先行 |
| T-2.2 | §2.2.1/§2.2.2/§2.2.3（T1） | `scripts/install.js`（新增 `selectDomains`） | 修改 | T-1.1 | `a` 全选/反选；0 项 Enter 提示；默认勾选=注册表项 | T-6.2 先行 |
| T-2.3 | §2.3.1/§2.3.2/§2.3.3（T3） | `scripts/install.js`（`--domains` 解析 + `install` 签名） | 修改 | T-2.2 | 非 TTY 全选；`--domains` 校验非法退出；优先级显式>菜单>回退 | T-6.2 先行 |
| T-2.4 | §2.4.1/§2.4.2（M11） | `scripts/install.js`（插件缓存 + 用户级 agents 过滤） | 修改 | T-1.1 | 双侧只写 selectedAgentFiles；数量校验=过滤后源数 | T-6.2 先行 |
| T-2.5 | §2.4.3 | `scripts/install.js`（`deployClaudeCode` 过滤） | 修改 | T-1.1 | Claude agents 只复制选中；363 校验改 selectedAgentFiles.size | T-6.2 先行 |
| T-2.6 | §2.4.4/§2.4.5（M10/P4） | `scripts/install-qoder.js`、`scripts/install.js`（`copyDir` skip agents） | 修改 | T-1.1 | Qoder agents+sqlite 只含选中；技能目录不嵌 agents 副本；`--keep-skill-agents` 开关 | T-6.2 先行 |
| T-2.7 | §2.5.1/§2.5.2/§2.5.3（T5/D-2） | `scripts/install.js`（幂等基准 + `deployed-agents.json` domain 字段 + 双清单） | 修改 | T-2.4/T-2.5/T-2.6 | stale=全量−(注册表∪本次)；每项带 domain；set(domain)==set(domains) | T-6.2 先行 |
| T-2.8 | §2.6.1/§2.6.2/§2.6.3 | `scripts/install.js`（uninstall 两层菜单） | 修改 | T-2.2/T-2.7 | 两层菜单；只删所选；双清单重建 | T-6.2 先行 |
| T-2.9 | §2.7.1/§2.7.2/§2.7.3（T4） | `scripts/install.js`、`scripts/install-qoder.js`（preflight/verify 动态化） | 修改 | T-2.4 | categories.json 仍 32 类；agents 数量=selectedAgentFiles.size | T-6.2 先行 |
| T-2.10 | §2.8.1/§2.8.2/§2.8.3/§2.8.4（M9） | `scripts/install.js`（跨宿主升级清理） | 修改 | T-2.7 | 老全量→子集清 26 域 agent；commands/skills 不清理；dry-run 可见 | T-6.2 先行 |

### §3 路由/语义精判

| 任务ID | 规格条目 | 改动文件 | 类型 | 依赖 | 验收判据 | TDD |
|---|---|---|---|---|---|---|
| T-3.1 | §3.1.1/§3.1.2/§3.1.3 | `zcode_expert_system.py`（`zcode_expert_system()` 新增字段） | 修改 | T-1.1 | `domain_not_installed`/`not_installed_category` 正确；与 no_expert 区分 | T-6.1 先行 |
| T-3.2 | §3.2.1/§3.2.2/§3.2.3（T7） | `zcode_expert_system.py`（installed_fallback 重算+封顶） | 修改 | T-3.1 | 已装类内重算；confidence=min(conf,0.45)；无备选→no_expert | T-6.1 先行 |
| T-3.3 | §3.3.1/§3.3.2 | `zcode_expert_system.py`（routing_warning 文案） | 修改 | T-3.1/T-3.2 | warning 含真实中文名+建议安装+低置信兜底；与既有 warning 并存 | T-6.1 先行 |
| T-3.4 | §3.4.1/§3.4.2（T8） | `zcode_expert_system.py`（`build_dispatch_for_expert` 未装抛 ValueError） | 修改 | T-1.1 | 未装专家抛 ValueError；建议名单只列已装 | T-6.1 先行 |
| T-3.5 | §3.5.1/§3.5.2 | `hooks/prepend-global-rules-reminder.mjs`、`SKILL.md`、`AGENTS.md` | 修改 | T-3.1 | 三处文案同步增补；低置信表增行 | — |
| T-3.6 | §3.6.1/§3.6.2/§3.6.3（M5） | `hooks/guard-dispatch.mjs`（loadWhitelist 收窄 + decide reasonCode） | 修改 | T-1.2 | 白名单减未装；deny reason_code=domain_not_installed；fail-open 回退 | T-6.4/T-6.5 先行 |

### §4 工作流适配

| 任务ID | 规格条目 | 改动文件 | 类型 | 依赖 | 验收判据 | TDD |
|---|---|---|---|---|---|---|
| T-4.1 | §4.1.1/§4.1.2 | `config/workflow.json`（新增 workflow_domains 块） | 修改 | — | applies_to 恰 6 域；单一声明源 | — |
| T-4.2 | §4.2.1/§4.2.2 | `zcode_dev_workflow.py`（build_dispatch_plan + triage 输出） | 修改 | T-4.1/T-3.1 | plan 含 workflow_applicable；triage 输出「工作流适配：是/否」 | T-6.3 先行 |
| T-4.3 | §4.3.1–§4.3.5（T10/M6） | `zcode_dev_workflow.py`（非工作流域行为） | 修改 | T-4.2 | stages/trim 置空；不产 plan_id/不写 dispatch.json/不派 reviewer；readonly 仍写 context | T-6.3 先行 |
| T-4.4 | §4.4.1/§4.4.2 | `zcode_dev_workflow.py`（跨域最优类+主控覆写） | 修改 | T-4.2 | 跨域按 winner 判；主控覆写优先 | T-6.3 先行 |
| T-4.5 | §4.5.1/§4.5.2/§4.5.3（T9/M7/M8） | `scripts/workflow_check.py`、`scripts/openspec_engine.py` | 修改 | T-4.1 | `--workflow-domain` 非 6 域全 SKIP；openspec 非工作流域 S2/S8 skipped | T-6.3 先行 |
| T-4.6 | §4.6.1/§4.6.2（T11） | `config/workflow.json`（conflict_rulings W11/W12） | 修改 | T-4.1 | W11/W12 条文存在 | — |
| T-4.7 | §4.7.1 | `zcode_dev_workflow.py`（readonly 不降级文案） | 修改 | T-4.3 | 非工作流域 readonly 声明「不得降级 general-purpose」 | — |

### §5 文案/版本/打包

| 任务ID | 规格条目 | 改动文件 | 类型 | 依赖 | 验收判据 | TDD |
|---|---|---|---|---|---|---|
| T-5.1 | §5.1.1/§5.1.2/§5.1.3（T12） | `skill_entry.py`、`scripts/install.js`、`hooks/prepend-global-rules-reminder.mjs` | 修改 | — | 无硬编码 331/32/363；运行时动态计数 | T-6.1 先行 |
| T-5.2 | §5.2.1/§5.2.2（M1） | `README.md`、`README_CN.md`、`SKILL.md`、`docs/workflow-fusion-design.md` | 修改 | — | 文案含「按领域安装」；无 331/32 失真 | — |
| T-5.3 | §5.3.1/§5.3.2（M2） | 13 处版本号文件（见 §5.3.1 表） | 修改 | T-5.1 | 13 处版本号=3.4.0；一致性测试绿 | T-6.4 先行 |
| T-5.4 | §5.4.1（M3） | `package.json`（files 已覆盖，加 require 链测试） | 修改 | T-1.2 | `npm pack --dry-run` 含 installed-domains.js；require 链无 MODULE_NOT_FOUND | T-6.4 先行 |

### §6 测试

| 任务ID | 规格条目 | 改动文件 | 类型 | 依赖 | 验收判据 | TDD |
|---|---|---|---|---|---|---|
| T-6.1 | §6.1.1/§6.1.2（M4） | `tests/test_installed_domains.py`（新增） | 新增 | T-1.1/T-1.2/T-1.3 | 8 用例全绿；夹具安全闸 skip 保护 | — |
| T-6.2 | §6.2.1/§6.2.2/§6.2.3（M4） | `tests/test_p5_install_safety.py`、`tests/test_qoder_install.py`（扩展） | 修改 | T-2.x 全部 | 子集安装/跨宿主升级用例绿 | — |
| T-6.3 | §6.3.1/§6.3.2（T13） | `tests/test_installed_domains_eval.py`（新增） | 新增 | T-3.x/T-4.x | ≥30 未装领域 100% domain_not_installed；≥10 已装 6 域 workflow_applicable | — |
| T-6.4 | §6.4.1 | `tests/test_hooks.py`（扩展四闸门） | 修改 | T-3.6 | whitelist 闸门 deny/allow/fail-open 三态绿 | — |
| T-6.5 | §6.5.1 | `tests/test_dispatch_guard_hook.py`（新增 deny 用例） | 修改 | T-3.6 | 未装专家 deny+reason_code；已装 allow | — |

**任务总数：36 个**（§1×4 + §2×10 + §3×6 + §4×7 + §5×4 + §6×5 = 36）。

---

## 2. 任务详情

> 每个任务给出：对应规格条目、改动文件清单（file:line）、改动类型、依赖、验收判据、TDD 要求、风险与回退。所有行号以当前仓库实测为准。

### §1 注册表与宿主识别

#### T-1.1 Python 注册表读写（`installed_domains` / `write_installed_domains`）

- **对应规格**：§1.2.1（格式）/§1.2.2（路径按宿主分开）/§1.2.3（缺失=全量兼容）/§1.2.4（lru_cache+invalidate）/§1.3.4（读写函数）
- **改动文件**：
  - `zcode_expert_system.py`：新增模块级函数 `installed_domains()`、`write_installed_domains(domains, host=None)`；新增 `functools.lru_cache` 导入（文件头 import 区，约 `:1-30`）。
- **改动类型**：修改（新增函数，不改既有函数签名）
- **依赖**：—
- **实现要点**：
  1. `installed_domains()`：`@lru_cache(maxsize=1)`，缓存键含宿主 id（`detect_host()` 结果，见 T-1.3）。读 `<hostHome>/expert-system/installed-domains.json`；文件不存在/不可读/JSON 损坏 → 返回 `frozenset(categories.json 全部 32 键)`（§1.2.3）。
  2. `<hostHome>` 解析与 `hooks/guard-dispatch.mjs:142-146` 的 `hostHomes` + `:222-229` 的 `guardDirOfHost` 同源：`zcode`→`~/.zcode`、`claude-code`→`~/.claude`、`qoder`→`~/.qoder`（存在）否则 `~/.qoder-cn`。
  3. `write_installed_domains(domains, host=None)`：`host=None` 时调 `detect_host()`；原子写（tmp + `os.replace`）；写 `{version, host, domains, updated_at}`，`version` 运行时读 `package.json:3`（T-5.1 动态化后）；写后 `installed_domains.cache_clear()`。
  4. 注册表落 `expert-system/` 目录（非 `guard/` 子目录，避免与密钥混放，§1.2.2 说明）。
- **验收判据**：`write_installed_domains(['frontend-client'])` → `installed_domains()=={'frontend-client'}`；`cache_clear()` 后重读一致；无注册表→32 键全集；坏 JSON→全集。
- **TDD 要求**：先落地 T-6.1 的 `test_registry_roundtrip`/`test_registry_missing_is_full`/`test_registry_corrupt_is_full`（红），再实现本任务转绿。
- **风险与回退**：lru_cache 跨宿主串读风险 → 缓存键必须含宿主 id；回退 = 删除新增函数，恢复无注册表逻辑（旧行为全量）。

#### T-1.2 Node 注册表模块（`scripts/installed-domains.js`）

- **对应规格**：§1.4.1（新文件 5 导出）/§1.4.2（被 guard 共用）/§1.4.3（npm 打包）
- **改动文件**：
  - `scripts/installed-domains.js`：**新增**（CommonJS）。
- **改动类型**：新增
- **依赖**：—
- **实现要点**：
  1. 导出 `detectHost()`：逻辑与 `hooks/guard-dispatch.mjs:133-216` 的 `explicitHost`/`detectHost`/`hostIdentity` 同源。信号表 `HOST_ENV_SIGNALS`（`hooks/guard-dispatch.mjs:133-138`）逐字复制为模块常量；`HOST_INFER_ORDER`（`:140`）复制。允许两处同源副本（不强制重构 guard），由 T-1.4 一致性单测锁定。
  2. `registryPath(host)`：按 §1.2.2 返回绝对路径。
  3. `readInstalledDomains(host)`：缺失/损坏 → `null`（调用方按全量兼容）。
  4. `writeInstalledDomains(host, domains, version)`：原子写（tmp + rename），写 `{version, host, domains, updated_at}`。
  5. `loadAllInstalledDomains()`：聚合三宿主注册表，供 guard 白名单收窄（T-3.6）与跨宿主升级（T-2.10）。
- **验收判据**：5 函数可 require；`writeInstalledDomains` 后 `readInstalledDomains` 往返一致；缺失返回 null。
- **TDD 要求**：T-6.1 的 Node 侧用例（或 T-6.4 require 链）先行。
- **风险与回退**：与 guard 信号表双副本漂移 → T-1.4 一致性单测兜底；回退 = 删除文件，guard 回退全集（fail-open）。

#### T-1.3 Python 宿主识别升级 `detect_host()`（D-1/T6）

- **对应规格**：§1.3.1（新增纯函数）/§1.3.2（zcode 优先）/§1.3.3（不动 `_qualified_subagent_type` 旧契约）
- **改动文件**：
  - `zcode_expert_system.py`：新增模块级函数 `detect_host()`（放在 `_qualified_subagent_type`（`:1294-1302`）附近，但**不修改**该函数）。
- **改动类型**：修改（新增函数）
- **依赖**：T-1.1（`installed_domains` 调用 `detect_host`）
- **实现要点**：
  1. 返回 `str` ∈ `zcode|claude-code|qoder|unknown`。
  2. 判定顺序逐字对齐 Node `HOST_ENV_SIGNALS`（`hooks/guard-dispatch.mjs:133-138`）：
     - 显式信号（先命中先返回）：`ZCODE_PLUGIN_ROOT`/`ZCODE_HOME`/`ZCODE_SESSION_ID`/`ZCODE_RUNTIME_ENV`/`ZCODE_APP_VERSION` → `zcode`；`QODER_HOME`/`QODER_PRODUCT_ID` → `qoder`；`CLAUDE_PLUGIN_ROOT`/`CLAUDE_PROJECT_DIR` → `claude-code`。
     - 无显式信号 → 目录证据推断，顺序 `zcode > claude-code > qoder`（对齐 `HOST_INFER_ORDER`，`hooks/guard-dispatch.mjs:140`）：`~/.zcode/expert-system/guard` 或 `~/.zcode` 存在 → `zcode`；否则 `~/.claude...` → `claude-code`；否则 `~/.qoder`/`~/.qoder-cn` → `qoder`。
     - 都无 → `unknown`。
  3. **关键**：`ZCODE_*` 信号优先于 `CLAUDE_*`（§1.3.2）。
  4. **不改** `_qualified_subagent_type`（`zcode_expert_system.py:1294-1302`）与 `zcode_dev_workflow.py:238-256` 的既有行为——它决定 `subagent_type` 是否加 `zcode-expert-system:` 前缀，属派发名格式，与「读哪个注册表」是两件事（§1.3.3）。避免回归 `tests/test_p13_host_signal_priority.py` 锁定的旧契约。
- **验收判据**：`ZCODE_SESSION_ID` + `CLAUDE_PROJECT_DIR` 并存 → `detect_host()=='zcode'`；仅 `CLAUDE_PLUGIN_ROOT` → `claude-code`；仅 `QODER_HOME` → `qoder`；`_qualified_subagent_type` 行为不变（`test_p13_host_signal_priority.py` 仍绿）。
- **TDD 要求**：T-1.4 的 `test_detect_host_*` 先行（红）。
- **风险与回退**：误改 `_qualified_subagent_type` 导致派发名回归 → 严禁；回退 = 删除 `detect_host()`，`installed_domains` 回退用 `CLAUDE_PLUGIN_ROOT` 旧判据（但 D-1 假警报下不阻塞）。

#### T-1.4 S3 一致性单测（锁三信号项集合+判定顺序+HOST_INFER_ORDER+legacyHostLabel 边界）

- **对应规格**：§1.3.3/§6.1.2（S3 实测定稿）
- **改动文件**：
  - `tests/test_installed_domains.py`：**新增**（本任务先建文件骨架，T-6.1 补全其余用例）。
- **改动类型**：新增
- **依赖**：T-1.1/T-1.2/T-1.3
- **实现要点**（四锁）：
  1. **三信号项集合锁**：解析 `hooks/guard-dispatch.mjs` 的 `HOST_ENV_SIGNALS` 与 Python `detect_host()` 的信号表，断言三宿主信号项集合逐字相等（zcode 5 项 / qoder 2 项 / claude-code 2 项）。
  2. **判定顺序锁**：断言 zcode > qoder > claude-code（显式信号命中顺序）。
  3. **HOST_INFER_ORDER 锁**：断言目录推断顺序 `['zcode','claude-code','qoder']` 两侧一致。
  4. **legacyHostLabel 边界锁**：断言 `legacyHostLabel`（`hooks/guard-dispatch.mjs:158-162`）仅在 `unknown` 时作审计标签、不参与挂载/模式/审计目录判定；Python 侧无对应逻辑（不引入 legacy 标签）。
- **验收判据**：四锁用例全绿；未来任一侧信号表漂移立即红。
- **TDD 要求**：本任务即测试任务，无前置。
- **风险与回退**：解析 `.mjs` 文本脆弱 → 用正则提取常量块，失败则 skip 并 WARN（不阻断）；回退 = 删除本任务用例。

### §2 安装器改造

#### T-2.1 `target-menu.js` 补 Qoder 项（M12）

- **对应规格**：§2.1.2（M12）
- **改动文件**：
  - `scripts/target-menu.js`：`detectTargets`（`:24-38`）补第三项 qoder；`selectTargets`（`:44-125`）的 `checked` 初始化（`:53`）改为支持 `defaultChecked`。
- **改动类型**：修改
- **依赖**：—
- **实现要点**：
  1. `detectTargets` 返回数组追加 `{ id:'qoder', label:'Qoder', hint:'~/.qoder | ~/.qoder-cn', detected: fs.existsSync(~/.qoder)||fs.existsSync(~/.qoder-cn), defaultChecked:false }`。
  2. `selectTargets` 的 `checked = options.map((o) => o.detected)`（`:53`）改为 `checked = options.map((o) => o.defaultChecked !== false && o.detected)`，与 `scripts/install.js:1225-1229` 对齐。
- **验收判据**：`detectTargets(home)` 返回 3 项；Qoder 默认不勾选（`defaultChecked:false`）。
- **TDD 要求**：T-6.2 的 target-menu 用例先行。
- **风险与回退**：Qoder 被默认勾选违背「须显式选择」→ 已用 `defaultChecked:false` 规避；回退 = 还原 `:53`。

#### T-2.2 第二层领域菜单 `selectDomains`（T1）

- **对应规格**：§2.2.1/§2.2.2/§2.2.3（T1）
- **改动文件**：
  - `scripts/install.js`：新增 `selectDomains(options, opts)`（复用 `selectTargets` raw-mode 骨架 `:1210-1304`）。
- **改动类型**：修改（新增函数）
- **依赖**：T-1.1（读注册表定 defaultChecked）
- **实现要点**：
  1. `options` 由 `config/categories.json` 生成：每项 `{ id: slug, label: name, hint: manager + ' · ' + expert_count + ' 专家', defaultChecked }`。
  2. **T1 交互**：↑/↓ 移动、Space 切换、**`a` 全选/反选**（已全选→全不选；否则全选）、Enter 确认、Ctrl+C 取消。`a` 键处理加在 `onData`（`:1270-1295` 附近）按键分支。
  3. **0 项 Enter 提示**：Enter 时 `chosen.length===0` → 打印 `❌ 至少需要选择一个领域。` + `process.exit(1)`（对齐 `:1258-1262`）。
  4. **默认勾选（P2=A）**：老用户（注册表存在）→ `defaultChecked = 注册表含该 slug`；新用户（无注册表）→ `defaultChecked=false`（全不勾）。
  5. **菜单顺序**：按 `categories.json` 键序（`Object.keys`，`config/categories.json:2` 起），6 工作流域不置顶。
- **验收判据**：`a` 键全选/反选生效；0 项 Enter 退出码 1；老用户预勾选注册表项。
- **TDD 要求**：T-6.2 先行。
- **风险与回退**：raw-mode 按键与宿主菜单冲突 → 独立函数不共享状态；回退 = 删除 `selectDomains`。

#### T-2.3 非 TTY 回退全选 + `--domains` 内部参数（T3）

- **对应规格**：§2.3.1/§2.3.2/§2.3.3（T3）
- **改动文件**：
  - `scripts/install.js`：新增 `--domains` 解析（仿 `parseTargetsArg`，`:2171`）；`install(targets, domains)` 签名（`:1366`）扩展；`main()`（`:2240`）末尾 `install(targets)` → `install(targets, parsedDomains)`。
- **改动类型**：修改
- **依赖**：T-2.2
- **实现要点**：
  1. 非 TTY（`!process.stdin.isTTY || !process.stdout.isTTY`，对齐 `:1217-1219`）→ 打印 `（非交互终端，默认全选 32 领域）` + 返回全部 32 slug。
  2. `--domains=slug1,slug2`（或 `--domains slug1,slug2`）：校验每 slug ∈ `categories.json` 键集，非法 → `log('❌ 未知领域：...')` + `process.exit(1)`；空列表 → `process.exit(1)`；不对外文档化。
  3. 优先级：`--domains` 显式 > 交互菜单 > 非 TTY 全选。
  4. `install(targets, domains)`：`domains===null` 走菜单/回退；非 null 直接用。
- **验收判据**：非 TTY 返回 32 slug；`--domains=frontend-client` 只装该域；非法 slug 退出 1。
- **TDD 要求**：T-6.2 先行。
- **风险与回退**：`--domains` 误用 → `process.exit(1)` 校验；回退 = 还原签名与 main 调用。

#### T-2.4 ZCode 双写双侧过滤（M11）

- **对应规格**：§2.4.1（过滤基准集合）/§2.4.2（M11）
- **改动文件**：
  - `scripts/install.js`：插件缓存 `agents/`（`:1455-1475`）`mdFiles` 过滤 + 数量校验（`:1466-1471`）；用户级 `~/.zcode/agents/`（`:1651-1735` 的「3. 32 个总经理子智能体」段）循环加 `if (!selectedAgentFiles.has(file)) continue;`。
- **改动类型**：修改
- **依赖**：T-1.1
- **实现要点**：
  1. `selectedSet = new Set(domains)`；`selectedAgentFiles` = 每 slug 的 `manager-<slug>.md` + 每 `expert_ids` 加 `.md`。
  2. 插件缓存：`mdFiles = mdFiles.filter(f => selectedAgentFiles.has(f))`；数量校验改「写入数 === 过滤后源数」，不再硬比 363。
  3. 用户级：`for (const file of fs.readdirSync(agentsSrc))` 循环加 `if (!selectedAgentFiles.has(file)) continue;`；`deployedAgentNames` 只含选中项。
- **验收判据**：只装 `frontend-client` → `~/.zcode/agents/` 只含 9 个 agent（1 manager + 8 expert）；插件缓存同。
- **TDD 要求**：T-6.2 的 `test_install_subset_domains` 先行。
- **风险与回退**：过滤遗漏导致幽灵可派发 → 数量校验兜底；回退 = 移除 filter 与 continue。

#### T-2.5 Claude 市场目录过滤

- **对应规格**：§2.4.3
- **改动文件**：
  - `scripts/install.js`：`deployClaudeCode`（`:1021`）的 `copyDir(agents) → claudePluginRoot/agents`（`:1083-1085`）改逐文件复制 `selectedAgentFiles`（或 copyDir 后删未选）；数量校验（`:1159-1160` 硬编码 363）改「=== selectedAgentFiles.size」。
- **改动类型**：修改
- **依赖**：T-1.1
- **实现要点**：只复制 `selectedAgentFiles`；363 校验动态化。
- **验收判据**：Claude 侧 agents 只含选中领域。
- **TDD 要求**：T-6.2 先行。
- **风险与回退**：copyDir 后删未选可能误删 → 逐文件复制优先；回退 = 还原 copyDir。

#### T-2.6 Qoder agents+sqlite 同步过滤（M10）+ skills/agents 副本过滤（P4）

- **对应规格**：§2.4.4（M10）/§2.4.5（P4，含 P4 定稿）
- **改动文件**：
  - `scripts/install-qoder.js`：`sourceAgentFiles()`（`:923-933`）加 `selectedSet` 过滤；`installAgents()`（`:774-808`）只部署选中；`syncAgentRecords()`（`:881-921`）`files` 只传选中、`agent_profiles` 只归档/恢复选中行；`removeStaleAgents()`（`:974-991`）以「注册表∪本次选择」为保留集（T5）。
  - `scripts/install.js`：`copyDir`（`:238-255`）复制技能目录（`:1443`）时 `opts.skip` 增加 `'agents'`；新增 `--keep-skill-agents` 开关（默认跳过）。
  - `scripts/install-qoder.js`：`copyDir(PROJECT_ROOT, SKILL_DIR)`（`:659`）同样跳过 `agents/`。
- **改动类型**：修改
- **依赖**：T-1.1
- **实现要点**：
  1. **P4 定稿**：Qoder CN 0.6.1 实测安全，`copyDir` 跳过 `agents/` 子目录；`--keep-skill-agents` 保留作逃生开关（默认跳过，仅 Qoder 真机回归异常时显式启用）。
  2. **M10**：`agent_profiles`（sqlite）只归档/恢复选中行——未装领域 agent 不进 Qoder 界面。
- **验收判据**：Qoder 只部署选中领域 agent；`agent_profiles` 只含选中行（mock sqlite）；技能目录无 `agents/` 子树；`--keep-skill-agents` 可回退为嵌入。
- **TDD 要求**：T-6.2 的 `test_qoder_install_subset` 先行。
- **风险与回退**：Qoder 真机依赖技能目录 agents 副本（P4 待查证，见 §6）→ `--keep-skill-agents` 逃生；回退 = 去掉 skip 与开关。

#### T-2.7 集合幂等基准=注册表∪本次选择（T5）+ `deployed-agents.json` 加 domain 字段与双清单同步契约（D-2）

- **对应规格**：§2.5.1（T5）/§2.5.2（D-2 domain 字段）/§2.5.3（D-2 双清单同步契约）
- **改动文件**：
  - `scripts/install.js`：`stale` 计算（`:1700-1712`）`currentSet` 改「注册表∪本次选择」；`deployed-agents.json` 写入（`:1717-1722`）升级为对象数组带 `domain`；卸载读取（`:2016-2060`）兼容旧/新格式；新增双清单写入（先 `deployed-agents.json` 再 `installed-domains.json`，失败回滚或记 `sync_warning`）。
- **改动类型**：修改
- **依赖**：T-2.4/T-2.5/T-2.6
- **实现要点**：
  1. **T5**：`currentSet` = 「注册表∪本次选择」的 agent 文件集；`stale = previousAgents.filter(n => !currentSet.has(n))`——本次没选但注册表已装的领域 agent **不删**（增量安装，P2=A）。
  2. **D-2 domain 字段**：`deployed-agents.json` 升级为 `{version, agents:[{file, domain}]}`；`domain` 由 `EXPERT_CATEGORY`（`:214-236`）查得，manager 的 domain=slug。
  3. **兼容读**：`typeof item === 'string' ? item : item.file`。
  4. **双清单契约**：`set(每个 agent.domain) === set(installed-domains.domains)`；写序先 agents 后 domains；第二步失败回滚第一步或记 `sync_warning` 并在 verifyDeployment 报 FAIL。
- **验收判据**：`deployed-agents.json` 每项带 `domain`；`set(domain)==set(domains)`；增量安装不删已装领域。
- **TDD 要求**：T-6.2 先行。
- **风险与回退**：双清单不一致 → verifyDeployment FAIL 兜底；回退 = 还原字符串数组 + 单清单。

#### T-2.8 uninstall 两层菜单只删所选

- **对应规格**：§2.6.1/§2.6.2/§2.6.3
- **改动文件**：
  - `scripts/install.js`：`main()` 卸载分支（`:2240-2270`）改两层；卸载 agent 循环（`:2026-2052`）只删 `selectedSet`；双清单重建。
- **改动类型**：修改
- **依赖**：T-2.2/T-2.7
- **实现要点**：
  1. 第一层宿主菜单复用 `selectTargets(..., {action:'从哪些工具卸载', precheckAllDetected:true})`（`:2243-2250`）。
  2. 第二层领域菜单：每宿主读 `installed-domains.json`（缺失=全量 32），`selectDomains` 预勾选已装。
  3. 只删 `selectedSet` 对应 agent；`deployed-agents.json` 重建为保留项；`installed-domains.json` 重建为剩余已装。
  4. 非 TTY 无 `--domains` → 全选已装（等价全卸载）；`--domains` 指定则只卸这些。
- **验收判据**：两层菜单；只删所选；双清单同步。
- **TDD 要求**：T-6.2 先行。
- **风险与回退**：误删未选领域 → selectedSet 严格过滤；回退 = 还原单层卸载。

#### T-2.9 preflight/verifyDeployment 适配（T4）

- **对应规格**：§2.7.1（T4 categories 不裁剪）/§2.7.2（agents 数量动态）/§2.7.3（Qoder preflight）
- **改动文件**：
  - `scripts/install.js`：`checkCategoriesProfile`（`:555-585`）32 类校验（`:569-570`）**不变**；`verifyDeployment`（`:588-613`）与 `preflight`（`:615-695`，含 `:674-678`）硬编码改 `selectedAgentFiles.size`；`preflight` 增「`--domains` 每 slug ∈ categories.json」前置校验（任何 `rmSync` 之前）。
  - `scripts/install-qoder.js`：`preflight`（`:570-626`，含 `managers=32` 校验 `:592-594`）改按 `selectedSet` 动态；`verifyDeployment`（`:551`）不变。
- **改动类型**：修改
- **依赖**：T-2.4
- **实现要点**：`categories.json` 仍全量 32 类（T4）；agents 数量校验=本次 `selectedAgentFiles.size`；先校验后删除（延续 `tests/test_p5_install_safety.py:1-40` 安全闸）。
- **验收判据**：部署 `categories.json` 仍 32 类；agents 数量校验按领域动态；非法 `--domains` 在删除前拦截。
- **TDD 要求**：T-6.2 先行。
- **风险与回退**：校验遗漏导致半毁 → 前置校验兜底；回退 = 还原硬编码（但 T12 要求动态化，回退仅临时）。

#### T-2.10 跨宿主升级路径清理（M9）

- **对应规格**：§2.8.1/§2.8.2/§2.8.3/§2.8.4（M9）
- **改动文件**：
  - `scripts/install.js`：跨宿主升级清理逻辑（镜像 §2.4 过滤，`stale = 全量32 − (注册表∪本次选择)`）。
- **改动类型**：修改
- **依赖**：T-2.7
- **实现要点**：
  1. 老用户（v3.3.1 全量 32 域）升级选「仅 6 域」→ 清 26 域 agent（`~/.zcode/agents/`、插件缓存、Claude、Qoder 各宿主独立）。
  2. 清理依据=「注册表（缺失=全量 32）∪本次选择」为保留集（T5）。
  3. `commands/wf/*`、`vendor/skills/*`、`skills/zcode-expert-system` **不清理**（§2.4.6）；`deployed-commands.json`/`deployed-skills.json` 不动。
  4. `--dry-run` 打印将删 stale agent 数与领域清单，不实际删（`DRY_RUN` 契约 `:77`）。
- **验收判据**：全量→子集清 26 域 agent；双清单同步；dry-run 可见。
- **TDD 要求**：T-6.2 的 `test_upgrade_full_to_subset` 先行。
- **风险与回退**：误删 commands/skills → 明确不清理；回退 = 跳过 stale 清理（保留幽灵，但不误删）。

### §3 路由/语义精判

#### T-3.1 策略乙：`domain_not_installed`/`not_installed_category`

- **对应规格**：§3.1.1（分类层不改）/§3.1.2（汇总层新增标记）/§3.1.3（与 no_expert 区分）
- **改动文件**：
  - `zcode_expert_system.py`：`zcode_expert_system()`（`:1430-1600`）返回 dict 新增 `domain_not_installed: bool`、`not_installed_category: str|None`。
- **改动类型**：修改
- **依赖**：T-1.1
- **实现要点**：
  1. `classify_task_with_evidence`（`:649-794`）的 `KEYWORD_MAP` 与打分**不动**（分类仍按 32 类全量）。
  2. winner slug ∉ `installed_domains()` → `domain_not_installed=true`、`not_installed_category=winner`。
  3. 与 `no_expert`（`:1487-1493`）互斥语义不同：前者「领域存在但未装」，后者「领域装了但挑不出专家」。
- **验收判据**：注册表只装 `frontend-client`，任务 winner=data-database → `domain_not_installed==True`、`not_installed_category=='data-database'`。
- **TDD 要求**：T-6.1 的 `test_domain_not_installed_blocks` 先行。
- **风险与回退**：分类层误改 → 严禁动 KEYWORD_MAP；回退 = 移除新字段。

#### T-3.2 `installed_fallback` 封顶 confidence=0.45（T7）

- **对应规格**：§3.2.1（已装类内重算）/§3.2.2（T7 封顶）/§3.2.3（无已装备选）
- **改动文件**：
  - `zcode_expert_system.py`：`zcode_expert_system()` 内 winner 重算 + confidence 封顶。
- **改动类型**：修改
- **依赖**：T-3.1
- **实现要点**：
  1. `domain_not_installed=true` → 在 `installed_domains()` 内对 `alternatives`（`:702`）过滤已装类，存在则 winner 改「已装备选中得分最高者」，`confidence_detail` 记 `installed_fallback=true`、`fallback_from=<原未装slug>`。
  2. **T7**：无论重算成功与否，`confidence = min(confidence, 0.45)`（与 `router_meta_phrase` 的 `min(confidence,0.45)`（`:1500`）同口径）。
  3. 无已装备选 → `selected_expert=None`、`no_expert=True`、`domain_not_installed=true`、confidence 封顶 0.45。
- **验收判据**：未装 winner → confidence≤0.45；有已装备选 → fallback 重算；无 → no_expert。
- **TDD 要求**：T-6.1 先行。
- **风险与回退**：封顶遗漏 → 0.45 硬上限兜底；回退 = 移除重算与封顶。

#### T-3.3 `routing_warning` 文案

- **对应规格**：§3.3.1（warning 文案）/§3.3.2（与既有 warning 共存）
- **改动文件**：
  - `zcode_expert_system.py`：`warnings` 拼装处（`:1540-1590`）追加。
- **改动类型**：修改
- **依赖**：T-3.1/T-3.2
- **实现要点**：
  1. `domain_not_installed=true` → 追加：`领域「<categories.json[slug].name>」未安装（domain_not_installed）：已按已装领域重算/阻断。建议运行 node scripts/install.js 补装该领域，或用 build_dispatch_for_expert 指定已装专家。`
  2. `<...name>` 从 `categories.json` 动态取（§1.1.3），禁止硬编码。
  3. 无已装备选 → 追加「低置信兜底：confidence 已封顶 0.45，不得直接派发」。
  4. 与 `semantic_selection_required`/`no_expert`/`is_low_confidence`/`score_tied`（`:1553-1589`）并存追加，不替换。
- **验收判据**：warning 含真实中文名+建议安装；既有 warning 不丢。
- **TDD 要求**：T-6.1 先行。
- **风险与回退**：文案漂移 → 动态取名；回退 = 移除追加。

#### T-3.4 `build_dispatch_for_expert` 未装专家抛 ValueError（T8）

- **对应规格**：§3.4.1（未装阻断）/§3.4.2（建议名单只列已装）
- **改动文件**：
  - `zcode_expert_system.py`：`build_dispatch_for_expert`（`:1220-1246`）。
- **改动类型**：修改
- **依赖**：T-1.1
- **实现要点**：
  1. 专家存在但 `category` ∉ `installed_domains()` → 抛 `ValueError`：`专家「<name>」所属领域「<category>」未安装（domain_not_installed）：不得派发。请先安装该领域（node scripts/install.js），或改用已装领域专家。`
  2. 「最接近的是」（`:1240-1243` 的 `difflib.get_close_matches`）改为只在已装专家集里找近似。
- **验收判据**：未装专家 → ValueError；建议名单只含已装。
- **TDD 要求**：T-6.1 的 `test_build_dispatch_uninstalled_raises` 先行。
- **风险与回退**：误抛已装专家 → installed_domains 判定兜底；回退 = 移除新分支。

#### T-3.5 主控精判文案改写（prepend:79/SKILL.md/AGENTS.md）

- **对应规格**：§3.5.1（三处同步）/§3.5.2（低置信表增行）
- **改动文件**：
  - `hooks/prepend-global-rules-reminder.mjs`：`REMINDER` 数组【语义精判】行（`:79`，`:78-90`）。
  - `SKILL.md`：`:33-51`（语义精判）+ `:45-52`（低置信度处置表）。
  - `AGENTS.md`：`:27-28`（【语义精判】段）。
- **改动类型**：修改
- **依赖**：T-3.1
- **实现要点**：三处同步增补（措辞一致）：
  ```
  【领域未安装硬阻断】zcode_expert_system 返回 domain_not_installed=true 时，该领域未安装：
  confidence 已封顶 0.45，禁止直接派发；须先安装该领域或改用已装领域专家（build_dispatch_for_expert 对未装专家抛 ValueError）。
  ```
  低置信表增行 `domain_not_installed=true | 领域未装 | 阻断，先安装或改派已装专家`。
- **验收判据**：三处文案一致；低置信表增行。
- **TDD 要求**：—（文案任务，无单测；由 T-6.3 评测集间接覆盖）。
- **风险与回退**：三处漂移 → 措辞逐字一致；回退 = 还原三处。

#### T-3.6 guard 白名单收窄 + 审计 domain_not_installed（M5）

- **对应规格**：§3.6.1（白名单收窄）/§3.6.2（M5 审计）/§3.6.3（fail-open 回退）
- **改动文件**：
  - `hooks/guard-dispatch.mjs`：`loadWhitelist()`（`:325-343`）减未装领域 manager+expert_ids；`decide()`（`:830-866`）新增 `reasonCode:'domain_not_installed'`（区别于 `:864` 的 `unregistered_subagent`）。
- **改动类型**：修改
- **依赖**：T-1.2
- **实现要点**：
  1. `loadWhitelist`：全集（`experts.json` 全专家 + `categories.json` 全 manager）减「未装领域 manager+expert_ids」；未装判定用 `loadAllInstalledDomains()`（缺失=全量，不减）。
  2. `decide`：agent ∉ `whitelist.names` 且属于某未装领域 → `reasonCode='domain_not_installed'`、`reason='领域「<name>」未安装，拒绝派发 <agent>。请先安装该领域。'`；`recordDecision`（`:1693-1706`）的 `reason_code` 自动透传（`:1702` 已存在）。
  3. **fail-open**：`installed-domains.js` 不可 require 或注册表全损坏 → `loadWhitelist` 回退全集（不减）+ 记 `sync_warning`（不阻断，§1.2.3）。
- **验收判据**：未装专家 deny+reason_code=domain_not_installed；已装 allow；注册表缺失全集放行。
- **TDD 要求**：T-6.4/T-6.5 先行。
- **风险与回退**：收窄过度误 deny 已装 → 已装回归用例兜底；回退 = `loadWhitelist` 返回全集。

### §4 工作流适配

#### T-4.1 `workflow.json` 新增 `workflow_domains.applies_to`（6 域）

- **对应规格**：§4.1.1（新增配置块）/§4.1.2（单一声明源）
- **改动文件**：
  - `config/workflow.json`：顶层新增 `workflow_domains` 块（放在 `version`（`:3`）之后、`components` 之前）。
- **改动类型**：修改
- **依赖**：—
- **实现要点**：
  ```json
  "workflow_domains": {
    "$comment": "工作流适用域唯一声明源（P1=A）。6 域适配九阶段；其余 26 域走只读 analyst 主门。",
    "applies_to": ["frontend-client","backend-architecture","data-testing","engineering-quality","design-creative","game-dev"],
    "default_when_registry_missing": "all",
    "cross_domain_rule": "best_category_then_override"
  }
  ```
  `applies_to` 只声明一次；`zcode_dev_workflow.py`/`workflow_check.py`/`openspec_engine.py`/`prepend-global-rules-reminder.mjs` 均从此读取。
- **验收判据**：`applies_to` 恰 6 域；其余消费方无手写 6 域列表。
- **TDD 要求**：—（配置任务）。
- **风险与回退**：多处手写漂移 → 单一声明源；回退 = 移除块。

#### T-4.2 `build_dispatch_plan.workflow_applicable` + triage 输出

- **对应规格**：§4.2.1（plan 字段）/§4.2.2（triage 输出）
- **改动文件**：
  - `zcode_dev_workflow.py`：`build_dispatch_plan`（`:1634`）返回 dict 新增 `workflow_applicable: bool`；`triage` 命令（`:2178-2245`）文本输出追加「工作流适配：是/否」行；`--json` 加字段。
- **改动类型**：修改
- **依赖**：T-4.1/T-3.1
- **实现要点**：
  1. `workflow_applicable = (winner ∈ applies_to) and (注册表缺失 or 该域已装)`。
  2. triage 文本在「领域专家」行后追加 `  工作流适配：是|否（<category> ∈/∉ 6 适配域）`。
- **验收判据**：6 域任务 `workflow_applicable==True`；非 6 域 `False`；triage 输出含该行。
- **TDD 要求**：T-6.3 先行。
- **风险与回退**：判定耦合注册表 → 注册表缺失=全量兼容；回退 = 移除字段与输出行。

#### T-4.3 非工作流域行为（T10/M6）

- **对应规格**：§4.3.1（stages/trim 置空）/§4.3.2（T10 不产锚点）/§4.3.3（不派 reviewer）/§4.3.4（保留项）/§4.3.5（M6 context 写入）
- **改动文件**：
  - `zcode_dev_workflow.py`：`build_dispatch_plan` 内 `workflow_applicable=false` 分支。
- **改动类型**：修改
- **依赖**：T-4.2
- **实现要点**：
  1. `plan["stages"]=[]`、`plan["trim"]={}`、`plan["note"]` 追加「非工作流域（<category>）：走只读 analyst 主门，不进九阶段」。
  2. **T10**：`plan["ledger"]` 不产 `plan_id`（置 null 或省略 marker），不写 `dispatch.json` 锚点。
  3. `plan["dispatches"]` 不含 reviewer 行，不含 `reviewer_independence` 强制；只保留 analyst（readonly）或 implementer。
  4. **保留项**：域路由（`_route_domain`，`:1395`）、语义精判 blocking（`:1735-1755`）、低置信阻断（`:1745-1790`）、守卫白名单（§3.6）、readonly analyst 白名单主门（`:1780-1810`）照常。
  5. **M6**：非工作流域 readonly **仍写 context**（`persist=True`，`build_context`（`zcode_expert_system.py:1364`）默认）；仅 readonly 规模才 `persist=False`（`:1682` 不变）。
- **验收判据**：非工作流域 stages/trim 空；无 plan_id/dispatch.json；无 reviewer；readonly 仍写 context。
- **TDD 要求**：T-6.3 先行。
- **风险与回退**：保留项被误伤 → 明确保留清单；回退 = 移除分支。

#### T-4.4 跨域最优类 + 主控覆写

- **对应规格**：§4.4.1（最优类）/§4.4.2（主控覆写）
- **改动文件**：
  - `zcode_dev_workflow.py`：`build_dispatch_plan` 跨域判定。
- **改动类型**：修改
- **依赖**：T-4.2
- **实现要点**：
  1. 跨域任务（`alternatives` 含多个领域）按 winner（最高 confidence）判 `workflow_applicable`；winner 未装则按 §3.2.1 重算后 winner 判。
  2. 主控语义精判改判后（`build_dispatch_for_expert` 指定专家），以改判后专家 category 重算——主控覆写优先于 Python winner。
- **验收判据**：跨域按 winner 判；主控覆写优先。
- **TDD 要求**：T-6.3 先行。
- **风险与回退**：覆写丢失 → 主控覆写优先；回退 = 移除覆写重算。

#### T-4.5 `workflow_check --workflow-domain`（M8）+ `openspec_engine` 适配（M7）+ T9

- **对应规格**：§4.5.1（T9）/§4.5.2（M8）/§4.5.3（M7）
- **改动文件**：
  - `scripts/workflow_check.py`：`main()` argparse（`:3135-3160`）新增 `--workflow-domain <slug>`；`run()`（`:2860`）判 applies_to。
  - `scripts/openspec_engine.py`：`cmd_status`（`:116`）/`cmd_validate_change`（`:248`）读 `workflow_domains.applies_to`。
- **改动类型**：修改
- **依赖**：T-4.1
- **实现要点**：
  1. **M8**：传入 `--workflow-domain` → ∉ applies_to 则所有阶段检查 SKIP（`rep.add(..., SKIP, '非工作流域，九阶段不适用')`），rc=0；不传 → 从账本/plan 读 `workflow_applicable`；非法 slug → `return 2`（对齐 `--scale` 非法 `:3166-3172`）。
  2. **M7**：非工作流域 change 的 S2/S8 产物不强制（status 报 `skipped: 非工作流域`），S0 域路由仍必做。
  3. **T9**：`vendor/skills/*`（含 `zes-*`）、`commands/wf/*`、`references/stage-*.md` 全量部署（§2.4.6），不因「只装 6 域」裁剪；非工作流域不主动触发九阶段。
- **验收判据**：`--workflow-domain` 非 6 域全 SKIP rc=0；openspec 非工作流域 S2/S8 skipped；工作流组件全量部署。
- **TDD 要求**：T-6.3 先行。
- **风险与回退**：SKIP 误判 → applies_to 单一声明源；回退 = 移除参数与分支。

#### T-4.6 `conflict_rulings` W11/W12（T11）

- **对应规格**：§4.6.1（W11）/§4.6.2（W12）
- **改动文件**：
  - `config/workflow.json`：`conflict_rulings`（`:822-833`，现 W1-W10）新增 W11/W12。
- **改动类型**：修改
- **依赖**：T-4.1
- **实现要点**：
  ```json
  "W11": "工作流只对 6 适配域（workflow_domains.applies_to）生效；非工作流域（26 域）走只读 analyst 主门，不产九阶段锚点/不派 reviewer。'已安装' ≠ '适配'：注册表全量兼容时 applies_to 仍只 6 域。",
  "W12": "未安装领域硬阻断（策略乙）：domain_not_installed=true → confidence 封顶 0.45，禁止 business-support 兜底；build_dispatch_for_expert 对未装专家抛 ValueError；守卫白名单减去未装领域 agent（reason_code=domain_not_installed）。"
  ```
- **验收判据**：W11/W12 存在。
- **TDD 要求**：—（配置任务）。
- **风险与回退**：条文漂移 → 逐字一致；回退 = 移除。

#### T-4.7 readonly 不降级 general-purpose 文案

- **对应规格**：§4.7.1
- **改动文件**：
  - `zcode_dev_workflow.py`：非工作流域 readonly 的 plan/note。
- **改动类型**：修改
- **依赖**：T-4.3
- **实现要点**：新增一句「非工作流域（<category>）结论必须派 analyst（领域专家），不得因不进九阶段而降级 general-purpose」；延续 `config/workflow.json` 的 `domain_routing.degrade_policy.note` 与 `:1780-1810` 文案。
- **验收判据**：plan/note 含该声明。
- **TDD 要求**：—（文案任务）。
- **风险与回退**：降级风险 → 显式声明；回退 = 移除。

### §5 文案/版本/打包

#### T-5.1 硬编码数字动态化（T12）

- **对应规格**：§5.1.1（`skill_entry.py`）/§5.1.2（`install.js`）/§5.1.3（`prepend` DOMAIN_LINE）
- **改动文件**：
  - `skill_entry.py`：`get_skill_info()`（`:111-165`）——`"version":"3.3.1"`（`:117`）读 `package.json`；`"manager_count":32`（`:154`）→ `len({v.manager for v in categories.values()})`；`"expert_count":331`（`:155`）→ `sum(v.expert_count ...)`；`"categories":[...32项...]`（`:141-156`）→ `list(categories.keys())`。
  - `scripts/install.js`：`deployClaudeCode` 363（`:1159-1160`）→ `selectedAgentFiles.size`；文件头注释（`:14-17`）改「运行时按 categories.json + agents/ 实际计数」；`buildPluginManifest` 描述（`:311`、`:318`）动态拼接。
  - `hooks/prepend-global-rules-reminder.mjs`：`DOMAIN_LINE`（`:59-67`，由 `loadDomainNames`（`:35-57`）驱动）「32 领域」→ `${names.length} 领域`。
- **改动类型**：修改
- **依赖**：—
- **实现要点**：全部运行时动态计数，禁止硬编码 331/32/363。
- **验收判据**：`skill_entry.py`/`install.js` 无硬编码 331/32/363；`DOMAIN_LINE` 动态。
- **TDD 要求**：T-6.1 先行（或 `test_skill_entry.py` 扩展）。
- **风险与回退**：动态读取失败 → 回退默认值 + WARN；回退 = 还原硬编码（但 T12 验收要求动态化）。

#### T-5.2 README/SKILL.md 文案（M1）

- **对应规格**：§5.2.1（失真点）/§5.2.2（新增章节）
- **改动文件**：
  - `README.md`：`:8`、`:13`、`:26`、`:42`、`:54`、`:63`、`:88`、`:221`、`:310`。
  - `README_CN.md`：`:8`、`:13` 等对应行。
  - `SKILL.md`：`:4`、`:7`、`:30`。
  - `docs/workflow-fusion-design.md`：`:24`、`:30`。
- **改动类型**：修改
- **依赖**：—
- **实现要点**：
  1. 失真点改「默认全量 331/32，可按领域分开安装（6 域适配工作流）」。
  2. `README.md`/`README_CN.md` 增「按领域安装」一节：第二层领域菜单、`--domains` 内部参数、`installed-domains.json` 注册表、未装领域硬阻断、6 域工作流适配。
- **验收判据**：文案含「按领域安装」；无 331/32 失真。
- **TDD 要求**：—（文案任务）。
- **风险与回退**：文案遗漏 → 逐行核对；回退 = 还原。

#### T-5.3 版本号 13 处 bump（M2）

- **对应规格**：§5.3.1（bump 清单）/§5.3.2（一致性测试）
- **改动文件**（`3.3.1` → `3.4.0`，13 处）：
  1. `package.json:3`
  2. `package-lock.json:3`
  3. `package-lock.json:9`
  4. `.claude-plugin/marketplace.json:11`
  5. `.claude-plugin/plugin.json:4`
  6. `.zcode-plugin/plugin.json:8`
  7. `config/workflow.json:3`
  8. `config/experts.json:2`
  9. `SKILL.md:4`
  10. `SKILL.md:7`
  11. `skill_entry.py:117`（T12 后动态，但发布时仍需对齐）
  12. `hooks/guard-dispatch.mjs:91`（`GUARD_VERSION`）
  13. `README.md:1`/`:488`、`README_CN.md:1`/`:468`
- **改动类型**：修改
- **依赖**：T-5.1
- **实现要点**：13 处同步 bump；`tests/test_p4_consistency.py` 增「版本号全仓一致」断言。
- **验收判据**：13 处=3.4.0；一致性测试绿。
- **TDD 要求**：T-6.4 先行（一致性断言）。
- **风险与回退**：漏 bump → 一致性测试兜底；回退 = 还原版本号。

#### T-5.4 npm `files` 含新脚本（M3）

- **对应规格**：§5.4.1
- **改动文件**：
  - `package.json`：`files`（`:25-46`）已含 `scripts/*.js`（`:30`）glob 自动覆盖 `installed-domains.js`，无需改 files；新增 `tests/test_p12_npm_require_chain.py` 风格 require 链测试（或扩展现有 `test_p12_npm_require_chain.py`）。
- **改动类型**：修改（测试）
- **依赖**：T-1.2
- **实现要点**：`install.js` require `installed-domains.js`、`guard-dispatch.mjs` require 之，打包后不得 `MODULE_NOT_FOUND`（延续 `tests/test_p12_npm_require_chain.py:1-20` 事故回归守卫）。
- **验收判据**：`npm pack --dry-run` 含 `scripts/installed-domains.js`；require 链测试绿。
- **TDD 要求**：本任务即测试任务。
- **风险与回退**：打包漏文件 → require 链测试兜底；回退 = 显式加 files 项。

### §6 测试

#### T-6.1 `tests/test_installed_domains.py`

- **对应规格**：§6.1.1（夹具安全闸）/§6.1.2（8 用例）（M4）
- **改动文件**：
  - `tests/test_installed_domains.py`：**新增**（T-1.4 已建骨架含一致性用例，本任务补全）。
- **改动类型**：新增
- **依赖**：T-1.1/T-1.2/T-1.3
- **实现要点**：
  1. **夹具安全闸**（仿 `tests/test_p5_install_safety.py:1-40`）：`USERPROFILE`/`HOME` 重定向到 `tmp_path`，断言 `os.path.expanduser('~')` 落在 `tmp_path` 下，否则整批 skip。
  2. 8 用例：`test_registry_roundtrip`/`test_registry_missing_is_full`/`test_registry_corrupt_is_full`/`test_detect_host_zcode_signals`/`test_detect_host_claude`/`test_detect_host_qoder`/`test_domain_not_installed_blocks`/`test_build_dispatch_uninstalled_raises`。
- **验收判据**：8 用例+一致性用例全绿；夹具 skip 保护生效。
- **TDD 要求**：本任务即测试任务（先于 T-1.1/T-1.2/T-1.3 落地为红）。
- **风险与回退**：误触真实 `~/.zcode` → 安全闸 skip；回退 = 删除文件。

#### T-6.2 扩展 p5/qoder 安装用例

- **对应规格**：§6.2.1（p5 子集）/§6.2.2（qoder 子集）/§6.2.3（跨宿主升级）（M4）
- **改动文件**：
  - `tests/test_p5_install_safety.py`：新增 `test_install_subset_domains`、`test_upgrade_full_to_subset`。
  - `tests/test_qoder_install.py`：新增 `test_qoder_install_subset`。
- **改动类型**：修改
- **依赖**：T-2.x 全部
- **实现要点**：
  1. `test_install_subset_domains`：`install(['zcode'], ['frontend-client'])` → `~/.zcode/agents/` 只含 9 agent；`deployed-agents.json` 每项带 `domain`；`installed-domains.json` domains==['frontend-client']。
  2. `test_qoder_install_subset`：只部署选中；`agent_profiles` 只含选中行（mock sqlite）。
  3. `test_upgrade_full_to_subset`：全量→子集清 26 域；双清单同步。
- **验收判据**：三用例绿。
- **TDD 要求**：先于 T-2.x 落地为红。
- **风险与回退**：mock sqlite 失真 → 真机回归兜底；回退 = 删除用例。

#### T-6.3 只装 6 域评测集（T13）

- **对应规格**：§6.3.1（未装领域）/§6.3.2（工作流域正向）（T13）
- **改动文件**：
  - `tests/test_installed_domains_eval.py`：**新增**（或 `tests/eval/installed_domains.jsonl`）。
- **改动类型**：新增
- **依赖**：T-3.x/T-4.x
- **实现要点**：
  1. ≥30 条「未装领域任务」（覆盖 26 非工作流域 + 6 工作流域中未选几个）→ 100% `domain_not_installed==True`、100% `confidence<=0.45`、0 条 `selected_expert` 落未装领域。
  2. ≥10 条「已装 6 域任务」→ `workflow_applicable==True`、不阻断。
- **验收判据**：评测集全绿。
- **TDD 要求**：先于 T-3.x/T-4.x 落地为红。
- **风险与回退**：评测集偏差 → 真机回归兜底；回退 = 删除。

#### T-6.4 `tests/test_hooks.py` 四闸门适配

- **对应规格**：§6.4.1（四闸门）（M4）
- **改动文件**：
  - `tests/test_hooks.py`：whitelist 闸门用例适配。
- **改动类型**：修改
- **依赖**：T-3.6
- **实现要点**：whitelist 闸门：未装专家→deny+reason_code=domain_not_installed；已装→allow；注册表缺失→全集放行（fail-open）。
- **验收判据**：三态绿。
- **TDD 要求**：先于 T-3.6 落地为红。
- **风险与回退**：闸门误判 → 三态用例兜底；回退 = 还原。

#### T-6.5 guard 白名单收窄 deny 用例

- **对应规格**：§6.5.1
- **改动文件**：
  - `tests/test_dispatch_guard_hook.py`：新增 deny/allow 用例。
- **改动类型**：修改
- **依赖**：T-3.6
- **实现要点**：注册表只装 `frontend-client`，派发 `expert-engineering-database-optimizer`（data-database 未装）→ deny+reason_code=domain_not_installed；派发 `expert-engineering-frontend-developer`（已装）→ allow。
- **验收判据**：deny/allow 两用例绿。
- **TDD 要求**：先于 T-3.6 落地为红。
- **风险与回退**：误 deny → allow 回归兜底；回退 = 删除用例。

---

## 3. 执行顺序与依赖图

### 3.1 拓扑排序（波次）

> 同一波次内任务可并行（无相互依赖）；跨波次须串行。TDD 要求「先写测试」的任务，其测试任务须在同波次或更早波次完成红态。

**波次 0（基础设施，无依赖，可并行）**
- T-1.1（Python 注册表读写）
- T-1.2（Node 注册表模块）
- T-2.1（target-menu Qoder 项）
- T-4.1（workflow.json workflow_domains）
- T-5.1（硬编码动态化）
- T-6.1（test_installed_domains.py 骨架，红态）

**波次 1（宿主识别 + 菜单，依赖波次 0）**
- T-1.3（detect_host，依赖 T-1.1）
- T-1.4（一致性单测，依赖 T-1.1/T-1.2/T-1.3）
- T-2.2（selectDomains，依赖 T-1.1）
- T-3.1（domain_not_installed，依赖 T-1.1）
- T-4.2（workflow_applicable，依赖 T-4.1/T-3.1）
- T-5.2（文案，无依赖可提前）
- T-5.3（版本 bump，依赖 T-5.1）
- T-5.4（npm require 链，依赖 T-1.2）

**波次 2（安装器过滤，依赖波次 1）**
- T-2.3（--domains，依赖 T-2.2）
- T-2.4（ZCode 双侧过滤，依赖 T-1.1）
- T-2.5（Claude 过滤，依赖 T-1.1）
- T-2.6（Qoder 过滤+P4，依赖 T-1.1）
- T-3.2（installed_fallback，依赖 T-3.1）
- T-3.4（build_dispatch ValueError，依赖 T-1.1）
- T-3.5（主控文案，依赖 T-3.1）
- T-3.6（guard 收窄，依赖 T-1.2）
- T-4.3（非工作流域行为，依赖 T-4.2）
- T-4.6（W11/W12，依赖 T-4.1）
- T-6.4（test_hooks 四闸门，依赖 T-3.6，红态）

**波次 3（双清单 + 卸载 + 升级，依赖波次 2）**
- T-2.7（幂等基准+domain+双清单，依赖 T-2.4/T-2.5/T-2.6）
- T-2.8（uninstall 两层，依赖 T-2.2/T-2.7）
- T-2.9（preflight 动态，依赖 T-2.4）
- T-2.10（跨宿主升级，依赖 T-2.7）
- T-3.3（routing_warning，依赖 T-3.1/T-3.2）
- T-4.4（跨域最优类，依赖 T-4.2）
- T-4.5（workflow_check/openspec，依赖 T-4.1）
- T-4.7（readonly 不降级，依赖 T-4.3）
- T-6.5（guard deny 用例，依赖 T-3.6，红态）

**波次 4（评测 + 集成，依赖波次 3）**
- T-6.2（p5/qoder 安装用例，依赖 T-2.x 全部）
- T-6.3（只装 6 域评测集，依赖 T-3.x/T-4.x）

### 3.2 关键路径

```
T-1.1 → T-1.3 → T-1.4（一致性单测）
T-1.1 → T-2.2 → T-2.3 → T-2.7 → T-2.8 / T-2.10
T-1.1 → T-2.4 → T-2.7
T-1.1 → T-3.1 → T-3.2 → T-3.3
T-1.2 → T-3.6 → T-6.4 / T-6.5
T-4.1 → T-4.2 → T-4.3 → T-4.7
T-3.x + T-4.x → T-6.3（评测集，最终验收）
```

**关键路径（最长链）**：`T-1.1 → T-2.2 → T-2.3 → T-2.7 → T-2.10 → T-6.2 → T-6.3`（注册表→菜单→幂等→升级→安装用例→评测集）。此链任一环阻塞则整体交付阻塞。

### 3.3 可并行任务组

- **组 A（注册表/宿主）**：T-1.1、T-1.2、T-1.3、T-1.4、T-6.1
- **组 B（安装器菜单）**：T-2.1、T-2.2、T-2.3
- **组 C（安装器过滤）**：T-2.4、T-2.5、T-2.6、T-2.9
- **组 D（路由/精判）**：T-3.1、T-3.2、T-3.3、T-3.4、T-3.5
- **组 E（守卫）**：T-3.6、T-6.4、T-6.5
- **组 F（工作流）**：T-4.1、T-4.2、T-4.3、T-4.4、T-4.5、T-4.6、T-4.7
- **组 G（文案/版本/打包）**：T-5.1、T-5.2、T-5.3、T-5.4
- **组 H（双清单/卸载/升级）**：T-2.7、T-2.8、T-2.10
- **组 I（评测）**：T-6.2、T-6.3

---

## 4. 风险与回退

> 逐任务回退脚本要点。回退原则：每个任务改动须可独立撤销，不依赖后续任务；回退后系统恢复旧行为（全量安装、无未装阻断）。

| 任务 | 风险 | 回退脚本要点 |
|---|---|---|
| T-1.1 | lru_cache 跨宿主串读 | 删除 `installed_domains`/`write_installed_domains`，`installed_domains` 调用方回退全量 32 |
| T-1.2 | 与 guard 信号表双副本漂移 | 删除 `scripts/installed-domains.js`，guard `loadWhitelist` 回退全集 |
| T-1.3 | 误改 `_qualified_subagent_type` 回归 | 删除 `detect_host()`，`installed_domains` 回退 `CLAUDE_PLUGIN_ROOT` 旧判据 |
| T-1.4 | 解析 .mjs 文本脆弱 | 删除一致性用例（skip 不阻断） |
| T-2.1 | Qoder 默认勾选 | 还原 `target-menu.js:53` 为 `o.detected` |
| T-2.2 | raw-mode 按键冲突 | 删除 `selectDomains` |
| T-2.3 | `--domains` 误用 | 还原 `install` 签名与 `main` 调用 |
| T-2.4 | 过滤遗漏幽灵可派发 | 移除 filter 与 continue，恢复全量 |
| T-2.5 | copyDir 误删 | 还原 `deployClaudeCode` 的 copyDir |
| T-2.6 | Qoder 依赖技能目录 agents 副本 | `--keep-skill-agents` 启用（默认跳过→改为嵌入） |
| T-2.7 | 双清单不一致 | `deployed-agents.json` 还原字符串数组，移除 `installed-domains.json` 写入 |
| T-2.8 | 误删未选领域 | 还原单层卸载 |
| T-2.9 | 校验遗漏半毁 | 还原硬编码（临时，T12 验收前） |
| T-2.10 | 误删 commands/skills | 跳过 stale 清理（保留幽灵不误删） |
| T-3.1 | 分类层误改 | 移除 `domain_not_installed`/`not_installed_category` 字段 |
| T-3.2 | 封顶遗漏 | 移除重算与 `min(conf,0.45)` |
| T-3.3 | 文案漂移 | 移除 warning 追加 |
| T-3.4 | 误抛已装专家 | 移除未装分支 |
| T-3.5 | 三处漂移 | 还原三处文案 |
| T-3.6 | 收窄过度误 deny | `loadWhitelist` 返回全集 |
| T-4.1 | 多处手写漂移 | 移除 `workflow_domains` 块 |
| T-4.2 | 判定耦合注册表 | 移除 `workflow_applicable` 字段与输出行 |
| T-4.3 | 保留项误伤 | 移除 `workflow_applicable=false` 分支 |
| T-4.4 | 覆写丢失 | 移除覆写重算 |
| T-4.5 | SKIP 误判 | 移除 `--workflow-domain` 与 openspec 分支 |
| T-4.6 | 条文漂移 | 移除 W11/W12 |
| T-4.7 | 降级风险 | 移除声明 |
| T-5.1 | 动态读取失败 | 回退默认值 + WARN |
| T-5.2 | 文案遗漏 | 还原 |
| T-5.3 | 漏 bump | 一致性测试兜底；还原版本号 |
| T-5.4 | 打包漏文件 | 显式加 files 项 |
| T-6.x | 误触真实目录 | 安全闸 skip；删除用例 |

**全局回退**：本变更未合并前，`git checkout -- .` 即可恢复；合并后回退 = `git revert <merge-commit>`（单 commit  squash 合并时）。安装器回退须重跑 `node scripts/install.js` 全量安装恢复 32 域。

---

## 5. 验收矩阵

> 逐条对应规格 §7 验收标准。每项标注覆盖任务与验证方式。

| 编号 | 验收标准 | 覆盖任务 | 验证方式 |
|---|---|---|---|
| P1 | `workflow_domains.applies_to` 恰 6 域；非 6 域 `workflow_applicable=false` | T-4.1/T-4.2 | 单测 + triage 输出 |
| P2 | 老用户升级预勾选注册表项、可增减；stale 只删「注册表∪本次选择」之外 | T-2.2/T-2.5/T-2.7 | T-6.2 用例 |
| P3 | 未装领域 `domain_not_installed=true` 且 `confidence<=0.45`，无 business-support 兜底 | T-3.1/T-3.2 | T-6.1/T-6.3 |
| P4 | 技能目录 copyDir 跳过 `agents/`；`--keep-skill-agents` 逃生开关 | T-2.6 | T-6.2 + 真机 |
| T1 | `selectDomains` 支持 `a` 全选/反选、0 项 Enter 提示 | T-2.2 | 交互手测 + T-6.2 |
| T2 | 注册表落 `<hostHome>/expert-system/installed-domains.json` | T-1.1/T-1.2 | T-6.1 |
| T3 | 非 TTY 全选 + `--domains` 内部参数 | T-2.3 | T-6.2 |
| T4 | 部署 `categories.json` 仍 32 类 | T-2.9 | preflight 校验 |
| T5 | 幂等基准=注册表∪本次选择 | T-2.7 | T-6.2 |
| T6 | `detect_host()` 对齐 Node `HOST_ENV_SIGNALS`，zcode 优先 | T-1.3 | T-1.4/T-6.1 |
| T7 | `installed_fallback` 封顶 0.45 | T-3.2 | T-6.1 |
| T8 | 未装专家 `build_dispatch_for_expert` 抛 ValueError | T-3.4 | T-6.1 |
| T9 | 工作流组件全量部署、非工作流域不触发 | T-4.5 | 部署核对 + T-6.3 |
| T10 | 非工作流域不产 plan_id/不写 dispatch.json/不派 reviewer | T-4.3 | T-6.3 |
| T11 | `conflict_rulings` 含 W11/W12 | T-4.6 | 配置核对 |
| T12 | `skill_entry.py`/`install.js` 无硬编码 331/32/363 | T-5.1 | grep + 单测 |
| T13 | 「只装 6 域」评测集全绿 | T-6.3 | pytest |
| D-1 | `detect_host()` 单测：ZCODE_*+CLAUDE_* 并存→zcode | T-1.3/T-1.4 | T-6.1 |
| D-2 | `deployed-agents.json` 每项带 `domain`；双清单 `set(domain)==set(domains)` | T-2.7 | T-6.2 |
| M1 | README/SKILL/docs 文案含「按领域安装」且无 331/32 失真 | T-5.2 | 文案核对 |
| M2 | 13 处版本号同步 bump + 一致性测试 | T-5.3 | T-6.4 |
| M3 | `installed-domains.js` 进 npm 包 + require 链测试 | T-5.4 | `npm pack --dry-run` |
| M4 | `test_installed_domains.py` 等夹具存在且绿 | T-6.1/T-6.2 | pytest |
| M5 | guard 审计 `reason_code=domain_not_installed` | T-3.6 | T-6.4/T-6.5 |
| M6 | 非工作流域 readonly 仍写 context（persist=True） | T-4.3 | 单测 |
| M7 | `openspec_engine` 非工作流域 S2/S8 报 skipped | T-4.5 | 单测 |
| M8 | `workflow_check --workflow-domain` 非 6 域全 SKIP | T-4.5 | 单测 |
| M9 | 跨宿主升级清 26 域 agent、双清单同步 | T-2.10 | T-6.2 |
| M10 | Qoder `agent_profiles` 只含选中领域 | T-2.6 | T-6.2 |
| M11 | ZCode 插件缓存 + 用户级 agents 双侧过滤 | T-2.4 | T-6.2 |
| M12 | `target-menu.js` 含 Qoder 项 + `defaultChecked` 支持 | T-2.1 | 单测 |
| 全局 | `pytest tests/ -q` 全绿；`workflow_check --self-check` 无 drift；`npm pack --dry-run` 含新脚本 | 全部 | CI |

---

## 6. 未查证项与假设

> 需老板知情的未查证项与计划假设。风险等级：高/中/低。

1. **Qoder skills/agents 扫描行为（P4 待查证，风险中）**：规格 §8 风险 1 的「Qoder Desktop 是否从技能目录内 `agents/` 副本扫描子代理」已由 **P4 定稿**解决——Qoder CN 0.6.1 实测安全，`copyDir` 跳过 `agents/` 不影响派发。**假设**：其他 Qoder 版本（国际版等）行为一致；若后续版本回归，用 `--keep-skill-agents` 逃生开关。**缓解**：T-2.6 已留开关。
2. **ZCode 是否注入 `CLAUDE_PLUGIN_ROOT`（D-1 实测，风险高→已降级）**：**D-1 定稿**为「假警报」——实测 ZCode 会话未注入 `CLAUDE_PLUGIN_ROOT`（仅 `CLAUDE_PROJECT_DIR` 等），当前 `_qualified_subagent_type` 不会误判。**假设**：该实测结论覆盖所有 ZCode 版本；若未来 ZCode 注入 `CLAUDE_PLUGIN_ROOT`，`detect_host()`（T-1.3）已对齐 Node 信号表，注册表读写不受影响（但 `_qualified_subagent_type` 旧契约仍可能误判——属派发名格式问题，非本变更范围）。**缓解**：T-1.4 一致性单测锁信号表。
3. **`installed-domains.js` 与 `guard-dispatch.mjs` 宿主信号表双副本漂移（风险低）**：§1.4.1 允许两处同源副本。**假设**：T-1.4 一致性单测能捕获漂移；若解析 .mjs 文本失败则 skip（不阻断）。**缓解**：未来可抽取共享常量（本变更不强制）。
4. **注册表并发写（风险低）**：多宿主同时安装（罕见）可能竞争 `installed-domains.json`。**假设**：安装是一次性交互，tmp+rename 原子写足够；无文件锁。**缓解**：若需并发安全，后续加文件锁（本变更不做）。
5. **老用户 `--domains` 误用（风险低）**：内部参数不对外文档化。**假设**：用户不会手动传错 slug；已有 `process.exit(1)` 校验（§2.3.2）。**缓解**：错误提示清晰。
6. **`legacyHostLabel` 边界（S3 一致性单待定稿）**：**假设**：`legacyHostLabel`（`hooks/guard-dispatch.mjs:158-162`）仅在 `unknown` 时作审计标签、不参与挂载/模式/审计目录判定；Python 侧不引入 legacy 标签。T-1.4 锁定该边界。
7. **行号漂移假设**：本计划所有 file:line 以当前仓库（2026-12-02）实测为准；S5 实施时若行号漂移，以符号名（函数名/常量名）定位为准，行号仅辅助。
8. **TDD 红态假设**：§6 测试任务先于对应实现任务落地为红（pytest 失败），实现任务转绿；若 S5 实施顺序调整，须保证「先写测试」不被跳过（AGENTS.md 研发工作流 TDD 不可跳）。