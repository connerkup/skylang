"""Zero-dependency stdlib MCP guardrail server for SkyLang (`skylang mcp`)."""

from skylang.mcp.server import McpServer, run_stdio_server

__all__ = ["McpServer", "run_stdio_server"]
