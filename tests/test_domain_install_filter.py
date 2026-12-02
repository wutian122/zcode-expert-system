# -*- coding: utf-8 -*-
"""T-2.4 / T-2.5 / T-2.6 按领域过滤部署核心。

覆盖：
  - ZCode：domains=["frontend-client"] 时，agents 文件集仅含前端领域
    (manager + 该类 expert)，未选领域不写入；插件缓存 + 用户级双侧过滤。
  - Claude：市场目录 / 旧缓存 agents/ 仅含所选领域。
  - Qoder：AGENTS_DIR 仅含所选领域；skills 目录不嵌 agents 子树（默认）。
  - 注册表缺失 → 32 域全量（向后兼容）。
全部写盘均落在 tmp_path 沙箱，不动真实 ~/.zcode / ~/.claude / ~/.qoder。
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INSTALLER = PROJECT_ROOT / "scripts" / "install.js"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="环境无 node，跳过按领域过滤安装测试"
)

CATS = json.loads((PROJECT_ROOT / "config" / "categories.json").read_text(encoding="utf-8"))
VALID_SLUGS = set(CATS.keys())


def _frontend_files():
    def_ = CATS["frontend-client"]
    files = {f"{def_['manager']}.md"}
    for eid in def_.get("expert_ids", []):
        files.add(f"{eid}.md")
    return files


FRONTEND = _frontend_files()
NON_FRONTEND_MANAGER = "manager-backend-architecture.md"


def _sandbox(tmp_path, monkeypatch):
    """把 HOME / QODER_HOME 都重定向到 tmp_path，绝不写真实用户目录。"""
    home = (tmp_path / "home").resolve()
    home.mkdir()
    qoder = home / ".qoder"
    qoder.mkdir(parents=True, exist_ok=True)

    drive = home.drive or "C:"
    for key, value in (
        ("HOME", str(home)),
        ("USERPROFILE", str(home)),
        ("HOMEDRIVE", drive),
        ("HOMEPATH", str(home)[len(drive):] if drive else str(home)),
        ("QODER_HOME", str(qoder)),
    ):
        monkeypatch.setenv(key, value)
    return dict(os.environ), home, qoder


def _run(env, *args, timeout=300):
    return subprocess.run(
        ["node", str(INSTALLER), *args],
        env=env, cwd=str(PROJECT_ROOT),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout,
    )


def _zcode_agents(home):
    d = home / ".zcode" / "agents"
    return {p.name for p in d.glob("*.md")} if d.exists() else set()


def _plugin_cache_agents(home):
    """插件缓存 agents/：<home>/.zcode/cli/plugins/cache/*/*/agents/"""
    root = home / ".zcode" / "cli" / "plugins" / "cache"
    out = set()
    if root.exists():
        for plugin_dir in root.rglob("agents"):
            if plugin_dir.is_dir():
                out |= {p.name for p in plugin_dir.glob("*.md")}
    return out


def _claude_cache_agents(home):
    """Claude agents：marketplace 目录（规格 §2.4.3）+ 旧缓存目录（降级分支）。"""
    out = set()
    market = home / ".claude" / "plugins" / "marketplaces" / "zcode-local" / "zcode-expert-system" / "agents"
    if market.is_dir():
        out |= {p.name for p in market.glob("*.md")}
    root = home / ".claude" / "plugins" / "cache" / "claude-plugins-official"
    if root.exists():
        for version_dir in root.iterdir():
            ad = version_dir / "agents"
            if ad.is_dir():
                out |= {p.name for p in ad.glob("*.md")}
    return out


def _qoder_agents(qoder):
    d = qoder / "agents"
    return {p.name for p in d.glob("*.md")} if d.exists() else set()


def _qoder_skill_agents(qoder):
    d = qoder / "skills" / "zcode-expert-system" / "agents"
    return d.exists()


# ---------------------------------------------------------------------------
# T-2.4：ZCode 双写双侧过滤（插件缓存 + 用户级 ~/.zcode/agents/）
# ---------------------------------------------------------------------------


def test_zcode_only_frontend_domain(tmp_path, monkeypatch):
    env, home, _qoder = _sandbox(tmp_path, monkeypatch)
    res = _run(env, "--targets", "zcode", "--domains", "frontend-client")
    assert res.returncode == 0, res.stderr

    disk = _zcode_agents(home)
    assert disk == FRONTEND, f"ZCode 用户级 agents 应只含前端领域，实际：{sorted(disk)}"

    cache = _plugin_cache_agents(home)
    assert cache == FRONTEND, f"插件缓存 agents 应只含前端领域，实际：{sorted(cache)}"

    assert NON_FRONTEND_MANAGER not in disk
    assert NON_FRONTEND_MANAGER not in cache


def test_zcode_no_domains_is_full_set(tmp_path, monkeypatch):
    """非 TTY / 未指定 --domains：注册表缺失视为全量，装全部 363 个。"""
    env, home, _qoder = _sandbox(tmp_path, monkeypatch)
    res = _run(env, "--targets", "zcode")
    assert res.returncode == 0, res.stderr

    disk = _zcode_agents(home)
    assert len(disk) == 363, f"未指定领域应全量 363，实际 {len(disk)}"
    assert "manager-frontend-client.md" in disk
    assert "manager-backend-architecture.md" in disk


# ---------------------------------------------------------------------------
# T-2.5：Claude 市场目录过滤（旧缓存分支，claude CLI 不可用时走文件复制）
# ---------------------------------------------------------------------------


def test_claude_only_frontend_domain(tmp_path, monkeypatch):
    env, home, _qoder = _sandbox(tmp_path, monkeypatch)
    res = _run(env, "--targets", "claude-code", "--domains", "frontend-client")
    # claude CLI 大概率不可用，走旧缓存分支；该分支仍会复制 agents + 数量校验。
    assert res.returncode == 0, res.stderr

    disk = _claude_cache_agents(home)
    assert disk == FRONTEND, f"Claude agents 应只含前端领域，实际：{sorted(disk)}"


# ---------------------------------------------------------------------------
# T-2.6：Qoder agents + skills/agents 副本过滤
# ---------------------------------------------------------------------------


def test_qoder_only_frontend_domain(tmp_path, monkeypatch):
    env, _home, qoder = _sandbox(tmp_path, monkeypatch)
    res = _run(env, "--targets", "qoder", "--domains", "frontend-client")
    assert res.returncode == 0, res.stderr

    disk = _qoder_agents(qoder)
    assert disk == FRONTEND, f"Qoder agents 应只含前端领域，实际：{sorted(disk)}"

    # P4：默认不嵌 skills/<name>/agents 子树副本。
    assert not _qoder_skill_agents(qoder), "技能目录不应嵌入 agents/ 副本"


def test_qoder_keep_skill_agents_opt_in(tmp_path, monkeypatch):
    """--keep-skill-agents 时，技能目录嵌入 agents/ 副本（逃生开关）。"""
    env, _home, qoder = _sandbox(tmp_path, monkeypatch)
    res = _run(env, "--targets", "qoder", "--domains", "frontend-client", "--keep-skill-agents")
    assert res.returncode == 0, res.stderr
    assert _qoder_skill_agents(qoder), "启用 --keep-skill-agents 时应嵌入 agents/ 副本"


# ---------------------------------------------------------------------------
# 纯函数：computeSelectedAgentFiles（由 install.js 导出，无需写盘）
# ---------------------------------------------------------------------------


def _node_eval(code):
    return subprocess.run(
        ["node", "-e", code],
        cwd=str(PROJECT_ROOT),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60,
    )


def test_compute_selected_agent_files_subset():
    """domains=["frontend-client"] → 仅前端领域 9 个文件，domain 映射正确。"""
    code = (
        "process.env.ZCODE_INSTALL_TEST_MODE='1';"
        "const m=require('./scripts/install.js');"
        "const r=m.computeSelectedAgentFiles(['frontend-client']);"
        "process.stdout.write(JSON.stringify({n:r.files.length, files:r.files}));"
    )
    res = _node_eval(code)
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    assert data["n"] == len(FRONTEND), data
    assert set(data["files"]) == FRONTEND, data


def test_compute_selected_agent_files_null_is_full():
    """domains=null（注册表缺失 / 未指定） → 全量 363，向后兼容。"""
    code = (
        "process.env.ZCODE_INSTALL_TEST_MODE='1';"
        "const m=require('./scripts/install.js');"
        "const r=m.computeSelectedAgentFiles(null);"
        "process.stdout.write(JSON.stringify({n:r.files.length}));"
    )
    res = _node_eval(code)
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    assert data["n"] == 363, data


def test_compute_selected_agent_files_excludes_non_selected():
    code = (
        "process.env.ZCODE_INSTALL_TEST_MODE='1';"
        "const m=require('./scripts/install.js');"
        "const r=m.computeSelectedAgentFiles(['frontend-client']);"
        "const has = r.files.includes('manager-backend-architecture.md');"
        "process.stdout.write(JSON.stringify({hasBackendManager:has}));"
    )
    res = _node_eval(code)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["hasBackendManager"] is False
