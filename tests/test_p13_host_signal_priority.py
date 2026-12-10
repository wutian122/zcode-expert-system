"""宿主信号回归（P0-1）：ZCode 会话会同时注入 CLAUDE_*，宿主判定不得被误判。

背景（2026-12-01 实测；2026-12-04 于 ZCode 4.1.2 复测）：ZCode 会话 env 含
CLAUDE_PROJECT_DIR / CLAUDE_SESSION_ID / CLAUDE_CODE_SESSION_ID，
而 ZCODE_PLUGIN_ROOT / ZCODE_HOME 未设置。旧 HOST_ENV_SIGNALS 曾据此把 ZCode
判成 claude-code（审计落 ~/.claude、doctor 默认报 MOUNTED=false）。

契约（v3.4.0 起仅适配 ZCode）：
  1. 宿主信号只认 ZCODE_*：ZES_GUARD_HOST=zcode 显式 > ZCODE_* 信号 > ~/.zcode 目录推断；
  2. CLAUDE_* 不是宿主信号；Qoder 信号不再被识别；
  3. 都没有 → 首行 `MOUNTED=false (host=unknown)`、`TARGET_HOST=unknown`，rc 仍为 0。
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
GUARD = PROJECT_ROOT / "hooks" / "guard-dispatch.mjs"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="环境无 node，跳过宿主信号优先级测试")

# 父进程真实 env 必须整体剔除，否则本机 ZCode 会话注入的变量会污染判定。
_LEAK = (
    "ZES_GUARD_HOST", "ZES_GUARD_MODE", "ZES_GUARD_LOG_DIR", "ZES_GUARD_KEY_FILE",
    "QODER_HOME", "QODER_PRODUCT_ID", "CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR",
    "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID",
    "ZCODE_PLUGIN_ROOT", "ZCODE_HOME", "ZCODE_SESSION_ID",
    "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION",
)


def _doctor(env_extra, home, *extra_args):
    """清空泄漏变量、HOME 指向沙箱后跑只读 doctor，返回 (首行, {KEY: value})。"""
    env = {k: v for k, v in os.environ.items() if k not in _LEAK}
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env.update(env_extra)
    p = subprocess.run(
        ["node", str(GUARD), "--doctor", *extra_args], input=b"",
        capture_output=True, cwd=str(PROJECT_ROOT), env=env, timeout=60)
    out = p.stdout.decode("utf-8", "replace")
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace") + out
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    assert lines, out
    fields = {}
    for ln in lines[1:]:
        key, sep, value = ln.partition("=")
        if sep:
            fields.setdefault(key.strip(), value.strip())
    return lines[0], fields


def test_zcode_session_with_claude_signals_is_zcode(tmp_path):
    """ZCode 主症状：CLAUDE_PROJECT_DIR + ZCODE_SESSION_ID → 必须 zcode。"""
    _, f = _doctor({
        "CLAUDE_PROJECT_DIR": "E:/proj",
        "CLAUDE_SESSION_ID": "sess_x",
        "ZCODE_SESSION_ID": "sess_x",
    }, tmp_path)
    assert f["HOST"] == "zcode"
    assert f["HOST_SOURCE"] == "explicit"
    assert f["TARGET_HOST"] == "zcode"


def test_claude_only_signals_are_not_a_host(tmp_path):
    """只有 CLAUDE_*（ZCode 也会注入的兼容变量）不构成宿主信号：空 HOME → unknown。

    2026-12-10：CLAUDE_CODE_SESSION_ID 已改为 claude-code 的真实宿主信号
    （见 test_claude_code_session_signals_are_claude_code），本用例只保留
    ZCode 兼容变量。
    """
    first, f = _doctor({
        "CLAUDE_PROJECT_DIR": "E:/proj",
        "CLAUDE_SESSION_ID": "sess_x",
    }, tmp_path)
    assert f["TARGET_HOST"] == "unknown"
    assert first == "MOUNTED=false (host=unknown)"
    assert f["MOUNTED_BASIS"] == "host_unknown"


def test_claude_code_session_signals_are_claude_code(tmp_path):
    """2026-12-10（验收 X-宿主）：Claude Code 会话信号 → host=claude-code。"""
    _, f = _doctor({"CLAUDE_CODE_SESSION_ID": "sess_x"}, tmp_path)
    assert f["TARGET_HOST"] == "claude-code"
    assert f["HOST_SOURCE"] == "explicit"


def test_qoder_signals_are_not_a_host(tmp_path):
    """Qoder 信号不再被识别。"""
    _, f = _doctor({"QODER_HOME": "C:/qoder", "QODER_PRODUCT_ID": "x"}, tmp_path)
    assert f["TARGET_HOST"] == "unknown"


def test_zcode_runtime_env_signal(tmp_path):
    """ZCODE_RUNTIME_ENV 是 ZCode 实注入变量，应作为 zcode 信号。"""
    _, f = _doctor({"ZCODE_RUNTIME_ENV": "production"}, tmp_path)
    assert f["HOST"] == "zcode"
    assert f["HOST_SOURCE"] == "explicit"


def test_explicit_host_still_wins(tmp_path):
    """ZES_GUARD_HOST 最高优先，不被任何宿主 env 覆盖。"""
    _, f = _doctor({
        "ZES_GUARD_HOST": "zcode",
        "CLAUDE_PROJECT_DIR": "E:/proj",
        "QODER_HOME": "C:/qoder",
    }, tmp_path)
    assert f["HOST"] == "zcode"
    assert f["HOST_SOURCE"] == "explicit"
    assert f["TARGET_HOST"] == "zcode"


def test_host_arg_forces_zcode_when_undetectable(tmp_path):
    """`--host=zcode` 显式指定目标宿主：即使判定不出宿主（空 HOME、无信号）也按 zcode 诊断。"""
    first, f = _doctor({}, tmp_path, "--host=zcode")
    assert f["HOST"] == "zcode"
    assert f["HOST_SOURCE"] == "arg"
    assert f["TARGET_HOST"] == "zcode"
    assert first.startswith("MOUNTED=") and "host=unknown" not in first
    assert f["MOUNTED_BASIS"] == "hooks_enabled_missing"
    assert "/hooks/hooks.json (exists=true" in f["HOOK_FILE"].replace("\\", "/")
    assert ".zcode" in f["AUDIT_DIR"] and "expert-system" in f["AUDIT_DIR"]


def test_explicit_host_rejects_removed_hosts(tmp_path):
    """已移除宿主的强制值/`--host=` 参数都不生效：回落到判定结果（空 HOME → unknown）。

    2026-12-10：claude-code 已恢复为合法宿主，不再在排除列表内。
    """
    for removed in ("qoder",):
        _, f = _doctor({"ZES_GUARD_HOST": removed,
                        "CLAUDE_PROJECT_DIR": "E:/proj"}, tmp_path)
        assert f["TARGET_HOST"] == "unknown", removed
        assert f["HOST"] == "zcode", "unknown 时审计标签应回落 zcode：%r" % f
        assert f["HOST_SOURCE"] == "legacy"

        _, f = _doctor({}, tmp_path, "--host=" + removed)
        assert f["TARGET_HOST"] == "unknown", removed
        assert f["HOST_SOURCE"] == "legacy", "--host=%s 不应被当作 arg 接受" % removed


def test_zcode_dir_infers_zcode(tmp_path):
    """无任何信号时按 ~/.zcode 目录证据推断为 zcode（source=legacy）。"""
    (tmp_path / ".zcode").mkdir()
    _, f = _doctor({}, tmp_path)
    assert f["HOST"] == "zcode"
    assert f["HOST_SOURCE"] == "legacy"
    assert f["TARGET_HOST"] == "zcode"


def test_other_host_dirs_do_not_infer(tmp_path):
    """别的宿主家目录存在不参与推断。"""
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".qoder").mkdir()
    first, f = _doctor({}, tmp_path)
    assert f["TARGET_HOST"] == "unknown"
    assert first == "MOUNTED=false (host=unknown)"
