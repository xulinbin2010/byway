"""Lightweight macOS local Mihomo client toolkit."""

from __future__ import annotations

__version__ = "0.1.0"

DEFAULT_CONFIG_DIR_NAME = ".config/mihomo"
DEFAULT_MIHOMO_BIN_REL = ".local/bin/mihomo"
DEFAULT_MIHOMO_CTL_REL = ".local/bin/mihomoctl"
DEFAULT_MENUBAR_APP_REL = "Applications/MihomoMenuBar.app"

LAUNCHD_CORE_LABEL = "com.user.mihomo"
LAUNCHD_MENUBAR_LABEL = "com.user.mihomo-menubar"

BYPASS_DOMAINS = [
    "localhost",
    "127.0.0.1",
    "::1",
    "*.local",
    "*.lan",
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",
    "captive.apple.com",
]

GROUP_PROXY = "PROXY"
GROUP_FALLBACK = "故障转移"
GROUP_URL_TEST = "自动测速"
GROUP_FINAL = "FINAL"
RESERVED_PROXY_NAMES = {
    "DIRECT",
    "REJECT",
    "REJECT-DROP",
    "PASS",
    "COMPATIBLE",
    GROUP_PROXY,
    GROUP_FALLBACK,
    GROUP_URL_TEST,
    GROUP_FINAL,
}
