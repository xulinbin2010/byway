# shell/proxy.zsh - Byway macOS shell integration for Zsh & Bash (powered by Mihomo)
# Source from ~/.zshrc or ~/.bash_profile (automatically added by install.sh):
#   source /path/to/byway/shell/proxy.zsh

_BYWAY_NO_PROXY="localhost,127.0.0.1,::1,.local,.lan,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,169.254.0.0/16,captive.apple.com"
if [[ -n "${BYWAY_CTL:-}" ]]; then
    _BYWAY_CTL="$BYWAY_CTL"
elif [[ -n "${MIHOMO_CTL:-}" ]]; then
    _BYWAY_CTL="$MIHOMO_CTL"
elif [[ -x "$HOME/.local/bin/byway" ]]; then
    _BYWAY_CTL="$HOME/.local/bin/byway"
else
    _BYWAY_CTL="$HOME/.local/bin/mihomoctl"
fi

_byway_clear_env() {
    unset http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY no_proxy NO_PROXY
}

_byway_set_env() {
    local host="${1:-127.0.0.1}"
    local port="$2"
    local http_url="http://${host}:${port}"
    local socks_url="socks5h://${host}:${port}"
    export http_proxy="$http_url"
    export https_proxy="$http_url"
    export all_proxy="$socks_url"
    export HTTP_PROXY="$http_url"
    export HTTPS_PROXY="$http_url"
    export ALL_PROXY="$socks_url"
    export no_proxy="$_BYWAY_NO_PROXY"
    export NO_PROXY="$_BYWAY_NO_PROXY"
}

_byway_sync_env() {
    local proxy_info http_en https_en socks_en host port
    proxy_info="$(/usr/sbin/scutil --proxy 2>/dev/null)" || {
        _byway_clear_env
        return 0
    }
    http_en="$(printf '%s\n' "$proxy_info" | /usr/bin/awk '/^  HTTPEnable :/{print $3; exit}')"
    https_en="$(printf '%s\n' "$proxy_info" | /usr/bin/awk '/^  HTTPSEnable :/{print $3; exit}')"
    socks_en="$(printf '%s\n' "$proxy_info" | /usr/bin/awk '/^  SOCKSEnable :/{print $3; exit}')"

    if [[ "$http_en" == "1" ]]; then
        host="$(printf '%s\n' "$proxy_info" | /usr/bin/awk '/^  HTTPProxy :/{print $3; exit}')"
        port="$(printf '%s\n' "$proxy_info" | /usr/bin/awk '/^  HTTPPort :/{print $3; exit}')"
    elif [[ "$https_en" == "1" ]]; then
        host="$(printf '%s\n' "$proxy_info" | /usr/bin/awk '/^  HTTPSProxy :/{print $3; exit}')"
        port="$(printf '%s\n' "$proxy_info" | /usr/bin/awk '/^  HTTPSPort :/{print $3; exit}')"
    elif [[ "$socks_en" == "1" ]]; then
        host="$(printf '%s\n' "$proxy_info" | /usr/bin/awk '/^  SOCKSProxy :/{print $3; exit}')"
        port="$(printf '%s\n' "$proxy_info" | /usr/bin/awk '/^  SOCKSPort :/{print $3; exit}')"
    else
        _byway_clear_env
        return 0
    fi

    if [[ -n "$host" && -n "$port" ]] && /usr/bin/nc -z -G 1 "$host" "$port" >/dev/null 2>&1; then
        _byway_set_env "$host" "$port"
    else
        _byway_clear_env
    fi
}

_byway_configured_port() {
    local cfg="$HOME/.config/byway/sources.json"
    if [[ ! -f "$cfg" ]]; then
        cfg="$HOME/.config/mihomo/sources.json"
    fi
    local port=""
    if [[ -f "$cfg" ]]; then
        port="$(/usr/bin/awk -F'[:, ]+' '/"mixed_port"/{print $3; exit}' "$cfg")"
    fi
    echo "${port:-7890}"
}

byway() {
    local cmd="${1:-status}"
    shift 2>/dev/null || true
    case "$cmd" in
        on)
            "$_BYWAY_CTL" proxy on "$@" && _byway_sync_env
            ;;
        off)
            "$_BYWAY_CTL" proxy off "$@" && _byway_clear_env
            ;;
        env)
            local sub="${1:-status}"
            shift 2>/dev/null || true
            case "$sub" in
                on)
                    local port="${1:-$(_byway_configured_port)}"
                    if /usr/bin/nc -z -G 1 127.0.0.1 "$port" >/dev/null 2>&1; then
                        _byway_set_env "127.0.0.1" "$port"
                        echo "Shell proxy enabled -> 127.0.0.1:${port}"
                    else
                        echo "Port 127.0.0.1:${port} is not reachable; shell proxy not enabled." >&2
                        return 1
                    fi
                    ;;
                off)
                    _byway_clear_env
                    echo "Shell proxy cleared for this terminal."
                    ;;
                status)
                    if [[ -n "${http_proxy:-}" || -n "${https_proxy:-}" || -n "${all_proxy:-}" ]]; then
                        echo "http_proxy=${http_proxy:-}"
                        echo "https_proxy=${https_proxy:-}"
                        echo "all_proxy=${all_proxy:-}"
                        echo "no_proxy=${no_proxy:-}"
                    else
                        echo "Shell proxy: off (direct)"
                    fi
                    ;;
                *)
                    echo "Usage: byway env [on [port]|off|status]" >&2
                    return 2
                    ;;
            esac
            ;;
        ui)
            "$_BYWAY_CTL" ui "$@"
            ;;
        rescue)
            "$_BYWAY_CTL" rescue "$@"
            _byway_clear_env
            ;;
        init|sync|build|doctor|status|usage|mode|rule|sub|group|delay|upgrade|install-menubar)
            "$_BYWAY_CTL" "$cmd" "$@"
            ;;
        restart|reload|start|stop|logs|install)
            "$_BYWAY_CTL" service "$cmd" "$@"
            ;;
        *)
            "$_BYWAY_CTL" "$cmd" "$@"
            ;;
    esac
}

# Backward-compatible shortcut alias.
vpn() {
    byway "$@"
}

# Sync current shell environment automatically on terminal startup.
_byway_sync_env
