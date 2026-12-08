# -*- coding: utf-8 -*-
"""S5 第七波（T-5.1~T-5.4）版本同步 / 动态计数 / 打包守卫。

覆盖：
  T-5.1 硬编码数字动态化（T12）：
    - skill_entry.py get_skill_info 不得硬编码 331/32/363，categories/expert_count
      必须运行时从 config/categories.json + config/experts.json 动态计数。
    - scripts/install.js buildPluginManifest 描述不得写死 "331"/"32 个一级大类"，
      必须运行时按 categories.json + experts.json 实际计数拼接。
  T-5.2 文案同步（M1）：SKILL.md / README / README_CN 不得残留 331/32 失真
    （改为「按需安装」动态表述）。
  T-5.3 版本号 13 处 bump（M2/P9=A）：全部位置版本号 == package.json version。
  T-5.4 npm files 含新脚本（M3）：npm pack 产物（或 files 白名单）必须含
    scripts/installed_domains.py 与 scripts/installed-domains.js。

设计原则：
  - 版本一致性用 package.json 作为唯一真值，所有位置对齐它（防漏 bump）。
  - 「动态化」用源码字面量检测（红）→ 实现移除字面量（绿），而非仅靠
    「当前计数恰好相等」的巧合断言。
  - npm pack 慢且可能因环境失败：files 白名单断言为主，npm pack 为辅（失败 skip）。
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

def _pkg_version():
    return json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _func_body(src, func_name):
    """截取 `def <func_name>` / `function <func_name>` 到下一个顶层定义之间的源码。"""
    m = re.search(r"(?:def|function)\s+%s\b" % re.escape(func_name), src)
    assert m, "未找到 %s 定义——代码结构变了，请人工核查" % func_name
    rest = src[m.end():]
    # 下一个 def/function（行首或两空格缩进的 function）视为边界
    nxt = re.search(r"\n(?:def\s|function\s|const\s+\w+\s*=\s*\(|/\*\*)", rest)
    return rest[: nxt.start()] if nxt else rest


# ---------------------------------------------------------------------------
# T-5.3 版本号一致性（13 处）
# ---------------------------------------------------------------------------

def test_versions_agree_across_json_files():
    """全部 JSON 清单 version 字段 == package.json version。"""
    expected = _pkg_version()
    json_files = [
        "package.json",
        "config/workflow.json",
        "config/experts.json",
        ".zcode-plugin/plugin.json",
        ".claude-plugin/marketplace.json",
    ]
    for rel in json_files:
        data = json.loads(_read(rel))
        if rel.endswith("marketplace.json"):
            # marketplace 是数组结构，取首个 plugin 的 version
            got = data["plugins"][0]["version"]
        else:
            got = data["version"]
        assert got == expected, "%s version=%r != package.json %r" % (rel, got, expected)


def test_package_lock_versions_agree():
    """package-lock.json 顶层与 packages."" 两处 version 均 == package.json version。"""
    expected = _pkg_version()
    data = json.loads(_read("package-lock.json"))
    assert data["version"] == expected, "package-lock 顶层 version 不一致"
    assert data["packages"][""]["version"] == expected, "package-lock packages.'' version 不一致"


def test_skill_md_versions_agree():
    """SKILL.md frontmatter version 与标题版本 == package.json version。"""
    expected = _pkg_version()
    src = _read("SKILL.md")
    fm = re.search(r'^version:\s*"?([0-9]+\.[0-9]+\.[0-9]+)"?', src, re.M)
    assert fm, "SKILL.md 缺 frontmatter version"
    assert fm.group(1) == expected, "SKILL.md frontmatter version 不一致"
    title = re.search(r"ZCode Expert System v([0-9]+\.[0-9]+\.[0-9]+)", src)
    assert title and title.group(1) == expected, "SKILL.md 标题版本不一致"


def test_guard_version_agrees():
    """hooks/guard-dispatch.mjs GUARD_VERSION == package.json version。"""
    expected = _pkg_version()
    src = _read("hooks/guard-dispatch.mjs")
    m = re.search(r"GUARD_VERSION\s*=\s*['\"]([0-9]+\.[0-9]+\.[0-9]+)['\"]", src)
    assert m, "未找到 GUARD_VERSION"
    assert m.group(1) == expected, "GUARD_VERSION=%r != package.json %r" % (
        m.group(1), expected)


def test_readme_versions_agree():
    """README.md / README_CN.md 所有 'ZCode Expert System vX.Y.Z' == package.json version。"""
    expected = _pkg_version()
    pat = re.compile(r"ZCode Expert System v([0-9]+\.[0-9]+\.[0-9]+)")
    for rel in ("README.md", "README_CN.md"):
        src = _read(rel)
        found = pat.findall(src)
        assert found, "%s 未找到版本号声明" % rel
        bad = [v for v in found if v != expected]
        assert not bad, "%s 版本号不一致：%s（期望 %s）" % (rel, bad, expected)


# ---------------------------------------------------------------------------
# T-5.1 硬编码数字动态化
# ---------------------------------------------------------------------------

def test_skill_entry_no_hardcoded_counts():
    """skill_entry.py get_skill_info 不得硬编码 331/32/363 字面量。"""
    src = _read("skill_entry.py")
    body = _func_body(src, "get_skill_info")
    # 硬编码 expert_count / manager_count 字面量
    assert not re.search(r'"expert_count"\s*:\s*331\b', body), \
        "get_skill_info 仍硬编码 expert_count:331"
    assert not re.search(r'"manager_count"\s*:\s*32\b', body), \
        "get_skill_info 仍硬编码 manager_count:32"
    # 硬编码 32 项 categories 列表（连续字面量特征）
    assert '"frontend-client", "backend-architecture"' not in body, \
        "get_skill_info 仍硬编码 32 项 categories 列表"


def test_skill_entry_categories_dynamic():
    """get_skill_info categories 数 == len(categories.json)，expert_count == total_experts。"""
    import skill_entry
    info = skill_entry.get_skill_info()
    cats = json.loads(_read("config/categories.json"))
    experts = json.loads(_read("config/experts.json"))
    assert len(info["categories"]) == len(cats), \
        "categories 数 %d != categories.json 键数 %d" % (
            len(info["categories"]), len(cats))
    assert info["expert_count"] == experts["total_experts"], \
        "expert_count %r != experts.json total_experts %r" % (
            info["expert_count"], experts["total_experts"])


def test_skill_entry_version_dynamic():
    """get_skill_info version 运行时读 package.json（不硬编码）。"""
    import skill_entry
    info = skill_entry.get_skill_info()
    assert info["version"] == _pkg_version(), \
        "skill_entry version 未与 package.json 对齐"


def test_install_js_manifest_not_hardcoded():
    """install.js buildPluginManifest 描述不得写死 331 / 32 个一级大类。"""
    src = _read("scripts/install.js")
    body = _func_body(src, "buildPluginManifest")
    assert "331" not in body, "buildPluginManifest 仍写死 331"
    assert "32 个一级大类" not in body, "buildPluginManifest 仍写死「32 个一级大类」"
    assert "32 top-level categories" not in body, \
        "buildPluginManifest 仍写死「32 top-level categories」"


# ---------------------------------------------------------------------------
# T-5.2 文案同步（无 331/32 失真）
# ---------------------------------------------------------------------------

def test_skill_md_no_hardcoded_331_32():
    """SKILL.md 不得残留 331 专家 / 32 个一级大类 失真声明（改为按需安装表述）。"""
    src = _read("SKILL.md")
    # description 行与正文不得写死 331/32 计数
    assert "331 experts in 32 top-level categories" not in src, \
        "SKILL.md description 仍写死 331/32"
    # 「32 个一级大类」作为静态声明应消失（标题「### 32 个一级大类」改为按需安装）
    assert "### 32 个一级大类" not in src, "SKILL.md 仍有「### 32 个一级大类」失真标题"


def test_readme_cn_no_hardcoded_331_32():
    """P2-1：README_CN.md 不得残留「### 32 个一级大类」失真标题（改为按领域安装表述）。"""
    src = _read("README_CN.md")
    assert "### 32 个一级大类" not in src, \
        "README_CN.md 仍有「### 32 个一级大类」失真标题"
    assert "331 experts in 32 top-level categories" not in src, \
        "README_CN.md description 仍写死 331/32"


# ---------------------------------------------------------------------------
# T-5.4 npm files 含新脚本
# ---------------------------------------------------------------------------

def test_installed_domains_default_version_matches_package():
    """write_installed_domains 的默认 version 必须 == package.json version。

    历史缺口：两处默认参数长期停留在旧版本（3.4.2），而 package.json 已升到
    3.4.3。当前唯一调用方 install.js 显式传参所以侥幸没出事，但任何新的
    调用方（或第三方 require 本模块）都会写入过期的注册表版本号。
    本用例把「默认值 ⇄ package.json」钉成恒等式。
    """
    expected = _pkg_version()

    # Python 侧
    m = re.search(
        r'def write_installed_domains\([^)]*version\s*=\s*["\']([0-9.]+)["\']',
        _read("scripts/installed_domains.py"))
    assert m, "未在 write_installed_domains 签名中找到 version 默认值"
    assert m.group(1) == expected, (
        "scripts/installed_domains.py 默认 version=%r != package.json %r"
        % (m.group(1), expected))

    # Node 侧
    src = _read("scripts/installed-domains.js")
    m = re.search(
        r"function writeInstalledDomains\([^)]*version\s*=\s*['\"]([0-9.]+)['\"]",
        src)
    assert m, "未在 writeInstalledDomains 签名中找到 version 默认值"
    assert m.group(1) == expected, (
        "scripts/installed-domains.js 默认 version=%r != package.json %r"
        % (m.group(1), expected))


def test_files_whitelist_covers_installed_domains():
    """package.json files 白名单（glob 语义）覆盖 installed_domains.py / installed-domains.js。"""
    pkg = json.loads(_read("package.json"))
    files = pkg.get("files", [])

    def _covers(entry, rel):
        if entry.endswith("/"):
            return rel.startswith(entry)
        if "*" in entry:
            rx = "^" + re.escape(entry).replace(r"\*", "[^/]*") + "$"
            return re.match(rx, rel) is not None
        return rel == entry

    for rel in ("scripts/installed_domains.py", "scripts/installed-domains.js"):
        assert any(_covers(e, rel) for e in files), \
            "files 白名单未覆盖 %s" % rel


def test_npm_pack_contains_installed_domains():
    """npm pack 产物含 installed_domains.py / installed-domains.js（环境不可用时 skip）。"""
    npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"
    try:
        r = subprocess.run(
            [npm_cmd, "pack", "--dry-run", "--json"],
            cwd=str(ROOT), capture_output=True, text=True, shell=False,
            encoding="utf-8", errors="replace", timeout=180,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        pytest.skip("npm 不可用：%s" % exc)
    if r.returncode != 0:
        pytest.skip("npm pack 失败（环境）：%s" % r.stderr[:200])
    data = json.loads(r.stdout)
    entry = data[0] if isinstance(data, list) else next(iter(data.values()))
    listing = {f["path"].replace("\\", "/") for f in entry.get("files", [])}
    for rel in ("scripts/installed_domains.py", "scripts/installed-domains.js"):
        assert rel in listing, "npm pack 产物缺 %s" % rel