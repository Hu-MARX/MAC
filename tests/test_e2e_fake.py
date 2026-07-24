import asyncio
import sys
import time
from pathlib import Path

from mac.agents import registry
from mac.engine import store
from mac.engine.dispatcher import Dispatcher
from mac.engine.events import EventBus
from mac.engine.orchestrator import Orchestrator

TESTS = Path(__file__).resolve().parent


def setup_fake_agents():
    registry.add_agent("fake_master", "Fake Master", sys.executable,
                       [str(TESTS / "fake_master.py"), "--prompt", "{prompt}"])
    registry.add_agent("fake_executor", "Fake Executor", sys.executable,
                       [str(TESTS / "fake_agent.py"), "--role", "executor",
                        "--prompt", "{prompt}"])
    registry.add_agent("fake_reviewer", "Fake Reviewer", sys.executable,
                       [str(TESTS / "fake_agent.py"), "--role", "reviewer",
                        "--prompt", "{prompt}"])
    store.set_role("master", "fake_master")
    store.set_role("executor", "fake_executor")
    store.set_role("reviewer", "fake_reviewer")


def test_full_orchestration_flow():
    async def main():
        setup_fake_agents()
        events = EventBus()
        orch = Orchestrator(Dispatcher(lambda t, p: None, watchdog_interval=0.1), events)
        orch.disp.on_event = orch.handle_run_event
        orch.disp.start_watchdog()

        goal = await orch.create_goal("测试目标", "写一个被审查通过的功能")
        for _ in range(600):
            await asyncio.sleep(0.1)
            g = store.get("goals", "id", goal["id"])
            if g["status"] in ("done", "failed", "stopped", "paused"):
                break
        await orch.disp.shutdown()

        g = store.get("goals", "id", goal["id"])
        assert g["status"] == "done", f"goal ended as {g['status']}: {g['summary']}"

        runs = store.runs_of_goal(goal["id"])
        seq = [r["role"] for r in runs if r["role"] != "master"]
        # executor -> reviewer(FAIL) -> executor followup -> reviewer(PASS)
        assert seq == ["executor", "reviewer", "executor", "reviewer"], seq
        assert runs[-1]["parent_run_id"] is None
        followup = [r for r in runs if r["parent_run_id"]]
        assert len(followup) == 1 and "修复" in followup[0]["prompt"]

        ws = Path(g["workspace"])
        assert (ws / "plan.md").exists()
        kinds = [d["kind"] for d in store.decisions_of_goal(goal["id"])]
        assert "finish" in kinds and "action" in kinds
    asyncio.run(asyncio.wait_for(main(), timeout=60))
