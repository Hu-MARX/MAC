import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import time

from mac.engine import lifecycle, store
from mac.engine.lifecycle import VerificationEngine


def make_goal(tmp_path, status="draft"):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    goal = {
        "id": "goal_v2", "title": "v2", "brief": "",
        "status": status, "workspace": str(workspace),
        "tick_count": 0, "summary": "", "created_at": time.time(),
    }
    store.insert("goals", goal)
    return goal, workspace


def approve_test_plan(goal_id, criteria, commands=None):
    plan = store.create_plan(goal_id, "plan", [{
        "title": "implement", "allowed_paths": [""],
        "acceptance_criteria": criteria,
        "verification_commands": commands or [],
    }])
    store.update("plans", "id", plan["id"], {
        "status": "approved", "approved_at": time.time(),
    })
    return plan


def test_lifecycle_rejects_invalid_transitions(tmp_path):
    make_goal(tmp_path)
    lifecycle.transition("goal_v2", "planning")
    try:
        lifecycle.transition("goal_v2", "accepted")
    except ValueError as exc:
        assert "invalid goal transition" in str(exc)
    else:
        raise AssertionError("invalid transition must fail")


def test_goal_status_compare_and_set_has_one_winner(tmp_path):
    goal, _ = make_goal(tmp_path, "awaiting_acceptance")

    def accept_once():
        return store.transition_goal(
            goal["id"], "awaiting_acceptance", "accepted", 0, time.time())

    with ThreadPoolExecutor(max_workers=8) as pool:
        changed = list(pool.map(lambda _: accept_once(), range(8)))

    assert changed.count(True) == 1
    assert changed.count(False) == 7
    transitions = [
        item for item in store.decisions_of_goal(goal["id"])
        if item["kind"] == "state"
        and '"to": "accepted"' in item["content"]
    ]
    assert len(transitions) == 1


def test_evidence_based_verification_passes(tmp_path):
    goal, workspace = make_goal(tmp_path, "implemented")
    (workspace / "result.txt").write_text("ok", encoding="utf-8")
    approve_test_plan(goal["id"], [
        {"type": "file_exists", "path": "result.txt"},
    ], [[sys.executable, "-c", "print('verified')"]])

    result = asyncio.run(VerificationEngine().verify_goal(goal["id"]))
    assert result["passed"] is True
    assert result["goal"]["status"] == "awaiting_acceptance"
    assert {v["status"] for v in result["verifications"]} == {"passed"}
    lifecycle.transition(goal["id"], "accepted")
    assert store.get("goals", "id", goal["id"])["status"] == "accepted"


def test_agent_exit_is_not_acceptance_evidence(tmp_path):
    goal, _ = make_goal(tmp_path, "implemented")
    approve_test_plan(goal["id"], [
        {"type": "file_exists", "path": "missing.txt"},
    ])
    result = asyncio.run(VerificationEngine().verify_goal(goal["id"]))
    assert result["passed"] is False
    assert result["goal"]["status"] == "implemented"


def test_manual_verification_waits_for_user(tmp_path):
    goal, _ = make_goal(tmp_path, "implemented")
    approve_test_plan(goal["id"], [
        {"type": "pie", "instructions": "在 PIE 中确认效果"},
    ])
    result = asyncio.run(VerificationEngine().verify_goal(goal["id"]))
    assert result["waiting_user"] is True
    assert result["goal"]["status"] == "waiting_user"
    pending = store.verifications_of_goal(goal["id"])[0]
    store.update("verifications", "id", pending["id"], {"status": "passed"})
    lifecycle.transition(goal["id"], "verifying")
    resumed = asyncio.run(VerificationEngine().verify_goal(goal["id"]))
    assert resumed["passed"] is True
    assert resumed["goal"]["status"] == "awaiting_acceptance"


def test_manual_mode_creates_step_approvals(tmp_path):
    goal, _ = make_goal(tmp_path, "planning")
    store.update("goals", "id", goal["id"], {"mode": "manual"})
    plan = store.create_plan(goal["id"], "manual plan", [{
        "title": "safe step", "risk": "safe",
    }])
    lifecycle.transition(goal["id"], "awaiting_plan_approval")
    approval = store.request_approval(
        goal["id"], "plan", {"plan_id": plan["id"]}, scope="task")
    lifecycle.approve_plan(goal["id"], approval["id"])
    step = store.plan_detail(goal["id"])["steps"][0]
    assert lifecycle.step_can_execute(goal["id"], step["id"]) is False
    step_approval = [
        a for a in store.approvals_of_goal(goal["id"])
        if a["kind"] == "step"][0]
    store.resolve_approval(step_approval["id"], True)
    assert lifecycle.step_can_execute(goal["id"], step["id"]) is True
