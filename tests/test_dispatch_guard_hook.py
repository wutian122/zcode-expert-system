# -*- coding: utf-8 -*-
"""W2 · PreToolUse 派发守卫 hooks/guard-dispatch.mjs 验收测试。

以子进程方式向守卫注入 stdin JSON，断言 exit code 与 stdout 的
permissionDecision（audit §4.5）。方向①：白名单为主门，dispatch.json 读盘
仅作审计增强，不改变判定。
"""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "hooks" / "guard-dispatch.mjs"

# 2026-12-08：改用 shutil.which 而不是 subprocess.run(["node","--version"])。
# 修前在无 node 的机器上会抛 FileNotFoundError（**收集期** ERROR，整文件红），
# 而不是按契约 skip——与 CLAUDE.md「用 shutil.which("node") 跳过」的写法不一致。
pytestmark = pytest.mark.skipif(
    shutil.which("node") is None,
    reason="node 不可用",
)


@pytest.fixture(autouse=True)
def isolate_host_config(tmp_path_factory, monkeypatch):
    """把宿主用户级配置隔离到临时 HOME（修复轮 16 · P3-1）。

    守卫的三态解析是「strictest 胜出」：除了 `ZES_GUARD_MODE`，还会读
    `~/.zcode/expert-system/guard/mode.default`（installer_default）。开发机
    真实 HOME 里若有 `mode.default=enforce`，所有 `ZES_GUARD_MODE=off` 的用例
    都会被抬成 enforce 并写审计——本机 17 failed / 干净 HOME 97 passed。

    这里把 HOME/USERPROFILE 指到临时目录，并清掉宿主注入的定位变量
    （ZCode 会注入 CLAUDE_PROJECT_DIR 等兼容变量，一并清掉），让本文件在
    任何机器上都读不到真实宿主配置。
    """
    home = tmp_path_factory.mktemp("guard-host-home")
    for key, value in (
        ("HOME", str(home)),
        ("USERPROFILE", str(home)),
        ("HOMEDRIVE", home.drive or "C:"),
        ("HOMEPATH", str(home)[len(home.drive):] if home.drive else str(home)),
    ):
        monkeypatch.setenv(key, value)
    for key in (
        "CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR", "CLAUDE_CONFIG_DIR",
        "ZCODE_PLUGIN_ROOT", "ZCODE_HOME",
        "ZCODE_SESSION_ID", "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION",
        # 2026-12-10：Claude Code 宿主信号（AI_AGENT / CLAUDE_CODE_SESSION_ID）
        # 也必须清掉——本文件在 Claude Code 会话里跑 pytest 时这些变量真实存在，
        # 不清会让「无信号 → 审计落 ~/.zcode」的用例判成 claude-code。
        "AI_AGENT", "CLAUDECODE", "CLAUDE_CODE_SESSION_ID",
        "ZES_GUARD_HOST", "ZES_GUARD_MODE", "ZES_GUARD_LOG_DIR",
    ):
        monkeypatch.delenv(key, raising=False)
    # Claude Code 部署注册表隔离：指向不存在的路径，测试不读 cwd 下真实部署
    # （Windows 子进程会丢弃空值变量，不能用空串）。
    monkeypatch.setenv("ZES_CLAUDE_AGENTS_REGISTRY",
                       str(tmp_path_factory.mktemp("guard-no-claude") / "none.json"))
    return home


@pytest.fixture(autouse=True)
def guard_signing_key(tmp_path_factory, monkeypatch):
    """为本文件所有用例提供临时守卫签名密钥（P1-12 测试基础设施）。

    守卫（Node）与签发侧（Python）都认 `ZES_GUARD_KEY_FILE`；开发机真实
    HOME 无密钥时既有 light/readonly 用例会因「缺密钥不写锚点」而失败。
    这里生成 32 字节 hex 密钥并注入环境变量，两侧同源读取，不碰真实 HOME。
    """
    import secrets
    key = secrets.token_hex(32)
    key_file = tmp_path_factory.mktemp("guard-key") / "guard.key"
    key_file.write_text(key, encoding="utf-8")
    monkeypatch.setenv("ZES_GUARD_KEY_FILE", str(key_file))
    return key_file


def run_guard(payload, *, mode="enforce", cwd=None, log_dir=None):
    env = dict(os.environ)
    env["ZES_GUARD_MODE"] = mode
    if log_dir:
        env["ZES_GUARD_LOG_DIR"] = str(log_dir)
    p = subprocess.run(
        ["node", str(GUARD)],
        input=json.dumps(payload).encode("utf-8"),
        capture_output=True, cwd=str(cwd) if cwd else None, env=env, timeout=60)
    decision = None
    if p.stdout.strip():
        try:
            decision = json.loads(p.stdout.decode("utf-8"))["hookSpecificOutput"][
                "permissionDecision"]
        except Exception:
            decision = None
    return p.returncode, decision, p.stdout.decode("utf-8", "replace")


def tool(name, tool_input, cwd=None):
    payload = {"hook_event_name": "PreToolUse", "tool_name": name,
               "tool_input": tool_input}
    if cwd:
        payload["cwd"] = str(cwd)
    return payload


def write_ledger(root, scale_cn, plan_id=None):
    """写账本。plan_id 缺失即「双链第①条件不成立」（M3，默认沿用旧写法）。"""
    d = root / ".superpowers" / "sdd" / "p"
    d.mkdir(parents=True, exist_ok=True)
    head = "# SDD ledger\n\n"
    if plan_id:
        head += "<!-- plan_id: %s -->\n\n" % plan_id
    head += "## Scale\n%s\n" % scale_cn
    (d / "progress.md").write_text(head, encoding="utf-8")


def write_anchor(root, scale):
    """手写「CLI 形状」的三字段锚点——M3 起视为**无签名锚点**（D2 一刀切）。"""
    d = root / ".superpowers" / "sdd" / "dispatch-20260101-000000000001"
    d.mkdir(parents=True, exist_ok=True)
    (d / "dispatch.json").write_text(json.dumps({
        "plan_id": "abc123def456", "dispatch_id": "abc123def456:implementer",
        "scale": scale, "role": "implementer", "subagent_type": "general-purpose",
    }, ensure_ascii=False), encoding="utf-8")


def write_signed_anchor(root, scale, task="重写支付模块的退款流程"):
    """用被测 CLI 生成签名锚点，返回 plan_id（合法放行路径的唯一来源）。

    P1-2（BP-18）：light/readonly 锚点按 v3 签名并携带 degrade_scope=
    general-purpose（general-purpose 降级的唯一合法来源）；其余规模仍 v2。
    这里显式断言，避免夹具悄悄退回旧签名版本。
    """
    import zcode_dev_workflow as wf
    plan = {"task": task, "scale": {"scale": scale},
            "domain": {"category": "backend-architecture",
                       "expert_name": "软件架构师", "confidence": 0.9,
                       "selection_basis": "heuristic"}}
    wf._write_dispatch_artifact(
        plan, role="implementer",
        dispatch={"subagent_type": "general-purpose",
                  "display_name": "软件架构师"}, root=str(root))
    assert plan["domain"].get("dispatch_artifact"), plan["domain"]
    anchor = json.loads(
        (root / plan["domain"]["dispatch_artifact"]).read_text(encoding="utf-8"))
    expected = "v3" if scale in ("readonly", "light") else "v2"
    assert anchor["sig_version"] == expected, anchor.get("sig_version")
    if expected == "v3":
        assert anchor["degrade_scope"] == "general-purpose"
    assert len(anchor["project_hash"]) == 64
    assert anchor["agent"] == "general-purpose"
    return plan["domain"]["plan_id"]


# --- 白名单 -----------------------------------------------------------------

def test_registered_expert_allows(tmp_path):
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "软件架构师"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None


def test_prefixed_name_allows(tmp_path):
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "zcode-expert-system:软件架构师"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None


def test_manager_slug_allows(tmp_path):
    rc, decision, _ = run_guard(
        tool("Agent", {"subagent_type": "manager-backend-architecture"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None


def test_expert_id_allows(tmp_path):
    """2026-12-09（Claude Code 适配层）：专家 ASCII id 同样进白名单主门。

    ZCode 用中文 name 派发；Claude Code 的 Workflow agentType 用 expert id
    （规避非 ASCII 命名限制）。同一注册表的两种标识都必须是注册专家。
    """
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "expert-engineering-backend-architect"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None


# --- Claude Code 部署注册表（X2 验收，2026-12-10） ---------------------------

def write_claude_registry(root, slugs):
    """写项目级部署注册表（scripts/claude-agents.js 的产物形态）。"""
    d = root / ".claude" / "agents"
    d.mkdir(parents=True, exist_ok=True)
    agents = []
    experts = json.loads(
        (ROOT / "config" / "experts.json").read_text(encoding="utf-8"))["experts"]
    for e in experts:
        if e["category"] in slugs:
            agents.append({"id": e["id"], "name": e["name"],
                           "category": e["category"], "file": e["id"] + ".md"})
    (d / ".zes-registry.json").write_text(
        json.dumps({"version": 1, "agents": agents}, ensure_ascii=False),
        encoding="utf-8")


def test_claude_registry_allows_deployed_expert(tmp_path, monkeypatch):
    """X2：cwd 有部署注册表时，守卫以它为准——已部署域的专家 id 放行。"""
    write_claude_registry(tmp_path, {"backend-architecture"})
    monkeypatch.delenv("ZES_CLAUDE_AGENTS_REGISTRY", raising=False)
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "expert-engineering-backend-architect"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None


def test_claude_registry_blocks_uninstalled_domain(tmp_path, monkeypatch):
    """X2：未部署域的合法专家 → 守卫按部署注册表收窄 → deny domain_not_installed。"""
    write_claude_registry(tmp_path, {"backend-architecture"})
    monkeypatch.delenv("ZES_CLAUDE_AGENTS_REGISTRY", raising=False)
    log_dir = tmp_path / "log"
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "expert-engineering-frontend-developer"}, tmp_path),
        cwd=tmp_path, log_dir=log_dir)
    assert rc == 2 and decision == "deny"
    rec = json.loads(
        (log_dir / "guard-audit.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert rec["reason_code"] == "domain_not_installed", rec


def test_workflow_uninstalled_reports_domain_not_installed(tmp_path, monkeypatch):
    """X3：Workflow 路径同样回查 uninstalled——修前误报 unregistered_subagent。"""
    write_claude_registry(tmp_path, {"backend-architecture"})
    monkeypatch.delenv("ZES_CLAUDE_AGENTS_REGISTRY", raising=False)
    script = 'await agent({agentType: "expert-engineering-frontend-developer"});'
    log_dir = tmp_path / "log"
    rc, decision, _ = run_guard(tool("Workflow", {"script": script}, tmp_path),
                                cwd=tmp_path, log_dir=log_dir)
    assert rc == 2 and decision == "deny"
    rec = json.loads(
        (log_dir / "guard-audit.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert rec["reason_code"] == "domain_not_installed", rec


def test_unregistered_denies(tmp_path):
    rc, decision, out = run_guard(
        tool("Agent", {"subagent_type": "幽灵专家"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


def test_missing_subagent_type_denies(tmp_path):
    rc, decision, _ = run_guard(tool("Task", {}, tmp_path),
                                cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


def test_orchestrator_self_dispatch_denies(tmp_path):
    rc, decision, _ = run_guard(tool("Task", {"subagent_type": "主控"}, tmp_path),
                                cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


# --- general-purpose 受控降级 ----------------------------------------------

def test_general_purpose_light_allows(tmp_path):
    """M3：light 放行需「签名锚点 + 账本 plan_id 行 + 同根」（四条件）。"""
    plan_id = write_signed_anchor(tmp_path, "light")
    write_ledger(tmp_path, "轻量", plan_id=plan_id)
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None


def test_general_purpose_readonly_allows(tmp_path):
    plan_id = write_signed_anchor(tmp_path, "readonly")
    write_ledger(tmp_path, "只读", plan_id=plan_id)
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None


def test_handwritten_anchor_without_signature_denies(tmp_path):
    """M3/D2：手写三字段锚点（无 signature/sig_version）**等于无锚点**。

    这是旧实现最典型的伪造链路：写一份账本 + 三行 JSON 即可放行
    general-purpose。签名上线后该链路失效（旧锚点重跑 plan 即恢复）。
    """
    write_ledger(tmp_path, "只读", plan_id="abc123def456")
    write_anchor(tmp_path, "readonly")
    rc, decision, out = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out


def test_general_purpose_ledger_only_without_anchor_denies(tmp_path):
    """只写手写账本、无 CLI 机器锚点 → 不能自证降级 → DENY（堵伪造链路）。"""
    write_ledger(tmp_path, "只读")
    rc, decision, out = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out


def test_general_purpose_medium_denies(tmp_path):
    write_ledger(tmp_path, "中任务")
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


def test_general_purpose_no_ledger_denies(tmp_path):
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


# --- Workflow ---------------------------------------------------------------

def test_workflow_script_path_denies(tmp_path):
    """scriptPath 指向不存在的文件 → fail-closed 拒绝。"""
    rc, decision, _ = run_guard(
        tool("Workflow", {"scriptPath": "x.js"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


def test_workflow_script_path_file_allows(tmp_path):
    """P3：scriptPath 允许——读取文件后做与内联 script 相同的静态校验。"""
    (tmp_path / "wf.js").write_text(
        'export const meta = { name: "x" };\n'
        'const r = await agent({agentType: "expert-engineering-backend-architect"});\n'
        'return r;\n',
        encoding="utf-8")
    rc, decision, _ = run_guard(
        tool("Workflow", {"scriptPath": "wf.js"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None


def test_workflow_script_path_unregistered_denies(tmp_path):
    """P3：文件里出现未注册专家——放行的是文件内容，不是提供了路径。"""
    (tmp_path / "wf.js").write_text(
        'await agent({agentType: "幽灵专家"});\n', encoding="utf-8")
    rc, decision, _ = run_guard(
        tool("Workflow", {"scriptPath": "wf.js"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


def test_workflow_expert_id_allows(tmp_path):
    """Claude Code 适配层：内联 script 的 agentType 用专家 id 应放行。"""
    script = 'await agent({agentType: "expert-engineering-backend-architect"});'
    rc, decision, _ = run_guard(tool("Workflow", {"script": script}, tmp_path),
                                cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None


def test_workflow_name_denies(tmp_path):
    rc, decision, _ = run_guard(tool("Workflow", {"name": "preset"}, tmp_path),
                                cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


def test_workflow_literal_agent_type_allows(tmp_path):
    script = 'const r = await agent({agentType: "软件架构师", prompt: "x"});'
    rc, decision, _ = run_guard(tool("Workflow", {"script": script}, tmp_path),
                                cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None


def test_workflow_nonliteral_agent_type_denies(tmp_path):
    script = 'await agent({agentType: name, prompt: "x"});'
    rc, decision, _ = run_guard(tool("Workflow", {"script": script}, tmp_path),
                                cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


def test_workflow_unregistered_agent_type_denies(tmp_path):
    script = 'await agent({agentType: "幽灵专家"});'
    rc, decision, _ = run_guard(tool("Workflow", {"script": script}, tmp_path),
                                cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


def test_workflow_resume_denies(tmp_path):
    """续跑无法回读原 run 的 agentType 集合 → fail-closed 拒绝（原实现误放行）。"""
    rc, decision, _ = run_guard(tool("Workflow", {"resumeFromRunId": "abc"}, tmp_path),
                                cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


def test_workflow_resume_with_script_denies(tmp_path):
    """X6（2026-12-10）：resumeFromRunId + 合法 script 同时提供也拒绝。

    修前脚本分支先返回 allow，忽略了 resume——而续跑走缓存、不重新执行脚本。
    """
    script = 'await agent({agentType: "expert-engineering-backend-architect"});'
    rc, decision, out = run_guard(
        tool("Workflow", {"resumeFromRunId": "abc", "script": script}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out


# --- 非派发工具与影子模式 ---------------------------------------------------

def test_non_dispatch_tool_zero_parse(tmp_path):
    log_dir = tmp_path / "log"
    rc, decision, _ = run_guard(tool("Read", {"file_path": "x"}, tmp_path),
                                cwd=tmp_path, log_dir=log_dir)
    assert rc == 0 and decision is None
    # 非派发工具必须零副作用：不写审计日志
    assert not (log_dir / "guard-audit.jsonl").exists()


def test_shadow_mode_does_not_block(tmp_path):
    log_dir = tmp_path / "log"
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "幽灵专家"}, tmp_path),
        mode="shadow", cwd=tmp_path, log_dir=log_dir)
    assert rc == 0 and decision is None
    lines = (log_dir / "guard-audit.jsonl").read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[-1])
    assert rec["decision"] == "shadow_would_deny"
    assert rec["mode"] == "shadow"


def test_off_mode_no_audit(tmp_path):
    log_dir = tmp_path / "log"
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "幽灵专家"}, tmp_path),
        mode="off", cwd=tmp_path, log_dir=log_dir)
    assert rc == 0 and decision is None
    assert not (log_dir / "guard-audit.jsonl").exists()


def test_mode_typo_treated_as_enforce(tmp_path):
    """ZES_GUARD_MODE 拼错（如 'ENFORCE ' / 'true'）不得静默降级成 shadow。"""
    for bad in ("ENFORCE ", "true", "1", "enforce!"):
        rc, decision, _ = run_guard(
            tool("Task", {"subagent_type": "幽灵专家"}, tmp_path),
            mode=bad, cwd=tmp_path, log_dir=tmp_path / "log")
        assert rc == 2 and decision == "deny", (bad, rc, decision)


def test_workflow_general_purpose_needs_anchor(tmp_path):
    """Workflow script 内 general-purpose：无机器锚点即拒绝。"""
    script = 'await agent({agentType: "general-purpose"});'
    write_ledger(tmp_path, "轻量")
    rc, decision, _ = run_guard(tool("Workflow", {"script": script}, tmp_path),
                                cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


# --- 审计日志字段 -----------------------------------------------------------

def test_unparsable_stdin_enforce_denies(tmp_path):
    """stdin 不可解析：enforce 下 fail-closed 拒绝（audit §524）。"""
    env = dict(os.environ)
    env.update({"ZES_GUARD_MODE": "enforce",
                "ZES_GUARD_LOG_DIR": str(tmp_path / "log")})
    p = subprocess.run(["node", str(GUARD)], input=b"not-json",
                       capture_output=True, cwd=str(tmp_path), env=env, timeout=60)
    assert p.returncode == 2
    out = json.loads(p.stdout.decode("utf-8"))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_unparsable_stdin_shadow_not_blocking(tmp_path):
    env = dict(os.environ)
    env.update({"ZES_GUARD_MODE": "shadow",
                "ZES_GUARD_LOG_DIR": str(tmp_path / "log")})
    p = subprocess.run(["node", str(GUARD)], input=b"not-json",
                       capture_output=True, cwd=str(tmp_path), env=env, timeout=60)
    assert p.returncode == 0


def test_non_object_tool_input_denies(tmp_path):
    rc, decision, _ = run_guard(tool("Task", "oops", tmp_path),
                                cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


def test_archived_ledger_skipped_means_no_degrade(tmp_path):
    """.superpowers/sdd 里的账本若已在 openspec/changes/archive 归档，不算活跃。"""
    write_ledger(tmp_path, "轻量")
    (tmp_path / "openspec" / "changes" / "archive" / "p").mkdir(parents=True)
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


def _write_ledger_with_status(root, scale_cn, plan_id, status):
    """写带 Overall Status 段的账本（P1-12 终态测试用）。"""
    d = root / ".superpowers" / "sdd" / "p"
    d.mkdir(parents=True, exist_ok=True)
    head = "# SDD ledger\n\n"
    if plan_id:
        head += "<!-- plan_id: %s -->\n\n" % plan_id
    head += "## Scale\n%s\n\n## Overall Status\n%s\n" % (scale_cn, status)
    (d / "progress.md").write_text(head, encoding="utf-8")


def test_terminal_ledger_done_skips_degrade(tmp_path):
    """P1-12：账本 Overall Status=DONE（终态），即便有合法 v3 锚点也不再放行降级。"""
    plan_id = write_signed_anchor(tmp_path, "light")
    _write_ledger_with_status(tmp_path, "轻量", plan_id, "DONE")
    rc, decision, out = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out
    rec = json.loads((tmp_path / "log" / "guard-audit.jsonl").read_text(
        encoding="utf-8").splitlines()[-1])
    assert rec["reason_code"] == "no_ledger_scale", rec


def test_terminal_ledger_parked_skips_degrade(tmp_path):
    """P1-12：账本 Overall Status=PARKED（终态）同样跳过降级。"""
    plan_id = write_signed_anchor(tmp_path, "light")
    _write_ledger_with_status(tmp_path, "轻量", plan_id, "PARKED")
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


def test_terminal_ledger_complete_skips_degrade(tmp_path):
    """P1-12：账本 Overall Status=COMPLETE（终态）同样跳过降级。"""
    plan_id = write_signed_anchor(tmp_path, "light")
    _write_ledger_with_status(tmp_path, "轻量", plan_id, "COMPLETE")
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


def test_non_terminal_ledger_in_progress_still_allows(tmp_path):
    """P1-12 保护：账本 Overall Status=IN_PROGRESS（非终态）+ 合法 v3 锚点仍放行。"""
    plan_id = write_signed_anchor(tmp_path, "light")
    _write_ledger_with_status(tmp_path, "轻量", plan_id, "IN_PROGRESS")
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None


def test_shadow_never_returns_deny(tmp_path):
    """shadow 模式下任何输入都不得以 exit 2 阻断（灰度前提）。"""
    for inp in ({"subagent_type": "幽灵"},
                {"subagent_type": "general-purpose"},
                {}, {"subagent_type": "主控"}):
        rc, decision, _ = run_guard(tool("Task", inp, tmp_path),
                                    mode="shadow", cwd=tmp_path,
                                    log_dir=tmp_path / "log")
        assert rc == 0 and decision is None, inp


def test_audit_goes_to_zcode_dir_without_signals(tmp_path):
    """无任何宿主信号、无 ZES_GUARD_LOG_DIR 时，审计落 ~/.zcode/expert-system/guard。

    hostIdentity 在判定不出宿主时把审计标签回落为 zcode；别的宿主家目录
    存在也不得把审计引走。
    """
    home = tmp_path / "home"
    (home / ".zcode").mkdir(parents=True)
    (home / ".claude").mkdir()
    (home / ".qoder").mkdir()
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Task",
               "tool_input": {"subagent_type": "幽灵专家"}, "cwd": str(tmp_path)}
    env = dict(os.environ)
    for k in ("CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR", "ZES_GUARD_LOG_DIR",
              "ZCODE_SESSION_ID", "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION",
              "ZES_GUARD_HOST"):
        env.pop(k, None)
    env.update({"ZES_GUARD_MODE": "enforce", "HOME": str(home),
                "USERPROFILE": str(home)})
    p = subprocess.run(["node", str(GUARD)], input=json.dumps(payload).encode(),
                       capture_output=True, cwd=str(tmp_path), env=env, timeout=60)
    assert p.returncode == 2
    audit = home / ".zcode" / "expert-system" / "guard" / "guard-audit.jsonl"
    assert audit.is_file(), "审计未落到 ~/.zcode"
    rec = json.loads(audit.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["host"] == "zcode"
    assert not (home / ".claude" / "expert-system").exists(), "审计被引到 ~/.claude"
    assert not (home / ".qoder" / "expert-system").exists(), "审计被引到 ~/.qoder"


def test_audit_record_fields(tmp_path):
    log_dir = tmp_path / "log"
    run_guard(tool("Task", {"subagent_type": "幽灵专家"}, tmp_path),
              cwd=tmp_path, log_dir=log_dir)
    rec = json.loads((log_dir / "guard-audit.jsonl").read_text(
        encoding="utf-8").splitlines()[-1])
    for key in ("ts", "host", "guard_version", "mode", "tool_name",
                "subagent_type_raw", "decision", "basis", "artifact_path",
                "scale", "reason_code", "latency_ms"):
        assert key in rec, key
    assert rec["decision"] == "deny"
    assert rec["reason_code"] == "unregistered_subagent"


# ===========================================================================
# M2 · C3：空/空白/坏包 stdin 不得 fail-open（形状判定四分类）
# ===========================================================================

def invoke(stdin_bytes, *, mode=None, cwd=None, log_dir=None, tmp=None,
           prepare_tmp=True):
    """直接注入原始 stdin 字节，取回进程对象（含 stderr）与 permissionDecision。

    prepare_tmp=False 用于「TMP 指向普通文件的子路径」这类故意不可写的落点。
    """
    env = dict(os.environ)
    env.pop("ZES_GUARD_LOG_DIR", None)
    if mode is not None:
        env["ZES_GUARD_MODE"] = mode
    if log_dir is not None:
        env["ZES_GUARD_LOG_DIR"] = str(log_dir)
    if tmp is not None:
        tmpdir = Path(tmp)
        if prepare_tmp:
            tmpdir.mkdir(parents=True, exist_ok=True)
        for k in ("TMPDIR", "TMP", "TEMP"):
            env[k] = str(tmpdir)
    p = subprocess.run(["node", str(GUARD)], input=stdin_bytes,
                       capture_output=True, cwd=str(cwd) if cwd else None,
                       env=env, timeout=60)
    decision = None
    if p.stdout.strip():
        try:
            decision = json.loads(p.stdout.decode("utf-8"))[
                "hookSpecificOutput"]["permissionDecision"]
        except Exception:
            decision = None
    return p, decision


def read_audit(log_dir):
    path = Path(log_dir) / "guard-audit.jsonl"
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


# stdin 形状样本 → 期望 input_shape（设计 §3.2）
SHAPE_CASES = [
    (b"", "empty"),
    (b"   \n\t\r\n ", "empty"),
    (b"not-json", "unparsable"),
    (b"{", "unparsable"),
    (b"null", "non_object"),
    (b"[1,2,3]", "non_object"),
    (b"42", "non_object"),
    (b'"just-a-string"', "non_object"),
    (b'{"hook_event_name":"PreToolUse"}', "missing_tool_name"),
    (b'{"tool_name":""}', "missing_tool_name"),
    # 收口轮 7 · P2-3：tool_name 必须是**非空字符串**才进形状判定
    (b'{"tool_name":"   "}', "missing_tool_name"),
    (b'{"tool_name":123}', "missing_tool_name"),
    (b'{"tool_name":true}', "missing_tool_name"),
    (b'{"tool_name":["Agent"]}', "missing_tool_name"),
    (b'{"tool_name":{"name":"Agent"}}', "missing_tool_name"),
]


@pytest.mark.parametrize("stdin_bytes,shape", SHAPE_CASES)
def test_stdin_shape_enforce_denies(tmp_path, stdin_bytes, shape):
    """enforce：四种畸形形状一律 deny(rc=2)，审计记 input_shape/stdin_len。"""
    log_dir = tmp_path / "log"
    p, decision = invoke(stdin_bytes, mode="enforce", cwd=tmp_path,
                         log_dir=log_dir, tmp=tmp_path / "tmp")
    assert p.returncode == 2, p.stderr
    assert decision == "deny"
    rec = read_audit(log_dir)[-1]
    assert rec["reason_code"] == "unparsable_stdin"
    assert rec["input_shape"] == shape
    assert rec["stdin_len"] == len(stdin_bytes)
    assert rec["decision"] == "deny"


@pytest.mark.parametrize("stdin_bytes,shape", SHAPE_CASES)
def test_stdin_shape_shadow_records_only(tmp_path, stdin_bytes, shape):
    """shadow：只记 shadow_would_deny，绝不阻断。"""
    log_dir = tmp_path / "log"
    p, decision = invoke(stdin_bytes, mode="shadow", cwd=tmp_path,
                         log_dir=log_dir, tmp=tmp_path / "tmp")
    assert p.returncode == 0
    assert decision is None
    rec = read_audit(log_dir)[-1]
    assert rec["decision"] == "shadow_would_deny"
    assert rec["reason_code"] == "unparsable_stdin"
    assert rec["input_shape"] == shape


@pytest.mark.parametrize("stdin_bytes,shape", SHAPE_CASES)
def test_stdin_shape_off_returns(tmp_path, stdin_bytes, shape):
    """off：老板显式关掉 → 直接 return，零审计零阻断。"""
    log_dir = tmp_path / "log"
    p, decision = invoke(stdin_bytes, mode="off", cwd=tmp_path,
                         log_dir=log_dir, tmp=tmp_path / "tmp")
    assert p.returncode == 0
    assert decision is None
    assert not (log_dir / "guard-audit.jsonl").exists()


def test_stdin_body_never_recorded(tmp_path):
    """畸形包正文（可能含凭据）绝不进审计/侧车，只记形状与长度。"""
    body = b'{"hook_event_name":"PreToolUse","api_key":"S3CRET-TOKEN-XYZ"}'
    log_dir = tmp_path / "log"
    p, decision = invoke(body, mode="enforce", cwd=tmp_path,
                         log_dir=log_dir, tmp=tmp_path / "tmp")
    assert p.returncode == 2 and decision == "deny"
    raw = (log_dir / "guard-audit.jsonl").read_text(encoding="utf-8")
    assert "S3CRET-TOKEN-XYZ" not in raw
    assert "api_key" not in raw
    rec = json.loads(raw.splitlines()[-1])
    assert rec["input_shape"] == "missing_tool_name"
    assert rec["stdin_len"] == len(body)


def test_normal_dispatch_row_records_shape_ok(tmp_path):
    """形状健全的正常派发行也带 input_shape=ok / stdin_len。"""
    log_dir = tmp_path / "log"
    payload = json.dumps(tool("Task", {"subagent_type": "幽灵专家"},
                              tmp_path)).encode("utf-8")
    p, decision = invoke(payload, mode="enforce", cwd=tmp_path, log_dir=log_dir)
    assert p.returncode == 2 and decision == "deny"
    rec = read_audit(log_dir)[-1]
    assert rec["input_shape"] == "ok"
    assert rec["stdin_len"] == len(payload)


def test_non_dispatch_tool_with_wellformed_shape_still_zero_read(tmp_path):
    """形状健全但非派发工具：仍 rc=0 且零审计（既有契约不回归）。"""
    log_dir = tmp_path / "log"
    payload = json.dumps(tool("Bash", {"command": "ls"}, tmp_path)).encode()
    p, decision = invoke(payload, mode="enforce", cwd=tmp_path, log_dir=log_dir)
    assert p.returncode == 0
    assert decision is None
    assert not (log_dir / "guard-audit.jsonl").exists()


# ===========================================================================
# M2 · P1-2：审计静默黑洞 + enforce 连续失败断路器（N=3）
# ===========================================================================

def blocked_log_dir(tmp_path):
    """用普通文件充当 ZES_GUARD_LOG_DIR → 主审计必写失败。"""
    blocker = tmp_path / "guard-log-as-file"
    blocker.write_text("not a directory", encoding="utf-8")
    return blocker


def sidecar_rows(tmp):
    base = Path(tmp) / "zes-guard-sidecar"
    rows = []
    for f in sorted(base.glob("audit-sidecar-*.jsonl")):
        rows.extend(json.loads(line) for line in
                    f.read_text(encoding="utf-8").splitlines() if line.strip())
    return rows


def allow_payload(tmp_path):
    return json.dumps(tool("Task", {"subagent_type": "软件架构师"},
                           tmp_path)).encode("utf-8")


def test_audit_failure_writes_sidecar(tmp_path):
    """主审计写失败 → 侧车落在 os.tmpdir()/zes-guard-sidecar/，内容完整。"""
    tmp = tmp_path / "tmp"
    p, decision = invoke(
        json.dumps(tool("Task", {"subagent_type": "幽灵专家"}, tmp_path)).encode(),
        mode="enforce", cwd=tmp_path, log_dir=blocked_log_dir(tmp_path), tmp=tmp)
    assert p.returncode == 2 and decision == "deny"
    rows = sidecar_rows(tmp)
    assert rows, "侧车未写出"
    rec = rows[-1]
    assert rec["reason_code"] == "unregistered_subagent"
    assert rec["decision"] == "deny"
    assert rec["tool_name"] == "Task"


def test_audit_failure_stderr_warning(tmp_path):
    """主审计写失败必须 stderr 单行告警（不再静默黑洞）。"""
    tmp = tmp_path / "tmp"
    p, _ = invoke(
        json.dumps(tool("Task", {"subagent_type": "幽灵专家"}, tmp_path)).encode(),
        mode="enforce", cwd=tmp_path, log_dir=blocked_log_dir(tmp_path), tmp=tmp)
    err = p.stderr.decode("utf-8", "replace")
    assert err.strip(), "审计失败未告警"
    assert "zes-guard: audit write failed:" in err
    assert err.strip().count("\n") == 0, err   # 单行


def test_enforce_breaker_after_3_failures(tmp_path):
    """连续 3 次审计失败 → 第 3 次 deny(audit_unavailable)，即便派发本身合规。"""
    tmp = tmp_path / "tmp"
    blocker = blocked_log_dir(tmp_path)
    payload = allow_payload(tmp_path)
    results = []
    for _ in range(3):
        p, decision = invoke(payload, mode="enforce", cwd=tmp_path,
                             log_dir=blocker, tmp=tmp)
        results.append((p.returncode, decision))
    assert results[0] == (0, None), results      # 第 1、2 次仍放行
    assert results[1] == (0, None), results
    assert results[2][0] == 2 and results[2][1] == "deny", results

    counter = json.loads((Path(tmp) / "zes-guard-sidecar" /
                          "guard-audit-failures.json").read_text(encoding="utf-8"))
    assert counter["consecutive"] >= 3
    assert counter["last_error"]
    rows = sidecar_rows(tmp)
    assert any(r["reason_code"] == "audit_unavailable" for r in rows), rows


def test_breaker_resets_on_success(tmp_path):
    """任一次主审计写成功即清零，断路器不再误触。"""
    tmp = tmp_path / "tmp"
    blocker = blocked_log_dir(tmp_path)
    payload = allow_payload(tmp_path)
    for _ in range(2):        # 两次失败：计数到 2，尚未断路器
        p, _ = invoke(payload, mode="enforce", cwd=tmp_path,
                      log_dir=blocker, tmp=tmp)
        assert p.returncode == 0, p.stderr

    ok_dir = tmp_path / "log-ok"          # 一次成功 → 清零
    p, _ = invoke(payload, mode="enforce", cwd=tmp_path,
                  log_dir=ok_dir, tmp=tmp)
    assert p.returncode == 0
    counter = json.loads((Path(tmp) / "zes-guard-sidecar" /
                          "guard-audit-failures.json").read_text(encoding="utf-8"))
    assert counter["consecutive"] == 0

    for _ in range(2):        # 清零后再两次失败：仍不得断路器
        p, _ = invoke(payload, mode="enforce", cwd=tmp_path,
                      log_dir=blocker, tmp=tmp)
        assert p.returncode == 0, p.stderr


def test_shadow_never_breaker_denies(tmp_path):
    """shadow 下审计再怎么失败也不得 deny（断路器仅 enforce）。"""
    tmp = tmp_path / "tmp"
    blocker = blocked_log_dir(tmp_path)
    payload = allow_payload(tmp_path)
    for _ in range(5):
        p, decision = invoke(payload, mode="shadow", cwd=tmp_path,
                             log_dir=blocker, tmp=tmp)
        assert p.returncode == 0 and decision is None, p.stderr


def test_audit_dir_source_and_mode_source(tmp_path):
    """审计行可追溯：audit_dir_source=env / mode_source=host_env|builtin_shadow。"""
    log_dir = tmp_path / "log"
    run_guard(tool("Task", {"subagent_type": "幽灵专家"}, tmp_path),
              cwd=tmp_path, log_dir=log_dir)
    rec = read_audit(log_dir)[-1]
    assert rec["audit_dir_source"] == "env"
    assert rec["mode_source"] == "host_env"
    assert rec["mode"] == "enforce"

    env = dict(os.environ)
    env.pop("ZES_GUARD_MODE", None)
    env["ZES_GUARD_LOG_DIR"] = str(tmp_path / "log2")
    p = subprocess.run(
        ["node", str(GUARD)],
        input=json.dumps(tool("Task", {"subagent_type": "幽灵专家"},
                              tmp_path)).encode(),
        capture_output=True, cwd=str(tmp_path), env=env, timeout=60)
    assert p.returncode == 0          # 默认 shadow 不变
    rec2 = read_audit(tmp_path / "log2")[-1]
    assert rec2["mode"] == "shadow"
    assert rec2["mode_source"] == "builtin_shadow"


# ===========================================================================
# M2 收口轮 7 · P2-1：双落点不可写不得 fail-open（enforce 立即 deny）
# ===========================================================================

def dual_unwritable(tmp_path):
    """ZES_GUARD_LOG_DIR 是普通文件，TMP 指向它的子路径 → 主审计/侧车/失败状态全不可写。"""
    blocker = blocked_log_dir(tmp_path)
    return blocker, blocker / "tmp"


def stderr_lines(p):
    return [ln for ln in p.stderr.decode("utf-8", "replace").splitlines() if ln.strip()]


def test_dual_unwritable_enforce_denies_on_first_call(tmp_path):
    """P2-1：审计失败且失败状态无法持久化 → enforce 首次即 deny(audit_unavailable)。

    选择「第 1 次就拒绝」而非「允许一次再拒绝」：计数落不了盘，任何「先放行」
    都等于把断路器永久关掉（fail-open）。
    """
    blocker, tmp = dual_unwritable(tmp_path)
    payload = allow_payload(tmp_path)
    for i in range(3):
        p, decision = invoke(payload, mode="enforce", cwd=tmp_path,
                             log_dir=blocker, tmp=tmp, prepare_tmp=False)
        assert p.returncode == 2 and decision == "deny", (i, p.stderr)
        reason = json.loads(p.stdout.decode("utf-8"))[
            "hookSpecificOutput"]["permissionDecisionReason"]
        assert "无法持久化" in reason, reason
        errs = stderr_lines(p)
        assert len(errs) == 1, errs                       # 单次调用 stderr 至多 1 行
        assert "failure state not persistable" in errs[0]
        assert "attempts 2" in errs[0]                    # 主审计重试恰 1 次


def test_dual_unwritable_shadow_warns_but_allows(tmp_path):
    """P2-1：shadow 下同一场景只 stderr 告警，绝不阻断。"""
    blocker, tmp = dual_unwritable(tmp_path)
    p, decision = invoke(allow_payload(tmp_path), mode="shadow", cwd=tmp_path,
                         log_dir=blocker, tmp=tmp, prepare_tmp=False)
    assert p.returncode == 0 and decision is None, p.stderr
    errs = stderr_lines(p)
    assert len(errs) == 1, errs
    assert "audit write failed" in errs[0]
    assert "enforce deny" not in errs[0]


# ===========================================================================
# M2 收口轮 7 · P2-5：重试次数与失败状态可观测
# ===========================================================================

def test_main_audit_retried_exactly_once(tmp_path):
    """主审计失败重试恰 1 次（共 2 次尝试），stderr 与失败状态均可观测。"""
    tmp = tmp_path / "tmp"
    p, decision = invoke(
        json.dumps(tool("Task", {"subagent_type": "幽灵专家"}, tmp_path)).encode(),
        mode="enforce", cwd=tmp_path, log_dir=blocked_log_dir(tmp_path), tmp=tmp)
    assert p.returncode == 2 and decision == "deny"
    errs = stderr_lines(p)
    assert len(errs) == 1 and "attempts 2" in errs[0], errs
    counter = json.loads((Path(tmp) / "zes-guard-sidecar" /
                          "guard-audit-failures.json").read_text(encoding="utf-8"))
    assert counter["last_attempts"] == 2           # attempts-1 == 1 次重试
    assert counter["consecutive"] == 1
    assert counter["last_error"]


def test_failure_state_unwritable_enforce_denies(tmp_path):
    """P2-5：侧车审计可写、但计数文件不可写 → 失败状态无法持久化 → enforce 立即 deny。

    构造：计数文件位置被一个**目录**占住（writeFileSync 必 EISDIR），而
    audit-sidecar-*.jsonl 仍可正常落盘。
    """
    tmp = tmp_path / "tmp"
    sidecar = tmp / "zes-guard-sidecar"
    sidecar.mkdir(parents=True)
    (sidecar / "guard-audit-failures.json").mkdir()      # 占位成目录
    blocker = blocked_log_dir(tmp_path)
    for _ in range(2):
        p, decision = invoke(allow_payload(tmp_path), mode="enforce",
                             cwd=tmp_path, log_dir=blocker, tmp=tmp)
        assert p.returncode == 2 and decision == "deny", p.stderr
        errs = stderr_lines(p)
        assert len(errs) == 1 and "not persistable" in errs[0], errs
    rows = sidecar_rows(tmp)
    assert rows and all(r["reason_code"] == "audit_unavailable" for r in rows), rows


# ===========================================================================
# M2 收口轮 7 · P2-4：断路器单行输出（不先写 allow 行再写 deny 行）
# ===========================================================================

def test_breaker_transition_writes_one_row_and_one_stderr_line(tmp_path):
    """第 3 次（断路器触发）只落 1 行审计、只出 1 行 stderr。"""
    tmp = tmp_path / "tmp"
    blocker = blocked_log_dir(tmp_path)
    payload = allow_payload(tmp_path)
    for _ in range(3):
        p, decision = invoke(payload, mode="enforce", cwd=tmp_path,
                             log_dir=blocker, tmp=tmp)
        assert len(stderr_lines(p)) <= 1, p.stderr
    rows = sidecar_rows(tmp)
    assert len(rows) == 3, rows                       # 每次调用恰 1 行，无重复补写
    assert rows[0]["reason_code"].startswith("whitelist"), rows[0]
    assert rows[1]["reason_code"].startswith("whitelist"), rows[1]
    assert rows[2]["reason_code"] == "audit_unavailable", rows[2]


# ===========================================================================
# M2 收口轮 7 · P2-3：tool_name 为非空字符串才进形状判定
# ===========================================================================

def test_tool_name_must_be_nonempty_string(tmp_path):
    """数字/布尔/数组/对象/纯空白 tool_name → missing_tool_name，enforce deny。"""
    for name in (123, 0, True, False, ["Agent"], {"name": "Agent"}, "   "):
        payload = json.dumps({"hook_event_name": "PreToolUse",
                              "tool_name": name,
                              "tool_input": {"subagent_type": "软件架构师"}}).encode()
        p, decision = invoke(payload, mode="enforce", cwd=tmp_path,
                             log_dir=tmp_path / "log", tmp=tmp_path / "tmp")
        assert p.returncode == 2 and decision == "deny", name
        rec = read_audit(tmp_path / "log")[-1]
        assert rec["reason_code"] == "unparsable_stdin"
        assert rec["input_shape"] == "missing_tool_name"


def test_agent_tool_name_shape_ok_no_regression(tmp_path):
    """{"tool_name":"Agent"} 仍是 ok 形状并走白名单（既有用例不回归）。"""
    payload = json.dumps(tool("Agent", {"subagent_type": "manager-backend-architecture"},
                              tmp_path)).encode()
    p, decision = invoke(payload, mode="enforce", cwd=tmp_path,
                         log_dir=tmp_path / "log")
    assert p.returncode == 0 and decision is None
    rec = read_audit(tmp_path / "log")[-1]
    assert rec["input_shape"] == "ok" and rec["tool_name"] == "Agent"


# ===========================================================================
# M2 收口轮 8 · P1-1：计数读/写落点不一致 → 陈旧只读落点压死断路器
# ===========================================================================

def locked_failure_log_dir(tmp_path, seed=0):
    """构造「主审计必失败 + 已有只读（模拟被锁）计数文件」。

    guard-audit.jsonl 被**目录**占位 → appendFileSync 必失败；同目录预置一个
    **只读** guard-audit-failures.json（旧版本/外部进程留下）→ 新计数只能回落
    TMP。若读取只认主目录这一份，计数永远停在 seed+1 < 3 → enforce 永久 fail-open。
    """
    d = tmp_path / "log-locked"
    d.mkdir()
    (d / "guard-audit.jsonl").mkdir()
    state = d / "guard-audit-failures.json"
    state.write_text(json.dumps({"consecutive": seed}), encoding="utf-8")
    os.chmod(state, stat.S_IREAD)          # 只读 → 覆盖失败
    return d, state


def sidecar_rows_in(base):
    rows = []
    for f in sorted(Path(base).glob("audit-sidecar-*.jsonl")):
        rows.extend(json.loads(line) for line in
                    f.read_text(encoding="utf-8").splitlines() if line.strip())
    return rows


def test_stale_locked_counter_does_not_disable_breaker(tmp_path):
    """复现（seed=0）：连跑 4 次，第 3 次起必 deny(audit_unavailable)。

    修前：读先命中陈旧只读文件（consecutive=0）→ 每次都是 0+1，计数器永远到不了
    3，enforce 全程 rc=0，等于断路器失效。修法：所有候选落点取 max(consecutive)。
    """
    tmp = tmp_path / "tmp"
    log_dir, _ = locked_failure_log_dir(tmp_path, seed=0)
    payload = allow_payload(tmp_path)
    results = []
    for _ in range(4):
        p, decision = invoke(payload, mode="enforce", cwd=tmp_path,
                             log_dir=log_dir, tmp=tmp)
        results.append((p.returncode, decision))
    assert results[0] == (0, None), results
    assert results[1] == (0, None), results
    assert results[2][0] == 2 and results[2][1] == "deny", results
    assert results[3] == (2, "deny"), results
    counter = json.loads((Path(tmp) / "zes-guard-sidecar" /
                          "guard-audit-failures.json").read_text(encoding="utf-8"))
    assert counter["consecutive"] >= 3, counter
    rows = sidecar_rows_in(log_dir) + sidecar_rows(tmp)   # 侧车先落同目录（可写）
    assert any(r["reason_code"] == "audit_unavailable" for r in rows), rows


@pytest.mark.skipif(sys.platform != "win32",
                    reason="用「打开的文件句柄挡住重命名/删除」模拟故障，"
                           "该语义仅 Windows 成立：Linux 上打开的文件仍可 rename/unlink，"
                           "测试前提不成立（不是代码缺陷）")
def test_stale_counter_above_threshold_recovers_after_success(tmp_path):
    """反向（seed=2）：让主审计成功一次后必须恢复，不再永久 rc=2。

    陈旧落点用「只读 + 打开句柄」模拟被锁（只读挡覆盖 EPERM、句柄挡删除 EBUSY），
    保证它在失败期间一直存活。修前：成功清零写不进旧落点、也不清理它 → 之后每次
    失败都读到 2，2+1=3 永久 deny。修后：取 max 定位到 TMP 清零，并删掉旧落点。
    """
    tmp = tmp_path / "tmp"
    log_dir, state = locked_failure_log_dir(tmp_path, seed=2)
    payload = allow_payload(tmp_path)
    with open(state, "rb"):                     # 句柄占用 → 进程内写/删均失败
        p, decision = invoke(payload, mode="enforce", cwd=tmp_path,
                             log_dir=log_dir, tmp=tmp)
        assert p.returncode == 2 and decision == "deny", p.stderr   # 2 → 3 即断路器
        assert state.exists(), "陈旧落点应被锁住（构造无效）"

    (log_dir / "guard-audit.jsonl").rmdir()      # 主审计恢复可写 → 成功一次
    p, _ = invoke(payload, mode="enforce", cwd=tmp_path, log_dir=log_dir, tmp=tmp)
    assert p.returncode == 0, p.stderr
    assert not state.exists(), "陈旧计数落点未清理（取 max 会被它压住）"

    for _ in range(2):                           # 清零后再两次失败：不得断路器
        blocker = log_dir / "guard-audit.jsonl"
        if blocker.is_file():
            blocker.unlink()                     # 成功那轮把占位目录换成了审计文件
        if not blocker.exists():
            blocker.mkdir()
        p, _ = invoke(payload, mode="enforce", cwd=tmp_path,
                      log_dir=log_dir, tmp=tmp)
        assert p.returncode == 0, p.stderr


# ===========================================================================
# M2 收口轮 8 · P1-2：tool_name 首尾空白归一（大小写仍敏感）
# ===========================================================================

@pytest.mark.parametrize("name", [" Agent", "Agent ", "\tTask\n"])
def test_tool_name_surrounding_whitespace_enters_dispatch(tmp_path, name):
    """首尾空白归一后按 Agent/Task 走派发判定：审计 + 未注册专家 deny。"""
    log_dir = tmp_path / "log"
    payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": name,
                          "tool_input": {"subagent_type": "幽灵专家"},
                          "cwd": str(tmp_path)}).encode()
    p, decision = invoke(payload, mode="enforce", cwd=tmp_path,
                         log_dir=log_dir, tmp=tmp_path / "tmp")
    assert p.returncode == 2 and decision == "deny", (name, p.stderr)
    rec = read_audit(log_dir)[-1]
    assert rec["tool_name"] == name.strip(), rec
    assert rec["reason_code"] == "unregistered_subagent", rec


def test_tool_name_case_variant_still_zero_audit(tmp_path):
    """"agent" 大小写变体仍按非派发工具放行：rc=0、零读盘零审计。

    宿主 matcher 只产出 Agent/Task/Workflow 三种精确写法；大小写变体只可能来自
    手工构造，放行可观察（无审计行），不构成拦截语义的放宽。
    """
    log_dir = tmp_path / "log"
    payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "agent",
                          "tool_input": {"subagent_type": "幽灵专家"},
                          "cwd": str(tmp_path)}).encode()
    p, decision = invoke(payload, mode="enforce", cwd=tmp_path, log_dir=log_dir)
    assert p.returncode == 0 and decision is None, p.stderr
    assert not (log_dir / "guard-audit.jsonl").exists()


# ===========================================================================
# T-6.5 §6.5.1：guard 白名单收窄 deny/allow 用例
#   注册表只装 frontend-client：
#     · data-database 专家（未装）→ deny + reason_code=domain_not_installed
#     · frontend-client 专家（已装）→ allow
#   白名单收窄已由 T-3.6 落地，本波补测试覆盖。
# ===========================================================================

def _expert_name(category):
    """取某领域第一名专家（与 test_domain_not_installed.py 同口径）。"""
    experts = json.loads((ROOT / "config" / "experts.json").read_text(
        encoding="utf-8"))
    if isinstance(experts, dict):
        experts = experts.get("experts", [])
    return next(e["name"] for e in experts if e.get("category") == category)


_DATA_EXPERT_GUARD = _expert_name("data-database")
_FRONTEND_EXPERT_GUARD = _expert_name("frontend-client")


def _write_registry(home, domains):
    """在沙箱 HOME 下写 ZCode 注册表（只装给定领域）。

    guard 的 loadAllInstalledDomains 只读 `~/.zcode/expert-system/installed-domains.json`；
    注册表缺失 → 返回 null（全量兼容，不减）。必须先写注册表，白名单收窄才会生效。
    """
    d = home / ".zcode" / "expert-system"
    d.mkdir(parents=True, exist_ok=True)
    (d / "installed-domains.json").write_text(
        json.dumps({"version": "3.3.1", "host": "zcode", "domains": list(domains),
                    "updatedAt": "2026-12-02T10:00:00.000Z"}, ensure_ascii=False),
        encoding="utf-8")


def test_uninstalled_expert_denies_domain_not_installed(isolate_host_config, tmp_path):
    """未装专家 deny + reason_code=domain_not_installed（M5）。"""
    home = isolate_host_config
    _write_registry(home, ["frontend-client"])  # data-database 未装
    log_dir = tmp_path / "log"
    rc, decision, out = run_guard(
        tool("Task", {"subagent_type": _DATA_EXPERT_GUARD}, tmp_path),
        cwd=tmp_path, log_dir=log_dir)
    assert rc == 2 and decision == "deny", (rc, out)
    rec = json.loads((log_dir / "guard-audit.jsonl").read_text(
        encoding="utf-8").splitlines()[-1])
    assert rec["reason_code"] == "domain_not_installed", rec


def test_installed_expert_allows(isolate_host_config, tmp_path):
    """已装专家 allow（回归，防收窄过度）。"""
    home = isolate_host_config
    _write_registry(home, ["frontend-client"])  # frontend-client 已装
    log_dir = tmp_path / "log"
    rc, decision, out = run_guard(
        tool("Task", {"subagent_type": _FRONTEND_EXPERT_GUARD}, tmp_path),
        cwd=tmp_path, log_dir=log_dir)
    assert rc == 0 and decision is None, (rc, out)
    rec = json.loads((log_dir / "guard-audit.jsonl").read_text(
        encoding="utf-8").splitlines()[-1])
    assert rec["decision"] == "allow", rec
    assert rec["reason_code"] == "whitelist", rec


# --- P2 修复：MODE_RANK 原型链穿透 / ledgerHead 截断 / installed-domains fail-closed ---

def test_mode_constructor_not_treated_as_legal_mode(tmp_path):
    """P2-1：MODE_RANK['constructor'] 返回 function 非 undefined → 旧实现误当合法模式。

    旧实现 `MODE_RANK[m] === undefined` 对 `m='constructor'` 为 false（原型链穿透），
    于是 'constructor' 被当作合法 mode 收下，排序时 MODE_RANK['constructor'] 是
    function，比较 NaN → 排序结果不确定，可能落到非 enforce 分支而 fail-open。
    修复后非法 env 一律按 enforce：幽灵专家必须 deny。
    """
    for bad in ("constructor", "toString", "hasOwnProperty"):
        rc, decision, out = run_guard(
            tool("Task", {"subagent_type": "幽灵专家"}, tmp_path),
            mode=bad, cwd=tmp_path, log_dir=tmp_path / "log")
        assert rc == 2 and decision == "deny", (bad, rc, decision, out)


def test_ledger_head_reads_only_first_60_lines(tmp_path):
    """P2-4：ledgerHead 旧实现 readFileSync 整文件读入，大账本逼近超时。

    构造 200 行账本（前 60 行含 Scale + plan_id），general-purpose 降级应只依赖
    前 60 行即可放行；同时把 plan_id 放到第 61 行之后 → 应读不到 → deny。
    这证明 ledgerHead 只读前 60 行（而非整文件），且 60 行截断语义正确。
    """
    plan_id = write_signed_anchor(tmp_path, "light")
    # 账本前 60 行含 plan_id + Scale，之后塞 200 行噪声（旧实现会整文件读入）。
    d = tmp_path / ".superpowers" / "sdd" / "p"
    d.mkdir(parents=True, exist_ok=True)
    head = "# SDD ledger\n\n<!-- plan_id: %s -->\n\n## Scale\n轻量\n" % plan_id
    head += "".join("noise line %d\n" % i for i in range(200))
    (d / "progress.md").write_text(head, encoding="utf-8")
    rc, decision, out = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None, (rc, out)

    # plan_id 落到第 61 行之后 → 前 60 行读不到 → anchor_ledger_mismatch deny。
    d2 = tmp_path / ".superpowers" / "sdd" / "q"
    d2.mkdir(parents=True, exist_ok=True)
    head2 = "# SDD ledger\n\n## Scale\n轻量\n"
    head2 += "".join("noise line %d\n" % i for i in range(60))
    head2 += "<!-- plan_id: %s -->\n" % plan_id
    (d2 / "progress.md").write_text(head2, encoding="utf-8")
    # 移除 p 账本避免被选中（p 在前 60 行有 plan_id 会放行）。
    import shutil
    shutil.rmtree(d)
    rc, decision, out = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log2")
    assert rc == 2 and decision == "deny", (rc, out)


def test_ledger_head_multibyte_split_at_4096_boundary(tmp_path):
    """复核项 2：ledgerHead 在 4096 字节边界切开多字节 UTF-8 时不得产出 U+FFFD。

    修前 `buf.slice(0, n).toString('utf8')` 把被切开的序列解成 U+FFFD。
    残字紧贴 `## Scale` 取值尾部时，合法 scale「轻量」被污染成「轻量\\ufffd」
    → parseScaleHead 失败 → 持合法 v3 锚点的 general-purpose 降级被误 deny。
    修后 StringDecoder 缓存残序列，取值仍是「轻量」→ 正常放行。

    构造：plan_id 行 + 填充行 + `## Scale` 头共 4095 字节，其后「中」
    （UTF-8 3 字节）的首字节恰好落在第 4096 字节，后两字节被窗口切掉。
    """
    plan_id = write_signed_anchor(tmp_path, "light")
    prefix = "# SDD ledger\n<!-- plan_id: %s -->\n" % plan_id
    scale_tail = "\n## Scale\n轻量"
    pad_len = 4095 - len((prefix + scale_tail).encode("utf-8"))
    body = prefix + "a" * pad_len + scale_tail + "中" + "\ntail line\n"
    raw = body.encode("utf-8")
    # 契约自检：「中」必须真正跨越 4096 边界（首字节在内，后两字节在外）。
    assert raw[4095:4098] == "中".encode("utf-8"), raw[4094:4099]
    assert len(raw) > 4096
    d = tmp_path / ".superpowers" / "sdd" / "p"
    d.mkdir(parents=True, exist_ok=True)
    (d / "progress.md").write_bytes(raw)

    rc, decision, out = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    audit = (tmp_path / "log" / "guard-audit.jsonl").read_text(encoding="utf-8")
    assert "\ufffd" not in out and "\ufffd" not in audit, "边界残字泄漏为 U+FFFD"
    assert rc == 0 and decision is None, (
        "合法 v3 锚点因边界残字被误判：rc=%s out=%s audit=%s" % (rc, out, audit))
    rec = json.loads(audit.splitlines()[-1])
    assert rec["decision"] == "allow" and rec["scale"] == "light", rec


def test_installed_domains_unrequirable_fails_closed(tmp_path, monkeypatch):
    """P2-5：installed-domains.js 不可 require 时旧实现 fail-open（返回 null=全集）。

    修复后 fail-closed：不可 require → loadAllInstalledDomains 返回 false →
    loadWhitelist 返回 null（deny）。这里通过把守卫复制到无 scripts/ 的隔离目录，
    让 installedDomainsModule() 两个候选路径都 require 失败，断言 deny。
    """
    import shutil
    sandbox = tmp_path / "sandbox"
    (sandbox / "hooks").mkdir(parents=True)
    # 复制守卫到隔离 hooks 目录（无 ../scripts/installed-domains.js）。
    shutil.copy2(GUARD, sandbox / "hooks" / "guard-dispatch.mjs")
    # 复制 config（experts.json/categories.json），否则 readJson 失败走另一条 deny。
    (sandbox / "config").mkdir()
    for name in ("experts.json", "categories.json"):
        shutil.copy2(ROOT / "config" / name, sandbox / "config" / name)
    log_dir = tmp_path / "log"
    env = dict(os.environ)
    env["ZES_GUARD_MODE"] = "enforce"
    env["ZES_GUARD_LOG_DIR"] = str(log_dir)
    p = subprocess.run(
        ["node", str(sandbox / "hooks" / "guard-dispatch.mjs")],
        input=json.dumps(tool("Task", {"subagent_type": "软件架构师"}, tmp_path)).encode("utf-8"),
        capture_output=True, cwd=str(tmp_path), env=env, timeout=60)
    decision = None
    if p.stdout.strip():
        try:
            decision = json.loads(p.stdout.decode("utf-8"))["hookSpecificOutput"][
                "permissionDecision"]
        except Exception:
            decision = None
    # 不可 require → fail-closed → 即使是注册专家也 deny。
    assert p.returncode == 2 and decision == "deny", (
        p.returncode, decision, p.stdout.decode("utf-8", "replace"),
        p.stderr.decode("utf-8", "replace"))


# ---------------------------------------------------------------------------
# P1（2026-12-08）：白名单加载失败必须是「结构化 fail-closed + 有审计」
#
# 修前实测：`loadWhitelist()` 在 installed-domains.js 不可 require 时 `return null`，
# main() 直接读 `whitelist.ok` 抛 TypeError → 顶层 .catch()：
#   · shadow 下静默放行且**零审计**（违背 shadow 应记 would_deny）；
#   · enforce 下虽 deny，但 reason 退化成「未预期异常」且**不写审计行**。
# ---------------------------------------------------------------------------

def _run_guard_without_installed_domains(tmp_path, mode):
    """复制一份插件到临时目录并删掉 installed-domains.js，再跑守卫。"""
    import shutil
    plug = tmp_path / "plug"
    plug.mkdir()
    for name in ("config", "scripts", "hooks"):
        shutil.copytree(ROOT / name, plug / name)
    (plug / "scripts" / "installed-domains.js").unlink()
    home = tmp_path / "home"
    home.mkdir()
    log = tmp_path / ("log-" + mode)
    payload = json.dumps(tool("Agent", {"subagent_type": "幽灵专家"}, tmp_path)).encode()
    p = subprocess.run(
        ["node", str(plug / "hooks" / "guard-dispatch.mjs")],
        input=payload, capture_output=True, cwd=str(tmp_path),
        env={**os.environ, "ZES_GUARD_MODE": mode,
             "ZES_GUARD_LOG_DIR": str(log),
             "ZES_GUARD_KEY_FILE": str(home / "k"),
             "HOME": str(home), "USERPROFILE": str(home)},
        timeout=60)
    rows = []
    audit = log / "guard-audit.jsonl"
    if audit.is_file():
        rows = [json.loads(x) for x in
                audit.read_text(encoding="utf-8").splitlines() if x.strip()]
    return p, rows


def test_whitelist_unavailable_shadow_still_audits(tmp_path):
    """installed-domains.js 不可加载时，shadow 必须记 would_deny（不得零审计）。"""
    p, rows = _run_guard_without_installed_domains(tmp_path, "shadow")
    assert p.returncode == 0, "shadow 不应真正拦截"
    assert rows, "shadow 下白名单失败必须留审计行（修前为零审计）"
    row = rows[-1]
    assert row["decision"] == "shadow_would_deny", row
    assert row["reason_code"] == "whitelist_installed_domains_unavailable", row


def test_whitelist_unavailable_enforce_denies_with_specific_reason(tmp_path):
    """enforce 下必须 deny，且 reason_code 精确（不得退化成 guard_exception）。"""
    p, rows = _run_guard_without_installed_domains(tmp_path, "enforce")
    assert p.returncode == 2, p.stdout
    assert rows, "enforce 下必须写审计行（修前落在顶层 catch，无审计）"
    row = rows[-1]
    assert row["decision"] == "deny", row
    assert row["reason_code"] == "whitelist_installed_domains_unavailable", row
    assert "installed-domains.js" in p.stdout.decode("utf-8", "replace"), \
        "拒绝原因应可读地指出缺哪个模块"


# ---------------------------------------------------------------------------
# P1（2026-12-08）：锚点与账本标记的 task 绑定
# ---------------------------------------------------------------------------

def test_ledger_task_mismatch_denies(tmp_path):
    """账本标记的 task 与签名锚点的 task 不一致 → 拒绝降级。"""
    plan_id = write_signed_anchor(tmp_path, "light")
    marker = "<!-- plan_id: %s task: %s -->" % (plan_id, "0" * 32)
    d = tmp_path / ".superpowers" / "sdd" / "p"
    d.mkdir(parents=True, exist_ok=True)
    (d / "progress.md").write_text(
        "# SDD ledger\n\n%s\n\n## Scale\n轻量\n" % marker, encoding="utf-8")
    rc, decision, out = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out


def test_ledger_task_match_allows(tmp_path):
    """账本 task 与锚点一致 → 放行（绑定不得误伤合法路径）。"""
    import zcode_dev_workflow as wf
    plan_id = write_signed_anchor(tmp_path, "light")
    anchor = None
    for p in (tmp_path / ".superpowers" / "sdd").glob("dispatch-*/dispatch.json"):
        anchor = json.loads(p.read_text(encoding="utf-8"))
    marker = "<!-- plan_id: %s task: %s -->" % (
        plan_id, wf.anchor_task_hash(anchor["task"]))
    d = tmp_path / ".superpowers" / "sdd" / "p"
    d.mkdir(parents=True, exist_ok=True)
    (d / "progress.md").write_text(
        "# SDD ledger\n\n%s\n\n## Scale\n轻量\n" % marker, encoding="utf-8")
    rc, decision, out = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None, out
