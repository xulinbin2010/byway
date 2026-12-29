#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${MIHOMO_MAC_REPO:-https://github.com/xulinbin2010/mihomo-mac.git}"
INSTALL_DIR="${MIHOMO_MAC_HOME:-$HOME/.local/share/mihomo-mac}"
BIN_DIR="${HOME}/.local/bin"
ZSHRC="${HOME}/.zshrc"
NO_ZSHRC=0
RUN_INIT=0

usage() {
    cat <<'EOF'
Usage: install.sh [options]

Options:
  --dir <path>     Install/clone directory (default: ~/.local/share/mihomo-mac when run remotely, or current repo)
  --no-zshrc       Do not modify ~/.zshrc
  --init           Run `mihomoctl init` immediately after installation
  -h, --help       Show this help
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dir)
            INSTALL_DIR="$2"
            shift 2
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
    echo "mihomo-mac is designed for macOS (Darwin)." >&2
    exit 1
fi

# Detect if running from an existing checkout of mihomo-mac.
SCRIPT_SOURCE="${BASH_SOURCE[0]:-}"
REPO_DIR=""
if [[ -n "$SCRIPT_SOURCE" && -f "$SCRIPT_SOURCE" ]]; then
    CANDIDATE="$(cd "$(dirname "$SCRIPT_SOURCE")" && pwd)"
    if [[ -f "${CANDIDATE}/bin/mihomoctl" && -f "${CANDIDATE}/shell/proxy.zsh" ]]; then
        REPO_DIR="$CANDIDATE"
    fi
fi

if [[ -z "$REPO_DIR" ]]; then
    REPO_DIR="$INSTALL_DIR"
    if [[ -d "${REPO_DIR}/.git" ]]; then
        echo "Updating existing checkout at ${REPO_DIR} ..."
        git -C "$REPO_DIR" pull --ff-only
    elif [[ -d "$REPO_DIR" && -f "${REPO_DIR}/bin/mihomoctl" ]]; then
        echo "Using existing installation at ${REPO_DIR}"
    else
        echo "Cloning ${REPO_URL} -> ${REPO_DIR} ..."
        mkdir -p "$(dirname "$REPO_DIR")"
        git clone --depth 1 "$REPO_URL" "$REPO_DIR"
    fi
fi

mkdir -p "$BIN_DIR"
chmod +x "${REPO_DIR}/bin/mihomoctl" "${REPO_DIR}/menubar/build_menubar.sh" "${REPO_DIR}/install.sh" "${REPO_DIR}/uninstall.sh"
ln -sf "${REPO_DIR}/bin/mihomoctl" "${BIN_DIR}/mihomoctl"
echo "Linked CLI: ${BIN_DIR}/mihomoctl -> ${REPO_DIR}/bin/mihomoctl"

if [[ "$NO_ZSHRC" -eq 0 ]]; then
    MARKER_START="# >>> mihomo-mac >>>"
    MARKER_END="# <<< mihomo-mac <<<"
    PROXY_ZSH="${REPO_DIR}/shell/proxy.zsh"

    if [[ -f "$ZSHRC" ]]; then
        if grep -Fq "$MARKER_START" "$ZSHRC" || grep -Fq "shell/proxy.zsh" "$ZSHRC"; then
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

if [[ "$RUN_INIT" -eq 1 ]]; then
    exec "${BIN_DIR}/mihomoctl" init
fi

echo ""
echo "Installation complete!"
echo "Next steps:"
echo "  1. Reload your shell:   source ~/.zshrc"
echo "  2. Run setup wizard:    mihomoctl init"
echo "  3. Enable proxy:        vpn on && vpn doctor"
