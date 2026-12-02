# -*- coding: utf-8 -*-
"""T-6.2 安装器菜单交互基础单测（与 T-2.1/T-2.2/T-2.3 同批落地）。

覆盖用例：
- test_select_domains_non_tty_all_32：非 TTY 回退全选 32 领域，并打印提示行。
- test_compute_domain_initial_checks_from_registry：默认勾选从注册表读；首次
  （注册表缺失）全不选。
- test_target_menu_detect_qoder：detectTargets 含 qoder 项；qoder 目录存在时
  detected=true 且 defaultChecked=false。
- test_parse_domains_arg_comma / space：--domains 逗号与空格分隔解析。
- test_parse_domains_arg_illegal / empty：非法/空 slug exit(1) 并列出有效 slug。

测试形态：subprocess 启动 Node 子进程，以 require 方式导入 install.js /
target-menu.js 的导出函数作纯函数调用（渲染与逻辑分离）；ZCODE_INSTALL_TEST_MODE=1
阻止 require install.js 时自动执行 main()（部署操作，危险）。
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PROJECT_ROOT / "scripts"
INSTALL_JS = SCRIPTS / "install.js"
TARGET_MENU_JS = SCRIPTS / "target-menu.js"
NODE_MODULE = SCRIPTS / "installed-domains.js"

_NODE_BASE_ENV = dict(os.environ)
_NODE_BASE_ENV["ZCODE_INSTALL_TEST_MODE"] = "1"


def _node(code: str, env_extra=None):
    """跑一段 inline Node 代码（非 TTY 管道），返回 (rc, stdout, stderr)。"""
    env = dict(_NODE_BASE_ENV)
    if env_extra:
        env.update(env_extra)
    p = subprocess.run(
        ["node", "-e", code],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return p.returncode, p.stdout, p.stderr


def _last_json(out: str):
    """从 stdout 中取最后一行 JSON 对象。"""
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            return json.loads(line)
    raise AssertionError(f"stdout 中无 JSON 行：{out!r}")


@pytest.mark.skipif(shutil.which("node") is None, reason="环境无 node，跳过")
def test_select_domains_non_tty_all_32():
    """非 TTY（stdout 管道）时 selectDomains 返回全部 32 领域并打印提示。"""
    code = (
        "const m = require('./scripts/install.js');\n"
        "const opts = Object.entries(m.CATEGORIES).map(([slug,def])=>({id:slug,label:def.name}));\n"
        "m.selectDomains(opts).then(d=>{\n"
        "  process.stdout.write(JSON.stringify({count:d.length, first:d[0], last:d[d.length-1]}));\n"
        "});\n"
    )
    rc, out, err = _node(code)
    assert rc == 0, err
    assert "（非交互终端，默认全选 32 领域）" in out + err
    data = _last_json(out)
    assert data["count"] == 32
    assert data["first"] == "frontend-client"
    assert data["last"] == "agent-governance"


@pytest.mark.skipif(shutil.which("node") is None, reason="环境无 node，跳过")
def test_compute_domain_initial_checks_from_registry(tmp_path):
    """默认勾选从注册表读；首次（注册表缺失）全不选。

    computeDomainInitialChecked 是「渲染与逻辑分离」后的纯函数：直接接收已装
    领域列表，不触碰真实 ~，也不进入 raw-mode。
    """
    home = str(tmp_path / "home")
    env_extra = {"HOME": home, "USERPROFILE": home}

    # 情形 A：注册表只装 frontend-client 与 data-database。
    code_a = (
        "const m = require('./scripts/install.js');\n"
        "const opts = Object.entries(m.CATEGORIES).map(([slug,def])=>({id:slug}));\n"
        "const c = m.computeDomainInitialChecked(opts, ['frontend-client','data-database']);\n"
        "process.stdout.write(JSON.stringify({frontend:c[0], backend:c[1], data:c[2]}));\n"
    )
    rc, out, err = _node(code_a, env_extra=env_extra)
    assert rc == 0, err
    data = _last_json(out)
    assert data["frontend"] is True
    assert data["backend"] is False
    assert data["data"] is True

    # 情形 B：注册表缺失（installed=null）-> 全不选（首次安装）。
    code_b = (
        "const m = require('./scripts/install.js');\n"
        "const opts = Object.entries(m.CATEGORIES).map(([slug,def])=>({id:slug}));\n"
        "const c = m.computeDomainInitialChecked(opts, null);\n"
        "process.stdout.write(JSON.stringify({allFalse:c.every(x=>x===false), n:c.length}));\n"
    )
    rc, out, err = _node(code_b, env_extra=env_extra)
    assert rc == 0, err
    data = _last_json(out)
    assert data["allFalse"] is True
    assert data["n"] == 32


@pytest.mark.skipif(shutil.which("node") is None, reason="环境无 node，跳过")
def test_target_menu_detect_qoder(tmp_path):
    """target-menu.js detectTargets 含 qoder 项；qoder 目录存在时 detected=true，
    defaultChecked=false（须显式勾选）。"""
    home = (tmp_path / "home").resolve()
    (home / ".qoder").mkdir(parents=True)
    target_menu = str(TARGET_MENU_JS).replace("\\", "/")
    home_str = str(home).replace("\\", "/")
    code = (
        f"const {{detectTargets}} = require({json.dumps(target_menu)});\n"
        f"const t = detectTargets({json.dumps(home_str)});\n"
        "process.stdout.write(JSON.stringify("
        "{ids:t.map(x=>x.id), qoder:t.find(x=>x.id==='qoder')}));"
    )
    rc, out, err = _node(code)
    assert rc == 0, err
    data = _last_json(out)
    assert data["ids"] == ["zcode", "claude-code", "qoder"]
    q = data["qoder"]
    assert q["detected"] is True
    assert q["defaultChecked"] is False
    assert q["label"] == "Qoder"


@pytest.mark.skipif(shutil.which("node") is None, reason="环境无 node，跳过")
def test_parse_domains_arg_comma():
    """--domains=slug,slug 逗号分隔解析。"""
    code = (
        "process.argv = ['node','install.js','--domains=frontend-client,backend-architecture'];\n"
        "const m = require('./scripts/install.js');\n"
        "process.stdout.write(JSON.stringify(m.parseDomainsArg()));\n"
    )
    rc, out, err = _node(code)
    assert rc == 0, err
    assert json.loads(out.strip()) == ["frontend-client", "backend-architecture"]


@pytest.mark.skipif(shutil.which("node") is None, reason="环境无 node，跳过")
def test_parse_domains_arg_space():
    """--domains slug1,slug2 空格分隔解析。"""
    code = (
        "process.argv = ['node','install.js','--domains','frontend-client,data-database'];\n"
        "const m = require('./scripts/install.js');\n"
        "process.stdout.write(JSON.stringify(m.parseDomainsArg()));\n"
    )
    rc, out, err = _node(code)
    assert rc == 0, err
    assert json.loads(out.strip()) == ["frontend-client", "data-database"]


@pytest.mark.skipif(shutil.which("node") is None, reason="环境无 node，跳过")
def test_parse_domains_arg_illegal():
    """非法 slug -> exit(1)，并列出有效 slug。"""
    code = (
        "process.argv = ['node','install.js','--domains=bad-slug'];\n"
        "const m = require('./scripts/install.js');\n"
        "m.parseDomainsArg();\n"
    )
    rc, out, err = _node(code)
    assert rc == 1
    combined = out + err
    assert "未知领域" in combined
    assert "bad-slug" in combined
    assert "frontend-client" in combined  # 有效 slug 被列出


@pytest.mark.skipif(shutil.which("node") is None, reason="环境无 node，跳过")
def test_parse_domains_arg_empty():
    """--domains 为空 -> exit(1)。"""
    code = (
        "process.argv = ['node','install.js','--domains='];\n"
        "const m = require('./scripts/install.js');\n"
        "m.parseDomainsArg();\n"
    )
    rc, out, err = _node(code)
    assert rc == 1
    assert "不能为空" in (out + err)