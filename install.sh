#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${BYWAY_REPO:-${MIHOMO_MAC_REPO:-https://github.com/xulinbin2010/mihomo-mac.git}}"
DEFAULT_INSTALL_DIR="$HOME/.local/share/byway"
if [[ ! -d "$DEFAULT_INSTALL_DIR" && -d "$HOME/.local/share/mihomo-mac" ]]; then
    DEFAULT_INSTALL_DIR="$HOME/.local/share/mihomo-mac"
fi
INSTALL_DIR="${BYWAY_HOME:-${MIHOMO_MAC_HOME:-$DEFAULT_INSTALL_DIR}}"
BIN_DIR="${HOME}/.local/bin"
ZSHRC="${HOME}/.zshrc"
NO_ZSHRC=0
RUN_INIT=0
DO_UPGRADE=0

usage() {
    cat <<'EOF'
Usage: install.sh [options]

Install or upgrade Byway on macOS.
Re-running the remote one-liner automatically pulls the latest code and
refreshes Byway.app (zero downtime to running Mihomo core).

Options:
  --dir <path>     Install/clone directory (default: ~/.local/share/byway when run remotely, or current repo)
  --upgrade        Pull latest commits when running inside an existing local clone and refresh menu bar app
  --no-zshrc       Do not modify ~/.zshrc
  --init           Run `byway init` immediately after installation
  -h, --help       Show this help
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dir)
            INSTALL_DIR="$2"
            shift 2
            ;;
        --upgrade)
            DO_UPGRADE=1
            shift
            ;;
        --no-zshrc)
            NO_ZSHRC=1
            shift
            ;;
        --init)
            RUN_INIT=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "Byway is designed for macOS (Darwin)." >&2
    exit 1
fi

# Detect if running from an existing checkout of Byway.
SCRIPT_SOURCE="${BASH_SOURCE[0]:-}"
REPO_DIR=""
IS_UPGRADE=0
if [[ -n "$SCRIPT_SOURCE" && -f "$SCRIPT_SOURCE" ]]; then
    CANDIDATE="$(cd "$(dirname "$SCRIPT_SOURCE")" && pwd)"
    if [[ -f "${CANDIDATE}/bin/byway" && -f "${CANDIDATE}/shell/proxy.zsh" ]]; then
        REPO_DIR="$CANDIDATE"
        if [[ "$DO_UPGRADE" -eq 1 && -d "${REPO_DIR}/.git" ]]; then
            if [[ -n "$(git -C "$REPO_DIR" status --porcelain)" ]]; then
                echo "Refusing --upgrade: ${REPO_DIR} has uncommitted changes." >&2
                exit 1
            fi
            echo "Updating existing checkout at ${REPO_DIR} ..."
            git -C "$REPO_DIR" pull --ff-only
            IS_UPGRADE=1
        fi
    fi
fi

if [[ -z "$REPO_DIR" ]]; then
    REPO_DIR="$INSTALL_DIR"
    if [[ -d "${REPO_DIR}/.git" ]]; then
        if [[ -n "$(git -C "$REPO_DIR" status --porcelain)" ]]; then
            echo "Existing installation at ${REPO_DIR} has uncommitted changes; skipping git pull." >&2
        else
            echo "Updating existing installation at ${REPO_DIR} ..."
            git -C "$REPO_DIR" pull --ff-only
            IS_UPGRADE=1
        fi
    elif [[ -d "$REPO_DIR" && ( -f "${REPO_DIR}/bin/byway" || -f "${REPO_DIR}/bin/mihomoctl" ) ]]; then
        echo "Using existing installation at ${REPO_DIR}"
        IS_UPGRADE=1
    else
        echo "Cloning ${REPO_URL} -> ${REPO_DIR} ..."
        mkdir -p "$(dirname "$REPO_DIR")"
        git clone --depth 1 "$REPO_URL" "$REPO_DIR"
    fi
fi

mkdir -p "$BIN_DIR"
chmod +x "${REPO_DIR}/bin/byway" "${REPO_DIR}/bin/mihomoctl" "${REPO_DIR}/menubar/build_menubar.sh" "${REPO_DIR}/install.sh" "${REPO_DIR}/uninstall.sh"
ln -sf "${REPO_DIR}/bin/byway" "${BIN_DIR}/byway"
ln -sf "${REPO_DIR}/bin/mihomoctl" "${BIN_DIR}/mihomoctl"
echo "Linked CLI: ${BIN_DIR}/byway -> ${REPO_DIR}/bin/byway (compat alias: mihomoctl)"

if [[ "$NO_ZSHRC" -eq 0 ]]; then
    MARKER_START="# >>> byway >>>"
    MARKER_END="# <<< byway <<<"
    LEGACY_MARKER="# >>> mihomo-mac >>>"
    PROXY_ZSH="${REPO_DIR}/shell/proxy.zsh"

    if [[ -f "$ZSHRC" ]]; then
        if grep -Fq "$MARKER_START" "$ZSHRC" || grep -Fq "$LEGACY_MARKER" "$ZSHRC" || grep -Fq "shell/proxy.zsh" "$ZSHRC"; then
            echo "Shell integration already present in ${ZSHRC}; leaving unchanged."
        else
            BACKUP="${ZSHRC}.bak.$(date +%Y%m%d-%H%M%S)"
            cp -p "$ZSHRC" "$BACKUP"
            echo "Backed up ${ZSHRC} -> ${BACKUP}"
            cat >> "$ZSHRC" <<EOF

${MARKER_START}
export PATH="\$HOME/.local/bin:\$PATH"
source "${PROXY_ZSH}"
${MARKER_END}
EOF
            echo "Added shell integration to ${ZSHRC}"
        fi
    else
        cat > "$ZSHRC" <<EOF
${MARKER_START}
export PATH="\$HOME/.local/bin:\$PATH"
source "${PROXY_ZSH}"
${MARKER_END}
EOF
        echo "Created ${ZSHRC} with shell integration"
    fi
fi

# On upgrade, refresh existing menu bar app and restart only menubar (never touches core).
if [[ "$IS_UPGRADE" -eq 1 && ( -d "${HOME}/Applications/Byway.app" || -d "${HOME}/Applications/MihomoMenuBar.app" ) ]]; then
    echo "Refreshing Byway.app (zero downtime to core) ..."
    "${BIN_DIR}/byway" install-menubar --restart || echo "Warning: menu bar refresh failed; retry with \`byway install-menubar --restart\`." >&2
fi

if [[ "$RUN_INIT" -eq 1 ]]; then
    exec "${BIN_DIR}/byway" init
fi

echo ""
if [[ "$IS_UPGRADE" -eq 1 ]]; then
    echo "Upgrade complete!"
    echo "Next step: reload your current terminal with \`source ~/.zshrc\`."
else
    echo "Installation complete!"
    echo "Next steps:"
    echo "  1. Reload your shell:   source ~/.zshrc"
    echo "  2. Run setup wizard:    byway init"
    echo "  3. Enable proxy:        byway on && byway doctor"
fi
