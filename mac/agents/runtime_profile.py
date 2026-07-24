"""Per-run agent homes that expose only MAC's task-scoped MCP gateway."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import time

import yaml

from .. import config
from .adapter import detect_kind


@dataclass(frozen=True)
class RuntimeProfile:
    root: Path
    cwd: Path
    kind: str
    tool_profile: str = ""


def _gateway_stdio() -> dict:
    return {
        "command": os.sys.executable,
        "args": ["-m", "mac.task_gateway"],
    }


def _safe_runtime_root(run_id: str) -> Path:
    root = (config.DATA_DIR / "runtime" / run_id).resolve()
    parent = (config.DATA_DIR / "runtime").resolve()
    if root.parent != parent:
        raise ValueError("invalid runtime profile path")
    return root


def prepare(agent: dict, run: dict | str, workspace: Path,
            env: dict) -> RuntimeProfile | None:
    """Create an isolated home when a supported CLI receives a task MCP token."""
    if not env.get("MAC_RUN_MCP_TOKEN"):
        return None
    kind = detect_kind(agent["cli"])
    if kind not in ("kimi", "hermes", "opencode"):
        return None

    if isinstance(run, str):
        run = {"id": run}
    root = _safe_runtime_root(run["id"])
    root.mkdir(parents=True, exist_ok=False)
    try:
        control = root / "control"
        control.mkdir()
        if kind == "kimi":
            _prepare_kimi(root, workspace, env)
            cwd = control
        elif kind == "hermes":
            _prepare_hermes(root, run, env)
            cwd = workspace
        else:
            _prepare_opencode(root, workspace, env)
            cwd = workspace
        return RuntimeProfile(
            root=root, cwd=cwd, kind=kind,
            tool_profile=str(run.get("tool_profile") or ""))
    except Exception:
        shutil.rmtree(root)
        raise


def _prepare_kimi(root: Path, workspace: Path, env: dict) -> None:
    source = Path(os.environ.get("KIMI_CODE_HOME", Path.home() / ".kimi-code"))
    for name in ("config.toml", "tui.toml"):
        path = source / name
        if path.is_file():
            shutil.copy2(path, root / name)
    credentials = source / "credentials"
    if credentials.is_dir():
        shutil.copytree(
            credentials, root / "credentials",
            ignore=shutil.ignore_patterns("mcp"))
    (root / "mcp.json").write_text(json.dumps({
        "mcpServers": {"mac-task-gateway": _gateway_stdio()},
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    env["KIMI_CODE_HOME"] = str(root)
    env["KIMI_DISABLE_TELEMETRY"] = "1"
    env["MAC_TASK_WORKSPACE"] = str(workspace)


def _prepare_hermes(root: Path, run: dict, env: dict) -> None:
    if os.name == "nt":
        default_home = Path(
            os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")
        ) / "hermes"
    else:
        default_home = Path.home() / ".hermes"
    source = Path(os.environ.get("HERMES_HOME", default_home))
    config_data = {}
    source_config = source / "config.yaml"
    if source_config.is_file():
        loaded = yaml.safe_load(source_config.read_text(
            encoding="utf-8", errors="replace"))
        if isinstance(loaded, dict):
            config_data = loaded
    config_data.pop("mcp_servers", None)
    config_data["max_turns"] = max(1, int(run.get("max_turns") or 10))
    model = config_data.get("model")
    if not isinstance(model, dict):
        model = {}
    model["max_tokens"] = max(
        256, int(run.get("max_output_tokens") or 4096))
    config_data["model"] = model
    memory = config_data.get("memory")
    if not isinstance(memory, dict):
        memory = {}
    memory.update({
        "memory_enabled": False,
        "user_profile_enabled": False,
        "write_approval": False,
    })
    config_data["memory"] = memory
    config_data["mcp_servers"] = {
        "mac-task-gateway": {**_gateway_stdio(), "enabled": True},
    }
    (root / "config.yaml").write_text(
        yaml.safe_dump(config_data, allow_unicode=True, sort_keys=False),
        encoding="utf-8")
    for name in (".env", "auth.json"):
        path = source / name
        if path.is_file():
            shutil.copy2(path, root / name)
    env["HERMES_HOME"] = str(root)


def _read_json_object(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _opencode_mcp_names(workspace: Path) -> set[str]:
    names = set()
    candidates = [
        workspace / "opencode.json",
        workspace / "opencode.jsonc",
    ]
    for candidate in candidates:
        data = _read_json_object(candidate)
        mcp = data.get("mcp")
        if isinstance(mcp, dict):
            names.update(str(name) for name in mcp)
    return names


def _prepare_opencode(root: Path, workspace: Path, env: dict) -> None:
    config_dir = root / "config"
    config_dir.mkdir()
    disabled = {
        name: {"enabled": False}
        for name in sorted(_opencode_mcp_names(workspace))
        if name != "mac-task-gateway"
    }
    disabled["mac-task-gateway"] = {
        "type": "local",
        "command": [os.sys.executable, "-m", "mac.task_gateway"],
        "enabled": True,
    }
    content = {
        "$schema": "https://opencode.ai/config.json",
        "autoupdate": False,
        "mcp": disabled,
    }
    config_path = config_dir / "opencode.json"
    config_path.write_text(
        json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
    env["XDG_CONFIG_HOME"] = str(config_dir)
    env["XDG_DATA_HOME"] = str(root / "data")
    env["XDG_CACHE_HOME"] = str(root / "cache")
    env["OPENCODE_CONFIG"] = str(config_path)
    env["OPENCODE_CONFIG_DIR"] = str(config_dir)
    env["OPENCODE_CONFIG_CONTENT"] = json.dumps(content, separators=(",", ":"))
    env["OPENCODE_DISABLE_AUTOUPDATE"] = "true"
    env["OPENCODE_DISABLE_DEFAULT_PLUGINS"] = "true"


def augment_argv(profile: RuntimeProfile | None, argv: list[str],
                 workspace: Path) -> list[str]:
    if profile and profile.kind == "kimi":
        argv.extend(["--add-dir", str(workspace)])
    elif profile and profile.kind == "hermes":
        if "--ignore-rules" not in argv:
            argv.append("--ignore-rules")
        toolsets = {
            "planner": "todo",
            "executor-write": "terminal,file,code_execution",
            "reviewer-read": "terminal,file",
        }
        selected = toolsets.get(profile.tool_profile)
        if selected and "-t" not in argv:
            argv.extend(["-t", selected])
    return argv


def cleanup(profile: RuntimeProfile | None) -> bool:
    if profile is None or not profile.root.exists():
        return True
    expected_parent = (config.DATA_DIR / "runtime").resolve()
    resolved = profile.root.resolve()
    if resolved.parent != expected_parent:
        raise ValueError("refusing to remove runtime profile outside data/runtime")
    for attempt in range(4):
        try:
            shutil.rmtree(resolved)
            return True
        except PermissionError:
            if attempt == 3:
                return False
            time.sleep(0.15 * (attempt + 1))
    return False
