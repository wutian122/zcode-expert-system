# -*- coding: utf-8 -*-
"""修复轮 16（v3.2.8 发版前收口）：P2-1 / P2-2 / P2-3 / P2-4 + 卫生项。

**这个文件要抓的破坏**

1. **P2-1**：Qoder 卸载 `[4/4]` 对 `~/.qoder*/skills/<名>` 有 build marker 即整删，
   老板放在技能目录里的笔记、对插件文件的原地修改一并消失。要求与 ZCode 侧
   同一套**内容级**判定（基准 = 该技能对应的安装源复现树：主技能 = 本仓库按
   Qoder 变换复现；vendor 技能 = `vendor/skills/<名>`）；含用户数据 →
   重命名为 `.bak-<ts>` 保留并打印路径与证据，`--purge` 才删。
2. **P2-2**：`inspectUserFiles` 对 live `SKILL.md` 也套 `normalizeSkillMd`，
   老板新加进 frontmatter 的字段被抹平 → 误判「无改动」并清掉备份。
   要求：源侧按规范化生成期望字节，live 侧**只读原始字节**比较。
3. **P2-3**：ZCode 安装 `~/.zcode/commands/**` 直接 `copyFileSync` 覆盖、
   卸载按清单直接删 commands/agents、`writeAgentFile` 无条件清旧 `.bak-*`——
   三处都会静默吃掉用户改动。要求统一「覆盖/删除前内容比对 + 改过则归档到
   `expert-system/backups/<host>-<kind>-<ts>/相对路径`」，未改不产生垃圾。
4. **P2-4**：安装期文案「加 --purge 重装前请自行确认」与实现不符（安装流程
   根本不会用 `--purge` 清备份）。改事实口径。
5. **卫生项**：部署树/参考树不得带上仓库根的 `-X/` 与 `dispatch.json`
   （审计日志不该随整树复制进插件缓存）；卸载时「重命名保留」必须排在
   删除插件缓存等破坏性步骤之前，rename 失败即中止且不得已删缓存。

**安全闸**：HOME / USERPROFILE / QODER_HOME 全部指向 `tmp_path`，用例前后比对
真实宿主目录（`~/.zcode`、`~/.claude`、`~/.qoder*`）的 mtime 与存在性。
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INSTALL = PROJECT_ROOT / "scripts" / "install.js"
QODER_INSTALL = PROJECT_ROOT / "scripts" / "install-qoder.js"
README_CN = PROJECT_ROOT / "README_CN.md"
README = PROJECT_ROOT / "README.md"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="环境无 node，跳过备份/隔离测试")

_REAL_DIRS = (".zcode", ".claude", ".qoder", ".qoder-cn")
_LEAK_VARS = (
    "ZES_GUARD_HOST", "ZES_GUARD_MODE", "ZES_GUARD_LOG_DIR",
    "QODER_HOME", "QODER_PRODUCT_ID", "CLAUDE_PLUGIN_ROOT",
    "CLAUDE_PROJECT_DIR", "ZCODE_PLUGIN_ROOT", "ZCODE_HOME",
    "ZCODE_SESSION_ID", "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION",
    "ZES_GUARD_KEY_FILE",
)

MARKER = "<!-- round16-user-edit -->"


def _stat_dirs(home, names):
    out = {}
    for name in names:
        p = Path(home) / name
        try:
            out[name] = (True, p.stat().st_mtime_ns)
        except OSError:
            out[name] = (False, None)
    return out


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """HOME + QODER_HOME 双闸沙箱；用例结束后断言真实宿主目录未被触碰。"""
    real_home = Path(os.path.expanduser("~")).resolve()
    before = _stat_dirs(real_home, _REAL_DIRS)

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
    qoder = home / ".qoder"
    monkeypatch.setenv("QODER_HOME", str(qoder))

    env = dict(os.environ)
    env["ZES_CLAUDE_INSTALL"] = "legacy"   # 不启动真实 claude CLI
    env["QODER_HOME"] = str(qoder)

    if Path(os.path.expanduser("~")).resolve() != home:
        pytest.skip("无法把 HOME 重定向到沙箱，整批跳过")
    probe = subprocess.run(
        ["node", "-e", "process.stdout.write(require('os').homedir())"],
        env=env, capture_output=True, text=True, timeout=30,
        encoding="utf-8", errors="replace")
    if Path(probe.stdout.strip()).resolve() != home:
        pytest.skip("无法把 node os.homedir() 重定向到沙箱，整批跳过")

    yield env, home, qoder

    after = _stat_dirs(real_home, _REAL_DIRS)
    assert after == before, (
        "用例触碰了真实宿主目录（mtime/存在性变化）：%r → %r" % (before, after))


# ---------------------------------------------------------------------------
# 帮助函数
# ---------------------------------------------------------------------------

def run(script, env, *args, timeout=900):
    return subprocess.run(
        ["node", str(script), *args], cwd=str(PROJECT_ROOT), env=env,
        capture_output=True, text=True, timeout=timeout,
        encoding="utf-8", errors="replace")


def install_zcode(env):
    r = run(INSTALL, env, "--targets", "zcode")
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]
    return r


def uninstall_zcode(env, *extra):
    r = run(INSTALL, env, "--uninstall", "--zcode", *extra)
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]
    return r


def install_qoder(env):
    r = run(QODER_INSTALL, env)
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]
    return r


def uninstall_qoder(env, *extra):
    r = run(QODER_INSTALL, env, "--uninstall", *extra)
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]
    return r


def zcode_skill(home):
    return home / ".zcode" / "skills" / "zcode-expert-system"


def zcode_skill_baks(home):
    base = home / ".zcode" / "skills"
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir()
                  if p.is_dir() and p.name.startswith("zcode-expert-system.bak-"))


def zcode_archives(home, kind):
    base = home / ".zcode" / "expert-system" / "backups"
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir()
                  if p.is_dir() and p.name.startswith("zcode-%s-" % kind))


def qoder_skill(qoder):
    return qoder / "skills" / "zcode-expert-system"


def qoder_skill_baks(qoder):
    base = qoder / "skills"
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir()
                  if p.is_dir() and p.name.startswith("zcode-expert-system.bak-"))


def qoder_archives(qoder, kind):
    base = qoder / "expert-system" / "backups"
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir()
                  if p.is_dir() and p.name.startswith("qoder-%s-" % kind))


def out_of(r):
    return r.stdout + r.stderr


# ---------------------------------------------------------------------------
# P2-1：Qoder 卸载不得整删含用户数据的技能目录
# ---------------------------------------------------------------------------

def test_p21_qoder_uninstall_keeps_user_file(sandbox):
    env, _home, qoder = sandbox
    install_qoder(env)
    live = qoder_skill(qoder)
    note = live / "owner-note.md"
    note.write_text("老板的现场笔记，Qoder 卸载不许毁\n", encoding="utf-8")

    r = uninstall_qoder(env)
    out = out_of(r)

    assert not live.exists(), "含用户文件的 Qoder 技能目录被原样留在原路径"
    baks = qoder_skill_baks(qoder)
    assert len(baks) == 1, "含用户文件的 Qoder 技能目录未被转备份：%s" % baks
    kept = baks[0] / "owner-note.md"
    assert kept.is_file(), "备份里没有 owner-note.md（用户数据丢失）"
    assert kept.read_text(encoding="utf-8") == "老板的现场笔记，Qoder 卸载不许毁\n"
    assert baks[0].name in out, "保留备份未在日志中列出路径：%s" % out[-1500:]


def test_p21_qoder_uninstall_keeps_inplace_edit(sandbox):
    """原地改插件文件（非多余文件）同样算用户数据。"""
    env, _home, qoder = sandbox
    install_qoder(env)
    target = qoder_skill(qoder) / "references" / "stage-S1-design.md"
    assert target.is_file(), "夹具不成立：Qoder 技能目录缺 %s" % target
    target.write_text(target.read_text(encoding="utf-8") + "\n" + MARKER + "\n",
                      encoding="utf-8")

    r = uninstall_qoder(env)
    baks = qoder_skill_baks(qoder)
    assert len(baks) == 1, "Qoder 技能原地修改未被识别（目录被整删）：%s" % baks
    kept = baks[0] / "references" / "stage-S1-design.md"
    assert MARKER in kept.read_text(encoding="utf-8"), "备份里丢了用户的原地修改"
    assert baks[0].name in out_of(r)


def test_p21_qoder_uninstall_keeps_vendor_skill_user_file(sandbox):
    """vendor 技能（基准 = vendor/skills/<名>）同样受保护。"""
    env, _home, qoder = sandbox
    install_qoder(env)
    vendor_dirs = sorted((qoder / "skills").glob("zes-*"))
    assert vendor_dirs, "夹具不成立：未部署任何 vendor 技能"
    victim = vendor_dirs[0]
    (victim / "user-note.md").write_text("vendor 里的用户文件\n", encoding="utf-8")

    r = uninstall_qoder(env)
    baks = sorted((qoder / "skills").glob("%s.bak-*" % victim.name))
    assert len(baks) == 1, "vendor 技能含用户文件却被整删：%s" % [
        p.name for p in (qoder / "skills").iterdir()]
    assert (baks[0] / "user-note.md").is_file()
    assert baks[0].name in out_of(r)
    # 其他未改动的 vendor 技能照删（判定不得过宽）
    assert not (qoder / "skills" / "zcode-expert-system").exists() or \
        qoder_skill_baks(qoder) != []


def test_p21_qoder_purge_deletes_user_data(sandbox):
    env, _home, qoder = sandbox
    install_qoder(env)
    (qoder_skill(qoder) / "owner-note.md").write_text("x\n", encoding="utf-8")

    uninstall_qoder(env, "--purge")

    assert not (qoder / "skills").exists() or not list(
        p for p in (qoder / "skills").iterdir()), "--purge 后技能目录残留"
    assert not (qoder / "expert-system").exists(), "--purge 后 expert-system 残留"


def test_p21_qoder_plain_uninstall_still_deletes_pure_copy(sandbox):
    env, _home, qoder = sandbox
    install_qoder(env)
    r = uninstall_qoder(env)
    assert not qoder_skill(qoder).exists()
    assert qoder_skill_baks(qoder) == [], "纯副本卸载后留下备份：%s" % (
        qoder_skill_baks(qoder),)
    assert "重命名" not in out_of(r), "纯副本走了转备份分支（判定过宽）"


def test_p21_qoder_dry_run_zero_write(sandbox):
    env, _home, qoder = sandbox
    install_qoder(env)
    note = qoder_skill(qoder) / "owner-note.md"
    note.write_text("dry-run 不许动我\n", encoding="utf-8")

    r = uninstall_qoder(env, "--dry-run")
    out = out_of(r)

    assert note.is_file() and note.read_text(encoding="utf-8") == "dry-run 不许动我\n"
    assert qoder_skill_baks(qoder) == [], "dry-run 生成了备份目录（写盘）"
    assert "重命名" in out, "dry-run 未打印将重命名保留的计划：%s" % out[-1200:]


def test_p21_qoder_settings_broken_keeps_user_dir(sandbox):
    """settings 损坏 → 主技能目录保留在原路径（不得因含用户数据被删/挪）。"""
    env, _home, qoder = sandbox
    install_qoder(env)
    note = qoder_skill(qoder) / "owner-note.md"
    note.write_text("settings 坏了也别动我\n", encoding="utf-8")
    (qoder / "settings.json").write_text("{ broken json", encoding="utf-8")

    r = uninstall_qoder(env)
    out = out_of(r)

    assert note.is_file(), "settings 损坏时含用户数据的主技能目录被删"
    assert "保留主技能目录" in out


def test_p21_qoder_uninstall_order_rename_before_deletion(sandbox):
    """卫生项：含用户数据的 rename 保留必须排在删除命令/子代理之前。"""
    env, _home, qoder = sandbox
    install_qoder(env)
    (qoder_skill(qoder) / "owner-note.md").write_text("x\n", encoding="utf-8")

    out = out_of(uninstall_qoder(env, "--dry-run"))
    rename_at = out.find("重命名")
    assert rename_at >= 0, "dry-run 未打印重命名计划：%s" % out[-1200:]
    for later in ("删除 Qoder 命令", "删除 Qoder 子代理"):
        idx = out.find(later)
        assert idx >= 0, out[-1200:]
        assert rename_at < idx, (
            "顺序反了：%s 出现在 rename 之前（rename 应为前置步骤）" % later)


def test_p21_qoder_rename_failure_aborts_before_deletion(sandbox):
    """rename 失败即中止：不得已删命令/子代理/缓存（无回滚漏洞）。"""
    env, _home, qoder = sandbox
    install_qoder(env)
    victim = qoder_skill(qoder) / "owner-note.md"
    victim.write_text("锁住的用户文件\n", encoding="utf-8")
    holder = open(victim, "rb")   # Windows：目录内有打开的句柄 → rename 失败
    try:
        r = run(QODER_INSTALL, env, "--uninstall")   # 预期非零退出，不能走断言 rc=0 的包装
    finally:
        holder.close()

    assert r.returncode != 0, "rename 失败却继续执行（可能已删用户数据）"
    assert victim.is_file(), "rename 失败后用户文件已被破坏"
    assert list((qoder / "commands" / "wf").glob("*.md")), (
        "rename 失败前已删除命令文件（破坏性步骤顺序错误）")


# ---------------------------------------------------------------------------
# P2-2：SKILL.md 比对盲区（源侧规范化、live 侧原始字节）
# ---------------------------------------------------------------------------

def test_p22_live_skillmd_frontmatter_edit_keeps_backup(sandbox):
    env, home, _qoder = sandbox
    install_zcode(env)
    skill_md = zcode_skill(home) / "SKILL.md"
    raw = skill_md.read_bytes()
    assert raw.startswith(b"---\n")
    # 必须用字节写入：文本模式写盘会把 \n 转成 \r\n，行尾差异会掩盖真正的
    # frontmatter 盲区（本轮要抓的是 normalize 抹平字段）。
    skill_md.write_bytes(
        raw.replace(b"---\n", "---\nmetadata: 老板新加的元数据\n".encode("utf-8"), 1))

    r = install_zcode(env)
    baks = zcode_skill_baks(home)
    assert len(baks) == 1, (
        "live SKILL.md 的 frontmatter 修改被 normalize 抹平，备份被清掉：%s" % baks)
    kept = (baks[0] / "SKILL.md").read_text(encoding="utf-8")
    assert "metadata: 老板新加的元数据" in kept, "备份里没有用户加的 frontmatter 字段"
    assert baks[0].name in out_of(r)


def test_p22_plain_skillmd_still_matches(sandbox):
    """反向：纯插件副本的 SKILL.md 仍判「无改动」（口径不得一刀切）。"""
    env, home, _qoder = sandbox
    install_zcode(env)
    install_zcode(env)
    assert zcode_skill_baks(home) == [], (
        "纯副本备份未被自动清理（SKILL.md 期望字节与部署字节不一致）：%s"
        % [p.name for p in zcode_skill_baks(home)])


# ---------------------------------------------------------------------------
# P2-3：commands / agents 覆盖与删除前必须内容比对 + 归档
# ---------------------------------------------------------------------------

def test_p23_reinstall_archives_modified_command(sandbox):
    env, home, _qoder = sandbox
    install_zcode(env)
    cmd = home / ".zcode" / "commands" / "wf" / "plan.md"
    assert cmd.is_file(), "夹具不成立：未部署 wf/plan.md"
    cmd.write_text(cmd.read_text(encoding="utf-8") + "\n" + MARKER + "\n",
                   encoding="utf-8")

    r = install_zcode(env)
    out = out_of(r)

    assert MARKER not in cmd.read_text(encoding="utf-8"), "重装未刷新成插件内容"
    dirs = zcode_archives(home, "commands")
    assert len(dirs) == 1, "被改的命令未归档：%s" % [p.name for p in
                                                (home / ".zcode" / "expert-system" /
                                                 "backups").iterdir()
                                                if (home / ".zcode" / "expert-system" /
                                                    "backups").is_dir()]
    kept = dirs[0] / "wf" / "plan.md"
    assert kept.is_file(), "归档区没有相对路径 wf/plan.md：%s" % list(dirs[0].rglob("*"))
    assert MARKER in kept.read_text(encoding="utf-8")
    assert "备份被改动的" in out and dirs[0].name in out


def test_p23_reinstall_archives_modified_agent(sandbox):
    env, home, _qoder = sandbox
    install_zcode(env)
    agent = home / ".zcode" / "agents" / "expert-customer-service.md"
    assert agent.is_file(), "夹具不成立：未部署 expert-customer-service.md"
    agent.write_text(agent.read_text(encoding="utf-8") + "\n" + MARKER + "\n",
                     encoding="utf-8")

    r = install_zcode(env)
    dirs = zcode_archives(home, "agents")
    assert len(dirs) == 1, "被改的子代理未归档：%s" % dirs
    kept = dirs[0] / "expert-customer-service.md"
    assert kept.is_file()
    assert MARKER in kept.read_text(encoding="utf-8")
    assert dirs[0].name in out_of(r)


def test_p23_unchanged_reinstall_creates_no_archive(sandbox):
    env, home, _qoder = sandbox
    install_zcode(env)
    install_zcode(env)
    assert zcode_archives(home, "commands") == [], "未改文件也产生了命令归档（垃圾）"
    assert zcode_archives(home, "agents") == [], "未改文件也产生了子代理归档（垃圾）"


def test_p23_uninstall_archives_modified_command_and_agent(sandbox):
    env, home, _qoder = sandbox
    install_zcode(env)
    cmd = home / ".zcode" / "commands" / "wf" / "plan.md"
    agent = home / ".zcode" / "agents" / "expert-customer-service.md"
    cmd.write_text(cmd.read_text(encoding="utf-8") + "\n" + MARKER + "cmd\n",
                   encoding="utf-8")
    agent.write_text(agent.read_text(encoding="utf-8") + "\n" + MARKER + "agent\n",
                     encoding="utf-8")

    r = uninstall_zcode(env)
    out = out_of(r)

    assert not cmd.exists() and not agent.exists(), "卸载后清单文件仍在原路径"
    cmds = zcode_archives(home, "commands")
    agents = zcode_archives(home, "agents")
    assert len(cmds) == 1 and len(agents) == 1, (cmds, agents)
    assert MARKER + "cmd" in (cmds[0] / "wf" / "plan.md").read_text(encoding="utf-8")
    assert MARKER + "agent" in (agents[0] / "expert-customer-service.md").read_text(
        encoding="utf-8")
    assert cmds[0].name in out and agents[0].name in out


def test_p23_uninstall_purge_removes_archive_area(sandbox):
    env, home, _qoder = sandbox
    install_zcode(env)
    agent = home / ".zcode" / "agents" / "expert-customer-service.md"
    agent.write_text(agent.read_text(encoding="utf-8") + MARKER, encoding="utf-8")

    uninstall_zcode(env, "--purge")

    backups = home / ".zcode" / "expert-system" / "backups"
    assert not backups.exists(), "--purge 后备份区残留：%s" % (
        list(backups.rglob("*")) if backups.exists() else [])


def test_p23_legacy_sidecar_cleanup_is_content_level(sandbox):
    """P3-2 旧实现无条件删 `.bak-*`：含用户改动的必须留下。"""
    env, home, _qoder = sandbox
    install_zcode(env)
    agents_dir = home / ".zcode" / "agents"
    pure = agents_dir / "manager-frontend-client.md"
    assert pure.is_file(), "夹具不成立：未部署 manager-frontend-client.md"

    user_bak = agents_dir / "expert-customer-service.md.bak-1000"
    user_bak.write_text("USER EDITED AGENT\n", encoding="utf-8")
    pure_bak = agents_dir / "manager-frontend-client.md.bak-1001"
    pure_bak.write_bytes(pure.read_bytes())     # 与插件期望内容一致 = 纯副本

    victim = agents_dir / "expert-customer-service.md"
    victim.write_text(victim.read_text(encoding="utf-8") + "\n" + MARKER + "\n",
                      encoding="utf-8")
    install_zcode(env)

    assert user_bak.is_file(), "含用户改动的旧 .bak-* 被无条件清理"
    assert user_bak.read_text(encoding="utf-8") == "USER EDITED AGENT\n"
    assert not pure_bak.exists(), "纯插件副本的旧 .bak-* 未被清理（垃圾堆积）"


def test_p23_qoder_uninstall_archives_modified_command_and_agent(sandbox):
    env, _home, qoder = sandbox
    install_qoder(env)
    cmd = qoder / "commands" / "wf" / "plan.md"
    agent = qoder / "agents" / "expert-customer-service.md"
    assert cmd.is_file() and agent.is_file(), "夹具不成立：Qoder 未部署命令/子代理"
    cmd.write_text(cmd.read_text(encoding="utf-8") + "\n" + MARKER + "cmd\n",
                   encoding="utf-8")
    agent.write_text(agent.read_text(encoding="utf-8") + "\n" + MARKER + "agent\n",
                     encoding="utf-8")

    r = uninstall_qoder(env)
    out = out_of(r)

    cmds = qoder_archives(qoder, "commands")
    agents = qoder_archives(qoder, "agents")
    assert len(cmds) == 1 and len(agents) == 1, (cmds, agents)
    assert MARKER + "cmd" in (cmds[0] / "wf" / "plan.md").read_text(encoding="utf-8")
    assert MARKER + "agent" in (agents[0] / "expert-customer-service.md").read_text(
        encoding="utf-8")
    assert cmds[0].name in out and agents[0].name in out


# ---------------------------------------------------------------------------
# P2-4：安装期文案必须与实现一致
# ---------------------------------------------------------------------------

def test_p24_install_message_is_factual(sandbox):
    env, home, _qoder = sandbox
    install_zcode(env)
    note = zcode_skill(home) / "keep-note.md"
    note.write_text("保留我\n", encoding="utf-8")

    r = install_zcode(env)
    out = out_of(r)

    assert zcode_skill_baks(home), "夹具不成立：含用户数据的备份未被保留"
    assert "重装前请自行确认" not in out, (
        "安装期仍在暗示「加 --purge 重装」，而安装流程不会用 --purge 清备份：%s"
        % out[-1200:])
    assert "不会自动清理" in out, (
        "安装期未按事实口径说明「安装不自动清理含用户数据的备份」：%s" % out[-1200:])


# ---------------------------------------------------------------------------
# 卫生项：部署树/参考树排除 -X/ 与根 dispatch.json；卸载顺序
# ---------------------------------------------------------------------------

def test_hygiene_deploy_tree_excludes_audit_artifacts(sandbox):
    env, home, qoder = sandbox
    install_zcode(env)
    install_qoder(env)

    trees = [
        home / ".zcode" / "cli" / "plugins" / "cache",   # 插件缓存（含技能本体）
        home / ".zcode" / "skills" / "zcode-expert-system",
        qoder_skill(qoder),
    ]
    for tree in trees:
        if not tree.exists():
            continue
        leaked = [p for p in tree.rglob("*")
                  if p.name in ("-X", "dispatch.json")
                  or p.parent.name == "-X"]
        assert not leaked, "审计产物被复制进部署树 %s：%s" % (tree, leaked[:5])


def test_hygiene_uninstall_rename_before_cache_delete(sandbox):
    """ZCode 卸载：含用户数据的 rename 必须排在删插件缓存之前。"""
    env, home, _qoder = sandbox
    install_zcode(env)
    (zcode_skill(home) / "keep-note.md").write_text("x\n", encoding="utf-8")

    out = out_of(uninstall_zcode(env, "--dry-run"))
    rename_at = out.find("重命名技能目录")
    cache_at = out.find("删除插件缓存")
    assert rename_at >= 0, "dry-run 未打印重命名计划：%s" % out[-1200:]
    assert cache_at >= 0, out[-1200:]
    assert rename_at < cache_at, (
        "顺序反了：删除插件缓存出现在 rename 之前（rename 失败即无法回滚）")


def test_hygiene_zcode_rename_failure_aborts_before_cache_delete(sandbox):
    env, home, _qoder = sandbox
    install_zcode(env)
    live = zcode_skill(home)
    victim = live / "keep-note.md"
    victim.write_text("锁住\n", encoding="utf-8")
    cache = home / ".zcode" / "cli" / "plugins" / "cache"
    holder = open(victim, "rb")
    try:
        r = run(INSTALL, env, "--uninstall", "--zcode")
    finally:
        holder.close()

    assert r.returncode != 0, "rename 失败却继续卸载（可能已删缓存）"
    assert victim.is_file(), "rename 失败后用户文件已丢"
    assert cache.exists() and list(cache.rglob("SKILL.md")), (
        "rename 失败后插件缓存已被删除（破坏性步骤顺序错误）")


# ---------------------------------------------------------------------------
# 文档：双语同步新口径
# ---------------------------------------------------------------------------

def test_docs_describe_command_and_agent_archives():
    cn = README_CN.read_text(encoding="utf-8")
    assert "zcode-commands" in cn or "expert-system/backups/" in cn, (
        "README_CN 未记录 commands/agents 的归档备份区")
    assert "命令与子代理" in cn, "README_CN 未记录命令/子代理的覆盖与删除保护"

    en = README.read_text(encoding="utf-8")
    assert "expert-system/backups" in en, "README 未记录归档备份区路径"
    assert "agents/*.md" in en and "commands/**" in en, (
        "README 未记录命令/子代理保护")
