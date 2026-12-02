# -*- coding: utf-8 -*-
"""T-3.1 ~ T-3.6 路由/语义精判改造：未安装领域硬阻断（策略乙）。

覆盖（题目测试要求）：
- domain_not_installed 字段（真实域未装）。
- confidence 封顶 0.45（is_low_confidence 触发）。
- installed_fallback 候选来自已装类。
- routing_warning 文案含中文名 + 安装建议。
- build_dispatch_for_expert 未装专家 ValueError。
- guard 白名单收窄：未装专家 deny、已装专家 allow。
- 注册表缺失 = 全量兼容（load_installed_domains 返回全 32 类 → domain_not_installed=False）。

约束：
- 只 monkeypatch `zcode_expert_system._installed_domains`（已装集合来源），
  不触真实注册表；guard 用例在 tmp_path 沙箱 HOME 下写注册表。
- 仅改动 T-3.1~T-3.6 列出的文件 + 本测试文件。
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(PROJECT_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

import zcode_expert_system  # noqa: E402

CATS = json.loads((PROJECT_ROOT / "config" / "categories.json").read_text(encoding="utf-8"))
EXPERTS = json.loads((PROJECT_ROOT / "config" / "experts.json").read_text(encoding="utf-8"))
if isinstance(EXPERTS, dict):
    EXPERTS = EXPERTS.get("experts", [])

_DATA_WAREHOUSE_TASK = "设计一个数据仓库，建立 ETL 与 SQL 索引优化"   # winner=data-database
_BACKEND_TASK = "设计一个后端 API 接口，支撑高并发"                    # winner=backend-architecture

# data-database（未装）与 frontend-client（已装）各取一名专家
_DATA_EXPERT = next(e["name"] for e in EXPERTS if e.get("category") == "data-database")
_FRONTEND_EXPERT = next(e["name"] for e in EXPERTS if e.get("category") == "frontend-client")


def _patch_installed(monkeypatch, domains):
    """把已装领域集合来源替换为给定集合（不触真实注册表）。"""
    monkeypatch.setattr(
        zcode_expert_system, "_installed_domains",
        lambda: set(domains))


# ===========================================================================
# T-3.1 domain_not_installed / not_installed_category
# ===========================================================================
def test_domain_not_installed_field_true(monkeypatch):
    """真实领域未装 → domain_not_installed=True，保留真实领域名。"""
    _patch_installed(monkeypatch, ["frontend-client"])   # 只装前端
    r = zcode_expert_system.zcode_expert_system(_DATA_WAREHOUSE_TASK, persist=False)
    assert r["domain_not_installed"] is True
    assert r["not_installed_category"] == "data-database"


def test_domain_not_installed_field_false(monkeypatch):
    """已装领域 → domain_not_installed=False，not_installed_category=None。"""
    _patch_installed(monkeypatch, ["data-database", "frontend-client"])
    r = zcode_expert_system.zcode_expert_system(_DATA_WAREHOUSE_TASK, persist=False)
    assert r["domain_not_installed"] is False
    assert r["not_installed_category"] is None


def test_domain_not_installed_distinguishes_no_expert(monkeypatch):
    """domain_not_installed 与 no_expert 语义不同：领域未装时 domain_not_installed=True。"""
    _patch_installed(monkeypatch, ["frontend-client"])
    r = zcode_expert_system.zcode_expert_system(_DATA_WAREHOUSE_TASK, persist=False)
    # 未装领域即使挑不出专家，domain_not_installed 仍为 True（不是 no_expert 的语义）
    assert r["domain_not_installed"] is True


# ===========================================================================
# T-3.2 confidence 封顶 0.45 / installed_fallback
# ===========================================================================
def test_confidence_capped_045_triggers_low_confidence(monkeypatch):
    """未装领域 → confidence=min(conf,0.45) → is_low_confidence 必触发。"""
    _patch_installed(monkeypatch, ["frontend-client"])
    r = zcode_expert_system.zcode_expert_system(_DATA_WAREHOUSE_TASK, persist=False)
    assert r["domain_not_installed"] is True
    assert r["confidence"] <= 0.45, "confidence 必须封顶 0.45，实际 %r" % r["confidence"]
    assert zcode_expert_system.is_low_confidence(
        r["confidence"], r["confidence_detail"]) is True


def test_installed_fallback_recalculates_within_installed(monkeypatch):
    """installed_fallback 候选来自已装类：winner 改为已装备选中得分最高者。"""
    # 精确控制分类：真实 winner=data-database（未装），alternatives 含已装的 backend-architecture
    def fake_classify(task):
        return ("data-database", 0.9,
                ["backend-architecture", "frontend-client"],
                {"evidence": "exact_keyword", "top_score": 2.0, "second_score": 1.0,
                 "margin": 1.0, "abs_score": 2.0, "matched_keywords": ["数据库"],
                 "weak_single": False, "tied": False, "intent": "other",
                 "intent_downgraded": False})
    monkeypatch.setattr(zcode_expert_system, "classify_task_with_evidence", fake_classify)
    _patch_installed(monkeypatch, ["frontend-client", "backend-architecture"])

    r = zcode_expert_system.zcode_expert_system("任意任务", persist=False)
    detail = r["confidence_detail"] or {}
    assert r["domain_not_installed"] is True
    assert r["not_installed_category"] == "data-database"
    assert detail.get("installed_fallback") is True
    assert detail.get("fallback_from") == "data-database"
    # winner 改为已装备选（backend-architecture 在 alternatives 中且已装）
    assert r["category"] == "backend-architecture"
    assert r["confidence"] <= 0.45


def test_installed_fallback_confidence_also_capped(monkeypatch):
    """installed_fallback 候选的 confidence 也封顶 0.45。"""
    def fake_classify(task):
        return ("data-database", 1.0, ["backend-architecture"],
                {"evidence": "exact_keyword", "top_score": 3.0, "second_score": 1.0,
                 "margin": 2.0, "abs_score": 3.0, "matched_keywords": ["数据库"],
                 "weak_single": False, "tied": False, "intent": "other",
                 "intent_downgraded": False})
    monkeypatch.setattr(zcode_expert_system, "classify_task_with_evidence", fake_classify)
    _patch_installed(monkeypatch, ["backend-architecture"])

    r = zcode_expert_system.zcode_expert_system("任意任务", persist=False)
    assert r["confidence"] <= 0.45


def test_no_installed_alternative_sets_no_expert(monkeypatch):
    """无已装备选 → selected_expert=None、no_expert=True、confidence 封顶 0.45。"""
    _patch_installed(monkeypatch, ["frontend-client"])   # data-database 未装且无已装备选
    r = zcode_expert_system.zcode_expert_system(_DATA_WAREHOUSE_TASK, persist=False)
    assert r["domain_not_installed"] is True
    assert r["confidence"] <= 0.45
    # data-database 分类置信度 1.0 但已装集合里没有该类专家可选 → no_expert
    assert r.get("no_expert") is True or r.get("selected_expert") is None


# ===========================================================================
# T-3.3 routing_warning 文案
# ===========================================================================
def test_routing_warning_contains_chinese_name_and_install_hint(monkeypatch):
    """warning 含真实领域中文名 + 建议安装；与既有 warning 并存。"""
    _patch_installed(monkeypatch, ["frontend-client"])
    r = zcode_expert_system.zcode_expert_system(_DATA_WAREHOUSE_TASK, persist=False)
    w = r["routing_warning"] or ""
    cn_name = CATS["data-database"]["name"]      # 数据与数据库
    assert cn_name in w, "routing_warning 必须含真实中文名「%s」，实际：%s" % (cn_name, w)
    assert "未安装" in w
    assert "install.js" in w or "补装" in w, "必须含安装建议"


# ===========================================================================
# T-3.4 build_dispatch_for_expert 未装专家抛 ValueError
# ===========================================================================
def test_build_dispatch_uninstalled_expert_raises(monkeypatch):
    """专家存在但所属领域未装 → ValueError（不静默降级）。"""
    _patch_installed(monkeypatch, ["frontend-client"])   # data-database 未装
    with pytest.raises(ValueError) as ei:
        zcode_expert_system.build_dispatch_for_expert(_DATA_EXPERT, _DATA_WAREHOUSE_TASK)
    msg = str(ei.value)
    assert "未安装" in msg
    assert _DATA_EXPERT in msg


def test_build_dispatch_installed_expert_ok(monkeypatch):
    """已装领域专家 → 正常返回派发单。"""
    _patch_installed(monkeypatch, ["frontend-client"])
    d = zcode_expert_system.build_dispatch_for_expert(_FRONTEND_EXPERT, _BACKEND_TASK)
    assert d["expert_name"] == _FRONTEND_EXPERT
    assert d["status"] == "pending_dispatch"


# ===========================================================================
# 注册表缺失 = 全量兼容
# ===========================================================================
def test_registry_missing_is_full_compat(monkeypatch):
    """load_installed_domains 返回全 32 类（注册表缺失）→ domain_not_installed=False。"""
    import installed_domains
    monkeypatch.setattr(
        installed_domains, "load_installed_domains",
        lambda host=None: set(installed_domains.CATEGORIES))
    # zcode_expert_system._installed_domains 内部延迟 import installed_domains，
    # 这里同时替换 _installed_domains 以走全量路径
    monkeypatch.setattr(
        zcode_expert_system, "_installed_domains",
        lambda: set(installed_domains.CATEGORIES))
    r = zcode_expert_system.zcode_expert_system(_DATA_WAREHOUSE_TASK, persist=False)
    assert r["domain_not_installed"] is False
    assert r["not_installed_category"] is None


# ===========================================================================
# T-3.6 guard 白名单收窄（subprocess 真跑 node）
# ===========================================================================
GUARD = PROJECT_ROOT / "hooks" / "guard-dispatch.mjs"
NODE_MODULE = PROJECT_ROOT / "scripts" / "installed-domains.js"

pytestmark_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="环境无 node，跳过 guard 白名单收窄用例")


def _write_registry(home: Path, host: str, domains):
    """在沙箱 HOME 下写某宿主注册表（只装给定领域）。"""
    if host == "zcode":
        base = home / ".zcode"
    elif host == "claude-code":
        base = home / ".claude"
    else:
        base = home / ".qoder"
    d = base / "expert-system"
    d.mkdir(parents=True, exist_ok=True)
    (d / "installed-domains.json").write_text(
        json.dumps({"version": "3.3.1", "host": host, "domains": list(domains),
                    "updatedAt": "2026-12-02T10:00:00.000Z"}, ensure_ascii=False),
        encoding="utf-8")


def _run_guard(home: Path, log_dir: Path, subagent_type: str):
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["HOMEDRIVE"] = home.drive or "C:"
    env["HOMEPATH"] = str(home)[len(home.drive):] if home.drive else str(home)
    env["ZES_GUARD_MODE"] = "enforce"
    env["ZES_GUARD_LOG_DIR"] = str(log_dir)
    for k in ("QODER_HOME", "QODER_PRODUCT_ID", "CLAUDE_PLUGIN_ROOT",
              "CLAUDE_PROJECT_DIR", "ZCODE_PLUGIN_ROOT", "ZCODE_HOME",
              "ZCODE_SESSION_ID", "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION",
              "ZES_GUARD_HOST"):
        env.pop(k, None)
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Task",
               "tool_input": {"subagent_type": subagent_type}}
    p = subprocess.run(["node", str(GUARD)], input=json.dumps(payload).encode("utf-8"),
                       capture_output=True, env=env, timeout=60)
    decision = None
    if p.stdout.strip():
        try:
            decision = json.loads(p.stdout.decode("utf-8"))["hookSpecificOutput"][
                "permissionDecision"]
        except Exception:
            decision = None
    return p.returncode, decision, p.stdout.decode("utf-8", "replace")


@pytestmark_node
def test_guard_whitelist_narrows_uninstalled_expert(tmp_path):
    """注册表只装 frontend-client → data-database 专家 deny + reason_code=domain_not_installed。"""
    home = tmp_path / "home"
    home.mkdir()
    for host in ("zcode", "claude-code", "qoder"):
        _write_registry(home, host, ["frontend-client"])
    log_dir = tmp_path / "audit"
    log_dir.mkdir()

    rc, decision, out = _run_guard(home, log_dir, _DATA_EXPERT)
    assert decision == "deny", (rc, out)
    rec = json.loads((log_dir / "guard-audit.jsonl").read_text(
        encoding="utf-8").splitlines()[-1])
    assert rec["reason_code"] == "domain_not_installed", rec


@pytestmark_node
def test_guard_whitelist_allows_installed_expert(tmp_path):
    """注册表只装 frontend-client → frontend-client 专家 allow（rc=0、stdout 为空）。"""
    home = tmp_path / "home"
    home.mkdir()
    for host in ("zcode", "claude-code", "qoder"):
        _write_registry(home, host, ["frontend-client"])
    log_dir = tmp_path / "audit"
    log_dir.mkdir()

    rc, decision, out = _run_guard(home, log_dir, _FRONTEND_EXPERT)
    assert rc == 0 and decision is None, (rc, out)
    rec = json.loads((log_dir / "guard-audit.jsonl").read_text(
        encoding="utf-8").splitlines()[-1])
    assert rec["decision"] == "allow", rec
    assert rec["reason_code"] == "whitelist", rec