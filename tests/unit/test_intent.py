"""意图生成单元测试：状态 → 意图 → 网关裁决（不执行）"""

from nuwa_core.assets import AssetRegistry, RiskLevel
from nuwa_core.audit import AuditLog
from nuwa_core.capability_gateway import CapabilityGateway
from nuwa_core.intent import IntentEngine, IntentType, derive_intents
from nuwa_core.nuwa_state import NuwaState


def _registry(tmp_path):
    return AssetRegistry(tmp_path / "assets.json")


def test_derive_intents_maps_drives_and_sorts_by_strength():
    state = NuwaState()
    state.drives["social_hunger"] = 0.72
    state.drives["curiosity"] = 0.91

    intents = derive_intents(state, now=1000.0)

    assert [i.type for i in intents] == [IntentType.EXPLORE, IntentType.SOCIAL]
    explore, social = intents
    assert explore.required_assets[0].asset_id == "agent.memory"
    assert explore.required_assets[0].operation == "read"
    assert explore.risk_estimate == RiskLevel.L0
    assert social.required_assets[0].asset_id == "user.channel.message"
    assert social.required_assets[0].operation == "send"
    assert social.risk_estimate == RiskLevel.L3
    assert all(i.created_at == 1000.0 and i.decisions == [] for i in intents)
    assert "好奇心" in explore.reason and "社交饥渴" in social.reason


def test_derive_intents_below_threshold_or_invalid_drive():
    state = NuwaState()
    state.drives["social_hunger"] = float("nan")
    state.drives["curiosity"] = 0.3
    assert derive_intents(state) == []

    state.drives["curiosity"] = 0.6  # 严格大于阈值才触发
    assert derive_intents(state) == []


def test_engine_submits_to_gateway_without_executing(tmp_path):
    registry = _registry(tmp_path)
    gateway = CapabilityGateway(registry)
    audit = AuditLog(tmp_path / "audit.jsonl")
    engine = IntentEngine(gateway, audit=audit)

    state = NuwaState()
    state.drives["social_hunger"] = 0.8
    state.drives["curiosity"] = 0.9
    intents = engine.propose(state, trigger_source="proactive")

    by_type = {i.type: i for i in intents}
    assert by_type[IntentType.EXPLORE].status == "allowed"
    assert by_type[IntentType.SOCIAL].status == "blocked"
    assert "未授权" in by_type[IntentType.SOCIAL].decisions[0]["reason"]

    # 意图提交只走资产裁决，不会登记"技能"资产，更不会执行技能
    assert registry.get_asset("agent.skill.intent.social") is None
    outcomes = [e["outcome"] for e in audit.read()]
    assert sorted(outcomes) == ["blocked", "permitted"]
    assert len(engine.recent()) == 2
    assert len(engine.recent(status="blocked")) == 1


def test_l3_intent_needs_confirmation_for_user_trigger(tmp_path):
    registry = _registry(tmp_path)
    registry.grant("user.channel.message", operations=["send"])
    gateway = CapabilityGateway(registry)
    audit = AuditLog(tmp_path / "audit.jsonl")
    engine = IntentEngine(gateway, audit=audit)

    state = NuwaState()
    state.drives["social_hunger"] = 0.8
    intent = derive_intents(state)[0]
    decisions = engine.submit(intent, trigger_source="user")

    assert intent.status == "needs_confirmation"
    assert decisions[0].needs_confirmation is True
    assert decisions[0].allowed is False
    assert audit.read()[0]["outcome"] == "needs_confirmation"


def test_unknown_target_is_blocked_conservatively(tmp_path):
    gateway = CapabilityGateway(_registry(tmp_path))
    decision = gateway.check_target("user.not.registered", "send")
    assert decision.allowed is False
    assert decision.risk == RiskLevel.L3
    assert "未登记" in decision.reason
