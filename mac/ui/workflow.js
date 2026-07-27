const STAGES = [
  { id: "requirements", label: "需求" },
  { id: "planning", label: "规划" },
  { id: "approval", label: "审批" },
  { id: "execution", label: "执行" },
  { id: "verification", label: "验收" },
  { id: "done", label: "完成" },
];

const STATUS_META = {
  draft: ["需求草稿", 0],
  planning: ["正在规划", 1],
  awaiting_plan_approval: ["等待计划审批", 2],
  executing: ["正在执行", 3],
  implemented: ["等待验收", 4],
  verifying: ["正在验收", 4],
  verified: ["验收完成", 4],
  awaiting_acceptance: ["等待最终确认", 4],
  accepted: ["已完成", 5],
  waiting_user: ["等待用户操作", 4],
  blocked: ["任务阻塞", 3],
  paused: ["已暂停", 3],
  failed: ["执行失败", 3],
  cancelled: ["已取消", 5],
  stopped: ["已终止", 5],
  running: ["正在运行", 3],
  done: ["已完成", 5],
};

const STAGE_GUIDANCE = {
  draft: ["完善任务需求", "确认目标、项目目录和执行模式。"],
  planning: ["正在生成计划", "Master 正在分析项目，暂时无需操作。"],
  awaiting_plan_approval: [
    "需要审批计划",
    "检查步骤、风险和验收标准后批准或拒绝。",
  ],
  executing: ["Agent 正在执行", "可以查看实时进度、Run 日志或中断异常任务。"],
  implemented: ["实现已完成", "运行验收，检查自动测试和人工证据。"],
  verifying: ["正在执行验收", "请等待自动验证结束。"],
  verified: ["验收已完成", "正在汇总验收结果。"],
  waiting_user: ["需要您的操作", "完成页面中的人工验收或操作请求。"],
  awaiting_acceptance: [
    "等待最终确认",
    "验收已经通过，请检查结果摘要并最终接受。",
  ],
  accepted: ["任务已经完成", "结果已锁定，重复确认不会再次执行操作。"],
  blocked: ["任务被阻塞", "查看失败信息，补充要求或恢复执行。"],
  paused: ["任务已暂停", "确认环境和配置后可以继续任务。"],
  failed: ["任务执行失败", "查看最近 Run 和错误信息后决定是否重试。"],
  cancelled: ["任务已取消", "该任务不会继续执行。"],
  stopped: ["任务已终止", "该任务不会继续执行。"],
  done: ["任务已经完成", "查看结果摘要和运行记录。"],
};

const STRUCTURED_STATES = new Set([
  "draft", "planning", "awaiting_plan_approval", "executing",
  "implemented", "verifying", "verified", "awaiting_acceptance",
  "accepted", "waiting_user", "blocked", "cancelled",
]);

export function isStructuredStatus(status) {
  return STRUCTURED_STATES.has(status);
}

export function statusLabel(status) {
  return STATUS_META[status]?.[0] || status;
}

export function renderWorkflow(container, status) {
  const activeIndex = STATUS_META[status]?.[1] ?? 0;
  container.innerHTML = STAGES.map((stage, index) => {
    const state = index < activeIndex
      ? "complete"
      : index === activeIndex ? "active" : "pending";
    return `<div class="workflow-stage ${state}">
      <span class="workflow-dot">${index < activeIndex ? "✓" : index + 1}</span>
      <span>${stage.label}</span>
    </div>`;
  }).join("");
  container.setAttribute(
    "aria-label", `任务阶段：${statusLabel(status)}`);
}

export function renderStageFocus(container, status) {
  const [title, detail] = STAGE_GUIDANCE[status] || [
    statusLabel(status),
    "查看任务详情了解当前状态。",
  ];
  container.className = `stage-focus stage-${status}`;
  container.innerHTML = `<strong>${title}</strong><span>${detail}</span>`;
}
