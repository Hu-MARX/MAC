"""SQLite persistence for MAC. Stdlib sqlite3, rows returned as dicts."""
import json
import sqlite3
import time
import uuid
from pathlib import Path

from .. import config

SCHEMA_VERSION = 9

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    version INTEGER NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    cli TEXT NOT NULL,
    args TEXT NOT NULL DEFAULT '[]',
    env TEXT NOT NULL DEFAULT '{}',
    format TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    api_key TEXT NOT NULL DEFAULT '',
    base_url TEXT NOT NULL DEFAULT '',
    effort TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS roles (
    role TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS goals (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    brief TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    workspace TEXT NOT NULL,
    tick_count INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    ended_at REAL
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL,
    role TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    pid INTEGER,
    exit_code INTEGER,
    log_path TEXT NOT NULL DEFAULT '',
    result TEXT NOT NULL DEFAULT '',
    parent_run_id TEXT,
    tokens_input INTEGER NOT NULL DEFAULT 0,
    tokens_output INTEGER NOT NULL DEFAULT 0,
    tokens_total INTEGER NOT NULL DEFAULT 0,
    tokens_cache_read INTEGER NOT NULL DEFAULT 0,
    tokens_cache_write INTEGER NOT NULL DEFAULT 0,
    tokens_reasoning INTEGER NOT NULL DEFAULT 0,
    tokens_estimated INTEGER NOT NULL DEFAULT 1,
    api_calls INTEGER NOT NULL DEFAULT 0,
    prompt_chars INTEGER NOT NULL DEFAULT 0,
    context_chars INTEGER NOT NULL DEFAULT 0,
    max_turns INTEGER NOT NULL DEFAULT 0,
    max_output_tokens INTEGER NOT NULL DEFAULT 0,
    token_budget INTEGER NOT NULL DEFAULT 0,
    tool_profile TEXT NOT NULL DEFAULT '',
    budget_outcome TEXT NOT NULL DEFAULT '',
    context_meta TEXT NOT NULL DEFAULT '{}',
    model TEXT NOT NULL DEFAULT '',
    cost REAL,
    created_at REAL NOT NULL,
    started_at REAL,
    ended_at REAL,
    last_output_at REAL
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    goal_id TEXT NOT NULL,
    tick INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS executor_pool (
    agent_id TEXT PRIMARY KEY,
    added_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS model_profiles (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    base_url TEXT NOT NULL DEFAULT '',
    credential_agent_id TEXT NOT NULL DEFAULT '',
    roles TEXT NOT NULL DEFAULT '["executor"]',
    capabilities TEXT NOT NULL DEFAULT '[]',
    quality_rank INTEGER NOT NULL DEFAULT 3,
    cost_rank INTEGER NOT NULL DEFAULT 3,
    context_window INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    fallback_profile_id TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS user_actions (
    id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL,
    run_id TEXT,
    title TEXT NOT NULL,
    instructions TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    response TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    resolved_at REAL
);
CREATE TABLE IF NOT EXISTS mcp_grants (
    id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL,
    run_id TEXT NOT NULL DEFAULT '',
    server_name TEXT NOT NULL,
    access TEXT NOT NULL CHECK (access IN ('read', 'write')),
    status TEXT NOT NULL DEFAULT 'active',
    scope TEXT NOT NULL DEFAULT '{}',
    token_hash TEXT NOT NULL,
    created_at REAL NOT NULL,
    revoked_at REAL
);
CREATE INDEX IF NOT EXISTS idx_mcp_grants_token
    ON mcp_grants(token_hash, status);
CREATE TABLE IF NOT EXISTS mcp_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    grant_id TEXT NOT NULL,
    goal_id TEXT NOT NULL,
    run_id TEXT NOT NULL DEFAULT '',
    server_name TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    access TEXT NOT NULL,
    arguments TEXT NOT NULL DEFAULT '{}',
    outcome TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS resource_locks (
    name TEXT PRIMARY KEY,
    holder_run_id TEXT NOT NULL,
    goal_id TEXT NOT NULL,
    acquired_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    root_path TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL DEFAULT 'generic',
    workspace_mode TEXT NOT NULL DEFAULT 'worktree',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'draft',
    summary TEXT NOT NULL DEFAULT '',
    complexity TEXT NOT NULL DEFAULT 'normal',
    created_at REAL NOT NULL,
    approved_at REAL,
    UNIQUE(goal_id, version)
);
CREATE TABLE IF NOT EXISTS steps (
    id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    risk TEXT NOT NULL DEFAULT 'safe',
    role TEXT NOT NULL DEFAULT 'executor',
    agent_id TEXT NOT NULL DEFAULT '',
    model_profile_id TEXT NOT NULL DEFAULT '',
    selection_reason TEXT NOT NULL DEFAULT '',
    parallel_group TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    acceptance_criteria TEXT NOT NULL DEFAULT '[]',
    verification_commands TEXT NOT NULL DEFAULT '[]',
    allowed_paths TEXT NOT NULL DEFAULT '[]',
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_steps_goal_position
    ON steps(goal_id, position);
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL,
    step_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    scope TEXT NOT NULL DEFAULT 'step',
    request TEXT NOT NULL DEFAULT '{}',
    response TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    resolved_at REAL
);
CREATE INDEX IF NOT EXISTS idx_approvals_goal_status
    ON approvals(goal_id, status);
CREATE TABLE IF NOT EXISTS verifications (
    id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL,
    step_id TEXT NOT NULL DEFAULT '',
    criterion_type TEXT NOT NULL,
    command TEXT NOT NULL DEFAULT '',
    cwd TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    exit_code INTEGER,
    output TEXT NOT NULL DEFAULT '',
    evidence TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL,
    step_id TEXT NOT NULL DEFAULT '',
    path TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'file',
    sha256 TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
"""


def _conn() -> sqlite3.Connection:
    config.ensure_dirs()
    conn = sqlite3.connect(str(config.DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    with _conn() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)


def _migrate(conn: sqlite3.Connection) -> None:
    """Apply additive migrations and record the resulting schema version."""
    def cols(table: str) -> set:
        return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}

    agents_cols = cols("agents")
    if "format" not in agents_cols:
        conn.execute("ALTER TABLE agents ADD COLUMN format TEXT NOT NULL DEFAULT ''")
    for col in ("provider", "model", "api_key", "base_url", "effort", "master_mode"):
        if col not in agents_cols:
            conn.execute(f"ALTER TABLE agents ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
    if "description" not in agents_cols:
        conn.execute("ALTER TABLE agents ADD COLUMN description TEXT NOT NULL DEFAULT ''")

    runs_cols = cols("runs")
    for col, ddl in (
        ("tokens_input", "ALTER TABLE runs ADD COLUMN tokens_input INTEGER NOT NULL DEFAULT 0"),
        ("tokens_output", "ALTER TABLE runs ADD COLUMN tokens_output INTEGER NOT NULL DEFAULT 0"),
        ("tokens_total", "ALTER TABLE runs ADD COLUMN tokens_total INTEGER NOT NULL DEFAULT 0"),
        ("tokens_cache_read",
         "ALTER TABLE runs ADD COLUMN tokens_cache_read INTEGER NOT NULL DEFAULT 0"),
        ("tokens_cache_write",
         "ALTER TABLE runs ADD COLUMN tokens_cache_write INTEGER NOT NULL DEFAULT 0"),
        ("tokens_reasoning",
         "ALTER TABLE runs ADD COLUMN tokens_reasoning INTEGER NOT NULL DEFAULT 0"),
        ("tokens_estimated", "ALTER TABLE runs ADD COLUMN tokens_estimated INTEGER NOT NULL DEFAULT 1"),
        ("model", "ALTER TABLE runs ADD COLUMN model TEXT NOT NULL DEFAULT ''"),
        ("cost", "ALTER TABLE runs ADD COLUMN cost REAL"),
        ("api_calls",
         "ALTER TABLE runs ADD COLUMN api_calls INTEGER NOT NULL DEFAULT 0"),
        ("prompt_chars",
         "ALTER TABLE runs ADD COLUMN prompt_chars INTEGER NOT NULL DEFAULT 0"),
        ("context_chars",
         "ALTER TABLE runs ADD COLUMN context_chars INTEGER NOT NULL DEFAULT 0"),
        ("max_turns",
         "ALTER TABLE runs ADD COLUMN max_turns INTEGER NOT NULL DEFAULT 0"),
        ("max_output_tokens",
         "ALTER TABLE runs ADD COLUMN max_output_tokens INTEGER NOT NULL DEFAULT 0"),
        ("token_budget",
         "ALTER TABLE runs ADD COLUMN token_budget INTEGER NOT NULL DEFAULT 0"),
        ("tool_profile",
         "ALTER TABLE runs ADD COLUMN tool_profile TEXT NOT NULL DEFAULT ''"),
        ("budget_outcome",
         "ALTER TABLE runs ADD COLUMN budget_outcome TEXT NOT NULL DEFAULT ''"),
        ("context_meta",
         "ALTER TABLE runs ADD COLUMN context_meta TEXT NOT NULL DEFAULT '{}'"),
    ):
        if col not in runs_cols:
            conn.execute(ddl)

    goals_cols = cols("goals")
    for col, ddl in (
        ("project_id", "ALTER TABLE goals ADD COLUMN project_id TEXT NOT NULL DEFAULT ''"),
        ("mode", "ALTER TABLE goals ADD COLUMN mode TEXT NOT NULL DEFAULT 'cautious'"),
        ("cost_profile", "ALTER TABLE goals ADD COLUMN cost_profile TEXT NOT NULL DEFAULT 'balanced'"),
        ("workspace_mode", "ALTER TABLE goals ADD COLUMN workspace_mode TEXT NOT NULL DEFAULT 'isolated'"),
        ("source_workspace", "ALTER TABLE goals ADD COLUMN source_workspace TEXT NOT NULL DEFAULT ''"),
        ("baseline", "ALTER TABLE goals ADD COLUMN baseline TEXT NOT NULL DEFAULT '{}'"),
        ("max_calls", "ALTER TABLE goals ADD COLUMN max_calls INTEGER NOT NULL DEFAULT 0"),
        ("max_tokens", "ALTER TABLE goals ADD COLUMN max_tokens INTEGER NOT NULL DEFAULT 0"),
        ("max_minutes", "ALTER TABLE goals ADD COLUMN max_minutes INTEGER NOT NULL DEFAULT 0"),
        ("max_parallel", "ALTER TABLE goals ADD COLUMN max_parallel INTEGER NOT NULL DEFAULT 1"),
        ("max_attempts", "ALTER TABLE goals ADD COLUMN max_attempts INTEGER NOT NULL DEFAULT 3"),
    ):
        if col not in goals_cols:
            conn.execute(ddl)

    plans_cols = cols("plans")
    if "complexity" not in plans_cols:
        conn.execute(
            "ALTER TABLE plans ADD COLUMN complexity TEXT NOT NULL DEFAULT 'normal'")
    steps_cols = cols("steps")
    if "parallel_group" not in steps_cols:
        conn.execute(
            "ALTER TABLE steps ADD COLUMN parallel_group TEXT NOT NULL DEFAULT ''")
    for col, ddl in (
        ("model_profile_id",
         "ALTER TABLE steps ADD COLUMN model_profile_id TEXT NOT NULL DEFAULT ''"),
        ("selection_reason",
         "ALTER TABLE steps ADD COLUMN selection_reason TEXT NOT NULL DEFAULT ''"),
    ):
        if col not in steps_cols:
            conn.execute(ddl)

    runs_cols = cols("runs")
    for col, ddl in (
        ("provider",
         "ALTER TABLE runs ADD COLUMN provider TEXT NOT NULL DEFAULT ''"),
        ("model_profile_id",
         "ALTER TABLE runs ADD COLUMN model_profile_id TEXT NOT NULL DEFAULT ''"),
        ("selection_reason",
         "ALTER TABLE runs ADD COLUMN selection_reason TEXT NOT NULL DEFAULT ''"),
        ("failure_type",
         "ALTER TABLE runs ADD COLUMN failure_type TEXT NOT NULL DEFAULT ''"),
        ("interrupted_at",
         "ALTER TABLE runs ADD COLUMN interrupted_at REAL"),
    ):
        if col not in runs_cols:
            conn.execute(ddl)

    conn.execute(
        "INSERT INTO schema_meta (id, version, updated_at) VALUES (1, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET version = excluded.version, "
        "updated_at = excluded.updated_at",
        (SCHEMA_VERSION, time.time()),
    )


def schema_version() -> int:
    rows = query("SELECT version FROM schema_meta WHERE id = 1")
    return int(rows[0]["version"]) if rows else 0


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _row_to_dict(row: sqlite3.Row) -> dict:
    return dict(row)


# ---------- generic helpers ----------

def insert(table: str, data: dict) -> dict:
    keys = ", ".join(data.keys())
    marks = ", ".join("?" for _ in data)
    with _conn() as conn:
        conn.execute(f"INSERT INTO {table} ({keys}) VALUES ({marks})", list(data.values()))
    return data


def update(table: str, key: str, key_val: str, data: dict) -> None:
    if not data:
        return
    sets = ", ".join(f"{k} = ?" for k in data)
    with _conn() as conn:
        conn.execute(f"UPDATE {table} SET {sets} WHERE {key} = ?", [*data.values(), key_val])


def transition_goal(
        goal_id: str, current: str, target: str,
        tick: int, ended_at: float | None = None) -> bool:
    """Atomically transition a goal and append exactly one audit decision."""
    values = ["status = ?"]
    params: list = [target]
    if ended_at is not None:
        values.append("ended_at = ?")
        params.append(ended_at)
    with _conn() as conn:
        cursor = conn.execute(
            f"UPDATE goals SET {', '.join(values)} "
            "WHERE id = ? AND status = ?",
            (*params, goal_id, current))
        if cursor.rowcount != 1:
            return False
        conn.execute(
            "INSERT INTO decisions "
            "(goal_id, tick, kind, content, created_at) "
            "VALUES (?, ?, 'state', ?, ?)",
            (
                goal_id, tick,
                json.dumps(
                    {"from": current, "to": target},
                    ensure_ascii=False),
                time.time(),
            ))
    return True


def get(table: str, key: str, key_val: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute(f"SELECT * FROM {table} WHERE {key} = ?", (key_val,)).fetchone()
    return _row_to_dict(row) if row else None


def query(sql: str, params: tuple = ()) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_dict(r) for r in rows]


# ---------- domain helpers ----------

def list_agents() -> list[dict]:
    return query("SELECT * FROM agents ORDER BY created_at")


def list_goals() -> list[dict]:
    return query("SELECT * FROM goals ORDER BY created_at DESC")


def runs_of_goal(goal_id: str) -> list[dict]:
    rows = query(
        "SELECT * FROM runs WHERE goal_id = ? ORDER BY created_at", (goal_id,))
    for row in rows:
        try:
            row["context_meta"] = json.loads(row.get("context_meta") or "{}")
        except (TypeError, ValueError):
            row["context_meta"] = {}
    return rows


def decisions_of_goal(goal_id: str) -> list[dict]:
    return query("SELECT * FROM decisions WHERE goal_id = ? ORDER BY id", (goal_id,))


def get_roles() -> dict:
    return {r["role"]: r["agent_id"] for r in query("SELECT * FROM roles")}


def set_role(role: str, agent_id: str) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO roles (role, agent_id) VALUES (?, ?) "
            "ON CONFLICT(role) DO UPDATE SET agent_id = excluded.agent_id",
            (role, agent_id),
        )


def add_decision(goal_id: str, tick: int, kind: str, content) -> None:
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False)
    insert("decisions", {
        "goal_id": goal_id, "tick": tick, "kind": kind,
        "content": content, "created_at": time.time(),
    })


def goal_workspace(goal_id: str) -> Path:
    ws = config.WORKSPACES / goal_id
    ws.mkdir(parents=True, exist_ok=True)
    return ws


# ---------- executor pool ----------

def list_executor_pool() -> list[str]:
    """Return list of agent_ids in the executor pool, ordered by add time."""
    return [r["agent_id"] for r in query(
        "SELECT agent_id FROM executor_pool ORDER BY added_at")]


def add_to_executor_pool(agent_id: str) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO executor_pool (agent_id, added_at) VALUES (?, ?)",
            (agent_id, time.time()))


def remove_from_executor_pool(agent_id: str) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM executor_pool WHERE agent_id = ?", (agent_id,))


# ---------- task-selectable model deployments ----------

def upsert_model_profile(profile: dict) -> dict:
    data = {
        "id": profile["id"],
        "name": profile["name"],
        "agent_id": profile["agent_id"],
        "provider": profile.get("provider", ""),
        "model": profile.get("model", ""),
        "base_url": profile.get("base_url", ""),
        "credential_agent_id": profile.get("credential_agent_id", ""),
        "roles": json.dumps(profile.get("roles", ["executor"]),
                            ensure_ascii=False),
        "capabilities": json.dumps(profile.get("capabilities", []),
                                   ensure_ascii=False),
        "quality_rank": int(profile.get("quality_rank", 3)),
        "cost_rank": int(profile.get("cost_rank", 3)),
        "context_window": int(profile.get("context_window", 0)),
        "enabled": 1 if profile.get("enabled", True) else 0,
        "fallback_profile_id": profile.get("fallback_profile_id", ""),
        "description": profile.get("description", ""),
        "created_at": profile.get("created_at", time.time()),
    }
    with _conn() as conn:
        keys = list(data)
        updates = ", ".join(
            f"{key}=excluded.{key}" for key in keys
            if key not in ("id", "created_at"))
        conn.execute(
            f"INSERT INTO model_profiles ({', '.join(keys)}) "
            f"VALUES ({', '.join('?' for _ in keys)}) "
            f"ON CONFLICT(id) DO UPDATE SET {updates}",
            [data[key] for key in keys])
    return get_model_profile(data["id"])


def get_model_profile(profile_id: str) -> dict | None:
    row = get("model_profiles", "id", profile_id)
    if row:
        row["roles"] = json.loads(row.get("roles") or "[]")
        row["capabilities"] = json.loads(row.get("capabilities") or "[]")
        row["enabled"] = bool(row.get("enabled"))
    return row


def list_model_profiles(enabled_only: bool = False) -> list[dict]:
    sql = "SELECT * FROM model_profiles"
    if enabled_only:
        sql += " WHERE enabled = 1"
    sql += " ORDER BY cost_rank, quality_rank DESC, created_at"
    rows = query(sql)
    for row in rows:
        row["roles"] = json.loads(row.get("roles") or "[]")
        row["capabilities"] = json.loads(row.get("capabilities") or "[]")
        row["enabled"] = bool(row.get("enabled"))
    return rows


def delete_model_profile(profile_id: str) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE model_profiles SET fallback_profile_id = '' "
            "WHERE fallback_profile_id = ?", (profile_id,))
        conn.execute("DELETE FROM model_profiles WHERE id = ?", (profile_id,))


# ---------- user actions ----------

def create_user_action(goal_id: str, title: str, instructions: str,
                       run_id: str = "") -> dict:
    ua_id = new_id("ua")
    row = {
        "id": ua_id, "goal_id": goal_id, "run_id": run_id,
        "title": title, "instructions": instructions,
        "status": "pending", "response": "",
        "created_at": time.time(), "resolved_at": None,
    }
    insert("user_actions", row)
    return row


def get_user_action(ua_id: str) -> dict | None:
    return get("user_actions", "id", ua_id)


def pending_user_actions(goal_id: str) -> list[dict]:
    return query(
        "SELECT * FROM user_actions WHERE goal_id = ? AND status = 'pending' ORDER BY created_at",
        (goal_id,))


def resolve_user_action(ua_id: str, response: str) -> bool:
    with _conn() as conn:
        cursor = conn.execute(
            "UPDATE user_actions SET status = 'done', response = ?, "
            "resolved_at = ? WHERE id = ? AND status = 'pending'",
            (response, time.time(), ua_id))
    return cursor.rowcount == 1


# ---------- task-scoped MCP grants and locks ----------

def create_mcp_grant(goal_id: str, run_id: str, server_name: str,
                     access: str, scope: dict, token_hash: str) -> dict:
    if access not in ("read", "write"):
        raise ValueError("MCP access must be 'read' or 'write'")
    row = {
        "id": new_id("grant"), "goal_id": goal_id, "run_id": run_id,
        "server_name": server_name, "access": access, "status": "active",
        "scope": json.dumps(scope, ensure_ascii=False),
        "token_hash": token_hash, "created_at": time.time(),
        "revoked_at": None,
    }
    insert("mcp_grants", row)
    return row


def active_mcp_grant(token_hash: str, server_name: str) -> dict | None:
    rows = query(
        "SELECT * FROM mcp_grants WHERE token_hash = ? AND server_name = ? "
        "AND status = 'active' ORDER BY created_at DESC LIMIT 1",
        (token_hash, server_name),
    )
    if not rows:
        return None
    row = rows[0]
    row["scope"] = json.loads(row.get("scope") or "{}")
    return row


def revoke_mcp_grant(grant_id: str) -> None:
    update("mcp_grants", "id", grant_id, {
        "status": "revoked", "revoked_at": time.time(),
    })


def revoke_run_mcp_grants(run_id: str) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE mcp_grants SET status = 'revoked', revoked_at = ? "
            "WHERE run_id = ? AND status = 'active'",
            (time.time(), run_id))


def add_mcp_audit(grant: dict, tool_name: str, access: str,
                  arguments: dict, outcome: str, detail: str = "") -> None:
    insert("mcp_audit", {
        "grant_id": grant["id"], "goal_id": grant["goal_id"],
        "run_id": grant.get("run_id") or "",
        "server_name": grant["server_name"], "tool_name": tool_name,
        "access": access,
        "arguments": json.dumps(arguments, ensure_ascii=False),
        "outcome": outcome, "detail": detail[:2000],
        "created_at": time.time(),
    })


def acquire_resource_lock(name: str, goal_id: str, run_id: str) -> bool:
    """Acquire a named single-writer lock without stealing it."""
    with _conn() as conn:
        try:
            conn.execute(
                "INSERT INTO resource_locks "
                "(name, holder_run_id, goal_id, acquired_at) VALUES (?, ?, ?, ?)",
                (name, run_id, goal_id, time.time()),
            )
            return True
        except sqlite3.IntegrityError:
            row = conn.execute(
                "SELECT holder_run_id FROM resource_locks WHERE name = ?",
                (name,),
            ).fetchone()
            return bool(row and row["holder_run_id"] == run_id)


def release_resource_lock(name: str, run_id: str) -> bool:
    with _conn() as conn:
        cur = conn.execute(
            "DELETE FROM resource_locks WHERE name = ? AND holder_run_id = ?",
            (name, run_id),
        )
        return cur.rowcount > 0


def release_locks_for_run(run_id: str) -> int:
    with _conn() as conn:
        cur = conn.execute(
            "DELETE FROM resource_locks WHERE holder_run_id = ?", (run_id,))
        return cur.rowcount


# ---------- projects, plans, approvals, and verification evidence ----------

def create_project(name: str, root_path: str, kind: str = "generic",
                   workspace_mode: str = "worktree") -> dict:
    existing = query(
        "SELECT * FROM projects WHERE root_path = ?", (root_path,))
    if existing:
        return existing[0]
    row = {
        "id": new_id("project"), "name": name, "root_path": root_path,
        "kind": kind, "workspace_mode": workspace_mode,
        "created_at": time.time(),
    }
    return insert("projects", row)


def create_plan(goal_id: str, summary: str, steps: list[dict],
                complexity: str = "normal") -> dict:
    versions = query(
        "SELECT COALESCE(MAX(version), 0) AS v FROM plans WHERE goal_id = ?",
        (goal_id,))
    version = int(versions[0]["v"]) + 1
    plan = {
        "id": new_id("plan"), "goal_id": goal_id, "version": version,
        "status": "draft", "summary": summary,
        "complexity": complexity,
        "created_at": time.time(), "approved_at": None,
    }
    insert("plans", plan)
    for position, spec in enumerate(steps, 1):
        insert("steps", {
            "id": new_id("step"), "goal_id": goal_id, "plan_id": plan["id"],
            "position": position, "title": spec["title"],
            "description": spec.get("description", ""),
            "risk": spec.get("risk", "safe"),
            "role": spec.get("role", "executor"),
            "agent_id": spec.get("agent_id", ""),
            "model_profile_id": spec.get("model_profile_id", ""),
            "selection_reason": spec.get("selection_reason", ""),
            "parallel_group": spec.get("parallel_group", ""),
            "status": "pending",
            "acceptance_criteria": json.dumps(
                spec.get("acceptance_criteria", []), ensure_ascii=False),
            "verification_commands": json.dumps(
                spec.get("verification_commands", []), ensure_ascii=False),
            "allowed_paths": json.dumps(
                spec.get("allowed_paths", []), ensure_ascii=False),
            "attempts": 0, "created_at": time.time(),
        })
    return plan_detail(goal_id, version)


def plan_detail(goal_id: str, version: int | None = None) -> dict | None:
    if version is None:
        rows = query(
            "SELECT * FROM plans WHERE goal_id = ? "
            "AND status NOT IN ('rejected','superseded') "
            "ORDER BY version DESC LIMIT 1",
            (goal_id,))
    else:
        rows = query(
            "SELECT * FROM plans WHERE goal_id = ? AND version = ?",
            (goal_id, version))
    if not rows:
        return None
    plan = rows[0]
    steps = query(
        "SELECT * FROM steps WHERE plan_id = ? ORDER BY position",
        (plan["id"],))
    for step in steps:
        for field in (
                "acceptance_criteria", "verification_commands",
                "allowed_paths"):
            step[field] = json.loads(step[field] or "[]")
    plan["steps"] = steps
    return plan


def request_approval(goal_id: str, kind: str, request: dict,
                     step_id: str = "", scope: str = "step") -> dict:
    row = {
        "id": new_id("approval"), "goal_id": goal_id,
        "step_id": step_id, "kind": kind, "status": "pending",
        "scope": scope, "request": json.dumps(request, ensure_ascii=False),
        "response": "", "created_at": time.time(), "resolved_at": None,
    }
    return insert("approvals", row)


def resolve_approval_once(
        approval_id: str, approved: bool,
        response: str = "") -> tuple[dict | None, bool]:
    status = "approved" if approved else "rejected"
    with _conn() as conn:
        cursor = conn.execute(
            "UPDATE approvals SET status = ?, response = ?, "
            "resolved_at = ? WHERE id = ? AND status = 'pending'",
            (status, response, time.time(), approval_id))
        row = conn.execute(
            "SELECT * FROM approvals WHERE id = ?",
            (approval_id,)).fetchone()
    return (_row_to_dict(row) if row else None, cursor.rowcount == 1)


def resolve_approval(approval_id: str, approved: bool,
                     response: str = "") -> dict | None:
    row, _ = resolve_approval_once(approval_id, approved, response)
    return row


def approvals_of_goal(goal_id: str) -> list[dict]:
    rows = query(
        "SELECT * FROM approvals WHERE goal_id = ? ORDER BY created_at",
        (goal_id,))
    for row in rows:
        row["request"] = json.loads(row["request"] or "{}")
    return rows


def add_verification(goal_id: str, step_id: str, criterion_type: str,
                     status: str, command: str = "", cwd: str = "",
                     exit_code: int | None = None, output: str = "",
                     evidence: dict | None = None) -> dict:
    row = {
        "id": new_id("verify"), "goal_id": goal_id,
        "step_id": step_id, "criterion_type": criterion_type,
        "command": command, "cwd": cwd, "status": status,
        "exit_code": exit_code, "output": output[-20000:],
        "evidence": json.dumps(evidence or {}, ensure_ascii=False),
        "created_at": time.time(),
    }
    return insert("verifications", row)


def resolve_verification_once(
        verification_id: str, passed: bool,
        response: str = "") -> tuple[dict | None, bool]:
    status = "passed" if passed else "failed"
    with _conn() as conn:
        cursor = conn.execute(
            "UPDATE verifications SET status = ?, output = ? "
            "WHERE id = ? AND status = 'pending'",
            (status, response[-20000:], verification_id))
        row = conn.execute(
            "SELECT * FROM verifications WHERE id = ?",
            (verification_id,)).fetchone()
    return (_row_to_dict(row) if row else None, cursor.rowcount == 1)


def verifications_of_goal(goal_id: str) -> list[dict]:
    rows = query(
        "SELECT * FROM verifications WHERE goal_id = ? ORDER BY created_at",
        (goal_id,))
    for row in rows:
        row["evidence"] = json.loads(row["evidence"] or "{}")
    return rows
