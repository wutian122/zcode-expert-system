# -*- coding: utf-8 -*-
"""终审轮 12 · ZCode 挂载证据窄化为**唯一**权威路径。

**这个文件要抓的破坏**

`hostConfigCandidates('zcode')` 曾把 `~/.zcode/config.json`、`~/.zcode/settings.json`
一并当作挂载证据，而 ZCode 宿主的 `hookRunner` 构造门只读
`~/.zcode/cli/config.json` 的 `hooks.enabled`（README_CN「MOUNTED 判定」一节与
`docs/guard-fix-plan-v2.md` §7.1 同源）。于是**任何别的工具**（工作区同步脚本、
旧版本安装器、用户手写片段）往非权威文件写一句 `hooks.enabled: true`，doctor 就会
报 `MOUNTED=true` —— 假 true 让老板带着零防护上线，正是本守卫最不能犯的错。

**新语义**（本轮交付）

1. ZCode 只读 `~/.zcode/cli/config.json`；非权威同名文件**不参与**判定，写 true
   不得造出 `MOUNTED[zcode]=true`，写 false 也不得把权威 true 压成 false。
2. `MOUNTED_BASIS` 在 true 时带上胜出文件路径（`hooks_enabled_true:<path>`），
   便于排查「到底是哪个文件让我以为挂上了」。
3. `hooks_enabled_false` / `hooks_enabled_unreadable` / `hooks_enabled_missing`
   语义不变（只由权威文件决定）。

**安全闸**（同 test_m5_mount / 轮 11）：HOME 重定向到 tmp_path 并双向断言
（python expanduser + node os.homedir），绝不触碰真实宿主目录。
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

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="环境无 node，跳过 ZCode 配置权威性测试")

_LEAK_VARS = (
    "ZES_GUARD_HOST", "ZES_GUARD_MODE", "ZES_GUARD_LOG_DIR",
    "QODER_HOME", "QODER_PRODUCT_ID", "CLAUDE_PLUGIN_ROOT",
    "CLAUDE_PROJECT_DIR", "ZCODE_PLUGIN_ROOT", "ZCODE_HOME",
    "ZCODE_SESSION_ID", "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION",
    "ZES_GUARD_KEY_FILE",
)


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """HOME + node homedir 双闸沙箱，返回 (env, home)。"""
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

    if Path(os.path.expanduser("~")).resolve() != home:
        pytest.skip("无法把 HOME 重定向到沙箱，整批跳过")
    probe = subprocess.run(
        ["node", "-e", "process.stdout.write(require('os').homedir())"],
        env=env, capture_output=True, text=True, timeout=30,
        encoding="utf-8", errors="replace")
    if Path(probe.stdout.strip()).resolve() != home:
        pytest.skip("无法把 node os.homedir() 重定向到沙箱，整批跳过")
    return env, home


# ---------------------------------------------------------------------------
# 帮助函数
# ---------------------------------------------------------------------------

def doctor(env, host="zcode"):
    p = subprocess.run(
        ["node", str(GUARD), "--doctor", "--host=" + host],
        input=b"", capture_output=True, cwd=str(PROJECT_ROOT), env=env,
        timeout=60)
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
    return parse_doctor(p.stdout.decode("utf-8", "replace")), p


def parse_doctor(text):
    """`KEY=value (a=b, c=d)` → dict；`MOUNTED[zcode]=…` 归一成 `MOUNTED[ZCODE]`。"""
    out = {"_raw": text, "_detail": {}}
    for line in text.splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        head, rest = line.split("=", 1)
        head = head.strip().upper()
        detail = {}
        m = re.search(r"\((.*)\)\s*$", rest)
        value = re.sub(r"\s*\(.*\)\s*$", "", rest).strip()
        if m:
            for part in m.group(1).split(","):
                if "=" in part:
                    k, v = part.split("=", 1)
                    detail[k.strip()] = v.strip()
        out.setdefault(head, value)
        if detail:
            out["_detail"].setdefault(head, detail)
    return out


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def deploy_plugin(home):
    """在沙箱里放一份「部署副本在位」的守卫文件（v3.2.8 挂载判定要求）。

    配置 `hooks.enabled=true` 只是宿主总闸；插件文件被卸载后守卫根本不会跑，
    所以 MOUNTED=true 还需要部署副本里的 `hooks/guard-dispatch.mjs` 存在。
    """
    p = (home / ".zcode" / "cli" / "plugins" / "cache"
         / "zcode-plugins-official" / "zcode-expert-system" / "hooks"
         / "guard-dispatch.mjs")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("// deployed\n", encoding="utf-8")
    return p


def authoritative(home):
    return home / ".zcode" / "cli" / "config.json"


ENABLED_TRUE = {"hooks": {"enabled": True}}
ENABLED_FALSE = {"hooks": {"enabled": False}}


# ---------------------------------------------------------------------------
# 1. 非权威文件写 true 不得造出挂载
# ---------------------------------------------------------------------------

def test_non_authoritative_zcode_config_true_is_not_mount_evidence(sandbox):
    """`~/.zcode/config.json` 写 `hooks.enabled:true` ≠ 挂载（假 true 通道）。"""
    env, home = sandbox
    write_json(home / ".zcode" / "config.json", ENABLED_TRUE)
    info, _p = doctor(env)
    assert info["MOUNTED[ZCODE]"] == "false", "非权威 ~/.zcode/config.json 造出假 true"
    assert info["MOUNTED"] == "false"
    assert info["MOUNTED_BASIS"] == "hooks_enabled_missing"


def test_non_authoritative_zcode_settings_true_is_not_mount_evidence(sandbox):
    """`~/.zcode/settings.json` 同样不是证据（宿主不读它）。"""
    env, home = sandbox
    write_json(home / ".zcode" / "settings.json", ENABLED_TRUE)
    info, _p = doctor(env)
    assert info["MOUNTED[ZCODE]"] == "false", "非权威 ~/.zcode/settings.json 造出假 true"
    assert info["MOUNTED_BASIS"] == "hooks_enabled_missing"


def test_both_non_authoritative_true_still_unmounted(sandbox):
    """两个非权威文件同时写 true：仍然未挂载，且理由如实。"""
    env, home = sandbox
    write_json(home / ".zcode" / "config.json", ENABLED_TRUE)
    write_json(home / ".zcode" / "settings.json", ENABLED_TRUE)
    info, _p = doctor(env)
    assert info["MOUNTED[ZCODE]"] == "false"
    assert info["MOUNTED_BASIS"] == "hooks_enabled_missing"


# ---------------------------------------------------------------------------
# 2. 权威文件 true：basis 带胜出路径
# ---------------------------------------------------------------------------

def test_authoritative_true_basis_carries_winning_path(sandbox):
    env, home = sandbox
    cfg = write_json(authoritative(home), ENABLED_TRUE)
    deploy_plugin(home)  # v3.2.8：部署副本在位才算挂载
    info, _p = doctor(env)
    assert info["MOUNTED"] == "true"
    assert info["MOUNTED[ZCODE]"] == "true"
    assert info["MOUNTED_BASIS"] == "hooks_enabled_true:" + str(cfg), \
        "basis 必须给出胜出的权威文件路径，便于排查"


def test_authoritative_true_wins_over_other_tools_false_file(sandbox):
    """权威 true + 非权威 false → 仍 true（非权威文件不参与判定）。"""
    env, home = sandbox
    write_json(authoritative(home), ENABLED_TRUE)
    deploy_plugin(home)  # v3.2.8：部署副本在位才算挂载
    write_json(home / ".zcode" / "config.json", ENABLED_FALSE)
    write_json(home / ".zcode" / "settings.json", ENABLED_FALSE)
    info, _p = doctor(env)
    assert info["MOUNTED[ZCODE]"] == "true"
    assert info["MOUNTED_BASIS"].startswith("hooks_enabled_true:")


def test_authoritative_true_ignores_non_authoritative_garbage(sandbox):
    """非权威文件是坏 JSON 时不得连带把权威 true 报成 unreadable。"""
    env, home = sandbox
    write_json(authoritative(home), ENABLED_TRUE)
    deploy_plugin(home)  # v3.2.8：部署副本在位才算挂载
    (home / ".zcode").mkdir(parents=True, exist_ok=True)
    (home / ".zcode" / "settings.json").write_text("{ not json", encoding="utf-8")
    info, _p = doctor(env)
    assert info["MOUNTED[ZCODE]"] == "true"
    assert info["MOUNTED_BASIS"].startswith("hooks_enabled_true:")


# ---------------------------------------------------------------------------
# 3. 权威文件 false / unreadable：语义不变，且压过任何非权威 true
# ---------------------------------------------------------------------------

def test_authoritative_false_beats_non_authoritative_true(sandbox):
    env, home = sandbox
    write_json(authoritative(home), ENABLED_FALSE)
    write_json(home / ".zcode" / "config.json", ENABLED_TRUE)
    info, _p = doctor(env)
    assert info["MOUNTED[ZCODE]"] == "false"
    assert info["MOUNTED_BASIS"] == "hooks_enabled_false"


def test_authoritative_unreadable_beats_non_authoritative_true(sandbox):
    env, home = sandbox
    cfg = authoritative(home)
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("{ not json", encoding="utf-8")
    write_json(home / ".zcode" / "config.json", ENABLED_TRUE)
    info, _p = doctor(env)
    assert info["MOUNTED[ZCODE]"] == "false"
    assert info["MOUNTED_BASIS"] == "hooks_enabled_unreadable"


def test_authoritative_missing_hooks_key_ignores_non_authoritative_true(sandbox):
    """权威文件存在但无 `hooks.enabled` → missing，不吃非权威 true。"""
    env, home = sandbox
    write_json(authoritative(home), {"hooks": {}})
    write_json(home / ".zcode" / "config.json", ENABLED_TRUE)
    info, _p = doctor(env)
    assert info["MOUNTED[ZCODE]"] == "false"
    assert info["MOUNTED_BASIS"] == "hooks_enabled_missing"


def test_truthy_non_boolean_enabled_is_not_evidence(sandbox):
    """`enabled:"true"`（字符串）不是布尔 true → 不挂载（不夸大语义）。"""
    env, home = sandbox
    write_json(authoritative(home), {"hooks": {"enabled": "true"}})
    info, _p = doctor(env)
    assert info["MOUNTED[ZCODE]"] == "false"
    assert info["MOUNTED_BASIS"] == "hooks_enabled_missing"
