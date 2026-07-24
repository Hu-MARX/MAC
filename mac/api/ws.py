"""WebSocket endpoint for realtime progress."""
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..engine.events import EventBus


def build_ws_router(events: EventBus) -> APIRouter:
    router = APIRouter()

    @router.websocket("/ws")
    async def ws(websocket: WebSocket):
        await websocket.accept()
        events.register(websocket)
        try:
            while True:
                await websocket.receive_text()  # keep-alive / ignore
        except WebSocketDisconnect:
            pass
        finally:
            events.unregister(websocket)

    return router
