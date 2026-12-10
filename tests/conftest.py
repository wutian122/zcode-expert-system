# -*- coding: utf-8 -*-
"""Global test isolation.

Every test gets its own expert-context directory. Without this, routing tests
write `result-*.json` into the real `~/.zcode/expert-system/context`, and the
200-file LRU can delete a user's genuine history.

Three pieces of host state are redirected per test: the expert-context dir, the
guard key, and the home directory itself. See `isolate_installed_domains` for
why home matters to routing.

Plus `cleanup_repo_ledger`: some plan/triage tests drop
`.superpowers/sdd/dispatch-*/` into the real working tree. That fixture does
**not** redirect anything (redirecting `find_project_root` globally broke
`test_guard_anchor`, whose cases write anchors into `tmp_path`) — it only
removes the directories the test itself created.
"""

import glob
import hashlib
import os
import shutil
import time

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_REPO_SDD = os.path.join(_REPO_ROOT, ".superpowers", "sdd")


@pytest.fixture(autouse=True)
def isolate_expert_context(tmp_path, monkeypatch):
    store = tmp_path / "expert-context"
    store.mkdir()
    monkeypatch.setenv("ZCODE_EXPERT_CONTEXT_DIR", str(store))
    return store


@pytest.fixture(autouse=True)
def cleanup_repo_ledger():
    """清掉本用例往**真实工作树** `.superpowers/sdd/` 写的 dispatch 目录。

    为什么需要：`build_dispatch_plan` 成功时会按 `find_project_root(cwd)` 落盘
    锚点；在仓库内跑测试时 cwd 就是仓库根，于是每次都在真实工作树留目录
    （2026-12-08 实测全量一轮留下 29 个）。

    为什么**不**改写 `find_project_root`：试过，`test_guard_anchor.py` 的用例
    把锚点写到 `tmp_path`，全局重定向后守卫找不到锚点，**41 条测试红**。
    隔离应该加在问题发生的那一层——这里只做「记快照 → 结束后删差集」，
    不改变任何被测行为，因此不会影响需要真实项目根的用例。
    """
    before = set(glob.glob(os.path.join(_REPO_SDD, "dispatch-*")))
    yield
    for d in set(glob.glob(os.path.join(_REPO_SDD, "dispatch-*"))) - before:
        for _ in range(20):
            shutil.rmtree(d, ignore_errors=True)
            if not os.path.isdir(d):
                break
            time.sleep(0.1)
    # sdd 里只剩引擎自写的 .gitignore 时，连同 .superpowers 一起收掉
    try:
        leftover = os.listdir(_REPO_SDD) if os.path.isdir(_REPO_SDD) else []
        if all(x == ".gitignore" for x in leftover):
            for x in leftover:
                os.remove(os.path.join(_REPO_SDD, x))
        if os.path.isdir(_REPO_SDD) and not os.listdir(_REPO_SDD):
            os.rmdir(_REPO_SDD)
        sup = os.path.dirname(_REPO_SDD)
        if os.path.isdir(sup) and not os.listdir(sup):
            os.rmdir(sup)
    except OSError:
        pass


@pytest.fixture(autouse=True)
def isolate_installed_domains(tmp_path, monkeypatch):
    """测试永不读真实「已安装领域」注册表（P0）。

    注册表 `~/.zcode/expert-system/installed-domains.json` 按领域安装（v3.4.2），
    内容因机器而异：开发机可能只装 13/32 域。路由会把「未装领域」降级到已装
    备选，或干脆不选专家（`_no_installed_fallback`）——于是同一份代码在本机红、
    在全量安装的机器上绿，而断言本身没变。修前实测：13 域机器 15 failed，
    强制全量后 10 个转绿。

    做法是让真实注册表**不存在**，而不是把某个函数 mock 成全集：

    - `load_installed_domains` 的设计契约是「注册表缺失 → 全量 32 类」
      （`scripts/installed_domains.py:119-122`、§1.2.3 向后兼容），所以把
      `HOME` 指到 `tmp_path` 后，未 mock 的路径天然得到全量，与生产逻辑同构。
    - mock 函数只能盖住被 mock 的那一处导入；本仓有两条独立读取链
      （`zcode_expert_system._installed_domains` 与
      `zcode_dev_workflow._load_installed_domains`），漏一条就仍会漂移。
    - 想验证「未装领域」语义的用例（`test_domain_not_installed.py`、
      `test_workflow_applicable.py`）本来就自己 monkeypatch 或直接写注册表，
      优先级更高，不受本 fixture 影响。

    `lru_cache` 以 host 为键缓存了上一次的读取结果，跨用例会串味，故进出各失效
    一次。`HOME`/`USERPROFILE` 同时设置：Unix 读前者，Windows 的
    `os.path.expanduser` 与 node `os.homedir()` 读后者。
    """
    home = tmp_path / "isolated-home"
    home.mkdir()
    for key, value in (
        ("HOME", str(home)),
        ("USERPROFILE", str(home)),
        ("HOMEDRIVE", home.drive or "C:"),
        # Windows 的 expanduser 会优先拼 HOMEDRIVE + HOMEPATH；只设 HOME 时
        # 在部分 Python 版本上仍解析到真实用户目录。
        ("HOMEPATH", str(home)[len(home.drive):] if home.drive else str(home)),
    ):
        monkeypatch.setenv(key, value)

    # 2026-12-09：Claude Code 项目级部署注册表（<cwd>/.claude/agents/.zes-registry.json）
    # 同样不得影响测试——指向一个**不存在的隔离路径**，让「仓库根有没有部署文件」
    # 与测试结果无关（否则绿色会随开发机状态漂移）。
    #
    # 注意不能用空字符串：Windows 的 CreateProcess 丢弃空值环境变量，
    # 子进程（triage 用 subprocess 真跑 CLI）读到的会是 None，分支反而被启用
    # ——实测导致 test_workflow_applicable 两条用例在推出试点部署后变红。
    monkeypatch.setenv("ZES_CLAUDE_AGENTS_REGISTRY",
                       str(tmp_path / "no-claude-agents-registry.json"))

    # 2026-12-10：宿主判定新增 claude-code 信号（AI_AGENT / CLAUDE_CODE_SESSION_ID）。
    # 在 Claude Code 会话里跑 pytest 时这些变量真实存在，会让守卫把 host 判成
    # claude-code、审计落 ~/.claude——与「测试永不读真实宿主配置」的隔离契约冲突
    # （实测 52 failed 的根因）。全局清掉，需要这些信号的用例自行设置。
    for key in ("AI_AGENT", "CLAUDECODE", "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.delenv(key, raising=False)

    _invalidate_installed_domains_cache()
    yield home
    _invalidate_installed_domains_cache()
    return None


def _invalidate_installed_domains_cache():
    """尽力失效已装领域的 lru_cache；模块不可导入时静默跳过。

    生产侧 `invalidate_installed_domains()` 是公开 API，但本仓库在被单独复制
    出去做单元测试时可能没有 `scripts/`，故不能让它在 import 期抛错。
    """
    try:
        from installed_domains import invalidate_installed_domains
    except ImportError:
        return
    try:
        invalidate_installed_domains()
    except Exception:
        pass


@pytest.fixture(autouse=True)
def isolate_guard_key(tmp_path, monkeypatch):
    """测试永不读真实密钥（M3）：默认注入一次性随机密钥。

    真实密钥位于 `~/.<host>/expert-system/guard/guard.key`；若测试无意间读到
    它，断言会随开发机状态漂移（有密钥的机器绿、CI 红）。需要固定密钥的用例
    用 `guard_key` fixture 覆盖本值。
    """
    if os.environ.get("ZES_GUARD_KEY_FILE"):
        return None
    key_file = tmp_path / "guard-autouse" / "guard.key"
    key_file.parent.mkdir(parents=True, exist_ok=True)
    key_file.write_text(hashlib.sha256(os.urandom(32)).hexdigest() + "\n",
                        encoding="utf-8")
    monkeypatch.setenv("ZES_GUARD_KEY_FILE", str(key_file))
    return key_file


@pytest.fixture
def guard_key(tmp_path, monkeypatch):
    """M3：每例随机锚点签名密钥，经 ZES_GUARD_KEY_FILE 注入。

    测试**永不**读真实密钥（`~/.<host>/expert-system/guard/guard.key`）：
    环境变量优先，且本次 fixture 一定存在，所以 fallback 候选不会命中。
    密钥内容取 64 hex（=32 字节），与安装器生成格式一致。
    """
    key_file = tmp_path / "guard" / "guard.key"
    key_file.parent.mkdir(parents=True, exist_ok=True)
    seed = os.urandom(32) + str(tmp_path).encode("utf-8")
    key_file.write_text(hashlib.sha256(seed).hexdigest() + "\n", encoding="utf-8")
    monkeypatch.setenv("ZES_GUARD_KEY_FILE", str(key_file))
    return key_file
