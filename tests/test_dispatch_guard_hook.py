# -*- coding: utf-8 -*-
"""W2 · PreToolUse 派发守卫 hooks/guard-dispatch.mjs 验收测试。

以子进程方式向守卫注入 stdin JSON，断言 exit code 与 stdout 的
permissionDecision（audit §4.5）。方向①：白名单为主门，dispatch.json 读盘
仅作审计增强，不改变判定。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "hooks" / "guard-dispatch.mjs"

pytestmark = pytest.mark.skipif(
    subprocess.run(["node", "--version"], capture_output=True).returncode != 0,
    reason="node 不可用",
)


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


def write_ledger(root, scale_cn):
    d = root / ".superpowers" / "sdd" / "p"
    d.mkdir(parents=True, exist_ok=True)
    (d / "progress.md").write_text(
        "# SDD ledger\n\n## Scale\n%s\n" % scale_cn, encoding="utf-8")


def write_anchor(root, scale):
    """写一个 CLI 形状的 dispatch.json 机器锚点（含 plan_id/dispatch_id/scale）。"""
    d = root / ".superpowers" / "sdd" / "dispatch-20260101-000000000001"
    d.mkdir(parents=True, exist_ok=True)
    (d / "dispatch.json").write_text(json.dumps({
        "plan_id": "abc123def456", "dispatch_id": "abc123def456:implementer",
        "scale": scale, "role": "implementer", "subagent_type": "general-purpose",
    }, ensure_ascii=False), encoding="utf-8")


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
    write_ledger(tmp_path, "轻量")
    write_anchor(tmp_path, "light")
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None


def test_general_purpose_readonly_allows(tmp_path):
    write_ledger(tmp_path, "只读")
    write_anchor(tmp_path, "readonly")
    rc, decision, _ = run_guard(
        tool("Task", {"subagent_type": "general-purpose"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None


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
    rc, decision, _ = run_guard(
        tool("Workflow", {"scriptPath": "x.js"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny"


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


def test_shadow_never_returns_deny(tmp_path):
    """shadow 模式下任何输入都不得以 exit 2 阻断（灰度前提）。"""
    for inp in ({"subagent_type": "幽灵"},
                {"subagent_type": "general-purpose"},
                {}, {"subagent_type": "主控"}):
        rc, decision, _ = run_guard(tool("Task", inp, tmp_path),
                                    mode="shadow", cwd=tmp_path,
                                    log_dir=tmp_path / "log")
        assert rc == 0 and decision is None, inp


def test_qoder_cn_home_fallback_audits_under_qoder_cn(tmp_path):
    """无 QODER_HOME 时，存在 ~/.qoder-cn 应判为 qoder，审计落该目录。"""
    home = tmp_path / "home"
    (home / ".qoder-cn").mkdir(parents=True)
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Task",
               "tool_input": {"subagent_type": "幽灵专家"}, "cwd": str(tmp_path)}
    env = dict(os.environ)
    for k in ("QODER_HOME", "CLAUDE_PLUGIN_ROOT", "ZES_GUARD_LOG_DIR"):
        env.pop(k, None)
    env.update({"ZES_GUARD_MODE": "enforce", "HOME": str(home),
                "USERPROFILE": str(home)})
    p = subprocess.run(["node", str(GUARD)], input=json.dumps(payload).encode(),
                       capture_output=True, cwd=str(tmp_path), env=env, timeout=60)
    assert p.returncode == 2
    audit = home / ".qoder-cn" / "expert-system" / "guard" / "guard-audit.jsonl"
    assert audit.is_file(), "审计未落到 ~/.qoder-cn"
    rec = json.loads(audit.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["host"] == "qoder"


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
