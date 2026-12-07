# 代码审查问题清单（只读审查）

> **本清单已由 `41-recheck.md` 对抗性复核**（两位独立复核专家，立场为证伪）。
> 结论：24 条中 18 条成立、0 条完全误报、5 条严重度下调、5 处事实/行号修正、3 条遗漏。
> 最终 P0 为 **4 条**：P0-1、P0-2、P0-4、P0-5。已在本文件标注降级项。

- 审查日期：2026-12-04
- 仓库：`E:\zcode-expert-system - qcoder`（分支 main，工作区含 67 个会话前已暂存的未提交修改）
- 审查方式：两位独立代码审查专家只读审查；主控对 P0 与关键 P1 逐条核实原文行号后收录
- 审查范围：`zcode_expert_system.py`、`zcode_dev_workflow.py`、`scripts/workflow_check.py`、`scripts/openspec_engine.py`、`hooks/guard-dispatch.mjs`、`hooks/prepend-global-rules-reminder.mjs`、`scripts/install.js`、`scripts/installed_domains.py`、`scripts/installed-domains.js`、`scripts/guard-mode.js`、`context/context-manager.py`
- 未覆盖：`vendor/`（第三方拷贝）；`install.js` 未逐函数通读（取头部契约 + 48 函数骨架 + 定点段）

严重度：P0 = 会导致安装/派发/门禁失败或安全风险；P1 = 逻辑矛盾/契约不符/维护风险；P2 = 轻微。

---

## P0

### P0-1 安装器只复制 `hooks.json`，`.mjs` 守卫脚本不落地（未提交回归）

- 证据：`scripts/install.js:1661`（`if (file !== 'hooks.json') continue;`）、`scripts/install.js:1537-1542`（技能镜像 `skip: ['agents','hooks']`）、`scripts/install.js:670-683`（`RUNTIME_COMPONENTS` 不含 `hooks`）、`scripts/install.js:722-729`（`verifyDeployment` 因此不校验 hooks）、`hooks/hooks.json`（引用 `${ZCODE_PLUGIN_ROOT}/hooks/guard-dispatch.mjs` 与 `prepend-global-rules-reminder.mjs`）
- 核实方式：`git show HEAD:scripts/install.js` 对比。HEAD 版（`:1941-1951`）遍历 `hooks/` 复制全部普通文件；工作区版只复制 `hooks.json`。
- 影响：新装机器上插件缓存 `hooks/` 只有 `hooks.json`，其引用的两个 `.mjs` 不存在。`PreToolUse` 分支带 `onError: "deny"`，实际宿主行为待验证，但"守卫生效"确定不成立；且 `verifyDeployment` 的组件清单不含 `hooks`，自检发现不了。
- 建议：恢复复制全部常规文件（黑名单排除 `claude-hooks.json`/`qoder-hooks.json`）；把 `hooks` 放回 `RUNTIME_COMPONENTS`，并在 `verifyDeployment` 显式断言两个 `.mjs` 与 `hooks.json` 三者同时存在。

### P0-2 安装时删除 `~/.zcode/agents/` 下所有"未知归属"的 `.md`

- 证据：`scripts/install.js:1851-1858`（`existingDestFiles` 遍历目录全部 `.md`；`if (dom === null) return true; // 陈旧`）、`scripts/install.js:1866-1868`（`removePath` 直接删除）、`scripts/install.js:248-258`（`agentFileDomain`）
- 铁证：`scripts/install.js:246` 的注释写「无法判定（未知专家）→ null（**调用方据此保守保留，不误删**）」，而唯一调用方 `:1857` 把 null 判为陈旧删除——注释与实现直接矛盾。
- 核实方式：`git show HEAD` 对比，HEAD 版（`:2122`）遍历 `previousAgents`（上次部署清单），工作区版改为遍历目标目录全部文件，属本次未提交改动引入。
- 影响：每次安装/升级静默删除用户自建子代理（如 `my-helper.md`）与其他插件投放的 `.md`；删除无备份。与卸载侧"宁可留残留不误删"（`:2185-2189`）口径相反。
- 建议：删除集合限定为"上次 `deployed-agents.json` 记录过、本次不再部署"的文件；目录中未记录的文件保留并提示。

### P0-3（复核后降级为 P1）非工作流域判定用裸子串，一行文本即可跳过 S0-S8 全部门禁

- 证据：`scripts/workflow_check.py:2994-2997`（`non_workflow = _ltext is not None and "工作流适配：否" in _ltext`）、`:2999-3006`（`non_workflow` 为真时每个阶段只产 `inapplicable:workflow_domain` 的 SKIP）
- 影响：账本任意位置（注释、Ruling、抄来的 triage 文本）出现该短语，全部门禁降级为 SKIP，`rc=0`。另一方面 `templates/progress.md` 与 `build_dispatch_plan` 都不写这个结构化行，合法非工作流任务反而依赖主控手工抄写。
- 建议：以 `--workflow-domain` 或账本 Triage 表中的结构化 category 为准，校验 category 在 `categories.json` 且不在 `workflow_domains.applies_to` 后才跳过；禁止全文子串判定。

### P0-4 `openspec_engine.change_dir` 无变更名校验，存在路径穿越

- 证据：`scripts/openspec_engine.py:51-57`（只拒绝保留名 `archive`，直接 `root / "openspec" / "changes" / name`）、`:79-89`（`cmd_new_change` 直接 `mkdir(parents=True)`）、`:570-589`（`cmd_archive_change` 定位后 `shutil.move`）
- 影响：`new-change ../../../evil` 可在仓库外创建目录（实测 `../../evil` 只到仓库根内，**须三级 `..`** 才出仓库）；`archive-change` 的目标名会被日期前缀吸收（`archive/2026-12-04-../../target` → `archive/target`），目标侧不逃出，但源侧越界读取仍成立。`workflow_check.py:2900` 已有合法名正则但未复用。
- 建议：`change_dir` 统一校验 `^[a-z0-9][a-z0-9._-]*$` 且拒绝 `.`/`..`；两个 CLI 入口在解析后校验结果路径仍在 `root/openspec/changes` 之下。

### P0-5 官方计划模板的示例值会被 S3/S6 当作真实证据（门禁假绿）

- 证据：`templates/plan-sections.md:130-138`（围栏内示例 `- independence: L0` / `- implementer: 软件架构师` / `- reviewer: 代码审查员` / `- spec: ✅ SPEC-OK` / `- quality: APPROVED`）、`:146-152`（三条示例 `Ruling:`）、`:177-210`（Bug 证据示例用 `<...>` 占位）；`scripts/workflow_check.py:2174-2181`（`section_body(..., keep_fences=True)` 有意保留围栏内容）、`:2206-2209`（`Ruling:` 只校验前缀）、`:1171-1196`（`_bug_evidence_ok` 只拒绝少数占位词）
- 影响：照官方模板写计划、只补 Task 标题，即可在没有真实独立审查与根因调查的情况下通过 G3/G6。这是核心交付门禁的假绿。
- 建议：模板示例改成检查器必然拒绝的占位值（或检查器识别模板原文）；`_bug_evidence_ok` 把 `<...>` 纳入占位判定；`Ruling:` 要求三段非空。

---

## P1

### P1-1 S0.DOMAIN 只校验 Triage 表第一列文字，空值模板即通过

- 证据：`scripts/workflow_check.py:679-701`（`_triage_has_domain_rows` 只读首列）、`templates/progress.md:45-46`（`| 领域（category） | |` 值为空）
- 影响：未填写的模板账本即可满足 S0.DOMAIN。

### P1-2 S4 账本身份行只校验前缀，不比对计划路径

- 证据：`scripts/workflow_check.py:1402-1409`（`first.startswith("# SDD ledger — plan:")`）；`templates/progress.md:1`（占位路径同样通过）
- 影响：错误计划/其他 workspace/未替换模板的账本都能通过 S4.LEDGER_ID。仓库内已有 `_plan_identity`/`_same_plan_identity` 未用于此处。

### P1-3（复核后降级为 P2）S8 PARKED 正则命中模板说明文字，正常账本被阻断归档

- 证据：`scripts/workflow_check.py:2381`（`re.findall(r"\bPARKED\b|:\s*parked", ltext, re.I)` 扫全文）、`templates/progress.md:14`（状态枚举含 `PARKED`）、`:17`（「**PARKED 尤其不能省**」）
- 影响：按模板创建的正常账本在 S8.PARKED 被判 FAIL，归档被错误阻断。

### P1-4（复核后降级为 P2，根因位置已修正）规模轴不处理否定句，"不要改，只分析"被判 light

- **根因修正**：真正的裸子串不在 `_write_hits`（`:623-624` 已用 `_word_hit` 整词匹配），而在 `zcode_dev_workflow.py:1049-1051` 的 `HARD_WRITE`——`"改" in "修改"` 命中。

- 证据：`zcode_dev_workflow.py:616-625`（`_write_hits` 裸子串）、`:1049-1050`（readonly 命中后仍走 hard_write）、`:373-428`
- 影响：典型只读分析请求被塞进 S1-S8，产生不必要的计划与派发负担。与项目记忆中的已知 triage 误判一致。

### P1-5 `_phenomenon_as_nominal` 全局判定连带清掉同句真故障

- 证据：`zcode_dev_workflow.py:932-935`、`:1258-1273`
- 影响："线上白屏了，同时统计失败率"被判 light 而非 bug，跳过根因流程。

### P1-6 STRONG_BUG 混入非完成态词，`pure_signal` 用未过滤的 `strong_hits`

- 证据：`zcode_dev_workflow.py:516-519`（表含 排查/定位/根因/一直/老是/总是/偶发）、`:918-925`（`independent_strong` 剔除自证词）、`:1026-1032`（`pure_signal = strong_hits or ...` 又用回原集合）
- 影响："排查方案的风险""根因分析方法论"等被判 Bug。

### P1-7 插件前缀只在 `_check_dispatch_subagent_type` 归一，其余检查用原值

- 证据：`scripts/workflow_check.py:1443-1448`（定义）、`:1482`（**唯一**调用点）；`:1647`、`:1936`、`:2079` 使用原始 agent
- 影响：`agent="zcode-expert-system:软件架构师"` 在类型检查通过，在"实施者是注册表专家"检查中却报未注册，同一账本得出矛盾结论。

### P1-8 S5/S6 产物只要求"至少一份"，不按完成任务逐项核对

- 证据：`scripts/workflow_check.py:1714-1727`、`:1595-1624`、`:1904-1928`、`:2135-2144`
- 影响：Task 1 有 brief/report、Task 2 没有，仍可通过交付门禁。

### P1-9 多 capability 变更只同步第一个

- 证据：`scripts/openspec_engine.py:301-309`（`_find_change_spec` 按 sorted 返回第一个）、`:428-441`；`scripts/workflow_check.py:2397-2439`（S8 遍历全部 capability）
- 影响：合法多 capability change 无法完成 S8。

### P1-10 `count_task_checkboxes` 两侧口径不一致，Markdown 链接被当未完成任务

- 证据：`scripts/openspec_engine.py:28`、`:31-48`（`\[([^\]]*)\]`）vs `scripts/workflow_check.py:203-204`、`:223-242`
- 影响：`archive-change` 被文档中的普通链接列表错误阻断。

### P1-11（复核后降级为 P2）`sync-specs --dry-run` / `archive-change --dry-run` 在判断前创建目录

- 证据：`scripts/openspec_engine.py:432-433`（`mkdir` 在 `if args.dry_run` 之前）、`:555-568`
- 影响：只读预演污染工作区，与 dry-run 契约不符。

### P1-12 守卫降级门禁依赖模型可写的账本，锚点 24h 内可无限复用

- 证据：`hooks/guard-dispatch.mjs:613-642`（`findLedger` 按 mtime 取最新）、`:723-789`（`degradeGate` 只比对 plan_id/scale/project_hash）、`:438-455`（nonce 进签名但全程不校验唯一性）
- 影响：项目内曾出现一次 light/readonly 计划后，24h 内可重复以 `general-purpose` 派发；归档判定（`hooks/guard-dispatch.mjs:626`）用 `openspec/changes/archive/<workspace 名>` 存在性——**同名同日可精确匹配**（`sdd-workspace:48` 取计划文件名去 `.md`，计划约定 `<date>-<feature>.md`，archive 为 `YYYY-MM-DD-<change>`），真实缺陷是"跨日期或改名即漏判"。更直接的问题：**guard 侧完全没有终态账本判定**（`rg isTerminal/TERMINAL/DONE/PARKED` 零命中），而 `prepend-global-rules-reminder.mjs:180-193` 有并在 `:202` 使用——已完成计划在 24h 内仍持续授权。审计日志显示为合法的 `general_purpose_degrade`。
- 说明：属设计强度问题，不是实现打字错误；`v3 + degrade_scope` 已挡住旧 v2 锚点。

### P1-13（复核后降级为 P2）双语言注册表在 `host=unknown` 时抛异常，两处调用方兜底不一致

- **复核修正**：`workflow_applicable_for:1672` 用 `not installed or category in installed`，空集与全集**同义放行**，不存在原清单暗示的"矛盾结论"。真正可报的是库函数在 unknown 时抛异常而文档承诺返回全集（健壮性）。

- 证据：`scripts/installed_domains.py:94-101`（非 zcode 抛 `ValueError`）、`:106`（该调用在 `try` 之外）；`zcode_expert_system.py:36-53` 兜底为全集 32；`zcode_dev_workflow.py:1641-1655` 兜底为空集
- 影响：宿主判定失败的边界环境下，域轴认为"全装"、工作流轴按空集推导"6 域全适配"。

### P1-14 安装侧把"注册表损坏/缺失"当"无需保留"，静默清掉已装领域子代理

- 证据：`scripts/install.js:1837-1839`（`loadInstalledDomains(...) || []`）、`:1857-1858`；`hooks/guard-dispatch.mjs:326-376`（缺失 → `null` → 不收窄）
- 影响：一次 JSON 损坏即可让 `install --domains X` 变成删除其他 31 个领域，而守卫仍认为它们已安装。

### P1-15 宿主全局配置非原子写入 + 解析无保护

- 证据：`scripts/install.js:485-488`（`readInstalledPlugins` 的 `JSON.parse` 无 try）、`:490-495`（`writeInstalledPlugins` 直接 `writeFileSync`，非原子）、`:500-505`（`writeJsonWithBackup`，marketplace/config 用）、`:1941-1963`、`:2024-2039`
- 影响：写一半崩溃损坏宿主全插件注册表；解析失败时 `install()` 在文件已落盘后抛错，留半装状态。

### P1-16 每轮注入的账本目录名未消毒，可提示注入

- 证据：`hooks/prepend-global-rules-reminder.mjs:228-249`（`slug` 直接拼接）、`:252-261`（`sanitizeField` 只作用于 phase/status/scale）
- 影响：项目内任意目录名（可含换行/ANSI）会被注入到每次用户输入前的 `additionalContext`。

### P1-17 备份/回滚不对称，文档承诺的回滚未实现

- 证据：`scripts/install.js:1034-1042`（`backupDir` 只 rename）、`:1705-1712`、`:745-750`（`verifyDeployment` 用 `process.exit(1)`）、`:1985-1990`（仅成功路径删备份）
- 影响：失败时留下"旧目录改名 .bak + 新目录半量"，需手工恢复。

### P1-18 安装只清当前版本目录，旧版本目录残留使 MOUNTED 判定失真

- 证据：`scripts/install.js:1515-1520`（只删含 version 的 `pluginRoot`）、`:2096-2099`（卸载删整个插件目录）；`hooks/guard-dispatch.mjs:1309-1344`（枚举所有版本子目录）
- 影响：新版漏装 hooks 时，旧版本目录里的 `.mjs` 让 doctor 仍报 `MOUNTED=true`。

---

## P2（择要）

- `MODE_RANK` 原型链穿透：`hooks/guard-dispatch.mjs:192` + `:223`/`:244`。`MODE_RANK['constructor']` 返回 function 而非 `undefined`，会被当作合法模式 → 守卫既不拦也不记 `shadow_would_deny`。已用 node 确定性验证（`constructor/toString/__proto__/hasOwnProperty/valueOf` 全部非 undefined）。建议 `Object.create(null)` 或 `hasOwnProperty.call`。
- `decide()` 只读 `subagent_type`（`:872`），审计读 `subagent_type || agentType`（`:1631-1632`），字段口径不一致（宿主取值优先级待验证）。
- `anchorCanonical` 用 `|` 裸拼无字符白名单（`:448-455`）；当前 331 个专家名不含 `|`，暂无利用面。
- 卸载中 vendored 技能清理是死代码，恒打印"删除 0 个"（`scripts/install.js:2095-2132`）。
- `--purge` + `--domains` 组合会删掉整份注册表（`:2359-2369`）。
- `installed-domains.js` 不可 require 时守卫白名单不收窄（`hooks/guard-dispatch.mjs:299-339`）。
- `enabledPlugins` 双键并存时迁移覆盖用户新键（`scripts/install.js:589-604`）。
- `ledgerHead` 声称首 60 行，实际整文件读入（`hooks/guard-dispatch.mjs:586-592`），大账本逼近 3s/5s 钩子超时。
- `sync-specs` 的 `purpose_mode` 兜底值疑似占位符残留（`scripts/openspec_engine.py:438` 附近）。
- `self_check` 对畸形 `component_registry.internal` 会 IndexError 而非返回 drift（`scripts/workflow_check.py:2808-2817`）。
- 领域列表/reviewer/manager id 有手工副本（`zcode_expert_system.py:78-111`、`zcode_dev_workflow.py:2113-2119`、`scripts/llm_client.py:15-47`），当前与配置一致但无 self_check 覆盖。
- 非 64-hex 密钥的读取语义 Python 与 Node 不等价（`zcode_dev_workflow.py:84-89` vs `hooks/guard-dispatch.mjs:410-415`）；默认路径正常。

---

## 逐方向核查：确认无问题的部分

- **专家名域前缀解析**：全仓无任何按 `expert-<category>-` 文件名前缀解析领域的代码。`install.js` 只用 `manager-<slug>` 与 `EXPERT_CATEGORY[id]` 映射。上一轮 /init 发现的"288/331 命名不符合规范"是**命名规范问题，不是解析 bug**。
- **配置字段契约**：代码未访问 `experts.json` 不存在的 `type`/`role` 字段；`total_experts=331` 与数组长度一致；`categories.json` 的 `manager` 与 `get_manager` 推导一致。
- **锚点 v2/v3 两侧 canonical**：字段顺序、`degrade_scope` 尾部追加、`task_hash` 截断、`normalize_project_root` 规则均一致；注册专家名不含 `|`，当前无分隔符碰撞利用面。
- **守卫主门**：`loadWhitelist` 读失败 → `whitelist_unreadable` deny（fail-closed）；`findArtifact` 路径来自 `readdirSync`，无路径穿越；审计不记录 prompt；密钥不写日志。
- **`context-manager.py`**：LRU 淘汰只处理 `result-*.json`，路径三重校验，`_call_llm` 返回 None 时正确回退。
- **命令注入**：全仓 `spawnSync` 无调用、无 `shell:true` 拼接。
