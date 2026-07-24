import subprocess

import pytest

from mac.engine.workspace import (
    assert_protected_changes_unchanged,
    capture_git_baseline,
    create_task_worktree,
)


def git(repo, *args):
    result = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True,
        check=False)
    assert result.returncode == 0, result.stderr


def make_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    (repo / "tracked.txt").write_text("base\n", encoding="utf-8")
    git(repo, "add", "tracked.txt")
    git(repo, "commit", "-m", "base")
    return repo


def test_baseline_protects_existing_user_changes(tmp_path):
    repo = make_repo(tmp_path)
    tracked = repo / "tracked.txt"
    tracked.write_text("user change\n", encoding="utf-8")
    baseline = capture_git_baseline(repo)
    assert baseline.changed_files == ("tracked.txt",)
    assert_protected_changes_unchanged(baseline)

    tracked.write_text("agent overwrite\n", encoding="utf-8")
    with pytest.raises(PermissionError, match="tracked.txt"):
        assert_protected_changes_unchanged(baseline)


def test_task_worktree_is_isolated_from_dirty_source(tmp_path):
    repo = make_repo(tmp_path)
    (repo / "tracked.txt").write_text("user change\n", encoding="utf-8")
    worktree, branch, baseline = create_task_worktree(
        repo, "goal_test", "feature")
    assert branch == "mac/goal_test-feature"
    assert (worktree / "tracked.txt").read_text(encoding="utf-8") == "base\n"
    assert (repo / "tracked.txt").read_text(encoding="utf-8") == "user change\n"
    assert_protected_changes_unchanged(baseline)
