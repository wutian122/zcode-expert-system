# -*- coding: utf-8 -*-
"""发布包「依赖闭环」守卫（require 链 vs npm pack 产物，自动推导）。

背景（v3.3.0 P0 事故）：`scripts/guard-mode.js` 于 v3.2.8 随守卫加固引入，
被 `scripts/install.js` / `install-claude-code.js` / `install-qoder.js` 三处
`require('./guard-mode')`，但 `package.json` 的 `files` 是**手工逐个枚举**
的白名单，新增文件未同步。结果 npm 包 463 个文件里没有 guard-mode.js：

    C:\\Users\\...>zcode-expert-system install
    Error: Cannot find module './guard-mode'

install 与 uninstall **双废**，且本地 `node bin/cli.js install` 走仓库目录
完全正常——构建、测试、本地全绿，唯独 npm 产物是残的。

既有 `test_p12_npm_pack_completeness.py` 没抓到，因为它的 REQUIRED_PACKED
**同样是手写清单**，犯的是同一个错。本文件补的正是这一课：

    不写清单，改从入口递归解析本地依赖，与 npm pack 实际产物做差集。

这样以后任何新增的 `require('./xxx')` 只要没进包，测试立刻变红，
不依赖任何人记得去改两处列表。
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 程序真正从这些文件起步（bin 入口 + 安装器 + 钩子）。
# 任何一个遗漏都会让「装了但跑不起来」。
#
# 注意：这里刻意保留**静态起点**作为兜底，但真正的入口集合由
# `_discover_entry_points()` 从以下三处自动推导（专家评审意见：手写清单
# 本身就是事故的成因，测试里再来一份手写清单等于换个地方犯错）：
#   ① package.json.bin 的全部值
#   ② hooks/*.json 里引用的 .mjs/.js 钩子脚本
#   ③ scripts/ 下所有孤立 .js（不在任何 require 出边里，如被动态 spawn 的脚本）
_STATIC_ENTRY_POINTS = [
    "bin/cli.js",
    "scripts/install.js",
    "scripts/install-claude-code.js",
    "scripts/install-qoder.js",
    "scripts/cc-uninstall.js",
    "scripts/qoder-agent-records.js",
    "scripts/target-menu.js",
    "hooks/guard-dispatch.mjs",
    "hooks/prepend-global-rules-reminder.mjs",
]

# 本地模块解析的候选后缀（与 Node CJS 解析顺序一致）
RESOLVE_SUFFIXES = ["", ".js", ".mjs", ".cjs", ".json"]


def _discover_entry_points():
    """从 bin 声明 + hooks 清单自动推导程序入口，减少手写清单漂移。"""
    entries = set(_STATIC_ENTRY_POINTS)

    # ① package.json.bin 的全部值（含字符串与 {cmd: path} 两种写法）
    pkg = json.loads((PROJECT_ROOT / "package.json").read_text(encoding="utf-8"))
    bin_field = pkg.get("bin") or {}
    if isinstance(bin_field, str):
        entries.add(bin_field)
    elif isinstance(bin_field, dict):
        entries.update(bin_field.values())

    # ② hooks/*.json 中引用的脚本（形如 <PLUGIN_ROOT>/hooks/x.mjs 或相对路径）
    for hj in sorted((PROJECT_ROOT / "hooks").glob("*.json")):
        try:
            data = json.loads(hj.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        for rel in set(re.findall(r"((?:hooks|scripts)/[\w.-]+\.(?:mjs|js|cjs))",
                                  json.dumps(data))):
            if (PROJECT_ROOT / rel).is_file():
                entries.add(rel)

    # ③ scripts/ 下的孤立 .js —— 未被任何其他入口 require 到，但仍可能被
    #    spawn/execFileSync 调起（如 install-qoder.js 由 install.js 动态 spawn）
    referenced = set()
    for rel in list(entries):
        referenced |= _direct_local_refs(rel)
    for cand in sorted((PROJECT_ROOT / "scripts").glob("*.js")):
        rel = cand.relative_to(PROJECT_ROOT).as_posix()
        if rel not in referenced:
            entries.add(rel)

    return sorted(e for e in entries if (PROJECT_ROOT / e).is_file())


def _direct_local_refs(from_rel):
    """返回某文件里直接 require/import 且可解析到的本地路径集合（不递归）。"""
    abs_path = PROJECT_ROOT / from_rel
    if not abs_path.is_file() or abs_path.suffix not in (".js", ".mjs", ".cjs"):
        return set()
    src = abs_path.read_text(encoding="utf-8", errors="replace")
    refs = set()
    for m in _SPEC_RE.finditer(src):
        spec = m.group(1) or m.group(2) or m.group(3)
        resolved = _resolve_local(from_rel, spec)
        if resolved:
            refs.add(resolved)
    return refs


def _npm_pack_listing():
    """跑 npm pack --dry-run --json，返回产物相对路径集合（正斜杠）。"""
    npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"
    r = subprocess.run(
        [npm_cmd, "pack", "--dry-run", "--json"],
        cwd=str(PROJECT_ROOT), capture_output=True, text=True, shell=False,
        encoding="utf-8", errors="replace", timeout=180,
    )
    assert r.returncode == 0, "npm pack 失败：%s" % r.stderr[:500]
    data = json.loads(r.stdout)
    # npm 12 输出 {name: {...}} 字典（旧版是数组）——两种都兼容
    entry = data[0] if isinstance(data, list) else next(iter(data.values()))
    return {f["path"].replace("\\", "/") for f in entry.get("files", [])}


def _resolve_local(from_rel, spec):
    """把 require/import 的相对说明符解析为仓库内相对路径。

    返回值语义必须可区分三种情况（否则「本地模块拼错/被删」会被静默吞掉，
    测试就变成假绿——这正是本次事故的同类失效模式）：

      非本地说明符（包名）      → None
      本地且解析成功            → "scripts/xxx.js"（仓库相对路径）
      本地但解析失败（真缺陷）  → "!UNRESOLVED!<spec>"

    调用方据此把第三种并入 missing_src，让 `test_local_require_chain_is_resolvable`
    能真正抓到 `require('./guard_mode')` 这种拼写错误。
    """
    if not spec.startswith("."):
        return None                      # 裸包名（fs/path/react…），不归本测试管
    base = (PROJECT_ROOT / from_rel).parent / spec
    for suffix in RESOLVE_SUFFIXES:
        cand = Path(str(base) + suffix)
        if cand.is_file():
            return cand.resolve().relative_to(PROJECT_ROOT).as_posix()
    # 目录 + index.js
    cand = base / "index.js"
    if cand.is_file():
        return cand.resolve().relative_to(PROJECT_ROOT).as_posix()
    # 以 . 开头却解析不到 —— 是真实缺陷，必须冒泡
    return "!UNRESOLVED!" + spec


_SPEC_RE = re.compile(
    r"""require\(\s*['"]([^'"]+)['"]\s*\)"""      # require('x')
    r"""|from\s+['"]([^'"]+)['"]"""               # import x from 'y'
    r"""|import\(\s*['"]([^'"]+)['"]\s*\)"""      # import('z')
)


def _local_dependency_closure():
    """从入口递归解析本地依赖，返回全部涉及的仓库内相对路径集合。"""
    seen, missing_src = set(), []
    stack = list(_discover_entry_points())
    while stack:
        rel = stack.pop()
        if rel in seen:
            continue
        seen.add(rel)
        abs_path = PROJECT_ROOT / rel
        if not abs_path.is_file():
            missing_src.append(rel)
            continue
        if abs_path.suffix not in (".js", ".mjs", ".cjs"):
            continue
        src = abs_path.read_text(encoding="utf-8", errors="replace")
        for m in _SPEC_RE.finditer(src):
            spec = m.group(1) or m.group(2) or m.group(3)
            resolved = _resolve_local(rel, spec)
            if resolved is None:
                continue                     # 裸包名，不归本测试管
            if resolved.startswith("!UNRESOLVED!"):
                # 本地模块解析不到 —— 拼写错误或文件被删，必须报出来
                missing_src.append("%s 中引用 %r 无法解析" % (rel, spec))
                continue
            if resolved not in seen:
                stack.append(resolved)
    return seen, missing_src


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------

def test_entry_points_all_exist():
    """自动发现的入口清单不得包含不存在的文件。"""
    entries = _discover_entry_points()
    assert entries, "未能发现任何程序入口——bin/hooks 声明可能被破坏"
    missing = [p for p in entries if not (PROJECT_ROOT / p).is_file()]
    assert not missing, "入口指向了不存在的文件：%s" % missing


def test_local_require_chain_is_resolvable():
    """从入口出发，所有本地 require 都必须能在仓库内解析到真实文件。"""
    _, missing_src = _local_dependency_closure()
    assert not missing_src, (
        "以下本地依赖在仓库里解析不到（拼写错误或文件被删）：%s" % missing_src)


def test_npm_pack_contains_whole_require_chain():
    """npm 产物必须包含整条本地 require 链——漏一个即全局安装后 MODULE_NOT_FOUND。

    这是 v3.3.0 事故的**回归守卫**：`scripts/guard-mode.js` 曾经不在包里，
    导致 `zcode-expert-system install` 直接抛 Cannot find module。
    """
    closure, _ = _local_dependency_closure()
    listing = _npm_pack_listing()
    # package.json 由 npm 无条件包含
    absent = sorted(p for p in closure if p not in listing and p != "package.json")
    assert not absent, (
        "npm 包缺失被 require 的本地模块：%s。\n"
        "症状：全局安装后 `zcode-expert-system install` 抛 "
        "Cannot find module，install/uninstall 双废。\n"
        "修法：把这些路径加入 package.json 的 files 白名单" % absent)


def _files_entry_covers(entry, rel):
    """判断 package.json files 的单个条目是否覆盖某相对路径。

    支持三种语义，**与 npm 严格一致**：
      目录条目 "vendor/"       → 覆盖 vendor/ 下所有层级（递归）
      glob 条目 "scripts/*.js" → 仅覆盖同目录一级（npm 的 `*` **不跨目录**）
      文件条目 "icon.png"      → 精确匹配

    注意：**不能用 fnmatch**。`fnmatch` 把 `*` 编译成 `.*`，会吃掉 `/`——
    `fnmatch('scripts/sdd/x.js', 'scripts/*.js')` 返回 True，而 npm 不会打包
    该文件。用它会过度放行，让「模块放进子目录」的漏包静默通过。
    """
    if entry.endswith("/"):
        return rel.startswith(entry)
    if "*" in entry:
        # npm glob：按段对齐，`*` 只匹配单个路径段内的任意字符
        import re as _re
        pattern = "^" + _re.escape(entry).replace(r"\*", "[^/]*") + "$"
        return _re.match(pattern, rel) is not None
    return rel == entry


def test_files_whitelist_covers_require_chain():
    """files 白名单（不经 npm pack）也必须覆盖 require 链。

    与上一条互为冗余：npm pack 慢且可能因环境失败，白名单检查是快速版，
    能在本地 `pytest` 里第一时间报红。
    """
    pkg = json.loads((PROJECT_ROOT / "package.json").read_text(encoding="utf-8"))
    files = pkg.get("files", [])
    # npm always-included：package.json / README / LICENSE / 主入口
    always = {"package.json", "README.md", "README_CN.md", "LICENSE", "bin/cli.js"}

    closure, _ = _local_dependency_closure()
    missing = []
    for rel in sorted(closure):
        if rel in always:
            continue
        if any(_files_entry_covers(e, rel) for e in files):
            continue
        missing.append(rel)
    assert not missing, (
        "package.json 的 files 白名单漏了被 require 的本地模块：%s。\n"
        "files 是白名单语义，漏列=不打包。新增脚本文件后必须同步此处。" % missing)


# 绝不允许出现在发布包里的本地状态/缓存路径特征
_FORBIDDEN_PACKED_PATTERNS = [
    r"__pycache__/",
    r"\.pyc$",
    r"\.mimosa/",
    r"(^|/)node_modules/",
    r"\.pytest_cache/",
    r"(^|/)\.DS_Store$",
]


def test_npm_pack_has_no_local_state_junk():
    """反向差集：发布包不得混入本地运行时状态/缓存。

    正向差集（闭包 ⊆ 产物）防「少了」；这条防「多了」。
    `scripts/*.js` 这类**一级 glob** 之所以安全，正是因为 npm 的 `*`
    不跨目录，`scripts/__pycache__/`、`scripts/.mimosa/` 匹配不到。
    若有人图省事改成 `scripts/**` 或 `scripts/`，本测试立刻报红。
    """
    listing = _npm_pack_listing()
    junk = sorted(
        p for p in listing
        if any(re.search(pat, p) for pat in _FORBIDDEN_PACKED_PATTERNS)
    )
    assert not junk, (
        "npm 包混入了本地状态/缓存文件：%s。\n"
        "检查 package.json files 是否用了递归目录或 ** glob。" % junk)
