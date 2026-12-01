# -*- coding: utf-8 -*-
"""终审轮 15 · 用户数据静默丢失（P2-A 卸载整删在用目录 / P2-B 原地修改被清理）。

**这个文件要抓的破坏**

1. **P2-A**：`--uninstall --zcode` 步骤 3 对 `~/.zcode/skills/zcode-expert-system`
   直接 `rmSync`，不看里面有没有用户文件。老板在该目录写下的笔记、临时脚本
   在卸载时被静默销毁（真实模式经 act() 执行，连一行提示都没有）。
   正确口径：卸载前用**统一判定**检查该目录；含「非插件产出」（多余文件或
   内容被改）→ 不删，重命名为 `.bak-<ts>` 按备份口径保留并打印路径；
   只有 `--purge` 才删除。纯插件副本 → 照删。
2. **P2-B**：`hasUserFiles` 只比顶层文件名。用户对插件文件（如
   `references/stage-S1.md`）的原地修改，在重装生成备份后被判「无用户文件」
   而自动 rmSync —— 用户改的那一行没了，连备份都不留。
   正确口径：**内容级**比对（以当前安装源为基准，逐文件比 size+hash）；
   「多余文件」或「内容不同」即用户修改 → 默认/重装都不自动删，`--purge` 才删；
   源不可比对时保守保留。
3. 上面两条一律不得破坏既有口径：纯插件副本备份仍自动清理、dry-run 零写盘、
   真实宿主目录零触碰。

**安全闸**（同轮 11/12/14 与 v3.2.8 矩阵）：HOME/USERPROFILE 指向 tmp_path，
并双向断言 python `expanduser` 与 node `os.homedir()` 都在沙箱内；用例结束
比对真实宿主目录（`~/.zcode`、`~/.claude`、`~/.qoder*`）的 mtime 与存在性。
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INSTALL = PROJECT_ROOT / "scripts" / "install.js"
README_CN = PROJECT_ROOT / "README_CN.md"
README = PROJECT_ROOT / "README.md"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="环境无 node，跳过卸载用户数据测试")

_REAL_DIRS = (".zcode", ".claude", ".qoder", ".qoder-cn")
_LEAK_VARS = (
    "ZES_GUARD_HOST", "ZES_GUARD_MODE", "ZES_GUARD_LOG_DIR",
    "QODER_HOME", "QODER_PRODUCT_ID", "CLAUDE_PLUGIN_ROOT",
    "CLAUDE_PROJECT_DIR", "ZCODE_PLUGIN_ROOT", "ZCODE_HOME",
    "ZCODE_SESSION_ID", "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION",
    "ZES_GUARD_KEY_FILE",
)

MARKER = "<!-- round15-inplace-edit -->"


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
    """HOME + node homedir 双闸沙箱；用例结束后断言真实宿主目录未被触碰。"""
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
    env = dict(os.environ)
    env["ZES_CLAUDE_INSTALL"] = "legacy"   # 不启动真实 claude CLI

    if Path(os.path.expanduser("~")).resolve() != home:
        pytest.skip("无法把 HOME 重定向到沙箱，整批跳过")
    probe = subprocess.run(
        ["node", "-e", "process.stdout.write(require('os').homedir())"],
        env=env, capture_output=True, text=True, timeout=30,
        encoding="utf-8", errors="replace")
    if Path(probe.stdout.strip()).resolve() != home:
        pytest.skip("无法把 node os.homedir() 重定向到沙箱，整批跳过")

    yield env, home

    after = _stat_dirs(real_home, _REAL_DIRS)
    assert after == before, (
        "用例触碰了真实宿主目录（mtime/存在性变化）：%r → %r" % (before, after))


# ---------------------------------------------------------------------------
# 帮助函数
# ---------------------------------------------------------------------------

def run(env, *args, timeout=600):
    return subprocess.run(
        ["node", str(INSTALL), *args], cwd=str(PROJECT_ROOT), env=env,
        capture_output=True, text=True, timeout=timeout,
        encoding="utf-8", errors="replace")


def install(env):
    r = run(env, "--targets", "zcode")
    assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]
    return r


def uninstall(env, *extra):
    r = run(env, "--uninstall", "--zcode", *extra)
    assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]
    return r


def live(home):
    return home / ".zcode" / "skills" / "zcode-expert-system"


def skills_base(home):
    return home / ".zcode" / "skills"


def backups(home):
    base = skills_base(home)
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir()
                  if p.is_dir() and p.name.startswith("zcode-expert-system.bak-"))


def all_named(home, name):
    base = skills_base(home)
    return sorted(p for p in base.rglob(name)) if base.is_dir() else []


def stage_s1(home):
    return live(home) / "references" / "stage-S1-design.md"


# ---------------------------------------------------------------------------
# P2-A：卸载不得整删含用户数据的在用技能目录
# ---------------------------------------------------------------------------

def test_p2a_uninstall_keeps_live_user_file_via_backup(sandbox):
    """装后写 `live-note.md` → 默认卸载：文件仍在（.bak-* 内）且日志打印路径。"""
    env, home = sandbox
    install(env)
    note = live(home) / "live-note.md"
    note.write_text("老板的现场笔记，卸载不许毁\n", encoding="utf-8")

    r = uninstall(env)
    out = r.stdout + r.stderr

    assert not live(home).exists(), "含用户文件的在用目录被原样留在原路径"
    baks = backups(home)
    assert len(baks) == 1, "含用户文件的技能目录未被转成备份：%s" % baks
    kept = baks[0] / "live-note.md"
    assert kept.is_file(), "备份里没有 live-note.md（用户数据丢失）"
    assert kept.read_text(encoding="utf-8") == "老板的现场笔记，卸载不许毁\n"
    assert "保留" in out and baks[0].name in out, (
        "保留备份未在日志中明确列出路径：%s" % out[-1200:])


def test_p2a_purge_uninstall_deletes_live_user_file(sandbox):
    """同一场景加 `--purge`：备份与文件全部消失（purge 是唯一例外）。"""
    env, home = sandbox
    install(env)
    (live(home) / "live-note.md").write_text("x\n", encoding="utf-8")

    uninstall(env, "--purge")

    assert not live(home).exists()
    assert backups(home) == [], "--purge 后仍有备份残留：%s" % backups(home)
    assert all_named(home, "live-note.md") == [], "--purge 后用户文件仍残留"


def test_p2a_uninstall_keeps_inplace_edit_in_live_dir(sandbox):
    """原地改 `references/stage-S1-design.md` → 卸载也必须转备份保留。"""
    env, home = sandbox
    install(env)
    target = stage_s1(home)
    assert target.is_file(), "夹具不成立：部署目录缺 %s" % target
    target.write_text(target.read_text(encoding="utf-8") + "\n" + MARKER + "\n",
                      encoding="utf-8")

    r = uninstall(env)
    baks = backups(home)
    assert len(baks) == 1, "原地修改未被识别为用户数据（目录被整删）：%s" % baks
    kept = baks[0] / "references" / "stage-S1-design.md"
    assert MARKER in kept.read_text(encoding="utf-8"), "备份里丢了用户的原地修改"
    assert baks[0].name in (r.stdout + r.stderr)


def test_p2a_plain_uninstall_still_deletes_pure_copy(sandbox):
    """反向：目录是纯插件副本时照删，且不产生多余备份。"""
    env, home = sandbox
    install(env)
    r = uninstall(env)
    assert not live(home).exists()
    assert backups(home) == [], "纯插件副本卸载后留下备份：%s" % backups(home)
    assert "重命名" not in (r.stdout + r.stderr), (
        "纯插件副本走了转备份分支（判定过宽，卸载残留堆积）")


def test_p2a_dry_run_does_not_touch_live_user_file(sandbox):
    """dry-run：只打印计划，目录与用户文件原位不动，不生成备份。"""
    env, home = sandbox
    install(env)
    note = live(home) / "live-note.md"
    note.write_text("dry-run 不许动我\n", encoding="utf-8")

    r = uninstall(env, "--dry-run")
    out = r.stdout + r.stderr

    assert note.is_file() and note.read_text(encoding="utf-8") == "dry-run 不许动我\n"
    assert backups(home) == [], "dry-run 生成了备份目录（写盘）"
    assert "dry-run" in out.lower(), out[-800:]


# ---------------------------------------------------------------------------
# P2-B：备份判定升级为内容级（原地修改不得被静默清理）
# ---------------------------------------------------------------------------

def test_p2b_reinstall_keeps_backup_with_inplace_edit(sandbox):
    """装后改 `references/stage-S1-design.md` → 重装：备份保留、修改仍在。"""
    env, home = sandbox
    install(env)
    target = stage_s1(home)
    target.write_text(target.read_text(encoding="utf-8") + "\n" + MARKER + "\n",
                      encoding="utf-8")

    r = install(env)
    out = r.stdout + r.stderr

    baks = backups(home)
    assert len(baks) == 1, "原地修改被当「无用户文件」，备份被自动清掉：%s" % baks
    kept = baks[0] / "references" / "stage-S1-design.md"
    assert MARKER in kept.read_text(encoding="utf-8"), "备份里没有用户的那次修改"
    assert "保留" in out and baks[0].name in out, (
        "保留备份未在日志中列出路径：%s" % out[-1200:])
    # 重装后的在用目录必须是干净的新副本（不改写用户所见）
    assert MARKER not in stage_s1(home).read_text(encoding="utf-8")


def test_p2b_reinstall_autocleans_pure_copy_backup(sandbox):
    """反向：纯插件副本 → 重装后空备份自动清理（口径未被一刀切砍掉）。"""
    env, home = sandbox
    install(env)
    install(env)
    assert backups(home) == [], (
        "纯插件副本备份未被自动清理（内容级比对与安装产物不一致）：%s"
        % [p.name for p in backups(home)])


def test_p2b_reinstall_keeps_backup_with_extra_file(sandbox):
    """多余文件（安装源里没有）→ 保留。"""
    env, home = sandbox
    install(env)
    extra = live(home) / "notes" / "r15-notes.txt"
    extra.parent.mkdir(parents=True, exist_ok=True)
    extra.write_text("多出来的文件\n", encoding="utf-8")

    install(env)

    baks = backups(home)
    assert len(baks) == 1, "多余文件未触发保留：%s" % baks
    assert (baks[0] / "notes" / "r15-notes.txt").is_file()


def test_p2b_purge_deletes_modified_backup(sandbox):
    """`--purge` 是删含修改备份的唯一入口。"""
    env, home = sandbox
    install(env)
    target = stage_s1(home)
    target.write_text(target.read_text(encoding="utf-8") + "\n" + MARKER + "\n",
                      encoding="utf-8")
    install(env)
    assert len(backups(home)) == 1, "夹具不成立：重装未留下含修改的备份"

    uninstall(env, "--purge")

    assert not live(home).exists()
    assert backups(home) == [], "--purge 未删除含修改的备份：%s" % backups(home)


# ---------------------------------------------------------------------------
# 文档：卸载矩阵必须同步两条新口径
# ---------------------------------------------------------------------------

def test_docs_state_content_level_backup_and_live_dir_rules():
    cn = README_CN.read_text(encoding="utf-8")
    assert "内容级" in cn, "README_CN 未记录「内容级」备份判定"
    assert "原地修改" in cn, "README_CN 未记录「原地修改视为用户数据」"
    assert "重命名为" in cn, "README_CN 未记录「在用目录转备份保留」"

    en = README.read_text(encoding="utf-8")
    assert "content-level" in en, "README 未记录 content-level 备份判定"
    assert "in-place edit" in en, "README 未记录 in-place edit 口径"
