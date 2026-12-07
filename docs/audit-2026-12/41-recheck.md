# 复核报告（对抗性复核，2026-12-04）

- 对象：`40-issues.md` 中的问题结论
- 方法：两位独立复核专家，立场为**证伪**（默认结论可能误报），要求逐条读原文 + 可执行验证
- 主控对复核专家给出的每处修正做二次核实（下述「主控核实」即我实跑/实读的结果）

## 总账

| 范围 | 条数 | 成立 | 部分成立/需修正 | 夸大降级 | 完全误报 |
|---|---|---|---|---|---|
| 门禁/工作流/OpenSpec（B 组） | 14 | 10 | 4 | 4 | 0 |
| 安装器/守卫（A 组） | 10 | 8 | 1（P1-12） | 1（P1-13） | 0 |
| **合计** | **24** | **18** | **5** | **5** | **0** |

**结论：0 条完全误报。核心 P0 全部成立。但有 5 条严重度需下调、5 处事实/行号需修正、3 条遗漏需补。**

### 最终 P0 清单（4 条，从 5 条收敛）

| 编号 | 问题 | 复核 |
|---|---|---|
| P0-1 | 安装器只复制 `hooks.json`，`.mjs` 守卫脚本不落地（未提交回归） | **维持 P0**，且比原描述更重（`install.js:9` 文件头自己承诺 `hooks.json + *.mjs`） |
| P0-2 | 安装时删除 `~/.zcode/agents/` 下所有"未知归属"的 `.md`（未提交回归） | **维持 P0**，不可恢复的用户文件删除 |
| P0-4 | `openspec_engine.change_dir` 无变更名校验，路径穿越 | **维持 P0**，示例改为 `../../../evil` |
| P0-5 | 官方模板示例值被 S3/S6 当作真实证据（门禁假绿） | **维持 P0**，比原描述更严重 |

### 降级（P0 → P1 / P1 → P2）

| 编号 | 原级别 | 新级别 | 理由 |
|---|---|---|---|
| P0-3 | P0 | **P1** | `--workflow-domain` 有 `categories.json` 校验（`workflow_check.py:3212-3217`）；`build_dispatch_plan:1734` 返回结构化布尔、`:1736-1746` 非工作域置空 stages。裸子串（`:2997`）仍是过宽判定，但非必然失败 |
| P1-3 | P1 | **P2** | 正常 S8 时 workspace 账本多已删，走 `.status.json` 分支；行号 `:14` → `:15` |
| P1-4 | P1 | **P2** | 属已知取舍（`docs/guard-fix-plan-v2.md:163` 已接受"只读误判 light，安全方向正确"） |
| P1-11 | P1 | **P2** | 仅创建空目录，无移动/覆盖/删除 |
| P1-13 | P1 | **P2** | `workflow_applicable_for:1672` 用 `not installed or category in installed`，空集与全集**同义放行**，不存在"矛盾结论" |

## A 组复核（安装器/守卫）

### 维持成立的 8 条

| 编号 | 复核要点 |
|---|---|
| P0-1 | 其他落地路径**全查过**：`copyFileSync` 5 处（381/492/502/1563/1664）、`copyDir` 5 处（1537 技能镜像 skip hooks、1595 vendored、1691 commands、1707 skillDest→legacy），无一处能写 `<pluginRoot>/hooks/*.mjs`；`vendor/` 无 `.mjs`；`tests/test_review_round14_mount_backup.py:162-171` 明确断言 skills 目录的 mjs 不是挂载证据。**我上一轮担心的"别处落地"排除。** |
| P0-2 | 删除集合遍历目录全部 `.md`（`:1851-1853`），`dom === null → true`（`:1857`），`removePath` 直接 `rmSync` 无备份（`:1866-1868`）；全量安装也删。HEAD 版 `:2122-2127` 是 `dom === null → return false`（保留），确认回归 |
| P1-14 | 注册表损坏与缺失不可区分，只有安装器把"损坏"当空集删；另三处契约（`installed-domains.js:11`、`installed_domains.py:120-122`、guard `:366`）都是"损坏 → 全量兼容" |
| P1-15 | `readInstalledPlugins:485-488` 的 `JSON.parse` 无 try；`writeInstalledPlugins:490-495` 非原子。行号修正：原 `:500-505` 是 `writeJsonWithBackup`，`writeInstalledPlugins` 实为 `490-495` |
| P1-16 | `:233` 的 `slug` 原样拼接，未过 `sanitizeField`；`prepend:223-227` 注释自己说"捕获值注入前必须过闸"。细节修正：Windows/NTFS 文件名禁控制字符，"可含换行/ANSI"不成立，但纯文本提示注入成立 |
| P1-17 | 全仓 grep"回滚"只出现在注释（`:28`/`:30`/`:720`/`:758`/`:2064`），无任何恢复实现 |
| P1-18 | `pluginRoot` 含 version（`:1515-1517`），只清当前版本；guard `:1290-1334` 枚举所有版本子目录判 MOUNTED |
| P2 MODE_RANK | `:192` 定义，`:223`/`:244` 两处受影响，`:250` 排序取到 function 比较为 NaN；写入侧 `guard-mode.js:61` 用 `hasOwnProperty` 已挡，可达性极低 |

### P1-12 部分成立（我上一轮有一处事实错误）

- **成立部分**：`degradeGate:723-789` 不比对本次 `dispatch_id`、不消费 nonce、不校验唯一性（nonce 仅进 canonical `:438-455`/`:501`）。24h 内复用成立。
- **我错了**：我写"归档判定实际恒不匹配（archive 目录名带日期前缀）"。**错**。
  - 主控核实：`sdd-workspace:48` 用 `slug=$(basename "$plan" .md)`；`config/workflow.json` S3 约定计划路径为 `docs/superpowers/plans/<date>-<feature>.md`；archive 为 `YYYY-MM-DD-<change>`（`openspec_engine.py:483`/`:557`）。**同名同日即精确匹配**，`tests/test_dispatch_guard_hook.py:357-364` 就用同名 `p`/`p` 证明该分支生效。
  - 真实缺陷是"跨日期或改名即漏判"，不是恒不匹配。

### 遗漏 3 条（A 组发现，我核实确认）

1. **`guard-dispatch.mjs` 完全没有终态账本判定**（`rg "isTerminal|TERMINAL|DONE|PARKED|COMPLETE"` 零命中），而 `prepend-global-rules-reminder.mjs:180-193` 有 `TERMINAL = {DONE, PARKED, COMPLETE}` 并在 `:202` 使用。后果：**已完成/已搁置的计划在 24h 内仍持续为 `general-purpose` 降级授权**。这比 P1-12 的归档判定更直接，应并入 P1-12 一起修。
2. **`install.js:1860-1865` 是空循环**——循环体只有注释，没有实际移除逻辑。`thisPluginAgents`（`:1892`）取 `previousAgents ∪ deployedAgentNames` 再减 `stale`；而"源里已删且磁盘也没有"的名字既不在 `deployed` 也不在 `stale`，永久留在 `deployed-agents.json` 成幽灵条目。与注释意图相反。P2 级。
3. **`prepend-global-rules-reminder.mjs:199-200` 与 guard `:626` 是同一套"workspace 名 == archive 目录名"判定**，我上一轮只点了 guard 一处。


## 需修正的条目（我上一轮报错了）

### 修正 1：P0-3 严重度 P0 → P1

- 复核指出我漏看两处：`workflow_check.py:3212-3217` 对 `--workflow-domain` 按 `categories.json` 校验（非法 slug 直接 rc=2）；`zcode_dev_workflow.py:1734` 的 `build_dispatch_plan` 返回 `workflow_applicable` 布尔，`:1736-1746` 非工作域时置空 stages/trim，`:2283`/`:2294` 的 triage 文本也输出「工作流适配：是/否」。
- 主控核实：上述行号全部准确（已读 `:1725-1754`、`:2266-2295`、`:3208-3217`）。
- 结论：裸子串判定（`:2997`）确实存在，但合法路径有结构化校验，属"判定机制过宽"而非"必然失败"。**降 P1 成立。**
- 保留的真实风险：工作流域账本若粘贴了**降级 triage 的输出**（`:2283` 会打印「工作流适配：否（领域路由降级，无法判定）」），会静默跳过全部门禁。这条路径真实且可触发。

### 修正 2：P0-4 示例路径少一级 `..`

- 主控实跑：
  - `openspec/changes/../../evil` → `evil`（逃出 changes，**仍在仓库根内**）
  - `openspec/changes/../../../evil` → `..\evil`（才真正逃出仓库）
  - `archive/2026-12-04-../../target` → `openspec\changes\archive\target`（**不逃出**）
- 结论：**核心缺陷（无变更名校验）维持 P0**，但 `40-issues.md` 里 `new-change ../../evil` 与 `archive-change ../../target` 两个示例不准确，须改为 `../../../evil`，并说明 archive 目标侧因日期前缀吸收而不逃出。

### 修正 3：P1-4 根因行号报错

- 我上一轮写「`zcode_dev_workflow.py:616-625`（`_write_hits` 裸子串）」。**错**。
- 主控核实：`:623-624` 的 `_write_hits` 已改用 `_word_hit`（整词匹配），其 docstring 还明确批判裸子串是旧根因。
- 真正的裸子串在 `:1049-1051`：`HARD_WRITE = ("实现","开发","重构","改",...)`，`hard_write_hits = [s for s in HARD_WRITE if s in text]`——`"改" in "修改"` 命中，压过 `READONLY_CONTEXT` 的「分析」。
- 结论：现象成立（`classify_scale("不要修改任何文件，只做只读分析")` 返回 light），但**属已知取舍**（`docs/guard-fix-plan-v2.md:163` 已接受"只读误判 light，安全方向正确"），且我引用错了根因位置。**降 P2。**

### 修正 4：P1-3 行号 14 → 15，严重度 P1 → P2

- 主控核实：`templates/progress.md:14` 是 `## Overall Status`，`:15` 才是含 `PARKED` 的状态枚举；`:17` 的「PARKED 尤其不能省」准确。
- 命中数实为 2 处（`:15`、`:17`）。
- 影响被夸大：正常流程 S8 时 workspace 账本通常已删，会走 `.status.json` 分支（`:2360-2368`）；只有账本仍在或兜底选到别的账本才误 FAIL。**降 P2。**

### 修正 5：P1-11 严重度 P1 → P2

- dry-run 前 `mkdir` 确实存在（`:433` vs `:443`；`:556` vs `:562`），但与 CLI help 承诺矛盾属契约违反；实际危害仅"创建空目录"，无移动/覆盖/删除。**降 P2。**

## 维持原判的条目（复核确认成立）

| 编号 | 结论 | 复核要点 |
|---|---|---|
| P0-4 | 维持 P0 | 无变更名校验，路径穿越确定 |
| P0-5 | 维持 P0（比原描述更严重） | 实跑 `check_S6`：净模板 + 补一个 `### Task 1` 即 `has_fail=False`；Bug 规模下 `S3.BUG_EVIDENCE` 也直接 OK |
| P1-1 | 维持 P1 | 实跑 `_triage_has_domain_rows(templates/progress.md)` → `True`；空值行满足 S0.DOMAIN |
| P1-2 | 维持 P1 | `_plan_identity`/`_same_plan_identity` 存在但 `check_S4` 未调用；`discover_ledger` 兜底可拿错账本 |
| P1-5 | 维持 P1 | 实跑：`_phenomenon_as_nominal('线上白屏了，同时统计失败率')` → `True`，连带清掉「白屏了」 |
| P1-6 | 维持 P1 | 注释 `:505-508` 明写"只放无可歧义的完成态词"，表里却有 排查/定位/根因/一直/老是/总是/偶发——注释与实现矛盾；实跑 `classify_scale('排查方案的风险')` → bug |
| P1-7 | 维持 P1 | `rg` 确认 `_normalize_agent` 只有 `:1482` 一处调用；实跑带前缀账本：类型检查 OK 但 `IMPLEMENTER_IS_EXPERT` FAIL |
| P1-8 | 维持 P1 | 构造 Task 1/2 仅 Task 1 有 report，S5 全绿 |
| P1-9 | 维持 P1 | `_find_change_spec` 只 `return` 第一个；S8 遍历全部 capability，文档 `stage-S8:53/57` 要求逐能力 |
| P1-10 | 维持 P1 | 实跑同一文本：`openspec_engine` → `(1,3)`，`workflow_check` → `done=1/todo=1`；注释自称"口径一致"但实现不一致 |

## 主控补充核实（B 组未覆盖、我额外确认）

- **P0-5 的完整利用路径**：`S6.REVIEW_REPORT` 只校验 `review-<N>.md` 文件名存在（`workflow_check.py:2135-2139`），不读内容。所以"模板示例 + 一个空 `review-1.md`"即可过 G6，不需要真实审查内容。
- **P0-5 的 bug 分支**：`_bug_evidence_ok`（`:1171-1196`）用 `BUG_PLACEHOLDER_RE` 过滤占位词，`<代码逻辑 / 构建CI / ...>` 不被识别为占位，`meaningful` 长度 ≥3 即通过。
- **P1-4 的触发面**：`HARD_WRITE` 含单字"改"与"写"，任何含"修改/编写"的句子都会命中；`_write_hits` 的整词改造只覆盖了 `WRITE_SIGNALS`，未覆盖 `HARD_WRITE`——这是修复不完整，不只是"已知取舍"。

## 待补

- 安装器/守卫 9 条（P0-1、P0-2、P1-12~18、P2 MODE_RANK）的复核结果，A 组返回后追加。
