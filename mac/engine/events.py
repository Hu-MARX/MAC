"""In-process event bus -> WebSocket broadcast."""
import json


class EventBus:
    def __init__(self) -> None:
        self.connections: set = set()

    async def emit(self, type_: str, payload: dict) -> None:
        msg = json.dumps({"type": type_, **payload}, ensure_ascii=False)
        dead = []
        for ws in list(self.connections):
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.connections.discard(ws)

    def register(self, ws) -> None:
        self.connections.add(ws)

    def unregister(self, ws) -> None:
        self.connections.discard(ws)
