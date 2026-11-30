# zcode-expert-system 派发门禁审计：问题清单与解决方案

> **状态注记（v3.2.8，2026-11）**：本文的拦截方案已按 `docs/guard-fix-plan-v2.md` 落地
> （M1–M5）：A1 规模轴兜底、C3 stdin 形状 fail-closed、P1-2 审计断路器、HMAC v2 签名锚点
> + 账本 `plan_id` 双链 + 24h TTL + 项目根边界、C7 宿主优先级、`--doctor` 诊断与
> `mode.default` 注入均已实施并有测试覆盖。本文保留为**审计轨迹**，实现细节以
> `guard-fix-plan-v2.md`（含 §4.2/§4.4 的 v2 实现注记）与源码为准；两者冲突时以后者为准。
> `docs/guard-issues-and-fix-plan.md` 中「五项量化指标」无仓库内测试资产可复算，标注为不可复算。
>
> **终审轮 11 增补**：宿主判定改为显式（`ZES_GUARD_HOST` > 宿主 env > 宿主目录证据），
> 空 `~/.qoder` 不再抢走判定；`--doctor` 首行 MOUNTED + 逐宿主 `MOUNTED[zcode|claude|qoder]`
> 各读自己的证据；`mode.default` 取所有存在宿主的最严一档；`enforce` 前的
> `PROBE=ok` 以 `guard-probe.jsonl` 的 `guard_version` 为准。回归见
> `tests/test_review_round11_host_mount.py`。
>
> 审计对象：插件从主控到子代理的派发链路，包括 `Agent` / `Task` / `Workflow` 三类调用、会话账本与事后核对。
>
> 文档性质：审计与方案设计。本文不含修复动作，不替代实施 PR。
>
> 结论口径：已核实事实使用肯定句；未证实项显式标注，并给出核实方式。

# 文档目的与结论摘要

## 目的

本文回答三个问题：

1. 当前专家体系的派发约束漏在哪里，哪些漏洞已经实际发生。
2. Claude Code、ZCode、Qoder 三个宿主是否具备工具级拦截能力，能力边界分别是什么。
3. 用最小改动补上拦截与核对，方案由哪些文件、多少工作量构成，哪些失效模式仍然存在。

读者是项目维护者。文中不解释专家体系的基础概念，只保留判断所需的事实与证据。

## 30 秒结论

- **P0 已实际发生**：主控使用 `Workflow` 并行编排时，5 个执行体全部落为宿主默认子代理，没有任何一个属于插件注册的 363 个子代理。
- **P0 无工具级拦截**：`hooks/hooks.json` 与 `hooks/claude-hooks.json` 都只注册 `UserPromptSubmit`，提示词里的派发规则是自然语言，没有强制力。
- **P0 事后核对有缺口**：`scripts/workflow_check.py` 只校验 `implementer` 与 `reviewer`，`analyst` 与 `investigator` 的派发行没有白名单校验。
- **P1 两套注册表**：331 个专家名在 `experts.json`，32 个经理 slug 只在 `categories.json`；任何只查专家表的白名单会误杀全部经理派发。
- **P1 静态扫描不完备**：`Workflow` 的脚本体可以来自 `script`、`scriptPath`、`name`，只看 `script` 等于漏掉后两种。
- **P1 事后核对只查一致性**：检查读的是账本里主控自述的 `agent` 字段，查不出主控伪造。
- **三平台均支持 `PreToolUse`**：都具备 deny 三态与 `exit 2` 阻断；Qoder 官方明文承诺连 `bypass_permissions` 都能拦，Claude Code 与 ZCode 在这一项上未证实。
- **方案三层**：L1 提示词保留但降级为解释；L2 新增 `hooks/guard-dispatch.mjs` 在派发入口硬拦；L3 给 `workflow_check.py` 补 `S5.DISPATCH_SUBAGENT_TYPE`。
- **实施三步**：约 60 行 Python、约 290 行 JS/配置/测试、约 80 行安装校验与文档，共 9 个文件。
- **三个待决策**：Qoder 探针是否实测、`Workflow` 是条件放行还是一律禁止、旧设计文档第十节是否补适用范围澄清。

## 证据口径

- `file:line` 指向当前工作树中的实际位置。行号来自本轮审计，后续修改会导致偏移。
- 官方文档结论附 URL；本机实测结论附可复查的路径或字符串计数。
- 标记为「未证实」的结论不给肯定判断。表中「连 bypass_permissions 都拦」两处未证实项的核实方式：在对应宿主的 bypassPermissions 模式下构造一次 `PreToolUse` deny 探针，观察目标工具是否仍被调用。
- 本文不重复大段源码，只保留关键行号、字段名与判定分支。

# 一、背景：两轴路由与派发模型

## 1.1 两轴正交

插件用两条互相独立的轴决定一次任务怎么跑：

- **规模轴**：`zcode_dev_workflow.py`（仓库根 / 技能根），把任务分为只读、轻量、中、大、Bug，决定九阶段的裁剪方式。
- **域轴**：`scripts/zcode_expert_system.py`，把任务路由到 32 个一级分类与 331 个专家。

规模轴回答「跑几个阶段」，域轴回答「派给谁」。两轴结论在派发环节合流：阶段决定需要哪些角色，域路由决定每个角色用哪位专家。

## 1.2 九阶段与唯一声明源

九阶段为 S0–S8：分诊、设计、规格、计划、基线、实施、审查、交付、归档。

`config/workflow.json` 是唯一声明源，阶段定义、角色约束、门禁规则都从这里读取。脚本里出现硬编码的阶段语义，视为与声明源偏离。

## 1.3 363 个子代理

已部署的子代理分两类：

| 类别 | 数量 | 标识形态 | 注册位置 |
|---|---|---|---|
| 总经理 | 32 | slug `manager-<分类>` | `config/categories.json` 的 `manager` 字段 |
| 专家 | 331 | 中文显示名 | `config/experts.json` 的 `experts[].name` |
| 合计 | 363 | — | 两套注册表 |

这个「两套注册表」结构是问题 4 的来源：专家名与经理 slug 的交集为 0，任何单表白名单都不完整。

## 1.4 角色 × 专家二维派发

派发不是「一个任务一个代理」，而是「角色 × 专家」的二维组合。当前角色与约束如下：

| 角色 | 职责 | 声明约束 | 现有校验 |
|---|---|---|---|
| `orchestrator` | 阶段编排、任务分解 | 经理层 | 部分常量表，不含 manager 前缀 |
| `implementer` | 编码实施 | 必须是注册专家 | `S5.IMPLEMENTER_IS_EXPERT` |
| `reviewer` | 独立审查 | 必须是注册专家，且与实施者异域 | `S5.REVIEWER_IS_EXPERT` 一类检查 |
| `investigator` | 调查取证 | `dispatchable: true`、`read_only: true` | 无 |
| `analyst` | 只读分析 | `dispatchable: true`、`read_only: true` | 无 |

`config/workflow.json` 的 `roles` 明确给 `analyst` 与 `investigator` 标了 `dispatchable: true`，但代码侧没有对应的派发校验。这是问题 3 的直接来源。

## 1.5 证据分级与状态机

- 证据分 P1–P4 四级，用于阶段门禁与交付举证。级别越高，对可复算性的要求越高。
- 七态状态机约束阶段流转、失败回退与会话恢复；账本是状态机的输入之一。

本文不展开分级与状态定义，只使用两个与派发相关的事实：只读任务会裁掉 S1–S8，且只读任务不落派发账本。

## 1.6 派发链路上的三道关口

| 关口 | 位置 | 性质 | 现状 |
|---|---|---|---|
| 关口一 | `hooks/prepend-global-rules-reminder.mjs` 的 REMINDER | 自然语言提醒 | 存在，无强制力 |
| 关口二 | 工具调用入口（`Agent` / `Task` / `Workflow`） | 工具级拦截 | 不存在 |
| 关口三 | `scripts/workflow_check.py` 事后核对 | 一致性检查 | 存在，但不覆盖 analyst / investigator，且只读账本自述 |

三个 P0 正好对应三道关口的缺失：关口二完全为空，关口三覆盖不全，关口一被绕过时没有痕迹。

# 二、问题清单

## 2.0 严重度总表

| 编号 | 级别 | 问题 | 状态 | 主要后果 |
|---|---|---|---|---|
| 1 | P0 | Workflow 默认子代理绕过专家体系 | 已实际发生 | 5 个并行执行体全部非注册专家 |
| 2 | P0 | 完全没有工具级拦截 | 现存 | 软约束可被自我说服，无痕迹 |
| 3 | P0 | analyst / investigator 派发行无白名单校验 | 现存 | `role=analyst, agent=general-purpose` 可直接过检 |
| 4 | P1 | 专家白名单与经理白名单分属两套注册表 | 现存 | 单表白名单误杀全部 32 个经理 |
| 5 | P1 | Workflow 脚本来源不唯一 | 现存 | 只扫 `script` 会漏 `scriptPath` / `name` |
| 6 | P1 | 事后核对只能查一致性，查不出真实性 | 设计边界 | 账本自述与真实派发可以不一致 |
| 7 | P2 | 既有设计决议的适用范围需要澄清 | 文档债 | 后人会误认为 hook 拦截已被整体否决 |

## 问题 1【P0·已实际发生】Workflow 工具默认子代理绕过专家体系

### 现象

主控调用宿主内置 `Workflow` 工具做并行编排。脚本中的 `agent(prompt, {...})` 没有指定 `opts.agentType`。宿主回落为工作流默认子代理。UI 实际显示：

```
1 梳理  0/5 │ ● scan:gates      ccs-claude-pcee53d--deepseek-v4.1-flash[1m] · 0 tokens  19s
           │ ● scan:install    ccs-claude-pcee53d--deepseek-v4.1-flash[1m] · 0 tokens  19s
           │ ● scan:commands   ccs-claude-pcee53d--deepseek-v4.1-flash[1m] · 0 tokens  19s
           │ ● scan:roles      ccs-claude-pcee53d--deepseek-v4.1-flash[1m] · 0 tokens  19s
           │ ● scan:experts    ccs-claude-pcee53d--deepseek-v4.1-flash[1m] · 0 tokens
```

5 个执行体的标识全部是 `ccs-claude-pcee53d--deepseek-v4.1-flash[1m]`，没有任何一个显示为插件注册的经理或专家。

### 根因

`Workflow` 的 `agent()` 支持 `opts.agentType`，该字段从与 `Agent` 工具相同的注册表解析。不填就落到默认类型：

- Claude Code 的默认是 `default workflow subagent`。
- ZCode 的默认是 `zcode-workflow`。

两者都不在 `config/experts.json` 里，也不在 `config/categories.json` 里。默认值不是错误值，它只是「不属于专家体系」。脚本作者不写 `agentType` 时，宿主没有任何理由拒绝。

### 影响

- 并行编排完全脱离专家体系：没有领域路由，没有专家提示词，没有经理分解。
- 5 个执行体不产生 `## Dispatches` 行，事后核对看不到它们。
- 本次是只读扫描，后果限于分析质量；同一路径用于实施或审查时，等于用默认代理冒充专家。
- UI 上执行体显示为模型标识而不是专家名，这是最直接的可见证据。

### 证据

- UI 输出：上方的 5 行执行体标识。
- `Workflow` 的 `agent()` 选项定义：`opts.agentType` 可选，缺省由宿主决定。
- 默认类型名称：Claude Code 为 `default workflow subagent`，ZCode 为 `zcode-workflow`，均不在两套注册表中。
- 账本：本次 5 个执行体没有对应的 `## Dispatches` 记录。

## 问题 2【P0】当前完全没有工具级拦截

### 现象

- 在 `hooks/`、`.claude-plugin/`、`scripts/` 中检索 `PreToolUse` 与 `preToolUse`，零命中。
- `hooks/hooks.json`（ZCode）只注册 `UserPromptSubmit`，schema 为 `{type:"process", command, args[], timeoutMs, statusMessage}`。
- `hooks/claude-hooks.json`（Claude Code）只注册 `UserPromptSubmit`，schema 为 `{type:"command", command, timeout}`。
- `hooks/prepend-global-rules-reminder.mjs` 的 `REMINDER` 数组（约 69–83 行）是纯自然语言，没有判定与拒绝能力。

### 根因

现行设计把派发约束放在提示词层，假设主控会遵守。插件没有在工具调用入口做任何校验，因此约束强度等于提示词强度。

### 影响

- 软约束可被主控自我说服绕过，且不留拦截痕迹。
- `## Dispatches` 账本只记录主控愿意记录的内容；`Workflow` 内部的并行体不进账本。
- 事后核对看到的是「主控说它派了谁」，不是「宿主实际执行了谁」。
- 没有拒绝路径，就没有可观测的违规事件；审计只能靠人工比对 UI。

### 证据

- `grep -rn "PreToolUse\|preToolUse" hooks/ .claude-plugin/ scripts/` 零命中。
- `hooks/hooks.json` 与 `hooks/claude-hooks.json` 的事件列表均只有 `UserPromptSubmit`。
- `hooks/prepend-global-rules-reminder.mjs:69-83` 的 REMINDER 为自然语言数组。

## 问题 3【P0】analyst / investigator 派发行无白名单校验

### 现象

`scripts/workflow_check.py` 只挑出两类派发行做校验：

- `scripts/workflow_check.py:1310`：`impl_rows = [r for r in rows if r.get("role") == "implementer"]`
- `scripts/workflow_check.py:1644`：`rev_rows = [r for r in rows if r.get("role") == "reviewer"]`

全文没有 `== "analyst"` 或 `== "investigator"` 的派发校验。与此同时，`config/workflow.json` 的 `roles` 写着：

- `analyst: {dispatchable: true, read_only: true}`
- `investigator: {dispatchable: true, read_only: true}`

### 根因

校验实现只覆盖「会改代码」和「会做审查」的角色，默认只读角色不需要约束。这个默认与声明源冲突：声明源明确把两个只读角色标为可派发。

### 影响

- `role=analyst, agent="general-purpose"` 当前能直接过检。
- 只读任务恰恰是最容易绕过的一环：`trim_matrix.readonly` 会把 S1–S8 全部裁掉，不落账本、不建 workspace、没有 `## Dispatches`。
- 老板实际看到的 5 个 `scan:*` 执行体，正是「只读 + 无派发校验 + 默认子代理」三者叠加的同源表现。

### 证据

- `scripts/workflow_check.py:1310` 与 `:1644` 的角色过滤条件。
- `config/workflow.json` 的 `roles.analyst` 与 `roles.investigator` 字段。
- 全文检索无 `== "analyst"` / `== "investigator"`。
- 只读任务的阶段裁剪：`trim_matrix.readonly`。

## 问题 4【P1】专家白名单与经理白名单分属两套注册表

### 现象

- `config/experts.json` 的结构为 `{version, data_version, source, total_experts:331, experts:[{id,name,category,description,file,emoji,color,prompt_length}]}`。
- 331 个专家名与 `agents/expert-*.md` 的 frontmatter `name` 331/331 完全一致。
- 32 个经理 slug 只存在于 `config/categories.json` 的 `manager` 字段。
- `experts.json` 的专家名集合与 `categories.json` 的经理 slug 集合交集为 0。

### 根因

专家与经理是两类不同粒度的执行体，历史上分别注册。专家表用于域路由，经理表用于分类编排，没有统一的「可派发代理」视图。

### 影响

- 任何只查 `experts.json` 的白名单会误杀全部 32 个总经理派发。
- 反过来，只查经理 slug 会误杀 331 个专家。
- `scripts/workflow_check.py:400` 的 `ORCHESTRATOR_LABELS` 与 `:403` 的 `GENERAL_PURPOSE_AGENTS` 都不含 manager 前缀，无法作为完整白名单使用。
- 拦截脚本如果只看一张表，会把正常派发变成硬失败，逼主控寻找绕过路径。

### 证据

- `config/experts.json` 的 `total_experts:331` 与 `experts[].name`。
- `config/categories.json` 的 32 个 `manager` 字段。
- 两个集合的交集实测为 0。
- `scripts/workflow_check.py:400`、`:403` 的常量定义。

## 问题 5【P1】Workflow 脚本入口不唯一，静态扫描天然不完备

### 现象

SDK 类型定义 `sdk-tools.d.ts:2868-2896` 中，`WorkflowInput` 含四个字段：`script`、`scriptPath`、`name`、`args`。其中 `scriptPath` 与 `name` 的优先级高于 `script`。

脚本体因此有三种来源：

- `script`：内联脚本文本。
- `scriptPath`：指向脚本文件。
- `name`：引用已命名的工作流。

`args` 只传参数，不改变「正文也可以不在 `tool_input.script` 里」这一事实。

### 根因

只扫 `tool_input.script` 的实现假设了唯一入口。宿主允许文件与命名工作流时，这个假设不成立。

### 影响

- 在 `scriptPath` / `name` 场景下，扫描器读到 `undefined`。
- 如果实现把「无法分析」当成「无违规」，结果是 fail-open：最需要检查的调用被直接放行。
- 同一个漏洞在事后核对里也存在：账本不记录脚本正文，无法补偿。

### 证据

- `sdk-tools.d.ts:2868-2896` 的 `WorkflowInput` 字段与优先级。
- 方案 D1 的 Workflow 分支：`scriptPath` 或 `name` 存在时一律 deny。

## 问题 6【P1】事后核对只能查一致性，查不出真实性

### 现象

`scripts/workflow_check.py:1366` 起的 `S5.IMPLEMENTER_IS_EXPERT` 读取账本 `## Dispatches` 的 `agent` 字段。这个字段由主控填写。

### 根因

账本是主控自述，不是宿主执行记录。检查器没有独立的事实源可以对照。

### 影响

- 派了 `general-purpose`，却在账本写 `agent=软件架构师`，检查会判 OK。
- 这与 `docs/workflow-fusion-design.md:289` 的「子代理自述不可信」同源：自述与自述之间只能做一致性检查。
- 不能声称 L3 能查真实性。L3 的定位是发现「账本内部矛盾」与「缺证据」，不是证明派发发生过。
- 唯一实质兜底是 brief / report / changeset 三件可独立复算，`S5.DISPATCH_ORPHAN_REPORT` 已在做这件事。

### 证据

- `scripts/workflow_check.py:1366` 起的 `S5.IMPLEMENTER_IS_EXPERT`。
- `docs/workflow-fusion-design.md:289` 的「子代理自述不可信」。
- `S5.DISPATCH_ORPHAN_REPORT` 的现有实现。

## 问题 7【P2】既有设计决议的适用范围需要澄清

### 现象

`docs/workflow-fusion-design.md:229-276` 第十节记录了一次留档否决：

> `PreToolUse` 钩子拦截写盘工具 —— 钩子只看得到「某个工具调用」，看不到**调用者身份**。子代理与主控在宿主里是同一种执行体，钩子无法区分「主控自己写」与「implementer 子代理写」——拦截只能变成「一律禁止写盘」。

这段文字读起来像「hook 拦截已被整体否决」。

### 根因

那次否决针对的是**拦写盘**，问的是「谁在写」。本次方案拦的是**派发**，问的是「派给谁」。

关键区分：

| 维度 | 第十节的旧问题 | 本次的新问题 |
|---|---|---|
| 拦截对象 | 写盘工具（Write / Edit） | 派发工具（Agent / Task / Workflow） |
| 要回答的问题 | 谁在写 | 派给谁 |
| 判定依据 | 调用者身份，hook 拿不到 | `tool_input.subagent_type`，入参自带 |
| 是否需要识别调用者 | 需要，且做不到 | 不需要 |

`tool_input.subagent_type` 是工具调用入参的字段，不依赖调用者身份。旧裁决的论据在新场景下不成立。

### 影响

- 不补澄清，后人读第十节会认为「所有 PreToolUse 拦截都已被否决」，从而放弃本次方案。
- 这不是推翻旧裁决，而是补上它没有覆盖的场景。旧裁决对写盘拦截仍然有效。

### 证据

- `docs/workflow-fusion-design.md:229-276` 的第十节原文。
- 三平台 `tool_input` 字段：Claude Code、ZCode、Qoder 都把工具入参放在 `tool_input`，Qoder 官方文档明确列出该字段。

# 三、三平台能力对照

## 3.1 能力对照表

| 能力 | Claude Code | ZCode | Qoder |
|---|---|---|---|
| PreToolUse | ✅ | ✅ | ✅ |
| permissionDecision 三态 | ✅ | ✅ | ✅ |
| exit 2 阻断 | ✅ | ✅ | ✅ |
| 插件随包发布 hook | ✅ | ✅ | ✅ |
| 声明式 fail-closed | ✅ `onFailure:"block"` | ✅ `onError:"deny"` | ❌ 需脚本内保证 |
| 连 bypass_permissions 都拦 | ⚠️ 未证实 | ⚠️ 未证实 | ✅ 官方明文 |
| 读取 `tool_input.subagent_type` | ✅ | ✅ | ✅（字段名同为 `tool_input`） |

## 3.2 Claude Code

- `PreToolUse` 存在。本机 `bin/claude.exe` 中字符串计数：`PreToolUse` 427 次、`tool_input` 201 次、`tool_name` 555 次、`permissionDecision` 209 次、`hookSpecificOutput` 224 次。
- `AgentInput.subagent_type?: string` 是可选字段（`sdk-tools.d.ts:779`）。不填就落默认 agent，这是问题 1 的入口。
- matcher 支持按工具名匹配。本机已安装的 `claude-mem-cowork` 插件有真实实例：`"matcher": "Task|Agent"`，位置在 `~/.claude/plugins/cache/thedotmack/claude-mem-cowork/0.1.4/hooks/hooks.json:41`。
- 工具名有别名：`Task → Agent`。拦 `Agent` 同时覆盖旧名。
- 支持 hook 级 `onFailure: "block"`，可做声明式 fail-closed。
- deny 写法：stdout 输出 `{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"..."}}`，可配合 `exit 2` 双保险。

## 3.3 ZCode

- 插件级 hook 真实存在。`~/.zcode/cli/plugins/cache/zcode-plugins-official/example-plugin/0.3.0/hooks/hooks.json` 注册了 `"PreToolUse"`，matcher 为 `"Bash|Write|Edit"`，schema 与现有 `hooks/hooks.json` 同构。
- 运行时 `D:/Programs/ZCode/resources/glm/zcode.cjs` 中 `permissionDecision:"deny"` 存在，`exitCode===2` 存在。
- 支持 hook 级 `onError: "deny"`。PreToolUse 失败即阻断。
- 需要纠正一个误判：本机 `~/.zcode/cli/config.json` 的 hooks 只有 `UserPromptSubmit` 且 `enabled:false`。那是**用户级配置**，不代表插件级能力。插件可以随包声明 PreToolUse。

## 3.4 Qoder

官方文档：`https://docs.qoder.com/cli/hooks` 与 `https://docs.qoder.com/cli/permissions`。

- `PreToolUse` 完整支持，matcher 匹配工具名，含 MCP 名 `mcp__server__tool`。
- 输入字段：`tool_name`、`tool_input`、`tool_use_id`、`session_id`、`cwd`。
- `exit 2` 阻断有效，stderr 回传给 Agent。
- `hookSpecificOutput` 三态：`permissionDecision` 为 `allow` / `deny` / `ask`，另有 `permissionDecisionReason`、`updatedInput`、`additionalContext`。
- 插件随包发布支持：`hooks/hooks.json` + `${QODER_PLUGIN_ROOT}` 环境变量。实例见 `~/.qoder/plugins/cache/qoderapp-bundler/qoder-context/1.0.113.b4ed8a90/hooks/hooks.json`，该插件注册了 7 个事件。
- 配置三层合并：`~/.qoder/settings.json` + `${project}/.qoder/settings.json` + `${project}/.qoder/settings.local.json`。
- **qoder-cn 现况（v3.2.7 记录，v3.2.8 更新）**：Qoder 国内版家目录为 `~/.qoder-cn`（宿主注入 `QODER_HOME` 时以其为准）。安装器 `resolveQoderDir`、`context/context-manager.py`、`hooks/guard-dispatch.mjs` 均已支持「无 `QODER_HOME` 时自动探测 `~/.qoder-cn`」；实测 `~/.qoder-cn/settings.json` 的 `UserPromptSubmit` 与 `PreToolUse` 均被加载执行（依据 `~/.qoder-cn/logs/.../qodercli.log` 的 `source="user"` 记录）。上文 `~/.qoder` 路径对国际版仍适用。**v3.2.8 起守卫的目录优先级与安装器统一为「两目录并存优先 `~/.qoder`，否则 `~/.qoder-cn`」（C7）**——此前守卫优先 cn，会把审计写到安装器没碰的目录。
- 最强承诺，官方原文：

> Hook permission decisions have **higher priority** than permission modes — even in `bypass_permissions` mode, a PreToolUse hook returning `deny` will still block execution. This provides an unbypassable interception capability for organization-level security policies.
>
> 来源：`https://docs.qoder.com/cli/hooks`

- 执行顺序：Hook PreToolUse（allow/deny 短路）→ 权限管线 → 若 ask 则 PermissionRequest → 运行时消费。
- 唯一缺口：外部 hook 配置字段白名单为 `type, command, url, if, matcher, timeout, async, asyncRewake, once`，没有 `onError` / `onFailure`。fail-closed 只能靠脚本内部保证「任何异常路径都 exit 2」。

## 3.5 对照结论

- 三家都具备工具级拦截的三件套：`PreToolUse`、deny 三态、`exit 2`。跨平台统一脚本可行。
- 声明式 fail-closed 只有 Claude Code 与 ZCode 提供；Qoder 必须把 fail-closed 写进脚本。
- 「连 bypass_permissions 都拦」目前只有 Qoder 有官方明文。Claude Code 与 ZCode 保持未证实，不写入承诺。
- 三家都能读到 `tool_input.subagent_type`，因此「派给谁」的判定可以共用一套逻辑。

# 四、解决方案

## 4.1 防线分层与设计原则

方案分三层，各层职责不重叠：

| 层 | 位置 | 职责 | 失败后果 |
|---|---|---|---|
| L1 | `prepend-global-rules-reminder.mjs` | 解释规则、提示正确专家名 | 少一条提示 |
| L2 | `hooks/guard-dispatch.mjs` | 工具调用入口硬拦 | 见 4.6 的 fail-closed 设计 |
| L3 | `scripts/workflow_check.py` | 事后一致性与证据核对 | 漏掉账本矛盾 |

设计原则：

1. 门禁必须放在唯一必经点。派发一定经过工具调用，所以拦截放 `PreToolUse`，不放提示词。
2. 白名单必须完整。专家表与经理表取并集，不使用常量前缀表。
3. 能判断时必须给出判断；判断不了时不得假装安全。这是 4.6 的核心。
4. L3 不承担真实性证明。它查一致性，不查「宿主实际执行了谁」。

## 4.2 D1：统一拦截脚本 `hooks/guard-dispatch.mjs`

新增文件，约 150 行。职责单一：判断本次工具调用是否构成非注册专家派发。

### 判定流程

```text
读 stdin JSON（三平台字段同构：hook_event_name / tool_name / tool_input）
若 tool_name ∉ {Agent, Task, Workflow} → exit 0（不读盘、不解析，零开销）

若 tool_name ∈ {Agent, Task}：
  取 tool_input.subagent_type
  为空/缺失                        → DENY（缺省即默认子代理）
  剥前缀 "zcode-expert-system:" 后 ∈ 白名单 → ALLOW
  == "general-purpose"             → 读账本 Scale：light/readonly → ALLOW（附 reason）
                                      否则 → DENY
                                      读不到账本 → 按非 light 处理（DENY）
  其他                              → DENY（附 difflib 近似名提示）

若 tool_name == "Workflow"：
  tool_input.scriptPath 或 tool_input.name 存在 → DENY（拿不到脚本正文，无法分析）
  tool_input.script 存在 → 检查每个 agent( 调用是否显式带字面量 agentType
                            且值 ∈ 白名单；任一不满足 → DENY
  仅有 resumeFromRunId → ALLOW（续跑沿用首次已校验脚本）
```

### 白名单数据源

两个来源，必须取并集：

- `config/experts.json` 的 `experts[].name`，331 个。
- `config/categories.json` 的 `manager` 字段，32 个。

### 实现约束

1. 路径探测照抄 `hooks/prepend-global-rules-reminder.mjs:39-56` 的双候选形态：源码仓库为 `<root>/config`，插件缓存为 `<root>/skills/<name>/config`。两份都探测，取存在的那个。
2. **绝不读 `tool_input.prompt`**。该字段承载用户原始输入，含凭据与个人数据的风险不可控。守卫只读 `subagent_type` 与 `script`。
3. 白名单比对用集合精确匹配，不用正则拼接。专家名如 `SRE (站点可靠性工程师)` 含括号，最长 22 字符，无冒号；正则拼接会引入转义与边界问题。
4. 同时接受带前缀与裸名两种形式。宿主注册名可带 `zcode-expert-system:` 前缀，账本里可写裸名，两种形态都视为同一专家。
5. **域路由无专家时 fail-closed（D8，2026-11-30 老板拍板）**：`zcode_dev_workflow.py`（仓库根 / 技能根）不再产出 `general-purpose` 降级锚点——无专家即置 `blocking`（`degraded=true` 三件套），既不派 `general-purpose`，也不落实施锚点。机械任务（纯格式转换/批量执行）由主控直接执行，`AGENTS.md` 已允许，不需要经由通用代理。因此守卫对 `general-purpose` 的判定没有「插件侧合法降级」这条豁免可依赖：`scripts/workflow_check.py` 对 light 规模的 soft 只是对**历史/手写派发行**的容忍，不是放行契约。守卫不能为一条已经不存在的降级路径留后门。

### 拒绝输出

- stdout 输出 `{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"..."}}`。
- 同时 `exit 2` 作为双保险。Qoder 的 stderr 会回传给 Agent，Claude Code 与 ZCode 的 `exit 2` 也生效。
- reason 只包含：违规类型、收到的 `subagent_type`、白名单近似名、正确做法提示。不包含 prompt 内容。

### 已知边界

- `script` 内的 `agentType` 做文本级检查。变量插值、条件分支、字符串拼接无法静态求值。方案选择「非字面量即拒绝」，把这类写法变成不合规，而不是漏检。
- `scriptPath` / `name` 一律拒绝。宿主没有提供读取脚本体内容的稳定输入字段，守卫不做二次读盘。

## 4.3 D2：三份配置文件

| 平台 | 文件 | 关键字段 |
|---|---|---|
| Claude Code | `hooks/claude-hooks.json` 增加 `PreToolUse` 段 | `type:"command"`、`timeout`（秒）、`onFailure:"block"`、`matcher:"Agent|Task|Workflow"` |
| ZCode | `hooks/hooks.json` 增加 `PreToolUse` 段 | `type:"process"`、`args[]`、`timeoutMs`、`onError:"deny"`、`matcher:"Agent|Task|Workflow"` |
| Qoder | 新增 `hooks/qoder-hooks.json` | `type:"command"`、`timeout`（秒）、`matcher`；无 onError，靠脚本内 exit 2 |

三份配置的 matcher 都同时包含 `Task` 与 `Agent`，覆盖工具名别名。

## 4.4 D3：`scripts/workflow_check.py` 新增检查项

新增 `S5.DISPATCH_SUBAGENT_TYPE`，约 60 行。

判定规则：

- 从 `## Dispatches` 的**全部 role** 取 `agent`，包括 `analyst` 与 `investigator`。
- 剥掉 `zcode-expert-system:` 前缀后，必须属于（`experts.json` 的专家名 ∪ `categories.json` 的经理 slug）。
- `general-purpose` 仅在 light 规模或 `degraded=True` 时降为 WARN；其余情形判 FAIL。

复用现成构件：

- `_load_experts()`：`scripts/workflow_check.py:421`。
- `_parse_dispatches()`：`scripts/workflow_check.py:483`。
- `Report.enforce_reasons()`：`scripts/workflow_check.py:116`。
- 新增 `_load_managers()`：读 `categories.json`，约 8 行，沿用同款缓存与「读不出返回 None」语义。

三态分流照抄 `scripts/workflow_check.py:1367-1417`：

| 情形 | 判定 | reason |
|---|---|---|
| 无派发行 | SKIP | `inapplicable:no_dispatch_rows` |
| 注册表读不出 | FAIL | `malformed:experts_unreadable` |
| 存在违规 | FAIL | `missing:unregistered_subagent` |

定位说明：这个检查补的是 L3 的覆盖面，不替代 L2。它读账本，因此仍然只能查一致性。问题 6 的边界不变。

## 4.5 D4：测试

新增 `tests/test_dispatch_guard_hook.py`，约 120 行。以子进程方式向守卫注入 stdin JSON，断言 `exit code` 与 stdout 的 `permissionDecision`。

必须覆盖的用例：

| 用例 | 期望 |
|---|---|
| 白名单专家名 | ALLOW |
| 未注册名称 | DENY |
| 缺 `subagent_type` | DENY |
| `general-purpose` + Scale=light | ALLOW（附 reason） |
| `general-purpose` + Scale=medium | DENY |
| manager slug（如 `manager-backend-architecture`） | ALLOW，不被误杀 |
| 带 `zcode-expert-system:` 前缀 | ALLOW |
| 裸名 | ALLOW |
| `Workflow({scriptPath})` | DENY |
| `Workflow({name})` | DENY |
| `script` 内 `agent()` 缺 `agentType` | DENY |
| `script` 内 `agentType` 为变量插值 | DENY，并标记为已知限制（F4） |
| 非派发工具（如 `Read`） | exit 0，零解析 |

测试同时断言 deny 的 JSON 结构与 `exit 2` 双保险都存在。

## 4.6 D5：fail-open 与 fail-closed 的分层判断

现有 `prepend-global-rules-reminder.mjs` 的契约是 fail-open：读配置失败就静默跳过。对**提效型 hook** 这是正确取舍，注入失败最坏是少一条提示。

**拦截型 hook 的失败后果不同**：fail-open 等于「校验器崩了 → 全部放行」。所以不能沿用同一个契约。

正确做法是分层：

1. **平台层声明 fail-closed**：Claude Code 用 `onFailure:"block"`，ZCode 用 `onError:"deny"`。Qoder 没有这两个字段，这一层缺失。
2. **脚本内部对可判断情形给出判断**：读不到白名单时，对 `Agent` / `Task` / `Workflow` 调用 **deny**，与 `scripts/workflow_check.py:1379` 的 `malformed:experts_unreadable` 判 FAIL 口径对齐。
3. **对无关工具零逻辑**：`tool_name` 不属于三个派发工具时立即 `exit 0`，不读盘、不解析、不产生副作用。
4. **Qoder 的兜底**：matcher 已经限定只有三个派发工具会触发该 hook。因此 stdin 不可解析、脚本抛异常、白名单读取失败，都可以安全地 `exit 2`，不会误伤其他工具。

一句话原则：**能判断时必须给出判断（哪怕判断是放行）；判断不了时不得假装安全。**

# 五、失效模式清单

| # | 情形 | 为什么仍会漏 | 兜底 |
|---|---|---|---|
| F1 | hook 未安装/版本旧/插件未启用 | 拦截依赖宿主加载配置 | 安装器加「回读生效 hook 列表」校验；`workflow_check.py --self-check` 加一项；L3 事后核对永远保留 |
| F2 | `Agent(subagent_type="general-purpose")` | 内置类型，调用会成功 | guard 读账本 Scale 判定；读不到按非 light 处理 |
| F3 | `Workflow({scriptPath})` / `{name}` | 拿不到脚本正文 | 一律 deny |
| F4 | `agentType` 变量插值 / 条件分支 | 文本级检查无法求值 | 要求显式字面量，否则 deny，把「插值」变成「不合规」而非「漏检」 |
| F5 | `resumeFromRunId` 续跑 | 只给 run id，不给原脚本 | ALLOW + 记录 run id 供人工审计；若首次调用发生在加固前则无法追溯 |
| F6 | 主控伪造账本 | L3 查的是账本自述 | **已知不可解**。唯一实质兜底是 brief/report/changeset 三件可独立复算，`S5.DISPATCH_ORPHAN_REPORT` 已在做 |
| F7 | 只读任务不落账本 | `trim_matrix.readonly` 把 S1–S8 全裁 | guard 的 Agent 分支不依赖账本 |
| F8 | 专家名含括号/特殊字符 | 正则拼接易误判 | 集合精确匹配 |
| F9 | `Task` 旧名 | 只拦 Agent 会漏 | matcher 同时含 `Task` |
| F10 | Qoder 无声明式 fail-closed | 缺 `onError` 字段 | 脚本内任何异常路径都 exit 2 |
| F11 | ZCode 用户级配置 enabled:false | 不代表插件级能力 | 文档中明确区分用户级与插件级 |

补充说明：

- F6 是唯一不可解的失效模式。其余各项都有工程兜底，但兜底强度不同：F1、F10 依赖分发与脚本质量，F3、F4 以牺牲部分写法自由度换取确定性，F5 只能事后追溯。
- F7 说明为什么 guard 的 Agent 分支不能依赖账本：只读任务根本不会产生账本行。`general-purpose` 的 Scale 判定在账本缺失时按非 light 处理，这是有意的保守选择。
- F11 是文档问题，不是能力问题。ZCode 插件级 PreToolUse 已由真实插件实例证明。

# 六、实施计划

| 步骤 | 内容 | 文件数 | 预估行数 | 依赖 |
|---|---|---|---|---|
| 第一步 | `workflow_check.py` 补 `analyst`/`investigator` 白名单校验 + `_load_managers()` | 1 | ~60 | 无，纯 Python |
| 第二步 | `hooks/guard-dispatch.mjs` + 三份配置 + 测试 | 5 | ~290 | 第一步的白名单口径可复用 |
| 第三步 | 安装器回读校验 + `--self-check` 新增项 + 文档修订 | 3 | ~80 | 前两步完成 |

排序理由：

1. **第一步是存量漏洞，零平台依赖，改动最小。** 它立即堵住 `analyst` / `investigator` 的过检路径，并且不引入任何宿主差异。
2. **第二步才有「拦不拦得住」的问题。** 守卫需要三份配置与一套测试，工作量大，但白名单口径与第一步一致，跨语言同口径复用。
3. **第三步防「装了没生效」。** hook 的分发与启用是独立故障面，必须有回读校验，否则前两步的成果无法证明已生效。

完成定义：

- 第一步：`role=analyst, agent=general-purpose` 在非 light 账本中判 FAIL；manager slug 不被误杀。
- 第二步：测试用例全部通过；三平台配置文件均能被对应宿主 schema 接受；deny 输出结构符合 4.2。
- 第三步：安装后能回读出生效的 `PreToolUse` 列表；`--self-check` 能报告守卫是否存在且可执行。

# 七、待决策事项

## 7.1 Qoder 探针是否实测

**决策内容**：是否实际做一次 `exit 2` 探针，验证 Qoder 的阻断行为与 `bypass_permissions` 承诺。

- 选择实测：能证实官方文档与本机版本一致，代价是修改 `~/.qoder/settings.json`，需先备份。
- 选择不实测：依赖官方文档，零改动，但 Qoder 分支的 fail-closed 信心停留在文档层。

**影响**：决定 4.6 第 4 条是否需要附实测证据，以及三平台对照表中 Qoder 的「官方明文」是否升级为「本机证实」。

## 7.2 Workflow 是封还是放

**决策内容**：`Workflow` 工具采用哪种策略。

- **有条件放行（D1 当前选择）**：要求每个 `agent()` 显式带字面量 `agentType`，且值在白名单内。保留并行编排能力，代价是 F3、F4 的静态扫描边界。
- **一律 deny**：所有并行调查改用 `Agent` 串行或分批派发。最彻底，没有脚本正文分析的盲区，代价是失去只读调查的并行能力，耗时与上下文成本上升。

**影响**：决定 D1 的 Workflow 分支、D4 的测试用例，以及只读调查的执行方式。两种策略不能混用，否则守卫行为不可预测。

## 7.3 旧设计文档是否补适用范围澄清

**决策内容**：是否在 `docs/workflow-fusion-design.md` 第十节补写适用范围说明。

- 选择补写：明确「旧否决针对写盘拦截，不覆盖派发拦截」，后人不会误读。
- 选择不补：零文档改动，但第十节的字面结论会持续与本次方案冲突。

**影响**：纯文档债，不影响代码。不补的代价是下一次审计会重复讨论同一个问题。
