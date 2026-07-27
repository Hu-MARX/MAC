"""REST API for MAC."""
import json
from pathlib import Path
import shutil

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..agents import registry
from ..engine import model_router, store
from ..engine.orchestrator import Orchestrator


class AgentIn(BaseModel):
    name: str
    cli: str
    args: list[str] = []
    env: dict = {}
    format: str | None = None
    notes: str = ""
    provider: str = ""
    model: str = ""
    api_key: str = ""
    base_url: str = ""
    effort: str = ""
    description: str = ""
    clear_api_key: bool = False


class ModelsIn(BaseModel):
    base_url: str
    api_key: str = ""
    agent_id: str = ""


class RoleIn(BaseModel):
    agent_id: str


class ModelProfileIn(BaseModel):
    name: str
    agent_id: str
    provider: str = ""
    model: str = ""
    base_url: str = ""
    credential_agent_id: str = ""
    roles: list[str] = ["executor"]
    capabilities: list[str] = []
    quality_rank: int = 3
    cost_rank: int = 3
    context_window: int = 0
    enabled: bool = True
    fallback_profile_id: str = ""
    description: str = ""


class GoalIn(BaseModel):
    title: str = ""
    brief: str = ""


class InterveneIn(BaseModel):
    message: str


class UserActionResolveIn(BaseModel):
    response: str = ""


class McpActionIn(BaseModel):
    goal_id: str
    action: str
    params: dict = {}


class McpGatewayCallIn(BaseModel):
    token: str
    server_name: str
    tool_name: str
    arguments: dict = {}


class StructuredGoalIn(BaseModel):
    title: str
    brief: str = ""
    project_path: str = ""
    mode: str = "cautious"
    cost_profile: str = "balanced"
    workspace_mode: str = "auto"
    max_calls: int | None = None
    max_tokens: int | None = None
    max_minutes: int | None = None
    max_parallel: int | None = None
    max_attempts: int | None = None
    auto_plan: bool = True


class StructuredPlanIn(BaseModel):
    summary: str
    steps: list[dict]
    complexity: str = "normal"


class ApprovalResolveIn(BaseModel):
    approved: bool
    response: str = ""


class BudgetChangeIn(BaseModel):
    max_calls: int | None = None
    max_tokens: int | None = None
    max_minutes: int | None = None
    max_parallel: int | None = None
    max_attempts: int | None = None
    reason: str = ""


class VerificationResolveIn(BaseModel):
    passed: bool
    response: str = ""


class RestartIn(BaseModel):
    force: bool = False


def _validate_plan_steps(steps: list[dict]) -> None:
    if not steps or any(not step.get("title") for step in steps):
        raise HTTPException(400, "plan requires titled steps")
    for step in steps:
        commands = step.get("verification_commands", [])
        if not isinstance(commands, list) or any(
                not isinstance(command, list)
                or not command
                or not all(
                    isinstance(part, str) and part
                    for part in command)
                for command in commands):
            raise HTTPException(
                400,
                "verification_commands must be a list of non-empty "
                "string argv arrays")


def build_router(orch: Orchestrator) -> APIRouter:
    router = APIRouter(prefix="/api")

    @router.get("/meta")
    def runtime_meta():
        from ..engine.system_status import runtime_meta as snapshot_meta
        return snapshot_meta()

    @router.get("/system/status")
    async def system_status(live: bool = False):
        from ..engine.system_status import snapshot
        return await snapshot(live=live)

    @router.get("/system/audit")
    def system_audit(cursor: int | None = None, limit: int = 25):
        from ..engine.system_status import audit_page
        return audit_page(cursor=cursor, limit=limit)

    @router.get("/system/runtime")
    def system_runtime(tail: int = 120):
        from ..runtime import runtime_snapshot
        return runtime_snapshot(tail)

    @router.get("/system/update")
    def update_status():
        from .. import updater
        try:
            return updater.check_for_update()
        except Exception as exc:
            raise HTTPException(
                502, f"cannot check GitHub Releases: {exc}") from exc

    @router.post("/system/update", status_code=202)
    def apply_update(request: Request):
        from .. import updater
        active = store.query(
            "SELECT id, title FROM goals WHERE status IN "
            "('running','planning','executing','verifying') LIMIT 5")
        if active:
            raise HTTPException(
                409,
                {
                    "message": "active tasks prevent update",
                    "goals": [
                        {"id": item["id"], "title": item["title"]}
                        for item in active
                    ],
                })
        try:
            manifest = updater.check_for_update()
        except Exception as exc:
            raise HTTPException(
                502, f"cannot check GitHub Releases: {exc}") from exc
        if not manifest.get("update_available"):
            raise HTTPException(409, "MAC is already up to date")
        if not (manifest.get("asset") or {}).get("sha256"):
            raise HTTPException(
                502, "release asset has no SHA-256 digest")
        updater.schedule_update(manifest)
        shutdown = getattr(request.app.state, "request_shutdown", None)
        if callable(shutdown):
            shutdown()
        return {
            "ok": True,
            "message": "update scheduled",
            "version": manifest["latest_version"],
        }

    @router.post("/system/restart", status_code=202)
    def restart_system(body: RestartIn, request: Request):
        active = store.query(
            "SELECT id, title FROM goals WHERE status IN "
            "('running','planning','executing','verifying') LIMIT 5")
        if active and not body.force:
            raise HTTPException(
                409,
                {
                    "message": "active tasks prevent restart",
                    "goals": [
                        {"id": item["id"], "title": item["title"]}
                        for item in active
                    ],
                })
        restart = getattr(request.app.state, "request_restart", None)
        if not callable(restart):
            raise HTTPException(
                503, "restart is unavailable in this server mode")
        restart()
        return {"ok": True, "message": "MAC is restarting"}

    @router.post("/system/shutdown", status_code=202)
    def shutdown_system(body: RestartIn, request: Request):
        active = store.query(
            "SELECT id, title FROM goals WHERE status IN "
            "('running','planning','executing','verifying') LIMIT 5")
        if active and not body.force:
            raise HTTPException(
                409,
                {
                    "message": "active tasks prevent shutdown",
                    "goals": [
                        {"id": item["id"], "title": item["title"]}
                        for item in active
                    ],
                })
        shutdown = getattr(request.app.state, "request_shutdown", None)
        if not callable(shutdown):
            raise HTTPException(
                503, "shutdown is unavailable in this server mode")
        shutdown()
        return {"ok": True, "message": "MAC is shutting down"}

    # ---------- agents ----------

    def _public(agent: dict) -> dict:
        """脱敏：不下发 api_key 及 env 中疑似密钥的明文，只给掩码提示。"""
        from ..agents import adapter
        from ..agents.discovery import mask_key
        a = dict(agent)
        probe = adapter.get_adapter(a).probe(a)
        a["capabilities"] = {
            "kind": probe.kind,
            "available": probe.available,
            "controlled_mcp": probe.controlled_mcp,
            "mcp_isolation": (
                "task_gateway" if probe.controlled_mcp else "not_yet_isolated"),
            "detail": probe.detail,
        }
        a["has_key"] = bool(a.get("api_key"))
        a["key_hint"] = mask_key(a.get("api_key") or "")
        a["api_key"] = ""
        a["env"] = {k: (mask_key(v) if isinstance(v, str) and len(v) > 12 else v)
                    for k, v in (a.get("env") or {}).items()}
        return a

    @router.get("/agents")
    def list_agents():
        return [_public(registry.get_agent(a["id"])) for a in store.list_agents()]

    @router.post("/agents/scan")
    def scan_agents():
        from ..agents import installation
        return installation.scan_and_register()

    @router.post("/agents")
    def create_agent(body: AgentIn):
        agent_id = store.new_id("agent")
        return _public(registry.add_agent(
            agent_id, body.name, body.cli, body.args, body.env, body.notes,
            fmt=body.format or "",
            provider=body.provider, model=body.model, api_key=body.api_key,
            base_url=body.base_url, effort=body.effort, description=body.description))

    @router.put("/agents/{agent_id}")
    def update_agent(agent_id: str, body: AgentIn):
        if not registry.get_agent(agent_id):
            raise HTTPException(404, "agent not found")
        env = dict(body.env)
        # hermes：把 API key 同时写入该供应商目录声明的环境变量名
        if body.api_key and body.provider:
            from ..agents import adapter, discovery
            if adapter.detect_kind(body.cli) == "hermes":
                env_key = discovery.hermes_provider_env_key(body.provider)
                if env_key:
                    env[env_key] = body.api_key
        registry.update_agent(
            agent_id, name=body.name, cli=body.cli, args=body.args,
            env=env, notes=body.notes, format=body.format,
            provider=body.provider,
            model=body.model, api_key=body.api_key, base_url=body.base_url,
            effort=body.effort, clear_api_key=body.clear_api_key,
            description=body.description)
        return _public(registry.get_agent(agent_id))

    @router.delete("/agents/{agent_id}")
    def delete_agent(agent_id: str):
        registry.delete_agent(agent_id)
        return {"ok": True}

    @router.post("/agents/{agent_id}/test")
    async def test_agent(agent_id: str):
        """实测：用该配置发一个最小 one-shot，验证 CLI/密钥/模型是否可用。"""
        agent = registry.get_agent(agent_id)
        if not agent:
            raise HTTPException(404, "agent not found")
        if not shutil.which(agent["cli"]):
            return {"ok": False, "error": f"CLI 不在 PATH 中：{agent['cli']}"}
        from ..agents import adapter
        import asyncio, os, tempfile, time
        env = dict(os.environ)
        env.update(agent.get("env") or {})
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        with tempfile.TemporaryDirectory() as td:
            argv = adapter.build_argv(agent, "只回复 ok 两个字母", td,
                                      os.path.join(td, "usage.json"), env)
            t0 = time.time()
            try:
                proc = await asyncio.create_subprocess_exec(
                    *argv, cwd=td,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT, env=env)
                out, _ = await asyncio.wait_for(proc.communicate(), timeout=180)
            except asyncio.TimeoutError:
                return {"ok": False, "error": "测试超时（180s 无响应）"}
            except Exception as e:
                return {"ok": False, "error": f"启动失败：{e}"}
        text = adapter.strip_ansi(out.decode("utf-8", errors="replace"))
        latency = round(time.time() - t0, 1)
        ok = proc.returncode == 0
        return {"ok": ok, "latency_s": latency,
                "exit_code": proc.returncode,
                "output": adapter.tail_lines(text, 8)}

    @router.post("/providers/models")
    async def list_provider_models(body: ModelsIn):
        """从 OpenAI 兼容端点拉取模型列表（GET {base_url}/models）。

        端点不支持枚举时（如火山方舟 plan），回退为该 agent CLI 已知的模型。
        """
        import httpx
        error = ""
        if body.base_url:
            url = body.base_url.rstrip("/") + "/models"
            headers = {"Authorization": f"Bearer {body.api_key}"} if body.api_key else {}
            try:
                async with httpx.AsyncClient(timeout=20) as client:
                    r = await client.get(url, headers=headers)
                if r.status_code == 200:
                    data = r.json()
                    ids = [m.get("id") for m in data.get("data", []) if m.get("id")]
                    if ids:
                        return {"ok": True, "models": ids}
                    error = "端点返回了空模型列表"
                else:
                    error = f"HTTP {r.status_code}"
            except Exception as e:
                error = str(e)
        else:
            error = "未填写 Base URL"
        # 回退：CLI 已知模型
        if body.agent_id:
            agent = registry.get_agent(body.agent_id)
            if agent:
                from ..agents import discovery
                opts = await discovery.discover(agent["cli"])
                known = [m["id"] for m in opts.get("models", [])]
                if known:
                    return {"ok": True, "models": known, "fallback": True,
                            "note": f"端点不支持模型枚举（{error}），已显示 CLI 已知模型；"
                                    f"其他模型可用「自定义输入」手动添加"}
        return {"ok": False, "error": error}

    @router.get("/agents/{agent_id}/options")
    async def agent_options(agent_id: str):
        """该 agent 的供应商/模型候选列表（来自 CLI 原生命令，含当前生效值）。"""
        agent = registry.get_agent(agent_id)
        if not agent:
            raise HTTPException(404, "agent not found")
        from ..agents import discovery
        return await discovery.discover(agent["cli"])

    # ---------- model deployments ----------

    def _public_profile(profile: dict) -> dict:
        managed = {item["id"] for item in model_router.BUILTIN_PROFILES}
        return {**profile, "managed": profile["id"] in managed}

    @router.get("/model-profiles")
    def list_model_profiles():
        return [_public_profile(item) for item in store.list_model_profiles()]

    def _validated_profile(body: ModelProfileIn) -> dict:
        if not registry.get_agent(body.agent_id):
            raise HTTPException(404, "agent not found")
        if not 1 <= body.quality_rank <= 5 or not 1 <= body.cost_rank <= 5:
            raise HTTPException(400, "quality_rank/cost_rank must be 1..5")
        if not body.roles or not set(body.roles) <= {
                "master", "executor", "reviewer"}:
            raise HTTPException(400, "invalid role")
        return body.model_dump()

    @router.post("/model-profiles")
    def create_model_profile(body: ModelProfileIn):
        return _public_profile(store.upsert_model_profile({
            "id": store.new_id("profile"), **_validated_profile(body),
        }))

    @router.put("/model-profiles/{profile_id}")
    def update_model_profile(profile_id: str, body: ModelProfileIn):
        return _public_profile(store.upsert_model_profile({
            "id": profile_id, **_validated_profile(body),
        }))

    @router.delete("/model-profiles/{profile_id}")
    def delete_model_profile(profile_id: str):
        if not store.get_model_profile(profile_id):
            raise HTTPException(404, "model profile not found")
        if _public_profile(store.get_model_profile(profile_id))["managed"]:
            raise HTTPException(
                409, "built-in model profiles can be disabled but not deleted")
        store.delete_model_profile(profile_id)
        return {"ok": True}

    @router.post("/model-profiles/{profile_id}/test")
    async def test_model_profile(profile_id: str):
        """Run a minimal isolated inference without granting write access."""
        from ..agents import adapter, runtime_profile
        from ..engine import model_router
        import asyncio
        import os
        import tempfile
        import time

        profile = store.get_model_profile(profile_id)
        if not profile or not profile.get("enabled"):
            raise HTTPException(404, "model profile not found")
        agent = model_router.apply_to_agent(profile)
        if not agent:
            raise HTTPException(409, "profile runtime agent is unavailable")
        if not shutil.which(agent["cli"]):
            raise HTTPException(409, f"CLI 不在 PATH 中：{agent['cli']}")

        env = dict(os.environ)
        env.update(agent.get("env") or {})
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        # A token is present only to force the same isolated runtime profile
        # used by normal Runs. The probe prompt never invokes MCP tools.
        env["MAC_RUN_MCP_TOKEN"] = "model-profile-probe"
        probe_id = store.new_id("probe")
        runtime = None
        started = time.time()
        with tempfile.TemporaryDirectory() as td:
            workspace = Path(td)
            usage_path = str(workspace / "usage.json")
            try:
                runtime = runtime_profile.prepare(
                    agent, probe_id, workspace, env)
                argv = adapter.get_adapter(agent).build_command(
                    agent,
                    "只返回这一行，不要调用任何工具：MAC_MODEL_PROBE_OK",
                    str(workspace), usage_path, env)
                argv = runtime_profile.augment_argv(
                    runtime, argv, workspace)
                proc = await asyncio.create_subprocess_exec(
                    *argv, cwd=str(runtime.cwd if runtime else workspace),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT, env=env)
                output, _ = await asyncio.wait_for(
                    proc.communicate(), timeout=180)
                text = adapter.strip_ansi(
                    output.decode("utf-8", errors="replace"))
                result, usage = adapter.get_adapter(agent).parse_output(
                    agent, text, usage_path)
            except asyncio.TimeoutError:
                if "proc" in locals():
                    proc.kill()
                    await proc.wait()
                return {
                    "ok": False, "profile_id": profile_id,
                    "provider": profile["provider"], "model": profile["model"],
                    "error": "模型探针超时",
                }
            except Exception as exc:
                return {
                    "ok": False, "profile_id": profile_id,
                    "provider": profile["provider"], "model": profile["model"],
                    "error": str(exc),
                }
            finally:
                runtime_profile.cleanup(runtime)
        ok = proc.returncode == 0 and "MAC_MODEL_PROBE_OK" in result
        return {
            "ok": ok, "profile_id": profile_id,
            "provider": profile["provider"], "model": profile["model"],
            "observed_model": usage.get("model") or profile["model"],
            "latency_s": round(time.time() - started, 2),
            "tokens_total": usage.get("total", 0),
            "tokens_estimated": usage.get("estimated", True),
            "output": adapter.tail_lines(result, 3)[:500],
            "exit_code": proc.returncode,
        }

    # ---------- roles ----------

    @router.get("/roles")
    def get_roles():
        return store.get_roles()

    @router.put("/roles/{role}")
    def set_role(role: str, body: RoleIn):
        agent = registry.get_agent(body.agent_id)
        if not agent:
            raise HTTPException(404, "agent not found")
        store.set_role(role, body.agent_id)
        # 通知正在运行的目标：角色已切换，下一个 tick 的主 agent 能看到
        for g in store.query("SELECT id FROM goals WHERE status = 'running'"):
            store.add_decision(g["id"], 0, "note",
                               f"用户将 {role} 角色切换为 {agent['name']}（{agent['id']}）")
        return store.get_roles()

    # ---------- executor pool ----------

    @router.get("/executor-pool")
    def get_executor_pool():
        """返回执行池中的 agent 列表（完整 agent 信息，密钥脱敏）。"""
        pool_ids = store.list_executor_pool()
        all_agents = {a["id"]: a for a in store.list_agents()}
        result = []
        for aid in pool_ids:
            row = all_agents.get(aid)
            if row:
                agent = registry.get_agent(aid)
                if agent:
                    result.append(_public(agent))
        return result

    @router.post("/executor-pool/{agent_id}")
    def add_to_executor_pool(agent_id: str):
        agent = registry.get_agent(agent_id)
        if not agent:
            raise HTTPException(404, "agent not found")
        store.add_to_executor_pool(agent_id)
        return {"ok": True}

    @router.delete("/executor-pool/{agent_id}")
    def remove_from_executor_pool(agent_id: str):
        store.remove_from_executor_pool(agent_id)
        return {"ok": True}

    # ---------- goals ----------

    @router.get("/goals")
    def list_goals():
        return store.list_goals()

    @router.post("/goals")
    async def create_goal(body: GoalIn):
        if not store.get_roles().get("master"):
            raise HTTPException(400, "请先在设置页为 master 角色绑定 agent")
        return await orch.create_goal(body.title, body.brief)

    @router.get("/goals/{goal_id}")
    def goal_detail(goal_id: str):
        goal = store.get("goals", "id", goal_id)
        if not goal:
            raise HTTPException(404, "goal not found")
        runs = store.runs_of_goal(goal_id)
        for r in runs:
            r.pop("prompt", None)
            r["result"] = (r["result"] or "")[:2000]
        return {
            "goal": goal,
            "runs": runs,
            "decisions": store.decisions_of_goal(goal_id),
            "plan": _read_plan(goal),
            "pending_user_actions": store.pending_user_actions(goal_id),
            "tokens": {
                "input": sum(r["tokens_input"] for r in runs),
                "output": sum(r["tokens_output"] for r in runs),
                "total": sum(r["tokens_total"] for r in runs),
                "estimated": any(r["tokens_estimated"] for r in runs),
                "cost": sum(r["cost"] for r in runs if r["cost"]),
            },
        }

    @router.post("/goals/{goal_id}/pause")
    async def pause(goal_id: str):
        await orch.pause(goal_id)
        return {"ok": True}

    @router.post("/goals/{goal_id}/resume")
    async def resume(goal_id: str):
        await orch.resume(goal_id)
        return {"ok": True}

    @router.post("/goals/{goal_id}/stop")
    async def stop(goal_id: str):
        await orch.stop_goal(goal_id)
        return {"ok": True}

    @router.post("/goals/{goal_id}/interrupt")
    async def interrupt(goal_id: str):
        await orch.interrupt_goal(goal_id)
        return {"ok": True}

    @router.post("/goals/{goal_id}/nudge")
    async def nudge(goal_id: str):
        orch.schedule_tick(goal_id, "用户手动触发检查")
        return {"ok": True}

    @router.post("/goals/{goal_id}/intervene")
    async def intervene(goal_id: str, body: InterveneIn):
        await orch.intervene(goal_id, body.message)
        return {"ok": True}

    # ---------- 用户手动操作 ----------

    @router.get("/goals/{goal_id}/user-actions")
    def list_user_actions(goal_id: str):
        return store.pending_user_actions(goal_id)

    @router.post("/goals/{goal_id}/user-actions/{ua_id}/resolve")
    async def resolve_user_action(goal_id: str, ua_id: str, body: UserActionResolveIn):
        try:
            changed = await orch.resolve_user_action(
                goal_id, ua_id, body.response)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {"ok": True, "duplicate": not changed}

    # ---------- MCP 模式：主 agent 工具调用入口 ----------

    @router.post("/mcp/action")
    async def mcp_action(body: McpActionIn):
        return await orch.mcp_action(body.goal_id, body.action, body.params)

    @router.post("/mcp/gateway/call")
    async def mcp_gateway_call(body: McpGatewayCallIn):
        """Task-scoped MCP entry point; never trusts the agent's access claim."""
        from ..engine.mcp_policy import McpPolicy, UNREAL_SERVER
        from ..engine import unreal_bridge

        if body.server_name != UNREAL_SERVER:
            raise HTTPException(400, "当前网关仅支持 unrealMCP")
        read_tools = {
            "__list_tools__", "get_actors_in_level", "find_actors_by_name",
            "get_actor_properties", "find_blueprint_nodes",
            "list_blueprint_graphs", "get_blueprint_graph",
            "get_blueprint_variables", "get_blueprint_details",
            "get_widget_tree",
        }
        access = "read" if body.tool_name in read_tools else "write"
        policy = McpPolicy()
        try:
            policy.validate_scope(
                body.token, body.server_name, body.tool_name,
                access, body.arguments)
            write_approved = (
                policy.ensure_write_approval(
                    body.token, body.server_name, body.tool_name,
                    body.arguments)
                if access == "write" else False)
            auth = policy.authorize(
                body.token, body.server_name, body.tool_name,
                access, body.arguments, write_approved=write_approved)
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        try:
            if body.tool_name == "__list_tools__":
                tools = await unreal_bridge.list_tools()
                allowed = set(auth.grant["scope"].get("allowed_tools") or [])
                if allowed:
                    tools = [tool for tool in tools if tool["name"] in allowed]
                result = {"tools": tools}
            else:
                result = await unreal_bridge.call_tool(
                    body.tool_name, body.arguments)
        except Exception as exc:
            policy.complete(auth, "failed", str(exc))
            raise HTTPException(502, f"Unreal MCP 调用失败：{exc}") from exc
        policy.complete(auth, "succeeded")
        return result

    # ---------- runs ----------

    @router.post("/runs/{run_id}/stop")
    async def stop_run(run_id: str):
        run = store.get("runs", "id", run_id)
        if not run:
            raise HTTPException(404, "run not found")
        await orch.disp.stop(run_id)
        return {"ok": True}

    @router.get("/runs/{run_id}/log")
    def run_log(run_id: str, tail: int = 200):
        run = store.get("runs", "id", run_id)
        if not run:
            raise HTTPException(404, "run not found")
        from ..agents import adapter
        from pathlib import Path
        text = ""
        if run["log_path"] and Path(run["log_path"]).exists():
            text = adapter.strip_ansi(
                Path(run["log_path"]).read_text(encoding="utf-8", errors="replace"))
        return {"run_id": run_id, "status": run["status"],
                "log": adapter.tail_lines(text, tail)}

    # ---------- v2 structured lifecycle ----------

    @router.post("/v2/goals")
    async def create_structured_goal(body: StructuredGoalIn):
        from ..engine import lifecycle
        from ..engine import budget
        from ..engine.workspace import (
            capture_git_baseline, create_task_worktree)
        import time

        if body.mode not in ("automatic", "cautious", "manual"):
            raise HTTPException(400, "mode must be automatic/cautious/manual")
        if body.cost_profile not in ("quality", "balanced", "cost"):
            raise HTTPException(400, "invalid cost_profile")

        goal_id = store.new_id("goal")
        limits = budget.defaults(body.cost_profile)
        for field in (
                "max_calls", "max_tokens", "max_minutes",
                "max_parallel", "max_attempts"):
            value = getattr(body, field)
            if value is not None:
                if value <= 0:
                    raise HTTPException(400, f"{field} must be positive")
                limits[field] = value
        limits["max_parallel"] = min(
            limits["max_parallel"], budget.HARD_MAX_PARALLEL)
        project_id = ""
        source_workspace = ""
        workspace_mode = "isolated"
        baseline_data = {}
        if body.project_path:
            source = Path(body.project_path).resolve()
            if not source.is_dir():
                raise HTTPException(400, f"project path not found: {source}")
            source_workspace = str(source)
            is_git = (source / ".git").exists()
            is_unreal = any(source.glob("*.uproject"))
            kind = "unreal" if is_unreal else "generic"
            requested_mode = body.workspace_mode
            if requested_mode == "auto":
                requested_mode = "direct" if is_unreal else "worktree"
            if requested_mode == "worktree" and not is_git:
                raise HTTPException(400, "worktree mode requires a Git project")
            project = store.create_project(
                source.name, str(source), kind, requested_mode)
            project_id = project["id"]
            try:
                if requested_mode == "worktree":
                    workspace, branch, baseline = create_task_worktree(
                        source, goal_id, body.title)
                    workspace_mode = "worktree"
                    baseline_data = _baseline_dict(baseline)
                    baseline_data["task_branch"] = branch
                else:
                    workspace = source
                    workspace_mode = "direct"
                    if is_git:
                        baseline_data = _baseline_dict(
                            capture_git_baseline(source))
            except (RuntimeError, FileExistsError) as exc:
                raise HTTPException(409, str(exc)) from exc
        else:
            workspace = store.goal_workspace(goal_id)

        row = {
            "id": goal_id, "title": body.title, "brief": body.brief,
            "status": "draft", "workspace": str(workspace),
            "tick_count": 0, "summary": "", "created_at": time.time(),
            "project_id": project_id, "mode": body.mode,
            "cost_profile": body.cost_profile,
            "workspace_mode": workspace_mode,
            "source_workspace": source_workspace,
            "baseline": json.dumps(baseline_data, ensure_ascii=False),
            **limits,
        }
        store.insert("goals", row)
        lifecycle.transition(goal_id, "planning")
        detail = _structured_goal_detail(goal_id)
        if body.auto_plan:
            orch.structured.schedule_plan(goal_id)
        return detail

    @router.post("/v2/goals/{goal_id}/plan")
    async def submit_structured_plan(goal_id: str, body: StructuredPlanIn):
        from ..engine import lifecycle
        goal = store.get("goals", "id", goal_id)
        if not goal:
            raise HTTPException(404, "goal not found")
        if goal["status"] != "planning":
            raise HTTPException(409, "goal is not planning")
        _validate_plan_steps(body.steps)
        plan = store.create_plan(
            goal_id, body.summary, body.steps, complexity=body.complexity)
        lifecycle.transition(goal_id, "awaiting_plan_approval")
        approval = store.request_approval(
            goal_id, "plan",
            {"plan_id": plan["id"], "version": plan["version"]},
            scope="task")
        return {"plan": plan, "approval": approval}

    @router.post("/v2/goals/{goal_id}/plan/revise")
    async def revise_structured_plan(goal_id: str, body: StructuredPlanIn):
        """Create an auditable new plan version; never replace approved steps."""
        from ..engine import lifecycle
        goal = store.get("goals", "id", goal_id)
        if not goal:
            raise HTTPException(404, "goal not found")
        revising_pending = goal["status"] == "awaiting_plan_approval"
        if goal["status"] not in (
                "awaiting_plan_approval", "executing",
                "implemented", "blocked"):
            raise HTTPException(409, "goal cannot revise its plan now")
        _validate_plan_steps(body.steps)
        previous = store.plan_detail(goal_id)
        previous_status = previous["status"] if previous else ""
        if previous:
            store.update("plans", "id", previous["id"], {
                "status": "superseded",
            })
        if revising_pending:
            for pending in store.query(
                    "SELECT id FROM approvals WHERE goal_id = ? "
                    "AND kind IN ('plan', 'plan_revision') "
                    "AND status = 'pending'",
                    (goal_id,)):
                store.resolve_approval(
                    pending["id"], False, "superseded by plan revision")
        plan = store.create_plan(
            goal_id, body.summary, body.steps, complexity=body.complexity)
        if not revising_pending:
            lifecycle.transition(goal_id, "awaiting_plan_approval")
        approval = store.request_approval(
            goal_id, "plan_revision", {
                "plan_id": plan["id"], "version": plan["version"],
                "previous_version": previous["version"] if previous else 0,
                "previous_status": previous_status,
                "reason": body.summary,
            }, scope="task")
        risky = any(
            step.get("risk", "safe") != "safe" for step in body.steps)
        auto_approve = (
            goal.get("mode") == "automatic"
            or (goal.get("mode") == "cautious" and not risky))
        if auto_approve:
            store.update("approvals", "id", approval["id"], {
                "kind": "plan",
            })
            lifecycle.approve_plan(
                goal_id, approval["id"],
                "按任务模式自动批准计划修订")
            orch.structured.schedule_execution(goal_id)
        return _structured_goal_detail(goal_id)

    @router.post("/v2/goals/{goal_id}/budget/request")
    async def request_structured_budget_change(
            goal_id: str, body: BudgetChangeIn):
        from ..engine import budget
        goal = store.get("goals", "id", goal_id)
        if not goal:
            raise HTTPException(404, "goal not found")
        if goal["status"] in ("accepted", "failed", "cancelled"):
            raise HTTPException(409, "terminal goal budget cannot change")
        if store.query(
                "SELECT id FROM approvals WHERE goal_id = ? "
                "AND kind = 'budget' AND status = 'pending'",
                (goal_id,)):
            raise HTTPException(409, "budget approval already pending")
        proposed = {}
        current = {}
        for field in (
                "max_calls", "max_tokens", "max_minutes",
                "max_parallel", "max_attempts"):
            value = getattr(body, field)
            if value is None:
                continue
            if value <= int(goal.get(field) or 0):
                raise HTTPException(
                    400, f"{field} must increase its current value")
            if field == "max_parallel" and value > budget.HARD_MAX_PARALLEL:
                raise HTTPException(
                    400, f"max_parallel cannot exceed "
                    f"{budget.HARD_MAX_PARALLEL}")
            current[field] = int(goal.get(field) or 0)
            proposed[field] = value
        if not proposed:
            raise HTTPException(400, "at least one budget increase is required")
        store.request_approval(
            goal_id, "budget", {
                "current": current,
                "proposed": proposed,
                "reason": body.reason,
            }, scope="once")
        return _structured_goal_detail(goal_id)

    @router.post("/v2/goals/{goal_id}/approvals/{approval_id}")
    async def resolve_structured_approval(
            goal_id: str, approval_id: str, body: ApprovalResolveIn):
        from ..engine import lifecycle
        approval = store.get("approvals", "id", approval_id)
        if not approval or approval["goal_id"] != goal_id:
            raise HTTPException(404, "approval not found")
        if approval["status"] != "pending":
            desired = "approved" if body.approved else "rejected"
            if approval["status"] == desired:
                return _structured_goal_detail(goal_id)
            raise HTTPException(
                409, f"approval already resolved as {approval['status']}")
        if approval["kind"] == "budget":
            resolved, changed = store.resolve_approval_once(
                approval_id, body.approved, body.response)
            if not changed:
                return _structured_goal_detail(goal_id)
            if body.approved:
                request = json.loads(approval.get("request") or "{}")
                proposed = request.get("proposed") or {}
                allowed = {
                    key: int(value) for key, value in proposed.items()
                    if key in (
                        "max_calls", "max_tokens", "max_minutes",
                        "max_parallel", "max_attempts")
                }
                store.update("goals", "id", goal_id, allowed)
                store.add_decision(goal_id, 0, "budget_change", {
                    "approval_id": approval_id,
                    "current": request.get("current") or {},
                    "proposed": allowed,
                    "reason": request.get("reason") or "",
                    "response": body.response,
                })
            return _structured_goal_detail(goal_id)
        if approval["kind"] == "plan_revision" and not body.approved:
            _, changed = store.resolve_approval_once(
                approval_id, False, body.response)
            if not changed:
                return _structured_goal_detail(goal_id)
            latest = store.plan_detail(goal_id)
            if latest:
                store.update("plans", "id", latest["id"], {"status": "rejected"})
            request = json.loads(approval.get("request") or "{}")
            prior = store.query(
                "SELECT id FROM plans WHERE goal_id = ? "
                "AND status = 'superseded' ORDER BY version DESC LIMIT 1",
                (goal_id,))
            if prior:
                store.update("plans", "id", prior[0]["id"], {
                    "status": request.get("previous_status") or "approved",
                })
            if request.get("previous_status") == "draft" and prior:
                previous = store.get("plans", "id", prior[0]["id"])
                store.request_approval(
                    goal_id, "plan", {
                        "plan_id": previous["id"],
                        "version": previous["version"],
                        "restored_after_rejected_revision": True,
                    }, scope="task")
                return _structured_goal_detail(goal_id)
            lifecycle.transition(goal_id, "executing")
            orch.structured.schedule_execution(goal_id)
            return _structured_goal_detail(goal_id)
        if approval["kind"] == "plan_revision":
            store.update("approvals", "id", approval_id, {"kind": "plan"})
            approval["kind"] = "plan"
        if approval["kind"] != "plan":
            resolved, changed = store.resolve_approval_once(
                approval_id, body.approved, body.response)
            if resolved is None:
                raise HTTPException(404, "approval not found")
            if not changed:
                return _structured_goal_detail(goal_id)
            detail = _structured_goal_detail(goal_id)
            if body.approved and approval["kind"] == "step":
                orch.structured.schedule_execution(goal_id)
            return detail
        try:
            if body.approved:
                lifecycle.approve_plan(goal_id, approval_id, body.response)
            else:
                lifecycle.reject_plan(goal_id, approval_id, body.response)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        detail = _structured_goal_detail(goal_id)
        if body.approved:
            orch.structured.schedule_execution(goal_id)
        return detail

    @router.post("/v2/goals/{goal_id}/implemented")
    async def mark_structured_goal_implemented(goal_id: str):
        from ..engine import lifecycle
        try:
            lifecycle.transition(goal_id, "implemented")
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return _structured_goal_detail(goal_id)

    @router.post("/v2/goals/{goal_id}/verify")
    async def verify_structured_goal(goal_id: str):
        from ..engine.lifecycle import VerificationEngine
        try:
            return await VerificationEngine().verify_goal(goal_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/v2/goals/{goal_id}/resume")
    async def resume_structured_goal(goal_id: str):
        """Resume orchestration; completed steps converge without a model call."""
        from ..engine import lifecycle
        goal = store.get("goals", "id", goal_id)
        if not goal:
            raise HTTPException(404, "goal not found")
        if goal["status"] != "paused":
            raise HTTPException(409, "goal is not paused")
        try:
            lifecycle.transition(goal_id, "executing")
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        orch.structured.schedule_execution(goal_id)
        return _structured_goal_detail(goal_id)

    @router.post("/v2/goals/{goal_id}/accept")
    async def accept_structured_goal(goal_id: str):
        from ..engine import lifecycle
        goal = store.get("goals", "id", goal_id)
        if not goal:
            raise HTTPException(404, "goal not found")
        # This user command may be delivered again after a slow response,
        # browser retry, or double click.
        if goal["status"] == "accepted":
            return _structured_goal_detail(goal_id)
        try:
            lifecycle.transition(goal_id, "accepted")
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return _structured_goal_detail(goal_id)

    @router.post(
        "/v2/goals/{goal_id}/verifications/{verification_id}")
    async def resolve_manual_verification(
            goal_id: str, verification_id: str,
            body: VerificationResolveIn):
        from ..engine import lifecycle
        from ..engine.lifecycle import VerificationEngine
        verification = store.get("verifications", "id", verification_id)
        if (not verification or verification["goal_id"] != goal_id
                or verification["criterion_type"] not in (
                    "manual", "pie", "visual")):
            raise HTTPException(404, "manual verification not found")
        resolved, changed = store.resolve_verification_once(
            verification_id, body.passed, body.response)
        if not changed:
            desired = "passed" if body.passed else "failed"
            if resolved and resolved["status"] == desired:
                return _structured_goal_detail(goal_id)
            raise HTTPException(
                409,
                f"verification already resolved as "
                f"{resolved['status'] if resolved else 'missing'}")
        goal = store.get("goals", "id", goal_id)
        if goal and goal["status"] == "waiting_user":
            lifecycle.transition(goal_id, "verifying")
            return await VerificationEngine().verify_goal(goal_id)
        return _structured_goal_detail(goal_id)

    @router.get("/v2/goals/{goal_id}")
    async def structured_goal_detail(goal_id: str):
        if not store.get("goals", "id", goal_id):
            raise HTTPException(404, "goal not found")
        return _structured_goal_detail(goal_id)

    return router


def _read_plan(goal: dict) -> str:
    from pathlib import Path
    p = Path(goal["workspace"]) / "plan.md"
    return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""


def _baseline_dict(baseline) -> dict:
    return {
        "repository": str(baseline.repository), "head": baseline.head,
        "branch": baseline.branch,
        "changed_files": list(baseline.changed_files),
        "hashes": baseline.hashes,
    }


def _structured_goal_detail(goal_id: str) -> dict:
    from ..engine.budget import snapshot
    goal = store.get("goals", "id", goal_id)
    goal["baseline"] = json.loads(goal.get("baseline") or "{}")
    runs = store.runs_of_goal(goal_id)
    for run in runs:
        run.pop("prompt", None)
        run["result"] = (run.get("result") or "")[:2000]
    return {
        "goal": goal,
        "plan": store.plan_detail(goal_id),
        "runs": runs,
        "approvals": store.approvals_of_goal(goal_id),
        "verifications": store.verifications_of_goal(goal_id),
        "budget": snapshot(goal_id).__dict__,
    }
