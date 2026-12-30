# Byway Roadmap

Byway 的核心原则：**简单好用、轻量原生、单一配置源（`sources.json`）、安全可回退**。
本文档记录项目的中长期演进方向与边界约束，避免功能蔓延导致工具变重。

---

## 阶段规划

### v0.3 — 打磨 macOS 极简体验
- **Homebrew 分发**：支持 `brew install` 安装与升级，降低上手成本。
- **开箱体验与自愈**：
  - `byway doctor --fix` 自动修复常见环境问题（权限、缺失离线 UI、残留代理等）。
  - 内置精简常用分流模板（如 AI 服务分组、常用直连预设），减少手写 Mihomo 规则。
  - 菜单栏轻量化增强：订阅流量低余量 / 临近过期弱提醒、一键复制终端代理环境变量。
- **按需 TUN 模式（Opt-in）**：
  - 新增 `byway tun on/off`，面向 Docker、非 HTTP CLI 工具或游戏等不走系统代理的场景。
  - 默认关闭、按需提权，关闭时干净回退，不破坏现有的冲突熔断与 3 秒 `byway rescue`。

### v0.4 — 单配置源打通移动端（配置中心模式）
- **多格式导出**：`byway export --format clash|stash` 直接导出合并后的单文件配置。
- **零公网暴露局域网导入**：`byway share` 启动临时局域网 HTTP 并生成终端二维码，手机扫码即可导入 Stash / Clash Mi / FlClash / CMFA，用完即停。
- **可选私有同步**：支持将合并结果同步到用户自己的私有仓库 / WebDAV / iCloud Drive。

### v1.0 — Go 单二进制化 & 桌面端跨平台（Windows / Linux）
- **核心单二进制重构（Go）**：
  - 用 Go 统一重写 CLI 与 YAML 1.2 多订阅合并器，三端共用同一份零依赖静态二进制，彻底摆脱系统 Python / `/usr/bin/ruby` 依赖与历史 `mihomo_mac` 包袱。
  - 对现有 macOS 用户保持 `~/.config/byway/` 配置格式、命令与 `Byway.app`（Swift 菜单栏）100% 兼容，零断流平滑升级。
- **Windows 原生适配**：
  - 免管理员权限的系统代理切换（注册表 + `InternetSetOption` 刷新）、冲突熔断与 `byway rescue`。
  - 轻量原生 Win32 托盘菜单（对齐 macOS 菜单栏核心能力，不引入 Electron/WebView）。
  - PowerShell / Git Bash / **WSL2** 代理自动联动。
  - 支持 Scoop / Winget 一键安装。
- **Linux 桌面与开发机支持**：
  - `systemd --user` 后台托管 + `zsh` / `bash` / `fish` 终端环境联动，覆盖无头服务器与开发机场景。

---

## 跨平台策略与技术边界

| 平台 | 策略 | 核心技术考量 |
|---|---|---|
| **macOS** | **主力平台（持续打磨）** | 独立 `mihomo` + 原生 Swift 菜单栏 + 终端自动联动，体验最优。 |
| **Windows** | **v1.0 重点扩展** | 通过 Go 单二进制消除 Python/Ruby 依赖；Win32 托盘 + 注册表代理 + WSL2 联动契合开发者痛点。 |
| **Linux** | **v1.0 顺带支持** | 与 macOS 共用大部分 Unix/Shell 逻辑，适合开发机与无头服务器。 |
| **Android** | **配置导出对接，不自研客户端** | 需 Kotlin + JNI 嵌入内核并走 `VpnService`，另起炉灶维护成本高；由桌面端维护唯一配置源，导入成熟客户端（FlClash / CMFA）即可。 |
| **iOS** | **配置导出对接，不自研客户端** | 存在 `NEPacketTunnelProvider` **50 MB 物理内存上限**与 **App Store 审核/账号/国区下架**双重硬墙；直接导出给 Stash / Clash Mi / Shadowrocket 是最稳妥方案。 |

---

## 明确不做（Anti-Roadmap）

为了守住“简单好用”的产品定位，以下方向**不在计划内**：
- **不做** Electron / Tauri 重型桌面主窗口（复杂面板继续交给按需打开的离线 MetaCubeXD，空闲 0 内存）。
- **不做** 从零自研的 iOS / Android 完整代理客户端。
- **不做** 复杂的 JS 脚本覆写引擎或插件市场（保持声明式 `sources.json` + 自动校验回滚的简洁性）。
