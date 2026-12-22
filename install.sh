#!/usr/bin/env bash
set -euo pipefail

# One-click installer for Gemini Remote MCP Bridge (WSL2 / Linux VPS / ARM SBC)
# Tailscale is OPTIONAL — works with Tailscale Funnel, Cloudflare Tunnel, Caddy, or Nginx.
#
# Usage:
#   bash install.sh [OPTIONS]
# Options:
#   --workspace DIR         Default workspace path (default: $HOME)
#   --port PORT             Local listen port (default: 8765)
#   --public-url URL        Public HTTPS origin (e.g. https://mcp.example.com)
#   --tunnel MODE           auto | tailscale | none (default: auto)
#   --install-tailscale     Optional: install Tailscale CLI before configuring Funnel
#   --unrestricted          Enable UNRESTRICTED_MODE=true (full bash & SSH/SCP)

SERVICE_NAME="gemini-wsl-mcp"
INSTALL_DIR="${HOME}/${SERVICE_NAME}"
RUN_USER="${USER}"
PORT=8765
WORKSPACE="${HOME}"
PUBLIC_URL=""
TUNNEL_ARG="auto"
INSTALL_TAILSCALE="false"
UNRESTRICTED="false"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --workspace)         WORKSPACE="$2"; shift 2 ;;
        --port)              PORT="$2"; shift 2 ;;
        --public-url)        PUBLIC_URL="${2%/}"; shift 2 ;;
        --tunnel)            TUNNEL_ARG="$2"; shift 2 ;;
        --install-tailscale) INSTALL_TAILSCALE="true"; TUNNEL_ARG="tailscale"; shift 1 ;;
        --unrestricted)      UNRESTRICTED="true"; shift 1 ;;
        -h|--help)
            sed -n '3,14p' "$0"
            exit 0
            ;;
        *)
            echo "Unknown argument: $1"
            exit 1
            ;;
    esac
done

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
sed -i 's/\r$//' "${SCRIPT_DIR}"/*.sh "${SCRIPT_DIR}"/*.py "${SCRIPT_DIR}"/requirements.txt 2>/dev/null || true

echo "=== 1. Checking systemd ==="
if [ ! -d /run/systemd/system ]; then
    echo "ERROR: systemd is NOT running on this host."
    if grep -qi microsoft /proc/version 2>/dev/null; then
        echo "WSL2 hint: enable systemd, then run 'wsl --shutdown' in Windows PowerShell and reopen WSL2:"
        echo '  printf "[boot]\nsystemd=true\n" | sudo tee /etc/wsl.conf'
    else
        echo "You can still run manually without systemd: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/python server.py"
    fi
    exit 1
fi

if [ "${INSTALL_TAILSCALE}" = "true" ] && ! command -v tailscale >/dev/null 2>&1; then
    echo "=== Optional: Installing Tailscale ==="
    curl -fsSL https://tailscale.com/install.sh | sh
    echo "NOTE: Run 'sudo tailscale up' (or 'sudo tailscale up --ssh') after installation to authenticate this node."
fi

echo "=== 2. Preparing ${INSTALL_DIR} ==="
mkdir -p "${INSTALL_DIR}"
if [ "${SCRIPT_DIR}" != "${INSTALL_DIR}" ]; then
    cp -f "${SCRIPT_DIR}/server.py" "${SCRIPT_DIR}/requirements.txt" "${SCRIPT_DIR}/watchdog.sh" "${SCRIPT_DIR}/uninstall.sh" "${INSTALL_DIR}/"
    [ -f "${INSTALL_DIR}/hosts.json" ] || cp -f "${SCRIPT_DIR}/hosts.example.json" "${INSTALL_DIR}/hosts.json"
fi
chmod +x "${INSTALL_DIR}/watchdog.sh" "${INSTALL_DIR}/uninstall.sh"

echo "=== 3. Creating Python venv & installing dependencies ==="
if ! command -v python3 >/dev/null 2>&1; then
    sudo apt-get update && sudo apt-get install -y python3 python3-venv python3-pip
fi
python3 -m venv "${INSTALL_DIR}/.venv"
"${INSTALL_DIR}/.venv/bin/pip" install --upgrade pip
"${INSTALL_DIR}/.venv/bin/pip" install -r "${INSTALL_DIR}/requirements.txt"

echo "=== 4. Determining HTTPS tunnel mode (Tailscale is optional) ==="
TUNNEL_MODE="none"
if [ "${TUNNEL_ARG}" = "tailscale" ] || { [ "${TUNNEL_ARG}" = "auto" ] && command -v tailscale >/dev/null 2>&1; }; then
    TUNNEL_MODE="tailscale"
    if [ -z "${PUBLIC_URL}" ] && command -v tailscale >/dev/null 2>&1; then
        TS_DNS="$(tailscale status --json 2>/dev/null | python3 -c "import sys,json; d=json.load(sys.stdin); print((d.get('Self',{}).get('DNSName') or '').rstrip('.'))" || true)"
        if [ -n "${TS_DNS}" ]; then
            PUBLIC_URL="https://${TS_DNS}"
        fi
    fi
fi

if [ -z "${PUBLIC_URL}" ] && [ -t 0 ]; then
    read -r -p "Enter your public HTTPS origin (e.g. https://mcp.example.com or https://node.tailnet.ts.net) [leave blank to set in .env later]: " INPUT_URL
    PUBLIC_URL="${INPUT_URL%/}"
fi

echo "=== 5. Generating .env (preserving existing credentials if present) ==="
if [ ! -f "${INSTALL_DIR}/.env" ]; then
    CLIENT_ID="wsl-mcp-$(python3 -c 'import secrets; print(secrets.token_hex(8))')"
    CLIENT_SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
    ADMIN_PIN="$(python3 -c 'import secrets; print(secrets.token_hex(6))')"
    cat > "${INSTALL_DIR}/.env" <<INNER_EOF
MCP_HOST=127.0.0.1
MCP_PORT=${PORT}
PUBLIC_BASE_URL=${PUBLIC_URL}
EXTRA_ALLOWED_HOSTS=
TUNNEL_MODE=${TUNNEL_MODE}
WORKSPACE_ROOT=${WORKSPACE}
UNRESTRICTED_MODE=${UNRESTRICTED}
OAUTH_CLIENT_ID=${CLIENT_ID}
OAUTH_CLIENT_SECRET=${CLIENT_SECRET}
ADMIN_PIN=${ADMIN_PIN}
ALLOWED_REDIRECT_URI=
INNER_EOF
    chmod 600 "${INSTALL_DIR}/.env"
    echo "Generated new credentials in ${INSTALL_DIR}/.env"
else
    echo "Keeping existing ${INSTALL_DIR}/.env"
fi

echo "=== 6. Installing systemd service (auto-start + crash recovery) ==="
sudo tee "/etc/systemd/system/${SERVICE_NAME}.service" >/dev/null <<INNER_EOF
[Unit]
Description=Gemini Remote MCP Server (WSL2 / Linux)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${RUN_USER}
WorkingDirectory=${INSTALL_DIR}
EnvironmentFile=${INSTALL_DIR}/.env
ExecStart=${INSTALL_DIR}/.venv/bin/python ${INSTALL_DIR}/server.py
Restart=always
RestartSec=3
StartLimitIntervalSec=0
MemoryMax=2G
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
INNER_EOF

echo "=== 7. Installing 60s health-check watchdog timer ==="
sudo tee "/etc/systemd/system/${SERVICE_NAME}-watchdog.service" >/dev/null <<INNER_EOF
[Unit]
Description=Watchdog for Gemini Remote MCP Server

[Service]
Type=oneshot
EnvironmentFile=${INSTALL_DIR}/.env
ExecStart=${INSTALL_DIR}/watchdog.sh
INNER_EOF

sudo tee "/etc/systemd/system/${SERVICE_NAME}-watchdog.timer" >/dev/null <<INNER_EOF
[Unit]
Description=Run Gemini Remote MCP watchdog every 60 seconds

[Timer]
OnBootSec=45s
OnUnitActiveSec=60s
Unit=${SERVICE_NAME}-watchdog.service

[Install]
WantedBy=timers.target
INNER_EOF

sudo systemctl daemon-reload
sudo systemctl enable --now "${SERVICE_NAME}.service"
sudo systemctl enable --now "${SERVICE_NAME}-watchdog.timer"

echo "=== 8. Optional HTTPS exposure ==="
if [ "${TUNNEL_MODE}" = "tailscale" ] && command -v tailscale >/dev/null 2>&1; then
    sudo tailscale funnel --bg "${PORT}" || echo "WARN: 'tailscale funnel --bg ${PORT}' failed — ensure Funnel is enabled in Tailscale Admin ACLs."
else
    echo "Tailscale Funnel skipped (TUNNEL_MODE=${TUNNEL_MODE}). Expose http://127.0.0.1:${PORT} via one of:"
    echo "  - VPS reverse proxy: see deploy/Caddyfile.example or deploy/nginx.conf.example"
    echo "  - Cloudflare Tunnel: see deploy/cloudflared-quickstart.md"
    echo "  - Windows Tailscale: run 'tailscale funnel --bg ${PORT}' in Windows PowerShell"
fi

FINAL_URL="$(grep '^PUBLIC_BASE_URL=' "${INSTALL_DIR}/.env" | cut -d= -f2-)"
echo ""
echo "================================================================"
echo "Deployment complete! Paste these into Gemini '+ Custom' Connector:"
echo "----------------------------------------------------------------"
echo "MCP Server URL:      ${FINAL_URL:-https://<your-public-https-domain>}/mcp"
grep -E '^(OAUTH_CLIENT_ID|OAUTH_CLIENT_SECRET|ADMIN_PIN|TUNNEL_MODE|UNRESTRICTED_MODE|WORKSPACE_ROOT)=' "${INSTALL_DIR}/.env"
echo "----------------------------------------------------------------"
echo "Status: sudo systemctl status ${SERVICE_NAME}.service"
echo "Logs:   journalctl -u ${SERVICE_NAME}.service -f"
echo "Hosts:  Edit ${INSTALL_DIR}/hosts.json to add SSH/Tailscale host aliases"
echo "================================================================"
