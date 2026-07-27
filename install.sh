#!/usr/bin/env sh
set -eu

MAC_HOME=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
INSTALL_DIR=${MAC_INSTALL_BIN:-"$HOME/.local/bin"}
PYTHON=${PYTHON:-python3}

if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "Python 3 is required but '$PYTHON' was not found." >&2
    exit 1
fi

if [ ! -x "$MAC_HOME/.venv/bin/python" ]; then
    echo "Creating MAC virtual environment..."
    "$PYTHON" -m venv "$MAC_HOME/.venv"
fi

echo "Installing Python dependencies..."
"$MAC_HOME/.venv/bin/python" -m pip install -r "$MAC_HOME/requirements.txt"

mkdir -p "$INSTALL_DIR"
chmod +x "$MAC_HOME/bin/mac" "$MAC_HOME/bin/macctl"
ln -sfn "$MAC_HOME/bin/mac" "$INSTALL_DIR/mac"
ln -sfn "$MAC_HOME/bin/macctl" "$INSTALL_DIR/macctl"

echo "Installed: $INSTALL_DIR/mac"
case ":$PATH:" in
    *":$INSTALL_DIR:"*) ;;
    *)
        shell_name=$(basename "${SHELL:-sh}")
        case "$shell_name" in
            zsh) profile="$HOME/.zshrc" ;;
            bash) profile="$HOME/.bashrc" ;;
            *) profile="$HOME/.profile" ;;
        esac
        printf '\nAdd this line to %s, then open a new terminal:\n' "$profile"
        printf 'export PATH="%s:$PATH"\n' "$INSTALL_DIR"
        ;;
esac
echo "Run 'mac' to start MAC."
