"""SQLite persistence for MAC. Stdlib sqlite3, rows returned as dicts."""
import json
import sqlite3
import time
import uuid
from pathlib import Path

from .. import config

SCHEMA = """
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
    tokens_estimated INTEGER NOT NULL DEFAULT 1,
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
    """Add columns introduced after the initial schema."""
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
        ("tokens_estimated", "ALTER TABLE runs ADD COLUMN tokens_estimated INTEGER NOT NULL DEFAULT 1"),
        ("model", "ALTER TABLE runs ADD COLUMN model TEXT NOT NULL DEFAULT ''"),
        ("cost", "ALTER TABLE runs ADD COLUMN cost REAL"),
    ):
        if col not in runs_cols:
            conn.execute(ddl)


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
    return query("SELECT * FROM runs WHERE goal_id = ? ORDER BY created_at", (goal_id,))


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


def resolve_user_action(ua_id: str, response: str) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE user_actions SET status = 'done', response = ?, resolved_at = ? WHERE id = ?",
            (response, time.time(), ua_id))
