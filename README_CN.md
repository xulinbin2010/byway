# Byway

[English](README.md) | 简体中文

[![CI](https://github.com/xulinbin2010/byway/actions/workflows/ci.yml/badge.svg)](https://github.com/xulinbin2010/byway/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/xulinbin2010/byway)](https://github.com/xulinbin2010/byway/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**面向 macOS 的极简原生代理工具** — 零 Electron、免折腾，打开终端和浏览器就能用（基于 [Mihomo](https://github.com/MetaCubeX/mihomo)）。

<p align="center">
  <img src="docs/menubar-preview.jpg" alt="Byway macOS 原生菜单栏预览" width="340" />
</p>

> 📖 文档分为两部分：**[第一部分：新手 3 分钟操作手册](#第一部分新手操作手册3-分钟上手)**（照着复制粘贴就能用）｜ **[第二部分：系统介绍与进阶指南](#第二部分系统介绍与进阶指南)**（架构、原理与进阶配置）

---

# 第一部分：新手操作手册（3 分钟上手）

只要你手里有一条 **Clash / Mihomo 格式的订阅链接**（`https://...`），按下面 3 步就能跑通。

> ⚠️ 请使用机场/服务商提供的 **Clash / Mihomo 订阅链接**（YAML 格式）。网页登录链接或纯 Base64 / `vless://` 分享链接暂不支持。

### 第 1 步：一键安装

打开 macOS **终端（Terminal）**，复制粘贴下面这行命令并回车：

```bash
curl -fsSL https://raw.githubusercontent.com/xulinbin2010/byway/main/install.sh | bash
```

安装完后，按提示重载当前终端（新开的终端以后会自动生效）：

```bash
source ~/.zshrc   # Bash 用 source ~/.bash_profile；Fish 用 source ~/.config/fish/conf.d/byway.fish
```

### 第 2 步：运行向导，粘贴你的订阅链接

在终端输入：

```bash
byway init
```

按屏幕提示**把你的订阅链接粘贴进去，其余问题全部直接按回车即可**：

```text
Local mixed proxy port (HTTP + SOCKS5) [7890]:                        ← 直接回车
Local Controller API address [127.0.0.1:9090]:                        ← 直接回车
Subscription #1 URL (https://...):                                    ← 粘贴你的订阅链接，回车
  Short ID (letters/digits/.-_) [sub-1]:                              ← 直接回车
  Optional node name override/prefix (leave blank to keep original):  ← 直接回车
Add another subscription? [y/N]:                                      ← 直接回车（有多条订阅可输 y）
Build / Install menu bar app (~/Applications/Byway.app)? [Y/n]:       ← 直接回车
Install and start background LaunchAgents now? [Y/n]:                 ← 直接回车
```

向导会自动帮你下载官方 Mihomo 内核、离线面板、原生菜单栏应用 `Byway.app`，拉取订阅并启动后台服务。

> 💡 **小提示**：如果你电脑上原本正开着 Clash Verge 等代理、直连 GitHub 下载内核较慢，可以先借助旧代理端口运行初始化，初始化完成后再关掉旧客户端的「系统代理」：
> ```bash
> byway init --proxy http://127.0.0.1:7897
> ```

### 第 3 步：开启代理，开始使用

> 如果你之前装过 Clash Verge 等其他代理软件，先在旧软件里关掉「系统代理」开关。

```bash
byway on
```

也可以直接点击 Mac 右上角菜单栏的 **Byway 图标 → Enable System Proxy**。

顺手跑一次体检，全部绿色/OK 就大功告成了：

```bash
byway doctor
```

---

### 日常最常用的 7 个操作

| 你想做什么 | 怎么操作 |
|---|---|
| **开 / 关代理** | 终端运行 `byway on` / `byway off`，或直接点右上角菜单栏图标 |
| **切节点 / 切模式 / 看流量** | 直接点右上角 **Byway 菜单栏图标**（无需记命令） |
| **更新订阅** | 点菜单栏 **Sync & Reload**，或运行 `byway sync && byway build && byway reload` |
| **打开图形化网页后台** | 运行 `byway ui` 或点菜单栏 **Open MetaCubeXD Panel**（首次按 `Cmd+V` 粘贴自动复制好的密钥即可） |
| **当前终端临时不用代理** | 运行 `byway env off`（恢复用 `byway env on`） |
| **升级 Byway 到最新版** | 运行 `byway upgrade`（零断流，不中断现有连接） |
| **🚨 断网 / 异常 3 秒急救** | 运行 `byway rescue` 或点菜单栏 **Rescue (Reset to Direct)**，立刻停服务并恢复直连 |

### 常见新手场景（2 行命令搞定）

**想添加第 2 条订阅？**

```bash
byway sub add backup "https://example.com/your-second-sub.yaml"
byway sync && byway build && byway reload
```

**想让某个网站强制直连（或强制走代理）？**

```bash
byway rule add prepend "DOMAIN-SUFFIX,company.internal,DIRECT"
```

---
---

# 第二部分：系统介绍与进阶指南

## 为什么做 Byway？

告别 200 MB 的 Electron/WebView 外壳，**Byway** 将官方 Mihomo 内核与极简原生组件解耦组合：
- 原生 **AppKit Swift 菜单栏应用**（`Byway.app`，仅 `~600 KB`，`LSUIElement`，支持 `arm64` + `x86_64` Universal）
- 零第三方 Python 依赖的 **`byway` CLI**（保留 `mihomoctl` 兼容别名）
- 毫秒级 **`zsh` / `bash` / `fish` 终端联动**（新开终端自动同步 `http_proxy` / `all_proxy` 环境变量）
- 离线 **[MetaCubeXD](https://github.com/MetaCubeX/metacubexd)** Web 看板（按需浏览器打开，空闲占 0 内存、0 CPU）

### 核心设计

| 能力 | 设计说明 |
|---|---|
| **零依赖标准 YAML 1.2 多订阅合并** | 顺序尝试 `json.loads` → 可选 `PyYAML` → macOS 内置 `/usr/bin/ruby`（`YAML.safe_load`，完整支持注释、锚点 `&` / 别名 `*`）。主订阅缺失 `rules` 或 `dns` 时自动补全安全默认规则与防污染 DNS。 |
| **防风控策略组默认配置** | `PROXY`（`select`）默认锁定主节点并开启 `profile.store-selected: true`，避免自动测速导致出口 IP 漂移；`故障转移`（`fallback`）与 `自动测速`（`url-test`）显式可选且默认 `lazy: true`。 |
| **多重安全熔断** | `service start` 先检测端口占用；`proxy on` 双重预检本地端口与 Controller `/version`（`200`），检测到其他客户端占着系统代理时拒绝覆写；`service stop` 停内核前自动关闭指向本服务的系统代理。 |
| **3 秒一键 `rescue` 急救** | `byway rescue` 立即卸载后台服务并清空全部网卡系统代理，秒级恢复直连。 |
| **安全优先的看板体验** | 首次构建生成 32 字节随机密钥（`0600`），仅绑定 `127.0.0.1` + 严格本机 CORS。`byway ui` 与菜单栏打开干净的 `http://127.0.0.1:9090/ui`（密钥绝不进 URL 与历史记录），同时自动复制密钥到剪贴板。 |
| **无感终端环境跟随** | `shell/proxy.zsh`（兼容 Zsh 与 Bash）和 `shell/proxy.fish`（Fish）直接用原生 `scutil --proxy` + `nc` 探测同步环境变量，新开终端零 Python 启动延迟。 |
| **免 Xcode 开箱即用菜单栏** | 本机装有 Xcode Command Line Tools 时本地编译原生 `Byway.app`；未装 Xcode 时自动从 GitHub Releases 下载经 SHA256 校验的 Universal 通用二进制包。 |

### 与 Clash Verge (Rev) 对比

| 维度 | **Byway** | Clash Verge (Rev) |
|---|---|---|
| **架构与资源占用** | 原生 Swift 菜单栏（`~600 KB`）+ Python CLI + 按需浏览器打开 MetaCubeXD（空闲 0 内存） | Tauri/WebView 桌面客户端 |
| **终端与开发者体验** | 新开终端自动同步代理变量、`byway env` 单会话开关、`byway doctor` 体检、`byway rescue` 3 秒急救 | 需手动复制环境变量粘贴 |
| **多订阅与规则管理** | 原生多订阅合并 + `byway sub` / `byway rule` 单一 `sources.json` 配置源（`mihomo -t` 校验失败自动回滚） | 图形化配置 + Merge/JS 脚本覆写 |
| **菜单栏交互** | 纯原生 `NSMenu`：Mode 切换、全部策略组+节点延迟直显+免弹窗测速、展开按需实时网速（空闲零耗电） | 完整 GUI 窗口 + 托盘 |
| **TUN 模式** | 规划中（按需提权切换）；当前覆盖系统代理 + 终端环境变量 | 内置常驻 Service Mode 支持 TUN |

---

## 完整 CLI 命令速查

> `mihomoctl` 作为 `byway` 的向后兼容别名保留。

| 命令 | 作用 |
|---|---|
| `byway init` | 交互式首次安装向导（配置订阅、下载内核/UI/菜单栏、启动后台服务） |
| `byway on` / `byway off` | 开关 macOS 系统代理（仅作用于活跃物理网卡）并同步当前终端代理变量 |
| `byway status` | 查看内核版本、路由模式、端口、LaunchAgents、系统代理归属、当前节点与订阅流量用量 |
| `byway mode [rule\|global\|direct]` | 查看或即时切换路由模式（通过 Controller API，不断流） |
| `byway rule list\|add\|rm\|bypass` | 管理 `sources.json` 中的自定义置顶/追加规则与系统代理 Bypass 域名（自动校验并热重载，失败自动回滚） |
| `byway sub list\|add\|rm\|set-primary\|rename` | 通过 CLI 增删管理 `sources.json` 中的订阅（手动同步） |
| `byway usage [--refresh]` | 查看订阅当月流量使用量与剩余配额（加 `--refresh` 实时刷新） |
| `byway doctor` | 全链路体检：内核、`0600` 权限、Controller API、离线 UI、规则集与实网探测 |
| `byway ui` | 打开 `http://127.0.0.1:9090/ui` 并自动将面板密钥复制到剪贴板 |
| `byway env [on\|off\|status]` | 仅在当前终端标签页临时开启 / 关闭 / 查看代理环境变量 |
| `byway sync` / `byway build` / `byway reload` | 拉取最新订阅、`mihomo -t` 校验并热重载（不断开已有连接） |
| `byway group list` / `byway group select PROXY <节点>` | 查看策略组或切换当前节点 |
| `byway delay PROXY` | 测试 `PROXY` 组内节点延迟 |
| `byway upgrade [--check\|--core\|--ui\|--all]` | 安全升级工具链与 `Byway.app`（零断流；加 `--all` 同步升级内核与离线面板） |
| `byway rescue` | 紧急复位：卸载后台服务并清空全部网卡系统代理，恢复直连 |

---

## 配置文件说明（`~/.config/byway/sources.json`）

模板见 [`examples/sources.example.json`](examples/sources.example.json)（日常推荐直接用 `byway sub` / `byway rule` 修改，无需手改）：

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
- `rules_prepend` 置顶插入规则表最前面；`rules_append` 自动插在 `MATCH,...` 之前；`bypass_domains` 会在 `byway on` 时与内置 macOS 系统代理忽略列表合并生效。
- `name_override` 可选：单节点订阅直接重命名；多节点订阅自动加前缀（`<override>-<原名>`）并同步修正主订阅策略组里的节点引用。

---

## 手动克隆、升级与菜单栏构建

```bash
# 手动克隆安装
git clone https://github.com/xulinbin2010/byway.git && cd byway && ./install.sh

# 检查或升级（零断流）
byway upgrade --check
byway upgrade
byway upgrade --all

# 重新安装/编译菜单栏应用
byway install-menubar --restart
MENUBAR_ARCH=universal bash menubar/build_menubar.sh
```

---

## 项目结构与权限安全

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
│   ├── proxy.zsh               # 毫秒级 Zsh & Bash 环境同步与 `byway` 命令封装
│   └── proxy.fish              # 毫秒级 Fish 环境同步与 `byway` 命令封装
├── launchd/                    # 用户级 LaunchAgent 模板（ThrottleInterval: 5）
├── install.sh / uninstall.sh   # 一键安装/升级与干净卸载脚本（自动识别 Zsh/Bash/Fish）
└── tests/test_mihomo_mac.py    # 隔离单元测试套件
```

所有运行期敏感状态均保存在仓库外的 `~/.config/byway/`（或旧版 `~/.config/mihomo/`，`0700`）：
- `sources.json`、`secret`、`config.yaml`、`sources/*.yaml`、`last-system-proxy.json`、`usage.json` 严格权限 `0600`
- `ui/` 存放离线 MetaCubeXD 静态资源

---

## 卸载

```bash
~/.local/share/byway/uninstall.sh                  # 停止服务、清空系统代理、移除应用与 shell 注入（默认保留配置目录）
~/.local/share/byway/uninstall.sh --purge-config   # 同时删除 ~/.config/byway 与 ~/.config/mihomo
~/.local/share/byway/uninstall.sh --purge-core     # 同时删除 ~/.local/bin/mihomo
```

---

## 开源协议

[MIT](LICENSE)
