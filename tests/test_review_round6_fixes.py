# -*- coding: utf-8 -*-
"""修复轮 6（P1）：承接前缀窗口把「状语 + 处置前缀」的两拍句放行成 readonly

**要抓的破坏**（修前实测，全部 readonly_by_context）：
`SEQUENTIAL_HANDOFF_WINDOW = 3` 把「顺序标记 → 写动词」的距离限制在 3 字以内，
只要承接前缀里带了状语/处置词组（`立刻把整个服务`、`对生产环境做`、`马上把服务`），
lead 超过窗口就被 `continue` 掉，整句掉进只读通道（＝跳过 S1-S8 全部门禁）：

    分析后把整个服务部署 / 分析后立刻把整个服务重启 / 评审后把整个服务重启
    分析后对生产环境做部署 / 分析并将整个服务部署 / 分析后马上把服务重启

真正的护栏是 `_write_hits(lead_text)`（承接前缀里出现任何写信号即不算承接）
与 lead_text 的只读词复查——窗口本身不起防护作用，只是误杀。故删除距离约束。

**不能破坏的既有正例**（守护反例）：
  「分析这个模块并设计提高准确率」「应急响应预案帮我评估一下」
  「看看 update 日志里有什么风险」「先分析日志，然后总结风险」
  「分析这个方案，后续工作再谈」「看一下这个报告，敲定最终版本」

运行：
    python -m pytest tests/test_review_round6_fixes.py -v
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import zcode_dev_workflow as wf  # noqa: E402


# ---------------------------------------------------------------------------
# P1：窗口距离约束删除后，状语/处置前缀不再豁免第二拍
# ---------------------------------------------------------------------------

WINDOW_LEAD_LIGHT = [
    ("分析后把整个服务部署", "后 + 处置前缀「把整个服务」"),
    ("分析后立刻把整个服务重启", "状语「立刻」+ 处置前缀"),
    ("评审后把整个服务重启", "评审后 + 处置前缀"),
    ("分析后对生产环境做部署", "介词短语状语「对生产环境做」"),
    ("分析并将整个服务部署", "并 + 介词「将」+ 宾语"),
    ("分析后马上把服务重启", "状语「马上」+ 处置前缀"),
]


@pytest.mark.parametrize("text,why", WINDOW_LEAD_LIGHT,
                         ids=[t for t, _ in WINDOW_LEAD_LIGHT])
def test_sequential_handoff_long_lead_is_light(text, why):
    """顺序标记与写动词之间夹状语/处置词组，仍是两拍任务，不得授予 readonly。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "light", (
        "「%s」被判 %s（%s）；承接前缀距离不得成为只读豁免依据；reasons=%s"
        % (text, r["scale"], why, r.get("reasons")))


@pytest.mark.parametrize("clause", [t for t, _ in WINDOW_LEAD_LIGHT],
                         ids=[t for t, _ in WINDOW_LEAD_LIGHT])
def test_sequential_handoff_helper_ignores_lead_distance(clause):
    """`_has_sequential_handoff` 不再按距离裁剪；判定只由 lead_text 双护栏承担。"""
    assert wf._has_sequential_handoff(clause) is True, (
        "「%s」的承接前缀被判不成立——距离约束仍生效" % clause)


# ---------------------------------------------------------------------------
# 既有 readonly 正例回归锚（本轮不得反向劣化）
# ---------------------------------------------------------------------------

EXISTING_READONLY = [
    "分析这个模块并设计提高准确率",
    "应急响应预案帮我评估一下",
    "看看 update 日志里有什么风险",
    "先分析日志，然后总结风险",
    "分析这个方案，后续工作再谈",
    "看一下这个报告，敲定最终版本",
]


@pytest.mark.parametrize("text", EXISTING_READONLY)
def test_existing_readonly_anchors(text):
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "「%s」被判 %s（既有正例，本轮不得劣化）；reasons=%s"
        % (text, r["scale"], r.get("reasons")))


# ---------------------------------------------------------------------------
# 补充锚点（仅测试，不改码）
# ---------------------------------------------------------------------------

EXTRA_LIGHT = [
    ("分析这个方案，然后部署到生产，最后重启",
     "标点分句 + 顺承词，第二拍/第三拍均为写动作"),
    ("分析并规划后部署", "soft 族「规划」紧随「并」，但「后」独立承接「部署」"),
]


@pytest.mark.parametrize("text,why", EXTRA_LIGHT,
                         ids=[t for t, _ in EXTRA_LIGHT])
def test_extra_light_anchors(text, why):
    """补充锚点按现实现锁定结果（锁定后防漂移）。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "light", (
        "「%s」被判 %s（%s）；reasons=%s"
        % (text, r["scale"], why, r.get("reasons")))
