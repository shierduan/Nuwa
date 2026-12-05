"""多模型注册、auto 决策与网关裁决单测（不依赖真实 LLM）"""
import asyncio
from types import SimpleNamespace

import pytest

from nuwa_core.assets import (
    AGENT_OPERATIONS, NON_SIDE_EFFECT_OPERATIONS, Asset, AssetKind, AssetRegistry, RiskLevel,
)
from nuwa_core.capability_gateway import CapabilityGateway
from nuwa_core.model_hub import (
    ModelHub, ModelSpec, discover_remote_models, extract_model_ids, normalize_api_base_url,
)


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


def test_invalid_model_entries_fallback_to_provider_models():
    """配置编辑器新增但未填 ID 的模型不应让 auto 路由无模型可用"""
    hub = ModelHub({
        "llm_model_name": "auto",
        "model_providers": [
            {"id": "p1", "base_url": "http://p1", "api_key": "k1", "models": ["m1"]},
        ],
        "models": [{"id": "", "provider_id": "p1", "owner": "agent"}],
    })
    assert [m["id"] for m in hub.list_models()] == ["m1"]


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


def test_request_model_override_wins_without_decision():
    """对话台单次选择的模型应覆盖配置默认与 auto 决策"""
    hub, fake = _hub_with_fake_clients()
    selected = asyncio.run(hub.resolve(
        [{"role": "user", "content": "hi"}], "hi", model_override="m1"))
    assert selected.id == "m1"
    assert not fake.chat.completions.calls  # 没有触发 auto 决策调用


def test_request_model_override_auto_forces_decision():
    cfg = {
        "llm_model_name": "m1",
        "model_providers": [{"id": "p1", "base_url": "http://p1", "api_key": "k", "models": ["m1", "m2"]}],
        "models": [{"id": "m1", "provider_id": "p1"}, {"id": "m2", "provider_id": "p1"}],
    }
    hub = ModelHub(cfg)
    hub._clients["p1"] = _FakeClient('{"model": "m2"}')
    selected = asyncio.run(hub.resolve(
        [{"role": "user", "content": "hi"}], "hi", model_override="auto"))
    assert selected.id == "m2"


def test_request_model_override_rejects_unknown_model():
    hub, _ = _hub_with_fake_clients()
    with pytest.raises(ValueError, match="未注册"):
        asyncio.run(hub.resolve(
            [{"role": "user", "content": "hi"}], "hi", model_override="not-registered"))


def test_request_model_override_rejects_disabled_model():
    hub, _ = _hub_with_fake_clients()
    hub._models["m1"].enabled = False
    with pytest.raises(ValueError, match="已禁用"):
        asyncio.run(hub.resolve(
            [{"role": "user", "content": "hi"}], "hi", model_override="m1"))


def test_model_hub_clamps_max_tokens_from_catalog():
    """嗅探到的 max_output_length 应约束调用参数，避免 400"""
    hub, fake = _hub_with_fake_clients()
    spec = ModelSpec(id="m1", provider_id="p1",
                     metadata={"max_output_length": 8192})
    assert hub.clamp_max_tokens(spec, 409600) == 8192
    assert hub.clamp_max_tokens(spec, 1024) == 1024
    asyncio.run(hub.chat_completions_create(spec, messages=[], max_tokens=409600))
    assert fake.chat.completions.calls[-1]["max_tokens"] == 8192


def test_chat_routes_to_model_provider():
    hub, fake = _hub_with_fake_clients()
    resp = asyncio.run(hub.chat_completions_create(
        ModelSpec(id="m1", provider_id="p1"), messages=[{"role": "user", "content": "hi"}]))
    assert resp.usage.total_tokens == 42
    assert fake.chat.completions.calls[0]["model"] == "m1"


# ---------------- 模型目录嗅探 ----------------

def test_extract_model_ids_accepts_openai_payload_and_dedupes():
    payload = {"data": [{"id": "m1"}, {"id": "m2"}, {"id": "m1"}]}
    assert extract_model_ids(payload) == ["m1", "m2"]
    assert extract_model_ids({"models": ["a", "b", "a"]}) == ["a", "b"]
    assert extract_model_ids({"data": [SimpleNamespace(id="x")]}) == ["x"]


def test_normalize_api_base_url_rejects_invalid_values():
    assert normalize_api_base_url("  http://127.0.0.1:1234/v1/  ") == "http://127.0.0.1:1234/v1"
    with pytest.raises(ValueError):
        normalize_api_base_url("")
    with pytest.raises(ValueError):
        normalize_api_base_url("ftp://example.com/v1")


def test_model_metadata_from_pydantic_object():
    """OpenAI SDK 的 /models 返回 pydantic 对象，扩展字段必须能读出来"""
    from nuwa_core.model_hub import model_metadata_from_raw

    class _FakeModel:
        def model_dump(self):
            return {"id": "m1", "created": 123, "context_length": 8192,
                    "max_output_length": 2048, "input_modalities": ["text"]}

    assert model_metadata_from_raw(_FakeModel()) == {
        "created": 123, "context_length": 8192,
        "max_output_length": 2048, "input_modalities": ["text"],
    }


def test_discover_remote_models_uses_openai_sdk(monkeypatch):
    captured = {}

    class _FakeModels:
        async def list(self):
            return SimpleNamespace(data=[SimpleNamespace(id="a"), SimpleNamespace(id="b")])

    class _FakeOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.models = _FakeModels()
            self.closed = False

        async def close(self):
            self.closed = True

    monkeypatch.setattr("openai.AsyncOpenAI", _FakeOpenAI)
    ids = asyncio.run(discover_remote_models("http://p1/v1", "k1", timeout=3))
    assert ids == ["a", "b"]
    assert captured["base_url"] == "http://p1/v1"
    assert captured["api_key"] == "k1"
    assert captured["timeout"] == 3.0


def test_refresh_discovered_models_fills_only_empty_providers(monkeypatch):
    cfg = {
        "model_providers": [
            {"id": "p1", "base_url": "http://p1/v1", "api_key": "k", "models": []},
            {"id": "p2", "base_url": "http://p2/v1", "api_key": "k", "models": ["existing"]},
        ],
    }
    hub = ModelHub(cfg)

    async def fake_discover(base_url, api_key="", timeout=10.0):
        if "p1" not in base_url:
            return {"should-not-apply": {}}
        return {"a": {"context_length": 4096}, "b": {"max_output_length": 1024}}

    monkeypatch.setattr("nuwa_core.model_hub.discover_remote_model_catalog", fake_discover)
    report = asyncio.run(hub.refresh_discovered_models())
    assert report["added"] == 2
    assert report["providers"] == [{"id": "p1", "count": 2, "added": 2}]
    providers = {p["id"]: p for p in hub.list_providers()}
    assert providers["p1"]["models"] == ["a", "b"]
    assert providers["p1"]["auto_discovered"] is True
    assert providers["p2"]["models"] == ["existing"]
    by_id = {m["id"]: m for m in hub.list_models()}
    assert by_id["a"]["owner"] == "agent"
    assert by_id["a"]["capability"] == "自动嗅探自 p1"
    assert by_id["a"]["metadata"] == {"context_length": 4096}
    assert by_id["b"]["metadata"] == {"max_output_length": 1024}


def test_refresh_discovered_models_force_keeps_explicit_owner(monkeypatch):
    cfg = {
        "model_providers": [{"id": "p1", "base_url": "http://p1/v1", "api_key": "k", "models": ["m"]}],
        "models": [{"id": "m", "provider_id": "p1", "owner": "user", "capability": "私有"}],
    }
    hub = ModelHub(cfg)

    async def fake_discover(base_url, api_key="", timeout=10.0):
        return {"m": {"context_length": 8192}, "new": {}}

    monkeypatch.setattr("nuwa_core.model_hub.discover_remote_model_catalog", fake_discover)
    report = asyncio.run(hub.refresh_discovered_models(force=True))
    assert report["added"] == 1
    by_id = {m["id"]: m for m in hub.list_models()}
    assert by_id["m"]["owner"] == "user"  # 显式归属不覆盖
    assert by_id["m"]["capability"] == "私有"
    assert by_id["m"]["metadata"] == {"context_length": 8192}  # 参数仍补齐
    assert by_id["new"]["owner"] == "agent"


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


def test_kernel_chat_refuses_single_model_fallback():
    """未注册模型时必须拒绝，不能把 llm_model_name=auto 当真实模型名发出去（404 根因）"""
    from nuwa_core.nuwa_kernel_async import NuwaKernelAsync

    kernel = SimpleNamespace(
        model_hub=None, model_name="auto", _llm_available=True,
        _audit_skill=lambda *args, **kwargs: None,
    )
    result = asyncio.run(NuwaKernelAsync._call_llm_with_cache(
        kernel, [{"role": "user", "content": "hi"}]))
    assert result is None


def test_kernel_resolve_model_override_goes_through_gateway(tmp_path):
    """内核解析单次选择的模型时必须过网关（用户资产未授权会被拦截）"""
    from nuwa_core.nuwa_kernel_async import NuwaKernelAsync

    hub, _ = _hub_with_fake_clients()
    reg = AssetRegistry(tmp_path / "assets.json")
    reg.register_asset(Asset(
        id="model.m3", name="私有模型", kind=AssetKind.USER,
        risk=RiskLevel.L3, operations=["read", "execute"],
    ))
    gw = CapabilityGateway(reg)
    kernel = SimpleNamespace(
        model_hub=hub, _gateway=gw,
        _audit_skill=lambda *args, **kwargs: None,
    )
    # 用户资产模型未授权：返回 None（拦截），即使路由本身能解析成功
    resolved = asyncio.run(NuwaKernelAsync._resolve_model(
        kernel, [{"role": "user", "content": "hi"}], "user", model_override="m3"))
    assert resolved is None

    reg.grant("model.m3", operations=["read", "execute"])
    resolved = asyncio.run(NuwaKernelAsync._resolve_model(
        kernel, [{"role": "user", "content": "hi"}], "user", model_override="m3"))
    assert resolved is not None and resolved.id == "m3"


def test_non_side_effect_constant():
    assert "read" in NON_SIDE_EFFECT_OPERATIONS
    assert "execute" in NON_SIDE_EFFECT_OPERATIONS
    assert "destroy" not in NON_SIDE_EFFECT_OPERATIONS
