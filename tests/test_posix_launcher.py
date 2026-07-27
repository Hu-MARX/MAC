from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_posix_mac_launcher_is_relocatable_and_uses_project_venv():
    script = (ROOT / "bin" / "mac").read_text(encoding="utf-8")
    assert "#!/usr/bin/env sh" in script
    assert 'MAC_HOME=$(CDPATH= cd -- "$BIN_DIR/.." && pwd)' in script
    assert 'PYTHON="$MAC_HOME/.venv/bin/python"' in script
    assert 'exec "$PYTHON" -m mac.launcher' in script
    assert "xdg-open" in script
    assert "open" in script


def test_posix_installer_creates_user_path_commands_without_sudo():
    script = (ROOT / "install.sh").read_text(encoding="utf-8")
    assert 'INSTALL_DIR=${MAC_INSTALL_BIN:-"$HOME/.local/bin"}' in script
    assert 'ln -sfn "$MAC_HOME/bin/mac" "$INSTALL_DIR/mac"' in script
    assert 'ln -sfn "$MAC_HOME/bin/macctl" "$INSTALL_DIR/macctl"' in script
    assert "sudo" not in script


def test_readme_documents_posix_mac_command():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "./install.sh" in readme
    assert "\nmac\n" in readme


def test_windows_installer_is_relocatable_and_documented():
    installer = (ROOT / "install.ps1").read_text(encoding="utf-8")
    launcher = (ROOT / "bin" / "mac.bat").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert "$MyInvocation.MyCommand.Path" in installer
    assert "F:\\MAC" not in installer
    assert '"Path", "User"' in installer
    assert "-m mac.launcher" in launcher
    assert "https://github.com/Hu-MARX/MAC.git" in readme
    assert "install.ps1" in readme


def test_cross_platform_launchers_route_update_arguments():
    posix = (ROOT / "bin" / "mac").read_text(encoding="utf-8")
    windows = (ROOT / "bin" / "mac.bat").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert '"$PYTHON" -m mac.cli update "$@"' in posix
    assert 'goto mac_update' in windows
    assert '".venv\\Scripts\\python.exe" -m mac.cli update %*' in windows
    assert "首次启动和配置" in readme
    assert "注册模型配置" in readme
