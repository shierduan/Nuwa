"""实验模块（experimental）

这里存放**尚未接入内核主链路**的算法实现，用于验证与基准测试。
它们不会被 `NuwaKernelAsync.process_input` 调用，也不从 `nuwa_core` 默认导出。

当前内容：

- `adaptive_pid` —— PID + 简化版 PPO 参数自适应。
  内核未使用；且其 PPO 按 17 维建网，与 `NuwaState.to_vector()` 的 13 维不一致，
  启用前须先完成维度契约对齐（见 PLAN.md 批次 4）。

使用方式（需显式导入）::

    from experimental.adaptive_pid import create_adaptive_controller

若从旧路径 `nuwa_core.adaptive_pid` 导入，会命中 `nuwa_core/adaptive_pid.py`
的兼容垫片，它会转发到本目录并发出 DeprecationWarning。
"""

__all__ = ["adaptive_pid"]
