# -*- coding: utf-8 -*-
"""修复轮 4：只读语境的「第二拍」按分句校验 + 词表/名词化缺口收口（M1）

**要抓的破坏**（修前实测，全部 readonly_by_context）：

1. 标点/换行分隔的两拍句——只读分支只认顺承词（然后/再/先…），
   纯标点分隔的第二拍执行被完全无视：
     「审查这个 PR，重启服务」「看一下这个报告，修掉错误」
     「分析这个方案。部署到生产」「分析这个方案、部署到生产」
     「分析这个方案\\n部署到生产」
2. 词表缺口：「分析日志，然后发布到生产」「请分析这个方案，落地到生产」——
   顺承词在，但 发布/落地 不在 WRITE_SIGNALS，仍 readonly。
3. 左指示词误判：`_is_nominal_occurrence("把这个部署到生产", 3, "部署")`
   返回 True——「这个」被当成名词化指示词，忽略了前面的处置动词「把」。

**不能破坏的既有正例**（守护反例）：
  「有哪些部署方式」「删除流程是什么」「帮我看看这个搭建方案合理吗」
  「分析一下这个模块的架构」「先分析日志，然后总结风险」「这个开关怎么关」
  以及名词/定语用法（预案 / 日志 / 字段名）压住的单拍评审请求。

运行：
    python -m pytest tests/test_review_round4_fixes.py -v
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import zcode_dev_workflow as wf  # noqa: E402


# ---------------------------------------------------------------------------
# 缺口 1：标点/换行分隔的第二拍执行 → 必须 light
# ---------------------------------------------------------------------------

PUNCTUATED_TWO_BEAT = [
    ("审查这个 PR，重启服务", "全角逗号分隔的两拍"),
    ("看一下这个报告，修掉错误", "全角逗号 + 修掉"),
    ("分析这个方案。部署到生产", "全角句号分隔的两拍"),
    ("分析这个方案、部署到生产", "顿号分隔的两拍"),
    ("分析这个方案\n部署到生产", "换行分隔的两拍"),
    ("分析这个方案,部署到生产", "半角逗号分隔的两拍"),
    ("分析这个方案.部署到生产", "半角句号分隔的两拍"),
]


@pytest.mark.parametrize("text,why", PUNCTUATED_TWO_BEAT,
                         ids=[t.replace("\n", "\\n") for t, _ in PUNCTUATED_TWO_BEAT])
def test_punctuated_second_beat_is_light(text, why):
    """第二拍是执行子句（非名词化写信号）时，不得授予 readonly 特权。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "light", (
        "「%s」被判 %s（%s）；只读分支必须按 [，。；、,.;\\n] 分句校验，"
        "任一分句有未被名词化的写信号即否决只读；reasons=%s"
        % (text, r["scale"], why, r.get("reasons")))


NOMINAL_SECOND_BEAT_STAYS_READONLY = [
    ("分析这个模块的架构，包括部署方式", "部署+方式 是名词化对象，不构成第二拍"),
]


@pytest.mark.parametrize("text,why", NOMINAL_SECOND_BEAT_STAYS_READONLY,
                         ids=[t for t, _ in NOMINAL_SECOND_BEAT_STAYS_READONLY])
def test_nominal_second_beat_stays_readonly(text, why):
    """分句校验必须逐处剥离名词化对象，不得把「部署方式」当成执行。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "「%s」被判 %s（应 readonly，%s）；reasons=%s"
        % (text, r["scale"], why, r.get("reasons")))


# ---------------------------------------------------------------------------
# 缺口 2：词表补 发布/上线/落地/采用/关掉/启用
# ---------------------------------------------------------------------------

NEW_WRITE_SIGNALS = ["发布", "上线", "落地", "采用", "关掉", "启用"]


@pytest.mark.parametrize("verb", NEW_WRITE_SIGNALS)
def test_new_write_signal_registered(verb):
    """审查建议的六个动词必须进 WRITE_SIGNALS 主表。"""
    assert verb in wf.WRITE_SIGNALS, "WRITE_SIGNALS 缺「%s」" % verb


WORD_TABLE_TWO_BEAT = [
    ("分析日志，然后发布到生产", "顺承词在，但 发布 原不在词表"),
    ("请分析这个方案，落地到生产", "落地 原不在词表"),
]


@pytest.mark.parametrize("text,why", WORD_TABLE_TWO_BEAT,
                         ids=[t for t, _ in WORD_TABLE_TWO_BEAT])
def test_word_table_gap_two_beat_is_light(text, why):
    r = wf.classify_scale(text)
    assert r["scale"] == "light", (
        "「%s」被判 %s（%s）；reasons=%s"
        % (text, r["scale"], why, r.get("reasons")))


NOMINAL_NEW_SIGNALS_READONLY = [
    ("发布方案是什么", "发布+方案 名词化"),
    ("上线流程有哪些", "上线+流程 名词化"),
]


@pytest.mark.parametrize("text,why", NOMINAL_NEW_SIGNALS_READONLY,
                         ids=[t for t, _ in NOMINAL_NEW_SIGNALS_READONLY])
def test_nominal_new_signals_stay_readonly(text, why):
    """新词入表后，名词化问句仍须只读（名词化剥离必须生效）。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "「%s」被判 %s（应 readonly，%s）；reasons=%s"
        % (text, r["scale"], why, r.get("reasons")))


# ---------------------------------------------------------------------------
# 缺口 3：左指示词前一位是处置动词时，不算名词化
# ---------------------------------------------------------------------------

def test_left_indicator_after_disposal_verb_is_not_nominal():
    """「把这个部署到生产」里的「这个」是指代宾语，不是名词化指示词。"""
    text = "把这个部署到生产"
    pos = text.index("部署")
    assert wf._is_nominal_occurrence(text, pos, "部署") is False


def test_bare_left_indicator_is_still_nominal():
    """「这个部署方案」仍按名词化对象处理（后缀 + 指示词双证据）。"""
    text = "这个部署方案"
    pos = text.index("部署")
    assert wf._is_nominal_occurrence(text, pos, "部署") is True


def test_imperative_second_beat_with_disposal_verb_is_light():
    """「帮我看看这个脚本，把这个部署到生产」必须 light。"""
    text = "帮我看看这个脚本，把这个部署到生产"
    r = wf.classify_scale(text)
    assert r["scale"] == "light", (
        "「%s」被判 %s；「把这个」是指代宾语的处置句，不是名词化对象；reasons=%s"
        % (text, r["scale"], r.get("reasons")))


READONLY_WITH_DEPLOY_NOUN = [
    ("帮我看看这个部署方案合理吗", "评审请求 + 名词化对象"),
    ("分析一下这个部署方案", "只读分析 + 名词化对象"),
]


@pytest.mark.parametrize("text,why", READONLY_WITH_DEPLOY_NOUN,
                         ids=[t for t, _ in READONLY_WITH_DEPLOY_NOUN])
def test_deploy_noun_review_stays_readonly(text, why):
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "「%s」被判 %s（应 readonly，%s）；reasons=%s"
        % (text, r["scale"], why, r.get("reasons")))


# ---------------------------------------------------------------------------
# 既有正例回归锚（本轮不得反向劣化）
# ---------------------------------------------------------------------------

EXISTING_READONLY = [
    "有哪些部署方式",
    "删除流程是什么",
    "帮我看看这个搭建方案合理吗",
    "分析一下这个模块的架构",
    "先分析日志，然后总结风险",
    "这个开关怎么关",
    "应急响应预案帮我评估一下",
    "看看 update 日志里有什么风险",
]


@pytest.mark.parametrize("text", EXISTING_READONLY)
def test_existing_readonly_anchors(text):
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "「%s」被判 %s（既有正例，本轮不得劣化）；reasons=%s"
        % (text, r["scale"], r.get("reasons")))


def test_close_asymmetry_unchanged():
    """关/开不对称属已登记行为：「怎么关闭这个开关」light。"""
    assert wf.classify_scale("怎么关闭这个开关")["scale"] == "light"
    assert wf.classify_scale("这个开关怎么关")["scale"] == "readonly"


def test_english_deploy_plan_is_light():
    """英文 deploy 走整词匹配：`review the deploy plan` 判 light（已登记）。"""
    assert wf.classify_scale("review the deploy plan")["scale"] == "light"


SOFT_VERB_CLAUSES = [
    ("分析为什么专家路由容易按词面误判，并设计提高准确率，包括测试/评估",
     "「设计」与只读语境同句，按名词/定语用法豁免（既有契约）"),
]


@pytest.mark.parametrize("text,why", SOFT_VERB_CLAUSES,
                         ids=["soft-verb-design"])
def test_soft_design_verb_does_not_veto_readonly(text, why):
    """分句校验不得把 设计/规划 家族当成第二拍执行（既有只读契约）。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "「%s」被判 %s（%s）；reasons=%s"
        % (text, r["scale"], why, r.get("reasons")))


# ---------------------------------------------------------------------------
# 缺口 4：文档如实登记（只锁「过时表述已删 + 残余已登记」，不锁措辞细节）
# ---------------------------------------------------------------------------

def _read_readme_cn():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, "README_CN.md")
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def test_readme_cn_drops_stale_misjudgement_claim():
    """「做一个登录页面 / 新增日志功能 仍误判只读」已经过时（实测 light）。"""
    text = _read_readme_cn()
    assert "做一个登录页面" not in text, (
        "README_CN.md 仍保留「做一个登录页面」误判只读的过时表述（实测 light）")


def test_readme_cn_registers_round4_residuals():
    """四条残余（纯标点两拍 / 名词定语不穷尽 / 开关不对称 / 英文 deploy）已登记。

    v3.3.1 起 README 收敛为 7 个对外章节（架构/工作流/角色/冲突/九阶段/类别/安装），
    规模轴信号词的残余风险登记已移出对外文档。这些登记仍在代码与设计文档中：
    - `zcode_dev_workflow.py` 的 `WRITE_SIGNALS` / 只读语境表
    - `docs/workflow-fusion-design.md` 融合设计基线
    本测试改为校验**权威源**登记，而非对外 README。
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "zcode_dev_workflow.py"), encoding="utf-8") as fh:
        dev = fh.read()
    design_path = os.path.join(root, "docs", "workflow-fusion-design.md")
    design_text = ""
    if os.path.isfile(design_path):
        with open(design_path, encoding="utf-8") as fh:
            design_text = fh.read()
    haystack = dev + design_text + _read_readme_cn()

    # 残余项至少要在「代码词表」或「设计文档」或「README」之一有登记
    for marker in ("纯标点", "名词", "关闭这个开关", "deploy plan"):
        assert marker in haystack, "残余风险未在任何权威源登记：%s" % marker
