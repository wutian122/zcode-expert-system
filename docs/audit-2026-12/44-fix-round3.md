# 第三轮收尾记录（2026-12-04）

## 背景

第一轮修 4 个 P0 → 独立复审：P0-1/P0-4 有效，P0-2/P0-5 部分有效。
第二轮返工 → 独立复审：4 项闭合，P0-2-C 部分闭合 + 2 个 P0-5 残余。
第三轮收尾 3 项（前一轮子代理随 ZCode runtime 崩溃死亡，未留改动，已重派）。

## 主控独立实测（不采信实施汇报）

### 项 2：P0-5 去尖括号占位

```
_ruling_is_meaningful('决断 1 — 理由 1 — 若错了的代价 1')      -> False  ✓
_bug_evidence_ok('- 假设：X 是根因，因为 Y', '假设')          -> False  ✓
_ruling_is_meaningful('用Redis — 多实例共享 — 单实例成本')     -> True   ✓
_bug_evidence_ok('- 假设：连接池耗尽，因为 maxActive 配成 8')  -> True   ✓
```

### 项 3：分隔符

```
_ruling_is_meaningful('用Redis —— 多实例共享 —— 单实例成本')   -> True   ✓（双破折号）
_ruling_is_meaningful('用Redis - 多实例共享 - 单实例成本')     -> True   ✓（ASCII 带空格）
_ruling_is_meaningful('a-b-c')                                -> False  ✓（无空格不切）
```

### 项 1：P0-2-C 集合校验（正确参数名后实测）

```
reconcileManagedAgents expectedManaged/sourceSet/diskSet/selectedFiles：
  heal  (磁盘缺+源树有)          -> {"heal":["a.md"],"drop":[],"fatal":[]}   ✓
  drop  (磁盘缺+源树无+非本次)   -> {"heal":[],"drop":["b.md"],"fatal":[]}   ✓
  fatal (磁盘缺+源树无+本次选)   -> {"heal":[],"drop":[],"fatal":["c.md"]}   ✓
  pass  (磁盘已有)               -> 全空                                    ✓

computeExpectedManagedAgents：
  用户改名 my-react.md          -> 被排除，不纳入数量校验                  ✓
  已不保留域 manager-hr.md       -> 被排除                                  ✓
```

### 项 1 集成路径（逐行读原文）

| 位置 | 内容 |
|---|---|
| `install.js:2094-2104` | `expectedManaged` + `reconcileManagedAgents` 真被调用 |
| `:2106-2125` | heal 真补拷（`buildAgentFile`+`writeAgentFile`）+ `existsSync` 复核 + `exit(1)` |
| `:2126-2131` | fatal 真 `exit(1)` |
| `:2132-2136` | drop 真 WARN（不阻断） |
| `:2168` | `manifestDrops` 真从 `thisPluginAgents` 剔除，**且在 `:2169` 构造 entries 之前** |

## 全量测试

```
10 failed, 1523 passed, 3 skipped in 196.63s
```

10 条与已知既存清单逐条一致（classifier 4 + dispatch_plan 1 + routing_eval 1 + workflow_applicable 4）。
用例数：1484（第一轮前）→ 1513（第二轮后）→ **1523**（+10）。**新增失败 0。**

## 累计改动

```
 AGENTS.md                          | 103 +++++++++++
 scripts/install.js                 | 369 ++++++++++++++++++++++++++++++++-----
 scripts/openspec_engine.py         |  48 ++++-
 scripts/workflow_check.py          | 168 ++++++++++++++---
 templates/plan-sections.md         |  20 +-
 tests/test_openspec_engine.py      |  53 ++++++
 tests/test_p5_install_safety.py    | 367 ++++++++++++++++++++++++++++++++++++
 tests/test_workflow_check_gates.py | 156 ++++++++++++++++
 8 files changed, 1204 insertions(+), 80 deletions(-)
```

`git status`：73 行（会话前 67 + 本轮 6 项），**0 未跟踪文件**。

## 模板可读性确认

`templates/plan-sections.md:130-131` 与 `:148` 都加了明确提示：
> 下面是**占位示例**：尖括号内必须替换为真实值，照抄会被 `workflow_check` 判为占位（不是审查结论）。

占位示例仍可读（`:135` `- independence: <L0 | L1 | L2>`、`:153` `Ruling: <决断 1> — <理由 1> — <若错了的代价 1>`）。

## 待办

- 终审专家验证三项修复是否引入新问题（重点：`computeExpectedManagedAgents` 对 `EXPERT_CATEGORY` 缺失的静默排除、heal 是否会覆盖用户手工改动、`X`/`Y` 正则误伤、四段 Ruling 行为）。
- P1/P2 20 条未处理，待老板定严格度。
- 未提交 git。

---

## 终审结果（独立审查专家，2026-12-04）

### 判定：三项主体可收工，但第三轮引入 1 个新 P1

| # | 项 | 判定 |
|---|---|---|
| 1 | `computeExpectedManagedAgents` config 漂移静默排除 | P2（当前 331/331 一致，无触发条件） |
| 2 | `reconcileManagedAgents` heal 改名产生重复 | P2（注释与行为不符） |
| 3 | `_BUG_TEMPLATE_PLACEHOLDER_RE` | 无新增误伤；发现 1 处 P2 残余假绿 |
| 4 | 分隔符 `\s+(?:—+\|-)+\s+` | **P1 新回归，必修** |
| 5 | 累计改动副作用面 | 无新问题（`process.exit(1)` 两处均不在正常路径） |

### P1 详情（主控实测确认）

```
'用Redis——多实例共享——单实例成本'  -> False   ← 中文标准排版（无空格双破折号），应为 True
'用 Redis -- 因为 -- 成本'          -> False   ← ASCII 双连字符无空格，应为 True
'用Redis — 多实例共享 — 单实例成本' -> True    ← 带空格形态正常
'a-b-c'                            -> False   ← 防误切保护正常
```

**根因**：第三轮为防 `a-b-c` 误切，把切分正则改成 `\s+(?:—+|-)\s+`（要求两侧有空格）。但中文 `——` 的标准排版不带空格，归一化后仍不匹配 → 整段切不开 → 判 False。**修 bug 引入新 bug。**

**修法**：归一化阶段就把多字符破折号替换成"带空格的单 em dash"（`re.sub(r"\s*—{2,}\s*", " — ", text)`、`re.sub(r"\s*--\s*", " — ", text)`），再走现有切分；单个无空格 `-` 保持不归一。

### P2 残余假绿详情（主控实测确认）

```
'- 假设：X 是根因，因为 Y'（假设位） -> False  ✓
'X 是根因，因为 Y'（根因位）          -> True   ← 应为 False
'- 根因：X 是根因，因为 Y'            -> True   ← 应为 False
```

**根因**：`_bug_line_is_evidence`（`workflow_check.py:1212`）先 `.replace(token, " ")` 再在 `:1226-1227` 做模板匹配。当 token 是 `根因` 时，模板句里的"根因"二字被提前抹掉 → 模板正则失效。

**触发条件**：需手工去掉尖括号且恰好落在"根因"证据位。模板本身是 `### 假设三段` 下的 `- 假设：<X 是根因>，因为 <Y>`（带尖括号，正确判 False），所以模板原样不会触发。

**修法**：对原始 `line`（replace token 之前）也做一次模板匹配。

### P2 详情

1. **config 漂移静默排除**：`EXPERT_CATEGORY` 是运行时从 `config/experts.json` 生成（`install.js:229-241`），不是手写副本。若某专家 id 从 `experts.json` 丢失，`agentFileDomain` 返回 null → `computeExpectedManagedAgents` 静默排除 → 该文件缺失永不报错。当前实盘 `experts.json entries: 331 / agent files: 331` 完全一致，无触发条件。建议：`preflight()` 增加 `agents/expert-*.md` id ⊆ `EXPERT_CATEGORY` 的硬校验。

2. **heal 改名产生重复**：用户把 `manager-backend-architecture.md` 改名为 `my-backend-manager.md` 后，清单仍记原名、领域仍保留、源树仍有原名 → heal 复活原名，磁盘同时存在两份。`install.js:330-331` 注释声称"不得因用户改名把原文件判缺失再自愈出重复 agent"，但实现防的是"清单里出现未知文件名"，不是真实改名。

### 终审确认无问题的部分

- `X`/`Y` 正则**不误伤真实内容**：`- 假设：X 轴偏移导致错位，因为坐标换算用了 Y 轴公式` → True；`决断 2 项方案` → True（`$` 锚定）。
- 四段 `a — b — c — d` → True，与 docstring"至少三段"一致，不构成假绿。
- 尖括号版 `Ruling: <决断> — <理由> — <代价>` → False，两道防线不互相干扰。
- heal **不覆盖**用户手工改动：只对磁盘缺失文件触发；已存在的不同内容走 `writeAgentFile` 归档兜底（`install.js:1349-1360`）。
- 累计改动 `install.js` 的 hunk 头只在预期位置（`:257` 新纯函数、`:787/:829/:841` hooks、`:886` verifyDeployment、`:969` preflight、`:1836-2032` install 主体、`:2161` 清单、`:2836` exports）。
- 新增两处 `process.exit(1)`（`:2120-2123`、`:2126-2131`）正常路径不可达。

---

## 第四轮：修 P1 分隔符回归（已完成）

子代理跑完全量前被 provider 拒绝中断，但改动已落盘，主控接手验证。

### 实现（`workflow_check.py` `_ruling_is_meaningful`）

三步归一化后走原切分：
```python
text = re.sub(r"\s*—{2,}\s*", " — ", text)   # ① 中文 —— / 连续 em dash
text = re.sub(r"\s*—\s*",    " — ", text)   # ② 单个 em dash（含已带空格，幂等）
text = re.sub(r"\s*-{2,}\s*", " — ", text)   # ③ ASCII --
parts = re.split(r"\s+(?:—+|-)\s+", text)    # 切分逻辑不变
```
**不归一**单个 ASCII `-`，保护 `a-b-c`。

### 主控六项实测

```
中文双破折号无空格  '用Redis——多实例共享——单实例成本'  -> True   ✓
ASCII 双连字符      '用 Redis -- 因为 -- 成本'          -> True   ✓
单破折号无空格      '用Redis—因为—成本'                -> True   ✓
em dash 带空格      '用Redis — 多实例共享 — 单实例成本' -> True   ✓
无空格 ASCII 单连字符 'a-b-c'                          -> False  ✓
两段                'a — b'                            -> False  ✓
```

### P0-5 核心目标回归确认

```
模板四块：根因 False / 假设 False / 方案 False / 全量回归 False  ✓（仍不能自证）
模板 Rulings 段：False                                          ✓
合法 Ruling：True                                               ✓
```

### 全量回归

```
10 failed, 1527 passed, 3 skipped in 193.98s
```
与已知 10 条逐条一致，**新增失败 0**。用例 1523 → 1527（+4）。

---

## 最终状态

```
 AGENTS.md                          | 103 +++++++++++
 scripts/install.js                 | 369 ++++++++++++++++++++++++++++++++-----
 scripts/openspec_engine.py         |  48 ++++-
 scripts/workflow_check.py          | 184 +++++++++++++++---
 templates/plan-sections.md         |  20 +-
 tests/test_openspec_engine.py      |  53 ++++++
 tests/test_p5_install_safety.py    | 367 ++++++++++++++++++++++++++++++++++++
 tests/test_workflow_check_gates.py | 184 ++++++++++++++++++
 8 files changed, 1248 insertions(+), 80 deletions(-)
```

`git status`：73 行（会话前 67 + 本轮 6 项），**0 未跟踪文件**，**未提交 git**。

## 遗留清单（全部 P2，不阻塞）

1. **config 漂移静默排除**：`experts.json` 丢条目时该专家缺失不报。当前 331/331 一致无触发条件。建议 `preflight()` 加 `agents/expert-*.md` id ⊆ `EXPERT_CATEGORY` 硬校验。
2. **改名后 heal 产生重复**：用户改名 manager 后 heal 复活原名。注释承诺与行为不符（`install.js:330-331`）。
3. **`X 是根因，因为 Y` 落在"根因"位仍 True**：`_bug_line_is_evidence` 先 replace token 再做模板匹配，token 为"根因"时模板句失效。模板原样（带尖括号）不触发。
4. **连接词作为 Ruling 独立段算真实内容**：`x — 因为 — y` → True。`_BUG_CONNECTIVE_RE` 只用在 Bug 证据行，未用于 Ruling 段。既有面，非本轮引入。
5. **P1/P2 共 20 条**（见 `40-issues.md`，其中 5 条已降级）未处理，需老板定严格度。


