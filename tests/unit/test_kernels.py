"""
单元测试 - 核心状态与节律模块

覆盖：NuwaState（17 维向量契约）、MemoryCortex、Personality、BioRhythm、PIDController。

历史说明：本文件原按旧版 API 编写（`emotion_valence`、`openness`、`set_pid_params`、
`MemoryCortex()` 无参构造等），这些接口在重构中已不存在，导致整文件失败。
此处按当前真实 API 重写；测试的是**当前实现的行为**，不是历史行为。
"""

import numpy as np
import pytest

from nuwa_core.nuwa_state import (
    EMOTION_KEYS,
    STATE_VECTOR_DIM,
    STATE_VECTOR_FIELDS,
    NuwaState,
)
from nuwa_core.drive_system import BioRhythm, PIDController
from nuwa_core.memory_cortex import MemoryCortex
from nuwa_core.personality import Personality


# ======================================================================
# NuwaState
# ======================================================================

class TestNuwaState:
    """状态对象：字段默认值、向量契约、边界钳制"""

    def test_initialization(self):
        state = NuwaState()
        assert 0.0 <= state.energy <= 1.0
        assert 0.0 <= state.system_entropy <= 1.0
        assert 0.0 <= state.rapport <= 1.0
        # 8 维情绪谱
        assert set(state.emotional_spectrum) == set(EMOTION_KEYS)
        assert len(EMOTION_KEYS) == 8
        for value in state.emotional_spectrum.values():
            assert 0.0 <= value <= 1.0
        # 驱动力与神经递质
        assert "social_hunger" in state.drives
        assert "curiosity" in state.drives
        assert set(state.neurotransmitters) == {"cortisol", "dopamine", "oxytocin"}

    def test_to_vector(self):
        """向量维度与顺序必须遵循 STATE_VECTOR_FIELDS 契约"""
        state = NuwaState()
        vector = state.to_vector()
        assert vector.shape == (STATE_VECTOR_DIM,)
        assert STATE_VECTOR_DIM == len(STATE_VECTOR_FIELDS) == 17
        assert vector.dtype.name == "float32"

        # 前两维是 energy / system_entropy
        assert vector[0] == pytest.approx(state.energy)
        assert vector[1] == pytest.approx(state.system_entropy)

        # 神经递质段（索引 13-15）应与状态一致
        for i, key in enumerate(("cortisol", "dopamine", "oxytocin")):
            assert vector[13 + i] == pytest.approx(state.neurotransmitters[key])

        # 末维是对话强度
        assert vector[16] == pytest.approx(state.conversation_intensity)

    def test_to_vector_reflects_mutation(self):
        """修改状态后向量应随之变化（确认不是缓存的常量）"""
        state = NuwaState()
        before = state.to_vector().copy()
        state.energy = 0.25
        state.neurotransmitters["cortisol"] = 0.75
        after = state.to_vector()
        assert after[0] == pytest.approx(0.25)
        assert after[13] == pytest.approx(0.75)
        assert not (before == after).all()

    def test_to_vector_neurotransmitter_fallback(self):
        """递质字典缺失键时应回落到默认值，而非抛错"""
        state = NuwaState()
        state.neurotransmitters = {}
        vector = state.to_vector()
        assert vector.shape == (STATE_VECTOR_DIM,)

    def test_boundary_values(self):
        """越界值经 clamp_values 后应落回 [0, 1]"""
        state = NuwaState()
        state.energy = 5.0
        state.system_entropy = -3.0
        state.rapport = 9.9
        for key in EMOTION_KEYS:
            state.emotional_spectrum[key] = 2.0
        state.clamp_values()

        assert 0.0 <= state.energy <= 1.0
        assert 0.0 <= state.system_entropy <= 1.0
        assert 0.0 <= state.rapport <= 1.0
        for value in state.emotional_spectrum.values():
            assert 0.0 <= value <= 1.0


# ======================================================================
# MemoryCortex
# ======================================================================

class TestMemoryCortex:
    """记忆皮层：构造签名与降级行为"""

    def test_initialization(self, tmp_path):
        cortex = MemoryCortex(project_name="unit_test", data_dir=str(tmp_path))
        assert cortex.project_name == "unit_test"
        assert cortex.data_dir == str(tmp_path)

    def test_requires_project_name(self):
        """project_name 是必需位置参数（历史测试曾无参构造）"""
        with pytest.raises(TypeError):
            MemoryCortex()  # type: ignore[call-arg]

    def test_get_stats(self, tmp_path):
        cortex = MemoryCortex(project_name="unit_test", data_dir=str(tmp_path))
        stats = cortex.get_stats()
        assert isinstance(stats, dict)

    def test_store_and_recall_degrade_gracefully(self, tmp_path):
        """zvec / embedding 缺失时应降级而非抛错（store 可能为 None）"""
        cortex = MemoryCortex(project_name="unit_test", data_dir=str(tmp_path))
        try:
            mem_id = cortex.store_memory("测试记忆内容", metadata={"importance": 0.5})
        except Exception as exc:  # 降级路径不应抛异常
            pytest.fail(f"store_memory 在降级环境下不应抛错: {exc}")
        # 召回要么返回列表，要么在无存储时返回空列表
        results = cortex.recall_by_emotion("测试", top_k=3)
        assert isinstance(results, list)
        assert mem_id is None or isinstance(mem_id, str)


# ======================================================================
# Personality
# ======================================================================

class TestPersonality:
    """人格：构造与系统提示构建"""

    def test_initialization(self, tmp_path):
        personality = Personality(data_dir=str(tmp_path), project_name="unit_test")
        assert personality.data_dir == str(tmp_path)
        assert personality.project_name == "unit_test"

    def test_initial_personality(self, tmp_path):
        personality = Personality(data_dir=str(tmp_path), project_name="unit_test")
        initial = personality.get_initial_personality()
        assert isinstance(initial, dict)

    def test_build_system_prompt(self, tmp_path):
        personality = Personality(data_dir=str(tmp_path), project_name="unit_test")
        prompt = personality.build_system_prompt()
        assert isinstance(prompt, str)
        assert prompt.strip()
        assert prompt.startswith("<identity_priority")
        assert "不得介绍、复述或暗示底层模型的开发商" in prompt
        assert prompt.index("<identity_priority") < prompt.index("<role_definition")

    def test_build_system_prompt_with_evolved_block(self, tmp_path):
        personality = Personality(data_dir=str(tmp_path), project_name="unit_test")
        block = "【演化人格】近期状态：平静"
        prompt = personality.build_system_prompt(evolved_persona_block=block)
        assert block in prompt


# ======================================================================
# BioRhythm
# ======================================================================

class TestBioRhythm:
    """生物节律：构造依赖 state，刺激按增量积分"""

    def test_initialization(self):
        state = NuwaState()
        rhythm = BioRhythm(state)
        assert rhythm.state is state
        # 递质应挂到 state 上（持久化载体）
        assert isinstance(state.neurotransmitters, dict)
        assert set(state.neurotransmitters) == {"cortisol", "dopamine", "oxytocin"}

    def test_requires_state(self):
        """state 是必需位置参数（历史测试曾无参构造）"""
        with pytest.raises(TypeError):
            BioRhythm()  # type: ignore[call-arg]

    def test_apply_stimulus_is_incremental(self):
        """刺激是增量积分，不是绝对覆写"""
        state = NuwaState()
        state.emotional_spectrum["joy"] = 0.5
        rhythm = BioRhythm(state)
        before = state.emotional_spectrum["joy"]
        rhythm.apply_stimulus("joy", 0.2)
        after = state.emotional_spectrum["joy"]
        assert after != before
        assert 0.0 <= after <= 1.0

    def test_apply_stimulus_clamps_extreme_delta(self):
        """超出 [-1, 1] 的增量应被钳制，状态不越界"""
        state = NuwaState()
        rhythm = BioRhythm(state)
        rhythm.apply_stimulus("anger", 99.0)
        assert 0.0 <= state.emotional_spectrum["anger"] <= 1.0

    def test_update_advances_drives(self):
        """时间推进应让社交饥渴增长（主动对话的触发基础）"""
        state = NuwaState()
        rhythm = BioRhythm(state)
        before = state.drives.get("social_hunger", 0.0)
        rhythm.update(3600.0)
        after = state.drives.get("social_hunger", 0.0)
        assert after >= before
        assert 0.0 <= after <= 1.0

    def test_consume_energy(self):
        state = NuwaState()
        rhythm = BioRhythm(state)
        before = state.energy
        rhythm.consume_energy(0.1)
        assert state.energy <= before
        assert state.energy >= 0.0


# ======================================================================
# PIDController
# ======================================================================

class TestPIDController:
    """PID 控制器：构造需要 kp/ki/kd，输出为有界控制量"""

    def test_initialization(self):
        pid = PIDController(kp=1.0, ki=0.1, kd=0.01)
        assert pid.kp == pytest.approx(1.0)
        assert pid.ki == pytest.approx(0.1)
        assert pid.kd == pytest.approx(0.01)

    def test_requires_gains(self):
        """kp/ki/kd 是必需参数（历史测试曾调用不存在的 set_pid_params）"""
        with pytest.raises(TypeError):
            PIDController()  # type: ignore[call-arg]

    def test_update_returns_finite_control(self):
        pid = PIDController(kp=1.0, ki=0.1, kd=0.01)
        out = pid.update(measurement=0.5)
        assert isinstance(out, float)
        assert out == out  # 非 NaN

    def test_update_converges_toward_setpoint(self):
        """反复以同一测量值更新，输出应稳定而非发散"""
        pid = PIDController(kp=1.0, ki=0.1, kd=0.01)
        outputs = [pid.update(measurement=0.5) for _ in range(20)]
        assert all(o == o for o in outputs)  # 无 NaN
        # 积分项有抗饱和钳制，输出不应无限增长
        assert abs(outputs[-1]) < abs(outputs[0]) * 100 + 100


# ======================================================================
# SelfEvolutionRL：不得自行拼装状态向量
# ======================================================================

class TestSelfEvolutionVector:
    """自我进化模块必须委托 17 维契约，不能靠维度巧合蒙混"""

    def test_state_vector_delegates_to_contract(self):
        from types import SimpleNamespace

        from nuwa_core.self_evolution_rl import SelfEvolutionRL

        state = NuwaState()
        rl = SelfEvolutionRL(
            state_manager=SimpleNamespace(get_state=lambda: state),
            memory_cortex=None,
            llm_client=None,
        )
        assert rl.config["state_dim"] == STATE_VECTOR_DIM == 17
        np.testing.assert_allclose(rl.get_state_vector(), state.to_vector())
        assert rl.get_state_vector().shape == (STATE_VECTOR_DIM,)

    def test_rejects_non_nuwa_state(self):
        """state_manager 返回不带 to_vector 的对象时必须显式失败"""
        from types import SimpleNamespace

        from nuwa_core.self_evolution_rl import SelfEvolutionRL

        rl = SelfEvolutionRL(
            state_manager=SimpleNamespace(get_state=lambda: object()),
            memory_cortex=None,
            llm_client=None,
        )
        with pytest.raises(TypeError, match="to_vector"):
            rl.get_state_vector()
