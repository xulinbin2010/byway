#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${BYWAY_REPO:-${MIHOMO_MAC_REPO:-https://github.com/xulinbin2010/byway.git}}"
DEFAULT_INSTALL_DIR="$HOME/.local/share/byway"
if [[ ! -d "$DEFAULT_INSTALL_DIR" && -d "$HOME/.local/share/mihomo-mac" ]]; then
    DEFAULT_INSTALL_DIR="$HOME/.local/share/mihomo-mac"
fi
INSTALL_DIR="${BYWAY_HOME:-${MIHOMO_MAC_HOME:-$DEFAULT_INSTALL_DIR}}"
BIN_DIR="${HOME}/.local/bin"
TARGET_SHELL="${BYWAY_SHELL:-auto}"
NO_SHELL=0
RUN_INIT=0
DO_UPGRADE=0

display_path() {
    case "$1" in
        "$HOME"/*) printf '~/%s' "${1#"$HOME"/}" ;;
        "$HOME") printf '~' ;;
        *) printf '%s' "$1" ;;
    esac
}

usage() {
    cat <<'EOF'
Usage: install.sh [options]

Install or upgrade Byway on macOS.
Re-running the remote one-liner automatically pulls the latest code and
refreshes Byway.app (zero downtime to running Mihomo core).

Options:
  --dir <path>           Install/clone directory (default: ~/.local/share/byway when run remotely, or current repo)
  --upgrade              Pull latest commits when running inside an existing local clone and refresh menu bar app
  --shell <shell>        Shell integration target: auto (default), zsh, bash, or fish
  --no-shell             Do not modify shell configuration files (alias: --no-zshrc)
  --no-zshrc             Backward-compatible alias for --no-shell
  --init                 Run `byway init` immediately after installation
  -h, --help             Show this help
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dir)
            if [[ $# -lt 2 ]]; then
                echo "Missing value for --dir" >&2
                exit 2
            fi
            INSTALL_DIR="$2"
            shift 2
            ;;
        --upgrade)
            DO_UPGRADE=1
            shift
            ;;
        --shell)
            if [[ $# -lt 2 ]]; then
                echo "Missing value for --shell (expected: auto, zsh, bash, fish)" >&2
                exit 2
            fi
            case "$2" in
                auto|zsh|bash|fish)
                    TARGET_SHELL="$2"
                    ;;
                *)
                    echo "Unsupported --shell value: $2 (expected: auto, zsh, bash, fish)" >&2
                    exit 2
                    ;;
            esac
            shift 2
            ;;
        --no-shell|--no-zshrc)
            NO_SHELL=1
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

DETECTED_SHELL="$TARGET_SHELL"
if [[ "$DETECTED_SHELL" == "auto" ]]; then
    DETECTED_SHELL="$(basename "${SHELL:-zsh}")"
fi

MARKER_START="# >>> byway >>>"
MARKER_END="# <<< byway <<<"
LEGACY_MARKER="# >>> mihomo-mac >>>"
PROXY_ZSH="${REPO_DIR}/shell/proxy.zsh"
PROXY_FISH="${REPO_DIR}/shell/proxy.fish"
RELOAD_CMD=""

has_byway_shell_hook() {
    local rc_file="$1"
    [[ -f "$rc_file" ]] && (
        grep -Fq "$MARKER_START" "$rc_file" ||
        grep -Fq "$LEGACY_MARKER" "$rc_file" ||
        grep -Fq "shell/proxy.zsh" "$rc_file" ||
        grep -Fq "shell/proxy.fish" "$rc_file"
    )
}

write_posix_shell_hook() {
    local rc_file="$1"
    local guard_sh="$2"
    local snippet=""
    if [[ "$guard_sh" -eq 1 ]]; then
        snippet="${MARKER_START}
case \":\$PATH:\" in *\":\$HOME/.local/bin:\"*) ;; *) export PATH=\"\$HOME/.local/bin:\$PATH\" ;; esac
if [ -n \"\${BASH_VERSION:-}\" ] || [ -n \"\${ZSH_VERSION:-}\" ]; then
    [ -f \"${PROXY_ZSH}\" ] && . \"${PROXY_ZSH}\"
fi
${MARKER_END}"
    else
        snippet="${MARKER_START}
case \":\$PATH:\" in *\":\$HOME/.local/bin:\"*) ;; *) export PATH=\"\$HOME/.local/bin:\$PATH\" ;; esac
[ -f \"${PROXY_ZSH}\" ] && source \"${PROXY_ZSH}\"
${MARKER_END}"
    fi

    if [[ -f "$rc_file" ]]; then
        local backup="${rc_file}.bak.$(date +%Y%m%d-%H%M%S)"
        cp -p "$rc_file" "$backup"
        echo "Backed up ${rc_file} -> ${backup}"
        printf '\n%s\n' "$snippet" >> "$rc_file"
        echo "Added shell integration to ${rc_file}"
    else
        mkdir -p "$(dirname "$rc_file")"
        printf '%s\n' "$snippet" > "$rc_file"
        echo "Created ${rc_file} with shell integration"
    fi
}

case "$DETECTED_SHELL" in
    zsh)
        ZSHRC="${ZDOTDIR:-$HOME}/.zshrc"
        RELOAD_CMD="source $(display_path "$ZSHRC")"
        if [[ "$NO_SHELL" -eq 0 ]]; then
            if has_byway_shell_hook "$ZSHRC"; then
                echo "Shell integration already present in ${ZSHRC}; leaving unchanged."
            else
                write_posix_shell_hook "$ZSHRC" 0
            fi
        fi
        ;;
    bash)
        BASH_EXISTING=""
        for candidate in "$HOME/.bash_profile" "$HOME/.bash_login" "$HOME/.profile" "$HOME/.bashrc"; do
            if has_byway_shell_hook "$candidate"; then
                BASH_EXISTING="$candidate"
                break
            fi
        done

        if [[ -n "$BASH_EXISTING" ]]; then
            RELOAD_CMD="source $(display_path "$BASH_EXISTING")"
            if [[ "$NO_SHELL" -eq 0 ]]; then
                echo "Shell integration already present in ${BASH_EXISTING}; leaving unchanged."
            fi
        else
            BASH_RC="$HOME/.bash_profile"
            BASH_GUARD_SH=0
            if [[ -f "$HOME/.bash_profile" ]]; then
                BASH_RC="$HOME/.bash_profile"
            elif [[ -f "$HOME/.bash_login" ]]; then
                BASH_RC="$HOME/.bash_login"
            elif [[ -f "$HOME/.profile" ]]; then
                BASH_RC="$HOME/.profile"
                BASH_GUARD_SH=1
            fi
            RELOAD_CMD="source $(display_path "$BASH_RC")"
            if [[ "$NO_SHELL" -eq 0 ]]; then
                write_posix_shell_hook "$BASH_RC" "$BASH_GUARD_SH"
            fi
        fi
        ;;
    fish)
        FISH_BASE="${XDG_CONFIG_HOME:-$HOME/.config}/fish"
        FISH_CONF_DIR="${FISH_BASE}/conf.d"
        FISH_CONF="${FISH_CONF_DIR}/byway.fish"
        FISH_CONFIG="${FISH_BASE}/config.fish"
        if has_byway_shell_hook "$FISH_CONFIG"; then
            RELOAD_CMD="source $(display_path "$FISH_CONFIG")"
            if [[ "$NO_SHELL" -eq 0 ]]; then
                echo "Shell integration already present in ${FISH_CONFIG}; leaving unchanged."
            fi
        else
            RELOAD_CMD="source $(display_path "$FISH_CONF")"
            if [[ "$NO_SHELL" -eq 0 ]]; then
                FISH_CONTENT="${MARKER_START}
if type -q fish_add_path
    fish_add_path -g \"\$HOME/.local/bin\"
else if not contains \"\$HOME/.local/bin\" \$PATH
    set -gx PATH \"\$HOME/.local/bin\" \$PATH
end
if test -f \"${PROXY_FISH}\"
    source \"${PROXY_FISH}\"
end
${MARKER_END}"
                if [[ -f "$FISH_CONF" ]] && [[ "$(cat "$FISH_CONF")" == "$FISH_CONTENT" ]]; then
                    echo "Shell integration already present in ${FISH_CONF}; leaving unchanged."
                else
                    mkdir -p "$FISH_CONF_DIR"
                    printf '%s\n' "$FISH_CONTENT" > "$FISH_CONF"
                    echo "Wrote Fish shell integration to ${FISH_CONF}"
                fi
            fi
        fi
        ;;
    *)
        if [[ "$NO_SHELL" -eq 0 ]]; then
            echo "Detected shell '${DETECTED_SHELL}'; automatic shell integration supports zsh, bash, and fish."
            echo "Byway core, menu bar, and CLI work in any shell — add ~/.local/bin to your PATH to run \`byway\` directly."
            echo "To configure zsh, bash, or fish explicitly, re-run with: install.sh --shell zsh|bash|fish"
        fi
        ;;
esac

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
    if [[ -n "$RELOAD_CMD" ]]; then
        echo "Next step: reload your current terminal with \`${RELOAD_CMD}\`."
    else
        echo "Next step: open a new terminal (ensure ~/.local/bin is in your PATH)."
    fi
else
    echo "Installation complete!"
    echo "Next steps:"
    if [[ -n "$RELOAD_CMD" ]]; then
        echo "  1. Reload your shell:   ${RELOAD_CMD}"
    else
        echo "  1. Add ~/.local/bin to your PATH and open a new terminal"
    fi
    echo "  2. Run setup wizard:    byway init"
    echo "  3. Enable proxy:        byway on && byway doctor"
fi
