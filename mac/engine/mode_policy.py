"""Approval decisions for automatic, cautious, and manual task modes."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ApprovalDecision:
    required: bool
    reason: str
    suggested_scope: str = "step"


def evaluate(mode: str, action: str, risk: str = "safe",
             planned: bool = True) -> ApprovalDecision:
    if mode not in ("automatic", "cautious", "manual"):
        raise ValueError(f"unknown task mode: {mode}")
    if risk in ("destructive", "external"):
        return ApprovalDecision(True, "破坏性或外部操作必须逐次审批", "once")
    if action == "initial_plan":
        return ApprovalDecision(True, "初始计划始终需要用户审批", "task")
    if risk == "important":
        return ApprovalDecision(True, "重要操作需要明确授权", "step")
    if action == "mechanical_verification":
        return ApprovalDecision(False, "已批准计划内的机械验证可自动执行")
    if mode == "manual":
        return ApprovalDecision(True, "手动模式逐步骤审批", "step")
    if not planned:
        if mode == "automatic" and risk == "safe":
            return ApprovalDecision(False, "自动模式允许新增低风险步骤并记录")
        return ApprovalDecision(True, "计划外步骤需要重新审批", "step")
    if action == "reviewer_rework":
        if mode == "automatic":
            return ApprovalDecision(False, "自动模式可执行计划内审查返工")
        return ApprovalDecision(True, "审查返工需展示或审批", "step")
    return ApprovalDecision(False, "计划内安全操作可自动执行")
