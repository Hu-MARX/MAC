import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mac import config  # noqa: E402
from mac.engine import store  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setattr(config, "DB_PATH", data / "mac.db")
    monkeypatch.setattr(config, "WORKSPACES", data / "workspaces")
    monkeypatch.setattr(config, "RUNTIME_DIR", data / "runtime")
    monkeypatch.setattr(config, "PID_PATH", data / "runtime" / "mac.pid")
    monkeypatch.setattr(
        config, "SERVER_LOG_PATH", data / "runtime" / "server.log")
    monkeypatch.setattr(
        config, "SERVER_ERROR_LOG_PATH",
        data / "runtime" / "server-error.log")
    monkeypatch.setattr(
        config, "RESTART_LOG_PATH", data / "runtime" / "restart.log")
    monkeypatch.setattr(config, "STALL_SECONDS", 1)
    monkeypatch.setattr(config, "MAX_TICKS", 30)
    config.ensure_dirs()
    store.init_db()
    yield
