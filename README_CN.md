# mihomo-mac

[English](README.md) | 简体中文

[![CI](https://github.com/xulinbin2010/mihomo-mac/actions/workflows/ci.yml/badge.svg)](https://github.com/xulinbin2010/mihomo-mac/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

面向 macOS 开发者的**零 Electron 轻量 [Mihomo](https://github.com/MetaCubeX/mihomo) 本地客户端工具链**。

不打包 200 MB 的 Electron/WebView 外壳，直接将官方 Mihomo 内核与以下轻量组件解耦组合：
- 原生 **AppKit Swift 菜单栏应用**（仅 `~500 KB`，`LSUIElement`，支持 `arm64` + `x86_64` Universal 编译）
- 零第三方 Python 依赖的 **`mihomoctl` CLI** 与交互式 `init` 安装向导
- 毫秒级 **`zsh` 终端联动**（`vpn` 快捷命令 + 新开终端自动同步 `http_proxy` / `all_proxy`）
- 离线 **[MetaCubeXD](https://github.com/MetaCubeX/metacubexd)** Web 看板（由 Mihomo 按需托管，不打开浏览器时占 0 内存、0 CPU）

---

## 核心特性

| 能力 | 设计说明 |
|---|---|
| **零依赖标准 YAML 1.2 多订阅合并** | 顺序尝试 `json.loads` → 可选 `PyYAML` → macOS 内置 `/usr/bin/ruby`（`YAML.safe_load`，完整支持注释、锚点 `&` / 别名 `*`）。若主订阅缺失 `rules` 或 `dns`，自动补全安全默认规则与防污染 DNS 模板。 |
| **防风控策略组默认配置** | `PROXY`（`select`）默认锁定主节点并开启 `profile.store-selected: true`，避免自动测速导致出口 IP 漂移；`故障转移`（`fallback`）与 `自动测速`（`url-test`）保留为显式可选且开启 `lazy: true`。 |
| **多重安全熔断** | `service start` 先检测端口占用；`proxy on` 双重预检本地端口与 Controller `/version`（`200`），且检测到其他客户端占着系统代理时拒绝覆写（需先关闭旧客户端系统代理或显式 `--force`）；`service stop` 停内核前自动关闭指向本服务的系统代理。 |
| **3 秒一键 `rescue` 急救** | `mihomoctl rescue`（或 `vpn rescue`）立即卸载 `com.user.mihomo*` 后台服务并清空所有网卡系统代理，秒级归位直连。 |
| **安全优先的看板体验** | 首次构建生成 32 字节随机密钥（`0600`），仅绑定 `127.0.0.1` + 严格本机 CORS。`vpn ui` 与菜单栏点击 **Open MetaCubeXD Panel** 时打开干净的 `http://127.0.0.1:9090/ui`（密钥绝不进 URL 与浏览器历史），同时自动把密钥复制到剪贴板，首次打开按 `Cmd+V` 即可。 |
| **无感终端环境跟随** | `shell/proxy.zsh` 直接用原生 `scutil --proxy` + `nc` 探测同步环境变量，打开新终端无 Python 启动延迟；支持 `vpn env off` / `vpn env on` 单会话临时覆盖。 |

---

## 快速开始

### 1. 一键安装

```bash
curl -fsSL https://raw.githubusercontent.com/xulinbin2010/mihomo-mac/main/install.sh | bash
```

或手动克隆后安装：

```bash
git clone https://github.com/xulinbin2010/mihomo-mac.git
cd mihomo-mac
./install.sh
```

### 2. 运行交互式初始化向导

重载 shell 并启动向导：

```bash
source ~/.zshrc
mihomoctl init
```

向导会自动完成：
1. 生成 `~/.config/mihomo/sources.json`（权限 `0600`），录入你的一个或多个 Clash/Mihomo YAML 订阅链接
2. 下载官方 `mihomo` 二进制并进行 SHA256 校验，安装到 `~/.local/bin/mihomo`
3. 下载离线 MetaCubeXD 静态看板到 `~/.config/mihomo/ui/`
4. 拉取订阅、合并生成配置并通过 `mihomo -t` 校验后原子写入 `~/.config/mihomo/config.yaml`
5. 编译原生 Swift 菜单栏应用 `~/Applications/MihomoMenuBar.app`
6. 可选安装并启动用户级 `launchd` 服务（`com.user.mihomo` 与 `com.user.mihomo-menubar`）

### 3. 开启系统代理并自检

> 如果你原本在用 Clash Verge 等客户端，建议先关闭旧客户端的「系统代理」开关（可保留进程作为热备），再执行 `vpn on` 平滑接管。

```bash
vpn on
vpn doctor
```

打开离线 MetaCubeXD 看板（打开干净 URL 并自动复制密钥到剪贴板）：

```bash
vpn ui
```

---

## 日常常用命令

| 命令 | 作用 |
|---|---|
| `vpn on` / `vpn off` | 开关 macOS 系统代理（仅作用于活跃物理网卡）并同步当前终端代理变量 |
| `vpn status` | 查看内核版本、端口、LaunchAgents、系统代理归属、当前节点与订阅流量用量 |
| `vpn usage` | 查看订阅当月流量使用量与剩余配额（加 `--refresh` 实时刷新） |
| `vpn doctor` | 全链路体检：内核、三份 `0600` 权限、Controller API、离线 UI、规则集与实网探测 |
| `vpn ui` | 打开 `http://127.0.0.1:9090/ui` 并自动将面板密钥复制到剪贴板 |
| `vpn env off` / `vpn env on` | 仅在当前终端标签页临时关闭 / 开启代理环境变量 |
| `vpn sync` / `vpn build` / `vpn reload` | 拉取最新订阅、`mihomo -t` 校验并热重载（不断开已有连接） |
| `vpn group list` | 列出所有策略组与当前选中项 |
| `vpn group select PROXY <节点名>` | 通过 Controller API 切换节点 |
| `vpn delay PROXY` | 测试 `PROXY` 组内节点延迟 |
| `vpn rescue` | 紧急复位：卸载后台服务并清空全部网卡系统代理，恢复直连 |

---

## 多订阅配置（`~/.config/mihomo/sources.json`）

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
  "proxy_providers": {}
}
```

- 必须且只能有一条 `"primary": true` 的主订阅，其余订阅的节点会自动合并进 `proxies` 与策略组；主订阅提供基线 `rules`、`rule-providers`、`dns`、`sniffer` 与自定义 `proxy-groups`（如果缺失 `rules` 或 `dns`，自动套用内置安全默认值）。
- `name_override` 可选：单节点订阅直接重命名；多节点订阅自动加前缀（`<override>-<原名>`）并同步修正主订阅自定义策略组里的节点引用。
- 同时兼容 **JSON 子集 YAML** 与 **标准 YAML 1.2**（注释、锚点 `&`、别名 `*`、合并键 `<<:`）；不内置 Base64/URI（`vless://`、`ss://`）协议转换。

---

## 项目结构

```text
mihomo-mac/
├── bin/mihomoctl               # CLI 入口（软链至 ~/.local/bin/mihomoctl）
├── mihomo_mac/
│   ├── builder.py              # 零依赖 YAML 1.2 解析器、多订阅合并与 mihomo -t 原子写入
│   └── cli.py                  # 内核/UI 安装、init 向导、代理/服务/体检/急救 CLI
├── menubar/
│   ├── MihomoMenuBar.swift     # 原生 AppKit 菜单栏应用
│   └── build_menubar.sh        # 支持本机架构或 Universal (arm64 + x86_64) 编译
├── shell/proxy.zsh             # 毫秒级 zsh 环境同步与 `vpn` 命令封装
├── launchd/                    # 用户级 LaunchAgent 模板（ThrottleInterval: 5）
├── install.sh / uninstall.sh   # 一键安装与干净卸载脚本
└── tests/test_mihomo_mac.py    # 隔离单元测试套件
```

所有运行期敏感状态都保存在仓库外的 `~/.config/mihomo/`（`0700`）：
- `sources.json`、`secret`、`config.yaml`、`sources/*.yaml`、`last-system-proxy.json`、`usage.json` 严格权限 `0600`
- `ui/` 存放离线 MetaCubeXD 静态资源

---

## 编译菜单栏应用

```bash
# 编译当前架构（默认）
bash menubar/build_menubar.sh

# 编译 Universal 通用二进制（Apple Silicon + Intel）
MENUBAR_ARCH=universal bash menubar/build_menubar.sh
```

---

## 卸载

```bash
./uninstall.sh                  # 停止服务、清空系统代理、移除应用与 zshrc 注入（默认保留 ~/.config/mihomo）
./uninstall.sh --purge-config   # 同时删除 ~/.config/mihomo
./uninstall.sh --purge-core     # 同时删除 ~/.local/bin/mihomo
```

---

## 开源协议

[MIT](LICENSE)
