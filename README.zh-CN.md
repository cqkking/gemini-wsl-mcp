<div align="center">

# gemini-wsl-mcp

**源于 Gemini 网页版 / 移动端原生开发痛点，基于标准 MCP（Streamable HTTP + OAuth 2.0 PKCE + `--stdio`）——让 Gemini、Claude、ChatGPT 与 Cursor 直连你的 WSL2、Linux VPS 与 OpenWrt 路由器。**

<p>
  <a href="README.md">English</a> | <strong>简体中文</strong>
</p>

<p>
  <a href="https://github.com/cqkking/gemini-wsl-mcp/actions/workflows/ci.yml"><img src="https://github.com/cqkking/gemini-wsl-mcp/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://glama.ai/mcp/servers/cqkking/gemini-wsl-mcp"><img src="https://glama.ai/mcp/servers/cqkking/gemini-wsl-mcp/badges/score.svg" alt="Glama MCP Score" height="20" /></a>
  <a href="https://mcpservers.org/servers/cqkking/gemini-wsl-mcp"><img src="https://mcpservers.org/badge.svg" alt="Listed on mcpservers.org" height="20" /></a>
  <a href="https://github.com/cqkking/gemini-wsl-mcp/releases/latest"><img src="https://img.shields.io/github/v/release/cqkking/gemini-wsl-mcp?color=10B981" alt="Latest Release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white" alt="Python 3.10+" />
</p>

<p>
  <a href="#多客户端兼容">多客户端</a> ·
  <a href="#实战效果演示">实战演示</a> ·
  <a href="#3-步快速部署">3 步部署</a> ·
  <a href="#架构与核心能力">架构能力</a> ·
  <a href="#安全设计">安全设计</a> ·
  <a href="#常见问题faq">FAQ</a>
</p>

</div>
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-cqkking-gemini-wsl-mcp-0be67f1f/badge.svg)](https://www.tensorblock.co/mcp/servers/github-cqkking-gemini-wsl-mcp-0be67f1f)


![Windows PowerShell 痛点 vs gemini-wsl-mcp 原生闭环对比](assets/pain-vs-value.svg)

> **为什么需要它？**
> - **Windows 上跑原生 Linux 闭环**：直接在 WSL2 内执行 `cargo` / `pytest` / `npm` / `go` 与 Shell 脚本，彻底告别 PowerShell 转义报错与手动复制日志。
> - **手机与跨机远程运维**：主机不休眠即可在出门时用手机触发代码构建，或通过 SSH/SCP 顺手管理 OpenWrt 软路由与多台 VPS。
> - **标准 MCP + 纵深安全**：完整支持 OAuth 2.0 PKCE + RFC 7591 DCR、Safe Mode 敏感路径守卫以及 `uvx` 零克隆本地 `--stdio`。

---

## 多客户端兼容

项目起点是打通 **Gemini 桌面端 / 网页版 / 移动端** 的 WSL2 原生开发闭环，但底层严格遵循标准 MCP 协议，同一套服务可直接复用到主流 AI 客户端：

| 客户端 | 传输协议 | 认证方式 | 接入方式 |
| --- | --- | --- | --- |
| **Gemini 网页版 / 移动端** | 远端 `Streamable HTTP` | OAuth 2.0 PKCE + `ADMIN_PIN` | 原生 `+ Custom` 连接器（复用现有订阅，零额外 API 费） |
| **Claude Desktop / Cursor / Claude Code** | 本地 `--stdio`（或 `mcp-remote`） | 本地进程 / OAuth 2.0 | 一行 `uvx --from git+https://github.com/cqkking/gemini-wsl-mcp gemini-wsl-mcp --stdio` |
| **Claude Web / ChatGPT Connectors** | 远端 `Streamable HTTP` | OAuth 2.0 PKCE + `ADMIN_PIN` | 标准 Remote MCP 端点（`https://<你的公网域名>/mcp`） |

---

## 实战效果演示

> 📺 **B站 2 分钟演示视频**：[Windows 用 Gemini 桌面端写代码太痛苦？开源 WSL2 MCP 桥接方案，白嫖网页额度还能手机远程控！](https://www.bilibili.com/video/BV1ekUSzqErD)
> 🎬 **YouTube Shorts 60 秒速览**：[中文版](https://youtube.com/shorts/39T1eF9bJy0) · [English](https://youtube.com/shorts/NpiTuVRK3Ys)

<p align="center">
  <img src="assets/demo.gif" alt="gemini-wsl-mcp 12秒核心流程速览" width="360" />
</p>

绑定完成后，直接在 **Gemini 网页端或手机端** 发一句话，即可自动跑完跨环境闭环：

```text
你：@Wsl2 跑一下 cargo test，定位失败的用例并修复，通过后把产物同步到 router 检查服务状态。

Gemini 自动执行工具链：
  1. run_dev_cmd(tool="cargo", args=["test"])            → 捕获编译/测试报错行号
  2. read_file(rel_path="src/...")                       → 定位问题代码
  3. replace_in_file(rel_path="src/...", ...)            → 精确修复补丁
  4. run_dev_cmd(tool="cargo", args=["test"])            → 全部通过 (exit_code: 0)
  5. scp_upload(local_path="target/...", host="router")  → 推送产物到 OpenWrt 路由器
  6. ssh_exec(host="router", command="logread | tail")   → 验证远端服务正常启动
```

---

## 架构与核心能力

```mermaid
flowchart LR
    A["Gemini Web/Mobile · Claude<br/>ChatGPT Connectors · Cursor"] -->|"HTTPS Streamable HTTP<br/>OAuth 2.0 PKCE + DCR"| B["HTTPS Ingress<br/>Tailscale Funnel (首选)<br/>或 Cloudflare Tunnel / Caddy / Nginx"]
    B -->|"127.0.0.1:8765"| C["Remote MCP Server<br/>WSL2 / Linux VPS / ARM SBC<br/>systemd + 60s Watchdog"]
    C --> D["Local Dev Environment<br/>read / write / git / cargo / bash"]
    C -->|"Tailscale SSH (首选)<br/>或标准 SSH / SCP"| E["Remote Targets<br/>OpenWrt Router / VPS / Homelab"]
```

- **Tailscale 首选，全平台解耦**：首选 **Tailscale Funnel + Tailscale SSH**（零公网 IP、自动 HTTPS 证书、免端口映射）；同时也支持 **Cloudflare Tunnel**、**Caddy / Nginx 反向代理**与**标准 SSH（自定义端口）**，WSL2、Linux VPS、树莓派均可部署。
- **三层自愈，重启不掉线**：
  - `stateless_http=True` 无状态 MCP + 磁盘持久化 OAuth Token（`chmod 600`），进程崩溃重启后 Gemini 下一次调用无缝继续，**无需重新授权**；
  - `systemd` 无限秒级拉起（`Restart=always`, `StartLimitIntervalSec=0`, `MemoryMax=2G`）+ 60 秒看门狗探活 `/health` 并自动补齐 Funnel 映射。
- **已内置全部实战避坑修复**：锁定 `mcp>=1.9.0,<2` 避免 2.x 导入破坏、自动配置 `TransportSecuritySettings` 避免 `421 Misdirected Request`、完整实现 RFC 9728 / RFC 8414 发现端点、RFC 7591 DCR 与 PKCE `S256`。

<details>
<summary><strong>查看全部 12 个内置 MCP 工具与权限矩阵</strong></summary>

| 工具名 | 作用 | Safe Mode（默认） | Unrestricted Mode |
|---|---|---|---|
| `list_dir` / `read_file` / `search_text` | 目录浏览、按行读文件、`rg/grep` 搜索 | 限 `WORKSPACE_ROOT`（拦截敏感路径） | 任意路径 |
| `write_file` / `replace_in_file` | 写入或精确局部替换文件 | 限 `WORKSPACE_ROOT`（拦截敏感路径） | 任意路径 |
| `git_cmd` | 执行 Git 命令 | 白名单子命令 | 无限制 |
| `run_dev_cmd` | 运行 `cargo`/`rustc`/`pytest`/`npm`/`go` 等 | 白名单工具 | 无限制 |
| `wsl_shell` | 执行任意 `bash -lc` 命令 | 禁用 | 启用 |
| `list_hosts` | 列出 `hosts.json` 别名（装有 Tailscale 时附带状态） | 启用 | 启用 |
| `ssh_exec` / `scp_upload` / `scp_download` | 跨主机 SSH 执行与双向 SCP（支持自定义 `port`） | 限 `hosts.json` 主机 | 任意主机 |

</details>

---

## 3 步快速部署

### 方式 A：10 秒本地尝鲜（`uvx` 零克隆）

如果你使用 **Claude Desktop、Cursor 或 Claude Code**，无需克隆仓库或建虚拟环境，直接写入 MCP 配置即可运行：

```json
{
  "mcpServers": {
    "wsl2": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/cqkking/gemini-wsl-mcp", "gemini-wsl-mcp", "--stdio"],
      "env": { "WORKSPACE_ROOT": "/home/<你的用户名>/projects", "UNRESTRICTED_MODE": "false" }
    }
  }
}
```

### 方式 B：3 步远端自托管（Gemini 网页/手机端、Claude Web、ChatGPT）

> **前置条件**：WSL2 / Linux 已开启 `systemd`；Gemini 账号在 [自定义连接器页面](https://gemini.google.com/customize/connectors) 可看到 **+ Custom** 入口（或在 Claude / ChatGPT 中启用 Remote MCP）。

#### 第 1 步：克隆并一键安装（首选 Tailscale）

```bash
git clone https://github.com/cqkking/gemini-wsl-mcp.git ~/gemini-wsl-mcp
cd ~/gemini-wsl-mcp

# 默认安全模式（自动检测 Tailscale 并开启 Funnel）：
bash install.sh --workspace /home/$USER/projects

# 若需放开完整 bash 与跨机 SSH 权限，追加 --unrestricted（也可加 --install-tailscale 自动装 Tailscale）：
# bash install.sh --workspace /home/$USER/projects --unrestricted
```

脚本会自动完成虚拟环境安装、强随机密钥生成、`systemd` 守护与 60 秒看门狗配置，并在末尾打印连接所需的 4 项凭据。

#### 第 2 步：在 Gemini 网页端绑定连接器（或接入 Claude / ChatGPT）

1. 打开 `https://gemini.google.com/customize/connectors` → 点击 **+ Custom**；
2. **MCP Server URL** 填入 `https://<你的公网域名>/mcp`；
3. 展开 **Additional settings（Show more）**，填入脚本输出的 `OAUTH_CLIENT_ID` 和 `OAUTH_CLIENT_SECRET`；
4. 点击 **Next** → 在本地授权页输入 `ADMIN_PIN` 并点 **Approve Access** → 返回 Gemini 确认 **Connect**。

#### 第 3 步：开始使用

在任意 Gemini 网页或手机端对话中输入 `@你的连接器名称`，即可直接操作 WSL2 与远端主机。

---

### 进阶配置（按需展开）

<details>
<summary><strong>1. Windows 宿主机装 Tailscale（WSL2 内未装 Tailscale）</strong></summary>

如果 Tailscale 装在 Windows 侧，WSL2 会自动把 `127.0.0.1:8765` 转发到 Windows `localhost:8765`：
1. 在 Windows PowerShell 运行一次：`tailscale funnel --bg 8765`
2. 将输出的 `https://<node>.<tailnet>.ts.net` 写入 `~/gemini-wsl-mcp/.env` 的 `PUBLIC_BASE_URL`
3. 在 WSL2 中执行：`sudo systemctl restart gemini-wsl-mcp`

</details>

<details>
<summary><strong>2. 不用 Tailscale：Linux VPS（Caddy / Nginx）或 Cloudflare Tunnel</strong></summary>

安装时指定 `--tunnel none` 并传入你的公网域名：
```bash
bash install.sh --workspace /home/$USER/projects --tunnel none --public-url https://mcp.example.com
```

| 暴露方式 | 适用场景 | 参考模板 |
|---|---|---|
| **Tailscale Funnel（首选）** | WSL2 / 个人设备 / 跨设备组网，免公网 IP | `install.sh` 默认自动配置 |
| **Cloudflare Tunnel** | 无公网 IP / 家宽 / CGNAT，不想装 Tailscale | [`deploy/cloudflared-quickstart.md`](deploy/cloudflared-quickstart.md) |
| **Caddy / Nginx 反向代理** | 有公网 IP 与自有域名的 Linux VPS | [`deploy/Caddyfile.example`](deploy/Caddyfile.example)、[`deploy/nginx.conf.example`](deploy/nginx.conf.example) |

</details>

<details>
<summary><strong>3. 配置远程 SSH 主机别名（OpenWrt / VPS / 自定义端口）</strong></summary>

编辑 `~/gemini-wsl-mcp/hosts.json`（同时支持 Tailscale `*.ts.net` 与标准 SSH）：
```json
{
  "router": "root@my-router.tail12345.ts.net",
  "vps-prod": "ubuntu@vps.example.com",
  "vps-custom-port": {
    "target": "root@203.0.113.10",
    "port": 2222
  }
}
```

</details>

<details>
<summary><strong>4. Windows 开机登录自动拉起 WSL2</strong></summary>

以管理员身份在 Windows PowerShell 运行一次：
```powershell
powershell -ExecutionPolicy Bypass -File \\wsl$\Ubuntu\home\<你的用户名>\gemini-wsl-mcp\enable-windows-autostart.ps1 -Distro Ubuntu
```

</details>

<details>
<summary><strong>4b. 多客户端接入（Claude Desktop / Cursor / ChatGPT Connectors / 本地 Stdio）</strong></summary>

本项目原生支持标准 **MCP Streamable HTTP** 与 **`--stdio`**，除 Gemini 外也可直接接入其他主流 MCP 客户端：

- **ChatGPT Connectors / Claude Web（Remote MCP）**：添加 `https://<你的公网域名>/mcp` 并完成 OAuth 2.0 + PKCE + `ADMIN_PIN` 授权。
- **Claude Desktop / Cursor / Claude Code（`uvx` 零克隆一键运行）**：

```json
{
  "mcpServers": {
    "wsl2": {
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/cqkking/gemini-wsl-mcp",
        "gemini-wsl-mcp",
        "--stdio"
      ],
      "env": {
        "WORKSPACE_ROOT": "/home/<你的用户名>/dev",
        "UNRESTRICTED_MODE": "false"
      }
    }
  }
}
```

- **通过 `mcp-remote` 连接远端 HTTPS 端点**：

```json
{
  "mcpServers": {
    "wsl2-remote": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://<你的公网域名>/mcp"]
    }
  }
}
```

</details>

<details>
<summary><strong>5. 常用运维命令与常见报错速查</strong></summary>

```bash
sudo systemctl status gemini-wsl-mcp.service          # 查看服务状态
journalctl -u gemini-wsl-mcp.service -f               # 查看实时日志
systemctl list-timers | grep gemini-wsl-mcp           # 查看看门狗定时器
curl -fsS https://<你的公网域名>/health                # 公网探活验证
bash ~/gemini-wsl-mcp/uninstall.sh                    # 一键卸载服务
```

| 常见现象 | 原因与解决方法 |
|---|---|
| `502 Bad Gateway` | 代理/隧道通了但本地 8765 未监听，运行 `journalctl -u gemini-wsl-mcp -n 30` 排查 |
| `421 Misdirected Request` | `.env` 中的 `PUBLIC_BASE_URL`（或 `EXTRA_ALLOWED_HOSTS`）与公网访问域名不一致，修正后重启服务 |
| Nginx 下流式响应卡顿 | 确保 Nginx 已配置 `proxy_buffering off;`（参见 `deploy/nginx.conf.example`） |
| `ssh_exec` 报权限或超时 | Tailscale SSH Check 模式需先在终端手动 `ssh` 过一次授权（或在 ACL 中改为 `accept`）；标准 SSH 需配公钥免密 |

</details>

---

## 安全设计

把本机开发环境接入公网 HTTPS 必须建立在严格的纵深防御之上，本项目默认内置 5 道防线：

1. **强制 OAuth 2.0 + PKCE `S256` + RFC 7591 DCR + Admin PIN**：`/mcp` 端点拒绝一切未携带有效 Bearer Token 的请求；无论是 Gemini 静态凭证还是 Claude/ChatGPT/`mcp-remote` 动态注册客户端，均强制白名单回调校验、PKCE `S256` 与本人浏览器输入 `ADMIN_PIN` 人工审批。
2. **默认 Safe Mode 最小权限与敏感路径守卫**：所有文件读写、搜索（`rg`/`grep`）、命令工作目录与 SCP 均强制限定在 `WORKSPACE_ROOT` 内，并自动拦截 `.ssh`、`.aws`、`.gnupg`、`.env*`、`*.key`、`*.pem`、`*.p12`、`tokens.json`（保留 `.env.example` 等模板可读）；命令执行采用 `subprocess(..., shell=False)` 参数数组加白名单阻断注入。
3. **凭据本地加密落盘**：`.env` 与持久化 OAuth Token（`~/.config/gemini-wsl-mcp/tokens.json`）均强制 `chmod 600` 权限，且已被 `.gitignore` 严格排除。
4. **DNS Rebinding 防护**：自动启用 `TransportSecuritySettings`，仅放行 `localhost`、`PUBLIC_BASE_URL` 与显式配置的 `EXTRA_ALLOWED_HOSTS`。
5. **网络层 Tailscale SSH ACL 最小权限隔离（推荐）**：为防范 Prompt Injection 借助 WSL2 节点横向移动至整个 Tailnet，建议为桥接节点打上 `tag:mcp-bridge` 并通过 ACL 限制仅能以非 root 用户访问指定目标节点（详见 [SECURITY.md](SECURITY.md)）。

<details>
<summary><strong>示例：最小权限 Tailscale SSH ACL 策略</strong></summary>

```json
{
  "tagOwners": {
    "tag:mcp-bridge": ["autogroup:admin"],
    "tag:dev-targets": ["autogroup:admin"]
  },
  "ssh": [
    {
      "action": "accept",
      "src": ["tag:mcp-bridge"],
      "dst": ["tag:dev-targets"],
      "users": ["deploy"]
    }
  ]
}
```

</details>

---

## 常见问题（FAQ）

**Q：使用这个工具会额外扣 Gemini API 费用吗？**
不会。它接入的是 Gemini 网页端/移动端的原生自定义连接器（`+ Custom`），直接消耗你现有的 Gemini 个人订阅额度（如 Google AI Pro / Ultra），无需配置 Gemini API Key。

**Q：重启电脑、重启 WSL2 或服务意外崩溃后，需要重新在 Gemini 里授权吗？**
不需要。服务采用无状态 HTTP 模式（`stateless_http=True`）并将 OAuth Token 持久化在本地磁盘，配合 `systemd` 自动拉起与 60 秒看门狗，恢复后 Gemini 下一次调用直接可用。

**Q：我没有用 Tailscale，能在 VPS 或内网电脑上用吗？**
完全可以。Tailscale 是首选但**并非强依赖**：在 VPS 上配合 `deploy/Caddyfile.example` 或 `deploy/nginx.conf.example` 即可接入自有域名；无公网 IP 也可改用 `deploy/cloudflared-quickstart.md`。

**Q：Safe Mode 和 Unrestricted Mode 该怎么选？**
日常建议保持默认 **Safe Mode**（锁定工作区 + 命令白名单）；如果你是个人专用开发机，且需要让 Gemini 执行任意 `bash` 脚本或跨多台服务器排查，可在 `.env` 中设置 `UNRESTRICTED_MODE=true` 后重启服务。

## License

[MIT](LICENSE)
