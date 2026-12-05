"""意图生成：状态 → 想做什么（只提案，不执行）。

设计边界（对应 PLAN.md 6.5.6）：

1. 从驱动力映射意图类型：`social_hunger` 高 → 沟通类，`curiosity` 高 → 探索类；
2. 意图有明确 schema：类型、目标、理由、所需资产、风险级别预估、证据；
3. **意图不能直接执行**。生成后只提交给能力网关做裁决，是否允许由网关决定；
   即使裁决允许，本模块也不会触发技能、发消息或写文件。

为什么单独成模块：网关是"能做什么"的唯一入口，意图是"想做什么"的入口。
两者必须分开，否则"好奇心高"会直接变成不受控的行为。
"""

from __future__ import annotations

import logging
import math
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from .assets import RiskLevel
from .capability_gateway import CapabilityGateway, Decision

logger = logging.getLogger(__name__)

# 与 config_manager.NuwaConfig.social_hunger_threshold 默认值一致
DEFAULT_SOCIAL_THRESHOLD = 0.6
DEFAULT_CURIOSITY_THRESHOLD = 0.6
MAX_HISTORY = 200


class IntentType:
    """意图类型（不是枚举类，便于直接序列化）"""

    SOCIAL = "social"       # 沟通类：想和用户说话
    EXPLORE = "explore"     # 探索类：想翻记忆 / 找新线索


@dataclass(frozen=True)
class IntentRequirement:
    """意图所需的一项资产与操作"""

    asset_id: str
    operation: str


@dataclass
class Intent:
    """一条意图提案"""

    id: str
    type: str
    goal: str
    reason: str
    required_assets: List[IntentRequirement]
    risk_estimate: int
    evidence: Dict[str, float]
    created_at: float
    # 由网关裁决后填入；生成阶段一律为空
    status: str = "proposed"
    decisions: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "goal": self.goal,
            "reason": self.reason,
            "required_assets": [asdict(r) for r in self.required_assets],
            "risk_estimate": self.risk_estimate,
            "risk_name": RiskLevel.name(self.risk_estimate),
            "evidence": dict(self.evidence),
            "created_at": self.created_at,
            "status": self.status,
            "decisions": [dict(d) for d in self.decisions],
        }


# ---------------------------------------------------------------- 生成


def _drive_value(state: Any, key: str) -> float:
    """安全读取驱动力，非法值按 0 处理（防止 NaN 进入比较与排序）"""
    drives = getattr(state, "drives", None) or {}
    try:
        value = float(drives.get(key, 0.0))
    except (TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) else 0.0


def derive_intents(
    state: Any,
    social_threshold: float = DEFAULT_SOCIAL_THRESHOLD,
    curiosity_threshold: float = DEFAULT_CURIOSITY_THRESHOLD,
    now: Optional[float] = None,
) -> List[Intent]:
    """从状态生成意图提案（纯函数，不执行、不写状态）

    Args:
        state: NuwaState（或带 drives 字典的兼容对象）
        social_threshold: 社交饥渴触发阈值
        curiosity_threshold: 好奇心触发阈值
        now: 时间戳，便于测试注入

    Returns:
        按驱动力强度降序排列的意图列表；都不达标时为空列表。
    """
    now = time.time() if now is None else now
    hunger = _drive_value(state, "social_hunger")
    curiosity = _drive_value(state, "curiosity")
    proposals: List[Intent] = []

    if hunger > social_threshold:
        proposals.append(Intent(
            id=uuid.uuid4().hex[:12],
            type=IntentType.SOCIAL,
            goal="主动和用户打个招呼，表达想念或分享一个想法",
            reason=(f"社交饥渴 {hunger:.2f} 超过阈值 {social_threshold:.2f}"),
            required_assets=[IntentRequirement("user.channel.message", "send")],
            # 发消息是外部副作用，预估 L3；最终风险由网关按资产记录裁决
            risk_estimate=RiskLevel.L3,
            evidence={"strength": hunger, "social_hunger": hunger,
                      "threshold": social_threshold},
            created_at=now,
        ))

    if curiosity > curiosity_threshold:
        proposals.append(Intent(
            id=uuid.uuid4().hex[:12],
            type=IntentType.EXPLORE,
            goal="翻看自己的记忆，寻找一个值得聊聊的新线索",
            reason=(f"好奇心 {curiosity:.2f} 超过阈值 {curiosity_threshold:.2f}"),
            required_assets=[IntentRequirement("agent.memory", "read")],
            risk_estimate=RiskLevel.L0,
            evidence={"strength": curiosity, "curiosity": curiosity,
                      "threshold": curiosity_threshold},
            created_at=now,
        ))

    proposals.sort(key=lambda i: i.evidence.get("strength", 0.0), reverse=True)
    return proposals


# ---------------------------------------------------------------- 提交网关


def _merge_status(decisions: List[Decision]) -> str:
    """合并多条网关裁决为意图状态"""
    if any(d.needs_confirmation for d in decisions):
        return "needs_confirmation"
    if any(not d.allowed for d in decisions):
        return "blocked"
    if not decisions:
        return "proposed"
    return "allowed"


class IntentEngine:
    """意图生成 + 提交网关（不执行）

    生成的意图保留在内存中的最近历史，供管理面板查看；历史有上限，
    避免长时间运行后无限增长。
    """

    def __init__(
        self,
        gateway: CapabilityGateway,
        audit: Optional[Any] = None,
        social_threshold: float = DEFAULT_SOCIAL_THRESHOLD,
        curiosity_threshold: float = DEFAULT_CURIOSITY_THRESHOLD,
        max_history: int = MAX_HISTORY,
    ):
        self.gateway = gateway
        self.audit = audit
        self.social_threshold = social_threshold
        self.curiosity_threshold = curiosity_threshold
        self.max_history = max(1, int(max_history))
        self._history: List[Intent] = []

    def propose(self, state: Any, trigger_source: str = "proactive") -> List[Intent]:
        """生成并裁决意图；从不执行技能、发消息或写文件"""
        intents = derive_intents(
            state,
            social_threshold=self.social_threshold,
            curiosity_threshold=self.curiosity_threshold,
        )
        for intent in intents:
            self.submit(intent, trigger_source=trigger_source)
        return intents

    def submit(self, intent: Intent, trigger_source: str = "proactive") -> List[Decision]:
        """把一条意图提交给能力网关，记录裁决与审计

        注意：这里只做裁决，不会调用任何技能或渠道。即使裁决为
        ``allowed``，执行仍属于后续独立流程（且需再次经过网关）。
        """
        decisions: List[Decision] = []
        for requirement in intent.required_assets:
            decision = self.gateway.check_target(
                requirement.asset_id,
                requirement.operation,
                declared_risk=intent.risk_estimate,
                trigger_source=trigger_source,
            )
            decisions.append(decision)
            if self.audit is not None:
                if decision.needs_confirmation:
                    outcome = "needs_confirmation"
                elif decision.allowed:
                    outcome = "permitted"  # 仅获准，未执行
                else:
                    outcome = "blocked"
                self.audit.record(
                    trigger_source=trigger_source,
                    skill=f"intent.{intent.type}",
                    query=intent.goal,
                    outcome=outcome,
                    detail=(f"{requirement.asset_id}:{requirement.operation} "
                            f"{decision.reason or '允许（未执行）'}"),
                )

        intent.decisions = [d.to_dict() for d in decisions]
        intent.status = _merge_status(decisions)
        self._history.append(intent)
        if len(self._history) > self.max_history:
            del self._history[:-self.max_history]
        logger.info("意图 %s 裁决: %s", intent.id, intent.status)
        return decisions

    def recent(self, limit: int = 50, status: Optional[str] = None) -> List[Dict[str, Any]]:
        """最近的意图（最新在前）"""
        items = reversed(self._history) if status is None else reversed(
            [i for i in self._history if i.status == status]
        )
        return [i.to_dict() for i in list(items)[:max(1, int(limit))]]
