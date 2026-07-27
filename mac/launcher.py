"""Stable MAC launcher that captures import and server startup failures."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import time

from . import config


def main() -> None:
    config.ensure_dirs()
    with config.SERVER_LOG_PATH.open(
            "a", encoding="utf-8", buffering=1) as output:
        output.write(
            f"\n--- MAC start {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        with redirect_stdout(output), redirect_stderr(output):
            from .main import main as run_server
            run_server()


if __name__ == "__main__":
    main()
