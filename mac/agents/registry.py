"""Agent profile registry: CRUD + built-in presets."""
import json
import time

from .. import config
from ..engine import store


def load_presets() -> list[dict]:
    if not config.PRESETS_PATH.exists():
        return []
    return json.loads(config.PRESETS_PATH.read_text(encoding="utf-8"))


def seed_presets() -> None:
    """Insert built-in presets that are not yet registered."""
    existing = {a["id"] for a in store.list_agents()}
    for p in load_presets():
        if p["id"] in existing:
            continue
        add_agent(p["id"], p["name"], p["cli"], p.get("args", []),
                  p.get("env", {}), p.get("notes", ""), p.get("format", ""))


def sync_presets() -> None:
    """Upsert built-in presets (managed by MAC; user-created agents untouched)."""
    for p in load_presets():
        if store.get("agents", "id", p["id"]):
            store.update("agents", "id", p["id"], {
                "name": p["name"], "cli": p["cli"],
                "args": json.dumps(p.get("args", []), ensure_ascii=False),
                "env": json.dumps(p.get("env", {}), ensure_ascii=False),
                "format": p.get("format", ""),
                "notes": p.get("notes", ""),
            })
        else:
            add_agent(p["id"], p["name"], p["cli"], p.get("args", []),
                      p.get("env", {}), p.get("notes", ""), p.get("format", ""))


def upsert_discovered_preset(preset: dict, executable: str) -> dict:
    """Register a supported preset using its discovered executable path."""
    agent_id = preset["id"]
    data = {
        "name": preset["name"],
        "cli": executable,
        "args": json.dumps(preset.get("args", []), ensure_ascii=False),
        "env": json.dumps(preset.get("env", {}), ensure_ascii=False),
        "format": preset.get("format", ""),
        "notes": preset.get("notes", ""),
    }
    if store.get("agents", "id", agent_id):
        store.update("agents", "id", agent_id, data)
    else:
        add_agent(
            agent_id, preset["name"], executable, preset.get("args", []),
            preset.get("env", {}), preset.get("notes", ""),
            preset.get("format", ""))
    return get_agent(agent_id)


def add_agent(agent_id: str, name: str, cli: str, args: list, env: dict | None = None,
              notes: str = "", fmt: str = "", **extra) -> dict:
    data = {
        "id": agent_id,
        "name": name,
        "cli": cli,
        "args": json.dumps(args, ensure_ascii=False),
        "env": json.dumps(env or {}, ensure_ascii=False),
        "format": fmt,
        "provider": extra.get("provider", ""),
        "model": extra.get("model", ""),
        "api_key": extra.get("api_key", ""),
        "base_url": extra.get("base_url", ""),
        "effort": extra.get("effort", ""),
        "notes": notes,
        "description": extra.get("description", ""),
        "created_at": time.time(),
    }
    store.insert("agents", data)
    return get_agent(agent_id)


def update_agent(agent_id: str, **fields) -> None:
    data = {}
    for k in ("name", "cli", "notes", "format", "provider", "model",
              "base_url", "effort", "description"):
        if k in fields and fields[k] is not None:
            data[k] = fields[k]
    # api_key 传空字符串表示保持不变，非空才更新
    if fields.get("api_key"):
        data["api_key"] = fields["api_key"]
    if fields.get("clear_api_key"):
        data["api_key"] = ""
    for k in ("args", "env"):
        if k in fields and fields[k] is not None:
            data[k] = json.dumps(fields[k], ensure_ascii=False)
    store.update("agents", "id", agent_id, data)


def delete_agent(agent_id: str) -> None:
    with store._conn() as conn:
        conn.execute("DELETE FROM agents WHERE id = ?", (agent_id,))


def get_agent(agent_id: str) -> dict | None:
    row = store.get("agents", "id", agent_id)
    if not row:
        return None
    row["args"] = json.loads(row["args"])
    row["env"] = json.loads(row["env"])
    return row
