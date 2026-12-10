# -*- coding: utf-8 -*-
"""终审轮 11 · 宿主判定与挂载证据（P0-1 / P1-2 / P1-3 / P2-4）；v3.4.0 起仅 ZCode 宿主。

**这个文件要抓的破坏**

1. **别的宿主目录干扰判定（P0-1 的现状版）**：`~/.qoder`、`~/.claude`、`~/.qoder-cn`
   存在（哪怕是带 hooks 配置、守卫副本、`mode.default=enforce` 的「完整安装」）
   也不得改变 ZCode 的宿主判定、挂载结论、有效模式、审计落点——插件只适配
   ZCode，这些目录一概不读。
2. **P1-2**：`enabled:false` 的 basis 必须如实写 `hooks_enabled_false`；轮 12 窄化后
   同宿主只剩**一份**权威候选（`~/.zcode/cli/config.json`），保守性由「权威文件
   读不到/非 true 即 false」承担，非权威文件两个方向都不参与判定。
3. **P1-3**：安装器指引写「首行 MOUNTED」（doctor 的首行），并给出 `--host=zcode`。
4. **P2-4**：`PROBE=ok` 以 `guard-probe.jsonl` 的 `guard_version` 为准（声明 ≠ 实证），
   另出 `PROBE_SUPPORTED` 不夸大语义。

**安全闸**：HOME/USERPROFILE 重定向到 tmp_path，并断言 `expanduser('~')` 与 node
`os.homedir()` 都落在沙箱；本文件绝不触碰真实 `~/.zcode`。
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

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="环境无 node，跳过宿主挂载测试")

# 宿主判定/模式默认值必须由本文件自己控制：宿主 env 会掩盖「隐式判定」的断言。
# ZCode 会话会注入 CLAUDE_PROJECT_DIR 等兼容变量，一并清掉以保证隔离。
_LEAK_VARS = (
    "ZES_GUARD_HOST", "ZES_GUARD_MODE", "ZES_GUARD_LOG_DIR",
    "CLAUDE_PLUGIN_ROOT",
    "CLAUDE_PROJECT_DIR", "ZCODE_PLUGIN_ROOT", "ZCODE_HOME",
    "ZCODE_SESSION_ID", "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION",
    "ZES_GUARD_KEY_FILE",
)

# 「别的宿主」的一份完整安装素材：用户配置里注册了 hook + 守卫部署副本在位。
OTHER_HOST_HOOK_SETTINGS = {"hooks": {"PreToolUse": [{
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


def plant_other_host_install(home, host_dir):
    """在别的宿主家目录里放一份「看起来装好了」的素材：注册了 hook 的用户配置
    + 守卫部署副本。若守卫仍读这些路径，就会把别的宿主误报成已挂载。"""
    base = home / host_dir
    base.mkdir(parents=True, exist_ok=True)
    (base / "settings.json").write_text(
        json.dumps(OTHER_HOST_HOOK_SETTINGS, ensure_ascii=False), encoding="utf-8")
    p = base / "skills" / "zcode-expert-system" / "hooks" / "guard-dispatch.mjs"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("// deployed\n", encoding="utf-8")
    return base


def zcode_config(home, enabled):
    cfg = home / ".zcode" / "cli" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"hooks": {"enabled": enabled}}), encoding="utf-8")
    return cfg


def deploy_zcode_guard(home):
    """ZCode 的部署副本：插件缓存根 hooks/guard-dispatch.mjs。"""
    plugin = (home / ".zcode" / "cli" / "plugins" / "cache"
              / "zcode-plugins-official" / "zcode-expert-system" / "hooks"
              / "guard-dispatch.mjs")
    plugin.parent.mkdir(parents=True)
    plugin.write_text("// deployed\n", encoding="utf-8")
    return plugin


def last_audit(home):
    f = home / ".zcode" / "expert-system" / "guard" / "guard-audit.jsonl"
    assert f.is_file(), "审计未落到 ~/.zcode（%s）" % f
    return json.loads(f.read_text(encoding="utf-8").splitlines()[-1])


def unregistered_dispatch():
    return {"hook_event_name": "PreToolUse", "tool_name": "Task",
            "tool_input": {"subagent_type": "幽灵专家"}}


# ---------------------------------------------------------------------------
# 宿主判定：只认 ZCode 自己的证据
# ---------------------------------------------------------------------------

def test_doctor_zcode_ignores_stray_empty_qoder_dir(sandbox):
    """`~/.qoder`（空）+ `~/.zcode` 的 enforce 默认值 → doctor 必须报 enforce。"""
    env, home = sandbox
    (home / ".qoder").mkdir()
    write_mode_default(home, "enforce", ".zcode")
    info, _p = doctor(env, host="zcode")
    assert info["HOST"] == "zcode"
    assert info["MODE"] == "enforce", "空 ~/.qoder 让 enforce 默认值被静默忽略"
    assert info["MODE_SOURCE"] == "installer_default"
    assert ".zcode" + os.sep + "expert-system" in info["MODE_DEFAULT_PATH"]
    # 无 hooks.enabled → 未挂载；不得因 ~/.qoder 存在而 true
    assert info["MOUNTED[ZCODE]"] == "false"
    assert info["MOUNTED"] == "false"


def test_doctor_default_host_prefers_zcode_evidence(sandbox):
    """无显式宿主 env：`~/.zcode` 有守卫目录证据 → 目标宿主 zcode。"""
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


def test_doctor_does_not_borrow_other_host_mount(sandbox):
    """别的宿主「装好了」、ZCode 无 hooks.enabled → ZCode 必须 false。"""
    env, home = sandbox
    plant_other_host_install(home, ".qoder")
    cfg = home / ".zcode" / "cli" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"hooks": {}}), encoding="utf-8")

    info, _p = doctor(env)
    assert info["TARGET_HOST"] == "zcode"
    assert info["MOUNTED"] == "false", "用别的宿主的配置替 ZCode 作证"
    assert info["MOUNTED[ZCODE]"] == "false"
    # doctor 不再为别的宿主出挂载行
    assert "MOUNTED[QODER]" not in info and "MOUNTED[CLAUDE]" not in info


def test_other_host_full_install_alone_is_not_mounted(sandbox):
    """只有别的宿主的「完整安装」→ 判定不出宿主、未挂载（不借证据报 true）。"""
    env, home = sandbox
    plant_other_host_install(home, ".qoder-cn")
    info, _p = doctor(env)
    assert info["TARGET_HOST"] == "unknown"
    assert info["MOUNTED"] == "false"
    assert info["MOUNTED_BASIS"] == "host_unknown"


def test_explicit_zcode_host_ignores_other_host_install(sandbox):
    """`--host=zcode` 显式指定时，别的宿主素材同样不构成挂载证据。"""
    env, home = sandbox
    plant_other_host_install(home, ".claude")
    info, _p = doctor(env, host="zcode")
    assert info["HOST"] == "zcode" and info["HOST_SOURCE"] == "arg"
    assert info["MOUNTED"] == "false"
    assert info["MOUNTED_BASIS"] == "hooks_enabled_missing"


# ---------------------------------------------------------------------------
# 模式默认值：只读 ~/.zcode（别的宿主目录的默认值不参与）
# ---------------------------------------------------------------------------

def test_other_host_default_enforce_is_not_read(sandbox):
    """`~/.qoder` 的 default=enforce 不参与 ZCode 的有效模式判定。"""
    env, home = sandbox
    write_mode_default(home, "enforce", ".qoder")

    # 无 env：别的宿主目录里的默认值若被读进来，会被抬成 enforce
    info, _p = doctor(env)
    assert info["MODE"] == "shadow"
    assert info["MODE_SOURCE"] == "builtin_shadow"
    assert info["MODE_DEFAULT_PATH"] == "none"

    # env=off：off 不拦截（off 模式不记账，故以 rc 与 doctor 双重确认）
    p = run_guard(unregistered_dispatch(), env, mode="off")
    assert p.returncode == 0, "别的宿主目录里的 enforce 默认值被读了进来"
    p = run_guard(b"", env, mode="off", args=("--doctor",))
    info = parse_doctor(p.stdout.decode("utf-8", "replace"))
    assert info["MODE"] == "off" and info["MODE_SOURCE"] == "host_env"


def test_other_host_enforce_does_not_raise_zcode_shadow(sandbox):
    """`.zcode=shadow` + `.claude=enforce` → shadow，来源仍指向 .zcode 的文件。"""
    env, home = sandbox
    write_mode_default(home, "shadow", ".zcode")
    write_mode_default(home, "enforce", ".claude")
    p = run_guard(unregistered_dispatch(), env)
    assert p.returncode == 0
    rec = last_audit(home)
    assert rec["mode"] == "shadow"
    assert rec["mode_source"] == "installer_default"
    assert ".claude" not in rec["mode_default_path"]
    assert os.path.join(".zcode", "expert-system", "guard", "mode.default") \
        in rec["mode_default_path"]


# ---------------------------------------------------------------------------
# P1-2：挂载证据三态（轮 12：唯一权威候选，非权威文件不参与判定）
# ---------------------------------------------------------------------------

def test_hooks_enabled_false_basis_is_truthful(sandbox):
    env, home = sandbox
    zcode_config(home, False)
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
    primary = zcode_config(home, True)
    secondary = home / ".zcode" / "config.json"
    secondary.write_text(json.dumps({"hooks": {"enabled": False}}), encoding="utf-8")
    # 配置 true **且** 部署副本在位才算挂载（卸载后 hooks.enabled 仍在不得假 true）
    deploy_zcode_guard(home)
    info, _p = doctor(env, host="zcode")
    assert info["MOUNTED[ZCODE]"] == "true", "非权威 false 不得压掉权威 true"
    assert info["MOUNTED_BASIS"] == "hooks_enabled_true:" + str(primary)


def test_mounted_true_when_hooks_enabled_and_host_forced(sandbox):
    env, home = sandbox
    cfg = zcode_config(home, True)
    deploy_zcode_guard(home)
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
    """`ZES_GUARD_HOST=zcode` 显式声明 → 审计 host=zcode，`host_source=explicit`。"""
    env, home = sandbox
    p = run_guard(unregistered_dispatch(), dict(env, ZES_GUARD_HOST="zcode"))
    assert p.returncode == 0
    rec = last_audit(home)
    assert rec["host"] == "zcode"
    assert rec["host_source"] == "explicit"
    assert rec["mode"] == "shadow"


@pytest.mark.parametrize("removed", ["qoder"])
def test_audit_ignores_removed_host_force(sandbox, removed):
    """`ZES_GUARD_HOST=<不支持宿主>` 不生效：审计仍记 zcode、落 ~/.zcode。

    2026-12-10：参数列表移除 claude-code——它已恢复为合法宿主（见下一条用例）。
    """
    env, home = sandbox
    p = run_guard(unregistered_dispatch(), dict(env, ZES_GUARD_HOST=removed))
    assert p.returncode == 0
    rec = last_audit(home)
    assert rec["host"] == "zcode"
    assert rec["host_source"] == "legacy"
    assert not (home / ".claude" / "expert-system").exists()
    assert not (home / ".qoder" / "expert-system").exists()


def test_audit_accepts_claude_code_host(sandbox):
    """2026-12-10（验收 X-宿主）：claude-code 是合法宿主，审计落 ~/.claude/zes-guard。"""
    env, home = sandbox
    p = run_guard(unregistered_dispatch(), dict(env, ZES_GUARD_HOST="claude-code"))
    assert p.returncode == 0
    f = home / ".claude" / "zes-guard" / "guard-audit.jsonl"
    assert f.is_file(), "claude-code 会话的审计应落 ~/.claude/zes-guard"
    rec = json.loads(f.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["host"] == "claude-code"
    assert rec["host_source"] == "explicit"


def test_audit_marks_legacy_source_when_inferred(sandbox):
    """无显式信号、靠宿主目录证据判定 → `host_source=legacy`（不冒充 explicit）。"""
    env, home = sandbox
    write_mode_default(home, "shadow", ".zcode")
    run_guard(unregistered_dispatch(), env)
    rec = last_audit(home)
    assert rec["host"] == "zcode"
    assert rec["host_source"] == "legacy"
