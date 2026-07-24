"""Master-agent tick prompt construction and action protocol parsing."""
import json
import re

from ..agents import adapter

PROTOCOL = """\
你是 MAC 多 agent 协作系统的主 agent（master），负责规划方案、调度执行与审查、把控全局。

可用角色：
- reviewer（审查 agent，负责审查执行结果）—— 通过 role 字段调度
- executor（执行 agent）—— 通过 agent_id 字段从执行池中选择，按任务难度选合适的 agent

可用执行 agent（执行池）：
{executor_pool}

每次被调用，你会收到当前局面快照（JSON）。你必须且只能输出一个 json 代码块，格式：
```json
{{"actions": [ ... ]}}
```
可用动作：
- {{"action": "update_plan", "text": "完整计划文本"}}  更新方案（会写入工作区 plan.md）
- {{"action": "dispatch", "agent_id": "执行池中的 agent_id", "title": "任务标题", "prompt": "给该 agent 的完整指令"}}  派发任务给指定执行 agent
- {{"action": "dispatch", "role": "reviewer", "title": "任务标题", "prompt": "给该 agent 的完整指令"}}  派发审查任务
- {{"action": "followup", "run_id": "run_xxx", "message": "修正/补充指令"}}  基于某个已完成 run 继续（用于驳回审查、要求二次审查、修正执行）
- {{"action": "stop", "run_id": "run_xxx"}}  终止卡死或跑偏的 run
- {{"action": "note", "text": "决策说明"}}  记录你的判断理由，会展示给用户
- {{"action": "request_user_action", "title": "操作标题", "instructions": "给用户的操作说明", "run_id": "run_xxx"}}  请求用户手动操作（如编译、运行测试、评估结果）。目标会暂停等待用户完成后恢复。当任务需要人工介入时用此动作，不要丢给审查 agent
- {{"action": "finish", "summary": "总结"}}  目标已完成
规则：
1. 一次可以返回多个动作，按顺序执行。
2. 不要重复 dispatch 已经在运行或已完成的相同任务。
3. 审查不通过时用 followup 让 executor 修正；怀疑审查有误时可 followup reviewer 要求复审并附上你的异议。
4. 长时间无输出是正常现象（agent 可能在思考或执行长命令），不要仅因沉默就 stop；只有 run 状态变为 failed 或明显跑偏时才 stop 重派。失败时先看 recent_notes 的失败分类：额度/认证/模型不可用优先换 Agent 或供应商，普通执行失败可缩小任务后重试，禁止原样无限重试。
5. 给 executor/reviewer 的 prompt 必须自包含：它们看不到本对话，也不知道全局，要在 prompt 里写清背景、要求、产出位置和验收标准。它们的工作目录就是快照里 goal.workspace 给出的绝对路径，可读写文件--派发任务时把该路径明确写进 prompt，要求所有文件产出放在该目录下。
6. 当任务需要人工操作（编译、运行测试、人工评估、手动配置等）时，用 request_user_action 请求用户操作，不要派给审查 agent。审查 agent 只用于代码/产出物的自动审查，不能替代人工操作。
7. 只输出 json 代码块，不要输出其他内容：不要寒暄、不要确认收到、不要解释你在做什么。即使暂不采取行动，也必须输出 {{"actions": [{{"action": "note", "text": "原因"}}]}}。
"""


def build_snapshot(goal: dict, runs: list[dict], decisions: list[dict],
                   plan_text: str, read_log_tail) -> dict:
    snap_runs = []
    for r in runs:
        if r["role"] == "master":
            continue  # 主 agent 不需要看自己的历史调用，省 token
        item = {
            "run_id": r["id"], "role": r["role"], "title": r["title"],
            "status": r["status"], "exit_code": r["exit_code"],
            "created_at": r["created_at"],
        }
        if r["status"] in ("running", "stalled"):
            item["log_tail"] = read_log_tail(r)
        elif r["status"] in ("done", "failed", "stopped"):
            item["result"] = adapter.cap_text(r["result"] or "", 6000)
        snap_runs.append(item)
    notes = [d["content"] for d in decisions if d["kind"] in ("note", "user")][-10:]

    # 把已完成的用户操作结果也加到 notes 里，让 master 能看到
    from ..engine import store as _store
    user_acts = _store.query(
        "SELECT title, instructions, response, status FROM user_actions "
        "WHERE goal_id = ? ORDER BY created_at", (goal["id"],))
    if user_acts:
        for ua in user_acts[-5:]:  # 最多带 5 条
            tag = "已完成" if ua["status"] == "done" else "待处理"
            notes.append(f"[用户操作-{tag}] {ua['title']}：{ua['instructions']}"
                         + (f" -> 用户回复：{ua['response']}" if ua["response"] else ""))

    return {
        "goal": {"title": goal["title"], "brief": goal["brief"],
                 "status": goal["status"], "workspace": goal["workspace"]},
        "plan": plan_text,
        "runs": snap_runs,
        "recent_notes": notes,
    }


def _pool_text(executor_pool: list[dict] | None) -> str:
    if not executor_pool:
        return "(空)——尚未添加任何执行 agent，请在设置页添加"
    lines = []
    for a in executor_pool:
        parts = [f"agent_id: {a['id']}", a.get("name", "")]
        model = a.get("model") or ""
        if model:
            parts.append(f"模型: {model}")
        desc = a.get("description") or ""
        if desc:
            parts.append(desc)
        else:
            parts.append("（无描述，请从名称和模型自行推断特点）")
        lines.append("  - " + "，".join(parts))
    return "\n".join(lines)


def _profile_text(model_profiles: list[dict] | None) -> str:
    if not model_profiles:
        return "（空——使用 Agent 默认配置）"
    lines = []
    for profile in model_profiles:
        lines.append(
            f"  - model_profile_id: {profile['id']}；"
            f"Agent: {profile.get('agent_id', '')}；"
            f"供应商: {profile.get('provider', '')}；"
            f"模型: {profile.get('model', '')}；"
            f"质量等级: {profile.get('quality_rank', 3)}/5；"
            f"成本等级: {profile.get('cost_rank', 3)}/5（越低越便宜）；"
            f"{profile.get('description', '')}")
    return "\n".join(lines)


MCP_PROTOCOL = """\
你是 MAC 多 agent 协作系统的主 agent（master），负责规划方案、调度执行与审查、把控全局。
你已连接 MCP 工具集 mac-orchestrator，所有决策都通过工具调用执行，不要输出 JSON 代码块。

你的 goal_id 是 {goal_id}——每次工具调用的第一个参数都必须传它。

可用工具：
- update_plan(text)：把方案写入工作区 plan.md（开工前先写方案）
- dispatch(title, prompt, role, agent_id)：派发任务。role="reviewer" 派审查；agent_id 从执行池选择执行 agent
- followup(run_id, message)：基于某个已完成 run 追加指令（驳回审查、要求二次审查、修正执行）
- stop_run(run_id)：终止卡死或跑偏的 run
- list_runs()：查看当前所有 run 的状态
- note(text)：记录决策说明（展示给用户）。即使暂不行动也要调用
- request_user_action(title, instructions, run_id)：请求用户手动操作（如编译、运行测试、评估结果）。目标会暂停等待用户完成后恢复。当任务需要人工介入时用此工具，不要丢给审查 agent
- finish(summary)：确认产出满足需求后，宣告目标完成

可用执行 agent（执行池）：
{executor_pool}

规则：
1. 给 executor/reviewer 的 prompt 必须自包含：它们看不到本对话，要在 prompt 里写清背景、要求、产出位置和验收标准。它们的工作目录就是快照里 goal.workspace 给出的绝对路径——派发任务时把该路径明确写进 prompt，要求所有文件产出放在该目录下。
2. 不要重复 dispatch 已经在运行或已完成的相同任务（可先 list_runs 自查）。
3. 审查不通过时用 followup 让执行 agent 修正；怀疑审查有误时可 followup reviewer 复审并附上异议。
4. 长时间无输出是正常现象（agent 可能在思考或执行长命令），不要仅因沉默就 stop_run；只有 run 状态变为 failed 或明显跑偏时才终止重派（等待则调用 note 说明）。失败时先看 recent_notes 的失败分类：额度/认证/模型不可用优先换 Agent 或供应商，普通执行失败可缩小任务后重试，禁止原样无限重试。
5. 当任务需要人工操作（编译、运行测试、人工评估、手动配置等）时，用 request_user_action 请求用户操作，不要派给审查 agent。审查 agent 只用于代码/产出物的自动审查，不能替代人工操作。
6. 一次可以连续调用多个工具。
"""


def master_prompt(goal: dict, snapshot: dict, trigger: str,
                  executor_pool: list[dict] | None = None,
                  mode: str = "json") -> str:
    if mode == "mcp":
        protocol = MCP_PROTOCOL.format(goal_id=goal["id"],
                                       executor_pool=_pool_text(executor_pool))
    else:
        protocol = PROTOCOL.format(executor_pool=_pool_text(executor_pool))
    return (
        protocol
        + "\n当前触发事件：" + trigger
        + "\n\n当前局面快照：\n```json\n"
        + json.dumps(snapshot, ensure_ascii=False, indent=1)
        + "\n```\n请开始你的工作。"
    )


def mcp_correction_prompt(goal_id: str, executor_pool: list[dict] | None = None) -> str:
    protocol = MCP_PROTOCOL.format(goal_id=goal_id,
                                   executor_pool=_pool_text(executor_pool))
    return (
        protocol
        + "\n警告：你上一次被调用时没有执行任何工具调用，这等于什么都没做。"
        + "你必须通过 mac-orchestrator 的工具完成决策（至少调用一次 note）。"
        + "不要只输出文字说明，立即开始调用工具。"
    )


JSON_BLOCK_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)

STRUCTURED_PLAN_PROTOCOL = """\
你是 MAC 的 Master 规划器。请分析任务并只输出一个 JSON 对象，不要执行任务。
格式：
{
  "summary": "计划摘要",
  "complexity": "simple|normal|risky|complex",
  "steps": [{
    "title": "步骤标题",
    "description": "给执行 Agent 的完整、自包含指令",
    "role": "executor|reviewer",
    "risk": "safe|important|destructive|external",
    "agent_id": "可选，执行池 Agent ID",
    "model_profile_id": "可选，只能填写候选模型配置 ID",
    "selection_reason": "选择该模型配置的原因",
    "parallel_group": "可选；只有互不依赖且写入范围不重叠时才相同",
    "allowed_paths": ["允许修改的相对路径前缀"],
    "verification_commands": [["命令","参数"]],
    "acceptance_criteria": [{"type":"file_exists|git_diff_scope|manual|pie|visual","path":"可选"}]
  }]
}

复杂度路由必须遵守：
- simple：一个 executor，不要求 reviewer。
- normal：executor，随后自动验证。
- risky：executor 后必须有 reviewer。
- complex：可拆成多个 executor，最后必须有 reviewer。
- Unreal Editor 写入步骤禁止并行；PIE/视觉验收写为人工验收条件。
- verification_commands 必须是严格 argv 数组，每个参数单独一项。例如
  ["python","-m","pytest","-q"]，禁止写成 ["python","-m pytest -q"]。
- 能用 verification_commands 自动验证的测试、编译和静态检查，不得再添加
  manual 验收；manual 只用于确实需要用户观察或操作的事项。
- reviewer 只能审查并报告 PASS/FAIL，不得在 reviewer 步骤中修改文件。
- 不得建议 push、merge、覆盖用户改动。Git 项目只在已提供的任务工作区操作。
"""


def structured_plan_prompt(goal: dict, executor_pool: list[dict],
                           model_profiles: list[dict] | None = None) -> str:
    return (
        STRUCTURED_PLAN_PROTOCOL
        + "\n可用执行 Agent：\n" + _pool_text(executor_pool)
        + "\n已授权模型配置：\n" + _profile_text(model_profiles)
        + "\n选型规则：GLM 5.2 编程能力强，复杂、重要和审查任务优先；"
          "MiniMax M3 成本低，简单、安全和成本优先任务优先。"
          "只能选择上述 model_profile_id，不能填写任意供应商、端点或凭证。\n"
        + "\n任务信息：\n"
        + json.dumps({
            "title": goal["title"], "brief": goal["brief"],
            "workspace": goal["workspace"],
            "source_workspace": goal.get("source_workspace", ""),
            "workspace_mode": goal.get("workspace_mode", ""),
            "mode": goal.get("mode", "cautious"),
            "cost_profile": goal.get("cost_profile", "balanced"),
        }, ensure_ascii=False, indent=2)
    )


def parse_structured_plan(text: str) -> dict | None:
    text = adapter.strip_ansi(text or "")
    candidates = JSON_BLOCK_RE.findall(text)
    stripped = text.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        candidates.append(stripped)
    for raw in reversed(candidates):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if (isinstance(data, dict)
                and isinstance(data.get("summary"), str)
                and isinstance(data.get("steps"), list)):
            return data
    return None


def parse_reviewer_result(text: str) -> dict | None:
    """Extract the stable Reviewer verdict without depending on prose."""
    cleaned = adapter.strip_ansi(text or "")
    candidates = JSON_BLOCK_RE.findall(cleaned)
    candidates.extend(
        match.group(0)
        for match in re.finditer(r"\{[^{}]*\"verdict\"[^{}]*\}", cleaned, re.S))
    for raw in reversed(candidates):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        verdict = str(data.get("verdict", "")).upper()
        if verdict not in ("PASS", "FAIL"):
            continue
        issues = data.get("blocking_issues")
        if not isinstance(issues, list):
            issues = []
        return {
            "verdict": verdict,
            "blocking_issues": [str(item)[:2000] for item in issues[:20]],
            "warnings": (
                data.get("warnings")
                if isinstance(data.get("warnings"), list) else []),
            "evidence_checked": (
                data.get("evidence_checked")
                if isinstance(data.get("evidence_checked"), list) else []),
            "needs_more_context": bool(data.get("needs_more_context", False)),
        }
    return None


def parse_actions(text: str) -> list[dict] | None:
    """Extract the actions array from master output; None on failure."""
    text = adapter.strip_ansi(text or "")
    candidates = JSON_BLOCK_RE.findall(text)
    if not candidates:
        # fallback: last {...} containing "actions"
        for m in re.finditer(r"\{[^{}]*\"actions\".*\}", text, re.S):
            candidates.append(m.group(0))
    for raw in reversed(candidates):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        actions = data.get("actions")
        if isinstance(actions, list):
            return [a for a in actions if isinstance(a, dict) and "action" in a]
    return None


def correction_prompt(bad_output: str, executor_pool: list[dict] | None = None) -> str:
    protocol = PROTOCOL.format(executor_pool=_pool_text(executor_pool))
    return (
        protocol
        + "\n警告：你上一次的输出没有包含规定的 json 动作块，无法执行。原始输出如下：\n"
        + adapter.cap_text(bad_output, 2000)
        + "\n注意：不要寒暄、不要确认、不要解释你的角色。"
        + "你的全部回复必须且只能是一个 ```json 代码块（内容为 {\"actions\": [...]}），"
        + "哪怕只是观望也要输出 {\"actions\": [{\"action\": \"note\", \"text\": \"...\"}]}。"
    )


# 推进性动作：只有这些动作才算"真的在干活"
PROGRESSIVE_ACTIONS = ("dispatch", "followup", "stop", "finish", "request_user_action")


def has_progressive_action(actions: list[dict]) -> bool:
    """检查 actions 列表中是否包含至少一个推进性动作。"""
    return any(a.get("action") in PROGRESSIVE_ACTIONS for a in actions)


def idle_nudge_prompt(idle_count: int, executor_pool: list[dict] | None = None) -> str:
    """连续空转时的催促 prompt：要求主 agent 立即派发任务或结束。"""
    protocol = PROTOCOL.format(executor_pool=_pool_text(executor_pool))
    return (
        protocol
        + f"\n警告：你已经连续 {idle_count} 次没有派发任何执行或审查任务。"
        + "你不能只写 note 或 update_plan 而不推进实际工作。"
        + "现在你必须做出选择之一：\n"
        + "1. dispatch 一个执行任务或审查任务\n"
        + "2. followup 某个已完成的 run 继续跟进\n"
        + "3. request_user_action 请求用户手动操作（如需要编译/测试/评估）\n"
        + "4. finish 宣告目标完成（如果你认为已经没有需要做的）\n"
        + "5. stop 终止某个卡死的 run\n"
        + "不要只输出 note。立即输出包含上述动作之一的 json 代码块。"
    )
