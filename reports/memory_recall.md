# 路线 A 记忆检索对照实验报告

> 生成时间：2026-12-05
> 数据：`reports/memory_recall.json`（由 `scripts/evals/memory_recall_bench.py` 生成，可复现）

## 实验设置

- **语料**：12 条标注记忆，覆盖爱好/技术/职业/宠物/偏好/阅读/好奇/日程/伦理/恐惧十类；
- **查询**：6 条自然语言查询，每条标注期望命中的类别；
- **指标**：Recall@1 / Recall@3 / Recall@5（命中任一相关记忆即计 1）；
- **Embedding**：`HashingEmbedding`（384 维词袋哈希，零外部依赖、跨进程可复现）；
- **存储**：SDK 自带 `InMemoryStore`（当前环境缺 zvec，SDK 自动降级）；
- **策略**：
  - `keyword`：字/词重叠计数排序（朴素基线）；
  - `vector`：向量语义检索 + 情绪一致性加权（关闭图增强）；
  - `graph`：在 vector 上叠加图召回与邻居信息（开启图增强）。

## 结果

| 策略 | Recall@1 | Recall@3 | Recall@5 |
| --- | --- | --- | --- |
| keyword | 0.5000 | 0.8333 | 0.8333 |
| vector | 0.5000 | 0.8333 | 0.8333 |
| graph | 0.3333 | 0.8333 | 0.8333 |

## 结论与边界

1. **三种策略在 Recall@3/5 上持平**（0.8333），唯一未命中的查询是"最近读什么书"——语料里"认知科学/记忆巩固"与查询字面重叠低，哈希 embedding 也无法建立语义关联。这属于基准集与 embedding 能力的局限，不是排序 bug。
2. **图增强在 Recall@1 上反而下降**（0.3333 < 0.5）：图召回引入的候选在哈希向量下与查询的相似度虚高，挤掉了首位正确结果。这提示图增强的权重策略需要调参，不能无条件默认开启。
3. **这不是语义质量评测**。哈希 embedding 不具备语义泛化能力，因此 vector 与 keyword 得分相同是预期内的。要评估真实语义质量，需在有本地 `all-MiniLM-L6-v2` 模型的环境执行：

   ```bash
   python scripts/evals/memory_recall_bench.py --embedding sentence-transformers
   ```

4. **下一步**：扩大基准集（>50 组查询）、引入 MRR/nDCG、对图增强权重做网格搜索，并在真实 embedding 下重跑对照。

## 复现

```bash
python scripts/evals/memory_recall_bench.py --out reports/memory_recall.json
```
