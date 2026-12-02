# -*- coding: utf-8 -*-
"""T-2.10 跨宿主升级路径清理（M9）。

场景：老机器 v3.3.1 全量装过 32 域（deployed-agents.json 含 363 个 agent，无
installed-domains.json 注册表）→ 新版本 install 只选 6 域 → 集合幂等删除未选
领域的 agents（这是 feature：卸载未选领域），所选领域保留，installed-domains.json
更新为本次选择。

全部写盘落在 tmp_path 沙箱，绝不触碰真实 ~/.zcode。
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
    shutil.which("node") is None, reason="环境无 node，跳过跨宿主升级测试"
)

CATS = json.loads((PROJECT_ROOT / "config" / "categories.json").read_text(encoding="utf-8"))

# 6 工作流适用域（P1=A）。
WORKFLOW_DOMAINS = [
    "frontend-client",
    "backend-architecture",
    "data-testing",
    "engineering-quality",
    "design-creative",
    "game-dev",
]
NON_WORKFLOW_MANAGER = "manager-data-database.md"  # data-database 不在 6 域内


def _domain_files(slug):
    def_ = CATS[slug]
    files = {f"{def_['manager']}.md"}
    for eid in def_.get("expert_ids", []):
        files.add(f"{eid}.md")
    return files


WORKFLOW_FILES = set()
for _s in WORKFLOW_DOMAINS:
    WORKFLOW_FILES |= _domain_files(_s)


def _sandbox(tmp_path, monkeypatch):
    home = (tmp_path / "home").resolve()
    home.mkdir()
    qoder = home / ".qoder"
    qoder.mkdir(parents=True, exist_ok=True)
    drive = home.drive or "C:"
    env = dict(os.environ)
    env.update({
        "HOME": str(home),
        "USERPROFILE": str(home),
        "HOMEDRIVE": drive,
        "HOMEPATH": str(home)[len(drive):] if drive else str(home),
        "QODER_HOME": str(qoder),
        "ZES_CLAUDE_INSTALL": "legacy",
        "ZES_GUARD_HOST": "zcode",
    })
    return env, home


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


def _read_json(home, *rel):
    return json.loads((home / Path(*rel)).read_text(encoding="utf-8"))


def _manifest(home):
    return _read_json(home, ".zcode", "expert-system", "deployed-agents.json")


def _registry(home):
    return _read_json(home, ".zcode", "expert-system", "installed-domains.json")


def _seed_legacy_full_manifest(home):
    """模拟老机器 v3.3.1 全量安装：deployed-agents.json 含全部 363 个 agent（字符串数组），
    无 installed-domains.json 注册表。同时在磁盘上放齐 363 个 agent 文件。"""
    agents_dir = home / ".zcode" / "agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    src_agents = PROJECT_ROOT / "agents"
    all_files = sorted(p.name for p in src_agents.glob("*.md"))
    assert len(all_files) == 363, len(all_files)
    for name in all_files:
        shutil.copy2(src_agents / name, agents_dir / name)

    es_dir = home / ".zcode" / "expert-system"
    es_dir.mkdir(parents=True, exist_ok=True)
    # 老格式：字符串数组，无 domain 字段，无 installed-domains.json。
    (es_dir / "deployed-agents.json").write_text(
        json.dumps({"version": "3.3.1", "agents": all_files}, indent=2),
        encoding="utf-8")
    # 确保没有注册表（老机器没有）。
    reg = es_dir / "installed-domains.json"
    if reg.exists():
        reg.unlink()
    return set(all_files)


def test_upgrade_full_to_subset_removes_unselected(tmp_path, monkeypatch):
    """老全量（363）→ 新 install 只选 6 域：未选领域 agent 被删、所选保留、注册表更新。"""
    env, home = _sandbox(tmp_path, monkeypatch)
    legacy = _seed_legacy_full_manifest(home)
    assert NON_WORKFLOW_MANAGER in legacy
    assert not (home / ".zcode" / "expert-system" / "installed-domains.json").exists()

    res = _run(env, "--targets", "zcode",
               "--domains", ",".join(WORKFLOW_DOMAINS))
    assert res.returncode == 0, res.stderr

    disk = _zcode_agents(home)
    # 所选 6 域 agent 全部保留。
    assert WORKFLOW_FILES <= disk, "所选领域 agent 应保留"
    # 未选领域 agent 被删（data-database 总经理为代表）。
    assert NON_WORKFLOW_MANAGER not in disk, "未选领域 agent 应被清理"
    # 删除的是未选领域，而非全量：磁盘 = 6 域文件集。
    assert disk == WORKFLOW_FILES, (
        "升级后磁盘应恰为 6 域 agent 集，实际 %d 个（期望 %d）"
        % (len(disk), len(WORKFLOW_FILES)))

    # 双清单同步：manifest 只含 6 域，installed-domains 更新为 6 域。
    manifest = _manifest(home)
    mfiles = {i if isinstance(i, str) else i["file"] for i in manifest["agents"]}
    assert mfiles == WORKFLOW_FILES
    mdomains = {i["domain"] for i in manifest["agents"] if isinstance(i, dict)}
    assert mdomains == set(WORKFLOW_DOMAINS), mdomains
    assert set(_registry(home)["domains"]) == set(WORKFLOW_DOMAINS)


def test_upgrade_dry_run_no_delete(tmp_path, monkeypatch):
    """--dry-run 升级：打印将删 stale 数，磁盘零改动。"""
    env, home = _sandbox(tmp_path, monkeypatch)
    _seed_legacy_full_manifest(home)
    before = _zcode_agents(home)

    res = _run(env, "--targets", "zcode", "--dry-run",
               "--domains", ",".join(WORKFLOW_DOMAINS))
    assert res.returncode == 0, res.stderr
    assert _zcode_agents(home) == before, "dry-run 不得删除任何 agent"
    # 老清单仍在（dry-run 不写）。
    assert (home / ".zcode" / "expert-system" / "deployed-agents.json").exists()