"""weak_single 精化：单强词 + 域内语境共现 → 解除硬阻断（仅 network-engineering）。

背景（2026-12-01 网络工程师复核）：
`_keyword_weight` 按字符数计权（≤2 字 =1.0），而 weak_single 前置是 top_score<=1.0
→ 结构上等价「ASCII 缩写天生豁免、中文双字词天生受罚」。实测「静态路由」
「路由协议」「路由器」「路由表」等标准网络任务全被 blocked_low_confidence 硬阻断。

修法：白名单（本域哪些 2 字词可单独作强证据）× 域内语境共现（解决「路由」与
前端/模型路由同形）。**只解除硬阻断**：confidence 仍封顶 0.5，B2 初衷完整保留。

反例必须保持阻断：裸「路由」（无语境）、「交换生申请」、「接口/权限/调试」等
非白名单词，行为逐字节不变。
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import zcode_expert_system as zes  # noqa: E402


def _ev(text):
    cat, conf, _alts, detail = zes.classify_task_with_evidence(text)
    return cat, conf, detail


# --- 正例：应解除阻断（conf 仍 0.5，weak_single=False） ---------------------

@pytest.mark.parametrize("text", [
    "静态路由",
    "配置静态路由",
    "静态路由与浮动路由区别",
    "路由配置",
    "策略路由",
    "路由协议",
    "路由表里没有默认路由",
    "路由器",
    "路由汇总",
    "路由重分发",
    "静态路由策略",
    "路由策略表怎么配",
    "交换机端口镜像",
])
def test_strong_single_keyword_unblocked(text):
    cat, conf, detail = _ev(text)
    assert cat == "network-engineering", (text, cat)
    assert detail.get("weak_single") is False, (text, detail)
    assert detail.get("single_strong") is True, (text, detail)
    # B2 保全：仍封顶 0.5，不进高置信区
    assert conf == 0.5, (text, conf)


def test_unblocked_still_requires_semantic_recheck():
    """解除硬阻断 ≠ 解除复核：semantic_selection_required 必须仍为 True。"""
    r = zes.zcode_expert_system("静态路由", persist=False)
    assert r["semantic_selection_required"] is True, r


# --- 反例：必须保持阻断（行为逐字节不变） ----------------------------------

def test_bare_router_still_weak():
    """裸「路由」无域内语境 → 与前端路由/模型路由同形，保持阻断。"""
    cat, conf, detail = _ev("路由")
    assert cat == "network-engineering", cat
    assert detail.get("weak_single") is True, detail
    assert detail.get("single_strong") is False, detail


@pytest.mark.parametrize("text,cat", [
    ("交换生申请", "network-engineering"),
    ("交换数据格式", "network-engineering"),
])
def test_homograph_exchange_still_weak(text, cat):
    """「交换」的同形异义（交换生/交换数据）无域内语境 → 保持阻断。"""
    c, _conf, detail = _ev(text)
    assert c == cat, (text, c)
    assert detail.get("weak_single") is True, (text, detail)


@pytest.mark.parametrize("text", [
    "帮我处理一下这个接口",
    "权限",
    "调试这段 Python 代码",
])
def test_non_whitelisted_single_still_weak(text):
    """非白名单 2 字词（接口/权限/调试）不受豁免影响。"""
    _cat, _conf, detail = _ev(text)
    assert detail.get("weak_single") is True, (text, detail)
    assert detail.get("single_strong") is False, (text, detail)


# --- 回归对照：既有行为不得变化 --------------------------------------------

@pytest.mark.parametrize("text,expect_conf", [
    ("BGP", 0.75),
    ("OSPF", 1.0),
    ("配置 BGP 路由策略实现 AS 路径过滤", 0.75),
])
def test_ascii_and_multi_keyword_unchanged(text, expect_conf):
    _cat, conf, detail = _ev(text)
    assert detail.get("weak_single") is False, (text, detail)
    assert conf == pytest.approx(expect_conf), (text, conf)


def test_weak_single_original_cases_still_block():
    """既有 B2 用例（招聘/预算）必须仍被阻断——豁免不得外溢。"""
    for text in ("招聘", "写个招聘启事", "评估一下预算"):
        _cat, _conf, detail = _ev(text)
        assert detail.get("weak_single") is True, (text, detail)
        assert detail.get("single_strong") is False, (text, detail)


# --- 全 32 域扩展：27 域开表后的正例 / 反例 --------------------------------

@pytest.mark.parametrize("text,cat", [
    ("红队演练方案", "security-compliance"),
    ("凭据泄露怎么处置", "security-compliance"),
    ("专利侵权分析", "legal-compliance"),
    ("报销单怎么填", "finance-tax"),
    ("门诊病历书写规范", "healthcare"),
    ("游戏关卡数值怎么调", "game-dev"),
    ("做个配色方案", "design-creative"),
    ("抖音账号涨粉", "marketing-growth"),
    ("商机漏斗转化率低", "sales-customer"),
    ("仓库缺货补货策略", "supply-chain"),
    ("甘特图排期", "project-management"),
    ("客诉响应时限", "customer-support"),
    ("压测 QPS 上不去", "data-testing"),
    ("头显手势追踪", "spatial-computing"),
    ("遥感影像镶嵌", "gis"),
    ("高管战略研讨会", "business-strategy"),
    ("政务信息化项目招标", "government-public"),
    ("技术文档翻译成英文", "language-translation"),
    ("主从复制延迟", "data-database"),
    ("登录态失效", "backend-architecture"),
    ("微调 LoRA 需要多少显存", "ai-llm"),
    ("告警收敛配置", "devops-operations"),
    ("固件烧录失败", "embedded-iot"),
    ("重构订单服务", "engineering-quality"),
    ("酒店客房预订", "business-support"),
])
def test_all_domain_strong_single_unblocked(text, cat):
    """27 域白名单 + 语境共现 → 解除硬阻断（conf 仍 0.5）。"""
    c, conf, detail = _ev(text)
    assert c == cat, (text, c)
    assert detail.get("weak_single") is False, (text, detail)
    assert detail.get("single_strong") is True, (text, detail)
    assert conf == 0.5, (text, conf)


@pytest.mark.parametrize("text", [
    "加密", "合规", "预算", "账单", "理财", "投资", "健康", "养老", "营销",
    "推广", "销售", "报价", "采购", "地图", "导师", "标书", "术语", "页面",
    "表单", "组件", "渲染", "权限", "接口", "模块", "架构", "监控", "日志",
    "报错", "异常", "调试", "发布", "检查", "审查", "冲突", "退货", "旅行",
    "测试", "招聘", "绩效", "面试", "zk", "编排", "配色",
])
def test_excluded_terms_still_block(text):
    """刻意排除的通用词/同形词：单独出现仍 weak_single。"""
    _cat, _conf, detail = _ev(text)
    assert detail.get("weak_single") is True, (text, detail)
    assert detail.get("single_strong") is False, (text, detail)


def test_whitelisted_term_without_context_still_blocks():
    """白名单词但无域内语境 → 仍阻断（豁免不得外溢成高置信）。"""
    for text in ("固件版本", "游戏化", "术语统一", "并购基金", "销售岗位", "投资"):
        _cat, _conf, detail = _ev(text)
        assert detail.get("weak_single") is True, (text, detail)


def test_all_domain_unblocked_still_requires_recheck():
    """解除硬阻断 ≠ 解除复核：抽样域仍须 semantic_selection_required=True。"""
    for text in ("红队演练方案", "报销单怎么填", "微调 LoRA 需要多少显存"):
        r = zes.zcode_expert_system(text, persist=False)
        assert r["semantic_selection_required"] is True, (text, r)
