"""MAC 编排器的 MCP server（stdio 桥）。

主 agent CLI（kimi/hermes/opencode）在 MCP 模式下作为子进程拉起本 server，
工具调用通过 HTTP 转发给 MAC 后端（/api/mcp/action）执行。
goal_id 由主 agent 在每次工具调用时显式传入（提示词中告知），server 本身无状态。
"""
import os

import httpx
from mcp.server.fastmcp import FastMCP

API = os.environ.get("MAC_API_URL", "http://127.0.0.1:8420")

mcp = FastMCP("mac-orchestrator")


def _post(action: str, goal_id: str, **params) -> str:
    try:
        r = httpx.post(f"{API}/api/mcp/action", timeout=60,
                       json={"goal_id": goal_id, "action": action, "params": params})
        return r.text
    except Exception as e:
        return f"调用 MAC 后端失败：{e}"


@mcp.tool()
def dispatch(goal_id: str, title: str, prompt: str, role: str = "", agent_id: str = "") -> str:
    """派发一个子任务。role="reviewer" 派审查任务；agent_id 指定执行池中的具体执行 agent。
    prompt 必须自包含：子 agent 看不到任何对话上下文。"""
    return _post("dispatch", goal_id, title=title, prompt=prompt, role=role, agent_id=agent_id)


@mcp.tool()
def followup(goal_id: str, run_id: str, message: str) -> str:
    """基于某个已完成 run 追加指令（驳回审查、要求二次审查、修正执行）。"""
    return _post("followup", goal_id, run_id=run_id, message=message)


@mcp.tool()
def stop_run(goal_id: str, run_id: str) -> str:
    """终止一个卡死或跑偏的 run。"""
    return _post("stop", goal_id, run_id=run_id)


@mcp.tool()
def update_plan(goal_id: str, text: str) -> str:
    """更新方案（写入工作区 plan.md，用户可见）。"""
    return _post("update_plan", goal_id, text=text)


@mcp.tool()
def note(goal_id: str, text: str) -> str:
    """记录一条决策说明（展示给用户）。纯观望等待时也应调用本工具。"""
    return _post("note", goal_id, text=text)


@mcp.tool()
def request_user_action(goal_id: str, title: str, instructions: str,
                        run_id: str = "") -> str:
    """请求用户手动操作（如编译、运行测试、评估结果）。
    目标会暂停等待用户完成后恢复。当任务需要人工介入时用此工具，不要丢给审查 agent。"""
    return _post("request_user_action", goal_id, title=title,
                 instructions=instructions, run_id=run_id)


@mcp.tool()
def finish(goal_id: str, summary: str) -> str:
    """宣告目标完成并总结。只有确认产出满足需求后才能调用。"""
    return _post("finish", goal_id, summary=summary)


@mcp.tool()
def list_runs(goal_id: str) -> str:
    """列出该目标的所有 run（id/角色/状态/标题），用于决策前自查。"""
    return _post("list_runs", goal_id)


if __name__ == "__main__":
    mcp.run()
