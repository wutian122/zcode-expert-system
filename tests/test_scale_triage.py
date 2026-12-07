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
