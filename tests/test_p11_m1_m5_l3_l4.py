# -*- coding: utf-8 -*-
"""M1/M5/L3/L4 修复验收测试（RED 阶段先行落笔）。

  M1  棘轮（规模只能升不能降）：_apply_ledger_scale_conflict 已有 downgrade 判定，
      但 detail 仅 "（疑似降级）" 提示；本修复让降级时产独立 reason=ratchet_downgrade，
      使门禁报告可机械识别降级，而非混在 scale_conflict 里。
  M5  hooks.json 契约守卫：合法 JSON、注册三类事件、钩子为 type:process、
      使用 ZCODE_PLUGIN_ROOT、声明超时（v3.4.0 起仅 ZCode，原「两份配置一致」
      的对偶断言随 Claude Code 适配移除）。
  L3  hooks.json 实际 type 与守卫/安装器假设的 process 型一致（process 型钩子
      schema 无 env 字段，模式默认值才必须落用户级文件）。
  L4  覆盖盲区：为 openspec_engine cmd_status 的 specs/artifacts 分支、
      workflow_check normalize_scale 非字符串分支、_apply_ledger_scale_conflict
      的 recorded is None 且 scale_key != readonly 静默分支补测试。

TDD 铁律：本文件先红（生产代码未改），实现后转绿。
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from scripts import workflow_check as wc  # noqa: E402

ENGINE = PROJECT_ROOT / "scripts" / "openspec_engine.py"
INSTALL_JS = PROJECT_ROOT / "scripts" / "install.js"
ZCODE_HOOKS = PROJECT_ROOT / "hooks" / "hooks.json"


# ---------------------------------------------------------------------------
# M1：棘轮降级必须产独立 reason=ratchet_downgrade（可机械识别）
# ---------------------------------------------------------------------------

def _build_project_with_ledger_scale(proj, ledger_scale):
    """构造带指定 ## Scale 段的最小项目。"""
    (proj / "openspec/changes/demo/specs/auth").mkdir(parents=True)
    (proj / "openspec/specs/auth").mkdir(parents=True)
    (proj / "docs").mkdir()
    (proj / ".superpowers/sdd/p").mkdir(parents=True)
    (proj / "openspec/changes/demo/proposal.md").write_text("x\n", encoding="utf-8")
    (proj / "openspec/changes/demo/design.md").write_text("x\n", encoding="utf-8")
    (proj / "openspec/changes/demo/tasks.md").write_text("- [x] 1.1 a\n", encoding="utf-8")
    (proj / "openspec/changes/demo/specs/auth/spec.md").write_text("x\n", encoding="utf-8")
    (proj / "openspec/changes/demo/.openspec.yaml").write_text("n: d\n", encoding="utf-8")
    (proj / "openspec/specs/auth/spec.md").write_text("x\n", encoding="utf-8")
    (proj / "docs/p.md").write_text(
        "### Task 1: a\n## Baseline\nx\n## Review\nindependence: L0\nspec: ✅\n"
        "## Rulings\nx\n## Integration Verification\nx\n"
        "## Goal\nx\n## Architecture\nx\n## Tech Stack\nx\n## Spec\nx\n"
        "## Review Focus\nx\n## Global Constraints\nx\n## Dependencies\nx\n## File Scope\nx\n",
        encoding="utf-8")
    (proj / ".superpowers/sdd/p/progress.md").write_text(
        "# SDD ledger — plan: docs/p.md\n\nindependence: L0\n"
        "## Scale\n%s\nTask 1: complete (abc)\n" % ledger_scale,
        encoding="utf-8")


def test_m1_downgrade_produces_ratchet_downgrade_reason(tmp_path):
    """账本记录 large，--scale 传 light（降级）必须产 reason=ratchet_downgrade 的 FAIL。"""
    _build_project_with_ledger_scale(tmp_path, "large")
    rep, _ctx = wc.run(change="demo", plan="docs/p.md", scale="light", root=str(tmp_path))
    bad = [i for i in rep.items
           if i["status"] == wc.FAIL and i.get("reason") == "ratchet_downgrade"]
    assert bad, (
        "棘轮降级未产 reason=ratchet_downgrade——门禁报告无法机械识别降级。"
        "items=%s" % [(i["id"], i["status"], i.get("reason")) for i in rep.items
                      if i.get("reason")]
    )
    # detail 必须明示"降级"
    assert any("降级" in (i.get("detail") or "") for i in bad), (
        "ratchet_downgrade 的 detail 未写明降级：%s" % [i["detail"] for i in bad]
    )


def test_m1_upgrade_still_fails_without_downgrade_reason(tmp_path):
    """反向守卫：账本记录 light，--scale 传 large（升级）。

    注意：账本记录 light 而 --scale=large 本身就是「账本与 --scale 不一致」，
    按 P1-4 口径必须 FAIL（malformed:scale_conflict），但 reason 不得为
    ratchet_downgrade（升级不是降级）。
    """
    _build_project_with_ledger_scale(tmp_path, "light")
    rep, _ctx = wc.run(change="demo", plan="docs/p.md", scale="large", root=str(tmp_path))
    bad = [i for i in rep.items
           if i["id"] == "S0.SCALE_CONFLICT" and i["status"] == wc.FAIL
           and i.get("reason") == "ratchet_downgrade"]
    assert not bad, "规模升级被误判为 ratchet_downgrade：%s" % [
        (i["id"], i.get("reason")) for i in bad]


# ---------------------------------------------------------------------------
# M5：hooks.json 契约守卫（仅 ZCode 一份 hook 配置）
# ---------------------------------------------------------------------------

def _hook_entries(data, event):
    """某事件下的全部钩子条目。"""
    return [h for group in data["hooks"][event] for h in group["hooks"]]


def test_m5_hooks_json_valid_and_registers_three_events():
    """hooks.json 为合法 JSON，且注册 SessionStart / UserPromptSubmit / PreToolUse。"""
    data = json.loads(ZCODE_HOOKS.read_text(encoding="utf-8"))
    for event in ("SessionStart", "UserPromptSubmit", "PreToolUse"):
        assert _hook_entries(data, event), "hooks.json 未注册 %s" % event


def test_m5_hooks_json_uses_zcode_plugin_root_and_timeout():
    """每个钩子都经 ZCODE_PLUGIN_ROOT 定位脚本，并声明正数 timeoutMs。"""
    data = json.loads(ZCODE_HOOKS.read_text(encoding="utf-8"))
    for event in ("SessionStart", "UserPromptSubmit", "PreToolUse"):
        for h in _hook_entries(data, event):
            args = h.get("args", [])
            assert any("${ZCODE_PLUGIN_ROOT}/hooks/" in a for a in args), (
                "%s 的钩子须经 ZCODE_PLUGIN_ROOT 定位：%r" % (event, args))
            assert isinstance(h.get("timeoutMs"), int) and h["timeoutMs"] > 0, (
                "%s 的钩子须声明正数 timeoutMs：%r" % (event, h))


# ---------------------------------------------------------------------------
# L3：hooks.json 实际 type 为 process（守卫与安装器的共同假设）
# ---------------------------------------------------------------------------

def test_l3_hooks_json_type_is_process():
    """hooks.json 的全部钩子为 type:process（process 型 schema 无 env 字段，
    守卫模式默认值因此必须落用户级 mode.default）。"""
    data = json.loads(ZCODE_HOOKS.read_text(encoding="utf-8"))
    for event in ("SessionStart", "UserPromptSubmit", "PreToolUse"):
        for h in _hook_entries(data, event):
            assert h.get("type") == "process", (
                "hooks.json %s 的钩子 type 应为 process，实际 %r" % (event, h.get("type")))
    # 插件清单**不得**再显式声明 hooks：ZCode 自动发现 <pluginRoot>/hooks/hooks.json，
    # 清单再声明一次会被登记两遍 → 插件页报 "Duplicate plugin hooks file ignored"。
    # hooks.json 放插件根 hooks/ 即可被加载，无需清单声明。
    manifest = json.loads((PROJECT_ROOT / ".zcode-plugin" / "plugin.json")
                          .read_text(encoding="utf-8"))
    assert "hooks" not in manifest, (
        "插件清单不得声明 hooks 字段（会被 ZCode 登记两遍 → Duplicate 告警）：%r"
        % manifest.get("hooks"))
    src = INSTALL_JS.read_text(encoding="utf-8")
    assert "hooks: 'hooks/hooks.json'" not in src, (
        "install.js 生成的插件清单不得再写 hooks 字段（自动发现即可）")


# ---------------------------------------------------------------------------
# L4：openspec_engine cmd_status 的 specs/artifacts 分支覆盖
# ---------------------------------------------------------------------------

def _run_engine(*args, root):
    cmd = [sys.executable, str(ENGINE), "--root", str(root)] + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, shell=False,
                          encoding="utf-8", errors="replace")


def test_l4_status_artifacts_dir_branch(tmp_path):
    """cmd_status 当 change 含 artifacts/ 目录时，扁平 artifactPaths 仍产出（M2 修复不破坏）。"""
    _run_engine("new-change", "my-change", root=tmp_path)
    # 构造 artifacts 文件
    art_dir = tmp_path / "openspec" / "changes" / "my-change" / "artifacts"
    art_dir.mkdir(parents=True)
    (art_dir / "notes.txt").write_text("note", encoding="utf-8")
    r = _run_engine("status", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    ap = data["artifactPaths"]
    # 扁平 artifacts 文件仍在
    assert "notes.txt" in ap, "artifacts/ 下文件的扁平映射应保留：%r" % ap
    # 嵌套 specs.existingOutputPaths 也在（M2 修复）
    assert "specs" in ap and "existingOutputPaths" in ap["specs"]


def test_l4_status_no_artifacts_no_specs(tmp_path):
    """cmd_status 无 artifacts 无 specs 时，artifactPaths.specs.existingOutputPaths=[]。"""
    _run_engine("new-change", "my-change", root=tmp_path)
    r = _run_engine("status", "--change", "my-change", root=tmp_path)
    data = json.loads(r.stdout)
    ap = data["artifactPaths"]
    assert ap.get("specs", {}).get("existingOutputPaths") == [], (
        "无 specs 时 existingOutputPaths 应为 []，实际 %r" % ap
    )


# ---------------------------------------------------------------------------
# L4：workflow_check normalize_scale 非字符串分支
# ---------------------------------------------------------------------------

def test_l4_normalize_scale_non_string_returns_invalid():
    """normalize_scale 对非字符串（None/int/list）返回 (空串, False)，不崩溃。"""
    wf = wc.load_workflow()
    for bad in (None, 123, [], {}, 0):
        key, valid = wc.normalize_scale(wf, bad)
        assert key == "" and valid is False, (
            "normalize_scale(%r) 应返回 ('', False)，实际 (%r, %r)" % (bad, key, valid)
        )


# ---------------------------------------------------------------------------
# L4：workflow_check _apply_ledger_scale_conflict recorded is None 且 scale_key != readonly
# ---------------------------------------------------------------------------

def test_l4_ledger_no_scale_section_non_readonly_no_fail(tmp_path):
    """账本缺 ## Scale 段且 scale_key != readonly 时，不产 S0.SCALE_CONFLICT FAIL（静默兼容）。"""
    (proj := tmp_path).mkdir(exist_ok=True)
    (proj / "openspec/changes/demo/specs/auth").mkdir(parents=True)
    (proj / "openspec/specs/auth").mkdir(parents=True)
    (proj / "docs").mkdir()
    (proj / ".superpowers/sdd/p").mkdir(parents=True)
    (proj / "openspec/changes/demo/proposal.md").write_text("x\n", encoding="utf-8")
    (proj / "openspec/changes/demo/design.md").write_text("x\n", encoding="utf-8")
    (proj / "openspec/changes/demo/tasks.md").write_text("- [x] 1.1 a\n", encoding="utf-8")
    (proj / "openspec/changes/demo/specs/auth/spec.md").write_text("x\n", encoding="utf-8")
    (proj / "openspec/changes/demo/.openspec.yaml").write_text("n: d\n", encoding="utf-8")
    (proj / "openspec/specs/auth/spec.md").write_text("x\n", encoding="utf-8")
    # 账本无 ## Scale 段
    (proj / ".superpowers/sdd/p/progress.md").write_text(
        "# SDD ledger — plan: docs/p.md\n\nindependence: L0\nTask 1: complete (abc)\n",
        encoding="utf-8")
    rep, _ctx = wc.run(change="demo", plan="docs/p.md", scale="medium", root=str(proj))
    # 非 readonly 且账本缺 Scale 段：不得产 S0.SCALE_CONFLICT FAIL
    bad = [i for i in rep.items
           if i["id"] == "S0.SCALE_CONFLICT" and i["status"] == wc.FAIL]
    assert not bad, (
        "账本缺 Scale 段且非 readonly 时被误判 SCALE_CONFLICT FAIL：%s"
        % [(i["id"], i.get("reason")) for i in bad]
    )