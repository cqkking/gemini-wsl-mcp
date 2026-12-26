<div align="center">

# gemini-wsl-mcp

**Born for Gemini Web & Mobile, built on standard MCP (Streamable HTTP + OAuth 2.0 PKCE + `--stdio`) — connect Gemini, Claude, ChatGPT, and Cursor directly to WSL2, Linux VPS, and OpenWrt routers.**

<p>
  <strong>English</strong> | <a href="README.zh-CN.md">简体中文</a>
</p>

<p>
  <a href="https://github.com/cqkking/gemini-wsl-mcp/actions/workflows/ci.yml"><img src="https://github.com/cqkking/gemini-wsl-mcp/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://glama.ai/mcp/servers/cqkking/gemini-wsl-mcp"><img src="https://glama.ai/mcp/servers/cqkking/gemini-wsl-mcp/badges/score.svg" alt="Glama MCP Score" height="20" /></a>
  <a href="https://mcpservers.org/servers/cqkking/gemini-wsl-mcp"><img src="https://mcpservers.org/badge.svg" alt="Listed on mcpservers.org" height="20" /></a>
  <a href="https://m8ven.ai/mcp/cqkking-gemini-wsl-mcp-umq86y?s=readme"><img src="https://m8ven.ai/badge/mcp/cqkking-gemini-wsl-mcp-umq86y?v=1515aa32af99dd56370972e981731969" alt="M8ven Score" height="20" /></a>
  <a href="https://github.com/cqkking/gemini-wsl-mcp/releases/latest"><img src="https://img.shields.io/github/v/release/cqkking/gemini-wsl-mcp?color=10B981" alt="Latest Release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white" alt="Python 3.10+" />
</p>

<p>
  <a href="#client-compatibility">Clients</a> ·
  <a href="#workflow-demo">Workflow Demo</a> ·
  <a href="#3-step-quickstart">3-Step Setup</a> ·
  <a href="#architecture--highlights">Architecture</a> ·
  <a href="#security-by-design">Security</a> ·
  <a href="#faq">FAQ</a>
</p>

</div>

![Windows PowerShell Pain Points vs gemini-wsl-mcp Native Linux Loop](assets/pain-vs-value.en.svg)

> **Why use this?**
> - **Native Linux dev loop on Windows**: Run `cargo`, `pytest`, `npm`, `go`, and POSIX scripts directly inside WSL2 — no PowerShell escaping bugs or copy-paste debugging.
> - **Remote & mobile control**: Keep your PC or Linux server awake and run builds or manage OpenWrt routers / VPS nodes over SSH from your phone.
> - **Standard MCP + defense in depth**: Supports OAuth 2.0 PKCE + RFC 7591 DCR, Safe Mode path/secret isolation, and zero-clone `uvx --stdio`.

---

## Client Compatibility

Started to solve the **Gemini Desktop / Web / Mobile** WSL2 dev loop without extra API fees, and engineered on standard MCP so you can reuse the exact same bridge across all major AI clients:

| Client | Transport | Auth | Setup |
| --- | --- | --- | --- |
| **Gemini Web & Mobile** | Remote `Streamable HTTP` | OAuth 2.0 PKCE + `ADMIN_PIN` | Native `+ Custom` connector (existing subscription, $0 extra API cost) |
| **Claude Desktop / Cursor / Claude Code** | Local `--stdio` (or `mcp-remote`) | Local process / OAuth 2.0 | One-command `uvx --from git+https://github.com/cqkking/gemini-wsl-mcp gemini-wsl-mcp --stdio` |
| **Claude Web & Mobile / ChatGPT Connectors** | Remote `Streamable HTTP` | OAuth 2.0 PKCE + `ADMIN_PIN` | Standard remote MCP connector URL (`https://<your-domain>/mcp`) |

---

## Workflow Demo

> 🎬 **Watch the 71s Video Demo**: [Control WSL2, Linux & OpenWrt from Gemini Mobile (YouTube Shorts)](https://youtube.com/shorts/NpiTuVRK3Ys)

<p align="center">
  <img src="assets/demo.gif" alt="gemini-wsl-mcp 12s Workflow Overview" width="360" />
</p>

Once connected, send a single prompt from **Gemini Web or Mobile** to run an end-to-end cross-host loop:

```text
You: @Wsl2 Run cargo test, fix any failing test, then deploy the binary to router and check its logs.

Gemini autonomously executes:
  1. run_dev_cmd(tool="cargo", args=["test"])            → Captures exact compiler/test failure
  2. read_file(rel_path="src/...")                       → Inspects relevant source lines
  3. replace_in_file(rel_path="src/...", ...)            → Applies targeted patch
  4. run_dev_cmd(tool="cargo", args=["test"])            → All tests pass (exit_code: 0)
  5. scp_upload(local_path="target/...", host="router")  → Uploads artifact to OpenWrt router
  6. ssh_exec(host="router", command="logread | tail")   → Verifies remote service health
```

---

## Architecture & Highlights

```mermaid
flowchart LR
    A["Gemini Web/Mobile · Claude<br/>ChatGPT Connectors · Cursor"] -->|"HTTPS Streamable HTTP<br/>OAuth 2.0 PKCE + DCR"| B["HTTPS Ingress<br/>Tailscale Funnel (Recommended)<br/>or Cloudflare Tunnel / Caddy / Nginx"]
    B -->|"127.0.0.1:8765"| C["Remote MCP Server<br/>WSL2 / Linux VPS / ARM SBC<br/>systemd + 60s Watchdog"]
    C --> D["Local Dev Environment<br/>read / write / git / cargo / bash"]
    C -->|"Tailscale SSH (Recommended)<br/>or Standard SSH / SCP"| E["Remote Targets<br/>OpenWrt Router / VPS / Homelab"]
```

- **Tailscale-first, platform-agnostic**: Prefers **Tailscale Funnel + Tailscale SSH** (no public IP, automatic HTTPS, zero port-forwarding), while also supporting **Cloudflare Tunnel**, **Caddy / Nginx**, and **standard SSH (custom ports)** on WSL2, Linux VPSs, or ARM SBCs.
- **Self-healing with zero-reauth restarts**:
  - `stateless_http=True` MCP + disk-persisted OAuth tokens (`chmod 600`) mean Gemini's very next tool call succeeds after a crash or reboot with **no re-authentication**;
  - `systemd` (`Restart=always`, `StartLimitIntervalSec=0`, `MemoryMax=2G`) + 60-second `/health` watchdog timer that restarts hung processes and restores Funnel mappings.
- **Real-world gotchas already fixed**: Pins `mcp>=1.9.0,<2`, configures `TransportSecuritySettings` to prevent `421 Misdirected Request`, and implements full RFC 9728 / RFC 8414 discovery + RFC 7591 DCR + PKCE `S256`.

<details>
<summary><strong>View all 12 built-in MCP tools & permission matrix</strong></summary>

| Tool | Purpose | Safe Mode (Default) | Unrestricted Mode |
|---|---|---|---|
| `list_dir` / `read_file` / `search_text` | Browse dirs, read line slices, search via `rg`/`grep` | `WORKSPACE_ROOT` (sensitive paths blocked) | Any path |
| `write_file` / `replace_in_file` | Create/overwrite files or apply exact replacements | `WORKSPACE_ROOT` (sensitive paths blocked) | Any path |
| `git_cmd` | Run Git subcommands | Allowlisted subcommands | Unrestricted |
| `run_dev_cmd` | Run `cargo`, `rustc`, `pytest`, `npm`, `make`, `go`, etc. | Allowlisted tools | Unrestricted |
| `wsl_shell` | Execute arbitrary `bash -lc` commands | Disabled | Enabled |
| `list_hosts` | List `hosts.json` SSH aliases (+ Tailscale status if present) | Enabled | Enabled |
| `ssh_exec` / `scp_upload` / `scp_download` | Cross-host SSH & bidirectional SCP (custom `port` supported) | `hosts.json` only | Any host |

</details>

---

## 3-Step Quickstart

### Option A: 10-Second Local Tryout (`uvx`, zero clone)

For **Claude Desktop, Cursor, or Claude Code**, add this to your MCP client config (no repo clone or venv setup needed):

```json
{
  "mcpServers": {
    "wsl2": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/cqkking/gemini-wsl-mcp", "gemini-wsl-mcp", "--stdio"],
      "env": { "WORKSPACE_ROOT": "/home/<user>/projects", "UNRESTRICTED_MODE": "false" }
    }
  }
}
```

### Option B: Remote Self-Hosting (Gemini Web/Mobile, Claude Web & ChatGPT)

> **Prerequisites**: `systemd` enabled in WSL2/Linux; **+ Custom** visible in [Gemini Connected Apps](https://gemini.google.com/customize/connectors) (or Remote MCP enabled in Claude / ChatGPT).

#### Step 1: Clone & install (Tailscale recommended)

```bash
git clone https://github.com/cqkking/gemini-wsl-mcp.git ~/gemini-wsl-mcp
cd ~/gemini-wsl-mcp

# Safe Mode (auto-detects Tailscale and enables Funnel):
bash install.sh --workspace /home/$USER/projects

# Optional: enable full bash/SSH (--unrestricted) or auto-install Tailscale (--install-tailscale):
# bash install.sh --workspace /home/$USER/projects --unrestricted
```

The installer sets up the Python venv, generates strong random credentials, registers `systemd` + the 60s watchdog, and prints your connection credentials.

#### Step 2: Connect in Gemini Web App (or Claude / ChatGPT)

1. Open `https://gemini.google.com/customize/connectors` → click **+ Custom**;
2. Set **MCP Server URL** to `https://<your-public-domain>/mcp`;
3. Expand **Additional settings (Show more)** and paste `OAUTH_CLIENT_ID` and `OAUTH_CLIENT_SECRET`;
4. Click **Next** → enter your `ADMIN_PIN` on the approval page → click **Approve Access** → confirm **Connect**.

#### Step 3: Start building

Mention `@YourConnectorName` in any Gemini Web or Mobile chat to drive your WSL2 workspace and remote hosts.

---

### Advanced Options (Click to Expand)

<details>
<summary><strong>1. Tailscale installed on Windows host (not inside WSL2)</strong></summary>

WSL2 automatically forwards `127.0.0.1:8765` to Windows `localhost:8765`:
1. Run once in Windows PowerShell: `tailscale funnel --bg 8765`
2. Put the resulting `https://<node>.<tailnet>.ts.net` into `PUBLIC_BASE_URL` in `~/gemini-wsl-mcp/.env`
3. Restart in WSL2: `sudo systemctl restart gemini-wsl-mcp`

</details>

<details>
<summary><strong>2. Without Tailscale: Linux VPS (Caddy / Nginx) or Cloudflare Tunnel</strong></summary>

Install with `--tunnel none` and your public HTTPS origin:
```bash
bash install.sh --workspace /home/$USER/projects --tunnel none --public-url https://mcp.example.com
```

| Method | Best For | Template |
|---|---|---|
| **Tailscale Funnel (Recommended)** | WSL2 / personal PC / multi-device Tailnet, zero public IP | Auto-configured by `install.sh` |
| **Cloudflare Tunnel** | No public IP / home lab / CGNAT without Tailscale | [`deploy/cloudflared-quickstart.md`](deploy/cloudflared-quickstart.md) |
| **Caddy / Nginx Reverse Proxy** | Linux VPS with public IP & custom domain | [`deploy/Caddyfile.example`](deploy/Caddyfile.example), [`deploy/nginx.conf.example`](deploy/nginx.conf.example) |

</details>

<details>
<summary><strong>3. Configure remote SSH host aliases (OpenWrt / VPS / custom ports)</strong></summary>

Edit `~/gemini-wsl-mcp/hosts.json` (supports both Tailscale `*.ts.net` and standard SSH):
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
<summary><strong>4. Auto-start WSL2 on Windows logon</strong></summary>

Run once in an Administrator Windows PowerShell:
```powershell
powershell -ExecutionPolicy Bypass -File \\wsl$\Ubuntu\home\<your-user>\gemini-wsl-mcp\enable-windows-autostart.ps1 -Distro Ubuntu
```

</details>

<details>
<summary><strong>4b. Multi-Client Setup (Claude Desktop, Cursor, ChatGPT Connectors & Local Stdio)</strong></summary>

`gemini-wsl-mcp` speaks standard **MCP Streamable HTTP** and **`--stdio`**, so it works across major MCP clients beyond Gemini:

- **ChatGPT Connectors / Claude Web (Remote MCP)**: Add `https://<your-public-domain>/mcp` as a custom remote MCP connector and complete the OAuth 2.0 + PKCE + `ADMIN_PIN` flow.
- **Claude Desktop / Cursor / Claude Code (zero-clone via `uvx`)**:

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
        "WORKSPACE_ROOT": "/home/<user>/dev",
        "UNRESTRICTED_MODE": "false"
      }
    }
  }
}
```

- **Any stdio-only MCP client connecting to your remote HTTPS endpoint (via `mcp-remote`)**:

```json
{
  "mcpServers": {
    "wsl2-remote": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://<your-public-domain>/mcp"]
    }
  }
}
```

</details>

<details>
<summary><strong>5. Operations & Troubleshooting</strong></summary>

```bash
sudo systemctl status gemini-wsl-mcp.service          # Service status
journalctl -u gemini-wsl-mcp.service -f               # Live logs
systemctl list-timers | grep gemini-wsl-mcp           # Watchdog timer
curl -fsS https://<your-public-domain>/health         # Public health probe
bash ~/gemini-wsl-mcp/uninstall.sh                    # Uninstall systemd units
```

| Symptom | Cause & Fix |
|---|---|
| `502 Bad Gateway` | Ingress reached host but port 8765 isn't listening — check `journalctl -u gemini-wsl-mcp -n 30` |
| `421 Misdirected Request` | `PUBLIC_BASE_URL` (or `EXTRA_ALLOWED_HOSTS`) in `.env` doesn't match the public domain; fix and restart |
| Stalled streaming behind Nginx | Ensure `proxy_buffering off;` is enabled (see `deploy/nginx.conf.example`) |
| `ssh_exec` auth/timeout error | For Tailscale SSH Check mode, run one interactive `ssh` (or set ACL to `accept`); for standard SSH, set up key auth |

</details>

---

## Security by Design

Exposing a local dev environment over HTTPS demands defense in depth. Five layers are built in by default:

1. **Mandatory OAuth 2.0 + PKCE `S256` + RFC 7591 DCR + Admin PIN**: `/mcp` rejects all unauthenticated requests; both static Gemini credentials and dynamically registered clients (Claude, ChatGPT, `mcp-remote`) enforce allowlisted redirect URIs, PKCE `S256`, and human `ADMIN_PIN` approval on consent.
2. **Safe Mode least-privilege & secret guard**: File, search (`rg`/`grep`), command `cwd`, and SCP tools enforce `WORKSPACE_ROOT` containment and automatically block sensitive paths (`.ssh`, `.aws`, `.gnupg`, `.env*`, `*.key`, `*.pem`, `*.p12`, `tokens.json`; template files like `.env.example` remain readable). Commands run via `subprocess(..., shell=False)` with explicit allowlists.
3. **Locked-down local credentials**: Both `.env` and persisted OAuth tokens (`~/.config/gemini-wsl-mcp/tokens.json`) are created with `chmod 600` and excluded via `.gitignore`.
4. **DNS Rebinding protection**: `TransportSecuritySettings` restricts accepted `Host` headers to `localhost`, `PUBLIC_BASE_URL`, and `EXTRA_ALLOWED_HOSTS`.
5. **Network-layer Tailscale SSH ACL isolation (Recommended)**: To prevent prompt injection from pivoting laterally across your tailnet, tag your WSL2 bridge node (`tag:mcp-bridge`) and restrict its Tailscale SSH ACL to explicit target tags and non-root users only. See [SECURITY.md](SECURITY.md) for the full hardening checklist and vulnerability reporting policy.

<details>
<summary><strong>Example: Minimal Tailscale SSH ACL Policy (Least Privilege)</strong></summary>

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

## FAQ

**Q: Does this incur extra Gemini API charges?**
No. It connects via Gemini's native `+ Custom` connector and uses your existing Gemini Web/Mobile subscription (e.g. Google AI Pro / Ultra) — no Gemini API key needed.

**Q: Will rebooting Windows/WSL2 or restarting the service break Gemini's OAuth session?**
No. Stateless HTTP transport (`stateless_http=True`) plus disk-persisted OAuth tokens mean Gemini resumes seamlessly as soon as `systemd` brings the service back up.

**Q: Can I deploy this without Tailscale?**
Yes. Tailscale is recommended first, not required. Use `deploy/Caddyfile.example` or `deploy/nginx.conf.example` on a VPS, or `deploy/cloudflared-quickstart.md` behind NAT.

**Q: When should I switch from Safe Mode to Unrestricted Mode?**
Keep default **Safe Mode** for bounded project work; set `UNRESTRICTED_MODE=true` in `.env` and restart only on a dedicated personal machine where you want full `bash -lc` and multi-host SSH freedom.

## License

[MIT](LICENSE)
