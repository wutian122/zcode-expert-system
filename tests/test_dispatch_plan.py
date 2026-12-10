# -*- coding: utf-8 -*-
"""派发计划层回归测试

对应 2026-11-16 审计发现 #10：
  `_pick_reviewer` 三个分支全部返回 "L0"，`independence` 恒为 L0（含
  implementer_type=None 的降级情形），主控照抄进账本后
  `workflow_check.py` 的 L2 拦截永不触发，审查独立性降级形同无标记。

运行：
    python -m pytest tests/test_dispatch_plan.py -v
"""

import glob
import io
import json
import os
import shutil
import sys
import time

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _PROJECT_ROOT)

import zcode_dev_workflow as wf  # noqa: E402


def _expert_names():
    """config/experts.json 的真实专家名集合。

    每次断言都读文件实核，不硬编码专家名——专家清单变更时测试自动跟随。
    """
    path = os.path.join(_PROJECT_ROOT, "config", "experts.json")
    with io.open(path, "r", encoding="utf-8") as f:
        return set(e["name"] for e in json.load(f)["experts"])


def _valid_subagent_types():
    """子代理派发名的合法集合（中文裸名 + Claude Code 限定名）。

    ZCode 环境：中文裸名（如「后端架构师」）
    Claude Code 环境：插件名:中文名（如「zcode-expert-system:后端架构师」）
    """
    names = _expert_names()
    return names | {f"zcode-expert-system:{n}" for n in names}


def _retry_remove(path, attempts=20, is_dir=False):
    """带核验的重试删除（T4 CONCERNS 遗留加固，复制自 test_domain_routing_mandatory.py）。

    为什么复制而不是跨测试文件 import：测试模块必须可独立运行，跨模块
    引用会耦合 pytest 收集顺序并破坏单文件执行——本仓已有 _safe_write
    在两个 workflow_check 测试文件中各自成文的先例，沿用同款做法。
    为什么必须重试：Windows 上刚写完的文件可能被 AV/索引器短暂锁定，
    rmtree/os.remove 会偶发失败——差集式清理漏网一次即永久残留
    （Task 4 实测根因，预算 ~2s：20×100ms）。
    """
    for _ in range(attempts):
        if is_dir:
            shutil.rmtree(path, ignore_errors=True)
        else:
            try:
                os.remove(path)
            except OSError:
                pass
        if not os.path.exists(path):
            return
        time.sleep(0.1)


def plan_for(task, **kw):
    r = wf.classify_scale(task, kw.get("files"))
    return wf.build_dispatch_plan(task, scale=r, files=kw.get("files"))


# ---------------------------------------------------------------------------
# I-02/I-03：低置信度误选专家必须阻断派发；高置信度 heuristic 标注依据
# ---------------------------------------------------------------------------


def test_low_confidence_heuristic_blocks_implementer_dispatch():
    """I-02：分类置信度低于阈值时，不得按词元兜底选出的专家直接派发。

    「实现一个支付回调的幂等性」词元退化后落 hr（conf 远低于 0.5），
    选中的「招聘专家」与任务语义无关。语义精判未完成 + 低置信度
    → 分类本身不可靠，必须阻断 implementer 派发，仅留 semantic_recheck
    动作与 blocking，让主控澄清领域。
    """
    task = "实现一个支付回调的幂等性"
    plan = plan_for(task)
    # 确认这是低置信度 + heuristic 的场景（前提自检，避免用例随词表变化空转）
    domain = plan.get("domain", {})
    assert domain.get("confidence", 1.0) < 0.5, \
        f"用例前提失效：该任务置信度应低于 0.5，实际 {domain.get('confidence')}"
    assert domain.get("selection_basis") == "heuristic", \
        f"用例前提失效：selection_basis 应为 heuristic，实际 {domain.get('selection_basis')}"
    # 修复后：不得有 implementer 派发
    impl_roles = [d for d in plan["dispatches"] if d["role"] == "implementer"]
    assert not impl_roles, "低置信度 + heuristic 不得派发 implementer（分类不可靠）"
    # 应保留 semantic_recheck 动作 + blocking
    actions = [d.get("action") for d in plan["dispatches"]]
    assert "semantic_recheck" in actions, "应保留 semantic_recheck 动作"
    assert plan.get("blocking"), "低置信度误派必须设 blocking"


def test_high_confidence_heuristic_keeps_recheck_but_dispatches():
    """I-03：分类置信度高但 selection_basis=heuristic 时，保留派发但标注依据。

    分类可靠（conf≥0.5），只是专家挑选是词元计数。此时保留 implementer
    派发（分类正确），但 semantic_recheck 动作与 blocking 必须存在，
    提醒主控复核 top_candidates 的 score_detail。
    """
    # 选一个高置信度、heuristic 的典型任务：域路由确定但专家词元计数。
    # 2026-12-10（X5）：原「修复用户登录接口的鉴权 bug」的专家匹配是单词面
    # 命中（name=0/desc=1），已被低置信闸门阻断；本用例改用专家证据充分的
    # 任务，保留「高置信+heuristic 不阻断」的契约，「单词面命中阻断」由
    # test_claude_agents_export.py::test_login_task_plan_is_blocked 覆盖。
    task = "用 Unity 开发一个多人在线游戏"
    plan = plan_for(task)
    domain = plan.get("domain", {})
    assert domain.get("confidence", 0.0) >= 0.5, \
        f"用例前提失效：该任务置信度应 ≥0.5，实际 {domain.get('confidence')}"
    impl_roles = [d for d in plan["dispatches"] if d["role"] == "implementer"]
    assert impl_roles, "高置信度分类下应保留 implementer 派发"
    actions = [d.get("action") for d in plan["dispatches"]]
    assert "semantic_recheck" in actions, "heuristic 选择必须保留 semantic_recheck 提醒"


# ---------------------------------------------------------------------------
# #10 独立性必须由实际情况推导
# ---------------------------------------------------------------------------

def test_independence_derived_from_actual_pairing():
    """独立性级别必须反映真实配对，不能恒为 L0。

    场景：实施者与审查者由 `_pick_reviewer` 决定，只要两者不是同一专家，
    且审查者是独立派发，才是 L0。
    """
    # 2026-12-10（X5）：登录任务的专家匹配是单词面命中，会被阻断；改用
    # 专家证据充分的 game-dev 任务（本用例只测独立性字段，与任务文本无关）。
    plan = plan_for("用 Unity 开发一个多人在线游戏", files=6)
    rv = [d for d in plan["dispatches"] if d["role"] == "reviewer"][0]
    assert "independence" in rv, "reviewer 派发缺 independence 字段"
    assert rv["independence"] in ("L0", "L1", "L2"), (
        "独立性级别非法：%s" % rv["independence"]
    )


def test_reviewer_type_differs_from_implementer():
    """审查者类型不得与实施者相同（I1 硬约束）。

    注意：只读任务不产生派发（正确行为），所以此处只用实施类任务。

    B2（v3.2.8，D7=(a)）契约变更：weak_single（只命中单个 2 字关键词）必须
    阻断派发，不再产生 implementer。原用例第三个任务「训练一个 LoRA 微调模型」
    曾因只命中「微调」一个 2 字关键词 → weak_single=True 被阻断；2026-12-01
    起 `ai-llm` 已开白名单（强词「微调」+ 语境共现），该任务会解除硬阻断
    （conf 仍封顶 0.5 且强制语义精判，B2 初衷不变）。

    T-4.3（工作流适配）契约变更：非工作流域（非 6 适配域）不派 reviewer。
    本用例改用 6 域写任务（backend-architecture / frontend-client / game-dev），
    以覆盖 I1 约束而不依赖非工作流域的派发行为。
    """
    for task in ("编写 API 自动化测试脚本",
                 "设计品牌视觉识别系统与配色规范",
                 "用 Unity 开发一个多人在线游戏"):
        plan = plan_for(task, files=6)
        impl = [d for d in plan["dispatches"] if d["role"] == "implementer"]
        rv = [d for d in plan["dispatches"] if d["role"] == "reviewer"]
        assert impl, "「%s」应产生实施者派发" % task
        assert rv, "「%s」应产生审查者派发" % task
        assert rv[0]["subagent_type"] != impl[0]["subagent_type"], (
            "「%s」实施者与审查者都是 %s，违反 I1" % (task, impl[0]["subagent_type"])
        )


def test_no_implementer_means_lower_independence():
    """域路由未产出实施者（按 D8 走 blocking，不派兜底代理）时，独立性不得标 L0。

    理由：没有领域实施者时，「独立审查」的语义已经弱化，必须显式标记，
    让主控在账本里留下痕迹，而不是照抄 L0 掩盖问题。
    """
    assert hasattr(wf, "_pick_reviewer"), "缺少 _pick_reviewer"
    _rv, level, _reason = wf._pick_reviewer(None)
    assert level != "L0", "实施者缺失时独立性不得为 L0，实际 %s" % level


def test_independence_returns_reason():
    """独立性必须带理由，便于主控在账本里记录。"""
    out = wf._pick_reviewer("后端架构师")
    assert len(out) == 3, "_pick_reviewer 应返回 (reviewer, level, reason)"
    _rv, level, reason = out
    assert reason, "独立性缺理由说明"
    assert level in ("L0", "L1", "L2")


# ---------------------------------------------------------------------------
# 派发计划结构契约
# ---------------------------------------------------------------------------

def test_plan_has_serial_implementation():
    """无 Worktree ⇒ 实施必须串行（W1 守恒）。"""
    plan = plan_for("实现用户登录接口", files=6)
    assert plan["parallel"]["implementation"] == "serial"
    assert "Worktree" in plan["parallel"]["reason"] or "worktree" in plan["parallel"]["reason"]


def test_readonly_plan_dispatches_analyst():
    """只读任务必须完成域路由并派发 analyst（W10 双轴强制，D3）。

    旧断言「只读任务不分派、派发恒空」随 enforce-domain-routing 变更反转：
    readonly 也必须先走域轴路由，并按领域结论派发 role=analyst。
    subagent_type 必须是 config/experts.json 里的真实专家名（读文件实核，
    不硬编码——A2 裁决口径）。
    """
    sdd_root = os.path.join(_PROJECT_ROOT, ".superpowers", "sdd")
    before = set(glob.glob(os.path.join(sdd_root, "dispatch-*")))
    try:
        # M-1（修复轮 1）：plan_for 移入 try——生成派发计划（含 dispatch.json
        # 落盘）期间任何异常都走 finally 的 glob 差集兜底清理，不残留 dispatch-*
        plan = plan_for("分析一下这个模块的架构")
        analysts = [d for d in plan["dispatches"] if d.get("role") == "analyst"]
        assert analysts, (
            "只读任务应派发 role=analyst（旧契约「只读不分派」已按 W10 反转；"
            "实际 dispatches roles=%s）" % [d.get("role") for d in plan["dispatches"]]
        )
        sub = analysts[0].get("subagent_type")
        assert sub in _valid_subagent_types(), (
            "analyst.subagent_type=%r 不是 config/experts.json 中的真实专家名" % sub
        )
    finally:
        # Task 2 落地后 readonly analyst 派发会落盘 dispatch.json（裁决 2）：
        # 按 glob 差集自清，测试不残留 dispatch-*（sdd_root 在 try 前定义一次；
        # T4 CONCERNS 加固：改用 _retry_remove 堵 Windows 首扫锁竞态）
        for d in set(glob.glob(os.path.join(sdd_root, "dispatch-*"))) - before:
            _retry_remove(d, is_dir=True)


def test_role_contract_prefix_has_priority_clause():
    """角色契约前缀必须含「流程契约优先」声明（W6）。"""
    for role in ("implementer", "reviewer", "investigator"):
        prefix = wf._role_contract_prefix(role)
        assert "流程契约优先" in prefix, "%s 契约缺优先级声明" % role


def test_implementer_prefix_forbids_subagent():
    """实施者契约必须禁止派子代理。"""
    prefix = wf._role_contract_prefix("implementer")
    # ③ 审查移交顺手修：原断言两个操作数相同（"禁止派子代理" in prefix or
    # "禁止派子代理" in prefix），属笔误——改为容忍两种等价措辞
    assert "禁止派子代理" in prefix or "不得派子代理" in prefix


def test_reviewer_prefix_has_do_not_trust():
    """审查者契约必须声明不采信自评。"""
    prefix = wf._role_contract_prefix("reviewer")
    assert "不采信" in prefix or "待验证主张" in prefix


# ---------------------------------------------------------------------------
# P1-3（修复轮 2）：blocking 与 dispatches 契约必须一致
#
# 修前实测：`build_dispatch_plan('随便一段没有信号的话')` → blocking=True，
# 但 dispatches 仍含 implementer(general-purpose) 与 reviewer(代码审查员)。
# 主控只读 dispatches 就会照派——blocking 写了却不管用，等于没有阻断。
# 新契约：blocking 为真时 dispatches 只能残留 orchestrator 的澄清指令
# （semantic_recheck / clarify_domain），不得含 implementer / reviewer。
# ---------------------------------------------------------------------------

def _blocked_roles(plan):
    return [d.get("role") for d in (plan.get("dispatches") or [])
            if d.get("role") in ("implementer", "reviewer")]


@pytest.mark.parametrize("task,files", [
    ("随便一段没有信号的话", None),
    ("随便一段没有信号的话", 3),
])
def test_blocking_plan_has_no_implementer_or_reviewer(tmp_path, task, files):
    """blocking=True 时不得派发 implementer/reviewer（唯一权威是 blocking）。"""
    plan = wf.build_dispatch_plan(task, files=files, root=str(tmp_path))
    assert plan.get("blocking"), "用例前提失效：该输入应置 blocking"
    assert _blocked_roles(plan) == [], (
        "blocking=True 却仍派发了角色：%r（主控会照派）"
        % [(d.get("role"), d.get("subagent_type"))
           for d in plan["dispatches"]])


def test_blocking_plan_keeps_orchestrator_instruction(tmp_path):
    """阻断不等于空计划：必须留一条 orchestrator 澄清指令给主控。"""
    plan = wf.build_dispatch_plan("随便一段没有信号的话", root=str(tmp_path))
    assert plan.get("blocking")
    orch = [d for d in plan["dispatches"] if d.get("role") == "orchestrator"]
    assert orch, "blocking 计划必须保留 orchestrator 澄清指令，实际 %r" % (
        plan["dispatches"],)
    assert any(d.get("action") for d in orch), (
        "orchestrator 指令必须带 action（semantic_recheck/clarify_domain）")


def test_non_blocking_plan_keeps_three_roles(tmp_path):
    """blocking=False 的正常输入仍必须含 orchestrator + implementer + reviewer。"""
    # 2026-12-10（X5）：原「给登录接口加缓存」的专家匹配可能单词面命中；
    # 改用专家证据充分的任务（本用例只测三角色齐备）。
    plan = wf.build_dispatch_plan("用 Unity 开发一个多人在线游戏", files=1,
                                  root=str(tmp_path))
    assert not plan.get("blocking"), (
        "正常输入不得置 blocking：%r" % (plan.get("blocking"),))
    roles = {d.get("role") for d in plan["dispatches"]}
    assert {"orchestrator", "implementer", "reviewer"} <= roles, (
        "正常计划缺角色：实际 %r" % (sorted(roles),))


# ---------------------------------------------------------------------------
# 修复轮 3 / P2-3：低置信判据必须单一出处（_domain_low_confidence）
#
# 修前实测：`build_dispatch_plan` 两处（readonly 分支 / 非只读分支）各写一份
# `weak_single or (semantic_selection_required and conf < LOW_CONFIDENCE_THRESHOLD)`，
# 与 `zcode_expert_system.is_low_confidence` 构成第三份判据。三份判据迟早漂移：
# 改一处不改另一处，blocking 与 clarify_options 的结论互相矛盾。
# ---------------------------------------------------------------------------

import inspect  # noqa: E402

import zcode_expert_system as zes  # noqa: E402


def test_build_dispatch_plan_has_no_inline_threshold_comparison():
    """plan 层不得再内联阈值比较——只允许调用唯一辅助函数。"""
    src = inspect.getsource(wf.build_dispatch_plan)
    assert "< LOW_CONFIDENCE_THRESHOLD" not in src, (
        "build_dispatch_plan 仍有内联阈值比较（判据第三份）：\n%s" % src)
    assert "_domain_low_confidence(" in src, (
        "build_dispatch_plan 未复用唯一判据 _domain_low_confidence")


def test_dispatch_plan_consults_is_low_confidence_nonreadonly(monkeypatch, tmp_path):
    """非只读路径：唯一判据必须委托 is_low_confidence（否则 conf=0.5 漏判）。"""
    monkeypatch.setattr(zes, "is_low_confidence", lambda c, d=None: True)
    plan = wf.build_dispatch_plan("实现用户登录接口", root=str(tmp_path))
    assert plan.get("blocking"), (
        "is_low_confidence 返回 True 仍放行：blocking=%r" % (plan.get("blocking"),))
    actions = [d.get("action") for d in plan["dispatches"]]
    assert "blocked_low_confidence" in actions, (
        "非只读路径未按唯一判据置 blocked_low_confidence：%r" % (actions,))


def test_dispatch_plan_consults_is_low_confidence_readonly(monkeypatch, tmp_path):
    """只读路径同口径：低置信度不得按词元兜底派 analyst。"""
    monkeypatch.setattr(zes, "is_low_confidence", lambda c, d=None: True)
    plan = wf.build_dispatch_plan("分析一下这个模块的架构", root=str(tmp_path))
    assert plan.get("blocking"), (
        "只读路径未按唯一判据置 blocking：%r" % (plan.get("blocking"),))
    actions = [d.get("action") for d in plan["dispatches"]]
    assert "blocked_low_confidence" in actions, (
        "只读路径未置 blocked_low_confidence：%r" % (actions,))


@pytest.fixture(autouse=True)
def _no_dispatch_leak():
    """每个用例前后清掉本轮新增的 `.superpowers/sdd/dispatch-*`（2026-12-08）。

    文件里已有的 `_cleanup_new_dispatch_dirs` 只覆盖了**部分**用例——实测整文件
    跑完仍各残留 12 个目录（违反「测试只碰 tmp」，且污染人工排查）。
    这里做用例级兜底：用例开始前记快照，结束后按差集清理，不依赖各用例自觉。
    """
    sdd = os.path.join(_PROJECT_ROOT, ".superpowers", "sdd")
    before = set(glob.glob(os.path.join(sdd, "dispatch-*")))
    yield
    for d in set(glob.glob(os.path.join(sdd, "dispatch-*"))) - before:
        for _ in range(20):
            shutil.rmtree(d, ignore_errors=True)
            if not os.path.isdir(d):
                break
            time.sleep(0.1)
    # 若 sdd 里只剩引擎自己写的 .gitignore（锚点写入时产生），一并收掉，
    # 保持工作树干净——它不携带任何测试信息。
    try:
        sup = os.path.dirname(sdd)
        leftover = os.listdir(sdd) if os.path.isdir(sdd) else []
        if all(x == ".gitignore" for x in leftover):
            for x in leftover:
                os.remove(os.path.join(sdd, x))
        if os.path.isdir(sdd) and not os.listdir(sdd):
            os.rmdir(sdd)
        if os.path.isdir(sup) and not os.listdir(sup):
            os.rmdir(sup)
    except OSError:
        pass
