"""MCP 语境分派与分类噪声回归（2026-12-09 老板实测反馈）。

三类真实问题：

1. 「重启后 MCP 全没、之前添加的模型也没了，需要恢复配置」
   只命中一个关键词 `mcp`。旧判据 `weak_single = top_score<=1.0` 只覆盖
   2 字词，而 3 字符 ASCII 的权重是 1.5 → 单一个 "MCP" 给出 0.75 置信度，
   直接派给「MCP 构建器」。**老板裁定：配置/接入/恢复类 MCP 任务只路由到
   DevOps 自动化师**（devops-operations），MCP 仅是技术对象，不决定领域。

2. 「接入 @modelcontextprotocol/server-filesystem 文件系统服务」
   无精确关键词命中，token_overlap 兜底被法务描述里的「文件」劫持成
   legal-compliance。修法：把「文件/用户」等跨域泛化词降权（STOP_TOKENS），
   并把绝对分 < 0.08 的 token_overlap 视为无信号（默认域 + 0 置信）。

3. MCP **开发**类任务（搭建/开发/构建…）仍应归 agent-governance，
   不能被运维路由抢走。
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import zcode_expert_system as zes  # noqa: E402


def _ev(text):
    return zes.classify_task_with_evidence(text)


# --- 老板裁定：MCP 配置/接入/恢复 → devops-operations ----------------------

@pytest.mark.parametrize("text", [
    "重启后 MCP 全没、之前添加的模型也没了，需要恢复配置",
    "把 codegraph 的 stdio 配置接入本地 ZCode MCP",
    "接入 tavily 搜索 MCP 服务",
    "接入 @modelcontextprotocol/server-filesystem 文件系统服务",
])
def test_mcp_ops_context_routes_to_devops(text):
    cat, conf, _alts, detail = _ev(text)
    assert cat == "devops-operations", (text, cat)
    assert detail.get("evidence") == "mcp_ops_context", (text, detail)
    assert conf >= 0.5, "MCP+运维语境应允许直接派发：%r" % conf
    assert detail.get("weak_single") is False, (text, detail)


def test_mcp_ops_task_dispatches_devops_implementer():
    """老板要求：这类任务要真的派到 DevOps 自动化师，而不是只改分类名。"""
    import zcode_dev_workflow as wf

    plan = wf.build_dispatch_plan(
        "重启后 MCP 全没、之前添加的模型也没了，需要恢复配置")
    assert not plan.get("blocking"), plan.get("blocking")
    roles = [d.get("role") for d in plan.get("dispatches") or []]
    assert "implementer" in roles, roles

    r = zes.zcode_expert_system(
        "重启后 MCP 全没、之前添加的模型也没了，需要恢复配置", persist=False)
    assert r["category"] == "devops-operations", r["category"]
    assert r["selected_expert"]["name"] == "DevOps 自动化师", (
        r["selected_expert"])


# --- MCP 开发类语境仍归 agent-governance ----------------------------------

@pytest.mark.parametrize("text", [
    "搭建 MCP 服务",
    "开发一个 MCP server",
    "用 MCP 构建一个工具服务",
])
def test_mcp_dev_context_stays_agent_governance(text):
    cat, _conf, _alts, detail = _ev(text)
    assert cat == "agent-governance", (text, cat)
    assert detail.get("evidence") != "mcp_ops_context", (text, detail)
    assert detail.get("weak_single") is False, (text, detail)


# --- 裸 MCP（无语境）：仍是弱证据，阻断澄清 -------------------------------

def test_bare_mcp_is_still_weak():
    _cat, conf, _alts, detail = _ev("MCP")
    assert detail.get("weak_single") is True, detail
    assert conf <= 0.5, conf


# --- token_overlap 低分：不再冒充领域 --------------------------------------

@pytest.mark.parametrize("text", [
    "设计一个推荐算法",
    "修复用户上传头像失败的 bug",
    "优化一下首页加载速度",
])
def test_low_score_token_overlap_falls_back_to_default(text):
    cat, conf, alts, detail = _ev(text)
    assert cat == zes.DEFAULT_CATEGORY, (text, cat)
    assert conf == 0.0, (text, conf)
    assert detail.get("below_threshold") is True, (text, detail)
    assert not alts, (text, alts)


def test_exact_keyword_high_conf_unaffected():
    """阈值只作用于 token_overlap 兜底；精确关键词命中的高分不受影响。"""
    cat, conf, _alts, detail = _ev("配置 nginx 反向代理")
    assert cat == "devops-operations", cat
    assert detail.get("evidence") == "exact_keyword", detail
    assert conf >= 0.75, conf
