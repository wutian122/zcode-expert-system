# 第五轮：4 项 P2 遗留修复（2026-12-05）

## 背景

第三轮终审列出 4 条 P2 遗留（见 `44-fix-round3.md`「遗留清单」前 4 条）。老板指示「继续修复」。
本轮 provider 极不稳定：子代理被 `模型请求繁忙` 打断 **9 次**，最终靠「拆短任务 + 主控预读上下文 + 零探索指令」完成。

## 分诊记录

| 派发 | triage 域轴结论 | 主控语义精判 |
|---|---|---|
| 首次 | `security-compliance` / AI 生成代码安全审计师（conf=0.45） | 词元巧合（"校验/一致性"）→ 改判 `engineering-quality` → 高级开发者 |
| 修复 2 重派 | `agent-governance` / **销售数据提取师**（conf=1.0） | "agent"一词巧合 → 改判 `engineering-quality` → 高级开发者 |

规模轴均判轻量；TDD 未跳（每项先红后绿）。

## 9 次打断的账

| 次序 | 派发内容 | 死前最后一句 | 产出 |
|---|---|---|---|
| 1 | 4 项合一 | "接着定位 CATEGORIES、buildAgentFile…" | 0 |
| 2 | 4 项合一 | "补一条用例把这个差异钉住" | **修复 3、4 完成** |
| 3 | 仅 1、2 | "接着定点读 preflight() 与 heal 补拷循环" | 0 |
| 4 | 仅修复 1 | "我先用只读计算核实仓库自身一致性" | 0（**抓到主控指令错误**） |
| 5 | 仅修复 1（修正） | "还需确认三处…" | 0 |
| 6 | 修复 1（零探索，行号过期） | "主控给的 checkHookRuntime 行号与实盘不符" | 0（**抓到主控行号过期**） |
| 7 | 修复 1（行号核实版） | "单文件全绿：55 passed" | **修复 1 完成** |
| 8 | 仅修复 2（4 Edit 合一） | （无） | 0 |
| 9 | 修复 2 任务 A | "Edit 2 成功。跑 GREEN" | **任务 A 完成** |
| — | 修复 2 任务 B | 正常完成 | **任务 B 完成** |

**两次主控错误被实施者拦下**（实施者≠审查者的价值）：
1. 第 4 次：主控指令写"去 `expert-` 前缀"——实际 `experts.json` 的 `id` **自带前缀**（331/331），照做会让 preflight 永远失败。
2. 第 6 次：主控给的 `checkHookRuntime` 行号 `:717-720` 是第三轮之前的旧值（实为 `:817`）。

## 修复 1：preflight 一致性校验（`scripts/install.js`）

- 新增 `checkAgentExpertConsistency(root)`：`agents/expert-*.md` 的 id 必须在 `EXPERT_CATEGORY`；`CATEGORIES[*].expert_ids` 同理。用 `hasOwnProperty` 防原型链键。
- 接入 `preflight()`：紧邻 `if (problems.length)` 抛错之前，早于任何 `rmSync`。
- 测试 2 条：tmp 源树含孤儿 expert → 报出；仓库自身 → 空（证明不会 331 全误报）。
- 主控实测：`55 passed`（基线 53 + 2）。

## 修复 2：改名后 heal 重复（`scripts/install.js`）

- 新增 `frontmatterNameOf(raw)`：取 frontmatter name 并剥包裹引号（`buildAgentFile` 输出 `name: "<中文名>"`）。
- 新增 `detectRenamedAgent({file, sourceRaw, unmanagedFiles, readFile})`：在非本插件管理的磁盘文件里找 name 精确相同者。
- heal 循环接入（`:2181-2200`）：命中则不补拷、打 WARN、`manifestDrops.add(file)`（既有 `:2256` 的剔除循环自动生效）。
- 测试：纯函数 2 条（同名命中 / 异名不命中）+ 加强既有沙箱用例（原名不复活、清单不含原名）。
- RED 实证：`AssertionError: 改名后原名被自愈补拷复活，磁盘出现重复 agent：['manager-backend-architecture.md']`
- 主控核实的设计前提：真实源文件 frontmatter 有 `name`（如 `name: manager-hr`）；沙箱 `make_source` 拷全量真实 agents。

## 修复 3：token 提前替换漏判（`scripts/workflow_check.py`）

- `_bug_line_is_evidence` 在替换 token **之前**先对原始取值做模板占位匹配。
- 主控实测：`'X 是根因，因为 Y'`（根因位）→ False；`'- 根因：X 是根因，因为 Y'` → False；真实证据仍 True。

## 修复 4：Ruling 连接词段（`scripts/workflow_check.py`）

- `_ruling_is_meaningful` 逐段判定加 `_BUG_CONNECTIVE_RE.match`。
- 主控实测：`'x — 因为 — y'` → False；`'用Redis — 所以 — 成本'` → False；分隔符保护（`——`/` - `/`a-b-c`）全部保持。
- 既有用例 `'用 Redis -- 因为 -- 成本'` 因语义修正改文本为真实内容（中间段"因为"不是理由）。

## 全量回归

```
10 failed, 1557 passed, 3 skipped in 192.92s
```
- 10 条与已知既存清单逐条一致，**新增失败 0**。
- 用例数演进：1484（初始）→ 1527（第三轮末）→ **1557**（+30）。

## 累计改动

```
8 files changed（见 git diff --stat）
git status: 73 行（会话前 67 + 本轮 6 项），0 未跟踪，未提交 git
```

## 遗留（本轮之后）

1. `test_subset_install_tolerates_renamed_previous_agent` 的失败诊断 `agents_dir.glob("manager-backend*")` 匹配不到改名件 `my-backend-manager.md`，信息不完整（断言不受影响，纯诊断）。
2. 原清单剩余 P1/P2 约 20 条（`40-issues.md`，其中 5 条已降级），需老板定严格度。

---

## 独立终审（2026-12-05）

复审专家首次派发被 provider 打断（第 10 次），改为「主控取证 + 专家零探索判断」的短任务后完成。

| 疑点 | 判定 | 处置 |
|---|---|---|
| A name 碰撞 | 无问题（主控实测 363 文件 / 363 不同 name / 0 重名 / 0 缺失） | — |
| B `readFile` 并发异常 | P3，不阻塞，建议同轮修掉 | **已修**：`:427` try/catch，读失败 `continue` 落回正常补拷 |
| C 全量重装时改名重复 | 既有行为（非回归），P3 | 记遗留。主控实证：全量重装 `stale = []`，改名件**不被删**，只是原名被重写产生重复 |
| D `experts.json` 空名单预检失败 | 期望的 fail-closed | **已改可读性**：`:904` 名单为空且确有不一致时折叠成一条根因（零专家合法形态仍返回空） |
| E 修复 3/4 误伤面 | 无误伤（主控实测 8 条） | — |
| F 改动范围 | 8 文件，未越界 | — |

**终审结论：4 项修复可收工，必须再修的：无。**

复审专家诚实标注的未核项（C 的改名件去留）由主控实证补上。

### 关于最后 13 行（B + D 收尾）

按终审专家给出的改法逐字实现，经 2 条单测验证（`test_detect_renamed_agent_survives_unreadable_candidate`、`test_agent_expert_consistency_empty_roster_reports_root_cause`）与主控读码确认；**实现后未再做一轮独立复审**（设计已由终审预先裁定，改动即其处方）。

## 最终状态（2026-12-05）

```
10 failed, 1559 passed, 3 skipped in 258.72s
 AGENTS.md                          | 103 +++++++++++
 scripts/install.js                 | 482 +++++++++++++++++++++++++++++++++----
 scripts/openspec_engine.py         |  48 +++-
 scripts/workflow_check.py          | 210 ++++++++++++++--
 templates/plan-sections.md         |  20 +-
 tests/test_openspec_engine.py      |  53 ++++
 tests/test_p5_install_safety.py    | 441 +++++++++++++++++++++++++++++++++
 tests/test_workflow_check_gates.py | 297 +++++++++++++++++++++++
 8 files changed, 1571 insertions(+), 83 deletions(-)
```

- 10 条失败 = 已知既存（classifier 4 + dispatch_plan 1 + routing_eval 1 + workflow_applicable 4），`git archive HEAD` 副本对照已证（见 `42-fix-log.md`）。
- 用例数演进：1484（审计前）→ 1559（+75）。
- `git status`：73 行（会话前 67 + 本轮 6 项），0 未跟踪，**未提交 git**。
- 累计修复：4 个 P0 + 4 个 P2（+ 2 个收尾），全部 TDD 先红后绿，经 5 轮独立复审。

## provider 不稳定期间的派发经验（可复用）

子代理被 `模型请求繁忙` 打断 11 次。有效做法：
1. **每次被打断先核对工作区**（`git diff --stat` + 行为探针），判断是零落地 / 部分落地 / 已完成，再决定重派范围——绝不假设。
2. **一次只派一个修复**；长任务拆成 A/B（纯函数+单测 / 集成+沙箱测试）。
3. **主控预读上下文**：把行号、old_string、测试辅助的既有写法全部写进指令，要求零探索。行号必须现查（过期行号被实施者抓到过一次）。
4. **给完整代码**而非描述；TDD 顺序写死。
5. 复审同样适用：事实取证主控做，专家只做判断并限定输出行数。
6. **实施者会拦住主控的错误**（本轮两次：id 前缀、过期行号）——不要把"被质疑"当成失败。

