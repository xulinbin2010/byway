---
description: Live-VPN safety guardrails when developing inside the mihomo-mac repository
---

# Live-VPN Development Safety Rules (`mihomo-mac`)

This repository may be actively powering the host machine's live proxy (`com.user.mihomo` on `127.0.0.1:7890` / `9090`), including the AI agent's own network connection. Any disruption to the live core, config, or macOS system proxy can immediately sever connectivity and fail the active session.

Follow these mandatory guardrails on every change:

## 1. Never Mutate Live VPN State During Development or Testing
- **Do not** run `mihomoctl service stop`, `mihomoctl service restart --target core|all`, `mihomoctl proxy off|on`, `mihomoctl rescue`, or `uninstall.sh` against the live system unless the user explicitly asks and the impact is confirmed.
- **Always isolate tests**: Run unit tests and manual CLI experiments against a temporary `MIHOMO_CONFIG_DIR` (e.g., `MIHOMO_CONFIG_DIR=/tmp/...`), mocked network/system calls, or isolated non-default ports (e.g., `--port 17897 --controller 127.0.0.1:19090`).
- **Never** overwrite `~/.config/mihomo/config.yaml`, `sources.json`, or `secret` during testing; use `mihomoctl build --check-only` when validating against real cached subscriptions.

## 2. Protect the Live `~/.local/bin/mihomoctl` Symlink
- On a self-hosting dev machine, `~/.local/bin/mihomoctl` points directly to `bin/mihomoctl` in this workspace (invoked live by `MihomoMenuBar.app` and `shell/proxy.zsh`).
- Never leave `mihomo_mac/` with syntax errors or broken imports between steps.
- After editing `mihomo_mac/*.py`, `bin/mihomoctl`, or `shell/proxy.zsh`, immediately verify with:
  - `python3 -m unittest discover -s tests -v`
  - `./bin/mihomoctl --help`
  - `zsh -n shell/proxy.zsh` (when shell scripts change)

## 3. Prefer Zero-Downtime Operations Over Core Restarts
- **Config updates**: Validate via `mihomoctl build --check-only` first, then apply with `mihomoctl build` + **`mihomoctl service reload`** (API hot-reload keeps existing TCP/streaming connections alive). Avoid `service restart --target core` while an agent session is active.
- **Menu bar updates**: Safe to rebuild (`bash menubar/build_menubar.sh`) and restart **only** with `mihomoctl service restart --target menubar` — verify it never touches `com.user.mihomo` or macOS system proxy.
- **Usage refresh**: Safe via `mihomoctl usage --refresh` (updates `~/.config/mihomo/usage.json` only; never modifies `config.yaml` or cached YAML).

## 4. Pre-Mutation Confirmation & Rollback
- Before any change that genuinely requires modifying live `launchd` plists, restarting `com.user.mihomo`, or switching macOS system proxy / TUN:
  1. Explicitly warn the user that active connections (including the AI session) may briefly drop.
  2. Ensure a backup exists (e.g., `config.yaml.bak`) and verify the exact rollback command (`mihomoctl service reload` or `mihomoctl rescue`) before executing.
  3. Never run a second proxy/TUN client concurrently with `mihomo-mac` system proxy (causes Fake-IP / routing conflicts).
