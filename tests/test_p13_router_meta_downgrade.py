"""P2-2：路由「元语境」短语降置信——讨论路由机制本身不等于网络工程任务。

背景（2026-12-01 网络工程师复核后修订）：
- 初版把「路由策略/路由分类/路由机制/路由算法」当**无条件** cap，实测把
  「BGP 路由策略调整」「静态路由策略」「BGP 路由算法选路原则」等真实网络
  任务从 0.75~1.0 压到 0.45（假阳性 100%）。
- 现分两档：强元语境词（两轴路由/专家体系/路由准确率/路由误判/词元路由）
  直接 cap；弱词（路由机制/路由算法/路由策略/路由分类）**需与元语境上下文词
  共现**才 cap。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import zcode_expert_system as zes  # noqa: E402


def _route(text):
    return zes.zcode_expert_system(text, persist=False)


# --- 强元语境词：无条件 cap ------------------------------------------------

def test_strong_meta_phrase_caps_confidence():
    """「两轴路由」是插件自造词，命中即压到 ≤0.45 并强制精判。"""
    r = _route("给我们团队讲讲专家体系的两轴路由机制是怎么工作的，只做说明。")
    assert r["confidence"] <= 0.45, r
    assert r["semantic_selection_required"] is True, r


def test_strong_phrase_forces_recheck_even_without_candidates():
    """强元语境词即使候选为空，也必须显式要求主控复核。"""
    r = _route("解释一下词元路由")
    assert r["semantic_selection_required"] is True, r


# --- 弱词：需共现才 cap ----------------------------------------------------

def test_weak_phrase_with_plugin_context_caps():
    """弱词 + 插件语境（准确率）→ 仍 cap。"""
    r = _route("分析插件路由策略的准确率")
    assert r["confidence"] <= 0.45, r


def test_weak_phrase_with_expert_context_caps():
    """弱词 + 「专家体系」→ 仍 cap。"""
    r = _route("专家体系的路由分类")
    assert r["confidence"] <= 0.45, r


# --- 真实网络任务：不得被误伤 ----------------------------------------------

def test_bgp_route_policy_not_downgraded():
    """BGP 路由策略（route-policy）是真实网络配置任务，不得被 cap。"""
    r = _route("配置 BGP 路由策略实现 AS 路径过滤")
    assert r["confidence"] > 0.45, r
    assert r["category"] == "network-engineering", r


def test_static_route_policy_not_downgraded():
    """「静态路由策略」不得被元语境规则误伤。"""
    r = _route("静态路由策略")
    assert r["confidence"] > 0.45, r


def test_ospf_routing_mechanism_not_downgraded():
    """「分析 OSPF 的路由机制」是真实网络任务，不得被 cap。"""
    r = _route("分析 OSPF 的路由机制")
    assert r["confidence"] > 0.45, r
    assert r["category"] == "network-engineering", r


def test_ospf_routing_task_not_downgraded():
    """真实网络任务（OSPF/静态路由）保持原判定。"""
    r = _route("配置 OSPF 路由和静态路由")
    assert r["confidence"] > 0.45, r
    assert r["category"] == "network-engineering", r


def test_router_device_task_not_downgraded():
    """「路由器怎么配置」不是元语境，保持原判定。"""
    r = _route("路由器怎么配置")
    assert r["confidence"] >= 0.5, r
    assert r["category"] == "network-engineering", r
