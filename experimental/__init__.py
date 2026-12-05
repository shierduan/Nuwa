"""实验模块（experimental）

这里存放**尚未接入内核主链路**的算法实现，用于验证与基准测试。
它们不会被 `NuwaKernelAsync.process_input` 调用，也不从 `nuwa_core` 默认导出。

当前内容：

- `adaptive_pid` —— PID + 简化版 PPO 参数自适应。
  内核未使用；维度契约已对齐：PPO 按 `STATE_VECTOR_DIM`（17 维）建网，
  状态向量委托 `NuwaState.to_vector()`。

使用方式（需显式导入）::

    from experimental.adaptive_pid import create_adaptive_controller

若从旧路径 `nuwa_core.adaptive_pid` 导入，会命中 `nuwa_core/adaptive_pid.py`
的兼容垫片，它会转发到本目录并发出 DeprecationWarning。
"""

__all__ = ["adaptive_pid"]
