"""Run a reversible Unreal MCP smoke test through MAC's public gateway."""
from __future__ import annotations

import argparse
import json
import time
import uuid

import httpx

from mac.engine import store
from mac.engine.mcp_policy import (
    McpPolicy, UNREAL_SERVER, UNREAL_WRITE_LOCK,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8420")
    parser.add_argument("--project", required=True)
    args = parser.parse_args()

    actor_name = f"MAC_ACCEPTANCE_{uuid.uuid4().hex[:8]}"
    run_id = f"run_ue_smoke_{uuid.uuid4().hex[:8]}"
    client = httpx.Client(base_url=args.url, timeout=45)
    created = client.post("/api/v2/goals", json={
        "title": "Phase 8 Unreal MCP gateway smoke",
        "brief": "可回滚的临时 Actor 读写和审批验收",
        "project_path": args.project,
        "workspace_mode": "direct",
        "mode": "cautious",
        "auto_plan": False,
    })
    created.raise_for_status()
    goal_id = created.json()["goal"]["id"]
    policy = McpPolicy()
    grant, token = policy.issue_grant(
        goal_id, run_id, UNREAL_SERVER, "write", {
            "allowed_tools": [
                "get_actors_in_level", "get_actor_properties",
                "spawn_actor", "delete_actor",
            ],
            "allowed_resource_prefixes": ["/Game/MAC_Acceptance"],
        })

    def gateway(tool_name: str, arguments: dict) -> httpx.Response:
        return client.post("/api/mcp/gateway/call", json={
            "token": token,
            "server_name": UNREAL_SERVER,
            "tool_name": tool_name,
            "arguments": arguments,
        })

    def approve_pending(tool_name: str) -> str:
        detail = client.get(f"/api/v2/goals/{goal_id}")
        detail.raise_for_status()
        approval = next(
            item for item in reversed(detail.json()["approvals"])
            if item["kind"] == "mcp_write"
            and item["status"] == "pending"
            and item["request"]["tool_name"] == tool_name)
        resolved = client.post(
            f"/api/v2/goals/{goal_id}/approvals/{approval['id']}",
            json={"approved": True, "response": "phase8 smoke approval"})
        resolved.raise_for_status()
        return approval["id"]

    approvals = []
    try:
        initial = gateway("get_actors_in_level", {})
        initial.raise_for_status()

        spawn_args = {
            "name": actor_name,
            "type": "PointLight",
            "location": [0, 0, 300],
            "rotation": [0, 0, 0],
        }
        blocked_spawn = gateway("spawn_actor", spawn_args)
        assert blocked_spawn.status_code == 403, blocked_spawn.text
        assert "等待审批" in blocked_spawn.text
        approvals.append(approve_pending("spawn_actor"))

        spawned = gateway("spawn_actor", spawn_args)
        spawned.raise_for_status()
        actors = gateway("get_actors_in_level", {})
        actors.raise_for_status()
        assert actor_name in actors.text

        blocked_delete = gateway("delete_actor", {"name": actor_name})
        assert blocked_delete.status_code == 403, blocked_delete.text
        assert "等待审批" in blocked_delete.text
        approvals.append(approve_pending("delete_actor"))

        deleted = gateway("delete_actor", {"name": actor_name})
        deleted.raise_for_status()
        final_actors = gateway("get_actors_in_level", {})
        final_actors.raise_for_status()
        assert actor_name not in final_actors.text

        blocker_run = f"run_ue_blocker_{uuid.uuid4().hex[:8]}"
        assert store.acquire_resource_lock(
            UNREAL_WRITE_LOCK, goal_id, blocker_run)
        try:
            readable_while_locked = gateway("get_actors_in_level", {})
            readable_while_locked.raise_for_status()
            blocked_writer = gateway("spawn_actor", spawn_args)
            assert blocked_writer.status_code == 403, blocked_writer.text
            assert "另一个 Agent 正在写入" in blocked_writer.text
        finally:
            store.release_resource_lock(UNREAL_WRITE_LOCK, blocker_run)

        audits = store.query(
            "SELECT tool_name, access, outcome FROM mcp_audit "
            "WHERE goal_id = ? ORDER BY id", (goal_id,))
        assert any(
            row["tool_name"] == "spawn_actor"
            and row["outcome"] == "succeeded"
            for row in audits)
        assert any(
            row["tool_name"] == "delete_actor"
            and row["outcome"] == "succeeded"
            for row in audits)
        assert not store.query(
            "SELECT name FROM resource_locks WHERE holder_run_id = ?",
            (run_id,))

        plan = store.create_plan(goal_id, "Unreal smoke 人工验收", [{
            "title": "确认 PIE 与视觉结果",
            "role": "reviewer",
            "risk": "safe",
            "allowed_paths": [],
            "verification_commands": [],
            "acceptance_criteria": [{
                "type": "pie",
                "instructions": (
                    "在 Unreal Editor 中启动 PIE，确认项目可正常进入运行状态，"
                    "且场景中没有 MAC_ACCEPTANCE_ 前缀的遗留 Actor。"),
            }],
        }], complexity="risky")
        store.update("plans", "id", plan["id"], {
            "status": "approved", "approved_at": time.time(),
        })
        for step in plan["steps"]:
            store.update(
                "steps", "id", step["id"], {"status": "implemented"})
        store.update("goals", "id", goal_id, {"status": "implemented"})
        verification_result = client.post(
            f"/api/v2/goals/{goal_id}/verify")
        verification_result.raise_for_status()
        verification_payload = verification_result.json()
        assert verification_payload["waiting_user"] is True
        manual_verification = next(
            item for item in verification_payload["verifications"]
            if item["criterion_type"] == "pie"
            and item["status"] == "pending")

        print(json.dumps({
            "goal_id": goal_id,
            "run_id": run_id,
            "actor": actor_name,
            "approvals": approvals,
            "audit_events": len(audits),
            "manual_verification_id": manual_verification["id"],
            "status": verification_payload["goal"]["status"],
            "result": "automated_checks_passed",
        }, ensure_ascii=False))
        return 0
    finally:
        policy.revoke(grant["id"])
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
