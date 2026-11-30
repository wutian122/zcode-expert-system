# -*- coding: utf-8 -*-
"""P1-1 疑问通道越权 + P2-2 低置信判据单一出处（修复轮 2）

**P1-1 要抓的破坏**（修前实测）：
  `_is_question_only` 的 QUESTION_MARKERS 含裸「吗/？」，判定只要求
  「命中标记 且 无写信号」——于是只要句中带「吗/？」就拿到 readonly
  （＝跳过 S1-S8 全部门禁的最大特权）：
    「能顺手把超时时间调成 30 秒吗」→ readonly_by_question
    「把它删了行不行？」            → readonly_by_question
    「要不要先把开关关掉？」        → readonly_by_question
  这三句都是**祈使句披了问号**，不是求理解。

新契约：readonly_by_question 只保留解释型疑问——必须命中解释型标记，
且不含祈使标记（把/帮我/给我/替我/麻烦/能不能帮我/要不要/行不行/可不可以），
且无写信号（「<写动词>+方式/流程/…」这类名词性对象不算写信号）。
仅「吗/？」不构成只读依据。

**P2-2**：`is_low_confidence` 定义后零调用，路由告警分支内联了同一判据
（`confidence < LOW_CONFIDENCE_THRESHOLD or weak_single`）——两份判据必然漂移。
本文件锁住「告警分支必须走 is_low_confidence」。

运行：
    python -m pytest tests/test_review_round2_fixes.py -v
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import zcode_dev_workflow as wf  # noqa: E402
import zcode_expert_system as zes  # noqa: E402


# ---------------------------------------------------------------------------
# P1-1：祈使疑问（披着问号的指令）不得判 readonly
# ---------------------------------------------------------------------------

IMPERATIVE_QUESTIONS = [
    ("能顺手把超时时间调成 30 秒吗", "「把…调成」是祈使，不是求理解"),
    ("把它删了行不行？", "「把…删了」+「行不行」是祈使"),
    ("要不要先把开关关掉？", "「要不要」+「把…关掉」是祈使"),
]


@pytest.mark.parametrize("text,why", IMPERATIVE_QUESTIONS,
                         ids=[t for t, _ in IMPERATIVE_QUESTIONS])
def test_imperative_question_is_not_readonly(text, why):
    """祈使疑问必须落 light（保守方向），不得授予「跳过 S1-S8」特权。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "light", (
        "「%s」被判 %s（%s）；readonly 只能由显式只读语境或解释型疑问授予；"
        "reasons=%s" % (text, r["scale"], why, r.get("reasons")))


@pytest.mark.parametrize("text,why", IMPERATIVE_QUESTIONS,
                         ids=[t for t, _ in IMPERATIVE_QUESTIONS])
def test_imperative_question_never_uses_question_channel(text, why):
    """fallback 必须可审计：不得是 readonly_by_question。"""
    r = wf.classify_scale(text)
    assert r.get("fallback") != "readonly_by_question", (
        "「%s」仍走了疑问只读通道（%s）；fallback=%r"
        % (text, why, r.get("fallback")))


def test_question_mark_alone_is_not_readonly_evidence():
    """仅「吗/？」不构成只读依据（新契约第 2 条）。"""
    r = wf.classify_scale("这段逻辑有影响？")
    assert r["scale"] != "readonly", (
        "仅带问号的句子被判只读：reasons=%s，fallback=%r"
        % (r.get("reasons"), r.get("fallback")))


# ---------------------------------------------------------------------------
# P1-1：解释型疑问必须保住 readonly
# ---------------------------------------------------------------------------

EXPLAIN_QUESTIONS = [
    "这个接口是什么",
    "有哪些部署方式",
    "怎么处理这个报错",
    "这两种方案有什么区别",
]


@pytest.mark.parametrize("text", EXPLAIN_QUESTIONS)
def test_explain_question_stays_readonly(text):
    """解释型疑问（求理解）必须仍判 readonly。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "「%s」被判 %s（应 readonly）；reasons=%s"
        % (text, r["scale"], r.get("reasons")))


def test_help_look_still_readonly():
    """「能帮我看看这个吗」仍走 READONLY_CONTEXT（看看），不受祈使标记影响。"""
    r = wf.classify_scale("能帮我看看这个吗")
    assert r["scale"] == "readonly", (
        "显式只读语境（看看）被祈使标记劫持：reasons=%s" % r.get("reasons"))
    assert r.get("fallback") == "readonly_by_context", (
        "该句应走 READONLY_CONTEXT 通道，实际 fallback=%r" % r.get("fallback"))


def test_question_channel_requires_explain_marker():
    """疑问通道的准入标记必须是解释型的（不含裸「吗/？」）。"""
    markers = wf.QUESTION_MARKERS
    assert "吗" not in markers, "裸「吗」不得作为只读依据"
    assert "？" not in markers and "?" not in markers, (
        "裸问号不得作为只读依据")
    assert not wf._is_question_only("这样行吗？"), (
        "「这样行吗？」不含解释型标记，不得走疑问只读通道")


def test_open_config_reason_is_neutral():
    """「怎么打开这个配置」= 疑问 + 写信号共现 → light（保守方向）。

    判定不改（写表收了「打开」），但 reasons 不得谎称「命中写动作」已经
    确认了改动意图——这句话只是在问怎么打开。
    """
    r = wf.classify_scale("怎么打开这个配置")
    assert r["scale"] == "light", "该句应保守判 light，实际 %s" % r["scale"]
    joined = " ".join(r.get("reasons") or [])
    assert "命中写动作" not in joined, (
        "reasons 用「命中写动作」误导（实际是疑问句里的动作宾语）：%s" % joined)
    assert "疑问" in joined, (
        "该句的 fallback 理由须点明「疑问表达」这层语义，实际 reasons=%s" % joined)


# ---------------------------------------------------------------------------
# P2-2：路由告警必须复用 is_low_confidence（单一份判据）
# ---------------------------------------------------------------------------

def test_routing_warning_uses_is_low_confidence(monkeypatch):
    """告警分支必须调用 is_low_confidence，而不是内联同一判据。

    修前实测：is_low_confidence 定义后零调用（死代码），告警分支内联
    `confidence < LOW_CONFIDENCE_THRESHOLD or weak_single`——两份判据
    迟早漂移（改一处不改另一处，告警与阻断结论互相矛盾）。
    """
    calls = []

    def fake(confidence, detail=None):
        calls.append((confidence, detail))
        return True

    monkeypatch.setattr(zes, "is_low_confidence", fake)
    res = zes.zcode_expert_system("实现用户登录接口", persist=False)

    assert calls, (
        "路由告警分支未调用 is_low_confidence——判据仍在两处各写一份；"
        "routing_warning=%r" % res.get("routing_warning"))
    assert calls[0][0] == res["confidence"], (
        "调用实参应为本次置信度，实际 %r" % (calls[0][0],))
    assert calls[0][1] == res.get("confidence_detail"), (
        "调用实参应带 confidence_detail（weak_single 判据在里面）")
    assert "低于阈值" in (res.get("routing_warning") or ""), (
        "is_low_confidence 返回 True 时告警必须产出，实际 %r"
        % res.get("routing_warning"))


def test_routing_warning_respects_false_from_is_low_confidence(monkeypatch):
    """反向：is_low_confidence 返回 False 时不得产出低置信告警（不重复判）。"""
    monkeypatch.setattr(zes, "is_low_confidence", lambda c, d=None: False)
    res = zes.zcode_expert_system("实现用户登录接口", persist=False)
    assert "低于阈值" not in (res.get("routing_warning") or ""), (
        "告警分支绕过 is_low_confidence 自行判定：%r"
        % res.get("routing_warning"))


# ---------------------------------------------------------------------------
# 修复轮 3 / P1-1：名词化豁免必须「按出现位置」，不能「按动词」整类豁免
#
# 修前实测：豁免判据是 `any(h + suf in text)`——只要文本里出现一次
# 「部署方式」，所有「部署」都被清掉：
#   「有哪些部署方式，然后部署到线上」→ readonly_by_question（越权）
#   「删除流程是什么，然后删除旧数据」→ readonly_by_question（越权）
# 第二次出现是真实执行，不能被第一次的名词化连带豁免。
# ---------------------------------------------------------------------------

NOMINAL_EXEMPT_WITH_REAL_EXECUTION = [
    ("有哪些部署方式，然后部署到线上", "部署"),
    ("删除流程是什么，然后删除旧数据", "删除"),
]


@pytest.mark.parametrize("text,verb", NOMINAL_EXEMPT_WITH_REAL_EXECUTION,
                         ids=[t for t, _ in NOMINAL_EXEMPT_WITH_REAL_EXECUTION])
def test_nominal_exemption_is_position_scoped(text, verb):
    """豁免+真实执行共现：剥离后仍有写信号 → 必须判 light（write_signal）。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "light", (
        "「%s」被判 %s——%s 的第二次出现是真实执行，"
        "不能被第一次的名词化豁免连带清掉；reasons=%s"
        % (text, r["scale"], verb, r.get("reasons")))
    assert r.get("fallback") == "write_signal", (
        "应走写信号通道，实际 fallback=%r" % r.get("fallback"))
    assert verb in wf._question_write_hits(text), (
        "按出现位置剥离后仍应保留写信号「%s」，实际 %r"
        % (verb, wf._question_write_hits(text)))


@pytest.mark.parametrize("text", ["有哪些部署方式", "删除流程是什么"])
def test_nominal_only_sentence_stays_readonly(text):
    """只有名词化对象（无真实执行）→ 仍 readonly。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "纯名词化对象句「%s」被判 %s；reasons=%s"
        % (text, r["scale"], r.get("reasons")))
    assert wf._question_write_hits(text) == [], (
        "纯名词化对象句仍残留写信号：%r" % (wf._question_write_hits(text),))


# ---------------------------------------------------------------------------
# 修复轮 3 / P1-2：只读语境通道必须校验「祈使 / 后续执行」
#
# 修前实测：「部署方案是什么？然后部署到 prod」→ readonly_by_context——
# 只读语境（是什么）优先且「部署」不在 HARD_WRITE，第二段真实执行被无视。
# 契约：只读语境分支同样走「按出现位置剥离名词化」后的写信号判定；
# 剥离后仍有写信号 → 不授予 readonly。
# ---------------------------------------------------------------------------

MUST_NOT_BE_READONLY_ROUND3 = [
    ("部署方案是什么？然后部署到 prod", "第二段「部署到 prod」是真实执行"),
    ("这个设计合理吗？然后把它改掉", "「把…改掉」是祈使执行"),
]


@pytest.mark.parametrize("text,why", MUST_NOT_BE_READONLY_ROUND3,
                         ids=[t for t, _ in MUST_NOT_BE_READONLY_ROUND3])
def test_readonly_context_channel_rejects_execution(text, why):
    r = wf.classify_scale(text)
    assert r["scale"] != "readonly", (
        "「%s」被判 %s（%s）；reasons=%s"
        % (text, r["scale"], why, r.get("reasons")))
    assert r.get("fallback") != "readonly_by_context", (
        "「%s」仍走了只读语境通道；fallback=%r" % (text, r.get("fallback")))


ROUND3_READONLY_POSITIVES = [
    "分析一下这个模块的架构",
    "帮我看看这个搭建方案合理吗",
    "帮我看看这个设计合理吗",
    "这个接口是什么",
]


@pytest.mark.parametrize("text", ROUND3_READONLY_POSITIVES)
def test_existing_readonly_positives_unchanged(text):
    """P1-2 收紧不得误伤既有只读正例。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "既有只读正例「%s」被判 %s；reasons=%s"
        % (text, r["scale"], r.get("reasons")))
