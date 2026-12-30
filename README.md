# Byway

English | [简体中文](README_CN.md)

[![CI](https://github.com/xulinbin2010/byway/actions/workflows/ci.yml/badge.svg)](https://github.com/xulinbin2010/byway/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/xulinbin2010/byway)](https://github.com/xulinbin2010/byway/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**Fast, silent, native proxy routing for macOS** — zero Electron, ready in 3 minutes (powered by [Mihomo](https://github.com/MetaCubeX/mihomo)).

<p align="center">
  <img src="docs/menubar-preview.jpg" alt="Byway macOS native menu bar" width="340" />
</p>

> 📖 Two parts: **[Part 1: 3-Minute Quick-Start Guide](#part-1-quick-start-guide-3-minutes)** (copy-paste setup for beginners) ｜ **[Part 2: Architecture & Advanced Guide](#part-2-architecture--advanced-guide)** (design, full CLI reference & config details)

---

# Part 1: Quick-Start Guide (3 Minutes)

All you need is a **Clash / Mihomo YAML subscription URL** (`https://...`). Follow these 3 steps:

> ⚠️ Make sure your link is a **Clash / Mihomo YAML subscription URL** from your provider. Web portal login links and raw Base64 / `vless://` share links are not supported.

### Step 1: Install

Open macOS **Terminal**, paste this command, and press Enter:

```bash
curl -fsSL https://raw.githubusercontent.com/xulinbin2010/byway/main/install.sh | bash
```

Reload your current shell (future terminal tabs load automatically; Zsh, Bash, and Fish are auto-detected):

```bash
source ~/.zshrc   # Bash: source ~/.bash_profile | Fish: source ~/.config/fish/conf.d/byway.fish
```

### Step 2: Run the Setup Wizard & Paste Your Subscription URL

Run:

```bash
byway init
```

**Paste your subscription URL when asked, and press Enter to accept defaults for everything else:**

```text
Local mixed proxy port (HTTP + SOCKS5) [7890]:                        ← Press Enter
Local Controller API address [127.0.0.1:9090]:                        ← Press Enter
Subscription #1 URL (https://...):                                    ← Paste your subscription URL, press Enter
  Short ID (letters/digits/.-_) [sub-1]:                              ← Press Enter
  Optional node name override/prefix (leave blank to keep original):  ← Press Enter
Add another subscription? [y/N]:                                      ← Press Enter (or type y to add more)
Build / Install menu bar app (~/Applications/Byway.app)? [Y/n]:       ← Press Enter
Install and start background LaunchAgents now? [Y/n]:                 ← Press Enter
```

The wizard automatically installs the official Mihomo core, offline MetaCubeXD dashboard, native Swift `Byway.app` menu bar, syncs your subscription, and starts the background service.

> 💡 **Tip**: If you are migrating from another proxy client (e.g., Clash Verge) and GitHub is slow without a proxy, pass its proxy port during setup, then turn off the old client's System Proxy afterward:
> ```bash
> byway init --proxy http://127.0.0.1:7897
> ```

### Step 3: Turn On Proxy

> If another proxy app (like Clash Verge) is running, turn off its **System Proxy** toggle first.

```bash
byway on
```

Or simply click the **Byway icon in your macOS menu bar → Enable System Proxy**.

Run a quick health check to verify everything is working:

```bash
byway doctor
```

---

### 7 Everyday Actions

| What you want to do | How to do it |
|---|---|
| **Turn proxy on / off** | Run `byway on` / `byway off`, or toggle from the menu bar icon |
| **Switch nodes / mode / check usage** | Click the **Byway menu bar icon** (no CLI needed) |
| **Refresh subscription** | Click **Sync & Reload** in the menu bar, or run `byway sync && byway build && byway reload` |
| **Open Web Dashboard** | Run `byway ui` or click **Open MetaCubeXD Panel** (press `Cmd+V` once to paste the auto-copied secret) |
| **Bypass proxy in one terminal tab** | Run `byway env off` (restore with `byway env on`) |
| **Update Byway** | Run `byway upgrade` (zero downtime to active connections) |
| **🚨 3-second emergency reset** | Run `byway rescue` or click **Rescue (Reset to Direct)** to reset macOS back to direct immediately |

### Common Tasks (2 Lines Each)

**Add a second subscription:**

```bash
byway sub add backup "https://example.com/your-second-sub.yaml"
byway sync && byway build && byway reload
```

**Force a domain to go DIRECT (or PROXY):**

```bash
byway rule add prepend "DOMAIN-SUFFIX,company.internal,DIRECT"
```

---
---

# Part 2: Architecture & Advanced Guide

## Why Byway?

Instead of bundling a 200 MB Electron/WebView shell, **Byway** pairs the official Mihomo engine with tiny native components:
- A native **AppKit Swift menu bar app** (`Byway.app`, `~600 KB`, `LSUIElement`, Universal `arm64` + `x86_64`)
- A zero-dependency **Python 3 CLI** (`byway`, with backward-compatible `mihomoctl` alias)
- Instant **`zsh` / `bash` / `fish` terminal integration** (automatic `http_proxy` / `all_proxy` env sync on every new tab)
- An offline **[MetaCubeXD](https://github.com/MetaCubeX/metacubexd)** web dashboard served on demand by the core (0 MB RAM when closed)

### Core Design

| Capability | Design |
|---|---|
| **Zero-dependency YAML 1.2 merger** | Combines multiple Clash/Mihomo subscriptions (`json.loads` → optional `PyYAML` → macOS built-in `/usr/bin/ruby` `YAML.safe_load` with anchors/aliases). Automatically supplies safe fallback `rules`/`dns` if a primary subscription omits them. |
| **Anti-risk-control defaults** | Keeps `PROXY` pinned to your primary node (`profile.store-selected: true`) instead of bouncing egress IPs across regions; `故障转移` (`fallback`) and `自动测速` (`url-test`) are opt-in with `lazy: true`. |
| **Safety circuit breakers** | `service start` checks port conflicts; `proxy on` verifies both `mixed-port` and Controller `/version` (`200`) and refuses to overwrite another client's system proxy unless `--force` is passed; `service stop` clears our system proxy before stopping core. |
| **3-second emergency `rescue`** | `byway rescue` unloads LaunchAgents and clears system proxies across all macOS network services immediately. |
| **Security-first dashboard UX** | Random 32-byte Controller secret (`0600`), localhost-only binding + strict CORS. `byway ui` and the menu bar open a clean `http://127.0.0.1:9090/ui` URL (never leaking the secret into browser history) while copying the secret to your clipboard for one-time `Cmd+V` setup. |
| **Fast terminal env sync** | `shell/proxy.zsh` (Zsh & Bash) and `shell/proxy.fish` (Fish) read `scutil --proxy` and probe the local port with `nc` in milliseconds—no Python startup penalty on every new terminal tab. |
| **Zero-Xcode menu bar install** | Compiles `Byway.app` natively when Xcode Command Line Tools are installed, or automatically downloads a SHA256-verified Universal (`arm64` + `x86_64`) bundle from GitHub Releases. |

### Comparison with Clash Verge (Rev)

| Dimension | **Byway** | Clash Verge (Rev) |
|---|---|---|
| **Runtime footprint** | Native AppKit menu bar (`~600 KB`) + Python CLI + on-demand browser MetaCubeXD (0 MB idle UI) | Tauri/WebView desktop window |
| **Terminal workflow** | Automatic `zsh` / `bash` / `fish` env sync on every tab, `byway env` per-tab override, `byway doctor`, 3-second `byway rescue` | Manual "Copy Env" paste |
| **Multi-subscription & rules** | Native multi-subscription merger + `byway sub` / `byway rule` in one `sources.json` with `mihomo -t` rollback | GUI profiles + Merge/JS script overrides |
| **Menu bar UX** | Pure `NSMenu`: `Rule/Global/Direct` switch, all groups + inline latency + per-group test, zero-idle live speed | Full GUI + tray |
| **TUN mode** | Planned (on-demand privileged switch); currently System Proxy + terminal env | Built-in via persistent Service Mode |

---

## Full CLI Reference

> `mihomoctl` remains available as a backward-compatible CLI alias for `byway`.

| Command | Description |
|---|---|
| `byway init` | Interactive first-time setup wizard (subscriptions, core, UI, menu bar, LaunchAgents) |
| `byway on` / `byway off` | Toggle macOS system proxy (active physical interfaces only) and sync current terminal env |
| `byway status` | Show core status, mode, ports, LaunchAgents, system proxy ownership, active node, and subscription usage |
| `byway mode [rule\|global\|direct]` | Show or switch routing mode live via Controller API (zero downtime) |
| `byway rule list\|add\|rm\|bypass` | Manage custom rules (`rules_prepend` / `rules_append`) & custom system proxy bypass domains in `sources.json` |
| `byway sub list\|add\|rm\|set-primary\|rename` | Manage subscriptions in `sources.json` (manual sync only) |
| `byway usage [--refresh]` | Show subscription monthly traffic quota/usage (pass `--refresh` to fetch live headers) |
| `byway doctor` | End-to-end check: binary, `0600` permissions, Controller API, offline UI, rule-providers, live probes |
| `byway ui` | Open `http://127.0.0.1:9090/ui` and copy Controller secret to clipboard |
| `byway env [on\|off\|status]` | Override or inspect proxy environment variables for the current terminal session only |
| `byway sync` / `byway build` / `byway reload` | Pull latest subscriptions, validate via `mihomo -t`, and hot-reload without dropping connections |
| `byway group list` / `byway group select PROXY <node>` | List proxy groups or switch active node via Controller API |
| `byway delay PROXY` | Test latency across nodes in `PROXY` |
| `byway upgrade [--check\|--core\|--ui\|--all]` | Safely pull latest updates & refresh `Byway.app` with zero downtime to core |
| `byway rescue` | Emergency reset: unload LaunchAgents and clear system proxies on all interfaces |

---

## Configuration Reference (`~/.config/byway/sources.json`)

See [`examples/sources.example.json`](examples/sources.example.json) (use `byway sub` / `byway rule` instead of editing manually whenever possible):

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
- `rules_prepend` rules are inserted at the top of `rules`; `rules_append` rules are inserted right before `MATCH,...`; `bypass_domains` are merged with built-in macOS system proxy bypass entries on `byway on`.
- `name_override` is optional: for a single-node subscription it renames the node directly; for multi-node subscriptions it prefixes each node (`<override>-<name>`) and remaps any primary group references automatically.

---

## Manual Clone, Upgrading & Menu Bar Build

```bash
# Manual clone & install
git clone https://github.com/xulinbin2010/byway.git && cd byway && ./install.sh

# Check or upgrade (zero downtime to running core)
byway upgrade --check
byway upgrade
byway upgrade --all

# Reinstall or build Universal menu bar app locally
byway install-menubar --restart
MENUBAR_ARCH=universal bash menubar/build_menubar.sh
```

---

## Project Layout & Security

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
│   ├── proxy.zsh               # Fast Zsh & Bash startup env sync and `byway` shell wrapper
│   └── proxy.fish              # Fast Fish startup env sync and `byway` shell wrapper
├── launchd/                    # User LaunchAgent templates (ThrottleInterval: 5)
├── install.sh / uninstall.sh   # One-line installer/upgrader & clean uninstaller (Zsh/Bash/Fish)
└── tests/test_mihomo_mac.py    # Isolated unit test suite
```

All runtime state lives outside the repo in `~/.config/byway/` (or legacy `~/.config/mihomo/`, `0700`):
- `sources.json`, `secret`, `config.yaml`, `sources/*.yaml`, `last-system-proxy.json`, `usage.json` — strictly `0600`
- `ui/` — offline MetaCubeXD static files served by Mihomo on `/ui`

---

## Uninstall

```bash
~/.local/share/byway/uninstall.sh                  # Stops services, resets proxy to DIRECT, keeps config dir
~/.local/share/byway/uninstall.sh --purge-config   # Also removes ~/.config/byway and ~/.config/mihomo
~/.local/share/byway/uninstall.sh --purge-core     # Also removes ~/.local/bin/mihomo
```

---

## License

[MIT](LICENSE)
