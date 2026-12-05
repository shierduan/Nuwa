"""
完整系统集成测试（按当前架构重写）

覆盖真实存在的链路，不使用已废弃接口（emotion_valence / update_cycle /
retrieve_memory / create_adaptive_controller(state_dim=...) 等）。

链路：
1. 17 维状态向量契约 → 驱动力 → 意图生成（derive_intents）→ 网关裁决；
2. 状态数值清洗与时间推进；
3. 记忆 → 语义场势能/演化（直接喂向量，不依赖 embedding）；
4. 记忆库写入/统计（无 embedding 时降级不报错）；
5. L3 意图 → 人工审批 → 批准后发送 + 审计 → 拒绝不发送（端到端，用内核方法）；
6. 自我进化状态持久化。
"""

from __future__ import annotations

import math
import time
import types
from types import SimpleNamespace

import numpy as np
import pytest

from nuwa_core.approval import ApprovalQueue
from nuwa_core.assets import AssetRegistry, RiskLevel
from nuwa_core.audit import AuditLog
from nuwa_core.capability_gateway import CapabilityGateway
from nuwa_core.intent import IntentEngine, IntentType, derive_intents
from nuwa_core.nuwa_kernel_async import NuwaKernelAsync
from nuwa_core.nuwa_state import (
    DRIVE_KEYS,
    EMOTION_KEYS,
    NEUROTRANSMITTER_KEYS,
    STATE_VECTOR_DIM,
    NuwaState,
)


def _full_intent_dict(status="needs_confirmation", risk=3):
    """符合审批队列期望的意图字典（字段来自 Intent.to_dict）"""
    return {
        "id": "fs-intent-1",
        "type": IntentType.SOCIAL,
        "goal": "user.channel.message/send",
        "reason": "社交饥渴较高，想和你说句话",
        "required_assets": [{"asset_id": "user.channel.message", "operation": "send"}],
        "risk_estimate": risk,
        "created_at": time.time(),
        "status": status,
        "decisions": [{
            "allowed": False, "risk": risk, "asset_id": "user.channel.message",
            "needs_confirmation": True, "reason": "L3 动作需要人工确认",
        }],
    }


class TestStateIntentGatewayFlow:
    """状态 → 意图 → 网关（只提案不执行）"""

    def test_drives_produce_intents_and_gateway_decides(self, tmp_path):
        registry = AssetRegistry(tmp_path / "assets.json")
        gateway = CapabilityGateway(registry)
        engine = IntentEngine(gateway, audit=AuditLog(tmp_path / "audit.jsonl"))
        state = NuwaState()
        state.drives["social_hunger"] = 0.9
        state.drives["curiosity"] = 0.9

        proposals = engine.propose(state, trigger_source="test")
        assert proposals, "高驱动力应产生意图"
        types_found = {p.type for p in proposals}
        assert types_found == {IntentType.EXPLORE, IntentType.SOCIAL}
        for intent in proposals:
            assert intent.decisions, "意图必须提交网关"
            assert intent.status in {"allowed", "needs_confirmation", "blocked"}

        by_type = {i.type: i for i in proposals}
        assert by_type[IntentType.EXPLORE].status == "allowed"
        # user.channel.message 未授权，社交意图应被拦（不会执行）
        assert by_type[IntentType.SOCIAL].status == "blocked"
        # 通过后审批队列可接管（此处只提案，不直接发送）
        assert registry.get_asset("agent.skill.intent.social") is None

    def test_authorized_l3_needs_confirmation(self, tmp_path):
        registry = AssetRegistry(tmp_path / "assets.json")
        registry.grant("user.channel.message", operations=["send"])
        engine = IntentEngine(
            CapabilityGateway(registry), audit=AuditLog(tmp_path / "audit.jsonl")
        )
        state = NuwaState()
        state.drives["social_hunger"] = 0.8
        intents = engine.propose(state, trigger_source="user")
        social = intents[0]
        assert social.status == "needs_confirmation"
        assert social.decisions[0]["needs_confirmation"] is True

    def test_low_or_invalid_drives_produce_no_intents(self, tmp_path):
        engine = IntentEngine(
            CapabilityGateway(AssetRegistry(tmp_path / "assets.json")),
            audit=AuditLog(tmp_path / "audit.jsonl"),
        )
        state = NuwaState()
        for key in DRIVE_KEYS:
            state.drives[key] = 0.1
        assert engine.propose(state, trigger_source="test") == []
        state.drives["social_hunger"] = float("nan")
        state.drives["curiosity"] = float("inf")
        assert engine.propose(state, trigger_source="test") == []


class TestStateVectorContract:
    """17 维契约与数值推进"""

    def test_vector_dim_and_finite_values(self):
        state = NuwaState()
        vec = state.to_vector()
        assert len(vec) == STATE_VECTOR_DIM == 17
        assert STATE_VECTOR_DIM == (
            2 + len(EMOTION_KEYS) + len(DRIVE_KEYS) + 1
            + len(NEUROTRANSMITTER_KEYS) + 1
        )
        assert all(math.isfinite(float(v)) for v in vec)

    def test_state_update_advances_time_in_range(self):
        state = NuwaState()
        state.update(delta_time=1.0, source="test")
        assert state.uptime >= 1.0
        assert all(0.0 <= v <= 1.0 for v in state.to_vector())


class TestSemanticFieldWithState:
    """语义场与 17 维状态向量集成"""

    def test_potential_and_evolution_finite(self):
        from nuwa_core.riemannian_semantic_field import RigorousSemanticField

        core = np.random.default_rng(0).normal(size=STATE_VECTOR_DIM)
        core = core / np.linalg.norm(core)
        field = RigorousSemanticField(core_vector=core)
        vec = NuwaState().to_vector().astype(float)

        energy = field.calculate_potential_energy(vec)
        assert math.isfinite(energy)
        evolved, info = field.evolve(vec, dt=0.01, iterations=5)
        assert evolved is not None
        assert math.isfinite(float(info.get("final_energy", 0.0)))

    def test_gradient_is_finite_and_shaped(self):
        from nuwa_core.riemannian_semantic_field import RigorousSemanticField

        core = np.ones(STATE_VECTOR_DIM, dtype=float) / math.sqrt(STATE_VECTOR_DIM)
        field = RigorousSemanticField(core_vector=core)
        grad = field.compute_riemannian_gradient(NuwaState().to_vector().astype(float))
        assert grad.shape == (STATE_VECTOR_DIM,)
        assert np.all(np.isfinite(grad))


class TestMemoryIntegration:
    """记忆写入/统计：无 embedding 时降级但不报错"""

    def test_store_and_stats(self, tmp_path):
        from nuwa_core.memory_cortex import MemoryCortex

        cortex = MemoryCortex("integration_test", data_dir=str(tmp_path))
        mid = cortex.store_memory("用户喜欢在周末徒步", {"importance": 0.7})
        assert mid is None or isinstance(mid, str)
        assert isinstance(cortex.get_stats(), dict)


class TestApprovalFlow:
    """L3 意图 → 人工审批 → 发送/拒绝 + 审计（复用内核真实方法）"""

    def _kernel_stub(self, tmp_path):
        sent = []
        stub = SimpleNamespace(
            _approvals=ApprovalQueue(),
            _audit=AuditLog(tmp_path / "approval-audit.jsonl"),
            on_message_callback=lambda text: sent.append(text),
        )
        for name in ("pending_approvals", "_queue_intent_approvals",
                     "_execute_proactive_message", "decide_approval"):
            setattr(stub, name, types.MethodType(getattr(NuwaKernelAsync, name), stub))
        return stub, sent

    @pytest.mark.asyncio
    async def test_heartbeat_intent_only_queues(self, tmp_path):
        stub, sent = self._kernel_stub(tmp_path)
        intent = SimpleNamespace(
            id="fs-heartbeat",
            status="needs_confirmation",
            to_dict=lambda: _full_intent_dict(),
        )
        count = await stub._queue_intent_approvals([intent])
        assert count == 1
        assert len(stub.pending_approvals()) == 1
        assert sent == [], "未批准不得发送"

    @pytest.mark.asyncio
    async def test_approve_sends_once_and_audits(self, tmp_path):
        stub, sent = self._kernel_stub(tmp_path)
        approval = stub._approvals.propose(_full_intent_dict())
        result = await stub.decide_approval(approval.id, True, decided_by="webui")
        assert result["status"] == "executed"
        assert sent == ["社交饥渴较高，想和你说句话"]
        assert await stub.decide_approval(approval.id, True) is None  # 幂等
        entry = stub._audit.read(limit=1)[0]
        assert entry["outcome"] == "success"

    @pytest.mark.asyncio
    async def test_reject_never_sends(self, tmp_path):
        stub, sent = self._kernel_stub(tmp_path)
        approval = stub._approvals.propose(_full_intent_dict())
        result = await stub.decide_approval(approval.id, False, decided_by="cli")
        assert result["status"] == "rejected"
        assert sent == []
        assert stub._audit.read(limit=1)[0]["outcome"] == "blocked"


class TestSelfEvolutionPersistence:
    """自我进化状态持久化"""

    def test_update_and_reload(self, tmp_path):
        from nuwa_core.self_evolution_state import SelfEvolutionState

        evo = SelfEvolutionState(data_dir=str(tmp_path), project_name="fs_test")
        assert evo.update_state({"short_term_vibe": "平静而好奇"})
        reloaded = SelfEvolutionState(data_dir=str(tmp_path), project_name="fs_test")
        assert reloaded.get_state()["short_term_vibe"] == "平静而好奇"
        # update_state 只写字段；evolution_count 由真正的演化流程递增，此处不应臆断
        assert reloaded.get_evolution_count() == 0
