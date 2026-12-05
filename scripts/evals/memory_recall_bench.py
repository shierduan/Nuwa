"""路线 A：记忆检索对照实验（Recall@k 基准）。

用法::

    python scripts/evals/memory_recall_bench.py [--out reports/memory_recall.json]

基准集内置 12 条记忆 + 6 个查询，每个查询标注相关记忆（按 memory_id 的内容指纹）。
三种策略对照：
- keyword: 字符串关键字匹配（无需 embedding 的朴素基线）
- vector:  HashingEmbedding + 情绪一致性向量检索（nuwa-memory SDK）
- graph:   在 vector 之上叠加图增强召回

所有策略共用同一份写入数据，且 embedding 为确定性哈希，结果可复现、无外部模型下载。
注意：这是"链路正确性 + 相对差异"评测，不是语义质量评测（那需要真实 embedding）。
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

# 允许从仓库根目录直接运行
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nuwa_memory import HashingEmbedding, MemoryClient  # noqa: E402

CORPUS: List[Tuple[str, str]] = [
    ("周末常去城郊徒步，喜欢清晨出发", "hobby"),
    ("对量子计算感兴趣，尤其喜欢解释叠加态", "tech"),
    ("在准备换工作，想先休息两个月调整状态", "career"),
    ("养了一只叫团子的橘猫，很黏人", "pet"),
    ("偏好被称呼小安，喜欢简洁直接的回答", "preference"),
    ("最近在读认知科学，关注记忆巩固机制", "reading"),
    ("对深海生物发光现象感到好奇", "curiosity"),
    ("讨厌冗长的铺垫，希望先给结论", "preference"),
    ("每周三晚上有固定的瑜伽课", "schedule"),
    ("和朋友讨论过人工智能伦理问题", "ethics"),
    ("喜欢喝手冲咖啡，豆子偏好浅烘", "hobby"),
    ("害怕坐过山车，喜欢平稳的游乐设施", "fear"),
]

QUERIES: List[Tuple[str, List[str]]] = [
    ("周末有什么爱好", ["hobby"]),
    ("解释一下量子力学", ["tech"]),
    ("工作上的打算", ["career"]),
    ("家里宠物", ["pet"]),
    ("怎么称呼你喜欢的方式", ["preference"]),
    ("最近读什么书", ["reading"]),
]


def _expected_ids(by_tag: Dict[str, List[str]]) -> Dict[str, List[str]]:
    """按写入时收集的真实 memory_id 生成期望命中集合。

    ID 形如 ``{微秒时间戳}_{内容指纹}``，无法在写入前预计算，
    因此必须以 remember() 的返回值为准，而不是重新调用 generate_memory_id。
    """
    return {
        query: [mid for tag in tags for mid in by_tag.get(tag, [])]
        for query, tags in QUERIES
    }


def keyword_search(client: MemoryClient, query: str, top_k: int) -> List[str]:
    """朴素基线：按字/词重叠计数排序，直接读底层记忆文本。"""
    rows = client._cortex.get_all_memories(limit=500)
    q_units = set(_units(query))
    scored = []
    for row in rows:
        text = str(row.get("text", ""))
        units = set(_units(text))
        overlap = len(q_units & units)
        if overlap:
            scored.append((overlap, row.get("id", "")))
    scored.sort(reverse=True)
    return [mid for _, mid in scored[:top_k]]


def _units(text: str) -> List[str]:
    """中文按单字切分，英文/数字按词切分（与 HashingEmbedding 保持一致）"""
    import re
    units: List[str] = []
    for token in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", (text or "").lower()):
        if "\u4e00" <= token[0] <= "\u9fff":
            units.extend(list(token))
        else:
            units.append(token)
    return units


def recall_at_k(retrieved: List[str], expected: List[str], k: int) -> float:
    """命中任一期望记忆即算相关（二值 Recall@k）"""
    if not expected:
        return 0.0
    return 1.0 if any(mid in retrieved[:k] for mid in expected) else 0.0


def _make_embedding(kind: str):
    if kind == "hash":
        return HashingEmbedding(), "HashingEmbedding (deterministic, no external model)"
    if kind == "sentence-transformers":
        from nuwa_core.model_utils import ensure_embedding_model_dir
        from sentence_transformers import SentenceTransformer

        model_path = ensure_embedding_model_dir(SentenceTransformer)
        if not model_path:
            raise RuntimeError("未找到可用的 SentenceTransformer 本地模型目录")
        return SentenceTransformer(model_path, local_files_only=True), model_path
    raise ValueError(f"未知 embedding 类型: {kind}")


def run(strategy: str, embedding: Any) -> Dict[str, Any]:
    tmp = Path(tempfile.mkdtemp(prefix="nuwa_mem_bench_"))
    client = MemoryClient("recall_bench", data_dir=str(tmp), embedding=embedding)
    by_tag: Dict[str, List[str]] = {}
    for text, tag in CORPUS:
        mid = client.remember(text, {"importance": 0.7})
        if mid is None:
            raise RuntimeError("写入失败：请确认底层存储可用且注入了 embedding")
        by_tag.setdefault(tag, []).append(mid)

    expected = _expected_ids(by_tag)
    ks = (1, 3, 5)
    scores = {f"recall@{k}": 0.0 for k in ks}
    details = []
    for query, _tags in QUERIES:
        if strategy == "keyword":
            hits = keyword_search(client, query, max(ks))
        elif strategy == "vector":
            client.config.graph_enabled = False
            hits = [r["metadata"]["id"] for r in client.recall(query, top_k=max(ks))]
        elif strategy == "graph":
            client.config.graph_enabled = True
            hits = [r["metadata"]["id"] for r in client.recall(query, top_k=max(ks))]
        else:
            raise ValueError(f"未知策略: {strategy}")
        row: Dict[str, Any] = {"query": query, "hits": len(hits)}
        for k in ks:
            score = recall_at_k(hits, expected[query], k)
            scores[f"recall@{k}"] += score
            row[f"recall@{k}"] = score
        details.append(row)

    n = len(QUERIES)
    return {
        "strategy": strategy,
        "corpus_size": len(CORPUS),
        "queries": n,
        "scores": {key: round(value / n, 4) for key, value in scores.items()},
        "details": details,
        "stats": client.stats(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="记忆检索 Recall@k 对照实验")
    parser.add_argument("--out", default="", help="报告输出路径（JSON）；不传则只打印")
    parser.add_argument(
        "--embedding", default="hash",
        choices=("hash", "sentence-transformers"),
        help="hash=可复现离线基线；sentence-transformers=真实语义质量（需本地模型）",
    )
    args = parser.parse_args()

    embedding, embedding_desc = _make_embedding(args.embedding)
    report = {
        "embedding": embedding_desc,
        "note": (
            "链路正确性/相对差异评测，非语义质量评测；真实语义质量请装好本地模型后"
            " 用 --embedding sentence-transformers 重跑"
            if args.embedding == "hash" else "真实语义质量评测"
        ),
        "results": [run(s, embedding) for s in ("keyword", "vector", "graph")],
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"\n报告已写入: {path}")


if __name__ == "__main__":
    main()
