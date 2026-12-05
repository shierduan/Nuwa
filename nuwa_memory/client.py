"""记忆层 SDK 实现：包装现有 MemoryCortex / 图增强，提供稳定公开 API。"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from nuwa_core.memory_cortex import MemoryCortex
from nuwa_core.memory_graph import GraphEnhancedMemoryCortex
from nuwa_core.vector_store import ZVEC_AVAILABLE

from .memory_store import InMemoryStore

# 与 MemoryCortex.VECTOR_DIM 一致（all-MiniLM-L6-v2）
DEFAULT_DIM = 384
_WORD_RE = re.compile(r"[\w\u4e00-\u9fff]+")


class HashingEmbedding:
    """确定性的词袋哈希 embedding，零外部依赖。

    用于离线测试 / 对照实验基线。语义质量不如 SentenceTransformer，
    但可复现、无下载，且能被 MemoryCortex 原样消费。
    """

    def __init__(self, dim: int = DEFAULT_DIM):
        self.dim = int(dim)

    def encode(self, text: str, convert_to_numpy: bool = True, **kwargs) -> np.ndarray:
        vec = np.zeros(self.dim, dtype=np.float32)
        tokens = _WORD_RE.findall((text or "").lower())
        if not tokens:
            return vec
        for token in tokens:
            # 中文按字切分，兼顾单字与整词
            units = list(token) if len(token) > 1 and "\u4e00" <= token[0] <= "\u9fff" else [token]
            for unit in units:
                digest = hashlib.blake2b(unit.encode("utf-8"), digest_size=8).digest()
                idx = int.from_bytes(digest[:4], "big") % self.dim
                sign = 1.0 if digest[4] & 1 else -1.0
                vec[idx] += sign
        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec /= norm
        return vec if convert_to_numpy else vec.tolist()


@dataclass
class MemoryConfig:
    """SDK 配置"""

    project_name: str = "nuwa"
    data_dir: str = "data"
    graph_enabled: bool = True
    emotion_weight: float = 0.3


class MemoryClient:
    """Nuwa 记忆层的高层客户端。

    所有方法对底层引擎降级（无 embedding / 存储不可用）保持宽容：
    写入失败返回 None，检索返回空列表，不让记忆层故障拖垮调用方。
    """

    def __init__(
        self,
        project_name: str,
        data_dir: str = "data",
        embedding: Any = None,
        config: Optional[MemoryConfig] = None,
        store: Any = None,
    ):
        cfg = config or MemoryConfig(project_name=project_name, data_dir=data_dir)
        self.config = cfg
        self.embedding = embedding
        self.store = store or (None if ZVEC_AVAILABLE else InMemoryStore())

        # 用图增强皮层作为统一入口；内部持有 MemoryCortex
        self._graph = GraphEnhancedMemoryCortex(cfg.project_name, cfg.data_dir)
        self._cortex: MemoryCortex = self._graph.memory_cortex
        if self.store is not None:
            # zvec 缺失 / 显式注入时替换底层存储，MemoryCortex 只依赖抽象
            self._cortex.store = self.store
        if embedding is not None:
            # 注入 embedding 后走真实的向量检索链路（否则 store/recall 直接降级）
            self._cortex.embedding_model = embedding
            if getattr(self._cortex, "store", None) is not None:
                try:
                    self._cortex.store.embedding_model = embedding
                except Exception:
                    pass

    @property
    def vector_dim(self) -> int:
        return int(getattr(self._cortex, "VECTOR_DIM", DEFAULT_DIM))

    def remember(
        self,
        text: str,
        metadata: Optional[Dict[str, Any]] = None,
        timestamp: Optional[Any] = None,
    ) -> Optional[str]:
        """写入一条记忆，返回 memory_id；失败返回 None"""
        return self._graph.store_memory(text, metadata=metadata, timestamp=timestamp)

    def recall(
        self,
        query: str,
        top_k: int = 5,
        emotion_vector: Optional[Sequence[float]] = None,
    ) -> List[Dict[str, Any]]:
        """按情绪一致性 + 图增强召回记忆"""
        if self.config.graph_enabled:
            return self._graph.recall_by_emotion(
                query,
                current_emotion_vector=np.asarray(emotion_vector, dtype=np.float32)
                if emotion_vector is not None else None,
                top_k=top_k,
                emotion_weight=self.config.emotion_weight,
            )
        return self._cortex.recall_by_emotion(
            query,
            current_emotion_vector=np.asarray(emotion_vector, dtype=np.float32)
            if emotion_vector is not None else None,
            top_k=top_k,
            emotion_weight=self.config.emotion_weight,
        )

    def stats(self) -> Dict[str, Any]:
        """记忆库统计"""
        return self._cortex.get_stats()

    def trajectory(self, memory_id: str) -> List[Dict[str, Any]]:
        """取某条记忆的关联轨迹"""
        return self._graph.get_memory_trajectory(memory_id)

    def communities(self) -> List[Dict[str, Any]]:
        """记忆社群（主题聚类）"""
        return self._graph.find_communities()

    def close(self) -> None:
        """释放资源（zvec 为进程内嵌入式，目前仅保留接口对称性）"""
        return None


def recall_with_graph(
    client: MemoryClient,
    query: str,
    top_k: int = 5,
) -> List[Dict[str, Any]]:
    """便捷函数：强制开启图增强的一次召回"""
    previous = client.config.graph_enabled
    client.config.graph_enabled = True
    try:
        return client.recall(query, top_k=top_k)
    finally:
        client.config.graph_enabled = previous
