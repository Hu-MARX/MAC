"""MAC application entry: FastAPI + static UI + websocket."""
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import config
from .agents import installation
from .api.routes import build_router
from .api.ws import build_ws_router
from .engine import model_router, store
from .engine.dispatcher import Dispatcher
from .engine.events import EventBus
from .engine.orchestrator import Orchestrator
from .engine.structured import StructuredOrchestrator
from . import runtime

ACTIVE_GOAL_STATES = {
    "running", "planning", "executing", "verifying",
}


def _has_active_work() -> bool:
    placeholders = ",".join("?" for _ in ACTIVE_GOAL_STATES)
    return bool(store.query(
        f"SELECT id FROM goals WHERE status IN ({placeholders}) LIMIT 1",
        tuple(ACTIVE_GOAL_STATES)))


async def _auto_shutdown_watchdog(app: FastAPI, events: EventBus) -> None:
    while True:
        await asyncio.sleep(1)
        idle = events.seconds_without_clients()
        if idle is None or idle < config.AUTO_SHUTDOWN_SECONDS:
            continue
        if _has_active_work():
            continue
        request_shutdown = getattr(app.state, "request_shutdown", None)
        if callable(request_shutdown):
            request_shutdown()
        return


def create_app() -> FastAPI:
    config.ensure_dirs()
    store.init_db()
    installation.scan_and_register()
    # Do not mutate personal CLI MCP configuration on startup. Task-scoped
    # gateways are attached by the dispatcher after explicit authorization.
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
        auto_shutdown_task = None
        if config.AUTO_SHUTDOWN_SECONDS > 0:
            auto_shutdown_task = asyncio.create_task(
                _auto_shutdown_watchdog(app, events))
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
        try:
            yield
        finally:
            if auto_shutdown_task:
                auto_shutdown_task.cancel()
                try:
                    await auto_shutdown_task
                except asyncio.CancelledError:
                    pass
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
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=8420, reload=False))
    app.state.request_shutdown = lambda: setattr(
        server, "should_exit", True)
    def request_restart() -> None:
        runtime.schedule_restart()
        server.should_exit = True
    app.state.request_restart = request_restart
    pid = runtime.register_process()
    try:
        server.run()
    finally:
        runtime.clear_process(pid)


if __name__ == "__main__":
    main()
