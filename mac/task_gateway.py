"""Per-run MCP gateway exposed to agents instead of personal global MCPs."""
import os

import httpx
from mcp.server.fastmcp import FastMCP

API = os.environ.get("MAC_API_URL", "http://127.0.0.1:8420")
TOKEN = os.environ.get("MAC_RUN_MCP_TOKEN", "")

gateway = FastMCP("mac-task-gateway")


def _post(tool_name: str, arguments: dict) -> str:
    try:
        response = httpx.post(
            f"{API}/api/mcp/gateway/call",
            timeout=120,
            json={
                "token": TOKEN,
                "server_name": "unrealMCP",
                "tool_name": tool_name,
                "arguments": arguments,
            },
        )
        response.raise_for_status()
        return response.text
    except Exception as exc:
        return f"MAC MCP 网关调用失败：{exc}"


@gateway.tool()
def unreal_list_tools() -> str:
    """列出本次任务通过 MAC 获准使用的 Unreal MCP 工具。"""
    return _post("__list_tools__", {})


@gateway.tool()
def unreal_call(tool_name: str, arguments: dict) -> str:
    """通过 MAC 权限、审计和 UE 单写锁调用 Unreal MCP 工具。"""
    return _post(tool_name, arguments)


if __name__ == "__main__":
    gateway.run()
