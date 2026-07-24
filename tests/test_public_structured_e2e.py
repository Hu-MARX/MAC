import asyncio
import json
import subprocess
import sys
from pathlib import Path

import httpx


def test_public_api_exposes_complete_orchestration_evidence(tmp_path):
    from mac.main import create_app

    app = create_app()
    script = str(Path(__file__).with_name("fake_structured_cli.py"))
    repository = tmp_path / "repository"
    repository.mkdir()
    for args in (
            ("init", "-b", "main"),
            ("config", "user.name", "MAC E2E"),
            ("config", "user.email", "mac-e2e@example.invalid")):
        subprocess.run(
            ["git", *args], cwd=repository, check=True,
            capture_output=True)
    (repository / "README.md").write_text(
        "# public e2e\n", encoding="utf-8")
    subprocess.run(
        ["git", "add", "README.md"], cwd=repository, check=True)
    subprocess.run(
        ["git", "commit", "-m", "baseline"], cwd=repository,
        check=True, capture_output=True)

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
                transport=transport, base_url="http://test") as client:
            async def add_agent(name, role):
                response = await client.post("/api/agents", json={
                    "name": name, "cli": sys.executable,
                    "args": [
                        script, "--role", role, "--prompt", "{prompt}",
                        "--usage", "{usage}",
                    ],
                    "format": "hermes",
                })
                assert response.status_code == 200
                return response.json()["id"]

            master_id = await add_agent("Structured Master", "master")
            executor_id = await add_agent("Structured Executor", "executor")
            reviewer_id = await add_agent("Structured Reviewer", "reviewer")
            await client.put(
                f"/api/roles/master", json={"agent_id": master_id})
            await client.put(
                f"/api/roles/reviewer", json={"agent_id": reviewer_id})
            await client.post(f"/api/executor-pool/{executor_id}")
            for profile_id, quality, cost in (
                    ("fake-master-cheap", 3, 1),
                    ("fake-master-strong", 5, 3)):
                master_profile = await client.put(
                    f"/api/model-profiles/{profile_id}", json={
                        "name": profile_id,
                        "agent_id": master_id,
                        "provider": "fake-provider",
                        "model": profile_id,
                        "roles": ["master"],
                        "quality_rank": quality,
                        "cost_rank": cost,
                    })
                assert master_profile.status_code == 200
            profile = await client.put(
                "/api/model-profiles/fake-code-profile", json={
                    "name": "Fake Code Profile",
                    "agent_id": executor_id,
                    "provider": "fake-provider",
                    "model": "fake-code-model",
                    "roles": ["executor"],
                    "quality_rank": 5,
                    "cost_rank": 2,
                })
            assert profile.status_code == 200

            created = await client.post("/api/v2/goals", json={
                "title": "公开接口完整编排验收",
                "brief": "实现带类型边界检查的加法函数和测试",
                "mode": "automatic",
                "cost_profile": "balanced",
                "project_path": str(repository),
                "workspace_mode": "worktree",
            })
            assert created.status_code == 200
            goal_id = created.json()["goal"]["id"]

            for _ in range(300):
                await asyncio.sleep(0.05)
                detail = (
                    await client.get(f"/api/v2/goals/{goal_id}")).json()
                if detail["goal"]["status"] == "awaiting_plan_approval":
                    break
            assert detail["goal"]["status"] == "awaiting_plan_approval", (
                json.dumps({
                    "v2": detail,
                    "legacy": (
                        await client.get(f"/api/goals/{goal_id}")).json(),
                }, ensure_ascii=False, indent=2))
            approval = next(
                item for item in detail["approvals"]
                if item["kind"] == "plan" and item["status"] == "pending")
            approved = await client.post(
                f"/api/v2/goals/{goal_id}/approvals/{approval['id']}",
                json={"approved": True, "response": "e2e approval"})
            assert approved.status_code == 200
            approved_detail = approved.json()
            step_approval = next(
                (item for item in approved_detail["approvals"]
                 if item["kind"] == "step"
                 and item["status"] == "pending"), None)
            assert step_approval is not None
            step_approved = await client.post(
                f"/api/v2/goals/{goal_id}/approvals/"
                f"{step_approval['id']}",
                json={"approved": True, "response": "important step approval"})
            assert step_approved.status_code == 200

            for _ in range(600):
                await asyncio.sleep(0.05)
                detail = (
                    await client.get(f"/api/v2/goals/{goal_id}")).json()
                if detail["goal"]["status"] in (
                        "awaiting_acceptance", "implemented",
                        "blocked", "failed"):
                    break
            public_debug = (
                await client.get(f"/api/goals/{goal_id}")).json()
            assert detail["goal"]["status"] == "awaiting_acceptance", (
                json.dumps({
                    "v2": detail, "legacy": public_debug,
                }, ensure_ascii=False, indent=2))
            assert detail["runs"]
            master_run = next(
                run for run in detail["runs"] if run["role"] == "master")
            assert master_run["model_profile_id"] == "fake-master-cheap"
            assert "低成本" in master_run["selection_reason"]
            assert master_run["max_turns"] == 4
            assert master_run["max_output_tokens"] == 4096
            assert master_run["token_budget"] == 20_000
            executor_run = next(
                run for run in detail["runs"] if run["role"] == "executor")
            assert executor_run["provider"] == "fake-provider"
            assert executor_run["model"] == "fake-observed-model"
            assert executor_run["model_profile_id"] == "fake-code-profile"
            assert executor_run["selection_reason"] == "测试显式模型路由"
            assert executor_run["api_calls"] == 3
            assert executor_run["tokens_total"] == 2220
            assert executor_run["tokens_cache_read"] == 700
            assert executor_run["tokens_cache_write"] == 20
            assert executor_run["tokens_reasoning"] == 30
            assert executor_run["prompt_chars"] > 0
            assert 0 < executor_run["context_chars"] <= executor_run["prompt_chars"]
            assert executor_run["max_turns"] == 10
            assert executor_run["max_output_tokens"] == 6144
            assert executor_run["token_budget"] == 60_000
            assert executor_run["tool_profile"] == "executor-write"
            assert executor_run["budget_outcome"] == "within_budget"
            assert executor_run["context_meta"]["version"] == 2
            assert executor_run["context_meta"]["role"] == "executor"
            reviewer_run = next(
                run for run in detail["runs"] if run["role"] == "reviewer")
            assert reviewer_run["max_turns"] == 6
            assert reviewer_run["max_output_tokens"] == 4096
            assert reviewer_run["token_budget"] == 25_000
            assert reviewer_run["context_meta"]["role"] == "reviewer"
            assert "git_diff" in reviewer_run["context_meta"]["included"]
            assert "untracked_files" in reviewer_run["context_meta"]["included"]
            assert not (Path(detail["goal"]["workspace"]) / "logs").exists()
            assert detail["budget"]["api_calls"] == 9
            assert detail["budget"]["output_tokens"] == 900
            assert detail["budget"]["cache_read_tokens"] == 2100
            assert detail["budget"]["direct_tokens"] == 4560
            run_log = await client.get(
                f"/api/runs/{executor_run['id']}/log")
            assert run_log.status_code == 200
            assert run_log.json()["log"].strip()
            assert all(
                item["status"] == "passed"
                for item in detail["verifications"])
            scope = next(
                item for item in detail["verifications"]
                if item["criterion_type"] == "git_diff_scope")
            assert set(scope["evidence"]["files"]) == {
                "result.py", "test_result.py"}
            accepted = await client.post(f"/api/v2/goals/{goal_id}/accept")
            assert accepted.json()["goal"]["status"] == "accepted"

    asyncio.run(asyncio.wait_for(scenario(), timeout=60))
