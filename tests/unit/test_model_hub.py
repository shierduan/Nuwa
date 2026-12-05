"""多模型注册、auto 决策与网关裁决单测（不依赖真实 LLM）"""
import asyncio
from types import SimpleNamespace

import pytest

from nuwa_core.assets import (
    AGENT_OPERATIONS, NON_SIDE_EFFECT_OPERATIONS, Asset, AssetKind, AssetRegistry, RiskLevel,
)
from nuwa_core.capability_gateway import CapabilityGateway
from nuwa_core.model_hub import ModelHub, ModelSpec


class _FakeCompletions:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.reply))],
            usage=SimpleNamespace(total_tokens=42),
        )


class _FakeClient:
    def __init__(self, reply: str):
        self.chat = SimpleNamespace(completions=_FakeCompletions(reply))


def _hub_with_fake_clients(reply: str = '{"model": "m2"}'):
    cfg = {
        "llm_model_name": "auto",
        "model_providers": [
            {"id": "p1", "base_url": "http://p1", "api_key": "k1", "models": ["m1", "m2"]},
        ],
        "models": [
            {"id": "m1", "provider_id": "p1", "owner": "agent", "capability": "快速"},
            {"id": "m2", "provider_id": "p1", "owner": "agent", "capability": "强推理"},
            {"id": "m3", "provider_id": "p1", "owner": "user", "capability": "私有"},
        ],
    }
    hub = ModelHub(cfg)
    fake = _FakeClient(reply)
    hub._clients["p1"] = fake
    return hub, fake


def test_register_providers_and_models():
    hub, _ = _hub_with_fake_clients()
    assert hub.auto_mode is True
    assert len(hub.list_models()) == 3
    assert len(hub.list_providers()) == 1
    by_id = {m["id"]: m for m in hub.list_models()}
    assert by_id["m1"]["owner"] == "agent"
    assert by_id["m3"]["owner"] == "user"
    assert ModelSpec(**by_id["m1"]).asset_id == "model.m1"


def test_auto_decision_selects_llm_choice():
    hub, fake = _hub_with_fake_clients('{"model": "m2"}')
    msgs = [{"role": "user", "content": "复杂推理任务"}]
    selected = asyncio.run(hub.resolve(msgs, "复杂推理任务"))
    assert selected.id == "m2"
    # 决策调用里应带模型清单与能力描述
    system = fake.chat.completions.calls[0]["messages"][0]["content"]
    assert "m1" in system and "m2" in system and "强推理" in system


def test_auto_decision_falls_back_on_invalid_choice():
    hub, _ = _hub_with_fake_clients('{"model": "not-registered"}')
    selected = asyncio.run(hub.resolve([{"role": "user", "content": "hi"}], "hi"))
    assert selected.id == "m1"  # 回退到第一个可用模型


def test_auto_decision_falls_back_on_malformed_reply():
    hub, _ = _hub_with_fake_clients("我无法选择，随便吧")
    selected = asyncio.run(hub.resolve([{"role": "user", "content": "hi"}], "hi"))
    assert selected.id == "m1"


def test_auto_decision_never_uses_user_owned_model_as_router():
    """用户资产模型只能经网关授权调用，不能隐式充当 auto 决策模型"""
    cfg = {
        "llm_model_name": "auto",
        "model_decision_model": "private",
        "model_providers": [{"id": "p1", "base_url": "http://p1", "api_key": "k", "models": ["public", "private"]}],
        "models": [
            {"id": "public", "provider_id": "p1", "owner": "agent"},
            {"id": "private", "provider_id": "p1", "owner": "user"},
        ],
    }
    hub = ModelHub(cfg)
    fake = _FakeClient('{"model": "public"}')
    hub._clients["p1"] = fake
    selected = asyncio.run(hub.resolve([{"role": "user", "content": "hi"}], "hi"))
    assert selected.id == "public"
    assert fake.chat.completions.calls[0]["model"] == "public"


def test_explicit_model_skips_decision():
    cfg = {
        "llm_model_name": "m2",
        "model_providers": [{"id": "p1", "base_url": "http://p1", "api_key": "k", "models": ["m1", "m2"]}],
        "models": [{"id": "m1", "provider_id": "p1"}, {"id": "m2", "provider_id": "p1"}],
    }
    hub = ModelHub(cfg)
    fake = _FakeClient("unused")
    hub._clients["p1"] = fake
    selected = asyncio.run(hub.resolve([{"role": "user", "content": "hi"}], "hi"))
    assert selected.id == "m2"
    assert not fake.chat.completions.calls  # 未触发决策调用


def test_chat_routes_to_model_provider():
    hub, fake = _hub_with_fake_clients()
    resp = asyncio.run(hub.chat_completions_create(
        ModelSpec(id="m1", provider_id="p1"), messages=[{"role": "user", "content": "hi"}]))
    assert resp.usage.total_tokens == 42
    assert fake.chat.completions.calls[0]["model"] == "m1"


# ---------------- 网关：L0 自主 / L3 授权语义 ----------------

def test_l0_agent_asset_allows_full_operations(tmp_path):
    reg = AssetRegistry(tmp_path / "assets.json")
    mem = reg.get_asset("agent.memory")
    assert set(AGENT_OPERATIONS).issubset(set(mem.operations))
    gw = CapabilityGateway(reg)
    for op in ("read", "write", "execute", "destroy", "consume"):
        assert gw.check_target("agent.memory", op, trigger_source="proactive").allowed


def test_l3_user_asset_blocked_without_grant(tmp_path):
    reg = AssetRegistry(tmp_path / "assets.json")
    gw = CapabilityGateway(reg)
    d = gw.check_target("user.channel.message", "read", trigger_source="user")
    assert not d.allowed


def test_l3_user_asset_authorized_read_allowed(tmp_path):
    reg = AssetRegistry(tmp_path / "assets.json")
    reg.grant("user.channel.message", operations=["read", "execute"])
    gw = CapabilityGateway(reg)
    d = gw.check_target("user.channel.message", "read", trigger_source="user")
    assert d.allowed
    d2 = gw.check_target("user.channel.message", "execute", trigger_source="user")
    assert d2.allowed


def test_l3_user_asset_send_still_needs_confirmation(tmp_path):
    """授权 read/execute 不能免除外部副作用操作的人工确认"""
    reg = AssetRegistry(tmp_path / "assets.json")
    reg.grant("user.channel.message", operations=["read", "execute", "send"])
    gw = CapabilityGateway(reg)
    d = gw.check_target("user.channel.message", "send", trigger_source="user")
    assert not d.allowed
    assert d.needs_confirmation


def test_model_asset_owner_user_requires_grant(tmp_path):
    reg = AssetRegistry(tmp_path / "assets.json")
    reg.register_asset(Asset(
        id="model.private", name="私有模型", kind=AssetKind.USER,
        risk=RiskLevel.L3, operations=["read", "execute", "consume"],
    ))
    gw = CapabilityGateway(reg)
    assert not gw.check_target("model.private", "execute", trigger_source="user").allowed
    reg.grant("model.private", operations=["read", "execute"])
    assert gw.check_target("model.private", "execute", trigger_source="user").allowed
    assert not gw.check_target("model.private", "consume", trigger_source="user").allowed


def test_non_side_effect_constant():
    assert "read" in NON_SIDE_EFFECT_OPERATIONS
    assert "execute" in NON_SIDE_EFFECT_OPERATIONS
    assert "destroy" not in NON_SIDE_EFFECT_OPERATIONS
