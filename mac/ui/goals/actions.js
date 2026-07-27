import { api } from "../api.js?v=phase25";

export function bindStructuredActions({ getGoalId, refresh }) {
  let acceptInFlight = false;
  const select = (selector) => document.querySelector(selector);

  select("#btn-v2-submit-plan").onclick = async () => {
    try {
      const body = JSON.parse(select("#v2-plan-json").value);
      await api.send("POST", `/api/v2/goals/${getGoalId()}/plan`, body);
      await refresh(getGoalId());
    } catch (error) {
      if (error instanceof SyntaxError) alert("计划 JSON 格式错误");
    }
  };

  select("#btn-v2-implemented").onclick = async () => {
    const button = select("#btn-v2-implemented");
    const goalId = getGoalId();
    button.disabled = true;
    select("#v2-action-feedback").textContent = "正在标记实施完成…";
    try {
      await api.send("POST", `/api/v2/goals/${goalId}/implemented`);
      await refresh(goalId);
      select("#v2-action-feedback").textContent = "已标记实施完成。";
    } catch {
      if (getGoalId() === goalId) button.disabled = false;
    }
  };

  select("#btn-v2-verify").onclick = async () => {
    const button = select("#btn-v2-verify");
    const goalId = getGoalId();
    button.disabled = true;
    select("#v2-action-feedback").textContent = "正在运行验收…";
    try {
      await api.send("POST", `/api/v2/goals/${goalId}/verify`);
      await refresh(goalId);
      select("#v2-action-feedback").textContent = "验收已完成。";
    } catch {
      if (getGoalId() === goalId) button.disabled = false;
    }
  };

  select("#btn-v2-accept").onclick = async () => {
    const button = select("#btn-v2-accept");
    const feedback = select("#v2-action-feedback");
    const goalId = getGoalId();
    if (!goalId || button.disabled) return;
    if (button.dataset.goalStatus === "accepted") {
      feedback.textContent =
        "此任务已经接受；重复点击不会再次执行任何操作。";
      return;
    }
    if (acceptInFlight) {
      feedback.textContent =
        "首次接受请求正在处理；重复点击不会重复执行。";
      return;
    }
    if (!confirm("确认最终接受此任务的结果？接受后任务将结束。")) return;
    acceptInFlight = true;
    feedback.textContent = "正在提交最终接受…";
    button.textContent = "正在接受…";
    try {
      await api.send("POST", `/api/v2/goals/${goalId}/accept`);
      await refresh(goalId);
      feedback.textContent =
        "任务已接受。后续重复点击不会产生额外操作。";
    } finally {
      acceptInFlight = false;
      if (getGoalId() === goalId &&
          button.dataset.goalStatus === "awaiting_acceptance") {
        button.textContent = "最终接受";
      }
    }
  };

  select("#btn-budget-request").onclick = async () => {
    const goalId = getGoalId();
    const detail = await api.get(`/api/v2/goals/${goalId}`);
    const goal = detail.goal;
    const candidates = {
      max_calls: Number(select("#budget-max-runs").value),
      max_tokens: Number(select("#budget-max-tokens").value),
      max_minutes: Number(select("#budget-max-minutes").value),
      max_parallel: Number(select("#budget-max-parallel").value),
      max_attempts: Number(select("#budget-max-attempts").value),
    };
    const body = {};
    for (const [key, value] of Object.entries(candidates)) {
      if (Number.isFinite(value) && value > (goal[key] || 0)) {
        body[key] = value;
      }
    }
    if (!Object.keys(body).length) {
      alert("请至少填写一个高于当前值的预算上限");
      return;
    }
    body.reason = select("#budget-reason").value.trim();
    await api.send(
      "POST", `/api/v2/goals/${goalId}/budget/request`, body);
    await refresh(goalId);
  };
}
