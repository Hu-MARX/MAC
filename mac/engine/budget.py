"""Hard runtime budgets enforced at the dispatcher boundary."""
from dataclasses import dataclass
import time

from . import store

HARD_MAX_PARALLEL = 6

PROFILE_DEFAULTS = {
    "quality": {
        "max_calls": 20, "max_tokens": 500_000,
        "max_minutes": 120, "max_parallel": 3, "max_attempts": 3,
    },
    "balanced": {
        "max_calls": 10, "max_tokens": 250_000,
        "max_minutes": 60, "max_parallel": 2, "max_attempts": 3,
    },
    "cost": {
        "max_calls": 5, "max_tokens": 100_000,
        "max_minutes": 30, "max_parallel": 1, "max_attempts": 2,
    },
}


class BudgetExceeded(RuntimeError):
    pass


@dataclass(frozen=True)
class BudgetSnapshot:
    calls: int
    api_calls: int
    tokens: int
    direct_tokens: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    reasoning_tokens: int
    estimated_cost: float
    elapsed_minutes: float
    active_runs: int


def defaults(profile: str) -> dict:
    return dict(PROFILE_DEFAULTS.get(profile, PROFILE_DEFAULTS["balanced"]))


def snapshot(goal_id: str, exclude_run_id: str = "") -> BudgetSnapshot:
    goal = store.get("goals", "id", goal_id)
    if not goal:
        return BudgetSnapshot(
            0, 0, 0, 0, 0, 0, 0, 0, 0, 0.0, 0, 0)
    where = "goal_id = ?"
    params = [goal_id]
    if exclude_run_id:
        where += " AND id != ?"
        params.append(exclude_run_id)
    rows = store.query(
        "SELECT COUNT(*) calls, "
        "COALESCE(SUM(api_calls), 0) api_calls, "
        "COALESCE(SUM(tokens_total), 0) tokens, "
        "COALESCE(SUM(tokens_input + tokens_output + "
        "tokens_cache_write), 0) direct_tokens, "
        "COALESCE(SUM(tokens_input), 0) input_tokens, "
        "COALESCE(SUM(tokens_output), 0) output_tokens, "
        "COALESCE(SUM(tokens_cache_read), 0) cache_read_tokens, "
        "COALESCE(SUM(tokens_cache_write), 0) cache_write_tokens, "
        "COALESCE(SUM(tokens_reasoning), 0) reasoning_tokens, "
        "COALESCE(SUM(cost), 0) estimated_cost, "
        "COALESCE(SUM(CASE WHEN status IN ('queued','running','stalled') "
        f"THEN 1 ELSE 0 END), 0) active FROM runs WHERE {where}",
        tuple(params))
    row = rows[0]
    elapsed = max(0.0, (time.time() - goal["created_at"]) / 60)
    return BudgetSnapshot(
        int(row["calls"]), int(row["api_calls"]), int(row["tokens"]),
        int(row["direct_tokens"]),
        int(row["input_tokens"]), int(row["output_tokens"]),
        int(row["cache_read_tokens"]), int(row["cache_write_tokens"]),
        int(row["reasoning_tokens"]), float(row["estimated_cost"]),
        elapsed, int(row["active"]))


def check_before_start(goal_id: str, run_id: str = "") -> BudgetSnapshot:
    goal = store.get("goals", "id", goal_id)
    snap = snapshot(goal_id, run_id)
    if not goal:
        return snap
    limits = (
        ("max_calls", snap.calls, "调用次数"),
        ("max_tokens", snap.tokens, "Token"),
        ("max_minutes", snap.elapsed_minutes, "运行时间"),
    )
    for field, actual, label in limits:
        limit = goal.get(field) or 0
        if limit and actual >= limit:
            raise BudgetExceeded(f"{label}预算已用尽：{actual:g}/{limit}")
    parallel = min(
        max(1, int(goal.get("max_parallel") or 1)), HARD_MAX_PARALLEL)
    if snap.active_runs >= parallel:
        raise BudgetExceeded(
            f"并行运行数达到上限：{snap.active_runs}/{parallel}")
    return snap


def run_outcome(run: dict, usage: int | dict) -> str:
    if isinstance(usage, dict):
        tokens = sum(int(usage.get(field) or 0) for field in (
            "input", "output", "cache_write"))
    else:
        tokens = int(usage)
    limit = int(run.get("token_budget") or 0)
    if limit and tokens >= limit:
        return "run_soft_limit_exceeded"
    return "within_budget"


def enforce_after_run(goal_id: str) -> str | None:
    goal = store.get("goals", "id", goal_id)
    if not goal:
        return None
    snap = snapshot(goal_id)
    reason = None
    if goal.get("max_tokens") and snap.tokens >= goal["max_tokens"]:
        reason = f"Token 预算已达到上限：{snap.tokens}/{goal['max_tokens']}"
    elif goal.get("max_calls") and snap.calls >= goal["max_calls"]:
        reason = f"调用次数已达到上限：{snap.calls}/{goal['max_calls']}"
    elif (goal.get("max_minutes")
          and snap.elapsed_minutes >= goal["max_minutes"]):
        reason = (
            f"运行时间已达到上限：{snap.elapsed_minutes:.1f}/"
            f"{goal['max_minutes']} 分钟")
    if reason and goal["status"] in (
            "executing", "implemented", "verifying", "running"):
        store.add_decision(goal_id, goal.get("tick_count", 0), "budget", reason)
    return reason
