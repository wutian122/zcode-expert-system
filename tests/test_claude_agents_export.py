# -*- coding: utf-8 -*-
"""Claude Code 专家部署与 Workflow 生成器的回归测试。

覆盖两条新契约：
1. `scripts/claude-agents.js`：只产 Claude Code 格式（name=专家 id、
   description 带中文名、无 ZCode 专有字段）；注册表驱动卸载；dry-run 零写。
2. `scripts/workflow_emit.py`：渲染结果满足守卫的静态约束——每个
   `agent(...)` 都带字面量 agentType、无占位符残留、专家必须已部署。

隔离：所有写操作都落在 tmp_path；不读写真实 ~/.zcode / ~/.claude。
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")

pytestmark = []

requires_node = pytest.mark.skipif(NODE is None, reason="需要 node 运行 claude-agents.js")


def run_node(args, cwd=None):
    proc = subprocess.run(
        [NODE, str(ROOT / "scripts" / "claude-agents.js")] + args,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(cwd) if cwd else None,
    )
    return proc


def run_emit(args):
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "scripts" / "workflow_emit.py")] + args,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return proc


def make_project(tmp_path):
    agents_dir = tmp_path / ".claude" / "agents"
    agents_dir.mkdir(parents=True)
    return tmp_path, agents_dir


# --- 导出器 ---------------------------------------------------------------


@requires_node
def test_install_writes_claude_format_only(tmp_path):
    project, agents = make_project(tmp_path)
    proc = run_node([
        "install", "--domains", "backend-architecture",
        "--experts", "expert-engineering-backend-architect",
        "--out", str(agents),
    ])
    assert proc.returncode == 0, proc.stderr
    md = (agents / "expert-engineering-backend-architect.md").read_text(encoding="utf-8")
    assert md.startswith("---\nname: expert-engineering-backend-architect\n")
    assert "【专家：后端架构师】" in md
    # ZCode 专有字段不得出现
    for field in ("emoji:", "color:", "injectAgentsMd:"):
        assert field not in md.split("---")[1]


@requires_node
def test_install_is_idempotent_and_registry_merges(tmp_path):
    project, agents = make_project(tmp_path)
    args = [
        "install", "--domains", "backend-architecture",
        "--experts", "expert-engineering-backend-architect", "--out", str(agents),
    ]
    assert run_node(args).returncode == 0
    first = (agents / "expert-engineering-backend-architect.md").read_text(encoding="utf-8")
    assert run_node(args).returncode == 0
    second = (agents / "expert-engineering-backend-architect.md").read_text(encoding="utf-8")
    assert first == second

    registry = json.loads((agents / ".zes-registry.json").read_text(encoding="utf-8"))
    ids = [a["id"] for a in registry["agents"]]
    assert ids.count("expert-engineering-backend-architect") == 1


@requires_node
def test_dry_run_writes_nothing(tmp_path):
    project, agents = make_project(tmp_path)
    proc = run_node([
        "install", "--domains", "backend-architecture",
        "--experts", "expert-engineering-backend-architect",
        "--out", str(agents), "--dry-run",
    ])
    assert proc.returncode == 0
    assert list(agents.iterdir()) == []


@requires_node
def test_uninstall_removes_only_registered_domain(tmp_path):
    project, agents = make_project(tmp_path)
    assert run_node([
        "install", "--domains", "backend-architecture",
        "--experts", "expert-engineering-backend-architect", "--out", str(agents),
    ]).returncode == 0
    assert run_node([
        "install", "--domains", "engineering-quality",
        "--experts", "expert-engineering-code-reviewer", "--out", str(agents),
    ]).returncode == 0

    # 手动放一个不属于注册表的文件，卸载不得碰它
    keep = agents / "user-handwritten.md"
    keep.write_text("---\nname: user-handwritten\n---\nkeep\n", encoding="utf-8")

    proc = run_node([
        "uninstall", "--domains", "backend-architecture", "--out", str(agents),
    ])
    assert proc.returncode == 0, proc.stderr
    assert not (agents / "expert-engineering-backend-architect.md").exists()
    assert (agents / "expert-engineering-code-reviewer.md").exists()
    assert keep.exists()
    registry = json.loads((agents / ".zes-registry.json").read_text(encoding="utf-8"))
    assert [a["id"] for a in registry["agents"]] == ["expert-engineering-code-reviewer"]


@requires_node
def test_rejects_unknown_domain_and_expert(tmp_path):
    project, agents = make_project(tmp_path)
    assert run_node([
        "install", "--domains", "no-such-domain", "--out", str(agents),
    ]).returncode == 1
    assert run_node([
        "install", "--domains", "backend-architecture",
        "--experts", "not-a-real-expert", "--out", str(agents),
    ]).returncode == 1


@requires_node
def test_experts_arg_must_belong_to_selected_domain(tmp_path):
    project, agents = make_project(tmp_path)
    proc = run_node([
        "install", "--domains", "backend-architecture",
        "--experts", "expert-engineering-code-reviewer",  # 属 engineering-quality
        "--out", str(agents),
    ])
    assert proc.returncode == 1
    assert "不在所选领域内" in proc.stderr


# --- 2026-12-10 体验优化：show / --force / uninstall 交互安全 ----------------


@requires_node
def test_show_lists_all_domains_with_installed_mark(tmp_path):
    project, agents = make_project(tmp_path)
    assert run_node([
        "install", "--domains", "backend-architecture",
        "--experts", "expert-engineering-backend-architect", "--out", str(agents),
    ]).returncode == 0
    proc = run_node(["show", "--out", str(agents)])
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    assert "[backend-architecture]" in out
    assert "✓ expert-engineering-backend-architect" in out
    # 未装专家以空位显示
    assert "  expert-engineering-api-platform-engineer" in out
    assert "合计：可装 331 位，已装 1 位" in out


@requires_node
def test_show_domain_filter(tmp_path):
    project, agents = make_project(tmp_path)
    proc = run_node(["show", "--domains", "game-dev", "--out", str(agents)])
    assert proc.returncode == 0
    assert "[game-dev]" in proc.stdout
    assert "[backend-architecture]" not in proc.stdout


@requires_node
def test_install_skips_foreign_file_without_force(tmp_path):
    """安全契约：目标文件存在但不在注册表（手写/外部）→ 默认跳过不覆盖。"""
    project, agents = make_project(tmp_path)
    foreign = agents / "expert-engineering-backend-architect.md"
    foreign.write_text("---\nname: my-own-file\n---\n手写内容\n", encoding="utf-8")
    proc = run_node([
        "install", "--domains", "backend-architecture",
        "--experts", "expert-engineering-backend-architect", "--out", str(agents),
    ])
    assert proc.returncode == 0, proc.stderr
    assert "跳过" in proc.stdout
    assert "手写内容" in foreign.read_text(encoding="utf-8")
    # 跳过时不写注册表（written=0），文件不应生成
    assert not (agents / ".zes-registry.json").exists()


@requires_node
def test_install_force_overwrites_foreign_file(tmp_path):
    project, agents = make_project(tmp_path)
    foreign = agents / "expert-engineering-backend-architect.md"
    foreign.write_text("---\nname: my-own-file\n---\n手写内容\n", encoding="utf-8")
    proc = run_node([
        "install", "--domains", "backend-architecture",
        "--experts", "expert-engineering-backend-architect",
        "--out", str(agents), "--force",
    ])
    assert proc.returncode == 0, proc.stderr
    content = foreign.read_text(encoding="utf-8")
    assert "name: expert-engineering-backend-architect" in content
    assert "【专家：后端架构师】" in content
    registry = json.loads((agents / ".zes-registry.json").read_text(encoding="utf-8"))
    assert [a["id"] for a in registry["agents"]] == ["expert-engineering-backend-architect"]


@requires_node
def test_uninstall_without_args_non_tty_errors(tmp_path):
    """非交互环境不默认全卸：无参数 uninstall 必须报错退出。"""
    project, agents = make_project(tmp_path)
    assert run_node([
        "install", "--domains", "backend-architecture",
        "--experts", "expert-engineering-backend-architect", "--out", str(agents),
    ]).returncode == 0
    proc = run_node(["uninstall", "--out", str(agents)])
    assert proc.returncode == 1
    assert "--all" in proc.stdout
    # 未删除任何文件
    assert (agents / "expert-engineering-backend-architect.md").exists()


@requires_node
def test_uninstall_all_flag(tmp_path):
    project, agents = make_project(tmp_path)
    _install_two_experts(agents)
    proc = run_node(["uninstall", "--all", "--out", str(agents)])
    assert proc.returncode == 0, proc.stderr
    assert list(agents.glob("expert-*.md")) == []
    assert not (agents / ".zes-registry.json").exists()


# --- 生成器 ---------------------------------------------------------------


def _install_two_experts(agents):
    assert run_node([
        "install", "--domains", "backend-architecture",
        "--experts", "expert-engineering-backend-architect", "--out", str(agents),
    ]).returncode == 0
    assert run_node([
        "install", "--domains", "engineering-quality",
        "--experts", "expert-engineering-code-reviewer", "--out", str(agents),
    ]).returncode == 0


def test_emit_s1_has_literal_agent_type(tmp_path):
    project, agents = make_project(tmp_path)
    if NODE is None:
        pytest.skip("需要 node 安装专家")
    _install_two_experts(agents)
    out = tmp_path / "s1.js"
    proc = run_emit([
        "s1-design", "--task", "实现用户登录接口", "--scale", "medium",
        "--expert", "expert-engineering-backend-architect",
        "--expert", "expert-engineering-code-reviewer",
        "--root", str(project), "--out", str(out),
    ])
    assert proc.returncode == 0, proc.stderr
    script = out.read_text(encoding="utf-8")
    assert "agentType: \"expert-engineering-backend-architect\"" in script
    assert "agentType: \"expert-engineering-code-reviewer\"" in script
    assert "专家：后端架构师" in script
    assert "__" not in script.replace("__proto__", "")


def test_emit_rejects_undeployed_expert(tmp_path):
    project, agents = make_project(tmp_path)
    if NODE is None:
        pytest.skip("需要 node 安装专家")
    _install_two_experts(agents)
    proc = run_emit([
        "s1-design", "--task", "x",
        "--expert", "expert-engineering-minimal-change-engineer",  # 未部署
        "--root", str(project),
    ])
    assert proc.returncode == 1
    assert "尚未部署" in proc.stderr


def test_emit_s5_parses_tasks_and_renders_literals(tmp_path):
    project, agents = make_project(tmp_path)
    if NODE is None:
        pytest.skip("需要 node 安装专家")
    _install_two_experts(agents)
    plan = tmp_path / "docs" / "superpowers" / "plans" / "2026-12-09-login.md"
    plan.parent.mkdir(parents=True)
    plan.write_text(
        "# 计划\n\n### Task 1: 用户模型\n\n### Task 2: 登录接口\n",
        encoding="utf-8",
    )
    out = tmp_path / "s5.js"
    proc = run_emit([
        "s5-implement", "--task", "实现用户登录接口",
        "--implementer", "expert-engineering-backend-architect",
        "--reviewer", "expert-engineering-code-reviewer",
        "--plan", str(plan), "--root", str(project), "--out", str(out),
    ])
    assert proc.returncode == 0, proc.stderr
    script = out.read_text(encoding="utf-8")
    assert '"n": 1' in script and '"n": 2' in script
    assert "task-1-brief.md" in script and "task-2-brief.md" in script
    assert "for (const t of TASKS)" in script  # 串行循环，不得用 pipeline
    assert script.count("agentType:") == 2


def test_emit_s5_rejects_same_reviewer(tmp_path):
    project, agents = make_project(tmp_path)
    if NODE is None:
        pytest.skip("需要 node 安装专家")
    _install_two_experts(agents)
    plan = tmp_path / "plan.md"
    plan.write_text("### Task 1: x\n", encoding="utf-8")
    proc = run_emit([
        "s5-implement", "--task", "x",
        "--implementer", "expert-engineering-backend-architect",
        "--reviewer", "expert-engineering-backend-architect",
        "--plan", str(plan), "--root", str(project),
    ])
    assert proc.returncode == 2
    assert "同一专家" in proc.stderr


def test_emit_bug_covers_all_angles_with_one_expert(tmp_path):
    project, agents = make_project(tmp_path)
    if NODE is None:
        pytest.skip("需要 node 安装专家")
    _install_two_experts(agents)
    out = tmp_path / "bug.js"
    proc = run_emit([
        "bug-investigate", "--task", "修复登录 500",
        "--expert", "expert-engineering-backend-architect",
        "--root", str(project), "--out", str(out),
    ])
    assert proc.returncode == 0, proc.stderr
    script = out.read_text(encoding="utf-8")
    # 一个专家也要覆盖 4 个默认视角
    assert script.count("agentType:") == 4
    assert "调用链回溯" in script


# --- P1：S2 规格 / S8 归档 -------------------------------------------------


def test_emit_s2_with_reviewer(tmp_path):
    project, agents = make_project(tmp_path)
    if NODE is None:
        pytest.skip("需要 node 安装专家")
    _install_two_experts(agents)
    out = tmp_path / "s2.js"
    proc = run_emit([
        "s2-spec", "--task", "实现用户登录接口", "--change", "add-login",
        "--author", "expert-engineering-backend-architect",
        "--reviewer", "expert-engineering-code-reviewer",
        "--root", str(project), "--out", str(out),
    ])
    assert proc.returncode == 0, proc.stderr
    script = out.read_text(encoding="utf-8")
    assert script.count("agentType:") == 2
    assert "S2 规格审查" in script
    # 阶段契约必须内嵌，不能靠专家自己找文件
    assert "OpenSpec 规格规划" in script
    assert "openspec/changes" in script


def test_emit_s2_without_reviewer(tmp_path):
    project, agents = make_project(tmp_path)
    if NODE is None:
        pytest.skip("需要 node 安装专家")
    _install_two_experts(agents)
    out = tmp_path / "s2-norev.js"
    proc = run_emit([
        "s2-spec", "--task", "x", "--change", "add-login",
        "--author", "expert-engineering-backend-architect",
        "--root", str(project), "--out", str(out),
    ])
    assert proc.returncode == 0, proc.stderr
    script = out.read_text(encoding="utf-8")
    assert script.count("agentType:") == 1
    assert "review: null" in script


def test_emit_s2_rejects_same_author_reviewer(tmp_path):
    project, agents = make_project(tmp_path)
    if NODE is None:
        pytest.skip("需要 node 安装专家")
    _install_two_experts(agents)
    proc = run_emit([
        "s2-spec", "--task", "x", "--change", "add-login",
        "--author", "expert-engineering-backend-architect",
        "--reviewer", "expert-engineering-backend-architect",
        "--root", str(project),
    ])
    assert proc.returncode == 2
    assert "同一专家" in proc.stderr


def test_emit_s8_archive_review(tmp_path):
    project, agents = make_project(tmp_path)
    if NODE is None:
        pytest.skip("需要 node 安装专家")
    _install_two_experts(agents)
    out = tmp_path / "s8.js"
    proc = run_emit([
        "s8-archive", "--task", "实现用户登录接口", "--change", "add-login",
        "--expert", "expert-engineering-code-reviewer",
        "--root", str(project), "--out", str(out),
    ])
    assert proc.returncode == 0, proc.stderr
    script = out.read_text(encoding="utf-8")
    assert script.count("agentType:") == 1
    # S8 阶段契约内嵌：七条件 / PARKED / 日期不叠
    assert "归档七条件" in script
    assert "PARKED" in script
    assert "不得为了清理目录而提前归档" in script


def test_emit_s8_requires_exactly_one_expert(tmp_path):
    project, agents = make_project(tmp_path)
    if NODE is None:
        pytest.skip("需要 node 安装专家")
    _install_two_experts(agents)
    proc = run_emit([
        "s8-archive", "--task", "x", "--change", "add-login",
        "--expert", "expert-engineering-backend-architect",
        "--expert", "expert-engineering-code-reviewer",
        "--root", str(project),
    ])
    assert proc.returncode == 2
    assert "仅需要一位" in proc.stderr


def test_all_stage_templates_present():
    """九阶段 + Bug 支路：8 个模板文件齐全（S3/S4/S7 由主控单专家执行，无模板）。"""
    names = sorted(p.name for p in (ROOT / "templates" / "workflows").glob("*.js.tmpl"))
    assert names == [
        "bug-evidence.js.tmpl",
        "bug-investigate.js.tmpl",
        "bug-solutions.js.tmpl",
        "s1-design.js.tmpl",
        "s2-spec.js.tmpl",
        "s5-implement.js.tmpl",
        "s6-review.js.tmpl",
        "s8-archive.js.tmpl",
    ]


# --- P2：Bug 方案会诊 / 证据核对 ------------------------------------------


def test_emit_bug_solutions_requires_two_experts(tmp_path):
    project, agents = make_project(tmp_path)
    if NODE is None:
        pytest.skip("需要 node 安装专家")
    _install_two_experts(agents)
    proc = run_emit([
        "bug-solutions", "--task", "修复登录 500",
        "--expert", "expert-engineering-backend-architect",
        "--root", str(project),
    ])
    assert proc.returncode == 2
    assert "至少需要两位" in proc.stderr


def test_emit_bug_solutions_embeds_debug_skill_and_findings(tmp_path):
    project, agents = make_project(tmp_path)
    if NODE is None:
        pytest.skip("需要 node 安装专家")
    _install_two_experts(agents)
    out = tmp_path / "sol.js"
    proc = run_emit([
        "bug-solutions", "--task", "修复登录 500",
        "--expert", "expert-engineering-backend-architect",
        "--expert", "expert-engineering-code-reviewer",
        "--findings", "根因：token 空字符串触发 NPE",
        "--root", str(project), "--out", str(out),
    ])
    assert proc.returncode == 0, proc.stderr
    script = out.read_text(encoding="utf-8")
    assert script.count("agentType:") == 2
    # 系统化调试技能全文内嵌（方法契约单一源）
    assert "Systematic Debugging" in script
    assert "The Iron Law" in script
    # findings 注入到 prompt
    assert "token 空字符串触发 NPE" in script
    # 双确认留在 Workflow 外
    assert "双确认" in script
    assert "Workflow 外" in script


def test_emit_bug_evidence_embeds_tokens_from_workflow_check(tmp_path):
    project, agents = make_project(tmp_path)
    if NODE is None:
        pytest.skip("需要 node 安装专家")
    _install_two_experts(agents)
    plan = tmp_path / "plan.md"
    plan.write_text("## Bug Investigation\n\n### 入口分诊\n- 类型：代码逻辑\n",
                    encoding="utf-8")
    out = tmp_path / "ev.js"
    proc = run_emit([
        "bug-evidence", "--task", "修复登录 500",
        "--expert", "expert-engineering-code-reviewer",
        "--plan", str(plan), "--root", str(project), "--out", str(out),
    ])
    assert proc.returncode == 0, proc.stderr
    script = out.read_text(encoding="utf-8")
    assert script.count("agentType:") == 1
    # 9 个证据位必须与 workflow_check.py 的常量同源
    sys.path.insert(0, str(ROOT / "scripts"))
    from workflow_check import BUG_EVIDENCE_TOKENS
    for token in BUG_EVIDENCE_TOKENS:
        assert token in script
    # 机械核对命令带工具仓库路径
    assert "workflow_check.py --scale bug" in script
    assert str(ROOT.as_posix()) in script


def test_emit_bug_evidence_requires_plan(tmp_path):
    project, agents = make_project(tmp_path)
    if NODE is None:
        pytest.skip("需要 node 安装专家")
    _install_two_experts(agents)
    proc = run_emit([
        "bug-evidence", "--task", "x",
        "--expert", "expert-engineering-code-reviewer",
        "--root", str(project),
    ])
    assert proc.returncode == 2
    assert "--plan" in proc.stderr



# --- 一致性 ---------------------------------------------------------------


def test_all_registry_ids_exist_in_experts_json():
    """manifest 形态与 experts.json 的 id 契约：id 必须 ASCII 小写连字符。"""
    import re
    data = json.loads((ROOT / "config" / "experts.json").read_text(encoding="utf-8"))
    experts = data if isinstance(data, list) else data.get("experts", [])
    bad = [e["id"] for e in experts if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", e.get("id") or "")]
    assert bad == []


# --- 路由侧接线 -----------------------------------------------------------


def _import_core():
    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import zcode_expert_system as zes  # noqa: WPS433
    return zes


def test_installed_domains_prefers_claude_registry(tmp_path, monkeypatch):
    """存在项目级部署注册表时，路由的已装领域以它为准。"""
    zes = _import_core()
    registry = tmp_path / ".claude" / "agents" / ".zes-registry.json"
    registry.parent.mkdir(parents=True)
    registry.write_text(json.dumps({
        "version": 1,
        "agents": [
            {"id": "expert-engineering-backend-architect",
             "category": "backend-architecture"},
            {"id": "expert-engineering-code-reviewer",
             "category": "engineering-quality"},
        ],
    }), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ZES_CLAUDE_AGENTS_REGISTRY", raising=False)
    assert zes._installed_domains() == {"backend-architecture", "engineering-quality"}


def test_installed_domains_empty_registry_blocks_all(tmp_path, monkeypatch):
    """注册表存在但一个专家都没有：已装领域为空集（阻断），而不是回退全量。"""
    zes = _import_core()
    registry = tmp_path / ".claude" / "agents" / ".zes-registry.json"
    registry.parent.mkdir(parents=True)
    registry.write_text(json.dumps({"version": 1, "agents": []}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ZES_CLAUDE_AGENTS_REGISTRY", raising=False)
    assert zes._installed_domains() == set()


def test_installed_domains_env_empty_disables_claude_branch(tmp_path, monkeypatch):
    """空串环境变量显式禁用 Claude 分支：回落到 ZCode 语义（本测试 HOME 已隔离→全量）。"""
    zes = _import_core()
    registry = tmp_path / ".claude" / "agents" / ".zes-registry.json"
    registry.parent.mkdir(parents=True)
    registry.write_text(json.dumps({"version": 1, "agents": []}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZES_CLAUDE_AGENTS_REGISTRY", "")
    assert zes._installed_domains() == set(zes.CATEGORIES)


def test_dispatch_plan_marks_workflow_applicable_with_claude_registry(tmp_path, monkeypatch):
    """端到端：装了 backend-architecture 的项目，plan 的 workflow_applicable=True。"""
    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    if str(ROOT / "scripts") not in sys.path:
        sys.path.insert(0, str(ROOT / "scripts"))
    import zcode_dev_workflow as zdw  # noqa: WPS433

    registry = tmp_path / ".claude" / "agents" / ".zes-registry.json"
    registry.parent.mkdir(parents=True)
    registry.write_text(json.dumps({
        "version": 1,
        "agents": [{"id": "expert-engineering-backend-architect",
                    "category": "backend-architecture"}],
    }), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ZES_CLAUDE_AGENTS_REGISTRY", raising=False)
    plan = zdw.build_dispatch_plan("实现用户登录接口", files=3, root=str(tmp_path))
    assert plan["workflow_applicable"] is True
    assert plan["domain"]["category"] == "backend-architecture"


# --- X4/X5：低置信闸门收紧（2026-12-10 验收修复） --------------------------


def test_desc_only_expert_hit_is_low_confidence():
    """X5：top1 专家仅靠单词面命中（name_hits=0、desc_hits<=1）→ 低置信。

    实测「实现用户登录接口」的 top1 是飞书集成开发工程师
    （desc 只命中「登录」，name_hits=0，conf=0.5 恰好绕过阈值）。
    """
    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import zcode_dev_workflow as zdw  # noqa: WPS433

    domain = {
        "confidence": 0.5,
        "confidence_detail": {"weak_single": False},
        "semantic_selection_required": True,
        "top_candidates": [{
            "name": "飞书集成开发工程师",
            "score_detail": {"name_hits": 0, "desc_hits": 1, "prompt_hits": 2},
        }],
    }
    assert zdw._domain_low_confidence(domain) is True


def test_expert_with_name_hit_is_not_auto_blocked():
    """对照：name_hits>=1 的正常匹配不被单词面判据误伤。"""
    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import zcode_dev_workflow as zdw  # noqa: WPS433

    domain = {
        "confidence": 0.9,
        "confidence_detail": {"weak_single": False},
        "semantic_selection_required": True,
        "top_candidates": [{
            "name": "游戏设计师",
            "score_detail": {"name_hits": 2, "desc_hits": 0, "prompt_hits": 0},
        }],
    }
    assert zdw._domain_low_confidence(domain) is False


def test_installed_fallback_is_low_confidence():
    """X4：未装领域回退重算（fallback_from）一律低置信，即使 conf 很高。"""
    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import zcode_expert_system as zes  # noqa: WPS433

    assert zes.is_low_confidence(0.8, {"fallback_from": "legal-compliance"}) is True
    assert zes.is_low_confidence(0.8, {"weak_single": False}) is False


def test_login_task_plan_is_blocked(tmp_path, monkeypatch):
    """端到端：登录任务的词元误配（飞书集成）必须阻断，不产 implementer 派发。"""
    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    if str(ROOT / "scripts") not in sys.path:
        sys.path.insert(0, str(ROOT / "scripts"))
    import zcode_dev_workflow as zdw  # noqa: WPS433

    monkeypatch.chdir(tmp_path)
    plan = zdw.build_dispatch_plan("实现用户登录接口", files=3, root=str(tmp_path))
    assert plan.get("blocking"), plan
    roles = [d.get("role") for d in plan["dispatches"]]
    assert "implementer" not in roles, plan["dispatches"]
    assert "reviewer" not in roles, plan["dispatches"]
    # 阻断文案必须给出判据来源，而不是自相矛盾的「0.500 < 0.5」
    assert "判据" in plan["blocking"]

