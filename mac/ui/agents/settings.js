import { api } from "../api.js?v=phase25";
import { modelProfiles } from "./models.js?v=phase24";

const $ = (selector) => document.querySelector(selector);
const escapeHtml = (value) => String(value).replace(
  /[&<>"]/g,
  (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[char]));
const ROLE_LABELS = { master: "主 agent（规划/调度）", reviewer: "审查 agent" };
let agents = [];
let renderCard = null;

function visibleAgents() {
  const query = $("#agent-search").value.trim().toLowerCase();
  const availability = $("#agent-availability-filter").value;
  return agents.filter((agent) => {
    const available = agent.capabilities?.available !== false;
    const matchesAvailability = !availability ||
      (availability === "available" ? available : !available);
    const text = [
      agent.name, agent.cli, agent.model, agent.provider,
    ].filter(Boolean).join(" ").toLowerCase();
    return matchesAvailability && (!query || text.includes(query));
  });
}

function renderCards() {
  const cards = $("#agent-cards");
  cards.innerHTML = "";
  const visible = visibleAgents();
  for (const agent of visible) renderCard(cards, agent);
  $("#agent-filter-status").textContent =
    `${visible.length}/${agents.length} 个 Agent`;
  if (!visible.length) {
    cards.innerHTML = '<p class="agent-empty">没有符合条件的 Agent</p>';
  }
}

async function renderRoles() {
  const roles = await api.get("/api/roles");
  const body = $("#role-table tbody");
  body.innerHTML = "";
  for (const role of ["master", "reviewer"]) {
    const row = document.createElement("tr");
    const options = agents.map((agent) =>
      `<option value="${escapeHtml(agent.id)}" ${roles[role] === agent.id ? "selected" : ""}>` +
      `${escapeHtml(agent.name)} - ${escapeHtml(agent.model || agent.cli)}` +
      `${agent.effort ? " · " + escapeHtml(agent.effort) : ""}</option>`).join("");
    row.innerHTML = `<td>${ROLE_LABELS[role]}</td>` +
      `<td><select data-role="${role}">${options}</select></td>`;
    body.appendChild(row);
  }
  body.querySelectorAll("select").forEach((select) => {
    select.onchange = () => api.send(
      "PUT", `/api/roles/${select.dataset.role}`, { agent_id: select.value });
  });
}

async function renderPool() {
  const pool = await api.get("/api/executor-pool");
  const poolIds = new Set(pool.map((agent) => agent.id));
  const list = $("#pool-list");
  list.innerHTML = pool.length ? "" :
    '<p class="muted">执行池为空，请从下方添加 agent</p>';
  for (const agent of pool) {
    const item = document.createElement("div");
    item.className = "pool-item";
    const model = agent.model ? `模型: ${agent.model}` : `CLI: ${agent.cli}`;
    item.innerHTML = `<span class="pool-name">${escapeHtml(agent.name)}</span>
      <span class="pool-model">${escapeHtml(model)}</span>
      <button class="danger pool-remove" data-id="${escapeHtml(agent.id)}">移除</button>`;
    list.appendChild(item);
  }
  list.querySelectorAll(".pool-remove").forEach((button) => {
    button.onclick = async () => {
      await api.send("DELETE", `/api/executor-pool/${button.dataset.id}`);
      await renderPool();
    };
  });
  const select = $("#pool-select");
  select.innerHTML = '<option value="">-- 选择 agent --</option>';
  for (const agent of agents.filter((item) => !poolIds.has(item.id))) {
    const option = document.createElement("option");
    option.value = agent.id;
    option.textContent = `${agent.name} - ${agent.model || agent.cli}`;
    select.appendChild(option);
  }
}

async function refreshBindings() {
  agents = await api.get("/api/agents");
  modelProfiles.setAgents(agents);
  await Promise.all([renderRoles(), renderPool()]);
}

async function load() {
  await refreshBindings();
  renderCards();
  await modelProfiles.load();
}

function bind({ cardRenderer }) {
  renderCard = cardRenderer;
  modelProfiles.bind();
  $("#agent-search").oninput = renderCards;
  $("#agent-availability-filter").onchange = renderCards;
  $("#btn-scan-agents").onclick = async () => {
    const button = $("#btn-scan-agents");
    button.disabled = true;
    $("#agent-batch-feedback").textContent = "正在扫描本机 Agent…";
    try {
      const result = await api.send("POST", "/api/agents/scan");
      await load();
      const names = (result.agents || []).map((agent) => agent.name);
      $("#agent-batch-feedback").textContent = names.length
        ? `扫描完成，已发现并注册 ${names.length} 个：${names.join("、")}`
        : "扫描完成，未发现受支持的 Agent CLI";
    } catch (error) {
      $("#agent-batch-feedback").textContent = `扫描失败：${error.message}`;
    } finally {
      button.disabled = false;
    }
  };
  $("#btn-test-visible-agents").onclick = async () => {
    const button = $("#btn-test-visible-agents");
    const targets = visibleAgents();
    if (!targets.length) return;
    button.disabled = true;
    let passed = 0;
    for (let index = 0; index < targets.length; index += 1) {
      const agent = targets[index];
      $("#agent-batch-feedback").textContent =
        `正在测试 ${index + 1}/${targets.length}：${agent.name}`;
      const feedback = document.querySelector(
        `.agent-card[data-agent-id="${CSS.escape(agent.id)}"] [data-role="fb"]`);
      if (feedback) feedback.textContent = "批量测试中…";
      try {
        const result = await api.send(
          "POST", `/api/agents/${agent.id}/test`, undefined, { silent: true });
        if (result.ok) passed += 1;
        if (feedback) {
          feedback.className = `ac-feedback ${result.ok ? "ok" : "err"}`;
          feedback.textContent = result.ok
            ? `✓ 可用（${result.latency_s}s）`
            : `✗ ${result.error || result.output || "测试失败"}`;
        }
      } catch (error) {
        if (feedback) {
          feedback.className = "ac-feedback err";
          feedback.textContent = `✗ ${error.message}`;
        }
      }
    }
    $("#agent-batch-feedback").textContent =
      `批量测试完成：${passed}/${targets.length} 可用`;
    button.disabled = false;
  };
  $("#btn-add-agent").onclick = async () => {
    let args;
    try { args = JSON.parse($("#af-args").value || "[]"); }
    catch { alert("参数模板必须是合法 JSON 数组"); return; }
    await api.send("POST", "/api/agents", {
      name: $("#af-name").value, cli: $("#af-cli").value, args,
    });
    $("#af-name").value = $("#af-cli").value = $("#af-args").value = "";
    await load();
  };
  $("#btn-pool-add").onclick = async () => {
    const select = $("#pool-select");
    if (!select.value) { alert("请先选择一个 agent"); return; }
    await api.send("POST", `/api/executor-pool/${select.value}`);
    await renderPool();
  };
}

export const agentSettings = { bind, load, refreshBindings };
