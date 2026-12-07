# 第二轮修复记录（2026-12-04）

## 第一轮复审结论（独立复审专家，证伪立场）

| P0 | 判定 | 要点 |
|---|---|---|
| P0-1 hooks 复制 | **有效** | 实调 `selectHookFiles` 返回 `["hooks.json","guard-dispatch.mjs",".gitkeep","README.md",".bak"]`，`.mjs` 通过、废弃 json 排除；技能镜像 `skip: ['agents','hooks']` 未被改坏；`test_p5_install_safety.py -k` 11 passed |
| P0-2 删除未知归属 | **部分有效** | 止住了误删（正确），但**丢掉 HEAD 的"源已删除要清理"语义**，并引入两个 `exit(1)` 误伤 |
| P0-4 路径穿越 | **有效** | 实调 12 种输入全部符合预期；Windows 大小写不误拒；`test_openspec_engine.py` 61 passed |
| P0-5 模板假绿 | **部分有效** | 模板整体不再自证，但 **S3 四个证据位仍假绿**、L0 下 Rulings 仍假绿 |

## 主控独立核实（不采信汇报）

### P0-2 三个硬缺陷确认

读 `scripts/install.js:277-289`：
```js
function computeStaleAgents({ existingDestFiles = [], selectedFiles = [],
  previousAgents = [], preserveDomains = [] } = {}) {   // ← 无 sourceSet
  ...
  if (!previous.has(name)) return false;  // 清单未记录 → 保留
  const dom = agentFileDomain(name);
  if (dom === null) return false;
  return !preserve.has(dom);
}
```
- **缺陷 A 成立**：无 `sourceSet`，源已删的 agent 因 `dom ∈ preserveDomains`（全量安装含 32 域）永不清理。
- **缺陷 B 成立**：读 `:1938-1942`，循环体只有注释 `// 源里已删且目录也没有 → 仅从清单移除（下方 thisPluginAgents 会处理）`，无任何移除逻辑；`:1974` 的 `thisPluginAgents = new Set([...previousAgents, ...deployedAgentNames])` 会把它写回清单。
- **缺陷 C 成立**：`:1955-1956` `expected` 来自 `computeSelectedAgentFiles([...preserveDomains])`（源树），`:1961-1963` `actual` 来自磁盘 `selectedFiles ∪ previousAgents`（清单）。两者口径不同，源删专家后必然 1 多 1 少 → `:1964-1966` `exit(1)`。

### P0-5 漏洞确认

读 `scripts/workflow_check.py:1197-1225`：
- `:1206` 有 `_bug_block_has_substantive_line`（新增，逐行剥占位）
- 但 `:1223-1225` `meaningful = "".join(s for s in segments if not BUG_PLACEHOLDER_RE.match(s))`，`return len(meaningful) >= BUG_EVIDENCE_MIN_CHARS` —— **整块拼接后算长度**，不是逐行。
- 调用点 `:1296` 是逐 token 调 `_bug_evidence_ok(b, t)`，所以每个 token 块内只要残留 ≥3 字符就通过。模板 `根因` 块剥尖括号后剩「因为」即满足。

### 哪些是既有、哪些是第一轮引入

用 `git archive HEAD` 副本核对：
```
_ANGLE_PLACEHOLDER_RE 存在: False      ← 第一轮新增
_bug_block_has_substantive_line 存在: False  ← 第一轮新增
_has_meaningful_ruling 存在: False     ← 第一轮新增
meaningful 拼接写法: True              ← 既有（HEAD 就有）
```
结论：**整块拼接的写法是既存缺陷**（HEAD 即有），第一轮新增的三个辅助函数没能覆盖它。所以 P0-5 是"修了一半"，不是"改坏了"。

## 第二轮返工范围

### 返工 P0-2（3 项）
- A. `computeStaleAgents` 加 `sourceSet`，判定顺序改为：selected → **源删+清单记录=陈旧** → 清单未记录=保留 → 归属未知=保留 → preserve 判定
- B. `:1938-1942` 空循环实现为真正的幽灵条目清理（`ghosts` 从 `thisPluginAgents` 删掉）
- C. 数量校验改宽松断言（`actual <= expected` + WARN）或豁免源删条目，二选一由实施专家判断并说明代价

### 返工 P0-5（2 项）
- A. `_bug_evidence_ok` 改**逐行**判定，排除 emoji-only 行、代码围栏、纯连接词（因为/所以/并且/以及/即/如下）
- B. `S6.RULINGS` 对任何出现的 `Ruling:` 行都执行 `_has_meaningful_ruling`，不再只在 L1 执行
- C. 补**逐 token 断言**测试：模板原文的 `根因`/`假设`/`方案`/`全量回归` 四块各自必须 False；真实短证据（`根因: 缓存未命中`）仍 True

### 加固 P0-1（1 项）
- `checkHookRuntime(PROJECT_ROOT)` 挪进 `preflight`，确保失败早于 `:1601` 的 `removePath(pluginRoot)`

### 加固 P0-4（1 项）
- 拒绝尾点/尾空格（`'archive.'` → 污染保留容器）
- 拒绝 Windows 保留设备名（`con`/`prn`/`aux`/`nul`/`com1-9`/`lpt1-9`）
- 规范化后再比对 `archive`
- 补测试：`'archive.'`/`'a.'`/`'con'`/`'nul'` 必须 ValueError

## 已知 10 条既存失败（第二轮比对基准）

主控已用 `git archive HEAD` 副本对照证明（详见 42-fix-log.md）：
```
test_classifier_ascii_boundary::test_score_clamp_preserves_ordering
test_classifier_coverage::test_weak_single_blocks_routing
test_classifier_coverage::test_weak_single_readonly_blocks_analyst
test_classifier_single_strong::test_all_domain_unblocked_still_requires_recheck
test_dispatch_plan::test_reviewer_type_differs_from_implementer
test_routing_eval::test_expert_top1_for_unambiguous_tasks
test_workflow_applicable::test_workflow_applicable_false_for_non_workflow_domain[legal-compliance-…]
test_workflow_applicable::test_triage_json_contains_workflow_applicable
test_workflow_applicable::test_non_workflow_domain_stages_trim_empty[legal-compliance-…]
test_workflow_applicable::test_non_workflow_domain_no_plan_id[legal-compliance-…]
```

## 待办

- 第二轮实施中，完成后须再派**独立复审**（不能采信实施自评）。
- P1/P2 20 条仍未处理。
- 未提交 git。
