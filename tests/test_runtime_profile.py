import hashlib
import json
from pathlib import Path

import yaml

from mac import config
from mac.agents import runtime_profile


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def base_env():
    return {"MAC_RUN_MCP_TOKEN": "secret", "MAC_API_URL": "http://localhost"}


def test_kimi_profile_isolated_and_source_unchanged(tmp_path, monkeypatch):
    data = tmp_path / "data"
    source = tmp_path / "personal-kimi"
    source.mkdir()
    (source / "config.toml").write_text(
        'default_model = "test"\n', encoding="utf-8")
    (source / "mcp.json").write_text(
        '{"mcpServers":{"personal":{}}}', encoding="utf-8")
    before = digest(source / "mcp.json")
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setenv("KIMI_CODE_HOME", str(source))
    env = base_env()

    profile = runtime_profile.prepare(
        {"cli": "kimi"}, "run_kimi", tmp_path / "project", env)

    isolated = json.loads((profile.root / "mcp.json").read_text(
        encoding="utf-8"))
    assert set(isolated["mcpServers"]) == {"mac-task-gateway"}
    assert env["KIMI_CODE_HOME"] == str(profile.root)
    assert digest(source / "mcp.json") == before
    runtime_profile.cleanup(profile)
    assert not profile.root.exists()


def test_hermes_profile_removes_personal_mcp(tmp_path, monkeypatch):
    data = tmp_path / "data"
    source = tmp_path / "personal-hermes"
    source.mkdir()
    (source / "config.yaml").write_text(yaml.safe_dump({
        "model": {"provider": "test"},
        "mcp_servers": {"personal": {"command": "unsafe"}},
    }), encoding="utf-8")
    before = digest(source / "config.yaml")
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setenv("HERMES_HOME", str(source))
    env = base_env()

    profile = runtime_profile.prepare(
        {"cli": "hermes"}, "run_hermes", tmp_path, env)

    isolated = yaml.safe_load((profile.root / "config.yaml").read_text(
        encoding="utf-8"))
    assert set(isolated["mcp_servers"]) == {"mac-task-gateway"}
    assert isolated["model"]["provider"] == "test"
    assert digest(source / "config.yaml") == before


def test_hermes_profile_applies_recorded_run_limits(tmp_path, monkeypatch):
    data = tmp_path / "data"
    source = tmp_path / "personal-hermes"
    source.mkdir()
    (source / "config.yaml").write_text(yaml.safe_dump({
        "max_turns": 60,
        "memory": {
            "memory_enabled": True,
            "user_profile_enabled": True,
        },
    }), encoding="utf-8")
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setenv("HERMES_HOME", str(source))
    env = base_env()

    profile = runtime_profile.prepare(
        {"cli": "hermes"},
        {"id": "run_limited", "max_turns": 10,
         "max_output_tokens": 2048,
         "tool_profile": "reviewer-read"},
        tmp_path, env)

    isolated = yaml.safe_load((profile.root / "config.yaml").read_text(
        encoding="utf-8"))
    assert isolated["max_turns"] == 10
    assert isolated["model"]["max_tokens"] == 2048
    assert isolated["memory"]["memory_enabled"] is False
    assert isolated["memory"]["user_profile_enabled"] is False
    argv = runtime_profile.augment_argv(
        profile, ["hermes", "-z", "review"], tmp_path)
    assert "--ignore-rules" in argv
    assert argv[-2:] == ["-t", "terminal,file"]


def test_opencode_disables_project_mcp_and_injects_gateway(
        tmp_path, monkeypatch):
    data = tmp_path / "data"
    project = tmp_path / "project"
    project.mkdir()
    (project / "opencode.json").write_text(json.dumps({
        "mcp": {"personal-project": {"type": "remote", "url": "https://x"}},
    }), encoding="utf-8")
    before = digest(project / "opencode.json")
    monkeypatch.setattr(config, "DATA_DIR", data)
    env = base_env()

    profile = runtime_profile.prepare(
        {"cli": "opencode"}, "run_opencode", project, env)

    isolated = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    assert isolated["mcp"]["personal-project"] == {"enabled": False}
    assert isolated["mcp"]["mac-task-gateway"]["enabled"] is True
    assert digest(project / "opencode.json") == before


def test_cleanup_rejects_outside_runtime_root(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    outside = tmp_path / "outside"
    outside.mkdir()
    profile = runtime_profile.RuntimeProfile(outside, outside, "kimi")

    try:
        runtime_profile.cleanup(profile)
    except ValueError as exc:
        assert "outside data/runtime" in str(exc)
    else:
        raise AssertionError("cleanup should reject an unsafe path")
    assert outside.exists()
