# ZCode Expert System v3.3.0 - ZCode 专家体系

[English](README.md) · **简体中文**

## 📋 项目简介

**ZCode Expert System** 是**同时适配 ZCode、Claude Code 与 Qoder Desktop 的专家体系**，基于 [dsh-agency-agents](https://github.com/MichengAI/dsh-agency-agents) 的 331 位专家完整人格提示词，实现**两轴正交路由**：规模轴决定流程走多长，域轴决定派哪位专家。

同一个包可部署到三个平台。ZCode 读取 `.zcode-plugin/` 与 `hooks/hooks.json`，Claude Code 读取 `.claude-plugin/` 与 `hooks/claude-hooks.json`，Qoder 使用用户级 Skill / Commands / Agents，并把 Hook 合并进 `settings.json`。三侧完全隔离——安装到任一侧都不会修改另外两侧。

| 平台 | 清单 | 钩子配置 | 子代理位置 | 派发名 |
|---|---|---|---|---|
| ZCode | `.zcode-plugin/plugin.json` | `hooks/hooks.json`（`type: process`） | `~/.zcode/agents/` | `后端架构师`（中文裸名） |
| Claude Code | `.claude-plugin/plugin.json` | `hooks/claude-hooks.json`（`type: command`） | 插件内 `agents/` | `zcode-expert-system:后端架构师`（限定名） |
| Qoder Desktop | 用户级目录 + 部署清单 | `~/.qoder/settings.json` → `UserPromptSubmit` + `PreToolUse` 守卫 | `~/.qoder/agents/` | `后端架构师`（中文裸名） |

## 🆕 v3.3.0 更新要点

> v3.3.0 是累积发布：包含下方 v3.2.7 / v3.2.8 的全部加固 **加上** 2026-12-01 修复轮
> （宿主判定、签名 v3、路由判据、Qoder 记录层、CLI 收敛——见「v3.3.0 修复轮」章节）。

- **规模轴 fail-open 修复（A1）**：`classify_scale` 原先英文写动词表为零、且把「未命中写
  信号」解释成 `readonly`（系统里特权最大的一档）。现补英文动词表 + 整词匹配
  （`_word_hit`）、补齐缺失中文动词，兜底改为 `light` 而非 `readonly`。纯疑问句
  （有疑问标记、无写信号）仍留 `readonly`；`reasons` 记录 `fallback=` 依据，每次降级
  都可解释。
- **守卫契约与文档一致（C3 / P1-2）**：空、纯空白、不可解析、非对象、缺 `tool_name`
  五种 stdin 不再被归一成 `{}`（曾静默 rc=0 放行）；enforce 一律 deny
  （`unparsable_stdin`），只记 `input_shape` + `stdin_len`（绝不记正文）。审计写失败不再
  被 `catch {}` 吞掉：重试 → 侧车 → 单行 stderr → 计数，enforce 连续 3 次失败触发断路器
  （`audit_unavailable`），下一次写成功自动恢复。
- **锚点加固**：HMAC-SHA256 签名锚点（canonical v2/v3：light/readonly 为 v3 并携带
  `degrade_scope`，其余 v2；含 `project_hash` 与 `agent`）、
  账本 `plan_id` 双链、24h TTL、以项目根为搜索边界（替代 `depth<8`）、密钥宿主候选顺序
  `~/.qoder` 在 `~/.qoder-cn` 之前（与安装器一致，C7）。
- **路由/证据修复**：`weak_single`（单个 2 字关键词命中）现在强制语义复核，不再因置信度
  恰好等于 0.5 阈值被静默采信（B2）；Bug 证据段拒绝占位语填满并要求最小信息量（D4）。
- **挂载面**：`node hooks/guard-dispatch.mjs --doctor [--host=zcode|claude-code|qoder]`
  （等价 `python zcode_dev_workflow.py doctor`）只读输出，**首行 MOUNTED**，随后逐宿主
  `MOUNTED[zcode|claude|qoder]`（各读自己的证据，Qoder 的安装不再替 ZCode 作证）、
  `HOST` / `HOST_SOURCE`（`explicit|legacy`）/ `TARGET_HOST`、`PLUGIN_ROOT` / `HOOK_FILE` /
  `MODE` / `MODE_SOURCE` / `MODE_DEFAULT_PATH` / `AUDIT_DIR` / `KEY` / `PROBE` +
  `PROBE_SUPPORTED`。安装器写用户级 `mode.default`（缺省 `shadow`，**已存在不覆盖**）并生成
  `guard.key`；`PROBE=ok` 要求 `guard-probe.jsonl` 有 `guard_version` 匹配的行，只声明
  `SessionStart` 仍是 `degraded`。宿主判定改为显式：`ZES_GUARD_HOST` 优先，其次宿主 env
  （`ZCODE_*` / `CLAUDE_*` / `QODER_*`），最后看宿主目录证据——空的 `~/.qoder` 再也不能
  抢走判定。

v3.2.7 基线（三宿主 `PreToolUse` 守卫、qoder-cn 探测、证据发射）保持不变，v3.2.8 是把同一
份契约收紧。

## 🩹 v3.3.0 修复轮（2026-12-01，全功能测试驱动）

> 依据：`docs/fulltest-prompt-pack-v3.2.8.md`（A 33 / B 10 / C 22 / D 5 卷）+ 两位独立专家复核。

**守卫与部署**

- **宿主判定（P0）**：`HOST_ENV_SIGNALS` 顺序改为 `zcode > qoder > claude-code`，zcode 补
  `ZCODE_SESSION_ID` / `ZCODE_RUNTIME_ENV` / `ZCODE_APP_VERSION`。修前 ZCode 会话（注入
  `CLAUDE_PROJECT_DIR` 但无 `ZCODE_PLUGIN_ROOT`）被系统性误判为 `claude-code`，审计落
  `~/.claude`、默认 `doctor` 报 `MOUNTED=false`。修后本会话实测 `HOST=zcode`、
  `MOUNTED=true`、审计落 `~/.zcode`。
- **降级闸门绑定（P1-2 / BP-18）**：签名升级到 **v3**，`degrade_scope=general-purpose` 进入
  HMAC canonical 尾部。`general-purpose` 降级只认「v3 + 该字段 + light/readonly + plan_id
  双链 + project_hash」；**旧 v2 锚点仍可验签（专家派发不受影响）但不再为降级背书**，
  拒绝码 `degrade_scope_missing`。重跑 `plan` 即生成 v3 锚点。
- **`doctor --strict`（P3-8）**：新增可选参数，`STRICT=pass/fail` + 失败 `rc=2`；默认输出与
  退出码完全不变，供 CI/安装验收使用。

**路由与规模**

- **元语境短语分档（P2-2）**：强元语境词（两轴路由 / 专家体系 / 路由准确率 / 路由误判 /
  词元路由）命中即 cap；弱词（路由机制 / 路由算法 / 路由策略 / 路由分类）**需与插件语境词
  共现**才 cap。修前无条件 cap 会把「BGP 路由策略调整」「静态路由策略」「分析 OSPF 的路由
  机制」等真实网络任务从 0.75~1.0 压到 0.45。
- **`weak_single` 27 域白名单**：`weak_single`（只命中单个 2 字关键词）原先因按字符数计权
  而等价于「中文双字词天生受罚」，把「静态路由」「等保」「发票」「微调」「固件」等真实
  任务全部硬阻断。现改为「强词白名单 × 域内语境共现」，**27 域 / 124 个强词**开表，5 域
  （hr / paid-media / product-management / data-knowledge / agent-governance）明确不开表。
  豁免**只解除硬阻断**：`confidence` 仍封顶 0.5，`semantic_selection_required` 仍为 True，
  B2 初衷完整保留。语境匹配走 `_keyword_hits`（ASCII 整词边界），避免 `src`/`k8s`/`sql`
  误命中 `special`/`demand`/`compose`。
- **文本可见性（P2-1 / P3-1）**：`triage` 文本输出在候选判平（`score_tied`）或有
  `routing_warning` 时打印判平候选与告警（修前 conf=1.0 + 并列候选只显示 top1）；
  文件数/多模块/兜底分支的 `reasons` 补「观测到写信号（…），意图未确认」，使
  `fallback=write_signal` 可回溯。
- **低置信只读文案**：`blocked_low_confidence` 的补救指引改为真实可用路径——改判后
  **按白名单直派**（`build_dispatch_for_expert` 取 `subagent_type`，无锚点），并明示
  「改判后重跑 plan 不会产锚点」（`plan` 无专家覆盖入参）。

**其他**

- **Qoder 智能体记录层**：卸载由「归档」改为**直接删除**（`DELETE FROM agent_profiles`）。
  Qoder 的智能体列表读 `%APPDATA%/<app>/main.sqlite` 的 `agent_profiles`，只删
  `~/.qoder*/agents/*.md` 会留下「定义文件已在外部删除」的幽灵条目。现在卸载流程
  `[0/4]` 先删记录（失败即中止，不会出现「文件删了记录还在」），安装侧同步恢复/清理。
- **CLI 公开面收敛**：只保留 `install` / `uninstall` 两个命令（本地
  `node bin/cli.js` 与 npm `zcode-expert-system` 两种调用形式），平台选择在交互
  菜单内完成；`--targets` 等脚本化参数仅保留在内部脚本用于脚本间委托，不再对外文档化。
- `openspec_engine.py` 归档备份清理失败不再误报归档失败（输出 `warnings`，`rc=0`）。
- 测试包 `docs/fulltest-prompt-pack-v3.2.8.md` 修正 6 处文档漂移（`add-on` 词边界、
  两行式 `## Scale`、一次 plan 1~2 份锚点、`--host` 白名单、顶层 `agent` 字段、
  零票断言），并新增 `add-on` 行为锁定测试。

## 🏗️ 架构设计

### 系统概述

ZCode Expert System v3.3.0 是适配 ZCode、Claude Code 与 Qoder Desktop 的专家路由系统。它承载来自 [dsh-agency-agents](https://github.com/MichengAI/dsh-agency-agents) 的 331 位专家完整人格提示词，并融合 **Superpowers 工程能力体系** 与 **OpenSpec 规格驱动开发体系**。插件采用**两轴正交路由**：

| 轴 | 回答问题 | 实现 |
|---|---|---|
| **规模轴** | 走不走流程、走多长 | `zcode_dev_workflow.py` → 只读/轻量/中任务/大任务/Bug，决定 `trim_matrix` 与 `minimum_gates` |
| **域轴** | 派哪位专家 | `zcode_expert_system.py` → 32 大类 → 331 位专家，决定 `subagent_type` |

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
       32 大类 → 331 位专家                                 │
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
│  32 个一级大类                  │
└──────────┬──────────────────────┘
           │
           ▼
┌─────────────────────────────────┐
│  第二层：领域总经理（32 个）     │
│  负责任务分解与专家派发          │
│  由 slug `manager-<分类>` 派发   │
└──────────┬──────────────────────┘
           │
           ▼
┌─────────────────────────────────┐
│  第三层：领域专家（331 位）      │
│  已注册为宿主子代理             │
│  由专家中文显示名派发           │
└─────────────────────────────────┘
```

**派发流程**：

1. **任务分类** → 归类为 32 个一级大类之一（`zcode_expert_system.classify_task_detailed`）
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

### 规模轴信号词（本轮修复）

| 修复点 | 说明 |
|---|---|
| **写操作信号** | `WRITE_SIGNALS` 补入「变更 / 改变」：「数据模型变更」「接口变更」判为 `large`，不再误判只读 |
| **搭建 / 建设（N-NEW-1）** | `WRITE_SIGNALS` 补入「搭建 / 建设」：「搭建一个博客系统」「建设一个数据中台」不再误判只读（此前仅登记于 `FEATURE_CONTEXT` 与 `NEW_BUILD_VERBS` 两张语境/守卫表，主表缺席——与「变更」缺陷同族）；`NEW_BUILD_VERBS` 同步补「建设」并提升为模块级常量供表间一致性校验锚定 |
| **复合执行形态（N-NEW-2）** | `WRITE_SIGNALS` 补入「处理一下 / 处理下 / 应急响应 / 事件响应 / 处置一下 / 处置下」：「处理一下这个报错」「JWT令牌泄漏应急响应处理」等执行任务不再误判只读。裸「处理 / 处置」刻意不收——「怎么处理这个报错」（询问）会失守；新词均不进 `HARD_WRITE`，评审请求（「帮我看看这个搭建方案合理吗」）仍判只读 |
| **混合任务主诉** | 按诉求出现的位置定主诉：「修复...bug，顺便增加日志」判 **Bug**；「增加修复后的日志采集功能」判**非 Bug** |
| **表间一致性校验** | `tests/test_p4_consistency.py` 新增三表一致性测试：`NEW_BUILD_VERBS` / `FEATURE_CONTEXT`（名词豁免外）的实施动词必须在 `WRITE_SIGNALS` 登记（或显式豁免留档）；历次实证缺陷动词（变更/改变/搭建/建设）为种子锚——再缺主表必红 |
| **领域路由补词** | `frontend-client` 词表补「博客」：「搭建一个博客系统」不再因泛化词噪声决胜误路由 hr（conf=0.0268） |
| **解释意图（批次 1）** | 「说明/解释/讲解/对比/是什么/区别」优先判只读；纯现象 Bug 不再单独成案，「说明 Bug 与失败的区别」不再误判 Bug |
| **修复自证（批次 1）** | 只有「修复」动词、没有第二个故障信号时不再判 Bug：「说明修复流程」「修复 README 错别字」不再进根因流程；「修复登录接口的鉴权 bug」仍判 Bug |
| **元语言引号（批次 1）** | 引号内 ≤12 字且不含实施动词的短标签不参与信号：「说明 “Bug/失败” 的判定」判只读；「修复「登录页」白屏」仍判 Bug |
| **margin 置信度（批次 2）** | `confidence = 绝对证据 × top1-top2 margin`：单 2 字关键词最高 0.5，真并列最高 0.45；不再“最长关键词唯一命中即 1.0” |
| **低置信度硬门（批次 2）** | `confidence < 0.5` 或 `margin < 0.15`：不产出 analyst/implementer/reviewer 派发行，只给 `blocked_low_confidence` + `blocking` + `clarify_options` |
| **高置信度不再假 blocking（批次 2）** | 高置信度只要求 `semantic_recheck` 动作，不再同时置 `blocking`；消除“阻断文案 + 派发行并存”的矛盾 |
| **IDF 与字段去噪（批次 3）** | 专家 prompt 读取上限 3000→800 字；`专家/测试/评估/审计/操作` 在相应语境下不参与专家排序；`score_detail` 暴露 `name_idf/desc_idf/prompt_idf` 与被过滤词 |
| **复合词补口（批次 3）** | 补 `搜索相关性 / 相关性评估 / 评测集 / 专家路由 / 安装注册 / 插件安装 / CLI 工具 / 工作流修复` 等复合词；不收裸「搜索/插件/安装」避免劫持 |
| **类目画像（批次 3-4）** | 代码支持读取 `config/categories.json` 的 `description` 作为类目语义画像；**32 类已全部补齐**，不再只有 `frontend-client` |
| **关键词长度权重（批次 4）** | 2 字 1.0 / 3 字 1.5 / 4 字 2.0 / 5+ 字按 0.2 递增（上限 3.0）；「客户成功流程」能压过「客户成功」，「等保合规标书」能压过「等保」 |
| **路由评估集（批次 3-4）** | `tests/test_routing_eval.py`：**64 条正例（32 类 × 2）+ 5 条 hard negative + 9 条专家 top1**；门槛 top1 ≥0.95、hard-negative 正确/阻断 ≥0.8 |
| **派发证据门禁** | `workflow_check` 解析账本 `## Dispatches` 与计划 `## Review` 身份，新增 7 项检查：无 implementer 派发、孤儿 report、L0 无 reviewer、同名 reviewer、计划/账本身份不一致、删账本伪清理等均 FAIL；`tests/test_dispatch_evidence.py` 37 条专项测试 |

**残余风险留档（实测记录，均为可接受偏置）**：

- **误伤族**（readonly→light，符合「宁可偏重」偏置——误走一趟流程的代价低于漏判跳过门禁）：「采纳大家的建设性意见」「事件响应时间的P95统计怎么做」「这个搭建方案需要多少钱」「搭建环境教程」类名词短语。守护测试已锁定评审反例（「帮我看看这个搭建方案合理吗」「搭建方案是什么」仍 readonly）。
- **覆盖缺口**：「处理这个安全隐患」「处置这个安全事件」仍判只读——裸「处置 / 处理」误伤面大（名词语境「危废处置资质」「异常处理」），本轮只收「一下/下」复合形态；裸词修复待后续决策。
- **已消除（修复轮 4）**：`做一个 / 做个 / 新增` 复合形态已登记 `WRITE_SIGNALS`，此前「新建类请求误判只读」的缺口不再存在（实测判 light），过时的「误判只读」表述已删除。
- **两拍句的分句校验边界（修复轮 4，分隔符补全见修复轮 5）**：只读语境分支不再只认顺承词，现按 `[，。；、,.;\n：:—－（）()|]` 分句，任一与只读语境分开成句的分句含未被名词化的写信号即否决只读。
  - ① **纯标点两拍已修复**：`部署方案是什么。部署到 prod` 这类「句号无顺承词」的句子现判 light（本轮前为 readonly，属已消除的残余）。
  - ② **已修（修复轮 5）：同分句的顺序承接**：只读词不再豁免其后的执行——分句内「只读词 → 顺序标记（后/完/之后/再/并）→ 写动词」判为两拍。实测 `分析这个方案并部署到生产`、`评估这个方案，分析后部署到生产`、`看看这个报告，分析并重启服务`、`评审这个方案，评估后上线` 均判 light（修复轮 4 时均为 readonly）。残留：`分析这个方案，后续工作再谈` 仍判只读——第二拍无词表信号。
  - ③ **名词/定语用法无法穷尽**：预案 / 日志 / 准确率 / 字段名等名词对象没有穷尽的后缀表，与只读语境同处一句的写动词维持豁免，仍可能**误伤只读**（`应急响应预案帮我评估一下`、`看看 update 日志里有什么风险` 均按既定行为判只读）；`设计 / 规划 / 起草 / 制定` 家族同样不单独构成第二拍（`分析这个模块并设计提高准确率` 仍只读）。
  - ④ **关 / 开不对称**：`这个开关怎么关` 判只读（裸「关」不在词表），`怎么关闭这个开关` 判 light（「关闭」是词表写信号）——刻意保留的不对称，待后续词表决策。
  - ⑤ **英文写动词**：`review the deploy plan` 判 light（`deploy` 走整词匹配，英文侧没有对应的只读语境词表）。
  - ⑥ **已修（修复轮 5）：分隔符补全**：`分析这个方案：部署到生产`、`分析这个方案——部署到生产`、`分析这个方案（部署到生产）`、`分析这个方案|部署到生产` 现判 light（全角/半角冒号、破折号/减号、圆括号、竖线已纳入分句分隔符）。
  - ⑦ **残余（修复轮 5 留档）：顿号/枚举被当分句边界**：顿号在中文枚举里不是分句边界，切开会把枚举项里的写动词当成第二拍——`评估一下这个方案，从部署、监控、回滚几个方面` 判 light、`分析这个模块，架构、部署、测试都讲讲` 判 large。属误伤族（readonly → 更多门禁，fail-closed 可接受）；修复需引入枚举识别，待后续决策。
  - ⑧ **残余（修复轮 5 留档）：未入表同族词**：`看一下这个报告，敲定最终版本` 判只读（`敲定` 未进 `WRITE_SIGNALS`），与 ③ 同族，待词表决策。

### 角色 × 专家矩阵（工作流角色）

工作流角色是**职责**，331 位专家是**领域能力**，二者正交组合：

| 角色 | 是否可派 | 核心约束 |
|---|---|---|
| **编排者（Orchestrator）** | ❌ 主控自任 | 唯一状态写者、亲跑验证、裁决记账 |
| **实施者（Implementer）** | ✅ 域专家 | 禁派子代理；不得超 brief 范围；TDD |
| **审查者（Reviewer）** | ✅ **异域专家** | 只读；不采信自评；必须给出 spec 符合性 + 代码质量双结论 |
| **调查者（Investigator）** | ✅ 域专家 | 只读；结论带 `file:line` |
| **分析者（Analyst）** | ✅ 域专家 | 只读分析；四段式「现象→原因→影响→建议」；领域判断不留主控；仅查看类工具，禁止增删改 |

**流程契约优先于专家人格**——派发 prompt 首段必须硬声明这一点，否则架构类专家会自己重新设计架构。

### 审查者独立性（三重保证）

331 位专家里只有 1 位「代码审查员」，独立性不能靠"类型多"：

1. `type ≠` 实施者（不同专家）
2. `instance ≠` 独立派发、独立上下文
3. `input 隔离`——只给 brief / report / 变更集三件，不给对话上下文

必须落盘标记：`independence: L0`（独立子代理，可交付）/ **L1**（主控自审降级，须声明）/ **L2**（无审查，禁止交付）。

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

### 证据分级（防丢的关键）

| 级别 | 位置 | 内容 | 生命周期 |
|---|---|---|---|
| **P1** | 文件快照哈希 或 git commit | 实际改了什么 | 交付后归档 |
| **P2** | `openspec/changes/<n>/tasks.md` + 计划文档 `## Rulings` | 完成度、ADR 决策 | 归档永久 |
| **P3** | 计划文档 `## Bug Investigation` / `## Baseline` / `## Review` / `## Rulings` / `## Integration Verification` | 根因、基线、审查、裁决、交付重测 | 随仓库 |
| **P4** | `.superpowers/sdd/<plan>/` | ledger / brief / report / 快照 | **终审后删，删前必须导出 P3** |

> **铁律：P4 未导出，禁止删 workspace。** 否则基线、裁决、重测记录整体消失——这是源规范最危险的丢失点。

### 无 Git Worktree 的并行模型（老板决策）

本体系**不使用 Git Worktree**。守恒关系必须讲清：

| 保留的并行 | 取消的并行 |
|---|---|
| ✅ 只读调查并行（多个无关失败分域取证） | ❌ **多 Agent 实施并行** |
| ✅ 审查并行（多位 Reviewer 同批任务，只读无冲突） | — |

**原因**：没有隔离工作区就不能有两个写者。**实施永远串行**——这是守恒，不是保守。

**Git 降为可选增强层**：

| 探测 | 变更集来源 | 收尾 |
|---|---|---|
| 有 git | `review-package` 的 `BASE..HEAD` diff | finishing 三选一 |
| 无 git（默认） | 文件快照 sha256 差集 + 变更文件全文 | 改动清单验收 |

**快照机制**：派发前记录任务 Files 清单每个文件的 sha256；实施后重新计算；差集 = 新增 / 修改 / 删除。**变更集由主控独立计算，不由实施者自述**——这是无 git 环境下仍可信的关键。

不擅自为老板的项目 `git init`。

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

### 机械核对（不靠自觉）

```bash
python "${CLAUDE_PLUGIN_ROOT:-${ZCODE_PLUGIN_ROOT:-$QODER_PLUGIN_ROOT}}/skills/zcode-expert-system/scripts/workflow_check.py" --change <change> --plan <plan.md> --scale medium
```

核对项：环境探测 / 规格产物 / 计划必备段 / 任务标题格式 / 占位符 / 双账本对齐 / 基线双写 / 账本身份 / 三元对齐 / 独立性标记 / Rulings 持久化 / 集成后重测 / 归档完成度。

退出码：`0` 无 FAIL，`1` 有 FAIL（不得进下一阶段）。

`--expect-archive` 支持归档后核验：active 的 `openspec/changes/<change>/`
已移走但 archive 副本存在时，S2 会切到
`openspec/changes/archive/YYYY-MM-DD-<change>/` 检查产物，不再永久
`S2.CHANGE_DIR` FAIL。

> **归档前必须校验 `tasks.md` 勾选**：存在未勾选任务时拒绝归档（`completedTasks == totalTasks`，只认 `x`/`X`）。Hook 每轮也会检测未完成任务并告警，不依赖主控自觉。

> **纯 Markdown 检查表一定会被跳过，所以必须机械可验。**

### 32 个一级大类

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

会弹出多选菜单：

```text
ZCode
Claude Code
Qoder
```

用 `Space` 选中一个或多个目标，`Enter` 确认。非交互终端默认 ZCode + Claude Code；
Qoder 需在菜单中显式勾选。

> **Qoder 国际版 vs 国内版**：安装器自动识别 `~/.qoder`（国际版）与 `~/.qoder-cn`（国内版）；
> 宿主注入 `QODER_HOME` 时以其为准。若**两个目录并存**且未设 `QODER_HOME`，
> 默认优先国际版 `~/.qoder`；要操作国内版，请设 `QODER_HOME=~/.qoder-cn`
> （安装与卸载都遵循此规则）。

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

> **破坏性变更：** CLI 已收敛为只有 `install` / `uninstall` 两个命令。
> 平台专用子命令（`cc-install`、`cc-uninstall`、`qoder-install`、
> `qoder-uninstall`、`qoder-status`、`version`、`help`）与
> `npm run cc:install` / `npm run qoder:install` 别名均已移除；
> 平台选择统一在 `install` / `uninstall` 的交互菜单里完成。

各平台部署内容：

| 宿主 | 安装内容 |
|---|---|
| ZCode | 插件缓存 + 技能（`~/.zcode/skills/zcode-expert-system`）+ 命令 + hooks + 363 个 Agent + 插件注册 + 图标 marketplace |
| Claude Code | 本地 marketplace `zcode-local` → `claude plugin install` + 363 个 Agent（插件根 `agents/`） |
| Qoder Desktop | 用户级 `~/.qoder/skills`、`~/.qoder/commands/wf`、`~/.qoder/agents`，并合并 `~/.qoder/settings.json` 的 `UserPromptSubmit` 与 `PreToolUse` Hook |

三平台部署都带齐同一套运行时组件：`scripts/workflow_check.py`（机械门禁核对，
含 dispatch 派发证据门禁）、`config/categories.json`（32 类 description 画像）、
`config/experts.json`、`config/workflow.json`、`templates/`、`references/`、
`hooks/`、`SKILL.md` 与三个根级 Python 入口。Claude Code 额外带 `context/`、`bin/`；
Qoder 额外合并 `UserPromptSubmit` 与 `PreToolUse` 派发守卫 Hook。

安装器在复制后会**校验部署副本**，缺任一运行时组件即非零退出——残件不会报「完成」：

```text
✅ ZCode 技能部署校验通过：workflow_check / categories(32 类) / templates / references 均在位
```

> Claude Code 注册依赖 `claude` CLI：安装器会构建本地 marketplace，并执行
> `claude plugin marketplace add` / `claude plugin install`。只复制文件而不注册，
> `/plugin` 不会显示插件。未检测到 CLI 时仅复制到旧缓存并明确告警——那份副本
> **不会**被 Claude Code 加载。安装成功后执行 `/reload-plugins` 或重启 Claude Code。

`--dry-run` 会执行同一套源树预检（缺 `templates/`、`references/`、
`scripts/workflow_check.py` 或类目 description 时非零退出），但只打印计划动作，
不会声称「安装完成」。Claude Code 侧另有一道 fail-closed：插件已注册但
`settings.json.enabledPlugins` 无本条时非零退出，并提示先用 `/plugin` 启用
（或 `/reload-plugins` 后重试），而不是打印成功横幅。预检还会拒绝
`.claude-plugin/plugin.json` 的 `agents` 字段：Claude Code 要求该字段必须是
单个 `.md` 路径，目录声明会让整个插件加载失败；363 个专家靠 `agents/`
目录的约定式扫描注册。

安装后重启所选宿主（Agent 清单在会话启动时加载）。

装完先自检守卫（三宿主同一条命令，**首行**是判据）：

```bash
node "<pluginRoot>/hooks/guard-dispatch.mjs" --doctor --host=zcode
node "<pluginRoot>/hooks/guard-dispatch.mjs" --doctor --host=claude-code
node "<Qoder技能目录>/hooks/guard-dispatch.mjs" --doctor --host=qoder
```

`MOUNTED=true` 才算真挂上；`MOUNTED=false` 是零防护（理由见 `MOUNTED_BASIS`，
逐宿主行 `MOUNTED[zcode|claude|qoder]` 各读自己的证据）。ZCode 还需在
设置 → 插件里开 hooks 并对插件根授信（trust grant）、重启会话；Claude Code
装完执行 `/reload-plugins` 或重启；Qoder 重启或新建任务即可。

### uninstall

```bash
zcode-expert-system uninstall
```

会弹出同样的多选菜单：

```text
ZCode
Claude Code
Qoder
```

已检测到的宿主默认预选。按 `Enter` 删除所选插件文件、命令、Agent 和
Hook/注册信息：

- **Claude Code**：先注销插件、移除 `zcode-local` 市场注册与目录，再删除本插件的
  两个缓存子目录（`cache/zcode-local/zcode-expert-system` 与旧版
  `cache/claude-plugins-official/zcode-expert-system`），不会触碰其他插件缓存。
  若 `claude` CLI 不可用或命令失败，回退为直接编辑 `installed_plugins.json`、
  `settings.json.enabledPlugins` 与 `known_marketplaces.json`（只删本插件条目）；
  注册仍有残留时非零退出，且不打印「卸载完成」。
- **Qoder**：只删本插件拥有的文件（部署清单；清单丢失时按
  `<!-- zcode-expert-system:qoder-adapter -->` ownership marker 精确回退）。
  用户同名命令/子代理一律保留，Hook 只删本插件那一条 entry。技能目录按
  **内容级**判定（基准 = 该技能的安装源复现树）——含你的笔记或原地修改 →
  **重命名为** `.bak-<ts>` 保留并打印路径；`--purge` 才删。命令/子代理若被
  你改过（内容与安装源不同），卸载前先归档到
  `expert-system/backups/qoder-<kind>-<ts>/`。备份与运行时 context 默认保留，
  `--purge` 才删除。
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

三个宿主的卸载口径完全一致（`install.js` 统一入口，`--purge` 是唯一例外）：

| 项 | 默认卸载 | `--purge` |
|---|---|---|
| 插件文件 / 注册 / Hook / 市场目录 | 删除 | 删除 |
| `expert-system/guard/guard.key` | **保留**（重装不换密钥，存量锚点不失效） | 删除 |
| `expert-system/guard/mode.default` | **保留**（重装沿用老板的手工选择） | 删除 |
| `expert-system/guard/guard-audit.jsonl`、`audit-sidecar-*.jsonl` | **保留**（审计证据，可追溯） | 删除 |
| `expert-system/guard/guard-probe.jsonl`、`guard-audit-failures.json` | 删除（否则卸载后 doctor 会报 `PROBE=ok` 假象） | 删除 |
| `expert-system/context/` 运行时数据 | 保留 | 删除 |
| 在用技能目录 `skills/zcode-expert-system` | 纯插件副本 → 删除；含用户数据（多余文件 / 原地修改）→ **重命名为** `.bak-<ts>` 保留并打印路径 | 删除 |
| 技能备份 `skills/*.bak-*` | 纯插件副本删除；含用户数据（多余文件 / 内容不同）保留并打印路径 | 全部删除 |
| 命令与子代理（`commands/**`、`agents/*.md`） | 覆盖/删除前与安装源比字节；改过的移入 `expert-system/backups/<host>-<kind>-<ts>/` 保留并打印，未改不产生备份 | 连备份区一起删除 |
| **Qoder 智能体记录**（`main.sqlite.agent_profiles`） | 卸载时按显示名精确归档（`archived_at` + `enabled=0` + `revision+1`），界面列表随即移除；改动前用 `VACUUM INTO` 生成一致性快照到 `expert-system/backups/qoder-db-<ts>/`，并把归档行 ID 记入 `qoder-agent-records.json`；**重装只恢复这些行**（`archived_at=NULL`、`enabled=1`） | 记录仍归档；DB 快照随备份区删除，行 ID 恢复状态保留（重装仍可恢复） |

> Qoder 的智能体列表读数据库记录而非 `agents/*.md`，只删文件会留下「外部已删」
> 幽灵条目。记录层归档在**任何文件删除之前**执行；数据库锁定、schema 不符、
> 影响行数不符或**一条都没匹配到**都会中止卸载（`--skip-agent-records` 可显式跳过）。
> 仅匹配 `definition_source_kind='user'`、owner 为 `qoder`/`qoder-cn` 且名称精确相等的
> 记录；重装按卸载时记录的**行 ID** 恢复，用户手动归档的专家不会被重新启用。
> 归档后需**重启 Qoder** 让列表刷新。安装/卸载前请先退出 Qoder：运行中的 Qoder
> 可能回写数据库，检测到进程会中止（`--skip-agent-records` 可跳过记录层）。

```bash
# 只卸载一个宿主 / 全部 / 只看计划
node scripts/install.js --uninstall --zcode
node scripts/install.js --uninstall --all
node scripts/install.js --uninstall --zcode --purge
node scripts/install.js --uninstall --all --dry-run     # 零写盘
```

卸载完成后自检：**首行必须是 `MOUNTED=false`**，理由由 `MOUNTED_BASIS` 给出：

```
node "<pluginRoot>/hooks/guard-dispatch.mjs" --doctor --host=zcode
```

- `hooks_enabled_missing`：宿主没开 `hooks.enabled`（未挂载属正常）。
- `hooks_enabled_true_plugin_missing:<path>`：`hooks.enabled` 仍为 true，但插件已卸载。
  请在「设置 → 插件」关闭 hooks，或重装后重新开启——不要把它当成「还在防护」。
- `settings_registered_plugin_missing`（Claude / Qoder）：settings 里仍注册着
  `guard-dispatch.mjs`，但部署副本里的守卫文件已删除（skills / 插件缓存都不在）。
  settings 只是**声明**，声明 ≠ 会跑；重装后该理由消失。
- `audit_stale_plugin_missing`（Claude / Qoder）：审计日志按口径保留，但插件文件已删除，
  属于正常卸载后状态。

非交互终端沿用历史默认：Claude Code + ZCode。

### 常见故障排查（守卫）

| 现象 | 判据 / 处置 |
|---|---|
| `--doctor` 首行 `MOUNTED=false` | 守卫**零防护**。ZCode 看 `MOUNTED_BASIS=hooks_enabled_missing`（去设置 → 插件开 hooks 并授信 trust grant 后重启会话）；`hooks_enabled_true_plugin_missing` 见上表；Claude/Qoder 看是否 `no_mount_evidence`（重装并确认 Hook 注册存在）。逐宿主行 `MOUNTED[zcode|claude|qoder]` 各读自己的证据，互不借。 |
| `anchor_error` / 锚点验签失败 | 密钥缺失或换过：`guard.key` 走 `~/.<host>/expert-system/guard/guard.key`（卸载默认保留，`--purge` 会删）。无密钥时守卫按「无锚点」处理——`general-purpose` 降级被拒，记 `anchor_error`，不会产出半可信证据。重装生成的密钥与存量锚点不匹配时，重新生成锚点即可；`--purge` 后旧锚点必然失效。 |
| 切 `enforce` 前要观测什么 | 先跑 `shadow` 满 48h，检查审计里 `input_shape` 全为 `ok`（非 `empty`/`unparsable`/`non_object`/`missing_tool_name`）且 `reason_code` 无异常堆积，再把 `mode.default` 改成 `enforce`。模式取「最严」：任一宿主写 `enforce` 都生效，`ZES_GUARD_MODE=off` 不能把它降下来。 |
| `PROBE=degraded` | 声明了 `SessionStart` 但还没有本版本探针行（装完没开新会话），或宿主不支持（`PROBE_SUPPORTED=false`，Qoder 即如此）。以首个 `PreToolUse` 审计行自报兜底。 |

## ⚙️ 配置说明

### ZCode 开启派发守卫（手动三步）

ZCode **只**从 `<pluginRoot>/hooks/hooks.json` 加载插件 hooks，而宿主的 hookRunner 构造门
是 `config.hooks?.enabled`（默认关闭）。插件侧无法代开——写未经验证的用户级 settings 等于
伪造「已防护」。所以 `zcode-expert-system install` 之后请做三步：

1. 设置 → 插件 → `zcode-expert-system`：开启 hooks（`hooks.enabled=true`）。
2. 对安装器打印的插件根授予信任（`trust grant`）；未授权的 workspace hook 会被宿主跳过。
3. 重启 ZCode 会话（hooks 仅在会话启动时加载，热更新不生效）。

然后自检——**首行**必须为 `MOUNTED=true`（混装多宿主时以 `MOUNTED[zcode]` 为准）：

```
node "<pluginRoot>/hooks/guard-dispatch.mjs" --doctor --host=zcode
python zcode_dev_workflow.py doctor        # 等价转发，输出一致
```

`MOUNTED=false` 表示守卫**当前零防护**（doctor 宁可误报未挂载，也不谎报已防护）。
`MOUNTED[zcode|claude|qoder]` 各自独立判定（ZCode 只认 `~/.zcode/cli/config.json` 的
`hooks.enabled`——`~/.zcode/config.json`、`~/.zcode/settings.json` 是别的工具会写的非权威
文件，**不作**挂载证据，写 `enabled:true` 也不会让 doctor 报 true；挂载成立时
`MOUNTED_BASIS=hooks_enabled_true:<path>` 点名胜出文件。Claude/Qoder 认 settings 里注册了
`guard-dispatch.mjs`（且部署副本在位，否则 `MOUNTED_BASIS=settings_registered_plugin_missing`）
或**自己的**审计已增长），`MOUNTED` 复述目标宿主；无任何宿主信号时
目标为 `unknown`，因此 `MOUNTED=false`。
`MODE_SOURCE` 回答「模式是谁批的」：`host_env` / `installer_default` / `builtin_shadow`，
`MODE_DEFAULT_PATH` 指出胜出的那个默认值文件。

### 模式默认值（process 型钩子无 env 注入通道）

`process` 型钩子 schema 没有 `env` 字段，`ZES_GUARD_MODE` 无法经 `hooks.json` 注入。安装器
改为写用户级 `<hostHome>/expert-system/guard/mode.default`（缺省 `shadow`，**重装不覆盖**
老板的手工选择）。注意：该承诺只对**标准安装**成立（Claude Code 走本地 marketplace 注册、
ZCode/Qoder 走各自安装器）；`ZES_CLAUDE_INSTALL=legacy` 或未检测到 `claude` CLI 时的
**legacy 降级安装不落 guard.key/mode.default**——只把文件拷到旧缓存目录，重装不换 key
也就无从谈起（此时守卫的密钥/模式需手工落位）。

有效模式 = `strictest(宿主 env, 所有存在宿主的 mode.default)`，序为
`off < shadow < enforce`——**只允许收紧**：
`ZES_GUARD_MODE=off` 不能把安装器写入的 `enforce` 降下来；某一宿主写入的更严默认值，即使
当前判定到的是另一宿主（或只剩一个空宿主目录）也必须生效——安装器承诺不得被静默
忽略。插件目录内**不新增** `guard-config.json`：受控方可写的位置不得看起来像信任根。

### 无需单独配置 LLM/Embedding 服务

本插件**直接使用会话中正在使用的模型**，无需单独配置：

- **任务分类**：使用当前会话模型
- **专家精判**：使用当前会话模型
- **专家粗筛**：优先 Embedding，不可用时退化为词元重叠打分

> 插件随会话模型升级自动提升精度，无需额外配置。

### 服务不可用时的降级策略

- **LLM 不可用** → 关键词最长匹配 + 词元重叠打分
- **Embedding 不可用** → 词元重叠打分（名称权重 3 倍 + 描述 + 提示词内容）

两类降级都在本机完成，无网络依赖，流程不中断。

**运行时上下文按宿主隔离**：

| 宿主 | 上下文目录 |
|---|---|
| ZCode | `~/.zcode/expert-system/context/` |
| Claude Code | `~/.claude/expert-system/context/` |
| Qoder | `$QODER_HOME/expert-system/context/` |

可用 `ZCODE_EXPERT_CONTEXT_DIR` 覆盖；测试套件每个用例都指向临时目录，
不会再写入真实用户上下文。

**专家名称可见性**：派发计划包含 `display_name` / `display_label`；主控必须先在
会话中显示 `正在调用专家：<专家名>`，并给 `Agent` / `Task` 传
`description = "专家：<专家名>"`。计划、派发单与只读审计锚点都携带同一专家名。

## 🚀 使用方法

### 调用专家体系

在任意受支持宿主会话（ZCode / Claude Code / Qoder Desktop）中直接下达专业任务——
`UserPromptSubmit` 钩子会自动注入路由规则，技能按领域关键词触发。

**派发守卫（`PreToolUse`）**：三宿主都注册了 `PreToolUse` 守卫
（`hooks/guard-dispatch.mjs`），检查 `Agent`/`Task`/`Workflow` 调用，
拦截 `subagent_type` 不在白名单内的派发（白名单 = `config/experts.json` ∪
`config/categories.json` 的 manager；`general-purpose` 仅在 readonly/light 规模放行）。
三种模式由 `ZES_GUARD_MODE` 控制：`shadow`（默认，只记账不拦）/ `enforce`
（拒绝并 exit 2）/ `off`。`enforce` 下任何判定失败均 fail-closed。每次判定追加到
`<宿主主目录>/expert-system/guard/guard-audit.jsonl`；**绝不读取 `tool_input.prompt`**。
审计写失败时先重试 1 次（共 2 次尝试），仍失败则落侧车并按连续失败次数启用断路器；
**每次调用只写一行审计、只输出一行 stderr**。

**守卫侧残余风险（收口轮 7/8 实测留档，均为已接受的偏置）**：

- **计数读/写落点不一致（本轮已修）**：失败计数 `guard-audit-failures.json` 有两个候选
  落点（审计目录与 `os.tmpdir()/zes-guard-sidecar/`）。此前读只认「第一个存在的文件」，
  而写失败会回退到 TMP——审计目录里留着一个只读/被锁的陈旧计数（consecutive=0）时，读
  永远命中旧值 → 每次都是 0+1，断路器永不触发（enforce 全程 rc=0，永久 fail-open）；旧值
  ≥3 时则是镜像的永久 deny。现在 `readFailureState` 对**所有落点取 max(consecutive)**，
  写入（含成功清零）后清理另一落点的陈旧文件（尽力而为）。实测：同构造连跑 4 次，修复前
  0,0,0,0，修复后 0,0,2,2；旧值=2 时修复前成功一次后仍永久 rc=2，修复后恢复（0,0）。
- **`tool_name` 首尾空白已归一（大小写仍敏感）**：`" Agent"` / `"Agent "` 等带首尾空白
  的写法不在三工具集合内，此前 rc=0 且零审计——带空白的派发直接绕过守卫。现在先
  `trim()` 再与 `Agent`/`Task`/`Workflow` 精确比较，带空白同样进入派发判定与审计（审计行
  记归一后的工具名）；`"agent"` 等大小写变体仍按非派发放行且不审计（宿主 matcher 只产出
  三种精确写法，不会形成变体）。
- **计数读改写非原子**：连续失败计数 `guard-audit-failures.json` 走「读 → +1 → 写」，
  并发 `PreToolUse` 会互相覆盖，使断路器比理论时点更晚触发；只影响「审计长期不可
  用」这种情况的拦截时点，不影响单次判定正确性。
- **侧车成功不解除断路器**：计数器只认**主审计**成功。主审计持续不可写时，即使侧车
  `audit-sidecar-<date>.jsonl` 每次都有记录，enforce 仍持续 deny `audit_unavailable`。
- **双落点不可写 → enforce 直接拒绝（本轮已修）**：`ZES_GUARD_LOG_DIR` 指向普通文件
  且 `TMP/TEMP/TMPDIR` 指向其子路径时，计数无处可写、断路器永不增长。现在 enforce
  下「审计失败且失败状态无法持久化」**首次调用即 deny**（拒绝理由写明无法持久化），
  shadow 下仅 stderr 单行告警并放行。实测：修复前连跑 4 次均 rc=0 且 stderr 0 字节；
  修复后连跑 3 次均 rc=2、每次 stderr 恰 1 行。
- **tmp 侧车跨宿主共享**：`os.tmpdir()/zes-guard-sidecar/` 与其中的计数文件由同机所有
  宿主/会话共用，一个宿主的审计失败可能提前触发另一个宿主的断路器（只改拒绝时点，
  不改放行正确性）。需要隔离时按宿主分别设置 `ZES_GUARD_LOG_DIR`。
- **宿主不注入 `tool_name` 会全量 deny**：形状判定要求 `tool_name` 为**非空字符串**，
  缺失 / 数字 / 布尔 / 数组 / 纯空白一律判 `missing_tool_name`，enforce 下**所有工具
  调用**（不只 `Agent`/`Task`/`Workflow`）都会被拒。切 enforce 前必须先用 shadow 跑满
  48 小时，观测 `guard-audit.jsonl` 中 `input_shape` 是否全为 `ok`。
- **锚点签名（v3.2.8，canonical v2/v3）：签名提高门槛，不是信任边界**。`general-purpose`
  只有以下条件同时成立才放行：账本 `progress.md` 首 60 行含 `<!-- plan_id: <12hex> -->`、
  `dispatch.json` 锚点 HMAC-SHA256 验签通过（canonical
  `v2|plan_id|dispatch_id|scale|role|task_hash|issued_at|nonce|project_hash|agent`）、
  `anchor.plan_id === ledger.plan_id`、`anchor.project_hash === sha256(归一后的项目根)`。
  `issued_at` 超 24h（或落在未来 >5min）判 `anchor_expired`；`project_hash` 不符判
  `anchor_project_mismatch`——把别的项目里「合法签名 + 合法账本」整包搬来无效。
  「锚点与账本同一 `.superpowers/sdd` 根」由同根枚举**结构性恒真**，不再算独立防护：
  C5（跨计划/跨项目拼接）的闭合是 `project_hash + plan_id + 同根枚举` 三件套。
  **v3.2.8 起无 `signature`/`sig_version`、或 `sig_version` 不是 v2/v3 的旧锚点不再放行
  general-purpose**；且 v2 锚点虽可验签，但**不再为 general-purpose 降级背书**——降级
  只认 v3 + 签名内 `degrade_scope=general-purpose`（P1-2/BP-18 收紧）。这是刻意的
  （宽限期等于保留一个已知可利用窗口）；重跑 `plan` 并把输出的 `ledger.marker` 抄进账本即可恢复。密钥位于
  `~/.<host>/expert-system/guard/guard.key`（可用 `ZES_GUARD_KEY_FILE` 覆盖；用
  `python zcode_dev_workflow.py keygen` 生成，**绝不覆盖已有密钥**）。**同一 OS 账户的
  任何进程都能读这把密钥**，所以签名只是把「写三行 JSON」抬高成「定位密钥 + 复现
  canonical 串 + 算 HMAC」；真正的边界仍是白名单主门（注册专家名）。无密钥时 CLI
  **不写锚点**并记 `anchor_error`，不产出半可信证据。搜索链止于项目根
  （`.git` → 否则 `.superpowers` → 否则 cwd）。
- **残余风险：锚点对其项目根的后代可见**。同根不同 cwd 属同一项目，这是设计内行为
  （`cd` 到子目录派发不会误判「无锚点」）。若把 `%TEMP%` 这类所有账户可写的共享目录
  当作项目根（其下残留 `.superpowers`），它的后代就能借用其中的锚点——风险仍在。
  **须避免在 `%TEMP%` 等共享位置生成锚点**；子目录自身是项目根（含 `.git`）时不会
  继承祖先锚点。另外**账本首 60 行没有合法 plan_id marker 时 `general-purpose`
  一律 deny（fail-closed）**，模板里的占位符 `<!-- plan_id: 待 plan 输出填写 -->`
  未替换同样无效。
- **残余风险（D4）：机械证据检查只证明「填了信息」，不证明「信息为真」**。Bug 证据门禁
  会拒绝占位语填满的段落，并要求每个 token 附近至少有命令/数字/反引号片段之一，但它无法
  判断命令是否真跑过、根因是否正确——语义仍由 S6 审查专家负责。

实际存在的入口：

| 入口 | 作用 |
|---|---|
| `Skill(zcode-expert-system)` | 以任务描述调用技能 |
| `/wf:triage <任务>` | 双轴分诊：规模 + 领域路由一次产出（只读/轻量/中任务/大任务/Bug；只读派 analyst，仅查看类工具） |
| `/wf:plan <任务>` | 生成二维派发计划（角色 × 专家） |
| `/wf:check` | 对当前变更/计划做机械门禁核对 |

> 注意：**不存在** `/zcode-expert-system` 斜杠命令。插件的 `commands/`
> 命名空间只有 `/wf:*` 一族（`commands/wf/*.md`）。

系统会自动：

1. 分类任务（如 `backend-architecture`）
2. 确定领域总经理（`manager-backend-architecture`）
3. 从该大类专家中选出最匹配的一位
4. 返回可执行派发单（`status: pending_dispatch`）
5. 主控用 `Agent(subagent_type="后端架构师")` 派发执行
6. 上下文在各阶段之间传递

### 支持的全部专家

| 大类 | 说明 |
|---|---|
| frontend-client | 前端与客户端 |
| backend-architecture | 后端与架构 |
| data-database | 数据与数据库 |
| devops-operations | DevOps 与运维 |
| ai-llm | AI 与大模型 |
| embedded-iot | 嵌入式与物联网 |
| network-engineering | 网络工程 |
| engineering-quality | 工程效能与质量 |
| security-compliance | 安全与合规技术 |
| data-testing | 数据与测试 |
| design-creative | 设计与创意 |
| marketing-growth | 营销与增长 |
| paid-media | 付费媒体 |
| sales-customer | 销售与客户 |
| business-strategy | 商业经营与战略 |
| healthcare | 医疗健康 |
| supply-chain | 供应链与物流 |
| legal-compliance | 法务与合规 |
| hr | 人力资源 |
| finance-tax | 财务与税务 |
| academic-research | 学术与研究 |
| government-public | 政企与公共服务 |
| business-support | 商业支持与专业服务 |
| data-knowledge | 学术与知识服务 |
| game-dev | 游戏开发 |
| spatial-computing | 空间计算与 XR |
| gis | 地理信息系统 |
| project-management | 项目管理 |
| product-management | 产品管理 |
| customer-support | 客户支持 |
| language-translation | 语言与跨文化 |
| agent-governance | 身份与智能体治理 |

完整专家名单见各总经理定义中的「管辖范围」表，或 `config/experts.json`。

## 🤖 已注册子代理

安装后三个宿主均可派发 **363 个子代理**：

| 宿主 | 总经理 | 专家 | 位置 | 派发方式 |
|---|---|---|---|---|
| ZCode | 32 | 331 | `~/.zcode/agents/` | `Agent(subagent_type="后端架构师")` |
| Claude Code | 32 | 331 | 插件内 `agents/` | `Agent(subagent_type="zcode-expert-system:后端架构师")` |
| Qoder Desktop | 32 | 331 | `~/.qoder/agents/` | `Agent(subagent_type="后端架构师")` |

> **专家名写错时的表现**：`build_dispatch_for_expert` 找不到精确匹配会抛 `ValueError`，
> 并在错误信息里给出 difflib 近似候选名，不会静默选一位"差不多"的专家。

> 注意：总经理用 **slug**（`manager-<分类>`）派发，因为各平台安装链写入部署文件的
> `name:` 就是 slug；专家用**中文显示名**派发。两者混淆会导致 `Agent` 调用找不到代理。
> Claude Code 额外使用插件限定名 `zcode-expert-system:<专家名>`。

> `subagent_type` 填**中文显示名**（专家 md 的 `name:` 字段）。
> 若名字不在会话清单中，回退为读取该专家提示词、代入其人格执行。

⚠️ **改动子代理文件后必须重启对应宿主** —— Agent 清单是会话启动时的快照，
中途新增或修改不会生效。

## 📁 目录结构

```
zcode-expert-system/
├── .zcode-plugin/plugin.json          # 插件清单
├── .claude-plugin/plugin.json         # Claude Code 插件清单
├── SKILL.md                            # 技能入口（三平台共用）
├── README.md / README_CN.md            # 英文 / 中文文档
├── zcode_expert_system.py              # 域轴（32 大类 → 331 专家）
├── zcode_dev_workflow.py               # 规模轴（分诊 → 阶段 → 派发计划）
├── skill_entry.py                      # 技能调用包装层
├── package.json                        # npm 包配置
├── src/
│   └── auth/                           # jwt-auth-system（openspec 在建；不随插件分发 — UNPACKED_COMPONENTS）
├── scripts/
│   ├── install.js                      # 统一部署 / 卸载（ZCode + Claude + Qoder 目标）
│   ├── install-claude-code.js          # Claude Code 部署（预检 + 备份 + 回滚）
│   ├── cc-uninstall.js                 # Claude Code 卸载
│   ├── install-qoder.js                # Qoder 用户级部署 / 状态 / 卸载
│   ├── qoder-agent-records.js          # Qoder 智能体记录归档/恢复（main.sqlite）
│   ├── workflow_check.py               # 门禁机械核对（+ --self-check）
│   ├── openspec_engine.py              # OpenSpec change/规格引擎
│   ├── llm_client.py                   # LLM 调用辅助
│   └── embedding_client.py             # Embedding 客户端
├── config/
│   ├── experts.json                    # 331 位专家元数据
│   ├── categories.json                 # 32 个一级大类配置
│   └── workflow.json                   # 唯一声明源：阶段/门禁/状态机/裁剪矩阵
├── commands/
│   └── wf/*.md                         # 12 个斜杠命令（/wf:triage、/wf:check …）
├── references/
│   ├── stage-S0..S8*.md                # 9 份阶段规格
│   ├── roles/*.md                      # 5 份角色契约（编排/实施/审查/调查/分析）
│   └── workflow-tree.md                # 工作流树与故障恢复
├── templates/
│   ├── plan-sections.md                # 计划文档模板（12 个必备段）
│   ├── progress.md                     # SDD 账本模板（七态）
│   └── *.md                            # 任务报告 / 审查报告 / Bug 报告 / 最小契约
├── docs/
│   └── workflow-fusion-design.md       # 融合设计基线（为什么这样设计）
├── context/
│   └── context-manager.py              # 上下文管理器（数据落 ~/.zcode/expert-system/context/）
├── tests/                              # 回归测试（pytest，861 passed / 1 skipped）
├── hooks/
│   ├── hooks.json                      # 钩子配置（ZCode：UserPromptSubmit + PreToolUse 守卫）
│   ├── claude-hooks.json               # 钩子配置（Claude Code：UserPromptSubmit + PreToolUse 守卫）
│   ├── qoder-hooks.json                # 钩子配置（Qoder：PreToolUse 守卫，exit 2 fail-closed）
│   ├── prepend-global-rules-reminder.mjs  # 输入前注入触发规则
│   └── guard-dispatch.mjs              # PreToolUse 派发守卫（shadow/enforce/off）
└── agents/
    ├── manager-*.md                    # 32 个领域总经理定义
    └── expert-*.md                     # 331 位专家人格提示词
```

## 🛠️ 开发指南

### 本地开发

```bash
git clone https://github.com/wutian122/zcode-expert-system.git
cd zcode-expert-system

# 直接运行域路由（只做路由查询，不派发——派发走 /wf:plan 与 Agent 工具）
python zcode_expert_system.py "设计一个支持高并发的后端 API 接口"

# 验证分类准确率
python -c "from zcode_expert_system import zcode_expert_system; print(zcode_expert_system('进行渗透测试')['category'])"
```

### 贡献代码

1. Fork 本仓库
2. 创建特性分支：`git checkout -b feat/your-feature`
3. 提交更改：`git commit -m 'feat: add your feature'`
4. 推送分支：`git push origin feat/your-feature`
5. 提交 Pull Request

提 PR 前请确保全量回归测试为绿：

```bash
python -m pytest tests/ -q   # 末行必须是 "passed"，0 failed
```

期望基线：**861 passed, 1 skipped** —— 817（v3.2.6 运行时基线：Claude 注册 +
S1/P3 + 路由批次 1-4 + 派发门禁 + 9 条部署完整性守卫 + 7 条安装/卸载安全守卫），
再加 44 条派发强制力测试：W1（派发锚点覆盖面、analyst/investigator 真实性
`S5.DISPATCH_SUBAGENT_TYPE`、`--emit-evidence`、M7/M9）、W2（`PreToolUse` 守卫
`hooks/guard-dispatch.mjs`，含 mode 解析/Workflow 续跑/general-purpose 降级锚点三项
fail-closed 加固，Qoder 安装/卸载）与 qoder-cn（`.qoder-cn`）部署适配。

> 861 是**完整开发树**的验证基线。GitHub 运行时发布按你的口径只提交运行时文件，
> 不新增/更新 `tests/` 与 `docs/`；因此只取运行时文件的 clone 不会复现这个数字。
> 发布前已在完整开发树上本地跑过全量测试。

> 关于 `src/auth/`：JWT 认证模块（`jwt-auth-system` OpenSpec change）尚在建设中，由
> `tests/test_auth_login.py` 覆盖。其实现选择是刻意为之：
>
> - **口令哈希**：PBKDF2-HMAC-SHA256、100 000 轮、16 字节随机盐，存 base64(`salt||dk`)
>   （bcrypt 仅作为文档记录的备选，不是依赖）
> - **refresh token**：用 `secrets.token_urlsafe(32)` 生成（256 位熵），不再用
>   `sha256(user_id:time_ns)` 这类可预测派生；库中**只存 sha256 哈希**，不存令牌明文
> - **过期时间**：`expires_at` 以 **ISO 8601 字符串**存储，用 `datetime.fromisoformat`
>   解析（此前的 `float(ISO串)` 必然抛错）
> - **JWT 验签**：先解析 header，白名单校验 **`alg=HS256` 与 `typ=JWT`**，通过后再验签名

## 📄 许可证

本项目基于 [MIT 许可证](LICENSE) 开源。

## 🔗 引用来源与开源依赖

本项目在以下开源项目与能力体系的基础上进行了 ZCode / Claude Code / Qoder 平台适配与工程化改造：

| 来源 | 用途 | 项目地址 |
|---|---|---|
| **dsh-agency-agents** | 331 位专家完整人格提示词（专家库来源） | https://github.com/MichengAI/dsh-agency-agents |
| **Superpowers** | 工程能力体系（brainstorming、writing-plans、sdd、tdd、verification、code-review、finishing 等能力） | https://github.com/obra/superpowers |
| **OpenSpec** | 规格驱动开发体系（change 提案、规格同步、归档工作流） | https://github.com/Fission-AI/OpenSpec |

本项目在此基础上增加了三平台适配与工程化改造：三层路由架构（分类 → 总经理 → 专家）、两轴正交路由（规模轴 + 域轴）、九阶段受控工作流、机械门禁核对、七态状态机、证据分级与冲突裁决。

## 🙏 致谢

专家提示词来自 [dsh-agency-agents](https://github.com/MichengAI/dsh-agency-agents) 开源项目，并在此基础上做了 ZCode / Claude Code / Qoder 平台适配与工程化改造（三层路由架构、领域总经理任务分解、动态专家派发）。

## 📞 联系方式

如有问题或建议，请通过 GitHub Issues 提交。

---

**ZCode Expert System v3.3.0** - 让 AI 专家协作更智能 🚀
