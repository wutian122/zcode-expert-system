# -*- coding: utf-8 -*-
"""T-4.1~T-4.7 工作流适配回归测试（TDD 红态）。

先写失败测试，再写实现。覆盖验收点：
  - workflow_domains.applies_to 6 域存在性 + 成员合法性（T-4.1）
  - workflow_check self_check 对 workflow_domains 的键/成员校验（T-4.1）
  - build_dispatch_plan.workflow_applicable 字段（T-4.2）
  - triage 输出「工作流适配：是/否」（T-4.2）
  - 非工作流域 stages/trim 置空、p3_evidence.required=False、无 plan_id、
    不写 dispatch.json 锚点、不派 reviewer（T-4.3）
  - 工作流域 stages/trim 不变（T-4.3）
  - 工作流检查函数 workflow_applicable_for，主控覆写优先（T-4.4）
  - workflow_check 工作流适用域：判定只由账本 Triage 分类推导；参数仅核对，
    与分类冲突/无分类均 FAIL；非法 slug rc=2（T-4.5 / P0-C 修复）
  - openspec_engine 非工作流域 change 产物报 skipped（T-4.5）
  - conflict_rulings W11/W12 条文存在性（T-4.6）
  - hook/SKILL/AGENTS 只读不降级 general-purpose 文案（T-4.7）
  - plan note 含不降级 general-purpose 声明（T-4.7）
"""

import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _PROJECT_ROOT)

import zcode_dev_workflow as wf  # noqa: E402
from scripts import workflow_check as wc  # noqa: E402

WORKFLOW_PATH = os.path.join(_PROJECT_ROOT, "config", "workflow.json")
CATEGORIES_PATH = os.path.join(_PROJECT_ROOT, "config", "categories.json")
# 2026-12-08：`lambda: set()` 不再表示「缺失」（缺失由 _load_installed_domains
# 自己兜底为全集）；显式全装用这个常量。
CATEGORY_KEYS = set(json.load(open(CATEGORIES_PATH, encoding="utf-8")).keys())
SKILL_PATH = Path(_PROJECT_ROOT) / "SKILL.md"
AGENTS_PATH = Path(_PROJECT_ROOT) / "AGENTS.md"
HOOK_PATH = Path(_PROJECT_ROOT) / "hooks" / "prepend-global-rules-reminder.mjs"

WORKFLOW_DOMAINS = [
    "frontend-client", "backend-architecture", "data-testing",
    "engineering-quality", "design-creative", "game-dev",
]

# 实测稳定 winner 的任务（用于 T-4.2/T-4.3 集成断言）
WINNER_TASKS = {
    "frontend-client": "用 React 写一个登录表单组件",
    "backend-architecture": "设计微服务 API 网关与鉴权方案",
    "data-testing": "编写 API 自动化测试脚本",
    "engineering-quality": "执行代码审查并列出问题清单",
    "design-creative": "设计品牌视觉识别系统与配色规范",
    "game-dev": "用 Unity 开发一个多人在线游戏",
}
NON_WORKFLOW_TASKS = {
    "data-database": "优化 PostgreSQL 慢查询与索引",
    "devops-operations": "配置 Kubernetes 滚动发布流水线",
    "marketing-growth": "撰写季度营销方案与社媒排期",
    "legal-compliance": "审查劳动合同的法律风险",
}


def _load_json(path):
    with io.open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _load_categories_keys():
    return set(_load_json(CATEGORIES_PATH).keys())


def _run_triage_json(task):
    """真运行 CLI triage --json，返回解析后的 dict。"""
    proc = subprocess.run(
        [sys.executable, os.path.join(_PROJECT_ROOT, "zcode_dev_workflow.py"),
         "triage", task, "--json"],
        cwd=_PROJECT_ROOT, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60,
    )
    assert proc.returncode == 0, "triage rc!=0: %s" % proc.stderr
    return json.loads(proc.stdout)


def _run_triage_text(task):
    proc = subprocess.run(
        [sys.executable, os.path.join(_PROJECT_ROOT, "zcode_dev_workflow.py"),
         "triage", task],
        cwd=_PROJECT_ROOT, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60,
    )
    assert proc.returncode == 0, "triage rc!=0: %s" % proc.stderr
    return proc.stdout


# ---------------------------------------------------------------------------
# T-4.1：config/workflow.json workflow_domains.applies_to
# ---------------------------------------------------------------------------

def test_workflow_domains_block_exists():
    wfj = _load_json(WORKFLOW_PATH)
    assert "workflow_domains" in wfj, "workflow.json 顶层缺 workflow_domains 块"
    wd = wfj["workflow_domains"]
    assert "applies_to" in wd, "workflow_domains 缺 applies_to"


def test_workflow_domains_applies_to_is_six_domains():
    wfj = _load_json(WORKFLOW_PATH)
    applies = wfj["workflow_domains"]["applies_to"]
    assert isinstance(applies, list) and len(applies) == 6, applies
    assert set(applies) == set(WORKFLOW_DOMAINS), applies


def test_workflow_domains_members_are_category_keys():
    """applies_to 成员必须是 categories.json 的 key（与 self_check 口径一致）。"""
    wfj = _load_json(WORKFLOW_PATH)
    applies = wfj["workflow_domains"]["applies_to"]
    keys = _load_categories_keys()
    bad = [m for m in applies if m not in keys]
    assert not bad, "applies_to 含非 categories.json key 的成员：%r" % bad


def test_workflow_domains_default_when_registry_missing_is_all():
    """P1-3：default_when_registry_missing 必须是规格字面 "all"（字符串）。"""
    wfj = _load_json(WORKFLOW_PATH)
    wd = wfj["workflow_domains"]
    assert wd.get("default_when_registry_missing") == "all", \
        "default_when_registry_missing 应为字符串 \"all\"：%r" % (
            wd.get("default_when_registry_missing"),)


def test_workflow_domains_cross_domain_rule_is_best_category_then_override():
    """P1-3：cross_domain_rule 必须是规格字面 "best_category_then_override"。"""
    wfj = _load_json(WORKFLOW_PATH)
    wd = wfj["workflow_domains"]
    assert wd.get("cross_domain_rule") == "best_category_then_override", \
        "cross_domain_rule 应为 \"best_category_then_override\"：%r" % (
            wd.get("cross_domain_rule"),)


def test_workflow_applicable_for_ignores_two_spec_fields(monkeypatch):
    """P1-3：workflow_applicable_for 只读 applies_to，不读 default_when_registry_missing
    / cross_domain_rule（改这两个字段不影响判定，行为不变）。"""
    monkeypatch.setattr(wf, "_load_installed_domains", lambda: set(CATEGORY_KEYS))
    assert wf.workflow_applicable_for("frontend-client") is True
    assert wf.workflow_applicable_for("data-database") is False
    orig = wf.load_workflow()

    def _patched():
        wf = dict(orig)
        wd = dict(wf.get("workflow_domains") or {})
        wd["default_when_registry_missing"] = "SOMETHING_ELSE"
        wd["cross_domain_rule"] = "WHATEVER"
        wf["workflow_domains"] = wd
        return wf

    monkeypatch.setattr(wf, "load_workflow", _patched)
    assert wf.workflow_applicable_for("frontend-client") is True
    assert wf.workflow_applicable_for("data-database") is False


def test_self_check_passes_on_shipped_config():
    """随包配置必须自检通过（含新增 workflow_domains 校验）。"""
    wfj = _load_json(WORKFLOW_PATH)
    errors = wc.self_check(wfj)
    assert errors == [], "配置漂移：%s" % errors


def test_self_check_cli_returns_zero():
    assert wc.main(["--self-check"]) == 0


def test_self_check_detects_missing_workflow_domains():
    wfj = _load_json(WORKFLOW_PATH)
    del wfj["workflow_domains"]
    errors = wc.self_check(wfj)
    assert any("workflow_domains" in e for e in errors), errors


def test_self_check_detects_invalid_applies_to_member():
    wfj = _load_json(WORKFLOW_PATH)
    wfj["workflow_domains"]["applies_to"] = ["frontend-client", "no-such-domain"]
    errors = wc.self_check(wfj)
    assert any("applies_to" in e and "no-such-domain" in e for e in errors), errors


# ---------------------------------------------------------------------------
# T-4.2：build_dispatch_plan.workflow_applicable + triage 输出
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("domain,task", list(WINNER_TASKS.items()))
def test_workflow_applicable_true_for_workflow_domain(domain, task, monkeypatch):
    """6 域任务：注册表缺失=全量兼容，workflow_applicable 应为 True。"""
    monkeypatch.setattr(wf, "_load_installed_domains", lambda: set(CATEGORY_KEYS))
    plan = wf.build_dispatch_plan(task)
    # 前提：分类 winner 确实落在该领域
    assert (plan.get("domain") or {}).get("category") == domain, \
        "用例前提失效：%s 实际分到 %s" % (task, (plan.get("domain") or {}).get("category"))
    assert plan.get("workflow_applicable") is True, plan.get("workflow_applicable")


@pytest.mark.parametrize("domain,task", list(NON_WORKFLOW_TASKS.items()))
def test_workflow_applicable_false_for_non_workflow_domain(domain, task, monkeypatch):
    """非 6 域任务：即使注册表全量，workflow_applicable 必须 False（applies_to 只 6 域）。"""
    monkeypatch.setattr(wf, "_load_installed_domains", lambda: set(_load_categories_keys()))
    plan = wf.build_dispatch_plan(task)
    assert (plan.get("domain") or {}).get("category") == domain, \
        "用例前提失效：%s 实际分到 %s" % (task, (plan.get("domain") or {}).get("category"))
    assert plan.get("workflow_applicable") is False, plan.get("workflow_applicable")


def test_workflow_applicable_false_when_domain_not_installed(monkeypatch):
    """该 6 域未安装 → workflow_applicable 为 False。"""
    # 只装 backend-architecture，查 frontend-client 任务应为 False
    monkeypatch.setattr(wf, "_load_installed_domains",
                        lambda: {"backend-architecture"})
    task = WINNER_TASKS["frontend-client"]
    plan = wf.build_dispatch_plan(task)
    assert plan.get("workflow_applicable") is False, plan.get("workflow_applicable")


def test_workflow_applicable_for_function_default_all_installed(monkeypatch):
    """workflow_applicable_for：注册表缺失（传入 None）→ 6 域 True、非 6 域 False。"""
    monkeypatch.setattr(wf, "_load_installed_domains", lambda: set(CATEGORY_KEYS))
    assert wf.workflow_applicable_for("frontend-client") is True
    assert wf.workflow_applicable_for("data-database") is False


def test_workflow_applicable_for_function_installed_override(monkeypatch):
    """workflow_applicable_for：显式 installed 集合，主控覆写以该集合重算。"""
    monkeypatch.setattr(wf, "_load_installed_domains", lambda: set(CATEGORY_KEYS))
    installed = {"backend-architecture"}
    assert wf.workflow_applicable_for("frontend-client", installed=installed) is False
    assert wf.workflow_applicable_for("backend-architecture", installed=installed) is True
    assert wf.workflow_applicable_for("data-database", installed=installed) is False


def test_triage_text_contains_workflow_applicability():
    """triage 文本输出在「领域专家」行后追加「工作流适配：是/否」。"""
    out = _run_triage_text(WINNER_TASKS["frontend-client"])
    assert "工作流适配：是" in out, out
    out2 = _run_triage_text(NON_WORKFLOW_TASKS["data-database"])
    assert "工作流适配：否" in out2, out2


def test_triage_json_contains_workflow_applicable():
    """triage --json 的 res 中含 workflow_applicable 字段。"""
    res = _run_triage_json(WINNER_TASKS["game-dev"])
    assert res.get("workflow_applicable") is True, res
    res2 = _run_triage_json(NON_WORKFLOW_TASKS["legal-compliance"])
    assert res2.get("workflow_applicable") is False, res2


# ---------------------------------------------------------------------------
# T-4.3：非工作流域行为
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("domain,task", list(NON_WORKFLOW_TASKS.items()))
def test_non_workflow_domain_stages_trim_empty(domain, task, monkeypatch):
    monkeypatch.setattr(wf, "_load_installed_domains", lambda: set(CATEGORY_KEYS))
    plan = wf.build_dispatch_plan(task)
    assert plan.get("workflow_applicable") is False
    assert plan.get("stages") == [], plan.get("stages")
    assert plan.get("trim") == {}, plan.get("trim")
    pe = plan.get("p3_evidence") or {}
    assert pe.get("required") is False, pe


@pytest.mark.parametrize("domain,task", list(NON_WORKFLOW_TASKS.items()))
def test_non_workflow_domain_no_plan_id(domain, task, monkeypatch):
    monkeypatch.setattr(wf, "_load_installed_domains", lambda: set(CATEGORY_KEYS))
    plan = wf.build_dispatch_plan(task)
    ledger = plan.get("ledger") or {}
    assert ledger.get("plan_id") is None, ledger
    assert "无账本锚点" in (ledger.get("note") or ""), ledger


@pytest.mark.parametrize("domain,task", list(NON_WORKFLOW_TASKS.items()))
def test_non_workflow_domain_no_dispatch_json(domain, task, tmp_path, monkeypatch):
    """非工作流域不写 dispatch.json 锚点（绕过 .git 探测，写到 tmp）。"""
    monkeypatch.setattr(wf, "_load_installed_domains", lambda: set(CATEGORY_KEYS))
    monkeypatch.setattr(wf, "find_project_root", lambda p=None: str(tmp_path))
    plan = wf.build_dispatch_plan(task, root=str(tmp_path))
    dispatch_dir = tmp_path / ".superpowers" / "sdd"
    assert not dispatch_dir.exists(), \
        "非工作流域不应落盘 dispatch.json，但存在：%s" % dispatch_dir


@pytest.mark.parametrize("domain,task", list(NON_WORKFLOW_TASKS.items()))
def test_non_workflow_domain_no_reviewer(domain, task, monkeypatch):
    """非工作流域非只读：dispatches 不含 reviewer 行。"""
    monkeypatch.setattr(wf, "_load_installed_domains", lambda: set(CATEGORY_KEYS))
    plan = wf.build_dispatch_plan(task)
    reviewer_rows = [d for d in plan.get("dispatches", []) if d.get("role") == "reviewer"]
    assert not reviewer_rows, reviewer_rows
    assert "reviewer_independence" not in plan, plan.get("reviewer_independence")


def test_workflow_domain_stages_trim_unchanged():
    """工作流域：stages 非空、trim 非空（与 trim_matrix 一致）。"""
    task = WINNER_TASKS["frontend-client"]
    plan = wf.build_dispatch_plan(task)
    assert plan.get("workflow_applicable") is True
    assert isinstance(plan.get("stages"), list) and len(plan["stages"]) > 0
    assert isinstance(plan.get("trim"), dict) and len(plan["trim"]) > 0
    # trim 与 trim_matrix 一致
    wfj = _load_json(WORKFLOW_PATH)
    scale_key = (plan.get("scale") or {}).get("scale")
    expected = wfj["trim_matrix"].get(scale_key, {})
    assert plan["trim"] == expected, (plan["trim"], expected)


def test_non_workflow_domain_readonly_still_analyst():
    """非工作域 readonly 任务：仍走 analyst 白名单主门（保留项）。"""
    task = "分析一下 PostgreSQL 慢查询日志，找出耗时最高的语句"  # 可能落 data-database（非 6 域）
    plan = wf.build_dispatch_plan(task)
    domain_cat = (plan.get("domain") or {}).get("category")
    # 语义精判可能把这条分到非 6 域；若分到 6 域则跳过此断言的 readonly 分支
    if domain_cat in WORKFLOW_DOMAINS:
        pytest.skip("该任务被分到工作流域，改用非 6 域任务复查")
    assert plan.get("workflow_applicable") is False
    analyst_rows = [d for d in plan.get("dispatches", []) if d.get("role") == "analyst"]
    assert analyst_rows, "非工作域 readonly 应仍派 analyst：%s" % plan.get("dispatches")


def test_non_workflow_domain_note_no_degrade_general_purpose():
    """非工作域 plan note 含「不得因不进九阶段而降级 general-purpose」。"""
    task = NON_WORKFLOW_TASKS["data-database"]  # medium 规模，非只读
    plan = wf.build_dispatch_plan(task)
    assert plan.get("workflow_applicable") is False
    note = plan.get("note") or ""
    assert "不得因不进九阶段而降级 general-purpose" in note, note
    assert "非工作流域" in note, note


# ---------------------------------------------------------------------------
# T-4.4：跨域最优类 + 主控覆写（语义精判 hook 文案）
# ---------------------------------------------------------------------------

def test_workflow_applicable_by_winner_cross_domain():
    """跨域任务按 winner（最高 confidence 类）判 workflow_applicable。"""
    # 含多个领域词的任务，winner 决定适用性；此处断言函数按 category 判
    assert wf.workflow_applicable_for("data-database") is False
    assert wf.workflow_applicable_for("engineering-quality") is True


def test_semantic_recheck_note_mentions_override():
    """语义精判动作文案须写明主控可按改判后 category 重算 workflow_applicable。"""
    task = WINNER_TASKS["backend-architecture"]
    plan = wf.build_dispatch_plan(task)
    sr = plan.get("semantic_recheck") or {}
    note = ""
    for d in plan.get("dispatches", []):
        if d.get("action") == "semantic_recheck":
            note = d.get("note", "")
            break
    if sr.get("required"):
        assert "workflow_applicable" in note or "覆写" in note or "改判" in note, note


# ---------------------------------------------------------------------------
# T-4.5：workflow_check --workflow-domain + openspec_engine
# ---------------------------------------------------------------------------

def _tmp_project_with_change(tmp_path, slug="wf-change", workflow_applicable=None):
    """在 tmp_path 下建一个最小 openspec change 目录，返回 change 目录。"""
    cdir = tmp_path / "openspec" / "changes" / slug
    cdir.mkdir(parents=True)
    lines = ["schema: spec-driven", "name: %s" % slug, "status: pending", "created: 2026-12-02"]
    if workflow_applicable is not None:
        lines.append("workflowApplicable: %s" % ("true" if workflow_applicable else "false"))
    (cdir / ".openspec.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cdir


def _tmp_project_with_ledger(tmp_path, domain, slug="wf-change"):
    """在 tmp_path 下建 change 目录 + 含 Triage 分类的账本（P0-C 新契约）。

    适用性判定只认账本 Triage 的领域值，所以「非工作流域」的测试必须先有
    一份带分类结论的账本——这正是修复的意图：没有分类就不豁免。
    """
    _tmp_project_with_change(tmp_path, slug=slug)
    ledger_dir = tmp_path / ".superpowers" / "sdd" / "p"
    ledger_dir.mkdir(parents=True)
    (ledger_dir / "progress.md").write_text(
        "# SDD ledger — plan: p\n\n"
        "## Triage\n"
        "| 项 | 值 |\n"
        "|---|---|\n"
        "| 领域（category） | %s |\n"
        "| 专家（name/basis） | 某专家（semantic） |\n" % domain,
        encoding="utf-8")


def test_workflow_check_workflow_domain_non_workflow_skip(tmp_path):
    """账本分类非 6 域（参数与分类一致）：所有阶段 SKIP，rc=0。

    P0-C 修复后的契约变更：修复前 `--workflow-domain data-database` 单独就能
    rc=0 全 SKIP（自述豁免）；现在必须账本 Triage 的分类结果同为非 6 域。
    """
    _tmp_project_with_ledger(tmp_path, "data-database")
    _last_report.clear()
    rc = wc.main(["--workflow-domain", "data-database",
                  "--change", "wf-change", "--root", str(tmp_path)])
    assert rc == 0, "rc=%r (%s)" % (rc, type(rc).__name__)
    items = [i for i in last_report_items() if i["status"] == "SKIP"]
    assert items, "应有 SKIP 项"
    for i in items:
        assert i["reason"].startswith("inapplicable:"), i


def test_workflow_check_workflow_domain_arg_alone_is_fail(tmp_path):
    """P0-C：没有账本分类时，--workflow-domain 单独不得豁免（旧后门）。"""
    _tmp_project_with_change(tmp_path)
    _last_report.clear()
    rc = wc.main(["--workflow-domain", "data-database",
                  "--change", "wf-change", "--root", str(tmp_path)])
    assert rc == 1, "参数单独触发了豁免；rc=%r" % rc
    fails = [i for i in last_report_items() if i["status"] == "FAIL"]
    assert any(i["reason"] == "unverifiable:workflow_domain_unverified"
               for i in fails), [i["reason"] for i in fails]


def test_workflow_check_workflow_domain_invalid_slug(tmp_path):
    """非法 slug → rc=2（参数错误）。"""
    rc = wc.main(["--workflow-domain", "no-such-domain"])
    assert rc == 2, "rc=%d（期望参数错误 2）" % rc


def test_workflow_check_workflow_domain_workflow_domain_normal(tmp_path):
    """账本分类为 6 域 + 参数一致：正常执行阶段检查，不因域而 SKIP。"""
    _tmp_project_with_ledger(tmp_path, "frontend-client")
    _last_report.clear()
    rc = wc.main(["--workflow-domain", "frontend-client",
                  "--change", "wf-change", "--root", str(tmp_path)])
    # 6 域：不全部 SKIP（阶段检查照常，可能因缺产物 FAIL/WARN，但不因域 SKIP）
    skip_reasons = [i["reason"] for i in last_report_items()
                    if i["status"] == "SKIP" and "workflow_domain" in (i["reason"] or "")]
    assert not skip_reasons, "6 域不应因 workflow_domain 被 SKIP：%s" % skip_reasons


def test_openspec_status_non_workflow_skipped(tmp_path):
    """openspec status：非工作流域 change 的 S2/S8 产物报 skipped: 非工作流域。"""
    cdir = _tmp_project_with_change(tmp_path, workflow_applicable=False)
    # 手动跑 status：subprocess 更真实
    proc = subprocess.run(
        [sys.executable, os.path.join(_PROJECT_ROOT, "scripts", "openspec_engine.py"),
         "--root", str(tmp_path), "status", "--change", "wf-change"],
        cwd=str(tmp_path), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data.get("workflowApplicable") is False, data
    for product in ("proposal", "design", "tasks", "specs"):
        assert data["products"][product] == "skipped: 非工作流域", (product, data["products"][product])


def test_openspec_validate_change_non_workflow_not_required(tmp_path):
    """openspec validate：非工作流域 change 不强制 S2 产物，valid=True。"""
    cdir = _tmp_project_with_change(tmp_path, workflow_applicable=False)
    proc = subprocess.run(
        [sys.executable, os.path.join(_PROJECT_ROOT, "scripts", "openspec_engine.py"),
         "--root", str(tmp_path), "validate", "--change", "wf-change"],
        cwd=str(tmp_path), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data.get("valid") is True, data
    assert data.get("workflowApplicable") is False, data


# ---------------------------------------------------------------------------
# T-4.6：conflict_rulings W11/W12
# ---------------------------------------------------------------------------

def test_conflict_rulings_w11_w12_exist():
    wfj = _load_json(WORKFLOW_PATH)
    rulings = wfj.get("conflict_rulings") or {}
    assert "W11" in rulings, "缺 W11 条文"
    assert "W12" in rulings, "缺 W12 条文"
    w11 = rulings["W11"]
    w12 = rulings["W12"]
    for kw in ("applies_to", "6 个领域", "不产账本锚点", "不强制审查独立性",
               "主控语义精判可覆写", "混合领域"):
        assert kw in w11, "W11 缺关键词 %r：%s" % (kw, w11)
    for kw in ("domain_not_installed", "低置信兜底", "hard" if False else "硬",
               "安装对应领域", "注册表缺失视为全量安装"):
        assert kw in w12, "W12 缺关键词 %r：%s" % (kw, w12)


# ---------------------------------------------------------------------------
# T-4.7：readonly 不降级 general-purpose 文案（hook / SKILL.md / AGENTS.md）
# ---------------------------------------------------------------------------

def test_hook_readonly_no_degrade_general_purpose():
    ctx = HOOK_PATH.read_text(encoding="utf-8")
    assert "不得降级 general-purpose" in ctx, "hook 缺只读不降级 general-purpose 文案"
    assert "fail-closed" in ctx, "hook 缺 fail-closed 表述"
    # 不得破坏既有锚点
    assert "【专家体系路由】" in ctx
    assert "不得跳过域路由" in ctx


def test_skill_md_readonly_no_degrade_general_purpose():
    ctx = SKILL_PATH.read_text(encoding="utf-8")
    assert "不得降级 general-purpose" in ctx, "SKILL.md 缺只读不降级 general-purpose 文案"


def test_agents_md_readonly_no_degrade_general_purpose():
    ctx = AGENTS_PATH.read_text(encoding="utf-8")
    assert "不得降级 general-purpose" in ctx or "不得降级" in ctx, \
        "AGENTS.md 缺只读不降级 general-purpose 文案"


def test_hook_no_hardcoded_domain_names_outside_comments():
    """与 test_hooks.py 口径一致：非注释行不得出现领域名字面量。"""
    keys = _load_categories_keys()
    for line in HOOK_PATH.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("//") or stripped.startswith("*") or not stripped:
            continue
        for k in keys:
            assert k not in stripped, "hook 非注释行含领域名 %r：%s" % (k, line)


# ---- 测试辅助：让 self_check 断言能读到上一次 main 运行的报告项 ----------

import scripts.workflow_check as _wc_mod  # noqa: E402

_last_report = []


def last_report_items():
    return list(_last_report)


# 钩住 Report 以便断言 SKIP 项（wc.main 内部构造 Report，需在此处补偿）
_orig_add = _wc_mod.Report.add


def _patched_add(self, gate, check, status, detail="", id=None, reason=None):
    _last_report.append({"gate": gate, "check": check, "status": status,
                         "detail": detail, "id": id, "reason": reason})
    return _orig_add(self, gate, check, status, detail, id, reason)


_wc_mod.Report.add = _patched_add


def test_empty_registry_means_none_installed_not_missing(monkeypatch):
    """空注册表 = 「一个都没装」，不得被当作「注册表缺失→全量」。

    修前 `not installed or category in installed` 把空集与缺失混为一谈：
    `domains: []` 会让 workflow_applicable_for 放行全部 6 适配域，而域路由
    侧把同一份注册表当作「全部未装」并阻断所有专家——两条链路语义相反。
    """
    monkeypatch.setattr(wf, "_load_installed_domains", lambda: set())
    assert wf.workflow_applicable_for("frontend-client") is False, \
        "空注册表不得放行任何领域"
    assert wf.workflow_applicable_for("backend-architecture") is False


def test_load_installed_domains_reads_real_registry(tmp_path, monkeypatch):
    """`_load_installed_domains` 必须真能读到注册表，而不是静默兜底全集。

    修前本模块只把 BASE_DIR 插入 sys.path，而 installed_domains 在 scripts/ 下
    → 永远 ImportError → 静默兜底为全集 32：「按领域安装」对工作流适用域判定
    完全失效（装 1 个域与装 32 个域行为相同）。

    本用例**不替被测代码插 sys.path**（上一版自己插了 SCRIPTS_DIR，等于替它
    做了该做的事，回退修复后仍通过），只重定向 HOME 并写一份真实注册表，
    端到端断言行为：回退 SCRIPTS_DIR 修复后 installed 会变回 32，本用例即红。
    """
    home = tmp_path / "home"
    reg_dir = home / ".zcode" / "expert-system"
    reg_dir.mkdir(parents=True)
    (reg_dir / "installed-domains.json").write_text(
        json.dumps({"version": "3.4.3", "host": "zcode",
                    "domains": ["frontend-client"]}), encoding="utf-8")
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(home))
    monkeypatch.setenv("HOMEDRIVE", home.drive or "C:")
    monkeypatch.setenv("HOMEPATH", str(home)[len(home.drive):])
    # 安装器/域路由侧写入后会失效缓存；这里显式失效，避免读到上一个用例的值
    monkeypatch.setattr(wf, "_load_installed_domains", wf.__dict__["_load_installed_domains"])
    try:
        import installed_domains as _idm
        _idm.invalidate_installed_domains()
    except Exception:
        pass
    installed = wf._load_installed_domains()
    assert installed == {"frontend-client"}, (
        "未读到真实注册表（得到 %d 个域，疑似 ImportError 兜底为全集）" % len(installed))
    assert wf.workflow_applicable_for("frontend-client") is True
    assert wf.workflow_applicable_for("backend-architecture") is False

