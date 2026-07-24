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
    from mac.engine import unreal_bridge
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
    assert store.get("runs", "id", "run_restart")["status"] == "failed"
    assert not store.query(
        "SELECT * FROM resource_locks WHERE holder_run_id = ?",
        ("run_restart",))
