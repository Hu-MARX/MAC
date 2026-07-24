"""MAC application entry: FastAPI + static UI + websocket."""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import config
from .agents import registry
from .api.routes import build_router
from .api.ws import build_ws_router
from .engine import model_router, store
from .engine.dispatcher import Dispatcher
from .engine.events import EventBus
from .engine.orchestrator import Orchestrator
from .engine.structured import StructuredOrchestrator

DEFAULT_ROLE_MAP = {"master": "kimi", "executor": "hermes", "reviewer": "opencode"}


def create_app() -> FastAPI:
    config.ensure_dirs()
    store.init_db()
    registry.sync_presets()
    # Do not mutate personal CLI MCP configuration on startup. Task-scoped
    # gateways are attached by the dispatcher after explicit authorization.
    roles = store.get_roles()
    for role, agent_id in DEFAULT_ROLE_MAP.items():
        if role not in roles and registry.get_agent(agent_id):
            store.set_role(role, agent_id)
    if not store.list_executor_pool() and registry.get_agent("hermes"):
        store.add_to_executor_pool("hermes")
    # Profiles depend on the runtime being present and the executor pool being
    # established, but they never copy credentials into their own rows.
    model_router.seed_builtin_profiles()

    events = EventBus()
    orch = Orchestrator(Dispatcher(lambda t, p: None), events)
    orch.disp.on_event = orch.handle_run_event
    orch.structured = StructuredOrchestrator(orch)

    # 服务重启恢复：进程已消失的 run 是“中断”而非普通执行失败。
    import time as _time
    for r in store.query("SELECT id FROM runs WHERE status IN ('running','stalled','queued')"):
        store.release_locks_for_run(r["id"])
        store.revoke_run_mcp_grants(r["id"])
        store.update("runs", "id", r["id"], {
            "status": "interrupted", "ended_at": _time.time(),
            "interrupted_at": _time.time(), "failure_type": "service_interrupted",
            "result": "（服务重启，任务中断）",
        })
    for grant in store.query(
            "SELECT id FROM mcp_grants WHERE status = 'active'"):
        store.revoke_mcp_grant(grant["id"])
    interrupted_goals = [g["id"] for g in store.query(
        "SELECT id FROM goals WHERE status = 'running'")]
    structured_recovery = store.query(
        "SELECT id, status FROM goals WHERE status IN "
        "('planning','executing','implemented','verifying')")
    for goal in structured_recovery:
        if goal["status"] == "executing":
            with store._conn() as conn:
                conn.execute(
                    "UPDATE steps SET status = 'pending' "
                    "WHERE goal_id = ? AND status = 'running'",
                    (goal["id"],))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        orch.disp.start_watchdog()
        for gid in interrupted_goals:
            store.add_decision(gid, 0, "note", "服务重启，自动恢复调度")
            orch.schedule_tick(gid, "服务重启后恢复")
        for item in structured_recovery:
            gid, status = item["id"], item["status"]
            store.add_decision(
                gid, 0, "recovery",
                f"服务重启：从 {status} 状态恢复，已清理失效 Run、MCP 授权和写锁。")
            if status == "planning":
                orch.structured.schedule_plan(gid)
            elif status == "executing":
                orch.structured.schedule_execution(gid)
            else:
                orch.structured.schedule_verification(gid)
        yield
        await orch.disp.shutdown()

    app = FastAPI(title="MAC — Multi-Agent Collaboration", lifespan=lifespan)
    app.state.orchestrator = orch
    app.state.events = events
    app.include_router(build_router(orch))
    app.include_router(build_ws_router(events))

    @app.get("/")
    def index():
        return FileResponse(str(config.UI_DIR / "index.html"))

    app.mount("/static", StaticFiles(directory=str(config.UI_DIR)), name="static")
    return app


app = create_app()


def main() -> None:
    import uvicorn
    uvicorn.run("mac.main:app", host="127.0.0.1", port=8420, reload=False)


if __name__ == "__main__":
    main()
