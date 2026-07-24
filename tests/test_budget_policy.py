import time

import pytest

from mac.engine import budget, mode_policy, store


def make_goal(**limits):
    row = {
        "id": "goal_budget", "title": "budget", "brief": "",
        "status": "executing", "workspace": "/tmp/x",
        "tick_count": 0, "summary": "", "created_at": time.time(),
        **limits,
    }
    store.insert("goals", row)
    return row


def test_budget_blocks_calls_and_parallel_runs():
    make_goal(max_calls=1, max_parallel=1)
    store.insert("runs", {
        "id": "existing", "goal_id": "goal_budget", "role": "executor",
        "agent_id": "a", "title": "x", "prompt": "", "status": "done",
        "created_at": time.time(), "parent_run_id": None,
    })
    with pytest.raises(budget.BudgetExceeded, match="调用次数"):
        budget.check_before_start("goal_budget", "new")


def test_budget_profile_defaults_are_bounded():
    assert budget.defaults("cost")["max_parallel"] == 1
    assert budget.defaults("balanced")["max_tokens"] < \
        budget.defaults("quality")["max_tokens"]
    assert budget.HARD_MAX_PARALLEL == 6


def test_run_token_budget_is_a_recoverable_soft_limit():
    run = {"role": "reviewer", "token_budget": 25_000}
    assert budget.run_outcome(run, 24_999) == "within_budget"
    assert budget.run_outcome(run, 25_000) == "run_soft_limit_exceeded"
    cache_heavy = {
        "input": 10_000, "output": 5_000, "cache_write": 0,
        "cache_read": 80_000, "total": 95_000,
    }
    assert budget.run_outcome(run, cache_heavy) == "within_budget"


def test_completed_run_over_budget_allows_local_convergence_but_blocks_next_run():
    make_goal(max_tokens=100)
    store.insert("runs", {
        "id": "expensive", "goal_id": "goal_budget", "role": "reviewer",
        "agent_id": "a", "title": "review", "prompt": "", "status": "done",
        "tokens_total": 101, "created_at": time.time(),
        "parent_run_id": None,
    })

    reason = budget.enforce_after_run("goal_budget")

    assert reason
    assert store.get("goals", "id", "goal_budget")["status"] == "executing"
    with pytest.raises(budget.BudgetExceeded, match="Token"):
        budget.check_before_start("goal_budget", "new")


def test_mode_policy_matrix():
    assert mode_policy.evaluate(
        "automatic", "initial_plan").required is True
    assert mode_policy.evaluate(
        "automatic", "step", planned=False).required is False
    assert mode_policy.evaluate(
        "cautious", "step", planned=False).required is True
    assert mode_policy.evaluate(
        "manual", "step", planned=True).required is True
    assert mode_policy.evaluate(
        "manual", "mechanical_verification").required is False
    decision = mode_policy.evaluate(
        "automatic", "delete", risk="destructive")
    assert decision.required is True and decision.suggested_scope == "once"
