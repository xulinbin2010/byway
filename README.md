# Byway

English | [简体中文](README_CN.md)

[![CI](https://github.com/xulinbin2010/byway/actions/workflows/ci.yml/badge.svg)](https://github.com/xulinbin2010/byway/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/xulinbin2010/byway)](https://github.com/xulinbin2010/byway/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**Fast, silent, native proxy routing for macOS** — powered by [Mihomo](https://github.com/MetaCubeX/mihomo).

Instead of bundling a 200 MB Electron/WebView shell, **Byway** pairs the official Mihomo engine with:
- A tiny native **AppKit Swift menu bar app** (`Byway.app`, `~600 KB`, `LSUIElement`, Universal `arm64` + `x86_64`)
- A zero-dependency **Python 3 CLI** (`byway`, with backward-compatible `vpn` and `mihomoctl` aliases)
- Instant **`zsh` / `bash` / `fish` terminal integration** (automatic `http_proxy` / `all_proxy` env sync on every new tab)
- An offline **[MetaCubeXD](https://github.com/MetaCubeX/metacubexd)** web dashboard served on demand by the core (0 MB RAM when closed)

<p align="center">
  <img src="docs/menubar-preview.jpg" alt="Byway macOS native menu bar" width="340" />
</p>

---

## Why Byway?

| Capability | Design |
|---|---|
| **Zero-dependency YAML 1.2 merger** | Combines multiple Clash/Mihomo subscriptions (`json.loads` → optional `PyYAML` → macOS built-in `/usr/bin/ruby` `YAML.safe_load` with anchors/aliases). Automatically supplies safe fallback `rules`/`dns` if a primary subscription omits them. |
| **Anti-risk-control defaults** | Keeps `PROXY` pinned to your primary node (`profile.store-selected: true`) instead of bouncing egress IPs across regions; `故障转移` (`fallback`) and `自动测速` (`url-test`) are opt-in with `lazy: true`. |
| **Safety circuit breakers** | `service start` checks port conflicts; `proxy on` verifies both `mixed-port` and Controller `/version` (`200`) and refuses to overwrite another client's system proxy unless `--force` is passed; `service stop` clears our system proxy before stopping core. |
| **3-second emergency `rescue`** | `byway rescue` (or `vpn rescue`) unloads LaunchAgents and clears system proxies across all macOS network services immediately. |
| **Security-first dashboard UX** | Random 32-byte Controller secret (`0600`), localhost-only binding + strict CORS. `byway ui` and the menu bar open a clean `http://127.0.0.1:9090/ui` URL (never leaking the secret into browser history) while copying the secret to your clipboard for one-time `Cmd+V` setup. |
| **Fast terminal env sync** | `shell/proxy.zsh` (Zsh & Bash) and `shell/proxy.fish` (Fish) read `scutil --proxy` and probe the local port with `nc` in milliseconds—no Python startup penalty on every new terminal tab. |
| **Zero-Xcode menu bar install** | Compiles `Byway.app` natively when Xcode Command Line Tools are installed, or automatically downloads a SHA256-verified Universal (`arm64` + `x86_64`) bundle from GitHub Releases. |

---

## Comparison with Clash Verge (Rev)

| Dimension | **Byway** | Clash Verge (Rev) |
|---|---|---|
| **Runtime footprint** | Native AppKit menu bar (`~600 KB`) + Python CLI + on-demand browser MetaCubeXD (0 MB idle UI) | Tauri/WebView desktop window |
| **Terminal workflow** | Automatic `zsh` / `bash` / `fish` env sync on every tab, `byway env` per-tab override, `byway doctor`, 3-second `byway rescue` | Manual "Copy Env" paste |
| **Multi-subscription & rules** | Native multi-subscription merger + `byway sub` / `byway rule` in one `sources.json` with `mihomo -t` rollback | GUI profiles + Merge/JS script overrides |
| **Menu bar UX** | Pure `NSMenu`: `Rule/Global/Direct` switch, all groups + inline latency + per-group test, zero-idle live speed | Full GUI + tray |
| **TUN mode** | Planned (on-demand privileged switch); currently System Proxy + terminal env | Built-in via persistent Service Mode |

---

## Quick Start

### 1. Install

```bash
curl -fsSL https://raw.githubusercontent.com/xulinbin2010/byway/main/install.sh | bash
```

Or clone manually:

```bash
git clone https://github.com/xulinbin2010/byway.git
cd byway
./install.sh
```

### 2. Run the Interactive Setup Wizard

Reload your shell (Zsh, Bash, and Fish are auto-detected by `install.sh`) and run `byway init`:

```bash
source ~/.zshrc   # Bash: source ~/.bash_profile | Fish: source ~/.config/fish/conf.d/byway.fish
byway init
```

The wizard will:
1. Create `~/.config/byway/sources.json` (`0600`) with your Clash/Mihomo YAML subscription URL(s) *(existing `~/.config/mihomo` setups are automatically preserved)*
2. Download and SHA256-verify the official `mihomo` binary into `~/.local/bin/mihomo`
3. Download the offline MetaCubeXD dashboard into `ui/`
4. Sync subscriptions, merge & validate `config.yaml` via `mihomo -t`
5. Build or download Universal `~/Applications/Byway.app` (native Swift)
6. Optionally install and start user-level `launchd` LaunchAgents

### 3. Enable System Proxy & Verify

> If you are migrating from another proxy client (e.g., Clash Verge), turn off its **System Proxy** toggle first so the conflict circuit breaker lets Byway take over cleanly.

```bash
byway on
byway doctor
```

Open the offline MetaCubeXD dashboard (clean URL, secret auto-copied to clipboard):

```bash
byway ui
```

---

## Daily Commands

> `vpn` and `mihomoctl` remain available as seamless backward-compatible aliases for `byway`.

| Command | Description |
|---|---|
| `byway on` / `byway off` | Toggle macOS system proxy (active physical interfaces only) and sync current terminal env |
| `byway status` | Show core status, mode, ports, LaunchAgents, system proxy ownership, active node, and subscription usage |
| `byway mode [rule\|global\|direct]` | Show or switch routing mode live via Controller API (zero downtime) |
| `byway rule list\|add\|rm\|bypass` | Manage custom rules (`rules_prepend` / `rules_append`) & custom system proxy bypass domains in `sources.json` |
| `byway sub list\|add\|rm\|set-primary\|rename` | Manage subscriptions in `sources.json` (manual sync only) |
| `byway usage` | Show subscription monthly traffic quota/usage (pass `--refresh` to fetch live headers) |
| `byway doctor` | End-to-end check: binary, `0600` permissions, Controller API, offline UI, rule-providers, live probes |
| `byway ui` | Open `http://127.0.0.1:9090/ui` and copy Controller secret to clipboard |
| `byway env off` / `byway env on` | Override proxy environment variables for the current terminal session only |
| `byway sync` / `byway build` / `byway reload` | Pull latest subscriptions, validate via `mihomo -t`, and hot-reload without dropping connections |
| `byway group list` | List proxy groups and active selections |
| `byway group select PROXY <node>` | Switch active node via Controller API |
| `byway delay PROXY` | Test latency across nodes in `PROXY` |
| `byway upgrade [--check\|--core\|--ui\|--all]` | Safely pull latest updates & refresh `Byway.app` with zero downtime to core |
| `byway rescue` | Emergency reset: unload LaunchAgents and clear system proxies on all interfaces |

---

## Multi-Subscription Config (`~/.config/byway/sources.json`)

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
  "proxy_providers": {},
  "rules_prepend": [
    "DOMAIN-SUFFIX,company.internal,DIRECT"
  ],
  "rules_append": [],
  "bypass_domains": [
    "*.company.internal"
  ]
}
```

- Exactly one subscription must have `"primary": true`. Its `rules`, `rule-providers`, `dns`, `sniffer`, and custom `proxy-groups` form the baseline (if `rules` or `dns` are missing, built-in safe defaults are applied automatically).
- `rules_prepend` rules are inserted at the top of `rules` (highest priority); `rules_append` rules are inserted right before `MATCH,...`; `bypass_domains` are merged with built-in macOS system proxy bypass entries on `byway on`.
- `name_override` is optional: for a single-node subscription it renames the node directly; for multi-node subscriptions it prefixes each node (`<override>-<name>`) and remaps any primary group references automatically.
- Supports both **JSON-formatted YAML** and **standard YAML 1.2** (comments, anchors `&`, aliases `*`, merge keys `<<:`). Raw Base64/URI share links (`vless://`, `ss://`) are intentionally out of scope.

---

## Upgrading

```bash
# Check for upstream updates (read-only)
byway upgrade --check

# Upgrade toolkit + refresh Byway.app (zero downtime to running core)
byway upgrade

# Upgrade toolkit, official mihomo core binary, and offline MetaCubeXD dashboard
byway upgrade --all
```

Re-running the one-line installer (`curl -fsSL https://raw.githubusercontent.com/xulinbin2010/byway/main/install.sh | bash`) also pulls the latest commits and refreshes `Byway.app` automatically.

---

## Building or Installing the Menu Bar App

```bash
# Auto: compiles locally if Xcode CLT is installed, otherwise downloads Universal GitHub Release
byway install-menubar --restart

# Compile Universal binary locally (Apple Silicon + Intel)
MENUBAR_ARCH=universal bash menubar/build_menubar.sh
```

---

## Architecture

```text
byway/
├── bin/
│   ├── byway                   # Primary CLI entry point (symlinked to ~/.local/bin/byway)
│   └── mihomoctl               # Backward-compatible CLI alias
├── mihomo_mac/
│   ├── builder.py              # Zero-dep YAML 1.2 parser, multi-sub merger, atomic mihomo -t writer
│   └── cli.py                  # Core/UI/menubar installer, init, proxy/mode/rule/sub/upgrade/rescue CLI
├── menubar/
│   ├── BywayMenuBar.swift      # Native AppKit NSStatusItem menu bar app
│   └── build_menubar.sh        # Compiles native or Universal (arm64 + x86_64) Byway.app bundle
├── shell/
│   ├── proxy.zsh               # Fast Zsh & Bash startup env sync, `byway` command & `vpn` alias
│   └── proxy.fish              # Fast Fish startup env sync, `byway` command & `vpn` alias
├── launchd/                    # User LaunchAgent templates (ThrottleInterval: 5)
├── install.sh / uninstall.sh   # One-line installer/upgrader & clean uninstaller
└── tests/test_mihomo_mac.py    # Isolated unit test suite
```

All runtime state lives outside the repo in `~/.config/byway/` (or legacy `~/.config/mihomo/`, `0700`):
- `sources.json`, `secret`, `config.yaml`, `sources/*.yaml`, `last-system-proxy.json`, `usage.json` — strictly `0600`
- `ui/` — offline MetaCubeXD static files served by Mihomo on `/ui`

---

## Uninstall

```bash
./uninstall.sh                  # Stops services, resets proxy to DIRECT, keeps config dir
./uninstall.sh --purge-config   # Also removes ~/.config/byway and ~/.config/mihomo
./uninstall.sh --purge-core     # Also removes ~/.local/bin/mihomo
```

---

## License

[MIT](LICENSE)
