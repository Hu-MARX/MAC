"""REST API for MAC."""
import shutil

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..agents import registry
from ..engine import store
from ..engine.orchestrator import Orchestrator


class AgentIn(BaseModel):
    name: str
    cli: str
    args: list[str] = []
    env: dict = {}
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


def build_router(orch: Orchestrator) -> APIRouter:
    router = APIRouter(prefix="/api")

    # ---------- agents ----------

    def _public(agent: dict) -> dict:
        """脱敏：不下发 api_key 及 env 中疑似密钥的明文，只给掩码提示。"""
        from ..agents.discovery import mask_key
        a = dict(agent)
        a["has_key"] = bool(a.get("api_key"))
        a["key_hint"] = mask_key(a.get("api_key") or "")
        a["api_key"] = ""
        a["env"] = {k: (mask_key(v) if isinstance(v, str) and len(v) > 12 else v)
                    for k, v in (a.get("env") or {}).items()}
        return a

    @router.get("/agents")
    def list_agents():
        return [_public(registry.get_agent(a["id"])) for a in store.list_agents()]

    @router.post("/agents")
    def create_agent(body: AgentIn):
        agent_id = store.new_id("agent")
        return _public(registry.add_agent(
            agent_id, body.name, body.cli, body.args, body.env, body.notes,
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
            env=env, notes=body.notes, provider=body.provider,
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
        await orch.resolve_user_action(goal_id, ua_id, body.response)
        return {"ok": True}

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
            auth = policy.authorize(
                body.token, body.server_name, body.tool_name,
                access, body.arguments)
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

    return router


def _read_plan(goal: dict) -> str:
    from pathlib import Path
    p = Path(goal["workspace"]) / "plan.md"
    return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
