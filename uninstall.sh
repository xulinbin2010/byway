#!/usr/bin/env bash
set -euo pipefail

PURGE_CONFIG=0
PURGE_CORE=0
KEEP_SHELL=0

usage() {
    cat <<'EOF'
Usage: uninstall.sh [options]

Safely stops LaunchAgents, resets macOS system proxy to DIRECT, removes
LaunchAgent plists, Byway.app (and legacy MihomoMenuBar.app), CLI symlinks,
and removes the Byway shell integration block (zsh, bash, fish).

By default, ~/.config/byway (and legacy ~/.config/mihomo) are preserved.

Options:
  --purge-config   Also delete ~/.config/byway and ~/.config/mihomo
  --purge-core     Also delete ~/.local/bin/mihomo
  --keep-shell     Do not edit shell configuration files (alias: --keep-zshrc)
  --keep-zshrc     Backward-compatible alias for --keep-shell
  -h, --help       Show this help
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --purge-config)
            PURGE_CONFIG=1
            shift
            ;;
        --purge-core)
            PURGE_CORE=1
            shift
            ;;
        --keep-shell|--keep-zshrc)
            KEEP_SHELL=1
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

echo "=== Uninstalling Byway ==="

if [[ -x "$HOME/.local/bin/byway" ]]; then
    "$HOME/.local/bin/byway" rescue || true
elif [[ -x "$HOME/.local/bin/mihomoctl" ]]; then
    "$HOME/.local/bin/mihomoctl" rescue || true
else
    UID_NUM="$(id -u)"
    /bin/launchctl bootout "gui/${UID_NUM}/com.user.mihomo-menubar" >/dev/null 2>&1 || true
    /bin/launchctl bootout "gui/${UID_NUM}/com.user.mihomo" >/dev/null 2>&1 || true
    while IFS= read -r svc; do
        [[ -z "$svc" || "$svc" == An\ asterisk* || "$svc" == \** ]] && continue
        /usr/sbin/networksetup -setwebproxystate "$svc" off >/dev/null 2>&1 || true
        /usr/sbin/networksetup -setsecurewebproxystate "$svc" off >/dev/null 2>&1 || true
        /usr/sbin/networksetup -setsocksfirewallproxystate "$svc" off >/dev/null 2>&1 || true
    done < <(/usr/sbin/networksetup -listallnetworkservices 2>/dev/null || true)
fi

rm -f "$HOME/Library/LaunchAgents/com.user.mihomo.plist" \
      "$HOME/Library/LaunchAgents/com.user.mihomo-menubar.plist"
echo "Removed LaunchAgent plists (if present)"

for app_path in "$HOME/Applications/Byway.app" "$HOME/Applications/MihomoMenuBar.app"; do
    if [[ -d "$app_path" ]]; then
        rm -rf "$app_path"
        echo "Removed $app_path"
    fi
done

for bin_path in "$HOME/.local/bin/byway" "$HOME/.local/bin/mihomoctl"; do
    if [[ -L "$bin_path" || -f "$bin_path" ]]; then
        rm -f "$bin_path"
        echo "Removed $bin_path"
    fi
done

if [[ "$PURGE_CORE" -eq 1 && -f "$HOME/.local/bin/mihomo" ]]; then
    rm -f "$HOME/.local/bin/mihomo"
    echo "Removed $HOME/.local/bin/mihomo"
fi

clean_shell_rc() {
    local rc_file="$1"
    if [[ -f "$rc_file" ]] && grep -qE ">>> (byway|mihomo-mac) >>>|shell/proxy\.(zsh|fish)" "$rc_file"; then
        local backup="${rc_file}.bak.uninstall.$(date +%Y%m%d-%H%M%S)"
        local tmp_file="${rc_file}.tmp.$$"
        cp -p "$rc_file" "$backup"
        /usr/bin/awk '
BEGIN { in_block = 0; n = 0 }
/^# >>> (byway|mihomo-mac) >>>$/ { in_block = 1; next }
/^# <<< (byway|mihomo-mac) <<<$/ { in_block = 0; next }
in_block { next }
index($0, "shell/proxy.zsh") > 0 || index($0, "shell/proxy.fish") > 0 { next }
{ lines[++n] = $0 }
END {
    while (n > 0 && lines[n] ~ /^[[:space:]]*$/) { n-- }
    for (i = 1; i <= n; i++) print lines[i]
}
' "$rc_file" > "$tmp_file"
        cat "$tmp_file" > "$rc_file"
        rm -f "$tmp_file"
        echo "Cleaned ${rc_file} (backup: ${backup})"
    fi
}

if [[ "$KEEP_SHELL" -eq 0 ]]; then
    RC_CANDIDATES=(
        "${ZDOTDIR:-$HOME}/.zshrc"
        "$HOME/.zshrc"
        "$HOME/.bash_profile"
        "$HOME/.bash_login"
        "$HOME/.profile"
        "$HOME/.bashrc"
        "${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish"
        "$HOME/.config/fish/config.fish"
    )
    SEEN_RCS=""
    for rc_file in "${RC_CANDIDATES[@]}"; do
        case "$SEEN_RCS" in
            *"|${rc_file}|"*) continue ;;
        esac
        SEEN_RCS="${SEEN_RCS}|${rc_file}|"
        clean_shell_rc "$rc_file"
    done

    for fish_conf in "${XDG_CONFIG_HOME:-$HOME/.config}/fish/conf.d/byway.fish" "$HOME/.config/fish/conf.d/byway.fish"; do
        if [[ -f "$fish_conf" ]]; then
            rm -f "$fish_conf"
            echo "Removed ${fish_conf}"
        fi
    done
fi

if [[ "$PURGE_CONFIG" -eq 1 ]]; then
    rm -rf "$HOME/.config/byway" "$HOME/.config/mihomo"
    echo "Purged ~/.config/byway and ~/.config/mihomo"
else
    echo "Preserved config directory (pass --purge-config to delete)"
fi

if [[ "$(basename "${SHELL:-zsh}")" == "fish" ]]; then
    echo "Uninstall complete. Open a new terminal or run: set -e http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY no_proxy NO_PROXY"
else
    echo "Uninstall complete. Open a new terminal or run: unset http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY no_proxy NO_PROXY"
fi
