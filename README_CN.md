# Byway

[English](README.md) | 简体中文

[![CI](https://github.com/xulinbin2010/byway/actions/workflows/ci.yml/badge.svg)](https://github.com/xulinbin2010/byway/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/xulinbin2010/byway)](https://github.com/xulinbin2010/byway/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**面向 macOS 开发者的零 Electron 原生轻量代理路由工具**（Powered by [Mihomo](https://github.com/MetaCubeX/mihomo)）。

告别 200 MB 的 Electron/WebView 外壳，**Byway** 将官方 Mihomo 内核与以下极简原生组件解耦组合：
- 原生 **AppKit Swift 菜单栏应用**（`Byway.app`，仅 `~600 KB`，`LSUIElement`，支持 `arm64` + `x86_64` Universal）
- 零第三方 Python 依赖的 **`byway` CLI**（完整保留 `vpn` 与 `mihomoctl` 兼容别名）
- 毫秒级 **`zsh` / `bash` / `fish` 终端联动**（新开终端自动同步 `http_proxy` / `all_proxy` 环境变量）
- 离线 **[MetaCubeXD](https://github.com/MetaCubeX/metacubexd)** Web 看板（按需浏览器打开，空闲占 0 内存、0 CPU）

<p align="center">
  <img src="docs/menubar-preview.jpg" alt="Byway macOS 原生菜单栏预览" width="340" />
</p>

---

## 核心特性

| 能力 | 设计说明 |
|---|---|
| **零依赖标准 YAML 1.2 多订阅合并** | 顺序尝试 `json.loads` → 可选 `PyYAML` → macOS 内置 `/usr/bin/ruby`（`YAML.safe_load`，完整支持注释、锚点 `&` / 别名 `*`）。主订阅缺失 `rules` 或 `dns` 时自动补全安全默认规则与防污染 DNS。 |
| **防风控策略组默认配置** | `PROXY`（`select`）默认锁定主节点并开启 `profile.store-selected: true`，避免自动测速导致出口 IP 漂移；`故障转移`（`fallback`）与 `自动测速`（`url-test`）显式可选且默认 `lazy: true`。 |
| **多重安全熔断** | `service start` 先检测端口占用；`proxy on` 双重预检本地端口与 Controller `/version`（`200`），检测到其他客户端占着系统代理时拒绝覆写；`service stop` 停内核前自动关闭指向本服务的系统代理。 |
| **3 秒一键 `rescue` 急救** | `byway rescue`（或 `vpn rescue`）立即卸载后台服务并清空全部网卡系统代理，秒级恢复直连。 |
| **安全优先的看板体验** | 首次构建生成 32 字节随机密钥（`0600`），仅绑定 `127.0.0.1` + 严格本机 CORS。`byway ui` 与菜单栏打开干净的 `http://127.0.0.1:9090/ui`（密钥绝不进 URL 与历史记录），同时自动复制密钥到剪贴板，首次按 `Cmd+V` 即可。 |
| **无感终端环境跟随** | `shell/proxy.zsh`（兼容 Zsh 与 Bash）和 `shell/proxy.fish`（Fish）直接用原生 `scutil --proxy` + `nc` 探测同步环境变量，新开终端零 Python 启动延迟；支持 `byway env off` / `byway env on` 单会话临时覆盖。 |
| **免 Xcode 开箱即用菜单栏** | 本机装有 Xcode Command Line Tools 时本地编译原生 `Byway.app`；未装 Xcode 时自动从 GitHub Releases 下载经 SHA256 校验的 Universal 通用二进制包。 |

---

## 与 Clash Verge (Rev) 对比

| 维度 | **Byway** | Clash Verge (Rev) |
|---|---|---|
| **架构与资源占用** | 原生 Swift 菜单栏（`~600 KB`）+ Python CLI + 按需浏览器打开 MetaCubeXD（空闲 0 内存） | Tauri/WebView 桌面客户端 |
| **终端与开发者体验** | 新开终端自动同步代理变量、`byway env` 单会话开关、`byway doctor` 体检、`byway rescue` 3 秒急救 | 需手动复制环境变量粘贴 |
| **多订阅与规则管理** | 原生多订阅合并 + `byway sub` / `byway rule` 单一 `sources.json` 配置源（`mihomo -t` 校验失败自动回滚） | 图形化配置 + Merge/JS 脚本覆写 |
| **菜单栏交互** | 纯原生 `NSMenu`：Mode 切换、全部策略组+节点延迟直显+免弹窗测速、展开按需实时网速（空闲零耗电） | 完整 GUI 窗口 + 托盘 |
| **TUN 模式** | 规划中（按需提权切换）；当前覆盖系统代理 + 终端环境变量 | 内置常驻 Service Mode 支持 TUN |

---

## 快速开始

### 1. 一键安装

```bash
curl -fsSL https://raw.githubusercontent.com/xulinbin2010/byway/main/install.sh | bash
```

或手动克隆后安装：

```bash
git clone https://github.com/xulinbin2010/byway.git
cd byway
./install.sh
```

### 2. 运行交互式初始化向导

重载 shell（`install.sh` 会自动识别 Zsh、Bash、Fish）并启动向导：

```bash
source ~/.zshrc   # Bash: source ~/.bash_profile | Fish: source ~/.config/fish/conf.d/byway.fish
byway init
```

向导会自动完成：
1. 生成 `~/.config/byway/sources.json`（权限 `0600`），录入你的 Clash/Mihomo YAML 订阅链接 *（若检测到旧的 `~/.config/mihomo` 会自动平滑沿用）*
2. 下载官方 `mihomo` 二进制并进行 SHA256 校验，安装到 `~/.local/bin/mihomo`
3. 下载离线 MetaCubeXD 静态看板到 `ui/`
4. 拉取订阅、合并生成配置并通过 `mihomo -t` 校验后原子写入 `config.yaml`
5. 编译或自动下载 Universal 原生 Swift 菜单栏应用 `~/Applications/Byway.app`
6. 可选安装并启动用户级 `launchd` 服务

### 3. 开启系统代理并自检

> 如果你原本在用 Clash Verge 等客户端，建议先关闭旧客户端的「系统代理」开关，再执行 `byway on` 平滑接管。

```bash
byway on
byway doctor
```

打开离线 MetaCubeXD 看板（干净 URL + 自动复制密钥到剪贴板）：

```bash
byway ui
```

---

## 日常常用命令

> `vpn` 与 `mihomoctl` 均作为 `byway` 的无缝兼容别名保留。

| 命令 | 作用 |
|---|---|
| `byway on` / `byway off` | 开关 macOS 系统代理（仅作用于活跃物理网卡）并同步当前终端代理变量 |
| `byway status` | 查看内核版本、路由模式、端口、LaunchAgents、系统代理归属、当前节点与订阅流量用量 |
| `byway mode [rule\|global\|direct]` | 查看或即时切换路由模式（通过 Controller API，不断流） |
| `byway rule list\|add\|rm\|bypass` | 管理 `sources.json` 中的自定义置顶/追加规则与系统代理 Bypass 域名（自动 `mihomo -t` 校验并热重载，失败自动回滚） |
| `byway sub list\|add\|rm\|set-primary\|rename` | 通过 CLI 增删管理 `sources.json` 中的订阅（手动同步） |
| `byway usage` | 查看订阅当月流量使用量与剩余配额（加 `--refresh` 实时刷新） |
| `byway doctor` | 全链路体检：内核、三份 `0600` 权限、Controller API、离线 UI、规则集与实网探测 |
| `byway ui` | 打开 `http://127.0.0.1:9090/ui` 并自动将面板密钥复制到剪贴板 |
| `byway env off` / `byway env on` | 仅在当前终端标签页临时关闭 / 开启代理环境变量 |
| `byway sync` / `byway build` / `byway reload` | 拉取最新订阅、`mihomo -t` 校验并热重载（不断开已有连接） |
| `byway group list` | 列出所有策略组与当前选中项 |
| `byway group select PROXY <节点名>` | 通过 Controller API 切换节点 |
| `byway delay PROXY` | 测试 `PROXY` 组内节点延迟 |
| `byway upgrade [--check\|--core\|--ui\|--all]` | 一键安全升级工具链与 `Byway.app`（零断流，可选同步升级内核与离线面板） |
| `byway rescue` | 紧急复位：卸载后台服务并清空全部网卡系统代理，恢复直连 |

---

## 多订阅与自定义规则（`~/.config/byway/sources.json`）

模板见 [`examples/sources.example.json`](examples/sources.example.json)：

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

- 必须且只能有一条 `"primary": true` 的主订阅，其余订阅的节点会自动合并进 `proxies` 与策略组；主订阅提供基线 `rules`、`rule-providers`、`dns`、`sniffer` 与自定义 `proxy-groups`（如果缺失 `rules` 或 `dns`，自动套用内置安全默认值）。
- 可选字段：`rules_prepend` 会置顶插入规则表最前面（最高优先级）；`rules_append` 会自动插在 `MATCH,...` 之前；`bypass_domains` 会在 `byway on` 时与内置 macOS 系统代理忽略列表合并生效。
- `name_override` 可选：单节点订阅直接重命名；多节点订阅自动加前缀（`<override>-<原名>`）并同步修正主订阅自定义策略组里的节点引用。
- 同时兼容 **JSON 子集 YAML** 与 **标准 YAML 1.2**（注释、锚点 `&`、别名 `*`、合并键 `<<:`）；不内置 Base64/URI（`vless://`、`ss://`）协议转换。

---

## 升级到最新版本

```bash
# 仅检查上游是否有更新（不修改任何文件）
byway upgrade --check

# 一键拉取最新代码并自动刷新 Byway.app（零断流，不重启内核）
byway upgrade

# 同时升级工具链、官方 mihomo 内核与离线 MetaCubeXD 面板
byway upgrade --all
```

重新执行一键安装命令（`curl -fsSL https://raw.githubusercontent.com/xulinbin2010/byway/main/install.sh | bash`）或在本地克隆目录执行 `./install.sh --upgrade`，同样会自动拉取最新代码并零断流刷新菜单栏。

---

## 编译或安装菜单栏应用

```bash
# 自动模式：有 Xcode CLT 则本地编译，否则自动下载 GitHub Release 预编译 Universal 包
byway install-menubar --restart

# 本地编译 Universal 通用二进制（Apple Silicon + Intel）
MENUBAR_ARCH=universal bash menubar/build_menubar.sh
```

---

## 项目结构

```text
byway/
├── bin/
│   ├── byway                   # 主 CLI 入口（软链至 ~/.local/bin/byway）
│   └── mihomoctl               # 向后兼容别名
├── mihomo_mac/
│   ├── builder.py              # 零依赖 YAML 1.2 解析器、多订阅合并与 mihomo -t 原子写入
│   └── cli.py                  # 内核/UI/菜单栏安装、init、代理/模式/规则/订阅/升级/急救 CLI
├── menubar/
│   ├── BywayMenuBar.swift      # 原生 AppKit 菜单栏应用
│   └── build_menubar.sh        # 支持本机架构或 Universal (arm64 + x86_64) Byway.app 编译
├── shell/
│   ├── proxy.zsh               # 毫秒级 Zsh & Bash 环境同步、`byway` 命令与 `vpn` 别名
│   └── proxy.fish              # 毫秒级 Fish 环境同步、`byway` 命令与 `vpn` 别名
├── launchd/                    # 用户级 LaunchAgent 模板（ThrottleInterval: 5）
├── install.sh / uninstall.sh   # 一键安装/升级与干净卸载脚本
└── tests/test_mihomo_mac.py    # 隔离单元测试套件
```

所有运行期敏感状态均保存在仓库外的 `~/.config/byway/`（或旧版 `~/.config/mihomo/`，`0700`）：
- `sources.json`、`secret`、`config.yaml`、`sources/*.yaml`、`last-system-proxy.json`、`usage.json` 严格权限 `0600`
- `ui/` 存放离线 MetaCubeXD 静态资源

---

## 卸载

```bash
./uninstall.sh                  # 停止服务、清空系统代理、移除应用与 shell 注入（默认保留配置目录）
./uninstall.sh --purge-config   # 同时删除 ~/.config/byway 与 ~/.config/mihomo
./uninstall.sh --purge-core     # 同时删除 ~/.local/bin/mihomo
```

---

## 开源协议

[MIT](LICENSE)
