import asyncio
import sys
import time
from pathlib import Path

import httpx
import pytest

from mac import config


@pytest.fixture()
def app():
    # config 已被 conftest 隔离到 tmp_path；在此之后才创建 app
    from mac.main import create_app
    return create_app()


def seed_fake():
    from mac.agents import registry
    from mac.engine import store
    tests = Path(__file__).resolve().parent
    registry.add_agent("fake_master", "FM", sys.executable,
                       [str(tests / "fake_master.py"), "--prompt", "{prompt}"])
    registry.add_agent("fake_executor", "FE", sys.executable,
                       [str(tests / "fake_agent.py"), "--role", "executor",
                        "--prompt", "{prompt}"])
    registry.add_agent("fake_reviewer", "FR", sys.executable,
                       [str(tests / "fake_agent.py"), "--role", "reviewer",
                        "--prompt", "{prompt}"])


def test_api_flow(app):
    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport,
                                     base_url="http://test") as client:
            seed_fake()
            # 角色绑定
            for role, agent in (("master", "fake_master"),
                                ("executor", "fake_executor"),
                                ("reviewer", "fake_reviewer")):
                r = await client.put(f"/api/roles/{role}",
                                     json={"agent_id": agent})
                assert r.status_code == 200, r.text

            r = await client.get("/api/agents")
            ids = {a["id"] for a in r.json()}
            assert {"fake_master", "fake_executor", "fake_reviewer"} <= ids

            # 创建目标并等待完成
            r = await client.post("/api/goals",
                                  json={"title": "API 测试", "brief": "全流程"})
            assert r.status_code == 200, r.text
            goal_id = r.json()["id"]

            for _ in range(600):
                await asyncio.sleep(0.1)
                r = await client.get(f"/api/goals/{goal_id}")
                detail = r.json()
                if detail["goal"]["status"] in ("done", "failed", "stopped", "paused"):
                    break
            assert detail["goal"]["status"] == "done", detail["goal"]["summary"]
            assert detail["plan"].startswith("# 计划")
            assert len(detail["runs"]) >= 4
            assert any(d["kind"] == "finish" for d in detail["decisions"])

            # 日志接口
            run_id = detail["runs"][0]["id"]
            r = await client.get(f"/api/runs/{run_id}/log")
            assert r.status_code == 200

            # 控制接口对已完成目标安全调用
            assert (await client.post(f"/api/goals/{goal_id}/stop")).status_code == 200
    asyncio.run(asyncio.wait_for(main(), timeout=60))


def test_task_scoped_mcp_gateway(app, monkeypatch):
    from mac.engine import store, unreal_bridge
    from mac.engine.mcp_policy import McpPolicy, UNREAL_SERVER

    async def fake_list_tools():
        return [
            {"name": "get_actors_in_level", "description": "", "inputSchema": {}},
            {"name": "spawn_actor", "description": "", "inputSchema": {}},
        ]

    async def fake_call_tool(name, arguments):
        return {"name": name, "arguments": arguments}

    monkeypatch.setattr(unreal_bridge, "list_tools", fake_list_tools)
    monkeypatch.setattr(unreal_bridge, "call_tool", fake_call_tool)

    async def main():
        policy = McpPolicy()
        _, token = policy.issue_grant(
            "goal_gateway", "run_gateway", UNREAL_SERVER, "read",
            {"allowed_tools": ["__list_tools__", "get_actors_in_level"]})
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            listed = await client.post("/api/mcp/gateway/call", json={
                "token": token, "server_name": UNREAL_SERVER,
                "tool_name": "__list_tools__", "arguments": {},
            })
            assert listed.status_code == 200
            assert [t["name"] for t in listed.json()["tools"]] == [
                "get_actors_in_level"]

            denied = await client.post("/api/mcp/gateway/call", json={
                "token": token, "server_name": UNREAL_SERVER,
                "tool_name": "spawn_actor", "arguments": {},
            })
            assert denied.status_code == 403
            assert "工具未获授权" in denied.json()["detail"]
            assert store.approvals_of_goal("goal_gateway") == []
    asyncio.run(main())


def test_model_profiles_are_exposed_without_credentials(app):
    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            response = await client.get("/api/model-profiles")
            assert response.status_code == 200
            profiles = {item["id"]: item for item in response.json()}
            assert profiles["hermes-ark-glm52"]["model"] == "glm-5.2"
            assert profiles["hermes-ark-minimax-m3"]["cost_rank"] == 1
            assert all("api_key" not in item for item in profiles.values())
    asyncio.run(main())


def test_user_can_create_update_and_delete_model_profile(app):
    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            seed_fake()
            body = {
                "name": "Fast coding model",
                "agent_id": "fake_executor",
                "provider": "example-provider",
                "model": "fast-code-v1",
                "roles": ["executor"],
                "quality_rank": 3,
                "cost_rank": 1,
                "description": "Fast and inexpensive for bounded changes.",
                "enabled": True,
            }
            created = await client.post("/api/model-profiles", json=body)
            assert created.status_code == 200, created.text
            profile = created.json()
            assert profile["id"].startswith("profile_")
            assert profile["description"] == body["description"]

            body["description"] = "Updated performance description."
            body["quality_rank"] = 4
            updated = await client.put(
                f"/api/model-profiles/{profile['id']}", json=body)
            assert updated.status_code == 200, updated.text
            assert updated.json()["quality_rank"] == 4

            deleted = await client.delete(
                f"/api/model-profiles/{profile['id']}")
            assert deleted.status_code == 200
            assert (await client.get("/api/model-profiles")).status_code == 200
            assert not store.get_model_profile(profile["id"])
    from mac.engine import store
    asyncio.run(main())


def test_builtin_model_profile_can_be_disabled_but_not_deleted(app):
    from mac.agents import registry
    from mac.engine import model_router
    if not registry.get_agent("hermes"):
        registry.add_agent("hermes", "Hermes", sys.executable, [])
    model_router.seed_builtin_profiles()

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            response = await client.delete(
                "/api/model-profiles/hermes-ark-glm52")
            assert response.status_code == 409
    asyncio.run(main())


def test_restart_marks_interrupted_runs_and_releases_locks():
    from mac.engine import store
    from mac.main import create_app

    store.insert("goals", {
        "id": "goal_restart", "title": "restart", "brief": "",
        "status": "running", "workspace": "/tmp/restart",
        "tick_count": 0, "summary": "", "created_at": time.time(),
    })
    store.insert("runs", {
        "id": "run_restart", "goal_id": "goal_restart",
        "role": "executor", "agent_id": "codex", "title": "run",
        "prompt": "", "status": "running", "created_at": time.time(),
        "parent_run_id": None,
    })
    assert store.acquire_resource_lock(
        "unreal-editor:write", "goal_restart", "run_restart")
    create_app()
    recovered = store.get("runs", "id", "run_restart")
    assert recovered["status"] == "interrupted"
    assert recovered["failure_type"] == "service_interrupted"
    assert not store.query(
        "SELECT * FROM resource_locks WHERE holder_run_id = ?",
        ("run_restart",))


def test_v2_goal_plan_approval_and_verification(app, tmp_path):
    from mac.engine import store

    repo = tmp_path / "project"
    repo.mkdir()
    import subprocess
    for args in (
        ("init",),
        ("config", "user.name", "Test"),
        ("config", "user.email", "test@example.invalid"),
    ):
        subprocess.run(["git", *args], cwd=repo, check=True,
                       capture_output=True)
    (repo / "base.txt").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "base.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True,
                   capture_output=True)

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            created = await client.post("/api/v2/goals", json={
                "title": "structured task", "project_path": str(repo),
                "mode": "cautious", "workspace_mode": "worktree",
                "auto_plan": False,
            })
            assert created.status_code == 200, created.text
            detail = created.json()
            goal_id = detail["goal"]["id"]
            workspace = Path(detail["goal"]["workspace"])
            assert detail["goal"]["status"] == "planning"
            assert workspace != repo

            planned = await client.post(f"/api/v2/goals/{goal_id}/plan", json={
                "summary": "create output",
                "steps": [{
                    "title": "create",
                    "allowed_paths": ["result.txt"],
                    "acceptance_criteria": [
                        {"type": "file_exists", "path": "result.txt"},
                    ],
                }],
            })
            assert planned.status_code == 200, planned.text
            approval_id = planned.json()["approval"]["id"]

            approved = await client.post(
                f"/api/v2/goals/{goal_id}/approvals/{approval_id}",
                json={"approved": True})
            assert approved.json()["goal"]["status"] == "executing"

            (workspace / "result.txt").write_text("done", encoding="utf-8")
            implemented = await client.post(
                f"/api/v2/goals/{goal_id}/implemented")
            assert implemented.json()["goal"]["status"] == "implemented"
            verified = await client.post(f"/api/v2/goals/{goal_id}/verify")
            assert verified.status_code == 200, verified.text
            assert verified.json()["goal"]["status"] == "awaiting_acceptance"
            accepted = await client.post(f"/api/v2/goals/{goal_id}/accept")
            assert accepted.json()["goal"]["status"] == "accepted"
            repeated = await client.post(f"/api/v2/goals/{goal_id}/accept")
            assert repeated.status_code == 200, repeated.text
            assert repeated.json()["goal"]["status"] == "accepted"
            transitions = [
                item for item in store.decisions_of_goal(goal_id)
                if item["kind"] == "state"
                and '"to": "accepted"' in item["content"]
            ]
            assert len(transitions) == 1
    asyncio.run(main())


def test_v2_accept_missing_goal_is_not_found(app):
    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            response = await client.post("/api/v2/goals/missing/accept")
            assert response.status_code == 404
            assert response.json()["detail"] == "goal not found"

    asyncio.run(main())


def test_v2_pending_plan_can_be_revised_without_cancelling_goal(app, tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            created = await client.post("/api/v2/goals", json={
                "title": "revise pending plan",
                "project_path": str(repo),
                "mode": "cautious",
                "workspace_mode": "direct",
                "auto_plan": False,
            })
            assert created.status_code == 200, created.text
            goal_id = created.json()["goal"]["id"]

            first = await client.post(f"/api/v2/goals/{goal_id}/plan", json={
                "summary": "first draft",
                "steps": [{"title": "incorrect step"}],
            })
            assert first.status_code == 200, first.text
            first_plan = first.json()["plan"]
            first_approval = first.json()["approval"]

            revised = await client.post(
                f"/api/v2/goals/{goal_id}/plan/revise", json={
                    "summary": "corrected before approval",
                    "steps": [{
                        "title": "corrected step",
                        "risk": "important",
                    }],
                })
            assert revised.status_code == 200, revised.text
            detail = revised.json()
            assert detail["goal"]["status"] == "awaiting_plan_approval"
            assert detail["plan"]["version"] == first_plan["version"] + 1
            assert detail["plan"]["summary"] == "corrected before approval"

            approvals = {item["id"]: item for item in detail["approvals"]}
            assert approvals[first_approval["id"]]["status"] == "rejected"
            pending = [
                item for item in detail["approvals"]
                if item["kind"] == "plan_revision"
                and item["status"] == "pending"
            ]
            assert len(pending) == 1

            from mac.engine import store
            old_plan = store.get("plans", "id", first_plan["id"])
            assert old_plan["status"] == "superseded"

    asyncio.run(main())


def test_v2_resume_converges_completed_paused_goal_without_agent_call(
        app, tmp_path):
    from mac.engine import store

    repo = tmp_path / "project"
    repo.mkdir()

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            created = await client.post("/api/v2/goals", json={
                "title": "resume local convergence",
                "project_path": str(repo),
                "workspace_mode": "direct",
                "auto_plan": False,
            })
            goal_id = created.json()["goal"]["id"]
            plan = store.create_plan(
                goal_id, "already implemented", [{
                    "title": "completed",
                    "acceptance_criteria": [],
                    "verification_commands": [],
                }])
            store.update("plans", "id", plan["id"], {"status": "approved"})
            for step in plan["steps"]:
                store.update(
                    "steps", "id", step["id"], {"status": "implemented"})
            store.update("goals", "id", goal_id, {"status": "paused"})

            resumed = await client.post(f"/api/v2/goals/{goal_id}/resume")
            assert resumed.status_code == 200, resumed.text

            for _ in range(50):
                await asyncio.sleep(0.02)
                detail = (
                    await client.get(f"/api/v2/goals/{goal_id}")).json()
                if detail["goal"]["status"] == "awaiting_acceptance":
                    break
            assert detail["goal"]["status"] == "awaiting_acceptance"
            assert detail["runs"] == []

    asyncio.run(main())


def test_v2_budget_increase_requires_approval_and_is_audited(app, tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            created = await client.post("/api/v2/goals", json={
                "title": "budget approval",
                "project_path": str(repo),
                "workspace_mode": "direct",
                "auto_plan": False,
                "max_tokens": 100,
            })
            goal_id = created.json()["goal"]["id"]

            requested = await client.post(
                f"/api/v2/goals/{goal_id}/budget/request", json={
                    "max_tokens": 200,
                    "reason": "continue bounded verification",
                })
            assert requested.status_code == 200, requested.text
            request_detail = requested.json()
            assert request_detail["goal"]["max_tokens"] == 100
            approval = next(
                item for item in request_detail["approvals"]
                if item["kind"] == "budget" and item["status"] == "pending")

            approved = await client.post(
                f"/api/v2/goals/{goal_id}/approvals/{approval['id']}",
                json={"approved": True, "response": "approved once"})
            assert approved.status_code == 200, approved.text
            assert approved.json()["goal"]["max_tokens"] == 200

            repeated = await client.post(
                f"/api/v2/goals/{goal_id}/approvals/{approval['id']}",
                json={"approved": True, "response": "duplicate delivery"})
            assert repeated.status_code == 200, repeated.text
            assert repeated.json()["goal"]["max_tokens"] == 200

            public = (
                await client.get(f"/api/goals/{goal_id}")).json()
            changes = [
                item for item in public["decisions"]
                if item["kind"] == "budget_change"
            ]
            assert len(changes) == 1
            assert any(
                item["kind"] == "budget_change"
                and "100" in item["content"]
                and "200" in item["content"]
                for item in public["decisions"])

    asyncio.run(main())


def test_v2_plan_rejects_flattened_verification_command_at_submission(
        app, tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            created = await client.post("/api/v2/goals", json={
                "title": "reject malformed verification command",
                "project_path": str(repo),
                "workspace_mode": "direct",
                "auto_plan": False,
            })
            goal_id = created.json()["goal"]["id"]

            submitted = await client.post(
                f"/api/v2/goals/{goal_id}/plan", json={
                    "summary": "malformed PowerShell fixture",
                    "steps": [{
                        "title": "verify",
                        "verification_commands": [
                            "python", "-m", "pytest", "-q",
                        ],
                    }],
                })

            assert submitted.status_code == 400
            assert submitted.json()["detail"] == (
                "verification_commands must be a list of non-empty "
                "string argv arrays")
            detail = (
                await client.get(f"/api/v2/goals/{goal_id}")).json()
            assert detail["goal"]["status"] == "planning"
            assert detail["plan"] is None

    asyncio.run(main())


def test_v2_manual_verification_resolution_converges_goal_state(
        app, tmp_path):
    from mac.engine import store
    from mac.engine.lifecycle import VerificationEngine

    workspace = tmp_path / "project"
    workspace.mkdir()

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            created = await client.post("/api/v2/goals", json={
                "title": "manual verification convergence",
                "project_path": str(workspace),
                "workspace_mode": "direct",
                "auto_plan": False,
            })
            goal_id = created.json()["goal"]["id"]
            plan = store.create_plan(goal_id, "manual evidence", [{
                "title": "PIE",
                "acceptance_criteria": [{
                    "type": "pie",
                    "instructions": "confirm PIE",
                }],
            }])
            store.update("plans", "id", plan["id"], {
                "status": "approved",
            })
            store.update("goals", "id", goal_id, {
                "status": "implemented",
            })
            waiting = await VerificationEngine().verify_goal(goal_id)
            verification = waiting["verifications"][0]
            assert waiting["goal"]["status"] == "waiting_user"

            resolved = await client.post(
                f"/api/v2/goals/{goal_id}/verifications/"
                f"{verification['id']}",
                json={"passed": True, "response": "PIE passed"})

            assert resolved.status_code == 200, resolved.text
            assert resolved.json()["goal"]["status"] == (
                "awaiting_acceptance")
            evidence = resolved.json()["verifications"]
            assert evidence[-1]["status"] == "passed"
            assert evidence[-1]["output"] == "PIE passed"

            repeated = await client.post(
                f"/api/v2/goals/{goal_id}/verifications/"
                f"{verification['id']}",
                json={"passed": True, "response": "duplicate"})
            assert repeated.status_code == 200
            conflicting = await client.post(
                f"/api/v2/goals/{goal_id}/verifications/"
                f"{verification['id']}",
                json={"passed": False, "response": "late reversal"})
            assert conflicting.status_code == 409
            final = store.get(
                "verifications", "id", verification["id"])
            assert final["status"] == "passed"
            assert final["output"] == "PIE passed"

    asyncio.run(main())


def test_system_status_exposes_live_diagnostics_without_credentials(
        app, tmp_path, monkeypatch):
    from mac.engine import store, unreal_bridge
    from mac.engine.mcp_policy import McpPolicy, UNREAL_SERVER

    unreal_dir = tmp_path / "unreal-mcp"
    unreal_dir.mkdir()
    (unreal_dir / "unreal_mcp_server.py").write_text(
        "# fixture", encoding="utf-8")
    monkeypatch.setenv("MAC_UNREAL_MCP_DIR", str(unreal_dir))

    async def fake_list_tools():
        return [{"name": "get_actors_in_level"}]

    monkeypatch.setattr(unreal_bridge, "list_tools", fake_list_tools)
    grant, _ = McpPolicy().issue_grant(
        "goal_doctor", "run_doctor", UNREAL_SERVER, "read")
    store.add_mcp_audit(
        grant, "get_actor_properties", "read",
        {"name": "Actor", "api_key": "must-not-leak"}, "succeeded")

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            response = await client.get("/api/system/status?live=true")

            assert response.status_code == 200, response.text
            status = response.json()
            assert status["app"]["schema_version"] > 0
            assert status["app"]["commit"]
            assert status["unreal"] == {
                "configured": True,
                "path": str(unreal_dir.resolve()),
                "path_valid": True,
                "connected": True,
                "tool_count": 1,
                "error": "",
            }
            assert set(status["roles"]) == {
                "master", "executor", "reviewer"}
            assert all(
                "api_key" not in agent and "env" not in agent
                for agent in status["agents"])
            assert isinstance(status["resource_locks"], list)
            assert status["audit_summary"]["total"] == 1
            assert "recent_mcp_audit" not in status
            audit = await client.get("/api/system/audit?limit=25")
            assert audit.status_code == 200
            assert audit.json()["items"][0]["arguments"] == {
                "name": "Actor",
                "api_key": "***",
            }

    asyncio.run(main())


def test_system_audit_uses_stable_cursor_pagination(app):
    from mac.engine import store
    from mac.engine.mcp_policy import McpPolicy, UNREAL_SERVER

    grant, _ = McpPolicy().issue_grant(
        "goal_audit_page", "run_audit_page", UNREAL_SERVER, "read")
    for number in range(5):
        store.add_mcp_audit(
            grant, f"tool_{number}", "read",
            {"token": f"secret-{number}", "number": number}, "succeeded")

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            first = (await client.get(
                "/api/system/audit?limit=2")).json()
            assert [item["tool_name"] for item in first["items"]] == [
                "tool_4", "tool_3"]
            assert first["has_more"] is True
            assert first["next_cursor"] == first["items"][-1]["id"]
            assert first["items"][0]["arguments"]["token"] == "***"

            second = (await client.get(
                f"/api/system/audit?limit=2&cursor="
                f"{first['next_cursor']}")).json()
            assert [item["tool_name"] for item in second["items"]] == [
                "tool_2", "tool_1"]
            assert not {
                item["id"] for item in first["items"]
            } & {
                item["id"] for item in second["items"]
            }

    asyncio.run(main())


def test_runtime_meta_exposes_frontend_protocol_version(app):
    from mac import config

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            response = await client.get("/api/meta")

            assert response.status_code == 200
            assert response.json()["protocol_version"] == (
                config.API_PROTOCOL_VERSION)
            assert response.json()["schema_version"] > 0
            assert response.json()["commit"]

    asyncio.run(main())


def test_runtime_control_is_safe_and_restartable(app):
    from mac import config
    from mac.engine import store

    log_path = config.RUNTIME_DIR / "server.log"
    log_path.write_text("boot ok\n", encoding="utf-8")
    restarted = []
    stopped = []
    app.state.request_restart = lambda: restarted.append(True)
    app.state.request_shutdown = lambda: stopped.append(True)

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            runtime = await client.get("/api/system/runtime?tail=20")
            assert runtime.status_code == 200
            assert runtime.json()["log"] == "boot ok"

            store.insert("goals", {
                "id": "goal_active_control", "title": "active",
                "brief": "", "status": "executing",
                "workspace": str(config.WORKSPACES / "active"),
                "tick_count": 0, "summary": "",
                "created_at": time.time(),
            })
            blocked = await client.post(
                "/api/system/restart", json={"force": False})
            assert blocked.status_code == 409
            assert restarted == []

            accepted = await client.post(
                "/api/system/restart", json={"force": True})
            assert accepted.status_code == 202
            assert restarted == [True]

            shutdown = await client.post(
                "/api/system/shutdown", json={"force": True})
            assert shutdown.status_code == 202
            assert stopped == [True]

    asyncio.run(main())


def test_update_api_checks_release_and_blocks_active_tasks(app, monkeypatch):
    from mac.engine import store
    from mac import updater

    release = {
        "current_version": "0.1.0",
        "latest_version": "0.2.0",
        "update_available": True,
        "release_url": "https://github.com/Hu-MARX/MAC/releases/tag/v0.2.0",
        "asset": {
            "name": "MAC-windows.zip",
            "url": "https://example/MAC-windows.zip",
            "sha256": "a" * 64,
        },
    }
    scheduled = []
    monkeypatch.setattr(updater, "check_for_update", lambda: release)
    monkeypatch.setattr(
        updater, "schedule_update",
        lambda manifest: scheduled.append(manifest))

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            checked = await client.get("/api/system/update")
            assert checked.status_code == 200
            assert checked.json() == release

            store.insert("goals", {
                "id": "goal_update_active", "title": "active update",
                "brief": "", "status": "executing",
                "workspace": str(config.WORKSPACES / "update-active"),
                "tick_count": 0, "summary": "",
                "created_at": time.time(),
            })
            blocked = await client.post("/api/system/update", json={})
            assert blocked.status_code == 409
            assert scheduled == []

            store.update(
                "goals", "id", "goal_update_active", {"status": "paused"})
            accepted = await client.post("/api/system/update", json={})
            assert accepted.status_code == 202
            assert scheduled == [release]

    asyncio.run(main())
