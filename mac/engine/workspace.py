"""Git worktree creation and user-change protection."""
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import subprocess

from .. import config


@dataclass(frozen=True)
class GitBaseline:
    repository: Path
    head: str
    branch: str
    changed_files: tuple[str, ...]
    hashes: dict[str, str | None]


def _git(repository: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", f"safe.directory={repository.as_posix()}", *args],
        cwd=repository, capture_output=True, text=True, encoding="utf-8",
        errors="replace", check=False)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout


def _file_hash(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def capture_git_baseline(repository: Path) -> GitBaseline:
    repository = repository.resolve()
    root = Path(_git(repository, "rev-parse", "--show-toplevel").strip()).resolve()
    head = _git(root, "rev-parse", "HEAD").strip()
    branch = _git(root, "branch", "--show-current").strip()
    raw = _git(root, "status", "--porcelain=v1", "-z")
    changed = []
    entries = raw.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if not entry:
            continue
        path = entry[3:]
        if entry[:2].strip().startswith(("R", "C")) and i < len(entries):
            path = entries[i]
            i += 1
        changed.append(path.replace("\\", "/"))
    hashes = {path: _file_hash(root / path) for path in changed}
    return GitBaseline(root, head, branch, tuple(changed), hashes)


def assert_protected_changes_unchanged(baseline: GitBaseline) -> None:
    changed = []
    for relative, expected in baseline.hashes.items():
        current = _file_hash(baseline.repository / relative)
        if current != expected:
            changed.append(relative)
    if changed:
        raise PermissionError(
            "任务启动前的用户改动发生变化：" + ", ".join(changed))


def create_task_worktree(repository: Path, goal_id: str,
                         slug: str = "task") -> tuple[Path, str, GitBaseline]:
    baseline = capture_git_baseline(repository)
    safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", slug).strip("-")[:40] or "task"
    branch = f"mac/{goal_id}-{safe_slug}"
    worktree = (
        config.DATA_DIR / "worktrees" /
        hashlib.sha256(str(baseline.repository).encode()).hexdigest()[:12] /
        goal_id
    ).resolve()
    if worktree.exists():
        raise FileExistsError(f"任务 worktree 已存在：{worktree}")
    worktree.parent.mkdir(parents=True, exist_ok=True)
    _git(
        baseline.repository, "worktree", "add", "-b", branch,
        str(worktree), baseline.head)
    return worktree, branch, baseline
