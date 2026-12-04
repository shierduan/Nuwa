"""pytest 全局配置：统一注入项目根到 sys.path。

背景：测试原先散落在仓库根目录，各自用 `sys.path.insert(0, dirname(__file__))`
注入项目根。收拢到 `tests/unit/`、`tests/integration/` 后，`__file__` 的父目录
变成 `tests/unit`，会导致 `import nuwa_core` 失败。

这里在项目根注入一次，所有测试不再需要自行处理路径。
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
