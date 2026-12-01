# -*- coding: utf-8 -*-
"""v3.2.8 · 三宿主「安装 → 卸载」口径矩阵 + doctor 一致性 + 文档对齐。

**这个文件要抓的破坏**

1. 卸载默认把老板的守卫密钥/模式默认值/审计日志一起删掉（重装换密钥 →
   存量锚点全部验签失败），或者相反：默认什么都不清，卸载后 `--doctor`
   继续报 `PROBE=ok`（假象）。
2. `--purge` 只清一部分（ZCode 清了、Claude 照旧忽略、Qoder 忘了 guard 目录）。
3. 卸载后 `--doctor --host=<宿主>` 仍报 `MOUNTED=true`：ZCode 的
   `hooks.enabled` 是宿主级设置、Claude/Qoder 的审计行卸载后仍在，
   两者都能造出「已防护」的错觉。
4. 文档与实现背离（帮助文本说「仅移除本插件内容」而实际行为不同）。
5. 安装器输出不再提示 `--doctor --host=<本宿主>` 与「首行 MOUNTED」。

**口径矩阵**（默认 / --purge × 三宿主 × key/mode/audit/probe）

| 项 | 默认卸载 | --purge |
|---|---|---|
| 插件文件 / 注册 / Hook | 删除 | 删除 |
| `guard.key` | 保留 | 删除 |
| `mode.default` | 保留 | 删除 |
| `guard-audit.jsonl` / `audit-sidecar-*.jsonl` | 保留 | 删除 |
| `guard-probe.jsonl` / `guard-audit-failures.json` | 删除 | 删除 |
| `context/` 运行时数据 | 保留 | 删除 |

**安全闸**：HOME / USERPROFILE / QODER_HOME 全部指向 `tmp_path`，且用例前后
比对**真实**宿主目录（`~/.zcode`、`~/.claude`、`~/.qoder*`）的 mtime 与存在性，
不一致即失败——本文件绝不写真实宿主目录。
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INSTALL = PROJECT_ROOT / "scripts" / "install.js"
CC_INSTALL = PROJECT_ROOT / "scripts" / "install-claude-code.js"
QODER_INSTALL = PROJECT_ROOT / "scripts" / "install-qoder.js"
GUARD = PROJECT_ROOT / "hooks" / "guard-dispatch.mjs"
README_CN = PROJECT_ROOT / "README_CN.md"
README = PROJECT_ROOT / "README.md"
SKILL = PROJECT_ROOT / "SKILL.md"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="环境无 node，跳过安装/卸载矩阵测试")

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
    """HOME + QODER_HOME 双闸沙箱；用例结束后断言真实宿主目录未被触碰。"""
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
    monkeypatch.setenv("QODER_HOME", str(home / ".qoder"))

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


def run(script, env, *args, timeout=600):
    return subprocess.run(
        ["node", str(script), *args], cwd=str(PROJECT_ROOT), env=env,
        capture_output=True, text=True, timeout=timeout,
        encoding="utf-8", errors="replace")


def doctor(env, host):
    r = run(GUARD, env, "--doctor", "--host=" + host)
    assert r.returncode == 0, r.stderr
    lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
    first = lines[0]
    basis = next((ln.split("=", 1)[1].strip()
                  for ln in lines if ln.startswith("MOUNTED_BASIS=")), "")
    return first, basis, r.stdout


def seed_runtime(home, host_dir):
    """在守卫目录里放齐「默认要保留」与「默认要清理」的运行时文件。"""
    guard = home / host_dir / "expert-system" / "guard"
    guard.mkdir(parents=True, exist_ok=True)
    (guard / "guard.key").write_text("a" * 64 + "\n", encoding="utf-8")
    (guard / "mode.default").write_text("shadow\n", encoding="utf-8")
    (guard / "guard-audit.jsonl").write_text(
        json.dumps({"ts": "2026-11-27T00:00:00Z", "tool_name": "Agent"}) + "\n",
        encoding="utf-8")
    (guard / "audit-sidecar-20261127.jsonl").write_text("{}\n", encoding="utf-8")
    (guard / "guard-probe.jsonl").write_text(
        json.dumps({"guard_version": "3.2.8"}) + "\n", encoding="utf-8")
    (guard / "guard-audit-failures.json").write_text(
        json.dumps({"consecutive": 1}), encoding="utf-8")
    return guard


def assert_kept(guard):
    for name in ("guard.key", "mode.default",
                 "guard-audit.jsonl", "audit-sidecar-20261127.jsonl"):
        assert (guard / name).exists(), "默认卸载不应删除 %s" % name


def assert_ephemeral_gone(guard):
    for name in ("guard-probe.jsonl", "guard-audit-failures.json"):
        assert not (guard / name).exists(), "默认卸载应清理临时文件 %s" % name


def tree(root):
    out = []
    for p in sorted(Path(root).rglob("*")):
        out.append((str(p.relative_to(root)),
                    p.stat().st_size if p.is_file() else -1))
    return out


# ---------------------------------------------------------------------------
# ZCode
# ---------------------------------------------------------------------------

def test_zcode_install_uninstall_default_matrix(sandbox):
    env, home = sandbox
    r = run(INSTALL, env, "--targets", "zcode")
    assert r.returncode == 0, r.stdout + r.stderr
    guard = home / ".zcode" / "expert-system" / "guard"
    assert (guard / "guard.key").exists() and (guard / "mode.default").exists()
    key_before = (guard / "guard.key").read_text(encoding="utf-8")

    # 重装不换密钥（幂等）
    r = run(INSTALL, env, "--targets", "zcode")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (guard / "guard.key").read_text(encoding="utf-8") == key_before

    seed_runtime(home, ".zcode")
    cfg = home / ".zcode" / "cli" / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"hooks": {"enabled": True}}), encoding="utf-8")

    r = run(INSTALL, env, "--uninstall", "--zcode")
    out = r.stdout + r.stderr
    assert r.returncode == 0, out

    assert not (home / ".zcode" / "cli" / "plugins" / "cache"
                / "zcode-plugins-official" / "zcode-expert-system").exists()
    assert_kept(guard)
    assert_ephemeral_gone(guard)
    assert "保留" in out and "--purge" in out, "卸载提示必须写明数据保留口径与 --purge"

    first, basis, _ = doctor(env, "zcode")
    assert first == "MOUNTED=false", first
    assert basis.startswith("hooks_enabled_true_plugin_missing:"), basis


def test_zcode_install_uninstall_purge(sandbox):
    env, home = sandbox
    assert run(INSTALL, env, "--targets", "zcode").returncode == 0
    guard = seed_runtime(home, ".zcode")

    r = run(INSTALL, env, "--uninstall", "--zcode", "--purge")
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert not guard.exists(), "--purge 必须删除 expert-system/guard 全目录"
    assert not (home / ".zcode" / "expert-system").exists()
    first, basis, _ = doctor(env, "zcode")
    assert first == "MOUNTED=false"
    assert basis == "hooks_enabled_missing"


# ---------------------------------------------------------------------------
# Claude Code
# ---------------------------------------------------------------------------

def test_claude_install_uninstall_default_matrix(sandbox):
    env, home = sandbox
    r = run(INSTALL, env, "--targets", "claude-code")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "MOUNTED" in r.stdout and "--doctor --host=claude-code" in r.stdout

    guard = seed_runtime(home, ".claude")
    r = run(INSTALL, env, "--uninstall", "--claude-code")
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert_kept(guard)
    assert_ephemeral_gone(guard)
    assert "--purge" in out and "保留" in out

    first, basis, _ = doctor(env, "claude-code")
    assert first == "MOUNTED=false", first
    assert basis in ("audit_stale_plugin_missing", "no_mount_evidence"), basis


def test_claude_uninstall_purge_removes_whole_expert_system(sandbox):
    env, home = sandbox
    assert run(INSTALL, env, "--targets", "claude-code").returncode == 0
    seed_runtime(home, ".claude")
    r = run(INSTALL, env, "--uninstall", "--claude-code", "--purge")
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert not (home / ".claude" / "expert-system").exists(), \
        "Claude --purge 必须删除整个 expert-system（含审计与密钥）"


def test_claude_install_script_forwards_purge(sandbox):
    """独立脚本 `install-claude-code.js --uninstall --purge` 也必须透传。"""
    env, home = sandbox
    seed_runtime(home, ".claude")
    r = run(CC_INSTALL, env, "--uninstall", "--purge")
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert not (home / ".claude" / "expert-system").exists()


# ---------------------------------------------------------------------------
# Qoder
# ---------------------------------------------------------------------------

def test_qoder_install_uninstall_default_matrix(sandbox):
    env, home = sandbox
    r = run(QODER_INSTALL, env)
    assert r.returncode == 0, r.stdout + r.stderr

    guard = seed_runtime(home, ".qoder")
    r = run(QODER_INSTALL, env, "--uninstall")
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert_kept(guard)
    assert_ephemeral_gone(guard)
    assert not (home / ".qoder" / "skills" / "zcode-expert-system").exists()
    assert "--purge" in out and "保留" in out

    first, basis, _ = doctor(env, "qoder")
    assert first == "MOUNTED=false", first
    assert basis in ("audit_stale_plugin_missing", "no_mount_evidence"), basis


def test_qoder_uninstall_purge_removes_guard(sandbox):
    env, home = sandbox
    assert run(QODER_INSTALL, env).returncode == 0
    guard = seed_runtime(home, ".qoder")
    r = run(QODER_INSTALL, env, "--uninstall", "--purge")
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert not guard.exists(), "Qoder --purge 必须删除 expert-system/guard 全目录"


# ---------------------------------------------------------------------------
# dry-run 零写盘
# ---------------------------------------------------------------------------

def test_uninstall_dry_run_writes_nothing(sandbox):
    env, home = sandbox
    assert run(INSTALL, env, "--targets", "zcode").returncode == 0
    seed_runtime(home, ".zcode")
    before = tree(home)

    for extra in ((), ("--purge",)):
        r = run(INSTALL, env, "--uninstall", "--zcode", "--dry-run", *extra)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "卸载完成" not in (r.stdout + r.stderr), "dry-run 不得声称卸载完成"
        assert tree(home) == before, "dry-run 不得改动磁盘（extra=%r）" % (extra,)

    # Qoder 侧同一契约：dry-run 零写盘且不打印完成语
    assert run(QODER_INSTALL, env).returncode == 0
    qguard = seed_runtime(home, ".qoder")
    before = tree(home)
    r = run(QODER_INSTALL, env, "--uninstall", "--dry-run")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "卸载完成" not in (r.stdout + r.stderr)
    assert tree(home) == before
    assert (qguard / "guard.key").exists()


# ---------------------------------------------------------------------------
# 帮助文本 / 文档对齐
# ---------------------------------------------------------------------------

def test_help_texts_document_purge_and_retention(sandbox):
    env, _home = sandbox
    out = run(INSTALL, env, "--help").stdout
    for token in ("--purge", "guard.key", "mode.default", "审计"):
        assert token in out, "install.js --help 缺 %s" % token

    out = run(CC_INSTALL, env, "--help").stdout
    assert "--uninstall" in out and "--purge" in out

    out = run(QODER_INSTALL, env, "--help").stdout
    assert "--uninstall" in out and "--purge" in out and "guard.key" in out


def test_docs_describe_uninstall_matrix():
    """README 安装章必须写明卸载保留矩阵（安全口径，不可随文档裁剪丢失）。

    注意：`3.2.8` 是早期变更日志的版本引用，v3.3.1 起 README 收敛为 7 个对外章节，
    变更日志移出。卸载保留语义本身（--purge / guard.key / mode.default /
    guard-probe.jsonl / guard-audit.jsonl / MOUNTED=false）全部保留在安装章。
    """
    cn = README_CN.read_text(encoding="utf-8")
    for token in ("--purge", "guard.key", "mode.default", "guard-probe.jsonl",
                  "guard-audit.jsonl", "MOUNTED=false"):
        assert token in cn, "README_CN 缺 %s" % token

    en = README.read_text(encoding="utf-8")
    for token in ("--purge", "guard.key", "mode.default", "guard-probe.jsonl",
                  "MOUNTED=false"):
        assert token in en, "README 缺 %s" % token

    skill = SKILL.read_text(encoding="utf-8")
    for token in ("--doctor", "--host=", "--purge", "guard.key"):
        assert token in skill, "SKILL.md 缺 %s" % token
