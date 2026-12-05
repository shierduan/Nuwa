"""L3 人工审批测试：未批准不执行、批准后只发一次、全程审计"""

import time
import types
from types import SimpleNamespace

import pytest

from nuwa_core.approval import ApprovalQueue
from nuwa_core.audit import AuditLog
from nuwa_core.nuwa_kernel_async import NuwaKernelAsync


def _intent_dict(status="needs_confirmation", risk=3):
    return {
        "id": "intent-1",
        "type": "social",
        "goal": "user.channel.message/send",
        "reason": "社交饥渴较高，想和你说句话",
        "required_assets": [{"asset_id": "user.channel.message", "operation": "send"}],
        "risk_estimate": risk,
        "created_at": time.time(),
        "status": status,
        "decisions": [{
            "allowed": False, "risk": risk, "asset_id": "user.channel.message",
            "needs_confirmation": True, "reason": "L3 动作需要人工确认",
        }],
    }


def test_proactive_inbox_roundtrip(tmp_path):
    from nuwa_core.proactive_inbox import ProactiveInbox

    inbox = ProactiveInbox(tmp_path / "inbox.jsonl")
    assert inbox.record("你好")["text"] == "你好"
    rows = inbox.read()
    assert len(rows) == 1
    assert rows[0]["channel"] == "web_inbox"


class TestApprovalQueue:
    def test_only_l3_needs_confirmation_enters_queue(self):
        q = ApprovalQueue()
        assert q.propose(_intent_dict(status="allowed")) is None
        assert q.propose(_intent_dict(risk=2)) is None
        approval = q.propose(_intent_dict())
        assert approval is not None
        assert approval.target == "user.channel.message"
        assert approval.operation == "send"
        assert approval.preview == "社交饥渴较高，想和你说句话"

    def test_same_intent_only_queued_once(self):
        q = ApprovalQueue()
        first = q.propose(_intent_dict())
        assert first is not None
        assert q.propose(_intent_dict()) is None
        assert len(q.list()) == 1


def _kernel_stub(tmp_path):
    sent = []
    stub = SimpleNamespace(
        _approvals=ApprovalQueue(),
        _audit=AuditLog(tmp_path / "approval-audit.jsonl"),
        on_message_callback=lambda text: sent.append(text),
    )
    for name in ("pending_approvals", "_queue_intent_approvals",
                 "_execute_proactive_message", "decide_approval"):
        setattr(stub, name, types.MethodType(getattr(NuwaKernelAsync, name), stub))
    return stub, sent


@pytest.mark.asyncio
async def test_reject_never_calls_message_callback(tmp_path):
    stub, sent = _kernel_stub(tmp_path)
    approval = stub._approvals.propose(_intent_dict())
    result = await stub.decide_approval(approval.id, False, decided_by="cli", note="不要发")
    assert result["status"] == "rejected"
    assert sent == []
    entry = stub._audit.read(limit=1)[0]
    assert entry["outcome"] == "blocked"


@pytest.mark.asyncio
async def test_approve_sends_once_and_audits(tmp_path):
    stub, sent = _kernel_stub(tmp_path)
    approval = stub._approvals.propose(_intent_dict())
    result = await stub.decide_approval(approval.id, True, decided_by="webui")
    assert result["executed"] is True
    assert result["status"] == "executed"
    assert sent == ["社交饥渴较高，想和你说句话"]
    # 同一审批不能重复执行
    assert await stub.decide_approval(approval.id, True) is None
    assert len(sent) == 1
    entry = stub._audit.read(limit=1)[0]
    assert entry["outcome"] == "success"
    assert "user.channel.message" in entry["detail"]


@pytest.mark.asyncio
async def test_queue_from_heartbeat_does_not_execute(tmp_path):
    stub, sent = _kernel_stub(tmp_path)
    intent = SimpleNamespace(
        id="intent-heartbeat",
        status="needs_confirmation",
        to_dict=lambda: _intent_dict(),
    )
    count = await stub._queue_intent_approvals([intent])
    assert count == 1
    assert len(stub.pending_approvals()) == 1
    assert sent == []
