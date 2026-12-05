"""nuwa-memory SDK 单元测试：独立可用、注入式 embedding、图召回与降级。"""

from __future__ import annotations

import numpy as np

from nuwa_memory import HashingEmbedding, InMemoryStore, MemoryClient, MemoryConfig


def test_hashing_embedding_deterministic_and_normalized():
    a = HashingEmbedding()
    b = HashingEmbedding()
    va, vb = a.encode("周末喜欢徒步"), b.encode("周末喜欢徒步")
    assert va.shape == (384,)
    assert np.allclose(va, vb), "同文本必须产生相同向量"
    assert abs(float(np.linalg.norm(va)) - 1.0) < 1e-5
    assert np.allclose(a.encode("完全不同的另一句话"), a.encode("完全不同的另一句话"))
    assert not np.allclose(va, a.encode("量子计算与深海生物"))


def test_sdk_roundtrip_with_in_memory_store(tmp_path):
    client = MemoryClient(
        "sdk_test", data_dir=str(tmp_path),
        embedding=HashingEmbedding(), store=InMemoryStore(),
    )
    mid = client.remember("用户喜欢周末徒步", {"importance": 0.8})
    assert mid and isinstance(mid, str)
    assert client.stats()["count"] == 1
    hits = client.recall("周末徒步", top_k=3)
    assert hits and hits[0]["metadata"]["id"] == mid
    assert hits[0]["similarity"] > 0


def test_sdk_graph_toggle_and_helpers(tmp_path):
    client = MemoryClient(
        "sdk_graph", data_dir=str(tmp_path),
        embedding=HashingEmbedding(), store=InMemoryStore(),
    )
    client.remember("喜欢手冲咖啡，偏好浅烘豆子")
    client.config.graph_enabled = False
    plain = client.recall("咖啡", top_k=3)
    assert plain and all("neighbors" not in h for h in plain)
    client.config.graph_enabled = True
    graph = client.recall("咖啡", top_k=3)
    assert graph and any("neighbors" in h for h in graph)
    assert isinstance(client.communities(), list)
    assert isinstance(client.trajectory("missing-id"), list)


def test_sdk_degrades_without_embedding(tmp_path):
    client = MemoryClient(
        "sdk_degrade", data_dir=str(tmp_path),
        embedding=None, store=InMemoryStore(),
    )
    assert client.remember("没有 embedding 的记忆") is None
    assert client.recall("任何查询") == []
