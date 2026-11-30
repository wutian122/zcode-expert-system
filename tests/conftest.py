# -*- coding: utf-8 -*-
"""Global test isolation.

Every test gets its own expert-context directory. Without this, routing tests
write `result-*.json` into the real `~/.zcode/expert-system/context`, and the
200-file LRU can delete a user's genuine history.
"""

import hashlib
import os

import pytest


@pytest.fixture(autouse=True)
def isolate_expert_context(tmp_path, monkeypatch):
    store = tmp_path / "expert-context"
    store.mkdir()
    monkeypatch.setenv("ZCODE_EXPERT_CONTEXT_DIR", str(store))
    return store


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
