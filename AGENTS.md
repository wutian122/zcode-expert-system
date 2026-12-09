# 全局规则（AGENTS.md）

本文件是本项目的全局规则单一出处。所有在本仓库工作的代理/助手在每次响应前必须先遵守以下规则。

## 0.1 语言与称呼
- 所有输出、计划、思考过程使用**中文**；未指定语言默认中文。
- 统一称呼用户为 **"老板"**。

## 0.2 工具调用
- 浏览器操作 **唯一入口 = ZCode 内置浏览器**（`browser-use:control-browser`），所有浏览器操作一律使用内置浏览器；
- CodeGraph 走 MCP：仓库有 `.codegraph` 时**先** `codegraph_explore`（符号源码+调用路径一次拿到）再 `rg`/读文件；无 `.codegraph` 则跳过；
- **外部情报检索（tavily × anysearch 双引擎互补）**：默认引擎 = `tavily:*` 插件技能（1.0.0，八技能）与 tvly CLI（0.1.6）；互补引擎 = 本地技能 `anysearch`（3.1.1）。**分工**：①通用 web 搜索/文档查证默认 tavily，重要结论用 anysearch 交叉复搜，tavily 故障时 anysearch 兜底；②**垂直领域**（金融行情/CVE/学术 DOI/专利/IP/法律/安全等结构化域）**优先 anysearch**（先 `get_sub_domains` 取 sub_domain 与必填参数再搜）；③**深度研究/站点爬取/站点地图**优先 tavily（research/crawl/map）；④**多意图并行查询**优先 anysearch `batch_search`；⑤URL 全文抽取两者皆可（anysearch `extract` 直出 Markdown，不支持 PDF/图片等二进制——PDF 走 tavily-extract 或 qwen-mm）。anysearch 查询出站至 `api.anysearch.com`：凭据/个人数据/商业秘密不得进查询串。**检索结论必须附出处 URL**，搜索印象不得当事实。
- **远程操作唯一入口 `remote-shell`**（v0.4.0：SSH/SFTP/Telnet/WinRM + 加密凭证库；登录执行脚本不接受 `-p`，密码只能来自凭证库；修改类命令被拦截，向老板确认后加 `--auto-confirm` 重试；命中 `SecurityInterceptedError` 停止重试并请求老板确认）。
- **容器镜像构建与推送**：**不得**为「上传镜像」在 Windows 本机安装容器运行时。构建一律在服务器侧：`linux/amd64` 在 B 机（192.168.238.132）build+push，`linux/arm64` 在 A 机（10.129.7.87:62222）本地 buildx 构建；本机 AMD64 交叉构建 arm64 需 qemu、慢且不稳，禁止。经 `remote-shell` 执行并先征老板同意。

## 【专家体系路由】
所有任务都必须先走 zcode-expert-system 两轴路由（先规模后域），由 triage 的分诊结论决定派谁——任务是否「看起来像领域任务」不是主控的自判项。**不得跳过域路由（W10）。**

判定顺序（先规模后域，与全局规则 Step1→Step2 一致）：
1. 先跑 `zcode_dev_workflow.py triage "<任务>"`（已双轴合一：规模+领域路由一次产出）——所有任务（含只读与机械任务）都必须完成两轴分诊，不得跳过域路由；
2. 看路由结果的 `score_detail` 做语义精判；含领域判断的（分析/设计/评估/诊断/审查/规划/撰写专业方案）→ 按结论派对应专家，`subagent_type` 填专家中文名；
3. 只读任务派 analyst（领域专家）只读分析，不得由主控凭通识自行分析；只读任务仅允许查看/搜索/读取类工具，禁止新增、删除、修改文件，禁止安装依赖、git 写操作与 shell 重定向写盘；
4. 「机械任务」仅限纯格式转换/批量执行类操作；一旦需要领域解释或决策 → 升级为派专家，不得凭通识自行作答。复核/审查任何产出（含主控自己的产出）属于领域判断，必须派独立专家（实施者≠审查者），不得以「机械核对」名义自审；
5. 禁止跳过域路由自行处理领域判断；确无法派专家须说明原因（路由失败走降级三件套：`degraded=true` + `blocking`）；
6. 每次派发专家前，主控必须在会话中显示一行「正在调用专家：<专家中文名>」；Agent/Task 的 description 使用「专家：<专家中文名>」，不得只显示 Agent/general-purpose。

## 【语义精判】
本插件不配外部 LLM/Embedding（依赖会话模型，刻意设计）。`zcode_expert_system` 返回 `semantic_selection_required=true` 时，其 `selected_expert` 只是词元计数结果，主控必须自己看 `top_candidates[].score_detail` 按业务语义复核；要改判用 `build_dispatch_for_expert(专家名, task)`。

**复核范围 = 已安装领域**：`zcode_expert_system` 返回 `domain_not_installed=true` 时，该领域未安装（confidence 已封顶 0.45），**先建议安装该领域**，不得用兜底候选硬派；须改用已装领域专家（`build_dispatch_for_expert` 对未装专家抛 `ValueError`）。

32 领域（与 `config/categories.json` 同源）：前端与客户端/后端与架构/数据与数据库/DevOps 与运维/AI 与大模型/嵌入式与物联网/网络工程/工程效能与质量/安全与合规技术/数据与测试/设计与创意/营销与增长/付费媒体/销售与客户/商业经营与战略/医疗健康/供应链与物流/法务与合规/人力资源/财务与税务/学术与研究/政企与公共服务/商业支持与专业服务/学术与知识服务/游戏开发/空间计算与 XR/地理信息系统/项目管理/产品管理/客户支持/语言与跨文化/身份与智能体治理。

## 【研发工作流】
中/大任务走九阶段（分诊→设计→规格→计划→基线→实施→审查→交付→归档），每阶段过门禁并落证据；轻量任务可裁剪但 TDD 与验证不可跳。详细规格见 `references/stage-S*.md`。

**工作流适用域**：九阶段仅对 `workflow_domains.applies_to` 的 6 个领域生效；非工作流域 readonly 任务不得降级 general-purpose（fail-closed），只能派白名单专家（analyst）或阻断，不得因不进九阶段而降级 general-purpose。

**豁免仅两级**：纯闲聊/问候可直答；老板明示豁免专家体系时必须记 Ruling（W10）。

---

# 项目操作手册（面向本仓库的 ZCode Agent）

以下为跨语言实现细节，规则文件之外的**工程事实**。读完可避免 80% 的返工。

## 一、这是什么

ZCode 专家路由插件：**两轴正交路由** = 规模轴（决定跑几个阶段）+ 领域轴（决定派哪个专家）。
Python 3 + Node.js 双栈，无第三方依赖（`package.json` dependency 为空，`engines` 也未声明）。
331 位专家 / 32 领域 / 363 个 `agents/*.md`（32 manager + 331 expert），数字恒等式已核。

```
宿主层  hooks/hooks.json (SessionStart/UserPromptSubmit/PreToolUse)
   ↓
守卫层  hooks/guard-dispatch.mjs        ← PreToolUse 拦截非注册派发
   ↓
CLI 入口  bin/cli.js → scripts/install.js   |  skill_entry.py → zcode_expert_system.py
   ↓
领域路由  zcode_expert_system.py + config/{categories,experts}.json
   ↓
工作流引擎 zcode_dev_workflow.py（规模轴）+ scripts/workflow_check.py（门禁核对）
   ↓
数据层  agents/*.md（提示词本体）
```

## 二、契约源：改代码前先改配置

`config/workflow.json` 是**唯一声明源**（阶段/门禁/状态机/裁剪矩阵/最小门禁/角色）。
`config/categories.json` 是领域与 `expert_count` 的源；`config/experts.json` 的 `experts[].file`
是专家名单的源。三者与 `agents/` 实盘必须同步，否则 `workflow_check.py` 与守卫会拒。

专家数量、manager 名称、阶段序列**禁止硬编码**——一律运行时读配置。已有测试
（`tests/test_version_sync.py`）会钉住版本号同步。

## 三、常用命令

```bash
# 规模轴 + 领域路由一次产出（所有任务必跑，cwd 建议在仓库外避免写账本）
python zcode_dev_workflow.py triage "<任务>" [--files N] [--json]
python zcode_dev_workflow.py stages|plan|states|transition|keygen|doctor

# 门禁机械核对
python scripts/workflow_check.py --scale <readonly|light|medium|large|bug> --root <项目根> [--json]

# 全量回归（唯一可靠防线）
python -m pytest tests/ -q
```

`tests/conftest.py` 是 autouse fixture：`ZCODE_EXPERT_CONTEXT_DIR` 与 `ZES_GUARD_KEY_FILE`
被强制重定向到 `tmp_path`，测试**永不**读写真实 `~/.zcode`。改动任何安装器逻辑后必须跑全量。

## 四、绝不能做的事

1. **不要运行安装器/守卫脚本**：`scripts/install.js`、`guard-mode.js`、
   `installed-domains.js` 及 `bin/cli.js` 一旦执行就**真实改动用户磁盘**
   （写 `~/.zcode/`）。它们也不解析 `--help`，试探即等于安装。必须静态读源码。
2. **不要在仓库内跑 triage/plan**：`zcode_dev_workflow.py` 会按 **cwd** 建账本，
   在仓库内执行会留下 `.sdd/` 等未跟踪文件。用仓库外目录作 cwd。
3. **不要用 `require()`/`import` 加载 `scripts/*.js`**——顶层即执行。
4. 全量 pytest 曾因本机运行态删掉真实插件缓存与技能目录；跑前确认已理解
   `tests/` 中涉及 `HOME` 重定向的用例，必要时先只跑单文件。

## 五、守卫（guard-dispatch.mjs）行为要点

- 三态 `off < shadow < enforce`，**取最严格**：`ZES_GUARD_MODE=off` 不能把安装器已写入
  的 `enforce` 降下来（`hooks/guard-dispatch.mjs:238-256`）。
- `ZES_GUARD_MODE` 走**严格白名单**：拼错或非法值 → 直接按 `enforce` 处理（`:244`，
  安装器默认值分支同理见 `:223`）。本机当前 `shadow`（只记账不拦）。
- 只拦 `Agent`/`Task`/`Workflow` 三类工具（`:102`）；`general-purpose` 在无账本时
  仅 `readonly`/`light` 放行（`:110`）。
- 审计写 `~/.zcode/expert-system/guard/guard-audit.jsonl`；连续 3 次写失败 → 断路器 deny。
- 锚点签名 HMAC-SHA256：light/readonly 为 v3（携带 `degrade_scope`），其余 v2；
  验签失败一律按「无锚点」处理。改签名逻辑需同步 `zcode_dev_workflow.py` 与 `tests/test_guard_anchor.py`。

## 六、已知陷阱（实测）

| 陷阱 | 说明 |
|---|---|
| `CLAUDE_*` 不是宿主信号 | ZCode 会注入 `CLAUDE_PROJECT_DIR` 等兼容变量；判定宿主只认 `ZCODE_*`（`:122-126`）。写宿主探测时别把 `CLAUDE_*` 当真 |
| Mimosa 钩子按**文件名字面量**拦 Bash | 命令行里出现 `install.js`、`cat -n`、重定向等会被判「写源码」而拒绝。读这类文件改用 Read 工具，或把路径拼成变量 |
| 6 个废弃空壳**已删除** | `install-claude-code.js`、`install-qoder.js`、`cc-uninstall.js`、`qoder-agent-records.js`、`target-menu.js`、`tests/test_qoder_install.py` 已于 2026-12-07 随「仅适配 ZCode」物理删除。若在旧文档/旧分支里看到它们，是历史记录 |
| `scripts/*.js` 白名单是 npm glob | `package.json.files` 里的 `scripts/*.js` 字面 `existsSync` 必然 false，这是正常的，不是缺文件 |
| 文档声称 ≠ 实盘 | `SKILL.md` 的「相关文件」表曾写错数量，现已与实盘一致（5 角色 / 6 份 `stage-S*.md`，缺 S6、S7 / 4 模板）。**改文档前先 `ls` 核对**——本行此前自身就过期了，是「提醒别人核对的东西自己没核对」的例子 |
| 三套宿主适配只剩一套 | 2026-12-07 起 `hooks/` 下只剩 `hooks.json` + 两个 `.mjs`；`claude-hooks.json` / `qoder-hooks.json` 已物理删除（`install.js` 仅在清理缓存时按 `DEPRECATED_HOOK_FILES` 清单删除历史残留） |
| 发版版本号同步点多 | `package.json`、`.zcode-plugin/plugin.json`、`config/workflow.json`、`config/experts.json`、`SKILL.md`、`README*.md`、`zcode_*.py`、`hooks/guard-dispatch.mjs` 都带版本串，漏一个就有测试红 |
| `llm_client.py` / `embedding_client.py` 是空实现桩 | `get_embedding()` 恒返回 `None`，`_call_llm()` 未配置即返回 `None`。它们**不联网**，与「本插件不配外部 LLM」的声明不冲突。别试图给它们接真 API |

## 七、改动前必读

改路由或派发：`zcode_expert_system.py`（`score_breakdown` / `build_dispatch_for_expert`）
+ `config/experts.json` + `tests/test_semantic_selection.py`。

改门禁或阶段：`config/workflow.json` 优先，其次 `scripts/workflow_check.py` 的 `check_S0..S8`
+ `tests/test_workflow_check_gates.py`（用例最密的一份）。

改安装/卸载：`scripts/install.js`（`install`/`uninstall` 双模式，函数最多的一份）
+ `scripts/installed_domains.py`/`installed-domains.js`（双语言同能力，两侧都在用）
+ `tests/test_p5_install_safety.py`。改完必须跑全量 pytest。

改守卫：`hooks/guard-dispatch.mjs` + `tests/test_dispatch_guard_hook.py`
+ `tests/test_guard_anchor.py`——守卫的任何放宽都会被这两组测试抓到。

> **不写死行数**（2026-12-08）：本节此前写「1267 行 / 2575 行 / 48 个函数 / 1011 行 /
> 868 行」，实盘早已是另一组数字（每次改动都会再变）。要规模感请现跑 `wc -l` /
> `grep -c '^function '`，别引用文档里的数字。
