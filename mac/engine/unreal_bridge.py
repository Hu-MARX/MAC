"""Short-lived, controlled client for the local Unreal MCP server."""
import asyncio
from datetime import timedelta
import os
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _looks_like_timeout(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError) or "timed out" in str(exc).lower():
        return True
    children = getattr(exc, "exceptions", ())
    return any(_looks_like_timeout(child) for child in children)


def server_parameters() -> StdioServerParameters:
    python_dir = os.environ.get("MAC_UNREAL_MCP_DIR", "").strip()
    if not python_dir:
        raise RuntimeError(
            "未配置 MAC_UNREAL_MCP_DIR（应指向 unreal-mcp/Python）")
    path = Path(python_dir).resolve()
    entry = path / "unreal_mcp_server.py"
    if not entry.is_file():
        raise RuntimeError(f"Unreal MCP 入口不存在：{entry}")
    return StdioServerParameters(
        command=os.environ.get("MAC_UV_COMMAND", "uv"),
        args=[
            "--directory", str(path), "run", "python",
            str(Path(__file__).resolve().parent.parent / "unreal_server_shim.py"),
        ],
        cwd=str(path),
    )


async def list_tools() -> list[dict]:
    try:
        async with asyncio.timeout(20):
            async with stdio_client(server_parameters()) as (read, write):
                async with ClientSession(
                        read, write, read_timeout_seconds=timedelta(seconds=15)
                ) as session:
                    await session.initialize()
                    result = await session.list_tools()
                    return [
                        {
                            "name": tool.name,
                            "description": tool.description or "",
                            "inputSchema": tool.inputSchema,
                        }
                        for tool in result.tools
                    ]
    except Exception as exc:
        if _looks_like_timeout(exc):
            raise RuntimeError("Unreal MCP 工具发现超时") from exc
        raise


async def call_tool(name: str, arguments: dict) -> dict:
    try:
        async with asyncio.timeout(35):
            async with stdio_client(server_parameters()) as (read, write):
                async with ClientSession(
                        read, write, read_timeout_seconds=timedelta(seconds=30)
                ) as session:
                    await session.initialize()
                    result = await session.call_tool(
                        name, arguments,
                        read_timeout_seconds=timedelta(seconds=30))
                    return result.model_dump(mode="json")
    except Exception as exc:
        if _looks_like_timeout(exc):
            raise RuntimeError(f"Unreal MCP 工具调用超时：{name}") from exc
        raise
