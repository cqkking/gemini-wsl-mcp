#!/usr/bin/env bash
set -euo pipefail

PORT="${MCP_PORT:-8765}"
TUNNEL_MODE="${TUNNEL_MODE:-none}"
SERVICE_NAME="gemini-wsl-mcp.service"

# 1. Probe local MCP HTTP health endpoint
if ! python3 - "$PORT" <<'PY'
import http.client, sys
try:
    conn = http.client.HTTPConnection("127.0.0.1", int(sys.argv[1]), timeout=5)
    conn.request("GET", "/health")
    resp = conn.getresponse()
    sys.exit(0 if resp.status == 200 else 1)
except Exception:
    sys.exit(1)
PY
then
    echo "[watchdog] Health check failed on port ${PORT}. Restarting ${SERVICE_NAME}..."
    systemctl restart "${SERVICE_NAME}"
fi

# 2. Optional: Ensure Tailscale Funnel mapping stays active when TUNNEL_MODE=tailscale
if [ "${TUNNEL_MODE}" = "tailscale" ] && command -v tailscale >/dev/null 2>&1; then
    if ! tailscale funnel status 2>/dev/null | grep -q "127.0.0.1:${PORT}"; then
        echo "[watchdog] Tailscale Funnel mapping missing. Restoring funnel on port ${PORT}..."
        tailscale funnel --bg "${PORT}" || true
    fi
fi
