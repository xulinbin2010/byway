# Changelog

All notable changes to **Byway** (formerly `mihomo-mac`) are documented in this file.

## [0.2.1] - 2026-12-30

### Added
- **Smart Layered Multi-Subscription Merging**: When 2+ subscriptions are configured, multi-node subscriptions automatically get their own dedicated `select` proxy group while single-node subscriptions enter `PROXY` directly; duplicate or colliding node/group names are auto-disambiguated without failing builds.
- **Refined Bilingual Native Menu Bar (`Byway.app`)**:
  - Auto-detects macOS system language with instant in-menu switching (`Auto` / `简体中文` / `English`), localizing built-in group names in the UI without touching underlying config names.
  - Nested subscription submenus inside `PROXY` for one-click node & group switching, compact single-row subscription usage summary submenu, and collapsed `Advanced Groups` (`FINAL` + auto groups).
  - Status bar resolves nested selections cleanly to the active leaf node.
- **Multi-Shell Integration**: Seamless support for `zsh`, `bash`, and `fish` in `install.sh`, `uninstall.sh`, and `byway init`.

### Changed
- **Accurate Latency Defaults**: Enable `unified-delay: true` and `tcp-concurrent: true` by default when not specified by the primary subscription so latency tests measure true single-RTT response times.
- **`byway status` / `byway build`**: Display nested proxy selection chains and concise proxy counts for large subscriptions.

## [0.2.0] - 2026-12-29

### Changed
- **Rebranded to Byway** (`Byway.app`, `byway` CLI, `dev.byway.menubar`, default `~/.config/byway`) with 100% backward compatibility for existing `mihomoctl`, `vpn` alias, and `~/.config/mihomo` configurations.

### Added
- **Enhanced Native Swift Menu Bar (`Byway.app`)**:
  - Instant `Mode` switcher (`Rule` / `Global` / `Direct`) via Controller API with mode badge in the status bar when non-Rule.
  - Displays all `Selector` proxy groups (auto-collapsing extra groups into `More Groups`) and `Auto Groups` (`Fallback` / `URLTest` / `LoadBalance`).
  - Inline node latency readout (`ms` / `timeout`) and per-group **Test Group Latency** without modal popups; direct Controller API node switching.
  - Zero-idle-overhead live traffic speed (`GET /traffic`) when the menu is open, plus an optional **Show Speed in Menu Bar** toggle.
- **Custom Rules & Subscription Management CLI (single source of truth in `sources.json`)**:
  - `byway mode [rule|global|direct]` to inspect or switch routing mode without dropping connections.
  - `byway rule list|add|rm|bypass` for `rules_prepend`, `rules_append` (auto-inserted before `MATCH`), and custom macOS system proxy `bypass_domains`, with automatic `mihomo -t` validation, rollback on error, and hot-reload.
  - `byway sub list|add|rm|set-primary|rename` for manual subscription management with URL redaction by default.
- **One-Command Upgrade & Prebuilt Menu Bar Support**:
  - `byway upgrade` with `--check`, `--core`, `--ui`, and `--all` flags; safely pulls fast-forward updates and rebuilds/restarts only the menu bar app (zero downtime to core).
  - `byway install-menubar` with automatic fallback to SHA256-verified Universal GitHub Release bundles (`Byway-universal.zip`) for Macs without Xcode Command Line Tools (`swiftc`).
- **GitHub Automation**:
  - Split CI into fast `ubuntu-latest` test/lint + `macos-latest` Universal `Byway.app` build with `paths-ignore` and `concurrency`.
  - Automated tag-based GitHub Releases (`.github/workflows/release.yml`) publishing Universal `Byway-universal.zip` and `SHA256SUMS.txt`.

## [0.1.0] - 2026-12-29

### Added
- Initial release (`mihomo-mac`): zero-dependency Python 3 CLI, YAML 1.2 multi-subscription merger, native Swift menu bar app, millisecond `zsh` terminal env sync, offline MetaCubeXD dashboard, subscription traffic usage tracking, conflict circuit breakers, and 3-second `rescue`.
