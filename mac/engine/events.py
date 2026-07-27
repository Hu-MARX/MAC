"""In-process event bus -> WebSocket broadcast."""
import json
import time


class EventBus:
    def __init__(self) -> None:
        self.connections: set = set()
        self.ever_connected = False
        self.empty_since: float | None = None

    async def emit(self, type_: str, payload: dict) -> None:
        msg = json.dumps({"type": type_, **payload}, ensure_ascii=False)
        dead = []
        for ws in list(self.connections):
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.unregister(ws)

    def register(self, ws) -> None:
        self.connections.add(ws)
        self.ever_connected = True
        self.empty_since = None

    def unregister(self, ws) -> None:
        self.connections.discard(ws)
        if self.ever_connected and not self.connections:
            self.empty_since = time.monotonic()

    def seconds_without_clients(self) -> float | None:
        if not self.ever_connected or self.connections:
            return None
        if self.empty_since is None:
            return 0.0
        return max(0.0, time.monotonic() - self.empty_since)
