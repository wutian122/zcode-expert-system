"""workflow.json component_registry 与 self_check 第 8 条回归测试。

验证：
1. 所有 stages[].components 都在 component_registry 登记（无遗漏）。
2. 每个登记项的 internal 路径在磁盘上存在。
3. required: true 的资产存在。
4. workflow.json 中 `openspec:` 冒号名已全部清零。
5. workflow_check.py --self_check 退出码 0（基线无漂移）。
6. 临时重命名一个 required 资产后 self_check 退出码非 0（再恢复）。
"""

import json
import os
import pathlib
import subprocess
import sys

import pytest

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOW_JSON = os.path.join(PLUGIN_ROOT, "config", "workflow.json")
WORKFLOW_CHECK = os.path.join(PLUGIN_ROOT, "scripts", "workflow_check.py")


def load_workflow():
    with open(WORKFLOW_JSON, encoding="utf-8") as f:
        return json.load(f)


def test_registry_覆盖所有_components():
    wf = load_workflow()
    registry = wf.get("component_registry", {}) or {}
    for s in wf.get("stages", []):
        for comp in s.get("components", []):
            assert comp in registry, "组件 %r 在 stage %s 中未登记" % (comp, s["id"])


def test_registry_internal路径存在():
    wf = load_workflow()
    registry = wf.get("component_registry", {}) or {}
    for comp, entry in registry.items():
        if not isinstance(entry, dict):
            continue  # 跳过 "$comment" 等非条目键
        internal = entry.get("internal")
        assert internal is not None, "组件 %r 缺 internal 字段" % comp
        path = os.path.join(PLUGIN_ROOT, internal)
        assert os.path.exists(path), "组件 %r 的 internal 路径不存在：%s" % (comp, internal)


def test_registry_required资产存在():
    wf = load_workflow()
    registry = wf.get("component_registry", {}) or {}
    for comp, entry in registry.items():
        if not isinstance(entry, dict):
            continue  # 跳过 "$comment" 等非条目键
        if entry.get("required") is True:
            scripts = entry.get("scripts") or {}
            for script_name, script_rel in scripts.items():
                path = os.path.join(PLUGIN_ROOT, script_rel)
                assert os.path.exists(path), \
                    "组件 %r 的必需脚本 %s 路径不存在：%s" % (comp, script_name, script_rel)


def test_冒号名已清零():
    text = open(WORKFLOW_JSON, encoding="utf-8").read()
    assert "openspec:" not in text, "workflow.json 中仍有 openspec: 冒号名（应改为连字符名）"


def test_self_check_rc_0():
    proc = subprocess.run([sys.executable, WORKFLOW_CHECK, "--self-check"],
                          capture_output=True, text=True, cwd=PLUGIN_ROOT,
                          encoding='utf-8', errors='replace')
    assert proc.returncode == 0, "self_check 应返回 0，实际 %d：%s" % (
        proc.returncode, proc.stdout + proc.stderr)


def test_self_check_缺失资产即失败(tmp_path):
    """缺失 required 资产时 self_check 必须非零退出。

    2026-12-08：改为在**临时副本**上操作。修前直接 os.replace 仓库里真实的
    `references/stage-S4-env-baseline.md`，靠 finally 恢复——用例被 Ctrl-C /
    超时中断时会让仓库永久缺一个 self_check 必需文件（违反「测试只碰 tmp」）。
    """
    import shutil as _sh
    _root = pathlib.Path(PLUGIN_ROOT)
    work = tmp_path / "work"
    # self_check 会核对此表中的每一处 internal / scripts 路径，副本必须齐全，
    # 否则失败原因会被「别的资产也缺」掩盖（实测缺 vendor/ 时就报了 4 条无关 DRIFT）。
    for rel in ("config", "references", "templates", "vendor"):
        _sh.copytree(_root / rel, work / rel)
    work_scripts = work / "scripts"
    _sh.copytree(_root / "scripts", work_scripts)
    target = work / "references" / "stage-S4-env-baseline.md"
    assert target.is_file(), "夹具不成立：副本缺 baseline 资产"
    target.unlink()
    proc = subprocess.run(
        [sys.executable, str(work_scripts / "workflow_check.py"), "--self-check"],
        capture_output=True, text=True, cwd=str(work),
        encoding='utf-8', errors='replace')
    assert proc.returncode != 0, \
        "缺失 required 资产时 self_check 应非零退出，实际 %d" % proc.returncode
    assert "stage-S4-env-baseline.md" in (proc.stdout + proc.stderr), \
        "self_check 应点出缺失的资产文件"
    # 恢复副本后应重新通过（验证失败原因确实是缺文件）
    target.write_text("## Baseline\nx\n", encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(work_scripts / "workflow_check.py"), "--self-check"],
        capture_output=True, text=True, cwd=str(work),
        encoding='utf-8', errors='replace')
    assert proc.returncode == 0, "恢复后 self_check 应返回 0，实际 %d：%s" % (
        proc.returncode, proc.stdout + proc.stderr)

