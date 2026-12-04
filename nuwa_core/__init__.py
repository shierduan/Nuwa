"""
女娲核心引擎 (Nuwa Core Engine)

一个完整的、独立的核心引擎包，包含：
- 女娲内核：类人AI对话系统（统一异步架构）

核心模块：
- nuwa_kernel_async: 女娲内核（统一异步架构），类人AI对话系统
- nuwa_state: 女娲状态管理
- drive_system: 生物节律系统
- memory_cortex: 记忆皮层
- memory_dreamer: 记忆梦境系统
- personality: 人格管理模块
- self_evolution: 自我进化模块
- self_evolution_state: 自我进化状态管理
- cache_manager: 缓存管理器
- memory_optimizer: 内存优化器
- riemannian_semantic_field: 黎曼几何语义场（实验性算法，但已接入主链路，
  可用配置项 enable_semantic_field 关闭）

实验模块（未接入主链路，见 experimental/）：
- adaptive_pid: 自适应PID控制（PPO）——已移出本包，需显式从 experimental 导入

注意：nuwa_kernel.py 已废弃，统一使用 nuwa_kernel_async.py
"""

# 女娲内核相关（统一为异步架构，保持向后兼容）
# 注意：自适应 PID / PPO 已移至 experimental.adaptive_pid（未接入主链路），
# 不再从本包默认导出。需要时显式导入：from experimental.adaptive_pid import ...
from .drive_system import BioRhythm, PIDController
from .memory_cortex import MemoryCortex
from .memory_dreamer import MemoryDreamer

# 监控指标收集
from .metrics_collector import (
    MetricsCollector,
    MetricsConfig,
    get_metrics_collector,
    init_metrics_collector,
    record_cache_operation,
    record_event_processing,
    record_llm_call_performance,
    record_response_time,
    record_riemannian_calculation,
)
from .model_utils import DEFAULT_EMBEDDING_DIR, EMBEDDING_MODEL_NAME, ensure_embedding_model_dir
from .nuwa_kernel_async import NuwaKernelAsync  # 同时导出新的异步内核名称
from .nuwa_kernel_async import NuwaKernelAsync as NuwaKernel
from .nuwa_state import NuwaState
from .personality import Personality
from .self_evolution_state import SelfEvolutionState

# 事件系统
from .state_events import (
    AsyncStateEventEmitter,
    EventFilter,
    EventLogger,
    StateEvent,
    StateEventEmitter,
    StateEventListener,
    StateEventType,
    emit_global_async_event,
    emit_global_event,
    get_global_async_emitter,
    get_global_event_emitter,
)

__all__ = [
    # 女娲内核
    "NuwaKernel",
    "NuwaKernelAsync",  # 新增：导出异步内核名称
    "NuwaState",
    "BioRhythm",
    "PIDController",
    "MemoryCortex",
    "MemoryDreamer",
    "Personality",
    "SelfEvolutionState",
    # 自适应PID控制已移至 experimental.adaptive_pid，不在此导出
    # 模型工具
    "EMBEDDING_MODEL_NAME",
    "DEFAULT_EMBEDDING_DIR",
    "ensure_embedding_model_dir",
    # 事件系统
    "StateEventType",
    "StateEvent",
    "StateEventEmitter",
    "AsyncStateEventEmitter",
    "StateEventListener",
    "EventLogger",
    "EventFilter",
    "get_global_event_emitter",
    "get_global_async_emitter",
    "emit_global_event",
    "emit_global_async_event",

    # 监控指标
    "MetricsCollector",
    "MetricsConfig",
    "get_metrics_collector",
    "init_metrics_collector",
    "record_response_time",
    "record_riemannian_calculation",
    "record_event_processing",
    "record_cache_operation",
    "record_llm_call_performance",
]

