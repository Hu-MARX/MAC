import { statusLabel } from "../workflow.js?v=phase19";

const escapeHtml = (value) => String(value).replace(
  /[&<>"]/g,
  (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[char]));

const PAGE_SIZE = 10;
let cachedGoals = [];
let cachedOptions = {};
let page = 1;
let bound = false;

function filteredGoals() {
  const query = document.querySelector("#goal-search").value.trim().toLowerCase();
  const status = document.querySelector("#goal-status-filter").value;
  return cachedGoals.filter((goal) =>
    (!status || goal.status === status) &&
    (!query || `${goal.title} ${goal.brief || ""}`.toLowerCase().includes(query)));
}

function draw() {
  const { currentGoalId, onSelect } = cachedOptions;
  const goals = filteredGoals();
  const pages = Math.max(1, Math.ceil(goals.length / PAGE_SIZE));
  page = Math.min(page, pages);
  const visible = goals.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
  const container = document.querySelector("#goal-list");
  container.innerHTML = "";
  if (!visible.length) {
    container.innerHTML = '<p class="goal-list-empty">没有符合条件的任务</p>';
  }
  for (const goal of visible) {
    const item = document.createElement("div");
    item.className = "goal-item" +
      (goal.id === currentGoalId ? " active" : "");
    item.dataset.goalId = goal.id;
    const time = new Date(goal.created_at * 1000).toLocaleString(
      "zh-CN",
      { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
    item.innerHTML = `<div class="t">${escapeHtml(goal.title)}</div>
      <span class="badge ${escapeHtml(goal.status)}"
        title="${escapeHtml(goal.status)}">${escapeHtml(statusLabel(goal.status))}</span>
      <span class="time">${time}</span>`;
    item.onclick = () => onSelect(goal.id);
    container.appendChild(item);
  }
  document.querySelector("#goal-page-status").textContent =
    `${goals.length} 个任务 · 第 ${page}/${pages} 页`;
  document.querySelector("#goal-page-prev").disabled = page <= 1;
  document.querySelector("#goal-page-next").disabled = page >= pages;
}

function bindControls() {
  if (bound) return;
  bound = true;
  document.querySelector("#goal-search").oninput = () => { page = 1; draw(); };
  document.querySelector("#goal-status-filter").onchange = () => { page = 1; draw(); };
  document.querySelector("#goal-page-prev").onclick = () => { page -= 1; draw(); };
  document.querySelector("#goal-page-next").onclick = () => { page += 1; draw(); };
}

export function renderGoalList(goals, { currentGoalId, onSelect }) {
  cachedGoals = goals;
  cachedOptions = { currentGoalId, onSelect };
  bindControls();
  draw();
}
