# -*- coding: utf-8 -*-
"""终审轮 11 · 混合宿主（P0-1）+ 挂载证据（P1-2/P1-3）+ 探针（P2-4）。

**这个文件要抓的破坏**

1. **P0-1(a) 串宿主**：`~/.qoder`（空目录）存在就判 HOST=qoder，于是
   `~/.zcode/expert-system/guard/mode.default=enforce` 被静默忽略，doctor 报
   `MODE=shadow`——安装器承诺的保护根本不存在。
2. **P0-1(b) 借证据**：两宿主并存时，用 Qoder settings 里注册的 hook 替 ZCode
   报 `MOUNTED=true`，而 `~/.zcode/cli/config.json` 根本没有 `hooks.enabled`，
   ZCode 实际零防护。
3. **P0-1 之三**：`mode.default` 只读「当前宿主」目录，另一宿主写入的更严默认
   被忽略。默认值只能收紧 → 取**所有存在宿主**的最严一档（off<shadow<enforce）。
4. **P1-2**：`enabled:false` 的 basis 必须如实写 `hooks_enabled_false`；同宿主
   多候选配置文件不得由任一 `true` 覆盖另一 `false`（取最保守）。—— 轮 12 窄化后
   同宿主只剩**一份**权威候选（`~/.zcode/cli/config.json`），保守性由「权威文件
   读不到/非 true 即 false」承担，非权威文件两个方向都不参与判定。
5. **P1-3**：安装器指引写「末行 MOUNTED」，而 MOUNTED 是 doctor 的**首行**；
   且没告诉用户 `--host=` 可显式指定宿主。
6. **P2-4**：`PROBE=ok` 曾只看 hook 配置「声明了 SessionStart」，声明 ≠ 实证。
   改为以 `guard-probe.jsonl` 的 `guard_version` 为准，另出 `PROBE_SUPPORTED`
   不夸大语义。

**安全闸**（同 test_m5_mount）：HOME/USERPROFILE 重定向到 tmp_path，并断言
`expanduser('~')` 与 node `os.homedir()` 都落在沙箱；本文件绝不触碰真实
`~/.zcode`、`~/.claude`、`~/.qoder*`。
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


def _guard_version() -> str:
    """从守卫源码读 GUARD_VERSION——避免版本 bump 后测试硬编码过期。"""
    m = re.search(r"GUARD_VERSION = '([^']+)'", GUARD.read_text(encoding="utf-8"))
    assert m, "守卫源码缺 GUARD_VERSION 常量"
    return m.group(1)
INSTALL_ZCODE = PROJECT_ROOT / "scripts" / "install.js"
INSTALL_CLAUDE = PROJECT_ROOT / "scripts" / "install-claude-code.js"
INSTALL_QODER = PROJECT_ROOT / "scripts" / "install-qoder.js"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="环境无 node，跳过混合宿主挂载测试")

# 宿主判定/模式默认值必须由本文件自己控制：宿主 env 会掩盖「隐式判定」的断言。
_LEAK_VARS = (
    "ZES_GUARD_HOST", "ZES_GUARD_MODE", "ZES_GUARD_LOG_DIR",
    "QODER_HOME", "QODER_PRODUCT_ID", "CLAUDE_PLUGIN_ROOT",
    "CLAUDE_PROJECT_DIR", "ZCODE_PLUGIN_ROOT", "ZCODE_HOME",
    "ZCODE_SESSION_ID", "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION",
    "ZES_GUARD_KEY_FILE",
)

QODER_HOOK_SETTINGS = {"hooks": {"PreToolUse": [{
    "matcher": "Agent|Task|Workflow",
    "hooks": [{"type": "command",
               "command": 'node "<SKILL_DIR>/hooks/guard-dispatch.mjs"'}],
}]}}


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

def run_guard(payload, env, *, mode=None, args=()):
    e = dict(env)
    e.pop("ZES_GUARD_MODE", None)
    if mode:
        e["ZES_GUARD_MODE"] = mode
    stdin = payload if isinstance(payload, (bytes, bytearray)) else (
        payload if isinstance(payload, str) else json.dumps(payload))
    if isinstance(stdin, str):
        stdin = stdin.encode("utf-8")
    return subprocess.run(
        ["node", str(GUARD)] + list(args), input=stdin, capture_output=True,
        cwd=str(PROJECT_ROOT), env=e, timeout=60)


def doctor(env, host=None):
    args = ("--doctor",) if host is None else ("--doctor", "--host=" + host)
    p = run_guard(b"", env, args=args)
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


def write_mode_default(home, value, host=".zcode"):
    d = home / host / "expert-system" / "guard"
    d.mkdir(parents=True, exist_ok=True)
    (d / "mode.default").write_text(value + "\n", encoding="utf-8")


def deploy_qoder_guard(home, host_dir):
    """轮 14：Qoder 的部署副本 = `<host>/skills/<name>/hooks/guard-dispatch.mjs`。"""
    p = home / host_dir / "skills" / "zcode-expert-system" / "hooks" / "guard-dispatch.mjs"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("// deployed\n", encoding="utf-8")
    return p


def last_audit(home, host=".zcode"):
    f = home / host / "expert-system" / "guard" / "guard-audit.jsonl"
    assert f.is_file(), "审计未落到 %s（%s）" % (f, host)
    return json.loads(f.read_text(encoding="utf-8").splitlines()[-1])


def unregistered_dispatch():
    return {"hook_event_name": "PreToolUse", "tool_name": "Task",
            "tool_input": {"subagent_type": "幽灵专家"}}


# ---------------------------------------------------------------------------
# P0-1(a)：空 ~/.qoder 不得抢走宿主判定
# ---------------------------------------------------------------------------

def test_doctor_zcode_ignores_stray_empty_qoder_dir(sandbox):
    """`~/.qoder`（空）+ `~/.zcode` 的 enforce 默认值 → doctor 必须报 enforce。"""
    env, home = sandbox
    (home / ".qoder").mkdir()
    write_mode_default(home, "enforce", ".zcode")
    info, _p = doctor(env, host="zcode")
    assert info["HOST"] == "zcode"
    assert info["MODE"] == "enforce", "空 ~/.qoder 让 enforce 默认值被静默忽略（P0-1a）"
    assert info["MODE_SOURCE"] == "installer_default"
    assert ".zcode" + os.sep + "expert-system" in info["MODE_DEFAULT_PATH"]
    # 无 hooks.enabled → 未挂载；不得因 ~/.qoder 存在而 true
    assert info["MOUNTED[ZCODE]"] == "false"
    assert info["MOUNTED"] == "false"


def test_doctor_default_host_prefers_zcode_evidence(sandbox):
    """无显式宿主 env：`~/.zcode` 有守卫目录证据 → 目标宿主 zcode（旧实现判 qoder）。"""
    env, home = sandbox
    (home / ".qoder").mkdir()
    write_mode_default(home, "shadow", ".zcode")
    info, _p = doctor(env)
    assert info["TARGET_HOST"] == "zcode"
    assert info["HOST_SOURCE"] == "legacy", "目录推断必须标明非显式来源"


def test_doctor_unknown_host_reports_unmounted(sandbox):
    """什么都没有 → 目标宿主 unknown，MOUNTED=false 且注明（不猜 zcode 有防护）。"""
    env, home = sandbox
    info, _p = doctor(env)
    assert info["TARGET_HOST"] == "unknown"
    assert info["MOUNTED"] == "false"
    assert info["_detail"]["MOUNTED"].get("host") == "unknown"


# ---------------------------------------------------------------------------
# P0-1(b)：两宿主并存不得借用对方的挂载证据
# ---------------------------------------------------------------------------

def test_doctor_does_not_borrow_qoder_mount_for_zcode(sandbox):
    """Qoder 注册了 hook、ZCode 无 hooks.enabled → 目标 zcode 必须 false。"""
    env, home = sandbox
    qoder = home / ".qoder"
    qoder.mkdir()
    (qoder / "settings.json").write_text(
        json.dumps(QODER_HOOK_SETTINGS, ensure_ascii=False), encoding="utf-8")
    # 轮 14：settings 只是声明，挂载还要求部署副本在位
    deploy_qoder_guard(home, ".qoder")
    cfg = home / ".zcode" / "cli" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"hooks": {}}), encoding="utf-8")

    info, _p = doctor(env)
    assert info["TARGET_HOST"] == "zcode"
    assert info["MOUNTED"] == "false", "用 Qoder settings 替 ZCode 作证（P0-1b）"
    assert info["MOUNTED[ZCODE]"] == "false"
    assert info["MOUNTED[QODER]"] == "true", "Qoder 自身证据仍须如实报告"
    assert info["MOUNTED[CLAUDE]"] == "false"


def test_doctor_qoder_cn_alone_behaviour_unchanged(sandbox):
    """只有 `~/.qoder-cn`：仍判 qoder、已挂载、探针不支持 → degraded。"""
    env, home = sandbox
    cn = home / ".qoder-cn"
    cn.mkdir()
    (cn / "settings.json").write_text(
        json.dumps(QODER_HOOK_SETTINGS, ensure_ascii=False), encoding="utf-8")
    # 轮 14：settings 只是声明，挂载还要求部署副本在位
    deploy_qoder_guard(home, ".qoder-cn")
    info, _p = doctor(env)
    assert info["HOST"] == "qoder"
    assert info["TARGET_HOST"] == "qoder"
    assert info["MOUNTED"] == "true"
    assert "MOUNTED_BASIS=host_settings_hook" in info["_raw"]
    assert info["MOUNTED[QODER]"] == "true"
    assert info["PROBE"] == "degraded"
    assert info["PROBE_SUPPORTED"] == "false"


# ---------------------------------------------------------------------------
# P0-1 之三：mode.default 全宿主取最严
# ---------------------------------------------------------------------------

def test_env_off_cannot_downgrade_other_host_default_enforce(sandbox):
    """env=off + `~/.qoder` 的 default=enforce → enforce（默认值只允许收紧）。"""
    env, home = sandbox
    (home / ".qoder").mkdir()
    write_mode_default(home, "enforce", ".qoder")
    p = run_guard(unregistered_dispatch(), env, mode="off")
    assert p.returncode == 2, "另一宿主的 enforce 默认值被忽略（P0-1 之三）"
    rec = last_audit(home, ".qoder")
    assert rec["mode"] == "enforce"
    assert rec["mode_source"] == "installer_default"
    assert rec["mode_default_path"].endswith(
        os.path.join(".qoder", "expert-system", "guard", "mode.default"))


def test_other_host_enforce_wins_over_shadow(sandbox):
    """`.zcode=shadow` + `.claude=enforce` → enforce，且来源指向更严的那个文件。"""
    env, home = sandbox
    write_mode_default(home, "shadow", ".zcode")
    write_mode_default(home, "enforce", ".claude")
    p = run_guard(unregistered_dispatch(), env)
    assert p.returncode == 2
    rec = last_audit(home, ".zcode")
    assert rec["mode"] == "enforce"
    assert rec["mode_source"] == "installer_default"
    assert ".claude" in rec["mode_default_path"]


# ---------------------------------------------------------------------------
# P1-2：挂载证据三态（轮 12：唯一权威候选，非权威文件不参与判定）
# ---------------------------------------------------------------------------

def test_hooks_enabled_false_basis_is_truthful(sandbox):
    env, home = sandbox
    cfg = home / ".zcode" / "cli" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"hooks": {"enabled": False}}), encoding="utf-8")
    info, _p = doctor(env, host="zcode")
    assert info["MOUNTED"] == "false"
    assert info["MOUNTED_BASIS"] == "hooks_enabled_false"
    assert info["MOUNTED[ZCODE]"] == "false"


def test_authoritative_true_not_overridden_by_non_authoritative_false(sandbox):
    """轮 12：`cli/config.json`=true 与 `~/.zcode/config.json`=false 并存 → true。

    非权威文件（`~/.zcode/config.json`、`~/.zcode/settings.json`）不再是证据，
    两个方向都不参与判定：写 false 不能把权威 true 压下来（本用例），写 true
    也不能造出挂载（见 test_review_round12_zcode_config_authority.py）。
    「宁可误报未挂载」的保守性由**权威文件本身**承担（false/unreadable/missing
    均判 false），不靠把别人的文件也读进来。
    """
    env, home = sandbox
    primary = home / ".zcode" / "cli" / "config.json"
    primary.parent.mkdir(parents=True)
    primary.write_text(json.dumps({"hooks": {"enabled": True}}), encoding="utf-8")
    secondary = home / ".zcode" / "config.json"
    secondary.write_text(json.dumps({"hooks": {"enabled": False}}), encoding="utf-8")
    # v3.2.8：配置 true **且** 部署副本在位才算挂载（卸载后 hooks.enabled 仍在
    # 不得假 true），所以这里补一个部署副本里的守卫文件。
    plugin = (home / ".zcode" / "cli" / "plugins" / "cache"
              / "zcode-plugins-official" / "zcode-expert-system" / "hooks"
              / "guard-dispatch.mjs")
    plugin.parent.mkdir(parents=True)
    plugin.write_text("// deployed\n", encoding="utf-8")
    info, _p = doctor(env, host="zcode")
    assert info["MOUNTED[ZCODE]"] == "true", "非权威 false 不得压掉权威 true"
    assert info["MOUNTED_BASIS"] == "hooks_enabled_true:" + str(primary)


def test_mounted_true_when_hooks_enabled_and_host_forced(sandbox):
    env, home = sandbox
    cfg = home / ".zcode" / "cli" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"hooks": {"enabled": True}}), encoding="utf-8")
    plugin = (home / ".zcode" / "cli" / "plugins" / "cache"
              / "zcode-plugins-official" / "zcode-expert-system" / "hooks"
              / "guard-dispatch.mjs")
    plugin.parent.mkdir(parents=True)
    plugin.write_text("// deployed\n", encoding="utf-8")
    info, _p = doctor(env, host="zcode")
    assert info["MOUNTED"] == "true"
    assert info["MOUNTED[ZCODE]"] == "true"
    assert info["MOUNTED_BASIS"] == "hooks_enabled_true:" + str(cfg), \
        "true 的 basis 必须带上胜出的权威文件路径"


# ---------------------------------------------------------------------------
# P1-3：安装器指引 —— 首行 MOUNTED + --host 显式指定
# ---------------------------------------------------------------------------

def test_zcode_installer_guide_says_first_line_mounted(sandbox):
    env, home = sandbox
    r = subprocess.run(["node", str(INSTALL_ZCODE), "--dry-run"], env=env,
                       capture_output=True, text=True, timeout=600,
                       cwd=str(PROJECT_ROOT), encoding="utf-8", errors="replace")
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert "--doctor --host=zcode" in out, "指引未给 --host 显式宿主"
    assert "首行" in out, "指引仍写错 MOUNTED 的行位置（P1-3）"
    assert "末行" not in out, "指引仍写「末行 MOUNTED」（MOUNTED 是首行）"


@pytest.mark.parametrize("script,host", [
    (INSTALL_CLAUDE, "claude-code"),
    (INSTALL_QODER, "qoder"),
])
def test_other_installers_guide_uses_host_flag(script, host):
    """Claude/Qoder 的指引同样按宿主给 `--doctor --host=`，且写「首行」。"""
    text = Path(script).read_text(encoding="utf-8")
    assert "--doctor --host=" + host in text
    assert "末行应为 MOUNTED" not in text
    assert "首行" in text


# ---------------------------------------------------------------------------
# P2-4：PROBE 以 guard-probe.jsonl 的 guard_version 为准
# ---------------------------------------------------------------------------

def test_probe_degraded_when_declared_but_no_line(sandbox):
    env, home = sandbox
    info, _p = doctor(env, host="zcode")
    assert info["PROBE_SUPPORTED"] == "true", "hooks.json 确实声明了 SessionStart"
    assert info["PROBE"] == "degraded", "声明 ≠ 实证（P2-4）"


def test_probe_ok_when_matching_version_line_exists(sandbox):
    env, home = sandbox
    gd = home / ".zcode" / "expert-system" / "guard"
    gd.mkdir(parents=True)
    (gd / "guard-probe.jsonl").write_text(
        json.dumps({"ts": "2026-01-01T00:00:00Z", "host": "zcode",
                    "guard_version": _guard_version()}) + "\n", encoding="utf-8")
    info, _p = doctor(env, host="zcode")
    assert info["PROBE"] == "ok"


def test_probe_degraded_when_version_mismatch(sandbox):
    env, home = sandbox
    gd = home / ".zcode" / "expert-system" / "guard"
    gd.mkdir(parents=True)
    (gd / "guard-probe.jsonl").write_text(
        json.dumps({"guard_version": "3.2.7"}) + "\n", encoding="utf-8")
    info, _p = doctor(env, host="zcode")
    assert info["PROBE"] == "degraded", "旧版本探针行不得算 ok"


# ---------------------------------------------------------------------------
# 审计溯源：host + host_source（explicit | legacy）
# ---------------------------------------------------------------------------

def test_audit_marks_explicit_host_source(sandbox):
    """`ZES_GUARD_HOST` 显式声明 → 审计 host 用它，`host_source=explicit`。"""
    env, home = sandbox
    p = run_guard(unregistered_dispatch(), dict(env, ZES_GUARD_HOST="claude-code"))
    assert p.returncode == 0
    rec = last_audit(home, ".claude")
    assert rec["host"] == "claude-code"
    assert rec["host_source"] == "explicit"
    assert rec["mode"] == "shadow"


def test_audit_marks_legacy_source_when_inferred(sandbox):
    """无显式信号、靠宿主目录证据判定 → `host_source=legacy`（不冒充 explicit）。"""
    env, home = sandbox
    write_mode_default(home, "shadow", ".zcode")
    run_guard(unregistered_dispatch(), env)
    rec = last_audit(home, ".zcode")
    assert rec["host"] == "zcode"
    assert rec["host_source"] == "legacy"
