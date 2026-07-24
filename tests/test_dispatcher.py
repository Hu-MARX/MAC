import asyncio
import sys
import time
from pathlib import Path

from mac.engine import store
from mac.engine.dispatcher import Dispatcher

FAKE = str(Path(__file__).resolve().parent / "fake_agent.py")


def make_agent(args_extra):
    return {"id": "fake", "cli": sys.executable,
            "args": [FAKE, *args_extra], "env": {}}


def make_run(status="queued", prompt="test"):
    run = {
        "id": store.new_id("run"), "goal_id": "g1", "role": "executor",
        "agent_id": "fake", "title": "t", "prompt": prompt,
        "status": status, "created_at": time.time(), "parent_run_id": None,
    }
    store.insert("runs", run)
    return run


def collect(events):
    async def on_event(t, p):
        events.append((t, p))
    return on_event


def test_run_completes(tmp_path):
    async def main():
        events = []
        disp = Dispatcher(collect(events), watchdog_interval=0.1)
        run = make_run()
        await disp.start(run, make_agent(["--role", "executor", "--prompt", "{prompt}"]),
                         tmp_path)
        row = await asyncio.wait_for(disp.wait(run["id"]), timeout=20)
        assert row["status"] == "done"
        assert "executor wrote output.txt" in row["result"]
        assert (tmp_path / "output.txt").exists()
        assert any(e[0] == "run_finished" for e in events)
    asyncio.run(main())


def test_stall_detection(tmp_path):
    async def main():
        events = []
        disp = Dispatcher(collect(events), watchdog_interval=0.1)
        disp.start_watchdog()
        run = make_run()
        await disp.start(run, make_agent(["--sleep", "3"]), tmp_path)
        stalled = False
        for _ in range(100):
            await asyncio.sleep(0.1)
            if store.get("runs", "id", run["id"])["status"] == "stalled":
                stalled = True
                break
        assert stalled, "run should be marked stalled (silent > 1s)"
        row = await asyncio.wait_for(disp.wait(run["id"]), timeout=20)
        assert row["status"] == "done"  # recovers and finishes
        await disp.shutdown()
    asyncio.run(main())


def test_stop_run(tmp_path):
    async def main():
        disp = Dispatcher(collect([]), watchdog_interval=0.1)
        run = make_run()
        await disp.start(run, make_agent(["--sleep", "30"]), tmp_path)
        await asyncio.sleep(0.3)
        await disp.stop(run["id"])
        row = await asyncio.wait_for(disp.wait(run["id"]), timeout=20)
        assert row["status"] == "stopped"
        await disp.shutdown()
    asyncio.run(main())


def test_prompt_via_stdin(tmp_path):
    async def main():
        disp = Dispatcher(collect([]), watchdog_interval=0.1)
        run = make_run(prompt="stdin 传输的提示词内容")
        # 模板不含 {prompt} → prompt 应走 stdin
        await disp.start(run, make_agent(["--role", "stdin"]), tmp_path)
        row = await asyncio.wait_for(disp.wait(run["id"]), timeout=20)
        assert row["status"] == "done"
        assert "STDIN-GOT:stdin 传输的提示词内容" in row["result"]
    asyncio.run(main())


def test_dispatcher_enforces_budget_before_spawn(tmp_path):
    store.insert("goals", {
        "id": "g1", "title": "budget", "brief": "",
        "status": "executing", "workspace": str(tmp_path),
        "tick_count": 0, "summary": "", "created_at": time.time(),
        "max_calls": 1,
    })
    previous = make_run(status="done")

    async def main():
        events = []
        disp = Dispatcher(collect(events))
        run = make_run()
        await disp.start(run, make_agent(["--role", "executor"]), tmp_path)
        row = await disp.wait(run["id"])
        assert row["status"] == "failed"
        assert "调用次数" in row["result"]
        assert store.get("goals", "id", "g1")["status"] == "paused"
        assert run["id"] not in disp.procs
    asyncio.run(main())
