"""Structured planner and executor sharing MAC's dispatcher and policies."""
from __future__ import annotations

import asyncio
from pathlib import Path

from ..agents import adapter, registry
from . import lifecycle, prompts, store

COMPLEXITIES = {"simple", "normal", "risky", "complex"}
RISKS = {"safe", "important", "destructive", "external"}


class StructuredOrchestrator:
    def __init__(self, orchestrator):
        self.orch = orchestrator
        self._locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()

    def schedule_plan(self, goal_id: str) -> None:
        self._schedule(self.generate_plan(goal_id))

    def schedule_execution(self, goal_id: str) -> None:
        self._schedule(self.execute(goal_id))

    def _schedule(self, coroutine) -> None:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def generate_plan(self, goal_id: str) -> None:
        lock = self._locks.setdefault(goal_id, asyncio.Lock())
        async with lock:
            goal = store.get("goals", "id", goal_id)
            if not goal or goal["status"] != "planning":
                return
            master = self.orch._resolve_agent("master")
            parsed = None
            if master:
                prompt = prompts.structured_plan_prompt(
                    goal, self.orch._get_executor_pool_agents())
                result = await self.orch._invoke_master(goal, prompt, 0)
                parsed = prompts.parse_structured_plan(result)
            spec = self._normalize_plan(
                goal, parsed or self._fallback_plan(goal))
            plan = store.create_plan(
                goal_id, spec["summary"], spec["steps"],
                complexity=spec["complexity"])
            lifecycle.transition(goal_id, "awaiting_plan_approval")
            store.request_approval(
                goal_id, "plan",
                {"plan_id": plan["id"], "version": plan["version"],
                 "complexity": plan["complexity"]},
                scope="task")

    async def execute(self, goal_id: str) -> None:
        lock = self._locks.setdefault(goal_id, asyncio.Lock())
        async with lock:
            goal = store.get("goals", "id", goal_id)
            if not goal or goal["status"] != "executing":
                return
            plan = store.plan_detail(goal_id)
            if not plan or plan["status"] != "approved":
                return
            steps = plan["steps"]
            index = 0
            while index < len(steps):
                step = steps[index]
                if step["status"] in ("implemented", "verified"):
                    index += 1
                    continue
                if not lifecycle.step_can_execute(goal_id, step["id"]):
                    store.add_decision(
                        goal_id, 0, "note",
                        f"步骤等待审批：{step['title']}")
                    return
                group_name = step.get("parallel_group", "")
                group = [step]
                if (group_name and step["role"] == "executor"
                        and step["risk"] == "safe"):
                    cursor = index + 1
                    while cursor < len(steps):
                        candidate = steps[cursor]
                        if (candidate.get("parallel_group") != group_name
                                or candidate["role"] != "executor"
                                or candidate["risk"] != "safe"):
                            break
                        if not lifecycle.step_can_execute(
                                goal_id, candidate["id"]):
                            return
                        group.append(candidate)
                        cursor += 1
                limit = max(1, min(
                    int(goal.get("max_parallel") or 1), 6))
                semaphore = asyncio.Semaphore(limit)
                if len(group) > 1:
                    available = [
                        agent["id"]
                        for agent in self.orch._get_executor_pool_agents()]
                    if available:
                        group = [
                            {**item, "agent_id": (
                                item.get("agent_id")
                                or available[offset % len(available)])}
                            for offset, item in enumerate(group)
                        ]

                async def run_step(item):
                    async with semaphore:
                        return await self._execute_step(goal, item)

                results = await asyncio.gather(
                    *(run_step(item) for item in group))
                if not all(results):
                    lifecycle.transition(goal_id, "blocked")
                    return
                index += len(group)
            lifecycle.transition(goal_id, "implemented")
            try:
                await lifecycle.VerificationEngine().verify_goal(goal_id)
            except Exception as exc:
                store.add_decision(
                    goal_id, 0, "error", f"自动验证启动失败：{exc}")
                if store.get("goals", "id", goal_id)["status"] == "verifying":
                    lifecycle.transition(goal_id, "implemented")

    async def _execute_step(self, goal: dict, step: dict) -> bool:
        max_attempts = max(1, int(goal.get("max_attempts") or 3))
        excluded = set()
        for attempt in range(int(step.get("attempts") or 0) + 1,
                             max_attempts + 1):
            agent_id = step.get("agent_id") or self._choose_agent(
                step["role"], excluded)
            if not agent_id:
                store.add_decision(
                    goal["id"], 0, "error",
                    f"步骤 {step['title']} 没有可用的 {step['role']} Agent")
                return False
            store.update("steps", "id", step["id"], {
                "status": "running", "attempts": attempt,
                "agent_id": agent_id,
            })
            prompt = self._step_prompt(goal, step)
            run = await self.orch._dispatch(
                goal, step["role"], step["title"], prompt, None,
                agent_id if step["role"] == "executor" else "")
            if not run:
                return False
            result = await self.orch.disp.wait(run["id"])
            if result and result["status"] == "done":
                review_passed = (
                    step["role"] != "reviewer"
                    or "MAC_REVIEW: PASS" in (result.get("result") or ""))
                if not review_passed:
                    store.add_verification(
                        goal["id"], step["id"], "reviewer",
                        "failed", output=result.get("result", ""))
                    excluded.add(agent_id)
                    continue
                store.update("steps", "id", step["id"], {
                    "status": "implemented",
                })
                if step["role"] == "reviewer":
                    store.add_verification(
                        goal["id"], step["id"], "reviewer",
                        "passed", output=result.get("result", ""))
                return True
            agent = registry.get_agent(agent_id) or {"cli": ""}
            error_type = adapter.get_adapter(agent).classify_error(
                (result or {}).get("exit_code"),
                (result or {}).get("result", ""))
            excluded.add(agent_id)
            store.add_decision(
                goal["id"], 0, "note",
                f"步骤 {step['title']} 第 {attempt} 次失败：{error_type}；"
                "将按预算尝试其他 Agent 或缩小重试。")
        store.update("steps", "id", step["id"], {"status": "failed"})
        return False

    def _choose_agent(self, role: str, excluded: set[str]) -> str:
        if role == "reviewer":
            selected = self.orch._resolve_agent("reviewer")
            return selected["id"] if selected and selected["id"] not in excluded else ""
        pool = self.orch._get_executor_pool_agents()
        for agent in pool:
            if agent["id"] not in excluded:
                return agent["id"]
        selected = self.orch._resolve_agent("executor")
        return selected["id"] if selected and selected["id"] not in excluded else ""

    @staticmethod
    def _step_prompt(goal: dict, step: dict) -> str:
        prompt = (
            f"任务：{goal['title']}\n步骤：{step['title']}\n"
            f"说明：{step['description']}\n"
            f"工作区：{goal['workspace']}\n"
            f"允许修改：{step['allowed_paths'] or ['工作区内与本步骤直接相关的文件']}\n"
            "禁止 push、merge、覆盖用户已有改动。完成后说明修改、验证和遗留风险。"
        )
        if step["role"] == "reviewer":
            prompt += (
                "\n你只能审查，不得修改文件。最终输出必须单独包含 "
                "MAC_REVIEW: PASS 或 MAC_REVIEW: FAIL；FAIL 时列出阻断问题。")
        return prompt

    def _normalize_plan(self, goal: dict, spec: dict) -> dict:
        complexity = spec.get("complexity", "normal")
        if complexity not in COMPLEXITIES:
            complexity = "normal"
        steps = []
        for raw in spec.get("steps", [])[:20]:
            if not isinstance(raw, dict) or not str(raw.get("title", "")).strip():
                continue
            role = raw.get("role", "executor")
            if role not in ("executor", "reviewer"):
                role = "executor"
            risk = raw.get("risk", "safe")
            if risk not in RISKS:
                risk = "important"
            steps.append({
                "title": str(raw["title"])[:120],
                "description": str(raw.get("description", ""))[:12000],
                "role": role, "risk": risk,
                "agent_id": str(raw.get("agent_id", "")),
                "parallel_group": (
                    "" if self._is_unreal(goal)
                    else str(raw.get("parallel_group", ""))[:80]),
                "allowed_paths": self._string_list(raw.get("allowed_paths")),
                "verification_commands": self._commands(
                    raw.get("verification_commands")),
                "acceptance_criteria": (
                    raw.get("acceptance_criteria")
                    if isinstance(raw.get("acceptance_criteria"), list)
                    else []),
            })
        if not steps:
            steps = self._fallback_plan(goal)["steps"]
        if complexity in ("risky", "complex") and not any(
                step["role"] == "reviewer" for step in steps):
            steps.append({
                "title": "独立审查",
                "description": "审查实现是否满足需求、测试是否充分、diff 是否越界。",
                "role": "reviewer", "risk": "safe", "agent_id": "",
                "parallel_group": "", "allowed_paths": [],
                "verification_commands": [], "acceptance_criteria": [],
            })
        if complexity == "simple":
            steps = [next(
                (step for step in steps if step["role"] == "executor"),
                steps[0])]
        return {
            "summary": str(spec.get("summary") or "执行并验证任务"),
            "complexity": complexity, "steps": steps,
        }

    def _fallback_plan(self, goal: dict) -> dict:
        text = f"{goal['title']} {goal['brief']}".lower()
        risky = any(word in text for word in (
            "删除", "迁移", "安全", "权限", "支付", "发布", "蓝图", "关卡",
            "delete", "security", "deploy", "migration"))
        complex_task = len(text) > 700 or any(word in text for word in (
            "架构", "重构", "多模块", "复杂", "orchestrator", "architecture"))
        complexity = "complex" if complex_task else (
            "risky" if risky else ("normal" if goal.get("project_id") else "simple"))
        step = {
            "title": "实现任务",
            "description": goal["brief"] or goal["title"],
            "role": "executor",
            "risk": "important" if risky else "safe",
            "agent_id": "", "parallel_group": "", "allowed_paths": [],
            "verification_commands": [],
            "acceptance_criteria": (
                [{"type": "git_diff_scope"}]
                if goal.get("workspace_mode") == "worktree" else []),
        }
        return {
            "summary": "根据需求完成实现并提供可验证证据",
            "complexity": complexity, "steps": [step],
        }

    @staticmethod
    def _string_list(value) -> list[str]:
        return [str(item) for item in value] if isinstance(value, list) else []

    @staticmethod
    def _commands(value) -> list[list[str]]:
        if not isinstance(value, list):
            return []
        return [
            [str(part) for part in command]
            for command in value
            if isinstance(command, list) and command
        ]

    @staticmethod
    def _is_unreal(goal: dict) -> bool:
        project = (
            store.get("projects", "id", goal.get("project_id", ""))
            if goal.get("project_id") else None)
        return bool(project and project.get("kind") == "unreal")
