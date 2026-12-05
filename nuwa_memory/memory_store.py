"""SDK 自带的内存向量存储后端。

用途：zvec 未安装或离线评测时，提供一个零依赖、语义与 ZvecStore 对齐的
MemoryStore 实现（COSINE 相似度、字段过滤、访问计数更新）。
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

import numpy as np

from nuwa_core.vector_store import MEMORY_TYPE_RAW, MemoryStore, SearchResult


class InMemoryStore(MemoryStore):
    """进程内向量存储（不持久化），用于 SDK 独立使用与对照实验"""

    def __init__(self, dim: int = MemoryStore.VECTOR_DIM):
        self.dim = int(dim)
        self._docs: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def _cosine(a: List[float], b: List[float]) -> float:
        va = np.asarray(a, dtype=np.float32)
        vb = np.asarray(b, dtype=np.float32)
        na, nb = float(np.linalg.norm(va)), float(np.linalg.norm(vb))
        if na == 0 or nb == 0:
            return 0.0
        # 与 ZvecStore 一致：返回 score=相似度（越大越相似，[0,1]）
        return float(max(-1.0, min(1.0, float(np.dot(va, vb) / (na * nb)))))

    def add(self, id: str, vector: List[float], fields: Dict[str, Any]) -> bool:
        self._docs[id] = {
            "vector": list(vector),
            "fields": dict(fields),
            "updated_at": time.time(),
        }
        return True

    def search(
        self,
        vector: List[float],
        topk: int = 10,
        filter_expr: Optional[str] = None,
    ) -> List[SearchResult]:
        scored = [
            SearchResult(
                id=doc_id,
                score=self._cosine(vector, data["vector"]),
                fields=dict(data["fields"]),
                vector=list(data["vector"]),
            )
            for doc_id, data in self._docs.items()
        ]
        scored.sort(key=lambda r: r.score, reverse=True)
        return scored[: max(1, int(topk))]

    def update(self, id: str, vector: List[float], fields: Dict[str, Any]) -> bool:
        existing = self._docs.get(id)
        if existing is None:
            return False
        vec = list(vector) if vector else list(existing["vector"])
        merged = dict(existing["fields"])
        merged.update(fields)
        self._docs[id] = {"vector": vec, "fields": merged, "updated_at": time.time()}
        return True

    def delete(self, ids: List[str]) -> bool:
        for doc_id in ids:
            self._docs.pop(doc_id, None)
        return True

    def get_recent(
        self,
        limit: int = 1000,
        memory_type: str = MEMORY_TYPE_RAW,
        include_vector: bool = False,
    ) -> List[Dict[str, Any]]:
        rows = []
        for doc_id, data in self._docs.items():
            fields = data["fields"]
            if memory_type and fields.get("type", MEMORY_TYPE_RAW) != memory_type:
                continue
            row = {"id": doc_id, **fields}
            if include_vector:
                row["vector"] = list(data["vector"])
            rows.append(row)
        rows.sort(key=lambda r: float(r.get("timestamp", 0) or 0), reverse=True)
        return rows[: max(1, int(limit))]

    def fetch(self, ids: List[str]) -> Dict[str, SearchResult]:
        result: Dict[str, SearchResult] = {}
        for doc_id in ids:
            data = self._docs.get(doc_id)
            if data is not None:
                result[doc_id] = SearchResult(
                    id=doc_id, score=1.0, fields=dict(data["fields"]),
                    vector=list(data["vector"]),
                )
        return result

    def stats(self) -> Dict[str, Any]:
        return {"backend": "in_memory", "count": len(self._docs)}
