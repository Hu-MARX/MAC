from mac.agents import registry
from mac.engine import model_router, run_policy, store


def _setup_hermes():
    registry.add_agent(
        "hermes", "Hermes", "hermes", ["-z", "{prompt}"],
        fmt="hermes")
    store.add_to_executor_pool("hermes")
    model_router.seed_builtin_profiles()


def test_balanced_routes_safe_work_to_low_cost_profile():
    _setup_hermes()
    goal = {"cost_profile": "balanced"}
    step = {"role": "executor", "risk": "safe"}
    profile, reason = model_router.choose(goal, step)
    assert profile["id"] == "hermes-ark-minimax-m3"
    assert "低成本" in reason


def test_balanced_routes_important_work_to_glm_coding_profile():
    _setup_hermes()
    goal = {"cost_profile": "balanced"}
    step = {"role": "executor", "risk": "important"}
    profile, reason = model_router.choose(goal, step)
    assert profile["id"] == "hermes-ark-glm52"
    assert "编程质量" in reason


def test_high_risk_master_planning_uses_strong_profile():
    _setup_hermes()
    goal = {
        "title": "Unreal migration",
        "brief": "迁移蓝图并修改项目设置",
        "cost_profile": "balanced",
    }
    risk = run_policy.planning_risk(goal)
    profile, reason = model_router.choose(
        goal, {"role": "master", "risk": risk})
    assert risk == "important"
    assert profile["id"] == "hermes-ark-glm52"
    assert "编程质量" in reason


def test_master_can_only_select_authorized_profile():
    _setup_hermes()
    goal = {"cost_profile": "balanced"}
    step = {
        "role": "executor", "risk": "safe",
        "model_profile_id": "unregistered-provider/model",
    }
    profile, reason = model_router.choose(
        goal, step, step["model_profile_id"])
    assert profile["id"] == "hermes-ark-minimax-m3"
    assert profile["provider"] == "volcark-plan"


def test_profile_overlays_invocation_without_mutating_agent():
    _setup_hermes()
    profile = store.get_model_profile("hermes-ark-glm52")
    invocation = model_router.apply_to_agent(profile)
    assert invocation["provider"] == "volcark-plan"
    assert invocation["model"] == "glm-5.2"
    assert registry.get_agent("hermes")["model"] == ""
