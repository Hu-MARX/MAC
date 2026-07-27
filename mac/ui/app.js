/* MAC UI logic */
import { api, initializeApi } from "./api.js?v=phase25";
import { connectRealtime } from "./realtime.js?v=phase19";
import { systemPage } from "./system.js?v=phase27";
import { agentSettings } from "./agents/settings.js?v=phase24";
import {
  isStructuredStatus,
  renderStageFocus,
  renderWorkflow,
  statusLabel,
} from "./workflow.js?v=phase19";
import { renderGoalList } from "./goals/list.js?v=phase20";
import {
  formatTokens,
  runViews,
} from "./goals/runs.js?v=phase19";
import { bindStructuredActions } from "./goals/actions.js?v=phase19";

const $ = (s) => document.querySelector(s);

let currentGoalId = null;
let detailRequestSequence = 0;

function planValue(value) {
  if (Array.isArray(value)) return value.join(" ");
  if (value && typeof value === "object") return JSON.stringify(value);
  return String(value ?? "");
}

function planDetail(label, className, values) {
  const items = Array.isArray(values) ? values : [];
  const content = items.length
    ? `<ul>${items.map((item) =>
        `<li><code>${escapeHtml(planValue(item))}</code></li>`).join("")}</ul>`
    : '<span class="muted">未声明</span>';
  return `<div class="plan-step-detail ${className}">` +
    `<strong>${label}</strong>${content}</div>`;
}

function renderPlanStep(step) {
  return `<article class="plan-step">
    <div class="plan-step-head">
      <strong>${step.position}. ${escapeHtml(step.title)}</strong>
      <span class="badge ${escapeHtml(step.status)}">` +
        `${escapeHtml(step.role)} · ${escapeHtml(step.risk)} · ${escapeHtml(step.status)}` +
      `</span>
    </div>
    <p class="plan-step-description">${escapeHtml(
      step.description || "未提供步骤说明")}</p>
    ${step.model_profile_id
      ? `<div class="plan-step-model"><strong>执行配置</strong>` +
        `<code>${escapeHtml(step.model_profile_id)}</code>` +
        (step.selection_reason
          ? `<span>${escapeHtml(step.selection_reason)}</span>` : "") + `</div>`
      : ""}
    ${planDetail("允许修改范围", "plan-step-paths", step.allowed_paths)}
    ${planDetail("验证命令", "plan-step-commands", step.verification_commands)}
    ${planDetail("验收标准", "plan-step-criteria", step.acceptance_criteria)}
  </article>`;
}

/* ---------- tabs ---------- */
document.querySelectorAll(".tab").forEach((b) => {
  b.onclick = () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
    document.querySelectorAll(".tab-page").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    $("#tab-" + b.dataset.tab).classList.add("active");
    if (b.dataset.tab === "system") systemPage.load(false);
  };
});

/* ---------- websocket ---------- */
function handleRealtimeEvent(ev) {
    if (ev.type === "run_log") {
      if (ev.goal_id === currentGoalId) {
        runViews.appendLiveLog(ev.run_id, ev.chunk);
      }
      return;
    }
    if (ev.type === "run_heartbeat") {
      if (ev.goal_id === currentGoalId) runViews.updateLiveMeta(ev);
      return;  // 心跳不触发整页刷新
    }
    if (ev.type === "user_action_requested") {
      if (ev.goal_id === currentGoalId) showUserActionModal(ev);
      loadGoalList();
      return;
    }
    if (ev.type === "user_action_resolved") {
      hideUserActionModal();
      loadGoalList();
      if (ev.goal_id === currentGoalId) loadGoalDetail(currentGoalId);
      return;
    }
    if (ev.goal_id) {
      loadGoalList();
      if (ev.goal_id === currentGoalId) loadGoalDetail(currentGoalId);
    }
}

const EFFORT_OPTIONS = {
  kimi: ["low", "medium", "high", "xhigh", "max"],
  opencode: ["minimal", "low", "high", "max"],
};

function detectKind(cli) {
  const name = cli.split(/[\\/]/).pop().toLowerCase();
  for (const k of ["codex", "kimi", "hermes", "opencode"]) if (name.startsWith(k)) return k;
  return "custom";
}

function renderAgentCard(wrap, a) {
  const kind = detectKind(a.cli);
  const caps = a.capabilities || {};
  const mcpLabel = caps.controlled_mcp ? "任务 MCP 已隔离" : "任务 MCP 待隔离";
  const mcpClass = caps.controlled_mcp ? "ready" : "pending";
  const card = document.createElement("div");
  card.className = "agent-card";
  card.dataset.agentId = a.id;
  const efforts = EFFORT_OPTIONS[kind] || [];
  const effortField = efforts.length
    ? `<div class="ac-field"><label>思考强度</label><select data-f="effort">
        <option value="">（默认）</option>
        ${efforts.map((e) => `<option ${a.effort === e ? "selected" : ""}>${e}</option>`).join("")}
      </select></div>`
    : "";
  card.innerHTML = `
    <div class="ac-head">
      <span class="ac-name"><input data-f="name" value="${escapeHtml(a.name)}" class="ac-name-input"></span>
      <span class="kind-badge">${kind}</span>
      <span class="mcp-badge ${mcpClass}" title="MAC 是否能按任务授予 MCP，而不修改个人全局配置">${mcpLabel}</span>
      <span class="ac-cli"><code>${escapeHtml(a.cli)}</code></span>
      <span class="ac-cfg" data-role="cfg"></span>
      <span class="spacer"></span>
      <span class="ac-feedback" data-role="fb"></span>
      <button data-act="test">测试</button>
      <button data-act="toggle">配置</button>
      <button data-act="del" class="danger">删除</button>
    </div>
    <div class="ac-body">
      <div class="ac-grid">
        <div class="ac-field"><label>供应商 provider</label>
          <select data-f="provider"><option value="">（CLI 默认）</option></select></div>
        <div class="ac-field"><label>API Key${a.has_key ? `（MAC 已存 ${a.key_hint}，输入则替换）` : "（留空则用 CLI 侧凭证）"}</label>
          <input data-f="api_key" type="password" placeholder="${a.has_key ? "••••••••" : "sk-..."}"></div>
        <div class="ac-field full"><label>Base URL（自定义端点，可选）</label>
          <input data-f="base_url" value="${escapeHtml(a.base_url || "")}" placeholder="https://api.example.com/v1"></div>
        <div class="ac-field full"><label>模型 model（下拉选择，或点「拉取列表」从端点刷新）</label>
          <div class="row">
            <select data-f="model"><option value="">（CLI 默认）</option></select>
            <button data-act="fetch-models">拉取列表</button>
          </div></div>
        <div class="ac-field full"><span class="ac-current" data-role="current"></span></div>
        ${effortField}
        <div class="ac-field full"><label>性能描述（写给主 agent 看，帮助它按任务难度选 agent；留空则主 agent 从名称和模型自行推断）</label>
          <input data-f="description" value="${escapeHtml(a.description || "")}" placeholder="如：擅长复杂推理和架构设计 / 轻量快速，适合简单任务"></div>
        <div class="ac-field full"><label>参数模板 args（JSON 数组，{prompt}/{workspace}/{usage} 占位符）</label>
          <input data-f="args" value='${escapeHtml(JSON.stringify(a.args))}'></div>
      </div>
      <div class="ac-actions">
        <button data-act="save">保存配置</button>
        <span class="muted">保存后对之后派发的任务生效，进行中的 run 不受影响</span>
      </div>
    </div>`;
  wrap.appendChild(card);

  const fb = card.querySelector('[data-role="fb"]');
  const cfgSpan = card.querySelector('[data-role="cfg"]');
  const renderCfg = (m, e, p) => {
    const parts = [];
    if (m) parts.push(`模型 ${m}`);
    if (e) parts.push(`强度 ${e}`);
    if (p) parts.push(`供应商 ${p}`);
    cfgSpan.textContent = parts.length ? parts.join(" · ") : "（CLI 默认配置）";
  };
  renderCfg(a.model, a.effort, a.provider);
  const field = (f) => card.querySelector(`[data-f="${f}"]`);

  // 从 CLI 原生命令拉取供应商/模型候选，填充下拉
  let optionsData = null;
  const modelSel = field("model");
  const setModelOptions = (ms) => {
    const keep = modelSel.value && modelSel.value !== "__custom__" ? modelSel.value : (a.model || "");
    modelSel.innerHTML = '<option value="">（CLI 默认）</option>';
    for (const m of ms) {
      const o = document.createElement("option");
      o.value = m.id; o.textContent = m.label && m.label !== m.id ? `${m.id} — ${m.label}` : m.id;
      modelSel.appendChild(o);
    }
    if (keep && ![...modelSel.options].some((o) => o.value === keep)) {
      const o = document.createElement("option");
      o.value = keep; o.textContent = keep;
      modelSel.appendChild(o);
    }
    const custom = document.createElement("option");
    custom.value = "__custom__"; custom.textContent = "✎ 自定义输入…";
    modelSel.appendChild(custom);
    modelSel.value = keep;
  };
  modelSel.addEventListener("change", () => {
    if (modelSel.value !== "__custom__") return;
    const id = prompt("输入模型 ID（如 glm-4.5-air）：");
    if (id && id.trim()) {
      const o = document.createElement("option");
      o.value = id.trim(); o.textContent = id.trim();
      modelSel.insertBefore(o, modelSel.lastElementChild);
      modelSel.value = id.trim();
    } else {
      modelSel.value = a.model || "";
    }
  });
  const fillModelSuggestions = (providerId) => {
    if (!optionsData) return;
    const ms = optionsData.models.filter((m) => !providerId || m.provider === providerId
      || m.id.startsWith(providerId + "/"));
    setModelOptions(ms);
  };
  api.get(`/api/agents/${a.id}/options`).then((opts) => {
    optionsData = opts;
    const sel = field("provider");
    for (const p of opts.providers || []) {
      const o = document.createElement("option");
      o.value = p.id;
      const name = p.label && p.label !== p.id ? `${p.label} (${p.id})` : p.id;
      o.textContent = name + (p.key_hint ? `（${p.key_hint}）`
        : p.has_credential ? "（已有凭证）"
        : p.env_key ? `（需 ${p.env_key}）` : "（需 API Key）");
      sel.appendChild(o);
    }
    if (a.provider && ![...sel.options].some((o) => o.value === a.provider)) {
      const o = document.createElement("option");
      o.value = a.provider; o.textContent = a.provider;
      sel.appendChild(o);
    }
    sel.value = a.provider || "";
    fillModelSuggestions(sel.value);
    modelSel.value = a.model || "";
    sel.onchange = () => {
      fillModelSuggestions(sel.value);
      const p = (opts.providers || []).find((x) => x.id === sel.value);
      if (p && p.base_url && !field("base_url").value) field("base_url").value = p.base_url;
    };
    const cur = opts.current || {};
    const curText = [cur.provider && `供应商 ${cur.provider}`,
                     cur.model && `模型 ${cur.model}`].filter(Boolean).join(" · ");
    card.querySelector('[data-role="current"]').textContent =
      "CLI 当前生效：" + (curText || "见上方已保存值（留空项用 CLI 默认）");
  }).catch(() => {});
  card.querySelector('[data-act="toggle"]').onclick = () => card.classList.toggle("open");
  card.querySelector('[data-act="del"]').onclick = async () => {
    if (confirm(`删除 agent ${a.name}？`)) {
      await api.send("DELETE", `/api/agents/${a.id}`);
      agentSettings.load();
    }
  };
  card.querySelector('[data-act="save"]').onclick = async () => {
    let args;
    try { args = JSON.parse(field("args").value || "[]"); }
    catch { fb.className = "ac-feedback err"; fb.textContent = "args 不是合法 JSON"; return; }
    await api.send("PUT", `/api/agents/${a.id}`, {
      name: field("name").value.trim() || a.name, cli: a.cli, args, env: a.env, notes: a.notes,
      provider: field("provider").value.trim(),
      model: field("model").value.trim(),
      api_key: field("api_key").value.trim(),
      base_url: field("base_url").value.trim(),
      effort: field("effort") ? field("effort").value : "",
      description: field("description").value.trim(),
    });
    fb.className = "ac-feedback ok"; fb.textContent = "已保存";
    renderCfg(field("model").value.trim(),
              field("effort") ? field("effort").value : "",
              field("provider").value.trim());
    // 同步角色绑定下拉的显示（名称/模型可能变了）
    await agentSettings.refreshBindings();
  };
  card.querySelector('[data-act="fetch-models"]').onclick = async () => {
    fb.className = "ac-feedback"; fb.textContent = "拉取模型列表…";
    const r = await api.send("POST", "/api/providers/models", {
      base_url: field("base_url").value.trim(), api_key: field("api_key").value.trim(),
      agent_id: a.id,
    });
    if (r.ok) {
      const existing = new Set([...modelSel.options].map((o) => o.value));
      let added = 0;
      for (const id of r.models) {
        if (!existing.has(id)) {
          const o = document.createElement("option");
          o.value = id; o.textContent = id;
          modelSel.insertBefore(o, modelSel.lastElementChild);
          added++;
        }
      }
      fb.className = "ac-feedback ok";
      fb.textContent = r.note || `拉到 ${r.models.length} 个模型（新增 ${added}）`;
    } else {
      fb.className = "ac-feedback err"; fb.textContent = "拉取失败：" + r.error;
    }
  };
  card.querySelector('[data-act="test"]').onclick = async () => {
    fb.className = "ac-feedback"; fb.textContent = "实测中（发一个最小任务）…";
    await card.querySelector('[data-act="save"]').onclick();
    const r = await api.send("POST", `/api/agents/${a.id}/test`);
    if (r.ok) {
      fb.className = "ac-feedback ok";
      fb.textContent = `✓ 可用（${r.latency_s}s）：${(r.output || "").slice(0, 120)}`;
    } else {
      fb.className = "ac-feedback err";
      fb.textContent = `✗ ${r.error || ""} ${(r.output || "").slice(-200)}`;
    }
  };
}

/* ---------- goals ---------- */
$("#btn-new-goal").onclick = () => { $("#new-goal-form").hidden = !$("#new-goal-form").hidden; };

$("#btn-create-goal").onclick = async () => {
  const title = $("#goal-title").value.trim();
  const brief = $("#goal-brief").value.trim();
  if (!title && !brief) { alert("请填写需求描述（或标题）"); return; }
  const d = await api.send("POST", "/api/v2/goals", {
    title: title || brief.slice(0, 30),
    brief,
    project_path: $("#goal-project").value.trim(),
    mode: $("#goal-mode").value,
    cost_profile: $("#goal-cost").value,
    workspace_mode: "auto",
  });
  const g = d.goal;
  $("#goal-title").value = $("#goal-brief").value = "";
  $("#goal-project").value = "";
  $("#new-goal-form").hidden = true;
  selectGoal(g.id);
};

function selectGoal(id) {
  currentGoalId = id;
  $("#v2-action-feedback").textContent = "";
  runViews.clearLogs();
  loadGoalList();
  loadGoalDetail(id);
}

async function loadGoalList() {
  const goals = await api.get("/api/goals");
  renderGoalList(goals, {
    currentGoalId,
    onSelect: selectGoal,
  });
}

async function loadGoalDetail(id) {
  const requestSequence = ++detailRequestSequence;
  const d = await api.get(`/api/goals/${id}`);
  if (currentGoalId !== id || requestSequence !== detailRequestSequence) return;
  const g = d.goal;
  $("#goal-empty").hidden = true;
  $("#goal-body").hidden = false;
  $("#gd-title").textContent = g.title;
  $("#gd-status").textContent = statusLabel(g.status);
  $("#gd-status").title = g.status;
  $("#gd-status").className = "badge " + g.status;
  $("#gd-ticks").textContent = `ticks: ${g.tick_count}`;
  $("#gd-brief").textContent = g.brief || "";
  $("#gd-summary").textContent = g.summary || "";
  $("#gd-tokens").textContent = formatTokens(d);
  $("#gd-plan").textContent = d.plan || "（主 agent 尚未产出方案）";
  renderWorkflow($("#goal-workflow"), g.status);
  renderStageFocus($("#goal-stage-focus"), g.status);

  runViews.renderRuns(d.runs);
  runViews.renderTimeline(d.decisions);
  runViews.renderLivePanel(d);
  if (isStructuredStatus(g.status)) {
    const v2 = await api.get(`/api/v2/goals/${id}`);
    if (currentGoalId !== id || requestSequence !== detailRequestSequence) return;
    renderV2(v2);
  } else {
    $("#v2-panel").hidden = true;
  }

  // 如果有待处理的用户操作请求，弹窗显示
  if (d.pending_user_actions && d.pending_user_actions.length) {
    showUserActionModal({
      goal_id: id,
      ua_id: d.pending_user_actions[0].id,
      title: d.pending_user_actions[0].title,
      instructions: d.pending_user_actions[0].instructions,
    });
  }
}

function renderV2(d) {
  $("#v2-panel").hidden = false;
  const g = d.goal;
  const b = d.budget || {};
  const roleUsage = ["master", "executor", "reviewer"].map((role) => {
    const runs = (d.runs || []).filter((run) => run.role === role);
    const tokens = runs.reduce((sum, run) => sum + (run.tokens_total || 0), 0);
    const output = runs.reduce((sum, run) => sum + (run.tokens_output || 0), 0);
    const cache = runs.reduce((sum, run) => sum + (run.tokens_cache_read || 0), 0);
    const calls = runs.reduce((sum, run) => sum + (run.api_calls || 0), 0);
    return `${role} ${tokens.toLocaleString()} gross / ` +
      `${output.toLocaleString()} out / ${cache.toLocaleString()} cache / ${calls} API`;
  }).join("；");
  $("#v2-budget").textContent =
    `预算：${b.calls || 0}/${g.max_calls || "∞"} Run，` +
    `${(b.tokens || 0).toLocaleString()}/${(g.max_tokens || 0).toLocaleString()} Token，` +
    `并行上限 ${g.max_parallel || 1}。${roleUsage}`;
  $("#v2-token-breakdown").textContent =
    `Token 明细：直接计费口径 ${(b.direct_tokens || 0).toLocaleString()}，` +
    `输入 ${(b.input_tokens || 0).toLocaleString()}，` +
    `输出 ${(b.output_tokens || 0).toLocaleString()}，` +
    `缓存读 ${(b.cache_read_tokens || 0).toLocaleString()}，` +
    `缓存写 ${(b.cache_write_tokens || 0).toLocaleString()}，` +
    `推理 ${(b.reasoning_tokens || 0).toLocaleString()}，` +
    `供应商 API ${b.api_calls || 0}，估算成本 $${(b.estimated_cost || 0).toFixed(4)}`;
  const budgetDefaults = {
    "#budget-max-runs": g.max_calls,
    "#budget-max-tokens": g.max_tokens,
    "#budget-max-minutes": g.max_minutes,
    "#budget-max-parallel": g.max_parallel,
    "#budget-max-attempts": g.max_attempts,
  };
  for (const [selector, value] of Object.entries(budgetDefaults)) {
    const input = $(selector);
    if (document.activeElement !== input) input.value = value || "";
  }
  const planView = $("#v2-plan-view");
  if (d.plan) {
    planView.innerHTML =
      `<div class="plan-view-head">
        <div>
          <h4>待审阅计划 · ${escapeHtml(d.plan.complexity || "normal")}</h4>
          <p>${escapeHtml(d.plan.summary || "Master 未提供计划摘要")}</p>
        </div>
        <span class="badge ${escapeHtml(d.plan.status || "draft")}">` +
          `${escapeHtml(d.plan.status || "draft")}</span>
      </div>` +
      (g.status === "awaiting_plan_approval"
        ? `<p class="plan-review-notice">请完整检查以下步骤、修改范围和验证方式，再决定是否批准。</p>`
        : "") +
      `<div class="plan-step-list">${(d.plan.steps || [])
        .map(renderPlanStep).join("")}</div>`;
  } else {
    planView.innerHTML = g.status === "planning"
      ? "<p class=\"muted\">Master 正在分析项目并生成结构化计划…</p>" : "";
  }
  $("#v2-plan-editor").hidden = g.status !== "planning";

  const approvals = $("#v2-approvals");
  approvals.innerHTML = "<h4>审批</h4>";
  for (const approval of d.approvals || []) {
    const item = document.createElement("div");
    item.className = "approval-item";
    const requestSummary = approval.kind === "budget"
      ? ` · ${escapeHtml(JSON.stringify(approval.request.proposed || {}))}`
      : "";
    item.innerHTML = `<span>${escapeHtml(approval.kind)} · ` +
      `${escapeHtml(approval.status)}${requestSummary}</span>`;
    if (approval.status === "pending") {
      const yes = document.createElement("button");
      yes.textContent = "批准";
      yes.onclick = async () => {
        yes.disabled = true;
        no.disabled = true;
        try {
          await api.send("POST", `/api/v2/goals/${g.id}/approvals/${approval.id}`,
            { approved: true, response: "Web UI approved" });
          await loadGoalDetail(g.id);
        } catch {
          yes.disabled = false;
          no.disabled = false;
        }
      };
      const no = document.createElement("button");
      no.className = "danger";
      no.textContent = "拒绝";
      no.onclick = async () => {
        yes.disabled = true;
        no.disabled = true;
        try {
          await api.send("POST", `/api/v2/goals/${g.id}/approvals/${approval.id}`,
            { approved: false, response: "Web UI rejected" });
          await loadGoalDetail(g.id);
        } catch {
          yes.disabled = false;
          no.disabled = false;
        }
      };
      item.append(yes, no);
    }
    approvals.appendChild(item);
  }

  const verifications = $("#v2-verifications");
  verifications.innerHTML = "<h4>验收证据</h4>";
  for (const verification of d.verifications || []) {
    const item = document.createElement("div");
    item.className = "verification-item";
    const summary = document.createElement("div");
    summary.className = "verification-summary";
    summary.textContent = `${verification.criterion_type}: ${verification.status}` +
      (verification.exit_code === null ? "" : ` (exit ${verification.exit_code})`);
    item.appendChild(summary);
    if (verification.status === "pending" &&
        ["manual", "pie", "visual"].includes(verification.criterion_type)) {
      item.classList.add("verification-pending");
      const instructions = verification.evidence?.instructions;
      if (instructions) {
        const hint = document.createElement("div");
        hint.className = "verification-instructions";
        hint.textContent = instructions;
        item.appendChild(hint);
      }
      const response = document.createElement("textarea");
      response.rows = 2;
      response.placeholder = "填写验收结果或问题说明；未通过时必须说明原因";
      response.setAttribute("aria-label", "人工验收说明");
      const feedback = document.createElement("div");
      feedback.className = "verification-feedback";
      const pass = document.createElement("button");
      pass.textContent = "确认通过";
      const fail = document.createElement("button");
      fail.textContent = "记录未通过";
      fail.className = "danger";
      const actions = document.createElement("div");
      actions.className = "verification-actions";
      const resolve = async (passed) => {
        const note = response.value.trim();
        if (!passed && !note) {
          feedback.textContent = "请先填写未通过的原因。";
          response.focus();
          return;
        }
        pass.disabled = true;
        fail.disabled = true;
        feedback.textContent = "正在提交…";
        try {
          await api.send("POST",
            `/api/v2/goals/${g.id}/verifications/${verification.id}`,
            {
              passed,
              response: note || "用户已确认通过",
            },
            { silent: true });
          await loadGoalDetail(g.id);
        } catch (error) {
          feedback.textContent = `${error.message}；输入内容已保留，可重试。`;
          pass.disabled = false;
          fail.disabled = false;
        }
      };
      pass.onclick = () => resolve(true);
      fail.onclick = () => resolve(false);
      actions.append(pass, fail);
      item.append(response, feedback, actions);
    }
    verifications.appendChild(item);
  }
  $("#btn-v2-implemented").disabled = g.status !== "executing";
  $("#btn-v2-verify").disabled = g.status !== "implemented";
  const acceptButton = $("#btn-v2-accept");
  acceptButton.dataset.goalStatus = g.status;
  acceptButton.disabled = !["awaiting_acceptance", "accepted"].includes(g.status);
  acceptButton.textContent = g.status === "accepted" ? "已接受（可再次确认）" : "最终接受";
}

/* ---------- 传统任务控制 ---------- */
// Only bind buttons that declare a legacy goal action. The structured task
// controls share the visual class but own dedicated handlers above.
document.querySelectorAll(".goal-head .controls button[data-act]").forEach((b) => {
  b.onclick = () => api.send("POST", `/api/goals/${currentGoalId}/${b.dataset.act}`)
    .then(() => loadGoalDetail(currentGoalId));
});

$("#btn-intervene").onclick = async () => {
  const msg = $("#intervene-msg").value.trim();
  if (!msg) return;
  await api.send("POST", `/api/goals/${currentGoalId}/intervene`, { message: msg });
  $("#intervene-msg").value = "";
};
$("#intervene-msg").onkeydown = (e) => { if (e.key === "Enter") $("#btn-intervene").click(); };

function escapeHtml(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

/* ---------- boot ---------- */
systemPage.bind();
agentSettings.bind({ cardRenderer: renderAgentCard });
bindStructuredActions({
  getGoalId: () => currentGoalId,
  refresh: loadGoalDetail,
});
const compatibility = initializeApi();
connectRealtime(handleRealtimeEvent);
compatibility.finally(() => {
  agentSettings.load().catch(() => {});
  loadGoalList().catch(() => {});
});
setInterval(() => {
  const active = document.activeElement;
  const editing = active && $("#goal-body").contains(active) &&
    ["INPUT", "TEXTAREA", "SELECT"].includes(active.tagName);
  if (currentGoalId && !editing) {
    loadGoalDetail(currentGoalId).catch(() => {});
  }
}, 10000);

/* ---------- 用户操作请求弹窗 ---------- */
let currentUaId = null;
let currentUaGoalId = null;

function showUserActionModal(ev) {
  // 同一个请求不重复弹
  if (currentUaId === ev.ua_id) return;
  currentUaId = ev.ua_id;
  currentUaGoalId = ev.goal_id;
  $("#ua-title").textContent = ev.title || "需要您的操作";
  $("#ua-instructions").textContent = ev.instructions || "";
  $("#ua-response").value = "";
  $("#ua-modal").hidden = false;
}

function hideUserActionModal() {
  $("#ua-modal").hidden = true;
  currentUaId = null;
  currentUaGoalId = null;
}

$("#ua-submit").onclick = async () => {
  const response = $("#ua-response").value.trim();
  const gid = currentUaGoalId, uid = currentUaId;
  if (!gid || !uid) return;
  $("#ua-submit").disabled = true;
  $("#ua-skip").disabled = true;
  try {
    await api.send(
      "POST", `/api/goals/${gid}/user-actions/${uid}/resolve`,
      { response }, { silent: true });
    hideUserActionModal();
  } catch {
    alert("提交反馈失败，请稍后重试；输入内容已保留。");
  } finally {
    $("#ua-submit").disabled = false;
    $("#ua-skip").disabled = false;
  }
};

$("#ua-skip").onclick = async () => {
  const gid = currentUaGoalId, uid = currentUaId;
  if (!gid || !uid) return;
  $("#ua-submit").disabled = true;
  $("#ua-skip").disabled = true;
  try {
    await api.send(
      "POST", `/api/goals/${gid}/user-actions/${uid}/resolve`,
      { response: "" }, { silent: true });
    hideUserActionModal();
  } catch {
    alert("操作失败，请稍后重试；请求仍保留。");
  } finally {
    $("#ua-submit").disabled = false;
    $("#ua-skip").disabled = false;
  }
};

$("#ua-close").onclick = () => hideUserActionModal();
