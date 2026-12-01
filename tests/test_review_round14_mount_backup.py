# -*- coding: utf-8 -*-
"""终审轮 14 · 部署副本判定按宿主真实加载路径 + 默认卸载不留整份技能备份。

**这个文件要抓的破坏**

1. **P1-1 假 true**：`hostPluginGuardFiles('zcode')` 把
   `~/.zcode/skills/zcode-expert-system/hooks/guard-dispatch.mjs` 当「部署副本
   在位」。可宿主**只**从插件缓存根加载 hooks（`~/.zcode/cli/plugins/cache/
   <marketplace>/zcode-expert-system[/<version>]/hooks/`），技能副本从不被加载。
   于是「插件已卸载、技能目录残留」也报 `MOUNTED=true` —— 老板带着零防护上线。
2. **P1-2 备份堆积**：`PLUGIN_OUTPUTS` 漏登记安装器实际复制的顶层条目
   （至少 `AGENTS.md`、`dispatch.json`），`hasUserFiles` 恒 true →
   「空备份自动清理」永久失效，重装一次堆一份整技能备份。
3. **P2-1 legacy 路径**：Claude Code 缓存按版本分层
   （`cache/<marketplace>/zcode-expert-system/<version>/hooks/`），旧探测只认
   不带版本段的路径 → 真实安装被判「部署副本缺失」。
4. **P2-2 settings 分支缺前置**：Claude/Qoder 只要 settings 里出现过
   `guard-dispatch.mjs` 就判 true，即使插件文件已被删除（Qoder 实测：
   settings 注册 + skills 删除 → `MOUNTED=true`）。settings 是**声明**，不是
   「会跑」——必须叠加部署副本在位。

**安全闸**（同轮 11/12 与 v3.2.8 矩阵）：HOME 重定向到 tmp_path 并双向断言
（python expanduser + node os.homedir），用例结束后比对真实宿主目录
（`~/.zcode`、`~/.claude`、`~/.qoder*`）的 mtime 与存在性——本文件绝不写真实
宿主目录。
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
GUARD = PROJECT_ROOT / "hooks" / "guard-dispatch.mjs"
INSTALL = PROJECT_ROOT / "scripts" / "install.js"
README_CN = PROJECT_ROOT / "README_CN.md"
README = PROJECT_ROOT / "README.md"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="环境无 node，跳过部署副本/备份判定测试")

_REAL_DIRS = (".zcode", ".claude", ".qoder", ".qoder-cn")
_LEAK_VARS = (
    "ZES_GUARD_HOST", "ZES_GUARD_MODE", "ZES_GUARD_LOG_DIR",
    "QODER_HOME", "QODER_PRODUCT_ID", "CLAUDE_PLUGIN_ROOT",
    "CLAUDE_PROJECT_DIR", "ZCODE_PLUGIN_ROOT", "ZCODE_HOME",
    "ZCODE_SESSION_ID", "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION",
    "ZES_GUARD_KEY_FILE",
)


def _stat_dirs(home, names):
    out = {}
    for name in names:
        p = Path(home) / name
        try:
            out[name] = (True, p.stat().st_mtime_ns)
        except OSError:
            out[name] = (False, None)
    return out


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """HOME + node homedir 双闸沙箱；用例结束后断言真实宿主目录未被触碰。"""
    real_home = Path(os.path.expanduser("~")).resolve()
    before = _stat_dirs(real_home, _REAL_DIRS)

    home = (tmp_path / "home").resolve()
    home.mkdir()
    for key, value in (
        ("USERPROFILE", str(home)),
        ("HOME", str(home)),
        ("HOMEDRIVE", home.drive or "C:"),
        ("HOMEPATH", str(home)[len(home.drive):] if home.drive else str(home)),
    ):
        monkeypatch.setenv(key, value)
    for key in _LEAK_VARS:
        monkeypatch.delenv(key, raising=False)
    env = dict(os.environ)
    env["ZES_CLAUDE_INSTALL"] = "legacy"   # 不启动真实 claude CLI

    if Path(os.path.expanduser("~")).resolve() != home:
        pytest.skip("无法把 HOME 重定向到沙箱，整批跳过")
    probe = subprocess.run(
        ["node", "-e", "process.stdout.write(require('os').homedir())"],
        env=env, capture_output=True, text=True, timeout=30,
        encoding="utf-8", errors="replace")
    if Path(probe.stdout.strip()).resolve() != home:
        pytest.skip("无法把 node os.homedir() 重定向到沙箱，整批跳过")

    yield env, home

    after = _stat_dirs(real_home, _REAL_DIRS)
    assert after == before, (
        "用例触碰了真实宿主目录（mtime/存在性变化）：%r → %r" % (before, after))


# ---------------------------------------------------------------------------
# 帮助函数
# ---------------------------------------------------------------------------

def run(script, env, *args, timeout=600):
    return subprocess.run(
        ["node", str(script), *args], cwd=str(PROJECT_ROOT), env=env,
        capture_output=True, text=True, timeout=timeout,
        encoding="utf-8", errors="replace")


def doctor(env, host):
    r = run(GUARD, env, "--doctor", "--host=" + host, timeout=120)
    assert r.returncode == 0, r.stderr
    lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
    info = {"first": lines[0], "_raw": r.stdout}
    for ln in lines:
        if "=" not in ln:
            continue
        head, rest = ln.split("=", 1)
        head = head.strip().upper()
        value = re.sub(r"\s*\(.*\)\s*$", "", rest).strip()
        info.setdefault(head, value)
    return info


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def deploy_guard(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("// deployed\n", encoding="utf-8")
    return path


def zcode_config(home):
    return home / ".zcode" / "cli" / "config.json"


def enable_zcode_hooks(home):
    return write_json(zcode_config(home), {"hooks": {"enabled": True}})


def zcode_skills_guard(home):
    return deploy_guard(home / ".zcode" / "skills" / "zcode-expert-system"
                        / "hooks" / "guard-dispatch.mjs")


def backups(home):
    base = home / ".zcode" / "skills"
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir()
                  if p.is_dir() and p.name.startswith("zcode-expert-system.bak-"))


# ---------------------------------------------------------------------------
# P1-1：ZCode 部署副本只认插件缓存的真实加载路径
# ---------------------------------------------------------------------------

def test_zcode_skills_copy_alone_is_not_mount_evidence(sandbox):
    """`~/.zcode/skills/...` 是技能副本，宿主不从那里加载 hooks → 不算挂载。"""
    env, home = sandbox
    enable_zcode_hooks(home)
    zcode_skills_guard(home)
    info = doctor(env, "zcode")
    assert info["MOUNTED[ZCODE]"] == "false", (
        "skills 副本被当成部署副本：插件缓存缺失也报挂载（假 true 通道）")
    assert info["first"] == "MOUNTED=false"
    assert info["MOUNTED_BASIS"].startswith(
        "hooks_enabled_true_plugin_missing:"), info["MOUNTED_BASIS"]


def test_zcode_versioned_plugin_cache_is_mount_evidence(sandbox):
    """真实安装布局：`cache/<marketplace>/zcode-expert-system/<version>/hooks/`。"""
    env, home = sandbox
    cfg = enable_zcode_hooks(home)
    deploy_guard(home / ".zcode" / "cli" / "plugins" / "cache"
                 / "zcode-plugins-official" / "zcode-expert-system" / "3.2.8"
                 / "hooks" / "guard-dispatch.mjs")
    info = doctor(env, "zcode")
    assert info["MOUNTED[ZCODE]"] == "true"
    assert info["MOUNTED_BASIS"] == "hooks_enabled_true:" + str(cfg)


def test_zcode_any_installed_marketplace_name_is_enumerated(sandbox):
    """marketplace 名随安装来源不同（图标市场名 / 用户自装）→ readdir 枚举。"""
    env, home = sandbox
    enable_zcode_hooks(home)
    deploy_guard(home / ".zcode" / "cli" / "plugins" / "cache"
                 / "wutian122-expert-system" / "zcode-expert-system" / "3.2.8"
                 / "hooks" / "guard-dispatch.mjs")
    info = doctor(env, "zcode")
    assert info["MOUNTED[ZCODE]"] == "true"


def test_zcode_install_then_cache_deleted_is_plugin_missing(sandbox):
    """安装后**只**删插件缓存（skills 副本仍在）→ 未挂载且理由点名。"""
    env, home = sandbox
    r = run(INSTALL, env, "--targets", "zcode")
    assert r.returncode == 0, (r.stdout + r.stderr)[-1200:]
    enable_zcode_hooks(home)

    info = doctor(env, "zcode")
    assert info["MOUNTED[ZCODE]"] == "true", info["_raw"]

    shutil.rmtree(home / ".zcode" / "cli" / "plugins" / "cache")
    assert zcode_skills_guard(home).is_file(), "夹具不成立：skills 副本应仍在"

    info = doctor(env, "zcode")
    assert info["MOUNTED[ZCODE]"] == "false", (
        "只删插件缓存后仍报挂载（skills 副本被当成部署副本）")
    assert info["MOUNTED_BASIS"].startswith(
        "hooks_enabled_true_plugin_missing:"), info["MOUNTED_BASIS"]


# ---------------------------------------------------------------------------
# P1-2：默认卸载不留整份技能备份（PLUGIN_OUTPUTS 与安装复制清单一致）
# ---------------------------------------------------------------------------

def test_zcode_reinstall_autocleans_empty_skill_backup(sandbox):
    """重装一次产生的空备份（只含插件产物）必须被自动清理。"""
    env, home = sandbox
    for _ in range(2):
        r = run(INSTALL, env, "--targets", "zcode")
        assert r.returncode == 0, (r.stdout + r.stderr)[-1200:]
    assert backups(home) == [], (
        "重装后的空备份未被清理（PLUGIN_OUTPUTS 漏登记安装器复制的顶层条目）：%s"
        % [p.name for p in backups(home)])


def test_zcode_uninstall_after_reinstall_clears_skills_and_backups(sandbox):
    """install→重装→`--uninstall --zcode`：技能目录与 .bak-* 全部不存在。"""
    env, home = sandbox
    for _ in range(2):
        r = run(INSTALL, env, "--targets", "zcode")
        assert r.returncode == 0, (r.stdout + r.stderr)[-1200:]

    r = run(INSTALL, env, "--uninstall", "--zcode")
    assert r.returncode == 0, (r.stdout + r.stderr)[-1200:]
    assert not (home / ".zcode" / "skills" / "zcode-expert-system").exists(), (
        "卸载后技能目录残留")
    assert backups(home) == [], "卸载后技能备份残留：%s" % [
        p.name for p in backups(home)]


def test_zcode_uninstall_keeps_backup_holding_real_user_file(sandbox):
    """反向：备份里确有用户新增文件时仍保留（现有语义不变），主目录照删。"""
    env, home = sandbox
    assert run(INSTALL, env, "--targets", "zcode").returncode == 0
    note = home / ".zcode" / "skills" / "zcode-expert-system" / "老板笔记.md"
    note.write_text("用户自建内容\n", encoding="utf-8")
    assert run(INSTALL, env, "--targets", "zcode").returncode == 0

    baks = backups(home)
    assert len(baks) == 1, "夹具不成立：重装应留下一个含用户文件的备份：%s" % baks
    assert (baks[0] / "老板笔记.md").is_file()

    r = run(INSTALL, env, "--uninstall", "--zcode")
    assert r.returncode == 0, (r.stdout + r.stderr)[-1200:]
    assert not (home / ".zcode" / "skills" / "zcode-expert-system").exists()
    assert baks[0].exists(), "含用户文件的备份被卸载删掉（数据销毁方向）"
    assert (baks[0] / "老板笔记.md").read_text(encoding="utf-8") == "用户自建内容\n"


# ---------------------------------------------------------------------------
# P2-1：Claude 带版本段与不带版本段两种缓存布局
# ---------------------------------------------------------------------------

CLAUDE_SETTINGS = {"hooks": {"PreToolUse": [{
    "matcher": "Agent|Task|Workflow",
    "hooks": [{"type": "command",
               "command": 'node "<PLUGIN_ROOT>/hooks/guard-dispatch.mjs"'}],
}]}}


def test_claude_versioned_cache_layout_is_mount_evidence(sandbox):
    env, home = sandbox
    write_json(home / ".claude" / "settings.json", CLAUDE_SETTINGS)
    deploy_guard(home / ".claude" / "plugins" / "cache"
                 / "claude-plugins-official" / "zcode-expert-system" / "3.2.8"
                 / "hooks" / "guard-dispatch.mjs")
    info = doctor(env, "claude-code")
    assert info["MOUNTED[CLAUDE]"] == "true", (
        "带版本段的真实缓存布局未被认作部署副本")
    assert info["MOUNTED_BASIS"] == "host_settings_hook"


def test_claude_nonversioned_cache_layout_is_mount_evidence(sandbox):
    env, home = sandbox
    write_json(home / ".claude" / "settings.json", CLAUDE_SETTINGS)
    deploy_guard(home / ".claude" / "plugins" / "cache"
                 / "claude-plugins-official" / "zcode-expert-system"
                 / "hooks" / "guard-dispatch.mjs")
    info = doctor(env, "claude-code")
    assert info["MOUNTED[CLAUDE]"] == "true"


# ---------------------------------------------------------------------------
# P2-2：settings 注册只是声明，必须叠加部署副本在位
# ---------------------------------------------------------------------------

def test_claude_settings_registered_but_plugin_missing_is_unmounted(sandbox):
    env, home = sandbox
    write_json(home / ".claude" / "settings.json", CLAUDE_SETTINGS)
    info = doctor(env, "claude-code")
    assert info["MOUNTED[CLAUDE]"] == "false", (
        "settings 注册但插件文件已删 → 仍报挂载（假 true）")
    assert info["first"] == "MOUNTED=false"
    assert info["MOUNTED_BASIS"] == "settings_registered_plugin_missing", \
        info["MOUNTED_BASIS"]


def test_qoder_settings_registered_but_skills_deleted_is_unmounted(sandbox):
    """Qoder 实测场景：settings 注册 + `~/.qoder/skills/...` 已删 → 未挂载。"""
    env, home = sandbox
    write_json(home / ".qoder" / "settings.json", CLAUDE_SETTINGS)
    info = doctor(env, "qoder")
    assert info["MOUNTED[QODER]"] == "false", (
        "settings 注册 + skills 已删仍报挂载（P2-2 实测假 true）")
    assert info["MOUNTED_BASIS"] == "settings_registered_plugin_missing", \
        info["MOUNTED_BASIS"]


def test_qoder_settings_registered_and_skills_present_is_mounted(sandbox):
    """正向对照：settings 注册 + 部署副本在位 → true（语义未被一刀切砍掉）。"""
    env, home = sandbox
    write_json(home / ".qoder" / "settings.json", CLAUDE_SETTINGS)
    deploy_guard(home / ".qoder" / "skills" / "zcode-expert-system"
                 / "hooks" / "guard-dispatch.mjs")
    info = doctor(env, "qoder")
    assert info["MOUNTED[QODER]"] == "true"
    assert info["MOUNTED_BASIS"] == "host_settings_hook"


# ---------------------------------------------------------------------------
# P2-3：文档关键句（不必全文）
# ---------------------------------------------------------------------------

def test_docs_name_new_basis_and_legacy_scope():
    cn = README_CN.read_text(encoding="utf-8")
    assert "settings_registered_plugin_missing" in cn, \
        "README_CN 未记录 settings_registered_plugin_missing 口径"
    assert "legacy 降级安装不落 guard.key/mode.default" in cn, \
        "README_CN 未注明「重装不覆盖 key/mode」仅标准安装成立"

    en = README.read_text(encoding="utf-8")
    assert "settings_registered_plugin_missing" in en
    assert "legacy fallback install does not write guard.key/mode.default" in en
