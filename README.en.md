# gemini-wsl-mcp

<p align="center">
  <a href="README.md">简体中文</a> | <strong>English</strong>
</p>

Turn your **WSL2 / Linux VPS / ARM SBC** and remote **Tailscale / SSH hosts (OpenWrt routers, cloud VPSs, homelabs)** into a standard remote **MCP (Streamable HTTP + OAuth 2.0)** server that connects directly to the **Gemini Web & Mobile App** (`+ Custom` Connected App) — enabling automated coding, building, testing, and cross-host ops using your existing Gemini subscription quota with zero extra API billing.

> **Tailscale Funnel + Tailscale SSH is recommended first** (no public IP needed, automatic HTTPS certificates, zero port-forwarding, seamless multi-host SSH). **Tailscale is also completely optional** — on a VPS with your own domain or non-Tailscale networks, you can seamlessly use **Cloudflare Tunnel**, **Caddy / Nginx**, and **standard SSH** instead.

## Pain Points Solved (Especially for Windows Developers)

![Windows PowerShell Pain Points vs gemini-wsl-mcp Native Linux Loop](assets/pain-vs-value.en.svg)

Developing on Windows directly with Gemini Web / Desktop typically runs into three recurring bottlenecks:

1. **Modern build toolchains are Linux-native; PowerShell compatibility is painful**
   Core engineering toolchains (Rust/Cargo, Makefile/Justfile, POSIX shell scripts, cross-compilation/OpenWrt SDKs, GNU utilities, native C/C++/Python/Node builds) are designed for Linux. Running them in Windows PowerShell repeatedly triggers non-code failures: path separators, quote escaping, env syntax, command alias collisions, and CRLF line endings.
2. **Broken automated terminal loop on Windows**
   The Windows desktop/web local sandbox cannot attach `\\wsl$\...` UNC paths and struggles to sustain reliable autonomous `edit → build → test → read error → fix` loops in PowerShell, forcing developers back into manual copy-pasting.
3. **Wasted subscription quota & developer focus**
   Every extra turn spent fighting PowerShell syntax, environment mismatches, or pasting logs burns Gemini quota and context window instead of solving real engineering problems.

**What changes with `gemini-wsl-mcp`**:
- **Native Linux toolchain**: File operations, builds, and tests run natively inside WSL2 / Linux Bash, eliminating environment and shell compatibility noise.
- **True end-to-end closed loop**: Gemini searches, edits, compiles, runs tests, and verifies remote deployments autonomously without manual relay.
- **Save quota, time, and focus**: Spend every Gemini turn on architecture and real code instead of wrestling with PowerShell.

## Key Features & Advantages

- **Reuse your Gemini Web/Mobile subscription quota**: Connects via Gemini's native `+ Custom` connector with zero pay-as-you-go API charges.
- **Tailscale-first, cross-platform flexible**:
  - Runs on **Windows WSL2**, **Linux VPSs**, or **ARM SBCs**;
  - Prefers **Tailscale Funnel** for one-command HTTPS exposure, while shipping ready-to-use templates for **Cloudflare Tunnel**, **Caddy**, and **Nginx**;
  - Built-in `ssh_exec`, `scp_upload`, and `scp_download` work with both **Tailscale SSH** and **standard SSH (including custom ports)** via `hosts.json`.
- **Auto-start, self-healing & zero-reauth restarts**:
  - Uses `stateless_http=True` MCP transport plus disk-persisted OAuth tokens (`chmod 600`), so crashes or restarts never break Gemini's session or force re-authentication.
  - `systemd` (`Restart=always`, `StartLimitIntervalSec=0`) + 60-second `/health` watchdog timer (restarts hung processes & restores Funnel mapping) + optional Windows logon task to boot WSL2 automatically.
- **Dual security modes**:
  - **Safe Mode (default)**: Enforces `WORKSPACE_ROOT` path jail, allowlisted dev/git commands, and `hosts.json` SSH allowlist.
  - **Unrestricted Mode (`UNRESTRICTED_MODE=true`)**: Enables arbitrary `wsl_shell` (`bash -lc`), arbitrary paths, and unrestricted SSH/SCP.
- **Battle-tested fixes baked in**: Pins `mcp>=1.9.0,<2`, configures `TransportSecuritySettings` (`PUBLIC_BASE_URL` + `EXTRA_ALLOWED_HOSTS`) to prevent `421 Misdirected Request`, and implements full RFC 9728 / RFC 8414 OAuth discovery + PKCE `S256` + Admin PIN consent page.

## Architecture

```mermaid
flowchart LR
    A["Gemini Web / Mobile App<br/>+ Custom Connector"] -->|"HTTPS Streamable HTTP<br/>OAuth 2.0 Bearer"| B["HTTPS Ingress<br/>Tailscale Funnel (Recommended)<br/>or Cloudflare Tunnel / Caddy / Nginx"]
    B -->|"127.0.0.1:8765"| C["Remote MCP Server<br/>WSL2 / Linux VPS / ARM SBC<br/>systemd + 60s Watchdog"]
    C --> D["Local Dev Environment<br/>read / write / git / cargo / bash"]
    C -->|"Tailscale SSH (Recommended)<br/>or Standard SSH / SCP"| E["Remote Targets<br/>OpenWrt Router / VPS / Homelab"]
```

## HTTPS Exposure Options (Tailscale Recommended)

| Method | Best For | Requirements | Reference |
|---|---|---|---|
| **Tailscale Funnel (Recommended)** | Personal PC / WSL2 / multi-device Tailnet, zero public IP or TLS setup | Tailscale + Funnel ACL | `install.sh` (auto-detected) or `--install-tailscale` |
| **Cloudflare Tunnel (Optional)** | No public IP (WSL2 / home lab / CGNAT) without Tailscale | `cloudflared` | [`deploy/cloudflared-quickstart.md`](deploy/cloudflared-quickstart.md) |
| **Caddy / Nginx Reverse Proxy (Optional)** | **Linux VPS** with a public IP and custom domain | Domain + port 443 | [`deploy/Caddyfile.example`](deploy/Caddyfile.example), [`deploy/nginx.conf.example`](deploy/nginx.conf.example) |

## Built-in MCP Tools

| Tool | Purpose | Safe Mode | Unrestricted Mode |
|---|---|---|---|
| `list_dir` / `read_file` / `search_text` | Browse directories, read line slices, search with `rg`/`grep` | `WORKSPACE_ROOT` only | Any path |
| `write_file` / `replace_in_file` | Create/overwrite files or perform exact replacements | `WORKSPACE_ROOT` only | Any path |
| `git_cmd` | Run Git subcommands | Allowlisted subcommands | Unrestricted |
| `run_dev_cmd` | Run `cargo`, `rustc`, `pytest`, `npm`, `make`, `just`, `go`, etc. | Allowlisted tools | Unrestricted |
| `wsl_shell` | Execute arbitrary `bash -lc` commands | Disabled | Enabled |
| `list_hosts` | List `hosts.json` SSH aliases (+ Tailscale status if installed) | Enabled | Enabled |
| `ssh_exec` / `scp_upload` / `scp_download` | Remote SSH execution & bidirectional SCP (custom `port` supported) | `hosts.json` only | Any host |

## Quickstart Deployment

### 1. Clone & install (WSL2 or any systemd Linux)

```bash
git clone https://github.com/cqkking/gemini-wsl-mcp.git ~/gemini-wsl-mcp
cd ~/gemini-wsl-mcp
```

Pick the command that matches your environment:

```bash
# Option A (Recommended): WSL2 / Linux with Tailscale already installed (auto-configures Funnel)
bash install.sh --workspace /home/$USER/projects

# Option B: Auto-install Tailscale and enable Unrestricted Mode
bash install.sh --workspace /home/$USER/projects --install-tailscale --unrestricted

# Option C: Linux VPS without Tailscale (pair with Caddy / Nginx / Cloudflare Tunnel)
bash install.sh --workspace /home/$USER/projects --tunnel none --public-url https://mcp.example.com
```

> **WSL2 users running Tailscale on Windows**: If `tailscale` CLI is not inside WSL2, `install.sh` skips Funnel cleanly. Just run `tailscale funnel --bg 8765` once in Windows PowerShell, set `PUBLIC_BASE_URL=https://<node>.<tailnet>.ts.net` in `~/gemini-wsl-mcp/.env`, and run `sudo systemctl restart gemini-wsl-mcp`.

### 2. Configure remote SSH aliases (optional)

Edit `~/gemini-wsl-mcp/hosts.json` (supports Tailscale `*.ts.net`, standard `user@ip`, and custom SSH ports):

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

### 3. Enable Windows logon auto-start (WSL2 optional)

Run once in an Administrator Windows PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File \\wsl$\Ubuntu\home\<your-user>\gemini-wsl-mcp\enable-windows-autostart.ps1 -Distro Ubuntu
```

### 4. Connect in Gemini Web App

1. Open `https://gemini.google.com/customize/connectors` and click **+ Custom**;
2. Enter `https://<your-public-domain>/mcp` as the **MCP Server URL**;
3. Expand **Additional settings (Show more)** and paste `OAUTH_CLIENT_ID` and `OAUTH_CLIENT_SECRET` printed by `install.sh`;
4. Click **Next** → enter your `ADMIN_PIN` on the approval page → click **Approve Access** → confirm **Connect** in Gemini.

## Operations & Troubleshooting

```bash
# Service status & live logs
sudo systemctl status gemini-wsl-mcp.service
journalctl -u gemini-wsl-mcp.service -f

# Watchdog timer status
systemctl list-timers | grep gemini-wsl-mcp

# Verify public health & OAuth metadata
curl -fsS https://<your-public-domain>/health
curl -fsS https://<your-public-domain>/.well-known/oauth-authorization-server

# Uninstall systemd units
bash ~/gemini-wsl-mcp/uninstall.sh
```

| Symptom | Cause & Fix |
|---|---|
| `502 Bad Gateway` | Ingress reached host but port 8765 isn't listening — check `journalctl -u gemini-wsl-mcp -n 30` |
| `421 Misdirected Request` | `PUBLIC_BASE_URL` (or `EXTRA_ALLOWED_HOSTS`) in `.env` doesn't match the public hostname; fix and restart |
| Stalled streaming behind Nginx | Ensure `proxy_buffering off;` is set (see `deploy/nginx.conf.example`) |
| `ssh_exec` auth/timeout error | For Tailscale SSH Check mode, run one interactive `ssh` in terminal (or switch ACL to `accept`); for standard SSH, configure SSH key auth |

## License

MIT
