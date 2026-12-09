# -*- coding: utf-8 -*-
"""M3 · 锚点加固验收（plan v2 §4.1-4.8）。

三条链（账本 / 降级锚点 / 审计增强）都必须满足：
① HMAC-SHA256 签名（canonical `v2|plan_id|dispatch_id|scale|role|task_hash|
issued_at|nonce|project_hash|agent`，`task_hash=sha256(task)[:32]`）；② 账本
`plan_id` 行与锚点 `plan_id` 一致；③ 锚点与账本同一 `.superpowers/sdd` 根；
④ `issued_at` 距今 ≤24h 且不在未来（>5min 视为无效）；⑤ 搜索链只在
`findProjectRoot(cwd)` 之下枚举；⑥ `project_hash === sha256(归一后的项目根)`
（跨项目重放 deny），`findArtifact` 另要求 `anchor.agent` 与请求 agent 相等
（空串不放行任何具体 agent）。

sig_version 升 v2 后 v1/无签名一律无效（D2 一刀切）；条件「同根」由同根枚举
结构性保证恒真，不再作为独立防护——C5 的闭合是 `project_hash + plan_id +
同根枚举` 三件套。

合法锚点一律由**被测代码**（`zcode_dev_workflow._write_dispatch_artifact`）
生成，测试不手搓签名——否则测试与实现同错同对。伪造用例只做最小改动
（改 scale / 改 plan_id / 改 signature / 删签名字段）。
"""

import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import zcode_dev_workflow as wf

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "hooks" / "guard-dispatch.mjs"

# 2026-12-08：改用 shutil.which 而不是 subprocess.run(["node","--version"])。
# 修前在无 node 的机器上会抛 FileNotFoundError（**收集期** ERROR，整文件红），
# 而不是按契约 skip——与 CLAUDE.md「用 shutil.which("node") 跳过」的写法不一致。
pytestmark = pytest.mark.skipif(
    shutil.which("node") is None,
    reason="node 不可用",
)

TASK = "重写支付模块的退款流程"


# --- 运行器与夹具 -----------------------------------------------------------

def run_guard(payload, *, mode="enforce", cwd=None, log_dir=None, key_file=None,
              home=None):
    env = dict(os.environ)
    env["ZES_GUARD_MODE"] = mode
    if log_dir:
        env["ZES_GUARD_LOG_DIR"] = str(log_dir)
    if key_file:
        env["ZES_GUARD_KEY_FILE"] = str(key_file)
    if home:
        env["HOME"] = str(home)
        env["USERPROFILE"] = str(home)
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


def gp(cwd):
    return tool("Task", {"subagent_type": "general-purpose"}, cwd)


def installed_home(root, *domains):
    """构造「领域已安装」的沙箱 HOME（守卫白名单只认已安装领域）。

    真实 `~/.zcode` 注册表可能被清空（domains: []），未装领域会在锚点
    校验之前被前置 deny——锚点用例需要确定性的「已安装」环境。
    """
    home = Path(root) / "installed-home"
    reg = home / ".zcode" / "expert-system" / "installed-domains.json"
    reg.parent.mkdir(parents=True, exist_ok=True)
    reg.write_text(json.dumps({
        "version": "3.4.1", "host": "zcode",
        "domains": list(domains), "updatedAt": "2026-12-04T00:00:00",
    }), encoding="utf-8")
    return home


def write_ledger(root, scale_cn, plan_id=None, name="p"):
    d = Path(root) / ".superpowers" / "sdd" / name
    d.mkdir(parents=True, exist_ok=True)
    head = "# SDD ledger\n\n"
    if plan_id:
        head += "<!-- plan_id: %s -->\n\n" % plan_id
    head += "## Scale\n%s\n" % scale_cn
    (d / "progress.md").write_text(head, encoding="utf-8")
    return d / "progress.md"


def make_anchor(root, scale, *, task=TASK, role="implementer",
                subagent="general-purpose"):
    """用被测 CLI 写合法签名锚点，返回 (path, plan)。"""
    plan = {
        "task": task,
        "scale": {"scale": scale},
        "domain": {
            "category": "backend-architecture",
            "expert_name": "软件架构师",
            "confidence": 0.9,
            "selection_basis": "heuristic",
        },
    }
    wf._write_dispatch_artifact(
        plan, role=role,
        dispatch={"subagent_type": subagent,
                  "display_name": "软件架构师",
                  "display_label": "专家：软件架构师"},
        root=str(root))
    rel = plan["domain"].get("dispatch_artifact")
    assert rel, plan["domain"]
    return Path(root) / rel, plan


def anchor_scale(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def resign(path, key_file, issued_at):
    """改 issued_at 后用被测签名函数重签（TTL 用例专用）。"""
    data = anchor_scale(path)
    data["issued_at"] = issued_at
    key = bytes.fromhex(Path(key_file).read_text(encoding="utf-8").strip())
    wf.sign_anchor_payload(data, key)
    Path(path).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def audit_rows(log_dir):
    p = Path(log_dir) / "guard-audit.jsonl"
    if not p.is_file():
        return []
    return [json.loads(line) for line in
            p.read_text(encoding="utf-8").splitlines() if line.strip()]


def norm_root(path):
    """项目根归一（与 Node `normalizeRootPath` / Python 实现同规则的独立复算）。"""
    p = os.path.abspath(str(path)).replace("\\", "/")
    if os.name == "nt":
        p = p.lower()
    if len(p) > 1 and p.endswith("/") and not re.match(r"^[a-z]:/$", p):
        p = p.rstrip("/")
    return p


def expect_project_hash(path):
    return hashlib.sha256(norm_root(path).encode("utf-8")).hexdigest()


# --- ① 验签通过 → 放行 ------------------------------------------------------

def test_valid_signed_anchor_allows(tmp_path, guard_key):
    anchor, plan = make_anchor(tmp_path, "light")
    data = anchor_scale(anchor)
    # P1-2（BP-18）：light/readonly 锚点按 v3 签名并携带 general-purpose 降级授权
    assert data["sig_version"] == "v3"
    assert data["degrade_scope"] == "general-purpose"
    assert len(data["signature"]) == 64
    assert data["project_hash"] == expect_project_hash(tmp_path)
    assert data["agent"] == "general-purpose"
    assert data["key_id"] == hashlib.sha256(
        bytes.fromhex(guard_key.read_text(encoding="utf-8").strip())
    ).hexdigest()[:8]
    write_ledger(tmp_path, "轻量", plan_id=plan["domain"]["plan_id"])
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                 log_dir=tmp_path / "log")
    assert rc == 0 and decision is None, out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["decision"] == "allow"
    assert rec["reason_code"] == "general_purpose_degrade"
    assert rec["anchor_path"], rec


def test_anchor_in_same_root_from_subdir_allows(tmp_path, guard_key):
    """cwd 在项目根之下（无 .git 无 .superpowers 的子目录）→ 仍属同根。"""
    anchor, plan = make_anchor(tmp_path, "readonly")
    write_ledger(tmp_path, "只读", plan_id=plan["domain"]["plan_id"])
    sub = tmp_path / "src" / "deep"
    sub.mkdir(parents=True)
    rc, decision, out = run_guard(gp(sub), cwd=sub, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None, out


# --- ② 伪造四类（手写 / 改 scale / 改 plan_id / 坏签名）一律 deny -----------

def test_unsigned_legacy_anchor_denies(tmp_path, guard_key):
    """存量无签名锚点（D2 一刀切）：判定同「无锚点」。"""
    write_ledger(tmp_path, "只读", plan_id="abc123def456")
    d = tmp_path / ".superpowers" / "sdd" / "dispatch-20260101-000000000001"
    d.mkdir(parents=True)
    (d / "dispatch.json").write_text(json.dumps({
        "plan_id": "abc123def456", "dispatch_id": "abc123def456:implementer",
        "scale": "readonly", "role": "implementer",
        "subagent_type": "general-purpose", "task": TASK,
    }, ensure_ascii=False), encoding="utf-8")
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "anchor_unsigned", rec


def test_tampered_scale_denies(tmp_path, guard_key):
    anchor, plan = make_anchor(tmp_path, "light")
    data = anchor_scale(anchor)
    data["scale"] = "readonly"          # 仍在放行集合内，但签名已失效
    anchor.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    write_ledger(tmp_path, "轻量", plan_id=plan["domain"]["plan_id"])
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["decision"] == "deny"
    assert rec["reason_code"] in ("general_purpose_not_degraded",
                                  "anchor_unsigned", "anchor_invalid")


def test_tampered_plan_id_denies(tmp_path, guard_key):
    anchor, plan = make_anchor(tmp_path, "light")
    data = anchor_scale(anchor)
    data["plan_id"] = "ffffffffffff"
    anchor.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    write_ledger(tmp_path, "轻量", plan_id="ffffffffffff")
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out


def test_bad_signature_denies(tmp_path, guard_key):
    anchor, plan = make_anchor(tmp_path, "light")
    data = anchor_scale(anchor)
    data["signature"] = "deadbeef" * 8
    anchor.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    write_ledger(tmp_path, "轻量", plan_id=plan["domain"]["plan_id"])
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out


def test_wrong_key_denies(tmp_path, guard_key):
    """换一把密钥（模拟攻击者自造密钥）→ 验签失败 → deny。"""
    anchor, plan = make_anchor(tmp_path, "light")
    write_ledger(tmp_path, "轻量", plan_id=plan["domain"]["plan_id"])
    other = tmp_path / "other.key"
    other.write_text(hashlib.sha256(b"attacker").hexdigest(), encoding="utf-8")
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log", key_file=other)
    assert rc == 2 and decision == "deny", out


# --- ③ 账本 plan_id 双链绑定 ------------------------------------------------

def test_ledger_missing_plan_id_denies(tmp_path, guard_key):
    make_anchor(tmp_path, "只读")
    write_ledger(tmp_path, "只读")                       # 无 plan_id 注释行
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "anchor_ledger_mismatch", rec


def test_ledger_plan_id_mismatch_denies(tmp_path, guard_key):
    make_anchor(tmp_path, "只读")
    write_ledger(tmp_path, "只读", plan_id="0123456789ab")
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "anchor_ledger_mismatch", rec


def test_anchor_from_other_dispatch_dir_denies(tmp_path, guard_key):
    """锚点在 dispatch-a、账本在 dispatch-b：plan_id 不同族 → 不得拼接放行。"""
    anchor_a, plan_a = make_anchor(tmp_path, "只读", role="analyst")
    anchor_a  # 保留引用，确保文件存在
    plan_b = {"task": "另一个任务：生成发布说明",
              "scale": {"scale": "readonly"},
              "domain": {"category": "backend-architecture",
                         "expert_name": "软件架构师", "confidence": 0.9,
                         "selection_basis": "heuristic"}}
    plan_id_b = wf._plan_id_for(plan_b)
    write_ledger(tmp_path, "只读", plan_id=plan_id_b, name="ledger-b")
    assert plan_id_b != plan_a["domain"]["plan_id"]
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "anchor_ledger_mismatch", rec


def test_workflow_general_purpose_requires_binding(tmp_path, guard_key):
    """Workflow 内 general-purpose 走同一四条件；账本缺 plan_id → deny。"""
    make_anchor(tmp_path, "轻量")
    write_ledger(tmp_path, "轻量")
    script = 'await agent({agentType: "general-purpose"});'
    rc, decision, out = run_guard(tool("Workflow", {"script": script}, tmp_path),
                                  cwd=tmp_path, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out


# --- ④ TTL ----------------------------------------------------------------

def test_expired_anchor_denies(tmp_path, guard_key):
    anchor, plan = make_anchor(tmp_path, "light")
    old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat(
        timespec="milliseconds").replace("+00:00", "Z")
    resign(anchor, guard_key, old)
    write_ledger(tmp_path, "轻量", plan_id=plan["domain"]["plan_id"])
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "anchor_expired", rec


def test_fresh_anchor_within_ttl_allows(tmp_path, guard_key):
    anchor, plan = make_anchor(tmp_path, "light")
    recent = (datetime.now(timezone.utc) - timedelta(hours=23)).isoformat(
        timespec="milliseconds").replace("+00:00", "Z")
    resign(anchor, guard_key, recent)
    write_ledger(tmp_path, "轻量", plan_id=plan["domain"]["plan_id"])
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 0 and decision is None, out


def test_future_anchor_denies(tmp_path, guard_key):
    anchor, plan = make_anchor(tmp_path, "light")
    future = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(
        timespec="milliseconds").replace("+00:00", "Z")
    resign(anchor, guard_key, future)
    write_ledger(tmp_path, "轻量", plan_id=plan["domain"]["plan_id"])
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out


# --- ⑤ 项目根边界（替代 depth<8） -------------------------------------------

def test_ancestor_anchor_in_temp_not_borrowed(tmp_path, guard_key):
    """C6 现场复现：祖先目录（%TEMP% 形态）有完整合法锚点 + 账本，
    子目录自己是项目根（含 .git）时不得借用。"""
    temp_like = tmp_path / "temp-like"
    temp_like.mkdir()
    anchor, plan = make_anchor(temp_like, "readonly")
    anchor  # noqa: B018 - 文件已生成
    write_ledger(temp_like, "只读", plan_id=plan["domain"]["plan_id"])

    project = temp_like / "pytest-of-user" / "my-project"
    (project / ".git").mkdir(parents=True)
    rc, decision, out = run_guard(gp(project), cwd=project,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] in ("no_ledger_scale", "general_purpose_not_degraded",
                                 "anchor_ledger_mismatch"), rec


def test_parent_project_anchor_not_borrowed_by_nested_repo(tmp_path, guard_key):
    """父目录项目锚点不可被子仓库（含 .git）借用。"""
    anchor, plan = make_anchor(tmp_path, "readonly")
    anchor  # noqa: B018
    write_ledger(tmp_path, "只读", plan_id=plan["domain"]["plan_id"])
    child = tmp_path / "vendor-plugin"
    (child / ".git").mkdir(parents=True)
    rc, decision, out = run_guard(gp(child), cwd=child,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out


def test_project_root_stops_at_git_even_with_parent_superpowers(tmp_path, guard_key):
    """父目录有 .superpowers 但子目录有 .git → 根是子目录（不得向上越根）。"""
    anchor, plan = make_anchor(tmp_path, "light")
    anchor  # noqa: B018
    write_ledger(tmp_path, "轻量", plan_id=plan["domain"]["plan_id"])
    child = tmp_path / "nested"
    (child / ".git").mkdir(parents=True)
    write_ledger(child, "轻量", plan_id=plan["domain"]["plan_id"])
    make_anchor(child, "light")
    rc, decision, out = run_guard(gp(child), cwd=child,
                                  log_dir=tmp_path / "log")
    assert rc == 0 and decision is None, out


# --- ⑥ Python 侧签发契约 ----------------------------------------------------

def test_cli_without_key_records_anchor_error(tmp_path, monkeypatch):
    """无密钥 → 不写半可信锚点，记 anchor_error。"""
    monkeypatch.delenv("ZES_GUARD_KEY_FILE", raising=False)
    home = tmp_path / "empty-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    plan = {"task": TASK, "scale": {"scale": "light"},
            "domain": {"category": "backend-architecture",
                       "expert_name": "软件架构师"}}
    wf._write_dispatch_artifact(plan, role="implementer", root=str(tmp_path))
    assert "dispatch_artifact" not in plan["domain"], plan["domain"]
    assert "anchor_error" in plan["domain"], plan["domain"]
    sdd = tmp_path / ".superpowers" / "sdd"
    assert not list(sdd.glob("dispatch-*/dispatch.json"))


def test_cli_never_overwrites_existing_key(tmp_path):
    key = tmp_path / "guard" / "guard.key"
    key.parent.mkdir(parents=True)
    key.write_text("a" * 64 + "\n", encoding="utf-8")
    before = key.read_text(encoding="utf-8")
    wf.ensure_guard_key(str(key))
    assert key.read_text(encoding="utf-8") == before


def test_ensure_guard_key_creates_32_byte_hex(tmp_path):
    key = tmp_path / "guard" / "guard.key"
    path = wf.ensure_guard_key(str(key))
    assert Path(path) == key
    text = key.read_text(encoding="utf-8").strip()
    assert len(text) == 64 and len(bytes.fromhex(text)) == 32


def test_signed_anchor_has_sig_fields(tmp_path, guard_key):
    anchor, plan = make_anchor(tmp_path, "medium", role="reviewer")
    data = anchor_scale(anchor)
    for field in ("sig_version", "key_id", "signature", "issued_at", "nonce",
                  "project_hash", "agent"):
        assert data.get(field), field
    assert len(data["nonce"]) == 32
    assert data["issued_at"].endswith("Z")
    assert len(data["project_hash"]) == 64
    assert data["role"] == "reviewer"
    assert data["dispatch_id"].endswith(":reviewer")


def test_plan_exposes_ledger_marker(tmp_path, guard_key):
    """plan 输出必须带 ledger 标记（plan_id + task 绑定 + 可选 agent）。"""
    plan = wf.build_dispatch_plan("分析一下这个模块的架构", root=str(tmp_path))
    ledger = plan["ledger"]
    marker = ledger["marker"]
    plan_id = ledger["plan_id"]
    assert len(plan_id) == 12
    assert marker.startswith("<!-- plan_id: %s task: %s" % (plan_id, ledger["task_hash"])), marker
    assert marker.endswith(" -->"), marker
    assert len(ledger["task_hash"]) == 32, ledger
    # 有专家时标记带 agent；无专家（readonly 且域路由未产出）时省略该段
    if ledger.get("agent"):
        assert (" agent: %s " % ledger["agent"]) in marker, marker
    else:
        assert " agent: " not in marker, marker
    assert plan["domain"]["plan_id"] == plan_id


def test_write_artifact_is_idempotent_across_roles(tmp_path, guard_key):
    plan = {"task": TASK, "scale": {"scale": "light"},
            "domain": {"category": "backend-architecture",
                       "expert_name": "软件架构师"}}
    wf._write_dispatch_artifact(plan, role="implementer", root=str(tmp_path))
    wf._write_dispatch_artifact(plan, role="reviewer", root=str(tmp_path))
    roles = [a["role"] for a in plan["domain"]["dispatch_artifacts"]]
    assert roles == ["implementer", "reviewer"]
    plan_ids = set()
    for a in plan["domain"]["dispatch_artifacts"]:
        data = json.loads((tmp_path / a["path"]).read_text(encoding="utf-8"))
        plan_ids.add(data["plan_id"])
        assert data["signature"]
    assert len(plan_ids) == 1


def test_artifact_basis_requires_valid_signature(tmp_path, guard_key):
    """findArtifact 也是锚点读盘链：无签名的 dispatch.json 不得当「有证据」。"""
    anchor, _plan = make_anchor(tmp_path, "light", subagent="软件架构师")
    data = anchor_scale(anchor)
    expert = data["subagent_type"]
    assert expert
    home = installed_home(tmp_path, "backend-architecture")
    rc, decision, out = run_guard(tool("Task", {"subagent_type": expert}, tmp_path),
                                  cwd=tmp_path, log_dir=tmp_path / "log", home=home)
    assert rc == 0 and decision is None, out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["basis"] == "artifact", rec
    assert rec["artifact_path"], rec

    legacy = {k: v for k, v in data.items()
              if k not in ("signature", "sig_version", "key_id", "issued_at", "nonce")}
    anchor.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
    rc2, decision2, out2 = run_guard(tool("Task", {"subagent_type": expert}, tmp_path),
                                     cwd=tmp_path, log_dir=tmp_path / "log", home=home)
    assert rc2 == 0 and decision2 is None, out2
    rec2 = audit_rows(tmp_path / "log")[-1]
    assert rec2["basis"] == "whitelist", rec2
    assert rec2["artifact_path"] is None


# --- ⑦ 签名互通交叉验证（Python 签发 ↔ Node 校验） -------------------------

NODE_CANONICAL = r"""
const fs = require('fs');
const crypto = require('crypto');
const a = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const keyRaw = fs.readFileSync(process.argv[3], 'utf8').trim();
const key = /^[0-9a-fA-F]{64}$/.test(keyRaw)
  ? Buffer.from(keyRaw, 'hex') : Buffer.from(keyRaw, 'utf8');
const taskHash = crypto.createHash('sha256').update(a.task, 'utf8')
  .digest('hex').slice(0, 32);
const ver = String(a.sig_version || 'v2');
const parts = [ver, a.plan_id, a.dispatch_id, a.scale, a.role,
  taskHash, a.issued_at, a.nonce, a.project_hash, a.agent];
if (ver === 'v3') parts.push(String(a.degrade_scope || ''));
const canonical = parts.join('|');
const signature = crypto.createHmac('sha256', key)
  .update(canonical, 'utf8').digest('hex');
const keyId = crypto.createHash('sha256').update(key).digest('hex').slice(0, 8);
process.stdout.write(JSON.stringify({ canonical, signature, keyId }));
"""


def test_python_and_node_signatures_match(tmp_path, guard_key):
    """两侧 canonical 串与 HMAC 必须逐字节一致（Node 侧独立实现重算）。"""
    anchor, _plan = make_anchor(tmp_path, "light")
    data = anchor_scale(anchor)
    script = tmp_path / "canon.js"
    script.write_text(NODE_CANONICAL, encoding="utf-8")
    p = subprocess.run(["node", str(script), str(anchor), str(guard_key)],
                       capture_output=True, timeout=60)
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
    out = json.loads(p.stdout.decode("utf-8"))
    assert out["canonical"].split("|")[0] == data["sig_version"]
    # canonical 第 9/10 段即 project_hash / agent（顺序固定不得重排）
    parts = out["canonical"].split("|")
    assert parts[8] == data["project_hash"]
    assert parts[9] == data["agent"]
    if data["sig_version"] == "v3":
        assert parts[10] == data["degrade_scope"]
    assert out["signature"] == data["signature"], (
        "Python 与 Node 的 canonical/HMAC 不一致：\n%s" % out["canonical"])
    assert out["keyId"] == data["key_id"]
    expected = hmac.new(
        bytes.fromhex(guard_key.read_text(encoding="utf-8").strip()),
        out["canonical"].encode("utf-8"), hashlib.sha256).hexdigest()
    assert expected == data["signature"]


def test_node_signed_anchor_is_accepted_by_guard(tmp_path, guard_key):
    """Node 侧按文档 canonical 重签 → 守卫放行（反方向互通）。"""
    anchor, plan = make_anchor(tmp_path, "light")
    data = anchor_scale(anchor)
    script = tmp_path / "canon.js"
    script.write_text(NODE_CANONICAL, encoding="utf-8")
    p = subprocess.run(["node", str(script), str(anchor), str(guard_key)],
                       capture_output=True, timeout=60)
    out = json.loads(p.stdout.decode("utf-8"))
    data["signature"] = out["signature"]
    data["key_id"] = out["keyId"]
    anchor.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    write_ledger(tmp_path, "轻量", plan_id=plan["domain"]["plan_id"])
    rc, decision, msg = run_guard(gp(tmp_path), cwd=tmp_path,
                                 log_dir=tmp_path / "log")
    assert rc == 0 and decision is None, msg


def test_v2_anchor_cannot_degrade(tmp_path, guard_key):
    """P1-2（BP-18）：旧 v2 锚点验签通过，但不得为 general-purpose 降级背书。

    v2 只能证「某次 light/readonly 派发」，不能证「本次 general-purpose 被授权」；
    必须 deny `degrade_scope_missing`（重跑 plan 生成 v3 锚点即恢复）。
    """
    anchor, plan = make_anchor(tmp_path, "light")
    data = anchor_scale(anchor)
    data.pop("degrade_scope", None)
    key = bytes.fromhex(guard_key.read_text(encoding="utf-8").strip())
    wf.sign_anchor_payload(data, key)          # 无 scope → 按 v2 重签
    assert data["sig_version"] == "v2"
    anchor.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    write_ledger(tmp_path, "轻量", plan_id=plan["domain"]["plan_id"])
    rc, decision, msg = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", msg
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "degrade_scope_missing", rec


# --- ⑧ canonical v2：project_hash + agent（收口轮 9 · P2-1/P2-2） ----------

def test_copied_anchor_and_ledger_in_other_project_denies(tmp_path, guard_key):
    """C5 跨项目重放：锚点+账本整目录复制到另一个项目根 → project_hash 不符 deny。

    这是条件④（同根）恒真后剩下的真实攻击面：攻击者把别的项目里「合法签名 +
    合法账本」整包搬过来，同根与 plan_id 都成立，只有 project_hash 挡得住。
    """
    src = tmp_path / "proj-a"
    (src / ".git").mkdir(parents=True)
    _anchor, plan = make_anchor(src, "readonly")
    write_ledger(src, "只读", plan_id=plan["domain"]["plan_id"])
    dst = tmp_path / "proj-b"
    (dst / ".git").mkdir(parents=True)
    shutil.copytree(src / ".superpowers", dst / ".superpowers")
    rc, decision, out = run_guard(gp(dst), cwd=dst, log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "anchor_project_mismatch", rec


def test_tampered_agent_denies(tmp_path, guard_key):
    """复制锚点后改 agent（想借给别的专家/别的派发）→ 签名失效 → deny。"""
    anchor, plan = make_anchor(tmp_path, "light", subagent="软件架构师")
    data = anchor_scale(anchor)
    data["agent"] = "代码审查员"
    anchor.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    write_ledger(tmp_path, "轻量", plan_id=plan["domain"]["plan_id"])
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "anchor_invalid", rec


def test_v1_signed_anchor_denies(tmp_path, guard_key):
    """D2：sig_version=v1 的锚点即使 HMAC 正确也一律无效（不设宽限期）。"""
    anchor, plan = make_anchor(tmp_path, "light")
    data = anchor_scale(anchor)
    key = bytes.fromhex(guard_key.read_text(encoding="utf-8").strip())
    msg = "|".join([
        "v1", data["plan_id"], data["dispatch_id"], data["scale"], data["role"],
        wf.anchor_task_hash(data["task"]), data["issued_at"], data["nonce"],
    ])
    data["sig_version"] = "v1"
    data["signature"] = hmac.new(key, msg.encode("utf-8"),
                                 hashlib.sha256).hexdigest()
    anchor.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    write_ledger(tmp_path, "轻量", plan_id=plan["domain"]["plan_id"])
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "anchor_unsigned", rec


def test_artifact_requires_matching_agent(tmp_path, guard_key):
    """审计增强链：锚点 agent 与请求 agent 不符 → 不算「有 artifact」。"""
    make_anchor(tmp_path, "light", subagent="软件架构师")
    home = installed_home(tmp_path, "backend-architecture", "engineering-quality")
    rc, decision, out = run_guard(
        tool("Task", {"subagent_type": "代码审查员"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log", home=home)
    assert rc == 0 and decision is None, out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["basis"] == "whitelist", rec
    assert rec["artifact_path"] is None, rec


def test_empty_agent_anchor_matches_no_expert(tmp_path, guard_key):
    """agent 为空串的锚点不放行任何具体 agent（不得当万能证据）。

    空串无法由 CLI 产出（空 subagent_type 会回退到专家名），所以这里用被测
    签名函数重签一个 agent="" 的锚点——守卫的规则必须对「手上有密钥的人」
    同样成立：空 agent 只证明「某次派发」，不证明「这次派发的专家」。
    """
    anchor, _plan = make_anchor(tmp_path, "light", subagent="软件架构师")
    data = anchor_scale(anchor)
    key = bytes.fromhex(guard_key.read_text(encoding="utf-8").strip())
    data["agent"] = ""
    wf.sign_anchor_payload(data, key)
    anchor.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    home = installed_home(tmp_path, "backend-architecture")
    rc, decision, out = run_guard(
        tool("Task", {"subagent_type": "软件架构师"}, tmp_path),
        cwd=tmp_path, log_dir=tmp_path / "log", home=home)
    assert rc == 0 and decision is None, out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["basis"] == "whitelist", rec
    assert rec["artifact_path"] is None, rec


def test_placeholder_plan_id_marker_denies(tmp_path, guard_key):
    """未替换的模板占位符不构成 12hex 标记 → fail-closed deny。"""
    _anchor, _plan = make_anchor(tmp_path, "readonly")
    d = tmp_path / ".superpowers" / "sdd" / "p"
    d.mkdir(parents=True, exist_ok=True)
    (d / "progress.md").write_text(
        "# SDD ledger\n\n<!-- plan_id: 待 plan 输出填写 -->\n\n## Scale\n只读\n",
        encoding="utf-8")
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "anchor_ledger_mismatch", rec


def test_project_root_anchor_visible_to_its_descendant(tmp_path, guard_key):
    """设计内行为：锚点对其项目根的后代可见（同根不同 cwd）。

    与 test_parent_project_anchor_not_borrowed_by_nested_repo 的差别：那里后代
    自身是项目根（含 .git），这里后代不是独立项目根，属于同一项目。
    """
    anchor, plan = make_anchor(tmp_path, "readonly")
    write_ledger(tmp_path, "只读", plan_id=plan["domain"]["plan_id"])
    sub = tmp_path / "src" / "module" / "deep"
    sub.mkdir(parents=True)
    rc, decision, out = run_guard(gp(sub), cwd=sub, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None, out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "general_purpose_degrade", rec


# --- ⑨ plan 输出 marker ↔ 守卫校验 / 模板（P2-5） ---------------------------

def test_plan_marker_is_accepted_by_guard(tmp_path, guard_key, monkeypatch):
    """plan 输出的 ledger.marker 抄进账本首 60 行 → 守卫按同一 plan_id 放行。

    锁「plan 产出」与「守卫校验」同一来源：任何一侧改格式（比如多一个空格、
    换成大写 hex）这条用例都会红。
    """
    # 真实注册表可能被清空（domains: [] → 未装领域封顶 0.45 → 低置信只读
    # 不产锚点）；给路由一个确定性的「已安装」HOME。load_installed_domains
    # 带 lru_cache，改 HOME 后必须清缓存（否则命中会话早期的空集缓存）。
    home = installed_home(tmp_path, "backend-architecture")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    from installed_domains import invalidate_installed_domains
    invalidate_installed_domains()
    plan = wf.build_dispatch_plan("分析一下这个模块的架构", root=str(tmp_path))
    marker = plan["ledger"]["marker"]
    assert plan["domain"].get("dispatch_artifact"), plan["domain"]
    d = tmp_path / ".superpowers" / "sdd" / "p"
    d.mkdir(parents=True, exist_ok=True)
    (d / "progress.md").write_text(
        "# SDD ledger\n\n%s\n\n## Scale\n只读\n" % marker, encoding="utf-8")
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 0 and decision is None, out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "general_purpose_degrade", rec


def test_progress_template_declares_plan_id_marker():
    """模板必须带 plan_id marker 位并说明来源，且不得预置真实 12hex。"""
    tpl = (ROOT / "templates" / "progress.md").read_text(encoding="utf-8")
    head = "\n".join(tpl.splitlines()[:60])
    assert "<!-- plan_id:" in head, "模板首 60 行缺 plan_id marker 位"
    assert "ledger.marker" in tpl, "模板未说明 marker 来源（plan 输出原样抄入）"
    assert not re.search(r"<!--\s*plan_id:\s*[0-9a-f]{12}\s*-->", tpl), (
        "模板不得预置真实 plan_id（抄错会被守卫判 anchor_ledger_mismatch）")


def test_plan_command_documents_marker_copy():
    """`/wf:plan` 文档必须要求把 ledger.marker 原样抄进 progress.md。"""
    text = (ROOT / "commands" / "wf" / "plan.md").read_text(encoding="utf-8")
    assert "ledger.marker" in text
    assert "progress.md" in text


# --- ⑩ 收口轮 10：签发侧 findProjectRoot 对偶 + agent 归一强制 --------------

def _subdir_plan(scale="readonly"):
    return {
        "task": TASK,
        "scale": {"scale": scale},
        "domain": {
            "category": "backend-architecture",
            "expert_name": "软件架构师",
            "confidence": 0.9,
            "selection_basis": "heuristic",
        },
    }


def _subdir_dispatch():
    return {"subagent_type": "general-purpose",
            "display_name": "软件架构师",
            "display_label": "专家：软件架构师"}


def test_subdir_root_signs_at_project_root(tmp_path, guard_key):
    """`--root` 指向项目子目录：锚点必须签在 findProjectRoot（同守卫）上。

    修前签发侧直接用 --root 当项目根，把锚点写进子目录 `.superpowers`，而
    守卫从子目录 cwd 向上找到的真实根是父仓库 → 永远匹配不上（monorepo
    子包永久 deny）。这里同时要求「用真实根签发」与「root 不一致要告警」。
    """
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    sub = repo / "packages" / "pkg"
    sub.mkdir(parents=True)
    plan = _subdir_plan()
    wf._write_dispatch_artifact(plan, role="implementer",
                                dispatch=_subdir_dispatch(), root=str(sub))
    rel = plan["domain"].get("dispatch_artifact")
    assert rel, plan["domain"]
    anchor = repo / rel
    assert anchor.is_file(), "锚点必须签在项目根，而不是 --root 子目录"
    assert not (sub / ".superpowers").exists(), "子目录不得自造 .superpowers"
    data = anchor_scale(anchor)
    assert data["project_hash"] == expect_project_hash(repo)
    warn = plan["domain"].get("anchor_error") or ""
    assert "项目根" in warn, plan["domain"]


def test_subdir_issued_anchor_allows_from_subdir_cwd(tmp_path, guard_key):
    """monorepo 实测：子目录签发 → 子目录 cwd 验签放行（不再永久 deny）。"""
    repo = tmp_path / "monorepo"
    (repo / ".git").mkdir(parents=True)
    sub = repo / "svc" / "api"
    sub.mkdir(parents=True)
    plan = _subdir_plan()
    wf._write_dispatch_artifact(plan, role="implementer",
                                dispatch=_subdir_dispatch(), root=str(sub))
    assert plan["domain"].get("dispatch_artifact"), plan["domain"]
    write_ledger(repo, "只读", plan_id=plan["domain"]["plan_id"])
    rc, decision, out = run_guard(gp(sub), cwd=sub, log_dir=tmp_path / "log")
    assert rc == 0 and decision is None, out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "general_purpose_degrade", rec


def _resign_agent(anchor, guard_key, value):
    """改 agent 后用被测签名函数重签：模拟「持钥者」签出变体。"""
    data = anchor_scale(anchor)
    data["agent"] = value
    key = bytes.fromhex(guard_key.read_text(encoding="utf-8").strip())
    wf.sign_anchor_payload(data, key)
    anchor.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_agent_prefix_variant_denies(tmp_path, guard_key):
    """验签通过但 agent 带插件前缀 → normalizeAgent 后不再相等 → anchor_invalid。"""
    anchor, plan = make_anchor(tmp_path, "readonly")
    _resign_agent(anchor, guard_key, "zcode-expert-system:general-purpose")
    write_ledger(tmp_path, "只读", plan_id=plan["domain"]["plan_id"])
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "anchor_invalid", rec


def test_agent_surrounding_space_variant_denies(tmp_path, guard_key):
    """验签通过但 agent 带首尾空白 → 归一后不等 → anchor_invalid。"""
    anchor, plan = make_anchor(tmp_path, "readonly")
    _resign_agent(anchor, guard_key, " general-purpose ")
    write_ledger(tmp_path, "只读", plan_id=plan["domain"]["plan_id"])
    rc, decision, out = run_guard(gp(tmp_path), cwd=tmp_path,
                                  log_dir=tmp_path / "log")
    assert rc == 2 and decision == "deny", out
    rec = audit_rows(tmp_path / "log")[-1]
    assert rec["reason_code"] == "anchor_invalid", rec


def test_missing_implementer_reason_aligns_d8():
    """D8：无实施者走 blocking，不再声明降级到兜底代理。"""
    _reviewer, level, reason = wf._pick_reviewer(None, has_git=True)
    assert level == "L1", reason
    assert "已降级" not in reason, reason
    assert "blocking" in reason, reason
