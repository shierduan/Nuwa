"""MCP（Model Context Protocol）接入

- `server`：把 Nuwa 的记忆/状态/技能能力暴露为 MCP tools（stdio JSON-RPC）
- `client`：消费外部 MCP Server，并把其 tools 映射为统一 Registry 技能

两侧都经过能力网关裁决，与技能执行共用同一套资产/风险/授权模型。
"""
from .server import NuwaMcpServer
from .client import McpClient, register_mcp_tools

__all__ = ["NuwaMcpServer", "McpClient", "register_mcp_tools"]
