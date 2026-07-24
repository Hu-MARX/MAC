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
    monkeypatch.setattr(config, "STALL_SECONDS", 1)
    monkeypatch.setattr(config, "MAX_TICKS", 30)
    config.ensure_dirs()
    store.init_db()
    yield
