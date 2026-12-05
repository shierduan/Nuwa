"""L3 动作人工审批队列（WebUI 与 CLI 共用）

设计边界
--------
- 只有网关裁决为 `needs_confirmation` 的意图才会进入队列；
- 队列只保存“待批准的动作提案”，**不执行任何动作**；
- 批准/拒绝由人显式调用 `decide()`，批准后才能由内核执行并通过审计留痕；
- 状态保存在内存中（重启即清空），这是刻意选择：未确认的 L3 动作不应
  在无人值守的重启后自动复活。执行结果会写入审计日志，可事后追溯。

审批状态：pending → approved → executed / failed；或 pending → rejected / expired。
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

DEFAULT_TTL_SECONDS = 7 * 24 * 3600  # 7 天


@dataclass
class Approval:
    """一条待人工确认的 L3 动作提案"""

    id: str
    intent_id: str
    intent_type: str
    target: str
    operation: str
    preview: str
    risk: int
    created_at: float
    status: str = "pending"  # pending / approved / rejected / executed / failed / expired
    decided_at: Optional[float] = None
    decided_by: str = ""
    decision_note: str = ""
    executed_at: Optional[float] = None
    execution_detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ApprovalQueue:
    """线程安全的审批队列（WebUI 与 CLI 共享同一实例）"""

    def __init__(self, ttl_seconds: float = DEFAULT_TTL_SECONDS):
        self.ttl_seconds = float(ttl_seconds)
        self._items: Dict[str, Approval] = {}
        self._by_intent: Dict[str, str] = {}
        self._lock = threading.RLock()

    def propose(self, intent: Any) -> Optional[Approval]:
        """把一条 needs_confirmation 意图放入队列（幂等：同一意图只入队一次）

        Args:
            intent: Intent 实例或 to_dict() 后的字典

        Returns:
            新建的 Approval；已被拒绝/执行过或重复提案时返回 None
        """
        data = intent.to_dict() if hasattr(intent, "to_dict") else dict(intent or {})
        if data.get("status") != "needs_confirmation":
            return None
        if int(data.get("risk_estimate") or 0) < 3:
            return None

        intent_id = str(data.get("id") or "")
        decisions = data.get("decisions") or []
        target, operation = "", ""
        if decisions:
            first = decisions[0]
            if isinstance(first, dict):
                target = str(first.get("asset_id") or first.get("target") or "")
                operation = str(first.get("operation") or "")
        # Decision 不带 operation，需从意图的 required_assets 补齐
        requirements = data.get("required_assets") or []
        if requirements and isinstance(requirements[0], dict):
            first_req = requirements[0]
            target = target or str(first_req.get("asset_id") or "")
            operation = operation or str(first_req.get("operation") or "")

        with self._lock:
            if intent_id and intent_id in self._by_intent:
                return None
            approval = Approval(
                id=uuid.uuid4().hex[:16],
                intent_id=intent_id,
                intent_type=str(data.get("type") or ""),
                target=target,
                operation=operation,
                preview=str(data.get("reason") or data.get("goal") or "")[:500],
                risk=int(data.get("risk_estimate") or 3),
                created_at=float(data.get("created_at") or time.time()),
            )
            self._items[approval.id] = approval
            if intent_id:
                self._by_intent[intent_id] = approval.id
            return approval

    def list(self, status: str = "pending", limit: int = 50) -> List[Dict[str, Any]]:
        """列出审批（默认只看 pending），按创建时间倒序"""
        self._expire_locked()
        with self._lock:
            rows = [a for a in self._items.values() if status == "all" or a.status == status]
            rows.sort(key=lambda a: a.created_at, reverse=True)
            return [a.to_dict() for a in rows[:limit]]

    def get(self, approval_id: str) -> Optional[Approval]:
        with self._lock:
            return self._items.get(str(approval_id))

    def decide(
        self,
        approval_id: str,
        approved: bool,
        decided_by: str = "user",
        note: str = "",
    ) -> Optional[Approval]:
        """人工裁决。返回 None 表示不存在或状态已终结。"""
        with self._lock:
            approval = self._items.get(str(approval_id))
            if approval is None or approval.status != "pending":
                return None
            approval.status = "approved" if approved else "rejected"
            approval.decided_at = time.time()
            approval.decided_by = str(decided_by or "user")[:100]
            approval.decision_note = str(note or "")[:500]
            return approval

    def mark_executed(self, approval_id: str, success: bool, detail: str = "") -> Optional[Approval]:
        """执行结果回填（只有 approved 的审批才应调用）"""
        with self._lock:
            approval = self._items.get(str(approval_id))
            if approval is None or approval.status != "approved":
                return None
            approval.status = "executed" if success else "failed"
            approval.executed_at = time.time()
            approval.execution_detail = str(detail or "")[:500]
            return approval

    def _expire_locked(self) -> None:
        """超时的 pending 自动过期（不执行）"""
        now = time.time()
        with self._lock:
            for approval in self._items.values():
                if approval.status == "pending" and now - approval.created_at > self.ttl_seconds:
                    approval.status = "expired"
