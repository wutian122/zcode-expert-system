# 修复执行记录（2026-12-04）

## 范围

修 4 个 P0（复核后收敛的最终 P0 清单）。P1/P2 共 20 条未动（其中 5 条已降级）。

| P0 | 缺陷 | 状态 |
|---|---|---|
| P0-1 | 安装器只复制 `hooks.json`，`.mjs` 守卫脚本不落地 | 已修 |
| P0-2 | 安装时删除 `~/.zcode/agents/` 下"未知归属" `.md` | 已修 |
| P0-4 | `openspec_engine.change_dir` 路径穿越 | 已修 |
| P0-5 | 官方模板示例值被 S3/S6 当真实证据 | 已修 |

## 改动清单（相对会话前基线，8 文件 +566/-49）

| 文件 | 改动性质 | 归属 |
|---|---|---|
| `AGENTS.md` | +103 行「项目操作手册」章节 | 主控（/init 阶段） |
| `scripts/install.js` | +151/-约40，P0-1 + P0-2 | 实施专家 |
| `scripts/openspec_engine.py` | +29，P0-4 | 实施专家 |
| `scripts/workflow_check.py` | +76，P0-5 | 实施专家 |
| `templates/plan-sections.md` | +20/-20，P0-5 示例值改占位 | 实施专家 |
| `tests/test_p5_install_safety.py` | +154，P0-1 + P0-2 测试 | 实施专家 |
| `tests/test_openspec_engine.py` | +41，P0-4 测试 | 实施专家 |
| `tests/test_workflow_check_gates.py` | +41，P0-5 测试 | 实施专家 |

`git status`：73 行 = 会话前 67 + 本次 6 个新增状态项（2 个 `MM` 是暂存后又改）。**无未跟踪文件。**

## 关键实现点（实施专家报告，主控已做存在性核对）

### P0-1
- `scripts/install.js:693` `DEPRECATED_HOOK_FILES = ['claude-hooks.json', 'qoder-hooks.json']`
- `:696` `HOOK_RUNTIME_FILES`（三个必需文件）
- `:707` `selectHookFiles(files)` 纯函数
- `:717` `checkHookRuntime(root)`
- `:736-751` `hooks` 回 `RUNTIME_COMPONENTS`
- `:789-809` `verifyDeployment` 增 `hooksRoot` 断言
- `:1742` 复制循环改走 `selectHookFiles`
- **副作用**：源树 `hooks/` 缺任一 `.mjs` 时安装器 `exit(1)`（fail-closed，预期）

### P0-2
- `:277-303` `computeStaleAgents({existingDestFiles, selectedFiles, previousAgents, preserveDomains})`
- `:1925-1936` `stale` 改走纯函数
- `:1955-1964` 数量校验只统计本插件管理文件
- **语义变化**：从"删未知"改回"保留未知"（与 HEAD 一致，与卸载侧口径统一）

### P0-4
- `:54` `_CHANGE_NAME_RE = ^[a-z0-9][a-z0-9._-]*$`
- `:71` `_ensure_within_changes(root, cdir)` 用 `resolve()` + `parents` 复核
- `:107`（new-change）、`:507-511`（archive-change）两处调用
- **副作用（安全收紧）**：拒绝含大写/中文/路径分隔符的 change 名

### P0-5
- `templates/plan-sections.md:135-139`、`:153-155` 示例值改尖括号占位
- `scripts/workflow_check.py:1144` `_ANGLE_PLACEHOLDER_RE`
- `:1174-1195` `_bug_block_has_substantive_line`
- `:2140-2165` `_ruling_is_meaningful` / `_has_meaningful_ruling`（要求三段、每段剥尖括号后非空）
- `:2265` S6 改用 `_has_meaningful_ruling`
- `:2307-2314` carriers 剥占位 + `quality:` 要求具体值

## 全量测试归因（主控独立核实，硬证据）

主控实跑 `python -m pytest tests/ -q`：
```
10 failed, 1484 passed, 3 skipped in 312.42s
```

10 条失败：
- `test_classifier_ascii_boundary.py::test_score_clamp_preserves_ordering`
- `test_classifier_coverage.py::test_weak_single_blocks_routing`
- `test_classifier_coverage.py::test_weak_single_readonly_blocks_analyst`
- `test_classifier_single_strong.py::test_all_domain_unblocked_still_requires_recheck`
- `test_dispatch_plan.py::test_reviewer_type_differs_from_implementer`
- `test_routing_eval.py::test_expert_top1_for_unambiguous_tasks`
- `test_workflow_applicable.py::test_workflow_applicable_false_for_non_workflow_domain[legal-compliance-…]`
- `test_workflow_applicable.py::test_triage_json_contains_workflow_applicable`
- `test_workflow_applicable.py::test_non_workflow_domain_stages_trim_empty[legal-compliance-…]`
- `test_workflow_applicable.py::test_non_workflow_domain_no_plan_id[legal-compliance-…]`

**归因方法**：`git archive --format=tar HEAD | tar -x -C <仓库外临时目录>` 导出 HEAD 副本（534 文件），在其上跑同样 6 个测试文件：
```
10 failed, 221 passed in 4.81s
```
**完全相同的 10 条，一条不差。** 结论：全部为既存问题，与本次修复无关。

根因分类（抽样读到）：
- 域轴：`weak_single` 未置 `semantic_selection_required=True`（`test_classifier_coverage.py:220` 断言失败）
- 规模/适配轴：`legal-compliance` 未被判为非工作流、Unity 任务未产出实施者派发（`test_dispatch_plan.py:164`）

实施专家报"12 failed"与主控"10 failed"的差异：`test_vendor_skills` 2 条（他跑时本机 `superpowers/7.0.1` 缓存缺失而失败，主控跑时 skip；3 skipped 对得上）。

## 待办

- 独立复审专家正在验证 4 条修复是否真有效、有无引入新问题（不采信实施专家自评）。
- P1/P2 20 条未处理，需老板决定是否继续。
- 未提交 git（按纪律）。
