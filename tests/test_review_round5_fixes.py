# -*- coding: utf-8 -*-
"""修复轮 5：分句豁免「按整分句」导致的旁路收口（M1，最后一轮代码改动）

**要抓的破坏**（修前实测，全部 readonly_by_context）：

1. 含只读词的分句被整句跳过：只读词豁免了自己之后、经顺序标记承接的写动词：
     「评估这个方案，分析后部署到生产」「看看这个报告，分析并重启服务」
     「评审这个方案，评估后上线」
2. `并 / 再` 第二拍（同分句，无标点）：「分析这个方案并部署到生产」仍只读。
3. 分隔符缺口：「：—－（）|」不在 CLAUSE_SPLIT_RE，第二拍切不出来。

**不能破坏的既有正例**（守护反例）：
  「应急响应预案帮我评估一下」「看看 update 日志里有什么风险」
  「分析这个模块并设计提高准确率」（设计/规划族仍 soft）
  「有哪些部署方式」「删除流程是什么」「帮我看看这个搭建方案合理吗」
  「分析一下这个模块的架构」「先分析日志，然后总结风险」「这个开关怎么关」
  「发布方案是什么」「上线流程有哪些」

运行：
    python -m pytest tests/test_review_round5_fixes.py -v
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import zcode_dev_workflow as wf  # noqa: E402


# ---------------------------------------------------------------------------
# 缺口 1：只读词不得豁免其经顺序标记（后/完/之后/再/并）承接的写动词
# ---------------------------------------------------------------------------

SEQ_HANDOFF_LIGHT = [
    ("评估这个方案，分析后部署到生产", "「分析后部署」——后 承接的写动词被整分句豁免"),
    ("看看这个报告，分析并重启服务", "「分析并重启」——并 承接的写动词被整分句豁免"),
    ("评审这个方案，评估后上线", "「评估后上线」——后 承接的写动词被整分句豁免"),
    ("分析这个方案并部署到生产", "同分句「并」第二拍（原登记为残余，本轮修复）"),
]


@pytest.mark.parametrize("text,why", SEQ_HANDOFF_LIGHT,
                         ids=[t for t, _ in SEQ_HANDOFF_LIGHT])
def test_sequential_handoff_is_light(text, why):
    """只读词在前、顺序标记承接写动词 = 两拍任务，不得授予 readonly 特权。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "light", (
        "「%s」被判 %s（%s）；只读词不得豁免其后经 后/完/之后/再/并 承接的"
        "写动词；reasons=%s" % (text, r["scale"], why, r.get("reasons")))


HANDOFF_HELPER_CASES = [
    ("分析后部署到生产", True),
    ("分析并重启服务", True),
    ("评估后上线", True),
    ("分析完成之后发布", True),
    ("分析并设计提高准确率", False),
    ("分析这个模块并规划重构路径", False),
    ("看看 update 日志里有什么风险", False),
    ("应急响应预案帮我评估一下", False),
]


@pytest.mark.parametrize("clause,expected", HANDOFF_HELPER_CASES,
                         ids=[c for c, _ in HANDOFF_HELPER_CASES])
def test_sequential_handoff_helper_contract(clause, expected):
    """`_has_sequential_handoff` 只认「只读词→顺序标记→写动词」的最短承接。

    设计/规划族（soft）紧跟标记时不算第二拍——`分析并设计提高准确率` 里
    「提高」是「设计」的宾语，不是被「并」承接的执行动作。
    """
    assert wf._has_sequential_handoff(clause) is expected


# ---------------------------------------------------------------------------
# 缺口 2：分隔符补全（：:—－（）()|）
# ---------------------------------------------------------------------------

NEW_SEPARATOR_LIGHT = [
    ("分析这个方案：部署到生产", "全角冒号"),
    ("分析这个方案——部署到生产", "破折号"),
    ("分析这个方案（部署到生产）", "圆括号"),
    ("分析这个方案|部署到生产", "竖线"),
]


@pytest.mark.parametrize("text,why", NEW_SEPARATOR_LIGHT,
                         ids=[t for t, _ in NEW_SEPARATOR_LIGHT])
def test_new_separators_cut_second_beat(text, why):
    r = wf.classify_scale(text)
    assert r["scale"] == "light", (
        "「%s」被判 %s（%s 未纳入 CLAUSE_SPLIT_RE）；reasons=%s"
        % (text, r["scale"], why, r.get("reasons")))


def test_clause_split_re_covers_new_separators():
    """分隔符表必须含 全角冒号/半角冒号/破折号/减号/圆括号/竖线。"""
    for ch in "：:—－（）()|":
        assert wf.CLAUSE_SPLIT_RE.split("甲%s乙" % ch) == ["甲", "乙"], (
            "CLAUSE_SPLIT_RE 未按「%s」切分" % ch)


# ---------------------------------------------------------------------------
# 既有正例回归锚（本轮不得反向劣化）
# ---------------------------------------------------------------------------

EXISTING_READONLY = [
    "应急响应预案帮我评估一下",
    "看看 update 日志里有什么风险",
    "分析这个模块并设计提高准确率",
    "有哪些部署方式",
    "删除流程是什么",
    "帮我看看这个搭建方案合理吗",
    "分析一下这个模块的架构",
    "先分析日志，然后总结风险",
    "这个开关怎么关",
    "发布方案是什么",
    "上线流程有哪些",
]


@pytest.mark.parametrize("text", EXISTING_READONLY)
def test_existing_readonly_anchors(text):
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "「%s」被判 %s（既有正例，本轮不得劣化）；reasons=%s"
        % (text, r["scale"], r.get("reasons")))


# ---------------------------------------------------------------------------
# 已登记的可接受偏置（断言实测值，防止文档与实现漂移）
# ---------------------------------------------------------------------------

DOCUMENTED_FAIL_CLOSED = [
    ("评估一下这个方案，从部署、监控、回滚几个方面", "light",
     "顿号被当分句边界：枚举项「部署」被当成第二拍（fail-closed，可接受）"),
    ("分析这个模块，架构、部署、测试都讲讲", "large",
     "顿号枚举 + 架构大信号 → large（fail-closed，可接受）"),
    ("看一下这个报告，敲定最终版本", "readonly",
     "「敲定」未进 WRITE_SIGNALS，与 ③ 同族（已登记残余）"),
]


@pytest.mark.parametrize("text,expected,why", DOCUMENTED_FAIL_CLOSED,
                         ids=[t for t, _, _ in DOCUMENTED_FAIL_CLOSED])
def test_documented_residual_behaviour(text, expected, why):
    r = wf.classify_scale(text)
    assert r["scale"] == expected, (
        "「%s」实测 %s，README 登记为 %s（%s）；reasons=%s"
        % (text, r["scale"], expected, why, r.get("reasons")))


# ---------------------------------------------------------------------------
# 缺口 3：README 如实登记（已修项 + 误伤族 + 未入表同族）
# ---------------------------------------------------------------------------

def _read(name):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, name), encoding="utf-8") as fh:
        return fh.read()


def _design_doc():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "docs", "workflow-fusion-design.md"),
              encoding="utf-8") as fh:
        return fh.read()


def test_readme_cn_registers_round5():
    """修复轮 5 的残余登记必须有权威出处。

    v3.3.1 起 README 收敛为 7 个对外章节，「规模轴信号词」一节的残余记录已迁入
    `docs/workflow-fusion-design.md` 第十二节。本测试校验该权威源仍登记这些项。
    """
    haystack = _design_doc() + _read("README_CN.md")
    for marker in ("顺序标记", "分析后部署到生产", "顿号", "枚举", "敲定"):
        assert marker in haystack, "修复轮 5 残余未在任何权威源登记：%s" % marker


def test_readme_en_registers_round5():
    """同上（英文标记在中文设计文档中以中文呈现，按语义等价校验）。"""
    haystack = _design_doc() + _read("README.md")
    # 设计文档为中文，英文 README 已收敛——校验语义等价的中文标记
    for marker in ("顺序标记", "分析后部署到生产", "顿号", "枚举", "敲定"):
        assert marker in haystack, "修复轮 5 残余未在任何权威源登记：%s" % marker


def test_readme_cn_no_longer_claims_bare_and_is_readonly():
    """「分析这个方案并部署到生产 仍判只读」已过时（本轮实测 light）。"""
    text = _read("README_CN.md")
    assert "`分析这个方案并部署到生产` 仍判只读" not in text, (
        "README_CN.md 仍保留「分析这个方案并部署到生产 仍判只读」的过时表述")
