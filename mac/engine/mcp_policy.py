"""Task-scoped MCP authorization, audit, and single-writer enforcement."""
from dataclasses import dataclass
import hashlib
import hmac
import json
import secrets

from . import store

UNREAL_SERVER = "unrealMCP"
UNREAL_WRITE_LOCK = "unreal-editor:write"


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Authorization:
    grant: dict
    tool_name: str
    access: str
    lock_acquired: bool = False


class McpPolicy:
    """Enforces grants independently of what an agent can see in its UI."""

    def issue_grant(self, goal_id: str, run_id: str, server_name: str,
                    access: str = "read", scope: dict | None = None) -> tuple[dict, str]:
        token = secrets.token_urlsafe(32)
        grant = store.create_mcp_grant(
            goal_id, run_id, server_name, access, scope or {}, _token_hash(token))
        return grant, token

    def revoke(self, grant_id: str) -> None:
        store.revoke_mcp_grant(grant_id)

    def authorize(self, token: str, server_name: str, tool_name: str,
                  access: str, arguments: dict,
                  write_approved: bool = False) -> Authorization:
        grant = self.validate_scope(
            token, server_name, tool_name, access, arguments)
        if (access == "write" and grant["access"] != "write"
                and not write_approved):
            self._audit(grant, tool_name, access, arguments, "denied", "只读授权")
            raise PermissionError("当前 Run 只有只读 MCP 权限")

        locked = False
        if server_name == UNREAL_SERVER and access == "write":
            locked = store.acquire_resource_lock(
                UNREAL_WRITE_LOCK, grant["goal_id"], grant["run_id"])
            if not locked:
                self._audit(grant, tool_name, access, arguments, "denied", "UE 写锁被占用")
                raise PermissionError("另一个 Agent 正在写入当前 Unreal Editor 会话")

        self._audit(grant, tool_name, access, arguments, "allowed")
        return Authorization(grant, tool_name, access, locked)

    def validate_scope(self, token: str, server_name: str, tool_name: str,
                       access: str, arguments: dict) -> dict:
        """Reject invalid grants and scope before creating an approval."""
        if not token:
            raise PermissionError("缺少任务级 MCP 令牌")
        grant = store.active_mcp_grant(_token_hash(token), server_name)
        if grant is None:
            raise PermissionError("MCP 授权不存在或已撤销")
        if not hmac.compare_digest(grant["token_hash"], _token_hash(token)):
            raise PermissionError("MCP 令牌无效")
        allowed = set(grant["scope"].get("allowed_tools") or [])
        if allowed and tool_name not in allowed:
            self._audit(grant, tool_name, access, arguments, "denied", "工具不在授权范围")
            raise PermissionError(f"工具未获授权：{tool_name}")

        prefixes = tuple(
            grant["scope"].get("allowed_resource_prefixes") or [])
        resources = self._resource_paths(arguments)
        if prefixes and any(
                not any(path.startswith(prefix) for prefix in prefixes)
                for path in resources):
            self._audit(
                grant, tool_name, access, arguments, "denied",
                "资源路径超出授权范围")
            raise PermissionError("Unreal 资源路径超出当前任务授权范围")
        return grant

    def ensure_write_approval(self, token: str, server_name: str,
                              tool_name: str, arguments: dict) -> bool:
        """Apply task mode policy before an Unreal write reaches the bridge."""
        grant = store.active_mcp_grant(_token_hash(token), server_name)
        if grant is None:
            raise PermissionError("MCP 授权不存在或已撤销")
        goal = store.get("goals", "id", grant["goal_id"]) or {}
        mode = goal.get("mode") or "cautious"
        risk = self._write_risk(tool_name)
        from .mode_policy import evaluate
        decision = evaluate(mode, "mcp_write", risk=risk, planned=True)
        if not decision.required:
            return True

        signature = hashlib.sha256(json.dumps(
            arguments, ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode("utf-8")).hexdigest()
        approvals = store.approvals_of_goal(grant["goal_id"])
        matching = [
            item for item in approvals
            if item["kind"] == "mcp_write"
            and item["request"].get("run_id") == grant["run_id"]
            and item["request"].get("tool_name") == tool_name
            and (item["scope"] != "once"
                 or item["request"].get("signature") == signature)
        ]
        approved = next(
            (item for item in reversed(matching)
             if item["status"] == "approved"), None)
        if approved:
            if approved["scope"] == "once":
                store.update("approvals", "id", approved["id"], {
                    "status": "consumed",
                })
            return True
        pending = next(
            (item for item in reversed(matching)
             if item["status"] == "pending"), None)
        if pending is None:
            pending = store.request_approval(
                grant["goal_id"], "mcp_write", {
                    "run_id": grant["run_id"], "server_name": server_name,
                    "tool_name": tool_name, "arguments": arguments,
                    "signature": signature, "risk": risk,
                    "reason": decision.reason,
                }, scope=decision.suggested_scope)
        raise PermissionError(
            f"Unreal 写操作等待审批：{pending['id']}（{decision.reason}）")

    @staticmethod
    def _write_risk(tool_name: str) -> str:
        lowered = tool_name.lower()
        if any(word in lowered for word in (
                "delete", "remove", "destroy", "rename", "overwrite")):
            return "destructive"
        if any(word in lowered for word in ("import", "download", "upload")):
            return "external"
        return "important"

    def complete(self, auth: Authorization, outcome: str,
                 detail: str = "") -> None:
        self._audit(
            auth.grant, auth.tool_name, auth.access, {}, outcome, detail)
        if auth.lock_acquired:
            store.release_resource_lock(
                UNREAL_WRITE_LOCK, auth.grant["run_id"])

    @staticmethod
    def _audit(grant: dict, tool_name: str, access: str, arguments: dict,
               outcome: str, detail: str = "") -> None:
        store.add_mcp_audit(
            grant, tool_name, access, arguments, outcome, detail)

    @staticmethod
    def _resource_paths(value) -> list[str]:
        """Collect Unreal package paths without guessing ordinary labels."""
        found = []
        if isinstance(value, dict):
            for child in value.values():
                found.extend(McpPolicy._resource_paths(child))
        elif isinstance(value, list):
            for child in value:
                found.extend(McpPolicy._resource_paths(child))
        elif isinstance(value, str) and value.startswith("/Game/"):
            found.append(value)
        return found
