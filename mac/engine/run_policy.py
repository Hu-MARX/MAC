"""Role-aware invocation limits recorded on every agent Run."""
from __future__ import annotations

from dataclasses import dataclass
import json


@dataclass(frozen=True)
class RunPolicy:
    max_turns: int
    tool_profile: str
    context_limit: int
    token_budget: int

    def evidence(self, prompt: str) -> dict:
        return {
            "prompt_chars": len(prompt),
            "context_chars": len(prompt),
            "max_turns": self.max_turns,
            "token_budget": self.token_budget,
            "tool_profile": self.tool_profile,
            "budget_outcome": "",
            "context_meta": json.dumps({
                "version": 1,
                "limit_chars": self.context_limit,
                "included": ["prompt"],
                "truncated": [],
            }, ensure_ascii=False),
        }


def prepare_run(goal: dict, role: str, risk: str = "safe") -> RunPolicy:
    """Return deterministic role limits; provider adapters enforce them."""
    cost_profile = goal.get("cost_profile") or "balanced"
    if role == "master":
        turns = {"cost": 4, "balanced": 6, "quality": 8}.get(
            cost_profile, 6)
        token_budget = {
            "cost": 12_000, "balanced": 20_000, "quality": 35_000,
        }.get(cost_profile, 20_000)
        return RunPolicy(turns, "planner", 12_000, token_budget)
    if role == "reviewer":
        turns = {"cost": 6, "balanced": 10, "quality": 14}.get(
            cost_profile, 10)
        token_budget = {
            "cost": 15_000, "balanced": 25_000, "quality": 40_000,
        }.get(cost_profile, 25_000)
        return RunPolicy(turns, "reviewer-read", 32_000, token_budget)

    turns = {"cost": 8, "balanced": 10, "quality": 16}.get(
        cost_profile, 10)
    if risk == "important":
        turns = max(turns, 16)
    elif risk in ("destructive", "external"):
        turns = max(turns, 20)
    token_budget = {
        "cost": 30_000, "balanced": 50_000, "quality": 80_000,
    }.get(cost_profile, 50_000)
    return RunPolicy(turns, "executor-write", 48_000, token_budget)


def planning_risk(goal: dict) -> str:
    """Classify obvious high-assurance planning without an extra model call."""
    text = f"{goal.get('title', '')} {goal.get('brief', '')}".lower()
    high_assurance = (
        "删除", "迁移", "安全", "权限", "支付", "发布", "蓝图", "关卡",
        "架构", "重构", "delete", "security", "permission", "payment",
        "deploy", "migration", "unreal", "architecture", "refactor",
    )
    return "important" if any(word in text for word in high_assurance) else "safe"
