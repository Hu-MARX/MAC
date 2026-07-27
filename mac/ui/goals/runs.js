import { api } from "../api.js?v=phase25";

const LIVE_LOG_CAP = 30000;
const liveLogs = {};
const escapeHtml = (value) => String(value).replace(
  /[&<>"]/g,
  (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[char]));

function formatDuration(seconds) {
  if (seconds < 60) return `${seconds}s`;
  return `${Math.floor(seconds / 60)}m${String(seconds % 60).padStart(2, "0")}s`;
}

export function formatTokens(detail) {
  const tokens = detail.tokens;
  if (!tokens || !tokens.total) return "";
  const estimated = tokens.estimated ? "（含估算）" : "";
  const cost = tokens.cost ? `，成本约 $${tokens.cost.toFixed(4)}` : "";
  return `Token 消耗：总计 ${tokens.total.toLocaleString()}（输入 ` +
    `${tokens.input.toLocaleString()} / 输出 ${tokens.output.toLocaleString()}）` +
    `${estimated}${cost}`;
}

function renderRuns(runs) {
  const container = document.querySelector("#gd-runs");
  container.innerHTML = "";
  for (const run of runs) {
    const card = document.createElement("div");
    card.className = "run-card";
    const tokens = run.tokens_total
      ? `${run.tokens_total.toLocaleString()} tok${run.tokens_estimated ? "~" : ""}`
      : "";
    const deployment = [run.provider, run.model].filter(Boolean).join(" / ");
    const metrics = [
      run.api_calls ? `${run.api_calls} API` : "",
      run.context_chars ? `${run.context_chars.toLocaleString()} ctx` : "",
      run.max_turns ? `≤${run.max_turns} turns` : "",
      run.max_output_tokens
        ? `≤${run.max_output_tokens.toLocaleString()} out/turn` : "",
      run.token_budget ? `${run.token_budget.toLocaleString()} soft tok` : "",
      run.tokens_input ? `${run.tokens_input.toLocaleString()} in` : "",
      run.tokens_output ? `${run.tokens_output.toLocaleString()} out` : "",
      run.tokens_cache_read
        ? `${run.tokens_cache_read.toLocaleString()} cache` : "",
      run.tool_profile || "",
      run.budget_outcome || "",
    ].filter(Boolean);
    card.innerHTML = `<div class="head">
      <span class="role">${escapeHtml(run.role)}</span>
      <span>${escapeHtml(run.title)}</span>
      ${deployment ? `<span class="tk">${escapeHtml(deployment)}</span>` : ""}
      <span class="badge ${escapeHtml(run.status)}">${escapeHtml(run.status)}</span>
      <span class="tk">${tokens}</span></div>
      <div class="run-metrics">${metrics.map((item) =>
        `<span>${escapeHtml(item)}</span>`).join("")}</div>
      <div class="log">加载中…</div>`;
    const header = card.querySelector(".head");
    const log = card.querySelector(".log");
    header.onclick = async () => {
      card.classList.toggle("open");
      if (card.classList.contains("open")) {
        const data = await api.get(`/api/runs/${run.id}/log?tail=120`);
        log.textContent = data.log || "（无输出）";
      }
    };
    container.appendChild(card);
  }
}

function renderTimeline(decisions) {
  const timeline = document.querySelector("#gd-timeline");
  timeline.innerHTML = "";
  for (const decision of decisions) {
    const item = document.createElement("div");
    item.className = "tl-item " + decision.kind;
    let text = decision.content;
    if (decision.kind === "action") {
      try { text = JSON.stringify(JSON.parse(decision.content)); } catch {}
    }
    item.innerHTML = `<span class="k">t${decision.tick} ` +
      `${escapeHtml(decision.kind)}</span>${escapeHtml(text).slice(0, 500)}`;
    timeline.appendChild(item);
  }
  timeline.scrollTop = timeline.scrollHeight;
}

function updateLiveMeta(event) {
  const meta = document.querySelector(`#live-meta-${event.run_id}`);
  if (!meta) return;
  const waiting = event.since_output >= event.elapsed - 1;
  meta.textContent = waiting
    ? `⏱ 已运行 ${formatDuration(event.elapsed)} · 等待 agent 首次输出…`
    : `⏱ 已运行 ${formatDuration(event.elapsed)} · 最后输出 ` +
      `${formatDuration(event.since_output)}前`;
  meta.className = "meta" + (event.status === "stalled" ? " stalled" : "");
}

function appendLiveLog(runId, chunk) {
  const log = document.querySelector(`#live-log-${runId}`);
  if (!log) return;
  liveLogs[runId] = ((liveLogs[runId] || "") + chunk).slice(-LIVE_LOG_CAP);
  log.textContent = liveLogs[runId];
  log.scrollTop = log.scrollHeight;
}

function renderLivePanel(detail) {
  document.querySelector("#live-tokens").textContent = formatTokens(detail);
  const container = document.querySelector("#live-runs");
  container.innerHTML = "";
  const active = detail.runs.filter(
    (run) => ["running", "stalled", "queued"].includes(run.status));
  if (!active.length) {
    container.innerHTML =
      '<div class="live-empty">当前没有正在执行的任务</div>';
    return;
  }
  for (const run of active) {
    const item = document.createElement("div");
    item.className = "live-run";
    item.innerHTML = `<div class="head">
        <span class="role">${escapeHtml(run.role)}</span>
        <span class="title">${escapeHtml(run.title)}</span>
        <span class="badge ${escapeHtml(run.status)}">${escapeHtml(run.status)}</span>
        <button class="warn" data-stop="${escapeHtml(run.id)}">中断</button></div>
      <div class="meta" id="live-meta-${escapeHtml(run.id)}">等待运行信息…</div>
      <div class="log" id="live-log-${escapeHtml(run.id)}"></div>`;
    container.appendChild(item);
    api.get(`/api/runs/${run.id}/log?tail=60`).then((data) => {
      liveLogs[run.id] = data.log || "";
      const log = document.querySelector(`#live-log-${run.id}`);
      if (log) {
        log.textContent = liveLogs[run.id] ||
          "（暂无输出——agent 正在思考中，可观察上方计时）";
        log.scrollTop = log.scrollHeight;
      }
    }).catch(() => {});
    if (run.started_at) {
      const now = Date.now() / 1000;
      updateLiveMeta({
        run_id: run.id,
        status: run.status,
        elapsed: Math.round(now - run.started_at),
        since_output: Math.round(
          now - (run.last_output_at || run.started_at)),
      });
    }
  }
  container.querySelectorAll("[data-stop]").forEach((button) => {
    button.onclick = () =>
      api.send("POST", `/api/runs/${button.dataset.stop}/stop`);
  });
}

function clearLogs() {
  for (const key of Object.keys(liveLogs)) delete liveLogs[key];
}

export const runViews = {
  appendLiveLog,
  clearLogs,
  renderLivePanel,
  renderRuns,
  renderTimeline,
  updateLiveMeta,
};
