# zcode-expert-system 按领域分开安装 × 路由/语义精判 × 工作流适配 规格 v1

> **实施状态：v3.3.2 已实施（commit 1d635bd，2026-12-02）**。本文档为 S2 规格规划产物，
> 已按 v3.3.2 落地：两层多选菜单（宿主 → 32 领域）、`installed-domains.json` 注册表、
> 未装领域硬阻断（策略乙：`domain_not_installed` + `installed_fallback` 封顶 0.45 +
> `routing_warning` 中文名 + `build_dispatch_for_expert` 未装专家 `ValueError` + 守卫白名单
> 收窄 + 审计 `reason_code=domain_not_installed`）、`workflow_domains.applies_to` 仅 6 域
> 适配（W11/W12）、版本 3.3.2（13 处同步）、硬编码数字动态化。本文档保留原始规格内容作为
> 设计依据；实施细节以代码与 `workflow.json`/`config/*` 为准。
>
> **宿主范围注记（2026-12-04，v3.4.0 起）**：项目已收窄为**仅适配 ZCode**。本文中涉及 Claude Code /
> Qoder 的规格条目与裁决（如 P4=A）描述的是 v3.3.2 实施当时的范围；相应适配代码与部署入口其后已移除。
> 正文保留原貌作为设计依据，现状以 `README_CN.md` 与源码为准。
>
> 阶段：S2 规格规划（OpenSpec 规格）。本文件是本变更的**唯一新增规格文件**，S3 计划必须逐条引用本文档的规格编号（如 `§2.4-Z双写`）落任务。
> 项目：`E:/zcode-expert-system - qcoder`（npm 包 `zcode-expert-system@3.3.1`，见 `package.json:3`）。
> 硬约束：本阶段**只允许新增本文件**，不得修改任何现有文件；本文档所有结论均以现有代码事实（`文件:行号`）为依据，不臆造系统行为。

---

## 0. 范围与裁决基线

### 0.1 本变更目标

把「331 专家 / 32 领域一次性全量安装」改造为「**按领域分开安装**」，并让**域路由 / 语义精判 / 守卫白名单 / 九阶段工作流**四条链路都感知「某领域是否已安装」：未安装领域硬阻断（策略乙），工作流只在 6 个适配域生效，其余 26 域走只读 analyst 主门而不进九阶段。

### 0.2 老板已批准的裁决（P1–P4，不得更改）

| 编号 | 裁决 | 内容 |
|---|---|---|
| **P1=A** | 工作流适用域 = 6 域 | `frontend-client` 前端与客户端 / `backend-architecture` 后端与架构 / `data-testing` 数据与测试 / `engineering-quality` 工程效能与质量 / `design-creative` 设计与创意 / `game-dev` 游戏开发。其余 26 域不适配工作流（走只读 analyst 主门，见 §4.3）。 |
| **P2=A** | 老用户升级默认行为 | 读注册表预勾选、可增减（增量安装），不做「静默全量覆盖」。 |
| **P3=A** | 未安装领域处置 | 硬阻断（策略乙：`domain_not_installed` + `confidence≤0.45`），不得用 `business-support` 兜底。 |
| **P4=A** | Qoder skills/agents 副本 | `copyDir` 跳过 `agents/` 子目录（技能目录内不嵌 agents 副本）；**待查证 Qoder 扫描行为后定稿**（见 §8）。 |

### 0.3 复核阶段已裁定的 13 项技术项（T1–T13）

| 编号 | 内容 | 落点章节 |
|---|---|---|
| T1 | 领域菜单 raw-mode 多选 + `a` 全选/反选 + 0 项 Enter 提示 | §2.2 |
| T2 | 注册表 `~/.host/expert-system/installed-domains.json` | §1.2 |
| T3 | 非 TTY 回退全选 + 内部 `--domains` 参数 | §2.3 |
| T4 | `categories.json` 部署不裁剪（仍全量 32 类） | §2.7 |
| T5 | 集合幂等基准 = 注册表 ∪ 本次选择 | §2.5 |
| T6 | Python 宿主识别升级对齐 Node 侧 `HOST_ENV_SIGNALS`（修 D-1） | §1.3 |
| T7 | `installed_fallback` 直接封顶 `confidence=0.45` | §3.2 |
| T8 | `build_dispatch_for_expert` 未安装专家抛 `ValueError` | §3.4 |
| T9 | 工作流组件全量部署不主动触发 | §4.5 |
| T10 | 非工作流域不产锚点/不派 reviewer（readonly 走 analyst 白名单主门） | §4.3 |
| T11 | `conflict_rulings` 新增 W11/W12 | §4.6 |
| T12 | `skill_entry.py` / `install.js` 硬编码数字动态化 | §5.1 |
| T13 | 新增 `installed_domains` 评测集 | §6.3 |

### 0.4 复核发现的 2 个阻塞缺陷（D-1 / D-2）

- **D-1**：Python 侧宿主识别仅用 `CLAUDE_PLUGIN_ROOT`（`zcode_expert_system.py:1294-1302`，判定点在 `:1300`；`zcode_dev_workflow.py:238-256`，判定点在 `:254`）。ZCode 会话可能同时注入 `CLAUDE_*` 变量（Node 侧注释已实证：`hooks/guard-dispatch.mjs:133-140` 记载「ZCode 会话会同时注入 `CLAUDE_PROJECT_DIR` 等 CLAUDE_* 变量」），导致 Python 误判 claude-code → 读错注册表（读 `~/.claude` 而非 `~/.zcode`）。修复见 §1.3。
- **D-2**：`deployed-agents.json`（agent 级，`scripts/install.js:1717-1722` 写入 `{version, agents:[...]}`；`:2016` 卸载读取）与新增 `installed-domains.json`（领域级）**双清单同步契约缺失**。修复见 §2.5。

### 0.5 复核发现的 12 项遗漏（M1–M12）

| 编号 | 内容 | 落点章节 |
|---|---|---|
| M1 | docs/README/SKILL.md 文案（331/32 失真） | §5.2 |
| M2 | 版本号 7+ 处 bump 清单 | §5.3 |
| M3 | npm `files` 字段含新脚本 | §5.4 |
| M4 | tests 夹具（`test_installed_domains.py` 等） | §6.1/§6.2 |
| M5 | guard 审计记录「领域未安装」拒绝原因 | §3.6 |
| M6 | context-manager 非工作流域 readonly 是否写 context | §4.3 |
| M7 | `openspec_engine` 工作流适用域判定 | §4.5 |
| M8 | `workflow_check --workflow-domain` 参数 | §4.5 |
| M9 | 跨宿主升级路径（老全量→新部分领域旧文件清理） | §2.8 |
| M10 | Qoder sqlite `agent_profiles` 按领域同步 | §2.4 |
| M11 | ZCode 双写双侧过滤（插件缓存 `agents/` + 用户级 `~/.zcode/agents/`） | §2.4 |
| M12 | `target-menu.js` 补 Qoder 项 | §2.1 |

### 0.6 术语

- **注册表（registry）**：`installed-domains.json`，记录「本宿主已安装哪些领域 slug」。
- **已安装领域**：注册表中列出的 slug 集合；注册表缺失 = 全量兼容（视为 32 域全装，见 §1.2）。
- **工作流适用域**：P1=A 的 6 域；其余 26 域为「非工作流域」。
- **策略乙**：未安装领域不猜测、不兜底，直接 `domain_not_installed` 阻断。

---

## 1. 领域元数据与注册表

### 1.1 领域清单来源（唯一声明源）

**规格 1.1.1**：领域元数据唯一来源 = `config/categories.json`。该文件为**对象**（非数组），键为领域 slug，值含 `name`（中文名）/`description`/`manager`（总经理 agent 名）/`expert_count`/`expert_ids[]`（专家 id 数组）。实测 32 键，例：`frontend-client` → `name=前端与客户端`、`manager=manager-frontend-client`、`expert_count=8`、`expert_ids` 8 项（`config/categories.json:2-18`）。

**规格 1.1.2**：6 个 P1=A 工作流域的元数据（供菜单 label/hint、注册表、工作流判定共用）：

| slug | name | manager | expert_count |
|---|---|---|---|
| `frontend-client` | 前端与客户端 | `manager-frontend-client` | 8 |
| `backend-architecture` | 后端与架构 | `manager-backend-architecture` | 18 |
| `data-testing` | 数据与测试 | `manager-data-testing` | 15 |
| `engineering-quality` | 工程效能与质量 | `manager-engineering-quality` | 10 |
| `design-creative` | 设计与创意 | `manager-design-creative` | 14 |
| `game-dev` | 游戏开发 | `manager-game-dev` | 21 |

**规格 1.1.3**：任何消费方（Python `zcode_expert_system`、Node `install.js`/`guard-dispatch.mjs`、hook `prepend-global-rules-reminder.mjs`）**禁止再手写领域清单副本**。现有 `hooks/prepend-global-rules-reminder.mjs:35-57`（`loadDomainNames`）已从 `categories.json` 动态读取 `name`，本变更保持并扩展该模式；`skill_entry.py:141-156` 的 `categories` 硬编码 32 项列表（T12）改为运行时从 `categories.json` 读取（见 §5.1）。

### 1.2 `installed-domains.json` 格式 / 路径 / 按宿主分开 / 缺失=全量兼容 / lru_cache+invalidate

**规格 1.2.1（格式）**：注册表 JSON 结构：

```json
{
  "version": "3.3.1",
  "host": "zcode",
  "domains": ["frontend-client", "backend-architecture"],
  "updated_at": "2026-12-02T10:00:00.000Z"
}
```

- `version`：写入时的插件版本（取自 `package.json:3`，T12 动态化后不再硬编码）。
- `host`：宿主 id ∈ `zcode|claude-code|qoder`（与 `hooks/guard-dispatch.mjs:121` 的 `HOST_IDS` 同词表）。
- `domains`：**已安装领域 slug 数组**，元素必须是 `config/categories.json` 的合法键。

**规格 1.2.2（路径，按宿主分开）**：注册表落 `<hostHome>/expert-system/installed-domains.json`，`<hostHome>` 解析规则与守卫 `guardDirOfHost`（`hooks/guard-dispatch.mjs:222-229`）同源：

- `zcode` → `~/.zcode/expert-system/installed-domains.json`
- `claude-code` → `~/.claude/expert-system/installed-domains.json`
- `qoder` → `~/.qoder/expert-system/installed-domains.json`（国内版 `~/.qoder-cn/...`，与 `hostHomes`（`hooks/guard-dispatch.mjs:142-146`）一致，取实际存在的那个）

> 说明：守卫密钥/模式默认值落 `<hostHome>/expert-system/guard/`（`hooks/guard-dispatch.mjs:222-229`），注册表落其**兄弟目录** `expert-system/`（非 `guard/` 子目录），避免与密钥混放。

**规格 1.2.3（缺失=全量兼容）**：注册表文件**不存在 / 不可读 / JSON 损坏**时，视为「全量安装」——`installed_domains()` 返回 `categories.json` 全部 32 键。理由：老用户升级（P2=A 之前的历史全量安装）无注册表，必须向后兼容，不得因缺文件而全量阻断。

**规格 1.2.4（lru_cache + invalidate）**：Python 侧 `installed_domains()` 用 `functools.lru_cache(maxsize=1)` 缓存「宿主→已装集合」；安装/卸载写注册表后调用 `installed_domains.cache_clear()` 失效。缓存键必须含宿主 id（D-1 修复后宿主解析为纯函数，见 §1.3），避免跨宿主串读。Node 侧无 lru，但 `loadInstalledDomains()` 每次读盘（安装器是一次性进程，无缓存必要）。

### 1.3 Python 宿主识别升级（D-1 修复：新函数对齐 Node `HOST_ENV_SIGNALS`，不动 `_qualified_subagent_type` 旧契约）

**规格 1.3.1（新增纯函数 `detect_host()`）**：在 `zcode_expert_system.py` 新增模块级函数 `detect_host()`，返回 `str` ∈ `zcode|claude-code|qoder|unknown`，**判定顺序与信号表逐字对齐** Node 侧 `HOST_ENV_SIGNALS`（`hooks/guard-dispatch.mjs:133-140`）：

1. 显式信号（按序，先命中先返回）：
   - `ZCODE_PLUGIN_ROOT` / `ZCODE_HOME` / `ZCODE_SESSION_ID` / `ZCODE_RUNTIME_ENV` / `ZCODE_APP_VERSION` → `zcode`
   - `QODER_HOME` / `QODER_PRODUCT_ID` → `qoder`
   - `CLAUDE_PLUGIN_ROOT` / `CLAUDE_PROJECT_DIR` → `claude-code`
2. 无显式信号 → 目录证据推断，顺序 `zcode > claude-code > qoder`（对齐 `HOST_INFER_ORDER`（`hooks/guard-dispatch.mjs:141`））：`~/.zcode/expert-system/guard` 或 `~/.zcode` 存在 → `zcode`；否则 `~/.claude...` → `claude-code`；否则 `~/.qoder`/`~/.qoder-cn` → `qoder`。
3. 都无 → `unknown`。

**规格 1.3.2（关键：zcode 优先于 claude-code）**：必须保证 `ZCODE_*` 信号优先于 `CLAUDE_*`。现状缺陷正是「ZCode 会话注入 `CLAUDE_PROJECT_DIR` 但 `ZCODE_*` 未设」被误判 claude-code（`hooks/guard-dispatch.mjs:133-140` 注释实证）。新函数把 zcode 信号排在最前，杜绝该误判。

**规格 1.3.3（不改 `_qualified_subagent_type` 旧契约）**：`_qualified_subagent_type`（`zcode_expert_system.py:1294-1302`）与 `zcode_dev_workflow.py:238-256` 的既有行为**保持不变**——它决定 `subagent_type` 是否加 `zcode-expert-system:` 前缀，属派发名格式，与「读哪个注册表」是两件事。D-1 只新增 `detect_host()` 供注册表读写使用，**不得**把 `_qualified_subagent_type` 改成调用 `detect_host()`（避免回归 `tests/test_p13_host_signal_priority.py` 锁定的旧契约）。`detect_host()` 的宿主信号优先级须有独立单测（§6.1）。

**规格 1.3.4（Python 侧注册表读写函数）**：新增 `installed_domains()`（读，带 lru_cache，见 §1.2.4）与 `write_installed_domains(domains, host=None)`（写，`host=None` 时调 `detect_host()`；写后 `cache_clear()`）。二者被 `route_task`/`build_dispatch_for_expert` 消费（§3）。

### 1.4 Node 侧 `installed-domains.js` 新模块（读写 + 宿主解析纯函数，被 `install.js`/`guard` 共用）

**规格 1.4.1（新文件）**：新增 `scripts/installed-domains.js`（CommonJS），导出：

- `detectHost()`：宿主解析纯函数，**逻辑与 `hooks/guard-dispatch.mjs:133-216` 的 `explicitHost`/`detectHost`/`hostIdentity` 同源**（信号表 `HOST_ENV_SIGNALS` 逐字复制或抽取为共享常量；若抽取共享常量则 `guard-dispatch.mjs` 改为 require 之，但本变更**不强制**重构 guard，允许两处同源副本 + 一致性单测锁定）。
- `registryPath(host)`：按 §1.2.2 返回注册表绝对路径。
- `readInstalledDomains(host)`：读注册表，缺失/损坏 → 返回 `null`（调用方按全量兼容处理，§1.2.3）。
- `writeInstalledDomains(host, domains, version)`：原子写（tmp + rename），写 `{version, host, domains, updated_at}`。
- `loadAllInstalledDomains()`：聚合三宿主注册表，供 `guard-dispatch.mjs` 白名单收窄（§3.6）与 `install.js` 跨宿主升级（§2.8）使用。

**规格 1.4.2（被 guard 共用）**：`hooks/guard-dispatch.mjs` 的 `loadWhitelist()`（`hooks/guard-dispatch.mjs:325-343`）改为：先读 `experts.json`+`categories.json` 得全集，再调 `installed-domains.js` 的 `loadAllInstalledDomains()` 减去未装领域的 `manager`+`expert_ids`（§3.6）。若 `installed-domains.js` 不可 require（部署缺文件），`loadWhitelist` 回退到「全集」（fail-open 到全量，与 §1.2.3 一致），但记 WARN。

**规格 1.4.3（npm 打包）**：`scripts/installed-domains.js` 必须进 `package.json` 的 `files`（`scripts/*.js` 已 glob 覆盖，见 `package.json:30`，但须有 §6.4 的 require 链测试锁定，M3）。

---

## 2. 安装器改造

### 2.1 第一层宿主菜单（复用 `install.js:1210-1304`，`target-menu.js` 补 Qoder 项 M12）

**规格 2.1.1（复用现有宿主菜单）**：第一层「选宿主」继续用 `scripts/install.js` 的 `selectTargets(options, opts)`（`scripts/install.js:1210-1304`，raw-mode 多选、非 TTY 回退、`detected` 标注）。`detectTargets`（`scripts/install.js:1170-1205` 附近）已含 zcode/claude-code/qoder 三项，qoder `defaultChecked:false`（`scripts/install.js:1197`）。本变更不改宿主菜单语义。

**规格 2.1.2（M12：`target-menu.js` 补 Qoder 项）**：`scripts/target-menu.js` 的 `detectTargets`（`scripts/target-menu.js:24-38`）当前**只返回 zcode + claude-code 两项**，被 `scripts/install-claude-code.js:67` require 使用。须补第三项：

```js
{
  id: 'qoder',
  label: 'Qoder',
  hint: '~/.qoder | ~/.qoder-cn',
  detected: fs.existsSync(path.join(homeDir, '.qoder'))
         || fs.existsSync(path.join(homeDir, '.qoder-cn')),
  defaultChecked: false,   // 与 install.js 宿主菜单口径一致：Qoder 须显式勾选
}
```

`selectTargets`（`scripts/target-menu.js:44-125`）须同步支持 `defaultChecked`（当前 `:53` 只按 `detected` 预勾选，须改为 `o.defaultChecked !== false && o.detected`，与 `scripts/install.js:1226-1229` 对齐），否则 Qoder 会被默认勾选，违背「Qoder 须显式选择」。

### 2.2 第二层领域菜单（raw-mode 多选，label=`categories.json` name，hint=manager+expert_count，`a` 全选/反选，0 项 Enter 提示）

**规格 2.2.1（新函数 `selectDomains(options, opts)`）**：在 `scripts/install.js` 新增 `selectDomains`，复用 `selectTargets` 的 raw-mode 渲染骨架（`scripts/install.js:1210-1304`），差异点：

- `options` 由 `config/categories.json` 生成：每项 `{ id: slug, label: name, hint: manager + ' · ' + expert_count + ' 专家', defaultChecked }`。
- **T1 交互**：↑/↓ 移动、Space 切换、**`a` 全选/反选**（已全选→全不选；否则全选）、Enter 确认、Ctrl+C 取消。`a` 键处理加在 `onData`（`scripts/install.js:1270-1295` 附近）的按键分支。
- **0 项 Enter 提示**：Enter 时若 `chosen.length === 0`，打印 `❌ 至少需要选择一个领域。` 并 `process.exit(1)`（对齐 `scripts/install.js:1258-1262` 的宿主菜单 0 项处理）。

**规格 2.2.2（默认勾选，P2=A）**：老用户升级（注册表存在）→ `defaultChecked = 注册表中该 slug 是否存在`（增量预勾选）；新用户（无注册表）→ `defaultChecked = false`（全部不勾，强制显式选择；或按老板后续裁决，当前规格取「全不勾」以显式化）。非 TTY 见 §2.3。

**规格 2.2.3（菜单顺序）**：按 `categories.json` 键序（`Object.keys` 顺序，`config/categories.json:2` 起），6 个工作流域不置顶（保持配置原序，避免与 §4 工作流判定耦合）。

### 2.3 非 TTY 回退全选 + 内部 `--domains` 参数（T3）

**规格 2.3.1（非 TTY 回退全选）**：`selectDomains` 在 `!process.stdin.isTTY || !process.stdout.isTTY` 时（对齐 `scripts/install.js:1218-1222`），打印 `（非交互终端，默认全选 32 领域）` 并返回全部 32 slug。理由：CI/管道场景保持历史全量行为，不卡住。

**规格 2.3.2（内部 `--domains` 参数）**：`scripts/install.js` 新增内部参数解析 `--domains=slug1,slug2`（或 `--domains slug1,slug2`），解析逻辑仿 `parseTargetsArg`（`scripts/install.js:2170-2194`）：

- 校验每个 slug ∈ `categories.json` 键集，非法即 `log('❌ 未知领域：...')` + `process.exit(1)`。
- 空列表 → `process.exit(1)`。
- 该参数**不对外文档化**（与 `--targets` 的 Qoder 口径一致，`scripts/install.js:1197-1199` 注释），仅供 `install.js` 内部委托 / 测试 / 跨宿主升级（§2.8）调用。
- 优先级：`--domains` 显式 > 交互菜单 > 非 TTY 全选。

**规格 2.3.3（install 签名扩展）**：`install(targets, domains)`（现 `scripts/install.js:1366`）第二参 `domains` 为 `null` 时走菜单/回退；非 null 时直接用。`main()`（`scripts/install.js:2240`）末尾 `install(targets)` 改为 `install(targets, parsedDomains)`。

### 2.4 按领域过滤部署：ZCode 双写双侧过滤（M11）、Claude 市场目录过滤、Qoder agents+sqlite 同步过滤（M10）+ skills/agents 副本过滤（P4）

**规格 2.4.1（过滤基准集合）**：定义 `selectedSet = new Set(domains)`（本次要装的 slug 集）；`selectedAgentFiles` = 对每个 slug，取 `categories.json[slug].manager`（`manager-<slug>.md`）+ 每个 `expert_ids` 加 `.md` 后缀。部署时**只复制/写入 `selectedAgentFiles`**，其余 agent 不部署。

**规格 2.4.2（M11：ZCode 双写双侧过滤）**：ZCode 侧 agents 写两处，均按 `selectedAgentFiles` 过滤：

- **插件缓存** `<pluginRoot>/agents/`（`scripts/install.js:1455-1475`）：`mdFiles` 改为 `mdFiles.filter(f => selectedSet 包含 f 所属领域)`；数量校验（`:1466-1471`）改为「写入数 === 过滤后源数」，不再硬比 363。
- **用户级** `~/.zcode/agents/`（`scripts/install.js:1651-1735` 的「3. 32 个总经理子智能体」段）：`for (const file of fs.readdirSync(agentsSrc))` 循环加 `if (!selectedAgentFiles.has(file)) continue;`；`deployedAgentNames` 只含选中项。

**规格 2.4.3（Claude 市场目录过滤）**：`deployClaudeCode`（`scripts/install.js:1021`）的 `copyDir(agents) → claudePluginRoot/agents`（`scripts/install.js:1083-1085`）改为逐文件复制 `selectedAgentFiles`（或 `copyDir` 后删除未选文件）；数量校验（`scripts/install.js:1159-1160` 硬编码 363）改为「=== selectedAgentFiles.size」。

**规格 2.4.4（M10：Qoder agents + sqlite 同步过滤）**：`scripts/install-qoder.js`：

- `sourceAgentFiles()`（`scripts/install-qoder.js:923-933`）增加 `selectedSet` 过滤参数，只返回选中领域的 agent 文件。
- `installAgents()`（`scripts/install-qoder.js:774-808`）只部署 `selectedAgentFiles`。
- `syncAgentRecords()`（`scripts/install-qoder.js:881-921`）的 `files` 只传选中 agent，`agent_profiles`（sqlite）只归档/恢复选中行——**未装领域的 agent 不进 Qoder 界面**。
- `removeStaleAgents()`（`scripts/install-qoder.js:974-991`）以「注册表 ∪ 本次选择」为保留集（T5，§2.5），删除「上次装了、这次没选」的领域 agent。

**规格 2.4.5（P4：skills/agents 副本过滤）**：`copyDir`（`scripts/install.js:238-255`）在复制技能目录（`copyDir(PROJECT_ROOT, skillDest)`，`scripts/install.js:1443`）时，`opts.skip` 增加 `'agents'`，使技能目录内**不嵌 agents 子树副本**（P4=A）。Qoder 侧 `copyDir(PROJECT_ROOT, SKILL_DIR)`（`scripts/install-qoder.js:659`）同样跳过 `agents/`。**待查证 Qoder 是否依赖技能目录内 agents 副本扫描**（§8 风险项），查证前本规格按「跳过」实现并留 `--keep-skill-agents` 逃生开关（默认跳过）。

**规格 2.4.6（vendor 技能/commands/hooks 不受领域过滤）**：`vendor/skills/*`（`scripts/install.js:1490-1520`）、`commands/wf/*`（`scripts/install.js:1540-1650`）、`hooks/*`（`scripts/install.js:1560-1580`）**全量部署**，不按领域裁剪——它们是工作流/守卫基础设施，与领域无关。`categories.json` 仍全量 32 类（T4，§2.7）。

### 2.5 集合幂等基准改为注册表 ∪ 本次选择（T5）+ `deployed-agents.json` 加 `domain` 字段与双清单同步契约（D-2）

**规格 2.5.1（T5 幂等基准）**：陈旧清理（`scripts/install.js:1700-1712` 的 `stale = previousAgents.filter(n => !currentSet.has(n))`）的 `currentSet` 改为「**注册表 ∪ 本次选择**」的 agent 文件集，而非仅本次选择。即：本次没选但注册表里已装的领域 agent **不删**（增量安装语义，P2=A）；只有「注册表没有 且 本次没选」的才删。`previousAgents` 仍从 `deployed-agents.json` 读（`scripts/install.js:1659-1668`）。

**规格 2.5.2（D-2：`deployed-agents.json` 加 `domain` 字段）**：`deployed-agents.json` 由 `{version, agents:[...]}`（`scripts/install.js:1717-1722`）升级为：

```json
{
  "version": "3.3.1",
  "agents": [
    { "file": "manager-frontend-client.md", "domain": "frontend-client" },
    { "file": "expert-engineering-frontend-developer.md", "domain": "frontend-client" }
  ]
}
```

- 兼容读：卸载（`scripts/install.js:2016-2060`）与陈旧清理（`:1659`）须同时兼容**旧格式**（`agents` 为字符串数组）与**新格式**（对象数组）——`typeof item === 'string' ? item : item.file`。
- `domain` 由 `EXPERT_CATEGORY`（`scripts/install.js:214-236`，从 `config/experts.json` 建 expert→category 映射）查得；manager 的 domain = slug（`manager-<slug>.md` → slug）。

**规格 2.5.3（D-2：双清单同步契约）**：安装成功后**同时**写两份清单，且必须一致：

1. `deployed-agents.json`（agent 级，带 `domain`）——`scripts/install.js:1717`。
2. `installed-domains.json`（领域级，§1.2.1）——`scripts/installed-domains.js` 的 `writeInstalledDomains`。

契约：`set(每个 agent.domain) === set(installed-domains.domains)`（每个已装领域至少有一个 agent，且每个 agent 的 domain 都在已装集合内）。写序：先写 `deployed-agents.json` 再写 `installed-domains.json`；第二步失败则回滚第一步（或记 `sync_warning` 并在 verifyDeployment 报 FAIL）。卸载按 `domain` 过滤重建两份清单（§2.6）。

### 2.6 uninstall 两层菜单（宿主→已安装领域）+ 只删所选领域 + 双清单同步

**规格 2.6.1（两层菜单）**：`main()` 卸载分支（`scripts/install.js:2240-2270`）改为两层：

1. 第一层宿主菜单：复用 `selectTargets(..., {action:'从哪些工具卸载', precheckAllDetected:true, ...})`（`scripts/install.js:2243-2250`）。
2. 第二层领域菜单：对每个已选宿主，读其 `installed-domains.json`（缺失=全量 32），调 `selectDomains` 预勾选已装领域（`defaultChecked = 注册表含该 slug`），`a` 全选/反选，0 项 Enter 提示。

**规格 2.6.2（只删所选领域）**：卸载 agent 循环（`scripts/install.js:2026-2052`）只删 `selectedSet` 对应 agent；`deployed-agents.json` 重建为「保留项」（注册表 ∪ 本次选择 的补集，即未选领域），`installed-domains.json` 重建为「剩余已装领域」。两份清单同步（§2.5.3 契约）。

**规格 2.6.3（非 TTY / `--domains` 卸载）**：非 TTY 卸载无 `--domains` → 回退「全选已装领域」（等价全卸载）；`--domains` 指定则只卸这些领域。

### 2.7 preflight / verifyDeployment 适配（`categories.json` 仍全量 32 类 T4；agents 数量校验改为按领域动态）

**规格 2.7.1（T4：`categories.json` 不裁剪）**：`checkCategoriesProfile`（`scripts/install.js:555-585`）的「必须 32 类」校验（`scripts/install.js:569-570`）**保持不变**——部署的 `categories.json` 仍是全量 32 类。领域裁剪只作用于 `agents/` 文件，不作用于 `config/`。

**规格 2.7.2（agents 数量校验动态化）**：`verifyDeployment`（`scripts/install.js:588-613`）与 `preflight`（`scripts/install.js:615-695`，含 `agents/` 非空校验 `:674-678`）中任何「应为 363 / 应为 32」硬编码（`scripts/install.js:1159-1160`、`:594` Qoder 侧）改为「应为本次 `selectedAgentFiles.size`」。`preflight` 增加「`--domains` 每个 slug 必须存在于 `categories.json`」前置校验（在任何 `rmSync` 之前，延续 `tests/test_p5_install_safety.py:1-40` 的「先校验后删除」安全闸）。

**规格 2.7.3（Qoder preflight）**：`scripts/install-qoder.js:570-626` 的 `preflight`（含 `managers=32` 校验 `:594`）同样改为按 `selectedSet` 动态；`verifyDeployment`（`:551`）不变（只校验运行时组件在位）。

### 2.8 跨宿主升级路径（M9：老全量→新部分领域，旧领域 agents/commands/skills 清理）

**规格 2.8.1（场景）**：老用户（v3.3.1 全量 32 域）升级到本版本，首次安装选「仅 6 域」。须清理「老全量装了、新选择没选」的 26 域 agent 文件，避免幽灵可派发。

**规格 2.8.2（清理依据）**：以「注册表（缺失=全量 32）∪ 本次选择」为保留集（T5），`stale = 全量32 − 保留集` 的 agent 文件从 `~/.zcode/agents/`、插件缓存 `agents/`、Claude `agents/`、Qoder `agents/` 删除（各宿主独立，按 §2.4 的过滤逻辑镜像）。`deployed-agents.json`/`installed-domains.json` 同步重建。

**规格 2.8.3（commands/skills 不清理）**：`commands/wf/*`、`vendor/skills/*`、`skills/zcode-expert-system` **不随领域裁剪**（§2.4.6），跨宿主升级只清 agent。`deployed-commands.json`/`deployed-skills.json` 不动。

**规格 2.8.4（dry-run 可见）**：`--dry-run` 下打印将删除的 stale agent 数与领域清单，不实际删除（延续 `scripts/install.js` 的 `DRY_RUN` 契约，`:77`）。

---

## 3. 路由 / 语义精判改造

### 3.1 策略乙增强版：分类不动 `KEYWORD_MAP`；汇总层新增 `domain_not_installed`/`not_installed_category`

**规格 3.1.1（分类层不改）**：`classify_task_with_evidence`（`zcode_expert_system.py:649-794`）的 `KEYWORD_MAP` 与打分逻辑**不动**——分类仍按 32 类全量计算（注册表缺失=全量兼容，§1.2.3；已装子集不影响「任务属于哪类」的判断）。

**规格 3.1.2（汇总层新增标记）**：`zcode_expert_system()`（`zcode_expert_system.py:1430-1600`）在返回 dict 中新增：

- `domain_not_installed: bool`：分类 winner 的 slug ∉ `installed_domains()` 时为 `true`。
- `not_installed_category: str|None`：未安装的 winner slug（`domain_not_installed=true` 时非空）。

**规格 3.1.3（与 `no_expert` 区分）**：`domain_not_installed` 与既有 `no_expert`（`zcode_expert_system.py:1487-1493`，分类置信度>0 但无匹配专家）**互斥语义不同**：前者是「领域存在但未装」，后者是「领域装了但挑不出专家」。二者可同时为 false；`domain_not_installed=true` 时 `confidence` 按 §3.2 封顶。

### 3.2 `installed_fallback` 已装类内重算 + 直接 `confidence=min(confidence,0.45)`（T7）

**规格 3.2.1（已装类内重算）**：当 `domain_not_installed=true`（winner 未装），在 `installed_domains()` 集合内**重新分类**：对 `alternatives`（`classify_task_with_evidence` 返回的备选类，`zcode_expert_system.py:702`）逐个过滤出已装类，若存在已装备选，则 winner 改为「已装备选中得分最高者」，并在 `confidence_detail` 记 `installed_fallback=true`、`fallback_from=<原未装slug>`。

**规格 3.2.2（T7：直接封顶 0.45）**：无论是否重算成功，`domain_not_installed=true` 时最终 `confidence = min(confidence, 0.45)`（硬封顶，与 `router_meta_phrase` 的 `min(confidence,0.45)`（`zcode_expert_system.py:1500`）同口径）。理由：未装领域的分类结论天然低可信，不得 ≥0.5 冒充「证据足够」。

**规格 3.2.3（无已装备选时）**：`installed_domains()` 内无任何与任务相关的已装类 → `selected_expert=None`、`no_expert=True`（复用 `zcode_expert_system.py:1487-1493` 逻辑）、`domain_not_installed=true`、`confidence` 封顶 0.45，并由 §3.3 产 routing_warning。

### 3.3 `routing_warning` 增补文案（真实领域中文名 + 建议安装 + 低置信兜底）

**规格 3.3.1（warning 文案）**：`domain_not_installed=true` 时，`routing_warning`（`zcode_expert_system.py:1540-1590` 的 `warnings` 拼装处）追加一条：

```
领域「<categories.json[slug].name>」未安装（domain_not_installed）：已按已装领域重算/阻断。
建议运行 `node scripts/install.js` 补装该领域，或用 build_dispatch_for_expert 指定已装专家。
```

- `<...name>` 从 `categories.json` 动态取（§1.1.3），禁止硬编码中文名。
- 若 §3.2.3 无已装备选，追加「低置信兜底：confidence 已封顶 0.45，不得直接派发」。

**规格 3.3.2（与既有 warning 共存）**：本 warning 与 `semantic_selection_required`/`no_expert`/`is_low_confidence`/`score_tied`（`zcode_expert_system.py:1553-1589`）的既有 warning **并存追加**，不替换。

### 3.4 `build_dispatch_for_expert` 未安装专家抛 `ValueError`（T8）

**规格 3.4.1（未装专家阻断）**：`build_dispatch_for_expert`（`zcode_expert_system.py:1220-1246`）在「专家名不存在」抛 `ValueError`（`:1238-1245` 既有）基础上，**新增**：专家存在但其 `category` ∉ `installed_domains()` 时，抛 `ValueError`：

```
专家「<name>」所属领域「<category>」未安装（domain_not_installed）：不得派发。
请先安装该领域（node scripts/install.js），或改用已装领域专家。
```

**规格 3.4.2（建议名单只列已装）**：错误信息中的「最接近的是」（`zcode_expert_system.py:1240-1243` 的 `difflib.get_close_matches`）改为**只在已装专家集**里找近似，避免建议一个未装专家。

### 3.5 主控精判规则文案改写（`prepend:79` / `SKILL.md:33-51` / `AGENTS.md:27-28`）

**规格 3.5.1（三处文案同步）**：以下三处「语义精判」规则文案须同步增补「未装领域硬阻断」一句（措辞一致，避免漂移）：

- `hooks/prepend-global-rules-reminder.mjs:79`（`REMINDER` 数组的【语义精判】行，`:78-90`）。
- `SKILL.md:33-51`（「语义精判：主控不可省略的第 4 步」+「低置信度处置」表）。
- `AGENTS.md:27-28`（项目 `AGENTS.md` 的【语义精判】段）。

增补文案（三处相同）：

```
【领域未安装硬阻断】zcode_expert_system 返回 domain_not_installed=true 时，该领域未安装：
confidence 已封顶 0.45，禁止直接派发；须先安装该领域或改用已装领域专家（build_dispatch_for_expert 对未装专家抛 ValueError）。
```

**规格 3.5.2（低置信表增行）**：`SKILL.md` 的低置信度处置表（`SKILL.md:45-52` 附近）增一行 `domain_not_installed=true | 领域未装 | 阻断，先安装或改派已装专家`。

### 3.6 守卫白名单收窄（`loadWhitelist` 减去未装领域 manager+expert_ids）+ 审计记录拒绝原因（M5）

**规格 3.6.1（白名单收窄）**：`hooks/guard-dispatch.mjs` 的 `loadWhitelist()`（`:325-343`）改为：全集（`experts.json` 全专家名 + `categories.json` 全 manager）减去「未装领域的 manager + expert_ids」。未装领域判定用 §1.4 的 `loadAllInstalledDomains()`（注册表缺失=全量，不减）。收窄后 `whitelist.names` 只含已装 agent。

**规格 3.6.2（M5：审计拒绝原因）**：`decide()`（`hooks/guard-dispatch.mjs:830-866`）对「agent 属于未装领域」的 deny，新增 `reasonCode: 'domain_not_installed'`（区别于 `unregistered_subagent`，`:864`）：

- 判定：agent ∉ `whitelist.names` 且 agent 属于某未装领域（用 `categories.json` 反查 manager/expert→domain，再查注册表）→ `reasonCode='domain_not_installed'`，`reason='领域「<name>」未安装，拒绝派发 <agent>。请先安装该领域。'`。
- 审计记录（`recordDecision`，`hooks/guard-dispatch.mjs:1693-1706`）的 `reason_code` 字段自动透传该值（无需改 record 结构，`reason_code: result.reasonCode` 已存在 `:1702`）。

**规格 3.6.3（fail-open 回退）**：`installed-domains.js` 不可 require 或注册表全损坏 → `loadWhitelist` 回退全集（不减），并记 `sync_warning`（不阻断派发，与 §1.2.3 一致）。

---

## 4. 工作流适配（仅 6 域）

### 4.1 `config/workflow.json` 新增 `workflow_domains.applies_to`（6 域）+ `default_when_registry_missing` + `cross_domain_rule`

**规格 4.1.1（新增配置块）**：`config/workflow.json` 顶层新增：

```json
"workflow_domains": {
  "$comment": "工作流适用域唯一声明源（P1=A）。6 域适配九阶段；其余 26 域走只读 analyst 主门。",
  "applies_to": ["frontend-client","backend-architecture","data-testing","engineering-quality","design-creative","game-dev"],
  "default_when_registry_missing": "all",
  "cross_domain_rule": "best_category_then_override"
}
```

- `default_when_registry_missing: "all"`：注册表缺失（§1.2.3 全量兼容）时，工作流适用域判定回退「全部 32 域视为已装」，但 `applies_to` 仍只 6 域——即「已装 ≠ 适配」，工作流只对 6 域生效。
- `cross_domain_rule`：跨域任务按「最优类」判定（§4.4）。

**规格 4.1.2（单一声明源）**：`applies_to` 只在此声明一次；`zcode_dev_workflow.py`、`workflow_check.py`、`openspec_engine.py`、`prepend-global-rules-reminder.mjs` 均从此读取，禁止各自手写 6 域列表（延续 `config/workflow.json:2` 的「唯一声明源」契约）。

### 4.2 `build_dispatch_plan` 新增 `workflow_applicable`；triage 输出追加「工作流适配：是/否」

**规格 4.2.1（plan 字段）**：`build_dispatch_plan`（`zcode_dev_workflow.py:1634`）返回 dict 新增 `workflow_applicable: bool`：域路由 winner（`plan["domain"]["category"]`）∈ `workflow_domains.applies_to` 且（注册表缺失 或 该域已装）时为 `true`。

**规格 4.2.2（triage 输出）**：`triage` 命令（`zcode_dev_workflow.py:2178-2245`）文本输出在「领域专家」行后追加一行：

```
  工作流适配：是|否（<category> ∈/∉ 6 适配域）
```

`--json` 形态在 `res` 中加 `workflow_applicable` 字段。

### 4.3 非工作流域行为：stages/trim 置空、不产 ledger plan_id、不写 dispatch.json 锚点、不派 reviewer、不强制 `reviewer_independence`；保留域路由/语义精判/低置信阻断/守卫白名单/readonly analyst

**规格 4.3.1（stages/trim 置空）**：`workflow_applicable=false` 时，`plan["stages"]=[]`、`plan["trim"]={}`（九阶段不适用），`plan["note"]` 追加「非工作流域（<category>）：走只读 analyst 主门，不进九阶段」。

**规格 4.3.2（T10：不产锚点）**：`workflow_applicable=false` 时，`plan["ledger"]` 不产 `plan_id`（置 `null` 或省略 `marker`），不写 `dispatch.json` 锚点——非工作流域派发不构成审计锚点（与 readonly 低置信阻断「不落盘 dispatch.json」`zcode_dev_workflow.py:1745-1760` 同口径）。

**规格 4.3.3（不派 reviewer / 不强制独立性）**：`workflow_applicable=false` 时，`plan["dispatches"]` 不含 reviewer 行，`plan` 不含 `reviewer_independence` 强制；只保留 analyst（readonly）或 implementer（非只读但仅领域执行，无九阶段审查）。

**规格 4.3.4（保留项）**：以下链路**不受** `workflow_applicable` 影响，照常执行：

- 域路由（`_route_domain`，`zcode_dev_workflow.py:1395`）；
- 语义精判 blocking（`semantic_selection_required`，`zcode_dev_workflow.py:1735-1755`）；
- 低置信阻断（`readonly_low_conf`/`blocked_low_confidence`，`zcode_dev_workflow.py:1745-1790`）；
- 守卫白名单（§3.6，未装专家 deny）；
- readonly 走 analyst 白名单主门（`zcode_dev_workflow.py:1780-1810` 的 analyst 派发）。

**规格 4.3.5（M6：context 写入）**：非工作流域 readonly 任务**仍写 context**（`persist=True`，`build_context`（`zcode_expert_system.py:1364`）默认）——context 是路由审计证据，与「是否进九阶段」无关。仅当任务本身是 readonly 规模时 `persist=False`（既有 `zcode_dev_workflow.py:1682` 逻辑不变）。即 M6 的答案是：**非工作流域 ≠ 不写 context；readonly 规模才不写**。

### 4.4 跨域按最优类判定 + 主控语义精判覆写

**规格 4.4.1（最优类）**：跨域任务（`alternatives` 含多个领域）按 `classify_task_with_evidence` 的 winner（最高 confidence 类）判 `workflow_applicable`；若 winner 未装则按 §3.2.1 已装类内重算后的 winner 判。

**规格 4.4.2（主控覆写）**：主控语义精判改判领域后（`build_dispatch_for_expert` 指定专家），以**改判后专家的 category** 重算 `workflow_applicable`——主控覆写优先于 Python winner。

### 4.5 工作流组件全量部署不主动触发（T9）；`workflow_check --workflow-domain` 参数（M8）；`openspec_engine` 适配（M7）

**规格 4.5.1（T9）**：`vendor/skills/*`（含 `zes-*` 工作流技能）、`commands/wf/*`、`references/stage-*.md` **全量部署**（§2.4.6），不因「只装 6 域」而裁剪；但**非工作流域任务不主动触发**九阶段（§4.3）——部署在位 ≠ 运行时触发。

**规格 4.5.2（M8：`workflow_check --workflow-domain`）**：`scripts/workflow_check.py` 的 `main()` argparse（`:3135-3160`）新增 `--workflow-domain <slug>` 参数：

- 传入时，`run()` 先判 `<slug> ∈ workflow_domains.applies_to`；∉ 则所有阶段检查返回 SKIP（`rep.add(..., SKIP, '非工作流域，九阶段不适用')`），rc=0。
- 不传时，从账本/plan 读 `workflow_applicable`（§4.2）；非工作流域同样全 SKIP。
- 非法 slug → `return 2`（参数错误，对齐 `--scale` 非法处理 `:3166-3172`）。

**规格 4.5.3（M7：`openspec_engine` 适配）**：`scripts/openspec_engine.py` 的 `cmd_status`/`cmd_validate_change`（`:116`/`:248`）在输出/校验时读 `workflow_domains.applies_to`：非工作流域 change 的 S2/S8 产物（proposal/design/tasks/specs）不强制（status 报 `skipped: 非工作流域`），但 S0 域路由仍必做。

### 4.6 `conflict_rulings` W11/W12 条文（T11）

**规格 4.6.1（W11）**：`config/workflow.json` 的 `conflict_rulings`（现 `:W1-W10`）新增：

```json
"W11": "工作流只对 6 适配域（workflow_domains.applies_to）生效；非工作流域（26 域）走只读 analyst 主门，不产九阶段锚点/不派 reviewer。'已安装' ≠ '适配'：注册表全量兼容时 applies_to 仍只 6 域。"
```

**规格 4.6.2（W12）**：

```json
"W12": "未安装领域硬阻断（策略乙）：domain_not_installed=true → confidence 封顶 0.45，禁止 business-support 兜底；build_dispatch_for_expert 对未装专家抛 ValueError；守卫白名单减去未装领域 agent（reason_code=domain_not_installed）。"
```

### 4.7 非工作流域 readonly 不降级 general-purpose 文案约束（D-4）

**规格 4.7.1（文案约束）**：非工作流域 readonly 任务的 plan/note 须显式声明「不得降级 general-purpose」——延续 `config/workflow.json` 的 `domain_routing.degrade_policy.note`（「领域结论禁 general-purpose 产出——降级仅承接机械执行」）与 `zcode_dev_workflow.py:1780-1810` 的 analyst 白名单直派文案。新增一句：「非工作流域（<category>）结论必须派 analyst（领域专家），不得因不进九阶段而降级 general-purpose」。

---

## 5. 文案 / 版本 / 打包

### 5.1 `skill_entry.py` / `install.js` 硬编码数字动态化（T12）

**规格 5.1.1（`skill_entry.py`）**：`get_skill_info()`（`skill_entry.py:111-165`）的硬编码：

- `"version": "3.3.1"`（`:117`）→ 运行时读 `package.json` 的 `version`（或 `zcode_expert_system.__version__`）。
- `"manager_count": 32`（`:154`）→ `len({v.manager for v in categories.values()})`。
- `"expert_count": 331`（`:155`）→ `sum(v.expert_count for v in categories.values())`（或 `len(load_experts())`）。
- `"categories": [...32 项...]`（`:141-156`）→ `list(categories.keys())`。

**规格 5.1.2（`install.js`）**：`scripts/install.js` 的硬编码：

- `deployClaudeCode` 的「应为 363」（`:1159-1160`）→ 按 §2.7.2 动态（`selectedAgentFiles.size`）。
- 文件头注释「32 个总经理 / 331 位专家 / 共 363 个」（`:14-17`）→ 改为「运行时按 `config/categories.json` + `agents/` 实际计数」措辞（注释不影响行为，但避免误导）。
- `buildPluginManifest` 的描述「331 experts in 32 categories」（`:311`、`:318`）→ 动态拼接实际计数。

**规格 5.1.3（`prepend` DOMAIN_LINE）**：`hooks/prepend-global-rules-reminder.mjs:68-76` 的 `DOMAIN_LINE` 已动态读 `categories.json`（`:35-57`），保持；「32 领域」措辞改为「`${names.length}` 领域」动态。

### 5.2 docs / README / SKILL.md 文案同步（M1）

**规格 5.2.1（失真点）**：以下文案把「331 专家 / 32 类」写成**全量固定**，须改为「默认全量 331/32，可按领域分开安装（6 域适配工作流）」：

- `README.md:8`、`:13`、`:26`、`:42`、`:54`、`:63`、`:88`、`:221`、`:310`。
- `README_CN.md:8`、`:13` 等对应行。
- `SKILL.md:4`、`:7`、`:30`（两轴表「32 类 → 331 专家」）。
- `docs/workflow-fusion-design.md:24`、`:30`。

**规格 5.2.2（新增章节）**：`README.md`/`README_CN.md` 增「按领域安装」一节：说明 `node scripts/install.js` 第二层领域菜单、`--domains` 内部参数、`installed-domains.json` 注册表、未装领域硬阻断、6 域工作流适配。

### 5.3 版本号 7+ 处 bump 清单（M2）

**规格 5.3.1（bump 清单）**：本变更发布时，`3.3.1` → `3.4.0`（ minor bump，新功能）须同步以下 **13 处**（≥7）：

| # | 文件:行 | 当前 |
|---|---|---|
| 1 | `package.json:3` | `"version": "3.3.1"` |
| 2 | `package-lock.json:3` | `"version": "3.3.1"` |
| 3 | `package-lock.json:9` | `"version": "3.3.1"` |
| 4 | `.claude-plugin/marketplace.json:11` | `"version": "3.3.1"` |
| 5 | `.claude-plugin/plugin.json:4` | `"version": "3.3.1"` |
| 6 | `.zcode-plugin/plugin.json:8` | `"version": "3.3.1"` |
| 7 | `config/workflow.json:3` | `"version": "3.3.1"` |
| 8 | `config/experts.json:2` | `"version": "3.3.1"` |
| 9 | `SKILL.md:4` | `version: "3.3.1"` |
| 10 | `SKILL.md:7` | `# ZCode Expert System v3.3.1` |
| 11 | `skill_entry.py:117` | `"version": "3.3.1"`（T12 后改为动态，但发布时仍需对齐） |
| 12 | `hooks/guard-dispatch.mjs:91` | `const GUARD_VERSION = '3.3.1'` |
| 13 | `README.md:1`/`:488`、`README_CN.md:1`/`:468` | 标题版本号 |

**规格 5.3.2（一致性测试）**：`tests/test_p4_consistency.py` 增「版本号全仓一致」断言（13 处必须相等），防漏 bump。

### 5.4 npm `files` 字段含新脚本（M3）

**规格 5.4.1（files 覆盖）**：`package.json` 的 `files`（`:25-46`）已含 `scripts/*.js`（`:30`）与 `scripts/*.py`（`:31`），新增 `scripts/installed-domains.js` 被 `scripts/*.js` glob 自动覆盖。**但**须有 `tests/test_p12_npm_require_chain.py` 风格的 require 链测试锁定：`install.js` require `installed-domains.js`、`guard-dispatch.mjs` require 之，打包后不得 `MODULE_NOT_FOUND`（延续 `tests/test_p12_npm_require_chain.py:1-20` 的 v3.3.0 事故回归守卫）。

---

## 6. 测试规格

### 6.1 新增 `tests/test_installed_domains.py`（注册表读写 / 宿主识别 / 未装阻断）

**规格 6.1.1（夹具安全闸）**：仿 `tests/test_p5_install_safety.py:1-40`，用 `USERPROFILE`/`HOME` 重定向到 `tmp_path`，断言 `os.path.expanduser('~')` 落在 `tmp_path` 下，否则整批 skip——绝不接触真实 `~/.zcode`。

**规格 6.1.2（用例）**：
- `test_registry_roundtrip`：`write_installed_domains(['frontend-client'])` → `installed_domains()=={'frontend-client'}`；`cache_clear()` 后重读一致。
- `test_registry_missing_is_full`：无注册表 → `installed_domains()==set(32 键)`（§1.2.3）。
- `test_registry_corrupt_is_full`：写坏 JSON → 全量兼容。
- `test_detect_host_zcode_signals`：`ZCODE_SESSION_ID` 注入 + `CLAUDE_PROJECT_DIR` 注入 → `detect_host()=='zcode'`（D-1 回归，锁 zcode 优先）。
- `test_detect_host_claude`：仅 `CLAUDE_PLUGIN_ROOT` → `claude-code`。
- `test_detect_host_qoder`：仅 `QODER_HOME` → `qoder`。
- `test_domain_not_installed_blocks`：注册表只装 `frontend-client`，`zcode_expert_system('设计一个数据库索引')`（winner=data-database 未装）→ `domain_not_installed==True`、`confidence<=0.45`。
- `test_build_dispatch_uninstalled_raises`：`build_dispatch_for_expert('数据库优化专家', ...)`（未装）→ `ValueError`（T8）。

### 6.2 扩展 `tests/test_p5_install_safety.py` / `tests/test_qoder_install.py` 按领域安装用例

**规格 6.2.1（p5）**：新增 `test_install_subset_domains`：`install(['zcode'], ['frontend-client'])` → `~/.zcode/agents/` 只含 frontend-client 的 9 个 agent（1 manager + 8 expert）；`deployed-agents.json` 每项带 `domain`；`installed-domains.json` domains==['frontend-client']（D-2 契约）。

**规格 6.2.2（qoder）**：新增 `test_qoder_install_subset`：`install-qoder.js` 只部署选中领域 agent；`agent_profiles` 只含选中行（mock sqlite，M10）。

**规格 6.2.3（跨宿主升级 M9）**：`test_upgrade_full_to_subset`：先全量装（无注册表）→ 再 `install(['zcode'], ['frontend-client'])` → 26 域 agent 被清、`deployed-agents.json` 只剩 9 项、`installed-domains.json`==['frontend-client']。

### 6.3 新增「只装 6 域」评测集（T13，未装领域 100% `domain_not_installed`）

**规格 6.3.1（评测集）**：新增 `tests/test_installed_domains_eval.py`（或 `tests/eval/installed_domains.jsonl`），含 ≥30 条「未装领域任务」（覆盖 26 个非工作流域 + 6 工作流域中未选的几个），断言：

- 100% `domain_not_installed==True`；
- 100% `confidence<=0.45`；
- 0 条 `selected_expert` 落在未装领域（§3.2 重算或 None）。

**规格 6.3.2（工作流域正向）**：另含 ≥10 条「已装 6 域任务」，断言 `workflow_applicable==True`、不阻断。

### 6.4 `tests/test_hooks.py` 四道闸门适配

**规格 6.4.1（四闸门）**：`tests/test_hooks.py` 的守卫四道闸门用例（fail-closed / whitelist / anchor / workflow）适配：

- whitelist 闸门：未装专家 → `decision=deny`、`reason_code=domain_not_installed`（M5，§3.6.2）。
- 已装专家 → `allow`（回归，防收窄过度）。
- 注册表缺失 → 全集放行（fail-open，§3.6.3）。

### 6.5 guard 白名单收窄未装专家 deny 用例

**规格 6.5.1（deny 用例）**：`tests/test_dispatch_guard_hook.py` 新增：注册表只装 `frontend-client`，派发 `expert-engineering-database-optimizer`（data-database 未装）→ deny + `reason_code=domain_not_installed`；派发 `expert-engineering-frontend-developer`（已装）→ allow。

---

## 7. 验收标准（逐条对应 P1–P4 / T1–T13 / D-1 / D-2 / M1–M12）

| 编号 | 验收标准（可机械判定） |
|---|---|
| P1 | `config/workflow.json.workflow_domains.applies_to` 恰为 6 域；非 6 域任务 `workflow_applicable=false`（§4.1/§4.2）。 |
| P2 | 老用户（有注册表）升级：菜单预勾选注册表项、可增减；`stale` 清理只删「注册表∪本次选择」之外（§2.2.2/§2.5.1）。 |
| P3 | 未装领域任务 `domain_not_installed=true` 且 `confidence<=0.45`，无 business-support 兜底（§3.1/§3.2）。 |
| P4 | 技能目录 `copyDir` 跳过 `agents/`；Qoder 行为查证后定稿（§2.4.5/§8）。 |
| T1 | `selectDomains` 支持 `a` 全选/反选、0 项 Enter 提示（§2.2.1）。 |
| T2 | 注册表落 `<hostHome>/expert-system/installed-domains.json`（§1.2.2）。 |
| T3 | 非 TTY 全选 + `--domains` 内部参数（§2.3）。 |
| T4 | 部署 `categories.json` 仍 32 类（§2.7.1）。 |
| T5 | 幂等基准=注册表∪本次选择（§2.5.1）。 |
| T6 | `detect_host()` 对齐 Node `HOST_ENV_SIGNALS`，zcode 优先（§1.3）。 |
| T7 | `installed_fallback` 封顶 0.45（§3.2.2）。 |
| T8 | 未装专家 `build_dispatch_for_expert` 抛 ValueError（§3.4）。 |
| T9 | 工作流组件全量部署、非工作流域不触发（§4.5.1/§4.3）。 |
| T10 | 非工作流域不产 plan_id/不写 dispatch.json/不派 reviewer（§4.3.2/§4.3.3）。 |
| T11 | `conflict_rulings` 含 W11/W12（§4.6）。 |
| T12 | `skill_entry.py`/`install.js` 无硬编码 331/32/363（§5.1）。 |
| T13 | 「只装 6 域」评测集全绿（§6.3）。 |
| D-1 | `detect_host()` 单测：ZCODE_* + CLAUDE_* 并存 → zcode（§6.1.2）。 |
| D-2 | `deployed-agents.json` 每项带 `domain`；双清单 `set(domain)==set(domains)`（§2.5.2/§2.5.3）。 |
| M1 | README/SKILL/docs 文案含「按领域安装」且无 331/32 失真（§5.2）。 |
| M2 | 13 处版本号同步 bump + 一致性测试（§5.3）。 |
| M3 | `installed-domains.js` 进 npm 包 + require 链测试（§5.4）。 |
| M4 | `test_installed_domains.py` 等夹具存在且绿（§6.1/§6.2）。 |
| M5 | guard 审计 `reason_code=domain_not_installed`（§3.6.2）。 |
| M6 | 非工作流域 readonly 仍写 context（persist=True）（§4.3.5）。 |
| M7 | `openspec_engine` 非工作流域 S2/S8 报 skipped（§4.5.3）。 |
| M8 | `workflow_check --workflow-domain` 非 6 域全 SKIP（§4.5.2）。 |
| M9 | 跨宿主升级清 26 域 agent、双清单同步（§2.8/§6.2.3）。 |
| M10 | Qoder `agent_profiles` 只含选中领域（§2.4.4/§6.2.2）。 |
| M11 | ZCode 插件缓存 + 用户级 agents 双侧过滤（§2.4.2）。 |
| M12 | `target-menu.js` 含 Qoder 项 + `defaultChecked` 支持（§2.1.2）。 |
| 全局 | `pytest tests/ -q` 全绿；`node scripts/workflow_check.py --self-check` 无 drift；`npm pack --dry-run` 含新脚本。 |

---

## 8. 未查证项与风险（需老板知情）

1. **Qoder skills/agents 扫描行为（P4 待查证）**：Qoder Desktop 是否从「技能目录内 `agents/` 副本」扫描子代理，尚未实测。若依赖该副本，§2.4.5 的「跳过 agents/」会导致 Qoder 派不到专家。**缓解**：实现 `--keep-skill-agents` 逃生开关（默认跳过），并在 Qoder 真机验证后再定稿。风险等级：中（Qoder 用户）。
2. **ZCode 是否注入 `CLAUDE_PLUGIN_ROOT`（D-1 实测）**：Node 侧注释（`hooks/guard-dispatch.mjs:133-140`）已记载「ZCode 会话会同时注入 `CLAUDE_PROJECT_DIR` 等 CLAUDE_* 变量」，但未实测 `CLAUDE_PLUGIN_ROOT` 是否也在 ZCode 会话注入。若注入，D-1 是**真并发误判**（非理论）；若不注入，D-1 是**潜在**风险。**缓解**：`detect_host()` 单测覆盖「ZCODE_* + CLAUDE_* 并存 → zcode」（§6.1.2），无论实测结论如何都修复。风险等级：高（影响注册表读写正确性）。
3. **`installed-domains.js` 与 `guard-dispatch.mjs` 宿主信号表双副本漂移**：§1.4.1 允许两处同源副本（不强制重构 guard）。若未来只改一处，`test_p13_host_signal_priority.py` 类测试须锁定一致性。风险等级：低（有测试兜底）。
4. **注册表并发写**：多宿主同时安装（罕见）可能竞争 `installed-domains.json`。当前规格用 tmp+rename 原子写，但无文件锁。风险等级：低（安装是一次性交互）。
5. **老用户 `--domains` 误用**：内部参数不对外文档化，但用户可能手动传错 slug。已有 `process.exit(1)` 校验（§2.3.2）。风险等级：低。

---

> 本文档为 S2 规格唯一条交付物。S3 计划须以本文档的规格编号（`§x.y-z`）为任务粒度来源，逐条落 Task，并在 `tasks.md` 标注 covers。