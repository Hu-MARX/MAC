import asyncio
import time

from mac.engine import lifecycle, store
from mac.engine.structured import StructuredOrchestrator


class FakeDispatcher:
    async def wait(self, run_id):
        return {
            "id": run_id, "status": "done", "exit_code": 0,
            "result": "MAC_REVIEW: PASS",
        }


class FakeOrchestrator:
    def __init__(self, plan_output):
        self.plan_output = plan_output
        self.disp = FakeDispatcher()
        self.dispatched = []

    async def _invoke_master(self, goal, prompt, tick):
        assert "复杂度路由" in prompt
        return self.plan_output

    def _get_executor_pool_agents(self):
        return [{"id": "exec1", "name": "Executor", "cli": "fake"}]

    def _resolve_agent(self, role):
        mapping = {
            "master": {"id": "master", "cli": "fake"},
            "executor": {"id": "exec1", "cli": "fake"},
            "reviewer": {"id": "review1", "cli": "fake"},
        }
        return mapping.get(role)

    async def _dispatch(self, goal, role, title, prompt, parent, agent_id=""):
        run_id = f"run_{len(self.dispatched) + 1}"
        self.dispatched.append((role, title, agent_id, prompt))
        return {"id": run_id}


def insert_goal(tmp_path, status="planning"):
    store.insert("goals", {
        "id": "g_struct", "title": "结构化任务", "brief": "修改并审查",
        "status": status, "workspace": str(tmp_path),
        "tick_count": 0, "summary": "", "created_at": time.time(),
        "mode": "automatic", "max_attempts": 3, "max_parallel": 2,
    })


def test_master_plan_is_normalized_and_requires_approval(tmp_path):
    insert_goal(tmp_path)
    output = """```json
{"summary":"实施与审查","complexity":"risky","steps":[
 {"title":"实现","description":"完成实现","role":"executor","risk":"safe"}
]}
```"""
    runner = StructuredOrchestrator(FakeOrchestrator(output))

    asyncio.run(runner.generate_plan("g_struct"))

    goal = store.get("goals", "id", "g_struct")
    plan = store.plan_detail("g_struct")
    assert goal["status"] == "awaiting_plan_approval"
    assert plan["complexity"] == "risky"
    assert [step["role"] for step in plan["steps"]] == [
        "executor", "reviewer"]
    assert store.approvals_of_goal("g_struct")[0]["kind"] == "plan"


def test_approved_plan_executes_and_enters_acceptance(tmp_path):
    insert_goal(tmp_path)
    fake = FakeOrchestrator("""{"summary":"完成","complexity":"risky","steps":[
      {"title":"实现","description":"实现需求","role":"executor","risk":"safe"}
    ]}""")
    runner = StructuredOrchestrator(fake)
    asyncio.run(runner.generate_plan("g_struct"))
    approval = store.approvals_of_goal("g_struct")[0]
    lifecycle.approve_plan("g_struct", approval["id"])

    asyncio.run(runner.execute("g_struct"))

    assert store.get("goals", "id", "g_struct")["status"] == "awaiting_acceptance"
    assert store.plan_detail("g_struct")["steps"][0]["status"] == "verified"
    assert [item[0] for item in fake.dispatched] == ["executor", "reviewer"]
    reviewer = [
        item for item in store.verifications_of_goal("g_struct")
        if item["criterion_type"] == "reviewer"]
    assert reviewer[0]["status"] == "passed"
