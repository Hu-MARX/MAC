import time
from concurrent.futures import ThreadPoolExecutor

from mac.agents import registry
from mac.engine import store
from mac.engine.mcp_policy import McpPolicy, UNREAL_SERVER, UNREAL_WRITE_LOCK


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
    assert {"codex", "kimi", "hermes", "opencode"} <= ids


def test_schema_version_and_task_scoped_mcp_grants():
    assert store.schema_version() == store.SCHEMA_VERSION
    policy = McpPolicy()
    grant, token = policy.issue_grant(
        "g1", "r1", UNREAL_SERVER, "write",
        {"allowed_tools": ["spawn_actor"]})

    auth = policy.authorize(
        token, UNREAL_SERVER, "spawn_actor", "write", {"name": "Cube"})
    assert auth.grant["id"] == grant["id"]
    assert auth.lock_acquired is True
    policy.complete(auth, "succeeded")
    assert not store.query(
        "SELECT * FROM resource_locks WHERE name = ?", (UNREAL_WRITE_LOCK,))
    assert len(store.query("SELECT * FROM mcp_audit")) == 2
    tables = {
        row["name"] for row in store.query(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"projects", "plans", "steps", "approvals", "verifications"} <= tables

    policy.revoke(grant["id"])
    try:
        policy.authorize(
            token, UNREAL_SERVER, "spawn_actor", "write", {})
    except PermissionError:
        pass
    else:
        raise AssertionError("revoked grant must be rejected")


def test_unreal_single_writer_and_read_only_enforcement():
    policy = McpPolicy()
    _, first = policy.issue_grant("g1", "r1", UNREAL_SERVER, "write")
    _, second = policy.issue_grant("g1", "r2", UNREAL_SERVER, "write")
    _, reader = policy.issue_grant("g1", "r3", UNREAL_SERVER, "read")

    held = policy.authorize(first, UNREAL_SERVER, "spawn_actor", "write", {})
    try:
        policy.authorize(second, UNREAL_SERVER, "delete_actor", "write", {})
    except PermissionError as exc:
        assert "写入" in str(exc)
    else:
        raise AssertionError("second Unreal writer must be rejected")

    try:
        policy.authorize(reader, UNREAL_SERVER, "spawn_actor", "write", {})
    except PermissionError as exc:
        assert "只读" in str(exc)
    else:
        raise AssertionError("read grant must not write")
    policy.complete(held, "succeeded")


def test_unreal_resource_scope_is_enforced():
    policy = McpPolicy()
    _, token = policy.issue_grant(
        "g1", "r1", UNREAL_SERVER, "write",
        {
            "allowed_tools": ["create_blueprint"],
            "allowed_resource_prefixes": ["/Game/MAC/"],
        })
    allowed = policy.authorize(
        token, UNREAL_SERVER, "create_blueprint", "write",
        {"package_path": "/Game/MAC/BP_Test"})
    policy.complete(allowed, "succeeded")
    try:
        policy.authorize(
            token, UNREAL_SERVER, "create_blueprint", "write",
            {"package_path": "/Game/Other/BP_Test"})
    except PermissionError as exc:
        assert "路径" in str(exc)
    else:
        raise AssertionError("out-of-scope Unreal resource must be rejected")


def test_mcp_write_requires_mode_approval():
    store.insert("goals", {
        "id": "g_write", "title": "write", "brief": "",
        "status": "executing", "workspace": "x", "tick_count": 0,
        "summary": "", "created_at": time.time(), "mode": "cautious",
    })
    policy = McpPolicy()
    _, token = policy.issue_grant(
        "g_write", "r_write", UNREAL_SERVER, "read")

    try:
        policy.ensure_write_approval(
            token, UNREAL_SERVER, "spawn_actor", {"name": "ApprovedActor"})
    except PermissionError as exc:
        assert "等待审批" in str(exc)
    else:
        raise AssertionError("write should require approval")
    approval = store.approvals_of_goal("g_write")[0]
    assert approval["kind"] == "mcp_write"
    store.resolve_approval(approval["id"], True, "approved")

    assert policy.ensure_write_approval(
        token, UNREAL_SERVER, "spawn_actor", {"name": "ApprovedActor"})
    auth = policy.authorize(
        token, UNREAL_SERVER, "spawn_actor", "write",
        {"name": "ApprovedActor"}, write_approved=True)
    policy.complete(auth, "succeeded")


def test_approval_resolution_has_one_concurrent_winner():
    approval = store.request_approval(
        "goal_atomic", "step", {"step_id": "step_atomic"})

    def approve_once():
        return store.resolve_approval_once(
            approval["id"], True, "approved concurrently")[1]

    with ThreadPoolExecutor(max_workers=8) as pool:
        changed = list(pool.map(lambda _: approve_once(), range(8)))

    assert changed.count(True) == 1
    assert changed.count(False) == 7
    assert store.get("approvals", "id", approval["id"])["status"] == (
        "approved")


def test_user_action_resolution_is_idempotent():
    action = store.create_user_action(
        "goal_action", "manual action", "do something")

    assert store.resolve_user_action(action["id"], "done") is True
    assert store.resolve_user_action(action["id"], "duplicate") is False
    resolved = store.get_user_action(action["id"])
    assert resolved["response"] == "done"
