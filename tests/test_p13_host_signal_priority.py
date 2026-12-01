"""P0-1 回归：ZCode 会话会同时注入 CLAUDE_*，宿主判定不得被误判为 claude-code。

背景（2026-12-01 实测）：ZCode 会话 env 含 CLAUDE_PROJECT_DIR / CLAUDE_SESSION_ID，
而 ZCODE_PLUGIN_ROOT / ZCODE_HOME 未设置；旧 HOST_ENV_SIGNALS 把 claude-code 排在
首位且 zcode 只认 PLUGIN_ROOT/HOME，导致 HOST=claude-code、审计落 ~/.claude。

契约：
  1. ZES_GUARD_HOST 显式 > zcode 信号 > qoder 信号 > claude 信号；
  2. 真实 Claude Code 会话（无 ZCODE_*/QODER_*）仍判 claude-code；
  3. Qoder（Claude 兼容 fork，可能同时注入 CLAUDE_*）判 qoder。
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

# 父进程真实 env 必须整体剔除，否则本机 ZCode 会话的 CLAUDE_*/ZCODE_* 会污染判定。
_LEAK = (
    "ZES_GUARD_HOST", "ZES_GUARD_MODE", "ZES_GUARD_LOG_DIR", "ZES_GUARD_KEY_FILE",
    "QODER_HOME", "QODER_PRODUCT_ID", "CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR",
    "CLAUDE_SESSION_ID", "CLAUDE_CODE_SESSION_ID",
    "ZCODE_PLUGIN_ROOT", "ZCODE_HOME", "ZCODE_SESSION_ID",
    "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION",
)


def _doctor_host(env_extra):
    """清空泄漏变量后注入 env_extra，返回 doctor 的 HOST= 值。"""
    env = {k: v for k, v in os.environ.items() if k not in _LEAK}
    env.update(env_extra)
    p = subprocess.run(
        ["node", str(GUARD), "--doctor"], input=b"", capture_output=True,
        cwd=str(PROJECT_ROOT), env=env, timeout=60)
    out = p.stdout.decode("utf-8", "replace")
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
    host = None
    for line in out.splitlines():
        if line.startswith("HOST="):
            host = line.split("=", 1)[1].strip()
    assert host, out
    return host


def test_zcode_session_with_claude_signals_is_zcode():
    """ZCode 主症状：CLAUDE_PROJECT_DIR + ZCODE_SESSION_ID → 必须 zcode。"""
    assert _doctor_host({
        "CLAUDE_PROJECT_DIR": "E:/proj",
        "CLAUDE_SESSION_ID": "sess_x",
        "ZCODE_SESSION_ID": "sess_x",
    }) == "zcode"


def test_qoder_with_claude_signals_is_qoder():
    """Qoder 是 Claude 兼容 fork：CLAUDE_PROJECT_DIR + QODER_HOME → 必须 qoder。"""
    assert _doctor_host({
        "CLAUDE_PROJECT_DIR": "E:/proj",
        "QODER_HOME": "C:/qoder",
    }) == "qoder"


def test_pure_claude_stays_claude():
    """真实 Claude Code 会话（无 ZCODE_*/QODER_*）→ 仍 claude-code。"""
    assert _doctor_host({"CLAUDE_PROJECT_DIR": "E:/proj"}) == "claude-code"


def test_zcode_runtime_env_signal():
    """ZCODE_RUNTIME_ENV 是 ZCode 实注入变量，应作为 zcode 信号。"""
    assert _doctor_host({"ZCODE_RUNTIME_ENV": "production"}) == "zcode"


def test_explicit_host_still_wins():
    """ZES_GUARD_HOST 最高优先，不被任何宿主 env 覆盖。"""
    assert _doctor_host({
        "ZES_GUARD_HOST": "qoder",
        "ZCODE_SESSION_ID": "sess_x",
        "CLAUDE_PROJECT_DIR": "E:/proj",
    }) == "qoder"
