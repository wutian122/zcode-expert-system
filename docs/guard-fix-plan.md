# zcode-expert-system v3.2.7 守卫体系修复计划

> **状态：已实施（v3.2.8）**。本计划中的守卫/安装器改造已落地；安装与卸载的
> 口径（默认保留 `guard.key` / `mode.default` / 审计，`--purge` 全清）与 doctor
> 的卸载后判定（`hooks_enabled_true_plugin_missing` / `audit_stale_plugin_missing`）
> 见 `README_CN.md`「卸载清理矩阵」与 `scripts/install*.js`。本文件保留为实施依据。

> 产出：后端架构师（zcode-expert-system:后端架构师，真专家派发，metadata 事实层核验 PASS）
> 分析基线：仓库 `E:\zcode-expert-system - qcoder`（v3.2.7，commit b9bdb57）只读分析 + 宿主运行时反查（`D:\Programs\ZCode\resources\glm\zcode.cjs`，ZCode 4.0.0 CLI bundle）+ 生产环境现场取证（`C:\Users\Administrator\.zcode\`）。本计划只读产出，未修改任何文件。
> 输入：全功能测试总报告（2026-11-28/29，机验 30 条 + 会话线 19 项，两轮独立复核）

## 0. 关键新证据（本次反查宿主 bundle 与现场所得，修复方案的前提）

以下事实全部有出处，是后续每项修复的判定依据：

| # | 事实 | 出处 |
|---|---|---|
| E1 | ZCode 宿主**硬编码**插件钩子加载源为 `<pluginRoot>/hooks/hooks.json`（`OAn=(0,PAn.join)("hooks","hooks.json")`，函数 `listPluginHookSources`）；`plugin.json` 的 `"hooks"` 字段**不被 ZCode 消费** | zcode.cjs；旁证：example-plugin/zcode-guide/browser-use/mimosa 的 plugin.json 均无 hooks 字段，hooks 照样可用 |
| E2 | `hooks/hooks.json`（ZCode 原生格式）语法完全合法：matcher `Agent|Task|Workflow` 走 `matchesHookMatcher` 的管道白名单分支（`split("|").includes(toolName)`）；宿主还有 Agent↔Task 别名映射（`hookMatcherToolNamesForTool`）；Agent/Task/Workflow 三个工具名都在宿主工具清单中 | zcode.cjs |
| E3 | hookRunner 构造门：`(config.hooks?.enabled || workspaceHookSnapshot) && executionPort` 才构造真 runner；否则（有 sessionMailboxPort 时）兜底 `InMemoryHookRunner(hooks=[])`——**空钩子列表，什么都不执行** | zcode.cjs 函数 `e_c` |
| E4 | 现场证据：`~/.zcode/config.json` = `{}`、`v2/setting.json` 无 hooks 键、`v2/config.json` 只有 provider——**`hooks.enabled` 从未开启** | 现场取证 |
| E5 | 真正被执行的 UserPromptSubmit 很可能不是插件钩子：`C:\Users\Administrator\.zcode\hooks\prepend-global-rules-reminder.mjs`（2026-11-19 10:12 放置）躺在用户级钩子目录里；且每轮注入的"专家体系路由"文本与项目 AGENTS.md 内容重叠，存在「AGENTS.md 注入被误认为钩子生效」的可能 | 现场取证 |
| E6 | **工作区钩子有信任门**：`evaluateDispatch` 返回 `workspace_hooks_pending_trust / workspace_hooks_feature_disabled / workspace_hooks_snapshot_mismatch / workspace_hooks_trust_store_corrupt`；未 `trust grant` 的项目钩子 "remain blocked"。这解释了工作区 `.zcode/config.json` 的 PermissionRequest 实验为何从未生效——不是钩子坏了，是**没过信任门** | zcode.cjs；CLI 命令 `zcode hooks trust grant --workspace ...` |
| E7 | process 类型钩子 schema（`uka`，passthrough）：`type/command/enabled/args/timeoutMs/statusMessage/onError(allow|deny)`——**没有 env 字段**。`ZES_GUARD_MODE` 无法经 hooks.json 注入，v3.2.7 的"shadow→enforce 灰度"在生产**没有注入机制**，即使挂载修复也只会跑 shadow | zcode.cjs |
| E8 | 生产缓存 3.2.7 的 `hooks/hooks.json` 与 `guard-dispatch.mjs` 和仓库逐字节一致——**不是版本漂移问题** | diff 实测 |
| E9 | Temp 祖先污染源实锤：`C:\Users\Administrator\AppData\Local\Temp\.superpowers\sdd\dispatch-20261128-013027730160\dispatch.json`（11-28 端到端演练产物，`scale:"readonly"`，CLI 十四字段形态）；仓库根也散落一个演练 `dispatch.json` | 现场取证 |
| E10 | 守卫测试复现：`test_general_purpose_ledger_only_without_anchor_denies` + `test_workflow_general_purpose_needs_anchor` 两用例失败（2 failed, 27 passed），与报告一致 | pytest 实跑 |
| E11 | 锚点写出方唯一函数：`zcode_dev_workflow.py: _write_dispatch_artifact`（897-960 行），payload 十四字段（plan_id=sha1(task\|scale\|category)[:12]、dispatch_id=plan_id:role、目录 `dispatch-<YYYYMMDD-HHMMSS%f>`、自动写 `.superpowers/sdd/.gitignore "*"`），**无签名、无 hash、无会话绑定**——守卫 `degradedAnchorScale` 只查 `plan_id/dispatch_id/scale` 三字段存在，伪造面确认 | 源码 |
| E12 | `score_tied` 于 v3.2.5（commit 6448c29，≈2026-11-23）引入，实现位于 `zcode_expert_system.py:461/489/528` | git log -S |

## 1. 修复项总览表

| 优先级 | 问题 | 根因（实证） | 修复动作 | 涉及文件 | 验证标准 |
|---|---|---|---|---|---|
| **P0-1a** | 守卫钩子挂载失效，生产 10 次派发零审计零拦截 | 宿主仅从 `hooks/hooks.json` 加载（E1），但 **`hooks.enabled` 全局开关未开启**（E3/E4）——hookRunner 为空兜底实例，所有钩子（含已正确声明的 PreToolUse）都不执行 | ①开启宿主 hooks 开关（settings 层，不是插件能单方面修的）→ 见 §2 修复方案；②新增探针钩子自证生效 | `hooks/hooks.json`、安装器 `scripts/install.js`、文档 | §2 验证三件套全绿 |
| **P0-1b** | ZES_GUARD_MODE 无法注入，enforce 灰度无机制 | process 钩子 schema 无 env 字段（E7） | hooks.json 的 args 改为包装启动器设环境变量；守卫增加配置文件 fallback | `hooks/hooks.json`、`hooks/guard-dispatch.mjs` | enforce 下冒名派发被 deny（真实宿主实测） |
| **P0-2** | H8 伪造链路：手写两件套在 enforce 下放行 general-purpose（沙箱复现） | 守卫 `degradedAnchorScale` 只验 3 字段存在（E11），锚点无签名/无绑定/无写出者校验 | 锚点加 HMAC 内容摘要 + plan_id 绑定 + 会话标识；守卫验签 | `zcode_dev_workflow.py:_write_dispatch_artifact`、`hooks/guard-dispatch.mjs:degradedAnchorScale` | 伪造锚点（改 scale 字段/手写 JSON）→ deny；CLI 正常锚点 → allow |
| **P1-1** | 祖先锚点污染：Temp 旧锚点使守卫 2 测试失败；本地手写账本+祖先旧锚点拼接放行 | 三条搜索链（`latestLedger`/`degradedAnchorScale`/`findArtifact`）各自独立向上爬 8 层（guard-dispatch.mjs:110-248），账本链与锚点链可跨计划拼接（E9/E10） | 账本与锚点收敛为**同一计划目录 + plan_id 绑定**，向上层数收紧，另加会话归属 | 同上 + `tests/conftest.py` | `pytest tests/test_dispatch_guard_hook.py` 在默认 Temp 下 29 全绿；拼接放行实验 → deny |
| **P1-2** | 审计留痕黑洞：writeAudit catch{} 吞全部写失败（378-386 行），fail-open 无告警 | `writeAudit` 单次 appendFileSync 无重试无降级通道 | 三级降级：重试 → stderr 告警 → 侧车文件；审计健康计数器 | `hooks/guard-dispatch.mjs:writeAudit/auditDir` | 故意把审计目录改成只读：拦截仍生效、stderr 有告警、侧车文件有记录 |
| **P2** | 测试基线漂移 ×4（G1/G2 score、H5 reason_code、tied 11-23 引入、E1 结构不符）；预期矛盾 ×2（H1/C4）；锚点无会话归属；experts.json 零校验 | v3.2.5/v3.2.7 实现演进后测试断言未同步（E12）；守卫审计用 `reason_code` 蛇形而内部/文档用 `reasonCode` | 逐项校准（见 §6 清单），建立「实现改→测试同 PR 改」门禁 | `tests/` 多文件、`zcode_expert_system.py` | 全测试套 0 failed，漂移项以报告编号逐条销项 |
| **P3** | I7 dispatch 目录同微秒竞态（源码窗口在）；Temp 环境卫生；I1/I2 空输入提示 | `_write_dispatch_artifact` 的 `%f` 目录名在多进程同微秒理论上可撞（os.makedirs exist_ok 掩盖） | 目录名加 `os.getpid()`；Temp 演练产物清理纳入 uninstall；空输入前置校验 | `zcode_dev_workflow.py`、`scripts/cc-uninstall.js` | 48 并发写锚点无覆盖；卸载后 Temp 无残留 |

## 2. P0-1 挂载失效：排除实验、修复方案与验证

### 2.1 三个根因假设的逐个排除（最小复现实验设计）

**假设①「plugin.json 用了 Claude 适配格式导致失效」——已排除，但要清理死配置。**

实证（零成本，无需实验）：E1——宿主根本不读 plugin.json 的 hooks 字段，只认约定路径 `hooks/hooks.json`。生产缓存里的 `hooks/hooks.json` 是正确的 ZCode 原生格式（E8），与 example-plugin/mimosa 同构。所以 `.claude-plugin/plugin.json` 指向 `claude-hooks.json` 只影响 Claude Code 目标（那边由 `scripts/install-claude-code.js` 做适配复制，install.js:859-871 已注释"不复制 hooks.json，那是 ZCode 格式"），对 ZCode 无影响。
结论：假设①不是根因。但两个 manifest 的 hooks 字段是**声明性死配置**（宿主不消费），修复中保留（Claude Code 官方约定需要前者）并在 `docs/dispatch-gate-audit.md` 增补节标注"ZCode 实际从 hooks/hooks.json 约定路径加载，此字段仅供 Claude Code 与人类读者"。

**假设②「ZCode 4.0.0 桌面端对 Agent 工具不触发 PreToolUse」——主嫌疑，需要两个探针实验判定。**

- **实验 A**（区分"钩子全灭"还是"仅 Agent 类不触发"）：往 `hooks/hooks.json` 的 PreToolUse 加一个 matcher 为 `Bash|Write` 的探针条目（独立脚本 `hooks/probe-pretooluse.mjs`，向审计目录追加一行 `{"tool": "<tool_name>"}` 后 exit 0）。
- **实验 B**（验证 hooks.enabled 开关门，E3/E4）：把探针同时注册到**用户级** settings 的 hooks section（`~/.zcode/config.json` 的 `hooks.enabled: true` + events），观察探针是否开始触发。若触发，证明 E3 的门是根因。注意代价：开启用户级 hooks.enabled 会同时激活 `~/.zcode/hooks/` 下已存在的脚本注册面，需先盘点该目录（当前只有 prepend-global-rules-reminder.mjs 一个文件，影响可控）。
- **实验 C**（验证"UserPromptSubmit 生效"的真实载体，排除 E5 的误判）：给 `hooks/prepend-global-rules-reminder.mjs` 的输出 additionalContext 前加唯一标记串（如 `[ZES-HOOK-MARK-9f3e]`），开新会话发一条消息，检查标记是否出现在模型可见上下文：出现 → 插件 UserPromptSubmit 确实生效 → E3 门推断需修正；不出现 → 之前"每轮生效"实为 AGENTS.md 注入或用户级钩子脚本，插件钩子**全灭**，与 E3/E4 完全自洽。
- **实验 D**（插件级 vs 用户级触发差异）：探针条目同时放进插件 hooks.json 与用户级 settings events，对比触发记录，最终定位插件钩子源是否被合并进 config.events（bundle 有 `source: plugin.<id>` 标记，设计上支持，实际是否合并未在 4.0.0 证实）。

**假设③「钩子配置启动时缓存、不热加载」——证实为次要因素，不影响主修复。**

实证：bundle 有 `PluginMaterialCache` 与失效信号 `ZCODE_PLUGIN_SOURCES_CHANGED`，钩子声明带 `hookDeclarationDigest`（sha256）快照。即：**新会话会重新读取**，但**旧会话不刷新**。含义：修复上线后必须开新会话验证；插件热更新后旧会话守卫仍是旧逻辑——写入过渡声明（§2.4）。

**工作区 `.zcode/config.json` 实验失败的独立解释**（不列入 P0-1 主根因，必须写进修复文档）：E6——项目钩子有信任门，需 `zcode hooks trust grant --workspace <path>` 预信任，否则 `workspace_hooks_pending_trust` 恒拦截。PermissionRequest 实验没做 trust grant，被信任门拦住是宿主设计行为。修复文档补「工作区钩子启用规程」一节。

### 2.2 修复方案

**形态选型：ZCode 原生格式单源 + 适配器分发，不做双格式并存。**

理由：E1 证明 ZCode 只认 `hooks/hooks.json`；Claude Code 侧由 `install-claude-code.js` 静态复制；Qoder 侧同理。三个宿主各有一份声明文件、各走各的安装器，源头共享同一组 .mjs 脚本——现状架构本身正确，问题只在 ZCode 侧的**开关与注入**。

具体改动：

1. **`hooks/hooks.json`（改）**：解决 E7 的 ZES_GUARD_MODE 注入缺口。首选（无 shell 依赖）：守卫自身支持 `ZES_GUARD_CONFIG` 指向的 JSON 配置文件，hooks.json 的 args 加参数 `"--config", "${ZCODE_PLUGIN_ROOT}/hooks/guard-config.json"`；`hooks/guard-config.json`：`{"mode":"shadow","auditFailPolicy":"degrade"}`。灰度切换=改这一个文件，随插件版本发布（可审计、可 diff、可回滚）。环境变量 `ZES_GUARD_MODE` 保留且优先级最高（现网手动实验通道不动）。`guard-dispatch.mjs` 的 `mode()`（55-64 行）改为：env 优先 → config 文件 → 默认 shadow；config 读取须容错（读不到按 shadow）。
2. **`hooks/hooks.json`（新增条目）**：SessionStart 探针（`hooks/session-start-probe.mjs`：追加一行到审计目录）——"新会话生效验证"的机器可判据（§2.3 第一件套）。
3. **两个 plugin.json（注记，不改结构）**：hooks 字段保留，加载路径真相写入 `docs/dispatch-gate-audit.md` 增补节。
4. **宿主开关的启用路径（关键，插件单方面修不完——需老板决策）**：
   - **路径 a（推荐）**：插件安装器 `scripts/install.js` 在 ZCode 目标安装完成后检测宿主 settings 的 `hooks.enabled`，未开启时打印明确指引（含确切 JSON 片段与 trust 规程），由老板一次性开启用户级 `~/.zcode/config.json` 的 `hooks.enabled:true`。不自动写入——钩子执行面是宿主级安全面，插件静默改宿主 settings 越权。
   - 路径 b（备选，仅当路径 a 验证后插件钩子源仍不合并进 config.events）：守卫钩子提升为用户级注册（安装器写入 `~/.zcode/config.json` + `zcode hooks trust grant` 预信任），牺牲"随插件卸载自动移除"的整洁性（卸载器需同步清理）。
5. **`scripts/install.js`（改）**：安装完成后自检段新增「钩子生效预检」：提示新会话验证探针记录，并在 README/交付文档写明"旧会话守卫不生效"。

### 2.3 修复验证三件套

1. **新会话生效验证**：修复后开新会话（旧会话受摘要快照约束必然不生效），查审计目录下 SessionStart 探针记录存在即证明钩子管道通电；再查 PreToolUse 探针在任意工具调用后追加记录。
2. **真实派发审计抽样**：新会话正常跑一次 triage→派发注册专家，核对 `guard-audit.jsonl` 新增记录 `decision:"allow"`、`reason_code:"whitelist"`、`subagent_type_raw` 与实际派发一致；连续 5 次派发 5 条记录、零缺失。
3. **冒名派发拦截测试**：新会话让主控以 `description="专家：软件架构师"` 冒名派发 `general-purpose`（生产实测发生 7 次的形态）：shadow 模式 → 派发放行但审计记录 `decision:"shadow_would_deny"`、`reason_code:"general_purpose_not_degraded"`；enforce 模式（灰度切换后）→ 工具调用被 deny，审计 `decision:"deny"`。
   判定口径：三件套全绿才宣告 P0-1 关闭；任一红则按实验 D 分支继续归因（插件源合并问题 → 路径 b）。

### 2.4 旧会话裸奔风险的过渡声明

- **生效边界**：守卫修复仅对**修复后新开的会话**生效；已存在会话因钩子声明摘要快照继续裸奔，其存量派发无审计（P0-1 期间 10 次派发 + 7 次冒名**永久无审计留痕**，只能靠会话记录人工回溯）。
- **灰度期风险**：在 `hooks.enabled` 开启前，v3.2.7 发布说明中的"shadow→enforce 灰度"实际处于"钩子未挂载"状态——对外声明应修正为"灰度计划已随 v3.2.8 恢复"。
- **回退方案**：修复条目均带 `enabled` 开关；enforce 出现误拦时先把 guard-config.json 切回 shadow（秒级、免重启），再归因。

## 3. P1-1 祖先锚点污染：搜索策略修复 + 测试隔离

### 3.1 搜索策略：选「双链同目录 + plan_id 绑定」，不选「限 cwd 不向上」

现状：三条独立向上 8 层链——`latestLedger`（110-144，找 progress.md）、`degradedAnchorScale`（171-203，找 dispatch.json）、`findArtifact`（207-248，审计增强）。两条判定链独立搜索意味着跨计划拼接成立（E9/E10 实证）。

取舍：
- 限 cwd 不向上：会误伤合法场景（从仓库子目录发起派发、账本在仓库根）——回归风险大，弃。
- **双链同目录 + plan_id 绑定（推荐）**：账本与锚点必须同属一个计划目录且 plan_id 绑定。既允许向上搜索（保留子目录派发能力），又让拼接失效（账本+锚点不在同一目录 = 证据无效）。

改动（`hooks/guard-dispatch.mjs`）：
1. 新增统一发现函数 `findPlanDir(cwd)`：从 cwd 向上**最多 4 层**（原 8 层收紧一半），找到**同时**含账本与锚点的最近祖先；同一层内账本与锚点必须落在**同一个 sdd 目录**下。
2. `readScale` 与 `degradedAnchorScale` 接收 `planDir` 参数，且校验锚点 `plan_id` 与账本绑定：CLI 在账本写入 `plan_id: <12hex>` 行（账本初始化处），守卫读该行与锚点 `plan_id` 比对；账本无 plan_id 行（旧账本）→ 视为无绑定 → general-purpose 降级不放行（fail-closed）。
3. `findArtifact` 同步改用 `findPlanDir`，审计路径与判定路径一致。
4. 归档排除逻辑（125 行）不动。

### 3.2 守卫测试 TMP 隔离方案

改动（`tests/conftest.py`）：`pytest_configure` 在未显式指定 basetemp 时把 pytest 临时根设到仓库内 `.pytest-tmp/`（脱离系统 Temp 祖先链）。配套：
- `.gitignore` 增加 `.pytest-tmp/`；
- 仓库根散落的演练 `dispatch.json` 移入 `docs/` 或删除（E9 另一处污染源，距 tests 目录 1 层）；
- 双保险：`test_dispatch_guard_hook.py` 的 `run_guard()` 增加前置自检——`tmp_path` 祖先链有 `.superpowers` 则 `pytest.skip("Temp 祖先污染")` 并告警。

验证：`pytest tests/test_dispatch_guard_hook.py` 默认环境 29 用例全绿（含 E10 的 2 个失败用例）；负向：故意在 basetemp 祖先放合法 readonly 锚点+手写账本 → 拼接用例仍应 deny（证明是 plan_id 绑定挡住拼接，而非靠隔离侥幸通过）。

## 4. P1-2 审计失败处理：告警降级（degrade-with-alarm），不选 fail-closed

理由：拦截有效性与留痕是两个独立安全属性——deny 输出走 stdout 由宿主呈现，审计失败不影响拦截可见性；fail-closed 在 shadow 观察期会把磁盘问题放大成"所有派发全拒"，违反"业务无感"总原则；但纯 catch{} 吞掉不可接受（enforce 期审计是灰度评估与追责唯一依据）。

改动（`hooks/guard-dispatch.mjs: writeAudit`）：
1. 主路径 mkdir+append 失败重试一次（瞬时锁/句柄抖动）；
2. 重试失败 → 侧车文件 `guard-audit.<pid>.jsonl`（避开主文件锁）；
3. 侧车也失败 → stderr 结构化告警 `{"event":"zes_audit_write_failed",...}`（宿主记入日志，enforce+onError:deny 下还会被宿主标记）；
4. 进程内计数 `audit_failures`，连续 ≥3 次失败时即使 shadow 也在 stderr 打"审计通道持续失败，灰度数据不可信"。

配套：`auditDir()` 统一补 mkdirSync 失败归因（区分"目录建不出"与"写不进"）；审计记录增加 `audit_failover: "primary"|"sideline"|"stderr"` 字段；新增测试 `test_audit_write_failure_degrades_not_silents`（ZES_GUARD_LOG_DIR 指向文件制造恒定失败，断言判定不受影响+stderr 告警+rc 不变）。

不选 fail-closed 的例外：`unparsable_stdin`/`whitelist_unreadable`/`guard_exception` 三类既有 fail-closed 判定保持不变（判定输入问题与审计通道无关）。

## 5. P0-2 锚点防伪机制选型

| 方案 | 机制 | 防住什么 | 防不住什么 | 代价 |
|---|---|---|---|---|
| A. 内容 hash + plan_id 绑定 | CLI 写锚点附 hash，守卫重算 | 改字段 | **完全重写**（自算 hash）——防伪强度≈0 | 低 |
| B. CLI challenge 回读 | 一次性 nonce + 台账 | 手写伪造 | 台账同目录可改；新竞态 | 中 |
| C. HMAC 签名 | CLI 用只有 CLI 知道的密钥对关键字段签名，守卫同密钥验签 | 手写伪造与篡改 | 本机恶意进程读密钥（威胁模型边界外） | 低-中 |

**推荐：C（HMAC）+ plan_id/会话绑定。**

理由：威胁模型对齐——P0-2 实际威胁是**主控（LLM）走捷径**（7 次冒名派发=图省事的合规旁路，不是本机恶意进程）。HMAC 恰好拦住"随手手写两件套"；A 防伪收益为零；B 复杂度不值。C 与 P1-1 的 plan_id 绑定天然组合：签名覆盖 `plan_id|dispatch_id|scale|role|session_id|generated_at`，`session_id` 由守卫从 PreToolUse 输入获得——同时解决"锚点无会话归属标识（并发智能体混叠）"。

改动：
- `zcode_dev_workflow.py:_write_dispatch_artifact`：新增 `_sign_dispatch_payload(payload, key)`——密钥 `<host_home>/expert-system/guard-key`（首次 CLI 生成 32 字节随机 0600 写盘），payload 增加 `signature` 与 `signed_fields`；
- `guard-dispatch.mjs:degradedAnchorScale`：验签 `verifyAnchor(data, sessionHint)`——签名缺失/不匹配/会话不匹配 → 锚点无效（deny，reasonCode 区分 `anchor_unsigned`/`anchor_bad_signature`/`anchor_session_mismatch`）；
- 兼容过渡：v3.2.8 起 CLI 锚点带签名；**无签名存量锚点一律不再作为降级依据**（不设宽限期——宽限期即伪造窗口，降级放行只是 readonly/light 小风险面）；
- 测试：伪造三类（改 scale/手写 JSON/复制旧会话锚点改时间戳）全部 deny；CLI 正常产出 enforce+同会话 allow。

## 6. P2/P3 组：批量修复项与测试包基线校准清单

### P2（实现与测试基线同步）

| 编号 | 漂移内容 | 定位 | 校准动作 | 判定基准 |
|---|---|---|---|---|
| G1/G2 | score 计算断言与实现漂移 | `zcode_expert_system.py:_confidence_from_scores`（396-404 行）与测试断言 | `git log -S` 考古确认演进方向，以当前实现契约为准改测试；若发现实现回归则改实现 | G1/G2 断言原文逐条销项 |
| H5 | `reason_code` 字段名漂移 | 守卫内部 `reasonCode`（驼峰 283-365 行）vs 审计落盘 `reason_code`（蛇形 476 行） | 统一契约：审计 JSONL 保持 `reason_code`（有消费者依赖），decide() 内部改名消除双拼写；文档增补字段对照表 | grep 全仓库仅存一种拼写 |
| tied | 测试预期与 2026-11-23 引入的 tied 不符 | `score_tied` v3.2.5 引入（E12），`zcode_expert_system.py:461/489/528` | 测试已是新契约；若仍报失败则修 `zcode_dev_workflow.py` 的透传链 | tied 相关测试全绿 |
| E1 结构 | `dispatches[]`（账本行）与锚点单对象 | `tests/test_dispatch_evidence.py:83-127` vs 守卫锚点 | **两套证据源各有职责**（S5 事后核对读账本、守卫事前拦截读锚点），不是同源漂移；文档写明两者契约与消费方，勿合并 | 文档明确+两套测试各自全绿 |
| H1/C4 | 测试预期与全局规则矛盾（预期缺陷型失败） | AGENTS.md 豁免条款/棘轮语义 vs 测试断言 | **改测试不改实现**：断言改到与 AGENTS.md 当前条款一致，docstring 注明规则出处与日期 | 与 AGENTS.md 逐条比对通过 |
| P2-会话 | 锚点无会话归属 | `degradedAnchorScale` 无会话校验 | 由 §5 session_id 绑定一并解决 | §5 验证标准 |
| P2-数据 | experts.json 零校验 | `loadWhitelist`（85-100 行）只取 name；Python 侧 id 自愈 | 新增 `scripts/verify_experts_config.py`（id/name 唯一、category 合法、file 对应 md 存在），CI/发版前跑；守卫 0 专家时走既有 fail-closed | 校验器对当前 config 零报错；注入重复 name → 报错 |

### P3（低优先级打扫）

1. **I7 竞态**：目录名加 pid——`dispatch-<ts>-<pid>`（一行改动）；并发写 100 锚点断言全部独立成目录。
2. **Temp 卫生**：`scripts/cc-uninstall.js` 增加 Temp 残留清扫并输出清单让老板确认；已实证的 `Temp/.superpowers/sdd/dispatch-20261128-013027730160` 与仓库根 `dispatch.json` 在 M2 上线后即可清理（写操作，待老板批准）。
3. **I1/I2 空输入提示**：补审计字段 `input_shape`（"missing"/"non_object"/"empty"）便于统计区分。

## 7. 实施顺序、里程碑与风险清单

### 7.1 实施顺序与依赖

```
M0 诊断定案（P0-1 实验矩阵 A/B/C/D）     0.5 天，只读+探针，无风险
   │  产出：实验结论 → 锁定"开关层 or 事件层 or 源合并层"
   ▼
M1 挂载修复（P0-1a/b + §2.2）            1 天
   │  回归门：测试套全绿 + 新会话探针生效 + 冒名 shadow 留痕
   │  ⚠ 依赖老板决策：宿主开关走路径 a（推荐）或路径 b
   ▼
M2 搜索策略收紧（P1-1）                  1 天
   │  回归门：守卫测试默认 Temp 环境 29 全绿 + 拼接放行负向实验 deny
   │  ⚠ 可与 M1 并行开发，合入须在 M1 后
   │  ⚠ 依赖老板批准：清理 Temp/仓库根演练锚点（写操作）
   ▼
M3 锚点防伪（P0-2 + P2-会话）            1.5 天
   │  回归门：伪造三类 deny / 正常链路 allow / CLI 与守卫密钥同源
   │  ⚠ 依赖 M2（plan_id 绑定是签名覆盖字段之一）
   │  ⚠ 无签名存量锚点一刀切失效——灰度期先 shadow 观察一周
   ▼
M4 审计降级（P1-2）                      0.5 天（可与 M3 并行，零交集）
   │  回归门：只读目录实验 → 拦截不受影响 + stderr 告警 + 侧车文件
   ▼
M5 测试基线校准（P2 批量）               1 天
   │  回归门：全测试套 0 failed；每项销项附报告编号对照
   │  ⚠ 必须在 M2/M3 实现定稿后做
   ▼
M6 P3 打扫 + 文档 + 灰度切换             0.5 天
      回归门：F1 端到端九阶段重跑（基线 OK43/FAIL0 不回退）→ enforce 灰度开启
```

里程碑总计约 **5.5 天**。M1/M2 可并行开发但按序合入；M3 与 M4 并行；M5 严格殿后。

### 7.2 风险清单

| 风险 | 等级 | 缓解 |
|---|---|---|
| 宿主 `hooks.enabled` 开启后激活 `~/.zcode/hooks/` 既有脚本（prepend 脚本双通道执行，注入重复） | 中 | 开启前盘点该目录；开启后 diff 会话注入内容，必要时删用户级副本让插件钩子单源接管 |
| 路径 b 使守卫脱离插件卸载周期，卸载后守卫残留继续拦截 | 中 | 仅在路径 a 验证失败时启用；卸载器同步清理+自检 |
| enforce 误拦正常派发（目录布局变化、旧账本无 plan_id 行）打断业务 | 高 | M2/M3 先 shadow 观察一周（统计 no_ledger_scale/anchor_unsigned 真实命中率），归零后切 enforce；guard-config.json 秒级回退 |
| 无签名锚点一刀切失效导致灰度期降级全部改道注册专家 | 低 | 属预期行为（收权不是事故）；交付说明明示 |
| 宿主升级改变钩子合并行为 | 中 | M0 实验 D 探针保留为常驻自检；升级 checklist 增加"探针复验" |
| basetemp 设置影响其他测试假设 | 低 | 只在未显式指定时生效；连续两轮全测试套跑通后合入 |
| 修 P0-1 期间旧会话仍裸奔，冒名派发继续且无审计 | 高 | 过渡声明（§2.4）明示边界；短期补偿=AGENTS.md 人工提示 + workflow_check S5 事后核对兜底（F1 基线已在） |
| audit JSONL 无限增长 | 低 | 超范围发现，按月轮转留给后续版本 |

### 7.3 超范围发现（仅报告，待老板决策）

1. `~/.zcode/hooks/` 目录下脚本的管理归属不明——建议纳入 install/uninstall 生命周期管理；
2. 守卫审计 JSONL 与 workflow_check S5 证据两套事后核对体系，长期可统一证据视图；
3. 审计文件无轮转、无完整性保护——与锚点防伪同层的边界外问题。

## 关键文件索引

- 守卫主体：`E:\zcode-expert-system - qcoder\hooks\guard-dispatch.mjs`
- ZCode 钩子声明（唯一生效源）：`E:\zcode-expert-system - qcoder\hooks\hooks.json`
- Claude 适配：`E:\zcode-expert-system - qcoder\hooks\claude-hooks.json`、`.claude-plugin/plugin.json`
- 锚点写出方：`zcode_dev_workflow.py`（`_write_dispatch_artifact` 897-960 行）
- 守卫测试：`tests/test_dispatch_guard_hook.py`（29 用例，当前 2 failed）
- 测试隔离：`tests/conftest.py`
- 安装器：`scripts/install.js`（868 行起）、`scripts/install-claude-code.js`
- 设计文档：`docs/dispatch-gate-audit.md`
- 宿主证据：`D:\Programs\ZCode\resources\glm\zcode.cjs`
- 生产现场：`C:\Users\Administrator\.zcode\config.json`（空）、`C:\Users\Administrator\.zcode\hooks\`（含脱离管理的钩子脚本）、`C:\Users\Administrator\AppData\Local\Temp\.superpowers\sdd\`（污染源）
