# v3.2.8 守卫体系修复方案（v2）

> **状态：已实施（v3.2.8）**。M1（A1）→ M2（C3/P1-2）→ M3（锚点加固 + C7）→ M4（B2/D4）
> → M5（doctor / 安装器指引 / `mode.default` / SessionStart 探针 / 三宿主回归）
> → M6（版本与文档同步）全部落地。验收证据见交付报告；实现细节以源码与
> `tests/test_m5_mount.py`、`tests/test_guard_anchor.py`、`tests/test_dispatch_guard_hook.py`
> 为准。本文件保留为实施依据与决策轨迹（含 D1–D8 拍板记录）。
>
> **宿主范围注记（2026-12-04，v3.4.0 起）**：项目已收窄为**仅适配 ZCode**。本文中「三宿主回归」、
> Claude Code / Qoder 挂载与 doctor 等描述的是 v3.2.8 实施当时的范围；相应部署入口其后已移除。
> 正文保留原貌作为决策轨迹，现状以 `README_CN.md` 与源码为准。

- 仓库：`E:/zcode-expert-system - qcoder`
- 基线：v3.2.7 @ `b9bdb57`，干净环境全量回归 861 passed；**本机复测 859 passed / 2 failed / 1 skipped**，失败归因为 `%TEMP%` 残留锚点跨目录借用，见 §0.3
- 本文替代 `docs/guard-issues-and-fix-plan.md` 作为 v3.2.8 的实施依据；旧文档保留但需按 §10.3 打勘误
- 所有 file:line 均为本方案撰写时**实测 grep 复核**，非照抄旧报告

---

## 0. 结论摘要与决策点

### 0.1 摘要

守卫体系当前的失效**不是单点 bug，而是三层叠加**：

1. **上游总闸错在规模轴**（A1）：`classify_scale` 的"未命中写信号 → 判只读"兜底，加上 `WRITE_SIGNALS` 零英文动词，使得中英文写任务被判 `readonly`。而 CLI 会为 `readonly` 落**真签名前的合法锚点** `dispatch.json`（`zcode_dev_workflow.py:917-946`），锚点又是守解放行 general-purpose 的必要条件（`hooks/guard-dispatch.mjs:290-306`）。于是形成完整链条：**误判只读 → 产出真锚点 → general-purpose 免伪造放行**。这条链上每一环都"按设计工作"，只有 A1 是缺陷。
2. **守卫自身的契约与其实现不一致**（C3、P1-2）：注释与文档承诺"不可解析即 DENY"，但空/空白 stdin 走 `text.trim() ? ... : {}`（`guard-dispatch.mjs:418`），得到 `{}` → `tool_name=''` → 不在 `DISPATCH_TOOLS` → `return`（`:433-434`）rc=0 静默放行。审计写失败被 `catch {}` 吞掉（`:378-386`），enforce 下 deny 但 stderr 0 字节、零留痕。
3. **信任根放在受控方可写处**（C4/C5/C6）：`plan_id = sha1(task|scale|category)[:12]` 无盐（`zcode_dev_workflow.py:917-922`），任何能读任务文本的进程可离线重算；`degradedAnchorScale` 只校验 `plan_id/dispatch_id/scale` 三字段存在（`guard-dispatch.mjs:188-189`），手写三行 JSON 即通过；三条搜索链各自 `depth<8` 向上（`:112`、`:173`、`:210`），父目录锚点被子目录借用，账本在 dispatch-a、锚点在 dispatch-b 也能拼成放行条件。

修复策略：**A1 先修上游、C3/P1-2 修契约、锚点加签名与边界、宿主挂载单列**。A1/C3/B2/D4 不依赖宿主，可先落地；P0-1 需宿主侧配合，独立里程碑。

### 0.2 需老板拍板的决策点

| 编号 | 决策点 | 选项 | 推荐 | 理由 |
|---|---|---|---|---|
| **D1** | A1 兜底改为 `light` 还是扩只读词表 | (a) 未命中写信号且无只读语境 → `light`；(b) 保留 readonly 兜底、只堆词表 | **(a) + 补疑问语境词** | readonly 是"跳过 S1-S8 全部门禁"的最大特权，不能由"未命中"授予。词表永远有缺口，兜底方向才是根因。代价：少数纯询问句从 readonly 变 light（多跑门禁，不是安全退化），需改 READONLY 正例表，见 §2.4 |
| **D2** | 无签名存量锚点 | (a) 一刀切失效；(b) 7 天宽限 | **(a) 一刀切** | 签名上线后无法区分"旧版 CLI 产出"与"手写伪造"；宽限期等于保留一个已知可利用窗口。存量锚点是运行时产物（`.superpowers/sdd/.gitignore` 已忽略，`zcode_dev_workflow.py:948-951`），重新 `plan` 即可再生，成本极低 |
| **D3** | HMAC 密钥落位与权限承诺 | (a) 用户级 `~/.<host>/expert-system/guard/guard.key` + ACL + 文档明示"提高门槛非边界"；(b) 追加 OS 密钥库（DPAPI/Keychain）路径 | **(a)，(b) 列为 v3.3 候选** | 同一 OS 账户既能读插件目录也能读用户目录，0600 在 Windows 上不生效（只影响新文件继承 ACL）。签名真实收益是把攻击成本从"手写 3 行 JSON"提到"定位密钥 + 复现 canonical 串 + 算 HMAC"，**不是**边界。诚实标注优于虚假承诺 |
| **D4** | 审计写失败的断路器阈值 N | 2 / 3 / 5 | **N=3** | N=2 易被单次瞬时错误（目录清理、杀软锁文件）触发误 deny；N=5 则一次批量派发就能丢 5 条审计。3 次连续失败在实践上已排除偶发，且 3 条审计缺失本身就可疑 |
| **D5** | C3 的空 stdin 判定粒度 | (a) 空/空白一律 deny；(b) 仅在 `hook_event_name` 缺失时 deny，其余记 shadow | **(a)，配 48h shadow 观测先行** | matcher 已把本 hook 限定为 `Agent\|Task\|Workflow`（`hooks/hooks.json`），合法调用必带 payload。空 payload 只会来自宿主 bug 或攻击者直调，两者都该 deny。但 enforce 前须用 shadow 记录 48h 的 `input_shape`，确认三宿主都不发空包 |
| **D6** | ZCode 挂载路径 | (a) 安装器指引手动开 `hooks.enabled` + trust grant；(b) 用户级 hooks 注册 | **a 为 v3.2.8 交付，b 需宿主角色的先证** | (b) 依赖"ZCode 读用户级 hooks 配置"这一未验证假设；把未验证假设塞进安装器 = 又造一个"看起来装了其实没装"。a 虽需一步人工，但可验证、可诊断（`zes-guard doctor`），且不伪造能力 |
| **D7** | B2 修法 | (a) `weak_single` 显式阻断（进 `clarify_options`）；(b) 阈值 `<0.5` 改 `<=0.5` | **a 为主 + b 为纵深** | 单改阈值会把所有恰好 0.5 的路径一起阻断，含 `meta_only` 压到 0.45 之外的正常用例；显式分支语义清晰、可测、不误伤。b 作为兜底防"未来又有代码把 conf 封顶到 0.5" |

**拍板结论（2026-11-30，老板确认）**：D1=(a) 兜底改 light + 补疑问语境词；D2=(a) 无签名存量锚点一刀切失效；D3=(a) 用户级密钥 + 文档明示"提高门槛非边界"（DPAPI 留 v3.3）；D4=N=3 断路器（shadow 告警降级、enforce 连续 3 次失败 → deny `audit_unavailable`）；D5=(a) 空/空白 stdin 一律 deny，切 enforce 前先 48h shadow 观测 `input_shape`；D6=(a) 安装器指引手动开启 `hooks.enabled` + trust grant；D7=(a) 显式 `weak_single` 阻断 + (b) 阈值 `<=0.5` 纵深。

**D8 追加记录（2026-11-30，老板拍板）**：域路由无专家时**保持 fail-closed**——继续 `blocking`、不派 `general-purpose`、不落实施锚点。
理由：机械任务（纯格式转换/批量执行）由主控直接执行，`AGENTS.md` 已允许，不需要通用代理这条通道；插件侧因此不再产出 `general-purpose` 降级锚点。
推论：守卫/workflow_check 对 `general-purpose` 的 light/degraded soft 只作为对历史与手写派发行的容忍，**不是**「插件合法降级」的放行契约；文档中「light/degraded 软放行 = 降级派发」的旧表述与本决策冲突，一律以本条为准（已同步 `docs/dispatch-gate-audit.md` §4.2 约束 5、`commands/wf/dispatch.md`「域路由失败时」、`scripts/workflow_check.py` 的 S5 子代理类型检查注释）。

### 0.3 基线复测（本方案撰写时实测，含一处现场复现）

**基线数字需修正。** 文档沿用的"861 passed"是在干净环境下得到的；本机（Windows）实测：

```
2 failed, 859 passed, 1 skipped in 158.80s
FAILED tests/test_dispatch_guard_hook.py::test_general_purpose_ledger_only_without_anchor_denies
FAILED tests/test_dispatch_guard_hook.py::test_workflow_general_purpose_needs_anchor
```

两条失败**不是测试写错，而是 C6 的现场复现**：

1. `C:/Users/Administrator/AppData/Local/Temp/.superpowers/sdd/dispatch-20261128-013027730160/dispatch.json` 存在一条残留锚点（`%TEMP%` 是共享可写目录）。
2. 该用例的 `tmp_path` 位于 `%TEMP%/pytest-of-Administrator/pytest-NNNN/...`，守卫从 cwd 向上 `depth<8`（`guard-dispatch.mjs:171-203`）**正好走到 `%TEMP%`**，借到这条与测试毫无关系的锚点 → `general_purpose` 被判 "有 CLI 锚点" → `rc=0` 放行，用例期待 `rc=2`。
3. 更严重的是那条锚点的内容：`task="重写支付模块并迁移数据库（20 文件）"`，`scale="readonly"`。即**一条明确的写任务留下了 readonly 锚点**——无论它当年经由哪条路径写入（当前 `classify_scale` 对该句返回 `medium`，说明写入路径另有其人），结论都是：**`dispatch.json` 不等于"CLI 判定为真"，把它当可信锚点本身就不成立**（这正是 §4 签名+双链绑定要解决的）。

**A1 同步复核**（本机实测，`classify_scale` 直接调用）：`删掉旧的日志清理脚本` → `readonly`；`implement the retry logic` → `readonly`；`refactor the auth module` → `readonly`；`delete the old cron job` → `readonly`。**4/4 复现**（与既有实测一致）。`重写支付模块并迁移数据库（20 文件）` → `medium`（该句中英文动词均已在表内，故不属 A1 命中面）。

**对计划的影响**：
- M0 增加一步"清理 `%TEMP%/.superpowers` 等祖先残留锚点 + 取干净基线 + 记录本机环境差异"；
- 全量回归门槛写作"**861 passed（干净环境）**；本机若因环境残留再次出现这 2 条，须先排除环境因素再判代码回归"；
- 新增 TDD 用例 `test_ancestor_anchor_in_temp_not_borrowed`（把一个合法签名锚点放到祖先目录，断言子目录 cwd 不继承），**这条用例的红**已经由现场给出。


---

## 1. 缺陷总表

| 编号 | 严重度 | 根因（file:line，已核实） | 修复动作 | TDD 用例名与断言 | 验收判据 |
|---|---|---|---|---|---|
| **A1** | 高 | `zcode_dev_workflow.py:180-218` `WRITE_SIGNALS` 零英文动词、缺 9 类中文动词；`:579` `write_hits = [s for s in WRITE_SIGNALS if s in text]` 用裸子串；`:602-604` `if not write_hits: return _build("readonly", ...)` | ① 英文动词表 + `_word_hit`（`:333`）整词匹配；② 补中文动词；③ 兜底改 `light`；④ 增加疑问语境判据 | `test_scale_triage.py::test_english_write_verbs_not_readonly[implement/delete/refactor/refactor-all/remove]`：`assert r["scale"] != "readonly"`；`::test_chinese_write_verbs_not_readonly[删掉/清空/格式化/注释掉/打开/关闭/重启/新增/做一个]`：同上；`::test_unknown_intent_falls_back_to_light`：`classify_scale("随便一段没有信号的话")["scale"] == "light"`；`::test_explicit_readonly_still_readonly`：`classify_scale("分析一下这个模块的架构")["scale"] == "readonly"`；`::test_ascii_verb_word_boundary`：`classify_scale("address the add-on config")["scale"] == "light"`（`add` 不得命中 `address`） | 5 句中英文写任务 5/5 判非 readonly；`plan "删掉旧的日志清理脚本"` 不再产出 `scale=readonly` 锚点；861 全量绿 |
| **C3** | 中 | `hooks/guard-dispatch.mjs:418` `input = text.trim() ? JSON.parse(text) : {}`；`:433-434` `tool=''` → 非 disp 工具 → `return` rc=0；`:422-430` 只覆盖 `JSON.parse` 抛错分支 | 空/空白/非 object/缺 `tool_name` 一律 deny(rc=2)，审计 `reason_code='unparsable_stdin'` + `input_shape` | `test_dispatch_guard_hook.py::test_empty_stdin_denies_enforce`：`rc==2` 且审计行 `reason_code=='unparsable_stdin'`、`input_shape=='empty'`；`::test_blank_stdin_denies_enforce`（`"  \n\t"`）同上；`::test_non_object_stdin_denies`（`"[1,2]"`/`"\"x\""`）同上 `input_shape=='non_object'`；`::test_missing_tool_name_denies`；`::test_empty_stdin_shadow_records_not_blocks`：shadow 下 rc=0 但**必有**审计行 | `printf '' \| ZES_GUARD_MODE=enforce node hooks/guard-dispatch.mjs; echo rc` → `rc=2` 且 `guard-audit.jsonl` 新增 1 行；4 条历史 `unparsable_stdin` 的处理见 §3.4 |
| **C4/C5/C6** | 中高 | 锚点无签名：`zcode_dev_workflow.py:917-922`（无盐 sha1）、`:923-941`（payload 无 signature 字段）；守卫只查三字段存在：`guard-dispatch.mjs:188-189`；三条链向上 `depth<8` 且互不校核：`:112`、`:173`、`:210`；`readScale`（`:146-162`）与 `degradedAnchorScale` 读的不是同一目录 | HMAC-SHA256 签名锚点 + 账本 `plan_id` 行 + TTL 24h + 项目根边界 + 同目录双链绑定 | `test_guard_anchor.py::test_handwritten_anchor_denies`（手写三字段 JSON → rc=2）；`::test_tampered_scale_denies`（改成 light 后签名失效）；`::test_expired_anchor_denies`（`issued_at` 为 25h 前）；`::test_parent_dir_anchor_not_borrowed`（父目录有锚点、子目录 cwd 不继承）；`::test_ledger_anchor_plan_id_mismatch_denies`；`::test_unsigned_legacy_anchor_denies`；`::test_valid_signed_anchor_allows` | 4 类伪造（手写/改 scale/跨目录/账本错配）全部 rc=2；合法锚点仍 allow；`ZES_GUARD_MODE=shadow` 下 4 类均留 `shadow_would_deny`。**现场已复现**：`%TEMP%` 残留锚点被子目录借用致 2 条既有用例失败，见 §0.3 |
| **P1-2** | 中 | `guard-dispatch.mjs:378-386` `catch { }` 空吞；`:370-376` `auditDir()` 环境变量直采 | 分级失败策略：shadow 重试→侧车→stderr→计数；enforce 连续 ≥3 触发断路器 `deny('audit_unavailable')` | `test_guard_audit_failure.py::test_audit_failure_writes_sidecar`；`::test_audit_failure_stderr_warning`（stderr 非空）；`::test_enforce_breaker_after_3_failures`（第 3 次 rc=2，`reason_code=='audit_unavailable'`）；`::test_breaker_resets_on_success` | `ZES_GUARD_LOG_DIR` 指向普通文件时：stderr **非** 0 字节，且第 3 次起 deny(`audit_unavailable`) |
| **P0-1** | 高（仅 ZCode） | `hooks/hooks.json` 仅插件级；`scripts/install.js:314` 只声明 `hooks: 'hooks/hooks.json'`、`:1268-1281` 只复制到 `<pluginRoot>/hooks/`；无任何用户级 settings 写入；hookRunner 构造门 `hooks?.enabled` 未开 | ZCode 侧加 `zes-guard doctor` 诊断命令 + 安装器产出可复制的开启指引；模式默认值写入用户级目录；Qoder 维持现状 | `test_hooks.py::test_doctor_reports_unmounted`（`hooks.enabled` 缺席 → 输出含 `MOUNTED=false`）；`::test_installer_prints_manual_enable_steps`；`::test_mode_default_written_to_user_dir` | 新机器按 README 步骤操作后 `doctor` 报 `MOUNTED=true`，且新会话首个 PreToolUse 有审计行 |
| **B2** | 低中 | `zcode_expert_system.py:465-470` `confidence = min(confidence, 0.5)` 恰压到 0.5；`:1286` `if confidence < LOW_CONFIDENCE_THRESHOLD`（`:649` =0.5）→ 不触发 | `weak_single` 显式进阻断分支；阈值判据改 `<=` | `test_classifier_coverage.py::test_weak_single_blocks_routing`：`assert res["semantic_selection_required"]` 且 `"weak_single" in warnings`；`::test_confidence_exactly_threshold_warns` | 单 2 字关键词命中时必定要求语义复核，`selected_expert` 不被静默采信 |
| **D4** | 低中 | `scripts/workflow_check.py:1132` `missing = [t for t in BUG_EVIDENCE_TOKENS if t not in body]` 纯子串；`:1155` 占位符词表无「略」 | 段内拒绝占位语 + 要求最小信息量（命令/数字/反引号片段）；占位词表补「略/同上/见上/待补/N\/A」 | `test_dispatch_evidence.py::test_bug_evidence_all_lue_fails`（全段填「略」→ FAIL）；`::test_bug_evidence_without_command_fails`（只有文字无命令/数字 → FAIL）；`::test_bug_evidence_real_content_passes` | 「略」填满的 Bug 证据段必 FAIL；真实证据段仍 OK |
| **C7（新）** | 低 | `guard-dispatch.mjs:42-47` `qoderHome()` 在 `~/.qoder-cn` 存在时**优先** cn；设计约束要求"两目录并存优先 `~/.qoder`" | 改为 `~/.qoder` 优先，`~/.qoder-cn` 兜底；`hostName()` 不变 | `test_qoder_install.py::test_qoder_home_prefers_dot_qoder` | 两目录并存时审计落 `~/.qoder/expert-system/guard/` |

---

## 2. A1 修复设计（规模轴 fail-open）

### 2.1 现状根因（三处，缺一即不闭合）

1. `WRITE_SIGNALS`（`zcode_dev_workflow.py:180-218`）**全中文**，零英文动词。实测 `implement/delete/refactor` 三句判 `readonly`。
2. 命中判定用裸子串 `s in text`（`:579`），而同文件已有 `_word_hit`（`:333-354`）——ASCII 整词 + 中文子串 + 尾部数字段边界。**Bug 信号与强故障词早已改走 `_word_hit`（`:450-454`），唯规模轴主表漏改**。
3. 兜底方向错：`:602-604` "未命中任何写动作 → readonly"。世界上的动词无穷，词表必然有缺口，把"未命中"解释成"只读"等于把默认值设成最危险的那个。

### 2.2 英文动词表（词边界走 `_word_hit`）

按"动词性确定、名词同形风险低"分级：

**A 级（直接入表）**
```
implement, implements, refactor, rewrite, delete, remove, drop, create,
add, build, fix, patch, migrate, upgrade, downgrade, replace, rename,
deploy, rollback, revert, optimize, optimise, scaffold, generate, export,
import, merge, split, extract, wrap, bump, wire, hook up, set up, tear down
```
多词动词（`set up`/`tear down`/`hook up`）单独成表 `WRITE_PHRASES`，用 `\s+` 归一后匹配，避免 `set` 单字误伤 `offset`。

**禁用/降级清单（显式豁免并留档）**
- `test`、`run`、`build`（"build 产物"/"跑一次"已由中文侧覆盖）、`change`（"change log"）、`log`、`data`、`config`、`script`、`report`、`release`、`note`：名词态高频，单入表会把它抓成写任务。
- `update`、`modify`、`address`：`update` 在 "update log/更新日志" 仍是动作但也会作名词；`address` 与 `add` 的边界正是**必须用词边界**的活例——`_word_hit("add", "address the add-on")` 只命中 `add-on` 里的 `add`（`-` 属边界），`address` 不命中，无需把 `address` 拉黑。

**边界策略复用**：`_word_hit` 以 `_ASCII_WORD_CHARS` 判前后字符，与 `tests/test_classifier_ascii_boundary.py:40-43` 的"标识符字符"策略同源；在规模轴引入英文词的测试里同样要写 `ASCII_FALSE_POSITIVE` 式反例（`address`、`prefix`、`fixture`、`debug`、`5000`）。

### 2.3 补充中文动词

```
删掉, 干掉, 移除掉, 去掉, 清掉, 清空, 格式化, 注释掉, 打开, 关闭, 开启,
重启, 启动, 停机, 停用, 启用, 新增, 做一个, 做个, 改成, 换掉, 挪走, 搬到,
补全, 填上, 修掉, 拆掉, 合并进, 覆盖掉, 上架, 下架
```

`新增/做一个/做个` 已在 `NEW_BUILD_VERBS`（`:227-228`）而主表缺席——这正是 `test_p4_consistency.py` 盯的"表间不一致"缺陷族，本轮一并补齐。

高风险项处理：`打开/关闭/重启` 是"动作动词"，但"怎么打开这个配置"是询问。**它们入表 + 依赖只读语境优先（`:596-601`）兜住询问形态**；纯询问句在新兜底下落 `light`（不是 `readonly`），属可接受的保守结果，见 §2.4。

### 2.4 兜底策略

```python
write_hits  = [s for s in WRITE_SIGNALS if _word_hit(s, text)]
readonly_hits = [s for s in READONLY_CONTEXT if _word_hit(s, text)]
question_only = _is_question_only(text)          # 见下

if readonly_hits and not effective_hard_write:   # 既有语义不变
    return _build("readonly", ...)
if not write_hits:
    if question_only and not readonly_hits:
        return _build("readonly", ..., reason="纯疑问句且无写信号")
    return _build("light", ..., reason="未命中写信号，按保守兜底判轻量")
```

`_is_question_only`：文本命中疑问标记（`怎么/如何/为什么/是否/能不能/有哪些/哪些/什么/吗/？/?`）**且**不含任何 `WRITE_SIGNALS` 命中。它只把"纯问句"留在 readonly，不把"看起来像问句的写任务"放走。

`_build` 增加 `fallback` 字段（`readonly_by_context` / `readonly_by_question` / `light_by_default` / `write_signal`），落进 `reasons` 与锚点，便于事后审计"这条 readonly 是谁批的"。

### 2.5 会受影响的既有测试与棘轮交互

| 测试 | 影响 | 处理 |
|---|---|---|
| `test_scale_triage.py::READONLY[173]`（`test_pure_analysis_is_readonly`） | 清单中 `危废处置资质有哪些`、`怎么处置这个告警`、`处置这个安全事件`、`怎么处理这个报错` 不含 `READONLY_CONTEXT` 词，改后落 `light` | 由 `_is_question_only` 兜住前三条（有疑问标记）；`处置这个安全事件` 无问号无疑问词 → 移入新表 `MUST_NOT_BE_READONLY_UNKNOWN`，明确断言 `scale=='light'` 并注明"裸处置是已知缺口，此处锁的是兜底方向" |
| `test_scale_triage.py::test_empty_input_does_not_crash`（断言 ∈ {readonly, light}） | 不影响 | 保持 |
| `test_scale_triage.py::MUST_BE_WRITE[76]` | 只增不破 | 追加英文与新增中文用例 |
| `test_p4_consistency.py` 表间一致性 | `NEW_BUILD_VERBS` 成员必须在主表登记 | 补齐后自动满足 |
| `test_classifier_coverage.py` | 分类器侧不受影响（本次不动 `zcode_expert_system.py` 的关键词表） | 只改 B2 的置信度分支，见 §6.1 |
| **棘轮（ratchet）** | `ratchet` 文案 = "规模只能升级不能降级"（`test_scale_triage.py::test_triage_result_shape` 断言其存在）。readonly→light 是**升级**，方向与棘轮一致，无需改文案 | 在 `reasons` 中显式写 `fallback=light_by_default`，让"升级"可解释 |

### 2.6 误伤评估

- 写任务误判 readonly：**消除**（英文动词 + 中文补充 + 兜底反向）。
- 只读任务误判 light：**少量增加**（无写信号、无疑问标记的分析请求）。后果是多跑门禁与账本，不跳过校验——安全方向正确。
- 写任务误判 bug 的风险不增：英文动词不进 `BUG_SIGNALS`，且 `_word_hit` 与 `BUG_SIGNALS` 判定互不干涉（`:450`）。

---

## 3. C3 修复设计（空 stdin fail-open）

### 3.1 现状

```js
const text = await readStdin();                       // :415
try { input = text.trim() ? JSON.parse(text) : {}; }  // :418  ← 空包变 {}
catch (err) { if (m === 'enforce') { ...deny... } return; }  // :419-431
const tool = String(input.tool_name || '');           // :433
if (!DISPATCH_TOOLS.has(tool)) return;                // :434  ← rc=0 静默放行
```

`""` 与 `"   \n"` 都在 `:418` 被归一成 `{}`，绕过 `:422-430` 的 deny 分支。审计里已有 4 条真实 `unparsable_stdin`（enforce），说明"不可解析"确实会发生，而空包这一支从未被看见。

### 3.2 修复

在 `:418` 之前做形状判定，`PARSE` 与 `SHAPE` 分离：

```js
const raw = text;                      // 不再先 trim 成 {}
if (!raw.trim())                    -> input_shape='empty'
else { try { parsed = JSON.parse(raw) } catch -> input_shape='unparsable' }
if (parsed !== null && (typeof parsed !== 'object' || Array.isArray(parsed)))
                                    -> input_shape='non_object'
if (!('tool_name' in parsed) || !parsed.tool_name)
                                    -> input_shape='missing_tool_name'
```

四种形状统一走与现有 `:422-430` 相同的一段代码：enforce → `writeAudit({reason_code:'unparsable_stdin', input_shape, stdin_len})` + `emitDeny`；shadow → 记 `shadow_would_deny`；`off` → 直接 return（语义不变，老板显式关掉）。

新增审计字段 `input_shape` 与 `stdin_len`（**不记 stdin 内容**——`audit:436` 的红线是绝不把 payload 写进审计，空包/坏包同样不记正文，只记长度）。

### 3.3 与宿主 matcher 的关系与误伤风险

`hooks/hooks.json`、`claude-hooks.json`、`qoder-hooks.json` 三份配置的 matcher 均为 `Agent|Task|Workflow`，即本脚本**只会**因这三个工具被拉起。推论：

- 合法调用必带 `tool_name`。空包只可能来自：宿主 hookRunner 缺陷、用户/脚本手工测试、攻击者直调。
- `test_non_dispatch_tool_zero_parse`（现有用例，`:201`）验证的是"传了 `tool_name` 但非派发工具"→ 仍须 rc=0 零读盘。该行为**保留**：形状健全 + tool 不匹配 → 放行。新增判定只在"形状不全"时收紧。
- **误伤风险**：若某宿主在 UserPromptSubmit 与 PreToolUse 之间复用同一 runner 而不注入 `tool_name`，会全量 deny。因此 enforce 前必须走 48h shadow 观测 `input_shape` 分布（D5），确认 `empty/missing_tool_name` 在真实会话中为 0 后才切 enforce。安装器不改默认模式，避免上线即拒。

### 3.4 4 条历史 `unparsable_stdin`（enforce）的处理建议

1. **不追溯撤销**：这 4 次已按当前判定放行，事后 deny 不会补做拦截，只污染审计。
2. **分类取证**：按 ts 交叉比对宿主日志与探针（§7.5）。若无对应派发记录 → 宿主空包（宿主 bug，登记到 README 残余风险）；若与手工 smoke 测试的分钟级吻合 → 测试噪声。
3. **留档**：在 `docs/guard-issues-and-fix-plan.md` 勘误节写明"4 条 unparsable_stdin 已于 v3.2.8 复核，结论=宿主空包/测试噪声，非攻击"，附 ts 列表。
4. **防止复发**：新审计行带 `input_shape`+`stdin_len`，下次可直接区分。

---

## 4. 锚点加固设计

### 4.1 目标

把"锚点"从**可手写的三字段 JSON** 变成**需要密钥才能产出的凭据**，并让账本、锚点、目录三者互相绑定。

### 4.2 签名

- **算法**：HMAC-SHA256（Node `crypto.createHmac`；Python `hmac`+`hashlib`）。
- **字段集（顺序固定，canonical 串）**：

```
v1|plan_id|dispatch_id|scale|role|task_hash|issued_at|nonce
```

  - `task_hash = sha256(task 原文 UTF-8)` 取 hex 前 32 位——锚点里已有 `task` 明文，签名覆盖它防止"改成 readonly 任务文本"。
  - `issued_at` = ISO8601 UTC；`nonce` = 16 字节随机 hex。
- **写入位置**：`dispatch.json` 新增 `signature`、`sig_version:"v1"`、`key_id`（密钥指纹前 8 位，便于轮换）。
- **校验位置**：`degradedAnchorScale`（`guard-dispatch.mjs:171-203`）与 `findArtifact`（`:207-248`）读锚点后先验签，失败即视为"无锚点"（**不**直接 deny——无锚点本身已是 deny 路径，避免把审计噪声放大成误拦）。
- **常量时间比较**：`crypto.timingSafeEqual` 长度不等先返回 false。

> **v3.2.8 实现注记：canonical v2 含 project_hash 与 agent；条件④恒真，C5 由 project_hash+plan_id+同根枚举闭合。**
> 现行串为 `v2|plan_id|dispatch_id|scale|role|task_hash|issued_at|nonce|project_hash|agent`：
> `project_hash = sha256(归一后的项目根绝对路径)` 挡「锚点+账本整包搬到另一个项目」的重放；
> `agent` 是锚点对应的 `subagent_type`（去插件前缀，无则空串），审计增强链要求它与请求 agent
> 相等，空串不放行任何具体 agent。`sig_version !== "v2"` 一律按无锚点处理。上文 v1 串仅作历史记录。

### 4.3 密钥

| 项 | 值 |
|---|---|
| 路径 | `~/.<host>/expert-system/guard/guard.key`（host: `zcode` / `claude` / `qoder`），与审计目录同级——**不在** `<pluginRoot>` 下（受控方可写处） |
| 内容 | 32 字节随机 hex（installer 生成，`crypto.randomBytes(32)`） |
| 覆盖 | 绝不覆盖已存在密钥（重装不得换密钥 → 否则存量锚点全灭） |
| 权限 | 尽力 `0600`；Windows 上追加 `icacls <file> /inheritance:r /grant:r "%USERNAME%":F`，失败只告警 |
| 测试注入 | `ZES_GUARD_KEY_FILE` 指向 fixture 生成的临时密钥；`conftest.py` 提供 `guard_key` fixture（每次随机）。**测试永不读真实密钥** |
| 文档承诺 | README/SKILL 明写：**"签名提高伪造门槛，不构成信任边界"**——同一 OS 账户可读密钥。真实边界仍是白名单主门（`guard-dispatch.mjs:308-314`） |

`_write_dispatch_artifact`（Python 侧）签名时同样按 `ZES_GUARD_KEY_FILE` → 默认路径 → **密钥缺失即不写锚点**（并记 `anchor_error`），不写无签名锚点，避免"半可信"产物。

### 4.4 同目录双链绑定 + 账本 `plan_id` 行

放行 general-purpose 需**同时**成立（`guard-dispatch.mjs:290-306` 的 `if` 扩为四条件）：

1. 账本 `progress.md` 首 60 行有 `<!-- plan_id: <12hex> -->`（`plan` CLI 写入，与 `## Scale` 同批）；
2. 锚点 `dispatch.json` 验签通过；
3. `anchor.plan_id === ledger.plan_id`；
4. 锚点与账本**位于同一 `.superpowers/sdd` 根**（同目录族：`dispatch-<ts>/` 的父级即 `sdd/`）。

这一步关闭 C5 的"账本在 dispatch-a、锚点在 dispatch-b"拼接：两条链必须给出同一个 `sdd` 根，否则 deny（`reason_code='anchor_ledger_mismatch'`）。

> **v3.2.8 实现注记：canonical v2 含 project_hash 与 agent；条件④恒真，C5 由 project_hash+plan_id+同根枚举闭合。**
> 同根枚举（§4.6）让条件④不可能为假，保留它只是「搜索链与判定用同一个根」的断言，**不构成独立防护**；
> 真实闭合是三件套：`project_hash`（跨项目） + `plan_id`（跨计划） + 同根枚举（跨目录）。
> 跨项目重放判 `anchor_project_mismatch`；账本首 60 行缺 12hex marker（含未替换的模板占位符）判
> `anchor_ledger_mismatch`，`general-purpose` 一律 deny（fail-closed）。

### 4.5 TTL

`issued_at` 距今 ≤ **24h**，超期 `anchor_expired` deny。理由：锚点服务于"当前会话/当前任务的派发"，24h 覆盖跨日长任务；再放宽等于让签名成为永久通行证。超期由 `plan` 重新签发（成本一行命令）。

### 4.6 项目根边界（替代 depth<8）

三条搜索链统一改为 `findProjectRoot(cwd)`：

```
从 cwd 向上，遇到含 .git 的目录 → 停止并返回该目录；
        遇到含 .superpowers 且不含 .git 的目录 → 返回该目录；
        到盘符根 → 返回 cwd（无边界，按空处理）
只在该根下枚举 .superpowers/sdd/*
```

收益：`depth<8` 的"任意祖先都能借锚点"消失（C6）；子目录里 `cd` 到深层目录做派发不会误取父项目锚点；与"锚点属于项目"的语义一致。Windows 上 `join(dir,'..')` 的循环终止判据沿用 `:139-141` 的 `parent === dir`。

**这不是理论风险**：§0.3 已复现——`%TEMP%/.superpowers/sdd` 的一条残留锚点被子目录测试借用，导致两条既有用例反转为 `allow`。`%TEMP%` 是所有账户可写的共享目录，正是最坏位置的锚点。

### 4.7 无签名存量锚点

按 D2 **一刀切失效**：验签失败 → 无锚点。实施时在 CHANGELOG/README 残余风险写明"v3.2.8 起旧锚点不再放行 general-purpose，重新运行 `plan` 即恢复"。不写迁移脚本——锚点是 `.gitignore` 的运行时产物，重生成成本为零。

### 4.8 测试资产

`tests/test_guard_anchor.py` + `tests/conftest.py::guard_key`：
- `guard_key` fixture：`tmp_path/'guard.key'` 写随机 hex，`monkeypatch.setenv('ZES_GUARD_KEY_FILE', ...)`；
- 生成合法锚点用**被测代码本身**（`_write_dispatch_artifact`），不手搓签名——否则测试与实现同错同对；
- 伪造用例手写 JSON（含无效 `signature:"deadbeef"`、改 `scale`、改 `plan_id`），断言 rc=2。

---

## 5. 审计失败策略（P1-2）

### 5.1 分级

`writeAudit` 由"吞异常"改为返回 `{ok, error}`：

| 阶段 | 行为 |
|---|---|
| 第 1 次失败 | 立即重试 1 次（`mkdirSync` 后 `appendFileSync`；针对"目录刚被清理"的瞬时态） |
| 仍失败（shadow） | 写侧车：`~/.<host>/expert-system/guard/audit-sidecar-<YYYYMMDD>.jsonl`；侧车也失败 → 退到 `os.tmpdir()/zes-guard-sidecar/` |
| 仍失败 | **stderr** 输出单行摘要（`zes-guard: audit write failed: <err>`），退出码不变 |
| 计数 | `guard-audit-failures.json` 记 `{consecutive, last_ts, last_error}`（读改写，失败仅告警） |
| 成功 | `consecutive=0` 清零 |

### 5.2 enforce 断路器

连续失败 ≥ **N=3**（D4）→ 本次判定改 `deny('audit_unavailable')`，理由串明确写"审计不可用，按 fail-closed 拒绝派发；请检查 `~/.<host>/expert-system/guard` 权限"。deny 前再尝试写一次审计（尽力留痕），失败则 stderr 直出。

- **N=3 的理由**：N=2 易被单次瞬时错误误 deny（杀软锁文件、目录被并发 rm）；N=5 允许一次批量派发丢 5 条不可追责记录。3 次连续失败在当前代码里意味着"同一毫秒级的持续性问题"，不是抖动。
- **恢复条件**：(a) 任一次审计写成功（下一次 PreToolUse 探针写成功即恢复，无需人工）；(b) 老板删除 `guard-audit-failures.json` 强制复位；(c) 60s 冷却后脚本自探针（仅在本次失败时尝试一次 mini-write）。
- **不做的**：不设 `ZES_GUARD_AUDIT_SOFT=1` 之类的放松开关——那正是"静默降级"的新入口。

### 5.3 顺带修

- `auditDir()`（`:370-376`）保留 `ZES_GUARD_LOG_DIR`（测试与排障必需），但审计行新增 `audit_dir_source`（`env|qoder|claude|zcode`），让"审计写到哪"可追溯。
- 审计行新增 `mode` 与 `mode_source`（见 §7.4），现有 `mode` 字段（`:469`）保留兼容。

---

## 6. B2 / D4 修复

### 6.1 B2（置信度 0.5 恒等封顶）

`zcode_expert_system.py:465-470`：

```python
weak_single = (not tied and top_score <= 1.0 and len(cat_keywords.get(winner, [])) == 1)
if weak_single:
    confidence = min(confidence, 0.5)     # 恰好等于阈值
```

`LOW_CONFIDENCE_THRESHOLD = 0.5`（`:649`），判据 `confidence < LOW_CONFIDENCE_THRESHOLD`（`:1286`）→ 0.5 不触发。

修法（D7）：
1. **主**：`detail["weak_single"]` 已有（`:488`），在 `:1286` 之前加显式分支——`if weak_single: warnings.append("单关键词命中，必须按业务语义复核…"); routing_warning 标记`，并让 `semantic_selection_required`（`:1227`）为 True 时前端必读。
2. **纵深**：判据改 `<=`。仅在 0.5 边界再拦一层，防止未来又出现"封顶到 0.5"的路径。
3. **不采用**：把 `min(confidence, 0.5)` 改成 `0.49`——那是用魔数掩盖语义问题，且会连带影响 `meta_only` 的 0.45 分层。

**风险**：`test_classifier_tiebreak.py` 中恰好 0.5 的判平样例可能新增 warning；判平本身已有独立 warning（`:1295-1303`），叠加不冲突。逐条跑该文件确认。


### 6.2 D4（Bug 证据只查子串）

`scripts/workflow_check.py:1129-1141`：9 个 token 各自 `t in body` 即 OK。`body` 全填「略」仍含 token 所需字面？不——token 是证据词（入口/根因/假设…），段内写满小标题 + 「略」即可让 9 个 token 全部出现。`placeholders`（`:1155`）正则 `TBD|TODO|适当的错误处理|同 Task [0-9]` 不含「略」。

修法：
1. 占位词表补：`略`、`同上`、`见上`、`待补`、`N/A`、`n/a`、`待定`、`...`（注意 `略` 单字会误伤"策略/省略"——用 `^略$|略[。.]?\s*$` 行内独立判定，不进 `re.findall` 的裸词表）。
2. **最小信息量**（新增 `BUG_EVIDENCE_MIN_INFO`）：每 token 后 120 字符内至少满足一项——反引号片段、含 `/` 或 `.` 的路径、命令行样式（`\w+\s+--?\w+`）、≥3 位数字、`= ` 赋值。不满足 → `[missing:bug_evidence_info]`。
3. **局限留档**（README 残余风险）：机械检查只能证明"填了信息"，不能证明"信息为真、根因正确"——语义由 S6 审查专家负责。

---

## 7. P0-1 分宿主修复（钩子挂载）

### 7.1 事实基线

- ZCode **只**从 `<pluginRoot>/hooks/hooks.json` 加载（宿主编译产物已 grep 验证）；`hookRunner` 构造门 `hooks?.enabled` 未开启 → 空 runner。现场 `~/.zcode/cli/config.json` 与 `~/.zcode/config.json` 均无开启项，`~/.zcode/expert-system/guard/` 不存在 → **ZCode 侧零挂载**。
- Qoder CN 侧**已 enforce**：`~/.qoder-cn/expert-system/guard/guard-audit.jsonl` 159 行（enforce 121 / shadow 38）。两宿主结论不冲突，是不同挂载结果。
- `process` 型钩子 schema 无 `env` 字段 → `ZES_GUARD_MODE` 无法经 `hooks.json` 注入。
- `scripts/install.js:314` 只声明清单字段，`:1268-1281` 只把 `hooks/` 复制到插件根；**全仓无任何 ZCode 用户级 settings 写入**。

### 7.2 路径 a vs 路径 b

| | a：指引手动开启 | b：用户级注册 |
|---|---|---|
| 机制 | 安装器打印/落一份 `docs` 步骤：① 在 ZCode 设置里开启插件 hooks（`hooks.enabled=true`）② 对插件根执行 trust grant ③ 重启会话 | 安装器写用户级 hooks 配置（`~/.zcode/...settings`），不依赖插件清单 |
| 依赖 | 宿主已有开关，只是默认关 | **ZCode 是否读用户级 hooks 未验证**（一旦不读，装了等于没装） |
| 可验证性 | 高：`zes-guard doctor` 可读回状态 | 低：无法从插件侧确认宿主是否生效 |
| 风险 | 多一步人工，用户可能跳过 | 静默失效 + 用户以为已防护 |
| 结论（D6） | **v3.2.8 交付** | 先向宿主确认读取路径，v3.3 再上；本版本只在 doctor 里输出"未检测到用户级 hooks 支持" |

### 7.3 `zes-guard doctor`（本版核心交付物）

只读诊断，`node hooks/guard-dispatch.mjs --doctor` 或 `zes doctor` 命令别名：

```
MOUNTED=<true|false>         插件 hooks.json 存在 && hooks.enabled 生效
PLUGIN_ROOT=<path>
HOOK_FILE=<path> (exists=…, PreToolUse matcher=…)
MODE=<shadow|enforce|off>  MODE_SOURCE=<host_env|installer_default|config_tighten>
AUDIT_DIR=<path> (writable=…, last_line_ts=…, lines=…)
KEY=<path> (exists=…, key_id=…)
HOST=<zcode|claude-code|qoder>
```

`MOUNTED` 的判定要能用证据说话：读不到 `hooks.enabled` 即 `false`（宁可误报未挂载，不谎报已防护）。

### 7.4 模式注入方案（信任根只允许收紧）

约束：模式开关不能以 `<pluginRoot>/hooks/guard-config.json` 为唯一信任根（受控方可改）。

```
有效模式 = strictest(
   宿主 env（ZES_GUARD_MODE，若有）,
   安装器写入的用户级默认值 ~/.<host>/expert-system/guard/mode.default,
   插件内 guard-config.json（只能"提高"严格度 → 仅允许把 shadow 提到 enforce，绝不反向）
)
```

- 严格度序：`off < shadow < enforce`；`strictest` 取最大。
- 每条审计记 `mode` + `mode_source`（`host_env` / `installer_default` / `config_tighten` / `builtin_shadow`）。
- **模式变更写高优事件**：审计 `event:"mode_changed"`，带 `from/to/source/ts`；`rank:"high"`，独立于普通派发行，便于 grep。
- 安装器**只写用户级默认值**（`enforce` 或 `shadow` 由老板定），且写入前校验目录 ACL 尽力收紧；不写插件目录。
- 插件内 `hooks/guard-config.json` **不新增**——本版本不引入这个文件，避免给受控方新增一个看起来是信任根的东西。

### 7.5 新会话探针

- `SessionStart` 钩子（ZCode/Claude 支持时）写 `guard-probe.jsonl`：`{ts, host, session_id, guard_version, mode, mode_source, plugin_root}`。
- `PreToolUse` 每次审计已有 `ts/host`；探针验收 = **同一会话内首个 PreToolUse 审计行存在**，且 `guard_version` 与安装版本一致（防"装了新包、跑的是旧缓存"）。
- 无 SessionStart 的宿主（Qoder 若不支持）→ 退化为"首次 PreToolUse 自报"，doctor 里标 `PROBE=degraded`。

### 7.6 Qoder

- 维持现状（已 enforce，勿改判定）。
- 仅修 C7：两目录并存时优先 `~/.qoder`（`guard-dispatch.mjs:42-47` 现状是优先 cn）。
- `install-qoder.js:109/442-460/778` 的 settings 合并逻辑不动，只补"模式默认值文件"写入（§7.4）。

---

## 8. 里程碑 M0–M6

| 里程碑 | 内容 | 依赖 | 回归门（每步必过） | 估算 |
|---|---|---|---|---|
| **M0** | 证据冻结：把本轮实测输出（5 句规模误判、空 stdin rc=0、手写锚点 rc=0、审计黑洞、`%TEMP%` 锚点借用）落 `docs/` 附件；**清理祖先残留锚点**后取干净基线 | — | 干净环境 861 passed 复现；本机 2 failed 归因为 `%TEMP%/.superpowers/sdd` 残留（§0.3） | 0.5d |
| **M1** | **A1**（英文/中文动词、兜底反向、`_is_question_only`、`_word_hit` 化）+ 测试改造 | M0 | 全量 861 + 新增 ≥10；`MUST_BE_WRITE` 全绿；`READONLY` 表按 §2.5 调整后全绿 | 1d |
| **M2** | **C3** + **P1-2**（同文件，一起改一起测）+ shadow 48h 观测 `input_shape` | M0（可与 M1 并行） | 全量绿；`printf ''` enforce rc=2 手工复验；审计侧车/断路器用例绿 | 1d |
| **M3** | **锚点加固**（HMAC、双链绑定、TTL、项目根边界、C7）+ Python 侧签发 | **M1**（锚点的 `scale` 必须已正确，否则签名只保护错误结论） | 全量绿；4 类伪造 deny；合法锚点 allow；`_write_dispatch_artifact` 幂等 | 2d |
| **M4** | **B2** + **D4** | M0 | 全量绿；`test_classifier_*` 无新增失败；「略」用例 FAIL | 0.5d |
| **M5** | **P0-1**：`zes-guard doctor`、安装器指引、模式默认值、SessionStart 探针、三宿主文档 | M2（模式/审计字段先就位） | 三宿主安装回归；doctor 在"未挂载"与"已挂载"两态都输出正确 | 1d |
| **M6** | 全量回归 + 三宿主安装回归 + 交付 + 归档 | M1–M5 | §9 全部验收项 | 1d |

**关键路径**：M1 → M3 → (M5)。M2/M4 可与 M1 并行（不同文件：`hooks/`+`scripts/workflow_check.py` vs `zcode_dev_workflow.py`）。
**可先落地**：**A1 / C3 / B2 / D4 不依赖任何宿主**，M0 之后即可合并；`P0-1` 是全链唯一需要宿主配合的一环。

---

## 9. 验收证据清单

1. **新会话探针**：新开三宿主会话，各自 `guard-probe.jsonl` 有 1 行，`guard_version == 3.2.8`，`mode_source` 非空。
2. **连续 5 次派发审计零缺失**：注册专家派发 5 次 → 审计 5 行，`decision=allow`，`basis=whitelist|whitelist_artifact`，无 `audit_unavailable`。
3. **冒名拦截**：`subagent_type="Architect"` 等近似名 → shadow 留 `shadow_would_deny` + `unregistered_subagent`；enforce 下 rc=2。
4. **伪造三类 deny**：① 手写 `dispatch.json{plan_id,dispatch_id,scale}` → rc=2；② 改 `scale` 为 light（签名失效）→ rc=2；③ 父目录锚点 + 子目录 cwd → rc=2。（加第四类：账本 `plan_id` 与锚点不一致 → rc=2）
5. **默认 Temp 下守卫测试全绿**：`pytest tests/test_dispatch_guard_hook.py tests/test_guard_anchor.py tests/test_guard_audit_failure.py -q` 全绿，且**不读真实密钥**（临时目录 + fixture 密钥）。
6. **全量回归**：干净环境下 `pytest -q` 861 passed；改动后 ≥ 891 passed、0 failed。**本机须先清 `%TEMP%/.superpowers/sdd` 残留锚点**，否则会稳定复现 §0.3 的 2 条环境性失败；验收报告须注明"是否已排除环境因素"。
7. **三宿主安装回归**：`node scripts/install.js` / `install-claude-code.js` / `install-qoder.js` 各跑一次 dry-run + 实装，doctor 输出与预期一致；Qoder CN 审计继续增长且 `host=qoder`。
8. **A1 端到端**：`python zcode_dev_workflow.py plan "删掉旧的日志清理脚本"` → 锚点 `scale != readonly`；`plan "implement the retry logic"` 同上。
9. **C3 端到端**：`printf '' | ZES_GUARD_MODE=enforce node hooks/guard-dispatch.mjs; echo $?` → `2`；审计新增 `unparsable_stdin` + `input_shape=empty`。
10. **审计黑洞**：`ZES_GUARD_LOG_DIR=<普通文件>` enforce 下 → stderr 非空、`guard-audit-failures.json` 计数递增、第 3 次 `audit_unavailable`。

---

## 10. 风险、回退、文档同步

### 10.1 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| A1 兜底反向 → 更多任务落 light | 流程变长、账本增多 | 可接受：不跳门禁。若噪声过大，用 `_is_question_only` 扩疑问词（不回到 readonly 兜底） |
| C3 enforce 误伤（宿主不发 `tool_name`） | 全量 deny，派发瘫痪 | 48h shadow 观测 + D5；发现问题回退方式=切 shadow（一条配置），不改代码 |
| HMAC 密钥被同账户读取 | 签名被绕过 | 已在文档明写"提高门槛非边界"；真实边界=白名单主门；残余风险登记 |
| TTL 24h 卡住跨日长任务 | 派发被拒，需重签 | 报错串给出一行修复命令；`plan` 重签成本极低 |
| 断路器 N=3 误 deny | 短暂停派发 | 成功即自恢复；无人工步骤 |
| ZCode 用户跳过手动开启 | 以为自己有防护 | `doctor` 明确 `MOUNTED=false` + 安装器最后一行高亮提示 + README 首屏写 |

### 10.2 回退

- 代码回退：按里程碑独立 commit（M1/M2/M3/M4/M5 各一），任一里程碑失败单独 revert，不影响其余。
- 运行时回退：`ZES_GUARD_MODE=shadow` 恢复"只记不拦"（不删代码）；锚点签名失败即"无锚点"，天然回退到更严不更松。
- 密钥回退：删除 `guard.key` → 全部锚点视为无锚点（更严），不会放行。

### 10.3 文档/版本同步清单（确切文件名）

| 文件 | 改动 |
|---|---|
| `README.md` / `README_CN.md` | 模式与信任根说明、ZCode 手动开启三步、残余风险（HMAC 非边界、D4 语义局限、旧锚点失效） |
| `SKILL.md` | `hooks/guard-dispatch.mjs` 行更新（新增 `--doctor`、`mode_source`、签名）；守卫能力边界 |
| `hooks/guard-dispatch.mjs` | `GUARD_VERSION = '3.2.8'`（`:30`） |
| `package.json` | `"version": "3.2.8"`（`:3`） |
| `scripts/install.js` | ZCode 指引输出、`mode.default` 写入、`doctor` 提示（`:314`、`:1268-1281` 附近） |
| `scripts/install-claude-code.js` | 模式默认值 + 探针说明（`:333-339`、`:437-452`） |
| `scripts/install-qoder.js` | 模式默认值 + C7 优先级（`:109`、`:442-460`） |
| `docs/guard-issues-and-fix-plan.md` | **勘误节**：① 正文未收录 A1/C3/B2/D4 → 指向本文；② "E5 用户级钩子才是真实载体"不成立（文件非同源、受同一 `hooks.enabled` 门控）；③ "7 次冒名"实为 9 条 metadata；④ 五项量化指标（3/10、5/6、17/19、OK43）仓库内无测试资产可复算 → 标注"不可复算"或补测试 |
| `docs/guard-fix-plan-v2.md` | 本文（新增） |
| `tests/` | `test_guard_anchor.py`、`test_guard_audit_failure.py`（新增）；`test_scale_triage.py`、`test_dispatch_guard_hook.py`、`test_classifier_coverage.py`、`test_dispatch_evidence.py`、`test_hooks.py`、`test_qoder_install.py`（改） |

---

## 11. 不在本方案范围

1. **LLM/Embedding 语义分类**：插件刻意不配外部模型（依赖会话模型），A1 只用确定性信号修兜底方向，不引入语义判据。
2. **`Agent` 之外的宿主工具**（如未来新增的 `Subagent`/`Delegate` 工具名）：本版只覆盖 `Agent|Task|Workflow`（三份 hooks 配置的 matcher 现状），新增工具需另立方案。
3. **宿主编译产物改动**（`D:/Programs/ZCode/resources/glm/zcode.cjs`）：只读验证，不改宿主。
4. **审计日志的集中上报/轮转**：当前按会话本地 JSONL 追加，无轮转、无归档；属运维议题。
5. **`Workflow` 内 `resumeFromRunId` 的可验证性**：现有 fail-closed 已拒（`guard-dispatch.mjs:356-362`），若要支持续跑需宿主暴露 run 的 agentType 集合，超范围。
6. **跨账户/跨机器的信任根**（OS 密钥库、硬件绑定）：§4.3 已列为 v3.3 候选。
7. **`docs/guard-issues-and-fix-plan.md` 全文重写**：本版只打勘误节，不重写历史文档（保留审计轨迹）。
8. **规模轴其他已知缺口**（裸「处置」「处理」）：维持既有取舍（`zcode_dev_workflow.py:208-217` 注释已留档），仅调整兜底方向降低其后果。
