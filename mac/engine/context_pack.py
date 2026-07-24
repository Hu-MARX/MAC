"""Build bounded, role-specific task context from deterministic evidence."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import subprocess


@dataclass(frozen=True)
class ContextPack:
    prompt: str
    meta: dict


def _cap(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    half = max(1, (limit - 25) // 2)
    return (
        text[:half] + "\n...[context truncated]...\n" + text[-half:],
        True,
    )


def _safe_relative(workspace: Path, relative: str) -> Path | None:
    try:
        target = (workspace / relative).resolve()
    except (OSError, RuntimeError):
        return None
    if target != workspace and workspace not in target.parents:
        return None
    return target


def _sensitive_path(relative: str) -> bool:
    name = Path(relative).name.lower()
    return (
        name == ".env" or name.startswith(".env.")
        or name in ("credentials", "credentials.json", "auth.json")
        or name.endswith((".pem", ".p12", ".pfx", ".key"))
    )


_SECRET_LINE = re.compile(
    r"(?i)(api[_-]?key|access[_-]?token|secret|password|authorization)"
    r"(\s*[=:]\s*)(.+)$")


def _redact(text: str) -> str:
    return "\n".join(
        _SECRET_LINE.sub(r"\1\2<redacted>", line)
        for line in text.splitlines())


def _project_rules(workspace: Path, allowed_paths: list[str]) -> str:
    candidates = {workspace / "AGENTS.md"}
    for relative in allowed_paths:
        target = _safe_relative(workspace, relative)
        if target is None:
            continue
        current = target if target.is_dir() else target.parent
        while current == workspace or workspace in current.parents:
            candidates.add(current / "AGENTS.md")
            if current == workspace:
                break
            current = current.parent
    parts = []
    for path in sorted(candidates, key=lambda item: (len(item.parts), str(item))):
        if not path.is_file():
            continue
        try:
            relative = path.relative_to(workspace).as_posix()
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        content, _ = _cap(content, 8_000)
        parts.append(f"### {relative}\n{content.strip()}")
    return "\n\n".join(parts)


def _git(workspace: Path, *args: str) -> str:
    try:
        proc = subprocess.run(
            ["git", "-c", f"safe.directory={workspace}", *args],
            cwd=workspace, capture_output=True, check=False, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if proc.returncode:
        return ""
    return proc.stdout.decode("utf-8", errors="replace")


def _manifest(workspace: Path) -> str:
    text = _git(
        workspace, "ls-files", "--cached", "--others", "--exclude-standard")
    paths = [
        line.replace("\\", "/") for line in text.splitlines()
        if line and not line.startswith("logs/")
    ]
    if not paths:
        try:
            paths = [
                path.relative_to(workspace).as_posix()
                for path in workspace.rglob("*")
                if path.is_file() and ".git" not in path.parts
                and "logs" not in path.parts
            ]
        except OSError:
            paths = []
    shown = sorted(paths)[:200]
    suffix = (
        f"\n... {len(paths) - len(shown)} more paths omitted"
        if len(paths) > len(shown) else "")
    return "\n".join(shown) + suffix


def _untracked_files(workspace: Path) -> str:
    status = _git(
        workspace, "status", "--porcelain=v1", "-z",
        "--untracked-files=all")
    parts = []
    records = status.split("\0")
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if len(record) < 4:
            continue
        code, relative = record[:2], record[3:]
        if code[0] in ("R", "C") and index < len(records):
            index += 1
        if code != "??" or relative.startswith("logs/"):
            continue
        if _sensitive_path(relative):
            parts.append(
                f"### {relative}\n[sensitive file content omitted]")
            continue
        target = _safe_relative(workspace, relative)
        if target is None or not target.is_file():
            continue
        try:
            if target.stat().st_size > 32_000:
                parts.append(f"### {relative}\n[large file omitted]")
                continue
            content = target.read_text(encoding="utf-8", errors="strict")
        except (OSError, UnicodeError):
            parts.append(f"### {relative}\n[binary or unreadable file]")
            continue
        content, _ = _cap(_redact(content), 12_000)
        parts.append(f"### {relative}\n{content}")
    return "\n\n".join(parts)


def _verification_text(verifications: list[dict]) -> str:
    items = []
    for item in verifications[-20:]:
        items.append(_redact(json.dumps({
            "type": item.get("criterion_type", ""),
            "status": item.get("status", ""),
            "exit_code": item.get("exit_code"),
            "output": (item.get("output") or "")[-2_000:],
            "evidence": item.get("evidence") or {},
        }, ensure_ascii=False)))
    return "\n".join(items)


def _executor_results(runs: list[dict]) -> str:
    items = []
    for run in runs:
        if run.get("role") != "executor":
            continue
        items.append(
            f"### {run.get('title') or 'Executor'} [{run.get('status', '')}]\n"
            f"{_redact((run.get('result') or '')[-4_000:])}")
    return "\n\n".join(items[-6:])


def build_context(goal: dict, plan: dict, step: dict, *,
                  runs: list[dict] | None = None,
                  verifications: list[dict] | None = None,
                  max_chars: int | None = None) -> ContextPack:
    """Return the complete prompt and auditable inclusion metadata."""
    role = step.get("role") or "executor"
    limit = max_chars or (
        32_000 if role == "reviewer" else
        12_000 if role == "master" else 48_000)
    workspace = Path(goal["workspace"]).resolve()
    runs = runs or []
    verifications = verifications or []
    scope = {
        "task": goal.get("title", ""),
        "brief": goal.get("brief", ""),
        "plan": plan.get("summary", ""),
        "step": step.get("title", ""),
        "instructions": step.get("description", ""),
        "workspace": str(workspace),
        "mode": goal.get("mode", "cautious"),
        "cost_profile": goal.get("cost_profile", "balanced"),
        "risk": step.get("risk", "safe"),
        "allowed_paths": step.get("allowed_paths") or [],
        "verification_commands": step.get("verification_commands") or [],
        "acceptance_criteria": step.get("acceptance_criteria") or [],
    }
    header = (
        "【MAC 任务上下文】\n"
        + json.dumps(scope, ensure_ascii=False, indent=2)
        + "\n验证命令（严格 argv）："
        + json.dumps(scope["verification_commands"], ensure_ascii=False)
        + "\n\n【不可违反的约束】\n"
        "只处理当前步骤；禁止 push、merge 或覆盖用户已有改动。"
    )
    if role == "reviewer":
        header += (
            "\n你只能审查，不得修改文件。优先依据以下预制证据；"
            "证据不足时才读取额外文件。\n"
            "最终输出一个 JSON 对象：\n"
            '{"verdict": "PASS|FAIL", "blocking_issues": [], '
            '"warnings": [], "evidence_checked": [], '
            '"needs_more_context": false}\n'
            "并单独输出 MAC_REVIEW: PASS 或 MAC_REVIEW: FAIL。"
        )
    else:
        header += (
            "\n先读取指定路径和项目规则，使用精确搜索，避免无目标遍历；"
            "实现最小充分方案，不增加任务未要求的功能或大规模测试矩阵；"
            "给定验收条件和验证命令通过后立即结束，避免重复检查。"
            "\n最终只输出一个简洁 JSON 对象："
            '{"status":"done|blocked","changed_files":[],'
            '"verification_summary":"","remaining_issues":[]}。'
        )

    sections = [("task_scope", header, 10_000)]
    rules = _project_rules(workspace, scope["allowed_paths"])
    if rules:
        sections.append(("project_rules", "【适用项目规则】\n" + rules, 6_000))
    if role == "reviewer":
        diff_stat = _git(workspace, "diff", "--stat", "HEAD", "--")
        diff = _redact(_git(
            workspace, "diff", "--no-ext-diff", "--unified=3", "HEAD", "--")
        )
        sections.extend([
            ("git_diff", "【Git diff】\n" + diff_stat + "\n" + diff, 10_000),
            ("untracked_files",
             "【未跟踪文件】\n" + _untracked_files(workspace), 7_000),
            ("executor_results",
             "【Executor 结果摘要】\n" + _executor_results(runs), 4_000),
            ("verifications",
             "【MAC 验证证据】\n" + _verification_text(verifications), 5_000),
        ])
    else:
        sections.append(("repository_manifest",
                         "【仓库清单】\n" + _manifest(workspace), 6_000))

    included, truncated, hashes, rendered = [], [], {}, []
    remaining = max(0, limit)
    for name, text, section_limit in sections:
        if not text.strip() or remaining <= 0:
            continue
        capped, was_truncated = _cap(text, min(section_limit, remaining))
        if len(capped) > remaining:
            capped = capped[:remaining]
            was_truncated = True
        rendered.append(capped)
        remaining -= len(capped) + (2 if rendered else 0)
        included.append(name)
        if was_truncated:
            truncated.append(name)
        hashes[name] = hashlib.sha256(
            text.encode("utf-8", errors="replace")).hexdigest()
    prompt = "\n\n".join(rendered)
    if len(prompt) > limit:
        prompt = prompt[:limit]
    return ContextPack(prompt=prompt, meta={
        "version": 2,
        "role": role,
        "limit_chars": limit,
        "chars": len(prompt),
        "included": included,
        "truncated": truncated,
        "source_hashes": hashes,
    })
