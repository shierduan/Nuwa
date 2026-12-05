"""配置热重载：只验证安全可变项与需重启项的分类。"""

from __future__ import annotations

import types

from nuwa_core.nuwa_kernel_async import NuwaKernelAsync


def _stub_kernel():
    """不构造真实内核（避免 LLM/存储初始化），绑定待验证的方法"""
    stub = types.SimpleNamespace(
        _heartbeat_enabled=True,
        _heartbeat_running=False,
        _heartbeat_task=None,
        _intent_interval=30.0,
        _semantic_field_enabled=True,
        _intents=types.SimpleNamespace(social_threshold=0.6, curiosity_threshold=0.6),
        start_heartbeat=lambda: setattr(stub, "_heartbeat_running", True),
    )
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


def test_runtime_config_flags_restart_keys():
    stub = _stub_kernel()
    result = NuwaKernelAsync.apply_runtime_config(stub, {
        "llm_api_key": "changed", "server": {"port": 9000},
    })
    assert set(result["requires_restart"]) == {"llm_api_key", "server"}
    assert result["applied"] == []
    # 需重启的键不触碰运行时状态
    assert stub._heartbeat_enabled is True


def test_runtime_config_ignores_invalid_values():
    stub = _stub_kernel()
    result = NuwaKernelAsync.apply_runtime_config(stub, {
        "intent_interval": "not-a-number",
        "social_hunger_threshold": None,
    })
    assert result["applied"] == []
    assert stub._intent_interval == 30.0
    assert stub._intents.social_threshold == 0.6
