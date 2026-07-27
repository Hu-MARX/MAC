"""Structured goal lifecycle and evidence-based acceptance."""
import asyncio
import hashlib
import json
from pathlib import Path
import sys

from . import store

TERMINAL = {"accepted", "failed", "cancelled"}
TRANSITIONS = {
    "draft": {"planning", "cancelled"},
    "planning": {"awaiting_plan_approval", "blocked", "failed", "cancelled"},
    "awaiting_plan_approval": {"executing", "cancelled"},
    "executing": {"implemented", "awaiting_plan_approval", "waiting_user", "paused", "blocked", "failed", "cancelled"},
    "implemented": {"verifying", "awaiting_plan_approval", "waiting_user", "failed", "cancelled"},
    "verifying": {"verified", "implemented", "waiting_user", "failed", "cancelled"},
    "verified": {"awaiting_acceptance", "implemented", "cancelled"},
    "awaiting_acceptance": {"accepted", "implemented", "cancelled"},
    "waiting_user": {"executing", "verifying", "cancelled"},
    "paused": {"executing", "cancelled"},
    "blocked": {"executing", "awaiting_plan_approval", "cancelled"},
}


def transition(goal_id: str, target: str) -> dict:
    goal = store.get("goals", "id", goal_id)
    if not goal:
        raise KeyError(f"goal not found: {goal_id}")
    current = goal["status"]
    if current == target:
        return goal
    if target not in TRANSITIONS.get(current, set()):
        raise ValueError(f"invalid goal transition: {current} -> {target}")
    ended_at = None
    if target in TERMINAL:
        import time
        ended_at = time.time()
    changed = store.transition_goal(
        goal_id, current, target, goal.get("tick_count", 0), ended_at)
    latest = store.get("goals", "id", goal_id)
    if changed or (latest and latest["status"] == target):
        return latest
    latest_status = latest["status"] if latest else "missing"
    raise ValueError(
        f"concurrent goal transition: expected {current}, "
        f"found {latest_status}, target {target}")


def approve_plan(goal_id: str, approval_id: str,
                 response: str = "") -> dict:
    from .mode_policy import evaluate
    approval = store.get("approvals", "id", approval_id)
    if not approval or approval["goal_id"] != goal_id:
        raise KeyError("approval not found")
    if approval["kind"] != "plan":
        raise ValueError("approval is not a plan approval")
    resolved, changed = store.resolve_approval_once(
        approval_id, True, response)
    if not changed:
        if resolved and resolved["status"] == "approved":
            return store.get("goals", "id", goal_id)
        raise ValueError("plan approval was already rejected")
    plan = store.plan_detail(goal_id)
    if not plan:
        raise ValueError("goal has no plan")
    store.update("plans", "id", plan["id"], {
        "status": "approved", "approved_at": __import__("time").time(),
    })
    goal = store.get("goals", "id", goal_id)
    for step in plan["steps"]:
        decision = evaluate(
            goal.get("mode") or "cautious", "step",
            risk=step.get("risk") or "safe", planned=True)
        if decision.required:
            store.request_approval(
                goal_id, "step", {
                    "step_id": step["id"], "title": step["title"],
                    "reason": decision.reason, "risk": step["risk"],
                },
                step_id=step["id"], scope=decision.suggested_scope)
    return transition(goal_id, "executing")


def reject_plan(goal_id: str, approval_id: str,
                response: str = "") -> dict:
    approval = store.get("approvals", "id", approval_id)
    if not approval or approval["goal_id"] != goal_id:
        raise KeyError("approval not found")
    resolved, changed = store.resolve_approval_once(
        approval_id, False, response)
    if not changed:
        if resolved and resolved["status"] == "rejected":
            return store.get("goals", "id", goal_id)
        raise ValueError("plan approval was already approved")
    return transition(goal_id, "cancelled")


def step_can_execute(goal_id: str, step_id: str) -> bool:
    approvals = store.query(
        "SELECT status FROM approvals WHERE goal_id = ? AND step_id = ? "
        "AND kind = 'step' ORDER BY created_at",
        (goal_id, step_id))
    return not approvals or all(row["status"] == "approved" for row in approvals)


class VerificationEngine:
    def __init__(self, command_timeout: float = 300):
        self.command_timeout = command_timeout

    async def verify_goal(self, goal_id: str) -> dict:
        goal = store.get("goals", "id", goal_id)
        if not goal:
            raise KeyError("goal not found")
        if goal["status"] == "implemented":
            transition(goal_id, "verifying")
        elif goal["status"] != "verifying":
            raise ValueError("goal must be implemented before verification")
        plan = store.plan_detail(goal_id)
        if not plan or plan["status"] != "approved":
            raise ValueError("approved plan required")

        passed = True
        waiting_user = False
        for step in plan["steps"]:
            step_passed = True
            criteria = list(step["acceptance_criteria"])
            criteria.extend({
                "type": "command", "argv": argv,
            } for argv in step["verification_commands"])
            for criterion in criteria:
                status = await self._verify_criterion(goal, step, criterion)
                if status == "pending":
                    waiting_user = True
                    step_passed = False
                elif status != "passed":
                    passed = False
                    step_passed = False
            store.update("steps", "id", step["id"], {
                "status": "verified" if step_passed else "implemented",
            })

        if waiting_user:
            transition(goal_id, "waiting_user")
        elif passed:
            transition(goal_id, "verified")
            transition(goal_id, "awaiting_acceptance")
        else:
            transition(goal_id, "implemented")
        return {
            "goal": store.get("goals", "id", goal_id),
            "passed": passed and not waiting_user,
            "waiting_user": waiting_user,
            "verifications": store.verifications_of_goal(goal_id),
        }

    async def _verify_criterion(self, goal: dict, step: dict,
                                criterion: dict) -> str:
        kind = criterion.get("type", "")
        if kind == "file_exists":
            return self._file_exists(goal, step, criterion)
        if kind == "command":
            return await self._command(goal, step, criterion)
        if kind == "git_diff_scope":
            return await self._git_diff_scope(goal, step, criterion)
        if kind in ("manual", "pie", "visual"):
            existing = store.query(
                "SELECT status FROM verifications WHERE goal_id = ? "
                "AND step_id = ? AND criterion_type = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (goal["id"], step["id"], kind))
            if existing and existing[0]["status"] in ("passed", "failed"):
                return existing[0]["status"]
            store.add_verification(
                goal["id"], step["id"], kind, "pending",
                evidence={"instructions": criterion.get("instructions", "")})
            return "pending"
        store.add_verification(
            goal["id"], step["id"], kind or "unknown", "failed",
            output="不支持的验收条件")
        return "failed"

    @staticmethod
    def _safe_path(workspace: Path, relative: str) -> Path:
        target = (workspace / relative).resolve()
        if target != workspace and workspace not in target.parents:
            raise PermissionError(f"验收路径越界：{relative}")
        return target

    def _file_exists(self, goal: dict, step: dict, criterion: dict) -> str:
        workspace = Path(goal["workspace"]).resolve()
        relative = criterion.get("path", "")
        try:
            target = self._safe_path(workspace, relative)
            exists = target.is_file()
        except PermissionError as exc:
            exists = False
            target = workspace
            detail = str(exc)
        else:
            detail = ""
        evidence = {}
        if exists:
            evidence["sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()
            evidence["path"] = relative
        store.add_verification(
            goal["id"], step["id"], "file_exists",
            "passed" if exists else "failed", output=detail,
            evidence=evidence)
        return "passed" if exists else "failed"

    async def _command(self, goal: dict, step: dict, criterion: dict) -> str:
        argv = criterion.get("argv")
        if not isinstance(argv, list) or not argv or not all(
                isinstance(part, str) for part in argv):
            store.add_verification(
                goal["id"], step["id"], "command", "failed",
                output="验证命令必须是非空字符串数组")
            return "failed"
        workspace = Path(goal["workspace"]).resolve()
        resolved_argv = list(argv)
        if resolved_argv[0].lower() in ("python", "python3", "python.exe"):
            resolved_argv[0] = sys.executable
        try:
            proc = await asyncio.create_subprocess_exec(
                *resolved_argv, cwd=str(workspace),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT)
            output, _ = await asyncio.wait_for(
                proc.communicate(), timeout=self.command_timeout)
            text = output.decode("utf-8", errors="replace")
            passed = proc.returncode == 0
            exit_code = proc.returncode
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            text, passed, exit_code = "验证命令超时", False, None
        except Exception as exc:
            text, passed, exit_code = str(exc), False, None
        store.add_verification(
            goal["id"], step["id"], "command",
            "passed" if passed else "failed",
            command=json.dumps(argv, ensure_ascii=False),
            cwd=str(workspace), exit_code=exit_code, output=text)
        return "passed" if passed else "failed"

    async def _git_diff_scope(self, goal: dict, step: dict,
                              criterion: dict) -> str:
        allowed_value = (
            criterion.get("allowed_paths") or step["allowed_paths"])
        if not allowed_value and criterion.get("path"):
            allowed_value = [
                item.strip()
                for item in str(criterion["path"]).split(",")
                if item.strip()]
        if isinstance(allowed_value, str):
            allowed_value = [allowed_value]
        allowed = tuple(
            str(prefix).strip().replace("\\", "/").rstrip("/")
            for prefix in allowed_value
            if str(prefix).strip())
        workspace = Path(goal["workspace"]).resolve()
        proc = await asyncio.create_subprocess_exec(
            "git", "status", "--porcelain=v1", "--untracked-files=all",
            cwd=str(workspace), stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT)
        output, _ = await proc.communicate()
        text = output.decode("utf-8", errors="replace")
        files = []
        ignored_system_files = []
        for line in text.splitlines():
            if len(line) < 4:
                continue
            path = line[3:].strip().strip('"').replace("\\", "/")
            if " -> " in path:
                path = path.split(" -> ", 1)[1]
            if path.startswith("logs/"):
                ignored_system_files.append(path)
            elif path:
                files.append(path)
        outside = [
            path for path in files
            if allowed and not any(
                prefix in ("", ".")
                or path == prefix
                or path.startswith(f"{prefix}/")
                for prefix in allowed)]
        passed = proc.returncode == 0 and not outside
        store.add_verification(
            goal["id"], step["id"], "git_diff_scope",
            "passed" if passed else "failed",
            command='["git","status","--porcelain=v1","--untracked-files=all"]',
            cwd=str(workspace), exit_code=proc.returncode, output=text,
            evidence={
                "files": files, "outside_scope": outside,
                "ignored_system_files": ignored_system_files,
            })
        return "passed" if passed else "failed"
