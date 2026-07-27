"""Goal orchestration: tick loop driving the master agent."""
import asyncio
import json
import time
from pathlib import Path

from .. import config
from ..agents import adapter, registry
from ..engine import prompts, store
from ..engine.dispatcher import Dispatcher
from ..engine.events import EventBus

TERMINAL_GOAL = ("done", "failed", "stopped")


class Orchestrator:
    def __init__(self, dispatcher: Dispatcher, events: EventBus):
        self.disp = dispatcher
        self.events = events
        self.locks: dict[str, asyncio.Lock] = {}

    # ---------- event entry from dispatcher ----------

    async def handle_run_event(self, event_type: str, payload: dict) -> None:
        await self.events.emit(event_type, payload)
        goal_id = payload.get("goal_id")
        if not goal_id:
            return
        run_id = payload.get("run_id", "")
        row = store.get("runs", "id", run_id) if run_id else None
        if row and row["role"] == "master":
            return  # master 自己的运行不触发新 tick
        if event_type in ("run_finished", "run_stalled", "run_stopped"):
            if event_type == "run_finished" and row:
                await self._scan_user_action_markers(goal_id, row)
            self.schedule_tick(goal_id, f"{event_type}: {row['title'] if row else run_id}")

    async def _scan_user_action_markers(self, goal_id: str, run: dict) -> None:
        """子 agent 输出中的 MAC_USER_ACTION 标记 → 转为正式的用户操作请求。"""
        import re
        for m in re.finditer(r"MAC_USER_ACTION:\s*([^|\n]+)\|([^\n]+)",
                             run.get("result") or ""):
            title = m.group(1).strip()[:80] or "需要用户操作"
            instructions = m.group(2).strip()
            ua = store.create_user_action(goal_id, title, instructions, run["id"])
            store.add_decision(goal_id, 0, "note",
                               f"{run['role']} 请求用户操作：{title}")
            await self.events.emit("user_action_requested", {
                "goal_id": goal_id, "ua_id": ua["id"],
                "title": title, "instructions": instructions,
            })

    # ---------- goal lifecycle ----------

    async def create_goal(self, title: str, brief: str) -> dict:
        goal_id = store.new_id("goal")
        ws = store.goal_workspace(goal_id)
        auto_title = not title.strip()
        if auto_title:
            title = (brief.strip()[:18] or "未命名目标") + "…"
        goal = {
            "id": goal_id, "title": title, "brief": brief,
            "status": "running", "workspace": str(ws),
            "tick_count": 0, "summary": "", "created_at": time.time(),
        }
        store.insert("goals", goal)
        store.add_decision(goal_id, 0, "user", f"创建目标：{title}\n{brief}")
        await self.events.emit("goal_created", {"goal_id": goal_id, "title": title})
        if auto_title and brief.strip():
            asyncio.create_task(self._generate_title(goal_id, brief.strip()))
        self.schedule_tick(goal_id, "目标创建")
        return goal

    async def _generate_title(self, goal_id: str, brief: str) -> None:
        """标题留空时：调用 master agent 把需求概括为标题。"""
        agent = self._resolve_agent("master")
        if agent is None:
            return
        goal = store.get("goals", "id", goal_id)
        if not goal:
            return
        prompt = (
            "将以下需求总结为一个简短的中文目标标题（不超过 15 个字，"
            "能概括任务核心）。只输出标题本身，不要引号、不要解释、不要换行。\n\n"
            "需求：\n" + brief[:2000])
        run = {
            "id": store.new_id("run"), "goal_id": goal_id, "role": "master",
            "agent_id": agent["id"], "title": "生成目标标题",
            "prompt": prompt, "status": "queued", "created_at": time.time(),
            "parent_run_id": None,
        }
        store.insert("runs", run)
        from .mcp_policy import McpPolicy, UNREAL_SERVER
        _, token = McpPolicy().issue_grant(
            goal["id"], run["id"], UNREAL_SERVER, "read")
        await self.disp.start(
            run, agent, Path(goal["workspace"]), mcp_token=token)
        try:
            row = await asyncio.wait_for(self.disp.wait(run["id"]), timeout=180)
        except asyncio.TimeoutError:
            await self.disp.stop(run["id"])
            return
        text = (row or {}).get("result", "").strip().splitlines()
        title = text[0].strip().strip('"\'""').strip() if text else ""
        if title and len(title) <= 40:
            store.update("goals", "id", goal_id, {"title": title})
            store.add_decision(goal_id, 0, "note", f"主 agent 生成标题：{title}")
            await self.events.emit("goal_renamed", {"goal_id": goal_id, "title": title})

    def schedule_tick(self, goal_id: str, trigger: str) -> None:
        asyncio.create_task(self.tick(goal_id, trigger))

    async def pause(self, goal_id: str) -> None:
        store.update("goals", "id", goal_id, {"status": "paused"})
        store.add_decision(goal_id, 0, "user", "用户暂停了目标")
        await self.events.emit("goal_paused", {"goal_id": goal_id})

    async def resume(self, goal_id: str) -> None:
        store.update("goals", "id", goal_id, {"status": "running"})
        store.add_decision(goal_id, 0, "user", "用户恢复了目标")
        await self.events.emit("goal_resumed", {"goal_id": goal_id})
        self.schedule_tick(goal_id, "用户恢复目标")

    async def resolve_user_action(self, goal_id: str, ua_id: str,
                                  response: str) -> bool:
        """用户完成了请求的手动操作，恢复目标执行。"""
        action = store.get_user_action(ua_id)
        if not action or action["goal_id"] != goal_id:
            raise KeyError("user action not found")
        changed = store.resolve_user_action(ua_id, response)
        if not changed:
            return False
        store.add_decision(goal_id, 0, "user",
            f"用户完成了手动操作并回复：{response[:500]}")
        goal = store.get("goals", "id", goal_id)
        if goal and goal["status"] == config.GOAL_STATUS_WAITING_USER:
            store.update("goals", "id", goal_id, {"status": "running"})
            await self.events.emit("goal_resumed", {"goal_id": goal_id})
            self.schedule_tick(goal_id, f"用户完成了手动操作：{response[:100]}")
        await self.events.emit("user_action_resolved", {
            "goal_id": goal_id, "ua_id": ua_id, "response": response})
        return True

    async def stop_goal(self, goal_id: str) -> None:
        for r in store.runs_of_goal(goal_id):
            if r["status"] in ("running", "stalled", "queued"):
                await self.disp.stop(r["id"])
        store.update("goals", "id", goal_id,
                     {"status": "stopped", "ended_at": time.time()})
        store.add_decision(goal_id, 0, "user", "用户终止了目标")
        await self.events.emit("goal_stopped", {"goal_id": goal_id})

    async def interrupt_goal(self, goal_id: str) -> None:
        """中断正在进行的任务（可恢复）：杀掉活跃 run，目标转 paused。"""
        for r in store.runs_of_goal(goal_id):
            if r["status"] in ("running", "stalled", "queued"):
                await self.disp.stop(r["id"])
        goal = store.get("goals", "id", goal_id)
        if goal and goal["status"] == "running":
            store.update("goals", "id", goal_id, {"status": "paused"})
        store.add_decision(goal_id, 0, "user",
                           "用户中断了当前任务（可点击恢复继续，或补充新指令）")
        await self.events.emit("goal_paused", {"goal_id": goal_id})

    async def intervene(self, goal_id: str, message: str) -> None:
        store.add_decision(goal_id, 0, "user", f"用户介入：{message}")
        await self.events.emit("goal_intervened", {"goal_id": goal_id})
        self.schedule_tick(goal_id, f"用户介入：{message}")

    # ---------- the tick ----------

    async def tick(self, goal_id: str, trigger: str) -> None:
        lock = self.locks.setdefault(goal_id, asyncio.Lock())
        async with lock:
            try:
                await self._tick_locked(goal_id, trigger)
            except Exception as e:
                store.add_decision(goal_id, 0, "error", f"tick 内部异常：{e!r}")
                await self.events.emit("tick_error", {"goal_id": goal_id, "error": repr(e)})

    async def _tick_locked(self, goal_id: str, trigger: str) -> None:
        goal = store.get("goals", "id", goal_id)
        if not goal or goal["status"] != "running":
            return  # waiting_user / paused / done 等状态都不触发 tick
        tick_no = goal["tick_count"] + 1
        if tick_no > config.MAX_TICKS:
            await self._fail_goal(goal, "tick 次数超过上限，疑似失控")
            return
        store.update("goals", "id", goal_id, {"tick_count": tick_no})
        await self.events.emit("tick_started", {"goal_id": goal_id, "tick": tick_no})

        mode = self._master_mode(self._resolve_agent("master"))
        prompt = self._build_master_prompt(goal, trigger, mode)
        result_text = await self._invoke_master(goal, prompt, tick_no)
        if mode == "mcp":
            await self._tick_mcp(goal, goal_id, tick_no, result_text)
            return
        # JSON 模式
        await self._tick_json(goal, goal_id, tick_no, result_text)

    # ---------- JSON 模式 tick ----------

    async def _tick_json(self, goal: dict, goal_id: str,
                         tick_no: int, result_text: str) -> None:
        actions = prompts.parse_actions(result_text)
        if actions is None:
            retry = await self._invoke_master(
                goal, prompts.correction_prompt(
                    result_text, self._get_executor_pool_agents()), tick_no)
            actions = prompts.parse_actions(retry)
        if actions is None:
            # 连续失败计数：达到上限才暂停
            n = self._bump_fail_count(goal_id)
            if n >= config.MAX_CONSECUTIVE_FAILURES:
                store.add_decision(goal_id, tick_no, "error",
                    f"主 agent 连续 {n} 次输出无法解析，目标已暂停，请人工介入")
                store.update("goals", "id", goal_id, {"status": "paused"})
                await self.events.emit("goal_paused", {"goal_id": goal_id})
            else:
                store.add_decision(goal_id, tick_no, "note",
                    f"主 agent 输出无法解析（第 {n}/{config.MAX_CONSECUTIVE_FAILURES} 次），自动安排下一拍重试")
                if result_text:
                    store.add_decision(goal_id, tick_no, "note",
                        f"上轮原始输出（前200字）：{result_text[:200]}")
                await self._on_tick_done(goal, tick_no, "输出解析失败，自动重试")
            await self.events.emit("tick_finished", {"goal_id": goal_id, "tick": tick_no})
            return

        # 成功解析 -> 重置解析失败计数
        self._reset_fail_count(goal_id)

        # 检查是否包含推进性动作
        if prompts.has_progressive_action(actions):
            self._reset_idle_count(goal_id)
        else:
            # 只写了 note/update_plan，没有推进性动作 -> 空转
            idle_n = self._bump_idle_count(goal_id)
            if idle_n >= config.MAX_IDLE_TICKS:
                # 最后机会：发催促 prompt
                store.add_decision(goal_id, tick_no, "note",
                    f"主 agent 连续 {idle_n} 次未派发任务，发送催促指令")
                nudge_text = await self._invoke_master(
                    goal, prompts.idle_nudge_prompt(
                        idle_n, self._get_executor_pool_agents()), tick_no)
                nudge_actions = prompts.parse_actions(nudge_text)
                if nudge_actions and prompts.has_progressive_action(nudge_actions):
                    self._reset_idle_count(goal_id)
                    await self._execute_actions(goal, tick_no, nudge_actions)
                    await self._on_tick_done(goal, tick_no)
                    return
                # 催促后仍然空转 -> 暂停
                store.add_decision(goal_id, tick_no, "error",
                    f"主 agent 连续 {idle_n} 次未派发任何任务（催促后仍无效），目标已暂停，请人工介入")
                store.update("goals", "id", goal_id, {"status": "paused"})
                await self.events.emit("goal_paused", {"goal_id": goal_id})
                await self.events.emit("tick_finished", {"goal_id": goal_id, "tick": tick_no})
                return
            else:
                store.add_decision(goal_id, tick_no, "note",
                    f"主 agent 本轮未派发任务（第 {idle_n}/{config.MAX_IDLE_TICKS} 次），自动安排下一拍")

        await self._execute_actions(goal, tick_no, actions)
        await self._on_tick_done(goal, tick_no)

    # ---------- MCP 模式 tick ----------

    async def _tick_mcp(self, goal: dict, goal_id: str,
                        tick_no: int, result_text: str) -> None:
        # MCP 模式：动作已通过工具实时执行。action_count 只记推进性动作
        if self._action_count(goal_id, tick_no) > 0:
            self._reset_fail_count(goal_id)
            self._reset_idle_count(goal_id)
            await self._on_tick_done(goal, tick_no)
            return
        engaged = self._master_engaged(goal_id, tick_no, result_text)
        # 纠偏一次：要求用写动作推进
        retry_text = await self._invoke_master(
            goal, prompts.mcp_correction_prompt(
                goal_id, self._get_executor_pool_agents()), tick_no)
        if self._action_count(goal_id, tick_no) > 0:
            self._reset_fail_count(goal_id)
            self._reset_idle_count(goal_id)
            await self._on_tick_done(goal, tick_no)
            return
        if engaged or self._master_engaged(goal_id, tick_no, retry_text):
            # 侦察中：算空转，但有 engagement 不立即惩罚
            idle_n = self._bump_idle_count(goal_id)
            if idle_n >= config.MAX_IDLE_TICKS:
                store.add_decision(goal_id, tick_no, "error",
                    f"主 agent 连续 {idle_n} 次侦察但未产出推进动作，目标已暂停，请人工介入")
                store.update("goals", "id", goal_id, {"status": "paused"})
                await self.events.emit("goal_paused", {"goal_id": goal_id})
                await self.events.emit("tick_finished", {"goal_id": goal_id, "tick": tick_no})
                return
            store.add_decision(goal_id, tick_no, "note",
                f"主 agent 侦察中（未产出推进动作，第 {idle_n}/{config.MAX_IDLE_TICKS} 次），安排下一拍继续")
            await self._on_tick_done(goal, tick_no,
                "主 agent 侦察完成，继续推进（请用 note/dispatch/finish 落实进展）")
            return
        # 完全没干活：失败计数
        n = self._bump_fail_count(goal_id)
        if n >= config.MAX_CONSECUTIVE_FAILURES:
            store.add_decision(goal_id, tick_no, "error",
                f"主 agent 连续 {n} 次未调用任何工具，目标已暂停，请人工介入")
            store.update("goals", "id", goal_id, {"status": "paused"})
            await self.events.emit("goal_paused", {"goal_id": goal_id})
        else:
            store.add_decision(goal_id, tick_no, "note",
                f"主 agent 本轮未调用工具（第 {n}/{config.MAX_CONSECUTIVE_FAILURES} 次），自动安排下一拍重试")
            await self._on_tick_done(goal, tick_no, "主 agent 空转，自动重试")
        await self.events.emit("tick_finished", {"goal_id": goal_id, "tick": tick_no})

    # ---------- tick 收尾 ----------

    async def _on_tick_done(self, goal: dict, tick_no: int,
                            auto_trigger: str | None = None) -> None:
        """tick 结束后的收尾：发事件，必要时自动安排下一拍。

        自动推进逻辑：如果目标仍在 running 状态，且当前没有活跃的执行/审查 run，
        则立即安排下一拍 tick，避免目标卡在"已分析但无人干活"的状态。
        auto_trigger 非空时无条件安排下一拍（用于侦察/重试场景）。
        """
        await self.events.emit("tick_finished", {"goal_id": goal["id"], "tick": tick_no})
        goal_id = goal["id"]
        goal = store.get("goals", "id", goal_id)
        if not goal or goal["status"] != "running":
            return
        if auto_trigger:
            self.schedule_tick(goal_id, auto_trigger)
            return
        # 检查是否有活跃的非 master run（executor/reviewer 正在跑）
        active = [r for r in store.runs_of_goal(goal_id)
                  if r["role"] != "master" and r["status"] in ("running", "stalled", "queued")]
        if not active:
            # 没有活跃任务且目标未完成 -> 主 agent 需要继续推进
            self.schedule_tick(goal_id, "自动推进：当前无活跃任务，继续下一拍")

    # ---------- 连续计数器 ----------

    _fail_counts: dict[str, int] = {}
    _idle_counts: dict[str, int] = {}

    def _bump_fail_count(self, goal_id: str) -> int:
        n = self._fail_counts.get(goal_id, 0) + 1
        self._fail_counts[goal_id] = n
        return n

    def _reset_fail_count(self, goal_id: str) -> None:
        self._fail_counts.pop(goal_id, None)

    def _bump_idle_count(self, goal_id: str) -> int:
        n = self._idle_counts.get(goal_id, 0) + 1
        self._idle_counts[goal_id] = n
        return n

    def _reset_idle_count(self, goal_id: str) -> None:
        self._idle_counts.pop(goal_id, None)

    # ---------- helpers ----------

    def _resolve_agent(self, role: str) -> dict | None:
        agent_id = store.get_roles().get(role)
        if not agent_id:
            return None
        return registry.get_agent(agent_id)

    def _build_master_prompt(self, goal: dict, trigger: str,
                             mode: str = "json") -> str:
        ws = Path(goal["workspace"])
        plan_path = ws / "plan.md"
        plan_text = plan_path.read_text(encoding="utf-8", errors="replace") \
            if plan_path.exists() else ""
        runs = store.runs_of_goal(goal["id"])
        decisions = store.decisions_of_goal(goal["id"])

        def read_log_tail(r: dict) -> str:
            if r["log_path"] and Path(r["log_path"]).exists():
                text = adapter.strip_ansi(
                    Path(r["log_path"]).read_text(encoding="utf-8", errors="replace"))
                return adapter.tail_lines(text, config.SNAPSHOT_TAIL_LINES)
            return ""

        snapshot = prompts.build_snapshot(goal, runs, decisions, plan_text, read_log_tail)
        executor_pool = self._get_executor_pool_agents()
        return prompts.master_prompt(goal, snapshot, trigger, executor_pool, mode)

    def _get_executor_pool_agents(self) -> list[dict]:
        """Return full agent dicts for all agents in the executor pool."""
        pool_ids = store.list_executor_pool()
        result = []
        for aid in pool_ids:
            agent = registry.get_agent(aid)
            if agent:
                result.append(agent)
        return result

    async def _invoke_master(
            self, goal: dict, prompt: str, tick_no: int,
            model_profile_id: str = "", selection_reason: str = "",
            risk: str = "safe") -> str:
        run = await self._dispatch(
            goal, "master", f"master tick #{tick_no}", prompt, None,
            model_profile_id=model_profile_id,
            selection_reason=selection_reason, risk=risk)
        if not run:
            if not self._resolve_agent("master") and not model_profile_id:
                await self._fail_goal(goal, "未配置 master 角色的 agent")
            return ""
        try:
            row = await asyncio.wait_for(self.disp.wait(run["id"]),
                                         timeout=config.MASTER_TIMEOUT)
        except asyncio.TimeoutError:
            await self.disp.stop(run["id"])
            store.add_decision(goal["id"], tick_no, "error", "master tick 超时被终止")
            return ""
        return (row or {}).get("result", "")

    async def _execute_actions(self, goal: dict, tick_no: int, actions: list[dict]) -> None:
        for a in actions:
            store.add_decision(goal["id"], tick_no, "action", a)
            await self._execute_action(goal, tick_no, a)
            # request_user_action 会把目标转为 waiting_user，后续动作不再执行
            if a.get("action") == "request_user_action":
                break

    async def _execute_action(self, goal: dict, tick_no: int, a: dict) -> str:
        """执行单个动作（tick 批量与 MCP 实时调用共用），返回给调用方的反馈文本。"""
        ws = Path(goal["workspace"])
        kind = a.get("action")
        if kind == "note":
            store.add_decision(goal["id"], tick_no, "note", a.get("text", ""))
            return "已记录"
        if kind == "update_plan":
            (ws / "plan.md").write_text(a.get("text", ""), encoding="utf-8")
            store.add_decision(goal["id"], tick_no, "note", "更新了 plan.md")
            return "plan.md 已更新"
        if kind == "dispatch":
            run = await self._dispatch(goal, a.get("role", ""),
                                       a.get("title", "任务"), a.get("prompt", ""),
                                       None, a.get("agent_id", ""))
            return f"已派发，run_id: {run['id']}" if run else "派发失败（见决策流错误）"
        if kind == "followup":
            await self._followup(goal, a.get("run_id", ""), a.get("message", ""))
            return "已跟进"
        if kind == "stop":
            await self.disp.stop(a.get("run_id", ""))
            return "已终止"
        if kind == "finish":
            store.update("goals", "id", goal["id"], {
                "status": "done", "summary": a.get("summary", ""),
                "ended_at": time.time(),
            })
            store.add_decision(goal["id"], tick_no, "finish", a.get("summary", ""))
            await self.events.emit("goal_done", {"goal_id": goal["id"]})
            return "目标已完成"
        if kind == "request_user_action":
            ua = store.create_user_action(
                goal["id"], a.get("title", "需要用户操作"),
                a.get("instructions", ""), a.get("run_id", ""))
            store.update("goals", "id", goal["id"], {
                "status": config.GOAL_STATUS_WAITING_USER})
            store.add_decision(goal["id"], tick_no, "note",
                f"请求用户操作：{a.get('title', '')}")
            await self.events.emit("user_action_requested", {
                "goal_id": goal["id"], "ua_id": ua["id"],
                "title": a.get("title", ""), "instructions": a.get("instructions", "")})
            return f"已请求用户操作（{ua['id']}），目标暂停等待"
        return f"未知动作：{kind}"

    # ---------- MCP 模式：主 agent 通过工具实时调用 ----------

    async def mcp_action(self, goal_id: str, action: str, params: dict) -> str:
        goal = store.get("goals", "id", goal_id)
        if not goal:
            return "错误：目标不存在"
        if goal["status"] != "running":
            return f"目标当前状态为 {goal['status']}，动作被拒绝"
        if action == "list_runs":
            # 只读自查：记为 activity（不计入推进动作数）
            store.add_decision(goal_id, goal["tick_count"], "activity",
                               "list_runs 自查")
            runs = store.runs_of_goal(goal_id)
            lines = [f"{x['id']} [{x['role']}] {x['status']} - {x['title']}"
                     for x in runs]
            return "\n".join(lines) or "（无 run）"
        a = {"action": action, **(params or {})}
        store.add_decision(goal_id, goal["tick_count"], "action", a)
        return await self._execute_action(goal, goal["tick_count"], a)

    def _action_count(self, goal_id: str, tick_no: int) -> int:
        rows = store.query(
            "SELECT COUNT(*) AS c FROM decisions WHERE goal_id = ? AND tick = ? AND kind = 'action'",
            (goal_id, tick_no))
        return rows[0]["c"] if rows else 0

    def _master_engaged(self, goal_id: str, tick_no: int, result_text: str) -> bool:
        """主 agent 这一 tick 是否真的在干活（MCP 自查/内置工具/大量输出）。"""
        rows = store.query(
            "SELECT COUNT(*) AS c FROM decisions WHERE goal_id = ? AND tick = ? AND kind = 'activity'",
            (goal_id, tick_no))
        if rows and rows[0]["c"] > 0:
            return True
        if "mac-orchestrator_" in result_text or '"type": "tool' in result_text:
            return True
        return len(result_text or "") > 800

    @staticmethod
    def _master_mode(agent: dict | None) -> str:
        if not agent:
            return "json"
        pref = agent.get("master_mode") or "auto"
        if pref in ("mcp", "json"):
            return pref
        # Until a per-run isolated MCP profile is attached, JSON is the only
        # mode that cannot accidentally inherit or depend on personal MCPs.
        return "json"

    async def _dispatch(self, goal: dict, role: str, title: str, prompt: str,
                        parent_run_id: str | None, agent_id: str = "",
                        model_profile_id: str = "",
                        selection_reason: str = "",
                        risk: str = "safe",
                        context_meta: dict | None = None) -> dict | None:
        agent = None
        profile = None
        if model_profile_id:
            from . import model_router
            profile = store.get_model_profile(model_profile_id)
            if (not profile or not profile.get("enabled")
                    or role not in profile.get("roles", [])):
                store.add_decision(
                    goal["id"], 0, "error",
                    f"模型配置未授权或不适用于 {role}：{model_profile_id}")
                return None
            agent = model_router.apply_to_agent(profile)
            if not agent:
                return None
            agent_id = profile["agent_id"]
        if agent_id:
            # master 指定了具体执行 agent
            agent = agent or registry.get_agent(agent_id)
            if agent is None:
                store.add_decision(goal["id"], 0, "error",
                                   f"指定的 agent_id 不存在：{agent_id}，dispatch 被跳过")
                return None
            if not profile:
                role = "executor"
        else:
            agent = self._resolve_agent(role)
            if agent is None:
                store.add_decision(goal["id"], 0, "error",
                                   f"角色 {role} 未绑定 agent，dispatch 被跳过")
                return None
        if role in ("executor", "reviewer"):
            # 约定：子 agent 需要用户配合时，用标记行请求人工操作
            prompt += (
                "\n\n【系统约定】如果你在执行中需要用户配合操作（例如手动编译、"
                "在编辑器/引擎中确认效果、人工评估、手动配置等你无法自动完成的事），"
                "请在最终输出中单独一行写：MAC_USER_ACTION: <操作标题> | <给用户的具体操作说明>，"
                "然后完成你能做的部分并正常结束。系统会把你的请求弹给用户，"
                "并把用户的反馈转交主 agent 决定后续（继续执行或进入审查）。")
        from .run_policy import prepare_run
        plan = store.plan_detail(goal["id"])
        complexity = (plan or {}).get("complexity", "normal")
        evidence = prepare_run(
            goal, role, risk, complexity=complexity).evidence(prompt)
        if context_meta:
            evidence["context_meta"] = json.dumps(
                context_meta, ensure_ascii=False)
            evidence["context_chars"] = int(
                context_meta.get("chars") or len(prompt))
        run = {
            "id": store.new_id("run"), "goal_id": goal["id"], "role": role,
            "agent_id": agent["id"], "title": title, "prompt": prompt,
            "status": "queued", "created_at": time.time(),
            "parent_run_id": parent_run_id,
            "provider": (profile or {}).get(
                "provider", agent.get("provider", "")),
            "model": (profile or {}).get("model", agent.get("model", "")),
            "model_profile_id": model_profile_id,
            "selection_reason": selection_reason,
            **evidence,
        }
        store.insert("runs", run)
        from .mcp_policy import McpPolicy, UNREAL_SERVER
        _, token = McpPolicy().issue_grant(
            goal["id"], run["id"], UNREAL_SERVER, "read")
        await self.disp.start(
            run, agent, Path(goal["workspace"]), mcp_token=token)
        return run

    async def _followup(self, goal: dict, run_id: str, message: str) -> None:
        parent = store.get("runs", "id", run_id)
        if not parent:
            store.add_decision(goal["id"], 0, "error",
                               f"followup 目标 run 不存在：{run_id}")
            return
        combined = (
            "【前次任务】\n" + parent["prompt"]
            + "\n\n【前次结果摘要】\n" + adapter.cap_text(parent["result"] or "(无输出)", 4000)
            + "\n\n【新的指令】\n" + message
        )
        await self._dispatch(goal, parent["role"],
                             parent["title"] + "（跟进）", combined, run_id)

    async def _fail_goal(self, goal: dict, reason: str) -> None:
        store.update("goals", "id", goal["id"], {
            "status": "failed", "summary": reason, "ended_at": time.time(),
        })
        store.add_decision(goal["id"], goal["tick_count"], "error", reason)
        await self.events.emit("goal_failed", {"goal_id": goal["id"], "reason": reason})
