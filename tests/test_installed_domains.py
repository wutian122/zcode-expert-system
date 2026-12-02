# -*- coding: utf-8 -*-
"""T-6.1 注册表模块单测（与 T-1.1 / T-1.2 同批落地）。

覆盖用例（注册表部分）：
- test_registry_roundtrip：写后读幂等（tmp + rename），cache_clear 后重读一致
- test_registry_missing_is_full：无注册表 → 全量 32 类（向后兼容）
- test_registry_corrupt_is_full：损坏 JSON → 全量 32 类
- test_registry_per_host_paths：zcode / claude-code / qoder 三路径分离
- test_is_domain_installed：成员判断
- test_detect_host_zcode_signals：ZCODE_* 优先于 CLAUDE_*（并存 → zcode）
- test_detect_host_claude：仅 CLAUDE_* → claude-code
- test_detect_host_qoder：仅 QODER_* → qoder
- test_detect_host_zes_guard_highest：ZES_GUARD_HOST 最高优先
- test_detect_host_directory_inference：目录推断顺序 zcode > claude-code > qoder
- test_invalidate_lru_cache：失效后重读
- test_python_node_detect_host_consistency：Python/Node detect_host 行为一致
  （锁三信号项集合 + 判定顺序 + HOST_INFER_ORDER；legacyHostLabel 仅作审计标签）

未包含（依赖 T-3.x 对 zcode_expert_system.py 的路由改动，不在本批范围）：
- test_domain_not_installed_blocks
- test_build_dispatch_uninstalled_raises
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PROJECT_ROOT / "scripts"
NODE_MODULE = SCRIPTS / "installed-domains.js"

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import installed_domains  # noqa: E402  (T-1.1 实现尚未落地时此处先红)

# 父进程真实 env 中的宿主信号必须整体剔除，否则本机 ZCode 会话的 CLAUDE_*/ZCODE_*
# 会污染 detect_host 判定。
_LEAK = (
    "ZES_GUARD_HOST",
    "QODER_HOME", "QODER_PRODUCT_ID",
    "CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR",
    "ZCODE_PLUGIN_ROOT", "ZCODE_HOME", "ZCODE_SESSION_ID",
    "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION",
)

_HOSTS = ("zcode", "claude-code", "qoder")


# ---------------------------------------------------------------------------
# 安全闸：沙箱 fixture（绝不接触真实 ~/.zcode / ~/.claude / ~/.qoder）
# ---------------------------------------------------------------------------
@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    home = (tmp_path / "home").resolve()
    home.mkdir()

    for key, value in (
        ("USERPROFILE", str(home)),
        ("HOME", str(home)),
        ("HOMEDRIVE", home.drive or "C:"),
        ("HOMEPATH", str(home)[len(home.drive):] if home.drive else str(home)),
    ):
        monkeypatch.setenv(key, value)

    resolved = Path(os.path.expanduser("~")).resolve()
    if resolved != home:
        pytest.skip(
            "无法把 HOME 重定向到沙箱（expanduser('~')=%s，期望 %s）——"
            "为免误写真实宿主注册表，整批跳过" % (resolved, home))
    return home


@pytest.fixture(autouse=True)
def _clear_registry_cache():
    """每用例前清 lru_cache，避免跨用例缓存串读导致伪绿。"""
    installed_domains.invalidate_installed_domains()


def _clean_env(monkeypatch):
    """剔除所有宿主信号变量，返回可安全注入测试信号的 env 基底。"""
    for key in _LEAK:
        monkeypatch.delenv(key, raising=False)


def _write_registry(path, domains, *, version="3.3.1", host="zcode"):
    """原子写（tmp + os.replace）注册表文件，模拟安装器写入。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(path) + ".tmp")
    payload = {
        "version": version,
        "host": host,
        "domains": list(domains),
        "updatedAt": "2026-12-02T10:00:00.000Z",
    }
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# 注册表读写
# ---------------------------------------------------------------------------
def test_registry_roundtrip(sandbox):
    path = installed_domains.installed_registry_path("zcode")
    _write_registry(path, ["frontend-client", "backend-architecture"])

    assert installed_domains.load_installed_domains(host="zcode") == {
        "frontend-client", "backend-architecture"}

    # cache_clear 后重读仍一致
    installed_domains.invalidate_installed_domains()
    assert installed_domains.load_installed_domains(host="zcode") == {
        "frontend-client", "backend-architecture"}


def test_registry_missing_is_full(sandbox):
    path = Path(installed_domains.installed_registry_path("zcode"))
    assert not path.exists()

    assert installed_domains.load_installed_domains(host="zcode") == set(
        installed_domains.CATEGORIES)
    assert len(installed_domains.load_installed_domains(host="zcode")) == 32


def test_registry_corrupt_is_full(sandbox):
    path = Path(installed_domains.installed_registry_path("zcode"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ not valid json !!!", encoding="utf-8")

    assert installed_domains.load_installed_domains(host="zcode") == set(
        installed_domains.CATEGORIES)


def test_registry_per_host_paths(sandbox, monkeypatch):
    _clean_env(monkeypatch)
    z = installed_domains.installed_registry_path("zcode")
    c = installed_domains.installed_registry_path("claude-code")
    q = installed_domains.installed_registry_path("qoder")

    assert str(z).endswith(os.path.join(".zcode", "expert-system", "installed-domains.json"))
    assert str(c).endswith(os.path.join(".claude", "expert-system", "installed-domains.json"))
    assert str(q).endswith(os.path.join("expert-system", "installed-domains.json"))
    assert z != c != q

    # qoder 优先 QODER_HOME 环境变量
    monkeypatch.setenv("QODER_HOME", str(sandbox / "qoder-home"))
    q2 = installed_domains.installed_registry_path("qoder")
    assert str(q2).startswith(str(sandbox / "qoder-home"))


def test_is_domain_installed(sandbox):
    path = installed_domains.installed_registry_path("zcode")
    _write_registry(path, ["frontend-client"])

    assert installed_domains.is_domain_installed("frontend-client", host="zcode") is True
    assert installed_domains.is_domain_installed("data-database", host="zcode") is False


# ---------------------------------------------------------------------------
# detect_host 信号优先级
# ---------------------------------------------------------------------------
def test_detect_host_zcode_signals(sandbox, monkeypatch):
    _clean_env(monkeypatch)
    monkeypatch.setenv("ZCODE_SESSION_ID", "sess_x")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", "E:/proj")
    assert installed_domains.detect_host() == "zcode"


def test_detect_host_claude(sandbox, monkeypatch):
    _clean_env(monkeypatch)
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", "E:/claude")
    assert installed_domains.detect_host() == "claude-code"


def test_detect_host_qoder(sandbox, monkeypatch):
    _clean_env(monkeypatch)
    monkeypatch.setenv("QODER_HOME", "C:/qoder")
    assert installed_domains.detect_host() == "qoder"


def test_detect_host_zes_guard_highest(sandbox, monkeypatch):
    _clean_env(monkeypatch)
    monkeypatch.setenv("ZES_GUARD_HOST", "qoder")
    monkeypatch.setenv("ZCODE_SESSION_ID", "sess_x")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", "E:/proj")
    assert installed_domains.detect_host() == "qoder"


def test_detect_host_directory_inference(sandbox, monkeypatch):
    """无显式信号时，按 HOST_INFER_ORDER（zcode > claude-code > qoder）推断目录。"""
    _clean_env(monkeypatch)
    (sandbox / ".zcode").mkdir()
    (sandbox / ".claude").mkdir()
    assert installed_domains.detect_host() == "zcode"

    (sandbox / ".zcode").rmdir()
    (sandbox / ".qoder").mkdir()
    assert installed_domains.detect_host() == "claude-code"

    (sandbox / ".claude").rmdir()
    assert installed_domains.detect_host() == "qoder"

    (sandbox / ".qoder").rmdir()
    assert installed_domains.detect_host() == "unknown"


def test_invalidate_lru_cache(sandbox):
    path = installed_domains.installed_registry_path("zcode")
    _write_registry(path, ["frontend-client"])
    first = installed_domains.load_installed_domains(host="zcode")
    assert first == {"frontend-client"}

    # 改写文件但不失效：缓存应返回旧值
    _write_registry(path, ["data-database"])
    assert installed_domains.load_installed_domains(host="zcode") == first

    # 失效后应重读新值
    installed_domains.invalidate_installed_domains()
    assert installed_domains.load_installed_domains(host="zcode") == {"data-database"}


# ---------------------------------------------------------------------------
# P1-1：write_installed_domains 原子写（tmp + rename）往返
# ---------------------------------------------------------------------------
def test_write_installed_domains_roundtrip(sandbox):
    """写→读→domains 一致；写后自动失效缓存，无需手动 invalidate。"""
    domains = ["frontend-client", "backend-architecture"]
    ok = installed_domains.write_installed_domains(domains, host="zcode")
    assert ok is True

    # 写函数内部已 invalidate，直接读应见新值
    assert installed_domains.load_installed_domains(host="zcode") == set(domains)

    # 注册表文件格式校验：version/host/domains/updatedAt 四字段
    path = Path(installed_domains.installed_registry_path("zcode"))
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == "3.3.2"
    assert payload["host"] == "zcode"
    assert payload["domains"] == domains
    assert isinstance(payload["updatedAt"], str) and payload["updatedAt"]


def test_write_installed_domains_atomic_no_tmp_remains(sandbox):
    """原子写：完成后不得残留 .tmp 文件（tmp + rename 幂等）。"""
    installed_domains.write_installed_domains(["game-dev"], host="zcode")
    path = Path(installed_domains.installed_registry_path("zcode"))
    # 同目录下不得有 .tmp 残留
    leftovers = list(path.parent.glob("installed-domains.json.tmp*"))
    assert leftovers == [], "原子写残留 tmp 文件：%s" % leftovers
    # 二次写幂等：再写一次仍只剩正式文件
    installed_domains.write_installed_domains(["gis"], host="zcode")
    leftovers2 = list(path.parent.glob("installed-domains.json.tmp*"))
    assert leftovers2 == [], "二次原子写残留 tmp 文件：%s" % leftovers2
    assert installed_domains.load_installed_domains(host="zcode") == {"gis"}


def test_write_installed_domains_unknown_host_skips(sandbox, capsys):
    """host=unknown：优雅跳过，返回 False + sync_warning，不写文件。"""
    ok = installed_domains.write_installed_domains(
        ["frontend-client"], host="unknown")
    assert ok is False
    err = capsys.readouterr().err
    assert "sync_warning" in err, "unknown host 未发 sync_warning：%r" % err
    # 不得在任何宿主目录留下注册表
    for host in _HOSTS:
        p = Path(installed_domains.installed_registry_path(host))
        assert not p.exists(), "unknown host 不应写注册表，但存在：%s" % p


def test_write_installed_domains_default_version(sandbox):
    """默认 version 参数为 3.3.2。"""
    installed_domains.write_installed_domains(["hr"], host="zcode")
    path = Path(installed_domains.installed_registry_path("zcode"))
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == "3.3.2"


# ---------------------------------------------------------------------------
# Python / Node detect_host 一致性（锁信号集合 + 判定顺序 + HOST_INFER_ORDER）
# ---------------------------------------------------------------------------
_NODE_DETECT_SNIPPET = (
    "process.stdout.write(require(process.env.INSTALLED_DOMAINS_MODULE).detectHost());"
)


def _node_detect(home, monkeypatch, env_extra):
    """在清理过泄漏信号的沙箱 env 里跑 Node 侧 detectHost，返回宿主 id。"""
    env = {k: v for k, v in os.environ.items() if k not in _LEAK}
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["INSTALLED_DOMAINS_MODULE"] = str(NODE_MODULE)
    env.update(env_extra)
    p = subprocess.run(
        ["node", "-e", _NODE_DETECT_SNIPPET],
        env=env, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


@pytest.mark.parametrize("env_extra,expected", [
    ({"ZES_GUARD_HOST": "qoder", "ZCODE_SESSION_ID": "s"}, "qoder"),
    ({"ZCODE_SESSION_ID": "s", "CLAUDE_PROJECT_DIR": "p"}, "zcode"),
    ({"CLAUDE_PLUGIN_ROOT": "p"}, "claude-code"),
    ({"QODER_HOME": "q"}, "qoder"),
    ({"CLAUDE_PROJECT_DIR": "p", "QODER_HOME": "q"}, "qoder"),
    ({}, "unknown"),
])
def test_python_node_detect_host_consistency(sandbox, monkeypatch, env_extra, expected):
    """Python detect_host 与 Node detectHost 在同一信号组合下必须一致。"""
    _clean_env(monkeypatch)
    for key, value in env_extra.items():
        monkeypatch.setenv(key, value)

    py = installed_domains.detect_host()
    assert py == expected, f"Python detect_host={py!r}, 期望 {expected!r}"

    if shutil.which("node") is None:
        pytest.skip("环境无 node，跳过 Node 侧一致性用例")
    if not NODE_MODULE.exists():
        pytest.fail(f"Node 模块不存在：{NODE_MODULE}（T-1.2 尚未实现）")

    node = _node_detect(sandbox, monkeypatch, env_extra)
    assert node == expected, f"Node detectHost={node!r}, 期望 {expected!r}"
    assert node == py, "Python 与 Node detect_host 行为不一致"


# ---------------------------------------------------------------------------
# P1-2：Node writeInstalledDomains / loadAllInstalledDomains（Python/Node 互通）
# ---------------------------------------------------------------------------
_NODE_WRITE_SNIPPET = (
    "const mod = require(process.env.INSTALLED_DOMAINS_MODULE);"
    "const hosts = JSON.parse(process.env.NW_HOSTS || '[]');"
    "hosts.forEach(function (h) {"
    "  mod.writeInstalledDomains("
    "    JSON.parse(process.env['NW_DOMS_' + h]), h, process.env.NW_VERSION || '3.3.2');"
    "});"
    "process.stdout.write('ok');"
)

_NODE_READ_ALL_SNIPPET = (
    "const mod = require(process.env.INSTALLED_DOMAINS_MODULE);"
    "const all = mod.loadAllInstalledDomains();"
    "process.stdout.write(JSON.stringify(all === null ? null : Array.from(all).sort()));"
)


def _node_env(home, extra=None):
    """构造剔除宿主信号泄漏、HOME 指向沙箱的 Node 子进程 env。"""
    env = {k: v for k, v in os.environ.items() if k not in _LEAK}
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["INSTALLED_DOMAINS_MODULE"] = str(NODE_MODULE)
    if extra:
        env.update(extra)
    return env


def _node_run(env, snippet):
    p = subprocess.run(
        ["node", "-e", snippet],
        env=env, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, "node rc!=0: %s" % p.stderr
    return p.stdout.strip()


def _require_node():
    if shutil.which("node") is None:
        pytest.skip("环境无 node，跳过 Node 侧用例")
    if not NODE_MODULE.exists():
        pytest.fail(f"Node 模块不存在：{NODE_MODULE}")


def test_node_write_installed_domains_roundtrip_python_reads(sandbox, monkeypatch):
    """Node writeInstalledDomains 写后，Python load_installed_domains 读取一致（格式互通）。"""
    _require_node()
    _clean_env(monkeypatch)
    env = _node_env(sandbox, {
        "NW_HOSTS": json.dumps(["zcode"]),
        "NW_DOMS_zcode": json.dumps(["frontend-client", "backend-architecture"]),
    })
    _node_run(env, _NODE_WRITE_SNIPPET)

    assert installed_domains.load_installed_domains(host="zcode") == {
        "frontend-client", "backend-architecture"}
    # 原子写不残留 tmp
    path = Path(installed_domains.installed_registry_path("zcode"))
    assert list(path.parent.glob("installed-domains.json.tmp*")) == []


def test_node_load_all_installed_domains_all_missing_is_full(sandbox, monkeypatch):
    """三宿主注册表均缺失 → loadAllInstalledDomains 返回 null（全量兼容），
    与 Python 三宿主皆 32 类一致。"""
    _require_node()
    _clean_env(monkeypatch)
    env = _node_env(sandbox)
    all_doms = _node_run(env, _NODE_READ_ALL_SNIPPET)
    assert all_doms == "null", "无注册表时 loadAll 应返回 null：%r" % all_doms

    for host in _HOSTS:
        got = installed_domains.load_installed_domains(host=host)
        assert got == set(installed_domains.CATEGORIES), host
        assert len(got) == 32, host


def test_node_load_all_installed_domains_aggregates_union(sandbox, monkeypatch):
    """三宿主分别写不同领域 → loadAll 返回并集；Python 各宿主读取与之一致。"""
    _require_node()
    _clean_env(monkeypatch)
    env = _node_env(sandbox, {
        "NW_HOSTS": json.dumps(["zcode", "claude-code", "qoder"]),
        "NW_DOMS_zcode": json.dumps(["frontend-client"]),
        "NW_DOMS_claude-code": json.dumps(["data-database", "devops-operations"]),
        "NW_DOMS_qoder": json.dumps(["game-dev"]),
    })
    _node_run(env, _NODE_WRITE_SNIPPET)

    all_doms = _node_run(env, _NODE_READ_ALL_SNIPPET)
    expected = sorted(
        ["frontend-client", "data-database", "devops-operations", "game-dev"])
    assert json.loads(all_doms) == expected, all_doms

    # Python/Node 各宿主读取一致
    assert installed_domains.load_installed_domains(host="zcode") == {"frontend-client"}
    assert installed_domains.load_installed_domains(host="claude-code") == {
        "data-database", "devops-operations"}
    assert installed_domains.load_installed_domains(host="qoder") == {"game-dev"}


def test_node_write_installed_domains_atomic_no_tmp(sandbox, monkeypatch):
    """Node 原子写：完成后不残留 .tmp 文件。"""
    _require_node()
    _clean_env(monkeypatch)
    env = _node_env(sandbox, {
        "NW_HOSTS": json.dumps(["zcode"]),
        "NW_DOMS_zcode": json.dumps(["hr"]),
    })
    _node_run(env, _NODE_WRITE_SNIPPET)
    path = Path(installed_domains.installed_registry_path("zcode"))
    assert list(path.parent.glob("installed-domains.json.tmp*")) == []
