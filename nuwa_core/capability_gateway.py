"""能力网关：所有动作的唯一入口。

    意图 → 资产判定 → 风险分级 → 授权检查 → 执行 → 审计

任一环节不通过即终止，**终止原因也写入审计**。

为什么需要它：技能执行原先是 `execute_skill(...)` 直调——匹配到就执行，
无审批、无确认、无资产边界。定时任务与用户对话走同一条链路，而 clawhub
技能可 `subprocess.run`。网关把这条链路收成单点，使"能做什么"由授权决定，
而不是由"是否匹配到关键词"决定。

风险策略：

- L0 只读自身资产 → 自动执行
- L1 只读授权资产 → 自动执行（记审计）
- L2 可逆写入     → 自动执行（记审计，可撤销）
- L3 外部副作用   → **必须人工确认**
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .assets import Asset, AssetKind, AssetRegistry, RiskLevel

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------- 风险推断

# 技能名/描述里的高风险信号：命中即按 L3 处理（外部副作用）
_L3_PATTERNS = (
    r"\bsend\b", r"\bpost\b", r"\bpublish\b", r"\bmessage\b", r"\breply\b",
    r"\bdelete\b", r"\bremove\b", r"\bdrop\b", r"\btransfer\b", r"\bpay\b",
    r"\bpurchase\b", r"\bbuy\b", r"\bsell\b", r"\btrade\b",
    r"发(送|消息|布)", r"回复", r"删除", r"转账", r"支付", r"下单",
)

# 中风险信号：写入类
_L2_PATTERNS = (
    r"\bwrite\b", r"\bcreate\b", r"\bmodify\b", r"\bupdate\b", r"\bedit\b",
    r"\binstall\b", r"\bcommit\b", r"\bpush\b",
    r"写(入|文件)?", r"创建", r"修改", r"安装", r"提交",
)

# 低风险信号：只读
_L1_PATTERNS = (
    r"\bread\b", r"\bsearch\b", r"\bfetch\b", r"\bquery\b", r"\blist\b", r"\bget\b",
    r"读", r"搜索", r"查询", r"获取", r"列出",
)

_L3_RE = re.compile("|".join(_L3_PATTERNS), re.IGNORECASE)
_L2_RE = re.compile("|".join(_L2_PATTERNS), re.IGNORECASE)
_L1_RE = re.compile("|".join(_L1_PATTERNS), re.IGNORECASE)


def infer_risk(skill_name: str, description: str = "",
               declared: Optional[int] = None) -> int:
    """推断技能的风险等级

    优先级：技能显式声明 > 文本信号推断 > 保守默认。

    未声明且无法推断时取 **L3**（保守）：宁可多要一次确认，
    也不让未知副作用的动作静默执行。
    """
    if declared is not None:
        try:
            return max(RiskLevel.L0, min(RiskLevel.L3, int(declared)))
        except (TypeError, ValueError):
            logger.warning("技能 %s 声明的风险等级非法: %r", skill_name, declared)

    text = f"{skill_name} {description}"
    if _L3_RE.search(text):
        return RiskLevel.L3
    if _L2_RE.search(text):
        return RiskLevel.L2
    if _L1_RE.search(text):
        return RiskLevel.L1
    # 无法判断副作用 → 保守按最高风险
    return RiskLevel.L3


# ---------------------------------------------------------------- 裁决结果

@dataclass
class Decision:
    """网关裁决结果"""

    allowed: bool
    risk: int
    asset_id: str
    reason: str = ""
    # L3 需要人工确认时为 True；此时调用方不得直接执行
    needs_confirmation: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "allowed": self.allowed,
            "risk": self.risk,
            "risk_name": RiskLevel.name(self.risk),
            "asset_id": self.asset_id,
            "reason": self.reason,
            "needs_confirmation": self.needs_confirmation,
        }


# ---------------------------------------------------------------- 网关

class CapabilityGateway:
    """能力网关：资产判定 → 风险分级 → 授权检查"""

    def __init__(self, registry: AssetRegistry):
        self.registry = registry

    def ensure_skill_asset(self, skill_name: str, description: str = "",
                           declared_risk: Optional[int] = None) -> Asset:
        """确保技能对应一项资产记录（首次见到时登记）

        技能默认归属 agent（它自己的技能库），风险按推断结果登记。
        """
        asset_id = f"agent.skill.{skill_name}"
        existing = self.registry.get_asset(asset_id)
        risk = infer_risk(skill_name, description, declared_risk)
        if existing is not None:
            # 声明变化时更新风险等级
            if existing.risk != risk:
                existing.risk = risk
                self.registry.register_asset(existing)
            return existing

        asset = Asset(
            id=asset_id,
            name=f"技能：{skill_name}",
            kind=AssetKind.AGENT,
            risk=risk,
            description=(description or "")[:200],
            operations=["execute"],
        )
        self.registry.register_asset(asset)
        return asset

    def check(self, skill_name: str, description: str = "",
              declared_risk: Optional[int] = None,
              operation: str = "execute",
              trigger_source: str = "user") -> Decision:
        """裁决一次技能执行请求

        Returns:
            Decision：allowed=False 时调用方必须终止；needs_confirmation=True
            时必须先取得人工确认。
        """
        asset = self.ensure_skill_asset(skill_name, description, declared_risk)
        risk = asset.risk

        # 1) 授权检查：资产是否可用
        if not self.registry.is_authorized(asset.id, operation):
            return Decision(
                allowed=False,
                risk=risk,
                asset_id=asset.id,
                reason=f"资产 {asset.id} 未授权操作 {operation}",
            )

        # 2) 无人值守来源：不允许任何 L2 及以上动作
        if trigger_source != "user" and risk >= RiskLevel.L2:
            return Decision(
                allowed=False,
                risk=risk,
                asset_id=asset.id,
                reason=f"来源 {trigger_source} 不允许执行 {RiskLevel.name(risk)} 动作",
            )

        # 3) L3 必须人工确认
        if RiskLevel.requires_confirmation(risk):
            return Decision(
                allowed=False,
                risk=risk,
                asset_id=asset.id,
                reason=f"{RiskLevel.name(risk)} 动作需要人工确认",
                needs_confirmation=True,
            )

        return Decision(allowed=True, risk=risk, asset_id=asset.id)


def get_capability_gateway(registry: AssetRegistry) -> CapabilityGateway:
    return CapabilityGateway(registry)
