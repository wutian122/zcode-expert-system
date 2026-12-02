#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""installed_domains — 已安装领域注册表读写 + 宿主识别（T-1.1 / T-1.3）。

注册表格式（`~/.＜host实际目录＞/expert-system/installed-domains.json`）：

    {"version":"3.4.0","host":"zcode",
     "domains":["frontend-client",...],"updatedAt":"..."}

设计要点：
- 向后兼容：注册表不存在 / 不可读 / JSON 损坏 → 视为全量安装（32 类全集）。
  老用户升级（P2=A 之前的历史全量安装）无注册表，不得因缺文件而全量阻断。
- 按宿主分开：`zcode`→`~/.zcode`、`claude-code`→`~/.claude`、
  `qoder`→`QODER_HOME` 或探测 `.qoder`/`.qoder-cn`（与 guard `hostHomes` 同源）。
- `detect_host()` 对齐 Node 侧 `HOST_ENV_SIGNALS`（`hooks/guard-dispatch.mjs:133-140`）：
  `ZES_GUARD_HOST` 最高，其次 zcode > qoder > claude-code，再退目录推断
  （zcode > claude-code > qoder），都无 → unknown。
  **不触碰** `_qualified_subagent_type`（`zcode_expert_system.py:1294-1302`）旧契约。
- `load_installed_domains()` 用 `functools.lru_cache(maxsize=4)` 按宿主键缓存；
  安装/卸载写注册表后调 `invalidate_installed_domains()` 失效。

本模块为纯读写 + 宿主解析工具，不修改 `zcode_expert_system.py` 任何既有函数。
"""

import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from functools import lru_cache

from zcode_expert_system import CATEGORIES

__all__ = [
    "CATEGORIES",
    "load_installed_domains",
    "write_installed_domains",
    "installed_registry_path",
    "is_domain_installed",
    "invalidate_installed_domains",
    "detect_host",
    "HOST_ENV_SIGNALS",
    "HOST_INFER_ORDER",
]

# 显式宿主信号（与 hooks/guard-dispatch.mjs:133-138 的 HOST_ENV_SIGNALS 逐字一致）。
# 顺序即判定顺序：zcode > qoder > claude-code（Qoder 是 Claude 兼容 fork，须先于 claude）。
HOST_ENV_SIGNALS = (
    ("zcode", ("ZCODE_PLUGIN_ROOT", "ZCODE_HOME", "ZCODE_SESSION_ID",
               "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION")),
    ("qoder", ("QODER_HOME", "QODER_PRODUCT_ID")),
    ("claude-code", ("CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR")),
)

# 无显式信号时的目录推断顺序（对齐 hooks/guard-dispatch.mjs:140 的 HOST_INFER_ORDER）。
HOST_INFER_ORDER = ("zcode", "claude-code", "qoder")

_HOST_IDS = ("zcode", "claude-code", "qoder")


def _home() -> str:
    return os.path.expanduser("~")


def _is_dir(path: str) -> bool:
    try:
        return os.path.isdir(path)
    except OSError:
        return False


def _qoder_home():
    """Qoder 用户级目录：QODER_HOME > ~/.qoder（存在）> ~/.qoder-cn（存在）> None。"""
    env = os.environ.get("QODER_HOME")
    if env:
        return env
    std = os.path.join(_home(), ".qoder")
    if _is_dir(std):
        return std
    cn = os.path.join(_home(), ".qoder-cn")
    return cn if _is_dir(cn) else None


def _host_homes(host: str):
    """宿主用户级目录候选（qoder 两版各自独立，与 guard hostHomes 同源）。"""
    if host == "qoder":
        return [os.path.join(_home(), ".qoder"), os.path.join(_home(), ".qoder-cn")]
    return [os.path.join(_home(), ".claude" if host == "claude-code" else ".zcode")]


def detect_host() -> str:
    """宿主判定，返回 str ∈ {zcode, claude-code, qoder, unknown}。

    1. ZES_GUARD_HOST（显式强制，须为合法宿主 id）最高优先；
    2. 显式信号按 HOST_ENV_SIGNALS 顺序，先命中先返回（zcode > qoder > claude-code）；
    3. 目录证据按 HOST_INFER_ORDER（zcode > claude-code > qoder）：
       expert-system/guard 存在(2) > 家目录存在(1) > 无(0)；
    4. 都无 → unknown。

    **不修改** `_qualified_subagent_type` 旧契约（派发名格式与宿主识别是两件事）。
    """
    forced = str(os.environ.get("ZES_GUARD_HOST") or "").strip().lower()
    if forced in _HOST_IDS:
        return forced

    for host, vars_ in HOST_ENV_SIGNALS:
        if any(os.environ.get(v) for v in vars_):
            return host

    best = "unknown"
    score = 0
    for host in HOST_INFER_ORDER:
        s = 0
        for h in _host_homes(host):
            if _is_dir(os.path.join(h, "expert-system", "guard")):
                s = 2
                break
            if _is_dir(h):
                s = 1
        if s > score:
            best = host
            score = s
    return best


def installed_registry_path(host: str) -> str:
    """注册表绝对路径 `<hostHome>/expert-system/installed-domains.json`。

    host ∈ {zcode, claude-code, qoder}；未知 host 抛 ValueError。
    """
    if host == "zcode":
        base = os.path.join(_home(), ".zcode")
    elif host == "claude-code":
        base = os.path.join(_home(), ".claude")
    elif host == "qoder":
        qh = _qoder_home()
        base = qh if qh else os.path.join(_home(), ".qoder")
    else:
        raise ValueError("unknown host: %r（应为 %s）" % (host, _HOST_IDS))
    return os.path.join(base, "expert-system", "installed-domains.json")


@lru_cache(maxsize=4)
def _load_installed_domains_cached(host: str):
    path = installed_registry_path(host)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        domains = data.get("domains")
        if isinstance(domains, list):
            # 只保留 categories.json 合法键，去重保序
            valid = set(CATEGORIES)
            seen = []
            for slug in domains:
                if isinstance(slug, str) and slug in valid and slug not in seen:
                    seen.append(slug)
            return frozenset(seen)
    except (OSError, ValueError, TypeError, AttributeError):
        # 不存在 / 不可读 / JSON 损坏 / 结构异常 → 全量兼容
        pass
    return frozenset(CATEGORIES)


def load_installed_domains(host=None) -> set:
    """读取已安装领域集合。

    host=None 时按 `detect_host()` 解析。注册表缺失 / 损坏 → 返回全量 32 类全集。
    结果按 host 键 `lru_cache(maxsize=4)` 缓存；写注册表后须调
    `invalidate_installed_domains()` 失效。
    """
    if host is None:
        host = detect_host()
    return set(_load_installed_domains_cached(host))


def is_domain_installed(category: str, host=None) -> bool:
    """`category` 是否已安装（在注册表 domains 集合内）。"""
    return category in load_installed_domains(host=host)


def _sync_warning(message: str) -> None:
    """向 stderr 打一行 sync_warning（不抛异常，不阻断调用方）。"""
    try:
        sys.stderr.write("[installed_domains] sync_warning: %s\n" % message)
    except Exception:
        # stderr 已关闭等极端场景：静默吞掉，绝不让告警升级成异常
        pass


def write_installed_domains(domains, host=None, version="3.4.0") -> bool:
    """原子写已安装领域注册表（tmp + os.replace）。

    格式与 `load_installed_domains` / Node 侧 `installed-domains.js` 同源：
        {"version", "host", "domains", "updatedAt"}

    参数：
      - domains：领域 slug 可迭代对象（去重保序，仅保留 categories.json 合法键）。
      - host：None 时按 `detect_host()` 解析；'unknown' → 优雅跳过。
      - version：注册表版本号，默认 "3.4.0"。

    返回：
      - True：写入成功（并已 `invalidate_installed_domains()` 失效缓存）。
      - False：host=unknown / 路径不可解析 / 写入失败（均发 sync_warning，不抛）。
    """
    if host is None:
        host = detect_host()
    if host == "unknown" or host not in _HOST_IDS:
        _sync_warning(
            "host=%r 无法解析注册表路径，跳过写入（卸载/守卫将按全量兼容）"
            % (host,))
        return False

    try:
        target = installed_registry_path(host)
    except ValueError as exc:
        _sync_warning("host=%r 注册表路径解析失败，跳过写入：%s" % (host, exc))
        return False

    # 去重保序 + 仅保留合法 slug（与读侧口径一致）
    valid = set(CATEGORIES)
    seen = []
    for slug in domains:
        if isinstance(slug, str) and slug in valid and slug not in seen:
            seen.append(slug)

    payload = {
        "version": version,
        "host": host,
        "domains": seen,
        "updatedAt": datetime.now(timezone.utc).isoformat(
            timespec="milliseconds").replace("+00:00", "Z"),
    }

    parent = os.path.dirname(target)
    tmp = None
    try:
        if parent:
            os.makedirs(parent, exist_ok=True)
        # 同目录临时文件（保证 os.replace 原子性），用完即删
        fd, tmp = tempfile.mkstemp(
            prefix="installed-domains.json.", suffix=".tmp", dir=parent or None)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp, target)
        tmp = None
    except OSError as exc:
        _sync_warning("写入注册表失败（%s），跳过：%s" % (host, exc))
        return False
    finally:
        # 失败路径清理残留 tmp（成功路径 tmp 已置 None）
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    invalidate_installed_domains()
    return True


def invalidate_installed_domains(host=None) -> None:
    """清 `load_installed_domains` 的 lru_cache。

    host 参数保留以对齐 API；lru_cache 不支持按键清除，故统一全清。
    """
    _load_installed_domains_cached.cache_clear()