"""One diagnostic interface shared by REST, CLI, and the Web UI."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import subprocess

from .. import config
from ..agents import adapter, registry
from . import store, unreal_bridge

_SECRET_PARTS = ("key", "token", "secret", "password", "authorization")


def _commit() -> str:
    try:
        result = subprocess.run(
            [
                "git", "-c",
                f"safe.directory={config.ROOT.as_posix()}",
                "-C", str(config.ROOT),
                "rev-parse", "--short", "HEAD",
            ],
            capture_output=True, text=True, timeout=3, check=False)
        return result.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def runtime_meta() -> dict:
    """Small, dependency-free handshake used before browser mutations."""
    return {
        "version": config.APP_VERSION,
        "protocol_version": config.API_PROTOCOL_VERSION,
        "commit": _commit(),
        "schema_version": store.schema_version(),
    }


def _agents() -> list[dict]:
    result = []
    for row in store.list_agents():
        agent = registry.get_agent(row["id"])
        if not agent:
            continue
        probe = adapter.get_adapter(agent).probe(agent)
        result.append({
            "id": agent["id"],
            "name": agent["name"],
            "kind": probe.kind,
            "available": probe.available,
            "controlled_mcp": probe.controlled_mcp,
            "detail": probe.detail,
        })
    return result


def audit_page(
        *, cursor: int | None = None, limit: int = 25) -> dict:
    """Return one sanitized, stable page ordered newest first."""
    page_size = max(1, min(limit, 100))
    where = "WHERE id < ?" if cursor else ""
    params = (cursor, page_size + 1) if cursor else (page_size + 1,)
    rows = store.query(
        "SELECT id, goal_id, run_id, server_name, tool_name, access, "
        "arguments, outcome, detail, created_at FROM mcp_audit "
        f"{where} ORDER BY id DESC LIMIT ?", params)
    has_more = len(rows) > page_size
    rows = rows[:page_size]
    for row in rows:
        try:
            row["arguments"] = json.loads(row.get("arguments") or "{}")
        except (TypeError, ValueError):
            row["arguments"] = {}
        row["arguments"] = _redact(row["arguments"])
    return {
        "items": rows,
        "has_more": has_more,
        "next_cursor": rows[-1]["id"] if has_more and rows else None,
    }


def _audit_summary() -> dict:
    rows = store.query(
        "SELECT COUNT(*) AS total, MAX(created_at) AS latest_at "
        "FROM mcp_audit")
    row = rows[0] if rows else {}
    return {
        "total": int(row.get("total") or 0),
        "latest_at": row.get("latest_at"),
    }


def _redact(value):
    if isinstance(value, dict):
        return {
            key: (
                "***" if any(part in key.lower() for part in _SECRET_PARTS)
                else _redact(child))
            for key, child in value.items()
        }
    if isinstance(value, list):
        return [_redact(child) for child in value]
    return value


async def snapshot(live: bool = False) -> dict:
    """Return sanitized diagnostics; optional live checks may take seconds."""
    raw_path = os.environ.get("MAC_UNREAL_MCP_DIR", "").strip()
    unreal_path = Path(raw_path).resolve() if raw_path else None
    path_valid = bool(
        unreal_path
        and (unreal_path / "unreal_mcp_server.py").is_file())
    unreal = {
        "configured": bool(raw_path),
        "path": str(unreal_path) if unreal_path else "",
        "path_valid": path_valid,
        "connected": None,
        "tool_count": 0,
        "error": "",
    }
    if live:
        if not path_valid:
            unreal["connected"] = False
            unreal["error"] = "Unreal MCP 路径未配置或入口不存在"
        else:
            try:
                tools = await unreal_bridge.list_tools()
                unreal["connected"] = True
                unreal["tool_count"] = len(tools)
            except Exception as exc:
                unreal["connected"] = False
                unreal["error"] = str(exc)[:500]

    configured_roles = store.get_roles()
    roles = {role: configured_roles.get(role, "") for role in config.ROLES}
    locks = store.query(
        "SELECT name, holder_run_id, goal_id, acquired_at "
        "FROM resource_locks ORDER BY name")
    profiles = store.list_model_profiles(enabled_only=True)
    return {
        "app": {
            **runtime_meta(),
            "python": platform.python_version(),
            "data_dir": str(config.DATA_DIR.resolve()),
            "database": str(config.DB_PATH.resolve()),
        },
        "unreal": unreal,
        "roles": roles,
        "agents": _agents(),
        "models": [{
            "id": profile["id"],
            "provider": profile.get("provider", ""),
            "model": profile.get("model", ""),
            "roles": profile.get("roles", []),
            "enabled": profile.get("enabled", False),
        } for profile in profiles],
        "resource_locks": locks,
        "audit_summary": _audit_summary(),
    }
