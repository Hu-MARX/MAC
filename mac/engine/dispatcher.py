"""Async subprocess dispatcher: spawn, log, stall-detect, kill agent runs."""
import asyncio
from contextlib import suppress
import os
import time
from pathlib import Path
from typing import Awaitable, Callable

from .. import config
from ..agents import adapter, registry
from ..engine import store

OnEvent = Callable[[str, dict], Awaitable[None]]


class Dispatcher:
    def __init__(self, on_event: OnEvent, watchdog_interval: float = 5.0):
        self.on_event = on_event          # async (event_type, payload)
        self.procs: dict[str, asyncio.subprocess.Process] = {}
        self.pump_tasks: dict[str, asyncio.Task] = {}
        self.completions: dict[str, asyncio.Event] = {}
        self.runtime_profiles: dict[str, object] = {}
        self.last_output: dict[str, float] = {}
        self.watchdog_interval = watchdog_interval
        self._watchdog: asyncio.Task | None = None

    # ---------- lifecycle ----------

    def start_watchdog(self) -> None:
        if self._watchdog is None:
            self._watchdog = asyncio.create_task(self._watchdog_loop())

    async def shutdown(self) -> None:
        if self._watchdog:
            self._watchdog.cancel()
            with suppress(asyncio.CancelledError):
                await self._watchdog
            self._watchdog = None
        for run_id in list(self.procs):
            await self.stop(run_id)

    # ---------- run control ----------

    async def start(self, run: dict, agent: dict, workspace: Path,
                    mcp_token: str = "") -> None:
        completion = self.completions.setdefault(run["id"], asyncio.Event())
        completion.clear()
        from .budget import BudgetExceeded, check_before_start
        try:
            check_before_start(run["goal_id"], run["id"])
        except BudgetExceeded as exc:
            store.update("runs", "id", run["id"], {
                "status": "failed", "ended_at": time.time(),
                "result": str(exc),
            })
            goal = store.get("goals", "id", run["goal_id"])
            if goal and goal["status"] not in ("done", "accepted", "failed", "cancelled"):
                store.update("goals", "id", run["goal_id"], {"status": "paused"})
                store.add_decision(
                    run["goal_id"], goal.get("tick_count", 0),
                    "budget", str(exc))
            await self.on_event("run_finished", {
                "run_id": run["id"], "goal_id": run["goal_id"],
                "role": run["role"], "status": "failed", "exit_code": None,
            })
            completion.set()
            return
        from .run_artifacts import paths
        artifacts = paths(run["goal_id"], run["id"])
        usage_path = str(artifacts.usage)
        log_path = artifacts.log
        artifacts.directory.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env.update(agent.get("env") or {})
        # Windows 控制台默认 GBK，子进程输出中文易崩；强制 UTF-8
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        if mcp_token:
            env["MAC_RUN_MCP_TOKEN"] = mcp_token
            env["MAC_API_URL"] = os.environ.get(
                "MAC_API_URL", "http://127.0.0.1:8420")
            mac_root = str(Path(__file__).resolve().parent.parent.parent)
            current_pythonpath = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = (
                mac_root + (os.pathsep + current_pythonpath
                            if current_pythonpath else ""))
        agent_adapter = adapter.get_adapter(agent)
        from ..agents import runtime_profile
        profile = None
        try:
            profile = runtime_profile.prepare(
                agent, run, workspace, env) if mcp_token else None
            if profile:
                self.runtime_profiles[run["id"]] = profile
            argv = agent_adapter.build_command(
                agent, run["prompt"], str(workspace), usage_path, env)
            argv = runtime_profile.augment_argv(profile, argv, workspace)
            # 模板里没有 {prompt} 时，prompt 走 stdin（避免 cmd /c 转义破坏长文本）
            via_stdin = "{prompt}" not in " ".join(agent["args"])
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=str(profile.cwd if profile else workspace),
                stdin=asyncio.subprocess.PIPE if via_stdin else None,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
            )
            if via_stdin:
                assert proc.stdin is not None
                proc.stdin.write(run["prompt"].encode("utf-8"))
                await proc.stdin.drain()
                proc.stdin.close()
        except Exception as e:
            runtime_profile.cleanup(
                self.runtime_profiles.pop(run["id"], profile))
            store.update("runs", "id", run["id"], {
                "status": "failed", "ended_at": time.time(),
                "log_path": str(log_path),
                "result": f"启动失败：{e}",
            })
            await self.on_event("run_finished", {
                "run_id": run["id"], "goal_id": run["goal_id"],
                "role": run["role"], "status": "failed", "exit_code": None,
            })
            completion.set()
            return
        now = time.time()
        self.procs[run["id"]] = proc
        self.last_output[run["id"]] = now
        store.update("runs", "id", run["id"], {
            "status": "running", "pid": proc.pid,
            "started_at": now, "last_output_at": now,
            "log_path": str(log_path),
        })
        await self.on_event("run_started", {"run_id": run["id"], "goal_id": run["goal_id"],
                                            "role": run["role"], "title": run["title"]})
        self.pump_tasks[run["id"]] = asyncio.create_task(
            self._pump(run["id"], proc, log_path))

    async def wait(self, run_id: str) -> dict:
        """Block until the run reaches a terminal state; return the run row."""
        row = store.get("runs", "id", run_id)
        if row and row["status"] in ("done", "failed", "stopped", "interrupted"):
            return row
        completion = self.completions.setdefault(run_id, asyncio.Event())
        await completion.wait()
        return store.get("runs", "id", run_id)

    async def stop(self, run_id: str) -> None:
        proc = self.procs.get(run_id)
        row = store.get("runs", "id", run_id)
        if row and row["status"] in ("queued", "running", "stalled"):
            # Set the terminal intent before killing the process so the pump
            # cannot race us and turn a user stop into a failure.
            store.update("runs", "id", run_id,
                         {"status": "stopped", "ended_at": time.time()})
        if proc is not None and proc.returncode is None:
            try:
                if os.name == "nt":
                    killer = await asyncio.create_subprocess_exec(
                        "taskkill", "/T", "/F", "/PID", str(proc.pid),
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    await killer.wait()
                else:
                    proc.kill()
                await asyncio.wait_for(proc.wait(), timeout=5)
            except ProcessLookupError:
                pass
            except asyncio.TimeoutError:
                with suppress(ProcessLookupError, PermissionError):
                    proc.kill()
                with suppress(
                        asyncio.TimeoutError, ProcessLookupError,
                        PermissionError):
                    await asyncio.wait_for(proc.wait(), timeout=5)
            except PermissionError as exc:
                if row:
                    store.add_decision(
                        row["goal_id"], 0, "note",
                        f"Run {run_id} process handle could not be accessed "
                        f"during stop: {exc}. Logical cleanup continued.")

        pump = self.pump_tasks.get(run_id)
        if pump and pump is not asyncio.current_task():
            with suppress(asyncio.TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(pump), timeout=5)
        self._cleanup_run(run_id)
        await self.on_event("run_stopped", {"run_id": run_id,
                                            "goal_id": row["goal_id"] if row else None})

    # ---------- internals ----------

    async def _pump(self, run_id: str, proc, log_path: Path) -> None:
        assert proc.stdout is not None
        with open(log_path, "ab") as logf:
            while True:
                chunk = await proc.stdout.read(4096)
                if not chunk:
                    break
                logf.write(chunk)
                logf.flush()
                self.last_output[run_id] = time.time()
                row = store.get("runs", "id", run_id)
                if row and row["status"] == "stalled":
                    store.update("runs", "id", run_id, {"status": "running"})
                await self.on_event("run_log", {
                    "run_id": run_id,
                    "goal_id": row["goal_id"] if row else None,
                    "chunk": chunk.decode("utf-8", errors="replace"),
                })
        rc = await proc.wait()
        await self._finalize(run_id, rc)

    async def _finalize(self, run_id: str, rc: int) -> None:
        row = store.get("runs", "id", run_id)
        if not row or row["status"] == "stopped":
            self._cleanup_run(run_id)
            return
        log_text = ""
        if row["log_path"] and Path(row["log_path"]).exists():
            log_text = adapter.strip_ansi(
                Path(row["log_path"]).read_text(encoding="utf-8", errors="replace"))
        agent = registry.get_agent(row["agent_id"]) or {
            "cli": "", "format": ""}
        usage_path = str(Path(row["log_path"]).with_suffix(".usage.json")) \
            if row["log_path"] else ""
        result, usage = adapter.get_adapter(agent).parse_output(
            agent, log_text, usage_path)
        status = "done" if rc == 0 else "failed"
        error_type = ""
        if status == "failed":
            error_type = adapter.get_adapter(agent).classify_error(
                rc, log_text)
            store.add_decision(
                row["goal_id"], 0, "note",
                f"Run {run_id} 失败分类：{error_type}。"
                "Master 应判断换 Agent/供应商、缩小任务或停止重试。")
        from .budget import run_outcome
        store.update("runs", "id", run_id, {
            "status": status, "exit_code": rc, "ended_at": time.time(),
            "result": result,
            "tokens_input": usage["input"], "tokens_output": usage["output"],
            "tokens_total": usage["total"],
            "tokens_cache_read": usage.get("cache_read", 0),
            "tokens_cache_write": usage.get("cache_write", 0),
            "tokens_reasoning": usage.get("reasoning", 0),
            "api_calls": usage.get("api_calls", 0),
            "tokens_estimated": 1 if usage["estimated"] else 0,
            "model": usage.get("model") or row.get("model", ""),
            "cost": usage.get("cost"), "failure_type": error_type,
            "budget_outcome": (
                run_outcome(row, usage)
                if status == "done" else "run_failed"),
        })
        from .budget import enforce_after_run
        budget_reason = enforce_after_run(row["goal_id"])
        if budget_reason:
            store.update("runs", "id", run_id, {
                "budget_outcome": "task_budget_exceeded",
            })
        await self.on_event("run_finished", {
            "run_id": run_id, "goal_id": row["goal_id"], "role": row["role"],
            "status": status, "exit_code": rc, "error_type": error_type,
        })
        self._cleanup_run(run_id)

    def _cleanup_run(self, run_id: str) -> None:
        """Release runtime handles and wake every waiter exactly once."""
        self.procs.pop(run_id, None)
        self.last_output.pop(run_id, None)
        self.pump_tasks.pop(run_id, None)
        from ..agents.runtime_profile import cleanup
        profile = self.runtime_profiles.pop(run_id, None)
        cleanup_error = ""
        try:
            if not cleanup(profile):
                cleanup_error = "runtime directory is still in use"
        except Exception as exc:
            cleanup_error = str(exc)
        try:
            if cleanup_error:
                row = store.get("runs", "id", run_id)
                if row:
                    store.add_decision(
                        row["goal_id"], 0, "note",
                        f"Run {run_id} runtime cleanup was deferred: "
                        f"{cleanup_error}. Locks and grants were still released.")
            store.revoke_run_mcp_grants(run_id)
        finally:
            self.completions.setdefault(run_id, asyncio.Event()).set()

    async def _watchdog_loop(self) -> None:
        while True:
            await asyncio.sleep(self.watchdog_interval)
            now = time.time()
            for run_id, last in list(self.last_output.items()):
                if run_id not in self.procs:
                    self.last_output.pop(run_id, None)
                    continue
                row = store.get("runs", "id", run_id)
                if not row or row["status"] not in ("running", "stalled"):
                    continue
                # 心跳：让前端在无输出时也能展示"还在跑"
                await self.on_event("run_heartbeat", {
                    "run_id": run_id, "goal_id": row["goal_id"],
                    "status": row["status"],
                    "elapsed": round(now - (row["started_at"] or now)),
                    "since_output": round(now - last),
                })
                if (config.STALL_SECONDS > 0
                        and now - last > config.STALL_SECONDS
                        and row["status"] == "running"):
                    store.update("runs", "id", run_id, {"status": "stalled"})
                    await self.on_event("run_stalled", {
                        "run_id": run_id, "goal_id": row["goal_id"],
                        "role": row["role"],
                    })
