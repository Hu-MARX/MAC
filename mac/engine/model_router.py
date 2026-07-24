"""Policy-controlled selection of provider/model deployments for agent runs."""
from __future__ import annotations

from ..agents import registry
from . import store


BUILTIN_PROFILES = (
    {
        "id": "hermes-ark-glm52",
        "name": "Hermes · 火山方舟 GLM 5.2",
        "agent_id": "hermes",
        "provider": "volcark-plan",
        "model": "glm-5.2",
        "credential_agent_id": "hermes",
        "roles": ["executor", "reviewer", "master"],
        "capabilities": ["coding", "reasoning", "unreal-mcp"],
        "quality_rank": 5,
        "cost_rank": 3,
        "context_window": 1048576,
        "fallback_profile_id": "hermes-ark-minimax-m3",
        "description": "编程能力强，优先用于复杂代码、架构、高风险修复和审查。",
    },
    {
        "id": "hermes-ark-minimax-m3",
        "name": "Hermes · 火山方舟 MiniMax M3",
        "agent_id": "hermes",
        "provider": "volcark-plan",
        "model": "minimax-m3",
        "credential_agent_id": "hermes",
        "roles": ["executor", "reviewer", "master"],
        "capabilities": ["coding", "low-cost", "unreal-mcp"],
        "quality_rank": 3,
        "cost_rank": 1,
        "context_window": 1048576,
        "fallback_profile_id": "hermes-ark-glm52",
        "description": "成本低，优先用于简单修改、批量机械任务和成本优先任务。",
    },
)


def seed_builtin_profiles() -> None:
    """Add managed defaults without copying or exposing provider credentials."""
    if not registry.get_agent("hermes"):
        return
    for profile in BUILTIN_PROFILES:
        if not store.get_model_profile(profile["id"]):
            store.upsert_model_profile(profile)


def candidates(role: str, executor_pool_only: bool = False) -> list[dict]:
    pool = set(store.list_executor_pool())
    result = []
    for profile in store.list_model_profiles(enabled_only=True):
        if role not in profile["roles"]:
            continue
        if not registry.get_agent(profile["agent_id"]):
            continue
        if executor_pool_only and profile["agent_id"] not in pool:
            continue
        result.append(profile)
    return result


def choose(goal: dict, step: dict, requested_id: str = "",
           excluded: set[str] | None = None) -> tuple[dict | None, str]:
    """Resolve a Master preference through the task policy and allow-list."""
    excluded = excluded or set()
    role = step.get("role", "executor")
    available = [
        profile for profile in candidates(
            role, executor_pool_only=(role == "executor"))
        if profile["id"] not in excluded
    ]
    if requested_id:
        requested = next(
            (profile for profile in available
             if profile["id"] == requested_id), None)
        if requested:
            return requested, (
                step.get("selection_reason")
                or "Master 从已授权模型配置中选择")

    if not available:
        return None, ""
    preference = goal.get("cost_profile") or "balanced"
    bound_agent = store.get_roles().get(role, "")

    def low_cost_key(profile):
        return (
            profile["cost_rank"], -profile["quality_rank"],
            0 if profile["agent_id"] == bound_agent else 1,
        )

    def high_quality_key(profile):
        return (
            profile["quality_rank"], -profile["cost_rank"],
            1 if profile["agent_id"] == bound_agent else 0,
        )

    if preference == "cost":
        selected = min(available, key=low_cost_key)
        return selected, "成本优先策略选择最低成本的可用配置"
    if preference == "quality":
        selected = max(available, key=high_quality_key)
        return selected, "质量优先策略选择编程质量最高的可用配置"

    high_assurance = (
        step.get("risk") in ("important", "destructive", "external")
        or role == "reviewer")
    if high_assurance:
        selected = max(available, key=high_quality_key)
        return selected, "平衡策略：重要或审查步骤优先编程质量"
    selected = min(available, key=low_cost_key)
    return selected, "平衡策略：安全步骤优先低成本配置"


def fallback(profile: dict, role: str,
             excluded: set[str]) -> dict | None:
    preferred = profile.get("fallback_profile_id", "")
    if preferred and preferred not in excluded:
        candidate = store.get_model_profile(preferred)
        if candidate and candidate["enabled"] and role in candidate["roles"]:
            return candidate
    return next(
        (item for item in candidates(
            role, executor_pool_only=(role == "executor"))
         if item["id"] not in excluded),
        None)


def apply_to_agent(profile: dict) -> dict | None:
    """Create an invocation-only agent snapshot; registry rows stay unchanged."""
    base = registry.get_agent(profile["agent_id"])
    if not base:
        return None
    credential = registry.get_agent(
        profile.get("credential_agent_id") or profile["agent_id"]) or base
    resolved = dict(base)
    resolved["provider"] = profile.get("provider") or base.get("provider", "")
    resolved["model"] = profile.get("model") or base.get("model", "")
    resolved["base_url"] = (
        profile.get("base_url") or credential.get("base_url", ""))
    resolved["api_key"] = credential.get("api_key", "")
    env = dict(base.get("env") or {})
    env.update(credential.get("env") or {})
    resolved["env"] = env
    return resolved


def prompt_catalog(executor_only: bool = True) -> list[dict]:
    return candidates("executor", executor_pool_only=executor_only)
