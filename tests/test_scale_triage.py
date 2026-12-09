# -*- coding: utf-8 -*-
"""规模分诊层回归测试

对应 2026-11-16 审计发现 #3：分诊正反双向误判
  - 「修一下登录不了的问题」→ 只读（`修复` 不匹配 `修一下`）
  - 「把数据库从 MySQL 换到 PostgreSQL」→ 只读（无 `迁移`）
  - 「统一全站鉴权中间件」→ 只读
  - 「设计一个失败重试机制」→ Bug（`失败` 触发）
  - 「重命名 prefix 变量」→ Bug（`fix` 命中 `prefix`）
  - 「增加异常恢复逻辑」→ Bug（`异常` 触发）

本文件此前完全缺失——分诊层零测试，上述误判永远不会被发现。

运行：
    python -m pytest tests/test_scale_triage.py -v
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import zcode_dev_workflow as wf  # noqa: E402


# ---------------------------------------------------------------------------
# 双向断言：写动作不得判只读，新功能不得判 Bug
# ---------------------------------------------------------------------------

MUST_BE_WRITE = [
    # (输入, 说明) —— 这些明确是改动，不得判只读
    ("修一下登录不了的问题", "修一下 = 修复动作"),
    ("把数据库从 MySQL 换到 PostgreSQL", "换 = 迁移动作"),
    ("统一全站鉴权中间件", "统一 = 改造动作"),
    ("调整首页布局", "调整 = 改动"),
    ("接入支付宝支付", "接入 = 新增集成"),
    ("增加异常恢复逻辑", "增加 = 新功能，非 Bug"),
    ("设计一个失败重试机制", "设计机制 = 新功能，非 Bug"),
    ("重命名 prefix 变量", "重命名 = 重构动作，非 Bug"),
    # I-04：「变更」是明确的改动动词，纯名词短语式大任务（数据模型变更）
    # 此前因 WRITE_SIGNALS 缺「变更」判只读，合规跳过 S1-S8 全部门禁。
    ("数据模型变更", "变更 = 改动动作，不得判只读"),
    ("接口变更", "变更 = 改动动作，不得判只读"),
    ("数据库变更", "变更 = 改动动作，不得判只读"),
    # I-N-NEW：执行/运行类复合形态。「搭建/建设」此前已在 FEATURE_CONTEXT
    # （新功能语境表）与 NEW_BUILD_VERBS（能力词守卫）登记，唯主表
    # WRITE_SIGNALS 缺失——与 I-04「变更」同族：语境表/守卫表登记了动词，
    # 主表却缺席，「搭建一个博客系统」「建设一个数据中台」被判只读，
    # 合规跳过 S1-S8 全部门禁（表间一致性校验见 test_p4_consistency.py）。
    ("搭建一个博客系统", "搭建 = 实施动作，不得判只读"),
    ("搭建测试环境", "搭建 = 实施动作，不得判只读"),
    ("建设一个数据中台", "建设 = 实施动作，不得判只读"),
    # 「处理一下/处理下」只收**复合执行形态**（祈使句缓和词「一下/下」）。
    # 裸「处理」刻意不进主表：实测「怎么处理这个报错」（询问语境）会失守。
    ("处理一下这个报错", "处理一下 = 执行动作，不得判只读"),
    # 应急/事件响应是明确的执行任务（处置+复盘+整改），不是只读分析。
    # 刻意不进 HARD_WRITE：「帮我看看这个应急响应预案合理吗」仍须判只读
    # （READONLY_CONTEXT 优先于非硬写信号，见下方守护反例）。
    ("JWT令牌泄漏应急响应处理", "应急响应 = 执行任务，不得判只读"),
    ("线上安全事件响应处置", "事件响应 = 执行任务，不得判只读"),
    # I-2 处置复合形态（遗留-② 最小解）：与「处理一下/处理下」同族。
    # 裸「处置」实测误伤面大（「危废处置资质有哪些」「应急处置预案」），
    # 只收祈使复合形态；裸「处置」句是已知覆盖缺口，见 README 残余风险。
    ("帮我处置一下这个告警", "处置一下 = 执行动作，不得判只读"),
    ("处置一下这个告警", "处置一下 = 执行动作，不得判只读"),
    ("应急处置一下", "处置一下 = 执行动作，不得判只读"),
    # 批次 2 回归：解释意图只能抑制被解释的动词，不能吞掉真正的实施动作。
    ("修改登录逻辑，并解释原因", "修改在前 = 实施任务，不得因后置「解释」判只读"),
    ("调整配置，并说明影响", "调整在前 = 实施任务，不得因后置「说明」判只读"),
]


@pytest.mark.parametrize("text,why", MUST_BE_WRITE, ids=[t for t, _ in MUST_BE_WRITE])
def test_write_action_not_readonly(text, why):
    """明确的改动请求不得被判为只读。"""
    r = wf.classify_scale(text)
    assert r["scale"] != "readonly", "「%s」被判只读（%s）" % (text, why)


MUST_BE_BUG = [
    "登录接口报错 500",
    "页面崩溃了",
    "支付回调返回异常",
    # R9：「修复+bug」类真实修复请求，无独立故障语境词，应判 Bug。
    # 修复前因 BUG_SIGNALS 与 BUG_CONTEXT 零交集，修复/bug 皆是信号词
    # 无法互相提供独立语境，落 light 漏判。
    "修复登录接口的鉴权 bug",
    "修复 bug",
    "修一下登录报错",
    # I-01：修复 + 新功能混合任务，主诉仍是 Bug 修复，应判 Bug。
    # 此前 R9 通道的 not feature_ctx_hits 限制让「增加」占优误落 light。
    "修复登录接口的鉴权 bug，顺便增加日志采集",
    "修复 bug 并增加日志",
]


@pytest.mark.parametrize("text", MUST_BE_BUG)
def test_real_bug_detected(text):
    """真实故障描述必须判 Bug。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "bug", "「%s」应判 Bug，实际 %s" % (text, r["scale"])


MUST_NOT_BE_BUG = [
    # 这些含 Bug 信号词但是新功能/重构请求
    "增加异常恢复逻辑",
    "设计一个失败重试机制",
    "重命名 prefix 变量",
    "实现错误码统一映射",
    "写一个报错页面",
    # R9 守护反例：显式修复动词 + 新功能语境 → 不得判 Bug（补救支路需 feature_ctx 拦下）
    "增加修复后的日志采集功能",
    # B-01：「返回500」是含中文+数字的信号词，裸子串匹配会被「返回5000行数据」
    # 命中（「500」紧邻数字「0」，实为「5000」的一部分），不得判 Bug。
    "登录接口返回5000行数据",
    "接口返回5000条记录",
]


@pytest.mark.parametrize("text", MUST_NOT_BE_BUG)
def test_new_feature_not_misjudged_as_bug(text):
    """含 Bug 信号词的新功能/重构请求不得判 Bug。

    「增加异常恢复逻辑」有「异常」，「设计失败重试机制」有「失败」，
    「重命名 prefix」含 `fix` —— 单靠信号词命中会全部误判成 Bug，
    从而走错整条根因排查流程。
    """
    r = wf.classify_scale(text)
    assert r["scale"] != "bug", "「%s」被误判为 Bug" % text


# ---------------------------------------------------------------------------
# 只读任务仍应正确识别
# ---------------------------------------------------------------------------

READONLY = [
    "分析一下这个模块的架构",
    "解释一下这段代码在做什么",
    "这个方案有什么风险",
    "帮我看看这个设计合理吗",
    # I-N-NEW 守护反例：新词不得劫持只读评审请求。
    # 「搭建/建设」刻意不进 HARD_WRITE——否则 hard_write_hits 会短路
    # readonly_hits，「帮我看看这个搭建方案合理吗」这类评审请求会误落
    # 实施流程（guard 语句 readonly_hits and not hard_write_hits）。
    "帮我看看这个搭建方案合理吗",
    "帮我看看这个建设方案合理吗",
    # S6 审查 F1 修复（2026-11-23）：README_CN.md「残余风险留档」声称
    # 守护测试锁定「搭建方案是什么」仍 readonly——但本列表此前并无此句，
    # 文档声称的守护覆盖不存在（文档漂移）。按审查路径 (a) 补入：
    # 名词短语「搭建方案」+「是什么」问句，实测判 readonly，零行为风险。
    "搭建方案是什么",
    # 「处理一下/处理下」只收复合执行形态：裸「处理」的询问语境不得被
    # 连带升级为写动作。
    "怎么处理这个报错",
    # 应急/事件响应的名词与预案语境：问流程、评估预案都是只读求理解，
    # 不是「执行应急响应」这个任务本身。
    "事件响应流程是什么",
    "应急响应预案帮我评估一下",
    "应急响应预案是什么",
    # I-2 守护反例（遗留-② 配套）：「处置一下」入表后，裸「处置」的
    # 询问/名词语境不得被连带劫持。「处置这个安全事件」是已知覆盖缺口
    # （裸「处置」误伤面大，本轮不加，见 README 残余风险），此处锁的是
    # 「复合形态修复不得反向劣化这些句子」。
    "危废处置资质有哪些",
    "怎么处置这个告警",
]


@pytest.mark.parametrize("text", READONLY)
def test_pure_analysis_is_readonly(text):
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", "「%s」应判只读，实际 %s" % (text, r["scale"])


# A1 兜底方向（D1=(a)，v3.2.8）：未命中写信号且无只读语境/无疑问标记 →
# light。下面这条原在 READONLY 清单里，靠的是「未命中 → 只读」这条已被
# 判定为缺陷的兜底；它既是裸「处置」的已知覆盖缺口（词表未收裸处置），
# 又没有只读语境或疑问标记，按新契约必须是 light（多跑门禁，不跳门禁）。
# 此处断言的是**兜底方向**，不是「处置」已被正确识别。
MUST_NOT_BE_READONLY_UNKNOWN = [
    ("处置这个安全事件", "无写信号、无只读语境、无疑问标记 → light 兜底"),
    ("随便一段没有信号的话", "同族：未命中任何信号 → light"),
]


@pytest.mark.parametrize("text,why", MUST_NOT_BE_READONLY_UNKNOWN,
                         ids=[t for t, _ in MUST_NOT_BE_READONLY_UNKNOWN])
def test_unknown_intent_falls_back_to_light(text, why):
    """未命中写信号且无只读语境/疑问标记 → light，不得判只读。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "light", (
        "「%s」应兜底为 light（%s），实际 %s；reasons=%s"
        % (text, why, r["scale"], r.get("reasons")))


# ---------------------------------------------------------------------------
# P1-4：HARD_WRITE 裸子串导致否定句误判
#
# 修前：`HARD_WRITE` 含单字「改/加/写」，`hard_write_hits` 走裸子串
# `s in text`，「改」命中「修改」→ 否定句里的写动词被当成硬写动作，
# `effective_hard_write` 非空 → 短路 readonly 语境分支。
# 修复：HARD_WRITE 移除单字「改/加/写」（_word_hit 对中文单字等价裸子串，
# 换 _word_hit 无效），统一走 _word_hit 整词（对双字词等价）。
# 写判定由 write_hits（WRITE_SIGNALS 含单字）兜住，真实写动作不受影响。
# ---------------------------------------------------------------------------

# HARD_WRITE 不得含单字「改/加/写」——它们会裸子串命中「修改/增加/写入」。
HARD_WRITE_FORBIDDEN_SINGLE = ("改", "加", "写")

# 否定句里这些双字/复合写动词不得被 HARD_WRITE 命中（修前单字裸子串会命中）。
P1_4_NEGATED_WRITE = [
    "不要修改任何文件",
    "不要改动任何代码",
    "不要增加新功能",
    "不要写入任何内容",
]


@pytest.mark.parametrize("text", P1_4_NEGATED_WRITE,
                         ids=P1_4_NEGATED_WRITE)
def test_p1_4_negated_write_no_hard_write_hit(text):
    """否定句里的「修改/改动/增加/写入」不得被 HARD_WRITE 命中。

    修前：单字「改/加/写」裸子串命中 → hard_write_hits 非空。
    修后：HARD_WRITE 无单字，双字词不在表内 → hard_write_hits 为空。
    """
    # 复算 classify_scale 内部的 hard_write_hits（与源码同表）。
    hard_write = ("实现", "开发", "重构", "创建", "新建", "删除",
                  "修复", "迁移", "升级", "替换", "接入", "配置")
    hits = [s for s in hard_write if wf._word_hit(s, text)]
    assert hits == [], (
        "「%s」被 HARD_WRITE 命中 %s（应空）；单字改/加/写不得入表"
        % (text, hits))


@pytest.mark.parametrize("text", P1_4_NEGATED_WRITE,
                         ids=P1_4_NEGATED_WRITE)
def test_p1_4_negated_write_not_light_by_default(text):
    """否定句不得落 light_by_default（「未命中写信号」兜底）。

    修前因单字裸子串命中 write_hits，却 effective_hard_write 被 explain_only
    吞掉，最终落 light——这是 P1-4 的破坏形态。修后 write_hits 仍含「改」
    （WRITE_SIGNALS 单字），但不再被 HARD_WRITE 短路，判定走正常路径。
    """
    r = wf.classify_scale(text)
    # 不得是「未命中任何写动作信号」兜底——那才是 P1-4 要修的误判。
    joined = " ".join(r.get("reasons", []))
    assert "未命中任何写动作信号" not in joined, (
        "「%s」落 light_by_default（%s）；reasons=%s"
        % (text, "P1-4 误判", r.get("reasons")))


P1_4_REAL_WRITE = [
    ("修改登录逻辑", "「修改」是真实写动作 → 不得判 readonly"),
    ("增加异常恢复逻辑", "「增加」是真实写动作 → 不得判 readonly"),
    ("实现写入审计日志", "「写入」是真实写动作 → 不得判 readonly"),
]


@pytest.mark.parametrize("text,why", P1_4_REAL_WRITE,
                         ids=[t for t, _ in P1_4_REAL_WRITE])
def test_p1_4_real_write_still_write(text, why):
    """真实写动作（修改/增加/写入）不得因移除单字而被误判 readonly。"""
    r = wf.classify_scale(text)
    assert r["scale"] != "readonly", (
        "「%s」被判 readonly（%s）；reasons=%s"
        % (text, why, r.get("reasons")))


# ---------------------------------------------------------------------------
# 64-hex 密钥语义：Python _key_bytes 与 Node parseKey 必须同语义
#
# 修前：Python 非 64-hex 用 raw.strip()（原始字节），Node 用 utf8 解码后 trim。
# 含非 ASCII 的密钥两侧字节不同 → 签名/验签不一致。
# 修复：统一为非 64-hex 一律 utf8 解码后 strip。
# ---------------------------------------------------------------------------

def test_key_bytes_non_hex_uses_utf8_strip():
    """非 64-hex 密钥：utf8 解码后 strip，与 Node parseKey 同语义。"""
    raw = "  my-secret-key  ".encode("utf-8")
    assert wf._key_bytes(raw) == b"my-secret-key"


def test_key_bytes_non_hex_unicode_stripped_as_utf8():
    """含非 ASCII 的密钥按 utf8 字节 strip（非 raw 字节 strip）。"""
    raw = "\t密钥-abc\n".encode("utf-8")
    assert wf._key_bytes(raw) == "密钥-abc".encode("utf-8")


def test_key_bytes_non_hex_fullwidth_space_stripped_like_node():
    """全角空白 U+3000：Node String.trim() 会去掉，Python 须 utf8 解码后 strip 对齐。

    修前 raw.strip() 只去 ASCII 空白，U+3000 的 utf8 字节残留 → 与 Node 不等价。
    """
    raw = "\u3000secret\u3000".encode("utf-8")
    # Node: Buffer.from(raw.trim(), 'utf8') → b'secret'
    assert wf._key_bytes(raw) == b"secret"


def test_key_bytes_64hex_still_hex():
    """64-hex 仍走 bytes.fromhex（回归锚）。"""
    raw = ("a" * 64).encode("utf-8")
    assert wf._key_bytes(raw) == bytes.fromhex("a" * 64)


# ---------------------------------------------------------------------------
# unknown 兜底：_load_installed_domains 异常返回全集（与 zcode_expert_system 同）
#
# 修前：异常返回 set()（空集），zcode_expert_system 返全集 32。
# 修复：统一为全集（更安全向后兼容）。
# ---------------------------------------------------------------------------

def test_load_installed_domains_fallback_is_full_set(monkeypatch):
    """注册表不可读时返回全集（非空集），与 zcode_expert_system 兜底同义。"""
    import zcode_dev_workflow as _wf

    def _boom(host=None):
        raise RuntimeError("registry broken")

    # installed_domains 模块导入失败 → 走 except 分支
    import builtins
    real_import = builtins.__import__

    def _fake_import(name, *args, **kwargs):
        if name == "installed_domains":
            raise ImportError("no module")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _fake_import)
    got = _wf._load_installed_domains()
    assert got, "异常兜底不得返回空集（空集会让 workflow_applicable_for 误放行）"
    # 全集应覆盖 categories.json 的全部领域
    import json
    cats_path = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "config", "categories.json")
    with open(cats_path, encoding="utf-8") as f:
        cats = list(json.load(f).keys())
    assert got == set(cats), "兜底应等于全集 %d，实际 %d" % (len(cats), len(got))


# ---------------------------------------------------------------------------
# 分诊结果结构契约
# ---------------------------------------------------------------------------

def test_triage_result_shape():
    r = wf.classify_scale("实现用户登录接口", file_count=6)
    for key in ("scale", "label", "reasons", "trim", "ratchet"):
        assert key in r, "分诊结果缺字段 %s" % key
    assert r["ratchet"] == "规模只能升级不能降级"


def test_file_count_drives_scale():
    assert wf.classify_scale("调整文案", file_count=1)["scale"] == "light"
    assert wf.classify_scale("实现登录功能", file_count=8)["scale"] == "medium"
    assert wf.classify_scale("实现登录功能", file_count=20)["scale"] == "large"


def test_empty_input_does_not_crash():
    r = wf.classify_scale("")
    assert r["scale"] in ("readonly", "light")


def test_none_input_does_not_crash():
    r = wf.classify_scale(None)
    assert r["scale"] in ("readonly", "light")


# ---------------------------------------------------------------------------
# N-03：零宽/不可见字符不得绕过信号词匹配
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "修​复登录 bug",      # ZWSP 拆开「修复」
    "修﻿复登录 bug",      # BOM
    "修­复登录 bug",      # 软连字符
    "​修复登录 bug",      # 前置零宽
])
def test_zero_width_chars_do_not_bypass_bug_detection(text):
    """N-03：零宽字符插入信号词中间时，不得绕过 Bug 判定。

    修前：「修\\u200b复登录 bug」因「修复」被切成「修」「复」，
    写动作信号漏判 → 误落 readonly，整条根因流程被跳过。
    """
    r = wf.classify_scale(text)
    assert r["scale"] == "bug", (
        "零宽字符绕过了 Bug 判定：「%r」实际 %s" % (text, r["scale"]))


# ---------------------------------------------------------------------------
# 批次 1：元语言 / 意图 / 修复自证
# ---------------------------------------------------------------------------

EXPLAIN_META_TASKS = [
    "说明 Bug 与失败的区别",
    "解释一下 Bug 与失败的区别",
    "说明修复流程",
    "只读说明轻量任务流程，包括 Bug/失败场景",
    "说明 “Bug/失败” 的判定",
    "讲解一下失败场景的判定标准",
]


@pytest.mark.parametrize("text", EXPLAIN_META_TASKS)
def test_explain_meta_tasks_are_readonly(text):
    """说明/解释类任务不得因为提到 Bug/失败而被判 Bug。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "「%s」被判 %s（应 readonly）；reasons=%s"
        % (text, r["scale"], r.get("reasons")))


@pytest.mark.parametrize("text", [
    "修复 README 里的错别字",
    "修正文档里的错别字",
])
def test_fix_without_fault_signal_not_bug(text):
    """只有修复动词、没有第二个故障信号时，不得自证成 Bug。"""
    r = wf.classify_scale(text)
    assert r["scale"] != "bug", (
        "「%s」仅命中修复动词却被判 Bug；reasons=%s"
        % (text, r.get("reasons")))


def test_quoted_real_object_still_detected_as_bug():
    """引号里是真实故障对象时，元语言清洗不得把 Bug 吞掉。"""
    r = wf.classify_scale('修复「登录页」白屏')
    assert r["scale"] == "bug", (
        "引号内真实故障对象被清洗后漏判 Bug；reasons=%s" % r.get("reasons"))


# ---------------------------------------------------------------------------
# P1-5：现象词逐词名词化判定——同句真故障不得被名词化的兄弟词连带清掉
# ---------------------------------------------------------------------------

def test_p1_5_nominal_sibling_does_not_clear_real_fault():
    """「白屏了」是真故障，「失败率」里「失败」被用作名词——不得连带清掉白屏。

    修前：`_phenomenon_as_nominal` 全局判定，任一 phenomenon 词名词化即返回
    True，于是 `phenomenon_backed` 把同句的白屏也清掉 → 判 light 而非 bug。
    """
    r = wf.classify_scale("线上白屏了，同时统计失败率")
    assert r["scale"] == "bug", (
        "同句真故障「白屏了」被名词化的「失败率」连带清掉；scale=%s；reasons=%s"
        % (r["scale"], r.get("reasons")))


def test_p1_5_pure_nominal_still_not_bug():
    """反例（保护）：纯名词化的现象词不得被判 Bug——逐词判定不得矫枉过正。

    「统计失败率」里「失败」后跟「率」是名词用法，且无完成态旁证 → 不判 Bug。
    """
    r = wf.classify_scale("统计失败率")
    assert r["scale"] != "bug", (
        "纯名词化现象词被误判为 Bug；scale=%s；reasons=%s"
        % (r["scale"], r.get("reasons")))


# ---------------------------------------------------------------------------
# P1-6：STRONG_BUG 移除动作/概念词 + pure_signal 用 independent_strong
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "排查方案的风险",
    "根因分析方法论",
])
def test_p1_6_action_concept_words_not_bug(text):
    """「排查/根因」是动作/概念词，不是完成态故障——不得判 Bug。

    修前：STRONG_BUG 含「排查/定位/根因」，且 pure_signal 用未过滤的
    strong_hits，于是「排查方案的风险」被判 Bug。
    """
    r = wf.classify_scale(text)
    assert r["scale"] != "bug", (
        "「%s」含动作/概念词被误判为 Bug；scale=%s；reasons=%s"
        % (text, r["scale"], r.get("reasons")))


def test_p1_6_continuous_state_word_still_bug():
    """反例（保护）：持续态词「一直」在故障陈述里仍须判 Bug。

    「内存一直涨」是典型纯现象陈述，移除「排查/定位/根因」不得波及「一直」。
    """
    r = wf.classify_scale("内存一直涨")
    assert r["scale"] == "bug", (
        "持续态词「一直」被误删导致漏判 Bug；scale=%s；reasons=%s"
        % (r["scale"], r.get("reasons")))


# ---------------------------------------------------------------------------
# P1-6 回归修复：排查/定位/诊断 + 故障宾语 → 判 Bug
# ---------------------------------------------------------------------------

TROUBLESHOOT_BUG = [
    "排查华为交换机 VLAN 故障",
    "排查数据库连接池耗尽",
    "定位慢查询",
    "排查性能问题",
    "排查卡顿",
    "定位性能瓶颈",
]

TROUBLESHOOT_NOT_BUG = [
    "排查方案的风险",
    "根因分析方法论",
    "写一份故障排查手册",
    "整理一下排查思路",
]


@pytest.mark.parametrize("text", TROUBLESHOOT_BUG, ids=TROUBLESHOOT_BUG)
def test_troubleshoot_object_is_bug(text):
    """排查/定位/诊断 + 故障宾语 → 必须判 Bug（P1-6 回归修复）。"""
    got = wf.classify_scale(text)["scale"]
    assert got == "bug", "%r 被判 %s（应 bug）" % (text, got)


@pytest.mark.parametrize("text", TROUBLESHOOT_NOT_BUG, ids=TROUBLESHOOT_NOT_BUG)
def test_troubleshoot_non_fault_not_bug(text):
    """排查/定位 后不是故障宾语 → 不得判 Bug（P1-6 原目标保持）。"""
    got = wf.classify_scale(text)["scale"]
    assert got != "bug", "%r 被判 %s（不应 bug）" % (text, got)


# ---------------------------------------------------------------------------
# P0-A（2026-12-08 复核）：实施类写任务不得因宾语含只读词被判 readonly
#
# 修前实测：20 个明确写任务里 15 个判 readonly——`构建代码审查系统`
# `搭建诊断平台` `训练评估模型` 等。根因：只读短路只检查 12 个 HARD_WRITE
# 动词，而判写主表 WRITE_SIGNALS 有 60+ 词。readonly 会跳过 S1-S8 全部门禁，
# 方向是 fail-open。
#
# 修法：短路判据改为 _strong_write_hits（逐处剥离名词化与否定语境）。
# 下表的宾语刻意含只读词（审查/诊断/分析/评估/记录…），锁定「动词是动作
# 时宾语里的只读词不得劫持整句」。
# ---------------------------------------------------------------------------

P0A_WRITE_TASKS_WITH_READONLY_NOUN = [
    "构建一个代码审查系统",
    "搭建诊断平台",
    "做一套评估体系",
    "设计一个日志分析服务",
    "开发一个审计工具",
    "实现一个排查助手",
    "生成日报分析报表",
    "导出审查记录",
    "跑一次性能分析",
    "训练一个评估模型",
    "写一个代码审查脚本",
    "优化日志分析流程",
    "新增审计日志模块",
    "补齐诊断接口",
    "封装一个分析工具",
    "重构评审服务",
    "上线评估平台",
    "部署审查网关",
    "接入诊断系统",
    "配置监控分析规则",
]


@pytest.mark.parametrize("text", P0A_WRITE_TASKS_WITH_READONLY_NOUN,
                         ids=P0A_WRITE_TASKS_WITH_READONLY_NOUN)
def test_p0a_write_task_with_readonly_noun_not_readonly(text):
    """明确写任务不得因宾语含只读词被判 readonly（P0-A）。"""
    r = wf.classify_scale(text, file_count=10)
    assert r["scale"] != "readonly", (
        "「%s」被判 readonly——只读短路漏掉了实施类动词；reasons=%s"
        % (text, r.get("reasons")))


def test_p0a_strong_write_hits_strip_nominal_and_negation():
    """_strong_write_hits 的逐处判定契约（P0-A 的核心）。"""
    assert wf._strong_write_hits("搭建诊断平台") == ["搭建"]
    # 名词化：搭建方案 / 这个设计
    assert wf._strong_write_hits("帮我看看这个搭建方案合理吗") == []
    assert wf._strong_write_hits("分析这个模块并设计提高准确率") == []
    # 否定：不要修改 / 禁止删除
    assert wf._strong_write_hits("不要修改任何文件") == []
    assert wf._strong_write_hits("禁止删除流程") == []
    # 量词形态：设计一个 X 是动作，而「设计思路」不是
    assert "设计" in wf._strong_write_hits("设计一个日志分析服务")
    assert wf._strong_write_hits("这个方案的设计思路是什么") == []
    # 单字动词只在量词/一下形态算动作；裸「怎么改 X」保持只读
    assert "写" in wf._strong_write_hits("写一个代码审查脚本")
    assert "改" in wf._strong_write_hits("改一下这个配置")
    assert wf._strong_write_hits("分析一下怎么改这个配置") == []


P0A_READONLY_CONTRACT = [
    "帮我看看这个搭建方案合理吗",
    "帮我看看这个建设方案合理吗",
    "搭建方案是什么",
    "分析这个模块并设计提高准确率",
    "有哪些部署方式",
    "删除流程是什么",
    "应急响应预案帮我评估一下",
]


@pytest.mark.parametrize("text", P0A_READONLY_CONTRACT,
                         ids=P0A_READONLY_CONTRACT)
def test_p0a_readonly_contract_not_regressed(text):
    """P0-A 修复不得反向劣化既有只读契约。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "「%s」应保持 readonly，实际 %s；reasons=%s"
        % (text, r["scale"], r.get("reasons")))


# ---------------------------------------------------------------------------
# 对抗验证回归钉子（2026-12-08）：只读词表/强动作表扩充引入的五类回归
#
# 这五类都是**修 P0-A 时新引入**的，且前四类方向是 fail-open（把写任务或
# 评审请求判错）。每条给出「修前」的实际错误结论，钉住不再复发。
# ---------------------------------------------------------------------------

ADVERSARIAL_MUST_NOT_BE_READONLY = [
    # ① 动宾结构被当名词化（`删除文档` 因「文档」在后缀表而被豁免）
    "审阅完就删除文档",
    # ⑥ 只读词 + 然后 + 动宾（`生成方案` 因「方案」在后缀表而被豁免）
    "审阅完，然后生成方案",
    # 多层定语：`优化日志分析流程` 的「日志」只是中间一层
    "优化日志分析流程",
    # 量词通道 + 实施对象中心词
    "做一套评估体系",
]


@pytest.mark.parametrize("text", ADVERSARIAL_MUST_NOT_BE_READONLY,
                         ids=ADVERSARIAL_MUST_NOT_BE_READONLY)
def test_adversarial_write_tasks_not_readonly(text):
    """写任务不得因宾语恰好是后缀词而被判 readonly。"""
    r = wf.classify_scale(text, file_count=10)
    assert r["scale"] != "readonly", (
        "「%s」被判 readonly（动宾被误当名词化）；reasons=%s"
        % (text, r.get("reasons")))


ADVERSARIAL_MUST_BE_READONLY = [
    # ② 强动作词作定语（`部署架构是什么` 修前被判 large）
    "部署架构是什么",
    "启动参数是什么",
    # ③ 强动作词出现在名词短语里
    "分析这条 SQL 的执行计划有什么问题",
    "评估一下回滚的风险",
    # ⑤ 量词通道 + 只读宾语（修前被判 light/medium）
    "做一下分析",
    "写一下评审意见",
]


@pytest.mark.parametrize("text", ADVERSARIAL_MUST_BE_READONLY,
                         ids=ADVERSARIAL_MUST_BE_READONLY)
def test_adversarial_review_requests_stay_readonly(text):
    """评审/问句不得因含强动作词而被升级为实施任务。"""
    r = wf.classify_scale(text)
    assert r["scale"] == "readonly", (
        "「%s」应为 readonly，实际 %s；reasons=%s"
        % (text, r["scale"], r.get("reasons")))


def test_negation_clause_consistent_with_or_without_comma():
    """④ 否定句带不带逗号结论必须一致（修前带逗号 light、不带 readonly）。"""
    with_comma = wf.classify_scale("分析一下，不要合并这两个分支")["scale"]
    without = wf.classify_scale("分析一下不要合并这两个分支")["scale"]
    assert with_comma == without == "readonly", (with_comma, without)


def test_predicate_lead_disambiguates_verb_object_from_attributive():
    """动词前是衔接词（就/然后/再…）时为谓语，后缀词是宾语而非中心词。

    直接测 `_is_nominal_occurrence`：这是判别的所在层（整句最终走分句通道
    判 medium，不经过强动作表，所以不能断言 `_strong_write_hits`）。
    """
    t = "审阅完就删除文档"
    pos = t.index("删除")
    assert wf._is_nominal_occurrence(t, pos, "删除") is False, (
        "「删除文档」是动宾结构，不得被后缀词「文档」豁免为名词化")
    t2 = "删除流程是什么"
    assert wf._is_nominal_occurrence(t2, 0, "删除") is True, (
        "「删除流程」是名词短语，应保持名词化豁免")


def test_attributive_requires_focus_after_head_noun():
    """定语成立要求中心词后紧跟疑问焦点或句尾，否则动词仍是谓语。"""
    assert wf._strong_write_hits("优化日志分析流程") == ["优化"]
    assert wf._strong_write_hits("部署架构是什么") == []


def test_triage_wording_distinguishes_uninstalled_from_non_workflow_domain(tmp_path, monkeypatch):
    """`工作流适配：否` 必须区分「不在适配域」与「在适配域但未安装」。

    对抗验证实测的回归：只装 legal-compliance 时，`重构支付模块的架构` 被打印成
    「backend-architecture ∉ 6 适配域」——这是错的（它属于适配域），会误导老板去
    改任务，而正确动作是补装该领域。
    """
    import io, os, contextlib, json
    home = tmp_path / "home"
    reg_dir = home / ".zcode" / "expert-system"
    reg_dir.mkdir(parents=True)
    (reg_dir / "installed-domains.json").write_text(
        json.dumps({"version": "3.4.3", "host": "zcode",
                    "domains": ["legal-compliance"]}), encoding="utf-8")
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(home))
    monkeypatch.setenv("HOMEDRIVE", home.drive or "C:")
    monkeypatch.setenv("HOMEPATH", str(home)[len(home.drive):])
    # scripts/ 由 _load_installed_domains 惰性加入 sys.path；先调一次让它就位，
    # 再失效缓存（不自己插路径——那会掩盖被测代码的导入缺陷）。
    wf._load_installed_domains()
    import installed_domains as _idm
    _idm.invalidate_installed_domains()

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        wf._main(["zcode_dev_workflow.py", "triage",
                  "重构支付模块的架构", "--files", "10"])
    out = buf.getvalue()
    assert "backend-architecture ∉ 6 适配域" not in out, out
    assert "属于 6 适配域" in out and "未安装" in out, out

    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
        wf._main(["zcode_dev_workflow.py", "triage",
                  "审查劳动合同的法律风险", "--files", "2"])
    out2 = buf2.getvalue()
    assert "legal-compliance ∉ 6 适配域" in out2, out2


# ---------------------------------------------------------------------------
# 复核抓到的三处回归（2026-12-08 晚，用 HEAD 版本逐句对比得出）
# ---------------------------------------------------------------------------

QUESTION_FORM_REQUESTS = [
    # 纯信息问句：含强动作词但作定语 → 必须只读（HEAD 也是只读，中途被我改成 medium）
    "统一身份认证是什么",
    "执行计划怎么写",
    "启动参数有哪些",
    "优化建议有哪些",
]


@pytest.mark.parametrize("text", QUESTION_FORM_REQUESTS,
                         ids=QUESTION_FORM_REQUESTS)
def test_question_form_not_upgraded_to_write(text):
    """疑问句里的写动作若是定语用法，不得升级为实施任务。

    复核实测：`统一身份认证是什么` 在 HEAD 是 readonly，我扩充定语表后变成
    medium——因为「身份」后面还有「认证」（复合名词）时被判成谓语。
    """
    r = wf.classify_scale(text, file_count=10)
    assert r["scale"] == "readonly", (
        "「%s」应判只读（疑问焦点 + 定语用法），实际 %s；reasons=%s"
        % (text, r["scale"], r.get("reasons")))


def test_compound_attributive_head_noun():
    """复合中心词（身份认证 / 参数配置）仍算定语，不因第二段而判谓语。"""
    assert wf._is_attributive_occurrence("统一身份认证是什么", 0, "统一") is True
    # 多层定语（日志 + 分析流程）仍判谓语，保住 P0-A 的写任务
    assert wf._is_attributive_occurrence("优化日志分析流程", 0, "优化") is False


def test_single_char_verb_as_question_focus():
    """单字写动词紧接疑问标记 / 位于句尾时是疑问焦点，不是动作。"""
    assert wf._is_attributive_occurrence("执行计划怎么写", 6, "写") is True


def test_attributive_write_tasks_still_detected():
    """定语修复不得把真实写任务吞掉（P0-A 目标不能回退）。"""
    for text in ("构建一个代码审查系统", "搭建诊断平台", "优化日志分析流程",
                 "部署审查网关", "审阅完就删除文档"):
        r = wf.classify_scale(text, file_count=10)
        assert r["scale"] != "readonly", (
            "「%s」是写任务，不得判 readonly；reasons=%s" % (text, r.get("reasons")))
