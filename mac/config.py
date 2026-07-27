"""MAC global configuration."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
DATA_DIR = ROOT / "data"
RUNTIME_DIR = DATA_DIR / "runtime"
PID_PATH = RUNTIME_DIR / "mac.pid"
SERVER_LOG_PATH = RUNTIME_DIR / "server.log"
SERVER_ERROR_LOG_PATH = RUNTIME_DIR / "server-error.log"
RESTART_LOG_PATH = RUNTIME_DIR / "restart.log"
LEGACY_DB_PATH = DATA_DIR / "mac.db"
# Phase-1 schema starts clean; the legacy database remains untouched until the
# user explicitly approves deletion after backup verification.
DB_PATH = DATA_DIR / "mac-v1.db"
WORKSPACES = DATA_DIR / "workspaces"
PRESETS_PATH = ROOT / "presets" / "agents.json"
UI_DIR = Path(__file__).resolve().parent / "ui"
# Increment only when the browser/backend contract becomes incompatible.
API_PROTOCOL_VERSION = 2
# After at least one browser has connected, stop the local service when all
# browser tabs remain closed for this long and no task is actively running.
# Set MAC_AUTO_SHUTDOWN_SECONDS=0 to keep the service alive.
try:
    AUTO_SHUTDOWN_SECONDS = max(
        0, int(os.environ.get("MAC_AUTO_SHUTDOWN_SECONDS", "15")))
except ValueError:
    AUTO_SHUTDOWN_SECONDS = 15

# Stall detection: a run with no output for this many seconds is marked stalled
# and the master is notified (it may then stop/redispatch). 0 = 关闭：
# 沉默不视为异常，只有进程报错（非零退出/启动失败）才触发处理。
STALL_SECONDS = 0
# Max master ticks per goal, guard against runaway loops.
MAX_TICKS = 40
# Max consecutive master failures (unparseable output / no tool calls)
# before auto-pausing. Each failure already involves 2 master calls (original + retry).
MAX_CONSECUTIVE_FAILURES = 3
# Max consecutive "idle" ticks (parseable but no dispatch/followup/stop/finish)
# before auto-pausing. Prevents master from endlessly writing notes/plans
# without actually dispatching work.
MAX_IDLE_TICKS = 5
# Log tail lines included in the master snapshot per active run.
SNAPSHOT_TAIL_LINES = 40
# Master tick subprocess hard timeout (seconds).
MASTER_TIMEOUT = 600

ROLES = ("master", "executor", "reviewer")

# Goal 状态：running ->  正常执行
#            paused  ->  用户手动暂停
#            waiting_user -> 等待用户完成手动操作（编译/测试/评估等）
#            done/failed/stopped -> 终态
GOAL_STATUS_WAITING_USER = "waiting_user"


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    WORKSPACES.mkdir(parents=True, exist_ok=True)
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
