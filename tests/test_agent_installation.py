from pathlib import Path

from mac.agents import installation, registry
from mac.engine import store


def _fake_presets(monkeypatch):
    monkeypatch.setattr(registry, "load_presets", lambda: [
        {"id": "codex", "name": "Codex", "cli": "codex",
         "args": ["exec", "-"], "format": "codex"},
        {"id": "kimi", "name": "Kimi", "cli": "kimi",
         "args": ["-p", "{prompt}"]},
        {"id": "hermes", "name": "Hermes", "cli": "hermes",
         "args": ["-z", "{prompt}"]},
        {"id": "opencode", "name": "OpenCode", "cli": "opencode",
         "args": ["run"], "format": "opencode"},
    ])


def test_scan_uses_path_on_every_platform(monkeypatch, tmp_path):
    _fake_presets(monkeypatch)
    executable = tmp_path / "codex"
    executable.touch()
    executable.chmod(0o755)

    found = installation.scan_installed(
        platform="linux", home=tmp_path, environ={},
        which=lambda command: str(executable) if command == "codex" else None)

    assert [(item.id, item.source) for item in found] == [("codex", "path")]
    assert found[0].executable == str(executable.resolve())


def test_windows_known_locations_cover_desktop_path(monkeypatch, tmp_path):
    _fake_presets(monkeypatch)
    executable = tmp_path / ".kimi-code" / "bin" / "kimi.exe"
    executable.parent.mkdir(parents=True)
    executable.touch()

    found = installation.scan_installed(
        platform="win32", home=tmp_path, environ={}, which=lambda _: None)

    assert [(item.id, item.source) for item in found] == [
        ("kimi", "known_location")]


def test_macos_homebrew_location(monkeypatch, tmp_path):
    _fake_presets(monkeypatch)
    homebrew = tmp_path / "homebrew"
    executable = homebrew / "codex"
    homebrew.mkdir()
    executable.touch()
    executable.chmod(0o755)
    monkeypatch.setattr(
        installation, "_search_roots",
        lambda platform, home, environ: [homebrew])

    found = installation.scan_installed(
        platform="darwin", home=tmp_path, environ={}, which=lambda _: None)

    assert [item.id for item in found] == ["codex"]


def test_registers_only_found_agents_and_assigns_fallback_roles(
        monkeypatch, tmp_path):
    _fake_presets(monkeypatch)
    binaries = {}
    for name in ("codex", "opencode"):
        path = tmp_path / name
        path.touch()
        path.chmod(0o755)
        binaries[name] = str(path)

    result = installation.scan_and_register(
        platform="linux", home=tmp_path, environ={},
        which=lambda command: binaries.get(command))

    assert {agent["id"] for agent in store.list_agents()} == {
        "codex", "opencode"}
    assert result["roles"] == {
        "master": "codex", "executor": "codex", "reviewer": "opencode"}
    assert store.list_executor_pool() == ["codex"]
    assert Path(registry.get_agent("codex")["cli"]).is_absolute()


def test_rescan_preserves_available_existing_role(monkeypatch, tmp_path):
    _fake_presets(monkeypatch)
    executable = tmp_path / "kimi"
    executable.touch()
    executable.chmod(0o755)
    registry.add_agent("custom", "Custom", "custom", [])
    store.set_role("master", "custom")

    installation.scan_and_register(
        platform="linux", home=tmp_path, environ={},
        which=lambda command: str(executable) if command == "kimi" else None)

    # Custom agents are preserved, but an unverified custom role is repaired.
    assert registry.get_agent("custom")
    assert store.get_roles()["master"] == "kimi"
