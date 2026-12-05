"""配置热重载：只验证安全可变项与需重启项的分类。"""

from __future__ import annotations

import asyncio
import types

from nuwa_core.nuwa_kernel_async import NuwaKernelAsync


def _stub_kernel():
    """不构造真实内核（避免 LLM/存储初始化），绑定待验证的方法"""
    rebuild_calls = []
    stub = types.SimpleNamespace(
        _heartbeat_enabled=True,
        _heartbeat_running=False,
        _heartbeat_task=None,
        _intent_interval=30.0,
        _semantic_field_enabled=True,
        _intents=types.SimpleNamespace(social_threshold=0.6, curiosity_threshold=0.6),
        _config={},
        base_url="", api_key="", model_name="", max_tokens=512, temperature=0.7,
        llm_client=None, model_hub=None, _assets=None,
        _stale_llm_clients=[], _pending_model_refresh=False,
        _model_rebuild_calls=rebuild_calls,
        start_heartbeat=lambda: setattr(stub, "_heartbeat_running", True),
    )
    stub._rebuild_llm_runtime = lambda cfg: rebuild_calls.append(cfg)
    return stub


def test_runtime_config_applies_safe_keys():
    stub = _stub_kernel()
    result = NuwaKernelAsync.apply_runtime_config(stub, {
        "enable_heartbeat": False,
        "intent_interval": "12.5",
        "social_hunger_threshold": 0.8,
        "enable_semantic_field": False,
    })
    assert stub._heartbeat_enabled is False
    assert stub._intent_interval == 12.5
    assert stub._intents.social_threshold == 0.8
    assert stub._semantic_field_enabled is False
    assert set(result["applied"]) == {
        "enable_heartbeat", "intent_interval",
        "social_hunger_threshold", "enable_semantic_field",
    }
    assert result["requires_restart"] == []


def test_runtime_config_hot_reloads_model_keys():
    stub = _stub_kernel()
    cfg = {
        "llm_api_key": "changed", "llm_model_name": "auto",
        "llm_temperature": 0.2, "model_providers": [], "models": [],
    }
    result = NuwaKernelAsync.apply_runtime_config(stub, cfg)
    assert set(result["applied"]) == {
        "llm_api_key", "llm_model_name", "llm_temperature", "model_providers", "models",
    }
    assert result["requires_restart"] == []
    assert stub._model_rebuild_calls == [cfg]


def test_runtime_config_flags_restart_keys():
    stub = _stub_kernel()
    result = NuwaKernelAsync.apply_runtime_config(stub, {
        "project_name": "new", "data_dir": "new-data", "model_dir": "new-models",
        "server": {"port": 9000}, "mcp": {"servers": []}, "channels": {},
    })
    assert set(result["requires_restart"]) == {
        "project_name", "data_dir", "model_dir", "server", "mcp", "channels",
    }
    assert result["applied"] == []
    # 需重启的键不触碰运行时状态
    assert stub._heartbeat_enabled is True


def test_flush_runtime_config_refreshes_empty_catalogs():
    """热更新收尾必须用内核真实支持的 force 参数触发空目录嗅探"""
    calls = []

    async def fake_close():
        calls.append("closed")

    async def fake_refresh(**kwargs):
        calls.append(kwargs)
        return {"added": 0, "providers": []}

    stub = types.SimpleNamespace(
        _stale_llm_clients=[types.SimpleNamespace(close=fake_close)],
        _pending_model_refresh=True,
        refresh_model_catalog=fake_refresh,
    )
    report = asyncio.run(NuwaKernelAsync.flush_runtime_config(stub))
    assert calls == ["closed", {"force": False}]
    assert stub._stale_llm_clients == []
    assert stub._pending_model_refresh is False
    assert report["closed"] == 1
    assert report["discovered"] == {"added": 0, "providers": []}


def test_runtime_config_ignores_invalid_values():
    stub = _stub_kernel()
    result = NuwaKernelAsync.apply_runtime_config(stub, {
        "intent_interval": "not-a-number",
        "social_hunger_threshold": None,
    })
    assert result["applied"] == []
    assert stub._intent_interval == 30.0
    assert stub._intents.social_threshold == 0.6
