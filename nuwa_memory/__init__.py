"""nuwa-memory：Nuwa 记忆层独立 SDK。

把 Nuwa 的"情绪一致性记忆 + 图增强召回"从内核里剥离出来，
可独立用于其他项目，不依赖 LLM / Web / 授权网关。

快速开始::

    from nuwa_memory import MemoryClient, HashingEmbedding

    client = MemoryClient("demo", data_dir="./data", embedding=HashingEmbedding())
    client.remember("用户喜欢周末徒步")
    hits = client.recall("周末爱好", top_k=3)

依赖注入：任何提供 ``encode(text, convert_to_numpy=True) -> np.ndarray``
的对象都可作为 embedding（SentenceTransformer 原生兼容）。无外部模型时用
``HashingEmbedding`` 做确定性的词袋哈希向量，便于离线测试与对照实验。
"""

from .client import (
    HashingEmbedding,
    MemoryClient,
    MemoryConfig,
    recall_with_graph,
)
from .memory_store import InMemoryStore

__all__ = [
    "MemoryClient",
    "MemoryConfig",
    "HashingEmbedding",
    "InMemoryStore",
    "recall_with_graph",
]

__version__ = "0.1.0"
