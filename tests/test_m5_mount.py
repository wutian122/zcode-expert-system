# -*- coding: utf-8 -*-
"""M5 · 守卫挂载验收测试（plan v2 §7.1-§7.6；v3.4.0 起仅 ZCode 宿主）。

**这个文件要抓的破坏**

1. **审计/密钥落点漂移**：守卫的审计目录与密钥候选只能落 `~/.zcode`。别的
   宿主家目录（`~/.claude`、`~/.qoder*`）存在时不得把审计或密钥判定引走——
   否则 `doctor` 报 KEY 缺失、审计「从未发生」，而实际在跑。
2. **doctor 缺失（P0-1 的诊断面）**：ZCode 只从 `<pluginRoot>/hooks/hooks.json`
   加载 hooks，且宿主的 `hookRunner` 构造门是 `config.hooks?.enabled`（已对
   宿主 bundle 只读核对）。插件侧无法写用户级 settings（D6=(a)），所以必须
   有一条**只读诊断命令**能回答「到底挂没挂」。
3. **模式默认值（§7.4）**：`ZES_GUARD_MODE` 无法经 `hooks.json` 注入（process
   型钩子 schema 无 env 字段）。安装器写用户级 `mode.default`，守卫取
   `strictest(env, mode.default)`——**只允许收紧，不允许放松**，且必须是
   `installer_default` 而非 `builtin_shadow`（否则审计无法回答「模式从哪来」）。
4. **探针（§7.5）**：新会话证明「装的是新包、跑的是新代码」，以
   `guard-probe.jsonl` 的 `guard_version` 为准（声明 ≠ 实证）。

**安全闸**：所有用例把 HOME/USERPROFILE 重定向到 `tmp_path` 并在 fixture 里
断言 `expanduser('~')` 与 node `os.homedir()` 都落在沙箱，任一不过即整批
skip——本文件绝不触碰真实 `~/.zcode`。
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
ZCODE_HOOKS = PROJECT_ROOT / "hooks" / "hooks.json"
INSTALL_ZCODE = PROJECT_ROOT / "scripts" / "install.js"


def _guard_version() -> str:
    """从守卫源码读 GUARD_VERSION——避免版本 bump 后测试硬编码过期。"""
    m = re.search(r"GUARD_VERSION = '([^']+)'", GUARD.read_text(encoding="utf-8"))
    assert m, "守卫源码缺 GUARD_VERSION 常量"
    return m.group(1)

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="环境无 node，跳过 M5 挂载测试")

# 本文件必须自己控制这些变量：autouse 的 ZES_GUARD_KEY_FILE 会掩盖「密钥候选
# 顺序」的断言，宿主 env 会掩盖「模式默认值」的断言。
# 宿主判定是「显式 env 优先」，因此每个宿主 env 都要清掉（ZCode 会话会注入
# ZCODE_SESSION_ID 与 CLAUDE_PROJECT_DIR 等，漏清就会把沙箱用例判成 explicit）。
_LEAK_VARS = ("ZES_GUARD_MODE", "ZES_GUARD_LOG_DIR",
              "CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR",
              "ZCODE_PLUGIN_ROOT", "ZCODE_HOME", "ZES_GUARD_HOST",
              "ZCODE_SESSION_ID", "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION",
              "ZES_GUARD_KEY_FILE")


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

def run_guard(payload, env, *, mode=None, args=(), cwd=None):
    e = dict(env)
    e.pop("ZES_GUARD_MODE", None)
    if mode:
        e["ZES_GUARD_MODE"] = mode
    stdin = payload if isinstance(payload, (bytes, bytearray)) else (
        payload if isinstance(payload, str) else json.dumps(payload))
    if isinstance(stdin, str):
        stdin = stdin.encode("utf-8")
    p = subprocess.run(
        ["node", str(GUARD)] + list(args),
        input=stdin, capture_output=True,
        cwd=str(cwd) if cwd else str(PROJECT_ROOT), env=e, timeout=60)
    return p


def doctor(env):
    p = run_guard(b"", env, args=("--doctor",))
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
    return parse_doctor(p.stdout.decode("utf-8", "replace")), p


def parse_doctor(text):
    """`KEY=value  OTHER=value` / `KEY=value (a=b, c=d)` → dict。"""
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


def audit_lines(guard_dir):
    f = Path(guard_dir) / "guard-audit.jsonl"
    if not f.exists():
        return []
    return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x]


def unregistered_dispatch():
    return {"hook_event_name": "PreToolUse", "tool_name": "Task",
            "tool_input": {"subagent_type": "幽灵专家"}}


# ---------------------------------------------------------------------------
# 落点：审计与密钥只认 ~/.zcode（别的宿主家目录存在也不得引走）
# ---------------------------------------------------------------------------

def test_audit_goes_to_zcode_dir_when_other_host_dirs_exist(sandbox):
    """`~/.claude`、`~/.qoder`、`~/.qoder-cn` 存在且无任何信号：审计仍落 ~/.zcode。"""
    env, home = sandbox
    for other in (".claude", ".qoder", ".qoder-cn"):
        (home / other).mkdir()
    p = run_guard(unregistered_dispatch(), env, mode="enforce")
    assert p.returncode == 2
    audit = home / ".zcode" / "expert-system" / "guard" / "guard-audit.jsonl"
    assert audit.exists(), "审计未落 ~/.zcode"
    rec = audit_lines(audit.parent)[-1]
    assert rec["host"] == "zcode"
    for other in (".claude", ".qoder", ".qoder-cn"):
        assert not (home / other / "expert-system").exists(), (
            "审计/守卫数据被写进了 ~/%s" % other)


def test_key_candidates_only_zcode_dir(sandbox):
    """密钥只从 ~/.zcode 找：别的宿主目录里的 guard.key 不被采用。"""
    env, home = sandbox
    for host, seed in ((".claude", "a"), (".qoder", "b"), (".qoder-cn", "c")):
        d = home / host / "expert-system" / "guard"
        d.mkdir(parents=True)
        (d / "guard.key").write_text(seed * 64, encoding="utf-8")
    info, _p = doctor(env)
    assert ".zcode" + os.sep + "expert-system" in info["KEY"]
    assert info["_detail"]["KEY"]["exists"] == "false", (
        "别的宿主目录里的密钥不得被采用：%s" % info["KEY"])
    for bad in (".claude", ".qoder"):
        assert bad not in info["KEY"]
    assert info["AUDIT_DIR"].startswith(str(home / ".zcode"))
    # 把密钥放回 ~/.zcode 后才被采用
    d = home / ".zcode" / "expert-system" / "guard"
    d.mkdir(parents=True)
    (d / "guard.key").write_text("d" * 64, encoding="utf-8")
    info, _p = doctor(env)
    assert info["_detail"]["KEY"]["exists"] == "true"


# ---------------------------------------------------------------------------
# doctor：两态输出 + 只读契约
# ---------------------------------------------------------------------------

def test_doctor_reports_unmounted(sandbox):
    """空 HOME：MOUNTED=false，且不谎报其它状态。"""
    env, home = sandbox
    info, p = doctor(env)
    assert info["MOUNTED"] == "false"
    assert info["HOST"] == "zcode"
    # PLUGIN_ROOT 是 doctor 从 HOOK_DIR/.. 解析出的插件根。v3.4.0 起仅适配
    # ZCode，旧断言期望的 " - qcoder" 后缀已随 Qoder 适配一并删除；这里改为
    # 断言它确实指向本插件根（含 hooks/guard-dispatch.mjs），而不是硬编码
    # 任何宿主名——否则工作树/自定义目录名都会让它失真。
    assert Path(info["HOOK_FILE"]).name == "hooks.json"
    assert Path(info["PLUGIN_ROOT"]).is_dir()
    assert (Path(info["PLUGIN_ROOT"]) / "hooks" / "guard-dispatch.mjs").is_file()
    assert Path(info["HOOK_FILE"]).exists()
    assert info["_detail"]["HOOK_FILE"].get("exists") == "true"
    assert info["_detail"]["HOOK_FILE"].get("PreToolUse") == "Agent|Task|Workflow"
    assert info["MODE"] == "shadow"
    assert info["MODE_SOURCE"] == "builtin_shadow"
    assert info["_detail"]["AUDIT_DIR"].get("lines") == "0"
    assert info["_detail"]["AUDIT_DIR"].get("writable") == "true"
    assert info["_detail"]["KEY"].get("exists") == "false"
    # P2-4：声明了 SessionStart（PROBE_SUPPORTED=true）但还没有探针行 → degraded，
    # 「配了」不等于「跑过」；ok 只在 guard-probe.jsonl 的 guard_version 匹配后出现。
    assert info["PROBE_SUPPORTED"] == "true"
    assert info["PROBE"] == "degraded"
    assert not (home / ".zcode" / "expert-system" / "guard"
                / "guard-audit.jsonl").exists(), "doctor 不得写审计"


def test_doctor_mounted_when_hooks_enabled(sandbox):
    """`~/.zcode/cli/config.json` 里 `hooks.enabled=true` → MOUNTED=true。"""
    env, home = sandbox
    cfg = home / ".zcode" / "cli" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"hooks": {"enabled": True}}), encoding="utf-8")
    # v3.2.8：配置 true 之外还要求部署副本在位（卸载后 hooks.enabled 仍开着不得假 true）
    plugin = (home / ".zcode" / "cli" / "plugins" / "cache"
              / "zcode-plugins-official" / "zcode-expert-system" / "hooks"
              / "guard-dispatch.mjs")
    plugin.parent.mkdir(parents=True)
    plugin.write_text("// deployed\n", encoding="utf-8")
    info, _p = doctor(env)
    assert info["MOUNTED"] == "true"
    # 轮 12：basis 带胜出文件路径（非权威 ~/.zcode/config.json 等不再是证据）
    assert "MOUNTED_BASIS=hooks_enabled_true:" + str(cfg) in info["_raw"]


def test_doctor_hooks_enabled_false_is_unmounted(sandbox):
    env, home = sandbox
    cfg = home / ".zcode" / "cli" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"hooks": {"enabled": False}}), encoding="utf-8")
    info, _p = doctor(env)
    assert info["MOUNTED"] == "false"


def test_doctor_unreadable_config_is_unmounted(sandbox):
    """配置坏 JSON → 宁可误报未挂载（读不到即 false）。"""
    env, home = sandbox
    cfg = home / ".zcode" / "cli" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("{ not json", encoding="utf-8")
    info, _p = doctor(env)
    assert info["MOUNTED"] == "false"


def test_doctor_does_not_read_stdin(sandbox):
    """doctor 不得读 stdin：stdin 保持打开（不关闭）也必须立即退出。"""
    env, home = sandbox
    p = subprocess.Popen(
        ["node", str(GUARD), "--doctor"], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
        cwd=str(PROJECT_ROOT))
    try:
        out, err = p.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        p.kill()
        pytest.fail("doctor 在 stdin 未关闭时挂起——说明它读了 stdin")
    assert p.returncode == 0, err.decode("utf-8", "replace")
    assert "MOUNTED=" in out.decode("utf-8", "replace")


# ---------------------------------------------------------------------------
# §7.4 模式默认值：只允许收紧 + mode_source 可追溯
# ---------------------------------------------------------------------------

def write_mode_default(home, value, host=".zcode"):
    d = home / host / "expert-system" / "guard"
    d.mkdir(parents=True, exist_ok=True)
    (d / "mode.default").write_text(value + "\n", encoding="utf-8")


def last_audit(home, host=".zcode"):
    return audit_lines(home / host / "expert-system" / "guard")[-1]


def test_mode_default_shadow_records_installer_default(sandbox):
    env, home = sandbox
    write_mode_default(home, "shadow")
    p = run_guard(unregistered_dispatch(), env)
    assert p.returncode == 0, "shadow 下不得阻断"
    rec = last_audit(home)
    assert rec["mode"] == "shadow"
    assert rec["mode_source"] == "installer_default"
    assert rec["decision"] == "shadow_would_deny"


def test_mode_default_enforce_applies_without_env(sandbox):
    """process 型钩子无法注入 env —— mode.default 是唯一的落地开关。"""
    env, home = sandbox
    write_mode_default(home, "enforce")
    p = run_guard(unregistered_dispatch(), env)
    assert p.returncode == 2
    rec = last_audit(home)
    assert rec["mode"] == "enforce"
    assert rec["mode_source"] == "installer_default"


def test_env_off_cannot_downgrade_default_enforce(sandbox):
    """strictest：env=off + mode.default=enforce → enforce（不得放松）。"""
    env, home = sandbox
    write_mode_default(home, "enforce")
    p = run_guard(unregistered_dispatch(), env, mode="off")
    assert p.returncode == 2, "env=off 把安装器默认的 enforce 降级了（fail-open）"
    rec = last_audit(home)
    assert rec["mode"] == "enforce"
    assert rec["mode_source"] == "installer_default"


def test_env_enforce_wins_over_default_shadow(sandbox):
    env, home = sandbox
    write_mode_default(home, "shadow")
    p = run_guard(unregistered_dispatch(), env, mode="enforce")
    assert p.returncode == 2
    rec = last_audit(home)
    assert rec["mode"] == "enforce"
    assert rec["mode_source"] == "host_env"


def test_invalid_mode_default_fails_closed(sandbox):
    """mode.default 内容非法 → 按 enforce（与非法 env 同契约）。"""
    env, home = sandbox
    write_mode_default(home, "hunter2")
    p = run_guard(unregistered_dispatch(), env)
    assert p.returncode == 2
    assert last_audit(home)["mode"] == "enforce"


def test_invalid_env_still_enforce_without_default(sandbox):
    """既有契约不回退：非法 env 仍按 enforce。"""
    env, home = sandbox
    p = run_guard(unregistered_dispatch(), env, mode="enforce ")
    assert p.returncode == 2


# ---------------------------------------------------------------------------
# §7.5 探针：guard-probe.jsonl
# ---------------------------------------------------------------------------

def test_probe_writes_session_start_line(sandbox):
    env, home = sandbox
    p = run_guard({"hook_event_name": "SessionStart", "session_id": "sess-abc"},
                  env, args=("--probe",))
    assert p.returncode == 0
    probe = home / ".zcode" / "expert-system" / "guard" / "guard-probe.jsonl"
    assert probe.exists(), "探针未落盘"
    rec = json.loads(probe.read_text(encoding="utf-8").splitlines()[-1])
    for field in ("ts", "host", "session_id", "guard_version", "mode",
                  "mode_source", "plugin_root"):
        assert field in rec, "探针缺字段 %s" % field
    assert rec["session_id"] == "sess-abc"
    assert rec["guard_version"] == _guard_version()
    assert rec["host"] == "zcode"
    # 探针不得污染派发审计（两文件分离）
    assert not (home / ".zcode" / "expert-system" / "guard"
                / "guard-audit.jsonl").exists()


def test_probe_never_blocks_even_on_bad_stdin(sandbox):
    """探针故障不得阻断会话：坏 stdin 也 rc=0。"""
    env, home = sandbox
    p = run_guard(b"not json", env, args=("--probe",))
    assert p.returncode == 0


def test_hooks_json_declares_session_start_probe():
    z = json.loads(ZCODE_HOOKS.read_text(encoding="utf-8"))
    groups = z.get("hooks", {}).get("SessionStart")
    assert groups, "hooks.json 未注册 SessionStart 探针"
    blob = json.dumps(groups)
    assert "guard-dispatch.mjs" in blob and "--probe" in blob


# ---------------------------------------------------------------------------
# 安装器：mode.default / guard.key / 指引 / dry-run 零写入
# ---------------------------------------------------------------------------

def test_zcode_installer_prints_manual_enable_steps(sandbox):
    """安装器必须给出手动挂载三步 + MOUNTED 提示，否则用户以为已防护。"""
    env, home = sandbox
    r = subprocess.run(["node", str(INSTALL_ZCODE), "--dry-run"], env=env,
                       capture_output=True, text=True, timeout=600,
                       cwd=str(PROJECT_ROOT), encoding="utf-8", errors="replace")
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert "hooks.enabled" in out, "缺「开启 hooks.enabled」这一步"
    assert "trust" in out.lower(), "缺「对插件根 trust grant」这一步"
    assert "重启" in out, "缺「重启会话」这一步"
    assert "MOUNTED" in out and "--doctor" in out, "缺 MOUNTED / doctor 提示"
    # dry-run 零写入
    assert not (home / ".zcode").exists() or not (
        home / ".zcode" / "expert-system" / "guard" / "mode.default").exists()


def test_zcode_installer_writes_mode_default_on_real_install(sandbox):
    """共享写入器行为：已存在不覆盖、dry-run 不写、非法值拒绝。"""
    env, home = sandbox
    script = (
        "const m=require(process.argv[1]);"
        "const r1=m.writeModeDefault(process.argv[2]);"
        "const r2=m.writeModeDefault(process.argv[2],'enforce');"
        "process.stdout.write(JSON.stringify({r1,r2}));"
    )
    helper = PROJECT_ROOT / "scripts" / "guard-mode.js"
    r = subprocess.run(
        ["node", "-e", script, str(helper), str(home / ".zcode")],
        env=env, capture_output=True, text=True, timeout=60,
        cwd=str(PROJECT_ROOT), encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["r1"]["created"] is True and data["r1"]["mode"] == "shadow"
    assert data["r2"]["created"] is False, "已存在的 mode.default 被覆盖"
    target = home / ".zcode" / "expert-system" / "guard" / "mode.default"
    assert target.read_text(encoding="utf-8").strip() == "shadow"

    # dry-run 不写
    dry_home = home / ".dry"
    r2 = subprocess.run(
        ["node", "-e",
         "const m=require(process.argv[1]);"
         "m.writeModeDefault(process.argv[2],'shadow',{dryRun:true});",
         str(helper), str(dry_home)],
        env=env, capture_output=True, text=True, timeout=60,
        cwd=str(PROJECT_ROOT), encoding="utf-8", errors="replace")
    assert r2.returncode == 0, r2.stderr
    assert not (dry_home / "expert-system" / "guard" / "mode.default").exists()

    # 非法值：拒绝（不静默写坏值）
    r3 = subprocess.run(
        ["node", "-e",
         "const m=require(process.argv[1]);"
         "try{m.writeModeDefault(process.argv[2],'hunter2');process.stdout.write('ACCEPTED');}"
         "catch(e){process.stdout.write('REJECTED');}",
         str(helper), str(home / ".bad")],
        env=env, capture_output=True, text=True, timeout=60,
        cwd=str(PROJECT_ROOT), encoding="utf-8", errors="replace")
    assert r3.stdout.strip() == "REJECTED"


# ---------------------------------------------------------------------------
# Python 侧转发：zcode_dev_workflow.py doctor
# ---------------------------------------------------------------------------

def test_workflow_cli_forwards_doctor(sandbox):
    env, home = sandbox
    r = subprocess.run(
        [os.sys.executable, str(PROJECT_ROOT / "zcode_dev_workflow.py"), "doctor"],
        env=env, capture_output=True, text=True, timeout=120,
        cwd=str(PROJECT_ROOT), encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr
    assert "MOUNTED=false" in r.stdout
    assert "PLUGIN_ROOT=" in r.stdout
