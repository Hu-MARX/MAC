"""Cross-platform discovery and registration of supported local Agent CLIs."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import shutil
import sys

from . import registry
from ..engine import store


@dataclass(frozen=True)
class InstalledAgent:
    id: str
    name: str
    executable: str
    source: str


ROLE_PREFERENCES = {
    "master": ("kimi", "codex", "hermes", "opencode"),
    "executor": ("hermes", "codex", "kimi", "opencode"),
    "reviewer": ("opencode", "codex", "kimi", "hermes"),
}


def _command_names(cli: str, platform: str) -> tuple[str, ...]:
    if platform == "win32":
        return (cli, f"{cli}.exe", f"{cli}.cmd", f"{cli}.bat", f"{cli}.ps1")
    return (cli,)


def _search_roots(platform: str, home: Path, environ: dict[str, str]) -> list[Path]:
    roots = [
        home / ".local" / "bin",
        home / "bin",
        home / ".npm-global" / "bin",
        home / ".local" / "share" / "pnpm",
        home / ".bun" / "bin",
    ]
    if platform == "win32":
        local = Path(environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        roaming = Path(environ.get("APPDATA", home / "AppData" / "Roaming"))
        roots += [
            roaming / "npm",
            local / "Programs",
            local / "Microsoft" / "WinGet" / "Links",
            home / ".kimi-code" / "bin",
            local / "hermes" / "node",
            local / "hermes" / "hermes-agent" / "venv" / "Scripts",
        ]
    elif platform == "darwin":
        roots += [
            home / "Library" / "pnpm",
            Path("/opt/homebrew/bin"),
            Path("/usr/local/bin"),
            Path("/usr/bin"),
        ]
    else:
        roots += [
            Path("/home/linuxbrew/.linuxbrew/bin"),
            Path("/usr/local/bin"),
            Path("/usr/bin"),
            Path("/snap/bin"),
        ]
    nvm_root = home / ".nvm" / "versions" / "node"
    if nvm_root.is_dir():
        roots += sorted(nvm_root.glob("*/bin"), reverse=True)
    return roots


def _is_runnable(path: Path, platform: str) -> bool:
    return path.is_file() and (
        platform == "win32" or os.access(path, os.X_OK))


def _find_executable(
        cli: str,
        *,
        platform: str,
        home: Path,
        environ: dict[str, str],
        which=shutil.which,
) -> tuple[str, str] | None:
    resolved = which(cli)
    if resolved:
        return str(Path(resolved).resolve()), "path"

    names = _command_names(cli, platform)
    for root in _search_roots(platform, home, environ):
        for name in names:
            candidate = root / name
            if _is_runnable(candidate, platform):
                return str(candidate.resolve()), "known_location"

    # Some package managers install one directory below Programs.
    if platform == "win32":
        local = Path(environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        programs = local / "Programs"
        if programs.is_dir():
            for name in names:
                matches = sorted(programs.glob(f"*/{name}"))
                runnable = next(
                    (match for match in matches
                     if _is_runnable(match, platform)), None)
                if runnable:
                    return str(runnable.resolve()), "known_location"
    return None


def scan_installed(
        *,
        platform: str | None = None,
        home: Path | None = None,
        environ: dict[str, str] | None = None,
        which=shutil.which,
) -> list[InstalledAgent]:
    """Return supported Agent CLIs installed on this machine.

    The scan is read-only. PATH is preferred; known per-platform install
    locations cover desktop launches whose PATH is often incomplete.
    """
    platform = platform or sys.platform
    home = home or Path.home()
    environ = dict(os.environ if environ is None else environ)
    found = []
    for preset in registry.load_presets():
        match = _find_executable(
            preset["cli"], platform=platform, home=home,
            environ=environ, which=which)
        if match:
            executable, source = match
            found.append(InstalledAgent(
                preset["id"], preset["name"], executable, source))
    return found


def scan_and_register(**scan_options) -> dict:
    """Discover, register and safely repair default role bindings."""
    installed = scan_installed(**scan_options)
    presets = {item["id"]: item for item in registry.load_presets()}
    for item in installed:
        preset = presets[item.id]
        registry.upsert_discovered_preset(preset, item.executable)

    available_ids = {item.id for item in installed}
    # Existing custom Agents remain eligible when their configured executable
    # is still present; discovery never rewrites or deletes their configuration.
    for agent in store.list_agents():
        cli = agent["cli"]
        if Path(cli).is_file() or shutil.which(cli):
            available_ids.add(agent["id"])
    roles = store.get_roles()
    assigned = {}
    for role, preferences in ROLE_PREFERENCES.items():
        current = roles.get(role, "")
        if current in available_ids:
            assigned[role] = current
            continue
        selected = next((agent_id for agent_id in preferences
                         if agent_id in available_ids), "")
        if selected:
            store.set_role(role, selected)
            assigned[role] = selected

    pool = store.list_executor_pool()
    if not any(agent_id in available_ids for agent_id in pool):
        selected = assigned.get("executor", "")
        if selected:
            store.add_to_executor_pool(selected)

    return {
        "platform": sys.platform if scan_options.get("platform") is None
        else scan_options["platform"],
        "agents": [asdict(item) for item in installed],
        "roles": assigned,
    }
