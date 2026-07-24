import subprocess
from pathlib import Path

from mac.engine.context_pack import build_context


def git(repository: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=repository, check=True, capture_output=True)


def test_reviewer_context_contains_bounded_evidence_and_project_rules(tmp_path):
    repository = tmp_path / "repository"
    repository.mkdir()
    git(repository, "init", "-b", "main")
    git(repository, "config", "user.name", "MAC Context")
    git(repository, "config", "user.email", "context@example.invalid")
    (repository / "AGENTS.md").write_text(
        "Never change public behavior without a test.\n", encoding="utf-8")
    (repository / "existing.py").write_text(
        "VALUE = 1\n", encoding="utf-8")
    git(repository, "add", "AGENTS.md", "existing.py")
    git(repository, "commit", "-m", "baseline")
    (repository / "existing.py").write_text(
        "VALUE = 2\n", encoding="utf-8")
    (repository / "new_file.py").write_text(
        "def added():\n    return 3\n", encoding="utf-8")
    (repository / ".env").write_text(
        "API_KEY=must-not-enter-context\n", encoding="utf-8")

    goal = {
        "id": "goal_context", "title": "Update behavior",
        "brief": "Change the value and add a tested helper.",
        "workspace": str(repository), "mode": "cautious",
        "cost_profile": "balanced",
    }
    step = {
        "id": "review", "title": "Independent review",
        "description": "Review the implementation.", "role": "reviewer",
        "risk": "safe", "allowed_paths": ["existing.py", "new_file.py"],
        "verification_commands": [["python", "-m", "pytest", "-q"]],
        "acceptance_criteria": [{"type": "git_diff_scope"}],
    }
    plan = {"summary": "Implement and review", "steps": [step]}
    runs = [{
        "role": "executor", "status": "done",
        "result": "Changed the value and added the helper; tests passed.",
    }]
    verifications = [{
        "criterion_type": "command", "status": "passed",
        "output": "2 passed",
    }]

    pack = build_context(
        goal, plan, step, runs=runs, verifications=verifications,
        max_chars=20_000)

    assert len(pack.prompt) <= 20_000
    assert "Never change public behavior without a test." in pack.prompt
    assert "existing.py" in pack.prompt and "VALUE = 2" in pack.prompt
    assert "new_file.py" in pack.prompt and "def added" in pack.prompt
    assert "must-not-enter-context" not in pack.prompt
    assert ".env" in pack.prompt and "sensitive file content omitted" in pack.prompt
    assert "2 passed" in pack.prompt
    assert '"verdict": "PASS|FAIL"' in pack.prompt
    assert "不得修改文件" in pack.prompt
    assert pack.meta["role"] == "reviewer"
    assert "git_diff" in pack.meta["included"]
    assert "untracked_files" in pack.meta["included"]


def test_executor_context_prioritizes_scope_and_verification(tmp_path):
    (tmp_path / "AGENTS.md").write_text(
        "Use UTF-8 source files.\n", encoding="utf-8")
    goal = {
        "id": "goal_executor", "title": "Implement helper",
        "brief": "Add a small helper.", "workspace": str(tmp_path),
        "mode": "automatic", "cost_profile": "cost",
    }
    step = {
        "id": "execute", "title": "Add helper",
        "description": "Create src/helper.py.", "role": "executor",
        "risk": "safe", "allowed_paths": ["src/helper.py"],
        "verification_commands": [["python", "-m", "pytest", "-q"]],
        "acceptance_criteria": [{"type": "file_exists",
                                "path": "src/helper.py"}],
    }

    pack = build_context(
        goal, {"summary": "Add helper", "steps": [step]}, step,
        max_chars=12_000)

    assert len(pack.prompt) <= 12_000
    assert "src/helper.py" in pack.prompt
    assert '["python", "-m", "pytest", "-q"]' in pack.prompt
    assert "Use UTF-8 source files." in pack.prompt
    assert "禁止 push、merge" in pack.prompt
    assert "最小充分" in pack.prompt
    assert '"changed_files"' in pack.prompt
    assert pack.meta["role"] == "executor"
