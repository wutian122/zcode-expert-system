"""Task 1 TDD tests for scripts/openspec_engine.py.

TDD 铁律：先写失败测试（RED），再实现（GREEN），最后重构。
测试通过 subprocess 调用 python scripts/openspec_engine.py，使用 tmp_path 临时目录。
"""

import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

ENGINE = Path(__file__).resolve().parent.parent / "scripts" / "openspec_engine.py"


def run(*args, root=None):
    """在给定根目录下运行 engine，返回 CompletedProcess。

    --root 必须放在子命令之前（argparse 全局选项位置）。

    安全说明：cmd 为参数列表形式，所有元素均来自测试代码硬编码字符串
    或 pytest tmp_path 生成的绝对路径，不含外部用户输入；subprocess.run
    使用 shell=False（默认），不会经过 shell 解释，不存在命令注入风险。
    """
    cmd = [sys.executable, str(ENGINE)]
    if root is not None:
        cmd += ["--root", str(root)]
    cmd += list(args)
    return subprocess.run(cmd, capture_output=True, text=True, shell=False,
                          cwd=str(root) if root else None,
                          encoding='utf-8', errors='replace')


def test_new_change_创建目录和元数据(tmp_path):
    r = run("new-change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    assert cdir.is_dir(), f"change dir not created: {cdir}"
    meta = cdir / ".openspec.yaml"
    assert meta.is_file(), f"metadata not created: {meta}"
    content = meta.read_text(encoding="utf-8")
    assert "schema: spec-driven" in content
    assert "name: my-change" in content
    assert "status: pending" in content
    assert "created:" in content
    assert (cdir / "specs").is_dir(), "specs subdir not created"


def test_new_change_已存在报错(tmp_path):
    run("new-change", "my-change", root=tmp_path)
    r = run("new-change", "my-change", root=tmp_path)
    assert r.returncode != 0, "duplicate new-change should exit non-zero"


def test_status_读取完成度(tmp_path):
    run("new-change", "my-change", root=tmp_path)
    r = run("status", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["change"] == "my-change"
    assert "products" in data
    products = data["products"]
    for key in ("proposal", "design", "tasks", "specs"):
        assert key in products, f"missing product: {key}"
        assert products[key] == "pending", f"{key} should be pending, got {products[key]}"


def test_status_不存在报错(tmp_path):
    r = run("status", "--change", "no-such-change", root=tmp_path)
    assert r.returncode != 0, "status for missing change should exit non-zero"


def test_instructions_读取模板(tmp_path):
    run("new-change", "my-change", root=tmp_path)
    # 先手动创建一个产物文件（模拟产物已就绪）
    prod = tmp_path / "openspec" / "changes" / "my-change" / "proposal.md"
    prod.write_text("# proposal\n", encoding="utf-8")
    r = run("instructions", "proposal", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert "template" in data
    assert "resolvedOutputPath" in data
    assert "required" in data
    assert "my-change" in data["resolvedOutputPath"]
    assert "proposal" in data["resolvedOutputPath"]
    assert data["exists"] is True


# ---------- Task 2: validate --change ----------

def test_validate_四件产物完整(tmp_path):
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    # 手动创建四件产物（proposal/design/tasks/specs）
    (cdir / "proposal.md").write_text("# proposal\n", encoding="utf-8")
    (cdir / "design.md").write_text("# design\n", encoding="utf-8")
    (cdir / "tasks.md").write_text("# tasks\n", encoding="utf-8")
    spec_dir = cdir / "specs" / "auth"
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_text("## Purpose\n认证能力\n", encoding="utf-8")
    r = run("validate", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["change"] == "my-change"
    assert data["valid"] is True
    assert data["missing"] == []


def test_validate_缺失产物(tmp_path):
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    # 只创建 design、tasks、specs，缺 proposal.md
    (cdir / "design.md").write_text("# design\n", encoding="utf-8")
    (cdir / "tasks.md").write_text("# tasks\n", encoding="utf-8")
    spec_dir = cdir / "specs" / "auth"
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_text("## Purpose\n认证能力\n", encoding="utf-8")
    r = run("validate", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["change"] == "my-change"
    assert data["valid"] is False
    assert "proposal.md" in data["missing"]


def test_validate_变更不存在报错(tmp_path):
    r = run("validate", "--change", "no-such-change", root=tmp_path)
    assert r.returncode != 0, "validate for missing change should exit non-zero"


# ---------- Task 2: sync-specs --change ----------

def _write_spec(tmp_path, capability, content):
    spec_dir = tmp_path / "openspec" / "specs" / capability
    spec_dir.mkdir(parents=True, exist_ok=True)
    (spec_dir / "spec.md").write_text(content, encoding="utf-8")
    return spec_dir / "spec.md"


def test_sync_specs_合并(tmp_path):
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    # 主 spec 已存在
    main_spec = _write_spec(tmp_path, "auth",
        "## Purpose\n认证主规格\n\n## Requirements\n登录场景\n")
    # change 下的 specs 产物（delta 来源）
    spec_dir = cdir / "specs" / "auth"
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_text("## Purpose\n认证主规格\n\n## Requirements\n登录场景\n- 新增字段\n", encoding="utf-8")
    r = run("sync-specs", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert "change" in data
    assert data["count"] == 1
    assert data["capabilities"][0]["capability"] == "auth"
    merged = main_spec.read_text(encoding="utf-8")
    assert "登录场景" in merged
    assert "新增字段" in merged


def test_sync_specs_多capability全部同步(tmp_path):
    """P1-9：change 下 specs/ 有多个 <cap>/spec.md 时，全部同步。

    旧实现 _find_change_spec 只返回 sorted 后第一个，cmd_sync_specs_change
    只同步一个 capability，导致 S8 遍历全部 capability 时失败。
    """
    run("new-change", "multi-cap", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "multi-cap"
    for cap, body in (
        ("auth", "## Purpose\n认证能力\n\n## Requirements\n登录\n- 双因子\n"),
        ("billing", "## Purpose\n账单能力\n\n## Requirements\n出账\n- 发票\n"),
    ):
        d = cdir / "specs" / cap
        d.mkdir(parents=True)
        (d / "spec.md").write_text(body, encoding="utf-8")

    r = run("sync-specs", "--change", "multi-cap", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["change"] == "multi-cap"
    assert data["count"] == 2, f"应同步 2 个 capability：{data}"
    caps = {c["capability"] for c in data["capabilities"]}
    assert caps == {"auth", "billing"}, f"capabilities 应含两个能力：{caps}"
    # 两个主 spec 都必须生成且内容正确
    auth = (tmp_path / "openspec" / "specs" / "auth" / "spec.md").read_text(
        encoding="utf-8")
    billing = (tmp_path / "openspec" / "specs" / "billing" / "spec.md").read_text(
        encoding="utf-8")
    assert "双因子" in auth, f"auth 主 spec 未同步：{auth}"
    assert "发票" in billing, f"billing 主 spec 未同步：{billing}"


def test_sync_specs_单capability向后兼容(tmp_path):
    """P1-9：单 capability change 仍正常，输出 count==1、capabilities 长度 1。"""
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    _write_spec(tmp_path, "auth",
        "## Purpose\n认证主规格\n\n## Requirements\n登录场景\n")
    d = cdir / "specs" / "auth"
    d.mkdir(parents=True)
    (d / "spec.md").write_text(
        "## Purpose\n认证主规格\n\n## Requirements\n登录场景\n- 新增字段\n",
        encoding="utf-8")

    r = run("sync-specs", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["change"] == "my-change"
    assert data["count"] == 1
    assert len(data["capabilities"]) == 1
    assert data["capabilities"][0]["capability"] == "auth"


def test_sync_specs_缺少delta报错(tmp_path):
    run("new-change", "my-change", root=tmp_path)
    # 不创建 specs 产物，直接 sync 应报错非零
    r = run("sync-specs", "--change", "my-change", root=tmp_path)
    assert r.returncode != 0, "sync with missing specs product should exit non-zero"


def test_sync_specs_ADDED段落合并(tmp_path):
    """P2-1：delta 含 ## ADDED 段落时，合并进主 spec（追加到同名段）。

    锁定 _merge_delta_into_main 对 ADDED 段落的处理（openspec_engine.py:264-266）。
    """
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    _write_spec(tmp_path, "auth",
        "## Purpose\n认证主规格\n\n## Requirements\n登录场景\n")
    spec_dir = cdir / "specs" / "auth"
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_text(
        "## Purpose\n认证主规格\n\n## ADDED\n新增登录审计\n", encoding="utf-8")
    r = run("sync-specs", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    merged = (tmp_path / "openspec" / "specs" / "auth" / "spec.md").read_text(encoding="utf-8")
    assert "## ADDED" in merged and "新增登录审计" in merged, (
        f"ADDED 段落未合并进主 spec：{merged}"
    )


def test_sync_specs_新能力无Purpose时补TBD并可通过validate(tmp_path):
    """F-3：新能力第一次 sync 必须生成非空 Purpose，validate-specs 立即通过。"""
    run("new-change", "new-cap", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "new-cap"
    spec_dir = cdir / "specs" / "billing"
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_text(
        "## ADDED Requirements\n- 支持账单导出\n", encoding="utf-8")

    r = run("sync-specs", "--change", "new-cap", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["capabilities"][0]["purpose"] == "placeholder"
    assert data["capabilities"][0]["purpose_placeholder"] is True
    merged = (tmp_path / "openspec" / "specs" / "billing" / "spec.md").read_text(
        encoding="utf-8")
    assert "## Purpose" in merged
    assert "TBD" in merged

    v = run("validate-specs", root=tmp_path)
    assert v.returncode == 0, v.stdout + v.stderr
    assert json.loads(v.stdout)["valid"] is True


def test_sync_specs_新能力复制deltaPurpose(tmp_path):
    """F-3：delta 自带 Purpose 时必须原样复制到新主 spec。"""
    run("new-change", "new-cap", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "new-cap"
    spec_dir = cdir / "specs" / "billing"
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_text(
        "## Purpose\n账单与发票能力\n\n## ADDED Requirements\n- 支持账单导出\n",
        encoding="utf-8")

    r = run("sync-specs", "--change", "new-cap", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["capabilities"][0]["purpose"] == "delta"
    merged = (tmp_path / "openspec" / "specs" / "billing" / "spec.md").read_text(
        encoding="utf-8")
    assert "## Purpose\n账单与发票能力" in merged
    assert "TBD" not in merged


def test_sync_specs_REMOVED整块移除(tmp_path):
    """P2-1（老板批准 2026-11-18）：REMOVED 段落按设计文档改为「整块移除」。

    设计依据：stage-S8-sync-archive.md:29/125「REMOVED | 整块移除」；
    归档复验要求「REMOVED 消失」（line 58）。
    旧实现为「记录追加」（把 REMOVED 段落追加进主 spec）——与本期望相反。
    修复前本用例因 REMOVED 条目仍留在主 spec、且 REMOVED 段进入主 spec 而 RED。
    """
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    _write_spec(tmp_path, "auth",
        "## Purpose\n认证主规格\n\n## Requirements\n登录场景\n- 旧 token 会话\n")
    spec_dir = cdir / "specs" / "auth"
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_text(
        "## Purpose\n认证主规格\n\n## REMOVED\n- 旧 token 会话\n", encoding="utf-8")
    r = run("sync-specs", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    merged = (tmp_path / "openspec" / "specs" / "auth" / "spec.md").read_text(encoding="utf-8")
    # REMOVED 条目从主 spec 整块移除
    assert "旧 token 会话" not in merged, (
        f"REMOVED 条目应从主 spec 整块移除，实际仍在：{merged}"
    )
    # REMOVED 段落本身不进入主 spec（归档复验要求 REMOVED 消失）
    assert "## REMOVED" not in merged, (
        f"REMOVED 段落不应进入主 spec：{merged}"
    )
    # 未提及的既有场景保留（MODIFIED 语义）
    assert "登录场景" in merged, f"未提及的既有场景应保留：{merged}"


def test_sync_specs_RENAMED段落记录(tmp_path):
    """P2-1：delta 含 ## RENAMED 段落时，合并保留 FROM/TO 记录。"""
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    _write_spec(tmp_path, "auth",
        "## Purpose\n认证主规格\n\n## Requirements\n登录场景\n")
    spec_dir = cdir / "specs" / "auth"
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_text(
        "## Purpose\n认证主规格\n\n## RENAMED\nFROM: 登录\nTO: 身份认证\n", encoding="utf-8")
    r = run("sync-specs", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    merged = (tmp_path / "openspec" / "specs" / "auth" / "spec.md").read_text(encoding="utf-8")
    assert "## RENAMED" in merged and "FROM: 登录" in merged and "TO: 身份认证" in merged, (
        f"RENAMED 段落未按当前实现记录：{merged}"
    )


def test_sync_specs_dry_run不写主spec(tmp_path):
    """P0-2：--dry-run 时不得写主 spec，也不产生备份。

    旧实现无 --dry-run，任何 sync 都直接覆盖写主 spec，无法回滚。
    本用例在修复前因缺少 --dry-run 参数而报错（argparse 未知参数 rc=2），即 RED。
    """
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    main_spec = _write_spec(tmp_path, "auth",
        "## Purpose\n认证主规格\n\n## Requirements\n登录场景\n")
    before = main_spec.read_text(encoding="utf-8")
    spec_dir = cdir / "specs" / "auth"
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_text("## Purpose\n认证主规格\n\n## Requirements\n- 新增字段\n", encoding="utf-8")

    r = run("sync-specs", "--dry-run", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, f"dry-run sync should exit 0: {r.stderr}"
    # 主 spec 未被改动
    assert main_spec.read_text(encoding="utf-8") == before, (
        "--dry-run 不得写入主 spec"
    )
    # 主 spec 目录无备份文件
    backups = [p for p in main_spec.parent.iterdir()
               if p.name.startswith("spec.md.bak-")]
    assert not backups, f"--dry-run 不得产生备份：{[p.name for p in backups]}"


def test_sync_specs_正常执行创建备份(tmp_path):
    """P0-2：正常 sync 前对主 spec 做 .bak-<ts> 备份。

    旧实现直接覆盖写，无备份；本用例在修复前因无备份而 RED。
    """
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    main_spec = _write_spec(tmp_path, "auth",
        "## Purpose\n认证主规格\n\n## Requirements\n登录场景\n")
    before = main_spec.read_text(encoding="utf-8")
    spec_dir = cdir / "specs" / "auth"
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_text("## Purpose\n认证主规格\n\n## Requirements\n- 新增字段\n", encoding="utf-8")

    r = run("sync-specs", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    # 主 spec 被更新
    merged = main_spec.read_text(encoding="utf-8")
    assert "新增字段" in merged
    # 产生备份，且备份内容等于合并前主 spec
    backups = [p for p in main_spec.parent.iterdir()
               if p.name.startswith("spec.md.bak-")]
    assert len(backups) == 1, (
        f"应产生 1 个主 spec 备份，实际 {len(backups)} 个：{[p.name for p in backups]}"
    )
    assert backups[0].read_text(encoding="utf-8") == before, (
        "备份内容应等于合并前主 spec"
    )


# ---------- Task 2: archive-change ----------

def test_archive_change_归档(tmp_path):
    today = date.today().isoformat()
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    # 满足归档条件：写入 .status.json 标记全部通过
    status = {
        "tasksCompleted": True,
        "specsConsistent": True,
        "testsPassed": True,
        "reviewPassed": True,
        "noBlockers": True,
        "gitStatusOk": True,
        "docsUpdated": True,
    }
    (cdir / ".status.json").write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")
    r = run("archive-change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    archive_dir = tmp_path / "openspec" / "changes" / "archive" / f"{today}-my-change"
    assert archive_dir.is_dir(), f"archive dir not created: {archive_dir}"
    assert not cdir.exists(), f"source change dir should be removed: {cdir}"


def test_archive_change_目标已存在报错(tmp_path):
    today = date.today().isoformat()
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    (cdir / ".status.json").write_text(json.dumps({"tasksCompleted": True}, ensure_ascii=False), encoding="utf-8")
    archive_dir = tmp_path / "openspec" / "changes" / "archive" / f"{today}-my-change"
    archive_dir.mkdir(parents=True, exist_ok=True)
    r = run("archive-change", "my-change", root=tmp_path)
    assert r.returncode != 0, "archive when target exists should exit non-zero"


def test_archive_change_PARKED禁止归档(tmp_path):
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    # 标记 PARKED 任务存在，满足其他条件
    status = {
        "tasksCompleted": True,
        "specsConsistent": True,
        "testsPassed": True,
        "reviewPassed": True,
        "noBlockers": True,
        "gitStatusOk": True,
        "docsUpdated": True,
        "parked": True,
    }
    (cdir / ".status.json").write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")
    r = run("archive-change", "my-change", root=tmp_path)
    assert r.returncode != 0, "archive with PARKED tasks should exit non-zero (W8)"


# ---------- I-05：归档必须校验 tasks.md 实际勾选状态 ----------

_ALL_TRUE_STATUS = {
    "tasksCompleted": True,
    "specsConsistent": True,
    "testsPassed": True,
    "reviewPassed": True,
    "noBlockers": True,
    "gitStatusOk": True,
    "docsUpdated": True,
}


def _setup_archivable_change(tmp_path, name="my-change", tasks_md=None):
    """建一个七标志全 true 的变更，可选写入 tasks.md。"""
    run("new-change", name, root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / name
    (cdir / ".status.json").write_text(
        json.dumps(_ALL_TRUE_STATUS, ensure_ascii=False), encoding="utf-8")
    if tasks_md is not None:
        (cdir / "tasks.md").write_text(tasks_md, encoding="utf-8")
    return cdir


def test_archive_change_tasks未勾选拒绝归档(tmp_path):
    """I-05：tasks.md 存在未勾任务，即使七标志全 true 也必须拒绝归档。"""
    _setup_archivable_change(
        tmp_path, tasks_md="- [ ] 任务一\n- [ ] 任务二\n")
    r = run("archive-change", "my-change", root=tmp_path)
    assert r.returncode != 0, "tasks.md 有未勾任务时不得归档"
    assert "未完成" in r.stderr or "tasks" in r.stderr.lower(), \
        "错误信息应说明未完成的任务"


def test_archive_change_tasks已勾选放行(tmp_path):
    """I-05：tasks.md 全部勾选，七标志全 true，放行归档。"""
    today = date.today().isoformat()
    _setup_archivable_change(
        tmp_path, tasks_md="- [x] 任务一\n- [x] 任务二\n")
    r = run("archive-change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    archive_dir = tmp_path / "openspec" / "changes" / "archive" / f"{today}-my-change"
    assert archive_dir.is_dir(), f"archive dir not created: {archive_dir}"


def test_archive_change_tasks不存在沿用状态放行(tmp_path):
    """I-05：tasks.md 不存在时不校验勾选（无账本可查），沿用 status 标志放行。"""
    today = date.today().isoformat()
    _setup_archivable_change(tmp_path)  # 不写 tasks.md
    r = run("archive-change", "my-change", root=tmp_path)
    assert r.returncode == 0, "无 tasks.md 时不增加校验，应放行"
    archive_dir = tmp_path / "openspec" / "changes" / "archive" / f"{today}-my-change"
    assert archive_dir.is_dir(), f"archive dir not created: {archive_dir}"


def test_archive_change_dry_run不移动(tmp_path):
    """P0-3：--dry-run 时不得移动变更目录，也不产生备份。

    旧实现无 --dry-run，任何 archive 都直接 shutil.move，不可逆。
    本用例在修复前因缺少 --dry-run 参数而报错（argparse 未知参数 rc=2），即 RED。
    """
    today = date.today().isoformat()
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    (cdir / ".status.json").write_text(json.dumps({
        "tasksCompleted": True, "specsConsistent": True, "testsPassed": True,
        "reviewPassed": True, "noBlockers": True, "gitStatusOk": True,
        "docsUpdated": True,
    }, ensure_ascii=False), encoding="utf-8")

    r = run("archive-change", "--dry-run", "my-change", root=tmp_path)
    assert r.returncode == 0, f"dry-run archive should exit 0: {r.stderr}"
    # 源目录未被移动
    assert cdir.is_dir(), "--dry-run 不得移动变更目录"
    # 无归档目录生成
    archive_dir = tmp_path / "openspec" / "changes" / "archive" / f"{today}-my-change"
    assert not archive_dir.exists(), "--dry-run 不得生成归档目录"
    # 无备份残留
    backups = [p for p in (tmp_path / "openspec" / "changes").iterdir()
               if p.name.startswith("my-change.bak-")]
    assert not backups, f"--dry-run 不得产生备份：{[p.name for p in backups]}"


def test_archive_change_dry_run不创建archive根目录(tmp_path):
    """P1-11：--dry-run 是只读预演，不得在判断前创建 archive 根目录。

    旧实现 archive_root.mkdir(...) 在 if args.dry_run 之前执行，
    dry-run 预演也污染工作区（建出空 archive/ 目录）。
    本用例锁定：dry-run 后 archive 根目录不存在；正常归档后才存在。
    """
    _make_archivable_change(tmp_path)
    archive_root = tmp_path / "openspec" / "changes" / "archive"

    r = run("archive-change", "--dry-run", "my-change", root=tmp_path)
    assert r.returncode == 0, f"dry-run archive should exit 0: {r.stderr}"
    assert not archive_root.exists(), (
        "--dry-run 不得创建 archive 根目录（只读预演无副作用）"
    )

    # 正常归档后 archive 根目录才存在
    r2 = run("archive-change", "my-change", root=tmp_path)
    assert r2.returncode == 0, r2.stderr
    assert archive_root.is_dir(), "正常归档后 archive 根目录应存在"


def test_archive_change_归档成功后清理备份(tmp_path):
    """P0-3：正常归档成功后，备份目录被清理（成功才清），不留残留。

    旧实现直接 shutil.move，无备份无残留，此用例在修复前也通过；
    本用例作为回归守卫，锁定「备份存在→归档成功→清理备份」的行为。
    """
    today = date.today().isoformat()
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    (cdir / ".status.json").write_text(json.dumps({
        "tasksCompleted": True, "specsConsistent": True, "testsPassed": True,
        "reviewPassed": True, "noBlockers": True, "gitStatusOk": True,
        "docsUpdated": True,
    }, ensure_ascii=False), encoding="utf-8")

    r = run("archive-change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    archive_dir = tmp_path / "openspec" / "changes" / "archive" / f"{today}-my-change"
    assert archive_dir.is_dir(), "归档目录应存在"
    assert not cdir.exists(), "源目录应被移走"
    # 备份已被清理，无残留
    backups = [p for p in (tmp_path / "openspec" / "changes").iterdir()
               if p.name.startswith("my-change.bak-")]
    assert not backups, f"归档成功后备份应被清理，实际残留：{[p.name for p in backups]}"


@pytest.mark.parametrize("field,label", [
    ("tasksCompleted", "所有必须完成的任务已完成"),
    ("specsConsistent", "规格与实现一致"),
    ("testsPassed", "测试验证通过"),
    ("reviewPassed", "代码审查通过"),
    ("noBlockers", "无未解决阻断问题"),
    ("gitStatusOk", "Git 状态符合要求"),
    ("docsUpdated", "必要文档已更新"),
])
def test_archive_change_七条件逐条不满足报错(tmp_path, field, label):
    """P2-2：archive-change 七条件逐条——任一条件为 false 必须报错。

    旧测试只覆盖全部通过/目标已存在/PARKED，未覆盖逐条条件失效。
    本用例参数化逐条置 false，锁定七条件门禁的每一条。
    """
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    status = {
        "tasksCompleted": True, "specsConsistent": True, "testsPassed": True,
        "reviewPassed": True, "noBlockers": True, "gitStatusOk": True,
        "docsUpdated": True,
    }
    status[field] = False
    (cdir / ".status.json").write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")

    r = run("archive-change", "my-change", root=tmp_path)
    assert r.returncode != 0, (
        f"七条件中 {field}=false 时 archive-change 必须报错，实际 rc=0"
    )
    assert label in r.stderr, (
        f"archive 报错应提示缺失条件 {label}，实际 stderr：{r.stderr}"
    )


# ---------- Task 2: validate-specs ----------

def test_validate_specs_Purpose缺失(tmp_path):
    # spec.md 无 ## Purpose
    spec_path = _write_spec(tmp_path, "auth", "## Requirements\n登录场景\n")
    r = run("validate-specs", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["valid"] is False
    assert any("auth" in issue and "Purpose" in issue for issue in data["issues"])


def test_validate_specs_全部通过(tmp_path):
    spec_path = _write_spec(tmp_path, "auth",
        "## Purpose\n认证主规格\n\n## Requirements\n登录场景\n")
    r = run("validate-specs", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["valid"] is True
    assert data["issues"] == []


def test_validate_specs_退役能力空Requirements(tmp_path):
    """P2-3：已退役能力若 ## Requirements 为空，validate-specs 应判 invalid。

    旧测试只覆盖 ## Purpose 缺失，未覆盖退役能力留空 Requirements 的
    违规形态（openspec_engine.py:396-400）。本用例锁定该规则。
    """
    spec_path = _write_spec(tmp_path, "legacy",
        "## Purpose\n已退役的旧能力\n退役\n\n## Requirements\n")
    r = run("validate-specs", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["valid"] is False, "退役能力 ## Requirements 为空应判 invalid"
    assert any("legacy" in issue and "Requirements" in issue for issue in data["issues"]), (
        f"issues 未指向 legacy 的 Requirements：{data['issues']}"
    )


# ---------- list 子命令 ----------

def test_list_读取_root_无_openspec(tmp_path):
    """无 openspec 目录时，root 应为 tmp_path，openspec 为 false，changes 为空。"""
    r = run("list", "--root", str(tmp_path))
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["root"] == str(tmp_path.resolve())
    assert data["openspec"] is False
    assert data["changes"] == []


def test_list_有_openspec_列出变更(tmp_path):
    run("new-change", "change-a", root=tmp_path)
    run("new-change", "change-b", root=tmp_path)
    r = run("list", "--root", str(tmp_path))
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["root"] == str(tmp_path.resolve())
    assert data["openspec"] is True
    names = sorted(c["name"] for c in data["changes"])
    assert names == ["change-a", "change-b"]
    for c in data["changes"]:
        assert "path" in c
        assert "products" in c


# ---------- round4 遗留缺陷修复：F1 / Q-1 / Q-2 / Q-3 ----------

def test_instructions_产物未创建时返回可写路径(tmp_path):
    """F1：new-change 后产物不存在时，instructions 返回可写路径（exists:false, rc=0），
    不得报 product not found——消除 new-change 与 instructions 的鸡生蛋空档。"""
    run("new-change", "my-change", root=tmp_path)
    # 不创建任何产物文件
    r = run("instructions", "proposal", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["template"] == "proposal"
    assert data["resolvedOutputPath"].endswith("proposal.md")
    assert data["required"] is True
    assert data["exists"] is False


@pytest.mark.parametrize("argv", [
    ["validate", "--change", "archive"],
    ["status", "--change", "archive"],
    ["instructions", "proposal", "--change", "archive"],
    ["sync-specs", "--change", "archive"],
    ["new-change", "archive"],
])
def test_保留名archive被统一拒绝(tmp_path, argv):
    """Q-1：archive 是归档容器保留名，6 个入口（经 change_dir）统一拒绝。"""
    r = run(*argv, root=tmp_path)
    assert r.returncode != 0, f"{argv} 应被拒绝（archive 保留名）"
    assert "archive" in r.stderr.lower()


def _make_archivable_change(tmp_path, name="my-change"):
    """round4 测试共用：建标准可归档 change（七字段全 true 的 .status.json）。"""
    run("new-change", name, root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / name
    status = {
        "tasksCompleted": True,
        "specsConsistent": True,
        "testsPassed": True,
        "reviewPassed": True,
        "noBlockers": True,
        "gitStatusOk": True,
        "docsUpdated": True,
    }
    (cdir / ".status.json").write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")
    return cdir


def test_archive_change_非标准条目拒绝归档(tmp_path):
    """Q-2：变更目录混入非标准条目（如 .mimosa）时拒绝归档——备份在归档
    成功后即删，清理删除会致用户文件永久丢失，故选校验拒绝而非删除。"""
    cdir = _make_archivable_change(tmp_path)
    (cdir / ".mimosa" / "hook-state").mkdir(parents=True)
    r = run("archive-change", "my-change", root=tmp_path)
    assert r.returncode != 0, "混入 .mimosa 应拒绝归档"
    assert ".mimosa" in r.stderr
    # 源目录与归档目录均未动（拒绝发生在移动之前）
    assert cdir.exists()
    today = date.today().isoformat()
    assert not (tmp_path / "openspec" / "changes" / "archive" / f"{today}-my-change").exists()


def test_archive_change_清理杂项后可归档且白名单产物不误伤(tmp_path):
    """Q-2 正向：清掉 .mimosa 后正常归档；artifacts/ 是引擎合法产物（cmd_status
    消费），不得因白名单误伤。"""
    today = date.today().isoformat()
    cdir = _make_archivable_change(tmp_path)
    (cdir / ".mimosa" / "hook-state").mkdir(parents=True)
    r = run("archive-change", "my-change", root=tmp_path)
    assert r.returncode != 0
    import shutil as _shutil
    _shutil.rmtree(cdir / ".mimosa")
    (cdir / "artifacts").mkdir()
    (cdir / "artifacts" / "a.json").write_text("{}", encoding="utf-8")
    r = run("archive-change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "openspec" / "changes" / "archive" / f"{today}-my-change").is_dir()


def test_archive_change_归档后元数据status为archived(tmp_path):
    """Q-3：归档时 .openspec.yaml 的 status 同步更新为 archived。"""
    _make_archivable_change(tmp_path)
    r = run("archive-change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    today = date.today().isoformat()
    meta = tmp_path / "openspec" / "changes" / "archive" / f"{today}-my-change" / ".openspec.yaml"
    assert "status: archived" in meta.read_text(encoding="utf-8")


# ---------- resume.md 修复：instructions apply 可用 ----------

def test_instructions_apply_返回实施上下文(tmp_path):
    """resume.md 引用的 instructions apply 不再是 unknown product id：
    返回实施上下文（tasks.md 路径 + contextFiles + specsDir），产物不存在时
    exists:false 不报错。"""
    run("new-change", "my-change", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "my-change"
    (cdir / "tasks.md").write_text("# tasks\n- [ ] 1. 任务\n", encoding="utf-8")
    r = run("instructions", "apply", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["template"] == "apply"
    assert data["resolvedOutputPath"].endswith("tasks.md")
    assert data["exists"] is True
    assert data["contextFiles"] and data["contextFiles"][0].endswith("tasks.md")
    assert "specsDir" in data


def test_instructions_apply_无tasks不报错(tmp_path):
    """apply 是实施入口而非产物校验：tasks.md 不存在时也返回 rc=0（exists:false）。"""
    run("new-change", "my-change", root=tmp_path)
    r = run("instructions", "apply", "--change", "my-change", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["exists"] is False
    assert data["contextFiles"] == []


# ---------- P1 技术债清偿：change_dir 库模式抛 ValueError ----------

def test_change_dir_库模式archive抛ValueError(tmp_path):
    """P1 方案 A：change_dir 以库模式调用时抛 ValueError（而非 sys.exit 炸宿主进程），
    由 CLI 入口负责转错误码。"""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    try:
        import openspec_engine as _oe
        import importlib
        importlib.reload(_oe)
        with pytest.raises(ValueError, match="archive"):
            _oe.change_dir(tmp_path, "archive")
        # 正常名称仍返回 Path
        p = _oe.change_dir(tmp_path, "normal-change")
        assert p == tmp_path / "openspec" / "changes" / "normal-change"
    finally:
        sys.path.pop(0)


def test_count_task_checkboxes_markdown链接不计入(tmp_path):
    """P1-10：Markdown 普通链接 `- [文档](url)` 不得被当作 checkbox。

    旧实现 `\\[([^\\]]*)\\]` 匹配任意 `[...]`，把多字符 mark `[文档]` 算 todo，
    导致 archive-change 被误阻断。修复后 mark 限单字符或空，与
    workflow_check.count_checkboxes 口径一致。
    """
    oe = _load_engine()
    text = "- [文档](http://x)\n- [x] 真任务\n- [] 空框"
    done, todo = oe.count_task_checkboxes(text)
    assert done == 1, f"done 应为 1，实际 {done}"
    assert todo == 1, f"todo 应为 1（Markdown 链接不计入），实际 {todo}"


# ---------- P0-4：变更名校验（路径穿越） ----------

def _load_engine():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    try:
        import importlib
        import openspec_engine as oe
        importlib.reload(oe)
        return oe
    finally:
        sys.path.pop(0)


@pytest.mark.parametrize("name", [
    "../../evil", "../../../evil", "a/b", "a\\b", ".", "..", "Archive",
])
def test_change_dir_拒绝非法变更名(tmp_path, name):
    """变更名必须是单段 slug：拒绝 . / .. / 路径分隔符 / 保留名。"""
    oe = _load_engine()
    with pytest.raises(ValueError):
        oe.change_dir(tmp_path, name)


def test_change_dir_接受合法变更名(tmp_path):
    """合法 slug 不得被误伤（白名单形态与 workflow_check 一致）。"""
    oe = _load_engine()
    p = oe.change_dir(tmp_path, "my-change")
    assert p == tmp_path / "openspec" / "changes" / "my-change"
    for legal in ("a", "a.b_c-d", "9lives"):
        assert oe.change_dir(tmp_path, legal).name == legal


@pytest.mark.parametrize("name", [
    "archive.", "archive ", "a.", "a ", "con", "prn", "aux", "nul",
    "com1", "lpt9", "CON", "Nul", "con.txt",
])
def test_change_dir_拒绝尾点尾空格与Windows保留名(tmp_path, name):
    """Windows 会吃掉尾点/空格（'archive.' → 'archive' 污染归档容器），
    保留设备名（con/nul/...）无法落盘——必须在入口拒绝。"""
    oe = _load_engine()
    with pytest.raises(ValueError):
        oe.change_dir(tmp_path, name)


def test_new_change_路径穿越被拒绝且不落盘(tmp_path):
    """CLI 入口：../../../evil 不得在 changes/ 之外创建目录。"""
    root = tmp_path / "sandbox"
    root.mkdir()
    r = run("new-change", "../../../evil", root=root)
    assert r.returncode != 0, "路径穿越的变更名必须被拒绝"
    assert not (tmp_path / "evil").exists(), "变更目录逃出了 openspec/changes"


# ---------- vendored openspec 技能（zes-openspec-*） ----------

def test_vendored_openspec_技能存在():
    """B 方案：6 个 openspec 技能已 vendored 为 zes-openspec-*，
    目录与 SKILL.md 齐备且 frontmatter name 已 zes- 化。"""
    root = Path(__file__).resolve().parent.parent / "vendor" / "skills"
    expected = ["zes-openspec-propose", "zes-openspec-update-change",
                "zes-openspec-apply-change", "zes-openspec-sync-specs",
                "zes-openspec-archive-change", "zes-openspec-explore"]
    for name in expected:
        d = root / name
        assert d.is_dir(), f"vendored 技能目录缺失：{name}"
        skill = d / "SKILL.md"
        assert skill.is_file(), f"SKILL.md 缺失：{name}"
        text = skill.read_text(encoding="utf-8")
        assert f"name: {name}" in text, f"{name} frontmatter name 未 zes- 化"


def test_vendored_openspec_无裸CLI命令():
    """vendored 技能的 SKILL.md 不再含裸 `openspec <子命令>`，
    全部改写为内置 openspec_engine.py 调用。只判定代码块内的裸命令，
    散文中的反引号引用（如"match what `openspec archive` does"）不算。"""
    root = Path(__file__).resolve().parent.parent / "vendor" / "skills"
    import re
    bare_cmd_re = re.compile(r'^openspec\s+\w+')
    for d in sorted(root.glob("zes-openspec-*")):
        text = (d / "SKILL.md").read_text(encoding="utf-8")
        assert "openspec_engine.py" in text, f"{d.name} 未适配内置引擎"
        in_fence = False
        for line in text.splitlines():
            s = line.strip()
            # 围栏代码块状态跟踪
            if s.startswith("```"):
                in_fence = not in_fence
                continue
            if not in_fence:
                continue
            # 代码块内：裸命令行（行首 openspec <子命令>）才判定
            s2 = s.lstrip("`>-* ")
            if re.match(r'^openspec\s+\w+', s2) and "[引擎无此命令]" not in s2:
                assert False, f"{d.name} 残留裸 CLI 命令：{s2}"


def test_workflow_json_引用zes_openspec():
    """config/workflow.json 的技能声明已 zes- 化，无旧 openspec-* 悬空引用。"""
    import json, re
    wf = json.loads((Path(__file__).resolve().parent.parent / "config" / "workflow.json").read_text(encoding="utf-8"))
    text = json.dumps(wf, ensure_ascii=False)
    stale = re.findall(r'"(openspec-(?:propose|update-change|apply-change|sync-specs|archive-change))"', text)
    assert not stale, f"workflow.json 残留旧技能声明：{stale}"
    for name in ["zes-openspec-propose", "zes-openspec-update-change",
                 "zes-openspec-apply-change", "zes-openspec-sync-specs",
                 "zes-openspec-archive-change"]:
        assert name in text, f"workflow.json 缺声明：{name}"


# ---------------------------------------------------------------------------
# P0-B（2026-12-08）：七标志必须有写入通道，否则 archive-change 永久死锁
#
# 修前实测：new-change 把四个条件写死 false，引擎无任何命令能置 true，
# 文档也没教手工改 .status.json。按文档流程走，archive-change 永远拒绝归档。
# ---------------------------------------------------------------------------

def _make_ready_change(tmp_path, name="p0b"):
    """建一个四件产物齐备、tasks 全勾的 change，返回其目录。"""
    r = run("new-change", name, root=tmp_path)
    assert r.returncode == 0, r.stderr
    cdir = tmp_path / "openspec" / "changes" / name
    (cdir / "proposal.md").write_text("## Why\nx\n## What Changes\n- y\n", encoding="utf-8")
    (cdir / "design.md").write_text("## Context\nx\n", encoding="utf-8")
    (cdir / "tasks.md").write_text("- [x] t1\n", encoding="utf-8")
    (cdir / "specs").mkdir(exist_ok=True)
    (cdir / "specs" / "spec.md").write_text(
        "## Purpose\np\n\n## Requirements\n- a\n", encoding="utf-8")
    return cdir


def test_p0b_archive_blocked_before_set_status(tmp_path):
    """未声明条件时归档被拒——死锁的起点（修前只能手改元数据绕过）。"""
    cdir = _make_ready_change(tmp_path)
    r = run("archive-change", "p0b", root=tmp_path)
    assert r.returncode != 0, "四条件未声明时应拒绝归档"
    assert "archive conditions not met" in r.stderr, r.stderr
    # 提示必须指向唯一的写入通道，而不是让人手改 JSON
    assert "set-status" in r.stderr, (
        "拒绝归档时应提示 set-status 写入通道；实际：%s" % r.stderr)


def test_p0b_set_status_unlocks_archive(tmp_path):
    """set-status 置齐条件后归档成功（死锁解除的完整闭环）。"""
    cdir = _make_ready_change(tmp_path)
    r = run("set-status", "p0b",
            "--set", "tasksCompleted=true",
            "--set", "specsConsistent=true",
            "--set", "testsPassed=true",
            "--set", "reviewPassed=true", root=tmp_path)
    assert r.returncode == 0, r.stderr
    r = run("archive-change", "p0b", root=tmp_path)
    assert r.returncode == 0, r.stderr
    archive = tmp_path / "openspec" / "changes" / "archive"
    assert any("p0b" in p.name for p in archive.iterdir()), \
        "归档目录未生成：%s" % list(archive.iterdir())


def test_p0b_set_status_rejects_tasks_completed_contradicting_tasks_md(tmp_path):
    """声明 tasksCompleted=true 但 tasks.md 有未勾选项 → 拒绝写入。"""
    cdir = _make_ready_change(tmp_path)
    (cdir / "tasks.md").write_text("- [x] a\n- [ ] b\n", encoding="utf-8")
    r = run("set-status", "p0b", "--set", "tasksCompleted=true", root=tmp_path)
    assert r.returncode != 0, "与 tasks.md 矛盾的声明必须被拒绝"
    assert "与事实不符" in r.stderr, r.stderr
    status = json.loads((cdir / ".status.json").read_text(encoding="utf-8"))
    assert status["tasksCompleted"] is False, "拒绝写入时不得留下半成品"


def test_p0b_set_status_accepts_snake_case_keys(tmp_path):
    """snake_case 键（历史账本写法）也被识别。"""
    cdir = _make_ready_change(tmp_path)
    r = run("set-status", "p0b", "--set", "tests_passed=true", root=tmp_path)
    assert r.returncode == 0, r.stderr
    status = json.loads((cdir / ".status.json").read_text(encoding="utf-8"))
    assert status.get("testsPassed") is True, status


def test_p0b_set_status_clear_removes_key(tmp_path):
    """--clear 把键恢复为「未声明」，而不是写成 false。"""
    cdir = _make_ready_change(tmp_path)
    run("set-status", "p0b", "--set", "testsPassed=true", root=tmp_path)
    r = run("set-status", "p0b", "--clear", "testsPassed", root=tmp_path)
    assert r.returncode == 0, r.stderr
    status = json.loads((cdir / ".status.json").read_text(encoding="utf-8"))
    assert "testsPassed" not in status, status


def test_p0b_set_status_rejects_unknown_key_and_bad_value(tmp_path):
    """未知键与非法值都是参数错误（rc=2），不得静默接受。"""
    _make_ready_change(tmp_path)
    assert run("set-status", "p0b", "--set", "noSuchKey=true",
               root=tmp_path).returncode == 2
    assert run("set-status", "p0b", "--set", "testsPassed=maybe",
               root=tmp_path).returncode == 2
    assert run("set-status", "p0b", root=tmp_path).returncode == 2


def test_p0b_set_status_dry_run_does_not_write(tmp_path):
    """--dry-run 只打印差异，不落盘。"""
    cdir = _make_ready_change(tmp_path)
    before = (cdir / ".status.json").read_text(encoding="utf-8")
    r = run("set-status", "p0b", "--set", "reviewPassed=true",
            "--dry-run", root=tmp_path)
    assert r.returncode == 0, r.stderr
    assert (cdir / ".status.json").read_text(encoding="utf-8") == before


def test_p0b_archive_conditions_single_source():
    """archive-change 与 set-status 必须共用同一张条件表（不得各写一份）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_oe", str(ENGINE))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    camels = [c for c, _s, _l in mod.ARCHIVE_CONDITIONS]
    assert len(camels) == 7, camels
    assert set(camels) == {
        "tasksCompleted", "specsConsistent", "testsPassed", "reviewPassed",
        "noBlockers", "gitStatusOk", "docsUpdated"}, camels


# ---------------------------------------------------------------------------
# P1（2026-12-08）：sync-specs 必须幂等
#
# 修前实测：同一 delta 连续合并三次，`### Requirement: Foo` 出现 3 次、
# RENAMED 记录 3 条。而 references/stage-S8-sync-archive.md 与
# commands/wf/archive.md 都明写「幂等」——文档承诺与实现相反。
# ---------------------------------------------------------------------------

def test_merge_is_idempotent_for_requirement_blocks():
    """同一 delta 重复合并，requirement 块不累积（块级去重）。"""
    from scripts.openspec_engine import _merge_delta_into_main
    main = "## Purpose\np\n\n## Requirements\n- r1\n"
    delta = ("## ADDED Requirements\n\n### Requirement: Foo\n- foo\n\n"
             "### Requirement: Bar\n- bar\n")
    once = _merge_delta_into_main(main, delta, "c")
    twice = _merge_delta_into_main(once, delta, "c")
    thrice = _merge_delta_into_main(twice, delta, "c")
    assert once == twice == thrice, "合并不幂等"
    assert thrice.count("### Requirement: Foo") == 1
    assert thrice.count("### Requirement: Bar") == 1


def test_merge_is_idempotent_for_renamed_and_modified():
    """MODIFIED / RENAMED 重复合并同样不累积。"""
    from scripts.openspec_engine import _merge_delta_into_main
    main = "## Purpose\np\n\n## Requirements\n- r1\n"
    delta = "## MODIFIED Requirements\n### Requirement: M\n- m\n\n## RENAMED\nFROM: A\nTO: B\n"
    once = _merge_delta_into_main(main, delta, "c")
    twice = _merge_delta_into_main(once, delta, "c")
    assert once == twice, "MODIFIED/RENAMED 不幂等"
    assert twice.count("FROM: A") == 1
    assert twice.count("### Requirement: M") == 1


def test_merge_idempotent_preserves_existing_blocks():
    """幂等去重不得误删主 spec 里 delta 未提及的既有块。"""
    from scripts.openspec_engine import _merge_delta_into_main
    main = ("## Purpose\np\n\n## ADDED Requirements\n\n### Requirement: Old\n- old\n")
    delta = "## ADDED Requirements\n\n### Requirement: New\n- new\n"
    merged = _merge_delta_into_main(main, delta, "c")
    assert "### Requirement: Old" in merged, "既有块被误删"
    assert "### Requirement: New" in merged


def test_sync_specs_cli_is_idempotent(tmp_path):
    """端到端：sync-specs 连续执行两次，主 spec 内容不变。"""
    run("new-change", "idem", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "idem"
    _write_spec(tmp_path, "auth", "## Purpose\n认证\n\n## Requirements\n- 登录\n")
    spec_dir = cdir / "specs" / "auth"
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_text(
        "## ADDED Requirements\n\n### Requirement: 审计\n- 记录登录\n", encoding="utf-8")
    assert run("sync-specs", "--change", "idem", root=tmp_path).returncode == 0
    first = (tmp_path / "openspec" / "specs" / "auth" / "spec.md").read_text(encoding="utf-8")
    assert run("sync-specs", "--change", "idem", root=tmp_path).returncode == 0
    second = (tmp_path / "openspec" / "specs" / "auth" / "spec.md").read_text(encoding="utf-8")
    assert first == second, "CLI 层 sync-specs 不幂等"
    assert second.count("### Requirement: 审计") == 1


# ---------------------------------------------------------------------------
# P1（2026-12-08）：instructions 的 --json 兼容与文档承诺字段
#
# 修前实测：`instructions ... --json` 被 argparse 拒绝（rc=2），而
# references/workflow-tree.md:48 正是按 `--json` 调用；apply 也不返回
# 文档承诺的 progress / sourcePath / rules。
# ---------------------------------------------------------------------------

def test_instructions_accepts_json_flag(tmp_path):
    """`--json` 是兼容开关：不得报错（输出本就是 JSON）。"""
    run("new-change", "ins", root=tmp_path)
    r = run("instructions", "proposal", "--change", "ins", "--json", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["template"] == "proposal", data


def test_instructions_apply_exposes_progress_and_source_path(tmp_path):
    """apply 必须返回 progress（按 tasks.md 计数）与 sourcePath。"""
    run("new-change", "ins2", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "ins2"
    (cdir / "tasks.md").write_text("- [x] a\n- [ ] b\n", encoding="utf-8")
    r = run("instructions", "apply", "--change", "ins2", "--json", root=tmp_path)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert data["progress"] == {"done": 1, "todo": 1, "total": 2}, data.get("progress")
    assert data["sourcePath"].endswith("tasks.md"), data.get("sourcePath")


def test_instructions_exposes_rules_snapshot(tmp_path):
    """rules 快照必须来自真实配置（读不出时 available=False，不得假装有）。"""
    run("new-change", "ins3", root=tmp_path)
    r = run("instructions", "specs", "--change", "ins3", root=tmp_path)
    assert r.returncode == 0, r.stderr
    rules = json.loads(r.stdout)["rules"]
    assert rules["available"] is True, rules
    assert len(rules["workflow_domains"]) == 6, rules["workflow_domains"]
    assert len(rules["archive_conditions"]) == 7, rules["archive_conditions"]
    assert rules["plan_sections"], "plan_sections 不应为空（模板有 ## 段）"


# ---------------------------------------------------------------------------
# 幂等修复的**回归钉子**（2026-12-08 复核时发现第一版引入的数据丢失）
# ---------------------------------------------------------------------------

def test_merge_keeps_same_named_scenarios_under_different_requirements():
    """`#### Scenario:` 是块内子标题，不得参与块去重（第一版的回归）。

    修前第一版用 `startswith("###")` 判块边界，把 `#### Scenario: 成功`
    也当成块标题——两个 Requirement 下的同名场景会互相覆盖，首轮就丢。
    """
    from scripts.openspec_engine import _merge_delta_into_main
    delta = ("## ADDED Requirements\n\n### Requirement: A\n- a\n"
             "#### Scenario: 成功\n- s1\n\n### Requirement: B\n- b\n"
             "#### Scenario: 成功\n- s2\n")
    out = _merge_delta_into_main("## Purpose\np\n\n## ADDED Requirements\n", delta, "c")
    assert out.count("#### Scenario: 成功") == 2, out
    assert "- s1" in out and "- s2" in out, out


def test_merge_keeps_delta_preamble_lines():
    """段内第一个 `### ` 之前的说明行不得被丢弃（第一版的回归）。"""
    from scripts.openspec_engine import _merge_delta_into_main
    delta = "## ADDED Requirements\n这段是引导说明\n\n### Requirement: C\n- c\n"
    out = _merge_delta_into_main("## Purpose\np\n", delta, "c")
    assert "这段是引导说明" in out, out


def test_merge_keeps_main_only_lines_in_same_block():
    """同名块合并须保留主 spec 的独有行（stage-S8「保留未提及的既有场景」）。"""
    from scripts.openspec_engine import _merge_delta_into_main
    main = ("## Purpose\np\n\n## ADDED Requirements\n\n### Requirement: X\n"
            "- x\n- 独有细节 A\n- 独有细节 B\n")
    out = _merge_delta_into_main(main, "## ADDED Requirements\n### Requirement: X\n- x\n", "c")
    assert "独有细节 A" in out and "独有细节 B" in out, out


def test_merge_idempotent_when_line_level_section_is_not_last():
    """行级段落不在末位时，重复合并不累积空行（第一版的回归）。"""
    from scripts.openspec_engine import _merge_delta_into_main
    main = ("## Purpose\np\n\n## RENAMED\nFROM: A\nTO: B\n\n## Requirements\n- r\n")
    delta = "## RENAMED\nFROM: A\nTO: B\n"
    a = _merge_delta_into_main(main, delta, "c")
    b = _merge_delta_into_main(a, delta, "c")
    c = _merge_delta_into_main(b, delta, "c")
    assert a == b == c, "长度 %d/%d/%d" % (len(a), len(b), len(c))


# ---------------------------------------------------------------------------
# 计数口径与健壮性（2026-12-08 复核发现：与真相源不一致 + 崩栈）
# ---------------------------------------------------------------------------

def test_count_task_checkboxes_matches_workflow_check():
    """tasks.md 勾选口径必须与 workflow_check 真相源**逐字符一致**。

    修前 `openspec_engine` 的正则与真相源差三处（复核实测）：
      · 缺 BOM 前缀 → 带 BOM 的 tasks.md 首行 `- [ ]` 被吞，归档门禁少算未完成项；
      · 正则里的 d 类是全角感知的 → 全角编号被计入而真相源不计；
      · 缺 `(?![([])` → `- [x](./doc.md)` 这类单字符链接被当成任务行。
    """
    import sys as _sys
    _sys.path.insert(0, str(ENGINE.parent.parent))
    from scripts.workflow_check import count_checkboxes as wc_count
    from scripts.openspec_engine import count_task_checkboxes as oe_count
    cases = [
        "- [x] a\n- [ ] b\n",
        "\ufeff- [ ] x\n- [x] y\n",
        "１. [x] 全角编号\n",
        "- [x](./doc.md)\n",
        "* [x] star\n1. [ ] numbered\n",
        "- [~] 异形\n",
        "",
    ]
    for text in cases:
        oe_done, oe_todo = oe_count(text)
        wc = wc_count(text)
        # 我们的 todo 把 other 也算未完成（更保守），故与 wc.todo + wc.other 比
        assert (oe_done, oe_todo) == (wc["done"], wc["todo"] + wc["other"]), (
            "计数口径与真相源不一致：%r → oe=%s wc=%s"
            % (text, (oe_done, oe_todo), wc))


def test_rules_snapshot_rejects_non_object_config(tmp_path):
    """workflow.json 顶层不是对象时必须 available=False，不得崩栈。"""
    from scripts.openspec_engine import _instructions_rules_snapshot
    bad = tmp_path / "bad.json"
    bad.write_text("[1, 2, 3]", encoding="utf-8")
    out = _instructions_rules_snapshot(str(bad))
    assert out["available"] is False, out
    assert "不是对象" in (out.get("reason") or ""), out


def test_instructions_survives_gbk_tasks_md(tmp_path):
    """GBK 编码的 tasks.md 不得让 instructions apply 崩栈。"""
    run("new-change", "gbk", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "gbk"
    (cdir / "tasks.md").write_bytes("- [x] 中文任务\n".encode("gbk"))
    r = run("instructions", "apply", "--change", "gbk", root=tmp_path)
    assert r.returncode == 0, r.stderr
    assert "Traceback" not in r.stderr, r.stderr


def test_set_status_reports_gbk_tasks_md_without_traceback(tmp_path):
    """set-status 读 GBK tasks.md 必须给可读错误，不得抛 traceback。"""
    run("new-change", "gbk2", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "gbk2"
    (cdir / "tasks.md").write_bytes("- [x] 中文\n".encode("gbk"))
    r = run("set-status", "gbk2", "--set", "tasksCompleted=true", root=tmp_path)
    assert "Traceback" not in (r.stdout + r.stderr), r.stderr
    assert r.returncode != 0, "读不出 tasks.md 时不得声明成功"


# ---------------------------------------------------------------------------
# 对抗验证补充（2026-12-08）：REMOVED 块删除 + 字节保真
# ---------------------------------------------------------------------------

def test_removed_deletes_whole_block_including_scenarios():
    """REMOVED 点名块内某行时，须整块删除（不得遗留孤儿 Scenario）。"""
    from scripts.openspec_engine import _merge_delta_into_main
    main = ("## Purpose\np\n\n## Requirements\n### Requirement: Foo\n"
            "- desc\n#### Scenario: S\n- step\n")
    out = _merge_delta_into_main(main, "## REMOVED\n- desc\n", "c")
    assert "#### Scenario: S" not in out, out
    assert "- step" not in out, out


def test_removed_applies_to_added_and_modified_sections():
    """REMOVED 必须覆盖 ADDED/MODIFIED 段（本引擎把需求写在那里）。"""
    from scripts.openspec_engine import _merge_delta_into_main
    main = ("## Purpose\np\n\n## ADDED Requirements\n\n"
            "### Requirement: Old\n- old\n")
    out = _merge_delta_into_main(
        main, "## REMOVED Requirements\n### Requirement: Old\n", "c")
    assert "### Requirement: Old" not in out, out


def test_sync_specs_preserves_lf(tmp_path):
    """sync 写回必须保持 LF（与 .gitattributes 的 eol=lf 一致）。"""
    run("new-change", "lf2", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "lf2"
    (cdir / "specs" / "auth").mkdir(parents=True)
    (cdir / "specs" / "auth" / "spec.md").write_bytes(b"## ADDED Requirements\n- r\n")
    assert run("sync-specs", "--change", "lf2", root=tmp_path).returncode == 0
    spec_dir = tmp_path / "openspec" / "specs" / "auth"
    first = (spec_dir / "spec.md").read_bytes()
    assert b"\r\n" not in first, "写回把 LF 转成了 CRLF"
    # 幂等的第二次：内容不变 → 不产生新备份，且仍是 LF
    assert run("sync-specs", "--change", "lf2", root=tmp_path).returncode == 0
    assert (spec_dir / "spec.md").read_bytes() == first
    assert b"\r\n" not in (spec_dir / "spec.md").read_bytes()


def test_sync_specs_backup_is_byte_identical(tmp_path):
    """**内容确实变化**时，备份必须与合并前原文逐字节相同（可回滚）。

    修正（2026-12-08）：原测试把这一步放在「第二次 sync」上，而幂等的
    第二次已不再产生备份。改为在**第一次**真正发生合并的 sync 上断言。
    """
    run("new-change", "bk2", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "bk2"
    spec_dir = tmp_path / "openspec" / "specs" / "auth"
    spec_dir.mkdir(parents=True)
    original = b"## Purpose\np\n\n## Requirements\n- old\n"
    (spec_dir / "spec.md").write_bytes(original)
    (cdir / "specs" / "auth").mkdir(parents=True)
    (cdir / "specs" / "auth" / "spec.md").write_bytes(
        b"## ADDED Requirements\n\n### Requirement: New\n- new\n")
    assert run("sync-specs", "--change", "bk2", root=tmp_path).returncode == 0
    baks = sorted(spec_dir.glob("spec.md.bak*"))
    assert len(baks) == 1, "内容变化时应产生且只产生 1 份备份：%s" % [p.name for p in baks]
    raw = baks[0].read_bytes()
    assert b"\r\n" not in raw, "备份被重新序列化成了 CRLF"
    assert raw == original, "备份与合并前原文不逐字节等价"


def test_sync_specs_idempotent_does_not_accumulate_backups(tmp_path):
    """幂等重复 sync 不得堆积 .bak（修前每次新建一份、从不清理）。"""
    run("new-change", "bk3", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "bk3"
    spec_dir = tmp_path / "openspec" / "specs" / "auth"
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_bytes(b"## Purpose\np\n")
    (cdir / "specs" / "auth").mkdir(parents=True)
    (cdir / "specs" / "auth" / "spec.md").write_bytes(
        b"## ADDED Requirements\n\n### Requirement: X\n- x\n")
    for _ in range(4):
        assert run("sync-specs", "--change", "bk3", root=tmp_path).returncode == 0
    baks = list(spec_dir.glob("spec.md.bak*"))
    assert len(baks) <= 1, (
        "重复 sync 堆积了 %d 份备份：%s" % (len(baks), [p.name for p in baks]))


def test_sync_specs_dry_run_exposes_diff_and_is_side_effect_free(tmp_path):
    """`--dry-run` 必须给出将要写入的差异，且零副作用（P1，2026-12-08）。

    修前 dry-run 只给 target 路径，调用方无从预判合并结果；docstring 与
    set-status 的 --dry-run 都写着「只打印将要写入的差异」。
    """
    run("new-change", "dr2", root=tmp_path)
    cdir = tmp_path / "openspec" / "changes" / "dr2"
    spec_dir = tmp_path / "openspec" / "specs" / "auth"
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_bytes(b"## Purpose\np\n\n## Requirements\n- old\n")
    (cdir / "specs" / "auth").mkdir(parents=True)
    (cdir / "specs" / "auth" / "spec.md").write_bytes(
        b"## ADDED Requirements\n\n### Requirement: New\n- new\n")
    before = (spec_dir / "spec.md").read_bytes()

    r = run("sync-specs", "--change", "dr2", "--dry-run", root=tmp_path)
    assert r.returncode == 0, r.stderr
    cap = json.loads(r.stdout)["capabilities"][0]
    assert cap["changed"] is True, cap
    assert "### Requirement: New" in cap["diff"], cap["diff"]
    assert cap["diff"].startswith("--- a/spec.md"), cap["diff"]
    # 零副作用
    assert (spec_dir / "spec.md").read_bytes() == before
    assert not list(spec_dir.glob("spec.md.bak*"))

    # 真跑之后再 dry-run：应报「无变化」
    assert run("sync-specs", "--change", "dr2", root=tmp_path).returncode == 0
    r2 = run("sync-specs", "--change", "dr2", "--dry-run", root=tmp_path)
    cap2 = json.loads(r2.stdout)["capabilities"][0]
    assert cap2["changed"] is False, cap2
    assert cap2["diff"] == "", cap2


def test_added_and_modified_same_requirement_merges_once():
    """同一 delta 里 ADDED 与 MODIFIED 出现同名需求 → 只留一份（隐式 MODIFIED）。

    文档约定「ADDED 已存在 → 视为隐式 MODIFIED」。修前两段各留一份同名块，
    主 spec 出现两条同名需求，归档复验与后续合并都会看到重复。
    """
    from scripts.openspec_engine import _merge_delta_into_main
    delta = ("## ADDED Requirements\n### Requirement: S\n- add\n\n"
             "## MODIFIED Requirements\n### Requirement: S\n- mod\n")
    out = _merge_delta_into_main("## Purpose\np\n", delta, "c")
    assert out.count("### Requirement: S") == 1, out
    assert "- mod" in out, "MODIFIED 的内容应保留"
    # 被清空的 ADDED 段头不应留下
    assert "## ADDED Requirements\n## MODIFIED" not in out, out


def test_added_without_modified_counterpart_is_kept():
    """ADDED 里没有同名 MODIFIED 时，块必须照常保留（不得误删）。"""
    from scripts.openspec_engine import _merge_delta_into_main
    out = _merge_delta_into_main(
        "## Purpose\np\n",
        "## ADDED Requirements\n### Requirement: OnlyAdd\n- a\n", "c")
    assert out.count("### Requirement: OnlyAdd") == 1, out
    assert "## ADDED Requirements" in out, out


def test_added_modified_merge_is_idempotent():
    """同名块合并后的输出，再合并同一 delta 必须不变。"""
    from scripts.openspec_engine import _merge_delta_into_main
    delta = ("## ADDED Requirements\n### Requirement: S\n- add\n\n"
             "## MODIFIED Requirements\n### Requirement: S\n- mod\n")
    once = _merge_delta_into_main("## Purpose\np\n", delta, "c")
    twice = _merge_delta_into_main(once, delta, "c")
    assert once == twice, "同名块合并不幂等"
