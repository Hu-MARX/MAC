"""Reliable command-line client for MAC's structured workflow."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def request(base_url: str, method: str, path: str, body=None):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = Request(base_url.rstrip("/") + path, data=data, headers=headers,
                  method=method)
    try:
        with urlopen(req, timeout=300) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"MAC API {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(
            f"无法连接 MAC（{base_url}）。请先运行 mac 或 run.bat。") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="macctl", description="MAC 结构化任务命令行")
    parser.add_argument("--url", default="http://127.0.0.1:8420")
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create", help="创建结构化任务")
    create.add_argument("title")
    create.add_argument("--brief", default="")
    create.add_argument("--project", default="")
    create.add_argument(
        "--mode", choices=("automatic", "cautious", "manual"),
        default="cautious")
    create.add_argument(
        "--cost", choices=("quality", "balanced", "cost"),
        default="balanced")
    create.add_argument(
        "--workspace-mode", choices=("auto", "worktree", "direct"),
        default="auto")

    status = sub.add_parser("status", help="查看任务状态")
    status.add_argument("goal_id")
    budget = sub.add_parser("budget", help="查看任务预算和成本明细")
    budget.add_argument("goal_id")

    plan = sub.add_parser("plan", help="从 JSON 文件提交计划")
    plan.add_argument("goal_id")
    plan.add_argument("file", type=Path)
    revise = sub.add_parser("revise-plan", help="提交可审计的计划修订")
    revise.add_argument("goal_id")
    revise.add_argument("file", type=Path)

    approve = sub.add_parser("approve", help="批准或拒绝审批")
    approve.add_argument("goal_id")
    approve.add_argument("approval_id")
    approve.add_argument("--reject", action="store_true")
    approve.add_argument("--response", default="")

    request_budget = sub.add_parser(
        "request-budget", help="申请一次性增加任务预算")
    request_budget.add_argument("goal_id")
    request_budget.add_argument("--max-runs", type=int)
    request_budget.add_argument("--max-tokens", type=int)
    request_budget.add_argument("--max-minutes", type=int)
    request_budget.add_argument("--max-parallel", type=int)
    request_budget.add_argument("--max-attempts", type=int)
    request_budget.add_argument("--reason", default="")

    for name in ("implemented", "verify", "resume", "accept"):
        command = sub.add_parser(name)
        command.add_argument("goal_id")

    sub.add_parser("agents", help="列出 Agent 及任务 MCP 隔离状态")
    sub.add_parser("models", help="列出可由 Master 选择的模型配置")
    sub.add_parser("doctor", help="检查 MAC、Agent 和 Unreal MCP 状态")
    update = sub.add_parser("update", help="检查并安装 GitHub Release 更新")
    update.add_argument(
        "--check", action="store_true", help="只检查更新，不执行安装")
    test_model = sub.add_parser("test-model", help="最小调用验证模型配置")
    test_model.add_argument("profile_id")
    return parser


def execute(args):
    if args.command == "create":
        return request(args.url, "POST", "/api/v2/goals", {
            "title": args.title, "brief": args.brief,
            "project_path": args.project, "mode": args.mode,
            "cost_profile": args.cost, "workspace_mode": args.workspace_mode,
        })
    if args.command == "status":
        return request(args.url, "GET", f"/api/v2/goals/{args.goal_id}")
    if args.command == "budget":
        detail = request(
            args.url, "GET", f"/api/v2/goals/{args.goal_id}")
        goal = detail["goal"]
        limits = {
            key: goal[key] for key in (
                "max_calls", "max_tokens", "max_minutes",
                "max_parallel", "max_attempts")
            if key in goal
        }
        return {
            "goal_id": goal["id"],
            "limits": limits,
            "usage": detail.get("budget") or {},
        }
    if args.command == "plan":
        plan = json.loads(args.file.read_text(encoding="utf-8"))
        return request(args.url, "POST", f"/api/v2/goals/{args.goal_id}/plan",
                       plan)
    if args.command == "revise-plan":
        plan = json.loads(args.file.read_text(encoding="utf-8"))
        return request(
            args.url, "POST",
            f"/api/v2/goals/{args.goal_id}/plan/revise", plan)
    if args.command == "approve":
        return request(
            args.url, "POST",
            f"/api/v2/goals/{args.goal_id}/approvals/{args.approval_id}",
            {"approved": not args.reject, "response": args.response})
    if args.command == "request-budget":
        values = {
            "max_calls": args.max_runs,
            "max_tokens": args.max_tokens,
            "max_minutes": args.max_minutes,
            "max_parallel": args.max_parallel,
            "max_attempts": args.max_attempts,
        }
        body = {key: value for key, value in values.items()
                if value is not None}
        body["reason"] = args.reason
        return request(
            args.url, "POST",
            f"/api/v2/goals/{args.goal_id}/budget/request", body)
    if args.command in ("implemented", "verify", "resume", "accept"):
        return request(
            args.url, "POST",
            f"/api/v2/goals/{args.goal_id}/{args.command}", {})
    if args.command == "agents":
        return request(args.url, "GET", "/api/agents")
    if args.command == "models":
        return request(args.url, "GET", "/api/model-profiles")
    if args.command == "doctor":
        return request(args.url, "GET", "/api/system/status?live=true")
    if args.command == "update":
        if args.check:
            return request(args.url, "GET", "/api/system/update")
        return request(args.url, "POST", "/api/system/update", {})
    if args.command == "test-model":
        return request(
            args.url, "POST",
            f"/api/model-profiles/{args.profile_id}/test", {})
    raise AssertionError(args.command)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    args = build_parser().parse_args(argv)
    try:
        result = execute(args)
    except (RuntimeError, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
