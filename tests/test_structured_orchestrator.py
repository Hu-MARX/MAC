import asyncio
import time

from mac.engine import lifecycle, store
from mac.engine.structured import StructuredOrchestrator


class FakeDispatcher:
    async def wait(self, run_id):
        return {
            "id": run_id, "status": "done", "exit_code": 0,
            "result": (
                '{"verdict":"PASS","blocking_issues":[],"warnings":[],'
                '"evidence_checked":["diff"],"needs_more_context":false}'),
        }


class SequenceDispatcher:
    def __init__(self):
        self.results = [
            {"status": "done", "result": "实现完成", "exit_code": 0},
            {"status": "done", "result": "MAC_REVIEW: FAIL\n缺少边界检查",
             "exit_code": 0},
            {"status": "done", "result": "已补充边界检查", "exit_code": 0},
            {"status": "done", "result": "MAC_REVIEW: PASS", "exit_code": 0},
        ]

    async def wait(self, run_id):
        return {"id": run_id, **self.results.pop(0)}


class FakeOrchestrator:
    def __init__(self, plan_output):
        self.plan_output = plan_output
        self.disp = FakeDispatcher()
        self.dispatched = []

    async def _invoke_master(
            self, goal, prompt, tick, model_profile_id="",
            selection_reason="", risk="safe"):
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

    async def _dispatch(self, goal, role, title, prompt, parent, agent_id="",
                        model_profile_id="", selection_reason="", risk="safe",
                        context_meta=None):
        run_id = f"run_{len(self.dispatched) + 1}"
        self.dispatched.append(
            (role, title, agent_id, prompt, model_profile_id, selection_reason))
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


def test_automatic_evidence_removes_redundant_manual_criterion(tmp_path):
    insert_goal(tmp_path)
    output = """{"summary":"实现并审查","complexity":"risky","steps":[
      {"title":"实现","description":"实现需求","role":"executor","risk":"safe"},
      {"title":"审查","description":"只读审查","role":"reviewer","risk":"safe",
       "verification_commands":[["python","-m","pytest","-q"]],
       "acceptance_criteria":[{"type":"manual"},{"type":"git_diff_scope"}]}
    ]}"""
    runner = StructuredOrchestrator(FakeOrchestrator(output))

    asyncio.run(runner.generate_plan("g_struct"))

    reviewer = store.plan_detail("g_struct")["steps"][1]
    assert reviewer["acceptance_criteria"] == [{"type": "git_diff_scope"}]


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


def test_reviewer_failure_returns_feedback_to_executor(tmp_path):
    insert_goal(tmp_path)
    fake = FakeOrchestrator("""{"summary":"完成","complexity":"risky","steps":[
      {"title":"实现","description":"实现需求","role":"executor","risk":"safe"},
      {"title":"审查","description":"检查实现","role":"reviewer","risk":"safe"}
    ]}""")
    fake.disp = SequenceDispatcher()
    runner = StructuredOrchestrator(fake)
    asyncio.run(runner.generate_plan("g_struct"))
    approval = store.approvals_of_goal("g_struct")[0]
    lifecycle.approve_plan("g_struct", approval["id"])

    asyncio.run(runner.execute("g_struct"))

    assert [item[0] for item in fake.dispatched] == [
        "executor", "reviewer", "executor", "reviewer"]
    assert "Reviewer 反馈" in fake.dispatched[2][3]
    assert store.get("goals", "id", "g_struct")["status"] == "awaiting_acceptance"


def test_simple_safe_task_skips_model_planning(tmp_path):
    insert_goal(tmp_path)
    store.update("goals", "id", "g_struct", {
        "title": "修复加法边界",
        "brief": "只修改 safe_math.py 并运行现有 pytest",
        "cost_profile": "balanced",
    })
    fake = FakeOrchestrator("")
    master_calls = []

    async def unexpected_master(*args, **kwargs):
        master_calls.append(True)
        return ""

    fake._invoke_master = unexpected_master
    runner = StructuredOrchestrator(fake)

    asyncio.run(runner.generate_plan("g_struct"))

    plan = store.plan_detail("g_struct")
    assert master_calls == []
    assert plan["complexity"] == "simple"
    assert [step["role"] for step in plan["steps"]] == ["executor"]
