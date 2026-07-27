import { api } from "../api.js?v=phase25";

const $ = (selector) => document.querySelector(selector);
const escapeHtml = (value) => String(value).replace(
  /[&<>"]/g,
  (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[char]));

let agents = [];
let profiles = [];
let editingId = "";

function agentName(id) {
  return agents.find((agent) => agent.id === id)?.name || id;
}

function resetForm() {
  editingId = "";
  $("#mp-name").value = "";
  $("#mp-provider").value = "";
  $("#mp-model").value = "";
  $("#mp-description").value = "";
  $("#mp-quality").value = "3";
  $("#mp-cost").value = "3";
  $("#mp-enabled").checked = true;
  document.querySelectorAll("[data-mp-role]").forEach((box) => {
    box.checked = box.dataset.mpRole === "executor";
  });
  $("#btn-save-model-profile").textContent = "添加模型配置";
  $("#btn-cancel-model-profile").hidden = true;
}

async function loadSuggestions() {
  const id = $("#mp-agent").value;
  $("#mp-provider-list").innerHTML = "";
  $("#mp-model-list").innerHTML = "";
  if (!id) return;
  try {
    const options = await api.get(`/api/agents/${id}/options`);
    $("#mp-provider-list").innerHTML = (options.providers || [])
      .map((item) => `<option value="${escapeHtml(item.id)}"></option>`).join("");
    $("#mp-model-list").innerHTML = (options.models || [])
      .map((item) => `<option value="${escapeHtml(item.id)}"></option>`).join("");
  } catch {}
}

function editProfile(profile) {
  editingId = profile.id;
  $("#mp-name").value = profile.name;
  $("#mp-agent").value = profile.agent_id;
  $("#mp-provider").value = profile.provider || "";
  $("#mp-model").value = profile.model || "";
  $("#mp-description").value = profile.description || "";
  $("#mp-quality").value = String(profile.quality_rank || 3);
  $("#mp-cost").value = String(profile.cost_rank || 3);
  $("#mp-enabled").checked = profile.enabled !== false;
  document.querySelectorAll("[data-mp-role]").forEach((box) => {
    box.checked = (profile.roles || []).includes(box.dataset.mpRole);
  });
  $("#btn-save-model-profile").textContent = "保存修改";
  $("#btn-cancel-model-profile").hidden = false;
  loadSuggestions();
  $("#model-profile-form").scrollIntoView({ behavior: "smooth", block: "center" });
}

function render() {
  const wrap = $("#model-profile-cards");
  if (!profiles.length) {
    wrap.innerHTML = '<p class="muted">尚未添加模型配置。</p>';
    return;
  }
  wrap.innerHTML = profiles.map((profile) => `
    <article class="model-profile-card ${profile.enabled ? "" : "disabled"}"
             data-profile-id="${escapeHtml(profile.id)}">
      <div class="model-profile-head">
        <strong>${escapeHtml(profile.name)}</strong>
        <span class="kind-badge">${escapeHtml(agentName(profile.agent_id))}</span>
        ${profile.managed ? '<span class="kind-badge">内置</span>' : ""}
        <span class="model-profile-status">${profile.enabled ? "已启用" : "已停用"}</span>
      </div>
      <div class="model-profile-route">
        ${escapeHtml(profile.provider || "CLI 默认供应商")} /
        <b>${escapeHtml(profile.model || "CLI 默认模型")}</b>
      </div>
      <p>${escapeHtml(profile.description || "未填写性能描述")}</p>
      <div class="model-profile-ranks">
        <span>质量 ${profile.quality_rank}/5</span>
        <span>成本 ${profile.cost_rank}/5（越低越便宜）</span>
        <span>角色 ${(profile.roles || []).join("、")}</span>
      </div>
      <div class="model-profile-actions">
        <span data-role="feedback"></span>
        <button data-act="test">测试</button>
        <button data-act="edit">编辑</button>
        ${profile.managed ? "" : '<button data-act="delete" class="danger">删除</button>'}
      </div>
    </article>`).join("");

  wrap.querySelectorAll(".model-profile-card").forEach((card) => {
    const profile = profiles.find((item) => item.id === card.dataset.profileId);
    const feedback = card.querySelector('[data-role="feedback"]');
    card.querySelector('[data-act="edit"]').onclick = () => editProfile(profile);
    card.querySelector('[data-act="test"]').onclick = async () => {
      feedback.textContent = "正在执行最小模型测试…";
      try {
        const result = await api.send(
          "POST", `/api/model-profiles/${profile.id}/test`);
        feedback.textContent = result.ok
          ? `可用 · ${result.latency_s}s · ${result.observed_model}`
          : `不可用：${result.error || result.output || "测试失败"}`;
      } catch (error) {
        feedback.textContent = `测试失败：${error.message}`;
      }
    };
    const deleteButton = card.querySelector('[data-act="delete"]');
    if (deleteButton) {
      deleteButton.onclick = async () => {
        if (!confirm(`删除模型配置“${profile.name}”？`)) return;
        try {
          await api.send("DELETE", `/api/model-profiles/${profile.id}`);
          await load();
        } catch (error) {
          feedback.textContent = `删除失败：${error.message}`;
        }
      };
    }
  });
}

async function load() {
  profiles = await api.get("/api/model-profiles");
  render();
}

function payload() {
  const roles = [...document.querySelectorAll("[data-mp-role]:checked")]
    .map((box) => box.dataset.mpRole);
  const previous = profiles.find((item) => item.id === editingId) || {};
  return {
    name: $("#mp-name").value.trim(),
    agent_id: $("#mp-agent").value,
    provider: $("#mp-provider").value.trim(),
    model: $("#mp-model").value.trim(),
    base_url: previous.base_url || "",
    credential_agent_id: previous.credential_agent_id || $("#mp-agent").value,
    roles,
    capabilities: previous.capabilities || [],
    quality_rank: Number($("#mp-quality").value),
    cost_rank: Number($("#mp-cost").value),
    context_window: previous.context_window || 0,
    enabled: $("#mp-enabled").checked,
    fallback_profile_id: previous.fallback_profile_id || "",
    description: $("#mp-description").value.trim(),
  };
}

function bind() {
  $("#mp-agent").onchange = loadSuggestions;
  $("#btn-cancel-model-profile").onclick = resetForm;
  $("#btn-save-model-profile").onclick = async () => {
    const data = payload();
    const feedback = $("#model-profile-feedback");
    if (!data.name || !data.agent_id || !data.model) {
      feedback.textContent = "请填写名称、运行 Agent 和模型";
      return;
    }
    if (!data.roles.length) {
      feedback.textContent = "请至少选择一个适用角色";
      return;
    }
    try {
      if (editingId) {
        await api.send("PUT", `/api/model-profiles/${editingId}`, data);
      } else {
        await api.send("POST", "/api/model-profiles", data);
      }
      feedback.textContent = editingId ? "模型配置已更新" : "模型配置已添加";
      resetForm();
      await load();
    } catch (error) {
      feedback.textContent = `保存失败：${error.message}`;
    }
  };
}

function setAgents(items) {
  agents = items;
  const select = $("#mp-agent");
  const selected = select.value;
  select.innerHTML = agents.map((agent) =>
    `<option value="${escapeHtml(agent.id)}">${escapeHtml(agent.name)}</option>`)
    .join("");
  if (agents.some((agent) => agent.id === selected)) select.value = selected;
  loadSuggestions();
}

export const modelProfiles = { bind, load, setAgents };
