"""Compatibility launcher for unreal-mcp's eager persistent connection.

The upstream server connects during its MCP lifespan, while every tool also
reconnects per command. Some Unreal plugin builds process one client at a time,
so the eager idle connection can block the real command connection. Keep the
upstream tool implementations, but make connection creation lazy.
"""
import sys
from pathlib import Path

# When Python executes this shim by absolute path, sys.path[0] is MAC rather
# than unreal-mcp/Python even though uv set the working directory.
sys.path.insert(0, str(Path.cwd()))

import unreal_mcp_server as upstream


def _lazy_connection():
    if upstream._unreal_connection is None:
        upstream._unreal_connection = upstream.UnrealConnection()
    return upstream._unreal_connection


upstream.get_unreal_connection = _lazy_connection


if __name__ == "__main__":
    upstream.mcp.run(transport="stdio")
