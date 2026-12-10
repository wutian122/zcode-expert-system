# -*- coding: utf-8 -*-
"""T-6.1 注册表模块单测（与 T-1.1 / T-1.2 同批落地；v3.4.0 起仅 ZCode 宿主）。

覆盖用例（注册表部分）：
- test_registry_roundtrip：写后读幂等（tmp + rename），cache_clear 后重读一致
- test_registry_missing_is_full：无注册表 → 全量 32 类（向后兼容）
- test_registry_corrupt_is_full：损坏 JSON → 全量 32 类
- test_registry_path_only_zcode：注册表固定落 ~/.zcode，其他宿主 id 拒绝
- test_is_domain_installed：成员判断
- test_detect_host_zcode_signals：ZCODE_* 命中 → zcode（CLAUDE_* 并存不影响）
- test_detect_host_ignores_claude_signals / _qoder_signals：已移除宿主的信号不再被识别
- test_detect_host_zes_guard_highest：ZES_GUARD_HOST 最高优先；已移除宿主的值不被接受
- test_detect_host_directory_inference：无信号时按 ~/.zcode 目录推断
- test_invalidate_lru_cache：失效后重读
- test_python_node_detect_host_consistency：Python/Node detect_host 行为一致
  （锁信号项集合 + 判定顺序）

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

# 版本真值以 package.json 为准（2026-12-09）：测试不写死版本号，
# 否则每次发版都要改测试，而「改测试让它过」正是要避免的。
_PKG_VERSION = json.loads(
    (Path(__file__).resolve().parent.parent / "package.json")
    .read_text(encoding="utf-8"))["version"]

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PROJECT_ROOT / "scripts"
NODE_MODULE = SCRIPTS / "installed-domains.js"

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import installed_domains  # noqa: E402

# 父进程真实 env 中的宿主信号必须整体剔除，否则本机 ZCode 会话注入的变量会污染
# detect_host 判定。ZCode 自身会注入 CLAUDE_PROJECT_DIR / CLAUDE_SESSION_ID 等
# （Claude Code 兼容约定），它们不是宿主信号，但同样清掉以保证隔离。
_LEAK = (
    "ZES_GUARD_HOST",
    "CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR",
    "ZCODE_PLUGIN_ROOT", "ZCODE_HOME", "ZCODE_SESSION_ID",
    "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION",
)


# ---------------------------------------------------------------------------
# 安全闸：沙箱 fixture（绝不接触真实 ~/.zcode）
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


def test_registry_path_only_zcode(sandbox, monkeypatch):
    """注册表固定落 ~/.zcode；已移除宿主的 id 一律拒绝（不落别的目录）。"""
    _clean_env(monkeypatch)
    z = str(installed_domains.installed_registry_path("zcode"))
    assert z.endswith(os.path.join(".zcode", "expert-system", "installed-domains.json"))
    assert z.startswith(str(sandbox))

    for removed in ("claude-code", "qoder", "unknown"):
        with pytest.raises(ValueError):
            installed_domains.installed_registry_path(removed)


def test_is_domain_installed(sandbox):
    path = installed_domains.installed_registry_path("zcode")
    _write_registry(path, ["frontend-client"])

    assert installed_domains.is_domain_installed("frontend-client", host="zcode") is True
    assert installed_domains.is_domain_installed("data-database", host="zcode") is False


# ---------------------------------------------------------------------------
# detect_host 信号优先级
# ---------------------------------------------------------------------------
def test_detect_host_zcode_signals(sandbox, monkeypatch):
    """ZCode 会话会同时带 CLAUDE_*：只要 ZCODE_* 命中就是 zcode。"""
    _clean_env(monkeypatch)
    monkeypatch.setenv("ZCODE_SESSION_ID", "sess_x")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", "E:/proj")
    assert installed_domains.detect_host() == "zcode"


def test_detect_host_ignores_claude_signals(sandbox, monkeypatch):
    """CLAUDE_* 是 ZCode 也会注入的兼容变量，不是宿主信号：无 ZCODE_*、无 ~/.zcode → unknown。"""
    _clean_env(monkeypatch)
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", "E:/claude")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", "E:/proj")
    assert installed_domains.detect_host() == "unknown"


def test_detect_host_ignores_qoder_signals(sandbox, monkeypatch):
    """Qoder 信号不再被识别。"""
    _clean_env(monkeypatch)
    monkeypatch.setenv("QODER_HOME", "C:/qoder")
    monkeypatch.setenv("QODER_PRODUCT_ID", "x")
    assert installed_domains.detect_host() == "unknown"


def test_detect_host_zes_guard_highest(sandbox, monkeypatch):
    _clean_env(monkeypatch)
    monkeypatch.setenv("ZES_GUARD_HOST", "zcode")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", "E:/proj")
    assert installed_domains.detect_host() == "zcode"


def test_detect_host_zes_guard_rejects_removed_hosts(sandbox, monkeypatch):
    """ZES_GUARD_HOST 只接受合法宿主（zcode / claude-code）；未知值不生效。

    2026-12-10：claude-code 恢复为合法宿主（验收 X-宿主）。
    """
    _clean_env(monkeypatch)
    monkeypatch.setenv("ZES_GUARD_HOST", "qoder")
    assert installed_domains.detect_host() == "unknown"

    monkeypatch.setenv("ZES_GUARD_HOST", "claude-code")
    assert installed_domains.detect_host() == "claude-code"

    monkeypatch.delenv("ZES_GUARD_HOST")
    monkeypatch.setenv("ZCODE_RUNTIME_ENV", "production")
    assert installed_domains.detect_host() == "zcode"


def test_detect_host_directory_inference(sandbox, monkeypatch):
    """无显式信号时只看 ~/.zcode；别的宿主目录存在不参与推断。"""
    _clean_env(monkeypatch)
    (sandbox / ".claude").mkdir()
    (sandbox / ".qoder").mkdir()
    assert installed_domains.detect_host() == "unknown"

    (sandbox / ".zcode").mkdir()
    assert installed_domains.detect_host() == "zcode"

    (sandbox / ".zcode").rmdir()
    assert installed_domains.detect_host() == "unknown"


def test_invalidate_lru_cache(sandbox):
    """缓存契约（2026-12-08 变更）：注册表文件一变即自动失效；invalidate 仍可调用。

    旧契约是「改写文件但不失效 → 缓存返回旧值」，且只由写入 API 失效。
    该行为已判定为缺陷：第三方进程（手工编辑、另一版本安装器）直接覆写注册表
    后，本进程会一直读到旧值。现在缓存键含文件指纹，旧值不再被返回。
    """
    path = installed_domains.installed_registry_path("zcode")
    _write_registry(path, ["frontend-client"])
    first = installed_domains.load_installed_domains(host="zcode")
    assert first == {"frontend-client"}

    # 文件未变：应命中缓存且结果一致
    assert installed_domains.load_installed_domains(host="zcode") == first
    assert installed_domains._load_installed_domains_cached.cache_info().hits >= 1

    # 改写文件、**不**手动失效：必须读到新值（修前返回旧值）
    _write_registry(path, ["data-database"])
    assert installed_domains.load_installed_domains(host="zcode") == {"data-database"}

    # invalidate 仍为公开 API：调用不报错，之后照常读到当前值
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
    assert payload["version"] == _PKG_VERSION, (
        "注册表版本 %r 与 package.json %r 不一致" % (payload["version"], _PKG_VERSION))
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
    """host=unknown / 已移除宿主：优雅跳过，返回 False + sync_warning，不写文件。"""
    for host in ("unknown", "claude-code", "qoder"):
        ok = installed_domains.write_installed_domains(["frontend-client"], host=host)
        assert ok is False, host
        err = capsys.readouterr().err
        assert "sync_warning" in err, "host=%s 未发 sync_warning：%r" % (host, err)

    # 不得在沙箱里留下任何注册表（含别的宿主目录）
    written = list(sandbox.rglob("installed-domains.json"))
    assert written == [], "跳过写入却留下了注册表：%s" % written


def test_write_installed_domains_default_version(sandbox):
    """默认 version 参数随 package.json 同步（不写死，发版不用改测试）。"""
    installed_domains.write_installed_domains(["hr"], host="zcode")
    path = Path(installed_domains.installed_registry_path("zcode"))
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == _PKG_VERSION, (
        "注册表版本 %r 与 package.json %r 不一致" % (payload["version"], _PKG_VERSION))


# ---------------------------------------------------------------------------
# Python / Node detect_host 一致性（锁信号集合 + 判定顺序）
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
    ({"ZES_GUARD_HOST": "zcode", "CLAUDE_PROJECT_DIR": "p"}, "zcode"),
    ({"ZCODE_SESSION_ID": "s", "CLAUDE_PROJECT_DIR": "p"}, "zcode"),
    ({"ZCODE_RUNTIME_ENV": "production"}, "zcode"),
    ({"CLAUDE_PLUGIN_ROOT": "p"}, "unknown"),
    ({"CLAUDE_PROJECT_DIR": "p", "QODER_HOME": "q"}, "unknown"),
    ({"ZES_GUARD_HOST": "qoder"}, "unknown"),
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


def test_python_node_host_tables_consistent():
    """Python 与 Node 的宿主信号表必须逐字一致（两处同源副本的硬锁定）。"""
    if shutil.which("node") is None or not NODE_MODULE.exists():
        pytest.skip("环境无 node 或 Node 模块不存在")
    snippet = (
        "const m = require(process.env.INSTALLED_DOMAINS_MODULE);"
        "process.stdout.write(JSON.stringify({"
        "ids: m.HOST_IDS, signals: m.HOST_ENV_SIGNALS, infer: m.HOST_INFER_ORDER}));"
    )
    env = dict(os.environ)
    env["INSTALLED_DOMAINS_MODULE"] = str(NODE_MODULE)
    p = subprocess.run(["node", "-e", snippet], env=env,
                       capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    # 2026-12-10：不硬编码宿主表——Python 与 Node 逐字一致即通过
    # （claude-code 恢复为合法宿主后，硬编码 ["zcode"] 会与实现漂移）。
    assert got["ids"] == list(installed_domains._HOST_IDS)
    assert got["infer"] == list(installed_domains.HOST_INFER_ORDER) == ["zcode"]
    py_signals = [[host, list(vars_)] for host, vars_ in installed_domains.HOST_ENV_SIGNALS]
    assert got["signals"] == py_signals


# ---------------------------------------------------------------------------
# P1-2：Node writeInstalledDomains / loadAllInstalledDomains（Python/Node 互通）
# ---------------------------------------------------------------------------
_NODE_WRITE_SNIPPET = (
    "const mod = require(process.env.INSTALLED_DOMAINS_MODULE);"
    "const hosts = JSON.parse(process.env.NW_HOSTS || '[]');"
    "hosts.forEach(function (h) {"
    "  mod.writeInstalledDomains("
    "    JSON.parse(process.env['NW_DOMS_' + h]), h, process.env.NW_VERSION);"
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
    # 与 test_domain_menu._node 同因：text=True 只解码不指定编码，中文 Windows
    # 默认 GBK；node 输出含中文时读线程抛 UnicodeDecodeError，stdout 变 None。
    p = subprocess.run(
        ["node", "-e", snippet],
        env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30)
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


def test_node_write_installed_domains_removed_host_returns_false(sandbox, monkeypatch):
    """Node 侧对已移除宿主的写入必须返回 false 且不落任何文件。"""
    _require_node()
    _clean_env(monkeypatch)
    for host in ("claude-code", "qoder"):
        env = _node_env(sandbox, {
            "NW_HOSTS": json.dumps([host]),
            "NW_DOMS_" + host: json.dumps(["frontend-client"]),
        })
        _node_run(env, _NODE_WRITE_SNIPPET)
    written = list(sandbox.rglob("installed-domains.json"))
    assert written == [], "已移除宿主的写入却落了文件：%s" % written


def test_node_load_all_installed_domains_missing_is_full(sandbox, monkeypatch):
    """注册表缺失 → loadAllInstalledDomains 返回 null（全量兼容），
    与 Python 侧 32 类全集一致。"""
    _require_node()
    _clean_env(monkeypatch)
    env = _node_env(sandbox)
    all_doms = _node_run(env, _NODE_READ_ALL_SNIPPET)
    assert all_doms == "null", "无注册表时 loadAll 应返回 null：%r" % all_doms

    got = installed_domains.load_installed_domains(host="zcode")
    assert got == set(installed_domains.CATEGORIES)
    assert len(got) == 32


def test_node_load_all_installed_domains_reads_zcode_registry(sandbox, monkeypatch):
    """Node 写、loadAll 读、Python 读三方一致。"""
    _require_node()
    _clean_env(monkeypatch)
    env = _node_env(sandbox, {
        "NW_HOSTS": json.dumps(["zcode"]),
        "NW_DOMS_zcode": json.dumps(["frontend-client", "data-database"]),
    })
    _node_run(env, _NODE_WRITE_SNIPPET)

    all_doms = _node_run(env, _NODE_READ_ALL_SNIPPET)
    assert json.loads(all_doms) == ["data-database", "frontend-client"], all_doms
    assert installed_domains.load_installed_domains(host="zcode") == {
        "frontend-client", "data-database"}


def test_node_load_all_installed_domains_empty_registry_is_empty_set(sandbox, monkeypatch):
    """注册表存在但为空 → 返回空集（不是 null）：未装任何领域时守卫白名单应收窄为空。"""
    _require_node()
    _clean_env(monkeypatch)
    env = _node_env(sandbox, {
        "NW_HOSTS": json.dumps(["zcode"]),
        "NW_DOMS_zcode": json.dumps([]),
    })
    _node_run(env, _NODE_WRITE_SNIPPET)

    all_doms = _node_run(env, _NODE_READ_ALL_SNIPPET)
    assert json.loads(all_doms) == [], all_doms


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


def test_cache_invalidates_when_registry_changed_externally(tmp_path, monkeypatch):
    """注册表被**外部进程**改写后，不调 invalidate 也必须读到新值。

    修前缓存只按 host 键，仅由写入 API / 安装器失效——第三方进程（手工编辑、
    另一版本的安装器）直接覆写注册表后，本进程会一直读到旧值。
    """
    import json as _json
    import os as _os
    import installed_domains as _idm

    home = tmp_path / "home"
    reg_dir = home / ".zcode" / "expert-system"
    reg_dir.mkdir(parents=True)
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(home))
    monkeypatch.setenv("HOMEDRIVE", home.drive or "C:")
    monkeypatch.setenv("HOMEPATH", str(home)[len(home.drive):])
    _idm.invalidate_installed_domains()

    reg = reg_dir / "installed-domains.json"

    def write(domains):
        reg.write_text(_json.dumps({"version": _PKG_VERSION, "host": "zcode",
                                    "domains": domains}), encoding="utf-8")
        # 部分文件系统 mtime 精度不足以区分连续写入，显式推进 mtime
        st = _os.stat(reg)
        _os.utime(reg, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

    write(["frontend-client"])
    assert _idm.load_installed_domains(host="zcode") == {"frontend-client"}
    write(["frontend-client", "game-dev"])
    assert _idm.load_installed_domains(host="zcode") == {"frontend-client", "game-dev"}, \
        "外部改写注册表后仍读到旧值（缓存未随文件失效）"
    write([])
    assert _idm.load_installed_domains(host="zcode") == set()
    reg.unlink()
    assert len(_idm.load_installed_domains(host="zcode")) == 32, \
        "注册表被删除后应回到全量兼容"
    _idm.invalidate_installed_domains()


def test_load_installed_domains_filters_like_node_side(tmp_path, monkeypatch):
    """Python 侧与 Node 侧读同一份含脏数据的注册表，结果必须一致。"""
    import json as _json
    import subprocess
    import shutil as _sh
    import installed_domains as _idm

    home = tmp_path / "home"
    reg_dir = home / ".zcode" / "expert-system"
    reg_dir.mkdir(parents=True)
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(home))
    monkeypatch.setenv("HOMEDRIVE", home.drive or "C:")
    monkeypatch.setenv("HOMEPATH", str(home)[len(home.drive):])
    _idm.invalidate_installed_domains()
    (reg_dir / "installed-domains.json").write_text(_json.dumps({
        "version": _PKG_VERSION, "host": "zcode",
        "domains": ["frontend-client", "bogus", "frontend-client", 42,
                    "legal-compliance"]}), encoding="utf-8")

    py = sorted(_idm.load_installed_domains(host="zcode"))
    assert py == ["frontend-client", "legal-compliance"]

    if _sh.which("node") is None:
        return  # 无 node 的机器只验 Python 侧
    root = Path(__file__).resolve().parent.parent
    script = tmp_path / "chk.js"
    script.write_text(
        "const path=require('path');const m=require(path.join(process.argv[2],"
        "'scripts','installed-domains.js'));"
        "console.log(JSON.stringify(m.loadInstalledDomains('zcode')));", encoding="utf-8")
    p = subprocess.run(["node", str(script), str(root)], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=60)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout) == py, (
        "两侧口径不一致：py=%s node=%s" % (py, p.stdout.strip()))
    _idm.invalidate_installed_domains()
