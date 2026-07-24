"""Persistent MAC-owned artifacts kept outside task workspaces."""
from dataclasses import dataclass
from pathlib import Path

from .. import config


@dataclass(frozen=True)
class RunArtifacts:
    directory: Path
    log: Path
    usage: Path


def paths(goal_id: str, run_id: str) -> RunArtifacts:
    """Return the only supported storage layout for a Run's artifacts."""
    directory = config.DATA_DIR / "runs" / goal_id / run_id
    return RunArtifacts(
        directory=directory,
        log=directory / "run.log",
        usage=directory / "run.usage.json",
    )
