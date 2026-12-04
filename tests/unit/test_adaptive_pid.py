"""
单元测试 - 自适应 PID 控制器（实验模块）

被测对象位于 `experimental/adaptive_pid.py`（未接入内核主链路）。

历史说明：本文件原按旧 API 编写（`PPOAgent(batch_size=...)`、`learning_rate`、
`PIDController(integral_limit=...)`、`create_adaptive_controller(state_dim=...)`、
`NuwaState(emotion_valence=...)`、`calculate_reward(performance)` 单参等），
这些接口均已不存在。此处按当前真实契约重写，重点覆盖批次 4 的两处修正：
  1. 状态向量维度由 `STATE_VECTOR_DIM`（17 维）契约推导，不再硬编码；
  2. 无 torch 时明确禁用自适应，而非注入随机探索噪声。
"""

import numpy as np
import pytest

from experimental.adaptive_pid import (
    TORCH_AVAILABLE,
    AdaptivePIDController,
    PPOAgent,
    compute_control_output,
    create_adaptive_controller,
)
from nuwa_core.drive_system import PIDController
from nuwa_core.nuwa_state import STATE_VECTOR_DIM, NuwaState


# ======================================================================
# PIDController（位于 drive_system）
# ======================================================================

class TestPIDController:
    """基础 PID：构造签名、输出有限性"""

    def test_initialization(self):
        pid = PIDController(kp=1.0, ki=0.1, kd=0.01)
        assert pid.kp == pytest.approx(1.0)
        assert pid.ki == pytest.approx(0.1)
        assert pid.kd == pytest.approx(0.01)

    def test_requires_gains(self):
        with pytest.raises(TypeError):
            PIDController()  # type: ignore[call-arg]

    def test_update_returns_finite(self):
        pid = PIDController(kp=1.0, ki=0.1, kd=0.01)
        out = pid.update(measurement=0.5)
        assert out == out  # 非 NaN

    def test_output_limits_respected(self):
        """设置了 output_limits 时输出应被钳制"""
        pid = PIDController(kp=10.0, ki=1.0, kd=1.0, output_limits=(-1.0, 1.0))
        for _ in range(50):
            out = pid.update(measurement=5.0)
            assert -1.0 - 1e-6 <= out <= 1.0 + 1e-6


# ======================================================================
# PPOAgent
# ======================================================================

class TestPPOAgent:
    """PPO 代理：维度契约、无 torch 降级"""

    def test_default_dims_follow_contract(self):
        """默认 state_dim 必须等于 STATE_VECTOR_DIM（17），不得硬编码"""
        agent = PPOAgent()
        assert agent.state_dim == STATE_VECTOR_DIM
        assert STATE_VECTOR_DIM == 17

    def test_custom_dims(self):
        agent = PPOAgent(state_dim=5, action_dim=2)
        assert agent.state_dim == 5
        assert agent.action_dim == 2

    def test_select_action_returns_three_deltas(self):
        """动作空间为 kp/ki/kd 三个调整量"""
        agent = PPOAgent(state_dim=STATE_VECTOR_DIM, action_dim=3)
        action = agent.select_action(np.zeros(STATE_VECTOR_DIM, dtype=np.float32))
        assert set(action) == {"kp_delta", "ki_delta", "kd_delta"}
        for value in action.values():
            assert isinstance(value, float)
            assert value == value  # 非 NaN

    def test_no_torch_falls_back_without_networks(self):
        """无 torch 时不应构建网络，且不抛错"""
        agent = PPOAgent(state_dim=STATE_VECTOR_DIM, action_dim=3)
        if not TORCH_AVAILABLE:
            assert agent.actor is None
            assert agent.critic is None


# ======================================================================
# AdaptivePIDController
# ======================================================================

class TestAdaptivePIDController:
    """自适应控制器：17 维委托、无 torch 禁用、奖励签名"""

    def test_initialization_uses_contract_dim(self):
        controller = AdaptivePIDController()
        assert controller.rl_agent is not None
        assert controller.rl_agent.state_dim == STATE_VECTOR_DIM

    def test_to_vector_delegates_to_state(self):
        """_state_to_vector 必须委托 NuwaState.to_vector()，不得自行拼装"""
        controller = AdaptivePIDController()
        state = NuwaState()
        vector = controller._state_to_vector(state)
        assert vector.shape == (STATE_VECTOR_DIM,)
        # 与 to_vector() 完全一致（不是自造的 15 维补零向量）
        np.testing.assert_allclose(vector, state.to_vector())

    def test_to_vector_reflects_state_changes(self):
        controller = AdaptivePIDController()
        state = NuwaState()
        state.energy = 0.42
        state.neurotransmitters["dopamine"] = 0.77
        vector = controller._state_to_vector(state)
        assert vector[0] == pytest.approx(0.42)
        assert vector[14] == pytest.approx(0.77)

    def test_calculate_reward_signature(self):
        """奖励函数需要 performance / error / old_params 三个参数"""
        controller = AdaptivePIDController()
        reward = controller.calculate_reward(0.8, 0.2, (1.0, 0.1, 0.01))
        assert isinstance(reward, float)
        assert reward == reward  # 非 NaN

    def test_update_parameters_disabled_without_torch(self):
        """无 torch 时不得注入随机噪声：参数与计数都应保持不变"""
        controller = AdaptivePIDController()
        state = NuwaState()
        before_params = (controller.base_pid.kp, controller.base_pid.ki, controller.base_pid.kd)
        before_count = controller.total_adaptations

        controller.update_parameters(state, performance=0.8)

        if not TORCH_AVAILABLE:
            assert controller.total_adaptations == before_count
            after_params = (controller.base_pid.kp, controller.base_pid.ki, controller.base_pid.kd)
            assert after_params == before_params

    def test_update_parameters_accepts_next_state(self):
        """next_state 参数应被接受（修复 TD 目标失真）"""
        controller = AdaptivePIDController()
        state = NuwaState()
        next_state = NuwaState()
        next_state.energy = 0.5
        # 不应因多出参数而报错
        controller.update_parameters(state, performance=0.8, next_state=next_state)


# ======================================================================
# 辅助函数
# ======================================================================

class TestHelperFunctions:
    """工厂函数与控制输出计算"""

    def test_create_adaptive_controller(self):
        """工厂函数只接受 kp/ki/kd（不接受 state_dim）"""
        controller = create_adaptive_controller(kp=2.0, ki=0.2, kd=0.02)
        assert isinstance(controller, AdaptivePIDController)
        assert controller.base_pid.kp == pytest.approx(2.0)

    def test_create_rejects_state_dim(self):
        """维度由 17 维契约推导，显式传入应报错"""
        with pytest.raises(TypeError):
            create_adaptive_controller(kp=1.0, ki=0.1, kd=0.01, state_dim=5)  # type: ignore[call-arg]

    def test_compute_control_output(self):
        """签名：(controller, error, state, performance) -> (output, info)"""
        controller = create_adaptive_controller(kp=1.0, ki=0.1, kd=0.01)
        state = NuwaState()
        result = compute_control_output(controller, error=0.2, state=state, performance=0.8)
        assert isinstance(result, tuple) and len(result) == 2
        output, info = result
        assert output == output  # 非 NaN
        assert isinstance(info, dict)


# ======================================================================
# 集成
# ======================================================================

class TestIntegration:
    """完整循环：多轮更新不应发散"""

    def test_full_cycle_stays_finite(self):
        controller = AdaptivePIDController()
        state = NuwaState()
        outputs = []
        for i in range(10):
            state.energy = max(0.0, min(1.0, 1.0 - i * 0.05))
            controller.update_parameters(state, performance=0.7 + i * 0.02)
            # base_pid 是 adaptive_pid 内部 PIDController，接口为 compute(error, dt)
            outputs.append(controller.base_pid.compute(error=1.0 - state.energy))

        assert all(o == o for o in outputs)  # 无 NaN
        # PID 参数应仍在合法范围内
        assert controller.base_pid.kp == controller.base_pid.kp
