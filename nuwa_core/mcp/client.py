"""MCP Client：消费外部 MCP Server，并把 tools 映射为统一 Registry 技能

传输层只实现 stdio JSON-RPC（行分隔），不引入官方 SDK。外部 tool 的调用
是结构化参数（JSON Schema），而内核技能调用是文本 query；适配层把 query
填入第一个 string 参数，其余参数用 schema default，这样两套调用模型能
共存。需要完整结构化参数时可通过 `McpClient.call_tool()` 直接调用。
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
from typing import Any, Dict, List, Optional

from ..skills.skill_registry import RegistrySkill

logger = logging.getLogger(__name__)


class McpClient:
    """一个外部 MCP Server 的 stdio 客户端"""

    def __init__(
        self,
        name: str,
        command: str,
        args: Optional[List[str]] = None,
        env: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
        timeout: float = 15.0,
    ):
        self.name = str(name)
        self.command = str(command)
        self.args = [str(a) for a in (args or [])]
        self.timeout = float(timeout)
        self._id = 0
        self._lock = threading.RLock()
        child_env = dict(os.environ)
        if env:
            child_env.update({str(k): str(v) for k, v in env.items()})
        self.proc = subprocess.Popen(
            [self.command, *self.args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env=child_env,
            cwd=cwd,
        )

    def request(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        with self._lock:
            self._id += 1
            req_id = self._id
            message = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                message["params"] = params
            assert self.proc.stdin is not None
            self.proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()

            while True:
                line = self.proc.stdout.readline() if self.proc.stdout else ""
                if not line:
                    raise RuntimeError(f"MCP Server {self.name} 已退出或无响应")
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if msg.get("id") != req_id:
                    continue
                if "error" in msg:
                    error = msg["error"]
                    raise RuntimeError(f"MCP Server {self.name} 返回错误: {error}")
                return dict(msg.get("result") or {})

    def initialize(self) -> None:
        self.request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "nuwa", "version": "0.1.0"},
        })

    def list_tools(self) -> List[Dict[str, Any]]:
        return list(self.request("tools/list").get("tools") or [])

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        return self.request("tools/call", {"name": name, "arguments": arguments})

    def close(self) -> None:
        try:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
        except Exception as e:  # noqa: BLE001 - 关闭不应抛给调用方
            logger.warning("关闭 MCP Server %s 失败: %s", self.name, e)


class McpToolExecutor:
    """把一个 MCP tool 伪装成 AgentSkill，供 Registry/内核统一调用"""

    def __init__(self, client: McpClient, spec: Dict[str, Any]):
        self._client = client
        self._spec = spec
        self.name = str(spec.get("name") or "mcp_tool")
        self.description = str(spec.get("description") or "")
        schema = spec.get("inputSchema") or {}
        properties = schema.get("properties") or {}
        self.keywords = [self.name, self.name.replace("_", " "), *properties.keys()]
        self._schema = schema

    @property
    def skill_info(self) -> Dict[str, Any]:
        return {"name": self.name, "description": self.description}

    def can_handle(self, query: str) -> bool:
        q = (query or "").lower().strip()
        if not q:
            return False
        return self.name.lower() in q or any(
            str(k).lower() in q for k in self.keywords if len(str(k)) > 2
        )

    async def execute(self, query: str, emotion_state: Any = None,
                      memory_context: Any = None) -> Dict[str, Any]:
        arguments = _arguments_from_query(self._schema, query)
        try:
            result = self._client.call_tool(self.name, arguments)
        except Exception as e:  # noqa: BLE001
            return {"success": False, "result": {}, "emotion_update": {},
                    "memory_update": "", "message": f"MCP 工具调用失败: {e}"}
        content = result.get("content") or []
        text = "\n".join(
            str(part.get("text") or "") for part in content if isinstance(part, dict)
        )
        is_error = bool(result.get("isError"))
        return {
            "success": not is_error,
            "result": result,
            "emotion_update": {},
            "memory_update": f"调用 MCP 工具 {self.name}",
            "message": text[:500] or (f"MCP 工具 {self.name} 返回空结果"),
        }


def _arguments_from_query(schema: Dict[str, Any], query: str) -> Dict[str, Any]:
    """把文本 query 映射到结构化参数：优先填第一个 string 参数"""
    properties = schema.get("properties") or {}
    arguments: Dict[str, Any] = {}
    for key, prop in properties.items():
        if prop.get("type") == "string" and "default" not in prop:
            arguments[key] = query
            break
    for key, prop in properties.items():
        if key not in arguments and "default" in prop:
            arguments[key] = prop["default"]
    return arguments


def register_mcp_tools(registry: Any, servers: List[Dict[str, Any]]) -> List[McpClient]:
    """启动配置中的 MCP Server，并把其 tools 注册到统一 Registry

    Args:
        registry: SkillRegistry 实例
        servers: [{"name": ..., "command": ..., "args": [...], "env": {...}}]

    Returns:
        已启动的客户端列表（调用方负责在关停时 close()）
    """
    clients: List[McpClient] = []
    for server in servers or []:
        if not server.get("enabled", True):
            continue
        name = str(server.get("name") or "mcp_server")
        command = server.get("command")
        if not command:
            logger.warning("MCP Server %s 未配置 command，跳过", name)
            continue
        client: Optional[McpClient] = None
        try:
            client = McpClient(
                name, str(command), server.get("args"),
                server.get("env"), server.get("cwd"),
            )
            client.initialize()
            for spec in client.list_tools():
                executor = McpToolExecutor(client, spec)
                registry.register_external(RegistrySkill(
                    name=executor.name,
                    description=executor.description,
                    source="mcp_tool",
                    metadata={
                        "mcp_server": name,
                        "inputSchema": spec.get("inputSchema") or {},
                    },
                    executor=executor,  # type: ignore[arg-type]
                ))
                logger.info("MCP 工具已注册: %s/%s", name, executor.name)
            clients.append(client)
        except Exception as e:  # noqa: BLE001 - 单个 Server 失败不影响内核启动
            logger.warning("MCP Server %s 接入失败: %s", name, e)
            if client is not None:
                client.close()
    return clients
