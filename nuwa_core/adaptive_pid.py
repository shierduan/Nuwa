"""兼容垫片：`nuwa_core.adaptive_pid` 已移至 `experimental.adaptive_pid`。

保留此文件是为了不破坏既有导入（如 `from nuwa_core.adaptive_pid import
create_adaptive_controller`）。新代码请直接从 `experimental.adaptive_pid` 导入。

该模块**未接入内核主链路**，属实验性算法。
"""

import warnings

from experimental.adaptive_pid import (  # noqa: F401
    AdaptivePIDController,
    PPOAgent,
    compute_control_output,
    create_adaptive_controller,
)

warnings.warn(
    "nuwa_core.adaptive_pid 已移至 experimental.adaptive_pid（实验模块，未接入主链路），"
    "请改用 `from experimental.adaptive_pid import ...`",
    DeprecationWarning,
    stacklevel=2,
)

__all__ = [
    "AdaptivePIDController",
    "PPOAgent",
    "compute_control_output",
    "create_adaptive_controller",
]
