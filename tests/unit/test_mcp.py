"""MCP Server / Client 单元测试（不启动真实子进程）"""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from nuwa_core.mcp.client import McpToolExecutor, _arguments_from_query
from nuwa_core.mcp.server import NuwaMcpServer


class FakeGateway:
    def check_target(self, asset_id, operation, trigger_source="mcp"):
        if asset_id == "agent.memory":
            return SimpleNamespace(allowed=False, reason="记忆资产未授权", risk=0)
        return SimpleNamespace(allowed=True, reason="", risk=0)


class FakeKernel:
    _gateway = FakeGateway()
    state = SimpleNamespace(
        to_dict=lambda: {"energy": 0.5},
        to_vector=lambda: np.zeros(17, dtype=np.float32),
    )
    memory_cortex = None
    skill_registry = None


def test_tools_list_and_gateway_block():
    server = NuwaMcpServer(FakeKernel())
    response = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    names = {t["name"] for t in response["result"]["tools"]}
    assert names == {"nuwa_memory_search", "nuwa_state_get", "nuwa_skills_list"}

    blocked = server.handle({
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "nuwa_memory_search", "arguments": {"query": "你好"}},
    })
    assert blocked["result"]["isError"] is True
    assert "未授权" in blocked["result"]["content"][0]["text"]


def test_state_tool_returns_17_dim_contract():
    server = NuwaMcpServer(FakeKernel())
    response = server.handle({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "nuwa_state_get", "arguments": {}},
    })
    payload = json.loads(response["result"]["content"][0]["text"])
    assert payload["vector_dim"] == 17
    assert payload["state"]["energy"] == 0.5
    assert response["result"]["isError"] is False


def test_initialize_and_unknown_method():
    server = NuwaMcpServer()
    init = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init["result"]["protocolVersion"] == "2024-11-05"
    assert init["result"]["capabilities"]["tools"] == {"listChanged": False}
    unknown = server.handle({"jsonrpc": "2.0", "id": 2, "method": "nope"})
    assert unknown["error"]["code"] == -32601


def test_arguments_from_query_schema():
    schema = {"properties": {
        "query": {"type": "string"},
        "top_k": {"type": "integer", "default": 5},
    }}
    args = _arguments_from_query(schema, "查询记忆")
    assert args == {"query": "查询记忆", "top_k": 5}


@pytest.mark.asyncio
async def test_mcp_tool_executor_maps_structured_result():
    class FakeClient:
        def __init__(self):
            self.calls = []

        def call_tool(self, name, arguments):
            self.calls.append((name, arguments))
            return {"content": [{"type": "text", "text": '{"ok": true}'}], "isError": False}

    client = FakeClient()
    executor = McpToolExecutor(client, {
        "name": "remote_search",
        "description": "远端搜索",
        "inputSchema": {"properties": {"query": {"type": "string"}}},
    })
    assert executor.can_handle("请用 remote_search 查询")
    result = await executor.execute("查询记忆")
    assert result["success"] is True
    assert client.calls == [("remote_search", {"query": "查询记忆"})]
