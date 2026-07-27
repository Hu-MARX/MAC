"""Process ownership, runtime logs, and detached restart support."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import time

from . import config


def register_process(pid: int | None = None) -> int:
    """Record the one MAC server process callers are allowed to manage."""
    config.ensure_dirs()
    owned_pid = int(pid or os.getpid())
    config.PID_PATH.write_text(str(owned_pid), encoding="ascii")
    return owned_pid


def read_pid() -> int | None:
    try:
        value = int(config.PID_PATH.read_text(encoding="ascii").strip())
        return value if value > 0 else None
    except (FileNotFoundError, ValueError, OSError):
        return None


def clear_process(pid: int | None = None) -> None:
    """Remove the PID file only when it still belongs to this process."""
    expected = int(pid or os.getpid())
    if read_pid() != expected:
        return
    try:
        config.PID_PATH.unlink()
    except FileNotFoundError:
        pass


def process_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, SystemError, ValueError):
        return False


def runtime_snapshot(tail: int = 120) -> dict:
    pid = read_pid()
    output = tail_log(tail)
    errors = _tail_path(config.SERVER_ERROR_LOG_PATH, tail)
    combined = output
    if errors:
        combined += (
            ("\n\n" if combined else "")
            + "--- stderr ---\n" + errors)
    return {
        "pid": pid,
        "running": bool(pid and process_exists(pid)),
        "pid_path": str(config.PID_PATH),
        "log_path": str(config.SERVER_LOG_PATH),
        "error_log_path": str(config.SERVER_ERROR_LOG_PATH),
        "log": combined,
    }


def tail_log(lines: int = 120) -> str:
    return _tail_path(config.SERVER_LOG_PATH, lines)


def _tail_path(path: Path, lines: int) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return ""
    return "\n".join(content.splitlines()[-max(1, min(lines, 500)):])


def schedule_restart(pid: int | None = None) -> None:
    """Start a detached helper that relaunches MAC after this PID exits."""
    current_pid = int(pid or os.getpid())
    flags = 0
    kwargs: dict = {"close_fds": True}
    if os.name == "nt":
        flags = (
            subprocess.CREATE_NEW_PROCESS_GROUP
            | subprocess.DETACHED_PROCESS
            | subprocess.CREATE_BREAKAWAY_FROM_JOB)
        kwargs["creationflags"] = flags
    else:
        kwargs["start_new_session"] = True
    config.ensure_dirs()
    with config.RESTART_LOG_PATH.open(
            "a", encoding="utf-8", buffering=1) as helper_log:
        helper_log.write(
            f"schedule restart for PID {current_pid} at "
            f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        subprocess.Popen(
            [
                sys.executable, "-m", "mac.runtime",
                "restart-helper", "--pid", str(current_pid),
            ],
            cwd=str(config.ROOT),
            stdout=helper_log,
            stderr=subprocess.STDOUT,
            **kwargs,
        )


def _restart_helper(pid: int) -> int:
    print(f"restart helper waiting for PID {pid}", flush=True)
    deadline = time.monotonic() + 30
    while process_exists(pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    if process_exists(pid):
        print(f"PID {pid} did not exit before timeout", flush=True)
        return 1
    config.ensure_dirs()
    kwargs: dict = {"close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(
        [sys.executable, "-m", "mac.launcher"],
        cwd=str(config.ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **kwargs,
    )
    print("replacement MAC process launched", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    helper = subparsers.add_parser("restart-helper")
    helper.add_argument("--pid", type=int, required=True)
    args = parser.parse_args(argv)
    if args.command == "restart-helper":
        return _restart_helper(args.pid)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
