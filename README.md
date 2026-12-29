# mihomo-mac

English | [简体中文](README_CN.md)

[![CI](https://github.com/xulinbin2010/mihomo-mac/actions/workflows/ci.yml/badge.svg)](https://github.com/xulinbin2010/mihomo-mac/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A **zero-Electron, developer-first local [Mihomo](https://github.com/MetaCubeX/mihomo) client toolkit for macOS**.

Instead of bundling a 200 MB Electron/WebView shell, `mihomo-mac` pairs the official Mihomo binary with:
- A tiny native **AppKit Swift menu bar app** (`~500 KB`, `LSUIElement`, `arm64` + `x86_64` Universal ready)
- A zero-dependency **Python 3 CLI** (`mihomoctl`) with an interactive `init` wizard
- Instant **`zsh` terminal integration** (`vpn` command + automatic `http_proxy` / `all_proxy` env sync)
- An offline **[MetaCubeXD](https://github.com/MetaCubeX/metacubexd)** web dashboard served on demand by Mihomo itself (0 MB RAM when closed)

---

## Why `mihomo-mac`?

| Capability | Design |
|---|---|
| **Zero-dependency YAML 1.2 merger** | Combines multiple Clash/Mihomo subscriptions (`json.loads` → optional `PyYAML` → macOS built-in `/usr/bin/ruby` `YAML.safe_load` with anchors/aliases). Automatically supplies safe fallback `rules`/`dns` if a primary subscription omits them. |
| **Anti-risk-control defaults** | Keeps `PROXY` pinned to your primary node (`profile.store-selected: true`) instead of bouncing egress IPs across regions; `故障转移` (`fallback`) and `自动测速` (`url-test`) are opt-in with `lazy: true`. |
| **Safety circuit breakers** | `service start` checks port conflicts; `proxy on` verifies both `mixed-port` and Controller `/version` (`200`) and refuses to overwrite another client's system proxy unless `--force` is passed; `service stop` clears our system proxy before stopping core. |
| **3-second emergency `rescue`** | `mihomoctl rescue` (or `vpn rescue`) unloads `com.user.mihomo*` LaunchAgents and clears system proxies across all macOS network services immediately. |
| **Security-first dashboard UX** | Random 32-byte Controller secret (`0600`), localhost-only binding + strict CORS. `vpn ui` and the menu bar open a clean `http://127.0.0.1:9090/ui` URL (never leaking the secret into browser history) while copying the secret to your clipboard for one-time `Cmd+V` setup. |
| **Fast terminal env sync** | `shell/proxy.zsh` reads `scutil --proxy` and probes the local port with `nc` in milliseconds—no Python startup penalty on every new terminal tab. |

---

## Quick Start

### 1. Install

```bash
curl -fsSL https://raw.githubusercontent.com/xulinbin2010/mihomo-mac/main/install.sh | bash
```

Or clone manually:

```bash
git clone https://github.com/xulinbin2010/mihomo-mac.git
cd mihomo-mac
./install.sh
```

### 2. Run the Interactive Setup Wizard

Reload your shell and run `mihomoctl init`:

```bash
source ~/.zshrc
mihomoctl init
```

The wizard will:
1. Create `~/.config/mihomo/sources.json` (`0600`) with your Clash/Mihomo YAML subscription URL(s)
2. Download and SHA256-verify the official `mihomo` binary into `~/.local/bin/mihomo`
3. Download the offline MetaCubeXD dashboard into `~/.config/mihomo/ui/`
4. Sync subscriptions, merge & validate `config.yaml` via `mihomo -t`
5. Compile `~/Applications/MihomoMenuBar.app` (native Swift)
6. Optionally install and start user-level `launchd` LaunchAgents (`com.user.mihomo` & `com.user.mihomo-menubar`)

### 3. Enable System Proxy & Verify

> If you are migrating from another proxy client (e.g., Clash Verge), turn off its **System Proxy** toggle first so the conflict circuit breaker lets `mihomo-mac` take over cleanly.

```bash
vpn on
vpn doctor
```

Open the offline MetaCubeXD dashboard (clean URL, secret auto-copied to clipboard):

```bash
vpn ui
```

---

## Daily Commands

| Command | Description |
|---|---|
| `vpn on` / `vpn off` | Toggle macOS system proxy (active physical interfaces only) and sync current terminal env |
| `vpn status` | Show core status, ports, LaunchAgents, system proxy ownership, active node, and subscription usage |
| `vpn usage` | Show subscription monthly traffic quota/usage (pass `--refresh` to fetch live headers) |
| `vpn doctor` | End-to-end check: binary, `0600` permissions, Controller API, offline UI, rule-providers, live probes |
| `vpn ui` | Open `http://127.0.0.1:9090/ui` and copy Controller secret to clipboard |
| `vpn env off` / `vpn env on` | Override proxy environment variables for the current terminal session only |
| `vpn sync` / `vpn build` / `vpn reload` | Pull latest subscriptions, validate via `mihomo -t`, and hot-reload without dropping connections |
| `vpn group list` | List proxy groups and active selections |
| `vpn group select PROXY <node>` | Switch active node via Controller API |
| `vpn delay PROXY` | Test latency across nodes in `PROXY` |
| `vpn rescue` | Emergency reset: unload LaunchAgents and clear system proxies on all interfaces |

---

## Multi-Subscription Config (`~/.config/mihomo/sources.json`)

See [`examples/sources.example.json`](examples/sources.example.json):

```json
{
  "mixed_port": 7890,
  "controller": "127.0.0.1:9090",
  "log_level": "warning",
  "subscriptions": [
    {
      "id": "primary",
      "url": "https://<host>/<token>/config.yaml",
      "primary": true,
      "name_override": "Tokyo-2"
    },
    {
      "id": "backup",
      "url": "https://<host>/<token>/config.yaml",
      "primary": false,
      "name_override": "US-Ohio"
    }
  ],
  "proxy_providers": {}
}
```

- Exactly one subscription must have `"primary": true`. Its `rules`, `rule-providers`, `dns`, `sniffer`, and custom `proxy-groups` form the baseline (if `rules` or `dns` are missing, built-in safe defaults are applied automatically).
- `name_override` is optional: for a single-node subscription it renames the node directly; for multi-node subscriptions it prefixes each node (`<override>-<name>`) and remaps any primary group references automatically.
- Supports both **JSON-formatted YAML** and **standard YAML 1.2** (comments, anchors `&`, aliases `*`, merge keys `<<:`). Raw Base64/URI share links (`vless://`, `ss://`) are intentionally out of scope.

---

## Architecture

```text
mihomo-mac/
├── bin/mihomoctl               # Executable entry point (symlinked to ~/.local/bin/mihomoctl)
├── mihomo_mac/
│   ├── builder.py              # Zero-dep YAML 1.2 parser, multi-sub merger, atomic mihomo -t writer
│   └── cli.py                  # Core/UI installer, init wizard, proxy/service/doctor/rescue CLI
├── menubar/
│   ├── MihomoMenuBar.swift     # Native AppKit NSStatusItem menu bar app
│   └── build_menubar.sh        # Compiles native or Universal (arm64 + x86_64) .app bundle
├── shell/proxy.zsh             # Fast zsh startup env sync & `vpn` helper
├── launchd/                    # User LaunchAgent templates (ThrottleInterval: 5)
├── install.sh / uninstall.sh   # One-line installer & clean uninstaller
└── tests/test_mihomo_mac.py    # Isolated unit test suite
```

All runtime state lives outside the repo in `~/.config/mihomo/` (`0700`):
- `sources.json`, `secret`, `config.yaml`, `sources/*.yaml`, `last-system-proxy.json`, `usage.json` — strictly `0600`
- `ui/` — offline MetaCubeXD static files served by Mihomo on `/ui`

---

## Building the Menu Bar App

```bash
# Native architecture (default)
bash menubar/build_menubar.sh

# Universal binary (Apple Silicon + Intel)
MENUBAR_ARCH=universal bash menubar/build_menubar.sh
```

---

## Uninstall

```bash
./uninstall.sh                  # Stops services, resets proxy to DIRECT, keeps ~/.config/mihomo
./uninstall.sh --purge-config   # Also removes ~/.config/mihomo
./uninstall.sh --purge-core     # Also removes ~/.local/bin/mihomo
```

---

## License

[MIT](LICENSE)
