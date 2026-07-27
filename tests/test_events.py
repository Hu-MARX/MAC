import asyncio

from fastapi import FastAPI

from mac.engine.events import EventBus


class FakeWebSocket:
    pass


def test_event_bus_tracks_when_last_browser_disconnects(monkeypatch):
    now = iter([100.0, 112.5])
    monkeypatch.setattr("mac.engine.events.time.monotonic", lambda: next(now))
    events = EventBus()
    first = FakeWebSocket()
    second = FakeWebSocket()

    assert events.seconds_without_clients() is None
    events.register(first)
    events.register(second)
    assert events.seconds_without_clients() is None
    events.unregister(first)
    assert events.seconds_without_clients() is None
    events.unregister(second)
    assert events.seconds_without_clients() == 12.5


def test_reconnecting_browser_cancels_empty_lease():
    events = EventBus()
    browser = FakeWebSocket()

    events.register(browser)
    events.unregister(browser)
    assert events.empty_since is not None
    events.register(browser)

    assert events.empty_since is None
    assert events.seconds_without_clients() is None


def test_auto_shutdown_requests_graceful_server_exit(monkeypatch):
    from mac import main

    app = FastAPI()
    events = EventBus()
    events.ever_connected = True
    events.empty_since = 0.0
    requested = []
    app.state.request_shutdown = lambda: requested.append(True)

    async def no_wait(_):
        return None

    monkeypatch.setattr(main.asyncio, "sleep", no_wait)
    monkeypatch.setattr(main.config, "AUTO_SHUTDOWN_SECONDS", 0)
    monkeypatch.setattr(main, "_has_active_work", lambda: False)

    asyncio.run(main._auto_shutdown_watchdog(app, events))

    assert requested == [True]
