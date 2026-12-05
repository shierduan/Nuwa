"""Nuwa MCP Server（stdio JSON-RPC）

只暴露**自身资产**：记忆检索、状态查询、技能目录。每个工具调用都先经
`CapabilityGateway.check_target()` 裁决；被拦截时返回 MCP isError 响应，
不绕过授权模型。未实现外部副作用工具（发消息/执行 shell），避免放大风险。
"""
from __future__ import annotations

import json
import logging
import sys
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "nuwa-mcp", "version": "0.1.0"}

# 工具名 → (资产 ID, 操作, 描述, 输入 schema)
TOOL_SPECS: Dict[str, tuple] = {
    "nuwa_memory_search": (
        "agent.memory", "read",
        "检索 Nuwa 的长期记忆（情绪加权召回）",
        {"type": "object", "properties": {
            "query": {"type": "string", "description": "检索词"},
            "top_k": {"type": "integer", "minimum": 1, "maximum": 50, "default": 5},
        }, "required": ["query"]},
    ),
    "nuwa_state_get": (
        "agent.state", "read",
        "读取 Nuwa 当前状态（17 维契约）与情绪谱",
        {"type": "object", "properties": {}, "required": []},
    ),
    "nuwa_skills_list": (
        "agent.skills", "read",
        "列出已注册技能目录（名称/描述/来源）",
        {"type": "object", "properties": {
            "include_disabled": {"type": "boolean", "default": True},
        }, "required": []},
    ),
}


class NuwaMcpServer:
    """极简 MCP Server：按行读取 JSON-RPC，按行写回响应"""

    def __init__(self, kernel: Any = None, gateway: Any = None):
        self.kernel = kernel
        self.gateway = gateway if gateway is not None else getattr(kernel, "_gateway", None)

    # ------------------------------------------------------------------
    # MCP 协议
    # ------------------------------------------------------------------
    def tool_specs(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": name,
                "description": spec[2],
                "inputSchema": spec[3],
            }
            for name, spec in TOOL_SPECS.items()
        ]

    def handle(self, request: Dict[str, Any]) -> Dict[str, Any]:
        method = str(request.get("method") or "")
        req_id = request.get("id")
        if method == "initialize":
            return self._ok(req_id, {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            })
        if method in ("ping", "notifications/initialized"):
            if req_id is None:
                return {}
            return self._ok(req_id, {})
        if method == "tools/list":
            return self._ok(req_id, {"tools": self.tool_specs()})
        if method == "tools/call":
            params = request.get("params") or {}
            name = str(params.get("name") or "")
            arguments = params.get("arguments") or {}
            return self._ok(req_id, self._call_tool(name, arguments))
        return self._error(req_id, -32601, f"未知方法: {method}")

    def _call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        spec = TOOL_SPECS.get(name)
        if spec is None:
            return self._text_result(f"未知工具: {name}", is_error=True)
        asset_id, operation = spec[0], spec[1]
        if self.gateway is None:
            return self._text_result("能力网关不可用，拒绝执行", is_error=True)
        decision = self.gateway.check_target(asset_id, operation, trigger_source="mcp")
        if not decision.allowed:
            return self._text_result(f"网关拦截: {decision.reason}", is_error=True)
        try:
            payload = self._dispatch(name, arguments or {})
        except Exception as e:  # noqa: BLE001 - 工具异常按 MCP isError 返回
            logger.exception("MCP 工具执行失败: %s", name)
            return self._text_result(f"执行失败: {e}", is_error=True)
        return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}], "isError": False}

    def _dispatch(self, name: str, args: Dict[str, Any]) -> Any:
        kernel = self.kernel
        if kernel is None:
            return {"error": "内核不可用"}
        if name == "nuwa_memory_search":
            query = str(args.get("query") or "")
            try:
                top_k = max(1, min(50, int(args.get("top_k") or 5)))
            except (TypeError, ValueError):
                top_k = 5
            cortex = getattr(kernel, "memory_cortex", None)
            if cortex is None or not hasattr(cortex, "recall_by_emotion"):
                return {"memories": [], "note": "记忆皮层不可用"}
            return {"memories": cortex.recall_by_emotion(query, top_k=top_k)}
        if name == "nuwa_state_get":
            state = getattr(kernel, "state", None)
            if state is None:
                return {"error": "状态不可用"}
            data = state.to_dict() if hasattr(state, "to_dict") else {}
            return {"state": data, "vector_dim": len(state.to_vector()) if hasattr(state, "to_vector") else None}
        if name == "nuwa_skills_list":
            registry = getattr(kernel, "skill_registry", None)
            if registry is None:
                return {"skills": []}
            return {"skills": registry.list_catalog(
                include_disabled=bool(args.get("include_disabled", True))
            )}
        return {"error": f"未实现的工具: {name}"}

    # ------------------------------------------------------------------
    @staticmethod
    def _ok(req_id: Any, result: Any) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _error(req_id: Any, code: int, message: str) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": code, "message": message}}

    @staticmethod
    def _text_result(text: str, is_error: bool = False) -> Dict[str, Any]:
        return {"content": [{"type": "text", "text": text}], "isError": is_error}

    def serve(self, stdin: Any = None, stdout: Any = None) -> None:
        """按行处理 JSON-RPC 请求（供 stdio 传输调用）"""
        inp = stdin if stdin is not None else sys.stdin
        out = stdout if stdout is not None else sys.stdout
        for line in inp:
            line = line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except json.JSONDecodeError as e:
                out.write(json.dumps(self._error(None, -32700, str(e)), ensure_ascii=False) + "\n")
                out.flush()
                continue
            response = self.handle(request)
            if not response:
                continue
            out.write(json.dumps(response, ensure_ascii=False) + "\n")
            out.flush()


def serve(kernel: Any = None, gateway: Any = None) -> None:
    """CLI 入口：python -m nuwa_core.mcp.server"""
    NuwaMcpServer(kernel, gateway).serve()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    serve()
