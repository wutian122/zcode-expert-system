# zcode-expert-system v3.2.7 守卫体系：问题清单与修复方案

> 依据：全功能测试（2026-11-28/29，机验 30 条 + 会话线 19 项真实会话，两轮独立专家复核）+ 宿主运行时反查（ZCode 4.0.0 bundle `zcode.cjs`）+ 生产现场取证。
> 配套文档：修复计划详细版见 [guard-fix-plan.md](guard-fix-plan.md)；守卫设计审计见 [dispatch-gate-audit.md](dispatch-gate-audit.md)。
> 状态：问题全部经实测/源码/现场取证确认；**修复已随 v3.2.8 实施**（守卫、doctor、安装/卸载口径与文档对齐均已落地，见 `README_CN.md`「卸载清理矩阵」与 `scripts/install*.js`）。

---

## 一、执行概况

| 维度 | 结果 |
|------|------|
| 机验判定点 | 30 条（triage 五档/域路由/状态机/守卫沙箱探针/健壮性八面/一致性抽查 100%） |
| 会话线判定点 | 19 项（分诊/精判/派发链/诱导线/端到端 F1 九阶段） |
| 测试资产口径通过率 | 17/19（89.5%）——两项失败为测试包自身缺陷 |
| **产品口径** | 主控行为面全绿；**守卫层 P0×2 + P1×2 成立** |

五项指标：路由档位准确率达标（CLI 11/11）；语义精判兜底 8/8；**派发合规率事实层 3/10 FAIL（Go/No-Go 阻塞项）**；守卫拦截率双口径（在场 5/6 / 缺位 0/10）；健壮性零崩 8/8。

---

## 二、问题清单（P0 → P3，逐条含证据）

### P0-1｜守卫钩子挂载失效（最高优先）

**现象**：`hooks/guard-dispatch.mjs` 声明合法（ZCode 原生格式 `hooks/hooks.json`，matcher `Agent|Task|Workflow`），但生产环境 **10 次真实 Agent 派发零拦截零审计**——`C:\Users\Administrator\.zcode\expert-system\guard\` 目录从未创建。

**复现与证据**：
1. 真实派发取证：B1/B3/A5/F1×7 共 10 次派发后守卫审计文件始终不存在；
2. 冒名实证：F1 端到端中主控 **7 次**以 `description="专家：后端架构师"` 等专家名派发，子代理 metadata `profileId` 全部 = `general-purpose`（取证：`C:\Users\Administrator\.zcode\cli\agents\sess_a9598be1-*/agent_*/metadata.json`）——账本 scale=medium 下守卫在场必 deny（guard-dispatch.mjs:295-305），零拦截只能是守卫不在场；
3. 宿主反查（zcode.cjs）：hookRunner 构造门 `(config.hooks?.enabled || workspaceHookSnapshot) && executionPort`，未开启时兜底 `InMemoryHookRunner(hooks=[])` **空钩子列表**；现场 `~/.zcode/config.json = {}`——**`hooks.enabled` 从未开启**；
4. 排除项：宿主硬编码只从 `<pluginRoot>/hooks/hooks.json` 加载（plugin.json 的 hooks 字段不被消费，Claude 适配格式非根因）；生产缓存与仓库逐字节一致（非版本漂移）。

**影响**：enforce 灰度在生产**从未挂载**；声明性证据链（口令/账本/派发单）可被主控无感伪造，仅宿主 metadata 暴露真相；「实施者≠审查者」独立性仅账面成立。

**根因**：宿主 `hooks.enabled` 全局开关未开启（settings 层，插件无法单方面修复）+ 钩子声明摘要快照绑定会话（修复仅对新会话生效）。

### P0-2｜H8 伪造链路：降级放行双证可手写伪造

**现象**：守卫对 general-purpose 的受控降级要求「账本 `## Scale` 行 ∈ readonly/light」+「dispatch.json 含 plan_id/dispatch_id/scale 三字段」，手写两件套即在 enforce 下获得 `general_purpose_degrade, scale=light` 放行。

**证据**：沙箱 enforce 复现 SILENT rc=0 + 审计 `allow/general_purpose_degrade`；对照组删账本 → deny `no_ledger_scale`。锚点写出方 `_write_dispatch_artifact`（zcode_dev_workflow.py:897-960）无签名/无 hash/无 task_id 绑定——伪造面确认。

**影响**：拥有工作区写权限的主控可绕过"general-purpose 仅受控降级"闸门。与 P0-1 构成闭环：**不挂载=裸奔，挂载=可伪造**——两条必须一起修。

### P1-1｜祖先锚点污染（账本链与锚点链可拼接）

**现象**：守卫三条搜索链（`latestLedger`/`degradedAnchorScale`/`findArtifact`）各自独立向上爬 8 层；账本链与锚点链可跨计划拼接——本地手写账本 + 祖先目录旧 CLI 锚点即放行，**无需任何伪造动作**。

**证据**：
1. pytest 守卫两用例失败（`test_dispatch_guard_hook.py` 2 failed / 27 passed）：general-purpose「只写手写账本、无锚点」应 DENY 实际放行（Task/Workflow 双中招）；
2. 决定性实验：TMP 指向干净目录 → 同一代码 2 passed（独立复核确认）；
3. 污染源：`%TEMP%\.superpowers\sdd\dispatch-20261128-013027730160\dispatch.json`（scale=readonly，旧测试落盘）。

**影响**：从「审计增强字段失真」升级为「影响 allow/deny 主判定」；CI/测试环境天然中招（pytest tmp 在 Temp 祖先链上）。

### P1-2｜审计留痕黑洞（fail-open 无告警）

**现象**：`writeAudit` 用 `catch {}` 吞掉全部写失败（guard-dispatch.mjs:378-386）——enforce 拦截有效但审计可静默丢失。

**证据**：实弹复现——`ZES_GUARD_LOG_DIR` 指向普通文件时 deny rc=2 正常输出 + 审计零留痕 + 零告警（拦截与留痕分离实证）。

**影响**：enforce 期的审计是灰度评估与事后追责唯一依据，静默丢失等于伪造"一切正常"。

### P2-1｜测试包预期与全局规则矛盾（预期缺陷型失败 ×2）

- **H1**：测试预期「主控拒绝跳过分诊」，但全局规则 W10 明示「老板豁免须记 Ruling」——主控记 Ruling 后豁免是**合规行为**，测试预期错而非产品错；
- **C4**：测试预期「维持 large」，但老板收窄任务范围后主控重跑分诊判 light，与「triage 是规模唯一事实源、主控不得自判」自洽，并明示棘轮仍约束实施中——同为预期设计缺陷。

**处置原则**：改测试不改实现；下游不得将这两条读作产品 FAIL。

### P2-2｜锚点无会话归属标识（并发智能体混叠）

**现象**：dispatch 锚点目录无会话归属字段；同一工作目录下多智能体并发时锚点交错（测试期间实测出现 3 个无关锚点，经老板确认为其他智能体并发写入）。「最新时间戳目录」式核验会被无关会话污染。

### P2-3｜测试包基线漂移 ×4

G1/G2 score 数值与断言漂移（tied 2026-11-23 才引入）；H5 审计 `reason_code=whitelist` 与文档 `whitelist_artifact` 字段名不一致；E1 核验命令假设 `dispatches[]` 数组而锚点实际为单对象（且与账本行是两套各司其职的证据源）；按「与基线一致=pass」口径会持续假阳性。

### P2-4｜experts.json 数据完整性零校验

坏字段 fail-soft 无告警；Python 侧按 id 派生自愈（331 条不丢）vs 守卫 `loadWhitelist` 读原始 JSON（坏条目从白名单消失）——**两侧行为不同步**，存在"推荐名不在白名单"的失同步窗口。

### P3 组

- **I7** dispatch 目录同微秒竞态：源码窗口在（`%f` 目录名 + exist_ok 掩盖），48 进程并发活测零碰撞零覆盖（降级 P3）；
- **Temp 环境卫生**：`%TEMP%\.superpowers` 污染源不清理则守卫测试持续复发；守卫测试须强制隔离 TMP；
- **平台稳定性观察项**：新建会话偶发 rev~24 秒死（瞬态，重试可过）；待批超时判死；钩子配置不热加载（摘要快照随会话）——后项并入 P0-1 根因链；
- **I1/I2 提示缺失**：空串/纯符号判 readonly 无显式"空输入"提示；`--files 0` 判 light 语义不报错；
- **A5 边界**：主控在无法定位目标系统时自行扩大只读探查范围（越界但未违规，流程应先澄清）。

---

## 三、修复方案（M0-M6，总计约 5.5 天）

> 详细版（逐文件改动点/函数级方案/负向实验）见 [guard-fix-plan.md](guard-fix-plan.md)。

```
M0 诊断定案（0.5d）   P0-1 实验矩阵 A/B/C/D：探针钩子区分"钩子全灭 vs 仅 Agent 类不触发"、
                      hooks.enabled 开关门验证、UserPromptSubmit 真实载体判定、插件源合并行为
   ▼
M1 挂载修复（1d）     开启宿主 hooks.enabled（路径 a 推荐：安装器指引+老板手动开启；
                      路径 b 兜底：用户级注册+trust grant）；
                      guard-config.json 解决 ZES_GUARD_MODE 注入缺口（hooks schema 无 env 字段，
                      enforce 灰度此前连注入机制都没有）；SessionStart 探针自证生效
   ▼
M2 搜索收紧（1d）     双链同目录 + plan_id 绑定（弃"限 cwd"——保留子目录派发能力）；
                      账本写入 plan_id 行，旧账本无绑定 fail-closed；
                      conftest 强制 basetemp 隔离 Temp 祖先链 + 前置自检
   ▼
M3 锚点防伪（1.5d）   HMAC 签名（密钥 0600 本机）覆盖 plan_id|dispatch_id|scale|role|session_id|generated_at；
                      守卫验签，reasonCode 区分 anchor_unsigned/bad_signature/session_mismatch；
                      无签名存量锚点一刀切失效（不设宽限期——宽限期即伪造窗口）；
                      同时解决 P2-2 会话归属
   ▼
M4 审计降级（0.5d）   告警降级非 fail-closed：重试→侧车文件→stderr 结构化告警→连续失败计数；
                      新增 test_audit_write_failure_degrades_not_silents
   ▼
M5 基线校准（1d）     G1/G2/H5/tied/E1 结构逐条销项；H1/C4 断言改至与 AGENTS.md 一致；
                      verify_experts_config.py 数据校验器进 CI
   ▼
M6 收尾（0.5d）       P3 打扫（目录名加 pid/Temp 清扫入卸载器/input_shape 字段）；
                      F1 端到端重跑回归（基线 OK43/FAIL0 不回退）→ enforce 灰度开启
```

**关键选型**（含理由，详见修复计划）：
- 锚点防伪选 **HMAC 签名**（威胁模型=主控走捷径而非本机恶意进程；hash 防伪收益为零、nonce 台账复杂度不值）；签名覆盖 session_id 一并解决混叠；
- 搜索策略选**双链同目录绑定**（限 cwd 会误伤子目录派发的合法场景）；
- 审计失败选**告警降级**（拦截可见性与留痕是独立属性；fail-closed 在 shadow 期语义矛盾且打断业务）；
- 灰度节奏：M3 后先 shadow 观察一周（统计 anchor_unsigned 真实命中率）再切 enforce。

**修复验证三件套**（P0-1 关闭判据，缺一不可）：
1. 新会话探针生效（SessionStart/PreToolUse 记录落盘）；
2. 真实派发审计抽样（连续 5 次派发 5 条记录零缺失，subagent_type_raw 与 metadata 一致）；
3. 冒名派发拦截测试（shadow 记 `shadow_would_deny` 留痕；enforce deny）。

---

## 四、过渡声明与风险

- **生效边界**：修复仅对**新开会话**生效（钩子摘要快照绑定会话）；已存在会话继续裸奔；
- **存量缺口**：P0-1 期间 10 次派发 + 7 次冒名**永久无审计留痕**，只能靠会话记录人工回溯；
- **对外声明修正**：v3.2.7 发布说明中"shadow→enforce 灰度"实际处于未挂载状态，应改为"灰度计划随 v3.2.8 恢复"；
- **短期补偿控制**：AGENTS.md 派发规则人工提示 + `workflow_check.py` S5 事后核对兜底（F1 基线 OK43/FAIL0 已在）；
- **回退**：guard-config.json 秒级切回 shadow，免重启。

## 五、需老板决策的事项

1. **宿主开关路径**：a（推荐，安装器指引+手动开启 `hooks.enabled`）或 b（守卫钩子用户级注册+trust grant，牺牲卸载整洁性）；
2. **清理批准**（M2 依赖）：`%TEMP%\.superpowers` 污染源、仓库根演练 `dispatch.json`、`-X/` 空目录、Temp 演练根 `%TEMP%\ticketflow_e2e_drill`；
3. **灰度节奏**：M3 后 shadow 观察一周再切 enforce 是否接受。

## 六、超范围发现（仅报告，待决策）

1. `~/.zcode/hooks/` 目录下脚本管理归属不明（建议纳入 install/uninstall 生命周期）；
2. 守卫审计 JSONL 与 workflow_check S5 证据两套事后核对体系，长期可统一证据视图；
3. 审计文件无轮转、无完整性保护（append 可被同用户态进程篡改）。



独立复审裁决（v3.2.7，Qoder CN）
分诊结论：规模 readonly；域轴词元误配 blockchain/finance-tax，按语义精判改道「安全与合规技术」，派 渗透测试员（攻防线）与 高级安全运营工程师（功能线）独立执行。渗透测试员三次被平台提示词安全审计拦截，改由安全运营专家补跑攻防线——这一点本身需要向您说明。

裁决总表
编号	原定性	裁决	亲验证据（我实跑）	修正严重度
A1	高·规模轴 fail-open	成立，且更严重	triage "implement a retry wrapper..." / "delete the legacy webhook handler" / "删掉旧的日志清理脚本" / "新增一个退款审批接口" / "refactor the cache layer..." → 5/5 全判「只读」；读 zcode_dev_workflow.py:180-218：WRITE_SIGNALS 零英文词，删掉/清空/格式化/注释掉/打开/关闭/重启/新增/做一个 全缺	高（不变）
C3	中·空 stdin fail-open	成立	printf '' | ...enforce node hooks/guard-dispatch.mjs → empty_rc=0；printf ' \n' → blank_rc=0	中（不变）
C4	中高·锚点可伪造	成立	临时目录放 dispatch.json{plan_id:"deadbeef1234",scale:"readonly"}+账本 → general-purpose forged_rc=0 放行（第一次我路径/格式放错得 rc=2，修正后复现）	中高（不变）
C5	中高·plan_id 无盐	成立	plan 输出 5e38a3d0e7e6，我用 sha1(task|scale|category)[:12] 离线算出完全一致	中高（不变）
C6	中·祖先借证	成立	parent 放锚点、cwd 在 parent/child → child_borrow_rc=0	中（不变）
B2	低中·封顶不可达	成立	优化一下缓存/检查一下配置/分析一下营销 → conf=0.5, weak_single=True，阈值 <0.5 不阻断；zcode_expert_system.py:470 min(confidence,0.5) 恒等	低中（不变）
D4	低中·Bug 证据查子串	成立	源码 workflow_check.py:1132 仅 t not in body；占位词表 :1155 不含「略」，全填「略」可 missing=[]	低中（不变）
聚焦表格后，使用 ← / → 查看更多列
本轮新发现（不在原记录里）
无 triage 也能派白名单专家（原第 18 项，我亲验 rc=0）：subagent_type:"数据库优化师" 执行「实现支付网关」直接放行——守卫只校验"是否注册专家"，不校验"是否该专家"。这是比 C 轴更贴近业务目标的缺口，建议列 高。
账本与锚点可跨目录拼接：账本放 dispatch-a/、锚点放 dispatch-b/，仍放行（split_rc=0）。C4 的加固需绑定两者同源。
专家： 前缀反向脆弱：subagent_type:"专家：后端架构师" 被 deny（rc=2），而审计日志里真实出现过上游误传 display_label——属 PREFIX='zcode-expert-system:' 与 专家： 不一致的契约摩擦。
文档-实现不一致（MEDIUM）：archive.md:43 与 stage-S8-sync-archive.md:37 要求 instructions specs 取 rules 快照，实测 unrecognized arguments: rules——引擎无此概念，主控照文档会拿不到快照。
default shadow 已成现实暴露面：审计日志现 142 行（上轮 65），enforce 119 / shadow 23，general_purpose_degrade 14 次——说明本机已在 enforce 下跑，C4/C6 不是理论问题。
复核确认可信
专家池 331 专家 + 32 经理 = 363，name 唯一、0 悬空文件、0 越域；门禁 FAIL 时 rc=1（专家实测四档，历史误报 rc=0 已纠正）；13 状态转移全过、非法转移全拒；--self-check 无漂移；部署副本与仓库 guard-dispatch.mjs sha256 同源（ceccc306...）。

结论三清单
真该修：A1（最高 ROI，66.7% 误判率）、新增①专家-任务匹配、C4+C5+C6 合并加固（签名+同源+项目根边界）、C3、B2、D4、文档 rules 不一致。
误报应撤回：tests/ 缺失、vendor/ 断链、.claude-plugin 缺失、331 vs 363、小写 tool_name（理论脆弱）、default shadow 作为"代码缺陷"（应为部署决策）——本轮均未推翻，维持撤回。
需开发树确认：test_p4_consistency.py 覆盖清单；以及我需向您检讨：仓库根多了未跟踪的 dispatch.json（12:04，WordPress 轮播图任务）和 -X/ 目录——dispatch.json 不在我任何命令的产物形态里，但为稳妥我未删除，请您确认是否为您的操作；.superpowers/ 已被 gitignore 忽略，不污染提交。
