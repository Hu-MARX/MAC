import time

from mac.agents import registry
from mac.engine import store


def test_agent_crud_and_roles():
    registry.add_agent("a1", "Agent One", "echo", ["-p", "{prompt}"])
    agent = registry.get_agent("a1")
    assert agent["name"] == "Agent One"
    assert agent["args"] == ["-p", "{prompt}"]

    registry.update_agent("a1", name="Renamed", args=["run", "{prompt}"])
    agent = registry.get_agent("a1")
    assert agent["name"] == "Renamed"
    assert agent["args"] == ["run", "{prompt}"]

    store.set_role("master", "a1")
    assert store.get_roles()["master"] == "a1"
    store.set_role("master", "a1")
    assert len(store.query("SELECT * FROM roles")) == 1

    registry.delete_agent("a1")
    assert registry.get_agent("a1") is None


def test_goal_run_decision_roundtrip():
    store.insert("goals", {
        "id": "goal_t1", "title": "t", "brief": "b", "status": "running",
        "workspace": "/tmp/x", "tick_count": 0, "summary": "",
        "created_at": time.time(),
    })
    store.insert("runs", {
        "id": "run_t1", "goal_id": "goal_t1", "role": "executor",
        "agent_id": "a1", "title": "job", "prompt": "p", "status": "queued",
        "created_at": time.time(), "parent_run_id": None,
    })
    store.add_decision("goal_t1", 1, "note", "hello")

    assert store.get("goals", "id", "goal_t1")["status"] == "running"
    assert store.runs_of_goal("goal_t1")[0]["id"] == "run_t1"
    assert store.decisions_of_goal("goal_t1")[0]["content"] == "hello"

    store.update("goals", "id", "goal_t1", {"status": "done", "tick_count": 3})
    goal = store.get("goals", "id", "goal_t1")
    assert goal["status"] == "done" and goal["tick_count"] == 3


def test_presets_seed():
    registry.seed_presets()
    ids = {a["id"] for a in store.list_agents()}
    assert {"kimi", "hermes", "opencode"} <= ids
