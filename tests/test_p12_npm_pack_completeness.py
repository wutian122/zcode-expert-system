# -*- coding: utf-8 -*-
"""发布包完整性守卫（npm pack 产物必须含全部部署必需组件）。

背景：npm 3.2.2 发布后用户全局安装、`zcode-expert-system install` 报
「⚠️ 跳过 Claude Code 部署：.claude-plugin/plugin.json 不存在」——
根因是 package.json 的 files 白名单漏了 .claude-plugin/ 目录（同类问题
还漏过 install-claude-code.js/cc-uninstall.js/target-menu.js）。
npm 的 files 是白名单语义：没列的就不打包，漏一个文件就让部署链断裂，
而 install.js 静默跳过后仍打印「部署完成」，用户无从发现。

本测试守护红线：files 白名单覆盖——部署必需组件全部列入 files（或在
always-included 名单里），npm pack 产物逐项核对存在。v3.4.0 起仅 ZCode
部署链，Claude Code / Qoder 专用组件已随适配代码一并移除。
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PKG = PROJECT_ROOT / "package.json"

# 部署链必需的顶层组件（install.js 实际消费；v3.4.0 起仅 ZCode 部署链，
# Claude Code / Qoder 专用组件已随适配代码一并移除）
REQUIRED_PACKED = [
    ".claude-plugin/marketplace.json",
    ".zcode-plugin/plugin.json",
    "SKILL.md",
    "package.json",
    "zcode_dev_workflow.py",
    "zcode_expert_system.py",
    "skill_entry.py",
    "icon.png",
    "bin/cli.js",
    "config/categories.json",
    "config/experts.json",
    "config/workflow.json",
    "context/context-manager.py",
    "hooks/hooks.json",
    "hooks/prepend-global-rules-reminder.mjs",
    "scripts/install.js",
    "scripts/guard-mode.js",
    "scripts/openspec_engine.py",
    "scripts/workflow_check.py",
    "commands/wf/triage.md",
]


def _pkg_files():
    return json.loads(PKG.read_text(encoding="utf-8")).get("files", [])


def test_bin_entries_have_node_shebang():
    """bin 入口首行必须是 `#!/usr/bin/env node`（v3.4.1 实测事故）。

    背景：npm 在 Windows 上生成 .cmd shim 时靠 shebang 判断「这是 node 脚本」。
    缺 shebang 时 shim 写成 `"cli.js" %*`（无 node 前缀），Windows 改用
    WSH(Windows Script Host) 跑 ES5 —— 遇到模板字符串/const 等 ES6 语法
    直接弹「800A03EA 语法错误」，用户装完就跑不起来。

    这条测试锁死「有 bin 声明 = 对应文件有 shebang」，防止以后重构
    bin/cli.js 时把首行注释换回去。
    """
    pkg = json.loads(PKG.read_text(encoding="utf-8"))
    bin_field = pkg.get("bin") or {}
    entries = [bin_field] if isinstance(bin_field, str) else list(bin_field.values())
    assert entries, "package.json 未声明 bin——用户无法通过命令行调用"
    for rel in entries:
        path = PROJECT_ROOT / rel
        assert path.is_file(), "bin 声明的文件不存在：%s" % rel
        first = path.read_text(encoding="utf-8").splitlines()[0]
        assert first.strip() == "#!/usr/bin/env node", (
            "%s 首行缺 node shebang（实际：%r）——Windows 上 npm 生成的 .cmd "
            "shim 会不带 node 前缀，被 WSH 当 ES5 执行而报 800A03EA" % (rel, first))


def _npm_pack_listing():
    """跑 npm pack --dry-run --json，返回产物文件列表（相对路径）。"""
    npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"
    r = subprocess.run(
        [npm_cmd, "pack", "--dry-run", "--json"],
        cwd=str(PROJECT_ROOT), capture_output=True, text=True, shell=False,
        encoding="utf-8", errors="replace", timeout=120,
    )
    assert r.returncode == 0, "npm pack 失败：%s" % r.stderr[:300]
    data = json.loads(r.stdout)
    # npm 12 输出 {name: {...}} 字典（旧版是数组）——两种都兼容
    entry = data[0] if isinstance(data, list) else next(iter(data.values()))
    files = []
    for f in entry.get("files", []):
        files.append(f["path"].replace("\\", "/"))
    return files


def test_files_whitelist_covers_required_components():
    """files 白名单必须覆盖全部部署必需组件（漏一个就断一条部署链）。"""
    files = _pkg_files()
    # files 支持目录/文件/一级 glob 三种条目：
    #   目录 "vendor/"       → 覆盖其下所有内容
    #   glob  "scripts/*.js" → 覆盖一级 .js 文件（npm 的 * 不跨目录）
    #   文件 "icon.png"      → 精确匹配
    # 注：npm 对 package.json/README/LICENSE/主入口（main）无条件包含，
    # 不需要显式列入 files——这些属于 npm always-included 集合。
    #
    # 注意：**不能用 fnmatch** 判 glob——它把 `*` 编译成 `.*`，会吃掉 `/`，
    # 使 `scripts/sdd/x.js` 也匹上 `scripts/*.js`（npm 侧不会打包该文件）。
    # 用按段对齐的正则，语义与 npm 一致。
    import re as _re
    def _glob_match(path, pattern):
        rx = "^" + _re.escape(pattern).replace(r"\*", "[^/]*") + "$"
        return _re.match(rx, path) is not None

    always_included = {"package.json", "README.md", "README_CN.md", "LICENSE", "bin/cli.js"}
    covered_dirs = [f.rstrip("/") for f in files if f.endswith("/")]
    covered_globs = [f for f in files if "*" in f]
    covered_files = [f for f in files if not f.endswith("/") and "*" not in f]
    missing = []
    for req in REQUIRED_PACKED:
        top = req.split("/")[0]
        if req in covered_files or top in covered_dirs or req in always_included:
            continue
        if any(_glob_match(req, g) for g in covered_globs):
            continue
        missing.append(req)
    assert not missing, (
        "package.json files 白名单漏了部署必需组件：%s。"
        "npm 是白名单语义，漏列=不打包=全局安装后部署链断裂。" % missing)


def test_npm_pack_artifact_contains_required_components():
    """npm pack 实际产物必须逐项包含部署必需组件（files 之外的第二道防线）。"""
    listing = _npm_pack_listing()
    # package.json 无条件包含（npm always-included）
    always_included = {"package.json"}
    missing = [r for r in REQUIRED_PACKED if r not in listing and r not in always_included]
    assert not missing, (
        "npm pack 产物缺失：%s（全局安装后将无法完成部署）" % missing)