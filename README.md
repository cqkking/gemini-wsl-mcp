# gemini-wsl-mcp

将本机 **WSL2 开发环境** 与 **Tailscale 内网多台主机（路由器 / VPS / Homelab）** 封装为标准的远程 **MCP（Streamable HTTP + OAuth 2.0）** 服务，直接接入 **Gemini 网页端 / 移动端** 的自定义连接器（`+ Custom`），实现零额外 API 费用的全自动代码开发、编译验证与跨设备运维。

## 为什么做这个工具

- **直接复用 Gemini 网页版订阅额度**：无需额外按 Token 购买 Gemini API Key，也不受本地客户端 Windows 沙箱不支持 `\\wsl$\...` UNC 路径的限制。
- **开箱即用的跨设备开发与运维**：不仅能读写 WSL2 代码、跑 `cargo / git / pytest / npm / make / go`，还能通过 Tailscale SSH 直接管理你的 OpenWrt 路由器、云服务器或内网 Linux 主机，并支持双向 SCP 传输。
- **真正自启动、自愈且重启不掉线**：
  - MCP 采用 `stateless_http=True` 无状态模式，OAuth `access_token` / `refresh_token` 持久化存储在本地（`chmod 600`），进程崩溃重启后 Gemini 下一次调用无缝恢复，无需重新登录授权。
  - `systemd` 服务配置 `Restart=always` + `StartLimitIntervalSec=0`（崩溃秒级拉起）+ 60 秒看门狗定时探活 `/health`（假死自动重启 + Funnel 映射自恢复）+ Windows 登录计划任务自动拉起 WSL2。
- **双安全模式按需切换**：
  - **Safe Mode（默认）**：强制限制在 `WORKSPACE_ROOT` 目录沙箱内，仅允许白名单开发命令、Git 子命令及 `hosts.json` 中登记的 SSH 主机。
  - **Unrestricted Mode（`UNRESTRICTED_MODE=true`）**：放开 `wsl_shell` 任意 bash 命令、任意路径访问与任意 Tailscale 主机 SSH/SCP，适合个人专属开发环境。
- **已规避常见实战坑**：
  - 锁定 `mcp>=1.9.0,<2` 避免 `mcp 2.x` 导入不兼容；
  - 内置 `TransportSecuritySettings` 自动放行 Tailscale Funnel 域名，避免 `421 Misdirected Request`；
  - 完整实现 RFC 9728 / RFC 8414 OAuth 发现端点、PKCE `S256`、`client_secret_basic` / `client_secret_post` 与 Admin PIN 授权确认页。

## 架构概览

```mermaid
flowchart LR
    A["Gemini Web / Mobile App<br/>(+ Custom Connector)"] -->|HTTPS Streamable HTTP<br/>OAuth 2.0 Bearer| B["Tailscale Funnel<br/>https://node.tailnet.ts.net"]
    B -->|127.0.0.1:8765| C["WSL2 FastMCP Server<br/>(systemd + 60s Watchdog)"]
    C --> D["WSL2 Local Workspace<br/>read / write / git / cargo / bash"]
    C -->|Tailscale SSH / SCP| E["Remote Tailnet Hosts<br/>OpenWrt / VPS / Homelab"]
```

## 内置 MCP 工具一览

| 工具名 | 作用 | Safe Mode | Unrestricted Mode |
|---|---|---|---|
| `list_dir` / `read_file` / `search_text` | 目录浏览、按行读文件、`rg/grep` 搜索 | 限 `WORKSPACE_ROOT` | 任意路径 |
| `write_file` / `replace_in_file` | 写入或精确局部替换文件 | 限 `WORKSPACE_ROOT` | 任意路径 |
| `git_cmd` | 执行 Git 命令 | 白名单子命令 | 无限制 |
| `run_dev_cmd` | 运行 `cargo`/`rustc`/`pytest`/`npm`/`go` 等 | 白名单工具 | 无限制 |
| `wsl_shell` | 在 WSL2 执行任意 `bash -lc` 命令 | 禁用 | 启用 |
| `tailscale_hosts` | 列出 `hosts.json` 别名与 Tailscale 状态 | 启用 | 启用 |
| `ssh_exec` / `scp_upload` / `scp_download` | 跨 Tailscale 主机执行命令与双向传文件 | 限 `hosts.json` 主机 | 任意主机 |

## 一键部署步骤

### 前置条件
1. **WSL2 已开启 `systemd`**（`/etc/wsl.conf` 包含 `[boot]\nsystemd=true`）。
2. **已登录 Tailscale 且开启 Funnel**（Tailscale Admin Console 中启用 HTTPS Certificates 与 Funnel ACL）。
3. **Gemini 网页端已开放自定义连接器**（访问 `https://gemini.google.com/customize/connectors` 可看到 **+ Custom**）。

### 1. 克隆并一键安装（在 WSL2 中执行）

```bash
git clone https://github.com/cqkking/gemini-wsl-mcp.git ~/gemini-wsl-mcp
cd ~/gemini-wsl-mcp

# 默认安全模式部署（可按需传入参数）：
bash install.sh --workspace /home/$USER/projects

# 如需放开完整 Shell 与多主机权限，加上 --unrestricted：
# bash install.sh --workspace /home/$USER/projects --unrestricted
```

脚本会自动完成：检查 `systemd` → 创建 `.venv` 安装依赖 → 探测 Tailscale 域名 → 生成随机 `OAUTH_CLIENT_ID` / `OAUTH_CLIENT_SECRET` / `ADMIN_PIN` → 注册 `systemd` 守护服务与 60 秒看门狗 → 开启 Tailscale Funnel（若 Tailscale 装在 WSL2 内）。

> **如果 Tailscale 安装在 Windows 宿主机（而非 WSL2 内）**：
> 1. 在 Windows PowerShell 中执行一次：`tailscale funnel --bg 8765`
> 2. 将生成的 `https://<你的节点>.<tailnet>.ts.net` 写入 `~/gemini-wsl-mcp/.env` 的 `PUBLIC_BASE_URL` 并执行 `sudo systemctl restart gemini-wsl-mcp`

### 2. 配置远程 Tailscale 主机别名（可选）

编辑 `~/gemini-wsl-mcp/hosts.json`：

```json
{
  "router": "my-router.tail12345.ts.net",
  "vps": "ubuntu@my-vps.tail12345.ts.net"
}
```

### 3. 开启 Windows 登录自启（可选但推荐）

以管理员身份在 Windows PowerShell 中运行：

```powershell
powershell -ExecutionPolicy Bypass -File \\wsl$\Ubuntu\home\<你的用户名>\gemini-wsl-mcp\enable-windows-autostart.ps1 -Distro Ubuntu
```

### 4. 在 Gemini 网页端绑定连接器

1. 打开 `https://gemini.google.com/customize/connectors` → 点击 **+ Custom**；
2. **MCP Server URL** 填入 `https://<你的节点>.<tailnet>.ts.net/mcp`；
3. 展开 **Additional settings（Show more）**，填入安装脚本输出的 `OAUTH_CLIENT_ID` 和 `OAUTH_CLIENT_SECRET`；
4. 点击 **Next** → 在跳转出的本地授权页输入 `ADMIN_PIN` 并点击 **Approve Access** → 返回 Gemini 确认连接。

连接完成后，在对话中 `@你的连接器名称` 即可开始自动化开发与运维。

## 常用运维与排错

```bash
# 查看服务状态与实时日志
sudo systemctl status gemini-wsl-mcp.service
journalctl -u gemini-wsl-mcp.service -f

# 查看看门狗定时器状态
systemctl list-timers | grep gemini-wsl-mcp

# 验证公网健康检查与 OAuth 元数据
curl -fsS https://<你的节点>.<tailnet>.ts.net/health
curl -fsS https://<你的节点>.<tailnet>.ts.net/.well-known/oauth-authorization-server

# 一键卸载 systemd 服务
bash ~/gemini-wsl-mcp/uninstall.sh
```

| 常见现象 | 原因与解决方法 |
|---|---|
| `502 Bad Gateway` | Funnel 通了但本地 8765 未监听，查看 `journalctl -u gemini-wsl-mcp -n 30` |
| `421 Misdirected Request` | `.env` 中的 `PUBLIC_BASE_URL` 未填或与实际 Funnel 域名不一致，修正后重启服务 |
| `ssh_exec` 报权限/超时 | 目标机开启了 Tailscale SSH Check 模式，在 WSL2 手动 `ssh` 过一次浏览器授权，或在 Tailscale ACL 中改为 `accept` |

## License

MIT
