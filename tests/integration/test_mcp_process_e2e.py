"""MCP 真实进程联调（stdio JSON-RPC 端到端）。

启动一个真实的 Python 子进程运行 Nuwa MCP Server，用 McpClient 以 stdio
连接，跑 initialize → tools/list → tools/call 全链路。不 mock 传输层。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from nuwa_core.mcp.client import McpClient, McpToolExecutor, register_mcp_tools
from nuwa_core.skills.skill_registry import SkillRegistry

ROOT = Path(__file__).resolve().parents[2]
SERVER_SCRIPT = ROOT / "nuwa_core" / "mcp" / "server.py"


@pytest.fixture
def mcp_client():
    """启动真实 MCP Server 子进程；用最小内核替身避免加载 LLM/存储"""
    stub = (
        "import sys; sys.path.insert(0, r'%s')\n"
        "from types import SimpleNamespace\n"
        "from nuwa_core.mcp.server import serve\n"
        "from nuwa_core.assets import AssetRegistry\n"
        "from nuwa_core.capability_gateway import CapabilityGateway\n"
        "registry = AssetRegistry(r'%s')\n"
        "gateway = CapabilityGateway(registry)\n"
        "kernel = SimpleNamespace(\n"
        "    state=SimpleNamespace(\n"
        "        to_dict=lambda: {'energy': 0.42},\n"
        "        to_vector=lambda: __import__('numpy').zeros(17),\n"
        "    ),\n"
        "    memory_cortex=None, skill_registry=None, _gateway=gateway,\n"
        ")\n"
        "serve(kernel=kernel)\n"
    ) % (str(ROOT), str(ROOT / "data" / "mcp_e2e_assets.json"))
    client = McpClient(
        "e2e", sys.executable, ["-c", stub],
        cwd=str(ROOT), timeout=20.0,
    )
    try:
        client.initialize()
        yield client
    finally:
        client.close()


def test_real_process_handshake_and_tools_list(mcp_client):
    tools = mcp_client.list_tools()
    names = {t["name"] for t in tools}
    assert names == {"nuwa_memory_search", "nuwa_state_get", "nuwa_skills_list"}
    state_tool = next(t for t in tools if t["name"] == "nuwa_state_get")
    assert state_tool["inputSchema"]["type"] == "object"


def test_real_process_tool_call(mcp_client):
    result = mcp_client.call_tool("nuwa_state_get", {})
    assert result["isError"] is False
    import json
    payload = json.loads(result["content"][0]["text"])
    assert payload["state"]["energy"] == 0.42
    assert payload["vector_dim"] == 17


def test_real_process_unknown_tool_is_error(mcp_client):
    result = mcp_client.call_tool("not_a_tool", {})
    assert result["isError"] is True
    assert "未知工具" in result["content"][0]["text"]


def test_register_external_tools_into_registry(mcp_client, tmp_path):
    """register_mcp_tools 的等价链路：把真实 tools 注册为技能并调用"""
    registry = SkillRegistry(skills_dirs=[str(tmp_path)])
    specs = mcp_client.list_tools()
    state_executor = None
    for spec in specs:
        executor = McpToolExecutor(mcp_client, spec)
        registry.register_external(executor)  # type: ignore[arg-type]
        if spec["name"] == "nuwa_state_get":
            state_executor = executor
    assert registry.count() == 3
    assert registry.get_skill("nuwa_state_get") is not None
    assert state_executor is not None
    # 经执行器调用真实子进程
    import asyncio
    out = asyncio.run(state_executor.execute("读取状态"))
    assert out["success"] is True
    assert "state" in out["message"]


def test_register_mcp_tools_starts_real_subprocess(tmp_path):
    """完整入口：给定 command/args 启动外部 Server 并注册 tools"""
    stub = (
        "import sys; sys.path.insert(0, r'%s')\n"
        "from nuwa_core.mcp.server import serve\n"
        "serve()\n"
    ) % str(ROOT)
    registry = SkillRegistry(skills_dirs=[str(tmp_path)])
    clients = register_mcp_tools(registry, [{
        "name": "inline", "command": sys.executable,
        "args": ["-c", stub], "enabled": True,
    }])
    try:
        assert len(clients) == 1
        assert registry.count() >= 3
        assert registry.get_skill("nuwa_state_get") is not None
    finally:
        for client in clients:
            client.close()
