# shell/proxy.fish - Byway macOS shell integration for Fish (powered by Mihomo)
# Auto-loaded via ~/.config/fish/conf.d/byway.fish (added by install.sh):
#   source /path/to/byway/shell/proxy.fish

set -g _BYWAY_NO_PROXY "localhost,127.0.0.1,::1,.local,.lan,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,169.254.0.0/16,captive.apple.com"
if set -q BYWAY_CTL; and test -n "$BYWAY_CTL"
    set -g _BYWAY_CTL "$BYWAY_CTL"
else if set -q MIHOMO_CTL; and test -n "$MIHOMO_CTL"
    set -g _BYWAY_CTL "$MIHOMO_CTL"
else if test -x "$HOME/.local/bin/byway"
    set -g _BYWAY_CTL "$HOME/.local/bin/byway"
else
    set -g _BYWAY_CTL "$HOME/.local/bin/mihomoctl"
end

function _byway_clear_env
    set -e http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY no_proxy NO_PROXY
end

function _byway_set_env
    set -l host $argv[1]
    if test -z "$host"
        set host 127.0.0.1
    end
    set -l port $argv[2]
    set -l http_url "http://$host:$port"
    set -l socks_url "socks5h://$host:$port"
    set -gx http_proxy "$http_url"
    set -gx https_proxy "$http_url"
    set -gx all_proxy "$socks_url"
    set -gx HTTP_PROXY "$http_url"
    set -gx HTTPS_PROXY "$http_url"
    set -gx ALL_PROXY "$socks_url"
    set -gx no_proxy "$_BYWAY_NO_PROXY"
    set -gx NO_PROXY "$_BYWAY_NO_PROXY"
end

function _byway_sync_env
    set -l proxy_info (/usr/sbin/scutil --proxy 2>/dev/null)
    if test $status -ne 0; or test (count $proxy_info) -eq 0
        _byway_clear_env
        return 0
    end

    set -l http_en (printf '%s\n' $proxy_info | /usr/bin/awk '/^  HTTPEnable :/{print $3; exit}')
    set -l https_en (printf '%s\n' $proxy_info | /usr/bin/awk '/^  HTTPSEnable :/{print $3; exit}')
    set -l socks_en (printf '%s\n' $proxy_info | /usr/bin/awk '/^  SOCKSEnable :/{print $3; exit}')

    set -l host ""
    set -l port ""
    if test "$http_en" = "1"
        set host (printf '%s\n' $proxy_info | /usr/bin/awk '/^  HTTPProxy :/{print $3; exit}')
        set port (printf '%s\n' $proxy_info | /usr/bin/awk '/^  HTTPPort :/{print $3; exit}')
    else if test "$https_en" = "1"
        set host (printf '%s\n' $proxy_info | /usr/bin/awk '/^  HTTPSProxy :/{print $3; exit}')
        set port (printf '%s\n' $proxy_info | /usr/bin/awk '/^  HTTPSPort :/{print $3; exit}')
    else if test "$socks_en" = "1"
        set host (printf '%s\n' $proxy_info | /usr/bin/awk '/^  SOCKSProxy :/{print $3; exit}')
        set port (printf '%s\n' $proxy_info | /usr/bin/awk '/^  SOCKSPort :/{print $3; exit}')
    else
        _byway_clear_env
        return 0
    end

    if test -n "$host"; and test -n "$port"; and /usr/bin/nc -z -G 1 "$host" "$port" >/dev/null 2>&1
        _byway_set_env "$host" "$port"
    else
        _byway_clear_env
    end
end

function _byway_configured_port
    set -l cfg "$HOME/.config/byway/sources.json"
    if not test -f "$cfg"
        set cfg "$HOME/.config/mihomo/sources.json"
    end
    set -l port ""
    if test -f "$cfg"
        set port (/usr/bin/awk -F'[:, ]+' '/"mixed_port"/{print $3; exit}' "$cfg")
    end
    if test -n "$port"
        echo "$port"
    else
        echo 7890
    end
end

function byway
    set -l cmd status
    set -l rest
    if test (count $argv) -ge 1
        set cmd $argv[1]
        if test (count $argv) -ge 2
            set rest $argv[2..-1]
        end
    end

    switch "$cmd"
        case on
            "$_BYWAY_CTL" proxy on $rest; and _byway_sync_env
        case off
            "$_BYWAY_CTL" proxy off $rest; and _byway_clear_env
        case env
            set -l sub status
            set -l env_rest
            if test (count $rest) -ge 1
                set sub $rest[1]
                if test (count $rest) -ge 2
                    set env_rest $rest[2..-1]
                end
            end
            switch "$sub"
                case on
                    set -l port ""
                    if test (count $env_rest) -ge 1
                        set port $env_rest[1]
                    else
                        set port (_byway_configured_port)
                    end
                    if test -n "$port"; and /usr/bin/nc -z -G 1 127.0.0.1 "$port" >/dev/null 2>&1
                        _byway_set_env 127.0.0.1 "$port"
                        echo "Shell proxy enabled -> 127.0.0.1:$port"
                    else
                        echo "Port 127.0.0.1:$port is not reachable; shell proxy not enabled." >&2
                        return 1
                    end
                case off
                    _byway_clear_env
                    echo "Shell proxy cleared for this terminal."
                case status
                    if test -n "$http_proxy"; or test -n "$https_proxy"; or test -n "$all_proxy"
                        echo "http_proxy=$http_proxy"
                        echo "https_proxy=$https_proxy"
                        echo "all_proxy=$all_proxy"
                        echo "no_proxy=$no_proxy"
                    else
                        echo "Shell proxy: off (direct)"
                    end
                case '*'
                    echo "Usage: byway env [on [port]|off|status]" >&2
                    return 2
            end
        case ui
            "$_BYWAY_CTL" ui $rest
        case rescue
            "$_BYWAY_CTL" rescue $rest
            _byway_clear_env
        case init sync build doctor status usage mode rule sub group delay upgrade install-menubar
            "$_BYWAY_CTL" "$cmd" $rest
        case restart reload start stop logs install
            "$_BYWAY_CTL" service "$cmd" $rest
        case '*'
            "$_BYWAY_CTL" "$cmd" $rest
    end
end

# Backward-compatible shortcut alias.
function vpn
    byway $argv
end

# Sync current shell environment automatically on terminal startup.
_byway_sync_env
