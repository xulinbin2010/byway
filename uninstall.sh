#!/usr/bin/env bash
set -euo pipefail

PURGE_CONFIG=0
PURGE_CORE=0
KEEP_ZSHRC=0

usage() {
    cat <<'EOF'
Usage: uninstall.sh [options]

Safely stops LaunchAgents, resets macOS system proxy to DIRECT, removes
LaunchAgent plists, MihomoMenuBar.app, ~/.local/bin/mihomoctl, and removes
the mihomo-mac block from ~/.zshrc.

By default, ~/.config/mihomo (subscriptions & secret) is preserved.

Options:
  --purge-config   Also delete ~/.config/mihomo (subscriptions, secret, cache, logs)
  --purge-core     Also delete ~/.local/bin/mihomo
  --keep-zshrc     Do not edit ~/.zshrc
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
        --keep-zshrc)
            KEEP_ZSHRC=1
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

echo "=== Uninstalling mihomo-mac ==="

if [[ -x "$HOME/.local/bin/mihomoctl" ]]; then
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

if [[ -d "$HOME/Applications/MihomoMenuBar.app" ]]; then
    rm -rf "$HOME/Applications/MihomoMenuBar.app"
    echo "Removed $HOME/Applications/MihomoMenuBar.app"
fi

if [[ -L "$HOME/.local/bin/mihomoctl" || -f "$HOME/.local/bin/mihomoctl" ]]; then
    rm -f "$HOME/.local/bin/mihomoctl"
    echo "Removed $HOME/.local/bin/mihomoctl"
fi

if [[ "$PURGE_CORE" -eq 1 && -f "$HOME/.local/bin/mihomo" ]]; then
    rm -f "$HOME/.local/bin/mihomo"
    echo "Removed $HOME/.local/bin/mihomo"
fi

ZSHRC="$HOME/.zshrc"
if [[ "$KEEP_ZSHRC" -eq 0 && -f "$ZSHRC" ]]; then
    if grep -qE ">>> mihomo-mac >>>|mihomo-mac/shell/proxy\.zsh" "$ZSHRC"; then
        BACKUP="${ZSHRC}.bak.uninstall.$(date +%Y%m%d-%H%M%S)"
        cp -p "$ZSHRC" "$BACKUP"
        /usr/bin/python3 - "$ZSHRC" <<'PY'
import pathlib, re, sys

path = pathlib.Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
# Remove managed block
text = re.sub(r"\n?# >>> mihomo-mac >>>.*?# <<< mihomo-mac <<<\n?", "\n", text, flags=re.S)
# Remove standalone source lines referencing mihomo-mac/shell/proxy.zsh
lines = [
    ln for ln in text.splitlines()
    if "mihomo-mac/shell/proxy.zsh" not in ln
]
path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
PY
        echo "Cleaned ~/.zshrc (backup: ${BACKUP})"
    fi
fi

if [[ "$PURGE_CONFIG" -eq 1 ]]; then
    rm -rf "$HOME/.config/mihomo"
    echo "Purged $HOME/.config/mihomo"
else
    echo "Preserved $HOME/.config/mihomo (pass --purge-config to delete)"
fi

echo "Uninstall complete. Open a new terminal or run: unset http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY no_proxy NO_PROXY"
