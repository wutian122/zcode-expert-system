# -*- coding: utf-8 -*-
"""P5 · 安装/卸载安全回归测试（缺陷 #17 #18 #21 + postinstall）

**这个文件要抓的破坏**

P5 是**唯一会删改用户机器 `~/.zcode/` 的批次**。前面四批改坏了顶多测试红，
这批改坏了会删掉用户的真实数据。所以测试的第一要求不是「验功能」，
而是**绝不接触真实 `~/.zcode/`**。

### 安全闸（本文件最重要的一段）

所有用例通过 `USERPROFILE`（Windows）/ `HOME`（POSIX）重定向到 `tmp_path`，
并在 fixture 里**断言 `os.path.expanduser('~')` 确实落在 tmp_path 下**——
断言不过就整批 skip。这是防止测试误删真实目录的硬闸：
没有它，一条写错的用例就可能清掉用户的 363 个子代理。

### 要抓的破坏

1. **#17 先删后校验，半毁无回滚**
   现状执行序是「删插件缓存 → 删技能目录 → 写 → 校验 agents/ → 抛错」。
   `agents/` 缺失时，用户得到的是「旧的已删、新的没装」且无回滚。
   正确做法：所有前置校验必须在**任何 rmSync 之前**。

2. **#17b 无条件删除用户自己的技能目录**
   `~/.zcode/skills/<name>/` 是**用户目录**（不是缓存）。若用户在里面改过
   SKILL.md 或加了自己的 references，现状 `rmSync` 直接清空且**不备份**——
   而同一个脚本对 `installed_plugins.json` 是有 `.bak-<ts>` 备份的，策略不一致。

3. **#18 重装不清陈旧代理 → 幽灵永久残留**
   安装时按源目录逐个写 `~/.zcode/agents/`，但**从不删除**上次安装留下、
   本次源目录已不存在的文件；随后用新清单**整体覆盖** `deployed-agents.json`。
   于是旧文件还留在可派发列表里，而卸载按新清单永远删不掉它们。

4. **#21 install.js 自我拷贝成坏副本**
   `copyDir(PROJECT_ROOT, skillDest)` 把 `scripts/install.js` 一起拷进部署目录，
   而同一份拷贝里 `package.json` 被删了 → 该副本一运行就在 `readFileSync` 处抛错。
   `_deploy_run_tmp.js` 这类开发期残留也被一并分发。

5. **postinstall 绕过一切门禁**
   `package.json` 的 `postinstall` 直接挂 `node scripts/install.js`，
   意味着**任何 `npm install` 都会立刻改写 `~/.zcode/` 四个目录**——
   破坏性操作从「老板主动执行」退化为「装依赖的副作用」。

**运行方式**：`python -m pytest tests/test_p5_install_safety.py -v`
（需要 node；无 node 时整批 skip）
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INSTALLER = PROJECT_ROOT / "scripts" / "install.js"

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None, reason="环境无 node，跳过安装脚本测试")


# ===========================================================================
# 安全闸：沙箱 fixture
# ===========================================================================

@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """把 HOME/USERPROFILE 重定向到 tmp_path，返回 (env, home)。

    **两道硬闸**（任一不过即整批 skip）：

    1. Python 侧：`os.path.expanduser('~')` 必须落在沙箱。
       用 `monkeypatch.setenv` 改**真实的 `os.environ`**，而不是只改传给
       子进程的字典副本——否则本进程内的 `expanduser` 仍读真实路径，
       而「只改副本」正是初版失效的原因（11 条用例全被安全闸 skip）。
    2. node 侧：`os.homedir()` 也必须落在沙箱。安装脚本读的是它，
       不是 Python 的 `~`；两边都指向沙箱才算真隔离。
    """
    home = (tmp_path / "home").resolve()
    home.mkdir()

    # 同时改本进程环境（供 expanduser 与任何意外进程内调用）
    for key, value in (
        ("USERPROFILE", str(home)),
        ("HOME", str(home)),
        ("HOMEDRIVE", home.drive or "C:"),
        ("HOMEPATH", str(home)[len(home.drive):] if home.drive else str(home)),
    ):
        monkeypatch.setenv(key, value)

    env = dict(os.environ)

    # 安全闸 1：Python 侧
    resolved = Path(os.path.expanduser("~")).resolve()
    if resolved != home:
        pytest.skip(
            "无法把 HOME 重定向到沙箱（expanduser('~')=%s，期望 %s）——"
            "为免误删真实 ~/.zcode，整批跳过" % (resolved, home))

    # 安全闸 2：node 侧（安装脚本实际读的那个）
    probe = subprocess.run(
        ["node", "-e", "process.stdout.write(require('os').homedir())"],
        env=env, capture_output=True, text=True, timeout=30,
        encoding='utf-8', errors='replace')
    node_home = Path(probe.stdout.strip()).resolve()
    if node_home != home:
        pytest.skip(
            "无法把 node os.homedir() 重定向到沙箱（%s，期望 %s）——整批跳过"
            % (node_home, home))

    return env, home


def make_source(tmp_path, *, drop_agents=False, drop_config=False, drop_icon_manifest=False, extra=None):
    """复制一份可安全修改的源树到 tmp_path/src，返回其路径。

    只复制安装脚本关心的目录，避免整仓拷贝（`tests/`、`docs/`、`vendor/`
    等与安装脚本无关的内容不进沙箱）。drop_icon_manifest=True 模拟源树缺
    .claude-plugin/marketplace.json（图标注入跳过分支）。

    沙箱带全量真实 agent 文件：多个用例断言 agent 内容更新/备份逻辑，
    必须拷贝真实文件（占位 0 字节文件过不了内容断言）。
    """
    src = tmp_path / "src"
    # v3.2.5：templates/ 与 references/ 是部署必需组件（install.js 预检 +
    # 部署后校验都会查），沙箱必须与真实源树同构，否则任何安装用例都会被
    # 预检正确拦下——那是夹具失真，不是被测行为。
    for rel in ("scripts", "config", "hooks", "commands", "templates", "references"):
        shutil.copytree(PROJECT_ROOT / rel, src / rel)
    for rel in ("package.json", "SKILL.md", "skill_entry.py",
                "zcode_expert_system.py", "zcode_dev_workflow.py"):
        shutil.copy2(PROJECT_ROOT / rel, src / rel)
    (src / ".zcode-plugin").mkdir()
    shutil.copy2(PROJECT_ROOT / ".zcode-plugin" / "plugin.json",
                 src / ".zcode-plugin" / "plugin.json")
    # .claude-plugin/marketplace.json：图标注入的清单来源（ZCode 安装器运行时输入）。
    (src / ".claude-plugin").mkdir(exist_ok=True)
    if not drop_icon_manifest:
        shutil.copy2(PROJECT_ROOT / ".claude-plugin" / "marketplace.json",
                     src / ".claude-plugin" / "marketplace.json")
    if not drop_agents:
        # 拷贝全量真实 agents（4.4M，363 个文件）：
        # 多个用例断言 agent 内容更新/备份逻辑，占位 0 字节文件过不了。
        shutil.copytree(PROJECT_ROOT / "agents", src / "agents")
    if drop_config:
        shutil.rmtree(src / "config", ignore_errors=True)
    if extra:
        for name, content in extra.items():
            (src / name).write_text(content, encoding="utf-8")
    return src


def run_installer(src, env, *args, timeout=120):
    """在沙箱 HOME 下跑安装脚本。"""
    return subprocess.run(
        ["node", str(src / "scripts" / "install.js")] + list(args),
        env=env, capture_output=True, text=True, timeout=timeout, cwd=str(src),
        encoding='utf-8', errors='replace')


def zcode(home):
    return home / ".zcode"


def count_files(p):
    if not p.exists():
        return 0
    return sum(1 for _ in p.rglob("*") if _.is_file())


# ===========================================================================
# #17 先校验后动手：缺 agents/ 时必须零残留
# ===========================================================================

def test_missing_agents_fails_before_touching_disk(sandbox, tmp_path):
    """缺 `agents/` 时必须在删任何东西之前失败。

    修前实测：先 `rmSync(pluginRoot)`（插件缓存）、再 `rmSync(legacySkillDir)`
    （用户技能目录），然后才在 `if (!fs.existsSync(agentsSrc)) throw` 抛错。
    结果：沙箱里已留下 `plugin.json` / `hooks` / `commands` / `skills` 全套残骸。
    """
    env, home = sandbox
    src = make_source(tmp_path, drop_agents=True)

    proc = run_installer(src, env)
    assert proc.returncode != 0, "缺 agents/ 应当失败，实际 rc=0"
    assert "agents" in (proc.stderr + proc.stdout).lower()

    # 关键断言：磁盘零改动
    leftovers = [p for p in zcode(home).rglob("*") if p.is_file()]
    assert not leftovers, (
        "缺 agents/ 失败后仍留下 %d 个文件（半毁）：%s"
        % (len(leftovers), [str(p.relative_to(home)) for p in leftovers[:6]]))


def test_missing_config_fails_before_touching_disk(sandbox, tmp_path):
    """缺 `config/` 时同样必须零残留（同族缺陷，一并守住）。"""
    env, home = sandbox
    src = make_source(tmp_path, drop_config=True)

    proc = run_installer(src, env)
    assert proc.returncode != 0, "缺 config/ 应当失败，实际 rc=0"
    leftovers = [p for p in zcode(home).rglob("*") if p.is_file()]
    assert not leftovers, "缺 config/ 失败后仍留下 %d 个文件" % len(leftovers)


def test_preflight_does_not_delete_previous_install(sandbox, tmp_path):
    """已有旧版本时，一次失败的安装不得抹掉旧版本。

    这是 #17 最痛的形态：用户本来有个能用的旧版，跑一次失败的升级就没了。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    ok = run_installer(src, env)
    assert ok.returncode == 0, "首次安装应成功：%s" % (ok.stderr or ok.stdout)[-500:]

    before = count_files(zcode(home))
    assert before > 0

    # 移除 agents/ 再装一次 → 失败，且旧版本必须完好
    src2 = make_source(tmp_path / "second", drop_agents=True)
    proc = run_installer(src2, env)
    assert proc.returncode != 0
    after = count_files(zcode(home))
    assert after >= before, (
        "失败的重装抹掉了旧版本：安装前 %d 个文件 → 失败后 %d 个" % (before, after))


# ===========================================================================
# #17b 删用户技能目录前必须备份
# ===========================================================================

def test_legacy_skill_dir_is_backed_up_before_delete(sandbox, tmp_path):
    """覆盖 `~/.zcode/skills/<name>/` 前必须备份用户改动。

    修前实测：`fs.rmSync(legacySkillDir, {recursive:true, force:true})` 无备份。
    而同一脚本对 `installed_plugins.json` 是有 `.bak-<ts>` 的——策略不一致。
    """
    env, home = sandbox
    legacy = zcode(home) / "skills" / "zcode-expert-system"
    legacy.mkdir(parents=True)
    user_file = legacy / "MY_LOCAL_EDIT.md"
    user_file.write_text("用户自己加的\n", encoding="utf-8")

    src = make_source(tmp_path)
    proc = run_installer(src, env)
    assert proc.returncode == 0, "安装应成功：%s" % (proc.stderr or proc.stdout)[-500:]

    # 用户文件应当仍能找到（原位或备份目录）
    survivors = list(zcode(home).rglob("MY_LOCAL_EDIT.md"))
    assert survivors, "用户的本地改动被无备份删除"


# ===========================================================================
# #18 重装不得留幽灵代理
# ===========================================================================

def test_reinstall_removes_stale_agents(sandbox, tmp_path):
    """源里删掉的 agent，重装后不得残留在 `~/.zcode/agents/`。

    T-2.9 先校验后动手：源树缺选中领域 agent → preflight 在任何删除前失败、
    磁盘零改动，不会留下「旧的已删、新的没装」的半毁状态。这里用非 TTY
    全量安装（domains 退化为全部 32 领域），删一个源 agent 后重装必须被
    preflight 拦截，且磁盘不得被改动。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env, "--targets", "zcode").returncode == 0

    agents_dir = zcode(home) / "agents"
    first = {p.name for p in agents_dir.glob("*.md")}
    assert first, "首次安装未产生任何 agent"

    # 删掉一个源 agent，再次重装：preflight 应在删任何东西前失败（rc != 0）。
    victim = "expert-engineering-code-reviewer.md"
    (src / "agents" / victim).unlink()
    proc = run_installer(src, env, "--targets", "zcode")
    assert proc.returncode != 0, (
        "源缺选中领域 agent 时重装应被 preflight 拦截，实际 rc=0")
    combined = (proc.stdout + proc.stderr).lower()
    assert "preflight" in combined or "预检" in combined or "缺少选中" in combined, combined

    # 关键：磁盘零改动（半毁防护）。
    now = {p.name for p in agents_dir.glob("*.md")}
    assert victim in now, "preflight 失败后不得动磁盘，幽灵/残留都应保持原样"


def test_manifest_matches_disk_after_reinstall(sandbox, tmp_path):
    """重装后 `deployed-agents.json` 必须与磁盘实际文件集合一致。

    清单与磁盘不一致是幽灵残留的另一半。T-2.9 前置校验下，源缺选中
    领域 agent 时重装被拦截且磁盘零改动，清单与磁盘保持一致。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env, "--targets", "zcode").returncode == 0

    manifest = zcode(home) / "expert-system" / "deployed-agents.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    listed_before = {a if isinstance(a, str) else a["file"] for a in data["agents"]}
    on_disk_before = {p.name for p in (zcode(home) / "agents").glob("*.md")}
    assert listed_before == on_disk_before, "首次安装清单与磁盘应一致"

    # 删掉一个源 agent，再次重装应被 preflight 拦截，清单与磁盘不变。
    victim = "expert-engineering-code-reviewer.md"
    (src / "agents" / victim).unlink()
    proc = run_installer(src, env, "--targets", "zcode")
    assert proc.returncode != 0, (
        "源缺选中领域 agent 时重装应被 preflight 拦截，实际 rc=0")

    data = json.loads(manifest.read_text(encoding="utf-8"))
    listed_after = {a if isinstance(a, str) else a["file"] for a in data["agents"]}
    on_disk_after = {p.name for p in (zcode(home) / "agents").glob("*.md")}
    assert listed_after == on_disk_after, "preflight 拦截后清单与磁盘应仍一致"
    assert listed_after == listed_before and on_disk_after == on_disk_before


# ===========================================================================
# #21 部署产物里不得有坏副本
# ===========================================================================

def test_installer_not_copied_into_skill_dir(sandbox, tmp_path):
    """部署出的技能目录里不得含 install.js 自身副本。

    修前实测：`copyDir(PROJECT_ROOT, skillDest)` 把 `scripts/install.js`
    一起拷进去，而同一份拷贝里 `package.json` 被删了 →
    该副本一运行就在 `readFileSync(package.json)` 处抛错。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env).returncode == 0

    skill_scripts = zcode(home) / "skills" / "zcode-expert-system" / "scripts"
    if not skill_scripts.exists():
        pytest.skip("该部署形态不含 skills/<name>/scripts")
    assert not (skill_scripts / "install.js").exists(), (
        "部署目录里有之后无法运行的 install.js 副本")


def test_dev_leftovers_not_copied(sandbox, tmp_path):
    """开发期残留文件不得被分发进部署目录。"""
    env, home = sandbox
    src = make_source(tmp_path, extra={
        "scripts/_deploy_run_tmp.js": "// dev leftover\n",
    })
    assert run_installer(src, env).returncode == 0

    found = list(zcode(home).rglob("_deploy_run_tmp.js"))
    assert not found, "开发期残留被分发：%s" % [str(p) for p in found]


# ===========================================================================
# postinstall 不得绕过门禁
# ===========================================================================

def test_postinstall_does_not_run_installer():
    """`postinstall` 不得直接跑安装脚本。

    `npm install` 会触发 postinstall。若它挂的是 `node scripts/install.js`，
    则**任何装依赖的动作都会立刻改写 `~/.zcode/` 四个目录**——
    破坏性操作从「老板主动执行」退化为「装依赖的副作用」，绕过一切门禁。

    允许的做法：改成 `--dry-run`（只打印计划）、或改名为非 postinstall 的
    显式脚本（如 `npm run deploy`）。
    """
    pkg = json.loads((PROJECT_ROOT / "package.json").read_text(encoding="utf-8"))
    post = (pkg.get("scripts") or {}).get("postinstall", "")
    if not post:
        return                      # 没有 postinstall 是最干净的形态
    assert "--dry-run" in post or "--check" in post, (
        "postinstall 直接执行了安装脚本，npm install 会改写 ~/.zcode/：%r" % post)


# ===========================================================================
# 卸载安全
# ===========================================================================

def test_uninstall_without_manifest_does_not_prefix_sweep(sandbox, tmp_path):
    """卸载清单缺失时，不得按前缀扫 `~/.zcode/agents/` 删除。

    修前实测：清单缺失会回退前缀扫描，可能误删**其他插件**投放的
    `manager-*` / `expert-*` 文件。宁可留残留，不可误删。
    """
    env, home = sandbox
    # 造一个「别的插件」的 agent，以及一个本插件的残留
    agents = zcode(home) / "agents"
    agents.mkdir(parents=True)
    (agents / "expert-other-plugin.md").write_text("别人的\n", encoding="utf-8")
    (agents / "manager-other-plugin.md").write_text("别人的\n", encoding="utf-8")

    src = make_source(tmp_path)
    proc = subprocess.run(
        ["node", str(src / "scripts" / "install.js"), "--uninstall"],
        env=env, capture_output=True, text=True, timeout=120, cwd=str(src),
        encoding='utf-8', errors='replace')
    assert proc.returncode == 0, "卸载应成功：%s" % (proc.stderr or proc.stdout)[-500:]

    assert (agents / "expert-other-plugin.md").exists(), "误删了其他插件的 expert-*"
    assert (agents / "manager-other-plugin.md").exists(), "误删了其他插件的 manager-*"


def test_uninstall_removes_own_artifacts(sandbox, tmp_path):
    """卸载必须真的删掉本插件投放的产物（清单存在时）。"""
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env).returncode == 0

    agents = zcode(home) / "agents"
    assert list(agents.glob("*.md")), "安装后应有 agent"

    proc = subprocess.run(
        ["node", str(src / "scripts" / "install.js"), "--uninstall"],
        env=env, capture_output=True, text=True, timeout=120, cwd=str(src),
        encoding='utf-8', errors='replace')
    assert proc.returncode == 0

    assert not list(agents.glob("*.md")), "卸载后仍残留 agent"
    assert not (zcode(home) / "skills" / "zcode-expert-system").exists(), \
        "卸载后仍残留技能目录"


# ===========================================================================
# dry-run：先看再删
# ===========================================================================

def test_dry_run_deletes_nothing(sandbox, tmp_path):
    """`--dry-run` 只打印计划，零写入。

    这是「先看再删」能力的机械保证：老板能在真正执行前
    看到将要删除的绝对路径清单。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env).returncode == 0
    before = count_files(zcode(home))

    proc = run_installer(src, env, "--dry-run")
    assert proc.returncode == 0, "dry-run 应成功：%s" % (proc.stderr or proc.stdout)[-400:]
    after = count_files(zcode(home))
    assert after == before, "dry-run 改动了磁盘：%d → %d" % (before, after)
    out = proc.stdout + proc.stderr
    assert "dry-run" in out.lower() or "将删除" in out or "would" in out.lower(), \
        "dry-run 未打印将要执行的动作"


# ===========================================================================
# P8 批次三 Task 8：PLUGIN_OUTPUTS 去 tests + agents 覆盖前备份
# ===========================================================================

def test_user_tests_dir_blocks_backup_autodelete(sandbox, tmp_path):
    """用户自建的 tests/ 不得被当插件产物而连带删除。

    修前：'tests' 在 PLUGIN_OUTPUTS → 备份目录 hasUserFiles=False →
    重装后备份被自动 rmSync，用户文件丢失（数据销毁方向）。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env).returncode == 0

    deployed = zcode(home) / "skills" / "zcode-expert-system"
    (deployed / "tests").mkdir(parents=True)
    (deployed / "tests" / "用户回归用例.py").write_text("assert True\n", encoding="utf-8")

    assert run_installer(src, env).returncode == 0

    baks = list((zcode(home) / "skills").glob("zcode-expert-system.bak-*"))
    assert baks, "含用户 tests/ 的备份目录被自动删除（hasUserFiles 把 tests 误判为插件产物）"
    kept = list(baks[0].rglob("用户回归用例.py"))
    assert kept and kept[0].read_text(encoding="utf-8") == "assert True\n", (
        "备份里的用户文件内容不完整")


def test_modified_agent_file_backed_up_before_overwrite(sandbox, tmp_path):
    """用户改过的 agent 文件在重装覆盖前必须有备份（轮 16：归档到 backups/）。

    修前：agents 写入直接 writeFileSync 覆盖（技能目录有 backupDir，
    agents 目录没有）——用户/其他插件投放的同名文件静默丢失。
    轮 16 起改为内容级判定 + 统一归档区，不再生成 agents/*.bak-* 侧车。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env).returncode == 0

    agent = zcode(home) / "agents" / "expert-engineering-code-reviewer.md"
    original = agent.read_text(encoding="utf-8")
    agent.write_text("用户定制标记 user-customized\n", encoding="utf-8")

    assert run_installer(src, env).returncode == 0
    assert agent.read_text(encoding="utf-8") == original, "重装未把内容恢复为源版本"
    baks = list((zcode(home) / "expert-system" / "backups").rglob(
        "expert-engineering-code-reviewer.md"))
    assert baks, "覆盖前未备份，用户定制内容丢失"
    assert "用户定制标记" in baks[0].read_text(encoding="utf-8"), "备份内容不是用户定制版"


def test_agent_content_updated_when_unmodified(sandbox, tmp_path):
    """双向反例：未改动的重装——内容保持源版本，备份逻辑不得妨碍正常更新。"""
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env).returncode == 0
    agent = zcode(home) / "agents" / "expert-engineering-code-reviewer.md"
    first = agent.read_text(encoding="utf-8")
    assert first.strip(), "首次部署无内容"

    assert run_installer(src, env).returncode == 0
    assert agent.read_text(encoding="utf-8") == first, "未改动重装后内容漂移"


# ===========================================================================
# P9 部署验证实测：#21 整目录剔除 scripts/ 让 /wf:* 命令引用落空
# ===========================================================================

def test_deployed_skill_has_runtime_scripts(sandbox, tmp_path):
    """部署后的技能目录必须带运行时脚本，且不得回流坏副本 install.js。

    `/wf:*` 命令按 `${ZCODE_PLUGIN_ROOT}/skills/zcode-expert-system/scripts/*.py`
    引用 workflow_check.py 等运行时脚本（deployed-commands 实测引用行）。
    P9 真机部署验证发现：缺陷 #21 的整目录 `scripts` 剔除把运行时脚本一并
    删了 → 部署布局下命令引用的路径不存在，命令族不可用。
    正确语义：只剔 install.js（#21 的真实病灶——坏副本）+ 开发期残留，
    保留运行时三件。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env).returncode == 0
    sd = zcode(home) / "skills" / "zcode-expert-system" / "scripts"
    for f in ("workflow_check.py", "llm_client.py", "embedding_client.py"):
        assert (sd / f).is_file(), (
            "部署技能缺运行时脚本 %s——/wf:* 命令引用会落空" % f)
    assert not (sd / "install.js").exists(), (
        "#21 的 install.js 坏副本不得回流部署产物")


# ===========================================================================
# P2-3（2026-11-19，方案 B 单写对齐）：vendored 技能卸载 targets 只含插件缓存
#
# 抓的破坏：安装侧（1c' :475）只把 vendored zes-* 部署到插件缓存
# <pluginRoot>/skills/，但卸载侧（3c :796-799）targets 却同时列了
# 插件缓存 + ~/.zcode/skills/<name> 两条——后者是安装侧从未写入的死分支，
# 形成「卸载比安装多认一个位置」的单边缺口。
#
# 老板决策（2026-11-19）：方案 B 单写对齐——删卸载侧 zcodeDir/skills 死路径，
# 安装/卸载两侧都只认插件缓存一个位置。
# ===========================================================================

def test_vendored_uninstall_targets_only_plugin_cache():
    """P2-3：vendored 技能卸载 targets 必须只含插件缓存，不含用户技能目录死路径。

    源码级断言（避免依赖完整 vendor/skills 复制）：3c 卸载段的 targets 数组
    不得再出现 `path.join(zcodeDir, 'skills', name)` 这条安装侧从未写入的死分支。
    """
    src = INSTALLER.read_text(encoding="utf-8")
    # 截取 3c vendored 卸载段（从「移除 vendored 技能」注释到该 for 循环结束）
    seg_match = re.search(
        r"移除 vendored 技能.*?\n(.*?)\n\s*act\(`删除技能清单",
        src, re.DOTALL)
    assert seg_match, "install.js 3c vendored 卸载段未找到（结构变化需同步测试）"
    seg = seg_match.group(1)
    assert "zcodeDir, 'skills'" not in seg, (
        "P2-3：vendored 卸载 targets 仍含 zcodeDir/skills 死路径"
        "（安装侧从未写入，单边缺口）")
    # 正向锚：插件缓存那条必须仍在（否则删过头，vendored 技能永不清理）
    assert "pluginRoot, 'skills'" in seg, (
        "P2-3：vendored 卸载 targets 误删了插件缓存那条（删过头）")


# ===========================================================================
# I4（S6 修复，2026-11-23）：图标固化功能测试
#
# 抓的破坏：
# 1. injectIconMarketplace 零调用（C1：函数写完没接线，图标永不注入）
# 2. 步骤 4 注册按名全删导致 C2 现场 wutian122 记录被误删（C2 命名空间回退）
# 3. 卸载不对称（C3：装时注入 known/marketplace 目录/enabledPlugins，卸时不清）
# 4. dry-run 阶段经 act()/DRY_RUN 守卫漏写（写穿防线）
#
# 测试形态：subprocess 驱动真实 install.js，HOME 重定向到沙箱（复用
# sandbox fixture 的双道安全闸），绝不触碰真实 ~/.zcode。
# ===========================================================================

PLUGIN_ID = "zcode-expert-system@wutian122-expert-system"
LEGACY_ID = "zcode-expert-system@zcode-plugins-official"
ICON_MKT_ID = "wutian122-expert-system"


def read_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def known_entries(home):
    """返回 known_marketplaces.json 中 ICON_MKT_ID 的条目数。"""
    f = zcode(home) / "cli" / "plugins" / "known_marketplaces.json"
    if not f.exists():
        return 0
    data = read_json(f)
    return sum(1 for m in data.get("marketplaces", []) if m.get("id") == ICON_MKT_ID)


def installed_entries(home, plugin_id):
    """返回 installed_plugins.json 中指定 id 的记录数。"""
    f = zcode(home) / "cli" / "plugins" / "installed_plugins.json"
    if not f.exists():
        return 0
    data = read_json(f)
    return sum(1 for p in data.get("plugins", []) if p.get("id") == plugin_id)


def enabled_plugins(home):
    """返回 config.json 的 plugins.enabledPlugins 字典（缺失时返回 None）。"""
    f = zcode(home) / "cli" / "config.json"
    if not f.exists():
        return None
    return read_json(f).get("plugins", {}).get("enabledPlugins")


def test_icon_marketplace_injected_on_install(sandbox, tmp_path):
    """C1：安装后图标 marketplace 必须真的写入（injectIconMarketplace 已接线）。

    修前实测：injectIconMarketplace 零调用——函数写完但从没被 install() 调用，
    known_marketplaces.json / marketplace 目录 / enabledPlugins 三处全部为空，
    图标永远不显示。本用例验证接线后的落盘形态。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    proc = run_installer(src, env)
    assert proc.returncode == 0, "安装应成功：%s" % (proc.stderr or proc.stdout)[-500:]

    # known_marketplaces.json 恰 1 条 wutian122 条目
    assert known_entries(home) == 1, (
        "known_marketplaces.json 应恰有 1 条 %s 条目，实际 %d 条"
        % (ICON_MKT_ID, known_entries(home)))

    # marketplace 实体清单与根级缓存清单都在
    mkt = zcode(home) / "cli" / "plugins" / "marketplaces" / ICON_MKT_ID
    assert (mkt / "marketplace.json").is_file(), "缺根级缓存清单 marketplace.json"
    assert (mkt / ".claude-plugin" / "marketplace.json").is_file(), \
        "缺实体清单 .claude-plugin/marketplace.json"
    # 清单里的 icon 必须是 https 完整 URL（渲染端只认 https）
    m = read_json(mkt / "marketplace.json")
    icon = m["plugins"][0]["icon"]
    assert icon.startswith("https://"), "icon 字段不是 https 完整 URL：%r" % icon

    # installed_plugins 注册在 wutian122 命名空间
    assert installed_entries(home, PLUGIN_ID) == 1
    assert installed_entries(home, LEGACY_ID) == 0, "不应注册到 legacy 官方命名空间"


def test_icon_marketplace_idempotent_reinstall(sandbox, tmp_path):
    """C2 幂等：跑两次安装后 known_marketplaces 恰 1 条、addedAt 保留。

    修前形态：filter 按名全删 → 第二次安装把第一次的记录删掉再 push，
    如果实现漏了 upsert 去重还会出现 2 条。addedAt 必须跨重装保留
    （addedAt 是「首次添加时间」，每次重装都刷新会丢历史信息）。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env).returncode == 0

    known_file = zcode(home) / "cli" / "plugins" / "known_marketplaces.json"
    first = read_json(known_file)
    first_added = next(m["addedAt"] for m in first["marketplaces"]
                       if m.get("id") == ICON_MKT_ID)

    assert run_installer(src, env).returncode == 0

    assert known_entries(home) == 1, (
        "重装后 known_marketplaces 应有 1 条，实际 %d 条" % known_entries(home))
    second = read_json(known_file)
    second_added = next(m["addedAt"] for m in second["marketplaces"]
                        if m.get("id") == ICON_MKT_ID)
    assert second_added == first_added, (
        "addedAt 被重装刷新：%s → %s（应保留首次添加时间）"
        % (first_added, second_added))
    assert installed_entries(home, PLUGIN_ID) == 1, "重装后 installed_plugins 出现重复注册"


def test_c2_field_wutian122_record_survives_reinstall(sandbox, tmp_path):
    """C2 现场兼容：预置 wutian122 记录（带 custom 字段）后重装不得破坏。

    C2 现场的 installed_plugins.json 已是 wutian122 命名空间、enabledPlugins
    键已迁移。修前按名全删会把这些记录误删，导致命名空间回退。
    本用例预置一条带标记字段的记录，重装后断言它仍然存在（且被 upsert
    原地更新，不产生第二条）。
    """
    env, home = sandbox
    src = make_source(tmp_path)

    # 预置 C2 现场形态：installed_plugins 已有 wutian122 记录
    plugins_dir = zcode(home) / "cli" / "plugins"
    plugins_dir.mkdir(parents=True)
    (plugins_dir / "installed_plugins.json").write_text(json.dumps({
        "version": 1,
        "plugins": [{
            "id": PLUGIN_ID,
            "name": "zcode-expert-system",
            "marketplace": ICON_MKT_ID,
            "version": "3.2.2",
            "installPath": "C:/custom/path/keep-me",
            "installedAt": "2026-11-20T00:00:00.000Z",
            "updatedAt": "2026-11-20T00:00:00.000Z",
            "scope": "user",
            "source": {"source": "local", "type": "directory", "path": "zcode-expert-system"},
            "cacheTransactionId": "keep-existing-tx",
        }],
    }, indent=2), encoding="utf-8")

    # 预置 config.json 的 enabledPlugins 新键（显式 false，验证尊重）
    cli_dir = zcode(home) / "cli"
    (cli_dir / "config.json").write_text(json.dumps({
        "plugins": {"enabledPlugins": {PLUGIN_ID: False}},
    }, indent=2), encoding="utf-8")

    proc = run_installer(src, env)
    assert proc.returncode == 0, "安装应成功：%s" % (proc.stderr or proc.stdout)[-500:]

    # wutian122 记录仍在（upsert 原地更新，无第二条）
    assert installed_entries(home, PLUGIN_ID) == 1, (
        "C2 现场记录被误删或重复写入（应恰 1 条）")
    assert installed_entries(home, LEGACY_ID) == 0

    # cacheTransactionId / installedAt 保留（upsert 语义：保留首装信息）
    data = read_json(plugins_dir / "installed_plugins.json")
    rec = next(p for p in data["plugins"] if p["id"] == PLUGIN_ID)
    assert rec["cacheTransactionId"] == "keep-existing-tx", "upsert 丢了原 cacheTransactionId"
    assert rec["installedAt"] == "2026-11-20T00:00:00.000Z", "upsert 丢了原 installedAt"
    # marketplace 字段对齐到 ICON_MARKETPLACE_ID（旧 record 可能带别的值）
    assert rec["marketplace"] == ICON_MKT_ID

    # enabledPlugins 显式 false 必须保留（M3：不得被翻回 true）
    ep = enabled_plugins(home)
    assert ep.get(PLUGIN_ID) is False, (
        "用户显式 false 被迁移逻辑翻回启用：%r" % ep)


def test_enabled_plugins_new_key_wins_when_both_present(sandbox, tmp_path):
    """P2-2：双键并存时 new 优先，不得用 legacy 覆盖用户新键。

    抓的破坏：旧实现 `hadLegacy ? ep[legacy] : (ep[new] ?? true)`——双键
    并存（legacy=false, new=true）时 hadLegacy 优先，把用户显式启用的新键
    翻回 false。修复口径：hadNew 为 true 用新键值，否则用 legacy 值。
    """
    env, home = sandbox
    src = make_source(tmp_path)

    # 预置 config.json：legacy=false（旧禁用）+ new=true（用户新启用）
    cli_dir = zcode(home) / "cli"
    cli_dir.mkdir(parents=True, exist_ok=True)
    (cli_dir / "config.json").write_text(json.dumps({
        "plugins": {"enabledPlugins": {
            LEGACY_ID: False,
            PLUGIN_ID: True,
        }},
    }, indent=2), encoding="utf-8")

    proc = run_installer(src, env)
    assert proc.returncode == 0, "安装应成功：%s" % (proc.stderr or proc.stdout)[-500:]

    ep = enabled_plugins(home)
    assert ep is not None, "迁移后 enabledPlugins 丢失"
    # 新键必须保持 true（用户显式启用，不得被 legacy=false 覆盖）
    assert ep.get(PLUGIN_ID) is True, (
        "P2-2：双键并存时 legacy=false 覆盖了用户新键 true：%r" % ep)
    # legacy 键必须被清掉（迁移语义：合并到新键后删旧键）
    assert LEGACY_ID not in ep, "P2-2：迁移后 legacy 死键未清：%r" % ep


def test_uninstall_removes_icon_marketplace_symmetrically(sandbox, tmp_path):
    """C3：卸载对称性——卸载后 known/目录/enabledPlugins 三处皆清。

    修前形态：安装侧注入三处产物，卸载侧完全不清理——卸载后
    known_marketplaces.json 留孤儿条目、marketplaces/ 目录留垃圾、
    config.json 的 enabledPlugins 留死键。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env).returncode == 0

    # 前置断言：known 条目与 marketplace 目录都在（证明安装真的注入了）。
    # config.json 的 enabledPlugins 只在「文件已存在」时才迁移/清理
    # （契约：绝不重建 config.json）——新装机没有 config.json 时该字段
    # 为 None 是正确行为，故这里不强制存在，改为在下方单独造一个
    # 带 enabledPlugins 死键的场景来验证第三处清理。
    assert known_entries(home) == 1
    assert (zcode(home) / "cli" / "plugins" / "marketplaces" / ICON_MKT_ID).is_dir()

    # 预置 config.json 的 enabledPlugins（模拟 C2 现场：已迁移的键），
    # 卸载必须把它清掉（第三处对称性）
    cli_dir = zcode(home) / "cli"
    (cli_dir / "config.json").write_text(json.dumps({
        "plugins": {"enabledPlugins": {PLUGIN_ID: True}},
    }, indent=2), encoding="utf-8")

    proc = subprocess.run(
        ["node", str(src / "scripts" / "install.js"), "--uninstall", "--zcode"],
        env=env, capture_output=True, text=True, timeout=120, cwd=str(src),
        encoding='utf-8', errors='replace')
    assert proc.returncode == 0, "卸载应成功：%s" % (proc.stderr or proc.stdout)[-500:]

    # known_marketplaces.json：wutian122 条目已移除
    assert known_entries(home) == 0, "卸载后 known_marketplaces 仍有孤儿条目"

    # marketplace 目录已删
    assert not (zcode(home) / "cli" / "plugins" / "marketplaces" / ICON_MKT_ID).exists(), \
        "卸载后 marketplaces/<id> 目录仍残留"

    # enabledPlugins 两个命名空间键都清了
    ep_after = enabled_plugins(home)
    assert ep_after is not None
    assert PLUGIN_ID not in ep_after, "卸载后 enabledPlugins 仍有新命名空间死键"
    assert LEGACY_ID not in ep_after, "卸载后 enabledPlugins 仍有 legacy 死键"


def test_dry_run_icon_ops_write_nothing(sandbox, tmp_path):
    """C1/C3 dry-run：图标注入与清理的所有写操作必须经 act() 守卫。

    修前形态：dry-run 阶段的注入/清理若漏 act() 收口，会写穿防线
    （writeFileSync / writeJsonWithBackup / mkdirSync 都是直接写）。
    本用例先在沙箱造出 C2 现场（wutian122 记录 + 已注入 marketplace），
    然后跑 --dry-run，断言全部写操作零发生（文件数、内容、条目数均不变）。
    """
    env, home = sandbox
    src = make_source(tmp_path)

    # 先真实安装一次，形成现场
    assert run_installer(src, env).returncode == 0
    before_files = count_files(zcode(home))
    before_known = (zcode(home) / "cli" / "plugins" / "known_marketplaces.json").read_text(encoding="utf-8")
    before_installed = (zcode(home) / "cli" / "plugins" / "installed_plugins.json").read_text(encoding="utf-8")
    before_mkt = (zcode(home) / "cli" / "plugins" / "marketplaces" / ICON_MKT_ID
                  / "marketplace.json").read_text(encoding="utf-8")
    cli_dir = zcode(home) / "cli"
    before_config = (cli_dir / "config.json").read_text(encoding="utf-8") if (cli_dir / "config.json").exists() else None

    # 安装 dry-run
    proc = run_installer(src, env, "--dry-run")
    assert proc.returncode == 0, "dry-run 应成功：%s" % (proc.stderr or proc.stdout)[-400:]
    out = proc.stdout + proc.stderr
    assert "将注入图标 marketplace" in out, "dry-run 未打印注入计划"

    # 卸载 dry-run
    proc2 = subprocess.run(
        ["node", str(src / "scripts" / "install.js"), "--uninstall", "--zcode", "--dry-run"],
        env=env, capture_output=True, text=True, timeout=120, cwd=str(src),
        encoding='utf-8', errors='replace')
    assert proc2.returncode == 0, "卸载 dry-run 应成功：%s" % (proc2.stderr or proc2.stdout)[-400:]
    out2 = proc2.stdout + proc2.stderr
    assert "将清理图标 marketplace" in out2, "卸载 dry-run 未打印清理计划"

    # 全部写操作零发生：文件数不变、关键文件内容不变
    assert count_files(zcode(home)) == before_files, (
        "dry-run 改动了磁盘文件数：%d → %d" % (before_files, count_files(zcode(home))))
    assert (zcode(home) / "cli" / "plugins" / "known_marketplaces.json").read_text(encoding="utf-8") == before_known, \
        "dry-run 写穿了 known_marketplaces.json"
    assert (zcode(home) / "cli" / "plugins" / "installed_plugins.json").read_text(encoding="utf-8") == before_installed, \
        "dry-run 写穿了 installed_plugins.json"
    assert (zcode(home) / "cli" / "plugins" / "marketplaces" / ICON_MKT_ID
            / "marketplace.json").read_text(encoding="utf-8") == before_mkt, "dry-run 写穿了 marketplace 清单"
    config_after = (cli_dir / "config.json").read_text(encoding="utf-8") if (cli_dir / "config.json").exists() else None
    assert config_after == before_config, "dry-run 写穿了 config.json"

    # 无新增 .bak-<ts> 文件——文件数断言已覆盖（bak 会改变文件数），
    # 这里补充断言 marketplace 相关无 bak 泄漏
    assert not list((zcode(home) / "cli" / "plugins" / "marketplaces").rglob("*.bak-*")), \
        "dry-run 在 marketplace 目录留下 .bak 残留"


def test_manifest_missing_skips_marketplace_injection(sandbox, tmp_path):
    """防御分支：源树缺 .claude-plugin/marketplace.json 时安装仍成功、图标跳过。

    injectIconMarketplace 对缺失清单只告警不中断（图标层失败不伤功能层）。
    """
    env, home = sandbox
    src = make_source(tmp_path, drop_icon_manifest=True)

    proc = run_installer(src, env, "--targets", "zcode")
    assert proc.returncode == 0, "缺清单时安装仍应成功（图标层可失败）：%s" % (proc.stderr or proc.stdout)[-500:]
    assert known_entries(home) == 0, "缺清单时不应注入 marketplace"
    assert installed_entries(home, PLUGIN_ID) == 1, "功能层注册不受图标层影响"


# ===========================================================================
# C1（2026-11-26 复审）：卸载不得静默删除含用户文件的备份
#
# 抓的破坏：`--uninstall --zcode` 无 --purge 时无条件 rmSync
# `skills/zcode-expert-system.bak-*`。备份是安装时 rename 出来的**旧技能
# 目录**，里面可能有用户自己写的文件；无条件删除等于「卸个插件顺手销毁
# 用户数据」，而且真实模式经 act() 静默执行、连一行日志都没有。
#
# 口径：与安装侧共用一个 hasUserFiles 判定——空备份才自动删，含用户文件
# 的保留并打印路径；只有显式 --purge 才连同用户文件一起删。
# ===========================================================================

def _seed_user_file_in_backup(sandbox, tmp_path):
    """安装 → 往技能目录塞用户文件 → 重装（生成含用户文件的备份）。

    返回 (src, env, home, 备份目录, 用户文件)。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env).returncode == 0, "首次安装应成功"

    deployed = zcode(home) / "skills" / "zcode-expert-system"
    user_note = deployed / "我的笔记.md"
    user_note.write_text("用户自建内容，不许被卸载删掉\n", encoding="utf-8")

    proc = run_installer(src, env)
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-800:]

    baks = [p for p in (zcode(home) / "skills").glob("zcode-expert-system.bak-*")]
    assert len(baks) == 1, "重装后应恰好留下一个备份目录，实际：%s" % baks
    bak = baks[0]
    assert (bak / "我的笔记.md").is_file(), "备份里没有用户文件——夹具不成立"
    return src, env, home, bak, bak / "我的笔记.md"


def test_uninstall_keeps_backup_with_user_files(sandbox, tmp_path):
    """`--uninstall --zcode`（无 --purge）必须保留含用户文件的备份。"""
    src, env, home, bak, user_note = _seed_user_file_in_backup(sandbox, tmp_path)

    proc = subprocess.run(
        ["node", str(src / "scripts" / "install.js"), "--uninstall", "--zcode"],
        env=env, capture_output=True, text=True, timeout=120, cwd=str(src),
        encoding="utf-8", errors="replace")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-800:]

    assert bak.exists(), "卸载删掉了含用户文件的备份目录（数据销毁）"
    assert user_note.is_file(), "卸载删掉了备份里的用户文件"
    assert "用户自建内容" in user_note.read_text(encoding="utf-8")
    # 保留必须是可见事实：路径要打印出来，用户才知道去清
    assert "保留" in out and bak.name in out, (
        "保留备份未在日志中明确列出路径：%s" % out[-800:])


def test_uninstall_purge_deletes_backup_with_user_files(sandbox, tmp_path):
    """`--uninstall --zcode --purge` 才允许删除含用户文件的备份。"""
    src, env, home, bak, user_note = _seed_user_file_in_backup(sandbox, tmp_path)

    proc = subprocess.run(
        ["node", str(src / "scripts" / "install.js"),
         "--uninstall", "--zcode", "--purge"],
        env=env, capture_output=True, text=True, timeout=120, cwd=str(src),
        encoding="utf-8", errors="replace")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-800:]

    assert not bak.exists(), "--purge 未删除备份目录：%s" % bak
    assert not user_note.exists(), "--purge 后用户文件仍残留"


def test_uninstall_deletes_empty_backup_without_purge(sandbox, tmp_path):
    """双向反例：只含插件产物的备份（无用户文件），无 --purge 也应清掉。

    轮 15 起判定升级为**内容级**：这里必须造一份「与安装源逐文件一致」的
    备份（直接复制部署出的技能目录）。旧夹具手写了 `旧版技能说明` / `{}`
    这类与源不同的内容——按新口径那属于用户原地修改，应当保留。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env).returncode == 0

    # 模拟一次中断/历史遗留的备份：内容是插件自己的产物（逐文件与源一致）
    deployed = zcode(home) / "skills" / "zcode-expert-system"
    bak = zcode(home) / "skills" / "zcode-expert-system.bak-1000"
    shutil.copytree(deployed, bak)

    proc = subprocess.run(
        ["node", str(src / "scripts" / "install.js"), "--uninstall", "--zcode"],
        env=env, capture_output=True, text=True, timeout=120, cwd=str(src),
        encoding="utf-8", errors="replace")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-800:]
    assert not bak.exists(), "只含插件产物的备份未被清理：%s" % bak


def test_uninstall_purge_with_domains_keeps_registry(sandbox, tmp_path):
    """P2-3：--purge + --domains 组合只清选中域，不删整份注册表。

    抓的破坏：5d PURGE 分支无条件 rmSync 整个 expert-system/ 目录，把
    installed-domains.json 注册表一并删掉——即使 --domains 指定了部分卸载，
    其他域的注册表记录也被静默清除，守卫/重装按全量兼容误判。
    修复口径：--domains 非空时 5d 跳过删整份注册表，只删该域数据。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    # 全量安装（注册表记住全部 32 域）
    first = run_installer(src, env)
    assert first.returncode == 0, (first.stderr or first.stdout)[-800:]

    reg = zcode(home) / "expert-system" / "installed-domains.json"
    assert reg.is_file(), "全量安装后注册表缺失——夹具不成立"
    before = read_json(reg)["domains"]
    assert len(before) > 1, "全量安装注册表应含多域，实际：%s" % before

    # --purge + --domains 部分卸载：只清 frontend-client 域
    proc = subprocess.run(
        ["node", str(src / "scripts" / "install.js"),
         "--uninstall", "--zcode", "--purge",
         "--domains", "frontend-client"],
        env=env, capture_output=True, text=True, timeout=120, cwd=str(src),
        encoding="utf-8", errors="replace")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-800:]

    # 注册表必须仍在（不得被 5d PURGE 整份删除）
    assert reg.is_file(), (
        "P2-3：--purge + --domains 删掉了整份注册表（其他域记录丢失）")
    after = read_json(reg)["domains"]
    # frontend-client 域应被移除，其他域保留
    assert "frontend-client" not in after, (
        "P2-3：选中域 frontend-client 未从注册表移除：%s" % after)
    kept = [d for d in before if d != "frontend-client"]
    assert set(after) == set(kept), (
        "P2-3：注册表未按「保留其他域」重建：before=%s after=%s" % (before, after))
    # 提示日志必须说明「仅清选中域」
    assert "仅清选中域" in out or "保留其他域" in out, (
        "P2-3：未打印「仅清选中域，保留其他域注册表」提示：%s" % out[-800:])


# ===========================================================================
# v3.2.5 部署完整性校验：运行时组件缺一不可，缺失必须报错（不得只警告）
#
# 抓的破坏：v3.2.4 及以前安装器只校验 agents 数量。`scripts/workflow_check.py`
# 缺失（/wf:* 命令的机械核对入口）、`config/categories.json` 的 description
# 缺项（类目语义画像失效）、`templates/` `references/` 未随包分发时，
# 安装器仍然打印「部署完成」——用户拿到的是一个跑不起来的插件。
# ===========================================================================

RUNTIME_FILES = (
    "scripts/workflow_check.py",
    "config/categories.json",
    "config/experts.json",
    "config/workflow.json",
    "SKILL.md",
    "zcode_dev_workflow.py",
    "zcode_expert_system.py",
    "skill_entry.py",
)
# P4（T-2.6）：技能目录默认不嵌 agents/ 副本，故 agents 不在运行时组件清单。
RUNTIME_DIRS = ("templates", "references", "commands")


def assert_runtime_components(root, host):
    """断言部署副本带齐全部运行时组件，且 32 类 description 可读。"""
    missing = [rel for rel in RUNTIME_FILES + RUNTIME_DIRS
               if not (root / rel).exists()]
    assert not missing, "%s 部署副本缺运行时组件：%s（%s）" % (host, missing, root)
    cats = json.loads((root / "config" / "categories.json").read_text(encoding="utf-8"))
    assert len(cats) == 32, "%s 的 categories.json 分类数为 %d（应为 32）" % (host, len(cats))
    no_desc = [k for k, v in cats.items()
               if not str((v or {}).get("description") or "").strip()]
    assert not no_desc, "%s 的 categories.json 有分类缺 description：%s" % (host, no_desc)


def test_zcode_deployed_skill_has_runtime_components(sandbox, tmp_path):
    """ZCode 安装后，技能目录与插件缓存技能都必须带齐运行时组件。"""
    env, home = sandbox
    src = make_source(tmp_path)
    proc = run_installer(src, env, "--targets", "zcode")
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-800:]

    assert_runtime_components(zcode(home) / "skills" / "zcode-expert-system", "ZCode 技能目录")
    cache_skill = (zcode(home) / "cli" / "plugins" / "cache" / "zcode-plugins-official"
                   / "zcode-expert-system")
    versions = [p for p in cache_skill.iterdir() if p.is_dir()] if cache_skill.exists() else []
    assert versions, "插件缓存未生成版本目录：%s" % cache_skill
    assert_runtime_components(versions[0] / "skills" / "zcode-expert-system",
                              "ZCode 插件缓存技能")

    assert "部署校验通过" in (proc.stdout + proc.stderr), (
        "安装器未打印部署校验结论——校验可能没接上")


def test_missing_workflow_check_fails_before_touching_disk(sandbox, tmp_path):
    """源树缺 scripts/workflow_check.py 时预检必须 fail-closed 且零写入。"""
    env, home = sandbox
    src = make_source(tmp_path)
    (src / "scripts" / "workflow_check.py").unlink()

    proc = run_installer(src, env, "--targets", "zcode")
    assert proc.returncode != 0, "缺 workflow_check.py 应当失败，实际 rc=0"
    out = proc.stdout + proc.stderr
    assert "workflow_check.py" in out, "失败原因未指出缺失组件：%s" % out[-400:]
    assert "部署完成" not in out, "缺组件仍打印「部署完成」——静默成功"
    leftovers = [p for p in zcode(home).rglob("*") if p.is_file()]
    assert not leftovers, "预检失败后仍留下 %d 个文件" % len(leftovers)


def test_missing_category_description_fails_install(sandbox, tmp_path):
    """32 类 description 缺项必须在预检阶段拦下（类目画像会失效）。"""
    env, home = sandbox
    src = make_source(tmp_path)
    cats_path = src / "config" / "categories.json"
    cats = json.loads(cats_path.read_text(encoding="utf-8"))
    cats["frontend-client"].pop("description", None)
    cats_path.write_text(json.dumps(cats, ensure_ascii=False), encoding="utf-8")

    proc = run_installer(src, env, "--targets", "zcode")
    assert proc.returncode != 0, "description 缺项应当失败，实际 rc=0"
    assert "description" in (proc.stdout + proc.stderr), "未指出 description 缺失"
    leftovers = [p for p in zcode(home).rglob("*") if p.is_file()]
    assert not leftovers, "预检失败后仍留下 %d 个文件（半毁）" % len(leftovers)


# ===========================================================================
# T-6.2 §6.2.1：按领域安装（p5）
#   只装 frontend-client（1 manager + 8 expert = 9 个 agent）；
#   双清单 D-2：deployed-agents.json 每项带 domain，installed-domains.json
#   精确记录本次领域。
# ===========================================================================

def test_install_subset_domains(sandbox, tmp_path):
    """§6.2.1：install(['zcode'], ['frontend-client']) 只部署该领域的 9 个 agent。"""
    env, home = sandbox
    src = make_source(tmp_path)
    proc = run_installer(src, env, "--targets", "zcode", "--domains", "frontend-client")
    assert proc.returncode == 0, (proc.stderr or proc.stdout)[-800:]

    agents_dir = zcode(home) / "agents"
    on_disk = {p.name for p in agents_dir.glob("*.md")}
    expect = {"manager-frontend-client.md"} | {
        f"{eid}.md" for eid in (
            "expert-engineering-desktop-app-engineer",
            "expert-engineering-frontend-developer",
            "expert-engineering-i18n-engineer",
            "expert-engineering-mobile-app-builder",
            "expert-engineering-mobile-release-engineer",
            "expert-engineering-senior-developer",
            "expert-engineering-webassembly-engineer",
            "expert-engineering-wechat-mini-program-developer",
        )
    }
    assert on_disk == expect, (
        f"frontend-client 应恰 9 个 agent，实际 {len(on_disk)} 个："
        f"{sorted(on_disk)}")

    # deployed-agents.json 每项带 domain，且全部属于 frontend-client
    manifest = zcode(home) / "expert-system" / "deployed-agents.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    entries = data["agents"]
    assert len(entries) == 9, f"deployed-agents.json 应 9 项，实际 {len(entries)}"
    for e in entries:
        assert e.get("domain") == "frontend-client", e
    assert {e["file"] for e in entries} == expect

    # installed-domains.json 精确记录本次领域（D-2 契约）
    reg_path = zcode(home) / "expert-system" / "installed-domains.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8"))
    assert reg["domains"] == ["frontend-client"], reg


def test_upgrade_full_to_subset(sandbox, tmp_path):
    """§6.2.3（M9 跨宿主升级）：老全量装→新仅装 frontend-client，26 域 agent 被清。

    模拟老用户（v3.3.1 无 installed-domains.json 注册表）升级：
    第一次全量装后人为删除注册表（老版本无此文件），再按领域子集装。
    注册表缺失（文件不存在）→ loadInstalledDomains 返回 []（空集，非 null）
    → 保留集=本次选择{frontend-client}，旧全量中未选领域的 26 域 agent
    被当作 stale 清理。

    注：P1-14 修复后「注册表损坏/unknown（null）」改走 fail-closed 保留全集，
    与「文件缺失（[]）」是两条不同路径——本用例守的是后者。
    """
    env, home = sandbox
    src = make_source(tmp_path)

    # 第一步：全量装（domains=null 全量兼容，会写注册表全量 32 域）
    assert run_installer(src, env, "--targets", "zcode").returncode == 0
    before = {p.name for p in (zcode(home) / "agents").glob("*.md")}
    assert len(before) >= 300, f"全量装应产生数百 agent，实际 {len(before)}"

    # 模拟老版本 v3.3.1：没有 installed-domains.json 注册表
    reg_path = zcode(home) / "expert-system" / "installed-domains.json"
    assert reg_path.exists()
    reg_path.unlink()

    # 第二步：仅装 frontend-client，注册表缺失→保留集=本次选择
    proc = run_installer(src, env, "--targets", "zcode", "--domains", "frontend-client")
    assert proc.returncode == 0, (proc.stderr or proc.stdout)[-800:]

    after = {p.name for p in (zcode(home) / "agents").glob("*.md")}
    expect = {"manager-frontend-client.md"} | {
        f"{eid}.md" for eid in (
            "expert-engineering-desktop-app-engineer",
            "expert-engineering-frontend-developer",
            "expert-engineering-i18n-engineer",
            "expert-engineering-mobile-app-builder",
            "expert-engineering-mobile-release-engineer",
            "expert-engineering-senior-developer",
            "expert-engineering-webassembly-engineer",
            "expert-engineering-wechat-mini-program-developer",
        )
    }
    assert after == expect, (
        f"子集升级后应只剩 frontend-client 的 9 个 agent，实际 {len(after)} 个："
        f"{sorted(after)}")

    # deployed-agents.json 只剩 9 项，均带 domain=frontend-client
    manifest = zcode(home) / "expert-system" / "deployed-agents.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    entries = data["agents"]
    assert len(entries) == 9, f"deployed-agents.json 应 9 项，实际 {len(entries)}"
    assert all(e.get("domain") == "frontend-client" for e in entries)

    # installed-domains.json 重建为 ['frontend-client']
    reg = json.loads(reg_path.read_text(encoding="utf-8"))
    assert reg["domains"] == ["frontend-client"], reg


# ===========================================================================
# P0-1 回归：hooks/ 必须整目录部署，不能只复制 hooks.json
#
# 工作区版曾在 hooks 复制循环里写 `if (file !== 'hooks.json') continue;`，
# 而 hooks.json 引用的 guard-dispatch.mjs / prepend-global-rules-reminder.mjs
# 全部不落地 → 新装机器上守卫静默失效。下面用安装器导出的纯函数断言，
# 不执行安装器本体（ZCODE_INSTALL_TEST_MODE=1 只加载模块、不跑 main）。
# ===========================================================================

def _installer_pure(expr):
    """加载安装器模块并执行纯函数表达式，返回 JSON 结果。

    安装脚本末尾有测试钩子：`ZCODE_INSTALL_TEST_MODE=1` 时 require 不自动
    执行 main()，因此这里只加载模块、不触碰任何用户目录。真实安装/卸载
    仍由既有沙箱用例覆盖。
    """
    env = dict(os.environ)
    env["ZCODE_INSTALL_TEST_MODE"] = "1"
    code = (
        "process.env.ZCODE_INSTALL_TEST_MODE = '1';"
        "const m = require(%s);"
        "process.stdout.write('@@RESULT@@' + JSON.stringify(%s));"
    ) % (json.dumps(str(INSTALLER)), expr)
    proc = subprocess.run(
        ["node", "-e", code], env=env, capture_output=True, text=True,
        timeout=60, cwd=str(PROJECT_ROOT), encoding="utf-8", errors="replace")
    assert proc.returncode == 0, (
        "加载安装器纯函数失败：%s" % (proc.stderr or proc.stdout)[-800:])
    marker = "@@RESULT@@"
    idx = proc.stdout.rfind(marker)
    assert idx >= 0, "纯函数未输出结果：%s" % proc.stdout[-500:]
    return json.loads(proc.stdout[idx + len(marker):])


def test_select_hook_files_copies_mjs():
    """应复制的 hooks 文件必须含 hooks.json 与两个 .mjs（守卫三件套）。

    2026-12-07：claude-hooks.json / qoder-hooks.json 已随「仅适配 ZCode」
    从仓库物理删除，黑名单机制不再需要——本用例改为只锁「三件套必选中」。
    """
    selected = _installer_pure(
        "m.selectHookFiles(['hooks.json', 'guard-dispatch.mjs', "
        "'prepend-global-rules-reminder.mjs'])")
    assert "hooks.json" in selected
    assert "guard-dispatch.mjs" in selected, (
        "hooks.json 引用的 guard-dispatch.mjs 未进入复制集合——守卫不会落地")
    assert "prepend-global-rules-reminder.mjs" in selected, (
        "hooks.json 引用的 prepend-global-rules-reminder.mjs 未进入复制集合")


def test_select_hook_files_covers_actual_hooks_dir():
    """用仓库真实 hooks/ 目录驱动：三件套必须被选中。"""
    files = sorted(os.listdir(str(PROJECT_ROOT / "hooks")))
    selected = _installer_pure("m.selectHookFiles(%s)" % json.dumps(files))
    for required in ("hooks.json", "guard-dispatch.mjs",
                     "prepend-global-rules-reminder.mjs"):
        assert required in selected, "真实 hooks/ 目录里的 %s 不会被部署" % required


def test_check_hook_runtime_reports_missing_mjs(tmp_path):
    """只复制 hooks.json 的残缺部署必须被检出（缺两个 .mjs）。"""
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    (hooks / "hooks.json").write_text("{}", encoding="utf-8")

    missing = _installer_pure("m.checkHookRuntime(%s)" % json.dumps(str(tmp_path)))
    assert "hooks/guard-dispatch.mjs" in missing
    assert "hooks/prepend-global-rules-reminder.mjs" in missing
    assert "hooks/hooks.json" not in missing


def test_check_hook_runtime_ok_when_all_three_present(tmp_path):
    """三件套齐全时校验必须通过（不得误报）。"""
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    for name in ("hooks.json", "guard-dispatch.mjs",
                 "prepend-global-rules-reminder.mjs"):
        (hooks / name).write_text("", encoding="utf-8")

    assert _installer_pure(
        "m.checkHookRuntime(%s)" % json.dumps(str(tmp_path))) == []


def test_installer_no_longer_only_copies_hooks_json():
    """源码守卫：复制循环不得再按 hooks.json 名字过滤。"""
    src = INSTALLER.read_text(encoding="utf-8")
    assert "if (file !== 'hooks.json') continue" not in src, (
        "hooks 复制循环仍只认 hooks.json——.mjs 守卫不会落地")
    assert "selectHookFiles(fs.readdirSync(hooksSrc))" in src, (
        "hooks 复制循环未使用 selectHookFiles 纯函数")


def test_agent_expert_consistency_flags_orphan_expert_file(tmp_path):
    """agents/ 下的专家文件 id 不在 experts.json → 必须报出该文件名。"""
    agents = tmp_path / "agents"
    agents.mkdir()
    (agents / "expert-ghost-id.md").write_text(
        "---\nname: ghost\n---\n", encoding="utf-8")

    problems = _installer_pure(
        "m.checkAgentExpertConsistency(%s)" % json.dumps(str(tmp_path)))
    assert any("expert-ghost-id.md" in p for p in problems), problems


def test_agent_expert_consistency_repo_self_is_clean():
    """仓库自身 agents ↔ experts.json 一致 → 必须返回空。

    这条同时证明不会「331 个专家全误报」（id 自带 expert- 前缀，不得去前缀）。
    """
    assert _installer_pure(
        "m.checkAgentExpertConsistency(%s)" % json.dumps(str(PROJECT_ROOT))) == []


def test_detect_renamed_agent_matches_frontmatter_name():
    """源件与未管理磁盘件 frontmatter name 相同 → 判改名，返回改名件名。"""
    src_raw = '---\nname: "后端架构总经理"\ndescription: "d"\n---\nbody\n'
    disk = {
        "my-backend-manager.md": '---\nname: "后端架构总经理"\n---\nx\n',
        "other.md": '---\nname: "别人"\n---\ny\n',
    }
    hit = _installer_pure(
        "m.detectRenamedAgent({file:'manager-backend-architecture.md',"
        " sourceRaw:%s, unmanagedFiles:%s,"
        " readFile:(n)=>(%s)[n]})" % (
            json.dumps(src_raw), json.dumps(list(disk)), json.dumps(disk)))
    assert hit == "my-backend-manager.md", hit


def test_detect_renamed_agent_ignores_different_name():
    """name 不同（用户自建文件）→ 不判改名，不得阻止 heal。"""
    src_raw = '---\nname: "后端架构总经理"\n---\nbody\n'
    disk = {"my-helper.md": '---\nname: "我自己的助手"\n---\nz\n'}
    hit = _installer_pure(
        "m.detectRenamedAgent({file:'manager-backend-architecture.md',"
        " sourceRaw:%s, unmanagedFiles:%s,"
        " readFile:(n)=>(%s)[n]})" % (
            json.dumps(src_raw), json.dumps(list(disk)), json.dumps(disk)))
    assert hit is None, hit


def test_detect_renamed_agent_survives_unreadable_candidate():
    """候选文件读取抛错（并发删除/EISDIR/被占用）→ 按不是改名处理，不得炸安装器。"""
    src_raw = '---\nname: "manager-backend-architecture"\n---\nbody\n'
    hit = _installer_pure(
        "m.detectRenamedAgent({file:'manager-backend-architecture.md',"
        " sourceRaw:%s, unmanagedFiles:['gone.md'],"
        " readFile:()=>{throw new Error('ENOENT')}})" % json.dumps(src_raw))
    assert hit is None, hit


def test_agent_expert_consistency_empty_roster_reports_root_cause():
    """源码守卫：名单为空时只报一条根因，不得刷 331 条噪音。"""
    src = INSTALLER.read_text(encoding="utf-8")
    assert "experts 名单为空或不可读" in src, "缺「名单为空」根因提示"


# ===========================================================================
# P0-2 回归：安装不得删除「清单未记录」的未知归属 agent
#
# 工作区版曾遍历 ~/.zcode/agents/ 全部 .md，`agentFileDomain() === null`
# 即判陈旧删除——连用户自建的 my-helper.md 与其他插件投放的文件一起删。
# 删除集合必须限定为「上次 deployed-agents.json 记录过、本次不再部署」。
# ===========================================================================

def test_compute_stale_agents_keeps_unlisted_files():
    """目录里存在但清单未记录的文件一律保留（用户/其他插件）。"""
    stale = _installer_pure(
        "m.computeStaleAgents({existingDestFiles:['my-helper.md', "
        "'manager-other-plugin.md', 'expert-other.md'], selectedFiles:[], "
        "previousAgents:[], preserveDomains:[]})")
    assert stale == [], (
        "未记录文件被当陈旧删除：%s" % stale)


def test_compute_stale_agents_removes_recorded_unselected_domain():
    """清单记录过、本次不再部署、领域也不在保留集 → 陈旧。"""
    stale = _installer_pure(
        "m.computeStaleAgents({existingDestFiles:['manager-olddomain.md'], "
        "selectedFiles:[], previousAgents:['manager-olddomain.md'], "
        "preserveDomains:[]})")
    assert stale == ["manager-olddomain.md"], stale


def test_compute_stale_agents_keeps_recorded_preserved_domain():
    """清单记录过、但领域在保留集（注册表已装/本次选中）→ 保留。"""
    stale = _installer_pure(
        "m.computeStaleAgents({existingDestFiles:['manager-keptdomain.md'], "
        "selectedFiles:[], previousAgents:['manager-keptdomain.md'], "
        "preserveDomains:['keptdomain']})")
    assert stale == [], stale


def test_compute_stale_agents_keeps_files_deployed_this_run():
    """本次部署的文件永远不陈旧。"""
    stale = _installer_pure(
        "m.computeStaleAgents({existingDestFiles:['manager-fresh.md'], "
        "selectedFiles:['manager-fresh.md'], "
        "previousAgents:['manager-fresh.md'], preserveDomains:[]})")
    assert stale == [], stale


def test_compute_stale_agents_keeps_unresolvable_domain():
    """清单记录过但无法判定领域 → 保守保留（与 agentFileDomain 注释一致）。"""
    stale = _installer_pure(
        "m.computeStaleAgents({existingDestFiles:['weird-name.md'], "
        "selectedFiles:[], previousAgents:['weird-name.md'], "
        "preserveDomains:[]})")
    assert stale == [], stale


def test_installer_stale_uses_previous_manifest_only():
    """源码守卫：陈旧集合不得再按「目录全部 .md」直接判。"""
    src = INSTALLER.read_text(encoding="utf-8")
    assert "if (dom === null) return true; // 未知归属且本次未部署 → 陈旧" not in src
    assert "computeStaleAgents({" in src, "陈旧集合未走纯函数"


# ===========================================================================
# P0-2 返工（缺陷 A/B/C）：源已删除清理、清单幽灵、数量校验不误伤升级/改名
#
# 第一轮只做到「保留未知归属」，但丢了 HEAD 的「源已删除 → 清理」语义：
#   A. computeStaleAgents 缺 sourceSet → 全量安装 preserve 含全部 32 域，
#      源里删掉的 expert 永远被判保留；
#   B. 「源已删且磁盘也没有」的旧清单条目只进了空循环 → 幽灵永久化；
#   C. 数量校验用源树 expected vs 清单 actual 严格相等 → 正式移除专家后
#      升级、用户改名 agent 后子集安装都会 exit(1)，且清单失败前不重写。
# ===========================================================================

def test_compute_stale_agents_removes_source_deleted_recorded():
    """清单记录过、源里已删 → 陈旧，即使领域仍在保留集（HEAD 语义）。"""
    stale = _installer_pure(
        "m.computeStaleAgents({existingDestFiles:['manager-olddomain.md'], "
        "selectedFiles:[], previousAgents:['manager-olddomain.md'], "
        "preserveDomains:['olddomain'], sourceSet:['manager-keptdomain.md']})")
    assert stale == ["manager-olddomain.md"], (
        "源已删但领域在保留集时未清理（全量安装 preserve 含全部 32 域，"
        "该专家会永久残留）：%s" % stale)


def test_compute_stale_agents_keeps_source_deleted_unrecorded():
    """源里没有、清单也没记录 → 用户/其他插件文件，必须保留。"""
    stale = _installer_pure(
        "m.computeStaleAgents({existingDestFiles:['my-helper.md'], "
        "selectedFiles:[], previousAgents:[], preserveDomains:[], "
        "sourceSet:['manager-x.md']})")
    assert stale == [], stale


def test_compute_ghost_agents_detects_manifest_phantoms():
    """清单记录过、源已删、磁盘也不存在 → 幽灵，必须从清单剔除。"""
    ghosts = _installer_pure(
        "m.computeGhostAgents({previousAgents:['expert-ghost.md', "
        "'manager-kept.md', 'manager-user.md'], "
        "sourceSet:['manager-kept.md'], "
        "existingDestFiles:['manager-user.md']})")
    assert ghosts == ["expert-ghost.md"], ghosts


def test_installer_ghosts_removed_from_manifest(sandbox, tmp_path):
    """重装后 deployed-agents.json 不得保留「源已删且磁盘不存在」的幽灵。"""
    env, home = sandbox
    src = make_source(tmp_path)
    first = run_installer(src, env)
    assert first.returncode == 0, (first.stderr or first.stdout)[-800:]

    manifest_file = zcode(home) / "expert-system" / "deployed-agents.json"
    data = json.loads(manifest_file.read_text(encoding="utf-8"))
    ghost = "expert-ghost-never-existed.md"
    data["agents"].append({"file": ghost, "domain": "business-support"})
    manifest_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    second = run_installer(src, env)
    assert second.returncode == 0, (second.stderr or second.stdout)[-800:]
    files = {e["file"] if isinstance(e, dict) else e
             for e in json.loads(manifest_file.read_text(encoding="utf-8"))["agents"]}
    assert ghost not in files, "幽灵条目仍在清单中：%s" % ghost


def test_installer_removes_agent_deleted_from_source(sandbox, tmp_path):
    """源里删掉的 agent 重装后必须从用户级目录与清单中清理（HEAD 语义）。

    复现真实路径：先全量装 32 域（注册表记住全部领域），源里删掉一个
    frontend 专家，再做 backend 子集安装——frontend 不在本次选择、但
    注册表仍判「已装」，旧实现会因 preserveDomains 含 frontend 而保留。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    first = run_installer(src, env)
    assert first.returncode == 0, (first.stderr or first.stdout)[-800:]

    victim = "expert-engineering-frontend-developer.md"
    assert (zcode(home) / "agents" / victim).exists()
    (src / "agents" / victim).unlink()

    # 只选 backend：preflight 只核对选中领域，不会被删掉的 frontend 源文件拦住
    second = run_installer(src, env, "--targets", "zcode",
                           "--domains", "backend-architecture")
    assert second.returncode == 0, (second.stderr or second.stdout)[-800:]
    assert not (zcode(home) / "agents" / victim).exists(), (
        "源已删除的 agent 仍留在用户级目录（全量安装 preserve 含全部领域，"
        "源删除语义失效）")
    manifest = json.loads(
        (zcode(home) / "expert-system" / "deployed-agents.json")
        .read_text(encoding="utf-8"))
    files = {e["file"] if isinstance(e, dict) else e for e in manifest["agents"]}
    assert victim not in files, "源已删除的 agent 仍留在清单"


def test_subset_install_tolerates_renamed_previous_agent(sandbox, tmp_path):
    """用户改名已装 agent 后再做子集安装，不得因数量校验 exit(1)。

    修复前：expected 按源树算、actual 按清单扫描算；改名后 original 不在
    磁盘、新名不在清单 → actual 少 1 → `actual !== expected` → exit(1)。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    r1 = run_installer(src, env, "--targets", "zcode",
                       "--domains", "frontend-client,backend-architecture")
    assert r1.returncode == 0, (r1.stderr or r1.stdout)[-800:]

    agents_dir = zcode(home) / "agents"
    original = agents_dir / "manager-backend-architecture.md"
    assert original.exists()
    original.rename(agents_dir / "my-backend-manager.md")

    r2 = run_installer(src, env, "--targets", "zcode", "--domains", "frontend-client")
    assert r2.returncode == 0, (
        "改名后被数量校验误杀（exit != 0）：%s" % (r2.stderr or r2.stdout)[-800:])
    assert (agents_dir / "my-backend-manager.md").exists(), "用户改名的文件被删"
    # P2：改名后原名不得被 heal 自愈复活（否则磁盘两份、清单与实际不符）
    assert not original.exists(), (
        "改名后原名被自愈补拷复活，磁盘出现重复 agent：%s"
        % sorted(p.name for p in agents_dir.glob("manager-backend*")))
    manifest = json.loads(
        (zcode(home) / "expert-system" / "deployed-agents.json").read_text(
            encoding="utf-8"))
    assert "manager-backend-architecture.md" not in [
        e["file"] for e in manifest.get("agents", [])], (
        "改名前的原名仍留在清单里：%s" % manifest)


def test_missing_hook_runtime_fails_before_touching_disk(sandbox, tmp_path):
    """源树缺 hooks .mjs 时必须在删旧缓存前失败（P0-1 加固）。"""
    env, home = sandbox
    src = make_source(tmp_path)
    ok = run_installer(src, env)
    assert ok.returncode == 0, (ok.stderr or ok.stdout)[-800:]

    before = sorted(zcode(home).rglob("guard-dispatch.mjs"))
    assert before, "首次安装未部署 guard-dispatch.mjs"

    (src / "hooks" / "guard-dispatch.mjs").unlink()
    proc = run_installer(src, env)
    assert proc.returncode != 0, "源树缺 hook 运行时文件仍安装成功"
    combined = proc.stdout + proc.stderr
    assert "guard-dispatch.mjs" in combined, combined[-800:]
    after = sorted(zcode(home).rglob("guard-dispatch.mjs"))
    assert after == before, (
        "预检失败前已删除旧部署的 hook 运行时：before=%s after=%s"
        % (before, after))


# ===========================================================================
# P0-2-C 返工（第三轮）：数量校验必须做**集合比较**
#
# 修前 install.js 只并排打印 expectedSet.size 与 managedOnDisk.length，从不
# 相减：保留域里少一个 agent（managedOnDisk=27 / expectedSet=28）仍 rc=0，
# 清单与注册表继续宣称该域完整——数量封装成了状态，校验退化为存在性。
# ===========================================================================

def test_subset_install_self_heals_missing_preserved_agent(sandbox, tmp_path):
    """保留域 agent 磁盘缺失但源树仍在 → 重装自动补拷，rc=0。"""
    env, home = sandbox
    src = make_source(tmp_path)
    first = run_installer(src, env, "--targets", "zcode",
                          "--domains", "frontend-client,backend-architecture")
    assert first.returncode == 0, (first.stderr or first.stdout)[-800:]

    victim = "manager-backend-architecture.md"
    victim_path = zcode(home) / "agents" / victim
    assert victim_path.exists()
    victim_path.unlink()

    second = run_installer(src, env, "--targets", "zcode",
                           "--domains", "frontend-client")
    assert second.returncode == 0, (
        "保留域缺 agent 未被自愈反而失败：%s"
        % (second.stderr or second.stdout)[-800:])
    combined = second.stdout + second.stderr
    assert victim_path.exists(), "保留域缺失 agent 未补拷回来"
    assert "自愈" in combined, "补拷未留自愈提示：%s" % combined[-800:]


def test_subset_install_drops_source_deleted_preserved_agent(sandbox, tmp_path):
    """保留域 agent 磁盘缺失且源树也没有 → WARN + 清单剔除，rc=0。"""
    env, home = sandbox
    src = make_source(tmp_path)
    first = run_installer(src, env, "--targets", "zcode",
                          "--domains", "frontend-client,backend-architecture")
    assert first.returncode == 0, (first.stderr or first.stdout)[-800:]

    victim = "manager-backend-architecture.md"
    (zcode(home) / "agents" / victim).unlink()
    (src / "agents" / victim).unlink()

    second = run_installer(src, env, "--targets", "zcode",
                           "--domains", "frontend-client")
    assert second.returncode == 0, (second.stderr or second.stdout)[-800:]
    combined = second.stdout + second.stderr
    assert "源树已删" in combined and victim in combined, combined[-800:]
    manifest = json.loads(
        (zcode(home) / "expert-system" / "deployed-agents.json")
        .read_text(encoding="utf-8"))
    files = {e["file"] if isinstance(e, dict) else e for e in manifest["agents"]}
    assert victim not in files, "源已删条目仍被清单宣称：%s" % victim


def test_selected_agent_missing_everywhere_is_fatal():
    """本次 selected 缺失且源树也没有 → 分类为 fatal（安装器据此 exit(1)）。

    该状态经 CLI 不可达（selected 本身由源树推导），所以用纯函数钉住分类：
    分类为 fatal 后，install() 的重合校验既会走 fatal 分支 exit(1)，也会被
    "selectedFiles 必须全部落地" 的硬断言兜住。
    """
    res = _installer_pure(
        "m.reconcileManagedAgents({expectedManaged:['expert-gone.md'], "
        "sourceSet:[], diskSet:[], selectedFiles:['expert-gone.md']})")
    assert res["fatal"] == ["expert-gone.md"], res
    assert res["heal"] == [] and res["drop"] == [], res


def test_user_renamed_agent_not_counted_as_missing():
    """用户改名文件（领域不可判定）不得进入预期管理集，更不得被判缺失。"""
    res = _installer_pure(
        "m.computeExpectedManagedAgents({"
        "previousAgents:['my-backend-manager.md'], selectedFiles:[], "
        "preserveDomains:['backend-architecture']})")
    assert res == [], res


# ===========================================================================
# P1-15（2026-12-06）：宿主全局配置原子写 + JSON.parse 保护
#
# 抓的破坏：readInstalledPlugins 对损坏 JSON 无 try → 解析失败抛异常，
# install() 在文件已落盘后抛错留半装；writeInstalledPlugins 非原子写 →
# 写一半崩溃损坏宿主全插件注册表（installed_plugins.json）。
# ===========================================================================

def test_read_installed_plugins_corrupt_json_returns_null(tmp_path):
    """复核修正：损坏 JSON 必须返回 null 让调用方中止，不得按空表处理。

    空表会被安装侧 upsert 后写回，只含本插件 → 宿主里其他所有插件的
    注册条目被清空（数据丢失）。原 P1-15 断言「返回空表」正是该缺陷，
    现改为 null，并顺带断言只读函数不改动损坏文件。
    """
    f = tmp_path / "installed_plugins.json"
    original = "{ this is not valid json "
    f.write_text(original, encoding="utf-8")

    res = _installer_pure(
        "m.readInstalledPlugins(%s)" % json.dumps(str(f)))
    assert res is None, (
        "损坏注册表必须返回 null（调用方中止）；返回 %r 会被写回并清空其他插件" % (res,))
    assert f.read_text(encoding="utf-8") == original, (
        "readInstalledPlugins 是只读函数，不得改写损坏的注册表文件")


def test_read_installed_plugins_missing_file_returns_empty(tmp_path):
    """P1-15 双向：文件不存在 → 空注册表（既有行为，不得回归）。"""
    res = _installer_pure(
        "m.readInstalledPlugins(%s)" % json.dumps(str(tmp_path / "nope.json")))
    assert res == {"version": 1, "plugins": []}, res


def test_write_installed_plugins_atomic_no_tmp_residue(tmp_path):
    """P1-15：原子写——目标内容正确且不留 .tmp-* 残留。"""
    f = tmp_path / "installed_plugins.json"
    payload = {"version": 1, "plugins": [{"id": "x@y"}]}

    res = _installer_pure(
        "(function(){ m.writeInstalledPlugins(%s, %s); "
        "const fs=require('fs'); const dir=%s; "
        "return { leftovers: fs.readdirSync(dir).filter("
        "n=>n.indexOf('.tmp-')>=0), "
        "content: JSON.parse(fs.readFileSync(%s,'utf8')) }; })()"
        % (json.dumps(str(f)), json.dumps(payload),
           json.dumps(str(tmp_path)), json.dumps(str(f))))
    assert res["leftovers"] == [], (
        "原子写后残留临时文件：%s" % res["leftovers"])
    assert res["content"] == payload, res["content"]


# ===========================================================================
# P1-14（2026-12-06）：注册表损坏/缺失当"无需保留" → 静默清掉已装领域
#
# 抓的破坏：registryDomains 读不出（null/异常）当空集 → preserveDomains
# 只剩 selectedSet → `install --domains X` 静默删其他 31 域。
# 修复口径：
#   - 注册表存在但损坏（解析失败/结构异常）或 host=unknown → fail-closed
#     保留全集 Object.keys(CATEGORIES)；
#   - 注册表文件缺失（老版本升级/首次安装）→ 空集，保留集=本次选择
#     （§6.2.3 升级语义，test_upgrade_full_to_subset 守）。
#
# 说明：preserveDomains 是 install() 主体内的局部变量，无法直接单测；
# 这里用源码守卫钉住 fail-closed 形态（与 test_installer_no_longer_only_
# copies_hooks_json 同风格），行为正确性由逻辑审查 + 既有子集安装用例兜底。
# ===========================================================================

def test_preserve_domains_fail_closed_on_corrupt_registry():
    """P1-14 源码守卫：注册表损坏/unknown 时保留集必须并入全部 CATEGORIES。"""
    src = INSTALLER.read_text(encoding="utf-8")
    assert "registryDomains === null && failClosed" in src, (
        "P1-14：preserveDomains 未对损坏注册表 fail-closed（会静默删其他领域）")
    assert "Object.keys(CATEGORIES)" in src
    assert "registryExisted = fs.existsSync(regFile)" in src, (
        "P1-14：未区分「文件缺失」与「文件损坏」，升级语义会被 fail-closed 破坏")
    # 旧破坏形态不得回归：null 被 `|| []` 吞成空集
    assert "installedDomains.detectHost()) || []" not in src, (
        "P1-14 回归：注册表读 null 被 `|| []` 吞成空集，preserveDomains 只剩本次选择")


# ===========================================================================
# P1-18（2026-12-06）：安装只清当前版本目录，旧版本残留使 MOUNTED 判定失真
#
# 抓的破坏：install() 只 removePath(pluginRoot)（含 version），旧版本子目录
# 里的 .mjs 残留 → guard pluginGuardFiles 枚举所有版本子目录 → doctor 仍报
# MOUNTED=true。修复：抽出纯函数 cleanOldVersionDirs(pluginBase, version)，
# 清理父目录下除当前 version 外的所有版本子目录；DRY_RUN 只打印不删。
# ===========================================================================

def test_clean_old_version_dirs_removes_stale_versions(tmp_path):
    """P1-18：旧版本目录必须被清理，当前 version 与非目录文件保留。"""
    base = tmp_path / "cache" / "zcode-expert-system"
    base.mkdir(parents=True)
    for name in ("3.0.0", "3.1.0", "3.2.0"):
        (base / name).mkdir()
        (base / name / "guard-dispatch.mjs").write_text("// old", encoding="utf-8")
    # 非目录条目（如说明文件）不应被误删
    (base / "README.txt").write_text("keep", encoding="utf-8")

    remaining = _installer_pure(
        "(() => { m.cleanOldVersionDirs(%s, '3.2.0');"
        " return require('fs').readdirSync(%s).sort(); })()"
        % (json.dumps(str(base)), json.dumps(str(base))))

    assert remaining == ["3.2.0", "README.txt"], (
        "P1-18：应只保留当前版本 3.2.0 与非目录文件，实际剩 %s" % remaining)
    assert not (base / "3.0.0").exists(), "P1-18：旧版本 3.0.0 未被清理"
    assert not (base / "3.1.0").exists(), "P1-18：旧版本 3.1.0 未被清理"


# ===========================================================================
# P1-17（2026-12-06，最小修复）：备份/回滚不对称，失败时留半装无提示
#
# 抓的破坏：verifyDeployment 失败直接 exit(1)，留「旧目录 .bak + 新目录半量」，
# 用户不知道 .bak 在哪、如何恢复。最小修复（不自动回滚）：失败时打印
# 「旧版本已备份为 .bak-<时间戳>；如需回滚请手工 rename 回去」。
# ===========================================================================

def test_verify_deployment_failure_hints_backup(tmp_path):
    """P1-17：部署校验失败时必须提示 .bak 备份位置与回滚方式。"""
    empty = tmp_path / "deploy"
    empty.mkdir()
    harness = (
        "process.env.ZCODE_INSTALL_TEST_MODE='1';"
        "const m=require(%s);"
        "const logs=[];const o=console.log;console.log=(...a)=>logs.push(a.join(' '));"
        "let code=null;process.exit=(c)=>{code=c;throw new Error('__EXIT__');};"
        "try{m.verifyDeployment(%s,'TEST',null,{});}"
        "catch(e){if(e.message!=='__EXIT__'){console.log=o;throw e;}}"
        "console.log=o;"
        "process.stdout.write('@@RESULT@@'+JSON.stringify({logs,code}));"
    ) % (json.dumps(str(INSTALLER)), json.dumps(str(empty)))
    env = dict(os.environ)
    env["ZCODE_INSTALL_TEST_MODE"] = "1"
    proc = subprocess.run(
        ["node", "-e", harness], env=env, capture_output=True, text=True,
        timeout=60, cwd=str(PROJECT_ROOT), encoding="utf-8", errors="replace")
    assert proc.returncode == 0, (
        "加载安装器校验失败分支失败：%s" % (proc.stderr or proc.stdout)[-800:])
    marker = "@@RESULT@@"
    idx = proc.stdout.rfind(marker)
    assert idx >= 0, "校验失败分支未输出结果：%s" % proc.stdout[-500:]
    data = json.loads(proc.stdout[idx + len(marker):])
    assert data["code"] == 1, "P1-17：校验失败应以 exit(1) 收场，实际 %s" % data["code"]
    joined = "\n".join(data["logs"])
    assert ".bak-" in joined, (
        "P1-17：失败提示未指出 .bak 备份位置：%s" % joined[-400:])
    assert "回滚" in joined, (
        "P1-17：失败提示未说明如何回滚：%s" % joined[-400:])


# ===========================================================================
# 复核回归（2026-12-07）：3 处修复的源码守卫
#
# 1. 注册表解析失败返回空表 → 安装侧 upsert 后写回只含本插件，清空宿主
#    其他插件注册（数据丢失）。修复：readInstalledPlugins 返回 null，
#    安装侧中止；卸载侧跳过注册清理（不写回）。
# 2. 旧版本目录在部署开始前被删光 → 拷贝/校验失败时新旧版本都没有，
#    无法回退。修复：cleanOldVersionDirs 移到 verifyDeployment 之后。
# 3. 安全契约文案写「中途失败则回滚」，实际实现是保留 .bak 由用户手工
#    rename（P1-17 口径）。文案必须与实现一致。
# ===========================================================================

def test_install_side_aborts_on_corrupt_registry():
    """复核回归：安装侧读到 null 必须 process.exit(1)，且先于任何写回。"""
    src = INSTALLER.read_text(encoding="utf-8")
    call = src.index("const installed = readInstalledPlugins(installedFile);")
    write_at = src.index("writeInstalledPlugins(installedFile, installed)", call)
    region = src[call:write_at]
    assert "if (installed === null)" in region, (
        "安装侧未检查 readInstalledPlugins 返回 null——损坏注册表仍会被写回覆盖")
    assert "process.exit(1)" in region, (
        "安装侧读到损坏注册表未中止（应为 process.exit(1)，不得继续 upsert）")
    assert region.index("if (installed === null)") < region.index("process.exit(1)")


def test_uninstall_side_skips_registry_write_on_corrupt_registry():
    """复核回归：卸载侧读到 null 必须跳过注册清理，null 分支内不得写回。"""
    src = INSTALLER.read_text(encoding="utf-8")
    first = src.index("const installed = readInstalledPlugins(installedFile);")
    call = src.index("const installed = readInstalledPlugins(installedFile);",
                     first + 1)
    write_at = src.index("writeInstalledPlugins(installedFile, installed)", call)
    write_end = write_at + len("writeInstalledPlugins(installedFile, installed)")
    region = src[call:write_end]
    assert "if (installed === null)" in region, (
        "卸载侧未检查 readInstalledPlugins 返回 null")
    null_at = region.index("if (installed === null)")
    else_at = region.index("} else {", null_at)
    null_branch = region[null_at:else_at]
    assert "跳过注册清理" in null_branch, (
        "卸载侧 null 分支未提示跳过注册清理")
    assert "writeInstalledPlugins" not in null_branch, (
        "卸载侧 null 分支不得写回注册表（会以空表覆盖宿主其他插件）")
    assert "writeInstalledPlugins" in region[else_at:], (
        "卸载侧 else 分支应保留正常移除逻辑")


def test_clean_old_version_dirs_runs_after_deploy_verification():
    """复核回归：旧版本目录清理必须在本次部署校验通过之后。"""
    src = INSTALLER.read_text(encoding="utf-8")
    verify_at = src.index("verifyDeployment(skillDest, 'ZCode 技能'")
    call_at = src.index("cleanOldVersionDirs(path.dirname(pluginRoot), version)")
    assert verify_at < call_at, (
        "cleanOldVersionDirs 仍在 verifyDeployment 之前执行——部署失败将无可回退旧版本")
    assert "cleanOldVersionDirs(pluginBase, version);" not in src, (
        "旧的提前清理调用仍在，旧版本目录会在部署开始前被删光")


def test_security_contract_documents_backup_retention_not_rollback():
    """复核回归：安全契约文案必须写「失败保留备份」，不得写「中途失败则回滚」。"""
    src = INSTALLER.read_text(encoding="utf-8")
    assert "删前备份、失败保留" in src
    assert "中途失败则**保留**" in src
    assert "不自动回滚" in src
    assert "中途失败则回滚" not in src, (
        "契约文案仍宣称自动回滚，与实际实现（保留 .bak 手工恢复）矛盾")
    assert "删前备份、成功才清" not in src


# ---------------------------------------------------------------------------
# 安全审计加固 A/B（2026-12-07，应用安全工程师独立发现）
# ---------------------------------------------------------------------------

def test_normalize_version_rejects_path_like_values():
    """加固 A：版本号必须是 x.y.z，含路径成分（.. / 分隔符）一律拒绝。

    攻击面：version 被拼进 pluginRoot 后交给 recursive 删除。若误填
    `3.4.0/../..`，删除目标会越出插件缓存目录。
    """
    ok = _installer_pure(
        "[m.normalizeVersion('3.4.0'), m.normalizeVersion('3.4.0-rc.1'),"
        " m.normalizeVersion(' 3.4.0 ')]")
    assert ok == ["3.4.0", "3.4.0-rc.1", "3.4.0"], ok

    bad = _installer_pure(
        "[m.normalizeVersion('3.4.0/../..'), m.normalizeVersion('../3.4.0'),"
        " m.normalizeVersion('3.4'), m.normalizeVersion(''),"
        " m.normalizeVersion(null), m.normalizeVersion('3.4.0\\\\..')]")
    assert bad == [None] * 6, bad


def test_is_within_dir_detects_escape():
    """加固 A 配套：.. 逃逸必须被识别。"""
    result = _installer_pure(
        "[m.isWithinDir('/a/b', '/a/b/c'), m.isWithinDir('/a/b', '/a/b'),"
        " m.isWithinDir('/a/b', '/a/b/../c'), m.isWithinDir('/a/b', '/a/c')]")
    assert result == [True, True, False, False], result


def test_is_safe_agent_file_name_rejects_path_components():
    """加固 B：清单里的 agent 文件名必须是无路径成分的 basename。

    攻击面：deployed-agents.json 的 file 字段被直接 path.join 后删除/归档；
    清单被改坏（含 .. 或分隔符）时可能触及 agents 目录之外。
    """
    good = _installer_pure(
        "[m.isSafeAgentFileName('manager-hr.md'), m.isSafeAgentFileName('expert-x.md')]")
    assert good == [True, True], good

    bad = _installer_pure(
        "[m.isSafeAgentFileName('../etc/passwd'), m.isSafeAgentFileName('a/b.md'),"
        " m.isSafeAgentFileName('a\\\\\\\\b.md'), m.isSafeAgentFileName('..'),"
        " m.isSafeAgentFileName('.'), m.isSafeAgentFileName(''),"
        " m.isSafeAgentFileName(null)]")
    assert bad == [False] * 7, bad


def test_uninstall_skips_unsafe_manifest_entries():
    """加固 B 集成：卸载循环必须先校验文件名，不得直接 path.join 使用。"""
    src = INSTALLER.read_text(encoding="utf-8")
    unsafe_at = src.index("if (!isSafeAgentFileName(name))")
    join_at = src.index("const target = path.join(agentsDest, name);")
    assert unsafe_at < join_at, (
        "isSafeAgentFileName 校验必须在 path.join(agentsDest, name) 之前")
    assert "越出 agents 目录" in src, "缺少路径包含性兜底断言"


def test_install_aborts_on_invalid_version():
    """加固 A 集成：非法版本号必须在任何删除之前 fail-closed 中止。"""
    src = INSTALLER.read_text(encoding="utf-8")
    norm_at = src.index("const version = normalizeVersion(rawVersion);")
    exit_at = src.index("已中止，未改动磁盘", norm_at)
    assert exit_at > norm_at
    # 安装流程里第一次 removePath 调用（`removePath(pluginRoot, '清理旧版本缓存')`）
    call_at = src.index("removePath(pluginRoot, '清理旧版本缓存')")
    assert norm_at < call_at, "版本校验晚于第一次删除——已造成破坏"


# ===========================================================================
# P1（2026-12-08）：部分卸载不得把路由资产整删（半残状态）
#
# 修前实测（dry-run）：`--uninstall --domains frontend-client` 只过滤 agents，
# 而插件缓存 / 独立技能目录 / /wf:* 命令 / 图标 marketplace / 插件注册
# 仍被无条件整删——保留域的 agents 还在，但路由技能与命令全没了。
# ===========================================================================

_PARTIAL_ASSETS = ("plugin_cache", "skill_dir", "commands", "registry",
                   "vendored")


def _partial_uninstall_snapshot(home):
    z = zcode(home)
    return {
        "plugin_cache": count_files(z / "cli" / "plugins" / "cache"),
        "skill_dir": count_files(z / "skills" / "zcode-expert-system"),
        "commands": count_files(z / "commands"),
        "registry": (z / "expert-system" / "installed-domains.json").is_file(),
        # vendored 技能装在插件缓存内；部分卸载保留缓存却按清单删技能会留下
        # 残缺缓存（P1 复核时发现的遗漏，已一并修）
        "vendored": count_files(z / "cli" / "plugins" / "cache") and sum(
            1 for p in (z / "cli" / "plugins" / "cache").rglob("SKILL.md")
            if "zes-" in str(p)),
    }


def test_partial_uninstall_keeps_routing_assets(sandbox, tmp_path):
    """部分卸载只动 agents/注册表，路由资产（缓存/技能/命令/注册）必须保留。"""
    env, home = sandbox
    src = make_source(tmp_path)
    first = run_installer(src, env)
    assert first.returncode == 0, (first.stderr or first.stdout)[-800:]

    before = _partial_uninstall_snapshot(home)
    assert before["plugin_cache"] > 0, "安装后插件缓存为空——夹具不成立"
    assert before["skill_dir"] > 0, "安装后技能目录为空——夹具不成立"
    assert before["commands"] > 0, "安装后命令目录为空——夹具不成立"
    assert before["registry"], "安装后注册表缺失——夹具不成立"

    proc = run_installer(src, env, "--uninstall", "--domains", "frontend-client")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-800:]

    after = _partial_uninstall_snapshot(home)
    for key in _PARTIAL_ASSETS:
        assert after[key] == before[key], (
            "部分卸载改动了 %s：before=%r after=%r\n%s"
            % (key, before[key], after[key], out[-600:]))
    # 必须明确告知「保留」，而不是静默
    assert "部分卸载：保留" in out, (
        "部分卸载未打印保留说明（用户无从判断状态）：%s" % out[-600:])


def test_full_uninstall_still_removes_routing_assets(sandbox, tmp_path):
    """全量卸载仍须删除路由资产（不得因部分卸载的改动而漏删）。"""
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env).returncode == 0

    before = _partial_uninstall_snapshot(home)
    assert before["plugin_cache"] > 0 and before["commands"] > 0

    proc = run_installer(src, env, "--uninstall")
    assert proc.returncode == 0, (proc.stderr or proc.stdout)[-800:]

    after = _partial_uninstall_snapshot(home)
    assert after["plugin_cache"] == 0, "全量卸载应删插件缓存"
    assert after["commands"] == 0, "全量卸载应删命令"
    # 技能目录含用户数据时会被改名保留（既有口径），故只断言原路径不再可用
    assert after["skill_dir"] == 0, "全量卸载应移走技能目录原路径"


def test_partial_uninstall_keeps_vendored_skills(sandbox, tmp_path):
    """部分卸载必须保留插件缓存内的 vendored 技能（不得留残缺缓存）。

    独立用例：显式构造 deployed-skills.json 与插件缓存里的 zes-* 技能，
    确保走的是「技能清单存在」分支——否则沿用空清单会静默通过。
    """
    env, home = sandbox
    src = make_source(tmp_path)
    assert run_installer(src, env).returncode == 0

    z = zcode(home)
    cache_root = z / "cli" / "plugins" / "cache"
    plugin_roots = [p for p in cache_root.rglob("zcode-expert-system")
                    if p.is_dir() and (p / "SKILL.md").is_file()]
    assert plugin_roots, "安装后未找到插件缓存根——夹具不成立"
    plugin_root = plugin_roots[0]

    # 造一个 vendored 技能 + 对应清单
    skill_dir = plugin_root / "skills" / "zes-tdd"
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text("v\n", encoding="utf-8")
    manifest = z / "expert-system" / "deployed-skills.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({"skills": ["zes-tdd"]}), encoding="utf-8")

    proc = run_installer(src, env, "--uninstall", "--domains", "frontend-client")
    assert proc.returncode == 0, (proc.stderr or proc.stdout)[-600:]

    assert skill_dir.is_dir(), (
        "部分卸载删掉了缓存内的 vendored 技能，留下残缺缓存（P1）")
    assert (skill_dir / "SKILL.md").is_file()
    assert manifest.is_file(), "部分卸载不应删除技能清单"
