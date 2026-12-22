#!/usr/bin/env bash
set -euo pipefail

# One-click installer for Gemini WSL2 Remote MCP Bridge
# Usage:
#   bash install.sh [--workspace /path/to/repo] [--port 8765] [--public-url https://node.tailnet.ts.net] [--unrestricted]

SERVICE_NAME="gemini-wsl-mcp"
INSTALL_DIR="${HOME}/${SERVICE_NAME}"
RUN_USER="${USER}"
PORT=8765
WORKSPACE="${HOME}"
PUBLIC_URL=""
UNRESTRICTED="false"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --workspace)    WORKSPACE="$2"; shift 2 ;;
        --port)         PORT="$2"; shift 2 ;;
        --public-url)   PUBLIC_URL="${2%/}"; shift 2 ;;
        --unrestricted) UNRESTRICTED="true"; shift 1 ;;
        -h|--help)
            echo "Usage: bash install.sh [--workspace DIR] [--port PORT] [--public-url https://...ts.net] [--unrestricted]"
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

echo "=== 1. Checking WSL2 systemd ==="
if [ ! -d /run/systemd/system ]; then
    echo "ERROR: systemd is NOT enabled in this WSL2 distro."
    echo "Run the following, then run 'wsl --shutdown' in Windows PowerShell and reopen WSL2:"
    echo '  printf "[boot]\nsystemd=true\n" | sudo tee /etc/wsl.conf'
    exit 1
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

echo "=== 4. Detecting Tailscale HTTPS hostname ==="
if [ -z "${PUBLIC_URL}" ] && command -v tailscale >/dev/null 2>&1; then
    TS_DNS="$(tailscale status --json 2>/dev/null | python3 -c "import sys,json; d=json.load(sys.stdin); print((d.get('Self',{}).get('DNSName') or '').rstrip('.'))" || true)"
    if [ -n "${TS_DNS}" ]; then
        PUBLIC_URL="https://${TS_DNS}"
    fi
fi

if [ -z "${PUBLIC_URL}" ]; then
    echo "NOTE: Could not auto-detect Tailscale DNSName inside WSL2 (normal if Tailscale is installed on Windows)."
    if [ -t 0 ]; then
        read -r -p "Enter your Tailscale Funnel HTTPS URL (e.g. https://my-pc.tail1234.ts.net) or leave blank to edit .env later: " INPUT_URL
        PUBLIC_URL="${INPUT_URL%/}"
    fi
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
Description=Gemini WSL2 Remote MCP Server
After=network-online.target tailscaled.service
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
Description=Watchdog for Gemini WSL2 MCP Server & Tailscale Funnel

[Service]
Type=oneshot
EnvironmentFile=${INSTALL_DIR}/.env
ExecStart=${INSTALL_DIR}/watchdog.sh
INNER_EOF

sudo tee "/etc/systemd/system/${SERVICE_NAME}-watchdog.timer" >/dev/null <<INNER_EOF
[Unit]
Description=Run Gemini WSL2 MCP watchdog every 60 seconds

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

echo "=== 8. Enabling persistent Tailscale Funnel on port ${PORT} ==="
if command -v tailscale >/dev/null 2>&1; then
    sudo tailscale funnel --bg "${PORT}" || echo "WARN: 'tailscale funnel --bg ${PORT}' failed — ensure Funnel is enabled in Tailscale Admin ACLs."
else
    echo "NOTE: Tailscale CLI not found inside WSL2. If Tailscale runs on Windows, execute in Windows PowerShell:"
    echo "  tailscale funnel --bg ${PORT}"
fi

FINAL_URL="$(grep '^PUBLIC_BASE_URL=' "${INSTALL_DIR}/.env" | cut -d= -f2-)"
echo ""
echo "================================================================"
echo "Deployment complete! Paste these into Gemini '+ Custom' Connector:"
echo "----------------------------------------------------------------"
echo "MCP Server URL:      ${FINAL_URL:-https://<your-node>.<tailnet>.ts.net}/mcp"
grep -E '^(OAUTH_CLIENT_ID|OAUTH_CLIENT_SECRET|ADMIN_PIN|UNRESTRICTED_MODE|WORKSPACE_ROOT)=' "${INSTALL_DIR}/.env"
echo "----------------------------------------------------------------"
echo "Status: sudo systemctl status ${SERVICE_NAME}.service"
echo "Logs:   journalctl -u ${SERVICE_NAME}.service -f"
echo "Hosts:  Edit ${INSTALL_DIR}/hosts.json to add Tailscale SSH aliases"
echo "================================================================"
