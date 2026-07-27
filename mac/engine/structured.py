"""Structured planner and executor sharing MAC's dispatcher and policies."""
from __future__ import annotations

import asyncio
from pathlib import Path

from ..agents import adapter, registry
from . import context_pack, lifecycle, model_router, prompts, store
from .run_policy import (
    planning_risk, prepare_run, should_use_lightweight_plan)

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

    def schedule_verification(self, goal_id: str) -> None:
        self._schedule(self.verify(goal_id))

    def _schedule(self, coroutine) -> None:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def verify(self, goal_id: str) -> None:
        lock = self._locks.setdefault(goal_id, asyncio.Lock())
        async with lock:
            goal = store.get("goals", "id", goal_id)
            if not goal or goal["status"] not in ("implemented", "verifying"):
                return
            if goal["status"] == "verifying":
                store.update("goals", "id", goal_id, {"status": "implemented"})
            await lifecycle.VerificationEngine().verify_goal(goal_id)

    async def generate_plan(self, goal_id: str) -> None:
        lock = self._locks.setdefault(goal_id, asyncio.Lock())
        async with lock:
            goal = store.get("goals", "id", goal_id)
            if not goal or goal["status"] != "planning":
                return
            parsed = None
            lightweight = should_use_lightweight_plan(goal)
            master = self.orch._resolve_agent("master")
            if master and not lightweight:
                prompt = prompts.structured_plan_prompt(
                    goal, self.orch._get_executor_pool_agents(),
                    model_router.prompt_catalog())
                risk = planning_risk(goal)
                profile, reason = model_router.choose(
                    goal, {"role": "master", "risk": risk})
                result = await self.orch._invoke_master(
                    goal, prompt, 0,
                    profile["id"] if profile else "", reason, risk)
                parsed = prompts.parse_structured_plan(result)
            raw_plan = (
                self._lightweight_plan(goal)
                if lightweight else parsed or self._fallback_plan(goal))
            spec = self._normalize_plan(goal, raw_plan)
            plan = store.create_plan(
                goal_id, spec["summary"], spec["steps"],
                complexity=spec["complexity"])
            lifecycle.transition(goal_id, "awaiting_plan_approval")
            store.request_approval(
                goal_id, "plan",
                {"plan_id": plan["id"], "version": plan["version"],
                 "complexity": plan["complexity"]},
                scope="task")
            if lightweight:
                store.add_decision(
                    goal_id, 0, "cost_route",
                    "轻量直达：任务边界明确且风险低，已跳过模型规划与模型审查。")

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
                if store.get("goals", "id", goal_id)["status"] == "paused":
                    return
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
        excluded_agents: set[str] = set()
        excluded_profiles: set[str] = set()
        requested_profile = step.get("model_profile_id", "")
        for attempt in range(int(step.get("attempts") or 0) + 1,
                             max_attempts + 1):
            if step["role"] == "executor" or requested_profile:
                profile, reason = model_router.choose(
                    goal, step, requested_profile, excluded_profiles)
            else:
                profile, reason = None, ""
            agent_id = (
                profile["agent_id"] if profile else
                step.get("agent_id") or self._choose_agent(
                    step["role"], excluded_agents))
            if not agent_id:
                store.add_decision(
                    goal["id"], 0, "error",
                    f"步骤 {step['title']} 没有可用的 {step['role']} Agent")
                return False
            store.update("steps", "id", step["id"], {
                "status": "running", "attempts": attempt,
                "agent_id": agent_id,
                "model_profile_id": profile["id"] if profile else "",
                "selection_reason": reason,
            })
            pack = self._step_context(goal, step)
            run = await self.orch._dispatch(
                goal, step["role"], step["title"], pack.prompt, None,
                agent_id if step["role"] == "executor" else "",
                profile["id"] if profile else "", reason, step["risk"],
                pack.meta)
            if not run:
                return False
            result = await self.orch.disp.wait(run["id"])
            if result and result["status"] == "done":
                reviewer_result = prompts.parse_reviewer_result(
                    result.get("result", ""))
                review_passed = (
                    step["role"] != "reviewer"
                    or (reviewer_result or {}).get("verdict") == "PASS"
                    or "MAC_REVIEW: PASS" in (result.get("result") or ""))
                if not review_passed:
                    store.add_verification(
                        goal["id"], step["id"], "reviewer",
                        "failed", output=result.get("result", ""))
                    feedback = result.get("result", "")
                    if reviewer_result and reviewer_result["blocking_issues"]:
                        feedback = "\n".join(
                            f"- {item}"
                            for item in reviewer_result["blocking_issues"])
                    reworked = await self._rework_after_review(
                        goal, step, feedback)
                    if not reworked:
                        return False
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
            if error_type == "auth_failed":
                store.add_decision(
                    goal["id"], 0, "error",
                    f"{profile['name'] if profile else agent_id} 认证失败；"
                    "已停止自动重试，请检查凭证配置。")
                break
            if error_type == "connection_failed" and attempt < max_attempts:
                delay = min(2 ** (attempt - 1), 8)
                store.add_decision(
                    goal["id"], 0, "note",
                    f"连接失败，{delay} 秒后有限重试当前模型配置。")
                await asyncio.sleep(delay)
            elif profile:
                excluded_profiles.add(profile["id"])
                fallback = model_router.fallback(
                    profile, step["role"], excluded_profiles)
                requested_profile = fallback["id"] if fallback else ""
            else:
                excluded_agents.add(agent_id)
            store.add_decision(
                goal["id"], 0, "note",
                f"步骤 {step['title']} 第 {attempt} 次失败：{error_type}；"
                "将按预算尝试其他 Agent 或缩小重试。")
        store.update("steps", "id", step["id"], {"status": "failed"})
        return False

    async def _rework_after_review(
            self, goal: dict, reviewer_step: dict, feedback: str) -> bool:
        plan = store.plan_detail(goal["id"])
        previous = [
            item for item in (plan or {}).get("steps", [])
            if item["position"] < reviewer_step["position"]
            and item["role"] == "executor"
        ]
        if not previous:
            return False
        target = previous[-1]
        profile_id = target.get("model_profile_id", "")
        reason = "Reviewer 未通过，返回原 Executor 定向修正"
        pack = self._step_context(goal, target)
        prompt = (
            pack.prompt
            + "\n\n【Reviewer 反馈】\n"
            + adapter.cap_text(feedback, 6000)
            + "\n请只修正上述问题，重新执行相关验证，并说明修正证据。")
        meta = dict(pack.meta)
        meta["included"] = [*meta.get("included", []), "reviewer_feedback"]
        meta["chars"] = len(prompt)
        store.update("steps", "id", target["id"], {"status": "running"})
        run = await self.orch._dispatch(
            goal, "executor", target["title"] + "（审查返工）",
            prompt, None, target.get("agent_id", ""),
            profile_id, reason, target["risk"], meta)
        if not run:
            return False
        result = await self.orch.disp.wait(run["id"])
        passed = bool(result and result["status"] == "done")
        store.update("steps", "id", target["id"], {
            "status": "implemented" if passed else "failed",
        })
        store.add_decision(
            goal["id"], 0, "rework",
            f"Reviewer 反馈已返回 {target['title']}；"
            f"返工 {'完成' if passed else '失败'}。")
        return passed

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
    def _step_context(goal: dict, step: dict) -> context_pack.ContextPack:
        plan = store.plan_detail(goal["id"]) or {
            "summary": "", "steps": [], "complexity": "normal"}
        policy = prepare_run(
            goal, step["role"], step["risk"],
            complexity=plan.get("complexity", "normal"))
        return context_pack.build_context(
            goal, plan, step, runs=store.runs_of_goal(goal["id"]),
            verifications=store.verifications_of_goal(goal["id"]),
            max_chars=policy.context_limit)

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
            commands = self._commands(raw.get("verification_commands"))
            criteria = (
                raw.get("acceptance_criteria")
                if isinstance(raw.get("acceptance_criteria"), list)
                else [])
            if commands:
                criteria = [
                    item for item in criteria
                    if not isinstance(item, dict)
                    or item.get("type") != "manual"]
            steps.append({
                "title": str(raw["title"])[:120],
                "description": str(raw.get("description", ""))[:12000],
                "role": role, "risk": risk,
                "agent_id": str(raw.get("agent_id", "")),
                "model_profile_id": str(raw.get("model_profile_id", "")),
                "selection_reason": str(raw.get("selection_reason", ""))[:500],
                "parallel_group": (
                    "" if self._is_unreal(goal)
                    else str(raw.get("parallel_group", ""))[:80]),
                "allowed_paths": self._string_list(raw.get("allowed_paths")),
                "verification_commands": commands,
                "acceptance_criteria": criteria,
            })
        if not steps:
            steps = self._fallback_plan(goal)["steps"]
        if complexity in ("risky", "complex") and not any(
                step["role"] == "reviewer" for step in steps):
            steps.append({
                "title": "独立审查",
                "description": "审查实现是否满足需求、测试是否充分、diff 是否越界。",
                "role": "reviewer", "risk": "safe", "agent_id": "",
                "model_profile_id": "", "selection_reason": "",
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
            "model_profile_id": "", "selection_reason": "",
            "verification_commands": [],
            "acceptance_criteria": (
                [{"type": "git_diff_scope"}]
                if goal.get("workspace_mode") == "worktree" else []),
        }
        return {
            "summary": "根据需求完成实现并提供可验证证据",
            "complexity": complexity, "steps": [step],
        }

    def _lightweight_plan(self, goal: dict) -> dict:
        step = {
            "title": "直接实现并验证",
            "description": goal["brief"] or goal["title"],
            "role": "executor", "risk": "safe", "agent_id": "",
            "parallel_group": "", "allowed_paths": [],
            "model_profile_id": "", "selection_reason": (
                "轻量直达：跳过 Master，使用单个低成本 Executor"),
            "verification_commands": [],
            "acceptance_criteria": (
                [{"type": "git_diff_scope"}]
                if goal.get("workspace_mode") == "worktree" else []),
        }
        return {
            "summary": "轻量直达：单个 Executor 实现并由本地证据验证",
            "complexity": "simple",
            "steps": [step],
        }

    @staticmethod
    def _string_list(value) -> list[str]:
        return [str(item) for item in value] if isinstance(value, list) else []

    @staticmethod
    def _commands(value) -> list[list[str]]:
        if not isinstance(value, list):
            return []
        commands = []
        for command in value:
            if not isinstance(command, list) or not command:
                continue
            normalized = []
            for index, part in enumerate(command):
                text = str(part)
                # Master models occasionally combine Python's module switch
                # and its arguments into one array item. Expand this one
                # unambiguous argv form without invoking a shell.
                if index > 0 and text.startswith("-m "):
                    normalized.extend(text.split())
                else:
                    normalized.append(text)
            commands.append(normalized)
        return commands

    @staticmethod
    def _is_unreal(goal: dict) -> bool:
        project = (
            store.get("projects", "id", goal.get("project_id", ""))
            if goal.get("project_id") else None)
        return bool(project and project.get("kind") == "unreal")
