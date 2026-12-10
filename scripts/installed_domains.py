#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""installed_domains — 已安装领域注册表读写 + 宿主识别（T-1.1 / T-1.3）。

注册表格式（`~/.zcode/expert-system/installed-domains.json`）：

    {"version":"3.4.0","host":"zcode",
     "domains":["frontend-client",...],"updatedAt":"..."}

设计要点：
- 向后兼容：注册表不存在 / 不可读 / JSON 损坏 → 视为全量安装（32 类全集）。
  老用户升级（P2=A 之前的历史全量安装）无注册表，不得因缺文件而全量阻断。
- 仅 ZCode 宿主（v3.4.0 起）：Claude Code / Qoder 适配已移除，注册表固定落 `~/.zcode`。
- `detect_host()` 对齐 Node 侧 `HOST_ENV_SIGNALS`（与 `hooks/guard-dispatch.mjs` 同源）：
  `ZES_GUARD_HOST` 最高，其次 ZCODE_* 宿主信号，再退目录推断（`~/.zcode` 存在），
  都无 → unknown。ZCode 会话会同时注入 `CLAUDE_PROJECT_DIR` 等 CLAUDE_* 变量，
  它们**不是**宿主信号。
  **不触碰** `_qualified_subagent_type` 旧契约。
- `load_installed_domains()` 用 `functools.lru_cache` 按 `(宿主, 注册表文件指纹)` 缓存；
  注册表文件一变缓存自动失效（含被外部进程直接改写），写入 API 另会调
  `invalidate_installed_domains()` 主动清空。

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

# 显式宿主信号（与 hooks/guard-dispatch.mjs 的 HOST_ENV_SIGNALS 逐字一致）。
# 2026-12-10：加 claude-code 信号（验收 X-宿主）——ZCode 注入的是
# CLAUDE_PROJECT_DIR 等兼容变量（不在名单内）；AI_AGENT / CLAUDE_CODE_SESSION_ID
# 是 Claude Code 运行时会话特有。zcode 排前，两宿主变量同时出现仍判 zcode。
HOST_ENV_SIGNALS = (
    ("zcode", ("ZCODE_PLUGIN_ROOT", "ZCODE_HOME", "ZCODE_SESSION_ID",
               "ZCODE_RUNTIME_ENV", "ZCODE_APP_VERSION")),
    ("claude-code", ("AI_AGENT", "CLAUDE_CODE_SESSION_ID")),
)

# 无显式信号时的目录推断顺序（对齐 hooks/guard-dispatch.mjs 的 HOST_INFER_ORDER）。
HOST_INFER_ORDER = ("zcode",)

_HOST_IDS = ("zcode", "claude-code")


def _home() -> str:
    return os.path.expanduser("~")


def _is_dir(path: str) -> bool:
    try:
        return os.path.isdir(path)
    except OSError:
        return False


def detect_host() -> str:
    """宿主判定，返回 str ∈ {zcode, unknown}。

    1. ZES_GUARD_HOST（显式强制，须为合法宿主 id）最高优先；
    2. 显式信号按 HOST_ENV_SIGNALS，先命中先返回；
    3. 目录证据：expert-system/guard 存在(2) > 家目录存在(1) > 无(0)；
    4. 都无 → unknown。

    **不修改** `_qualified_subagent_type` 旧契约（派发名格式与宿主识别是两件事）。
    """
    forced = str(os.environ.get("ZES_GUARD_HOST") or "").strip().lower()
    if forced in _HOST_IDS:
        return forced

    for host, vars_ in HOST_ENV_SIGNALS:
        if any(os.environ.get(v) for v in vars_):
            return host

    zcode_home = os.path.join(_home(), ".zcode")
    if _is_dir(os.path.join(zcode_home, "expert-system", "guard")) \
            or _is_dir(zcode_home):
        return "zcode"
    return "unknown"


def installed_registry_path(host: str) -> str:
    """注册表绝对路径 `~/.zcode/expert-system/installed-domains.json`。

    host 仅支持 'zcode'；其他值抛 ValueError。
    """
    if host != "zcode":
        raise ValueError("unknown host: %r（应为 %s）" % (host, _HOST_IDS))
    return os.path.join(_home(), ".zcode", "expert-system", "installed-domains.json")


def _registry_fingerprint(host: str):
    """注册表文件的指纹 `(路径, st_mtime_ns, st_size)`；取不到 stat 时各分量退化为占位。

    作为缓存键的一部分（2026-12-08）：修前缓存只按 host 键，**仅**由写入 API /
    安装器失效。若第三方进程（手工编辑、另一个版本的安装器）在两次读取之间直接
    覆写了注册表，本进程会一直读到旧值，直到有人调用
    `invalidate_installed_domains()`——而「读侧」根本无从知道该调它。
    现在把文件指纹并进键里：文件一变，键就变，旧缓存自然不再命中。
    """
    path = installed_registry_path(host)
    try:
        st = os.stat(path)
        return (path, st.st_mtime_ns, st.st_size)
    except OSError:
        # 文件不存在 / 不可读：指纹只用路径。此时读侧会走「全量兼容」兜底；
        # 之后文件若被创建，stat 成功 → 指纹变化 → 重新读取。
        return (path, None, None)


@lru_cache(maxsize=16)
def _load_installed_domains_cached(host: str, fingerprint):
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
    结果按 `(host, 注册表文件指纹)` 缓存：注册表文件一变（无论经写入 API 还是
    被外部进程直接改写），缓存自动失效；写入 API 仍会调
    `invalidate_installed_domains()` 主动清空。
    """
    if host is None:
        host = detect_host()
    return set(_load_installed_domains_cached(host, _registry_fingerprint(host)))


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


def write_installed_domains(domains, host=None, version="3.5.2") -> bool:
    """原子写已安装领域注册表（tmp + os.replace）。

    格式与 `load_installed_domains` / Node 侧 `installed-domains.js` 同源：
        {"version", "host", "domains", "updatedAt"}

    参数：
      - domains：领域 slug 可迭代对象（去重保序，仅保留 categories.json 合法键）。
      - host：None 时按 `detect_host()` 解析；'unknown' → 优雅跳过。
      - version：注册表版本号，默认 "3.5.2"（须随 package.json 版本同步；
        调用方通常显式传入，但默认值过时会让未来的调用方写入旧版本号）。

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
