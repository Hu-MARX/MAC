/* MAC UI logic */
const $ = (s) => document.querySelector(s);
const api = {
  async get(p) { const r = await fetch(p); return r.json(); },
  async send(m, p, body, options = {}) {
    const r = await fetch(p, {
      method: m,
      headers: { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!r.ok) {
      const t = await r.text();
      const message = `请求失败 ${r.status}: ${t}`;
      if (!options.silent) alert(message);
      throw new Error(message);
    }
    return r.json();
  },
};

let currentGoalId = null;
let agents = [];
const liveLogs = {};   // run_id -> accumulated text (capped)
const ROLE_LABELS = { master: "主 agent（规划/调度）", executor: "执行 agent", reviewer: "审查 agent" };
const LIVE_LOG_CAP = 30000;
const V2_STATES = new Set([
  "draft", "planning", "awaiting_plan_approval", "executing",
  "implemented", "verifying", "verified", "awaiting_acceptance",
  "accepted", "waiting_user", "blocked", "cancelled",
]);

/* ---------- tabs ---------- */
document.querySelectorAll(".tab").forEach((b) => {
  b.onclick = () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
    document.querySelectorAll(".tab-page").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    $("#tab-" + b.dataset.tab).classList.add("active");
    if (b.dataset.tab === "system") loadSystemStatus(false);
  };
});

/* ---------- websocket ---------- */
function connectWS() {
  const ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onopen = () => { $("#ws-status").textContent = "● 已连接"; $("#ws-status").className = "ws-on"; };
  ws.onclose = () => {
    $("#ws-status").textContent = "● 未连接"; $("#ws-status").className = "ws-off";
    setTimeout(connectWS, 2000);
  };
  ws.onmessage = (e) => {
    const ev = JSON.parse(e.data);
    if (ev.type === "run_log") {
      if (ev.goal_id === currentGoalId) appendLiveLog(ev.run_id, ev.chunk);
      return;
    }
    if (ev.type === "run_heartbeat") {
      if (ev.goal_id === currentGoalId) updateLiveMeta(ev);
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
  };
}

/* ---------- agents & roles ---------- */
async function loadAgents() {
  agents = await api.get("/api/agents");
  await renderRoles();
  await renderExecutorPool();
  const wrap = $("#agent-cards");
  wrap.innerHTML = "";
  for (const a of agents) renderAgentCard(wrap, a);
}

async function renderRoles() {
  if (!agents.length) agents = await api.get("/api/agents");
  const roles = await api.get("/api/roles");
  const rt = $("#role-table tbody");
  rt.innerHTML = "";
  // master 和 reviewer 保持一对一绑定，executor 通过池管理
  for (const role of ["master", "reviewer"]) {
    const tr = document.createElement("tr");
    const opts = agents.map((a) =>
      `<option value="${a.id}" ${roles[role] === a.id ? "selected" : ""}>${a.name} - ${a.model || a.cli}${a.effort ? " · " + a.effort : ""}</option>`).join("");
    tr.innerHTML = `<td>${ROLE_LABELS[role] || role}</td><td><select data-role="${role}">${opts}</select></td>`;
    rt.appendChild(tr);
  }
  rt.querySelectorAll("select").forEach((sel) => {
    sel.onchange = () => api.send("PUT", `/api/roles/${sel.dataset.role}`, { agent_id: sel.value });
  });
}

/* ---------- executor pool ---------- */
async function renderExecutorPool() {
  if (!agents.length) agents = await api.get("/api/agents");
  const pool = await api.get("/api/executor-pool");
  const poolIds = new Set(pool.map((a) => a.id));

  // 渲染池中 agent 列表
  const list = $("#pool-list");
  list.innerHTML = "";
  if (!pool.length) {
    list.innerHTML = '<p class="muted">执行池为空，请从下方添加 agent</p>';
  } else {
    for (const a of pool) {
      const div = document.createElement("div");
      div.className = "pool-item";
      const modelText = a.model ? `模型: ${a.model}` : `CLI: ${a.cli}`;
      div.innerHTML = `<span class="pool-name">${escapeHtml(a.name)}</span>
        <span class="pool-model">${escapeHtml(modelText)}</span>
        <button class="danger pool-remove" data-id="${a.id}">移除</button>`;
      list.appendChild(div);
    }
    list.querySelectorAll(".pool-remove").forEach((b) => {
      b.onclick = async () => {
        await api.send("DELETE", `/api/executor-pool/${b.dataset.id}`);
        renderExecutorPool();
      };
    });
  }

  // 渲染下拉选项：只显示不在池中的 agent
  const sel = $("#pool-select");
  sel.innerHTML = '<option value="">-- 选择 agent --</option>';
  for (const a of agents) {
    if (!poolIds.has(a.id)) {
      const o = document.createElement("option");
      o.value = a.id;
      o.textContent = `${a.name} - ${a.model || a.cli}`;
      sel.appendChild(o);
    }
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
    if (confirm(`删除 agent ${a.name}？`)) { await api.send("DELETE", `/api/agents/${a.id}`); loadAgents(); }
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
    agents = await api.get("/api/agents");
    renderRoles();
    renderExecutorPool();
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

$("#btn-add-agent").onclick = async () => {
  let args;
  try { args = JSON.parse($("#af-args").value || "[]"); }
  catch { alert("参数模板必须是合法 JSON 数组"); return; }
  await api.send("POST", "/api/agents", {
    name: $("#af-name").value, cli: $("#af-cli").value, args,
  });
  $("#af-name").value = $("#af-cli").value = $("#af-args").value = "";
  loadAgents();
};

$("#btn-pool-add").onclick = async () => {
  const sel = $("#pool-select");
  if (!sel.value) { alert("请先选择一个 agent"); return; }
  await api.send("POST", `/api/executor-pool/${sel.value}`);
  renderExecutorPool();
};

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
  for (const k of Object.keys(liveLogs)) delete liveLogs[k];
  loadGoalList();
  loadGoalDetail(id);
}

async function loadGoalList() {
  const goals = await api.get("/api/goals");
  const el = $("#goal-list");
  el.innerHTML = "";
  for (const g of goals) {
    const div = document.createElement("div");
    div.className = "goal-item" + (g.id === currentGoalId ? " active" : "");
    const time = new Date(g.created_at * 1000).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
    div.innerHTML = `<div class="t">${escapeHtml(g.title)}</div>
      <span class="badge ${g.status}">${g.status}</span> <span class="time">${time}</span>`;
    div.onclick = () => selectGoal(g.id);
    el.appendChild(div);
  }
}

function fmtTokens(d) {
  const t = d.tokens;
  if (!t || !t.total) return "";
  const est = t.estimated ? "（含估算）" : "";
  const cost = t.cost ? `，成本约 $${t.cost.toFixed(4)}` : "";
  return `Token 消耗：总计 ${t.total.toLocaleString()}（输入 ${t.input.toLocaleString()} / 输出 ${t.output.toLocaleString()}）${est}${cost}`;
}

async function loadGoalDetail(id) {
  const d = await api.get(`/api/goals/${id}`);
  const g = d.goal;
  $("#goal-empty").hidden = true;
  $("#goal-body").hidden = false;
  $("#gd-title").textContent = g.title;
  $("#gd-status").textContent = g.status;
  $("#gd-status").className = "badge " + g.status;
  $("#gd-ticks").textContent = `ticks: ${g.tick_count}`;
  $("#gd-brief").textContent = g.brief || "";
  $("#gd-summary").textContent = g.summary || "";
  $("#gd-tokens").textContent = fmtTokens(d);
  $("#gd-plan").textContent = d.plan || "（主 agent 尚未产出方案）";

  renderRuns(d.runs);
  renderTimeline(d.decisions);
  renderLivePanel(d);
  if (V2_STATES.has(g.status)) {
    const v2 = await api.get(`/api/v2/goals/${id}`);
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
      `<h4>计划 · ${escapeHtml(d.plan.complexity || "normal")}</h4>` +
      `<p>${escapeHtml(d.plan.summary || "")}</p>` +
      (d.plan.steps || []).map((step) =>
        `<div class="plan-step"><span>${step.position}. ${escapeHtml(step.title)}</span>` +
        `<span class="badge ${escapeHtml(step.status)}">${escapeHtml(step.role)} · ${escapeHtml(step.risk)} · ${escapeHtml(step.status)}</span>` +
        (step.model_profile_id
          ? `<small>${escapeHtml(step.model_profile_id)} · ${escapeHtml(step.selection_reason || "")}</small>`
          : "") + `</div>`
      ).join("");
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
        await api.send("POST", `/api/v2/goals/${g.id}/approvals/${approval.id}`,
          { approved: true, response: "Web UI approved" });
        loadGoalDetail(g.id);
      };
      const no = document.createElement("button");
      no.className = "danger";
      no.textContent = "拒绝";
      no.onclick = async () => {
        await api.send("POST", `/api/v2/goals/${g.id}/approvals/${approval.id}`,
          { approved: false, response: "Web UI rejected" });
        loadGoalDetail(g.id);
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
            `/api/v2/goals/${currentGoalId}/verifications/${verification.id}`,
            {
              passed,
              response: note || "用户已确认通过",
            },
            { silent: true });
          await loadGoalDetail(currentGoalId);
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
  $("#btn-v2-accept").disabled = g.status !== "awaiting_acceptance";
}

$("#btn-v2-submit-plan").onclick = async () => {
  try {
    const body = JSON.parse($("#v2-plan-json").value);
    await api.send("POST", `/api/v2/goals/${currentGoalId}/plan`, body);
    loadGoalDetail(currentGoalId);
  } catch (e) {
    if (e instanceof SyntaxError) alert("计划 JSON 格式错误");
  }
};

$("#btn-v2-implemented").onclick = async () => {
  await api.send("POST", `/api/v2/goals/${currentGoalId}/implemented`);
  loadGoalDetail(currentGoalId);
};
$("#btn-v2-verify").onclick = async () => {
  await api.send("POST", `/api/v2/goals/${currentGoalId}/verify`);
  loadGoalDetail(currentGoalId);
};
$("#btn-v2-accept").onclick = async () => {
  await api.send("POST", `/api/v2/goals/${currentGoalId}/accept`);
  loadGoalDetail(currentGoalId);
};
$("#btn-budget-request").onclick = async () => {
  const detail = await api.get(`/api/v2/goals/${currentGoalId}`);
  const goal = detail.goal;
  const candidates = {
    max_calls: Number($("#budget-max-runs").value),
    max_tokens: Number($("#budget-max-tokens").value),
    max_minutes: Number($("#budget-max-minutes").value),
    max_parallel: Number($("#budget-max-parallel").value),
    max_attempts: Number($("#budget-max-attempts").value),
  };
  const body = {};
  for (const [key, value] of Object.entries(candidates)) {
    if (Number.isFinite(value) && value > (goal[key] || 0)) body[key] = value;
  }
  if (!Object.keys(body).length) {
    alert("请至少填写一个高于当前值的预算上限");
    return;
  }
  body.reason = $("#budget-reason").value.trim();
  await api.send(
    "POST", `/api/v2/goals/${currentGoalId}/budget/request`, body);
  loadGoalDetail(currentGoalId);
};

function renderRuns(runs) {
  const runsEl = $("#gd-runs");
  runsEl.innerHTML = "";
  for (const r of runs) {
    const card = document.createElement("div");
    card.className = "run-card";
    const tk = r.tokens_total ? `${r.tokens_total.toLocaleString()} tok${r.tokens_estimated ? "~" : ""}` : "";
    const deployment = [r.provider, r.model].filter(Boolean).join(" / ");
    const metrics = [
      r.api_calls ? `${r.api_calls} API` : "",
      r.context_chars ? `${r.context_chars.toLocaleString()} ctx` : "",
      r.max_turns ? `≤${r.max_turns} turns` : "",
      r.max_output_tokens ? `≤${r.max_output_tokens.toLocaleString()} out/turn` : "",
      r.token_budget ? `${r.token_budget.toLocaleString()} soft tok` : "",
      r.tokens_input ? `${r.tokens_input.toLocaleString()} in` : "",
      r.tokens_output ? `${r.tokens_output.toLocaleString()} out` : "",
      r.tokens_cache_read ? `${r.tokens_cache_read.toLocaleString()} cache` : "",
      r.tool_profile || "",
      r.budget_outcome || "",
    ].filter(Boolean);
    card.innerHTML = `<div class="head">
      <span class="role">${r.role}</span><span>${escapeHtml(r.title)}</span>
      ${deployment ? `<span class="tk">${escapeHtml(deployment)}</span>` : ""}
      <span class="badge ${r.status}">${r.status}</span><span class="tk">${tk}</span></div>
      <div class="run-metrics">${metrics.map((item) =>
        `<span>${escapeHtml(item)}</span>`).join("")}</div>
      <div class="log">加载中…</div>`;
    const head = card.querySelector(".head");
    const log = card.querySelector(".log");
    head.onclick = async () => {
      card.classList.toggle("open");
      if (card.classList.contains("open")) {
        const data = await api.get(`/api/runs/${r.id}/log?tail=120`);
        log.textContent = data.log || "（无输出）";
      }
    };
    runsEl.appendChild(card);
  }
}

function renderTimeline(decisions) {
  const tl = $("#gd-timeline");
  tl.innerHTML = "";
  for (const dec of decisions) {
    const div = document.createElement("div");
    div.className = "tl-item " + dec.kind;
    let text = dec.content;
    if (dec.kind === "action") { try { text = JSON.stringify(JSON.parse(dec.content)); } catch {} }
    div.innerHTML = `<span class="k">t${dec.tick} ${dec.kind}</span>${escapeHtml(text).slice(0, 500)}`;
    tl.appendChild(div);
  }
  tl.scrollTop = tl.scrollHeight;
}

/* ---------- 右侧实时栏 ---------- */
function renderLivePanel(d) {
  $("#live-tokens").textContent = fmtTokens(d);
  const el = $("#live-runs");
  el.innerHTML = "";
  const active = d.runs.filter((r) => ["running", "stalled", "queued"].includes(r.status));
  if (!active.length) {
    el.innerHTML = `<div class="live-empty">当前没有正在执行的任务</div>`;
    return;
  }
  for (const r of active) {
    const div = document.createElement("div");
    div.className = "live-run";
    div.innerHTML = `<div class="head">
        <span class="role">${r.role}</span><span class="title">${escapeHtml(r.title)}</span>
        <span class="badge ${r.status}">${r.status}</span>
        <button class="warn" data-stop="${r.id}">中断</button></div>
      <div class="meta" id="live-meta-${r.id}">等待运行信息…</div>
      <div class="log" id="live-log-${r.id}"></div>`;
    el.appendChild(div);
    // 先拉一次历史尾部，再由 WS 增量追加
    api.get(`/api/runs/${r.id}/log?tail=60`).then((data) => {
      liveLogs[r.id] = data.log || "";
      const logEl = $(`#live-log-${r.id}`);
      if (logEl) {
        logEl.textContent = liveLogs[r.id] || "（暂无输出——agent 正在思考中，属正常现象，可观察上方计时）";
        logEl.scrollTop = logEl.scrollHeight;
      }
    });
    // 首个心跳到达前，用 run 记录里的时间戳先显示一版
    if (r.started_at) {
      const now = Date.now() / 1000;
      updateLiveMeta({
        run_id: r.id, status: r.status,
        elapsed: Math.round(now - r.started_at),
        since_output: Math.round(now - (r.last_output_at || r.started_at)),
      });
    }
  }
  el.querySelectorAll("[data-stop]").forEach((b) => {
    b.onclick = () => api.send("POST", `/api/runs/${b.dataset.stop}/stop`);
  });
}

function fmtDuration(s) {
  if (s < 60) return `${s}s`;
  return `${Math.floor(s / 60)}m${String(s % 60).padStart(2, "0")}s`;
}

function updateLiveMeta(ev) {
  const metaEl = $(`#live-meta-${ev.run_id}`);
  if (!metaEl) return;
  const waiting = ev.since_output >= ev.elapsed - 1;
  metaEl.textContent = waiting
    ? `⏱ 已运行 ${fmtDuration(ev.elapsed)} · 等待 agent 首次输出…`
    : `⏱ 已运行 ${fmtDuration(ev.elapsed)} · 最后输出 ${fmtDuration(ev.since_output)}前`;
  metaEl.className = "meta" + (ev.status === "stalled" ? " stalled" : "");
}

function appendLiveLog(runId, chunk) {
  const logEl = $(`#live-log-${runId}`);
  if (!logEl) return;
  liveLogs[runId] = ((liveLogs[runId] || "") + chunk).slice(-LIVE_LOG_CAP);
  logEl.textContent = liveLogs[runId];
  logEl.scrollTop = logEl.scrollHeight;
}

/* ---------- 控制 ---------- */
document.querySelectorAll(".controls button").forEach((b) => {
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

/* ---------- 系统状态与审计 ---------- */
async function loadSystemStatus(live = false) {
  $("#system-loading").textContent = live ? "正在连接 Agent 与 Unreal Editor…" : "正在加载…";
  try {
    const status = await api.get(`/api/system/status?live=${live}`);
    const app = status.app;
    const unreal = status.unreal;
    const unrealState = unreal.connected === true ? "已连接" :
      (unreal.connected === false ? "连接失败" :
        (unreal.path_valid ? "已配置，尚未实时探测" : "未正确配置"));
    $("#system-summary").innerHTML = `
      <div class="system-card"><strong>MAC</strong>
        <span>提交 ${escapeHtml(app.commit)}</span>
        <span>数据库 schema ${app.schema_version}</span>
        <span>Python ${escapeHtml(app.python)}</span></div>
      <div class="system-card ${unreal.connected === false ? "system-error" : ""}">
        <strong>Unreal MCP</strong>
        <span>${escapeHtml(unrealState)}</span>
        <span>${escapeHtml(unreal.path || "未配置路径")}</span>
        <span>${unreal.tool_count || 0} 个工具</span>
        ${unreal.error ? `<span class="error-text">${escapeHtml(unreal.error)}</span>` : ""}</div>
      <div class="system-card"><strong>模型与锁</strong>
        <span>${status.models.length} 个已启用模型配置</span>
        <span>${status.resource_locks.length} 个活动资源锁</span>
        <span>${status.recent_mcp_audit.length} 条最近审计</span></div>`;
    const roleRows = Object.entries(status.roles).map(([role, agentId]) =>
      `<tr><td>${escapeHtml(role)}</td><td>${escapeHtml(agentId || "未绑定")}</td></tr>`).join("");
    const agentRows = status.agents.map((agent) =>
      `<tr><td>${escapeHtml(agent.name)}</td><td>${escapeHtml(agent.kind)}</td>` +
      `<td>${agent.available ? "可用" : "不可用"}</td>` +
      `<td>${agent.controlled_mcp ? "任务网关" : "未隔离"}</td>` +
      `<td>${escapeHtml(agent.detail || "")}</td></tr>`).join("");
    $("#system-agents").innerHTML = `
      <table><thead><tr><th>角色</th><th>绑定</th></tr></thead><tbody>${roleRows}</tbody></table>
      <table><thead><tr><th>Agent</th><th>类型</th><th>状态</th><th>MCP</th><th>说明</th></tr></thead>
      <tbody>${agentRows || '<tr><td colspan="5">没有 Agent</td></tr>'}</tbody></table>`;
    const lockRows = status.resource_locks.map((lock) =>
      `<tr><td>${escapeHtml(lock.name)}</td><td>${escapeHtml(lock.holder_run_id)}</td>` +
      `<td>${escapeHtml(lock.goal_id)}</td></tr>`).join("");
    $("#system-locks").innerHTML = `<table><thead><tr><th>资源</th><th>Run</th><th>任务</th></tr></thead>
      <tbody>${lockRows || '<tr><td colspan="3">当前没有活动锁</td></tr>'}</tbody></table>`;
    const auditRows = status.recent_mcp_audit.map((entry) => {
      const argumentsText = JSON.stringify(entry.arguments || {});
      return `<tr><td>${new Date(entry.created_at * 1000).toLocaleString()}</td>` +
        `<td>${escapeHtml(entry.tool_name)}</td><td>${escapeHtml(entry.access)}</td>` +
        `<td class="audit-${escapeHtml(entry.outcome)}">${escapeHtml(entry.outcome)}</td>` +
        `<td>${escapeHtml(entry.goal_id)}</td>` +
        `<td title="${escapeHtml(argumentsText)}">${escapeHtml(argumentsText.slice(0, 120))}</td>` +
        `<td>${escapeHtml(entry.detail || "")}</td></tr>`;
    }).join("");
    $("#system-audit").innerHTML = `<div class="audit-table"><table><thead><tr>` +
      `<th>时间</th><th>工具</th><th>权限</th><th>结果</th><th>任务</th><th>参数</th><th>说明</th>` +
      `</tr></thead><tbody>${auditRows || '<tr><td colspan="7">暂无审计记录</td></tr>'}</tbody></table></div>`;
    $("#system-loading").textContent = `诊断更新时间：${new Date().toLocaleTimeString()}`;
  } catch (error) {
    $("#system-loading").textContent = error.message;
  }
}

$("#btn-system-refresh").onclick = () => loadSystemStatus(true);

/* ---------- boot ---------- */
connectWS();
loadAgents();
loadGoalList();
setInterval(() => { if (currentGoalId) loadGoalDetail(currentGoalId); }, 10000);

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
  hideUserActionModal();
  if (!gid || !uid) return;
  try {
    await api.send("POST", `/api/goals/${gid}/user-actions/${uid}/resolve`, { response });
  } catch { alert("提交反馈失败，请稍后重试（请求仍保留）"); }
};

$("#ua-skip").onclick = async () => {
  const gid = currentUaGoalId, uid = currentUaId;
  hideUserActionModal();
  if (!gid || !uid) return;
  try {
    await api.send("POST", `/api/goals/${gid}/user-actions/${uid}/resolve`, { response: "" });
  } catch { alert("操作失败，请稍后重试（请求仍保留）"); }
};

$("#ua-close").onclick = () => hideUserActionModal();
