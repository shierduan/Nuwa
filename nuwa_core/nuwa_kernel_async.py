"""
女娲内核模块 - 统一异步架构 (Nuwa Kernel - Unified Async Architecture)

功能：统一异步架构的女娲内核，消除同步/异步客户端混用问题。

核心改进：
1. 统一使用 AsyncOpenAI 客户端
2. 实现多级缓存系统
3. 提供同步兼容层
4. 简化错误处理逻辑
"""

import asyncio
import base64
import hashlib
import inspect
import json
import math
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

# 检查依赖
try:
    import numpy as np
    NUMPY_AVAILABLE = True
except ImportError:
    np = None
    NUMPY_AVAILABLE = False

try:
    from openai import AsyncOpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    AsyncOpenAI = None
    OPENAI_AVAILABLE = False

# 导入Nuwa核心模块
# 导入新的缓存和兼容层
import contextlib

from .cache_manager import get_cache_manager
from .drive_system import BioRhythm
from .logging_config import get_logger
from .memory_consolidation import ConsolidationConfig, MemoryConsolidator
from .memory_dreamer import MemoryDreamer
from .memory_graph import GraphEnhancedMemoryCortex
from .memory_optimizer import StateHistoryManager
from .nuwa_state import NuwaState
from .personality import IDENTITY_PRIORITY_PROMPT, Personality
from .riemannian_semantic_field import (
    StateVector,
    calculate_gradient,
    calculate_potential_energy,
    vectorize_state,
)
from .self_evolution_state import SelfEvolutionState

# 技能管理器在 process_input 中按需导入并由内核自持实例，
# 不再依赖 skill_manager 的模块级便捷函数（它们走全局单例）。

# 导入技能系统
from .skills.workspace import (
    build_workspace_skills_prompt,
    load_workspace_skill_entries,
)
from .sync_compat import AsyncLLMClient
from .model_hub import ModelHub, ModelSpec
from .vector_store import MEMORY_TYPE_RAW

logger = get_logger(__name__)

# 配置热更新分类：
# - 模型相关配置可重建客户端 / ModelHub，无需重启进程；
# - 目录、端口、外部渠道连接需要重建内核或监听，必须重启。
MODEL_HOT_CONFIG_KEYS = (
    "llm_base_url", "llm_api_key", "llm_model_name", "llm_temperature",
    "llm_max_tokens", "model_providers", "models", "model_decision_model",
    "model_auto_discover",
)
RESTART_CONFIG_KEYS = (
    "project_name", "data_dir", "model_dir",
    "server", "mcp", "channels", "metrics_port",
)


# 跨平台文件锁定实现
class FileLock:
    """跨平台文件锁定类，用于确保只有一个进程运行"""
    def __init__(self, lock_file):
        self.lock_file = lock_file
        self.lock = None

    def acquire(self):
        """获取锁"""
        try:
            # 尝试创建并锁定文件
            self.lock = open(self.lock_file, 'w')  # noqa: SIM115  # 需保持文件句柄打开以持有锁
            # 尝试获取独占锁
            if os.name == 'nt':  # Windows
                import msvcrt
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:  # Unix/Linux
                import fcntl
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except Exception:
            # 锁已被其他进程占用
            if self.lock:
                self.lock.close()
            self.lock = None
            return False

    def release(self):
        """释放锁"""
        if self.lock:
            try:
                if os.name == 'nt':  # Windows
                    import msvcrt
                    msvcrt.locking(self.lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:  # Unix/Linux
                    import fcntl
                    fcntl.flock(self.lock, fcntl.LOCK_UN)
                self.lock.close()
            except:
                pass
            self.lock = None

    def is_locked(self):
        """检查是否已锁定"""
        return self.lock is not None


class NuwaKernelAsync:
    """
    女娲内核类 - 统一异步架构

    系统的主入口，管理：
    - 状态管理 (NuwaState)
    - 生物节律 (BioRhythm)
    - 记忆皮层 (MemoryCortex)
    - LLM 交互 (统一异步)
    - 缓存管理 (CacheManager)

    单例模式实现，确保整个应用程序中只有一个实例
    同时使用文件锁确保只有一个进程可以运行
    """

    _instance = None
    _file_lock = None
    _lock_file = os.path.join(os.path.dirname(__file__), '..', 'nuwa.lock')

    def __new__(cls, *args, **kwargs):
        """
        单例模式实现
        """
        if cls._instance is None:
            # 尝试获取文件锁
            cls._file_lock = FileLock(cls._lock_file)
            if not cls._file_lock.acquire():
                logger.error("女娲已经在运行中，不允许同时启动多个实例")
                logger.error("请先停止当前运行的实例后再启动")
                import sys
                sys.exit(1)
            cls._instance = super(NuwaKernelAsync, cls).__new__(cls)
            # 注册退出处理函数
            import atexit
            atexit.register(cls._cleanup)
        return cls._instance

    @classmethod
    def _cleanup(cls):
        """
        清理函数，确保文件锁被释放
        """
        if cls._file_lock:
            cls._file_lock.release()
            logger.debug("文件锁已释放")

    @staticmethod
    def _coerce_float(value: Any, default: float,
                      low: Optional[float] = None,
                      high: Optional[float] = None) -> float:
        """配置数值容错：非法值回退默认值"""
        try:
            number = float(value)
        except (TypeError, ValueError):
            return float(default)
        if low is not None:
            number = max(low, number)
        if high is not None:
            number = min(high, number)
        return number

    @staticmethod
    def _coerce_int(value: Any, default: int,
                    low: Optional[int] = None) -> int:
        """配置整数容错：非法值回退默认值"""
        try:
            number = int(value)
        except (TypeError, ValueError):
            return int(default)
        if low is not None:
            number = max(low, number)
        return number

    def __init__(
        self,
        project_name: str = "nuwa",
        data_dir: str = "data",
        base_url: str = "http://127.0.0.1:1234/v1",
        api_key: str = "lm-studio",
        model_name: str = "local-model",
        on_message_callback: Optional[Callable[[str], None]] = None,
        enable_cache: bool = True,  # 是否启用缓存
        cache_ttl: int = 300,       # 缓存TTL（秒）
        enable_live2d: bool = False,  # 是否启用Live2D（默认改为False，暂时停用）
        max_tokens: int = 512,       # 最大token数
        config: Optional[Dict[str, Any]] = None,  # 多模型注册（model_providers/models）
    ):
        """
        初始化女娲内核（统一异步架构）

        Args:
            project_name: 项目名称
            data_dir: 数据目录
            base_url: LM Studio 的 base_url
            api_key: API Key
            model_name: 模型名称
            on_message_callback: 主动消息回调函数
            enable_cache: 是否启用缓存
            cache_ttl: 缓存TTL（秒）
            tts_model: TTS模型名称 (默认: facebook/mms-tts-chinese)
            enable_live2d: 是否启用Live2D显示
        """
        # 防止重复初始化
        if hasattr(self, 'initialized') and self.initialized:
            logger.debug("NuwaKernelAsync 实例已存在，使用现有实例")
            return

        self.project_name = project_name
        self.data_dir = data_dir
        self.base_url = base_url
        self.api_key = api_key
        self.model_name = model_name
        self._last_model_id = ""  # 最近一次实际调用的模型（auto 决策结果）
        self.on_message_callback = on_message_callback
        self.max_tokens = max_tokens
        self.temperature = self._coerce_float(
            (config or {}).get("llm_temperature", 0.7), 0.7, 0.0, 2.0)

        logger.info("=" * 60)
        logger.info("启动 NuwaKernel (统一异步架构)")
        logger.info("=" * 60)

        # 1. 状态管理
        self.state_file_path = os.path.join(data_dir, project_name, "state.json")
        self.state = self._load_state()

        # 2. 生物节律系统
        self.drive_system = BioRhythm(self.state)
        # 本轮开始时刻：生理 tick 的 dt 基准（覆盖轮间隔 + 本轮耗时）
        self._turn_started_at = time.time()

        # 3. 记忆皮层（图增强版本）
        self.memory_cortex = GraphEnhancedMemoryCortex(project_name=project_name, data_dir=data_dir)

        # 4. 缓存管理器
        self.enable_cache = enable_cache
        if enable_cache:
            self.cache_manager = get_cache_manager()
            logger.info("缓存系统已启用 (TTL=%ss)", cache_ttl)
        else:
            self.cache_manager = None
            logger.warning("缓存系统已禁用")

        # 5. 统一异步LLM客户端
        # 配置有多模型（model_providers）时启用聚合客户端，否则走旧的单模型路径。
        self._config = config or {}
        self._stale_llm_clients: List[Any] = []
        self._pending_model_refresh = False
        self.model_hub: Optional[ModelHub] = None
        if (config or {}).get("model_providers"):
            self.model_hub = ModelHub(config, base_url, api_key, model_name)
        self.llm_client = AsyncLLMClient(base_url, api_key, model_name)
        # 对话可用性只取决于是否注册了模型端点；llm_client 留给记忆梦境等
        # 遗留组件，不再承担对话（避免把 llm_model_name=auto 当真实模型名）。
        self._llm_available = bool(self.model_hub and self.model_hub.is_available())

        if self._llm_available:
            logger.info("异步LLM客户端已初始化%s",
                        "（多模型聚合模式）" if self.model_hub else "")
        else:
            logger.warning("LLM客户端初始化失败，部分功能将受限")

        # 6. 同步兼容层（用于MemoryDreamer等遗留组件）
        self.sync_client = self.llm_client.get_sync_wrapper() if self._llm_available else None
        if self.sync_client:
            logger.debug("同步兼容层已准备就绪")
        else:
            logger.debug("同步兼容层不可用")

        # 7. 记忆梦境系统（使用同步兼容层）
        self.memory_dreamer: Optional[MemoryDreamer] = None
        self.consolidator: Optional[MemoryConsolidator] = None
        if self.sync_client:
            self.memory_dreamer = MemoryDreamer(
                self.memory_cortex,
                self.sync_client,
                self.model_name,
                state=self.state,
            )
            logger.info("MemoryDreamer 已初始化")

            # 7b. 记忆巩固层（惊奇门控 / 再巩固 / 分层巩固 / 情绪性衰减）
            # 梦境模块的强化层：负责"什么该记"与"记忆如何代谢"
            self.consolidator = MemoryConsolidator(
                memory_cortex=self.memory_cortex,
                llm_client=self.sync_client,
                model_name=self.model_name,
                state_ref=self.state,
                config=ConsolidationConfig(),
            )
            logger.info("MemoryConsolidator 已初始化（惊奇门控 / 分层巩固已启用）")

        # 8. 人格和进化系统
        self.personality = Personality(data_dir=data_dir, project_name=project_name)
        self.evolution_state = SelfEvolutionState(data_dir=data_dir, project_name=project_name)
        logger.info("人格与进化系统已初始化")

        # 9. 核心向量（语义场论）
        # 实验性算法开关：可由 config.yaml 的 enable_semantic_field 关闭。
        self._semantic_field_enabled = self._read_semantic_field_switch()
        self._core_vector = None
        if self._semantic_field_enabled:
            self._init_core_vector()
        else:
            logger.info("黎曼语义场已通过配置关闭（enable_semantic_field=false）")

        # 10. 状态历史管理（内存优化）
        self.state_history_manager = StateHistoryManager(max_history=50)
        self._last_semantic_analysis: Dict[str, Any] = {}

        # 11. 心跳循环控制
        self._heartbeat_enabled, self._intent_interval = self._read_heartbeat_config()
        self._heartbeat_running = False
        self._heartbeat_task = None
        self._last_heartbeat_time = time.time()
        # 意图提案间隔由 config.yaml 的 intent_interval 控制；首次心跳即可提案
        self._last_intent_time = 0.0

        # 12. 主动对话控制
        self._last_active_dialogue_time = 0.0
        self._active_dialogue_cooldown = 30.0

        # 13. 梦境调度
        self._dream_interval = 900.0  # 15分钟
        self._last_dream_time = time.time()
        self._dream_running = False
        self._dream_task: Optional[asyncio.Task] = None
        # 单阶段超时（秒）：防止 LLM 无响应导致做梦永久挂起
        self._dream_timeout = 120.0

        # 14. 状态保存控制
        self._last_save_time = time.time()
        self._save_interval = 30.0

        # 16. Live2D显示系统
        self.enable_live2d = enable_live2d

        if enable_live2d:
            logger.info("Live2D系统已启用")
        else:
            logger.debug("Live2D系统已禁用")

        # 16. 当前思维（调试用）
        self.current_thought = ""

        # 17. 技能系统
        self.skills_enabled = True  # 启用技能系统
        self.skills_dir = os.path.join(data_dir, project_name, "skills")
        os.makedirs(self.skills_dir, exist_ok=True)
        # 技能管理器实例（懒创建，见 process_input）。
        # 不再使用模块级 get_skill_manager() 全局单例，避免配置的 skills_dir 失效
        # 以及多内核实例互相覆盖。
        self._skill_manager = None
        # 技能执行审计（追加式 JSONL）
        from .audit import get_audit_log
        self._audit = get_audit_log(data_dir, project_name)
        # 资产注册表与能力网关：所有动作的唯一入口（见 capability_gateway.py）
        from .assets import get_asset_registry
        from .capability_gateway import CapabilityGateway
        self._assets = get_asset_registry(data_dir, project_name)
        self._gateway = CapabilityGateway(self._assets)
        # 把注册的模型登记为资产：owner=agent 自主调用，owner=user 需明确授权。
        # 消费者可通过 /api/assets 查看并授权；每次调用经网关裁决（见 _call_llm_with_cache）。
        if self.model_hub:
            self._register_model_assets()
        # 意图引擎：状态 → 想做什么。只产出提案并提交网关裁决，从不执行。
        from .intent import IntentEngine
        from .approval import ApprovalQueue
        self._intents = IntentEngine(self._gateway, audit=self._audit)
        # L3 动作人工审批：WebUI 与 CLI 共用同一队列；只有人工批准后才会执行
        self._approvals = ApprovalQueue()
        logger.info("技能系统已初始化，技能目录: %s", self.skills_dir)

        # 18. AgentSkills 初始化
        self.agent_skills = []
        self._mcp_clients = []
        self._init_agent_skills()
        logger.info("AgentSkills 已初始化，加载了 %d 个技能", len(self.agent_skills))

        # 初始化时自动搜索并安装 Find Skills 技能
        try:
            asyncio.create_task(self._initialize_skills())
        except RuntimeError:
            # 如果没有运行中的事件循环，跳过技能初始化
            logger.info("没有运行中的事件循环，跳过技能初始化")

        logger.info("NuwaKernel 初始化完成")
        logger.info("=" * 60)

    # ==================== 意图生成 ====================

    def generate_intents(self, trigger_source: str = "proactive") -> List[Dict[str, Any]]:
        """从当前状态生成意图并提交网关裁决

        这里**不执行**任何意图：裁决结果仅供管理面板与后续流程使用。
        """
        return [intent.to_dict()
                for intent in self._intents.propose(self.state, trigger_source=trigger_source)]

    def recent_intents(self, limit: int = 50,
                       status: Optional[str] = None) -> List[Dict[str, Any]]:
        """最近的意图提案（最新在前）"""
        return self._intents.recent(limit=limit, status=status)

    # ==================== L3 人工审批 ====================

    def pending_approvals(self, limit: int = 50,
                          status: str = "pending") -> List[Dict[str, Any]]:
        """审批队列（WebUI 与 CLI 共用）；默认只列待确认项"""
        return self._approvals.list(status=status, limit=limit)

    async def _queue_intent_approvals(self, proposals: List[Any]) -> int:
        """把 needs_confirmation 的 L3 意图放入审批队列（不执行）"""
        count = 0
        for intent in proposals:
            if getattr(intent, "status", "") != "needs_confirmation":
                continue
            approval = self._approvals.propose(intent)
            if approval is not None:
                count += 1
                logger.info("🛂 L3 意图进入人工审批队列: %s -> %s",
                            getattr(intent, "id", ""), approval.id)
        return count

    async def _execute_proactive_message(self, approval: Any) -> tuple:
        """执行已批准的主动消息（唯一允许调用 on_message_callback 的入口）"""
        callback = getattr(self, "on_message_callback", None)
        if callback is None:
            return False, "未配置主动消息回调（CLI 入口才会注入）"
        try:
            result = callback(approval.preview)
            if inspect.isawaitable(result):
                result = await result
            return True, str(result or "已发送")[:200]
        except Exception as e:  # noqa: BLE001 - 发送失败必须回填审批状态
            return False, str(e)[:200]

    async def decide_approval(self, approval_id: str, approved: bool,
                              decided_by: str = "user", note: str = "") -> Optional[Dict[str, Any]]:
        """人工批准/拒绝一条 L3 动作。批准后才会调用主动消息通道。"""
        approval = self._approvals.decide(approval_id, approved, decided_by, note)
        if approval is None:
            return None
        if not approved:
            self._audit.record("user", "approval", approval.preview, "blocked",
                               f"拒绝 {approval.id}: {note}")
            return approval.to_dict()

        success, detail = await self._execute_proactive_message(approval)
        self._approvals.mark_executed(approval.id, success, detail)
        self._audit.record(
            "user", "approval", approval.preview,
            "success" if success else "failed",
            f"{approval.id} -> {approval.target}: {detail}",
        )
        return {**approval.to_dict(), "executed": success, "execution_detail": detail}

    def _init_agent_skills(self):
        """初始化统一技能注册表（Agent Skills / dsh 技能包 / Python AgentSkill 三源合并）

        注册表提供「渐进式披露」能力：
        - catalog_for_prompt(): 仅注入 name+description 摘要目录（每轮 token 开销可控）
        - load_body(name): 模型显式请求时才加载技能正文
        详见 nuwa_core/skills/skill_registry.py
        """
        try:
            from .skills.skill_registry import SkillRegistry

            # 扫描: 运行时技能目录 + 仓库技能包 + ~/.dsh/skills（若存在）
            self.skill_registry = SkillRegistry(
                skills_dirs=[self.skills_dir, "skills"]
            )
            # Python AgentSkill 执行器同步挂到旧接口，保持 self.agent_skills 语义
            for skill in self.skill_registry._skills.values():
                if skill.executor is not None:
                    self.agent_skills.append(skill.executor)
            logger.info("SkillRegistry: %d 个技能已注册 (冲突 %d)",
                        self.skill_registry.count(), len(self.skill_registry.get_conflicts()))
            # MCP Client：把外部 Server 的 tools 注册为统一技能（共用网关裁决）
            try:
                from .config_manager import get_config
                from .mcp.client import register_mcp_tools
                mcp_cfg = get_config().get("mcp") or {}
                self._mcp_clients = register_mcp_tools(
                    self.skill_registry, mcp_cfg.get("servers") or []
                )
            except Exception as e:  # noqa: BLE001 - MCP 失败不应阻断内核
                self._mcp_clients = []
                logger.warning("MCP Client 接入失败: %s", e)
        except Exception as e:
            self.skill_registry = None
            logger.exception("SkillRegistry 初始化失败，技能目录注入不可用: %s", e)

    def start_heartbeat(self):
        """启动心跳循环（幂等）

        心跳负责两件事：
        1. 每秒推进生理节律（神经递质代谢 / 社交饥渴增长 / 情绪回归）；
        2. 每 ``intent_interval`` 秒从当前状态生成意图提案并提交网关裁决。

        **心跳不执行任何意图**：不触发技能、不发消息、不调用回调。
        主动发消息属 L3，必须经用户授权与人工确认，属于批次 7 的范畴。
        """
        if not self._heartbeat_enabled:
            logger.info("心跳已通过 config.yaml 的 enable_heartbeat=false 关闭")
            return
        if self._heartbeat_task is not None and not self._heartbeat_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.warning("没有运行中的事件循环，无法启动心跳")
            return
        self._heartbeat_running = True
        self._last_heartbeat_time = time.time()
        self._heartbeat_task = loop.create_task(self._heartbeat_loop())
        logger.info("💓 心跳循环已启动（意图间隔 %ss）", self._intent_interval)

    def stop_heartbeat(self):
        """停止心跳循环并保存当前状态"""
        self._heartbeat_running = False
        task = self._heartbeat_task
        self._heartbeat_task = None
        if task is not None and not task.done():
            task.cancel()
        try:
            self.save_state()
        except Exception as e:  # noqa: BLE001 - 停服时保存失败不应阻断退出
            logger.warning("心跳停止时保存状态失败: %s", e)
        for client in getattr(self, "_mcp_clients", []) or []:
            try:
                client.close()
            except Exception as e:  # noqa: BLE001
                logger.warning("关闭 MCP Client 失败: %s", e)
        self._mcp_clients = []
        logger.info("💓 心跳循环已停止")

    async def _heartbeat_loop(self):
        """心跳主循环：生理 tick + 意图提案（只提案，不执行）"""
        self._heartbeat_running = True
        logger.info("💓 心跳循环运行中")
        try:
            while self._heartbeat_running:
                now = time.time()
                dt = now - self._last_heartbeat_time
                self._last_heartbeat_time = now
                # 休眠/断点恢复后不要一次性补算过长时间；离线衰减在加载时已处理
                dt = max(0.0, min(dt, 60.0))

                if self.drive_system is not None and dt > 0:
                    try:
                        self.drive_system.update(dt)
                    except Exception as e:
                        logger.warning("心跳生理 tick 失败: %s", e)

                if now - self._last_intent_time >= self._intent_interval:
                    self._last_intent_time = now
                    try:
                        proposals = self._intents.propose(
                            self.state, trigger_source="proactive"
                        )
                        for intent in proposals:
                            logger.info("💭 心跳意图提案: %s (%s)",
                                        intent.type, intent.status)
                        # L3 只入队等待人工确认，绝不在这里执行
                        await self._queue_intent_approvals(proposals)
                    except Exception as e:
                        logger.warning("心跳意图生成失败: %s", e)

                if now - self._last_save_time >= self._save_interval:
                    self._last_save_time = now
                    try:
                        self.save_state()
                    except Exception as e:
                        logger.warning("心跳保存状态失败: %s", e)

                await asyncio.sleep(1.0)
        except asyncio.CancelledError:
            pass
        finally:
            self._heartbeat_running = False

    # ==================== 梦境调度 ====================

    async def start_dream_scheduler(self):
        """启动梦境调度循环

        这是"数字生命"的时间节律：女娲不会一直醒着对话，
        在空闲时段会进入"做梦"状态——整理记忆、巩固人格、提炼洞察。

        此前该调度器只有变量声明而无任何调用（死代码），
        2026-10 补齐：绑定到 start()/shutdown() 生命周期。
        """
        if self._dream_task is not None and not self._dream_task.done():
            return

        # 把宿主事件循环绑定给同步兼容层：
        # 做梦流程在工作线程中执行同步 LLM 调用，
        # 而 AsyncOpenAI 的连接池只在创建它的事件循环上可用，
        # 不绑定会导致请求挂起。
        if self.sync_client and hasattr(self.sync_client, "set_loop"):
            self.sync_client.set_loop(asyncio.get_running_loop())

        self._dream_task = asyncio.create_task(self._dream_loop())
        logger.info("梦境调度器已启动（间隔 %ss）", self._dream_interval)

    async def stop_dream_scheduler(self):
        """停止梦境调度循环"""
        task = self._dream_task
        self._dream_task = None
        if task is None or task.done():
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        logger.info("梦境调度器已停止")

    async def _dream_loop(self):
        """梦境循环主体"""
        while True:
            try:
                await asyncio.sleep(self._dream_interval)
                if self._dream_running:
                    continue
                await self.run_dream()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.exception("梦境循环异常: %s", e)
                await asyncio.sleep(60)

    async def run_dream(self) -> Dict[str, Any]:
        """执行一次完整的"做梦"流程

        三段式（对应记忆巩固层的三层设计）：
        1. 巩固层循环：情绪性衰减 → 遗忘 → L1 摘要 → L2 洞察
        2. 梦境整理：语义垃圾回收 + 聚类压缩（既有 MemoryDreamer 能力）
        3. 人格演化：时间加权人格演化（TWPE）

        全部为同步阻塞操作，放入线程执行以免阻塞事件循环。
        """
        if self._dream_running:
            return {"skipped": "已有梦境任务在运行"}
        if not self.memory_dreamer and not self.consolidator:
            return {"skipped": "梦境系统未初始化"}

        self._dream_running = True
        self._last_dream_time = time.time()
        report: Dict[str, Any] = {}
        try:
            logger.info("🌙 开始做梦...")

            # 1. 记忆巩固层（在线程中执行）
            if self.consolidator:
                report["consolidation"] = await asyncio.wait_for(
                    asyncio.to_thread(self.consolidator.consolidate_cycle),
                    timeout=self._dream_timeout,
                )

            # 2. 梦境整理（聚类压缩 / 语义 GC）
            if self.memory_dreamer:
                report["dream"] = await asyncio.wait_for(
                    asyncio.to_thread(self._dream_cycle_sync),
                    timeout=self._dream_timeout,
                )

            # 3. 人格演化
            if self.memory_dreamer:
                report["persona"] = await asyncio.wait_for(
                    asyncio.to_thread(self.memory_dreamer.evolve_character),
                    timeout=self._dream_timeout,
                )

            # 4. 保存状态（人格演化写入了 state）
            self.save_state()
            logger.info("🌙 做梦结束")
        except asyncio.TimeoutError:
            logger.warning("做梦流程超时（>%ss），已跳过本轮", self._dream_timeout)
            report["error"] = "timeout"
        except Exception as e:
            logger.exception("做梦流程失败: %s", e)
            import traceback
            traceback.print_exc()
            report["error"] = str(e)
        finally:
            self._dream_running = False
        return report

    async def run_memory_dream(self) -> bool:
        """手动触发一次做梦（供 /dream 指令与外部调度调用）

        与 run_dream() 的区别：返回布尔值以兼容既有调用方（server_async.py）。
        """
        report = await self.run_dream()
        return "error" not in report

    def _dream_cycle_sync(self) -> Dict[str, Any]:
        """同步执行梦境整理（供线程调用）"""
        if not self.memory_dreamer:
            return {}
        before = self.memory_cortex.get_stats().get("count", 0)
        self.memory_dreamer.start_dreaming()
        after = self.memory_cortex.get_stats().get("count", 0)
        return {"before": before, "after": after}


    def _is_sentence_end(self, text: str) -> bool:
        """检测文本是否以句子结束符结尾"""
        if not text:
            return False
        sentence_enders = ['。', '！', '？', '.', '!', '?', '\n']
        return any(text.strip().endswith(e) for e in sentence_enders)

    def _extract_complete_sentences(self, text: str, buffer: str) -> List[str]:
        """从文本中提取完整的句子"""
        if not text:
            return []

        # 合并缓冲区和新文本
        combined = buffer + text
        sentences = []

        # 查找句子结束符
        sentence_enders = ['。', '！', '？', '.', '!', '?', '\n']

        last_pos = 0
        for i, char in enumerate(combined):
            if char in sentence_enders:
                # 提取完整句子（包括结束符）
                sentence = combined[last_pos:i+1].strip()
                if sentence:
                    sentences.append(sentence)
                last_pos = i + 1

        return sentences


    @staticmethod
    def _skill_skill_name(skill: Any) -> str:
        """取技能名（兼容 AgentSkill 实例与 ClawHub 字典）"""
        if skill is None:
            return "unknown"
        name = getattr(skill, "name", None)
        if name:
            return str(name)
        if isinstance(skill, dict):
            return str(skill.get("name", "unknown"))
        return "unknown"

    @staticmethod
    def _skill_description(skill: Any) -> str:
        """取技能描述（用于风险推断）"""
        desc = getattr(skill, "description", None)
        if desc:
            return str(desc)
        if isinstance(skill, dict):
            return str(skill.get("description", ""))
        return ""

    def _audit_skill(self, trigger_source: str, skill: str, query: str,
                     outcome: str, detail: str = "") -> None:
        """记录一次技能执行尝试（审计失败不阻断主流程）"""
        try:
            self._audit.record(trigger_source, skill, query, outcome, detail)
        except Exception as e:  # noqa: BLE001 - 审计异常不应影响对话
            logger.warning("记录技能审计失败: %s", e)

    def _register_model_assets(self) -> None:
        """把 ModelHub 中的模型注册为资产（幂等，不覆盖用户改过的归属）"""
        from .assets import Asset, AssetKind, RiskLevel
        for spec in self.model_hub.list_models():
            model = ModelSpec(**spec)
            asset_id = model.asset_id
            if self._assets.get_asset(asset_id) is not None:
                continue  # 已存在：用户可能调整过 owner/risk，不覆盖
            is_user = model.owner == "user"
            self._assets.register_asset(Asset(
                id=asset_id,
                name=f"模型：{model.id}",
                kind=AssetKind.USER if is_user else AssetKind.AGENT,
                # user 模型按 L3 处理：授权可读可调用，但消耗/外部调用仍需确认
                risk=RiskLevel.L3 if is_user else RiskLevel.L0,
                description=f"{model.capability}（provider={model.provider_id}）"[:200],
                operations=["read", "execute", "consume"] if is_user
                else ["read", "execute", "consume", "write", "destroy"],
            ))

    async def refresh_model_catalog(self, provider_id: str = "", force: bool = False) -> Dict[str, Any]:
        """嗅探已配置 API 端点的模型目录，并同步注册为资产（运行时生效）"""
        if not self.model_hub:
            return {"enabled": False, "providers": [], "added": 0,
                    "errors": ["未启用多模型聚合"]}
        report = await self.model_hub.refresh_discovered_models(
            provider_id=provider_id or None, only_empty=not force, force=force)
        if report.get("added") or report.get("metadata_updated"):
            self._register_model_assets()
        return report

    def _rebuild_llm_runtime(self, cfg: Dict[str, Any]) -> None:
        """按最新配置重建 LLM 客户端 / ModelHub（保存配置后立即生效）。

        不重建内核、不触碰数据目录；旧客户端延迟异步关闭，避免打断当前请求。
        """
        merged = dict(getattr(self, "_config", {}) or {})
        merged.update(cfg or {})
        self._config = merged

        base_url = str(merged.get("llm_base_url", getattr(self, "base_url", "")) or "")
        api_key = str(merged.get("llm_api_key", getattr(self, "api_key", "")) or "")
        model_name = str(merged.get("llm_model_name", getattr(self, "model_name", "")) or "")
        self.max_tokens = self._coerce_int(
            merged.get("llm_max_tokens", self.max_tokens), self.max_tokens, low=1)
        self.temperature = self._coerce_float(
            merged.get("llm_temperature", self.temperature), self.temperature, 0.0, 2.0)
        self.base_url = base_url
        self.api_key = api_key
        self.model_name = model_name

        old_hub = getattr(self, "model_hub", None)
        old_client = getattr(self, "llm_client", None)
        self._stale_llm_clients = list(getattr(self, "_stale_llm_clients", []) or [])
        if old_hub is not None:
            self._stale_llm_clients.append(old_hub)
        if old_client is not None:
            self._stale_llm_clients.append(old_client)

        self.model_hub = ModelHub(merged, base_url, api_key, model_name) if merged.get("model_providers") else None
        self.llm_client = AsyncLLMClient(base_url, api_key, model_name)
        # 对话可用性只取决于是否注册了模型端点；llm_client 留给记忆梦境等
        # 遗留组件，不再承担对话（避免把 llm_model_name=auto 当真实模型名）。
        self._llm_available = bool(self.model_hub and self.model_hub.is_available())
        self.sync_client = self.llm_client.get_sync_wrapper() if self._llm_available else None

        # 遗留记忆组件持有同步客户端引用，热更新后同步替换
        for component_name in ("memory_dreamer", "consolidator"):
            component = getattr(self, component_name, None)
            if component is None:
                continue
            try:
                component.llm_client = self.sync_client
                component.model_name = model_name
            except Exception as e:  # noqa: BLE001 -  memory 组件不能阻断配置保存
                logger.warning("更新 %s 的模型配置失败: %s", component_name, e)

        if self.model_hub:
            registry = getattr(self, "_assets", None)
            if registry is not None:
                self._register_model_assets()
            self._pending_model_refresh = True

        logger.info(
            "LLM 运行时配置已热更新: model=%s providers=%d max_tokens=%d temperature=%.2f",
            model_name or "(未配置)",
            len(self.model_hub.list_providers()) if self.model_hub else 0,
            self.max_tokens,
            self.temperature,
        )

    async def flush_runtime_config(self) -> Dict[str, Any]:
        """保存配置后的异步收尾：关闭旧客户端、按需嗅探新端点模型目录"""
        report: Dict[str, Any] = {"closed": 0, "discovered": None}

        stale = list(getattr(self, "_stale_llm_clients", []) or [])
        self._stale_llm_clients = []
        for client in stale:
            close = getattr(client, "close", None)
            if not callable(close):
                continue
            try:
                await close()
                report["closed"] += 1
            except Exception as e:  # noqa: BLE001 - 旧客户端关闭失败不影响新配置
                logger.warning("关闭旧 LLM 客户端失败: %s", e)

        if getattr(self, "_pending_model_refresh", False):
            self._pending_model_refresh = False
            try:
                report["discovered"] = await self.refresh_model_catalog(force=False)
            except Exception as e:  # noqa: BLE001 - 嗅探失败不阻断配置保存
                logger.warning("热更新后模型目录嗅探失败: %s", e)
        return report

    async def _resolve_model(self, messages: list, trigger_source: str = "user",
                             model_override: str = "") -> Optional[ModelSpec]:
        """解析本次调用的模型并过网关裁决；返回 None 表示被拦截

        ``model_override`` 是对话台单次请求选择的模型；网关裁决对所有来源一致。
        """
        if not self.model_hub:
            return None
        try:
            last_text = ""
            for msg in reversed(messages):
                if msg.get("role") == "user":
                    last_text = str(msg.get("content") or "")
                    break
            model = await self.model_hub.resolve(messages, last_text, model_override=model_override)
        except Exception as e:  # noqa: BLE001
            logger.warning("模型解析失败: %s", e)
            self._audit_skill(trigger_source, "model.resolve", "", "error", str(e)[:200])
            return None

        decision = self._gateway.check_target(
            model.asset_id, operation="execute",
            trigger_source=trigger_source,
        )
        if not decision.allowed:
            self._audit_skill(trigger_source, "model.execute", model.id,
                              "blocked", decision.reason)
            logger.warning("模型 %s 调用被网关拦截: %s", model.id, decision.reason)
            return None
        return model

    def _read_heartbeat_config(self) -> tuple:
        """读取 enable_heartbeat 与 intent_interval（默认启用 / 30 秒）

        内核由 service.py 构造时不传 config 对象，因此与语义场开关一样直读
        config/config.yaml；读取失败时保守启用，间隔取默认值。
        """
        enabled, interval = True, 30.0
        try:
            import yaml
            cfg_path = Path("config") / "config.yaml"
            if cfg_path.is_file():
                cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
                enabled = bool(cfg.get("enable_heartbeat", True))
                interval = float(cfg.get("intent_interval", 30.0) or 30.0)
        except Exception:  # noqa: BLE001 - 配置读取失败不应阻断启动
            logger.warning("读取心跳配置失败，使用默认值")
        return enabled, max(1.0, min(interval, 3600.0))

    def apply_runtime_config(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        """热更新可安全变更的配置；返回已生效项与需重启项。

        只改运行时状态，不重建内核、不改 LLM 连接、不重连外部渠道。
        需要重建的项由调用方（管理 API）明确告知用户，避免"保存了但没生效"。
        """
        applied: List[str] = []
        requires_restart: List[str] = []

        if "enable_heartbeat" in cfg:
            enabled = bool(cfg["enable_heartbeat"])
            self._heartbeat_enabled = enabled
            applied.append("enable_heartbeat")
            if not enabled and self._heartbeat_task is not None and not self._heartbeat_task.done():
                # 不用 stop_heartbeat()：那会顺带关闭 MCP Client 并保存状态
                self._heartbeat_running = False
                self._heartbeat_task.cancel()
                self._heartbeat_task = None
                logger.info("心跳已热关闭")
            elif enabled and (self._heartbeat_task is None or self._heartbeat_task.done()):
                self.start_heartbeat()

        if "intent_interval" in cfg:
            try:
                interval = float(cfg["intent_interval"])
                self._intent_interval = max(1.0, min(interval, 3600.0))
                applied.append("intent_interval")
            except (TypeError, ValueError):
                logger.warning("忽略非法的 intent_interval: %r", cfg["intent_interval"])

        intents = getattr(self, "_intents", None)
        if intents is not None:
            for key, attr in (
                ("social_hunger_threshold", "social_threshold"),
                ("curiosity_threshold", "curiosity_threshold"),
            ):
                if key in cfg:
                    try:
                        setattr(intents, attr, float(cfg[key]))
                        applied.append(key)
                    except (TypeError, ValueError):
                        logger.warning("忽略非法的 %s: %r", key, cfg[key])

        if "enable_semantic_field" in cfg:
            self._semantic_field_enabled = bool(cfg["enable_semantic_field"])
            applied.append("enable_semantic_field")

        # 模型连接 / 多模型注册无需重启：重建 ModelHub 与客户端即可生效
        model_keys = [key for key in MODEL_HOT_CONFIG_KEYS if key in cfg]
        if model_keys:
            rebuild = getattr(self, "_rebuild_llm_runtime", None)
            if callable(rebuild):
                try:
                    rebuild(cfg)
                    applied.extend(model_keys)
                except Exception as e:  # noqa: BLE001 - 写盘已成功，明确告诉用户未生效
                    logger.exception("模型配置热更新失败")
                    requires_restart.extend(model_keys)
                    self._audit_skill("config", "model.runtime_reload", "", "error", str(e)[:200])
            else:
                # 轻量替身（如单测）没有完整内核能力时，保守提示重启
                requires_restart.extend(model_keys)

        # 目录、端口、外部渠道连接确实需要重建进程
        for key in RESTART_CONFIG_KEYS:
            if key in cfg:
                requires_restart.append(key)

        return {"applied": applied, "requires_restart": requires_restart}

    def _read_semantic_field_switch(self) -> bool:
        """读取 enable_semantic_field 配置（默认启用）

        内核由 service.py 构造时不传 config 对象，因此这里直接读 config/config.yaml。
        """
        try:
            import yaml
            cfg_path = Path("config") / "config.yaml"
            if not cfg_path.is_file():
                return True
            cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
            return bool(cfg.get("enable_semantic_field", True))
        except Exception:  # noqa: BLE001 - 读取失败不应阻断启动
            return True

    def _init_core_vector(self):
        """初始化核心人格向量"""
        try:
            persona_text = (
                "女娲是一个温柔、真诚、好奇、具有自我反思能力的人工智能。"
                "她尊重用户的情感边界，重视长期关系的一致性，"
                "在对话中既保持亲近与幽默，又尽量避免戏剧化和过度表演。"
            )
            state_vec = vectorize_state(persona_text)
            if state_vec is not None and state_vec.vector is not None:
                self._core_vector = state_vec.vector
                logger.info("核心人格向量已初始化")
            else:
                logger.warning("核心人格向量初始化失败")
        except Exception as e:
            logger.exception("初始化核心人格向量失败: %s", e)
            self._core_vector = None

    def _load_state(self) -> NuwaState:
        """加载状态"""
        loaded_state = NuwaState.load_from_file(self.state_file_path)
        if loaded_state:
            logger.info("已加载状态: %s", self.state_file_path)
            offline_time = time.time() - loaded_state.last_interaction_timestamp
            if offline_time > 0:
                self._apply_offline_decay(loaded_state, offline_time)
            return loaded_state
        else:
            logger.info("创建新状态（未找到已保存的状态）")
            return NuwaState()

    def _apply_offline_decay(self, state: NuwaState, offline_time: float):
        """应用离线衰减"""
        temp_drive_system = BioRhythm(state)
        temp_drive_system.decay(offline_time)
        logger.info("应用离线衰减: %.1f 秒", offline_time)

    def save_state(self) -> bool:
        """保存状态到文件"""
        return self.state.save_to_file(self.state_file_path)

    # ==================== 缓存辅助方法 ====================

    def _get_embedding_with_cache(self, text: str) -> Optional[Any]:
        """获取Embedding（带智能缓存）"""
        if not self.enable_cache or not self.cache_manager:
            return vectorize_state(text)

        # 使用智能缓存键
        cached = self.cache_manager.get_vector_smart(text, model_name=self.model_name)
        if cached is not None:
            return cached

        # 计算并缓存
        result = vectorize_state(text)
        if result and result.vector is not None:
            self.cache_manager.set_vector_smart(text, result.vector, model_name=self.model_name)

        return result

    async def _call_llm_with_cache(self, messages: list, temperature: float = 0.7,
                                   trigger_source: str = "user",
                                   model_override: str = "", **kwargs) -> Optional[str]:
        """调用LLM（带智能缓存 + 多模型路由 + 网关裁决）"""
        if not self._llm_available:
            return None

        # 对话只走已注册模型：不再把 llm_model_name（如 auto）当真实模型名发给端点。
        # 未配置 model_providers 时明确报错，避免产生 404 这类误导性失败。
        if not self.model_hub:
            logger.error("未注册任何模型端点，拒绝对话调用（llm_model_name=%s）", self.model_name)
            self._audit_skill(trigger_source, "model.call", self.model_name,
                              "error", "未配置 model_providers，无可调用的注册模型")
            return None
        model = await self._resolve_model(messages, trigger_source, model_override=model_override)
        if model is None:
            return None
        cache_model = model.id

        # 检查缓存（使用智能键）
        if self.enable_cache and self.cache_manager:
            cached = self.cache_manager.get_response_smart(messages, temperature, cache_model)
            if cached is not None:
                short_hash = hashlib.md5(str(messages).encode()).hexdigest()[:8]
                logger.debug("使用缓存响应 (hash=%s...)", short_hash)
                return cached

        # 调用LLM（仅注册模型）
        try:
            response = await self.model_hub.chat_completions_create(
                model, messages=messages, temperature=temperature, **kwargs)
            response_text = response.choices[0].message.content.strip()

            # 存入缓存
            if self.enable_cache and self.cache_manager:
                self.cache_manager.set_response_smart(messages, response_text, temperature, cache_model)

            # 审计：模型选择 + token 估计（计费模块未接入，先留痕）
            usage = getattr(response, "usage", None)
            tokens = getattr(usage, "total_tokens", 0) if usage else 0
            self._audit_skill(trigger_source, "model.call", model.id, "success",
                              f"selected={model.id} tokens={tokens} auto={self.model_hub.auto_mode}")
            self._last_model_id = model.id
            return response_text
        except Exception as e:
            logger.exception("LLM调用失败: %s", e)
            self._audit_skill(trigger_source, "model.call", model.id, "error", str(e)[:200])
            return None

    # ==================== 核心处理方法 ====================

    async def process_input(self, user_input: str, system_instruction: Optional[str] = None,
                            allow_skills: bool = True,
                            trigger_source: str = "user",
                            model_override: str = "") -> Dict[str, Any]:
        """
        处理用户输入（统一异步版本）

        Args:
            user_input: 用户输入
            system_instruction: 系统指令
            allow_skills: 是否允许本轮触发技能执行。
                用户对话默认 True；定时任务等无人值守来源应传 False——
                技能匹配即执行且无授权确认，无人值守时不应放大执行能力。
            trigger_source: 触发来源标识（user / cron / proactive），仅用于审计。

        Returns:
            包含thought, reply, memories, audio等的字典
        """
        # 1. 基础检查
        if not self._llm_available:
            return {
                "error": "LLM客户端不可用",
                "thought": "系统错误：LLM服务未连接",
                "reply": "抱歉，我现在无法连接到语言模型服务。",
                "memories": [],
                "state_snapshot": {},
            }

        # 2. 更新状态
        self._turn_started_at = time.time()
        self.state.last_interaction_timestamp = self._turn_started_at

        # 3. 能量消耗计算
        energy_cost = 0.005 if system_instruction else 0.04
        if energy_cost > 0:
            self.drive_system.consume_energy(energy_cost)
            logger.debug("精力消耗: %s", energy_cost)

        # 4. 低能量保护
        if not system_instruction and self.state.energy <= 0.05:
            tired_reply = "十二……我真的太累了，需要休息一下。"
            self.state.system_entropy = min(1.0, self.state.system_entropy + 0.05)
            self.state.clamp_values()
            return {
                "thought": "能量过低，进入保护模式",
                "reply": tired_reply,
                "memories": [],
                "state_snapshot": {},
            }

        # 5. 记忆检索（带缓存）
        memories = await self._retrieve_memories_cached(user_input, system_instruction)

        # 6. 技能调用流程
        skill_result = None
        matched_skill = None

        try:
            # 使用内核自持的技能管理器实例。
            # 历史缺陷：此处曾调用 get_skill_manager(self.skills_dir) 却丢弃返回值，
            # 随后 find_skill/execute_skill 走模块级便捷函数 → get_skill_manager() 无参
            # 调用 → 命中全局单例（默认扫描 cwd/skills 与 cwd/data/nuwa/skills），
            # 导致配置的 skills_dir 可能完全不生效，且多个内核实例会互相覆盖单例。
            if self._skill_manager is None:
                from .skills.skill_manager import SkillManager
                # 批次 6 收敛：复用内核持有的 SkillRegistry，避免管理面板
                # 与执行链路看到两份不同的技能目录。SkillManager 仅为薄适配层。
                self._skill_manager = SkillManager(
                    [self.skills_dir, "skills"], registry=getattr(self, "skill_registry", None)
                )

            # 查找匹配的技能
            matched_skill = self._skill_manager.find_skill(user_input)

            if matched_skill and not allow_skills:
                # 无人值守来源（定时任务等）不允许触发技能：技能匹配即执行且无授权确认，
                # clawhub 技能可 subprocess.run，放大会形成不受控执行通道。
                name = self._skill_skill_name(matched_skill)
                logger.warning("来源 %s 禁止触发技能，已拦截: %s", trigger_source, name)
                self._audit_skill(trigger_source, name, user_input, "blocked", "来源不允许触发技能")
                matched_skill = None

            if matched_skill:
                name = self._skill_skill_name(matched_skill)
                logger.info("匹配到技能: %s", name)

                # 能力网关裁决：资产判定 → 风险分级 → 授权检查。
                # L3 外部副作用与未授权操作在此终止，终止原因写入审计。
                decision = self._gateway.check(
                    name,
                    description=self._skill_description(matched_skill),
                    trigger_source=trigger_source,
                )
                if not decision.allowed:
                    logger.warning("能力网关拦截技能 %s: %s", name, decision.reason)
                    self._audit_skill(trigger_source, name, user_input, "blocked", decision.reason)
                    matched_skill = None

            if matched_skill:
                name = self._skill_skill_name(matched_skill)

                # 提取当前情绪状态
                emotion_state = self.state.emotional_spectrum.copy()
                # 构建记忆上下文
                memory_context = {
                    "recent_memories": memories,
                    "user_input": user_input
                }

                # 执行技能
                skill_result = await self._skill_manager.execute_skill(matched_skill, user_input, emotion_state, memory_context)
                self._audit_skill(
                    trigger_source, name, user_input,
                    "success" if (skill_result or {}).get("success") else "failed",
                    str((skill_result or {}).get("message", ""))[:200],
                )
        except Exception as e:
            logger.exception("调用技能失败: %s", e)
            self._audit_skill(trigger_source, self._skill_skill_name(matched_skill), user_input, "error", str(e)[:200])

        # 7. 处理技能执行结果
        if skill_result and skill_result.get("success"):
            # 7.1 情绪更新
            emotion_update = skill_result.get("emotion_update", {})
            if emotion_update:
                for key, value in emotion_update.items():
                    if key in self.state.emotional_spectrum:
                        self.state.emotional_spectrum[key] = max(0.0, min(1.0,
                            self.state.emotional_spectrum[key] + value))
                self.state.clamp_values()

            # 7.2 记忆写入
            memory_update = skill_result.get("memory_update")
            if memory_update:
                self.memory_cortex.store_memory(memory_update, metadata={"importance": 0.7})

            # 7.3 自我进化奖励
            self.evolution_state.reward(1.0)  # 技能执行成功，给予奖励

            # 7.4 生成回复
            if hasattr(matched_skill, 'name'):
                # AgentSkill 类型的技能
                thought = f"执行技能 {matched_skill.name} 成功"
            else:
                # ClawHub 技能（字典类型）
                skill_name = skill_result.get('result', {}).get('skill_name', 'ClawHub 技能')
                thought = f"执行技能 {skill_name} 成功"
            reply = skill_result.get("message", "操作成功")
        else:
            # 8. 构建Prompt
            prompt = self._build_prompt(user_input, memories, system_instruction)

            # 9. 调用LLM（带缓存）
            response_text = await self._call_llm_with_cache(
                prompt,
                temperature=self.temperature,
                trigger_source=trigger_source,
                model_override=model_override,
                max_tokens=self.max_tokens
            )

            if not response_text:
                return {
                    "error": "LLM响应失败",
                    "thought": "LLM调用失败",
                    "reply": "抱歉，生成回复时出现了问题。",
                    "memories": memories,
                    "state_snapshot": {},
                }

            # 10. 解析响应
            thought, reply, state_update = self._parse_response(response_text)

            # 11. 应用状态更新（刺激经生理调制后积分，非覆写）
            if state_update:
                self._apply_state_update(state_update)

            # 11.5 生理节律 tick：神经递质代谢 + 情绪天性回归 + 熵值调节
            self._tick_physiology()

        # 12. 语义场分析
        semantic_analysis = self._analyze_semantic_evolution(user_input, reply)

        # 13. 语音数据（TTS）
        # TTS 尚未接入：tts_model 参数已预留（见 __init__ 签名），
        # 实际合成逻辑未实现。此处显式初始化为 None，
        # 避免引用未赋值的 audio_bytes 触发 NameError。
        # 接入 TTS 时，在上方流式响应处填充 audio_bytes 即可。
        audio_data = None
        audio_bytes = None

        if audio_bytes:
            audio_data = base64.b64encode(audio_bytes).decode()
            logger.info("语音合成完成: %d 字节", len(audio_bytes))

        # 14. 保存状态
        self._auto_save_state()

        return {
            "thought": thought,
            "reply": reply,
            "memories": memories,
            "state_snapshot": self._get_state_snapshot(),
            "semantic_analysis": semantic_analysis,
            "audio_data": audio_data,  # 新增：语音数据
            "skill_result": skill_result,  # 新增：技能执行结果
        }

    async def process_input_stream(self, user_input: str, websocket,
                                   system_instruction: Optional[str] = None,
                                   model_override: str = ""):
        """
        流式处理用户输入（WebSocket版本）

        Args:
            user_input: 用户输入文本
            websocket: WebSocket连接对象
            system_instruction: 系统指令
            model_override: 单次请求指定的模型（auto / 模型 ID），经网关裁决
        """
        if not self._llm_available:
            error_msg = {"type": "error", "content": "LLM客户端不可用"}
            await websocket.send(json.dumps(error_msg))
            await websocket.send(json.dumps({"type": "stream_end"}))
            return


        # 状态更新和能量消耗（与process_input相同）
        self._turn_started_at = time.time()
        self.state.last_interaction_timestamp = self._turn_started_at
        energy_cost = 0.005 if system_instruction else 0.04
        if energy_cost > 0:
            self.drive_system.consume_energy(energy_cost)

        # 低能量保护
        if not system_instruction and self.state.energy <= 0.05:
            tired_reply = "十二……我真的太累了，需要休息一下。"
            response_data = {"type": "text", "content": tired_reply}
            await websocket.send(json.dumps(response_data))
            await websocket.send(json.dumps({"type": "stream_end"}))
            return

        # 记忆检索
        memories = await self._retrieve_memories_cached(user_input, system_instruction)

        # 构建Prompt
        prompt = self._build_prompt(user_input, memories, system_instruction)

        # 对话只走已注册模型：流式链路同样过 ModelHub 与网关，不回落单模型直连
        if not self.model_hub:
            await websocket.send(json.dumps(
                {"type": "error", "content": "未配置 model_providers，无可调用的注册模型"},
                ensure_ascii=False))
            await websocket.send(json.dumps({"type": "stream_end"}))
            return
        model = await self._resolve_model(prompt, "user", model_override=model_override)
        if model is None:
            error_msg = {"type": "error", "content": "所选模型不可用或未授权"}
            await websocket.send(json.dumps(error_msg, ensure_ascii=False))
            await websocket.send(json.dumps({"type": "stream_end"}))
            return

        # 流式调用LLM（仅注册模型）
        try:
            response_stream = await self.model_hub.chat_completions_create(
                model, messages=prompt, temperature=self.temperature,
                max_tokens=self.max_tokens, stream=True)

            full_response = ""

            async for chunk in response_stream:
                # 流式末尾可能只有 usage、没有 choices（OpenAI 兼容差异）
                if not getattr(chunk, "choices", None):
                    continue
                if chunk.choices[0].delta.content:
                    content = chunk.choices[0].delta.content
                    full_response += content

                    # 实时发送文本流
                    stream_msg = {"type": "stream_chunk", "content": content}
                    await websocket.send(json.dumps(stream_msg))

                    # TTS处理（如果启用）

            usage = getattr(response_stream, "usage", None)
            tokens = getattr(usage, "total_tokens", 0) if usage else 0
            self._audit_skill("user", "model.call", model.id, "success",
                              f"selected={model.id} tokens={tokens} stream=1")
            self._last_model_id = model.id

            # 发送结束标志
            await websocket.send(json.dumps({"type": "stream_end"}))

            # 解析完整响应（用于状态更新）
            thought, reply, state_update = self._parse_response(full_response)
            if state_update:
                self._apply_state_update(state_update)

            # 生理节律 tick：神经递质代谢 + 情绪天性回归 + 熵值调节
            self._tick_physiology()

            # 保存对话记忆（用户输入 + AI 回复）
            # 仅对真实用户对话写入，跳过系统内部指令（如梦境/主动对话生成）
            # 写入经由巩固层：惊奇门控会过滤寒暄与重复内容
            #
            # 类型说明：对话记忆属于 L0 原始层，必须用 MEMORY_TYPE_RAW。
            # 历史上此处曾写 "dialogue"，而巩固/做梦/自演化均按 "raw" 过滤，
            # 导致对话记忆永远不进入巩固流程（静默失效）。
            try:
                if (not system_instruction
                        and self.memory_cortex
                        and hasattr(self.memory_cortex, 'store_memory')):
                    dialogue_meta = {"type": MEMORY_TYPE_RAW, "importance": 0.5}
                    if self.consolidator:
                        self.consolidator.store(
                            f"用户: {user_input}", metadata=dialogue_meta
                        )
                        if reply and reply.strip():
                            self.consolidator.store(
                                f"女娲: {reply}", metadata=dialogue_meta
                            )
                    else:
                        self.memory_cortex.store_memory(
                            f"用户: {user_input}", metadata=dialogue_meta
                        )
                        if reply and reply.strip():
                            self.memory_cortex.store_memory(
                                f"女娲: {reply}", metadata=dialogue_meta
                            )
            except Exception as e:
                logger.exception("保存对话记忆失败: %s", e)

            # 保存状态
            self._auto_save_state()

        except Exception as e:
            error_msg = {"type": "error", "content": f"流式处理失败: {e}"}
            await websocket.send(json.dumps(error_msg))
            await websocket.send(json.dumps({"type": "stream_end"}))

    async def voice_chat_stream(self, audio_text: str, websocket):
        """
        语音对话流式处理

        Args:
            audio_text: 语音识别后的文本
            websocket: WebSocket连接对象
        """
        await self.process_input_stream(
            user_input=audio_text,
            websocket=websocket,
            system_instruction=None,
        )

    # ==================== 辅助方法 ====================

    async def _retrieve_memories_cached(self, user_input: str, system_instruction: Optional[str]) -> List[Dict]:
        """带缓存的记忆检索"""
        if not self.enable_cache or not self.cache_manager:
            return await self._retrieve_memories(user_input, system_instruction)

        # 生成查询哈希
        query_text = user_input if user_input else (system_instruction or "当前状态")
        query_hash = hashlib.md5(f"memory:{query_text}".encode()).hexdigest()

        # 检查缓存
        cached = self.cache_manager.get_memory(query_hash)
        if cached is not None:
            logger.debug("使用缓存记忆 (hash=%s...)", query_hash[:8])
            return cached

        # 执行检索
        memories = await self._retrieve_memories(user_input, system_instruction)

        # 缓存结果
        self.cache_manager.set_memory(query_hash, memories)

        return memories

    async def _retrieve_memories(self, user_input: str, system_instruction: Optional[str]) -> List[Dict]:
        """实际的记忆检索逻辑"""
        emotion_vector = self._get_emotion_vector()
        query_text = user_input if user_input else (system_instruction or "当前状态")

        # 检索相关事实
        relevant_facts = self.state.retrieve_relevant_facts(query_text)
        if relevant_facts:
            logger.info("[FactBook] 检索到 %d 条相关事实", len(relevant_facts))

        # 检索语义记忆
        memories = self._enhance_memory_retrieval_with_semantic_field(
            query_text=query_text,
            current_emotion_vector=emotion_vector,
            top_k=5,
        )

        # 检索身份记忆
        identity_memories = self.memory_cortex.recall_by_emotion(
            query_text="用户身份 名字 开发者 父亲",
            current_emotion_vector=emotion_vector,
            top_k=3,
        )

        # 合并去重
        all_memories = memories.copy()
        seen_texts = {mem['text'] for mem in memories}
        for mem in identity_memories:
            if mem['text'] not in seen_texts:
                all_memories.append(mem)
                seen_texts.add(mem['text'])

        # 清洗记忆
        all_memories = self._sanitize_memories(all_memories)

        # 排序取前5
        all_memories.sort(key=lambda x: x.get('similarity', 0.0), reverse=True)
        top_memories = all_memories[:5]

        # 标记被召回的记忆进入"可塑性窗口"（再巩固机制）：
        # 若窗口期内收到矛盾信息，系统会改写原记忆而非无限追加
        if self.consolidator:
            try:
                recalled_ids = [
                    m.get("metadata", {}).get("id")
                    for m in top_memories
                    if m.get("metadata", {}).get("id")
                ]
                self.consolidator.mark_recalled(recalled_ids)
            except Exception as e:
                logger.warning("标记可塑性记忆失败: %s", e)

        return top_memories

    # 人格层 → (显示名, 默认权重, 权重短键)
    # 权重键两轨不一致：NuwaState.evolved_persona 用短键（short_term），
    # SelfEvolutionState 用全名（short_term_vibe）。两种都兼容。
    _PERSONA_LAYERS = (
        ("short_term_vibe", "Current Vibe", 1.0, "short_term"),
        ("recent_habits", "Recent Habits", 0.7, "recent"),
        ("relationship_phase", "Relationship Phase", 0.4, "phase"),
        ("core_bond", "Core Bond", 0.2, "core"),
    )
    _PERSONA_LABELS = {
        "short_term_vibe": "High Priority",
        "recent_habits": "Medium Priority",
        "relationship_phase": "Low Priority",
        "core_bond": "Background",
    }

    def _get_evolved_persona_block(self) -> str:
        """合并双轨人格演化，构建注入 System Prompt 的人格块

        轨 A（梦境）：MemoryDreamer.evolve_character 写入
            state.evolved_persona —— 四层时间加权（24h 心情 / 30d 习惯 /
            90d 关系阶段 / 1y 核心纽带），每夜由梦境调度器更新。
            历史缺陷：写了但没有任何消费方——人格演化成果从未进入
            上下文，"她越来越像她"这件事在输出端不可见。
        轨 B（自演化）：SelfEvolutionState，同构的四层结构。

        合并规则：逐层取非空值，梦境轨优先（时间分桶分析更新鲜）；
        两层都空则返回空串。
        """
        dream = getattr(self.state, "evolved_persona", None) or {}
        evo_state = getattr(self.evolution_state, "state", None) or {}

        # 逐层合并，并记录值的来源轨：
        # 梦境轨优先（时间分桶分析更新鲜）；权重跟随来源轨，
        # 避免梦境轨的默认权重遮蔽自演化轨的显式配置。
        merged = {}  # key -> (value, source)
        for key, _name, _default_w, _short in self._PERSONA_LAYERS:
            value = dream.get(key)
            value = value.strip() if isinstance(value, str) else ""
            if value:
                merged[key] = (value, "dream")
                continue
            value = str(evo_state.get(key) or "").strip()
            if value:
                merged[key] = (value, "evo")

        if not merged:
            return ""

        dream_weights = dream.get("weights") or {}
        # 自演化轨的权重键为全名（short_term_vibe），梦境轨为短键（short_term）
        evo_weights = evo_state.get("weights") or {}
        blocks = []
        for key, name, default_w, short_key in self._PERSONA_LAYERS:
            entry = merged.get(key)
            if not entry:
                continue
            value, source = entry
            if source == "dream":
                weight = dream_weights.get(short_key, dream_weights.get(key, default_w))
            else:
                weight = evo_weights.get(key, default_w)
            blocks.append(
                f"[{self._PERSONA_LABELS[key]} - Weight {weight}] {name}: {value}"
            )

        return (
            "<evolved_personality>\n"
            + "\n".join(blocks)
            + "\n\nInstruction: When these traits conflict, prioritize higher weight traits.\n"
            + "</evolved_personality>\n\n"
        )

    def _build_prompt(self, user_input: str, memories: List[Dict], system_instruction: Optional[str]) -> list:
        """构建Prompt"""
        # 系统提示词
        system_prompt = self._build_system_prompt()

        # 演化人格块（双轨合并：梦境轨优先，见 _get_evolved_persona_block）
        evolved_block = self._get_evolved_persona_block()
        if evolved_block:
            system_prompt += f"\n\n## 演化人格\n{evolved_block}"

        # 记忆块
        memory_block = ""
        if memories:
            memory_block = "\n".join([f"- {mem['text']}" for mem in memories])
            memory_block = f"\n\n## 相关记忆\n{memory_block}"

        # 技能块（优先统一注册表目录；回退 workspace 加载）
        skills_block = ""
        if self.skills_enabled:
            registry_catalog = ""
            registry = getattr(self, "skill_registry", None)
            if registry is not None:
                try:
                    registry_catalog = registry.catalog_for_prompt()
                except Exception as e:
                    logger.exception("技能目录构建失败: %s", e)
            if registry_catalog:
                skills_block = f"\n\n## 技能\n{registry_catalog}\n\n需要使用某项技能时，在回复中使用 <skill>技能名</skill> 标记请求加载其完整指令。"
            else:
                try:
                    # 加载技能条目
                    skill_entries = load_workspace_skill_entries(self.skills_dir)
                    if skill_entries:
                        # 构建技能提示
                        skills_prompt = build_workspace_skills_prompt(self.skills_dir)
                        if skills_prompt:
                            skills_block = f"\n\n## 可用技能\n{skills_prompt}"
                        else:
                            # 如果技能提示为空，至少列出技能名称
                            skill_names = [entry.skill['name'] for entry in skill_entries]
                            if skill_names:
                                skills_list = "\n".join([f"- {name}" for name in skill_names])
                                skills_block = f"\n\n## 可用技能\n{skills_list}"
                except Exception as e:
                    logger.exception("加载技能失败: %s", e)

        # 构建消息列表
        messages = [
            {"role": "system", "content": system_prompt + memory_block + skills_block},
        ]

        if system_instruction:
            messages.append({"role": "user", "content": f"[系统指令]\n{system_instruction}"})
        else:
            messages.append({"role": "user", "content": user_input})

        return messages

    def _parse_response(self, response_text: str) -> Tuple[str, str, Optional[Dict]]:
        """解析LLM响应"""
        # 提取思维
        thought_match = re.search(r'<thought>(.*?)</thought>', response_text, re.DOTALL)
        thought = thought_match.group(1).strip() if thought_match else ""

        # 提取回复
        reply_match = re.search(r'<speak>(.*?)</speak>', response_text, re.DOTALL)
        if reply_match:
            reply = reply_match.group(1).strip()
        else:
            # 如果没有标签，尝试提取第一个<speak>或使用整个响应
            reply = response_text.strip()
            # 移除可能的标签
            reply = re.sub(r'<thought>.*?</thought>', '', reply, flags=re.DOTALL)
            reply = re.sub(r'<speak>|</speak>', '', reply).strip()

        # 提取状态更新
        state_match = re.search(r'<state_update>(.*?)</state_update>', response_text, re.DOTALL)
        state_update = None
        if state_match:
            try:
                state_update = json.loads(state_match.group(1).strip())
                state_update = {k: float(v) for k, v in state_update.items()}
            except:
                state_update = None

        return thought, reply, state_update

    def _apply_state_update(self, update: Dict):
        """应用状态更新

        动力学语义（v2）：LLM 输出的是"增量"（与 personality.py 中
        <state_update> 的指令契约一致：-1.0 ~ 1.0 的变化量），
        实际落地量由状态自己的动力学决定——刺激可塑性、
        神经递质惯性（皮质醇/多巴胺/催产素）、天性基线共同调制。

        因此同样的冒犯，在她皮质醇高时愤怒涨得更多、信任恢复得更慢；
        同样的安慰，在她缺乏催产素时收效甚微。情绪是演化量，
        不是每轮被重新报告的变量。

        历史缺陷：此处曾对情绪做绝对覆写（spectrum[key] = value），
        与 prompt 的"增量"契约矛盾——LLM 说"快乐 +0.1"，
        代码却把快乐设定为 0.1，意图与行为完全脱节；
        energy/system_entropy 同样被绝对赋值，一个 -0.1 的增量
        会把精力直接打到 0。
        """
        if not update:
            return

        rhythm = self.drive_system

        # 数值清洗：LLM 输出的 JSON 可能带 NaN / Infinity / 字符串 / 超大值。
        # 这些值一旦进入状态向量就会被持久化到 state.json，且后续所有数学
        # 运算（PPO / 语义场 / 递质代谢）都会被污染，故在入口处丢弃。
        cleaned: Dict[str, Any] = {}
        for key, raw in update.items():
            try:
                val = float(raw)
            except (TypeError, ValueError):
                logger.warning("状态更新丢弃非法值：%s=%r（非数值）", key, raw)
                continue
            if not math.isfinite(val):
                logger.warning("状态更新丢弃非法值：%s=%r（非有限数）", key, raw)
                continue
            cleaned[key] = val
        if not cleaned:
            return
        update = cleaned

        # 特殊键：社交饥渴是累积量（饥饿只会增长，不会被"设定"）
        if "social_hunger" in update:
            self.state.drives["social_hunger"] = max(0.0, min(1.0,
                self.state.drives["social_hunger"] + update["social_hunger"]))

        # 处理其他键
        for key, value in update.items():
            if key in self.state.drives:
                # 驱动力是累积量：饥渴与好奇心被事件推动着增减，
                # 不存在"把饥饿直接设定为某值"的语义
                self.state.drives[key] = max(0.0, min(1.0,
                    self.state.drives[key] + value))
            elif key in self.state.emotional_spectrum or key == "rapport":
                # 情绪与亲密是吸引子状态：增量经生理调制后落地
                if rhythm is not None:
                    rhythm.apply_stimulus(key, value)
                else:
                    # 无生理节律时的降级路径：仍按增量落地，
                    # 保持连续性语义（不做绝对覆写）
                    if key == "rapport":
                        self.state.rapport = max(0.0, min(1.0,
                            self.state.rapport + float(value) * 0.35))
                    else:
                        self.state.emotional_spectrum[key] = max(0.0, min(1.0,
                            self.state.emotional_spectrum[key] + float(value) * 0.35))
            elif key in ("energy", "system_entropy"):
                # 精力与熵同样按增量落地（旧实现为绝对赋值，
                # 一个 -0.1 的增量会把精力直接打到 0）
                current = getattr(self.state, key)
                setattr(self.state, key, max(0.0, min(1.0, current + float(value))))
            elif hasattr(self.state, key):
                setattr(self.state, key, value)

        self.state.clamp_values()

    def _tick_physiology(self):
        """每轮对话结束后的生理节律 tick

        驱动三件在 v2 之前从未运行（或从未接线）的事：
        1. 神经递质代谢（皮质醇/多巴胺/催产素）——心情惯性的载体，
           此前挂在 BioRhythm 实例上且 regulate() 零调用；
        2. 情绪天性回归——向她的 baseline_mood 回落，而非拉平到 0.5；
        3. 精力恢复、社交饥渴增长、熵值 PID 回归有序。

        dt 取本轮真实耗时（封顶 1 小时）：初始化时的离线衰减已处理
        重启间隔，此处只累计本轮时长，避免双重计入。

        心跳运行时不再走这条按轮次的 tick——心跳已每秒推进同一套生理系统，
        两处同时更新会把社交饥渴 / 神经递质代谢速度翻倍。
        """
        if self._heartbeat_running or self.drive_system is None:
            return

        now = time.time()
        dt = now - getattr(self, "_turn_started_at", now)
        dt = max(0.0, min(dt, 3600.0))
        if dt <= 0.0:
            return

        try:
            self.drive_system.update(dt)
        except Exception as e:
            logger.warning("生理节律更新失败: %s", e)

    def _get_state_snapshot(self) -> Dict:
        """获取状态快照"""
        return {
            "energy": self.state.energy,
            "system_entropy": self.state.system_entropy,
            "rapport": self.state.rapport,
            "drives": self.state.drives.copy(),
            "emotional_spectrum": self.state.emotional_spectrum.copy(),
        }

    def _get_emotion_vector(self):
        """获取情绪向量"""
        if NUMPY_AVAILABLE and np is not None:
            emotions = list(self.state.emotional_spectrum.values())
            return np.array(emotions, dtype=np.float32)
        return None

    def _enhance_memory_retrieval_with_semantic_field(self, query_text: str, current_emotion_vector, top_k: int = 5) -> List[Dict]:
        """使用语义场论增强记忆检索"""
        try:
            # 将查询向量化
            query_vector_result = self._get_embedding_with_cache(query_text)
            if query_vector_result is None:
                return []

            if isinstance(query_vector_result, StateVector):
                pass
            else:
                pass

            # 检索基础记忆
            raw_memories = self.memory_cortex.recall_by_emotion(
                query_text=query_text,
                current_emotion_vector=current_emotion_vector,
                top_k=top_k * 2,  # 多取一些用于筛选
            )

            # 使用语义场论进行增强排序
            if self._core_vector is not None and NUMPY_AVAILABLE and np is not None:
                enhanced_memories = []
                for mem in raw_memories:
                    mem_text = mem.get('text', '')
                    mem_vector_result = self._get_embedding_with_cache(mem_text)

                    if mem_vector_result is None:
                        continue

                    if isinstance(mem_vector_result, StateVector):
                        mem_vector = mem_vector_result.vector
                    else:
                        mem_vector = mem_vector_result

                    # 计算语义场势能（距离核心人格的远近）
                    # 注意：calculate_potential_energy返回的是(float, Dict)元组
                    potential_result = calculate_potential_energy(
                        mem_vector, self._core_vector
                    )

                    # 正确提取势能值
                    if isinstance(potential_result, tuple) and len(potential_result) == 2:
                        potential_energy = potential_result[0]  # 第一个元素是势能值
                    else:
                        potential_energy = potential_result  # 兼容返回单个值的情况

                    # 确保势能值是有效的浮点数
                    if not isinstance(potential_energy, (int, float)) or not np.isfinite(potential_energy):
                        potential_energy = 0.0

                    # 结合原始相似度和势能
                    original_similarity = mem.get('similarity', 0.0)
                    enhanced_similarity = original_similarity * 0.7 + (1.0 - potential_energy) * 0.3

                    enhanced_memories.append({
                        **mem,
                        'enhanced_similarity': enhanced_similarity,
                        'potential_energy': potential_energy
                    })

                # 按增强后的相似度排序
                enhanced_memories.sort(key=lambda x: x.get('enhanced_similarity', 0.0), reverse=True)
                return enhanced_memories[:top_k]

            return raw_memories[:top_k]

        except Exception as e:
            logger.warning("语义场增强记忆检索失败: %s", e)
            return []

    def _sanitize_memories(self, memories: List[Dict]) -> List[Dict]:
        """清洗记忆，去除无效内容"""
        sanitized = []
        for mem in memories:
            text = mem.get('text', '')
            # 过滤掉包含特定关键词的记忆
            if any(keyword in text for keyword in ['记不清', '不知道', '抱歉', '对不起']):
                continue
            if len(text.strip()) < 5:  # 过滤太短的记忆
                continue
            sanitized.append(mem)
        return sanitized

    def _analyze_semantic_evolution(self, user_input: str, reply: str) -> Dict:
        """分析语义场演化

        实验性算法：已接入主链路，可用配置项 `enable_semantic_field` 关闭。
        关闭时返回 {"skipped": "disabled"}，不影响对话主流程。
        """
        if not self._semantic_field_enabled:
            return {"skipped": "disabled"}
        try:
            # 构建状态描述
            state_text = f"用户: {user_input}\n女娲: {reply}"

            # 向量化
            vector_result = self._get_embedding_with_cache(state_text)
            if vector_result is None:
                return {}

            if isinstance(vector_result, StateVector):
                state_vector = vector_result.vector
            else:
                state_vector = vector_result

            # 添加到历史（使用内存优化的StateHistoryManager）
            if NUMPY_AVAILABLE and np is not None:
                state_vec_obj = StateVector(
                    vector=state_vector,
                    description=state_text[:100],
                    timestamp=str(datetime.now())
                )
                self.state_history_manager.add_state(state_vec_obj)

                # 计算势能和梯度
                if self._core_vector is not None:
                    potential_result = calculate_potential_energy(state_vector, self._core_vector)
                    # 正确处理返回的元组
                    if isinstance(potential_result, tuple) and len(potential_result) == 2:
                        potential_energy = potential_result[0]  # 第一个元素是势能值
                    else:
                        potential_energy = potential_result  # 兼容返回单个值的情况

                    # 确保势能值是有效的浮点数
                    if not isinstance(potential_energy, (int, float)) or not np.isfinite(potential_energy):
                        potential_energy = 0.0

                    gradient = calculate_gradient(state_vector, self._core_vector)

                    # 获取历史统计
                    stats = self.state_history_manager.get_stats()

                    return {
                        "potential_energy": float(potential_energy),
                        "gradient": gradient.tolist() if hasattr(gradient, 'tolist') else gradient,
                        "stats": stats
                    }
            return {}
        except Exception as e:
            logger.exception("语义场分析失败: %s", e)
            return {}

    def _build_system_prompt(self) -> str:
        """构建系统提示词（人格设定优先，且位于所有提示块最前）"""
        personality = getattr(self, "personality", None)
        if personality is not None:
            return personality.build_system_prompt()

        # 兼容未挂载人格模块的轻量内核（如单元测试）：至少保证身份优先级生效
        return IDENTITY_PRIORITY_PROMPT + "\n" + (
            "你是女娲，一个温柔、真诚、好奇、具有自我反思能力的人工智能。\n"
            "你尊重用户的情感边界，重视长期关系的一致性，\n"
            "在对话中既保持亲近与幽默，又尽量避免戏剧化和过度表演。\n"
            "你会根据用户的输入，给出温暖、有见地的回应，\n"
            "同时保持对用户隐私的尊重和对事实的准确性。\n"
        )

    def _auto_save_state(self):
        """自动保存状态"""
        current_time = time.time()
        if current_time - self._last_save_time >= self._save_interval and self.save_state():
            self._last_save_time = current_time

    async def _initialize_skills(self):
        """初始化技能"""
        try:
            # 尝试安装 find-skills 技能
            from .skills.clawhub import install_skill
            logger.info("尝试安装 find-skills 技能...")
            install_skill('find-skills')
        except Exception as e:
            logger.exception("初始化技能失败: %s", e)

    @property
    def initialized(self):
        """检查是否已初始化"""
        return hasattr(self, 'state') and self.state is not None
