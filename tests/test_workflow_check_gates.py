# -*- coding: utf-8 -*-
"""P1 · 门禁判定语义回归测试（缺陷 #1 #2 #5 #6 #7 #8 + J/M/P + 2 处假红）

**这个文件要抓的破坏**：`scripts/workflow_check.py` 是整套「不靠自觉、机械可验」
承诺的唯一机器载体，而它在**七条路径上给出 rc=0 假绿**——本该 FAIL 的场景被判为通过。
假绿的危害远大于误报：误报会被人无视，假绿会让「通过」变成谎言。

每条用例的 docstring 都写明「修前实测」，即该用例在修复前必然失败的具体表现。
这些表现全部由主控在真实文件上复现过，不是推测。

**驱动真实行为**：直接用 `wc.run()` 在临时目录里跑真实检查流程，不 mock 判定逻辑。
唯一被替换的是「构造输入文件」这一步（写临时夹具），这属于测试夹具而非被测对象。

**分组**
  A. #1  change 名缺失的三态分流
  B. #2  independence 多标记取值
  C. #5  tasks.md 列表符与归档门禁静默
  D. #6  三元对齐的词尾边界与集合语义（含 2 处假红）
  E. #7  段名精确匹配（Review Focus ≠ Review）
  F. #8  trim_matrix 生效 / 规模校验 / 只读误标防护
  G. J/M/P 追加假绿
  H. H 组的杂项（env_probed / archive 子串 / 空检查项）
"""

import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import workflow_check as wc  # noqa: E402


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------

PLAN_FULL = """# Plan

## Goal
x
## Architecture
x
## Tech Stack
x
## Spec
x
## Review Focus
reviewer 只看 correctness
## Global Constraints
x
## Dependencies
x
## File Scope
x

## Baseline
- command: pytest -q
- exit: 0

## Review
independence: L0
implementer: 软件架构师
reviewer: 代码审查员

## Rulings
Ruling: x — y — z

## Integration Verification
- command: pytest -q
- exit: 0

### Task 1: alpha

do a
"""

PLAN_REL = "docs/superpowers/plans/p.md"
LEDGER_REL = ".superpowers/sdd/p/progress.md"
LEDGER_HEAD = "# SDD ledger — plan: docs/superpowers/plans/p.md\n\n"

# G5/G6 派发证据（dispatch 门禁）：完成态必须有 implementer/reviewer 派发行，
# 专家名与 category 必须与 config/experts.json 一致。
DISPATCHES = (
    "## Dispatches\n\n"
    "dispatch 1 role=implementer agent=\"软件架构师\" "
    "category=backend-architecture instance=1 base=abc123 "
    "brief=.superpowers/sdd/p/task-1-brief.md "
    "report=.superpowers/sdd/p/task-1-report.md changeset=-\n"
    "dispatch 1 role=reviewer agent=\"代码审查员\" "
    "category=engineering-quality instance=1 base=abc123 "
    "brief=.superpowers/sdd/p/task-1-brief.md "
    "report=.superpowers/sdd/p/review-1.md changeset=-\n\n")


def _safe_write(root, rel, content):
    """在临时根内安全写文件：解析后必须仍在 root 之下。"""
    target = (root / rel).resolve()
    root_resolved = root.resolve()
    if root_resolved not in target.parents and target != root_resolved:
        raise ValueError("路径逃出临时根：%s" % rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


def build(root, *, tasks="- [x] 1.1 alpha\n", ledger=None, plan=PLAN_FULL,
          delta_spec=True, workspace=True, archive_dir=False):
    """构造一个「证据齐备」的最小项目树，再按参数逐项注入缺陷。"""
    _safe_write(root, "openspec/changes/demo/proposal.md", "## Why\nx\n")
    _safe_write(root, "openspec/changes/demo/design.md", "## Design\nx\n")
    _safe_write(root, "openspec/changes/demo/tasks.md", tasks)
    _safe_write(root, "openspec/changes/demo/.openspec.yaml", "name: demo\n")
    if delta_spec:
        _safe_write(root, "openspec/changes/demo/specs/auth/spec.md", "## Requirement\nx\n")
    _safe_write(root, "openspec/specs/auth/spec.md", "## Purpose\nx\n")
    if plan is not None:
        _safe_write(root, PLAN_REL, plan)
    if workspace:
        _safe_write(root, LEDGER_REL,
                    (ledger if ledger is not None else LEDGER_HEAD + DISPATCHES +
                     "independence: L0\nTask 1: complete (abc123)\n"))
        _safe_write(root, ".superpowers/sdd/p/task-1-brief.md", "brief\n")
        _safe_write(root, ".superpowers/sdd/p/task-1-report.md", "report\n")
    if archive_dir:
        _safe_write(root, "openspec/changes/archive/2026-01-01-demo/proposal.md", "x\n")
    return root


@pytest.fixture
def proj():
    d = Path(tempfile.mkdtemp(prefix="wfc_gates_")).resolve()
    yield d
    shutil.rmtree(str(d), ignore_errors=True)


def runp(root, change="demo", plan=PLAN_REL, scale="medium"):
    return wc.run(change=change, plan=plan, scale=scale, root=str(root))


def find(rep, needle):
    """取 check 名含 needle 的条目（沿用现有测试的中文子串断言口径）。"""
    hits = [i for i in rep.items if needle in i["check"]]
    assert hits, "没有找到 check 含 %r 的条目；实际 checks=%s" % (
        needle, [i["check"] for i in rep.items])
    return hits[0]


def run_status(root, needle=None, **kw):
    rep, _ = runp(root, **kw)
    return find(rep, needle) if needle else rep


# ===========================================================================
# A. #1 —— change 名缺失的三态分流
# ===========================================================================

def test_unknown_change_name_is_fail_not_skip(proj):
    """变更名拼错必须 FAIL，不得 SKIP。

    修前实测：真实目录叫 `demo`，传 `--change dmeo` →
    `汇总：OK 3 / WARN 0 / FAIL 0 / SKIP 7`，`结论：无 FAIL 项`，**rc=0**。
    S2/S5/S8 三道门禁同时静默消失——一次拼写错误让门禁整体失效。

    根因：把「参数拼错」（应 FAIL）与「OpenSpec 未初始化」（应 SKIP）并进同一分支。
    """
    build(proj)
    rep, _ = runp(proj, change="dmeo")
    item = find(rep, "变更目录存在")
    assert item["status"] == wc.FAIL, (
        "变更名不存在必须 FAIL，实际 %s（detail=%s）" % (item["status"], item["detail"]))
    assert rep.has_fail()


def test_unknown_change_name_nonzero_exit(proj):
    """rc 必须非零——否则主控会把「无 FAIL 项」当放行证。"""
    build(proj)
    rc = wc.main(["--root", str(proj), "--change", "dmeo",
                  "--plan", PLAN_REL, "--scale", "medium"])
    assert rc == 1


def test_unknown_change_does_not_swallow_later_stages(proj):
    """S2 判定失败后，S8 的检查项仍必须产出（不得 `return` 吞掉后续阶段）。

    修前实测：`:144-147` 的 `return` 让 S5/S8 整段消失，连 PARKED 都不查。
    """
    build(proj)
    rep, _ = runp(proj, change="dmeo")
    assert any("归档" in i["check"] or "PARKED" in i["check"] for i in rep.items), (
        "S2 失败后 S8 的检查项消失了——门禁被 `return` 整段吞掉")


def test_no_openspec_dir_still_skips(proj):
    """合法场景守卫：未初始化 OpenSpec 时，若没传 --change 应 SKIP 而非 FAIL。

    防的破坏：把「未初始化」也判 FAIL，导致非 OpenSpec 项目无法用它核对
    （本项目自身就是这种状态：实测 `openspec=无`）。
    """
    build(proj)
    shutil.rmtree(str(proj / "openspec"), ignore_errors=True)
    rep, _ = wc.run(change=None, plan=PLAN_REL, scale="light", root=str(proj))
    items = [i for i in rep.items if "变更目录" in i["check"]]
    assert items, "S2 应产出一条检查项"
    assert items[0]["status"] in (wc.SKIP, wc.OK), (
        "未初始化 OpenSpec 且未传 --change 时不该 FAIL，实际 %s" % items[0]["status"])


def test_archived_change_reports_archived_not_missing(proj):
    """已归档的变更应给出「已归档」提示，而不是笼统的「不存在」。

    这是可操作性要求：两者都 FAIL，但用户看到的信息决定他下一步做什么。
    """
    build(proj, archive_dir=True)
    shutil.rmtree(str(proj / "openspec/changes/demo"), ignore_errors=True)
    item = run_status(proj, "变更目录存在", change="demo")
    assert item["status"] == wc.FAIL
    assert "归档" in item["detail"], (
        "已归档场景应提示「已归档」，实际 detail=%s" % item["detail"])


def test_change_name_path_traversal_rejected(proj):
    """`--change ../../docs` 必须 FAIL，不得逃出 openspec/changes。

    修前实测：`os.path.join(root,"openspec","changes","../../docs")` 解析到
    `<root>/docs`，即 `--change` 可以指向任意目录并对其做「规格检查」。
    """
    build(proj)
    item = run_status(proj, "变更目录存在", change="../../docs")
    assert item["status"] == wc.FAIL


# ===========================================================================
# B. #2 —— independence 多标记取值
# ===========================================================================

def test_independence_worst_marker_wins(proj):
    """账本先写「L0 设想」再写「最终 L2」时必须判 L2。

    修前实测：`re.search` 只取首个匹配 → `[ OK ] 级别 L0`。
    而 L2 是 workflow.json `reviewer_independence.levels.L2` 定义的
    「禁止交付」——全流程唯一硬性交付禁止项，却被一句历史讨论洗白。
    """
    build(proj, ledger=LEDGER_HEAD + "independence: L0 设想\n"
                                    "最终 independence: L2（无审查）\n"
                                    "Task 1: complete (abc123)\n")
    item = run_status(proj, "独立性")
    assert item["status"] == wc.FAIL, (
        "末位是 L2 应判 FAIL，实际 %s（detail=%s）" % (item["status"], item["detail"]))
    assert "L2" in item["detail"]


def test_independence_across_plan_and_ledger_worst_wins(proj):
    """计划写 L0、账本写 L2：两份载体取最坏值（不能只看先出现的那份）。"""
    build(proj, ledger=LEDGER_HEAD + "independence: L2\nTask 1: complete (abc123)\n")
    item = run_status(proj, "独立性")
    assert item["status"] == wc.FAIL


def test_independence_l2_alone_still_fails(proj):
    """回归守卫：只写 L2 时本来就能判 FAIL，修复不得破坏这条既有能力。"""
    build(proj, ledger=LEDGER_HEAD + "independence: L2\nTask 1: complete (abc123)\n")
    assert run_status(proj, "独立性")["status"] == wc.FAIL


def test_independence_l0_alone_passes(proj):
    """回归守卫：只写 L0 时必须 OK（不得改成「有多个标记就 FAIL」的过度收紧）。"""
    build(proj)
    assert run_status(proj, "独立性")["status"] == wc.OK


def test_independence_marker_in_code_fence_ignored(proj):
    """围栏代码块里的示例 `independence: L0` 不得充当证据。

    防的破坏：账本/计划里贴了一段模板示例（```...independence: L0...```），
    被当成真实标记，从而把真实的 L2 判成 L0。
    """
    build(proj, ledger=LEDGER_HEAD + "```\nindependence: L0   # 示例\n```\n"
                                    "independence: L2\nTask 1: complete (abc123)\n")
    assert run_status(proj, "独立性")["status"] == wc.FAIL


# ===========================================================================
# C. #5 —— tasks.md 列表符与归档门禁静默
# ===========================================================================

def test_star_bullet_tasks_are_counted(proj):
    """`* [ ]` 必须被计入勾选统计。

    修前实测：`count_checkboxes` 只认 `^\\s*-\\s*\\[`，星号列表 →
    `total==0` → `[SKIP] tasks.md 无勾选项`。OpenSpec 自己的解析器接受
    `-`/`*`/`+`/`1.`/`1)`（见 node_modules/@fission-ai/openspec/dist/utils/task-progress.js）。
    """
    build(proj, tasks="* [ ] alpha\n* [x] beta\n")
    item = run_status(proj, "completedTasks")
    assert item["status"] == wc.FAIL, (
        "星号列表的未完成任务未被计入（应 FAIL 1/2 完成）；实际 %s" % item["status"])
    assert "未完成 1" in item["detail"], (
        "应识别出 1 项未完成；detail=%s" % item["detail"])


def test_plus_and_ordered_bullets_are_counted(proj):
    """`+ [ ]` 与 `1. [ ]` 同样必须计入（OpenSpec 口径：任意 CommonMark 列表符）。"""
    build(proj, tasks="+ [ ] a\n1. [ ] b\n")
    item = run_status(proj, "completedTasks")
    assert item["status"] == wc.FAIL
    assert "未完成 2" in item["detail"], (
        "两种列表符都应计入；detail=%s" % item["detail"])


def test_no_checkbox_at_all_is_fail_not_skip(proj):
    """tasks.md 存在但一个勾选框都没有 → 必须 FAIL（malformed），不得 SKIP。

    修前实测：`total==0` → SKIP 且 `return`，连带跳过 PARKED/specs/archive 三项，
    等于放行一个格式非法的变更。
    """
    build(proj, tasks="这是一份没有勾选框的任务清单\n")
    item = run_status(proj, "completedTasks")
    assert item["status"] == wc.FAIL, (
        "无勾选框应判 malformed FAIL，实际 %s" % item["status"])
    assert "解析不到任何勾选框" in item["detail"]


def test_no_checkbox_does_not_skip_parked_check(proj):
    """无勾选框时，PARKED / 主 spec / 归档三项仍必须产出检查项。"""
    build(proj, tasks="无勾选\n",
          ledger=LEDGER_HEAD + "independence: L0\nTask 2: parked (reason)\n")
    rep, _ = runp(proj)
    checks = " ".join(i["check"] for i in rep.items)
    assert "PARKED" in checks, "PARKED 检查被吞掉了；checks=%s" % checks


def test_completed_star_bullet_passes_archive(proj):
    """`* [x]` 全部完成时归档门禁应通过（不得因为换了列表符就一律 FAIL）。"""
    build(proj, tasks="* [x] 1.1 alpha\n")
    item = run_status(proj, "completedTasks")
    assert item["status"] == wc.OK, "全部完成却判 %s：%s" % (item["status"], item["detail"])


# ===========================================================================
# D. #6 —— 三元对齐：词尾边界 + 集合语义（含 2 处假红）
# ===========================================================================

def test_complete_pending_is_not_complete(proj):
    """`Task 2: complete_pending` 不得计入完成。

    修前实测：`Task\\s+\\d+.*:\\s*complete` 无词尾锚点 → 勾选 2 / ledger complete 2 → OK。
    """
    build(proj, tasks="- [x] 1.1 a\n- [x] 2.1 b\n",
          ledger=LEDGER_HEAD + "independence: L0\n"
                              "Task 1: complete (abc)\nTask 2: complete_pending\n")
    item = run_status(proj, "三元对齐")
    assert item["status"] == wc.FAIL, (
        "complete_pending 被计为完成；detail=%s" % item["detail"])


def test_completed_word_is_still_accepted(proj):
    """`Task 1: completed` 是合法变体，不得因加词尾锚点而误杀。

    防的破坏：把 `\\b` 写成 `$` 或过严的 lookahead，导致既合规写法也被判失败。
    """
    build(proj, ledger=LEDGER_HEAD + "independence: L0\nTask 1: completed (abc)\n")
    assert run_status(proj, "三元对齐")["status"] == wc.OK


def test_multi_line_complete_not_counted(proj):
    """跨行的 `Task 1:` ⏎ `complete` 不得计入（`\\s*` 跨行正是缺陷成因）。"""
    build(proj, ledger=LEDGER_HEAD + "independence: L0\nTask 1:\ncomplete\n")
    assert run_status(proj, "三元对齐")["status"] == wc.FAIL


def test_one_task_covers_multiple_leaves_is_ok(proj):
    """假红修复：一个 `### Task 1 (covers 1.1,1.2,1.3)` 覆盖 3 个叶子应判 OK。

    修前实测：`勾选 3 / ledger complete 1` → FAIL。
    而 references/stage-S3-plan.md:46 明文允许 `1 Task ≥ 1 叶子`（covers 语法）。
    即：按文档做对的写法被门禁判死——这是「制度逼人编证据」的典型来源。
    """
    build(proj, tasks="- [x] 1.1 a\n- [x] 1.2 b\n- [x] 1.3 c\n",
          ledger=LEDGER_HEAD + "independence: L0\nTask 1: complete (abc)\n")
    item = run_status(proj, "三元对齐")
    assert item["status"] == wc.OK, (
        "一 Task 覆盖多叶子被误判；detail=%s" % item["detail"])


def test_two_completes_on_one_line_counted_separately(proj):
    """假红修复：同一行写两个 `Task N: complete` 必须计为 2。

    修前实测：`.*` 贪婪 → `勾选 2 / ledger complete 1` → FAIL。
    """
    build(proj, tasks="- [x] 1.1 a\n- [x] 2.1 b\n",
          ledger=LEDGER_HEAD + "independence: L0\n"
                              "Task 1: complete (a) | Task 2: complete (b)\n")
    item = run_status(proj, "三元对齐")
    assert item["status"] == wc.OK, (
        "一行两个 complete 被合并；detail=%s" % item["detail"])


def test_leaf_without_number_falls_back_to_count(proj):
    """叶子无编号时退化到计数比较，且不得误报。

    防的破坏：集合判据在「tasks.md 无编号」时算出空集，把一切判成 FAIL。
    """
    build(proj, tasks="- [x] alpha\n- [x] beta\n",
          ledger=LEDGER_HEAD + "independence: L0\n"
                              "Task 1: complete (a)\nTask 2: complete (b)\n")
    assert run_status(proj, "三元对齐")["status"] == wc.OK


# ===========================================================================
# E. #7 —— 段名精确匹配
# ===========================================================================

def test_review_focus_does_not_satisfy_review_section(proj):
    """`## Review Focus` 不得冒充 `## Review`（审查结论）。

    修前实测：计划里只有 `## Review Focus: reviewer 只看 correctness`
    → `[ OK ] 审查结论已持久化`。即用 S3 的「计划必备段」冒充了 S6 的「审查结论证据」。
    """
    plan = PLAN_FULL.replace(
        "## Review\nindependence: L0\nimplementer: 软件架构师\n"
        "reviewer: 代码审查员\n", "")
    build(proj, plan=plan)
    item = run_status(proj, "审查结论")
    assert item["status"] != wc.OK, (
        "Review Focus 冒充了 Review 段；status=%s" % item["status"])


def test_spec_section_not_satisfied_by_specification(proj):
    """`## Specification` 不得满足必备段 `Spec`（前缀匹配无边界）。

    修前实测：`^#+\\s*Spec` 会命中 `## Specification of things` → `[OK] 必备段：Spec`。
    后果：某段只需以必备段名**开头**即可冒充，8 个必备段检查形同虚设。
    """
    plan = PLAN_FULL.replace("## Spec\nx\n", "## Specification of things\nx\n")
    build(proj, plan=plan)
    item = run_status(proj, "必备段：Spec")
    assert item["status"] == wc.FAIL, (
        "`## Specification` 冒充了 `## Spec`；status=%s" % item["status"])


def test_architecture_notes_not_satisfy_architecture(proj):
    """`## Architecture Notes` 不得满足必备段 `Architecture`（同族缺陷）。"""
    plan = PLAN_FULL.replace("## Architecture\nx\n", "## Architecture Notes\nx\n")
    build(proj, plan=plan)
    assert run_status(proj, "必备段：Architecture")["status"] == wc.FAIL


def test_exact_section_still_passes(proj):
    """回归守卫：精确段名写法必须仍然通过（不得收紧成永远 FAIL）。"""
    build(proj)
    for sec in ("Goal", "Architecture", "Tech Stack", "Spec",
                "Review Focus", "Global Constraints", "Dependencies", "File Scope"):
        assert run_status(proj, "必备段：%s" % sec)["status"] == wc.OK, sec


def test_section_with_inline_comment_still_passes(proj):
    """`## Review（审查结论）` 这类带括注的写法应视为同一个段（可操作性）。"""
    plan = PLAN_FULL.replace("## Review\n", "## Review（审查结论）\n")
    build(proj, plan=plan)
    assert run_status(proj, "审查结论")["status"] == wc.OK


# ===========================================================================
# F. #8 —— trim_matrix 生效 / 规模校验 / 只读误标防护
# ===========================================================================

def test_readonly_scale_has_zero_fail(proj):
    """只读规模：装配齐全的只读任务应 0 FAIL。

    修前实测：`--scale readonly` → 11 项 FAIL（含 `## Baseline`、`### Task N:`
    、independence 等），rc=1。而 trim_matrix 对 readonly 声明 S1–S8 全 `-`，
    两轴工具对同一任务给出互相矛盾的结论，用户只能「无视 rc」或「编造证据」。

    **本用例不传 --plan**（P6 A-2 修复后）：只读任务按 trim_matrix 不产生
    plan，所以「只读 + 给了 plan」是自相矛盾的声明，现在会 FAIL
    （`malformed:readonly_mismatch`）。要测「只读任务正常通过」，
    夹具就必须是不带 plan 的只读形态。
    """
    build(proj, workspace=False, tasks="- [x] 1\n")
    rep, _ = wc.run(change=None, plan=None, scale="readonly", root=str(proj))
    assert rep.count(wc.FAIL) == 0, (
        "readonly 不该有 FAIL；实际 FAIL=%d：%s"
        % (rep.count(wc.FAIL),
           [(i["check"], i["detail"][:60]) for i in rep.items if i["status"] == wc.FAIL]))


def test_readonly_with_plan_is_contradiction(proj):
    """只读 + 给了 --plan 是自相矛盾 → 必须 FAIL（P6 A-2 的正面表达）。

    这条是上一条的反面：上一条测「干净只读能过」，这条测「自相矛盾必须卡」。
    """
    build(proj, workspace=False, tasks="- [x] 1\n")
    _safe_write(proj, "docs/superpowers/plans/ro.md", "# 只读分析\n\n## Goal\n看代码\n")
    rep, _ = wc.run(change=None, plan="docs/superpowers/plans/ro.md",
                    scale="readonly", root=str(proj))
    assert any(i["id"] == "S0.SCALE_MISMATCH" and i["status"] == wc.FAIL
               for i in rep.items), (
        "只读 + --plan 未被判为矛盾声明；FAIL=%s"
        % [(i["id"], i["reason"]) for i in rep.items if i["status"] == wc.FAIL])


def test_readonly_skips_are_labelled_with_reason(proj):
    """被裁剪的阶段必须产出 SKIP 且写明理由，不能凭空消失（可审计）。"""
    build(proj, workspace=False)
    _safe_write(proj, "docs/superpowers/plans/ro.md", "# 只读\n\n## Goal\nx\n")
    rep, _ = wc.run(change=None, plan="docs/superpowers/plans/ro.md",
                    scale="readonly", root=str(proj))
    skips = [i for i in rep.items if i["status"] == wc.SKIP]
    assert skips, "READONLY 下应有被裁剪阶段的 SKIP 记录"
    for i in skips:
        assert i["detail"], "SKIP 必须写理由：%s" % i["check"]


@pytest.mark.parametrize("bad", ["nonsense", "Medium", " medium", "LIGHT"])
def test_invalid_scale_is_fail(proj, bad):
    """非法/大小写不规范/带空格的规模值必须 FAIL。

    修前实测：`--scale nonsense` → `[ OK ] 规模已分类 —— scale=nonsense`。
    未知规模无法查 trim_matrix，只能按最严执行或直接报错——绝不能判 OK。
    """
    build(proj)
    rep, _ = wc.run(change="demo", plan=PLAN_REL, scale=bad, root=str(proj))
    item = find(rep, "规模")
    assert item["status"] == wc.FAIL, (
        "scale=%r 被接受为 OK（detail=%s）" % (bad, item["detail"]))


def test_invalid_scale_exit_code_is_param_error(proj):
    """CLI 层非法规模应返回 2（参数错误），与「内容不合格」的 1 区分开。"""
    build(proj)
    rc = wc.main(["--root", str(proj), "--change", "demo",
                  "--plan", PLAN_REL, "--scale", "nonsense"])
    assert rc == 2, "非法 --scale 应 rc=2，实际 %d" % rc


def test_light_scale_does_not_demand_all_eight_sections(proj):
    """轻量规模不得要求全部 8 个必备段（「简」只减项、不减严重度）。

    修前实测：`--scale light` 下只含 Goal 与 Task 标题的计划仍被判 7 个必备段 FAIL。
    """
    build(proj, plan="# P\n\n## Goal\nx\n\n### Task 1: a\n",
          ledger=LEDGER_HEAD + "independence: L0\nTask 1: complete (abc)\n")
    rep, _ = wc.run(change="demo", plan=PLAN_REL, scale="light", root=str(proj))
    section_fails = [i for i in rep.items
                     if "必备段" in i["check"] and i["status"] == wc.FAIL]
    assert not section_fails, (
        "light 仍要求全部必备段：%s" % [i["check"] for i in section_fails])


def test_light_scale_still_requires_task_title(proj):
    """「简」不得形同虚设：缺 `### Task N:` 必须 FAIL（task-brief 脚本依赖它）。"""
    build(proj, plan="# P\n\n## Goal\nx\n", 
          ledger=LEDGER_HEAD + "independence: L0\n")
    rep, _ = wc.run(change="demo", plan=PLAN_REL, scale="light", root=str(proj))
    item = find(rep, "任务标题")
    assert item["status"] == wc.FAIL


def test_readonly_with_change_or_plan_warns(proj):
    """只读误标防护：声明 readonly 却给了 --change/--plan 必须告警。

    防的破坏：trim_matrix 生效后，任何人只要写 `--scale readonly` 就能让
    任意真实变更拿到 rc=0——从「误报淹没」退化成「一键放行」，性质更坏。
    """
    build(proj)
    rep, _ = wc.run(change="demo", plan=PLAN_REL, scale="readonly", root=str(proj))
    assert any(i["status"] in (wc.WARN, wc.FAIL) for i in rep.items), (
        "readonly 同时给了 change 与 plan 却无任何告警")
    detail = " ".join(i["detail"] for i in rep.items)
    assert "只读" in detail or "readonly" in detail.lower(), (
        "告警需写明规模可能标注错误；detail=%s" % detail)


def test_scale_conflicts_with_ledger_fails(proj):
    """账本记录的规模与 --scale 冲突必须 FAIL（runtime 自报 vs 账本留痕交叉校验）。

    这是真正的闭环：只靠调用方自报 `--scale` 无法防住「标注 readonly 逃避门禁」。
    """
    build(proj, ledger=LEDGER_HEAD + "## Scale\nmedium\n"
                                    "independence: L0\nTask 1: complete (abc)\n")
    rep, _ = wc.run(change="demo", plan=PLAN_REL, scale="readonly", root=str(proj))
    assert rep.has_fail(), "账本写 medium 却传 readonly，应报冲突 FAIL"


# ===========================================================================
# G. J / M / P —— 追加假绿
# ===========================================================================

def test_missing_plan_at_medium_is_fail(proj):
    """medium 规模下不给 --plan 必须 FAIL。

    修前实测：`--change demo --scale medium`（无 --plan）→
    `OK 10 / WARN 1 / FAIL 0 / SKIP 5`，rc=0。S3/S4/S7 三项证据全部跳过。
    """
    build(proj)
    rep, _ = wc.run(change="demo", plan=None, scale="medium", root=str(proj))
    item = find(rep, "计划文档")
    assert item["status"] == wc.FAIL, (
        "medium 下缺 --plan 被判 %s（SKIP 即假绿）" % item["status"])


def test_missing_change_at_medium_is_fail(proj):
    """medium 规模下不给 --change 必须 FAIL（S2 规格产物无从核对）。"""
    build(proj)
    rep, _ = wc.run(change=None, plan=PLAN_REL, scale="medium", root=str(proj))
    items = [i for i in rep.items if "变更目录" in i["check"]]
    assert items and items[0]["status"] == wc.FAIL, (
        "medium 下缺 --change 未判 FAIL：%s" % (items and items[0]["status"]))


def test_missing_workspace_at_medium_not_silent(proj):
    """medium、变更未完成、无 workspace → 必须 FAIL 或具名 WARN，不得静默 rc=0。

    修前实测：`--change demo --plan ...`（无 workspace）→
    `OK 27 / WARN 1 / FAIL 0 / SKIP 2`，rc=0。S5 整段 SKIP，
    而 workflow.json 把逐任务产物标为 `required: true`。
    """
    build(proj, workspace=False, tasks="- [ ] 1.1 alpha\n")
    rep, _ = runp(proj)
    item = find(rep, "任务产物")
    assert item["status"] in (wc.FAIL, wc.WARN), (
        "无 workspace 却被判 %s" % item["status"])
    assert item["status"] != wc.SKIP or item["detail"].count("inapplicable") > 0, (
        "无 workspace 的 SKIP 必须写明 inapplicable 理由，不能静默：%s" % item["detail"])


def test_missing_root_fails(proj):
    """`--root` 指向不存在的目录必须 FAIL。

    修前实测：`[ OK ] 环境已探测（git / openspec root） —— git=无, openspec=无`，
    rc=0。根因是 `"env_probed": True` 写死——环境探测从未真正发生。
    """
    missing = str(proj / "does-not-exist")
    rep, ctx = wc.run(change=None, plan=None, scale="medium", root=missing)
    item = find(rep, "环境已探测")
    assert item["status"] == wc.FAIL, (
        "不存在的 root 被判 OK（env_probed 写死）")


def test_existing_root_env_probe_is_ok(proj):
    """回归守卫：真实存在的 root 环境探测仍应为 OK。"""
    build(proj)
    assert run_status(proj, "环境已探测")["status"] == wc.OK


# ===========================================================================
# H. 杂项
# ===========================================================================

def test_archive_substring_match_rejected(proj):
    """`archive/2026-01-01-demo-v2/` 不得满足变更 `demo`（子串匹配缺陷）。

    修前实测：`ctx["change"] in e` → `my-change` 命中 `my-change-v2`。
    """
    build(proj, tasks="- [x] 1.1 a\n")
    _safe_write(proj, "openspec/changes/archive/2026-01-01-demo-v2/proposal.md", "x\n")
    item = run_status(proj, "归档目录")
    assert item["status"] != wc.OK, (
        "子串匹配误命中：%s" % item["detail"])


def test_archive_dir_absent_produces_an_item(proj):
    """archive/ 不存在时必须产出一条检查项（修前：一个都不产生）。

    修前实测：`if os.path.isdir(arch)` 为假 → 完全不 `rep.add`，
    归档状态在报告里彻底隐形。
    """
    build(proj, tasks="- [x] 1.1 a\n")
    rep, _ = runp(proj)
    assert any("归档" in i["check"] for i in rep.items), (
        "archive 目录缺失时没有任何检查项")


def test_no_stage_silently_emits_zero_items(proj):
    """INV-R1 无静默：每个未被裁剪的阶段至少产出一条检查项。

    防的破坏：任何未来新增的提前 `return` 让某阶段整段消失——
    这正是 #1/#5 的共同根因形态。
    """
    build(proj)
    rep, ctx = runp(proj)
    gates = {i["gate"] for i in rep.items}
    assert len(gates) >= 8, "只产出了 %d 个阶段的检查项：%s" % (len(gates), sorted(gates))


def test_report_items_carry_identity(proj):
    """每条检查项应带稳定 id 与理由码，便于覆盖自检与机器消费。"""
    build(proj)
    rep, _ = runp(proj)
    assert all("id" in i for i in rep.items), "检查项缺 id 字段"


# ---------------------------------------------------------------------------
# I. S0.DOMAIN 关联性（enforce-domain-routing #11）
#
# 六格主判定（no_ledger / missing / ok / readonly_skip / malformed，含中文
# Scale「中任务」「只读」双形态夹具）已由 tests/test_domain_routing_mandatory.py
# 的 A7 组锁定；本组补 #11 账本关联性维度——遗留账本不得被扫入执法。
# ---------------------------------------------------------------------------

LEGACY_LEDGER = ("# SDD ledger — plan: docs/superpowers/plans/old.md\n\n"
                 "Task 1: complete (abc123)\n")


def test_s0_domain_legacy_ledger_not_scanned_when_plan_given(proj):
    """#11：--plan 给定时只查 plan 关联账本，不扫全仓遗留账本。

    本仓存在遗留账本（openspec-impl / vendor-skills，均无 Triage 域路由行）。
    若判定表做 discover_ledger 全仓兜底，合法运行会因遗留账本缺行被无限期
    FAIL——执法对象必须是 S0 即产生的**本计划**账本。
    """
    _safe_write(proj, PLAN_REL, PLAN_FULL)
    # 遗留账本：在 plan 关联 workspace（.superpowers/sdd/p/）之外，缺域路由行
    _safe_write(proj, ".superpowers/sdd/legacy-impl/progress.md", LEGACY_LEDGER)
    rep, _ctx = runp(proj)
    bad = [i for i in rep.items if i.get("reason") == "s0_domain_missing"]
    assert not bad, (
        "plan 关联账本缺失时不得扫全仓拿遗留账本执法（#11）；FAIL=%s"
        % [(i["id"], i["detail"]) for i in bad])
    skips = [i for i in rep.items if i.get("reason") == "inapplicable:no_ledger"]
    assert skips, (
        "plan 关联账本缺失应显式 SKIP（inapplicable:no_ledger），不得静默不产出；"
        "实际 S0.DOMAIN 相关 items=%s"
        % [(i["id"], i["status"], i["reason"]) for i in rep.items if i["id"] == "S0.DOMAIN"])
    assert skips[0]["status"] == wc.SKIP


def test_s0_domain_ok_cell_unaffected_by_legacy_ledger(proj):
    """#11 正向：plan 关联账本行齐 → OK 格成立，遗留账本不产生任何干扰。"""
    _safe_write(proj, PLAN_REL, PLAN_FULL)
    _safe_write(proj, ".superpowers/sdd/legacy-impl/progress.md", LEGACY_LEDGER)
    _safe_write(proj, LEDGER_REL,
                LEDGER_HEAD + "## Triage\n\n| 项 | 值 |\n|---|---|\n"
                "| 任务名 | x |\n"
                "| 领域（category） | backend-architecture |\n"
                "| 专家（name/basis） | 软件架构师（semantic） |\n")
    rep, _ctx = runp(proj)
    bad = [i for i in rep.items if i.get("reason") == "s0_domain_missing"]
    assert not bad, "行齐的 plan 关联账本不得判 s0_domain_missing（假红）"
    oks = [i for i in rep.items if i.get("id") == "S0.DOMAIN" and i["status"] == wc.OK]
    assert oks, (
        "行齐的 plan 关联账本必须产出 S0.DOMAIN OK 项；实际 S0.DOMAIN items=%s"
        % [(i["status"], i["reason"]) for i in rep.items if i["id"] == "S0.DOMAIN"])


def test_s8_parked_status_json_false_但账本有PARKED须FAIL(proj):
    """P1-4：.status.json parked=false，但账本有 PARKED 时，S8.PARKED 必须 FAIL。

    旧实现 .status.json 存在即以其 parked 字段为准，不查账本兜底——
    账本中真实存在的 PARKED 任务会被漏判，违反 W8「PARKED 默认禁归档」。
    修复前本用例因 S8.PARKED 报 OK 而 RED。
    """
    build(proj)
    # .status.json 声明 parked=false
    _safe_write(proj, "openspec/changes/demo/.status.json",
                json.dumps({"parked": False, "PARKED": False}, ensure_ascii=False))
    # 但账本中存在 PARKED 任务
    _safe_write(proj, LEDGER_REL,
                LEDGER_HEAD + "independence: L0\n"
                "Task 1: complete (abc123)\n"
                "Task 2: PARKED (def456) — 裁决\n")

    rep, _ctx = runp(proj)
    s8_parked = [i for i in rep.items if i.get("id") == "S8.PARKED"]
    assert s8_parked, "S8.PARKED 检查项必须产出"
    assert s8_parked[0]["status"] == wc.FAIL, (
        "P1-4：账本有 PARKED 但 .status.json parked=false 时 S8.PARKED 须 FAIL，"
        "不得被 .status.json 单点口径漏判\n"
        f"实际：{s8_parked[0]['status']} detail={s8_parked[0].get('detail','')}"
    )


# ---------------------------------------------------------------------------
# J. S1.DESIGN_LEAK：本次新增判据与严重度
#
# 旧实现只认「文件名含当天日期」，未带日期的设计文件直接漏检；
# 命中后也只 WARN，不触发 rc≠0。以下用例锁定新语义：
#   - 本次新增 = 文件名含 today OR mtime 日期 == today，再排除 git tracked
#   - medium/large/非法规模命中即 FAIL（design_not_allowed）
#   - light/bug 缺「非权威」标注或不可读 → FAIL
# ---------------------------------------------------------------------------

def _green(root):
    """补齐与 S1 无关的两处既有 FAIL，让 S1 的 rc 断言只反映 S1。"""
    _safe_write(root, LEDGER_REL,
                LEDGER_HEAD
                + "## Triage\n\n| 项 | 值 |\n|---|---|\n"
                + "| 任务名 | x |\n"
                + "| 领域（category） | backend-architecture |\n"
                + "| 专家（name/basis） | 软件架构师（semantic） |\n\n"
                + DISPATCHES
                + "independence: L0\nTask 1: complete (abc123)\n")
    _safe_write(root, ".superpowers/sdd/p/review-1.md",
                "VERDICT: APPROVED\nINDEPENDENCE: L0\n")


def _s1_item(rep):
    hits = [i for i in rep.items if i.get("id") == "S1.DESIGN_LEAK"]
    assert hits, "S1.DESIGN_LEAK 检查项必须产出"
    return hits[0]


def test_s1_medium_flags_undated_today_file(proj):
    """medium 任务：文件名不带日期、但今天创建的 design 文件必须 FAIL。

    修前实测：`S1-order-query-api-design.md` 不含 today，stale 为空 → OK。
    """
    build(proj)
    _green(proj)
    _safe_write(proj, "docs/superpowers/specs/S1-order-query-api-design.md",
                "非权威：本文件不承载验收\n")
    rep, _ = runp(proj, scale="medium")
    item = _s1_item(rep)
    assert item["status"] == wc.FAIL, (
        "medium 下今天创建的未带日期 design 文件必须 FAIL，实际 %s" % item["status"])
    assert item.get("reason") == "design_not_allowed", item.get("reason")
    assert "S1-order-query-api-design.md" in item.get("detail", "")


def test_s1_medium_flags_marked_file(proj):
    """medium 任务：即使标了「非权威」，S1 也不允许落盘。"""
    build(proj)
    _green(proj)
    _safe_write(proj, "docs/superpowers/specs/undated.design.md",
                "非权威：本文件不承载验收\n")
    rep, _ = runp(proj, scale="medium")
    item = _s1_item(rep)
    assert item["status"] == wc.FAIL
    assert item.get("reason") == "design_not_allowed"


def test_s1_medium_leak_exits_nonzero(proj):
    """S1 违规必须让 workflow_check rc=1，不得只 WARN。"""
    build(proj)
    _green(proj)
    _safe_write(proj, "docs/superpowers/specs/undated.design.md",
                "非权威：本文件不承载验收\n")
    rc = wc.main(["--root", str(proj), "--change", "demo",
                  "--plan", PLAN_REL, "--scale", "medium"])
    assert rc == 1, "S1 违规时 rc 必须为 1，实际 %d" % rc


def test_s1_light_marked_file_ok(proj):
    """light 任务：落盘但首段标注「非权威」是合法路径。"""
    build(proj)
    _green(proj)
    _safe_write(proj, "docs/superpowers/specs/undated.design.md",
                "非权威：本文件不承载验收\n")
    rep, _ = runp(proj, scale="light")
    item = _s1_item(rep)
    assert item["status"] == wc.OK, (
        "light 且已标注非权威时应 OK，实际 %s（detail=%s）"
        % (item["status"], item.get("detail")))


def test_s1_light_unmarked_fails(proj):
    """light 任务：落盘但缺「非权威」标注必须 FAIL。"""
    build(proj)
    _green(proj)
    _safe_write(proj, "docs/superpowers/specs/undated.design.md", "设计内容\n")
    rep, _ = runp(proj, scale="light")
    item = _s1_item(rep)
    assert item["status"] == wc.FAIL
    assert item.get("reason") == "design_not_marked"


def test_s1_historical_mtime_ignored(proj):
    """历史 design 文件（mtime 早于今天）不得被判成本次违规。"""
    build(proj)
    _green(proj)
    old = _safe_write(proj, "docs/superpowers/specs/old-redesign.md", "历史设计\n")
    old_ts = 1704067200  # 2024-01-01
    os.utime(str(old), (old_ts, old_ts))
    rep, _ = runp(proj, scale="medium")
    item = _s1_item(rep)
    assert item["status"] == wc.OK, (
        "历史 design 文件被误判为本次违规：%s" % item.get("detail"))


def test_s1_git_tracked_today_mtime_ignored(proj):
    """git 已跟踪文件即使 mtime 被刷成今天，也不得算「本次新增」。

    防的是 fresh clone / checkout 当天，所有历史 tracked 文件 mtime 都是今天。
    """
    if shutil.which("git") is None:
        pytest.skip("环境无 git")
    build(proj)
    _green(proj)
    path = _safe_write(proj, "docs/superpowers/specs/tracked.design.md", "历史设计\n")
    rel = str(path.relative_to(proj)).replace("\\", "/")
    for cmd in (
        ["git", "-C", str(proj), "init", "-q"],
        ["git", "-C", str(proj), "add", "--", rel],
        ["git", "-C", str(proj), "-c", "user.name=Test",
         "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false",
         "commit", "-q", "-m", "seed"],
    ):
        r = __import__("subprocess").run(cmd, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    now = __import__("time").time()
    os.utime(str(path), (now, now))
    rep, _ = runp(proj, scale="medium")
    item = _s1_item(rep)
    assert item["status"] == wc.OK, (
        "git tracked 文件被误判为本次新增：%s" % item.get("detail"))


def test_s1_unreadable_candidate_fails(proj, monkeypatch):
    """候选文件读不出时不得静默放过，必须 FAIL 并标明不可读。"""
    build(proj)
    _green(proj)
    _safe_write(proj, "docs/superpowers/specs/undated.design.md",
                "非权威：本文件不承载验收\n")
    monkeypatch.setattr(wc, "read", lambda p: None)
    rep, _ = runp(proj, scale="light")
    item = _s1_item(rep)
    assert item["status"] == wc.FAIL
    assert item.get("reason") == "unverifiable:spec_unreadable"


# ---------------------------------------------------------------------------
# K. Bug 专项证据落 P3：## Bug Investigation
# ---------------------------------------------------------------------------

BUG_EVIDENCE_TEXT = """

## Bug Investigation

### 入口分诊
代码逻辑 Bug

### 根因调查
根因：空指针；复现命令 rc=1

### 假设三段
假设：X 是根因；预期证据 A；最小检验 B

### 分级与方案
分级：🟠 严重；方案 A / 方案 B；副作用自查完成

### 双确认
老板选择 A，原话「执行」

### TDD 复现
RED 输出 rc=1

### red-green 复验
GREEN → RED → GREEN

### 全量回归
736 passed, 1 skipped，无本次引入失败
"""


def test_bug_plan_requires_bug_investigation_section(proj):
    """bug 规模必须有 ## Bug Investigation，不能只把证据留在会话。"""
    build(proj)
    _green(proj)
    rep, _ = runp(proj, scale="bug")
    item = [i for i in rep.items
            if i.get("id") == "S3.SECTION:Bug Investigation"]
    assert item, "bug 规模必须产出 S3.SECTION:Bug Investigation 检查项"
    assert item[0]["status"] == wc.FAIL
    assert item[0].get("reason") == "missing:section"


def test_bug_plan_with_evidence_section_is_ok(proj):
    """补齐 P3 关键证据后，S3 必须转 OK。"""
    build(proj, plan=PLAN_FULL + BUG_EVIDENCE_TEXT)
    _green(proj)
    rep, _ = runp(proj, scale="bug")
    sec = [i for i in rep.items
           if i.get("id") == "S3.SECTION:Bug Investigation"]
    ev = [i for i in rep.items if i.get("id") == "S3.BUG_EVIDENCE"]
    assert sec and sec[0]["status"] == wc.OK
    assert ev and ev[0]["status"] == wc.OK, (
        "Bug 证据段存在但关键证据词缺失：%s"
        % (ev[0].get("detail") if ev else "无 S3.BUG_EVIDENCE"))


def test_bug_plan_with_empty_evidence_section_fails(proj):
    """只有空标题、没有关键证据时，仍必须 FAIL。"""
    build(proj, plan=PLAN_FULL + "\n## Bug Investigation\n\n只有标题\n")
    _green(proj)
    rep, _ = runp(proj, scale="bug")
    ev = [i for i in rep.items if i.get("id") == "S3.BUG_EVIDENCE"]
    assert ev and ev[0]["status"] == wc.FAIL
    assert ev[0].get("reason") == "missing:bug_evidence"


# ---------------------------------------------------------------------------
# L. D4 —— Bug 证据内容校验：占位语与最小信息量
#
# 根因（修前实测）：`## Bug Investigation` 只做 9 个 token 的子串存在判定，
# 整段填「略」也能通过；占位词表（TBD|TODO|适当的错误处理|同 Task N）不含「略」。
# 契约：每个 token 的证据块必须有最小信息量——反引号片段 / 命令行 / 数字 /
# ≥6 个非占位字符；只写「略/同上/见上/待补/N/A/TODO/TBD」或纯标题即 FAIL。
# ---------------------------------------------------------------------------

BUG_TOKENS = ("入口分诊", "根因", "假设", "方案", "副作用",
              "双确认", "RED", "red-green", "全量回归")


def _bug_evidence_body(fill):
    """按 9 个证据 token 生成 ## Bug Investigation 段，证据内容统一填 fill。"""
    blocks = ["\n## Bug Investigation\n"]
    for tok in BUG_TOKENS:
        blocks.append("### %s\n%s\n" % (tok, fill))
    return "\n".join(blocks)


def _bug_evidence_item(rep):
    hits = [i for i in rep.items if i.get("id") == "S3.BUG_EVIDENCE"]
    assert hits, "S3.BUG_EVIDENCE 检查项必须产出"
    return hits[0]


def test_bug_evidence_all_lue_fails(proj):
    """每个证据位都只写「略」→ 必须 FAIL（占位语不是证据）。"""
    build(proj, plan=PLAN_FULL + _bug_evidence_body("略"))
    _green(proj)
    rep, _ = runp(proj, scale="bug")
    item = _bug_evidence_item(rep)
    assert item["status"] == wc.FAIL, (
        "全填「略」的 Bug 证据段被判 %s——子串存在不等于证据存在"
        % item["status"])
    assert item.get("reason") == "malformed:bug_evidence_placeholder"


def test_bug_evidence_without_command_fails(proj):
    """只有极短空泛文字、没有命令/数字/反引号片段 → 必须 FAIL（信息量不足）。

    修复轮 2（P1-2）变更：最小信息量门槛从 ≥6 字降为 ≥3 字（「根因：缓存未命中」
    这类 3-5 字真实证据此前被误伤）。「已记录」恰为 3 字，属新门槛的合法证据，
    故本用例改用 2 字空泛文字「已记」——锁定的仍是「信息量不足一律 FAIL」。
    """
    build(proj, plan=PLAN_FULL + _bug_evidence_body("已记"))
    _green(proj)
    rep, _ = runp(proj, scale="bug")
    item = _bug_evidence_item(rep)
    assert item["status"] == wc.FAIL, (
        "只有「已记」这类空泛文字的 Bug 证据段被判 %s" % item["status"])
    assert item.get("reason") == "malformed:bug_evidence_placeholder"


# ---------------------------------------------------------------------------
# L2（修复轮 2，P1-2）：短但真实的证据不得被误伤
#
# 修前实测（门槛 ≥6 非占位字符）：
#   `根因：缓存未命中` → False（5 字，真实证据）
#   `双确认：已完成`   → False（3 字，真实证据）
#   `RED：已确认`      → False（3 字，真实证据）
# 这些是合法 P3 证据，"短" 不等于 "空"。新门槛 ≥3 非占位字符，
# 占位语（略/同上/见上/待补/待定/暂无/N/A/TODO/TBD）与空内容仍然 FAIL。
# ---------------------------------------------------------------------------

SHORT_REAL_EVIDENCE = [
    ("根因：缓存未命中", "根因"),
    ("双确认：已完成", "双确认"),
    ("RED：已确认", "RED"),
]


@pytest.mark.parametrize("block,token", SHORT_REAL_EVIDENCE,
                         ids=[b for b, _ in SHORT_REAL_EVIDENCE])
def test_short_real_evidence_passes(block, token):
    """短但真实的证据必须通过（最小信息量 ≥3 非占位字符）。"""
    assert wc._bug_evidence_ok(block, token) is True, (
        "真实短证据被误伤：%r（token=%s）" % (block, token))


PLACEHOLDER_EVIDENCE = [
    ("根因：略", "根因"),
    ("根因：见上", "根因"),
    ("双确认：待补", "双确认"),
    ("RED：", "RED"),
]


@pytest.mark.parametrize("block,token", PLACEHOLDER_EVIDENCE,
                         ids=[b for b, _ in PLACEHOLDER_EVIDENCE])
def test_placeholder_and_empty_evidence_fail(block, token):
    """占位语/空内容仍然 FAIL（门槛下降不等于放行占位）。"""
    assert wc._bug_evidence_ok(block, token) is False, (
        "占位语/空内容被判为证据：%r（token=%s）" % (block, token))


def test_bug_evidence_placeholder_integration_still_fails(proj):
    """整合口径：9 个证据位全填「略」仍必须 FAIL（回归护栏）。"""
    build(proj, plan=PLAN_FULL + _bug_evidence_body("略"))
    _green(proj)
    rep, _ = runp(proj, scale="bug")
    item = _bug_evidence_item(rep)
    assert item["status"] == wc.FAIL, "全填「略」被判 %s" % item["status"]
    assert item.get("reason") == "malformed:bug_evidence_placeholder"


# ---------------------------------------------------------------------------
# L3（修复轮 2，P1-2 P2）：fence 内的 `#` 行不得被当成段尾标题
#
# 修前实测：`## Bug Investigation` 下写
#   ```bash
#   # 启动服务
#   ```
# 时，`# 启动服务` 被当 `#` 级标题 → 段解析在 fence 中途截断，后续证据全部丢失。
# 契约：扫描段尾时维护 fence 状态，fence 内的 `#` 不算标题。
# ---------------------------------------------------------------------------

FENCE_HASH_CLOSED = (
    "\n## Bug Investigation\n"
    "```bash\n"
    "# 启动服务\n"
    "根因：缓存未命中\n"
    "```\n"
    "\n## 下一段\n"
    "x\n"
)

FENCE_HASH_UNCLOSED = (
    "\n## Bug Investigation\n"
    "```bash\n"
    "# 启动服务\n"
    "根因：缓存未命中\n"
    "\n## 下一段\n"
    "x\n"
)


@pytest.mark.parametrize("text,closed", [
    (FENCE_HASH_CLOSED, True),
    (FENCE_HASH_UNCLOSED, False),
], ids=["fence-closed", "fence-unclosed"])
def test_fence_hash_line_does_not_truncate_section(text, closed):
    """fence 内 `#` 行不得截断段解析——证据不得丢。

    闭合围栏：段尾必须停在 `## 下一段`（真实同级标题）。
    未闭合围栏：其后整体仍属围栏内容，段尾到文件末尾——关键是
    `根因：缓存未命中` 不得因 `# 启动服务` 被当标题而丢失。
    """
    body = wc.section_body(text, "Bug Investigation", keep_fences=True) or ""
    assert "根因：缓存未命中" in body, (
        "fence 内 `#` 行被当成标题，段解析提前截断（closed=%s）：%r"
        % (closed, body))
    if closed:
        assert "下一段" not in body, (
            "fence 外的真实同级标题仍必须截断段尾：%r" % body)


def test_bug_evidence_real_content_passes(proj):
    """含命令/数字/反引号片段的真实证据 → 必须 OK（不得误伤）。

    修复轮 3（P2-1）输入调整：修前 9 位统一填同一句 `` `pytest -q` rc=1 ``，
    新契约下「9 块去标签后完全相同」整体判占位，故改为逐位各异的真实证据。
    本用例锁的仍是「真实证据不得误伤」，不是「同文也算证据」——
    同文的判据由 test_uniform_filler_across_nine_blocks_fails 锁住。
    """
    build(proj, plan=PLAN_FULL + _bug_evidence_body_map({
        "入口分诊": "`pytest -q` rc=0 且 scale=light",
        "根因": "缓存未命中导致重复查询 3 次",
        "假设": "假设连接池上限 5 太小",
        "方案": "连接池调到 20 并加 2s 超时",
        "副作用": "并发峰值内存上涨约 8MB",
        "双确认": "`pytest -q` rc=0 全绿",
        "RED": "红 2 例（见 run1）",
        "red-green": "改后同命令全绿",
        "全量回归": "812 passed",
    }))
    _green(proj)
    rep, _ = runp(proj, scale="bug")
    item = _bug_evidence_item(rep)
    assert item["status"] == wc.OK, (
        "真实证据（命令 + 数字）被判 FAIL：%s" % item.get("detail"))


# ---------------------------------------------------------------------------
# L4（修复轮 3 / P2-1）：D4 占位补全 + 「9 块同文」整体判占位
#
# 修前实测的两条漏网路径：
#   ① 占位词表只有 略/同上/见上/待补/待定/暂无/N/A/TODO/TBD——
#      「见上文/同上所述/稍后补/待确认」四种常见敷衍写法照样算证据；
#   ② 9 个证据位**全填同一句话**（如「已记录」3 字，恰好达到 ≥3 门槛）
#      → 每一块都「有个最小信息量」，门禁判 OK。同文即无信息：9 处一致
#      等于只写了一处，剩余 8 处是抄写。
# ---------------------------------------------------------------------------

ROUND3_PLACEHOLDER_WORDS = ["见上文", "同上所述", "稍后补", "待确认"]


@pytest.mark.parametrize("word", ROUND3_PLACEHOLDER_WORDS)
def test_round3_placeholder_words_are_not_evidence(word):
    """P2-1 补全的占位词必须判「不是证据」。"""
    assert wc._bug_evidence_ok("根因：%s" % word, "根因") is False, (
        "占位词「%s」仍被当作证据" % word)


def _bug_evidence_body_map(mapping):
    """按 9 个 token 生成证据段，每块填 mapping[token]。"""
    blocks = ["\n## Bug Investigation\n"]
    for tok in BUG_TOKENS:
        blocks.append("### %s\n%s\n" % (tok, mapping[tok]))
    return "\n".join(blocks)


def test_uniform_filler_across_nine_blocks_fails(proj):
    """9 个证据块去标签后完全相同 → 整体判占位 FAIL。

    修前实测：全填「已记录」（3 字，恰达门槛）→ S3.BUG_EVIDENCE 判 OK。
    """
    build(proj, plan=PLAN_FULL + _bug_evidence_body("已记录"))
    _green(proj)
    rep, _ = runp(proj, scale="bug")
    item = _bug_evidence_item(rep)
    assert item["status"] == wc.FAIL, (
        "9 块同文被判 %s——同文即无信息，9 处一致只写了一处"
        % item["status"])
    assert item.get("reason") == "malformed:bug_evidence_placeholder"
    assert "完全相同" in (item.get("detail") or ""), (
        "FAIL 文案必须点明「完全相同」这层判据，实际 %r" % item.get("detail"))


DISTINCT_REAL_FILLS = {
    "入口分诊": "入口判 light_by_default（run1 复现）",
    "根因": "缓存未命中导致重复查询 3 次",
    "假设": "假设连接池上限 5 太小",
    "方案": "连接池调到 20 并加 2s 超时",
    "副作用": "并发峰值内存上涨约 8MB",
    "双确认": "pytest -q 全绿 rc=0",
    "RED": "`pytest tests/test_a.py` 红 2 例",
    "red-green": "改后同命令全绿",
    "全量回归": "812 passed",
}


def test_distinct_real_blocks_pass(proj):
    """9 块内容各异的真实证据 → 仍必须 OK（新判据不得误伤）。"""
    build(proj, plan=PLAN_FULL + _bug_evidence_body_map(DISTINCT_REAL_FILLS))
    _green(proj)
    rep, _ = runp(proj, scale="bug")
    item = _bug_evidence_item(rep)
    assert item["status"] == wc.OK, (
        "各块内容不同的真实证据被判 %s：%s"
        % (item["status"], item.get("detail")))


# ---------------------------------------------------------------------------
# L5（修复轮 3 / P2-2）：FAIL 文案必须与实现一致（≥3 个非占位字符）
# ---------------------------------------------------------------------------

def test_fail_message_matches_three_char_threshold(proj):
    """门槛实现是 ≥3，文案却写 ≥6——同一句 FAIL 自相矛盾。"""
    build(proj, plan=PLAN_FULL + _bug_evidence_body("已记"))
    _green(proj)
    rep, _ = runp(proj, scale="bug")
    item = _bug_evidence_item(rep)
    assert item["status"] == wc.FAIL
    detail = item.get("detail") or ""
    assert "≥3 个非占位字符" in detail, (
        "FAIL 文案未写与实现一致的 ≥3：%r" % detail)
    assert "≥6 个非占位字符" not in detail, (
        "FAIL 文案仍在写已废弃的 ≥6：%r" % detail)


# ---------------------------------------------------------------------------
# P0-5：官方模板示例值不得被 S3/S6 当作真实证据
#
# 修前实测：把 templates/plan-sections.md 原样当计划文档，只补一个
# `### Task 1:` 标题即可让 S6 全绿（independence: L0 / quality: APPROVED
# 是真实可用的示例值）；bug 规模下 S3.BUG_EVIDENCE 也直接 OK
# （`<代码逻辑 / 构建CI / ...>` 等尖括号占位不被识别为占位）。
# ---------------------------------------------------------------------------

TEMPLATE_PLAN = (Path(__file__).resolve().parent.parent
                 / "templates" / "plan-sections.md").read_text(encoding="utf-8")


def _item_by_id(rep, id_):
    hits = [i for i in rep.items if i.get("id") == id_]
    assert hits, "缺少检查项 %s（实际 ids=%s）" % (
        id_, sorted({i.get("id") for i in rep.items if i.get("id")}))
    return hits[0]


def test_template_review_section_is_not_green(proj):
    """原样照抄模板的 Review 段不得通过 S6（占位值不是证据）。"""
    build(proj, plan=TEMPLATE_PLAN, workspace=False)
    rep, _ = runp(proj, scale="medium")
    ind = _item_by_id(rep, "S6.INDEPENDENCE")
    rev = _item_by_id(rep, "S6.REVIEW")
    assert ind["status"] != wc.OK, (
        "模板中的 independence 示例值被当成真实证据：%s" % ind.get("detail"))
    assert rev["status"] != wc.OK, (
        "模板中的 spec/quality 示例值被当成审查结论：%s" % rev.get("detail"))


def test_template_bug_investigation_is_not_green(proj):
    """原样照抄模板的 Bug Investigation 占位不得通过 S3.BUG_EVIDENCE。"""
    build(proj, plan=TEMPLATE_PLAN, workspace=False)
    rep, _ = runp(proj, scale="bug")
    ev = _item_by_id(rep, "S3.BUG_EVIDENCE")
    assert ev["status"] != wc.OK, (
        "模板中的 Bug 占位值被当成真实证据：%s" % ev.get("detail"))


# ---------------------------------------------------------------------------
# P0-5 返工：证据块必须**逐 token** 判 False，不能只在整项上断言
#
# 修前 `_bug_evidence_ok` 把整块拼接后算长度：模板里
#   根因/假设块 `- 假设：<X 是根因>，因为 <Y>` 剥尖括号后剩「因为」→ 通过
#   方案块     `- 分级：🔴 / 🟠 / 🟡 / 🟢` 的 emoji 让整块通过
#   全量回归块 闭合代码围栏 ``` 被当实质内容
# 整项断言只能证明「至少有一处 FAIL」；这四块必须各自为 False。
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("token", ["根因", "假设", "方案", "全量回归"])
def test_template_bug_evidence_per_token_is_not_green(token):
    """模板原文的四个证据块必须**各自**判 False（不是整项断言）。"""
    body = wc.section_body(
        TEMPLATE_PLAN, "Bug Investigation", keep_fences=True) or ""
    blocks = wc._bug_evidence_blocks(body, token)
    assert blocks, "模板中找不到 %s 的证据块" % token
    ok = [b for b in blocks if wc._bug_evidence_ok(b, token)]
    assert not ok, (
        "%s 的模板占位块被判为证据：%r" % (token, ok[0]))


def test_emoji_only_grading_legend_is_not_evidence():
    """`🔴 / 🟠 / 🟡 / 🟢` 这类分级图例不是证据。"""
    assert wc._bug_evidence_ok("- 分级：🔴 / 🟠 / 🟡 / 🟢", "分级") is False


def test_code_fence_line_is_not_evidence():
    """块尾闭合代码围栏 ``` 不是实质内容。"""
    assert wc._bug_evidence_ok("```", "全量回归") is False


def test_short_real_evidence_with_ascii_colon_still_passes():
    """真实短证据（`根因: 缓存未命中`）仍必须通过（不得误伤）。"""
    assert wc._bug_evidence_ok("根因: 缓存未命中", "根因") is True


# ---------------------------------------------------------------------------
# P0-5 L0 返工：`## Rulings` 段里只要出现 `Ruling:` 行，就必须是真实三段
#
# 修前只在 `independence: L1` 时要求 meaningful；L0 + 模板占位 Ruling
# （`<决断 1> — <理由 1> — <若错了的代价 1>`）直接 OK。
# ---------------------------------------------------------------------------

def test_template_ruling_with_l0_fails(proj):
    """L0 + 模板 `Ruling: <决断 1> — ...` 不得通过 S6.RULINGS。"""
    plan = PLAN_FULL.replace(
        "Ruling: x — y — z",
        "Ruling: <决断 1> — <理由 1> — <若错了的代价 1>")
    build(proj, plan=plan)
    rep, _ = runp(proj, scale="medium")
    it = _item_by_id(rep, "S6.RULINGS")
    assert it["status"] == wc.FAIL, (
        "L0 下模板 Ruling 占位被判 %s：%s" % (it["status"], it.get("detail")))


def test_l0_empty_rulings_section_warns(proj):
    """L0 + `## Rulings` 段存在但零 `Ruling:` 行 → WARN（提示，不阻断）。"""
    plan = PLAN_FULL.replace("## Rulings\nRuling: x — y — z\n", "## Rulings\n")
    build(proj, plan=plan)
    rep, _ = runp(proj, scale="medium")
    it = _item_by_id(rep, "S6.RULINGS")
    assert it["status"] == wc.WARN, (it["status"], it.get("detail"))


# ---------------------------------------------------------------------------
# P0-5 第三轮返工：去尖括号后仍假绿的模板残句
#
# 实测（修前）：
#   _ruling_is_meaningful('决断 1 — 理由 1 — 若错了的代价 1') -> True
#   _bug_evidence_ok('- 假设：X 是根因，因为 Y', '假设')        -> True
# 原因：尖括号剥除只处理 `<...>` 形态；模板原文被抄成纯汉字后，每段都
# 「有内容、长度够」→ 假绿。保守扩展只收「模板词 + 数字」整段与模板残句。
# ---------------------------------------------------------------------------

def test_numbered_template_ruling_is_not_meaningful():
    """`决断 1 — 理由 1 — 若错了的代价 1` 是模板占位，不是真实 Ruling。"""
    assert wc._ruling_is_meaningful(
        "决断 1 — 理由 1 — 若错了的代价 1") is False


def test_template_hypothesis_without_angle_brackets_is_not_evidence():
    """`X 是根因，因为 Y` 去掉尖括号后仍是模板残句，不是证据。"""
    assert wc._bug_evidence_ok("- 假设：X 是根因，因为 Y", "假设") is False


def test_real_hypothesis_with_mechanism_is_evidence():
    """真实假设（含机制与数字）不得被新占位规则误伤。"""
    assert wc._bug_evidence_ok(
        "- 假设：连接池耗尽，因为 maxActive 配成 8", "假设") is True


# ---------------------------------------------------------------------------
# P0-5 第三轮返工：Ruling 分隔符过严
#
# 实测（修前）：
#   '用Redis —— 多实例共享 —— 单实例成本' -> False（中文双破折号不切）
#   '用Redis - 多实例共享 - 单实例成本'    -> False（ASCII 连字符不切）
# 但放宽成 `-` 任意切分会让 `a-b-c` 这种 slug 被误判成三段。
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "用Redis —— 多实例共享 —— 单实例成本",
    "用Redis - 多实例共享 - 单实例成本",
])
def test_ruling_accepts_double_dash_and_spaced_hyphen(text):
    """双破折号（中文）与两侧带空格的单连字符（ASCII）都必须可切分。"""
    assert wc._ruling_is_meaningful(text) is True


def test_ruling_slug_without_spaces_is_not_split():
    """无空格的 slug（`a-b-c`）不得被当成三段——保持 False。"""
    assert wc._ruling_is_meaningful("a-b-c") is False


# ---------------------------------------------------------------------------
# P0-5 第四轮回归：分隔符归一化只认「带空格」形态
#
# 实测（修前）：
#   '用Redis——多实例共享——单实例成本' -> False（中文标准排版无空格，不切）
#   '用 Redis -- 因为 -- 成本'          -> False（ASCII 双连字符不切）
#   '用Redis—因为—成本'                 -> False（中文单破折号无空格，不切）
# 上一轮先把 `——` 归一成单 `—`，但切分正则仍要求两侧有空格，归一后依旧
# 不匹配；ASCII `--` 则从未归一。正确做法是在归一化阶段就把多字符破折号
# 换成「带空格的单 em dash」，让既有切分逻辑原样生效。
# 保护项：`a-b-c` 这类无空格单个 ASCII `-` 不得归一（slug 不能被误切）。
#
# P2 遗留修复 4：下面第 2、3 条原为 `用 Redis -- 因为 -- 成本` 与
# `用Redis—因为—成本`，中间段恰是纯连接词，现按「连接词不是真实内容」
# 判 False（旧文本由 test_ruling_pure_connective_segment_is_not_meaningful
# 锁为 False）。本用例锁的是分隔符归一化，故换成真实内容，True 断言不变。
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "用Redis——多实例共享——单实例成本",   # 中文 ——，无空格
    "用 Redis -- 连接池会耗尽 -- 单实例多一层运维",   # ASCII --，带空格
    "用Redis—连接池会耗尽—单实例多一层运维",          # 中文单 —，无空格
])
def test_ruling_accepts_dash_without_surrounding_spaces(text):
    """多字符破折号与中文单破折号即使不带空格，也必须能切成三段。"""
    assert wc._ruling_is_meaningful(text) is True


def test_ruling_multi_dash_segments_still_pass():
    """四段（`a — b — c — d`）按「至少三段」继续放行——保持 True。"""
    assert wc._ruling_is_meaningful("a — b — c — d") is True


# ---------------------------------------------------------------------------
# P2 遗留修复 3：token 提前替换导致模板句漏判
#
# 修前实测：
#   _bug_evidence_ok('X 是根因，因为 Y', '根因')          -> True
#   _bug_evidence_ok('- 根因：X 是根因，因为 Y', '根因')  -> True
# 原因：`_bug_line_is_evidence` 先 `.replace(token, " ")` 再做模板占位匹配；
# token 恰为「根因」时，模板残句里的「根因」被先抹掉，
# `_BUG_TEMPLATE_PLACEHOLDER_RE` 永远匹配不上 → 假绿。
# 契约：替换 token **之前**先对原始取值做一次模板占位匹配，命中即 False；
# 替换后的既有检查原样保留。
# ---------------------------------------------------------------------------

TEMPLATE_RESIDUE_WITH_TOKEN_INSIDE = [
    ("X 是根因，因为 Y", "根因"),
    ("- 根因：X 是根因，因为 Y", "根因"),
    ("根因：X 是根因，因为 Y", "根因"),
    ("- 根因：X是根因，因为Y", "根因"),
    ("- 根因:X 是根因, 因为 Y", "根因"),
    ("### 根因\nX 是根因，因为 Y", "根因"),
]


@pytest.mark.parametrize(
    "block,token", TEMPLATE_RESIDUE_WITH_TOKEN_INSIDE,
    ids=[b.replace("\n", "\\n") for b, _ in TEMPLATE_RESIDUE_WITH_TOKEN_INSIDE])
def test_template_residue_surviving_token_replacement_is_not_evidence(block, token):
    """token 本身出现在模板残句里（token=根因）时，残句仍必须判 False。"""
    assert wc._bug_evidence_ok(block, token) is False, (
        "token=%r 的模板残句被判为证据：%r" % (token, block))


@pytest.mark.parametrize("block,token", [
    ("- 假设：连接池耗尽，因为 maxActive 配成 8", "假设"),
    ("根因: 缓存未命中", "根因"),
    ("- 根因：缓存未命中导致重复查询 3 次", "根因"),
    ("- 根因：假设成立，因为日志出现 3 次 CacheMiss", "根因"),
    ("- 根因：X 是根因的说法被日志否定，实际是 Y 超时", "根因"),
], ids=["hypothesis-mechanism", "short-ascii-colon", "cache-miss",
        "hypothesis-confirmed", "not-loose-substring"])
def test_raw_template_precheck_keeps_real_evidence(block, token):
    """原始取值预检不得误伤真实证据（保守口径：只收模板残句整句）。"""
    assert wc._bug_evidence_ok(block, token) is True, (
        "真实证据被原始取值预检误伤：%r（token=%s）" % (block, token))


# ---------------------------------------------------------------------------
# 复核项 4：模板「入口类型候选串」整串照抄被当作证据（假绿）
#
# templates/plan-sections.md:185 `- 类型：<代码逻辑 / 构建CI / 依赖环境 /
# Web UI / 远程服务器 / 工具失灵 / 性能>` 去掉尖括号后整串照抄，旧正则只认
# 编号模板与 X/Y 残句 → `类型` 证据判 True。整串 7 项候选是占位；只选
# 1~2 项（`构建CI`、`代码逻辑 / 构建CI`）仍是正常证据，不得误伤。
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("payload", [
    "类型：代码逻辑 / 构建CI / 依赖环境 / Web UI / 远程服务器 / 工具失灵 / 性能",
    "类型：代码逻辑/构建CI/依赖环境/WebUI/远程服务器/工具失灵/性能",
    "类型：代码逻辑 / 构建CI / 依赖环境 / web ui / 远程服务器 / 工具失灵 / 性能",
], ids=["spaced", "compact", "case-insensitive"])
def test_entry_type_full_candidate_list_is_not_evidence(payload):
    """整串 7 项入口类型候选（模板 `类型：<...>` 去尖括号照抄）不是证据。"""
    assert wc._bug_line_is_evidence(payload, "类型") is False, (
        "模板入口类型候选串被当成证据：%r" % payload)


@pytest.mark.parametrize("payload", [
    "类型：构建CI",
    "类型：代码逻辑 / 构建CI",
], ids=["single", "partial"])
def test_entry_type_partial_candidate_list_stays_evidence(payload):
    """只选部分候选（真实选择）仍是证据，占位修复不得误伤。"""
    assert wc._bug_line_is_evidence(payload, "类型") is True, (
        "真实入口类型选择被误伤：%r" % payload)


# ---------------------------------------------------------------------------
# P2 遗留修复 4：连接词作为 Ruling 独立段被当真实内容
#
# 修前实测：_ruling_is_meaningful('x — 因为 — y') -> True
# 原因：逐段判定只查「非空 / 非占位词 / 非编号模板占位」，纯连接词
# （因为/所以/…）整段被当成决断或理由。`_bug_line_is_evidence` 早已用
# `_BUG_CONNECTIVE_RE` 拒绝这类残渣，Ruling 侧漏了同一条规则。
# 契约：任一段是纯连接词 → False。
# 注：本修复使 test_ruling_accepts_dash_without_surrounding_spaces 里两条
# 中间段恰为「因为」的旧文本变 False，它们已改成真实内容；旧文本在本
# 用例里锁为 False。
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "x — 因为 — y",
    "用Redis — 所以 — 成本",
    "决断 — 因此 — 代价",
    "用 Redis -- 因为 -- 成本",
    "用Redis—因为—成本",
    "x — 因为。 — y",          # 带尾标点的连接词残渣同样拒绝（压紧后比对）
    "x — （所以） — y",
])
def test_ruling_pure_connective_segment_is_not_meaningful(text):
    """任一段是纯连接词（因为/所以/因此…）的 Ruling 不是真实三段。"""
    assert wc._ruling_is_meaningful(text) is False, (
        "纯连接词段被判为真实 Ruling：%r" % text)


@pytest.mark.parametrize("text", [
    "用Redis——多实例共享——单实例成本",
    "用Redis — 多实例共享 — 单实例成本",
    "用Redis — 多实例共享 — 单实例多运维成本",
    "用 Redis -- 连接池会耗尽 -- 单实例多一层运维",
    "用Redis—连接池会耗尽—单实例多一层运维",
])
def test_ruling_real_segments_still_meaningful(text):
    """真实三段内容（含带「因为」的完整句子）不受连接词规则误伤。"""
    assert wc._ruling_is_meaningful(text) is True, (
        "真实 Ruling 被连接词规则误伤：%r" % text)


@pytest.mark.parametrize("text", ["a-b-c", "a — b"])
def test_ruling_non_three_segments_still_false(text):
    """`a-b-c`（无空格 slug）与两段式保持 False。"""
    assert wc._ruling_is_meaningful(text) is False


def test_template_rulings_and_bug_evidence_stay_not_green():
    """模板原文回归：四个证据块各自 False、Ruling 无一合规；合法三段 True。"""
    body = wc.section_body(
        TEMPLATE_PLAN, "Bug Investigation", keep_fences=True) or ""
    for token in ("根因", "假设", "方案", "全量回归"):
        blocks = wc._bug_evidence_blocks(body, token)
        assert blocks, "模板中找不到 %s 的证据块" % token
        ok = [b for b in blocks if wc._bug_evidence_ok(b, token)]
        assert not ok, (
            "%s 的模板占位块被判为证据：%r" % (token, ok[0]))
    assert wc._has_meaningful_ruling(TEMPLATE_PLAN) is False
    assert wc._ruling_is_meaningful(
        "用Redis — 多实例共享 — 单实例多运维成本") is True


# ---------------------------------------------------------------------------
# P1-1 / P1-2（修复轮 3）：空值域路由行与账本身份路径比对
#
# P1-1 修前实测：templates/progress.md 的 Triage 表是
#   | 领域（category） | |
#   | 专家（name/basis） | |
# 两行**值均为空**，旧实现只查首列键存在即判「有行」→ S0.DOMAIN 假绿。
# 契约：两行**值均非空**才算有行；只补键不填值仍判 s0_domain_missing。
#
# P1-2 修前实测：账本首行 `# SDD ledger — plan: <任意路径>` 只要前缀对
# 就 OK——占位 `<计划文件路径>` 或别的计划的账本都能骗过 S4.LEDGER_ID。
# 契约：给了 --plan 时账本身份行路径必须与计划一致（repo-relative 或
# absolute 两种拼写都认），不一致即 FAIL ledger_identity_mismatch。
# ---------------------------------------------------------------------------

_PROGRESS_TEMPLATE = (Path(__file__).resolve().parent.parent
                      / "templates" / "progress.md").read_text(encoding="utf-8")


def test_p1_1_triage_empty_value_rows_are_not_domain_rows():
    """P1-1：模板的「键在值空」两行不得被判为域路由行（修前 True → 假绿）。"""
    assert wc._triage_has_domain_rows(_PROGRESS_TEMPLATE) is False, (
        "P1-1：模板 Triage 表 `| 领域（category） | |` + `| 专家（name/basis） | |` "
        "值均为空，不得判为有域路由行（修前只查首列键 → 假绿）")


def test_p1_1_triage_filled_rows_are_domain_rows():
    """P1-1 正向：两行值都填了 → True（不得误伤真实账本）。"""
    text = ("# SDD ledger — plan: docs/superpowers/plans/p.md\n\n"
            "## Triage\n\n| 项 | 值 |\n|---|---|\n"
            "| 领域（category） | backend-architecture |\n"
            "| 专家（name/basis） | 软件架构师（semantic） |\n")
    assert wc._triage_has_domain_rows(text) is True, (
        "P1-1：两行值齐备的真实账本被判为缺行（假红）")


def test_p1_1_triage_template_ledger_fails_s0_domain(proj):
    """P1-1 端到端：照抄模板的空值 Triage 表 → S0.DOMAIN FAIL（修前 OK 假绿）。"""
    build(proj)
    _safe_write(proj, LEDGER_REL,
                LEDGER_HEAD
                + "## Triage\n\n| 项 | 值 |\n|---|---|\n"
                + "| 任务名 | x |\n"
                + "| 领域（category） | |\n"
                + "| 专家（name/basis） | |\n\n"
                + DISPATCHES
                + "independence: L0\nTask 1: complete (abc123)\n")
    rep, _ = runp(proj)
    item = _item_by_id(rep, "S0.DOMAIN")
    assert item["status"] == wc.FAIL, (
        "P1-1：空值域路由行被 S0.DOMAIN 判为 %s（应为 FAIL / s0_domain_missing）；"
        "detail=%s" % (item["status"], item.get("detail")))
    assert item.get("reason") == "s0_domain_missing"


def test_p1_2_ledger_identity_placeholder_path_fails(proj):
    """P1-2：账本身份行是占位路径、--plan 指向真实计划 → S4.LEDGER_ID FAIL。

    修前实测：只校验 `# SDD ledger — plan:` 前缀，占位 `<计划文件路径>`
    与真实计划路径不一致也判 OK（假绿）。
    """
    build(proj)
    _safe_write(proj, LEDGER_REL,
                "# SDD ledger — plan: <计划文件路径>\n\n"
                + DISPATCHES
                + "independence: L0\nTask 1: complete (abc123)\n")
    rep, _ = runp(proj)
    item = _item_by_id(rep, "S4.LEDGER_ID")
    assert item["status"] == wc.FAIL, (
        "P1-2：占位身份行被 S4.LEDGER_ID 判为 %s（应 FAIL）；detail=%s"
        % (item["status"], item.get("detail")))
    assert item.get("reason") == "malformed:ledger_identity_mismatch", (
        "P1-2：reason 应为 malformed:ledger_identity_mismatch，实际 %r"
        % item.get("reason"))


def test_p1_2_ledger_identity_other_plan_path_fails(proj):
    """P1-2：账本身份行指向别的计划（old.md）→ FAIL（不得只比前缀）。"""
    build(proj)
    _safe_write(proj, LEDGER_REL,
                "# SDD ledger — plan: docs/superpowers/plans/old.md\n\n"
                + DISPATCHES
                + "independence: L0\nTask 1: complete (abc123)\n")
    rep, _ = runp(proj)
    item = _item_by_id(rep, "S4.LEDGER_ID")
    assert item["status"] == wc.FAIL, (
        "P1-2：别的计划路径被 S4.LEDGER_ID 判为 %s（应 FAIL）；detail=%s"
        % (item["status"], item.get("detail")))
    assert item.get("reason") == "malformed:ledger_identity_mismatch"


def test_p1_2_ledger_identity_matching_plan_is_ok(proj):
    """P1-2 正向：账本身份行与 --plan 一致 → S4.LEDGER_ID OK（不得误伤）。"""
    build(proj)
    rep, _ = runp(proj)
    item = _item_by_id(rep, "S4.LEDGER_ID")
    assert item["status"] == wc.OK, (
        "P1-2：身份行与计划一致的账本被判为 %s（应 OK）；detail=%s"
        % (item["status"], item.get("detail")))


# ===========================================================================
# P1-8 —— S5 产物数量须 ≥ tasks.md 已完成任务数（中等严格度）
#
# 修前实测：Task 1 有 brief/report、Task 2 没有（已完成 2 项但只有 1 份产物）
# 仍判 OK——「至少一份」语义让 S5.BRIEF/S5.REPORT 形同虚设。
# 裁定：need = max(done_count, 1)，不强制任务号一一对应（避免命名歧义误伤）。
# ===========================================================================

WS_REL = ".superpowers/sdd/p"


def test_p1_8_brief_report_fewer_than_done_fails(proj):
    """P1-8：已完成 2 项但只有 1 份 brief + 1 份 report → 两者均 FAIL（need=2）。"""
    build(proj, tasks="- [x] a\n- [x] b\n")  # 默认 workspace 仅 1 brief + 1 report
    rep, _ = runp(proj)
    brief = _item_by_id(rep, "S5.BRIEF")
    report = _item_by_id(rep, "S5.REPORT")
    assert brief["status"] == wc.FAIL, (
        "P1-8：brief 1 份 < 已完成 2 项应 FAIL，实际 %s（detail=%s）"
        % (brief["status"], brief.get("detail")))
    assert brief.get("reason") == "missing:brief"
    assert report["status"] == wc.FAIL, (
        "P1-8：report 1 份 < 已完成 2 项应 FAIL，实际 %s（detail=%s）"
        % (report["status"], report.get("detail")))
    assert report.get("reason") == "missing:report"


def test_p1_8_brief_report_match_done_is_ok(proj):
    """P1-8 正向：已完成 2 项 + 2 份 brief + 2 份 report → 均 OK（不得误伤）。"""
    build(proj, tasks="- [x] a\n- [x] b\n")
    _safe_write(proj, WS_REL + "/task-2-brief.md", "brief2\n")
    _safe_write(proj, WS_REL + "/task-2-report.md", "report2\n")
    rep, _ = runp(proj)
    assert _item_by_id(rep, "S5.BRIEF")["status"] == wc.OK, (
        "P1-8：brief 2 份 = 已完成 2 项应 OK，实际 %s"
        % _item_by_id(rep, "S5.BRIEF")["status"])
    assert _item_by_id(rep, "S5.REPORT")["status"] == wc.OK, (
        "P1-8：report 2 份 = 已完成 2 项应 OK，实际 %s"
        % _item_by_id(rep, "S5.REPORT")["status"])


def test_p1_8_zero_done_one_brief_is_ok(proj):
    """P1-8 边界：已完成 0 项 + 1 份 brief → OK（保持「至少一份」语义，need=1）。"""
    build(proj, tasks="- [ ] a\n")  # 默认 workspace 1 brief + 1 report，done=0
    rep, _ = runp(proj)
    assert _item_by_id(rep, "S5.BRIEF")["status"] == wc.OK, (
        "P1-8：已完成 0 项时 1 份 brief 应 OK（至少一份），实际 %s"
        % _item_by_id(rep, "S5.BRIEF")["status"])



# ---------------------------------------------------------------------------
# P1-3：S8.PARKED 只查 PARKED 任务行，排除模板说明文字
# ---------------------------------------------------------------------------

def test_p1_3_template_parked_text_not_fail(proj):
    """P1-3：账本含模板说明文字（"PARKED 尤其不能省"）→ S8.PARKED 不误判。"""
    build(proj)
    _safe_write(proj, LEDGER_REL,
                LEDGER_HEAD + "independence: L0\n"
                "Task 1: complete (abc123)\n"
                "> 七态完整枚举。**PARKED 尤其不能省**：它表示「已知问题但本轮不修」。\n")
    rep, _ = runp(proj)
    item = _item_by_id(rep, "S8.PARKED")
    assert item["status"] == wc.OK, (
        "P1-3：模板说明文字被误判为 PARKED 残留；status=%s detail=%s"
        % (item["status"], item.get("detail")))


def test_p1_3_real_parked_task_line_fails(proj):
    """P1-3：账本含真实 PARKED 任务行 → S8.PARKED 仍 FAIL。"""
    build(proj)
    _safe_write(proj, LEDGER_REL,
                LEDGER_HEAD + "independence: L0\n"
                "Task 1: complete (abc123)\n"
                "- [ ] PARKED 任务\n")
    rep, _ = runp(proj)
    item = _item_by_id(rep, "S8.PARKED")
    assert item["status"] == wc.FAIL, (
        "P1-3：真实 PARKED 任务行未被判 FAIL；status=%s detail=%s"
        % (item["status"], item.get("detail")))


def test_parked_tasks_table_status_column_fails(proj):
    """PARKED 修复：Tasks 表 Status 单元格为 PARKED → S8.PARKED 必须 FAIL。

    修前实测：`| 2 | 修复超时 | implementer | 张三 | 1 | PARKED | - |`
    含 8 个 `|`，被 `line.count("|") < 2` 整行排除，归档被放行（违反 W8）。
    """
    build(proj)
    _safe_write(proj, LEDGER_REL,
                LEDGER_HEAD + "independence: L0\n"
                "Task 1: complete (abc123)\n"
                "| 2 | 修复超时 | implementer | 张三 | 1 | PARKED | - |\n")
    rep, _ = runp(proj)
    item = _item_by_id(rep, "S8.PARKED")
    assert item["status"] == wc.FAIL, (
        "Tasks 表 Status=PARKED 未被判 FAIL；status=%s detail=%s"
        % (item["status"], item.get("detail")))


def test_parked_overall_status_value_fails(proj):
    """PARKED 修复：Overall Status 段落的 PARKED 值行 → S8.PARKED 必须 FAIL。"""
    build(proj)
    _safe_write(proj, LEDGER_REL,
                LEDGER_HEAD + "## Overall Status\nPARKED\n\n"
                "independence: L0\nTask 1: complete (abc123)\n")
    rep, _ = runp(proj)
    item = _item_by_id(rep, "S8.PARKED")
    assert item["status"] == wc.FAIL, (
        "Overall Status=PARKED 未被判 FAIL；status=%s detail=%s"
        % (item["status"], item.get("detail")))


def test_parked_template_enumeration_not_fail(proj):
    """PARKED 修复回归：模板七态枚举行（含 6 个 `|`）→ 不误判。"""
    build(proj)
    _safe_write(proj, LEDGER_REL,
                LEDGER_HEAD
                + "<PENDING | IN_PROGRESS | REVIEW | NEEDS_FIX | BLOCKED | "
                  "DONE | PARKED>\n\n"
                  "independence: L0\nTask 1: complete (abc123)\n")
    rep, _ = runp(proj)
    item = _item_by_id(rep, "S8.PARKED")
    assert item["status"] == wc.OK, (
        "模板枚举行被误判为 PARKED 残留；status=%s detail=%s"
        % (item["status"], item.get("detail")))


# ---------------------------------------------------------------------------
# self_check：畸形 component_registry.internal 不抛 IndexError
# ---------------------------------------------------------------------------

def test_self_check_malformed_internal_no_indexerror():
    """self_check：internal 单段路径 → errors 含"畸形"，不抛异常。"""
    import copy
    wf = copy.deepcopy(wc.load_workflow())
    # 取第一个有 internal 的组件改为单段
    reg = wf["component_registry"]
    target = None
    for comp, entry in reg.items():
        if isinstance(entry, dict) and entry.get("internal"):
            target = comp
            break
    assert target is not None
    reg[target]["internal"] = "x"
    errors = wc.self_check(wf)
    assert any("畸形" in e for e in errors), (
        "self_check 未报告畸形 internal；errors=%s" % errors)


# ===========================================================================
# I. P0-C —— 工作流适用域**不得**由自述豁免（2026-12-08 复核发现）
#
# 修前实测（A/B，真实文件）：
#   A 组 正常 medium 项目              → rc=1，13 条 FAIL
#   B 组 账本加一行「工作流适配：否」  → rc=0，10 个阶段全部 SKIP
#   C 组 --workflow-domain legal-compliance → rc=0，同样全 SKIP
#
# 病灶：`non_workflow` 的判据是**被检查者自己写的字**（账本文本）或调用方
# 自报的参数。门禁把「是否适用」的决定权交给了被检查方——与设计文档已承认
# 的「--scale 是调用方自报」同构，且路径更短（连参数都不用传）。
#
# 新契约：适用性只由**分类结果**（账本 Triage 的领域值）推导；参数降级为
# 核对声明，与分类冲突即 FAIL；缺分类不豁免（交 S0.DOMAIN 判）。
# ===========================================================================

TRIAGE_WORKFLOW = (
    "## Triage\n"
    "| 项 | 值 |\n"
    "|---|---|\n"
    "| 领域（category） | backend-architecture |\n"
    "| 专家（name/basis） | 软件架构师（semantic） |\n\n")


def _ledger_with_triage(triage):
    return (LEDGER_HEAD + triage + DISPATCHES +
            "independence: L0\nTask 1: complete (abc123)\n")


def _skips(rep):
    return [i for i in rep.items if i["status"] == wc.SKIP]


def _fails(rep):
    return [i for i in rep.items if i["status"] == wc.FAIL]


def test_workflow_domain_self_declaration_cannot_skip_gates(proj):
    """账本写「工作流适配：否」不得触发全阶段 SKIP（修前的 P0 后门）。

    修前实测：加这一行后 rc 从 1 变 0，十个阶段全部 SKIP——一行字换掉整套门禁。
    """
    build(proj, ledger=_ledger_with_triage(TRIAGE_WORKFLOW) + "工作流适配：否\n")
    rep, _ = runp(proj)
    assert rep.has_fail(), (
        "「工作流适配：否」仍被当作豁免依据——P0-C 后门未堵；实际 SKIP=%d"
        % len(_skips(rep)))


def test_workflow_domain_arg_overrides_classification_is_fail(proj):
    """--workflow-domain 与账本分类冲突 → FAIL（参数不得覆盖分类结果）。"""
    build(proj, ledger=_ledger_with_triage(TRIAGE_WORKFLOW))
    rep, _ = wc.run(change="demo", plan=PLAN_REL, scale="medium",
                    root=str(proj), workflow_domain="legal-compliance")
    hit = [i for i in rep.items if i["id"] == "S0.WORKFLOW_DOMAIN_MISMATCH"]
    assert hit, "参数覆盖分类未被拦截；checks=%s" % [i["check"] for i in rep.items]
    assert hit[0]["status"] == wc.FAIL, hit[0]
    assert hit[0]["reason"] == "malformed:workflow_domain_mismatch", hit[0]


def test_non_workflow_classification_still_skips(proj):
    """真实非工作流域（分类 ∉ applies_to）仍须正常 SKIP（不得改成一律不放行）。"""
    triage = TRIAGE_WORKFLOW.replace("backend-architecture", "legal-compliance")
    build(proj, ledger=_ledger_with_triage(triage))
    rep, _ = runp(proj)
    dom_skips = [i for i in _skips(rep) if i["reason"] == "inapplicable:workflow_domain"]
    assert len(dom_skips) == 9, (
        "非工作流域应九阶段全 SKIP，实际 %d 条：%s"
        % (len(dom_skips), [i["id"] for i in dom_skips]))
    assert not rep.has_fail(), (
        "非工作流域不该有 FAIL；实际：%s"
        % [(i["id"], i["reason"]) for i in _fails(rep)])


def test_missing_triage_classification_does_not_exempt(proj):
    """缺 Triage 分类 → 不豁免（交给 S0.DOMAIN 判），不得默认全 SKIP。"""
    build(proj, ledger=LEDGER_HEAD + DISPATCHES +
          "independence: L0\nTask 1: complete (abc123)\n")
    rep, _ = runp(proj)
    dom_skips = [i for i in _skips(rep) if i["reason"] == "inapplicable:workflow_domain"]
    assert not dom_skips, (
        "缺分类时不得产出 workflow_domain SKIP（等于默认豁免）；实际 %d 条"
        % len(dom_skips))
    assert rep.has_fail(), "缺分类应由 S0.DOMAIN 判 FAIL"


def test_workflow_domain_arg_consistent_is_not_mismatch(proj):
    """参数与分类一致时不得误报 mismatch（合法用法不能被误伤）。"""
    triage = TRIAGE_WORKFLOW.replace("backend-architecture", "legal-compliance")
    build(proj, ledger=_ledger_with_triage(triage))
    rep, _ = wc.run(change="demo", plan=PLAN_REL, scale="medium",
                    root=str(proj), workflow_domain="legal-compliance")
    assert not [i for i in rep.items if i["id"] == "S0.WORKFLOW_DOMAIN_MISMATCH"], \
        "一致时误报了 mismatch"
    assert not rep.has_fail(), (
        "一致的非工作流域不该有 FAIL；实际：%s"
        % [(i["id"], i["reason"]) for i in _fails(rep)])


def test_triage_domain_value_parsing():
    """_triage_domain_value 只读 Triage 段内的领域格，且不把空值当值。"""
    assert wc._triage_domain_value(TRIAGE_WORKFLOW) == "backend-architecture"
    assert wc._triage_domain_value("## Triage\n| 领域（category） |  |\n") is None
    assert wc._triage_domain_value("## Other\n| 领域（category） | x |\n") is None
    assert wc._triage_domain_value("") is None
    assert wc._triage_domain_value(None) is None


def test_unknown_domain_value_does_not_exempt(proj):
    """账本写非法领域值（非 categories.json key）→ FAIL，且不得触发 SKIP。

    修前同类风险：判据若只做 `value not in applies_to`，写一个不存在的 slug
    就能拿到「非工作流域」豁免——垃圾值同样是自述豁免。
    """
    triage = TRIAGE_WORKFLOW.replace("backend-architecture", "no-such-domain-xyz")
    build(proj, ledger=_ledger_with_triage(triage))
    rep, _ = runp(proj)
    bad = [i for i in rep.items if i["id"] == "S0.WORKFLOW_DOMAIN_UNKNOWN"]
    assert bad, "非法领域值未被拦截；checks=%s" % [i["check"] for i in rep.items]
    assert bad[0]["status"] == wc.FAIL, bad[0]
    assert bad[0]["reason"] == "malformed:unknown_domain", bad[0]
    assert not [i for i in _skips(rep)
                if i["reason"] == "inapplicable:workflow_domain"], \
        "非法领域值不得触发 workflow_domain SKIP（等于自述豁免）"


def test_workflow_domain_arg_without_classification_is_unverifiable(proj):
    """传了 --workflow-domain 但账本无分类 → FAIL（无法核验的声明不放行）。"""
    build(proj, ledger=LEDGER_HEAD + DISPATCHES +
          "independence: L0\nTask 1: complete (abc123)\n")
    rep, _ = wc.run(change="demo", plan=PLAN_REL, scale="medium",
                    root=str(proj), workflow_domain="legal-compliance")
    hit = [i for i in rep.items if i["id"] == "S0.WORKFLOW_DOMAIN_MISMATCH"]
    assert hit, "无分类时的参数声明未被拦截"
    assert hit[0]["status"] == wc.FAIL, hit[0]
    assert hit[0]["reason"] == "unverifiable:workflow_domain_unverified", hit[0]


def test_workflow_domain_arg_alone_cannot_skip(proj):
    """只有 --workflow-domain、账本无分类时，不得全阶段 SKIP。"""
    build(proj, ledger=LEDGER_HEAD + DISPATCHES +
          "independence: L0\nTask 1: complete (abc123)\n")
    rep, _ = wc.run(change="demo", plan=PLAN_REL, scale="medium",
                    root=str(proj), workflow_domain="legal-compliance")
    assert not [i for i in rep.items
                if i["reason"] == "inapplicable:workflow_domain"], \
        "参数单独触发了全阶段 SKIP——P0-C 后门仍在"


def test_resolve_category_key_accepts_real_world_forms():
    """账本领域值接受 slug / 中文名 / 带注释 slug 三种真实写法。"""
    entries = wc._category_entries()
    assert entries, "categories.json 应可读"
    key = "backend-architecture"
    cn = entries[key]["name"]
    assert wc._resolve_category_key(key) == key
    assert wc._resolve_category_key(cn) == key
    assert wc._resolve_category_key("%s（语义覆写）" % key) == key
    assert wc._resolve_category_key("no-such-domain-xyz") is None
    assert wc._resolve_category_key("") is None
    assert wc._resolve_category_key(None) is None
