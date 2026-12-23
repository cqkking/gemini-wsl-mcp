# gemini-wsl-mcp

<p align="center">
  <strong>简体中文</strong> | <a href="README.en.md">English</a>
</p>

将 **WSL2 / Linux VPS / ARM 开发板** 以及 **Tailscale / SSH 远端设备（OpenWrt 路由器、云服务器、Homelab）** 封装为标准的远程 **MCP（Streamable HTTP + OAuth 2.0）** 服务，直接接入 **Gemini 网页端 / 移动端** 的自定义连接器（`+ Custom`），实现零额外 API 费用的全自动开发、编译验证与跨平台运维。

> **首选 Tailscale Funnel + Tailscale SSH**（零公网 IP、自动 HTTPS 证书、免端口映射、开箱跨机运维）；同时 **Tailscale 为可选依赖**，在已有公网 IP/域名的 VPS 或非 Tailscale 环境下，也可无缝切换为 **Caddy / Nginx 反向代理**、**Cloudflare Tunnel** 与 **标准 SSH**。

## 解决的核心痛点（特别是 Windows 开发者）

![Windows PowerShell 痛点 vs gemini-wsl-mcp 原生闭环对比](assets/pain-vs-value.svg)

在 Windows 上直接使用 Gemini 网页版/桌面版做研发，往往会卡在三个现实瓶颈上：

1. **开发与构建工具链原生属于 Linux，PowerShell 兼容性极差**
   绝大多数现代工程工具链（Rust/Cargo、Makefile/Justfile、POSIX Shell 脚本、交叉编译/OpenWrt SDK、GNU 核心工具、C/C++ 与 Python/Node 原生扩展）均面向 Linux 设计。强行在 Windows PowerShell 中运行，极易反复触发路径分隔符、引号转义、环境变量语法、命令别名冲突和换行符（CRLF）等“非代码本身”的假报错。
2. **Windows 侧无法直接稳定闭环执行终端任务**
   Gemini 桌面/网页版在 Windows 本地不仅无法直接授权访问 `\\wsl$\...` 路径，而且难以在 PowerShell 沙箱里稳定连续地完成“改代码 → 编译 → 跑测试 → 读报错 → 自动修复”的端到端闭环，开发者仍不得不频繁在窗口间复制粘贴命令与日志。
3. **低效试错严重消耗订阅额度与个人精力**
   每一次因 PowerShell 语法不兼容、环境缺失或手动搬运日志导致的额外对话轮次，都在白白消耗 Gemini 的计算额度与上下文窗口，拖慢真实研发节奏。

**接入 `gemini-wsl-mcp` 后的直接效果**：
- **切回原生 Linux 工具链**：所有文件操作与构建测试直接在 WSL2 / Linux 内部以原生 Bash 执行，大幅减少环境与 Shell 兼容性报错的反复发生；
- **真正跑通自动开发闭环**：让 Gemini 自己完成搜索、修改、编译、测试与远端部署验证，无需人工来回搬运命令和报错日志；
- **省额度、省时间、省精力**：把每一轮对话额度都花在真正的业务逻辑与架构问题上，而不是和 Windows PowerShell 兼容性反复拉扯。

## 核心特点与优势

- **直接复用 Gemini 网页版订阅额度**：通过原生 `+ Custom` 连接器直连，无需按 Token 额外付 API 费用，绕开本地客户端 Windows 沙箱不支持 `\\wsl$\...` UNC 路径的限制。
- **首选 Tailscale，同时支持全平台灵活部署**：
  - 既可装在 **Windows WSL2**，也可直接装在 **Linux VPS / 家庭服务器 / 树莓派** 上；
  - 首选 **Tailscale Funnel** 一条命令暴露 HTTPS，同时兼容 **Cloudflare Tunnel** 与 **Caddy / Nginx 反向代理**；
  - 内置 `ssh_exec` / `scp_upload` / `scp_download`，通过 `hosts.json` 同时支持 **Tailscale SSH** 与 **标准 SSH（含自定义端口）**，一套入口统一管理 OpenWrt 路由器与多台 VPS。
- **真正自启动、自愈且重启不掉线**：
  - MCP 采用 `stateless_http=True` 无状态模式，OAuth `access_token` / `refresh_token` 持久化落在磁盘（`chmod 600`），进程崩溃重启后 Gemini 下一次调用无缝恢复，无需重新授权。
  - `systemd` 配置 `Restart=always` + `StartLimitIntervalSec=0` 秒级自启 + 60 秒 `watchdog.timer` 探活 `/health`（假死重启 + 若启用 Tailscale 模式则自动补齐 Funnel 映射）+ 可选 Windows 登录计划任务自动拉起 WSL2。
- **双安全模式按需切换**：
  - **Safe Mode（默认）**：锁定 `WORKSPACE_ROOT` 路径沙箱、仅放行白名单开发/Git 命令及 `hosts.json` 中登记的 SSH 主机。
  - **Unrestricted Mode（`UNRESTRICTED_MODE=true`）**：放开 `wsl_shell` 任意 `bash -lc` 命令、任意路径访问与任意主机 SSH/SCP。
- **内置全部实战避坑修复**：锁定 `mcp>=1.9.0,<2` 避免 2.x 导入破坏、自动配置 `TransportSecuritySettings`（支持 `PUBLIC_BASE_URL` 与 `EXTRA_ALLOWED_HOSTS`）避免 `421 Misdirected Request`、完整实现 RFC 9728 / RFC 8414 发现端点与 PKCE `S256` + Admin PIN 授权页。

## 架构概览

```mermaid
flowchart LR
    A["Gemini Web / Mobile App<br/>+ Custom Connector"] -->|"HTTPS Streamable HTTP<br/>OAuth 2.0 Bearer"| B["HTTPS Ingress<br/>Tailscale Funnel (首选)<br/>或 Cloudflare Tunnel / Caddy / Nginx"]
    B -->|"127.0.0.1:8765"| C["Remote MCP Server<br/>WSL2 / Linux VPS / ARM SBC<br/>systemd + 60s Watchdog"]
    C --> D["Local Dev Environment<br/>read / write / git / cargo / bash"]
    C -->|"Tailscale SSH (首选)<br/>或标准 SSH / SCP"| E["Remote Targets<br/>OpenWrt Router / VPS / Homelab"]
```

## 三种 HTTPS 暴露方式对比（Tailscale 为首选）

| 暴露方式 | 适用场景 | 依赖 | 参考配置 |
|---|---|---|---|
| **Tailscale Funnel（首选）** | 个人电脑 / WSL2 / 跨设备组网，免公网 IP 与证书维护 | Tailscale + Funnel ACL | `install.sh`（默认自动检测）或 `--install-tailscale` |
| **Cloudflare Tunnel（可选）** | 无公网 IP（WSL2 / 家宽 / 内网），不想装 Tailscale | `cloudflared` | [`deploy/cloudflared-quickstart.md`](deploy/cloudflared-quickstart.md) |
| **Caddy / Nginx 反向代理（可选）** | 有公网 IP 和域名的 **Linux VPS** | 域名 + 443 端口 | [`deploy/Caddyfile.example`](deploy/Caddyfile.example)、[`deploy/nginx.conf.example`](deploy/nginx.conf.example) |

## 内置 MCP 工具一览

| 工具名 | 作用 | Safe Mode | Unrestricted Mode |
|---|---|---|---|
| `list_dir` / `read_file` / `search_text` | 目录浏览、按行读文件、`rg/grep` 搜索 | 限 `WORKSPACE_ROOT` | 任意路径 |
| `write_file` / `replace_in_file` | 写入或精确局部替换文件 | 限 `WORKSPACE_ROOT` | 任意路径 |
| `git_cmd` | 执行 Git 命令 | 白名单子命令 | 无限制 |
| `run_dev_cmd` | 运行 `cargo`/`rustc`/`pytest`/`npm`/`go` 等 | 白名单工具 | 无限制 |
| `wsl_shell` | 执行任意 `bash -lc` 命令 | 禁用 | 启用 |
| `list_hosts` | 列出 `hosts.json` 别名（装有 Tailscale 时附带节点状态） | 启用 | 启用 |
| `ssh_exec` / `scp_upload` / `scp_download` | 跨主机 SSH 执行与双向 SCP（支持自定义 `port`） | 限 `hosts.json` 主机 | 任意主机 |

## 一键部署步骤

### 1. 克隆仓库并安装（支持 WSL2 与任意 systemd Linux）

```bash
git clone https://github.com/cqkking/gemini-wsl-mcp.git ~/gemini-wsl-mcp
cd ~/gemini-wsl-mcp
```

按你的环境任选一条安装命令：

```bash
# 场景 A（首选）：WSL2 / Linux 已装 Tailscale，自动检测域名并开启 Funnel
bash install.sh --workspace /home/$USER/projects

# 场景 B：顺便自动安装 Tailscale 并开启全权限模式
bash install.sh --workspace /home/$USER/projects --install-tailscale --unrestricted

# 场景 C：Linux VPS（不用 Tailscale，搭配 Caddy / Nginx / Cloudflare Tunnel）
bash install.sh --workspace /home/$USER/projects --tunnel none --public-url https://mcp.example.com
```

> **Windows 宿主机装 Tailscale 的 WSL2 用户**：脚本未在 WSL2 检测到 `tailscale` CLI 时会自动跳过 Funnel，只需在 Windows PowerShell 运行一次 `tailscale funnel --bg 8765`，把对应的 `https://<node>.<tailnet>.ts.net` 写入 `~/gemini-wsl-mcp/.env` 的 `PUBLIC_BASE_URL` 并执行 `sudo systemctl restart gemini-wsl-mcp`。

### 2. 配置远程 SSH 主机别名（可选，首选 Tailscale SSH，亦支持标准 SSH）

编辑 `~/gemini-wsl-mcp/hosts.json`（支持 `*.ts.net`、普通 `user@ip` 及自定义端口对象）：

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

### 3. 开启 Windows 登录自启（仅 WSL2 可选）

以管理员身份在 Windows PowerShell 中运行：

```powershell
powershell -ExecutionPolicy Bypass -File \\wsl$\Ubuntu\home\<你的用户名>\gemini-wsl-mcp\enable-windows-autostart.ps1 -Distro Ubuntu
```

### 4. 在 Gemini 网页端绑定连接器

1. 打开 `https://gemini.google.com/customize/connectors` → 点击 **+ Custom**；
2. **MCP Server URL** 填入 `https://<你的公网域名>/mcp`；
3. 展开 **Additional settings（Show more）**，填入安装脚本输出的 `OAUTH_CLIENT_ID` 和 `OAUTH_CLIENT_SECRET`；
4. 点击 **Next** → 在授权页输入 `ADMIN_PIN` 并点击 **Approve Access** → 返回 Gemini 确认连接。

## 常用运维与排错

```bash
# 查看服务状态与实时日志
sudo systemctl status gemini-wsl-mcp.service
journalctl -u gemini-wsl-mcp.service -f

# 查看看门狗定时器状态
systemctl list-timers | grep gemini-wsl-mcp

# 验证公网健康检查与 OAuth 元数据
curl -fsS https://<你的公网域名>/health
curl -fsS https://<你的公网域名>/.well-known/oauth-authorization-server

# 一键卸载 systemd 服务
bash ~/gemini-wsl-mcp/uninstall.sh
```

| 常见现象 | 原因与解决方法 |
|---|---|
| `502 Bad Gateway` | 代理/隧道通了但本地 8765 未监听，查看 `journalctl -u gemini-wsl-mcp -n 30` |
| `421 Misdirected Request` | `.env` 中的 `PUBLIC_BASE_URL`（或 `EXTRA_ALLOWED_HOSTS`）与公网访问域名不一致，修正后重启服务 |
| Nginx 下流式响应卡顿 | 确保 Nginx 配置了 `proxy_buffering off;`（参见 `deploy/nginx.conf.example`） |
| `ssh_exec` 报权限/超时 | Tailscale SSH Check 模式需先在终端手动 `ssh` 过一次授权（或在 ACL 中设为 `accept`）；标准 SSH 需配置免密公钥 |

## License

MIT
