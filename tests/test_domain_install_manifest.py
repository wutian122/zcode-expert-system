# -*- coding: utf-8 -*-
"""T-2.7 / T-2.8 / T-2.9 安装器收尾：幂等基准、双清单、uninstall 两层、preflight/verify 动态化。

覆盖：
  T-2.7  集合幂等基准 = 注册表 ∪ 本次选择（T5）；deployed-agents.json 每条带 domain；
         deployed-agents.json 与 installed-domains.json 双清单同步（D-2）。
  T-2.8  uninstall 只删所选领域（--domains 脚本化路径，非 TTY）；非 TTY 无 --domains
         卸载该宿主全部已安装领域（历史默认）。
  T-2.9  preflight 选中领域文件齐全校验（缺文件在任何删除前失败、磁盘零改动）；
         verifyDeployment 部署侧 agents 数按领域动态（子集 = 1+expert_count，全量 = 363）；
         部署 categories.json 仍全量 32 类（T4）。

全部写盘落在 tmp_path 沙箱，绝不触碰真实 ~/.zcode / ~/.claude / ~/.qoder。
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
    shutil.which("node") is None, reason="环境无 node，跳过安装器收尾测试"
)

CATS = json.loads((PROJECT_ROOT / "config" / "categories.json").read_text(encoding="utf-8"))
VALID_SLUGS = set(CATS.keys())

FRONTEND_SLUG = "frontend-client"
BACKEND_SLUG = "backend-architecture"


def _domain_files(slug):
    def_ = CATS[slug]
    files = {f"{def_['manager']}.md"}
    for eid in def_.get("expert_ids", []):
        files.add(f"{eid}.md")
    return files


FRONTEND = _domain_files(FRONTEND_SLUG)
BACKEND = _domain_files(BACKEND_SLUG)
# 一个真实的前端专家文件（用于「源树缺选中领域 agent」preflight 用例）。
FRONTEND_EXPERT = next(f for f in FRONTEND if f.startswith("expert-"))


def _sandbox(tmp_path, monkeypatch, extra_env=None):
    """把 HOME / QODER_HOME 重定向到 tmp_path，绝不写真实用户目录。

    ZES_GUARD_HOST=zcode 强制 installed-domains 读 zcode 注册表（沙箱里
    ~/.qoder 存在会让 detectHost 误判 qoder，这里钉死为 zcode 保证确定性）。
    """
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
        "ZES_CLAUDE_INSTALL": "legacy",  # 不依赖真实 claude CLI
        "ZES_GUARD_HOST": "zcode",
    })
    if extra_env:
        env.update(extra_env)
    return env, home


def _run(env, *args, timeout=300):
    return subprocess.run(
        ["node", str(INSTALLER), *args],
        env=env, cwd=str(PROJECT_ROOT),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout,
    )


def _run_src(src, env, *args, timeout=300):
    """在复制出来的源树（src）里跑安装脚本（cwd=src，PROJECT_ROOT 解析为 src）。"""
    return subprocess.run(
        ["node", str(src / "scripts" / "install.js"), *args],
        env=env, cwd=str(src),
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


def _manifest_files(manifest):
    out = set()
    for item in manifest.get("agents", []):
        out.add(item if isinstance(item, str) else item["file"])
    return out


def _manifest_domains(manifest):
    out = set()
    for item in manifest.get("agents", []):
        if isinstance(item, dict):
            out.add(item["domain"])
    return out


# ===========================================================================
# T-2.7：幂等基准 = 注册表 ∪ 本次选择 + domain 字段 + 双清单同步
# ===========================================================================


def test_deployed_agents_domain_objects_and_dual_manifest(tmp_path, monkeypatch):
    """deployed-agents.json 每条为 {file, domain}；installed-domains.json 同步。"""
    env, home = _sandbox(tmp_path, monkeypatch)
    res = _run(env, "--targets", "zcode", "--domains", FRONTEND_SLUG)
    assert res.returncode == 0, res.stderr

    manifest = _manifest(home)
    assert isinstance(manifest.get("agents"), list), manifest
    for item in manifest["agents"]:
        assert isinstance(item, dict), f"每条 agent 应为对象：{item}"
        assert "file" in item and "domain" in item, item
        assert isinstance(item["domain"], str) and item["domain"], item

    assert _manifest_files(manifest) == FRONTEND
    assert _manifest_domains(manifest) == {FRONTEND_SLUG}

    # 双清单同步契约：set(agent.domain) === set(installed-domains.domains)
    reg = _registry(home)
    assert set(reg["domains"]) == {FRONTEND_SLUG}, reg
    assert _manifest_domains(manifest) == set(reg["domains"])


def test_incremental_keeps_unselected_registry_domain(tmp_path, monkeypatch):
    """先装 frontend+backend，再只装 frontend：backend（已装未选）保留不删（P2=A）。"""
    env, home = _sandbox(tmp_path, monkeypatch)
    r1 = _run(env, "--targets", "zcode",
              "--domains", f"{FRONTEND_SLUG},{BACKEND_SLUG}")
    assert r1.returncode == 0, r1.stderr
    assert "manager-backend-architecture.md" in _zcode_agents(home)
    assert "manager-frontend-client.md" in _zcode_agents(home)

    r2 = _run(env, "--targets", "zcode", "--domains", FRONTEND_SLUG)
    assert r2.returncode == 0, r2.stderr

    disk = _zcode_agents(home)
    assert "manager-frontend-client.md" in disk
    assert "manager-backend-architecture.md" in disk, "已装未选领域 agent 不得被删"

    manifest = _manifest(home)
    files = _manifest_files(manifest)
    assert "manager-frontend-client.md" in files
    assert "manager-backend-architecture.md" in files
    assert _manifest_domains(manifest) == {FRONTEND_SLUG, BACKEND_SLUG}
    assert set(_registry(home)["domains"]) == {FRONTEND_SLUG, BACKEND_SLUG}


def test_stale_removed_when_not_in_registry_or_selection(tmp_path, monkeypatch):
    """注册表已移除 backend + 本次只选 frontend → backend 视为陈旧删除。"""
    env, home = _sandbox(tmp_path, monkeypatch)
    r1 = _run(env, "--targets", "zcode",
              "--domains", f"{FRONTEND_SLUG},{BACKEND_SLUG}")
    assert r1.returncode == 0, r1.stderr
    assert "manager-backend-architecture.md" in _zcode_agents(home)

    # 模拟 backend 已被单独卸载（注册表移除），但磁盘 agent 仍在。
    reg_path = home / ".zcode" / "expert-system" / "installed-domains.json"
    reg = _registry(home)
    reg["domains"] = [FRONTEND_SLUG]
    reg_path.write_text(json.dumps(reg), encoding="utf-8")

    r2 = _run(env, "--targets", "zcode", "--domains", FRONTEND_SLUG)
    assert r2.returncode == 0, r2.stderr

    disk = _zcode_agents(home)
    assert "manager-frontend-client.md" in disk
    assert "manager-backend-architecture.md" not in disk, "注册表未装且本次未选 → 应删"

    manifest = _manifest(home)
    assert _manifest_files(manifest) == FRONTEND
    assert _manifest_domains(manifest) == {FRONTEND_SLUG}
    assert set(_registry(home)["domains"]) == {FRONTEND_SLUG}


# ===========================================================================
# T-2.8：uninstall 只删所选领域 + 双清单重建
# ===========================================================================


def test_uninstall_only_selected_domain(tmp_path, monkeypatch):
    """--uninstall --zcode --domains frontend：只删 frontend，backend 保留。"""
    env, home = _sandbox(tmp_path, monkeypatch)
    r1 = _run(env, "--targets", "zcode",
              "--domains", f"{FRONTEND_SLUG},{BACKEND_SLUG}")
    assert r1.returncode == 0, r1.stderr
    assert "manager-frontend-client.md" in _zcode_agents(home)
    assert "manager-backend-architecture.md" in _zcode_agents(home)

    r2 = _run(env, "--uninstall", "--zcode", "--domains", FRONTEND_SLUG)
    assert r2.returncode == 0, r2.stderr

    disk = _zcode_agents(home)
    assert "manager-frontend-client.md" not in disk, "所选领域应被删"
    assert "manager-backend-architecture.md" in disk, "未选领域应保留"

    manifest = _manifest(home)
    files = _manifest_files(manifest)
    assert "manager-frontend-client.md" not in files
    assert "manager-backend-architecture.md" in files
    assert _manifest_domains(manifest) == {BACKEND_SLUG}
    assert set(_registry(home)["domains"]) == {BACKEND_SLUG}


def test_uninstall_all_without_domains_non_tty(tmp_path, monkeypatch):
    """非 TTY 无 --domains → 卸载该宿主全部已安装领域（历史默认）。"""
    env, home = _sandbox(tmp_path, monkeypatch)
    _run(env, "--targets", "zcode",
         "--domains", f"{FRONTEND_SLUG},{BACKEND_SLUG}")
    assert "manager-frontend-client.md" in _zcode_agents(home)

    r = _run(env, "--uninstall", "--zcode")  # 无 --domains，非 TTY
    assert r.returncode == 0, r.stderr

    disk = _zcode_agents(home)
    assert "manager-frontend-client.md" not in disk
    assert "manager-backend-architecture.md" not in disk


# ===========================================================================
# T-2.9：preflight 选中领域齐全 + verifyDeployment 动态数量 + categories 32 类
# ===========================================================================


def test_verify_deployment_dynamic_agent_count_subset(tmp_path, monkeypatch):
    """子集安装：部署侧 agents 数 == 选中领域 (1+expert_count)，非硬编码 363。"""
    env, home = _sandbox(tmp_path, monkeypatch)
    res = _run(env, "--targets", "zcode", "--domains", FRONTEND_SLUG)
    assert res.returncode == 0, res.stderr

    disk = _zcode_agents(home)
    assert disk == FRONTEND
    assert len(disk) == len(FRONTEND)  # 1 manager + expert_count
    assert len(_manifest(home)["agents"]) == len(FRONTEND)


def test_verify_deployment_full_install_363(tmp_path, monkeypatch):
    """全量安装（无 --domains）：部署侧 agents 数 == 363。"""
    env, home = _sandbox(tmp_path, monkeypatch)
    res = _run(env, "--targets", "zcode")
    assert res.returncode == 0, res.stderr
    assert len(_zcode_agents(home)) == 363


def test_deployed_categories_still_32(tmp_path, monkeypatch):
    """子集安装后，部署的 categories.json 仍全量 32 类（T4 不裁剪）。"""
    env, home = _sandbox(tmp_path, monkeypatch)
    res = _run(env, "--targets", "zcode", "--domains", FRONTEND_SLUG)
    assert res.returncode == 0, res.stderr

    # 用户级技能目录 config/categories.json 由源树整树复制，必为 32 类。
    cats_path = home / ".zcode" / "skills" / "zcode-expert-system" / "config" / "categories.json"
    assert cats_path.exists(), cats_path
    deployed = json.loads(cats_path.read_text(encoding="utf-8"))
    assert len(deployed) == 32, len(deployed)
    assert set(deployed.keys()) == VALID_SLUGS


def _make_source(tmp_path):
    """复制一份可安全删改的源树到 tmp_path/src（供 preflight 缺文件用例）。"""
    src = tmp_path / "src"
    for rel in ("scripts", "config", "hooks", "commands", "templates", "references"):
        shutil.copytree(PROJECT_ROOT / rel, src / rel)
    for rel in ("package.json", "SKILL.md", "skill_entry.py",
                "zcode_expert_system.py", "zcode_dev_workflow.py"):
        shutil.copy2(PROJECT_ROOT / rel, src / rel)
    (src / ".zcode-plugin").mkdir()
    shutil.copy2(PROJECT_ROOT / ".zcode-plugin" / "plugin.json",
                 src / ".zcode-plugin" / "plugin.json")
    (src / ".claude-plugin").mkdir(exist_ok=True)
    shutil.copy2(PROJECT_ROOT / ".claude-plugin" / "plugin.json",
                 src / ".claude-plugin" / "plugin.json")
    shutil.copy2(PROJECT_ROOT / ".claude-plugin" / "marketplace.json",
                 src / ".claude-plugin" / "marketplace.json")
    shutil.copytree(PROJECT_ROOT / "agents", src / "agents")
    return src


def test_preflight_rejects_missing_selected_agent(tmp_path, monkeypatch):
    """源树缺选中领域 agent → preflight 在任何删除前失败，磁盘零改动。"""
    src = _make_source(tmp_path)
    victim = src / "agents" / FRONTEND_EXPERT
    assert victim.exists(), victim
    victim.unlink()

    env, home = _sandbox(tmp_path, monkeypatch)
    res = _run_src(src, env, "--targets", "zcode", "--domains", FRONTEND_SLUG)
    assert res.returncode != 0, "缺选中领域 agent 必须 preflight 失败"
    combined = (res.stdout + res.stderr).lower()
    assert "选中领域" in combined or "preflight" in combined or "预检" in combined, combined

    # 关键：磁盘零改动（preflight 先于任何 rmSync）
    zdir = home / ".zcode"
    leftovers = [p for p in zdir.rglob("*") if p.is_file()] if zdir.exists() else []
    assert not leftovers, "preflight 失败后仍留下 %d 个文件（半毁）" % len(leftovers)