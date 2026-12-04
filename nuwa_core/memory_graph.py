"""
图神经网络记忆增强模块 (Graph Neural Network Memory Enhancement)

功能：基于图结构的记忆关联和演化追踪，增强记忆系统的长期关联能力。

核心特性：
- 记忆关联图：基于语义相似度构建记忆之间的关联关系
- 演化轨迹追踪：支持记忆的长期演化分析
- 社区发现：自动识别记忆的主题社区
- 路径分析：记忆之间的关联路径查询

技术栈：
- NetworkX: 图结构存储和分析
- GNN (Graph Neural Network): 图神经网络用于节点表示学习
- LanceDB: 向量存储（兼容现有架构）
"""

import json
import os
from datetime import datetime
from typing import Any, Dict, List, Optional

try:
    import numpy as np
    NUMPY_AVAILABLE = True
except ImportError:
    np = None
    NUMPY_AVAILABLE = False

try:
    import networkx as nx
    NETWORKX_AVAILABLE = True
except ImportError:
    nx = None
    NETWORKX_AVAILABLE = False

try:
    from sentence_transformers import SentenceTransformer
    EMBEDDING_AVAILABLE = True
except ImportError:
    SentenceTransformer = None
    EMBEDDING_AVAILABLE = False

from .logging_config import get_logger

logger = get_logger(__name__)


def _coerce_float(value: Any, default: float = 0.0) -> float:
    """尽力把任意值转换为有限 float，失败时返回默认值。

    - numpy 标量（如 np.float32）经由 ``float()`` 正常转换；
    - numpy 数组等非标量不予输出，直接回退默认值；
    - NaN / Infinity 视为无效值。
    """
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except (TypeError, ValueError):
            return default
    if NUMPY_AVAILABLE and np is not None and isinstance(value, np.ndarray):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if number != number or number in (float("inf"), float("-inf")):
        return default
    return number


def _coerce_int(value: Any, default: int = 0) -> int:
    """尽力把任意值转换为 int，失败时返回默认值。"""
    try:
        return int(_coerce_float(value, float(default)))
    except (TypeError, ValueError, OverflowError):
        return default


def _coerce_timestamp(value: Any, default: float = 0.0) -> float:
    """把时间戳转换为 epoch 秒（支持数值或 ISO 8601 字符串）。"""
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return default
        try:
            return float(text)
        except ValueError:
            pass
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
        except (ValueError, OSError, OverflowError):
            return default
    return _coerce_float(value, default)


def _coerce_emotions(value: Any) -> Dict[str, float]:
    """把情绪字典规范为 {str: float}；非字典 / 非法值一律跳过。"""
    if not isinstance(value, dict):
        return {}
    result: Dict[str, float] = {}
    for key, raw in value.items():
        score = _coerce_float(raw, float("nan"))
        if score == score:  # 仅保留有效数值（NaN 比较恒为 False）
            result[str(key)] = score
    return result


def _node_attr(attrs: Dict[str, Any], keys: tuple, default: Any = None) -> Any:
    """按顺序读取节点属性，均缺失时回退到 ``attrs['metadata']``。"""
    for key in keys:
        if key in attrs and attrs[key] is not None:
            return attrs[key]
    metadata = attrs.get("metadata")
    if isinstance(metadata, dict):
        for key in keys:
            if key in metadata and metadata[key] is not None:
                return metadata[key]
    return default


class MemoryGraph:
    """
    记忆图 - 基于图结构的记忆关联管理

    功能：
    1. 构建记忆关联图（节点=记忆，边=语义相似度）
    2. 支持记忆演化轨迹追踪
    3. 提供社区发现和路径分析
    """

    def __init__(self, project_name: str, data_dir: str = "data"):
        """
        初始化记忆图

        Args:
            project_name: 项目名称
            data_dir: 数据目录
        """
        self.project_name = project_name
        self.data_dir = data_dir
        self.graph_path = os.path.join(data_dir, project_name, "memory_graph.json")

        # 图结构
        self.graph = None
        if NETWORKX_AVAILABLE:
            self.graph = nx.Graph()

        # 相似度阈值（用于构建边）
        self.similarity_threshold = 0.7

        # 核心向量（用于计算关联强度）
        self.core_vector = None

        # 统计信息
        self.stats = {
            "nodes": 0,
            "edges": 0,
            "communities": 0,
            "last_update": None,
        }

        # 加载或初始化
        self._load_graph()

        logger.info('[OK] MemoryGraph 初始化完成: %s', self.graph_path)
        if self.graph:
            logger.info('   - 节点数: %s', self.graph.number_of_nodes())
            logger.info('   - 边数: %s', self.graph.number_of_edges())

    def _load_graph(self):
        """从文件加载图结构"""
        if not NETWORKX_AVAILABLE:
            logger.warning('[WARN] NetworkX 不可用，图功能受限')
            return

        if os.path.exists(self.graph_path):
            try:
                with open(self.graph_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    # 从 JSON 重建图
                    self.graph = nx.node_link_graph(data)
                    self.stats = data.get("stats", self.stats)
                    logger.info('[OK] 已加载记忆图: %s 个节点', len(self.graph.nodes))
            except Exception as e:
                logger.warning('[WARN] 加载记忆图失败: %s，将创建新图', e)
                self.graph = nx.Graph()
        else:
            self.graph = nx.Graph()

    def save_graph(self):
        """保存图结构到文件"""
        if self.graph is None or not NETWORKX_AVAILABLE:
            return

        try:
            # 确保目录存在
            os.makedirs(os.path.dirname(self.graph_path), exist_ok=True)

            # 更新统计信息
            self.stats["nodes"] = self.graph.number_of_nodes()
            self.stats["edges"] = self.graph.number_of_edges()
            self.stats["last_update"] = datetime.now().isoformat()

            # 转换为 JSON 可序列化格式
            data = nx.node_link_data(self.graph)
            data["stats"] = self.stats

            with open(self.graph_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)

            logger.info('[OK] 记忆图已保存: %s', self.graph_path)
        except Exception as e:
            logger.warning('[WARN] 保存记忆图失败: %s', e)

    def set_core_vector(self, core_vector: Any):
        """设置核心向量（用于关联强度计算）"""
        if NUMPY_AVAILABLE and np is not None:
            if isinstance(core_vector, list):
                self.core_vector = np.array(core_vector)
            elif isinstance(core_vector, np.ndarray):
                self.core_vector = core_vector
            else:
                self.core_vector = core_vector

    def _calculate_similarity(self, vector1: Any, vector2: Any) -> float:
        """计算两个向量的余弦相似度"""
        if not NUMPY_AVAILABLE or np is None:
            return 0.0

        try:
            vec1 = vector1 if isinstance(vector1, np.ndarray) else np.array(vector1)
            vec2 = vector2 if isinstance(vector2, np.ndarray) else np.array(vector2)

            # 归一化
            norm1 = np.linalg.norm(vec1)
            norm2 = np.linalg.norm(vec2)

            if norm1 == 0 or norm2 == 0:
                return 0.0

            vec1 = vec1 / norm1
            vec2 = vec2 / norm2

            # 余弦相似度
            similarity = np.dot(vec1, vec2)

            # 确保是标量
            if isinstance(similarity, np.ndarray):
                similarity = float(np.sum(similarity))

            # 映射到 [0, 1]
            similarity = (similarity + 1.0) / 2.0

            return float(similarity)
        except Exception:
            return 0.0

    def add_memory_node(self, memory_id: str, text: str, vector: Any,
                       metadata: Optional[Dict] = None) -> bool:
        """
        添加记忆节点到图中

        Args:
            memory_id: 记忆ID
            text: 记忆文本
            vector: 向量表示
            metadata: 元数据（timestamp, type, emotions等）

        Returns:
            是否成功添加
        """
        if not NETWORKX_AVAILABLE or self.graph is None:
            return False

        if not NUMPY_AVAILABLE or np is None:
            return False

        try:
            # 确保向量是numpy数组
            if isinstance(vector, list):
                vector = np.array(vector)

            # 添加节点
            # metadata 中补齐 id：检索时图结果需要靠它与向量库结果合并
            node_metadata = dict(metadata or {})
            node_metadata.setdefault("id", memory_id)
            node_data = {
                "text": text,
                "vector": vector.tolist(),  # JSON序列化需要
                "metadata": node_metadata,
                "created_at": datetime.now().isoformat(),
                "access_count": 0,
            }

            self.graph.add_node(memory_id, **node_data)

            # 自动构建关联（如果已有其他节点）
            self._build_associations(memory_id, vector)

            return True

        except Exception as exc:
            logger.warning("添加记忆节点失败: %s", exc)
            return False

    def _build_associations(self, new_memory_id: str, new_vector: Any):
        """为新节点构建关联边"""
        if self.graph is None:
            return

        try:
            added_edges = 0
            for node_id, node_data in self.graph.nodes(data=True):
                if node_id == new_memory_id:
                    continue

                # 获取节点向量
                node_vector = node_data.get("vector")
                if not node_vector:
                    continue

                # 计算相似度
                similarity = self._calculate_similarity(new_vector, node_vector)

                # 如果相似度超过阈值，添加边
                if similarity >= self.similarity_threshold:
                    # 边权重 = 相似度
                    edge_weight = similarity

                    # 如果有核心向量，增强权重
                    if self.core_vector is not None:
                        # 计算两个节点相对于核心的"协同性"
                        sim_to_core1 = self._calculate_similarity(new_vector, self.core_vector)
                        sim_to_core2 = self._calculate_similarity(node_vector, self.core_vector)
                        # 协同性越高，边权重越大
                        synergy = (sim_to_core1 + sim_to_core2) / 2.0
                        edge_weight = similarity * (1.0 + 0.5 * synergy)

                    self.graph.add_edge(new_memory_id, node_id, weight=edge_weight)
                    added_edges += 1

            if added_edges > 0:
                logger.info('[LINK] 为记忆 %s 构建了 %s 条关联边', new_memory_id, added_edges)

        except Exception as e:
            logger.warning('[WARN] 构建关联失败: %s', e)

    def get_memory_trajectory(self, memory_id: str) -> List[Dict[str, Any]]:
        """
        获取记忆的演化轨迹（从根节点到该节点的路径）

        Args:
            memory_id: 目标记忆ID

        Returns:
            路径上的节点列表（按时间顺序）
        """
        if not NETWORKX_AVAILABLE or self.graph is None:
            return []

        if memory_id not in self.graph:
            return []

        try:
            # 寻找根节点（入度为0的节点，或最早的节点）
            roots = [n for n, d in self.graph.in_degree() if d == 0]
            if not roots:
                # 如果没有明确的根，使用最早创建的节点
                nodes_with_time = []
                for node_id, node_data in self.graph.nodes(data=True):
                    created_at = node_data.get("created_at", "")
                    if created_at:
                        nodes_with_time.append((node_id, created_at))

                if nodes_with_time:
                    nodes_with_time.sort(key=lambda x: x[1])
                    roots = [nodes_with_time[0][0]]

            if not roots:
                return []

            # 寻找从根到目标的最短路径（按边权重）
            trajectories = []
            for root in roots:
                try:
                    # 使用最短路径算法（考虑边权重）
                    path = nx.shortest_path(self.graph, source=root, target=memory_id, weight="weight")

                    # 构建路径详情
                    trajectory = []
                    for node_id in path:
                        node_data = self.graph.nodes[node_id]
                        trajectory.append({
                            "memory_id": node_id,
                            "text": node_data.get("text", "")[:100],
                            "created_at": node_data.get("created_at"),
                            "metadata": node_data.get("metadata", {}),
                        })
                    trajectories.append(trajectory)
                except nx.NetworkXNoPath:
                    continue

            # 返回最短的轨迹
            if trajectories:
                trajectories.sort(key=len)
                return trajectories[0]

            return []

        except Exception as e:
            logger.warning('[WARN] 获取演化轨迹失败: %s', e)
            return []

    def find_communities(self) -> List[Dict[str, Any]]:
        """
        发现记忆社区（基于Louvain社区检测算法）

        Returns:
            社区列表，每个社区包含节点和代表性记忆
        """
        if not NETWORKX_AVAILABLE or self.graph is None:
            return []

        try:
            # 使用Louvain算法检测社区
            if hasattr(nx.algorithms, 'community') and hasattr(nx.algorithms.community, 'louvain_communities'):
                communities = nx.algorithms.community.louvain_communities(
                    self.graph, weight="weight", resolution=1.0
                )
            else:
                # 备选：使用贪婪模块度
                communities = list(nx.algorithms.community.greedy_modularity_communities(
                    self.graph, weight="weight"
                ))

            # 包装社区信息
            community_info = []
            for idx, community in enumerate(communities):
                if len(community) < 2:
                    continue

                # 计算社区中心性（最核心的节点）
                subgraph = self.graph.subgraph(community)
                centrality = nx.degree_centrality(subgraph)
                if centrality:
                    center_node = max(centrality.items(), key=lambda x: x[1])[0]
                    center_text = self.graph.nodes[center_node].get("text", "")[:100]
                else:
                    center_node = list(community)[0]
                    center_text = self.graph.nodes[center_node].get("text", "")[:100]

                # 计算社区内平均相似度
                avg_similarity = 0.0
                edge_count = 0
                for _u, _v, data in subgraph.edges(data=True):
                    avg_similarity += data.get("weight", 0.0)
                    edge_count += 1
                if edge_count > 0:
                    avg_similarity /= edge_count

                community_info.append({
                    "community_id": idx,
                    "size": len(community),
                    "center_node": center_node,
                    "center_text": center_text,
                    "avg_similarity": avg_similarity,
                    "members": list(community),
                })

            # 按大小排序
            community_info.sort(key=lambda x: x["size"], reverse=True)

            self.stats["communities"] = len(community_info)

            return community_info

        except Exception as e:
            logger.warning('[WARN] 社区发现失败: %s', e)
            return []

    def query_similar_memories(self, query_vector: Any, top_k: int = 5) -> List[Dict[str, Any]]:
        """
        查询相似记忆（基于图的关联搜索）

        Args:
            query_vector: 查询向量
            top_k: 返回数量

        Returns:
            相似记忆列表
        """
        if not NETWORKX_AVAILABLE or self.graph is None:
            return []

        if not NUMPY_AVAILABLE or np is None:
            return []

        try:
            similarities = []

            for node_id, node_data in self.graph.nodes(data=True):
                node_vector = node_data.get("vector")
                if not node_vector:
                    continue

                # 计算相似度
                similarity = self._calculate_similarity(query_vector, node_vector)

                # 如果节点有边，增强相似度（关联增强）
                edge_bonus = 0.0
                neighbors = list(self.graph.neighbors(node_id))
                if neighbors:
                    # 计算邻居平均权重作为bonus
                    weights = [self.graph[node_id][nbr].get("weight", 0.0) for nbr in neighbors]
                    edge_bonus = sum(weights) / len(weights) * 0.1  # 10%的权重增强

                enhanced_similarity = similarity + edge_bonus

                similarities.append({
                    "memory_id": node_id,
                    "text": node_data.get("text", ""),
                    "similarity": enhanced_similarity,
                    "metadata": node_data.get("metadata", {}),
                    "neighbors": neighbors,
                })

            # 排序并返回top_k
            similarities.sort(key=lambda x: x["similarity"], reverse=True)
            return similarities[:top_k]

        except Exception as e:
            logger.warning('[WARN] 图查询失败: %s', e)
            return []

    def get_statistics(self) -> Dict[str, Any]:
        """获取图的统计信息"""
        if not NETWORKX_AVAILABLE or self.graph is None:
            return {"error": "NetworkX不可用"}

        try:
            stats = {
                "nodes": self.graph.number_of_nodes(),
                "edges": self.graph.number_of_edges(),
                "density": nx.density(self.graph),
                "avg_clustering": nx.average_clustering(self.graph),
                "is_connected": nx.is_connected(self.graph) if self.graph.number_of_nodes() > 0 else False,
                "communities": self.stats.get("communities", 0),
                "last_update": self.stats.get("last_update"),
            }

            # 如果图不为空，添加更多统计
            if self.graph.number_of_nodes() > 0:
                try:
                    stats["avg_degree"] = sum(dict(self.graph.degree()).values()) / self.graph.number_of_nodes()
                    stats["diameter"] = nx.diameter(self.graph) if nx.is_connected(self.graph) else None
                except:
                    pass

            return stats
        except Exception as e:
            return {"error": str(e)}

    def export_graph(self, limit: int = 300) -> Dict[str, Any]:
        """导出供前端可视化的图结构快照（节点 / 边 / 社区 / 统计）。

        节点超过 ``limit`` 时按 ``importance`` 降序、``timestamp`` 降序截断，
        并同步过滤两端不在节点集合中的边。节点属性安全读取，缺失键使用默认值，
        numpy 标量转换为原生 float，numpy 数组不输出。

        任何异常均捕获并以 ``{"available": false, "reason": ...}`` 返回，不抛出。

        Args:
            limit: 最大返回节点数（至少 1，非法值回退 300）

        Returns:
            严格结构：
            ``{"available": true, "nodes": [...], "edges": [...],
            "communities": [...], "stats": {...}}``
        """
        try:
            if not NETWORKX_AVAILABLE or self.graph is None:
                return {"available": False, "reason": "NetworkX 不可用，无法导出记忆图"}

            try:
                max_nodes = max(1, int(limit))
            except (TypeError, ValueError):
                max_nodes = 300

            # 1) 节点排序：importance 降序，其次 timestamp 降序，再截断
            ranked: List[tuple] = []
            for node_id, raw_attrs in self.graph.nodes(data=True):
                attrs = raw_attrs if isinstance(raw_attrs, dict) else {}
                importance = _coerce_float(_node_attr(attrs, ("importance",), 0.0), 0.0)
                # timestamp 优先取业务时间（顶层或 metadata），最后才回退入库时间 created_at
                timestamp_value = _node_attr(attrs, ("timestamp",), None)
                if timestamp_value is None:
                    timestamp_value = _node_attr(attrs, ("created_at",), None)
                timestamp = _coerce_timestamp(timestamp_value, 0.0)
                ranked.append((node_id, importance, timestamp))
            ranked.sort(key=lambda item: (item[1], item[2]), reverse=True)
            selected = ranked[:max_nodes]
            selected_ids = {str(item[0]) for item in selected}

            # 2) 社区发现：复用现有实现，不引入额外依赖；失败/为空则降级
            community_map: Dict[str, int] = {}
            communities: List[Dict[str, Any]] = []
            try:
                found_communities = self.find_communities()
            except Exception as exc:  # 社区发现异常不影响主体导出
                logger.warning("[WARN] 社区发现失败，降级为无社区: %s", exc)
                found_communities = []
            for index, item in enumerate(found_communities or []):
                if not isinstance(item, dict):
                    continue
                community_id = _coerce_int(item.get("community_id"), index)
                members = item.get("members") or []
                if not isinstance(members, (list, tuple, set)):
                    members = []
                for member in members:
                    community_map[str(member)] = community_id
                communities.append({
                    "id": community_id,
                    "size": _coerce_int(item.get("size"), len(members)),
                    "label": f"记忆簇 {community_id}",
                })

            # 3) 节点列表
            nodes: List[Dict[str, Any]] = []
            for node_id, importance, timestamp in selected:
                raw_attrs = self.graph.nodes[node_id]
                attrs = raw_attrs if isinstance(raw_attrs, dict) else {}
                nodes.append({
                    "id": str(node_id),
                    "text": str(_node_attr(attrs, ("text",), "") or ""),
                    "importance": importance,
                    "memory_type": str(
                        _node_attr(attrs, ("memory_type", "type"), "raw") or "raw"
                    ),
                    "emotions": _coerce_emotions(_node_attr(attrs, ("emotions",), {})),
                    "timestamp": timestamp,
                    "access_count": _coerce_int(
                        _node_attr(attrs, ("access_count",), 0), 0
                    ),
                    "community": community_map.get(str(node_id), -1),
                })

            # 4) 边列表（仅保留两端都在导出节点集合中的边）
            edges: List[Dict[str, Any]] = []
            for source, target, raw_data in self.graph.edges(data=True):
                source_id, target_id = str(source), str(target)
                if source_id not in selected_ids or target_id not in selected_ids:
                    continue
                data = raw_data if isinstance(raw_data, dict) else {}
                edges.append({
                    "source": source_id,
                    "target": target_id,
                    "weight": _coerce_float(data.get("weight"), 0.0),
                    "relation_type": str(data.get("relation_type") or "similarity"),
                })

            stats = {
                "nodes": len(nodes),
                "edges": len(edges),
                "communities": len(communities),
            }
            return {
                "available": True,
                "nodes": nodes,
                "edges": edges,
                "communities": communities,
                "stats": stats,
            }
        except Exception as exc:
            logger.warning("[WARN] 导出记忆图失败: %s", exc)
            return {"available": False, "reason": str(exc)}

    def sync_access_counts(self, counts: Dict[str, int]) -> int:
        """把向量库中的访问计数同步到图节点，返回实际更新的节点数。

        向量库召回会递增 access_count，但图节点此前始终停留在 0，
        导致可视化面板的「访问次数」长期失真。这里只更新已存在的节点，
        并在有变化时落盘；任何异常都降级为警告，不影响召回主链路。
        """
        if not counts or self.graph is None:
            return 0

        updated = 0
        try:
            for memory_id, raw_value in counts.items():
                node_id = str(memory_id)
                if node_id not in self.graph:
                    continue
                new_value = _coerce_int(raw_value, 0)
                attrs = self.graph.nodes[node_id]
                if not isinstance(attrs, dict):
                    continue
                if _coerce_int(_node_attr(attrs, ("access_count",), 0), 0) == new_value:
                    continue
                attrs["access_count"] = new_value
                metadata = attrs.get("metadata")
                if isinstance(metadata, dict):
                    metadata["access_count"] = new_value
                updated += 1
            if updated:
                self.save_graph()
        except Exception as exc:
            logger.warning("[WARN] 同步图节点访问计数失败: %s", exc)
        return updated


class GraphEnhancedMemoryCortex:
    """
    图增强的记忆皮层 - 将图神经网络能力集成到现有记忆系统

    继承MemoryCortex并添加图关联能力
    """

    def __init__(self, project_name: str, data_dir: str = "data"):
        """
        初始化图增强记忆皮层

        Args:
            project_name: 项目名称
            data_dir: 数据目录
        """
        from .memory_cortex import MemoryCortex

        # 初始化基础记忆皮层
        self.memory_cortex = MemoryCortex(project_name, data_dir)

        # 初始化记忆图
        self.memory_graph = MemoryGraph(project_name, data_dir)

        # 设置核心向量
        if hasattr(self.memory_cortex, '_core_vector') and self.memory_cortex._core_vector is not None:
            self.memory_graph.set_core_vector(self.memory_cortex._core_vector)

        logger.info('[OK] GraphEnhancedMemoryCortex 初始化完成')

    def store_memory(
        self,
        text: str,
        metadata: Optional[Dict[str, Any]] = None,
        timestamp: Optional[datetime] = None,
    ) -> Optional[str]:
        """
        存储记忆（同时写入向量库与记忆图）

        Args:
            text: 记忆文本
            metadata: 元数据
            timestamp: 时间戳

        Returns:
            记忆 ID（失败返回 None）
        """
        # 1. 存储到基础记忆皮层（zvec 向量库）
        memory_id = self.memory_cortex.store_memory(text, metadata, timestamp)

        if not memory_id:
            return None

        # 2. 生成向量并添加到图中
        if self.memory_cortex.embedding_model:
            # 生成向量（使用融合时间戳的文本，与向量库保持一致）
            timestamp_str = (timestamp or datetime.now()).strftime('%Y-%m-%d %H:%M:%S')
            fused_text = f"[{timestamp_str}] {text}"

            vector = self.memory_cortex.embedding_model.encode(fused_text, convert_to_numpy=True)

            # 复用底层返回的 memory_id：若此处另行生成 ID，图节点与向量库
            # 记录将无法按 ID 对齐，导致检索结果无法合并
            self.memory_graph.add_memory_node(memory_id, fused_text, vector, metadata)

        return memory_id

    def recall_by_emotion(self, query_text: str, current_emotion_vector=None,
                         top_k: int = 5, emotion_weight: float = 0.3) -> List[Dict[str, Any]]:
        """
        检索记忆（基于图增强的语义搜索）

        逻辑：
        1. 使用基础记忆皮层检索
        2. 使用图查询增强结果
        3. 合并并去重
        4. 按综合相似度排序

        Args:
            query_text: 查询文本
            current_emotion_vector: 情绪向量
            top_k: 返回数量
            emotion_weight: 情绪权重

        Returns:
            记忆列表
        """
        # 1. 基础检索
        base_results = self.memory_cortex.recall_by_emotion(
            query_text, current_emotion_vector, top_k * 2, emotion_weight
        )

        # 基础检索会递增向量库的 access_count，同步给图节点供可视化使用
        self._sync_graph_access_counts(base_results)

        # 2. 图增强检索
        graph_results = []
        if self.memory_cortex.embedding_model:
            query_vector = self.memory_cortex.embedding_model.encode(query_text, convert_to_numpy=True)
            graph_results = self.memory_graph.query_similar_memories(query_vector, top_k=top_k)

        # 3. 合并结果
        combined = {}

        # 添加基础结果
        for result in base_results:
            memory_id = result["metadata"].get("id", "")
            if memory_id:
                combined[memory_id] = {
                    "text": result["text"],
                    "similarity": result["similarity"],
                    "source": "base",
                    "metadata": result["metadata"],
                }

        # 添加图结果
        for result in graph_results:
            memory_id = result["memory_id"]
            graph_similarity = result["similarity"]

            if memory_id in combined:
                # 如果已存在，使用更高的相似度
                combined[memory_id]["similarity"] = max(
                    combined[memory_id]["similarity"],
                    graph_similarity
                )
                combined[memory_id]["source"] = "both"
            else:
                combined[memory_id] = {
                    "text": result["text"],
                    "similarity": graph_similarity,
                    "source": "graph",
                    "metadata": result["metadata"],
                }

        # 4. 排序并返回
        sorted_results = sorted(combined.values(), key=lambda x: x["similarity"], reverse=True)

        # 5. 添加图特有的信息（如邻居、轨迹）
        for result in sorted_results[:top_k]:
            memory_id = result["metadata"].get("id", "")
            if memory_id and memory_id in self.memory_graph.graph:
                # 添加邻居信息
                neighbors = list(self.memory_graph.graph.neighbors(memory_id))
                result["neighbors"] = neighbors[:5]  # 最多5个邻居

                # 添加轨迹信息（可选，因为计算成本较高）
                # result["trajectory"] = self.memory_graph.get_memory_trajectory(memory_id)

        return sorted_results[:top_k]

    def _sync_graph_access_counts(self, results: List[Dict[str, Any]]) -> None:
        """按向量库的真实计数同步图节点（回退：检索元数据计数 +1）"""
        if not results or self.memory_graph is None:
            return

        counts: Dict[str, int] = {}
        for result in results:
            if not isinstance(result, dict):
                continue
            metadata = result.get("metadata") or {}
            memory_id = metadata.get("id") if isinstance(metadata, dict) else None
            if not memory_id:
                continue
            counts[str(memory_id)] = _coerce_int(metadata.get("access_count"), 0) + 1
        if not counts:
            return

        # 底层 _increment_access_counts 可能已写入向量库；以库内真实值为准
        store = getattr(self.memory_cortex, "store", None)
        if store is not None:
            try:
                fetched = store.fetch(list(counts)) or {}
                for memory_id in counts:
                    record = fetched.get(memory_id)
                    if record is not None:
                        fields = getattr(record, "fields", None) or {}
                        counts[memory_id] = _coerce_int(fields.get("access_count"), 0)
            except Exception as exc:
                logger.debug("[WARN] 读取向量库访问计数失败，使用推算值: %s", exc)

        self.memory_graph.sync_access_counts(counts)

    def get_memory_trajectory(self, memory_id: str) -> List[Dict[str, Any]]:
        """获取记忆演化轨迹"""
        return self.memory_graph.get_memory_trajectory(memory_id)

    def export_graph(self, limit: int = 300) -> Dict[str, Any]:
        """导出图可视化数据（代理内部 MemoryGraph）。"""
        return self.memory_graph.export_graph(limit)

    def find_communities(self) -> List[Dict[str, Any]]:
        """发现记忆社区"""
        return self.memory_graph.find_communities()

    def get_statistics(self) -> Dict[str, Any]:
        """获取统计信息"""
        stats = {
            "vector_store": self.memory_cortex.get_index_info() if hasattr(self.memory_cortex, 'get_index_info') else {},
            "graph": self.memory_graph.get_statistics(),
        }
        return stats

    def get_recent_memories(
        self,
        limit: int = 100,
        memory_type: str = "raw",
        include_vector: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        获取最近的记忆（委托给底层 MemoryCortex）

        Args:
            limit: 数量限制
            memory_type: 记忆类型
            include_vector: 是否携带向量（聚类等算法需要）

        Returns:
            记忆列表
        """
        if hasattr(self.memory_cortex, 'get_recent_memories'):
            return self.memory_cortex.get_recent_memories(
                limit, memory_type, include_vector=include_vector
            )
        return []

    def delete_memories(self, ids: List[str]) -> bool:
        """
        删除记忆（委托给底层 MemoryCortex）

        Args:
            ids: 要删除的记忆 ID 列表

        Returns:
            是否成功
        """
        if hasattr(self.memory_cortex, 'delete_memories'):
            return self.memory_cortex.delete_memories(ids)
        return False

    def find_max_similarity(self, text: str) -> float:
        """查询与给定文本最相似的已有记忆相似度（透传给底层 MemoryCortex）

        用于惊奇门控（SurprisalGate）判断新信息的信息量。
        """
        if hasattr(self.memory_cortex, 'find_max_similarity'):
            return self.memory_cortex.find_max_similarity(text)
        return 0.0

    def get_stats(self) -> Dict[str, Any]:
        """获取存储统计（透传给底层 MemoryCortex）"""
        if hasattr(self.memory_cortex, 'get_stats'):
            return self.memory_cortex.get_stats()
        return {}

    def get_index_info(self) -> Dict[str, Any]:
        """获取存储索引信息（透传给底层 MemoryCortex）"""
        if hasattr(self.memory_cortex, 'get_index_info'):
            return self.memory_cortex.get_index_info()
        return {}

    def save(self):
        """保存所有数据"""
        self.memory_graph.save_graph()


class SimpleGNN:
    """
    简化的图神经网络（用于节点表示学习）

    注意：这是一个轻量级实现，用于演示GNN在记忆系统中的应用。
    生产环境可以考虑使用更强大的GNN库（如PyTorch Geometric, DGL）。
    """

    def __init__(self, embedding_dim: int = 384, hidden_dim: int = 128):
        self.embedding_dim = embedding_dim
        self.hidden_dim = hidden_dim
        self.is_initialized = False

        # 检查依赖
        try:
            import torch
            self.torch = torch
            self.is_initialized = True
            logger.info('[OK] SimpleGNN: PyTorch 可用')
        except ImportError:
            logger.warning('[WARN] SimpleGNN: PyTorch 不可用，使用纯NumPy实现')
            self.torch = None

    def aggregate_neighbors(self, node_vector: np.ndarray, neighbor_vectors: List[np.ndarray],
                           edge_weights: List[float]) -> np.ndarray:
        """
        聚合邻居信息（消息传递的第一步）

        Args:
            node_vector: 当前节点向量
            neighbor_vectors: 邻居节点向量列表
            edge_weights: 边权重列表

        Returns:
            聚合后的邻居表示
        """
        if not NUMPY_AVAILABLE or np is None:
            return node_vector

        if not neighbor_vectors:
            return node_vector

        # 加权平均聚合
        weighted_sum = np.zeros_like(node_vector, dtype=np.float32)
        total_weight = 0.0

        for neighbor_vec, weight in zip(neighbor_vectors, edge_weights, strict=False):
            if len(neighbor_vec) != len(node_vector):
                continue
            weighted_sum += neighbor_vec * weight
            total_weight += weight

        if total_weight > 0:
            return weighted_sum / total_weight
        else:
            return node_vector

    def update_node(self, node_vector: np.ndarray, aggregated_neighbor: np.ndarray) -> np.ndarray:
        """
        更新节点表示（消息传递的第二步）

        Args:
            node_vector: 原始节点向量
            aggregated_neighbor: 聚合的邻居信息

        Returns:
            更新后的节点向量
        """
        if not NUMPY_AVAILABLE or np is None:
            return node_vector

        # 简单的更新：加权融合
        # alpha 控制邻居信息的影响程度
        alpha = 0.3

        updated = (1 - alpha) * node_vector + alpha * aggregated_neighbor

        # 归一化
        norm = np.linalg.norm(updated)
        if norm > 0:
            updated = updated / norm * np.linalg.norm(node_vector)

        return updated

    def learn_node_representation(self, graph: nx.Graph, node_id: str,
                                 num_iterations: int = 3) -> np.ndarray:
        """
        学习节点的GNN表示

        Args:
            graph: NetworkX图
            node_id: 节点ID
            num_iterations: 消息传递迭代次数

        Returns:
            学习后的节点表示
        """
        if not NETWORKX_AVAILABLE or not graph:
            return None

        if node_id not in graph:
            return None

        # 获取初始节点向量
        node_data = graph.nodes[node_id]
        node_vector = np.array(node_data.get("vector", []), dtype=np.float32)

        if len(node_vector) == 0:
            return None

        # 消息传递迭代
        for _iteration in range(num_iterations):
            # 获取邻居
            neighbors = list(graph.neighbors(node_id))

            if not neighbors:
                break

            # 收集邻居向量和边权重
            neighbor_vectors = []
            edge_weights = []

            for neighbor_id in neighbors:
                neighbor_data = graph.nodes[neighbor_id]
                neighbor_vector = np.array(neighbor_data.get("vector", []), dtype=np.float32)

                if len(neighbor_vector) == 0:
                    continue

                # 获取边权重
                edge_weight = graph[node_id][neighbor_id].get("weight", 0.5)

                neighbor_vectors.append(neighbor_vector)
                edge_weights.append(edge_weight)

            # 聚合邻居信息
            aggregated = self.aggregate_neighbors(node_vector, neighbor_vectors, edge_weights)

            # 更新节点表示
            node_vector = self.update_node(node_vector, aggregated)

        return node_vector

    def enhance_memory_retrieval(self, graph: nx.Graph, query_vector: np.ndarray,
                                top_k: int = 5) -> List[Dict[str, Any]]:
        """
        使用GNN增强记忆检索

        Args:
            graph: NetworkX图
            query_vector: 查询向量
            top_k: 返回数量

        Returns:
            增强后的检索结果
        """
        if not NETWORKX_AVAILABLE or not graph:
            return []

        results = []

        for node_id, node_data in graph.nodes(data=True):
            # 获取原始向量
            original_vector = np.array(node_data.get("vector", []), dtype=np.float32)

            if len(original_vector) == 0:
                continue

            # 计算原始相似度
            original_similarity = self._cosine_similarity(query_vector, original_vector)

            # 获取GNN增强的表示
            gnn_vector = self.learn_node_representation(graph, node_id, num_iterations=2)

            if gnn_vector is None:
                gnn_similarity = original_similarity
            else:
                # 计算GNN增强后的相似度
                gnn_similarity = self._cosine_similarity(query_vector, gnn_vector)

            # 综合相似度（GNN增强权重 0.6）
            enhanced_similarity = 0.4 * original_similarity + 0.6 * gnn_similarity

            results.append({
                "memory_id": node_id,
                "text": node_data.get("text", ""),
                "similarity": enhanced_similarity,
                "original_similarity": original_similarity,
                "gnn_similarity": gnn_similarity,
                "metadata": node_data.get("metadata", {}),
            })

        # 排序并返回
        results.sort(key=lambda x: x["similarity"], reverse=True)
        return results[:top_k]

    def _cosine_similarity(self, vec1: np.ndarray, vec2: np.ndarray) -> float:
        """计算余弦相似度"""
        if len(vec1) == 0 or len(vec2) == 0:
            return 0.0

        norm1 = np.linalg.norm(vec1)
        norm2 = np.linalg.norm(vec2)

        if norm1 == 0 or norm2 == 0:
            return 0.0

        vec1_norm = vec1 / norm1
        vec2_norm = vec2 / norm2

        similarity = np.dot(vec1_norm, vec2_norm)
        return float((similarity + 1.0) / 2.0)


# 导出接口
__all__ = ["MemoryGraph", "GraphEnhancedMemoryCortex", "SimpleGNN"]
