"""能力网关：所有动作的唯一入口。

    意图 → 资产判定 → 风险分级 → 授权检查 → 执行 → 审计

任一环节不通过即终止，**终止原因也写入审计**。

为什么需要它：技能执行原先是 `execute_skill(...)` 直调——匹配到就执行，
无审批、无确认、无资产边界。定时任务与用户对话走同一条链路，而 clawhub
技能可 `subprocess.run`。网关把这条链路收成单点，使"能做什么"由授权决定，
而不是由"是否匹配到关键词"决定。

风险策略：

- L0 自主资产（自身：读写/调用/销毁/消耗）→ 自动执行
- L1 只读授权资产 → 自动执行（记审计）
- L2 可逆写入     → 自动执行（记审计，可撤销）
- L3 外部副作用   → **必须人工确认**

L3 用户资产经明确授权 read / execute 后可读可调用；但涉及外部副作用的
操作（send / delete / pay 等，或资产整体被判 L3）仍须人工确认——
授权解决"能否访问"，确认解决"是否现在对外产生副作用"，两者不互相替代。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .assets import (
    NON_SIDE_EFFECT_OPERATIONS, Asset, AssetKind, AssetRegistry, RiskLevel,
)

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

    def _decide(self, asset: Asset, operation: str, trigger_source: str,
                risk_override: Optional[int] = None) -> Decision:
        """对已登记的资产执行统一裁决链（授权 → 来源 → 确认）"""
        risk = asset.risk if risk_override is None else risk_override

        # 1) 授权检查：资产是否可用
        if not self.registry.is_authorized(asset.id, operation):
            return Decision(
                allowed=False,
                risk=risk,
                asset_id=asset.id,
                reason=f"资产 {asset.id} 未授权操作 {operation}",
            )

        # L3 用户/delegated 资产：明确授权 read/execute 后可读可调用，
        # 但外部副作用操作（send/delete/pay 等）仍需人工确认。
        # 授权解决"能否访问"，确认解决"是否现在对外产生副作用"。
        authorized_read_only = (
            risk >= RiskLevel.L3
            and asset.kind in (AssetKind.USER, AssetKind.DELEGATED)
            and operation in NON_SIDE_EFFECT_OPERATIONS
            and self.registry.is_authorized(asset.id, operation)
        )

        # 2) 无人值守来源：不允许任何 L2 及以上动作
        #    已授权的用户资产只读/调用是例外（例如主动提案读用户资料）。
        if trigger_source != "user" and risk >= RiskLevel.L2 and not authorized_read_only:
            return Decision(
                allowed=False,
                risk=risk,
                asset_id=asset.id,
                reason=f"来源 {trigger_source} 不允许执行 {RiskLevel.name(risk)} 动作",
            )

        # 3) L3 必须人工确认（已授权的非副作用操作除外）
        if RiskLevel.requires_confirmation(risk) and not authorized_read_only:
            return Decision(
                allowed=False,
                risk=risk,
                asset_id=asset.id,
                reason=f"{RiskLevel.name(risk)} 动作需要人工确认",
                needs_confirmation=True,
            )

        return Decision(allowed=True, risk=risk, asset_id=asset.id)

    def check(self, skill_name: str, description: str = "",
              declared_risk: Optional[int] = None,
              operation: str = "execute",
              trigger_source: str = "user") -> Decision:
        """裁决一次技能执行请求（会按需登记技能资产）"""
        asset = self.ensure_skill_asset(skill_name, description, declared_risk)
        return self._decide(asset, operation, trigger_source)

    def check_target(self, asset_id: str, operation: str = "read",
                     declared_risk: Optional[int] = None,
                     trigger_source: str = "proactive") -> Decision:
        """裁决一次针对已登记资产的意图（不登记、不执行）

        用于意图生成：目标资产必须已存在，否则按保守策略拦截。
        意图自报的风险只会被抬高、不会被降低（取资产风险与预估的较大值）。
        """
        asset = self.registry.get_asset(asset_id)
        if asset is None:
            return Decision(
                allowed=False,
                risk=RiskLevel.L3,
                asset_id=asset_id,
                reason="目标资产未登记，按保守策略拦截",
            )
        risk = None
        if declared_risk is not None:
            try:
                declared = max(RiskLevel.L0, min(RiskLevel.L3, int(declared_risk)))
                risk = max(asset.risk, declared)
            except (TypeError, ValueError):
                logger.warning("资产 %s 的风险预估非法: %r", asset_id, declared_risk)
                risk = RiskLevel.L3
        return self._decide(asset, operation, trigger_source, risk_override=risk)


def get_capability_gateway(registry: AssetRegistry) -> CapabilityGateway:
    return CapabilityGateway(registry)
