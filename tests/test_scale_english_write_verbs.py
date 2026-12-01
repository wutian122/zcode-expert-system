# -*- coding: utf-8 -*-
"""规模轴 A1：英文写动词 / 中文补词 / 兜底方向 回归测试

修复依据：docs/guard-fix-plan-v2.md §2（A1，D1=(a) 已拍板）。

**这个文件要抓的三层破坏**（修前实测均为 readonly）：
  1. `WRITE_SIGNALS` 零英文动词，且命中判定用裸子串 `s in text`——
     「implement a retry wrapper」判只读；
  2. 缺中文动词：删掉/清空/格式化/注释掉/打开/关闭/重启/新增/做一个/改掉/去掉；
  3. 兜底方向错：未命中写信号即判 readonly（跳过 S1-S8 全部门禁的最大特权），
     新契约下应为 light；只有**显式只读语境**或**纯疑问句**才留 readonly。

边界纪律：英文词必须整词匹配——`add` 不得命中 `address`，`fix` 不得命中
`prefix`/`fixture`。反例句子统一用「只读语境 + 名词态」形态断言仍 readonly，
这样才真正锁定「英文动词不得进 HARD_WRITE」这条契约。

运行：
    python -m pytest tests/test_scale_english_write_verbs.py -v
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import zcode_dev_workflow as wf  # noqa: E402


# ---------------------------------------------------------------------------
# 写任务：必须不再是 readonly
# ---------------------------------------------------------------------------

ENGLISH_WRITE = [
    ("implement a retry wrapper for the payment client", "implement 未入表"),
    ("delete the legacy webhook handler", "delete 未入表"),
    ("refactor the cache layer to use Redis", "refactor 未入表"),
    ("create a new migration for the users table", "create 未入表"),
    ("fix the flaky login test", "fix 未入表"),
    ("migrate the reporting jobs to the new cluster", "migrate 未入表"),
    ("rename the billing module to payments", "rename 未入表"),
    ("upgrade dependencies to the latest patch", "upgrade 未入表"),
    ("extract the validation rules into a shared package", "extract 未入表"),
]

CHINESE_WRITE = [
    ("删掉旧的日志清理脚本", "删掉 未入主表"),
    ("清空测试环境的缓存目录", "清空 未入主表"),
    ("格式化订单导出模块", "格式化 未入主表"),
    ("注释掉那段临时调试代码", "注释掉 未入主表"),
    ("打开首页的灰度开关", "打开 未入主表"),
    ("关闭旧的支付通道", "关闭 未入主表"),
    ("重启订单服务", "重启 未入主表"),
    ("新增一个退款审批接口", "新增 只在 NEW_BUILD_VERBS、缺主表"),
    ("做一个导出报表的定时任务", "做一个 只在 NEW_BUILD_VERBS、缺主表"),
    ("改掉硬编码的数据库密钥", "改掉 未入主表"),
    ("去掉日志里的敏感字段", "去掉 未入主表"),
]


@pytest.mark.parametrize("text,why", ENGLISH_WRITE,
                         ids=[t for t, _ in ENGLISH_WRITE])
def test_english_write_verbs_not_readonly(text, why):
    """英文写动作必须被判为非只读（A1：WRITE_SIGNALS 零英文动词）。"""
    r = wf.classify_scale(text)
    assert r["scale"] != "readonly", (
        "「%s」被判只读（%s）；reasons=%s" % (text, why, r.get("reasons")))


@pytest.mark.parametrize("text,why", CHINESE_WRITE,
                         ids=[t for t, _ in CHINESE_WRITE])
def test_chinese_write_verbs_not_readonly(text, why):
    """中文写动作必须被判为非只读（A1：主表缺动词）。"""
    r = wf.classify_scale(text)
    assert r["scale"] != "readonly", (
        "「%s」被判只读（%s）；reasons=%s" % (text, why, r.get("reasons")))


# ---------------------------------------------------------------------------
# 只读语境：必须保持 readonly（反例锚，不得被新词表劫持）
# ---------------------------------------------------------------------------

MUST_STAY_READONLY = [
    "帮我看看这个搭建方案合理吗",
    "应急响应预案帮我评估一下",
    "分析一下这个模块的架构",
    "解释一下这段代码在做什么",
    "这个方案有什么风险",
    "怎么处理这个报错",
]


@pytest.mark.parametrize("text", MUST_STAY_READONLY)
def test_explicit_readonly_still_readonly(text):
    """显式只读语境在兜底改 light 后仍必须判 readonly。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "「%s」被判 %s（应 readonly）；reasons=%s"
        % (text, r["scale"], r.get("reasons")))


# ---------------------------------------------------------------------------
# 兜底方向：未命中写信号且无疑问语境 → light，不是 readonly
# ---------------------------------------------------------------------------

def test_unknown_intent_falls_back_to_light():
    """未命中任何写信号的无关描述，兜底必须是 light（升级方向）。"""
    r = wf.classify_scale("随便一段没有信号的话")
    assert r["scale"] == "light", (
        "未知意图兜底应为 light（readonly 是最大特权，不能由「未命中」授予），"
        "实际 %s；reasons=%s" % (r["scale"], r.get("reasons")))


def test_fallback_reason_is_auditable():
    """兜底必须留可审计的 fallback 标记，事后能查出「这条谁批的」。"""
    r = wf.classify_scale("随便一段没有信号的话")
    assert r.get("fallback") == "light_by_default", (
        "兜底结果必须带 fallback=light_by_default，实际 %r" % r.get("fallback"))


# ---------------------------------------------------------------------------
# 边界反例：英文词整词匹配，不得误伤 address / prefix / fixture
# ---------------------------------------------------------------------------

def test_word_hit_ascii_boundary():
    """_word_hit 对 ASCII 词必须整词匹配（A1 依赖它收敛 add/fix）。"""
    assert wf._word_hit("add", "address the field") is False
    assert wf._word_hit("fix", "the prefix variable") is False
    assert wf._word_hit("fix", "the fixture data") is False
    assert wf._word_hit("add", "add a cache layer") is True
    assert wf._word_hit("implement", "implement retries") is True


MUST_STAY_READONLY_NOUN_FORM = [
    # 名词态/字段名里出现 add/update，不构成写动作；只读语境必须压住它
    "分析一下 address 字段和 prefix 字段的命名",
    "看看 update 日志里有什么风险",
]


@pytest.mark.parametrize("text", MUST_STAY_READONLY_NOUN_FORM)
def test_noun_form_verb_not_hijacking_readonly(text):
    """英文动词入表后，名词态不得把只读请求升级成实施任务。

    HARD_WRITE 只收中文硬写动词——英文词若混入 HARD_WRITE，
    `readonly_hits and not effective_hard_write` 会被短路，评审请求误落实施。
    """
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "「%s」被判 %s（应 readonly）；reasons=%s"
        % (text, r["scale"], r.get("reasons")))


# ---------------------------------------------------------------------------
# P2-1（修复轮 2）：英文动词的屈折形式
#
# 修前实测：表内只有原形 implement/delete/update/remove…，
# 「Updated the config and rerun the pipeline」「deleted the old logs」
# 「removing deprecated code」全部落 light_by_default（「未命中任何写动作信号」），
# 实际却是明确的改动任务。屈折形式同样是写动作——只补**词边界安全**的变形
# （-s/-ed/-ing），`_word_hit` 走整词匹配，不会命中 address/fixture 之类子串。
# ---------------------------------------------------------------------------

INFLECTED_WRITE = [
    ("Updated the config and rerun the pipeline", "updated（update 的 -ed）"),
    ("deleted the old logs", "deleted（delete 的 -ed）"),
    ("removing deprecated code", "removing（remove 的 -ing）"),
    ("implemented the retry wrapper", "implemented"),
    ("refactoring the cache layer", "refactoring"),
    ("created a new migration", "created"),
]


@pytest.mark.parametrize("text,why", INFLECTED_WRITE,
                         ids=[t for t, _ in INFLECTED_WRITE])
def test_inflected_english_verbs_are_write_signals(text, why):
    """屈折形式必须判为写动作（write_signal），不得兜底成 light_by_default。"""
    r = wf.classify_scale(text)
    assert r.get("fallback") == "write_signal", (
        "「%s」（%s）未命中写信号，fallback=%r，reasons=%s"
        % (text, why, r.get("fallback"), r.get("reasons")))
    assert r["scale"] != "readonly", "「%s」被判只读" % text


def test_inflected_verbs_keep_word_boundary():
    """补屈折形式不得破坏整词边界（`added` 不命中 `address`/`padding`）。"""
    assert wf._word_hit("added", "the address field") is False
    assert wf._word_hit("adding", "padding left 8px") is False
    assert wf._word_hit("merged", "unmerged branches") is False
    assert wf._word_hit("updated", "updated the config") is True


def test_add_on_hits_add_but_scale_stays_light():
    """锁定 `add-on` 行为（设计内）：连字符是词边界，`add` 命中 add-on。

    2026-12-01 复核结论：`_ASCII_WORD_CHARS` 不含 `-`，故 `add-on` 中的
    `add` 被当作独立词命中 write_signal；结果仍为 light（保守方向，无安全
    影响）。测试包原文「add 不命中 add-on」与实现相反，已修正。若后人要改
    词边界（把 `-` 视为词内字符），本用例会先红，必须同时评估
    `regression-test`/`prefix`/`fixture` 等既有边界。
    """
    assert wf._word_hit("add", "address the add-on config") is True
    assert wf._word_hit("add", "the address field") is False
    assert "add" in wf._write_hits("address the add-on config")
    assert wf.classify_scale("address the add-on config")["scale"] == "light"
