"""Role-aware invocation limits recorded on every agent Run."""
from __future__ import annotations

from dataclasses import dataclass
import json


@dataclass(frozen=True)
class RunPolicy:
    max_turns: int
    tool_profile: str
    context_limit: int

    def evidence(self, prompt: str) -> dict:
        return {
            "prompt_chars": len(prompt),
            "context_chars": len(prompt),
            "max_turns": self.max_turns,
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
        return RunPolicy(turns, "planner", 12_000)
    if role == "reviewer":
        turns = {"cost": 6, "balanced": 10, "quality": 14}.get(
            cost_profile, 10)
        return RunPolicy(turns, "reviewer-read", 32_000)

    turns = {"cost": 8, "balanced": 10, "quality": 16}.get(
        cost_profile, 10)
    if risk == "important":
        turns = max(turns, 16)
    elif risk in ("destructive", "external"):
        turns = max(turns, 20)
    return RunPolicy(turns, "executor-write", 48_000)
