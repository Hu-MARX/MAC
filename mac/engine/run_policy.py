"""Role-aware invocation limits recorded on every agent Run."""
from __future__ import annotations

from dataclasses import dataclass
import json
import re


@dataclass(frozen=True)
class RunPolicy:
    max_turns: int
    max_output_tokens: int
    tool_profile: str
    context_limit: int
    token_budget: int

    def evidence(self, prompt: str) -> dict:
        return {
            "prompt_chars": len(prompt),
            "context_chars": len(prompt),
            "max_turns": self.max_turns,
            "max_output_tokens": self.max_output_tokens,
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


def prepare_run(
        goal: dict, role: str, risk: str = "safe",
        complexity: str = "normal") -> RunPolicy:
    """Return deterministic limits from role, cost profile and task shape."""
    cost_profile = goal.get("cost_profile") or "balanced"
    if cost_profile not in ("cost", "balanced", "quality"):
        cost_profile = "balanced"
    if complexity not in ("simple", "normal", "risky", "complex"):
        complexity = "normal"
    if role == "master":
        turns = {"cost": 3, "balanced": 4, "quality": 6}.get(
            cost_profile, 4)
        if risk != "safe":
            turns = min(8, turns + 2)
        token_budget = {
            "cost": 12_000, "balanced": 20_000, "quality": 35_000,
        }.get(cost_profile, 20_000)
        output_limit = {
            "cost": 3_072, "balanced": 4_096, "quality": 6_144,
        }.get(cost_profile, 4_096)
        return RunPolicy(
            turns, output_limit, "planner", 12_000, token_budget)
    if role == "reviewer":
        turns = {
            "simple": 3, "normal": 4, "risky": 6, "complex": 6,
        }[complexity]
        turns += {"cost": -1, "balanced": 0, "quality": 1}.get(
            cost_profile, 0)
        token_budget = {
            "cost": {
                "simple": 10_000, "normal": 12_000,
                "risky": 15_000, "complex": 18_000,
            },
            "balanced": {
                "simple": 15_000, "normal": 20_000,
                "risky": 25_000, "complex": 30_000,
            },
            "quality": {
                "simple": 25_000, "normal": 35_000,
                "risky": 40_000, "complex": 50_000,
            },
        }.get(cost_profile, {})[complexity]
        context_limit = {
            "simple": 20_000, "normal": 24_000,
            "risky": 28_000, "complex": 32_000,
        }[complexity]
        return RunPolicy(
            max(3, turns),
            {"cost": 3_072, "balanced": 4_096, "quality": 6_144}.get(
                cost_profile, 4_096),
            "reviewer-read", context_limit, token_budget)

    turns = {
        "simple": 6, "normal": 8, "risky": 10, "complex": 12,
    }[complexity]
    turns += {"cost": -2, "balanced": 0, "quality": 2}.get(
        cost_profile, 0)
    if risk == "important" and complexity in ("simple", "normal"):
        turns += 2
    elif risk in ("destructive", "external"):
        turns = max(turns, 14)
    token_budget = {
        "cost": {
            "simple": 8_000, "normal": 25_000,
            "risky": 40_000, "complex": 50_000,
        },
        "balanced": {
            "simple": 12_000, "normal": 40_000,
            "risky": 60_000, "complex": 80_000,
        },
        "quality": {
            "simple": 20_000, "normal": 60_000,
            "risky": 90_000, "complex": 120_000,
        },
    }.get(cost_profile, {})[complexity]
    context_limit = {
        "simple": 24_000, "normal": 32_000,
        "risky": 40_000, "complex": 48_000,
    }[complexity]
    return RunPolicy(
        max(4, turns),
        {"cost": 4_096, "balanced": 6_144, "quality": 8_192}.get(
            cost_profile, 6_144),
        "executor-write", context_limit, token_budget)


def planning_risk(goal: dict) -> str:
    """Classify obvious high-assurance planning without an extra model call."""
    text = f"{goal.get('title', '')} {goal.get('brief', '')}".lower()
    high_assurance = (
        "删除", "迁移", "安全", "权限", "支付", "发布", "蓝图", "关卡",
        "架构", "重构", "delete", "security", "permission", "payment",
        "deploy", "migration", "unreal", "architecture", "refactor",
    )
    return "important" if any(word in text for word in high_assurance) else "safe"


def should_use_lightweight_plan(goal: dict) -> bool:
    """Route clearly bounded, low-risk work without a planning model call."""
    text = f"{goal.get('title', '')} {goal.get('brief', '')}".lower()
    if not text.strip() or len(text) > 600:
        return False
    high_overhead = (
        "删除", "迁移", "安全", "权限", "支付", "发布", "部署",
        "蓝图", "关卡", "unreal", "架构", "重构", "多模块",
        "分析项目", "全面分析", "审查", "评审", "完整编排", "多 agent",
        "delete", "migration", "security", "permission", "payment",
        "deploy", "release", "architecture", "refactor", "review",
        "analyze project", "audit", "orchestration", "multi-agent",
    )
    if any(word in text for word in high_overhead):
        return False
    bounded_action = any(word in text for word in (
        "修改", "修复", "添加", "实现", "测试", "更新",
        "fix", "add", "implement", "test", "update",
    ))
    named_file = bool(re.search(
        r"[\w.-]+\.(py|js|ts|tsx|jsx|css|html|md|json|ya?ml|toml)\b",
        text))
    has_verification = any(word in text for word in (
        "pytest", "测试", "test", "lint", "构建", "build"))
    return (bounded_action or named_file) and (named_file or has_verification)
