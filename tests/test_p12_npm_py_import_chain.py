# -*- coding: utf-8 -*-
"""发布包「Python 依赖闭环」守卫（import 图 vs npm pack 产物，自动推导）。

背景：`tests/test_p12_npm_require_chain.py` 守住了 JS 侧的 `require` 链，
但 Python 侧同样存在「模块被 import 却没进包」的失效模式：

    zcode_expert_system.py:33   from llm_client import ...
    zcode_expert_system.py:1092 from embedding_client import get_embedding
    scripts/workflow_check.py   from openspec_engine import ...

这些本地模块位于 `scripts/`（不在 sys.path 默认位置，靠运行时插入），
一旦 `package.json` 的 `files` 漏了它们，全局安装后就是
`ModuleNotFoundError`——与 v3.3.0 的 JS 事故是同一类失效。

本文件不维护模块清单：用 `ast` 解析全部 .py 文件里的 import，
把「看起来是本项目的模块」（同名 .py 在根或 scripts/ 下存在）解析成
仓库相对路径，再与真实 npm 产物做差集。
"""

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 本项目模块的候选根目录（import 时的 sys.path 搜索范围）
MODULE_ROOTS = [PROJECT_ROOT, PROJECT_ROOT / "scripts", PROJECT_ROOT / "context"]

# 扫描哪些 .py 作为「导图起点」——全部纳入（含 scripts/ 与 context/）
def _all_py_files():
    files = list(PROJECT_ROOT.glob("*.py"))
    files += list((PROJECT_ROOT / "scripts").glob("*.py"))
    files += list((PROJECT_ROOT / "context").glob("*.py"))
    return [p for p in files if p.is_file()]


def _local_module_file(module_name):
    """把顶层模块名解析为仓库内 .py 文件路径；非本地模块返回 None。"""
    parts = module_name.split(".")
    top = parts[0]
    for root in MODULE_ROOTS:
        cand = root / (top + ".py")
        if cand.is_file():
            return cand.resolve().relative_to(PROJECT_ROOT).as_posix()
        # 包形式：<root>/<top>/__init__.py
        pkg = root / top / "__init__.py"
        if pkg.is_file():
            return pkg.resolve().relative_to(PROJECT_ROOT).as_posix()
    return None


def _python_import_closure():
    """解析全部 .py 的顶层 import，返回涉及的本项目模块文件路径集合。"""
    involved = set()
    for py in _all_py_files():
        try:
            tree = ast.parse(py.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    resolved = _local_module_file(alias.name)
                    if resolved:
                        involved.add(resolved)
            elif isinstance(node, ast.ImportFrom):
                # 相对导入（level>0）指向同包，不是第三方
                if node.level and node.level > 0:
                    continue
                if not node.module:
                    continue
                resolved = _local_module_file(node.module)
                if resolved:
                    involved.add(resolved)
    return involved


def _npm_pack_listing():
    npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"
    r = subprocess.run(
        [npm_cmd, "pack", "--dry-run", "--json"],
        cwd=str(PROJECT_ROOT), capture_output=True, text=True, shell=False,
        encoding="utf-8", errors="replace", timeout=180,
    )
    assert r.returncode == 0, "npm pack 失败：%s" % r.stderr[:500]
    data = json.loads(r.stdout)
    entry = data[0] if isinstance(data, list) else next(iter(data.values()))
    return {f["path"].replace("\\", "/") for f in entry.get("files", [])}


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------

def test_python_import_closure_is_nonempty():
    """导图不得不为空——否则说明解析逻辑失效，测试会静默假绿。"""
    involved = _python_import_closure()
    assert involved, "未解析出任何本项目模块——ast 解析或模块根目录失效"
    # 已知必有的几条（防止解析退化）
    assert any(p.endswith("zcode_expert_system.py") for p in involved), (
        "导图里没有 zcode_expert_system.py——解析可能失效")
    assert any(p.endswith("llm_client.py") for p in involved), (
        "导图里没有 llm_client.py——zcode_expert_system 的核心依赖丢失")


def test_npm_pack_contains_python_import_closure():
    """npm 产物必须包含所有被 import 的本项目 .py 模块。"""
    involved = _python_import_closure()
    listing = _npm_pack_listing()
    absent = sorted(p for p in involved if p not in listing)
    assert not absent, (
        "npm 包缺失被 import 的本地 Python 模块：%s。\n"
        "症状：全局安装后 `ModuleNotFoundError`，与 v3.3.0 的 "
        "Cannot find module 同类。\n"
        "修法：把这些路径加入 package.json 的 files 白名单" % absent)


def test_files_whitelist_covers_python_imports():
    """files 白名单（不跑 npm pack 的快速版）也必须覆盖 Python 导图。"""
    pkg = json.loads((PROJECT_ROOT / "package.json").read_text(encoding="utf-8"))
    files = pkg.get("files", [])

    import re as _re

    def glob_match(path, pattern):
        rx = "^" + _re.escape(pattern).replace(r"\*", "[^/]*") + "$"
        return _re.match(rx, path) is not None

    always = {"package.json", "README.md", "README_CN.md", "LICENSE"}

    def covered(path):
        if path in always:
            return True
        for f in files:
            if f.endswith("/") and path.startswith(f):
                return True
            if "*" in f and glob_match(path, f):
                return True
            if path == f:
                return True
        return False

    missing = sorted(p for p in _python_import_closure() if not covered(p))
    assert not missing, (
        "package.json 的 files 白名单漏了被 import 的 Python 模块：%s" % missing)
