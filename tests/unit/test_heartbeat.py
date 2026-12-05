"""心跳接入测试：生理 tick 单一来源 + 意图只提案不执行"""

import asyncio
import contextlib
import time
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from nuwa_core.approval import ApprovalQueue
from nuwa_core.assets import AssetRegistry
from nuwa_core.audit import AuditLog
from nuwa_core.capability_gateway import CapabilityGateway
from nuwa_core.intent import IntentEngine
from nuwa_core.nuwa_kernel_async import NuwaKernelAsync
from nuwa_core.nuwa_state import NuwaState


class FakeDriveSystem:
    def __init__(self):
        self.ticks = []

    def update(self, dt):
        self.ticks.append(dt)


def _kernel_stub(tmp_path: Path, enabled: bool = True, interval: float = 0.05):
    """用最小桩对象驱动真实心跳方法，避免初始化 LLM / 向量库"""
    registry = AssetRegistry(tmp_path / "assets.json")
    drive = FakeDriveSystem()
    stub = SimpleNamespace(
        _heartbeat_enabled=enabled,
        _heartbeat_running=False,
        _heartbeat_task=None,
        _last_heartbeat_time=time.time(),
        _last_intent_time=0.0,
        _intent_interval=interval,
        _last_save_time=time.time(),
        _save_interval=3600.0,
        _turn_started_at=time.time() - 2,
        drive_system=drive,
        state=NuwaState(),
        _intents=IntentEngine(CapabilityGateway(registry),
                              audit=AuditLog(tmp_path / "audit.jsonl")),
        _approvals=ApprovalQueue(),
        _audit=AuditLog(tmp_path / "audit.jsonl"),
        save_state=lambda: True,
        on_message_callback=lambda text: pytest.fail("心跳不得触发主动消息回调"),
    )
    stub.state.drives["social_hunger"] = 0.8
    stub.state.drives["curiosity"] = 0.9
    for name in ("start_heartbeat", "stop_heartbeat", "_heartbeat_loop",
                 "_tick_physiology", "_read_heartbeat_config",
                 "_queue_intent_approvals"):
        setattr(stub, name, types.MethodType(getattr(NuwaKernelAsync, name), stub))
    return stub, drive


@pytest.mark.asyncio
async def test_heartbeat_proposes_intents_without_executing(tmp_path):
    stub, drive = _kernel_stub(tmp_path)

    async def scenario():
        stub.start_heartbeat()
        task = stub._heartbeat_task
        await asyncio.sleep(0.3)
        stub.stop_heartbeat()
        if task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await task

    await scenario()

    assert drive.ticks, "心跳应推进生理节律"
    intents = stub._intents.recent()
    assert {i["type"] for i in intents} >= {"social", "explore"}
    assert all(i["status"] in {"allowed", "blocked", "needs_confirmation", "proposed"}
               for i in intents)
    # 意图只写审计，不触发回调、不调用技能（stub 无技能管理器，若调用会抛错）


@pytest.mark.asyncio
async def test_heartbeat_single_physiology_source(tmp_path):
    stub, drive = _kernel_stub(tmp_path)

    # 心跳运行期间，按轮次的 tick 必须跳过，避免双重计数
    stub._heartbeat_running = True
    stub._tick_physiology()
    assert drive.ticks == []

    stub._heartbeat_running = False
    stub._tick_physiology()
    assert len(drive.ticks) == 1
    assert 1.9 < drive.ticks[0] < 2.1  # _turn_started_at 在 2 秒前


@pytest.mark.asyncio
async def test_disabled_heartbeat_does_not_start(tmp_path):
    stub, drive = _kernel_stub(tmp_path, enabled=False)
    stub.start_heartbeat()
    assert stub._heartbeat_task is None
    assert drive.ticks == []


def test_read_heartbeat_config(tmp_path, monkeypatch):
    stub, _ = _kernel_stub(tmp_path)
    monkeypatch.chdir(tmp_path)
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "config.yaml").write_text(
        "enable_heartbeat: false\nintent_interval: 7.5\n", encoding="utf-8"
    )
    assert stub._read_heartbeat_config() == (False, 7.5)
