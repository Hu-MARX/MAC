import { api } from "./api.js?v=phase25";
import { notify } from "./notifications.js?v=phase19";

const $ = (selector) => document.querySelector(selector);
const escapeHtml = (value) => String(value).replace(
  /[&<>"]/g,
  (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[char]),
);

let auditCursor = null;
let auditLoading = false;
let availableUpdate = null;

function renderStatus(status) {
  const app = status.app;
  const unreal = status.unreal;
  const unrealState = unreal.connected === true ? "已连接"
    : unreal.connected === false ? "连接失败"
      : unreal.path_valid ? "已配置，尚未实时探测" : "未正确配置";
  $("#system-summary").innerHTML = `
    <div class="system-card"><strong>MAC</strong>
      <span>版本 ${escapeHtml(app.version)}</span>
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
      <span>${status.audit_summary?.total || 0} 条审计记录</span></div>`;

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
}

function auditRow(entry) {
  const argumentsText = JSON.stringify(entry.arguments || {});
  return `<tr><td>${new Date(entry.created_at * 1000).toLocaleString()}</td>` +
    `<td>${escapeHtml(entry.tool_name)}</td><td>${escapeHtml(entry.access)}</td>` +
    `<td class="audit-${escapeHtml(entry.outcome)}">${escapeHtml(entry.outcome)}</td>` +
    `<td>${escapeHtml(entry.goal_id)}</td>` +
    `<td title="${escapeHtml(argumentsText)}">${escapeHtml(argumentsText.slice(0, 120))}</td>` +
    `<td>${escapeHtml(entry.detail || "")}</td></tr>`;
}

async function loadAudit({ reset = false } = {}) {
  if (auditLoading) return;
  auditLoading = true;
  const button = $("#btn-system-audit-more");
  button.disabled = true;
  button.textContent = "正在加载…";
  try {
    if (reset) auditCursor = null;
    const query = auditCursor ? `?limit=25&cursor=${auditCursor}` : "?limit=25";
    const page = await api.get(`/api/system/audit${query}`);
    const body = $("#system-audit-body");
    if (reset) body.innerHTML = "";
    body.insertAdjacentHTML(
      "beforeend",
      page.items.map(auditRow).join("") ||
        (reset ? '<tr><td colspan="7">暂无审计记录</td></tr>' : ""),
    );
    auditCursor = page.next_cursor;
    button.hidden = !page.has_more;
    button.disabled = false;
    button.textContent = "加载更早记录";
    $("#system-audit-page-status").textContent =
      `已显示 ${body.querySelectorAll("tr").length} 条`;
  } finally {
    auditLoading = false;
  }
}

async function load(live = false) {
  $("#system-loading").textContent = live
    ? "正在连接 Agent 与 Unreal Editor…" : "正在加载…";
  try {
    const status = await api.get(`/api/system/status?live=${live}`);
    renderStatus(status);
    await loadAudit({ reset: true });
    $("#system-loading").textContent =
      `诊断更新时间：${new Date().toLocaleTimeString()}`;
  } catch (error) {
    $("#system-loading").textContent = error.message;
  }
}

async function loadRuntimeLog() {
  const runtime = await api.get("/api/system/runtime?tail=200");
  $("#system-runtime").hidden = false;
  $("#system-runtime-log").textContent = runtime.log ||
    "暂时没有服务日志。通过网页重启后，启动输出会记录在这里。";
}

async function waitForRestart() {
  let observedOffline = false;
  for (let attempt = 0; attempt < 60; attempt += 1) {
    await new Promise((resolve) => setTimeout(resolve, 500));
    try {
      const response = await fetch("/api/meta", { cache: "no-store" });
      if (response.ok && observedOffline) {
        location.reload();
        return;
      }
    } catch {
      observedOffline = true;
    }
  }
  notify("MAC 重启时间超过预期，请运行 restart.bat 并查看服务日志。");
}

async function checkUpdate() {
  const checkButton = $("#btn-system-update-check");
  const applyButton = $("#btn-system-update-apply");
  const status = $("#system-update-status");
  const release = $("#system-update-release");
  checkButton.disabled = true;
  status.textContent = "正在检查 GitHub Releases…";
  try {
    availableUpdate = await api.get("/api/system/update");
    release.hidden = !availableUpdate.release_url;
    release.href = availableUpdate.release_url || "#";
    if (availableUpdate.update_available) {
      status.textContent =
        `发现新版本 ${availableUpdate.latest_version}，当前版本 ${availableUpdate.current_version}。`;
      applyButton.hidden = false;
    } else {
      status.textContent =
        `当前版本 ${availableUpdate.current_version} 已是最新版本。`;
      applyButton.hidden = true;
    }
  } catch (error) {
    status.textContent = `检查更新失败：${error.message}`;
    applyButton.hidden = true;
  } finally {
    checkButton.disabled = false;
  }
}

async function applyUpdate() {
  if (!availableUpdate?.update_available) return;
  if (!confirm(
    `更新到 ${availableUpdate.latest_version}？MAC 会先备份数据，然后自动重启。`,
  )) return;
  const button = $("#btn-system-update-apply");
  button.disabled = true;
  button.textContent = "正在准备更新…";
  try {
    await api.send(
      "POST", "/api/system/update", {}, { silent: true });
    $("#system-update-status").textContent =
      "正在安装更新。页面会在 MAC 重启后自动刷新…";
    waitForRestart();
  } catch (error) {
    button.disabled = false;
    button.textContent = "立即更新并重启";
    notify(`更新失败：${error.message}`);
  }
}

async function restart() {
  if (!confirm("确定重启 MAC？没有活动任务时会自动恢复页面连接。")) return;
  const button = $("#btn-system-restart");
  button.disabled = true;
  button.textContent = "正在重启…";
  try {
    await api.send(
      "POST", "/api/system/restart", { force: false }, { silent: true });
    notify("MAC 正在重启，页面会自动重新连接。", "success");
    waitForRestart();
  } catch (error) {
    if (error.status === 409 &&
        confirm("仍有任务正在执行。强制重启会中断当前 Run，确定继续吗？")) {
      await api.send(
        "POST", "/api/system/restart", { force: true }, { silent: true });
      notify("MAC 正在强制重启，任务将在启动后恢复。", "success");
      waitForRestart();
      return;
    }
    button.disabled = false;
    button.textContent = "重启 MAC";
    if (error.status !== 409) notify(`重启失败：${error.message}`);
  }
}

function bind() {
  $("#btn-system-refresh").onclick = () => load(true);
  $("#btn-system-update-check").onclick = checkUpdate;
  $("#btn-system-update-apply").onclick = applyUpdate;
  $("#btn-system-audit-more").onclick = () => loadAudit();
  $("#btn-system-logs").onclick = () => loadRuntimeLog().catch(() => {});
  $("#btn-system-logs-close").onclick = () => {
    $("#system-runtime").hidden = true;
  };
  $("#btn-system-restart").onclick = restart;
}

export const systemPage = { bind, load };
