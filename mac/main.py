"""MAC application entry: FastAPI + static UI + websocket."""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import config
from .agents import registry
from .api.routes import build_router
from .api.ws import build_ws_router
from .engine import store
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

    events = EventBus()
    orch = Orchestrator(Dispatcher(lambda t, p: None), events)
    orch.disp.on_event = orch.handle_run_event
    orch.structured = StructuredOrchestrator(orch)

    # 服务重启恢复：把中断的 run 标记为失败，运行中的 goal 重新触发 tick
    import time as _time
    for r in store.query("SELECT id FROM runs WHERE status IN ('running','stalled','queued')"):
        store.release_locks_for_run(r["id"])
        store.update("runs", "id", r["id"], {
            "status": "failed", "ended_at": _time.time(),
            "result": "（服务重启，任务中断）",
        })
    interrupted_goals = [g["id"] for g in store.query(
        "SELECT id FROM goals WHERE status = 'running'")]

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        orch.disp.start_watchdog()
        for gid in interrupted_goals:
            store.add_decision(gid, 0, "note", "服务重启，自动恢复调度")
            orch.schedule_tick(gid, "服务重启后恢复")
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
